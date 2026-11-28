"""Filter der mandantenübergreifenden Benutzerliste im Plattform-Admin (ohne Datenbank):
Mandant, MFA-Status, Standardrolle und Freitext werden vor der Paginierung angewendet."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from app.schemas.role import RoleRef
from app.schemas.user import UserRead
from app.services.admin_user_service import filter_admin_users

TENANT_A = uuid.uuid4()
TENANT_B = uuid.uuid4()
NOW = datetime(2026, 11, 28, tzinfo=UTC)


def _user(name: str, *, tenant: uuid.UUID = TENANT_A, mfa: bool = False, role: str | None = "reader", role_name: str | None = None) -> UserRead:
    return UserRead(
        id=uuid.uuid4(), tenant_id=tenant, tenant_name="Alpha" if tenant == TENANT_A else "Beta",
        display_name=name, email=f"{name.lower()}@example.org",
        roles=[RoleRef(id=uuid.uuid4(), name=role_name, system_key=role)],
        mfa_enabled=mfa, created_at=NOW, updated_at=NOW,
    )


USERS = [
    _user("Anna", mfa=True, role="admin"),
    _user("Ben", role="writer"),
    _user("Cleo", tenant=TENANT_B, mfa=True, role="reader"),
    _user("Dario", tenant=TENANT_B, role=None, role_name="Materialwart"),
]


def _names(users: list[UserRead]) -> list[str]:
    return [user.display_name for user in users]


def test_no_filter_keeps_order():
    assert _names(filter_admin_users(USERS)) == ["Anna", "Ben", "Cleo", "Dario"]


def test_mfa_filter():
    assert _names(filter_admin_users(USERS, mfa="on")) == ["Anna", "Cleo"]
    assert _names(filter_admin_users(USERS, mfa="off")) == ["Ben", "Dario"]


def test_role_filter_matches_standard_roles_only():
    assert _names(filter_admin_users(USERS, role="admin")) == ["Anna"]
    # Eigene Rollen (ohne system_key) fallen bei einem Rollenfilter heraus.
    assert _names(filter_admin_users(USERS, role="reader")) == ["Cleo"]


def test_filters_combine_with_tenant_and_text():
    assert _names(filter_admin_users(USERS, tenant_public_id=TENANT_B, mfa="on")) == ["Cleo"]
    assert _names(filter_admin_users(USERS, q="  materialwart ")) == ["Dario"]
    assert filter_admin_users(USERS, q="ben", mfa="on") == []
