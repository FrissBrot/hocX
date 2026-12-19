"""Lokale Beleg-OCR (hocX 1.18, Paket 8) - NUR zur Vorbefüllung von Buchungsfeldern.

Ein hochgeladenes Beleg-Foto/-PDF wird **rein lokal** ausgelesen (Betrag, Datum, Lieferant). Keine
externe KI, kein Claude, nichts verlässt den Server (Regel «kein Claude in Prod», «OCR lokal»). Die
Werte sind Vorschläge: der Nutzer bestätigt/korrigiert, hocX rechnet und bucht - nie das Modell.

Sicherheit (untrusted Bild-/PDF-Input):
- Die eigentliche Erkennung läuft wie der Dokument-OCR-Fallback (``documents/ocr.py``) in einem
  **abgeschotteten Kindprozess** über ``documents/sandbox.run`` (Landlock wo vorhanden, rlimits für
  CPU/Speicher/Dateigrösse, Wanduhr-Timeout mit SIGKILL, bereinigte Umgebung ohne Secrets, eigener
  leerer Arbeitsordner, kein Netz). Tesseract/Poppler sind bereits im Image.
- Bilder: vor der Weitergabe wird nur der **Header** gelesen und gegen das zentrale Pixel-Limit
  geprüft (``image_limits.ensure_decodable`` - Schutz vor der «Pixelbombe», Security-Audit M3); PDFs
  rastert Poppler im Sandbox-Kindprozess (gleiches Muster wie ``documents/ocr.py``).
- HEIC/HEIF wird wie beim Beleg-Upload zu JPEG gewandelt und Standortdaten werden entfernt
  (``finance_receipt_service._prepare``). Format-Whitelist = dieselbe wie der Beleg-Upload.
- Nichts wird gespeichert (on-demand, transient) -> keine Migration, keine neue Tabelle.
- Fehler werden sauber abgefangen: unlesbar/zu gross/Timeout ergibt «nichts erkannt» (leere
  Vorschläge), nie einen Serverfehler mit Dateiinhalt.
"""

from __future__ import annotations

import io
import logging
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from app.core.image_limits import ImageTooLarge, ensure_decodable
from app.services.documents import landlock, ocr, sandbox
from app.services.finance_receipt_extract import ReceiptSuggestion, extract_fields

_logger = logging.getLogger(__name__)

# PDF-Belege sind praktisch immer eine Seite; mehr als drei zu rastern lohnt nicht und begrenzt die Last.
MAX_PDF_PAGES = 3
OCR_TIMEOUT_SECONDS = 25.0
OCR_MEMORY_BYTES = 512 * 1024 * 1024
# OCR ist CPU-intensiv: höchstens zwei gleichzeitige Läufe (wie der camt-Import).
MAX_CONCURRENT_OCR = 2
_SLOT_WAIT_SECONDS = 2.0
# stdout je Tesseract-Lauf: reiner Text, grosszügig begrenzt.
_TEXT_CAPTURE = sandbox.CaptureLimits(stdout_bytes=2 * 1024 * 1024, stderr_bytes=8 * 1024)

_slots = threading.BoundedSemaphore(MAX_CONCURRENT_OCR)

# Suffix für den Arbeitsordner je Bildtyp (Poppler/Leptonica erkennen am Inhalt, das Suffix ist nur Hygiene).
_IMAGE_SUFFIX = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}


class ReceiptOcrError(ValueError):
    """Erwartete Ablehnung (ValueError-Konvention: kein Eintrag im Fehlerprotokoll)."""

    def __init__(self, code: str, status_code: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code


@dataclass(frozen=True)
class ReceiptScanOutcome:
    """Ergebnis eines Scans: ``available`` False, wenn die lokale OCR-Engine fehlt (dann leer)."""

    available: bool
    suggestion: ReceiptSuggestion


def _limits() -> sandbox.Limits:
    return sandbox.Limits(timeout_seconds=OCR_TIMEOUT_SECONDS, memory_bytes=OCR_MEMORY_BYTES)


def _tesseract_text(image_path: Path, *, work_dir: Path, languages: str) -> str:
    result = sandbox.run(
        ["tesseract", str(image_path), "stdout", "-l", languages, "--psm", "6"],
        work_dir=work_dir,
        limits=_limits(),
        capture=_TEXT_CAPTURE,
        confine=sandbox.TOOL_CONFINEMENT,
    )
    return result.stdout.decode("utf-8", "replace")


def _ocr_image(data: bytes, mime: str, *, work_dir: Path, languages: str) -> str:
    # Nur den Header lesen und gegen das Pixel-Limit prüfen (keine Volldekodierung im Webprozess);
    # die eigentliche Dekodierung macht Tesseract/Leptonica im Sandbox-Kindprozess.
    try:
        with Image.open(io.BytesIO(data)) as image:
            ensure_decodable(image)
    except (ImageTooLarge, Image.DecompressionBombError) as exc:
        # Über dem Pixel-Limit (Security-Audit M3): weder der eigene Guard noch Pillows Netz
        # dekodieren die «Pixelbombe».
        raise ReceiptOcrError("image_too_large") from exc
    except Exception:  # noqa: BLE001 - beschädigt/unlesbar trotz passender Magic-Bytes
        # Kein Vorschlag (nichts erfunden), kein Serverfehler mit Dateiinhalt.
        _logger.info("Beleg-OCR: Bild nicht erkennbar")
        return ""
    source = work_dir / f"input{_IMAGE_SUFFIX.get(mime, '.img')}"
    source.write_bytes(data)
    return _tesseract_text(source, work_dir=work_dir, languages=languages)


def _ocr_pdf(data: bytes, *, work_dir: Path, languages: str) -> str:
    source = work_dir / "input.pdf"
    source.write_bytes(data)
    pages_dir = work_dir / "pages"
    pages_dir.mkdir(exist_ok=True)
    sandbox.run(
        ["pdftoppm", "-r", str(ocr.RENDER_DPI), "-gray", "-f", "1", "-l", str(MAX_PDF_PAGES), str(source), str(pages_dir / "page")],
        work_dir=work_dir,
        limits=_limits(),
        capture=sandbox.CaptureLimits(stdout_bytes=1024, stderr_bytes=8 * 1024),
        confine=sandbox.TOOL_CONFINEMENT,
    )
    texts: list[str] = []
    for image in sorted(pages_dir.glob("page*.pgm")):
        texts.append(_tesseract_text(image, work_dir=work_dir, languages=languages))
        image.unlink(missing_ok=True)
    return "\n".join(texts)


def scan_receipt(data: bytes, filename: str) -> ReceiptScanOutcome:
    """Beleg (Bild oder PDF) lokal auslesen und Felder vorschlagen. Blockiert (Sandbox-Kindprozess);
    der Aufrufer ruft im Worker-Thread. Unbekanntes Format -> ``ReceiptOcrError``; unlesbar, zu gross
    oder Timeout -> leere Vorschläge (nichts erfunden)."""
    from app.services import finance_receipt_service as receipts

    if not data:
        raise ReceiptOcrError("empty")
    mime = receipts.receipt_mime(data, filename)
    if mime is None:
        raise ReceiptOcrError("unsupported_format")
    # Dieser Weg läuft NICHT im abgeschotteten Worker, sondern inline im Webprozess (mit Secrets und
    # Netz). Darum werden die externen Dekoder (Poppler/Tesseract) hier nur mit Landlock FAIL-CLOSED
    # gestartet (anders als der Dokument-Worker, der ohne Landlock auf rlimits zurückfällt): ohne
    # Landlock keine Belegerkennung (Feature «nicht verfügbar»), damit ein möglicher RCE im Dekoder
    # nie unbeschränkt an /run/secrets käme. Security-Review PR #577 (Audit-Kontrolle C-06).
    if not ocr.ocr_available() or not landlock.available():
        return ReceiptScanOutcome(available=False, suggestion=ReceiptSuggestion())

    # HEIC -> JPEG und Standortdaten entfernen (gleiche Vorbereitung wie der Beleg-Upload).
    name, prepared = receipts._prepare(filename, data)
    effective_mime = receipts.receipt_mime(prepared, name) or mime
    is_pdf = effective_mime == "application/pdf"

    if not _slots.acquire(timeout=_SLOT_WAIT_SECONDS):
        raise ReceiptOcrError("busy", status_code=503)
    try:
        languages = ocr._languages()
        with tempfile.TemporaryDirectory(prefix="hocx-receipt-ocr-") as tmp:
            work_dir = Path(tmp)
            try:
                if is_pdf:
                    text = _ocr_pdf(prepared, work_dir=work_dir, languages=languages)
                else:
                    text = _ocr_image(prepared, effective_mime, work_dir=work_dir, languages=languages)
            except ReceiptOcrError:
                raise
            except (sandbox.SandboxError, OSError) as exc:
                # Unlesbarer/zu grosser Beleg, Timeout, SIGKILL durch rlimit: kein Vorschlag, kein Fehler.
                _logger.info("Beleg-OCR: nicht lesbar (%s)", type(exc).__name__)
                return ReceiptScanOutcome(available=True, suggestion=ReceiptSuggestion())
    finally:
        _slots.release()
    return ReceiptScanOutcome(available=True, suggestion=extract_fields(text))
