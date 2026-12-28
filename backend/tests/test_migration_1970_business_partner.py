"""Deploy-naher Migrationstest für 1970_business_partner.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1660_connector_extraction_level),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.17.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1660_connector_extraction_level"
REVISION = "1970_business_partner"


def _seed(engine) -> dict:
    """Mandant mit Standardrollen (Trigger) und einer eigenen Rolle, ein Mitglied."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Partner-Deploy') RETURNING id")).scalar_one()
        custom = conn.execute(text("INSERT INTO tenant_role (tenant_id, name) VALUES (:t, 'Revision') RETURNING id"), {"t": tenant}).scalar_one()
        user = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, 'Mitglied', 'm1970@example.com') RETURNING id"),
            {"t": tenant},
        ).scalar_one()
    return {"tenant": tenant, "custom": custom, "user": user}


def _role_keys(conn, tenant: int, system_key: str) -> set[str]:
    return set(conn.execute(text(
        "SELECT p.permission_key FROM tenant_role_permission p JOIN tenant_role r ON r.id = p.role_id "
        "WHERE r.tenant_id = :t AND r.system_key = :k"), {"t": tenant, "k": system_key}).scalars())


def _assert_upgraded(engine, ids: dict) -> None:
    tenant, user = ids["tenant"], ids["user"]
    with engine.begin() as conn:
        for table in ("business_partner", "business_partner_role", "business_partner_external_link"):
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :t"), {"t": table}).scalar_one() is True
        # Bestehende Standardrollen bekommen die Rechte, eigene Rollen nicht
        assert {"partners.read", "partners.manage"} <= _role_keys(conn, tenant, "kassier")
        assert "partners.read" in _role_keys(conn, tenant, "president")
        assert not {"partners.read", "partners.manage"} & _role_keys(conn, tenant, "reader")
        assert conn.execute(text("SELECT count(*) FROM tenant_role_permission WHERE role_id = :r"), {"r": ids["custom"]}).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM feature WHERE code = 'business_partners'")).scalar_one() == 1
        # Neue Mandanten (Seed-Funktion) bekommen sie ebenfalls
        fresh = conn.execute(text("INSERT INTO tenant (name) VALUES ('Partner-Neu') RETURNING id")).scalar_one()
        assert {"partners.read", "partners.manage"} <= _role_keys(conn, fresh, "kassier")
        # Nummernkreis je Mandant und Mitglieds-Partner ohne eigene Daten
        first = conn.execute(text("INSERT INTO business_partner (tenant_id, kind, name) VALUES (:t, 'organization', 'A AG') RETURNING number"),
                             {"t": tenant}).scalar_one()
        member = conn.execute(text("INSERT INTO business_partner (tenant_id, kind, member_user_id) VALUES (:t, 'person', :u) RETURNING number"),
                              {"t": tenant, "u": user}).scalar_one()
        assert (first, member) == (1, 2)
        conn.execute(text("DELETE FROM business_partner WHERE tenant_id = :t"), {"t": tenant})
        conn.execute(text("DELETE FROM tenant WHERE id = :t"), {"t": fresh})


def test_seed_roles_match_catalog():
    import importlib.util
    from pathlib import Path

    from app.core.permissions_generated import SYSTEM_ROLE_PERMISSIONS

    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / f"{REVISION}.py"
    spec = importlib.util.spec_from_file_location("m1970", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    # Projekt-Rechte kamen mit 2000_project_core dazu (Vergleich in test_migration_2000_project_core.py)
    later = {"projects.read", "projects.manage", "time.track", "time.approve", "time.read_all", "time.manage", "billing.manage",
             "expenses.submit", "expenses.decide"}  # Zeit: 2010_time_tracking; Verrechnung: 2390_project_billing
    # Kassier/Leser: 2030_kassier_reader_rights
    later_for_role = {"kassier": {"participants.read", "participants.contact_details"}}
    for role, keys in module.SYSTEM_ROLES.items():
        assert set(keys) == {key.value for key in SYSTEM_ROLE_PERMISSIONS[role]} - later - later_for_role.get(role, set()), role


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1970") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
