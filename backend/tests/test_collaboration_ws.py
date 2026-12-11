"""collaboration_ws.py's pure/DB-lookup helpers - the WebSocket route itself needs a live
Redis pub/sub connection and isn't exercised here (see conftest.py's `db` fixture docstring
for why this repo's tests run against the real dev DB in a rolled-back transaction instead
of a separate test container/mock)."""
from __future__ import annotations

from app.api.routes.collaboration_ws import _active_app_domain_origins, _origin_allowed_for_tenant, parse_event_hint
from app.core.config import settings
from tests.factories import grant_tenant_feature, make_tenant, make_tenant_domain


def test_active_app_domain_origins_includes_active_app_domain(db):
    tenant = make_tenant(db)
    grant_tenant_feature(db, tenant.id)
    make_tenant_domain(db, tenant.id, domain="verein.example.org")
    assert "https://verein.example.org" in _active_app_domain_origins(db)


def test_active_app_domain_origins_excludes_pending_domain(db):
    # A domain the tenant registered but hasn't finished verifying yet must not grant WS
    # access on it - only an "active" app domain is a real, working origin for this tenant.
    tenant = make_tenant(db)
    grant_tenant_feature(db, tenant.id)
    make_tenant_domain(db, tenant.id, domain="pending.example.org", status="pending")
    assert "https://pending.example.org" not in _active_app_domain_origins(db)


def test_active_app_domain_origins_excludes_abgabebox_purpose_domain(db):
    # abgabebox-frontend is a separate app with its own origin story - an "abgabebox"-purpose
    # domain has nothing to do with this main-app collaboration WebSocket.
    tenant = make_tenant(db)
    grant_tenant_feature(db, tenant.id)
    make_tenant_domain(db, tenant.id, domain="abgabe.example.org", purpose="abgabebox")
    assert "https://abgabe.example.org" not in _active_app_domain_origins(db)


def test_origin_for_tenant_allows_own_app_domain(db):
    tenant = make_tenant(db)
    grant_tenant_feature(db, tenant.id)
    make_tenant_domain(db, tenant.id, domain="eigene.example.org")
    assert _origin_allowed_for_tenant("https://eigene.example.org", tenant.id, db)


def test_origin_for_tenant_rejects_other_tenants_app_domain(db):
    # WS-01: eine verifizierte Domain eines anderen Mandanten ist für diese Verbindung fremd
    own = make_tenant(db)
    grant_tenant_feature(db, own.id)
    other = make_tenant(db)
    grant_tenant_feature(db, other.id)
    make_tenant_domain(db, own.id, domain="eigene2.example.org")
    make_tenant_domain(db, other.id, domain="fremde.example.org")
    assert not _origin_allowed_for_tenant("https://fremde.example.org", own.id, db)
    assert _origin_allowed_for_tenant("https://fremde.example.org", other.id, db)


def test_origin_requires_booked_custom_domain_feature(db):
    # WS-01/FEAT-01: eine aktive Domain ohne gebuchtes Feature ist kein erlaubter Origin (wie Routing)
    tenant = make_tenant(db)
    make_tenant_domain(db, tenant.id, domain="ungebucht.example.org")
    assert "https://ungebucht.example.org" not in _active_app_domain_origins(db)
    assert not _origin_allowed_for_tenant("https://ungebucht.example.org", tenant.id, db)


def test_origin_for_tenant_is_fail_closed(db, monkeypatch):
    tenant = make_tenant(db)
    grant_tenant_feature(db, tenant.id)
    make_tenant_domain(db, tenant.id, domain="eigene3.example.org")
    monkeypatch.setattr(settings, "traefik_domain", "app.example.test")
    assert _origin_allowed_for_tenant("https://app.example.test", tenant.id, db)
    assert not _origin_allowed_for_tenant(None, tenant.id, db)
    assert not _origin_allowed_for_tenant("", tenant.id, db)
    assert not _origin_allowed_for_tenant("https://eigene3.example.org", None, db)
    # exakter Vergleich: kein Präfix-/Suffix-Treffer
    assert not _origin_allowed_for_tenant("https://eigene3.example.org.evil.test", tenant.id, db)
    assert not _origin_allowed_for_tenant("http://eigene3.example.org", tenant.id, db)


def test_event_hint_passes_only_a_valid_id():
    # Collaboration 1.7 (F-13): vom Client geht nur noch die Termin-ID weiter, nie der Inhalt
    event_id = "0190a3f0-1234-7abc-8def-0123456789ab"
    assert parse_event_hint("event-updated", {"id": event_id, "title": "Gefälscht"}) == {"id": event_id, "action": "updated"}
    assert parse_event_hint("event-deleted", {"id": event_id}) == {"id": event_id, "action": "deleted"}
    assert parse_event_hint("event-created", {"id": "nicht-uuid"}) is None
    assert parse_event_hint("event-created", ["x"]) is None


def test_content_keys_are_no_longer_client_relayed():
    for key in ("block-123", "block-123-todos", "block-123-images", "template-synced", "element-titles", "track-changes-toggle"):
        assert parse_event_hint(key, {"id": "0190a3f0-1234-7abc-8def-0123456789ab"}) is None


def test_handshake_checks_device_binding_with_the_handshake_cookies(monkeypatch):
    """R-18 (WS-01/DBSC): die Route reicht den Handshake an die Anmeldung weiter, damit die
    Gerätebindung (dbsc.request_allowed, revoke=False) die Cookies des Handshakes prüft. Die
    Prüfung selbst testet test_dbsc.py (Abschnitt WebSocket-Aufbau); hier die Verdrahtung: ohne
    gültige Bindung schliesst der Aufbau mit 4401, bevor ein Protokoll geladen wird."""
    import uuid

    import pytest
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    from app.api.routes import collaboration_ws
    from app.auth_security import dbsc
    from app.main import app

    origin = "https://app.example.test"
    monkeypatch.setattr(settings, "traefik_domain", "app.example.test")
    seen: list = []

    def fake_validate(db, token, touch=True):
        from types import SimpleNamespace

        return SimpleNamespace(record=SimpleNamespace(id="sid"), user=None) if token == "gueltig" else None

    def refuse(db, connection, record, *, revoke=True):
        seen.append((connection.cookies.get("dbsc_test"), revoke))
        return False

    monkeypatch.setattr(collaboration_ws, "validate_session_token", fake_validate)
    monkeypatch.setattr(dbsc, "request_allowed", refuse)
    monkeypatch.setattr(collaboration_ws, "_load_and_authorize", lambda *args: pytest.fail("Protokoll vor der Anmeldung geladen"))
    from app.core.security import session_cookie_name

    client = TestClient(app)
    client.cookies.set(session_cookie_name(), "gueltig")
    client.cookies.set("dbsc_test", "kurz")
    with pytest.raises(WebSocketDisconnect) as closed:
        with client.websocket_connect(f"/api/ws/protocols/{uuid.uuid4()}", headers={"origin": origin}) as ws:
            ws.receive_text()
    assert closed.value.code == 4401
    assert seen == [("kurz", False)]


def test_origin_precheck_uses_a_short_cache(monkeypatch):
    """F-139: die Vorprüfung vor der Anmeldung fragt die Datenbank nicht bei jedem Handshake ab."""
    from app.api.routes import collaboration_ws

    calls: list[int] = []
    monkeypatch.setattr(collaboration_ws, "_active_app_domain_origins", lambda: calls.append(1) or {"https://a.example.org"})
    monkeypatch.setattr(collaboration_ws, "_app_domain_cache", None)
    now = [1000.0]
    clock = lambda: now[0]  # noqa: E731
    assert "https://a.example.org" in collaboration_ws._cached_app_domain_origins(clock)
    assert "https://a.example.org" in collaboration_ws._cached_app_domain_origins(clock)
    assert calls == [1]
    now[0] += collaboration_ws._APP_DOMAIN_CACHE_SECONDS + 1
    collaboration_ws._cached_app_domain_origins(clock)
    assert calls == [1, 1]
