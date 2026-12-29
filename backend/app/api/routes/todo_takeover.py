"""Pendenzen aus einem früheren, ähnlichen Termin übernehmen (hocX 1.20, services/todo_takeover_service.py).

Rechte wie das Erfassen einer Pendenz (``POST /todos``: meetings.edit) plus Lesen (meetings.read); Quell- und
Zieltermin nur, wenn die Person sie sieht (``event_read_scope``), Pendenzen nur, wenn sie sie sieht
(``todo_read_scope``). Kein Abo-Feature (Grundfunktion wie Termine und Pendenzen). Fremde, unbekannte und
unsichtbare Termine ergeben dieselbe 404.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.schemas.todo_takeover import TakeoverApply, TakeoverCandidates, TakeoverProposal, TakeoverResult
from app.services import todo_takeover_service as takeover
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()


def _error(exc: takeover.TakeoverError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail={"code": exc.code, "message": str(exc)})


@router.get("/events/{event_id}/todo-takeover/candidates", response_model=TakeoverCandidates)
def takeover_candidates(event_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Frühere Termine mit übernehmbaren Pendenzen: Vorschläge (gleicher Tag, ähnlicher Titel), weitere
    zur Auswahl und der dezente Hinweis (bester Vorschlag mit vorausgewählten Pendenzen)."""
    require_permission(user, P.MEETINGS_READ)
    require_permission(user, P.MEETINGS_EDIT)
    try:
        target = takeover.readable_event(db, user, event_id)
        return takeover.candidates(db, user, target)
    except takeover.TakeoverError as exc:
        raise _error(exc) from exc


@router.get("/events/{event_id}/todo-takeover/proposal", response_model=TakeoverProposal)
def takeover_proposal(
    event_id: uuid.UUID,
    source: uuid.UUID = Query(..., description="Öffentliche ID des früheren Termins"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Vorschlag je Pendenz des früheren Termins: Auswahl, neue Verantwortliche mit Begründung, Frist."""
    require_permission(user, P.MEETINGS_READ)
    require_permission(user, P.MEETINGS_EDIT)
    try:
        target = takeover.readable_event(db, user, event_id)
        origin = takeover.readable_event(db, user, source)
        return takeover.proposal(db, user, origin, target)
    except takeover.TakeoverError as exc:
        raise _error(exc) from exc


@router.post("/events/{event_id}/todo-takeover", response_model=TakeoverResult)
def takeover_apply(
    event_id: uuid.UUID,
    payload: TakeoverApply,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Ausgewählte Pendenzen als neue, offene Pendenzen am Termin anlegen (eine Transaktion)."""
    require_permission(user, P.MEETINGS_READ)
    require_permission(user, P.MEETINGS_EDIT)
    try:
        target = takeover.readable_event(db, user, event_id)
        origin = takeover.readable_event(db, user, payload.source_event_id)
        created, skipped = takeover.apply(db, user, origin, target, payload)
        audit.log(
            db, action="todo.taken_over", actor=user, entity_type="event", entity_id=target.id,
            details=takeover.audit_details(origin, created, skipped), commit=False,
        )
        db.commit()
    except takeover.TakeoverError as exc:
        db.rollback()
        raise _error(exc) from exc
    except IntegrityError as exc:
        # Gleichzeitige Übernahme derselben Pendenz (uq_protocol_todo_takeover)
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "takeover_conflict", "message": "Die Pendenzen wurden gerade übernommen."}) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Todos could not be taken over") from exc
    return TakeoverResult(created=len(created), skipped=skipped)
