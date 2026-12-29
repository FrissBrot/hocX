"""RBAC Phase 1, Paket RB0: kleine Härtungen der bestehenden Admin-Rollen (Befunde B-3, B-6 der
Analyse vom 27.11.2026); B-8 (CHECK auf platform_admin.role) steht schon im Baseline-Schema und wird hier belegt."""
from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.api.routes.admin import _admin_update_details
from app.core.security import hash_password
from app.models.entities import PlatformAdmin
from app.schemas.admin import PlatformAdminCreate


def test_new_admins_default_to_read_only():
    payload = PlatformAdminCreate(email="neu@example.com", display_name="Neu", password="x" * 16)
    assert payload.role == "readonly"  # seit RB1 der Rollen-Code (Entscheid R8)


@pytest.mark.parametrize("role", ["Owner", "owner ", "admin", ""])
def test_database_rejects_unknown_admin_roles(db, role):
    with pytest.raises(IntegrityError), db.begin_nested():
        db.add(PlatformAdmin(email=f"rolle-{len(role)}@example.com", password_hash=hash_password("x" * 16), display_name="Rolle", role=role))
        db.flush()


def test_known_roles_pass_and_constraint_is_validated(db):
    for role in ("owner", "support"):
        db.add(PlatformAdmin(email=f"ok-{role}@example.com", password_hash=hash_password("x" * 16), display_name=role, role=role))
    db.flush()
    validated = db.execute(text("SELECT convalidated FROM pg_constraint WHERE conname = 'ck_platform_admin_role'")).scalar()
    assert validated is True


class _Row:
    def __init__(self, role, is_active):
        self.roles, self.is_active = (role,), is_active


def test_role_change_is_audited_with_before_and_after():
    details = _admin_update_details(_Row("readonly", True), _Row("owner", True), password_changed=False, is_active=None)
    assert details == {"password_changed": False, "is_active": None, "role_from": "readonly", "role_to": "owner"}
    details = _admin_update_details(_Row("owner", True), _Row("owner", False), password_changed=True, is_active=False)
    assert details == {"password_changed": True, "is_active": False, "active_from": True, "active_to": False}
    assert _admin_update_details(None, _Row("owner", True), password_changed=False, is_active=None) == {"password_changed": False, "is_active": None}
