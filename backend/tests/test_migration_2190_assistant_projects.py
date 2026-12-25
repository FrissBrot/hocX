"""Deploy-naher Migrationstest für 2190_assistant_projects.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in den Tabellen, die die Migration berührt (``project`` gibt es erst ab 2000 - der Seed legt Mandant und
Finanzbuch an, das Projekt kommt nach dem Upgrade dazu), dann ``alembic upgrade head`` in einer Transaktion; danach
Rückbau und erneut Upgrade. Geprüft: Spaltenrechte und Stufen-Policy der Werkzeug-Rolle, beide Sichten (Eigentümer,
Recht nur für ``hocx_assistant``), Altdaten unverändert.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2190_assistant_projects"
ROLE = "hocx_assistant"
VIEWS = ("v_assistant_project_finance", "v_assistant_project_cost_target")

COLUMNS = SeedColumns()
_BOOKS = "SELECT * FROM finance_book WHERE tenant_id = :t"


def _seed(engine) -> dict:
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('P9 Projekte') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": tenant})
        conn.execute(text("INSERT INTO finance_book (tenant_id, name, method, currency, is_default) VALUES (:t, 'Hauptbuch', 'cashbook', 'CHF', true)"),
                     {"t": tenant})
        fingerprint = COLUMNS.row_hash(conn, "finance_book", _BOOKS, {"t": tenant})
    return {"tenant": tenant, "hash": fingerprint}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.begin() as conn:
        assert COLUMNS.row_hash(conn, "finance_book", _BOOKS, {"t": ids["tenant"]}) == ids["hash"]
        role = conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": ROLE}).scalar()
        if role:
            granted = set(conn.execute(text(
                "SELECT column_name FROM information_schema.column_privileges WHERE table_schema = 'public' "
                "AND table_name = 'project' AND grantee = :r AND privilege_type = 'SELECT'"), {"r": ROLE}).scalars())
            assert {"title", "status", "classification", "circle_id"} <= granted
            assert not granted & {"budget_rappen", "budget_minutes", "billing_mode", "closed_reason", "reopened_reason"}
            for view in VIEWS:
                assert conn.execute(text("SELECT has_table_privilege(:r, :v, 'SELECT')"),
                                    {"r": ROLE, "v": f"public.{view}"}).scalar() is True
        assert conn.execute(text(
            "SELECT count(*) FROM pg_policies WHERE tablename = 'project' AND policyname = 'project_classification_assistant'"
        )).scalar() == (1 if role else 0)
        for view in VIEWS:
            owner = conn.execute(text("SELECT viewowner FROM pg_views WHERE schemaname = 'public' AND viewname = :v"),
                                 {"v": view}).scalar()
            assert owner is not None
        # Sicht abfragbar (ohne Mandantenkontext: keine Zeilen)
        assert conn.execute(text("SELECT count(*) FROM public.v_assistant_project_finance")).scalar() == 0


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2190") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
