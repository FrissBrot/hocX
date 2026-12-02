"""Verwaltung «Termine und Pendenzen auf dem Gerät» (CalDAV): eigene Verbindungen (angemeldet, immer nur
die eigenen), Vereinseinstellung «Abhaken aus Kalender-Apps erlauben» (settings.manage) und der
einmalige Download des Apple-Konfigurationsprofils (ohne Anmeldung, Einmal-Ticket im POST-Body,
danach 303 auf einen kurzlebigen GET-Download, siehe services/caldav/profile_download.py).

Protokoll selbst: routes/caldav.py, Logik: services/caldav."""
from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from urllib.parse import parse_qs

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.client_ip import rate_limit_source
from app.core.db import get_db, system_scope_dependency
from app.core.error_log import record_system_error
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models import CalDavConnection
from app.models.entities import AppUser, Tenant
from app.schemas.caldav import (
    CalDavConnectionRead,
    CalDavConnectionWrite,
    CalDavCredentials,
    CalDavPreview,
    CalDavPreviewRead,
    CalDavTenantSettings,
    CalDavWritePolicy,
)
from app.services.audit_service import AuditService
from app.services.caldav import connections, profile, profile_download
from app.services.caldav.origin import public_origin

logger = logging.getLogger(__name__)
router = APIRouter()
audit = AuditService()

CALDAV_BASE = "/api/caldav"
PROFILE_MAX_BODY = 4096
PROFILE_PAGE = "/connections/apple-profile"
PROFILE_DOWNLOAD_PATH = "/api/public/caldav-profile/d"
PROFILE_FILENAME = "hocx-pendenzen.mobileconfig"


def _origin(db: Session, tenant_id: int, request: Request):
    return public_origin(
        db, tenant_id, request_host=request.headers.get("x-forwarded-host") or request.headers.get("host"), request_scheme=request.url.scheme,
    )


def _read(db: Session, connection: CalDavConnection, user: CurrentUser, request: Request) -> CalDavConnectionRead:
    app_user = db.get(AppUser, connection.user_id)
    valid = connections.is_secret_valid_for(connection, app_user) and user.can(P.MEETINGS_READ)
    base = _origin(db, connection.tenant_id, request).base
    return CalDavConnectionRead(
        id=connection.public_id,
        name=connection.name,
        list_name=connection.list_name,
        username=connection.username,
        todo_scope=connection.todo_scope,
        filter_tags=list(connection.filter_tags or []),
        allow_complete=connection.allow_complete,
        include_events=connection.include_events,
        include_todos=connection.include_todos,
        event_list_name=connection.event_list_name,
        event_filter_tags=list(connection.event_filter_tags or []),
        include_holidays=connection.include_holidays,
        write_state=connections.write_state(db, connection, user),
        status="active" if valid else "invalid",
        created_at=connection.created_at,
        secret_created_at=connection.secret_created_at,
        last_accessed_at=connection.last_accessed_at,
        last_client=connection.last_client,
        server_url=f"{base}{CALDAV_BASE}/",
        principal_url=f"{base}{CALDAV_BASE}/principals/{connection.public_id}/",
        list_url=f"{base}{CALDAV_BASE}/calendars/{connection.public_id}/todos/",
        events_url=f"{base}{CALDAV_BASE}/calendars/{connection.public_id}/events/" if connection.include_events else None,
    )


def _filter_settings(connection: CalDavConnection) -> dict[str, object]:
    return {
        "todo_scope": connection.todo_scope, "filter_tags": list(connection.filter_tags or []),
        "event_filter_tags": list(connection.event_filter_tags or []), "include_holidays": connection.include_holidays,
    }


def _own_or_404(db: Session, user: CurrentUser, connection_id: uuid.UUID) -> CalDavConnection:
    connection = connections.get_own(db, user, connection_id)
    if connection is None:
        raise HTTPException(status_code=404, detail="Verbindung nicht gefunden")
    return connection


def _settings(payload: CalDavConnectionWrite) -> connections.ConnectionSettings:
    return connections.ConnectionSettings(
        name=payload.name, list_name=payload.list_name, todo_scope=payload.todo_scope,
        filter_tags=tuple(payload.filter_tags), allow_complete=payload.allow_complete,
        include_events=payload.include_events, include_todos=payload.include_todos, event_list_name=payload.event_list_name,
        event_filter_tags=tuple(payload.event_filter_tags), include_holidays=payload.include_holidays,
    )


def _credentials(db: Session, connection: CalDavConnection, user: CurrentUser, request: Request, password: str, ticket: str) -> CalDavCredentials:
    return CalDavCredentials(
        connection=_read(db, connection, user, request), password=password, profile_token=ticket,
        profile_expires_at=datetime.now(UTC) + connections.PROFILE_TICKET_TTL,
    )


@router.get("/caldav-connections", response_model=list[CalDavConnectionRead])
def list_caldav_connections(request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    # Eigene Verbindungen ansehen und widerrufen sind eigene Daten - keine Permission nötig (RBAC R4).
    return [_read(db, connection, user, request) for connection in connections.list_for_user(db, user.user_id) if connection.tenant_id == user.current_tenant_id]


@router.get("/caldav-connections/{connection_id}", response_model=CalDavConnectionRead)
def get_caldav_connection(connection_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    # Eigene Verbindung (Prüfung «Verbindung erkannt» im Assistenten) - keine Permission nötig (RBAC R4).
    return _read(db, _own_or_404(db, user, connection_id), user, request)


@router.post("/caldav-connections", response_model=CalDavCredentials, status_code=201)
def create_caldav_connection(payload: CalDavConnectionWrite, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_READ)
    enforce_rate_limit(f"caldav:create:{user.user_id}", limit=10, period_seconds=600)
    try:
        connection, password, ticket = connections.create(db, user=user, settings=_settings(payload))
    except connections.CalDavError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    audit.log(db, action="caldav_connection.created", actor=user, entity_type="caldav_connection", entity_id=connection.id,
              details={"todo_scope": connection.todo_scope, "tags": len(connection.filter_tags or []), "allow_complete": connection.allow_complete,
                       "events": connection.include_events, "todos": connection.include_todos})
    return _credentials(db, connection, user, request, password, ticket)


@router.patch("/caldav-connections/{connection_id}", response_model=CalDavConnectionRead)
def update_caldav_connection(connection_id: uuid.UUID, payload: CalDavConnectionWrite, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_READ)
    connection = _own_or_404(db, user, connection_id)
    before = connection.allow_complete
    before_collections = connections.enabled_collections(connection)
    before_settings = _filter_settings(connection)
    try:
        connection = connections.update(db, connection, _settings(payload))
    except connections.CalDavError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if before != connection.allow_complete:
        audit.log(db, action="caldav_connection.write_changed", actor=user, entity_type="caldav_connection", entity_id=connection.id,
                  details={"allow_complete": {"before": before, "after": connection.allow_complete}})
    after_collections = connections.enabled_collections(connection)
    if before_collections != after_collections:
        audit.log(db, action="caldav_connection.collections_changed", actor=user, entity_type="caldav_connection", entity_id=connection.id,
                  details={"collections": {"before": list(before_collections), "after": list(after_collections)}})
    after_settings = _filter_settings(connection)
    changed = sorted(key for key in after_settings if after_settings[key] != before_settings[key])
    if changed:
        # Nur Feldnamen (Tags können sprechende Namen sein)
        audit.log(db, action="caldav_connection.settings_changed", actor=user, entity_type="caldav_connection", entity_id=connection.id,
                  details={"fields": changed})
    return _read(db, connection, user, request)


@router.post("/caldav-connections/{connection_id}/reset-password", response_model=CalDavCredentials)
def reset_caldav_password(connection_id: uuid.UUID, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_READ)
    enforce_rate_limit(f"caldav:create:{user.user_id}", limit=10, period_seconds=600)
    connection = _own_or_404(db, user, connection_id)
    password, ticket = connections.reset_password(db, connection)
    audit.log(db, action="caldav_connection.password_reset", actor=user, entity_type="caldav_connection", entity_id=connection.id)
    return _credentials(db, connection, user, request, password, ticket)


@router.delete("/caldav-connections/{connection_id}", status_code=204)
def revoke_caldav_connection(connection_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    # Eigene Verbindung widerrufen - immer erlaubt, auch nach Rechteentzug (RBAC R4).
    connection = _own_or_404(db, user, connection_id)
    connection_pk = connection.id
    connections.revoke(db, connection)
    audit.log(db, action="caldav_connection.revoked", actor=user, entity_type="caldav_connection", entity_id=connection_pk)
    return Response(status_code=204)


@router.post("/caldav-connections/preview", response_model=CalDavPreviewRead)
def preview_caldav_connection(payload: CalDavPreview, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """So viele Pendenzen bzw. Termine stünden mit diesen Optionen in der Sammlung (speichert nichts)."""
    require_permission(user, P.MEETINGS_READ)
    try:
        tags = connections.calendar_feed_service.normalize_tags(payload.filter_tags)
    except connections.calendar_feed_service.CalendarFeedError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if payload.kind == "events":
        return CalDavPreviewRead(count=len(connections.visible_events(db, user, filter_tags=tags, include_holidays=payload.include_holidays)))
    return CalDavPreviewRead(count=len(connections.visible(db, user, todo_scope=payload.todo_scope, filter_tags=tags)))


# --- Vereinseinstellung --------------------------------------------------------------------------


def _tenant(db: Session, user: CurrentUser) -> Tenant:
    tenant = db.get(Tenant, user.current_tenant_id) if user.current_tenant_id is not None else None
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return tenant


@router.get("/caldav-write-policy", response_model=CalDavWritePolicy)
def get_caldav_write_policy(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Abhaken für ein neues Gerät (Assistent, Schritt «Optionen»): Vereinssperre und eigene Berechtigung,
    ohne die Vereinseinstellung selbst (settings.manage) offenzulegen - dieselbe Angabe steht nach dem
    Anlegen als ``write_state`` an jeder Verbindung."""
    require_permission(user, P.MEETINGS_READ)
    if user.current_tenant_id is None or not connections.tenant_write_allowed(db, user.current_tenant_id):
        return CalDavWritePolicy(write_policy="blocked")
    if not connections.can_user_complete(user):
        return CalDavWritePolicy(write_policy="no_permission")
    return CalDavWritePolicy(write_policy="allowed")


@router.get("/caldav-settings", response_model=CalDavTenantSettings)
def get_caldav_settings(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    return CalDavTenantSettings(write_allowed=_tenant(db, user).caldav_write_allowed)


@router.patch("/caldav-settings", response_model=CalDavTenantSettings)
def update_caldav_settings(payload: CalDavTenantSettings, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    tenant = _tenant(db, user)
    before = tenant.caldav_write_allowed
    tenant.caldav_write_allowed = payload.write_allowed
    audit.log(db, action="caldav_settings.updated", actor=user, entity_type="tenant", entity_id=tenant.id,
              details={"write_allowed": {"before": before, "after": payload.write_allowed}}, commit=False)
    db.commit()
    return CalDavTenantSettings(write_allowed=tenant.caldav_write_allowed)


# --- Apple-Profil (ohne Anmeldung) ---------------------------------------------------------------


def _redirect(location: str) -> Response:
    # Relativer Pfad (kein Open Redirect, SECURITY-RULES 3.5)
    return Response(status_code=303, headers={"Location": location, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


@router.get("/public/caldav-profile", dependencies=[Depends(system_scope_dependency("public_link:caldav_profile"))])
def caldav_profile_page_redirect():
    """Ein GET auf die POST-Route (Lesezeichen, ältere Safari-Nachlade-Anfrage) führt freundlich auf
    die Seite statt auf 405 JSON. Ohne Ticket im Fragment erklärt die Seite, wie es weitergeht."""
    return _redirect(PROFILE_PAGE)


@router.post("/public/caldav-profile", dependencies=[Depends(system_scope_dependency("public_link:caldav_profile"))])
async def download_caldav_profile(request: Request, db: Session = Depends(get_db)):
    """Formular-POST der Seite /connections/apple-profile (Token aus dem URL-Fragment) oder direkt aus
    dem Assistenten. Einmalig: das Ticket ist danach verbraucht. Antwort: 303 auf den kurzlebigen
    GET-Download (Post/Redirect/Get), denn Safari auf iPhone/iPad lädt eine Datei aus einer
    POST-Antwort per GET auf dieselbe URL nach (führte zu 405). Safari bietet das Profil danach
    zur Installation an, auf dem Mac landet es in «Downloads»."""
    source = rate_limit_source(request)
    enforce_rate_limit(f"caldav-profile:{source}", limit=20, period_seconds=600)
    body = await request.body()
    if len(body) > PROFILE_MAX_BODY:
        raise HTTPException(status_code=413, detail="Anfrage zu gross")
    content_type = (request.headers.get("content-type") or "").split(";")[0].strip().lower()
    if content_type == "application/json":
        import json

        try:
            token = str((json.loads(body or b"{}") or {}).get("token") or "")
        except (ValueError, AttributeError) as exc:
            raise HTTPException(status_code=400, detail="Ungültige Anfrage") from exc
    else:
        token = (parse_qs(body.decode("utf-8", "replace")).get("token") or [""])[0]
    host_header = request.headers.get("x-forwarded-host") or request.headers.get("host")
    return await run_in_threadpool(_profile_response, db, token, host_header, request.url.scheme, request)


@router.get("/public/caldav-profile/d/{download_id}/hocx-pendenzen.mobileconfig", dependencies=[Depends(system_scope_dependency("public_link:caldav_profile"))])
def fetch_caldav_profile(download_id: str, request: Request, db: Session = Depends(get_db)):
    """Kurzlebiger Download nach dem POST (TTL und Abrufzahl: profile_download). Unbekannt,
    abgelaufen oder zu oft abgerufen: gleiche Antwort, zurück auf die Seite mit Hinweis."""
    enforce_rate_limit(f"caldav-profile-dl:{rate_limit_source(request)}", limit=30, period_seconds=600)
    try:
        data = profile_download.fetch(download_id)
    except Exception as exc:  # noqa: BLE001 - Redis weg: verständliche Seite statt rohem JSON auf dem iPhone
        record_system_error(db, exc=exc, request=request)
        data = None
    if data is None:
        return _redirect(PROFILE_PAGE + "#expired")
    return _profile_file(data)


def _profile_file(data: bytes) -> Response:
    return Response(
        content=data, media_type=profile.CONTENT_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{PROFILE_FILENAME}"',
            "Cache-Control": "no-store", "X-Robots-Tag": "noindex, nofollow", "Referrer-Policy": "no-referrer",
        },
    )


def _profile_response(db: Session, token: str, host_header: str | None, scheme: str, request: Request | None = None) -> Response:
    redeemed = connections.redeem_ticket(db, token.strip())
    if redeemed is None:
        # Unbekannt, abgelaufen, schon benutzt, Konto inaktiv - gleiche Antwort. Der Formular-POST
        # kommt aus dem Browser: zurück auf die Seite (relativer Pfad), die das verständlich erklärt.
        return _redirect(PROFILE_PAGE + "#expired")
    connection, user, password = redeemed
    origin = public_origin(db, connection.tenant_id, request_host=host_header, request_scheme=scheme)
    tenant_name = db.get(Tenant, connection.tenant_id).name
    data = profile.build(
        host=origin.host, port=origin.port, use_ssl=origin.scheme == "https",
        principal_url=f"{origin.base}{CALDAV_BASE}/principals/{connection.public_id}/",
        username=connection.username, password=password,
        account_description=connections.account_name(tenant_name), profile_name=connections.account_name(tenant_name), organization=tenant_name,
        connection_id=connection.public_id,
    )
    audit.log(db, action="caldav_connection.profile_downloaded", actor=user, entity_type="caldav_connection", entity_id=connection.id)
    try:
        download_id = profile_download.store(data)
    except Exception as exc:  # noqa: BLE001 - Redis weg: Ticket ist schon verbraucht, Profil direkt ausliefern
        # Rückfall auf die direkte Antwort (Mac und Safari-App funktionieren damit), Fehler sichtbar
        # im Fehlerprotokoll. Der Inhalt (Gerätepasswort) wird nie geloggt.
        logger.warning("CalDAV-Profil: Download-Handle nicht speicherbar, direkte Antwort")
        record_system_error(db, exc=exc, request=request, tenant_id=connection.tenant_id)
        return _profile_file(data)
    # security-ok: Download-ID in der URL ist kein Ticket, sondern ein separates Einmal-Handle
    # (256 Bit, TTL 120 s, max. 3 Abrufe, nur verschlüsselt in Redis, Pfad in Logs geschwärzt)
    return _redirect(f"{PROFILE_DOWNLOAD_PATH}/{download_id}/{PROFILE_FILENAME}")
