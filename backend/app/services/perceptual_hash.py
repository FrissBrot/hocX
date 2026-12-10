"""Eine Definition des Wahrnehmungs-Hashs (pHash) für Duplikatwarnung, «Ähnliche» und die
Live-Photo-Prüfung - auf einem bereits geöffneten PIL-Bild. Öffnet selbst nie eine Datei: Uploads
dekodiert der Parser-Dienst (app/parser/ops/images.py, Operation ``phash``), die Live-Photo-Prüfung
hasht ein von ffmpeg in der Sandbox erzeugtes Standbild (services/live_pair_check.py)."""

from __future__ import annotations

import imagehash
from PIL import Image, ImageChops, ImageOps

# Ein Rand gilt nur als "Letterbox", wenn er (fast) schwarz oder (fast) weiss ist - ein
# dunkler Himmel in der Bildecke darf nicht als Rand weggeschnitten werden.
_BORDER_COLOR_TOLERANCE = 24
_BORDER_MIN_CONTENT_FRACTION = 0.4
_BORDER_EDGE_MIN_CONTENT_FRACTION = 0.5


def _crop_uniform_border(image: Image.Image) -> Image.Image:
    """Schneidet einen einfarbigen schwarzen/weissen Rand ab (Screenshots, Story-/Letterbox-
    Exporte). Ohne das hasht dasselbe Foto mit Rahmen völlig anders als das Original (Hamming-
    Distanz ~20 statt <5), weil der pHash das Gesamtbild auf 32x32 herunterrechnet. Schneidet nichts
    ab, wenn die vier Ecken nicht dieselbe Randfarbe haben oder zu wenig Inhalt übrig bliebe."""
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    width, height = rgb.size
    corners = [rgb.getpixel(xy) for xy in ((0, 0), (width - 1, 0), (0, height - 1), (width - 1, height - 1))]
    background = corners[0]
    if any(max(abs(a - b) for a, b in zip(corner, background)) > _BORDER_COLOR_TOLERANCE for corner in corners):
        return rgb
    if not (max(background) <= _BORDER_COLOR_TOLERANCE or min(background) >= 255 - _BORDER_COLOR_TOLERANCE):
        return rgb
    diff = ImageChops.difference(rgb, Image.new("RGB", rgb.size, background)).convert("L")
    mask = diff.point(lambda value: 255 if value > _BORDER_COLOR_TOLERANCE else 0)
    box = mask.getbbox()
    if box is None:
        return rgb
    if (box[2] - box[0]) * (box[3] - box[1]) < _BORDER_MIN_CONTENT_FRACTION * width * height:
        return rgb
    if not _box_edges_are_content(mask, box):
        return rgb
    return rgb.crop(box)


def _box_edges_are_content(mask: Image.Image, box: tuple[int, int, int, int]) -> bool:
    left, top, right, bottom = box
    edges = ((left, top, right, top + 1), (left, bottom - 1, right, bottom), (left, top, left + 1, bottom), (right - 1, top, right, bottom))
    for edge in edges:
        strip = mask.crop(edge)
        length = strip.width * strip.height
        if strip.histogram()[255] < _BORDER_EDGE_MIN_CONTENT_FRACTION * length:
            return False
    return True


def perceptual_hash_of_image(image: Image.Image) -> imagehash.ImageHash:
    """pHash dessen, was die Person sieht: EXIF-Drehung angewendet (ein Handyfoto speichert die
    Pixel quer mit Ausrichtungs-Tag) und ein einfarbiger Rand abgeschnitten. Ohne Drehung keine
    zusätzliche Kopie des Bildes (gleiches Ergebnis, weniger Speicher)."""
    try:
        orientation = image.getexif().get(0x0112, 1)
    except Exception:  # noqa: BLE001 - kaputtes EXIF: wie exif_transpose ungedreht
        orientation = 1
    upright = ImageOps.exif_transpose(image) if orientation not in (None, 1) else image
    return imagehash.phash(_crop_uniform_border(upright))
