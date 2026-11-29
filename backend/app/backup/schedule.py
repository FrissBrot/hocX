"""Backup-Zeitplan in Schweizer Lokalzeit (1.7, Migration 0291).

Gespeichert sind Intervall (Stunden) und Versatz in Minuten ab 00:00 **Schweizer Zeit**. Die Läufe
liegen auf einem Raster der Wanduhrzeit (Europe/Zurich): Versatz 75, Intervall 6 → 01:15, 07:15,
13:15, 19:15 Uhr, im Sommer wie im Winter. Bis 1.6 war es ein Versatz ab Mitternacht UTC; dann
liefen die Backups im Sommer eine Stunde später.

Zeitumstellung:
- Frühling (02:00 → 03:00): ein Planzeitpunkt in der fehlenden Stunde läuft eine Stunde später
  (z. B. 02:15 → 03:15 Sommerzeit), er fällt nicht aus.
- Herbst (03:00 → 02:00): ein Planzeitpunkt in der doppelten Stunde läuft einmal, beim ersten
  Durchgang (``fold=0``). Der Idempotenzschlüssel ist der UTC-Zeitpunkt des Slots, darum entsteht im
  zweiten Durchgang kein zweiter Auftrag.

Dieselbe Rechnung steht für die Anzeige in ``frontend/components/admin/backup-admin/backup-utils.ts``.
"""
from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

ZONE = ZoneInfo("Europe/Zurich")
# Rasterbasis als Wanduhrzeit (ohne Zone): 01.01.2000 00:00 Schweizer Zeit
_BASE = datetime(2000, 1, 1)


def _local(now: datetime) -> datetime:
    return now.astimezone(ZONE).replace(tzinfo=None)


def _utc(local: datetime) -> datetime:
    """Wanduhrzeit → UTC. Doppelte Stunde: erster Durchgang (fold=0); fehlende Stunde: Versatz vor
    der Umstellung, also eine Stunde später auf der Uhr."""
    return local.replace(tzinfo=ZONE, fold=0).astimezone(UTC)


def _slot_local(now: datetime, interval_hours: int, offset_minutes: int) -> datetime:
    base = _BASE + timedelta(minutes=offset_minutes)
    interval = timedelta(hours=max(1, interval_hours))
    steps = math.floor((_local(now) - base) / interval)
    return base + steps * interval


def schedule_slot(now: datetime, interval_hours: int, offset_minutes: int) -> datetime:
    """Letzter fälliger Planzeitpunkt (als UTC-Zeitpunkt)."""
    slot = _utc(_slot_local(now, interval_hours, offset_minutes))
    if slot > now:
        # nur denkbar, wenn der Slot in der fehlenden Stunde liegt und «jetzt» davor - dann gilt der vorige
        slot = _utc(_slot_local(now, interval_hours, offset_minutes) - timedelta(hours=max(1, interval_hours)))
    return slot


def next_slot(now: datetime, interval_hours: int, offset_minutes: int) -> datetime:
    """Nächster Planzeitpunkt nach ``now`` (UTC)."""
    interval = timedelta(hours=max(1, interval_hours))
    # ab dem aktuellen Raster-Slot: liegt er in der fehlenden Stunde, ist er auf der Uhr noch nicht dran
    local = _slot_local(now, interval_hours, offset_minutes)
    while _utc(local) <= now:
        local += interval
    return _utc(local)


def slot_key(slot: datetime) -> str:
    """Idempotenzschlüssel eines Zeitplan-Backups: UTC-Zeitpunkt (gleiche Schreibweise wie bis 1.6,
    so kollidiert der erste Slot nach der Umstellung nicht mit einem schon gelaufenen)."""
    return f"schedule:{slot.astimezone(UTC).isoformat()}"
