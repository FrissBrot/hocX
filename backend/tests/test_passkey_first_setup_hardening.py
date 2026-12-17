"""Ersteinrichtung des Passkeys im Anmeldevorgang (Security-Audit B-02, Rest in 1.17).

- Organisationskonto mit Passkey-Pflicht (Regel 1.15, Admin mit TOTP): wird das Konto während der
  Einrichtung gesperrt bzw. werden seine Sitzungen beendet, entsteht beim Abschluss kein Passkey.
- Die Einrichtung im Anmeldevorgang steht im Verlauf der Organisation (mit Stufe).
- Plattform-Admin: die Ersteinrichtung (nur Passwort) meldet sich sofort bei den anderen Ownern.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import select, text
from starlette.requests import Request

from app.auth_security import admin_action_alert
from app.core import rate_limit
from app.core.redis_client import get_redis_sync
from app.core.totp import current_totp_code
from app.models import AppUser, UserMfaFactor
from app.models.entities import PlatformAdmin
from app.schemas.admin import AdminLoginRequest
from app.schemas.mfa import TotpLoginVerifyRequest
from app.schemas.user import LoginRequest
from app.services import admin_mfa_service as admin_mfa_module
from app.services.admin_auth_service import AdminAuthService
from app.services.auth_service import AuthService
from app.services.mfa_service import MfaService
from tests.factories import make_mfa_enrolled_user, make_tenant
from tests.soft_passkey import SoftPasskey

PASSWORD = "correct horse battery staple"
HOST = "localhost"
ORIGIN = "http://localhost"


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


def _setup_ticket(db, email: str):
    """Admin mit TOTP, aber ohne Passkey (Regel 1.15): Passwort, TOTP -> Ticket «passkey_setup»."""
    tenant = make_tenant(db, f"Ersteinrichtung {email}")
    user, secret = make_mfa_enrolled_user(db, email=email, tenant_id=tenant.id, role_code="admin")
    user.first_login_at = datetime.now(UTC) - timedelta(days=30)
    db.flush()
    login = AuthService().login(db, Response(), LoginRequest(email=email, password=PASSWORD), request_host=HOST,
                                client_address="203.0.113.30", request=_req())
    pending = AuthService().verify_login_totp(db, Response(), TotpLoginVerifyRequest(ticket=login.mfa.ticket, code=current_totp_code(secret)))
    assert pending.authenticated is False and pending.mfa.status == "setup_required" and pending.mfa.passkey_required
    return user, pending.mfa.ticket


def _passkeys(db, user_id: int) -> list[UserMfaFactor]:
    return list(db.scalars(select(UserMfaFactor).where(UserMfaFactor.user_id == user_id, UserMfaFactor.factor_type == "webauthn")))


@pytest.mark.parametrize("change", ["sessions_revoked", "deactivated", "login_disabled"])
def test_setup_revoked_during_registration_leaves_no_passkey(db, change):
    user, ticket = _setup_ticket(db, f"b02-{change.replace('_', '-')}@example.com")
    service = MfaService()
    start = service.start_login_passkey_registration(db, ticket, request_host=HOST, request_origin=ORIGIN)
    credential = SoftPasskey().create(start.public_key, origin=ORIGIN)
    # Zwischen Start und Abschluss: Sitzungen beendet bzw. Konto gesperrt (z. B. durch eine andere Admin-Person)
    account = db.get(AppUser, user.id)
    if change == "sessions_revoked":
        account.session_revoke_at = datetime.now(UTC)
    elif change == "deactivated":
        account.is_active = False
    else:
        account.login_enabled = False
    db.flush()
    with pytest.raises(HTTPException) as exc:
        service.complete_login_passkey_registration(db, flow_token=start.flow_token, label=None, credential=credential)
    assert exc.value.status_code in (401, 403)
    assert _passkeys(db, user.id) == []


def test_totp_setup_in_login_also_checks_the_ticket_before_storing(db):
    from app.core.security import build_current_user
    from tests.factories import make_app_user

    tenant = make_tenant(db, "Ersteinrichtung TOTP")
    tenant.require_mfa = True
    user = make_app_user(db, "b02-totp@example.com", password=PASSWORD, tenant_id=tenant.id, role_code="writer")
    db.flush()
    service = MfaService()
    pending = service.prepare_login(db, user=user, current_user=build_current_user(db, user), request_host=HOST)
    assert pending.status == "setup_required" and pending.can_add_totp
    start = service.start_login_totp_enrollment(db, pending.ticket)
    db.get(AppUser, user.id).session_revoke_at = datetime.now(UTC)
    db.flush()
    with pytest.raises(HTTPException) as exc:
        service.complete_login_totp_enrollment(db, flow_token=start.flow_token, code=current_totp_code(start.secret), label=None)
    assert exc.value.status_code == 401
    assert list(db.scalars(select(UserMfaFactor).where(UserMfaFactor.user_id == user.id))) == []


def test_setup_in_login_is_audited_with_its_stage(db):
    user, ticket = _setup_ticket(db, "b02-audit@example.com")
    service = MfaService()
    start = service.start_login_passkey_registration(db, ticket, request_host=HOST, request_origin=ORIGIN)
    context = service.complete_login_passkey_registration(
        db, flow_token=start.flow_token, label=None, credential=SoftPasskey().create(start.public_key, origin=ORIGIN),
    )
    assert context.user.id == user.id and len(_passkeys(db, user.id)) == 1
    row = db.execute(text(
        "SELECT tenant_id, details_json FROM audit_log WHERE action = 'user.passkey_enrolled' AND actor_user_id = :u ORDER BY id DESC LIMIT 1"
    ), {"u": user.id}).first()
    assert row is not None and row.tenant_id == user.tenant_id
    assert row.details_json == {"during": "login", "stage": "after_factor"}


def test_platform_admin_first_setup_alerts_the_other_owners(db, monkeypatch):
    from app.core.security import hash_password

    rp_id = "admin.hocx.example"
    monkeypatch.setattr(admin_mfa_module.settings, "traefik_admin_domain", rp_id)
    admin = PlatformAdmin(email="b02-owner@example.com", password_hash=hash_password(PASSWORD), display_name="Neu Owner",
                          role="owner", passkey_setup_until=datetime.now(UTC) + timedelta(hours=1))
    db.add(admin)
    db.flush()
    alerts: list[tuple[str, int | None, str | None]] = []
    monkeypatch.setattr(admin_action_alert, "alert", lambda db, action, *, actor=None, target_admin=None, **kw: alerts.append(
        (action, actor.admin_id if actor is not None else None, target_admin)) or True)
    service = AdminAuthService()
    pending = service.login(db, Response(), AdminLoginRequest(email=admin.email, password=PASSWORD))
    assert pending.mfa.status == "setup_required"
    start = service.start_login_passkey_setup(db, ticket=pending.mfa.ticket, request_host=None, request_origin=f"https://{rp_id}")
    session = service.complete_login_passkey_setup(
        db, Response(), flow_token=start.flow_token, label=None, credential=SoftPasskey().create(start.public_key, origin=f"https://{rp_id}"),
    )
    assert session.authenticated is True
    assert alerts == [("admin_passkey_added", admin.id, "Neu Owner")]
