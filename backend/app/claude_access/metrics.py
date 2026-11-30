"""Kennzahlen des Claude-Zugriffs für Plattform-Admin und Systemcheck (nur Zahlen, ohne Mandant,
ohne Objekte). Läuft ohne Mandantenbindung (Plattform-Session bzw. Hintergrundjob)."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Date, cast, func, select
from sqlalchemy.orm import Session

from app.core.features_generated import F
from app.models import ClaudeAccessLog, ClaudeAccessTenant, ClaudeConnection, TenantFeature


def _count(db: Session, statement) -> int:
    return int(db.scalar(statement) or 0)


def platform_metrics(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    now = now or datetime.now(UTC)
    day_ago, month_ago = now - timedelta(hours=24), now - timedelta(days=30)
    log = ClaudeAccessLog

    def outcomes(since: datetime, outcome: str | None = None) -> int:
        statement = select(func.count()).select_from(log).where(log.at >= since)
        if outcome is not None:
            statement = statement.where(log.outcome == outcome)
        return _count(db, statement)

    return {
        "tenants_enabled": _count(db, select(func.count()).select_from(ClaudeAccessTenant).where(ClaudeAccessTenant.enabled.is_(True))),
        "tenants_with_feature": _count(db, select(func.count()).select_from(TenantFeature).where(
            TenantFeature.feature_code == F.CLAUDE_ACCESS.value, TenantFeature.access == "full")),
        "active_connections": _count(db, select(func.count()).select_from(ClaudeConnection).where(
            ClaudeConnection.status == "active", ClaudeConnection.expires_at > now)),
        "pending_connections": _count(db, select(func.count()).select_from(ClaudeConnection).where(
            ClaudeConnection.status == "pending", ClaudeConnection.pending_until > now)),
        "calls_24h": outcomes(day_ago),
        "calls_30d": outcomes(month_ago),
        "denied_24h": outcomes(day_ago, "denied"),
        "limited_24h": outcomes(day_ago, "limited"),
        "errors_24h": outcomes(day_ago, "error"),
        "token_reuse_30d": _count(db, select(func.count()).select_from(ClaudeConnection).where(
            ClaudeConnection.revoke_reason == "reuse_detected", ClaudeConnection.revoked_at >= month_ago)),
    }


def daily(db: Session, *, since: date) -> list[dict[str, Any]]:
    day = cast(func.timezone("UTC", ClaudeAccessLog.at), Date)
    rows = db.execute(
        select(day.label("day"), func.count().label("calls"),
               func.count().filter(ClaudeAccessLog.outcome == "denied").label("denied"),
               func.count().filter(ClaudeAccessLog.outcome == "limited").label("limited"),
               func.count().filter(ClaudeAccessLog.outcome == "error").label("errors"))
        .where(ClaudeAccessLog.at >= datetime.combine(since, datetime.min.time(), UTC))
        .group_by(day).order_by(day)
    ).all()
    by_day = {row.day: row for row in rows}
    result = []
    current = since
    today = datetime.now(UTC).date()
    while current <= today:
        row = by_day.get(current)
        result.append({"day": current, "calls": int(row.calls) if row else 0, "denied": int(row.denied) if row else 0,
                       "limited": int(row.limited) if row else 0, "errors": int(row.errors) if row else 0})
        current += timedelta(days=1)
    return result


def alert_signals(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Für die Alarmregeln (system_health_service, Check claude_connector)."""
    now = now or datetime.now(UTC)
    hour_ago = now - timedelta(hours=1)
    return {
        "denied_1h": _count(db, select(func.count()).select_from(ClaudeAccessLog).where(ClaudeAccessLog.at >= hour_ago, ClaudeAccessLog.outcome == "denied")),
        "limited_1h": _count(db, select(func.count()).select_from(ClaudeAccessLog).where(ClaudeAccessLog.at >= hour_ago, ClaudeAccessLog.outcome == "limited")),
        "errors_1h": _count(db, select(func.count()).select_from(ClaudeAccessLog).where(ClaudeAccessLog.at >= hour_ago, ClaudeAccessLog.outcome == "error")),
        "token_reuse_24h": _count(db, select(func.count()).select_from(ClaudeConnection).where(
            ClaudeConnection.revoke_reason == "reuse_detected", ClaudeConnection.revoked_at >= now - timedelta(hours=24))),
        # Verbindungen, die heute (UTC-Tag wie die Zähler in limits.py) ein Tageslimit erreicht haben
        "daily_limit_today": _count(db, select(func.count(func.distinct(ClaudeAccessLog.connection_id))).where(
            ClaudeAccessLog.at >= day_start(now), ClaudeAccessLog.outcome == "limited", ClaudeAccessLog.deny_reason.in_(DAY_LIMIT_REASONS))),
    }


# Tageslimits (limits.py) - «limited» mit einem dieser Gründe heisst: bis zum Tageswechsel gesperrt
DAY_LIMIT_REASONS = ("calls_per_day", "images_per_day", "originals_per_day", "text_chars_per_day")


def day_start(now: datetime) -> datetime:
    """Beginn des aktuellen Zählfensters der Tageslimits (UTC-Tag, limits._window)."""
    return datetime(now.year, now.month, now.day, tzinfo=UTC)
