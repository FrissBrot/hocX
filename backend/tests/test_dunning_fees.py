"""Mahngebühren (1.19 M2): Belastung beim Versand, OR 85 (Zahlung tilgt zuerst Gebühren), Erlass, Storno, Rückgängig,
Bankabgleich, Methodenwechsel Kassenbuch → doppelt, Mahnschreiben.

Qualitätsregel Finanzen: jede Zahl unabhängig nachgerechnet - direkt auf den Rohbuchungen (``ledger_line`` je Konto,
``finance_transaction`` je Geldkonto) gegen eine Referenz in ganzen Rappen, die nur aus den Schritten des Tests entsteht
(Gebühren zuerst, Rest auf die Rechnung). Eigenschaftstest (Hypothesis) über beliebige Folgen von Gebühr, Teilzahlung,
Gutschrift, Rückgängig, Erlass und Storno vor und nach der Umstellung, mit Rundung des Zahlbetrags.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance_accounting as accounting_routes
from app.core.swiss_date import swiss_today
from app.documents import reminder_pdf
from app.models.entities import (
    BankStatementLine,
    FinanceAccount,
    FinanceTransaction,
    InvoiceFee,
    InvoicePayment,
    InvoiceReminder,
    LedgerAccount,
    LedgerLine,
)
from app.schemas.accounting import AccountingSettingsWrite
from app.services import bank_match, invoice_integrity, invoice_math, invoice_reminder_service, invoice_service, invoice_vat_service
from app.services import bank_statement_service as bank_svc
from tests.bank_setup import income_pid, make_open_invoice, setup_book
from tests.camt_fixtures import Entry, Tx, build_camt053

pytestmark = pytest.mark.serial

TODAY = swiss_today()
_RUN = [0]


def _name(prefix: str) -> str:
    _RUN[0] += 1
    return f"Mahngebühr {prefix} {_RUN[0]}"


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _key_id(db, book_id, key):
    return db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == key))


def _ledger(db, book_id, key) -> int:
    account = _key_id(db, book_id, key)
    if account is None:
        return 0
    return int(db.scalar(select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0))
                         .where(LedgerLine.ledger_account_id == account)) or 0)


def _income_total(db, book_id) -> int:
    return int(db.scalar(
        select(func.coalesce(func.sum(LedgerLine.credit_rappen - LedgerLine.debit_rappen), 0))
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(LedgerLine.book_id == book_id, LedgerAccount.kind == "income")
    ) or 0)


def _balanced(db, book_id):
    rows = db.execute(select(LedgerLine.entry_id, func.sum(LedgerLine.debit_rappen), func.sum(LedgerLine.credit_rappen))
                      .where(LedgerLine.book_id == book_id).group_by(LedgerLine.entry_id)).all()
    assert all(int(d) == int(c) for _e, d, c in rows)


def _cash(db, account_id, category_key: str | None = None, book_id: int | None = None) -> int:
    query = select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0)).where(FinanceTransaction.account_id == account_id)
    if category_key is not None:
        query = query.where(FinanceTransaction.category_id == _key_id(db, book_id, category_key))
    return int(db.scalar(query) or 0)


def _switch(db, admin):
    numbers = {
        item.account_id: item.suggested_number
        for item in accounting_routes.get_accounting_settings(chart="jugendverein", db=db, user=admin).money_accounts
    }
    accounting_routes.put_accounting_settings(
        AccountingSettingsWrite(enabled=True, chart="jugendverein", money_account_numbers=numbers), db=db, user=admin
    )


def _fees(book, fees):
    book.reminder_fees_rappen = list(fees)


def _remind(db, inv, level, admin=None):
    """Mahnung der Stufe ``level`` als versendet anlegen und ihre Gebühr belasten (wie der Versand)."""
    reminder = InvoiceReminder(tenant_id=inv.tenant_id, invoice_id=inv.id, level=level, status="sent", mode="manual",
                               sent_at=datetime.now(invoice_reminder_service.TZ), due_on=TODAY + timedelta(days=10))
    db.add(reminder)
    db.flush()
    invoice_service.charge_reminder_fee(db, inv, reminder, actor_user_id=admin.user_id if admin else None)
    db.flush()
    return reminder


def _pay(db, inv, bank, admin, amount):
    return invoice_service.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=amount, paid_on=TODAY,
                                       finance_account_public_id=db.get(FinanceAccount, bank.id).public_id)


def _undo(db, payment, inv, admin):
    """Wie der Bankabgleich: alle Buchungen der Zahlung spiegeln, dann die Gegen-Zahlung."""
    mirrors = []
    for tx_id in payment.booking_ids:
        tx = db.get(FinanceTransaction, tx_id)
        mirror = FinanceTransaction(account_id=tx.account_id, book_id=tx.book_id, amount=-tx.amount, description=tx.description,
                                    transaction_date=TODAY, category_id=tx.category_id, event_id=tx.event_id,
                                    project_id=tx.project_id, reversal_of_id=tx.id, reversal_reason="Storno Bankabgleich")
        db.add(mirror)
        db.flush()
        mirrors.append(mirror.id)
    own = set(payment.transaction_ids or [])
    return invoice_service.reverse_payment(
        db, payment, inv, reverse_on=TODAY, actor_user_id=admin.user_id, note="Storno",
        reversal_tx_ids=[m for m, t in zip(mirrors, payment.booking_ids) if t in own], mirror_tx_ids=mirrors,
    )


def _camt(amount: str, reference: str) -> bytes:
    day = TODAY.replace(day=1).isoformat()
    return build_camt053([Entry(acct_svcr_ref="REF-0", booking_date=day, value_date=day, txs=[Tx(amount=amount, reference=reference)])])


# --- Rechenkern ----------------------------------------------------------------------------------------------------


def test_allocate_payment_by_hand():
    # offen 50.00 + Gebühr 10.00: 30.00 -> 10.00 Gebühr, 20.00 Rechnung; 5.00 -> nur Gebühr; 60.00 -> alles
    assert invoice_math.allocate_payment(3000, 1000, 5000) == (1000, 2000)
    assert invoice_math.allocate_payment(500, 1000, 5000) == (500, 0)
    assert invoice_math.allocate_payment(6000, 1000, 5000) == (1000, 5000)
    assert invoice_math.allocate_payment(4000, 0, 5000) == (0, 4000)
    with pytest.raises(ValueError):
        invoice_math.allocate_payment(6001, 1000, 5000)
    with pytest.raises(ValueError):
        invoice_math.allocate_payment(0, 1000, 5000)
    with pytest.raises(TypeError):
        invoice_math.allocate_payment(10.0, 0, 5000)  # type: ignore[arg-type]


@given(st.integers(0, 100_000), st.integers(0, 10_000_000), st.data())
def test_allocate_payment_property(fees_open, principal_open, data):
    """Unabhängige Referenz: Gebühren zuerst bis zu ihrem offenen Betrag, der Rest auf die Rechnung; Summe exakt."""
    total = fees_open + principal_open
    if total == 0:
        return
    amount = data.draw(st.integers(1, total))
    fee, principal = invoice_math.allocate_payment(amount, fees_open, principal_open)
    expected_fee = fees_open if amount >= fees_open else amount
    assert (fee, principal) == (expected_fee, amount - expected_fee)
    assert 0 <= fee <= fees_open and 0 <= principal <= principal_open and fee + principal == amount


def test_stage_fee():
    assert invoice_math.stage_fee_rappen([], 1) == 0
    assert invoice_math.stage_fee_rappen([0, 1000], 2) == 1000
    assert invoice_math.stage_fee_rappen([0, 1000], 3) == 0
    with pytest.raises(ValueError):
        invoice_math.stage_fee_rappen([100_001], 1)


# --- Nachrechnung von Hand -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_fees_or85_by_hand(db, method):
    """Rechnung 49.95, Gebühren Stufe 2 = 10.00, Stufe 3 = 20.00. Von Hand:
    Stufe 1: keine Gebühr, offen 49.95. Stufe 2: offen 59.95. Zahlung 30.00 = 10.00 Gebühr + 20.00 Rechnung, offen 29.95.
    Stufe 3: offen 49.95. Zahlung 49.95 = 20.00 Gebühr + 29.95 Rechnung -> bezahlt. Bank 79.95, Ertrag Beitrag 49.95,
    Mahngebühren 30.00; doppelt Debitoren 0."""
    tenant, bank, book, admin = setup_book(db, _name(f"Hand {method}"), method=method)
    _fees(book, [0, 1000, 2000])
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=40)
    _immediate(db)
    assert _remind(db, inv, 1, admin) is not None and inv.fees_rappen == 0
    assert invoice_service.fees_of(db, inv.id) == []
    _remind(db, inv, 2, admin)
    assert (inv.fees_rappen, inv.fees_paid_rappen, invoice_service.open_from_columns(inv)) == (1000, 0, 5995)
    assert invoice_service.open_total_rappen(db, inv) == 5995 and inv.status == "issued"
    payment, _ = _pay(db, inv, bank, admin, 3000)
    assert (payment.fee_rappen, payment.amount_rappen) == (1000, 2000)
    assert inv.status == "partially_paid" and invoice_service.open_from_columns(inv) == 2995
    _remind(db, inv, 3, admin)
    assert invoice_service.open_total_rappen(db, inv) == 4995
    second, _ = _pay(db, inv, bank, admin, 4995)
    assert (second.fee_rappen, second.amount_rappen) == (2000, 2995)
    assert inv.status == "paid" and invoice_service.open_from_columns(inv) == 0
    assert (inv.paid_rappen, inv.fees_rappen, inv.fees_paid_rappen) == (4995, 3000, 3000)
    _immediate(db)
    assert _cash(db, bank.id) == 7995
    if method == "double":
        assert _ledger(db, book.id, "receivables") == 0
        assert _ledger(db, book.id, "dunning_fees") == -3000 and _ledger(db, book.id, "member_fees") == -4995
        _balanced(db, book.id)
    else:
        assert _cash(db, bank.id, "dunning_fees", book.id) == 3000 and _cash(db, bank.id, "member_fees", book.id) == 4995
        assert _ledger(db, book.id, "receivables") == 0
    fee_account = db.get(LedgerAccount, _key_id(db, book.id, "dunning_fees"))
    assert (fee_account.kind, fee_account.is_system, fee_account.number) == ("income", True, "485")
    assert invoice_integrity.check_tenant(db, tenant.id) == 0


def test_manual_overpayment_beyond_fees_rejected(db):
    tenant, bank, book, admin = setup_book(db, _name("Über"), method="double")
    _fees(book, [500])
    inv = make_open_invoice(db, book, admin, amount_rappen=2000, overdue_days=40)
    _remind(db, inv, 1, admin)
    with pytest.raises(invoice_service.InvoiceError) as exc:
        _pay(db, inv, bank, admin, 2501)
    assert exc.value.code == "amount_exceeds_open"
    _pay(db, inv, bank, admin, 2500)
    assert inv.status == "paid"


def test_fee_only_once_per_reminder_and_none_on_paid(db):
    tenant, bank, book, admin = setup_book(db, _name("Einmal"), method="double")
    _fees(book, [700])
    inv = make_open_invoice(db, book, admin, amount_rappen=3000, overdue_days=40)
    reminder = _remind(db, inv, 1, admin)
    assert invoice_service.charge_reminder_fee(db, inv, reminder, actor_user_id=admin.user_id) is None
    assert inv.fees_rappen == 700
    db.execute(text("SAVEPOINT dup"))
    with pytest.raises(DBAPIError):
        db.execute(text(
            "INSERT INTO invoice_fee (tenant_id, invoice_id, reminder_id, kind, amount_rappen, fee_on, ledger_account_id) "
            "VALUES (:t, :i, :r, 'charge', 700, (now() AT TIME ZONE 'Europe/Zurich')::date, :a)"),
            {"t": inv.tenant_id, "i": inv.id, "r": reminder.id, "a": _key_id(db, book.id, "dunning_fees")})
    db.execute(text("ROLLBACK TO SAVEPOINT dup"))
    db.expire_all()
    # bezahlte Rechnung: keine Gebühr mehr
    _pay(db, inv, bank, admin, 3700)
    assert inv.status == "paid"
    late = InvoiceReminder(tenant_id=inv.tenant_id, invoice_id=inv.id, level=2, status="sent", mode="manual")
    db.add(late)
    db.flush()
    assert invoice_service.charge_reminder_fee(db, inv, late, actor_user_id=admin.user_id) is None


def test_fee_rows_immutable_and_account_checked(db):
    tenant, bank, book, admin = setup_book(db, _name("Fest"), method="cashbook")
    _fees(book, [700])
    inv = make_open_invoice(db, book, admin, amount_rappen=3000, overdue_days=40)
    _remind(db, inv, 1, admin)
    fee = invoice_service.fees_of(db, inv.id)[0]
    _immediate(db)
    db.execute(text("SAVEPOINT upd"))
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE invoice_fee SET amount_rappen = 1 WHERE id = :i"), {"i": fee.id})
    db.execute(text("ROLLBACK TO SAVEPOINT upd"))
    db.execute(text("SAVEPOINT acc"))
    with pytest.raises(DBAPIError):
        db.execute(text(
            "INSERT INTO invoice_fee (tenant_id, invoice_id, kind, amount_rappen, fee_on, ledger_account_id) "
            "VALUES (:t, :i, 'charge', 100, (now() AT TIME ZONE 'Europe/Zurich')::date, :a)"), {"t": inv.tenant_id, "i": inv.id, "a": _key_id(db, book.id, "member_fees")})
    db.execute(text("ROLLBACK TO SAVEPOINT acc"))
    payment, _ = _pay(db, inv, bank, admin, 1000)
    db.execute(text("SAVEPOINT pay"))
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE invoice_payment SET fee_rappen = 0 WHERE id = :i"), {"i": payment.id})
    db.execute(text("ROLLBACK TO SAVEPOINT pay"))
    db.expire_all()


@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_waive_and_cancel(db, method):
    tenant, bank, book, admin = setup_book(db, _name(f"Erlass {method}"), method=method)
    _fees(book, [1000, 1500])
    inv = make_open_invoice(db, book, admin, amount_rappen=4000, overdue_days=40)
    _remind(db, inv, 1, admin)
    _pay(db, inv, bank, admin, 400)  # nur Gebühr
    assert inv.status == "partially_paid" and inv.fees_paid_rappen == 400
    with pytest.raises(invoice_service.InvoiceError):
        invoice_service.waive_fees(db, inv, actor_user_id=admin.user_id, reason=" ")
    waiver = invoice_service.waive_fees(db, inv, actor_user_id=admin.user_id, reason="Härtefall")
    assert waiver.amount_rappen == -600 and (inv.fees_rappen, inv.fees_paid_rappen) == (400, 400)
    assert invoice_service.open_from_columns(inv) == 4000
    with pytest.raises(invoice_service.InvoiceError) as exc:
        invoice_service.waive_fees(db, inv, actor_user_id=admin.user_id, reason="nochmals")
    assert exc.value.code == "no_open_fees"
    _immediate(db)
    if method == "double":
        assert _ledger(db, book.id, "receivables") == 4000 and _ledger(db, book.id, "dunning_fees") == -400
    assert _cash(db, bank.id) == 400
    # Storno mit bezahlter Gebühr nicht möglich (teilbezahlt: nur Gutschrift)
    with pytest.raises(invoice_service.InvoiceError) as exc:
        invoice_service.cancel_invoice(db, inv, actor_user_id=admin.user_id, reason="falsch")
    assert exc.value.code == "not_cancellable"
    # zweite Rechnung: Gebühr offen, kein Geld -> Storno erlässt die Gebühr mit
    other = make_open_invoice(db, book, admin, amount_rappen=2500, overdue_days=40)
    _remind(db, other, 1, admin)
    invoice_service.cancel_invoice(db, other, actor_user_id=admin.user_id, reason="doppelt erfasst")
    assert other.status == "cancelled" and other.fees_rappen == 0
    _immediate(db)
    if method == "double":
        assert _ledger(db, book.id, "receivables") == 4000 and _ledger(db, book.id, "dunning_fees") == -400
        _balanced(db, book.id)
    assert invoice_integrity.check_tenant(db, tenant.id) == 0


def test_credit_with_open_fee_keeps_invoice_open_until_waived(db):
    tenant, bank, book, admin = setup_book(db, _name("Gutschrift"), method="double")
    _fees(book, [500])
    inv = make_open_invoice(db, book, admin, amount_rappen=3000, overdue_days=40)
    _remind(db, inv, 1, admin)
    with pytest.raises(invoice_service.InvoiceError) as exc:
        invoice_service.credit_invoice(db, inv, actor_user_id=admin.user_id, amount_rappen=3001, reason="zu viel")
    assert exc.value.code == "credit_too_large"  # Gutschrift nur auf die Rechnung, nie auf Gebühren
    invoice_service.credit_invoice(db, inv, actor_user_id=admin.user_id, amount_rappen=3000, reason="Austritt")
    assert inv.status == "partially_paid" and invoice_service.open_from_columns(inv) == 500
    invoice_service.waive_fees(db, inv, actor_user_id=admin.user_id, reason="Austritt")
    assert inv.status == "credited" and invoice_service.open_from_columns(inv) == 0
    _immediate(db)
    assert _ledger(db, book.id, "receivables") == 0 and _ledger(db, book.id, "dunning_fees") == 0
    assert invoice_integrity.check_tenant(db, tenant.id) == 0


@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_bank_payment_without_fee_and_undo(db, method):
    """Bank zahlt den Rechnungsbetrag 49.95 ohne die Gebühr 10.00: Vorschlag «ohne Mahngebühr» (zu prüfen); bestätigt
    tilgt er zuerst die Gebühr (10.00) und 39.95 der Rechnung, offen 10.00. Rückgängig: wieder 59.95 offen."""
    tenant, bank, book, admin = setup_book(db, _name(f"Bank {method}"), method=method)
    _fees(book, [1000])
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=40)
    _remind(db, inv, 1, admin)
    rec = bank_svc.import_statement(db, tenant_id=tenant.id, finance_account=bank, actor_user_id=admin.user_id,
                                    data=_camt("49.95", inv.reference), has_invoicing=True)
    db.flush()
    line = db.scalars(select(BankStatementLine).where(BankStatementLine.import_id == rec.id)).one()
    assert line.suggestion["reason"] == "reference_without_fees" and line.suggestion["open_rappen"] == 5995
    assert bank_match.confidence_bucket(line.suggestion) == "review"
    bank_svc.confirm_line(db, line, actor_user_id=admin.user_id, has_invoicing=True)
    db.flush(); db.refresh(inv)
    payment = db.get(InvoicePayment, line.invoice_payment_id)
    assert (payment.fee_rappen, payment.amount_rappen) == (1000, 3995)
    assert inv.status == "partially_paid" and invoice_service.open_from_columns(inv) == 1000
    _immediate(db)
    assert _cash(db, bank.id) == 4995
    assert invoice_integrity.check_tenant(db, tenant.id) == 0
    bank_svc.undo_line(db, line, actor_user_id=admin.user_id, today=TODAY)
    db.flush(); db.refresh(inv)
    assert inv.status == "issued" and invoice_service.open_from_columns(inv) == 5995 and inv.fees_paid_rappen == 0
    _immediate(db)
    assert _cash(db, bank.id) == 0
    if method == "double":
        assert _ledger(db, book.id, "receivables") == 5995 and _ledger(db, book.id, "dunning_fees") == -1000
        _balanced(db, book.id)
    else:
        assert _cash(db, bank.id, "dunning_fees", book.id) == 0
    assert invoice_integrity.check_tenant(db, tenant.id) == 0
    # nach «Rückgängig» wieder derselbe Vorschlag (Rechnungsbetrag ohne Gebühr)
    again = bank_match.match_line(db, line, has_invoicing=True)
    assert again["reason"] == "reference_without_fees" and again["open_rappen"] == 5995


def test_bank_exact_with_fee(db):
    tenant, bank, book, admin = setup_book(db, _name("Exakt"), method="double")
    _fees(book, [1000])
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=40)
    _remind(db, inv, 1, admin)
    line = BankStatementLine(tenant_id=tenant.id, book_id=book.id, finance_account_id=bank.id, bank_ref="x", amount_rappen=5995,
                             currency="CHF", reference=inv.reference)
    s = bank_match.match_line(db, line, has_invoicing=True)
    assert s["confidence"] == "exact" and s["open_rappen"] == 5995


def test_switch_cashbook_to_double_opens_open_fees(db):
    """Kassenbuch: Rechnung 49.95, Gebühr 10.00, Zahlung 5.00 (nur Gebühr). Umstellung: Debitoren = 49.95 + 5.00 offene
    Gebühr = 54.95; Mahngebühren = −10.00 (5.00 schon Einnahme im Kassenbuch + 5.00 eröffnet)."""
    tenant, bank, book, admin = setup_book(db, _name("Umstellung"), method="cashbook")
    _fees(book, [1000])
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=40)
    _remind(db, inv, 1, admin)
    _pay(db, inv, bank, admin, 500)
    _immediate(db)
    _switch(db, admin)
    db.refresh(inv)
    _immediate(db)
    assert _ledger(db, book.id, "receivables") == 5495
    assert _ledger(db, book.id, "dunning_fees") == -1000 and _ledger(db, book.id, "member_fees") == -4995
    _balanced(db, book.id)
    assert invoice_integrity.check_tenant(db, tenant.id) == 0
    _pay(db, inv, bank, admin, 5495)
    assert inv.status == "paid"
    _immediate(db)
    assert _ledger(db, book.id, "receivables") == 0 and _cash(db, bank.id) == 5995
    assert invoice_integrity.check_tenant(db, tenant.id) == 0


def test_integrity_detects_manipulated_fee_columns(db):
    tenant, bank, book, admin = setup_book(db, _name("Prüf"), method="double")
    _fees(book, [1000])
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=40)
    _remind(db, inv, 1, admin)
    _immediate(db)
    assert invoice_integrity.check_tenant(db, tenant.id) == 0
    db.execute(text("UPDATE invoice SET fees_rappen = 500 WHERE id = :i"), {"i": inv.id})
    db.expire_all()
    assert invoice_integrity.check_tenant(db, tenant.id) == 1


def test_reminder_letter_shows_fee_and_open_rest(db):
    """Vorschlag Stufe 2 (Gebühr 10.00 noch nicht belastet): Brief nennt Rechnung 49.95, Mahngebühren 10.00, offen 59.95 und
    der QR-Teil den gleichen Betrag; nach «per Post versendet» ist die Gebühr belastet und der Brief unverändert."""
    tenant, bank, book, admin = setup_book(db, _name("Brief"), method="double")
    _fees(book, [0, 1000])
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=40)
    _remind(db, inv, 1, admin)
    proposed = InvoiceReminder(tenant_id=inv.tenant_id, invoice_id=inv.id, level=2, status="proposed", mode="manual")
    db.add(proposed)
    db.flush()
    data = reminder_pdf.build_data(db, proposed, inv)
    texts = [line["description"] for line in data["letter"]["lines"]]
    assert "Mahngebühren" in texts and data["amount"] == reminder_pdf.invoice_pdf._amount_display(5995)
    invoice_reminder_service.mark_sent_by_post(db, tenant_id=tenant.id, reminder_public_id=proposed.public_id,
                                               actor_user_id=admin.user_id)
    db.refresh(inv)
    assert inv.fees_rappen == 1000
    after = reminder_pdf.build_data(db, proposed, inv)
    assert after["amount"] == data["amount"] and after["letter"]["lines"] == data["letter"]["lines"]


def test_auto_scan_charges_fee(db):
    tenant, bank, book, admin = setup_book(db, _name("Auto"), method="double")
    _fees(book, [800])
    book.reminder_mode = "auto"
    inv = make_open_invoice(db, book, admin, amount_rappen=2000, overdue_days=15)
    db.flush()
    invoice_reminder_service.scan(db, now=datetime.now(invoice_reminder_service.TZ).replace(hour=7))
    db.refresh(inv)
    assert inv.fees_rappen == 800 and invoice_service.open_from_columns(inv) == 2800
    reminder = db.scalar(select(InvoiceReminder).where(InvoiceReminder.invoice_id == inv.id))
    assert reminder.status == "sent"
    assert db.scalar(select(InvoiceFee.reminder_id).where(InvoiceFee.invoice_id == inv.id)) == reminder.id


# --- Eigenschaftstest ------------------------------------------------------------------------------------------------


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(
    st.lists(st.integers(100, 20_000), min_size=1, max_size=2),
    st.lists(st.integers(0, 600).map(lambda x: x * 5), min_size=3, max_size=3),
    st.lists(st.sampled_from(["fee", "pay", "pay_all", "credit", "undo", "waive", "write_off", "unwrite"]), max_size=7),
    st.lists(st.sampled_from(["fee", "pay", "pay_all", "credit", "undo", "waive", "cancel", "write_off", "unwrite"]), max_size=7),
    st.sampled_from(["cashbook", "double", "switch"]),
)
def test_property_any_sequence(db, amounts, stage_fees, before_ops, after_ops, mode):
    """Beliebige Folgen (auch ohne Gebühr, mit Rundung des Zahlbetrags): nach jedem Schritt stimmen Gebührenanteil jeder
    Zahlung (Referenz: Gebühren zuerst), offener Betrag, Kasse = Geld, Debitoren = offen, Mahngebühren = −(belastet −
    erlassen), Ertrag = Total − Gutschriften + Gebühren, Soll = Haben, und der Prüflauf findet nichts."""
    keys = ["member_fees", "donations"]
    tenant, bank, book, admin = setup_book(db, _name("Prop"), method="double" if mode == "double" else "cashbook")
    _fees(book, stage_fees)
    inv = invoice_service.create_draft(
        db, tenant_id=book.tenant_id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
        third_party={"name": "Pia Muster", "postal_code": "9400", "town": "Rorschach", "country": "CH"},
        currency="CHF", message=None, event_public_id=None,
        line_inputs=[{"description": f"P{i}", "quantity": 1, "unit_rappen": a, "income_account_id": income_pid(db, book.id, keys[i])}
                     for i, a in enumerate(amounts)],
    )
    invoice_service.issue_invoice(db, inv, actor_user_id=admin.user_id, issue_date=TODAY - timedelta(days=5))
    total = int(inv.total_rappen)
    ref = {"paid": 0, "credited": 0, "fees": 0, "fees_paid": 0, "level": 0, "payments": [], "cancelled": False,
           "written": None}  # Ausbuchung (1.19 M7): (Rechnungsanteil, Gebühren)

    def principal_open():
        return total - ref["paid"] - ref["credited"]

    def open_now():
        if ref["cancelled"] or ref["written"] is not None:
            return 0
        return principal_open() + ref["fees"] - ref["fees_paid"]

    def run(op):
        if ref["cancelled"]:
            return
        is_open = inv.status in ("issued", "partially_paid")
        if op == "fee" and is_open and ref["level"] < 3:
            ref["level"] += 1
            _remind(db, inv, ref["level"], admin)
            ref["fees"] += stage_fees[ref["level"] - 1]
        elif op in ("pay", "pay_all") and open_now() > 0:
            amount = open_now() if op == "pay_all" else max(open_now() // 2, 1)
            fee_part = min(amount, ref["fees"] - ref["fees_paid"])
            payment, _ = _pay(db, inv, bank, admin, amount)
            assert (payment.fee_rappen, payment.amount_rappen) == (fee_part, amount - fee_part)
            ref["payments"].append(payment)
            ref["paid"] += amount - fee_part
            ref["fees_paid"] += fee_part
        elif op == "credit" and principal_open() > 0 and is_open:
            amount = max(principal_open() // 3, 1)
            invoice_service.credit_invoice(db, inv, actor_user_id=admin.user_id, amount_rappen=amount, reason="r")
            ref["credited"] += amount
        elif op == "write_off" and is_open and ref["level"] >= 2 and open_now() > 0:
            row = invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="uneinbringlich")
            assert (row.amount_rappen, row.fee_rappen) == (principal_open(), ref["fees"] - ref["fees_paid"])
            ref["written"] = (principal_open(), ref["fees"] - ref["fees_paid"])
        elif op == "unwrite" and ref["written"] is not None:
            invoice_service.reverse_write_off(db, inv, actor_user_id=admin.user_id, reason="Irrtum")
            ref["written"] = None
        elif op == "undo" and ref["payments"] and ref["written"] is None:
            payment = ref["payments"].pop()
            _undo(db, payment, inv, admin)
            ref["paid"] -= int(payment.amount_rappen)
            ref["fees_paid"] -= int(payment.fee_rappen)
        elif op == "waive" and is_open and ref["fees"] > ref["fees_paid"]:
            invoice_service.waive_fees(db, inv, actor_user_id=admin.user_id, reason="Härtefall")
            ref["fees"] = ref["fees_paid"]
        elif op == "cancel" and ref["paid"] == 0 and ref["credited"] == 0 and ref["fees_paid"] == 0 and inv.status == "issued":
            invoice_service.cancel_invoice(db, inv, actor_user_id=admin.user_id, reason="x")
            ref["cancelled"] = True
            ref["fees"] = 0

    def check(double: bool):
        _immediate(db)
        db.refresh(inv)
        wo_p, wo_fee = ref["written"] or (0, 0)
        assert (inv.fees_rappen, inv.fees_paid_rappen) == (ref["fees"], ref["fees_paid"] + wo_fee)
        assert invoice_service.open_total_rappen(db, inv) == (open_now() if not ref["cancelled"] else total)
        if ref["written"] is not None:
            assert inv.status == "written_off" and invoice_service.open_from_columns(inv) == 0
        elif not ref["cancelled"]:
            assert invoice_service.open_from_columns(inv) == open_now()
            expected = "issued" if ref["paid"] + ref["credited"] + ref["fees_paid"] == 0 else (
                "partially_paid" if open_now() > 0 else ("credited" if ref["credited"] else "paid"))
            assert inv.status == expected
        assert _cash(db, bank.id) == ref["paid"] + ref["fees_paid"]
        if double:
            assert _ledger(db, book.id, "receivables") == open_now()
            assert _ledger(db, book.id, "dunning_fees") == -ref["fees"]
            if ref["written"] is not None:
                # Ertrag bleibt bis auf den Rundungsanteil; Verlust + Rundungsminderung = ausgebuchter Betrag
                income_drop = total - ref["credited"] + ref["fees"] - _income_total(db, book.id)
                assert _ledger(db, book.id, "bad_debt") + income_drop == wo_p + wo_fee
                assert abs(income_drop) <= 2
            elif not ref["cancelled"]:
                assert _ledger(db, book.id, "bad_debt") == 0
                assert _income_total(db, book.id) == total - ref["credited"] + ref["fees"]
            else:
                assert _income_total(db, book.id) == 0
            _balanced(db, book.id)
        else:
            assert _cash(db, bank.id, "dunning_fees", book.id) == ref["fees_paid"]
        assert invoice_integrity.check_tenant(db, tenant.id) == 0
        assert invoice_vat_service.check_tenant(db, tenant.id) == 0

    for op in before_ops:
        run(op)
        check(mode == "double")
    if mode == "switch":
        _switch(db, admin)
        check(True)
    for op in after_ops:
        run(op)
        check(mode != "cashbook")


def test_fk_set_null_allowed_only_for_deleted_target(db):
    """FK-Aktion ON DELETE SET NULL (gelöschte Mahnung bzw. Konto) darf den Verweis leeren; solange der Zielsatz existiert,
    bleibt die Gebühr unveränderlich."""
    from tests.factories import make_app_user

    tenant, bank, book, admin = setup_book(db, _name("Konto"), method="double")
    _fees(book, [600])
    inv = make_open_invoice(db, book, admin, amount_rappen=3000, overdue_days=40)
    clerk = make_app_user(db, email=f"kasse-{_RUN[0]}@example.com", tenant_id=tenant.id, role_code="kassier")
    reminder = InvoiceReminder(tenant_id=inv.tenant_id, invoice_id=inv.id, level=1, status="sent", mode="manual")
    db.add(reminder)
    db.flush()
    fee = invoice_service.charge_reminder_fee(db, inv, reminder, actor_user_id=clerk.id)
    _immediate(db)
    db.execute(text("SAVEPOINT early"))
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE invoice_fee SET created_by = NULL WHERE id = :i"), {"i": fee.id})  # Konto existiert noch
    db.execute(text("ROLLBACK TO SAVEPOINT early"))
    db.execute(text("DELETE FROM invoice_reminder WHERE id = :r"), {"r": reminder.id})
    db.expire_all()
    assert db.get(InvoiceFee, fee.id).reminder_id is None and db.get(InvoiceFee, fee.id).amount_rappen == 600
