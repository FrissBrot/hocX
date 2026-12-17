"""Finanz-Fundament 1.13 (Migration 0860): Hauptbuch im Hintergrund, Rappen, Geschäftsjahre,
Storno, Kategorien, Bussen-Automatik, Übernahme alter Buchungen, history.edit, Fremd-Mandant.

Die Tests laufen in einer äusseren Transaktion (conftest.db): verzögerte Constraint-Trigger
(Soll = Haben) feuern dort erst mit ``SET CONSTRAINTS ALL IMMEDIATE``.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import cycle_configs as cycle_routes
from app.api.routes import finance as finance_routes
from app.api.routes import finance_ledger as ledger_routes
from app.models.entities import (
    AttendanceFine,
    FinanceTransaction,
    FiscalYear,
    LedgerAccount,
    LedgerEntry,
    LedgerLine,
)
from app.repositories.finance_repository import to_rappen
from app.schemas.cycle_config import CycleConfigUpdate
from app.schemas.finance import (
    FinanceTransactionCreate,
    FinanceTransactionReverse,
    FinanceTransactionUpdate,
    FiscalYearReopen,
    LedgerCategoryCreate,
    LedgerCategoryUpdate,
    LedgerTemplateApply,
)
from app.services import fiscal_year_service, ledger_service
from app.services import finance_book_service
from app.services.event_service import swiss_today
from tests.factories import (
    make_current_user,
    make_cycle_config,
    make_finance_account,
    make_protocol,
    make_template,
    make_tenant,
)

TODAY = swiss_today()
LAST_YEAR = TODAY.year - 1


def _admin(tenant_id: int):
    return make_current_user(tenant_id, role="admin")


def _kassier(tenant_id: int):
    return make_current_user(tenant_id, role="kassier")


def _book(db, account, user, amount, *, on: date | None = None, description: str = "Buchung", category=None):
    return finance_routes.create_transaction(
        account.public_id,
        FinanceTransactionCreate(amount=Decimal(str(amount)), description=description, transaction_date=on or TODAY, category_id=category),
        db=db, user=user,
    )


def _lines(db, tx_public_id):
    tx = db.scalar(select(FinanceTransaction).where(FinanceTransaction.public_id == tx_public_id))
    entry = db.scalar(select(LedgerEntry).where(LedgerEntry.finance_transaction_id == tx.id))
    assert entry is not None
    return entry, list(db.scalars(select(LedgerLine).where(LedgerLine.entry_id == entry.id).order_by(LedgerLine.id)))


def _template_account(db, tenant_id: int, key: str) -> LedgerAccount:
    return db.scalar(select(LedgerAccount).where(LedgerAccount.tenant_id == tenant_id, LedgerAccount.template_key == key))


def _check_balanced(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _closed_last_year(db, tenant):
    """Vorjahr (Kalenderjahr) als abgeschlossenes Geschäftsjahr."""
    fiscal_year_service.ensure_years(db, tenant.id, finance_book_service.ensure_default(db, tenant.id).id, upto=TODAY, since=date(LAST_YEAR, 1, 1))
    year = db.scalar(select(FiscalYear).where(FiscalYear.tenant_id == tenant.id, FiscalYear.start_date == date(LAST_YEAR, 1, 1)))
    ledger_routes.close_fiscal_year(year.public_id, db=db, user=_kassier(tenant.id))
    return year


# ── Hauptbuch: Soll = Haben, Rappen ──────────────────────────────────────────


def test_income_with_category_posts_balanced_entry_in_rappen(db):
    tenant = make_tenant(db, "Hauptbuch Einnahme")
    account = make_finance_account(db, tenant.id, "Kasse")
    user = _kassier(tenant.id)
    ledger_service.ensure_chart(db, finance_book_service.ensure_default(db, tenant.id).id)
    fees = _template_account(db, tenant.id, "member_fees")

    tx = _book(db, account, user, "12.35", category=fees.public_id)

    assert tx.amount_rappen == 1235
    assert tx.category_id == fees.public_id
    entry, lines = _lines(db, tx.id)
    money = db.scalar(select(LedgerAccount).where(LedgerAccount.finance_account_id == account.id))
    assert {(line.ledger_account_id, line.debit_rappen, line.credit_rappen) for line in lines} == {
        (money.id, 1235, 0), (fees.id, 0, 1235),
    }
    assert entry.source == "simple" and entry.entry_date == TODAY
    _check_balanced(db)


def test_expense_without_category_goes_to_other_expense(db):
    tenant = make_tenant(db, "Hauptbuch Ausgabe")
    account = make_finance_account(db, tenant.id)
    tx = _book(db, account, _kassier(tenant.id), "-40.05")

    _, lines = _lines(db, tx.id)
    other = _template_account(db, tenant.id, "other_expense")
    assert (other.id, 4005, 0) in {(line.ledger_account_id, line.debit_rappen, line.credit_rappen) for line in lines}
    assert sum(line.debit_rappen for line in lines) == sum(line.credit_rappen for line in lines) == 4005


@pytest.mark.parametrize(
    ("amount", "rappen"),
    [("0.10", 10), ("0.20", 20), ("0.30", 30), ("-0.05", -5), ("1234567.89", 123456789), ("9999999999999.99", 999999999999999)],
)
def test_rappen_conversion_is_exact(db, amount, rappen):
    tenant = make_tenant(db, "Rappen")
    account = make_finance_account(db, tenant.id)
    tx = _book(db, account, _kassier(tenant.id), amount)
    assert tx.amount_rappen == rappen == to_rappen(Decimal(amount))
    _, lines = _lines(db, tx.id)
    assert sum(line.debit_rappen for line in lines) == abs(rappen)


def test_float_artifacts_sum_to_exact_rappen(db):
    """0.1 + 0.2 ergibt im Hauptbuch genau 30 Rappen (keine Gleitkomma-Reste)."""
    tenant = make_tenant(db, "Gleitkomma")
    account = make_finance_account(db, tenant.id)
    user = _kassier(tenant.id)
    _book(db, account, user, 0.1)
    _book(db, account, user, 0.2)
    money = db.scalar(select(LedgerAccount.id).where(LedgerAccount.finance_account_id == account.id))
    assert db.scalar(select(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen)).where(LedgerLine.ledger_account_id == money)) == 30


def test_update_and_delete_keep_ledger_in_sync(db):
    tenant = make_tenant(db, "Sync")
    account = make_finance_account(db, tenant.id)
    user = _kassier(tenant.id)
    ledger_service.ensure_chart(db, finance_book_service.ensure_default(db, tenant.id).id)
    material = _template_account(db, tenant.id, "material")
    tx = _book(db, account, user, "10")

    finance_routes.update_transaction(
        tx.id, FinanceTransactionUpdate(amount=Decimal("-7.50"), category_id=material.public_id), db=db, user=user
    )
    _, lines = _lines(db, tx.id)
    assert {(line.ledger_account_id, line.debit_rappen) for line in lines if line.debit_rappen} == {(material.id, 750)}

    finance_routes.delete_transaction(tx.id, db=db, user=user)
    assert db.scalar(select(func.count()).select_from(LedgerEntry).where(LedgerEntry.tenant_id == tenant.id)) == 0
    _check_balanced(db)


def test_database_rejects_unbalanced_entry(db):
    tenant = make_tenant(db, "Unausgeglichen")
    account = make_finance_account(db, tenant.id)
    tx = _book(db, account, _kassier(tenant.id), "5")
    entry, lines = _lines(db, tx.id)
    db.execute(text("SAVEPOINT unbalanced"))
    db.execute(text("UPDATE ledger_line SET debit_rappen = 999 WHERE id = :id AND debit_rappen > 0"), {"id": lines[0].id if lines[0].debit_rappen else lines[1].id})
    with pytest.raises(DBAPIError) as exc_info:
        db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert "ledger_entry_unbalanced" in str(exc_info.value)
    db.execute(text("ROLLBACK TO SAVEPOINT unbalanced"))


def test_ledger_line_cannot_point_to_foreign_tenant_account(db):
    tenant_a = make_tenant(db, "Zeile A")
    tenant_b = make_tenant(db, "Zeile B")
    tx = _book(db, make_finance_account(db, tenant_a.id), _kassier(tenant_a.id), "5")
    ledger_service.ensure_chart(db, finance_book_service.ensure_default(db, tenant_b.id).id)
    foreign = _template_account(db, tenant_b.id, "other_income")
    entry, _ = _lines(db, tx.id)
    db.execute(text("SAVEPOINT foreign_line"))
    with pytest.raises(DBAPIError) as exc_info:
        db.execute(
            text("INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen) VALUES "
                 "(:t, (SELECT book_id FROM ledger_entry WHERE id = :e), :e, :a, 1)"),
            {"t": tenant_a.id, "e": entry.id, "a": foreign.id},
        )
    assert "ledger_line_tenant_mismatch" in str(exc_info.value)
    db.execute(text("ROLLBACK TO SAVEPOINT foreign_line"))


# ── Kategorien ────────────────────────────────────────────────────────────────


def test_categories_template_create_archive_delete(db):
    tenant = make_tenant(db, "Kategorien")
    user = _kassier(tenant.id)
    listed = ledger_routes.list_categories(db=db, user=user)
    keys = {row.template_key for row in listed}
    assert {"member_fees", "fines", "other_income", "other_expense", "transfer"} <= keys

    added = ledger_routes.apply_category_template(LedgerTemplateApply(template="youth"), db=db, user=user)
    assert "camp_expense" in {row.template_key for row in added}
    again = ledger_routes.apply_category_template(LedgerTemplateApply(template="youth"), db=db, user=user)
    assert len(again) == len(added)  # idempotent

    own = ledger_routes.create_category(LedgerCategoryCreate(name="Sponsorenlauf", kind="income", number="471"), db=db, user=user)
    assert own.name == "Sponsorenlauf" and own.template_key is None
    account = make_finance_account(db, tenant.id)
    _book(db, account, user, "50", category=own.id)
    with pytest.raises(HTTPException) as in_use:
        ledger_routes.delete_category(own.id, db=db, user=user)
    assert in_use.value.status_code == 409 and in_use.value.detail["code"] == "category_in_use"
    archived = ledger_routes.update_category(own.id, LedgerCategoryUpdate(is_archived=True), db=db, user=user)
    assert archived.is_archived
    with pytest.raises(HTTPException) as archived_use:
        _book(db, account, user, "5", category=own.id)
    assert archived_use.value.status_code == 422

    fines = next(row for row in listed if row.template_key == "fines")
    with pytest.raises(HTTPException) as system:
        ledger_routes.update_category(fines.id, LedgerCategoryUpdate(is_archived=True), db=db, user=user)
    assert system.value.detail["code"] == "system_category"


def test_reader_cannot_change_categories(db):
    tenant = make_tenant(db, "Kategorien Leser")
    reader = make_current_user(tenant.id, role="reader")
    with pytest.raises(HTTPException) as exc_info:
        ledger_routes.create_category(LedgerCategoryCreate(name="X", kind="expense"), db=db, user=reader)
    assert exc_info.value.status_code == 403


def test_read_only_subscription_can_read_but_not_write(db):
    """Nur-Lesen-Abo (Downgrade): Kategorien, Geschäftsjahre und Salden lesbar, nichts änderbar."""
    tenant = make_tenant(db, "Nur lesen")
    user = make_current_user(tenant.id, role="kassier", features=frozenset())
    user.current_tenant_read_only_features = frozenset({"finance"})
    assert isinstance(ledger_routes.list_fiscal_years(db=db, user=user), list)
    assert ledger_routes.ledger_balances(fiscal_year_id=None, db=db, user=user).rows == []
    with pytest.raises(HTTPException) as exc_info:
        ledger_routes.create_category(LedgerCategoryCreate(name="X", kind="expense"), db=db, user=user)
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail["code"] == "feature_read_only"


# ── Geschäftsjahre ────────────────────────────────────────────────────────────


def test_fiscal_years_follow_primary_cycle_and_stichtag_change_creates_transition_year(db):
    tenant = make_tenant(db, "Stichtag")
    make_finance_account(db, tenant.id)
    cycle = make_cycle_config(db, tenant.id, reset_month=12, reset_day=31)
    cycle.is_primary = True
    db.flush()
    years = ledger_routes.list_fiscal_years(db=db, user=_kassier(tenant.id))
    current = next(year for year in years if year.is_current)
    assert (current.start_date, current.end_date) == (date(TODAY.year, 1, 1), date(TODAY.year, 12, 31))

    # Stichtag auf 31.07. (Scharjahr): das laufende Jahr bleibt, danach ein Übergangsjahr bis 31.07.
    cycle_routes.update_cycle_config(cycle.public_id, CycleConfigUpdate(reset_month=7, reset_day=31), db=db, user=_admin(tenant.id))
    fiscal_year_service.ensure_years(db, tenant.id, finance_book_service.ensure_default(db, tenant.id).id, upto=date(TODAY.year + 2, 12, 31))
    rows = list(db.scalars(select(FiscalYear).where(FiscalYear.tenant_id == tenant.id).order_by(FiscalYear.start_date)))
    spans = [(row.start_date, row.end_date) for row in rows]
    assert (date(TODAY.year, 1, 1), date(TODAY.year, 12, 31)) in spans
    assert (date(TODAY.year + 1, 1, 1), date(TODAY.year + 1, 7, 31)) in spans  # Übergangsjahr
    assert (date(TODAY.year + 1, 8, 1), date(TODAY.year + 2, 7, 31)) in spans
    # lückenlos, ohne Überschneidung
    for previous, following in zip(rows, rows[1:]):
        assert following.start_date == previous.end_date + timedelta(days=1)
    assert all(row.cycle_config_id == cycle.id for row in rows)


def test_cycle_with_fiscal_years_cannot_be_deleted(db):
    tenant = make_tenant(db, "Zyklus löschen")
    make_finance_account(db, tenant.id)
    cycle = make_cycle_config(db, tenant.id)
    cycle.is_primary = True
    db.flush()
    ledger_routes.list_fiscal_years(db=db, user=_kassier(tenant.id))
    impact = cycle_routes.cycle_config_delete_impact(cycle.public_id, db=db, user=_admin(tenant.id))
    assert impact.fiscal_year_count >= 1
    with pytest.raises(HTTPException) as exc_info:
        cycle_routes.delete_cycle_config(cycle.public_id, db=db, user=_admin(tenant.id))
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["code"] == "fiscal_years"


def test_close_rules_and_closed_year_is_immutable(db):
    tenant = make_tenant(db, "Abschluss")
    account = make_finance_account(db, tenant.id)
    user = _kassier(tenant.id)
    old = _book(db, account, user, "100", on=date(LAST_YEAR, 6, 1))
    years = ledger_routes.list_fiscal_years(db=db, user=user)
    # Laufendes Jahr: erst nach dem Vorjahr abschliessbar (Reihenfolge; vorzeitig siehe test_finance_followup)
    current = next(year for year in years if year.is_current)
    assert not current.can_close

    last = next(year for year in years if year.start_date == date(LAST_YEAR, 1, 1))
    assert last.can_close
    closed = ledger_routes.close_fiscal_year(last.id, db=db, user=user)
    assert closed.status == "closed"

    # App: 409 mit Code; neue, geänderte und gelöschte Buchungen im abgeschlossenen Jahr
    for call in (
        lambda: _book(db, account, user, "1", on=date(LAST_YEAR, 12, 31)),
        lambda: finance_routes.update_transaction(old.id, FinanceTransactionUpdate(amount=Decimal("1")), db=db, user=user),
        lambda: finance_routes.delete_transaction(old.id, db=db, user=user),
    ):
        with pytest.raises(HTTPException) as exc_info:
            call()
        assert exc_info.value.status_code == 409
        assert exc_info.value.detail["code"] == "fiscal_year_closed"
    # Buchung aus dem offenen Jahr nicht ins abgeschlossene verschieben
    fresh = _book(db, account, user, "3")
    with pytest.raises(HTTPException) as moved:
        finance_routes.update_transaction(fresh.id, FinanceTransactionUpdate(transaction_date=date(LAST_YEAR, 3, 1)), db=db, user=user)
    assert moved.value.detail["code"] == "fiscal_year_closed"

    # Datenbank: auch direktes SQL scheitert (Buchung und Hauptbuchzeilen)
    for statement in (
        "UPDATE finance_transaction SET amount = 1 WHERE public_id = :id",
        "DELETE FROM finance_transaction WHERE public_id = :id",
        "UPDATE ledger_line SET debit_rappen = debit_rappen WHERE entry_id IN "
        "(SELECT e.id FROM ledger_entry e JOIN finance_transaction t ON t.id = e.finance_transaction_id WHERE t.public_id = :id)",
    ):
        db.execute(text("SAVEPOINT immutable"))
        with pytest.raises(DBAPIError) as db_error:
            db.execute(text(statement), {"id": old.id})
        assert "fiscal_year_closed" in str(db_error.value)
        db.execute(text("ROLLBACK TO SAVEPOINT immutable"))

    listed = finance_routes.list_transactions(account.public_id, skip=0, limit=50, year=None, db=db, user=user)
    old_row = next(row for row in listed if row.id == old.id)
    assert old_row.locked_reason == "fiscal_year_closed" and old_row.fiscal_year_closed


def test_close_requires_previous_years_closed(db):
    tenant = make_tenant(db, "Reihenfolge")
    account = make_finance_account(db, tenant.id)
    user = _kassier(tenant.id)
    _book(db, account, user, "1", on=date(LAST_YEAR - 1, 3, 1))
    years = ledger_routes.list_fiscal_years(db=db, user=user)
    last = next(year for year in years if year.start_date == date(LAST_YEAR, 1, 1))
    assert not last.can_close
    with pytest.raises(HTTPException) as exc_info:
        ledger_routes.close_fiscal_year(last.id, db=db, user=user)
    assert exc_info.value.detail["code"] == "previous_open"


def test_reversal_instead_of_delete_after_close(db):
    tenant = make_tenant(db, "Storno")
    account = make_finance_account(db, tenant.id)
    user = _kassier(tenant.id)
    ledger_service.ensure_chart(db, finance_book_service.ensure_default(db, tenant.id).id)
    material = _template_account(db, tenant.id, "material")
    old = _book(db, account, user, "-80", on=date(LAST_YEAR, 5, 1), category=material.public_id)
    _closed_last_year(db, tenant)

    with pytest.raises(ValidationError):
        FinanceTransactionReverse(reason="  ")
    reversal = finance_routes.reverse_transaction(old.id, FinanceTransactionReverse(reason="Doppelt erfasst"), db=db, user=user)
    assert reversal.amount_rappen == 8000
    assert reversal.reversal_of_id == old.id
    assert reversal.transaction_date == TODAY
    assert reversal.category_id == material.public_id
    entry, lines = _lines(db, reversal.id)
    assert entry.source == "reversal"
    assert {(line.ledger_account_id, line.credit_rappen) for line in lines if line.credit_rappen} == {(material.id, 8000)}

    with pytest.raises(HTTPException) as twice:
        finance_routes.reverse_transaction(old.id, FinanceTransactionReverse(reason="Nochmals"), db=db, user=user)
    assert twice.value.detail["code"] == "already_reversed"
    with pytest.raises(HTTPException) as of_reversal:
        finance_routes.reverse_transaction(reversal.id, FinanceTransactionReverse(reason="Zurück"), db=db, user=user)
    assert of_reversal.value.detail["code"] == "reversal_not_reversible"

    listed = {row.id: row for row in finance_routes.list_transactions(account.public_id, skip=0, limit=50, year=None, db=db, user=user)}
    assert listed[old.id].reversed_by_id == reversal.id
    assert listed[reversal.id].locked_reason == "reversal"
    assert listed[reversal.id].reversal_reason == "Doppelt erfasst"
    # Saldo des Kontos ist wieder 0
    assert sum(row.amount_rappen for row in listed.values()) == 0
    audit = db.execute(
        text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'finance_transaction.reversed'"), {"t": tenant.id}
    ).scalar_one()
    assert audit["reason"] == "Doppelt erfasst"


def test_open_year_editing_works_as_before(db):
    tenant = make_tenant(db, "Offen")
    account = make_finance_account(db, tenant.id)
    user = _kassier(tenant.id)
    tx = _book(db, account, user, "20")
    updated = finance_routes.update_transaction(tx.id, FinanceTransactionUpdate(description="Neu"), db=db, user=user)
    assert updated.description == "Neu"
    finance_routes.delete_transaction(tx.id, db=db, user=user)


def test_reopen_needs_history_edit_and_reason(db):
    tenant = make_tenant(db, "Wiedereröffnen")
    account = make_finance_account(db, tenant.id)
    _book(db, account, _kassier(tenant.id), "5", on=date(LAST_YEAR, 2, 2))
    year = _closed_last_year(db, tenant)

    with pytest.raises(HTTPException) as denied:
        ledger_routes.reopen_fiscal_year(year.public_id, FiscalYearReopen(reason="Beleg vergessen"), db=db, user=_kassier(tenant.id))
    assert denied.value.status_code == 403
    with pytest.raises(ValidationError):
        FiscalYearReopen(reason="")

    reopened = ledger_routes.reopen_fiscal_year(year.public_id, FiscalYearReopen(reason="Beleg vergessen"), db=db, user=_admin(tenant.id))
    assert reopened.status == "open" and reopened.reopen_reason == "Beleg vergessen"
    audit = db.execute(
        text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'fiscal_year.reopened'"), {"t": tenant.id}
    ).scalar_one()
    assert audit["reason"] == "Beleg vergessen"
    # danach wieder normal buchbar
    _book(db, account, _kassier(tenant.id), "1", on=date(LAST_YEAR, 12, 1))


def test_reopen_only_latest_closed_year(db):
    tenant = make_tenant(db, "Nur das letzte")
    account = make_finance_account(db, tenant.id)
    user = _kassier(tenant.id)
    _book(db, account, user, "5", on=date(LAST_YEAR - 1, 2, 2))
    years = sorted(ledger_routes.list_fiscal_years(db=db, user=user), key=lambda y: y.start_date)
    ledger_routes.close_fiscal_year(years[0].id, db=db, user=user)
    ledger_routes.close_fiscal_year(years[1].id, db=db, user=user)
    with pytest.raises(HTTPException) as exc_info:
        ledger_routes.reopen_fiscal_year(years[0].id, FiscalYearReopen(reason="Korrektur"), db=db, user=_admin(tenant.id))
    assert exc_info.value.detail["code"] == "later_closed"


# ── Bussen ────────────────────────────────────────────────────────────────────


def test_collected_fine_books_to_fines_category_idempotently(db):
    from app.repositories.fines_repository import FinesRepository

    tenant = make_tenant(db, "Bussen-Automatik")
    account = make_finance_account(db, tenant.id)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="durchgeführt")
    fine = AttendanceFine(
        protocol_id=protocol.id, participant_name_snapshot="Anna", fine_type="late", amount=Decimal("5.00"), account_id=account.id
    )
    db.add(fine)
    db.flush()

    FinesRepository().collect_fine(db, fine.id, tenant.id, actor_user_id=None)
    db.refresh(fine)
    tx = db.get(FinanceTransaction, fine.collected_transaction_id)
    fines_category = _template_account(db, tenant.id, "fines")
    assert tx.category_id == fines_category.id
    _, lines = _lines(db, tx.public_id)
    assert (fines_category.id, 500) in {(line.ledger_account_id, line.credit_rappen) for line in lines}

    # Erneutes Setzen ändert nichts (idempotent), eine bewusst andere Kategorie bleibt
    db.execute(text("UPDATE attendance_fine SET collected_transaction_id = collected_transaction_id WHERE id = :id"), {"id": fine.id})
    assert db.scalar(select(func.count()).select_from(LedgerEntry).where(LedgerEntry.finance_transaction_id == tx.id)) == 1

    # Wiedereröffnen im abgeschlossenen Jahr: 409 statt stiller DB-Fehler
    tx.transaction_date = date(LAST_YEAR, 4, 1)
    db.flush()
    _closed_last_year(db, tenant)
    from app.repositories.finance_repository import FinanceConflictError

    with pytest.raises(FinanceConflictError):
        FinesRepository().reopen_fine(db, fine.id, tenant.id)


# ── Übernahme der bisherigen Buchungen ───────────────────────────────────────


def test_backfill_of_existing_bookings_keeps_balance_per_account(db):
    tenant = make_tenant(db, "Übernahme")
    kasse = make_finance_account(db, tenant.id, "Kasse")
    bank = make_finance_account(db, tenant.id, "Bank")
    user = _kassier(tenant.id)
    amounts = {kasse.id: ["10.10", "-3.33", "0.01", "250"], bank.id: ["1000", "-999.99", "-0.01"]}
    for account in (kasse, bank):
        for value in amounts[account.id]:
            _book(db, account, user, value, on=date(2020, 1, 15))
    before = {
        account.id: db.scalar(select(func.sum(FinanceTransaction.amount)).where(FinanceTransaction.account_id == account.id))
        for account in (kasse, bank)
    }
    # Zustand vor der Migration nachstellen: Hauptbuch dieser Organisation leeren
    db.execute(text("DELETE FROM ledger_entry WHERE tenant_id = :t"), {"t": tenant.id})
    assert ledger_service.verify(db, tenant.id).missing_entries == 7

    assert ledger_service.backfill(db, tenant.id) == 7
    assert ledger_service.backfill(db, tenant.id) == 0  # idempotent
    result = ledger_service.verify(db, tenant.id)
    assert result.ok and result.entries == result.transactions == 7
    for account in (kasse, bank):
        money = db.scalar(select(LedgerAccount.id).where(LedgerAccount.finance_account_id == account.id))
        after = db.scalar(select(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen)).where(LedgerLine.ledger_account_id == money))
        assert after == to_rappen(before[account.id])
    _check_balanced(db)


def test_finance_cli_reports_ok(db, monkeypatch, capsys):
    """Einmal-Job ohne Oberfläche: prüft und meldet je Organisation (Trockenlauf)."""
    from contextlib import contextmanager

    from app import finance_cli

    tenant = make_tenant(db, "CLI")
    _book(db, make_finance_account(db, tenant.id), _kassier(tenant.id), "7")

    @contextmanager
    def fake_session(_reason):
        yield db

    monkeypatch.setattr("app.core.db.system_session", fake_session)
    monkeypatch.setattr(db, "rollback", lambda: None)
    failures, lines = finance_cli.run(dry_run=True)
    assert failures == 0
    assert any(f"Mandant {tenant.id}: ok" in line for line in lines)


# ── Fremd-Mandant ─────────────────────────────────────────────────────────────


def test_foreign_tenant_ids_are_rejected(db):
    tenant_a = make_tenant(db, "Fremd A")
    tenant_b = make_tenant(db, "Fremd B")
    account_a = make_finance_account(db, tenant_a.id)
    user_a, user_b = _kassier(tenant_a.id), _kassier(tenant_b.id)
    ledger_service.ensure_chart(db, finance_book_service.ensure_default(db, tenant_b.id).id)
    category_b = _template_account(db, tenant_b.id, "material")

    with pytest.raises(HTTPException) as foreign_category:
        _book(db, account_a, user_a, "-5", category=category_b.public_id)
    assert foreign_category.value.status_code == 422

    tx_a = _book(db, account_a, user_a, "5", on=date(LAST_YEAR, 3, 3))
    year_a = _closed_last_year(db, tenant_a)
    for call in (
        lambda: finance_routes.reverse_transaction(tx_a.id, FinanceTransactionReverse(reason="fremd"), db=db, user=user_b),
        lambda: ledger_routes.reopen_fiscal_year(year_a.public_id, FiscalYearReopen(reason="fremd"), db=db, user=_admin(tenant_b.id)),
        lambda: ledger_routes.close_fiscal_year(year_a.public_id, db=db, user=user_b),
        lambda: ledger_routes.ledger_balances(fiscal_year_id=year_a.public_id, db=db, user=user_b),
        lambda: ledger_routes.update_category(category_b.public_id, LedgerCategoryUpdate(name="x"), db=db, user=user_a),
        lambda: ledger_routes.delete_category(category_b.public_id, db=db, user=user_a),
    ):
        with pytest.raises(HTTPException) as exc_info:
            call()
        assert exc_info.value.status_code == 404

    balances_b = ledger_routes.ledger_balances(fiscal_year_id=None, db=db, user=user_b)
    assert balances_b.total_debit_rappen == 0
    assert all(row.template_key is not None for row in ledger_routes.list_categories(db=db, user=user_b))


def test_balances_for_fiscal_year(db):
    tenant = make_tenant(db, "Salden")
    account = make_finance_account(db, tenant.id, "Kasse")
    user = _kassier(tenant.id)
    ledger_service.ensure_chart(db, finance_book_service.ensure_default(db, tenant.id).id)
    fees = _template_account(db, tenant.id, "member_fees")
    material = _template_account(db, tenant.id, "material")
    _book(db, account, user, "100", on=date(LAST_YEAR, 1, 1))
    _book(db, account, user, "300", category=fees.public_id)
    _book(db, account, user, "-120.50", category=material.public_id)
    years = ledger_routes.list_fiscal_years(db=db, user=user)
    current = next(year for year in years if year.is_current)
    result = ledger_routes.ledger_balances(fiscal_year_id=current.id, db=db, user=user)
    assert result.income_rappen == 30000 and result.expense_rappen == 12050 and result.result_rappen == 17950
    assert result.total_debit_rappen == result.total_credit_rappen
    kasse = next(row for row in result.rows if row.finance_account_name == "Kasse")
    assert kasse.opening_rappen == 10000 and kasse.balance_rappen == 17950


def test_tenant_delete_with_closed_year_cascades(db):
    """Abgeschlossene Jahre sperren Buchungen - aber nicht das Löschen der ganzen Organisation."""
    from app.services.admin_tenant_service import AdminTenantService

    tenant = make_tenant(db, "Löschen trotz Abschluss")
    account = make_finance_account(db, tenant.id)
    _book(db, account, _kassier(tenant.id), "9", on=date(LAST_YEAR, 7, 7))
    _closed_last_year(db, tenant)
    tenant_id = tenant.id
    AdminTenantService().delete_tenant(db, tenant_id)
    assert db.scalar(select(func.count()).select_from(LedgerEntry).where(LedgerEntry.tenant_id == tenant_id)) == 0
    assert db.scalar(select(func.count()).select_from(FiscalYear).where(FiscalYear.tenant_id == tenant_id)) == 0


def test_deleting_reversal_in_open_year_undoes_it(db):
    tenant = make_tenant(db, "Storno rückgängig")
    account = make_finance_account(db, tenant.id)
    user = _kassier(tenant.id)
    original = _book(db, account, user, "12")
    reversal = finance_routes.reverse_transaction(original.id, FinanceTransactionReverse(reason="Versehen"), db=db, user=user)
    with pytest.raises(HTTPException) as edit_reversal:
        finance_routes.update_transaction(reversal.id, FinanceTransactionUpdate(description="x"), db=db, user=user)
    assert edit_reversal.value.detail["code"] == "reversal"
    with pytest.raises(HTTPException) as delete_original:
        finance_routes.delete_transaction(original.id, db=db, user=user)
    assert delete_original.value.detail["code"] == "reversed"
    finance_routes.delete_transaction(reversal.id, db=db, user=user)
    finance_routes.update_transaction(original.id, FinanceTransactionUpdate(description="wieder frei"), db=db, user=user)


def test_backdating_before_first_closed_year_is_blocked(db):
    """Security-Review M1: auch vor dem ersten angelegten Jahr ist nach einem Abschluss alles fest."""
    tenant = make_tenant(db, "Rückdatieren")
    account = make_finance_account(db, tenant.id)
    user = _kassier(tenant.id)
    _book(db, account, user, "5", on=date(LAST_YEAR, 2, 2))
    fiscal_year_service.ensure_years(db, tenant.id, finance_book_service.ensure_default(db, tenant.id).id, upto=TODAY, since=date(LAST_YEAR, 1, 1))
    first = db.scalar(select(FiscalYear).where(FiscalYear.tenant_id == tenant.id).order_by(FiscalYear.start_date))
    ledger_routes.close_fiscal_year(first.public_id, db=db, user=user)
    with pytest.raises(HTTPException) as exc_info:
        _book(db, account, user, "1", on=date(2019, 5, 5))
    assert exc_info.value.detail["code"] == "fiscal_year_closed"
    db.execute(text("SAVEPOINT backdate"))
    with pytest.raises(DBAPIError):
        db.execute(
            text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date) VALUES (:a, 1, 'x', '2019-05-05')"),
            {"a": account.id},
        )
    db.execute(text("ROLLBACK TO SAVEPOINT backdate"))
    # Später angelegte Jahre davor gelten als abgeschlossen
    fiscal_year_service.ensure_years(db, tenant.id, finance_book_service.ensure_default(db, tenant.id).id, upto=TODAY, since=date(2019, 1, 1))
    earlier = db.scalars(select(FiscalYear).where(FiscalYear.tenant_id == tenant.id, FiscalYear.start_date < first.start_date)).all()
    assert earlier and all(year.status == "closed" for year in earlier)


def test_transaction_date_bounds():
    with pytest.raises(ValidationError):
        FinanceTransactionCreate(amount=Decimal("1"), description="x", transaction_date=date(1, 1, 1))


def test_snapshot_edit_needs_templates_manage_and_history_edit(db):
    from app.api.routes import table_snapshots
    from app.schemas.table_snapshot import TableSnapshotRowUpdate
    from app.services.table_snapshot_service import TableSnapshotService
    from tests.factories import make_list_definition

    tenant = make_tenant(db, "Verlauf Rechte")
    cycle = make_cycle_config(db, tenant.id)
    definition = make_list_definition(db, tenant.id, name="Liste")
    TableSnapshotService().create_snapshot(db, tenant_id=tenant.id, cycle_config=cycle, cycle_year=2024)
    payload = TableSnapshotRowUpdate(values={"name": "Neu"}, confirm_historical_edit=True, reason="Korrektur")
    only_history = make_current_user(tenant.id, permissions=frozenset({"history.edit", "meetings.read"}))
    for user in (only_history, make_current_user(tenant.id, role="writer")):
        with pytest.raises(HTTPException) as exc_info:
            table_snapshots.update_snapshot_row(cycle.public_id, 2024, "list_definition", definition.public_id, payload, db=db, user=user)
        assert exc_info.value.status_code == 403
    with pytest.raises(HTTPException) as no_reason:
        table_snapshots.update_snapshot_row(
            cycle.public_id, 2024, "list_definition", definition.public_id,
            TableSnapshotRowUpdate(values={"name": "Neu"}, confirm_historical_edit=True), db=db, user=_admin(tenant.id),
        )
    assert no_reason.value.status_code == 422
    table_snapshots.update_snapshot_row(cycle.public_id, 2024, "list_definition", definition.public_id, payload, db=db, user=_admin(tenant.id))
    reason = db.execute(
        text("SELECT details_json->>'reason' FROM audit_log WHERE tenant_id = :t AND action = 'table_snapshot.historical_edit'"), {"t": tenant.id}
    ).scalar_one()
    assert reason == "Korrektur"


def test_reader_list_of_fiscal_years_does_not_write(db):
    tenant = make_tenant(db, "Leser Jahre")
    make_finance_account(db, tenant.id)
    assert ledger_routes.list_fiscal_years(db=db, user=make_current_user(tenant.id, role="reader")) == []
    assert db.scalar(select(func.count()).select_from(FiscalYear).where(FiscalYear.tenant_id == tenant.id)) == 0
