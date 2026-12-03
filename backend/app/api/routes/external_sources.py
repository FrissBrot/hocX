"""Externe Quellen (Vereinseinstellungen › «Externe Quellen», Plan 2026-11-27, hocX 1.7).

Alle Endpunkte verlangen «Externe Quellen verwalten» (integrations.manage, Standard nur
Vereins-Admin) und arbeiten nur im eigenen Mandanten (fremde IDs: 404). Anmeldedaten kommen nur
im Body (nie in der URL), werden nie zurückgegeben, nie geloggt (SecretStr) und nur bei
«Passwort in hocX merken» mit ausdrücklicher Zustimmung verschlüsselt gespeichert.

Rate-Limit: jede Anmeldung bei eCamp höchstens 5-mal je 10 Minuten je Person und 20-mal je
Stunde je Verein (gegen Missbrauch als Passwort-Prüfer und zum Schutz von eCamp).
Fehler als detail={code, message}; das Frontend übersetzt den Code.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_permission
from app.schemas.connections import (
    CampListRequest,
    CampOption,
    ConnectionCreate,
    ConnectionRead,
    ConnectionUpdate,
    ProviderInfo,
    SourceUpdate,
    SyncRequest,
    SyncResult,
    SyncRunRead,
    UpcomingEntryRead,
)
from app.repositories.file_repository import StoredFileRepository
from app.services import context_visibility_service
from app.services.access_service import AccessService
from app.services.audit_service import AuditService
from app.services.cloud_import.http import MAX_JSON_BYTES, UPSTREAM_FAILED_STATUS, ProviderError, is_upstream_failure
from app.services.connections import history, providers, secrets, sync, views
from app.services.connections.hitobito import people as hitobito_people
from app.services.connections.holidays import sync as holiday_sync
from app.services.connections.providers.base import AuthFailed

router = APIRouter()
access_service = AccessService()
file_repository = StoredFileRepository()

MAX_UPLOAD_FILES = 3


def _tenant(user: CurrentUser) -> int:
    require_permission(user, P.INTEGRATIONS_MANAGE)
    if user.current_tenant_id is None:
        raise HTTPException(status_code=400, detail="No active tenant")
    return user.current_tenant_id


def _ensure_dpa_for_people(db: Session, tenant_id: int, provider: str) -> None:
    """Anbieter mit Personendaten (hitobito: Mitglieder aus MiData/JublaDB/Cevi-DB) im
    Assistenten-Modus erst nach angenommenem AVV (Einrichtung 1.11, Fachentscheid 2.12.).
    Der hitobito-Connector ruft für eigene Routen/Jobs ``setup_service.ensure_dpa_accepted``
    bzw. ``dpa_block_active`` selbst auf."""
    from app.services.setup import derive
    from app.services.setup import service as setup_service

    if provider in derive.MEMBER_PROVIDERS:
        setup_service.ensure_dpa_accepted(db, tenant_id)


def _visible_files(db: Session, user: CurrentUser):
    """Fotos, die die Fotoliste dieser Person zeigt (wie routes/time_markers.py): «Fotos zugeordnet»
    je Verbindung zählt nur diese; ohne photos.read gibt es keine Zahl (None)."""
    if not user.can(P.PHOTOS_READ):
        return None
    return file_repository.visible_image_ids(
        user.current_tenant_id,
        readable_assignment_ids=context_visibility_service.readable_assignment_ids(db, user),
        protocol_scope=access_service.protocol_read_scope(db, user),
    )


def _read(db: Session, connection, user: CurrentUser):
    return views.connection_read(db, connection, viewer_id=user.user_id, visible_files=_visible_files(db, user))


def _fail(code: str, status_code: int = 400) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": code})


def _login_rate_limit(user: CurrentUser, tenant_id: int) -> None:
    enforce_rate_limit(f"integrations-login-user:{user.user_id}", limit=5, period_seconds=600)
    enforce_rate_limit(f"integrations-login-tenant:{tenant_id}", limit=20, period_seconds=3600)


def _credentials(identifier: str | None, password) -> sync.Credentials | None:
    if not identifier and password is None:
        return None
    if not identifier or password is None:
        raise _fail("credentials_incomplete")
    return sync.Credentials(identifier=identifier.strip(), password=password.get_secret_value())


def _load(db: Session, tenant_id: int, connection_id: uuid.UUID, *, lock: bool = False):
    connection = sync.get_connection(db, tenant_id, connection_id, lock=lock)
    if connection is None:
        if lock and sync.get_connection(db, tenant_id, connection_id) is not None:
            raise _fail("sync_running", status.HTTP_409_CONFLICT)
        raise HTTPException(status_code=404, detail="Verbindung nicht gefunden")
    return connection


def _audit(db: Session, user: CurrentUser, action: str, connection_id: uuid.UUID | None, **details) -> None:
    AuditService().log(
        db, action=action, actor=user, entity_type="integration_connection",
        details={"connection_id": str(connection_id) if connection_id else None, **details}, commit=False,
    )


def _read_uploads(files: list[UploadFile]) -> list[bytes]:
    """Synchron lesen (Routen laufen im Threadpool, kein DB-Zugriff im Event-Loop)."""
    if not files or len(files) > MAX_UPLOAD_FILES:
        raise _fail("file_count")
    documents = []
    for upload in files:
        data = upload.file.read(MAX_JSON_BYTES + 1)
        if len(data) > MAX_JSON_BYTES:
            raise _fail("file_too_large", status.HTTP_413_CONTENT_TOO_LARGE)
        documents.append(data)
    return documents


@router.get("/integrations/providers", response_model=list[ProviderInfo])
def list_providers(user: CurrentUser = Depends(get_current_user)):
    _tenant(user)
    return [
        ProviderInfo(
            key=key, enabled=providers.is_enabled(key), host=provider.host(), stored_available=secrets.is_configured(),
            default_interval_minutes=sync.DEFAULT_INTERVAL_MINUTES, min_interval_minutes=sync.MIN_INTERVAL_MINUTES,
            max_interval_minutes=sync.MAX_INTERVAL_MINUTES,
        )
        for key, provider in providers.PROVIDERS.items()
    ]


@router.get("/integrations/connections", response_model=list[ConnectionRead])
def list_connections(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    tenant_id = _tenant(user)
    return views.list_connections(db, tenant_id, viewer_id=user.user_id, visible_files=_visible_files(db, user))


# Nächste Einträge je Anbieter (Seitenleiste der Seite «Externe Quellen»). Ein weiterer Anbieter
# mit Terminen trägt hier seine Funktion ein; ohne Eintrag ist die Liste leer.
_UPCOMING = {holiday_sync.PROVIDER_KEY: holiday_sync.upcoming}
UPCOMING_MAX = 10


@router.get("/integrations/connections/{connection_id}/upcoming", response_model=list[UpcomingEntryRead])
def list_upcoming(
    connection_id: uuid.UUID,
    limit: int = Query(default=5, ge=1, le=UPCOMING_MAX),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Nächste Einträge einer Verbindung ab heute (Titel und Datum der verknüpften Termine). Titel
    stammen aus Terminen, daher zusätzlich Termine lesen. Fremde/unbekannte Verbindung: 404."""
    tenant_id = _tenant(user)
    require_permission(user, P.MEETINGS_READ)
    connection = _load(db, tenant_id, connection_id)
    reader = _UPCOMING.get(connection.provider)
    return [UpcomingEntryRead(**entry) for entry in reader(db, connection, limit=limit)] if reader else []


@router.post("/integrations/ecamp3/camps", response_model=list[CampOption])
def list_ecamp_camps(payload: CampListRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Lager des eCamp-Kontos zur Auswahl (Anmeldung nur für diesen Abruf, nichts gespeichert)."""
    tenant_id = _tenant(user)
    _login_rate_limit(user, tenant_id)
    provider = providers.get("ecamp3")
    if provider is None or not providers.is_enabled("ecamp3"):
        raise _fail("provider_disabled", status.HTTP_409_CONFLICT)
    client = providers.client_for(provider)
    try:
        session = provider.login(client, payload.identifier, payload.password.get_secret_value())
        camps = provider.list_sources(client, session)
    except AuthFailed:
        _audit(db, user, "integration.login_failed", None, provider="ecamp3", reason="auth_failed", paused=False)
        db.commit()
        raise _fail("auth_failed") from None
    except ProviderError as exc:
        raise _fail(sync._provider_code(exc), UPSTREAM_FAILED_STATUS) from None
    return [CampOption(external_id=camp.external_id, title=camp.title, url=camp.url) for camp in camps]


@router.post("/integrations/connections", response_model=SyncResult, status_code=status.HTTP_201_CREATED)
def create_connection(payload: ConnectionCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    tenant_id = _tenant(user)
    _ensure_dpa_for_people(db, tenant_id, payload.provider)
    _login_rate_limit(user, tenant_id)
    credentials = sync.Credentials(payload.identifier, payload.password.get_secret_value())
    try:
        # Savepoint: scheitert die Einrichtung, verschwindet nur die angefangene Verbindung (samt
        # verschlüsseltem Passwort); die Sitzung bleibt für den Audit-Eintrag benutzbar.
        with db.begin_nested():
            connection, totals = sync.create_with_login(
                db, tenant_id=tenant_id, user=user, provider_key=payload.provider, camp_url=payload.camp_url, credentials=credentials,
                auth_mode=payload.auth_mode, consent=payload.consent, display_name=payload.display_name,
                interval_minutes=payload.sync_interval_minutes,
            )
    except sync.SyncFailure as exc:
        if exc.code == "auth_failed":
            _audit(db, user, "integration.login_failed", None, provider=payload.provider, reason="auth_failed", paused=False)
            db.commit()
        raise _fail(exc.code, exc.status) from None
    _audit(
        db, user, "integration.connection_created", connection.id, provider=connection.provider, auth_mode=connection.auth_mode,
        password_stored=connection.secret_encrypted is not None, **totals,
    )
    db.commit()
    history.record(db, tenant_id=tenant_id, connection_id=connection.id, trigger="setup", counts=totals)
    return SyncResult(connection=_read(db, connection, user), **totals)


@router.post("/integrations/connections/upload", response_model=SyncResult, status_code=status.HTTP_201_CREATED)
def create_connection_from_upload(
    files: list[UploadFile] = File(...),
    camp_url: str | None = Form(default=None, max_length=500),
    display_name: str | None = Form(default=None, max_length=200),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Rückfall ohne eCamp-Passwort: Programmdatei(en) aus eCamp hochladen (siehe Benutzeranleitung)."""
    tenant_id = _tenant(user)
    documents = _read_uploads(files)
    try:
        connection, totals = sync.create_from_upload(
            db, tenant_id=tenant_id, user=user, provider_key="ecamp3", documents=documents, camp_url=camp_url, display_name=display_name,
        )
    except sync.SyncFailure as exc:
        db.rollback()
        raise _fail(exc.code, exc.status) from None
    _audit(db, user, "integration.connection_created", connection.id, provider=connection.provider, auth_mode="file", **totals)
    db.commit()
    history.record(db, tenant_id=tenant_id, connection_id=connection.id, trigger="upload", counts=totals)
    return SyncResult(connection=_read(db, connection, user), **totals)


@router.patch("/integrations/connections/{connection_id}", response_model=ConnectionRead)
def update_connection(
    connection_id: uuid.UUID, payload: ConnectionUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    tenant_id = _tenant(user)
    connection = _load(db, tenant_id, connection_id, lock=True)
    _ensure_dpa_for_people(db, tenant_id, connection.provider)
    if connection.provider in (holiday_sync.PROVIDER_KEY, hitobito_people.PROVIDER_KEY):
        raise _fail("not_supported", status.HTTP_409_CONFLICT)  # eigene Route holiday_sources.py bzw. hitobito_sources.py
    credentials = _credentials(payload.identifier, payload.password)
    before = {"auth_mode": connection.auth_mode, "password_stored": connection.secret_encrypted is not None}
    if credentials is not None:
        _login_rate_limit(user, tenant_id)
    ran = False
    try:
        sync.update_settings(
            db, connection, user=user, display_name=payload.display_name, interval_minutes=payload.sync_interval_minutes,
            auth_mode=payload.auth_mode, credentials=credentials, consent=payload.consent,
        )
        if credentials is not None:
            # Neues Passwort sofort prüfen (sonst stünde ein falsches Passwort bis zum nächsten Lauf da)
            ran = True
            totals = sync.run(db, connection, actor=user)
        else:
            totals = None
    except sync.SyncFailure as exc:
        db.rollback()
        if ran:
            history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="manual",
                           error_code="auth_failed" if exc.code in ("auth_failed", "auth_failed_paused") else exc.code)
        if exc.code in ("auth_failed", "auth_failed_paused"):
            _audit(db, user, "integration.login_failed", connection_id, provider="ecamp3", reason="auth_failed", paused=False)
            db.commit()
            raise _fail("auth_failed") from None
        raise _fail(exc.code, exc.status) from None
    _audit(
        db, user, "integration.connection_updated", connection.id, before=before,
        after={"auth_mode": connection.auth_mode, "password_stored": connection.secret_encrypted is not None},
        interval=connection.sync_interval_minutes, synced=totals,
    )
    db.commit()
    if totals is not None:
        history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="manual", counts=totals)
    return _read(db, connection, user)


@router.post("/integrations/connections/{connection_id}/sync", response_model=SyncResult)
def sync_connection(
    connection_id: uuid.UUID, payload: SyncRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """«Jetzt abgleichen»: bei «Nur einmalig» mit Anmeldedaten im Body (danach verworfen), bei
    gespeichertem Passwort ohne. Ein Lauf je Verbindung gleichzeitig (sonst 409)."""
    tenant_id = _tenant(user)
    connection = _load(db, tenant_id, connection_id, lock=True)
    _ensure_dpa_for_people(db, tenant_id, connection.provider)
    if connection.provider == holiday_sync.PROVIDER_KEY:
        return _sync_holidays(db, connection, user, tenant_id)
    if connection.provider == hitobito_people.PROVIDER_KEY:
        return _sync_people(db, connection, user, tenant_id)
    credentials = _credentials(payload.identifier, payload.password)
    if credentials is not None or connection.auth_mode == "stored":
        _login_rate_limit(user, tenant_id)
    if connection.status in ("needs_reauth", "error") and connection.auth_mode == "stored" and credentials is None:
        raise _fail("paused_reenter_password", status.HTTP_409_CONFLICT)
    try:
        totals = sync.run(db, connection, credentials=credentials, actor=user)
    except sync.SyncFailure as exc:
        db.commit()  # Fehlerstand, Pause und Audit bleiben
        history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="manual", error_code=exc.code)
        raise _fail(exc.code, exc.status) from None
    if connection.status == "error":
        connection.status = "active"
        connection.paused_at = None
        sync.schedule_next(connection)
    _audit(db, user, "integration.sync_manual", connection.id, **totals)
    db.commit()
    history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="manual", counts=totals)
    return SyncResult(connection=_read(db, connection, user), **totals)


@router.post("/integrations/connections/{connection_id}/upload", response_model=SyncResult)
def upload_program(
    connection_id: uuid.UUID, files: list[UploadFile] = File(...), db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    tenant_id = _tenant(user)
    documents = _read_uploads(files)
    connection = _load(db, tenant_id, connection_id, lock=True)
    _ensure_dpa_for_people(db, tenant_id, connection.provider)
    if connection.provider in (holiday_sync.PROVIDER_KEY, hitobito_people.PROVIDER_KEY):
        raise _fail("not_supported", status.HTTP_409_CONFLICT)
    try:
        totals = sync.upload(db, connection, documents)
    except sync.SyncFailure as exc:
        db.rollback()
        history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="upload", error_code=exc.code)
        raise _fail(exc.code, exc.status) from None
    _audit(db, user, "integration.sync_upload", connection.id, **totals)
    db.commit()
    history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="upload", counts=totals)
    return SyncResult(connection=_read(db, connection, user), **totals)


@router.patch("/integrations/sources/{source_id}", response_model=ConnectionRead)
def update_source(source_id: uuid.UUID, payload: SourceUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    tenant_id = _tenant(user)
    source = views.source_for_tenant(db, tenant_id, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail="Quelle nicht gefunden")
    if source.mode in ("events", "people"):
        raise _fail("not_supported", status.HTTP_409_CONFLICT)  # Feiertage: Einstellung statt Schalter
    source.enabled = payload.enabled
    connection = _load(db, tenant_id, source.connection_id)
    _audit(db, user, "integration.source_updated", connection.id, source_id=str(source.id), enabled=payload.enabled)
    db.commit()
    return _read(db, connection, user)


@router.get("/integrations/connections/{connection_id}/runs", response_model=list[SyncRunRead])
def list_sync_runs(
    connection_id: uuid.UUID,
    limit: int = Query(default=history.KEEP_PER_CONNECTION, ge=1, le=history.KEEP_PER_CONNECTION),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Verlauf der letzten Abgleiche (neueste zuerst): Zeitpunkt, Auslöser, Ergebnis, Zähler,
    Fehlercode - nie Zugangsdaten oder Texte. Fremde/unbekannte Verbindung: 404."""
    tenant_id = _tenant(user)
    connection = _load(db, tenant_id, connection_id)
    return [SyncRunRead.model_validate(run) for run in history.runs(db, tenant_id=tenant_id, connection_id=connection.id, limit=limit)]


@router.delete("/integrations/connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_connection(
    connection_id: uuid.UUID,
    keep_markers: bool = Query(default=False),
    keep_events: bool = Query(default=True),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Trennen: Passwort und Sitzung sofort weg. Aktivitäten wahlweise als manuelle behalten.
    Feiertage (OpenHolidays): Termine wahlweise als eigene behalten (``keep_events``) oder löschen;
    von Hand geänderte und solche mit Protokoll, Abgaben oder Fotos bleiben immer."""
    tenant_id = _tenant(user)
    connection = _load(db, tenant_id, connection_id)
    if connection.provider == hitobito_people.PROVIDER_KEY:
        # Trennen ohne Löschen: Personen bleiben, Verknüpfungen und Token weg. Personen verwalten
        # gehört dazu wie beim Einrichten (Plan 5.5).
        require_permission(user, P.PARTICIPANTS_MANAGE)
        counts = hitobito_people.delete_connection(db, connection)
        _audit(db, user, "integration.connection_deleted", connection_id, provider=hitobito_people.PROVIDER_KEY, **counts)
        _audit(db, user, "integration.token_removed", connection_id, provider=hitobito_people.PROVIDER_KEY)
        db.commit()
        return
    if connection.provider == holiday_sync.PROVIDER_KEY:
        counts = holiday_sync.delete_connection(db, connection, keep_events=keep_events)
        _audit(db, user, "integration.connection_deleted", connection_id, provider=holiday_sync.PROVIDER_KEY, keep_events=keep_events, **counts)
        db.commit()
        return
    provider, had_password = connection.provider, connection.secret_encrypted is not None
    kept = sync.delete_connection(db, connection, keep_markers=keep_markers)
    _audit(db, user, "integration.connection_deleted", connection_id, provider=provider, password_deleted=had_password, kept_markers=kept)
    db.commit()


def _sync_holidays(db: Session, connection, user: CurrentUser, tenant_id: int) -> SyncResult:
    """«Jetzt abgleichen» für Feiertage: öffentliche API, kein Zugang; setzt eine pausierte
    Verbindung fort. Begrenzt wie die Auswahllisten (Schutz der API)."""
    enforce_rate_limit(f"holidays-api-user:{user.user_id}", limit=60, period_seconds=600)
    enforce_rate_limit(f"holidays-api-tenant:{tenant_id}", limit=240, period_seconds=3600)
    if connection.status == "error":
        connection.status = "active"
        connection.paused_at = None
    # Wer abgleicht, übernimmt die Verbindung (Mails, Fortsetzen nach «einrichtende Person ohne Recht»)
    connection.created_by = user.user_id
    try:
        result = holiday_sync.run(db, connection)
    except sync.SyncFailure as exc:
        db.commit()  # Fehlerstand und Backoff bleiben
        history.record(db, tenant_id=tenant_id, connection_id=connection.id, trigger="manual", error_code=exc.code)
        raise _fail(exc.code, exc.status) from None
    _audit(db, user, "integration.sync_manual", connection.id, **result.as_dict())
    db.commit()
    history.record(db, tenant_id=tenant_id, connection_id=connection.id, trigger="manual", counts=result.as_dict())
    holiday_sync.resync_photos(db, result.touched_event_ids)
    return SyncResult(connection=_read(db, connection, user), **result.as_dict())


def _sync_people(db: Session, connection, user: CurrentUser, tenant_id: int) -> SyncResult:
    """«Jetzt abgleichen» für hitobito: braucht zusätzlich «Personen verwalten» (Plan 5.5); höchstens
    6-mal je Stunde je Verbindung. Ein abgelehnter Token pausiert (neuer Token nötig)."""
    require_permission(user, P.PARTICIPANTS_MANAGE)
    enforce_rate_limit(f"hitobito-sync:{connection.id}", limit=6, period_seconds=3600)
    if connection.status == "needs_reauth" or connection.secret_encrypted is None:
        raise _fail("token_required", status.HTTP_409_CONFLICT)
    if connection.status == "error":
        connection.status = "active"
        connection.paused_at = None
    try:
        result = hitobito_people.run(db, connection, actor=user)
    except sync.SyncFailure as exc:
        db.commit()  # Fehlerstand, Backoff bzw. Pause bleiben
        history.record(db, tenant_id=tenant_id, connection_id=connection.id, trigger="manual", error_code=exc.code)
        if is_upstream_failure(exc.status):
            raise _fail(exc.code, exc.status) from exc
        raise _fail(exc.code, exc.status) from None
    counts = result.history_counts()
    _audit(db, user, "integration.sync_manual", connection.id, **counts)
    db.commit()
    history.record(db, tenant_id=tenant_id, connection_id=connection.id, trigger="manual", counts=counts)
    return SyncResult(connection=_read(db, connection, user), **counts)
