"""«Job jetzt ausführen» aus dem Adminportal (hocX 1.10, Plan Admin-Panel §6.4, Migration 0442).

Der Web-Prozess startet keinen Job selbst. ``request_run`` legt eine Anforderung in ``job_trigger``
ab; jeder Prozess mit Loops (Backend, job-worker) fragt offene Anforderungen alle
``POLL_SECONDS`` in EINER Abfrage ab (``_poll_loop``) und weckt den passenden Loop. Der Loop tickt
dann sofort statt nach dem Takt und holt die Anforderung vorher ab (``claim``): nur wer sie bekommt,
führt den zusätzlichen Lauf aus. So läuft ein angestossener Job genau einmal, auch wenn mehrere
Prozesse denselben Loop haben (Advisory-Lock wie im Takt).

Nur Jobs mit ``manual=True`` in job_registry.py. Eine Anforderung, die niemand abholt (Dienst
läuft nicht), verfällt nach ``STALE_AFTER``.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.error_log import record_system_error

_logger = logging.getLogger(__name__)

POLL_SECONDS = 10.0
UNCLAIMED_BACKOFF_SECONDS = 60.0
# Älter = verfallen: der Loop läuft nirgends (Dienst gestoppt) - die Anforderung blockiert dann
# keine neue und weckt niemanden mehr.
STALE_AFTER = timedelta(minutes=15)

_events: dict[str, asyncio.Event] = {}
_poller: asyncio.Task | None = None


def pending_since(db: Session, job_name: str, *, now: datetime | None = None) -> datetime | None:
    """Zeitpunkt der offenen (nicht verfallenen) Anforderung, sonst None."""
    now = now or datetime.now(timezone.utc)
    return db.execute(
        text("SELECT requested_at FROM job_trigger WHERE job_name = :name AND picked_at IS NULL AND requested_at > :cutoff"),
        {"name": job_name, "cutoff": now - STALE_AFTER},
    ).scalar()


def pending_jobs(db: Session, *, now: datetime | None = None) -> dict[str, datetime]:
    now = now or datetime.now(timezone.utc)
    rows = db.execute(
        text("SELECT job_name, requested_at FROM job_trigger WHERE picked_at IS NULL AND requested_at > :cutoff"),
        {"cutoff": now - STALE_AFTER},
    ).all()
    return {name: requested_at for name, requested_at in rows}


def request_run(db: Session, job_name: str, *, admin_id: int | None) -> bool:
    """Anforderung ablegen (ohne Commit). False, wenn schon eine offene Anforderung wartet."""
    from app.core.job_registry import MANUAL_JOB_NAMES

    if job_name not in MANUAL_JOB_NAMES:
        raise ValueError("job_not_manual")
    now = datetime.now(timezone.utc)
    row = db.execute(
        text(
            """
            INSERT INTO job_trigger (job_name, requested_at, requested_by_admin_id, picked_at)
            VALUES (:name, :now, :admin_id, NULL)
            ON CONFLICT (job_name) DO UPDATE
                SET requested_at = EXCLUDED.requested_at, requested_by_admin_id = EXCLUDED.requested_by_admin_id, picked_at = NULL
                WHERE job_trigger.picked_at IS NOT NULL OR job_trigger.requested_at <= :cutoff
            RETURNING job_name
            """
        ),
        {"name": job_name, "now": now, "admin_id": admin_id, "cutoff": now - STALE_AFTER},
    ).first()
    return row is not None


def claim(db: Session, job_name: str) -> bool:
    """Offene Anforderung abholen (mit Commit, bevor der Lauf beginnt): True nur für genau einen.
    Ein Fehler hier darf den Lauf im Takt nicht verhindern: protokollieren, False."""
    try:
        return _claim(db, job_name)
    except SQLAlchemyError as exc:
        db.rollback()
        _logger.exception("Job-Anforderung %s konnte nicht abgeholt werden", job_name)
        record_system_error(db, exc=exc)
        return False


def _claim(db: Session, job_name: str) -> bool:
    claimed = db.execute(
        text(
            "UPDATE job_trigger SET picked_at = now() WHERE job_name = :name AND picked_at IS NULL "
            "AND requested_at > now() - make_interval(secs => :stale) RETURNING job_name"
        ),
        {"name": job_name, "stale": STALE_AFTER.total_seconds()},
    ).first()
    db.commit()
    return claimed is not None


def _poll_once() -> set[str]:
    from app.core.db import system_session

    with system_session("job:job_triggers") as db:
        return set(pending_jobs(db))


_last_poll_error: float = 0.0
POLL_ERROR_LOG_SECONDS = 15 * 60


def _record_poll_error(exc: Exception) -> None:
    """Ausserhalb eines Requests: selbst ins Fehlerprotokoll (CLAUDE.md, Zentrale Fehlererfassung),
    gedrosselt (höchstens alle 15 min je Prozess), damit eine kurze DB-Störung nicht flutet."""
    import time

    global _last_poll_error
    now = time.monotonic()
    if now - _last_poll_error < POLL_ERROR_LOG_SECONDS:
        return
    _last_poll_error = now
    try:
        from app.core.db import system_session

        with system_session("job:job_triggers") as db:
            record_system_error(db, exc=exc)
    except Exception:  # noqa: BLE001 - DB weg: bleibt im Log
        _logger.warning("Fehler der Job-Anforderungen nicht protokollierbar", exc_info=True)


async def _poll_loop() -> None:
    while True:
        await asyncio.sleep(POLL_SECONDS)
        try:
            names = await asyncio.to_thread(_poll_once)
        except Exception as exc:  # noqa: BLE001 - DB kurz weg: nächster Versuch; der Takt läuft ohnehin weiter
            _logger.warning("Job-Anforderungen konnten nicht gelesen werden", exc_info=True)
            await asyncio.to_thread(_record_poll_error, exc)
            continue
        for name in names:
            event = _events.get(name)
            if event is not None:
                event.set()


async def wait_for_next_tick(name: str, interval_seconds: float, *, manual: bool) -> bool:
    """Wartet bis zum nächsten Takt. Bei Jobs mit ``manual`` endet das Warten früher, sobald eine
    Anforderung vorliegt. Rückgabe True = durch eine Anforderung geweckt."""
    global _poller
    if not manual:
        await asyncio.sleep(interval_seconds)
        return False
    try:
        event = _events.setdefault(name, asyncio.Event())
        if _poller is None or _poller.done():
            _poller = asyncio.create_task(_poll_loop())
        try:
            await asyncio.wait_for(event.wait(), timeout=interval_seconds)
            triggered = True
        except asyncio.TimeoutError:
            triggered = False
        event.clear()
        return triggered
    except asyncio.CancelledError:
        raise
    except Exception:  # noqa: BLE001 - ein Fehler hier darf den Loop nie beenden: dann eben im Takt
        _logger.exception("Warten auf Job-Anforderung %s fehlgeschlagen", name)
        await asyncio.sleep(interval_seconds)
        return False


async def backoff_after_unclaimed(interval_seconds: float) -> None:
    """Geweckt, aber die Anforderung nicht abgeholt (Lock bei einem anderen Prozess, Wartung):
    kurz warten, damit der Poller den Loop nicht alle paar Sekunden erneut weckt."""
    await asyncio.sleep(min(interval_seconds, UNCLAIMED_BACKOFF_SECONDS))
