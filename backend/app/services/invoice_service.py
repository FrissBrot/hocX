"""Rechnungen mit QR-Zahlteil (F4, 1.18), buch-fähig.

Buchungslogik (Entscheid Nutzer 15.12.2026, Rappen-Integer):

* **Buchhaltung aus** (``finance_book.method = 'cashbook'``): Ausstellen bucht nichts (offener
  Posten). Die Zahlung bucht als einfache Buchung «Bank an Ertragskonto der Position» (Kassenprinzip);
  bei mehreren Positionen wird der Zahlbetrag über die Ertragskonten aufgeteilt (grösster Rest).
* **Buchhaltung an** (``method = 'double'``): Ausstellen bucht «Debitoren an Ertrag»
  (``ledger_entry.source = 'invoice'``), die Zahlung «Bank an Debitoren» (einfache Buchung mit
  Kategorie ``receivables``, dank F1). Gutschrift/Storno buchen spiegelbildlich.
* Beim Einschalten der Buchhaltung (Kassenbuch → doppelt) eröffnet hocX offene Rechnungen als Debitoren
  (``backfill_open_receivables`` → ``invoice_ledger.open_invoice``: ohne Zahlung die Ausstellungsbuchung, sonst nur der
  offene Teil; idempotent, auditiert). Bestand vor 1.19 holt der Einmal-Job ``finance_opening_backfill`` nach; jede
  Änderung einer noch nicht eröffneten Rechnung im doppischen Buch eröffnet sie zuerst. «Rückgängig» einer Kassenbuch-
  Zahlung im doppischen Buch bucht die Wiedereröffnung (Debitoren an Ertrag) - Rechenweg in ``invoice_ledger``.
* Alle Kassenbuch-Buchungen einer Zahlung stehen in ``invoice_payment.booking_ids`` (Sperrgrund ``invoice_payment``).

Empfängerwege (1.19 GP3): Mitglied (``recipient_user_id``), Geschäftspartner (``partner_id``) oder eingetippte
Dritt-Adresse - genau einer (``ck_invoice_one_recipient``). Die Adresse wird beim Ausstellen frisch aus dem
Stamm eingefroren; geschützt (Kontaktdaten-Recht + zweiter Faktor) ist sie ausser bei Firmen-Partnern
(``address_protected``). «Rechnungen einer Person» nur über ``concerns_person``.

Die Rechnung ist nach dem Ausstellen unveränderlich (Trigger HX006); Korrektur nur über
Gutschrift/Storno mit Grund. Die Referenz (QRR/SCOR) entsteht serverseitig (nie vom Client),
die QR-IBAN entscheidet den Typ (QR-IBAN -> QRR, sonst SCOR). Adressen kommen serverseitig in den
Snapshot, damit die ausgestellte Rechnung unabhängig von späteren Stammdaten-Änderungen bleibt.
"""

from __future__ import annotations

import secrets
import uuid
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from sqlalchemy.sql.elements import ColumnElement

from app.core.swiss_date import swiss_today
from app.documents.locking import lock_row
from app.models.entities import (
    AppUser,
    Event,
    FinanceAccount,
    FinanceBook,
    Invoice,
    InvoiceFee,
    InvoiceLine,
    InvoicePayment,
    LedgerAccount,
    PersonContact,
    Tenant,
    TenantOrganizationDetails,
)
from app.models.partner_entities import BusinessPartner
from app.services import invoice_ledger, invoice_math, invoice_vat_service, journal_service, public_id_service, qr_bill
from app.services.journal_service import _ResolvedLine

MESSAGE_MAX = 140
DESCRIPTION_MAX = 200


class InvoiceError(ValueError):
    """Fachlicher, kuratierter Fehler (Route: 409/422). ``code`` übersetzt das Frontend."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


# --- kleine Hilfen -----------------------------------------------------------------------------

def _require_vat_open(db: Session, invoice: Invoice, on: date) -> None:
    """«MWST abgerechnet bis» (2230): kein neuer MWST-wirksamer Beleg (Ausstellung, Gutschrift) mit Datum in der schon
    abgerechneten Periode - klare Ablehnung statt stiller Umdatierung (Entscheid Nutzer 25.12.2026)."""
    from app.services import fiscal_year_service

    until = fiscal_year_service.vat_settled_for(db, invoice.book_id, on)
    if until is not None:
        raise InvoiceError(
            f"Die MWST ist bis {until.strftime('%d.%m.%Y')} abgerechnet. Wähle ein Datum danach.", code="vat_period_settled"
        )


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _rappen_to_decimal(rappen: int) -> Decimal:
    return Decimal(rappen) / Decimal(100)


def _book(db: Session, tenant_id: int, book_id: int) -> FinanceBook:
    book = db.scalar(select(FinanceBook).where(FinanceBook.id == book_id, FinanceBook.tenant_id == tenant_id))
    if book is None:
        raise InvoiceError("Buch nicht gefunden.", code="book_not_found")
    return book


def _invoice_in_book(db: Session, tenant_id: int, public_id: uuid.UUID) -> Invoice:
    invoice = public_id_service.get_by_public_id(db, Invoice, public_id, tenant_id=tenant_id)
    if invoice is None:
        raise InvoiceError("Rechnung nicht gefunden.", code="not_found")
    return invoice



def _guard_double_era(db: Session, invoice: Invoice) -> None:
    """Rückweg doppelt -> Kassenbuch (1.19): eine Rechnung aus der Zeit der doppelten Buchhaltung (mit Ausstellungs-/
    Eröffnungsbuchung) wird im umgestellten Buch nicht mehr verändert - ein Rückgängig, eine Zahlung, Gutschrift, Storno,
    Mahngebühr oder Ausbuchung buchte sonst nach Kassenbuch-Art und zählte Ertrag doppelt bzw. liesse Debitoren offen
    (Finanz-Review H1). Korrektur bei Bedarf über eine einfache Buchung im Kassenbuch."""
    from app.services import invoice_ledger

    book = db.get(FinanceBook, invoice.book_id)
    if book is not None and book.method == "cashbook" and book.cashbook_since is not None and invoice_ledger.has_booking(invoice):
        raise InvoiceError("Die Rechnung stammt aus der doppelten Buchhaltung dieses Buchs und lässt sich im Kassenbuch nicht "
                           "mehr ändern.", code="double_era_invoice")

def lines_of(db: Session, invoice_id: int) -> list[InvoiceLine]:
    return list(
        db.scalars(
            select(InvoiceLine).where(InvoiceLine.invoice_id == invoice_id).order_by(InvoiceLine.position)
        )
    )


def payments_of(db: Session, invoice_id: int) -> list[InvoicePayment]:
    return list(
        db.scalars(
            select(InvoicePayment).where(InvoicePayment.invoice_id == invoice_id).order_by(InvoicePayment.paid_on, InvoicePayment.id)
        )
    )


def subject_user():
    """«Betrifft Mitglied» (Bau-Prüfung 2.2): ``COALESCE(subject_user_id, recipient_user_id)`` - das Kind,
    wenn die Eltern zahlen, sonst das adressierte Mitglied. Einzige Stelle dieser Regel; Beitragsstatus
    (``dues_service.member_status``), «Meine Rechnungen» (Teil «betrifft mich») und ``concerns_person``
    lesen nur sie."""
    return func.coalesce(Invoice.subject_user_id, Invoice.recipient_user_id)


def member_partner_id(tenant_id: int, user_id: int):
    """Skalar-Unterabfrage: ID des Mitglieds-Partners der Person (oder NULL), mandantenscharf."""
    return (
        select(BusinessPartner.id)
        .where(BusinessPartner.tenant_id == tenant_id, BusinessPartner.member_user_id == user_id)
        .scalar_subquery()
    )


def addressed_to_person(tenant_id: int, user_id: int) -> ColumnElement[bool]:
    """Rechnung ist an die Person selbst adressiert: als Mitglied (``recipient_user_id``) oder an ihren
    Mitglieds-Partner (sie zahlt, z. B. für ihr Kind). Nur solche Rechnungen zeigt «Meine Rechnungen»
    vollständig samt PDF (Entscheid E3: wer nur *betroffen* ist, sieht nur offen/bezahlt)."""
    # COALESCE: ohne Mitglieds-Partner ist der Vergleich NULL - so bleibt auch ``~addressed_to_person`` eindeutig
    return (Invoice.tenant_id == tenant_id) & func.coalesce(or_(
        Invoice.recipient_user_id == user_id, Invoice.partner_id == member_partner_id(tenant_id, user_id),
    ), False)


def concerns_person(tenant_id: int, user_id: int) -> ColumnElement[bool]:
    """Einzige Regel «Rechnung gehört zu dieser Person» (1.19 GP3, Bau-Prüfung 2.2): die Rechnung
    *betrifft* sie (``subject_user``) **oder** ist an ihren Mitglieds-Partner adressiert (sie zahlt als
    Geschäftspartner). Alle Leser, die «Rechnungen einer Person» brauchen (Löschsperre, Datenauskunft),
    nutzen diese Bedingung, sonst fällt eine an Partner adressierte Rechnung still heraus.
    Mandantenscharf (auch der Partner-Unterabfrage)."""
    return (Invoice.tenant_id == tenant_id) & or_(
        subject_user() == user_id,
        Invoice.partner_id == member_partner_id(tenant_id, user_id),
    )


def has_open_invoices(db: Session, tenant_id: int, user_id: int) -> bool:
    """Offene Rechnungen einer Person (für die P7-Löschfrist-Regel), über ``concerns_person``."""
    return db.scalar(
        select(func.count())
        .select_from(Invoice)
        .where(concerns_person(tenant_id, user_id), Invoice.status.in_(("issued", "partially_paid")))
    ) > 0


# --- Snapshots ---------------------------------------------------------------------------------

def effective_iban(db: Session, tenant_id: int, book: FinanceBook) -> dict:
    """Wirksame Gläubiger-IBAN: QR-IBAN/IBAN des Buchs, sonst IBAN der Organisationsangaben.

    Eine Quelle für Rechnungs-Snapshot und Einstellungs-Antwort (Editor-Hinweis «IBAN fehlt»).
    Liefert iban (normalisiert, oder None), source (book|organization|none), type (qr_iban|iban|
    invalid|none) und error (Meldung bei ungültiger IBAN, sonst None).
    """
    org_iban = db.scalar(select(TenantOrganizationDetails.iban).where(TenantOrganizationDetails.tenant_id == tenant_id))
    book_raw = (book.qr_iban or "").replace(" ", "")
    org_raw = (org_iban or "").replace(" ", "")
    raw, source = (book_raw, "book") if book_raw else (org_raw, "organization")
    if not raw:
        return {"iban": None, "source": "none", "type": "none", "error": None}
    try:
        iban = qr_bill.normalize_iban(raw)
    except qr_bill.QrBillError as exc:
        return {"iban": None, "source": source, "type": "invalid", "error": str(exc)}
    return {"iban": iban, "source": source, "type": "qr_iban" if qr_bill.is_qr_iban(iban) else "iban", "error": None}


def _creditor_snapshot(db: Session, tenant_id: int, book: FinanceBook) -> dict:
    """Gläubiger (Organisation) aus den Organisationsangaben + QR-IBAN des Buchs."""
    org = db.scalar(select(TenantOrganizationDetails).where(TenantOrganizationDetails.tenant_id == tenant_id))
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == tenant_id)) or ""
    eff = effective_iban(db, tenant_id, book)
    if eff["type"] == "none":
        raise InvoiceError("Für dieses Buch ist keine QR-IBAN hinterlegt.", code="no_qr_iban")
    if eff["type"] == "invalid":
        raise InvoiceError(eff["error"], code="iban_invalid")
    iban, iban_type = eff["iban"], eff["type"]
    return {
        "name": qr_bill.sanitize_for_qr(tenant_name).strip(),
        "street": qr_bill.sanitize_for_qr(org.street if org else "").strip(),
        "building_number": qr_bill.sanitize_for_qr(org.house_number if org else "").strip(),
        "postal_code": (org.postal_code if org else "").strip(),
        "town": qr_bill.sanitize_for_qr(org.city if org else "").strip(),
        "country": ((org.country if org else "") or "CH").strip().upper(),
        "iban": iban,
        "iban_type": iban_type,
    }


def _recipient_snapshot_for_user(db: Session, tenant_id: int, user: AppUser) -> dict:
    contact = db.scalar(
        select(PersonContact).where(PersonContact.tenant_id == tenant_id, PersonContact.user_id == user.id)
    )
    name = (user.display_name or f"{user.first_name or ''} {user.last_name or ''}").strip()
    return {
        "name": qr_bill.sanitize_for_qr(name).strip(),
        "street": qr_bill.sanitize_for_qr(contact.street if contact else "").strip(),
        "building_number": "",
        "postal_code": (contact.zip if contact else "").strip(),
        "town": qr_bill.sanitize_for_qr(contact.town if contact else "").strip(),
        "country": ((contact.country if contact else "") or "CH").strip().upper(),
        "email": user.email,
        "language": user.preferred_language or "de",
        "address_type": "S",
        "has_address": bool(contact and contact.street and contact.zip and contact.town),
        "kind": KIND_MEMBER,
    }


# Empfängerart im Snapshot (1.19 GP3): steuert, ob die Adresse eine geschützte Kontaktadresse ist.
# Ältere Snapshots haben kein ``kind``: dann Mitglied (recipient_user_id) bzw. Dritt-Adresse.
KIND_MEMBER = "member"
KIND_PARTNER_PERSON = "partner_person"
KIND_PARTNER_ORGANIZATION = "partner_organization"
KIND_THIRD_PARTY = "third_party"
# QR-Zahlteil (SIX IG 2.x, Typ S): Höchstlängen je Feld - länger wird nicht gekürzt, sondern abgelehnt
QR_NAME_MAX = 70


def recipient_kind(invoice: Invoice) -> str:
    kind = (invoice.recipient_snapshot or {}).get("kind")
    if kind in (KIND_MEMBER, KIND_PARTNER_PERSON, KIND_PARTNER_ORGANIZATION, KIND_THIRD_PARTY):
        return kind
    if invoice.partner_id is not None:
        return KIND_PARTNER_PERSON  # vorsichtig: ohne Angabe als Privatperson behandeln
    return KIND_MEMBER if invoice.recipient_user_id is not None else KIND_THIRD_PARTY


def address_protected(invoice: Invoice) -> bool:
    """Ist die Empfängeradresse eine geschützte Kontaktadresse (GP-02, Entscheid E2 b)? Ja für
    Mitglieder, Privatpersonen als Geschäftspartner und eingetippte Dritt-Adressen (sie sind fast immer
    Privatpersonen, z. B. Eltern); nein nur für Firmen/Organisationen als Geschäftspartner. Die Art
    kommt aus dem eingefrorenen Snapshot: ein späterer Wechsel der Partner-Art legt ausgestellte
    Rechnungen nicht offen."""
    return recipient_kind(invoice) != KIND_PARTNER_ORGANIZATION


ADDRESS_VIEW_AUDIT_ACTION = "finance_invoice.address_viewed"
ADDRESS_VIEW_AUDIT_MINUTES = 10


def audit_address_view(db: Session, *, viewer, invoice: Invoice) -> bool:
    """Ansehen einer eingetippten Dritt-Adresse protokollieren (ohne Werte, gedrosselt je Betrachter
    und Rechnung). Mitglieder und Geschäftspartner protokollieren ihre eigenen Wege
    (``person_contact_service.audit_view`` bzw. ``business_partner_service.audit_view``). Bewusste
    Ausnahme von SECURITY-RULES 3.1 wie dort (append-only-Nachweis). Committet."""
    from sqlalchemy import text as sql_text

    from app.services.audit_service import AuditService

    recent = db.scalar(
        sql_text(
            "SELECT 1 FROM audit_log WHERE actor_user_id = :viewer AND tenant_id = :tenant_id AND action = :action"
            " AND entity_type = 'invoice' AND entity_id = :invoice"
            " AND created_at > now() - make_interval(mins => :minutes) LIMIT 1"
        ),
        {"viewer": viewer.user_id, "tenant_id": viewer.current_tenant_id, "action": ADDRESS_VIEW_AUDIT_ACTION,
         "invoice": invoice.id, "minutes": ADDRESS_VIEW_AUDIT_MINUTES},
    )
    if recent is not None:
        return False
    AuditService().log(db, action=ADDRESS_VIEW_AUDIT_ACTION, actor=viewer, tenant_id=viewer.current_tenant_id,
                       entity_type="invoice", entity_id=invoice.id)
    return True


def _partner_for_invoice(db: Session, tenant_id: int, public_id: uuid.UUID) -> BusinessPartner:
    partner = public_id_service.get_by_public_id(db, BusinessPartner, public_id, tenant_id=tenant_id)
    if partner is None:
        raise InvoiceError("Geschäftspartner nicht gefunden.", code="partner_not_found")
    _require_partner_usable(partner)
    return partner


def _require_partner_usable(partner: BusinessPartner) -> None:
    if partner.anonymized_at is not None or partner.status != "active":
        raise InvoiceError("Der Geschäftspartner ist archiviert.", code="partner_inactive")


def _recipient_snapshot_for_partner(db: Session, tenant_id: int, partner: BusinessPartner) -> dict:
    """Empfänger-Snapshot eines Geschäftspartners. Mitglieds-Partner lesen Name/Adresse aus
    ``app_user``/``person_contact`` (ein Adressstamm), sonst aus dem Partner selbst. Dieselbe
    ``sanitize_for_qr``-Strecke wie bei Mitgliedern; eine unvollständige Adresse ergibt
    ``has_address = false`` (der QR-Zahlteil druckt dann keinen Zahlungspflichtigen, nie eine halbe
    Adresse)."""
    if partner.member_user_id is not None:
        user = db.scalar(select(AppUser).where(AppUser.tenant_id == tenant_id, AppUser.id == partner.member_user_id))
        if user is None:
            raise InvoiceError("Geschäftspartner nicht gefunden.", code="partner_not_found")
        snapshot = _recipient_snapshot_for_user(db, tenant_id, user)
        contact = db.scalar(
            select(PersonContact).where(PersonContact.tenant_id == tenant_id, PersonContact.user_id == user.id)
        )
        snapshot["address_extra"] = qr_bill.sanitize_for_qr(contact.address_extra if contact else "").strip()
        snapshot["kind"] = KIND_PARTNER_PERSON
        snapshot["partner_number"] = partner.number
        return snapshot
    if partner.kind == "organization":
        name = partner.name or ""
    else:
        name = " ".join(part for part in (partner.first_name, partner.last_name) if part)
    name = qr_bill.sanitize_for_qr(name).strip()
    if not name:
        raise InvoiceError("Name des Empfängers fehlt.", code="recipient_name")
    if len(name) > QR_NAME_MAX:
        raise InvoiceError("Name des Empfängers ist für den QR-Zahlteil zu lang.", code="recipient_name_too_long")
    street = qr_bill.sanitize_for_qr(partner.street).strip()
    postal_code = (partner.postal_code or "").strip()
    town = qr_bill.sanitize_for_qr(partner.town).strip()
    return {
        "name": name,
        "address_extra": qr_bill.sanitize_for_qr(partner.address_extra).strip(),
        "street": street,
        "building_number": qr_bill.sanitize_for_qr(partner.building_number).strip(),
        "postal_code": postal_code,
        "town": town,
        "country": (partner.country or "CH").strip().upper(),
        "email": partner.email or None,
        "language": partner.language or "de",
        "address_type": "S",
        "has_address": bool(street and postal_code and town),
        "kind": KIND_PARTNER_ORGANIZATION if partner.kind == "organization" else KIND_PARTNER_PERSON,
        "partner_number": partner.number,
    }


def _recipient_snapshot_for_third_party(data: dict) -> dict:
    """Dritt-Adresse (kein Mitglied). Vom Aufrufer erfasst, ohne ``participants.contact_details``."""
    name = qr_bill.sanitize_for_qr(data.get("name", "")).strip()
    if not name:
        raise InvoiceError("Name des Empfängers fehlt.", code="recipient_name")
    return {
        "name": name,
        "street": qr_bill.sanitize_for_qr(data.get("street", "")).strip(),
        "building_number": qr_bill.sanitize_for_qr(data.get("building_number", "")).strip(),
        "postal_code": (data.get("postal_code", "") or "").strip(),
        "town": qr_bill.sanitize_for_qr(data.get("town", "")).strip(),
        "country": (data.get("country", "") or "CH").strip().upper(),
        "email": (data.get("email") or None),
        "language": (data.get("language") or "de"),
        "address_type": "S",
        "has_address": bool(data.get("street") and data.get("postal_code") and data.get("town")),
        "kind": KIND_THIRD_PARTY,
    }


# --- Positionen / Beträge ----------------------------------------------------------------------

def _resolve_income_account(db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID) -> LedgerAccount:
    account = public_id_service.get_by_public_id(db, LedgerAccount, public_id, tenant_id=tenant_id)
    if account is None or account.book_id != book_id:
        raise InvoiceError("Ertragskonto nicht gefunden.", code="income_account_not_found")
    if account.is_group or account.is_archived:
        raise InvoiceError("Ertragskonto ist eine Gruppe oder archiviert.", code="income_account_invalid")
    if account.kind not in ("income", "clearing"):
        raise InvoiceError("Für eine Rechnungsposition ist ein Ertragskonto nötig.", code="income_account_kind")
    if account.template_key == invoice_vat_service.ROUNDING_ACCOUNT_TEMPLATE_KEY:
        # «Rundungsdifferenzen» (1.19 MW2) bucht nur die Rundung des Zahlbetrags, nie eine Position
        raise InvoiceError("Das Rundungskonto ist kein Ertragskonto für Positionen.", code="income_account_invalid")
    if account.template_key == FEE_ACCOUNT_TEMPLATE_KEY:
        # «Mahngebühren» (1.19 M2) bucht nur Gebühren aus Mahnungen, nie eine Position (sonst vermischen sich Gebühr und Ertrag)
        raise InvoiceError("Das Gebührenkonto ist kein Ertragskonto für Positionen.", code="income_account_invalid")
    return account


def _receivables_account(db: Session, book_id: int) -> LedgerAccount:
    account = db.scalar(
        select(LedgerAccount).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == "receivables")
    )
    if account is None:
        raise InvoiceError(
            "Dieses Buch hat kein Debitorenkonto (Buchhaltung mit vollem Kontenrahmen nötig).",
            code="no_receivables",
        )
    return account


def _resolve_event(db: Session, tenant_id: int, public_id: uuid.UUID | None) -> int | None:
    if public_id is None:
        return None
    internal = public_id_service.resolve_internal_id(db, Event, public_id, tenant_id=tenant_id)
    if internal is None:
        raise InvoiceError("Termin nicht gefunden.", code="event_not_found")
    return internal


# --- Entwurf anlegen / ändern ------------------------------------------------------------------

def create_draft(
    db: Session,
    *,
    tenant_id: int,
    book_id: int,
    actor_user_id: int,
    recipient_user_public_id: uuid.UUID | None,
    third_party: dict | None,
    currency: str,
    message: str | None,
    event_public_id: uuid.UUID | None,
    line_inputs: list[dict],
    draft_issue_date: date | None = None,
    recipient_partner_public_id: uuid.UUID | None = None,
    dues_run_id: int | None = None,
    subject_user_id: int | None = None,
    project_id: int | None = None,
    service_date: date | None = None,
    billing_specs: dict[uuid.UUID, tuple[str, int, int]] | None = None,
) -> Invoice:
    """Entwurf anlegen. Genau ein Empfängerweg: Mitglied (``recipient_user_public_id``),
    Geschäftspartner (``recipient_partner_public_id``, 1.19 GP3) oder eingetippte Dritt-Adresse
    (``third_party``). ``dues_run_id`` (intern, nur der Beitragslauf) verknüpft die Rechnung mit ihrem
    Lauf; der FK prüft die Mandantengleichheit. ``subject_user_id`` (intern, Beitragslauf GP4): das
    betroffene Mitglied, wenn ein Zahler-Partner die Rechnung erhält - nur zusammen mit einem Partner
    (``ck_invoice_subject_with_partner``) und nur ein Mitglied desselben Mandanten."""
    book = _book(db, tenant_id, book_id)
    currency = (currency or book.currency or "CHF").upper()
    if currency != "CHF":
        # Release 1.18: nur CHF (Entscheid 5a). EUR ist vorbereitet, aber nicht freigegeben.
        raise InvoiceError("In dieser Version sind nur CHF-Rechnungen möglich.", code="currency_unsupported")

    recipient_user_id, partner_id, recipient_snapshot = _resolve_recipient(
        db, tenant_id, recipient_user_public_id=recipient_user_public_id,
        recipient_partner_public_id=recipient_partner_public_id, third_party=third_party,
    )
    if recipient_snapshot is None:
        raise InvoiceError("Empfänger (Person oder Adresse) fehlt.", code="recipient_missing")

    creditor_snapshot = _creditor_snapshot(db, tenant_id, book)
    event_internal = _resolve_event(db, tenant_id, event_public_id)

    invoice = Invoice(
        tenant_id=tenant_id,
        book_id=book_id,
        status="draft",
        recipient_user_id=recipient_user_id,
        partner_id=partner_id,
        subject_user_id=_subject_for(db, tenant_id, subject_user_id, partner_id),
        dues_run_id=dues_run_id,
        recipient_snapshot=recipient_snapshot,
        creditor_snapshot=creditor_snapshot,
        currency=currency,
        total_rappen=0,
        paid_rappen=0,
        reference_type="NON",
        message=(message or None),
        event_id=event_internal,
        # Projekt (1.19 P3): intern, von der Route aufgelöst (sichtbar, nicht beendet, eigener Mandant; FK
        # (tenant_id, project_id) zusätzlich)
        project_id=project_id,
        draft_issue_date=draft_issue_date,
        # Leistungsdatum (1.19 MW2): bestimmt bei MWST den Satz (Art. 115 MWSTG), sonst Rechnungsdatum
        service_date=service_date,
        created_by=actor_user_id,
        updated_by=actor_user_id,
    )
    db.add(invoice)
    db.flush()
    # billing_specs (intern, nur die Verrechnung 1.19 P8): Menge/Satz der Leistungs-Zeilen, deren billing_item der
    # Dienst gleich danach anlegt
    _replace_lines(db, invoice, line_inputs, actor_user_id=actor_user_id, billing_specs=billing_specs or {})
    return invoice


def manual_subject(db: Session, tenant_id: int, subject_user_id: int | None, partner_id: int | None) -> int | None:
    """«Betrifft Mitglied» von Hand im Editor (1.19 Design Nr. 54): wie ``_subject_for`` und zusätzlich nur ein Mitglied,
    für das der Geschäftspartner heute bestätigt zahlt (Zahler-Zuordnung GP4) - die Rechnung zählt dann zu dessen
    Beitragsstand."""
    subject = _subject_for(db, tenant_id, subject_user_id, partner_id)
    if subject is None:
        return None
    from app.models.partner_entities import PartnerPayerLink

    today = swiss_today()
    link = db.scalar(select(PartnerPayerLink.id).where(
        PartnerPayerLink.tenant_id == tenant_id, PartnerPayerLink.partner_id == partner_id,
        PartnerPayerLink.member_user_id == subject, PartnerPayerLink.status == "confirmed",
        PartnerPayerLink.valid_from <= today,
        (PartnerPayerLink.valid_to.is_(None)) | (PartnerPayerLink.valid_to >= today),
    ).limit(1))
    if link is None:
        raise InvoiceError("Der Geschäftspartner zahlt nicht für dieses Mitglied.", code="subject_not_payer")
    return subject


def _subject_for(db: Session, tenant_id: int, subject_user_id: int | None, partner_id: int | None) -> int | None:
    if subject_user_id is None:
        return None
    if partner_id is None:
        raise InvoiceError("«Betrifft» nur bei Rechnung an einen Geschäftspartner.", code="subject_without_partner")
    if db.scalar(select(AppUser.id).where(AppUser.tenant_id == tenant_id, AppUser.id == subject_user_id)) is None:
        raise InvoiceError("Mitglied nicht gefunden.", code="subject_not_found")
    return subject_user_id


def _resolve_recipient(
    db: Session, tenant_id: int, *, recipient_user_public_id: uuid.UUID | None,
    recipient_partner_public_id: uuid.UUID | None, third_party: dict | None,
) -> tuple[int | None, int | None, dict | None]:
    """(recipient_user_id, partner_id, snapshot) für genau einen Empfängerweg; (None, None, None),
    wenn keiner übergeben ist. Mehr als einer ist ein Fehler (das Schema prüft es auch)."""
    given = sum(x is not None for x in (recipient_user_public_id, recipient_partner_public_id, third_party))
    if given > 1:
        raise InvoiceError("Genau ein Empfänger (Person, Geschäftspartner oder Adresse).", code="recipient_ambiguous")
    if recipient_user_public_id is not None:
        user = public_id_service.get_by_public_id(db, AppUser, recipient_user_public_id, tenant_id=tenant_id)
        if user is None:
            raise InvoiceError("Empfänger nicht gefunden.", code="recipient_not_found")
        return user.id, None, _recipient_snapshot_for_user(db, tenant_id, user)
    if recipient_partner_public_id is not None:
        partner = _partner_for_invoice(db, tenant_id, recipient_partner_public_id)
        return None, partner.id, _recipient_snapshot_for_partner(db, tenant_id, partner)
    if third_party is not None:
        return None, None, _recipient_snapshot_for_third_party(third_party)
    return None, None, None


def update_draft(
    db: Session,
    invoice: Invoice,
    *,
    actor_user_id: int,
    message: str | None = None,
    event_public_id: uuid.UUID | None = None,
    clear_event: bool = False,
    line_inputs: list[dict] | None = None,
    recipient_user_public_id: uuid.UUID | None = None,
    third_party: dict | None = None,
    draft_issue_date: date | None = None,
    set_draft_issue_date: bool = False,
    recipient_partner_public_id: uuid.UUID | None = None,
    project_id: int | None = None,
    set_project: bool = False,
    service_date: date | None = None,
    set_service_date: bool = False,
    subject_user_id: int | None = None,
    set_subject: bool = False,
) -> Invoice:
    if invoice.status != "draft":
        raise InvoiceError("Nur Entwürfe lassen sich ändern.", code="not_draft")
    if message is not None:
        invoice.message = message or None
    if set_draft_issue_date:
        invoice.draft_issue_date = draft_issue_date
    if set_service_date:
        invoice.service_date = service_date
    if clear_event:
        invoice.event_id = None
    elif event_public_id is not None:
        invoice.event_id = _resolve_event(db, invoice.tenant_id, event_public_id)
    if set_project and project_id != invoice.project_id:
        if billing_specs_of(db, invoice):
            # Leistungen gehören zu ihrem Projekt (1.19 P8): Projekt eines Verrechnungs-Entwurfs bleibt
            raise InvoiceError("Das Projekt eines Entwurfs aus der Verrechnung ist fest.", code="billing_project_fixed")
        invoice.project_id = project_id
    recipient_user_id, partner_id, snapshot = _resolve_recipient(
        db, invoice.tenant_id, recipient_user_public_id=recipient_user_public_id,
        recipient_partner_public_id=recipient_partner_public_id, third_party=third_party,
    )
    if snapshot is not None:
        # Empfängerweg wechselt als Ganzes (ck_invoice_one_recipient: nie Mitglied und Partner zugleich)
        invoice.recipient_user_id = recipient_user_id
        invoice.partner_id = partner_id
        invoice.recipient_snapshot = snapshot
        # «Betrifft» gehört zum Zahler-Weg des Beitragslaufs: ein neuer Empfänger von Hand hebt ihn auf
        invoice.subject_user_id = None
    if set_subject:
        # «Betrifft Mitglied» von Hand (1.19 Design Nr. 54), nach dem Empfänger: nur zu einem zahlenden Partner
        invoice.subject_user_id = manual_subject(db, invoice.tenant_id, subject_user_id, invoice.partner_id)
    if line_inputs is not None:
        _replace_lines(db, invoice, line_inputs, actor_user_id=actor_user_id)
    elif set_draft_issue_date or set_service_date:
        # Geplantes Datum bzw. Leistungsdatum bestimmt im Entwurf den gültigen Steuersatz (1.19 MW): neu rechnen
        _apply_amounts(db, invoice, lines_of(db, invoice.id), invoice.draft_issue_date or swiss_today())
    invoice.updated_by = actor_user_id
    db.flush()
    return invoice


def delete_draft(db: Session, invoice: Invoice, *, actor_user_id: int) -> dict[str, int]:
    """Entwurf löschen (1.19 P8). Nur Entwürfe (keine Nummer vergeben, nichts gebucht - der Guard ``hocx_invoice_guard``
    lässt ausgestellte nie löschen). Leistungen aus der Verrechnung werden vorher freigegeben (Zeit wieder
    «freigegeben», Positionen wieder offen); Rückgabe: Anzahl freigegebener Leistungen."""
    invoice = lock_row(db, invoice)
    if invoice.status != "draft":
        raise InvoiceError("Nur Entwürfe lassen sich löschen.", code="not_draft")
    from app.services import project_billing_service

    released = project_billing_service.release_for_delete(db, invoice)
    db.delete(invoice)
    db.flush()
    return released


def _apply_amounts(db: Session, invoice: Invoice, lines: list[InvoiceLine], on_date: date) -> None:
    """Total (und bei MWST-pflichtigem Buch Netto/Steuer/Aufstellung) aus den Positionen. Einzige Stelle, die
    ``invoice.total_rappen`` aus Positionen setzt (Entwurf und Ausstellen)."""
    book = _book(db, invoice.tenant_id, invoice.book_id)
    try:
        invoice_vat_service.apply_to_invoice(db, invoice, book, lines, on_date)
    except invoice_vat_service.VatError as exc:
        raise InvoiceError(str(exc), code=exc.code) from exc
    except InvoiceError:
        raise
    except ValueError as exc:  # Rechenkern-Grenzen: feste Meldung, kein interner Text nach aussen
        raise InvoiceError("MWST-Berechnung ungültig.", code="vat_invalid") from exc
    if invoice.total_rappen <= 0:
        raise InvoiceError("Der Rechnungsbetrag muss positiv sein.", code="total_not_positive")


def billing_specs_of(db: Session, invoice: Invoice) -> dict[uuid.UUID, tuple[str, int, int]]:
    """Leistungs-Zeilen einer Rechnung (1.19 P8): ``line_key`` -> (Quelle, Menge in Hundertsteln, Satz/Preis), aus
    ``billing_item`` - die einzige Quelle für Menge und Satz einer erzeugten Zeile."""
    from app.models.billing_entities import BillingItem

    rows = db.execute(
        select(BillingItem.line_key, BillingItem.source, func.sum(BillingItem.quantity_hundredths), func.min(BillingItem.unit_rappen),
               func.max(BillingItem.unit_rappen))
        .where(BillingItem.tenant_id == invoice.tenant_id, BillingItem.invoice_id == invoice.id)
        .group_by(BillingItem.line_key, BillingItem.source)
    ).all()
    specs: dict[uuid.UUID, tuple[str, int, int]] = {}
    for key, source, quantity, low, high in rows:
        if low != high or key in specs:
            raise InvoiceError("Leistungen der Zeile uneinheitlich.", code="billing_inconsistent")
        specs[key] = (source, int(quantity), int(low))
    return specs


def _replace_lines(db: Session, invoice: Invoice, line_inputs: list[dict], *, actor_user_id: int,
                   billing_specs: dict[uuid.UUID, tuple[str, int, int]] | None = None) -> None:
    """Positionen des Entwurfs ersetzen. Zeilen aus der Verrechnung (1.19 P8, ``billing_key``) überstehen jedes Speichern:
    jede muss genau einmal mitkommen (entfernen nur über ``project_billing_service.remove_line``), Menge und Satz
    kommen aus ``billing_item`` (bzw. ``billing_specs`` beim Erzeugen), nie vom Client; änderbar sind Text, Ertragskonto,
    MWST-Satz und Reihenfolge."""
    if not line_inputs:
        raise InvoiceError("Mindestens eine Position nötig.", code="no_lines")
    if len(line_inputs) > 200:
        raise InvoiceError("Höchstens 200 Positionen.", code="too_many_lines")
    specs = billing_specs if billing_specs is not None else billing_specs_of(db, invoice)
    given_keys = [raw.get("billing_key") for raw in line_inputs if raw.get("billing_key") is not None]
    if len(set(given_keys)) != len(given_keys) or set(given_keys) != set(specs):
        raise InvoiceError("Leistungs-Zeilen fehlen oder sind unbekannt.", code="billing_line_missing")
    for existing in lines_of(db, invoice.id):
        db.delete(existing)
    db.flush()
    from app.services.invoice_math import line_amount_rappen

    book = _book(db, invoice.tenant_id, invoice.book_id)
    try:
        invoice_vat_service.resolve_line_codes(db, book, [raw.get("vat_code") for raw in line_inputs])
    except invoice_vat_service.VatError as exc:
        raise InvoiceError(str(exc), code=exc.code) from exc
    new_lines: list[InvoiceLine] = []
    for index, raw in enumerate(line_inputs, start=1):
        description = (raw.get("description") or "").strip()
        if not description:
            raise InvoiceError("Jede Position braucht eine Bezeichnung.", code="line_description")
        if len(description) > DESCRIPTION_MAX:
            raise InvoiceError("Positionsbezeichnung zu lang.", code="line_description_len")
        billing_key = raw.get("billing_key")
        if billing_key is not None:
            billing_source, quantity_milli, unit_rappen = specs[billing_key]
        else:
            billing_source = None
            quantity_milli = int(round(float(raw.get("quantity", 1)) * 100))
            unit_rappen = int(raw["unit_rappen"])
        if quantity_milli <= 0:
            raise InvoiceError("Menge muss grösser als 0 sein.", code="line_quantity")
        amount_rappen = line_amount_rappen(quantity_milli, unit_rappen)
        income = _resolve_income_account(db, invoice.tenant_id, invoice.book_id, raw["income_account_id"])
        event_internal = _resolve_event(db, invoice.tenant_id, raw.get("event_id"))
        line = InvoiceLine(
            tenant_id=invoice.tenant_id,
            invoice_id=invoice.id,
            position=index,
            description=description,
            quantity=Decimal(quantity_milli) / Decimal(100),
            unit_rappen=unit_rappen,
            amount_rappen=amount_rappen,  # netto (1.19 MW: Preise exklusive MWST)
            income_account_id=income.id,
            event_id=event_internal,
            vat_code=(raw.get("vat_code") or None),
            # Leistungs-Zeile (1.19 P8): Projekt der Rechnung, Herkunftsmarke
            project_id=invoice.project_id if billing_key is not None else None,
            billing_key=billing_key,
            billing_source=billing_source,
        )
        db.add(line)
        new_lines.append(line)
    db.flush()
    _apply_amounts(db, invoice, new_lines, invoice.draft_issue_date or swiss_today())
    db.flush()


# --- Ausstellen --------------------------------------------------------------------------------

def issue_invoice(db: Session, invoice: Invoice, *, actor_user_id: int, issue_date: date | None = None) -> Invoice:
    invoice = lock_row(db, invoice)  # parallele Ausstellung/Zahlung: frischen Stand prüfen
    if invoice.status != "draft":
        raise InvoiceError("Nur Entwürfe lassen sich ausstellen.", code="not_draft")
    lines = lines_of(db, invoice.id)
    if not lines:
        raise InvoiceError("Die Rechnung hat keine Positionen.", code="no_lines")
    book = _book(db, invoice.tenant_id, invoice.book_id)
    _refresh_recipient_snapshot(db, invoice)
    # Rangfolge: ausdrücklich übergebenes Datum > im Entwurf geplantes Datum > heute.
    issue = issue_date or invoice.draft_issue_date or swiss_today()
    _require_vat_open(db, invoice, issue)
    # Beträge mit dem Rechnungsdatum festlegen (1.19 MW: gültiger Steuersatz, Nummer/Konto/Rundung des Buchs als
    # Schnappschuss; ohne MWST unverändert Summe der Positionen). Danach eingefroren (HX006).
    _apply_amounts(db, invoice, lines, issue)
    if invoice.payable_rounding_rappen:
        # Rundungsdifferenz des Zahlbetrags (1.19 MW2/MW3, alle Rechnungen): Konto «Rundungsdifferenzen» als Schnappschuss
        invoice.rounding_account_id = invoice_vat_service.ensure_rounding_account(db, book).id
    db.flush()
    invoice.issue_date = issue
    invoice.due_date = issue + timedelta(days=int(book.payment_terms_days or 30))
    invoice.issued_at = _now()
    invoice.issued_by = actor_user_id
    invoice.updated_by = actor_user_id

    # Referenz serverseitig (nie vom Client): QR-IBAN -> QRR, sonst SCOR. Die ersten Stellen der
    # Referenz enthalten die (je Mandant eindeutige) Rechnungs-ID, daher ist die Referenz schon
    # dadurch eindeutig (uq_invoice_reference ist die Absicherung); die 10 Zufallsziffern machen sie
    # nicht erratbar.
    iban = invoice.creditor_snapshot["iban"]
    random_digits = f"{secrets.randbelow(10 ** 10):010d}"
    ref_type, reference = qr_bill.build_reference(
        iban=iban, currency=invoice.currency, invoice_id=invoice.id, random_digits=random_digits
    )
    invoice.reference_type = ref_type
    invoice.reference = reference

    # Nummer vergibt der Trigger beim Statuswechsel auf 'issued'.
    invoice.status = "issued"
    db.flush()
    db.refresh(invoice, ["number"])

    # Buchung «Debitoren an Ertrag» nur bei doppelter Buchhaltung.
    if book.method == "double":
        _book_issue(db, invoice, lines, actor_user_id=actor_user_id)
    db.flush()
    return invoice


def _refresh_recipient_snapshot(db: Session, invoice: Invoice) -> None:
    """Adresse beim Ausstellen frisch aus dem Stamm einfrieren (GP3): ein Geschäftspartner oder ein
    Mitglied, dessen Adresse sich seit dem Entwurf geändert hat, bekommt die Rechnung an die aktuelle
    Adresse. Danach ist der Snapshot unveränderlich (HX006). Dritt-Adressen haben keinen Stamm."""
    if invoice.partner_id is not None:
        partner = db.scalar(
            select(BusinessPartner).where(BusinessPartner.tenant_id == invoice.tenant_id, BusinessPartner.id == invoice.partner_id)
        )
        if partner is None:
            raise InvoiceError("Geschäftspartner nicht gefunden.", code="partner_not_found")
        _require_partner_usable(partner)
        invoice.recipient_snapshot = _recipient_snapshot_for_partner(db, invoice.tenant_id, partner)
    elif invoice.recipient_user_id is not None:
        user = db.scalar(select(AppUser).where(AppUser.tenant_id == invoice.tenant_id, AppUser.id == invoice.recipient_user_id))
        if user is not None:
            invoice.recipient_snapshot = _recipient_snapshot_for_user(db, invoice.tenant_id, user)


def _book_issue(
    db: Session, invoice: Invoice, lines: list[InvoiceLine], *, actor_user_id: int | None, entry_date: date | None = None,
) -> None:
    # Kostenstelle «Projekt» (1.19 P3): das Projekt des Rechnungskopfs gilt für alle Ertragszeilen (wie der Termin).
    # invoice_line.project_id hat seit 2030 einen FK, wird beim Buchen aber (noch) nicht gelesen - erst die
    # Verrechnung (P8) setzt es; bis dahin schreibt es kein Weg.
    # MWST (1.19 MW): Debitoren brutto, Ertrag netto je Konto, Steuer als eine Zeile auf das Steuerkonto - OHNE Termin
    # und Projekt (die Steuer ist kein Ertrag des Projekts; die Projektrechnung zählt so nur den Netto-Erlös).
    receivables = _receivables_account(db, invoice.book_id)
    by_income: dict[int, int] = {}
    for line in lines:
        if line.income_account_id is None:
            raise InvoiceError("Position ohne Ertragskonto.", code="line_no_income")
        by_income[line.income_account_id] = by_income.get(line.income_account_id, 0) + line.amount_rappen
    resolved = [
        _ResolvedLine(
            account=receivables, debit_rappen=invoice.total_rappen, credit_rappen=0,
            currency=invoice.currency, text=None, event_internal_id=None,
        )
    ]
    for account_id, amount in by_income.items():
        if amount == 0:
            # Ertragskonto nur mit Gratis-Positionen (0.00): keine Buchungszeile (ck_ledger_line_amounts
            # verbietet 0/0); Soll = Haben bleibt, weil das Total diese Positionen auch nicht enthält.
            continue
        account = db.get(LedgerAccount, account_id)
        resolved.append(
            _ResolvedLine(
                account=account, debit_rappen=0, credit_rappen=amount,
                currency=invoice.currency, text=None, event_internal_id=invoice_event(invoice),
                project_internal_id=invoice.project_id,
            )
        )
    if invoice.vat_rappen:
        resolved.append(_vat_line(db, invoice, debit_rappen=0, credit_rappen=int(invoice.vat_rappen)))
    rounding = int(invoice.payable_rounding_rappen or 0)
    if rounding:
        # Aufrundung = Ertrag (Haben), Abrundung = Erlösminderung (Soll); ohne Termin/Projekt
        resolved.append(_rounding_line(db, invoice, debit_rappen=max(-rounding, 0), credit_rappen=max(rounding, 0)))
    entry = journal_service._write_entry(
        db, invoice.tenant_id, invoice.book_id, actor_user_id=actor_user_id or None,
        entry_date=entry_date or invoice.issue_date, description=f"Rechnung {invoice.number}", source="invoice", resolved=resolved,
    )
    invoice.ledger_entry_id = entry.id


def invoice_event(invoice: Invoice) -> int | None:
    return invoice.event_id


def _vat_account(db: Session, invoice: Invoice) -> LedgerAccount:
    """Steuerkonto der Rechnung (Schnappschuss beim Ausstellen, im Buch der Rechnung)."""
    account = db.get(LedgerAccount, invoice.vat_account_id) if invoice.vat_account_id else None
    if account is None or account.book_id != invoice.book_id or account.tenant_id != invoice.tenant_id:
        raise InvoiceError("Steuerkonto der Rechnung fehlt.", code="vat_account_missing")
    return account


def _vat_line(db: Session, invoice: Invoice, *, debit_rappen: int, credit_rappen: int) -> _ResolvedLine:
    # Bewusst ohne Termin/Projekt: Steuer gehört keiner Kostenstelle (Projekt-Ist = Netto-Erlös).
    return _ResolvedLine(
        account=_vat_account(db, invoice), debit_rappen=debit_rappen, credit_rappen=credit_rappen,
        currency=invoice.currency, text=None, event_internal_id=None,
    )


def _rounding_account(db: Session, invoice: Invoice) -> LedgerAccount:
    """Konto «Rundungsdifferenzen» der Rechnung (Schnappschuss beim Ausstellen, im Buch der Rechnung)."""
    account = db.get(LedgerAccount, invoice.rounding_account_id) if invoice.rounding_account_id else None
    if account is None or account.book_id != invoice.book_id or account.tenant_id != invoice.tenant_id:
        raise InvoiceError("Rundungskonto der Rechnung fehlt.", code="rounding_account_missing")
    return account


def _rounding_line(db: Session, invoice: Invoice, *, debit_rappen: int, credit_rappen: int) -> _ResolvedLine:
    # Wie die Steuer ohne Termin/Projekt: die Rappenrundung ist kein Projektertrag.
    return _ResolvedLine(
        account=_rounding_account(db, invoice), debit_rappen=debit_rappen, credit_rappen=credit_rappen,
        currency=invoice.currency, text=None, event_internal_id=None,
    )


# --- Zahlung -----------------------------------------------------------------------------------

def add_payment(
    db: Session,
    invoice: Invoice,
    *,
    actor_user_id: int,
    amount_rappen: int,
    paid_on: date,
    finance_account_public_id: uuid.UUID,
    source: str = "manual",
    auto: bool = False,
    note: str | None = None,
) -> tuple[InvoicePayment, list[int]]:
    """Bucht eine Zahlung und gibt die Zahlung **und** die Liste der dabei erzeugten
    ``FinanceTransaction``-IDs zurück. Im Kassenbuch erzeugt eine Zahlung je Ertragskonto der
    Rechnung eine eigene (Split-)Buchung - der Bankabgleich braucht ALLE dieser IDs, um «Rückgängig»
    exakt auf die eigenen Buchungen zu beschränken (F6-Race B1/M3), nicht nur ``finance_transaction_id``
    (die erste Buchung).

    ``amount_rappen`` ist der Geldbetrag. Mahngebühren (1.19 M2): die Zahlung tilgt nach OR 85 zuerst die offenen
    Gebühren (``invoice_math.allocate_payment``); ``payment.fee_rappen`` = Gebührenanteil, ``payment.amount_rappen`` =
    Rechnungsanteil. Doppelt: eine Buchung «Bank an Debitoren» über den ganzen Betrag; Kassenbuch: Rechnungsanteil wie bisher
    aufgeteilt, Gebührenanteil als eigene Einnahme auf «Mahngebühren»."""
    invoice = lock_row(db, invoice)  # zwei gleichzeitige Zahlungen dürfen den offenen Betrag nicht doppelt nutzen
    _guard_double_era(db, invoice)
    if invoice.status not in ("issued", "partially_paid"):
        raise InvoiceError("Zahlungen nur für ausgestellte, offene Rechnungen.", code="not_payable")
    if amount_rappen <= 0:
        raise InvoiceError("Der Zahlbetrag muss positiv sein.", code="amount_not_positive")
    # Überzahlung im manuellen F4-Weg ablehnen (Überzahlung/Guthaben kommt mit dem Bankabgleich F6);
    # so bleibt der Debitoren-Saldo nie negativ.
    principal_open = invoice.total_rappen - _settled_rappen(db, invoice.id)
    fees_open = fees_net_rappen(db, invoice.id) - fees_paid_rappen(db, invoice.id)
    if amount_rappen > principal_open + fees_open:
        raise InvoiceError("Der Zahlbetrag ist grösser als der offene Betrag.", code="amount_exceeds_open")
    fee_part, principal_part = invoice_math.allocate_payment(amount_rappen, fees_open, max(principal_open, 0))
    book = _book(db, invoice.tenant_id, invoice.book_id)
    account = public_id_service.get_by_public_id(db, FinanceAccount, finance_account_public_id, tenant_id=invoice.tenant_id)
    if account is None or account.book_id != invoice.book_id:
        raise InvoiceError("Geldkonto nicht gefunden (anderes Buch?).", code="finance_account_not_found")
    if book.method == "double":
        _ensure_opened(db, invoice, actor_user_id, paid_on)

    double = book.method == "double"
    if double:
        # «Bank an Debitoren» über den ganzen Geldbetrag (Gebühren und Rechnung liegen beide auf Debitoren)
        tx_ids, entry_id, split = _book_payment(
            db, invoice, account=account, amount_rappen=amount_rappen, paid_on=paid_on, double=True, actor_user_id=actor_user_id,
        )
        fee_tx_ids: list[int] = []
    else:
        if principal_part > 0:
            tx_ids, entry_id, split = _book_payment(
                db, invoice, account=account, amount_rappen=principal_part, paid_on=paid_on, double=False,
                actor_user_id=actor_user_id,
            )
        else:
            tx_ids, entry_id = [], None
            split = _empty_split() if invoice.payable_rounding_rappen is not None else None
        fee_tx_ids = _post_fee(db, invoice, account_id=account.id, rappen=fee_part, when=paid_on) if fee_part else []
    all_tx = [*tx_ids, *fee_tx_ids]
    payment = InvoicePayment(
        tenant_id=invoice.tenant_id, invoice_id=invoice.id, amount_rappen=principal_part, paid_on=paid_on,
        source=source, finance_transaction_id=(all_tx[0] if all_tx else None), ledger_entry_id=entry_id,
        auto=auto, note=note, created_by=actor_user_id, fee_rappen=fee_part,
        # Kassenbuch (1.19 MW3): gebuchte Aufteilung und alle Buchungen der Zahlung (Prüflauf, Rückgängig). Die Aufteilung
        # betrifft nur den Rechnungsanteil; die Gebührenbuchung steht nur in booking_ids.
        booked_split=split_to_json(split) if split is not None else None,
        transaction_ids=tx_ids if split is not None else None,
        booking_ids=all_tx,  # Sperrgrund «invoice_payment» (2190)
    )
    db.add(payment)
    db.flush()
    _recompute_status(db, invoice)
    invoice.updated_by = actor_user_id
    db.flush()
    return payment, all_tx


def _book_payment(
    db: Session, invoice: Invoice, *, account: FinanceAccount, amount_rappen: int, paid_on: date,
    double: bool, actor_user_id: int,
) -> tuple[list[int], int | None, dict | None]:
    """Zahlung buchen. double: «Bank an Debitoren» (eine einfache Buchung, Kategorie receivables).
    cashbook: «Bank an Ertragskonto der Position(en)» (+ Steuer- und Rundungskonto), fortlaufend aufgeteilt (1.19
    MW3): gebucht wird ``Sollwert(beglichen nachher) − bisher gebucht``. Rückgabe: IDs ALLER erzeugten
    ``FinanceTransaction`` (im Kassenbuch eine je Konto), Journal-ID, gebuchte Aufteilung (nur Kassenbuch)."""
    from app.models.entities import FinanceTransaction
    from app.services.invoice_math import allocate_rappen

    if double:
        receivables = _receivables_account(db, invoice.book_id)
        tx = FinanceTransaction(
            account_id=account.id, book_id=invoice.book_id, amount=_rappen_to_decimal(amount_rappen),
            description=f"Zahlung Rechnung {invoice.number}", transaction_date=paid_on,
            category_id=receivables.id, event_id=invoice.event_id, project_id=invoice.project_id,
        )
        db.add(tx)
        db.flush()
        return [tx.id], None, None

    if invoice.payable_rounding_rappen is not None:
        # Fortlaufend (ab 1.19 MW2/MW3): Sollwert für den beglichenen Betrag nach der Zahlung minus das bisher
        # Gebuchte - gleicht auch Abweichungen nach einem Rückgängig einer früheren Zahlung aus.
        before = _settled_rappen(db, invoice.id, credits=False)
        delta = split_minus(cashbook_target(db, invoice, before + amount_rappen), cashbook_booked(db, invoice))
        tx_ids = _post_split(db, invoice, account_id=account.id, split=delta, when=paid_on, label="Zahlung")
        return tx_ids, None, delta

    # Altbestand (Rechnung vor 2060 ohne Rundung): wie bisher - mit MWST kumuliert (2050), sonst je Zahlung verteilt.
    lines = lines_of(db, invoice.id)
    order, by_income = invoice_vat_service.net_by_income(lines)
    weights = [by_income[a] for a in order]
    if invoice.vat_number is not None:
        before = _settled_rappen(db, invoice.id, credits=False)
        parts, vat_part = invoice_math.split_with_vat(
            amount_rappen, weights, int(invoice.vat_rappen or 0), settled_before_rappen=before
        )
    else:
        parts, vat_part = allocate_rappen(amount_rappen, weights), 0
    legacy = {"income": dict(zip(order, parts)), "vat_rappen": vat_part, "rounding_rappen": 0}
    return _post_split(db, invoice, account_id=account.id, split=legacy, when=paid_on, label="Zahlung"), None, None


# --- Fortlaufende Aufteilung im Kassenbuch (1.19 MW3) ----------------------------------------------
#
# Eine Aufteilung ist ``{"income": {Ertragskonto-ID: Rappen}, "vat_rappen": n, "rounding_rappen": n}``. Invariante
# (Prüflauf finance_vat_consistency): Summe der gebuchten Aufteilungen aller Zahlungen = Sollwert des beglichenen
# Betrags (``invoice_math.settlement_at``); voll beglichen = genau Netto je Konto, Steuer und Rundung der Rechnung.

def _empty_split() -> dict:
    return {"income": {}, "vat_rappen": 0, "rounding_rappen": 0}


def split_minus(a: dict, b: dict) -> dict:
    keys = list(dict.fromkeys([*a["income"], *b["income"]]))
    return {
        "income": {k: a["income"].get(k, 0) - b["income"].get(k, 0) for k in keys},
        "vat_rappen": a["vat_rappen"] - b["vat_rappen"],
        "rounding_rappen": a["rounding_rappen"] - b["rounding_rappen"],
    }


def split_plus(a: dict, b: dict) -> dict:
    return split_minus(a, split_minus(_empty_split(), b))


def split_total(split: dict) -> int:
    return sum(split["income"].values()) + split["vat_rappen"] + split["rounding_rappen"]


def split_is_zero(split: dict) -> bool:
    return not any(split["income"].values()) and not split["vat_rappen"] and not split["rounding_rappen"]


def split_to_json(split: dict) -> dict:
    return {
        "income": [{"account_id": int(k), "rappen": int(v)} for k, v in split["income"].items() if v],
        "vat_rappen": int(split["vat_rappen"]), "rounding_rappen": int(split["rounding_rappen"]),
    }


def split_from_json(data: dict) -> dict:
    income: dict[int, int] = {}
    for item in data.get("income") or []:
        income[int(item["account_id"])] = income.get(int(item["account_id"]), 0) + int(item["rappen"])
    return {"income": income, "vat_rappen": int(data.get("vat_rappen") or 0),
            "rounding_rappen": int(data.get("rounding_rappen") or 0)}


def cashbook_target(db: Session, invoice: Invoice, settled_rappen: int) -> dict:
    """Sollwert der Aufteilung für einen beglichenen Zahlungsbetrag (Ertrag je Konto in Positionsreihenfolge)."""
    order, by_income = invoice_vat_service.net_by_income(lines_of(db, invoice.id))
    parts, tax, rnd = invoice_math.settlement_at(
        settled_rappen, [by_income[a] for a in order], int(invoice.vat_rappen or 0), int(invoice.payable_rounding_rappen or 0)
    )
    return {"income": dict(zip(order, parts)), "vat_rappen": tax, "rounding_rappen": rnd}


def payment_splits(db: Session, invoice: Invoice) -> list[tuple[InvoicePayment, dict]]:
    """Gebuchte Aufteilung jeder Kassenbuch-Zahlung (ohne Gutschriften) in Buchungsreihenfolge. Zahlungen ohne
    gespeicherte Aufteilung (gebucht zwischen 2060 und 2080) werden so nachgerechnet, wie sie damals gebucht wurden:
    kumuliert ab dem bisherigen Zahlungsstand; eine Rückbuchung ist das Spiegelbild der rückgebuchten Zahlung."""
    order, by_income = invoice_vat_service.net_by_income(lines_of(db, invoice.id))
    weights = [by_income[a] for a in order]
    payments = list(db.scalars(
        select(InvoicePayment).where(InvoicePayment.invoice_id == invoice.id, InvoicePayment.source.not_in(REDUCTION_SOURCES))
        .order_by(InvoicePayment.id)
    ))
    by_id: dict[int, dict] = {}
    out: list[tuple[InvoicePayment, dict]] = []
    running = 0
    for payment in payments:
        if payment.booked_split is not None:
            split = split_from_json(payment.booked_split)
        elif payment.reversed_payment_id is not None and payment.reversed_payment_id in by_id:
            split = split_minus(_empty_split(), by_id[payment.reversed_payment_id])
        else:
            parts, tax, rnd = invoice_math.split_settlement(
                int(payment.amount_rappen), weights, int(invoice.vat_rappen or 0),
                int(invoice.payable_rounding_rappen or 0), settled_before_rappen=running,
            )
            split = {"income": dict(zip(order, parts)), "vat_rappen": tax, "rounding_rappen": rnd}
        by_id[payment.id] = split
        out.append((payment, split))
        running += int(payment.amount_rappen)
    return out


def cashbook_booked(db: Session, invoice: Invoice) -> dict:
    total = _empty_split()
    for _payment, split in payment_splits(db, invoice):
        total = split_plus(total, split)
    return total


def _post_split(db: Session, invoice: Invoice, *, account_id: int, split: dict, when: date, label: str) -> list[int]:
    """Bucht eine Aufteilung als Kassenbuch-Buchungen auf das Geldkonto ``account_id``: je Ertragskonto (mit Termin/
    Projekt der Rechnung), Steuer- und Rundungskonto (ohne Termin/Projekt). Nullbeträge entfallen."""
    from app.models.entities import FinanceTransaction

    tx_ids: list[int] = []

    def post(category_id: int, rappen: int, description: str, with_cost_center: bool) -> None:
        tx = FinanceTransaction(
            account_id=account_id, book_id=invoice.book_id, amount=_rappen_to_decimal(rappen),
            description=description, transaction_date=when, category_id=category_id,
            event_id=invoice.event_id if with_cost_center else None,
            project_id=invoice.project_id if with_cost_center else None,
        )
        db.add(tx)
        db.flush()
        tx_ids.append(tx.id)

    for category_id, rappen in split["income"].items():
        if rappen:
            post(category_id, rappen, f"{label} Rechnung {invoice.number}", True)
    if split["vat_rappen"]:
        post(_vat_account(db, invoice).id, split["vat_rappen"], f"MWST Rechnung {invoice.number}", False)
    if split["rounding_rappen"]:
        # Rundungsdifferenz des Zahlbetrags anteilig auf «Rundungsdifferenzen», ohne Termin/Projekt
        post(_rounding_account(db, invoice).id, split["rounding_rappen"], f"Rundung Rechnung {invoice.number}", False)
    return tx_ids


def reverse_payment(
    db: Session, payment: InvoicePayment, invoice: Invoice, *, reverse_on: date, actor_user_id: int,
    reversal_tx_ids: list[int], note: str, mirror_tx_ids: list[int] | None = None,
) -> InvoicePayment:
    """Gegen-Zahlung (negativ) zu einer Zahlung; die Rechnung wird wieder offen. Die Buchungen der Zahlung storniert
    der Aufrufer spiegelbildlich (``reversal_tx_ids``). Im Kassenbuch (fortlaufende Aufteilung, 1.19 MW3) bucht hocX
    zusätzlich die **Neuaufteilung** (Summe 0) zwischen Ertrags-, Steuer- und Rundungskonto, so dass danach gebucht =
    Sollwert des verbleibenden Zahlungsbetrags gilt - auch wenn nicht die letzte Zahlung rückgängig gemacht wird.

    ``mirror_tx_ids``: ALLE Gegenbuchungen der Buchungen dieser Zahlung (Sperrgrund, ``booking_ids`` der Rückbuchung). Im
    doppischen Buch bucht hocX danach den Ausgleich auf den Soll-Stand: war die Zahlung eine Kassenbuch-Zahlung (vor der
    Umstellung), ist das die Wiedereröffnung «Debitoren an Ertrag» (``invoice_ledger``), sonst nichts."""
    invoice = lock_row(db, invoice)
    _guard_double_era(db, invoice)
    if invoice.status == "written_off":
        # Ausbuchung (1.19 M7) zuerst stornieren - sonst stünde nach dem Rückgängig ein Betrag offen, der schon als Verlust gilt
        raise InvoiceError("Die Rechnung ist als Verlust ausgebucht; zuerst die Ausbuchung stornieren.", code="written_off")
    book = _book(db, invoice.tenant_id, invoice.book_id)
    if book.method == "double":
        _ensure_opened(db, invoice, actor_user_id)
    reversal = InvoicePayment(
        tenant_id=payment.tenant_id, invoice_id=payment.invoice_id, amount_rappen=-int(payment.amount_rappen),
        paid_on=reverse_on, source=payment.source, auto=False, reversed_payment_id=payment.id, note=note,
        created_by=actor_user_id or None,
        # Mahngebühren (1.19 M2): Gebührenanteil spiegelbildlich - die Gebühr ist danach wieder offen
        fee_rappen=-int(payment.fee_rappen or 0),
    )
    correction_ids: list[int] = []
    if book.method == "cashbook" and invoice.payable_rounding_rappen is not None and payment.source not in REDUCTION_SOURCES:
        splits = dict((p.id, split) for p, split in payment_splits(db, invoice))
        original = splits.get(payment.id)
        if original is not None:
            booked = _empty_split()
            for split in splits.values():
                booked = split_plus(booked, split)
            remaining = _settled_rappen(db, invoice.id, credits=False) - int(payment.amount_rappen)
            correction = split_minus(cashbook_target(db, invoice, remaining), split_minus(booked, original))
            tx_ids = list(reversal_tx_ids)
            if not split_is_zero(correction):
                from app.models.entities import FinanceTransaction

                first = db.get(FinanceTransaction, payment.finance_transaction_id) if payment.finance_transaction_id else None
                money_account = first.account_id if first is not None else None
                if money_account is None:
                    raise InvoiceError("Geldkonto der Zahlung nicht gefunden.", code="finance_account_not_found")
                correction_ids = _post_split(db, invoice, account_id=money_account, split=correction, when=reverse_on,
                                             label="Neuaufteilung")
                tx_ids += correction_ids
            reversal.booked_split = split_to_json(split_plus(split_minus(_empty_split(), original), correction))
            # Buchungsliste nur, wenn auch die Zahlung ihre Buchungen kennt (ab 2080); bei Altzahlungen (2060-2080) sind die
            # Spiegelbuchungen nicht eindeutig zuzuordnen - dann prüft der Prüflauf nur den Sollwert, nicht die Liste.
            reversal.transaction_ids = tx_ids if payment.transaction_ids else None
    booking = list(dict.fromkeys([*(mirror_tx_ids if mirror_tx_ids is not None else reversal_tx_ids), *correction_ids]))
    reversal.booking_ids = booking or None
    db.add(reversal)
    db.flush()
    _recompute_status(db, invoice)
    invoice.updated_by = actor_user_id
    db.flush()
    if book.method == "double":
        reversal.ledger_entry_id = _sync(
            db, invoice, when=reverse_on, description=invoice_ledger.REOPEN_TEXT.format(number=invoice.number),
            actor_user_id=actor_user_id, as_opening=True,
        )
        db.flush()
    return reversal


def _ensure_opened(db: Session, invoice: Invoice, actor_user_id: int | None, on: date | None = None) -> None:
    """Doppisches Buch: eine noch nicht eröffnete Rechnung (Kassenbuch-Zeit) zuerst eröffnen (``invoice_ledger``). Bei
    «Rückgängig» sind die Gegenbuchungen schon geschrieben, gehören aber noch keiner Zeile: eröffnet wird der Stand davor.
    ``on``: Datum der auslösenden Zahlung/Gutschrift. Muss die Eröffnung auf den Umstelltag ausweichen (Rechnungsdatum
    gesperrt), dann nie später als diese Buchung (``min(on, heute)``, gesperrte Tage hebt ``opening_date`` an) - sonst
    stünden Debitoren dazwischen negativ und eine rückdatierte Gutschrift minderte die MWST vor ihrer Buchung."""
    if invoice_ledger.has_booking(invoice) or invoice.status in ("draft", "cancelled"):
        return
    switch = None if on is None else min(on, swiss_today())
    try:
        invoice_ledger.open_invoice(db, invoice, actor_user_id=actor_user_id, switch_date=switch)
    except invoice_ledger.LedgerSyncError as exc:
        raise InvoiceError("Die Buchungen dieser Rechnung sind widersprüchlich.", code=exc.code) from exc


def _sync(db: Session, invoice: Invoice, *, when: date, description: str, actor_user_id: int | None,
          as_opening: bool) -> int | None:
    try:
        return invoice_ledger.book_delta(db, invoice, entry_date=when, description=description,
                                         actor_user_id=actor_user_id, as_opening=as_opening)
    except invoice_ledger.LedgerSyncError as exc:
        raise InvoiceError("Die Buchungen dieser Rechnung sind widersprüchlich.", code=exc.code) from exc


# Minderungen (ohne Geldfluss): Gutschrift und - ab 1.19 M7 - Ausbuchung als Verlust. Beide mindern Steuer und Rundung im
# Verhältnis der Rechnung mit derselben kumulierten Formel (gemeinsamer Zähler «bisher gemindert»); die Gutschrift mindert
# den Ertrag, die Ausbuchung bucht den Nettoanteil (und offene Gebühren) als Debitorenverlust.
REDUCTION_SOURCES = ("credit", "write_off")


def _settled_rappen(db: Session, invoice_id: int, *, credits: bool | None = None) -> int:
    """Summe der Zahlungen und Minderungen (Rechnungsanteil); ``credits`` True/False = nur Minderungen (Gutschriften und
    Ausbuchungen) bzw. nur Zahlungen."""
    query = select(func.coalesce(func.sum(InvoicePayment.amount_rappen), 0)).where(InvoicePayment.invoice_id == invoice_id)
    if credits is True:
        query = query.where(InvoicePayment.source.in_(REDUCTION_SOURCES))
    elif credits is False:
        query = query.where(InvoicePayment.source.not_in(REDUCTION_SOURCES))
    return int(db.scalar(query) or 0)


def written_off_rappen(db: Session, invoice_id: int) -> int:
    """Netto ausgebuchter Betrag (Rechnung + Gebühren) nach Ausbuchungen und deren Storno."""
    return int(db.scalar(
        select(func.coalesce(func.sum(InvoicePayment.amount_rappen + InvoicePayment.fee_rappen), 0))
        .where(InvoicePayment.invoice_id == invoice_id, InvoicePayment.source == "write_off")
    ) or 0)


def _has_credit(db: Session, invoice_id: int) -> bool:
    return bool(
        db.scalar(
            select(func.count()).select_from(InvoicePayment).where(
                InvoicePayment.invoice_id == invoice_id, InvoicePayment.source == "credit"
            )
        )
    )


def _recompute_status(db: Session, invoice: Invoice) -> None:
    from app.services.invoice_math import status_for

    settled = _settled_rappen(db, invoice.id)
    invoice.paid_rappen = max(settled, 0)
    invoice.fees_rappen = fees_net_rappen(db, invoice.id)
    invoice.fees_paid_rappen = fees_paid_rappen(db, invoice.id)
    if invoice.status in ("cancelled",):
        return
    status = status_for(invoice.total_rappen, settled, has_credit=_has_credit(db, invoice.id))
    fees_open = int(invoice.fees_rappen) - int(invoice.fees_paid_rappen)
    if written_off_rappen(db, invoice.id) > 0:
        # Als Verlust ausgebucht (1.19 M7): Endzustand bis zum Storno der Ausbuchung
        invoice.status = "written_off"
        return
    # Mahngebühren (1.19 M2): beglichen erst, wenn auch keine Gebühr mehr offen ist; eine nur an Gebühren gegangene Zahlung
    # macht die Rechnung teilbezahlt.
    if status in ("paid", "credited") and fees_open > 0:
        status = "partially_paid"
    elif status == "issued" and int(invoice.fees_paid_rappen) > 0:
        status = "partially_paid"
    invoice.status = status


# --- Mahngebühren (1.19 M2) ----------------------------------------------------------------------------------------
#
# Entscheid Nutzer 26.12.2026 (M2 B): optionale feste Gebühr je Mahnstufe (finance_book.reminder_fees_rappen, Standard
# leer = keine), keine MWST, kein Verzugszins. Die Gebühr ist ein Nachtrag auf die Rechnung (``invoice_fee``): der offene
# Betrag steigt, das Mahnschreiben trägt den neuen Betrag im QR-Teil. Doppelt: «Debitoren an Mahngebühren» beim Versand;
# Kassenbuch: Einnahme erst bei Zahlung. Zahlungen tilgen zuerst Gebühren (OR 85, ``add_payment``). Erlass mit Grund
# (``waive_fees``) bucht spiegelbildlich; ein Storno erlässt offene Gebühren mit.

FEE_ACCOUNT_TEMPLATE_KEY = "dunning_fees"
_FEE_ACCOUNT_NUMBERS = ("485", "486", "487", "488", "489", "4850", "4851", "4852")


def fees_of(db: Session, invoice_id: int) -> list[InvoiceFee]:
    return list(db.scalars(select(InvoiceFee).where(InvoiceFee.invoice_id == invoice_id).order_by(InvoiceFee.id)))


def fees_net_rappen(db: Session, invoice_id: int) -> int:
    """Belastete minus erlassene Gebühren der Rechnung (Summe ``invoice_fee.amount_rappen``)."""
    return int(db.scalar(select(func.coalesce(func.sum(InvoiceFee.amount_rappen), 0)).where(InvoiceFee.invoice_id == invoice_id)) or 0)


def fees_paid_rappen(db: Session, invoice_id: int) -> int:
    """Mit Zahlungen getilgte Gebühren (Summe ``invoice_payment.fee_rappen``, Rückbuchungen negativ)."""
    return int(db.scalar(
        select(func.coalesce(func.sum(InvoicePayment.fee_rappen), 0)).where(InvoicePayment.invoice_id == invoice_id)
    ) or 0)


def open_total_rappen(db: Session, invoice: Invoice) -> int:
    """Offener Betrag aus den Rohdaten: Rechnung offen (Total − Zahlungen − Gutschriften) + Gebühren offen. Einzige Regel
    für Bankabgleich, Mahnschreiben und Auswahl-Listen (nie ein gespeichertes Feld)."""
    return (int(invoice.total_rappen) - _settled_rappen(db, invoice.id)
            + fees_net_rappen(db, invoice.id) - fees_paid_rappen(db, invoice.id))


def principal_open_rappen(db: Session, invoice: Invoice) -> int:
    """Offener Rechnungsanteil ohne Gebühren (Total − Zahlungen − Minderungen). ≤ 0: nur noch Gebühren offen - dann
    belastet eine Mahnung keine weitere Gebühr (``charge_reminder_fee``, Vorschau ``reminder_pdf.prospective_fee``)."""
    return int(invoice.total_rappen) - _settled_rappen(db, invoice.id)


def open_from_columns(invoice: Invoice) -> int:
    """Offener Betrag aus den gepflegten Spalten (Listen; der Prüflauf rechnet die Spalten aus den Rohdaten nach)."""
    return (int(invoice.total_rappen) - int(invoice.paid_rappen)
            + int(invoice.fees_rappen or 0) - int(invoice.fees_paid_rappen or 0))


def ensure_fee_account(db: Session, book: FinanceBook) -> LedgerAccount:
    """Ertragskonto «Mahngebühren» des Buchs (Vorlagen-Schlüssel ``dunning_fees``): beim ersten Belasten angelegt (Nummer
    485 bzw. die nächste freie, unter «Ertrag», falls das Buch einen Kontenrahmen hat), danach wiederverwendet.
    Systemkonto (nicht lösch-/archivierbar). Im Kassenbuch ist es die Kategorie der Gebühren-Einnahme."""
    from app.services import ledger_service

    existing = db.scalar(
        select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == FEE_ACCOUNT_TEMPLATE_KEY)
    )
    if existing is not None:
        if existing.is_archived:
            existing.is_archived = False
        return existing
    used = set(db.scalars(
        select(LedgerAccount.number).where(
            LedgerAccount.book_id == book.id, LedgerAccount.number.is_not(None), LedgerAccount.is_archived.is_(False)
        )
    ))
    number = next((n for n in _FEE_ACCOUNT_NUMBERS if n not in used), None)
    max_sort = db.scalar(
        select(func.max(LedgerAccount.sort_index)).where(LedgerAccount.book_id == book.id, LedgerAccount.kind == "income")
    ) or 0
    account = LedgerAccount(
        tenant_id=book.tenant_id, book_id=book.id, kind="income", name=None, number=number,
        template_key=FEE_ACCOUNT_TEMPLATE_KEY, sort_index=int(max_sort) + 1, is_system=True,
        parent_id=ledger_service.template_group_id(db, book.id, "income"),
    )
    db.add(account)
    db.flush()
    return account


def _fee_account_of(db: Session, invoice: Invoice) -> LedgerAccount:
    """Konto der Gebühren dieser Rechnung (das der ersten Belastung; alle Belastungen nutzen dasselbe Buchkonto)."""
    account_id = db.scalar(select(InvoiceFee.ledger_account_id).where(InvoiceFee.invoice_id == invoice.id).order_by(InvoiceFee.id).limit(1))
    account = db.get(LedgerAccount, account_id) if account_id else None
    if account is None or account.book_id != invoice.book_id or account.tenant_id != invoice.tenant_id:
        raise InvoiceError("Gebührenkonto der Rechnung fehlt.", code="fee_account_missing")
    return account


def _post_fee(db: Session, invoice: Invoice, *, account_id: int, rappen: int, when: date) -> list[int]:
    """Kassenbuch: Gebührenanteil einer Zahlung als Einnahme auf «Mahngebühren» (ohne Termin/Projekt, keine MWST)."""
    from app.models.entities import FinanceTransaction

    tx = FinanceTransaction(
        account_id=account_id, book_id=invoice.book_id, amount=_rappen_to_decimal(rappen),
        description=f"Mahngebühr Rechnung {invoice.number}", transaction_date=when,
        category_id=_fee_account_of(db, invoice).id, event_id=None, project_id=None,
    )
    db.add(tx)
    db.flush()
    return [tx.id]


def _fee_entry(db: Session, invoice: Invoice, account: LedgerAccount, *, rappen: int, when: date, description: str,
               actor_user_id: int | None) -> int:
    """Doppelt: «Debitoren an Mahngebühren» (``rappen`` > 0, Belastung) bzw. Gegenbuchung (< 0, Erlass)."""
    receivables = _receivables_account(db, invoice.book_id)
    amount = abs(rappen)
    debit_recv = rappen > 0
    resolved = [
        _ResolvedLine(account=receivables, debit_rappen=amount if debit_recv else 0, credit_rappen=0 if debit_recv else amount,
                      currency=invoice.currency, text=None, event_internal_id=None),
        _ResolvedLine(account=account, debit_rappen=0 if debit_recv else amount, credit_rappen=amount if debit_recv else 0,
                      currency=invoice.currency, text=None, event_internal_id=None),
    ]
    entry = journal_service._write_entry(
        db, invoice.tenant_id, invoice.book_id, actor_user_id=actor_user_id or None, entry_date=when,
        description=description, source="invoice", resolved=resolved,
    )
    return entry.id


def _fee_date(db: Session, invoice: Invoice, on: date | None) -> date:
    from app.services import fiscal_year_service

    return fiscal_year_service.booking_date_after_lock(db, invoice.tenant_id, invoice.book_id, on or swiss_today())


def charge_reminder_fee(db: Session, invoice: Invoice, reminder, *, actor_user_id: int | None, on: date | None = None) -> InvoiceFee | None:
    """Gebühr der Mahnstufe belasten, sobald die Mahnung versendet ist (E-Mail, automatisch oder «per Post»). Höchstens
    einmal je Mahnung (``uq_invoice_fee_reminder``); ohne Gebühr der Stufe nichts. Rückgabe: die Belastung oder None."""
    invoice = lock_row(db, invoice)
    _guard_double_era(db, invoice)
    if invoice.status not in ("issued", "partially_paid"):
        return None
    book = _book(db, invoice.tenant_id, invoice.book_id)
    try:
        fee = invoice_math.stage_fee_rappen(list(book.reminder_fees_rappen or []), int(reminder.level))
    except ValueError as exc:
        raise InvoiceError("Gebühr der Mahnstufe ungültig.", code="fee_invalid") from exc
    if fee <= 0:
        return None
    if principal_open_rappen(db, invoice) <= 0:
        return None  # nur noch Gebühren offen: keine Gebühr auf die Gebühr (Prüf-Agent m1)
    if db.scalar(select(InvoiceFee.id).where(InvoiceFee.reminder_id == reminder.id, InvoiceFee.kind == "charge")) is not None:
        return None
    when = _fee_date(db, invoice, on)
    if book.method == "double":
        _ensure_opened(db, invoice, actor_user_id, when)
    account = _fee_account_of(db, invoice) if fees_of(db, invoice.id) else ensure_fee_account(db, book)
    entry_id = None
    if book.method == "double":
        entry_id = _fee_entry(db, invoice, account, rappen=fee, when=when, description=f"Mahngebühr Rechnung {invoice.number}",
                              actor_user_id=actor_user_id)
    row = InvoiceFee(
        tenant_id=invoice.tenant_id, invoice_id=invoice.id, reminder_id=reminder.id, kind="charge", amount_rappen=fee,
        fee_on=when, ledger_account_id=account.id, ledger_entry_id=entry_id, created_by=actor_user_id or None,
    )
    db.add(row)
    db.flush()
    from app.services.audit_service import AuditService

    AuditService().log(db, action="finance_invoice.fee_charged", actor_user_id=actor_user_id or None, tenant_id=invoice.tenant_id,
                       entity_type="invoice", entity_id=invoice.id, details={"level": int(reminder.level), "amount_rappen": fee},
                       commit=False)
    _recompute_status(db, invoice)
    db.flush()
    return row


def waive_fees(db: Session, invoice: Invoice, *, actor_user_id: int, reason: str, on: date | None = None,
               book_entry: bool = True) -> InvoiceFee:
    """Offene Gebühren erlassen (Grund Pflicht). Doppelt: «Mahngebühren an Debitoren» über den offenen Gebührenbetrag;
    Kassenbuch: keine Buchung (die Gebühr war nie Einnahme). Bezahlte Gebühren bleiben bezahlt. ``book_entry=False`` nur
    für das Storno, das den ganzen Stand selbst ausgleicht."""
    invoice = lock_row(db, invoice)
    _guard_double_era(db, invoice)
    if invoice.status not in ("issued", "partially_paid"):
        raise InvoiceError("Gebühren nur bei offenen Rechnungen erlassen.", code="not_waivable")
    reason = (reason or "").strip()
    if not reason:
        raise InvoiceError("Für den Erlass ist ein Grund nötig.", code="reason_required")
    if len(reason) > 1000:
        raise InvoiceError("Grund zu lang.", code="reason_too_long")
    open_fees = fees_net_rappen(db, invoice.id) - fees_paid_rappen(db, invoice.id)
    if open_fees <= 0:
        raise InvoiceError("Es sind keine Gebühren offen.", code="no_open_fees")
    book = _book(db, invoice.tenant_id, invoice.book_id)
    when = _fee_date(db, invoice, on)
    account = _fee_account_of(db, invoice)
    entry_id = None
    if book.method == "double" and book_entry:
        _ensure_opened(db, invoice, actor_user_id, when)
        entry_id = _fee_entry(db, invoice, account, rappen=-open_fees, when=when,
                              description=f"Erlass Mahngebühr Rechnung {invoice.number}", actor_user_id=actor_user_id)
    row = InvoiceFee(
        tenant_id=invoice.tenant_id, invoice_id=invoice.id, kind="waiver", amount_rappen=-open_fees, fee_on=when,
        ledger_account_id=account.id, ledger_entry_id=entry_id, reason=reason, created_by=actor_user_id or None,
    )
    db.add(row)
    db.flush()
    _recompute_status(db, invoice)
    invoice.updated_by = actor_user_id
    db.flush()
    return row


# --- Gutschrift / Storno -----------------------------------------------------------------------

def credit_invoice(
    db: Session, invoice: Invoice, *, actor_user_id: int, amount_rappen: int, reason: str, credit_date: date | None = None
) -> InvoicePayment:
    """Gutschrift (ganz oder teilweise). Bucht spiegelbildlich «Ertrag an Debitoren» (double).
    Zählt wie eine Zahlung zum beglichenen Betrag; voll beglichen + Gutschrift => Status 'credited'."""
    invoice = lock_row(db, invoice)
    _guard_double_era(db, invoice)
    if invoice.status not in ("issued", "partially_paid"):
        raise InvoiceError("Gutschrift nur für ausgestellte, offene Rechnungen.", code="not_creditable")
    if amount_rappen <= 0:
        raise InvoiceError("Der Gutschriftbetrag muss positiv sein.", code="amount_not_positive")
    outstanding = invoice.total_rappen - _settled_rappen(db, invoice.id)
    if amount_rappen > outstanding:
        raise InvoiceError("Die Gutschrift ist grösser als der offene Betrag.", code="credit_too_large")
    if not (reason or "").strip():
        raise InvoiceError("Für eine Gutschrift ist ein Grund nötig.", code="reason_required")
    when = credit_date or swiss_today()
    _require_vat_open(db, invoice, when)  # abgerechnete MWST-Periode zuerst (klarste Meldung)
    # Wie die Ausbuchung (M7): die Gutschrift mindert Ertrag und MWST an ihrem Datum - nie vor der Rechnung, nie in der
    # Zukunft und nie in einem abgeschlossenen Jahr (auch im Kassenbuch, dort greift kein Hauptbuch-Trigger)
    if when > swiss_today():
        raise InvoiceError("Das Datum liegt in der Zukunft.", code="date_in_future")
    if invoice.issue_date is not None and when < invoice.issue_date:
        raise InvoiceError("Das Datum liegt vor dem Rechnungsdatum.", code="date_before_issue")
    from app.services import fiscal_year_service

    if fiscal_year_service.closed_year_for(db, invoice.book_id, when) is not None:
        raise InvoiceError("Das Geschäftsjahr dieses Datums ist abgeschlossen.", code="fiscal_year_closed")
    book = _book(db, invoice.tenant_id, invoice.book_id)
    if book.method == "double":
        _ensure_opened(db, invoice, actor_user_id, when)
    vat_split, rounding_split = _credit_vat_split(db, invoice, amount_rappen)
    entry_id: int | None = None
    if book.method == "double":
        entry_id = _book_credit(db, invoice, amount_rappen=amount_rappen, when=when, actor_user_id=actor_user_id)
    payment = InvoicePayment(
        tenant_id=invoice.tenant_id, invoice_id=invoice.id, amount_rappen=amount_rappen, paid_on=when,
        source="credit", ledger_entry_id=entry_id, note=reason.strip(), created_by=actor_user_id,
        vat_breakdown=vat_split, payable_rounding_rappen=rounding_split,
    )
    db.add(payment)
    db.flush()
    _recompute_status(db, invoice)
    invoice.updated_by = actor_user_id
    db.flush()
    return payment


def _credit_vat_split(db: Session, invoice: Invoice, amount_rappen: int) -> tuple[list[dict] | None, int | None]:
    """Aufteilung einer Gutschrift auf die Sätze (MWST-Auswertung, 1.19 MW2), kumuliert über die bisherigen
    Gutschriften - dieselbe Formel wie die Buchung (Steuer gesamt = Steueranteil der Buchung). Ohne MWST: (None, None)."""
    if invoice.vat_number is None:
        return None, None
    before = _settled_rappen(db, invoice.id, credits=True)
    groups, rounding = invoice_math.split_credit_by_rate(
        amount_rappen, list(invoice.vat_breakdown or []), int(invoice.payable_rounding_rappen or 0),
        credited_before_rappen=before,
    )
    return groups, rounding


def _book_credit(db: Session, invoice: Invoice, *, amount_rappen: int, when: date, actor_user_id: int | None) -> int:
    """«Ertrag an Debitoren» für den Gutschriftbetrag, über die Ertragskonten der Positionen verteilt."""
    from app.services.invoice_math import allocate_rappen

    receivables = _receivables_account(db, invoice.book_id)
    lines = lines_of(db, invoice.id)
    order, by_income = invoice_vat_service.net_by_income(lines)
    weights = [by_income[a] for a in order]
    # MWST (1.19 MW): Gutschrift/Storno mindern Ertrag und Steuer im Verhältnis der Rechnung (voller Betrag =
    # exakt die Ausstellungs-Beträge, grösster Rest); Steuer-Zeile ohne Termin/Projekt.
    if invoice.vat_number is not None or invoice.payable_rounding_rappen is not None:
        # kumuliert über die bisherigen Gutschriften (Rundungsreste gleichen sich aus; voll = exakt die Ausstellung);
        # ab 1.19 MW3 auch ohne MWST, damit die Rundung des Zahlbetrags anteilig zurückgeht
        before = _settled_rappen(db, invoice.id, credits=True)
        parts, vat_part, rounding_part = invoice_math.split_settlement(
            amount_rappen, weights, int(invoice.vat_rappen or 0), int(invoice.payable_rounding_rappen or 0),
            settled_before_rappen=before,
        )
    else:
        parts, vat_part, rounding_part = allocate_rappen(amount_rappen, weights), 0, 0
    resolved: list[_ResolvedLine] = []
    for account_id, part in zip(order, parts):
        if part == 0:
            continue
        resolved.append(
            _ResolvedLine(
                # kumulierte Aufteilung: ein Anteil kann (selten, ab drei Ertragskonten) −1 Rp sein -> Gegenseite
                account=db.get(LedgerAccount, account_id), debit_rappen=max(part, 0), credit_rappen=max(-part, 0),
                currency=invoice.currency, text=None, event_internal_id=invoice.event_id,
                project_internal_id=invoice.project_id,
            )
        )
    if vat_part:
        resolved.append(_vat_line(db, invoice, debit_rappen=max(vat_part, 0), credit_rappen=max(-vat_part, 0)))
    if rounding_part:
        # Gutschrift: Rundungsanteil spiegelbildlich (Aufrundung zurück = Soll, Abrundung zurück = Haben)
        resolved.append(_rounding_line(db, invoice, debit_rappen=max(rounding_part, 0), credit_rappen=max(-rounding_part, 0)))
    resolved.append(
        _ResolvedLine(
            account=receivables, debit_rappen=0, credit_rappen=amount_rappen,
            currency=invoice.currency, text=None, event_internal_id=None,
        )
    )
    entry = journal_service._write_entry(
        db, invoice.tenant_id, invoice.book_id, actor_user_id=actor_user_id or None, entry_date=when,
        description=f"Gutschrift Rechnung {invoice.number}", source="reversal", resolved=resolved,
    )
    return entry.id


def cancel_invoice(db: Session, invoice: Invoice, *, actor_user_id: int, reason: str, cancel_date: date | None = None) -> Invoice:
    """Storno einer ausgestellten Rechnung ohne Zahlung. Bucht die Ausstellung spiegelbildlich zurück."""
    invoice = lock_row(db, invoice)
    _guard_double_era(db, invoice)
    if invoice.status not in ("issued",):
        raise InvoiceError("Storno nur für ausgestellte Rechnungen ohne Zahlung.", code="not_cancellable")
    if _settled_rappen(db, invoice.id) != 0 or fees_paid_rappen(db, invoice.id) != 0:
        raise InvoiceError("Mit Zahlung ist nur eine Gutschrift möglich, kein Storno.", code="has_payment")
    if not (reason or "").strip():
        raise InvoiceError("Für ein Storno ist ein Grund nötig.", code="reason_required")
    has_fees = bool(fees_of(db, invoice.id))
    # Stornodatum in einer abgeschlossenen bzw. MWST-abgerechneten Periode: Gegenbuchung am ersten offenen Tag danach
    # (wie beim Jahresabschluss); die MWST-Auswertung zählt das Storno dann in der offenen Periode.
    from app.services import fiscal_year_service

    when = fiscal_year_service.booking_date_after_lock(db, invoice.tenant_id, invoice.book_id, cancel_date or swiss_today())
    if invoice.issue_date is not None and when < invoice.issue_date:
        when = invoice.issue_date  # vorausdatierte Rechnung: Storno nie vor der Ausstellung (MWST-Periode, Geschäftsjahr)
    book = _book(db, invoice.tenant_id, invoice.book_id)
    plain_issue = (invoice.ledger_entry_id is not None and invoice.opening_entry_id is None and not has_fees
                   and not any(row.ledger_entry_id for row in payments_of(db, invoice.id)))
    if has_fees and fees_net_rappen(db, invoice.id) > 0:
        # Mahngebühren (1.19 M2) fallen mit dem Storno weg: Erlass ohne eigene Buchung, der Ausgleich unten gleicht im
        # doppischen Buch den ganzen Stand (Rechnung und Gebühren) auf 0 aus
        waive_fees(db, invoice, actor_user_id=actor_user_id, reason=reason.strip(), on=when, book_entry=False)
    if book.method == "double" and plain_issue:
        invoice.cancel_entry_id = _book_credit(db, invoice, amount_rappen=invoice.total_rappen, when=when, actor_user_id=actor_user_id)
    invoice.status = "cancelled"
    invoice.cancelled_on = when  # Stornodatum (MWST-Auswertung im Zeitraum, 1.19 MW2)
    # Storno gibt verrechnete Leistungen wieder frei (1.19 P8); eine Gutschrift nicht
    from app.services import project_billing_service

    project_billing_service.release_for_cancel(db, invoice)
    invoice.cancel_reason = reason.strip()
    invoice.updated_by = actor_user_id
    db.flush()
    if book.method == "double" and not plain_issue:
        # eröffnete/wiedereröffnete Rechnung (bzw. nie gebuchte): Ausgleich auf den Soll-Stand «storniert» = alles 0
        invoice.cancel_entry_id = _sync(db, invoice, when=when, description=invoice_ledger.CANCEL_TEXT.format(number=invoice.number),
                                        actor_user_id=actor_user_id, as_opening=False)
        db.flush()
    return invoice


# --- Als Verlust ausbuchen (1.19 M7) ------------------------------------------------------------------------------
#
# Entscheid Nutzer 26.12.2026 (M7 B): nach der letzten Mahnstufe «Als Verlust ausbuchen» mit Pflichtgrund, Storno möglich.
# Ausgebucht wird der ganze offene Betrag (Rechnung + Gebühren) als Zeile ``invoice_payment`` mit ``source='write_off'``
# (``amount_rappen`` = Rechnungsanteil, ``fee_rappen`` = Gebühren). MWST: die Ausbuchung ist eine Entgeltsminderung (Art. 41
# MWSTG) - Steuer und Rundung gehen wie bei einer Gutschrift anteilig zurück (gleiche kumulierte Formel, Aufteilung je Satz
# in ``vat_breakdown`` für die MWST-Auswertung im Ausbuchungsdatum; gesperrt in der abgerechneten MWST-Periode). Doppelt:
# «Debitorenverlust (Netto + Gebühren), Steuer, Rundung an Debitoren»; Kassenbuch: nur Status (nie Einnahme gewesen).
# Storno = Spiegelbild, die Rechnung ist wieder offen.

BAD_DEBT_TEMPLATE_KEY = "bad_debt"
_BAD_DEBT_NUMBERS = ("395", "396", "397", "398", "399", "3950", "3951", "3952")


def ensure_bad_debt_account(db: Session, book: FinanceBook) -> LedgerAccount:
    """Aufwandkonto «Debitorenverluste» (Vorlagen-Schlüssel ``bad_debt``): beim ersten Ausbuchen angelegt (Nummer 395 bzw.
    die nächste freie, unter «Aufwand», falls das Buch einen Kontenrahmen hat), danach wiederverwendet. Systemkonto."""
    from app.services import ledger_service

    existing = db.scalar(
        select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == BAD_DEBT_TEMPLATE_KEY)
    )
    if existing is not None:
        if existing.is_archived:
            existing.is_archived = False
        return existing
    used = set(db.scalars(
        select(LedgerAccount.number).where(
            LedgerAccount.book_id == book.id, LedgerAccount.number.is_not(None), LedgerAccount.is_archived.is_(False)
        )
    ))
    number = next((n for n in _BAD_DEBT_NUMBERS if n not in used), None)
    max_sort = db.scalar(
        select(func.max(LedgerAccount.sort_index)).where(LedgerAccount.book_id == book.id, LedgerAccount.kind == "expense")
    ) or 0
    account = LedgerAccount(
        tenant_id=book.tenant_id, book_id=book.id, kind="expense", name=None, number=number,
        template_key=BAD_DEBT_TEMPLATE_KEY, sort_index=int(max_sort) + 1, is_system=True,
        parent_id=ledger_service.template_group_id(db, book.id, "expense"),
    )
    db.add(account)
    db.flush()
    return account


def last_stage_sent(db: Session, invoice: Invoice) -> bool:
    """Letzte Mahnstufe des Buchs (bzw. eine höhere) ist versendet - Voraussetzung für «Als Verlust ausbuchen»."""
    from app.models.entities import InvoiceReminder
    from app.services import invoice_reminder_service

    book = _book(db, invoice.tenant_id, invoice.book_id)
    last = invoice_reminder_service.stage_count(book)
    return db.scalar(select(InvoiceReminder.id).where(
        InvoiceReminder.invoice_id == invoice.id, InvoiceReminder.tenant_id == invoice.tenant_id,
        InvoiceReminder.status == "sent", InvoiceReminder.level >= last,
    ).limit(1)) is not None


def _require_ledger_clean(db: Session, invoice: Invoice) -> None:
    """Vor einem Ausgleich über ``_sync``: der Ist-Stand muss dem Soll entsprechen, sonst würde die Buchung eine fremde
    Abweichung still mitkorrigieren (Qualitätsregel Finanzen 8: nie still korrigieren)."""
    try:
        diff = invoice_ledger.delta(db, invoice)
    except invoice_ledger.LedgerSyncError as exc:
        raise InvoiceError("Die Buchungen dieser Rechnung sind widersprüchlich.", code=exc.code) from exc
    if diff:
        raise InvoiceError("Die Buchungen dieser Rechnung sind widersprüchlich.", code="ledger_inconsistent")


def write_off_invoice(db: Session, invoice: Invoice, *, actor_user_id: int, reason: str, on: date | None = None) -> InvoicePayment:
    """Offenen Betrag (Rechnung + Gebühren) als Verlust ausbuchen. Nur offene Rechnungen nach der letzten Mahnstufe."""
    invoice = lock_row(db, invoice)
    _guard_double_era(db, invoice)
    if invoice.status not in ("issued", "partially_paid"):
        raise InvoiceError("Nur offene Rechnungen lassen sich ausbuchen.", code="not_writable_off")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise InvoiceError("Für die Ausbuchung ist ein Grund nötig.", code="reason_required")
    if not last_stage_sent(db, invoice):
        raise InvoiceError("Ausbuchen erst nach der letzten Mahnung.", code="last_reminder_missing")
    principal_open = int(invoice.total_rappen) - _settled_rappen(db, invoice.id)
    fees_open = fees_net_rappen(db, invoice.id) - fees_paid_rappen(db, invoice.id)
    if principal_open < 0 or fees_open < 0 or principal_open + fees_open <= 0:
        raise InvoiceError("Es ist nichts offen.", code="nothing_open")
    when = on or swiss_today()
    if when > swiss_today():
        raise InvoiceError("Das Datum liegt in der Zukunft.", code="date_in_future")
    if invoice.issue_date is not None and when < invoice.issue_date:
        raise InvoiceError("Das Datum liegt vor dem Rechnungsdatum.", code="date_before_issue")
    from app.services import fiscal_year_service

    if fiscal_year_service.closed_year_for(db, invoice.book_id, when) is not None:
        # auch im Kassenbuch (dort greift kein Hauptbuch-Trigger): kein Beleg in einem abgeschlossenen Jahr
        raise InvoiceError("Das Geschäftsjahr dieses Datums ist abgeschlossen.", code="fiscal_year_closed")
    # wie die Gutschrift immer (der Sperr-Trigger zählt jede Ausbuchung als MWST-Beleg): klare Meldung statt DB-Fehler
    _require_vat_open(db, invoice, when)
    book = _book(db, invoice.tenant_id, invoice.book_id)
    # Konto auch im Kassenbuch (Kategorie ohne Buchung): nach einer Umstellung auf doppelt braucht der Soll-Stand es
    ensure_bad_debt_account(db, book)
    if book.method == "double":
        _ensure_opened(db, invoice, actor_user_id, when)
        _require_ledger_clean(db, invoice)
    vat_split, rounding_split = _credit_vat_split(db, invoice, principal_open) if principal_open > 0 else (None, None)
    row = InvoicePayment(
        tenant_id=invoice.tenant_id, invoice_id=invoice.id, amount_rappen=principal_open, fee_rappen=fees_open, paid_on=when,
        source="write_off", note=reason, created_by=actor_user_id, vat_breakdown=vat_split, payable_rounding_rappen=rounding_split,
    )
    db.add(row)
    db.flush()
    _recompute_status(db, invoice)
    invoice.updated_by = actor_user_id
    db.flush()
    if book.method == "double":
        row.ledger_entry_id = _sync(db, invoice, when=when, description=f"Debitorenverlust Rechnung {invoice.number}",
                                    actor_user_id=actor_user_id, as_opening=False)
        db.flush()
    return row


def reverse_write_off(db: Session, invoice: Invoice, *, actor_user_id: int, reason: str, on: date | None = None) -> InvoicePayment:
    """Storno einer Ausbuchung: Spiegelbild (Rechnungs- und Gebührenanteil, MWST-Aufteilung), die Rechnung ist wieder offen.
    Datum: ``on`` bzw. heute, in einem abgeschlossenen Jahr oder einer abgerechneten MWST-Periode der erste offene Tag danach."""
    from app.services import fiscal_year_service

    invoice = lock_row(db, invoice)
    _guard_double_era(db, invoice)
    if invoice.status != "written_off":
        raise InvoiceError("Die Rechnung ist nicht ausgebucht.", code="not_written_off")
    reason = (reason or "").strip()
    if len(reason) < 3:
        raise InvoiceError("Für das Storno ist ein Grund nötig.", code="reason_required")
    rows = payments_of(db, invoice.id)
    reversed_ids = {r.reversed_payment_id for r in rows if r.reversed_payment_id is not None}
    original = next((r for r in sorted(rows, key=lambda r: r.id, reverse=True)
                     if r.source == "write_off" and r.reversed_payment_id is None and r.id not in reversed_ids), None)
    if original is None:
        raise InvoiceError("Keine Ausbuchung gefunden.", code="not_written_off")
    requested = on or swiss_today()
    if requested > swiss_today():
        raise InvoiceError("Das Datum liegt in der Zukunft.", code="date_in_future")
    if requested < original.paid_on:
        raise InvoiceError("Das Storno liegt vor der Ausbuchung.", code="date_before_write_off")
    when = fiscal_year_service.booking_date_after_lock(db, invoice.tenant_id, invoice.book_id, requested)
    book = _book(db, invoice.tenant_id, invoice.book_id)
    # Im Kassenbuch ausgebucht und danach auf doppelt umgestellt: die Rechnung hat noch keine Debitoren-Buchung (beim
    # Umstellen nicht eröffnet, weil nichts offen war) - der Ausgleich unten wird dann ihre Eröffnung.
    opening = book.method == "double" and not invoice_ledger.has_booking(invoice)
    if book.method == "double" and not opening:
        _require_ledger_clean(db, invoice)
    vat_split, rounding_split = (None, None)
    if original.vat_breakdown is not None:
        # Spiegelbild der Ausbuchung (sie war die letzte Minderung: danach ist die Rechnung geschlossen)
        vat_split = [{"rate_bp": g["rate_bp"], "net_rappen": -int(g["net_rappen"]), "vat_rappen": -int(g["vat_rappen"])}
                     for g in original.vat_breakdown]
        rounding_split = -int(original.payable_rounding_rappen or 0) if original.payable_rounding_rappen is not None else None
    reversal = InvoicePayment(
        tenant_id=invoice.tenant_id, invoice_id=invoice.id, amount_rappen=-int(original.amount_rappen),
        fee_rappen=-int(original.fee_rappen or 0), paid_on=when, source="write_off", reversed_payment_id=original.id,
        note=reason, created_by=actor_user_id, vat_breakdown=vat_split, payable_rounding_rappen=rounding_split,
    )
    db.add(reversal)
    db.flush()
    _recompute_status(db, invoice)
    invoice.updated_by = actor_user_id
    db.flush()
    if book.method == "double":
        description = (invoice_ledger.OPENING_TEXT.format(number=invoice.number) if opening
                       else f"Storno Debitorenverlust Rechnung {invoice.number}")
        reversal.ledger_entry_id = _sync(db, invoice, when=when, description=description,
                                         actor_user_id=actor_user_id, as_opening=opening)
        db.flush()
    return reversal


# --- Eröffnen offener Rechnungen beim Einschalten der Buchhaltung -----------------------------

def backfill_open_receivables(
    db: Session, *, tenant_id: int, book_id: int, actor_user_id: int | None, failed: list[str] | None = None,
) -> tuple[int, int]:
    """Eröffnet alle noch nicht gebuchten Rechnungen eines doppischen Buchs (``invoice_ledger.open_invoice``, idempotent).
    Rückgabe (Anzahl eröffnet, gebuchter Debitoren-Ausgleich in Rappen). Rechnungen mit widersprüchlichen Rohdaten werden
    übersprungen und in ``failed`` (Nummern) gemeldet."""
    invoices = list(
        db.scalars(
            select(Invoice).where(
                Invoice.tenant_id == tenant_id, Invoice.book_id == book_id,
                Invoice.status.in_(("issued", "partially_paid", "paid", "credited")),
                Invoice.ledger_entry_id.is_(None), Invoice.opening_entry_id.is_(None),
            ).order_by(Invoice.id)
        )
    )
    count = amount = 0
    rid = invoice_ledger.receivables_id(db, book_id)
    for invoice in invoices:
        invoice = lock_row(db, invoice)
        try:
            before = invoice_ledger.receivable(invoice_ledger.current_state(db, invoice), rid)
            opened = invoice_ledger.open_invoice(db, invoice, actor_user_id=actor_user_id)
        except invoice_ledger.LedgerSyncError:
            # Prüf-Agent M2: eine nicht zuordenbare Altzahlung (Buchung gelöscht) darf nicht das ganze Buch sperren.
            # Vor jeder Buchung erkannt (nichts geschrieben); die Rechnung meldet der Prüflauf, eine spätere Aktion lehnt ab.
            if failed is not None:
                failed.append(invoice.number or str(invoice.id))
            continue
        if opened is not None:
            count += 1
            amount += invoice_ledger.receivable(invoice_ledger.current_state(db, invoice), rid) - before
    if count:
        db.flush()
    return count, amount
