"""Fachliches «heute» in Schweizer Zeit.

``date.today()`` liefert im Container das UTC-Datum: zwischen 00:00 und 01:00/02:00 Schweizer Zeit
wäre das noch der Vortag (Dashboard «überfällig», Vertragsende, Terminlisten). Neue Stellen nutzen
``swiss_today()`` statt ``date.today()``.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

SWISS_TZ = ZoneInfo("Europe/Zurich")


def swiss_today() -> date:
    return datetime.now(SWISS_TZ).date()


def swiss_date(value: datetime) -> date:
    """Kalendertag eines Zeitpunkts in Schweizer Zeit (naive Werte gelten als UTC)."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(SWISS_TZ).date()


def swiss_datetime(day: date, hour: int, minute: int = 0) -> datetime:
    """Wanduhrzeit ``hour:minute`` am Kalendertag ``day`` in Schweizer Zeit als UTC-Zeitpunkt.

    Sommerzeit: eine Uhrzeit, die es beim Umstellen im Frühling nicht gibt (02:00-02:59), gilt als
    die Zeit danach (eine Stunde später); eine doppelte im Herbst (02:00-02:59) als die erste."""
    # fold=0 (PEP 495): in der Lücke mit dem Versatz davor gerechnet = eine Stunde später auf der Uhr,
    # bei doppelter Stunde die erste
    return datetime.combine(day, time(hour, minute), tzinfo=SWISS_TZ).astimezone(UTC)


def next_swiss_time(hour: int, minute: int = 0, *, now: datetime | None = None) -> datetime:
    """Nächstes ``hour:minute`` Schweizer Zeit nach ``now`` (UTC-Zeitpunkt), z. B. die gesammelte
    Abgaben-Meldung um 18:00 (Roadmap D, 1.19). Genau jetzt zählt schon als «nächstes Mal»."""
    now = (now or datetime.now(UTC))
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    today = now.astimezone(SWISS_TZ).date()
    candidate = swiss_datetime(today, hour, minute)
    if candidate < now:
        candidate = swiss_datetime(today + timedelta(days=1), hour, minute)
    return candidate


def swiss_time_reached(hour: int, minute: int = 0, *, now: datetime | None = None) -> bool:
    """Ist es in der Schweiz schon ``hour:minute`` oder später (Tageslauf «ab 07:00», 1.19)?"""
    now = (now or datetime.now(UTC))
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    return now.astimezone(SWISS_TZ).time() >= time(hour, minute)
