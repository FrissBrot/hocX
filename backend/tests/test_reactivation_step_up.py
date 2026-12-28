"""Konto wieder aktivieren / Wiedereintritt braucht wie «Login erlauben» eine frische Anmeldung."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException

from app.schemas.user import UserUpdate
from app.services.user_service import UserService
from tests.factories import make_app_user, make_tenant
from app.core.security import build_current_user


def _stale_actor(db, tenant):
    admin = make_app_user(db, email="react-admin@example.com", tenant_id=tenant.id, role_code="admin")
    actor = build_current_user(db, admin)
    actor.auth_time = datetime.now(UTC) - timedelta(hours=1)
    return actor


def test_reactivating_member_needs_step_up(db):
    tenant = make_tenant(db)
    member = make_app_user(db, email="react-member@example.com", tenant_id=tenant.id, role_code="reader")
    actor = _stale_actor(db, tenant)
    actor.auth_time = datetime.now(UTC)
    UserService().update_user(db, member.id, UserUpdate(is_active=False), actor)
    actor.auth_time = datetime.now(UTC) - timedelta(hours=1)
    with pytest.raises(HTTPException) as exc:
        UserService().update_user(db, member.id, UserUpdate(is_active=True), actor)
    assert exc.value.detail["code"] == "step_up_required"


def test_clearing_left_at_needs_step_up(db):
    tenant = make_tenant(db)
    member = make_app_user(db, email="return-member@example.com", tenant_id=tenant.id, role_code="reader")
    actor = _stale_actor(db, tenant)
    actor.auth_time = datetime.now(UTC)
    UserService().update_user(db, member.id, UserUpdate(left_at=date.today() - timedelta(days=1)), actor)
    actor.auth_time = datetime.now(UTC) - timedelta(hours=1)
    with pytest.raises(HTTPException) as exc:
        UserService().update_user(db, member.id, UserUpdate(left_at=None), actor)
    assert exc.value.detail["code"] == "step_up_required"
