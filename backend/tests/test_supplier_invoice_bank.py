"""Lieferantenrechnungen im Bankabgleich (1.19 GP6): Belastung aus dem pain.001 (EndToEndId) bzw. über Referenz/IBAN,
Bestätigen, Vollautomatik, Rückgängig - mit Nachrechnung von Kreditoren- und Kassenbuch-Saldo."""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from lxml import etree
from sqlalchemy import func, select, text

from app.core.swiss_date import swiss_today
from app.models.entities import BankStatementImport, BankStatementLine, FinanceAccount, FinanceTransaction, LedgerAccount, LedgerLine
from app.schemas.payment_order import PaymentOrderCreate
from app.services import bank_match, bank_statement_service, business_partner_service, payment_order_service
from app.services import supplier_invoice_integrity
from app.services import supplier_invoice_service as svc
from tests.bank_setup import setup_book

pytestmark = pytest.mark.serial

IBAN = "CH9300762011623852957"
QR_IBAN = "CH4431999123000889012"
QRR = "210000000003139471430009017"
TODAY = swiss_today()  # wie der Dienst (Schweizer Datum, nicht UTC)


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _invoice(db, book, admin, *, amount=24_000, ref="A-1", iban=IBAN, ref_type="NON", reference=None):
    partner = business_partner_service.create(db, tenant_id=book.tenant_id, kind="organization",
                                              values={"name": f"Lieferant {ref}", "postal_code": "3000", "town": "Bern", "iban": iban},
                                              roles={"supplier"}, actor=None)
    account = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == "material"))
    inv = svc.create_draft(db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=admin.user_id, data=svc.DraftInput(
        partner_public_id=partner.public_id, supplier_reference=ref, invoice_date=TODAY, due_date=TODAY + timedelta(days=10),
        iban=iban, reference_type=ref_type, reference=reference,
        lines=[{"description": "Material", "amount_rappen": amount, "expense_account_id": account.public_id}]))
    svc.capture(db, inv, actor_user_id=admin.user_id)
    return inv


def _import(db, tenant, bank, book):
    record = BankStatementImport(tenant_id=tenant.id, book_id=book.id, finance_account_id=bank.id, format="camt053",
                                 file_sha256=f"x{bank.id}{TODAY}", line_count=0, status="parsed", imported_by=None)
    db.add(record)
    db.flush()
    return record


def _line(db, record, amount, **kw):
    line = BankStatementLine(tenant_id=record.tenant_id, book_id=record.book_id, import_id=record.id,
                             finance_account_id=record.finance_account_id, bank_ref=f"r{amount}{kw}", amount_rappen=amount,
                             currency="CHF", value_date=TODAY, status="new", **kw)
    db.add(line)
    db.flush()
    line.suggestion = bank_match.match_line(db, line, has_invoicing=True)
    line.status = "suggested"
    db.flush()
    return line


def _payables(db, book_id):
    return int(db.scalar(
        select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0))
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(LedgerLine.book_id == book_id, LedgerAccount.template_key == "payables")) or 0)


def _cash(db, account_id):
    return int(db.scalar(select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0))
                         .where(FinanceTransaction.account_id == account_id)) or 0)


def test_e2e_from_pain001_matches_exact_and_undo(db):
    tenant, bank, book, admin = setup_book(db, "GP6 Bank E2E")
    inv = _invoice(db, book, admin)
    order = payment_order_service.create_order(
        db, tenant.id, book.id, PaymentOrderCreate(title="Dez", debtor_name="Verein", debtor_iban=IBAN, lines=[]), actor_user_id=admin.user_id)
    svc.take_into_order(db, order, [inv], can_see_private=True)
    _name, xml = payment_order_service.build_export(db, order)
    e2e = etree.fromstring(xml).findtext(".//{*}EndToEndId")
    assert e2e == f"PO{order.id}L1"
    record = _import(db, tenant, bank, book)
    line = _line(db, record, -24_000, end_to_end_id=e2e, counterparty_iban=IBAN)
    assert line.suggestion["type"] == "supplier_payment" and line.suggestion["confidence"] == "exact"
    assert bank_match.confidence_bucket(line.suggestion) == "clear"
    assert bank_statement_service.auto_book_exact(db, record, actor_user_id=admin.user_id) == 1
    _immediate(db)
    db.refresh(inv)
    assert inv.status == "paid" and _payables(db, book.id) == 0 and _cash(db, bank.id) == -24_000
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
    # zweite Belastung mit derselben EndToEndId: Doppelzahlung, nicht automatisch
    again = _line(db, record, -24_000, end_to_end_id=e2e)
    assert again.suggestion["reason"] == "supplier_double" and again.suggestion["confidence"] == "unclear"
    bank_statement_service.undo_line(db, line, actor_user_id=admin.user_id, today=TODAY)
    _immediate(db)
    db.refresh(inv)
    assert inv.status == "open" and _payables(db, book.id) == -24_000 and _cash(db, bank.id) == 0
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0


def test_reference_and_iban_rules(db):
    tenant, bank, book, admin = setup_book(db, "GP6 Bank Ref")
    qrr_inv = _invoice(db, book, admin, amount=5_000, ref="Q", iban=QR_IBAN, ref_type="QRR", reference=QRR)
    iban_inv = _invoice(db, book, admin, amount=7_000, ref="I", iban="CH5604835012345678009")
    record = _import(db, tenant, bank, book)
    by_ref = _line(db, record, -5_000, reference=QRR)
    assert by_ref.suggestion["reason"] == "supplier_reference" and by_ref.suggestion["confidence"] == "exact"
    partial = _line(db, record, -4_000, reference=QRR)
    assert partial.suggestion["reason"] == "supplier_amount_differs"
    by_iban = _line(db, record, -7_000, counterparty_iban="CH5604835012345678009")
    assert by_iban.suggestion["reason"] == "supplier_iban_amount" and by_iban.suggestion["confidence"] == "probable"
    # Gutschrift wird nie gegen eine Lieferantenrechnung abgeglichen
    credit = _line(db, record, 7_000, counterparty_iban="CH5604835012345678009")
    assert credit.suggestion["type"] != "supplier_payment"
    # Teilbelastung bestätigen -> teilbezahlt; mehr als offen abgelehnt
    bank_statement_service.confirm_line(db, partial, actor_user_id=admin.user_id, has_invoicing=True)
    db.refresh(qrr_inv)
    assert qrr_inv.status == "partially_paid" and qrr_inv.paid_rappen == 4_000
    too_much = _line(db, record, -9_000)
    with pytest.raises(bank_statement_service.BankStatementError) as exc:
        bank_statement_service.confirm_line(db, too_much, actor_user_id=admin.user_id, has_invoicing=True,
                                            override_supplier_invoice_public_id=iban_inv.public_id)
    assert exc.value.code == "supplier_amount_exceeds_open"
    _immediate(db)
    assert _payables(db, book.id) == -(5_000 + 7_000 - 4_000)
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0


def test_other_tenant_e2e_never_matches(db):
    tenant_a, bank_a, book_a, admin_a = setup_book(db, "GP6 Bank A")
    tenant_b, bank_b, book_b, _admin_b = setup_book(db, "GP6 Bank B")
    inv = _invoice(db, book_a, admin_a, amount=1_000)
    order = payment_order_service.create_order(
        db, tenant_a.id, book_a.id, PaymentOrderCreate(title="A", debtor_name="V", debtor_iban=IBAN, lines=[]), actor_user_id=admin_a.user_id)
    svc.take_into_order(db, order, [inv], can_see_private=True)
    record = _import(db, tenant_b, bank_b, book_b)
    line = _line(db, record, -1_000, end_to_end_id=f"PO{order.id}L1", counterparty_iban=IBAN)
    assert line.suggestion["type"] != "supplier_payment"
    _ = db.get(FinanceAccount, bank_a.id)
