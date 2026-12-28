"""Zahlungsaufträge mit pain.001-Export (Paket 9, 1.18), buch-fähig.

Lesen: ``finances.read`` + Feature ``finance``. Schreiben/Export: ``finances.manage`` + Feature
``finance``. Alle Abrufe laufen im aktiven Buch (``?book=``). Der Export erzeugt eine
``pain.001.001.09``-Datei zum Download, die der Nutzer **selbst** ins E-Banking hochlädt - hocX
sendet nichts an die Bank und spricht keinen externen Dienst an.

Die Datei enthält Empfängernamen und IBANs und muss zum Hochladen **unverschlüsselt** sein
(verschlüsselt wäre sie fürs E-Banking unbrauchbar - dieselbe bewusste Ausnahme wie ICS/Markdown,
SECURITY-RULES §4.4). Sie wird nur der Kasse (``finances.manage``) ausgeliefert und ohne Inhalt
protokolliert (``finance.pain001_exported`` mit Anzahl/Summe, keine Namen/Konten).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.schemas import payment_order as sch
from app.services import business_partner_service, finance_book_service, payment_order_service, public_id_service
from app.services.audit_service import AuditService
from app.models.entities import FinanceAccount, FinanceBook, PaymentOrder

router = APIRouter()
audit = AuditService()


def _resolve_book_id(db: Session, tenant_id: int, book: uuid.UUID | None, *, create: bool = False) -> int:
    try:
        return finance_book_service.resolve_book_id(db, tenant_id, book, create_default=create)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc


def _error(exc: payment_order_service.PaymentOrderError, status_code: int = 422) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


def _order_or_404(db: Session, user: CurrentUser, order_id: uuid.UUID) -> PaymentOrder:
    order = payment_order_service.get_order(db, user.current_tenant_id, order_id)
    if order is None:
        raise HTTPException(status_code=404, detail="Payment order not found")
    return order


def _line_read(line, supplier: dict | None = None, *, can_see_private: bool = True,
               credit_protected: bool = False) -> sch.PaymentOrderLineRead:
    # Zeile aus einer Lieferantenrechnung (1.19 GP6): gesperrt, Verweis auf die Rechnung; Adresse/IBAN einer
    # Privatperson nur mit Kontaktdaten-Recht + zweitem Faktor (Entscheid E2 b). Rückzahlung eines Guthabens (1.19 Ü3):
    # Adresse/IBAN des Zahlers wie auf der Rechnung geschützt (invoice_service.address_protected)
    hidden = bool(((supplier and supplier["protected"]) or credit_protected) and not can_see_private)
    return sch.PaymentOrderLineRead(
        id=line.public_id,
        position=line.position,
        creditor_name=line.creditor_name,
        creditor_street=None if hidden else line.creditor_street,
        creditor_building=None if hidden else line.creditor_building,
        creditor_postal_code="" if hidden else line.creditor_postal_code,
        creditor_town="" if hidden else line.creditor_town,
        creditor_country=line.creditor_country,
        creditor_iban="" if hidden else line.creditor_iban,
        supplier_invoice_id=supplier["public_id"] if supplier else None,
        supplier_invoice_number=supplier["number"] if supplier else None,
        address_hidden=hidden,
        supplier_discount_rappen=getattr(line, "supplier_discount_rappen", None),
        amount_rappen=line.amount_rappen,
        reference_type=line.reference_type,
        reference=line.reference,
        message=line.message,
    )


def _supplier_refs(db: Session, lines) -> dict[int, dict]:
    from app.models.supplier_invoice_entities import SupplierInvoice

    ids = [line.supplier_invoice_id for line in lines if line.supplier_invoice_id is not None]
    if not ids:
        return {}
    rows = db.execute(select(SupplierInvoice.id, SupplierInvoice.public_id, SupplierInvoice.number, SupplierInvoice.address_protected)
                      .where(SupplierInvoice.id.in_(ids))).all()
    return {r.id: {"public_id": r.public_id, "number": r.number, "protected": bool(r.address_protected)} for r in rows}


def _credit_protected(db: Session, lines) -> dict[int, bool]:
    """Rückzahlungszeilen eines Guthabens (1.19 Ü3): geschützt, wenn die Empfängeradresse der Herkunftsrechnung geschützt
    ist (Mitglied, Privatperson, eingetippte Adresse). Ohne auffindbare Rechnung vorsichtig geschützt."""
    from app.models.entities import FinanceCreditBalance, Invoice
    from app.services import invoice_service

    out: dict[int, bool] = {}
    for line in lines:
        if line.credit_balance_id is None:
            continue
        credit = db.get(FinanceCreditBalance, line.credit_balance_id)
        invoice = db.get(Invoice, credit.source_invoice_id) if credit is not None and credit.source_invoice_id else None
        out[line.id] = True if invoice is None else invoice_service.address_protected(invoice)
    return out


def _has_protected_lines(db: Session, order: PaymentOrder) -> bool:
    lines = payment_order_service.get_lines(db, order)
    return (any(ref["protected"] for ref in _supplier_refs(db, lines).values())
            or any(_credit_protected(db, lines).values()))


def _read(db: Session, order: PaymentOrder, user: CurrentUser | None = None) -> sch.PaymentOrderRead:
    lines = payment_order_service.get_lines(db, order)
    refs = _supplier_refs(db, lines)
    credit_refs = _credit_protected(db, lines)
    can_private = business_partner_service.can_see_private(user) if user is not None else False
    total = sum(line.amount_rappen for line in lines)
    account_public = (
        public_id_service.resolve_public_id(db, FinanceAccount, order.account_id)
        if order.account_id is not None else None
    )
    return sch.PaymentOrderRead(
        id=order.public_id,
        book_id=public_id_service.resolve_public_id(db, FinanceBook, order.book_id),
        title=order.title,
        debtor_name=order.debtor_name,
        debtor_iban=order.debtor_iban,
        account_id=account_public,
        execution_date=order.execution_date,
        currency=order.currency,
        status=order.status,
        exported_at=order.exported_at,
        total_rappen=total,
        line_count=len(lines),
        lines=[_line_read(line, refs.get(line.supplier_invoice_id), can_see_private=can_private,
                          credit_protected=credit_refs.get(line.id, False)) for line in lines],
    )


@router.get("/finance/payment-orders", response_model=sch.PaymentOrderListResponse)
def list_payment_orders(
    book: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.FINANCE, write=False)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    orders = payment_order_service.list_orders(db, user.current_tenant_id, book_id)
    items = []
    for order in orders:
        total, count = payment_order_service.order_totals(db, order)
        items.append(sch.PaymentOrderListItem(
            id=order.public_id, title=order.title, status=order.status,
            execution_date=order.execution_date, exported_at=order.exported_at,
            total_rappen=total, line_count=count,
        ))
    return sch.PaymentOrderListResponse(orders=items)


@router.get("/finance/payment-orders/{order_id}", response_model=sch.PaymentOrderRead)
def get_payment_order(order_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.FINANCE, write=False)
    order = _order_or_404(db, user, order_id)
    return _read(db, order, user)


@router.post("/finance/payment-orders", response_model=sch.PaymentOrderRead, status_code=201)
def create_payment_order(
    payload: sch.PaymentOrderCreate,
    book: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE)
    book_id = _resolve_book_id(db, user.current_tenant_id, book, create=True)
    try:
        order = payment_order_service.create_order(db, user.current_tenant_id, book_id, payload, actor_user_id=user.user_id)
        audit.log(db, action="finance.payment_order.created", actor=user, entity_type="payment_order",
                  entity_id=order.id, commit=False)
        db.commit()
    except payment_order_service.PaymentOrderError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail={"code": "db_error", "message": "Speichern fehlgeschlagen"}) from exc
    db.refresh(order)
    return _read(db, order, user)


@router.put("/finance/payment-orders/{order_id}", response_model=sch.PaymentOrderRead)
def update_payment_order(
    order_id: uuid.UUID, payload: sch.PaymentOrderUpdate,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE)
    order = _order_or_404(db, user, order_id)
    try:
        payment_order_service.update_order(db, order, payload, actor_user_id=user.user_id)
        db.commit()
    except payment_order_service.PaymentOrderError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail={"code": "db_error", "message": "Speichern fehlgeschlagen"}) from exc
    db.refresh(order)
    return _read(db, order, user)


def _require_not_executed(db: Session, order: PaymentOrder, confirmed: bool) -> None:
    """Heruntergeladener Auftrag mit Lieferantenrechnungen (1.19 GP6) oder Rückzahlungen eines Guthabens (1.19 Ü3): Löschen
    gibt die Rechnungen bzw. das Guthaben wieder frei - nur mit ausdrücklicher Bestätigung, dass die Datei nicht ausgeführt
    wurde (sonst Gefahr einer Doppelzahlung)."""
    if order.status == "exported" and not confirmed and payment_order_service.has_releasing_lines(db, order):
        raise HTTPException(status_code=409, detail={"code": "confirm_not_executed", "message": "Bestätigung nötig"})


@router.delete("/finance/payment-orders/{order_id}", status_code=204)
def delete_payment_order(
    order_id: uuid.UUID, confirm_not_executed: bool = Query(default=False),
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE)
    order = _order_or_404(db, user, order_id)
    _require_not_executed(db, order, confirm_not_executed)
    try:
        audit.log(db, action="finance.payment_order.deleted", actor=user, entity_type="payment_order",
                  entity_id=order.id, commit=False)
        payment_order_service.delete_order(db, order)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail={"code": "db_error", "message": "Löschen fehlgeschlagen"}) from exc
    return Response(status_code=204)


@router.post("/finance/payment-orders/{order_id}/lines", response_model=sch.PaymentOrderRead, status_code=201)
def add_payment_order_line(
    order_id: uuid.UUID, payload: sch.PaymentOrderLineWrite,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE)
    order = _order_or_404(db, user, order_id)
    try:
        payment_order_service.add_line(db, order, payload)
        db.commit()
    except payment_order_service.PaymentOrderError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail={"code": "db_error", "message": "Speichern fehlgeschlagen"}) from exc
    db.refresh(order)
    return _read(db, order, user)


@router.put("/finance/payment-orders/{order_id}/lines/{line_id}", response_model=sch.PaymentOrderRead)
def update_payment_order_line(
    order_id: uuid.UUID, line_id: uuid.UUID, payload: sch.PaymentOrderLineWrite,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE)
    order = _order_or_404(db, user, order_id)
    try:
        payment_order_service.update_line(db, order, line_id, payload)
        db.commit()
    except payment_order_service.PaymentOrderError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail={"code": "db_error", "message": "Speichern fehlgeschlagen"}) from exc
    db.refresh(order)
    return _read(db, order, user)


@router.delete("/finance/payment-orders/{order_id}/lines/{line_id}", response_model=sch.PaymentOrderRead)
def delete_payment_order_line(
    order_id: uuid.UUID, line_id: uuid.UUID, confirm_not_executed: bool = Query(default=False),
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE)
    order = _order_or_404(db, user, order_id)
    _require_not_executed(db, order, confirm_not_executed)
    try:
        payment_order_service.delete_line(db, order, line_id)
        db.commit()
    except payment_order_service.PaymentOrderError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail={"code": "db_error", "message": "Löschen fehlgeschlagen"}) from exc
    db.refresh(order)
    return _read(db, order, user)


@router.post("/finance/payment-orders/{order_id}/pain001")
def export_pain001(order_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """pain.001.001.09 des Auftrags erzeugen und zum Download liefern (kein externer Dienst).

    Nur die Kasse (``finances.manage``); unverschlüsselt (fürs E-Banking nötig, SECURITY-RULES §4.4),
    ohne Inhalt protokolliert."""
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE)
    order = _order_or_404(db, user, order_id)
    if _has_protected_lines(db, order):
        # Datei enthält Adresse/IBAN einer Privatperson als Lieferant (1.19 GP6, Entscheid E2 b)
        require_permission(user, P.PARTICIPANTS_CONTACT_DETAILS)
        if not user.mfa_verified:
            raise HTTPException(status_code=403, detail={"code": "contact_details_mfa_required", "message": "Kontaktdaten nur mit zweitem Faktor"})
    try:
        filename, xml = payment_order_service.build_export(db, order)
        total, count = payment_order_service.order_totals(db, order)
        audit.log(
            db, action="finance.pain001_exported", actor=user, entity_type="payment_order",
            entity_id=order.id, details={"lines": count, "total_rappen": total, "encrypted": False}, commit=False,
        )
        db.commit()
    except payment_order_service.PaymentOrderError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail={"code": "db_error", "message": "Export fehlgeschlagen"}) from exc
    return Response(
        content=xml, media_type="application/xml",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
