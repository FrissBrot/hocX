"""Zahlungsaufträge (pain.001-Export, Paket 9, 1.18).

Verwaltet ausgehende Zahlungsaufträge (``payment_order`` + ``payment_order_line``) und erzeugt daraus
die ``pain.001.001.09``-Datei (``pain001.py``), die der Nutzer selbst ins E-Banking hochlädt. hocX
löst keine Buchung aus und sendet nichts an die Bank.

Fachliche Prüfungen (IBAN-Prüfziffer CH/LI, QR-IBAN↔QRR, SCOR, Zeichensatz, Betrag) laufen über
``pain001``/``qr_bill`` und ergeben kuratierte ``PaymentOrderError`` (ValueError). Alle Zugriffe sind
mandanten- und buchgescoped; die RLS der Tabellen ist die eigentliche Grenze.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.entities import FinanceAccount, PaymentOrder, PaymentOrderLine
from app.services import pain001, public_id_service, qr_bill
from app.core.swiss_date import swiss_today


class PaymentOrderError(ValueError):
    """Kuratierter Fachfehler (ValueError → keine Fehlerprotokoll-Zeile)."""

    def __init__(self, message: str, *, code: str = "invalid") -> None:
        super().__init__(message)
        self.code = code


# --- Validierung einer Zeile --------------------------------------------------------------------

def validate_line_fields(
    *, creditor_iban: str, reference_type: str, reference: str | None, message: str | None
) -> None:
    """Prüft IBAN-Prüfziffer und Referenz/Typ-Konsistenz einer Zahlungszeile (vor dem Speichern).

    So scheitert eine falsche IBAN oder Referenz schon beim Erfassen, nicht erst beim Export.
    """
    try:
        iban = qr_bill.normalize_iban(creditor_iban)
    except qr_bill.QrBillError as exc:
        raise PaymentOrderError(str(exc), code="bad_iban") from exc
    is_qr = qr_bill.is_qr_iban(iban)
    ref = (reference or "").replace(" ", "")
    if reference_type == "QRR":
        if not is_qr:
            raise PaymentOrderError("QRR-Referenz nur mit einer QR-IBAN.", code="qrr_needs_qr_iban")
        if not qr_bill.validate_qrr(ref):
            raise PaymentOrderError("QRR-Referenz ist ungültig (Mod-10).", code="bad_qrr")
    elif reference_type == "SCOR":
        if is_qr:
            raise PaymentOrderError("Mit einer QR-IBAN ist QRR zu verwenden.", code="qr_iban_needs_qrr")
        if not qr_bill.validate_scor(ref):
            raise PaymentOrderError("SCOR-Referenz (ISO 11649) ist ungültig.", code="bad_scor")
    elif reference_type == "NON":
        if is_qr:
            raise PaymentOrderError("Eine QR-IBAN verlangt eine QRR-Referenz.", code="qr_iban_needs_qrr")
        if ref:
            raise PaymentOrderError("Referenztyp «ohne» darf keine Referenz tragen.", code="non_has_reference")
    else:
        raise PaymentOrderError("Referenztyp muss QRR, SCOR oder NON sein.", code="bad_reference_type")


def _apply_line(line: PaymentOrderLine, payload, tenant_id: int, order_id: int, position: int) -> None:
    validate_line_fields(
        creditor_iban=payload.creditor_iban,
        reference_type=payload.reference_type,
        reference=payload.reference,
        message=payload.message,
    )
    line.tenant_id = tenant_id
    line.order_id = order_id
    line.position = position
    line.creditor_name = payload.creditor_name
    line.creditor_street = payload.creditor_street or None
    line.creditor_building = payload.creditor_building or None
    line.creditor_postal_code = payload.creditor_postal_code
    line.creditor_town = payload.creditor_town
    line.creditor_country = (payload.creditor_country or "CH").upper()
    line.creditor_iban = qr_bill.normalize_iban(payload.creditor_iban)
    line.amount_rappen = payload.amount_rappen
    line.reference_type = payload.reference_type
    line.reference = ((payload.reference or "").replace(" ", "") or None) if payload.reference_type != "NON" else None
    # Mitteilung nur beim Typ NON speichern; bei QRR/SCOR trägt das Format die strukturierte Referenz
    # (eine Mitteilung würde beim Export nicht ausgegeben - nicht stumm mitschleppen).
    line.message = (payload.message or None) if payload.reference_type == "NON" else None


# --- Auftrag-CRUD -------------------------------------------------------------------------------

def list_orders(db: Session, tenant_id: int, book_id: int) -> list[PaymentOrder]:
    if not book_id:
        return []
    return list(
        db.scalars(
            select(PaymentOrder)
            .where(PaymentOrder.tenant_id == tenant_id, PaymentOrder.book_id == book_id)
            .order_by(PaymentOrder.id.desc())
        )
    )


def get_order(db: Session, tenant_id: int, public_id: uuid.UUID) -> PaymentOrder | None:
    return public_id_service.get_by_public_id(db, PaymentOrder, public_id, tenant_id=tenant_id)


def get_lines(db: Session, order: PaymentOrder) -> list[PaymentOrderLine]:
    return list(
        db.scalars(
            select(PaymentOrderLine)
            .where(PaymentOrderLine.order_id == order.id)
            .order_by(PaymentOrderLine.position)
        )
    )


def order_totals(db: Session, order: PaymentOrder) -> tuple[int, int]:
    """(Gesamtbetrag in Rappen, Anzahl Zeilen)."""
    row = db.execute(
        select(func.coalesce(func.sum(PaymentOrderLine.amount_rappen), 0), func.count())
        .where(PaymentOrderLine.order_id == order.id)
    ).one()
    return int(row[0]), int(row[1])


def _resolve_account_id(db: Session, tenant_id: int, book_id: int, account_public: uuid.UUID | None) -> int | None:
    if account_public is None:
        return None
    account = public_id_service.get_by_public_id(db, FinanceAccount, account_public, tenant_id=tenant_id)
    if account is None or account.book_id != book_id:
        raise PaymentOrderError("Geldkonto nicht gefunden.", code="account_not_found")
    return account.id


def _validate_debtor_iban(raw: str) -> str:
    try:
        iban = qr_bill.normalize_iban(raw)
    except qr_bill.QrBillError as exc:
        raise PaymentOrderError(str(exc), code="bad_debtor_iban") from exc
    # Von einer QR-IBAN kann man nicht belasten (sie wäre fürs E-Banking kein gültiges Debitorkonto).
    if qr_bill.is_qr_iban(iban):
        raise PaymentOrderError("Das Vereinskonto (Debitor) darf keine QR-IBAN sein.", code="debtor_qr_iban")
    return iban


def create_order(db: Session, tenant_id: int, book_id: int, payload, *, actor_user_id: int | None) -> PaymentOrder:
    debtor_iban = _validate_debtor_iban(payload.debtor_iban)
    account_id = _resolve_account_id(db, tenant_id, book_id, payload.account_id)
    order = PaymentOrder(
        tenant_id=tenant_id,
        book_id=book_id,
        title=payload.title,
        account_id=account_id,
        debtor_name=payload.debtor_name,
        debtor_iban=debtor_iban,
        currency="CHF",
        execution_date=payload.execution_date,
        status="draft",
        created_by=actor_user_id,
        updated_by=actor_user_id,
    )
    db.add(order)
    db.flush()
    for index, line_payload in enumerate(payload.lines, start=1):
        line = PaymentOrderLine()
        _apply_line(line, line_payload, tenant_id, order.id, index)
        db.add(line)
    db.flush()
    return order


def update_order(db: Session, order: PaymentOrder, payload, *, actor_user_id: int | None) -> PaymentOrder:
    debtor_iban = _validate_debtor_iban(payload.debtor_iban)
    order.account_id = _resolve_account_id(db, order.tenant_id, order.book_id, payload.account_id)
    order.title = payload.title
    order.debtor_name = payload.debtor_name
    order.debtor_iban = debtor_iban
    order.execution_date = payload.execution_date
    order.updated_by = actor_user_id
    db.flush()
    return order


def delete_order(db: Session, order: PaymentOrder) -> None:
    _reopen_credits(db, get_lines(db, order))
    db.delete(order)
    db.flush()


# --- Zeilen -------------------------------------------------------------------------------------

def add_line(db: Session, order: PaymentOrder, payload) -> PaymentOrderLine:
    _, count = order_totals(db, order)
    if count >= 500:
        raise PaymentOrderError("Ein Zahlungsauftrag fasst höchstens 500 Zeilen.", code="too_many_lines")
    next_pos = (db.scalar(
        select(func.coalesce(func.max(PaymentOrderLine.position), 0)).where(PaymentOrderLine.order_id == order.id)
    ) or 0) + 1
    line = PaymentOrderLine()
    _apply_line(line, payload, order.tenant_id, order.id, next_pos)
    db.add(line)
    db.flush()
    return line


def _line_or_error(db: Session, order: PaymentOrder, line_public: uuid.UUID) -> PaymentOrderLine:
    line = public_id_service.get_by_public_id(db, PaymentOrderLine, line_public, tenant_id=order.tenant_id)
    if line is None or line.order_id != order.id:
        raise PaymentOrderError("Zeile nicht gefunden.", code="line_not_found")
    return line


def update_line(db: Session, order: PaymentOrder, line_public: uuid.UUID, payload) -> PaymentOrderLine:
    line = _line_or_error(db, order, line_public)
    if line.supplier_invoice_id is not None:
        # Zeile aus einer Lieferantenrechnung (1.19 GP6): Empfänger, IBAN, Betrag gesperrt - nur löschen
        raise PaymentOrderError("Die Zeile stammt aus einer Lieferantenrechnung und ist gesperrt.", code="supplier_line_locked")
    if line.credit_balance_id is not None:
        # Rückzahlung eines Guthabens (1.19 Ü3): Empfänger, IBAN, Betrag aus Kontoauszug/Rechnung gesperrt - nur löschen
        raise PaymentOrderError("Die Zeile ist eine Rückzahlung eines Guthabens und ist gesperrt.", code="credit_line_locked")
    _apply_line(line, payload, order.tenant_id, order.id, line.position)
    db.flush()
    return line


def delete_line(db: Session, order: PaymentOrder, line_public: uuid.UUID) -> None:
    line = _line_or_error(db, order, line_public)
    _reopen_credits(db, [line])
    db.delete(line)
    db.flush()


def _reopen_credits(db: Session, lines: list[PaymentOrderLine]) -> None:
    """Rückzahlungszeile entfernt (1.19 Ü3): das Guthaben ist wieder offen (nie still «Rückzahlung vorgesehen» ohne Zeile)."""
    from app.models.entities import FinanceCreditBalance

    ids = [line.credit_balance_id for line in lines if line.credit_balance_id is not None]
    for credit in db.scalars(select(FinanceCreditBalance).where(FinanceCreditBalance.id.in_(ids or [0])).with_for_update()):
        if credit.status == "refund_pending":
            credit.status = "open"
            credit.payment_order_line_id = None
    db.flush()


# --- pain.001-Export ----------------------------------------------------------------------------

def _safe_id(prefix: str, order_id: int) -> str:
    ts = datetime.now().astimezone().strftime("%Y%m%d%H%M%S")
    return f"{prefix}{order_id}-{ts}"[:35]


def build_export(db: Session, order: PaymentOrder, *, mark_exported: bool = True) -> tuple[str, bytes]:
    """Baut die pain.001-Datei des Auftrags und gibt (Dateiname, XML-Bytes) zurück.

    Jede Regelverletzung ist eine ``PaymentOrderError`` (die Route antwortet 422). Markiert den
    Auftrag optional als ``exported`` (bleibt wiederverwendbar).
    """
    if mark_exported:
        from app.documents.locking import lock_row

        order = lock_row(db, order)  # gleichzeitig eingefügte Rückzahlungszeile (1.19 Ü3) landet nie neben der Datei
    lines = get_lines(db, order)
    if not lines:
        raise PaymentOrderError("Zahlungsauftrag ohne Zeilen.", code="empty")
    from app.services import supplier_invoice_service

    stale = supplier_invoice_service.stale_order_lines(db, order)
    if stale:
        # Lieferantenrechnung inzwischen (teil)bezahlt oder storniert: nie mehr als offen überweisen (1.19 GP6)
        raise PaymentOrderError("Eine Lieferantenrechnung im Auftrag ist nicht mehr offen.", code="supplier_line_stale")
    pain_lines = tuple(
        pain001.Pain001Line(
            end_to_end_id=f"PO{order.id}L{line.position}"[:35],
            creditor=pain001.Pain001Address(
                name=line.creditor_name,
                street=line.creditor_street or "",
                building_number=line.creditor_building or "",
                postal_code=line.creditor_postal_code,
                town=line.creditor_town,
                country=line.creditor_country or "CH",
            ),
            creditor_iban=line.creditor_iban,
            amount_rappen=line.amount_rappen,
            reference_type=line.reference_type,
            reference=line.reference or "",
            message=line.message or "",
        )
        for line in lines
    )
    pain_order = pain001.Pain001Order(
        message_id=_safe_id("MSGPO", order.id),
        payment_info_id=_safe_id("PMTPO", order.id),
        initiating_party=order.debtor_name,
        debtor_name=order.debtor_name,
        debtor_iban=order.debtor_iban,
        requested_execution_date=order.execution_date or swiss_today(),
        lines=pain_lines,
        currency="CHF",
    )
    try:
        xml = pain001.build_pain001_xml(pain_order)
    except pain001.Pain001Error as exc:
        raise PaymentOrderError(str(exc), code="pain001_invalid") from exc
    if mark_exported:
        order.status = "exported"
        order.exported_at = datetime.now().astimezone()
        db.flush()
    filename = f"pain001-{order.public_id}.xml"
    return filename, xml


def has_releasing_lines(db: Session, order: PaymentOrder) -> bool:
    """Zeilen, deren Löschen etwas wieder zur Zahlung freigibt: Lieferantenrechnungen (1.19 GP6) und Rückzahlungen eines
    Guthabens (1.19 Ü3, das Guthaben wird wieder offen)."""
    return db.scalar(
        select(func.count()).select_from(PaymentOrderLine).where(
            PaymentOrderLine.order_id == order.id,
            (PaymentOrderLine.supplier_invoice_id.is_not(None)) | (PaymentOrderLine.credit_balance_id.is_not(None)))
    ) > 0
