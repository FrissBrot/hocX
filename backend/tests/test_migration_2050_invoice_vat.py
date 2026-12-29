"""Deploy-naher Migrationstest für 2050_invoice_vat (MWST-Ausweis, 1.19 MW).

Bildet den Deploy ab (backend/tests/migration_deploy.py): Stand des letzten Release-Tags (v1.17.0,
``1660_connector_extraction_level``) mit einem Verein, dann ``alembic upgrade head`` in EINER Transaktion. Danach ein
zweiter Schritt direkt vor dieser Migration (``2040_project_cost_center``): Finanz-Altdaten in ALLEN berührten Tabellen
(Buch mit Kontenrahmen, ausgestellte Rechnung mit Ausstellungs-Buchung, Entwurf, Zahlung), dann ``upgrade head``,
Rückbau und erneut Upgrade.

Qualitätsregel Finanzen 10: Fingerabdruck (Hash über alle alten Spalten jeder Rechnung, Position, Buchung, Hauptbuch-
Zeile und jedes Buchs) sowie Summen je Konto bleiben über Upgrade, Rückbau und erneutes Upgrade identisch; die neuen
Spalten sind bei Altdaten leer (Bücher: nicht MWST-pflichtig, Rundung 1). Danach greifen die neuen Regeln auf den
Altdaten (MWST-Spalten einer ausgestellten Rechnung eingefroren, Aufstellung nachgerechnet, Steuerkonto im Buch).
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
BEFORE = "2040_project_cost_center"
REVISION = "2050_invoice_vat"
_NEW_INVOICE = ("vat_number", "vat_account_id", "vat_rounding_rappen", "net_rappen", "vat_rappen", "vat_breakdown")
_NEW_LINE = ("vat_code", "vat_rate_bp")
_NEW_BOOK = ("vat_enabled", "vat_number", "vat_account_id", "vat_rounding_rappen")


def _seed_release(engine) -> dict:
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('MW Release', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
    return {"release_tenant": t}


def _seed_finance(engine) -> dict:
    year = swiss_today().year
    with engine.begin() as conn:
        t = conn.execute(text("INSERT INTO tenant (name, finance_currency) VALUES ('MW Altdaten', 'CHF') RETURNING id")).scalar_one()
        conn.execute(text("SELECT public.hocx_seed_tenant_roles(:t)"), {"t": t})
        book = conn.execute(text(
            "INSERT INTO finance_book (tenant_id, name, currency, is_default, method, chart) "
            "VALUES (:t, 'Hauptbuch', 'CHF', true, 'double', 'jugendverein') RETURNING id"), {"t": t}).scalar_one()
        conn.execute(text("SELECT public.hocx_ledger_ensure_chart(:b)"), {"b": book})
        cash = conn.execute(text(
            "INSERT INTO finance_account (tenant_id, book_id, name, currency_label) VALUES (:t, :b, 'Bank', 'CHF') RETURNING id"),
            {"t": t, "b": book}).scalar_one()
        income = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'member_fees'"), {"b": book}).scalar_one()
        liability = conn.execute(text(
            "INSERT INTO ledger_account (tenant_id, book_id, kind, number, name) VALUES (:t, :b, 'liability', '219', 'Darlehen') RETURNING id"),
            {"t": t, "b": book}).scalar_one()
        receivables = conn.execute(text(
            "INSERT INTO ledger_account (tenant_id, book_id, kind, number, template_key, is_system) "
            "VALUES (:t, :b, 'asset', '114', 'receivables', true) ON CONFLICT DO NOTHING RETURNING id"), {"t": t, "b": book}).scalar()
        if receivables is None:
            receivables = conn.execute(text("SELECT id FROM ledger_account WHERE book_id = :b AND template_key = 'receivables'"), {"b": book}).scalar_one()
        snapshot = json.dumps({"name": "Pia Dritt", "street": "Gasse 2", "postal_code": "9400", "town": "Rorschach", "country": "CH", "has_address": True})
        creditor = json.dumps({"name": "MW Altdaten", "iban": "CH4431999123000889012", "iban_type": "qr_iban"})
        invoices = []
        for status, total in (("draft", 1500), ("issued", 19975)):
            invoice = conn.execute(text(
                "INSERT INTO invoice (tenant_id, book_id, status, recipient_snapshot, creditor_snapshot, currency, total_rappen, paid_rappen, "
                "issue_date, due_date, reference_type, message) VALUES (:t, :b, 'draft', CAST(:rs AS jsonb), CAST(:cs AS jsonb), 'CHF', :total, 0, "
                ":iss, :due, 'NON', 'Beitrag') RETURNING id"),
                {"t": t, "b": book, "rs": snapshot, "cs": creditor, "total": total, "iss": date(year, 1, 15), "due": date(year, 2, 14)}).scalar_one()
            conn.execute(text(
                "INSERT INTO invoice_line (tenant_id, invoice_id, position, description, quantity, unit_rappen, amount_rappen, income_account_id) "
                "VALUES (:t, :i, 1, 'Beitrag', 1, :a, :a, :inc)"), {"t": t, "i": invoice, "a": total, "inc": income})
            if status == "issued":
                entry = conn.execute(text(
                    "INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) "
                    "VALUES (:t, :b, :d, 'Rechnung', 'invoice') RETURNING id"), {"t": t, "b": book, "d": date(year, 1, 15)}).scalar_one()
                for account, debit, credit in ((receivables, total, 0), (income, 0, total)):
                    conn.execute(text(
                        "INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency) "
                        "VALUES (:t, :b, :e, :a, :d, :c, 'CHF')"), {"t": t, "b": book, "e": entry, "a": account, "d": debit, "c": credit})
                conn.execute(text("UPDATE invoice SET status = 'issued', number = :n, ledger_entry_id = :e WHERE id = :i"),
                             {"n": f"{year}-0001", "e": entry, "i": invoice})
                conn.execute(text(
                    "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
                    "VALUES (:a, 50, 'Zahlung', :d, :c)"), {"a": cash, "d": date(year, 1, 20), "c": receivables})
                conn.execute(text(
                    "INSERT INTO invoice_payment (tenant_id, invoice_id, amount_rappen, paid_on, source) VALUES (:t, :i, 5000, :d, 'manual')"),
                    {"t": t, "i": invoice, "d": date(year, 1, 20)})
                conn.execute(text("UPDATE invoice SET status = 'partially_paid', paid_rappen = 5000 WHERE id = :i"), {"i": invoice})
            invoices.append(invoice)
    ids = {"t": t, "book": book, "cash": cash, "invoices": invoices, "liability": liability, "income": income}
    ids["fingerprint"] = _fingerprint(engine, ids)
    return ids


_SEED = SeedColumns()  # nur die Spalten vom Seed (vor 2050): neue MWST-Spalten und spätere Migrationen zählen nicht


def _hash(conn, table: str, sql: str, params: dict) -> str | None:
    return _SEED.row_hash(conn, table, sql, params, ("updated_at",) if table == "finance_book" else ())


def _fingerprint(engine, ids: dict) -> dict:
    p = {"t": ids["t"], "cash": ids["cash"]}
    with engine.connect() as conn:
        rows = {
            "books": _hash(conn, "finance_book", "SELECT * FROM finance_book WHERE tenant_id = :t", p),
            "invoices": _hash(conn, "invoice", "SELECT * FROM invoice WHERE tenant_id = :t", p),
            "invoice_lines": _hash(conn, "invoice_line", "SELECT * FROM invoice_line WHERE tenant_id = :t", p),
            "payments": _hash(conn, "invoice_payment", "SELECT * FROM invoice_payment WHERE tenant_id = :t", p),
            "transactions": _hash(conn, "finance_transaction", "SELECT * FROM finance_transaction WHERE account_id = :cash", p),
            "entries": _hash(conn, "ledger_entry", "SELECT * FROM ledger_entry WHERE tenant_id = :t", p),
            "lines": _hash(conn, "ledger_line", "SELECT * FROM ledger_line WHERE tenant_id = :t", p),
        }
        per_account = conn.execute(text(
            "SELECT ledger_account_id, sum(debit_rappen), sum(credit_rappen) FROM ledger_line WHERE tenant_id = :t "
            "GROUP BY ledger_account_id ORDER BY ledger_account_id"), p).all()
        totals = conn.execute(text("SELECT sum(total_rappen), sum(paid_rappen) FROM invoice WHERE tenant_id = :t"), p).one()
    return {**rows, "per_account": [tuple(int(v) for v in row) for row in per_account], "totals": tuple(int(v) for v in totals)}


def _rejects(engine, sql: str, params: dict, marker: str) -> None:
    with pytest.raises(Exception, match=marker):
        with engine.begin() as bad:
            bad.execute(text(sql), params)
            bad.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def _assert_upgraded(engine, ids: dict) -> None:
    assert _fingerprint(engine, ids) == ids["fingerprint"]
    assert ids["fingerprint"]["totals"] == (1500 + 19975, 5000)
    assert all(ids["fingerprint"][k] for k in ("books", "invoices", "invoice_lines", "payments", "entries", "lines"))
    p = {"t": ids["t"]}
    with engine.connect() as conn:
        assert conn.execute(text(
            "SELECT count(*) FROM invoice WHERE tenant_id = :t AND (vat_number IS NOT NULL OR net_rappen IS NOT NULL OR vat_rappen IS NOT NULL "
            "OR vat_breakdown IS NOT NULL OR vat_account_id IS NOT NULL OR vat_rounding_rappen IS NOT NULL)"), p).scalar_one() == 0
        assert conn.execute(text(
            "SELECT count(*) FROM invoice_line WHERE tenant_id = :t AND (vat_code IS NOT NULL OR vat_rate_bp IS NOT NULL)"), p).scalar_one() == 0
        assert conn.execute(text(
            "SELECT bool_and(NOT vat_enabled AND vat_number IS NULL AND vat_account_id IS NULL AND vat_rounding_rappen = 1) "
            "FROM finance_book WHERE tenant_id = :t"), p).scalar_one() is True
        assert conn.execute(text("SELECT relrowsecurity FROM pg_class WHERE relname = 'finance_vat_rate'")).scalar_one() is True
        for function in ("hocx_finance_book_vat_check", "hocx_finance_vat_rate_check", "hocx_invoice_vat_check"):
            assert conn.execute(text("SELECT has_function_privilege('public', p.oid, 'EXECUTE') FROM pg_proc p WHERE p.proname = :f"),
                                {"f": function}).scalar_one() is False
    issued = ids["invoices"][1]
    # MWST-Spalten einer ausgestellten Altrechnung sind eingefroren
    breakdown = json.dumps([{"rate_bp": None, "net_rappen": 19975, "vat_rappen": 0}])
    _rejects(engine, "UPDATE invoice SET vat_number = 'CHE-123.456.788 MWST', vat_account_id = :a, vat_rounding_rappen = 1, "
             "net_rappen = 19975, vat_rappen = 0, vat_breakdown = CAST(:b AS jsonb) WHERE id = :i",
             {"a": ids["liability"], "b": breakdown, "i": issued}, "invoice_immutable")
    # Neue Regeln: Steuerkonto muss Passivkonto des Buchs sein; MWST-pflichtig nur mit Nummer und Konto
    _rejects(engine, "UPDATE finance_book SET vat_account_id = :a WHERE id = :b", {"a": ids["income"], "b": ids["book"]},
             "finance_book_vat_account_invalid")
    _rejects(engine, "UPDATE finance_book SET vat_enabled = true WHERE id = :b", {"b": ids["book"]}, "ck_finance_book_vat")
    _rejects(engine, "UPDATE finance_book SET vat_number = 'CHE123' WHERE id = :b", {"b": ids["book"]}, "ck_finance_book_vat_number")
    # Entwurf: falsche Steuer -> HX003; richtige Aufstellung geht und lässt sich wieder leeren
    draft = ids["invoices"][0]
    wrong = json.dumps([{"rate_bp": 810, "net_rappen": 1500, "vat_rappen": 120}])
    _rejects(engine, "UPDATE invoice SET vat_number = 'CHE-123.456.788 MWST', vat_account_id = :a, vat_rounding_rappen = 1, "
             "net_rappen = 1500, vat_rappen = 120, total_rappen = 1620, vat_breakdown = CAST(:b AS jsonb) WHERE id = :i",
             {"a": ids["liability"], "b": wrong, "i": draft}, "invoice_vat_breakdown_invalid")
    right = json.dumps([{"rate_bp": 810, "net_rappen": 1500, "vat_rappen": 122}])  # 15.00 × 8.1 % = 1.215 -> 1.22
    with engine.begin() as conn:
        conn.execute(text(
            "UPDATE invoice SET vat_number = 'CHE-123.456.788 MWST', vat_account_id = :a, vat_rounding_rappen = 1, net_rappen = 1500, "
            "vat_rappen = 122, total_rappen = 1622, vat_breakdown = CAST(:b AS jsonb) WHERE id = :i"),
            {"a": ids["liability"], "b": right, "i": draft})
        conn.execute(text(
            "UPDATE invoice SET vat_number = NULL, vat_account_id = NULL, vat_rounding_rappen = NULL, net_rappen = NULL, vat_rappen = NULL, "
            "total_rappen = 1500, vat_breakdown = NULL WHERE id = :i"), {"i": draft})
    assert _fingerprint(engine, ids) == ids["fingerprint"]


def test_deploy_upgrade_from_last_release_with_invoice_data_downgrade_and_upgrade_again():
    with deploy_db("mw") as (url, engine):
        head = version(engine)
        release = deploy_upgrade(url, engine, BASE_REVISION, _seed_release)
        assert version(engine) == head and release["release_tenant"]

        ids = deploy_upgrade(url, engine, BEFORE, _seed_finance)
        _assert_upgraded(engine, ids)

        ok(alembic(url, "downgrade", BEFORE))
        assert version(engine) == BEFORE
        # Rückbau: ``to_jsonb(x) - 'spalte'`` ignoriert fehlende Spalten, der Fingerabdruck ist derselbe
        assert _fingerprint(engine, ids) == ids["fingerprint"]
        ok(alembic(url, "upgrade", "head"))
        assert version(engine) == head
        _assert_upgraded(engine, ids)

