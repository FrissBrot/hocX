"""Wiederherstellungsdauer anzeigen und Notfallübungen festhalten (1.20, Register H-01).

RPO/RTO sind festgelegt (RUNBOOK «Wiederherstellungsziele»): RPO = Backup-Intervall, RTO =
``backup_rto_hours`` (Standard 8 h für einen Neuaufbau auf neuem Server). Bisher wurde nur das Ziel
genannt; gemessen war nichts. Dieses Modul liefert der Admin-Konsole (System › Backups) die
gemessenen Dauern:

- zuletzt erfolgreicher **Restore-Test** (Backup-Auftrag ``restore_test``, automatisch monatlich):
  Dauer und Umfang des Sicherungspunkts;
- zuletzt abgeschlossene **vollständige Wiederherstellung** bzw. **Mandant als Kopie** aus dem Portal
  (``backup_restore_job``);
- zuletzt gemessene **Notfallübung** (``backup_recovery_drill``, Migration 3050): erfasst von
  ``deploy.sh --restore-from-backup`` (Beginn bis Dienste laufen) oder von Hand über
  ``python -m app.backup.cli record-drill``;
- eine **Hochrechnung** für den Neuaufbau aus dem Durchsatz des letzten vollständigen Restore-Tests
  (nur wenn er alle Objekte zurückgespielt hat) und dem Umfang des jüngsten Sicherungspunkts. Sie ersetzt
  die Übung nicht und wird als Schätzung angezeigt.

Zustand: ``ok`` (Übung innerhalb des RTO und jünger als ``backup_drill_interval_days``),
``no_drill`` (noch nie geübt), ``drill_overdue``, ``over_target`` (Übung oder Hochrechnung über dem
RTO). Bewusst kein Alarm: das ist ein Betriebstermin, keine Störung.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings

SCENARIOS = ("new_server", "database", "full_restore", "tenant_copy")
SOURCES = ("cli", "deploy_restore")
MAX_DURATION_SECONDS = 30 * 86400


def _seconds(started: datetime | None, finished: datetime | None) -> int | None:
    if started is None or finished is None or finished < started:
        return None
    return int((finished - started).total_seconds())


def record_drill(
    db: Session, *, scenario: str, started_at: datetime, finished_at: datetime, succeeded: bool = True,
    archive_name: str | None = None, app_version: str | None = None, recorded_by: str | None = None,
    source: str = "cli", note: str | None = None,
) -> int:
    """Gemessene Notfallübung anfügen (nie ändern). ValueError bei ungültigen Angaben."""
    if scenario not in SCENARIOS:
        raise ValueError(f"Unbekanntes Szenario: {scenario}")
    if source not in SOURCES:
        raise ValueError(f"Unbekannte Quelle: {source}")
    for value in (started_at, finished_at):
        if value.tzinfo is None:
            raise ValueError("Zeitpunkte brauchen eine Zeitzone")
    duration = _seconds(started_at, finished_at)
    if duration is None or duration > MAX_DURATION_SECONDS:
        raise ValueError("Ende muss nach dem Beginn liegen (höchstens 30 Tage)")
    if finished_at > datetime.now(UTC) + timedelta(minutes=5):
        raise ValueError("Ende liegt in der Zukunft")
    row_id = db.scalar(
        text(
            "INSERT INTO backup_recovery_drill (scenario, started_at, finished_at, duration_seconds, succeeded, archive_name, "
            "app_version, recorded_by, source, note) VALUES (:scenario, :started, :finished, :duration, :ok, :archive, :version, "
            ":by, :source, :note) RETURNING id"
        ),
        {
            "scenario": scenario, "started": started_at, "finished": finished_at, "duration": duration, "ok": succeeded,
            "archive": (archive_name or None) and archive_name[:200], "version": (app_version or None) and app_version[:80],
            "by": (recorded_by or None) and recorded_by[:200], "source": source, "note": (note or None) and note[:500],
        },
    )
    db.commit()
    return int(row_id)


def _last_restore_test(db: Session) -> dict[str, Any] | None:
    row = db.execute(text(
        "SELECT j.started_at, j.finished_at, j.result, s.db_dump_bytes, s.object_bytes, s.archive_name "
        "FROM backup_job j LEFT JOIN backup_set s ON s.id = j.backup_set_id "
        "WHERE j.kind = 'restore_test' AND j.state = 'completed' AND j.target_id = 1 AND j.started_at IS NOT NULL "
        "ORDER BY j.finished_at DESC NULLS LAST LIMIT 1"
    )).mappings().first()
    if row is None:
        return None
    result = row["result"] or {}
    mode = (result.get("objects") or {}).get("mode")
    return {
        "at": row["finished_at"], "duration_seconds": _seconds(row["started_at"], row["finished_at"]),
        "bytes": int(row["db_dump_bytes"] or 0) + int(row["object_bytes"] or 0), "all_objects": mode == "all",
    }


def _last_restore(db: Session, kind: str) -> dict[str, Any] | None:
    row = db.execute(text(
        "SELECT started_at, finished_at FROM backup_restore_job WHERE kind = :kind AND state = 'completed' AND started_at IS NOT NULL "
        "ORDER BY finished_at DESC NULLS LAST LIMIT 1"
    ), {"kind": kind}).mappings().first()
    if row is None:
        return None
    return {"at": row["finished_at"], "duration_seconds": _seconds(row["started_at"], row["finished_at"])}


def _last_drill(db: Session) -> dict[str, Any] | None:
    row = db.execute(text(
        "SELECT scenario, finished_at, duration_seconds, succeeded, source FROM backup_recovery_drill "
        "ORDER BY finished_at DESC LIMIT 1"
    )).mappings().first()
    if row is None:
        return None
    return {"at": row["finished_at"], "duration_seconds": int(row["duration_seconds"]), "scenario": row["scenario"],
            "succeeded": bool(row["succeeded"]), "source": row["source"]}


def _latest_bytes(db: Session) -> int | None:
    row = db.execute(text(
        "SELECT db_dump_bytes, object_bytes FROM backup_set WHERE target_id = 1 AND state IN ('completed', 'partial') "
        "ORDER BY snapshot_at DESC LIMIT 1"
    )).mappings().first()
    if row is None:
        return None
    return int(row["db_dump_bytes"] or 0) + int(row["object_bytes"] or 0)


def estimate_seconds(test: dict[str, Any] | None, latest_bytes: int | None) -> int | None:
    """Hochrechnung aus dem letzten vollständigen Restore-Test (Durchsatz) für den jüngsten Punkt.
    Nur mit einem Test über alle Objekte; ein Stichproben-Test sagt über den Durchsatz nichts."""
    if not test or not test.get("all_objects") or not test.get("duration_seconds") or not test.get("bytes") or not latest_bytes:
        return None
    return int(test["duration_seconds"] * latest_bytes / test["bytes"])


def summary(db: Session, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    rto_seconds = int(settings.backup_rto_hours * 3600)
    test = _last_restore_test(db)
    drill = _last_drill(db)
    estimate = estimate_seconds(test, _latest_bytes(db))
    if drill is None:
        state = "no_drill"
    elif not drill["succeeded"] or drill["duration_seconds"] > rto_seconds:
        state = "over_target"
    elif now - drill["at"] > timedelta(days=settings.backup_drill_interval_days):
        state = "drill_overdue"
    else:
        state = "ok"
    if state in ("ok", "drill_overdue", "no_drill") and estimate is not None and estimate > rto_seconds:
        state = "over_target"
    return {
        "state": state, "rto_seconds": rto_seconds, "drill_interval_days": settings.backup_drill_interval_days,
        "last_restore_test": test, "last_full_restore": _last_restore(db, "full"),
        "last_tenant_copy": _last_restore(db, "tenant_copy"), "last_drill": drill, "estimate_seconds": estimate,
    }
