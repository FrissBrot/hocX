"""Deploy-naher Migrationstest für 2370_finance_method_back.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Ergänze ``_seed`` und ``_assert_upgraded``.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text  # noqa: F401  (für _seed/_assert_upgraded)

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2370_finance_method_back"


def _seed(engine) -> dict:
    """Bestand v1.18.0: doppisches Buch mit Journal (Abgrenzung offen) und Kassenbuch-Buchung, ein Kassenbuch-Buch."""
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('Rückweg Bestand', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        books = []
        for name, method, chart, default in (("Hauptbuch", "double", "jugendverein", True), ("Lagerkasse", "cashbook", None, False)):
            book = conn.execute(text(
                "INSERT INTO finance_book (tenant_id, name, currency, is_default, method, chart) "
                "VALUES (:t, :n, 'CHF', :d, :m, :c) RETURNING id"), {"t": t, "n": name, "d": default, "m": method, "c": chart}).scalar_one()
            conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:b)"), {"b": book})
            books.append(book)
        account = conn.execute(text("INSERT INTO finance_account (tenant_id, book_id, name) VALUES (:t, :b, 'Kasse') RETURNING id"),
                               {"t": t, "b": books[0]}).scalar_one()
        material = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'material'"), {"b": books[0]}).scalar_one()
        conn.execute(text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
                          "VALUES (:a, -12.50, 'Bestand', CURRENT_DATE, :c)"), {"a": account, "c": material})
    ids = {"t": t, "books": books}
    ids["fingerprint"] = _fingerprint(engine, ids)
    return ids


def _fingerprint(engine, ids: dict) -> tuple:
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        books = conn.execute(text("SELECT id, method, chart FROM finance_book WHERE tenant_id = :t ORDER BY id"), p).all()
        ledger = conn.execute(text("SELECT count(*), coalesce(sum(debit_rappen), 0), coalesce(sum(credit_rappen), 0) "
                                   "FROM ledger_line WHERE tenant_id = :t"), p).one()
    return tuple(map(tuple, books)), tuple(ledger)


def _assert_upgraded(engine, ids: dict) -> None:
    # Qualitätsregel Finanzen 10: Bücher und Hauptbuch vorher = nachher; neue Spalten leer
    assert _fingerprint(engine, ids) == ids["fingerprint"]
    with engine.connect() as conn:
        row = conn.execute(text("SELECT count(*) FROM finance_book WHERE tenant_id = :t AND (cashbook_since IS NOT NULL "
                                "OR cashbook_planned_from IS NOT NULL)"), {"t": ids["t"]}).scalar_one()
        assert row == 0
        assert conn.execute(text("SELECT count(*) FROM pg_trigger WHERE tgname = 'trg_ledger_entry_cashbook_guard'")).scalar_one() == 1
    with engine.connect() as conn:
        body = conn.execute(text("SELECT prosrc FROM pg_proc WHERE proname = 'hocx_finance_book_guard'")).scalar_one()
        assert "cashbook_since" in body and "finance_book_method_locked" in body


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2370") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
