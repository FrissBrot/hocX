"""Buchübergreifender Zahlungseingang mit automatischem Innentransfer (1.19 Finanz-Reste C2).

Geld kommt auf dem Bankkonto von Buch A an, die Rechnung liegt in Buch B. hocX bucht die Zahlung im Buch der Rechnung
(Geldkonto von B) und danach automatisch einen Innentransfer B -> A über den ganzen Zeilenbetrag.

Qualitätsregel Finanzen: Rappen genau von Hand nachgerechnet (Saldo Bank A = + Zeilenbetrag, Geldkonto B netto 0,
Rechnung bezahlt um min(Zeile, offen), Überzahlungs-Rest als Ertrag in B), Invarianten (Summe je transfer_group = 0,
genau zwei Bücher; Hauptbuch-Integrität), Hypothesis über Rechnungs- und Zahlbeträge, «Rückgängig» stellt alles wieder
her und storniert den Transfer als Paar, Ablehnung ohne halben Stand.
"""

from __future__ import annotations

import uuid
from datetime import date

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text

from app.core.swiss_date import swiss_today
from app.models.entities import BankStatementLine, FinanceTransaction, Invoice, LedgerAccount, LedgerLine
from app.repositories.finance_repository import FinanceRepository
from app.services import accounting_reports, finance_book_service, finance_transfer_service, ledger_service
from app.services import bank_statement_service as svc
from tests.bank_setup import make_open_invoice, setup_book
from tests.factories import make_finance_account

pytestmark = pytest.mark.serial

TODAY = swiss_today()


def _flush(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _balance(db, finance_account_id: int) -> int:
    """Saldo eines Geldkontos direkt aus den Hauptbuchzeilen (Soll - Haben), unabhängig vom Produktcode."""
    la = db.scalar(select(LedgerAccount.id).where(LedgerAccount.finance_account_id == finance_account_id))
    return int(db.scalar(
        select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0)).where(LedgerLine.ledger_account_id == la)
    ) or 0)


def _two_books(db, name: str):
    tenant, bank_a, book_a, admin = setup_book(db, name)
    book_b = finance_book_service.create_book(db, tenant.id, name="Lager", method="double", chart="jugendverein",
                                              currency="CHF", actor_user_id=admin.user_id)
    ledger_service.ensure_chart(db, book_b.id)
    ledger_service.apply_template(db, book_b.id, "jugendverein")
    book_b.qr_iban = "CH4431999123000889012"
    cash_b = make_finance_account(db, tenant.id, "Lagerkasse", book_id=book_b.id)
    ledger_service.money_account_id(db, cash_b.id, book_b.id)
    db.flush()
    return tenant, admin, book_a, bank_a, book_b, cash_b


def _line(db, tenant, book_a, bank_a, invoice: Invoice, amount_rappen: int) -> BankStatementLine:
    from app.models.entities import BankStatementImport

    record = BankStatementImport(tenant_id=tenant.id, book_id=book_a.id, finance_account_id=bank_a.id, format="camt053",
                                 file_sha256=f"sha-{invoice.id}-{amount_rappen}", status="matched", imported_by=None)
    db.add(record)
    db.flush()
    line = BankStatementLine(
        tenant_id=tenant.id, book_id=book_a.id, import_id=record.id, finance_account_id=bank_a.id,
        bank_ref=f"ref-{invoice.id}-{amount_rappen}", booking_date=TODAY, value_date=TODAY, amount_rappen=amount_rappen,
        currency="CHF", reference=invoice.reference, status="new",
    )
    db.add(line)
    db.flush()
    svc.rematch_import(db, record, has_invoicing=True)
    db.refresh(line)
    return line


def _groups(db, line: BankStatementLine) -> set:
    return {tx.transfer_group for tx in db.scalars(select(FinanceTransaction).where(FinanceTransaction.id.in_(line.booked_transaction_ids or [])))
            if tx.transfer_group is not None}


def test_cross_book_payment_books_invoice_in_b_and_transfers_to_bank_a(db):
    tenant, admin, book_a, bank_a, book_b, cash_b = _two_books(db, "C2 Cross")
    invoice = make_open_invoice(db, book_b, admin, amount_rappen=4995)
    line = _line(db, tenant, book_a, bank_a, invoice, 4995)
    assert line.suggestion["cross_book"] is True and line.suggestion["confidence"] == "exact"
    bank_before, cash_before = _balance(db, bank_a.id), _balance(db, cash_b.id)
    liquidity_before = accounting_reports.liquidity_total(db, tenant.id, currency="CHF", as_of=TODAY).total_rappen

    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    _flush(db)
    db.refresh(invoice)

    # Von Hand: Bank A + 49.95, Lagerkasse B 0 (Zahlung +49.95, Transfer -49.95), Rechnung bezahlt
    assert _balance(db, bank_a.id) - bank_before == 4995
    assert _balance(db, cash_b.id) - cash_before == 0
    assert invoice.status == "paid" and invoice.paid_rappen == 4995
    groups = _groups(db, line)
    assert len(groups) == 1
    legs = list(db.scalars(select(FinanceTransaction).where(FinanceTransaction.transfer_group == next(iter(groups)))))
    assert sorted((leg.book_id, int(leg.amount * 100)) for leg in legs) == sorted([(book_b.id, -4995), (book_a.id, 4995)])
    assert finance_transfer_service.transfer_consistency(db, tenant.id) == []
    assert ledger_service.verify(db, tenant.id).ok
    # Gesamtliquidität steigt genau um den Zahlungseingang
    assert accounting_reports.liquidity_total(db, tenant.id, currency="CHF", as_of=TODAY).total_rappen - liquidity_before == 4995

    # Kassenbuch-Zeile zeigt die Gegenseite (Buch B) mit Sprung
    repo = FinanceRepository()
    in_leg = next(leg for leg in legs if leg.book_id == book_a.id)
    read = repo._tx_read(db, in_leg)
    assert read.transfer_counterpart_book_id == book_b.public_id
    assert read.transfer_counterpart_book_name == "Lager"
    assert read.transfer_counterpart_id == next(leg for leg in legs if leg.book_id == book_b.id).public_id


def test_cross_book_overpayment_remainder_stays_in_invoice_book(db):
    """60.00 auf 49.95: Zahlung 49.95 + Rest 10.05 im Buch B, Transfer 60.00 nach A. Seit 1.19 Ü1 ist der Rest standardmässig
    ein Guthaben des Zahlers («Guthaben aus Rechnung …» auf Vorauszahlungen im Buch B)."""
    tenant, admin, book_a, bank_a, book_b, cash_b = _two_books(db, "C2 Over")
    invoice = make_open_invoice(db, book_b, admin, amount_rappen=4995)
    line = _line(db, tenant, book_a, bank_a, invoice, 6000)
    bank_before, cash_before = _balance(db, bank_a.id), _balance(db, cash_b.id)
    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    _flush(db)
    db.refresh(invoice)
    assert invoice.paid_rappen == 4995
    assert _balance(db, bank_a.id) - bank_before == 6000
    assert _balance(db, cash_b.id) - cash_before == 0
    rest = db.scalars(select(FinanceTransaction).where(FinanceTransaction.id.in_(line.booked_transaction_ids),
                                                       FinanceTransaction.transfer_group.is_(None),
                                                       FinanceTransaction.description.like("Guthaben aus Rechnung%"))).one()
    assert rest.book_id == book_b.id and int(rest.amount * 100) == 1005
    assert ledger_service.verify(db, tenant.id).ok


def test_cross_book_undo_restores_everything_and_reverses_transfer_as_pair(db):
    tenant, admin, book_a, bank_a, book_b, cash_b = _two_books(db, "C2 Undo")
    invoice = make_open_invoice(db, book_b, admin, amount_rappen=4995)
    line = _line(db, tenant, book_a, bank_a, invoice, 6000)
    bank_before, cash_before = _balance(db, bank_a.id), _balance(db, cash_b.id)
    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    _flush(db)
    group = next(iter(_groups(db, line)))
    svc.undo_line(db, line, actor_user_id=admin.user_id)
    _flush(db)
    db.refresh(invoice)
    assert _balance(db, bank_a.id) == bank_before and _balance(db, cash_b.id) == cash_before
    assert invoice.paid_rappen == 0 and invoice.status in ("issued", "partially_paid")
    reversals = list(db.scalars(select(FinanceTransaction).where(FinanceTransaction.transfer_group == group,
                                                                 FinanceTransaction.reversal_of_id.is_not(None))))
    assert len(reversals) == 2  # Paar-Storno mit derselben transfer_group
    assert finance_transfer_service.transfer_consistency(db, tenant.id) == []
    assert ledger_service.verify(db, tenant.id).ok
    # Erneut bestätigen geht (Zeile wieder offen)
    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    _flush(db)
    assert _balance(db, bank_a.id) - bank_before == 6000


def test_cross_book_rejected_without_partial_state_when_invoice_book_archived(db):
    tenant, admin, book_a, bank_a, book_b, cash_b = _two_books(db, "C2 Archiv")
    invoice = make_open_invoice(db, book_b, admin, amount_rappen=4995)
    line = _line(db, tenant, book_a, bank_a, invoice, 4995)
    finance_book_service.set_archived(db, tenant.id, book_b, archived=True, actor_user_id=admin.user_id)
    tx_count = db.scalar(select(func.count()).select_from(FinanceTransaction))
    with pytest.raises(svc.BankStatementError) as exc:
        svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    assert exc.value.code == "cross_book_book_archived"
    db.refresh(invoice)
    assert invoice.paid_rappen == 0
    assert db.scalar(select(func.count()).select_from(FinanceTransaction)) == tx_count  # nichts gebucht


def test_same_book_payment_unchanged_no_transfer(db):
    tenant, admin, book_a, bank_a, _book_b, _cash_b = _two_books(db, "C2 Same")
    invoice = make_open_invoice(db, book_a, admin, amount_rappen=4995)
    line = _line(db, tenant, book_a, bank_a, invoice, 4995)
    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    _flush(db)
    assert _groups(db, line) == set()


@settings(max_examples=20, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(total=st.integers(min_value=5, max_value=10**8).map(lambda v: v - v % 5), paid=st.integers(min_value=1, max_value=2 * 10**8))
def test_cross_book_property_balances_and_undo(db, total, paid):
    """Beliebige Rechnungs-/Zahlbeträge (Teil-, genaue und Überzahlung): Bank A + Zahlung, Geldkonto B netto 0,
    Rechnung bezahlt um min(Zahlung, offen), Invarianten; Rückgängig stellt alles wieder her."""
    tenant, admin, book_a, bank_a, book_b, cash_b = _two_books(db, f"C2 Prop {uuid.uuid4().hex[:8]}")
    invoice = make_open_invoice(db, book_b, admin, amount_rappen=total)
    open_rappen = invoice.total_rappen - invoice.paid_rappen
    line = _line(db, tenant, book_a, bank_a, invoice, paid)
    bank_before, cash_before = _balance(db, bank_a.id), _balance(db, cash_b.id)
    svc.confirm_line(db, line, actor_user_id=admin.user_id, override_invoice_public_id=invoice.public_id, has_invoicing=True)
    _flush(db)
    db.refresh(invoice)
    assert _balance(db, bank_a.id) - bank_before == paid
    assert _balance(db, cash_b.id) - cash_before == 0
    assert invoice.paid_rappen == min(paid, open_rappen)
    assert finance_transfer_service.transfer_consistency(db, tenant.id) == []
    assert ledger_service.verify(db, tenant.id).ok
    svc.undo_line(db, line, actor_user_id=admin.user_id)
    _flush(db)
    db.refresh(invoice)
    assert _balance(db, bank_a.id) == bank_before and _balance(db, cash_b.id) == cash_before
    assert invoice.paid_rappen == 0
    assert finance_transfer_service.transfer_consistency(db, tenant.id) == []
    assert ledger_service.verify(db, tenant.id).ok


def test_manual_transfer_reverse_refused_for_bank_line_transfer(db):
    """Die automatische Umbuchung storniert nur «Rückgängig» des Kontoauszugs (sonst bliebe die Zeile gebucht)."""
    tenant, admin, book_a, bank_a, book_b, cash_b = _two_books(db, "C2 Manual")
    invoice = make_open_invoice(db, book_b, admin, amount_rappen=4995)
    line = _line(db, tenant, book_a, bank_a, invoice, 4995)
    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    _flush(db)
    group = next(iter(_groups(db, line)))
    with pytest.raises(finance_transfer_service.TransferError) as exc:
        finance_transfer_service.reverse_transfer(db, tenant.id, actor_user_id=admin.user_id, transfer_group=group,
                                                  reason="x", today=TODAY)
    assert exc.value.code == "bank_line_transfer"
    svc.undo_line(db, line, actor_user_id=admin.user_id)  # der richtige Weg funktioniert
    _flush(db)
    assert finance_transfer_service.transfer_consistency(db, tenant.id) == []


def test_cross_book_into_cashbook_overpayment_and_undo(db):
    """Buch B als Kassenbuch: Zahlung inkl. Aufteilung nach Ertrag, Rest 10.05, Transfer 60.00; Rückgängig stellt alles
    wieder her (Neuaufteilung MW3 bleibt unberührt, die Transfer-Beine gehören nicht zur Zahlung)."""
    tenant, bank_a, book_a, admin = setup_book(db, "C2 Kassenbuch")
    book_b = finance_book_service.create_book(db, tenant.id, name="Lager", method="cashbook", chart=None, currency="CHF",
                                              actor_user_id=admin.user_id)
    ledger_service.ensure_chart(db, book_b.id)
    book_b.qr_iban = "CH4431999123000889012"
    cash_b = make_finance_account(db, tenant.id, "Lagerkasse", book_id=book_b.id)
    ledger_service.money_account_id(db, cash_b.id, book_b.id)
    db.flush()
    invoice = make_open_invoice(db, book_b, admin, amount_rappen=4995)
    line = _line(db, tenant, book_a, bank_a, invoice, 6000)
    bank_before, cash_before = _balance(db, bank_a.id), _balance(db, cash_b.id)
    svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    _flush(db)
    db.refresh(invoice)
    assert invoice.paid_rappen == 4995 and invoice.status == "paid"
    assert _balance(db, bank_a.id) - bank_before == 6000
    assert _balance(db, cash_b.id) - cash_before == 0
    # Ertrag im Kassenbuch B: Zahlung 49.95 + Rest 10.05 = 60.00 (Hand-Nachrechnung)
    income_b = db.scalar(select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0)).where(
        FinanceTransaction.book_id == book_b.id, FinanceTransaction.transfer_group.is_(None)))
    assert int(income_b) == 6000
    assert ledger_service.verify(db, tenant.id).ok
    svc.undo_line(db, line, actor_user_id=admin.user_id)
    _flush(db)
    db.refresh(invoice)
    assert invoice.paid_rappen == 0
    assert _balance(db, bank_a.id) == bank_before and _balance(db, cash_b.id) == cash_before
    income_after = db.scalar(select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0)).where(
        FinanceTransaction.book_id == book_b.id, FinanceTransaction.transfer_group.is_(None)))
    assert int(income_after) == 0
    assert finance_transfer_service.transfer_consistency(db, tenant.id) == []
    assert ledger_service.verify(db, tenant.id).ok


def test_cross_book_refused_when_bank_book_year_closed(db):
    """Valuta in einem abgeschlossenen Jahr von Buch A (Buch B offen): abgelehnt, nichts gebucht."""
    from app.models.entities import FiscalYear
    from app.services import fiscal_year_service

    tenant, admin, book_a, bank_a, book_b, cash_b = _two_books(db, "C2 Jahr")
    invoice = make_open_invoice(db, book_b, admin, amount_rappen=4995)
    line = _line(db, tenant, book_a, bank_a, invoice, 4995)
    last_year_day = date(TODAY.year - 1, 12, 15)
    fiscal_year_service.ensure_years(db, tenant.id, book_a.id, upto=TODAY, since=last_year_day)
    fiscal_year_service.ensure_years(db, tenant.id, book_b.id, upto=TODAY, since=last_year_day)
    fy = db.scalar(select(FiscalYear).where(FiscalYear.book_id == book_a.id, FiscalYear.start_date <= last_year_day,
                                            FiscalYear.end_date >= last_year_day))
    fiscal_year_service.close_year(db, tenant.id, book_a.id, fy.public_id, actor_user_id=admin.user_id, today=TODAY)
    line.value_date = line.booking_date = last_year_day
    db.flush()
    tx_count = db.scalar(select(func.count()).select_from(FinanceTransaction))
    with pytest.raises(svc.BankStatementError) as exc:
        svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    assert exc.value.code == "cross_book_fiscal_year_closed"
    assert db.scalar(select(func.count()).select_from(FinanceTransaction)) == tx_count


def test_bank_line_read_names_invoice_book_only_for_cross_book(db):
    """Design 1.19 Nr. 90 «Automatisch im Bankabgleich»: die gebuchte Zeile nennt das Buch der Rechnung (Hinweis
    «Umbuchung automatisch · Lager» und der Rückgängig-Dialog mit beiden Buchungen); gleiches Buch ohne Angabe."""
    from app.api.routes import finance_bank

    tenant, admin, book_a, bank_a, book_b, cash_b = _two_books(db, "C2 Read")
    cross = _line(db, tenant, book_a, bank_a, make_open_invoice(db, book_b, admin, amount_rappen=2400), 2400)
    same = _line(db, tenant, book_a, bank_a, make_open_invoice(db, book_a, admin, amount_rappen=800), 800)
    svc.confirm_line(db, cross, actor_user_id=admin.user_id, has_invoicing=True)
    _flush(db)
    db.refresh(cross)
    reads = finance_bank._lines_read(db, [cross, same])
    assert reads[0].status == "booked"
    assert reads[0].suggestion.cross_book is True
    assert (reads[0].suggestion.invoice_book_id, reads[0].suggestion.invoice_book_name) == (book_b.public_id, "Lager")
    assert reads[1].suggestion.cross_book is False
    assert reads[1].suggestion.invoice_book_id is None and reads[1].suggestion.invoice_book_name is None
