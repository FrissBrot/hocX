"""Bekanntes Gerät über echte HTTP-Anfragen (Patch 1.12.2): wer sich vom selben Browser erneut
anmeldet, bekommt keinen Hinweis «Anmeldung von einem neuen Gerät».

Über den TestClient (httpx-Cookie-Jar, https, Secure-Cookies mit __Host--Präfix wie produktiv):
Passwort + Passkey bzw. nur Passwort, Abmelden dazwischen, verlorenes Gerätecookie im vertrauten
Umfeld (devices.familiar_context) und jede Abweichung davon.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives import serialization
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.core import rate_limit
from app.core.config import settings
from app.core.db import get_db
from app.core.redis_client import get_redis_sync
from app.auth_security import devices
from app.models import AuthEvent, AuthKnownDevice, AuthSession, Notification, UserMfaFactor
from tests.factories import make_app_user, make_tenant
from tests.soft_passkey import SoftPasskey

PASSWORD = "correct horse battery staple"
HOST = "app.example.test"


def _flush() -> None:
    client = get_redis_sync()
    for pattern in ("ratelimit:*", "authsec:*", "authblock:*", "mfa:flow:*", "domain_bridge_*"):
        for key in client.scan_iter(pattern):
            client.delete(key)
    rate_limit.local_window.clear()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    _flush()
    # Wie produktiv: Secure-Cookies mit __Host--Präfix, feste Hauptdomain (Passkey-RP-ID)
    monkeypatch.setattr(settings, "auth_secure_cookies", True)
    monkeypatch.setattr(settings, "traefik_domain", HOST)
    yield
    _flush()


@pytest.fixture
def browser(db, monkeypatch):
    """Neuer «Browser» (eigener Cookie-Jar) je Aufruf, wahlweise aus einem anderen Netz."""
    from app.core import geoip
    from app.main import app

    monkeypatch.setattr(geoip, "country_for", lambda ip: "CH" if ip else None)
    app.dependency_overrides[get_db] = lambda: db

    def make(ip: str = "203.0.113.44") -> TestClient:
        return TestClient(app, base_url=f"https://{HOST}", raise_server_exceptions=True, client=(ip, 40000))

    yield make
    app.dependency_overrides.pop(get_db, None)


CHROME = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:133.0) Gecko/20100101 Firefox/133.0"


def _user(db, email: str, *, passkey: bool = True):
    tenant = make_tenant(db)
    user = make_app_user(db, email=email, password=PASSWORD, tenant_id=tenant.id, role_code="writer")
    user.first_login_at = datetime.now(UTC) - timedelta(days=30)
    key = None
    if passkey:
        key = SoftPasskey()
        pem = key.private_key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        db.add(UserMfaFactor(
            user_id=user.id, factor_type="webauthn", label="Laptop", webauthn_credential_id=key.credential_id_b64,
            webauthn_public_key_pem=pem, webauthn_sign_count=0, webauthn_rp_id=HOST,
        ))
        user.preferred_mfa_factor_type = "webauthn"
    # Das Konto kennt schon ein anderes Gerät (sonst nie ein Hinweis)
    devices.remember(db, user_id=user.id, tenant_id=user.tenant_id, device_id=devices.new_device_id(), user_agent_family="Safari · iOS")
    db.flush()
    return user, key


def _login(client: TestClient, email: str, passkey: SoftPasskey | None, ua: str = CHROME):
    headers = {"User-Agent": ua}
    first = client.post("/api/auth/login", json={"email": email, "password": PASSWORD}, headers=headers)
    assert first.status_code == 200, first.text
    if passkey is None:
        assert first.json()["authenticated"], first.text
        return first
    ticket = first.json()["mfa"]["ticket"]
    start = client.post("/api/auth/mfa/passkeys/assertion/start", json={"ticket": ticket}, headers=headers)
    assert start.status_code == 200, start.text
    body = start.json()
    credential = passkey.get(body["public_key"], origin=f"https://{HOST}")
    verify = client.post("/api/auth/mfa/passkeys/assertion/verify", json={"flow_token": body["flow_token"], "credential": credential}, headers=headers)
    assert verify.status_code == 200, verify.text
    return verify


def _mails(db, user) -> int:
    return len(db.scalars(select(Notification).where(Notification.recipient_id == user.id, Notification.kind == "security.login_new_device")).all())


def _devices(db, user) -> int:
    return len(db.scalars(select(AuthKnownDevice).where(AuthKnownDevice.user_id == user.id, AuthKnownDevice.revoked_at.is_(None))).all())


def test_relogin_from_the_same_browser_keeps_the_device(db, browser):
    """Passwort + Passkey, abmelden, zweimal wieder anmelden: ein Gerät, ein Hinweis."""
    user, passkey = _user(db, "same-browser@example.com")
    client = browser()
    first = _login(client, user.email, passkey)
    cookie = next(header for header in first.headers.get_list("set-cookie") if header.startswith("__Host-hocx_device="))
    assert "HttpOnly" in cookie and "Secure" in cookie and "Path=/" in cookie and "Domain" not in cookie and "Max-Age=7776000" in cookie
    assert _mails(db, user) == 1
    client.post("/api/auth/logout")
    assert client.cookies.get("__Host-hocx_device"), "Abmelden lässt das Gerätecookie stehen"
    _login(client, user.email, passkey)
    _login(client, user.email, passkey)
    assert _devices(db, user) == 2
    assert _mails(db, user) == 1


def test_lost_cookie_same_network_browser_and_country_sends_no_notice(db, browser):
    """Cookie weg (Browser löscht beim Schliessen, zweites Konto im selben Browser …): im vertrauten
    Umfeld mit zweitem Faktor kein weiterer Hinweis - das Gerät gilt trotzdem als neu."""
    user, passkey = _user(db, "lost-cookie@example.com")
    _login(browser(), user.email, passkey)
    assert _mails(db, user) == 1
    _login(browser(), user.email, passkey)
    _login(browser("203.0.113.99"), user.email, passkey)  # gleiches /24
    assert _mails(db, user) == 1
    assert _devices(db, user) == 4
    db.expire_all()
    event = db.scalars(
        select(AuthEvent).where(AuthEvent.actor_user_id == user.id, AuthEvent.event_type == "login.success").order_by(AuthEvent.id.desc())
    ).first()
    assert event.details["new_device"] is True and event.details["new_device_notice"] == "familiar_context"


@pytest.mark.parametrize(
    "change", ["network", "browser", "country", "no_second_factor", "security_logout", "forgotten_device", "session_revoke_at"],
)
def test_lost_cookie_outside_the_familiar_context_still_notifies(db, browser, monkeypatch, change):
    user, passkey = _user(db, f"notice-{change.replace('_', '-')}@example.com", passkey=change != "no_second_factor")
    _login(browser(), user.email, passkey)
    assert _mails(db, user) == 1
    ip, ua = "203.0.113.44", CHROME
    if change == "network":
        ip = "198.51.100.7"
    elif change == "browser":
        ua = FIREFOX
    elif change == "country":
        from app.core import geoip

        monkeypatch.setattr(geoip, "country_for", lambda ip: "DE")
    elif change == "security_logout":
        db.execute(update(AuthSession).where(AuthSession.user_id == user.id).values(revoked_at=datetime.now(UTC), revoked_reason="user_revoked_others"))
    elif change == "forgotten_device":
        row = db.scalars(select(AuthKnownDevice).where(AuthKnownDevice.user_id == user.id)).first()
        row.revoked_at = datetime.now(UTC)
    elif change == "session_revoke_at":
        # z. B. E-Mail-Wechsel oder Faktor-Reset: beendet Sitzungen nur über session_revoke_at
        user.session_revoke_at = datetime.now(UTC) - timedelta(seconds=5)
    db.flush()
    _login(browser(ip), user.email, passkey, ua=ua)
    assert _mails(db, user) == 2


def test_risky_login_in_the_familiar_context_still_notifies(db, browser):
    user, passkey = _user(db, "risky@example.com")
    client = browser()
    _login(client, user.email, passkey)
    assert _mails(db, user) == 1
    assert not devices.familiar_context(
        db, user_id=user.id, net_hash=db.scalars(select(AuthSession.ip_net_hash).where(AuthSession.user_id == user.id)).first(),
        user_agent_family="Chrome · Linux", country="CH", risk_level="normal", risk_reasons=["new_device", "unusual_hour"], mfa_verified=True,
    )
    assert not devices.familiar_context(
        db, user_id=user.id, net_hash=db.scalars(select(AuthSession.ip_net_hash).where(AuthSession.user_id == user.id)).first(),
        user_agent_family="Chrome · Linux", country="CH", risk_level="moderate", risk_reasons=["new_device"], mfa_verified=True,
    )
    assert devices.familiar_context(
        db, user_id=user.id, net_hash=db.scalars(select(AuthSession.ip_net_hash).where(AuthSession.user_id == user.id)).first(),
        user_agent_family="Chrome · Linux", country="CH", risk_level="normal", risk_reasons=["new_device"], mfa_verified=True,
    )


def test_prior_login_without_second_factor_does_not_make_the_context_familiar(db, browser):
    """Die frühere Anmeldung im selben Umfeld zählt nur mit zweitem Faktor (Security-Review L1)."""
    user, _none = _user(db, "prior-pwd@example.com", passkey=False)
    _login(browser(), user.email, None)
    assert _mails(db, user) == 1
    passkey = SoftPasskey()
    pem = passkey.private_key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
    db.add(UserMfaFactor(
        user_id=user.id, factor_type="webauthn", label="Laptop", webauthn_credential_id=passkey.credential_id_b64,
        webauthn_public_key_pem=pem, webauthn_sign_count=0, webauthn_rp_id=HOST,
    ))
    db.flush()
    _login(browser(), user.email, passkey)
    assert _mails(db, user) == 2
