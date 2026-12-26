"""Als Verlust ausbuchen (1.19 M7): Debitorenverlust, MWST als Entgeltsminderung, Storno, Sperren.

Qualitätsregel Finanzen: Nachrechnung von Hand in ganzen Rappen direkt auf den Hauptbuch-Zeilen (Debitoren, Ertrag,
Steuer, Rundung, Debitorenverluste) und gegen die MWST-Auswertung; Prüfläufe (Debitoren, MWST) finden nichts.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.core.swiss_date import swiss_today
from app.models.entities import FinanceAccount, InvoicePayment, InvoiceReminder
from app.services import invoice_integrity, invoice_reminder_service, invoice_service, invoice_vat_service
from tests.test_invoice_vat_service import _account, _assert_balanced, _balance, _cashbook_balance, _draft, _immediate, _line, _setup

pytestmark = pytest.mark.serial

TODAY = swiss_today()
_RUN = [0]


def _name(prefix: str) -> str:
    _RUN[0] += 1
    return f"Verlust {prefix} {_RUN[0]}"


def _bal(db, book, key) -> int:
    account = _account(db, book.id, key)
    return 0 if account is None else _balance(db, account.id)


def _issue(db, admin, book, lines):
    inv = _draft(db, admin, lines)
    invoice_service.issue_invoice(db, inv, actor_user_id=admin.user_id, issue_date=TODAY - timedelta(days=60))
    db.flush()
    return inv


def _remind(db, inv, level, admin):
    reminder = InvoiceReminder(tenant_id=inv.tenant_id, invoice_id=inv.id, level=level, status="sent", mode="manual",
                               sent_at=datetime.now(invoice_reminder_service.TZ), due_on=TODAY - timedelta(days=1))
    db.add(reminder)
    db.flush()
    invoice_service.charge_reminder_fee(db, inv, reminder, actor_user_id=admin.user_id)
    db.flush()


def _pay(db, inv, bank, admin, amount):
    return invoice_service.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=amount, paid_on=TODAY,
                                       finance_account_public_id=db.get(FinanceAccount, bank.id).public_id)


@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_write_off_without_vat_by_hand(db, method):
    """Rechnung 49.95, zwei Stufen, Gebühr Stufe 2 = 10.00. Ausbuchen nach Stufe 2: 59.95 (49.95 + 10.00).
    Doppelt: Debitoren 0, Debitorenverluste +59.95, Ertrag Beitrag −49.95 und Mahngebühren −10.00 bleiben. Storno:
    Debitoren 59.95, Verluste 0. Kassenbuch: keine Buchung, nur Status."""
    tenant, bank, book, admin = _setup(db, _name(method), method=method, vat=False)
    book.reminder_fees_rappen = [0, 1000]
    inv = _issue(db, admin, book, [_line(db, book, 4995, None)])
    _immediate(db)
    _remind(db, inv, 1, admin)
    with pytest.raises(invoice_service.InvoiceError) as exc:
        invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="uneinbringlich")
    assert exc.value.code == "last_reminder_missing"
    _remind(db, inv, 2, admin)
    with pytest.raises(invoice_service.InvoiceError) as exc:
        invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason=" ")
    assert exc.value.code == "reason_required"
    row = invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="Betreibung aussichtslos")
    assert (row.amount_rappen, row.fee_rappen, row.source) == (4995, 1000, "write_off")
    assert inv.status == "written_off" and invoice_service.open_from_columns(inv) == 0
    _immediate(db)
    if method == "double":
        assert _bal(db, book, "receivables") == 0 and _bal(db, book, "bad_debt") == 5995
        assert _bal(db, book, "member_fees") == -4995 and _bal(db, book, "dunning_fees") == -1000
        _assert_balanced(db, book.id)
        bad = _account(db, book.id, "bad_debt")
        assert (bad.kind, bad.is_system) == ("expense", True)
    else:
        assert _bal(db, book, "bad_debt") == 0 and _cashbook_balance(db, bank.id) == 0
    assert invoice_integrity.check_tenant(db, tenant.id) == 0
    # geschlossen: keine Zahlung, Gutschrift, Gebühr, zweite Ausbuchung
    with pytest.raises(invoice_service.InvoiceError):
        _pay(db, inv, bank, admin, 100)
    with pytest.raises(invoice_service.InvoiceError):
        invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="nochmals")
    reversal = invoice_service.reverse_write_off(db, inv, actor_user_id=admin.user_id, reason="doch bezahlt")
    assert (reversal.amount_rappen, reversal.fee_rappen, reversal.reversed_payment_id) == (-4995, -1000, row.id)
    assert inv.status == "issued" and invoice_service.open_from_columns(inv) == 5995
    _immediate(db)
    if method == "double":
        assert _bal(db, book, "receivables") == 5995 and _bal(db, book, "bad_debt") == 0
        _assert_balanced(db, book.id)
    assert invoice_integrity.check_tenant(db, tenant.id) == 0
    _pay(db, inv, bank, admin, 5995)
    assert inv.status == "paid"
    with pytest.raises(invoice_service.InvoiceError) as exc:
        invoice_service.reverse_write_off(db, inv, actor_user_id=admin.user_id, reason="falsch")
    assert exc.value.code == "not_written_off"


@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_write_off_vat_is_entgeltsminderung(db, method):
    """MWST-Rechnung netto 100.00 zu 8.1 % = 108.10 (Zahlbetrag 108.10, Rundung 0). Teilzahlung 40.00, ausgebucht 68.10:
    Steueranteil kumuliert = round(68.10 × 8.10 / 108.10) = round(5.1029) = 5.10, Netto 63.00. Doppelt: Steuer −8.10 + 5.10
    = −3.00 (entspricht 8.1 % der bezahlten 37.00 netto), Verluste 63.00, Debitoren 0. MWST-Auswertung: Minderung 63.00 /
    5.10 im Ausbuchungsdatum; Storno hebt sie auf."""
    tenant, bank, book, admin = _setup(db, _name(f"MWST {method}"), method=method)
    book.reminder_after_days = [10]  # eine Stufe: Stufe 1 ist die letzte
    inv = _issue(db, admin, book, [_line(db, book, 10000, "normal")])
    assert (inv.total_rappen, inv.vat_rappen, inv.payable_rounding_rappen) == (10810, 810, 0)
    _immediate(db)
    _pay(db, inv, bank, admin, 4000)
    _remind(db, inv, 1, admin)
    row = invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="Konkurs")
    assert row.amount_rappen == 6810
    assert row.vat_breakdown == [{"rate_bp": 810, "net_rappen": 6300, "vat_rappen": 510}]
    _immediate(db)
    if method == "double":
        vat_account = inv.vat_account_id
        assert _balance(db, vat_account) == -300 and _bal(db, book, "bad_debt") == 6300 and _bal(db, book, "receivables") == 0
        _assert_balanced(db, book.id)
    report = invoice_vat_service.vat_report(db, book, TODAY - timedelta(days=90), TODAY)
    by_rate = {r.rate_bp: r for r in report.rows}
    assert (by_rate[810].invoiced_net_rappen, by_rate[810].invoiced_vat_rappen) == (10000, 810)
    assert (by_rate[810].credited_net_rappen, by_rate[810].credited_vat_rappen) == (6300, 510)
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0 and invoice_integrity.check_tenant(db, tenant.id) == 0
    invoice_service.reverse_write_off(db, inv, actor_user_id=admin.user_id, reason="Irrtum")
    _immediate(db)
    report = invoice_vat_service.vat_report(db, book, TODAY - timedelta(days=90), TODAY)
    by_rate = {r.rate_bp: r for r in report.rows}
    assert (by_rate[810].credited_net_rappen, by_rate[810].credited_vat_rappen) == (0, 0)
    if method == "double":
        assert _balance(db, inv.vat_account_id) == -810 and _bal(db, book, "bad_debt") == 0
        assert _bal(db, book, "receivables") == 6810
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0 and invoice_integrity.check_tenant(db, tenant.id) == 0


def test_write_off_blocked_in_settled_vat_period(db):
    tenant, bank, book, admin = _setup(db, _name("Sperre"))
    book.reminder_after_days = [10]
    inv = _issue(db, admin, book, [_line(db, book, 10000, "normal")])
    _remind(db, inv, 1, admin)
    book.vat_settled_until = TODAY
    db.flush()
    with pytest.raises(invoice_service.InvoiceError) as exc:
        invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="Konkurs")
    assert exc.value.code == "vat_period_settled"
    book.vat_settled_until = TODAY - timedelta(days=1)
    db.flush()
    invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="Konkurs")
    book.vat_settled_until = TODAY
    db.flush()
    # Storno weicht auf den ersten offenen Tag nach der Sperre aus
    reversal = invoice_service.reverse_write_off(db, inv, actor_user_id=admin.user_id, reason="Irrtum")
    assert reversal.paid_on == TODAY + timedelta(days=1)


def test_write_off_rows_have_no_cash_and_db_rejects_foreign_vat_breakdown(db):
    tenant, bank, book, admin = _setup(db, _name("Zeilen"), vat=False)
    book.reminder_after_days = [10]
    inv = _issue(db, admin, book, [_line(db, book, 3000, None)])
    _remind(db, inv, 1, admin)
    row = invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="verzogen")
    assert row.booking_ids is None and row.finance_transaction_id is None and row.vat_breakdown is None
    _immediate(db)
    db.execute(text("SAVEPOINT bad"))
    with pytest.raises(Exception):
        db.execute(text("UPDATE invoice_payment SET fee_rappen = 5 WHERE id = :i"), {"i": row.id})
    db.execute(text("ROLLBACK TO SAVEPOINT bad"))
    db.expire_all()
    assert db.scalar(select(InvoicePayment.amount_rappen).where(InvoicePayment.id == row.id)) == 3000


def test_switch_after_cashbook_write_off_then_reverse(db):
    """Kassenbuch: ausgebucht, dann Buchhaltung eingeschaltet (nichts offen, keine Eröffnung). Storno der Ausbuchung im
    doppischen Buch eröffnet die Rechnung: Debitoren = offen 30.00."""
    from tests.test_finance_open_items import _switch

    tenant, bank, book, admin = _setup(db, _name("Umstellung"), method="cashbook", vat=False)
    book.reminder_after_days = [10]
    inv = _issue(db, admin, book, [_line(db, book, 3000, None)])
    _remind(db, inv, 1, admin)
    invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="uneinbringlich")
    _immediate(db)
    _switch(db, admin)
    db.refresh(inv)
    _immediate(db)
    assert _bal(db, book, "receivables") == 0 and invoice_integrity.check_tenant(db, tenant.id) == 0
    invoice_service.reverse_write_off(db, inv, actor_user_id=admin.user_id, reason="doch zahlbar")
    _immediate(db)
    assert _bal(db, book, "receivables") == 3000 and _bal(db, book, "bad_debt") == 0
    _assert_balanced(db, book.id)
    assert invoice_integrity.check_tenant(db, tenant.id) == 0


def test_reverse_dates_and_late_bank_payment(db):
    """Storno nicht in der Zukunft und nicht vor der Ausbuchung; eine späte Zahlung auf die ausgebuchte Rechnung wird nicht als
    Doppelzahlung, sondern mit «zuerst die Ausbuchung stornieren» vorgeschlagen."""
    from app.models.entities import BankStatementLine
    from app.services import bank_match

    tenant, bank, book, admin = _setup(db, _name("Daten"), vat=False)
    book.reminder_after_days = [10]
    inv = _issue(db, admin, book, [_line(db, book, 3000, None)])
    _remind(db, inv, 1, admin)
    invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="verzogen")
    for on, code in ((TODAY + timedelta(days=3), "date_in_future"), (TODAY - timedelta(days=3), "date_before_write_off")):
        with pytest.raises(invoice_service.InvoiceError) as exc:
            invoice_service.reverse_write_off(db, inv, actor_user_id=admin.user_id, reason="Irrtum", on=on)
        assert exc.value.code == code
    line = BankStatementLine(tenant_id=tenant.id, book_id=book.id, finance_account_id=bank.id, bank_ref="x", amount_rappen=3000,
                             currency="CHF", reference=inv.reference)
    assert bank_match.match_line(db, line, has_invoicing=True)["reason"] == "reference_written_off"
