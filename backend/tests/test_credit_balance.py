"""Überzahlung und Guthaben (1.19 Ü1-Ü5): Wahl je Fall, Schwelle, Verrechnung, Rückzahlung über pain.001, Rückgängig.

Qualitätsregel Finanzen: Nachrechnung von Hand in Rappen direkt auf den Rohbuchungen (Geldkonto, «Vorauszahlungen»,
Debitoren, Ertrag) und mit den Prüfläufen (Debitoren, Guthaben). Eigenschaftstest über beliebige Folgen aus Überzahlung,
Verrechnung, Einnahme behalten und Rückgängig im Kassenbuch und doppelt: Summe auf «Vorauszahlungen» = offene Guthaben.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text

from app.core.swiss_date import swiss_today
from app.models.entities import (
    BankStatementLine,
    FinanceAccount,
    FinanceCreditBalance,
    FinanceTransaction,
    Invoice,
    InvoicePayment,
    LedgerAccount,
    LedgerLine,
    PaymentOrder,
    PaymentOrderLine,
)
from app.services import bank_match, credit_balance_service as cbs, invoice_integrity, invoice_service
from app.services import bank_statement_service as bank_svc
from tests.bank_setup import income_pid, setup_book
from tests.camt_fixtures import Entry, Tx, build_camt053
from tests.factories import make_app_user

pytestmark = pytest.mark.serial

TODAY = swiss_today()
DAY = TODAY.replace(day=1).isoformat()
PAYER_IBAN = "CH9300762011623852957"
_RUN = [0]
_REF = [0]


def _name(prefix: str) -> str:
    _RUN[0] += 1
    return f"Guthaben {prefix} {_RUN[0]}"


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _key(db, book_id, key):
    return db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == key))


def _ledger(db, book_id, key) -> int:
    account = _key(db, book_id, key)
    if account is None:
        return 0
    return int(db.scalar(select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0))
                         .where(LedgerLine.ledger_account_id == account)) or 0)


def _cash(db, account_id, book_id=None, key=None) -> int:
    query = select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0)).where(FinanceTransaction.account_id == account_id)
    if key is not None:
        query = query.where(FinanceTransaction.category_id == _key(db, book_id, key))
    return int(db.scalar(query) or 0)


def _member_invoice(db, book, admin, member, amount):
    inv = invoice_service.create_draft(
        db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=member.public_id,
        third_party=None, currency="CHF", message=None, event_public_id=None,
        line_inputs=[{"description": "Beitrag", "quantity": 1, "unit_rappen": amount, "income_account_id": income_pid(db, book.id)}],
    )
    invoice_service.issue_invoice(db, inv, actor_user_id=admin.user_id, issue_date=TODAY - timedelta(days=5))
    db.flush()
    db.refresh(inv)
    return inv


def _setup(db, method, prefix):
    tenant, bank, book, admin = setup_book(db, _name(f"{prefix} {method}"), method=method)
    member = make_app_user(db, email=f"mitglied-{_RUN[0]}@example.com", tenant_id=tenant.id, role_code="reader")
    _address(db, tenant.id, member)
    return tenant, bank, book, admin, member


def _address(db, tenant_id, user):
    """Adresse des Mitglieds (Rechnungs-Schnappschuss, nötig für die Rückzahlung im Zahlungsauftrag)."""
    from app.models.entities import PersonContact

    db.add(PersonContact(tenant_id=tenant_id, user_id=user.id, street="Gasse 2", zip="9400", town="Rorschach"))
    db.flush()


def _pay_by_bank(db, tenant, bank, admin, inv, amount: str, **kwargs):
    _REF[0] += 1
    data = build_camt053([Entry(acct_svcr_ref=f"R{_REF[0]}-{amount}", booking_date=DAY, value_date=DAY,
                                txs=[Tx(amount=amount, reference=inv.reference, debtor_name="Pia", debtor_iban=PAYER_IBAN)])])
    rec = bank_svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id, data=data,
                                    has_invoicing=True)
    db.flush()
    line = db.scalars(select(BankStatementLine).where(BankStatementLine.import_id == rec.id)).one()
    assert line.suggestion["reason"] == "reference_overpaid"
    bank_svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True, **kwargs)
    db.flush()
    return line


def _credits(db, tenant_id):
    return list(db.scalars(select(FinanceCreditBalance).where(FinanceCreditBalance.tenant_id == tenant_id).order_by(FinanceCreditBalance.id)))


def _clean(db, tenant_id):
    _immediate(db)
    assert invoice_integrity.check_tenant(db, tenant_id) == 0
    assert cbs.check_tenant(db, tenant_id) == 0


@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_overpayment_becomes_credit_and_offsets_next_invoice(db, method):
    """Rechnung 49.95, Bank 60.00: Zahlung 49.95, Guthaben 10.05 (Vorauszahlungen −10.05, Ertrag unverändert −49.95).
    Nächste Rechnung 30.00 desselben Mitglieds: Vorschlag, Verrechnung 10.05 -> offen 19.95, Guthaben 0, Kasse 60.00."""
    tenant, bank, book, admin, member = _setup(db, method, "Verrechnung")
    inv = _member_invoice(db, book, admin, member, 4995)
    _pay_by_bank(db, tenant, bank, admin, inv, "60.00")
    db.refresh(inv)
    assert inv.status == "paid"
    [credit] = _credits(db, tenant.id)
    assert (credit.amount_rappen, credit.status, credit.refund_iban) == (1005, "open", PAYER_IBAN)
    _immediate(db)
    assert _cash(db, bank.id) == 6000 and _cash(db, bank.id, book.id, "prepayments") == 1005
    assert _ledger(db, book.id, "prepayments") == -1005 and _ledger(db, book.id, "member_fees") == -4995
    _clean(db, tenant.id)
    nxt = _member_invoice(db, book, admin, member, 3000)
    assert cbs.open_credits_for_invoice(db, nxt) == [credit]
    rest = cbs.apply_to_invoice(db, credit, nxt, actor_user_id=admin.user_id)
    assert rest is None and credit.status == "applied"
    db.refresh(nxt)
    payment = db.get(InvoicePayment, credit.applied_payment_id)
    assert (payment.source, payment.amount_rappen) == ("credit_balance", 1005)
    assert invoice_service.open_from_columns(nxt) == 1995 and nxt.status == "partially_paid"
    _immediate(db)
    assert _cash(db, bank.id) == 6000 and _cash(db, bank.id, book.id, "prepayments") == 0
    assert _ledger(db, book.id, "prepayments") == 0
    if method == "double":
        assert _ledger(db, book.id, "receivables") == 1995
    _clean(db, tenant.id)


def test_partial_offset_keeps_rest_and_fees_first(db):
    """Guthaben 10.05, Rechnung 5.00 + Mahngebühr 2.00: Verrechnung 7.00 (zuerst 2.00 Gebühr), Rest-Guthaben 3.05."""
    tenant, bank, book, admin, member = _setup(db, "double", "Teil")
    book.reminder_fees_rappen = [200]
    inv = _member_invoice(db, book, admin, member, 4995)
    _pay_by_bank(db, tenant, bank, admin, inv, "60.00")
    [credit] = _credits(db, tenant.id)
    small = _member_invoice(db, book, admin, member, 500)
    from app.models.entities import InvoiceReminder

    reminder = InvoiceReminder(tenant_id=small.tenant_id, invoice_id=small.id, level=1, status="sent", mode="manual")
    db.add(reminder)
    db.flush()
    invoice_service.charge_reminder_fee(db, small, reminder, actor_user_id=admin.user_id)
    rest = cbs.apply_to_invoice(db, credit, small, actor_user_id=admin.user_id)
    assert rest is not None and (rest.amount_rappen, rest.status, rest.parent_id) == (305, "open", credit.id)
    payment = db.get(InvoicePayment, credit.applied_payment_id)
    assert (payment.fee_rappen, payment.amount_rappen) == (200, 500)
    db.refresh(small)
    assert small.status == "paid"
    _immediate(db)
    assert _ledger(db, book.id, "prepayments") == -305
    _clean(db, tenant.id)


@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_keep_threshold_and_keep_action(db, method):
    """Schwelle 20.00: Rest 10.05 automatisch als Spende. Ohne Schwelle Guthaben, danach «Als Einnahme behalten»."""
    tenant, bank, book, admin, member = _setup(db, method, "Schwelle")
    book.overpayment_threshold_rappen = 2000
    inv = _member_invoice(db, book, admin, member, 4995)
    _pay_by_bank(db, tenant, bank, admin, inv, "60.00")
    assert _credits(db, tenant.id) == []
    _immediate(db)
    assert _cash(db, bank.id, book.id, "donations") == 1005
    book.overpayment_threshold_rappen = 0
    other = _member_invoice(db, book, admin, member, 1000)
    _pay_by_bank(db, tenant, bank, admin, other, "12.50")
    [credit] = _credits(db, tenant.id)
    cbs.keep_as_income(db, credit, actor_user_id=admin.user_id, note="Spende")
    assert credit.status == "kept"
    _immediate(db)
    assert _cash(db, bank.id, book.id, "donations") == 1005 + 250 and _cash(db, bank.id, book.id, "prepayments") == 0
    assert _cash(db, bank.id) == 6000 + 1250
    _clean(db, tenant.id)


@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_refund_via_payment_order_and_bank_match(db, method):
    """Rückzahlung: Rest 10.05 in den Zahlungsauftrag (IBAN aus dem Auszug); die Belastung mit der EndToEndId der Zeile
    gleicht hocX ab: «Vorauszahlungen an Bank», Guthaben zurückbezahlt, Kasse 60.00 − 10.05 = 49.95."""
    tenant, bank, book, admin, member = _setup(db, method, "Rück")
    order = PaymentOrder(tenant_id=tenant.id, book_id=book.id, title="Rückzahlungen", debtor_name="Verein",
                         debtor_iban="CH5604835012345678009", currency="CHF", status="draft")
    db.add(order)
    db.flush()
    inv = _member_invoice(db, book, admin, member, 4995)
    db.execute(text("SAVEPOINT no_order"))
    with pytest.raises(bank_svc.BankStatementError) as exc:
        _pay_by_bank(db, tenant, bank, admin, inv, "60.00", overpayment="refund")
    assert exc.value.code == "refund_order_required"
    db.execute(text("ROLLBACK TO SAVEPOINT no_order"))
    db.expire_all()
    _pay_by_bank(db, tenant, bank, admin, inv, "60.00", overpayment="refund", refund_order_public_id=order.public_id)
    [credit] = _credits(db, tenant.id)
    assert credit.status == "refund_pending"
    po_line = db.get(PaymentOrderLine, credit.payment_order_line_id)
    assert (po_line.amount_rappen, po_line.creditor_iban, po_line.credit_balance_id) == (1005, PAYER_IBAN, credit.id)
    data = build_camt053([Entry(acct_svcr_ref="DEBIT1", booking_date=DAY, value_date=DAY, credit=False,
                                txs=[Tx(amount="10.05", credit=False, remittance="Rueckzahlung")])])
    rec = bank_svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id, data=data,
                                    has_invoicing=True)
    db.flush()
    line = db.scalars(select(BankStatementLine).where(BankStatementLine.import_id == rec.id)).one()
    line.end_to_end_id = f"PO{order.id}L{po_line.position}"
    line.suggestion = bank_match.match_line(db, line, has_invoicing=True)
    assert line.suggestion["type"] == "credit_refund" and line.suggestion["confidence"] == "exact"
    bank_svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    db.refresh(credit)
    assert credit.status == "refunded"
    _immediate(db)
    assert _cash(db, bank.id) == 4995 and _cash(db, bank.id, book.id, "prepayments") == 0
    _clean(db, tenant.id)
    with pytest.raises(bank_svc.BankStatementError):
        bank_svc.undo_line(db, line, actor_user_id=admin.user_id, today=TODAY)


@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_undo_of_overpaid_line(db, method):
    """Rückgängig der Zeile mit Überzahlung: offenes Guthaben fällt weg (aufgehoben), Kasse und Vorauszahlungen 0; ein
    verwendetes Guthaben verhindert das Rückgängig."""
    tenant, bank, book, admin, member = _setup(db, method, "Undo")
    inv = _member_invoice(db, book, admin, member, 4995)
    line = _pay_by_bank(db, tenant, bank, admin, inv, "60.00")
    bank_svc.undo_line(db, line, actor_user_id=admin.user_id, today=TODAY)
    [credit] = _credits(db, tenant.id)
    assert credit.status == "voided"
    _immediate(db)
    assert _cash(db, bank.id) == 0 and _cash(db, bank.id, book.id, "prepayments") == 0
    _clean(db, tenant.id)
    line2 = _pay_by_bank(db, tenant, bank, admin, inv, "61.00")
    second = _credits(db, tenant.id)[-1]
    nxt = _member_invoice(db, book, admin, member, 3000)
    cbs.apply_to_invoice(db, second, nxt, actor_user_id=admin.user_id)
    with pytest.raises(bank_svc.BankStatementError) as exc:
        bank_svc.undo_line(db, line2, actor_user_id=admin.user_id, today=TODAY)
    assert exc.value.code == "credit_credit_used"


def test_foreign_payer_and_closed_credit_rejected(db):
    tenant, bank, book, admin, member = _setup(db, "double", "Fremd")
    other = make_app_user(db, email=f"anderes-{_RUN[0]}@example.com", tenant_id=tenant.id, role_code="reader")
    _address(db, tenant.id, other)
    inv = _member_invoice(db, book, admin, member, 4995)
    _pay_by_bank(db, tenant, bank, admin, inv, "60.00")
    [credit] = _credits(db, tenant.id)
    foreign = _member_invoice(db, book, admin, other, 3000)
    with pytest.raises(cbs.CreditBalanceError) as exc:
        cbs.apply_to_invoice(db, credit, foreign, actor_user_id=admin.user_id)
    assert exc.value.code == "payer_mismatch"
    cbs.keep_as_income(db, credit, actor_user_id=admin.user_id)
    with pytest.raises(cbs.CreditBalanceError):
        cbs.keep_as_income(db, credit, actor_user_id=admin.user_id)
    _immediate(db)
    db.execute(text("SAVEPOINT g"))
    with pytest.raises(Exception):
        db.execute(text("UPDATE finance_credit_balance SET amount_rappen = 1 WHERE id = :i"), {"i": credit.id})
    db.execute(text("ROLLBACK TO SAVEPOINT g"))
    db.expire_all()


@settings(max_examples=8, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(
    st.sampled_from(["double", "cashbook"]),
    st.lists(st.tuples(st.integers(200, 5000), st.integers(1, 3000)), min_size=1, max_size=3),
    st.lists(st.sampled_from(["apply", "keep", "undo"]), max_size=4),
)
def test_property_prepayments_equal_open_credits(db, method, payments, ops):
    """Beliebige Überzahlungen (Rechnung, Rest) und Verwendungen: Kasse = alle Geldeingänge, «Vorauszahlungen» = Summe der
    offenen Guthaben (Referenz aus den Schritten), Prüfläufe ohne Fund."""
    tenant, bank, book, admin, member = _setup(db, method, "Prop")
    ref_cash = 0
    lines = []
    for total, rest in payments:
        total = total // 5 * 5
        inv = _member_invoice(db, book, admin, member, total)
        amount = total + rest
        lines.append(_pay_by_bank(db, tenant, bank, admin, inv, f"{amount // 100}.{amount % 100:02d}"))
        ref_cash += amount
    for op in ops:
        open_credits = [c for c in _credits(db, tenant.id) if c.status == "open"]
        if not open_credits:
            break
        credit = open_credits[0]
        if op == "apply":
            nxt = _member_invoice(db, book, admin, member, 1000)
            cbs.apply_to_invoice(db, credit, nxt, actor_user_id=admin.user_id)
        elif op == "keep":
            cbs.keep_as_income(db, credit, actor_user_id=admin.user_id)
        elif op == "undo" and credit.parent_id is None:
            line = next(ln for ln in lines if ln.id == credit.source_bank_line_id)
            payment_amount = line.amount_rappen
            bank_svc.undo_line(db, line, actor_user_id=admin.user_id, today=TODAY)
            ref_cash -= payment_amount
        _immediate(db)
        open_sum = sum(int(c.amount_rappen) for c in _credits(db, tenant.id) if c.status in cbs.OPEN_STATUSES)
        assert _cash(db, bank.id) == ref_cash
        assert _cash(db, bank.id, book.id, "prepayments") == open_sum
        if method == "double":
            assert _ledger(db, book.id, "prepayments") == -open_sum
        _clean(db, tenant.id)


def test_refund_line_locked_and_hidden_and_reopened_on_delete(db):
    """Rückzahlungszeile: Empfänger/IBAN/Betrag gesperrt, Adresse/IBAN des Mitglieds ohne Kontaktdaten-Recht verborgen;
    Zeile gelöscht -> Guthaben wieder offen."""
    from app.api.routes import finance_payment_orders as po_routes
    from app.services import payment_order_service

    tenant, bank, book, admin, member = _setup(db, "double", "Sperre")
    order = PaymentOrder(tenant_id=tenant.id, book_id=book.id, title="Rückzahlungen", debtor_name="Verein",
                         debtor_iban="CH5604835012345678009", currency="CHF", status="draft")
    db.add(order)
    db.flush()
    inv = _member_invoice(db, book, admin, member, 4995)
    _pay_by_bank(db, tenant, bank, admin, inv, "60.00", overpayment="refund", refund_order_public_id=order.public_id)
    [credit] = _credits(db, tenant.id)
    line = db.get(PaymentOrderLine, credit.payment_order_line_id)
    with pytest.raises(payment_order_service.PaymentOrderError) as exc:
        payment_order_service.update_line(db, order, line.public_id, object())
    assert exc.value.code == "credit_line_locked"
    read = po_routes._read(db, order, None)
    assert read.lines[0].address_hidden is True and read.lines[0].creditor_iban == ""
    assert po_routes._has_protected_lines(db, order) is True
    payment_order_service.delete_line(db, order, line.public_id)
    db.refresh(credit)
    assert credit.status == "open" and credit.payment_order_line_id is None
    _clean(db, tenant.id)


def test_credit_transactions_locked_and_threshold_suggested(db):
    """Guthaben-Buchungen sind einzeln nicht änder-/stornierbar; der Vorschlag nennt bei Rest unter der Schwelle «keep»."""
    from app.repositories.finance_repository import FinanceConflictError, FinanceRepository

    tenant, bank, book, admin, member = _setup(db, "cashbook", "Sperre-Tx")
    inv = _member_invoice(db, book, admin, member, 4995)
    _pay_by_bank(db, tenant, bank, admin, inv, "60.00")
    [credit] = _credits(db, tenant.id)
    repo = FinanceRepository()
    locks = repo._lock_reasons(db, [db.get(FinanceTransaction, credit.finance_transaction_id)])
    assert locks[credit.finance_transaction_id][0] == "credit_balance"
    book.overpayment_threshold_rappen = 2000
    other = _member_invoice(db, book, admin, member, 1000)
    line = BankStatementLine(tenant_id=tenant.id, book_id=book.id, finance_account_id=bank.id, bank_ref="x", amount_rappen=1500,
                             currency="CHF", reference=other.reference)
    suggestion = bank_match.match_line(db, line, has_invoicing=True)
    assert suggestion["reason"] == "reference_overpaid" and suggestion["overpayment_default"] == "keep"
    assert FinanceConflictError is not None
