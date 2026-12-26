"""Öffentliche Seite «An- oder abmelden» (/termin): persönlicher Link aus Erinnerung bzw. Einladung, ohne
Login (app/services/event_rsvp_link_service.py, 1.19 Roadmap D1).

- Der Token steht immer im Body, nie in Pfad oder Query; alles läuft über POST (Origin-Prüfung).
- Lesen ändert nichts (nur «zuletzt benutzt»); erst die Antwort mit Klick schreibt die Rückmeldung.
- Jede ungültige Anfrage (unbekannt, abgelaufen, widerrufen, fremde Organisation, vertraulich,
  ausgeschaltet, nicht mehr eingeladen) bekommt dieselbe 404-Antwort ohne Hinweis, woran es liegt.
- Rate-Limit je IP und je Link; Antworten strenger.
- Datensparsam: Organisation, Vorname, Titel, Datum, Zeit, Ort und die eigene Antwort - keine
  Teilnehmerliste, keine Leitung, keine Adressen, keine Notiz.
"""
from __future__ import annotations

from datetime import date, datetime, time
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.client_ip import rate_limit_source
from app.core.db import get_db, system_scope_dependency
from app.core.rate_limit import enforce_rate_limit
from app.services import event_rsvp_link_service as link_service

# Persönlicher Termin-Link: Token-Auflösung im Systemkontext (M8), danach bindet der Dienst den Mandanten
router = APIRouter(dependencies=[Depends(system_scope_dependency("public_link:event_rsvp"))])

INVALID = "Dieser Link ist nicht mehr gültig"
NO_STORE = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"}
ReasonCategory = Literal["none", "work", "holiday", "health", "other"]


class RsvpTokenBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: str = Field(min_length=10, max_length=link_service.TOKEN_MAX_LENGTH)


class RsvpAnswerBody(RsvpTokenBody):
    # R2: Zu-/Absage und Grund nur aus der Auswahl - eine freie Notiz lehnt extra="forbid" ab
    rsvp: Literal["accepted", "declined"]
    reason_category: ReasonCategory | None = None


class RsvpViewRead(BaseModel):
    tenant_name: str
    first_name: str | None
    title: str
    event_date: date
    event_end_date: date | None
    start_time: time | None
    end_time: time | None
    location: str | None
    # open · cancelled · started · deadline · closed
    state: str
    deadline_at: datetime | None
    rsvp: str | None
    rsvp_late: bool
    reason_category: str | None


def _limit(request: Request, token: str, action: str, *, per_ip: int, per_token: int) -> None:
    enforce_rate_limit(f"event-rsvp-ip:{action}:{rate_limit_source(request)}", limit=per_ip, period_seconds=15 * 60)
    enforce_rate_limit(f"event-rsvp-token:{action}:{link_service.hash_token(token)[:16]}", limit=per_token, period_seconds=60 * 60)


def _invalid() -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "link_invalid", "message": INVALID})


def _resolve_or_404(db: Session, token: str) -> link_service.Access:
    access = link_service.resolve(db, token)
    if access is None:
        raise _invalid()
    return access


def _view(db: Session, access: link_service.Access) -> RsvpViewRead:
    event = access.event
    rsvp, late, category = link_service.own_answer(db, access)
    return RsvpViewRead(
        tenant_name=access.tenant_name,
        # Nur der Vorname (Datensparsamkeit); ohne Vorname grüsst die Seite neutral
        first_name=(access.person.first_name or "").strip() or None,
        title=event.title, event_date=event.event_date, event_end_date=event.event_end_date,
        start_time=event.start_time, end_time=event.end_time, location=event.location,
        state=link_service.state_of(event), deadline_at=event.rsvp_deadline_at,
        rsvp=rsvp, rsvp_late=late, reason_category=category,
    )


@router.post("/public/event-rsvp/view", response_model=RsvpViewRead)
def view_rsvp(body: RsvpTokenBody, request: Request, response: Response, db: Session = Depends(get_db)):
    """Termin und eigene Antwort ansehen - ändert nichts an der Rückmeldung."""
    _limit(request, body.token, "view", per_ip=60, per_token=120)
    response.headers.update(NO_STORE)
    return _view(db, _resolve_or_404(db, body.token))


@router.post("/public/event-rsvp/answer", response_model=RsvpViewRead)
def answer_rsvp(body: RsvpAnswerBody, request: Request, response: Response, db: Session = Depends(get_db)):
    """«Ich komme» / «Ich komme nicht» bestätigen (Kanal «link»)."""
    _limit(request, body.token, "answer", per_ip=20, per_token=20)
    response.headers.update(NO_STORE)
    access = _resolve_or_404(db, body.token)
    try:
        link_service.answer(db, access, body.rsvp, body.reason_category)
    except link_service.AnswerRejected as exc:
        # Nichts geschrieben (Zustand vor der Änderung geprüft); get_db schliesst die Session
        if exc.code == "invalid":
            raise _invalid() from exc
        raise HTTPException(
            status_code=409, detail={"code": f"rsvp_{exc.code}", "message": "Eine Rückmeldung ist nicht mehr möglich"},
        ) from exc
    return _view(db, _resolve_or_404(db, body.token))
