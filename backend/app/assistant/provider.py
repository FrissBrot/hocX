"""Anbindung an den KI-Anbieter (OpenAI-kompatibel, austauschbare Basis-URL).

Grenzen (Plan 2026-12-10, Entscheide 10.12., Memory «Kein Claude in Prod» / «Externe KI nur EU/CH»):

- Nur europäische Anbieter aus ``PROVIDER_HOSTS`` (heute nur Infomaniak, Verarbeitung in der
  Schweiz). Anbieter, Endpunkt und Schlüssel kommen nur aus der Server-Konfiguration; der Endpunkt
  muss https sein und genau auf einen Host des Anbieters zeigen (kein Abzug des Schlüssels über
  einen umgebogenen Endpunkt, keine internen Adressen - ``SafeHttpClient`` löst nur öffentliche
  Adressen auf).
- Gesendet werden nur Systemtext, Frage und Hilfetexte bzw. (A2) pseudonymisierte Werkzeugergebnisse (ANON); kein ``user``-Feld, keine Personen- oder
  Organisationskennung. Streaming bewusst aus (``stream`` ausdrücklich false, Doku: Standard true).
- Fehler tragen nur kuratierte Codes (nie Antworttext, Kopfzeilen oder Schlüssel).
- Tests nutzen ``FakeProvider`` (``set_provider_override``); es gibt keine echten Aufrufe in Tests.
"""
from __future__ import annotations

import json
import re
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


@dataclass(frozen=True)
class ToolCall:
    """Werkzeugaufruf des Modells: Kennung, Name, Argumente als Text (JSON, ungeprüft)."""

    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class ToolChatRequest:
    """Aufruf mit Werkzeugen (A2): ganze Nachrichtenliste (system, user, assistant mit tool_calls,
    tool), Werkzeugbeschreibungen (statisch aus der Registry, nie aus Organisationsdaten).
    ``tool_choice`` "none" = letzter Aufruf ohne Werkzeuge; ``schema`` nur ohne Werkzeuge."""

    model: str
    messages: list[dict[str, Any]]
    max_tokens: int
    tools: list[dict[str, Any]] = field(default_factory=list)
    tool_choice: str = "auto"
    schema: dict[str, Any] | None = None
    schema_name: str = "antwort"


@dataclass(frozen=True)
class ToolChatResult:
    text: str
    tool_calls: list[ToolCall]
    tokens_in: int
    tokens_out: int
    model: str


class ChatProvider(Protocol):
    name: str

    def complete(self, request: ChatRequest) -> ChatResult: ...

    def complete_tools(self, request: ToolChatRequest) -> ToolChatResult: ...


# Höchstens so viele Werkzeugaufrufe nimmt hocX aus einer Antwort an (parallel_tool_calls=false)
MAX_TOOL_CALLS_PER_REPLY = 3
_TOOL_NAME = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
_TOOL_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")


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
        data = self._post(body)
        try:
            text = data["choices"][0]["message"]["content"] or ""
            usage = data.get("usage") or {}
            return ChatResult(
                text=str(text), tokens_in=int(usage.get("prompt_tokens") or 0), tokens_out=int(usage.get("completion_tokens") or 0),
                model=str(data.get("model") or request.model)[:120],
            )
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ProviderError("bad_response") from exc

    def complete_tools(self, request: ToolChatRequest) -> ToolChatResult:
        """Chat Completions mit Werkzeugen (A2). Ohne Streaming, ein Aufruf je Antwort
        (``parallel_tool_calls`` false), ohne ``user``-Feld."""
        body: dict[str, Any] = {
            "model": request.model,
            "messages": request.messages,
            "max_completion_tokens": request.max_tokens,
            "stream": False,
            "temperature": 0.2,
        }
        if request.tools and request.tool_choice != "none":
            body["tools"] = request.tools
            body["tool_choice"] = request.tool_choice
            body["parallel_tool_calls"] = False
        elif request.schema is not None:
            body["response_format"] = {
                "type": "json_schema", "json_schema": {"name": request.schema_name, "schema": request.schema, "strict": True},
            }
        data = self._post(body)
        try:
            message = data["choices"][0]["message"]
            usage = data.get("usage") or {}
            calls = parse_tool_calls(message.get("tool_calls"))
            return ToolChatResult(
                text=str(message.get("content") or ""), tool_calls=calls, tokens_in=int(usage.get("prompt_tokens") or 0),
                tokens_out=int(usage.get("completion_tokens") or 0), model=str(data.get("model") or request.model)[:120],
            )
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as exc:
            raise ProviderError("bad_response") from exc

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        from app.services.cloud_import import http as safe_http

        url = endpoint()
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
        except ValueError as exc:
            raise ProviderError("bad_response") from exc
        if not isinstance(data, dict):
            raise ProviderError("bad_response")
        return data


def parse_json_object(text: str | None) -> dict | None:
    """JSON-Objekt aus einer Modellantwort, nachsichtig (1.18): Codeblock-Zäune (```json … ```) und Text
    vor/nach dem Objekt werden entfernt, Zeilenumbrüche und Tabs in Zeichenketten toleriert
    (``strict=False``). None, wenn kein Objekt lesbar ist (der Aufrufer versucht dann einmal das
    Ersatzmodell; nie ein Inhalt im Fehler)."""
    raw = (text or "").strip()
    if not raw:
        return None
    candidates = [raw]
    fenced = re.search(r"```(?:json|JSON)?\s*(.*?)```", raw, re.DOTALL)
    if fenced:
        candidates.append(fenced.group(1).strip())
    start, end = raw.find("{"), raw.rfind("}")
    if 0 <= start < end:
        candidates.append(raw[start:end + 1])
    for candidate in candidates:
        try:
            data = json.loads(candidate, strict=False)
        except ValueError:
            continue
        if isinstance(data, dict):
            return data
    return None


def parse_tool_calls(raw: Any) -> list[ToolCall]:
    """Werkzeugaufrufe aus der Antwort des Anbieters (OpenAI-Format). Unbrauchbare Einträge werden
    zu einem Aufruf mit leerem Namen (hocX antwortet darauf mit «ungültig»), höchstens
    ``MAX_TOOL_CALLS_PER_REPLY``."""
    if not raw:
        return []
    if not isinstance(raw, list):
        raise ProviderError("bad_response")
    calls: list[ToolCall] = []
    for index, item in enumerate(raw[:MAX_TOOL_CALLS_PER_REPLY]):
        function = (item or {}).get("function") or {} if isinstance(item, dict) else {}
        call_id = str((item or {}).get("id") or "") if isinstance(item, dict) else ""
        name = str(function.get("name") or "") if isinstance(function, dict) else ""
        arguments = function.get("arguments") if isinstance(function, dict) else None
        if isinstance(arguments, dict):
            arguments = json.dumps(arguments)
        calls.append(ToolCall(
            id=call_id if _TOOL_ID.match(call_id) else f"call_{index}",
            name=name if _TOOL_NAME.match(name) else "",
            arguments=str(arguments or "{}")[:4000],
        ))
    return calls


@dataclass
class FakeProvider:
    """Testanbieter: liefert vorbereitete Antworten je Schema-Name und merkt sich die Anfragen
    (ohne Netz). ``replies`` = Liste von Texten oder ProviderError je Aufruf. Werkzeug-Aufrufe (A2):
    ``tool_replies`` = Liste von ``ToolChatResult``-Bausteinen - Text (Schlussantwort), Liste von
    (Name, Argumente) für Werkzeugaufrufe, ProviderError oder eine Funktion der Anfrage, die eines davon liefert; ``tool_requests`` merkt sich die Anfragen."""

    replies: dict[str, list[Any]] = field(default_factory=dict)
    requests: list[ChatRequest] = field(default_factory=list)
    tool_replies: list[Any] = field(default_factory=list)
    tool_requests: list[ToolChatRequest] = field(default_factory=list)
    name: str = "fake"

    def complete_tools(self, request: ToolChatRequest) -> ToolChatResult:
        self.tool_requests.append(request)
        reply = self.tool_replies.pop(0) if self.tool_replies else '{"found": false, "answer": "", "sources": [], "number_card": ""}'
        if callable(reply):
            reply = reply(request)
        if isinstance(reply, ProviderError):
            raise reply
        if isinstance(reply, list):
            calls = [ToolCall(id=f"call_{len(self.tool_requests)}_{index}", name=name,
                              arguments=args if isinstance(args, str) else json.dumps(args)) for index, (name, args) in enumerate(reply)]
            return ToolChatResult(text="", tool_calls=calls, tokens_in=1000, tokens_out=50, model=request.model)
        return ToolChatResult(text=str(reply), tool_calls=[], tokens_in=1000, tokens_out=100, model=request.model)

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
