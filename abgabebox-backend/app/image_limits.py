"""Einheitliches Pixel-Limit vor jeder Bilddekodierung (Security-Audit 2026-11-28, M3/C-02).

Ein stark komprimiertes, riesiges Bild (einfarbiges PNG, wenige hundert KB) belegt beim Dekodieren
mehrere hundert MB. Darum gilt für jede Volldekodierung (Vorschaubild, pHash, Qualitätswerte,
HEIC-Umwandlung, Bilder in Dokumenten) dieselbe Obergrenze. Die Abmessungen stehen nach
``Image.open`` schon fest (nur der Header ist gelesen); ``ensure_decodable`` prüft vor ``load()``.
Reines Metadaten-Lesen (EXIF) dekodiert nicht und bleibt auch für grössere Bilder möglich.

Gleicher Wert in ``backend/app/core/image_limits.py`` (Hauptbackend, bewusst dupliziert wie
PERCEPTUAL_DUPLICATE_THRESHOLD) und im Foto-Worker
(``OPENCV_IO_MAX_IMAGE_PIXELS``, ``photo-analysis-worker/app/__init__.py``).

Zusätzlich setzt ``apply_pillow_limit`` die Pillow-Grenze prozessweit auf denselben Wert: Pillow
bricht dann jedes ``Image.open`` über dem doppelten Wert ab (``DecompressionBombError``, bisher
rund 179 MP) - ein Netz für Stellen ohne eigene Prüfung. Die Pillow-Warnung zwischen einfachem und
doppeltem Wert ist ausgeschaltet; dort entscheidet ``ensure_decodable``.
"""

from __future__ import annotations

import warnings

from PIL import Image

# 80 MP: deckt 48-MP-Handyfotos, Panoramen (~63 MP) und 61-MP-Kameras ab; ein RGB-Bild dieser
# Grösse belegt dekodiert rund 240 MB.
IMAGE_PIXEL_LIMIT = 80_000_000


class ImageTooLarge(ValueError):
    """Bild über dem Pixel-Limit: wird nicht dekodiert (erwartet, kein Fehlerprotokoll)."""


def exceeds_pixel_limit(width: int, height: int, *, limit: int = IMAGE_PIXEL_LIMIT) -> bool:
    return width * height > limit


def ensure_decodable(image: Image.Image, *, limit: int = IMAGE_PIXEL_LIMIT) -> Image.Image:
    """Nach ``Image.open`` und vor jeder Dekodierung aufrufen."""
    width, height = image.size
    if exceeds_pixel_limit(width, height, limit=limit):
        raise ImageTooLarge(f"Bild zu gross ({width}x{height} Pixel, Grenze {limit // 1_000_000} MP)")
    return image


def apply_pillow_limit() -> None:
    Image.MAX_IMAGE_PIXELS = IMAGE_PIXEL_LIMIT
    warnings.filterwarnings("ignore", category=Image.DecompressionBombWarning)
