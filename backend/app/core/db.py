from collections.abc import Callable, Iterator
from contextlib import contextmanager
import logging
from typing import TypeVar

from fastapi import Depends
from starlette.requests import HTTPConnection
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core import tenant_scope  # registriert den RLS-Hook (after_begin) für alle Sessions
from app.core import rls_unscoped_monitor
from app.core import trash_scope  # noqa: F401  blendet Papierkorb-Dateien aus jeder ORM-Abfrage aus
from app.core import access_epoch  # noqa: F401  Zugriffsstand für offene Live-Verbindungen (K3-O1)
from app.core.config import settings

# application_name: in pg_stat_activity lassen sich Backend, job-worker, document-worker usw.
# auseinanderhalten (alle nutzen dieselbe Rolle hocx_app).
#
# plan_cache_mode=force_custom_plan: psycopg bereitet eine Abfrage nach 5 Ausführungen auf derselben
# Verbindung serverseitig vor (prepare_threshold), und Postgres wechselt danach auf einen generischen
# Plan, sobald dieser nicht teurer geschätzt wird als die bisherigen. Der generische Plan kennt den
# Mandanten nicht und schätzt mit dem Durchschnitt über alle Mandanten - nach Suchen in kleinen
# Mandanten plante er die Fotosuche eines Mandanten mit 10 000 Fotos als Nested Loop, der die ganze
# Dateiübersicht je Treffer neu las (über 200 s statt 0.2 s). Mit eigenem Plan je Ausführung bleibt
# das Vorbereiten (Parsen) gespart, geplant wird immer mit den echten Werten.
#
# jit=off (1.17, TTFB): die Sichtbarkeitsbedingungen (Klassifizierung K5, korrelierte EXISTS, RLS)
# heben die geschätzten Kosten vieler kurzer Abfragen über jit_above_cost; PostgreSQL übersetzte sie
# dann bei jedem Aufruf neu (gemessen 190 ms JIT bei 45 ms Laufzeit in der Übersicht). hocX stellt nur
# kleine, mandantengebundene Ausschnitte zusammen - JIT lohnt dort nie. Gilt für jede Verbindung dieses
# Engines: Backend, job-/document-/backup-worker, Connector und Assistent (SET ROLE auf derselben
# Verbindung, tool_db_role) - ohne Migration und ohne ALTER ROLE (RUNBOOK Abschnitt 17).
APP_CONNECTION_OPTIONS = "-c plan_cache_mode=force_custom_plan -c jit=off"
engine = create_engine(
    settings.app_database_url or settings.database_url,
    future=True,
    pool_pre_ping=True,
    hide_parameters=True,
    pool_size=settings.db_pool_size,
    max_overflow=settings.db_max_overflow,
    pool_timeout=settings.db_pool_timeout_seconds,
    connect_args={
        "application_name": f"hocx-{settings.process_kind}",
        "options": APP_CONNECTION_OPTIONS,
    },
)
# Messphase M15: Abfragen ohne Mandanten-/Systemkontext zählen (app/core/rls_unscoped_monitor.py)
rls_unscoped_monitor.install(engine)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)

# Plattform-Konsole (1.20, RBAC Phase 1 RB4, Register A-10): eigene Login-Rolle hocx_platform_admin mit
# eigenem, kleinem Pool. Nur /api/admin/* (get_db nach Pfad), admin_cli und der Start-Admin nutzen ihn;
# hocx_app darf die Admin-Konten (Passwort-Hash), Rollen und Vier-Augen-Anträge nicht ändern
# (Migration 3080). Ohne PLATFORM_ADMIN_DATABASE_URL: in der Produktion bricht der Start des Backends ab
# (db_role_guard.validate_startup); sonst (Quellcode-Instanz, ältere .env, CLIs im Dienst migrate) die
# Owner-URL mit Warnung - Tests/CI laufen ohnehin mit der Owner-URL.
ADMIN_PATH_PREFIX = "/api/admin"
_admin_url = settings.platform_admin_database_url.strip()
# Owner-Rückfall nur in der Entwicklung (Security-Review RB4): sonst bliebe die Konsole bei hocx_app
# (Schreiben auf Admin-Konten scheitert sichtbar) statt still mit Superuser-Rechten zu laufen.
if not _admin_url and settings.app_database_url.strip() and settings.environment.strip().lower() == "development":
    logging.getLogger(__name__).warning(
        "PLATFORM_ADMIN_DATABASE_URL fehlt: die Plattform-Konsole nutzt die Owner-URL (nur ausserhalb der Produktion). "
        "scripts/deploy.sh bzw. .env ergänzen (Migration 3080)."
    )
    _admin_url = settings.database_url
if _admin_url and _admin_url != (settings.app_database_url or settings.database_url):
    admin_engine = create_engine(
        _admin_url,
        future=True,
        pool_pre_ping=True,
        hide_parameters=True,
        pool_size=max(2, settings.db_pool_size // 4),
        max_overflow=max(2, settings.db_max_overflow // 4),
        pool_timeout=settings.db_pool_timeout_seconds,
        connect_args={"application_name": f"hocx-{settings.process_kind}-admin", "options": APP_CONNECTION_OPTIONS},
    )
    rls_unscoped_monitor.install(admin_engine)
else:
    admin_engine = engine
AdminSessionLocal = sessionmaker(bind=admin_engine, autoflush=False, autocommit=False, future=True)


def is_admin_path(path: str) -> bool:
    return path == ADMIN_PATH_PREFIX or path.startswith(ADMIN_PATH_PREFIX + "/")


def get_db(connection: HTTPConnection):
    """Session der Anfrage: Plattform-Konsole (/api/admin/*) über den eigenen Pool, sonst hocx_app."""
    db = AdminSessionLocal() if is_admin_path(connection.url.path) else SessionLocal()
    try:
        yield db
    finally:
        db.close()


@contextmanager
def admin_system_session(reason: str) -> Iterator[Session]:
    """Systempfad der Plattform-Konsole ausserhalb einer Anfrage (Start-Admin, admin_cli)."""
    db = AdminSessionLocal()
    try:
        tenant_scope.bind_system_scope(db, reason)
        yield db
    finally:
        db.close()


@contextmanager
def system_session(reason: str) -> Iterator[Session]:
    """Eigene Session eines Systempfads (Job, Worker, Start, Protokollschreiber) mit ausdrücklichem
    Systemkontext (M8, app/core/tenant_scope.py). Statt `with SessionLocal() as db:` überall dort,
    wo bewusst mandantenübergreifend gearbeitet wird; Abschnitte für einen Mandanten binden darin
    mit `tenant_scope(db, tenant_id)`."""
    db = SessionLocal()
    try:
        tenant_scope.bind_system_scope(db, reason)
        yield db
    finally:
        db.close()


def system_scope_dependency(reason: str) -> Callable[[Session], None]:
    """Router-Abhängigkeit: die Anfrage-Session (get_db, je Anfrage einmal) arbeitet im
    Systemkontext `reason` - für Anmeldung und Plattform-Admin, die vor bzw. ohne Mandant arbeiten.
    Bindet eine spätere Abhängigkeit (get_optional_current_user) den Mandanten, geht dieser vor."""
    tenant_scope.check_reason(reason)

    def dependency(db: Session = Depends(get_db)) -> None:
        tenant_scope.bind_system_scope(db, reason)

    return dependency


T = TypeVar("T")


def release_for_stream(db: Session, response: T) -> T:
    """Transaktion beenden (und damit die Pool-Verbindung freigeben), bevor eine Datei-/Streaming-
    Antwort gesendet wird. FastAPI beendet yield-Dependencies wie get_db erst nach dem letzten
    Byte - ein langsamer Download hielt sonst eine Verbindung bis zum Ende (Concurrency-Audit
    CONC-002). Commit statt close: die Download-Routen schreiben nichts Unbestätigtes, und die
    Session bleibt für den Rest der Anfrage benutzbar (lädt bei Bedarf neu). Die Antwort selbst
    darf die Session nicht mehr benutzen."""
    db.commit()
    return response


_isolated_logger = logging.getLogger(__name__)
_T = TypeVar("_T")


class SavepointTransactionControlError(RuntimeError):
    """Code in einem isolierten Abschnitt (``run_in_savepoint``) wollte die Transaktion der
    Anfrage beenden (``rollback``/``close``). Gilt als Fehler dieses Abschnitts."""


@contextmanager
def _transaction_control_guard(db: Session) -> Iterator[None]:
    """Fach-Code, der in einem Sammel-Endpunkt (Übersicht) läuft, darf die Anfrage-Transaktion nicht
    beenden: ``commit()`` würde Savepoint und äussere Transaktion schliessen (ResourceClosedError
    «This transaction is closed», Prod 1.12.x) und das Zeitlimit (set_config(..., true)) samt
    Abfrage-Kontext aufheben. Darum gilt ``commit()`` hier als ``flush()`` (die Änderung bleibt im
    Savepoint, die Anfrage entscheidet selbst), ``rollback()``/``close()`` als Fehler des Abschnitts.
    Geflushte Änderungen sind damit «best effort»: GET /api/dashboard committet nicht (nur das
    Fehlerprotokoll committet die Session, wenn ein Widget scheitert) - für das Nachführen
    abgeleiteter Daten (Anwesenheitslisten) genügt das, es wird beim nächsten Lesen neu berechnet."""
    names = ("commit", "rollback", "close")
    previous = {name: db.__dict__.get(name) for name in names}

    def _refuse(name: str) -> Callable[..., None]:
        def refuse(*_args, **_kwargs) -> None:
            raise SavepointTransactionControlError(f"Session.{name}() in einem isolierten Abschnitt")
        return refuse

    db.commit = db.flush  # type: ignore[method-assign]
    db.rollback = _refuse("rollback")  # type: ignore[method-assign]
    db.close = _refuse("close")  # type: ignore[method-assign]
    try:
        yield
    finally:
        for name, value in previous.items():
            if value is None:
                db.__dict__.pop(name, None)
            else:
                setattr(db, name, value)


def run_in_savepoint(db: Session, fn: Callable[[], _T], *, on_reset: Callable[[Session], None] | None = None) -> _T:
    """``fn`` in einem eigenen Savepoint ausführen (Widgets der Übersicht, Sammel-Endpunkte): ein
    Fehler (auch Zeitlimit) rollt nur diesen Savepoint zurück und wird weitergereicht, die
    Anfrage-Transaktion bleibt für die nächsten Abschnitte nutzbar. ``fn`` kann die Transaktion nicht
    schliessen (``_transaction_control_guard``). Lässt sich der Savepoint nicht mehr zurückrollen
    (Verbindung verloren o. ä.), beginnt die Anfrage-Transaktion neu und ``on_reset`` setzt
    transaktionslokale Einstellungen (z. B. statement_timeout) wieder.

    Nicht als ``with db.begin_nested()``: die Test-Session startet ihren äusseren Savepoint in einem
    Ereignis neu, das innerhalb eines «with» nicht laufen darf."""
    savepoint = db.begin_nested()
    try:
        with _transaction_control_guard(db):
            result = fn()
        savepoint.commit()
    except Exception:
        try:
            savepoint.rollback()
        except Exception:  # noqa: BLE001 - Rückfall unten; der ursprüngliche Fehler geht weiter
            _isolated_logger.warning("Savepoint nicht zurückrollbar, Anfrage-Transaktion beginnt neu", exc_info=True)
            try:
                db.rollback()
                if on_reset is not None:
                    on_reset(db)
            except Exception:  # noqa: BLE001 - die nächsten Abschnitte scheitern dann einzeln
                _isolated_logger.warning("Anfrage-Transaktion nicht wiederherstellbar", exc_info=True)
        raise
    return result
