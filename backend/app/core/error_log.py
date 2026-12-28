"""Persists backend errors for the platform-admin panel's error log (system_error_log).

Two call sites:
- Explicit: route handlers that already catch a specific exception (SQLAlchemyError etc.)
  and convert it to a curated HTTPException call `record_system_error` themselves, with the
  tenant/actor they already know from their own request context.
- Implicit safety net: the global exception handlers in main.py catch anything a route
  didn't handle itself, do a best-effort extraction of tenant/actor from the session
  cookie, and call `record_system_error` before returning a generic response.

Recording a system error must never itself raise - a bug in the logging path can't be
allowed to replace or mask the original error being handled.
"""

from __future__ import annotations

import logging
import re
import secrets
import traceback as traceback_module

from fastapi import Request
from sqlalchemy.orm import Session

from app.models import AppUser, PlatformAdmin, SystemErrorLog

logger = logging.getLogger(__name__)

_MAX_MESSAGE_LENGTH = 4000
_MAX_TRACEBACK_LENGTH = 20000

# Personendaten aus Fehlertexten entfernen (Datenschutz-Audit PRIV-002). Die Engines laufen mit
# hide_parameters=True; das hier fängt ab, was trotzdem im Text steht: Postgres-Details bei
# Constraint-Verletzungen, E-Mail-Adressen in eigenen Meldungen, Parameterblöcke fremder Engines.
_REDACTIONS = (
    # DETAIL:  Key (email)=(max@example.ch) already exists.  /  Failing row contains (...)
    (re.compile(r"(Key \([^)]*\)=\().*?(\) (?:already exists|is not present|is still referenced|conflicts))"), r"\1<redacted>\2"),
    (re.compile(r"(Failing row contains \().*(\)\.?)$", re.M), r"\1<redacted>\2"),
    (re.compile(r"\[parameters: .*?\](?=\n|$)", re.S | re.M), "[parameters: <redacted>]"),
    # Lokaler Teil höchstens 64 Zeichen (RFC 5321): unbegrenzt war die Suche quadratisch (ReDoS bei langen Fehlertexten)
    (re.compile(r"[\w.+-]{1,64}@[\w-]+(?:\.[\w-]+)+"), "<email>"),
)


def _without_nul(text: str) -> str:
    """Postgres-Textfelder können kein NUL enthalten (psycopg: DataError). Pfad (dekodiert, %00)
    und Fehlertexte können eines tragen - der Eintrag scheiterte sonst still und der Fehler fehlte
    ganz im Fehlerprotokoll (wie Abgabebox, repository._without_nul)."""
    return text.replace("\x00", "\\x00")


def redact(text: str) -> str:
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return _without_nul(text)


# Öffentliche Routen, deren Pfad selbst das Zugangsgeheimnis trägt (Kalender-Abo, Freigabe-Link;
# Kalender-Apps können keine Header senden). Der Pfad landet sonst samt Token im Fehlerprotokoll
# bzw. im Log - wer es liest, könnte den Feed/die Freigabe danach selbst abrufen (SECURITY-RULES 5.1).
_PATH_SECRETS = (
    (re.compile(r"^/api/public/calendar/[^/]+?(\.ics)?$"), r"/api/public/calendar/<token>\1"),
    (re.compile(r"^/api/public/share/[^/]+"), "/api/public/share/<token>"),
    # Kurzlebiger Download-Handle des Apple-Profils (services/caldav/profile_download.py)
    (re.compile(r"^/api/public/caldav-profile/d/[^/]+"), "/api/public/caldav-profile/d/<id>"),
    # Claude-Connector 1.11: einmaliger Download-Link einer Originaldatei (claude_access/downloads.py)
    (re.compile(r"^/download/[^/]+"), "/download/<token>"),
)


def redact_path(path: str | None) -> str | None:
    if path is None:
        return None
    for pattern, replacement in _PATH_SECRETS:
        path = pattern.sub(replacement, path, count=1)
    return _without_nul(path)


def record_system_error(
    db: Session,
    *,
    exc: Exception,
    request: Request | None = None,
    tenant_id: int | None = None,
    actor_user_id: int | None = None,
    actor_admin_id: int | None = None,
    status_code: int | None = None,
    source: str = "backend",
) -> str:
    """Akteure nur als ID (PRIV-002): die Admin-Ansicht löst die E-Mail beim Lesen auf, nach dem
    Löschen des Kontos bleibt nichts zurück.

    Liefert eine kurze Fehler-ID (X-02): sie steht dem Eintrag als Präfix voran und wird dem Client
    in der neutralen Fehlerantwort genannt. So lässt sich eine Meldung ohne interne Einzelheiten
    (Stacktrace, SQL, Pfade) mit dem vollständigen Protokolleintrag verbinden, ohne die
    fortlaufende ``id`` (Zahl der Fehler) preiszugeben."""
    # Datenbankfehler 42501 (RLS-/Rechteverletzung) zusätzlich als Sicherheitsereignis (1.9.1, D-01)
    from app.auth_security.access_watch import note_privilege_error

    note_privilege_error(exc, tenant_id=tenant_id, user_id=actor_user_id)
    reference = secrets.token_hex(4)
    try:
        entry = SystemErrorLog(
            source=source,
            tenant_id=tenant_id,
            actor_user_id=actor_user_id,
            actor_admin_id=actor_admin_id,
            request_method=request.method if request is not None else None,
            request_path=redact_path(request.url.path) if request is not None else None,
            status_code=status_code,
            error_type=type(exc).__name__,
            error_message=f"[{reference}] {redact(str(exc))}"[:_MAX_MESSAGE_LENGTH],
            traceback=redact("".join(traceback_module.format_exception(type(exc), exc, exc.__traceback__)))[:_MAX_TRACEBACK_LENGTH],
        )
        db.add(entry)
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("Failed to persist system_error_log entry [%s] (original error: %s: %s)", reference, type(exc).__name__, redact(str(exc)))
    return reference


def best_effort_actor_from_request(db: Session, request: Request) -> tuple[int | None, int | None, int | None]:
    """Used only by the global safety-net handlers, where no route dependency has already
    resolved the current user/admin. Returns (tenant_id, actor_user_id, actor_admin_id),
    best-effort - a missing/invalid/expired cookie just yields Nones, never raises. Der Mandant
    kommt aus dem Konto: Sessions tragen seit der Einzelmandanten-Umstellung kein tenant_id mehr."""
    from app.core.admin_security import parse_admin_session_token
    from app.core.config import settings
    from app.core.security import parse_session_token

    try:
        admin_token = request.cookies.get(settings.admin_session_cookie)
        admin_data = parse_admin_session_token(admin_token)
        if admin_data is not None:
            admin = db.get(PlatformAdmin, int(admin_data["admin_id"]))
            return None, None, (admin.id if admin is not None else None)

        from app.core.security import session_token_from_cookies

        user_token = session_token_from_cookies(request.cookies)
        user_data = parse_session_token(user_token)
        if user_data is not None:
            user = db.get(AppUser, int(user_data["user_id"]))
            if user is not None:
                return user.tenant_id, user.id, None
    except Exception:
        logger.exception("best_effort_actor_from_request failed")
    return None, None, None


# --- Globale Handler (main.py): nie im Event-Loop, nie aus dem Request-Pool -----------------
# Concurrency-Audit CONC-001: die Handler öffneten SessionLocal() synchron im Event-Loop. Bei
# erschöpftem Pool (genau dann häufen sich 500er) stand dadurch der ganze Worker bis zum
# Pool-Timeout. Jetzt: eigene ungepoolte Verbindung mit kurzem Connect-Timeout im Threadpool,
# höchstens _ERROR_LOG_SLOTS Einträge gleichzeitig - bei einer Fehlerlawine wird der Rest nur ins
# Log geschrieben statt die Datenbank zusätzlich zu belasten.
import threading  # noqa: E402

_ERROR_LOG_SLOTS = threading.BoundedSemaphore(4)
_error_engine = None
_error_engine_lock = threading.Lock()


def _error_log_session() -> Session:
    global _error_engine
    from sqlalchemy import create_engine
    from sqlalchemy.pool import NullPool

    from app.core.config import settings

    with _error_engine_lock:
        if _error_engine is None:
            _error_engine = create_engine(
                settings.app_database_url or settings.database_url,
                poolclass=NullPool,
                hide_parameters=True,
                connect_args={"connect_timeout": 3, "application_name": f"hocx-{settings.process_kind}-errorlog"},
            )
    return Session(bind=_error_engine, autoflush=False, future=True)


def _record_request_error_sync(request: Request, exc: Exception, status_code: int) -> str | None:
    try:
        db = _error_log_session()
    except Exception:
        logger.exception("Fehlerprotokoll-Verbindung nicht verfügbar (original error: %s: %s)", type(exc).__name__, redact(str(exc)))
        return None
    try:
        # Eigene Session ohne Anfrage-Kontext: Akteur (Konto/Admin aus dem signierten Token) und
        # Fehlerprotokoll sind ein Systempfad - ohne Kontext sähe sie seit 1.14 nichts (RLS fail-closed)
        from app.core.tenant_scope import bind_system_scope

        bind_system_scope(db, "error_log:request")
        tenant_id, actor_user_id, actor_admin_id = best_effort_actor_from_request(db, request)
        return record_system_error(db, exc=exc, request=request, tenant_id=tenant_id, actor_user_id=actor_user_id, actor_admin_id=actor_admin_id, status_code=status_code)
    finally:
        db.close()


async def record_request_error(request: Request, exc: Exception, status_code: int) -> str | None:
    """Für die globalen async Exception-Handler. Wirft nie. Liefert die Fehler-ID (X-02) für die
    neutrale Antwort, oder None, wenn das Protokoll überlastet/nicht erreichbar war."""
    from starlette.concurrency import run_in_threadpool

    from app.auth_security.access_watch import PRIVILEGE_SQLSTATE, note_privilege_error, sqlstates_of

    if PRIVILEGE_SQLSTATE in sqlstates_of(exc):
        # 42501 auch bei überlastetem Fehlerprotokoll melden (Security-Review N5); gedrosselt
        try:
            await run_in_threadpool(note_privilege_error, exc)
        except Exception:
            logger.exception("42501-Erkennung fehlgeschlagen")
    if not _ERROR_LOG_SLOTS.acquire(blocking=False):
        logger.error("Fehlerprotokoll überlastet, Eintrag nur im Log: %s %s -> %s: %s", request.method, redact_path(request.url.path), type(exc).__name__, redact(str(exc)))
        return None
    try:
        return await run_in_threadpool(_record_request_error_sync, request, exc, status_code)
    except Exception:
        logger.exception("Fehlerprotokoll fehlgeschlagen")
        return None
    finally:
        _ERROR_LOG_SLOTS.release()
