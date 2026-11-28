"""Backup-Zeitplan in Schweizer Lokalzeit (1.7, app/backup/schedule.py, Migration 0291)."""
from __future__ import annotations

import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from app.backup import schedule
from app.models import BackupSettings
from app.services import backup_admin_service as svc

BACKEND_ROOT = Path(__file__).resolve().parents[1]


def utc(*parts: int) -> datetime:
    return datetime(*parts, tzinfo=UTC)


def test_same_local_time_in_winter_and_summer():
    # Versatz 75 = 01:15 Uhr Schweizer Zeit: im Winter 00:15 UTC, im Sommer 23:15 UTC am Vortag
    assert schedule.schedule_slot(utc(2026, 1, 15, 3, 0), 24, 75) == utc(2026, 1, 15, 0, 15)
    assert schedule.schedule_slot(utc(2026, 7, 15, 3, 0), 24, 75) == utc(2026, 7, 14, 23, 15)
    assert schedule.next_slot(utc(2026, 7, 15, 3, 0), 6, 75) == utc(2026, 7, 15, 5, 15)  # 07:15 Sommerzeit
    assert schedule.next_slot(utc(2026, 1, 15, 3, 0), 6, 75) == utc(2026, 1, 15, 6, 15)  # 07:15 Winterzeit


def test_spring_gap_runs_one_hour_later_not_skipped():
    # 29.03.2026: 02:00 -> 03:00. Slot 02:15 gibt es nicht - er läuft um 03:15 Sommerzeit (01:15 UTC).
    before = utc(2026, 3, 29, 1, 5)  # 03:05 Sommerzeit
    assert schedule.schedule_slot(before, 24, 135) == utc(2026, 3, 28, 1, 15)  # noch der Slot vom Vortag
    assert schedule.next_slot(before, 24, 135) == utc(2026, 3, 29, 1, 15)
    assert schedule.schedule_slot(utc(2026, 3, 29, 1, 20), 24, 135) == utc(2026, 3, 29, 1, 15)


def test_autumn_fold_runs_once():
    # 25.10.2026: 03:00 -> 02:00. 02:15 kommt zweimal vor, der Slot gilt nur beim ersten Mal.
    first = utc(2026, 10, 25, 0, 20)   # 02:20 Sommerzeit
    second = utc(2026, 10, 25, 1, 20)  # 02:20 Winterzeit
    assert schedule.schedule_slot(first, 24, 135) == utc(2026, 10, 25, 0, 15)
    assert schedule.schedule_slot(second, 24, 135) == utc(2026, 10, 25, 0, 15)
    assert schedule.slot_key(schedule.schedule_slot(first, 24, 135)) == schedule.slot_key(schedule.schedule_slot(second, 24, 135))
    assert schedule.next_slot(second, 24, 135) == utc(2026, 10, 26, 1, 15)


def test_slot_key_matches_pre_17_format():
    """Der erste Slot nach der Umstellung (Winter, Versatz +60) ist derselbe Zeitpunkt wie der letzte
    UTC-Slot und hat denselben Schlüssel - kein doppeltes Backup direkt nach dem Update."""
    old_slot = utc(2026, 11, 27, 0, 15)  # bis 1.6: Versatz 15 ab UTC
    new_slot = schedule.schedule_slot(utc(2026, 11, 27, 3, 0), 6, 75)
    assert new_slot == old_slot
    assert schedule.slot_key(new_slot) == f"schedule:{old_slot.isoformat()}"


@pytest.mark.parametrize("interval", [1, 2, 5, 6, 7, 24, 48, 168])
def test_slots_never_in_future_and_next_strictly_after(interval):
    now = utc(2026, 3, 28, 20, 0)
    for _ in range(80):
        slot = schedule.schedule_slot(now, interval, 135)
        following = schedule.next_slot(now, interval, 135)
        assert slot <= now < following
        now += timedelta(minutes=37)


def test_next_backup_at_uses_local_schedule(db):
    row = db.get(BackupSettings, 1)
    row.schedule_enabled, row.interval_hours, row.schedule_offset_minutes = True, 6, 75
    db.flush()
    assert svc.next_backup_at(row, utc(2026, 7, 15, 3, 0)) == utc(2026, 7, 15, 5, 15)
    row.schedule_enabled = False
    assert svc.next_backup_at(row, utc(2026, 7, 15, 3, 0)) is None


def test_migration_shifts_utc_offset_by_one_hour(db, monkeypatch):
    """0291: Versatz ab UTC -> ab Schweizer Zeit, +60 min (Winterzeit, F4 a), über Mitternacht modulo."""
    spec = importlib.util.spec_from_file_location("migration_0291", BACKEND_ROOT / "alembic/versions/0291_backup_local_schedule_probe.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module.op, "execute", lambda sql: db.execute(text(sql)), raising=False)
    for name in ("alter_column", "add_column"):
        monkeypatch.setattr(module.op, name, lambda *args, **kwargs: None, raising=False)
    row = db.get(BackupSettings, 1)
    for before, after in ((15, 75), (1400, 20), (0, 60)):
        row.schedule_offset_minutes = before
        db.flush()
        module.upgrade()
        db.refresh(row)
        assert row.schedule_offset_minutes == after
