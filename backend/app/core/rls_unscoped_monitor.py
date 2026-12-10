"""Messung «Abfragen ohne Mandantenkontext» (Security-Audit A-03/M15).

Bis 1.13 galt eine Session ohne gebundenen Mandanten und ohne Systemkontext für die Row-Level-Security
als unbeschränkt (fail-open); diese Messung zeigte, welche Pfade noch ohne Kontext arbeiten. Seit 1.14
(Migration 0900_rls_fail_closed, Schalter ``rls_enforcement``) ist «kein Kontext = keine Zeilen»
erzwungen. Die Messung bleibt: im Modus ``enforce`` zählt sie abgelehnte bzw. leere Abfragen (Frühwarnung
für einen Pfad, der seinen Kontext vergisst), im Rückfall ``open`` wie bisher. Sie selbst sperrt nichts
und ändert kein Ergebnis.

Ablauf:
- Der Engine-Hook ``begin`` setzt die Markierung der Verbindung zurück; ``tenant_scope`` markiert
  sie, sobald ein Mandant oder ein Systemkontext für die Transaktion gesetzt wird
  (``mark_connection``).
- ``before_cursor_execute``: ist die Verbindung nicht markiert und liest oder schreibt die Abfrage
  eine Tabelle mit eingeschalteter RLS (Liste einmal je Prozess aus pg_class), zählt der Monitor
  einen Treffer für die Quelle: Route (Vorlage wie ``/api/protocols/{protocol_id}``, nie der
  konkrete Pfad), Job (``job:<name>``) oder Prozess (``process:<art>``), dazu die erste Code-Stelle
  in ``app/`` (Modul:Funktion). Keine Parameter, keine Werte, keine IDs.
- Ein Hintergrund-Thread schreibt die Zähler höchstens alle ``FLUSH_SECONDS`` in
  ``rls_unscoped_query`` (je Tag und Quelle, Migration 0701) - über eine eigene, ungepoolte
  Verbindung (wie das Fehlerprotokoll), nie aus dem Request-Pool. Für jede Quelle entsteht am Tag
  ihres ersten Auftretens genau eine Stichprobe im Fehlerprotokoll (``RlsUnscopedQuery``).
- Anzeige: Systemstatus (``system_health_service._check_rls_unscoped``), Doku RUNBOOK.

Abschalten: ``RLS_UNSCOPED_MONITOR=false``. In den Tests ist der Monitor aus (conftest), ausser
in den Tests dieses Moduls.
"""
from __future__ import annotations

import atexit
import logging
import re
import sys
import threading
import time
from collections import OrderedDict
from contextvars import ContextVar
from dataclasses import dataclass, field

from sqlalchemy import event, text

_logger = logging.getLogger(__name__)

CONTEXT_KEY = "hocx_rls_context"
FLUSH_SECONDS = 60
RETENTION_DAYS = 30
MAX_SOURCES = 500  # je Prozess und Flush-Intervall; mehr landet unter «other»
_STATEMENT_CACHE_SIZE = 2048
_MAX_CACHED_STATEMENT = 8192

# Job-Name des laufenden Ticks (background_loops.run_advisory_locked_loop)
current_job: ContextVar[str | None] = ContextVar("rls_unscoped_job", default=None)

_TABLE_REF = re.compile(r'\b(?:FROM|JOIN|UPDATE|INTO)\s+(?:ONLY\s+)?(?:"?public"?\.)?"?([a-z_][a-z0-9_]*)"?', re.IGNORECASE)
_SKIP_PREFIXES = ("SET ", "SHOW ", "BEGIN", "COMMIT", "ROLLBACK", "SAVEPOINT", "RELEASE", "SELECT SET_CONFIG", "SELECT PG_")


@dataclass
class _Hit:
    count: int = 0
    tables: set[str] = field(default_factory=set)
    caller: str | None = None


class _State:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.rls_tables: frozenset[str] | None = None
        self.hits: dict[str, _Hit] = {}
        self.statement_cache: OrderedDict[str, frozenset[str]] = OrderedDict()
        self.thread: threading.Thread | None = None
        self.flushing = threading.local()
        self.enabled = True


_state = _State()


def mark_connection(connection, *, scoped: bool) -> None:
    """Von tenant_scope aufgerufen: diese Transaktion hat (k)einen Mandanten-/Systemkontext."""
    try:
        connection.info[CONTEXT_KEY] = scoped
    except Exception:  # noqa: BLE001 - Messung darf nie stören
        pass


def _tables_of(statement: str) -> frozenset[str]:
    cached = _state.statement_cache.get(statement)
    if cached is not None:
        return cached
    rls = _state.rls_tables or frozenset()
    found = frozenset(name.lower() for name in _TABLE_REF.findall(statement)) & rls
    if len(statement) > _MAX_CACHED_STATEMENT:
        return found  # lange Mehrzeilen-INSERTs nicht cachen (Speicher, Security-Review N3)
    with _state.lock:
        _state.statement_cache[statement] = found
        if len(_state.statement_cache) > _STATEMENT_CACHE_SIZE:
            _state.statement_cache.popitem(last=False)
    return found


def _caller() -> str | None:
    """Erste Stelle in app/ ausserhalb von app/core (Modul:Funktion), ohne Werte."""
    frame = sys._getframe(2)
    fallback = None
    while frame is not None:
        module = frame.f_globals.get("__name__", "")
        if module.startswith("app.") and module != __name__:
            if not module.startswith(("app.core.", "app.models")):
                return f"{module}:{frame.f_code.co_name}"
            fallback = fallback or f"{module}:{frame.f_code.co_name}"
        frame = frame.f_back
    return fallback


def current_source() -> str:
    from app.core.audit_context import current_route_template
    from app.core.config import settings

    route = current_route_template()
    if route:
        return route[:200]
    job = current_job.get()
    if job:
        return f"job:{job}"[:200]
    return f"process:{settings.process_kind}"[:200]


def note(statement: str) -> bool:
    """Prüft eine Abfrage einer Verbindung ohne Kontext; True = als Treffer gezählt."""
    if _state.rls_tables is None or not _state.rls_tables:
        return False
    head = statement.lstrip()[:24].upper()
    if head.startswith(_SKIP_PREFIXES):
        return False
    tables = _tables_of(statement)
    if not tables:
        return False
    source = current_source()
    with _state.lock:
        hit = _state.hits.get(source)
        if hit is None:
            if len(_state.hits) >= MAX_SOURCES:
                source = "other"
                hit = _state.hits.setdefault(source, _Hit())
            else:
                hit = _state.hits[source] = _Hit(caller=_caller())
        hit.count += 1
        if len(hit.tables) < 20:
            hit.tables.update(tables)
    _ensure_thread()
    return True


def _load_rls_tables(dbapi_connection) -> None:
    if _state.rls_tables is not None:
        return
    try:
        cursor = dbapi_connection.cursor()
        try:
            cursor.execute("SELECT relname FROM pg_class WHERE relrowsecurity AND relnamespace = 'public'::regnamespace")
            names = frozenset(row[0] for row in cursor.fetchall())
        finally:
            cursor.close()
        dbapi_connection.rollback()
    except Exception:  # noqa: BLE001 - ohne Liste misst der Monitor nichts
        _logger.warning("RLS-Tabellenliste für den Monitor nicht lesbar", exc_info=True)
        names = frozenset()
    _state.rls_tables = names


def install(engine, *, force: bool = False) -> None:
    """Hängt die Hooks an die Engine des Backends (app/core/db.py). force: auch bei
    abgeschalteter Einstellung (Tests dieses Moduls mit eigener Engine)."""
    from app.core.config import settings

    if not settings.rls_unscoped_monitor and not force:
        _state.enabled = False
        return
    _state.enabled = True

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_connection, _record):  # noqa: ANN001
        _load_rls_tables(dbapi_connection)

    @event.listens_for(engine, "begin")
    def _on_begin(connection):  # noqa: ANN001
        connection.info[CONTEXT_KEY] = False

    @event.listens_for(engine, "before_cursor_execute")
    def _on_execute(connection, _cursor, statement, _parameters, _context, _executemany):  # noqa: ANN001
        if not _state.enabled or connection.info.get(CONTEXT_KEY):
            return
        if getattr(_state.flushing, "active", False):
            return
        try:
            note(statement)
        except Exception:  # noqa: BLE001 - Messung darf nie eine Abfrage stören
            _logger.debug("RLS-Monitor: Abfrage nicht auswertbar", exc_info=True)


def set_enabled(value: bool) -> None:
    _state.enabled = value


def _ensure_thread() -> None:
    if _state.thread is not None and _state.thread.is_alive():
        return
    with _state.lock:
        if _state.thread is not None and _state.thread.is_alive():
            return
        _state.thread = threading.Thread(target=_flush_loop, name="rls-unscoped-monitor", daemon=True)
        _state.thread.start()


def _flush_loop() -> None:
    while True:
        time.sleep(FLUSH_SECONDS)
        flush()


class RlsUnscopedQuery(Exception):
    """Stichprobe im Fehlerprotokoll: eine Quelle griff ohne Mandanten-/Systemkontext auf eine
    RLS-Tabelle zu (Messphase M15, kein Fehler der Anfrage)."""


def take_hits() -> dict[str, _Hit]:
    with _state.lock:
        hits, _state.hits = _state.hits, {}
    return hits


_UPSERT = text(
    """
    INSERT INTO rls_unscoped_query (day, source, tables, caller, count, first_seen, last_seen)
    VALUES (current_date, :source, :tables, :caller, :count, now(), now())
    ON CONFLICT (day, source) DO UPDATE
       SET count = rls_unscoped_query.count + EXCLUDED.count,
           tables = EXCLUDED.tables,
           caller = COALESCE(rls_unscoped_query.caller, EXCLUDED.caller),
           last_seen = now()
    RETURNING (xmax = 0) AS inserted
    """
)


def flush() -> int:
    """Schreibt die gesammelten Zähler (eigene, ungepoolte Verbindung). Liefert die Zahl der
    Quellen. Wirft nie."""
    hits = take_hits()
    if not hits:
        return 0
    from app.core.error_log import _error_log_session, record_system_error

    _state.flushing.active = True
    try:
        db = _error_log_session()
        try:
            db.execute(text("SELECT set_config('app.rls_system', 'monitor:rls_unscoped', true)"))
            new_sources = []
            for source, hit in hits.items():
                inserted = db.execute(
                    _UPSERT,
                    {"source": source, "tables": ",".join(sorted(hit.tables))[:1000], "caller": hit.caller, "count": hit.count},
                ).scalar()
                if inserted:
                    new_sources.append((source, hit))
            db.execute(text("DELETE FROM rls_unscoped_query WHERE day < current_date - :days"), {"days": RETENTION_DAYS})
            db.commit()
            for source, hit in new_sources:
                message = (
                    f"Abfrage ohne Mandantenkontext (Messphase M15, nichts gesperrt): Quelle {source}, "
                    f"Code {hit.caller or '-'}, Tabellen {', '.join(sorted(hit.tables))}"
                )
                record_system_error(db, exc=RlsUnscopedQuery(message))
            return len(hits)
        finally:
            db.close()
    except Exception:  # noqa: BLE001 - Zähler gehen verloren, die Anwendung läuft weiter
        _logger.warning("RLS-Monitor: Zähler nicht gespeichert", exc_info=True)
        return 0
    finally:
        _state.flushing.active = False


def summary(db, *, days: int = 1, limit: int = 5) -> dict:
    """Für den Systemstatus: Treffer und Quellen der letzten ``days`` Tage."""
    rows = db.execute(
        text(
            "SELECT source, sum(count) AS hits FROM rls_unscoped_query WHERE day > current_date - :days "
            "GROUP BY source ORDER BY hits DESC, source LIMIT :limit"
        ),
        {"days": days, "limit": limit},
    ).all()
    totals = db.execute(
        text("SELECT COALESCE(sum(count), 0), count(DISTINCT source) FROM rls_unscoped_query WHERE day > current_date - :days"),
        {"days": days},
    ).one()
    return {"hits": int(totals[0]), "sources": int(totals[1]), "top": [(row.source, int(row.hits)) for row in rows]}


atexit.register(flush)
