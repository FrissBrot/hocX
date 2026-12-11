"""Fachliches «heute» in Schweizer Zeit.

``date.today()`` liefert im Container das UTC-Datum: zwischen 00:00 und 01:00/02:00 Schweizer Zeit
wäre das noch der Vortag (Dashboard «überfällig», Vertragsende, Terminlisten). Neue Stellen nutzen
``swiss_today()`` statt ``date.today()``.
"""
from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

SWISS_TZ = ZoneInfo("Europe/Zurich")


def swiss_today() -> date:
    return datetime.now(SWISS_TZ).date()


def swiss_date(value: datetime) -> date:
    """Kalendertag eines Zeitpunkts in Schweizer Zeit (naive Werte gelten als UTC)."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(SWISS_TZ).date()
