"""Buchübergreifende Umbuchung / Innentransfer (Paket 5, hocX 1.18).

- ``POST /finance/transfers``: Geld von einem Buch ins andere als zwei verknüpfte Buchungen
  (``transfer_group``), atomar; gleicher Betrag (Rappen) je Buch, Jahressperre je Buch.
- ``POST /finance/transfers/{transfer_group}/reverse``: storniert beide Beine (Gegenbuchung je Buch).

Recht ``finances.manage`` und Feature ``finance`` (Schreiben): mehrere Bücher und Buchungen liegen auf
der Finanz-Feature-Ebene (wie ``finance_book``), nicht erst bei der Buchhaltung - so funktioniert die
Umbuchung auch zwischen reinen Kassenbüchern. Das Stornieren verlangt zusätzlich die frische
Bestätigung (Step-up ``finance.transfer_reverse``), weil es Geld zwischen den Büchern zurückbucht.
"""
from __future__ import annotations

import uuid
from decimal import ROUND_HALF_UP, Decimal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.schemas.finance_transfer import TransferCreate, TransferRead, TransferReverse, TransferReverseRead
from app.services import finance_confirm, finance_transfer_service
from app.services.audit_service import AuditService
from app.services.event_service import swiss_today
from app.services.finance_transfer_service import TransferError

router = APIRouter()
audit = AuditService()


def _transfer_exc(exc: TransferError) -> HTTPException:
    if exc.code in ("account_not_found", "transfer_not_found"):
        return HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)})
    if exc.code in ("fiscal_year_closed", "already_reversed", "bank_line_transfer"):
        return HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)})
    return HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)})


@router.post("/finance/transfers", response_model=TransferRead, status_code=201)
def create_transfer(
    payload: TransferCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=True)
    amount_rappen = int((payload.amount * 100).to_integral_value(rounding=ROUND_HALF_UP))
    try:
        result = finance_transfer_service.create_transfer(
            db, user.current_tenant_id, actor_user_id=user.user_id, amount_rappen=amount_rappen,
            from_account_id=payload.from_account_id, to_account_id=payload.to_account_id,
            from_book_id=payload.from_book_id, to_book_id=payload.to_book_id,
            on=payload.transaction_date, description=payload.description,
        )
    except TransferError as exc:
        db.rollback()
        raise _transfer_exc(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Transfer could not be created") from exc
    audit.log(
        db, action="finance.transfer_created", actor=user, entity_type="finance_transaction",
        entity_id=result.out_tx.id,
        details={
            "transfer_group": str(result.transfer_group), "amount_rappen": amount_rappen,
            "from_book_id": result.out_tx.book_id, "to_book_id": result.in_tx.book_id,
        },
        commit=False,
    )
    db.commit()
    db.refresh(result.out_tx)
    db.refresh(result.in_tx)
    return TransferRead(
        transfer_group=result.transfer_group, out_transaction_id=result.out_tx.public_id,
        in_transaction_id=result.in_tx.public_id, amount_rappen=amount_rappen,
        transaction_date=payload.transaction_date,
    )


@router.post("/finance/transfers/{transfer_group}/reverse", response_model=TransferReverseRead, status_code=201)
def reverse_transfer(
    transfer_group: uuid.UUID,
    payload: TransferReverse,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=True)
    finance_confirm.require_confirmation(user, "finance.transfer_reverse")
    try:
        result = finance_transfer_service.reverse_transfer(
            db, user.current_tenant_id, actor_user_id=user.user_id, transfer_group=transfer_group,
            reason=payload.reason, today=swiss_today(),
        )
    except TransferError as exc:
        db.rollback()
        raise _transfer_exc(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Transfer could not be reversed") from exc
    reversal_ids = [r.public_id for r in result.reversals]
    audit.log(
        db, action="finance.transfer_reversed", actor=user, entity_type="finance_transaction",
        entity_id=result.reversals[0].id if result.reversals else None,
        details={"transfer_group": str(transfer_group), "reason": payload.reason, "reversals": len(reversal_ids)},
        commit=False,
    )
    db.commit()
    return TransferReverseRead(transfer_group=transfer_group, reversal_ids=reversal_ids)
