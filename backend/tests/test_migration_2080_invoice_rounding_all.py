"""Deploy-naher Migrationstest für 2080_invoice_rounding_all (Rundung aller Rechnungen, Kassenbuch-Aufteilung, 1.19 MW3).

Stand des letzten Release-Tags (v1.17.0) mit einer Organisation, ``upgrade head`` in EINER Transaktion; danach ein Schritt
direkt vor dieser Migration (``2070_document_text_trigram``) mit Finanz-Altdaten in allen berührten Tabellen (ausgestellte
Rechnung ohne MWST mit Total NICHT durch 5 teilbar, Teilzahlung, Rückbuchung, Entwurf), dann ``upgrade head``, Rückbau
und erneut Upgrade. Qualitätsregel Finanzen 10: Fingerabdruck der alten Spalten (``SeedColumns``) und Summen bleiben
gleich; Altrechnungen ohne Rundung bleiben gültig; danach greifen die neuen Regeln.
"""
from __future__ import annotations

import json
from datetime import date

import pytest
from sqlalchemy import text

from tests.migration_deploy import SeedColumns, alembic, deploy_db, deploy_upgrade, ok, version
from app.core.swiss_date import swiss_today

pytestmark = pytest.mark.serial

BASE_REVISION = "1660_connector_extraction_level"
BEFORE = "2070_document_text_trigram"
REVISION = "2080_invoice_rounding_all"


def _seed_release(engine) -> dict:
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('MW3 Release', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
    return {"release_tenant": t}


def _seed_finance(engine) -> dict:
    year = swiss_today().year
    snapshot = json.dumps({"name": "Pia Dritt", "street": "Gasse 2", "postal_code": "9400", "town": "Rorschach", "country": "CH"})
    creditor = json.dumps({"name": "MW3 Altdaten", "iban": "CH4431999123000889012", "iban_type": "qr_iban"})
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('MW3 Altdaten', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        book = conn.execute(text(
            "INSERT INTO finance_book (tenant_id, name, currency, is_default, method) "
            "VALUES (:t, 'Kasse', 'CHF', true, 'cashbook') RETURNING id"), {"t": t}).scalar_one()
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:b)"), {"b": book})
        income = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'member_fees'"), {"b": book}).scalar_one()
        cash = conn.execute(text(
            "INSERT INTO finance_account (tenant_id, book_id, name, currency_label) VALUES (:t, :b, 'Bank', 'CHF') RETURNING id"),
            {"t": t, "b": book}).scalar_one()
        ids = {"t": t, "book": book, "income": income, "cash": cash, "year": year}
        invoices = []
        for status, total in (("issued", 1_234), ("draft", 999)):
            invoice = conn.execute(text(
                "INSERT INTO invoice (tenant_id, book_id, status, recipient_snapshot, creditor_snapshot, currency, total_rappen, "
                "paid_rappen, issue_date, due_date, reference_type) VALUES (:t, :b, 'draft', CAST(:rs AS jsonb), CAST(:cs AS jsonb), "
                "'CHF', :total, 0, :d, :d, 'NON') RETURNING id"),
                {"t": t, "b": book, "rs": snapshot, "cs": creditor, "total": total, "d": date(year, 1, 10)}).scalar_one()
            conn.execute(text(
                "INSERT INTO invoice_line (tenant_id, invoice_id, position, description, quantity, unit_rappen, amount_rappen, income_account_id) "
                "VALUES (:t, :i, 1, 'Beitrag', 1, :a, :a, :inc)"), {"t": t, "i": invoice, "a": total, "inc": income})
            if status == "issued":
                conn.execute(text("UPDATE invoice SET status = 'issued', number = :n WHERE id = :i"), {"n": f"{year}-0001", "i": invoice})
                tx = conn.execute(text(
                    "INSERT INTO finance_transaction (account_id, book_id, amount, description, transaction_date, category_id) "
                    "VALUES (:a, :b, 5.00, 'Zahlung', :d, :c) RETURNING id"), {"a": cash, "b": book, "d": date(year, 1, 20), "c": income}).scalar_one()
                pay = conn.execute(text(
                    "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source, finance_transaction_id) "
                    "VALUES (:t, :i, 500, :d, 'bank', :tx) RETURNING id"), {"t": t, "i": invoice, "d": date(year, 1, 20), "tx": tx}).scalar_one()
                conn.execute(text(
                    "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source, reversed_payment_id) "
                    "VALUES (:t, :i, -500, :d, 'bank', :p)"), {"t": t, "i": invoice, "d": date(year, 1, 21), "p": pay})
                conn.execute(text(
                    "INSERT INTO finance_transaction (account_id, book_id, amount, description, transaction_date, category_id, reversal_of_id, "
                    "reversal_reason) VALUES (:a, :b, -5.00, 'Zahlung', :d, :c, :r, 'Storno Bankabgleich')"), {"a": cash, "b": book, "d": date(year, 1, 21), "c": income, "r": tx})
            invoices.append(invoice)
    ids.update({"issued": invoices[0], "draft": invoices[1]})
    ids["fingerprint"] = _fingerprint(engine, ids)
    return ids


_SEED = SeedColumns()


def _fingerprint(engine, ids: dict) -> dict:
    p = {"t": ids["t"], "cash": ids["cash"]}
    with engine.connect() as conn:
        rows = {
            "invoice": _SEED.row_hash(conn, "invoice", "SELECT * FROM invoice WHERE tenant_id = :t", p),
            "invoice_line": _SEED.row_hash(conn, "invoice_line", "SELECT * FROM invoice_line WHERE tenant_id = :t", p),
            "invoice_payment": _SEED.row_hash(conn, "invoice_payment", "SELECT * FROM invoice_payment WHERE tenant_id = :t", p),
            "finance_transaction": _SEED.row_hash(conn, "finance_transaction", "SELECT * FROM finance_transaction WHERE account_id = :cash", p),
        }
        totals = conn.execute(text("SELECT sum(total_rappen), sum(paid_rappen) FROM invoice WHERE tenant_id = :t"), p).one()
    return {**rows, "totals": tuple(int(v) for v in totals)}


def _rejects(engine, sql: str, params: dict, marker: str) -> None:
    with pytest.raises(Exception, match=marker):
        with engine.begin() as bad:
            bad.execute(text(sql), params)
            bad.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def _assert_upgraded(engine, ids: dict) -> None:
    assert _fingerprint(engine, ids) == ids["fingerprint"]
    assert ids["fingerprint"]["totals"] == (1_234 + 999, 0)
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        assert conn.execute(text(
            "SELECT count(*) FROM invoice_payment WHERE tenant_id = :t AND (booked_split IS NOT NULL OR transaction_ids IS NOT NULL)"),
            p).scalar_one() == 0
        assert conn.execute(text(
            "SELECT count(*) FROM invoice WHERE tenant_id = :t AND payable_rounding_rappen IS NOT NULL"), p).scalar_one() == 0
        assert conn.execute(text(
            "SELECT has_function_privilege('public', p.oid, 'EXECUTE') FROM pg_proc p WHERE p.proname = 'hocx_invoice_payment_split_check'"
        )).scalar_one() is False
    # Neue Regeln: Ausstellen ohne Rundung abgelehnt, auch ohne MWST; mit Rundung und passendem Total geht es
    _rejects(engine, "UPDATE invoice SET status = 'issued', number = 'X-2' WHERE id = :i", {"i": ids["draft"]}, "invoice_rounding_missing")
    _rejects(engine, "UPDATE invoice SET payable_rounding_rappen = 1, total_rappen = 1000, status = 'issued', number = 'X-2' WHERE id = :i",
             {"i": ids["draft"]}, "invoice_rounding_account_invalid|invoice_rounding_missing")
    with engine.begin() as conn:
        conn.execute(text("UPDATE invoice SET payable_rounding_rappen = 1, total_rappen = 1000 WHERE id = :i"), {"i": ids["draft"]})
        conn.execute(text("UPDATE invoice SET payable_rounding_rappen = NULL, total_rappen = 999 WHERE id = :i"), {"i": ids["draft"]})
    # Aufteilung einer Zahlung nur mit passender Summe; Gutschrift ohne Aufteilung
    split = json.dumps({"income": [{"account_id": ids["income"], "rappen": 90}], "vat_rappen": 0, "rounding_rappen": 0})
    _rejects(engine, "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source, booked_split) "
             "VALUES (:t, :i, 100, (now() AT TIME ZONE 'Europe/Zurich')::date, 'manual', CAST(:s AS jsonb))",
             {"t": ids["t"], "i": ids["issued"], "s": split}, "invoice_payment_split_invalid")
    assert _fingerprint(engine, ids) == ids["fingerprint"]


def test_deploy_upgrade_from_last_release_with_cashbook_data_downgrade_and_upgrade_again():
    with deploy_db("mw3") as (url, engine):
        head = version(engine)
        release = deploy_upgrade(url, engine, BASE_REVISION, _seed_release)
        assert version(engine) == head and release["release_tenant"]

        ids = deploy_upgrade(url, engine, BEFORE, _seed_finance)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BEFORE))
        assert version(engine) == BEFORE
        assert _fingerprint(engine, ids) == ids["fingerprint"]
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)
