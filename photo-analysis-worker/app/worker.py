"""Phase 3 worker main loop: polls photo_analysis_job for queued jobs, scores each job's
files for face quality, writes results back to stored_file, marks the job done/failed.
Runs as its own container/process (docker-compose.*.yml), not inside backend's asyncio
event loop, since it needs its own resource limits - see db.py for the connection/query
details and face_quality.py for the actual detection+scoring.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path

from app.db import (
    build_engine,
    claim_next_job,
    fetch_files,
    finish_job,
    full_maintenance_active,
    record_heartbeat,
    record_job_run,
    requeue_count,
    requeue_job,
    write_face_quality_scores_batch,
)
from app import runtime_metrics
from app.db import database_url
from app.objstore_client import InvalidObjectKey, ObjectNotFound, ObjectStore
from app.parser_protocol import ParserUnavailable
from app.face_quality import load_detector, score_face_quality

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
logger = logging.getLogger("photo-analysis-worker")

POLL_INTERVAL_SECONDS = float(os.environ.get("PHOTO_WORKER_POLL_INTERVAL_SECONDS", "10"))
# Pause, nachdem ein Auftrag wegen eines nicht verfügbaren Parser-Dienstes zurückgestellt wurde;
# verdoppelt sich je Zurückstellen (60, 120, 240 s), höchstens 15 min.
PARSER_UNAVAILABLE_PAUSE_SECONDS = float(os.environ.get("PHOTO_WORKER_PARSER_PAUSE_SECONDS", "60"))
_MAX_PAUSE_SECONDS = 900.0
# Höchstens so oft zurückstellen. Danach läuft der Auftrag ein letztes Mal: ein Foto, das der
# Parser-Dienst dann immer noch nicht annimmt, gilt als analysiert ohne Wert («übersprungen», wie
# zu grosse oder abgebrochene Fotos) - kein Fehler-Job, kein endloses Wiederholen, keine blockierte
# Warteschlange (Security-Review 1.15; zurückgestellte Aufträge stehen zudem hinten, db.claim_next_job).
MAX_REQUEUES = 3
MODEL_PATH = os.environ.get("PHOTO_WORKER_MODEL_PATH", "/app/models/face_detection_yunet.onnx")
# Dateien liest der Worker nur über das aktive S3-Speicherprofil (objstore_client.py, nur lesend).


def _env_secret(name: str) -> str:
    value = os.environ.get(name, "")
    path = os.environ.get(f"{name}_FILE")
    if not value and path:
        value = Path(path).read_text(encoding="utf-8").strip()
    return value


def _credentials_key() -> str:
    return _env_secret("STORAGE_CREDENTIALS_KEY")


def _previous_credentials_key() -> str:
    """Übergangsschlüssel während einer Rotation (Register F-05)."""
    return _env_secret("STORAGE_CREDENTIALS_KEY_PREVIOUS")


def build_store(engine) -> ObjectStore:
    return ObjectStore(
        service="photo-worker",
        connect=engine.connect,
        credentials_key=_credentials_key,
        previous_credentials_key=_previous_credentials_key,
    )


def _process_job(engine, detector, job: dict, store: ObjectStore | None = None, *, skip_unavailable: bool = False) -> None:
    """``skip_unavailable``: letzter Versuch nach MAX_REQUEUES - ein Foto, für das der Parser-Dienst
    weiterhin nicht verfügbar ist, wird ohne Wert abgeschlossen statt den Auftrag zurückzustellen."""
    store = store or build_store(engine)
    stored_file_ids = job["stored_file_ids"]
    logger.info("job %s: processing %d files (tenant %s)", job["id"], len(stored_file_ids), job["tenant_id"])
    files = fetch_files(engine, stored_file_ids, tenant_id=job["tenant_id"])
    scored = 0
    # Accumulated and written in one batched UPDATE after the loop instead of one
    # transaction per file (audit fix, 2026-09-17 - see write_face_quality_scores_batch).
    results: list[tuple[int, float | None]] = []
    for file_row in files:
        namespace = file_row.get("namespace") or "main"
        try:
            image_bytes = store.get_bytes(namespace, file_row["storage_path"])
        except (ObjectNotFound, InvalidObjectKey, ValueError) as exc:
            logger.warning("job %s: could not read %s/%s: %s", job["id"], namespace, file_row["storage_path"], exc)
            # Mark it analyzed anyway (no score) - otherwise a file missing from disk gets
            # re-queued and re-attempted by every future off-peak run, forever.
            results.append((file_row["id"], None))
            continue
        # Alle anderen Speicherfehler (S3 nicht erreichbar, Drosselung, Konfiguration) sind
        # vorübergehend (S3-011): der Job scheitert ohne Score-Updates, die Dateien bleiben
        # unanalysiert und werden beim nächsten Lauf erneut eingeplant.
        try:
            score = score_face_quality(detector, image_bytes)
        except ParserUnavailable:
            if not skip_unavailable:
                raise
            logger.warning("job %s: Datei %s übersprungen (Parser-Dienst auch nach %d Zurückstellungen nicht verfügbar)", job["id"], file_row["id"], MAX_REQUEUES)
            results.append((file_row["id"], None))
            continue
        results.append((file_row["id"], score))
        scored += 1
    write_face_quality_scores_batch(engine, results, tenant_id=job["tenant_id"])
    logger.info("job %s: scored %d/%d files", job["id"], scored, len(files))
    finish_job(engine, job["id"], status="done")


def _report(fn, *args, **kwargs) -> None:
    """Meldungen an /admin/jobs (Heartbeat, Läufe) sind best effort: scheitern sie, soll die
    Analyse trotzdem weiterlaufen. Dieser Container hat keinen Zugriff auf system_error_log -
    ein dauerhaft fehlendes Lebenszeichen fällt dort stattdessen als überfälliger Worker auf.
    Fehlgeschlagene Aufträge überträgt das Backend ins Fehlerprotokoll
    (FileService.report_failed_analysis_jobs, Job photo_analysis_auto_queue)."""
    try:
        fn(*args, **kwargs)
    except Exception:
        logger.warning("job status report failed", exc_info=True)


def _fail_job(engine, job: dict, exc: BaseException, started_at) -> None:
    # «Fehlerart: Text» - das Backend liest daraus nur die Fehlerart (vor dem ersten
    # Doppelpunkt) fürs Fehlerprotokoll, nie den Text (kann Speicherpfade enthalten).
    error = f"{type(exc).__name__}: {exc}"[:4000]
    finish_job(engine, job["id"], status="failed", error=error)
    _report(record_job_run, engine, status="failure", started_at=started_at, error=error)


def _run_job(engine, detector, job: dict, store: ObjectStore) -> None:
    """Einen übernommenen Auftrag ausführen und abschliessen (done/failed bzw. zurückgestellt)."""
    started_at = datetime.now(timezone.utc)
    requeues = requeue_count(job.get("error"))
    try:
        _process_job(engine, detector, job, store, skip_unavailable=requeues >= MAX_REQUEUES)
    except ParserUnavailable:
        # Parser-Dienst ausgelastet oder im Neustart, auch nach den Wiederholungen in
        # face_quality.decode_upright_bgr: kein Fehler des Auftrags - zurück in die Warteschlange.
        logger.warning("job %s: Parser-Dienst nicht verfügbar, Auftrag zurückgestellt (%d)", job["id"], requeues + 1)
        _report(requeue_job, engine, job["id"], count=requeues + 1)
        time.sleep(min(_MAX_PAUSE_SECONDS, PARSER_UNAVAILABLE_PAUSE_SECONDS * 2**requeues))
    except Exception as exc:
        # A single malformed job (bad file on disk, unexpected DB state, ...) must
        # never crash the loop - mark it failed and keep polling for the next one.
        logger.exception("job %s failed", job["id"])
        _fail_job(engine, job, exc, started_at)
    else:
        _report(record_job_run, engine, status="success", started_at=started_at)


def run() -> None:
    engine = build_engine()
    detector = load_detector(MODEL_PATH)
    logger.info("photo-analysis-worker started, polling every %ss", POLL_INTERVAL_SECONDS)
    store = build_store(engine)
    reporter = runtime_metrics.RuntimeReporter(database_url(), "photo-analysis-worker")
    last_metrics = 0.0
    while True:
        _report(record_heartbeat, engine)
        if time.monotonic() - last_metrics >= runtime_metrics.REPORT_SECONDS:
            runtime_metrics.report_sync(reporter, engine)
            last_metrics = time.monotonic()
        try:
            paused = full_maintenance_active(engine)
        except Exception:
            logger.warning("Wartungszustand nicht lesbar - Worker wartet vorsichtshalber", exc_info=True)
            paused = True
        if paused:
            time.sleep(POLL_INTERVAL_SECONDS)
            continue
        job = claim_next_job(engine)
        if job is None:
            time.sleep(POLL_INTERVAL_SECONDS)
            continue
        _run_job(engine, detector, job, store)

if __name__ == "__main__":
    run()
