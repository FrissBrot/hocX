"""Unabhängige Nachrechnung «Als Verlust ausbuchen» (1.19 M7) durch den Finanz-Prüf-Agenten: MWST-Rechnung mit zwei Sätzen
und Rundung des Zahlbetrags (2334 zu 2.6 % + 1000 zu 8.1 % = 3475, Rundung −1), Teilzahlung, Gebühren, Gutschrift vor der
Ausbuchung, reine Gebühren-Ausbuchung, Umstellung Kassenbuch → doppelt, wiederholte Ausbuchung. Werte von Hand gerechnet
(Bericht des Prüf-Agenten): Steueranteil round(2475·142/3475)=101, Aufteilung je Satz 1663/43 und 712/58.
"""
from __future__ import annotations
from datetime import timedelta
import pytest
from app.services import invoice_integrity, invoice_service, invoice_vat_service
from tests.test_invoice_vat_service import _account, _assert_balanced, _balance, _cashbook_balance, _line, _setup, _immediate
from tests.test_invoice_write_off import _issue, _remind, _pay, _bal, TODAY

pytestmark = pytest.mark.serial
N = [0]
def nm(p):
    N[0] += 1
    return f"Rev {p} {N[0]}"

def _bd(row):
    return sorted((g["rate_bp"], g["net_rappen"], g["vat_rappen"]) for g in row.vat_breakdown)

def _rep(db, book):
    r = invoice_vat_service.vat_report(db, book, TODAY - timedelta(days=90), TODAY + timedelta(days=5))
    return {x.rate_bp: (x.invoiced_net_rappen, x.invoiced_vat_rappen, x.credited_net_rappen, x.credited_vat_rappen) for x in r.rows}

def _checks(db, tenant):
    _immediate(db)
    assert invoice_integrity.check_tenant(db, tenant.id) == 0
    assert invoice_vat_service.check_tenant(db, tenant.id) == 0

@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_s1(db, method):
    tenant, bank, book, admin = _setup(db, nm(method), method=method)
    book.reminder_after_days = [10, 20]
    book.reminder_fees_rappen = [500, 500]
    inv = _issue(db, admin, book, [_line(db, book, 2334, "reduced"), _line(db, book, 1000, "normal")])
    assert (inv.total_rappen, inv.vat_rappen, inv.payable_rounding_rappen) == (3475, 142, -1)
    _remind(db, inv, 1, admin)
    p, _ = _pay(db, inv, bank, admin, 1500)
    assert (p.fee_rappen, p.amount_rappen) == (500, 1000)
    _remind(db, inv, 2, admin)
    row = invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="Konkurs")
    assert (row.amount_rappen, row.fee_rappen, row.payable_rounding_rappen) == (2475, 500, -1)
    assert _bd(row) == [(260, 1663, 43), (810, 712, 58)]
    _checks(db, tenant)
    if method == "double":
        assert _balance(db, inv.vat_account_id) == -41
        assert _balance(db, inv.rounding_account_id) == 0
        assert _bal(db, book, "bad_debt") == 2875 and _bal(db, book, "receivables") == 0
        assert _bal(db, book, "member_fees") == -3334 and _bal(db, book, "dunning_fees") == -1000
        _assert_balanced(db, book.id)
    else:
        assert _cashbook_balance(db, bank.id) == 1500
    assert _rep(db, book) == {260: (2334, 61, 1663, 43), 810: (1000, 81, 712, 58)}
    # Bank-/Zahlungs-Rückgängig gesperrt
    with pytest.raises(invoice_service.InvoiceError) as exc:
        invoice_service.reverse_payment(db, p, inv, reverse_on=TODAY, actor_user_id=admin.user_id, reversal_tx_ids=[], note="x")
    assert exc.value.code == "written_off"
    rev = invoice_service.reverse_write_off(db, inv, actor_user_id=admin.user_id, reason="Irrtum")
    assert inv.status == "partially_paid" and invoice_service.open_from_columns(inv) == 2975
    _checks(db, tenant)
    assert _rep(db, book) == {260: (2334, 61, 0, 0), 810: (1000, 81, 0, 0)}
    if method == "double":
        assert _balance(db, inv.vat_account_id) == -142 and _bal(db, book, "receivables") == 2975
        assert _balance(db, inv.rounding_account_id) == 1
    _pay(db, inv, bank, admin, 2975)
    assert inv.status == "paid"
    _checks(db, tenant)

@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_s2_credit_then_writeoff_then_credit(db, method):
    tenant, bank, book, admin = _setup(db, nm("s2" + method), method=method)
    book.reminder_after_days = [10]
    inv = _issue(db, admin, book, [_line(db, book, 2334, "reduced"), _line(db, book, 1000, "normal")])
    c = invoice_service.credit_invoice(db, inv, actor_user_id=admin.user_id, amount_rappen=1000, reason="Rabatt")
    assert _bd(c) == [(260, 671, 18), (810, 288, 23)] and c.payable_rounding_rappen == 0
    _pay(db, inv, bank, admin, 1000)
    _remind(db, inv, 1, admin)
    w = invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="Konkurs")
    assert w.amount_rappen == 1475 and _bd(w) == [(260, 992, 25), (810, 424, 35)] and w.payable_rounding_rappen == -1
    _checks(db, tenant)
    if method == "double":
        assert _balance(db, inv.vat_account_id) == -41 and _bal(db, book, "bad_debt") == 1416
        assert _bal(db, book, "member_fees") == -2375 and _balance(db, inv.rounding_account_id) == 0
        _assert_balanced(db, book.id)
    invoice_service.reverse_write_off(db, inv, actor_user_id=admin.user_id, reason="Irrtum")
    c2 = invoice_service.credit_invoice(db, inv, actor_user_id=admin.user_id, amount_rappen=1475, reason="Vergleich")
    assert _bd(c2) == [(260, 992, 25), (810, 424, 35)] and inv.status == "credited"
    _checks(db, tenant)
    assert _rep(db, book) == {260: (2334, 61, 1663, 43), 810: (1000, 81, 712, 58)}
    if method == "double":
        assert _balance(db, inv.vat_account_id) == -41 and _bal(db, book, "bad_debt") == 0
        assert _bal(db, book, "member_fees") == -959
        _assert_balanced(db, book.id)

@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_s3_only_fees(db, method):
    tenant, bank, book, admin = _setup(db, nm("s3" + method), method=method)
    book.reminder_after_days = [10]
    book.reminder_fees_rappen = [500]
    inv = _issue(db, admin, book, [_line(db, book, 1000, "normal")])
    _remind(db, inv, 1, admin)
    invoice_service.credit_invoice(db, inv, actor_user_id=admin.user_id, amount_rappen=inv.total_rappen, reason="Rabatt")
    assert inv.status == "partially_paid"
    w = invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="Konkurs")
    assert (w.amount_rappen, w.fee_rappen, w.vat_breakdown) == (0, 500, None)
    assert inv.status == "written_off"
    _checks(db, tenant)
    if method == "double":
        assert _bal(db, book, "bad_debt") == 500 and _bal(db, book, "receivables") == 0
    invoice_service.reverse_write_off(db, inv, actor_user_id=admin.user_id, reason="Irrtum")
    assert inv.status == "partially_paid"
    _checks(db, tenant)

def test_s5_switch_vat_partial(db):
    from tests.test_finance_open_items import _switch
    tenant, bank, book, admin = _setup(db, nm("s5"), method="cashbook")
    book.reminder_after_days = [10, 20]
    book.reminder_fees_rappen = [500, 500]
    inv = _issue(db, admin, book, [_line(db, book, 2334, "reduced"), _line(db, book, 1000, "normal")])
    _remind(db, inv, 1, admin)
    _pay(db, inv, bank, admin, 1500)
    _remind(db, inv, 2, admin)
    invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="Konkurs")
    _checks(db, tenant)
    _switch(db, admin)
    db.refresh(inv)
    _checks(db, tenant)
    invoice_service.reverse_write_off(db, inv, actor_user_id=admin.user_id, reason="doch")
    _checks(db, tenant)
    assert _bal(db, book, "receivables") == 2975 and _bal(db, book, "bad_debt") == 0
    assert _balance(db, inv.vat_account_id) == -142
    _assert_balanced(db, book.id)
    _pay(db, inv, bank, admin, 2975)
    _checks(db, tenant)
    assert _balance(db, inv.vat_account_id) == -142 and _bal(db, book, "receivables") == 0

def test_s6_write_off_reverse_and_repeat(db):
    tenant, bank, book, admin = _setup(db, nm("s6"))
    book.reminder_after_days = [10]
    inv = _issue(db, admin, book, [_line(db, book, 2334, "reduced"), _line(db, book, 1000, "normal")])
    _remind(db, inv, 1, admin)
    invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="Konkurs")
    invoice_service.reverse_write_off(db, inv, actor_user_id=admin.user_id, reason="Irrtum")
    _pay(db, inv, bank, admin, 1000)
    w2 = invoice_service.write_off_invoice(db, inv, actor_user_id=admin.user_id, reason="Konkurs2")
    assert w2.amount_rappen == 2475 and _bd(w2) == [(260, 1663, 43), (810, 712, 58)]
    _checks(db, tenant)
    assert _balance(db, inv.vat_account_id) == -41 and _bal(db, book, "bad_debt") == 2375
    invoice_service.reverse_write_off(db, inv, actor_user_id=admin.user_id, reason="Irrtum2")
    _checks(db, tenant)
    assert _balance(db, inv.vat_account_id) == -142 and _bal(db, book, "bad_debt") == 0 and _bal(db, book, "receivables") == 2475
