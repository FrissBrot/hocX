"""Routen der Lieferantenrechnungen (1.19 GP6): Rechte/Features, Privatpersonen-Schutz (E2 b), fremde IDs = 404,
Übernahme in den Zahlungsauftrag über die Route, gesperrte Auftragszeilen."""

from __future__ import annotations

import dataclasses
from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.core.swiss_date import swiss_today
from app.api.routes import finance_payment_orders as po_routes
from app.api.routes import finance_supplier_invoices as routes
from app.models.entities import LedgerAccount
from app.schemas import supplier_invoice as sch
from app.schemas.payment_order import PaymentOrderLineWrite
from app.services import business_partner_service
from tests.bank_setup import setup_book
from tests.factories import make_app_user, make_current_user

pytestmark = pytest.mark.serial

IBAN = "CH9300762011623852957"
TODAY = swiss_today()  # wie der Dienst (Schweizer Datum, nicht UTC)
FEATURES = frozenset({"finance", "accounting", "invoicing", "business_partners"})
MANAGE = frozenset({"finances.read", "finances.manage", "partners.read", "settings.manage"})


def _users(db, tenant):
    kassier_row = make_app_user(db, email=f"k-{tenant.id}@example.com", tenant_id=tenant.id, role_code="admin")
    kassier = make_current_user(tenant.id, user_id=kassier_row.id, features=FEATURES, permissions=MANAGE)
    reader = make_current_user(tenant.id, user_id=kassier_row.id, features=FEATURES, permissions=frozenset({"finances.read"}))
    private = make_current_user(tenant.id, user_id=kassier_row.id, features=FEATURES,
                                permissions=MANAGE | {"participants.contact_details"})
    private = dataclasses.replace(private, mfa_verified=True)
    return kassier, reader, private


def _payload(db, book, partner, *, amount=12_000, ref="R-1"):
    account = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == "material"))
    return sch.SupplierInvoiceWrite(
        partner_id=partner.public_id, supplier_reference=ref, invoice_date=TODAY, due_date=TODAY + timedelta(days=30), iban=IBAN,
        lines=[sch.SupplierInvoiceLineWrite(description="Material", amount_rappen=amount, expense_account_id=account.public_id)],
    )


def _call(fn, **kw):
    return fn(**kw)


def test_rights_features_and_private_masking(db):
    tenant, bank, book, _admin = setup_book(db, "GP6 Routen")
    kassier, reader, private = _users(db, tenant)
    person = business_partner_service.create(db, tenant_id=tenant.id, kind="person", values={
        "first_name": "Pia", "last_name": "Muster", "postal_code": "9000", "town": "St. Gallen", "iban": IBAN}, roles={"supplier"}, actor=None)
    created = routes.create_supplier_invoice(payload=_payload(db, book, person), book=None, db=db, user=private)
    captured = routes.capture_supplier_invoice(invoice_id=created.id, db=db, user=kassier)
    assert captured.status == "open" and captured.address_hidden and captured.creditor_iban is None and captured.creditor_town is None
    # mit Kontaktdaten-Recht + MFA sichtbar
    shown = routes.get_supplier_invoice(invoice_id=created.id, db=db, user=private)
    assert not shown.address_hidden and shown.creditor_iban == IBAN and shown.creditor_town == "St. Gallen"
    # Leser liest, schreibt nicht
    listing = routes.list_supplier_invoices(book=None, filter="open", partner=None, q=None, limit=50, offset=0, db=db, user=reader)
    assert listing.summary.open_count == 1 and listing.summary.open_rappen == 12_000 and listing.items[0].id == created.id
    with pytest.raises(HTTPException) as exc:
        routes.capture_supplier_invoice(invoice_id=created.id, db=db, user=reader)
    assert exc.value.status_code == 403
    # ohne Feature business_partners: gesperrt
    no_feature = dataclasses.replace(kassier, current_tenant_features=frozenset({"finance", "accounting"}))
    with pytest.raises(HTTPException) as exc:
        routes.list_supplier_invoices(book=None, filter="open", partner=None, q=None, limit=50, offset=0, db=db, user=no_feature)
    assert exc.value.status_code in (402, 403)
    # Übernahme einer Privatperson ohne Recht verweigert, mit Recht möglich; Auftragszeile maskiert für Kasse ohne Recht
    check = routes.payment_check(payload=sch.PaymentTakeoverWrite(invoice_ids=[created.id]), db=db, user=kassier)
    assert "contact_details_required" in check[0].issues
    takeover = sch.PaymentTakeoverWrite(invoice_ids=[created.id], title="Dez", debtor_name="Verein", debtor_iban=IBAN)
    with pytest.raises(HTTPException) as exc:
        routes.take_into_payment_order(payload=takeover, book=None, db=db, user=kassier)
    assert exc.value.detail["code"] == "issue_contact_details_required"
    result = routes.take_into_payment_order(payload=takeover, book=None, db=db, user=private)
    assert result.added == 1 and result.total_rappen == 12_000
    order = po_routes.get_payment_order(order_id=result.order_id, db=db, user=kassier)
    assert order.lines[0].address_hidden and order.lines[0].creditor_iban == "" and order.lines[0].supplier_invoice_number
    with pytest.raises(HTTPException) as exc:
        po_routes.export_pain001(order_id=result.order_id, db=db, user=kassier)
    assert exc.value.status_code == 403
    # Zeile gesperrt: Ändern über die Route abgelehnt
    line_payload = PaymentOrderLineWrite(creditor_name="X", creditor_postal_code="1", creditor_town="Y", creditor_iban=IBAN, amount_rappen=1)
    with pytest.raises(HTTPException) as exc:
        po_routes.update_payment_order_line(order_id=result.order_id, line_id=order.lines[0].id, payload=line_payload, db=db, user=private)
    assert exc.value.detail["code"] == "supplier_line_locked"


def test_foreign_tenant_ids_are_404(db):
    tenant_a, _bank_a, book_a, _ = setup_book(db, "GP6 Routen A")
    tenant_b, _bank_b, _book_b, _ = setup_book(db, "GP6 Routen B")
    kassier_a, _r, _p = _users(db, tenant_a)
    kassier_b, _r2, _p2 = _users(db, tenant_b)
    company = business_partner_service.create(db, tenant_id=tenant_a.id, kind="organization", values={
        "name": "Druck AG", "postal_code": "8000", "town": "Zürich", "iban": IBAN}, roles={"supplier"}, actor=None)
    created = routes.create_supplier_invoice(payload=_payload(db, book_a, company), book=None, db=db, user=kassier_a)
    for fn in (routes.get_supplier_invoice, routes.capture_supplier_invoice, routes.delete_supplier_invoice):
        with pytest.raises(HTTPException) as exc:
            fn(invoice_id=created.id, db=db, user=kassier_b)
        assert exc.value.status_code == 404
    # Partner des anderen Mandanten nicht wählbar
    with pytest.raises(HTTPException) as exc:
        routes.create_supplier_invoice(payload=_payload(db, book_a, company), book=None, db=db, user=kassier_b)
    assert exc.value.status_code in (404, 422)


def test_four_eyes_setting_and_approval_route(db):
    tenant, _bank, book, _admin = setup_book(db, "GP6 Routen Vier")
    kassier, _reader, _private = _users(db, tenant)
    second_row = make_app_user(db, email=f"z-{tenant.id}@example.com", tenant_id=tenant.id, role_code="admin")
    second = make_current_user(tenant.id, user_id=second_row.id, features=FEATURES, permissions=MANAGE)
    no_settings = make_current_user(tenant.id, user_id=second_row.id, features=FEATURES, permissions=MANAGE - {"settings.manage"})
    with pytest.raises(HTTPException):
        routes.put_settings(payload=sch.SupplierInvoiceSettings(four_eyes=True), book=None, db=db, user=no_settings)
    assert routes.put_settings(payload=sch.SupplierInvoiceSettings(four_eyes=True), book=None, db=db, user=kassier).four_eyes
    company = business_partner_service.create(db, tenant_id=tenant.id, kind="organization", values={
        "name": "Holz AG", "postal_code": "8000", "town": "Zürich", "iban": IBAN}, roles={"creditor"}, actor=None)
    created = routes.create_supplier_invoice(payload=_payload(db, book, company), book=None, db=db, user=kassier)
    captured = routes.capture_supplier_invoice(invoice_id=created.id, db=db, user=kassier)
    assert captured.needs_approval and not captured.can_approve
    with pytest.raises(HTTPException) as exc:
        routes.approve_supplier_invoice(invoice_id=created.id, db=db, user=kassier)
    assert exc.value.detail["code"] == "four_eyes_self"
    approved = routes.approve_supplier_invoice(invoice_id=created.id, db=db, user=second)
    assert approved.approved and not approved.needs_approval


def test_private_supplier_payment_fields_untouched_without_right(db):
    """Security-Review M1/N1: ohne Kontaktdaten-Recht weder IBAN einer Privatperson setzen noch still löschen, und die
    Texterkennung ordnet ihre IBAN nicht zu."""
    tenant, _bank, book, _admin = setup_book(db, "GP6 Routen M1")
    kassier, _reader, private = _users(db, tenant)
    person = business_partner_service.create(db, tenant_id=tenant.id, kind="person", values={
        "first_name": "Pia", "last_name": "Muster", "postal_code": "9000", "town": "St. Gallen", "iban": IBAN}, roles={"supplier"}, actor=None)
    created = routes.create_supplier_invoice(payload=_payload(db, book, person), book=None, db=db, user=private)
    assert created.creditor_iban == IBAN
    # Kasse ohne Recht speichert den Entwurf (Formular schickt iban=null bzw. eine fremde IBAN): bleibt unverändert
    for iban in (None, "CH5604835012345678009"):
        payload = _payload(db, book, person).model_copy(update={"iban": iban, "lock_version": None})
        routes.update_supplier_invoice(invoice_id=created.id, payload=payload, db=db, user=kassier)
        assert routes.get_supplier_invoice(invoice_id=created.id, db=db, user=private).creditor_iban == IBAN
    # neuer Entwurf ohne Recht: keine IBAN übernommen
    other = routes.create_supplier_invoice(payload=_payload(db, book, person, ref="R-2"), book=None, db=db, user=kassier)
    assert routes.get_supplier_invoice(invoice_id=other.id, db=db, user=private).creditor_iban is None
    assert routes._supplier_by_iban(db, kassier, IBAN) is None
    assert routes._supplier_by_iban(db, private, IBAN).id == person.id


def test_routes_discount_write_off_and_input_vat_report(db):
    """1.19 GP6b über die Routen: Zahlung mit Skonto (nur zur Restzahlung), Abschreibung, Vorsteuer-Auswertung."""
    tenant, bank, book, _admin = setup_book(db, "GP6b Routen")
    kassier, reader, _private = _users(db, tenant)
    company = business_partner_service.create(db, tenant_id=tenant.id, kind="organization", values={
        "name": "Skonto AG", "postal_code": "8000", "town": "Zürich", "iban": IBAN}, roles={"supplier"}, actor=None)
    payload = _payload(db, book, company, amount=10_000).model_copy(update={"discount_bp": 200, "discount_until": TODAY + timedelta(days=10)})
    created = routes.create_supplier_invoice(payload=payload, book=None, db=db, user=kassier)
    captured = routes.capture_supplier_invoice(invoice_id=created.id, db=db, user=kassier)
    assert captured.skonto_today_rappen == 200 and captured.discount_bp == 200
    account_id = db.scalar(select(LedgerAccount.public_id).where(LedgerAccount.finance_account_id == bank.id))
    from app.models.entities import FinanceAccount

    money_account = db.get(FinanceAccount, bank.id).public_id
    assert account_id is not None
    with pytest.raises(HTTPException) as exc:
        routes.add_supplier_payment(invoice_id=created.id, payload=sch.SupplierInvoicePaymentWrite(
            amount_rappen=5_000, paid_on=TODAY, finance_account_id=money_account, discount_rappen=200), db=db, user=kassier)
    assert exc.value.detail["code"] == "discount_not_rest"
    paid = routes.add_supplier_payment(invoice_id=created.id, payload=sch.SupplierInvoicePaymentWrite(
        amount_rappen=9_800, paid_on=TODAY, finance_account_id=money_account, discount_rappen=200), db=db, user=kassier)
    assert paid.status == "paid" and paid.discount_total_rappen == 200 and {p.kind for p in paid.payments} == {"payment", "discount"}
    # zweite Rechnung: teilbezahlt, Rest abschreiben
    other = routes.create_supplier_invoice(payload=_payload(db, book, company, amount=5_000, ref="R-2"), book=None, db=db, user=kassier)
    routes.capture_supplier_invoice(invoice_id=other.id, db=db, user=kassier)
    routes.add_supplier_payment(invoice_id=other.id, payload=sch.SupplierInvoicePaymentWrite(
        amount_rappen=4_000, paid_on=TODAY, finance_account_id=money_account), db=db, user=kassier)
    with pytest.raises(HTTPException):
        routes.write_off_supplier_invoice(invoice_id=other.id, payload=sch.SupplierInvoiceWriteOff(reason="x"), db=db, user=reader)
    written = routes.write_off_supplier_invoice(invoice_id=other.id, payload=sch.SupplierInvoiceWriteOff(reason="Lieferant verzichtet"),
                                                db=db, user=kassier)
    assert written.status == "paid" and written.write_off_rappen == 1_000
    report = routes.input_vat_report(date_from=TODAY.replace(month=1, day=1), date_to=TODAY.replace(month=12, day=31), book=None,
                                     db=db, user=reader)
    assert report.rows == [] and report.vat_rappen == 0  # Buch ohne MWST


def test_manual_discount_off_terms_needs_step_up(db):
    """Security-Review GP6b: Skonto abweichend von der Bedingung wirkt wie eine Abschreibung und verlangt frische Bestätigung."""
    from datetime import UTC, datetime

    from app.models.entities import FinanceAccount

    tenant, bank, book, _admin = setup_book(db, "GP6b StepUp")
    kassier, _reader, _private = _users(db, tenant)
    stale = dataclasses.replace(kassier, auth_time=datetime(2020, 1, 1, tzinfo=UTC))
    company = business_partner_service.create(db, tenant_id=tenant.id, kind="organization", values={
        "name": "Ohne Skonto AG", "postal_code": "8000", "town": "Zürich", "iban": IBAN}, roles={"supplier"}, actor=None)
    created = routes.create_supplier_invoice(payload=_payload(db, book, company, amount=10_000), book=None, db=db, user=kassier)
    routes.capture_supplier_invoice(invoice_id=created.id, db=db, user=kassier)
    money_account = db.get(FinanceAccount, bank.id).public_id
    with pytest.raises(HTTPException) as exc:
        routes.add_supplier_payment(invoice_id=created.id, payload=sch.SupplierInvoicePaymentWrite(
            amount_rappen=8_000, paid_on=TODAY, finance_account_id=money_account, discount_rappen=2_000), db=db, user=stale)
    assert exc.value.status_code == 403
