"""OpenHolidays: zentraler Zwischenspeicher (Redis) für Feiertage/Schulferien, mandantenunabhängig.

Zwei Vereine mit gleicher Region führen zu genau einer API-Abfrage je Schlüssel; Ablauf nach 24 h,
Rückfall auf den abgelaufenen Stand bei einem Ausfall (bis 7 Tage), Jahreswechsel = eigener Schlüssel."""

from __future__ import annotations

import pytest

from app.core.config import settings
from app.services.cloud_import.fake_http import FakeTransport
from app.services.cloud_import.http import ProviderError, SafeHttpClient
from app.services.connections import providers
from app.services.connections.holidays import api, fake


class MemoryRedis:
    def __init__(self) -> None:
        self.data: dict[str, str] = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value, nx=False, ex=None):
        if nx and key in self.data:
            return None
        self.data[key] = value
        return True

    def delete(self, *keys):
        for key in keys:
            self.data.pop(key, None)

    def scan_iter(self, match=None, count=None):
        prefix = (match or "").rstrip("*")
        return [key for key in list(self.data) if key.startswith(prefix)]


@pytest.fixture
def setup(monkeypatch):
    monkeypatch.setattr(settings, "openholidays_host", "openholidaysapi.org")
    redis = MemoryRedis()
    monkeypatch.setattr(api, "_shared_redis", lambda: redis)
    monkeypatch.setattr(api.time, "sleep", lambda _s: None)
    server = fake.FakeOpenHolidays()
    provider = providers.get("openholidays")
    client = SafeHttpClient(provider.host_policy(), transport=FakeTransport(lambda request: server.handle(request)))
    return provider, client, server, redis


def test_two_tenants_same_region_cause_one_api_request(setup):
    provider, client, server, redis = setup
    first = provider.holidays(client, "public", "CH", 2026)  # Verein A
    second = provider.holidays(client, "public", "CH", 2026)  # Verein B
    assert first == second and first
    assert server.requests == ["/PublicHolidays"]
    # Art und Jahr sind eigene Schlüssel; nur öffentliche Rohdaten, nichts Mandantenbezogenes
    provider.holidays(client, "school", "CH", 2026)
    provider.holidays(client, "public", "CH", 2027)
    assert len(server.requests) == 3
    assert sorted(redis.data) == [f"openholidays:v1:openholidaysapi.org:{kind}:CH:{year}" for kind, year in (("public", 2026), ("public", 2027), ("school", 2026))]


def test_entry_expires_after_24_hours(setup, monkeypatch):
    provider, client, server, _redis = setup
    now = [1_000_000.0]
    monkeypatch.setattr(api.time, "time", lambda: now[0])
    provider.holidays(client, "public", "CH", 2026)
    now[0] += api.CACHE_SECONDS - 60
    provider.holidays(client, "public", "CH", 2026)
    assert len(server.requests) == 1
    now[0] += 120
    provider.holidays(client, "public", "CH", 2026)
    assert len(server.requests) == 2


def test_outage_falls_back_to_stale_data_for_seven_days(setup, monkeypatch):
    provider, client, server, _redis = setup
    now = [1_000_000.0]
    monkeypatch.setattr(api.time, "time", lambda: now[0])
    fresh = provider.holidays(client, "public", "CH", 2026)
    server.fail_status = 503
    now[0] += api.CACHE_SECONDS + 3600
    assert provider.holidays(client, "public", "CH", 2026) == fresh
    now[0] += api.STALE_SECONDS
    with pytest.raises(ProviderError):
        provider.holidays(client, "public", "CH", 2026)


def test_year_change_uses_separate_keys_and_failure_stores_nothing(setup):
    provider, client, server, redis = setup
    server.fail_status = 503
    with pytest.raises(ProviderError):
        provider.holidays(client, "public", "CH", 2026)
    assert not redis.data  # Fehler werden nicht abgelegt, die Sperre ist freigegeben
    server.fail_status = None
    provider.holidays(client, "public", "CH", 2026)
    provider.holidays(client, "public", "CH", 2027)  # Jahreswechsel im rollierenden Fenster
    assert len(redis.data) == 2


def test_oversized_payload_is_not_stored(setup, monkeypatch):
    provider, client, server, redis = setup
    monkeypatch.setattr(api, "SHARED_MAX_BYTES", 10)
    assert provider.holidays(client, "public", "CH", 2026)
    assert not redis.data


def test_clear_cache_empties_shared_entries(setup):
    provider, client, _server, redis = setup
    provider.holidays(client, "public", "CH", 2026)
    api.clear_cache()
    assert not redis.data
