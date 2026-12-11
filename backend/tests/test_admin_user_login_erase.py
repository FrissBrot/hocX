"""Plattform-Admin: «Login entfernen» und «Person löschen (anonymisieren)» (POST /users/{id}/remove-login|erase)."""
from __future__ import annotations

import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.api.routes import admin as admin_routes
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.admin_step_up import PURPOSES, require_step_up
from app.core.db import get_db
from app.models import AppUser, PlatformAdmin, UserMfaFactor
from tests.factories import make_app_user, make_tenant


def _client(db, role: str = "owner") -> TestClient:
    admin = PlatformAdmin(email=f"le-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name="A", role=role, is_active=True)
    db.add(admin)
    db.flush()
    actor = CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name=admin.display_name, role=role)
    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/api/admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: actor
    for purpose in PURPOSES:
        app.dependency_overrides[require_step_up(purpose)] = lambda: actor
    return TestClient(app)


def _pair(db):
    tenant = make_tenant(db, "Org Login")
    admin = make_app_user(db, f"adm-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id, role_code="admin")
    user = make_app_user(db, f"usr-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id)
    db.flush()
    return admin, user


def test_remove_login_keeps_person_and_drops_credentials(db):
    _, user = _pair(db)
    db.add(UserMfaFactor(user_id=user.id, factor_type="totp", label="t", secret_encrypted="x", totp_last_counter=0))
    db.flush()
    public_id = user.public_id
    response = _client(db).post(f"/api/admin/users/{public_id}/remove-login")
    assert response.status_code == 204
    db.expire_all()
    kept = db.scalar(select(AppUser).where(AppUser.public_id == public_id))
    assert kept is not None and kept.login_enabled is False and kept.password_hash is None
    assert kept.session_revoke_at is not None
    assert db.scalar(select(func.count()).select_from(UserMfaFactor).where(UserMfaFactor.user_id == kept.id)) == 0


def test_remove_login_blocks_last_admin(db):
    admin, _ = _pair(db)
    response = _client(db).post(f"/api/admin/users/{admin.public_id}/remove-login")
    assert response.status_code == 409
    db.expire_all()
    assert db.get(AppUser, admin.id).login_enabled is True


def test_erase_person_deletes_account(db):
    _, user = _pair(db)
    public_id = user.public_id
    assert _client(db).post(f"/api/admin/users/{public_id}/erase").status_code == 204
    db.expire_all()
    assert db.scalar(select(AppUser).where(AppUser.public_id == public_id)) is None


def test_erase_person_blocks_last_admin(db):
    admin, _ = _pair(db)
    assert _client(db).post(f"/api/admin/users/{admin.public_id}/erase").status_code == 409
    db.expire_all()
    assert db.get(AppUser, admin.id) is not None


@pytest.mark.parametrize("action", ["remove-login", "erase"])
def test_unknown_user_is_404(db, action):
    assert _client(db).post(f"/api/admin/users/{uuid.uuid4()}/{action}").status_code == 404


@pytest.mark.parametrize("action", ["remove-login", "erase"])
def test_read_only_admin_is_refused(db, action):
    _, user = _pair(db)
    assert _client(db, role="support").post(f"/api/admin/users/{user.public_id}/{action}").status_code in (401, 403)
    db.expire_all()
    assert db.get(AppUser, user.id) is not None


def test_remove_login_revokes_open_invite_of_account_without_login(db):
    from datetime import UTC, datetime, timedelta

    from app.models import AccountToken

    _, user = _pair(db)
    user.login_enabled = False
    user.password_hash = None
    token = AccountToken(tenant_id=user.tenant_id, user_id=user.id, purpose="invite", token_hash=uuid.uuid4().hex, expires_at=datetime.now(UTC) + timedelta(days=7))
    db.add(token)
    db.flush()
    assert _client(db).post(f"/api/admin/users/{user.public_id}/remove-login").status_code == 204
    db.refresh(token)
    assert token.revoked_at is not None


def test_remove_login_revokes_devices_caldav_feed_and_claude(db):
    from datetime import UTC, datetime, timedelta

    from app.models import AuthKnownDevice, CalDavConnection, ClaudeConnection
    from app.models.entities import CalendarFeed

    _, user = _pair(db)
    tid, uid = user.tenant_id, user.id
    db.add(AuthKnownDevice(user_id=uid, tenant_id=tid, device_hash=f"d-{uuid.uuid4().hex}", created_at=datetime.now(UTC)))
    db.add(CalDavConnection(tenant_id=tid, user_id=uid, name="iPhone", list_name="hocX", username=uuid.uuid4().hex, secret_hash=uuid.uuid4().hex * 2))
    db.add(CalendarFeed(tenant_id=tid, user_id=uid, kind="events", calendar_name="Termine", token_hash=uuid.uuid4().hex, token_encrypted="x"))
    claude = ClaudeConnection(tenant_id=tid, user_id=uid, name="Test", status="active", config={}, expires_at=datetime.now(UTC) + timedelta(days=30),
                              authorized_at=datetime.now(UTC), client_id="c", client_host="claude.ai", resource="https://x/mcp")
    db.add(claude)
    db.flush()
    assert _client(db).post(f"/api/admin/users/{user.public_id}/remove-login").status_code == 204
    db.expire_all()
    assert db.scalar(select(func.count()).select_from(CalDavConnection).where(CalDavConnection.user_id == uid)) == 0
    assert db.scalar(select(func.count()).select_from(CalendarFeed).where(CalendarFeed.user_id == uid)) == 0
    assert db.scalar(select(AuthKnownDevice.revoked_at).where(AuthKnownDevice.user_id == uid)) is not None
    assert db.get(ClaudeConnection, claude.id).status == "revoked"


def test_audit_failure_after_commit_still_succeeds(db, monkeypatch):
    _, user = _pair(db)

    def boom(*args, **kwargs):
        raise RuntimeError("audit down")

    monkeypatch.setattr(admin_routes.audit, "log", boom)
    assert _client(db).post(f"/api/admin/users/{user.public_id}/erase").status_code == 204
