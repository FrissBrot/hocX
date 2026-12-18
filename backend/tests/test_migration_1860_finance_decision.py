"""Deploy-naher Migrationstest für 1860_finance_decision.

1860 legt die neue Tabelle ``finance_decision`` (RLS + Guard) an, ergänzt die nullbaren Spalten
``budget_line.decision_id``/``finance_transaction.decision_id`` (mit Trigger/Guard) und den
Element-Typ 18 - additiv, ohne Änderung an Bestandsdaten. Geprüft wird daher - wie
``test_migration_1850_budget_core`` - strukturell der Rundlauf: Stand nach ``upgrade head`` -> exakt
auf 1860 downgraden (alles da) -> auf 1850 downgraden (alles weg, sauberes ``down()``, Budget-Guard
wieder in der 1850-Fassung) -> wieder ``upgrade head`` (idempotentes ``up()``). Kein Gleichsetzen mit
dem globalen Head.

Die fachliche Wirkung (HX010-HX014, Isolation, Ist↔Beschluss) prüft ``test_finance_decision_service.py``
gegen die normale Test-DB mit RLS/Mandant.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, ok, version

pytestmark = pytest.mark.serial

PREV_REVISION = "1850_budget_core"
REVISION = "1860_finance_decision"
ELEMENT_TYPE_ID = 18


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


def _has_column(engine, table: str, column: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT 1 FROM information_schema.columns WHERE table_name = :t AND column_name = :c"
        ), {"t": table, "c": column}).first())


def _has_element_type(engine) -> bool:
    with engine.connect() as conn:
        return conn.execute(text("SELECT code FROM element_type WHERE id = :i"), {"i": ELEMENT_TYPE_ID}).scalar() == "finance_decision"


def _present(engine) -> bool:
    return (
        _has_table(engine, "finance_decision")
        and _has_rls(engine, "finance_decision")
        and _has_trigger(engine, "trg_finance_decision_guard")
        and _has_trigger(engine, "trg_finance_tx_decision")
        and _has_column(engine, "budget_line", "decision_id")
        and _has_column(engine, "finance_transaction", "decision_id")
        and _has_element_type(engine)
    )


def test_deploy_upgrade_downgrade_and_upgrade_again():
    with deploy_db("m1860") as (url, engine):
        head = version(engine)
        assert _present(engine)

        # Exakt auf 1860 downgraden (nicht mit dem globalen Head gleichsetzen) -> Stand der Migration.
        ok(alembic(url, "downgrade", REVISION))
        assert version(engine) == REVISION
        assert _present(engine)

        # downgrade 1860 -> 1850: Tabelle, Trigger, Spalten und Element-Typ wieder weg (sauberes down()).
        ok(alembic(url, "downgrade", PREV_REVISION))
        assert version(engine) == PREV_REVISION
        assert not _has_table(engine, "finance_decision")
        assert not _has_trigger(engine, "trg_finance_tx_decision")
        assert not _has_column(engine, "budget_line", "decision_id")
        assert not _has_column(engine, "finance_transaction", "decision_id")
        assert not _has_element_type(engine)
        # Der Budget-Guard aus 1850 ist weiterhin da (HX010/HX011 ohne HX012).
        assert _has_trigger(engine, "trg_budget_line_guard")

        # upgrade zurück auf head: alles wieder da (idempotentes up()).
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        assert _present(engine)
