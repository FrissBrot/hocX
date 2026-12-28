"""Deploy-naher Migrationstest für 2420_assistant_my_time.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Mandant als Altdaten, dann ``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut Upgrade. Die
Migration legt nur die Sicht ``v_assistant_time_entry`` an (keine Datenänderung): Altdaten unverändert, Sicht vorhanden,
Recht nur für ``hocx_assistant``, keine Spaltenrechte auf ``time_entry`` selbst, ohne Mandantenkontext leer.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2420_assistant_my_time"
ROLE = "hocx_assistant"
VIEW = "v_assistant_time_entry"
COLUMNS = SeedColumns()
_TENANT = "SELECT * FROM tenant WHERE id = :t"


def _seed(engine) -> dict:
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Zeit Altdaten') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": tenant})
        return {"tenant": tenant, "hash": COLUMNS.row_hash(conn, "tenant", _TENANT, {"t": tenant})}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        assert COLUMNS.row_hash(conn, "tenant", _TENANT, {"t": ids["tenant"]}) == ids["hash"]
        assert conn.execute(text("SELECT count(*) FROM pg_views WHERE schemaname = 'public' AND viewname = :v"),
                            {"v": VIEW}).scalar() == 1
        if conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": ROLE}).scalar():
            assert conn.execute(text("SELECT has_table_privilege(:r, :v, 'SELECT')"), {"r": ROLE, "v": f"public.{VIEW}"}).scalar() is True
            assert conn.execute(text("SELECT has_table_privilege(:r, 'public.time_entry', 'SELECT')"), {"r": ROLE}).scalar() is False
            assert conn.execute(text("SELECT has_any_column_privilege(:r, 'public.time_entry', 'SELECT')"), {"r": ROLE}).scalar() is False
        assert conn.execute(text(f"SELECT count(*) FROM public.{VIEW}")).scalar() == 0  # sql-ok: feste Sicht


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2420") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
