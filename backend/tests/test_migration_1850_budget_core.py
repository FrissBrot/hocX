"""Deploy-naher Migrationstest für 1850_budget_core.

1850 legt nur neue, leere Tabellen an (``budget``, ``budget_line`` mit RLS + Guard-Trigger) und ändert
**keine** Bestandsdaten. Geprüft wird daher - wie ``test_migration_1830_finance_account_book_fixed``
nach dem 18.12.-Fix - strukturell der Rundlauf: Stand nach ``upgrade head`` -> exakt auf 1850
downgraden (Tabellen + Trigger da) -> auf 1840 downgraden (alles weg, sauberes ``down()``) ->
wieder ``upgrade head`` (idempotentes ``up()``). Kein Gleichsetzen mit dem globalen Head.

Die fachliche Wirkung (HX010/HX011, Rollup, Isolation) prüft ``test_budget_service.py`` gegen die
normale Test-DB mit RLS/Mandant.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, ok, version

pytestmark = pytest.mark.serial

PREV_REVISION = "1840_assistant_quota_snapshot"
REVISION = "1850_budget_core"


def _has_table(engine, name: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text("SELECT to_regclass(:n)"), {"n": f"public.{name}"}).scalar())


def _has_rls(engine, name: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT relrowsecurity FROM pg_class WHERE oid = to_regclass(:n)"
        ), {"n": f"public.{name}"}).scalar())


def _has_guard(engine) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT 1 FROM pg_trigger WHERE tgname = 'trg_budget_line_guard' AND NOT tgisinternal"
        )).first())


def _present(engine) -> bool:
    return (
        _has_table(engine, "budget")
        and _has_table(engine, "budget_line")
        and _has_rls(engine, "budget")
        and _has_rls(engine, "budget_line")
        and _has_guard(engine)
    )


def test_deploy_upgrade_downgrade_and_upgrade_again():
    with deploy_db("m1850") as (url, engine):
        head = version(engine)
        assert _present(engine)

        # Exakt auf 1850 downgraden (nicht mit dem globalen Head gleichsetzen) -> Stand der Migration.
        ok(alembic(url, "downgrade", REVISION))
        assert version(engine) == REVISION
        assert _present(engine)

        # downgrade 1850 -> 1840: Tabellen, RLS und Trigger wieder weg (sauberes down()).
        ok(alembic(url, "downgrade", PREV_REVISION))
        assert version(engine) == PREV_REVISION
        assert not _has_table(engine, "budget")
        assert not _has_table(engine, "budget_line")
        assert not _has_guard(engine)

        # upgrade zurück auf head: alles wieder da (idempotentes up()).
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        assert _present(engine)
