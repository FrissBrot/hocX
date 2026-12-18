"""Jahresbudget (app/services/budget_service.py) - Qualitätsregel Finanzen 1.18.

- Golden: feste Rappen-Werte für Budget/Ist je Konto und Gruppe, von Hand nachgerechnet.
- Unabhängige Nachrechnung: zweite Referenz direkt auf ``ledger_line`` (kein Produktcode), je
  budgetiertem Konto gegen ``comparison`` verglichen.
- Gruppen-Rollup, «subsumierte» Summen (grobe Gruppe + feines Konto ohne Doppelzählung).
- Überschreitung warnt (Aufwand), blockiert nie; Ertrag warnt nie.
- Mandanten-/Buch-Isolation und die DB-Invarianten (HX010 fremdes Buch, HX011 nur Ertrag/Aufwand).
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance_accounting as acc_routes
from app.models.entities import Budget, BudgetLine, LedgerAccount, LedgerEntry, LedgerLine
from app.schemas.accounting import AccountingSettingsWrite
from app.services import budget_service, finance_book_service, fiscal_year_service
from app.services.budget_service import BudgetError
from app.services.event_service import swiss_today
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    GRANDFATHERED_FEATURES,
    make_current_user,
    make_finance_account,
    make_tenant,
)

TODAY = swiss_today()


def _ensure_year(db, book):
    fiscal_year_service.ensure_years(db, book.tenant_id, book.id, upto=TODAY, since=TODAY)
    return db.scalar(
        select(fiscal_year_service.FiscalYear).where(
            fiscal_year_service.FiscalYear.book_id == book.id,
            fiscal_year_service.FiscalYear.start_date <= TODAY,
            fiscal_year_service.FiscalYear.end_date >= TODAY,
        )
    )


def _book_tx(db, account, amount: str, category_id: int | None):
    db.execute(
        text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
            "VALUES (:a, :amount, 'budget', :on, :c)"
        ),
        {"a": account.id, "amount": Decimal(amount), "on": TODAY, "c": category_id},
    )


def _flush_triggers(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _setup(db, name="Budget"):
    tenant = make_tenant(db, name, features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    cash = make_finance_account(db, tenant.id, "Kasse")
    bank = make_finance_account(db, tenant.id, "Bank")
    acc_routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    accounts = {
        row.template_key: row
        for row in db.scalars(
            select(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key.is_not(None))
        )
    }
    book = finance_book_service.ensure_default(db, tenant.id)
    year = _ensure_year(db, book)
    # Ist: Ertrag 1500.00 (Mitgliederbeiträge), Aufwände 800.00 (Pfila-Verpflegung) und 120.50 (Material).
    _book_tx(db, bank, "1500.00", accounts["member_fees"].id)
    _book_tx(db, bank, "-800.00", accounts["pfila_food"].id)
    _book_tx(db, cash, "-120.50", accounts["material"].id)
    _flush_triggers(db)
    db.flush()
    return tenant, admin, book, year, accounts


# ── Unabhängige Referenz direkt auf ledger_line ────────────────────────────────


def _ref_actual(db, book_id, account_id, year, currency="CHF"):
    """Signiertes Ist eines Kontos (oder einer Gruppe = Summe der Konten darunter) im Jahr, direkt
    aus den Rohzeilen - bewusst ohne Produktcode. Nur Zeilen der Buchwährung (wie das Produkt)."""
    # Alle Nachkommen (inkl. sich selbst), falls Gruppe.
    accounts = {a.id: a for a in db.scalars(select(LedgerAccount).where(LedgerAccount.book_id == book_id)).all()}
    members = {account_id}
    changed = True
    while changed:
        changed = False
        for aid, a in accounts.items():
            if a.parent_id in members and aid not in members:
                members.add(aid)
                changed = True
    total = 0
    rows = db.execute(
        select(LedgerAccount.kind, LedgerLine.debit_rappen, LedgerLine.credit_rappen)
        .join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(
            LedgerLine.book_id == book_id,
            LedgerLine.ledger_account_id.in_(members),
            LedgerLine.currency == currency,
            LedgerAccount.is_group.is_(False),
            LedgerEntry.entry_date >= year.start_date,
            LedgerEntry.entry_date <= year.end_date,
        )
    ).all()
    for kind, debit, credit in rows:
        total += (debit - credit) if kind == "expense" else (credit - debit)
    return int(total)


# ── Golden + unabhängige Nachrechnung ──────────────────────────────────────────


def test_budget_golden_and_independent(db):
    _tenant, admin, book, year, accounts = _setup(db)
    budget = budget_service.ensure_budget(db, book.tenant_id, book.id, year.id, actor_user_id=admin.user_id)
    budget_service.set_line(db, budget, accounts["member_fees"].public_id, amount_rappen=200_000, note=None, actor_user_id=admin.user_id)
    budget_service.set_line(db, budget, accounts["material"].public_id, amount_rappen=10_000, note="knapp", actor_user_id=admin.user_id)
    budget_service.set_line(db, budget, accounts["exp_pentecost_camp"].public_id, amount_rappen=100_000, note=None, actor_user_id=admin.user_id)
    db.flush()

    comp = budget_service.comparison(db, book, year)
    by_number = {line.number: line for line in comp.lines}

    # Ertrag 410: Ist 1500.00, Budget 2000.00, Rest 500.00, keine Warnung, 75.0 % Ausnutzung.
    income = by_number["410"]
    assert income.actual_rappen == 150_000 and income.budget_rappen == 200_000
    assert income.remaining_rappen == 50_000 and income.over_budget is False
    assert income.usage_permille == 750

    # Aufwand 310 Material: Ist 120.50 > Budget 100.00 -> Warnung, Rest -20.50.
    material = by_number["310"]
    assert material.actual_rappen == 12_050 and material.budget_rappen == 10_000
    assert material.remaining_rappen == -2_050 and material.over_budget is True

    # Gruppe 330 (Pfingstlager): Ist = Summe darunter = Pfila-Verpflegung 800.00 (Rollup).
    group = by_number["330"]
    assert group.is_group is True and group.actual_rappen == 80_000
    assert group.over_budget is False  # 800.00 < 1000.00

    assert comp.over_count == 1

    # Unabhängige Nachrechnung je budgetiertem Konto.
    assert income.actual_rappen == _ref_actual(db, book.id, accounts["member_fees"].id, year)
    assert material.actual_rappen == _ref_actual(db, book.id, accounts["material"].id, year)
    assert group.actual_rappen == _ref_actual(db, book.id, accounts["exp_pentecost_camp"].id, year)


def test_subsumed_totals_no_double_count(db):
    _tenant, admin, book, year, accounts = _setup(db)
    budget = budget_service.ensure_budget(db, book.tenant_id, book.id, year.id, actor_user_id=admin.user_id)
    # Grobe Gruppe 330 (1000.00) UND feines Konto 332 Pfila-Verpflegung (700.00) darunter.
    budget_service.set_line(db, budget, accounts["exp_pentecost_camp"].public_id, amount_rappen=100_000, note=None, actor_user_id=admin.user_id)
    budget_service.set_line(db, budget, accounts["pfila_food"].public_id, amount_rappen=70_000, note=None, actor_user_id=admin.user_id)
    budget_service.set_line(db, budget, accounts["material"].public_id, amount_rappen=10_000, note=None, actor_user_id=admin.user_id)
    db.flush()

    comp = budget_service.comparison(db, book, year)
    by_number = {line.number: line for line in comp.lines}
    assert by_number["332"].subsumed is True  # Kind unter budgetierter Gruppe
    assert by_number["330"].subsumed is False
    assert by_number["310"].subsumed is False
    # Summe Aufwand-Budget ohne Doppelzählung: Gruppe 1000.00 + Material 100.00 = 1100.00.
    assert comp.expense_budget_rappen == 110_000


def test_foreign_currency_excluded(db):
    """Fremdwährungszeilen fliessen nicht ins Ist der Buchwährung (wie die Erfolgsrechnung)."""
    _tenant, admin, book, year, accounts = _setup(db)
    eur = make_finance_account(db, book.tenant_id, "EUR-Kasse", book_id=book.id, currency_label="EUR")
    # Aufwand in EUR auf dasselbe Material-Konto wie die CHF-Buchung aus _setup (−120.50).
    _book_tx(db, eur, "-200.00", accounts["material"].id)
    _flush_triggers(db)
    db.flush()
    budget = budget_service.ensure_budget(db, book.tenant_id, book.id, year.id, actor_user_id=admin.user_id)
    budget_service.set_line(db, budget, accounts["material"].public_id, amount_rappen=10_000, note=None, actor_user_id=admin.user_id)
    db.flush()
    material = {line.number: line for line in budget_service.comparison(db, book, year).lines}["310"]
    # Nur die CHF-Buchung (120.50) zählt; die EUR-Buchung bleibt aussen vor.
    assert material.actual_rappen == 12_050
    assert material.actual_rappen == _ref_actual(db, book.id, accounts["material"].id, year, currency=book.currency)


def test_negative_actual_warns_not(db):
    """Netto-negatives Ist bei einem Aufwand (Gutschrift überwiegt): Rest wächst, keine Warnung, 0 %."""
    _tenant, admin, book, year, accounts = _setup(db)
    cash2 = make_finance_account(db, book.tenant_id, "Kasse2", book_id=book.id)
    # Reine Rückerstattung auf bank_fees (positiver Betrag -> Haben -> signiertes Ist negativ).
    _book_tx(db, cash2, "80.00", accounts["bank_fees"].id)
    _flush_triggers(db)
    db.flush()
    budget = budget_service.ensure_budget(db, book.tenant_id, book.id, year.id, actor_user_id=admin.user_id)
    budget_service.set_line(db, budget, accounts["bank_fees"].public_id, amount_rappen=10_000, note=None, actor_user_id=admin.user_id)
    db.flush()
    fee = {line.number: line for line in budget_service.comparison(db, book, year).lines}["340"]
    assert fee.actual_rappen == -8_000
    assert fee.remaining_rappen == 18_000
    assert fee.over_budget is False
    assert fee.usage_permille == 0
    assert fee.actual_rappen == _ref_actual(db, book.id, accounts["bank_fees"].id, year)


# ── Verwaltung ─────────────────────────────────────────────────────────────────


def test_set_line_update_and_remove(db):
    _tenant, admin, book, year, accounts = _setup(db)
    budget = budget_service.ensure_budget(db, book.tenant_id, book.id, year.id, actor_user_id=admin.user_id)
    line = budget_service.set_line(db, budget, accounts["member_fees"].public_id, amount_rappen=100_00, note=None, actor_user_id=admin.user_id)
    v0 = line.lock_version
    line2 = budget_service.set_line(db, budget, accounts["member_fees"].public_id, amount_rappen=200_00, note="mehr", actor_user_id=admin.user_id)
    assert line2.id == line.id and line2.amount_rappen == 200_00 and line2.lock_version == v0 + 1
    assert budget_service.remove_line(db, budget, accounts["member_fees"].public_id, actor_user_id=admin.user_id) is True
    assert budget_service.remove_line(db, budget, accounts["member_fees"].public_id, actor_user_id=admin.user_id) is False


def test_ensure_budget_idempotent(db):
    _tenant, admin, book, year, _accounts = _setup(db)
    a = budget_service.ensure_budget(db, book.tenant_id, book.id, year.id, actor_user_id=admin.user_id)
    b = budget_service.ensure_budget(db, book.tenant_id, book.id, year.id, actor_user_id=admin.user_id)
    assert a.id == b.id


def test_set_line_rejects_non_pl_account(db):
    _tenant, admin, book, year, accounts = _setup(db)
    budget = budget_service.ensure_budget(db, book.tenant_id, book.id, year.id, actor_user_id=admin.user_id)
    with pytest.raises(BudgetError) as exc:
        budget_service.set_line(db, budget, accounts["receivables"].public_id, amount_rappen=100_00, note=None, actor_user_id=admin.user_id)
    assert exc.value.code == "account_kind"


def test_set_line_rejects_negative(db):
    _tenant, admin, book, year, accounts = _setup(db)
    budget = budget_service.ensure_budget(db, book.tenant_id, book.id, year.id, actor_user_id=admin.user_id)
    with pytest.raises(BudgetError) as exc:
        budget_service.set_line(db, budget, accounts["member_fees"].public_id, amount_rappen=-1, note=None, actor_user_id=admin.user_id)
    assert exc.value.code == "invalid_amount"


# ── Mandanten-/Buch-Isolation ───────────────────────────────────────────────────


def test_foreign_account_rejected(db):
    _t1, admin1, book1, year1, _a1 = _setup(db, name="Budget A")
    _t2, _admin2, _book2, _year2, accounts2 = _setup(db, name="Budget B")
    budget = budget_service.ensure_budget(db, book1.tenant_id, book1.id, year1.id, actor_user_id=admin1.user_id)
    # Konto des fremden Mandanten ist für Budget A nicht auflösbar (RLS/Scope).
    with pytest.raises(BudgetError) as exc:
        budget_service.set_line(db, budget, accounts2["member_fees"].public_id, amount_rappen=100_00, note=None, actor_user_id=admin1.user_id)
    assert exc.value.code == "account_not_found"


# ── DB-Invarianten (Trigger) ─────────────────────────────────────────────────────


def test_db_guard_rejects_balance_sheet_account(db):
    """HX011: Direkter Insert einer Budgetzeile auf ein Aktivkonto wird von der DB abgelehnt."""
    _tenant, admin, book, year, accounts = _setup(db)
    budget = budget_service.ensure_budget(db, book.tenant_id, book.id, year.id, actor_user_id=admin.user_id)
    db.flush()
    with pytest.raises(DBAPIError) as exc:
        db.execute(
            text(
                "INSERT INTO budget_line (tenant_id, book_id, budget_id, ledger_account_id, amount_rappen) "
                "VALUES (:t, :b, :bud, :acc, 1000)"
            ),
            {"t": book.tenant_id, "b": book.id, "bud": budget.id, "acc": accounts["receivables"].id},
        )
    assert "HX011" in str(exc.value)
    db.rollback()


def test_db_guard_rejects_other_book_account(db):
    """HX010: Budgetzeile auf ein Konto eines anderen Buchs wird von der DB abgelehnt."""
    _tenant, admin, book, year, accounts = _setup(db)
    other = finance_book_service.create_book(
        db, book.tenant_id, name="Lagerkasse", method="double", chart="verein", currency="CHF", actor_user_id=admin.user_id
    )
    from app.services import ledger_service

    ledger_service.ensure_chart(db, other.id)
    ledger_service.apply_template(db, other.id, "verein")
    db.flush()
    other_income = db.scalar(
        select(LedgerAccount).where(
            LedgerAccount.book_id == other.id, LedgerAccount.kind == "income", LedgerAccount.is_group.is_(False)
        )
    )
    budget = budget_service.ensure_budget(db, book.tenant_id, book.id, year.id, actor_user_id=admin.user_id)
    db.flush()
    with pytest.raises(DBAPIError) as exc:
        db.execute(
            text(
                "INSERT INTO budget_line (tenant_id, book_id, budget_id, ledger_account_id, amount_rappen) "
                "VALUES (:t, :b, :bud, :acc, 1000)"
            ),
            {"t": book.tenant_id, "b": book.id, "bud": budget.id, "acc": other_income.id},
        )
    assert "HX010" in str(exc.value)
    db.rollback()
