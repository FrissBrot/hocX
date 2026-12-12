"""WebAuthn-Härtung 1.15 (B-03, B-04).

B-04 (Kern, app/core/webauthn.py): Zeremonie aus fremdem Kontext (crossOrigin/topOrigin) abgelehnt,
Zählerregel nach WebAuthn L3 (sobald ein Zähler nicht 0 ist, muss er steigen), Backup-Flags BE/BS
geprüft und gespeichert, BE je Schlüssel fest.

B-03 (Organisationskonten, app/services/mfa_service.py, step_up_service.py): Vorgang einmalig
verbraucht (kein zweiter Versuch mit derselben Challenge), zurückgelaufener Zähler sperrt den
Passkey, keine Prüfdetails in der Antwort.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives import serialization
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import rate_limit
from app.core.config import settings
from app.core.db import get_db
from app.core.redis_client import get_redis_sync
from app.core.webauthn import SignCountError, WebauthnError, register_credential, verify_assertion
from app.models import UserMfaFactor
from tests.factories import make_app_user, make_tenant
from tests.soft_passkey import SoftPasskey

ORIGIN = "https://verein.example.test"
RP_ID = "verein.example.test"
CHALLENGE = "challenge-123"
PASSWORD = "correct horse battery staple"
HOST = "app.example.test"


def _pem(key: SoftPasskey) -> str:
    return key.private_key.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()


def _register(key: SoftPasskey):
    credential = key.create({"challenge": CHALLENGE, "rp": {"id": RP_ID}}, origin=ORIGIN)
    return register_credential(credential, expected_challenge=CHALLENGE, expected_origin=ORIGIN, expected_rp_id=RP_ID)


def _assert(key: SoftPasskey, *, stored: int, stored_be: bool | None = None):
    credential = key.get({"challenge": CHALLENGE, "rpId": RP_ID}, origin=ORIGIN)
    return verify_assertion(
        credential, expected_challenge=CHALLENGE, expected_origin=ORIGIN, expected_rp_id=RP_ID,
        public_key_pem=_pem(key), stored_sign_count=stored, expected_credential_id=key.credential_id_b64,
        stored_backup_eligible=stored_be,
    )


# ── Kern (B-04) ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("extra", [{"crossOrigin": True}, {"topOrigin": "https://evil.example"}, {"crossOrigin": "yes"}])
def test_cross_origin_ceremony_is_rejected(extra):
    key = SoftPasskey()
    key.client_data_extra = extra
    with pytest.raises(WebauthnError):
        _register(key)
    key.client_data_extra = {}
    _register(key)
    key.client_data_extra = extra
    with pytest.raises(WebauthnError):
        _assert(key, stored=0)


def test_backup_flags_are_reported_and_bs_without_be_rejected():
    synced = SoftPasskey()
    synced.backup_eligible = synced.backup_state = True
    registered = _register(synced)
    assert registered.backup_eligible and registered.backup_state
    plain = _register(SoftPasskey())
    assert not plain.backup_eligible and not plain.backup_state

    broken = SoftPasskey()
    broken.backup_state = True
    with pytest.raises(WebauthnError):
        _register(broken)


def test_backup_eligibility_is_fixed_per_credential():
    key = SoftPasskey()
    _register(key)
    with pytest.raises(WebauthnError):
        _assert(key, stored=0, stored_be=True)
    assert _assert(key, stored=1, stored_be=False).backup_eligible is False


def test_counter_rule_follows_webauthn_l3():
    key = SoftPasskey()
    _register(key)
    # Zähler steigt: ok
    assert _assert(key, stored=0).sign_count == 1
    # Gespeichert > 0, Authenticator meldet 0 (bisher durchgelassen): möglicher Klon
    key.counter_fixed = 0
    with pytest.raises(SignCountError):
        _assert(key, stored=5)
    # Beide 0 (synchronisierter Passkey): zulässig
    assert _assert(key, stored=0).sign_count == 0
    # Zähler gleich: Klon
    key.counter_fixed = 5
    with pytest.raises(SignCountError):
        _assert(key, stored=5)


# ── Organisationskonten (B-03) ──────────────────────────────────────────


def _flush() -> None:
    client = get_redis_sync()
    for pattern in ("ratelimit:*", "authsec:*", "authblock:*", "mfa:flow:*", "domain_bridge_*"):
        for key in client.scan_iter(pattern):
            client.delete(key)
    rate_limit.local_window.clear()


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    _flush()
    monkeypatch.setattr(settings, "traefik_domain", HOST)
    yield
    _flush()


@pytest.fixture
def client(db, monkeypatch):
    from app.core import geoip
    from app.main import app

    monkeypatch.setattr(geoip, "country_for", lambda ip: "CH" if ip else None)
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app, base_url=f"https://{HOST}", raise_server_exceptions=True, client=("203.0.113.44", 40000))
    app.dependency_overrides.pop(get_db, None)


def _user_with_passkey(db, email: str, *, sign_count: int = 0):
    tenant = make_tenant(db)
    user = make_app_user(db, email=email, password=PASSWORD, tenant_id=tenant.id, role_code="writer")
    user.first_login_at = datetime.now(UTC) - timedelta(days=30)
    key = SoftPasskey()
    key.sign_count = sign_count
    factor = UserMfaFactor(
        user_id=user.id, factor_type="webauthn", label="Laptop", webauthn_credential_id=key.credential_id_b64,
        webauthn_public_key_pem=_pem(key), webauthn_sign_count=sign_count, webauthn_rp_id=HOST,
    )
    db.add(factor)
    user.preferred_mfa_factor_type = "webauthn"
    db.flush()
    return user, key, factor


def _start(client: TestClient, email: str) -> dict:
    first = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert first.status_code == 200, first.text
    start = client.post("/api/auth/mfa/passkeys/assertion/start", json={"ticket": first.json()["mfa"]["ticket"]})
    assert start.status_code == 200, start.text
    return start.json()


def test_login_challenge_is_consumed_by_the_first_attempt(db, client):
    user, key, factor = _user_with_passkey(db, "b03-once@example.com")
    body = _start(client, user.email)
    wrong = SoftPasskey()
    wrong.credential_id = key.credential_id  # gleiche ID, falscher Schlüssel
    failed = client.post("/api/auth/mfa/passkeys/assertion/verify", json={"flow_token": body["flow_token"], "credential": wrong.get(body["public_key"], origin=f"https://{HOST}")})
    assert failed.status_code == 401
    assert failed.json()["detail"]["code"] == "passkey_invalid"
    # Keine Prüfdetails (z. B. «signature verification failed») in der Antwort
    assert "signature" not in failed.text.lower()
    # Derselbe Vorgang taugt kein zweites Mal, auch nicht mit dem richtigen Schlüssel
    again = client.post("/api/auth/mfa/passkeys/assertion/verify", json={"flow_token": body["flow_token"], "credential": key.get(body["public_key"], origin=f"https://{HOST}")})
    assert again.status_code == 401
    assert again.json()["detail"]["code"] == "mfa_flow_expired"


def test_successful_login_stores_backup_flags(db, client):
    user, key, factor = _user_with_passkey(db, "b04-flags@example.com")
    key.backup_eligible = key.backup_state = True
    body = _start(client, user.email)
    ok = client.post("/api/auth/mfa/passkeys/assertion/verify", json={"flow_token": body["flow_token"], "credential": key.get(body["public_key"], origin=f"https://{HOST}")})
    assert ok.status_code == 200, ok.text
    db.refresh(factor)
    assert factor.webauthn_backup_eligible is True and factor.webauthn_backup_state is True
    overview = client.get("/api/users/me/mfa")
    assert overview.status_code == 200, overview.text
    read = overview.json()["factors"][0]
    assert read["backup_eligible"] is True and read["backup_state"] is True and read["locked"] is False


def test_counter_rollback_locks_the_passkey(db, client):
    user, key, factor = _user_with_passkey(db, "b03-clone@example.com", sign_count=10)
    key.counter_fixed = 3
    body = _start(client, user.email)
    failed = client.post("/api/auth/mfa/passkeys/assertion/verify", json={"flow_token": body["flow_token"], "credential": key.get(body["public_key"], origin=f"https://{HOST}")})
    assert failed.status_code == 401
    assert failed.json()["detail"]["code"] == "passkey_invalid"
    db.refresh(factor)
    assert factor.locked_at is not None
    # Gesperrter Passkey meldet nicht mehr an (einziger Faktor: Login endet mit passkey_locked)
    first = client.post("/api/auth/login", json={"email": user.email, "password": PASSWORD})
    assert first.status_code == 403
    assert first.json()["detail"]["code"] == "passkey_locked"
    assert db.scalar(select(UserMfaFactor.locked_at).where(UserMfaFactor.id == factor.id)) is not None


def test_only_locked_passkey_blocks_login_instead_of_new_setup(db, client):
    """Gesperrter einziger Passkey: kein Rückfall auf «ohne Faktor» bzw. Neueinrichtung mit dem
    Passwort allein - der Zugang wird von einem Admin zurückgesetzt."""
    user, key, factor = _user_with_passkey(db, "b03-locked-only@example.com")
    factor.locked_at = datetime.now(UTC)
    db.flush()
    first = client.post("/api/auth/login", json={"email": user.email, "password": PASSWORD})
    assert first.status_code == 403, first.text
    assert first.json()["detail"]["code"] == "passkey_locked"


def test_locked_passkey_does_not_count_as_passkey(db, client):
    from app.core import passkey_policy

    user, key, factor = _user_with_passkey(db, "b03-locked-count@example.com")
    assert passkey_policy.has_passkey(db, user.id)
    factor.locked_at = datetime.now(UTC)
    db.flush()
    assert not passkey_policy.has_passkey(db, user.id)
