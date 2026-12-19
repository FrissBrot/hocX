"""Deploy-naher Migrationstest für 1910_cross_book_transfer.

1910 ist rein strukturell/additiv (Paket 5): eine neue, nullable Spalte ``finance_transaction.transfer_group``
(UUID) plus Teilindex ``idx_finance_transaction_transfer_group``. Keine neue Tabelle, kein Trigger,
keine Änderung an Bestandsdaten, kein Backfill.

Geprüft wird daher - wie ``test_migration_1880``/``1890`` - strukturell der Rundlauf: Stand nach
``upgrade head`` -> exakt auf 1910 downgraden (Spalte + Index da) -> auf 1900 downgraden (beides weg)
-> wieder ``upgrade head`` (idempotentes ``up()``). **Nicht** mit dem globalen Head gleichsetzen
(sonst bricht der Test, sobald eine spätere Migration dazukommt).

Die fachliche Wirkung (atomarer Innentransfer, Storno beider Beine, Elimination in der Konsolidierung,
Mandanten-/Buch-Isolation) prüft ``test_finance_transfer_service.py``/``test_finance_transfer_api.py``
und ``test_accounting_reports.py`` gegen die normale Test-DB mit RLS.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, ok, version

pytestmark = pytest.mark.serial

PREV_REVISION = "1900_finance_asset_depreciation"
REVISION = "1910_cross_book_transfer"


def _has_column(engine, table: str, column: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text(
            "SELECT 1 FROM information_schema.columns WHERE table_schema = 'public' AND table_name = :t AND column_name = :c"
        ), {"t": table, "c": column}).first())


def _has_index(engine, name: str) -> bool:
    with engine.connect() as conn:
        return bool(conn.execute(text("SELECT 1 FROM pg_class WHERE relkind = 'i' AND relname = :n"), {"n": name}).first())


def _present(engine) -> bool:
    return (
        _has_column(engine, "finance_transaction", "transfer_group")
        and _has_index(engine, "idx_finance_transaction_transfer_group")
    )


def _absent(engine) -> bool:
    return (
        not _has_column(engine, "finance_transaction", "transfer_group")
        and not _has_index(engine, "idx_finance_transaction_transfer_group")
    )


def test_deploy_upgrade_downgrade_and_upgrade_again():
    with deploy_db("m1910") as (url, engine):
        head = version(engine)
        assert _present(engine)

        # Exakt auf 1910 downgraden (nicht mit dem globalen Head gleichsetzen) -> Stand der Migration.
        ok(alembic(url, "downgrade", REVISION))
        assert version(engine) == REVISION
        assert _present(engine)

        # downgrade 1910 -> 1900: Spalte und Index weg.
        ok(alembic(url, "downgrade", PREV_REVISION))
        assert version(engine) == PREV_REVISION
        assert _absent(engine)

        # upgrade zurück auf head: alles wieder da (idempotentes up()).
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        assert _present(engine)
