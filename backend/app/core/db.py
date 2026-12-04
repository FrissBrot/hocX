from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TypeVar

from fastapi import Depends
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core import tenant_scope  # registriert den RLS-Hook (after_begin) für alle Sessions
from app.core import rls_unscoped_monitor
from app.core import trash_scope  # noqa: F401  blendet Papierkorb-Dateien aus jeder ORM-Abfrage aus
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
        "options": "-c plan_cache_mode=force_custom_plan",
    },
)
# Messphase M15: Abfragen ohne Mandanten-/Systemkontext zählen (app/core/rls_unscoped_monitor.py)
rls_unscoped_monitor.install(engine)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)


def get_db():
    db = SessionLocal()
    try:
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
