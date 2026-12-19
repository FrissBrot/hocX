"""Lokale Beleg-OCR (hocX 1.18, Paket 8): Sandbox-Härtung (untrusted Bild-Input) und Golden-Lauf.

- Härtung: unbekanntes Format, leere Datei, beschädigtes Bild und eine «Pixelbombe» (Header mit
  riesigen Abmessungen) werden sauber abgefangen - nie ein Serverfehler, nie ein Wert erfunden.
- Golden: ein lokal gerenderter Beleg wird durch Tesseract gelesen und Betrag/Datum/Lieferant
  korrekt vorgeschlagen (nur wo die lokale Engine installiert ist).
Keine externe KI, nichts wird gespeichert.
"""
from __future__ import annotations

import struct
import zlib
from pathlib import Path

import pytest

import app.documents as _documents
from app.services import finance_receipt_ocr as receipt_ocr
from app.services.documents import landlock
from app.services.documents.ocr import ocr_available

# Der Inline-Weg ist fail-closed auf Landlock (Security-Review): ohne Landlock liefert scan_receipt
# available=False, ohne zu dekodieren - dann sind die OCR-/Härtungsfälle nicht aussagekräftig.
needs_ocr = pytest.mark.skipif(
    not ocr_available() or not landlock.available(),
    reason="Tesseract/Poppler oder Landlock nicht verfügbar",
)

_FONT = Path(_documents.__file__).parent / "fonts" / "Inter-Regular.ttf"


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def _png_with_header(width: int, height: int) -> bytes:
    """Gültig öffnbares PNG mit riesigen IHDR-Abmessungen (winzige Bilddaten): Pillow liest die
    Grösse aus dem Header, ohne die «Pixelbombe» zu dekodieren - genau der Fall, den der Guard abfängt."""
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)  # 8 Bit, Farbtyp 2 (RGB)
    idat = zlib.compress(b"\x00")  # Inhalt egal: beim Öffnen nicht dekodiert
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def test_unsupported_format_rejected():
    with pytest.raises(receipt_ocr.ReceiptOcrError) as exc:
        receipt_ocr.scan_receipt(b"%PDF-not-really", "notes.txt")
    assert exc.value.code == "unsupported_format"


def test_empty_rejected():
    with pytest.raises(receipt_ocr.ReceiptOcrError) as exc:
        receipt_ocr.scan_receipt(b"", "beleg.png")
    assert exc.value.code == "empty"


def test_fail_closed_without_landlock(monkeypatch):
    # Ohne Landlock dekodiert der Inline-Weg nicht (fail-closed): Feature «nicht verfügbar», leer.
    monkeypatch.setattr(receipt_ocr.ocr, "ocr_available", lambda: True)
    monkeypatch.setattr(receipt_ocr.landlock, "available", lambda: False)
    outcome = receipt_ocr.scan_receipt(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32, "beleg.png")
    assert outcome.available is False
    assert outcome.suggestion.amount_rappen is None and outcome.suggestion.vendor is None


@needs_ocr
def test_corrupt_image_yields_empty_suggestion():
    # Gültige PNG-Signatur, danach Müll: unlesbar -> leer, kein Serverfehler.
    outcome = receipt_ocr.scan_receipt(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, "kaputt.png")
    assert outcome.available is True
    assert outcome.suggestion.amount_rappen is None and outcome.suggestion.vendor is None


@needs_ocr
def test_oversized_image_yields_empty_suggestion():
    # 10000x10000 mit unbrauchbaren Bilddaten: dekodiert wird NUR im Landlock-Kindprozess (Parser-
    # Grenze C-06); er liefert keinen Text und keinen Serverfehler -> leere Vorschläge.
    outcome = receipt_ocr.scan_receipt(_png_with_header(10_000, 10_000), "bombe.png")
    assert outcome.available is True
    assert outcome.suggestion.amount_rappen is None and outcome.suggestion.vendor is None


def _render_receipt(lines: list[str]) -> bytes:
    from io import BytesIO

    from PIL import Image, ImageDraw, ImageFont

    font = ImageFont.truetype(str(_FONT), 34)
    image = Image.new("RGB", (720, 60 + 46 * len(lines)), "white")
    draw = ImageDraw.Draw(image)
    for index, line in enumerate(lines):
        draw.text((40, 30 + 46 * index), line, fill="black", font=font)
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


@needs_ocr
def test_golden_rendered_receipt_image():
    if not _FONT.exists():
        pytest.skip("Testschrift fehlt")
    data = _render_receipt([
        "Baeckerei Hugentobler",
        "Datum 15.11.2026",
        "Gipfeli         2.40",
        "Kaffee          4.50",
        "Total CHF       6.90",
    ])
    outcome = receipt_ocr.scan_receipt(data, "beleg.png")
    assert outcome.available is True
    # Betrag exakt (Rappen-Ganzzahl); Datum und Lieferant erkannt.
    assert outcome.suggestion.amount_rappen == 690
    assert outcome.suggestion.date == "2026-11-15"
    assert outcome.suggestion.vendor is not None and "Hugentobler" in outcome.suggestion.vendor


@needs_ocr
def test_golden_rendered_receipt_pdf():
    if not _FONT.exists():
        pytest.skip("Testschrift fehlt")
    from io import BytesIO

    from PIL import Image

    # Gerendertes Beleg-Bild als einseitiges (gescanntes) PDF speichern: Poppler rastert es, Tesseract liest.
    image = Image.open(BytesIO(_render_receipt([
        "Verein Sportclub",
        "Rechnungsdatum 07.10.2026",
        "Mitgliederbeitrag 50.00",
        "Total CHF 50.00",
    ])))
    out = BytesIO()
    image.convert("RGB").save(out, format="PDF", resolution=150.0)
    outcome = receipt_ocr.scan_receipt(out.getvalue(), "beleg.pdf")
    assert outcome.available is True
    assert outcome.suggestion.amount_rappen == 5000
