"""Lieferantenrechnungen (Kreditoren, 1.19 GP6), buch-fähig.

Lesen: ``finances.read`` + Features ``finance`` und ``business_partners``. Schreiben: ``finances.manage`` + beide Features
(Schalter an); einen Lieferanten wählen verlangt zusätzlich ``partners.read``. Der Vier-Augen-Schalter je Buch braucht
``settings.manage``. Alle Abrufe laufen im aktiven Buch (``?book=``) bzw. auf IDs im eigenen Mandanten (fremd = 404).

Privatpersonen als Lieferant (Entscheid E2 b): Adresse und IBAN des Schnappschusses nur mit
``participants.contact_details`` und zweitem Faktor; ohne das bleiben die Felder leer (``address_hidden``) und die
Übernahme in einen Zahlungsauftrag ist gesperrt. Firmen brauchen das Recht nicht.

Die Texterkennung (``/scan``) läuft lokal im abgeschotteten Kindprozess (``finance_receipt_ocr``), ohne externe KI, und
speichert nichts.
"""

from __future__ import annotations

import uuid
from datetime import date
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.db import get_db
from app.core.features_generated import F
from app.core.offload import run_coroutine_in_thread
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.core.swiss_date import swiss_date
from app.models.entities import Event, FinanceBook, FinanceReceipt, LedgerAccount
from app.models.partner_entities import BusinessPartner
from app.models.project_entities import Project
from app.models.supplier_invoice_entities import SupplierInvoice
from app.schemas import supplier_invoice as sch
from app.schemas.base import MAX_QUERY_OFFSET
from app.schemas.finance import FinanceReceiptRead, FinanceReceiptRejected, FinanceReceiptUploadResult
from app.schemas.payment_order import PaymentOrderCreate
from app.services import (
    business_partner_service,
    finance_book_service,
    finance_confirm,
    finance_receipt_ocr,
    finance_receipt_service as receipts,
    payment_order_service,
    public_id_service,
    supplier_invoice_extract,
)
from app.services import supplier_invoice_service as svc
from app.services.audit_service import AuditService
from app.services.upload_pipeline import MAX_UPLOAD_BYTES, _CONTROL_CHARS, stage_upload_to_disk

router = APIRouter()
audit = AuditService()


def _swiss_today() -> date:
    from app.core.swiss_date import swiss_today

    return swiss_today()


# ── Rechte ───────────────────────────────────────────────────────────────────────────────────


def _require_read(user: CurrentUser) -> None:
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.FINANCE, write=False)
    require_feature(user, F.BUSINESS_PARTNERS, write=False)


def _require_write(user: CurrentUser) -> None:
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE)
    require_feature(user, F.BUSINESS_PARTNERS)


def _can_see_private(user: CurrentUser) -> bool:
    return business_partner_service.can_see_private(user)


def _resolve_book_id(db: Session, tenant_id: int, book: uuid.UUID | None, *, create: bool = False) -> int:
    try:
        return finance_book_service.resolve_book_id(db, tenant_id, book, create_default=create)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc


def _error(exc: svc.SupplierInvoiceError, status_code: int = 409) -> HTTPException:
    detail: dict = {"code": exc.code, "message": str(exc)}
    if exc.params:
        detail["params"] = exc.params
    return HTTPException(status_code=status_code, detail=detail)


def _db_error(exc: Exception) -> HTTPException:
    text = str(getattr(exc, "orig", exc))
    if "HX001" in text or "fiscal_year_closed" in text:
        return HTTPException(status_code=409, detail={"code": "fiscal_year_closed", "message": "Geschäftsjahr geschlossen"})
    if "HX015" in text or "vat_period_settled" in text:  # Trigger hocx_vat_settled_guard (2230)
        return HTTPException(status_code=409, detail={"code": "vat_period_settled", "message": "MWST-Periode abgerechnet"})
    if "uq_supplier_invoice_duplicate" in text:
        return HTTPException(status_code=409, detail={"code": "duplicate", "message": "Rechnung schon erfasst"})
    if "immutable" in text:
        return HTTPException(status_code=409, detail={"code": "immutable", "message": "Rechnung ist unveränderlich"})
    return HTTPException(status_code=409, detail={"code": "conflict", "message": "Konflikt"})


def _invoice_or_404(db: Session, user: CurrentUser, invoice_id: uuid.UUID) -> SupplierInvoice:
    invoice = svc.get(db, user.current_tenant_id, invoice_id)
    if invoice is None:
        raise HTTPException(status_code=404, detail="Supplier invoice not found")
    return invoice


def _audit(db: Session, user: CurrentUser, action: str, invoice: SupplierInvoice, details: dict | None = None) -> None:
    # Nur IDs und Beträge, keine Namen/Konten (Stil finance_invoice.*)
    audit.log(db, action=f"finance_supplier_invoice.{action}", actor=user, entity_type="supplier_invoice",
              entity_id=invoice.id, details={"total_rappen": int(invoice.total_rappen), **(details or {})}, commit=False)


# ── Lesemodell ───────────────────────────────────────────────────────────────────────────────


def _partner_public(db: Session, invoice: SupplierInvoice) -> uuid.UUID:
    return db.scalar(select(BusinessPartner.public_id).where(
        BusinessPartner.tenant_id == invoice.tenant_id, BusinessPartner.id == invoice.partner_id))


def _account_label(account: LedgerAccount | None) -> str | None:
    if account is None:
        return None
    name = account.name or account.template_key or ""
    return f"{account.number} {name}".strip() if account.number else name


def _read(db: Session, user: CurrentUser, invoice: SupplierInvoice, *, with_details: bool = True) -> sch.SupplierInvoiceRead:
    book = db.get(FinanceBook, invoice.book_id)
    visible = not invoice.address_protected or _can_see_private(user)
    partner = db.scalar(select(BusinessPartner).where(BusinessPartner.tenant_id == invoice.tenant_id, BusinessPartner.id == invoice.partner_id))
    order_ref = svc.order_line_of(db, invoice.id)
    receipt_count = int(db.scalar(select(func.count()).select_from(FinanceReceipt).where(FinanceReceipt.supplier_invoice_id == invoice.id)) or 0)
    lines: list[sch.SupplierInvoiceLineRead] = []
    payments: list[sch.SupplierInvoicePaymentRead] = []
    if with_details:
        for line in svc.lines_of(db, invoice.id):
            account = db.get(LedgerAccount, line.expense_account_id)
            lines.append(sch.SupplierInvoiceLineRead(
                id=line.public_id, position=line.position, description=line.description, amount_rappen=line.amount_rappen,
                net_rappen=line.net_rappen, vat_rappen=line.vat_rappen, vat_code=line.vat_code, vat_rate_bp=line.vat_rate_bp,
                expense_account_id=account.public_id if account else None, expense_account_label=_account_label(account),
                event_id=public_id_service.resolve_public_id(db, Event, line.event_id) if line.event_id else None,
                project_id=public_id_service.resolve_public_id(db, Project, line.project_id) if line.project_id else None,
            ))
        all_payments = svc.payments_of(db, invoice.id)
        reversed_ids = {p.reversed_payment_id for p in all_payments if p.reversed_payment_id}
        payments = [
            sch.SupplierInvoicePaymentRead(
                id=p.public_id, kind=p.kind, vat_rappen=sum(int(g["vat_rappen"]) for g in (p.vat_breakdown or [])),
                amount_rappen=p.amount_rappen, paid_on=p.paid_on, source=p.source,
                reversed=p.id in reversed_ids, is_reversal=p.reversed_payment_id is not None, note=p.note, created_at=p.created_at,
            )
            for p in all_payments
        ]
    four_eyes = bool(book and book.supplier_four_eyes)
    needs_approval = four_eyes and invoice.approved_at is None and invoice.status in ("open", "partially_paid")
    differs = bool(visible and partner is not None and partner.iban and invoice.creditor_iban and partner.iban != invoice.creditor_iban)
    vat_date = svc.vat_date_preview(db, invoice)
    return sch.SupplierInvoiceRead(
        id=invoice.public_id, book_id=book.public_id, number=invoice.number, status=invoice.status,
        partner_id=partner.public_id if partner else _partner_public(db, invoice),
        partner_name=invoice.creditor_name, supplier_reference=invoice.supplier_reference,
        invoice_date=invoice.invoice_date, due_date=invoice.due_date, currency=invoice.currency,
        vat_date=vat_date, vat_date_shifted=svc.vat_shifted(invoice, vat_date),
        total_rappen=invoice.total_rappen, net_rappen=invoice.net_rappen, vat_rappen=invoice.vat_rappen,
        paid_rappen=invoice.paid_rappen, open_rappen=svc.open_rappen(invoice) if invoice.status != "draft" else invoice.total_rappen,
        vat_breakdown=invoice.vat_breakdown,
        address_hidden=not visible, address_protected=invoice.address_protected,
        creditor_name=invoice.creditor_name,
        creditor_street=invoice.creditor_street if visible else None,
        creditor_building=invoice.creditor_building if visible else None,
        creditor_postal_code=invoice.creditor_postal_code if visible else None,
        creditor_town=invoice.creditor_town if visible else None,
        creditor_country=invoice.creditor_country if visible else None,
        creditor_iban=invoice.creditor_iban if visible else None,
        partner_iban_differs=differs,
        reference_type=invoice.reference_type, reference=invoice.reference, message=invoice.message, note=invoice.note,
        vat_declared=invoice.vat_declared, discount_bp=invoice.discount_bp, discount_until=invoice.discount_until,
        skonto_today_rappen=svc.skonto_for(invoice, _swiss_today()),
        discount_total_rappen=_kind_sum(db, invoice.id, "discount"), write_off_rappen=_kind_sum(db, invoice.id, "write_off"),
        approved=invoice.approved_at is not None, needs_approval=needs_approval,
        can_approve=needs_approval and user.can(P.FINANCES_MANAGE) and user.user_id not in (
            {invoice.captured_by, invoice.created_by, invoice.updated_by} | svc.draft_editors(db, invoice)),
        captured_at=invoice.captured_at, approved_at=invoice.approved_at, cancelled_on=invoice.cancelled_on,
        cancel_reason=invoice.cancel_reason,
        payment_order=(sch.SupplierInvoiceOrderRef(id=order_ref[1].public_id, title=order_ref[1].title, status=order_ref[1].status)
                       if order_ref else None),
        receipt_count=receipt_count, lock_version=invoice.lock_version,
        duplicate_of=(lambda d: {"id": str(d.public_id), "number": d.number,
                                 "captured_on": swiss_date(d.captured_at).isoformat() if d.captured_at else None} if d else None)(
            svc.find_duplicate(db, invoice))
        if invoice.status == "draft" else None,
        lines=lines, payments=payments,
    )


def _kind_sum(db: Session, invoice_id: int, kind: str) -> int:
    return sum(int(p.amount_rappen) for p in svc.payments_of(db, invoice_id) if p.kind == kind)


def _audit_address_view(db: Session, user: CurrentUser, invoice: SupplierInvoice) -> None:
    """Ansehen einer geschützten Lieferanten-Adresse protokollieren (wie business_partner.address_viewed, ohne Werte)."""
    if not invoice.address_protected or not _can_see_private(user):
        return
    partner = db.scalar(select(BusinessPartner).where(BusinessPartner.tenant_id == invoice.tenant_id, BusinessPartner.id == invoice.partner_id))
    if partner is not None:
        business_partner_service.audit_view(db, viewer=user, partner=partner)


# ── Liste / Kacheln ──────────────────────────────────────────────────────────────────────────

_FILTERS = {
    "open": ("open", "partially_paid"),
    "paid": ("paid",),
    "draft": ("draft",),
    "cancelled": ("cancelled",),
    "all": None,
}


@router.get("/finance/supplier-invoices", response_model=sch.SupplierInvoiceListResponse)
def list_supplier_invoices(
    book: uuid.UUID | None = Query(default=None),
    filter: str = Query(default="open", pattern="^(open|in_order|paid|draft|cancelled|all|to_approve)$"),
    partner: uuid.UUID | None = Query(default=None),
    q: str | None = Query(default=None, max_length=100),
    limit: int = Query(default=200, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=MAX_QUERY_OFFSET),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    _require_read(user)
    tenant_id = user.current_tenant_id
    book_id = _resolve_book_id(db, tenant_id, book)
    from app.models.entities import PaymentOrderLine

    query = select(SupplierInvoice).where(SupplierInvoice.tenant_id == tenant_id, SupplierInvoice.book_id == book_id)
    in_order = select(PaymentOrderLine.supplier_invoice_id).where(PaymentOrderLine.supplier_invoice_id.is_not(None))
    if filter == "in_order":
        query = query.where(SupplierInvoice.id.in_(in_order), SupplierInvoice.status.in_(("open", "partially_paid")))
    elif filter == "to_approve":
        query = query.where(SupplierInvoice.status.in_(("open", "partially_paid")), SupplierInvoice.approved_at.is_(None))
    elif _FILTERS.get(filter):
        query = query.where(SupplierInvoice.status.in_(_FILTERS[filter]))
    if partner is not None:
        partner_id = public_id_service.resolve_internal_id(db, BusinessPartner, partner, tenant_id=tenant_id)
        query = query.where(SupplierInvoice.partner_id == (partner_id or 0))
    if q:
        like = f"%{q.strip()}%"
        query = query.where(or_(SupplierInvoice.creditor_name.ilike(like), SupplierInvoice.supplier_reference.ilike(like),
                                SupplierInvoice.number.ilike(like)))
    total = int(db.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = list(db.scalars(query.order_by(SupplierInvoice.due_date.asc().nulls_last(), SupplierInvoice.id.desc()).limit(limit).offset(offset)))
    ids = [r.id for r in rows]
    ordered = set(db.scalars(in_order.where(PaymentOrderLine.supplier_invoice_id.in_(ids or [0]))))
    counts = dict(db.execute(
        select(FinanceReceipt.supplier_invoice_id, func.count()).where(FinanceReceipt.supplier_invoice_id.in_(ids or [0]))
        .group_by(FinanceReceipt.supplier_invoice_id)).all())
    partners = dict(db.execute(select(BusinessPartner.id, BusinessPartner.public_id).where(
        BusinessPartner.tenant_id == tenant_id, BusinessPartner.id.in_({r.partner_id for r in rows} or {0}))).all())
    items = [
        sch.SupplierInvoiceListItem(
            id=r.public_id, number=r.number, status=r.status, partner_id=partners[r.partner_id], partner_name=r.creditor_name,
            supplier_reference=r.supplier_reference, invoice_date=r.invoice_date, due_date=r.due_date, total_rappen=r.total_rappen,
            open_rappen=svc.open_rappen(r) if r.status != "draft" else r.total_rappen, approved=r.approved_at is not None,
            in_payment_order=r.id in ordered, receipt_count=int(counts.get(r.id, 0)),
        )
        for r in rows
    ]
    s = svc.summary(db, tenant_id, book_id, _swiss_today())
    book_row = db.get(FinanceBook, book_id)
    return sch.SupplierInvoiceListResponse(
        items=items, summary=sch.SupplierInvoiceSummary(**s.__dict__), four_eyes=bool(book_row.supplier_four_eyes), total=total,
        filter_counts=_filter_counts(db, tenant_id, book_id, in_order),
    )


def _filter_counts(db: Session, tenant_id: int, book_id: int, in_order) -> dict[str, int]:
    """Anzahl je Reiter (1.19 Design «Offene Posten»): im Buch, ohne Suche; «Offen» enthält auch Rechnungen im Auftrag."""
    by_status = dict(db.execute(
        select(SupplierInvoice.status, func.count()).where(SupplierInvoice.tenant_id == tenant_id, SupplierInvoice.book_id == book_id)
        .group_by(SupplierInvoice.status)).all())
    ordered = int(db.scalar(select(func.count()).select_from(SupplierInvoice).where(
        SupplierInvoice.tenant_id == tenant_id, SupplierInvoice.book_id == book_id,
        SupplierInvoice.id.in_(in_order), SupplierInvoice.status.in_(("open", "partially_paid")))) or 0)
    counts = {key: sum(int(by_status.get(code, 0)) for code in codes) for key, codes in _FILTERS.items() if codes}
    counts["all"] = sum(int(v) for v in by_status.values())
    counts["in_order"] = ordered
    return counts


@router.get("/finance/supplier-invoices/settings", response_model=sch.SupplierInvoiceSettingsRead)
def get_settings(book: uuid.UUID | None = Query(default=None), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from app.services import invoice_vat_service

    _require_read(user)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    row = db.get(FinanceBook, book_id)
    rates = invoice_vat_service.current_rates(db, book_id, _swiss_today()) if row.vat_enabled else []
    from app.services import fiscal_year_service

    return sch.SupplierInvoiceSettingsRead(
        four_eyes=bool(row.supplier_four_eyes), vat_enabled=bool(row.vat_enabled), method=row.method,
        vat_rates=[sch.SupplierVatRate(code=r.code, label=r.label, rate_bp=r.rate_bp) for r in rates],
        locked_until=fiscal_year_service.locked_until(db, book_id),
    )


@router.put("/finance/supplier-invoices/settings", response_model=sch.SupplierInvoiceSettings)
def put_settings(
    payload: sch.SupplierInvoiceSettings, book: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Vier-Augen je Buch ein-/ausschalten (Organisations-Einstellung: ``settings.manage``)."""
    _require_write(user)
    require_permission(user, P.SETTINGS_MANAGE)
    finance_confirm.require_confirmation(user, "finance.supplier_four_eyes")
    book_id = _resolve_book_id(db, user.current_tenant_id, book, create=True)
    row = db.get(FinanceBook, book_id)
    before = bool(row.supplier_four_eyes)
    row.supplier_four_eyes = payload.four_eyes
    row.updated_by = user.user_id
    if before != payload.four_eyes:
        audit.log(db, action="finance_supplier_invoice.four_eyes_changed", actor=user, entity_type="finance_book",
                  entity_id=book_id, details={"four_eyes": payload.four_eyes}, commit=False)
    db.commit()
    return sch.SupplierInvoiceSettings(four_eyes=row.supplier_four_eyes)


# ── Texterkennung ────────────────────────────────────────────────────────────────────────────


def _supplier_by_iban(db: Session, user: CurrentUser, iban: str | None) -> BusinessPartner | None:
    """Lieferant «erkannt über IBAN»: nur mit Partner-Leserecht, nur eindeutig und mit Rolle Lieferant/Kreditor."""
    if not user.can(P.PARTNERS_READ):
        return None
    partner = svc.partner_by_iban(db, user.current_tenant_id, iban)
    if partner is None or (partner.kind == "person" and not _can_see_private(user)):
        return None  # IBAN einer Privatperson nie ohne Kontaktdaten-Recht zuordnen (kein Orakel)
    roles = business_partner_service.roles_of(db, [partner.id]).get(partner.id, [])
    return partner if set(roles) & set(svc.SUPPLIER_ROLES) else None


@router.post("/finance/supplier-invoices/scan", response_model=sch.SupplierInvoiceScanResult)
async def scan_supplier_invoice(file: UploadFile = File(...), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Beleg **lokal** auslesen und Felder vorschlagen (QR-Zahlteil: IBAN, Referenz, Betrag; Rechnungsnummer, Daten).
    Nichts wird gespeichert; Vorschläge übernimmt erst die Person. Lieferant über die IBAN nur bei eindeutigem Treffer."""
    _require_write(user)
    enforce_rate_limit(f"finance-receipt-ocr:{user.user_id}", limit=30, period_seconds=60)
    name = _CONTROL_CHARS.sub("", file.filename or "").strip() or "beleg"
    staging_dir = Path(settings.upload_root) / "_staging" / "receipts"
    path = await stage_upload_to_disk(file, target_dir=staging_dir, max_bytes=MAX_UPLOAD_BYTES, suffix=Path(name).suffix.lower() or ".bin")
    try:
        data = await run_in_threadpool(path.read_bytes)
    finally:
        path.unlink(missing_ok=True)
    try:
        available, text = await run_in_threadpool(finance_receipt_ocr.scan_text, data, name)
    except finance_receipt_ocr.ReceiptOcrError as exc:
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.code}) from exc
    if not available:
        return sch.SupplierInvoiceScanResult(available=False)
    found = supplier_invoice_extract.extract(text, today=_swiss_today())
    partner = await run_in_threadpool(_supplier_by_iban, db, user, found.iban)
    return sch.SupplierInvoiceScanResult(
        available=True, vendor=found.vendor, partner_id=partner.public_id if partner else None,
        partner_name=business_partner_service.display_name(partner) if partner else None,
        supplier_reference=found.supplier_reference,
        invoice_date=date.fromisoformat(found.invoice_date) if found.invoice_date else None,
        due_date=date.fromisoformat(found.due_date) if found.due_date else None,
        amount_rappen=found.amount_rappen, iban=found.iban, reference_type=found.reference_type, reference=found.reference,
        message=found.message, from_qr=found.from_qr, field_count=found.count(),
    )


# ── Zahlungsauftrag ──────────────────────────────────────────────────────────────────────────


def _invoices_for(db: Session, user: CurrentUser, ids: list[uuid.UUID]) -> list[SupplierInvoice]:
    out = []
    for public_id in dict.fromkeys(ids):
        out.append(_invoice_or_404(db, user, public_id))
    return out


@router.post("/finance/supplier-invoices/payment-check", response_model=list[sch.PaymentTakeoverCheck])
def payment_check(payload: sch.PaymentTakeoverWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Auffälligkeiten je gewählter Rechnung vor der Übernahme (ändert nichts)."""
    _require_write(user)
    result = []
    for invoice in _invoices_for(db, user, payload.invoice_ids):
        book = db.get(FinanceBook, invoice.book_id)
        issues = svc.payment_issues(db, invoice, four_eyes=book.supplier_four_eyes, can_see_private=_can_see_private(user))
        if payload.execution_date and invoice.due_date and invoice.due_date < payload.execution_date:
            issues.append("due_before_execution")
        result.append(sch.PaymentTakeoverCheck(
            id=invoice.public_id, number=invoice.number, partner_name=invoice.creditor_name, due_date=invoice.due_date,
            partner_id=_partner_public(db, invoice),
            open_rappen=svc.open_rappen(invoice) if invoice.status != "draft" else 0, issues=issues,
            discount_rappen=svc.skonto_for(invoice, payload.execution_date or _swiss_today()),
        ))
    return result


@router.post("/finance/supplier-invoices/payment-order", response_model=sch.PaymentTakeoverResult, status_code=201)
def take_into_payment_order(
    payload: sch.PaymentTakeoverWrite, book: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Gewählte Rechnungen in einen bestehenden Entwurf oder einen neuen Zahlungsauftrag übernehmen (alles oder nichts).
    hocX erstellt nur die Datei fürs E-Banking und überweist nichts; bezahlt wird eine Rechnung erst über den
    Kontoauszug oder eine von Hand erfasste Zahlung."""
    _require_write(user)
    tenant_id = user.current_tenant_id
    book_id = _resolve_book_id(db, tenant_id, book)
    invoices = _invoices_for(db, user, payload.invoice_ids)
    # Vorprüfung ohne Schreiben (Auffälligkeiten, Buch): eine Ablehnung braucht keinen Rückbau
    book_row = db.get(FinanceBook, book_id)
    for invoice in invoices:
        if invoice.book_id != book_id:
            raise _error(svc.SupplierInvoiceError("Rechnung aus einem anderen Buch.", code="book_mismatch"), 422)
        issues = svc.payment_issues(db, invoice, four_eyes=book_row.supplier_four_eyes, can_see_private=_can_see_private(user))
        if issues:
            raise _error(svc.SupplierInvoiceError("Die Rechnung lässt sich nicht übernehmen.", code=f"issue_{issues[0]}",
                                                  params={"number": invoice.number}), 422)
    try:
        if payload.order_id is not None:
            order = payment_order_service.get_order(db, tenant_id, payload.order_id)
            if order is None or order.book_id != book_id:
                raise HTTPException(status_code=404, detail="Payment order not found")
        else:
            if not (payload.title and payload.debtor_name and payload.debtor_iban):
                raise HTTPException(status_code=422, detail={"code": "order_fields_required", "message": "Auftrag unvollständig"})
            order = payment_order_service.create_order(db, tenant_id, book_id, PaymentOrderCreate(
                title=payload.title, debtor_name=payload.debtor_name, debtor_iban=payload.debtor_iban,
                account_id=payload.account_id, execution_date=payload.execution_date, lines=[],
            ), actor_user_id=user.user_id)
            audit.log(db, action="finance.payment_order.created", actor=user, entity_type="payment_order", entity_id=order.id, commit=False)
        lines = svc.take_into_order(db, order, invoices, can_see_private=_can_see_private(user))
        total = sum(int(line.amount_rappen) for line in lines)
        audit.log(db, action="finance_supplier_invoice.ordered", actor=user, entity_type="payment_order", entity_id=order.id,
                  details={"count": len(lines), "total_rappen": total, "invoice_ids": [i.id for i in invoices]}, commit=False)
        db.commit()
    except svc.SupplierInvoiceError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except payment_order_service.PaymentOrderError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)}) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    return sch.PaymentTakeoverResult(order_id=order.public_id, order_title=order.title, added=len(lines), total_rappen=total)


# ── Einzelne Rechnung ────────────────────────────────────────────────────────────────────────


def _draft_input(payload: sch.SupplierInvoiceWrite, user: CurrentUser) -> svc.DraftInput:
    return svc.DraftInput(
        can_see_private=_can_see_private(user),
        partner_public_id=payload.partner_id, supplier_reference=payload.supplier_reference, invoice_date=payload.invoice_date,
        due_date=payload.due_date, iban=payload.iban, reference_type=payload.reference_type, reference=payload.reference,
        message=payload.message, note=payload.note, lines=[line.model_dump() for line in payload.lines],
        vat_declared=[d.model_dump() for d in payload.vat_declared], discount_bp=payload.discount_bp,
        discount_until=payload.discount_until,
    )


def _require_partner_choice(user: CurrentUser) -> None:
    require_permission(user, P.PARTNERS_READ)


@router.get("/finance/supplier-invoices/{invoice_id}", response_model=sch.SupplierInvoiceRead)
def get_supplier_invoice(invoice_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _require_read(user)
    invoice = _invoice_or_404(db, user, invoice_id)
    result = _read(db, user, invoice)
    _audit_address_view(db, user, invoice)
    return result


@router.post("/finance/supplier-invoices", response_model=sch.SupplierInvoiceRead, status_code=201)
def create_supplier_invoice(
    payload: sch.SupplierInvoiceWrite, book: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    _require_write(user)
    _require_partner_choice(user)
    book_id = _resolve_book_id(db, user.current_tenant_id, book, create=True)
    try:
        invoice = svc.create_draft(db, tenant_id=user.current_tenant_id, book_id=book_id, actor_user_id=user.user_id, data=_draft_input(payload, user))
        _audit(db, user, "created", invoice, {"partner_id": invoice.partner_id})
        db.commit()
    except svc.SupplierInvoiceError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.put("/finance/supplier-invoices/{invoice_id}", response_model=sch.SupplierInvoiceRead)
def update_supplier_invoice(
    invoice_id: uuid.UUID, payload: sch.SupplierInvoiceWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    _require_write(user)
    _require_partner_choice(user)
    invoice = _invoice_or_404(db, user, invoice_id)
    try:
        invoice = svc.update_draft(db, invoice, actor_user_id=user.user_id, data=_draft_input(payload, user), lock_version=payload.lock_version)
        _audit(db, user, "updated", invoice)
        db.commit()
    except svc.SupplierInvoiceError as exc:
        db.rollback()
        raise _error(exc, 409 if exc.code in ("not_draft", "stale") else 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.delete("/finance/supplier-invoices/{invoice_id}", status_code=204)
def delete_supplier_invoice(invoice_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Nur Entwürfe; ihre Belege werden mit gelöscht."""
    _require_write(user)
    invoice = _invoice_or_404(db, user, invoice_id)
    try:
        _audit(db, user, "deleted", invoice)
        file_ids = svc.delete_draft(db, invoice)
        db.commit()
    except svc.SupplierInvoiceError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    if file_ids:
        receipts.erase_files(db, file_ids)
    return Response(status_code=204)


@router.post("/finance/supplier-invoices/{invoice_id}/capture", response_model=sch.SupplierInvoiceRead)
def capture_supplier_invoice(invoice_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Entwurf erfassen: danach offen und unveränderlich (Korrektur über Storno); doppisch «Aufwand an Kreditoren»."""
    _require_write(user)
    invoice = _invoice_or_404(db, user, invoice_id)
    try:
        invoice = svc.capture(db, invoice, actor_user_id=user.user_id)
        _audit(db, user, "captured", invoice, {"vat_rappen": int(invoice.vat_rappen), "approved": invoice.approved_at is not None})
        db.commit()
    except svc.SupplierInvoiceError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.post("/finance/supplier-invoices/{invoice_id}/approve", response_model=sch.SupplierInvoiceRead)
def approve_supplier_invoice(invoice_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Freigabe nach dem Vier-Augen-Prinzip: nicht durch die Person, die erfasst hat."""
    _require_write(user)
    invoice = _invoice_or_404(db, user, invoice_id)
    try:
        invoice = svc.approve(db, invoice, actor_user_id=user.user_id)
        _audit(db, user, "approved", invoice)
        db.commit()
    except svc.SupplierInvoiceError as exc:
        # approve prüft vollständig, bevor es schreibt: nichts zurückzurollen
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.post("/finance/supplier-invoices/{invoice_id}/payments", response_model=sch.SupplierInvoiceRead, status_code=201)
def add_supplier_payment(
    invoice_id: uuid.UUID, payload: sch.SupplierInvoicePaymentWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Zahlung von Hand erfassen (z. B. im E-Banking direkt bezahlt): bucht die Ausgabe auf das Geldkonto."""
    _require_write(user)
    invoice = _invoice_or_404(db, user, invoice_id)
    if payload.discount_rappen and payload.amount_rappen + payload.discount_rappen != svc.open_rappen(invoice):
        # Skonto gibt es nur zur Restzahlung: Zahlung + Skonto = offener Betrag (Vorprüfung, nichts geschrieben)
        raise _error(svc.SupplierInvoiceError("Zahlung und Skonto müssen den offenen Betrag ergeben.", code="discount_not_rest"), 422)
    if payload.discount_rappen and payload.discount_rappen != svc.skonto_for(invoice, payload.paid_on):
        # Skonto abweichend von der Bedingung (Höhe, Frist, schon bezahlt): wirkt wie eine Abschreibung -> gleiche Bestätigung
        finance_confirm.require_confirmation(user, "finance.supplier_invoice_write_off")
    try:
        account = svc._money_account(db, invoice, payload.finance_account_id)
        payment, _tx = svc.add_payment(db, invoice, actor_user_id=user.user_id, amount_rappen=payload.amount_rappen,
                                       paid_on=payload.paid_on, finance_account=account, source="manual", note=payload.note)
        invoice = db.get(SupplierInvoice, invoice.id)
        _audit(db, user, "payment_added", invoice, {"amount_rappen": payload.amount_rappen, "payment_id": payment.id})
        if payload.discount_rappen:
            discount = svc.add_reduction(db, invoice, kind="discount", actor_user_id=user.user_id,
                                         amount_rappen=payload.discount_rappen, on=payload.paid_on, note=payload.note)
            invoice = db.get(SupplierInvoice, invoice.id)
            _audit(db, user, "discount_added", invoice, {"amount_rappen": payload.discount_rappen, "payment_id": discount.id})
        db.commit()
    except svc.SupplierInvoiceError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.post("/finance/supplier-invoices/{invoice_id}/payments/{payment_id}/reverse", response_model=sch.SupplierInvoiceRead)
def reverse_supplier_payment(
    invoice_id: uuid.UUID, payment_id: uuid.UUID, payload: sch.SupplierInvoiceReason,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Von Hand erfasste Zahlung rückgängig (Gegenbuchung im offenen Jahr). Zahlungen aus dem Kontoauszug macht der
    Bankabgleich rückgängig."""
    _require_write(user)
    finance_confirm.require_confirmation(user, "finance.supplier_payment_reverse")
    invoice = _invoice_or_404(db, user, invoice_id)
    from app.models.supplier_invoice_entities import SupplierInvoicePayment

    payment = public_id_service.get_by_public_id(db, SupplierInvoicePayment, payment_id, tenant_id=user.current_tenant_id)
    if payment is None or payment.invoice_id != invoice.id:
        raise HTTPException(status_code=404, detail="Payment not found")
    if payment.source == "bank":
        raise HTTPException(status_code=409, detail={"code": "bank_payment", "message": "Über den Bankabgleich rückgängig machen"})
    try:
        svc.reverse_payment(db, payment, actor_user_id=user.user_id, today=_swiss_today(), note=payload.reason)
        invoice = db.get(SupplierInvoice, invoice.id)
        _audit(db, user, "payment_reversed", invoice, {"payment_id": payment.id})
        db.commit()
    except svc.SupplierInvoiceError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.post("/finance/supplier-invoices/{invoice_id}/cancel", response_model=sch.SupplierInvoiceRead)
def cancel_supplier_invoice(
    invoice_id: uuid.UUID, payload: sch.SupplierInvoiceReason, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Storno mit Grund (nur ohne Zahlung und ausserhalb eines Zahlungsauftrags); doppisch spiegelbildliche Buchung."""
    _require_write(user)
    finance_confirm.require_confirmation(user, "finance.supplier_invoice_cancel")
    invoice = _invoice_or_404(db, user, invoice_id)
    try:
        invoice = svc.cancel(db, invoice, actor_user_id=user.user_id, reason=payload.reason, today=_swiss_today())
        _audit(db, user, "cancelled", invoice)
        db.commit()
    except svc.SupplierInvoiceError as exc:
        db.rollback()
        raise _error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.post("/finance/supplier-invoices/{invoice_id}/write-off", response_model=sch.SupplierInvoiceRead)
def write_off_supplier_invoice(
    invoice_id: uuid.UUID, payload: sch.SupplierInvoiceWriteOff, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Restbetrag abschreiben (mit Grund): mindert Aufwand und Vorsteuer anteilig, die Rechnung ist danach beglichen."""
    _require_write(user)
    finance_confirm.require_confirmation(user, "finance.supplier_invoice_write_off")
    invoice = _invoice_or_404(db, user, invoice_id)
    try:
        row = svc.add_reduction(db, invoice, kind="write_off", actor_user_id=user.user_id, amount_rappen=svc.open_rappen(invoice),
                                on=payload.on or _swiss_today(), note=payload.reason)
        invoice = db.get(SupplierInvoice, invoice.id)
        _audit(db, user, "written_off", invoice, {"amount_rappen": int(row.amount_rappen), "payment_id": row.id})
        db.commit()
    except svc.SupplierInvoiceError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise _db_error(exc) from exc
    db.refresh(invoice)
    return _read(db, user, invoice)


@router.get("/finance/supplier-invoices-vat-report", response_model=sch.InputVatReport)
def input_vat_report(
    date_from: date = Query(...), date_to: date = Query(...), book: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Vorsteuer je Satz im Zeitraum (nur Summen, keine MWST-Abrechnung)."""
    _require_read(user)
    if date_to < date_from or (date_to - date_from).days > 3 * 366:
        raise HTTPException(status_code=422, detail={"code": "vat_report_range", "message": "Zeitraum ungültig"})
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    data = svc.input_vat_report(db, db.get(FinanceBook, book_id), date_from, date_to)
    rows = [sch.InputVatRow(rate_bp=rate, captured_vat_rappen=v["captured"], reduced_vat_rappen=v["reduced"],
                            vat_rappen=v["captured"] - v["reduced"]) for rate, v in data.items()]
    return sch.InputVatReport(date_from=date_from, date_to=date_to, rows=rows, vat_rappen=sum(r.vat_rappen for r in rows))


# ── Belege ───────────────────────────────────────────────────────────────────────────────────


@router.get("/finance/supplier-invoices/{invoice_id}/receipts", response_model=list[FinanceReceiptRead])
def list_supplier_receipts(invoice_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _require_read(user)
    invoice = _invoice_or_404(db, user, invoice_id)
    frozen = invoice.status != "draft"
    return [receipts.read_model(row, frozen=frozen) for row in receipts.list_for_supplier_invoice(db, user, invoice.id)]


@router.post("/finance/supplier-invoices/{invoice_id}/receipts", response_model=FinanceReceiptUploadResult, status_code=status.HTTP_201_CREATED)
async def upload_supplier_receipts(
    invoice_id: uuid.UUID, files: list[UploadFile] = File(...),
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Beleg (PDF oder Bild) an die Lieferantenrechnung hängen: gemeinsame Upload-Pipeline (Grösse, Magic-Bytes, ClamAV,
    Kontingent). Auch an erfassten Rechnungen (ergänzen); gelöscht werden Belege nur im Entwurf."""
    return await run_coroutine_in_thread(_upload_impl, invoice_id=invoice_id, files=files, db=db, user=user)


async def _upload_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    invoice_id: uuid.UUID, files: list[UploadFile], db: Session, user: CurrentUser,
) -> FinanceReceiptUploadResult:
    _require_write(user)
    invoice = _invoice_or_404(db, user, invoice_id)
    if not files or len(files) > receipts.MAX_FILES_PER_UPLOAD:
        raise HTTPException(status_code=422, detail={"code": "file_count", "message": "file_count"})
    staging_dir = Path(settings.upload_root) / "_staging" / "receipts"
    staged: list[tuple[str, bytes]] = []
    for file in files:
        name = _CONTROL_CHARS.sub("", file.filename or "").strip() or "beleg"
        path = await stage_upload_to_disk(file, target_dir=staging_dir, max_bytes=MAX_UPLOAD_BYTES, suffix=Path(name).suffix.lower() or ".bin")
        try:
            staged.append((name, path.read_bytes()))
        finally:
            path.unlink(missing_ok=True)
    try:
        outcome = await receipts.add_supplier_invoice_receipts(db, user, invoice.id, staged)
    except receipts.ReceiptError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.code}) from exc
    for receipt in outcome.created:
        audit.log(db, action="finance_receipt.uploaded", actor=user, entity_type="supplier_invoice", entity_id=invoice.id,
                  details={"receipt_id": str(receipt.public_id)})
    created_ids = {receipt.id for receipt in outcome.created}
    frozen = invoice.status != "draft"
    rows = [row for row in receipts.list_for_supplier_invoice(db, user, invoice.id) if row.receipt.id in created_ids]
    return FinanceReceiptUploadResult(
        created=[receipts.read_model(row, frozen=frozen) for row in rows],
        rejected=[FinanceReceiptRejected(name=item["name"], code=item.get("code"), params=item.get("params") or {}) for item in outcome.rejected],
    )

