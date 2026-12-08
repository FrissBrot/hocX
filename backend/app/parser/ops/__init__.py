"""Operationen des Parser-Dienstes. Nur ``app.parser`` importiert dieses Paket (Prüfung:
scripts/check-parser-boundary.py) - alle anderen Module rufen ``app.parser.client``."""

from __future__ import annotations

from typing import Any

from app.parser.ops.images import DECODE_ERRORS, IMAGE_OPS, ImageTooLarge, OpError


def _registry() -> dict[str, Any]:
    from app.parser.ops.documents import DOCUMENT_OPS
    from app.parser.ops.privacy import PRIVACY_OPS

    return {**IMAGE_OPS, **PRIVACY_OPS, **DOCUMENT_OPS}


def run(op: str, params: dict[str, Any], data: bytes) -> tuple[dict[str, Any], list[bytes]]:
    """Führt eine Operation aus. Erwartete Fehler als OpError mit Code (unreadable, too_large,
    invalid_format, bad_request); alles andere wirft weiter (der Kindprozess meldet «internal»)."""
    handler = _registry().get(op)
    if handler is None:
        raise OpError("bad_request", "unbekannte Operation")
    try:
        return handler(data, params)
    except OpError:
        raise
    except ImageTooLarge as exc:
        raise OpError("too_large", "Bild über dem Pixel-Limit") from exc
    except MemoryError as exc:
        raise OpError("too_large", "Speichergrenze überschritten") from exc
    except DECODE_ERRORS as exc:
        raise OpError("unreadable", type(exc).__name__) from exc
    except Exception as exc:
        # python-docx/pdfminer werfen eigene Typen (PackageNotFoundError, PDFSyntaxError, ...)
        if op == "word_import":
            raise OpError("unreadable", type(exc).__name__) from exc
        raise
