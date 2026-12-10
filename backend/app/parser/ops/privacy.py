"""Metadaten entfernen durch Neukodieren (Parser-Dienst): die verlustbehafteten Stufen von
``services/photo_metadata_privacy.sanitize_image`` für HEIC/TIFF und Dateien, deren verlustfreies
Umschreiben auf Segment-Ebene scheitert. Die verlustfreien Stufen (JPEG/PNG/WebP) dekodieren keine
Pixel und laufen weiter beim Aufrufer."""

from __future__ import annotations

import io
from typing import Any

from PIL import Image, ImageOps

from app.core.image_limits import ensure_decodable
from app.parser.ops.images import DECODE_ERRORS, OpError, Result
from app.services.photo_metadata_privacy import HEIF_MIME_TYPES, SANITIZABLE_MIME_TYPES, MetadataPolicy, _filter_exif_or_orientation


def _reencode_without_metadata(data: bytes, mime_type: str, policy: MetadataPolicy) -> bytes:
    """Neu schreiben über PIL. Image.copy() verliert tag_v2/info, damit nimmt PIL keine
    XMP-/IPTC-Bloecke des Originals mit; EXIF kommt nur gefiltert zurueck."""
    with Image.open(io.BytesIO(data)) as image:
        ensure_decodable(image)
        exif_bytes = image.info.get("exif")
        if exif_bytes is None and hasattr(image, "getexif"):
            raw = image.getexif()
            exif_bytes = raw.tobytes() if len(raw) else None
        filtered = _filter_exif_or_orientation(exif_bytes, policy) if exif_bytes else None
        image.load()
        clean = image.copy()
    # copy() übernimmt image.info - darunter einen JPEG-Kommentar (COM). Nur das Farbprofil behalten.
    icc_profile = clean.info.get("icc_profile")
    clean.info = {"icc_profile": icc_profile} if icc_profile else {}
    buffer = io.BytesIO()
    if mime_type in HEIF_MIME_TYPES:
        clean.info = {}
        if clean.mode not in ("RGB", "RGBA", "L"):
            clean = clean.convert("RGB")
        clean.save(buffer, format="HEIF", quality=95, exif=filtered, xmp=None)
    elif mime_type == "image/tiff":
        clean.save(buffer, format="TIFF", exif=filtered or b"")
    elif mime_type == "image/png":
        clean.save(buffer, format="PNG", exif=filtered or b"")
    elif mime_type == "image/webp":
        clean.save(buffer, format="WEBP", lossless=False, quality=95, exif=filtered or b"")
    else:
        if clean.mode not in ("RGB", "L"):
            clean = clean.convert("RGB")
        clean.save(buffer, format="JPEG", quality=95, exif=filtered or b"")
    return buffer.getvalue()


def _pixels_without_metadata(data: bytes, mime_type: str) -> bytes:
    with Image.open(io.BytesIO(data)) as image:
        upright = ImageOps.exif_transpose(ensure_decodable(image))
        upright.info = {}
        target = {
            "image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP", "image/tiff": "TIFF", "image/heic": "HEIF", "image/heif": "HEIF",
        }[mime_type]
        if target == "JPEG" and upright.mode not in ("RGB", "L"):
            upright = upright.convert("RGB")
        buffer = io.BytesIO()
        upright.save(buffer, format=target, **({"quality": 95} if target in ("JPEG", "WEBP", "HEIF") else {}))
        return buffer.getvalue()


def sanitize(data: bytes, params: dict[str, Any]) -> Result:
    mime_type = params.get("mime")
    if mime_type not in SANITIZABLE_MIME_TYPES:
        raise OpError("bad_request", "MIME-Typ nicht unterstützt")
    policy = MetadataPolicy(
        location=bool(params.get("location")), capture_date=bool(params.get("capture_date")), camera=bool(params.get("camera"))
    )
    try:
        return {}, [_reencode_without_metadata(data, mime_type, policy)]
    except Exception:  # noqa: BLE001 - letzte Stufe unten; scheitert auch die, ist das Bild unlesbar
        pass
    try:
        return {}, [_pixels_without_metadata(data, mime_type)]
    except DECODE_ERRORS as exc:
        raise OpError("unreadable", "Bild lässt sich nicht ohne Metadaten schreiben") from exc


PRIVACY_OPS = {"sanitize": sanitize}
