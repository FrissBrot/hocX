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
from app.core import accounting_switch
from app.schemas.finance_book import (
    BookMethodPreview,
    BookMethodSwitch,
    FinanceBookCreate,
    FinanceBookRead,
    FinanceBookRename,
    MethodBackBlockerRead,
    MethodBackCheckRead,
    MethodBackRequest,
    MethodPreviewEntry,
    MethodPreviewLine,
)
from app.services import finance_book_service, finance_method_back_service, finance_method_service, ledger_service, public_id_service
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()


def _book_error(exc: finance_book_service.BookError, status_code: int = 409) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


def _read(book: FinanceBook) -> FinanceBookRead:
    return FinanceBookRead(
        id=book.public_id, name=book.name, method=book.method, chart=book.chart, currency=book.currency,
        is_default=book.is_default, is_archived=book.is_archived, created_at=book.created_at,
        cashbook_since=book.cashbook_since, cashbook_planned_from=book.cashbook_planned_from,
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


# ── Methode umstellen: Kassenbuch -> doppelte Buchhaltung (1.19 Finanz-Reste C3) ─────────────────


def _switch_access(db: Session, user: CurrentUser) -> None:
    """Wie «Buchhaltung einschalten» (PUT /finance/accounting/settings): Einstellungen und Finanzen verwalten, Abo-
    Funktion Buchhaltung voll gebucht (auch bei noch ausgeschaltetem Organisationsschalter, Standard-Buch)."""
    require_permission(user, P.SETTINGS_MANAGE)
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=True)
    access = accounting_switch.booked_access(db, user.current_tenant_id)
    if access != "full":
        raise HTTPException(
            status_code=403,
            detail={"code": "feature_read_only" if access == "read_only" else "feature_not_booked",
                    "message": "Feature 'accounting' nicht voll gebucht", "params": {"feature": F.ACCOUNTING.value}},
        )


def _method_error(exc: finance_method_service.MethodSwitchError) -> HTTPException:
    status_code = 409 if exc.code in ("already_double", "book_archived", "accounting_disabled", "open_items_inconsistent") else 422
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


@router.post("/finance/books/{book_id}/method-preview", response_model=BookMethodPreview)
def preview_method_switch(
    book_id: uuid.UUID, payload: BookMethodSwitch, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Vorschau der Eröffnungsbuchungen der Umstellung (nichts gespeichert: SAVEPOINT, danach verworfen)."""
    _switch_access(db, user)
    book = _book_or_404(db, user, book_id)
    try:
        data = finance_method_service.preview(db, book, chart=payload.chart, actor_user_id=user.user_id)
    except finance_method_service.MethodSwitchError as exc:
        # Der SAVEPOINT der Vorschau ist schon verworfen; hier wurde nichts geschrieben
        raise _method_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Preview could not be computed") from exc
    return BookMethodPreview(
        book_id=data.book_id, chart=data.chart, accounts_added=data.accounts_added,
        receivables=data.receivables, receivables_rappen=data.receivables_rappen,
        payables=data.payables, payables_rappen=data.payables_rappen, skipped=data.skipped,
        entries=[
            MethodPreviewEntry(
                entry_date=e.entry_date, description=e.description, kind=e.kind, document_number=e.document_number,
                lines=[MethodPreviewLine(account_number=ln.account_number, account_name=ln.account_name,
                                         debit_rappen=ln.debit_rappen, credit_rappen=ln.credit_rappen, currency=ln.currency)
                       for ln in e.lines],
            )
            for e in data.entries
        ],
    )


@router.post("/finance/books/{book_id}/method", response_model=FinanceBookRead)
def switch_method(
    book_id: uuid.UUID, payload: BookMethodSwitch, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Buch auf doppelte Buchhaltung umstellen (Vorlage, Geldkonten, offene Posten eröffnen). Auditiert."""
    _switch_access(db, user)
    book = _book_or_404(db, user, book_id)
    try:
        result = finance_method_service.switch(db, book, chart=payload.chart, actor_user_id=user.user_id)
    except finance_method_service.MethodSwitchError as exc:
        db.rollback()
        raise _method_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Method could not be switched") from exc
    if book.is_default:
        # Standard-Buch: schaltet die Buchhaltung der Organisation ein - gleicher Audit-Eintrag wie PUT /accounting/settings
        audit.log(
            db, action="finance_accounting.switched", actor=user, entity_type="tenant", entity_id=user.current_tenant_id,
            details={"enabled": True, "chart": book.chart, "accounts_added": result.added, "accounts_grouped": result.grouped,
                     "money_numbered": result.numbered,
                     "renumbered": [{"template_key": k, "old": o, "new": n} for k, o, n in result.renumbered],
                     "conflicts": [{"template_key": k, "number": n} for k, n in result.conflicts],
                     **({"opened": result.opened} if result.opened else {})},
            commit=False,
        )
    audit.log(
        db, action="finance_book.method_switched", actor=user, entity_type="finance_book", entity_id=book.id,
        details={"method": book.method, "chart": book.chart, "accounts_added": result.added,
                 **({"opened": result.opened} if result.opened else {})},
        commit=False,
    )
    db.commit()
    return _read(book)


# ── Rückweg: doppelte Buchhaltung -> Kassenbuch (1.19, Mockup Nr. 91 Fassung 2) ───────────────────


def _back_access(user: CurrentUser) -> None:
    """Wie das Ausschalten der Buchhaltung: Einstellungen und Finanzen verwalten und - weil die Methode bestimmt, was
    künftig gebucht und abgeschlossen wird - Jahresabschluss (``finances.close``, vgl. Security-Review F1 am Schalter)."""
    require_permission(user, P.SETTINGS_MANAGE)
    require_permission(user, P.FINANCES_MANAGE)
    require_permission(user, P.FINANCES_CLOSE)
    require_feature(user, F.FINANCE, write=True)


def _back_error(exc: finance_method_back_service.MethodBackError) -> HTTPException:
    status_code = 422 if exc.code == "not_understood" else 409
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": str(exc)})


def _back_read(result: finance_method_back_service.BackCheck) -> MethodBackCheckRead:
    return MethodBackCheckRead(
        book_id=result.book.public_id, effective_from=result.effective_from, effective_label=result.effective_label,
        immediate=result.immediate, planned=result.book.cashbook_planned_from is not None, allowed=result.allowed,
        blockers=[MethodBackBlockerRead(code=b.code, count=b.count, amount_rappen=b.amount_rappen, details=b.details)
                  for b in result.blockers],
        closed_years=result.closed_years, open_years_before=result.open_years_before,
    )


@router.get("/finance/books/{book_id}/method-back", response_model=MethodBackCheckRead)
def check_method_back(book_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Prüfliste und Stichtag der Umstellung auf das Kassenbuch (nur lesen)."""
    _back_access(user)
    book = _book_or_404(db, user, book_id)
    try:
        return _back_read(finance_method_back_service.check(db, book))
    except finance_method_back_service.MethodBackError as exc:
        raise _back_error(exc) from exc


@router.post("/finance/books/{book_id}/method-back", response_model=MethodBackCheckRead)
def request_method_back(
    book_id: uuid.UUID, payload: MethodBackRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Auf das Kassenbuch umstellen (sofort zum Beginn des laufenden Jahres) bzw. auf den nächsten Jahresbeginn planen.
    Blockiert, solange die Prüfliste etwas meldet. Nichts wird umgebucht. Auditiert."""
    _back_access(user)
    book = _book_or_404(db, user, book_id)
    try:
        result = finance_method_back_service.request(db, book, understood=payload.understood, actor_user_id=user.user_id)
    except finance_method_back_service.MethodBackError as exc:
        # Erwartete Ablehnungen fallen vor dem ersten Schreiben (Sperre und Prüfung zuerst): kein Rollback nötig
        raise _back_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Method could not be switched") from exc
    action = "finance_book.method_switched" if result.immediate else "finance_book.method_switch_planned"
    audit.log(db, action=action, actor=user, entity_type="finance_book", entity_id=result.book.id,
              details={"method": "cashbook", "from": result.effective_from.isoformat()}, commit=False)
    db.commit()
    return _back_read(result)


@router.delete("/finance/books/{book_id}/method-back", status_code=status.HTTP_204_NO_CONTENT)
def cancel_method_back(book_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Geplante Umstellung auf das Kassenbuch aufheben."""
    _back_access(user)
    book = _book_or_404(db, user, book_id)
    try:
        finance_method_back_service.cancel(db, book, actor_user_id=user.user_id)
    except finance_method_back_service.MethodBackError as exc:
        raise _back_error(exc) from exc
    audit.log(db, action="finance_book.method_switch_cancelled", actor=user, entity_type="finance_book", entity_id=book.id,
              details={"method": "cashbook"}, commit=False)
    db.commit()
