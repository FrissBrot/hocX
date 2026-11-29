"""Zustimmung und Autorisierungscodes (Redis, einmalig, kurzlebig).

Ablauf (API-Vertrag Abschnitt 3):

1. ``GET /oauth/authorize`` (Connector) prüft Client, Redirect, PKCE und Resource, legt eine
   Anfrage an (10 min) und setzt im Browser ein Cookie mit einer Zufallsnonce (nur Hash in Redis).
   Weiter auf die Zustimmungsseite der Haupt-App: ``…/claude-connect#request=<id>``.
2. Die Seite (mit hocX-Session inkl. MFA) ruft ``inspect`` und ``approve``/``deny`` der Haupt-App
   (Step-up). ``approve`` bindet eine eigene, vorbereitete Verbindung an die Anfrage.
3. ``GET /oauth/authorize/complete`` (Connector) prüft das Cookie - die Anfrage ist an den Browser
   gebunden, der sie begonnen hat (ein weitergeleiteter Link nützt einem Angreifer nichts) - und
   leitet mit Code (60 s, einmalig, an Client, Redirect-URI, PKCE und Resource gebunden) bzw.
   ``error=access_denied`` zur Redirect-URI des Clients.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.claude_access.constants import AUTH_CODE_SECONDS, AUTH_REQUEST_SECONDS

_REQUEST_PREFIX = "claude:authreq:"
_CODE_PREFIX = "claude:code:"
# Nach der Entscheidung bleibt die Anfrage nur noch kurz für den Rücksprung gültig
_DECIDED_SECONDS = 5 * 60


def _redis():
    from app.core.redis_client import get_redis_sync

    return get_redis_sync()


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass
class AuthRequest:
    request_id: str
    client_id: str
    client_host: str
    redirect_uri: str
    state: str | None
    code_challenge: str
    resource: str
    scope: str
    nonce_hash: str
    expires_at: str
    # Entscheidung der Person: None | "approved" | "denied"
    decision: str | None = None
    connection_id: int | None = None
    user_id: int | None = None
    tenant_id: int | None = None

    @property
    def redirect_host(self) -> str:
        from urllib.parse import urlsplit

        return (urlsplit(self.redirect_uri).hostname or "").lower()


def create_request(*, client_id: str, client_host: str, redirect_uri: str, state: str | None, code_challenge: str, resource: str,
                   scope: str) -> tuple[AuthRequest, str]:
    """Neue Anfrage und die Nonce fürs Browser-Cookie (Klartext nur im Cookie)."""
    nonce = secrets.token_urlsafe(32)
    request = AuthRequest(
        request_id=secrets.token_urlsafe(24), client_id=client_id, client_host=client_host, redirect_uri=redirect_uri, state=state,
        code_challenge=code_challenge, resource=resource, scope=scope, nonce_hash=_sha(nonce),
        expires_at=(datetime.now(UTC) + timedelta(seconds=AUTH_REQUEST_SECONDS)).isoformat(),
    )
    _redis().set(_REQUEST_PREFIX + _sha(request.request_id), json.dumps(asdict(request)), ex=AUTH_REQUEST_SECONDS)
    return request, nonce


def get_request(request_id: str | None) -> AuthRequest | None:
    if not request_id or len(request_id) > 64:
        return None
    raw = _redis().get(_REQUEST_PREFIX + _sha(request_id))
    if raw is None:
        return None
    try:
        return AuthRequest(**json.loads(raw))
    except (TypeError, ValueError):
        return None


def decide(request: AuthRequest, *, decision: str, connection_id: int | None = None, user_id: int | None = None,
           tenant_id: int | None = None) -> bool:
    """Entscheidung festhalten - nur einmal (WATCH/MULTI gegen parallele Entscheidungen)."""
    import redis as redis_sync

    key = _REQUEST_PREFIX + _sha(request.request_id)
    client = _redis()
    with client.pipeline() as pipe:
        try:
            pipe.watch(key)
            raw = pipe.get(key)
            if raw is None:
                return False
            current = AuthRequest(**json.loads(raw))
            if current.decision is not None:
                return False
            current.decision, current.connection_id, current.user_id, current.tenant_id = decision, connection_id, user_id, tenant_id
            pipe.multi()
            pipe.set(key, json.dumps(asdict(current)), ex=_DECIDED_SECONDS)
            pipe.execute()
            return True
        except redis_sync.WatchError:
            return False


def take_decided(request_id: str | None, nonce: str | None) -> AuthRequest | None:
    """Für den Rücksprung: Anfrage samt Entscheidung, nur mit passender Browser-Nonce; danach
    gelöscht (einmalig)."""
    request = get_request(request_id)
    if request is None or not nonce or not hmac.compare_digest(request.nonce_hash, _sha(nonce)) or request.decision is None:
        return None
    if not _redis().delete(_REQUEST_PREFIX + _sha(request.request_id)):
        return None
    return request


def issue_code(request: AuthRequest) -> str:
    code = secrets.token_urlsafe(32)
    payload = {"connection_id": request.connection_id, "user_id": request.user_id, "tenant_id": request.tenant_id,
               "client_id": request.client_id, "redirect_uri": request.redirect_uri, "code_challenge": request.code_challenge,
               "resource": request.resource, "client_host": request.client_host}
    _redis().set(_CODE_PREFIX + _sha(code), json.dumps(payload), ex=AUTH_CODE_SECONDS)
    return code


def take_code(code: str | None) -> dict[str, Any] | None:
    """Code einlösen (GETDEL: höchstens einmal)."""
    if not code or len(code) > 128:
        return None
    raw = _redis().getdel(_CODE_PREFIX + _sha(code))
    if raw is None:
        return None
    try:
        return json.loads(raw)
    except ValueError:
        return None


def pkce_ok(code_verifier: str | None, code_challenge: str) -> bool:
    """RFC 7636, nur S256. Verifier 43-128 Zeichen aus dem erlaubten Alphabet."""
    if not code_verifier or not (43 <= len(code_verifier) <= 128):
        return False
    allowed = set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
    if not set(code_verifier) <= allowed:
        return False
    digest = base64.urlsafe_b64encode(hashlib.sha256(code_verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    return hmac.compare_digest(digest, code_challenge)
