"""Deploy-naher Migrationstest für 2310_dunning_fees.

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (1950_invoice_editor_v2),
Daten in ALLEN von der Migration berührten Tabellen, dann ``alembic upgrade head`` in einer
Transaktion; danach Rückbau und erneut Upgrade. Bestand ohne Gebühren: neue Spalten 0/leer, Beträge und Buchungen unverändert, Sichten lesbar.
"""
from __future__ import annotations

import json
from datetime import date

import pytest
from sqlalchemy import text

from tests.migration_deploy import alembic, deploy_db, deploy_upgrade, ok, version
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

# Stand des letzten Release-Tags v1.18.0 (beim Anlegen ermittelt; bei Rebase auf neueren Release anpassen)
BASE_REVISION = "1950_invoice_editor_v2"
REVISION = "2310_dunning_fees"


def _seed(engine) -> dict:
    """Bestand v1.18.0: doppisches Buch mit offener, teilbezahlter und bezahlter Rechnung (Zahlung, Rückbuchung,
    Gutschrift), Kassenbuch-Buch mit offener Rechnung und Erinnerung."""
    year = swiss_today().year
    day = date(year, 2, 1)
    snapshot = json.dumps({"name": "Pia Dritt", "street": "Gasse 2", "postal_code": "9400", "town": "Rorschach", "country": "CH"})
    creditor = json.dumps({"name": "Gebühren Bestand", "iban": "CH4431999123000889012", "iban_type": "qr_iban"})
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('Gebühren Bestand', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        books = []
        for name, method, chart, default in (("Hauptbuch", "double", "jugendverein", True), ("Leiterkasse", "cashbook", None, False)):
            book = conn.execute(text(
                "INSERT INTO finance_book (tenant_id, name, currency, is_default, method, chart) "
                "VALUES (:t, :n, 'CHF', :d, :m, :c) RETURNING id"), {"t": t, "n": name, "d": default, "m": method, "c": chart}).scalar_one()
            conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:b)"), {"b": book})
            books.append(book)
        invoices = []
        for book, total, paid, status in ((books[0], 5_000, 0, "issued"), (books[0], 4_000, 1_500, "partially_paid"),
                                          (books[0], 2_000, 2_000, "paid"), (books[1], 3_000, 0, "issued")):
            fees = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'member_fees'"), {"b": book}).scalar_one()
            inv = conn.execute(text(
                "INSERT INTO invoice (tenant_id, book_id, status, recipient_snapshot, creditor_snapshot, currency, total_rappen, paid_rappen, "
                "issue_date, due_date, reference_type) VALUES (:t, :b, 'draft', CAST(:rs AS jsonb), CAST(:cs AS jsonb), 'CHF', :total, 0, "
                ":d, :d, 'NON') RETURNING id"), {"t": t, "b": book, "rs": snapshot, "cs": creditor, "total": total, "d": day}).scalar_one()
            conn.execute(text(
                "INSERT INTO invoice_line (tenant_id, invoice_id, position, description, quantity, unit_rappen, amount_rappen, income_account_id) "
                "VALUES (:t, :i, 1, 'Beitrag', 1, :a, :a, :inc)"), {"t": t, "i": inv, "a": total, "inc": fees})
            conn.execute(text("UPDATE invoice SET status = :s, number = :n, paid_rappen = :p WHERE id = :i"),
                         {"s": status, "n": f"{year}-{len(invoices) + 1:04d}", "p": paid, "i": inv})
            invoices.append(inv)
        for inv, amount, source in ((invoices[1], 1_000, "manual"), (invoices[1], 500, "credit"), (invoices[2], 2_000, "bank"),
                                    (invoices[2], 300, "bank"), (invoices[2], -300, "bank")):
            conn.execute(text("INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source) "
                              "VALUES (:t, :i, :a, :d, :s)"), {"t": t, "i": inv, "a": amount, "d": day, "s": source})
        conn.execute(text("INSERT INTO invoice_reminder (tenant_id, invoice_id, level, status, mode) VALUES (:t, :i, 1, 'proposed', 'manual')"),
                     {"t": t, "i": invoices[3]})
    ids = {"t": t, "books": books, "invoices": invoices}
    ids["fingerprint"] = _fingerprint(engine, ids)
    return ids


def _fingerprint(engine, ids: dict) -> tuple:
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        invoices = conn.execute(text(
            "SELECT id, status, total_rappen, paid_rappen FROM invoice WHERE tenant_id = :t ORDER BY id"), p).all()
        payments = conn.execute(text(
            "SELECT id, invoice_id, amount_rappen, source FROM invoice_payment WHERE tenant_id = :t ORDER BY id"), p).all()
        ledger = conn.execute(text("SELECT count(*), coalesce(sum(debit_rappen), 0) FROM ledger_line WHERE tenant_id = :t"), p).one()
    return tuple(map(tuple, invoices)), tuple(map(tuple, payments)), tuple(ledger)


def _assert_upgraded(engine, ids: dict) -> None:
    # Qualitätsregel Finanzen 10: Beträge, Status und Buchungen vorher = nachher; neue Spalten 0 bzw. leer
    assert _fingerprint(engine, ids) == ids["fingerprint"]
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM invoice WHERE tenant_id = :t AND (fees_rappen <> 0 OR fees_paid_rappen <> 0)"),
                            p).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM invoice_payment WHERE tenant_id = :t AND fee_rappen <> 0"), p).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM finance_book WHERE tenant_id = :t AND reminder_fees_rappen <> '{}'"),
                            p).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM invoice_fee")).scalar_one() == 0
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = 'invoice_fee'")).scalar_one() is True
        # Sichten des Assistenten bleiben lesbar (Systemkontext ohne Mandant: keine Zeilen, aber gültiges SQL)
        for view in ("v_assistant_finance_open", "v_assistant_partner_receivable", "v_assistant_finance_dunning"):
            conn.execute(text(f"SELECT * FROM public.{view} LIMIT 1"))  # sql-ok: feste Sichtnamen
        cols = set(conn.execute(text(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'v_assistant_partner_receivable'")).scalars())
        assert "fees_open_rappen" in cols


def test_deploy_upgrade_from_last_release_downgrade_and_upgrade_again():
    with deploy_db("m2310") as (url, engine):
        head = version(engine)
        ids = deploy_upgrade(url, engine, BASE_REVISION, _seed)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BASE_REVISION))
        assert version(engine) == BASE_REVISION
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
