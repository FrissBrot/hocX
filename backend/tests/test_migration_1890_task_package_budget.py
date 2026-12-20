"""Deploy-naher Migrationstest für 1890_task_package_budget.

1890 ist rein strukturell/additiv (Paket 3b): zwei neue, leere Tabellen (``task_package_budget``,
``task_package_budget_line``) mit RLS und je einem BEFORE-Guard-Trigger
(``hocx_task_package_budget_guard``/``hocx_task_package_budget_line_guard``) sowie zwei neue,
nullable Kostenstellen-Spalten (``ledger_line.task_package_id``, ``finance_transaction.task_package_id``).
Keine Änderung an Bestandsdaten, kein Backfill.

Geprüft wird daher - wie ``test_migration_1850``/``1860``/``1870``/``1880`` - strukturell der Rundlauf:
Stand nach ``upgrade head`` -> exakt auf 1890 downgraden (alles da) -> auf 1880 downgraden (Tabellen,
Trigger, Funktionen UND die beiden Spalten weg) -> wieder ``upgrade head`` (idempotentes ``up()``).
**Nicht** mit dem globalen Head gleichsetzen (sonst bricht der Test, sobald eine spätere Migration
dazukommt).

Die fachliche Wirkung (Ist je Aufgabenpaket, Guards HX010/HX011/HX022/HX023, Isolation,
Orthogonalität zur Termin-Achse) prüft ``test_task_package_budget_service.py``/
``test_task_package_budget_api.py`` gegen die normale Test-DB mit RLS.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, ok, version

pytestmark = pytest.mark.serial

PREV_REVISION = "1880_project_budget"
REVISION = "1890_task_package_budget"


def _has_table(engine, table: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = :t"
        ), {"t": table}).first())


def _has_column(engine, table: str, column: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
        ), {"t": table, "c": column}).first())


def _has_trigger(engine, name: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT 1 FROM pg_trigger WHERE tgname = :n AND NOT tgisinternal"
        ), {"n": name}).first())


def _has_function(engine, name: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text("SELECT 1 FROM pg_proc WHERE proname = :n"), {"n": name}).first())


def _rls_enabled(engine, table: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = :t"), {"t": table}).scalar())


def _present(engine) -> bool:
    return (
        _has_table(engine, "task_package_budget")
        and _has_table(engine, "task_package_budget_line")
        and _rls_enabled(engine, "task_package_budget")
        and _rls_enabled(engine, "task_package_budget_line")
        and _has_trigger(engine, "trg_task_package_budget_guard")
        and _has_trigger(engine, "trg_task_package_budget_line_guard")
        and _has_function(engine, "hocx_task_package_budget_guard")
        and _has_function(engine, "hocx_task_package_budget_line_guard")
        and _has_column(engine, "ledger_line", "task_package_id")
        and _has_column(engine, "finance_transaction", "task_package_id")
    )


def _absent(engine) -> bool:
    return (
        not _has_table(engine, "task_package_budget")
        and not _has_table(engine, "task_package_budget_line")
        and not _has_function(engine, "hocx_task_package_budget_guard")
        and not _has_function(engine, "hocx_task_package_budget_line_guard")
        and not _has_column(engine, "ledger_line", "task_package_id")
        and not _has_column(engine, "finance_transaction", "task_package_id")
    )


def test_deploy_upgrade_downgrade_and_upgrade_again():
    with deploy_db("m1890") as (url, engine):
        head = version(engine)
        assert _present(engine)

        # Exakt auf 1890 downgraden (nicht mit dem globalen Head gleichsetzen) -> Stand der Migration.
        ok(alembic(url, "downgrade", REVISION))
        assert version(engine) == REVISION
        assert _present(engine)

        # downgrade 1890 -> 1880: Tabellen, Trigger, Funktionen und die beiden Spalten weg.
        ok(alembic(url, "downgrade", PREV_REVISION))
        assert version(engine) == PREV_REVISION
        assert _absent(engine)

        # upgrade zurück auf head: alles wieder da (idempotentes up()).
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        assert _present(engine)
