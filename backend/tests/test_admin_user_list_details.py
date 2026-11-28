"""Benutzersuche im Plattform-Admin (1.7): letzte Anmeldung, Faktor-Art und offene Einladung je Zeile
aus vorhandenen Daten (auth_event, user_mfa_factor, account_token)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from app.models import AccountToken, UserMfaFactor
from app.models.auth_security_entities import AuthEvent
from app.services.admin_user_service import AdminUserService
from tests.factories import make_app_user, make_tenant


def test_list_users_reports_last_login_factor_kinds_and_pending_invite(db):
    tenant = make_tenant(db, "zzuserdetails Verein")
    active = make_app_user(db, "zzuserdetails.a@example.com", tenant_id=tenant.id, first_name="Ada", last_name="Aktiv")
    invited = make_app_user(db, "zzuserdetails.b@example.com", tenant_id=tenant.id, first_name="Ben", last_name="Neu")
    invited.login_enabled = False
    now = datetime.now(UTC)
    earlier, latest = now - timedelta(days=3), now - timedelta(hours=2)
    for ts, event_type, outcome in ((earlier, "login.success", "success"), (latest, "login.success", "success"), (now, "login.failure", "failure")):
        db.add(AuthEvent(ts=ts, event_type=event_type, outcome=outcome, actor_kind="user", actor_user_id=active.id, tenant_id=tenant.id))
    db.add(UserMfaFactor(user_id=active.id, factor_type="totp", label="t", secret_encrypted="x", totp_last_counter=0))
    db.add(UserMfaFactor(user_id=active.id, factor_type="webauthn", label="k", webauthn_credential_id="c" + uuid.uuid4().hex, webauthn_public_key_pem="pem"))
    db.add(AccountToken(tenant_id=tenant.id, user_id=invited.id, purpose="invite", token_hash="h" + uuid.uuid4().hex, expires_at=now + timedelta(days=7)))
    # Abgelaufene Einladung an ein Konto mit Login: zählt nicht.
    db.add(AccountToken(tenant_id=tenant.id, user_id=active.id, purpose="invite", token_hash="h" + uuid.uuid4().hex, expires_at=now - timedelta(days=1)))
    db.flush()

    page = AdminUserService().list_users(db, q="zzuserdetails", limit=50)
    rows = {row.email: row for row in page.items}
    ada, ben = rows["zzuserdetails.a@example.com"], rows["zzuserdetails.b@example.com"]
    # Letzte ERFOLGREICHE Anmeldung, nicht der spätere Fehlversuch.
    assert abs((ada.last_login_at - latest).total_seconds()) < 1
    assert (ada.mfa_passkey_count, ada.mfa_totp, ada.invite_pending) == (1, True, False)
    assert (ben.last_login_at, ben.mfa_passkey_count, ben.mfa_totp, ben.invite_pending) == (None, 0, False, True)


def test_list_users_details_only_for_the_requested_page(db):
    tenant = make_tenant(db, "zzuserpage Verein")
    for index in range(3):
        make_app_user(db, f"zzuserpage.{index}@example.com", tenant_id=tenant.id)
    page = AdminUserService().list_users(db, q="zzuserpage", limit=2, offset=1)
    assert page.total == 3 and len(page.items) == 2
    assert AdminUserService().list_users(db, q="zzuserpage-gibt-es-nicht").items == []
