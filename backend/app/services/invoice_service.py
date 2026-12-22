"""Rechnungen mit QR-Zahlteil (F4, 1.18), buch-fähig.

Buchungslogik (Entscheid Nutzer 15.12.2026, Rappen-Integer):

* **Buchhaltung aus** (``finance_book.method = 'cashbook'``): Ausstellen bucht nichts (offener
  Posten). Die Zahlung bucht als einfache Buchung «Bank an Ertragskonto der Position» (Kassenprinzip);
  bei mehreren Positionen wird der Zahlbetrag über die Ertragskonten aufgeteilt (grösster Rest).
* **Buchhaltung an** (``method = 'double'``): Ausstellen bucht «Debitoren an Ertrag»
  (``ledger_entry.source = 'invoice'``), die Zahlung «Bank an Debitoren» (einfache Buchung mit
  Kategorie ``receivables``, dank F1). Gutschrift/Storno buchen spiegelbildlich.
* Beim Einschalten der Buchhaltung bucht hocX offene Rechnungen einmal als Debitoren nach
  (``backfill_open_receivables``, idempotent, auditiert).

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

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.documents.locking import lock_row
from app.models.entities import (
    AppUser,
    Event,
    FinanceAccount,
    FinanceBook,
    Invoice,
    InvoiceLine,
    InvoicePayment,
    LedgerAccount,
    PersonContact,
    Tenant,
    TenantOrganizationDetails,
)
from app.services import journal_service, public_id_service, qr_bill
from app.services.journal_service import _ResolvedLine

MESSAGE_MAX = 140
DESCRIPTION_MAX = 200


class InvoiceError(ValueError):
    """Fachlicher, kuratierter Fehler (Route: 409/422). ``code`` übersetzt das Frontend."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


# --- kleine Hilfen -----------------------------------------------------------------------------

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


def has_open_invoices(db: Session, tenant_id: int, user_id: int) -> bool:
    """Offene Rechnungen einer Person (für die P7-Löschfrist-Regel)."""
    return db.scalar(
        select(func.count())
        .select_from(Invoice)
        .where(
            Invoice.tenant_id == tenant_id,
            Invoice.recipient_user_id == user_id,
            Invoice.status.in_(("issued", "partially_paid")),
        )
    ) > 0


# --- Snapshots ---------------------------------------------------------------------------------

def _creditor_snapshot(db: Session, tenant_id: int, book: FinanceBook) -> dict:
    """Gläubiger (Organisation) aus den Organisationsangaben + QR-IBAN des Buchs."""
    org = db.scalar(select(TenantOrganizationDetails).where(TenantOrganizationDetails.tenant_id == tenant_id))
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == tenant_id)) or ""
    iban = (book.qr_iban or (org.iban if org else "") or "").replace(" ", "")
    if not iban:
        raise InvoiceError("Für dieses Buch ist keine QR-IBAN hinterlegt.", code="no_qr_iban")
    try:
        iban = qr_bill.normalize_iban(iban)
        iban_type = "qr_iban" if qr_bill.is_qr_iban(iban) else "iban"
    except qr_bill.QrBillError as exc:
        raise InvoiceError(str(exc), code="iban_invalid") from exc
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
) -> Invoice:
    book = _book(db, tenant_id, book_id)
    currency = (currency or book.currency or "CHF").upper()
    if currency != "CHF":
        # Release 1.18: nur CHF (Entscheid 5a). EUR ist vorbereitet, aber nicht freigegeben.
        raise InvoiceError("In dieser Version sind nur CHF-Rechnungen möglich.", code="currency_unsupported")

    recipient_user_id: int | None = None
    if recipient_user_public_id is not None:
        user = public_id_service.get_by_public_id(db, AppUser, recipient_user_public_id, tenant_id=tenant_id)
        if user is None:
            raise InvoiceError("Empfänger nicht gefunden.", code="recipient_not_found")
        recipient_user_id = user.id
        recipient_snapshot = _recipient_snapshot_for_user(db, tenant_id, user)
    elif third_party is not None:
        recipient_snapshot = _recipient_snapshot_for_third_party(third_party)
    else:
        raise InvoiceError("Empfänger (Person oder Adresse) fehlt.", code="recipient_missing")

    creditor_snapshot = _creditor_snapshot(db, tenant_id, book)
    event_internal = _resolve_event(db, tenant_id, event_public_id)

    invoice = Invoice(
        tenant_id=tenant_id,
        book_id=book_id,
        status="draft",
        recipient_user_id=recipient_user_id,
        recipient_snapshot=recipient_snapshot,
        creditor_snapshot=creditor_snapshot,
        currency=currency,
        total_rappen=0,
        paid_rappen=0,
        reference_type="NON",
        message=(message or None),
        event_id=event_internal,
        draft_issue_date=draft_issue_date,
        created_by=actor_user_id,
        updated_by=actor_user_id,
    )
    db.add(invoice)
    db.flush()
    _replace_lines(db, invoice, line_inputs, actor_user_id=actor_user_id)
    return invoice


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
) -> Invoice:
    if invoice.status != "draft":
        raise InvoiceError("Nur Entwürfe lassen sich ändern.", code="not_draft")
    if message is not None:
        invoice.message = message or None
    if set_draft_issue_date:
        invoice.draft_issue_date = draft_issue_date
    if clear_event:
        invoice.event_id = None
    elif event_public_id is not None:
        invoice.event_id = _resolve_event(db, invoice.tenant_id, event_public_id)
    if recipient_user_public_id is not None:
        user = public_id_service.get_by_public_id(db, AppUser, recipient_user_public_id, tenant_id=invoice.tenant_id)
        if user is None:
            raise InvoiceError("Empfänger nicht gefunden.", code="recipient_not_found")
        invoice.recipient_user_id = user.id
        invoice.recipient_snapshot = _recipient_snapshot_for_user(db, invoice.tenant_id, user)
    elif third_party is not None:
        invoice.recipient_user_id = None
        invoice.recipient_snapshot = _recipient_snapshot_for_third_party(third_party)
    if line_inputs is not None:
        _replace_lines(db, invoice, line_inputs, actor_user_id=actor_user_id)
    invoice.updated_by = actor_user_id
    db.flush()
    return invoice


def _replace_lines(db: Session, invoice: Invoice, line_inputs: list[dict], *, actor_user_id: int) -> None:
    if not line_inputs:
        raise InvoiceError("Mindestens eine Position nötig.", code="no_lines")
    if len(line_inputs) > 200:
        raise InvoiceError("Höchstens 200 Positionen.", code="too_many_lines")
    for existing in lines_of(db, invoice.id):
        db.delete(existing)
    db.flush()
    from app.services.invoice_math import invoice_total_rappen, line_amount_rappen

    amounts: list[int] = []
    for index, raw in enumerate(line_inputs, start=1):
        description = (raw.get("description") or "").strip()
        if not description:
            raise InvoiceError("Jede Position braucht eine Bezeichnung.", code="line_description")
        if len(description) > DESCRIPTION_MAX:
            raise InvoiceError("Positionsbezeichnung zu lang.", code="line_description_len")
        quantity_milli = int(round(float(raw.get("quantity", 1)) * 100))
        if quantity_milli <= 0:
            raise InvoiceError("Menge muss grösser als 0 sein.", code="line_quantity")
        unit_rappen = int(raw["unit_rappen"])
        amount_rappen = line_amount_rappen(quantity_milli, unit_rappen)
        income = _resolve_income_account(db, invoice.tenant_id, invoice.book_id, raw["income_account_id"])
        event_internal = _resolve_event(db, invoice.tenant_id, raw.get("event_id"))
        db.add(
            InvoiceLine(
                tenant_id=invoice.tenant_id,
                invoice_id=invoice.id,
                position=index,
                description=description,
                quantity=Decimal(quantity_milli) / Decimal(100),
                unit_rappen=unit_rappen,
                amount_rappen=amount_rappen,
                income_account_id=income.id,
                event_id=event_internal,
            )
        )
        amounts.append(amount_rappen)
    total = invoice_total_rappen(amounts)
    if total <= 0:
        raise InvoiceError("Der Rechnungsbetrag muss positiv sein.", code="total_not_positive")
    invoice.total_rappen = total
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
    # Rangfolge: ausdrücklich übergebenes Datum > im Entwurf geplantes Datum > heute.
    issue = issue_date or invoice.draft_issue_date or date.today()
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


def _book_issue(db: Session, invoice: Invoice, lines: list[InvoiceLine], *, actor_user_id: int) -> None:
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
        account = db.get(LedgerAccount, account_id)
        resolved.append(
            _ResolvedLine(
                account=account, debit_rappen=0, credit_rappen=amount,
                currency=invoice.currency, text=None, event_internal_id=invoice_event(invoice),
            )
        )
    entry = journal_service._write_entry(
        db, invoice.tenant_id, invoice.book_id, actor_user_id=actor_user_id,
        entry_date=invoice.issue_date, description=f"Rechnung {invoice.number}", source="invoice", resolved=resolved,
    )
    invoice.ledger_entry_id = entry.id


def invoice_event(invoice: Invoice) -> int | None:
    return invoice.event_id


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
    (die erste Buchung)."""
    invoice = lock_row(db, invoice)  # zwei gleichzeitige Zahlungen dürfen den offenen Betrag nicht doppelt nutzen
    if invoice.status not in ("issued", "partially_paid"):
        raise InvoiceError("Zahlungen nur für ausgestellte, offene Rechnungen.", code="not_payable")
    if amount_rappen <= 0:
        raise InvoiceError("Der Zahlbetrag muss positiv sein.", code="amount_not_positive")
    # Überzahlung im manuellen F4-Weg ablehnen (Überzahlung/Guthaben kommt mit dem Bankabgleich F6);
    # so bleibt der Debitoren-Saldo nie negativ.
    outstanding = invoice.total_rappen - _settled_rappen(db, invoice.id)
    if amount_rappen > outstanding:
        raise InvoiceError("Der Zahlbetrag ist grösser als der offene Betrag.", code="amount_exceeds_open")
    book = _book(db, invoice.tenant_id, invoice.book_id)
    account = public_id_service.get_by_public_id(db, FinanceAccount, finance_account_public_id, tenant_id=invoice.tenant_id)
    if account is None or account.book_id != invoice.book_id:
        raise InvoiceError("Geldkonto nicht gefunden (anderes Buch?).", code="finance_account_not_found")

    tx_ids, entry_id = _book_payment(
        db, invoice, account=account, amount_rappen=amount_rappen, paid_on=paid_on,
        double=(book.method == "double"), actor_user_id=actor_user_id,
    )
    payment = InvoicePayment(
        tenant_id=invoice.tenant_id, invoice_id=invoice.id, amount_rappen=amount_rappen, paid_on=paid_on,
        source=source, finance_transaction_id=(tx_ids[0] if tx_ids else None), ledger_entry_id=entry_id,
        auto=auto, note=note, created_by=actor_user_id,
    )
    db.add(payment)
    db.flush()
    _recompute_status(db, invoice)
    invoice.updated_by = actor_user_id
    db.flush()
    return payment, tx_ids


def _book_payment(
    db: Session, invoice: Invoice, *, account: FinanceAccount, amount_rappen: int, paid_on: date,
    double: bool, actor_user_id: int,
) -> tuple[list[int], int | None]:
    """Zahlung buchen. double: «Bank an Debitoren» (eine einfache Buchung, Kategorie receivables).
    cashbook: «Bank an Ertragskonto der Position(en)», über die Positionen aufgeteilt. Gibt die IDs
    ALLER dabei erzeugten ``FinanceTransaction`` zurück (im Kassenbuch eine je Ertragskonto)."""
    from app.models.entities import FinanceTransaction
    from app.services.invoice_math import allocate_rappen

    if double:
        receivables = _receivables_account(db, invoice.book_id)
        tx = FinanceTransaction(
            account_id=account.id, book_id=invoice.book_id, amount=_rappen_to_decimal(amount_rappen),
            description=f"Zahlung Rechnung {invoice.number}", transaction_date=paid_on,
            category_id=receivables.id, event_id=invoice.event_id,
        )
        db.add(tx)
        db.flush()
        return [tx.id], None

    # cashbook: Ertragskonten der Positionen gewichten und den Zahlbetrag aufteilen.
    lines = lines_of(db, invoice.id)
    by_income: dict[int, int] = {}
    order: list[int] = []
    for line in lines:
        if line.income_account_id not in by_income:
            order.append(line.income_account_id)
        by_income[line.income_account_id] = by_income.get(line.income_account_id, 0) + line.amount_rappen
    weights = [by_income[a] for a in order]
    parts = allocate_rappen(amount_rappen, weights)
    tx_ids: list[int] = []
    for account_id, part in zip(order, parts):
        if part == 0:
            continue
        tx = FinanceTransaction(
            account_id=account.id, book_id=invoice.book_id, amount=_rappen_to_decimal(part),
            description=f"Zahlung Rechnung {invoice.number}", transaction_date=paid_on,
            category_id=account_id, event_id=invoice.event_id,
        )
        db.add(tx)
        db.flush()
        tx_ids.append(tx.id)
    return tx_ids, None


def _settled_rappen(db: Session, invoice_id: int) -> int:
    return int(
        db.scalar(select(func.coalesce(func.sum(InvoicePayment.amount_rappen), 0)).where(InvoicePayment.invoice_id == invoice_id))
        or 0
    )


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
    if invoice.status in ("cancelled",):
        return
    invoice.status = status_for(invoice.total_rappen, settled, has_credit=_has_credit(db, invoice.id))


# --- Gutschrift / Storno -----------------------------------------------------------------------

def credit_invoice(
    db: Session, invoice: Invoice, *, actor_user_id: int, amount_rappen: int, reason: str, credit_date: date | None = None
) -> InvoicePayment:
    """Gutschrift (ganz oder teilweise). Bucht spiegelbildlich «Ertrag an Debitoren» (double).
    Zählt wie eine Zahlung zum beglichenen Betrag; voll beglichen + Gutschrift => Status 'credited'."""
    invoice = lock_row(db, invoice)
    if invoice.status not in ("issued", "partially_paid"):
        raise InvoiceError("Gutschrift nur für ausgestellte, offene Rechnungen.", code="not_creditable")
    if amount_rappen <= 0:
        raise InvoiceError("Der Gutschriftbetrag muss positiv sein.", code="amount_not_positive")
    outstanding = invoice.total_rappen - _settled_rappen(db, invoice.id)
    if amount_rappen > outstanding:
        raise InvoiceError("Die Gutschrift ist grösser als der offene Betrag.", code="credit_too_large")
    if not (reason or "").strip():
        raise InvoiceError("Für eine Gutschrift ist ein Grund nötig.", code="reason_required")
    when = credit_date or date.today()
    book = _book(db, invoice.tenant_id, invoice.book_id)
    entry_id: int | None = None
    if book.method == "double":
        entry_id = _book_credit(db, invoice, amount_rappen=amount_rappen, when=when, actor_user_id=actor_user_id)
    payment = InvoicePayment(
        tenant_id=invoice.tenant_id, invoice_id=invoice.id, amount_rappen=amount_rappen, paid_on=when,
        source="credit", ledger_entry_id=entry_id, note=reason.strip(), created_by=actor_user_id,
    )
    db.add(payment)
    db.flush()
    _recompute_status(db, invoice)
    invoice.updated_by = actor_user_id
    db.flush()
    return payment


def _book_credit(db: Session, invoice: Invoice, *, amount_rappen: int, when: date, actor_user_id: int) -> int:
    """«Ertrag an Debitoren» für den Gutschriftbetrag, über die Ertragskonten der Positionen verteilt."""
    from app.services.invoice_math import allocate_rappen

    receivables = _receivables_account(db, invoice.book_id)
    lines = lines_of(db, invoice.id)
    by_income: dict[int, int] = {}
    order: list[int] = []
    for line in lines:
        if line.income_account_id not in by_income:
            order.append(line.income_account_id)
        by_income[line.income_account_id] = by_income.get(line.income_account_id, 0) + line.amount_rappen
    parts = allocate_rappen(amount_rappen, [by_income[a] for a in order])
    resolved: list[_ResolvedLine] = []
    for account_id, part in zip(order, parts):
        if part == 0:
            continue
        resolved.append(
            _ResolvedLine(
                account=db.get(LedgerAccount, account_id), debit_rappen=part, credit_rappen=0,
                currency=invoice.currency, text=None, event_internal_id=invoice.event_id,
            )
        )
    resolved.append(
        _ResolvedLine(
            account=receivables, debit_rappen=0, credit_rappen=amount_rappen,
            currency=invoice.currency, text=None, event_internal_id=None,
        )
    )
    entry = journal_service._write_entry(
        db, invoice.tenant_id, invoice.book_id, actor_user_id=actor_user_id, entry_date=when,
        description=f"Gutschrift Rechnung {invoice.number}", source="reversal", resolved=resolved,
    )
    return entry.id


def cancel_invoice(db: Session, invoice: Invoice, *, actor_user_id: int, reason: str, cancel_date: date | None = None) -> Invoice:
    """Storno einer ausgestellten Rechnung ohne Zahlung. Bucht die Ausstellung spiegelbildlich zurück."""
    invoice = lock_row(db, invoice)
    if invoice.status not in ("issued",):
        raise InvoiceError("Storno nur für ausgestellte Rechnungen ohne Zahlung.", code="not_cancellable")
    if _settled_rappen(db, invoice.id) != 0:
        raise InvoiceError("Mit Zahlung ist nur eine Gutschrift möglich, kein Storno.", code="has_payment")
    if not (reason or "").strip():
        raise InvoiceError("Für ein Storno ist ein Grund nötig.", code="reason_required")
    when = cancel_date or date.today()
    book = _book(db, invoice.tenant_id, invoice.book_id)
    if book.method == "double" and invoice.ledger_entry_id is not None:
        _book_credit(db, invoice, amount_rappen=invoice.total_rappen, when=when, actor_user_id=actor_user_id)
    invoice.status = "cancelled"
    invoice.cancel_reason = reason.strip()
    invoice.updated_by = actor_user_id
    db.flush()
    return invoice


# --- Nachbuchen offener Rechnungen beim Einschalten der Buchhaltung ----------------------------

def backfill_open_receivables(db: Session, *, tenant_id: int, book_id: int, actor_user_id: int) -> int:
    """Bucht offene, bereits ausgestellte Rechnungen eines Buchs einmalig als «Debitoren an Ertrag»
    nach (idempotent: nur Rechnungen ohne ``ledger_entry_id``). Gibt die Anzahl zurück."""
    invoices = list(
        db.scalars(
            select(Invoice).where(
                Invoice.tenant_id == tenant_id,
                Invoice.book_id == book_id,
                Invoice.status.in_(("issued", "partially_paid")),
                Invoice.ledger_entry_id.is_(None),
            )
        )
    )
    count = 0
    for invoice in invoices:
        _book_issue(db, invoice, lines_of(db, invoice.id), actor_user_id=actor_user_id)
        count += 1
    if count:
        db.flush()
    return count
