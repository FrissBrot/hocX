"""Kontenrahmen-Import und Banana-Export (F3, 1.18).

Import: Vorschau erkennt Spalten und Kontoart, ungültige Zeilen werden gezählt; Übernehmen legt die
Konten an und bucht die Anfangssaldi als ausgeglichenen Eröffnungssatz. Banana-Export: die Buchungen
eines Jahres als CSV «Doppelte Buchhaltung», danach als AES-ZIP verschlüsselt (§4.4).
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import func, select, text

from app.api.routes import finance_accounting as routes
from app.models.entities import FiscalYear, LedgerAccount, LedgerLine
from app.schemas.accounting import AccountingSettingsWrite
from app.services import accounting_export, accounting_import, accounting_reports, finance_book_service, fiscal_year_service
from app.services.accounting_import import parse_amount_rappen
from app.services.data_export import archive
from app.services.event_service import swiss_today
from app.services.tabular_import import TabularData
from tests.factories import DEFAULT_TEST_FEATURES, GRANDFATHERED_FEATURES, make_current_user, make_finance_account, make_tenant

TODAY = swiss_today()


def _double_book(db):
    tenant = make_tenant(db, "F3 Import", features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    cash = make_finance_account(db, tenant.id, "Kasse")
    routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    book = finance_book_service.ensure_default(db, tenant.id)
    fiscal_year_service.ensure_years(db, tenant.id, book.id, upto=TODAY, since=TODAY)
    year = db.scalar(select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date <= TODAY, FiscalYear.end_date >= TODAY))
    return tenant, admin, cash, book, year


def test_parse_amount_rappen():
    assert parse_amount_rappen("1'234.50") == 123_450
    assert parse_amount_rappen("1.234,50") == 123_450  # Tausenderpunkt, Dezimalkomma
    assert parse_amount_rappen("-42") == -4_200
    assert parse_amount_rappen("(42.00)") == -4_200
    assert parse_amount_rappen("") is None
    assert parse_amount_rappen("1000000") == 100_000_000


def test_chart_import_preview_detects_columns_and_kinds():
    table = TabularData(
        format="csv",
        headers=["Konto-Nr", "Bezeichnung", "Art", "Gruppe", "Saldo"],
        rows=[
            ["115", "Vorräte", "Aktiven", "", "200.00"],
            ["250", "Rückstellung", "Passiven", "", "50.00"],
            ["", "Ohne Art", "???", "", "10.00"],
        ],
    )
    preview = accounting_import.preview(table, None)
    assert preview.suggested["number"] == "Konto-Nr"
    assert preview.suggested["name"] == "Bezeichnung"
    assert preview.suggested["kind"] == "Art"
    assert preview.suggested["opening"] == "Saldo"
    assert preview.valid_count == 2 and preview.error_count == 1
    kinds = {row.name: row.kind for row in preview.rows}
    assert kinds["Vorräte"] == "asset" and kinds["Rückstellung"] == "liability"
    # Bilanzsumme der Vorschau: Aktiven 200 - Passiven 50 = 150.00 -> 15000 Rappen
    assert preview.opening_balance_rappen == 15_000


def test_chart_import_apply_creates_accounts_and_opening_entry(db):
    tenant, admin, _cash, book, _year = _double_book(db)
    table = TabularData(
        format="csv",
        headers=["Nummer", "Name", "Art", "Saldo"],
        rows=[["115", "Vorräte", "Aktiven", "200.00"], ["250", "Rückstellung", "Passiven", "50.00"]],
    )
    result = accounting_import.apply(
        db, tenant.id, book, table, {"number": "Nummer", "name": "Name", "kind": "Art", "opening": "Saldo"},
        book_opening=True, opening_date=TODAY, actor_user_id=admin.user_id,
    )
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    assert result.accounts_created == 2 and result.opening_entry
    numbers = set(db.scalars(select(LedgerAccount.number).where(LedgerAccount.book_id == book.id, LedgerAccount.number.in_(("115", "250")))))
    assert numbers == {"115", "250"}
    # Eröffnungssatz ausgeglichen (Soll = Haben)
    debit, credit = db.execute(
        select(func.sum(LedgerLine.debit_rappen), func.sum(LedgerLine.credit_rappen)).where(LedgerLine.book_id == book.id)
    ).one()
    assert int(debit) == int(credit)
    sheet = accounting_reports.balance_sheet(db, book, as_of=TODAY)
    assets = {r.number: r.amount_rappen for r in sheet.assets.rows}
    assert assets["115"] == 20_000


def test_banana_export_csv_and_encrypt(db):
    tenant, admin, cash, book, year = _double_book(db)
    db.execute(
        text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date) VALUES (:a, :amt, 'Spende', :on)"),
        {"a": cash.id, "amt": Decimal("300.00"), "on": TODAY},
    )
    db.execute(
        text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date) VALUES (:a, :amt, 'Material', :on)"),
        {"a": cash.id, "amt": Decimal("-50.00"), "on": TODAY},
    )
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    csv_text = accounting_export.banana_csv(db, book, year)
    lines = [line for line in csv_text.splitlines() if line.strip()]
    assert lines[0] == "Datum;Beleg;Beschreibung;KontoSoll;KontoHaben;Betrag"
    assert len(lines) == 3  # Kopf + zwei einfache Buchungen (je eine Zeile)
    assert any("Spende" in line and "300.00" in line for line in lines)
    assert any("Material" in line and "50.00" in line for line in lines)

    zip_bytes = archive.encrypt_single("banana.csv", csv_text.encode("utf-8"), "test-password-123")
    assert zip_bytes[:2] == b"PK"


def test_chart_import_negative_opening_balances(db):
    tenant, admin, _cash, book, _year = _double_book(db)
    table = TabularData(
        format="csv",
        headers=["Nummer", "Name", "Art", "Saldo"],
        rows=[["116", "Verlustvortrag Aktiv", "Aktiven", "-100.00"]],
    )
    result = accounting_import.apply(
        db, tenant.id, book, table, {"number": "Nummer", "name": "Name", "kind": "Art", "opening": "Saldo"},
        book_opening=True, opening_date=TODAY, actor_user_id=admin.user_id,
    )
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    assert result.opening_entry and result.opening_balance_rappen == -10_000
    debit, credit = db.execute(
        select(func.sum(LedgerLine.debit_rappen), func.sum(LedgerLine.credit_rappen)).where(LedgerLine.book_id == book.id)
    ).one()
    assert int(debit) == int(credit)  # weiterhin ausgeglichen
    sheet = accounting_reports.balance_sheet(db, book, as_of=TODAY)
    assert {r.number: r.amount_rappen for r in sheet.assets.rows}["116"] == -10_000


def test_banana_compound_entry_rows(db):
    tenant, admin, _cash, book, year = _double_book(db)
    ids = {
        key: db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == key))
        for key in ("receivables", "member_fees", "donations")
    }
    entry_id = db.execute(
        text("INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) VALUES (:t, :b, :on, 'Sammelbuchung', 'journal') RETURNING id"),
        {"t": tenant.id, "b": book.id, "on": TODAY},
    ).scalar()
    for account_id, debit, credit in ((ids["receivables"], 30_000, 0), (ids["member_fees"], 0, 10_000), (ids["donations"], 0, 20_000)):
        db.execute(
            text("INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency) VALUES (:t, :b, :e, :a, :d, :c, 'CHF')"),
            {"t": tenant.id, "b": book.id, "e": entry_id, "a": account_id, "d": debit, "c": credit},
        )
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    lines = [line for line in accounting_export.banana_csv(db, book, year).splitlines() if line.strip()]
    assert len(lines) == 4  # Kopf + drei Zeilen der Sammelbuchung
    assert any(line.startswith(f"{TODAY.strftime('%d.%m.%Y')};") and ";114;;300.00" in line for line in lines[1:])  # Soll-Zeile Debitoren
    assert sum(1 for line in lines[1:] if line.endswith(";410;100.00") or line.endswith(";430;200.00")) == 2  # zwei Haben-Zeilen
