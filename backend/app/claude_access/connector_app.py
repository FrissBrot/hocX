"""Eigene App des Containers ``claude-connector`` (``uvicorn app.claude_access.connector_app:app``).

Bewusst nur wenige Dinge: OAuth-Endpunkte, Metadaten, ``/mcp`` (Plan 1.1) und seit 1.11
``/download/{token}`` (Originaldatei per einmaligem Link, ``downloads.py``). Die Router der
Haupt-App (``app.main``) werden nicht eingebunden - «kein Zugriff auf die Admin-API» ist damit
strukturell. Eigener DB-Pool (eigener Prozess), keine Cookies ausser dem kurzlebigen
Zustimmungs-Cookie, keine CORS-Freigaben, keine OpenAPI-Doku.
"""
from __future__ import annotations

import contextlib
import logging

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool
from starlette.types import Receive, Scope, Send

from app.core.validation_errors import validation_error_response
from app.claude_access import downloads, mcp_server, oauth
from app.core.config import settings

_logger = logging.getLogger("hocx.claude_access")

# Das SDK erlaubt run() nur einmal je Manager: je Lebenszyklus der App ein neuer (Tests starten
# die App mehrfach).
session_manager = mcp_server.build_session_manager()


@contextlib.asynccontextmanager
async def lifespan(_app: FastAPI):
    global session_manager
    from app.core.redis_client import close_redis_pool

    session_manager = mcp_server.build_session_manager()
    async with session_manager.run():
        yield
    await close_redis_pool()


api = FastAPI(title="hocX Claude-Connector", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
api.include_router(oauth.router)
# 1.11: Originaldatei per einmaligem Download-Link (öffentlich, registriert in public_links)
api.include_router(downloads.router)


@api.get("/healthz")
def healthz():
    return {"status": "ok", "configured": bool(settings.claude_resource_url)}


def _record_error(exc: BaseException) -> None:
    from app.core.db import system_session
    from app.core.error_log import record_system_error

    with system_session("claude_connector") as db:
        record_system_error(db, exc=exc)


@api.exception_handler(RequestValidationError)
async def request_validation_handler(request: Request, exc: RequestValidationError):
    # Wie das Backend: 422 ohne die Eingabe (app/core/validation_errors.py)
    return validation_error_response(exc)


@api.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    # Keine Details nach aussen; 429/503 der Rate-Limits mit ihren Headern
    if exc.__cause__ is not None:
        await run_in_threadpool(_record_error, exc.__cause__)
    return JSONResponse({"error": "rate_limited" if exc.status_code == 429 else "request_failed"}, status_code=exc.status_code,
                        headers={**(exc.headers or {}), "Cache-Control": "no-store"})


@api.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    from app.core.error_log import redact_path

    # Pfad ohne Token (/download/<token>, 1.11) - nie ein gültiges Geheimnis ins Log
    _logger.exception("claude-connector: unerwarteter Fehler auf %s", redact_path(request.url.path))
    await run_in_threadpool(_record_error, exc)
    return JSONResponse({"error": "server_error"}, status_code=500, headers={"Cache-Control": "no-store"})


_SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
    # Nichts dieser App ist einbettbar oder lädt Ressourcen (nur JSON, Weiterleitungen, Fehlerseiten)
    (b"content-security-policy", b"default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"),
    # Strict-Transport-Security setzt nur Traefik (infra/traefik/dynamic/security.yml, E-08).
]


async def app(scope: Scope, receive: Receive, send: Send) -> None:
    """Weiche: ``/mcp`` an das MCP-SDK (hinter BearerGate), alles andere an FastAPI. Ohne Mount,
    damit ``POST /mcp`` nicht auf ``/mcp/`` umgeleitet wird."""
    if scope["type"] == "lifespan":
        await api(scope, receive, send)
        return

    async def send_with_headers(message) -> None:
        if message["type"] == "http.response.start":
            headers = list(message.get("headers", []))
            present = {key.lower() for key, _ in headers}
            message = {**message, "headers": headers + [(key, value) for key, value in _SECURITY_HEADERS if key not in present]}
        await send(message)

    if scope["type"] == "http" and scope.get("path") in ("/mcp", "/mcp/"):
        if scope.get("method") != "POST":
            await send_with_headers({"type": "http.response.start", "status": 405, "headers": [(b"allow", b"POST")]})
            await send({"type": "http.response.body", "body": b""})
            return
        await _gate(scope, receive, send_with_headers)
        return
    await api(scope, receive, send_with_headers)


async def _mcp_asgi(scope: Scope, receive: Receive, send: Send) -> None:
    await session_manager.handle_request(scope, receive, send)


_gate = mcp_server.BearerGate(_mcp_asgi)
