"""Vom Worker ermittelter Zustand für Anzeige (Admin-Portal) und Monitoring (system_health_service).
Das Backend selbst hat keinen Zugang zum Repository - es liest nur, was hier steht."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models import BackupSettings, BackupTarget


def target_row(db: Session, target_id: int = 1) -> BackupTarget:
    """Zustand eines Ziels (0920). Fehlt die Zeile (neues Ziel vor dem ersten Abgleich), wird sie angelegt."""
    row = db.get(BackupTarget, target_id, populate_existing=True)
    if row is None:
        row = BackupTarget(id=target_id, first_seen_at=datetime.now(UTC))
        db.add(row)
        db.flush()
    return row


def env_target_id(env: Any) -> int:
    return int(getattr(env.config, "target_id", 1) or 1)


# Weitere Ziele laufen im Raster versetzt (Minuten je Zielnummer), damit nicht alle zugleich starten.
TARGET_STAGGER_MINUTES = 30


def target_schedule(settings: BackupSettings, target: BackupTarget | None, target_id: int) -> tuple[int, int]:
    """(Intervall in Stunden, Versatz in Minuten) eines Ziels: Abweichung aus backup_target (.env),
    sonst backup_settings; weitere Ziele ohne eigenen Versatz laufen TARGET_STAGGER_MINUTES je Nummer später."""
    interval = (target.interval_hours if target is not None else None) or settings.interval_hours
    offset = target.schedule_offset_minutes if target is not None else None
    if offset is None:
        offset = (settings.schedule_offset_minutes + TARGET_STAGGER_MINUTES * (target_id - 1)) % 1440
    return int(interval), int(offset)


def target_retention(settings: BackupSettings, target: BackupTarget | None) -> dict[str, int]:
    """Aufbewahrung eines Ziels: Abweichungen aus backup_target, sonst backup_settings."""
    keys = ("keep_within_days", "keep_daily", "keep_weekly", "keep_monthly")
    return {key: int(getattr(target, key) if target is not None and getattr(target, key) is not None else getattr(settings, key))
            for key in keys}


def settings_row(db: Session) -> BackupSettings:
    row = db.get(BackupSettings, 1, populate_existing=True)
    if row is None:  # Migration legt die Zeile an - nur Schutz gegen manuell geleerte Tabelle
        row = BackupSettings(id=1)
        db.add(row)
        db.flush()
    return row


def record_repository_status(db: Session, env: Any, *, ok: bool, info: dict[str, Any] | None = None,
                             error_code: str | None = None, error: str | None = None) -> None:
    row = target_row(db, env_target_id(env))
    previous = dict(row.repository_status or {})
    now = datetime.now(UTC)
    status: dict[str, Any] = {
        "ok": ok,
        "checked_at": now.isoformat(),
        "error_code": error_code,
        "error": (error or "")[:500] or None,
        "last_ok_at": now.isoformat() if ok else previous.get("last_ok_at"),
        "borg_version": previous.get("borg_version"),
    }
    try:
        status["borg_version"] = env.borg.version()
    except Exception:  # noqa: BLE001 - reine Anzeige
        pass
    if info:
        cache = (info.get("cache") or {}).get("stats") or {}
        status.update({
            "repository_id": (info.get("repository") or {}).get("id"),
            "encryption": (info.get("encryption") or {}).get("mode"),
            "stored_bytes": cache.get("unique_csize"),
            "original_bytes": cache.get("total_size"),
            "deduplicated_bytes": cache.get("unique_size"),
        })
    else:
        for key in ("repository_id", "encryption", "stored_bytes", "original_bytes", "deduplicated_bytes"):
            status[key] = previous.get(key)
    quota = env.config.quota_bytes
    status["quota_bytes"] = quota
    status["used_percent"] = round(status["stored_bytes"] / quota * 100, 1) if quota and status.get("stored_bytes") else None
    try:
        env.config.staging_dir.mkdir(parents=True, exist_ok=True)
        usage = shutil.disk_usage(env.config.staging_dir)
        status["staging_free_bytes"] = usage.free
        status["staging_total_bytes"] = usage.total
    except OSError:
        status["staging_free_bytes"] = None
    row.repository_status = status
    row.repository_checked_at = now
    row.worker_config = env.config.public_summary()
    db.commit()


def update_repository_status(db: Session, target_id: int = 1, **values: Any) -> None:
    row = target_row(db, target_id)
    row.repository_status = {**(row.repository_status or {}), **values}
    db.commit()
