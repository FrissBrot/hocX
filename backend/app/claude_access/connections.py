"""Verbindungen des Claude-Zugriffs: anlegen, ändern, vorbereiten, widerrufen, Zustand.

Fehler sind ``ClaudeAccessError`` mit festem Code (API-Vertrag
audit-reports/plans/2026-11-29-claude-connector-api.md, Abschnitt 5); die Routen machen daraus
HTTP-Antworten. Alles hier ist auf den Mandanten des Aufrufers gebunden.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.claude_access import settings_service, tokens
from app.claude_access.config_schema import ConnectionConfig, effective_file_sources, effective_sources, parse_stored, to_stored
from app.claude_access.constants import MAX_CONNECTIONS_PER_USER, MAX_EXPIRY_DAYS, PENDING_MINUTES
from app.claude_access.rights import cut_user
from app.core.permissions import P
from app.core.security import CurrentUser
from app.models import AppUser, ClaudeConnection, StoredFile, Template
from app.models.entities import PhotoAlbum

OPEN_STATUSES = ("pending", "active")


class ClaudeAccessError(Exception):
    def __init__(self, code: str, status_code: int = 422, *, message: str = "", params: dict[str, Any] | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code
        self.message = message or code
        self.params = params or {}


def not_found() -> ClaudeAccessError:
    return ClaudeAccessError("claude_connection_not_found", 404, message="Verbindung nicht gefunden")


def parse_config(raw: Any) -> ConnectionConfig:
    try:
        return ConnectionConfig.model_validate(raw)
    except ValidationError as exc:
        errors = [{"loc": [str(part) for part in error.get("loc", ())], "type": error.get("type")} for error in exc.errors()[:20]]
        raise ClaudeAccessError("claude_invalid_config", message="Konfiguration ungültig", params={"errors": errors}) from None


# ── Lesen ─────────────────────────────────────────────────────────────────


def get_own(db: Session, user: CurrentUser, connection_id: uuid.UUID) -> ClaudeConnection:
    row = db.scalar(select(ClaudeConnection).where(
        ClaudeConnection.public_id == connection_id, ClaudeConnection.tenant_id == user.current_tenant_id,
        ClaudeConnection.user_id == user.user_id,
    ))
    if row is None:
        raise not_found()
    return row


def get_in_tenant(db: Session, tenant_id: int, connection_id: uuid.UUID) -> ClaudeConnection:
    row = db.scalar(select(ClaudeConnection).where(ClaudeConnection.public_id == connection_id, ClaudeConnection.tenant_id == tenant_id))
    if row is None:
        raise not_found()
    return row


def list_own(db: Session, user: CurrentUser) -> list[ClaudeConnection]:
    return list(db.scalars(select(ClaudeConnection).where(
        ClaudeConnection.tenant_id == user.current_tenant_id, ClaudeConnection.user_id == user.user_id,
    ).order_by(ClaudeConnection.created_at.desc())))


def count_open(db: Session, tenant_id: int, user_id: int) -> int:
    return int(db.scalar(select(func.count()).select_from(ClaudeConnection).where(
        ClaudeConnection.tenant_id == tenant_id, ClaudeConnection.user_id == user_id, ClaudeConnection.status.in_(OPEN_STATUSES),
    )) or 0)


@dataclass(frozen=True)
class EffectiveState:
    status: str
    reasons: list[str] = field(default_factory=list)


def effective_state(db: Session, connection: ClaudeConnection, *, owner: AppUser | None = None,
                    caps: settings_service.TenantCaps | None = None, platform: bool | None = None,
                    features: frozenset[str] | None = None, now: datetime | None = None) -> EffectiveState:
    """Anzeige-Zustand mit Gründen. Die Durchsetzung macht die Policy bei jedem Aufruf selbst."""
    from app.core.features_generated import F
    from app.models import TenantFeature

    now = now or datetime.now(UTC)
    if connection.status in ("revoked", "expired"):
        return EffectiveState(connection.status)
    if connection.expires_at <= now:
        return EffectiveState("expired")
    if connection.status == "pending":
        return EffectiveState("pending" if connection.pending_until and connection.pending_until > now else "pending_expired")
    reasons: list[str] = []
    platform = settings_service.platform_enabled(db) if platform is None else platform
    if not platform:
        reasons.append("platform_disabled")
    if features is None:
        features = frozenset(db.scalars(select(TenantFeature.feature_code).where(
            TenantFeature.tenant_id == connection.tenant_id, TenantFeature.access == "full")))
    if F.CLAUDE_ACCESS.value not in features:
        reasons.append("feature_not_booked")
    caps = caps if caps is not None else settings_service.tenant_caps(db, connection.tenant_id)
    if not caps.enabled:
        reasons.append("tenant_disabled")
    state = settings_service.user_state(db, connection.tenant_id, connection.user_id)
    if state == "blocked":
        reasons.append("user_blocked")
    elif not settings_service.user_effectively_allowed(caps, state):
        reasons.append("user_not_allowed")
    owner = owner if owner is not None else db.get(AppUser, connection.user_id)
    if owner is None or not owner.is_active or not owner.login_enabled or owner.has_left:
        reasons.append("account_inactive")
    elif session_revoked_since(owner, connection):
        reasons.append("session_revoked")
    config = parse_stored(connection.config)
    if config is None:
        reasons.append("invalid_config")
    else:
        if any(area not in caps.areas for area in config.areas()):
            reasons.append("area_capped")
        if config.photos is not None and config.photos.allow_originals and not caps.allow_photo_originals:
            reasons.append("originals_capped")
    return EffectiveState("limited" if reasons else "active", reasons)


def session_revoked_since(owner: AppUser, connection: ClaudeConnection) -> bool:
    """Passwortwechsel, «überall abmelden», MFA-Reset nach der Zustimmung (wie Kalender-Abo)."""
    revoked_at = owner.session_revoke_at
    return revoked_at is not None and (connection.authorized_at is None or revoked_at > connection.authorized_at)


# ── Prüfungen beim Speichern ──────────────────────────────────────────────


def _require_available(db: Session, user: CurrentUser) -> settings_service.TenantCaps:
    caps = settings_service.tenant_caps(db, user.current_tenant_id, fresh=True)
    reason = settings_service.availability_reason(db, user, caps)
    if reason is not None:
        raise ClaudeAccessError("claude_unavailable", 403, message="Claude-Zugriff nicht verfügbar", params={"reason": reason})
    return caps


def validate_config(db: Session, user: CurrentUser, config: ConnectionConfig, caps: settings_service.TenantCaps) -> None:
    """Bereiche, Originale, Maskierung und Referenzen gegen Obergrenze und Leserechte der Person."""
    allowed = set(settings_service.readable_areas(cut_user(user), caps))
    if not config.areas():
        raise ClaudeAccessError("claude_area_not_allowed", message="Mindestens ein Bereich nötig", params={"area": None})
    for area in config.areas():
        if area not in allowed:
            raise ClaudeAccessError("claude_area_not_allowed", message="Bereich nicht erlaubt", params={"area": area})
    if config.photos is not None and config.photos.allow_originals and not caps.allow_photo_originals:
        raise ClaudeAccessError("claude_originals_not_allowed", message="Originale nicht erlaubt")
    if caps.force_name_masking and any(
        not getattr(getattr(config, area), "mask_names", True) for area in config.areas()
    ):
        raise ClaudeAccessError("claude_masking_forced", message="Der Verein verlangt die Namensmaskierung")
    validate_references(db, user, config)


def validate_releases(config: ConnectionConfig) -> None:
    """1.11 (Standard «nichts»): jeder gewählte Bereich braucht eine ausdrückliche Freigabe (Auswahl
    oder «alle …»). Die Vorschau prüft das bewusst nicht - dort zählt ein solcher Bereich 0."""
    missing = config.areas_without_release()
    if missing:
        raise ClaudeAccessError("claude_area_without_release", message="Bereich gibt nichts frei", params={"area": missing[0]})


def _invalid_reference() -> ClaudeAccessError:
    # Bewusst ohne Angabe, welche ID: kein Existenz-Orakel für fremde Objekte
    return ClaudeAccessError("claude_invalid_reference", message="Unbekannte oder nicht lesbare Auswahl")


def validate_references(db: Session, user: CurrentUser, config: ConnectionConfig) -> None:
    from app.services.access_service import AccessService

    tenant_id = user.current_tenant_id
    principal = cut_user(user)
    if config.protocols is not None and config.protocols.template_ids:
        rows = db.execute(select(Template.id, Template.public_id).where(
            Template.public_id.in_(config.protocols.template_ids), Template.tenant_id == tenant_id)).all()
        access = AccessService()
        if len(rows) != len(set(config.protocols.template_ids)) or not all(access.can_read_template(db, principal, row.id) for row in rows):
            raise _invalid_reference()
    if config.photos is not None:
        if config.photos.album_ids:
            found = set(db.scalars(select(PhotoAlbum.id).where(PhotoAlbum.id.in_(config.photos.album_ids), PhotoAlbum.tenant_id == tenant_id)))
            if found != set(config.photos.album_ids):
                raise _invalid_reference()
        if config.photos.file_ids:
            found = set(db.scalars(select(StoredFile.public_id).where(
                StoredFile.public_id.in_(config.photos.file_ids), StoredFile.tenant_id == tenant_id, StoredFile.mime_type.like("image/%"))))
            if found != set(config.photos.file_ids) or not _readable_photos(db, principal, list(found)):
                raise _invalid_reference()
            if _any_cloud_import(db, tenant_id, list(found), exclude_cloud_imports=config.photos.exclude_cloud_imports):
                # Gleiche Antwort wie fremde IDs: blockierte Cloud-Importe nur mit Freigabe wählbar (1.10.2)
                raise _invalid_reference()
    if config.files is not None and config.files.file_ids:
        from app.claude_access.sources import files as file_source

        if not file_source.all_selectable(db, principal, list(config.files.file_ids),
                                          exclude_cloud_imports=config.files.exclude_cloud_imports):
            raise _invalid_reference()
    if config.submissions is not None:
        from app.claude_access.sources import submissions as submission_source

        if not submission_source.all_readable(db, principal, list(config.submissions.assignment_ids)):
            raise _invalid_reference()


def _any_cloud_import(db: Session, tenant_id: int, file_ids: list[uuid.UUID], *, exclude_cloud_imports: bool) -> bool:
    """Ist eine der Dateien (Public-IDs) ein gesperrter Cloud-Import (Google immer, sonst ohne Freigabe -
    wie file_repository mit ConnectorPhotoScope.blocked_import_sources)?"""
    from app.models.import_entities import ImportItem, ImportJob
    from app.repositories.connector_scope import ConnectorPhotoScope

    blocked = ConnectorPhotoScope(sources=(), exclude_cloud_imports=exclude_cloud_imports).blocked_import_sources()

    return db.scalar(select(select(ImportItem.id).join(ImportJob, ImportJob.id == ImportItem.job_id).join(
        StoredFile, StoredFile.id == ImportItem.stored_file_id).where(
        StoredFile.public_id.in_(file_ids), StoredFile.tenant_id == tenant_id, ImportJob.source.in_(blocked),
    ).exists())) is True


def _readable_photos(db: Session, principal: CurrentUser, file_ids: list[uuid.UUID]) -> bool:
    """Alle einzeln gewählten Fotos sind für den gekürzten Benutzer lesbar (dieselbe Übersicht wie
    sources.photos.verify: Reichweite «nur zugewiesene», Protokollregel). Sonst verriete das Speichern,
    ob eine fremde Foto-ID im Verein existiert (Security-Review 1.8, N4)."""
    from app.claude_access.sources.photos import protocol_scope_for_user
    from app.services import context_visibility_service
    from app.services.file_service import FileService

    items = FileService().list_tenant_files(
        db, principal.current_tenant_id, skip=0, limit=len(file_ids), file_ids=file_ids, only_images=True, media_kind="image",
        readable_assignment_ids=context_visibility_service.readable_assignment_ids(db, principal),
        protocol_scope=protocol_scope_for_user(db, principal),
    )
    return {item.id for item in items} == set(file_ids)


def _expiry(caps: settings_service.TenantCaps, days: int) -> datetime:
    limit = min(MAX_EXPIRY_DAYS, caps.max_expiry_days)
    if days < 1 or days > limit:
        raise ClaudeAccessError("claude_expiry_too_long", message="Ablauf zu lang", params={"max_days": limit})
    return datetime.now(UTC) + timedelta(days=days)


# ── Ändern ────────────────────────────────────────────────────────────────


def create(db: Session, user: CurrentUser, *, name: str, expires_in_days: int, config: ConnectionConfig) -> ClaudeConnection:
    # Geteilte Sperre, bevor die Obergrenzen gelesen werden: senkt der Verein sie gleichzeitig,
    # wartet er bis zu diesem Commit und kürzt die neue Verbindung mit (settings_service.lock_tenant_caps).
    settings_service.lock_tenant_caps(db, user.current_tenant_id, exclusive=False)
    caps = _require_available(db, user)
    validate_config(db, user, config, caps)
    validate_releases(config)
    expires_at = _expiry(caps, expires_in_days)
    # Sperre auf das Konto: zwei gleichzeitige Anlagen dürfen die Grenze nicht überschreiten
    db.execute(select(AppUser.id).where(AppUser.id == user.user_id).with_for_update())
    if count_open(db, user.current_tenant_id, user.user_id) >= MAX_CONNECTIONS_PER_USER:
        raise ClaudeAccessError("claude_connection_limit", 409, message="Höchstens 3 Verbindungen", params={"max": MAX_CONNECTIONS_PER_USER})
    row = ClaudeConnection(
        tenant_id=user.current_tenant_id, user_id=user.user_id, name=name.strip(), status="pending", config=to_stored(config),
        pending_until=datetime.now(UTC) + timedelta(minutes=PENDING_MINUTES), expires_at=expires_at,
    )
    db.add(row)
    db.flush()
    return row


def update(db: Session, user: CurrentUser, row: ClaudeConnection, *, name: str | None, config: ConnectionConfig | None,
           expires_in_days: int | None) -> ClaudeConnection:
    if row.status not in OPEN_STATUSES:
        raise ClaudeAccessError("claude_connection_ended", 409, message="Verbindung beendet")
    if config is not None or expires_in_days is not None:
        # wie in create: Obergrenzen erst nach der geteilten Sperre und frisch lesen
        settings_service.lock_tenant_caps(db, user.current_tenant_id, exclusive=False)
    if config is not None:
        caps = settings_service.tenant_caps(db, user.current_tenant_id, fresh=True)
        validate_config(db, user, config, caps)
        validate_releases(config)
        row.config = to_stored(config)
    if expires_in_days is not None:
        caps = settings_service.tenant_caps(db, user.current_tenant_id, fresh=True)
        row.expires_at = _expiry(caps, expires_in_days)
    if name is not None:
        row.name = name.strip()
    db.flush()
    return row


def is_widening(row: ClaudeConnection, *, config: ConnectionConfig | None, expires_in_days: int | None) -> bool:
    """Erweitern verlangt Step-up; Einschränken nicht."""
    from app.claude_access.config_schema import is_narrowing

    if config is not None:
        old = parse_stored(row.config)
        if old is None or not is_narrowing(old, config):
            return True
    if expires_in_days is not None and datetime.now(UTC) + timedelta(days=expires_in_days) > row.expires_at:
        return True
    return False


def prepare(db: Session, user: CurrentUser, row: ClaudeConnection) -> ClaudeConnection:
    """Erneut verbindbar (30 min). Bestehende Tokens fallen weg; die Verbindung ist bis zur neuen
    Zustimmung wieder «vorbereitet»."""
    if row.status not in OPEN_STATUSES or row.expires_at <= datetime.now(UTC):
        raise ClaudeAccessError("claude_connection_ended", 409, message="Verbindung beendet")
    _require_available(db, user)
    tokens.revoke_all(db, row.id)
    row.status = "pending"
    row.pending_until = datetime.now(UTC) + timedelta(minutes=PENDING_MINUTES)
    db.flush()
    return row


def revoke(db: Session, row: ClaudeConnection, *, reason: str, actor_user_id: int | None) -> ClaudeConnection:
    """Widerruf (sofort): Tokens weg, Status revoked, Eintrag im Löschjournal (ein Restore darf die
    Verbindung nicht zurückbringen). In der Transaktion des Aufrufers."""
    from app.services import erasure_journal

    tokens.revoke_all(db, row.id)
    if row.status in OPEN_STATUSES:
        now = datetime.now(UTC)
        row.status = "revoked"
        row.revoked_at = now
        row.ended_at = now
        row.revoked_by = actor_user_id
        row.revoke_reason = reason
        row.pending_until = None
        erasure_journal.record(db, "claude_connection", row.public_id, tenant_id=row.tenant_id)
    db.flush()
    return row


def revoke_replayed(db: Session, row: ClaudeConnection) -> None:
    """Löschjournal-Replay nach einem Restore: den Widerruf erneut anwenden (committet)."""
    tokens.revoke_all(db, row.id)
    if row.status in OPEN_STATUSES:
        now = datetime.now(UTC)
        row.status, row.revoked_at, row.ended_at, row.revoke_reason, row.pending_until = "revoked", now, now, "restore", None
    db.commit()


def clamp_expiry(db: Session, tenant_id: int, max_days: int) -> int:
    """Senkt der Verein den höchsten Ablauf, werden offene Verbindungen gekürzt."""
    limit = datetime.now(UTC) + timedelta(days=max_days)
    rows = list(db.scalars(select(ClaudeConnection).where(
        ClaudeConnection.tenant_id == tenant_id, ClaudeConnection.status.in_(OPEN_STATUSES), ClaudeConnection.expires_at > limit)))
    for row in rows:
        row.expires_at = limit
    db.flush()
    return len(rows)


# ── Zusammenfassung ohne Objekt-IDs (Admin-Ansicht, Zustimmungsseite) ──────


def _viewer_templates(db: Session, viewer: CurrentUser | None):
    """Welche Vorlagen ``viewer`` lesen darf: ``None`` = alle (ohne Betrachter: Eigentümersicht),
    sonst eine Menge interner IDs (leer = keine)."""
    if viewer is None:
        return None
    from app.services.access_service import AccessService

    if not viewer.can(P.MEETINGS_READ):
        return set()
    return AccessService().readable_template_ids(db, viewer)


def _viewer_assignments(db: Session, viewer: CurrentUser | None):
    """Abgabe-Aufträge, die ``viewer`` lesen darf (submissions.read inkl. Reichweite
    «zugewiesene»): ``None`` = alle, sonst Menge interner IDs."""
    if viewer is None:
        return None
    from app.services.submission_reviewer_service import visible_assignment_ids

    if not viewer.can(P.SUBMISSIONS_READ):
        return set()
    return visible_assignment_ids(db, viewer)


def _split_visible(rows: list[tuple[int, str]], allowed: set[int] | None) -> tuple[list[str], int]:
    """(sichtbare Namen, Anzahl ausgeblendeter) - ``allowed`` None = alle sichtbar."""
    names = [name for row_id, name in rows if allowed is None or row_id in allowed]
    return names, len(rows) - len(names)


def summary(db: Session, tenant_id: int, raw_config: Any, *, viewer: CurrentUser | None = None) -> dict[str, Any]:
    """Filter einer Verbindung in Worten. ``viewer``: Admin-Sicht auf fremde Verbindungen
    (Berechtigungs-Konsistenz B-7) - Namen von Vorlagen, Alben und Abgaben nur, wenn der
    Betrachter sie selbst lesen darf, sonst nur ihre Anzahl (``hidden_*``). Ohne ``viewer``
    (eigene Verbindung, Zustimmung) alle Namen."""
    config = parse_stored(raw_config)
    if config is None:
        return {"areas": [], "invalid": True}
    # 1.11: «weit offen» (ausdrücklich «alle …») für den Hinweis «jetzt eingrenzen»
    result: dict[str, Any] = {"areas": config.areas(), "wide_open": config.wide_open_areas()}
    if config.protocols is not None:
        rows = [(row.id, row.name) for row in db.execute(select(Template.id, Template.name).where(
            Template.public_id.in_(config.protocols.template_ids), Template.tenant_id == tenant_id).order_by(Template.name))] \
            if config.protocols.template_ids else []
        names, hidden = _split_visible(rows, _viewer_templates(db, viewer) if rows else None)
        result["protocols"] = {"templates": names, "all_templates": config.protocols.all_templates, "date_from": config.protocols.date_from, "date_to": config.protocols.date_to,
                               "mask_names": config.protocols.mask_names}
        if viewer is not None:
            result["protocols"]["hidden_templates"] = hidden
    if config.photos is not None:
        album_rows = list(db.execute(select(PhotoAlbum.id, PhotoAlbum.name, PhotoAlbum.submission_assignment_id).where(
            PhotoAlbum.id.in_(config.photos.album_ids), PhotoAlbum.tenant_id == tenant_id).order_by(PhotoAlbum.name))) \
            if config.photos.album_ids else []
        albums = [row.name for row in album_rows]
        hidden_albums = 0
        if viewer is not None and album_rows:
            if not viewer.can(P.PHOTOS_READ):
                albums, hidden_albums = [], len(album_rows)
            else:
                # Wie die Albenliste (list_albums_with_stats): Alben eines nicht lesbaren
                # Abgabe-Auftrags verraten mit dem Namen dessen Titel
                from app.services.context_visibility_service import readable_assignment_ids

                readable = readable_assignment_ids(db, viewer)
                albums = [row.name for row in album_rows
                          if readable is None or row.submission_assignment_id is None or row.submission_assignment_id in readable]
                hidden_albums = len(album_rows) - len(albums)
        result["photos"] = {
            "albums": albums, "all_photos": config.photos.all_photos, "selected_photo_count": len(config.photos.file_ids), "sources": list(effective_sources(config.photos)),
            "tags_any": list(config.photos.tags_any), "date_from": config.photos.date_from, "date_to": config.photos.date_to,
            "allow_originals": config.photos.allow_originals, "exclude_cloud_imports": config.photos.exclude_cloud_imports,
        }
        if viewer is not None:
            result["photos"]["hidden_albums"] = hidden_albums
    if config.todos is not None:
        result["todos"] = {"all_todos": config.todos.all_todos, "only_mine": config.todos.only_mine, "only_open": config.todos.only_open,
                           "tags_any": list(config.todos.tags_any), "mask_names": config.todos.mask_names}
    if config.events is not None:
        result["events"] = {"all_events": config.events.all_events, "date_from": config.events.date_from, "date_to": config.events.date_to,
                            "tags_any": list(config.events.tags_any), "mask_names": config.events.mask_names}
    if config.files is not None:
        result["files"] = {"all_files": config.files.all_files, "sources": list(effective_file_sources(config.files)), "tags_any": list(config.files.tags_any),
                           "selected_file_count": len(config.files.file_ids), "date_from": config.files.date_from,
                           "date_to": config.files.date_to, "mask_names": config.files.mask_names,
                           "exclude_cloud_imports": config.files.exclude_cloud_imports}
    if config.submissions is not None:
        from app.models import SubmissionAssignment

        rows = [(row.id, row.title) for row in db.execute(select(SubmissionAssignment.id, SubmissionAssignment.title).where(
            SubmissionAssignment.public_id.in_(config.submissions.assignment_ids), SubmissionAssignment.tenant_id == tenant_id,
        ).order_by(SubmissionAssignment.title))]
        titles, hidden = _split_visible(rows, _viewer_assignments(db, viewer) if rows else None)
        result["submissions"] = {"assignments": titles, "mask_names": config.submissions.mask_names}
        if viewer is not None:
            result["submissions"]["hidden_assignments"] = hidden
    return result
