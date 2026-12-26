"""Einladung und Protokoll versenden (1.19, Roadmap D3; Entscheide R9-R11).

Vorschau (GET, ändert nichts) und Versand (POST). Rechte: Einladung = «Sitzungen bearbeiten» oder
Leitung des Termins; Protokoll = «Sitzungen bearbeiten» und selbst lesebefugt. Fremde/unbekannte
bzw. nicht lesbare Termine/Protokolle: 404 (kein Existenz-Orakel); lesbar, aber ohne Versandrecht: 403.
Empfänger bestimmt der Server; der Client schickt nur Abwahlen.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models import Event, MeetingDispatch, Protocol
from app.services import meeting_dispatch_service as service
from app.services import notification_classification, public_id_service
from app.services.audit_service import AuditService
from app.services.event_visibility import event_read_scope

router = APIRouter()
audit = AuditService()


class DispatchRecipientRead(BaseModel):
    id: uuid.UUID
    name: str
    # None = erhält E-Mail; mail_off = nur in hocX; sonst ausgegraut (no_email, no_login, invalid_email …)
    reason: str | None = None


class DispatchHistoryRead(BaseModel):
    id: uuid.UUID
    created_at: datetime
    recipient_count: int
    sent: int
    failed: int
    queued: int
    skipped: int
    pdf: bool = False


class DispatchPreviewRead(BaseModel):
    kind: Literal["invitation", "protocol"]
    title: str
    event_date: date | None = None
    confidential: bool
    draft: bool
    recipients: list[DispatchRecipientRead]
    agenda: list[str] = []
    pdf_available: bool = False
    pdf_reason: str | None = None
    rsvp_available: bool = False
    default_subject: str
    email_enabled: bool = False
    history: list[DispatchHistoryRead] = []


class DispatchSend(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str = Field(min_length=1, max_length=service.MAX_SUBJECT)
    body: str = Field(default="", max_length=service.MAX_BODY)
    # Einladung: agenda, ics, rsvp; Protokoll: pdf
    options: dict[str, bool] = Field(default_factory=dict, max_length=8)
    excluded: list[uuid.UUID] = Field(default_factory=list, max_length=service.MAX_CANDIDATES)
    test: bool = False


class DispatchSent(BaseModel):
    id: uuid.UUID
    recipient_count: int
    test: bool


def _event_or_404(db: Session, user: CurrentUser, event_id: uuid.UUID) -> Event:
    event = public_id_service.get_by_public_id(db, Event, event_id, tenant_id=user.current_tenant_id)
    if event is None or not event_read_scope(user).can_read(event):
        raise HTTPException(status_code=404, detail="Event not found")
    return event


def _protocol_or_404(db: Session, user: CurrentUser, protocol_id: uuid.UUID) -> Protocol:
    from app.services.access_service import AccessService

    protocol = public_id_service.get_by_public_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
    if protocol is None or not AccessService().can_read_protocol(db, user, protocol.id):
        raise HTTPException(status_code=404, detail="Protokoll nicht gefunden")
    return protocol


def _email_enabled(db: Session) -> bool:
    from app.models import PlatformNotificationSettings

    platform = db.get(PlatformNotificationSettings, 1)
    return bool(platform and platform.email_enabled)


def _history(db: Session, rows: list[MeetingDispatch]) -> list[DispatchHistoryRead]:
    result = []
    for row in rows:
        counts = service.summary(db, row)
        result.append(DispatchHistoryRead(
            id=row.public_id, created_at=row.created_at, recipient_count=row.recipient_count, sent=counts["sent"], failed=counts["failed"],
            queued=counts["queued"], skipped=counts["skipped"], pdf=bool((row.options or {}).get("pdf")),
        ))
    return result


def _recipients(preview: service.Preview) -> list[DispatchRecipientRead]:
    return [
        DispatchRecipientRead(id=candidate.participant.public_id, name=candidate.participant.display_name or "", reason=candidate.reason)
        for candidate in preview.candidates
    ]


def _error(exc: service.DispatchError) -> HTTPException:
    status = 429 if exc.code == "test_limit" else 400
    return HTTPException(status_code=status, detail={"code": f"dispatch_{exc.code}", "message": str(exc)})


# ── Einladung ────────────────────────────────────────────────────────────────


@router.get("/events/{event_id}/dispatch/preview", response_model=DispatchPreviewRead)
def preview_invitation(event_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_READ)
    event = _event_or_404(db, user, event_id)
    if not service.can_send_invitation(user, event):
        raise HTTPException(status_code=403, detail="Keine Berechtigung zum Versenden")
    preview = service.preview_invitation(db, event, user)
    confidential = not notification_classification.shows_details(preview.level)
    return DispatchPreviewRead(
        kind="invitation", title=event.title, event_date=event.event_date, confidential=confidential, draft=False,
        recipients=_recipients(preview), agenda=preview.agenda, rsvp_available=preview.rsvp_available,
        default_subject=event.title[: service.MAX_SUBJECT], email_enabled=_email_enabled(db),
        history=_history(db, service.history(db, user.current_tenant_id, event_id=event.id)),
    )


@router.post("/events/{event_id}/dispatch/send", response_model=DispatchSent)
def send_invitation(event_id: uuid.UUID, payload: DispatchSend, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_READ)
    event = _event_or_404(db, user, event_id)
    if not service.can_send_invitation(user, event):
        raise HTTPException(status_code=403, detail="Keine Berechtigung zum Versenden")
    enforce_rate_limit(f"meeting_dispatch:{user.user_id}", limit=30, period_seconds=3600)
    try:
        dispatch = service.send(
            db, user, event=event, subject=payload.subject, body=payload.body, options=payload.options,
            excluded=set(payload.excluded), test=payload.test,
        )
    except service.DispatchError as exc:
        db.rollback()
        raise _error(exc) from exc
    audit.log(db, action="meeting.dispatch_sent", actor=user, entity_type="event", entity_id=event.id, commit=False, details={
        "kind": "invitation", "count": dispatch.recipient_count, "test": payload.test, "options": dispatch.options,
    })
    db.commit()
    return DispatchSent(id=dispatch.public_id, recipient_count=dispatch.recipient_count, test=payload.test)


# ── Protokoll ────────────────────────────────────────────────────────────────


@router.get("/protocols/{protocol_id}/dispatch/preview", response_model=DispatchPreviewRead)
def preview_protocol(protocol_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_EDIT)
    protocol = _protocol_or_404(db, user, protocol_id)
    if not service.can_send_protocol(db, user, protocol):
        raise HTTPException(status_code=403, detail="Keine Berechtigung zum Versenden")
    preview = service.preview_protocol(db, protocol)
    confidential = not notification_classification.shows_details(preview.level)
    event = db.get(Event, protocol.event_id) if protocol.event_id else None
    return DispatchPreviewRead(
        kind="protocol", title=protocol.title or protocol.protocol_number or "", event_date=event.event_date if event else None,
        confidential=confidential, draft=preview.draft, recipients=_recipients(preview),
        pdf_available=preview.pdf_available, pdf_reason=preview.pdf_reason,
        default_subject=(protocol.title or protocol.protocol_number or "")[: service.MAX_SUBJECT] or "Protokoll",
        email_enabled=_email_enabled(db), history=_history(db, service.history(db, user.current_tenant_id, protocol_id=protocol.id)),
    )


@router.post("/protocols/{protocol_id}/dispatch/send", response_model=DispatchSent)
def send_protocol(protocol_id: uuid.UUID, payload: DispatchSend, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_EDIT)
    protocol = _protocol_or_404(db, user, protocol_id)
    if not service.can_send_protocol(db, user, protocol):
        raise HTTPException(status_code=403, detail="Keine Berechtigung zum Versenden")
    enforce_rate_limit(f"meeting_dispatch:{user.user_id}", limit=30, period_seconds=3600)
    try:
        dispatch = service.send(
            db, user, protocol=protocol, subject=payload.subject, body=payload.body, options=payload.options,
            excluded=set(payload.excluded), test=payload.test,
        )
    except service.DispatchError as exc:
        db.rollback()
        raise _error(exc) from exc
    audit.log(db, action="meeting.dispatch_sent", actor=user, entity_type="protocol", entity_id=protocol.id, commit=False, details={
        "kind": "protocol", "count": dispatch.recipient_count, "test": payload.test, "draft": dispatch.draft, "options": dispatch.options,
    })
    if dispatch.options.get("pdf"):
        # SECURITY-RULES 4.4 (Ausnahme 1.19): unverschlüsseltes Protokoll-PDF per Mail - ohne Inhalt auditiert
        audit.log(db, action="protocol.mail_exported", actor=user, entity_type="protocol", entity_id=protocol.id, commit=False, details={
            "count": dispatch.recipient_count, "encrypted": False, "test": payload.test,
        })
    db.commit()
    return DispatchSent(id=dispatch.public_id, recipient_count=dispatch.recipient_count, test=payload.test)


# ── Erneut senden (nur Fehlgeschlagene) ──────────────────────────────────────


@router.post("/dispatches/{dispatch_id}/retry", response_model=DispatchSent)
def retry_dispatch(dispatch_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_READ)
    dispatch = public_id_service.get_by_public_id(db, MeetingDispatch, dispatch_id, tenant_id=user.current_tenant_id)
    if dispatch is None:
        raise HTTPException(status_code=404, detail="Versand nicht gefunden")
    if dispatch.kind == "invitation":
        event = db.get(Event, dispatch.event_id)
        if event is None or not event_read_scope(user).can_read(event):
            raise HTTPException(status_code=404, detail="Versand nicht gefunden")
        allowed = service.can_send_invitation(user, event)
    else:
        protocol = _protocol_or_404(db, user, db.get(Protocol, dispatch.protocol_id).public_id) if dispatch.protocol_id else None
        allowed = protocol is not None and service.can_send_protocol(db, user, protocol)
    if not allowed:
        raise HTTPException(status_code=403, detail="Keine Berechtigung zum Versenden")
    enforce_rate_limit(f"meeting_dispatch:{user.user_id}", limit=30, period_seconds=3600)
    count = service.retry_failed(db, dispatch)
    audit.log(db, action="meeting.dispatch_retried", actor=user, entity_type="event" if dispatch.kind == "invitation" else "protocol",
              entity_id=dispatch.event_id or dispatch.protocol_id, commit=False, details={"count": count})
    db.commit()
    return DispatchSent(id=dispatch.public_id, recipient_count=count, test=dispatch.is_test)

