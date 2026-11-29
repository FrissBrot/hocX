"""Aufräumjob ``claude_access_cleanup`` (stündlich, Backend-Loop, Lock-ID in BACKGROUND_LOCK_IDS):

1. Abgelaufene Verbindungen beenden (Status ``expired``, Tokens sofort weg).
2. Abgelaufene Tokens löschen (Zugriffs-Tokens nach 30 min; benutzte Refresh-Tokens bleiben nur bis
   zu ihrem Ablauf zur Erkennung einer Wiederverwendung).
3. Zugriffsprotokoll nach 90 Tagen löschen (Entscheid, Plan 3).
4. Beendete Verbindungen 90 Tage nach dem Ende löschen (samt Protokoll, FK-Kaskade).

Läuft ohne Mandantenbindung (alle Vereine). In Stapeln, damit keine lange Sperre entsteht.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.claude_access.constants import ENDED_CONNECTION_RETENTION_DAYS, LOG_RETENTION_DAYS
from app.models import ClaudeAccessLog, ClaudeConnection, ClaudeConnectionToken

BATCH = 5000


def _batched_delete(db: Session, model, condition) -> int:
    total = 0
    while True:
        ids = list(db.scalars(select(model.id).where(condition).limit(BATCH)))
        if not ids:
            return total
        db.execute(delete(model).where(model.id.in_(ids)))
        db.commit()
        total += len(ids)
        if len(ids) < BATCH:
            return total


def run(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    now = now or datetime.now(UTC)
    expired_ids = list(db.scalars(select(ClaudeConnection.id).where(
        ClaudeConnection.status.in_(("pending", "active")), ClaudeConnection.expires_at <= now)))
    if expired_ids:
        db.execute(update(ClaudeConnection).where(ClaudeConnection.id.in_(expired_ids)).values(
            status="expired", ended_at=now, pending_until=None))
        db.execute(delete(ClaudeConnectionToken).where(ClaudeConnectionToken.connection_id.in_(expired_ids)))
        db.commit()
    tokens = _batched_delete(db, ClaudeConnectionToken, ClaudeConnectionToken.expires_at <= now)
    logs = _batched_delete(db, ClaudeAccessLog, ClaudeAccessLog.at < now - timedelta(days=LOG_RETENTION_DAYS))
    connections = _batched_delete(db, ClaudeConnection, ClaudeConnection.ended_at < now - timedelta(days=ENDED_CONNECTION_RETENTION_DAYS))
    return {"expired": len(expired_ids), "tokens": tokens, "logs": logs, "connections": connections}
