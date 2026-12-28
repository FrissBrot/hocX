"""Bug-Bounty 1.19 (Finanzen): Kassenbuch - Rückgängig eines Skontos, das selbst keine Buchung erzeugt hatte.

Rechnung 123.45 zu 8.1 % (netto 114.20, Vorsteuer 9.25), Zahlung 120.98 + Skonto 2.47 (Skonto bucht nichts: Sollwert
(120.98; 0) = (120.98; 2.47) = 111.92/9.06). Zahlung rückgängig, neue Zahlung 65.07 (Sollwert mit Skonto 60.20/4.87),
Skonto rückgängig (Sollwert ohne 60.19/4.88): zwei Neuaufteilungen ±0.01 auf dem Geldkonto. Die Gegen-Zeile muss dieses
Geldkonto tragen, sonst meldet der Prüflauf eine Abweichung.
"""
from __future__ import annotations

import pytest

from app.services import supplier_invoice_integrity
from app.services import supplier_invoice_service as svc
from tests.test_supplier_invoice_service import TODAY, _bank, _draft, _immediate, _supplier, _vat_book

pytestmark = pytest.mark.serial


def test_undo_discount_without_own_booking_keeps_integrity(db):
    tenant, bank, book, admin = _vat_book(db, "BB Skonto Rückgängig", "cashbook")
    partner = _supplier(db, tenant.id)
    inv = _draft(db, book, admin, partner, [("Material", 12_345, "material", "normal")])
    svc.capture(db, inv, actor_user_id=admin.user_id)
    assert (inv.net_rappen, inv.vat_rappen) == (11_420, 925)
    acc = _bank(db, bank)
    pay, _ = svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=12_098, paid_on=TODAY, finance_account=acc)
    discount = svc.add_reduction(db, inv, kind="discount", actor_user_id=admin.user_id, amount_rappen=247, on=TODAY)
    assert inv.status == "paid"
    svc.reverse_payment(db, pay, actor_user_id=admin.user_id, today=TODAY, note="falsch")
    svc.add_payment(db, inv, actor_user_id=admin.user_id, amount_rappen=6_507, paid_on=TODAY, finance_account=acc)
    svc.reverse_payment(db, discount, actor_user_id=admin.user_id, today=TODAY, note="Skonto nicht gewährt")
    _immediate(db)
    assert supplier_invoice_integrity.check_tenant(db, tenant.id) == 0
