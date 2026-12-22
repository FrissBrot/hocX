"""Beiträge, Rechnungslauf und Beitragsstatus (F5, 1.18), buch-fähig.

Lesen: ``finances.read`` + Feature ``invoicing`` (Beiträge laufen unter demselben Feature wie die
Rechnungen F4). Schreiben: ``finances.manage`` + Feature ``invoicing``. Alle Abrufe laufen im aktiven
Buch (``?book=``). Der Rechnungslauf erzeugt Rechnungen (F4) im selben Buch; das Ausstellen passiert im
Job ``finance_dues_issue`` (Portionen zu 50, idempotent). Der Beitragsstatus je Mitglied
(``/finance/dues/member-status``) ist nur mit ``finances.read`` lesbar (keine Beträge, nur paid/open/
overdue) - er erscheint als Spalte in der Personenliste/-seite.
"""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models.entities import (
    AppUser,
    DuesRun,
    DuesRunItem,
    DuesType,
    FinanceBook,
    FiscalYear,
    Invoice,
    LedgerAccount,
    ListDefinition,
    PersonContact,
    TenantRole,
)
from app.models.partner_entities import BusinessPartner
from app.schemas import finance_dues as sch
from app.services import business_partner_service as partners
from app.services import dues_service, finance_book_service, partner_payer_service, public_id_service
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()


def _resolve_book_id(db: Session, tenant_id: int, book: uuid.UUID | None, *, create: bool = False) -> int:
    try:
        return finance_book_service.resolve_book_id(db, tenant_id, book, create_default=create)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc


def _error(exc: dues_service.DuesError, status_code: int = 409) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


def _pub(db: Session, model, internal_id: int | None) -> uuid.UUID | None:
    if internal_id is None:
        return None
    return db.scalar(select(model.public_id).where(model.id == internal_id))


# --- Beitragsarten -----------------------------------------------------------------------------

def _type_read(db: Session, dues_type: DuesType) -> sch.DuesTypeRead:
    income_name = db.scalar(select(LedgerAccount.name).where(LedgerAccount.id == dues_type.income_account_id))
    if dues_type.assign_list_id is not None:
        label = db.scalar(select(ListDefinition.name).where(ListDefinition.id == dues_type.assign_list_id)) or ""
    else:
        role = db.scalar(select(TenantRole).where(TenantRole.id == dues_type.assign_role_id))
        label = (role.name if role and role.name else (role.system_key if role else "")) or ""
    return sch.DuesTypeRead(
        id=dues_type.public_id, name=dues_type.name, amount_rappen=dues_type.amount_rappen,
        income_account_id=_pub(db, LedgerAccount, dues_type.income_account_id),
        income_account_name=income_name,
        assign_list_id=_pub(db, ListDefinition, dues_type.assign_list_id),
        assign_role_id=_pub(db, TenantRole, dues_type.assign_role_id),
        assign_label=label, priority=dues_type.priority, is_archived=dues_type.is_archived,
    )


@router.get("/finance/dues/types", response_model=sch.DuesTypeListRead)
def list_dues_types(include_archived: Annotated[bool, Query()] = True, book: Annotated[uuid.UUID | None, Query()] = None,
                    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    types = dues_service.list_types(db, user.current_tenant_id, book_id, include_archived=include_archived)
    return sch.DuesTypeListRead(dues_types=[_type_read(db, t) for t in types])


@router.post("/finance/dues/types", response_model=sch.DuesTypeRead, status_code=201)
def create_dues_type(payload: sch.DuesTypeWrite, book: Annotated[uuid.UUID | None, Query()] = None,
                     db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    book_id = _resolve_book_id(db, user.current_tenant_id, book, create=True)
    try:
        dues_type = dues_service.create_type(
            db, tenant_id=user.current_tenant_id, book_id=book_id, actor_user_id=user.user_id,
            name=payload.name, amount_rappen=payload.amount_rappen, income_account_public_id=payload.income_account_id,
            assign_list_public_id=payload.assign_list_id, assign_role_public_id=payload.assign_role_id,
            priority=payload.priority,
        )
        audit.log(db, action="finance_dues.type_created", actor=user, entity_type="dues_type",
                  entity_id=dues_type.id, commit=False)
        db.commit()
    except dues_service.DuesError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "conflict", "message": "Konflikt"}) from exc
    db.refresh(dues_type)
    return _type_read(db, dues_type)


def _type_or_404(db: Session, user: CurrentUser, type_id: uuid.UUID) -> DuesType:
    dues_type = public_id_service.get_by_public_id(db, DuesType, type_id, tenant_id=user.current_tenant_id)
    if dues_type is None:
        raise HTTPException(status_code=404, detail="Dues type not found")
    return dues_type


@router.patch("/finance/dues/types/{type_id}", response_model=sch.DuesTypeRead)
def update_dues_type(type_id: uuid.UUID, payload: sch.DuesTypeWrite,
                     db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    dues_type = _type_or_404(db, user, type_id)
    try:
        dues_service.update_type(
            db, dues_type, actor_user_id=user.user_id, name=payload.name, amount_rappen=payload.amount_rappen,
            income_account_public_id=payload.income_account_id, assign_list_public_id=payload.assign_list_id,
            assign_role_public_id=payload.assign_role_id, priority=payload.priority,
        )
        audit.log(db, action="finance_dues.type_updated", actor=user, entity_type="dues_type",
                  entity_id=dues_type.id, commit=False)
        db.commit()
    except dues_service.DuesError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "conflict", "message": "Konflikt"}) from exc
    db.refresh(dues_type)
    return _type_read(db, dues_type)


@router.post("/finance/dues/types/{type_id}/archive", response_model=sch.DuesTypeRead)
def archive_dues_type(type_id: uuid.UUID, archived: Annotated[bool, Query()] = True,
                      db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    dues_type = _type_or_404(db, user, type_id)
    dues_service.set_type_archived(db, dues_type, archived=archived, actor_user_id=user.user_id)
    audit.log(db, action="finance_dues.type_archived", actor=user, entity_type="dues_type",
              entity_id=dues_type.id, details={"archived": archived}, commit=False)
    db.commit()
    db.refresh(dues_type)
    return _type_read(db, dues_type)


# --- Läufe -------------------------------------------------------------------------------------

def _run_or_404(db: Session, user: CurrentUser, run_id: uuid.UUID) -> DuesRun:
    run = public_id_service.get_by_public_id(db, DuesRun, run_id, tenant_id=user.current_tenant_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Dues run not found")
    return run


def _run_read(db: Session, run: DuesRun, user: CurrentUser) -> sch.DuesRunRead:
    items = list(db.scalars(select(DuesRunItem).where(DuesRunItem.run_id == run.id).order_by(DuesRunItem.id)))
    user_ids = {i.user_id for i in items}
    members = {u.id: u for u in db.scalars(select(AppUser).where(AppUser.id.in_(user_ids)))} if user_ids else {}
    addresses = set()
    if user_ids:
        addresses = {
            c.user_id for c in db.scalars(
                select(PersonContact).where(PersonContact.tenant_id == run.tenant_id, PersonContact.user_id.in_(user_ids))
            ) if c.street and c.zip and c.town
        }
    type_names = {t.id: t.name for t in db.scalars(select(DuesType).where(DuesType.id.in_({i.dues_type_id for i in items})))} if items else {}
    # Zahler (GP4): «Rechnung an» und Kontaktweg vom tatsächlichen Empfänger (nur Name, keine Adresse)
    payer_ids = {i.payer_partner_id for i in items if i.payer_partner_id is not None}
    payers = {
        p.id: p for p in db.scalars(select(BusinessPartner).where(BusinessPartner.tenant_id == run.tenant_id, BusinessPartner.id.in_(payer_ids)))
    } if payer_ids else {}
    payer_members = partners.member_names(db, run.tenant_id, {p.member_user_id for p in payers.values() if p.member_user_id is not None})
    payer_contact = partner_payer_service.payer_contacts(db, run.tenant_id, list(payers.values()))
    see_partners = user.can(P.PARTNERS_READ)
    item_reads: list[sch.DuesRunItemRead] = []
    for i in items:
        member = members.get(i.user_id)
        invoice = db.get(Invoice, i.invoice_id) if i.invoice_id else None
        payer = payers.get(i.payer_partner_id) if i.payer_partner_id is not None else None
        if payer is not None:
            contact = payer_contact.get(payer.id)
            has_email, has_address = bool(contact and contact.email), bool(contact and contact.has_address)
            # Name des Zahlers nur mit «Geschäftspartner ansehen» (wie /finance/payers); sonst nur «Zahler»
            bill_to = (partners.display_name(payer, payer_members.get(payer.member_user_id)) or f"#{payer.number}") if see_partners else ""
        else:
            has_email, has_address = bool(member and (member.email or "").strip()), (i.user_id in addresses)
            bill_to = member.display_name if member else "?"
        item_reads.append(
            sch.DuesRunItemRead(
                id=i.public_id, member_name=(member.display_name if member else "?"),
                dues_type_id=_pub(db, DuesType, i.dues_type_id), dues_type_name=type_names.get(i.dues_type_id, ""),
                amount_rappen=i.amount_rappen, excluded=i.excluded, exclude_reason=i.exclude_reason,
                delivery=i.delivery, has_email=has_email, has_address=has_address,
                bill_to_name=bill_to, bill_to_payer=payer is not None,
                invoice_id=(invoice.public_id if invoice else None),
                invoice_number=(invoice.number if invoice else None),
                invoice_status=(invoice.status if invoice else None),
            )
        )
    preview = sch.DuesPreview(**run.preview_snapshot) if run.preview_snapshot else None
    return sch.DuesRunRead(
        id=run.public_id, book_id=_pub(db, FinanceBook, run.book_id), title=run.title, status=run.status,
        fiscal_year_id=_pub(db, FiscalYear, run.fiscal_year_id), issue_date=run.issue_date, due_date=run.due_date,
        is_followup=run.is_followup, preview=preview, preview_hash=run.preview_hash,
        issued_count=run.issued_count, total_count=run.total_count, created_at=run.created_at,
        issued_at=run.issued_at, items=item_reads,
    )


@router.get("/finance/dues/runs", response_model=sch.DuesRunListRead)
def list_dues_runs(book: Annotated[uuid.UUID | None, Query()] = None,
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    book_id = _resolve_book_id(db, user.current_tenant_id, book)
    runs = list(
        db.scalars(
            select(DuesRun).where(DuesRun.tenant_id == user.current_tenant_id, DuesRun.book_id == book_id)
            .order_by(DuesRun.id.desc()).limit(200)
        )
    )
    items = [
        sch.DuesRunListItem(
            id=r.public_id, title=r.title, status=r.status, is_followup=r.is_followup,
            issue_date=r.issue_date, due_date=r.due_date, total_count=r.total_count, issued_count=r.issued_count,
            sum_rappen=int((r.preview_snapshot or {}).get("sum_rappen", 0)), created_at=r.created_at,
        )
        for r in runs
    ]
    return sch.DuesRunListRead(runs=items)


@router.post("/finance/dues/runs", response_model=sch.DuesRunRead, status_code=201)
def create_dues_run(payload: sch.DuesRunCreate, book: Annotated[uuid.UUID | None, Query()] = None,
                    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    book_id = _resolve_book_id(db, user.current_tenant_id, book, create=True)
    try:
        run = dues_service.create_run(
            db, tenant_id=user.current_tenant_id, book_id=book_id, actor_user_id=user.user_id,
            title=payload.title, fiscal_year_public_id=payload.fiscal_year_id,
            dues_type_public_ids=payload.dues_type_ids, is_followup=payload.is_followup,
            issue_date=payload.issue_date, due_date=payload.due_date,
        )
        audit.log(db, action="finance_dues.run_created", actor=user, entity_type="dues_run",
                  entity_id=run.id, commit=False)
        db.commit()
    except dues_service.DuesError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "conflict", "message": "Konflikt"}) from exc
    db.refresh(run)
    return _run_read(db, run, user)


@router.get("/finance/dues/runs/{run_id}", response_model=sch.DuesRunRead)
def get_dues_run(run_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    run = _run_or_404(db, user, run_id)
    return _run_read(db, run, user)


@router.post("/finance/dues/runs/{run_id}/recompute", response_model=sch.DuesRunRead)
def recompute_dues_run(run_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    run = _run_or_404(db, user, run_id)
    try:
        dues_service.recompute(db, run, actor_user_id=user.user_id)
        db.commit()
    except dues_service.DuesError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    db.refresh(run)
    return _run_read(db, run, user)


@router.patch("/finance/dues/runs/{run_id}/items/{item_id}", response_model=sch.DuesRunRead)
def patch_dues_run_item(run_id: uuid.UUID, item_id: uuid.UUID, payload: sch.DuesRunItemPatch,
                        db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    run = _run_or_404(db, user, run_id)
    try:
        dues_service.set_item(db, run, item_id, actor_user_id=user.user_id,
                              excluded=payload.excluded, amount_rappen=payload.amount_rappen)
        db.commit()
    except dues_service.DuesError as exc:
        db.rollback()
        raise _error(exc, 422) from exc
    db.refresh(run)
    return _run_read(db, run, user)


@router.post("/finance/dues/runs/{run_id}/issue", response_model=sch.DuesRunRead)
def issue_dues_run(run_id: uuid.UUID, payload: sch.DuesIssueRequest,
                   db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    run = _run_or_404(db, user, run_id)
    try:
        dues_service.request_issue(db, run, actor_user_id=user.user_id, preview_hash=payload.preview_hash)
        audit.log(db, action="finance_dues.run_issue_requested", actor=user, entity_type="dues_run",
                  entity_id=run.id, details={"count": run.total_count}, commit=False)
        routed = dues_service.routed_count(db, run)
        if routed:
            # Zähler je Lauf, keine Namen (Bau-Prüfung 2.4)
            audit.log(db, action="finance_dues.run_payer_routed", actor=user, entity_type="dues_run",
                      entity_id=run.id, details={"count": routed}, commit=False)
        db.commit()
    except dues_service.DuesError as exc:
        if exc.code == "preview_stale":
            # Die nachgeführte Vorschau (Zahler/Weg, Hash) behalten, damit die neue Prüfung sie zeigt;
            # der Lauf bleibt im Entwurf, nichts wird ausgestellt.
            db.commit()
        else:
            db.rollback()
        code = 409 if exc.code in ("preview_stale", "not_ready") else 422
        raise _error(exc, code) from exc
    db.refresh(run)
    return _run_read(db, run, user)


@router.delete("/finance/dues/runs/{run_id}", status_code=204)
def delete_dues_run(run_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.INVOICING)
    run = _run_or_404(db, user, run_id)
    try:
        dues_service.delete_run(db, run)
        audit.log(db, action="finance_dues.run_deleted", actor=user, entity_type="dues_run",
                  entity_id=run.id, commit=False)
        db.commit()
    except dues_service.DuesError as exc:
        db.rollback()
        raise _error(exc, 422) from exc


# --- Beitragsstatus je Mitglied (Personenliste/-seite) -----------------------------------------

@router.get("/finance/dues/member-status")
def member_status(ids: Annotated[list[uuid.UUID] | None, Query(alias="id")] = None,
                  db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Beitragsstatus (paid/open/overdue) je Mitglied - nur ``finances.read``, keine Beträge. Fremde
    IDs werden still übergangen (keine Zeile = kein Orakel)."""
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.INVOICING, write=False)
    tenant_id = user.current_tenant_id
    internal: dict[int, uuid.UUID] = {}
    for pid in (ids or [])[:1000]:
        iid = public_id_service.resolve_internal_id(db, AppUser, pid, tenant_id=tenant_id)
        if iid is not None:
            internal[iid] = pid
    status = dues_service.member_status(db, tenant_id, list(internal))
    return {str(internal[iid]): level for iid, level in status.items()}
