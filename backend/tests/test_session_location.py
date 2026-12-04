"""Sitzungsnutzung überwachen (1.12.1, app/auth_security/session_location.py).

Eine bestehende Sitzung, die plötzlich aus einem anderen Land oder Netz (ASN) genutzt wird,
verlangt eine erneute Bestätigung und erzeugt das Ereignis session.location_changed (Alarmregel
session_location). Blosse IP-Wechsel im selben Land/Netz (Mobilfunk) lösen nichts aus."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import select

from app.auth_security import session_location, sessions, threats
from app.core import audit_context, geoip
from app.core.config import settings
from app.core.security import build_current_user, create_session_token, get_current_user, get_optional_current_user
from app.models import AuthEvent, AuthSession
from app.schemas.step_up import StepUpRequest
from app.services.step_up_service import StepUpService
from tests.factories import make_app_user, make_tenant

PASSWORD = "correct horse battery staple"

# Testnetze (Dokumentationsbereiche) -> (Land, ASN)
NETS = {
    "203.0.113.10": ("CH", 3303),   # Anmeldung: Swisscom
    "203.0.113.77": ("CH", 3303),   # Mobilfunk: andere IP, gleiches Netz
    "198.51.100.5": ("CH", 6730),   # Sunrise: gleiches Land, anderes Netz
    "192.0.2.44": ("DE", 3320),     # anderes Land
}


@pytest.fixture(autouse=True)
def fake_geo(monkeypatch):
    monkeypatch.setattr(geoip, "country_for", lambda ip: NETS.get(ip, (None, None))[0])
    monkeypatch.setattr(geoip, "asn_for", lambda ip: NETS.get(ip, (None, None))[1])
    monkeypatch.setattr(settings, "auth_session_location_check", "step_up")
    monkeypatch.setattr(settings, "auth_session_location_compare", "asn")


def _setup(db, email: str):
    tenant = make_tenant(db)
    user = make_app_user(db, email=email, tenant_id=tenant.id, role_code="writer")
    record = sessions.create(db, user_id=user.id, tenant_id=tenant.id, mfa=False, amr=["pwd"], country="CH", asn=3303)
    db.flush()
    return user, record, create_session_token(user.id, sid=str(record.id))


def _request(path: str = "/api/protocols"):
    return SimpleNamespace(cookies={}, url=SimpleNamespace(path=path), state=SimpleNamespace())


def _call(db, token: str, ip: str, path: str = "/api/protocols"):
    request = _request(path)
    marker = audit_context._client_ip.set(ip)
    try:
        return request, get_optional_current_user(request=request, db=db, session_cookie=token)
    finally:
        audit_context._client_ip.reset(marker)


def _changes(db, user_id: int) -> list[AuthEvent]:
    db.expire_all()
    return list(db.scalars(select(AuthEvent).where(AuthEvent.event_type == "session.location_changed", AuthEvent.actor_user_id == user_id)))


def test_ip_change_in_the_same_network_is_no_alarm(db):
    user, record, token = _setup(db, "loc-mobile@example.com")
    for ip in ("203.0.113.10", "203.0.113.77", "10.0.0.5"):  # Mobilfunk-IP-Wechsel, interne Adresse (SSR)
        _request_, current = _call(db, token, ip)
        assert current is not None, ip
    assert _changes(db, user.id) == []
    db.refresh(record)
    assert record.location_reconfirm_at is None


def test_other_country_requires_confirmation_and_records_one_event(db):
    user, record, token = _setup(db, "loc-country@example.com")
    request, current = _call(db, token, "192.0.2.44")
    assert current is None
    with pytest.raises(HTTPException) as exc:
        get_current_user(request, None)
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "step_up_required" and exc.value.detail["reason"] == "location_changed"
    # Weitere Anfragen bleiben gesperrt, auch vom ursprünglichen Ort - aber kein zweites Ereignis
    assert _call(db, token, "203.0.113.10")[1] is None
    events = _changes(db, user.id)
    assert len(events) == 1
    assert events[0].outcome == "challenged"
    assert events[0].details.get("previous_country") == "CH"
    assert events[0].src_country == "DE" or events[0].src_country is None
    # Sitzung lesen, Bestätigung und Abmelden bleiben erreichbar
    for path in session_location.ALLOWED_PATHS:
        assert _call(db, token, "192.0.2.44", path)[1] is not None, path


def test_other_network_in_the_same_country_counts_with_asn_but_not_with_country_compare(db, monkeypatch):
    user, record, token = _setup(db, "loc-asn@example.com")
    monkeypatch.setattr(settings, "auth_session_location_compare", "country")
    assert _call(db, token, "198.51.100.5")[1] is not None
    monkeypatch.setattr(settings, "auth_session_location_compare", "asn")
    assert _call(db, token, "198.51.100.5")[1] is None
    assert _changes(db, user.id)[0].details.get("asn_changed") is True


def test_confirmation_makes_the_new_place_the_baseline(db):
    user, record, token = _setup(db, "loc-confirm@example.com")
    request, _none = _call(db, token, "192.0.2.44")
    current = _call(db, token, "192.0.2.44", "/api/auth/step-up")[1]
    current.token_expires_at = datetime.now(UTC) + timedelta(hours=1)
    marker = audit_context._client_ip.set("192.0.2.44")
    try:
        StepUpService().verify(db, Response(), current, StepUpRequest(method="password", password=PASSWORD), request_host=None)
    finally:
        audit_context._client_ip.reset(marker)
    db.refresh(record)
    assert record.location_reconfirm_at is None
    assert (record.country, record.asn) == ("DE", 3320)
    assert _call(db, token, "192.0.2.44")[1] is not None
    # Zurück am alten Ort ist wieder ein Wechsel
    assert _call(db, token, "203.0.113.10")[1] is None


def test_monitor_mode_only_records_and_off_does_nothing(db, monkeypatch):
    monkeypatch.setattr(settings, "auth_session_location_check", "monitor")
    user, record, token = _setup(db, "loc-monitor@example.com")
    assert _call(db, token, "192.0.2.44")[1] is not None
    assert [event.outcome for event in _changes(db, user.id)] == ["info"]
    monkeypatch.setattr(settings, "auth_session_location_check", "off")
    from app.core.tenant_scope import bind_tenant_scope

    bind_tenant_scope(db, None)  # neue Anfrage: Setup ohne die Bindung der vorherigen
    other, _record, other_token = _setup(db, "loc-off@example.com")
    assert _call(db, other_token, "192.0.2.44")[1] is not None
    assert _changes(db, other.id) == []


def test_sessions_without_baseline_learn_it_instead_of_alarming(db):
    tenant = make_tenant(db)
    user = make_app_user(db, email="loc-legacy@example.com", tenant_id=tenant.id, role_code="writer")
    record = sessions.create(db, user_id=user.id, tenant_id=tenant.id, mfa=False, amr=["pwd"])
    db.flush()
    token = create_session_token(user.id, sid=str(record.id))
    assert _call(db, token, "192.0.2.44")[1] is not None
    db.refresh(record)
    assert (record.country, record.asn) == ("DE", 3320)
    assert _changes(db, user.id) == []


def test_alert_rule_and_admin_console_know_the_rule(db):
    from app.api.routes import admin_auth_security
    from app.auth_security import incidents

    user, record, token = _setup(db, "loc-rule@example.com")
    _call(db, token, "192.0.2.44")
    found = [threat for threat in threats._after_login(db) if threat.rule == "session_location"]
    assert found and found[0].severity == "warning"
    assert "session_location" in incidents.ACCOUNT_RULES
    assert "session_location" in threats.RULE_WINDOW_MINUTES and threats.threshold_for(db, "session_location") == (1, ">=")
    assert "auth_session_location_check" in admin_auth_security.POLICY_SETTINGS["sessions"]
    assert "session_location" in admin_auth_security.AlertRule.__args__


def test_location_change_shows_in_the_tenant_security_events(db):
    from app.auth_security import read_service

    user, record, token = _setup(db, "loc-tenant@example.com")
    _call(db, token, "192.0.2.44")
    db.expire_all()
    types = {row["event_type"] for row in read_service.tenant_events(db, user.tenant_id)}
    assert "session.location_changed" in types
    assert db.scalar(select(AuthSession.location_reconfirm_at).where(AuthSession.id == record.id)) is not None


def test_domain_bridge_does_not_bypass_the_confirmation(db):
    """Security-Review H1: /api/auth/session bleibt bei offener Bestätigung erreichbar, darf aber
    kein Bridge-Token ausstellen, und ein vorher ausgestelltes wird nicht eingelöst. Eine
    Kind-Session übernimmt die Grundlage der Eltern-Session, nicht den Ort der Einlösung."""
    from app.api.routes.auth import _location_reconfirm_open
    from app.core.security import parse_session_token
    from app.services import domain_bridge_service
    from app.services.auth_service import AuthService

    user, record, token = _setup(db, "loc-bridge@example.com")
    bridge = domain_bridge_service.create_bridge_token(user.id, "verein.example", parent_sid=str(record.id))
    assert _call(db, token, "192.0.2.44")[1] is None
    assert _location_reconfirm_open(db, record.id)
    assert AuthService().redeem_bridge_token(db, Response(), bridge, "verein.example") is False

    other, parent, _other_token = _setup(db, "loc-bridge-ok@example.com")
    ok = domain_bridge_service.create_bridge_token(other.id, "verein.example", parent_sid=str(parent.id))
    response = Response()
    marker = audit_context._client_ip.set("192.0.2.44")
    try:
        assert AuthService().redeem_bridge_token(db, response, ok, "verein.example")
    finally:
        audit_context._client_ip.reset(marker)
    from tests.test_auth_hardening import _session_token

    child = db.get(AuthSession, uuid.UUID(parse_session_token(_session_token(response))["sid"]))
    assert (child.country, child.asn) == ("CH", 3303)
