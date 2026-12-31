"""Abschreibungen (Anlagegüter, 1.18 Paket 4): Anlagenliste, Abschreibungsplan, Buchen, Storno.

- ``GET /finance/assets``: Anlagen eines Buchs (Kurzfassung mit gebuchtem/Restwert).
- ``POST /finance/assets``: neue Anlage (Anlagekonto Aktiv, Abschreibungskonto Aufwand).
- ``GET /finance/assets/{id}``: Anlage mit vollständigem Abschreibungsplan (Soll je Jahr, gebucht).
- ``PATCH/DELETE /finance/assets/{id}``: ändern/archivieren bzw. löschen (nur ohne Buchungen).
- ``POST /finance/assets/{id}/book``: planmässige Abschreibung eines Jahres buchen (idempotent).
- ``POST /finance/assets/{id}/book-due``: alle fälligen offenen Jahre nachbuchen.
- ``POST /finance/assets/{id}/depreciation/{year}/reverse``: eine Jahres-Abschreibung stornieren.

Lesen mit ``finances.read``, ändern/buchen mit ``finances.manage`` – immer Feature ``accounting``
(voll) und nur für ein doppisches Buch (``finance_book.method = 'double'``). Kassenbücher kennen
keine Abschreibung; die Wege lehnen sie dort ab.
"""
from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models.entities import FinanceAsset, FinanceBook, LedgerAccount
from app.schemas.finance_asset import (
    AssetAccountRef,
    AssetCreate,
    AssetPlanRead,
    AssetRead,
    AssetUpdate,
    DepreciationBook,
    DepreciationPeriodRead,
    DepreciationReverse,
)
from app.services import finance_asset_service, finance_confirm, finance_book_service, public_id_service
from app.services.audit_service import AuditService
from app.services.finance_asset_service import AssetError
from app.services.ledger_service import LedgerError

router = APIRouter()
audit = AuditService()

# AssetError-Codes nach HTTP-Status: 404 (nicht gefunden), 422 (ungültige Konten), sonst 409 (Konflikt).
_NOT_FOUND = {"book_not_found", "account_not_found"}
_UNPROCESSABLE = {"asset_account_invalid", "depreciation_account_invalid", "account_is_group", "account_archived"}


def _resolve_book_id(db: Session, tenant_id: int, book: uuid.UUID | None, *, create: bool = False) -> int:
    try:
        return finance_book_service.resolve_book_id(db, tenant_id, book, create_default=create)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc


def _asset_error(exc: AssetError) -> HTTPException:
    code = exc.code
    status_code = 404 if code in _NOT_FOUND else 422 if code in _UNPROCESSABLE else 409
    return HTTPException(status_code=status_code, detail={"code": code, "message": str(exc)})


def _account_ref(account: LedgerAccount | None) -> AssetAccountRef:
    if account is None:
        return AssetAccountRef(id=uuid.UUID(int=0), number=None, name=None)
    return AssetAccountRef(id=account.public_id, number=account.number, name=account.name)


def _asset_read(db: Session, asset: FinanceAsset, *, book: FinanceBook, views, summary) -> AssetRead:
    accounts = {
        a.id: a
        for a in db.scalars(
            select(LedgerAccount).where(LedgerAccount.id.in_([asset.asset_account_id, asset.depreciation_account_id]))
        )
    }
    return AssetRead(
        id=asset.public_id, name=asset.name, description=asset.description,
        acquisition_value_rappen=asset.acquisition_value_rappen, acquisition_date=asset.acquisition_date,
        useful_life_years=asset.useful_life_years, method=asset.method, first_year_mode=asset.first_year_mode,
        currency=book.currency, asset_account=_account_ref(accounts.get(asset.asset_account_id)),
        depreciation_account=_account_ref(accounts.get(asset.depreciation_account_id)),
        is_archived=asset.is_archived, booked_total_rappen=summary.booked_total_rappen,
        residual_rappen=summary.residual_rappen, fully_depreciated=summary.fully_depreciated,
        next_bookable_year=summary.next_bookable_year, created_at=asset.created_at, lock_version=asset.lock_version,
    )


def _plan_read(db: Session, asset: FinanceAsset, *, book: FinanceBook) -> AssetPlanRead:
    views = finance_asset_service.build_plan(db, asset)
    summary = finance_asset_service.summarize(views, asset.acquisition_value_rappen)
    periods = [
        DepreciationPeriodRead(
            year=v.year, depreciation_rappen=v.depreciation_rappen, opening_rappen=v.opening_rappen,
            closing_rappen=v.closing_rappen, booked=v.booked, booked_rappen=v.booked_rappen,
            booked_entry_id=v.booked_entry_public_id, booked_entry_number=v.booked_entry_number,
            year_closed=v.year_closed, can_book=v.can_book,
        )
        for v in views
    ]
    return AssetPlanRead(asset=_asset_read(db, asset, book=book, views=views, summary=summary), periods=periods)


def _book_or_404(db: Session, tenant_id: int, book_id: int) -> FinanceBook:
    book = db.scalar(select(FinanceBook).where(FinanceBook.id == book_id, FinanceBook.tenant_id == tenant_id))
    if book is None:
        raise HTTPException(status_code=404, detail="Book not found")
    return book


def _asset_or_404(db: Session, user: CurrentUser, asset_id: uuid.UUID) -> FinanceAsset:
    asset = finance_asset_service.get_asset(db, user.current_tenant_id, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Asset not found")
    return asset


# ── Liste / anlegen ───────────────────────────────────────────────────────────


@router.get("/finance/assets", response_model=list[AssetRead])
def list_assets(
    include_archived: bool = Query(default=False),
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    tenant_id = user.current_tenant_id
    book_id = _resolve_book_id(db, tenant_id, book)
    if book_id == 0:
        return []
    book_row = _book_or_404(db, tenant_id, book_id)
    if book_row.method != "double":
        return []
    result: list[AssetRead] = []
    for asset in finance_asset_service.list_assets(db, book_id, include_archived=include_archived):
        views = finance_asset_service.build_plan(db, asset)
        summary = finance_asset_service.summarize(views, asset.acquisition_value_rappen)
        result.append(_asset_read(db, asset, book=book_row, views=views, summary=summary))
    return result


@router.post("/finance/assets", response_model=AssetPlanRead, status_code=status.HTTP_201_CREATED)
def create_asset(
    payload: AssetCreate, book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    tenant_id = user.current_tenant_id
    book_id = _resolve_book_id(db, tenant_id, book, create=True)
    book_row = _book_or_404(db, tenant_id, book_id)
    try:
        asset = finance_asset_service.create_asset(
            db, tenant_id, book_id, actor_user_id=user.user_id, name=payload.name,
            acquisition_value_rappen=payload.acquisition_value_rappen, acquisition_date=payload.acquisition_date,
            useful_life_years=payload.useful_life_years, asset_account_id=payload.asset_account_id,
            depreciation_account_id=payload.depreciation_account_id, first_year_mode=payload.first_year_mode,
            description=payload.description,
        )
    except AssetError as exc:
        raise _asset_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Asset could not be created") from exc
    audit.log(
        db, action="finance_asset.created", actor=user, entity_type="finance_asset", entity_id=asset.id,
        details={"name": asset.name, "value_rappen": asset.acquisition_value_rappen, "years": asset.useful_life_years}, commit=False,
    )
    db.commit()
    return _plan_read(db, _asset_or_404(db, user, asset.public_id), book=book_row)


# ── Einzelne Anlage ─────────────────────────────────────────────────────────────


@router.get("/finance/assets/{asset_id}", response_model=AssetPlanRead)
def get_asset(asset_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    asset = _asset_or_404(db, user, asset_id)
    book = _book_or_404(db, user.current_tenant_id, asset.book_id)
    if book.method != "double":
        raise HTTPException(status_code=404, detail="Asset not found")
    return _plan_read(db, asset, book=book)


@router.patch("/finance/assets/{asset_id}", response_model=AssetPlanRead)
def update_asset(
    asset_id: uuid.UUID, payload: AssetUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    asset = _asset_or_404(db, user, asset_id)
    book = _book_or_404(db, user.current_tenant_id, asset.book_id)
    fields = payload.model_fields_set
    try:
        finance_asset_service.update_asset(
            db, user.current_tenant_id, asset, fields=fields, actor_user_id=user.user_id,
            name=payload.name, acquisition_value_rappen=payload.acquisition_value_rappen,
            acquisition_date=payload.acquisition_date, useful_life_years=payload.useful_life_years,
            asset_account_id=payload.asset_account_id, depreciation_account_id=payload.depreciation_account_id,
            first_year_mode=payload.first_year_mode, description=payload.description, is_archived=payload.is_archived,
        )
    except AssetError as exc:
        raise _asset_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Asset could not be updated") from exc
    audit.log(db, action="finance_asset.updated", actor=user, entity_type="finance_asset", entity_id=asset.id, details={"fields": sorted(fields)}, commit=False)
    db.commit()
    return _plan_read(db, _asset_or_404(db, user, asset_id), book=book)


@router.delete("/finance/assets/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_asset(asset_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    asset = _asset_or_404(db, user, asset_id)
    internal_id = asset.id
    try:
        finance_asset_service.delete_asset(db, asset)
    except AssetError as exc:
        raise _asset_error(exc) from exc
    audit.log(db, action="finance_asset.deleted", actor=user, entity_type="finance_asset", entity_id=internal_id, commit=False)
    db.commit()


# ── Buchen / Storno ─────────────────────────────────────────────────────────────


def _book_error(exc: LedgerError) -> HTTPException:
    status_code = 404 if exc.code == "entry_not_found" else 409
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


@router.post("/finance/assets/{asset_id}/book", response_model=AssetPlanRead, status_code=status.HTTP_201_CREATED)
def book_year(
    asset_id: uuid.UUID, payload: DepreciationBook, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    asset = _asset_or_404(db, user, asset_id)
    book = _book_or_404(db, user.current_tenant_id, asset.book_id)
    try:
        result = finance_asset_service.book_year(db, user.current_tenant_id, asset, payload.year, actor_user_id=user.user_id)
    except AssetError as exc:
        raise _asset_error(exc) from exc
    except LedgerError as exc:
        raise _book_error(exc) from exc
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "already_booked", "message": "already_booked"}) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Depreciation could not be booked") from exc
    audit.log(
        db, action="finance_asset.depreciation_booked", actor=user, entity_type="finance_asset", entity_id=asset.id,
        details={"year": payload.year, "amount_rappen": result.depreciation.amount_rappen, "entry_number": result.entry.entry_number}, commit=False,
    )
    db.commit()
    return _plan_read(db, _asset_or_404(db, user, asset_id), book=book)


@router.post("/finance/assets/{asset_id}/book-due", response_model=AssetPlanRead, status_code=status.HTTP_201_CREATED)
def book_due(asset_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    asset = _asset_or_404(db, user, asset_id)
    book = _book_or_404(db, user.current_tenant_id, asset.book_id)
    try:
        booked = finance_asset_service.book_due_years(db, user.current_tenant_id, asset, actor_user_id=user.user_id)
    except AssetError as exc:
        raise _asset_error(exc) from exc
    except LedgerError as exc:
        raise _book_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Depreciation could not be booked") from exc
    if booked:
        audit.log(
            db, action="finance_asset.depreciation_booked", actor=user, entity_type="finance_asset", entity_id=asset.id,
            details={"years": booked, "count": len(booked)}, commit=False,
        )
    db.commit()
    return _plan_read(db, _asset_or_404(db, user, asset_id), book=book)


@router.post("/finance/assets/{asset_id}/depreciation/{year}/reverse", response_model=AssetPlanRead, status_code=status.HTTP_201_CREATED)
def reverse_depreciation(
    asset_id: uuid.UUID, year: int, payload: DepreciationReverse,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.ACCOUNTING)
    finance_confirm.require_confirmation(user, "finance.depreciation_reverse")
    asset = _asset_or_404(db, user, asset_id)
    book = _book_or_404(db, user.current_tenant_id, asset.book_id)
    try:
        reversal = finance_asset_service.reverse_year(db, user.current_tenant_id, asset, year, reason=payload.reason, actor_user_id=user.user_id)
    except AssetError as exc:
        raise _asset_error(exc) from exc
    except LedgerError as exc:
        raise _book_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Depreciation could not be reversed") from exc
    audit.log(
        db, action="finance_asset.depreciation_reversed", actor=user, entity_type="finance_asset", entity_id=asset.id,
        details={"year": year, "entry_number": reversal.entry_number, "reason": payload.reason}, commit=False,
    )
    db.commit()
    return _plan_read(db, _asset_or_404(db, user, asset_id), book=book)
