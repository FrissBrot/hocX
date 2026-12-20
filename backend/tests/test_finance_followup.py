"""Finanz-Fundament 1.13, Nachträge (Migration 0880): eingefrorene Kontennamen abgeschlossener
Jahre, Bussen zurückerstatten, vorzeitiger Abschluss, Fremdwährungskonten, angenommene Jahre,
Geschäftsjahr-Auswahl über der Buchungsliste.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance as finance_routes
from app.api.routes import finance_ledger as ledger_routes
from app.api.routes import finance_settings as settings_routes
from app.api.routes import fines as fine_routes
from app.api.routes import todo_fines as todo_fine_routes
from app.models.entities import (
    AttendanceFine,
    FinanceAccount,
    FinanceTransaction,
    FiscalYear,
    LedgerAccount,
    LedgerEntry,
    LedgerLine,
    TodoFine,
)
from app.repositories.fines_repository import FinesRepository
from app.schemas.finance import (
    FinanceAccountCreate,
    FinanceAccountUpdate,
    FinanceTransactionCreate,
    FinanceTransactionReverse,
    FineRefund,
    FiscalYearRangeUpdate,
    FiscalYearReopen,
    LedgerCategoryUpdate,
)
from app.services import fiscal_year_service, ledger_service
from app.services import finance_book_service
from app.services.event_service import swiss_today
from tests.factories import DEFAULT_TEST_FEATURES, make_current_user, make_finance_account, make_protocol, make_template, make_tenant

TODAY = swiss_today()
LAST_YEAR = TODAY.year - 1


def _kassier(tenant_id: int):
    return make_current_user(tenant_id, role="kassier")


def _admin(tenant_id: int):
    return make_current_user(tenant_id, role="admin")


def _book(db, account, user, amount, *, on: date | None = None, description: str = "Buchung", category=None):
    return finance_routes.create_transaction(
        account.public_id,
        FinanceTransactionCreate(amount=Decimal(str(amount)), description=description, transaction_date=on or TODAY, category_id=category),
        db=db, user=user,
    )


def _template_account(db, tenant_id: int, key: str) -> LedgerAccount:
    return db.scalar(select(LedgerAccount).where(LedgerAccount.tenant_id == tenant_id, LedgerAccount.template_key == key))


def _year(db, tenant_id: int, start: date) -> FiscalYear:
    return db.scalar(select(FiscalYear).where(FiscalYear.tenant_id == tenant_id, FiscalYear.start_date == start))


def _close_last_year(db, tenant):
    fiscal_year_service.ensure_years(db, tenant.id, finance_book_service.ensure_default(db, tenant.id).id, upto=TODAY, since=date(LAST_YEAR, 1, 1))
    year = _year(db, tenant.id, date(LAST_YEAR, 1, 1))
    ledger_routes.close_fiscal_year(year.public_id, db=db, user=_kassier(tenant.id))
    return year


def _collected_fine(db, tenant, account, *, on: date) -> AttendanceFine:
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="durchgeführt")
    fine = AttendanceFine(
        protocol_id=protocol.id, participant_name_snapshot="Anna Muster", fine_type="late", amount=Decimal("5.00"), account_id=account.id
    )
    db.add(fine)
    db.flush()
    FinesRepository().collect_fine(db, fine.id, tenant.id, actor_user_id=None)
    db.refresh(fine)
    tx = db.get(FinanceTransaction, fine.collected_transaction_id)
    tx.transaction_date = on
    db.flush()
    return fine


# ── 1. Eingefrorene Kontennamen ──────────────────────────────────────────────


def test_closed_year_shows_frozen_category_names(db):
    tenant = make_tenant(db, "Schnappschuss")
    account = make_finance_account(db, tenant.id, "Kasse")
    user = _kassier(tenant.id)
    ledger_service.ensure_chart(db, finance_book_service.ensure_default(db, tenant.id).id)
    material = _template_account(db, tenant.id, "material")
    material.name = "Material alt"
    material.number = "311"
    db.flush()
    _book(db, account, user, "-40", on=date(LAST_YEAR, 5, 1), category=material.public_id)
    _book(db, account, user, "-10", category=material.public_id)
    year = _close_last_year(db, tenant)
    db.refresh(year)
    assert any(item["name"] == "Material alt" and item["number"] == "311" for item in year.account_snapshot)
    assert any(item.get("finance_account_name") == "Kasse" for item in year.account_snapshot)

    ledger_routes.update_category(material.public_id, LedgerCategoryUpdate(name="Material neu", number="312"), db=db, user=user)
    account_row = db.get(FinanceAccount, account.id)
    account_row.name = "Hauptkasse"
    db.flush()

    closed = ledger_routes.ledger_balances(fiscal_year_id=year.public_id, db=db, user=user)
    assert closed.names_frozen
    row = next(row for row in closed.rows if row.account_id == material.public_id)
    assert (row.name, row.number) == ("Material alt", "311")
    assert next(row for row in closed.rows if row.kind == "asset").finance_account_name == "Kasse"

    current = next(item for item in ledger_routes.list_fiscal_years(db=db, user=user) if item.is_current)
    open_result = ledger_routes.ledger_balances(fiscal_year_id=current.id, db=db, user=user)
    assert not open_result.names_frozen
    assert next(row for row in open_result.rows if row.account_id == material.public_id).name == "Material neu"

    # Wiedereröffnen verwirft den Schnappschuss, erneuter Abschluss friert den neuen Stand ein
    ledger_routes.reopen_fiscal_year(year.public_id, FiscalYearReopen(reason="Korrektur Beleg"), db=db, user=_admin(tenant.id))
    db.refresh(year)
    assert year.account_snapshot is None
    reopened = ledger_routes.ledger_balances(fiscal_year_id=year.public_id, db=db, user=user)
    assert next(row for row in reopened.rows if row.account_id == material.public_id).name == "Material neu"
    ledger_routes.close_fiscal_year(year.public_id, db=db, user=user)
    db.refresh(year)
    assert any(item["name"] == "Material neu" for item in year.account_snapshot)

    # Datenbank: ein offenes Jahr hat keinen Schnappschuss
    db.execute(text("SAVEPOINT snap"))
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE fiscal_year SET account_snapshot = '[]' WHERE id = :id AND status = 'open'"), {"id": year.id})
        db.execute(text("UPDATE fiscal_year SET status = 'open' WHERE id = :id"), {"id": year.id})
    db.execute(text("ROLLBACK TO SAVEPOINT snap"))


# ── 2. Bussen zurückerstatten ────────────────────────────────────────────────


def test_refund_fine_from_closed_year_books_in_open_year(db):
    tenant = make_tenant(db, "Rückerstattung")
    account = make_finance_account(db, tenant.id)
    user = _kassier(tenant.id)
    fine = _collected_fine(db, tenant, account, on=date(LAST_YEAR, 4, 1))
    original_id = fine.collected_transaction_id
    _close_last_year(db, tenant)

    read = fine_routes.refund_fine(fine.public_id, FineRefund(reason="Doppelt bezahlt"), db=db, user=user)
    assert read.status == "refunded" and read.refund_reason == "Doppelt bezahlt" and not read.can_refund
    db.refresh(fine)
    refund = db.get(FinanceTransaction, fine.refund_transaction_id)
    assert refund.reversal_of_id == original_id
    assert refund.amount == Decimal("-5.00")
    assert refund.transaction_date == TODAY
    assert refund.category_id == _template_account(db, tenant.id, "fines").id
    assert refund.reversal_reason == "Doppelt bezahlt"
    # Original im abgeschlossenen Jahr unverändert
    assert db.get(FinanceTransaction, original_id).transaction_date == date(LAST_YEAR, 4, 1)
    assert db.scalar(
        text("SELECT details_json->>'reason' FROM audit_log WHERE tenant_id = :t AND action = 'fine.refunded'"), {"t": tenant.id}
    ) == "Doppelt bezahlt"

    # Nicht doppelt
    with pytest.raises(HTTPException) as again:
        fine_routes.refund_fine(fine.public_id, FineRefund(reason="Nochmals"), db=db, user=user)
    assert again.value.status_code == 409 and again.value.detail["code"] == "already_refunded"
    # Die Rückerstattungsbuchung gehört zur Busse: nicht löschen, nicht stornieren
    with pytest.raises(HTTPException) as delete:
        finance_routes.delete_transaction(refund.public_id, db=db, user=user)
    assert delete.value.status_code == 409 and delete.value.detail["code"] == "fine_transaction"
    with pytest.raises(HTTPException):
        finance_routes.reverse_transaction(refund.public_id, FinanceTransactionReverse(reason="Versuch"), db=db, user=user)
    # Wiedereröffnen geht nicht mehr
    assert FinesRepository().reopen_fine(db, fine.id, tenant.id) is None
    # Statistik: zurückerstattete Bussen zählen nicht als bezahlt
    from app.services.statistics_common import fetch_fines_status

    rows = fetch_fines_status(db, tenant.id)
    assert sum(int(row.paid_count) for row in rows) == 0


def test_refund_needs_reason_permissions_and_own_tenant(db):
    tenant = make_tenant(db, "Rückerstattung Rechte")
    other = make_tenant(db, "Rückerstattung fremd")
    account = make_finance_account(db, tenant.id)
    fine = _collected_fine(db, tenant, account, on=TODAY)
    with pytest.raises(Exception):
        FineRefund(reason="  ")
    no_finance = make_current_user(tenant.id, role="writer", permissions=frozenset({"fines.manage", "finances.read", "meetings.read"}))
    with pytest.raises(HTTPException) as forbidden:
        fine_routes.refund_fine(fine.public_id, FineRefund(reason="Grund ist da"), db=db, user=no_finance)
    assert forbidden.value.status_code == 403
    with pytest.raises(HTTPException) as foreign:
        fine_routes.refund_fine(fine.public_id, FineRefund(reason="Grund ist da"), db=db, user=_kassier(other.id))
    assert foreign.value.status_code == 404
    db.refresh(fine)
    assert fine.status == "collected"


def test_refund_pending_fine_is_rejected(db):
    tenant = make_tenant(db, "Rückerstattung offen")
    account = make_finance_account(db, tenant.id)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="durchgeführt")
    fine = AttendanceFine(protocol_id=protocol.id, participant_name_snapshot="Bea", fine_type="absent", amount=Decimal("10"), account_id=account.id)
    db.add(fine)
    db.flush()
    with pytest.raises(HTTPException) as exc_info:
        fine_routes.refund_fine(fine.public_id, FineRefund(reason="Gibt es nicht"), db=db, user=_kassier(tenant.id))
    assert exc_info.value.detail["code"] == "not_collected"


def test_refund_todo_fine(db):
    tenant = make_tenant(db, "Pendenzen-Rückerstattung")
    account = make_finance_account(db, tenant.id)
    tx = FinanceTransaction(account_id=account.id, amount=Decimal("7.50"), description="Busse Pendenz: Carla - Bericht", transaction_date=TODAY)
    db.add(tx)
    db.flush()
    fine = TodoFine(
        tenant_id=tenant.id, participant_name_snapshot="Carla", task_snapshot="Bericht", due_date=TODAY - timedelta(days=5),
        completed_on=TODAY, days_late=5, amount=Decimal("7.50"), account_id=account.id, status="collected",
        collected_transaction_id=tx.id,
    )
    db.add(fine)
    db.flush()
    kassier = make_current_user(tenant.id, role="kassier", features=frozenset(DEFAULT_TEST_FEATURES | {"todo_fines"}))
    item = todo_fine_routes.refund_todo_fine(fine.public_id, FineRefund(reason="Kulanz"), db=db, user=kassier)
    assert item.status == "refunded" and item.refund_reason == "Kulanz"
    db.refresh(fine)
    refund = db.get(FinanceTransaction, fine.refund_transaction_id)
    assert refund.reversal_of_id == tx.id and refund.amount == Decimal("-7.50")
    assert "Carla" in refund.description
    # Leser ohne reports.personal sieht den Namen auch in der Rückerstattung nicht
    reader = make_current_user(tenant.id, role="reader")
    listed = finance_routes.list_transactions(account.public_id, skip=0, limit=50, year=None, fiscal_year_id=None, db=db, user=reader)
    assert all("Carla" not in row.description for row in listed)


# ── 3. Vorzeitiger Abschluss ─────────────────────────────────────────────────


def test_early_close_locks_whole_year_and_storno_goes_to_next_year(db):
    tenant = make_tenant(db, "Vorzeitig")
    account = make_finance_account(db, tenant.id)
    user = _kassier(tenant.id)
    tx = _book(db, account, user, "20")
    years = ledger_routes.list_fiscal_years(db=db, user=user)
    current = next(year for year in years if year.is_current)
    assert current.can_close  # einziges Jahr, schon begonnen
    closed = ledger_routes.close_fiscal_year(current.id, db=db, user=user)
    assert closed.status == "closed" and closed.closed_early
    early = db.scalar(
        text("SELECT details_json->>'early' FROM audit_log WHERE tenant_id = :t AND action = 'fiscal_year.closed'"), {"t": tenant.id}
    )
    assert early == "true"

    # Ganzes Jahr gesperrt, auch Tage nach heute
    for on in (TODAY, current.end_date):
        with pytest.raises(HTTPException) as exc_info:
            _book(db, account, user, "1", on=on)
        assert exc_info.value.detail["code"] == "fiscal_year_closed"
    # Storno landet im nächsten (offenen) Jahr, das dafür angelegt wird
    reversal = finance_routes.reverse_transaction(tx.id, FinanceTransactionReverse(reason="Fehlbuchung"), db=db, user=user)
    assert reversal.transaction_date == current.end_date + timedelta(days=1)
    assert _year(db, tenant.id, current.end_date + timedelta(days=1)) is not None


# ── 4. Fremdwährungskonten ───────────────────────────────────────────────────


def test_foreign_currency_accounts_are_reported_separately(db):
    tenant = make_tenant(db, "Fremdwährung")
    user = _kassier(tenant.id)
    chf = make_finance_account(db, tenant.id, "Kasse")
    eur = finance_routes.create_account(FinanceAccountCreate(name="Lagerkasse Italien", currency_label="EUR"), db=db, user=user)
    eur_account = db.scalar(select(FinanceAccount).where(FinanceAccount.public_id == eur.id))
    assert eur.currency_label == "EUR"
    ledger_service.ensure_chart(db, finance_book_service.ensure_default(db, tenant.id).id)
    material = _template_account(db, tenant.id, "material")
    _book(db, chf, user, "100")
    _book(db, eur_account, user, "-30", category=material.public_id)
    _book(db, eur_account, user, "50")

    lines = db.scalars(
        select(LedgerLine).join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .join(FinanceTransaction, FinanceTransaction.id == LedgerEntry.finance_transaction_id)
        .where(FinanceTransaction.account_id == eur_account.id)
    ).all()
    assert lines and {line.currency for line in lines} == {"EUR"}

    current = next(year for year in ledger_routes.list_fiscal_years(db=db, user=user) if year.is_current)
    result = ledger_routes.ledger_balances(fiscal_year_id=current.id, db=db, user=user)
    assert result.currency == "CHF"
    assert result.income_rappen == 10000 and result.expense_rappen == 0
    assert all(row.currency == "CHF" for row in result.rows)
    assert [section.currency for section in result.foreign] == ["EUR"]
    section = result.foreign[0]
    assert section.income_rappen == 5000 and section.expense_rappen == 3000 and section.result_rappen == 2000
    assert section.total_debit_rappen == section.total_credit_rappen
    assert any(row.finance_account_name == "Lagerkasse Italien" for row in section.rows)

    # Währung eines Kontos mit Buchungen: nicht änderbar
    with pytest.raises(HTTPException) as locked:
        finance_routes.update_account(eur.id, FinanceAccountUpdate(currency_label="CHF"), db=db, user=user)
    assert locked.value.detail["code"] == "currency_locked"

    # Organisationswährung umbenennen: Fremdwährungskonto bleibt, Zeilen ziehen nach (auch im
    # abgeschlossenen Jahr: nur die Bezeichnung)
    _book(db, chf, user, "5", on=date(LAST_YEAR, 2, 1))
    _close_last_year(db, tenant)
    admin = _admin(tenant.id)
    settings_routes.update_finance_settings(settings_routes.FinanceSettingsWrite(currency="Fr."), db=db, user=admin)
    db.refresh(eur_account)
    assert eur_account.currency_label == "EUR"
    assert db.scalar(select(FinanceAccount.currency_label).where(FinanceAccount.id == chf.id)) == "Fr."
    chf_lines = db.scalars(
        select(LedgerLine.currency).join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .join(FinanceTransaction, FinanceTransaction.id == LedgerEntry.finance_transaction_id)
        .where(FinanceTransaction.account_id == chf.id)
    ).all()
    assert set(chf_lines) == {"Fr."}


def test_unbalanced_per_currency_is_rejected(db):
    tenant = make_tenant(db, "Soll Haben je Währung")
    account = make_finance_account(db, tenant.id)
    tx = _book(db, account, _kassier(tenant.id), "10")
    db.execute(text("SAVEPOINT cur"))
    with pytest.raises(DBAPIError) as exc_info:
        db.execute(
            text(
                "UPDATE ledger_line SET currency = 'EUR' WHERE id = (SELECT min(l.id) FROM ledger_line l JOIN ledger_entry e ON e.id = l.entry_id "
                "JOIN finance_transaction t ON t.id = e.finance_transaction_id WHERE t.public_id = :id)"
            ),
            {"id": tx.id},
        )
        db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    assert "ledger_entry_unbalanced" in str(exc_info.value)
    db.execute(text("ROLLBACK TO SAVEPOINT cur"))


# ── 5. Angenommene Jahre ─────────────────────────────────────────────────────


def test_assumed_years_can_be_adjusted(db):
    tenant = make_tenant(db, "Angenommen")
    account = make_finance_account(db, tenant.id)
    user = _kassier(tenant.id)
    _book(db, account, user, "1", on=date(LAST_YEAR - 1, 3, 1))
    years = ledger_routes.list_fiscal_years(db=db, user=user)
    oldest = min(years, key=lambda year: year.start_date)
    middle = next(year for year in years if year.start_date == date(LAST_YEAR, 1, 1))
    current = next(year for year in years if year.is_current)
    assert oldest.assumed and middle.assumed and not current.assumed
    assert oldest.can_edit_range and not current.can_edit_range

    # Ende des ältesten Jahres verschieben: Folgejahr zieht mit
    new_end = date(LAST_YEAR - 1, 6, 30)
    updated = ledger_routes.update_fiscal_year_range(
        oldest.id, FiscalYearRangeUpdate(start_date=oldest.start_date, end_date=new_end), db=db, user=user
    )
    assert updated.end_date == new_end
    assert _year(db, tenant.id, new_end + timedelta(days=1)) is not None

    # Beginn nach der Buchung: die fiele heraus
    with pytest.raises(HTTPException) as outside:
        ledger_routes.update_fiscal_year_range(
            oldest.id, FiscalYearRangeUpdate(start_date=date(LAST_YEAR - 1, 4, 1), end_date=new_end), db=db, user=user
        )
    assert outside.value.detail["code"] == "bookings_outside"
    # Laufendes Jahr ist nicht angenommen
    with pytest.raises(HTTPException) as not_editable:
        ledger_routes.update_fiscal_year_range(
            current.id, FiscalYearRangeUpdate(start_date=current.start_date, end_date=current.end_date), db=db, user=user
        )
    assert not_editable.value.detail["code"] == "range_not_editable"
    # Nach dem Abschluss nicht mehr
    ledger_routes.close_fiscal_year(oldest.id, db=db, user=user)
    with pytest.raises(HTTPException) as closed:
        ledger_routes.update_fiscal_year_range(
            oldest.id, FiscalYearRangeUpdate(start_date=oldest.start_date, end_date=new_end), db=db, user=user
        )
    assert closed.value.detail["code"] == "range_not_editable"
    # Ein fremdes Jahr gibt es nicht
    other = make_tenant(db, "Angenommen fremd")
    with pytest.raises(HTTPException) as foreign:
        ledger_routes.update_fiscal_year_range(
            middle.id, FiscalYearRangeUpdate(start_date=middle.start_date, end_date=middle.end_date), db=db, user=_kassier(other.id)
        )
    assert foreign.value.status_code == 404


# ── 6. Geschäftsjahre über der Buchungsliste ─────────────────────────────────


def test_summary_and_list_by_fiscal_year(db):
    tenant = make_tenant(db, "Jahres-Chips")
    account = make_finance_account(db, tenant.id)
    user = _kassier(tenant.id)
    _book(db, account, user, "10", on=date(LAST_YEAR, 3, 1))
    _book(db, account, user, "20")
    years = ledger_routes.list_fiscal_years(db=db, user=user)
    last = next(year for year in years if year.start_date == date(LAST_YEAR, 1, 1))
    summary = finance_routes.get_period_summary(account.public_id, year=None, fiscal_year_id=last.id, db=db, user=user)
    assert summary["income"] == Decimal("10") and summary["opening_balance"] == Decimal("0")
    assert last.id in {item["id"] for item in summary["fiscal_years"]}
    listed = finance_routes.list_transactions(account.public_id, skip=0, limit=50, year=None, fiscal_year_id=last.id, db=db, user=user)
    assert [row.amount for row in listed] == [Decimal("10")]
    other = make_tenant(db, "Jahres-Chips fremd")
    other_account = make_finance_account(db, other.id)
    with pytest.raises(HTTPException) as foreign:
        finance_routes.list_transactions(other_account.public_id, skip=0, limit=50, year=None, fiscal_year_id=last.id, db=db, user=_kassier(other.id))
    assert foreign.value.status_code == 404


def test_direct_currency_update_in_closed_year_is_blocked(db):
    tenant = make_tenant(db, "Währung direkt")
    account = make_finance_account(db, tenant.id)
    tx = _book(db, account, _kassier(tenant.id), "10", on=date(LAST_YEAR, 3, 1))
    _close_last_year(db, tenant)
    db.execute(text("SAVEPOINT direct"))
    with pytest.raises(DBAPIError) as exc_info:
        db.execute(
            text(
                "UPDATE ledger_line SET currency = 'XYZ' WHERE entry_id IN (SELECT e.id FROM ledger_entry e "
                "JOIN finance_transaction t ON t.id = e.finance_transaction_id WHERE t.public_id = :id)"
            ),
            {"id": tx.id},
        )
    assert "fiscal_year_closed" in str(exc_info.value)
    db.execute(text("ROLLBACK TO SAVEPOINT direct"))


def test_refund_todo_fine_of_foreign_tenant_is_404(db):
    tenant = make_tenant(db, "Pendenz fremd A")
    other = make_tenant(db, "Pendenz fremd B")
    account = make_finance_account(db, tenant.id)
    fine = TodoFine(
        tenant_id=tenant.id, participant_name_snapshot="Dora", task_snapshot="X", due_date=TODAY, completed_on=TODAY,
        days_late=1, amount=Decimal("1"), account_id=account.id, status="collected",
    )
    db.add(fine)
    db.flush()
    other_kassier = make_current_user(other.id, role="kassier", features=frozenset(DEFAULT_TEST_FEATURES | {"todo_fines"}))
    with pytest.raises(HTTPException) as exc_info:
        todo_fine_routes.refund_todo_fine(fine.public_id, FineRefund(reason="Fremd"), db=db, user=other_kassier)
    assert exc_info.value.status_code == 404


# ── 7. Bussen nur in der Organisationswährung ───────────────────────────────


def test_fines_reject_foreign_currency_accounts(db):
    from app.schemas.fines import AttendanceFineCreate, FineTariffUpdate

    tenant = make_tenant(db, "Bussen Fremdwährung")
    user = _kassier(tenant.id)
    admin = _admin(tenant.id)
    chf = make_finance_account(db, tenant.id, "Bussenkasse")
    eur = finance_routes.create_account(FinanceAccountCreate(name="Lager EUR", currency_label="EUR"), db=db, user=user)
    listed = {row.name: row.is_foreign_currency for row in finance_routes.list_accounts(db=db, user=user)}
    assert listed == {"Bussenkasse": False, "Lager EUR": True}

    with pytest.raises(HTTPException) as tariff:
        fine_routes.update_fine_tariff(FineTariffUpdate(account_id=eur.id, amount_late=Decimal("5")), db=db, user=admin)
    assert tariff.value.status_code == 422 and tariff.value.detail["code"] == "foreign_currency_account"
    fine_routes.update_fine_tariff(FineTariffUpdate(account_id=chf.public_id, amount_late=Decimal("5")), db=db, user=admin)

    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="durchgeführt")
    with pytest.raises(HTTPException) as create:
        fine_routes.create_fine(
            AttendanceFineCreate(
                protocol_id=protocol.public_id, participant_name_snapshot="Eva", fine_type="late", amount=Decimal("5"), account_id=eur.id,
            ),
            db=db, user=admin,
        )
    assert create.value.status_code == 422 and create.value.detail["code"] == "foreign_currency_account"

    # Bussen-Konto lässt sich nicht zur Fremdwährung machen
    with pytest.raises(HTTPException) as switch:
        finance_routes.update_account(chf.public_id, FinanceAccountUpdate(currency_label="USD"), db=db, user=user)
    assert switch.value.detail["code"] == "foreign_currency_account"

    # Einziehen auf ein (z. B. per Altdaten) fremdes Konto: 409
    fine = AttendanceFine(protocol_id=protocol.id, participant_name_snapshot="Fritz", fine_type="absent", amount=Decimal("3"), account_id=chf.id)
    db.add(fine)
    db.flush()
    db.execute(text("UPDATE finance_account SET currency_label = 'USD' WHERE id = :id"), {"id": chf.id})
    with pytest.raises(HTTPException) as collect:
        fine_routes.collect_fine(fine.public_id, db=db, user=admin)
    assert collect.value.status_code == 409 and collect.value.detail["code"] == "foreign_currency_account"


def test_todo_fine_rule_rejects_foreign_currency_account(db):
    from app.schemas.todo_fines import TodoFineRuleWrite

    tenant = make_tenant(db, "Regel Fremdwährung")
    eur = finance_routes.create_account(FinanceAccountCreate(name="Lager EUR", currency_label="EUR"), db=db, user=_kassier(tenant.id))
    rule_user = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"todo_fines"}))
    with pytest.raises(HTTPException) as rule:
        todo_fine_routes.create_rule(TodoFineRuleWrite(name="Regel", applies_from=TODAY, account_id=eur.id), db=db, user=rule_user)
    assert rule.value.status_code == 422 and rule.value.detail["code"] == "foreign_currency_account"
