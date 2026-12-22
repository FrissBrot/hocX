"""Kassenübergabe-Assistent / Kassenprüfung (Paket 6, hocX 1.18).

Geführte Übergabe beim Wechsel des Kassiers (oder Prüfung durch den Revisor): der Stand je Geldkonto
zum Stichtag wird eingefroren und von beiden Seiten bestätigt.

- ``GET  /finance/handovers``            – Liste bisheriger Übergaben des aktiven Buchs
- ``POST /finance/handovers``            – Übergabe starten (Snapshot je Geldkonto einfrieren)
- ``GET  /finance/handovers/{id}``       – Detail inkl. Snapshot und aktueller Abweichung
- ``PATCH /finance/handovers/{id}``      – Bemerkung ändern (nur offen)
- ``POST /finance/handovers/{id}/refresh`` – Snapshot neu berechnen (nur offen; setzt Bestätigungen zurück)
- ``POST /finance/handovers/{id}/confirm`` – eine Seite bestätigen (Akteur serverseitig; Step-up)
- ``POST /finance/handovers/{id}/cancel``  – Übergabe abbrechen (nur offen)

Lesen mit ``finances.read``, Verwalten mit ``finances.manage`` und Feature ``finance`` (Schreiben) –
wie der Innentransfer auf der Finanz-Feature-Ebene, damit die Übergabe auch für ein reines Kassenbuch
funktioniert (Saldo je Geldkonto gibt es in beiden Methoden). Das Bestätigen verlangt zusätzlich eine
frische starke Anmeldung (Step-up ``finance.handover_confirm``); den bestätigenden Akteur setzt der
Server aus der Sitzung, nie der Client (fälschungssicher). Alles je Buch/Mandant gefiltert (RLS).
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
from app.models.entities import CashHandover, FinanceAccount, FinanceBook
from app.schemas.finance_handover import (
    HandoverConfirm,
    HandoverConfirmationRead,
    HandoverCreate,
    HandoverLineRead,
    HandoverNoteUpdate,
    HandoverRead,
    HandoverSummaryRead,
    HandoverTotalRead,
)
from app.services import finance_book_service, finance_confirm, finance_handover_service, public_id_service
from app.services.audit_service import AuditService
from app.services.finance_handover_service import HandoverError

router = APIRouter()
audit = AuditService()


def _handover_exc(exc: HandoverError) -> HTTPException:
    if exc.code in ("book_not_found", "book_missing", "person_not_found"):
        return HTTPException(status_code=404, detail={"code": exc.code, "message": str(exc)})
    if exc.code in ("not_open", "already_confirmed"):
        return HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)})
    return HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)})


def _resolve_book(db: Session, tenant_id: int, book: uuid.UUID | None) -> FinanceBook | None:
    try:
        return finance_book_service.resolve_book(db, tenant_id, book)
    except finance_book_service.BookError as exc:
        raise HTTPException(status_code=404, detail="Book not found") from exc


def _get_or_404(db: Session, user: CurrentUser, handover_id: uuid.UUID) -> CashHandover:
    handover = finance_handover_service.get_handover(db, user.current_tenant_id, handover_id)
    if handover is None:
        raise HTTPException(status_code=404, detail="Handover not found")
    return handover


def _confirmation(db: Session, tenant_id: int, at, by_id: int | None) -> HandoverConfirmationRead:
    return HandoverConfirmationRead(
        confirmed=at is not None,
        confirmed_at=at,
        confirmed_by_name=finance_handover_service.person_name(db, tenant_id, by_id),
    )


def _read(db: Session, user: CurrentUser, handover: CashHandover) -> HandoverRead:
    tenant_id = user.current_tenant_id
    book = db.get(FinanceBook, handover.book_id)
    rows = finance_handover_service.lines(db, handover)
    # öffentliche IDs der Konten in einem Zug (die Konten existieren, solange eine Snapshot-Zeile auf
    # sie zeigt: der FK kaskadiert, der Frozen-Guard schützt bestätigte Übergaben).
    account_ids = [row.finance_account_id for row in rows]
    public_by_internal: dict[int, uuid.UUID] = {}
    if account_ids:
        for internal, public in db.execute(
            select(FinanceAccount.id, FinanceAccount.public_id).where(FinanceAccount.id.in_(account_ids))
        ):
            public_by_internal[int(internal)] = public
    # Abweichung nur für offene Übergaben anzeigen; bestätigte/abgebrochene sind eingefroren.
    live = (
        finance_handover_service.money_account_balances(db, handover.book_id, handover.as_of_date)
        if handover.status == "open"
        else {}
    )
    line_reads: list[HandoverLineRead] = []
    totals: dict[str, int] = {}
    has_drift = False
    for row in rows:
        # Fehlt das Konto im aktuellen Stand (alle Buchungen bis zum Stichtag nachträglich gelöscht),
        # ist der Live-Saldo 0 - nicht der eingefrorene Wert; sonst bliebe eine echte Änderung
        # (Drift 0) unbemerkt. Bei bestätigten/abgebrochenen Übergaben wird keine Abweichung gezeigt.
        live_balance = live.get(row.finance_account_id, 0) if handover.status == "open" else row.balance_rappen
        drift = live_balance - row.balance_rappen
        if handover.status == "open" and drift != 0:
            has_drift = True
        line_reads.append(
            HandoverLineRead(
                line_id=row.public_id,
                account_id=public_by_internal.get(row.finance_account_id, uuid.UUID(int=0)),
                account_name=row.account_name,
                currency=row.currency,
                balance_rappen=row.balance_rappen,
                live_balance_rappen=live_balance,
                drift_rappen=drift,
            )
        )
        totals[row.currency] = totals.get(row.currency, 0) + row.balance_rappen
    # Ein Geldkonto mit Saldo zum Stichtag, das nicht im Snapshot steht (nach dem Einfrieren angelegt
    # bzw. rückdatiert gebucht), ist ebenfalls eine Abweichung - der Stand sollte neu berechnet werden.
    if handover.status == "open":
        snapshot_ids = {row.finance_account_id for row in rows}
        if any(account_id not in snapshot_ids and balance != 0 for account_id, balance in live.items()):
            has_drift = True
    return HandoverRead(
        id=handover.public_id,
        book_id=book.public_id if book is not None else uuid.UUID(int=0),
        as_of_date=handover.as_of_date,
        status=handover.status,
        outgoing_name=handover.outgoing_name,
        incoming_name=handover.incoming_name,
        note=handover.note,
        outgoing=_confirmation(db, tenant_id, handover.outgoing_confirmed_at, handover.outgoing_confirmed_by),
        incoming=_confirmation(db, tenant_id, handover.incoming_confirmed_at, handover.incoming_confirmed_by),
        both_confirmed=handover.status == "confirmed",
        confirmed_at=handover.confirmed_at,
        lines=line_reads,
        totals=[HandoverTotalRead(currency=cur, total_rappen=total) for cur, total in sorted(totals.items())],
        has_drift=has_drift,
        created_at=handover.created_at,
    )


@router.get("/finance/handovers", response_model=list[HandoverSummaryRead])
def list_handovers(
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.FINANCE, write=False)
    resolved = _resolve_book(db, user.current_tenant_id, book)
    book_id = resolved.id if resolved is not None else 0
    handovers = finance_handover_service.list_handovers(db, user.current_tenant_id, book_id)
    counts = finance_handover_service.account_counts(db, [h.id for h in handovers])
    return [
        HandoverSummaryRead(
            id=handover.public_id,
            book_id=resolved.public_id if resolved is not None else uuid.UUID(int=0),
            as_of_date=handover.as_of_date,
            status=handover.status,
            outgoing_name=handover.outgoing_name,
            incoming_name=handover.incoming_name,
            both_confirmed=handover.status == "confirmed",
            confirmed_at=handover.confirmed_at,
            account_count=counts.get(handover.id, 0),
            created_at=handover.created_at,
        )
        for handover in handovers
    ]


@router.post("/finance/handovers", response_model=HandoverRead, status_code=201)
def create_handover(
    payload: HandoverCreate,
    book: Annotated[uuid.UUID | None, Query()] = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=True)
    try:
        handover = finance_handover_service.create_handover(
            db,
            user.current_tenant_id,
            actor_user_id=user.user_id,
            book_public_id=book,
            as_of=payload.as_of_date,
            outgoing_person_id=payload.outgoing_person_id,
            incoming_person_id=payload.incoming_person_id,
            outgoing_name=payload.outgoing_name,
            incoming_name=payload.incoming_name,
            note=payload.note,
        )
    except HandoverError as exc:
        db.rollback()
        raise _handover_exc(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Handover could not be created") from exc
    audit.log(
        db, action="finance.handover_created", actor=user, entity_type="cash_handover", entity_id=handover.id,
        details={"book_id": handover.book_id, "as_of_date": handover.as_of_date.isoformat()}, commit=False,
    )
    db.commit()
    db.refresh(handover)
    return _read(db, user, handover)


@router.get("/finance/handovers/{handover_id}", response_model=HandoverRead)
def get_handover(
    handover_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.FINANCE, write=False)
    return _read(db, user, _get_or_404(db, user, handover_id))


@router.patch("/finance/handovers/{handover_id}", response_model=HandoverRead)
def update_note(
    handover_id: uuid.UUID,
    payload: HandoverNoteUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=True)
    handover = _get_or_404(db, user, handover_id)
    try:
        finance_handover_service.update_note(db, handover, note=payload.note, actor_user_id=user.user_id)
    except HandoverError as exc:
        db.rollback()
        raise _handover_exc(exc) from exc
    db.commit()
    db.refresh(handover)
    return _read(db, user, handover)


@router.post("/finance/handovers/{handover_id}/refresh", response_model=HandoverRead)
def refresh_handover(
    handover_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=True)
    handover = _get_or_404(db, user, handover_id)
    try:
        finance_handover_service.refresh_snapshot(db, handover, actor_user_id=user.user_id)
    except HandoverError as exc:
        db.rollback()
        raise _handover_exc(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Handover could not be refreshed") from exc
    db.commit()
    db.refresh(handover)
    return _read(db, user, handover)


@router.post("/finance/handovers/{handover_id}/confirm", response_model=HandoverRead)
def confirm_handover(
    handover_id: uuid.UUID,
    payload: HandoverConfirm,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=True)
    # Fälschungssicher: frische starke Anmeldung, bevor das Objekt geladen wird; der Akteur kommt aus
    # der Sitzung (user.user_id), nie aus dem Client.
    finance_confirm.require_confirmation(user, "finance.handover_confirm")
    handover = _get_or_404(db, user, handover_id)
    try:
        finance_handover_service.confirm(db, handover, side=payload.side, actor_user_id=user.user_id)
    except HandoverError as exc:
        db.rollback()
        raise _handover_exc(exc) from exc
    audit.log(
        db, action="finance.handover_confirmed", actor=user, entity_type="cash_handover", entity_id=handover.id,
        details={"side": payload.side, "status": handover.status}, commit=False,
    )
    db.commit()
    db.refresh(handover)
    return _read(db, user, handover)


@router.post("/finance/handovers/{handover_id}/cancel", response_model=HandoverRead)
def cancel_handover(
    handover_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.FINANCES_MANAGE)
    require_feature(user, F.FINANCE, write=True)
    handover = _get_or_404(db, user, handover_id)
    try:
        finance_handover_service.cancel(db, handover, actor_user_id=user.user_id)
    except HandoverError as exc:
        db.rollback()
        raise _handover_exc(exc) from exc
    audit.log(
        db, action="finance.handover_cancelled", actor=user, entity_type="cash_handover", entity_id=handover.id,
        details={}, commit=False,
    )
    db.commit()
    db.refresh(handover)
    return _read(db, user, handover)
