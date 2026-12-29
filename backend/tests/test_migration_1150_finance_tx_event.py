"""Deploy-naher Migrationstest für 1150_finance_tx_event.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1010_log_chain_verify_batches),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.14.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1010_log_chain_verify_batches"
REVISION = "1150_finance_tx_event"


def _seed(engine) -> dict:
    """Stand BASE_REVISION: Mandant mit Termin, Konto und Buchung (berührt nur finance_transaction)."""
    with engine.begin() as conn:
        q = lambda sql, **params: conn.execute(text(sql), params)  # noqa: E731
        tenant = q("INSERT INTO tenant (name) VALUES ('m1150') RETURNING id").scalar_one()
        event = q("INSERT INTO event (tenant_id, title, event_date, event_category_id) VALUES (:t, 'Lager', (now() AT TIME ZONE 'Europe/Zurich')::date, 1) RETURNING id",
                  t=tenant).scalar_one()
        account = q("INSERT INTO finance_account (tenant_id, name) VALUES (:t, 'Kasse') RETURNING id", t=tenant).scalar_one()
        transaction = q("INSERT INTO finance_transaction (account_id, amount, description, transaction_date) "
                        "VALUES (:a, -12.50, 'Znüni', (now() AT TIME ZONE 'Europe/Zurich')::date) RETURNING id", a=account).scalar_one()
    return {"tenant": tenant, "event": event, "transaction": transaction}


def _assert_upgraded(engine, ids: dict) -> None:
    """Spalte leer, Buchung und Hauptbuch unverändert; Verknüpfen ändert das Hauptbuch nicht und
    Löschen des Termins setzt die Verknüpfung auf NULL (in einem Savepoint, danach zurückgerollt)."""
    with engine.begin() as conn:
        q = lambda sql, **params: conn.execute(text(sql), params)  # noqa: E731
        row = q("SELECT event_id, amount FROM finance_transaction WHERE id = :i", i=ids["transaction"]).one()
        assert row.event_id is None
        assert str(row.amount) == "-12.50"
        assert q("SELECT count(*) FROM pg_indexes WHERE indexname = 'idx_finance_transaction_event'").scalar_one() == 1
        entry_before = q("SELECT id, entry_date, description FROM ledger_entry WHERE finance_transaction_id = :i", i=ids["transaction"]).one_or_none()
        conn.execute(text("SAVEPOINT m1150"))
        q("UPDATE finance_transaction SET event_id = :e WHERE id = :i", e=ids["event"], i=ids["transaction"])
        assert q("SELECT id, entry_date, description FROM ledger_entry WHERE finance_transaction_id = :i", i=ids["transaction"]).one_or_none() == entry_before
        q("DELETE FROM event WHERE id = :e", e=ids["event"])
        assert q("SELECT event_id FROM finance_transaction WHERE id = :i", i=ids["transaction"]).scalar_one() is None
        conn.execute(text("ROLLBACK TO SAVEPOINT m1150"))


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1150") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
