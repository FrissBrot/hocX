"""Aufbereitung von Bildern für die Texterkennung (hocX 1.19, Pakete B und B+).

Läuft nur im Sandbox-Kindprozess (sandbox_entry.py ``prepare-image``, Landlock + rlimits) - nie im
Webprozess oder im document-worker selbst (Parser-Grenze C-06). Dekodiert JPEG/PNG/WebP und
HEIC/HEIF (Pillow, pillow-heif), dreht nach EXIF-Ausrichtung (Handyfotos), wandelt in Graustufen und
verkleinert sehr grosse Bilder. Ergebnis ist ein PNG, das Tesseract danach liest.

Zuschnitt/Entzerrung (B+): OpenCV sucht auf dem bereits dekodierten Graustufenbild (kein
``cv2.imdecode``) das grösste konvexe Viereck - den Rand eines Belegs bzw. einer Seite -, entzerrt es
perspektivisch und schneidet zu. Das Ergebnis ist nur ein **Vorschlag** für die Erkennung: das
Original bleibt unverändert, die Person kann den Vorschlag übernehmen, die Ecken anpassen oder ihn
verwerfen (``mode``).
"""

from __future__ import annotations

import io
import json
from dataclasses import dataclass
from pathlib import Path

# Grösster Bildinhalt, der überhaupt dekodiert wird (Pixelbombe -> Fehler statt Speicher). Das
# Speicher-rlimit des Kindprozesses bleibt die zweite Grenze.
MAX_PIXELS = 50_000_000
# Längste Kante für die Erkennung: 4000 px reichen für eine A4-Seite (~340 dpi) und begrenzen
# Laufzeit und Speicher von Tesseract.
MAX_EDGE = 4000
# Erkennung der Ränder auf einer verkleinerten Fassung (schnell, robuster gegen Bildrauschen)
DETECT_EDGE = 1000
# Viereck muss mindestens so viel vom Bild bedecken (sonst eher ein Detail im Bild) und darf nicht
# praktisch das ganze Bild sein (dann gibt es nichts zuzuschneiden)
MIN_AREA = 0.2
MAX_AREA = 0.97
# Vorschaubild des Zuschnitts für die Anzeige
PREVIEW_EDGE = 1600


@dataclass(frozen=True)
class Quad:
    """Ecken im Uhrzeigersinn ab oben links, relativ zur Bildgrösse (0..1)."""

    corners: tuple[tuple[float, float], ...]
    confidence: float

    def as_json(self) -> dict:
        return {"corners": [[round(x, 4), round(y, 4)] for x, y in self.corners], "confidence": round(self.confidence, 3)}


def _decode(data: bytes):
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
    return prepared


def _png(image) -> bytes:
    output = io.BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def prepare_image(data: bytes) -> bytes:
    return _png(_decode(data))


def order_corners(points) -> list[tuple[float, float]]:
    """Oben links, oben rechts, unten rechts, unten links (Summe/Differenz der Koordinaten)."""
    import numpy as np

    pts = np.asarray(points, dtype="float64").reshape(4, 2)
    total = pts.sum(axis=1)
    diff = pts[:, 1] - pts[:, 0]
    ordered = [pts[np.argmin(total)], pts[np.argmin(diff)], pts[np.argmax(total)], pts[np.argmax(diff)]]
    return [(float(x), float(y)) for x, y in ordered]


def valid_corners(corners) -> bool:
    """Vier verschiedene Punkte in 0..1, konvex und mit Fläche - für vorgeschlagene wie für von Hand
    angepasste Ecken."""
    import numpy as np

    try:
        pts = np.asarray(corners, dtype="float64").reshape(4, 2)
    except (TypeError, ValueError):
        return False
    if not np.isfinite(pts).all() or (pts < 0).any() or (pts > 1).any():
        return False
    signs = []
    for index in range(4):
        a, b, c = pts[index], pts[(index + 1) % 4], pts[(index + 2) % 4]
        signs.append(np.sign((b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])))
    area = 0.5 * abs(sum(pts[i][0] * pts[(i + 1) % 4][1] - pts[(i + 1) % 4][0] * pts[i][1] for i in range(4)))
    return bool(all(sign == signs[0] and sign != 0 for sign in signs) and area >= 0.01)


def detect_quad(gray) -> Quad | None:
    """Grösstes konvexes Viereck (Belegrand) im Graustufenbild (numpy uint8), sonst None."""
    import cv2
    import numpy as np

    height, width = gray.shape[:2]
    scale = min(1.0, DETECT_EDGE / max(height, width))
    small = cv2.resize(gray, (max(1, round(width * scale)), max(1, round(height * scale))), interpolation=cv2.INTER_AREA) if scale < 1 else gray
    blurred = cv2.GaussianBlur(small, (5, 5), 0)
    image_area = float(small.shape[0] * small.shape[1])
    edges = cv2.dilate(cv2.Canny(blurred, 50, 150), np.ones((3, 3), np.uint8), iterations=2)
    _threshold, otsu = cv2.threshold(blurred, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    best: tuple[float, object, float] | None = None
    for mask, retrieval in ((edges, cv2.RETR_LIST), (otsu, cv2.RETR_EXTERNAL)):
        contours, _hierarchy = cv2.findContours(mask, retrieval, cv2.CHAIN_APPROX_SIMPLE)
        for contour in sorted(contours, key=cv2.contourArea, reverse=True)[:10]:
            perimeter = cv2.arcLength(contour, True)
            approx = cv2.approxPolyDP(contour, 0.02 * perimeter, True)
            if len(approx) != 4 or not cv2.isContourConvex(approx):
                continue
            ratio = cv2.contourArea(approx) / image_area
            if not MIN_AREA <= ratio <= MAX_AREA:
                continue
            hull = cv2.contourArea(cv2.convexHull(contour)) or 1.0
            # Wie gut das Viereck die gefundene Kontur trifft (1 = exakt), gewichtet mit der Grösse
            fit = min(1.0, cv2.contourArea(approx) / hull)
            confidence = fit * min(1.0, ratio / 0.5)
            if best is None or ratio > best[0]:
                best = (ratio, approx, confidence)
    if best is None:
        return None
    _ratio, approx, confidence = best
    corners = order_corners(approx.reshape(4, 2) / np.array([small.shape[1], small.shape[0]], dtype="float64"))
    if not valid_corners(corners):
        return None
    return Quad(corners=tuple(corners), confidence=float(confidence))


def warp(gray, corners):
    """Perspektivisch entzerren und zuschneiden (Ecken relativ, oben links im Uhrzeigersinn)."""
    import cv2
    import numpy as np

    height, width = gray.shape[:2]
    src = np.asarray(corners, dtype="float32").reshape(4, 2) * np.array([width, height], dtype="float32")
    tl, tr, br, bl = src
    out_w = int(max(np.linalg.norm(tr - tl), np.linalg.norm(br - bl)))
    out_h = int(max(np.linalg.norm(bl - tl), np.linalg.norm(br - tr)))
    out_w, out_h = max(1, min(out_w, MAX_EDGE)), max(1, min(out_h, MAX_EDGE))
    dst = np.array([[0, 0], [out_w - 1, 0], [out_w - 1, out_h - 1], [0, out_h - 1]], dtype="float32")
    matrix = cv2.getPerspectiveTransform(src, dst)
    return cv2.warpPerspective(gray, matrix, (out_w, out_h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)


def prepare_with_crop(data: bytes, work_dir: Path, mode) -> dict:
    """Schreibt ``prepared.png`` (ganzes Bild), bei Zuschnitt ``cropped.png`` (für die Erkennung) und
    ``crop-preview.png`` (Anzeige). ``mode``: ``"auto"`` (erkannten Vorschlag anwenden), ``"none"``
    (verworfen: ganzes Bild) oder vier Ecken (von Hand angepasst). Liefert die Metadaten."""
    import numpy as np
    from PIL import Image

    prepared = _decode(data)
    (work_dir / "prepared.png").write_bytes(_png(prepared))
    gray = np.asarray(prepared, dtype=np.uint8)
    try:
        detected = detect_quad(gray)
    except Exception:  # noqa: BLE001 - Erkennung ist Zusatz: ohne Vorschlag weiter
        detected = None
    applied = None
    if mode == "auto":
        applied = list(detected.corners) if detected is not None else None
    elif mode != "none" and valid_corners(mode):
        applied = order_corners(mode)
    if applied is not None:
        cropped = Image.fromarray(warp(gray, applied))
        (work_dir / "cropped.png").write_bytes(_png(cropped))
        preview = cropped.copy()
        preview.thumbnail((PREVIEW_EDGE, PREVIEW_EDGE))
        (work_dir / "crop-preview.png").write_bytes(_png(preview))
    return {
        "detected": detected.as_json() if detected is not None else None,
        "applied": [[round(x, 4), round(y, 4)] for x, y in applied] if applied is not None else None,
    }


def run_prepare(argv: list[str]) -> None:
    """``prepare-image <input> <output.png>`` (B) oder ``prepare-image <input> <work_dir> <mode.json>``
    (B+, Metadaten nach ``<work_dir>/crop.json``)."""
    if len(argv) == 2:
        Path(argv[1]).write_bytes(prepare_image(Path(argv[0]).read_bytes()))
        return
    source, work_dir, mode_file = argv
    mode = json.loads(Path(mode_file).read_text(encoding="utf-8"))
    meta = prepare_with_crop(Path(source).read_bytes(), Path(work_dir), mode)
    (Path(work_dir) / "crop.json").write_text(json.dumps(meta), encoding="utf-8")
