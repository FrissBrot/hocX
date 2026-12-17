"""Finanzbücher je Organisation (FB, hocX 1.18): anlegen, Methode wählen, umbenennen, Standard setzen,
archivieren.

Lesen mit ``finances.read`` (auch im Nur-Lesen-Abo), ändern mit ``finances.manage`` (Feature
``finance``). Das Buch ist ein fachlicher Filter, keine Sicherheitsgrenze (Rechte mandantenweit).
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models.entities import FinanceBook
from app.schemas.finance_book import FinanceBookCreate, FinanceBookRead, FinanceBookRename
from app.services import finance_book_service, ledger_service, public_id_service
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()


def _book_error(exc: finance_book_service.BookError, status_code: int = 409) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


def _read(book: FinanceBook) -> FinanceBookRead:
    return FinanceBookRead(
        id=book.public_id, name=book.name, method=book.method, chart=book.chart, currency=book.currency,
        is_default=book.is_default, is_archived=book.is_archived, created_at=book.created_at,
    )


def _book_or_404(db: Session, user: CurrentUser, book_id: uuid.UUID) -> FinanceBook:
    book = public_id_service.get_by_public_id(db, FinanceBook, book_id, tenant_id=user.current_tenant_id)
    if book is None:
        raise HTTPException(status_code=404, detail="Book not found")
    return book


@router.get("/finance/books", response_model=list[FinanceBookRead])
def list_books(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Alle Bücher der Organisation (aktive zuerst). Für Personen mit finances.manage wird das
    Standard-Buch bei Bedarf angelegt (idempotent), damit immer genau eines existiert."""
    require_permission(user, P.FINANCES_READ)
    tenant_id = user.current_tenant_id
    books = finance_book_service.list_books(db, tenant_id)
    if not books and user.can(P.FINANCES_MANAGE) and user.has_feature(F.FINANCE, write=True):
        finance_book_service.ensure_default(db, tenant_id)
        db.commit()
        books = finance_book_service.list_books(db, tenant_id)
    return [_read(book) for book in books]


@router.post("/finance/books", response_model=FinanceBookRead, status_code=status.HTTP_201_CREATED)
def create_book(payload: FinanceBookCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=True)
    try:
        book = finance_book_service.create_book(
            db, user.current_tenant_id, name=payload.name, method=payload.method,
            chart=payload.chart, currency=payload.currency, actor_user_id=user.user_id,
        )
        # Kategorien/Kontenrahmen des neuen Buchs anlegen: Kassenbuch die Minimalvorlage, doppelte
        # Buchhaltung die gewählte Kontenrahmen-Vorlage.
        if book.method == "double" and book.chart:
            ledger_service.apply_template(db, book.id, book.chart)
        else:
            ledger_service.ensure_chart(db, book.id)
        db.commit()
    except (finance_book_service.BookError, ledger_service.LedgerError) as exc:
        raise _book_error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Book could not be created") from exc
    audit.log(
        db, action="finance_book.created", actor=user, entity_type="finance_book", entity_id=book.id,
        details={"name": book.name, "method": book.method, "chart": book.chart, "currency": book.currency},
    )
    return _read(book)


@router.patch("/finance/books/{book_id}", response_model=FinanceBookRead)
def rename_book(book_id: uuid.UUID, payload: FinanceBookRename, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=True)
    book = _book_or_404(db, user, book_id)
    try:
        finance_book_service.rename_book(db, book, name=payload.name, actor_user_id=user.user_id)
        db.commit()
    except finance_book_service.BookError as exc:
        raise _book_error(exc, 422) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Book could not be renamed") from exc
    audit.log(db, action="finance_book.renamed", actor=user, entity_type="finance_book", entity_id=book.id, details={"name": book.name})
    return _read(book)


@router.post("/finance/books/{book_id}/default", response_model=FinanceBookRead)
def set_default_book(book_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=True)
    book = _book_or_404(db, user, book_id)
    try:
        finance_book_service.set_default(db, user.current_tenant_id, book, actor_user_id=user.user_id)
        db.commit()
    except finance_book_service.BookError as exc:
        raise _book_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Default could not be set") from exc
    audit.log(db, action="finance_book.default_set", actor=user, entity_type="finance_book", entity_id=book.id)
    return _read(book)


@router.post("/finance/books/{book_id}/archive", response_model=FinanceBookRead)
def archive_book(book_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=True)
    book = _book_or_404(db, user, book_id)
    try:
        finance_book_service.set_archived(db, user.current_tenant_id, book, archived=True, actor_user_id=user.user_id)
        db.commit()
    except finance_book_service.BookError as exc:
        raise _book_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Book could not be archived") from exc
    audit.log(db, action="finance_book.archived", actor=user, entity_type="finance_book", entity_id=book.id)
    return _read(book)


@router.post("/finance/books/{book_id}/unarchive", response_model=FinanceBookRead)
def unarchive_book(book_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=True)
    book = _book_or_404(db, user, book_id)
    try:
        finance_book_service.set_archived(db, user.current_tenant_id, book, archived=False, actor_user_id=user.user_id)
        db.commit()
    except finance_book_service.BookError as exc:
        raise _book_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Book could not be unarchived") from exc
    audit.log(db, action="finance_book.unarchived", actor=user, entity_type="finance_book", entity_id=book.id)
    return _read(book)
