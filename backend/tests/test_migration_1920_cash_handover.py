"""Deploy-naher Migrationstest für 1920_cash_handover.

1920 ist rein strukturell/additiv (Paket 6): zwei neue, leere Tabellen (``cash_handover``,
``cash_handover_line``) mit RLS und je zwei BEFORE-Guard-Triggern (Basis-Guard + Frozen-Guard). Keine
Änderung an Bestandsdaten, kein Backfill.

Geprüft wird daher - wie ``test_migration_1880`` - strukturell der Rundlauf: Stand nach
``upgrade head`` → **exakt auf 1920 downgraden** (alles da) → auf 1910 downgraden (Tabellen, Trigger
und Funktionen weg) → wieder ``upgrade head`` (idempotentes ``up()``). **Nicht** mit dem globalen Head
gleichsetzen (sonst bricht der Test, sobald eine spätere Migration dazukommt).

Die fachliche Wirkung (unabhängige Saldo-Nachrechnung, Guards HX024/HX026, Unveränderlichkeit HX027/
HX028, Isolation) prüft ``test_finance_handover.py`` gegen die normale Test-DB mit RLS.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, ok, version

pytestmark = pytest.mark.serial

PREV_REVISION = "1910_cross_book_transfer"
REVISION = "1920_cash_handover"


def _has_table(engine, table: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = :t"
        ), {"t": table}).first())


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
        _has_table(engine, "cash_handover")
        and _has_table(engine, "cash_handover_line")
        and _rls_enabled(engine, "cash_handover")
        and _rls_enabled(engine, "cash_handover_line")
        and _has_trigger(engine, "trg_cash_handover_guard")
        and _has_trigger(engine, "trg_cash_handover_zfrozen")
        and _has_trigger(engine, "trg_cash_handover_line_guard")
        and _has_trigger(engine, "trg_cash_handover_line_zfrozen")
        and _has_function(engine, "hocx_cash_handover_guard")
        and _has_function(engine, "hocx_cash_handover_frozen_guard")
        and _has_function(engine, "hocx_cash_handover_line_guard")
        and _has_function(engine, "hocx_cash_handover_line_frozen_guard")
    )


def _absent(engine) -> bool:
    return (
        not _has_table(engine, "cash_handover")
        and not _has_table(engine, "cash_handover_line")
        and not _has_function(engine, "hocx_cash_handover_guard")
        and not _has_function(engine, "hocx_cash_handover_frozen_guard")
        and not _has_function(engine, "hocx_cash_handover_line_guard")
        and not _has_function(engine, "hocx_cash_handover_line_frozen_guard")
    )


def test_deploy_upgrade_downgrade_and_upgrade_again():
    with deploy_db("m1920") as (url, engine):
        head = version(engine)
        assert _present(engine)

        # Exakt auf 1920 downgraden (nicht mit dem globalen Head gleichsetzen) → Stand der Migration.
        ok(alembic(url, "downgrade", REVISION))
        assert version(engine) == REVISION
        assert _present(engine)

        # downgrade 1920 → 1910: Tabellen, Trigger und Funktionen weg.
        ok(alembic(url, "downgrade", PREV_REVISION))
        assert version(engine) == PREV_REVISION
        assert _absent(engine)

        # upgrade zurück auf head: alles wieder da (idempotentes up()).
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        assert _present(engine)
