"""Generischer Abgleich externer Quellen (Plan 3.3, Entscheid F-1 vom 2026-11-27).

Anmeldemodi je Verbindung (``integration_connection.auth_mode``):

- ``once`` «Nur einmalig»: E-Mail/Passwort gehen nur in den einen Abruf, Sitzung und Passwort
  werden danach verworfen (nichts gespeichert). Neuer Abgleich = erneut anmelden.
- ``stored`` «Passwort in hocX merken»: nur mit ausdrücklicher Zustimmung (``consent_at``),
  Passwort und Sitzung verschlüsselt (``secrets``, CONNECTIONS_SECRET_KEY). Der Job
  ``connection_sync`` gleicht im gewählten Intervall ab (Standard 3 h, 1-24 h): die Sitzung
  (JWT, eCamp 12 h) wird wiederverwendet, sonst per Einmal-Refresh erneuert, erst dann mit dem
  Passwort neu angemeldet - so meldet sich hocX selten an.
- ``file``: nur Programmdatei hochladen (Konten ohne eCamp-Passwort, MiData/Google/cevi.db/jubla.db).

Fehler:
- Anmeldung abgelehnt (Passwort geändert): sofort pausieren, Passwort und Sitzung löschen, Mail
  an die einrichtende Person, Audit - nie automatisch erneut versuchen.
- Drosselung/Netz/Serverfehler: Backoff 5, 15, 60, 180 min (höchstens das Intervall), nach
  ``MAX_FAILURES`` Fehlschlägen in Folge Status ``error`` (pausiert) mit Mail.
- Ein Lauf je Verbindung gleichzeitig (``FOR UPDATE SKIP LOCKED``).

Passwörter tauchen nie in Logs, Fehlertexten, Audit oder Antworten auf: Ausnahmen tragen nur
kuratierte Codes (``ProviderError.code``), Audit-Details nur Zähler und Codes.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.permissions import P
from app.models.connection_entities import IntegrationConnection, IntegrationSource
from app.models.entities import AppUser
from app.services.audit_service import AuditService
from app.services.cloud_import.http import UPSTREAM_FAILED_STATUS, ProviderError, ProviderThrottled
from app.services.connections import history, markers, providers, secrets
from app.services.connections.providers.base import (
    AuthFailed, IntegrationProvider, InvalidSourceData, ProviderSession, SessionExpired, Snapshot,
)

_logger = logging.getLogger(__name__)

DEFAULT_INTERVAL_MINUTES = 180
MIN_INTERVAL_MINUTES = 60
MAX_INTERVAL_MINUTES = 1440
BACKOFF_MINUTES = (5, 15, 60, 180)
MAX_FAILURES = 6
DUE_BATCH = 10


class SyncFailure(Exception):
    """Kuratierter Fehler für Routen (Code wird übersetzt, nie mit Zugangsdaten)."""

    def __init__(self, code: str, status: int = 400) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


@dataclass
class Credentials:
    identifier: str
    password: str

    def __repr__(self) -> str:  # nie das Passwort in Tracebacks/Logs
        return "Credentials(identifier=<…>, password=<redacted>)"


def _now() -> datetime:
    return datetime.now(UTC)


def provider_for(connection: IntegrationConnection) -> IntegrationProvider:
    provider = providers.get(connection.provider)
    if provider is None or not providers.is_enabled(connection.provider):
        raise SyncFailure("provider_disabled", 409)
    if connection.instance_host != provider.host():
        # Instanz wurde umkonfiguriert: nie Zugangsdaten an einen anderen Host senden
        raise SyncFailure("instance_changed", 409)
    return provider


def _provider_code(exc: ProviderError) -> str:
    if isinstance(exc, ProviderThrottled):
        return "throttled"
    if exc.code in ("network", "server_error", "login_rejected", "not_found", "access_denied", "host_not_allowed"):
        return exc.code
    return "bad_response"


# --- Anmelden und Abrufen ---------------------------------------------------------------------


def _session_for(
    provider: IntegrationProvider, client, connection: IntegrationConnection, credentials: Credentials | None
) -> tuple[ProviderSession, bool]:
    """Gültige Sitzung: übergebene Zugangsdaten, sonst gespeicherte Sitzung, Refresh, gespeichertes
    Passwort. Rückgabe (Sitzung, neu_angemeldet)."""
    if credentials is not None:
        return provider.login(client, credentials.identifier, credentials.password), True
    if connection.auth_mode != "stored":
        raise SyncFailure("credentials_required", 400)
    session = ProviderSession.from_secret(secrets.decrypt(connection.session_encrypted))
    if session is not None and getattr(provider, "session_valid", lambda s: False)(session):
        return session, False
    if session is not None:
        try:
            return provider.refresh(client, session), False
        except SessionExpired:
            pass
    stored = secrets.decrypt(connection.secret_encrypted)
    if not stored or not stored.get("password"):
        raise AuthFailed("missing")
    return provider.login(client, stored.get("identifier", ""), stored["password"]), True


def fetch(
    provider: IntegrationProvider, connection: IntegrationConnection, source_external_id: str, credentials: Credentials | None
) -> tuple[Snapshot, ProviderSession]:
    client = providers.client_for(provider)
    session, fresh = _session_for(provider, client, connection, credentials)
    try:
        snapshot = provider.fetch_snapshot(client, session, source_external_id)
    except SessionExpired:
        if fresh or connection.auth_mode != "stored" or credentials is not None:
            raise AuthFailed("rejected_after_login") from None
        # gespeicherte Sitzung serverseitig ungültig: einmal frisch anmelden
        stored = secrets.decrypt(connection.secret_encrypted) or {}
        session = provider.login(client, stored.get("identifier", ""), stored.get("password", ""))
        snapshot = provider.fetch_snapshot(client, session, source_external_id)
    return snapshot, session


# --- Speichern --------------------------------------------------------------------------------


def _source(db: Session, connection: IntegrationConnection, snapshot: Snapshot) -> IntegrationSource:
    source = db.scalar(
        select(IntegrationSource).where(
            IntegrationSource.tenant_id == connection.tenant_id,
            IntegrationSource.connection_id == connection.id,
            IntegrationSource.external_id == snapshot.source.external_id,
        )
    )
    if source is None:
        source = IntegrationSource(
            tenant_id=connection.tenant_id, connection_id=connection.id, external_id=snapshot.source.external_id,
            title=snapshot.source.title or snapshot.source.external_id, url=snapshot.source.url, missing_counts={},
        )
        db.add(source)
        db.flush()
    return source


def store(db: Session, connection: IntegrationConnection, snapshot: Snapshot, provider: IntegrationProvider) -> markers.ApplyResult:
    source = _source(db, connection, snapshot)
    source.last_attempt_at = _now()
    result = markers.apply_snapshot(db, source, snapshot, tz=provider.tz)
    connection.last_success_at = connection.last_attempt_at = _now()
    connection.last_error_code = None
    connection.last_error_at = None
    connection.failure_count = 0
    if connection.status in ("error", "needs_reauth", "paused") and connection.auth_mode != "stored":
        connection.status = "active"
    connection.updated_at = _now()
    return result


def _save_session(connection: IntegrationConnection, session: ProviderSession) -> None:
    if connection.auth_mode != "stored":
        return
    connection.session_encrypted = secrets.encrypt(session.to_secret())
    connection.session_expires_at = session.expires_at


def schedule_next(connection: IntegrationConnection, *, after: datetime | None = None) -> None:
    if connection.auth_mode == "stored" and connection.status == "active":
        connection.next_sync_at = (after or _now()) + timedelta(minutes=connection.sync_interval_minutes)
    else:
        connection.next_sync_at = None


# --- Pausieren --------------------------------------------------------------------------------


def pause_for_auth(db: Session, connection: IntegrationConnection, *, reason: str = "auth_failed", actor=None) -> None:
    """Anmeldung abgelehnt: Passwort und Sitzung weg, pausieren, Mail + Audit (ohne Commit)."""
    connection.secret_encrypted = None
    connection.session_encrypted = None
    connection.session_expires_at = None
    connection.status = "needs_reauth"
    connection.paused_at = _now()
    connection.next_sync_at = None
    connection.last_error_code = reason
    connection.last_error_at = connection.last_attempt_at = _now()
    connection.updated_at = _now()
    AuditService().log(
        db, action="integration.login_failed", actor=actor, tenant_id=connection.tenant_id, entity_type="integration_connection",
        details={"connection_id": str(connection.id), "provider": connection.provider, "reason": reason, "paused": True},
        outcome="failure", commit=False,
    )
    _notify(db, connection)


def _notify(db: Session, connection: IntegrationConnection) -> None:
    from app.notifications import integrations as integration_notifications

    integration_notifications.on_paused(db, connection)


def _record_failure(db: Session, connection: IntegrationConnection, code: str, *, retry_after: int | None = None) -> None:
    now = _now()
    connection.failure_count = (connection.failure_count or 0) + 1
    connection.last_error_code = code
    connection.last_error_at = connection.last_attempt_at = now
    connection.updated_at = now
    if connection.auth_mode != "stored":
        return
    if connection.failure_count >= MAX_FAILURES:
        connection.status = "error"
        connection.paused_at = now
        connection.next_sync_at = None
        AuditService().log(
            db, action="integration.sync_paused", tenant_id=connection.tenant_id, entity_type="integration_connection",
            details={"connection_id": str(connection.id), "reason": code, "failures": connection.failure_count},
            outcome="failure", commit=False,
        )
        _notify(db, connection)
        return
    minutes = BACKOFF_MINUTES[min(connection.failure_count, len(BACKOFF_MINUTES)) - 1]
    wait = max(timedelta(minutes=min(minutes, connection.sync_interval_minutes)), timedelta(seconds=retry_after or 0))
    connection.next_sync_at = now + wait


# --- Ein Lauf ---------------------------------------------------------------------------------


def run(
    db: Session, connection: IntegrationConnection, *, credentials: Credentials | None = None, actor=None,
    source_external_id: str | None = None,
) -> dict:
    """Abgleich aller aktiven Quellen der Verbindung (bzw. einer neuen). Ohne Commit; Fehler als
    SyncFailure (Anmeldung abgelehnt pausiert vorher, siehe ``pause_for_auth``)."""
    provider = provider_for(connection)
    if connection.auth_mode == "file":
        raise SyncFailure("upload_required", 400)
    targets = [source_external_id] if source_external_id else [
        source.external_id for source in db.scalars(
            select(IntegrationSource).where(
                IntegrationSource.tenant_id == connection.tenant_id, IntegrationSource.connection_id == connection.id,
                IntegrationSource.enabled.is_(True),
            )
        )
    ]
    connection.last_attempt_at = _now()
    totals = {"created": 0, "updated": 0, "deleted": 0, "unchanged": 0}
    try:
        session: ProviderSession | None = None
        for external_id in targets:
            if session is not None and connection.auth_mode == "stored":
                # dieselbe Sitzung für weitere Lager des Kontos
                snapshot = provider.fetch_snapshot(providers.client_for(provider), session, external_id)
            else:
                snapshot, session = fetch(provider, connection, external_id, credentials)
            result = store(db, connection, snapshot, provider)
            for key, value in result.as_dict().items():
                totals[key] += value
        if session is not None:
            _save_session(connection, session)
    except AuthFailed:
        if connection.auth_mode == "stored" and credentials is None:
            pause_for_auth(db, connection, actor=actor)
            raise SyncFailure("auth_failed_paused", 409) from None
        AuditService().log(
            db, action="integration.login_failed", actor=actor, tenant_id=connection.tenant_id, entity_type="integration_connection",
            details={"connection_id": str(connection.id), "provider": connection.provider, "reason": "auth_failed", "paused": False},
            outcome="failure", commit=False,
        )
        raise SyncFailure("auth_failed", 400) from None
    except ProviderError as exc:
        _record_failure(db, connection, _provider_code(exc), retry_after=getattr(exc, "retry_after", None))
        raise SyncFailure(_provider_code(exc), UPSTREAM_FAILED_STATUS) from exc
    except secrets.SecretDecryptError:
        pause_for_auth(db, connection, reason="secret_unreadable", actor=actor)
        raise SyncFailure("auth_failed_paused", 409) from None
    except markers.MarkerError as exc:
        _record_failure(db, connection, exc.code)
        raise SyncFailure(exc.code, 422) from None
    except InvalidSourceData as exc:
        _record_failure(db, connection, exc.code)
        raise SyncFailure(exc.code, 422) from None
    if connection.auth_mode == "stored" and connection.status == "active":
        schedule_next(connection)
    return totals


# --- Einrichten --------------------------------------------------------------------------------


def create_with_login(
    db: Session, *, tenant_id: int, user, provider_key: str, camp_url: str, credentials: Credentials, auth_mode: str,
    consent: bool, display_name: str | None, interval_minutes: int | None,
) -> tuple[IntegrationConnection, dict]:
    provider = providers.get(provider_key)
    if provider is None or not providers.is_enabled(provider_key):
        raise SyncFailure("provider_disabled", 409)
    if auth_mode not in ("once", "stored"):
        raise SyncFailure("invalid_auth_mode", 400)
    if auth_mode == "stored":
        if not consent:
            raise SyncFailure("consent_required", 400)
        if not secrets.is_configured():
            raise SyncFailure("secret_storage_unavailable", 409)
    try:
        ref = provider.parse_source_url(camp_url)
    except InvalidSourceData as exc:
        raise SyncFailure(exc.code, 400) from None
    connection = IntegrationConnection(
        tenant_id=tenant_id, provider=provider_key, display_name=(display_name or "").strip()[:200] or "eCamp",
        status="active", auth_mode=auth_mode, instance_host=provider.host(), account_label=credentials.identifier[:200],
        sync_interval_minutes=_interval(interval_minutes), created_by=user.user_id, failure_count=0,
    )
    if auth_mode == "stored":
        connection.consent_at = _now()
        connection.consent_by = user.user_id
        connection.secret_encrypted = secrets.encrypt({"identifier": credentials.identifier, "password": credentials.password})
    db.add(connection)
    db.flush()
    totals = run(db, connection, credentials=credentials, actor=user, source_external_id=ref.external_id)
    if not display_name:
        source = db.scalar(select(IntegrationSource).where(IntegrationSource.connection_id == connection.id, IntegrationSource.tenant_id == tenant_id))
        if source is not None:
            connection.display_name = source.title[:200]
    schedule_next(connection)
    return connection, totals


def create_from_upload(
    db: Session, *, tenant_id: int, user, provider_key: str, documents: list[bytes], camp_url: str | None, display_name: str | None,
) -> tuple[IntegrationConnection, dict]:
    provider = providers.get(provider_key)
    if provider is None or not providers.is_enabled(provider_key):
        raise SyncFailure("provider_disabled", 409)
    try:
        ref = provider.parse_source_url(camp_url) if camp_url else None
        snapshot = provider.parse_upload(documents, ref.external_id if ref else None)
    except InvalidSourceData as exc:
        raise SyncFailure(exc.code, 400) from None
    connection = IntegrationConnection(
        tenant_id=tenant_id, provider=provider_key, display_name=(display_name or "").strip()[:200] or snapshot.source.title[:200],
        status="active", auth_mode="file", instance_host=provider.host(), created_by=user.user_id,
        sync_interval_minutes=DEFAULT_INTERVAL_MINUTES, failure_count=0,
    )
    db.add(connection)
    db.flush()
    try:
        result = store(db, connection, snapshot, provider)
    except markers.MarkerError as exc:
        raise SyncFailure(exc.code, 422) from None
    return connection, result.as_dict()


def upload(db: Session, connection: IntegrationConnection, documents: list[bytes]) -> dict:
    """Programmdatei für eine bestehende Verbindung (jeder Modus): gleiche Normalisierung."""
    provider = provider_for(connection)
    existing = [source.external_id for source in db.scalars(
        select(IntegrationSource).where(IntegrationSource.tenant_id == connection.tenant_id, IntegrationSource.connection_id == connection.id)
    )]
    try:
        snapshot = provider.parse_upload(documents, existing[0] if len(existing) == 1 else None)
    except InvalidSourceData as exc:
        raise SyncFailure(exc.code, 400) from None
    if existing and snapshot.source.external_id not in existing:
        raise SyncFailure("file_other_camp", 400)
    try:
        return store(db, connection, snapshot, provider).as_dict()
    except markers.MarkerError as exc:
        raise SyncFailure(exc.code, 422) from None


def _interval(value: int | None) -> int:
    if value is None:
        return DEFAULT_INTERVAL_MINUTES
    return max(MIN_INTERVAL_MINUTES, min(MAX_INTERVAL_MINUTES, int(value)))


def update_settings(
    db: Session, connection: IntegrationConnection, *, user, display_name: str | None = None, interval_minutes: int | None = None,
    auth_mode: str | None = None, credentials: Credentials | None = None, consent: bool = False,
) -> None:
    """Name, Intervall, Modus wechseln bzw. Passwort erneuern (setzt eine pausierte Verbindung fort).
    Wechsel auf «nur einmalig» löscht Passwort und Sitzung sofort."""
    if display_name is not None:
        name = display_name.strip()[:200]
        if not name:
            raise SyncFailure("name_required", 400)
        connection.display_name = name
    if interval_minutes is not None:
        connection.sync_interval_minutes = _interval(interval_minutes)
    target = auth_mode or connection.auth_mode
    if target not in ("once", "stored", "file"):
        raise SyncFailure("invalid_auth_mode", 400)
    if target != "stored":
        connection.secret_encrypted = connection.session_encrypted = None
        connection.session_expires_at = connection.consent_at = connection.consent_by = None
        connection.auth_mode = target
        if connection.status in ("needs_reauth", "error", "paused"):
            connection.status = "active"
        connection.paused_at = None
    elif credentials is not None:
        if not consent:
            raise SyncFailure("consent_required", 400)
        if not secrets.is_configured():
            raise SyncFailure("secret_storage_unavailable", 409)
        connection.auth_mode = "stored"
        connection.consent_at, connection.consent_by = _now(), user.user_id
        connection.secret_encrypted = secrets.encrypt({"identifier": credentials.identifier, "password": credentials.password})
        connection.session_encrypted = None
        connection.account_label = credentials.identifier[:200]
        connection.status, connection.paused_at, connection.failure_count = "active", None, 0
        # Einrichtende Person ist jetzt, wer das Passwort eingegeben hat (Mails, Aufräumen)
        connection.created_by = user.user_id
    elif connection.auth_mode != "stored":
        raise SyncFailure("credentials_required", 400)
    connection.updated_at = _now()
    schedule_next(connection)


# --- Hintergrund -------------------------------------------------------------------------------


def _creator_may_manage(db: Session, connection: IntegrationConnection) -> bool:
    if connection.created_by is None:
        return False
    user = db.get(AppUser, connection.created_by)
    if user is None or user.tenant_id != connection.tenant_id or not user.is_active:
        return False
    from app.core.security import load_role_permissions

    return P.INTEGRATIONS_MANAGE in load_role_permissions(db, user.id)[0]


def reencrypt_pending(db: Session) -> int:
    """Nach einer Schlüsselrotation: Zugänge mit dem aktuellen Schlüssel neu verschlüsseln."""
    if not secrets.is_configured() or not settings.connections_secret_key_previous:
        return 0
    changed = 0
    for connection in db.scalars(
        select(IntegrationConnection).where(IntegrationConnection.secret_encrypted.is_not(None)).with_for_update(skip_locked=True).limit(200)
    ):
        try:
            if secrets.needs_rotation(connection.secret_encrypted):
                connection.secret_encrypted = secrets.rotate(connection.secret_encrypted)
                changed += 1
            if secrets.needs_rotation(connection.session_encrypted):
                connection.session_encrypted = secrets.rotate(connection.session_encrypted)
                changed += 1
        except secrets.SecretDecryptError:
            pause_for_auth(db, connection, reason="secret_unreadable")
    db.commit()
    return changed


def process_due(db: Session) -> dict[str, int]:
    """Job connection_sync: fällige Verbindungen mit gespeichertem Passwort abgleichen.
    Jede Verbindung in eigener Transaktion, gesperrt mit SKIP LOCKED (kein Doppel-Lauf)."""
    from app.core.error_log import record_system_error
    stats = {"synced": 0, "failed": 0, "paused": 0, "rotated": reencrypt_pending(db)}
    if not secrets.is_configured():
        return stats
    for _ in range(DUE_BATCH):
        connection = db.scalar(
            select(IntegrationConnection)
            .where(
                IntegrationConnection.auth_mode == "stored", IntegrationConnection.status == "active",
                IntegrationConnection.next_sync_at.is_not(None), IntegrationConnection.next_sync_at <= _now(),
            )
            .order_by(IntegrationConnection.next_sync_at)
            .with_for_update(skip_locked=True)
            .limit(1)
        )
        if connection is None:
            break
        tenant_id, connection_id = connection.tenant_id, connection.id
        started = _now()
        try:
            if not _creator_may_manage(db, connection):
                pause_for_auth(db, connection, reason="creator_no_permission")
                stats["paused"] += 1
                db.commit()
                history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="auto", error_code="creator_no_permission",
                               started_at=started)
            else:
                totals = run(db, connection)
                stats["synced"] += 1
                db.commit()
                history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="auto", counts=totals, started_at=started)
        except SyncFailure as exc:
            db.commit()  # Fehlerstatus, Backoff bzw. Pause sind gesetzt
            stats["paused" if exc.code == "auth_failed_paused" else "failed"] += 1
            history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="auto", error_code=exc.code, started_at=started)
        except Exception as exc:  # noqa: BLE001 - unerwartet: protokollieren, Verbindung zurückstellen
            db.rollback()
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            fresh = db.get(IntegrationConnection, connection_id)
            if fresh is not None:
                _record_failure(db, fresh, "internal")
                db.commit()
                history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="auto", error_code="internal", started_at=started)
            stats["failed"] += 1
    return stats


def delete_connection(db: Session, connection: IntegrationConnection, *, keep_markers: bool) -> int:
    """Trennen: Passwort und Sitzung sofort weg (vor dem Löschen überschrieben), Marker wahlweise
    als manuell behalten. Ohne Commit."""
    connection.secret_encrypted = connection.session_encrypted = None
    db.flush()
    kept = markers.keep_as_manual(db, connection.tenant_id, connection.id, connection.provider) if keep_markers else 0
    db.delete(connection)
    db.flush()
    return kept


def get_connection(db: Session, tenant_id: int, connection_id: uuid.UUID, *, lock: bool = False) -> IntegrationConnection | None:
    query = select(IntegrationConnection).where(IntegrationConnection.id == connection_id, IntegrationConnection.tenant_id == tenant_id)
    if lock:
        query = query.with_for_update(skip_locked=True)
    return db.scalar(query)
