"""Deploy-naher Migrationstest für 1190_finance_receipt.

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
REVISION = "1190_finance_receipt"


def _seed(engine) -> dict:
    """Stand BASE_REVISION: zwei Mandanten, je Konto, Buchung und Datei (Kontext «ablage»)."""
    with engine.begin() as conn:
        q = lambda sql, **params: conn.execute(text(sql), params)  # noqa: E731
        ids: dict = {}
        for key in ("a", "b"):
            tenant = q("INSERT INTO tenant (name) VALUES (:n) RETURNING id", n=f"m1190-{key}").scalar_one()
            account = q("INSERT INTO finance_account (tenant_id, name) VALUES (:t, 'Kasse') RETURNING id", t=tenant).scalar_one()
            transaction = q("INSERT INTO finance_transaction (account_id, amount, description, transaction_date) "
                            "VALUES (:a, -12.50, 'Znüni', (now() AT TIME ZONE 'Europe/Zurich')::date) RETURNING id", a=account).scalar_one()
            stored = q("INSERT INTO stored_file (tenant_id, original_name, mime_type, storage_path) "
                       "VALUES (:t, 'quittung.pdf', 'application/pdf', :p) RETURNING id", t=tenant, p=f"m1190/{key}.pdf").scalar_one()
            ids[key] = {"tenant": tenant, "transaction": transaction, "file": stored}
    return ids


def _assert_upgraded(engine, ids: dict) -> None:
    """Tabelle mit RLS, Bestand unverändert («ablage»); ein Beleg setzt den Kontext «finanzen», eine
    fremde Buchung oder Datei lehnt der Trigger ab (alles in Savepoints, danach zurückgerollt)."""
    a, b = ids["a"], ids["b"]
    with engine.begin() as conn:
        q = lambda sql, **params: conn.execute(text(sql), params)  # noqa: E731
        assert q("SELECT relrowsecurity FROM pg_class WHERE relname = 'finance_receipt'").scalar_one() is True
        assert q("SELECT context_type FROM stored_file WHERE id = :i", i=a["file"]).scalar_one() == "ablage"
        conn.execute(text("SAVEPOINT m1190"))
        q("INSERT INTO finance_receipt (tenant_id, transaction_id, stored_file_id) VALUES (:t, :x, :f)",
          t=a["tenant"], x=a["transaction"], f=a["file"])
        row = q("SELECT context_type, context_id FROM stored_file WHERE id = :i", i=a["file"]).one()
        assert (row.context_type, row.context_id) == ("finanzen", a["transaction"])
        conn.execute(text("ROLLBACK TO SAVEPOINT m1190"))
        for transaction, stored in ((b["transaction"], a["file"]), (a["transaction"], b["file"])):
            conn.execute(text("SAVEPOINT m1190_foreign"))
            with pytest.raises(Exception, match="Mandanten"):
                q("INSERT INTO finance_receipt (tenant_id, transaction_id, stored_file_id) VALUES (:t, :x, :f)",
                  t=a["tenant"], x=transaction, f=stored)
            conn.execute(text("ROLLBACK TO SAVEPOINT m1190_foreign"))


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m1190") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
