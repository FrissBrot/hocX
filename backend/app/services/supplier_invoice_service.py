"""Lieferantenrechnungen (Kreditoren, 1.19 GP6), buch-fähig.

Ablauf: **Entwurf** (frei änderbar, Beleg und Vorschlag aus der Texterkennung) → **Erfassen** (Nummer ``LR{Jahr}-{n}``,
Zahlungsangaben und Adresse des Lieferanten als Schnappschuss, danach unveränderlich, HX006) → **offen** →
teilbezahlt/bezahlt aus den Zahlungen; Korrektur nur über **Storno** mit Grund (ohne Zahlung, nicht im Zahlungsauftrag).

Buchungslogik (Rappen-Integer, Rechenkern ``supplier_invoice_math``):

* **Buchhaltung an** (``finance_book.method = 'double'`` beim Erfassen): Erfassen bucht «Aufwand (netto je Zeile, mit
  Termin/Projekt) + Vorsteuer an Kreditoren (brutto)» (``ledger_entry.source = 'invoice'``); die Zahlung ist eine einfache
  Buchung «Kreditoren an Bank» (Kategorie ``payables``). Storno bucht die Erfassung spiegelbildlich zurück.
* **Buchhaltung aus** (Kassenbuch): Erfassen bucht nichts (offener Posten). Die Zahlung bucht «Aufwand an Bank» je Zeile
  (+ Vorsteuer), **fortlaufend** aufgeteilt wie die Kundenrechnungen (1.19 MW3): ``Sollwert(bezahlt nachher) − bisher``.
* Massgebend ist, ob die Rechnung eine Erfassungs-Buchung hat (``ledger_entry_id``), nicht die heutige Methode des Buchs -
  so bleibt die Kreditoren-Buchung auch nach einem späteren Wechsel der Methode richtig.

Vier-Augen (Konzept GP6, Marktanalyse 5.2 «optional, keine Selbstfreigabe»): Schalter je Buch
(``supplier_four_eyes``, Standard aus). Aus: Erfassen gibt die Rechnung zugleich frei. An: eine **andere** Person mit
``finances.manage`` gibt frei; erst dann darf die Rechnung in einen Zahlungsauftrag. Zahlungen, die schon geflossen sind
(Kontoauszug, von Hand erfasst), bleiben ohne Freigabe möglich - sie halten nur fest, was passiert ist.

Privatpersonen als Lieferant (Entscheid E2 b): Adresse und IBAN im Schnappschuss sind Kontaktdaten
(``address_protected``); die Routen zeigen sie nur mit ``participants.contact_details`` und zweitem Faktor.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.documents.locking import lock_row
from app.models.entities import (
    Event,
    FinanceAccount,
    FinanceBook,
    FinanceTransaction,
    LedgerAccount,
    LedgerEntry,
    LedgerLine,
    PaymentOrder,
    PaymentOrderLine,
)
from app.models.partner_entities import BusinessPartner
from app.models.project_entities import Project
from app.models.supplier_invoice_entities import (
    OPEN_STATUSES,
    SupplierInvoice,
    SupplierInvoiceLine,
    SupplierInvoicePayment,
)
from app.services import invoice_vat_service, journal_service, public_id_service, qr_bill
from app.services import supplier_invoice_math as math
from app.services.journal_service import _ResolvedLine

MAX_LINES = 100
DESCRIPTION_MAX = 200
SUPPLIER_REFERENCE_MAX = 60
NOTE_MAX = 2000
REASON_MAX = 500
SUPPLIER_ROLES = ("supplier", "creditor")
INPUT_VAT_TEMPLATE_KEY = "vat_input"
_INPUT_VAT_NUMBERS = ("117", "1170", "1171", "1172")
# Aufwandkonto einer Zeile: Aufwand, Aktivkonto (Anschaffung) oder Umbuchung - nie Gruppe, Geldkonto, Steuer-/Systemkonten
_LINE_ACCOUNT_KINDS = ("expense", "asset", "clearing")
_EXCLUDED_TEMPLATE_KEYS = ("receivables", "payables", "equity", "opening", INPUT_VAT_TEMPLATE_KEY,
                           invoice_vat_service.VAT_ACCOUNT_TEMPLATE_KEY)


class SupplierInvoiceError(ValueError):
    """Fachlicher, kuratierter Fehler (Route: 409/422). ``code`` übersetzt das Frontend."""

    def __init__(self, message: str, *, code: str, params: dict | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.params = params or {}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _decimal(rappen: int) -> Decimal:
    return Decimal(int(rappen)) / Decimal(100)


def _tx_rappen(tx: FinanceTransaction) -> int:
    return int((Decimal(tx.amount) * 100).to_integral_value())


# ── Lesen ────────────────────────────────────────────────────────────────────────────────────


def get(db: Session, tenant_id: int, public_id: uuid.UUID) -> SupplierInvoice | None:
    return public_id_service.get_by_public_id(db, SupplierInvoice, public_id, tenant_id=tenant_id)


def lines_of(db: Session, invoice_id: int) -> list[SupplierInvoiceLine]:
    return list(db.scalars(
        select(SupplierInvoiceLine).where(SupplierInvoiceLine.invoice_id == invoice_id).order_by(SupplierInvoiceLine.position)
    ))


def payments_of(db: Session, invoice_id: int) -> list[SupplierInvoicePayment]:
    return list(db.scalars(
        select(SupplierInvoicePayment).where(SupplierInvoicePayment.invoice_id == invoice_id).order_by(SupplierInvoicePayment.id)
    ))


def open_rappen(invoice: SupplierInvoice) -> int:
    return int(invoice.total_rappen) - int(invoice.paid_rappen)


def order_line_of(db: Session, invoice_id: int) -> tuple[PaymentOrderLine, PaymentOrder] | None:
    row = db.execute(
        select(PaymentOrderLine, PaymentOrder).join(PaymentOrder, PaymentOrder.id == PaymentOrderLine.order_id)
        .where(PaymentOrderLine.supplier_invoice_id == invoice_id)
    ).first()
    return (row[0], row[1]) if row else None


def approved(invoice: SupplierInvoice) -> bool:
    return invoice.approved_at is not None


def _book(db: Session, tenant_id: int, book_id: int) -> FinanceBook:
    book = db.scalar(select(FinanceBook).where(FinanceBook.id == book_id, FinanceBook.tenant_id == tenant_id))
    if book is None:
        raise SupplierInvoiceError("Buch nicht gefunden.", code="book_not_found")
    return book


# ── Normalisieren / Prüfen ───────────────────────────────────────────────────────────────────

_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")


def _clean_text(value: str | None, *, max_len: int, code: str, multiline: bool = False) -> str | None:
    text = (value or "").strip()
    if not multiline:
        text = " ".join(text.split())
    if not text:
        return None
    if _CONTROL.search(text) or (not multiline and "\n" in text):
        raise SupplierInvoiceError("Ungültige Zeichen.", code=f"{code}_invalid")
    if len(text) > max_len:
        raise SupplierInvoiceError("Text zu lang.", code=f"{code}_too_long")
    return text


def reference_key(supplier_reference: str | None) -> str | None:
    """Vergleichsform der Rechnungsnummer des Lieferanten (Dubletten-Schutz): ohne Leer-/Trennzeichen, Grossbuchstaben.
    «2027-118», «2027 118» und «2027/118» gelten als dieselbe Nummer."""
    if not supplier_reference:
        return None
    key = re.sub(r"[\s\-./_#:]", "", supplier_reference).upper()
    return key or None


def _validate_payment(iban: str | None, reference_type: str, reference: str | None, message: str | None) -> tuple[str | None, str, str | None, str | None]:
    """IBAN (Prüfziffer), Referenz/Typ-Konsistenz (QRR nur mit QR-IBAN, SCOR ISO 11649) wie im Zahlungsauftrag."""
    from app.services import payment_order_service

    ref_type = reference_type or "NON"
    if ref_type not in ("QRR", "SCOR", "NON"):
        raise SupplierInvoiceError("Referenztyp ungültig.", code="bad_reference_type")
    msg = _clean_text(message, max_len=140, code="message")
    ref = (reference or "").replace(" ", "") or None
    if not iban:
        if ref_type != "NON" or ref:
            raise SupplierInvoiceError("Eine Referenz braucht eine IBAN.", code="reference_needs_iban")
        return None, "NON", None, msg
    try:
        payment_order_service.validate_line_fields(creditor_iban=iban, reference_type=ref_type, reference=ref, message=msg)
        normalized = qr_bill.normalize_iban(iban)
    except (payment_order_service.PaymentOrderError, qr_bill.QrBillError) as exc:
        raise SupplierInvoiceError(str(exc), code=getattr(exc, "code", "bad_iban")) from exc
    if ref_type != "NON":
        msg = None  # bei QRR/SCOR trägt das Format die Referenz (wie im Zahlungsauftrag)
    return normalized, ref_type, (ref if ref_type != "NON" else None), msg


def _partner(db: Session, tenant_id: int, public_id: uuid.UUID) -> BusinessPartner:
    partner = public_id_service.get_by_public_id(db, BusinessPartner, public_id, tenant_id=tenant_id)
    if partner is None:
        raise SupplierInvoiceError("Lieferant nicht gefunden.", code="partner_not_found")
    _require_supplier(db, partner)
    return partner


def _require_supplier(db: Session, partner: BusinessPartner) -> None:
    from app.services import business_partner_service

    if partner.anonymized_at is not None or partner.status != "active":
        raise SupplierInvoiceError("Der Lieferant ist archiviert.", code="partner_archived")
    roles = business_partner_service.roles_of(db, [partner.id]).get(partner.id, [])
    if not set(roles) & set(SUPPLIER_ROLES):
        raise SupplierInvoiceError("Der Geschäftspartner hat keine Rolle Lieferant oder Kreditor.", code="partner_not_supplier")


def _line_account(db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID) -> LedgerAccount:
    account = public_id_service.get_by_public_id(db, LedgerAccount, public_id, tenant_id=tenant_id)
    if account is None or account.book_id != book_id:
        raise SupplierInvoiceError("Aufwandkonto nicht gefunden.", code="expense_account_not_found")
    if (account.is_group or account.is_archived or account.finance_account_id is not None
            or account.kind not in _LINE_ACCOUNT_KINDS or account.template_key in _EXCLUDED_TEMPLATE_KEYS
            or account.template_key == invoice_vat_service.ROUNDING_ACCOUNT_TEMPLATE_KEY):
        raise SupplierInvoiceError("Für eine Zeile ist ein Aufwandkonto nötig.", code="expense_account_invalid")
    return account


def _resolve_event(db: Session, tenant_id: int, public_id: uuid.UUID | None) -> int | None:
    if public_id is None:
        return None
    internal = public_id_service.resolve_internal_id(db, Event, public_id, tenant_id=tenant_id)
    if internal is None:
        raise SupplierInvoiceError("Termin nicht gefunden.", code="event_not_found")
    return internal


def _resolve_project(db: Session, tenant_id: int, public_id: uuid.UUID | None) -> int | None:
    if public_id is None:
        return None
    internal = public_id_service.resolve_internal_id(db, Project, public_id, tenant_id=tenant_id)
    if internal is None:
        raise SupplierInvoiceError("Projekt nicht gefunden.", code="project_not_found")
    return internal


# ── Entwurf ──────────────────────────────────────────────────────────────────────────────────


@dataclass
class DraftInput:
    partner_public_id: uuid.UUID
    supplier_reference: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    iban: str | None = None
    reference_type: str = "NON"
    reference: str | None = None
    message: str | None = None
    note: str | None = None
    lines: list[dict] = field(default_factory=list)
    # Kontaktdaten-Recht + zweiter Faktor (Entscheid E2 b): ohne dieses Recht bleiben IBAN/Referenz einer Privatperson
    # unangetastet (gespeicherter Wert bleibt, ein neuer Entwurf bekommt keine) - nie still gelöscht oder überschrieben
    can_see_private: bool = True


def _apply_header(db: Session, invoice: SupplierInvoice, data: DraftInput) -> None:
    partner = _partner(db, invoice.tenant_id, data.partner_public_id)
    keep_payment = partner.kind == "person" and not data.can_see_private
    invoice.supplier_reference = _clean_text(data.supplier_reference, max_len=SUPPLIER_REFERENCE_MAX, code="supplier_reference")
    invoice.supplier_reference_key = reference_key(invoice.supplier_reference)
    if data.invoice_date and data.due_date and data.due_date < data.invoice_date:
        raise SupplierInvoiceError("Die Fälligkeit liegt vor dem Rechnungsdatum.", code="due_before_invoice_date")
    invoice.invoice_date = data.invoice_date
    invoice.due_date = data.due_date
    if keep_payment:
        if invoice.partner_id is not None and invoice.partner_id != partner.id:
            # anderer Lieferant: alte Zahlungsangaben gehören nicht zu ihm
            invoice.creditor_iban, invoice.reference_type, invoice.reference = None, "NON", None
        invoice.message = _clean_text(data.message, max_len=140, code="message") if invoice.reference_type == "NON" else None
    else:
        iban, ref_type, ref, msg = _validate_payment(data.iban or None, data.reference_type, data.reference, data.message)
        invoice.creditor_iban = iban
        invoice.reference_type = ref_type
        invoice.reference = ref
        invoice.message = msg
    invoice.note = _clean_text(data.note, max_len=NOTE_MAX, code="note", multiline=True)
    invoice.partner_id = partner.id
    # Anzeige im Entwurf: Name des Lieferanten (Adresse erst beim Erfassen frisch aus dem Stamm)
    invoice.creditor_name = _partner_name(db, partner)[:70] or None
    invoice.address_protected = partner.kind == "person"


def _partner_name(db: Session, partner: BusinessPartner) -> str:
    from app.services import business_partner_service

    member = None
    if partner.member_user_id is not None:
        member = business_partner_service.member_names(db, partner.tenant_id, {partner.member_user_id}).get(partner.member_user_id)
    return business_partner_service.display_name(partner, member)


def _replace_lines(db: Session, invoice: SupplierInvoice, book: FinanceBook, raw_lines: list[dict]) -> None:
    if not raw_lines:
        raise SupplierInvoiceError("Mindestens eine Zeile nötig.", code="no_lines")
    if len(raw_lines) > MAX_LINES:
        raise SupplierInvoiceError("Zu viele Zeilen.", code="too_many_lines")
    codes = [raw.get("vat_code") or None for raw in raw_lines]
    try:
        invoice_vat_service.resolve_line_codes(db, book, codes)
    except invoice_vat_service.VatError as exc:
        raise SupplierInvoiceError(str(exc), code=exc.code) from exc
    for existing in lines_of(db, invoice.id):
        db.delete(existing)
    db.flush()
    for index, raw in enumerate(raw_lines, start=1):
        description = _clean_text(raw.get("description"), max_len=DESCRIPTION_MAX, code="line_description")
        if not description:
            raise SupplierInvoiceError("Jede Zeile braucht einen Text.", code="line_description_required")
        amount = raw.get("amount_rappen")
        if type(amount) is not int or not 1 <= amount <= math.AMOUNT_MAX_RAPPEN:
            raise SupplierInvoiceError("Der Zeilenbetrag muss positiv sein.", code="line_amount")
        account = _line_account(db, invoice.tenant_id, invoice.book_id, raw["expense_account_id"])
        db.add(SupplierInvoiceLine(
            tenant_id=invoice.tenant_id, invoice_id=invoice.id, position=index, description=description,
            amount_rappen=amount, net_rappen=amount, vat_rappen=0, vat_code=raw.get("vat_code") or None,
            expense_account_id=account.id,
            event_id=_resolve_event(db, invoice.tenant_id, raw.get("event_id")),
            project_id=_resolve_project(db, invoice.tenant_id, raw.get("project_id")),
        ))
    db.flush()


def _apply_amounts(db: Session, invoice: SupplierInvoice, book: FinanceBook, on_date: date, *, strict: bool) -> None:
    """Brutto, Vorsteuer je Satz und Netto aus den Zeilen. Einzige Stelle, die die Beträge setzt. Im Entwurf ohne
    gültigen Satz (``strict=False``) bleibt die Vorsteuer 0 - beim Erfassen ist ein gültiger Satz Pflicht."""
    lines = lines_of(db, invoice.id)
    if not lines:
        raise SupplierInvoiceError("Mindestens eine Zeile nötig.", code="no_lines")
    pairs: list[tuple[int, int | None]] = []
    for line in lines:
        rate_bp: int | None = None
        if line.vat_code is not None:
            if not book.vat_enabled:
                if strict:
                    raise SupplierInvoiceError("Dieses Buch ist nicht MWST-pflichtig.", code="vat_not_enabled")
                line.vat_code = None
            else:
                rate = invoice_vat_service.rate_for(db, book.id, line.vat_code, on_date)
                if rate is None:
                    if strict:
                        raise SupplierInvoiceError("Für diesen Steuersatz gilt am Rechnungsdatum kein Satz.", code="vat_rate_not_valid")
                else:
                    rate_bp = int(rate.rate_bp)
        line.vat_rate_bp = rate_bp
        pairs.append((int(line.amount_rappen), rate_bp))
    try:
        result = math.breakdown(pairs)
    except ValueError as exc:
        raise SupplierInvoiceError("Beträge ungültig.", code="amounts_invalid") from exc
    for line, part in zip(lines, result["lines"]):
        line.net_rappen = part["net_rappen"]
        line.vat_rappen = part["vat_rappen"]
    invoice.total_rappen = result["total_rappen"]
    invoice.net_rappen = result["net_rappen"]
    invoice.vat_rappen = result["vat_rappen"]
    invoice.vat_breakdown = [g for g in result["groups"] if g["rate_bp"] is not None] or None
    db.flush()


def create_draft(db: Session, *, tenant_id: int, book_id: int, actor_user_id: int, data: DraftInput) -> SupplierInvoice:
    book = _book(db, tenant_id, book_id)
    invoice = SupplierInvoice(tenant_id=tenant_id, book_id=book_id, status="draft", created_by=actor_user_id,
                              updated_by=actor_user_id, partner_id=None, reference_type="NON")
    _apply_header(db, invoice, data)
    db.add(invoice)
    db.flush()
    _replace_lines(db, invoice, book, data.lines)
    _apply_amounts(db, invoice, book, data.invoice_date or date.today(), strict=False)
    return invoice


def update_draft(db: Session, invoice: SupplierInvoice, *, actor_user_id: int, data: DraftInput, lock_version: int | None) -> SupplierInvoice:
    invoice = lock_row(db, invoice)
    if invoice.status != "draft":
        raise SupplierInvoiceError("Nur Entwürfe lassen sich ändern.", code="not_draft")
    if lock_version is not None and lock_version != invoice.lock_version:
        raise SupplierInvoiceError("Die Rechnung wurde inzwischen geändert.", code="stale")
    book = _book(db, invoice.tenant_id, invoice.book_id)
    _apply_header(db, invoice, data)
    _replace_lines(db, invoice, book, data.lines)
    _apply_amounts(db, invoice, book, data.invoice_date or date.today(), strict=False)
    invoice.lock_version += 1
    invoice.updated_by = actor_user_id
    invoice.updated_at = _now()
    db.flush()
    return invoice


def delete_draft(db: Session, invoice: SupplierInvoice) -> list[int]:
    """Entwurf löschen; gibt die Datei-IDs seiner Belege zurück (der Aufrufer löscht sie nach dem Commit)."""
    from app.models.entities import FinanceReceipt

    invoice = lock_row(db, invoice)
    if invoice.status != "draft":
        raise SupplierInvoiceError("Nur Entwürfe lassen sich löschen; erfasste Rechnungen werden storniert.", code="not_draft")
    file_ids = list(db.scalars(select(FinanceReceipt.stored_file_id).where(FinanceReceipt.supplier_invoice_id == invoice.id)))
    db.delete(invoice)
    db.flush()
    return file_ids


def find_duplicate(db: Session, invoice: SupplierInvoice) -> SupplierInvoice | None:
    """Erfasste, nicht stornierte Rechnung desselben Lieferanten mit derselben (normalisierten) Rechnungsnummer."""
    if not invoice.supplier_reference_key:
        return None
    return db.scalar(
        select(SupplierInvoice).where(
            SupplierInvoice.tenant_id == invoice.tenant_id,
            SupplierInvoice.partner_id == invoice.partner_id,
            SupplierInvoice.supplier_reference_key == invoice.supplier_reference_key,
            SupplierInvoice.status.not_in(("draft", "cancelled")),
            SupplierInvoice.id != invoice.id,
        ).limit(1)
    )


# ── Erfassen / Freigeben ─────────────────────────────────────────────────────────────────────


def ensure_input_vat_account(db: Session, book: FinanceBook) -> LedgerAccount:
    """Konto «Vorsteuer» des Buchs (Vorlagen-Konto ``vat_input``, Aktivkonto). Besteht es, wird es wiederverwendet;
    sonst angelegt (unter «Aktiven», falls das Buch einen Kontenrahmen hat; Nummer 117 bzw. die nächste freie)."""
    from app.services import ledger_service

    existing = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == INPUT_VAT_TEMPLATE_KEY))
    used = set(db.scalars(select(LedgerAccount.number).where(
        LedgerAccount.book_id == book.id, LedgerAccount.number.is_not(None), LedgerAccount.is_archived.is_(False)
    )))
    if existing is not None:
        if existing.is_archived:
            existing.is_archived = False
            if existing.number in used:
                existing.number = None  # Nummer inzwischen vergeben: ohne Nummer reaktivieren (keine Unique-Verletzung)
            db.flush()
        return existing
    number = next((n for n in _INPUT_VAT_NUMBERS if n not in used), None)
    max_sort = db.scalar(select(func.max(LedgerAccount.sort_index)).where(
        LedgerAccount.book_id == book.id, LedgerAccount.kind == "asset")) or 0
    account = LedgerAccount(
        tenant_id=book.tenant_id, book_id=book.id, kind="asset", name=None, number=number,
        template_key=INPUT_VAT_TEMPLATE_KEY, sort_index=int(max_sort) + 1,
        parent_id=ledger_service.template_group_id(db, book.id, "asset"),
    )
    db.add(account)
    db.flush()
    return account


def _payables_account(db: Session, book_id: int) -> LedgerAccount:
    account = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == "payables"))
    if account is None:
        raise SupplierInvoiceError("Dieses Buch hat kein Kreditorenkonto (Buchhaltung mit vollem Kontenrahmen nötig).",
                                   code="no_payables")
    return account


def _refresh_snapshot(db: Session, invoice: SupplierInvoice) -> BusinessPartner:
    from app.services import business_partner_service

    partner = db.scalar(select(BusinessPartner).where(BusinessPartner.tenant_id == invoice.tenant_id, BusinessPartner.id == invoice.partner_id))
    if partner is None:
        raise SupplierInvoiceError("Lieferant nicht gefunden.", code="partner_not_found")
    _require_supplier(db, partner)
    invoice.creditor_name = (_partner_name(db, partner) or "")[:70] or None
    if partner.member_user_id is not None:
        contact = business_partner_service.member_contact(db, invoice.tenant_id, partner.member_user_id)
        # PersonContact hat die Hausnummer in «street» (eine Zeile)
        street = getattr(contact, "street", None)
        building = None
        postal = getattr(contact, "zip", None)
        town = getattr(contact, "town", None)
        country = getattr(contact, "country", None)
    else:
        street, building, postal, town, country = (partner.street, partner.building_number, partner.postal_code,
                                                   partner.town, partner.country)
    invoice.creditor_street = (street or None) and str(street)[:70]
    invoice.creditor_building = (building or None) and str(building)[:16]
    invoice.creditor_postal_code = (postal or None) and str(postal)[:16]
    invoice.creditor_town = (town or None) and str(town)[:35]
    invoice.creditor_country = ((country or "CH") if (postal or town) else None)
    invoice.address_protected = partner.kind == "person"
    if not invoice.creditor_name:
        raise SupplierInvoiceError("Der Lieferant hat keinen Namen.", code="partner_no_name")
    return partner


def capture(db: Session, invoice: SupplierInvoice, *, actor_user_id: int) -> SupplierInvoice:
    """Entwurf erfassen: prüfen, Beträge mit dem Rechnungsdatum festlegen, Schnappschuss, Nummer, (doppisch) buchen."""
    invoice = lock_row(db, invoice)
    if invoice.status != "draft":
        raise SupplierInvoiceError("Nur Entwürfe lassen sich erfassen.", code="not_draft")
    if invoice.invoice_date is None:
        raise SupplierInvoiceError("Rechnungsdatum fehlt.", code="invoice_date_required")
    if invoice.due_date is None:
        raise SupplierInvoiceError("Fälligkeit fehlt.", code="due_date_required")
    if invoice.due_date < invoice.invoice_date:
        raise SupplierInvoiceError("Die Fälligkeit liegt vor dem Rechnungsdatum.", code="due_before_invoice_date")
    book = _book(db, invoice.tenant_id, invoice.book_id)
    if book.method == "double":
        from app.services import fiscal_year_service

        if fiscal_year_service.closed_year_for(db, book.id, invoice.invoice_date) is not None:
            raise SupplierInvoiceError("Das Geschäftsjahr des Rechnungsdatums ist abgeschlossen.", code="fiscal_year_closed")
    _refresh_snapshot(db, invoice)
    duplicate = find_duplicate(db, invoice)
    if duplicate is not None:
        raise SupplierInvoiceError("Diese Rechnung des Lieferanten ist schon erfasst.", code="duplicate",
                                   params={"number": duplicate.number, "id": str(duplicate.public_id)})
    _apply_amounts(db, invoice, book, invoice.invoice_date, strict=True)
    if invoice.vat_rappen:
        invoice.input_vat_account_id = ensure_input_vat_account(db, book).id
    else:
        invoice.input_vat_account_id = None
    if book.method == "double":
        _payables_account(db, book.id)  # vor dem Statuswechsel prüfen (kein halber Stand)
    now = _now()
    invoice.status = "open"
    invoice.captured_at = now
    invoice.captured_by = actor_user_id
    if not book.supplier_four_eyes:
        invoice.approved_at = now
        invoice.approved_by = actor_user_id
    invoice.updated_by = actor_user_id
    invoice.updated_at = now
    invoice.lock_version += 1
    db.flush()
    db.refresh(invoice, ["number"])
    if book.method == "double":
        invoice.ledger_entry_id = _book_capture(db, invoice, actor_user_id=actor_user_id)
        db.flush()
    return invoice


def _capture_lines(db: Session, invoice: SupplierInvoice) -> list[_ResolvedLine]:
    """«Aufwand (netto je Zeile, mit Termin/Projekt) + Vorsteuer an Kreditoren (brutto)». Soll = Haben = Total."""
    resolved: list[_ResolvedLine] = []
    for line in lines_of(db, invoice.id):
        if line.net_rappen == 0:
            continue  # Zeile ganz aus Steuer (nur bei 100 %): keine 0/0-Zeile
        resolved.append(_ResolvedLine(
            account=db.get(LedgerAccount, line.expense_account_id), debit_rappen=int(line.net_rappen), credit_rappen=0,
            currency=invoice.currency, text=None, event_internal_id=line.event_id, project_internal_id=line.project_id,
        ))
    if invoice.vat_rappen:
        resolved.append(_ResolvedLine(
            account=_input_vat_account(db, invoice), debit_rappen=int(invoice.vat_rappen), credit_rappen=0,
            currency=invoice.currency, text=None, event_internal_id=None,
        ))
    resolved.append(_ResolvedLine(
        account=_payables_account(db, invoice.book_id), debit_rappen=0, credit_rappen=int(invoice.total_rappen),
        currency=invoice.currency, text=None, event_internal_id=None,
    ))
    return resolved


def _book_capture(db: Session, invoice: SupplierInvoice, *, actor_user_id: int) -> int:
    entry = journal_service._write_entry(
        db, invoice.tenant_id, invoice.book_id, actor_user_id=actor_user_id, entry_date=invoice.invoice_date,
        description=f"Lieferantenrechnung {invoice.number}", source="invoice", resolved=_capture_lines(db, invoice),
    )
    return entry.id


def _input_vat_account(db: Session, invoice: SupplierInvoice) -> LedgerAccount:
    account = db.get(LedgerAccount, invoice.input_vat_account_id) if invoice.input_vat_account_id else None
    if account is None or account.book_id != invoice.book_id or account.tenant_id != invoice.tenant_id:
        raise SupplierInvoiceError("Vorsteuerkonto der Rechnung fehlt.", code="input_vat_account_missing")
    return account


def approve(db: Session, invoice: SupplierInvoice, *, actor_user_id: int) -> SupplierInvoice:
    """Freigabe (Vier-Augen): nur erfasste, offene Rechnungen, nie durch die erfassende Person."""
    invoice = lock_row(db, invoice)
    if invoice.status not in OPEN_STATUSES:
        raise SupplierInvoiceError("Nur offene Rechnungen lassen sich freigeben.", code="not_open")
    if invoice.approved_at is not None:
        raise SupplierInvoiceError("Die Rechnung ist schon freigegeben.", code="already_approved")
    if actor_user_id in {invoice.captured_by, invoice.created_by} - {None}:
        # weder wer erfasst noch wer den Entwurf (samt Zahlungsangaben) angelegt hat
        raise SupplierInvoiceError("Vier-Augen: Eine andere Person muss freigeben.", code="four_eyes_self")
    invoice.approved_at = _now()
    invoice.approved_by = actor_user_id
    invoice.updated_by = actor_user_id
    db.flush()
    return invoice


# ── Zahlung ──────────────────────────────────────────────────────────────────────────────────

# Gebuchte Kassenbuch-Aufteilung einer Zahlung: {"lines": [{"position": n, "rappen": r}], "vat_rappen": v}


def _split_from_json(data: dict | None, positions: list[int]) -> tuple[list[int], int]:
    by_pos = {int(item["position"]): int(item["rappen"]) for item in (data or {}).get("lines") or []}
    return [by_pos.get(p, 0) for p in positions], int((data or {}).get("vat_rappen") or 0)


def _split_to_json(parts: list[int], vat: int, positions: list[int]) -> dict:
    return {"lines": [{"position": p, "rappen": r} for p, r in zip(positions, parts) if r], "vat_rappen": int(vat)}


def booked_split(db: Session, invoice: SupplierInvoice) -> tuple[list[int], int]:
    """Summe der gebuchten Kassenbuch-Aufteilungen aller Zahlungen (inkl. Rückbuchungen) in Zeilenreihenfolge."""
    positions = [line.position for line in lines_of(db, invoice.id)]
    parts, vat = [0] * len(positions), 0
    for payment in payments_of(db, invoice.id):
        p, v = _split_from_json(payment.booked_split, positions)
        parts = [a + b for a, b in zip(parts, p)]
        vat += v
    return parts, vat


def cashbook_target(db: Session, invoice: SupplierInvoice, settled_rappen: int) -> tuple[list[int], int]:
    lines = lines_of(db, invoice.id)
    return math.settlement_target(settled_rappen, [int(line.net_rappen) for line in lines], int(invoice.vat_rappen))


def _post_split(
    db: Session, invoice: SupplierInvoice, *, account_id: int, parts: list[int], vat: int, when: date, label: str,
) -> list[int]:
    """Kassenbuch-Buchungen einer Aufteilung (Ausgabe = negativer Betrag): je Zeile auf ihr Aufwandkonto mit Termin/Projekt,
    Vorsteuer ohne Kostenstelle. Nullbeträge entfallen."""
    tx_ids: list[int] = []
    lines = lines_of(db, invoice.id)

    def post(category_id: int, rappen: int, description: str, event_id: int | None, project_id: int | None) -> None:
        tx = FinanceTransaction(
            account_id=account_id, book_id=invoice.book_id, amount=_decimal(-rappen), description=description[:200],
            transaction_date=when, category_id=category_id, event_id=event_id, project_id=project_id,
        )
        db.add(tx)
        db.flush()
        tx_ids.append(tx.id)

    for line, rappen in zip(lines, parts):
        if rappen:
            post(line.expense_account_id, rappen, f"{label} Lieferantenrechnung {invoice.number}", line.event_id, line.project_id)
    if vat:
        post(_input_vat_account(db, invoice).id, vat, f"Vorsteuer Lieferantenrechnung {invoice.number}", None, None)
    return tx_ids


def _money_account(db: Session, invoice: SupplierInvoice, finance_account_public_id: uuid.UUID) -> FinanceAccount:
    account = public_id_service.get_by_public_id(db, FinanceAccount, finance_account_public_id, tenant_id=invoice.tenant_id)
    if account is None or account.book_id != invoice.book_id:
        raise SupplierInvoiceError("Geldkonto nicht gefunden (anderes Buch?).", code="finance_account_not_found")
    return account


def add_payment(
    db: Session, invoice: SupplierInvoice, *, actor_user_id: int | None, amount_rappen: int, paid_on: date,
    finance_account: FinanceAccount, source: str = "manual", note: str | None = None,
) -> tuple[SupplierInvoicePayment, list[int]]:
    """Bucht eine Zahlung an den Lieferanten (Ausgabe) und gibt Zahlung und ALLE erzeugten Buchungs-IDs zurück."""
    invoice = lock_row(db, invoice)  # zwei gleichzeitige Zahlungen dürfen den offenen Betrag nicht doppelt nutzen
    if invoice.status not in OPEN_STATUSES:
        raise SupplierInvoiceError("Zahlungen nur für offene Rechnungen.", code="not_payable")
    if type(amount_rappen) is not int or amount_rappen <= 0:
        raise SupplierInvoiceError("Der Zahlbetrag muss positiv sein.", code="amount_not_positive")
    if amount_rappen > open_rappen(invoice):
        raise SupplierInvoiceError("Der Zahlbetrag ist grösser als der offene Betrag.", code="amount_exceeds_open")
    if finance_account.book_id != invoice.book_id or finance_account.tenant_id != invoice.tenant_id:
        raise SupplierInvoiceError("Geldkonto nicht gefunden (anderes Buch?).", code="finance_account_not_found")
    from app.services import fiscal_year_service

    if fiscal_year_service.closed_year_for(db, invoice.book_id, paid_on) is not None:
        raise SupplierInvoiceError("Das Geschäftsjahr des Zahlungsdatums ist abgeschlossen.", code="year_closed")
    split_json = None
    if invoice.ledger_entry_id is not None:
        tx = FinanceTransaction(
            account_id=finance_account.id, book_id=invoice.book_id, amount=_decimal(-amount_rappen),
            description=f"Zahlung Lieferantenrechnung {invoice.number}", transaction_date=paid_on,
            category_id=_payables_account(db, invoice.book_id).id,
        )
        db.add(tx)
        db.flush()
        tx_ids = [tx.id]
    else:
        positions = [line.position for line in lines_of(db, invoice.id)]
        target_parts, target_vat = cashbook_target(db, invoice, int(invoice.paid_rappen) + amount_rappen)
        booked_parts, booked_vat = booked_split(db, invoice)
        parts = [t - b for t, b in zip(target_parts, booked_parts)]
        vat = target_vat - booked_vat
        tx_ids = _post_split(db, invoice, account_id=finance_account.id, parts=parts, vat=vat, when=paid_on, label="Zahlung")
        split_json = _split_to_json(parts, vat, positions)
    payment = SupplierInvoicePayment(
        tenant_id=invoice.tenant_id, invoice_id=invoice.id, amount_rappen=amount_rappen, paid_on=paid_on, source=source,
        finance_account_id=finance_account.id, transaction_ids=tx_ids, booked_split=split_json,
        note=_clean_text(note, max_len=REASON_MAX, code="note"), created_by=actor_user_id,
    )
    db.add(payment)
    db.flush()
    _set_paid(invoice, int(invoice.paid_rappen) + amount_rappen, actor_user_id)
    db.flush()
    return payment, tx_ids


def _set_paid(invoice: SupplierInvoice, paid: int, actor_user_id: int | None) -> None:
    invoice.paid_rappen = paid
    invoice.status = math.status_for(int(invoice.total_rappen), paid)
    invoice.updated_by = actor_user_id
    invoice.updated_at = _now()


def reverse_payment(
    db: Session, payment: SupplierInvoicePayment, *, actor_user_id: int | None, today: date, note: str,
) -> SupplierInvoicePayment:
    """Zahlung rückgängig: storniert ihre Buchungen (Gegenbuchung im offenen Jahr), legt die Gegen-Zahlung an; im
    Kassenbuch zusätzlich die **Neuaufteilung** (Summe 0), damit gebucht = Sollwert des verbleibenden Betrags gilt."""
    from app.services import fiscal_year_service

    invoice = lock_row(db, db.get(SupplierInvoice, payment.invoice_id))
    if payment.amount_rappen <= 0 or payment.reversed_payment_id is not None:
        raise SupplierInvoiceError("Eine Rückbuchung lässt sich nicht rückgängig machen.", code="not_reversible")
    if db.scalar(select(SupplierInvoicePayment.id).where(SupplierInvoicePayment.reversed_payment_id == payment.id)):
        raise SupplierInvoiceError("Diese Zahlung ist schon rückgängig gemacht.", code="already_reversed")
    if invoice.status not in ("partially_paid", "paid"):
        raise SupplierInvoiceError("Die Rechnung hat keine Zahlung.", code="not_reversible")
    txs = [db.get(FinanceTransaction, tid) for tid in payment.transaction_ids]
    for tx in txs:
        if tx is None:
            raise SupplierInvoiceError("Buchung der Zahlung fehlt.", code="transaction_missing")
        if fiscal_year_service.closed_year_for(db, tx.book_id, tx.transaction_date) is not None:
            raise SupplierInvoiceError("Das Geschäftsjahr der Zahlung ist abgeschlossen.", code="year_closed")
    reverse_on = fiscal_year_service.booking_date_in_open_year(db, invoice.tenant_id, invoice.book_id, today)
    new_ids: list[int] = []
    for tx in txs:
        reversal = FinanceTransaction(
            account_id=tx.account_id, book_id=tx.book_id, amount=-tx.amount, description=tx.description,
            transaction_date=reverse_on, category_id=tx.category_id, event_id=tx.event_id,
            task_package_id=tx.task_package_id, project_id=tx.project_id, reversal_of_id=tx.id,
            reversal_reason=(note or "Storno Zahlung")[:200],
        )
        db.add(reversal)
        db.flush()
        new_ids.append(reversal.id)
    split_json = None
    if payment.booked_split is not None:
        positions = [line.position for line in lines_of(db, invoice.id)]
        orig_parts, orig_vat = _split_from_json(payment.booked_split, positions)
        booked_parts, booked_vat = booked_split(db, invoice)
        remaining = int(invoice.paid_rappen) - int(payment.amount_rappen)
        target_parts, target_vat = cashbook_target(db, invoice, remaining)
        # nach dem Spiegeln der Zahlung gebucht: booked − original; Korrektur = Sollwert − das
        corr = [t - (b - o) for t, b, o in zip(target_parts, booked_parts, orig_parts)]
        corr_vat = target_vat - (booked_vat - orig_vat)
        if any(corr) or corr_vat:
            new_ids += _post_split(db, invoice, account_id=payment.finance_account_id, parts=corr, vat=corr_vat,
                                   when=reverse_on, label="Neuaufteilung")
        split_json = _split_to_json([c - o for c, o in zip(corr, orig_parts)], corr_vat - orig_vat, positions)
    reversal_payment = SupplierInvoicePayment(
        tenant_id=invoice.tenant_id, invoice_id=invoice.id, amount_rappen=-int(payment.amount_rappen), paid_on=reverse_on,
        source=payment.source, finance_account_id=payment.finance_account_id, transaction_ids=new_ids,
        booked_split=split_json, reversed_payment_id=payment.id, note=_clean_text(note, max_len=REASON_MAX, code="note"),
        created_by=actor_user_id,
    )
    db.add(reversal_payment)
    db.flush()
    _set_paid(invoice, int(invoice.paid_rappen) - int(payment.amount_rappen), actor_user_id)
    db.flush()
    return reversal_payment


# ── Storno ───────────────────────────────────────────────────────────────────────────────────


def cancel(db: Session, invoice: SupplierInvoice, *, actor_user_id: int, reason: str, today: date) -> SupplierInvoice:
    """Storno einer erfassten Rechnung ohne Zahlung und ohne Zahlungsauftrag; bucht die Erfassung spiegelbildlich zurück."""
    from app.services import fiscal_year_service

    invoice = lock_row(db, invoice)
    if invoice.status != "open" or invoice.paid_rappen != 0:
        raise SupplierInvoiceError("Storno nur für offene Rechnungen ohne Zahlung.", code="not_cancellable")
    if order_line_of(db, invoice.id) is not None:
        raise SupplierInvoiceError("Die Rechnung steht in einem Zahlungsauftrag.", code="in_payment_order")
    clean = _clean_text(reason, max_len=REASON_MAX, code="reason")
    if not clean:
        raise SupplierInvoiceError("Für ein Storno ist ein Grund nötig.", code="reason_required")
    when = fiscal_year_service.booking_date_in_open_year(db, invoice.tenant_id, invoice.book_id, today)
    if invoice.ledger_entry_id is not None:
        original = db.get(LedgerEntry, invoice.ledger_entry_id)
        rows = list(db.scalars(select(LedgerLine).where(LedgerLine.entry_id == original.id).order_by(LedgerLine.id)))
        resolved = [
            _ResolvedLine(account=db.get(LedgerAccount, row.ledger_account_id), debit_rappen=int(row.credit_rappen),
                          credit_rappen=int(row.debit_rappen), currency=row.currency, text=row.text,
                          event_internal_id=row.event_id, task_package_internal_id=row.task_package_id,
                          project_internal_id=row.project_id)
            for row in rows
        ]
        entry = journal_service._write_entry(
            db, invoice.tenant_id, invoice.book_id, actor_user_id=actor_user_id, entry_date=when,
            description=f"Storno Lieferantenrechnung {invoice.number}", source="reversal", resolved=resolved,
            reversal_of_entry_id=original.id, reversal_reason=clean[:200],
        )
        invoice.cancel_entry_id = entry.id
    invoice.status = "cancelled"
    invoice.cancelled_on = when
    invoice.cancel_reason = clean
    invoice.cancelled_by = actor_user_id
    invoice.updated_by = actor_user_id
    db.flush()
    return invoice


# ── Zahlungsauftrag ──────────────────────────────────────────────────────────────────────────


def payment_issues(db: Session, invoice: SupplierInvoice, *, four_eyes: bool, can_see_private: bool) -> list[str]:
    """Auffälligkeiten für die Übernahme in einen Zahlungsauftrag (Brief Nr. 61). Leer = übernehmbar."""
    issues: list[str] = []
    if invoice.status not in OPEN_STATUSES:
        issues.append("not_open")
    if order_line_of(db, invoice.id) is not None:
        issues.append("in_order")
    if four_eyes and invoice.approved_at is None:
        issues.append("not_approved")
    if not invoice.creditor_iban:
        issues.append("iban_missing")
    if not (invoice.creditor_postal_code and invoice.creditor_town):
        issues.append("address_incomplete")
    if invoice.address_protected and not can_see_private:
        issues.append("contact_details_required")
    return issues


def take_into_order(
    db: Session, order: PaymentOrder, invoices: list[SupplierInvoice], *, can_see_private: bool,
) -> list[PaymentOrderLine]:
    """Rechnungen als gesperrte Zeilen in einen Zahlungsauftrag (Entwurf) übernehmen: Betrag = offener Betrag, Empfänger,
    IBAN und Referenz aus dem Schnappschuss (kopiert, ändern sich danach nicht mehr). Alles oder nichts."""
    from app.services import payment_order_service

    if order.status != "draft":
        raise SupplierInvoiceError("Der Zahlungsauftrag ist schon heruntergeladen.", code="order_exported")
    if not invoices:
        raise SupplierInvoiceError("Keine Rechnung gewählt.", code="nothing_selected")
    book = _book(db, order.tenant_id, order.book_id)
    created: list[PaymentOrderLine] = []
    _, count = payment_order_service.order_totals(db, order)
    if count + len(invoices) > 500:
        raise SupplierInvoiceError("Ein Zahlungsauftrag fasst höchstens 500 Zeilen.", code="too_many_lines")
    next_pos = (db.scalar(select(func.coalesce(func.max(PaymentOrderLine.position), 0)).where(PaymentOrderLine.order_id == order.id)) or 0)
    for invoice in invoices:
        invoice = lock_row(db, invoice)
        if invoice.book_id != order.book_id:
            raise SupplierInvoiceError("Rechnung aus einem anderen Buch.", code="book_mismatch")
        issues = payment_issues(db, invoice, four_eyes=book.supplier_four_eyes, can_see_private=can_see_private)
        if issues:
            raise SupplierInvoiceError("Die Rechnung lässt sich nicht übernehmen.", code=f"issue_{issues[0]}",
                                       params={"number": invoice.number})
        next_pos += 1
        message = invoice.message
        if invoice.reference_type == "NON" and not message and invoice.supplier_reference:
            message = f"Rechnung {invoice.supplier_reference}"[:140]
        line = PaymentOrderLine(
            tenant_id=order.tenant_id, order_id=order.id, position=next_pos, creditor_name=invoice.creditor_name,
            creditor_street=invoice.creditor_street, creditor_building=invoice.creditor_building,
            creditor_postal_code=invoice.creditor_postal_code, creditor_town=invoice.creditor_town,
            creditor_country=invoice.creditor_country or "CH", creditor_iban=invoice.creditor_iban,
            amount_rappen=open_rappen(invoice), reference_type=invoice.reference_type, reference=invoice.reference,
            message=message if invoice.reference_type == "NON" else None, supplier_invoice_id=invoice.id,
        )
        db.add(line)
        db.flush()
        created.append(line)
    return created


def stale_order_lines(db: Session, order: PaymentOrder) -> list[str]:
    """Zeilen aus Lieferantenrechnungen, die nicht mehr zahlbar sind (Rechnung inzwischen bezahlt/teilbezahlt/storniert):
    der Export verweigert sie, damit nie mehr als offen überwiesen wird. Gibt die Rechnungsnummern zurück."""
    # FOR SHARE auf den Rechnungen: eine gleichzeitige Zahlung (FOR UPDATE) wartet bzw. wird gesehen, nie eine Datei über
    # mehr als den offenen Betrag
    rows = db.execute(
        select(PaymentOrderLine.amount_rappen, SupplierInvoice)
        .join(SupplierInvoice, SupplierInvoice.id == PaymentOrderLine.supplier_invoice_id)
        .where(PaymentOrderLine.order_id == order.id)
        .with_for_update(read=True, of=SupplierInvoice)
        .execution_options(populate_existing=True)
    ).all()
    return [inv.number for amount, inv in rows if inv.status not in OPEN_STATUSES or int(amount) > open_rappen(inv)]


# ── Übersicht ────────────────────────────────────────────────────────────────────────────────


@dataclass
class Summary:
    open_count: int = 0
    open_rappen: int = 0
    due_week_count: int = 0
    due_week_rappen: int = 0
    overdue_count: int = 0
    overdue_rappen: int = 0
    paid_year_count: int = 0
    paid_year_rappen: int = 0
    to_approve_count: int = 0


def summary(db: Session, tenant_id: int, book_id: int | None, today: date) -> Summary:
    """Kacheln: offen, diese Woche fällig, überfällig (je offener Betrag), bezahlt im laufenden Jahr (Zahlungen nach Datum)."""
    out = Summary()
    query = select(SupplierInvoice).where(SupplierInvoice.tenant_id == tenant_id, SupplierInvoice.status.in_(OPEN_STATUSES))
    if book_id is not None:
        query = query.where(SupplierInvoice.book_id == book_id)
    for inv in db.scalars(query):
        rest = open_rappen(inv)
        out.open_count += 1
        out.open_rappen += rest
        if inv.approved_at is None:
            out.to_approve_count += 1
        bucket = math.due_bucket(inv.due_date, today)
        if bucket == "overdue":
            out.overdue_count += 1
            out.overdue_rappen += rest
        elif bucket == "this_week":
            out.due_week_count += 1
            out.due_week_rappen += rest
    pay_query = (
        select(func.coalesce(func.sum(SupplierInvoicePayment.amount_rappen), 0))
        .join(SupplierInvoice, SupplierInvoice.id == SupplierInvoicePayment.invoice_id)
        .where(SupplierInvoice.tenant_id == tenant_id,
               SupplierInvoicePayment.paid_on >= date(today.year, 1, 1), SupplierInvoicePayment.paid_on <= date(today.year, 12, 31))
    )
    paid_query = (
        select(func.count(func.distinct(SupplierInvoicePayment.invoice_id)))
        .join(SupplierInvoice, SupplierInvoice.id == SupplierInvoicePayment.invoice_id)
        .where(SupplierInvoice.tenant_id == tenant_id, SupplierInvoice.status == "paid", SupplierInvoicePayment.amount_rappen > 0,
               SupplierInvoicePayment.paid_on >= date(today.year, 1, 1), SupplierInvoicePayment.paid_on <= date(today.year, 12, 31))
    )
    if book_id is not None:
        pay_query = pay_query.where(SupplierInvoice.book_id == book_id)
        paid_query = paid_query.where(SupplierInvoice.book_id == book_id)
    out.paid_year_rappen = int(db.scalar(pay_query) or 0)
    out.paid_year_count = int(db.scalar(paid_query) or 0)
    return out


def partner_by_iban(db: Session, tenant_id: int, iban: str | None) -> BusinessPartner | None:
    """Lieferant mit dieser IBAN im Stammsatz (Vorschlag «erkannt über IBAN»); nur eindeutige Treffer."""
    if not iban:
        return None
    try:
        normalized = qr_bill.normalize_iban(iban)
    except qr_bill.QrBillError:
        return None
    rows = list(db.scalars(select(BusinessPartner).where(
        BusinessPartner.tenant_id == tenant_id, BusinessPartner.iban == normalized, BusinessPartner.status == "active",
    ).limit(2)))
    return rows[0] if len(rows) == 1 else None
