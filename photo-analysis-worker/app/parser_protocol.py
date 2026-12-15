# GENERIERT aus backend/app/parser/protocol.py - nicht von Hand bearbeiten, siehe scripts/sync-objstore-client.sh
"""Protokoll des Parser-Dienstes (parser-worker, 1.14, Security-Register C-06) - nur Standardbibliothek.

Nicht vertrauenswürdige Bilder und Dokumente (Uploads, Abgabebox, Galerie-ZIPs, Cloud-Import) werden
nie mehr in Diensten mit Netz, Datenbank oder Secrets dekodiert, sondern im Dienst ``parser-worker``
(ohne Netz, ohne Datenbank, ohne Secrets, jede Dekodierung zusätzlich in einem Landlock-/seccomp-
Kindprozess). Die Aufrufer sprechen ihn über einen Unix-Socket auf einem gemeinsamen Verzeichnis an.

Bewusst schmal:

- Ein Rahmen ist ``MAGIC`` + Länge des Kopfes (4 Byte, big-endian) + Kopf (JSON, UTF-8) + Nutzdaten.
  Der Kopf nennt die Längen der Nutzdatenblöcke (``blobs``). Alle Längen sind vor dem Lesen begrenzt.
- Anfrage: genau ein Block (die Datei als Bytes, nie ein Pfad), ``op`` aus ``OPS`` und flache
  ``params`` (nur Zahlen, Text, Wahrheitswerte). Antwort: ``ok`` + ``result`` (JSON) + Blöcke, oder
  ``ok: false`` + ``error`` (Code aus ``ERROR_CODES``).
- ``validate_result`` prüft jede Antwort gegen das Schema der Operation, im Dienst und beim Aufrufer.

Diese Datei wird nach ``abgabebox-backend/app/parser_protocol.py`` und
``photo-analysis-worker/app/parser_protocol.py`` kopiert (scripts/sync-objstore-client.sh).
"""

from __future__ import annotations

import base64
import json
import os
import random
import socket
import struct
import threading
import time
from dataclasses import dataclass, field
from typing import Any

MAGIC = b"HPX1"
PROTOCOL_VERSION = 1
DEFAULT_SOCKET_PATH = "/run/hocx-parser/parser.sock"

MAX_REQUEST_HEADER_BYTES = 16 * 1024
# Antworten tragen mehr JSON als Anfragen.
MAX_RESPONSE_HEADER_BYTES = 8 * 1024 * 1024
MAX_INPUT_BYTES = 128 * 1024 * 1024
MAX_OUTPUT_BYTES = 64 * 1024 * 1024
MAX_BLOBS = 4
MAX_PARAMS = 16
MAX_PARAM_TEXT = 64

# Zeitgrenzen je Operation (Sekunden, Dekodierung im Kindprozess). Der Aufrufer wartet etwas länger
# (Warteschlange und Übertragung), danach gilt der Dienst als nicht erreichbar.
OP_TIMEOUTS: dict[str, float] = {
    "ping": 10.0,
    "probe": 10.0,
    "metadata": 15.0,
    "thumbnail": 30.0,
    "phash": 30.0,
    "quality": 30.0,
    "heic_to_jpeg": 60.0,
    "display": 30.0,
    "sanitize": 60.0,
    "profile_image": 20.0,
    "website_logo": 20.0,
    "document_image": 30.0,
    "asset_image": 20.0,
    "connector_preview": 30.0,
    "connector_original": 60.0,
    "duplicate_signature": 30.0,
    "decode_rgb": 30.0,
}
OPS = frozenset(OP_TIMEOUTS)
QUEUE_WAIT_SECONDS = 30.0

# Aufrufer-Seite (1.17): höchstens so viele gleichzeitige Aufträge je Prozess an den Dienst; weitere
# Threads warten hier (bis QUEUE_WAIT_SECONDS) statt den Dienst mit Verbindungen zu fluten. Meldet der
# Dienst «busy», versucht der Aufrufer es nach kurzen, gestreuten Pausen erneut (BUSY_RETRY_DELAYS),
# erst danach gilt er als nicht verfügbar (ParserUnavailable).
CLIENT_CONCURRENCY = max(1, int(os.environ.get("PARSER_CLIENT_CONCURRENCY", "2")))
BUSY_RETRY_DELAYS: tuple[float, ...] = (0.5, 2.0, 5.0)
_client_slots = threading.BoundedSemaphore(CLIENT_CONCURRENCY)

# Interaktiver Aufruf (1.17, Security-Review M1): Anfragen, deren Ergebnis optional ist (pHash,
# Vorschau, Metadaten beim Upload), warten nie lange auf den Dienst. ``budget`` ist eine Gesamtfrist
# über alle Versuche (Warten auf den Prozess-Platz, Dienst, Operation); höchstens INTERACTIVE_RETRIES
# erneute Versuche nach «busy», auf den Prozess-Platz höchstens INTERACTIVE_SLOT_WAIT_SECONDS. Danach
# sofort ParserUnavailable - der Aufrufer fährt ohne das Ergebnis fort (ein Job holt es ggf. nach).
# Hintergrund-Jobs rufen ohne ``budget`` auf und behalten das lange Warten mit Backoff.
INTERACTIVE_BUDGET_SECONDS = max(0.5, float(os.environ.get("PARSER_INTERACTIVE_BUDGET_SECONDS", "3")))
INTERACTIVE_SLOT_WAIT_SECONDS = 1.0
INTERACTIVE_RETRIES = 1

# unreadable: Datei ist kein (lesbares) Bild/Dokument dieser Art - erwartet, kein Fehlerprotokoll.
# too_large: über dem Pixel-/Grössenlimit - erwartet. invalid_format: Format nicht erlaubt (Logo, Asset).
# timeout/crashed: Kindprozess überschritt die Zeit oder starb (Speicher, präparierte Datei).
# busy: alle Plätze belegt. bad_request/internal: Programmierfehler (Fehlerprotokoll).
ERROR_CODES = frozenset({"unreadable", "too_large", "invalid_format", "timeout", "crashed", "busy", "bad_request", "internal"})
EXPECTED_ERRORS = frozenset({"unreadable", "too_large", "invalid_format"})


class ProtocolError(Exception):
    """Rahmen verletzt das Protokoll (Länge, Kopf, Schema)."""


class ParserError(Exception):
    """Basis aller Fehler beim Aufrufer."""

    code = "internal"

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


class ParserRejected(ParserError):
    """Die Datei wurde abgelehnt (unlesbar, zu gross, falsches Format) - erwartet."""


class ParserFailed(ParserError):
    """Die Verarbeitung dieser Datei ist gescheitert (Zeitlimit, Absturz des Kindprozesses)."""


class ParserUnavailable(ParserError):
    """Dienst nicht erreichbar oder ausgelastet - später erneut versuchen, die Datei ist nicht schuld."""


@dataclass
class Reply:
    result: dict[str, Any]
    blobs: list[bytes] = field(default_factory=list)


# ── Werte (EXIF) JSON-sicher übertragen ─────────────────────────────────────────────────────────

_MAX_VALUE_BYTES = 4096
_MAX_VALUE_TEXT = 1024
_MAX_SEQUENCE = 64


def encode_value(value: Any, depth: int = 0) -> Any:
    """EXIF-Werte (int, float, str, bytes, Tupel, IFDRational) in JSON-Werte. Bytes als
    ``{"$b": base64}``, Brüche als float (Nenner 0: None), sonst gekürzter Text."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value if -(2**63) <= value < 2**63 else None
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else None
    if isinstance(value, str):
        return value.replace("\x00", "")[:_MAX_VALUE_TEXT]
    if isinstance(value, (bytes, bytearray)):
        return {"$b": base64.b64encode(bytes(value[:_MAX_VALUE_BYTES])).decode("ascii")}
    if isinstance(value, (tuple, list)) and depth < 3:
        return [encode_value(item, depth + 1) for item in list(value)[:_MAX_SEQUENCE]]
    numerator = getattr(value, "numerator", None)
    denominator = getattr(value, "denominator", None)
    if isinstance(numerator, int) and isinstance(denominator, int):
        return None if denominator == 0 else numerator / denominator
    return str(value)[:_MAX_VALUE_TEXT]


def decode_value(value: Any, depth: int = 0) -> Any:
    """Gegenstück zu ``encode_value``: Listen werden Tupel, ``{"$b": ...}`` wieder Bytes."""
    if isinstance(value, dict):
        raw = value.get("$b")
        if not isinstance(raw, str) or len(raw) > _MAX_VALUE_BYTES * 2:
            return None
        try:
            return base64.b64decode(raw, validate=True)
        except ValueError:
            return None
    if isinstance(value, list) and depth < 3:
        return tuple(decode_value(item, depth + 1) for item in value[:_MAX_SEQUENCE])
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return None


def encode_ifd(mapping: Any, limit: int = 256) -> dict[str, Any]:
    """Ein EXIF-Verzeichnis ({Tag-Nummer: Wert}) als {"<Tag>": Wert}, höchstens ``limit`` Einträge."""
    encoded: dict[str, Any] = {}
    try:
        items = list(dict(mapping).items())
    except Exception:  # noqa: BLE001 - kaputtes Verzeichnis: leer
        return encoded
    for tag, value in items[:limit]:
        if isinstance(tag, int) and 0 <= tag <= 0xFFFF:
            encoded[str(tag)] = encode_value(value)
    return encoded


class RawExif(dict):
    """EXIF beim Aufrufer: verhält sich für die Auswertung wie ``PIL.Image.Exif`` (``get``,
    ``get_ifd``, ``len``), ohne dass dort ein Bild geöffnet wird."""

    def __init__(self, ifd0: dict[int, Any], sub_ifds: dict[int, dict[int, Any]] | None = None) -> None:
        super().__init__(ifd0)
        self._sub_ifds = sub_ifds or {}

    def get_ifd(self, tag: int) -> dict[int, Any]:
        return dict(self._sub_ifds.get(tag, {}))


def decode_ifd(encoded: Any) -> dict[int, Any]:
    if not isinstance(encoded, dict):
        return {}
    decoded: dict[int, Any] = {}
    for key, value in list(encoded.items())[:256]:
        if isinstance(key, str) and key.isdigit():
            decoded[int(key)] = decode_value(value)
    return decoded


def raw_exif_from_result(result: dict[str, Any]) -> RawExif:
    """EXIF aus dem Ergebnis von ``metadata``: IFD0 plus Exif-IFD (0x8769) und GPS-IFD (0x8825)."""
    return RawExif(
        decode_ifd(result.get("ifd0")),
        {0x8769: decode_ifd(result.get("exif_ifd")), 0x8825: decode_ifd(result.get("gps_ifd"))},
    )


# ── Schema ──────────────────────────────────────────────────────────────────────────────────────

_NUMBER = (int, float)


def _is(value: Any, kinds: tuple, *, optional: bool = False) -> bool:
    if value is None:
        return optional
    if isinstance(value, bool) and bool not in kinds:
        return False
    return isinstance(value, kinds)


def _dim(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= 1_000_000


# Je Operation: Pflichtfelder (Name -> Prüfung) und Anzahl Blöcke der Antwort.
_SCHEMAS: dict[str, tuple[dict[str, Any], int]] = {
    "ping": ({"version": lambda v: v == PROTOCOL_VERSION, "landlock": lambda v: isinstance(v, bool), "seccomp": lambda v: isinstance(v, bool)}, 0),
    "probe": ({"format": lambda v: _is(v, (str,)), "width": _dim, "height": _dim, "mode": lambda v: _is(v, (str,))}, 0),
    "metadata": ({
        "width": lambda v: v is None or _dim(v), "height": lambda v: v is None or _dim(v),
        "format": lambda v: _is(v, (str,), optional=True), "ifd0": lambda v: isinstance(v, dict),
        "exif_ifd": lambda v: isinstance(v, dict), "gps_ifd": lambda v: isinstance(v, dict),
        "xmp": lambda v: _is(v, (str,), optional=True), "content_identifier": lambda v: _is(v, (str,), optional=True),
    }, 0),
    "thumbnail": ({"width": _dim, "height": _dim}, 1),
    "phash": ({"hash": lambda v: isinstance(v, str) and 1 <= len(v) <= 64 and all(c in "0123456789abcdef" for c in v)}, 0),
    "quality": ({"sharpness": lambda v: _is(v, _NUMBER, optional=True), "exposure": lambda v: _is(v, _NUMBER, optional=True)}, 0),
    "heic_to_jpeg": ({}, 1),
    "display": ({}, 1),
    "sanitize": ({}, 1),
    "profile_image": ({}, 1),
    "website_logo": ({"width": _dim, "height": _dim}, 1),
    "document_image": ({"extension": lambda v: v in ("png", "jpg"), "width": _dim, "height": _dim}, 1),
    "asset_image": ({"format": lambda v: _is(v, (str,)), "width": _dim, "height": _dim}, 0),
    "connector_preview": ({}, 1),
    "connector_original": ({"mime": lambda v: v in ("image/jpeg", "image/png", "image/webp"), "downscaled": lambda v: isinstance(v, bool)}, 1),
    "duplicate_signature": ({"ratio": lambda v: _is(v, _NUMBER) and 0 < v < 1_000_000}, 1),
    "decode_rgb": ({"width": _dim, "height": _dim}, 1),
}


def validate_result(op: str, result: Any, blobs: list[bytes]) -> None:
    """Wirft ProtocolError, wenn die Antwort nicht dem Schema von ``op`` entspricht."""
    schema = _SCHEMAS.get(op)
    if schema is None:
        raise ProtocolError(f"unbekannte Operation {op!r}")
    fields, blob_count = schema
    if not isinstance(result, dict):
        raise ProtocolError("Ergebnis ist kein Objekt")
    for name, check in fields.items():
        if not check(result.get(name)):
            raise ProtocolError(f"{op}: Feld {name} ungültig")
    if len(blobs) != blob_count:
        raise ProtocolError(f"{op}: {len(blobs)} statt {blob_count} Blöcke")
    if blob_count and not all(blobs):
        raise ProtocolError(f"{op}: leerer Block")
    if op == "decode_rgb" and len(blobs[0]) != result["width"] * result["height"] * 3:
        raise ProtocolError("decode_rgb: Länge passt nicht zu den Abmessungen")
    if op == "duplicate_signature" and len(blobs[0]) != 128 * 128 * 3:
        raise ProtocolError("duplicate_signature: Länge ungültig")


def validate_params(params: Any) -> dict[str, Any]:
    if not isinstance(params, dict) or len(params) > MAX_PARAMS:
        raise ProtocolError("params ungültig")
    for key, value in params.items():
        if not isinstance(key, str) or len(key) > MAX_PARAM_TEXT:
            raise ProtocolError("Parametername ungültig")
        if isinstance(value, str):
            if len(value) > MAX_PARAM_TEXT:
                raise ProtocolError("Parameter zu lang")
        elif not (value is None or isinstance(value, (bool, int, float))):
            raise ProtocolError("Parametertyp ungültig")
    return params


# ── Rahmen ──────────────────────────────────────────────────────────────────────────────────────


def encode_head(header: dict[str, Any], blob_sizes: list[int]) -> bytes:
    """Kennung und Kopf eines Rahmens; die Blöcke folgen unverändert (ohne Kopie anhängbar)."""
    header = dict(header, blobs=list(blob_sizes))
    raw = json.dumps(header, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return MAGIC + struct.pack(">I", len(raw)) + raw


def encode_frame(header: dict[str, Any], blobs: list[bytes] | tuple[bytes, ...] = ()) -> bytes:
    return b"".join([encode_head(header, [len(blob) for blob in blobs]), *blobs])


def _parse_header(raw: bytes, *, max_blob_total: int) -> tuple[dict[str, Any], list[int]]:
    try:
        header = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise ProtocolError("Kopf ist kein JSON") from exc
    if not isinstance(header, dict):
        raise ProtocolError("Kopf ist kein Objekt")
    sizes = header.get("blobs", [])
    if not isinstance(sizes, list) or len(sizes) > MAX_BLOBS or not all(isinstance(size, int) and not isinstance(size, bool) and size >= 0 for size in sizes):
        raise ProtocolError("Blocklängen ungültig")
    if sum(sizes) > max_blob_total:
        raise ProtocolError("Nutzdaten zu gross")
    return header, sizes


def read_exactly(reader, size: int) -> bytearray:
    """``reader(n)`` liefert bis zu n Bytes (b"" am Ende). Liest in einen vorab angelegten Puffer
    (keine Kopie beim Zusammensetzen - grosse Bilder liegen nur einmal im Speicher)."""
    buffer = bytearray(size)
    view = memoryview(buffer)
    position = 0
    while position < size:
        chunk = reader(min(size - position, 1024 * 1024))
        if not chunk:
            raise ProtocolError("Verbindung vorzeitig beendet")
        view[position: position + len(chunk)] = chunk
        position += len(chunk)
    return buffer


def read_header(reader, *, max_header: int, max_blob_total: int) -> tuple[dict[str, Any], list[int]]:
    """Kennung und Kopf lesen; liefert den Kopf und die Längen der folgenden Blöcke."""
    prefix = read_exactly(reader, len(MAGIC) + 4)
    if prefix[: len(MAGIC)] != MAGIC:
        raise ProtocolError("falsche Kennung")
    (header_length,) = struct.unpack(">I", prefix[len(MAGIC):])
    if header_length > max_header:
        raise ProtocolError("Kopf zu gross")
    return _parse_header(read_exactly(reader, header_length), max_blob_total=max_blob_total)


def read_frame(reader, *, max_header: int, max_blob_total: int) -> tuple[dict[str, Any], list[bytes]]:
    header, sizes = read_header(reader, max_header=max_header, max_blob_total=max_blob_total)
    return header, [read_exactly(reader, size) for size in sizes]


def check_request(header: dict[str, Any], blobs: list[bytes]) -> tuple[str, dict[str, Any], bytes]:
    op = header.get("op")
    if op not in OPS:
        raise ProtocolError("unbekannte Operation")
    if header.get("version") != PROTOCOL_VERSION:
        raise ProtocolError("falsche Protokollversion")
    params = validate_params(header.get("params", {}))
    if len(blobs) != 1:
        raise ProtocolError("genau ein Block erwartet")
    return op, params, blobs[0]


def parse_reply(op: str, header: dict[str, Any], blobs: list[bytes]) -> Reply:
    """Antwort prüfen: Fehlercodes in Ausnahmen, Ergebnis gegen das Schema."""
    if header.get("ok") is True:
        result = header.get("result")
        validate_result(op, result, blobs)
        return Reply(result=result, blobs=blobs)
    code = header.get("error")
    if code not in ERROR_CODES:
        raise ProtocolError("unbekannter Fehlercode")
    message = str(header.get("message") or code)[:300]
    if code in EXPECTED_ERRORS:
        raise ParserRejected(code, message)
    if code in ("timeout", "crashed"):
        raise ParserFailed(code, message)
    if code == "busy":
        raise ParserUnavailable(code, message)
    raise ParserError(code, message)


# ── Aufrufer ────────────────────────────────────────────────────────────────────────────────────


def socket_path() -> str:
    return os.environ.get("PARSER_SOCKET_PATH", "").strip() or DEFAULT_SOCKET_PATH


def call_socket(
    op: str, data: bytes, params: dict[str, Any] | None = None, *, path: str | None = None,
    timeout: float | None = None, budget: float | None = None,
) -> Reply:
    """Eine Anfrage an den Parser-Dienst. ParserRejected/ParserFailed/ParserUnavailable/ParserError.
    Höchstens CLIENT_CONCURRENCY gleichzeitig je Prozess; «busy» wird nach BUSY_RETRY_DELAYS erneut
    versucht (nicht bei ``timeout``, z. B. Gesundheitsprüfung: die soll die Lage sofort sehen).
    ``budget`` (Sekunden, interaktive Aufrufe mit optionalem Ergebnis): Gesamtfrist über alle
    Versuche, kurzes Warten auf den Prozess-Platz, höchstens INTERACTIVE_RETRIES erneute Versuche;
    ist sie erschöpft, sofort ParserUnavailable."""
    if op not in OPS:
        raise ValueError(f"unbekannte Operation {op!r}")
    if len(data) > MAX_INPUT_BYTES:
        raise ParserRejected("too_large", "Datei zu gross für die Verarbeitung")
    params = validate_params(dict(params or {}))
    head = encode_head({"version": PROTOCOL_VERSION, "op": op, "params": params}, [len(data)])
    if timeout is not None:
        delays: tuple[float, ...] = ()
    elif budget is not None:
        delays = BUSY_RETRY_DELAYS[:INTERACTIVE_RETRIES]
    else:
        delays = BUSY_RETRY_DELAYS
    final_deadline = time.monotonic() + budget if budget is not None else None
    for attempt in range(len(delays) + 1):
        slot_wait = QUEUE_WAIT_SECONDS
        attempt_timeout = timeout
        if final_deadline is not None:
            remaining = final_deadline - time.monotonic()
            if remaining <= 0:
                raise ParserUnavailable("busy", "Zeitbudget des Aufrufs erschöpft")
            slot_wait = min(INTERACTIVE_SLOT_WAIT_SECONDS, remaining)
        if not _client_slots.acquire(timeout=slot_wait):
            raise ParserUnavailable("busy", "zu viele gleichzeitige Aufträge in diesem Prozess")
        try:
            if final_deadline is not None:
                remaining = final_deadline - time.monotonic()
                if remaining <= 0:
                    raise ParserUnavailable("busy", "Zeitbudget des Aufrufs erschöpft")
                attempt_timeout = remaining if timeout is None else min(timeout, remaining)
            return _call_once(op, head, data, path=path, timeout=attempt_timeout)
        except ParserUnavailable as exc:
            if exc.code != "busy" or attempt >= len(delays):
                raise
        finally:
            _client_slots.release()
        pause = delays[attempt] * random.uniform(0.5, 1.5)  # nosec B311 - Streuung, kein Geheimnis
        if final_deadline is not None and time.monotonic() + pause >= final_deadline:
            raise ParserUnavailable("busy", "Zeitbudget des Aufrufs erschöpft")
        time.sleep(pause)
    raise AssertionError("unreachable")  # pragma: no cover


def _call_once(op: str, head: bytes, data: bytes, *, path: str | None, timeout: float | None) -> Reply:
    deadline_seconds = timeout if timeout is not None else OP_TIMEOUTS[op] + QUEUE_WAIT_SECONDS + 10
    target = path or socket_path()
    started = time.monotonic()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(min(deadline_seconds, 10.0))
            connection.connect(target)
            connection.settimeout(deadline_seconds)
            connection.sendall(head)
            connection.sendall(data)
            connection.shutdown(socket.SHUT_WR)

            def reader(size: int) -> bytes:
                remaining = deadline_seconds - (time.monotonic() - started)
                if remaining <= 0:
                    raise TimeoutError("Parser-Dienst antwortet nicht")
                connection.settimeout(remaining)
                return connection.recv(size)

            header, raw_blobs = read_frame(reader, max_header=MAX_RESPONSE_HEADER_BYTES, max_blob_total=MAX_OUTPUT_BYTES)
            blobs = [bytes(blob) for blob in raw_blobs]
            del raw_blobs
    except (FileNotFoundError, ConnectionRefusedError, ConnectionResetError, BrokenPipeError, PermissionError) as exc:
        raise ParserUnavailable("unavailable", f"Parser-Dienst nicht erreichbar: {type(exc).__name__}") from exc
    except (TimeoutError, socket.timeout) as exc:
        raise ParserUnavailable("unavailable", "Parser-Dienst antwortet nicht rechtzeitig") from exc
    except OSError as exc:
        raise ParserUnavailable("unavailable", f"Parser-Dienst nicht erreichbar: {type(exc).__name__}") from exc
    except ProtocolError as exc:
        raise ParserError("internal", f"Antwort des Parser-Dienstes ungültig: {exc}") from exc
    try:
        return parse_reply(op, header, blobs)
    except ProtocolError as exc:
        raise ParserError("internal", f"Antwort des Parser-Dienstes ungültig: {exc}") from exc
