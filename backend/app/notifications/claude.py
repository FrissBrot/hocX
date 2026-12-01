"""Mails zum Claude-Zugriff (1.10, Plan 6 «Benachrichtigungen», Plan 8).

An die Person selbst (Kategorie ``account``, Pflicht - wie Sicherheitsmails, Gruppe ``claude.connection``):

| Art | Auslöser | Dedupe |
|---|---|---|
| ``claude.connection_created`` | Verbindung angelegt (gekaperte Sitzung soll auffallen) | je Verbindung |
| ``claude.connection_widened`` | Verbindung erweitert (Bereich, Filter, Ablauf) | je Verbindung und Minute |
| ``claude.connection_revoked`` | Widerruf durch Vereins-Admin oder wegen Token-Wiederverwendung | je Verbindung |
| ``claude.connection_expiring`` | 7 Tage vor Ablauf (Aufräumjob) | je Verbindung und Ablaufdatum |

An die Vereins-Admins (Kategorie ``claude_access``, abschaltbar, nur mit ``settings.manage``):

| ``claude.daily_limit`` | eine Verbindung hat ein Tageslimit erreicht (Aufräumjob) | je Verbindung, Limit und Tag |

Inhalt: Name der Verbindung, Bereiche, Zeitpunkte, Grund als Code - keine Inhalte, keine Objekt-IDs,
keine Links mit Token. Was beim Versand überholt ist (Verbindung gelöscht, Ablauf verschoben), geht
nicht mehr hinaus.
"""
from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import AppUser, ClaudeConnection
from app.notifications import publish

CONNECTIONS_PATH = "/profile/connections"
TENANT_SETTINGS_PATH = "/tenant-settings/claude"
PERSON_KINDS = ("claude.connection_created", "claude.connection_widened", "claude.connection_revoked", "claude.connection_expiring")
DAY_LIMIT_KINDS = ("calls_per_day", "images_per_day", "originals_per_day", "text_chars_per_day")


def _eligible(db: Session, user_id: int) -> bool:
    user = db.get(AppUser, user_id)
    return user is not None and user.login_enabled and user.is_active and bool((user.email or "").strip())


def _publish_person(db: Session, kind: str, connection: ClaudeConnection, *, dedupe: str, **payload) -> None:
    if _eligible(db, connection.user_id):
        publish(db, kind=kind, tenant_id=connection.tenant_id, recipient_ids=[connection.user_id], subject_id=connection.id,
                payload={"at": datetime.now(UTC).isoformat(), **payload}, dedupe=dedupe)


def connection_created(db: Session, connection: ClaudeConnection) -> None:
    """Ohne Commit (in der Transaktion des Aufrufers)."""
    _publish_person(db, "claude.connection_created", connection, dedupe=str(connection.public_id))


def connection_widened(db: Session, connection: ClaudeConnection) -> None:
    _publish_person(db, "claude.connection_widened", connection, dedupe=f"{connection.public_id}:{datetime.now(UTC):%Y%m%d%H%M}")


def connection_revoked(db: Session, connection: ClaudeConnection, *, reason: str) -> None:
    """Nur Widerrufe, die die Person nicht selbst ausgelöst hat (``admin``, ``reuse_detected``)."""
    if reason in ("admin", "reuse_detected"):
        _publish_person(db, "claude.connection_revoked", connection, dedupe=str(connection.public_id), reason=reason)


def connection_expiring(db: Session, connection: ClaudeConnection) -> None:
    _publish_person(db, "claude.connection_expiring", connection, dedupe=f"{connection.public_id}:{connection.expires_at:%Y%m%d}",
                    expires_at=connection.expires_at.isoformat())


def daily_limit(db: Session, connection: ClaudeConnection, *, limit_kind: str, day: str, recipient_ids: list[int]) -> int:
    """An die Vereins-Admins (ohne Commit)."""
    if limit_kind not in DAY_LIMIT_KINDS or not recipient_ids:
        return 0
    return publish(db, kind="claude.daily_limit", tenant_id=connection.tenant_id, recipient_ids=recipient_ids, subject_id=connection.id,
                   payload={"limit": limit_kind, "day": day}, dedupe=f"{connection.public_id}:{limit_kind}:{day}")


def _connections(db: Session, notifications: list) -> dict[int, ClaudeConnection]:
    if not notifications:
        return {}
    tenant_id = notifications[0].tenant_id
    ids = {notification.subject_id for notification in notifications if notification.subject_id}
    if not ids:
        return {}
    return {row.id: row for row in db.scalars(select(ClaudeConnection).where(ClaudeConnection.id.in_(ids), ClaudeConnection.tenant_id == tenant_id))}


def _areas(connection: ClaudeConnection) -> list[str]:
    from app.claude_access.config_schema import parse_stored

    config = parse_stored(connection.config)
    return config.areas() if config is not None else []


def person_items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    connections = _connections(db, notifications)
    items: dict[int, dict] = {}
    for notification in notifications:
        connection = connections.get(notification.subject_id or 0)
        if connection is None or connection.user_id != recipient_id:
            continue
        payload = notification.payload or {}
        if notification.kind == "claude.connection_expiring":
            # Überholt: verlängert, widerrufen oder schon abgelaufen
            try:
                announced = datetime.fromisoformat(str(payload.get("expires_at")))
            except ValueError:
                continue
            if connection.status != "active" or connection.expires_at != announced:
                continue
        items[notification.id] = {
            "kind": notification.kind, "name": connection.name, "areas": _areas(connection), "expires_at": connection.expires_at,
            "reason": payload.get("reason"), "status": connection.status,
        }
    return items


def admin_items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    connections = _connections(db, notifications)
    owners = {row.id: row for row in db.scalars(select(AppUser).where(
        AppUser.id.in_({connection.user_id for connection in connections.values()} or {-1})))}
    items: dict[int, dict] = {}
    for notification in notifications:
        connection = connections.get(notification.subject_id or 0)
        if connection is None:
            continue
        owner = owners.get(connection.user_id)
        payload = notification.payload or {}
        items[notification.id] = {"kind": notification.kind, "name": connection.name, "person": owner.display_name if owner else "",
                                  "limit": payload.get("limit"), "day": payload.get("day")}
    return items
