"""Terminliste aus einem Bild oder PDF lokal lesen (1.19 I3, Konzept «Import über den Assistenten» 1.3/2.2).

Ablauf, alles in abgeschotteten Kindprozessen (``documents/sandbox.run``), nichts im Webprozess dekodiert
(Parser-Grenze C-06), nichts gespeichert, keine KI:

1. **Prüfen:** Magic-Bytes (JPEG, PNG, WebP, GIF, HEIC/HEIF oder PDF), höchstens ``MAX_IMAGE_BYTES``, PDF
   höchstens ``MAX_PDF_PAGES`` Seiten.
2. **Bild aufbereiten** (Paket B+, Migration 1980): dekodieren inkl. HEIC und EXIF-Drehung, Graustufen,
   verkleinern, Rand erkennen, entzerren, zuschneiden (``prepare-image`` unter ``PARSER_CONFINEMENT``).
   PDF-Seiten rendert Poppler.
3. **Tesseract mit Wortpositionen** (``tsv``, ``--psm 6``) je Seite.
4. **Zeilen/Spalten** daraus (``ocr_layout``), dann die freie Deutung (I2, ``event_free_import``); Zeilen
   mit tiefer Sicherheit werden «unsicher».

Wie die Beleg-OCR (``finance_receipt_ocr``): dieser Weg läuft inline im Webprozess, darum nur mit Landlock
(fail-closed); höchstens ``MAX_CONCURRENT`` Läufe gleichzeitig.
"""
from __future__ import annotations

import json
import logging
import re
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from app.services.documents import landlock, ocr, ocr_layout, sandbox

MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_PDF_PAGES = 3
# Erkannte Zeilen aus einem Bild (Konzept 2.6): mehr liest hocX nicht als Terminliste
MAX_IMAGE_ROWS = 150
# Weniger Wörter: «Ich konnte nur wenig lesen»
FEW_WORDS = 12
TIMEOUT_SECONDS = 25.0
# Gesamtbudget je Anfrage über alle Kindprozesse (Security-Review I3): belegt einen Slot höchstens so lange
TOTAL_BUDGET_SECONDS = 40.0
MEMORY_BYTES = 768 * 1024 * 1024
# Zwischendateien (gerasterte Seiten, aufbereitete Bilder) je Kindprozess
FILE_SIZE_BYTES = 64 * 1024 * 1024
# Längste Kante gerasterter PDF-Seiten (wie die Bildaufbereitung)
PDF_MAX_EDGE = 4000
MAX_META_BYTES = 64 * 1024
MAX_CONCURRENT = 2
_SLOT_WAIT_SECONDS = 2.0
_TSV_CAPTURE = sandbox.CaptureLimits(stdout_bytes=4 * 1024 * 1024, stderr_bytes=8 * 1024)
_slots = threading.BoundedSemaphore(MAX_CONCURRENT)
_logger = logging.getLogger(__name__)
_IMAGE_SUFFIX = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif", "image/heic": ".heic", "image/heif": ".heif"}


class ImageImportError(ValueError):
    """Erwartete Ablehnung (kein Eintrag im Fehlerprotokoll): ``code`` für die Antwort."""

    def __init__(self, code: str, status_code: int = 400, **params) -> None:
        super().__init__(code)
        self.code = code
        self.status_code = status_code
        self.params = params

    def detail(self) -> dict:
        return {"code": self.code, "message": self.code, "params": dict(self.params)}


@dataclass
class ImageReading:
    layout: ocr_layout.Layout
    pages: int
    cropped: bool

    def summary(self) -> dict:
        return {
            "words": self.layout.words, "mean_confidence": self.layout.mean_confidence, "pages": self.pages,
            "cropped": self.cropped, "is_table": self.layout.is_table, "few_words": self.layout.words < FEW_WORDS,
        }


def image_mime(content: bytes, filename: str | None) -> str | None:
    """Magic-Byte-Prüfung: Bild (wie Beleg-Upload, inkl. HEIC) oder PDF; sonst None."""
    from app.services.upload_pipeline import _sniff_document_mime, _sniff_image_mime

    if content.startswith(b"%PDF-"):
        # Der Typ kommt aus dem Inhalt; der Dateiname der Person spielt keine Rolle (Security-Review I3)
        mime = _sniff_document_mime(content, "liste.pdf")
        return mime if mime == "application/pdf" else None
    mime = _sniff_image_mime(content)
    return mime if mime in _IMAGE_SUFFIX else None


def is_image_or_pdf(content: bytes, filename: str | None) -> bool:
    return image_mime(content, filename) is not None


def available() -> bool:
    return ocr.ocr_available() and landlock.available()


class _Budget:
    """Restzeit der Anfrage: jeder Kindprozess bekommt höchstens die Restzeit als Zeitlimit."""

    def __init__(self) -> None:
        self.deadline = time.monotonic() + TOTAL_BUDGET_SECONDS

    def limits(self) -> sandbox.Limits:
        remaining = self.deadline - time.monotonic()
        if remaining < 1:
            raise sandbox.SandboxTimeout("budget")
        return sandbox.Limits(timeout_seconds=min(TIMEOUT_SECONDS, remaining), memory_bytes=MEMORY_BYTES, file_size_bytes=FILE_SIZE_BYTES)


def _tsv(image: Path, *, work_dir: Path, languages: str, budget: _Budget) -> str:
    result = sandbox.run(
        ["tesseract", str(image), "stdout", "-l", languages, "--psm", "6", "tsv"],
        work_dir=work_dir, limits=budget.limits(), capture=_TSV_CAPTURE, confine=sandbox.TOOL_CONFINEMENT,
    )
    return result.stdout.decode("utf-8", "replace")


def _read_image(data: bytes, mime: str, *, work_dir: Path, languages: str, budget: _Budget) -> tuple[list[ocr_layout.Word], bool]:
    source = work_dir / f"input{_IMAGE_SUFFIX[mime]}"
    source.write_bytes(data)
    mode_file = work_dir / "crop-mode.json"
    mode_file.write_text(json.dumps("auto"), encoding="utf-8")
    sandbox.run(
        sandbox.python_entry_args("prepare-image", str(source), str(work_dir), str(mode_file)),
        work_dir=work_dir, limits=budget.limits(), capture=sandbox.CaptureLimits(stdout_bytes=1024, stderr_bytes=8 * 1024),
        confine=sandbox.PARSER_CONFINEMENT,
    )
    source.unlink(missing_ok=True)
    meta_file = work_dir / "crop.json"
    # Ausgabe des Kindprozesses nur begrenzt und geprüft übernehmen (Verteidigung in der Tiefe)
    meta = json.loads(meta_file.read_text(encoding="utf-8")) if meta_file.stat().st_size <= MAX_META_BYTES else {}
    if not isinstance(meta, dict):
        meta = {}
    cropped = work_dir / "cropped.png"
    target = cropped if cropped.exists() else work_dir / "prepared.png"
    words = ocr_layout.parse_tsv(_tsv(target, work_dir=work_dir, languages=languages, budget=budget))
    if cropped.exists() and len(words) < FEW_WORDS:
        # Zuschnitt hat vermutlich den falschen Rand gefunden: ganzes Bild versuchen
        whole = ocr_layout.parse_tsv(_tsv(work_dir / "prepared.png", work_dir=work_dir, languages=languages, budget=budget))
        if len(whole) > len(words):
            return whole, False
    return words, bool(meta.get("applied"))


def _read_pdf(data: bytes, *, work_dir: Path, languages: str, budget: _Budget) -> tuple[list[ocr_layout.Word], int]:
    source = work_dir / "input.pdf"
    source.write_bytes(data)
    pages_dir = work_dir / "pages"
    pages_dir.mkdir(exist_ok=True)
    # Seitenzahl und -grösse zuerst (pdfinfo, ohne zu rastern): zu viele Seiten ablehnen, die Auflösung so
    # wählen, dass die längste Kante höchstens PDF_MAX_EDGE Pixel hat (riesige Seiten, Security-Review I3)
    info = sandbox.run(
        ["pdfinfo", "-f", "1", "-l", str(MAX_PDF_PAGES), str(source)],
        work_dir=work_dir, limits=budget.limits(), capture=sandbox.CaptureLimits(stdout_bytes=64 * 1024, stderr_bytes=8 * 1024),
        confine=sandbox.TOOL_CONFINEMENT,
    ).stdout.decode("utf-8", "replace")
    page_count = re.search(r"^Pages:\s+(\d+)", info, re.MULTILINE)
    if page_count is not None and int(page_count.group(1)) > MAX_PDF_PAGES:
        raise ImageImportError("free_import_pdf_too_many_pages", max=MAX_PDF_PAGES)
    sizes = [max(float(width), float(height)) for width, height in re.findall(r"size:\s+([\d.]+) x ([\d.]+) pts", info)]
    longest = max(sizes, default=842.0)
    dpi = max(30, min(ocr.RENDER_DPI, int(PDF_MAX_EDGE * 72 / longest))) if longest > 0 else ocr.RENDER_DPI
    sandbox.run(
        ["pdftoppm", "-r", str(dpi), "-gray", "-f", "1", "-l", str(MAX_PDF_PAGES + 1), str(source), str(pages_dir / "page")],
        work_dir=work_dir, limits=budget.limits(), capture=sandbox.CaptureLimits(stdout_bytes=1024, stderr_bytes=8 * 1024),
        confine=sandbox.TOOL_CONFINEMENT,
    )
    numbered = [(match, path) for path in pages_dir.iterdir() if (match := re.fullmatch(r"page-(\d+)\.pgm", path.name))]
    pages = [path for _match, path in sorted(numbered, key=lambda item: int(item[0].group(1)))]
    if len(pages) > MAX_PDF_PAGES:
        raise ImageImportError("free_import_pdf_too_many_pages", max=MAX_PDF_PAGES)
    words: list[ocr_layout.Word] = []
    for index, page in enumerate(pages):
        words += ocr_layout.parse_tsv(_tsv(page, work_dir=work_dir, languages=languages, budget=budget), page_offset=index * 1000)
        page.unlink(missing_ok=True)
    return words, len(pages)


def read(data: bytes, filename: str | None) -> ImageReading:
    """Bild/PDF lesen und Zeilen/Spalten bilden. Blockiert (Kindprozesse); der Aufrufer ruft im Worker-
    Thread. Unbekanntes Format, zu gross, zu viele Seiten, ausgelastet oder ohne lokale Erkennung →
    ``ImageImportError``. Unlesbar/Zeitlimit → leeres Ergebnis (nichts erfunden)."""
    if not data:
        raise ImageImportError("tabular_empty")
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageImportError("free_import_image_too_large", status_code=413, max_mb=MAX_IMAGE_BYTES // 1024 // 1024)
    mime = image_mime(data, filename)
    if mime is None:
        raise ImageImportError("free_import_image_unsupported")
    if not available():
        # Inline im Webprozess nur mit Landlock (Security-Review PR #577, C-06): sonst «nicht verfügbar»
        raise ImageImportError("free_import_ocr_unavailable", status_code=503)
    if not _slots.acquire(timeout=_SLOT_WAIT_SECONDS):
        raise ImageImportError("free_import_ocr_busy", status_code=503)
    try:
        languages = ocr._languages()
        budget = _Budget()
        with tempfile.TemporaryDirectory(prefix="hocx-event-image-") as tmp:
            work_dir = Path(tmp)
            try:
                if mime == "application/pdf":
                    words, pages = _read_pdf(data, work_dir=work_dir, languages=languages, budget=budget)
                    cropped = False
                else:
                    words, cropped = _read_image(data, mime, work_dir=work_dir, languages=languages, budget=budget)
                    pages = 1
            except ImageImportError:
                raise
            except (sandbox.SandboxError, OSError, ValueError, RecursionError, AttributeError, TypeError) as exc:
                # Unlesbar, Pixelbombe (Speicher-rlimit), Zeitlimit: nichts erkannt, kein Serverfehler. Nur die
                # Art des Fehlers protokollieren, nie Inhalte (dauerhafte Ausfälle bleiben so sichtbar).
                _logger.warning("Bild-Import: Texterkennung ohne Ergebnis (%s)", type(exc).__name__)
                words, pages, cropped = [], 1, False
        # Zeilen/Spalten noch im Slot bilden (begrenzte Nebenläufigkeit auch für diese Rechnung)
        layout = ocr_layout.build_layout(words)
    finally:
        _slots.release()
    if len(layout.grid) > MAX_IMAGE_ROWS:
        raise ImageImportError("free_import_image_too_many_rows", max=MAX_IMAGE_ROWS)
    return ImageReading(layout=layout, pages=pages, cropped=cropped)
