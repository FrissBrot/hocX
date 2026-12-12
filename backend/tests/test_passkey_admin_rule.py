"""Passkey-Pflicht für Admins (1.15, Entscheid 10.12.2026), app/core/passkey_policy.py.

- Fest und nicht abschaltbar: Konto mit einem Recht mit ``requires_passkey`` (alle Verwaltungsrechte
  mit MFA-Pflicht) oder einer Rolle mit MFA-Schalter meldet sich nur mit Passkey an.
- Keine Frist (0 Tage): bestehendes Konto ohne Passkey richtet ihn nach dem bisherigen Faktor ein,
  bevor es eine Sitzung gibt; laufende Sitzungen ohne Passkey enden.
- Nicht betroffen: MFA-Pflicht über die Klassifizierung und «MFA für alle Logins».
- Zweiter Passkey direkt nach dem ersten ohne Abkühlung, nur in der Sitzung aus dieser Anmeldung.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import Response
from sqlalchemy import select
from starlette.requests import Request

from app.auth_security import sessions
from app.core import passkey_policy, rate_limit
from app.core.permissions import CATALOG, requires_passkey
from app.core.redis_client import get_redis_sync
from app.core.security import build_current_user, create_session_token, get_optional_current_user
from app.core.totp import current_totp_code
from app.models import TenantRole, UserMfaFactor
from app.schemas.mfa import TotpLoginVerifyRequest
from app.schemas.user import LoginRequest
from app.services.auth_service import AuthService
from app.services.mfa_service import MfaService
from tests.factories import make_mfa_enrolled_user, make_tenant

PASSWORD = "correct horse battery staple"


@pytest.fixture(autouse=True)
def _clean():
    client = get_redis_sync()
    for pattern in ("ratelimit:*", "authsec:*", "authblock:*", "mfa:flow:*"):
        for key in client.scan_iter(pattern):
            client.delete(key)
    rate_limit.local_window.clear()
    yield


def _req() -> Request:
    return Request({"type": "http", "method": "POST", "path": "/api/auth/login", "query_string": b"", "headers": []})


def _login(db, email: str):
    return AuthService().login(db, Response(), LoginRequest(email=email, password=PASSWORD), request_host="localhost", client_address="203.0.113.21", request=_req())


def _add_passkey(db, user_id: int, *, created_at: datetime | None = None) -> UserMfaFactor:
    factor = UserMfaFactor(
        user_id=user_id, factor_type="webauthn", webauthn_credential_id="c" + uuid.uuid4().hex,
        webauthn_public_key_pem="pem", webauthn_rp_id="localhost", webauthn_sign_count=0,
    )
    if created_at is not None:
        factor.created_at = created_at
    db.add(factor)
    db.flush()
    return factor


def _role(db, tenant_id: int, key: str) -> TenantRole:
    return db.scalar(select(TenantRole).where(TenantRole.tenant_id == tenant_id, TenantRole.system_key == key))


def test_catalog_marks_every_mfa_permission_as_passkey():
    mfa = {key for key, definition in CATALOG.items() if definition.requires_mfa}
    passkey = {key for key, definition in CATALOG.items() if definition.requires_passkey}
    assert passkey == mfa and passkey
    assert requires_passkey(["access.manage"]) and not requires_passkey(["meetings.read"])


def test_admin_is_passkey_only_without_any_tenant_switch(db):
    tenant = make_tenant(db, "Regel Admin")
    admin, _ = make_mfa_enrolled_user(db, email="rule-admin@example.com", tenant_id=tenant.id, role_code="admin")
    writer, _ = make_mfa_enrolled_user(db, email="rule-writer@example.com", tenant_id=tenant.id, role_code="writer")
    assert not tenant.require_passkey
    assert passkey_policy.account_requires_passkey(db, admin.id)
    assert passkey_policy.rule_requires_passkey(db, admin.id)
    assert not passkey_policy.account_requires_passkey(db, writer.id)


def test_role_mfa_switch_means_passkey_but_classification_does_not(db):
    tenant = make_tenant(db, "Regel Rolle")
    writer, _ = make_mfa_enrolled_user(db, email="rule-role@example.com", tenant_id=tenant.id, role_code="writer")
    role = _role(db, tenant.id, "writer")
    # Klassifizierung ab «vertraulich» verlangt MFA (K1), aber keinen Passkey
    role.max_classification = 2
    db.flush()
    assert MfaService().user_requires_mfa(db, writer.id)
    assert not passkey_policy.account_requires_passkey(db, writer.id)
    role.require_mfa = True
    db.flush()
    assert passkey_policy.account_requires_passkey(db, writer.id)
    # «MFA für alle Logins» der Organisation macht keinen Passkey zur Pflicht
    role.require_mfa = False
    tenant.require_mfa = True
    db.flush()
    assert not passkey_policy.account_requires_passkey(db, writer.id)


def test_existing_admin_with_totp_has_no_grace_and_sets_up_a_passkey_after_the_factor(db):
    tenant = make_tenant(db, "Regel Frist")
    admin, secret = make_mfa_enrolled_user(db, email="rule-grace@example.com", tenant_id=tenant.id, role_code="admin")
    admin.first_login_at = datetime.now(UTC) - timedelta(days=60)
    db.flush()
    assert passkey_policy.passkey_grace_until(db, admin.id) is None
    assert passkey_policy.passkey_setup_due(db, admin.id)
    result = _login(db, admin.email)
    assert result.mfa.passkey_required and result.mfa.passkey_grace_until is None
    pending = AuthService().verify_login_totp(db, Response(), TotpLoginVerifyRequest(ticket=result.mfa.ticket, code=current_totp_code(secret)))
    assert pending.authenticated is False
    assert pending.mfa.status == "setup_required" and pending.mfa.passkey_required and pending.mfa.can_add_totp is False


def test_admin_session_without_passkey_ends(db):
    tenant = make_tenant(db, "Regel Sitzung")
    admin, _ = make_mfa_enrolled_user(db, email="rule-session@example.com", tenant_id=tenant.id, role_code="admin")
    _add_passkey(db, admin.id)
    totp_session = sessions.create(db, user_id=admin.id, tenant_id=tenant.id, mfa=True, amr=["pwd", "totp"])
    passkey_session = sessions.create(db, user_id=admin.id, tenant_id=tenant.id, mfa=True, amr=["pwd", "passkey"])
    totp_token = create_session_token(admin.id, mfa_verified=True, sid=str(totp_session.id), expires_at=totp_session.expires_at)
    passkey_token = create_session_token(admin.id, mfa_verified=True, sid=str(passkey_session.id), expires_at=passkey_session.expires_at)
    db.commit()
    assert get_optional_current_user(request=None, db=db, session_cookie=totp_token) is None
    assert get_optional_current_user(request=None, db=db, session_cookie=passkey_token) is not None


def test_policy_overview_counts_admins_under_the_rule(db):
    tenant = make_tenant(db, "Regel Zähler")
    admin, _ = make_mfa_enrolled_user(db, email="rule-count@example.com", tenant_id=tenant.id, role_code="admin")
    make_mfa_enrolled_user(db, email="rule-count-writer@example.com", tenant_id=tenant.id, role_code="writer")
    actor = build_current_user(db, admin, mfa_verified=True)
    policy = MfaService().get_tenant_policy(db, actor)
    assert policy.passkey_logins_total == 1 and policy.passkey_logins_without == 1
    assert policy.capable_admins == 1


def test_second_passkey_skips_cooldown_only_in_the_session_after_the_first(db):
    tenant = make_tenant(db, "Regel Zweiter")
    admin, _ = make_mfa_enrolled_user(db, email="rule-second@example.com", tenant_id=tenant.id, role_code="admin")
    # Nur ein frischer Passkey (Login-Einrichtung), TOTP entfernt
    db.execute(UserMfaFactor.__table__.delete().where(UserMfaFactor.user_id == admin.id))
    _add_passkey(db, admin.id, created_at=datetime.now(UTC) - timedelta(minutes=2))
    service = MfaService()
    new_session = sessions.create(db, user_id=admin.id, tenant_id=tenant.id, mfa=True, amr=["pwd", "passkey"])
    actor = build_current_user(db, admin, mfa_verified=True)
    actor.session_id = new_session.id
    assert service._second_passkey_window(db, actor)
    # Sitzung älter als der Passkey: keine Ausnahme
    new_session.created_at = datetime.now(UTC) - timedelta(minutes=10)
    db.flush()
    assert not service._second_passkey_window(db, actor)
