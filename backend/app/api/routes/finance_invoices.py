"""Rechnungen mit QR-Code (F4, 1.18), buch-fähig.

Lesen: ``finances.read`` + Feature ``invoicing``. Schreiben: ``finances.manage`` + Feature
``invoicing`` (Schalter an). Alle Abrufe laufen im aktiven Buch (``?book=``). Adressen von Personen
sieht die Kasse im Entwurf/Detail nur mit ``participants.contact_details``; sonst «Adresse vorhanden ✓».
Dasselbe Recht schützt das gerenderte PDF und den Sammeldruck (dort steht die Adresse im Klartext):
ist die Rechnung an ein Mitglied adressiert, verlangen ``…/pdf`` und ``…/print``
``participants.contact_details`` (MFA). Der Snapshot entsteht serverseitig, umgeht das
Kontaktdaten-Recht aber nirgends; der Mailversand bleibt möglich (der Loop schickt nur an die Person
selbst).

``/me/invoices`` zeigt der Person ihre eigenen Rechnungen (Feature des Mandanten, kein Finanzrecht);
eine fremde ID ergibt 404 ohne Existenz-Orakel.
"""

from __future__ import annotations

import io
import uuid
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.core.storage import _content_disposition
from app.core.swiss_date import swiss_today
from app.documents import invoice_pdf
from app.models.project_entities import Project
from app.models.entities import (
    AppUser,
    DuesRun,
    Event,
    FinanceBook,
    Invoice,
    InvoiceDelivery,
    InvoiceLine,
    InvoicePayment,
    InvoiceReminder,
    LedgerAccount,
    PersonContact,
)
from app.schemas import finance_invoice as sch
from app.services import (
    credit_balance_service,
    finance_book_service,
    finance_confirm,
    finance_project_service,
    invoice_service,
    invoice_vat_service,
    person_contact_service,
    public_id_service,
    qr_bill,
)
from app.services.audit_service import AuditService
from app.services.participant_service import ParticipantService

router = APIRouter()


def _pdf_disposition(invoice: Invoice) -> dict[str, str]:
    """Dateiname der Rechnungs-PDF. Die Nummer enthält das frei wählbare Präfix des Buchs: Steuerzeichen
    (Header-Aufbruch) entfallen, Zeichen ausserhalb von ASCII gehen nur im codierten ``filename*`` mit
    (sonst scheitert die Antwort beim Kodieren des Headers)."""
    number = "".join(char for char in (invoice.number or "Rechnung") if char.isprintable()).replace("/", "-")
    return _content_disposition(f"{number.strip() or 'Rechnung'}.pdf", False)
audit = AuditService()
participant_service = ParticipantService()


def _resolve_book_id(db: Session, tenant_id: int, book: uuid.UUID | None, *, create: bool = False) -> int:
    try:
        return finance_book_service.resolve_book_id(db, tenant_id, book, create_default=create)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc


def _error(exc: invoice_service.InvoiceError, status_code: int = 409) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


def _db_error(exc: Exception) -> HTTPException:
    text = str(getattr(exc, "orig", exc))
    if "HX001" in text or "fiscal_year_closed" in text:
        return HTTPException(status_code=409, detail={"code": "fiscal_year_closed", "message": "Geschäftsjahr geschlossen"})
    if "HX015" in text or "vat_period_settled" in text:  # Trigger hocx_vat_settled_guard (2230)
        return HTTPException(status_code=409, detail={"code": "vat_period_settled", "message": "MWST-Periode abgerechnet"})
    if "HX006" in text or "invoice_immutable" in text:
        return HTTPException(status_code=409, detail={"code": "immutable", "message": "Rechnung ist unveränderlich"})
    if ("invoice_vat_" in text or "finance_book_vat_" in text or "invoice_rounding_" in text or "invoice_payment_split_" in text
            or "invoice_payment_vat_" in text):
        # MWST-Invariante verletzt (Trigger hocx_invoice_vat_check / hocx_finance_book_vat_check, 1.19 MW)
        return HTTPException(status_code=409, detail={"code": "vat_inconsistent", "message": "MWST-Angaben widersprüchlich"})
    if "uq_invoice_reference" in text:
        return HTTPException(status_code=409, detail={"code": "reference_conflict", "message": "Referenz-Konflikt"})
    return HTTPException(status_code=409, detail={"code": "conflict", "message": "Konflikt"})


def _invoice_or_404(db: Session, user: CurrentUser, invoice_id: uuid.UUID) -> Invoice:
    invoice = public_id_service.get_by_public_id(db, Invoice, invoice_id, tenant_id=user.current_tenant_id)
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


def _require_partner_right(user: CurrentUser) -> None:
    """Rechnung an Geschäftspartner (GP3): zusätzlich Lesen der Partner und Feature ``business_partners``."""
    require_permission(user, P.PARTNERS_READ)
    require_feature(user, F.BUSINESS_PARTNERS)


def _subject_internal(db: Session, user: CurrentUser, public_id: uuid.UUID | None) -> int | None:
    """«Betrifft Mitglied» (1.19 Design Nr. 54): Mitglied des eigenen Mandanten; fremd/unbekannt = 422 wie im Dienst."""
    if public_id is None:
        return None
    member = public_id_service.get_by_public_id(db, AppUser, public_id, tenant_id=user.current_tenant_id)
    if member is None:
        raise HTTPException(status_code=422, detail={"code": "subject_not_found", "message": "Mitglied nicht gefunden."})
    return member.id


def _audit_partner_set(db: Session, user: CurrentUser, invoice: Invoice) -> None:
    # Nur IDs (keine Namen/Adressen), Stil wie finance_invoice.* (Bau-Prüfung 2.4)
    audit.log(db, action="finance_invoice.recipient_partner_set", actor=user, entity_type="invoice",
              entity_id=invoice.id, details={"partner_id": invoice.partner_id}, commit=False)


def _require_address_right(invoice: Invoice, user: CurrentUser) -> None:
    """Das gerenderte PDF (Brief + QR-Zahlteil «Zahlbar durch») enthält die volle Empfängeradresse.
    Ist sie eine geschützte Kontaktadresse (Mitglied, Privatperson als Geschäftspartner, eingetippte
    Dritt-Adresse; GP-02, Entscheid E2 b), darf sie nur mit ``participants.contact_details`` und
    zweitem Faktor herausgegeben werden, genau wie im Lesemodell. Firmen als Geschäftspartner brauchen
    das Recht nicht. Der Versand per Mail bleibt möglich (der Loop schickt nur an den Empfänger selbst)."""
    if invoice_service.address_protected(invoice):
        _require_contact_details(user)


def _require_contact_details(user: CurrentUser) -> None:
    # Wie person_contact_service.require_contact_details (Recht + zweiter Faktor), hier ausgeschrieben,
    # damit die Rechte-Übersicht (route-map.json) die Prüfung sieht.
    require_permission(user, P.PARTICIPANTS_CONTACT_DETAILS)
    if not user.mfa_verified:
        raise HTTPException(
            status_code=403, detail={"code": "contact_details_mfa_required", "message": "Kontaktdaten nur mit zweitem Faktor"},
        )


def _address_visible(invoice: Invoice, user: CurrentUser) -> bool:
    return not invoice_service.address_protected(invoice) or (
        user.can(P.PARTICIPANTS_CONTACT_DETAILS) and bool(user.mfa_verified)
    )


def _audit_address_view(db: Session, user: CurrentUser, invoice: Invoice) -> None:
    """Ansehen einer geschützten Empfängeradresse protokollieren (ohne Werte, gedrosselt; GP-02).
    Committet - erst aufrufen, wenn die Antwort fertig gelesen ist (wie person_contact_service.audit_view)."""
    if not invoice_service.address_protected(invoice):
        return
    if invoice.partner_id is not None:
        from app.models.partner_entities import BusinessPartner
        from app.services import business_partner_service

        partner = db.scalar(
            select(BusinessPartner).where(BusinessPartner.tenant_id == invoice.tenant_id, BusinessPartner.id == invoice.partner_id)
        )
        if partner is not None and business_partner_service.is_private(partner):
            business_partner_service.audit_view(db, viewer=user, partner=partner)
            return
    if invoice.recipient_user_id is not None:
        person_contact_service.audit_view(db, viewer=user, user_id=invoice.recipient_user_id, view="invoice")
        return
    invoice_service.audit_address_view(db, viewer=user, invoice=invoice)


def _partner_block(db: Session, invoice: Invoice) -> dict:
    """Mahnsperre über den Zahler (1.19 M-a) sichtbar machen, damit eine ausbleibende Mahnung erklärt ist."""
    if invoice.partner_id is None:
        return {}
    from app.models.partner_entities import BusinessPartner

    partner = db.scalar(select(BusinessPartner).where(BusinessPartner.id == invoice.partner_id,
                                                      BusinessPartner.tenant_id == invoice.tenant_id))
    if partner is None or not partner.reminder_block_reason:
        return {}
    return {"partner_reminder_block_reason": partner.reminder_block_reason,
            "partner_reminder_block_until": partner.reminder_block_until}


def _pub(db: Session, model, internal_id: int | None) -> uuid.UUID | None:
    if internal_id is None:
        return None
    return db.scalar(select(model.public_id).where(model.id == internal_id))


# --- Lese-Zusammenbau --------------------------------------------------------------------------

def _address_read(snapshot: dict, *, visible: bool) -> sch.AddressRead:
    if not visible:
        return sch.AddressRead(name=snapshot.get("name", ""))
    return sch.AddressRead(
        name=snapshot.get("name", ""), address_extra=snapshot.get("address_extra", "") or "", street=snapshot.get("street", ""),
        building_number=snapshot.get("building_number", ""), postal_code=snapshot.get("postal_code", ""),
        town=snapshot.get("town", ""), country=snapshot.get("country", "CH"),
    )


def _subject_read(db: Session, invoice: Invoice) -> dict:
    """«Betrifft Mitglied» einer Zahler-Rechnung: ID und Anzeigename (keine Kontaktdaten)."""
    if invoice.subject_user_id is None:
        return {}
    member = db.scalar(select(AppUser).where(AppUser.tenant_id == invoice.tenant_id, AppUser.id == invoice.subject_user_id))
    if member is None:
        return {}
    return {"subject_user_id": member.public_id, "subject_name": member.display_name or ""}


def _read(db: Session, user: CurrentUser, invoice: Invoice, *, audit_view: bool = True) -> sch.InvoiceRead:
    """Lesemodell. Geschützte Empfängeradressen (``invoice_service.address_protected``) nur mit
    Kontaktdaten-Recht und zweitem Faktor; wer sie sieht, wird ohne Werte protokolliert (am Ende,
    weil das Protokoll committet)."""
    from app.models.entities import DuesRun
    from app.models.partner_entities import BusinessPartner

    address_visible = _address_visible(invoice, user)
    lines = invoice_service.lines_of(db, invoice.id)
    payments = invoice_service.payments_of(db, invoice.id)
    fees = invoice_service.fees_of(db, invoice.id)
    reminder_ids = [f.reminder_id for f in fees if f.reminder_id is not None]
    levels = dict(db.execute(select(InvoiceReminder.id, InvoiceReminder.level).where(
        InvoiceReminder.id.in_(reminder_ids), InvoiceReminder.tenant_id == invoice.tenant_id)).all()) if reminder_ids else {}
    deliveries = list(
        db.scalars(select(InvoiceDelivery).where(InvoiceDelivery.invoice_id == invoice.id).order_by(InvoiceDelivery.id))
    )
    creditor = invoice.creditor_snapshot
    result = sch.InvoiceRead(
        id=invoice.public_id,
        book_id=_pub(db, FinanceBook, invoice.book_id),
        number=invoice.number,
        status=invoice.status,
        recipient=_address_read(invoice.recipient_snapshot, visible=address_visible),
        recipient_address_visible=address_visible,
        recipient_has_address=bool(invoice.recipient_snapshot.get("has_address")),
        recipient_kind=invoice_service.recipient_kind(invoice),
        recipient_partner_id=_pub(db, BusinessPartner, invoice.partner_id),
        **_subject_read(db, invoice),
        dues_run_id=_pub(db, DuesRun, invoice.dues_run_id),
        creditor=_address_read(creditor, visible=True),
        account=creditor.get("iban", ""),
        account_type=creditor.get("iban_type", "iban"),
        currency=invoice.currency,
        total_rappen=invoice.total_rappen,
        paid_rappen=invoice.paid_rappen,
        open_rappen=invoice_service.open_from_columns(invoice),
        fees_rappen=int(invoice.fees_rappen or 0),
        fees_paid_rappen=int(invoice.fees_paid_rappen or 0),
        write_off_allowed=(invoice.status in ("issued", "partially_paid") and invoice_service.open_from_columns(invoice) > 0
                           and invoice_service.last_stage_sent(db, invoice)),
        credit_suggestions=[{"id": str(c.public_id), "amount_rappen": int(c.amount_rappen)}
                            for c in credit_balance_service.open_credits_for_invoice(db, invoice)]
        if invoice.status in ("issued", "partially_paid") else [],
        fees=[
            sch.InvoiceFeeRead(id=f.public_id, kind=f.kind, amount_rappen=int(f.amount_rappen), fee_on=f.fee_on,
                               level=levels.get(f.reminder_id), reason=f.reason, created_at=f.created_at)
            for f in fees
        ],
        issue_date=invoice.issue_date,
        due_date=invoice.due_date,
        draft_issue_date=invoice.draft_issue_date,
        service_date=invoice.service_date,
        payable_rounding_rappen=int(invoice.payable_rounding_rappen or 0),
        reference=invoice.reference,
        reference_type=invoice.reference_type,
        message=invoice.message,
        event_id=_pub(db, Event, invoice.event_id),
        project_id=_pub(db, Project, invoice.project_id),
        project_title=_project_title(db, user, invoice.project_id),
        reminder_level=invoice.reminder_level,
        reminder_block_reason=invoice.reminder_block_reason, reminder_block_until=invoice.reminder_block_until,
        **_partner_block(db, invoice),
        vat=_vat_read(invoice),
        lines=[
            sch.InvoiceLineRead(
                id=line.public_id, position=line.position, description=line.description,
                quantity=float(line.quantity), unit_rappen=int(line.unit_rappen), amount_rappen=int(line.amount_rappen),
                income_account_id=_pub(db, LedgerAccount, line.income_account_id),
                event_id=_pub(db, Event, line.event_id),
                vat_code=line.vat_code, vat_rate_bp=line.vat_rate_bp,
                billing_key=line.billing_key, billing_source=line.billing_source,
            )
            for line in lines
        ],
        timesheet_mode=invoice.timesheet_mode,
        payments=[
            sch.InvoicePaymentRead(
                id=p.public_id, amount_rappen=p.amount_rappen, paid_on=p.paid_on, source=p.source,
                auto=p.auto, note=p.note, created_at=p.created_at, fee_rappen=int(p.fee_rappen or 0),
            )
            for p in payments
        ],
        deliveries=[
            sch.InvoiceDeliveryRead(
                id=d.public_id, channel=d.channel, status=d.status, to_address=d.to_address,
                attempts=d.attempts, sent_at=d.sent_at, error_code=d.error_code, created_at=d.created_at,
            )
            for d in deliveries
        ],
    )
    if audit_view and address_visible:
        _audit_address_view(db, user, invoice)
    return result


def _vat_read(invoice: Invoice) -> sch.InvoiceVatRead | None:
    if invoice.vat_number is None:
        return None
    return sch.InvoiceVatRead(
        vat_number=invoice.vat_number, rounding_rappen=int(invoice.vat_rounding_rappen or 1),
        net_rappen=int(invoice.net_rappen or 0), vat_rappen=int(invoice.vat_rappen or 0),
        groups=[sch.InvoiceVatGroupRead(**group) for group in (invoice.vat_breakdown or [])],
        payable_rounding_rappen=int(invoice.payable_rounding_rappen or 0),
    )


# --- Einstellungen je Buch ---------------------------------------------------------------------

def _vat_settings_read(db: Session, book: FinanceBook) -> sch.VatSettingsRead:
    def rate_read(rate) -> sch.VatRateRead:
        return sch.VatRateRead(code=rate.code, label=rate.label, rate_bp=rate.rate_bp, valid_from=rate.valid_from)

    return sch.VatSettingsRead(
        enabled=book.vat_enabled, vat_number=book.vat_number,
        vat_account_id=_pub(db, LedgerAccount, book.vat_account_id),
        rounding_rappen=int(book.vat_rounding_rappen or 1),
        rates=[rate_read(r) for r in invoice_vat_service.rates_of(db, book.id)],
        current_rates=[rate_read(r) for r in invoice_vat_service.current_rates(db, book.id, swiss_today())],
        suggestions=[sch.VatRateSuggestion(code=x.code, rate_bp=x.rate_bp, valid_from=x.valid_from)
                     for x in invoice_vat_service.RATE_SUGGESTIONS],
        settled_until=book.vat_settled_until,
    )


def _settings_read(book: FinanceBook, db: Session | None = None) -> sch.InvoiceSettingsRead:
    from app.services import qr_bill
    iban_type = "none"
    if book.qr_iban:
        try:
            iban_type = "qr_iban" if qr_bill.is_qr_iban(book.qr_iban) else "iban"
        except qr_bill.QrBillError:
            iban_type = "iban"
    eff = invoice_service.effective_iban(db, book.tenant_id, book) if db is not None else None
    reminder_days = sorted({int(d) for d in (book.reminder_after_days or []) if d})[:3]
    return sch.InvoiceSettingsRead(
        qr_iban=book.qr_iban, qr_iban_type=iban_type,
        effective_iban=eff["iban"] if eff else book.qr_iban, effective_iban_source=eff["source"] if eff else ("book" if book.qr_iban else "none"),
        effective_iban_type=eff["type"] if eff else iban_type, effective_iban_error=eff["error"] if eff else None,
        invoice_prefix=book.invoice_prefix,
        payment_terms_days=book.payment_terms_days, reminder_after_days=reminder_days,
        vat=_vat_settings_read(db, book) if db is not None else None,
    )


@router.get("/finance/invoices/settings", response_model=sch.InvoiceSettingsRead)
def get_invoice_settings(book: Annotated[uuid.UUID | None, Query()] = None,
                         db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    tenant_id = user.current_tenant_id
    book_id = _resolve_book_id(db, tenant_id, book)
    book_row = db.scalar(select(FinanceBook).where(FinanceBook.id == book_id, FinanceBook.tenant_id == tenant_id))
    if book_row is None:
        raise HTTPException(status_code=404, detail="Book not found")
    return _settings_read(book_row, db)


@router.put("/finance/invoices/settings", response_model=sch.InvoiceSettingsRead)
def put_invoice_settings(payload: sch.InvoiceSettingsWrite, book: Annotated[uuid.UUID | None, Query()] = None,
                         db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    from app.services import qr_bill
    tenant_id = user.current_tenant_id
    book_id = _resolve_book_id(db, tenant_id, book, create=True)
    # Zeilensperre: «vorher» für die Lockerungsprüfung und das Schreiben sehen denselben Stand (parallele Änderungen
    # können sonst ein späteres Datum ohne Bestätigung zurücksetzen, Security-Review 2230)
    book_row = db.scalar(select(FinanceBook).where(FinanceBook.id == book_id, FinanceBook.tenant_id == tenant_id)
                          .with_for_update().execution_options(populate_existing=True))
    if book_row is None:
        raise HTTPException(status_code=404, detail="Book not found")
    settled_sent = payload.vat is not None and "settled_until" in payload.vat.model_fields_set
    settled_before = book_row.vat_settled_until
    if settled_sent and invoice_vat_service.is_lowering(settled_before, payload.vat.settled_until):
        # «MWST abgerechnet bis» früher setzen oder aufheben lockert eine Sperre (wie Geschäftsjahr wiedereröffnen)
        finance_confirm.require_confirmation(user, "finance.vat_settled_lower")
    if payload.qr_iban:
        try:
            qr_bill.normalize_iban(payload.qr_iban)
        except qr_bill.QrBillError as exc:
            raise HTTPException(status_code=422, detail={"code": "iban_invalid", "message": str(exc)}) from exc
        book_row.qr_iban = payload.qr_iban.replace(" ", "").upper()
    else:
        book_row.qr_iban = None
    book_row.invoice_prefix = payload.invoice_prefix or None
    book_row.payment_terms_days = payload.payment_terms_days
    book_row.updated_by = user.user_id
    details = None
    if payload.vat is not None:
        vat = payload.vat
        was_enabled = book_row.vat_enabled
        try:
            invoice_vat_service.save_settings(
                db, book_row, enabled=vat.enabled, vat_number=vat.vat_number, vat_account_public_id=vat.vat_account_id,
                rounding_rappen=vat.rounding_rappen, rates=[r.model_dump() for r in vat.rates], actor_user_id=user.user_id,
            )
        except invoice_vat_service.VatError as exc:
            db.rollback()
            raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)}) from exc
        except SQLAlchemyError as exc:
            db.rollback()
            raise _db_error(exc) from exc
        # Audit ohne Werte ausser Schalter, Rundung und Anzahl Sätze (die Nummer ist öffentlich, aber kein Audit-Inhalt)
        details = {"vat_enabled": vat.enabled, "vat_was_enabled": was_enabled, "vat_rounding_rappen": vat.rounding_rappen,
                   "vat_rates": len(vat.rates)}
        if settled_sent:
            try:
                invoice_vat_service.set_settled_until(db, book_row, vat.settled_until, today=swiss_today())
            except invoice_vat_service.VatError as exc:
                db.rollback()
                raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)}) from exc
            if settled_before != vat.settled_until:
                audit.log(db, action="finance_invoice.vat_settled_changed", actor=user, entity_type="finance_book",
                          entity_id=book_row.id, commit=False, details={
                              "before": settled_before.isoformat() if settled_before else None,
                              "after": vat.settled_until.isoformat() if vat.settled_until else None,
                              "lowered": invoice_vat_service.is_lowering(settled_before, vat.settled_until)})
    audit.log(db, action="finance_invoice.settings_updated", actor=user, entity_type="finance_book",
              entity_id=book_row.id, details=details, commit=False)
    db.commit()
    db.refresh(book_row)
    return _settings_read(book_row, db)


# --- Empfänger-Picker --------------------------------------------------------------------------

@router.get("/finance/invoices/recipients", response_model=list[sch.InvoiceRecipientOption])
def list_invoice_recipients(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Wählbare Empfängerpersonen für den Rechnungs-Editor. Die Kasse (``finances.manage``) darf einen
    Empfänger auswählen; zurück kommen nur Name und Ja/Nein-Merkmale (Adresse/E-Mail vorhanden), nie
    Adress- oder E-Mail-Inhalte - diese bleiben hinter ``participants.contact_details`` (keine
    Kontaktdaten-Leckage, Lehre #562). Nur aktive, nicht ausgetretene Personen; mandantengescoped."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    tenant_id = user.current_tenant_id
    people = list(participant_service.list_participants(
        db, tenant_id=tenant_id, active_only=True, include_former=False, skip=0, limit=2000,
    ))
    contacts: dict[int, PersonContact] = {}
    ids = [p.id for p in people]
    if ids:
        for contact in db.scalars(
            select(PersonContact).where(PersonContact.tenant_id == tenant_id, PersonContact.user_id.in_(ids))
        ):
            contacts[contact.user_id] = contact
    options = []
    for person in people:
        contact = contacts.get(person.id)
        has_address = bool(contact and contact.street and contact.zip and contact.town)
        options.append(sch.InvoiceRecipientOption(
            id=person.public_id, display_name=person.display_name,
            has_address=has_address, has_email=bool(person.email),
        ))
    options.sort(key=lambda o: o.display_name.casefold())
    return options


# --- Liste -------------------------------------------------------------------------------------

@router.get("/finance/invoices", response_model=sch.InvoiceListRead)
def list_invoices(
    status_filter: Annotated[sch.InvoiceStatus | None, Query(alias="status")] = None,
    overdue: Annotated[bool, Query()] = False,
    closed: Annotated[bool, Query()] = False,
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    tenant_id = user.current_tenant_id
    book_id = _resolve_book_id(db, tenant_id, book)

    query = select(Invoice).where(Invoice.tenant_id == tenant_id, Invoice.book_id == book_id)
    if status_filter:
        query = query.where(Invoice.status == status_filter)
    if closed:
        # Reiter «Storniert/Gutgeschrieben»: beide Status serverseitig filtern, damit das
        # 500er-Fenster wirklich diese Rechnungen enthält (nicht die neuesten aller Status).
        query = query.where(Invoice.status.in_(("cancelled", "credited", "written_off")))
    if overdue:
        query = query.where(Invoice.status.in_(("issued", "partially_paid")), Invoice.due_date < swiss_today())
    invoices = list(db.scalars(query.order_by(Invoice.id.desc()).limit(500)))

    channels = _last_delivery_channels(db, [inv.id for inv in invoices])
    member_partners = _member_partner_ids(db, tenant_id, {inv.partner_id for inv in invoices if inv.partner_id is not None})
    items = [
        sch.InvoiceListItem(
            id=inv.public_id, number=inv.number, status=inv.status,
            recipient_name=inv.recipient_snapshot.get("name", ""), currency=inv.currency,
            total_rappen=inv.total_rappen, open_rappen=invoice_service.open_from_columns(inv),
            issue_date=inv.issue_date, due_date=inv.due_date,
            overdue=(inv.status in ("issued", "partially_paid") and inv.due_date is not None and inv.due_date < swiss_today()),
            delivery_channel=_delivery_channel(inv, channels.get(inv.id), member_partners),
        )
        for inv in invoices
    ]
    summary = _summary(db, tenant_id, book_id)
    book_row = db.scalar(select(FinanceBook).where(FinanceBook.id == book_id, FinanceBook.tenant_id == tenant_id))
    if book_row is not None:
        summary.vat_report_available = invoice_vat_service.book_has_vat(db, book_row)
    return sch.InvoiceListRead(invoices=items, summary=summary)


# --- MWST-Auswertung (1.19 MW2) ----------------------------------------------------------------

def _input_vat_total(db: Session, book_row: FinanceBook, date_from: date, date_to: date) -> int:
    """Vorsteuer im Zeitraum (Summe über die Sätze, erfasst − gemindert), wie der Assistent und der Prüflauf."""
    from app.services import supplier_invoice_service

    rows = supplier_invoice_service.input_vat_report(db, book_row, date_from, date_to)
    return sum(int(v["captured"]) - int(v["reduced"]) for v in rows.values())


@router.get("/finance/invoices/vat-report", response_model=sch.VatReportRead)
def get_vat_report(
    date_from: Annotated[date, Query(alias="from")],
    date_to: Annotated[date, Query(alias="to")],
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """MWST je Satz im Zeitraum (Quartal, Semester oder frei) für das aktive Buch - Lesen wie die Finanzberichte
    (``finances.read``), Feature Rechnungen. Nur Summen; keine MWST-Abrechnung."""
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    tenant_id = user.current_tenant_id
    book_id = _resolve_book_id(db, tenant_id, book)
    book_row = db.scalar(select(FinanceBook).where(FinanceBook.id == book_id, FinanceBook.tenant_id == tenant_id))
    if book_row is None:
        raise HTTPException(status_code=404, detail="Book not found")
    try:
        report = invoice_vat_service.vat_report(db, book_row, date_from, date_to)
    except invoice_vat_service.VatError as exc:
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)}) from exc
    return sch.VatReportRead(
        book_id=book_row.public_id, currency=report.currency, date_from=report.date_from, date_to=report.date_to,
        rows=[sch.VatReportRowRead(
            rate_bp=r.rate_bp, invoiced_net_rappen=r.invoiced_net_rappen, invoiced_vat_rappen=r.invoiced_vat_rappen,
            credited_net_rappen=r.credited_net_rappen, credited_vat_rappen=r.credited_vat_rappen,
            net_rappen=r.net_rappen, vat_rappen=r.vat_rappen,
        ) for r in report.rows],
        net_rappen=report.net_rappen, vat_rappen=report.vat_rappen, total_rappen=report.total_rappen,
        invoice_count=report.invoice_count, credit_count=report.credit_count,
        settled_until=book_row.vat_settled_until,
        input_vat_rappen=_input_vat_total(db, book_row, date_from, date_to) if user.has_feature(F.BUSINESS_PARTNERS, write=False) else None,
    )


def _last_delivery_channels(db: Session, invoice_ids: list[int]) -> dict[int, str]:
    """Jüngster Versandweg (``email``/``print``) je Rechnung - eine Abfrage, kein N+1."""
    if not invoice_ids:
        return {}
    rows = db.execute(
        select(InvoiceDelivery.invoice_id, InvoiceDelivery.channel)
        .where(InvoiceDelivery.invoice_id.in_(invoice_ids))
        .order_by(InvoiceDelivery.invoice_id, InvoiceDelivery.id)
    ).all()
    # Nach ``id`` aufsteigend sortiert: der letzte Treffer je Rechnung ist der jüngste Versand.
    latest: dict[int, str] = {}
    for invoice_id, channel in rows:
        latest[invoice_id] = channel
    return latest


def _member_partner_ids(db: Session, tenant_id: int, partner_ids: set[int]) -> set[int]:
    """Welche dieser Partner Mitglieds-Partner sind (ihre Rechnungen stehen in «Meine Rechnungen»)."""
    if not partner_ids:
        return set()
    from app.models.partner_entities import BusinessPartner

    return set(db.scalars(select(BusinessPartner.id).where(
        BusinessPartner.tenant_id == tenant_id, BusinessPartner.id.in_(partner_ids), BusinessPartner.member_user_id.is_not(None),
    )))


def _delivery_channel(inv: Invoice, last_channel: str | None, member_partners: set[int] | None = None) -> str | None:
    """Versand-Spalte: letzter tatsächlicher Versand (E-Mail/Druck); sonst «app», wenn die Rechnung
    ausgestellt und an ein Mitglied adressiert ist - direkt oder an seinen Mitglieds-Partner (GP4; sie
    erscheint dann in «Meine Rechnungen»)."""
    if last_channel in ("email", "print"):
        return last_channel
    addressed_member = inv.recipient_user_id is not None or (inv.partner_id is not None and inv.partner_id in (member_partners or set()))
    if inv.status in ("issued", "partially_paid", "paid") and addressed_member:
        return "app"
    return None


def _summary(db: Session, tenant_id: int, book_id: int) -> sch.InvoiceSummary:
    base = select(
        func.count(), func.coalesce(func.sum(
            Invoice.total_rappen - Invoice.paid_rappen + Invoice.fees_rappen - Invoice.fees_paid_rappen), 0)
    ).where(Invoice.tenant_id == tenant_id, Invoice.book_id == book_id)
    open_count, open_sum = db.execute(
        base.where(Invoice.status.in_(("issued", "partially_paid")))
    ).one()
    overdue_count, overdue_sum = db.execute(
        base.where(Invoice.status.in_(("issued", "partially_paid")), Invoice.due_date < swiss_today())
    ).one()
    paid_count, paid_sum = db.execute(
        select(func.count(), func.coalesce(func.sum(Invoice.total_rappen), 0)).where(
            Invoice.tenant_id == tenant_id, Invoice.book_id == book_id, Invoice.status == "paid"
        )
    ).one()
    # Tab-Zähler: Anzahl je Status im Buch (für die Reiter der Liste).
    by_status = dict(
        db.execute(
            select(Invoice.status, func.count()).where(
                Invoice.tenant_id == tenant_id, Invoice.book_id == book_id
            ).group_by(Invoice.status)
        ).all()
    )
    status_counts = {str(k): int(v) for k, v in by_status.items()}
    return sch.InvoiceSummary(
        open_count=int(open_count), open_rappen=int(open_sum), overdue_count=int(overdue_count),
        overdue_rappen=int(overdue_sum), paid_count=int(paid_count), paid_rappen=int(paid_sum),
        all_count=sum(status_counts.values()), status_counts=status_counts,
    )


# --- Lesen / Entwurf ---------------------------------------------------------------------------

@router.get("/finance/invoices/{invoice_id}", response_model=sch.InvoiceRead)
def get_invoice(invoice_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    invoice = _invoice_or_404(db, user, invoice_id)
    return _read(db, user, invoice)


def _line_inputs(lines: list[sch.InvoiceLineWrite]) -> list[dict]:
    return [
        {
            "description": line.description, "quantity": line.quantity, "unit_rappen": line.unit_rappen,
            "income_account_id": line.income_account_id, "event_id": line.event_id, "vat_code": line.vat_code,
            # Leistungs-Zeile (1.19 P8): Menge und Satz setzt der Dienst aus billing_item
            "billing_key": line.billing_key,
        }
        for line in lines
    ]


def _project_title(db: Session, user: CurrentUser, project_id: int | None) -> str | None:
    if project_id is None:
        return None
    label = finance_project_service.project_labels(db, user, {project_id}).get(project_id)
    return label.title if label is not None else None


def _project_id(db: Session, user: CurrentUser, public_id: uuid.UUID | None, *, current_id: int | None = None) -> int | None:
    """Projekt einer Rechnung (1.19 P3): nur sichtbare, nicht beendete Projekte (finance_project_service);
    fremd, unbekannt oder nicht sichtbar = dieselbe 404. Das bisherige Projekt des Entwurfs bleibt erlaubt."""
    found, internal_id = finance_project_service.resolve_project_for_booking(db, user, public_id, current_id=current_id)
    if not found:
        raise HTTPException(status_code=404, detail="Project not found")
    return internal_id


@router.post("/finance/invoices", response_model=sch.InvoiceRead, status_code=201)
def create_invoice(payload: sch.InvoiceCreate, book: Annotated[uuid.UUID | None, Query()] = None,
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    if payload.recipient_partner_id is not None or payload.subject_user_id is not None:
        _require_partner_right(user)
    tenant_id = user.current_tenant_id
    book_id = _resolve_book_id(db, tenant_id, book, create=True)
    project_internal_id = _project_id(db, user, payload.project_id)
    subject_internal_id = _subject_internal(db, user, payload.subject_user_id)
    try:
        invoice = invoice_service.create_draft(
            db, tenant_id=tenant_id, book_id=book_id, actor_user_id=user.user_id,
            recipient_user_public_id=payload.recipient_user_id,
            recipient_partner_public_id=payload.recipient_partner_id,
            third_party=payload.third_party.model_dump() if payload.third_party else None,
            currency=payload.currency, message=payload.message, event_public_id=payload.event_id,
            line_inputs=_line_inputs(payload.lines), draft_issue_date=payload.draft_issue_date,
            project_id=project_internal_id, service_date=payload.service_date,
        )
        if subject_internal_id is not None:
            invoice.subject_user_id = invoice_service.manual_subject(db, tenant_id, subject_internal_id, invoice.partner_id)
            db.flush()
        audit.log(db, action="finance_invoice.created", actor=user, entity_type="invoice",
                  entity_id=invoice.id, details={"book_id": str(book)}, commit=False)
        if invoice.partner_id is not None:
            _audit_partner_set(db, user, invoice)
        db.commit()
    except invoice_service.InvoiceError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.patch("/finance/invoices/{invoice_id}", response_model=sch.InvoiceRead)
def update_invoice(invoice_id: uuid.UUID, payload: sch.InvoiceUpdate,
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    if payload.recipient_partner_id is not None or payload.set_subject:
        _require_partner_right(user)
    invoice = _invoice_or_404(db, user, invoice_id)
    previous_partner = invoice.partner_id
    subject_internal_id = _subject_internal(db, user, payload.subject_user_id) if payload.set_subject else None
    project_set = payload.clear_project or payload.project_id is not None
    project_internal_id = (
        None if payload.clear_project or not project_set
        else _project_id(db, user, payload.project_id, current_id=invoice.project_id)
    )
    if project_set and invoice.project_id is not None and project_internal_id != invoice.project_id:
        # Ein Projekt, das die Person nicht sieht, löst oder ersetzt sie nicht (Security-Review PR #777): sie sähe
        # nicht, was sie ändert. Dieselbe Antwort wie bei einem unbekannten Projekt.
        current_public = public_id_service.resolve_public_id(db, Project, invoice.project_id)
        if current_public is None or finance_project_service.visible_project(db, user, current_public) is None:
            raise HTTPException(status_code=404, detail="Project not found")
    try:
        invoice_service.update_draft(
            db, invoice, actor_user_id=user.user_id, message=payload.message,
            event_public_id=payload.event_id, clear_event=payload.clear_event,
            line_inputs=_line_inputs(payload.lines) if payload.lines is not None else None,
            recipient_user_public_id=payload.recipient_user_id,
            recipient_partner_public_id=payload.recipient_partner_id,
            third_party=payload.third_party.model_dump() if payload.third_party else None,
            draft_issue_date=payload.draft_issue_date, set_draft_issue_date=payload.set_draft_issue_date,
            project_id=project_internal_id, set_project=project_set,
            service_date=payload.service_date, set_service_date=payload.set_service_date,
            subject_user_id=subject_internal_id, set_subject=payload.set_subject,
        )
        audit.log(db, action="finance_invoice.updated", actor=user, entity_type="invoice",
                  entity_id=invoice.id, commit=False,
                  details={"project_id": str(payload.project_id) if payload.project_id and not payload.clear_project else None} if project_set else None)
        if invoice.partner_id is not None and invoice.partner_id != previous_partner:
            _audit_partner_set(db, user, invoice)
        db.commit()
    except invoice_service.InvoiceError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.delete("/finance/invoices/{invoice_id}", response_model=sch.DraftDeleted)
def delete_invoice_draft(invoice_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Entwurf löschen (1.19 P8): nur Entwürfe; Leistungen aus der Verrechnung werden wieder frei."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    invoice = _invoice_or_404(db, user, invoice_id)
    internal_id = invoice.id
    try:
        released = invoice_service.delete_draft(db, invoice, actor_user_id=user.user_id)
        audit.log(db, action="finance_invoice.draft_deleted", actor=user, entity_type="invoice",
                  entity_id=internal_id, details={"released": released}, commit=False)
        db.commit()
    except invoice_service.InvoiceError as exc:
        db.rollback()
        raise _error(exc, 409) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    return sch.DraftDeleted(released=released)


@router.post("/finance/invoices/{invoice_id}/issue", response_model=sch.InvoiceRead)
def issue_invoice(invoice_id: uuid.UUID, payload: sch.IssueRequest,
                  db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    invoice = _invoice_or_404(db, user, invoice_id)
    try:
        invoice_service.issue_invoice(db, invoice, actor_user_id=user.user_id, issue_date=payload.issue_date)
        # PDF-Hash beim Ausstellen festhalten (Versand vergleicht den Hash).
        _, sha = invoice_pdf.render_invoice_pdf(db, invoice)
        invoice.pdf_sha256 = sha
        audit.log(db, action="finance_invoice.issued", actor=user, entity_type="invoice",
                  entity_id=invoice.id, details={"number": invoice.number}, commit=False)
        db.commit()
    except invoice_service.InvoiceError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except qr_bill.QrBillError as exc:
        # QR-Zahlteil nicht baubar (z. B. unvollständige Gläubigeradresse): sauber ablehnen, nicht ausstellen.
        db.rollback()
        raise HTTPException(status_code=422, detail={"code": "qr_invalid", "message": str(exc)}) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.post("/finance/invoices/{invoice_id}/send", response_model=sch.InvoiceRead)
def send_invoice(invoice_id: uuid.UUID, payload: sch.SendRequest,
                 db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    invoice = _invoice_or_404(db, user, invoice_id)
    if invoice.status in ("draft", "cancelled"):
        raise HTTPException(status_code=409, detail={"code": "not_sendable", "message": "Nur ausgestellte Rechnungen"})
    # Nur an die Adresse des Empfängers (Mitglied bzw. beim Ausstellen erfasste Dritt-Adresse) aus dem
    # Snapshot - nie an eine frei wählbare Zieladresse (sonst PII-Abfluss, Security-Review F4).
    to_address = (invoice.recipient_snapshot.get("email") or "").strip()
    if not to_address:
        raise HTTPException(status_code=422, detail={"code": "no_email", "message": "Keine E-Mail-Adresse"})
    delivery = InvoiceDelivery(
        tenant_id=invoice.tenant_id, invoice_id=invoice.id, channel="email", to_address=to_address,
        status="queued", created_by=user.user_id,
    )
    db.add(delivery)
    audit.log(db, action="finance_invoice.send_queued", actor=user, entity_type="invoice",
              entity_id=invoice.id, commit=False)
    db.commit()
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.post("/finance/invoices/{invoice_id}/payments", response_model=sch.InvoiceRead)
def add_payment(invoice_id: uuid.UUID, payload: sch.PaymentCreate,
                db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    invoice = _invoice_or_404(db, user, invoice_id)
    try:
        invoice_service.add_payment(
            db, invoice, actor_user_id=user.user_id, amount_rappen=payload.amount_rappen, paid_on=payload.paid_on,
            finance_account_public_id=payload.finance_account_id, source="manual", note=payload.note,
        )
        audit.log(db, action="finance_invoice.payment_added", actor=user, entity_type="invoice",
                  entity_id=invoice.id, details={"amount_rappen": payload.amount_rappen}, commit=False)
        db.commit()
    except invoice_service.InvoiceError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.post("/finance/invoices/{invoice_id}/credit", response_model=sch.InvoiceRead)
def credit_invoice(invoice_id: uuid.UUID, payload: sch.CreditRequest,
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    invoice = _invoice_or_404(db, user, invoice_id)
    try:
        invoice_service.credit_invoice(
            db, invoice, actor_user_id=user.user_id, amount_rappen=payload.amount_rappen,
            reason=payload.reason, credit_date=payload.credit_date,
        )
        audit.log(db, action="finance_invoice.credited", actor=user, entity_type="invoice",
                  entity_id=invoice.id, details={"amount_rappen": payload.amount_rappen}, commit=False)
        db.commit()
    except invoice_service.InvoiceError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.post("/finance/invoices/{invoice_id}/cancel", response_model=sch.InvoiceRead)
def cancel_invoice(invoice_id: uuid.UUID, payload: sch.CancelRequest,
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    invoice = _invoice_or_404(db, user, invoice_id)
    try:
        invoice_service.cancel_invoice(db, invoice, actor_user_id=user.user_id, reason=payload.reason)
        audit.log(db, action="finance_invoice.cancelled", actor=user, entity_type="invoice",
                  entity_id=invoice.id, commit=False)
        db.commit()
    except invoice_service.InvoiceError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.post("/finance/invoices/{invoice_id}/fees/waive", response_model=sch.InvoiceRead)
def waive_fees(invoice_id: uuid.UUID, payload: sch.WaiveFeesRequest,
               db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Offene Mahngebühren erlassen (1.19 M2): Grund Pflicht, auditiert; doppelt mit Gegenbuchung."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    invoice = _invoice_or_404(db, user, invoice_id)
    try:
        row = invoice_service.waive_fees(db, invoice, actor_user_id=user.user_id, reason=payload.reason)
        audit.log(db, action="finance_invoice.fees_waived", actor=user, entity_type="invoice",
                  entity_id=invoice.id, details={"amount_rappen": -int(row.amount_rappen)}, commit=False)
        db.commit()
    except invoice_service.InvoiceError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.post("/finance/invoices/{invoice_id}/write-off", response_model=sch.InvoiceRead)
def write_off_invoice(invoice_id: uuid.UUID, payload: sch.WriteOffRequest,
                      db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Als Verlust ausbuchen (1.19 M7): nach der letzten Mahnstufe, Grund Pflicht, zweiter Faktor (Step-up), auditiert."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    finance_confirm.require_confirmation(user, "finance.invoice_write_off")
    invoice = _invoice_or_404(db, user, invoice_id)
    try:
        row = invoice_service.write_off_invoice(db, invoice, actor_user_id=user.user_id, reason=payload.reason, on=payload.on)
        audit.log(db, action="finance_invoice.written_off", actor=user, entity_type="invoice", entity_id=invoice.id,
                  details={"amount_rappen": int(row.amount_rappen), "fee_rappen": int(row.fee_rappen)}, commit=False)
        db.commit()
    except invoice_service.InvoiceError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.post("/finance/invoices/{invoice_id}/write-off/reverse", response_model=sch.InvoiceRead)
def reverse_write_off(invoice_id: uuid.UUID, payload: sch.WriteOffRequest,
                      db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Storno einer Ausbuchung (1.19 M7): Rechnung wieder offen, Grund Pflicht, Step-up, auditiert."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    finance_confirm.require_confirmation(user, "finance.invoice_write_off_reverse")
    invoice = _invoice_or_404(db, user, invoice_id)
    try:
        row = invoice_service.reverse_write_off(db, invoice, actor_user_id=user.user_id, reason=payload.reason, on=payload.on)
        audit.log(db, action="finance_invoice.write_off_reversed", actor=user, entity_type="invoice", entity_id=invoice.id,
                  details={"amount_rappen": -int(row.amount_rappen), "fee_rappen": -int(row.fee_rappen)}, commit=False)
        db.commit()
    except invoice_service.InvoiceError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


# --- Guthaben aus Überzahlungen (1.19 Ü1-Ü5) ---------------------------------------------------------------------------


def _credit_error(exc: credit_balance_service.CreditBalanceError) -> HTTPException:
    status_code = 404 if exc.code == "not_found" else 422
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


def _credit_read(db: Session, credit) -> sch.CreditBalanceRead:
    source = db.get(Invoice, credit.source_invoice_id) if credit.source_invoice_id else None
    applied = db.get(Invoice, credit.applied_invoice_id) if credit.applied_invoice_id else None
    book = db.get(FinanceBook, credit.book_id)
    suggestions = []
    if credit.status == "open" and source is not None:
        query = select(Invoice).where(Invoice.tenant_id == credit.tenant_id, Invoice.book_id == credit.book_id,
                                      Invoice.status.in_(("issued", "partially_paid")))
        if credit.partner_id is not None:
            query = query.where(Invoice.partner_id == credit.partner_id)
        elif credit.recipient_user_id is not None:
            query = query.where(Invoice.recipient_user_id == credit.recipient_user_id, Invoice.partner_id.is_(None))
        else:
            query = None
        if query is not None:
            suggestions = [{"id": str(i.public_id), "number": i.number, "open_rappen": invoice_service.open_from_columns(i)}
                           for i in db.scalars(query.order_by(Invoice.due_date, Invoice.id).limit(10))]
    return sch.CreditBalanceRead(
        id=credit.public_id, status=credit.status, amount_rappen=int(credit.amount_rappen), currency=book.currency if book else "CHF",
        payer_name=((source.recipient_snapshot or {}).get("name", "") if source is not None else ""),
        source_invoice_id=source.public_id if source is not None else None,
        source_invoice_number=source.number if source is not None else None,
        applied_invoice_number=applied.number if applied is not None else None,
        refund_possible=credit.status == "open" and bool(credit.refund_iban), suggested_invoices=suggestions,
        created_at=credit.created_at,
    )


@router.get("/finance/credit-balances", response_model=sch.CreditBalanceListRead)
def list_credit_balances(book: Annotated[uuid.UUID | None, Query()] = None, include_closed: bool = False,
                         db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Guthaben im Buch (Standard: offene und zur Rückzahlung vorgesehene). Zahlername nur aus der Rechnung (wie die Liste)."""
    from app.models.entities import FinanceCreditBalance

    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    query = select(FinanceCreditBalance).where(FinanceCreditBalance.tenant_id == user.current_tenant_id,
                                               FinanceCreditBalance.book_id == book_id)
    if not include_closed:
        query = query.where(FinanceCreditBalance.status.in_(credit_balance_service.OPEN_STATUSES))
    credits = list(db.scalars(query.order_by(FinanceCreditBalance.id.desc()).limit(500)))
    return sch.CreditBalanceListRead(
        credits=[_credit_read(db, c) for c in credits],
        open_rappen=sum(int(c.amount_rappen) for c in credits if c.status in credit_balance_service.OPEN_STATUSES),
    )


def _credit_action(db: Session, user: CurrentUser, credit_id: uuid.UUID, action, audit_action: str) -> sch.CreditBalanceRead:
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    from app.documents.locking import RowGoneError

    try:
        credit = credit_balance_service._credit(db, user.current_tenant_id, credit_id)
        details = action(credit)
        audit.log(db, action=audit_action, actor=user, entity_type="finance_credit_balance", entity_id=credit.id,
                  details={"amount_rappen": int(credit.amount_rappen), **(details or {})}, commit=False)
        db.commit()
    except credit_balance_service.CreditBalanceError as exc:
        db.rollback()
        raise _credit_error(exc) from exc
    except RowGoneError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail="Not found") from exc
    except HTTPException:
        db.rollback()
        raise
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(credit)
    return _credit_read(db, credit)


@router.post("/finance/credit-balances/{credit_id}/apply", response_model=sch.CreditBalanceRead)
def apply_credit_balance(credit_id: uuid.UUID, payload: sch.CreditApplyRequest,
                         db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Guthaben mit einer offenen Rechnung desselben Zahlers verrechnen (Ü2, die Kasse bestätigt den Vorschlag)."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    def action(credit):
        invoice = _invoice_or_404(db, user, payload.invoice_id)
        rest = credit_balance_service.apply_to_invoice(db, credit, invoice, actor_user_id=user.user_id)
        return {"invoice_id": invoice.id, "rest_rappen": int(rest.amount_rappen) if rest is not None else 0}
    return _credit_action(db, user, credit_id, action, "finance_credit.applied")


@router.post("/finance/credit-balances/{credit_id}/refund", response_model=sch.CreditBalanceRead)
def refund_credit_balance(credit_id: uuid.UUID, payload: sch.CreditRefundRequest,
                          db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Rückzahlung in einen Zahlungsauftrag (Entwurf) übernehmen (Ü3)."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    from app.models.entities import PaymentOrder

    def action(credit):
        order = public_id_service.get_by_public_id(db, PaymentOrder, payload.order_id, tenant_id=user.current_tenant_id)
        if order is None:
            raise credit_balance_service.CreditBalanceError("Zahlungsauftrag nicht gefunden.", code="order_not_found")
        credit_balance_service.refund_into_order(db, credit, order, actor_user_id=user.user_id)
        return {"order_id": order.id}
    return _credit_action(db, user, credit_id, action, "finance_credit.refund_planned")


@router.post("/finance/credit-balances/{credit_id}/refund/cancel", response_model=sch.CreditBalanceRead)
def cancel_credit_refund(credit_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    def action(credit):
        credit_balance_service.cancel_refund(db, credit, actor_user_id=user.user_id)
        return None
    return _credit_action(db, user, credit_id, action, "finance_credit.refund_cancelled")


@router.post("/finance/credit-balances/{credit_id}/keep", response_model=sch.CreditBalanceRead)
def keep_credit_balance(credit_id: uuid.UUID, payload: sch.CreditKeepRequest,
                        db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Guthaben als Einnahme (Spende) behalten - die Kasse entscheidet sichtbar (Ü1), zweiter Faktor (Step-up)."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    finance_confirm.require_confirmation(user, "finance.credit_keep")
    def action(credit):
        credit_balance_service.keep_as_income(db, credit, actor_user_id=user.user_id, note=payload.reason)
        return None
    return _credit_action(db, user, credit_id, action, "finance_credit.kept")


@router.get("/finance/invoices/{invoice_id}/pdf")
def invoice_pdf_route(invoice_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    invoice = _invoice_or_404(db, user, invoice_id)
    if invoice.status == "draft":
        raise HTTPException(status_code=409, detail={"code": "not_issued", "message": "Nur ausgestellte Rechnungen"})
    _require_address_right(invoice, user)
    try:
        pdf, _ = invoice_pdf.render_invoice_pdf(db, invoice)
    except Exception as exc:  # Renderfehler kuratiert zurückgeben, Detail ins Fehlerprotokoll
        raise HTTPException(status_code=500, detail={"code": "render_failed", "message": "PDF konnte nicht erzeugt werden"}) from exc
    _audit_address_view(db, user, invoice)
    return Response(content=pdf, media_type="application/pdf", headers=_pdf_disposition(invoice))


@router.post("/finance/invoices/print")
def print_invoices(payload: sch.PrintRequest, book: Annotated[uuid.UUID | None, Query()] = None,
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Sammeldruck (geteilt mit F5): ein PDF mit je Rechnung eigenen Seiten, Zahlteil nie getrennt.
    Nur für die Kasse mit zweitem Faktor (Entscheid 2), protokolliert ohne Namen."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    if not user.mfa_verified:
        raise HTTPException(status_code=403, detail={"code": "mfa_required", "message": "Zweiter Faktor nötig"})
    tenant_id = user.current_tenant_id
    book_id = _resolve_book_id(db, tenant_id, book)
    # Rechnungs-IDs: ausdrücklich übergeben ODER alle (ausgestellten) Rechnungen eines Beitragslaufs (F5).
    internal_ids: list[int] = [i for i in (
        public_id_service.resolve_internal_id(db, Invoice, pid, tenant_id=tenant_id) for pid in payload.invoice_ids
    ) if i is not None]
    if payload.run_id is not None:
        from app.models.entities import DuesRun, DuesRunItem
        run = public_id_service.get_by_public_id(db, DuesRun, payload.run_id, tenant_id=tenant_id)
        if run is None or run.book_id != book_id:
            raise HTTPException(status_code=404, detail="Dues run not found")
        internal_ids += [
            int(x) for x in db.scalars(
                select(DuesRunItem.invoice_id).where(DuesRunItem.run_id == run.id, DuesRunItem.invoice_id.is_not(None))
            )
        ]
    query = select(Invoice).where(
        Invoice.tenant_id == tenant_id, Invoice.book_id == book_id,
        Invoice.id.in_(set(internal_ids)), Invoice.status != "draft",
    )
    if payload.only_without_email:
        # Nur Rechnungen ohne E-Mail-Adresse im Empfänger-Snapshot (der Rest ist per Mail versandt).
        query = query.where(
            func.coalesce(Invoice.recipient_snapshot["email"].astext, "") == ""
        )
    # 500er-Grenze auf der TATSÄCHLICH zu druckenden (gefilterten) Menge, nicht auf der Eingabe-ID-Liste.
    invoices = list(db.scalars(query.order_by(Invoice.id).limit(501)))
    if not invoices:
        raise HTTPException(status_code=422, detail={"code": "no_invoices", "message": "Keine druckbaren Rechnungen"})
    if len(invoices) > 500:
        raise HTTPException(status_code=422, detail={"code": "too_many", "message": "Höchstens 500 Rechnungen je Datei"})
    # Enthält der Stapel eine geschützte Empfängeradresse (Mitglied, Privatperson, Dritt-Adresse;
    # GP-02), braucht der Druck das Kontaktdaten-Recht (das Sammel-PDF zeigt die Adressen).
    if any(invoice_service.address_protected(invoice) for invoice in invoices):
        _require_contact_details(user)
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    for invoice in invoices:
        pdf, _ = invoice_pdf.render_invoice_pdf(db, invoice)
        reader = PdfReader(io.BytesIO(pdf))
        for page in reader.pages:
            writer.add_page(page)
        delivery = InvoiceDelivery(tenant_id=tenant_id, invoice_id=invoice.id, channel="print",
                                   status="sent", to_address="", created_by=user.user_id)
        db.add(delivery)
    audit.log(db, action="finance_invoices.printed", actor=user, entity_type="finance_book",
              entity_id=book_id, details={"count": len(invoices)}, commit=False)
    db.commit()
    buffer = io.BytesIO()
    writer.write(buffer)
    return Response(content=buffer.getvalue(), media_type="application/pdf",
                    headers={"Content-Disposition": 'attachment; filename="Rechnungen.pdf"'})


# --- Mahnschreiben (1.19 M-b, Entscheide M4/M5) -------------------------------------------------------------


def _reminder_pair(db: Session, user: CurrentUser, reminder_id: uuid.UUID):
    reminder = public_id_service.get_by_public_id(db, InvoiceReminder, reminder_id, tenant_id=user.current_tenant_id)
    invoice = db.get(Invoice, reminder.invoice_id) if reminder is not None else None
    if reminder is None or invoice is None or invoice.tenant_id != user.current_tenant_id or reminder.status == "cancelled":
        raise HTTPException(status_code=404, detail="Reminder not found")
    return reminder, invoice


@router.get("/finance/invoices/reminders/{reminder_id}/pdf")
def reminder_pdf_route(reminder_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Mahnschreiben mit QR-Zahlteil über den offenen Rest. Gleiche Rechte wie das Rechnungs-PDF (Adresse)."""
    from app.documents import reminder_pdf

    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    reminder, invoice = _reminder_pair(db, user, reminder_id)
    from app.services import invoice_reminder_service

    if invoice_reminder_service.blocked(db, invoice, swiss_today()):
        raise HTTPException(status_code=409, detail={"code": "blocked", "message": "Für diese Rechnung gilt eine Mahnsperre."})
    _require_address_right(invoice, user)
    try:
        pdf, _ = reminder_pdf.render(db, reminder, invoice)
    except reminder_pdf.ReminderPdfError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    except Exception as exc:  # Renderfehler kuratiert, Detail ins Fehlerprotokoll
        raise HTTPException(status_code=500, detail={"code": "render_failed", "message": "PDF konnte nicht erzeugt werden"}) from exc
    _audit_address_view(db, user, invoice)
    number = "".join(char for char in (invoice.number or "Rechnung") if char.isprintable()).replace("/", "-")
    return Response(content=pdf, media_type="application/pdf",
                    headers=_content_disposition(f"Mahnung-{number.strip() or 'Rechnung'}-{reminder.level}.pdf", False))


@router.post("/finance/invoices/reminders/post-print")
def print_reminders_for_post(payload: sch.ReminderPrintRequest, db: Session = Depends(get_db),
                             user: CurrentUser = Depends(get_current_user)):
    """Sammel-PDF für den Briefversand (Entscheid M4): je ausgewählte Erinnerung ohne E-Mail-Empfänger das Mahnschreiben
    und die Originalrechnung. Nur für die Kasse mit zweitem Faktor wie der Sammeldruck, protokolliert ohne Namen."""
    from app.documents import reminder_pdf
    from app.services import invoice_reminder_service

    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    if not user.mfa_verified:
        raise HTTPException(status_code=403, detail={"code": "mfa_required", "message": "Zweiter Faktor nötig"})
    pairs = []
    for public_id in payload.ids[:500]:
        reminder = public_id_service.get_by_public_id(db, InvoiceReminder, public_id, tenant_id=user.current_tenant_id)
        invoice = db.get(Invoice, reminder.invoice_id) if reminder is not None else None
        if reminder is None or invoice is None or invoice.tenant_id != user.current_tenant_id \
                or reminder.status == "cancelled" or invoice.status not in ("issued", "partially_paid"):
            continue
        if invoice_reminder_service.blocked(db, invoice, swiss_today()):
            continue  # Mahnsperre (M6) gilt auch für Briefe
        if ((invoice.recipient_snapshot or {}).get("email") or "").strip():
            continue  # per E-Mail zugestellt
        if reminder_pdf.open_rappen(db, invoice) <= 0:
            continue
        pairs.append((reminder, invoice))
    if not pairs:
        raise HTTPException(status_code=422, detail={"code": "no_reminders", "message": "Keine Briefe zu drucken"})
    if any(invoice_service.address_protected(invoice) for _r, invoice in pairs):
        _require_contact_details(user)
    # Gedruckte Vorschläge gelten als per Post versendet (Frist = die gedruckte), Druck als Zustellung festgehalten
    now = datetime.now(invoice_reminder_service.TZ)
    for reminder, invoice in pairs:
        if reminder.status == "proposed":
            try:
                # Gebühr der Stufe (1.19 M2) vor dem Rendern: der Brief nennt sie und den neuen offenen Betrag
                invoice_reminder_service.charge_fee(db, invoice, reminder, actor_user_id=user.user_id, on=now.date())
            except invoice_reminder_service.ReminderError as exc:
                db.rollback()
                raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
            reminder.status, reminder.sent_at = "sent", now
            reminder.due_on = invoice_reminder_service.deadline(db.get(FinanceBook, invoice.book_id), now.date())
            reminder.created_by = reminder.created_by or user.user_id
        db.add(InvoiceDelivery(tenant_id=invoice.tenant_id, invoice_id=invoice.id, channel="print", status="sent",
                               to_address="", created_by=user.user_id))
    db.flush()
    try:
        content = reminder_pdf.render_many(db, pairs)
    except reminder_pdf.ReminderPdfError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    audit.log(db, action="finance_reminders.printed", actor=user, entity_type="finance_book", entity_id=None,
              details={"count": len(pairs)}, commit=False)
    db.commit()
    return Response(content=content, media_type="application/pdf", headers={"Content-Disposition": 'attachment; filename="Mahnungen.pdf"'})


# --- Meine Rechnungen --------------------------------------------------------------------------

me_router = APIRouter()


@me_router.get("/me/invoices", response_model=list[sch.MyInvoiceRead])
def my_invoices(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eigene Rechnungen. An die Person adressiert (als Mitglied oder an ihren Mitglieds-Partner, z. B.
    wenn sie für ihr Kind zahlt): vollständig mit PDF. Nur *betroffen* (ein Zahler erhält die Rechnung,
    1.19 GP4, Entscheid E3 a): nur der Stand offen/bezahlt - ohne Nummer, Betrag, PDF und Adresse des
    Zahlers; stornierte/gutgeschriebene erscheinen dort nicht."""
    require_feature(user, F.INVOICING, write=False)
    tenant_id = user.current_tenant_id
    addressed = invoice_service.addressed_to_person(tenant_id, user.user_id)
    invoices = list(
        db.scalars(
            select(Invoice).where(
                Invoice.tenant_id == tenant_id, Invoice.status != "draft",
                or_(addressed, (invoice_service.subject_user() == user.user_id) & Invoice.status.in_(("issued", "partially_paid", "paid"))),
            ).order_by(Invoice.id.desc())
        )
    )
    own_ids = set(db.scalars(select(Invoice.id).where(addressed, Invoice.id.in_([i.id for i in invoices])))) if invoices else set()
    labels = _my_invoice_labels(db, tenant_id, invoices)
    out = []
    for inv in invoices:
        if inv.id not in own_ids:
            out.append(sch.MyInvoiceRead(
                id=inv.public_id, number=None, status=("paid" if inv.status == "paid" else "issued"), currency=inv.currency,
                total_rappen=None, open_rappen=None, issue_date=inv.issue_date, due_date=None, paid_on=None,
                concerns_only=True, label=labels.get(inv.id),
            ))
            continue
        paid_on = None
        if inv.status == "paid":
            last = db.scalar(
                select(func.max(InvoicePayment.paid_on)).where(InvoicePayment.invoice_id == inv.id)
            )
            paid_on = last
        out.append(
            sch.MyInvoiceRead(
                id=inv.public_id, number=inv.number, status=inv.status, currency=inv.currency,
                total_rappen=inv.total_rappen, open_rappen=invoice_service.open_from_columns(inv),
                issue_date=inv.issue_date, due_date=inv.due_date, paid_on=paid_on, label=labels.get(inv.id),
            )
        )
    return out


MY_INVOICE_LABEL_MAX = 120
MEMBER_INVOICE_LIMIT = 200


@router.get("/finance/members/{member_id}/invoices", response_model=sch.MemberInvoiceList)
def member_invoices(member_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Rechnungen, die ein Mitglied betreffen (Personenseite, Mockup Nr. 96): ``subject_user`` = Mitglied, also auch
    die an seinen Zahler gestellten; über alle Bücher, ohne Entwürfe, neuste zuerst. Name des Zahlers nur mit
    ``partners.read``. Gleiche Rechte wie die Rechnungsliste."""
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    tenant_id = user.current_tenant_id
    from app.models import AppUser

    member = public_id_service.get_by_public_id(db, AppUser, member_id, tenant_id=tenant_id)
    if member is None:
        raise HTTPException(status_code=404, detail="Member not found")
    invoices = list(db.scalars(
        select(Invoice).where(Invoice.tenant_id == tenant_id, Invoice.status != "draft", invoice_service.subject_user() == member.id)
        .order_by(Invoice.issue_date.desc().nulls_last(), Invoice.id.desc()).limit(MEMBER_INVOICE_LIMIT)
    ))
    labels = _my_invoice_labels(db, tenant_id, invoices)
    books = dict(db.execute(select(FinanceBook.id, FinanceBook.public_id).where(
        FinanceBook.tenant_id == tenant_id, FinanceBook.id.in_({inv.book_id for inv in invoices}))).all()) if invoices else {}
    paid_on = dict(db.execute(
        select(InvoicePayment.invoice_id, func.max(InvoicePayment.paid_on))
        .where(InvoicePayment.invoice_id.in_([inv.id for inv in invoices if inv.status == "paid"])).group_by(InvoicePayment.invoice_id)
    ).all()) if invoices else {}
    from app.models.partner_entities import BusinessPartner

    partner_names: dict[int, str] = {}
    partner_ids = {inv.partner_id for inv in invoices if inv.partner_id is not None}
    if partner_ids and user.can(P.PARTNERS_READ):
        from app.services import business_partner_service

        for partner in db.scalars(select(BusinessPartner).where(BusinessPartner.tenant_id == tenant_id, BusinessPartner.id.in_(partner_ids))):
            member_row = business_partner_service.member_names(db, tenant_id, {partner.member_user_id}).get(partner.member_user_id) \
                if partner.member_user_id is not None else None
            partner_names[partner.id] = business_partner_service.display_name(partner, member_row)
    items = []
    open_total = 0
    for inv in invoices:
        open_rappen = invoice_service.open_from_columns(inv) if inv.status in ("issued", "partially_paid") else 0
        open_total += max(0, open_rappen)
        items.append(sch.MemberInvoiceRead(
            id=inv.public_id, book_id=books.get(inv.book_id), number=inv.number, label=labels.get(inv.id), status=inv.status,
            currency=inv.currency, total_rappen=inv.total_rappen, open_rappen=max(0, open_rappen), issue_date=inv.issue_date,
            due_date=inv.due_date, paid_on=paid_on.get(inv.id), to_payer=inv.partner_id is not None and inv.recipient_user_id != member.id,
            payer_name=partner_names.get(inv.partner_id) if inv.partner_id is not None else None,
        ))
    currency = invoices[0].currency if invoices else "CHF"
    return sch.MemberInvoiceList(items=items, open_rappen=open_total, currency=currency)


def _my_invoice_labels(db: Session, tenant_id: int, invoices: list[Invoice]) -> dict[int, str]:
    """Bezeichnung je Rechnung für «Meine Rechnungen» (Mockup Nr. 57): Titel des Beitragslaufs, sonst die
    erste Position. Nie Name oder Adresse des Zahlers (die stehen nur im Empfänger-Snapshot)."""
    if not invoices:
        return {}
    labels: dict[int, str] = {}
    run_ids = {inv.dues_run_id for inv in invoices if inv.dues_run_id is not None}
    if run_ids:
        titles = dict(db.execute(select(DuesRun.id, DuesRun.title).where(DuesRun.tenant_id == tenant_id, DuesRun.id.in_(run_ids))).all())
        for inv in invoices:
            if inv.dues_run_id in titles:
                labels[inv.id] = titles[inv.dues_run_id]
    rest = [inv.id for inv in invoices if inv.id not in labels]
    if rest:
        rows = db.execute(
            select(InvoiceLine.invoice_id, InvoiceLine.description)
            .where(InvoiceLine.tenant_id == tenant_id, InvoiceLine.invoice_id.in_(rest))
            .order_by(InvoiceLine.invoice_id, InvoiceLine.position)
        ).all()
        for invoice_id, description in rows:
            if invoice_id not in labels and description and description.strip():
                labels[invoice_id] = description.strip()[:MY_INVOICE_LABEL_MAX]
    return labels


@me_router.get("/me/invoices/{invoice_id}/pdf")
def my_invoice_pdf(invoice_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_feature(user, F.INVOICING, write=False)
    invoice = public_id_service.get_by_public_id(db, Invoice, invoice_id, tenant_id=user.current_tenant_id)
    # Fremde oder nicht existierende ID: identische Antwort (kein Existenz-Orakel).
    # Nur an die Person adressierte Rechnungen (Mitglied oder ihr Mitglieds-Partner); wer nur betroffen ist
    # (Zahler erhält die Rechnung, E3 a), bekommt kein PDF - gleiche 404.
    if invoice is None or invoice.status == "draft" or db.scalar(
        select(Invoice.id).where(Invoice.id == invoice.id, invoice_service.addressed_to_person(user.current_tenant_id, user.user_id))
    ) is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    try:
        pdf, _ = invoice_pdf.render_invoice_pdf(db, invoice)
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"code": "render_failed", "message": "PDF konnte nicht erzeugt werden"}) from exc
    return Response(content=pdf, media_type="application/pdf", headers=_pdf_disposition(invoice))
