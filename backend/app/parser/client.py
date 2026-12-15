"""Zentraler Zugang des Backends (backend, job-worker, claude-connector) zum Parser-Dienst.

Alle Stellen, die ein nicht vertrauenswürdiges Bild oder Dokument dekodieren müssen, rufen ``call``
bzw. die kleinen Helfer unten - nie Pillow/pillow-heif/python-docx/pdfplumber selbst (Prüfung
scripts/check-parser-boundary.py).

Fehler:

- ``ParserRejected`` (unreadable/too_large/invalid_format): die Datei ist nicht lesbar - wie bisher
  «keine Vorschau», «kein gültiges Bild» usw., ohne Fehlerprotokoll.
- ``ParserFailed`` (timeout/crashed): diese Datei hat die Verarbeitung abgebrochen.
- ``ParserUnavailable``: Dienst nicht erreichbar/ausgelastet - die Datei ist nicht schuld; Uploads
  werden trotzdem gespeichert (ohne Vorschau), der Job ``thumbnail_backfill`` holt sie nach.

``PARSER_MODE=inline`` (nur Test-Suiten, nie im Release-Stack - test_release_config.sh) führt die
Operationen im eigenen Prozess aus, ohne Sandbox.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any

from app.core.config import settings
from app.parser.protocol import (
    OP_TIMEOUTS,
    ParserError,
    ParserFailed,
    ParserRejected,
    ParserUnavailable,
    ProtocolError,
    Reply,
    call_socket,
    raw_exif_from_result,
    validate_params,
    validate_result,
)

__all__ = [
    "ParserError", "ParserFailed", "ParserRejected", "ParserUnavailable", "Reply", "call", "try_call",
    "raw_exif_from_result", "report_unavailable",
]

_logger = logging.getLogger(__name__)


def _inline(op: str, data: bytes, params: dict[str, Any]) -> Reply:
    from app.parser.ops import run
    from app.parser.ops.images import OpError
    from app.parser.protocol import EXPECTED_ERRORS

    try:
        result, blobs = run(op, validate_params(dict(params)), bytes(data))
    except OpError as exc:
        if exc.code in EXPECTED_ERRORS:
            raise ParserRejected(exc.code, str(exc)) from exc
        raise ParserError(exc.code, str(exc)) from exc
    try:
        validate_result(op, result, blobs)
    except ProtocolError as exc:
        raise ParserError("internal", str(exc)) from exc
    return Reply(result=result, blobs=blobs)


def call(op: str, data: bytes, params: dict[str, Any] | None = None) -> Reply:
    """Eine Operation ausführen (blockierend; aus async-Code über einen Thread aufrufen)."""
    if op not in OP_TIMEOUTS:
        raise ValueError(f"unbekannte Operation {op!r}")
    if settings.parser_mode == "inline":
        return _inline(op, data, params or {})
    return call_socket(op, data, params, path=settings.parser_socket_path or None)


# Nicht erreichbarer Dienst: höchstens einmal je Minute und Prozess ins Fehlerprotokoll (sonst ein
# Eintrag je Bild eines grossen Uploads). /admin/system meldet den Ausfall zusätzlich (kritisch, ntfy).
# ParserUnavailable (ausgelastet/nicht erreichbar) seit 1.17 über alle Prozesse hinweg höchstens einmal
# je UNAVAILABLE_REPORT_INTERVAL: vorher schrieb jeder Aufrufer-Prozess (Backend, job-worker,
# Connector ...) während einer Überlast jede Minute einen eigenen Eintrag - eine Flut zum selben Ausfall.
_REPORT_INTERVAL = 60.0
UNAVAILABLE_REPORT_INTERVAL = 15 * 60.0
_last_report: dict[str, float] = {}
_report_lock = threading.Lock()


def _recently_recorded(db: Any, error_type: str, seconds: float) -> bool:
    """Gibt es schon einen Eintrag dieser Art (irgendein Prozess) im Zeitfenster?"""
    from datetime import UTC, datetime, timedelta

    from sqlalchemy import select

    from app.models import SystemErrorLog

    since = datetime.now(UTC) - timedelta(seconds=seconds)
    return db.scalar(
        select(SystemErrorLog.id).where(SystemErrorLog.error_type == error_type, SystemErrorLog.created_at >= since).limit(1)
    ) is not None


def report_unavailable(exc: ParserError, *, tenant_id: int | None = None) -> None:
    """Nicht erreichbaren Dienst bzw. abgebrochene Verarbeitung in system_error_log festhalten
    (gedrosselt). Nie mit Dateiinhalt."""
    unavailable = isinstance(exc, ParserUnavailable)
    interval = UNAVAILABLE_REPORT_INTERVAL if unavailable else _REPORT_INTERVAL
    kind = type(exc).__name__
    with _report_lock:
        now = time.monotonic()
        if kind in _last_report and now - _last_report[kind] < interval:
            return
        _last_report[kind] = now
    try:
        from app.core.db import system_session
        from app.core.error_log import record_system_error

        with system_session("parser:unavailable") as db:
            if unavailable and _recently_recorded(db, kind, interval):
                return
            record_system_error(db, exc=exc, tenant_id=tenant_id)
    except Exception:  # noqa: BLE001 - Fehlerprotokoll darf den Upload nie verhindern
        _logger.warning("Parser-Dienst: Fehler konnte nicht protokolliert werden (%s)", type(exc).__name__)


def try_call(op: str, data: bytes, params: dict[str, Any] | None = None, *, tenant_id: int | None = None) -> Reply | None:
    """Wie ``call``, aber None statt Ausnahme: unlesbare Dateien still, Ausfälle und Abbrüche
    zusätzlich im Fehlerprotokoll (gedrosselt). Für optionale Ergebnisse (Vorschau, pHash, Qualität)."""
    try:
        return call(op, data, params)
    except ParserRejected:
        return None
    except (ParserUnavailable, ParserFailed, ParserError) as exc:
        report_unavailable(exc, tenant_id=tenant_id)
        return None
