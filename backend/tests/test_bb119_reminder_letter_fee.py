"""Bug-Bounty 1.19 (Finanzen): Vorschau des Mahnschreibens nennt eine Gebühr, die der Versand nicht belastet.

Ist nur noch eine Gebühr offen (Rechnung per Gutschrift beglichen), belastet ``charge_reminder_fee`` keine weitere Gebühr
(«keine Gebühr auf die Gebühr»). Die Vorschau/der Brief eines Vorschlags rechnete die Gebühr der Stufe trotzdem dazu - der
QR-Teil verlangte zu viel. Nachrechnung von Hand: Rechnung 49.95, Gebühr Stufe 1 = 5.00, Gutschrift 49.95 -> offen 5.00.
"""

from __future__ import annotations

import pytest

from app.documents import reminder_pdf
from app.models.entities import InvoiceReminder
from app.services import invoice_reminder_service, invoice_service
from tests.bank_setup import make_open_invoice, setup_book
from tests.test_dunning_fees import _fees, _name, _remind

pytestmark = pytest.mark.serial


@pytest.mark.parametrize("method", ["double", "cashbook"])
def test_letter_preview_matches_sent_letter_when_only_fees_open(db, method):
    tenant, _bank, book, admin = setup_book(db, _name(f"BB-Vorschau {method}"), method=method)
    _fees(book, [500, 1000])
    inv = make_open_invoice(db, book, admin, amount_rappen=4995, overdue_days=40)
    _remind(db, inv, 1, admin)
    invoice_service.credit_invoice(db, inv, actor_user_id=admin.user_id, amount_rappen=4995, reason="Kulanz")
    db.flush()
    assert invoice_service.open_total_rappen(db, inv) == 500 and inv.status == "partially_paid"
    proposed = InvoiceReminder(tenant_id=inv.tenant_id, invoice_id=inv.id, level=2, status="proposed", mode="manual")
    db.add(proposed)
    db.flush()
    preview = reminder_pdf.build_data(db, proposed, inv)
    invoice_reminder_service.mark_sent_by_post(db, tenant_id=tenant.id, reminder_public_id=proposed.public_id,
                                               actor_user_id=admin.user_id)
    db.refresh(inv)
    assert inv.fees_rappen == 500  # keine zweite Gebühr
    assert invoice_service.open_total_rappen(db, inv) == 500
    after = reminder_pdf.build_data(db, proposed, inv)
    assert preview["amount"] == after["amount"] == reminder_pdf.invoice_pdf._amount_display(500)
