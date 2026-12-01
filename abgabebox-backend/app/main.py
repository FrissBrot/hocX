import asyncio
import logging
import threading
import traceback as traceback_module
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import create_engine, text
from sqlalchemy.exc import TimeoutError as SQLAlchemyTimeoutError
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from app.captcha import captcha_configured, captcha_partially_configured
from app.config import is_dev_or_test_environment, settings
from app import runtime_metrics
from app.db import SessionLocal, engine
from app.public_errors import PublicError
from app.repository import insert_error_log, redact_path, upload_path_referenced
from app.routes import public, verify
from app.objstore_client import StorageWriteFenced
from app.storage import cleanup_stale_quarantine_files

_logger = logging.getLogger(__name__)

Path(settings.storage_root).mkdir(parents=True, exist_ok=True)  # nur beim Dateisystem-Backend genutzt

# Loud, once-at-startup version of captcha.captcha_enabled()'s per-request warning (audit
# finding, 2026-08-25) - a partial FriendlyCaptcha config (exactly one of sitekey/api_key
# set) is a real misconfiguration that previously disabled bot verification silently with no
# signal anywhere. This surfaces it immediately in the deploy/startup logs instead of only
# lazily on the first upload attempt.
if captcha_partially_configured():
    _logger.warning(
        "STARTUP: FriendlyCaptcha ist nur teilweise konfiguriert (FRIENDLY_CAPTCHA_SITEKEY "
        "oder FRIENDLY_CAPTCHA_API_KEY fehlt). Bot-Verifikation ist aktiv, schlaegt aber bis "
        "zur vollstaendigen Konfiguration fehl - Uploads werden abgelehnt."
    )

# Loud, once-at-startup counterpart for the "entirely unconfigured" case (audit finding,
# 2026-08-27): captcha.py's _skip_captcha_when_unconfigured() now only skips verification on a
# stack explicitly marked dev/test (ABGABEBOX_ENVIRONMENT) - everywhere else, no FriendlyCaptcha
# keys at all now means every upload is rejected (fail closed), not silently allowed through.
# That is a much bigger operational change than the partial-config case above (ALL uploads fail,
# not just some), so it gets the same immediate startup visibility rather than only surfacing
# lazily on the first upload attempt.
if not captcha_configured() and not is_dev_or_test_environment():
    _logger.warning(
        "STARTUP: Kein FriendlyCaptcha konfiguriert (FRIENDLY_CAPTCHA_SITEKEY und "
        "FRIENDLY_CAPTCHA_API_KEY fehlen beide) und ABGABEBOX_ENVIRONMENT=%r gilt nicht als "
        "dev/test. Alle Uploads werden abgelehnt (fail closed), bis FriendlyCaptcha konfiguriert "
        "ist oder ABGABEBOX_ENVIRONMENT auf 'development'/'test' gesetzt wird.",
        settings.environment,
    )


def _record_background_error(exc: Exception) -> None:
    """Same as _record_error below, but for code with no Request to pull a method/path from -
    background loops run entirely outside the HTTP request/response cycle the global exception
    handlers watch, so without this the error would only ever reach the container logs, never
    system_error_log/the admin panel."""
    db = SessionLocal()
    try:
        insert_error_log(
            db,
            tenant_id=None,
            request_method=None,
            request_path=None,
            status_code=None,
            error_type=type(exc).__name__,
            error_message=str(exc),
            traceback="".join(traceback_module.format_exception(type(exc), exc, exc.__traceback__)),
        )
    except Exception:
        db.rollback()
    finally:
        db.close()


# Muss in backend/app/core/background_loops.py (EXTERNAL_LOCK_IDS) eingetragen bleiben: beide
# Dienste teilen sich dieselbe Datenbank und damit denselben Advisory-Lock-Raum. Bis 2026-10-11
# stand hier 202600007 - dieselbe ID wie export_cleanup im Backend, sodass sich die beiden Loops
# gegenseitig Ticks weggenommen haben.
QUARANTINE_CLEANUP_LOCK_ID = 202600016
# Jobname in backend/app/core/job_registry.py (Übersicht unter /admin/jobs).
QUARANTINE_CLEANUP_JOB_NAME = "abgabebox_quarantine_cleanup"


def _record_job_run(*, status: str, started_at: datetime, error: str | None = None) -> None:
    """Meldet einen Lauf an system_job_status über die SECURITY-DEFINER-Funktion record_job_run
    (Migration 0105) - die Rolle hocx_abgabebox hat kein DML auf die Tabelle, nur EXECUTE.
    Best effort: ein Fehler hier darf den Loop nicht stoppen, landet aber in system_error_log."""
    try:
        with engine.begin() as conn:
            conn.execute(
                text("SELECT record_job_run(:job_name, :status, :started_at, NOW(), :error, TRUE)"),
                {"job_name": QUARANTINE_CLEANUP_JOB_NAME, "status": status, "started_at": started_at, "error": error},
            )
    except Exception as exc:
        _logger.exception("Lauf von %s konnte nicht protokolliert werden", QUARANTINE_CLEANUP_JOB_NAME)
        _record_background_error(exc)


def _quarantine_cleanup_tick(max_age_seconds: int) -> tuple[str, datetime, str | None] | None:
    """Ein Lauf inklusive Lock-Verbindung, im Threadpool (Concurrency-Audit CONC-001: vorher lief
    der Checkout synchron im Event-Loop). Die Lock-Verbindung ist während des Laufs untätig in
    der Transaktion - ohne Aufheben des Idle-Timeouts der Rolle gäbe PostgreSQL den Lock bei
    einem langen Lauf frei (CONC-006)."""
    with engine.begin() as conn:
        conn.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))
        acquired = conn.execute(text("SELECT pg_try_advisory_xact_lock(:lock_id)"), {"lock_id": QUARANTINE_CLEANUP_LOCK_ID}).scalar()
        if not acquired:
            return None
        started_at = datetime.now(timezone.utc)
        try:
            with SessionLocal() as db:
                cleanup_stale_quarantine_files(db, max_age_seconds, is_referenced=lambda path: upload_path_referenced(db, path))
            # Staging-Verzeichnisse abgebrochener Uploads (Worker mitten im Upload beendet), älter als 2 h
            public.cleanup_stale_staging()
        except Exception as exc:
            _logger.exception("Quarantäne-Cleanup fehlgeschlagen; beim nächsten Durchlauf erneut versuchen")
            _record_background_error(exc)
            return ("failure", started_at, f"{type(exc).__name__}: {exc}"[:4000])
        return ("success", started_at, None)


async def quarantine_cleanup_loop() -> None:
    """Entfernt alte verwaiste Quarantänedateien; registrierte Uploads bleiben erhalten."""
    interval_seconds = settings.quarantine_cleanup_interval_minutes * 60
    max_age_seconds = max(24 * 60 * 60, settings.quarantine_max_age_minutes * 60)
    while True:
        outcome = None
        try:
            outcome = await asyncio.to_thread(_quarantine_cleanup_tick, max_age_seconds)
        except Exception as exc:
            # Lock-Verbindung nicht zu bekommen (DB weg): Tick zählt als gescheitert, der Loop lebt weiter.
            _logger.exception("Quarantäne-Cleanup: Tick ausserhalb der Aufgabe fehlgeschlagen")
            await asyncio.to_thread(_record_background_error, exc)
            outcome = ("failure", datetime.now(timezone.utc), f"{type(exc).__name__}: {exc}"[:4000])
        if outcome is not None:
            status, started_at, error = outcome
            await asyncio.to_thread(_record_job_run, status=status, started_at=started_at, error=error)
        await asyncio.sleep(interval_seconds)


@asynccontextmanager
async def lifespan(_: FastAPI):
    cleanup_task = asyncio.create_task(quarantine_cleanup_loop())
    # Laufzeitkennzahlen für /admin/system (Concurrency-Audit Paket 0, app/runtime_metrics.py).
    runtime_metrics_task = asyncio.create_task(
        runtime_metrics.run_monitor(runtime_metrics.RuntimeReporter(settings.database_url, "abgabebox-backend"), engine)
    )
    yield
    runtime_metrics_task.cancel()
    cleanup_task.cancel()


app = FastAPI(title=settings.app_name, version="1.2.0", lifespan=lifespan)

import tempfile
from pathlib import Path

from starlette.requests import HTTPConnection

from app.client_source import rate_limit_source
from app.upload_admission import UploadAdmissionMiddleware
from app.upload_registry import UploadRegistry
app.add_middleware(
    UploadAdmissionMiddleware,
    path="/api/public/",
    path_suffix="/upload",
    max_bytes=public.MAX_UPLOAD_BODY_BYTES,
    # Multipart-Datei und Staging-Kopie (routes/public.py::_stage_upload) liegen kurz gleichzeitig vor
    staging_copies=2,
    # Mindestens 1 GiB bleibt auf der Platte frei (Host: auch Datenbank und Logs), Security-Review 1.10
    disk_reserve_bytes=1024**3,
    idle_timeout_seconds=120,
    # Security-Review 1.10 (Abgabebox-Schutz): Link und Captcha-Sitzung vor Platz und Body, Plätze
    # je Absender und Platzreserve über alle Worker (geteiltes /tmp-Volume), Gesamtfrist + Mindestrate
    precheck=public.admission_precheck,
    registry=UploadRegistry(
        Path(tempfile.gettempdir()) / "abgabebox-upload-registry",
        # Rückfallebene, falls /proc nicht lesbar ist: länger als Warten + Empfang + Verarbeitung
        max_age_seconds=settings.upload_slot_wait_seconds + settings.upload_max_seconds + 3600,
    ),
    slots_per_source=settings.upload_slots_per_source,
    slots_per_link=settings.upload_slots_per_link,
    max_receiving=settings.upload_max_receiving,
    link_of=public.upload_link_token,
    source_of=lambda scope: rate_limit_source(HTTPConnection(scope)),
    max_seconds=settings.upload_max_seconds,
    min_bytes_per_second=settings.upload_min_bytes_per_second,
)

from app.maintenance import MaintenanceMiddleware, current_state, retry_after
# Aussen vor der Upload-Annahme: während einer Wartung wird ein Upload sofort abgewiesen.
app.add_middleware(MaintenanceMiddleware)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[settings.cors_allow_origin],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["*"],
)


# Concurrency-Audit CONC-001: Fehlerprotokoll nie im Event-Loop und nie aus dem Request-Pool -
# bei erschöpftem Pool häufen sich gerade die Fehler. Eigene ungepoolte Verbindung mit kurzem
# Connect-Timeout, höchstens vier Einträge gleichzeitig, der Rest nur ins Log.
_ERROR_LOG_SLOTS = threading.BoundedSemaphore(4)
_error_engine = create_engine(
    settings.database_url, poolclass=NullPool, hide_parameters=True,
    connect_args={"connect_timeout": 3, "application_name": "hocx-abgabebox-backend-errorlog"},
)


def _record_error(request: Request, exc: Exception, status_code: int) -> None:
    """Never raises - a failure to log an error must not mask the original error.
    No tenant/actor here: this is the public, unauthenticated Abgabebox - unlike the main
    backend there's no session cookie to resolve a tenant/user from at this generic level."""
    try:
        db = Session(bind=_error_engine, autoflush=False, future=True)
    except Exception:
        _logger.exception("Fehlerprotokoll-Verbindung nicht verfügbar")
        return
    try:
        insert_error_log(
            db,
            tenant_id=None,
            request_method=request.method,
            request_path=request.url.path,
            status_code=status_code,
            error_type=type(exc).__name__,
            error_message=str(exc),
            traceback="".join(traceback_module.format_exception(type(exc), exc, exc.__traceback__)),
        )
    except Exception:
        db.rollback()
    finally:
        db.close()


async def _record_error_off_loop(request: Request, exc: Exception, status_code: int) -> None:
    if not _ERROR_LOG_SLOTS.acquire(blocking=False):
        # Ohne Fehlertext: der kann Personendaten enthalten (Datenschutz-Audit PRIV-002); er steht
        # nur redigiert im Fehlerprotokoll, das hier gerade überlastet ist.
        _logger.error("Fehlerprotokoll überlastet, nur im Log: %s %s -> %s", request.method, redact_path(request.url.path), type(exc).__name__)
        return
    try:
        await asyncio.to_thread(_record_error, request, exc, status_code)
    finally:
        _ERROR_LOG_SLOTS.release()


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Safety net for anything a route didn't already catch - guarantees no raw error text
    ever reaches a public, unauthenticated response."""
    await _record_error_off_loop(request, exc, 500)
    return JSONResponse(status_code=500, content={"detail": "Ein interner Fehler ist aufgetreten."})


def _db_busy_response() -> JSONResponse:
    """Pool erschöpft (Concurrency-Audit CONC-010): Last, kein Programmfehler."""
    runtime_metrics.count("pool_timeouts")
    return JSONResponse(
        status_code=503,
        content={"detail": "Die Abgabebox ist gerade ausgelastet. Bitte gleich erneut versuchen.", "code": "db_busy"},
        headers={"Retry-After": "5", "Cache-Control": "no-store"},
    )


@app.exception_handler(RequestValidationError)
async def request_validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """422 ohne die Eingabe (``input``/``ctx``) wie im Backend (backend/app/core/validation_errors.py):
    nur Typ, Ort und Meldung je Fehler; ein tief verschachtelter Wert ergibt 422 statt 500."""
    try:
        detail = [
            {"type": str(error.get("type", "")), "loc": [p if isinstance(p, (int, str)) else str(p) for p in (error.get("loc") or ())],
             "msg": str(error.get("msg", ""))}
            for error in exc.errors()
        ]
    except RecursionError:
        detail = [{"type": "json_too_deep", "loc": ["body"], "msg": "JSON is nested too deeply"}]
    return JSONResponse(status_code=422, content={"detail": detail})


@app.exception_handler(SQLAlchemyTimeoutError)
async def db_pool_timeout_handler(request: Request, exc: SQLAlchemyTimeoutError) -> JSONResponse:
    return _db_busy_response()


@app.exception_handler(HTTPException)
async def logged_http_exception_handler(request: Request, exc: HTTPException):
    """Routes here already convert unexpected errors to a curated HTTPException (`from exc`) -
    this records the original chained cause without changing the response, same convention
    as the main backend's handler."""
    if isinstance(exc.__cause__, SQLAlchemyTimeoutError):
        return _db_busy_response()
    if exc.status_code >= 400 and exc.__cause__ is not None:
        await _record_error_off_loop(request, exc.__cause__, exc.status_code)
    if isinstance(exc, PublicError):
        # Stabiler Code + Platzhalterwerte, damit die Oberfläche die Meldung übersetzen kann.
        return JSONResponse(status_code=exc.status_code, content=exc.body(), headers=exc.headers)
    return await http_exception_handler(request, exc)


@app.get("/api/health")
def health() -> dict[str, str]:
    """Liveness probe for the Compose healthcheck - same shape as the main backend's
    /api/health. Doesn't touch the DB: this service has no other unauthenticated,
    dependency-free route a healthcheck could use instead."""
    return {"status": "ok", "service": settings.app_name}


app.include_router(verify.router, prefix="/api", tags=["verify"])


@app.get("/api/public/maintenance-status")
def maintenance_status() -> JSONResponse:
    """Minimaler Status für die Abgabebox-Seite: gesperrt ja/nein, Art (Update/Wartung), beim
    Update die öffentlichen Versionen und der Beginn, voraussichtliches Ende."""
    state = current_state()
    update = state.full_active and state.update_active
    return JSONResponse(
        {"active": state.full_active, "uploads_blocked": state.full_active or state.writes_blocked or state.uploads_blocked,
         "kind": ("update" if update else "maintenance") if (state.full_active or state.writes_blocked or state.uploads_blocked) else None,
         "from_version": state.from_version if update else None,
         "to_version": state.to_version if update else None,
         "started_at": state.started_at.isoformat() if update and state.started_at else None,
         "estimated_end_at": state.estimated_end_at.isoformat() if state.estimated_end_at else None},
        headers={"Cache-Control": "no-store, max-age=0"},
    )


@app.exception_handler(StorageWriteFenced)
async def storage_write_fenced_handler(request: Request, exc: StorageWriteFenced) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": "Hochladen ist gerade kurz gesperrt. Bitte in Kürze erneut versuchen.", "code": "storage_write_fenced"},
                        headers={"Retry-After": str(exc.retry_after_seconds), "Cache-Control": "no-store"})


app.include_router(public.router, prefix="/api", tags=["public"])
