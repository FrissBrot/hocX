"""Anlässe und Lager aus hitobito (hocX 1.12) unter Einstellungen › Externe Quellen › hitobito.

Rechte wie die hitobito-Verbindung: «Externe Quellen verwalten» (integrations.manage) **und**
«Personen verwalten» (participants.manage); wer Termine anlegt, verknüpft oder die Verknüpfung
aufhebt, braucht zusätzlich «Termine bearbeiten» (meetings.edit). Nur im eigenen Mandanten
(fremde IDs: 404). Antworten enthalten keine Personendaten aus hitobito, nur Zahlen je Rolle.
Abrufe bei hitobito sind je Person und Organisation begrenzt (wie der Mitglieder-Abgleich).
Fehler als detail={code, message}.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal, NoReturn

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.services.event_labels import label_shown_everywhere
from app.services.event_visibility import event_read_scope
from app.core.db import get_db
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models.entities import Event
from app.models.hitobito_event_entities import HitobitoEventRule
from app.services import public_id_service
from app.services.connections import sync as base_sync
from app.services.connections.hitobito import events as hitobito_events
from app.services.connections.hitobito import people as hitobito
from app.services.setup import service as setup_service

router = APIRouter()

LinkState = Literal["pending", "linked", "ignored", "unlinked"]


class EventSettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: bool


class RoleTargetIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    people: str | None = Field(default=None, max_length=40)
    count: str | None = Field(default=None, max_length=40)


class FieldMapIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: bool = True
    dates: bool = True
    location: bool = True
    description: bool = True
    cancelled: bool = True
    texts: dict[str, str | None] = Field(default_factory=dict, max_length=5)
    times: dict[str, str | None] = Field(default_factory=dict, max_length=5)
    category_id: int | None = None
    tag: str | None = Field(default=None, max_length=100)


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Literal["create", "link", "ignore", "remap"]
    event_id: uuid.UUID | None = None
    field_map: FieldMapIn | None = None
    role_map: dict[str, RoleTargetIn] | None = Field(default=None, max_length=60)
    save_rule: bool = True
    auto_apply: bool | None = None


class EventsStatus(BaseModel):
    enabled: bool
    last_success_at: datetime | None
    last_attempt_at: datetime | None
    next_sync_at: datetime | None
    last_error_code: str | None
    counts: dict[str, int]


class EventRef(BaseModel):
    id: uuid.UUID
    title: str
    event_date: str
    event_end_date: str | None


class EventLinkRead(BaseModel):
    id: uuid.UUID
    external_id: str
    state: str
    remote_state: str
    title: str
    type: str
    starts_on: str | None
    ends_on: str | None
    start_time: str | None
    end_time: str | None
    location: str | None
    has_description: bool
    motto: str | None
    cost: str | None
    stats: dict[str, Any]
    field_map: dict[str, Any]
    role_map: dict[str, Any]
    from_rule: bool
    auto_apply: bool
    event: EventRef | None
    unlinked_people: int
    suggestions: list[dict[str, Any]] = []


class EventLinkPage(BaseModel):
    status: EventsStatus
    items: list[EventLinkRead]


class DecisionResult(BaseModel):
    result: str
    link: EventLinkRead


def _tenant(user: CurrentUser, *, write_events: bool = False) -> int:
    require_permission(user, P.INTEGRATIONS_MANAGE)
    require_permission(user, P.PARTICIPANTS_MANAGE)
    if write_events:
        require_permission(user, P.MEETINGS_EDIT)
    if user.current_tenant_id is None:
        raise HTTPException(status_code=400, detail="No active tenant")
    return user.current_tenant_id


def _fail(code: str, status_code: int = 400) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": code})


def _raise(exc: base_sync.SyncFailure) -> NoReturn:
    if exc.status >= 500:
        raise _fail(exc.code, exc.status) from exc
    raise _fail(exc.code, exc.status) from None


def _rate_limit(user: CurrentUser, tenant_id: int) -> None:
    enforce_rate_limit(f"hitobito-api-user:{user.user_id}", limit=30, period_seconds=600)
    enforce_rate_limit(f"hitobito-api-tenant:{tenant_id}", limit=120, period_seconds=3600)


def _connection(db: Session, tenant_id: int, connection_id: uuid.UUID, *, lock: bool = False):
    connection = hitobito.get_connection(db, tenant_id, connection_id, lock=lock)
    if connection is None:
        if lock and hitobito.get_connection(db, tenant_id, connection_id) is not None:
            raise _fail("sync_running", status.HTTP_409_CONFLICT)
        raise HTTPException(status_code=404, detail="Verbindung nicht gefunden")
    return connection


def _status(db: Session, connection) -> EventsStatus:
    row = hitobito_events.get_sync(db, connection)
    return EventsStatus(
        enabled=bool(row and row.enabled), last_success_at=row.last_success_at if row else None,
        last_attempt_at=row.last_attempt_at if row else None, next_sync_at=row.next_sync_at if row else None,
        last_error_code=row.last_error_code if row else None, counts=hitobito_events.counts(db, connection),
    )


def _read(db: Session, connection, link, *, with_suggestions: bool = False) -> EventLinkRead:
    snap = link.snapshot or {}
    if link.state in ("pending", "ignored"):
        field_map, role_map, from_rule = hitobito_events.default_maps(db, connection, link)
    else:
        field_map, role_map, from_rule = link.field_map or {}, link.role_map or {}, link.rule_id is not None
    rule = db.get(HitobitoEventRule, link.rule_id) if link.rule_id else None
    event = db.get(Event, link.event_id) if link.event_id else None
    if event is not None and event.tenant_id != connection.tenant_id:
        event = None
    return EventLinkRead(
        id=link.id, external_id=link.external_id, state=link.state, remote_state=link.remote_state,
        title=str(snap.get("title") or ""), type=str(snap.get("type") or "Event"), starts_on=snap.get("starts_on"),
        ends_on=snap.get("ends_on"), start_time=snap.get("start_time"), end_time=snap.get("end_time"), location=snap.get("location"),
        has_description=bool(snap.get("description")), motto=snap.get("motto"), cost=snap.get("cost"),
        stats=snap.get("stats") or {"roles": {}, "participations": 0, "guests": 0},
        field_map=field_map, role_map=role_map, from_rule=from_rule, auto_apply=bool(rule and rule.auto_apply),
        event=EventRef(
            # K6: Titel eines vertraulichen Termins nicht in der Abgleichsansicht
            id=event.public_id, title=event.title if label_shown_everywhere(event) else "—", event_date=event.event_date.isoformat(),
            event_end_date=event.event_end_date.isoformat() if event.event_end_date else None,
        ) if event is not None else None,
        unlinked_people=hitobito_events.unlinked_people(snap.get("stats") or {}, role_map),
        suggestions=hitobito_events.suggestions(db, connection.tenant_id, link) if with_suggestions else [],
    )


@router.get("/integrations/hitobito/connections/{connection_id}/events", response_model=EventLinkPage)
def list_hitobito_events(
    connection_id: uuid.UUID, state: LinkState = Query(default="pending"), db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Anlässe eines Zustands (neu, verknüpft, ignoriert, aufgehoben) mit Zahlen je Rolle."""
    tenant_id = _tenant(user)
    connection = _connection(db, tenant_id, connection_id)
    items = hitobito_events.list_links(db, connection, state=state)
    return EventLinkPage(
        status=_status(db, connection),
        items=[_read(db, connection, link, with_suggestions=state == "pending" and index < 50) for index, link in enumerate(items)],
    )


@router.put("/integrations/hitobito/connections/{connection_id}/events/settings", response_model=EventsStatus)
def update_hitobito_event_settings(
    connection_id: uuid.UUID, payload: EventSettingsIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Anlässe übernehmen ein- oder ausschalten. Ausschalten lässt Termine und Verknüpfungen stehen
    (kein Abgleich mehr, Felder bleiben gesperrt, bis die Verknüpfung aufgehoben wird)."""
    tenant_id = _tenant(user)
    connection = _connection(db, tenant_id, connection_id, lock=True)
    if payload.enabled:
        setup_service.ensure_dpa_accepted(db, tenant_id)
    hitobito_events.set_enabled(db, connection, payload.enabled, actor=user)
    db.commit()
    return _status(db, connection)


@router.post("/integrations/hitobito/connections/{connection_id}/events/sync", response_model=EventsStatus)
def sync_hitobito_events(connection_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Anlässe jetzt abrufen («Jetzt abrufen»)."""
    tenant_id = _tenant(user)
    setup_service.ensure_dpa_accepted(db, tenant_id)
    _rate_limit(user, tenant_id)
    connection = _connection(db, tenant_id, connection_id, lock=True)
    row = hitobito_events.get_sync(db, connection)
    if row is None or not row.enabled:
        raise _fail("events_disabled", status.HTTP_409_CONFLICT)
    try:
        result = hitobito_events.run(db, connection, actor=user)
    except base_sync.SyncFailure as exc:
        db.commit()  # Fehlerstand speichern
        _raise(exc)
    db.commit()
    hitobito_events.resync_events(db, result.touched_event_ids)
    return _status(db, connection)


def _link(db: Session, connection, link_id: uuid.UUID):
    link = hitobito_events.get_link(db, connection, link_id, lock=True)
    if link is None:
        raise HTTPException(status_code=404, detail="Anlass nicht gefunden")
    return link


@router.get("/integrations/hitobito/connections/{connection_id}/events/{link_id}", response_model=EventLinkRead)
def get_hitobito_event(
    connection_id: uuid.UUID, link_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    tenant_id = _tenant(user)
    connection = _connection(db, tenant_id, connection_id)
    link = hitobito_events.get_link(db, connection, link_id)
    if link is None:
        raise HTTPException(status_code=404, detail="Anlass nicht gefunden")
    return _read(db, connection, link, with_suggestions=link.state != "linked")


@router.post("/integrations/hitobito/connections/{connection_id}/events/{link_id}/decide", response_model=DecisionResult)
def decide_hitobito_event(
    connection_id: uuid.UUID, link_id: uuid.UUID, payload: DecisionIn, db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Entscheid zu einem Anlass: neu erstellen, mit bestehendem Termin verknüpfen, ignorieren oder
    die Zuordnung eines verknüpften Anlasses ändern. Holt die Teilnahmen frisch (Zahlen)."""
    tenant_id = _tenant(user, write_events=payload.action != "ignore")
    connection = _connection(db, tenant_id, connection_id)
    if payload.action != "ignore":
        setup_service.ensure_dpa_accepted(db, tenant_id)
        _rate_limit(user, tenant_id)
    link = _link(db, connection, link_id)
    event_id = None
    if payload.action == "link":
        if payload.event_id is None:
            raise _fail("event_required")
        event = public_id_service.get_by_public_id(db, Event, payload.event_id, tenant_id=tenant_id)
        # K6: ein Termin über der Clearance der Person ist für sie unbekannt (Schreiben nie weiter als Lesen)
        if event is None or not event_read_scope(user).can_read(event):
            raise HTTPException(status_code=404, detail="Termin nicht gefunden")
        event_id = event.id
    elif payload.action == "remap" and link.event_id is not None:
        linked = db.get(Event, link.event_id)
        if linked is not None and not event_read_scope(user).can_read(linked):  # K6: wie unbekannt
            raise HTTPException(status_code=404, detail="Termin nicht gefunden")
    field_map = payload.field_map.model_dump() if payload.field_map is not None else None
    role_map = {key: value.model_dump() for key, value in payload.role_map.items()} if payload.role_map is not None else None
    try:
        result = hitobito_events.decide(
            db, connection, link, action=payload.action, user=user, field_map=field_map, role_map=role_map, event_id=event_id,
            save_rule=payload.save_rule and payload.action != "ignore", auto_apply=payload.auto_apply,
        )
    except hitobito_events.MappingError as exc:
        db.rollback()
        raise _fail(exc.code) from None
    except base_sync.SyncFailure as exc:
        db.rollback()
        _raise(exc)
    db.commit()
    if link.event_id:
        hitobito_events.resync_events(db, [link.event_id])
    db.refresh(link)
    return DecisionResult(result=result, link=_read(db, connection, link))


@router.post("/integrations/hitobito/connections/{connection_id}/events/{link_id}/reopen", response_model=EventLinkRead)
def reopen_hitobito_event(
    connection_id: uuid.UUID, link_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Ignorierten Anlass wieder aufnehmen (wartet wieder auf einen Entscheid)."""
    tenant_id = _tenant(user)
    connection = _connection(db, tenant_id, connection_id)
    link = _link(db, connection, link_id)
    try:
        hitobito_events.reopen(db, connection, link)
    except base_sync.SyncFailure as exc:
        db.rollback()
        _raise(exc)
    db.commit()
    db.refresh(link)
    return _read(db, connection, link, with_suggestions=True)


def _event_link(db: Session, user: CurrentUser, event_id: uuid.UUID):
    tenant_id = _tenant(user, write_events=True)
    event = public_id_service.get_by_public_id(db, Event, event_id, tenant_id=tenant_id)
    if event is None or not event_read_scope(user).can_read(event):  # K6: wie unbekannt
        raise HTTPException(status_code=404, detail="Event not found")
    link = hitobito_events.link_for_event(db, tenant_id, event.id, lock=True)
    if link is None:
        raise HTTPException(status_code=404, detail="Anlass nicht gefunden")
    connection = _connection(db, tenant_id, link.connection_id)
    return connection, link


@router.post("/events/{event_id}/hitobito/unlink", response_model=dict[str, str])
def unlink_hitobito_event(event_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Verknüpfung des Termins mit dem hitobito-Anlass aufheben: alle Felder wieder frei in hocX."""
    connection, link = _event_link(db, user, event_id)
    try:
        hitobito_events.unlink(db, connection, link, user=user)
    except base_sync.SyncFailure as exc:
        db.rollback()
        _raise(exc)
    db.commit()
    return {"state": "unlinked"}


@router.post("/events/{event_id}/hitobito/relink", response_model=dict[str, str])
def relink_hitobito_event(event_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Wieder verknüpfen: hitobito übernimmt die zugeordneten Felder wieder (Teilnahmen frisch)."""
    connection, link = _event_link(db, user, event_id)
    setup_service.ensure_dpa_accepted(db, connection.tenant_id)
    _rate_limit(user, connection.tenant_id)
    if link.remote_state == "deleted":
        raise _fail("event_deleted", status.HTTP_409_CONFLICT)
    try:
        hitobito_events.relink(db, connection, link, user=user)
    except base_sync.SyncFailure as exc:
        db.rollback()
        _raise(exc)
    db.commit()
    hitobito_events.resync_events(db, [link.event_id] if link.event_id else [])
    return {"state": "linked"}
