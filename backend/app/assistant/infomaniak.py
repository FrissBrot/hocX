"""Verwaltungs-API des KI-Anbieters Infomaniak für die täglichen Abgleiche (B2, hocX 1.17).

- ``GET /1/ai/{product_id}/consumptions``: Verbrauch des Produkts (Abgleich der Token-Summe).
- ``GET /1/ai/models``: Modellliste mit Preisen und Beta-Kennzeichen (Abgleich der Modelltabelle).

**Format nicht geprüft** (PRUEFUNG 4.5 [A]): Die Antworten werden darum tolerant gelesen - Hülle
``{"result": ..., "data": ...}`` oder direkt, Listen unter ``data``/``items``/``consumptions``/
``models``, Felder unter mehreren üblichen Namen. Fehlt, was gebraucht wird, meldet der Leser
``FormatUnknown`` statt zu raten; der Job zeigt dann «Format unbekannt» und erzeugt keinen Alarm.

Zugang wie beim Chat: Host nur ``api.infomaniak.com`` (``SafeHttpClient``, nur öffentliche
Adressen, kein Redirect), Schlüssel aus der Server-Konfiguration, Produkt-ID aus der Basis-URL
(``…/2/ai/<product_id>/openai/v1``). Ohne Konfiguration: ``NotConfigured`` (Job läuft still als
«nicht eingerichtet»). Es gehen keine Organisations- oder Personendaten an den Anbieter.
"""
from __future__ import annotations

import json
import math
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any, Protocol
from urllib.parse import urlsplit

from app.core.config import settings

API_HOST = "api.infomaniak.com"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_PRODUCT = re.compile(r"/ai/(\d{1,20})(?:/|$)")


class NotConfigured(Exception):
    """Anbieter, Schlüssel oder Produkt-ID fehlen."""


class FormatUnknown(Exception):
    """Antwort lesbar, aber ohne die gebrauchten Felder."""


class InfomaniakError(Exception):
    """Kuratierter Fehlercode: unavailable, unauthorized, not_found, throttled, bad_response."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class Fetcher(Protocol):
    def get_json(self, path: str) -> Any: ...


def product_id() -> str | None:
    """Produkt-ID aus der konfigurierten Basis-URL (nur Infomaniak, nur der erlaubte Host)."""
    if settings.assistant_provider.strip().lower() != "infomaniak":
        return None
    try:
        parts = urlsplit(settings.assistant_base_url.strip())
    except ValueError:
        return None
    if parts.scheme != "https" or parts.hostname != API_HOST:
        return None
    match = _PRODUCT.search(parts.path)
    return match.group(1) if match else None


def configured() -> bool:
    return _override is not None or (product_id() is not None and bool(settings.assistant_api_key.strip()))


def _reject_constant(value: str) -> None:
    """NaN/Infinity sind kein gültiges JSON für Zahlen des Anbieters."""
    raise ValueError(value)


class HttpFetcher:
    """GET über ``SafeHttpClient`` an ``api.infomaniak.com`` mit dem Schlüssel als Bearer."""

    def __init__(self, transport_factory: Callable[[], Any] | None = None) -> None:
        self._transport_factory = transport_factory

    def get_json(self, path: str) -> Any:
        from app.services.cloud_import import http as safe_http

        key = settings.assistant_api_key.strip()
        if not key:
            raise NotConfigured()
        transport = self._transport_factory() if self._transport_factory else safe_http.RealTransport(
            connect_timeout=settings.assistant_connect_timeout_seconds, read_timeout=settings.assistant_read_timeout_seconds,
        )
        client = safe_http.SafeHttpClient(policy=safe_http.HostPolicy(api_hosts=frozenset({API_HOST})), transport=transport)
        try:
            response = client.request("GET", f"https://{API_HOST}{path}", bearer=key, max_bytes=MAX_RESPONSE_BYTES)
        except safe_http.ProviderError as exc:
            raise InfomaniakError("unavailable") from exc
        if response.status in (401, 403):
            raise InfomaniakError("unauthorized")
        if response.status == 404:
            raise InfomaniakError("not_found")
        if response.status == 429:
            raise InfomaniakError("throttled")
        if response.status != 200:
            raise InfomaniakError("unavailable")
        try:
            return json.loads(response.body, parse_constant=_reject_constant)
        except ValueError as exc:
            raise InfomaniakError("bad_response") from exc


@dataclass
class FakeInfomaniak:
    """Testserver ohne Netz: Antwort (oder Ausnahme) je Pfad; merkt sich die Aufrufe."""

    responses: dict[str, Any]
    calls: list[str] | None = None

    def get_json(self, path: str) -> Any:
        if self.calls is not None:
            self.calls.append(path)
        if path not in self.responses:
            raise InfomaniakError("not_found")
        value = self.responses[path]
        if isinstance(value, Exception):
            raise value
        return value


_override: Fetcher | None = None
_lock = threading.Lock()


def set_fetcher_override(fetcher: Fetcher | None) -> None:
    """Nur Tests: Verwaltungs-API ersetzen (None = zurück zur Konfiguration)."""
    global _override
    with _lock:
        _override = fetcher


def fetcher() -> Fetcher:
    if _override is not None:
        return _override
    if product_id() is None or not settings.assistant_api_key.strip():
        raise NotConfigured()
    return HttpFetcher()


# ── Tolerantes Lesen ──────────────────────────────────────────────────────────────────────────

_LIST_KEYS = ("data", "items", "consumptions", "models", "results")


def _unwrap(raw: Any) -> list[dict]:
    """Liste von Objekten aus der Antwort (Hülle ``data`` und verschachtelte Listen)."""
    current = raw
    for _ in range(3):
        if isinstance(current, list):
            return [item for item in current if isinstance(item, dict)]
        if not isinstance(current, dict):
            break
        if current.get("result") == "error":
            raise InfomaniakError("bad_response")
        nested = next((current[key] for key in _LIST_KEYS if key in current and isinstance(current[key], (list, dict))), None)
        if nested is None:
            # Einzelnes Objekt mit Zahlen (z. B. Summe über den Zeitraum)
            return [current]
        current = nested
    raise FormatUnknown()


def _number(item: dict, keys: tuple[str, ...]) -> float | None:
    for key in keys:
        value = item.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float, str)):
            try:
                number = float(value)
            except (ValueError, OverflowError):
                continue
            if math.isfinite(number) and abs(number) < 1e15:
                return number
    return None


def _day(item: dict) -> date | None:
    for key in ("date", "day", "period", "created_at", "timestamp", "at"):
        value = item.get(key)
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, (int, float)):
            seconds = value / 1000 if value > 10**11 else value
            try:
                return datetime.fromtimestamp(seconds, UTC).date()
            except (OverflowError, OSError, ValueError):
                continue
        if isinstance(value, str):
            text = value.strip()
            try:
                return date.fromisoformat(text[:10])
            except ValueError:
                continue
    return None


_IN = ("input_tokens", "prompt_tokens", "tokens_in", "input", "nb_input_tokens")
_OUT = ("output_tokens", "completion_tokens", "tokens_out", "output", "nb_output_tokens")
_TOTAL = ("total_tokens", "tokens", "nb_tokens", "total")


@dataclass(frozen=True)
class Consumption:
    day: date | None
    tokens: int


def parse_consumptions(raw: Any) -> list[Consumption]:
    """Einträge mit Datum (falls vorhanden) und Token-Summe. ``FormatUnknown``, wenn kein Eintrag
    eine Token-Zahl trägt."""
    result: list[Consumption] = []
    for item in _unwrap(raw):
        source = item.get("usage") if isinstance(item.get("usage"), dict) else item
        tokens_in, tokens_out = _number(source, _IN), _number(source, _OUT)
        total = (tokens_in or 0) + (tokens_out or 0) if tokens_in is not None or tokens_out is not None else _number(source, _TOTAL)
        if total is None:
            continue
        result.append(Consumption(day=_day(item), tokens=max(0, int(total))))
    if not result:
        raise FormatUnknown()
    return result


@dataclass(frozen=True)
class ModelInfo:
    name: str
    beta: bool | None
    price_in: float | None
    price_out: float | None


_NAME = ("name", "model", "id", "code", "slug")
_PRICE_IN = ("input", "input_price", "price_input", "prompt", "in", "input_token_price")
_PRICE_OUT = ("output", "output_price", "price_output", "completion", "out", "output_token_price")


def _beta(item: dict) -> bool | None:
    for source in (item.get("meta"), item):
        if isinstance(source, dict):
            for key in ("is_beta", "beta"):
                if isinstance(source.get(key), bool):
                    return source[key]
    return None


def _prices(item: dict) -> tuple[float | None, float | None]:
    for key in ("pricing", "prices", "price"):
        nested = item.get(key)
        if isinstance(nested, dict):
            return _number(nested, _PRICE_IN), _number(nested, _PRICE_OUT)
    return _number(item, ("price_in", "input_price", "price_input")), _number(item, ("price_out", "output_price", "price_output"))


def parse_models(raw: Any) -> dict[str, ModelInfo]:
    """Modelle nach Name. ``FormatUnknown``, wenn kein Eintrag einen Namen trägt."""
    result: dict[str, ModelInfo] = {}
    for item in _unwrap(raw):
        name = next((str(item[key]).strip() for key in _NAME if isinstance(item.get(key), str) and item[key].strip()), None)
        if not name:
            continue
        price_in, price_out = _prices(item)
        result[name] = ModelInfo(name=name[:120], beta=_beta(item), price_in=price_in, price_out=price_out)
    if not result:
        raise FormatUnknown()
    return result


def consumptions() -> list[Consumption]:
    pid = product_id() if _override is None else (product_id() or "0")
    return parse_consumptions(fetcher().get_json(f"/1/ai/{pid}/consumptions"))


def models() -> dict[str, ModelInfo]:
    return parse_models(fetcher().get_json("/1/ai/models"))
