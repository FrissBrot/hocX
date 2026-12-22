"""Deploy-naher Migrationstest für 2010_time_tracking.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1660_connector_extraction_level),
Daten in ALLEN von der Migration berührten Tabellen (Rollen/Rechte; die Zeit-Tabellen sind neu), dann
``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut Upgrade. Geprüft: RLS, Rechte der
Standardrollen (Bestand und neue Mandanten), Feature, Guard (Freigabe, Sperre) auf dem migrierten Stand.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.17.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1660_connector_extraction_level"
REVISION = "2010_time_tracking"


def _seed(engine) -> dict:
    """Mandant mit Standardrollen (Trigger), eigene Rolle und ein Konto."""
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Zeit-Deploy') RETURNING id")).scalar_one()
        custom = conn.execute(text("INSERT INTO tenant_role (tenant_id, name) VALUES (:t, 'Revision') RETURNING id"), {"t": tenant}).scalar_one()
        user = conn.execute(
            text("INSERT INTO app_user (tenant_id, display_name, email) VALUES (:t, 'Helferin', 'm2010@example.com') RETURNING id"),
            {"t": tenant},
        ).scalar_one()
    return {"tenant": tenant, "custom": custom, "user": user}


TIME_KEYS = {"time.track", "time.approve", "time.read_all", "time.manage"}


def _role_keys(conn, tenant: int, system_key: str) -> set[str]:
    return set(conn.execute(text(
        "SELECT p.permission_key FROM tenant_role_permission p JOIN tenant_role r ON r.id = p.role_id "
        "WHERE r.tenant_id = :t AND r.system_key = :k"), {"t": tenant, "k": system_key}).scalars())


def _assert_upgraded(engine, ids: dict) -> None:
    tenant = ids["tenant"]
    with engine.begin() as conn:
        for table in ("time_settings", "activity_type", "activity_rate", "time_entry", "time_period_lock"):
            assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :t"), {"t": table}).scalar_one() is True, table
        fresh = conn.execute(text("INSERT INTO tenant (name) VALUES ('Zeit-Neu') RETURNING id")).scalar_one()
        for t in (tenant, fresh):
            assert TIME_KEYS <= _role_keys(conn, t, "president")
            assert {"time.track", "time.approve"} == TIME_KEYS & _role_keys(conn, t, "writer")
            assert not TIME_KEYS & _role_keys(conn, t, "reader")
        assert conn.execute(text("SELECT count(*) FROM tenant_role_permission WHERE role_id = :r"), {"r": ids["custom"]}).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM feature WHERE code = 'time_tracking'")).scalar_one() == 1
        # Zeit auf einem Projekt erfassen (neuer Mandant), Monat sperren, verrechnen - der Guard hält nach dem Deploy,
        # und der Mandant lässt sich trotz verrechneter Zeit und Sperre löschen (Kaskade)
        helper = conn.execute(text("INSERT INTO app_user (tenant_id, display_name) VALUES (:t, 'Helfer') RETURNING id"),
                              {"t": fresh}).scalar_one()
        order = conn.execute(text("SELECT id FROM project_type WHERE tenant_id = :t AND system_key = 'customer_order'"), {"t": fresh}).scalar_one()
        project = conn.execute(text("INSERT INTO project (tenant_id, title, project_type_id) VALUES (:t, 'Auftrag', :ty) RETURNING id"),
                               {"t": fresh, "ty": order}).scalar_one()
        activity = conn.execute(text("INSERT INTO activity_type (tenant_id, name, rate_rappen) VALUES (:t, 'Beratung', 12000) RETURNING id"),
                                {"t": fresh}).scalar_one()
        entry = conn.execute(text(
            "INSERT INTO time_entry (tenant_id, person_user_id, person_name, project_id, activity_type_id, work_date, minutes, "
            "rounding_unit, rounded_minutes, rate_rappen, status, decided_at) VALUES (:t, :u, 'Helfer', :p, :a, '2026-01-10', 52, 15, 45, "
            "12000, 'approved', now()) RETURNING id"), {"t": fresh, "u": helper, "p": project, "a": activity}).scalar_one()
        conn.execute(text("INSERT INTO time_period_lock (tenant_id, month) VALUES (:t, '2026-01-01')"), {"t": fresh})
        conn.execute(text("SAVEPOINT guard"))
        with pytest.raises(Exception, match="time_period_locked"):
            conn.execute(text("UPDATE time_entry SET description = 'x' WHERE id = :id"), {"id": entry})
        conn.execute(text("ROLLBACK TO SAVEPOINT guard"))
        conn.execute(text("UPDATE time_entry SET status = 'billed', billed_at = now() WHERE id = :id"), {"id": entry})
        conn.execute(text("DELETE FROM tenant WHERE id = :t"), {"t": fresh})
        assert conn.execute(text("SELECT count(*) FROM time_entry WHERE id = :id"), {"id": entry}).scalar_one() == 0


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2010") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
