"""Zugang der Abgabebox zum Parser-Dienst (1.14, Security-Register C-06): öffentlich eingereichte
Bilder dekodiert nie dieser Dienst (Internet, Datenbank, Secrets), sondern der parser-worker ohne
Netz, DB und Secrets. Protokoll: ``parser_protocol.py`` (Kopie aus backend/app/parser/protocol.py).

Ist der Dienst nicht erreichbar, wird der Upload trotzdem gespeichert (ohne pHash/Metadaten), der
Ausfall gedrosselt in system_error_log festgehalten; das Backend zieht Metadaten und Vorschau nach.
"""

from __future__ import annotations

import logging
import threading
import time
import traceback as traceback_module
from typing import Any

from app.parser_protocol import ParserError, ParserRejected, Reply, call_socket

_logger = logging.getLogger(__name__)
_REPORT_INTERVAL = 60.0
_last_report = 0.0
_report_lock = threading.Lock()


def report(exc: ParserError) -> None:
    """Höchstens einmal je Minute und Prozess ins Fehlerprotokoll (nie mit Dateiinhalt)."""
    global _last_report
    with _report_lock:
        now = time.monotonic()
        if now - _last_report < _REPORT_INTERVAL:
            return
        _last_report = now
    try:
        from app.db import SessionLocal
        from app.repository import insert_error_log

        db = SessionLocal()
        try:
            insert_error_log(
                db, tenant_id=None, request_method=None, request_path=None, status_code=None,
                error_type=type(exc).__name__, error_message=f"Parser-Dienst: {exc.code}",
                traceback="".join(traceback_module.format_exception(type(exc), exc, exc.__traceback__)),
            )
        except Exception:  # noqa: BLE001 - Fehlerprotokoll darf den Upload nie verhindern
            db.rollback()
        finally:
            db.close()
    except Exception:  # noqa: BLE001
        _logger.warning("Parser-Dienst: Fehler konnte nicht protokolliert werden (%s)", type(exc).__name__)


def try_call(op: str, data: bytes, params: dict[str, Any] | None = None) -> Reply | None:
    """None statt Ausnahme: unlesbare Dateien still, Ausfälle zusätzlich im Fehlerprotokoll."""
    try:
        return call_socket(op, data, params)
    except ParserRejected:
        return None
    except ParserError as exc:
        report(exc)
        return None
