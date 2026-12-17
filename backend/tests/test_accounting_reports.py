"""Berichte F3 (hocX 1.18): Bilanz, Erfolgsrechnung, Gruppe, Konsolidierung, Liquidität.

Qualitätsregel Finanzen (Nutzer 15.12.2026, «absolut keine Fehler»):
- Golden-File: ein von Hand nachgerechnetes Jungwacht-Vereinsjahr (Kontenrahmen «jugendverein»,
  identisch zu ``test_accounting_golden.py``) mit fest erwarteten Rappen-Werten für Bilanz/ER/Gruppe.
- Mehr-Buch-Golden: zwei ``double``-Bücher + ein ``cashbook``-Buch, konsolidierte Sicht und Liquidität
  mit erwarteten Werten; das Kassenbuch steht als E/A-Summe daneben.
- Unabhängige Nachrechnung: zweite Referenzimplementierung direkt auf den Rohbuchungen
  (``ledger_line``), im Test gegen den Produktcode verglichen (Bilanz, ER).
- Property-/Hypothesis-Test: zufällige ausgeglichene Buchungsfolgen; Aktiven = Passiven muss immer
  gelten, ER-Ergebnis = Veränderung Eigenkapital (= Aktiven − echte Passiven − Umbuchungen).

Die Referenz rechnet aus der fachlichen Regel (Vorzeichen je Kontoart), nicht aus dem Produktcode.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import select, text

from app.api.routes import finance as finance_routes
from app.api.routes import finance_accounting as routes
from app.models.entities import FinanceBook, FiscalYear, LedgerAccount, LedgerEntry, LedgerLine
from app.schemas.accounting import AccountCreate, AccountingSettingsWrite
from app.schemas.finance import FinanceTransactionReverse
from app.services import accounting_reports, finance_book_service, fiscal_year_service, ledger_service
from app.services.event_service import swiss_today
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    GRANDFATHERED_FEATURES,
    make_current_user,
    make_finance_account,
    make_tenant,
)

TODAY = swiss_today()


# ── Aufbau des Golden-Jahres ─────────────────────────────────────────────────────


def _enable_double(db, tenant_id, user, book, chart="jugendverein"):
    book.method, book.chart = "double", chart
    ledger_service.ensure_chart(db, book.id)
    ledger_service.apply_template(db, book.id, chart)
    db.flush()


def _ensure_year(db, book):
    fiscal_year_service.ensure_years(db, book.tenant_id, book.id, upto=TODAY, since=TODAY)
    return db.scalar(
        select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date <= TODAY, FiscalYear.end_date >= TODAY)
    )


def _book_tx(db, account, amount: str, category_id: int | None):
    return db.execute(
        text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
            "VALUES (:a, :amount, 'F3', :on, :c) RETURNING public_id"
        ),
        {"a": account.id, "amount": Decimal(amount), "on": TODAY, "c": category_id},
    ).scalar_one()


def _flush_triggers(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _setup_jungwacht(db):
    """Genau das Szenario aus ``test_accounting_golden.py`` (11 Buchungen + Storno)."""
    tenant = make_tenant(db, "F3 Jungwacht", features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    cash, bank = make_finance_account(db, tenant.id, "Kasse"), make_finance_account(db, tenant.id, "Bank")
    routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    accounts = {
        row.template_key: row
        for row in db.scalars(
            select(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key.is_not(None))
        )
    }
    loan_group = routes.create_account(
        AccountCreate(kind="liability", name="Darlehen", number="240", is_group=True, parent_id=accounts["group_liabilities"].public_id),
        db=db, user=admin,
    )
    loan = routes.create_account(
        AccountCreate(kind="liability", name="Darlehen Gemeinde", number="241", parent_id=loan_group.id), db=db, user=admin
    )
    loan_id = db.scalar(select(LedgerAccount.id).where(LedgerAccount.public_id == loan.id))
    book = finance_book_service.ensure_default(db, tenant.id)
    year = _ensure_year(db, book)

    def book_tx(account, amount, category):
        category_id = accounts[category].id if isinstance(category, str) else category
        return _book_tx(db, account, amount, category_id)

    book_tx(cash, "500.00", "opening")
    book_tx(bank, "2000.00", "opening")
    book_tx(bank, "1500.00", "member_fees")
    book_tx(bank, "-800.00", "pfila_food")
    book_tx(cash, "-120.50", "material")
    book_tx(bank, "300.00", "donations")
    book_tx(bank, "450.00", "receivables")
    book_tx(cash, "1000.00", loan_id)
    unknown = book_tx(cash, "-35.80", None)
    finance_routes.reverse_transaction(unknown, FinanceTransactionReverse(reason="Falsch erfasst"), db=db, user=admin)
    book_tx(bank, "-12.40", "bank_fees")
    _flush_triggers(db)
    return tenant, admin, book, year, accounts, loan_group


# ── Unabhängige Referenz direkt auf ledger_line ──────────────────────────────────


def _raw_signed(db, book_id, *, start: date | None, end: date | None, currency="CHF"):
    """Signierter Saldo je Kontoart (Summe über alle Konten) aus den Rohzeilen - kein Produktcode."""
    conditions = [LedgerLine.book_id == book_id, LedgerLine.currency == currency]
    if start is not None:
        conditions.append(LedgerEntry.entry_date >= start)
    if end is not None:
        conditions.append(LedgerEntry.entry_date <= end)
    rows = db.execute(
        select(LedgerAccount.kind, LedgerLine.debit_rappen, LedgerLine.credit_rappen)
        .join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(*conditions, LedgerAccount.is_group.is_(False))
    ).all()
    totals = {k: 0 for k in ("asset", "liability", "equity", "income", "expense", "clearing")}
    for kind, debit, credit in rows:
        signed = (debit - credit) if kind in ("asset", "expense") else (credit - debit)
        totals[kind] += int(signed)
    return totals


def _reference_balance_sheet(db, book, year, as_of):
    cum = _raw_signed(db, book.id, start=None, end=as_of)
    result_to = cum["income"] - cum["expense"]
    in_year = _raw_signed(db, book.id, start=year.start_date, end=as_of)
    result_current = in_year["income"] - in_year["expense"]
    carryforward = result_to - result_current
    assets = cum["asset"]
    liabilities = cum["liability"] + cum["equity"] + carryforward + result_current + cum["clearing"]
    return assets, liabilities, result_current, carryforward, cum["clearing"]


# ── Golden: Bilanz / ER / Gruppe ─────────────────────────────────────────────────


def test_balance_sheet_golden(db):
    _tenant, _admin, book, _year, _accounts, loan_group = _setup_jungwacht(db)
    sheet = accounting_reports.balance_sheet(db, book, as_of=TODAY)
    assert sheet.assets_total_rappen == 436_710
    assert sheet.liabilities_total_rappen == 436_710
    assert sheet.difference_rappen == 0 and sheet.balanced
    assert sheet.result_current_rappen == 86_710
    assert sheet.carryforward_rappen == 0
    assert sheet.clearing_rappen == 250_000

    assets = {r.name: r.amount_rappen for r in sheet.assets.rows if not r.is_group}
    assert assets["Kasse"] == 137_950 and assets["Bank"] == 343_760
    receivables = {r.number: r.amount_rappen for r in sheet.assets.rows}
    assert receivables["114"] == -45_000
    liabilities = {r.number or r.name: r.amount_rappen for r in sheet.liabilities.rows}
    assert liabilities["240"] == 100_000  # Darlehen-Gruppe
    assert liabilities["result"] == 86_710  # virtuelle Zeile Jahresergebnis
    assert liabilities["clearing_open"] == 250_000  # Eröffnungskonto (kind clearing)


def test_income_statement_golden(db):
    _tenant, _admin, book, year, _accounts, _loan = _setup_jungwacht(db)
    report = accounting_reports.income_statement(db, book, year=year)
    assert report.income.total_rappen == 180_000
    assert report.expense.total_rappen == 93_290
    assert report.result_rappen == 86_710
    assert report.prior_result_rappen is None  # kein Vorjahr

    income = {r.number: r.amount_rappen for r in report.income.rows}
    assert income["410"] == 150_000 and income["430"] == 30_000 and income["400"] == 180_000
    expense = {r.number: r.amount_rappen for r in report.expense.rows}
    assert expense["332"] == 80_000 and expense["330"] == 80_000  # Pfingstlager-Gruppe = ihr einziges Konto
    assert expense["310"] == 12_050 and expense["340"] == 1_240 and expense["300"] == 93_290
    assert "390" not in expense  # Übrige Ausgaben netto 0 (Storno) -> ausgeblendet


def test_group_report_golden(db):
    _tenant, _admin, book, year, accounts, _loan = _setup_jungwacht(db)
    group = accounts["exp_pentecost_camp"]  # 330 Pfingstlager
    report = accounting_reports.group_report(db, book, group=group, year=year, event_internal_id=None, event_public_id=None)
    assert report.group.number == "330" and report.total_rappen == 80_000
    rows = {r.number: r.amount_rappen for r in report.rows}
    assert rows["332"] == 80_000 and len([r for r in report.rows if r.amount_rappen]) == 1


def test_balance_sheet_matches_reference(db):
    _tenant, _admin, book, year, _accounts, _loan = _setup_jungwacht(db)
    sheet = accounting_reports.balance_sheet(db, book, as_of=TODAY)
    assets, liabilities, result_current, carryforward, clearing = _reference_balance_sheet(db, book, year, TODAY)
    assert (sheet.assets_total_rappen, sheet.liabilities_total_rappen) == (assets, liabilities)
    assert sheet.result_current_rappen == result_current
    assert sheet.carryforward_rappen == carryforward
    assert sheet.clearing_rappen == clearing


def test_income_statement_matches_reference(db):
    _tenant, _admin, book, year, _accounts, _loan = _setup_jungwacht(db)
    report = accounting_reports.income_statement(db, book, year=year)
    ref = _raw_signed(db, book.id, start=year.start_date, end=year.end_date)
    assert report.income.total_rappen == ref["income"]
    assert report.expense.total_rappen == ref["expense"]
    assert report.result_rappen == ref["income"] - ref["expense"]


# ── Mehr-Buch-Golden: Konsolidierung + Liquidität ────────────────────────────────


def test_multi_book_consolidation_and_liquidity(db):
    tenant, admin, default_book, _year, _accounts, _loan = _setup_jungwacht(db)
    # zweites double-Buch «Lagerkasse»: +1000.00 CHF (= 100_000 Rappen) ohne Kategorie -> Aktiven 100_000
    lager = finance_book_service.create_book(db, tenant.id, name="Lagerkasse", method="double", chart="jugendverein", currency=None, actor_user_id=admin.user_id)
    _enable_double(db, tenant.id, admin, lager)
    lager_cash = make_finance_account(db, tenant.id, "Lager-Kasse", book_id=lager.id)
    _ensure_year(db, lager)
    _book_tx(db, lager_cash, "1000.00", None)
    # cashbook-Buch «Barkasse»: +300.00 / -50.00 ohne Kategorie -> E/A, Geldsaldo 25_000 Rappen
    bar = finance_book_service.create_book(db, tenant.id, name="Barkasse", method="cashbook", chart=None, currency=None, actor_user_id=admin.user_id)
    bar_cash = make_finance_account(db, tenant.id, "Bar-Kasse", book_id=bar.id)
    _ensure_year(db, bar)
    _book_tx(db, bar_cash, "300.00", None)
    _book_tx(db, bar_cash, "-50.00", None)
    _flush_triggers(db)

    cons = accounting_reports.consolidated_balance_sheet(db, tenant.id, currency="CHF", as_of=TODAY)
    assert cons.assets_total_rappen == 436_710 + 100_000
    assert cons.liabilities_total_rappen == 436_710 + 100_000
    assert cons.difference_rappen == 0 and cons.balanced
    assert {b.book_name for b in cons.books} == {"Hauptbuch", "Lagerkasse"}
    assert len(cons.cashbooks) == 1
    assert cons.cashbooks[0].book_name == "Barkasse"
    assert (cons.cashbooks[0].income_rappen, cons.cashbooks[0].expense_rappen, cons.cashbooks[0].net_rappen) == (30_000, 5_000, 25_000)

    liq = accounting_reports.liquidity_total(db, tenant.id, currency="CHF", as_of=TODAY)
    by_name = {b.book_name: b.balance_rappen for b in liq.books}
    assert by_name["Hauptbuch"] == 137_950 + 343_760
    assert by_name["Lagerkasse"] == 100_000
    assert by_name["Barkasse"] == 25_000
    assert liq.total_rappen == 481_710 + 100_000 + 25_000


def test_consolidated_income_statement_period(db):
    tenant, admin, default_book, year, _accounts, _loan = _setup_jungwacht(db)
    report = accounting_reports.consolidated_income_statement(
        db, tenant.id, currency="CHF", start=year.start_date, end=year.end_date
    )
    # nur das double-Standardbuch: Ertrag 180_000, Aufwand 93_290
    assert report.income_total_rappen == 180_000
    assert report.expense_total_rappen == 93_290
    assert report.result_total_rappen == 86_710


# ── Hypothesis: Invarianten bei zufälligen Buchungsfolgen ────────────────────────

_amounts = st.integers(min_value=1, max_value=10**11)
_sequences = st.lists(st.tuples(st.integers(0, 4), st.integers(0, 4), _amounts), min_size=0, max_size=25)


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(ops=_sequences)
def test_random_balanced_entries_keep_balance_identity(db, ops):
    tenant = make_tenant(db, "F3 Property", features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    make_finance_account(db, tenant.id, "Kasse")
    routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    book = finance_book_service.ensure_default(db, tenant.id)
    year = _ensure_year(db, book)
    # Nicht-Geld-Blätter verschiedener Arten (keine Geldkonten: so braucht es keine finance_transaction)
    leaves = {
        key: db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == key))
        for key in ("receivables", "payables", "equity", "member_fees", "material")
    }
    accs = [leaves[k] for k in ("receivables", "payables", "equity", "member_fees", "material")]
    for debit_idx, credit_idx, amount in ops:
        if debit_idx == credit_idx:
            continue
        entry_id = db.execute(
            text(
                "INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) "
                "VALUES (:t, :b, :on, 'prop', 'journal') RETURNING id"
            ),
            {"t": tenant.id, "b": book.id, "on": TODAY},
        ).scalar()
        for account_id, debit, credit in ((accs[debit_idx], amount, 0), (accs[credit_idx], 0, amount)):
            db.execute(
                text(
                    "INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency) "
                    "VALUES (:t, :b, :e, :a, :d, :c, 'CHF')"
                ),
                {"t": tenant.id, "b": book.id, "e": entry_id, "a": account_id, "d": debit, "c": credit},
            )
    _flush_triggers(db)

    sheet = accounting_reports.balance_sheet(db, book, as_of=TODAY)
    assert sheet.difference_rappen == 0 and sheet.balanced
    assets, liabilities, result_current, carryforward, clearing = _reference_balance_sheet(db, book, year, TODAY)
    assert sheet.assets_total_rappen == assets
    assert sheet.liabilities_total_rappen == liabilities
    report = accounting_reports.income_statement(db, book, year=year)
    assert report.result_rappen == result_current  # ER-Ergebnis = Veränderung Eigenkapital im Jahr


def test_balance_sheet_closed_year_uses_snapshot_names(db):
    tenant, admin, book, year, _accounts, _loan = _setup_jungwacht(db)
    fiscal_year_service.close_year(db, tenant.id, book.id, year.public_id, actor_user_id=admin.user_id, today=TODAY)
    loan = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.number == "241"))
    loan.name = "Geändert nach Abschluss"
    db.flush()
    sheet = accounting_reports.balance_sheet(db, book, as_of=TODAY)
    assert sheet.is_closed
    names = {r.number: r.name for r in sheet.liabilities.rows}
    assert names["241"] == "Darlehen Gemeinde"  # Name aus dem eingefrorenen account_snapshot, nicht der neue
