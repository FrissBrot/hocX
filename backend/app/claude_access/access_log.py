"""Zugriffsprotokoll des Claude-Zugriffs (Plan 3, «Datensparsamkeit»): Werkzeug, Bereich, Ergebnis,
Anzahl, höchstens 50 Public-IDs, Bytes, Dauer. Keine Inhalte, keine Suchbegriffe, keine IP.
Aufbewahrung 90 Tage (Job claude_access_cleanup)."""
from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.claude_access.constants import MAX_LOGGED_OBJECT_IDS
from app.models import ClaudeAccessLog, ClaudeConnection

_logger = logging.getLogger("hocx.claude_access")

# expired (1.11): Download-Link für eine Originaldatei ungenutzt abgelaufen (original_links.expire_due)
OUTCOMES = ("ok", "denied", "limited", "error", "expired")
# Höchstens so oft je Minute wird last_used_at geschrieben (spart Schreiblast)
_TOUCH_SECONDS = 60


def record(db: Session, *, connection: ClaudeConnection, tool: str, area: str | None, outcome: str, deny_reason: str | None = None,
           object_ids: list[uuid.UUID] | None = None, object_count: int | None = None, bytes_out: int = 0, duration_ms: int = 0) -> None:
    """Schreibt einen Eintrag und committet (eigener kurzer Schritt nach dem Werkzeug)."""
    ids = list(dict.fromkeys(object_ids or []))[:MAX_LOGGED_OBJECT_IDS]
    db.add(ClaudeAccessLog(
        tenant_id=connection.tenant_id, connection_id=connection.id, user_id=connection.user_id, tool=tool[:64], area=area,
        outcome=outcome if outcome in OUTCOMES else "error", deny_reason=(deny_reason or None) and deny_reason[:64],
        object_count=object_count if object_count is not None else len(object_ids or []), object_ids=ids,
        bytes_out=min(bytes_out, 2**31 - 1), duration_ms=min(duration_ms, 2**31 - 1),
    ))
    now = datetime.now(UTC)
    if outcome == "ok" and (connection.last_used_at is None or (now - connection.last_used_at).total_seconds() >= _TOUCH_SECONDS):
        db.execute(update(ClaudeConnection).where(ClaudeConnection.id == connection.id).values(last_used_at=now))
    db.commit()


def entries(db: Session, *, tenant_id: int, connection_id: int, before: datetime | None, limit: int) -> list[ClaudeAccessLog]:
    statement = select(ClaudeAccessLog).where(ClaudeAccessLog.tenant_id == tenant_id, ClaudeAccessLog.connection_id == connection_id)
    if before is not None:
        statement = statement.where(ClaudeAccessLog.at < before)
    return list(db.scalars(statement.order_by(ClaudeAccessLog.at.desc(), ClaudeAccessLog.id.desc()).limit(limit)))
