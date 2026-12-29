"""Deploy-naher Migrationstest für 3060_platform_admin_roles.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "3060_platform_admin_roles"


def _seed(engine) -> dict:
    """Ein aktiver Owner, ein aktiver und ein deaktivierter Support-Admin (Stand bis 1.19)."""
    ids = {}
    with engine.begin() as conn:
        for key, role, active in (("owner", "owner", True), ("support", "support", True), ("inactive", "support", False)):
            ids[key] = conn.execute(
                text(
                    "INSERT INTO platform_admin (email, password_hash, display_name, role, is_active) "
                    "VALUES (:email, 'x', :name, :role, :active) RETURNING id"
                ),
                {"email": f"m3060-{key}@example.com", "name": key, "role": role, "active": active},
            ).scalar_one()
    return ids


def _assert_upgraded(engine, ids: dict) -> None:
    """Übernahme R7: owner -> Owner, support -> «Nur lesen»; Spalte role unverändert; Trigger aktiv."""
    with engine.begin() as conn:
        roles = dict(conn.execute(
            text("SELECT platform_admin_id, role_code FROM platform_admin_role_assignment WHERE platform_admin_id = ANY(:ids)"),
            {"ids": list(ids.values())},
        ).all())
        assert roles == {ids["owner"]: "owner", ids["support"]: "readonly", ids["inactive"]: "readonly"}
        legacy = dict(conn.execute(text("SELECT id, role FROM platform_admin WHERE id = ANY(:ids)"), {"ids": list(ids.values())}).all())
        assert legacy == {ids["owner"]: "owner", ids["support"]: "support", ids["inactive"]: "support"}
        triggers = set(conn.execute(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal AND tgname LIKE 'trg_platform_admin%'")).scalars())
        assert {"trg_platform_admin_role_sync", "trg_platform_admin_default_role", "trg_platform_admin_legacy_role",
                "trg_platform_admin_role_last_owner", "trg_platform_admin_active_last_owner"} <= triggers


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m3060") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
