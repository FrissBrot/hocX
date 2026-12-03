"""Apple-Fotoformate fuer die Galerie: HEIC/HEIF-Bilder und Live Photos.

Browser koennen HEIC ausserhalb von Safari nicht anzeigen, und alles hinter dem Upload
(Thumbnails, Aehnlichkeits-/Qualitaetsanalyse, der photo-analysis-worker mit OpenCV, PDF-Export)
erwartet Formate, die Pillow/OpenCV ohne Zusatzcodec lesen. Deshalb wird ein HEIC beim Upload
einmal nach JPEG umgewandelt (convert_heic_to_jpeg) und nur das JPEG gespeichert - alles
Nachgelagerte bleibt unveraendert. Preis: Das HEIC-Original selbst (10-Bit, HDR-Gain-Map) wird
nicht aufbewahrt; EXIF (Aufnahmedatum, Kamera) und das ICC-Profil (Display-P3) bleiben erhalten.

Ein Live Photo besteht beim Export aus zwei Dateien mit gleichem Namen: IMG_1234.HEIC (das
Standbild) und IMG_1234.MOV (ca. 3 s Video, oft HEVC). pair_live_clips ordnet sie ueber den
Dateinamen zu und prueft (seit 1.12) die Apple-Kennung beider Teile: das Bild traegt sie in der
MakerNote (ContentIdentifier, Tag 0x11), der Clip als QuickTime-Schluessel
com.apple.quicktime.content.identifier. Widersprechen sie sich - oder hat das Bild eine Kennung und
das Video keine (ein normales Video mit zufaellig gleicher Nummer, z. B. nach dem Ueberlauf IMG_9999
→ IMG_0001 oder von einem zweiten iPhone) -, wird nicht gepaart. Der media-worker macht aus dem MOV in seiner Sandbox ein
kleines, ueberall abspielbares H.264-MP4 ohne Metadaten (live_clip_transcode_args, services/live_clip_service.py), das
die Galerie beim Hovern ueber dem Bild abspielt."""

from __future__ import annotations

import io
import os
import struct
from pathlib import PurePosixPath

import pillow_heif
from PIL import Image, ImageOps

from app.core.image_limits import IMAGE_PIXEL_LIMIT, exceeds_pixel_limit

pillow_heif.register_heif_opener()

# ftyp-Hauptmarken (Bytes 8-12) von HEIC/HEIF-Dateien; "mif1"/"msf1" sind die generischen
# HEIF-Marken, die iPhones und einige Android-Kameras verwenden.
_HEIF_BRANDS = {b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1"}
# Marken, mit denen iPhones ihre Live-Photo-Clips schreiben (QuickTime) bzw. wie ein
# nachtraeglich konvertiertes MP4 aussieht.
_CLIP_BRANDS = {b"qt  ", b"isom", b"iso2", b"mp41", b"mp42", b"M4V ", b"avc1"}

CLIP_EXTENSIONS = frozenset({".mov", ".mp4", ".m4v"})
HEIC_EXTENSIONS = frozenset({".heic", ".heif"})

MAX_LIVE_CLIP_BYTES = 30 * 1024 * 1024  # Eingabe, unkomprimierte iPhone-Clips sind ~3-6 MB
LIVE_CLIP_MAX_SECONDS = 6
LIVE_CLIP_MAX_WIDTH = 1280
LIVE_CLIP_TRANSCODE_TIMEOUT_SECONDS = 90
HEIC_MAX_PIXELS = IMAGE_PIXEL_LIMIT  # einheitliches Pixel-Limit (Security-Audit M3), bisher 120 MP; ein 48-MP-iPhone-Foto hat 48 M
HEIC_JPEG_QUALITY = 92


def _ftyp_brand(content: bytes) -> bytes | None:
    if len(content) >= 12 and content[4:8] == b"ftyp":
        return content[8:12]
    return None


def is_heic(content: bytes) -> bool:
    return _ftyp_brand(content) in _HEIF_BRANDS


def is_live_clip(content: bytes) -> bool:
    return _ftyp_brand(content) in _CLIP_BRANDS


def convert_heic_to_jpeg(content: bytes) -> bytes | None:
    """HEIC/HEIF -> JPEG (Bildausrichtung eingerechnet, EXIF und ICC-Profil uebernommen).
    None, wenn die Datei nicht dekodierbar ist (abgeschnitten, unbekannter Codec) oder
    unverhaeltnismaessig gross waere."""
    try:
        with Image.open(io.BytesIO(content)) as image:
            if exceeds_pixel_limit(image.width, image.height, limit=HEIC_MAX_PIXELS):
                return None
            image = ImageOps.exif_transpose(image)
            exif = image.getexif()
            icc_profile = image.info.get("icc_profile")
            if image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=HEIC_JPEG_QUALITY, exif=exif, icc_profile=icc_profile)
            return buffer.getvalue()
    except Exception:
        return None


def jpeg_filename(filename: str) -> str:
    """IMG_1234.HEIC -> IMG_1234.jpg - der gespeicherte Name soll zum gespeicherten Format passen."""
    return str(PurePosixPath(filename or "bild").with_suffix(".jpg"))


def _pair_key(name: str) -> str:
    path = PurePosixPath(name.replace("\\", "/"))
    return str(path.with_suffix("")).lower()


def is_live_clip_name(name: str) -> bool:
    return PurePosixPath(name.replace("\\", "/")).suffix.lower() in CLIP_EXTENSIONS


_is_clip_name = is_live_clip_name


def identifiers_compatible(image_identifier: str | None, clip_identifier: str | None) -> bool:
    """Duerfen Bild und Clip mit diesen Apple-Kennungen ein Live Photo sein? Ohne Kennung im Bild
    (bearbeiteter Export, Fremdkamera) entscheidet allein der Name; hat das Bild eine, muss der Clip
    dieselbe tragen."""
    if image_identifier is None:
        return True
    return clip_identifier is not None and clip_identifier.casefold() == image_identifier.casefold()


def pair_live_clips(names: list[str], identifiers: list[str | None] | None = None) -> dict[int, int]:
    """Live-Photo-Zuordnung: {Index des Bildes: Index des Clips}. Ein Clip (.mov/.mp4/.m4v) gehoert
    zu einem Bild mit gleichem Namen ohne Endung (gleicher Ordner, Gross-/Kleinschreibung egal).
    Jeder Clip wird hoechstens einem Bild zugeordnet; ein Clip ohne Bild bleibt ausserhalb.

    Gleichnamige Paare (zwei Ordner im selben Upload, Nummern-Ueberlauf) werden in Reihenfolge
    zugeordnet - das n-te Bild bekommt den n-ten Clip -, nicht mehr alle Bilder dem ersten Clip.
    Mit ``identifiers`` (Apple-Kennung je Datei, sonst None) zaehlt zuerst die Kennung: gleiche
    Kennung paart, ein Bild mit Kennung bekommt nie einen Clip mit anderer oder ohne Kennung."""
    clips_by_key: dict[str, list[int]] = {}
    for index, name in enumerate(names):
        if _is_clip_name(name):
            clips_by_key.setdefault(_pair_key(name), []).append(index)
    pairs: dict[int, int] = {}
    images = [index for index, name in enumerate(names) if not _is_clip_name(name) and _pair_key(name) in clips_by_key]

    def ident(index: int) -> str | None:
        return identifiers[index] if identifiers is not None and index < len(identifiers) else None

    if identifiers is not None:
        # 1. Runde: gleiche Kennung (eindeutig, unabhaengig von der Reihenfolge)
        for index in images:
            wanted = ident(index)
            if wanted is None:
                continue
            candidates = clips_by_key[_pair_key(names[index])]
            match = next((clip for clip in candidates if identifiers_compatible(wanted, ident(clip))), None)
            if match is not None:
                candidates.remove(match)
                pairs[index] = match
    # 2. Runde: Bilder ohne Kennung nehmen gleichnamige Clips in Reihenfolge
    for index in images:
        if index in pairs or ident(index) is not None:
            continue
        candidates = clips_by_key[_pair_key(names[index])]
        if candidates:
            pairs[index] = candidates.pop(0)
    return pairs


def live_pair_candidates(names: list[str]) -> set[int]:
    """Indizes der Bilder und Clips, die ueberhaupt gepaart werden koennten (gleicher Name ohne
    Endung kommt als Bild und als Clip vor) - nur fuer diese lohnt sich das Lesen der Kennung."""
    clip_keys = {_pair_key(name) for name in names if _is_clip_name(name)}
    image_keys = {_pair_key(name) for name in names if not _is_clip_name(name)}
    shared = clip_keys & image_keys
    return {index for index, name in enumerate(names) if _pair_key(name) in shared}


_APPLE_MAKERNOTE_PREFIX = b"Apple iOS\x00"
_APPLE_CONTENT_IDENTIFIER_TAG = 0x0011
_EXIF_IFD = 0x8769
_MAKERNOTE_TAG = 0x927C
_MAX_IDENTIFIER_LENGTH = 128
_IDENTIFIER_FORMATS = frozenset({"JPEG", "MPO", "HEIF"})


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


def image_content_identifier(source: bytes | str | os.PathLike) -> str | None:
    """Apple-Kennung (ContentIdentifier) eines JPEG/HEIC (Bytes oder Pfad), sonst None. Liest nur
    die Metadaten (Pillow oeffnet lazy; andere Formate werden gar nicht erst ausgewertet)."""
    try:
        with Image.open(io.BytesIO(source) if isinstance(source, bytes) else source) as image:
            # Nur Formate, deren getexif() ohne Dekodieren auskommt (PNG lädt sonst alle Pixel,
            # Security-Review 1.12); Apple schreibt die Kennung nur in JPEG/HEIC
            if image.format not in _IDENTIFIER_FORMATS:
                return None
            note = image.getexif().get_ifd(_EXIF_IFD).get(_MAKERNOTE_TAG)
    except (OSError, ValueError, SyntaxError, EOFError, struct.error, Image.DecompressionBombError):
        return None  # optionale Metadaten: ohne Kennung entscheidet der Name
    if not isinstance(note, bytes):
        return None
    try:
        return _makernote_content_identifier(note)
    except (struct.error, ValueError):
        return None


def live_clip_transcode_args(name: str, out: str) -> list[str]:
    """ffmpeg-Aufruf für den media-worker (Sandbox, Arbeitsordner enthält nur die Eingabe):
    Live-Photo-Clip -> H.264-MP4 (max. 6 s, max. 1280 px breit, ohne Ton, ohne Metadaten,
    faststart), das jeder Browser inline abspielt - iPhone-Clips sind häufig HEVC. Nur Dateizugriff
    (-protocol_whitelist file), damit ein präparierter Container nichts nachladen kann."""
    return [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "file", "-threads", "2",
        "-f", "mov", "-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2", "-i", name,
        "-map", "0:v:0", "-t", str(LIVE_CLIP_MAX_SECONDS), "-an", "-dn", "-sn",
        "-map_metadata", "-1", "-map_chapters", "-1",
        # ffmpeg dreht nach der Display-Matrix (iPhone: 1920x1440 mit 90°) vor dem Filter; setsar=1,
        # damit das Rundungs-Pixelverhältnis von -2 nicht im Ergebnis landet.
        "-vf", f"scale='min({LIVE_CLIP_MAX_WIDTH},iw)':-2,setsar=1,format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "26",
        "-movflags", "+faststart", "-f", "mp4", "-y", out,
    ]


def live_clip_sanitize_args(name: str, out: str) -> list[str]:
    """Clip von vor 1.10 (schon H.264-MP4) ohne Container-Metadaten neu verpacken (-c copy)."""
    return [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "file", "-threads", "2",
        "-f", "mov", "-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2", "-i", name,
        "-map", "0:v:0", "-an", "-dn", "-sn", "-map_metadata", "-1", "-map_chapters", "-1",
        "-c", "copy", "-movflags", "+faststart", "-f", "mp4", "-y", out,
    ]
