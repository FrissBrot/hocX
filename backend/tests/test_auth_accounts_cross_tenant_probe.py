"""Regressionstest Mandantentrennung: ein Administrator eines fremden
Mandanten ruft Konto-, Rollen-, Faktor-, Sitzungs- und Geräte-Routen mit IDs des Besitzers auf.
Erwartet: dieselbe Antwort wie bei zufälligen, unbekannten IDs (kein Treffer, kein Existenz-Orakel),
und der Besitzer bleibt unverändert."""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
from app.models import AppUser, AuthKnownDevice, UserMfaFactor
from app.models.auth_security_entities import AuthSession
from tests.factories import make_app_user, make_current_user, make_mfa_enrolled_user, make_tenant

ROUTES = [
    ("GET", "/api/users/{U}", None),
    ("PATCH", "/api/users/{U}", {"is_active": False}),
    ("DELETE", "/api/users/{U}", None),
    ("GET", "/api/users/{U}/mfa", None),
    ("DELETE", "/api/users/{U}/mfa/factors/{F}", None),
    ("POST", "/api/users/{U}/mfa/passkey-reset-link", None),
    ("POST", "/api/users/{U}/mfa/support-reset/cancel", None),
    ("PUT", "/api/users/{U}/roles", {"role_ids": ["{R}"]}),
    ("GET", "/api/users/{U}/access-preview", None),
    ("PATCH", "/api/roles/{R}", {"name": "fremd"}),
    ("DELETE", "/api/roles/{R}", None),
    ("POST", "/api/auth-security/accounts/{U}/revoke-sessions", None),
    ("DELETE", "/api/users/me/mfa/factors/{F}", None),
    ("DELETE", "/api/users/me/devices/{D}", None),
    ("DELETE", "/api/users/me/sessions/{S}", None),
]


def _fill(value, ids):
    if isinstance(value, str):
        for key, real in ids.items():
            value = value.replace("{" + key + "}", str(real))
        return value
    if isinstance(value, list):
        return [_fill(item, ids) for item in value]
    if isinstance(value, dict):
        return {key: _fill(item, ids) for key, item in value.items()}
    return value


def _call(client, method, path, body, ids):
    response = client.request(method, _fill(path, ids), json=_fill(body, ids) if body is not None else None)
    try:
        detail = response.json().get("detail") if response.headers.get("content-type", "").startswith("application/json") else None
    except ValueError:
        detail = None
    return response.status_code, detail


@pytest.fixture()
def world(db):
    from app.models import TenantRole

    owner = make_tenant(db, "Besitzer")
    other = make_tenant(db, "Fremd")
    victim, _secret = make_mfa_enrolled_user(db, "opfer-probe@example.com", tenant_id=owner.id, role_code="writer")
    factor = db.scalar(select(UserMfaFactor).where(UserMfaFactor.user_id == victim.id))
    role = db.scalar(select(TenantRole).where(TenantRole.tenant_id == owner.id).limit(1))
    device = AuthKnownDevice(tenant_id=owner.id, user_id=victim.id, device_hash="h" * 16)
    db.add(device)
    attacker = make_app_user(db, "angreifer-probe@example.com", tenant_id=other.id, role_code="admin")
    db.commit()
    session_row = db.scalar(select(AuthSession).where(AuthSession.user_id == victim.id).limit(1))
    user = make_current_user(other.id, role="admin", user_id=attacker.id)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield TestClient(app, raise_server_exceptions=False), {
            "U": victim.public_id, "F": factor.public_id, "R": role.public_id, "D": device.public_id,
            "S": session_row.public_id if session_row is not None else uuid.uuid4(),
        }, victim
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


def test_foreign_admin_gets_same_answer_as_for_unknown_ids(db, world):
    client, real, victim = world
    victim_id = victim.id
    unknown = {key: uuid.uuid4() for key in real}
    bad = []
    for method, path, body in ROUTES:
        got = _call(client, method, path, body, real)
        expected = _call(client, method, path, body, unknown)
        if got != expected or not 400 <= got[0] < 500:
            bad.append((method, path, got, expected))
    assert not bad, bad
    db.expire_all()
    row = db.get(AppUser, victim_id)
    assert row is not None and row.is_active and row.session_revoke_at is None
    assert db.scalar(select(AuthKnownDevice.revoked_at).where(AuthKnownDevice.user_id == victim_id)) is None
