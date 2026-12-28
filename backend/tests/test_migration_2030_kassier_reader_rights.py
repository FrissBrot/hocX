"""Deploy-naher Migrationstest für 2030_kassier_reader_rights (Entscheid 22.12.2026).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1660_connector_extraction_level),
Mandant mit Standardrollen und einer eigenen Rolle, dann ``alembic upgrade head`` in einer Transaktion;
danach Rückbau und erneut Upgrade. Kassier bekommt ``participants.contact_details`` und ``projects.read``,
Leser ``projects.read`` - nur die Standardrollen, eigene Rollen bleiben, neue Mandanten über den Seed.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.17.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1660_connector_extraction_level"
REVISION = "2030_kassier_reader_rights"
KASSIER = {"participants.read", "participants.contact_details", "projects.read"}


def _module():
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / f"{REVISION}.py"
    spec = importlib.util.spec_from_file_location("m2030", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _seed(engine) -> dict:
    """Mandant mit Standardrollen (Trigger) und einer eigenen Rolle mit einem Recht."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Kassier-Deploy') RETURNING id")).scalar_one()
        custom = conn.execute(text("INSERT INTO tenant_role (tenant_id, name) VALUES (:t, 'Revision') RETURNING id"), {"t": tenant}).scalar_one()
        conn.execute(text("INSERT INTO tenant_role_permission (role_id, permission_key) VALUES (:r, 'finances.read')"), {"r": custom})
    return {"tenant": tenant, "custom": custom}


def _role_keys(conn, tenant: int, system_key: str) -> set[str]:
    return set(conn.execute(text(
        "SELECT p.permission_key FROM tenant_role_permission p JOIN tenant_role r ON r.id = p.role_id "
        "WHERE r.tenant_id = :t AND r.system_key = :k"), {"t": tenant, "k": system_key}).scalars())


def _assert_upgraded(engine, ids: dict) -> None:
    tenant = ids["tenant"]
    with engine.begin() as conn:
        fresh = conn.execute(text("INSERT INTO tenant (name) VALUES ('Kassier-Neu') RETURNING id")).scalar_one()
        for t in (tenant, fresh):
            assert KASSIER <= _role_keys(conn, t, "kassier"), t
            reader = _role_keys(conn, t, "reader")
            assert "projects.read" in reader and "participants.contact_details" not in reader, t
            assert "projects.manage" not in reader | _role_keys(conn, t, "kassier"), t
        # Eigene Rolle unverändert
        custom = set(conn.execute(text("SELECT permission_key FROM tenant_role_permission WHERE role_id = :r"), {"r": ids["custom"]}).scalars())
        assert custom == {"finances.read"}
        conn.execute(text("DELETE FROM tenant WHERE id = :t"), {"t": fresh})


def _assert_downgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        assert not KASSIER & _role_keys(conn, ids["tenant"], "kassier")
        assert "projects.read" not in _role_keys(conn, ids["tenant"], "reader")


def test_seed_roles_match_catalog():
    from app.core.permissions_generated import SYSTEM_ROLE_PERMISSIONS

    module = _module()
    for role, keys in module.SYSTEM_ROLES.items():
        # billing.manage (Präsident, Kassier) kommt erst mit 2390_project_billing
        assert set(keys) == {key.value for key in SYSTEM_ROLE_PERMISSIONS[role]} - {"billing.manage", "expenses.submit", "expenses.decide"}, role
    assert set(module.SYSTEM_ROLES["kassier"]) - set(module.PREVIOUS_SYSTEM_ROLES["kassier"]) == KASSIER
    assert set(module.SYSTEM_ROLES["reader"]) - set(module.PREVIOUS_SYSTEM_ROLES["reader"]) == {"projects.read"}
    for role in ("president", "writer"):
        assert module.SYSTEM_ROLES[role] == module.PREVIOUS_SYSTEM_ROLES[role], role


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2030") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", _module().down_revision))
        _assert_downgraded(engine, ids)
        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
