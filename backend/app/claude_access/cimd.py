"""Client-ID-Metadaten-Dokument (CIMD, draft-ietf-oauth-client-id-metadata-document).

Claude identifiziert sich mit einer HTTPS-URL als ``client_id``; der Server lädt das Dokument und
prüft es. Hier nur für allowlistete URLs (``CLAUDE_ALLOWED_CLIENT_IDS``) - kein offener
Registrierungs-Endpunkt und kein SSRF über frei wählbare Metadaten-URLs (Plan 1.3/8):
nur https, keine Weiterleitungen, 5 s Zeitlimit, höchstens 64 KiB, Zwischenspeicher 1 h in Redis.

Prüfungen: ``client_id`` im Dokument = URL; ``redirect_uri`` steht exakt im Dokument UND in der
eigenen Allowlist (``CLAUDE_ALLOWED_REDIRECT_URIS``) und hat denselben Ursprung wie die
``client_id`` (keine Loopback-URIs, Claude Code bewusst nicht).
"""
from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.core.config import settings

_logger = logging.getLogger("hocx.claude_access")

MAX_BYTES = 64 * 1024
TIMEOUT_SECONDS = 5
CACHE_SECONDS = 3600
USER_AGENT = "hocX-claude-connector/1.8"


class ClientRejected(Exception):
    """client_id oder redirect_uri nicht zulässig - nie zum Client weiterleiten (Open Redirect)."""


@dataclass(frozen=True)
class ClientMetadata:
    client_id: str
    client_name: str
    redirect_uris: tuple[str, ...]

    @property
    def host(self) -> str:
        return (urlsplit(self.client_id).hostname or "").lower()


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ARG002
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _download(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with _opener.open(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310 - nur allowlistete https-URLs
        if response.status != 200:
            raise ClientRejected("CIMD nicht abrufbar")
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ClientRejected("CIMD zu gross")
    return data


def _fetch(url: str) -> bytes:
    """Test-Stacks (nur HOCX_ENVIRONMENT=development): fester Inhalt aus CLAUDE_TEST_CLIENT_METADATA."""
    if settings.claude_test_client_metadata.strip() and settings.environment.strip().lower() == "development":
        return settings.claude_test_client_metadata.encode("utf-8")
    return _download(url)


# Für Tests austauschbar (lädt das Dokument zu einer allowlisteten URL)
fetch_document = _fetch


def _cache_key(url: str) -> str:
    import hashlib

    return "claude:cimd:" + hashlib.sha256(url.encode()).hexdigest()


def load(client_id: str) -> ClientMetadata:
    if client_id not in settings.claude_allowed_client_id_set:
        _logger.warning("claude-connector: unbekannte client_id abgelehnt (%s)", client_id[:200])
        raise ClientRejected("client_id nicht zugelassen")
    parts = urlsplit(client_id)
    if parts.scheme != "https" or not parts.hostname:
        raise ClientRejected("client_id muss https sein")
    from app.core.redis_client import get_redis_sync

    raw: bytes | str | None = None
    try:
        raw = get_redis_sync().get(_cache_key(client_id))
    except Exception:  # noqa: BLE001 - Cache optional, dann direkt laden
        raw = None
    if raw is None:
        try:
            raw = fetch_document(client_id)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ClientRejected("CIMD nicht abrufbar") from exc
        try:
            get_redis_sync().set(_cache_key(client_id), raw if isinstance(raw, str) else raw.decode("utf-8", "replace"), ex=CACHE_SECONDS)
        except Exception:  # noqa: BLE001 - Cache optional
            pass
    try:
        document = json.loads(raw)
    except (ValueError, TypeError) as exc:
        raise ClientRejected("CIMD ungültig") from exc
    if not isinstance(document, dict) or document.get("client_id") != client_id:
        raise ClientRejected("CIMD: client_id stimmt nicht")
    uris = document.get("redirect_uris")
    if not isinstance(uris, list) or not all(isinstance(uri, str) for uri in uris):
        raise ClientRejected("CIMD: redirect_uris fehlen")
    name = document.get("client_name") if isinstance(document.get("client_name"), str) else ""
    return ClientMetadata(client_id=client_id, client_name=name[:100], redirect_uris=tuple(uris))


def check_redirect(client: ClientMetadata, redirect_uri: str | None) -> str:
    if not redirect_uri or redirect_uri not in client.redirect_uris or redirect_uri not in settings.claude_allowed_redirect_uri_set:
        raise ClientRejected("redirect_uri nicht zugelassen")
    target, origin = urlsplit(redirect_uri), urlsplit(client.client_id)
    if target.scheme != "https" or (target.hostname or "").lower() != (origin.hostname or "").lower() or target.fragment:
        raise ClientRejected("redirect_uri nicht zugelassen")
    return redirect_uri
