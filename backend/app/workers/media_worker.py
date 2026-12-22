"""media-worker: verarbeitet Galerie-Videos (video_asset, Migration 0337) und Live-Photo-Clips
(live_clip_job, Migration 0400) und prüft einmalig bestehende Live-Photo-Paare (live_pair_check,
Migration 0670, services/live_pair_check.py).

Eigener Container mit Backend-Image (docker-compose*.yml), ohne eingehende Ports, ohne Anmelde- und
Admin-Secrets (HOCX_PROCESS_KIND=media-worker, SECRETLESS_PROCESS_KINDS), ohne Internet: fremde
Videos öffnet nur dieser Dienst mit ffmpeg/ffprobe, und das nur in der Sandbox
(services/documents/sandbox.py) mit Landlock-Eingrenzung (services/documents/landlock.py: kein
Zugriff auf /run/secrets und /app, kein TCP). Ein Video zur Zeit; mehrere Instanzen sind sicher (FOR UPDATE SKIP
LOCKED + Lease). Während voller Wartung wird nichts übernommen. Lebenszeichen und Läufe erscheinen
unter /admin/jobs (Job media_worker), die Warteschlange unter /admin/system (Prüfung video_queue)."""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
import uuid
from datetime import UTC, datetime

from sqlalchemy import text

from app.core.config import settings
from app.core.db import engine, system_session
from app.core.error_log import record_system_error
from app.core.job_runs import format_job_error, record_job_run
from app.services import live_pair_check
from app.services import media_processing_service as processing
from app.services.documents import landlock
from app.services.maintenance_service import current_effective_state

_logger = logging.getLogger("hocx.media_worker")

JOB_NAME = "media_worker"
HEARTBEAT_SECONDS = 60
EXPIRY_INTERVAL_SECONDS = 60 * 60
# Einmal-Job live_pair_check: ist die Warteschlange leer, täglich «erledigt» melden (/admin/jobs)
PAIR_CHECK_IDLE_REPORT_SECONDS = 24 * 60 * 60


def _heartbeat() -> None:
    try:
        with engine.begin() as conn:
            conn.execute(text("SELECT record_job_heartbeat(:job_name)"), {"job_name": JOB_NAME})
    except Exception:  # noqa: BLE001 - Lebenszeichen ist best effort, fehlt es, meldet /admin/jobs das
        _logger.warning("Heartbeat konnte nicht gemeldet werden", exc_info=True)


class _LeaseKeeper(threading.Thread):
    """Verlängert die Lease, solange ein langes Umwandeln läuft, und meldet Lebenszeichen."""

    def __init__(self, asset_id: int, owner: str) -> None:
        super().__init__(daemon=True)
        self.asset_id = asset_id
        self.owner = owner
        self.stop = threading.Event()

    def run(self) -> None:
        interval = max(settings.media_job_lease_seconds / 3, 10)
        while not self.stop.wait(interval):
            _heartbeat()
            try:
                with system_session("worker:media") as db:
                    if not processing.renew_lease(db, self.asset_id, self.owner):
                        return
            except Exception:  # noqa: BLE001 - nächster Versuch beim nächsten Intervall
                _logger.warning("Lease von Video %s konnte nicht verlängert werden", self.asset_id, exc_info=True)


def _run_video(owner: str) -> bool:
    with system_session("worker:media") as db:
        asset_id = processing.claim_next(db, owner)
    if asset_id is None:
        return False
    keeper = _LeaseKeeper(asset_id, owner)
    keeper.start()
    started_at = datetime.now(UTC)
    try:
        with system_session("worker:media") as db:
            outcome = processing.process(db, asset_id, owner)
        _logger.info("Video-Auftrag %s: %s (%s)", asset_id, outcome.state, outcome.error)
        failed = outcome.state == "failed"
        record_job_run(
            JOB_NAME, status="failure" if failed else "success", started_at=started_at, finished_at=datetime.now(UTC),
            error=f"Video {asset_id}: {outcome.error}"[:4000] if failed else None, keep_history=False,
        )
    except processing.LeaseLost:
        _logger.info("Video-Auftrag %s: Lease verloren, Ergebnis verworfen", asset_id)
    except Exception as exc:
        # Unerwartet (z. B. DB weg): protokollieren; nach Ablauf der Lease erneut übernommen
        _logger.exception("Video-Auftrag %s: unerwarteter Fehler", asset_id)
        with system_session("worker:media") as db:
            record_system_error(db, exc=exc)
        record_job_run(
            JOB_NAME, status="failure", started_at=started_at, finished_at=datetime.now(UTC),
            error=format_job_error(exc), keep_history=False,
        )
    finally:
        keeper.stop.set()
    return True


def _run_clean() -> bool:
    with system_session("worker:media") as db:
        asset_id = processing.claim_clean(db)
    if asset_id is None:
        return False
    try:
        with system_session("worker:media") as db:
            result = processing.process_clean(db, asset_id)
        _logger.info("Bereinigte Fassung %s: %s", asset_id, result)
    except Exception as exc:
        _logger.exception("Bereinigte Fassung %s: unerwarteter Fehler", asset_id)
        with system_session("worker:media") as db:
            record_system_error(db, exc=exc)
    return True


def _run_live_clip(owner: str, mode: str) -> bool:
    """Ein Live-Photo-Clip (1.10): neue Uploads (transcode) vor dem Bestand (sanitize)."""
    with system_session("worker:media") as db:
        job_id = processing.claim_live_clip(db, owner, mode)
    if job_id is None:
        return False
    try:
        with system_session("worker:media") as db:
            result = processing.process_live_clip(db, job_id, owner)
        _logger.info("Live-Clip-Auftrag %s (%s): %s", job_id, mode, result)
    except Exception as exc:
        # Unerwartet: protokollieren; nach Ablauf der Lease erneut übernommen
        _logger.exception("Live-Clip-Auftrag %s: unerwarteter Fehler", job_id)
        with system_session("worker:media") as db:
            record_system_error(db, exc=exc)
    return True


def _run_live_pair_check(owner: str) -> bool:
    """Einmalige Nachprüfung eines bestehenden Live-Photo-Paars (1.12), nach allem anderen."""
    with system_session("worker:media") as db:
        row_id = live_pair_check.claim(db, owner)
    if row_id is None:
        return False
    started_at = datetime.now(UTC)
    try:
        with system_session("worker:media") as db:
            result = live_pair_check.process(db, row_id, owner)
        with system_session("worker:media") as db:
            finished = live_pair_check.report_finished(db)
        if result in ("detached", "trashed") or finished:
            _logger.info("Live-Paar-Prüfung %s: %s; fertige Mandanten: %s", row_id, result, finished)
        record_job_run(live_pair_check.JOB_NAME, status="success", started_at=started_at, finished_at=datetime.now(UTC), keep_history=False)
    except Exception as exc:
        _logger.exception("Live-Paar-Prüfung %s: unerwarteter Fehler", row_id)
        with system_session("worker:media") as db:
            record_system_error(db, exc=exc)
        record_job_run(
            live_pair_check.JOB_NAME, status="failure", started_at=started_at, finished_at=datetime.now(UTC),
            error=format_job_error(exc), keep_history=False,
        )
    return True


def _record_side_task_error(exc: Exception) -> None:
    """Fehler einer Nebenaufgabe ins Fehlerprotokoll. Ist die Datenbank selbst weg, darf auch das den
    Worker nicht beenden (die Aufgaben laufen ausserhalb des Durchlauf-try in main())."""
    try:
        with system_session("worker:media") as db:
            record_system_error(db, exc=exc)
    except Exception:  # noqa: BLE001 - Ursache ist bereits geloggt, nächster Versuch beim nächsten Intervall
        _logger.warning("Fehler der Nebenaufgabe konnte nicht protokolliert werden", exc_info=True)


def _report_pair_check_idle() -> None:
    """Warteschlange leer: der Einmal-Job ist erledigt - als Lauf melden, damit /admin/jobs ihn nicht
    als verstummt anzeigt."""
    try:
        started_at = datetime.now(UTC)
        with system_session("worker:media") as db:
            if live_pair_check.pending_count(db):
                return
            live_pair_check.report_finished(db)
        record_job_run(live_pair_check.JOB_NAME, status="success", started_at=started_at, finished_at=datetime.now(UTC), keep_history=False)
    except Exception as exc:  # noqa: BLE001 - nächster Versuch morgen
        _logger.exception("Live-Paar-Prüfung: Abschluss konnte nicht gemeldet werden")
        _record_side_task_error(exc)


_sandbox_missing_reported = False


def _sandbox_ready() -> bool:
    """ffmpeg läuft nur mit Landlock-Eingrenzung (kein Zugriff auf /run/secrets, kein Netz, Review
    M4). Fehlt sie (alter Kernel, Landlock nicht aktiv), verarbeitet der Worker nichts: einmal ins
    Fehlerprotokoll, die Warteschlange meldet sich danach über die Prüfung video_queue."""
    global _sandbox_missing_reported
    if landlock.available():
        return True
    if not _sandbox_missing_reported:
        _sandbox_missing_reported = True
        _logger.error("media-worker: Landlock fehlt - Videos werden nicht verarbeitet")
        with system_session("worker:media") as db:
            record_system_error(db, exc=RuntimeError("media-worker: Landlock-Sandbox nicht verfügbar, Videos werden nicht verarbeitet"))
    return False


def run_once(owner: str) -> bool:
    """Höchstens ein Auftrag; bereinigte Fassungen haben Vorrang (eine Person wartet darauf), dann neue
    Live-Clips (Sekunden), Galerie-Videos, die Bereinigung alter Live-Clips (Bestand) und zuletzt die
    einmalige Nachprüfung alter Live-Photo-Paare (1.12)."""
    if current_effective_state().full_active or not _sandbox_ready():
        return False
    return (
        _run_clean() or _run_live_clip(owner, "transcode") or _run_video(owner) or _run_live_clip(owner, "sanitize")
        or _run_live_pair_check(owner)
    )


def _expire() -> None:
    try:
        with system_session("worker:media") as db:
            removed = processing.expire_clean_cache(db)
        if removed:
            _logger.info("%s bereinigte Fassungen verfallen", removed)
    except Exception as exc:  # noqa: BLE001 - nächster Lauf in einer Stunde
        _logger.exception("Verfall der bereinigten Fassungen fehlgeschlagen")
        _record_side_task_error(exc)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    owner = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    _logger.info("media-worker %s gestartet", owner)
    last_heartbeat = 0.0
    last_expiry = 0.0
    last_pair_report = 0.0
    while not stopping.is_set():
        now = time.monotonic()
        if now - last_heartbeat >= HEARTBEAT_SECONDS:
            _heartbeat()
            last_heartbeat = now
        if now - last_expiry >= EXPIRY_INTERVAL_SECONDS:
            _expire()
            last_expiry = now
        if now - last_pair_report >= PAIR_CHECK_IDLE_REPORT_SECONDS:
            _report_pair_check_idle()
            last_pair_report = now
        try:
            worked = run_once(owner)
        except Exception as exc:  # noqa: BLE001 - z. B. DB nicht erreichbar: weiter versuchen
            _logger.exception("media-worker: Durchlauf fehlgeschlagen")
            try:
                with system_session("worker:media") as db:
                    record_system_error(db, exc=exc)
            except Exception:  # noqa: BLE001
                pass
            worked = False
        if not worked:
            stopping.wait(settings.media_worker_poll_seconds)


if __name__ == "__main__":
    main()
