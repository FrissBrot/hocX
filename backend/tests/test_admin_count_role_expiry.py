"""Letzter-Administrator-Schutz: eine abgelaufene (befristete) Rolle mit access.manage macht ein Konto
nicht handlungsfähig; bei einer noch laufenden Befristung zählt es nur, solange sie nicht abläuft."""
import uuid
from datetime import UTC, datetime, timedelta

from app.models import UserRole
from app.services import role_service
from tests.factories import make_app_user, make_tenant


def _custom_admin(db, tenant):
    """Konto mit benutzerdefinierter Rolle (access.manage); liefert (Konto, interne Rollen-ID)."""
    from app.models import TenantRole

    role = TenantRole(tenant_id=tenant.id, name=f"Vize {uuid.uuid4().hex[:6]}")
    db.add(role)
    db.flush()
    from app.models import TenantRolePermission

    db.add(TenantRolePermission(role_id=role.id, permission_key="access.manage"))
    user = make_app_user(db, f"vize-{uuid.uuid4().hex[:8]}@expiry.example", tenant_id=tenant.id, role_code="reader")
    db.add(UserRole(tenant_id=tenant.id, user_id=user.id, role_id=role.id))
    db.flush()
    return user, role


def test_expired_access_manage_role_does_not_count_as_capable_admin(db):
    tenant = make_tenant(db, "Admin Ablauf")
    make_app_user(db, f"admin-{uuid.uuid4().hex[:8]}@expiry.example", tenant_id=tenant.id, role_code="admin")
    user, role = _custom_admin(db, tenant)
    assert role_service.count_capable_admins(db, tenant.id) == 2
    db.execute(
        UserRole.__table__.update()
        .where(UserRole.user_id == user.id, UserRole.role_id == role.id)
        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
    )
    db.flush()
    assert role_service.count_capable_admins(db, tenant.id) == 1


def test_future_expiry_counts_now_but_not_for_the_lasting_check(db):
    tenant = make_tenant(db, "Admin Ablauf spaeter")
    make_app_user(db, f"admin-{uuid.uuid4().hex[:8]}@expiry.example", tenant_id=tenant.id, role_code="admin")
    user, role = _custom_admin(db, tenant)
    db.execute(
        UserRole.__table__.update()
        .where(UserRole.user_id == user.id, UserRole.role_id == role.id)
        .values(expires_at=datetime.now(UTC) + timedelta(days=3))
    )
    db.flush()
    assert role_service.count_capable_admins(db, tenant.id) == 2
    assert role_service.count_capable_admins(db, tenant.id, lasting=True) == 1
