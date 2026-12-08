"""Bild-Operationen des Parser-Dienstes - die einzige Stelle des Backends, an der Pillow/pillow-heif
nicht vertrauenswürdige Bilder öffnen (Prüfung: scripts/check-parser-boundary.py).

Läuft nur im Kindprozess des parser-worker (Landlock, seccomp, rlimits) bzw. in Tests im
Inline-Modus. Importiert nichts aus app.core.config, keine Datenbank, keine Secrets. Jede Funktion
nimmt Bytes und Parameter und gibt (Ergebnis, Blöcke) zurück; erwartete Fehler sind ``OpError``.

Die Funktionen entsprechen 1:1 dem bisherigen Code an den Aufrufstellen (Upload-Vorschau, pHash,
Qualität, HEIC, Ansichtsstufe, Logos, Document Studio, Claude-Connector, Duplikatsignatur), damit
sich die Ergebnisse durch den Umzug nicht ändern.
"""

from __future__ import annotations

import io
import struct
from typing import Any

from PIL import Image, ImageChops, ImageCms, ImageFilter, ImageOps, UnidentifiedImageError, features

from app.core.image_limits import IMAGE_PIXEL_LIMIT, ImageTooLarge, ensure_decodable, exceeds_pixel_limit

try:  # HEIC/HEIF (iPhone)
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover - pillow_heif ist Teil der Abhängigkeiten  # noqa: BLE001
    pass


class OpError(Exception):
    """Erwarteter Fehler einer Operation (Code aus protocol.ERROR_CODES)."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


# Fehler, die ein kaputtes oder präpariertes Bild auslöst (UnidentifiedImageError ist ein OSError).
DECODE_ERRORS = (OSError, ValueError, SyntaxError, EOFError, struct.error, IndexError, KeyError, TypeError, ZeroDivisionError, Image.DecompressionBombError)

Result = tuple[dict[str, Any], list[bytes]]


def _open(data: bytes, formats: list[str] | None = None) -> Image.Image:
    return Image.open(io.BytesIO(data), formats=formats)


def _int(params: dict[str, Any], name: str, default: int, low: int, high: int) -> int:
    value = params.get(name, default)
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise OpError("bad_request", f"Parameter {name} ungültig")
    return value


# ── Kopf und Metadaten (ohne Dekodieren der Pixel) ─────────────────────────────────────────────


def probe(data: bytes, params: dict[str, Any]) -> Result:
    """Format, Abmessungen, Modus. ``verify``: zusätzlich Image.verify() (Document-Studio-Assets)."""
    if params.get("verify"):
        with _open(data) as image:
            image.verify()
    with _open(data) as image:
        return {"format": image.format or "", "width": image.width, "height": image.height, "mode": image.mode}, []


_EXIF_IFD = 0x8769
_GPS_IFD = 0x8825
_MAKERNOTE_TAG = 0x927C
_APPLE_MAKERNOTE_PREFIX = b"Apple iOS\x00"
_APPLE_CONTENT_IDENTIFIER_TAG = 0x0011
_MAX_IDENTIFIER_LENGTH = 128
_IDENTIFIER_FORMATS = frozenset({"JPEG", "MPO", "HEIF"})
_MAX_XMP_CHARS = 64 * 1024


def _makernote_content_identifier(note: bytes) -> str | None:
    """ContentIdentifier aus einer Apple-MakerNote ("Apple iOS\\0", Version, "MM", IFD ab Byte 14;
    Offsets relativ zum Anfang der MakerNote). Begrenzt und defensiv: kaputte Werte → None."""
    if not note.startswith(_APPLE_MAKERNOTE_PREFIX) or len(note) < 16:
        return None
    order = note[12:14]
    if order == b"MM":
        endian = ">"
    elif order == b"II":
        endian = "<"
    else:
        return None
    count = struct.unpack_from(endian + "H", note, 14)[0]
    for entry in range(min(count, 256)):
        offset = 16 + entry * 12
        if offset + 12 > len(note):
            return None
        tag, kind, length, value = struct.unpack_from(endian + "HHII", note, offset)
        if tag != _APPLE_CONTENT_IDENTIFIER_TAG:
            continue
        if kind != 2 or not 0 < length <= _MAX_IDENTIFIER_LENGTH:
            return None
        raw = note[offset + 8:offset + 8 + length] if length <= 4 else note[value:value + length]
        if len(raw) != length:
            return None
        text = raw.split(b"\x00", 1)[0].decode("ascii", "ignore").strip()
        return text or None
    return None


def metadata(data: bytes, params: dict[str, Any]) -> Result:
    """EXIF (IFD0, Exif-IFD, GPS-IFD) als JSON-Werte, XMP-Text, Apple-Kennung und Abmessungen. Die
    Auswertung (Datum, GPS, Kamera) macht der Aufrufer aus diesen Rohwerten. Dekodiert keine Pixel
    (EXIF bleibt auch über dem Pixel-Limit lesbar)."""
    from app.parser.protocol import encode_ifd

    with _open(data) as image:
        width = image.width if 0 < image.width <= 1_000_000 else None
        height = image.height if 0 < image.height <= 1_000_000 else None
        ifd0: dict[str, Any] = {}
        exif_ifd: dict[str, Any] = {}
        gps_ifd: dict[str, Any] = {}
        identifier = None
        try:
            exif = image.getexif()
        except Exception:  # noqa: BLE001 - kaputtes EXIF: ohne Metadaten
            exif = None
        if exif is not None and len(exif):
            ifd0 = encode_ifd({tag: value for tag, value in exif.items() if tag not in (_EXIF_IFD, _GPS_IFD)})
            try:
                raw_exif_ifd = dict(exif.get_ifd(_EXIF_IFD))
            except Exception:  # noqa: BLE001
                raw_exif_ifd = {}
            note = raw_exif_ifd.pop(_MAKERNOTE_TAG, None)
            exif_ifd = encode_ifd(raw_exif_ifd)
            try:
                gps_ifd = encode_ifd(exif.get_ifd(_GPS_IFD))
            except Exception:  # noqa: BLE001
                gps_ifd = {}
            if image.format in _IDENTIFIER_FORMATS and isinstance(note, bytes):
                try:
                    identifier = _makernote_content_identifier(note)
                except (struct.error, ValueError):
                    identifier = None
        raw_xmp = image.info.get("xmp") or image.info.get("XML:com.adobe.xmp")
        xmp = None
        if raw_xmp is not None:
            xmp = (raw_xmp.decode("utf-8", "ignore") if isinstance(raw_xmp, bytes) else str(raw_xmp))[:_MAX_XMP_CHARS]
        return {
            "width": width, "height": height, "format": image.format, "ifd0": ifd0, "exif_ifd": exif_ifd,
            "gps_ifd": gps_ifd, "xmp": xmp, "content_identifier": identifier,
        }, []


# ── Vorschaubild, pHash, Qualität (Upload-Pipeline) ────────────────────────────────────────────


def thumbnail(data: bytes, params: dict[str, Any]) -> Result:
    """JPEG-Vorschau (upload_pipeline.generate_thumbnail_bytes) plus Abmessungen nach Drehung."""
    max_dimension = _int(params, "max_dimension", 480, 16, 4096)
    quality = _int(params, "quality", 80, 1, 100)
    with _open(data) as image:
        image = ImageOps.exif_transpose(ensure_decodable(image))  # respect camera rotation metadata
        width, height = image.size
        image.thumbnail((max_dimension, max_dimension))
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=quality)
        return {"width": width, "height": height}, [buffer.getvalue()]


_BORDER_COLOR_TOLERANCE = 24
_BORDER_MIN_CONTENT_FRACTION = 0.4
_BORDER_EDGE_MIN_CONTENT_FRACTION = 0.5


def _crop_uniform_border(image: Image.Image) -> Image.Image:
    """Schneidet einen einfarbigen schwarzen/weissen Rand ab (Screenshots, Story-/Letterbox-
    Exporte); siehe upload_pipeline.perceptual_hash_of_image für die Begründung."""
    rgb = image.convert("RGB")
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


def perceptual_hash_of_image(image: Image.Image):
    """pHash dessen, was die Person sieht: EXIF-Drehung angewendet, einfarbiger Rand abgeschnitten
    (eine Definition für Duplikatwarnung, «Ähnliche» und Live-Photo-Prüfung)."""
    import imagehash

    return imagehash.phash(_crop_uniform_border(ImageOps.exif_transpose(image)))


def phash(data: bytes, params: dict[str, Any]) -> Result:
    """``variant`` "upright" (Backend: gedreht, Rand abgeschnitten) oder "plain" (Abgabebox, wie bisher
    direkt auf den gespeicherten Pixeln)."""
    import imagehash

    variant = params.get("variant", "upright")
    if variant not in ("upright", "plain"):
        raise OpError("bad_request", "variant ungültig")
    with _open(data) as image:
        ensure_decodable(image)
        value = perceptual_hash_of_image(image) if variant == "upright" else imagehash.phash(image)
        return {"hash": str(value)}, []


_ANALYSIS_MAX_DIMENSION = 512
_CLIPPED_BIN_WIDTH = 3
_SHARPNESS_TILE_SIZE = 64
_SHARPNESS_PERCENTILE = 90


def quality(data: bytes, params: dict[str, Any]) -> Result:
    """Schärfe/Belichtung wie photo_quality.compute_quality_scores (Graustufen, 512 px, Kacheln)."""
    import numpy as np
    from scipy import ndimage

    with _open(data) as image:
        image = ImageOps.exif_transpose(ensure_decodable(image))  # respect camera rotation metadata
        image = image.convert("L")
        image.thumbnail((_ANALYSIS_MAX_DIMENSION, _ANALYSIS_MAX_DIMENSION))
        gray = np.asarray(image, dtype=np.float64)
    laplacian = ndimage.laplace(gray)
    rows, cols = laplacian.shape
    tile = _SHARPNESS_TILE_SIZE
    tile_rows, tile_cols = rows // tile, cols // tile
    if tile_rows == 0 or tile_cols == 0:
        sharpness = float(laplacian.var())
    else:
        tiles = laplacian[: tile_rows * tile, : tile_cols * tile].reshape(tile_rows, tile, tile_cols, tile)
        sharpness = float(np.percentile(tiles.var(axis=(1, 3)).ravel(), _SHARPNESS_PERCENTILE))
    total = gray.size
    exposure = None
    if total:
        clipped = float(np.count_nonzero(gray <= _CLIPPED_BIN_WIDTH)) + float(np.count_nonzero(gray >= 255 - _CLIPPED_BIN_WIDTH))
        exposure = max(0.0, 1.0 - clipped / total)
    return {"sharpness": sharpness if sharpness == sharpness else None, "exposure": exposure}, []


HEIC_JPEG_QUALITY = 92


def heic_to_jpeg(data: bytes, params: dict[str, Any]) -> Result:
    """HEIC/HEIF -> JPEG (Ausrichtung eingerechnet, EXIF und ICC-Profil übernommen)."""
    with _open(data) as image:
        if exceeds_pixel_limit(image.width, image.height, limit=IMAGE_PIXEL_LIMIT):
            raise OpError("too_large", "Bild zu gross")
        image = ImageOps.exif_transpose(image)
        exif = image.getexif()
        icc_profile = image.info.get("icc_profile")
        if image.mode not in ("RGB", "L"):
            image = image.convert("RGB")
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=HEIC_JPEG_QUALITY, exif=exif, icc_profile=icc_profile)
        return {}, [buffer.getvalue()]


# ── Ansichtsstufe der Galerie (photo_display_cache) ─────────────────────────────────────────────

DISPLAY_WIDTHS = (1280, 2048)
DISPLAY_QUALITY = 80
_MAX_HEIGHT_FACTOR = 2
_DISPLAY_INPUT_FORMATS = ("JPEG", "PNG", "WEBP", "HEIF", "TIFF", "GIF")
# Nicht-JPEG (PNG, TIFF ...) dekodiert immer voll - kleinere Grenze als für JPEG (DCT-Skalierung).
NON_JPEG_PIXEL_LIMIT = 50_000_000


def _to_srgb(image: Image.Image) -> Image.Image:
    icc = image.info.get("icc_profile")
    if not icc:
        return image
    try:
        source = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        target = ImageCms.createProfile("sRGB")
        mode = "RGBA" if image.mode in ("RGBA", "LA", "PA") else "RGB"
        converted = ImageCms.profileToProfile(image, source, target, outputMode=mode)
        return converted if converted is not None else image
    except Exception:  # noqa: BLE001 - optional, Farbprofil ist keine Pflicht
        return image


def display(data: bytes, params: dict[str, Any]) -> Result:
    """Verkleinerte Fassung ohne Metadaten (WebP, sonst JPEG), Farben nach sRGB."""
    width = params.get("width")
    if width not in DISPLAY_WIDTHS:
        raise OpError("bad_request", "Ungültige Breite")
    use_webp = params.get("format", "webp") == "webp" and bool(features.check("webp"))
    Image.init()
    formats = [name for name in _DISPLAY_INPUT_FORMATS if name in Image.OPEN]
    with _open(data, formats) as opened:
        ensure_decodable(opened)
        if opened.format not in ("JPEG", "MPO"):
            ensure_decodable(opened, limit=NON_JPEG_PIXEL_LIMIT)
        image = opened
        if getattr(image, "is_animated", False):
            image.seek(0)
        if image.format in ("JPEG", "MPO"):
            image.draft(image.mode, (width, width))
        image = ImageOps.exif_transpose(image) or image
        image.thumbnail((width, width * _MAX_HEIGHT_FACTOR), Image.Resampling.LANCZOS, reducing_gap=3.0)
        image = _to_srgb(image)
        if image.mode not in ("RGB", "RGBA", "L"):
            image = image.convert("RGBA" if "A" in image.mode or "transparency" in image.info else "RGB")
        if not use_webp and image.mode == "RGBA":
            image = image.convert("RGB")
        image.info = {}
        buffer = io.BytesIO()
        if use_webp:
            image.save(buffer, format="WEBP", quality=DISPLAY_QUALITY, method=4)
        else:
            image.save(buffer, format="JPEG", quality=DISPLAY_QUALITY, optimize=True, progressive=True)
        return {}, [buffer.getvalue()]


# ── Logos und Profilbilder ──────────────────────────────────────────────────────────────────────

_PROFILE_FORMATS = {"JPEG", "PNG", "GIF", "WEBP"}
_PROFILE_MAX_PIXELS = 40_000_000
_PROFILE_MAX_DIMENSION = 1024


def profile_image(data: bytes, params: dict[str, Any]) -> Result:
    """Profilbild des Mandanten: nur JPEG/PNG/GIF/WebP, neu kodiert als PNG (tenant_service)."""
    with _open(data) as image:
        if image.format not in _PROFILE_FORMATS:
            raise OpError("invalid_format", "Format nicht erlaubt")
        if image.width * image.height > _PROFILE_MAX_PIXELS:
            raise OpError("too_large", "zu viele Bildpunkte")
        image.seek(0)
        image.load()
        converted = image.convert("RGBA")
    converted.thumbnail((_PROFILE_MAX_DIMENSION, _PROFILE_MAX_DIMENSION))
    output = io.BytesIO()
    converted.save(output, format="PNG", optimize=True)
    return {}, [output.getvalue()]


LOGO_MAX_WIDTH = 320
LOGO_MAX_HEIGHT = 64
_LOGO_SOURCE_MAX_PIXELS = 4_000_000


def website_logo(data: bytes, params: dict[str, Any]) -> Result:
    """Logo der öffentlichen Kundenliste (website_customer_logo_service)."""
    with _open(data) as image:
        if image.format not in _PROFILE_FORMATS:
            raise OpError("invalid_format", "Logo ist kein erlaubtes Rasterbild")
        if image.width * image.height > _LOGO_SOURCE_MAX_PIXELS:
            raise OpError("too_large", "Logo ist zu gross")
        image.seek(0)
        if image.format == "JPEG":
            image.draft("RGB", (LOGO_MAX_WIDTH * 2, LOGO_MAX_HEIGHT * 2))
        image.load()
        converted = image.convert("RGBA")
    converted.thumbnail((LOGO_MAX_WIDTH, LOGO_MAX_HEIGHT), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    converted.save(buffer, format="PNG", optimize=True)
    return {"width": converted.width, "height": converted.height}, [buffer.getvalue()]


# ── Document Studio ─────────────────────────────────────────────────────────────────────────────

DOCUMENT_IMAGE_MAX_PIXELS = 2400


def document_image(data: bytes, params: dict[str, Any]) -> Result:
    """Bild für ein PDF: als PNG oder JPEG neu kodiert, ohne Metadaten ausser dem Farbprofil
    (documents/context._normalize_image)."""
    with _open(data) as source:
        source.draft(None, (DOCUMENT_IMAGE_MAX_PIXELS, DOCUMENT_IMAGE_MAX_PIXELS))
        image = ImageOps.exif_transpose(ensure_decodable(source))
        image.thumbnail((DOCUMENT_IMAGE_MAX_PIXELS, DOCUMENT_IMAGE_MAX_PIXELS))
        buffer = io.BytesIO()
        as_png = image.mode in ("RGBA", "LA", "P")
        clean = image.convert("RGBA" if as_png else "RGB")
        icc_profile = clean.info.get("icc_profile")
        clean.info = {"icc_profile": icc_profile} if icc_profile else {}
        if as_png:
            clean.save(buffer, format="PNG", optimize=True)
            extension = "png"
        else:
            clean.save(buffer, format="JPEG", quality=88)
            extension = "jpg"
        return {"extension": extension, "width": clean.width, "height": clean.height}, [buffer.getvalue()]


def asset_image(data: bytes, params: dict[str, Any]) -> Result:
    """Bild-Asset des Document Studio prüfen (documents/assets._validated_image)."""
    with _open(data) as image:
        image.verify()
    with _open(data) as image:
        return {"format": image.format or "", "width": image.width, "height": image.height}, []


# ── Claude-Connector ────────────────────────────────────────────────────────────────────────────

_EXIF_ORIENTATION = 0x0112
CONNECTOR_MAX_PIXELS = 40_000_000
CONNECTOR_PREVIEW_EDGE = 1024
CONNECTOR_PREVIEW_QUALITY = 80


def _connector_open(data: bytes) -> Image.Image:
    image = _open(data)
    width, height = image.size
    if width * height > CONNECTOR_MAX_PIXELS:
        image.close()
        raise OpError("too_large", "Bild zu gross")
    return image


def _scaled(image: Image.Image, max_edge: int) -> Image.Image:
    if image.format == "JPEG":
        image.draft("RGB", (max_edge, max_edge))
    image.thumbnail((max_edge, max_edge))
    if image.getexif().get(_EXIF_ORIENTATION, 1) == 1:
        return image
    return ImageOps.exif_transpose(image)


def _encode_jpeg(image: Image.Image, *, quality: int) -> bytes:
    if image.mode not in ("RGB", "L"):
        image = image.convert("RGB")
    image.info = {}
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=quality, optimize=True, exif=b"")
    return buffer.getvalue()


def connector_preview(data: bytes, params: dict[str, Any]) -> Result:
    """Längste Kante höchstens 1024 px, JPEG Q80, ohne Metadaten."""
    with _connector_open(data) as image:
        return {}, [_encode_jpeg(_scaled(image, CONNECTOR_PREVIEW_EDGE), quality=CONNECTOR_PREVIEW_QUALITY)]


def connector_original(data: bytes, params: dict[str, Any]) -> Result:
    """Volle Auflösung neu kodiert (JPEG), nötigenfalls verkleinert, bis die Ausgabe unter
    ``output_max_bytes`` liegt. Das verlustfreie Durchreichen kleiner JPEG/PNG/WebP entscheidet der
    Aufrufer vorher (ohne Dekodieren)."""
    max_edge = _int(params, "max_edge", 8000, 256, 20000)
    output_max_bytes = _int(params, "output_max_bytes", 5 * 1024 * 1024, 64 * 1024, 64 * 1024 * 1024)
    with _connector_open(data) as probe_image:
        width, height = probe_image.size
    image = _connector_open(data)
    current = _scaled(image, min(max_edge, max(width, height)))
    current.load()
    if current is not image:
        image.close()
    del image
    while True:
        encoded = _encode_jpeg(current, quality=90)
        edge = max(current.size)
        if len(encoded) <= output_max_bytes or edge <= CONNECTOR_PREVIEW_EDGE:
            return {"mime": "image/jpeg", "downscaled": edge < max(width, height)}, [encoded]
        current = current.resize((max(1, int(current.width * 0.8)), max(1, int(current.height * 0.8))))


# ── Ähnlichkeit, Foto-Worker ────────────────────────────────────────────────────────────────────


def duplicate_signature(data: bytes, params: dict[str, Any]) -> Result:
    """Normalisierter Bildinhalt für den Duplikatvergleich (photo_similarity.duplicate_signature):
    Seitenverhältnis und 128x128 RGB nach Gauss-Blur (Radius 2), als uint8-Bytes."""
    with _open(data) as original:
        image = ImageOps.exif_transpose(ensure_decodable(original)).convert("RGB")
        ratio = image.width / image.height
        image = image.resize((128, 128), Image.Resampling.LANCZOS)
        image = image.filter(ImageFilter.GaussianBlur(radius=2))
        return {"ratio": ratio}, [image.tobytes()]


def decode_rgb(data: bytes, params: dict[str, Any]) -> Result:
    """Aufrecht gedrehte RGB-Pixel (8 Bit, zeilenweise), längste Kante höchstens ``max_edge`` - für den
    photo-analysis-worker, der damit selbst keinen Bilddecoder mehr auf Dateien anwendet."""
    max_edge = _int(params, "max_edge", 1600, 16, 4096)
    with _open(data) as source:
        ensure_decodable(source)
        if source.format == "JPEG":
            source.draft("RGB", (max_edge, max_edge))
        image = ImageOps.exif_transpose(source) or source
        image.thumbnail((max_edge, max_edge))
        rgb = image.convert("RGB")
        if rgb.width < 1 or rgb.height < 1:
            raise OpError("unreadable", "leeres Bild")
        return {"width": rgb.width, "height": rgb.height}, [rgb.tobytes()]


IMAGE_OPS = {
    "probe": probe,
    "metadata": metadata,
    "thumbnail": thumbnail,
    "phash": phash,
    "quality": quality,
    "heic_to_jpeg": heic_to_jpeg,
    "display": display,
    "profile_image": profile_image,
    "website_logo": website_logo,
    "document_image": document_image,
    "asset_image": asset_image,
    "connector_preview": connector_preview,
    "connector_original": connector_original,
    "duplicate_signature": duplicate_signature,
    "decode_rgb": decode_rgb,
}

__all__ = ["IMAGE_OPS", "DECODE_ERRORS", "ImageTooLarge", "OpError", "UnidentifiedImageError", "perceptual_hash_of_image"]
