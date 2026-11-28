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


def test_build_rows_adds_last_login_factor_kinds_and_invite():
    from app.services.admin_user_service import build_admin_user_rows

    internal = {user.id: index for index, user in enumerate(USERS, start=1)}
    no_login = USERS[3].model_copy(update={"login_enabled": False})
    items = [USERS[0], USERS[1], USERS[2], no_login]
    rows = build_admin_user_rows(
        items, internal,
        last_login={1: NOW, 2: None},
        factors=[(1, "webauthn", 2), (1, "totp", 1), (3, "totp", 1)],
        # Konto 2 kann sich anmelden: eine alte offene Einladung macht es nicht «eingeladen».
        invited={2, 4},
    )
    assert [(row.last_login_at, row.mfa_passkey_count, row.mfa_totp, row.invite_pending) for row in rows] == [
        (NOW, 2, True, False),
        (None, 0, False, False),
        (None, 0, True, False),
        (None, 0, False, True),
    ]
    # Die Grunddaten bleiben unverändert, und es kommen keine Faktordetails dazu.
    assert rows[0].display_name == "Anna" and rows[0].roles[0].system_key == "admin"
    assert set(type(rows[0]).model_fields) - set(type(USERS[0]).model_fields) == {"last_login_at", "mfa_passkey_count", "mfa_totp", "invite_pending"}


def test_build_rows_tolerates_a_missing_internal_id():
    from app.services.admin_user_service import build_admin_user_rows

    rows = build_admin_user_rows([USERS[0]], {}, last_login={}, factors=[], invited=set())
    assert (rows[0].last_login_at, rows[0].mfa_passkey_count, rows[0].invite_pending) == (None, 0, False)
