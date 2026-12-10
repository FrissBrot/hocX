"""OAuth-Server des Claude-Zugriffs (nur im Container ``claude-connector``).

- RFC 9728 Protected-Resource-Metadaten, RFC 8414 Authorization-Server-Metadaten
- Authorization Code + PKCE S256 (Pflicht), Client nur per CIMD aus der Allowlist (``cimd``)
- Token-Endpunkt ``application/x-www-form-urlencoded``; Refresh-Tokens rotieren, Wiederverwendung
  widerruft die Verbindung; Fehler ``invalid_grant`` (RFC 6749)
- RFC 7009 Widerruf; RFC 9207 ``iss`` im Rücksprung
- Ein Scope ``hocx.read``; Bereiche und Filter liegen an der Verbindung, nicht im Scope.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime
from html import escape
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.claude_access import access_log, cimd, connections, consent, settings_service, tokens
from app.claude_access.constants import AUTH_REQUEST_SECONDS, SCOPE
from app.core.config import settings
from app.core.db import get_db, system_scope_dependency
from app.core.rate_limit import enforce_rate_limit
from app.core.security import build_current_user
from app.core.tenant_scope import bind_tenant_scope
from app.models import AppUser, ClaudeConnection

_logger = logging.getLogger("hocx.claude_access")
# Token-Suche per Hash vor der Mandantenzuordnung: ausdrücklicher Systemkontext (M8); danach bindet
# der Ablauf den Mandanten der Verbindung (bind_tenant_scope).
router = APIRouter(dependencies=[Depends(system_scope_dependency("claude_connector"))])

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
_ALLOWED_SCOPES = {SCOPE, "offline_access"}


def _cookie_name() -> str:
    # __Secure-: nur https (Test-Stacks ohne TLS nutzen den schlichten Namen); host-only, Pfad /oauth/
    return "__Secure-hocx_claude_authz" if settings.claude_connector_base_url.startswith("https://") else "hocx_claude_authz"


def _client_ip(request: Request) -> str:
    from app.core.client_ip import rate_limit_source

    return rate_limit_source(request)


def _page(status_code: int, message: str) -> HTMLResponse:
    """Fehlerseite ohne Weiterleitung (ungültiger Client/Redirect: nie zum Client zurück)."""
    body = (f"<!doctype html><html lang=\"de\"><meta charset=\"utf-8\"><title>hocX</title>"
            f"<body><h1>hocX – Claude-Zugriff</h1><p>{escape(message)}</p></body></html>")
    return HTMLResponse(body, status_code=status_code, headers={
        **NO_STORE, "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'", "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
    })


def _redirect(url: str) -> RedirectResponse:
    return RedirectResponse(url, status_code=302, headers={**NO_STORE, "Referrer-Policy": "no-referrer"})


def _client_redirect(redirect_uri: str, params: dict[str, str | None]) -> RedirectResponse:
    query = urlencode({key: value for key, value in params.items() if value is not None})
    separator = "&" if "?" in redirect_uri else "?"
    return _redirect(f"{redirect_uri}{separator}{query}")


def _not_configured() -> JSONResponse | None:
    if not settings.claude_resource_url:
        return JSONResponse({"error": "temporarily_unavailable"}, status_code=503, headers=NO_STORE)
    return None


# ── Metadaten ─────────────────────────────────────────────────────────────


def _resource_metadata() -> dict:
    return {
        "resource": settings.claude_resource_url,
        "authorization_servers": [settings.claude_connector_base_url],
        "scopes_supported": [SCOPE],
        "bearer_methods_supported": ["header"],
        "resource_name": "hocX",
    }


@router.get("/.well-known/oauth-protected-resource")
@router.get("/.well-known/oauth-protected-resource/mcp")
def protected_resource_metadata():
    return _not_configured() or JSONResponse(_resource_metadata(), headers={"Cache-Control": "public, max-age=300"})


@router.get("/.well-known/oauth-authorization-server")
def authorization_server_metadata():
    unavailable = _not_configured()
    if unavailable is not None:
        return unavailable
    base = settings.claude_connector_base_url
    return JSONResponse({
        "issuer": base,
        "authorization_endpoint": f"{base}/oauth/authorize",
        "token_endpoint": f"{base}/oauth/token",
        "revocation_endpoint": f"{base}/oauth/revoke",
        "response_types_supported": ["code"],
        "grant_types_supported": ["authorization_code", "refresh_token"],
        "code_challenge_methods_supported": ["S256"],
        "token_endpoint_auth_methods_supported": ["none"],
        "revocation_endpoint_auth_methods_supported": ["none"],
        "scopes_supported": [SCOPE],
        "client_id_metadata_document_supported": True,
        "authorization_response_iss_parameter_supported": True,
    }, headers={"Cache-Control": "public, max-age=300"})


# ── Authorize ─────────────────────────────────────────────────────────────


@router.get("/oauth/authorize")
def authorize(request: Request):
    if _not_configured() is not None:
        return _page(503, "Der Claude-Zugriff ist nicht eingerichtet.")
    enforce_rate_limit(f"claude_authorize:{_client_ip(request)}", limit=30, period_seconds=60)
    params = request.query_params
    try:
        client = cimd.load(params.get("client_id") or "")
        redirect_uri = cimd.check_redirect(client, params.get("redirect_uri"))
    except cimd.ClientRejected:
        return _page(400, "Diese Anwendung ist für den Claude-Zugriff von hocX nicht zugelassen.")
    state = params.get("state")
    if state is not None and len(state) > 512:
        return _client_redirect(redirect_uri, {"error": "invalid_request", "iss": settings.claude_connector_base_url})

    def fail(error: str) -> RedirectResponse:
        return _client_redirect(redirect_uri, {"error": error, "state": state, "iss": settings.claude_connector_base_url})

    if params.get("response_type") != "code":
        return fail("unsupported_response_type")
    challenge = params.get("code_challenge") or ""
    if params.get("code_challenge_method") != "S256" or not consent.pkce_value_ok(challenge):
        return fail("invalid_request")
    resource = params.get("resource")
    if resource is not None and resource != settings.claude_resource_url:
        return fail("invalid_target")
    scopes = set((params.get("scope") or SCOPE).split())
    if not scopes <= _ALLOWED_SCOPES:
        return fail("invalid_scope")
    auth_request, nonce = consent.create_request(
        client_id=client.client_id, client_host=client.host, redirect_uri=redirect_uri, state=state, code_challenge=challenge,
        resource=settings.claude_resource_url, scope=SCOPE,
    )
    response = _redirect(f"{settings.claude_consent_url}#request={auth_request.request_id}")
    secure = settings.claude_connector_base_url.startswith("https://")
    # SameSite=None: der Rücksprung ist ein Formular-POST von der App-Domain (ggf. eine andere
    # Site); allein nützt das Cookie nichts (complete_token aus der Zustimmung nötig).
    response.set_cookie(_cookie_name(), f"{auth_request.request_id}.{nonce}", max_age=AUTH_REQUEST_SECONDS, path="/oauth/",
                        secure=secure, httponly=True, samesite="none" if secure else "lax")
    return response


@router.post("/oauth/authorize/complete")
async def authorize_complete(request: Request):
    """Rücksprung nach der Zustimmung: Formular-POST der Zustimmungsseite mit ``complete_token``
    (nie in der URL); dazu das Cookie aus /oauth/authorize - beides aus demselben Browser."""
    enforce_rate_limit(f"claude_authorize:{_client_ip(request)}", limit=30, period_seconds=60)
    form = await request.form(max_files=0, max_fields=5)
    raw = request.cookies.get(_cookie_name()) or ""
    request_id, _, nonce = raw.partition(".")
    complete_token = form.get("complete_token")
    auth_request = consent.take_decided(request_id, nonce, complete_token if isinstance(complete_token, str) else None)
    if auth_request is None:
        return _page(400, "Diese Anfrage ist abgelaufen oder wurde in einem anderen Browser begonnen. Bitte in Claude erneut verbinden.")
    iss = settings.claude_connector_base_url
    if auth_request.decision != "approved":
        response = _client_redirect(auth_request.redirect_uri, {"error": "access_denied", "state": auth_request.state, "iss": iss})
    else:
        code = consent.issue_code(auth_request)
        response = _client_redirect(auth_request.redirect_uri, {"code": code, "state": auth_request.state, "iss": iss})
    # 303: der Browser folgt dem POST mit GET auf die Redirect-URI des Clients
    response.status_code = 303
    response.delete_cookie(_cookie_name(), path="/oauth/")
    return response


# ── Token ─────────────────────────────────────────────────────────────────


def _token_error(error: str, status_code: int = 400) -> JSONResponse:
    return JSONResponse({"error": error}, status_code=status_code, headers=NO_STORE)


def _owner_ok(db: Session, connection: ClaudeConnection) -> bool:
    """Konto, Mandant und Freigaben wie bei der Zustimmung - sonst gibt es kein Token."""
    owner = db.get(AppUser, connection.user_id)
    if owner is None or not owner.is_active or not owner.login_enabled or owner.has_left or owner.tenant_id != connection.tenant_id:
        return False
    if connection.status == "active" and connections.session_revoked_since(owner, connection):
        return False
    from app.services.tenant_deletion_service import tenant_locked

    if tenant_locked(db, connection.tenant_id):  # zur Löschung vorgemerkt (1.13)
        return False
    user = build_current_user(db, owner)
    return settings_service.availability_reason(db, user) is None


def _issue_response(issued: tokens.IssuedTokens) -> JSONResponse:
    return JSONResponse({
        "access_token": issued.access_token, "token_type": "Bearer", "expires_in": issued.expires_in,
        "refresh_token": issued.refresh_token, "scope": SCOPE,
    }, headers=NO_STORE)


def _exchange_code(db: Session, form) -> JSONResponse:
    payload = consent.take_code(form.get("code"))
    if payload is None:
        return _token_error("invalid_grant")
    if form.get("client_id") != payload["client_id"] or form.get("redirect_uri") != payload["redirect_uri"]:
        return _token_error("invalid_grant")
    if not consent.pkce_ok(form.get("code_verifier"), payload["code_challenge"]):
        return _token_error("invalid_grant")
    resource = form.get("resource")
    if resource is not None and resource != payload["resource"]:
        return _token_error("invalid_target")
    now = datetime.now(UTC)
    connection = db.scalar(select(ClaudeConnection).where(
        ClaudeConnection.id == payload["connection_id"], ClaudeConnection.tenant_id == payload["tenant_id"],
        ClaudeConnection.user_id == payload["user_id"],
    ).with_for_update())
    if connection is None or connection.status != "pending" or connection.expires_at <= now:
        return _token_error("invalid_grant")
    bind_tenant_scope(db, connection.tenant_id)
    if not _owner_ok(db, connection):
        return _token_error("invalid_grant")
    tokens.revoke_all(db, connection.id)
    connection.status = "active"
    connection.authorized_at = now
    connection.pending_until = None
    connection.client_id = payload["client_id"]
    connection.client_host = payload["client_host"]
    connection.resource = payload["resource"]
    issued = tokens.issue(db, connection, now=now)
    db.commit()
    return _issue_response(issued)


def _refresh(db: Session, form) -> JSONResponse:
    row = tokens.find(db, form.get("refresh_token"), "refresh")
    if row is None:
        return _token_error("invalid_grant")
    now = datetime.now(UTC)
    connection = db.get(ClaudeConnection, row.connection_id)
    if connection is None:
        return _token_error("invalid_grant")
    bind_tenant_scope(db, connection.tenant_id)
    if row.used_at is not None:
        return _reuse(db, connection)
    if (connection.status != "active" or connection.expires_at <= now or row.expires_at <= now
            or form.get("client_id") != connection.client_id or connection.resource != settings.claude_resource_url
            or (form.get("resource") is not None and form.get("resource") != connection.resource)):
        return _token_error("invalid_grant")
    if not _owner_ok(db, connection):
        return _token_error("invalid_grant")
    try:
        issued = tokens.rotate(db, connection, row, now=now)
    except tokens.RefreshReuse:
        return _reuse(db, db.get(ClaudeConnection, row.connection_id))
    db.commit()
    return _issue_response(issued)


def _reuse(db: Session, connection: ClaudeConnection | None) -> JSONResponse:
    """Wiederverwendung eines verbrauchten Refresh-Tokens: Verbindung sofort widerrufen (Plan 8)."""
    if connection is not None and connection.status in connections.OPEN_STATUSES:
        # nosemgrep: python.lang.security.audit.logging.logger-credential-leak.python-logger-credential-disclosure -- loggt nur die öffentliche Verbindungs-ID, kein Token
        _logger.warning("claude-connector: Refresh-Token wiederverwendet, Verbindung %s widerrufen", connection.public_id)
        connections.revoke(db, connection, reason="reuse_detected", actor_user_id=None)
        db.commit()
        access_log.record(db, connection=connection, tool="oauth_refresh", area=None, outcome="denied", deny_reason="token_reuse")
    return _token_error("invalid_grant")


@router.post("/oauth/token")
async def token(request: Request, db: Session = Depends(get_db)):
    from starlette.concurrency import run_in_threadpool

    if _not_configured() is not None:
        return _token_error("temporarily_unavailable", 503)
    enforce_rate_limit(f"claude_token:{_client_ip(request)}", limit=60, period_seconds=60)
    if not (request.headers.get("content-type") or "").lower().startswith("application/x-www-form-urlencoded"):
        return _token_error("invalid_request")
    form = await request.form(max_files=0, max_fields=20)
    grant_type = form.get("grant_type")
    if grant_type == "authorization_code":
        return await run_in_threadpool(_exchange_code, db, form)
    if grant_type == "refresh_token":
        return await run_in_threadpool(_refresh, db, form)
    return _token_error("unsupported_grant_type")


@router.post("/oauth/revoke")
async def revoke(request: Request, db: Session = Depends(get_db)):
    """RFC 7009: immer 200. Ein gültiges Token beendet die Verbindung (in Claude getrennt)."""
    from starlette.concurrency import run_in_threadpool

    enforce_rate_limit(f"claude_token:{_client_ip(request)}", limit=60, period_seconds=60)
    form = await request.form(max_files=0, max_fields=20)
    value, client_id = form.get("token"), form.get("client_id")

    def run() -> None:
        row = tokens.find(db, value, "refresh") or tokens.find(db, value, "access")
        if row is None:
            return
        connection = db.get(ClaudeConnection, row.connection_id)
        if connection is None or (client_id is not None and client_id != connection.client_id):
            return
        bind_tenant_scope(db, connection.tenant_id)
        connections.revoke(db, connection, reason="client", actor_user_id=None)
        db.commit()

    await run_in_threadpool(run)
    return Response(status_code=200, headers=NO_STORE)
