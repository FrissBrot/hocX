"""Passkey-Pflicht je Organisation und Rolle (1.13, Bedrohungsmodell TM-01).

- Pflicht-Konto mit Passkey: Login und Step-up nur mit Passkey, der TOTP-Weg ist gesperrt
  (Umgehungsversuch: TOTP-Code direkt an /auth/mfa/totp/verify bzw. Step-up mit TOTP/Passwort).
- Bestehendes Konto ohne Passkey: Frist (Standard 3 Tage) mit bisherigem Faktor; danach nach dem
  Faktor erst Passkey einrichten (Login-Ticket «passkey_setup»), TOTP-Einrichtung im Login gesperrt.
- Sitzungen ohne Passkey eines Pflicht-Kontos enden (403 passkey_required).
- Einstellung: access.manage, frische Anmeldung, eigener Passkey nötig, Rollen nur des eigenen
  Mandanten, Audit.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import select, text
from starlette.requests import Request

from app.api.routes import users as users_route
from app.auth_security import sessions
from app.core import passkey_policy, rate_limit
from app.core.redis_client import get_redis_sync
from app.core.security import build_current_user, create_session_token, get_optional_current_user
from app.core.totp import current_totp_code
from app.models import AppUser, Tenant, TenantRole, UserMfaFactor, UserRole
from app.schemas.mfa import MfaTicketRequest, TenantPasskeyPolicyUpdate, TotpLoginVerifyRequest
from app.schemas.step_up import StepUpRequest
from app.schemas.user import LoginRequest
from app.services.auth_service import AuthService
from app.services.mfa_service import MfaService
from app.services.step_up_service import StepUpService
from tests.factories import confirmed, make_app_user, make_mfa_enrolled_user, make_tenant, unconfirmed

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
    return AuthService().login(db, Response(), LoginRequest(email=email, password=PASSWORD), request_host="localhost", client_address="203.0.113.20", request=_req())


def _add_passkey(db, user: AppUser) -> UserMfaFactor:
    factor = UserMfaFactor(
        user_id=user.id, factor_type="webauthn", label="Schlüssel", webauthn_credential_id="c" + uuid.uuid4().hex,
        webauthn_public_key_pem="pem", webauthn_rp_id="localhost", webauthn_sign_count=0,
    )
    db.add(factor)
    db.flush()
    return factor


def _role(db, tenant_id: int, key: str) -> TenantRole:
    return db.scalar(select(TenantRole).where(TenantRole.tenant_id == tenant_id, TenantRole.system_key == key))


def _existing(user: AppUser, db) -> AppUser:
    user.first_login_at = datetime.now(UTC) - timedelta(days=30)
    db.flush()
    return user


# ── Login ───────────────────────────────────────────────────────────────


def test_passkey_only_login_offers_no_totp_and_rejects_a_totp_code(db):
    tenant = make_tenant(db, "Passkey Pflicht")
    user, secret = make_mfa_enrolled_user(db, email="pk-only@example.com", tenant_id=tenant.id, role_code="writer")
    _add_passkey(db, user)
    tenant.require_passkey = True
    db.flush()
    result = _login(db, user.email)
    assert result.authenticated is False and result.mfa.status == "verification_required"
    assert [method.factor_type for method in result.mfa.available_methods] == ["webauthn"]
    assert result.mfa.default_factor_type == "webauthn" and result.mfa.passkey_required
    # Umgehungsversuch: TOTP direkt (AitM wählt den abphishbaren Faktor)
    with pytest.raises(HTTPException) as exc:
        AuthService().verify_login_totp(db, Response(), TotpLoginVerifyRequest(ticket=result.mfa.ticket, code=current_totp_code(secret)))
    assert exc.value.status_code == 403 and exc.value.detail["code"] == "passkey_required"


def test_without_policy_totp_stays_available(db):
    tenant = make_tenant(db, "Ohne Pflicht")
    user, secret = make_mfa_enrolled_user(db, email="pk-free@example.com", tenant_id=tenant.id, role_code="writer")
    _add_passkey(db, user)
    result = _login(db, user.email)
    assert {method.factor_type for method in result.mfa.available_methods} == {"totp", "webauthn"}
    done = AuthService().verify_login_totp(db, Response(), TotpLoginVerifyRequest(ticket=result.mfa.ticket, code=current_totp_code(secret)))
    assert done.authenticated


def test_role_policy_applies_only_to_holders_of_the_role(db):
    tenant = make_tenant(db, "Rollen Pflicht")
    writer, _ = make_mfa_enrolled_user(db, email="pk-writer@example.com", tenant_id=tenant.id, role_code="writer")
    reader, _ = make_mfa_enrolled_user(db, email="pk-reader@example.com", tenant_id=tenant.id, role_code="reader")
    _role(db, tenant.id, "writer").require_passkey = True
    db.flush()
    assert passkey_policy.account_requires_passkey(db, writer.id)
    assert not passkey_policy.account_requires_passkey(db, reader.id)
    # Passkey-Pflicht schliesst die MFA-Pflicht ein
    assert MfaService().user_requires_mfa(db, writer.id)


def test_existing_totp_account_has_grace_then_must_set_up_a_passkey(db):
    tenant = make_tenant(db, "Frist Passkey")
    user, secret = make_mfa_enrolled_user(db, email="pk-grace@example.com", tenant_id=tenant.id, role_code="writer")
    _existing(user, db)
    tenant.require_passkey = True
    db.flush()
    # In der Frist: TOTP wie bisher, mit Hinweis
    result = _login(db, user.email)
    assert result.mfa.passkey_required and result.mfa.passkey_grace_until is not None
    done = AuthService().verify_login_totp(db, Response(), TotpLoginVerifyRequest(ticket=result.mfa.ticket, code=current_totp_code(secret)))
    assert done.authenticated
    # Zeitreise: Frist abgelaufen
    user.passkey_grace_until = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    # derselbe Code noch einmal (Test): Zähler des Faktors zurücksetzen
    factor = db.scalar(select(UserMfaFactor).where(UserMfaFactor.user_id == user.id))
    factor.totp_last_counter = 0
    db.flush()
    result = _login(db, user.email)
    pending = AuthService().verify_login_totp(db, Response(), TotpLoginVerifyRequest(ticket=result.mfa.ticket, code=current_totp_code(secret)))
    assert pending.authenticated is False
    assert pending.mfa.status == "setup_required" and pending.mfa.passkey_required
    assert pending.mfa.can_add_totp is False and pending.mfa.can_add_passkey is True
    # Das Ticket erlaubt die Passkey-Einrichtung trotz bestehendem Faktor, aber keinen TOTP-Faktor
    MfaService().start_login_passkey_registration(db, pending.mfa.ticket, request_host="localhost", request_origin="http://localhost")
    with pytest.raises(HTTPException) as exc:
        MfaService().start_login_totp_enrollment(db, pending.mfa.ticket)
    assert exc.value.status_code == 403
    # Ein normales Login-Ticket (nur Passwort) darf keinen Passkey dazu registrieren (MAIN-SEC-001)
    plain = _login(db, user.email)
    with pytest.raises(HTTPException):
        MfaService().start_login_passkey_registration(db, plain.mfa.ticket, request_host="localhost", request_origin="http://localhost")


def test_new_account_without_factor_sets_up_only_a_passkey(db):
    tenant = make_tenant(db, "Neu Passkey")
    user = make_app_user(db, "pk-new@example.com", password=PASSWORD, tenant_id=tenant.id, role_code="writer")
    tenant.require_passkey = True
    db.flush()
    context_user = build_current_user(db, user)
    pending = MfaService().prepare_login(db, user=user, current_user=context_user, request_host="localhost")
    assert pending.status == "setup_required" and pending.passkey_required and pending.can_add_totp is False
    with pytest.raises(HTTPException) as exc:
        MfaService().start_login_totp_enrollment(db, pending.ticket)
    assert exc.value.detail["code"] == "passkey_required"


# ── Step-up ─────────────────────────────────────────────────────────────


def test_step_up_accepts_only_the_passkey(db):
    tenant = make_tenant(db, "Step-up Passkey")
    user, secret = make_mfa_enrolled_user(db, email="pk-stepup@example.com", tenant_id=tenant.id, role_code="writer")
    _add_passkey(db, user)
    tenant.require_passkey = True
    db.flush()
    record = sessions.create(db, user_id=user.id, tenant_id=tenant.id, mfa=True, amr=["pwd", "passkey"])
    current = build_current_user(db, user, mfa_verified=True)
    current.session_id = record.id
    options = StepUpService().options(db, current, "localhost")
    assert options.methods == ["passkey"] and options.passkey_required
    for request in (StepUpRequest(method="totp", code=current_totp_code(secret)), StepUpRequest(method="password", password=PASSWORD)):
        with pytest.raises(HTTPException) as exc:
            StepUpService().verify(db, Response(), current, request, request_host="localhost")
        assert exc.value.detail["code"] == "step_up_method_unavailable"


# ── Laufende Sitzungen ──────────────────────────────────────────────────


def test_session_without_passkey_ends_once_the_policy_applies(db):
    tenant = make_tenant(db, "Sitzung Passkey")
    user, _ = make_mfa_enrolled_user(db, email="pk-session@example.com", tenant_id=tenant.id, role_code="writer")
    _add_passkey(db, user)
    totp_session = sessions.create(db, user_id=user.id, tenant_id=tenant.id, mfa=True, amr=["pwd", "totp"])
    passkey_session = sessions.create(db, user_id=user.id, tenant_id=tenant.id, mfa=True, amr=["pwd", "passkey"])
    totp_token = create_session_token(user.id, mfa_verified=True, sid=str(totp_session.id), expires_at=totp_session.expires_at)
    passkey_token = create_session_token(user.id, mfa_verified=True, sid=str(passkey_session.id), expires_at=passkey_session.expires_at)
    db.commit()
    assert get_optional_current_user(request=None, db=db, session_cookie=totp_token) is not None
    tenant = db.get(Tenant, tenant.id)
    tenant.require_passkey = True
    db.commit()
    assert get_optional_current_user(request=None, db=db, session_cookie=totp_token) is None
    assert get_optional_current_user(request=None, db=db, session_cookie=passkey_token) is not None


# ── Einstellung ─────────────────────────────────────────────────────────


def _admin(db, tenant, email: str, *, passkey: bool):
    admin, _ = make_mfa_enrolled_user(db, email=email, tenant_id=tenant.id, role_code="admin")
    if passkey:
        _add_passkey(db, admin)
    actor = build_current_user(db, admin, mfa_verified=True)
    actor.auth_time = datetime.now(UTC)
    return admin, actor


def test_policy_is_audited_and_admins_are_already_under_the_rule(db):
    """Seit 1.15 gilt die Pflicht für Admins fest (Regel): der Schalter sperrt den Einschaltenden
    nicht zusätzlich aus, deshalb verlangt er keinen eigenen Passkey mehr vorab."""
    tenant = make_tenant(db, "Einstellung Passkey")
    _admin_row, actor = _admin(db, tenant, "pk-admin-ohne@example.com", passkey=False)
    assert passkey_policy.account_requires_passkey(db, actor.user_id)
    result = users_route.put_passkey_policy(TenantPasskeyPolicyUpdate(require_passkey=True), db=db, user=actor, confirmation=confirmed("tenant.security_policy"))
    assert result.require_passkey is True
    _admin2, actor2 = _admin(db, tenant, "pk-admin-mit@example.com", passkey=True)
    writer = _role(db, tenant.id, "writer")
    result = users_route.put_passkey_policy(TenantPasskeyPolicyUpdate(require_passkey=False, role_ids=[writer.public_id]), db=db, user=actor2, confirmation=confirmed("tenant.security_policy"))
    assert result.require_passkey is False and result.passkey_role_ids == [writer.public_id]
    assert db.get(TenantRole, writer.id).require_passkey is True
    details = db.scalar(text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'tenant.passkey_policy_updated' ORDER BY id DESC LIMIT 1"), {"t": tenant.id})
    assert details is not None and details["roles_added"]


def test_policy_rejects_foreign_roles_stale_login_and_missing_permission(db):
    tenant = make_tenant(db, "Eigene Rollen")
    other = make_tenant(db, "Fremde Rollen")
    _row, actor = _admin(db, tenant, "pk-admin-fremd@example.com", passkey=True)
    foreign_role = _role(db, other.id, "writer")
    with pytest.raises(HTTPException) as exc:
        users_route.put_passkey_policy(TenantPasskeyPolicyUpdate(require_passkey=False, role_ids=[foreign_role.public_id]), db=db, user=actor, confirmation=confirmed("tenant.security_policy"))
    assert exc.value.status_code == 400
    assert db.get(TenantRole, foreign_role.id).require_passkey is False
    actor.auth_time = datetime.now(UTC) - timedelta(hours=2)
    with pytest.raises(HTTPException) as exc:
        users_route.put_passkey_policy(TenantPasskeyPolicyUpdate(require_passkey=True), db=db, user=actor, confirmation=confirmed("tenant.security_policy"))
    assert exc.value.detail["code"] == "step_up_required"
    reader = make_app_user(db, "pk-reader-setting@example.com", tenant_id=tenant.id, role_code="reader")
    reader_actor = build_current_user(db, reader)
    reader_actor.auth_time = datetime.now(UTC)
    with pytest.raises(HTTPException) as exc:
        users_route.put_passkey_policy(TenantPasskeyPolicyUpdate(require_passkey=True), db=db, user=reader_actor, confirmation=confirmed("tenant.security_policy"))
    assert exc.value.status_code == 403
    assert db.get(Tenant, tenant.id).require_passkey is False


def test_last_passkey_cannot_be_removed_under_the_policy(db):
    tenant = make_tenant(db, "Letzter Passkey")
    user, _ = make_mfa_enrolled_user(db, email="pk-last@example.com", tenant_id=tenant.id, role_code="writer")
    factor = _add_passkey(db, user)
    tenant.require_passkey = True
    db.flush()
    current = build_current_user(db, user, mfa_verified=True)
    with pytest.raises(HTTPException) as exc:
        MfaService().delete_self_factor(db, current, factor.id)
    assert exc.value.detail["code"] == "passkey_last_required"
    assert db.scalar(select(UserRole).where(UserRole.user_id == user.id)) is not None


def test_weakening_the_policy_needs_confirmation_of_this_request(db):
    """Gestohlene Admin-Sitzung (frisch) hebt die Pflicht auf: ohne Bestätigung im Vorgang nicht."""
    tenant = make_tenant(db, "Abschwächen")
    _row, actor = _admin(db, tenant, "pk-admin-weaken@example.com", passkey=True)
    users_route.put_passkey_policy(TenantPasskeyPolicyUpdate(require_passkey=True), db=db, user=actor, confirmation=unconfirmed("tenant.security_policy"))
    assert db.get(Tenant, tenant.id).require_passkey is True
    with pytest.raises(HTTPException) as exc:
        users_route.put_passkey_policy(TenantPasskeyPolicyUpdate(require_passkey=False), db=db, user=actor, confirmation=unconfirmed("tenant.security_policy"))
    assert exc.value.detail["code"] == "action_confirmation_required"
    assert db.get(Tenant, tenant.id).require_passkey is True


# ── Security-Review Integration 1.13 ────────────────────────────────────


def test_new_first_passkey_confirms_under_the_policy_despite_cooldown(db):
    """M1: Pflicht-Konto mit TOTP-Bestand richtet den ersten Passkey ein (Abkühlung 24 h). Unter der
    Pflicht zählt TOTP nicht als «älterer Faktor» - der Passkey muss bestätigen können."""
    tenant = make_tenant(db, "Pflicht neuer Passkey")
    user, _secret = make_mfa_enrolled_user(db, email="pk-cool@example.com", tenant_id=tenant.id, role_code="writer")
    passkey = _add_passkey(db, user)
    passkey.cooldown_until = datetime.now(UTC) + timedelta(hours=23)
    tenant.require_passkey = True
    db.flush()
    record = sessions.create(db, user_id=user.id, tenant_id=tenant.id, mfa=True, amr=["pwd", "passkey"])
    current = build_current_user(db, user, mfa_verified=True)
    current.session_id = record.id
    service = StepUpService()
    assert service.options(db, current, "localhost").methods == ["passkey"]
    assert [factor.id for factor in service._factors(db, user.id, factor_type="webauthn")] == [passkey.id]
    started = service.start_passkey(db, current, request_host="localhost", request_origin="http://localhost")
    assert started.flow_token


def test_new_passkey_in_cooldown_does_not_confirm_without_policy(db):
    """TM-14 bleibt ohne Pflicht: der ältere TOTP bestätigt, der neue Passkey noch nicht."""
    tenant = make_tenant(db, "Ohne Pflicht neuer Passkey")
    user, _secret = make_mfa_enrolled_user(db, email="pk-cool-free@example.com", tenant_id=tenant.id, role_code="writer")
    passkey = _add_passkey(db, user)
    passkey.cooldown_until = datetime.now(UTC) + timedelta(hours=23)
    db.flush()
    service = StepUpService()
    assert service._factors(db, user.id, factor_type="webauthn") == []
    assert [factor.factor_type for factor in service._factors(db, user.id)] == ["totp"]


def test_weakening_via_roles_needs_confirmation(db):
    """M2: MFA-Pflicht einer Rolle abschalten, Rolle mit Pflicht löschen oder einem Konto entziehen
    schwächt wie die Organisations-Pflicht - Bestätigung im Vorgang. Verschärfen bzw. andere Rollen
    nicht."""
    from app.api.routes import roles as roles_route
    from app.schemas.role import RoleUpdate, UserRolesUpdate
    from app.schemas.user import UserUpdate

    tenant = make_tenant(db, "Rollen abschwächen")
    _admin_row, actor = _admin(db, tenant, "pk-roles-admin@example.com", passkey=False)
    member = make_app_user(db, "pk-roles-member@example.com", tenant_id=tenant.id, role_code="writer")
    writer = _role(db, tenant.id, "writer")
    writer.require_mfa = True
    db.flush()
    # Rolle entziehen (writer → reader): ohne Bestätigung abgelehnt, mit Bestätigung erlaubt
    reader = _role(db, tenant.id, "reader")
    with pytest.raises(HTTPException) as exc:
        roles_route.set_user_roles(member.public_id, UserRolesUpdate(role_ids=[reader.public_id]), db=db, user=actor,
                                   confirmation=unconfirmed("tenant.security_policy"))
    assert exc.value.detail["code"] == "action_confirmation_required"
    roles_route.set_user_roles(member.public_id, UserRolesUpdate(role_ids=[writer.public_id, reader.public_id]), db=db, user=actor,
                               confirmation=unconfirmed("tenant.security_policy"))  # nur hinzufügen: keine Bestätigung
    # MFA-Pflicht der Rolle abschalten
    with pytest.raises(HTTPException) as exc:
        roles_route.update_role(writer.public_id, RoleUpdate(require_mfa=False), db=db, user=actor, confirmation=unconfirmed("tenant.security_policy"))
    assert exc.value.detail["code"] == "action_confirmation_required"
    db.refresh(writer)
    assert writer.require_mfa is True
    roles_route.update_role(writer.public_id, RoleUpdate(require_mfa=False), db=db, user=actor, confirmation=confirmed("tenant.security_policy"))
    db.refresh(writer)
    assert writer.require_mfa is False
    # Verschärfen braucht keine Bestätigung
    roles_route.update_role(writer.public_id, RoleUpdate(require_mfa=True), db=db, user=actor, confirmation=unconfirmed("tenant.security_policy"))
    db.refresh(writer)
    assert writer.require_mfa is True
    # Über /users ebenso
    with pytest.raises(HTTPException) as exc:
        users_route.patch_user(member.public_id, UserUpdate(role_ids=[reader.public_id]),
                               db=db, user=actor, confirmation=unconfirmed("tenant.security_policy"))
    assert exc.value.detail["code"] == "action_confirmation_required"

