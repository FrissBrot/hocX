from __future__ import annotations

import pytest

from app.models.entities import InvoicePayment
from app.services import credit_balance_service as cbs, invoice_service
from tests.test_credit_balance import _cash, _clean, _credits, _immediate, _ledger, _member_invoice, _pay_by_bank, _setup
from tests.test_dunning_fees import _switch

pytestmark = pytest.mark.serial


def test_credit_survives_switch_to_double(db):
    tenant, bank, book, admin, member = _setup(db, "cashbook", "BB-Switch")
    inv = _member_invoice(db, book, admin, member, 4995)
    _pay_by_bank(db, tenant, bank, admin, inv, "60.00")
    [credit] = _credits(db, tenant.id)
    nxt = _member_invoice(db, book, admin, member, 3000)
    _switch(db, admin)
    db.refresh(book)
    assert book.method == "double"
    _immediate(db)
    _clean(db, tenant.id)
    assert _ledger(db, book.id, "prepayments") == -1005
    assert _ledger(db, book.id, "receivables") == 3000
    cbs.apply_to_invoice(db, credit, nxt, actor_user_id=admin.user_id)
    db.refresh(nxt)
    assert invoice_service.open_from_columns(nxt) == 1995
    _immediate(db)
    assert _ledger(db, book.id, "prepayments") == 0 and _ledger(db, book.id, "receivables") == 1995
    assert _cash(db, bank.id) == 6000
    _clean(db, tenant.id)
