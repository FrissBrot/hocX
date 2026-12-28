"""Bug-Bounty 1.19 (Finanzen): heruntergeladener Zahlungsauftrag mit Rückzahlung eines Guthabens.

Wer einen schon heruntergeladenen (evtl. bei der Bank ausgeführten) Auftrag löscht, gibt das Guthaben wieder frei - ohne
Bestätigung «nicht ausgeführt» liesse es sich ein zweites Mal zurückzahlen oder verrechnen (Doppelzahlung). Wie bei
Lieferantenrechnungen (GP6) ist die Bestätigung Pflicht.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routes import finance_payment_orders as po_routes
from app.models.entities import PaymentOrder
from app.services import payment_order_service
from tests.test_credit_balance import _credits, _member_invoice, _pay_by_bank, _setup

pytestmark = pytest.mark.serial


def _exported_refund(db):
    tenant, bank, book, admin, member = _setup(db, "cashbook", "BB-Export")
    order = PaymentOrder(tenant_id=tenant.id, book_id=book.id, title="Rückzahlungen", debtor_name="Verein",
                         debtor_iban="CH5604835012345678009", currency="CHF", status="draft")
    db.add(order)
    db.flush()
    inv = _member_invoice(db, book, admin, member, 4995)
    _pay_by_bank(db, tenant, bank, admin, inv, "60.00", overpayment="refund", refund_order_public_id=order.public_id)
    [credit] = _credits(db, tenant.id)
    assert credit.status == "refund_pending" and credit.amount_rappen == 1005
    payment_order_service.build_export(db, order)
    assert order.status == "exported"
    return admin, order, credit


def test_delete_exported_order_with_refund_needs_confirmation(db):
    admin, order, credit = _exported_refund(db)
    with pytest.raises(HTTPException) as exc:
        po_routes.delete_payment_order(order.public_id, confirm_not_executed=False, db=db, user=admin)
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "confirm_not_executed"
    db.refresh(credit)
    assert credit.status == "refund_pending"


def test_delete_refund_line_of_exported_order_needs_confirmation(db):
    admin, order, credit = _exported_refund(db)
    line = payment_order_service.get_lines(db, order)[0]
    with pytest.raises(HTTPException) as exc:
        po_routes.delete_payment_order_line(order.public_id, line.public_id, confirm_not_executed=False, db=db, user=admin)
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "confirm_not_executed"
    db.refresh(credit)
    assert credit.status == "refund_pending"
