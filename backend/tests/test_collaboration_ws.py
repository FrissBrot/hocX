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
