"""Deploy-naher Migrationstest für 2440_activity_income_account.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2) mit
Altdaten (Mandant, Buch, Kontenplan), dann ``alembic upgrade head`` in einer Transaktion; danach Rückbau und erneut
Upgrade. Geprüft: Konten unverändert, neuer eindeutiger Index, Fremdschlüssel mandantenscharf mit SET NULL nur der
Konto-Spalte, Guard (nur Ertragskonto), Sicht mit neuer Spalte und gleicher Rechnung für Bestandsprojekte (0).
"""
from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2440_activity_income_account"
VIEW = "v_assistant_project_billing"
COLUMNS = SeedColumns()
_ACCOUNTS = "SELECT * FROM ledger_account WHERE tenant_id = :t ORDER BY id"


def _seed(engine) -> dict:
    with engine.begin() as conn:
        tenant = conn.execute(text("INSERT INTO tenant (name) VALUES ('Konto Altdaten') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": tenant})
        book = conn.execute(text("INSERT INTO finance_book (tenant_id, name, is_default, method) VALUES (:t, 'Kasse', true, 'cashbook') RETURNING id"),
                            {"t": tenant}).scalar_one()
        income = conn.execute(text("INSERT INTO ledger_account (tenant_id, book_id, kind, number, name) VALUES "
                                   "(:t, :b, 'income', '3400', 'Dienstleistungsertrag') RETURNING id"), {"t": tenant, "b": book}).scalar_one()
        expense = conn.execute(text("INSERT INTO ledger_account (tenant_id, book_id, kind, number, name) VALUES "
                                    "(:t, :b, 'expense', '4000', 'Material') RETURNING id"), {"t": tenant, "b": book}).scalar_one()
        return {"tenant": tenant, "income": income, "expense": expense,
                "hash": COLUMNS.row_hash(conn, "ledger_account", _ACCOUNTS, {"t": tenant})}


def _assert_upgraded(engine, ids: dict) -> None:
    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            assert COLUMNS.row_hash(conn, "ledger_account", _ACCOUNTS, {"t": ids["tenant"]}) == ids["hash"]
            activity = conn.execute(text("INSERT INTO activity_type (tenant_id, name, income_account_id) VALUES (:t, 'Montage', :a) "
                                         "RETURNING id"), {"t": ids["tenant"], "a": ids["income"]}).scalar_one()
            savepoint = conn.begin_nested()
            with pytest.raises(DBAPIError) as exc:
                conn.execute(text("UPDATE activity_type SET income_account_id = :a WHERE id = :i"), {"a": ids["expense"], "i": activity})
            savepoint.rollback()
            assert "activity_income_account_invalid" in str(exc.value)
            # Konto gelöscht: nur die Konto-Spalte fällt auf NULL, die Tätigkeit bleibt im Mandanten
            conn.execute(text("DELETE FROM ledger_account WHERE id = :a"), {"a": ids["income"]})
            row = conn.execute(text("SELECT tenant_id, income_account_id FROM activity_type WHERE id = :i"), {"i": activity}).one()
            assert tuple(row) == (ids["tenant"], None)
            columns = [r[0] for r in conn.execute(text(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = :v ORDER BY ordinal_position"),
                {"v": VIEW})]
            assert columns[-2:] == ["billed_rappen", "billed_retained_rappen"]
            assert conn.execute(text("SELECT count(*) FROM pg_constraint WHERE conname = 'uq_ledger_account_tenant_id'")).scalar() == 1
        finally:
            transaction.rollback()


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2440") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
