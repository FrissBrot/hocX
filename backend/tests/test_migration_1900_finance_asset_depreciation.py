"""Deploy-naher Migrationstest für 1900_finance_asset_depreciation.

1900 legt nur neue, leere Tabellen an (``finance_asset``, ``finance_asset_depreciation`` mit RLS +
Guard-Triggern) und ändert **keine** Bestandsdaten. Geprüft wird daher strukturell der Rundlauf
(wie ``test_migration_1850_budget_core``): Stand nach ``upgrade head`` -> exakt auf 1900 downgraden
(Tabellen + Trigger da) -> auf 1890 downgraden (alles weg, sauberes ``down()``) -> wieder
``upgrade head`` (idempotentes ``up()``). Kein Gleichsetzen mit dem globalen Head.

Die fachliche Wirkung (Guards HX003/HX014, Idempotenz, Jahressperre, Isolation) prüft
``test_finance_assets.py`` gegen die normale Test-DB mit RLS/Mandant.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, ok, version

pytestmark = pytest.mark.serial

PREV_REVISION = "1890_task_package_budget"
REVISION = "1900_finance_asset_depreciation"


def _has_table(engine, name: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text("SELECT to_regclass(:n)"), {"n": f"public.{name}"}).scalar())


def _has_rls(engine, name: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT relrowsecurity FROM pg_class WHERE oid = to_regclass(:n)"
        ), {"n": f"public.{name}"}).scalar())


def _has_trigger(engine, name: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT 1 FROM pg_trigger WHERE tgname = :n AND NOT tgisinternal"
        ), {"n": name}).first())


def _present(engine) -> bool:
    return (
        _has_table(engine, "finance_asset")
        and _has_table(engine, "finance_asset_depreciation")
        and _has_rls(engine, "finance_asset")
        and _has_rls(engine, "finance_asset_depreciation")
        and _has_trigger(engine, "trg_finance_asset_guard")
        and _has_trigger(engine, "trg_finance_asset_depreciation_guard")
    )


def test_deploy_upgrade_downgrade_and_upgrade_again():
    with deploy_db("m1900") as (url, engine):
        head = version(engine)
        assert _present(engine)

        # Exakt auf 1900 downgraden (nicht mit dem globalen Head gleichsetzen) -> Stand der Migration.
        ok(alembic(url, "downgrade", REVISION))
        assert version(engine) == REVISION
        assert _present(engine)

        # downgrade 1900 -> 1890: Tabellen, RLS und Trigger wieder weg (sauberes down()).
        ok(alembic(url, "downgrade", PREV_REVISION))
        assert version(engine) == PREV_REVISION
        assert not _has_table(engine, "finance_asset")
        assert not _has_table(engine, "finance_asset_depreciation")
        assert not _has_trigger(engine, "trg_finance_asset_guard")

        # upgrade zurück auf head: alles wieder da (idempotentes up()).
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        assert _present(engine)
