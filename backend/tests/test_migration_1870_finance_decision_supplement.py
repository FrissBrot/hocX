"""Deploy-naher Migrationstest für 1870_finance_decision_supplement.

1870 ist rein strukturell/additiv (Paket 2b): neue Spalte ``finance_decision.replaced_manual_budget``
und der Summen-Trigger ``trg_finance_decision_budget_sync`` mit den Funktionen
``hocx_finance_decision_budget_sync`` und ``hocx_finance_decision_recompute_line``. Die FK-Aktion von
``budget_line.decision_id`` bleibt unveraendert CASCADE. Keine Änderung an Bestandsdaten, kein Backfill.

Geprüft wird daher - wie ``test_migration_1850``/``1860`` - strukturell der Rundlauf: Stand nach
``upgrade head`` -> exakt auf 1870 downgraden (alles da) -> auf 1860 downgraden (Spalte/Trigger/
Funktionen weg) -> wieder ``upgrade head`` (idempotentes ``up()``). **Nicht** mit dem globalen Head
gleichsetzen.

Die fachliche Wirkung (Summierung, Übernahme manuelles Budget, SET-NULL-Rückbau der Zeile, Isolation)
prüft ``test_finance_decision_service.py`` gegen die normale Test-DB mit RLS/Mandant.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, ok, version

pytestmark = pytest.mark.serial

PREV_REVISION = "1860_finance_decision"
REVISION = "1870_finance_decision_supplement"


def _has_column(engine, table: str, column: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT 1 FROM information_schema.columns WHERE table_name = :t AND column_name = :c"
        ), {"t": table, "c": column}).first())


def _has_trigger(engine, name: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT 1 FROM pg_trigger WHERE tgname = :n AND NOT tgisinternal"
        ), {"n": name}).first())


def _has_function(engine, name: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT 1 FROM pg_proc WHERE proname = :n"
        ), {"n": name}).first())


def _public_can_execute_recompute(engine) -> bool:
    """PUBLIC darf die direkt aufrufbare SECURITY-DEFINER-Funktion recompute_line NICHT ausführen
    (sonst Mandanten-Isolationsleck wie bei hocx_geo)."""
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT has_function_privilege('public', p.oid, 'EXECUTE') FROM pg_proc p "
            "JOIN pg_namespace n ON n.oid = p.pronamespace AND n.nspname = 'public' "
            "WHERE p.proname = 'hocx_finance_decision_recompute_line'"
        )).scalar())


def _present(engine) -> bool:
    return (
        _has_column(engine, "finance_decision", "replaced_manual_budget")
        and _has_trigger(engine, "trg_finance_decision_budget_sync")
        and _has_function(engine, "hocx_finance_decision_budget_sync")
        and _has_function(engine, "hocx_finance_decision_recompute_line")
        and not _public_can_execute_recompute(engine)
    )


def test_deploy_upgrade_downgrade_and_upgrade_again():
    with deploy_db("m1870") as (url, engine):
        head = version(engine)
        assert _present(engine)

        # Exakt auf 1870 downgraden (nicht mit dem globalen Head gleichsetzen) -> Stand der Migration.
        ok(alembic(url, "downgrade", REVISION))
        assert version(engine) == REVISION
        assert _present(engine)

        # downgrade 1870 -> 1860: Spalte, Trigger und Funktionen weg (FK-Aktion war unverändert CASCADE).
        ok(alembic(url, "downgrade", PREV_REVISION))
        assert version(engine) == PREV_REVISION
        assert not _has_column(engine, "finance_decision", "replaced_manual_budget")
        assert not _has_trigger(engine, "trg_finance_decision_budget_sync")
        assert not _has_function(engine, "hocx_finance_decision_budget_sync")
        assert not _has_function(engine, "hocx_finance_decision_recompute_line")

        # upgrade zurück auf head: alles wieder da (idempotentes up()).
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        assert _present(engine)
