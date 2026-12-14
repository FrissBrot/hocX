"""Anbindung an den KI-Anbieter (OpenAI-kompatibel, austauschbare Basis-URL).

Grenzen (Plan 2026-12-10, Entscheide 10.12., Memory «Kein Claude in Prod» / «Externe KI nur EU/CH»):

- Nur europäische Anbieter aus ``PROVIDER_HOSTS`` (heute nur Infomaniak, Verarbeitung in der
  Schweiz). Anbieter, Endpunkt und Schlüssel kommen nur aus der Server-Konfiguration; der Endpunkt
  muss https sein und genau auf einen Host des Anbieters zeigen (kein Abzug des Schlüssels über
  einen umgebogenen Endpunkt, keine internen Adressen - ``SafeHttpClient`` löst nur öffentliche
  Adressen auf).
- Gesendet werden nur Systemtext, Frage und Hilfetexte; kein ``user``-Feld, keine Personen- oder
  Organisationskennung. Streaming bewusst aus (``stream`` ausdrücklich false, Doku: Standard true).
- Fehler tragen nur kuratierte Codes (nie Antworttext, Kopfzeilen oder Schlüssel).
- Tests nutzen ``FakeProvider`` (``set_provider_override``); es gibt keine echten Aufrufe in Tests.
"""
from __future__ import annotations

import json
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlsplit

from app.core.config import settings

# Zulässige Anbieter und ihre API-Hosts (exakt). Mistral (EU) erst nach Prüfung der
# Unterauftragsbearbeiter und mit eigenem Opt-in (Plan 5, «Ausfall»).
PROVIDER_HOSTS: dict[str, frozenset[str]] = {
    "infomaniak": frozenset({"api.infomaniak.com"}),
}
PROVIDER_LABEL: dict[str, str] = {"infomaniak": "Infomaniak"}
# Antwort des Anbieters höchstens so gross (eine Hilfe-Antwort ist klein)
MAX_RESPONSE_BYTES = 512 * 1024


class ProviderError(Exception):
    """Kuratierter Fehlercode: not_configured, endpoint_not_allowed, unavailable, throttled,
    unauthorized, bad_response, model_unknown."""

    def __init__(self, code: str, *, retry_after: int | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.retry_after = retry_after


@dataclass(frozen=True)
class ChatResult:
    text: str
    tokens_in: int
    tokens_out: int
    model: str


@dataclass(frozen=True)
class ChatRequest:
    model: str
    system: str
    user: str
    max_tokens: int
    # JSON-Schema der Antwort (response_format json_schema; json_object kennt Infomaniak nicht mehr)
    schema: dict[str, Any] | None = None
    schema_name: str = "antwort"


class ChatProvider(Protocol):
    name: str

    def complete(self, request: ChatRequest) -> ChatResult: ...


def endpoint() -> str:
    """Geprüfte Chat-URL aus der Konfiguration oder ProviderError."""
    provider = settings.assistant_provider.strip().lower()
    base = settings.assistant_base_url.strip().rstrip("/")
    if not provider or not base or not settings.assistant_api_key.strip():
        raise ProviderError("not_configured")
    hosts = PROVIDER_HOSTS.get(provider)
    if hosts is None:
        raise ProviderError("endpoint_not_allowed")
    try:
        parts = urlsplit(base)
        port = parts.port
    except ValueError as exc:
        raise ProviderError("endpoint_not_allowed") from exc
    if parts.scheme != "https" or parts.hostname not in hosts or port not in (None, 443) or parts.username or parts.password \
            or parts.query or parts.fragment:
        raise ProviderError("endpoint_not_allowed")
    return f"{base}/chat/completions"


def provider_label() -> str | None:
    """Anzeigename des konfigurierten Anbieters (nur bekannte Anbieter)."""
    return PROVIDER_LABEL.get(settings.assistant_provider.strip().lower())


def endpoint_host() -> str | None:
    """Host des Endpunkts für die Konsole (nur Anzeige), None wenn nicht gesetzt/ungültig."""
    try:
        return urlsplit(endpoint()).hostname
    except ProviderError:
        return None


class OpenAICompatibleProvider:
    """Chat Completions über ``SafeHttpClient`` (https, Host-Allowlist, nur öffentliche Adressen)."""

    def __init__(self, name: str, transport_factory: Callable[[], Any] | None = None) -> None:
        self.name = name
        self._transport_factory = transport_factory

    def _client(self, host: str):
        from app.services.cloud_import.http import HostPolicy, RealTransport, SafeHttpClient

        transport = self._transport_factory() if self._transport_factory else RealTransport(
            connect_timeout=settings.assistant_connect_timeout_seconds, read_timeout=settings.assistant_read_timeout_seconds,
        )
        return SafeHttpClient(policy=HostPolicy(api_hosts=frozenset({host})), transport=transport)

    def complete(self, request: ChatRequest) -> ChatResult:
        from app.services.cloud_import import http as safe_http

        url = endpoint()
        body: dict[str, Any] = {
            "model": request.model,
            "messages": [{"role": "system", "content": request.system}, {"role": "user", "content": request.user}],
            "max_completion_tokens": request.max_tokens,
            "stream": False,
            "temperature": 0.2,
        }
        if request.schema is not None:
            body["response_format"] = {
                "type": "json_schema", "json_schema": {"name": request.schema_name, "schema": request.schema, "strict": True},
            }
        try:
            response = self._client(urlsplit(url).hostname or "").request(
                "POST", url, bearer=settings.assistant_api_key.strip(), json_body=body, max_bytes=MAX_RESPONSE_BYTES,
            )
        except safe_http.ProviderError as exc:
            raise ProviderError("unavailable") from exc
        if response.status == 429:
            raise ProviderError("throttled", retry_after=safe_http.parse_retry_after(
                {key.lower(): value for key, value in response.headers.items()}.get("retry-after")))
        if response.status in (401, 403):
            raise ProviderError("unauthorized")
        if response.status == 404:
            raise ProviderError("model_unknown")
        if response.status != 200:
            raise ProviderError("unavailable")
        try:
            data = json.loads(response.body)
            text = data["choices"][0]["message"]["content"] or ""
            usage = data.get("usage") or {}
            return ChatResult(
                text=str(text), tokens_in=int(usage.get("prompt_tokens") or 0), tokens_out=int(usage.get("completion_tokens") or 0),
                model=str(data.get("model") or request.model)[:120],
            )
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError("bad_response") from exc


@dataclass
class FakeProvider:
    """Testanbieter: liefert vorbereitete Antworten je Schema-Name und merkt sich die Anfragen
    (ohne Netz). ``replies`` = Liste von Texten oder ProviderError je Aufruf."""

    replies: dict[str, list[Any]] = field(default_factory=dict)
    requests: list[ChatRequest] = field(default_factory=list)
    name: str = "fake"

    def complete(self, request: ChatRequest) -> ChatResult:
        self.requests.append(request)
        queue = self.replies.get(request.schema_name) or []
        reply = queue.pop(0) if queue else "{}"
        if isinstance(reply, ProviderError):
            raise reply
        return ChatResult(text=reply, tokens_in=1000, tokens_out=100, model=request.model)


_override: ChatProvider | None = None
_lock = threading.Lock()


def set_provider_override(provider: ChatProvider | None) -> None:
    """Nur Tests: Anbieter ersetzen (None = zurück zur Konfiguration)."""
    global _override
    with _lock:
        _override = provider


def get_provider() -> ChatProvider:
    if _override is not None:
        return _override
    provider = settings.assistant_provider.strip().lower()
    if provider not in PROVIDER_HOSTS:
        raise ProviderError("not_configured" if not provider else "endpoint_not_allowed")
    return OpenAICompatibleProvider(provider)


def configured() -> bool:
    """Anbieter nutzbar (Test-Ersatz oder gültige Server-Konfiguration)."""
    if _override is not None:
        return True
    try:
        endpoint()
    except ProviderError:
        return False
    return True
