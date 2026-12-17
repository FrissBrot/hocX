"""Zahlungserinnerungen (F6): Stufenlogik, keine Gebühr, Unterdrückung nach frischer Zahlung bzw.
offenem Kontoauszugsposten, suggest vs. auto. Keine Erinnerung vor 06:00 Ortszeit."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import func, select

from app.models.entities import BankStatementImport, BankStatementLine, InvoiceDelivery, InvoicePayment, InvoiceReminder
from app.services import invoice_reminder_service as rem
from app.services.invoice_reminder_service import TZ
from tests.bank_setup import make_open_invoice, setup_book

pytestmark = pytest.mark.serial


def _at(hour: int = 8) -> datetime:
    return datetime.now(TZ).replace(hour=hour, minute=0, second=0, microsecond=0)


def _reminders(db, invoice_id: int):
    return list(db.scalars(select(InvoiceReminder).where(InvoiceReminder.invoice_id == invoice_id).order_by(InvoiceReminder.level)))


def test_stage_one_after_first_threshold(db):
    tenant, bank, book, admin = setup_book(db, "Rem A")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=12)  # > 10
    rem.scan(db, now=_at())
    rs = _reminders(db, inv.id)
    assert len(rs) == 1 and rs[0].level == 1 and rs[0].status == "proposed" and rs[0].mode == "manual"


def test_no_reminder_before_threshold(db):
    tenant, bank, book, admin = setup_book(db, "Rem B")
    inv = make_open_invoice(db, book, admin, overdue_days=3)  # < 10
    rem.scan(db, now=_at())
    assert _reminders(db, inv.id) == []


def test_stage_two_after_second_threshold(db):
    tenant, bank, book, admin = setup_book(db, "Rem C")
    inv = make_open_invoice(db, book, admin, overdue_days=35)  # > 30
    rem.scan(db, now=_at())            # legt Stufe 1 an
    assert [r.level for r in _reminders(db, inv.id)] == [1]
    # Stufe 1 als versendet markieren, dann erneut -> Stufe 2.
    _reminders(db, inv.id)[0].status = "sent"
    db.flush()
    rem.scan(db, now=_at())
    assert [r.level for r in _reminders(db, inv.id)] == [1, 2]


def test_second_stage_disabled_with_single_threshold(db):
    tenant, bank, book, admin = setup_book(db, "Rem D")
    book.reminder_after_days = [10]   # zweite Stufe abgeschaltet
    db.flush()
    inv = make_open_invoice(db, book, admin, overdue_days=90)
    rem.scan(db, now=_at())
    _reminders(db, inv.id)[0].status = "sent"
    db.flush()
    rem.scan(db, now=_at())
    assert [r.level for r in _reminders(db, inv.id)] == [1]  # nie Stufe 2


def test_no_fee_field(db):
    # Qualitätsregel: keine Gebühren. Das Modell hat kein Gebührenfeld, der Rechnungsbetrag ändert sich nie.
    tenant, bank, book, admin = setup_book(db, "Rem E")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=12)
    before = inv.total_rappen
    rem.scan(db, now=_at())
    db.refresh(inv)
    assert inv.total_rappen == before
    assert not hasattr(InvoiceReminder, "fee_rappen")


def test_suppressed_after_fresh_bank_payment(db):
    tenant, bank, book, admin = setup_book(db, "Rem F")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=12)
    db.add(InvoicePayment(tenant_id=tenant.id, invoice_id=inv.id, amount_rappen=1000, paid_on=inv.due_date,
                          source="bank", created_at=datetime.now(TZ)))
    db.flush()
    rem.scan(db, now=_at())
    assert _reminders(db, inv.id) == []   # frische Bank-Zahlung -> keine Erinnerung


def test_suppressed_by_open_bank_line(db):
    tenant, bank, book, admin = setup_book(db, "Rem G")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=12)
    imp = BankStatementImport(tenant_id=tenant.id, book_id=book.id, finance_account_id=bank.id,
                              format="camt053", file_sha256="sha-open-line", status="matched")
    db.add(imp)
    db.flush()
    db.add(BankStatementLine(tenant_id=tenant.id, book_id=book.id, import_id=imp.id, finance_account_id=bank.id,
                             bank_ref="open-ref", amount_rappen=4995, currency="CHF", reference=inv.reference,
                             status="suggested", suggestion={"confidence": "unclear"}))
    db.flush()
    rem.scan(db, now=_at())
    assert _reminders(db, inv.id) == []   # offener unklarer Posten zur Referenz -> keine Erinnerung


def test_auto_mode_enqueues_delivery(db):
    tenant, bank, book, admin = setup_book(db, "Rem H")
    book.reminder_mode = "auto"
    db.flush()
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=12)
    rem.scan(db, now=_at())
    rs = _reminders(db, inv.id)
    assert len(rs) == 1 and rs[0].mode == "auto" and rs[0].status == "sent" and rs[0].delivery_id is not None
    queued = db.scalar(select(func.count()).select_from(InvoiceDelivery).where(InvoiceDelivery.invoice_id == inv.id, InvoiceDelivery.status == "queued"))
    assert queued == 1


def test_no_run_before_six(db):
    tenant, bank, book, admin = setup_book(db, "Rem I")
    inv = make_open_invoice(db, book, admin, overdue_days=12)
    counts = rem.scan(db, now=_at(hour=5))
    assert counts == {"proposed": 0, "auto_sent": 0, "suppressed": 0}
    assert _reminders(db, inv.id) == []


def test_manual_send_marks_sent(db):
    tenant, bank, book, admin = setup_book(db, "Rem J")
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=12)
    rem.scan(db, now=_at())
    reminder = _reminders(db, inv.id)[0]
    result = rem.send_proposed(db, tenant_id=tenant.id, reminder_public_ids=[reminder.public_id], actor_user_id=admin.user_id)
    db.flush(); db.refresh(reminder)
    assert result["sent"] == 1 and reminder.status == "sent" and reminder.delivery_id is not None
