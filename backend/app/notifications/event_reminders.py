"""Erinnerungen an Sitzungen und Termine (1.19, Roadmap D2; Entscheide R5-R8).

- Organisation: ``tenant.event_reminder_config`` = an/aus und bis zu drei Zeitpunkte in Tagen vor dem
  Termin (Vorgabe «2 Tage vorher»), nach dem Update aus (R7). Termin: ``event.reminders_off`` (R8).
- Loop ``event_reminders`` (job-worker, alle 30 min, eigene Lock-ID): ab 07:00 Ortszeit für Termine am
  Tag «heute + N» mit Anwesenheit; je Termin, Abstand und Zeitpunkt genau einmal (``dedupe``) -
  Verschieben erinnert neu. Erinnert werden alle Eingeladenen ausser Abgemeldeten (R6, fest).
- Nie für abgesagte Termine, abgeschlossene Anwesenheit, «nicht mehr eingeladen» oder einen Termin,
  der erst nach 07:00 des Erinnerungstags angelegt wurde (keine nachträgliche Erinnerung).
- Beim Versand prüft ``events.reminder_items_for`` alles neu; vertrauliche Termine nur neutral (K6/K7).
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.swiss_date import SWISS_TZ, swiss_datetime
from app.core.tenant_scope import tenant_scope
from app.models import Event, EventAttendance, Tenant
from app.notifications import publish

REMINDER_HOUR = 7
MAX_TIMES = 3
MAX_DAYS = 30
DEFAULT_DAYS = (2,)


def normalize_days(values: Any) -> list[int]:
    """Gültige Zeitpunkte: ganze Tage 1-30, ohne Doppel, absteigend, höchstens drei."""
    days = sorted({int(value) for value in (values or []) if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= MAX_DAYS}, reverse=True)
    return days[:MAX_TIMES] or list(DEFAULT_DAYS)


def config_of(tenant: Tenant | None) -> dict:
    raw = (tenant.event_reminder_config if tenant is not None else None) or {}
    return {"enabled": bool(raw.get("enabled")), "days": normalize_days(raw.get("days"))}


def write_config(tenant: Tenant, *, enabled: bool, days: list[int]) -> dict:
    """Speichern (ValueError bei ungültigen Tagen, damit das Formular eine Meldung zeigt)."""
    clean = sorted({int(day) for day in days}, reverse=True)
    if not clean or len(clean) > MAX_TIMES or any(day < 1 or day > MAX_DAYS for day in clean):
        raise ValueError("Ein bis drei Zeitpunkte zwischen 1 und 30 Tagen")
    tenant.event_reminder_config = {"enabled": bool(enabled), "days": clean}
    return config_of(tenant)


def eligible_event(event: Event) -> bool:
    return bool(event.attendance_enabled) and not event.is_cancelled and not event.reminders_off and event.attendance_closed_at is None


def recipients(db: Session, event: Event) -> list[int]:
    """Alle Eingeladenen ausser Abgemeldeten (R6); Gäste mit Konto gehören dazu."""
    rows = db.scalars(select(EventAttendance).where(
        EventAttendance.tenant_id == event.tenant_id, EventAttendance.event_id == event.id,
        EventAttendance.no_longer_invited.is_(False), EventAttendance.participant_id.is_not(None),
    )).all()
    return sorted({row.participant_id for row in rows if row.rsvp != "declined"})


def dedupe_key(event: Event, days: int) -> str:
    start = event.start_time.strftime("%H:%M") if event.start_time else ""
    return f"{event.id}:{days}:{event.event_date.isoformat()}{start}"


def scan(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Ein Lauf des Loops (idempotent). ``now`` für Tests."""
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    local = now.astimezone(SWISS_TZ)
    counts = {"events": 0, "notifications": 0}
    if local.hour < REMINDER_HOUR:
        return counts
    today = local.date()
    morning = swiss_datetime(today, REMINDER_HOUR)
    tenants = db.scalars(select(Tenant).where(Tenant.event_reminder_config["enabled"].as_boolean().is_(True))).all()
    for tenant in tenants:
        # Je Mandant gebunden (SECURITY-RULES 1.5): RLS als zweite Sicherung neben den Filtern
        with tenant_scope(db, tenant.id):
            _scan_tenant(db, tenant, today=today, morning=morning, counts=counts)
    db.commit()
    return counts


def _scan_tenant(db: Session, tenant: Tenant, *, today: date, morning: datetime, counts: dict[str, int]) -> None:
    config = config_of(tenant)
    if not config["enabled"]:
        return
    targets = {today + timedelta(days=days): days for days in config["days"]}
    events = db.scalars(select(Event).where(
        Event.tenant_id == tenant.id, Event.event_date.in_(list(targets)), Event.attendance_enabled.is_(True),
        Event.is_cancelled.is_(False), Event.reminders_off.is_(False), Event.attendance_closed_at.is_(None),
    ).order_by(Event.id)).all()
    for event in events:
        # Erst nach dem Erinnerungsmorgen angelegt: keine nachträgliche Erinnerung (Brief 98)
        if event.created_at is not None and event.created_at > morning:
            continue
        days = targets[event.event_date]
        people = recipients(db, event)
        if not people:
            continue
        counts["events"] += 1
        counts["notifications"] += publish(
            db, kind="event.reminder", tenant_id=tenant.id, recipient_ids=people, subject_id=event.id,
            payload={"days": days, "date": event.event_date.isoformat(), "start": event.start_time.strftime("%H:%M") if event.start_time else ""},
            dedupe=dedupe_key(event, days),
        )


def next_reminder(tenant: Tenant | None, event: Event, *, today: date) -> dict:
    """Für Assistent/Termin-Ansicht: Zeitpunkte und nächste Erinnerung (Datum) oder warum keine."""
    config = config_of(tenant)
    if not config["enabled"]:
        return {"state": "org_off", "days": config["days"], "next": None}
    if event.reminders_off:
        return {"state": "event_off", "days": config["days"], "next": None}
    if not eligible_event(event):
        return {"state": "none", "days": config["days"], "next": None}
    upcoming = sorted(event.event_date - timedelta(days=days) for days in config["days"] if event.event_date - timedelta(days=days) >= today)
    return {"state": "on", "days": config["days"], "next": upcoming[0].isoformat() if upcoming else None}
