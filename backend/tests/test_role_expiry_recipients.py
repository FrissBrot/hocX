"""Befristetes Rollenrecht (1.18): abgelaufene Zuweisungen zählen auch bei Empfängerlisten und
Prüfer-Kandidaten nicht mehr als Recht (nicht nur im Berechtigungstor build_current_user)."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from app.api.routes import roles as role_routes
from app.core.security import build_current_user
from app.models import TenantRole, UserRole
from app.notifications import submissions as submission_notifications
from app.schemas.role import RoleCreate, UserRolesUpdate
from app.services import submission_reviewer_service
from tests.factories import make_app_user, make_tenant


def _setup(db):
    tenant = make_tenant(db, "Expiry Empfaenger Org")
    admin = make_app_user(db, email=f"admin-{uuid.uuid4().hex[:8]}@expiry.example", tenant_id=tenant.id, role_code="admin")
    member = make_app_user(db, email=f"member-{uuid.uuid4().hex[:8]}@expiry.example", tenant_id=tenant.id)
    actor = build_current_user(db, admin, mfa_verified=True)
    actor.auth_time = datetime.now(UTC)
    role = role_routes.create_role(RoleCreate(name="Prüfung", permissions=["submissions.manage"]), db=db, user=actor)
    role_routes.set_user_roles(member.public_id, UserRolesUpdate(role_ids=[role.id]), db=db, user=actor)
    db.commit()
    internal = db.query(TenantRole).filter(TenantRole.public_id == role.id).one().id
    return tenant, member, internal


def _expire(db, member, role_id):
    db.execute(
        UserRole.__table__.update().where(UserRole.user_id == member.id, UserRole.role_id == role_id)
        .values(expires_at=datetime.now(UTC) - timedelta(hours=1))  # now() in der DB = Beginn der Test-Transaktion
    )
    db.commit()


def test_expired_role_not_notified_as_submission_manager(db):
    tenant, member, role_id = _setup(db)
    assert member.id in submission_notifications.managers(db, tenant.id)
    _expire(db, member, role_id)
    assert member.id not in submission_notifications.managers(db, tenant.id)


def test_expired_role_not_a_reviewer_candidate(db):
    tenant, member, role_id = _setup(db)
    assert member.id in [u.id for u in submission_reviewer_service.candidates(db, tenant.id)]
    _expire(db, member, role_id)
    assert member.id not in [u.id for u in submission_reviewer_service.candidates(db, tenant.id)]
