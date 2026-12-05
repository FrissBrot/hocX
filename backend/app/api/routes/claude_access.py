"""Claude-Zugriff in der Haupt-App: Vereinseinstellungen, eigene Verbindungen, Zustimmung.

API-Vertrag: audit-reports/plans/2026-11-29-claude-connector-api.md. OAuth und MCP laufen NICHT
hier, sondern im eigenen Container (app/claude_access/connector_app.py).

- Verein (Recht settings.manage, Feature claude_access für Änderungen): Freigabe, Obergrenze,
  Benutzer freischalten/sperren, Verbindungen sehen und widerrufen, Zugriffsprotokoll ohne Objekt-IDs.
- Benutzer: nur eigene Verbindungen. Anlegen/Erweitern/Vorbereiten mit Step-up «mfa» und
  mindestens einem Leserecht (meetings.read/photos.read); ansehen und widerrufen immer.
- Zustimmung: die Seite /claude-connect der zentralen Domain (Session inkl. MFA, Step-up).
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.auth_security.action_confirm import ActionConfirmation, action_confirmation
from app.auth_security.step_up import ADMIN, MFA, require_recent_auth
from app.claude_access import access_log, connections, consent, settings_service
from app.claude_access.config_schema import ConnectionConfig, parse_stored, to_stored
from app.claude_access.connections import ClaudeAccessError
from app.claude_access.constants import (
    AVAILABLE_AREAS,
    DEFAULT_EXPIRY_DAYS,
    MAX_CONNECTIONS_PER_USER,
    FILE_SOURCES,
    MAX_EXPIRY_DAYS,
    PHOTO_SOURCES,
)
from app.claude_access.limits import current_limits
from app.core.config import settings
from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_any_permission, require_feature, require_permission
from app.core.sql_like import LIKE_ESCAPE, contains_pattern
from app.models import AppUser, ClaudeAccessTenant, ClaudeAccessUser, ClaudeConnection
from app.notifications import claude as claude_mail
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


def _raise(exc: ClaudeAccessError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": exc.message, "params": exc.params})


def _limits() -> dict[str, int]:
    limits = current_limits()
    return {"calls_per_minute": limits.calls_per_minute, "calls_per_day": limits.calls_per_day, "images_per_day": limits.images_per_day,
            "originals_per_day": limits.originals_per_day, "text_chars_per_day": limits.text_chars_per_day}


# ── Verein ────────────────────────────────────────────────────────────────


class AreasModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    protocols: bool = False
    photos: bool = False
    todos: bool = False
    events: bool = False
    files: bool = False
    submissions: bool = False


class TenantSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    areas: AreasModel
    allow_photo_originals: bool = False
    user_mode: Literal["only_listed", "all_allowed"] = "only_listed"
    max_expiry_days: int = Field(ge=1, le=MAX_EXPIRY_DAYS)
    force_name_masking: bool = False
    acknowledged: bool = False


def _tenant_settings(db: Session, user: CurrentUser) -> dict[str, Any]:
    row = settings_service.tenant_row(db, user.current_tenant_id)
    caps = settings_service.caps_from_row(row)
    updated_by = db.scalar(select(AppUser.display_name).where(AppUser.id == row.updated_by)) if row is not None and row.updated_by else None
    return {
        "feature_booked": user.has_feature(F.CLAUDE_ACCESS), "platform_enabled": settings_service.platform_enabled(db),
        "enabled": caps.enabled, "areas": {area: area in caps.areas for area in AVAILABLE_AREAS},
        "allow_photo_originals": caps.allow_photo_originals, "user_mode": caps.user_mode, "max_expiry_days": caps.max_expiry_days,
        "force_name_masking": caps.force_name_masking, "acknowledged_at": row.acknowledged_at if row else None,
        "updated_at": row.updated_at if row else None, "updated_by_name": updated_by, "available_areas": list(AVAILABLE_AREAS),
        "connector_url": settings.claude_resource_url or None, "limits": _limits(),
    }


@router.get("/claude-access/tenant")
def get_tenant_settings(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    return _tenant_settings(db, user)


def _widens(old: settings_service.TenantCaps, payload: TenantSettingsUpdate) -> bool:
    new_areas = {area for area in AVAILABLE_AREAS if getattr(payload.areas, area)}
    return (
        (payload.enabled and not old.enabled) or bool(new_areas - set(old.areas))
        or (payload.allow_photo_originals and not old.allow_photo_originals)
        or (payload.user_mode == "all_allowed" and old.user_mode != "all_allowed")
        or payload.max_expiry_days > old.max_expiry_days
        or (old.force_name_masking and not payload.force_name_masking)
    )


@router.put("/claude-access/tenant")
def put_tenant_settings(payload: TenantSettingsUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    require_feature(user, F.CLAUDE_ACCESS)
    # Exklusiv gegen gleichzeitiges Anlegen/Ändern von Verbindungen: clamp_expiry unten sieht jede
    # Verbindung, die noch mit den alten Obergrenzen entstanden ist; spätere lesen die neuen.
    settings_service.lock_tenant_caps(db, user.current_tenant_id, exclusive=True)
    row = settings_service.tenant_row(db, user.current_tenant_id, fresh=True)
    old = settings_service.caps_from_row(row)
    if payload.enabled and not old.enabled and not payload.acknowledged:
        raise HTTPException(status_code=422, detail={"code": "claude_ack_required", "message": "Hinweis bestätigen", "params": {}})
    if _widens(old, payload):
        require_recent_auth(user, kind=ADMIN, action="claude_access.tenant_widen")
    if row is None:
        row = ClaudeAccessTenant(tenant_id=user.current_tenant_id)
        db.add(row)
    row.enabled = payload.enabled
    for area in AVAILABLE_AREAS:
        setattr(row, f"area_{area}", getattr(payload.areas, area))
    row.allow_photo_originals = payload.allow_photo_originals
    row.user_mode = payload.user_mode
    row.max_expiry_days = payload.max_expiry_days
    row.force_name_masking = payload.force_name_masking
    if payload.enabled and not old.enabled:
        row.acknowledged_at = datetime.now(UTC)
    row.updated_by = user.user_id
    row.updated_at = datetime.now(UTC)
    db.flush()
    shortened = connections.clamp_expiry(db, user.current_tenant_id, payload.max_expiry_days) if payload.max_expiry_days < old.max_expiry_days else 0
    audit.log(db, action="claude_access.tenant_updated", actor=user, tenant_id=user.current_tenant_id, entity_type="claude_access_tenant",
              details={"enabled": payload.enabled, "areas": [a for a in AVAILABLE_AREAS if getattr(payload.areas, a)],
                       "allow_photo_originals": payload.allow_photo_originals, "user_mode": payload.user_mode,
                       "max_expiry_days": payload.max_expiry_days, "force_name_masking": payload.force_name_masking,
                       "connections_shortened": shortened})
    db.commit()
    return _tenant_settings(db, user)


def _tenant_user_read(db: Session, caps: settings_service.TenantCaps, person: AppUser, state: str, counts: dict[int, tuple[int, int]],
                      *, with_email: bool) -> dict:
    """``with_email``: Login-E-Mail nur mit access.manage - wie GET /users (Berechtigungs-Konsistenz
    B-1); settings.manage allein zeigt nur den Namen."""
    total, active = counts.get(person.id, (0, 0))
    return {"id": person.public_id, "display_name": person.display_name, "email": person.email if with_email else None, "state": state,
            "effective": settings_service.user_effectively_allowed(caps, state), "connection_count": total, "active_connection_count": active}


def _connection_counts(db: Session, tenant_id: int, user_ids: list[int]) -> dict[int, tuple[int, int]]:
    if not user_ids:
        return {}
    rows = db.execute(
        select(ClaudeConnection.user_id, func.count(), func.count().filter(ClaudeConnection.status == "active"))
        .where(ClaudeConnection.tenant_id == tenant_id, ClaudeConnection.user_id.in_(user_ids),
               ClaudeConnection.status.in_(connections.OPEN_STATUSES))
        .group_by(ClaudeConnection.user_id)
    ).all()
    return {row[0]: (int(row[1]), int(row[2])) for row in rows}


class TenantUserSearch(BaseModel):
    """Suche im Body, nicht in der URL: Personennamen gehören nicht in Logs (Rückmeldung UI)."""

    model_config = ConfigDict(extra="forbid")

    q: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    offset: int = Field(default=0, ge=0, le=100_000)
    limit: int = Field(default=100, ge=1, le=200)


def _tenant_users(db: Session, user: CurrentUser, q: str | None, offset: int, limit: int) -> dict:
    caps = settings_service.tenant_caps(db, user.current_tenant_id)
    with_email = user.can(P.ACCESS_MANAGE)
    statement = select(AppUser).where(AppUser.tenant_id == user.current_tenant_id, AppUser.login_enabled.is_(True))
    if q:
        pattern = contains_pattern(q)
        # Nach E-Mail-Teilen nur suchen, wer die E-Mail auch sehen darf - sonst wäre die Suche ein
        # Orakel für Adressen (B-1)
        statement = statement.where(
            or_(AppUser.display_name.ilike(pattern, escape=LIKE_ESCAPE), AppUser.email.ilike(pattern, escape=LIKE_ESCAPE))
            if with_email else AppUser.display_name.ilike(pattern, escape=LIKE_ESCAPE)
        )
    total = int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)
    people = list(db.scalars(statement.order_by(AppUser.display_name, AppUser.id).offset(offset).limit(limit)))
    states = dict(db.execute(select(ClaudeAccessUser.user_id, ClaudeAccessUser.state).where(
        ClaudeAccessUser.tenant_id == user.current_tenant_id, ClaudeAccessUser.user_id.in_([p.id for p in people] or [-1]))).all())
    counts = _connection_counts(db, user.current_tenant_id, [p.id for p in people])
    return {"items": [_tenant_user_read(db, caps, person, states.get(person.id, "default"), counts, with_email=with_email) for person in people],
            "total": total}


@router.get("/claude-access/tenant/users")
def list_tenant_users(
    offset: int = Query(default=0, ge=0, le=100_000),
    limit: int = Query(default=100, ge=1, le=200),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.SETTINGS_MANAGE)
    return _tenant_users(db, user, None, offset, limit)


@router.post("/claude-access/tenant/users/search")
def search_tenant_users(payload: TenantUserSearch, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    return _tenant_users(db, user, payload.q or None, payload.offset, payload.limit)


class UserStateUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: Literal["allowed", "blocked", "default"]


@router.put("/claude-access/tenant/users/{user_id}")
def put_tenant_user(user_id: uuid.UUID, payload: UserStateUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    require_feature(user, F.CLAUDE_ACCESS)
    person = db.scalar(select(AppUser).where(AppUser.public_id == user_id, AppUser.tenant_id == user.current_tenant_id))
    if person is None:
        raise HTTPException(status_code=404, detail={"code": "claude_user_not_found", "message": "Person nicht gefunden", "params": {}})
    caps_before = settings_service.tenant_caps(db, user.current_tenant_id)
    before = settings_service.user_effectively_allowed(caps_before, settings_service.user_state(db, user.current_tenant_id, person.id))
    if payload.state == "allowed" or (not before and settings_service.user_effectively_allowed(caps_before, payload.state)):
        # Jede Freischaltung (auch «gesperrt» -> «Standard» im Modus «alle») mit Step-up
        require_recent_auth(user, kind=ADMIN, action="claude_access.user_allow")
    settings_service.set_user_state(db, user.current_tenant_id, person.id, payload.state, actor_user_id=user.user_id)
    audit.log(db, action="claude_access.user_state", actor=user, tenant_id=user.current_tenant_id, entity_type="app_user", entity_id=person.id,
              details={"state": payload.state})
    db.commit()
    caps = settings_service.tenant_caps(db, user.current_tenant_id)
    return _tenant_user_read(db, caps, person, settings_service.user_state(db, user.current_tenant_id, person.id),
                             _connection_counts(db, user.current_tenant_id, [person.id]), with_email=user.can(P.ACCESS_MANAGE))


def _connection_base(db: Session, row: ClaudeConnection, state: connections.EffectiveState, *, viewer: CurrentUser | None = None) -> dict[str, Any]:
    """``viewer``: Admin-Sicht (fremde Verbindungen) - Namen in der Zusammenfassung nur nach den
    eigenen Leserechten des Admins (B-7); None = Eigentümer."""
    return {
        "id": row.public_id, "name": row.name, "status": row.status, "effective_status": state.status, "restriction_reasons": state.reasons,
        "summary": connections.summary(db, row.tenant_id, row.config, viewer=viewer), "created_at": row.created_at, "authorized_at": row.authorized_at,
        "expires_at": row.expires_at, "last_used_at": row.last_used_at, "revoked_at": row.revoked_at, "revoke_reason": row.revoke_reason,
        "client_host": row.client_host,
    }


def _admin_connection(db: Session, row: ClaudeConnection, owner: AppUser | None, viewer: CurrentUser) -> dict[str, Any]:
    data = _connection_base(db, row, connections.effective_state(db, row, owner=owner), viewer=viewer)
    data["user"] = {"id": owner.public_id, "display_name": owner.display_name} if owner is not None else None
    return data


@router.get("/claude-access/tenant/connections")
def list_tenant_connections(
    status: Annotated[Literal["pending", "active", "revoked", "expired"] | None, Query()] = None,
    offset: int = Query(default=0, ge=0, le=100_000),
    limit: int = Query(default=100, ge=1, le=200),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.SETTINGS_MANAGE)
    statement = select(ClaudeConnection).where(ClaudeConnection.tenant_id == user.current_tenant_id)
    if status is not None:
        statement = statement.where(ClaudeConnection.status == status)
    total = int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)
    rows = list(db.scalars(statement.order_by(ClaudeConnection.created_at.desc()).offset(offset).limit(limit)))
    owners = {person.id: person for person in db.scalars(select(AppUser).where(
        AppUser.id.in_([row.user_id for row in rows] or [-1]), AppUser.tenant_id == user.current_tenant_id))}
    return {"items": [_admin_connection(db, row, owners.get(row.user_id), user) for row in rows], "total": total}


@router.post("/claude-access/tenant/connections/{connection_id}/revoke")
def revoke_tenant_connection(connection_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    try:
        row = connections.get_in_tenant(db, user.current_tenant_id, connection_id)
    except ClaudeAccessError as exc:
        raise _raise(exc) from None
    was_open = row.status in connections.OPEN_STATUSES
    connections.revoke(db, row, reason="admin", actor_user_id=user.user_id)
    audit.log(db, action="claude_access.connection_revoked", actor=user, tenant_id=user.current_tenant_id, entity_type="claude_connection",
              entity_id=row.id, details={"by": "admin"})
    if was_open:
        claude_mail.connection_revoked(db, row, reason="admin")
    db.commit()
    return _admin_connection(db, row, db.get(AppUser, row.user_id), user)


def _log_page(db: Session, tenant_id: int, row: ClaudeConnection, before: datetime | None, limit: int, *, with_ids: bool) -> dict:
    entries = access_log.entries(db, tenant_id=tenant_id, connection_id=row.id, before=before, limit=limit)
    items = []
    for entry in entries:
        item = {"at": entry.at, "tool": entry.tool, "area": entry.area, "outcome": entry.outcome, "deny_reason": entry.deny_reason,
                "object_count": entry.object_count}
        if with_ids:
            item["object_ids"] = list(entry.object_ids or [])
        items.append(item)
    return {"items": items, "next_before": entries[-1].at if len(entries) == limit else None}


@router.get("/claude-access/tenant/connections/{connection_id}/log")
def get_tenant_connection_log(
    connection_id: uuid.UUID,
    before: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Entscheid 4: Admins sehen Bereiche, Zeitpunkt und Anzahl, aber keine Objekt-IDs."""
    require_permission(user, P.SETTINGS_MANAGE)
    try:
        row = connections.get_in_tenant(db, user.current_tenant_id, connection_id)
    except ClaudeAccessError as exc:
        raise _raise(exc) from None
    return _log_page(db, user.current_tenant_id, row, before, limit, with_ids=False)


# ── Eigene Verbindungen ───────────────────────────────────────────────────


@router.get("/claude-access/me")
def get_my_access(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    caps = settings_service.tenant_caps(db, user.current_tenant_id)
    from app.claude_access.rights import cut_user

    return {
        "available": settings_service.availability_reason(db, user, caps) is None,
        "reason": settings_service.availability_reason(db, user, caps),
        "connector_url": settings.claude_resource_url or None,
        "areas_allowed": settings_service.readable_areas(cut_user(user), caps) if caps.enabled else [],
        "allow_photo_originals": caps.allow_photo_originals, "max_expiry_days": min(MAX_EXPIRY_DAYS, caps.max_expiry_days),
        "default_expiry_days": min(DEFAULT_EXPIRY_DAYS, caps.max_expiry_days), "force_name_masking": caps.force_name_masking,
        "max_connections": MAX_CONNECTIONS_PER_USER, "connection_count": connections.count_open(db, user.current_tenant_id, user.user_id),
        "available_areas": list(AVAILABLE_AREAS), "limits": _limits(),
    }


@router.get("/claude-access/me/options")
def get_my_options(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Auswahlwerte der Filter-Editoren - nur, was die Person lesen darf."""
    require_any_permission(user, P.MEETINGS_READ, P.PHOTOS_READ, P.FILES_READ, P.SUBMISSIONS_READ)
    from app.claude_access.rights import cut_user
    from app.models import Template
    from app.models.entities import PhotoAlbum
    from app.services.access_service import AccessService

    principal_user = cut_user(user)
    templates: list[dict] = []
    if principal_user.can(P.MEETINGS_READ):
        readable = AccessService().readable_template_ids(db, principal_user)
        statement = select(Template).where(Template.tenant_id == user.current_tenant_id).order_by(Template.name)
        templates = [{"id": t.public_id, "name": t.name} for t in db.scalars(statement) if readable is None or t.id in readable]
    albums: list[dict] = []
    tags: list[str] = []
    if principal_user.can(P.PHOTOS_READ):
        from app.services.file_service import FileService

        rows = db.execute(select(PhotoAlbum.id, PhotoAlbum.name).where(PhotoAlbum.tenant_id == user.current_tenant_id).order_by(PhotoAlbum.name)).all()
        albums = [{"id": row.id, "name": row.name} for row in rows]
        from app.claude_access.sources.photos import protocol_scope_for_user
        from app.services import context_visibility_service

        tags = FileService().list_distinct_tags(
            db, user.current_tenant_id, query=None, limit=200,
            readable_assignment_ids=context_visibility_service.readable_assignment_ids(db, principal_user),
            protocol_scope=protocol_scope_for_user(db, principal_user),
        )
    file_tags: list[str] = []
    if principal_user.can(P.FILES_READ):
        from app.claude_access.sources.photos import protocol_scope_for_user
        from app.services import context_visibility_service
        from app.services.file_service import FileService

        file_tags = FileService().list_distinct_tags(
            db, user.current_tenant_id, query=None, limit=200,
            readable_assignment_ids=context_visibility_service.readable_assignment_ids(db, principal_user),
            protocol_scope=protocol_scope_for_user(db, principal_user),
        )
    assignments: list[dict] = []
    if principal_user.can(P.SUBMISSIONS_READ):
        from app.claude_access.sources.submissions import _visible_ids
        from app.models import SubmissionAssignment

        visible = _visible_ids(db, principal_user)
        rows = db.execute(select(SubmissionAssignment.id, SubmissionAssignment.public_id, SubmissionAssignment.title).where(
            SubmissionAssignment.tenant_id == user.current_tenant_id).order_by(SubmissionAssignment.title)).all()
        assignments = [{"id": row.public_id, "name": row.title} for row in rows if visible is None or row.id in visible]
    todo_tags: list[str] = []
    event_tags: list[str] = []
    if principal_user.can(P.MEETINGS_READ):
        from app.models import Event

        event_tags = sorted({tag for tag in db.scalars(select(Event.tag).where(
            Event.tenant_id == user.current_tenant_id, Event.tag.is_not(None)).distinct().limit(500)) if tag}, key=str.casefold)
        if not AccessService().is_restricted_reader(db, principal_user):
            from app.models import Protocol, ProtocolElement, ProtocolElementBlock, ProtocolTodo
            from app.repositories.protocol_todo_repository import protocol_scope_clause

            # Tags nur aus Pendenzen, die die Person sieht (1.12.2, B-5: aus Entwürfen erst nach dem Abschluss)
            scope = AccessService().protocol_read_scope(db, principal_user)
            tag_query = (
                select(ProtocolTodo.tags)
                .outerjoin(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolTodo.protocol_element_block_id)
                .outerjoin(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
                .outerjoin(Protocol, Protocol.id == ProtocolElement.protocol_id)
                .where(ProtocolTodo.tenant_id == user.current_tenant_id, protocol_scope_clause(scope))
                .limit(5000)
            )
            seen: dict[str, str] = {}
            for tags_value in db.scalars(tag_query):
                for tag in tags_value or []:
                    value = str(tag).strip()
                    if value and value.lower() not in seen:
                        seen[value.lower()] = value
            todo_tags = sorted(seen.values(), key=str.casefold)[:200]
    return {"templates": templates, "albums": albums, "photo_tags": tags, "photo_sources": list(PHOTO_SOURCES),
            "file_tags": file_tags, "file_sources": list(FILE_SOURCES), "assignments": assignments, "todo_tags": todo_tags,
            "event_tags": event_tags}


def _my_connection(db: Session, row: ClaudeConnection) -> dict[str, Any]:
    data = _connection_base(db, row, connections.effective_state(db, row))
    # Mit den Standardwerten des Schemas ausliefern (1.12, Bugfix): Verbindungen von vor 1.10.2 haben
    # z. B. kein ``exclude_cloud_imports`` (= blockiert). Roh ausgeliefert zeigte der Editor den
    # fehlenden Schalter als «freigegeben»; Speichern ohne Änderung war dann kein Erweitern (kein
    # Step-up) und die Freigabe blieb still aus. Ungültige Altdaten unverändert (Editor kürzt selbst).
    parsed = parse_stored(row.config)
    data["config"] = to_stored(parsed) if parsed is not None else row.config
    data["pending_until"] = row.pending_until
    return data


@router.get("/claude-access/me/connections")
def list_my_connections(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return [_my_connection(db, row) for row in connections.list_own(db, user)]


class ConnectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name
    expires_in_days: int = Field(default=DEFAULT_EXPIRY_DAYS, ge=1, le=MAX_EXPIRY_DAYS)
    config: dict[str, Any]
    acknowledged: bool = False


@router.post("/claude-access/me/connections", status_code=201)
def create_my_connection(
    payload: ConnectionCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("claude_access.connection_create")),
):
    require_any_permission(user, P.MEETINGS_READ, P.PHOTOS_READ, P.FILES_READ, P.SUBMISSIONS_READ)
    require_feature(user, F.CLAUDE_ACCESS)
    if not payload.acknowledged:
        raise HTTPException(status_code=422, detail={"code": "claude_ack_required", "message": "Hinweis bestätigen", "params": {}})
    # Neue Claude-Verbindung: Bestätigung genau dieser Verbindung im Vorgang (1.13, TM-02)
    confirmation.require(user)
    try:
        config = connections.parse_config(payload.config)
        row = connections.create(db, user, name=payload.name, expires_in_days=payload.expires_in_days, config=config)
    except ClaudeAccessError as exc:
        raise _raise(exc) from None
    audit.log(db, action="claude_access.connection_created", actor=user, tenant_id=user.current_tenant_id, entity_type="claude_connection",
              entity_id=row.id, details={"areas": config.areas(), "expires_in_days": payload.expires_in_days})
    claude_mail.connection_created(db, row)
    db.commit()
    db.refresh(row)
    return _my_connection(db, row)


class ConnectionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Name | None = None
    expires_in_days: int | None = Field(default=None, ge=1, le=MAX_EXPIRY_DAYS)
    config: dict[str, Any] | None = None


@router.patch("/claude-access/me/connections/{connection_id}")
def update_my_connection(connection_id: uuid.UUID, payload: ConnectionUpdate, db: Session = Depends(get_db),
                         user: CurrentUser = Depends(get_current_user),
                         confirmation: ActionConfirmation = Depends(action_confirmation("claude_access.connection_widen"))):
    try:
        row = connections.get_own(db, user, connection_id)
        config = connections.parse_config(payload.config) if payload.config is not None else None
        widening = connections.is_widening(row, config=config, expires_in_days=payload.expires_in_days)
        if widening:
            require_any_permission(user, P.MEETINGS_READ, P.PHOTOS_READ, P.FILES_READ, P.SUBMISSIONS_READ)
            require_feature(user, F.CLAUDE_ACCESS)
            # Erweitern: Bestätigung genau dieser Änderung im Vorgang (1.13)
            confirmation.require(user)
        connections.update(db, user, row, name=payload.name, config=config, expires_in_days=payload.expires_in_days)
    except ClaudeAccessError as exc:
        raise _raise(exc) from None
    audit.log(db, action="claude_access.connection_updated", actor=user, tenant_id=user.current_tenant_id, entity_type="claude_connection",
              entity_id=row.id, details={"widened": widening, "areas": (parse_stored(row.config) or ConnectionConfig()).areas()})
    if widening:
        claude_mail.connection_widened(db, row)
    db.commit()
    return _my_connection(db, row)


@router.get("/claude-access/me/connections/{connection_id}/status")
def get_my_connection_status(connection_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Schlanker Zustand einer eigenen Verbindung für den Assistenten (1.11, Schritt «In Claude
    verbinden»): die Seite fragt alle paar Sekunden, ob die Zustimmung in Claude durch ist. Nur die
    eigene Verbindung, ohne Konfiguration/Zusammenfassung; Rate-Limit gegen zu enges Abfragen."""
    enforce_rate_limit(f"claude_status:{user.user_id}", limit=60, period_seconds=60)
    try:
        row = connections.get_own(db, user, connection_id)
    except ClaudeAccessError as exc:
        raise _raise(exc) from None
    state = connections.effective_state(db, row)
    return {"id": row.public_id, "status": row.status, "effective_status": state.status, "restriction_reasons": state.reasons,
            "pending_until": row.pending_until, "authorized_at": row.authorized_at, "expires_at": row.expires_at,
            "client_host": row.client_host}


@router.post("/claude-access/me/connections/{connection_id}/prepare")
def prepare_my_connection(connection_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
                          confirmation: ActionConfirmation = Depends(action_confirmation("claude_access.connection_prepare"))):
    require_any_permission(user, P.MEETINGS_READ, P.PHOTOS_READ, P.FILES_READ, P.SUBMISSIONS_READ)
    require_feature(user, F.CLAUDE_ACCESS)
    try:
        row = connections.get_own(db, user, connection_id)
        # Neu verbindbar = neue Zustimmung möglich: Bestätigung im Vorgang (1.13)
        confirmation.require(user)
        connections.prepare(db, user, row)
    except ClaudeAccessError as exc:
        raise _raise(exc) from None
    audit.log(db, action="claude_access.connection_prepared", actor=user, tenant_id=user.current_tenant_id, entity_type="claude_connection",
              entity_id=row.id)
    db.commit()
    return _my_connection(db, row)


@router.post("/claude-access/me/connections/{connection_id}/revoke")
def revoke_my_connection(connection_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    try:
        row = connections.get_own(db, user, connection_id)
    except ClaudeAccessError as exc:
        raise _raise(exc) from None
    connections.revoke(db, row, reason="user", actor_user_id=user.user_id)
    audit.log(db, action="claude_access.connection_revoked", actor=user, tenant_id=user.current_tenant_id, entity_type="claude_connection",
              entity_id=row.id, details={"by": "user"})
    db.commit()
    return _my_connection(db, row)


@router.get("/claude-access/me/connections/{connection_id}/log")
def get_my_connection_log(
    connection_id: uuid.UUID,
    before: datetime | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    try:
        row = connections.get_own(db, user, connection_id)
    except ClaudeAccessError as exc:
        raise _raise(exc) from None
    return _log_page(db, user.current_tenant_id, row, before, limit, with_ids=True)


class PreviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    config: dict[str, Any]
    # Live-Vorschau im Assistenten (1.11): nur Zahlen, ohne Beispielprotokoll und Albenzählung -
    # billig genug für jede Änderung (eigenes, höheres Rate-Limit)
    counts_only: bool = False


@router.post("/claude-access/me/preview")
def preview_my_connection(payload: PreviewRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Zählmodus derselben Policy (ohne Protokolleintrag) und ein Beispielprotokoll nach Maskierung."""
    require_any_permission(user, P.MEETINGS_READ, P.PHOTOS_READ, P.FILES_READ, P.SUBMISSIONS_READ)
    require_feature(user, F.CLAUDE_ACCESS)
    if payload.counts_only:
        enforce_rate_limit(f"claude_preview_counts:{user.user_id}", limit=90, period_seconds=60)
    else:
        enforce_rate_limit(f"claude_preview:{user.user_id}", limit=30, period_seconds=60)
    from app.claude_access import preview

    try:
        config = connections.parse_config(payload.config)
        caps = connections._require_available(db, user)  # noqa: SLF001 - gleiche Prüfung wie beim Anlegen
        connections.validate_config(db, user, config, caps)
    except ClaudeAccessError as exc:
        raise _raise(exc) from None
    return preview.run(db, user, config, caps, counts_only=payload.counts_only)


# ── Zustimmung ────────────────────────────────────────────────────────────


class ConsentInspect(BaseModel):
    model_config = ConfigDict(extra="forbid")

    request_id: Annotated[str, StringConstraints(min_length=10, max_length=64)]


class ConsentApprove(ConsentInspect):
    connection_id: uuid.UUID


def _consent_not_found() -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "claude_consent_not_found", "message": "Anfrage abgelaufen", "params": {}})


def _pending_connections(db: Session, user: CurrentUser) -> list[ClaudeConnection]:
    now = datetime.now(UTC)
    return [row for row in connections.list_own(db, user)
            if row.status == "pending" and row.pending_until is not None and row.pending_until > now and row.expires_at > now]


@router.post("/claude-access/consent/inspect")
def inspect_consent(payload: ConsentInspect, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    enforce_rate_limit(f"claude_consent:{user.user_id}", limit=30, period_seconds=60)
    request = consent.get_request(payload.request_id)
    if request is None or request.decision is not None:
        raise _consent_not_found()
    reason = settings_service.availability_reason(db, user)
    pending = _pending_connections(db, user) if reason is None else []
    if reason is None and not pending:
        reason = "no_pending_connection"
    return {
        "client_host": request.client_host, "redirect_host": request.redirect_host, "tenant_name": user.current_tenant_name,
        # Host, auf den approve/deny mit redirect_url weiterleiten (die Seite prüft das)
        "connector_host": urlsplit(settings.claude_connector_base_url).netloc or None,
        "expires_at": request.expires_at, "available": reason is None, "reason": reason,
        "connections": [{"id": row.public_id, "name": row.name, "summary": connections.summary(db, row.tenant_id, row.config),
                         "expires_at": row.expires_at, "pending_until": row.pending_until} for row in pending],
    }


@router.post("/claude-access/consent/approve")
def approve_consent(
    payload: ConsentApprove,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("claude_access.consent")),
):
    require_any_permission(user, P.MEETINGS_READ, P.PHOTOS_READ, P.FILES_READ, P.SUBMISSIONS_READ)
    require_feature(user, F.CLAUDE_ACCESS)
    enforce_rate_limit(f"claude_consent:{user.user_id}", limit=30, period_seconds=60)
    request = consent.get_request(payload.request_id)
    if request is None or request.decision is not None:
        raise _consent_not_found()
    # Zustimmung = Claude erhält Zugriff: Bestätigung im Vorgang (1.13, TM-02)
    confirmation.require(user)
    if settings_service.availability_reason(db, user) is not None:
        raise HTTPException(status_code=403, detail={"code": "claude_unavailable", "message": "Claude-Zugriff nicht verfügbar",
                                                     "params": {"reason": settings_service.availability_reason(db, user)}})
    row = next((item for item in _pending_connections(db, user) if item.public_id == payload.connection_id), None)
    if row is None:
        raise _raise(connections.not_found())
    complete_token = consent.decide(request, decision="approved", connection_id=row.id, user_id=user.user_id, tenant_id=user.current_tenant_id)
    if complete_token is None:
        raise _consent_not_found()
    audit.log(db, action="claude_access.consent_approved", actor=user, tenant_id=user.current_tenant_id, entity_type="claude_connection",
              entity_id=row.id, details={"client_host": request.client_host})
    db.commit()
    return {"redirect_url": f"{settings.claude_connector_base_url}/oauth/authorize/complete", "complete_token": complete_token}


@router.post("/claude-access/consent/deny")
def deny_consent(payload: ConsentInspect, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    enforce_rate_limit(f"claude_consent:{user.user_id}", limit=30, period_seconds=60)
    request = consent.get_request(payload.request_id)
    complete_token = consent.decide(request, decision="denied") if request is not None else None
    if complete_token is None:
        raise _consent_not_found()
    return {"redirect_url": f"{settings.claude_connector_base_url}/oauth/authorize/complete", "complete_token": complete_token}
