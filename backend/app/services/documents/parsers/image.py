"""Aufbereitung von Bildern für die Texterkennung (hocX 1.19, Paket B).

Läuft nur im Sandbox-Kindprozess (sandbox_entry.py ``prepare-image``, Landlock + rlimits) - nie im
Webprozess oder im document-worker selbst (Parser-Grenze C-06). Dekodiert JPEG/PNG/WebP und
HEIC/HEIF (pillow-heif), dreht nach EXIF-Ausrichtung (Handyfotos), wandelt in Graustufen und
verkleinert sehr grosse Bilder. Ergebnis ist ein PNG, das Tesseract danach liest.
"""

from __future__ import annotations

import io

# Grösster Bildinhalt, der überhaupt dekodiert wird (Pixelbombe -> Fehler statt Speicher). Das
# Speicher-rlimit des Kindprozesses bleibt die zweite Grenze.
MAX_PIXELS = 50_000_000
# Längste Kante für die Erkennung: 4000 px reichen für eine A4-Seite (~340 dpi) und begrenzen
# Laufzeit und Speicher von Tesseract.
MAX_EDGE = 4000


def prepare_image(data: bytes) -> bytes:
    from PIL import Image, ImageOps

    try:
        import pillow_heif

        pillow_heif.register_heif_opener()
    except ImportError:  # pragma: no cover - ohne pillow-heif nur JPEG/PNG/WebP
        pass
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    with Image.open(io.BytesIO(data)) as image:
        width, height = image.size
        if width * height > MAX_PIXELS:
            raise ValueError("image_too_large")
        image.draft("L", (MAX_EDGE, MAX_EDGE))
        prepared = ImageOps.exif_transpose(image).convert("L")
    if max(prepared.size) > MAX_EDGE:
        prepared.thumbnail((MAX_EDGE, MAX_EDGE))
    output = io.BytesIO()
    prepared.save(output, format="PNG")
    return output.getvalue()
