"""Befristetes Revisor-Recht (1.18, Paket 7): eine Rollenzuweisung kann ein Ablaufdatum tragen.

Sicherheitskern: nach Ablauf gibt die Zuweisung serverseitig KEINEN Zugriff mehr (nicht nur im UI),
geprüft über build_current_user (dasselbe Berechtigungstor wie jeder Request). Nur benutzerdefinierte
Rollen (z. B. Revisor) sind befristbar - Systemrollen nicht (keine Admin-Aussperrung). Das
Erteilen/Verlängern verlangt den 2. Faktor (Step-up der Rollenzuweisung)."""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import IntegrityError

from app.api.routes import roles as role_routes
from app.core.security import build_current_user
from app.models import UserRole
from app.schemas.role import RoleCreate, UserRolesUpdate
from app.services import role_service
from tests.factories import make_app_user, make_tenant, system_role


def _actor(db, user):
    actor = build_current_user(db, user, mfa_verified=True)
    actor.auth_time = datetime.now(UTC)  # frisch angemeldet, sonst Step-up
    return actor


def _setup(db, name: str):
    tenant = make_tenant(db, name)
    admin = make_app_user(db, email=f"admin-{uuid.uuid4().hex[:8]}@expiry.example", tenant_id=tenant.id, role_code="admin")
    member = make_app_user(db, email=f"member-{uuid.uuid4().hex[:8]}@expiry.example", tenant_id=tenant.id)
    return tenant, admin, member


def _revisor_role(db, actor):
    return role_routes.create_role(RoleCreate(name="Revisor", permissions=["finances.read"]), db=db, user=actor)


def test_future_expiry_still_grants_access_past_expiry_revokes(db):
    tenant, admin, member = _setup(db, "Expiry Org")
    actor = _actor(db, admin)
    role = _revisor_role(db, actor)
    # Zukunft: wirkt wie eine normale Zuweisung.
    role_routes.set_user_roles(
        member.public_id,
        UserRolesUpdate(role_ids=[role.id], expirations={role.id: datetime.now(UTC) + timedelta(days=30)}),
        db=db, user=actor,
    )
    db.commit()
    assert "finances.read" in build_current_user(db, member).permissions

    # Ablaufdatum in die Vergangenheit setzen (simuliert «abgelaufen»): kein Zugriff mehr.
    db.execute(
        UserRole.__table__.update()
        .where(UserRole.user_id == member.id, UserRole.role_id == _internal_role_id(db, role.id))
        .values(expires_at=datetime.now(UTC) - timedelta(hours=1))
    )
    db.commit()
    cu = build_current_user(db, member)
    assert "finances.read" not in cu.permissions
    # Die Rolle selbst taucht in den wirksamen Rollen nicht mehr auf.
    assert role.id not in [r.public_id for r in cu.roles]


def test_assignment_read_includes_expiry(db):
    tenant, admin, member = _setup(db, "Expiry Read Org")
    actor = _actor(db, admin)
    role = _revisor_role(db, actor)
    when = datetime.now(UTC) + timedelta(days=10)
    refs = role_routes.set_user_roles(
        member.public_id, UserRolesUpdate(role_ids=[role.id], expirations={role.id: when}), db=db, user=actor,
    )
    db.commit()
    ref = next(r for r in refs if r.id == role.id)
    assert ref.expires_at is not None


def test_cannot_expire_a_system_role_via_api(db):
    tenant, admin, member = _setup(db, "Expiry System Org")
    actor = _actor(db, admin)
    reader = system_role(db, tenant.id, "reader")
    with pytest.raises(HTTPException) as exc:
        role_routes.set_user_roles(
            member.public_id,
            UserRolesUpdate(role_ids=[reader.public_id], expirations={reader.public_id: datetime.now(UTC) + timedelta(days=5)}),
            db=db, user=actor,
        )
    assert exc.value.status_code == 400


def test_expiry_must_be_in_the_future(db):
    tenant, admin, member = _setup(db, "Expiry Past Org")
    actor = _actor(db, admin)
    role = _revisor_role(db, actor)
    with pytest.raises(HTTPException) as exc:
        role_routes.set_user_roles(
            member.public_id,
            UserRolesUpdate(role_ids=[role.id], expirations={role.id: datetime.now(UTC) - timedelta(days=1)}),
            db=db, user=actor,
        )
    assert exc.value.status_code == 400


def test_granting_or_renewing_needs_step_up(db):
    tenant, admin, member = _setup(db, "Expiry Stepup Org")
    actor = _actor(db, admin)
    role = _revisor_role(db, actor)
    stale = dataclasses.replace(actor, auth_time=datetime.now(UTC) - timedelta(hours=2))
    with pytest.raises(HTTPException) as exc:
        role_routes.set_user_roles(
            member.public_id,
            UserRolesUpdate(role_ids=[role.id], expirations={role.id: datetime.now(UTC) + timedelta(days=5)}),
            db=db, user=stale,
        )
    assert exc.value.status_code == 403 and exc.value.detail["code"] == "step_up_required"


def test_db_check_blocks_expiring_a_system_role(db):
    """Verteidigung in der Tiefe: auch ein direkter DB-Schreiber darf eine Systemrolle nicht befristen."""
    tenant, admin, member = _setup(db, "Expiry Check Org")
    reader = system_role(db, tenant.id, "reader")
    db.add(UserRole(tenant_id=tenant.id, user_id=member.id, role_id=reader.id, expires_at=datetime.now(UTC) + timedelta(days=5)))
    with pytest.raises(IntegrityError):
        db.flush()
    db.rollback()


def test_expired_role_loses_reading_circle_access(db):
    """Regression (Security-Review Paket 7): eine abgelaufene Rolle darf auch über ihre Lesekreise
    keinen Zugriff mehr geben - circle_ids_for_user filtert den Ablauf wie _load_role_rows."""
    from app.models import Circle, CircleMember
    from app.repositories.access_repository import AccessRepository

    tenant, admin, member = _setup(db, "Expiry Circle Org")
    actor = _actor(db, admin)
    role = _revisor_role(db, actor)
    role_routes.set_user_roles(member.public_id, UserRolesUpdate(role_ids=[role.id]), db=db, user=actor)
    circle = Circle(tenant_id=tenant.id, name="Revisionskreis")
    db.add(circle)
    db.flush()
    db.add(CircleMember(tenant_id=tenant.id, circle_id=circle.id, kind="role", role_id=_internal_role_id(db, role.id)))
    db.commit()
    repo = AccessRepository()
    # Unbefristet: Kreis sichtbar über die Rolle.
    assert circle.id in repo.circle_ids_for_user(db, user_id=member.id, tenant_id=tenant.id)
    # Abgelaufen: der Rollen->Kreis-Pfad gibt den Kreis nicht mehr her.
    db.execute(
        UserRole.__table__.update()
        .where(UserRole.user_id == member.id, UserRole.role_id == _internal_role_id(db, role.id))
        .values(expires_at=datetime.now(UTC) - timedelta(hours=1))
    )
    db.commit()
    assert circle.id not in repo.circle_ids_for_user(db, user_id=member.id, tenant_id=tenant.id)


def test_expiry_via_participant_patch_path(db):
    """Der eigentliche UI-Pfad: PATCH /participants/{id} mit role_expirations (ohne role_ids) muss
    über den Zugangs-Pfad laufen und das Ablaufdatum setzen; danach erlischt der Zugriff."""
    from app.api.routes import participants as participant_routes
    from app.schemas.participant import ParticipantUpdate

    tenant, admin, member = _setup(db, "Expiry Patch Org")
    actor = _actor(db, admin)
    role = _revisor_role(db, actor)
    # Zuerst die Rolle zuweisen (ohne Ablauf).
    role_routes.set_user_roles(member.public_id, UserRolesUpdate(role_ids=[role.id]), db=db, user=actor)
    db.commit()
    assert "finances.read" in build_current_user(db, member).permissions
    # Dann NUR das Ablaufdatum über den Teilnehmer-Pfad setzen - in die Vergangenheit, Zugriff erlischt.
    participant_routes.patch_participant(
        member.public_id,
        ParticipantUpdate(role_expirations={role.id: datetime.now(UTC) + timedelta(days=1)}),
        db=db, user=actor,
    )
    db.commit()
    assert "finances.read" in build_current_user(db, member).permissions
    db.execute(
        UserRole.__table__.update()
        .where(UserRole.user_id == member.id, UserRole.role_id == _internal_role_id(db, role.id))
        .values(expires_at=datetime.now(UTC) - timedelta(hours=1))
    )
    db.commit()
    assert "finances.read" not in build_current_user(db, member).permissions


def _internal_role_id(db, public_id) -> int:
    from app.models import TenantRole
    from sqlalchemy import select

    return db.scalar(select(TenantRole.id).where(TenantRole.public_id == public_id))


def test_unchanged_expired_assignment_does_not_block_other_expiry_changes(db):
    """Die Personenseite sendet beim Speichern die Ablaufdaten aller Rollen. Eine bereits
    abgelaufene, unveränderte Befristung darf das Speichern einer anderen Rolle nicht mit
    «Ablaufdatum muss in der Zukunft liegen» blockieren."""
    tenant, admin, member = _setup(db, "Expiry Unchanged Org")
    actor = _actor(db, admin)
    role_a = _revisor_role(db, actor)
    role_b = role_routes.create_role(RoleCreate(name="Prüfer", permissions=["finances.read"]), db=db, user=actor)
    role_routes.set_user_roles(
        member.public_id,
        UserRolesUpdate(role_ids=[role_a.id, role_b.id], expirations={role_a.id: datetime.now(UTC) + timedelta(days=30)}),
        db=db, user=actor,
    )
    db.commit()
    past = (datetime.now(UTC) - timedelta(days=3)).replace(microsecond=0)
    db.execute(
        UserRole.__table__.update()
        .where(UserRole.user_id == member.id, UserRole.role_id == _internal_role_id(db, role_a.id))
        .values(expires_at=past)
    )
    db.commit()

    role_routes.set_user_roles(
        member.public_id,
        UserRolesUpdate(role_ids=[role_a.id, role_b.id], expirations={role_a.id: past, role_b.id: datetime.now(UTC) + timedelta(days=10)}),
        db=db, user=actor,
    )
    db.commit()
    stored = db.scalar(
        UserRole.__table__.select().with_only_columns(UserRole.expires_at)
        .where(UserRole.user_id == member.id, UserRole.role_id == _internal_role_id(db, role_b.id))
    )
    assert stored is not None


def test_expiry_at_datetime_limit_with_offset_is_400_not_overflow(db):
    """Ablaufdatum am Rand des datetime-Bereichs mit Zeitzonenversatz: die Umrechnung nach UTC
    läuft über (OverflowError) - erwartet wird eine 400, kein 500."""
    from datetime import timezone

    tenant, admin, member = _setup(db, "Expiry Overflow Org")
    actor = _actor(db, admin)
    role = _revisor_role(db, actor)
    wanted = datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone(timedelta(hours=-5)))
    with pytest.raises(HTTPException) as exc:
        role_routes.set_user_roles(
            member.public_id, UserRolesUpdate(role_ids=[role.id], expirations={role.id: wanted}), db=db, user=actor,
        )
    assert exc.value.status_code == 400


def _lesser_admin(db, tenant, admin_actor):
    """Konto mit nur access.manage (eigene Rolle «Zugangsverwaltung»), ohne Finanzrechte."""
    role = role_routes.create_role(RoleCreate(name="Zugangsverwaltung", permissions=["access.manage"]), db=db, user=admin_actor)
    user = make_app_user(db, email=f"zv-{uuid.uuid4().hex[:8]}@expiry.example", tenant_id=tenant.id)
    role_routes.set_user_roles(user.public_id, UserRolesUpdate(role_ids=[role.id]), db=db, user=admin_actor)
    db.commit()
    return user, role


def _expire(db, user, role_public_id):
    db.execute(
        UserRole.__table__.update()
        .where(UserRole.user_id == user.id, UserRole.role_id == _internal_role_id(db, role_public_id))
        .values(expires_at=datetime.now(UTC) - timedelta(hours=1))
    )
    db.commit()


def test_renewing_expiry_requires_holding_the_roles_permissions(db):
    """Schutzregel 1 gilt auch beim Verlängern einer abgelaufenen Befristung."""
    tenant, admin, member = _setup(db, "Expiry Renew Org")
    admin_actor = _actor(db, admin)
    revisor = _revisor_role(db, admin_actor)
    role_routes.set_user_roles(
        member.public_id,
        UserRolesUpdate(role_ids=[revisor.id], expirations={revisor.id: datetime.now(UTC) + timedelta(days=5)}),
        db=db, user=admin_actor,
    )
    db.commit()
    _expire(db, member, revisor.id)
    assert "finances.read" not in build_current_user(db, member).permissions

    lesser, _ = _lesser_admin(db, tenant, admin_actor)
    lesser_actor = _actor(db, lesser)
    assert "finances.read" not in lesser_actor.permissions
    with pytest.raises(HTTPException) as exc:
        role_routes.set_user_roles(
            member.public_id,
            UserRolesUpdate(role_ids=[revisor.id], expirations={revisor.id: datetime.now(UTC) + timedelta(days=365)}),
            db=db, user=lesser_actor,
        )
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "permission_not_held"
    assert "finances.read" not in build_current_user(db, member).permissions


def test_own_expiry_change_follows_protection_rule(db):
    """Schutzregel 1 gilt auch für die eigene, abgelaufene Befristung."""
    tenant, admin, _member = _setup(db, "Expiry Self Org")
    admin_actor = _actor(db, admin)
    revisor = _revisor_role(db, admin_actor)
    lesser, zv_role = _lesser_admin(db, tenant, admin_actor)
    role_routes.set_user_roles(
        lesser.public_id,
        UserRolesUpdate(role_ids=[zv_role.id, revisor.id], expirations={revisor.id: datetime.now(UTC) + timedelta(days=5)}),
        db=db, user=admin_actor,
    )
    db.commit()
    _expire(db, lesser, revisor.id)
    lesser_actor = _actor(db, lesser)
    assert "finances.read" not in lesser_actor.permissions
    with pytest.raises(HTTPException) as exc:
        role_routes.set_user_roles(
            lesser.public_id,
            UserRolesUpdate(role_ids=[zv_role.id, revisor.id], expirations={revisor.id: datetime.now(UTC) + timedelta(days=365)}),
            db=db, user=lesser_actor,
        )
    assert exc.value.status_code == 403
    assert exc.value.detail["code"] == "permission_not_held"
    assert "finances.read" not in build_current_user(db, lesser).permissions
