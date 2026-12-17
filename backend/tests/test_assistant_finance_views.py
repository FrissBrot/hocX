"""Richtigkeit der Finanz-Lese-Sichten des KI-Assistenten (Paket FK, Migration 1780).

Finanzregel «null Fehler» (1.18): die Zahlen der Sichten werden unabhängig nachgerechnet - einmal
gegen den Produkt-Bericht (``accounting_reports.income_statement``) und einmal gegen eine
Roh-Referenz direkt auf ``ledger_line``/``invoice`` (kein Werkzeug-/Berichtscode). Die Sichten sind
mandantengebunden (``hocx_rls_tenant()``); darum bindet jeder Test den Mandanten.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from app.core.tenant_scope import bind_tenant_scope
from app.services import accounting_reports
from tests.test_accounting_reports import _raw_signed, _setup_jungwacht

pytestmark = pytest.mark.serial


def _year_rows(db, tenant_id: int) -> list[dict]:
    bind_tenant_scope(db, tenant_id)
    try:
        return [dict(r) for r in db.execute(text(
            "SELECT book_name, fiscal_year_label, ertrag_rappen, aufwand_rappen FROM public.v_assistant_finance_year"
        )).mappings().all()]
    finally:
        bind_tenant_scope(db, None)


def _open_rows(db, tenant_id: int, metric: str) -> list[dict]:
    bind_tenant_scope(db, tenant_id)
    try:
        return [dict(r) for r in db.execute(text(
            "SELECT metric, label, item_count, sum_rappen FROM public.v_assistant_finance_open WHERE metric = :m"
        ), {"m": metric}).mappings().all()]
    finally:
        bind_tenant_scope(db, None)


def test_year_view_matches_income_statement_and_raw_reference(db):
    tenant, _admin, book, year, _accounts, _loan = _setup_jungwacht(db)
    report = accounting_reports.income_statement(db, book, year=year)
    ref = _raw_signed(db, book.id, start=year.start_date, end=year.end_date)

    rows = [r for r in _year_rows(db, tenant.id) if r["fiscal_year_label"] == year.label]
    assert len(rows) == 1, rows
    row = rows[0]
    # Ertrag/Aufwand gegen die Roh-Referenz (income = Haben-Soll, expense = Soll-Haben)
    assert row["ertrag_rappen"] == ref["income"]
    assert row["aufwand_rappen"] == ref["expense"]
    # Ergebnis gegen den Produkt-Bericht
    assert row["ertrag_rappen"] - row["aufwand_rappen"] == report.result_rappen


def test_open_view_invoices_and_account_balance(db):
    from tests import bank_setup

    tenant, bank, book, admin = bank_setup.setup_book(db, "FK Offen")
    # Zwei offene Rechnungen, davon eine überfällig
    future = bank_setup.make_open_invoice(db, book, admin, amount_rappen=12000, name="Noch offen", overdue_days=0)
    overdue = bank_setup.make_open_invoice(db, book, admin, amount_rappen=4995, name="Überfällig", overdue_days=40)
    db.flush()

    open_rows = _open_rows(db, tenant.id, "invoices_open")
    assert len(open_rows) == 1
    assert open_rows[0]["item_count"] == 2
    assert open_rows[0]["sum_rappen"] == future.total_rappen - future.paid_rappen + overdue.total_rappen - overdue.paid_rappen

    overdue_rows = _open_rows(db, tenant.id, "invoices_overdue")
    assert len(overdue_rows) == 1
    assert overdue_rows[0]["item_count"] == 1
    assert overdue_rows[0]["sum_rappen"] == overdue.total_rappen - overdue.paid_rappen

    # Saldo je Geldkonto: Referenz direkt aus den Rohzeilen des Hauptbuchkontos des Geldkontos
    balances = {r["label"]: r["sum_rappen"] for r in _open_rows(db, tenant.id, "account_balance")}
    assert "Bank" in balances, balances
    ref = db.execute(text(
        "SELECT COALESCE(SUM(CASE WHEN la.kind IN ('asset','expense') THEN ll.debit_rappen - ll.credit_rappen "
        "ELSE ll.credit_rappen - ll.debit_rappen END), 0) "
        "FROM public.ledger_account la LEFT JOIN public.ledger_line ll ON ll.ledger_account_id = la.id "
        "JOIN public.finance_account fa ON fa.id = la.finance_account_id "
        "WHERE la.book_id = :b AND fa.name = 'Bank'"
    ), {"b": book.id}).scalar()
    assert balances["Bank"] == ref


def test_views_are_tenant_scoped(db):
    """Zwei Mandanten mit je einem Buch: jede Sicht zeigt nur das eigene Buch (kein Vermischen)."""
    from tests import bank_setup

    tenant_a, _bank_a, _book_a, admin_a = bank_setup.setup_book(db, "FK Mandant A")
    bank_setup.make_open_invoice(db, _book_a, admin_a, amount_rappen=5000, name="A offen", overdue_days=0)
    tenant_b, _bank_b, _book_b, _admin_b = bank_setup.setup_book(db, "FK Mandant B")
    db.flush()

    a_open = _open_rows(db, tenant_a.id, "invoices_open")
    assert len(a_open) == 1 and a_open[0]["item_count"] == 1
    # Mandant B hat keine offene Rechnung und sieht A nie
    assert _open_rows(db, tenant_b.id, "invoices_open") == []
    a_books = {r["label"] for r in _open_rows(db, tenant_a.id, "account_balance")}
    b_books = {r["label"] for r in _open_rows(db, tenant_b.id, "account_balance")}
    # Kontonamen beider Mandanten heissen «Bank», aber je Mandant genau eine Zeile (nicht vermischt)
    assert len(_open_rows(db, tenant_a.id, "account_balance")) == 1
    assert len(_open_rows(db, tenant_b.id, "account_balance")) == 1
    assert a_books == {"Bank"} and b_books == {"Bank"}
