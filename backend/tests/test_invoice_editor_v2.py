"""Rechnungs-Editor v2 (F4/Paket 10): Entwurfs-Datum, Empfänger-Picker (keine Kontaktdaten-Leckage),
Tab-Zähler und Versand-Spalte der Liste. Mandantentrennung und Rechteprüfung inklusive.
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import finance_invoices as routes
from app.models.entities import AppUser, Invoice, InvoiceDelivery, PersonContact, TenantOrganizationDetails
from app.schemas import finance_invoice as sch
from app.services import finance_book_service, invoice_service, ledger_service
from tests.factories import (
    GRANDFATHERED_FEATURES,
    make_app_user,
    make_current_user,
    make_finance_account,
    make_tenant,
)

pytestmark = pytest.mark.serial

FEATURES = frozenset({"finance", "accounting", "invoicing"} | set(GRANDFATHERED_FEATURES))
QR_IBAN = "CH4431999123000889012"


def _setup(db, name: str):
    tenant = make_tenant(db, name, features=(*GRANDFATHERED_FEATURES, "finance", "accounting", "invoicing"))
    admin_user = make_app_user(db, email=f"admin-{name}@example.com", tenant_id=tenant.id, role_code="admin")
    admin = make_current_user(tenant.id, role="admin", user_id=admin_user.id, features=FEATURES)
    make_finance_account(db, tenant.id, "Bank")
    book = finance_book_service.ensure_default(db, tenant.id)
    ledger_service.ensure_chart(db, book.id)
    book.qr_iban = QR_IBAN
    db.add(TenantOrganizationDetails(
        tenant_id=tenant.id, street="Rue du Lac", house_number="12", postal_code="2501",
        city="Biel", country="CH", iban=QR_IBAN, bank_name="Testbank",
    ))
    db.flush()
    return tenant, book, admin


def _income_pid(db, book_id: int):
    from app.models.entities import LedgerAccount

    return db.scalar(select(LedgerAccount.public_id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == "member_fees"))


def _draft(db, book, admin, *, recipient=None, draft_issue_date=None, amount_rappen=12000):
    payload = sch.InvoiceCreate(
        third_party=None if recipient else sch.ThirdPartyRecipient(
            name="Pia Muster", street="Marktgasse", building_number="28",
            postal_code="9400", town="Rorschach", country="CH", email="pia@example.org",
        ),
        recipient_user_id=recipient,
        currency="CHF", message="Beitrag 2027", draft_issue_date=draft_issue_date,
        lines=[sch.InvoiceLineWrite(description="Beitrag", quantity=1, unit_rappen=amount_rappen, income_account_id=_income_pid(db, book.id))],
    )
    return routes.create_invoice(payload, book=None, db=db, user=admin)


def _invoice(db, read):
    return db.scalar(select(Invoice).where(Invoice.public_id == read.id))


# --- Entwurfs-Datum ----------------------------------------------------------------------------

def test_draft_issue_date_persists_through_create_update_and_issue(db):
    tenant, book, admin = _setup(db, "Datum A")
    planned = date(2027, 1, 5)
    read = _draft(db, book, admin, draft_issue_date=planned)
    assert read.draft_issue_date == planned

    # Ändern des geplanten Datums im Entwurf.
    changed = date(2027, 1, 10)
    routes.update_invoice(read.id, sch.InvoiceUpdate(draft_issue_date=changed, set_draft_issue_date=True), db=db, user=admin)
    invoice = _invoice(db, read)
    assert invoice.draft_issue_date == changed

    # Ausstellen ohne ausdrückliches Datum übernimmt das Entwurfs-Datum.
    routes.issue_invoice(read.id, sch.IssueRequest(), db=db, user=admin)
    invoice = _invoice(db, read)
    assert invoice.issue_date == changed
    assert invoice.due_date == changed + timedelta(days=book.payment_terms_days or 30)


def test_issue_explicit_date_overrides_draft_date(db):
    tenant, book, admin = _setup(db, "Datum B")
    read = _draft(db, book, admin, draft_issue_date=date(2027, 1, 5))
    routes.issue_invoice(read.id, sch.IssueRequest(issue_date=date(2027, 2, 2)), db=db, user=admin)
    invoice = _invoice(db, read)
    assert invoice.issue_date == date(2027, 2, 2)


def test_update_without_flag_keeps_draft_date(db):
    tenant, book, admin = _setup(db, "Datum C")
    read = _draft(db, book, admin, draft_issue_date=date(2027, 1, 5))
    # Ohne set_draft_issue_date bleibt das Datum unangetastet (z. B. reines Positions-Update).
    routes.update_invoice(read.id, sch.InvoiceUpdate(message="Neu"), db=db, user=admin)
    invoice = _invoice(db, read)
    assert invoice.draft_issue_date == date(2027, 1, 5)


# --- Empfänger-Picker: Flags, Mandantentrennung, keine Leckage ---------------------------------

def test_recipients_lists_members_with_flags_and_tenant_isolation(db):
    tenant, book, admin = _setup(db, "Picker A")
    with_addr = make_app_user(db, email="addr@picker-a.example.com", tenant_id=tenant.id, role_code="reader")
    db.add(PersonContact(user_id=with_addr.id, tenant_id=tenant.id, street="Seeweg 7", zip="6005", town="Luzern", country="CH"))
    mail_only = make_app_user(db, email="mail@picker-a.example.com", tenant_id=tenant.id, role_code="reader")
    neither = AppUser(tenant_id=tenant.id, email=None, login_enabled=False, first_name="Nina", last_name="Ohne",
                      display_name="Nina Ohne", is_active=True)
    db.add(neither)
    db.flush()

    # Fremder Mandant: dessen Mitglied darf nie auftauchen.
    other = make_app_user(db, email="foreign@picker-b.example.com", role_code="reader")

    options = routes.list_invoice_recipients(db=db, user=admin)
    by_id = {str(o.id): o for o in options}
    assert str(with_addr.public_id) in by_id and str(mail_only.public_id) in by_id and str(neither.public_id) in by_id
    assert str(other.public_id) not in by_id

    assert by_id[str(with_addr.public_id)].has_address is True
    assert by_id[str(with_addr.public_id)].has_email is True
    assert by_id[str(mail_only.public_id)].has_address is False
    assert by_id[str(mail_only.public_id)].has_email is True
    assert by_id[str(neither.public_id)].has_address is False
    assert by_id[str(neither.public_id)].has_email is False

    # Keine Kontaktdaten-Leckage: die Option trägt nur Name + Ja/Nein, keinen Adress-/E-Mail-Inhalt.
    fields = set(options[0].model_dump().keys())
    assert fields == {"id", "display_name", "has_address", "has_email"}


def test_recipients_requires_finances_manage(db):
    tenant, book, admin = _setup(db, "Picker C")
    reader_user = make_app_user(db, email="reader@picker-c.example.com", tenant_id=tenant.id, role_code="reader")
    reader = make_current_user(tenant.id, role="reader", user_id=reader_user.id, features=FEATURES)
    with pytest.raises(HTTPException) as exc:
        routes.list_invoice_recipients(db=db, user=reader)
    assert exc.value.status_code == 403


# --- Liste: Tab-Zähler und Versand-Spalte ------------------------------------------------------

def test_summary_tab_counts(db):
    tenant, book, admin = _setup(db, "Zaehler A")
    _draft(db, book, admin)  # Entwurf 1
    _draft(db, book, admin)  # Entwurf 2
    draft_read = _draft(db, book, admin)
    routes.issue_invoice(draft_read.id, sch.IssueRequest(), db=db, user=admin)

    result = routes.list_invoices(db=db, user=admin)
    assert result.summary.all_count == 3
    assert result.summary.status_counts.get("draft") == 2
    assert result.summary.status_counts.get("issued") == 1
    assert result.summary.status_counts.get("paid", 0) == 0


def test_list_delivery_channel(db):
    tenant, book, admin = _setup(db, "Versand A")
    member = make_app_user(db, email="m@versand-a.example.com", tenant_id=tenant.id, role_code="reader")
    draft_read = _draft(db, book, admin, recipient=member.public_id)
    issued = _invoice(db, draft_read)
    routes.issue_invoice(draft_read.id, sch.IssueRequest(), db=db, user=admin)

    # Ausgestellte Mitglieder-Rechnung ohne Versand: erscheint in «Meine Rechnungen» → «app».
    items = {str(i.id): i for i in routes.list_invoices(db=db, user=admin).invoices}
    assert items[str(issued.public_id)].delivery_channel == "app"

    # Nach einem E-Mail-Versand: «email»; ein späterer Druck gewinnt (jüngster Versand).
    db.add(InvoiceDelivery(tenant_id=tenant.id, invoice_id=issued.id, channel="email", to_address="m@versand-a.example.com", status="sent"))
    db.flush()
    items = {str(i.id): i for i in routes.list_invoices(db=db, user=admin).invoices}
    assert items[str(issued.public_id)].delivery_channel == "email"

    db.add(InvoiceDelivery(tenant_id=tenant.id, invoice_id=issued.id, channel="print", to_address="", status="sent"))
    db.flush()
    items = {str(i.id): i for i in routes.list_invoices(db=db, user=admin).invoices}
    assert items[str(issued.public_id)].delivery_channel == "print"


def test_closed_filter_returns_only_cancelled_and_credited(db):
    tenant, book, admin = _setup(db, "Closed A")
    kept = _draft(db, book, admin)
    routes.issue_invoice(kept.id, sch.IssueRequest(), db=db, user=admin)
    cancelled = _draft(db, book, admin)
    routes.issue_invoice(cancelled.id, sch.IssueRequest(), db=db, user=admin)
    routes.cancel_invoice(cancelled.id, sch.CancelRequest(reason="Fehler"), db=db, user=admin)
    credited = _draft(db, book, admin)
    routes.issue_invoice(credited.id, sch.IssueRequest(), db=db, user=admin)
    routes.credit_invoice(credited.id, sch.CreditRequest(amount_rappen=credited.total_rappen, reason="Ganz"), db=db, user=admin)

    statuses = {i.status for i in routes.list_invoices(closed=True, db=db, user=admin).invoices}
    assert statuses == {"cancelled", "credited"}


def test_settings_expose_reminder_after_days(db):
    tenant, book, admin = _setup(db, "Reminder A")
    # Standard eines neuen Buchs ist [10, 30]; der Editor zeigt damit die echten Termine.
    settings = routes.get_invoice_settings(book=None, db=db, user=admin)
    assert settings.reminder_after_days == [10, 30]
    book.reminder_after_days = [14, 28]
    db.flush()
    assert routes.get_invoice_settings(book=None, db=db, user=admin).reminder_after_days == [14, 28]


# --- Dateiname im Content-Disposition-Header ---------------------------------------------------

@pytest.mark.parametrize("prefix", ["€-", 'R"x', "R\r\nX: 1", "Ж"])
def test_invoice_pdf_filename_is_header_safe(db, monkeypatch, prefix):
    """Das Nummern-Präfix ist freier Text (max. 16 Zeichen). Es landet im Dateinamen der PDF-Antwort:
    Zeichen ausserhalb von Latin-1 lassen die Antwort mit UnicodeEncodeError (500) scheitern, Anführungszeichen
    und Zeilenumbrüche brechen den Header auf."""
    from app.documents import invoice_pdf

    tenant, book, admin = _setup(db, "Dateiname")
    read = _draft(db, book, admin)
    book.invoice_prefix = prefix
    db.flush()
    routes.issue_invoice(read.id, sch.IssueRequest(), db=db, user=admin)
    assert _invoice(db, read).number.startswith(prefix)
    monkeypatch.setattr(invoice_pdf, "render_invoice_pdf", lambda _db, _invoice: (b"%PDF-1.4", "sha"))

    response = routes.invoice_pdf_route(read.id, db=db, user=admin)

    disposition = response.headers["content-disposition"]
    assert "\r" not in disposition and "\n" not in disposition
    assert disposition.count('"') == 2
    disposition.encode("latin-1")


def test_invoice_dispatch_with_line_break_in_prefix_does_not_loop_forever(db, monkeypatch):
    """Ein Zeilenumbruch im Nummern-Präfix landet im Betreff/Anhangnamen: ``EmailMessage`` lehnt das mit
    ValueError ab, die Zeile bliebe «queued» und liefe bei jedem Durchlauf erneut in einen Fehler."""
    from app.documents import invoice_pdf
    from app.models.entities import InvoiceDelivery
    from app.notifications import email_transport, invoice_dispatch

    tenant, book, admin = _setup(db, "Versand")
    read = _draft(db, book, admin)
    book.invoice_prefix = "R\nX-"
    db.flush()
    routes.issue_invoice(read.id, sch.IssueRequest(), db=db, user=admin)
    invoice = _invoice(db, read)
    delivery = InvoiceDelivery(tenant_id=tenant.id, invoice_id=invoice.id, channel="email", to_address="pia@example.org")
    db.add(delivery)
    db.flush()
    monkeypatch.setattr(invoice_pdf, "render_invoice_pdf", lambda _db, _invoice: (b"%PDF-1.4", invoice.pdf_sha256))
    config = email_transport.EmailConfig(
        host="localhost", port=25, security="none", username=None, password=None,
        from_address="hocx@example.org", from_name="hocX", link_base_url=None,
    )
    sent = []
    monkeypatch.setattr(email_transport, "send", lambda cfg, email: sent.append(email_transport._message(cfg, email)))

    assert invoice_dispatch._send_one(db, config, delivery) == "sent"
    assert delivery.status == "sent" and len(sent) == 1
    assert "\n" not in sent[0]["Subject"]


def test_settings_reject_control_characters_in_prefix():
    with pytest.raises(ValueError):
        sch.InvoiceSettingsWrite(invoice_prefix="R\nX-")
    assert sch.InvoiceSettingsWrite(invoice_prefix="Ü-€").invoice_prefix == "Ü-€"
