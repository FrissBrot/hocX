"""Aufräumjob ``claude_access_cleanup`` (stündlich, Backend-Loop, Lock-ID in BACKGROUND_LOCK_IDS):

1. Abgelaufene Verbindungen beenden (Status ``expired``, Tokens sofort weg).
2. Abgelaufene Tokens löschen (Zugriffs-Tokens nach 30 min; benutzte Refresh-Tokens bleiben nur bis
   zu ihrem Ablauf zur Erkennung einer Wiederverwendung).
3. Zugriffsprotokoll nach 90 Tagen löschen (Entscheid, Plan 3).
4. Beendete Verbindungen 90 Tage nach dem Ende löschen (samt Protokoll, FK-Kaskade).
5. Hinweise (1.10, ``notify``): Mail an die Person 7 Tage vor Ablauf und nach einem Widerruf wegen
   Token-Wiederverwendung (der Connector schreibt selbst keine Benachrichtigungen - seine DB-Rolle
   braucht dafür keine Rechte), Mail an die Vereins-Admins, wenn eine Verbindung heute ein
   Tageslimit erreicht hat. Dedupe je Verbindung (und Tag bzw. Ablaufdatum) in ``publish``.
6. Download-Links für Originaldateien (1.11): ungenutzt abgelaufene verfallen lassen (Protokoll
   ``expired``, Tageslimit zurückgebucht), eingelöste/verfallene nach einem Tag löschen.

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
    # 1.11: ungenutzt abgelaufene Download-Links verfallen lassen (Protokoll, Rückbuchung), alte löschen
    from app.claude_access import original_links

    links_expired = original_links.expire_due(db, now=now)
    links_purged = original_links.purge_old(db, now=now)
    notified = notify(db, now=now)
    return {"expired": len(expired_ids), "tokens": tokens, "logs": logs, "connections": connections, "links_expired": links_expired,
            "links_purged": links_purged, **notified}


EXPIRY_NOTICE_DAYS = 7


def notify(db: Session, *, now: datetime) -> dict[str, int]:
    """Hinweise veröffentlichen (committet). Ein Fehler hier bricht das Aufräumen nicht ab, wird aber
    erfasst (Zentrale Fehlererfassung: der Loop läuft ausserhalb eines Requests)."""
    from app.claude_access.metrics import DAY_LIMIT_REASONS, day_start
    from app.notifications import claude as claude_mail
    from app.notifications.platform import settings_managers_by_tenant

    counts = {"expiring_notices": 0, "reuse_notices": 0, "limit_notices": 0}
    try:
        window_end = now + timedelta(days=EXPIRY_NOTICE_DAYS)
        for row in db.scalars(select(ClaudeConnection).where(
            ClaudeConnection.status == "active", ClaudeConnection.expires_at > window_end - timedelta(days=1),
            ClaudeConnection.expires_at <= window_end,
        )):
            claude_mail.connection_expiring(db, row)
            counts["expiring_notices"] += 1
        for row in db.scalars(select(ClaudeConnection).where(
            ClaudeConnection.revoke_reason == "reuse_detected", ClaudeConnection.revoked_at >= now - timedelta(days=1),
        )):
            claude_mail.connection_revoked(db, row, reason="reuse_detected")
            counts["reuse_notices"] += 1
        hits = db.execute(
            select(ClaudeAccessLog.connection_id, ClaudeAccessLog.deny_reason).where(
                ClaudeAccessLog.at >= day_start(now), ClaudeAccessLog.outcome == "limited", ClaudeAccessLog.deny_reason.in_(DAY_LIMIT_REASONS),
            ).distinct()
        ).all()
        if hits:
            managers = settings_managers_by_tenant(db)
            rows = {row.id: row for row in db.scalars(select(ClaudeConnection).where(ClaudeConnection.id.in_({hit[0] for hit in hits})))}
            day = day_start(now).strftime("%Y-%m-%d")
            for connection_id, reason in hits:
                row = rows.get(connection_id)
                if row is not None:
                    counts["limit_notices"] += claude_mail.daily_limit(db, row, limit_kind=reason, day=day,
                                                                       recipient_ids=managers.get(row.tenant_id, []))
        db.commit()
    except Exception as exc:  # noqa: BLE001 - Hinweise sind Zusatz; Fehler erfassen, Aufräumen bleibt gültig
        from app.core.error_log import record_system_error

        db.rollback()
        record_system_error(db, exc=exc)
    return counts
