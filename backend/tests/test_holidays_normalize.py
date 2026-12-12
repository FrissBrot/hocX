"""OpenHolidays: Parser, Einstellung und Normalisierung gegen aufgezeichnete Antworten (kein Netz).

Schwerpunkte: Arten einzeln, Regionen (Kanton gilt für Gemeinden, Gemeinde-Ausnahme nicht für den
Kanton), Schulgruppen, mehrere Regionen → ein Termin mit Regionen in der Beschriftung, Halbtage
ganztägig mit Hinweis, Schulferien mehrtägig, Namen in der Vereinssprache, stabile IDs, Grenzen
und Fehlerfälle der API (Zeitraum 1095 Tage, Host-Allowlist)."""

from __future__ import annotations

from datetime import date

import pytest

from app.core.config import settings
from app.services.cloud_import.fake_http import FakeResponse, FakeTransport
from app.services.cloud_import.http import HostNotAllowed, ProviderError, SafeHttpClient
from app.services.connections import providers
from app.services.connections.holidays import api, fake
from app.services.connections.holidays.normalize import HolidayConfig, matched_regions, normalize
from app.services.connections.providers.base import InvalidSourceData

WINDOW = (date(2026, 1, 1), date(2028, 12, 31))


@pytest.fixture(autouse=True)
def _no_shared_cache(monkeypatch):
    """Der zentrale Redis-Zwischenspeicher wird in test_holidays_shared_cache.py geprüft."""
    monkeypatch.setattr(api, "_shared_redis", lambda: None)


def _items(kind: str) -> list[dict]:
    seen: dict[str, dict] = {}
    for year in (2026, 2027, 2028):
        for item in fake.fixture(f"{kind}_CH_{year}.json"):
            seen.setdefault(item["id"], item)
    return list(seen.values())


def _records(config: HolidayConfig, language: str = "de"):
    return normalize(_items("public"), _items("school"), config, language=language, window=WINDOW)


def _config(**values) -> HolidayConfig:
    return HolidayConfig.parse({"country": "CH", "regions": ["CH-ZH"], **values})


def _client(server: fake.FakeOpenHolidays) -> SafeHttpClient:
    provider = providers.get("openholidays")
    return SafeHttpClient(provider.host_policy(), transport=FakeTransport(server.handle))


# --- Einstellung --------------------------------------------------------------------------------


def test_config_defaults_and_validation():
    config = HolidayConfig.parse({"country": "ch", "regions": ["ch-zh", "CH-ZH"]})
    assert config.country == "CH" and config.regions == ["CH-ZH"]
    assert config.public and config.school and not config.optional and not config.bank and config.mode == "info"
    for raw, code in (
        ({"country": "CHE"}, "invalid_country"),
        ({"country": "CH", "regions": ["DE-BY"]}, "invalid_regions"),
        ({"country": "CH", "regions": ["CH-ZH; DROP"]}, "invalid_regions"),
        ({"country": "CH", "regions": ["CH-ZH"], "mode": "x"}, "invalid_mode"),
        ({"country": "CH", "regions": ["CH-ZH"], "public": False, "school": False}, "nothing_selected"),
        ({"country": "CH", "school": True}, "region_required"),
        ({"country": "CH", "regions": [f"CH-A{i}" for i in range(31)]}, "invalid_regions"),
        ("kein objekt", "invalid_config"),
    ):
        with pytest.raises(InvalidSourceData) as error:
            HolidayConfig.parse(raw)
        assert error.value.code == code
    # Zurück und wieder hin ohne Verlust
    assert HolidayConfig.parse(config.as_dict()) == config


# --- Normalisierung -----------------------------------------------------------------------------


def test_public_holidays_of_zurich_in_german():
    records = [record for record in _records(_config(school=False)) if record.starts_on.year == 2026]
    titles = [record.title for record in records]
    assert "Neujahrstag" in titles and "Bundesfeiertag" in titles and "Weihnachten" in titles
    # Berchtoldstag ist in ZH nur «optional», Sechseläuten gilt nur für die Stadt Zürich
    assert "Berchtoldstag" not in titles and "Sechseläuten" not in titles
    assert all(record.kind == "public" for record in records)
    assert all(record.starts_on == record.ends_on for record in records)
    assert all("OpenHolidays API (ODbL)" in (record.description or "") for record in records)


def test_optional_and_bank_holidays_are_separate_switches():
    optional = _records(_config(school=False, public=False, optional=True))
    assert {record.kind for record in optional} == {"optional"}
    assert any(record.title == "Berchtoldstag" for record in optional)
    assert _records(_config(school=False, public=False, bank=True)) == []


def test_canton_holiday_applies_to_municipality_but_not_the_reverse():
    city = HolidayConfig.parse({"country": "CH", "regions": ["CH-ZH-ZH-ZH"], "school": False, "optional": True})
    titles = {record.title for record in _records(city) if record.starts_on.year == 2026}
    assert {"Sechseläuten", "Knabenschiessen", "Neujahrstag", "Berchtoldstag"} <= titles
    canton = _records(_config(school=False, optional=True))
    assert not any(record.title == "Sechseläuten" for record in canton)


def test_half_day_is_full_day_with_hint():
    city = HolidayConfig.parse({"country": "CH", "regions": ["CH-ZH-ZH-ZH"], "school": False, "optional": True})
    record = next(record for record in _records(city) if record.title == "Sechseläuten" and record.starts_on.year == 2026)
    assert record.half_day and record.starts_on == record.ends_on == date(2026, 4, 20)
    assert record.description.startswith("Halbtag")
    solothurn = HolidayConfig.parse({"country": "CH", "regions": ["CH-SO-SO"], "school": False})
    may_day = next(record for record in _records(solothurn) if record.starts_on == date(2026, 5, 1))
    # Kommentar der API in der Vereinssprache statt «Halbtag»
    assert may_day.half_day and may_day.description.startswith("ab 12:00 Uhr")


def test_school_holidays_are_multi_day_and_group_filtered():
    records = [record for record in _records(_config(public=False, groups=["CH-ZH-VS"])) if record.starts_on.year == 2026]
    summer = next(record for record in records if record.title == "Sommerferien")
    assert summer.kind == "school" and summer.starts_on == date(2026, 7, 13) and summer.ends_on == date(2026, 8, 15)
    # Auffahrtsbrücke gilt nur für Mittel-/Berufsfachschulen
    assert not any(record.title == "Auffahrtsbrücke" for record in records)
    # Ohne gewählte Gruppe: alle Gruppen, gleiche Tage einmal
    everything = [record for record in _records(_config(public=False)) if record.starts_on.year == 2026]
    assert any(record.title == "Auffahrtsbrücke" for record in everything)
    assert sum(1 for record in everything if record.title == "Herbstferien") == 1


def test_several_regions_merge_same_day_and_label_partial_ones():
    config = HolidayConfig.parse({"country": "CH", "regions": ["CH-ZH", "CH-LU"], "school": False})
    records = [record for record in _records(config) if record.starts_on.year == 2026]
    by_title = {record.title: record for record in records}
    # Neujahr gilt für beide: ein Termin, ohne Regionen im Titel
    assert "Neujahrstag" in by_title and by_title["Neujahrstag"].regions == ["CH-ZH", "CH-LU"]
    assert sum(1 for record in records if record.starts_on == date(2026, 1, 1)) == 1
    # Fronleichnam nur in Luzern, Berchtoldstag ist in LU gesetzlich: Regionen in der Beschriftung
    assert "Fronleichnam (LU)" in by_title
    assert "Berchtoldstag (LU)" in by_title
    assert "Gilt für: LU" in by_title["Fronleichnam (LU)"].description


def test_language_fallback_and_stable_ids():
    config = _config(school=False)
    german = {record.external_id: record.title for record in _records(config, "de")}
    french = {record.external_id: record.title for record in _records(config, "fr")}
    italian = {record.external_id: record.title for record in _records(config, "it")}
    assert german.keys() == french.keys() == italian.keys()
    new_year = next(key for key, title in german.items() if title == "Neujahrstag")
    assert french[new_year] == "Nouvel an" and italian[new_year] == "Capodanno"
    # Unbekannte Sprache fällt auf Deutsch zurück
    assert {record.title for record in _records(config, "xx")} == set(german.values())


def test_window_and_back_to_school_days_are_not_imported():
    records = _records(_config())
    assert all(record.ends_on >= WINDOW[0] and record.starts_on <= WINDOW[1] for record in records)
    assert all(record.kind in ("public", "optional", "bank", "school") for record in records)
    # Weihnachtsferien 2025/26 überschneiden das Fenster und zählen mit
    assert any(record.starts_on == date(2025, 12, 22) and record.kind == "school" for record in records)


def test_nationwide_only_without_region():
    config = HolidayConfig.parse({"country": "CH", "school": False})
    titles = {record.title for record in _records(config)}
    assert "Bundesfeiertag" in titles and "Berchtoldstag" not in titles
    assert matched_regions({"nationwide": True}, config, school=False) == ["*"]


# --- API, Fake, Allowlist -----------------------------------------------------------------------


def test_provider_fetches_per_year_and_flattens_options(monkeypatch):
    monkeypatch.setattr(settings, "openholidays_host", "openholidaysapi.org")
    api.clear_cache()
    server = fake.FakeOpenHolidays()
    provider = providers.get("openholidays")
    client = _client(server)
    items = provider.holidays(client, "public", "CH", 2026)
    assert items and all(isinstance(item, dict) for item in items)
    assert server.requests == ["/PublicHolidays"]
    regions = api.flatten_subdivisions(provider.subdivisions(client, "CH"), "de")
    zurich = next(region for region in regions if region["code"] == "CH-ZH")
    assert zurich["level"] == 1 and zurich["name"] == "Zürich"
    assert any(region["code"] == "CH-ZH-ZH-ZH" and region["level"] == 3 for region in regions)
    groups = api.flatten_groups(provider.groups(client, "CH"), "fr")
    assert any(group["code"] == "CH-ZH-VS" for group in groups)
    # zwischengespeichert: zweiter Abruf ohne Anfrage
    before = len(server.requests)
    provider.subdivisions(client, "CH")
    assert len(server.requests) == before
    with pytest.raises(InvalidSourceData):
        provider.holidays(client, "public", "C1", 2026)


def test_fake_enforces_range_limit_and_errors_are_curated():
    server = fake.FakeOpenHolidays()
    assert server._holidays("public", {"countryIsoCode": "CH", "validFrom": "2026-01-01", "validTo": "2029-12-31"}).status == 400
    assert server._holidays("public", {"countryIsoCode": "XX", "validFrom": "2026-01-01", "validTo": "2026-12-31"}).status == 200
    provider = providers.get("openholidays")
    with pytest.raises(ProviderError) as error:
        provider.holidays(_client(fake.FakeOpenHolidays(fail_status=503)), "public", "CH", 2026)
    assert error.value.code == "throttled"
    for body in (b'{"not": "a list"}', b"<html>", b"[" + b"{}," * (api.MAX_ITEMS + 1) + b"{}]"):
        client = SafeHttpClient(provider.host_policy(), transport=FakeTransport(lambda request, body=body: FakeResponse(200, body=body)))
        with pytest.raises(ProviderError) as error:
            provider.holidays(client, "public", "CH", 2026)
        assert error.value.code == "bad_response"
    redirect = SafeHttpClient(provider.host_policy(), transport=FakeTransport(lambda request: FakeResponse(302, headers={"Location": "https://evil.example/"})))
    with pytest.raises(ProviderError):
        provider.holidays(redirect, "public", "CH", 2026)


def test_only_the_configured_host_is_contacted(monkeypatch):
    provider = providers.get("openholidays")
    client = _client(fake.FakeOpenHolidays())
    with pytest.raises(HostNotAllowed):
        client.request("GET", "https://evil.example/PublicHolidays")
    monkeypatch.setattr(settings, "openholidays_enabled", False)
    assert not providers.is_enabled("openholidays")
    assert provider.host() == settings.openholidays_host


def test_pick_text_prefers_language_then_german_then_english():
    texts = [{"language": "EN", "text": "New Year"}, {"language": "DE", "text": "Neujahr"}, {"language": "FR", "text": "Nouvel an"}]
    assert api.pick_text(texts, "fr") == "Nouvel an"
    assert api.pick_text(texts, "it") == "Neujahr"
    assert api.pick_text([{"language": "EN", "text": "  New   Year "}], "de") == "New Year"
    assert api.pick_text("x", "de") is None


def test_option_lists_retry_once_and_fall_back_to_the_last_known_state(monkeypatch):
    """Prod 1.12.x: 424 «network TimeoutError» beim Laden der Auswahllisten. Ein vorübergehender
    Fehler wird einmal wiederholt; scheitert auch das, gilt der abgelaufene Stand (bis 7 Tage)."""
    api.clear_cache()
    monkeypatch.setattr(api, "RETRY_DELAY_SECONDS", 0)
    provider = providers.get("openholidays")
    clock = {"now": 1000.0}
    monkeypatch.setattr(api.time, "monotonic", lambda: clock["now"])
    calls = []

    def flaky(*outcomes):
        queue = list(outcomes)

        def loader():
            calls.append(1)
            outcome = queue.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        return loader

    key = ("host", "countries")
    assert provider._cached(key, flaky(ProviderError("network", detail="TimeoutError"), [{"isoCode": "CH"}])) == [{"isoCode": "CH"}]
    assert len(calls) == 2
    # Frisch: kein Abruf
    calls.clear()
    assert provider._cached(key, flaky()) == [{"isoCode": "CH"}] and calls == []
    # Abgelaufen, API weg: alter Stand statt Fehler
    clock["now"] += api.CACHE_SECONDS + 60
    timeout = ProviderError("network", detail="TimeoutError")
    assert provider._cached(key, flaky(timeout, timeout)) == [{"isoCode": "CH"}]
    assert len(calls) == 2
    # Kuratierter Fehler (kein Netz-/5xx-Fehler): nicht wiederholt
    calls.clear()
    with pytest.raises(ProviderError):
        provider._cached(("host", "other"), flaky(ProviderError("bad_response", status=200)))
    assert len(calls) == 1
    # Älter als 7 Tage: Fehler geht weiter
    clock["now"] += api.STALE_SECONDS
    with pytest.raises(ProviderError):
        provider._cached(key, flaky(timeout, timeout))
    api.clear_cache()


def test_client_timeouts_reach_the_transport(monkeypatch):
    """Auswahllisten: kurze Zeitlimits (Verbindung/Lesen) statt der 10/60 s des Abgleichs."""
    from app.services.cloud_import.http import RealTransport

    monkeypatch.setattr(providers, "fake_mode", lambda: False)
    provider = providers.get("openholidays")
    client = providers.client_for(provider, timeouts=api.OPTIONS_TIMEOUTS)
    inner = client.transport._inner
    assert isinstance(inner, RealTransport)
    assert (inner._connect_timeout, inner._read_timeout) == api.OPTIONS_TIMEOUTS
    default = providers.client_for(provider).transport._inner
    assert (default._connect_timeout, default._read_timeout) == (10.0, 60.0)


@pytest.mark.parametrize(("name", "lang", "expected"), [
    ("Winter", "de", "Winterferien"), ("Sommer", "de", "Sommerferien"), ("Herbst", "de", "Herbstferien"),
    ("Frühjahr", "de", "Frühlingsferien"), ("Frühling", "de", "Frühlingsferien"),
    ("Winterferien", "de", "Winterferien"), ("Auffahrtsbrücke", "de", "Auffahrtsbrücke"),
    ("Winter", "en", "Winter holidays"), ("Summer holidays", "en", "Summer holidays"),
    ("Hiver", "fr", "Vacances d'hiver"), ("Vacances d'été", "fr", "Vacances d'été"),
    ("Inverno", "it", "Vacanze invernali"), ("Vacanze estive", "it", "Vacanze estive"),
])
def test_school_holiday_name_normalized(name, lang, expected):
    from app.services.connections.holidays.normalize import school_holiday_name

    assert school_holiday_name(name, lang) == expected


def test_short_school_names_become_holidays_but_public_stay():
    item = {
        "id": "x", "type": "School", "startDate": "2026-12-20", "endDate": "2027-01-03", "nationwide": True,
        "name": [{"language": "DE", "text": "Winter"}, {"language": "EN", "text": "Winter"}],
    }
    public = {
        "id": "y", "type": "Public", "startDate": "2026-12-25", "endDate": "2026-12-25", "nationwide": True,
        "name": [{"language": "DE", "text": "Winter"}, {"language": "EN", "text": "Christmas"}],
    }
    records = normalize([public], [item], _config(), language="de", window=WINDOW)
    assert {r.kind: r.title for r in records} == {"school": "Winterferien", "public": "Winter"}
