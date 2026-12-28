"""Deploy-naher Migrationstest für 2450_time_capture_rules.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Mandant als Altdaten, dann ``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut Upgrade. Die
Zeiterfassung entsteht erst in 1.19 (2010), Altdaten gibt es dort darum nur ab dem Upgrade: geprüft werden die neuen
Spalten mit Vorgabe (eine nach dem Upgrade angelegte Einstellungs-Zeile), beide Trigger samt Wirkung (abgeschlossenes
Projekt ohne offene Zeit, kein neuer Entwurf daran), die Sicht nur für ``hocx_assistant`` und Altdaten unverändert.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2450_time_capture_rules"
ROLE = "hocx_assistant"
VIEW = "v_assistant_time_settings"
COLUMNS = SeedColumns()
_TENANT = "SELECT * FROM tenant WHERE id = :t"


def _seed(engine) -> dict:
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Zeit Regeln Altdaten') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": tenant})
        return {"tenant": tenant, "hash": COLUMNS.row_hash(conn, "tenant", _TENANT, {"t": tenant})}


def _rejects(conn, statement: str, params: dict, code: str) -> None:
    savepoint = conn.begin_nested()
    with pytest.raises(DBAPIError) as exc:
        conn.execute(text(statement), params)
    savepoint.rollback()
    assert code in str(exc.value)


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            assert COLUMNS.row_hash(conn, "tenant", _TENANT, {"t": ids["tenant"]}) == ids["hash"]
            tenant = ids["tenant"]
            conn.execute(text("INSERT INTO time_settings (tenant_id) VALUES (:t)"), {"t": tenant})
            row = conn.execute(text("SELECT rounding_unit, text_required, week_reminder FROM time_settings WHERE tenant_id = :t"),
                               {"t": tenant}).one()
            assert tuple(row) == (15, False, True)
            # Projekt mit offener Zeit lässt sich nicht abschliessen; abgeschlossen nimmt es keinen Entwurf an
            type_id = conn.execute(text("SELECT id FROM project_type WHERE tenant_id = :t ORDER BY id LIMIT 1"), {"t": tenant}).scalar_one()
            project = conn.execute(text("INSERT INTO project (tenant_id, title, project_type_id, status) VALUES (:t, 'Alt', :ty, 'active') "
                                        "RETURNING id"), {"t": tenant, "ty": type_id}).scalar_one()
            activity = conn.execute(text("INSERT INTO activity_type (tenant_id, name) VALUES (:t, 'Montage') RETURNING id"), {"t": tenant}).scalar_one()
            entry = {"t": tenant, "p": project, "a": activity}
            insert = ("INSERT INTO time_entry (tenant_id, person_name, project_id, activity_type_id, work_date, minutes, rounding_unit, "
                      "rounded_minutes, status) VALUES (:t, 'Alt', :p, :a, DATE '2026-12-01', 30, 15, 30, 'draft') RETURNING id")
            entry_id = conn.execute(text(insert), entry).scalar_one()
            _rejects(conn, "UPDATE project SET status = 'closed', closed_at = now() WHERE id = :p", {"p": project}, "project_time_open")
            conn.execute(text("DELETE FROM time_entry WHERE id = :e"), {"e": entry_id})
            conn.execute(text("UPDATE project SET status = 'closed', closed_at = now() WHERE id = :p"), {"p": project})
            _rejects(conn, insert, entry, "time_project_ended")
            for trigger in ("trg_time_entry_project_open", "trg_project_close_time_check"):
                assert conn.execute(text("SELECT count(*) FROM pg_trigger WHERE tgname = :n AND NOT tgisinternal"), {"n": trigger}).scalar() == 1
            assert conn.execute(text("SELECT count(*) FROM pg_views WHERE schemaname = 'public' AND viewname = :v"), {"v": VIEW}).scalar() == 1
            if conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": ROLE}).scalar():
                assert conn.execute(text("SELECT has_table_privilege(:r, :v, 'SELECT')"), {"r": ROLE, "v": f"public.{VIEW}"}).scalar() is True
                assert conn.execute(text("SELECT has_table_privilege(:r, 'public.time_settings', 'SELECT')"), {"r": ROLE}).scalar() is False
            for name in ("hocx_time_entry_project_open", "hocx_project_close_time_check"):
                assert conn.execute(text("SELECT has_function_privilege('public', :f, 'EXECUTE')"), {"f": f"public.{name}()"}).scalar() is False
        finally:
            transaction.rollback()


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2450") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
