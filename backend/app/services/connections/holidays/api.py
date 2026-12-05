"""Abruf der OpenHolidays API (https://openholidaysapi.org, Swagger v1, Lizenz ODbL).

Geprüft am 2026-11-29 gegen ``/swagger/v1/swagger.json`` und echte Antworten (Befunde auch in
docs-site/docs/technik/externe-quellen.md):

- Öffentlich, ohne Token, JSON (``Accept: application/json``; auch CSV/iCal, nicht genutzt).
- ``/PublicHolidays`` und ``/SchoolHolidays`` verlangen ``countryIsoCode``, ``validFrom``,
  ``validTo``; der Zeitraum ist je Anfrage auf **1095 Tage** begrenzt (400 «The maximum date range
  is 1095 days»). Wir fragen je Kalenderjahr ab: kleine Antworten, ein Jahr mehr = eine Anfrage.
  Der Filter liefert alles, was den Zeitraum **überschneidet** (Weihnachtsferien 2025/26 kommen in
  2025 und 2026) - doppelte IDs werden zusammengefasst.
- Ohne ``languageIsoCode`` enthalten ``name``/``comment`` alle Sprachen (DE, FR, IT, EN, teils RM;
  Codes in Grossbuchstaben). Wir holen einmal alle und wählen die Vereinssprache selbst.
- Ohne ``subdivisionCode`` kommt das ganze Land; wir filtern Regionen selbst (eine Anfrage je Jahr
  statt je Kanton). Ein Eintrag gilt für ``nationwide`` oder für jede Region, die einer seiner
  ``subdivisions`` entspricht oder darunter liegt (CH: Kanton ``CH-ZH`` › Bezirk ``CH-ZH-ZH`` ›
  Gemeinde ``CH-ZH-ZH-ZH``).
- Schulferien tragen teils ``groups`` (CH: Volksschule ``CH-ZH-VS``, Mittelschule ``CH-ZH-MS``,
  Berufsfachschule ``CH-ZH-BS``; ``/Groups?countryIsoCode=CH`` kennt 11 Gruppen in AI, AR, BE, GR,
  SO, ZH). Ohne Gruppe gilt der Eintrag für alle Schulen der Region.
- ``type``: Public, Bank, Optional, School, BackToSchool, EndOfLessons; ``temporalScope`` FullDay
  oder HalfDay (z. B. Sechseläuten, 1. Mai in Teilen SO, mit ``comment`` «ab 12:00 Uhr»).
- Unbekanntes Land: 200 mit leerer Liste (kein Fehler).
- ``/Subdivisions?countryIsoCode=CH`` ist gross (~650 KB, ~2000 Knoten mit Gemeinden) - wird
  zwischengespeichert und nur flach (Code, Name, Ebene) an die Oberfläche gegeben.
"""

from __future__ import annotations

import json
import re
import threading
import time
from datetime import date
from typing import Any
from urllib.parse import urlencode

from app.core.config import settings
from app.services.cloud_import.http import MAX_JSON_BYTES, HostPolicy, ProviderError, SafeHttpClient, raise_for_status
from app.services.connections.providers.base import IntegrationProvider, InvalidSourceData

COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
# Regionen/Gruppen: «CH-ZH», «CH-ZH-ZH-ZH», «CH-ZH-VS», «DE-BY» …
CODE_RE = re.compile(r"^[A-Z]{2}(-[A-Z0-9]{1,12}){1,5}$")
LANGUAGE_RE = re.compile(r"^[A-Z]{2}$")
MAX_ITEMS = 5000
# Auswahllisten (Länder, Regionen, Schulgruppen) ändern sich selten: 24 h frisch, danach bei einem
# API-Ausfall noch bis zu 7 Tage als Rückfall (Prod 1.12.x: 424 «network TimeoutError» beim Öffnen
# der Einrichtung)
CACHE_SECONDS = 24 * 3600
STALE_SECONDS = 7 * 24 * 3600
# Auf die Auswahllisten wartet jemand im Browser: kurze Zeitlimits (Verbindung, Lesen) statt 10/60 s
# des Abgleichs, dafür einmal wiederholen
OPTIONS_TIMEOUTS = (5.0, 15.0)
RETRY_DELAY_SECONDS = 0.5
_cache: dict[tuple[str, ...], tuple[float, list[dict]]] = {}
_cache_lock = threading.Lock()


class OpenHolidaysProvider(IntegrationProvider):
    """Öffentliche API: keine Anmeldung, keine Quellen-URL, kein Upload. Die Methoden des
    Zeitmarker-Rahmens sind darum nicht anwendbar; der Abgleich läuft über ``holidays.sync``."""

    key = "openholidays"
    # Mehrere Vereine teilen sich die API: höchstens 2 Anfragen/s, Burst 10 (Token-Bucket in Redis)
    request_rate: tuple[float, int] | None = (2.0, 10)

    def host(self) -> str:
        return settings.openholidays_host.strip().lower()

    def host_policy(self) -> HostPolicy:
        return HostPolicy(api_hosts=frozenset({self.host()}))

    def parse_source_url(self, url: str):  # pragma: no cover - nicht anwendbar
        raise InvalidSourceData("not_supported")

    def login(self, client, identifier, password):  # pragma: no cover - nicht anwendbar
        raise InvalidSourceData("not_supported")

    def refresh(self, client, session):  # pragma: no cover - nicht anwendbar
        raise InvalidSourceData("not_supported")

    def list_sources(self, client, session):  # pragma: no cover - nicht anwendbar
        raise InvalidSourceData("not_supported")

    def fetch_snapshot(self, client, session, source_external_id):  # pragma: no cover - nicht anwendbar
        raise InvalidSourceData("not_supported")

    def parse_upload(self, documents, source_external_id):  # pragma: no cover - nicht anwendbar
        raise InvalidSourceData("not_supported")

    def fake_transport(self):  # pragma: no cover - nur Test-Stacks
        from app.services.connections.holidays import fake

        return fake.transport()

    # --- Abruf ---------------------------------------------------------------------------------

    def _url(self, path: str, params: dict[str, str]) -> str:
        return f"https://{self.host()}{path}?{urlencode(params)}"

    def get_list(self, client: SafeHttpClient, path: str, params: dict[str, str]) -> list[dict]:
        response = client.request("GET", self._url(path, params), headers={"Accept": "application/json"}, max_bytes=MAX_JSON_BYTES)
        if 300 <= response.status < 400:
            raise ProviderError("bad_response", status=response.status, detail="redirect")
        raise_for_status(response)
        try:
            data = json.loads(response.body.decode("utf-8") or "[]")
        except (UnicodeDecodeError, ValueError) as exc:
            raise ProviderError("bad_response", status=response.status, detail="json") from exc
        if not isinstance(data, list):
            raise ProviderError("bad_response", status=response.status, detail="not_list")
        if len(data) > MAX_ITEMS:
            raise ProviderError("bad_response", status=response.status, detail="too_many")
        return [item for item in data if isinstance(item, dict)]

    def holidays(self, client: SafeHttpClient, kind: str, country: str, year: int) -> list[dict]:
        """Feiertage (``public``) bzw. Schulferien (``school``) eines Landes, die das Jahr berühren."""
        if not COUNTRY_RE.match(country) or not 2000 <= year <= 2100:
            raise InvalidSourceData("invalid_country")
        path = "/PublicHolidays" if kind == "public" else "/SchoolHolidays"
        return self.get_list(
            client, path, {"countryIsoCode": country, "validFrom": date(year, 1, 1).isoformat(), "validTo": date(year, 12, 31).isoformat()},
        )

    def _cached(self, key: tuple[str, ...], loader) -> list[dict]:
        """Frisch aus dem Zwischenspeicher (24 h), sonst laden - bei einem vorübergehenden Fehler
        (Netz, 5xx) einmal wiederholt; scheitert auch das, gilt der abgelaufene Stand (bis 7 Tage)."""
        now = time.monotonic()
        with _cache_lock:
            hit = _cache.get(key)
            if hit is not None and hit[0] > now:
                return hit[1]
        try:
            data = _load_with_retry(loader)
        except ProviderError:
            if hit is not None and hit[0] + STALE_SECONDS - CACHE_SECONDS > now:
                return hit[1]
            raise
        with _cache_lock:
            if len(_cache) > 200:
                _cache.clear()
            _cache[key] = (time.monotonic() + CACHE_SECONDS, data)
        return data

    def countries(self, client: SafeHttpClient) -> list[dict]:
        return self._cached((self.host(), "countries"), lambda: self.get_list(client, "/Countries", {}))

    def subdivisions(self, client: SafeHttpClient, country: str) -> list[dict]:
        if not COUNTRY_RE.match(country):
            raise InvalidSourceData("invalid_country")
        return self._cached((self.host(), "subdivisions", country), lambda: self.get_list(client, "/Subdivisions", {"countryIsoCode": country}))

    def groups(self, client: SafeHttpClient, country: str) -> list[dict]:
        if not COUNTRY_RE.match(country):
            raise InvalidSourceData("invalid_country")
        return self._cached((self.host(), "groups", country), lambda: self.get_list(client, "/Groups", {"countryIsoCode": country}))


def _transient(exc: ProviderError) -> bool:
    return exc.code == "network" or (exc.status is not None and exc.status >= 500)


def _load_with_retry(loader):
    try:
        return loader()
    except ProviderError as exc:
        if not _transient(exc):
            raise
    time.sleep(RETRY_DELAY_SECONDS)
    return loader()


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def pick_text(texts: Any, language: str | None, *, fallbacks: tuple[str, ...] = ("DE", "EN")) -> str | None:
    """Text in der gewünschten Sprache, sonst Deutsch, Englisch, sonst der erste."""
    if not isinstance(texts, list):
        return None
    entries = [
        (str(item.get("language") or "").upper(), " ".join(str(item.get("text") or "").split()))
        for item in texts
        if isinstance(item, dict) and isinstance(item.get("text"), str)
    ]
    entries = [(lang, text) for lang, text in entries if text]
    if not entries:
        return None
    wanted = [str(language or "").upper(), *fallbacks]
    for code in wanted:
        for lang, text in entries:
            if lang == code:
                return text
    return entries[0][1]


def flatten_subdivisions(items: list[dict], language: str | None, *, max_depth: int = 3) -> list[dict]:
    """Baum der Regionen → flache Liste {code, short, name, category, level, parent} für die
    Auswahl (Kanton, Bezirk, Gemeinde). Nur gültige Codes, Tiefe begrenzt."""
    result: list[dict] = []

    def walk(nodes: Any, level: int, parent: str | None) -> None:
        if not isinstance(nodes, list) or level > max_depth or len(result) >= MAX_ITEMS:
            return
        for node in nodes:
            if not isinstance(node, dict):
                continue
            code = str(node.get("code") or "")
            if not CODE_RE.match(code):
                continue
            result.append({
                "code": code,
                "short": str(node.get("shortName") or code.split("-", 1)[-1])[:40],
                "name": (pick_text(node.get("name"), language) or code)[:120],
                "category": (pick_text(node.get("category"), language) or "")[:60],
                "level": level,
                "parent": parent,
            })
            walk(node.get("children"), level + 1, code)

    walk(items, 1, None)
    return result


def flatten_groups(items: list[dict], language: str | None) -> list[dict]:
    result = []
    for item in items:
        code = str(item.get("code") or "")
        if not CODE_RE.match(code):
            continue
        result.append({
            "code": code,
            "short": str(item.get("shortName") or code)[:40],
            "name": (pick_text(item.get("name"), language) or code)[:120],
            "category": (pick_text(item.get("category"), language) or "")[:60],
        })
    return result
