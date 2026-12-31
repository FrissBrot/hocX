"""Design 1.19 «Offene Posten Kreditoren»: Anzahl je Reiter, Dublette mit Erfassungsdatum, Partner in der Übernahme-Prüfung.
Die Zahlen werden hier unabhängig aus den angelegten Rechnungen nachgezählt (fremder Mandant zählt nie mit)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.api.routes import finance_supplier_invoices as routes
from app.core.swiss_date import swiss_today
from app.models.entities import LedgerAccount
from app.schemas import supplier_invoice as sch
from app.services import business_partner_service
from tests.bank_setup import setup_book
from tests.factories import make_app_user, make_current_user

pytestmark = pytest.mark.serial

IBAN = "CH9300762011623852957"
TODAY = swiss_today()
FEATURES = frozenset({"finance", "accounting", "invoicing", "business_partners"})
MANAGE = frozenset({"finances.read", "finances.manage", "partners.read", "settings.manage"})


def _kassier(db, tenant):
    row = make_app_user(db, email=f"kc-{tenant.id}@example.com", tenant_id=tenant.id, role_code="admin")
    return make_current_user(tenant.id, user_id=row.id, features=FEATURES, permissions=MANAGE)


def _payload(db, book, partner, *, ref: str, amount: int = 12_000):
    account = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == "material"))
    return sch.SupplierInvoiceWrite(
        partner_id=partner.public_id, supplier_reference=ref, invoice_date=TODAY, due_date=TODAY + timedelta(days=30), iban=IBAN,
        lines=[sch.SupplierInvoiceLineWrite(description="Material", amount_rappen=amount, expense_account_id=account.public_id)],
    )


def _list(db, user, filter_="open"):
    return routes.list_supplier_invoices(book=None, filter=filter_, partner=None, q=None, limit=50, offset=0, db=db, user=user)


def test_filter_counts_duplicate_and_check_partner(db):
    tenant, _bank, book, _admin = setup_book(db, "Kreditoren Reiter")
    other_tenant, _bank_b, other_book, _ = setup_book(db, "Kreditoren Reiter B")
    kassier = _kassier(db, tenant)
    other = _kassier(db, other_tenant)
    company = business_partner_service.create(db, tenant_id=tenant.id, kind="organization", values={
        "name": "Druck AG", "postal_code": "8000", "town": "Zürich", "iban": IBAN}, roles={"supplier"}, actor=None)
    other_company = business_partner_service.create(db, tenant_id=other_tenant.id, kind="organization", values={
        "name": "Fremd AG", "postal_code": "8000", "town": "Zürich", "iban": IBAN}, roles={"supplier"}, actor=None)

    # zwei erfasst (eine davon im Auftrag), ein Entwurf; im fremden Mandanten eine erfasste
    open_a = routes.create_supplier_invoice(payload=_payload(db, book, company, ref="A-1"), book=None, db=db, user=kassier)
    routes.capture_supplier_invoice(invoice_id=open_a.id, db=db, user=kassier)
    open_b = routes.create_supplier_invoice(payload=_payload(db, book, company, ref="A-2", amount=5_050), book=None, db=db, user=kassier)
    routes.capture_supplier_invoice(invoice_id=open_b.id, db=db, user=kassier)
    routes.take_into_payment_order(payload=sch.PaymentTakeoverWrite(
        invoice_ids=[open_b.id], title="Lieferanten", debtor_name="Organisation", debtor_iban=IBAN), book=None, db=db, user=kassier)
    routes.create_supplier_invoice(payload=_payload(db, book, company, ref="A-3"), book=None, db=db, user=kassier)
    foreign = routes.create_supplier_invoice(payload=_payload(db, other_book, other_company, ref="F-1"), book=None, db=db, user=other)
    routes.capture_supplier_invoice(invoice_id=foreign.id, db=db, user=other)

    counts = _list(db, kassier).filter_counts
    # nachgezählt: offen = A-1 + A-2 (auch die im Auftrag), im Auftrag = A-2, Entwurf = A-3, alle = 3
    assert counts == {"open": 2, "in_order": 1, "paid": 0, "draft": 1, "cancelled": 0, "all": 3}
    # Suche ändert die Reiter-Zahlen nicht, nur die Zeilen
    searched = routes.list_supplier_invoices(book=None, filter="open", partner=None, q="A-1", limit=50, offset=0, db=db, user=kassier)
    assert searched.filter_counts == counts and [item.id for item in searched.items] == [open_a.id]
    assert _list(db, other).filter_counts == {"open": 1, "in_order": 0, "paid": 0, "draft": 0, "cancelled": 0, "all": 1}

    # Dublette: Entwurf mit derselben Rechnungsnummer zeigt Nummer und Erfassungsdatum der erfassten Rechnung
    dup = routes.create_supplier_invoice(payload=_payload(db, book, company, ref="A-1"), book=None, db=db, user=kassier)
    shown = routes.get_supplier_invoice(invoice_id=dup.id, db=db, user=kassier)
    first = routes.get_supplier_invoice(invoice_id=open_a.id, db=db, user=kassier)
    assert shown.duplicate_of == {"id": str(open_a.id), "number": first.number, "captured_on": TODAY.isoformat()}

    # Übernahme-Prüfung nennt den Geschäftspartner (Weg «Partner ergänzen»)
    check = routes.payment_check(payload=sch.PaymentTakeoverWrite(invoice_ids=[open_a.id]), db=db, user=kassier)
    assert check[0].partner_id == company.public_id and check[0].open_rappen == 12_000
