"""Öffentlicher Endpunkt ``GET /download/{token}`` des Connectors (1.11, ``original_links``).

Ohne Anmeldung (Claude lädt den Link aus seiner Code-Umgebung), dafür: einmaliges, kurzlebiges
Token (nur als Hash gespeichert), Rate-Limit je Quelladresse, dieselben Prüfungen wie ein
Werkzeugaufruf, jede Ablehnung dieselbe 404. Registriert als öffentlicher Link
(``public_links/providers.py``, Art ``claude_original_link``).

Ablauf: (1) prüfen in einer kurzen DB-Session, (2) Datei im Objektspeicher öffnen und den Kopf
bereinigen (defekt/fehlt → 404, Link bleibt offen und verfällt später mit Rückbuchung),
(3) einlösen und protokollieren, (4) streamen - ohne offene DB-Session und ohne die Datei ganz im
Speicher. Bricht der Strom mittendrin ab, endet die Antwort ohne Abschluss (der Client sieht einen
Fehler, nie eine scheinbar vollständige Datei).
"""
from __future__ import annotations

import itertools
import logging
import threading

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from app.claude_access import original_links
from app.core.rate_limit import enforce_rate_limit

_logger = logging.getLogger("hocx.claude_access")

router = APIRouter()

_NO_STORE = {"Cache-Control": "no-store, private, max-age=0", "Pragma": "no-cache"}


def _not_found() -> JSONResponse:
    return JSONResponse({"error": "not_found"}, status_code=404, headers=dict(_NO_STORE))


def _client_ip(request: Request) -> str:
    from app.core.client_ip import rate_limit_source

    return rate_limit_source(request)


def _check(token: str):
    from app.core.db import system_session

    with system_session("claude_connector") as db:
        return original_links.check(db, token)


def _consume(token: str, download) -> bool:
    """Rechte unmittelbar vor dem Einlösen nochmals prüfen (zwischen Prüfung und Einlösen liegt das
    Öffnen der Datei, bei WebP ein ganzer erster Durchgang), dann atomar einlösen."""
    from app.core.db import system_session

    with system_session("claude_connector") as db:
        again = original_links.check(db, token)
        if again is None or again.link_id != download.link_id:
            return False
        return original_links.consume(db, download)


def _record_error(exc: BaseException) -> None:
    from app.core.db import system_session
    from app.core.error_log import record_system_error

    with system_session("claude_connector") as db:
        record_system_error(db, exc=exc)


def _prime(download):
    """Öffnet den Strom und liest bis zur ersten Ausgabe (Kopf bereinigt). (erstes Stück, Rest)
    oder None, wenn die Datei fehlt oder defekt ist."""
    from app.core.objstore_client import InvalidObjectKey, ObjectNotFound

    stream = None
    try:
        stream = original_links.open_stream(download)
        first = next(stream, b"")
    except (ObjectNotFound, InvalidObjectKey, ValueError):
        if stream is not None:
            stream.close()
        return None
    except BaseException:
        if stream is not None:
            stream.close()
        raise
    return first, stream


class _Body:
    """Liefert die Datei und gibt den Download-Platz genau einmal frei - am Ende, bei einem Fehler
    oder (Client weg, bevor gestreamt wurde) beim Aufräumen des Objekts. Fehler mittendrin werden
    erfasst und weitergeworfen (Verbindung bricht ab, kein scheinbar vollständiger Download)."""

    def __init__(self, first: bytes, stream) -> None:
        self._first = first
        self._stream = stream
        self._lock = threading.Lock()
        self._done = False

    def _finish(self) -> None:
        with self._lock:
            if self._done:
                return
            self._done = True
        try:
            self._stream.close()
        finally:
            original_links.release_slot()

    def __iter__(self):
        try:
            for piece in itertools.chain((self._first,), self._stream):
                if piece:
                    yield piece
        except ValueError:
            _logger.warning("claude-connector: Originaldatei mitten im Download defekt")
            raise
        except Exception:
            # Erfasst der Exception-Handler der App (Pfad ohne Token); hier nur weiterwerfen
            raise
        finally:
            self._finish()

    def __del__(self) -> None:
        self._finish()


@router.get("/download/{token}", include_in_schema=False)
async def download_original(token: str, request: Request):
    # Öffentlicher Link (SECURITY-RULES 3.4/3.6): Rate-Limit je Quelladresse vor jeder Prüfung
    enforce_rate_limit(f"claude_download:{_client_ip(request)}", limit=30, period_seconds=60)
    if not original_links.valid_token_format(token):
        return _not_found()
    try:
        download = await run_in_threadpool(_check, token)
    except Exception as exc:  # noqa: BLE001 - erfassen ohne Pfad (Token), dieselbe 404 nach aussen
        await run_in_threadpool(_record_error, exc)
        return _not_found()
    if download is None:
        return _not_found()
    if not original_links.acquire_slot():
        return JSONResponse({"error": "busy"}, status_code=503, headers={**_NO_STORE, "Retry-After": "30"})
    handed_over = False
    try:
        try:
            primed = await run_in_threadpool(_prime, download)
        except Exception as exc:  # noqa: BLE001 - z. B. Objektspeicher weg: erfassen, Link bleibt offen
            await run_in_threadpool(_record_error, exc)
            return _not_found()
        if primed is None:
            return _not_found()
        first, stream = primed
        try:
            consumed = await run_in_threadpool(_consume, token, download)
        except Exception as exc:  # noqa: BLE001 - erfassen ohne Pfad (Token)
            stream.close()
            await run_in_threadpool(_record_error, exc)
            return _not_found()
        if not consumed:
            stream.close()
            return _not_found()
        from app.core.storage import _content_disposition

        headers = {
            **_NO_STORE,
            **_content_disposition(download.filename, True),
            "X-Content-Type-Options": "nosniff",
            "X-Robots-Tag": "noindex, nofollow",
        }
        response = StreamingResponse(_Body(first, stream), media_type=download.mime, headers=headers)
        handed_over = True
        return response
    finally:
        if not handed_over:
            original_links.release_slot()
