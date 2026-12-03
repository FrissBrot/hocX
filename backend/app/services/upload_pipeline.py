"""Shared core of every internal (non-abgabebox) upload path: protocol images, gallery
uploads, word-import documents. Each of the three FileService.save_* methods differs only in
where it decides to write the file, whether it wants perceptual-hash dedupe/a thumbnail, and
what its own caller-specific pre-checks are (exact duplicates are filtered before scanning) - everything past "I have validated,
already-scanned bytes and know where they go" is identical, and lives here as ingest_file().

Deliberately NOT shared with abgabebox-backend (see the upload-pipeline unification plan) -
that service stays fully isolated behind its own restricted Postgres role and never imports
main-backend code, so this module has no dependents there.

scan_status is always passed in by the caller rather than computed here: save_protocol_image
and save_gallery_uploads run on the request's event loop and need the non-blocking
scanner.scan_many() (awaited before calling ingest_file); save_word_import_document runs
inside a run_in_threadpool() worker thread with no event loop of its own and calls the plain
blocking scanner.scan_bytes() directly. Keeping the scan itself out of ingest_file lets it stay
a plain synchronous function usable from both contexts, instead of forcing a sync/async bridge
(e.g. asyncio.run()) onto the already-threadpooled word-import path for no benefit."""

from __future__ import annotations

import logging
import hashlib
import io
import re
import zipfile
import zlib
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from uuid import uuid4

import imagehash
from fastapi import HTTPException, UploadFile
from PIL import Image, ImageChops, ImageOps
from sqlalchemy import event, text, select, func
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.image_limits import ensure_decodable
from app.core.storage import MAIN, get_object_store, new_object_key
from app.models import StoredFile, Tenant
from app.models.entities import GalleryUploadJob
from app.repositories.file_repository import StoredFileRepository
from app.services.apple_media import (
    MAX_LIVE_CLIP_BYTES,
    identifiers_compatible,
    image_content_identifier,
    is_heic,
    is_live_clip,
    pair_live_clips,
)
from app.services.video_container import clip_content_identifier
from app.services.photo_quality import compute_quality_scores

_logger = logging.getLogger(__name__)

ALLOWED_IMAGE_MIME_TYPES = {
    "image/jpeg",
    "image/png",
    "image/gif",
    "image/webp",
    "image/bmp",
    "image/tiff",
}
# Typen, die die Dateiroute inline ausliefert (Security-Audit 2026-11-28, C-04): nur Rasterbilder,
# PDF und der Live-Photo-Clip - nie SVG/HTML, auch wenn ein Import einen solchen MIME-Wert mitbringt.
INLINE_SAFE_MIME_TYPES = frozenset(ALLOWED_IMAGE_MIME_TYPES | {"image/heic", "image/heif", "application/pdf", "video/mp4"})
WORD_IMPORT_MIME_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PDF_MIME_TYPE = "application/pdf"
WORD_IMPORT_ALLOWED_MIME_TYPES = {WORD_IMPORT_MIME_TYPE, PDF_MIME_TYPE}

MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB

# Galerie: gleiche Bildgrenze direkt und im ZIP; passend zum ClamAV-Streamlimit.
GALLERY_DIRECT_IMAGE_MAX_BYTES = 100 * 1024**2
GALLERY_ZIP_MAX_BYTES = 10 * 1024**3
GALLERY_ZIP_MAX_EXPANDED_BYTES = 20 * 1024**3
GALLERY_ZIP_MAX_ENTRIES = 10_000
GALLERY_REQUEST_MAX_BYTES = GALLERY_ZIP_MAX_BYTES + 1024**2  # Multipart-Overhead

# Galerie-Videos (1.8.0): je Datei bis 1 GiB, passend zu clamd StreamMaxLength 1100M. Verarbeitet
# wird pfadbasiert (ingest_file_from_path), nie als Bytes im Speicher.
GALLERY_VIDEO_MAX_BYTES = 1024**3
HASH_CHUNK_BYTES = 8 * 1024 * 1024

# Protokollbilder und Word-Import behalten ihre kleineren Grenzen.
MAX_ZIP_ENTRIES = 300
MAX_ZIP_TOTAL_BYTES = 100 * 1024 * 1024

# Hamming-Distanz (von 64 Bit) zweier pHashes, ab der zwei Bilder als "wahrscheinlich
# dasselbe Motiv" gelten - empirischer Richtwert, bei Bedarf anhand echter Fehlalarme
# nachjustieren.
PERCEPTUAL_DUPLICATE_THRESHOLD = 5

# Vorschaubilder fuer die "Dateien"-Uebersicht: klein genug, dass ein Grid mit vielen
# Kacheln fluessig laedt, aber noch erkennbar - die Originaldatei wird nur beim Klick
# ins Lightbox (volle Aufloesung) nachgeladen.
THUMBNAIL_MAX_DIMENSION = 480
THUMBNAIL_JPEG_QUALITY = 78


# SECURITY: the client-sent Content-Type header is fully attacker-controlled and must never be
# trusted on its own - a file with a forged image mime type could smuggle arbitrary content
# into storage. Check the actual file signature (magic bytes) against the claimed mime type
# before persisting anything.
def _content_matches_mime(content: bytes, mime: str) -> bool:
    head = content[:16]
    if mime == "image/jpeg":
        return head.startswith(b"\xff\xd8\xff")
    if mime == "image/png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if mime == "image/gif":
        return head.startswith((b"GIF87a", b"GIF89a"))
    if mime == "image/webp":
        return head.startswith(b"RIFF") and content[8:12] == b"WEBP"
    if mime == "image/bmp":
        return head.startswith(b"BM")
    if mime == "image/tiff":
        return head.startswith(b"II*\x00") or head.startswith(b"MM\x00*")
    if mime == WORD_IMPORT_MIME_TYPE:
        return head.startswith(b"PK\x03\x04")  # .docx is a ZIP archive
    if mime == PDF_MIME_TYPE:
        return head.startswith(b"%PDF-")
    return False


def _sniff_word_import_mime(content: bytes) -> str | None:
    """Determines the real file type from content bytes alone (never the client-supplied
    filename/Content-Type, see _content_matches_mime above) - returns None for anything
    that isn't one of the two formats the word-import tool understands."""
    for mime in WORD_IMPORT_ALLOWED_MIME_TYPES:
        if _content_matches_mime(content, mime):
            return mime
    return None


# "Dateien"-Seite (POST /files/document-uploads): allow-list of document formats by extension.
# The extension only picks *which* signature check applies and what mime type gets stored -
# the content itself must still match it (see _sniff_document_mime), so a renamed .exe never
# gets through as .pdf. Images are deliberately absent (they belong on the "Fotos" page).
_OOXML_ODF_ZIP_MIMES = {
    ".docx": WORD_IMPORT_MIME_TYPE,
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    ".zip": "application/zip",
}
_LEGACY_OFFICE_MIMES = {
    ".doc": "application/msword",
    ".xls": "application/vnd.ms-excel",
    ".ppt": "application/vnd.ms-powerpoint",
}
_PLAIN_TEXT_MIMES = {".txt": "text/plain", ".csv": "text/csv", ".md": "text/markdown"}
DOCUMENT_UPLOAD_EXTENSIONS = tuple(
    sorted({".pdf", ".rtf", *_OOXML_ODF_ZIP_MIMES, *_LEGACY_OFFICE_MIMES, *_PLAIN_TEXT_MIMES})
)


def _sniff_document_mime(content: bytes, filename: str) -> str | None:
    """Same idea as _sniff_image_mime, for the "Dateien" upload window - returns None unless
    the filename's extension is on the document allow-list *and* the content's own magic
    bytes agree with it (plain-text formats have no signature: they just must not look
    binary)."""
    extension = Path(filename).suffix.lower()
    head = content[:8]
    if extension == ".pdf":
        return PDF_MIME_TYPE if _content_matches_mime(content, PDF_MIME_TYPE) else None
    if extension in _OOXML_ODF_ZIP_MIMES:
        return _OOXML_ODF_ZIP_MIMES[extension] if head.startswith(b"PK\x03\x04") else None
    if extension in _LEGACY_OFFICE_MIMES:
        return _LEGACY_OFFICE_MIMES[extension] if head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1") else None
    if extension == ".rtf":
        return "application/rtf" if head.startswith(b"{\\rtf") else None
    if extension in _PLAIN_TEXT_MIMES:
        return _PLAIN_TEXT_MIMES[extension] if b"\x00" not in content[:8192] else None
    return None


def _sniff_image_mime(content: bytes) -> str | None:
    """Same idea as _sniff_word_import_mime, for the gallery upload window - returns None
    for anything whose magic bytes don't match one of ALLOWED_IMAGE_MIME_TYPES or a HEIC/HEIF
    (see apple_media - the gallery converts those to JPEG before ingest_file ever sees them,
    so "image/heic" is only ever returned to the callers that decide what to convert)."""
    for mime in ALLOWED_IMAGE_MIME_TYPES:
        if _content_matches_mime(content, mime):
            return mime
    if is_heic(content):
        return "image/heic"
    return None


def _sniff_live_clip_mime(content: bytes) -> str | None:
    """Live-Photo-Clip (MP4/QuickTime nach ftyp-Marke; umgewandelt wird im media-worker)."""
    return "video/mp4" if is_live_clip(content) else None


def _extract_matching_files_from_zip(
    content: bytes, *, sniff: Callable[[bytes], str | None], empty_message: str
) -> tuple[list[tuple[str, bytes]], list[str]]:
    """Unpacks a ZIP upload entirely in memory: only entries `sniff` recognizes by magic
    bytes (never the entry name) are kept and returned. Everything else (folders, junk like
    __MACOSX/.DS_Store, files of the wrong type) is silently skipped - nothing from the
    archive other than the matched entries ever touches disk, so there is nothing left to
    clean up afterwards. Entry count/size are capped to guard against zip bombs (declared,
    not actual, size - sufficient here since uploads require an authenticated writer, not
    an anonymous endpoint). Used by extract_word_import_files_from_zip below - the gallery
    upload window's own ZIP handling instead streams off disk, see iter_gallery_zip_entries."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        return [], ["ZIP-Datei ist beschädigt oder ungültig"]

    entries = [info for info in archive.infolist() if not info.is_dir()]
    matched: list[tuple[str, bytes]] = []
    notes: list[str] = []
    total_bytes = 0
    for info in entries[:MAX_ZIP_ENTRIES]:
        name = Path(info.filename).name
        if not name or name.startswith("."):
            continue
        if info.file_size > MAX_UPLOAD_BYTES:
            notes.append(f"{name}: zu gross, übersprungen")
            continue
        total_bytes += info.file_size
        if total_bytes > MAX_ZIP_TOTAL_BYTES:
            notes.append("ZIP-Inhalt zu gross - restliche Dateien wurden ignoriert")
            break
        try:
            entry_bytes = archive.read(info)
        except (zipfile.BadZipFile, zlib.error, OSError):
            # A single corrupt entry (CRC mismatch, truncated data) previously aborted
            # the whole upload with an unhandled 500 instead of a clean partial-success
            # response, unlike every other per-entry issue here (oversized, wrong mime),
            # which is skipped with a note (audit finding, 2026-08-25).
            notes.append(f"{name}: beschädigter ZIP-Eintrag, übersprungen")
            continue
        if sniff(entry_bytes) is None:
            continue
        matched.append((name, entry_bytes))

    if len(entries) > MAX_ZIP_ENTRIES:
        notes.append(f"ZIP enthält mehr als {MAX_ZIP_ENTRIES} Dateien - restliche wurden ignoriert")
    if not matched and not notes:
        notes.append(empty_message)
    return matched, notes


def extract_word_import_files_from_zip(content: bytes) -> tuple[list[tuple[str, bytes]], list[str]]:
    """ZIP upload for the word-import queue - keeps only entries that are genuinely a .docx
    or .pdf, see _extract_matching_files_from_zip above."""
    return _extract_matching_files_from_zip(
        content, sniff=_sniff_word_import_mime, empty_message="ZIP enthält keine Word- oder PDF-Dateien"
    )


@dataclass(frozen=True)
class GalleryZipClip:
    """Live-Photo-Clip (.mov/.mp4) eines ZIP-Eintrags - wird von iter_gallery_zip_entries
    immer direkt nach dem zugehoerigen Bild geliefert (image_name = dessen Dateiname)."""

    image_name: str
    content: bytes


@dataclass(frozen=True)
class GalleryZipVideo:
    """Galerie-Video eines ZIP-Eintrags (1.10). ``extract(Zielordner)`` entpackt es erst bei Bedarf
    gestreamt auf die Platte (nie in den Speicher, höchstens Grenze+1 Byte) und gibt den Pfad oder
    einen Ablehnungscode zurück; nur gültig, solange iter_gallery_zip_entries nicht weiterläuft."""

    name: str
    size: int
    extract: Callable[[Path], "Path | str"]


@dataclass(frozen=True)
class GalleryZipRejection:
    """Abgelehnter ZIP-Eintrag bzw. ganzes ZIP (Upload-Verlauf: Ablehnungs-Zeile im Vorgang).
    code: too_large, zip_entry_corrupt, not_image, zip_invalid. message: der bisherige Text für
    gallery_upload_job.errors (None, wenn nur zusammengefasst gemeldet wird, z. B. Nicht-Bilder)."""

    name: str
    code: str
    message: str | None
    size: int | None = None


_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


def safe_entry_name(name: str) -> str:
    """Reiner Dateiname aus einem ZIP-/Upload-Namen: Windows-ZIPs trennen Ordner mit «\\», die
    beim späteren ZIP-Download sonst als Pfad gelesen würden (Audit Dateien/Fotos). Steuerzeichen
    werden entfernt."""
    cleaned = _CONTROL_CHARS.sub("", (name or "").replace("\\", "/"))
    return PurePosixPath(cleaned).name


def inspect_gallery_zip(path: Path) -> int:
    """Prüft Metadaten ohne Entpacken; liefert eine konservative Speicherreservierung."""
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
            if len(entries) > GALLERY_ZIP_MAX_ENTRIES:
                raise HTTPException(413, f"ZIP enthält mehr als {GALLERY_ZIP_MAX_ENTRIES} Einträge")
            if any(info.flag_bits & 1 for info in entries):
                raise HTTPException(400, "Passwortgeschützte ZIP-Dateien werden nicht unterstützt")
            expanded = sum(info.file_size for info in entries)
            if expanded > GALLERY_ZIP_MAX_EXPANDED_BYTES:
                raise HTTPException(413, "ZIP ist entpackt grösser als 20 GB")
            return expanded
    except zipfile.BadZipFile:
        # Erwarteter Eingabefehler (kaputte/keine ZIP): kuratierte Meldung ohne Ursache, sonst
        # schriebe der globale HTTPException-Handler jeden solchen Upload ins Fehlerprotokoll.
        raise HTTPException(400, "ZIP-Datei ist beschädigt oder ungültig") from None
    except OSError as exc:
        # Lesefehler der Staging-Datei: unerwartet, bleibt über __cause__ im Fehlerprotokoll.
        raise HTTPException(400, "ZIP-Datei ist beschädigt oder ungültig") from exc


def iter_gallery_zip_entries(path: Path) -> Iterator[tuple[str, bytes] | GalleryZipClip | GalleryZipVideo | GalleryZipRejection | str]:
    """Entpackt einzeln und begrenzt; direkte Bilder und ZIP-Bilder haben dieselbe Grenze. Videos
    (1.10, nicht als Live-Clip gepaart) kommen als GalleryZipVideo, bis 1 GiB.
    Abgelehnte Einträge kommen als GalleryZipRejection (Upload-Verlauf), reine Hinweise als str."""
    try:
        inspect_gallery_zip(path)
    except HTTPException as exc:
        yield GalleryZipRejection(name="", code="zip_invalid", message=str(exc.detail))
        return
    with zipfile.ZipFile(path) as archive:
        entries = [info for info in archive.infolist() if not info.is_dir()]
        clip_for_image = pair_live_clips([info.filename for info in entries])
        paired_clip_indexes = set(clip_for_image.values())
        skipped_non_images = 0
        matched_any = False
        for index, info in enumerate(entries):
            if index in paired_clip_indexes:
                continue
            name = safe_entry_name(info.filename)
            if not name or name.startswith("."):
                continue
            if _zip_video_wanted(name):
                if info.file_size > GALLERY_VIDEO_MAX_BYTES:
                    yield GalleryZipRejection(name, "too_large", f"{name}: zu gross (maximal {GALLERY_VIDEO_MAX_BYTES // 1024**2} MB), übersprungen", info.file_size)
                    continue
                matched_any = True
                yield GalleryZipVideo(name=name, size=int(info.file_size), extract=lambda target_dir, info=info: _extract_zip_video(archive, info, target_dir))
                continue
            if info.file_size > GALLERY_DIRECT_IMAGE_MAX_BYTES:
                yield GalleryZipRejection(name, "too_large", f"{name}: zu gross (maximal 100 MB), übersprungen", info.file_size)
                continue
            try:
                with archive.open(info) as source:
                    entry_bytes = source.read(GALLERY_DIRECT_IMAGE_MAX_BYTES + 1)
                if len(entry_bytes) > GALLERY_DIRECT_IMAGE_MAX_BYTES:
                    yield GalleryZipRejection(name, "too_large", f"{name}: zu gross, übersprungen", info.file_size)
                    continue
            except (zipfile.BadZipFile, zlib.error, OSError, RuntimeError, NotImplementedError):
                yield GalleryZipRejection(name, "zip_entry_corrupt", f"{name}: beschädigter oder nicht unterstützter ZIP-Eintrag, übersprungen", info.file_size)
                continue
            if _sniff_image_mime(entry_bytes) is None:
                skipped_non_images += 1
                # Einzeln als Zeile im Vorgang, im Text weiter zusammengefasst (unten)
                yield GalleryZipRejection(name, "not_image", None, info.file_size)
                continue
            matched_any = True
            yield (name, entry_bytes)
            clip_index = clip_for_image.get(index)
            if clip_index is None:
                continue
            clip_info = entries[clip_index]
            clip_name = safe_entry_name(clip_info.filename)
            own_video = bool(clip_name) and _zip_video_wanted(clip_name) and clip_info.file_size <= GALLERY_VIDEO_MAX_BYTES
            if clip_info.file_size > MAX_LIVE_CLIP_BYTES:
                # Kein Live-Photo-Clip (die sind wenige MB), sondern ein gleichnamiges Video
                if own_video:
                    yield GalleryZipVideo(name=clip_name, size=int(clip_info.file_size), extract=lambda target_dir, info=clip_info: _extract_zip_video(archive, info, target_dir))
                elif clip_name and _zip_video_wanted(clip_name):
                    yield GalleryZipRejection(clip_name, "too_large", f"{clip_name}: zu gross (maximal {GALLERY_VIDEO_MAX_BYTES // 1024**2} MB), übersprungen", clip_info.file_size)
                else:
                    yield f"{name}: Live-Photo-Video zu gross, als normales Foto gespeichert"
                continue
            try:
                with archive.open(clip_info) as source:
                    clip_bytes = source.read(MAX_LIVE_CLIP_BYTES + 1)
            except (zipfile.BadZipFile, zlib.error, OSError, RuntimeError, NotImplementedError):
                yield f"{name}: Live-Photo-Video beschädigt, als normales Foto gespeichert"
                continue
            if not identifiers_compatible(image_content_identifier(entry_bytes), clip_content_identifier(clip_bytes)):
                # Apple-Kennungen passen nicht (1.12): gleichnamiges, aber fremdes Video - nicht als
                # Live Photo anhängen, sondern wie jedes andere Video behandeln
                if own_video:
                    yield GalleryZipVideo(name=clip_name, size=int(clip_info.file_size), extract=lambda target_dir, info=clip_info: _extract_zip_video(archive, info, target_dir))
                else:
                    yield f"{name}: gleichnamiges Video gehört nicht zu diesem Foto, als normales Foto gespeichert"
                continue
            if len(clip_bytes) <= MAX_LIVE_CLIP_BYTES and _sniff_live_clip_mime(clip_bytes) is not None:
                yield GalleryZipClip(image_name=name, content=clip_bytes)
        # Nicht-Bilder (PDF, Video …) nicht still verschwinden lassen (Audit Dateien/Fotos) - ein
        # zusammengefasster Hinweis. Ohne ein einziges Bild meldet _ingest_gallery_zip ohnehin
        # «ZIP enthält keine Bilddateien».
        if skipped_non_images and matched_any:
            if skipped_non_images == 1:
                yield "1 Datei ohne Bildinhalt übersprungen (kein Bild)"
            else:
                yield f"{skipped_non_images} Dateien ohne Bildinhalt übersprungen (kein Bild)"


def _zip_video_wanted(name: str) -> bool:
    from app.core.config import settings
    from app.services.media_kind import is_gallery_video_name

    return bool(settings.video_uploads_enabled) and is_gallery_video_name(name)


def _extract_zip_video(archive: zipfile.ZipFile, info: zipfile.ZipInfo, target_dir: Path) -> "Path | str":
    """ZIP-Eintrag gestreamt auf die Platte: höchstens Grenze+1 und angegeben+1 Byte (Zip-Bomb)."""
    import shutil

    target_dir.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(target_dir).free < int(info.file_size) + STAGE_DISK_RESERVE_BYTES:
        return "disk_full"
    target = target_dir / f"zip-{uuid4().hex}.video"
    allowed = min(GALLERY_VIDEO_MAX_BYTES, int(info.file_size)) + 1
    written = 0
    try:
        with archive.open(info) as source, target.open("wb") as sink:
            while written < allowed:
                chunk = source.read(min(STAGE_CHUNK_BYTES, allowed - written))
                if not chunk:
                    break
                sink.write(chunk)
                written += len(chunk)
    except (zipfile.BadZipFile, zlib.error, OSError, RuntimeError, NotImplementedError, EOFError, ValueError):
        target.unlink(missing_ok=True)
        return "zip_entry_corrupt"
    if written > GALLERY_VIDEO_MAX_BYTES:
        target.unlink(missing_ok=True)
        return "too_large"
    if written > info.file_size:
        target.unlink(missing_ok=True)
        return "zip_entry_corrupt"
    return target


STAGE_CHUNK_BYTES = 4 * 1024 * 1024  # 4 MB
# Mindestens so viel Platz bleibt beim Zwischenspeichern frei (gleiche Reserve wie
# upload_admission). Unbekannte Grössen werden während des Schreibens geprüft statt vorab
# den Platz für max_bytes (bis 10 GiB) zu verlangen.
STAGE_DISK_RESERVE_BYTES = 256 * 1024**2


def _ensure_free_space(target_dir: Path, needed: int) -> None:
    import shutil

    if shutil.disk_usage(target_dir).free < needed + STAGE_DISK_RESERVE_BYTES:
        raise HTTPException(507, "Zu wenig freier Speicher für den Upload")


async def stage_upload_to_disk(file: UploadFile, *, target_dir: Path, max_bytes: int, suffix: str) -> Path:
    """Kopiert begrenzt auf Platte und räumt auch bei Abbruch/Plattenfehlern auf."""
    from starlette.concurrency import run_in_threadpool

    if file.size is not None and file.size > max_bytes:
        raise HTTPException(413, f"{file.filename or 'Datei'}: zu gross (maximal {max_bytes // 1024**2} MB)")
    target_dir.mkdir(parents=True, exist_ok=True)
    from app.gallery_upload_route import GalleryTemporaryFile
    if isinstance(file.file, GalleryTemporaryFile):
        target_path = target_dir / f"{uuid4().hex}{suffix}"
        return await run_in_threadpool(file.file.adopt, target_path)
    _ensure_free_space(target_dir, file.size or 0)
    target_path = target_dir / f"{uuid4().hex}{suffix}"
    written = 0
    try:
        with target_path.open("wb") as handle:
            while chunk := await file.read(STAGE_CHUNK_BYTES):
                written += len(chunk)
                if written > max_bytes:
                    raise HTTPException(413, f"{file.filename or 'Datei'}: zu gross (maximal {max_bytes // 1024**2} MB)")
                if file.size is None:
                    _ensure_free_space(target_dir, len(chunk))
                await run_in_threadpool(handle.write, chunk)
        return target_path
    except BaseException:
        target_path.unlink(missing_ok=True)
        raise



def _compute_perceptual_hash(content: bytes, mime: str) -> str | None:
    """DCT-based perceptual hash (pHash) for the tenant-wide "sieht aus wie ein bereits
    hochgeladenes Bild"-Warnung. Returns None for non-image mime types or content PIL can't
    decode (e.g. a truncated file that still happened to pass the magic-byte check)."""
    if mime not in ALLOWED_IMAGE_MIME_TYPES:
        return None
    try:
        with Image.open(io.BytesIO(content)) as image:
            return str(perceptual_hash_of_image(ensure_decodable(image)))
    except Exception:
        return None


# Ein Rand gilt nur als "Letterbox", wenn er (fast) schwarz oder (fast) weiss ist - ein
# dunkler Himmel in der Bildecke darf nicht als Rand weggeschnitten werden.
_BORDER_COLOR_TOLERANCE = 24
_BORDER_MIN_CONTENT_FRACTION = 0.4
_BORDER_EDGE_MIN_CONTENT_FRACTION = 0.5


def _crop_uniform_border(image: Image.Image) -> Image.Image:
    """Schneidet einen einfarbigen schwarzen/weissen Rand ab (Screenshots, Story-/Letterbox-
    Exporte). Ohne das hasht ein und dasselbe Foto mit Rahmen voellig anders als das
    Original (Hamming-Distanz ~20 statt <5), weil der pHash das Gesamtbild auf 32x32
    herunterrechnet und der Rand einen grossen Teil davon einnimmt. Schneidet nichts ab,
    wenn die vier Ecken nicht dieselbe Randfarbe haben oder weniger als
    _BORDER_MIN_CONTENT_FRACTION der Flaeche als Inhalt uebrig bliebe."""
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
    """Ein echter Rahmen umschliesst ein Bild, dessen vier Kanten (fast) komplett Inhalt sind.
    Ein Objekt auf dunklem/hellem Hintergrund (z. B. der Kreis eines Testbilds oder ein
    Motiv auf schwarzem Tuch) beruehrt seine Bounding-Box dagegen nur punktuell - dort waere
    der Zuschnitt vom Zufall abhaengig (eine unscharfe Kopie wuerde ploetzlich zugeschnitten,
    das scharfe Original nicht) und die beiden Hashes laegen weit auseinander."""
    left, top, right, bottom = box
    edges = ((left, top, right, top + 1), (left, bottom - 1, right, bottom), (left, top, left + 1, bottom), (right - 1, top, right, bottom))
    for edge in edges:
        strip = mask.crop(edge)
        length = strip.width * strip.height
        if strip.histogram()[255] < _BORDER_EDGE_MIN_CONTENT_FRACTION * length:
            return False
    return True


def perceptual_hash_of_image(image: Image.Image) -> imagehash.ImageHash:
    """pHash of what the user actually sees: EXIF rotation applied (a phone photo's pixels
    are stored sideways with an orientation tag - hashing them raw made the same photo
    differ from its already-rotated PNG/screenshot copy by ~26 bits) and a uniform border
    cropped off (see _crop_uniform_border). The single hash definition for both the upload
    duplicate warning and the "Aehnliche" series grouping."""
    return imagehash.phash(_crop_uniform_border(ImageOps.exif_transpose(image)))


def _perceptual_matches(perceptual_hash: str | None, candidates: list[tuple[int, str]]) -> list[int]:
    """Alle stored_file_ids innerhalb PERCEPTUAL_DUPLICATE_THRESHOLD (für die Sichtbarkeitsprüfung
    des Ähnlichkeitshinweises: das nächste Bild kann unsichtbar sein, ein anderes sichtbar)."""
    if perceptual_hash is None:
        return []
    this_hash = imagehash.hex_to_hash(perceptual_hash)
    return [
        candidate_id
        for candidate_id, candidate_hash in candidates
        if this_hash - imagehash.hex_to_hash(candidate_hash) <= PERCEPTUAL_DUPLICATE_THRESHOLD
    ]


def _closest_perceptual_match(perceptual_hash: str | None, candidates: list[tuple[int, str]]) -> int | None:
    """Returns the stored_file_id of the closest candidate within PERCEPTUAL_DUPLICATE_THRESHOLD,
    or None if there's no hash to compare or nothing close enough."""
    if perceptual_hash is None:
        return None
    this_hash = imagehash.hex_to_hash(perceptual_hash)
    best_id: int | None = None
    best_distance = PERCEPTUAL_DUPLICATE_THRESHOLD + 1
    for candidate_id, candidate_hash in candidates:
        distance = this_hash - imagehash.hex_to_hash(candidate_hash)
        if distance <= PERCEPTUAL_DUPLICATE_THRESHOLD and distance < best_distance:
            best_id, best_distance = candidate_id, distance
    return best_id


def generate_thumbnail_bytes(content: bytes) -> tuple[bytes, int, int] | None:
    """Downscaled JPEG preview for the "Dateien" grid, plus the original's (width, height) -
    read here for free since exif_transpose() already decodes the full image, sparing
    callers a second PIL decode just to learn the dimensions (see StoredFile.width/height).
    Dimensions are taken post-transpose so they match what's actually rendered (a portrait
    phone photo with a rotation EXIF tag reports portrait, not its sensor's landscape byte
    layout). Returns None for content PIL can't decode (e.g. a truncated file that still
    passed the magic-byte check) - callers fall back to serving/linking the original then."""
    try:
        with Image.open(io.BytesIO(content)) as image:
            image = ImageOps.exif_transpose(ensure_decodable(image))  # respect camera rotation metadata
            width, height = image.size
            image.thumbnail((THUMBNAIL_MAX_DIMENSION, THUMBNAIL_MAX_DIMENSION))
            if image.mode not in ("RGB", "L"):
                image = image.convert("RGB")
            buffer = io.BytesIO()
            image.save(buffer, format="JPEG", quality=THUMBNAIL_JPEG_QUALITY)
            return buffer.getvalue(), width, height
    except Exception:
        return None


# Gemeinsamer Upload-Lock mit Galerie, Dokumenten und öffentlicher Abgabebox.
_TENANT_STORAGE_QUOTA_LOCK_NAMESPACE = 909100001


class UploadRejected(HTTPException):
    """Abgelehnte Datei mit maschinenlesbarem Grund (IMGMETA-012) - die Upload-Ergebnisse
    tragen `code`/`params`, das Frontend übersetzt sie; `detail` bleibt der bisherige deutsche
    Text für Aufrufer, die die Ausnahme weiterwerfen. Codes: too_large (max_mb), unsupported_format,
    scan_failed, infected, quota_exceeded."""

    def __init__(self, status_code: int, detail: str, *, code: str, params: dict[str, int | str] | None = None) -> None:
        super().__init__(status_code=status_code, detail=detail)
        self.code = code
        self.params = params or {}


def upload_failure(name: str, exc: HTTPException) -> dict:
    """Ein fehlgeschlagenes Datei-Ergebnis (UploadFileResult) aus einer Ablehnung."""
    return {
        "name": name,
        "status": "failed",
        "message": str(exc.detail),
        "code": getattr(exc, "code", None),
        "params": getattr(exc, "params", None) or {},
    }


def _enforce_tenant_storage_quota(db: Session, *, tenant_id: int, repo: StoredFileRepository, incoming_bytes: int) -> None:
    """Rejects an upload that would push the tenant over its admin-configured
    Tenant.storage_quota_bytes limit. Audit fix, 2026-09-17: this quota is computed and
    displayed everywhere (storage_service.py, the Speicher admin page shows "Kontingent
    überschritten") but was never actually enforced by any upload path - an admin's
    configured limit had zero effect on whether uploads kept succeeding. A tenant with no
    quota configured (quota_bytes is None, the default/common case) skips the check and
    the lock below entirely, since there's nothing to enforce.

    Guarded by a transaction-scoped Postgres advisory lock (pg_advisory_xact_lock) so two
    near-simultaneous uploads for the same tenant can't both observe "under quota" before
    either has actually written its bytes - the same TOCTOU class file_service.py's older,
    narrower protocol_image_storage_quota_mb check already guards against. Transaction-
    scoped rather than session-scoped: Postgres releases it automatically at this
    Session's next commit or rollback, so unlike a session-scoped lock there is no manual
    unlock call that could silently run on a different pooled connection than the one that
    acquired it (see file_service.py's _tenant_protocol_image_upload_lock, fixed the same
    way in this same audit round)."""
    tenant = db.get(Tenant, tenant_id)
    if tenant is None or tenant.storage_quota_bytes is None:
        return
    db.execute(
        text("SELECT pg_advisory_xact_lock(:ns, :tenant_id)"),
        {"ns": _TENANT_STORAGE_QUOTA_LOCK_NAMESPACE, "tenant_id": tenant_id},
    )
    db.flush()
    reservations = select(func.coalesce(func.sum(GalleryUploadJob.reserved_bytes), 0)).where(
        GalleryUploadJob.tenant_id == tenant_id, GalleryUploadJob.status.in_(["queued", "running"])
    )
    current_bytes = repo.total_bytes_for_tenant(db, tenant_id) + int(db.scalar(reservations) or 0)
    if current_bytes + incoming_bytes > tenant.storage_quota_bytes:
        raise UploadRejected(
            400,
            "Speicherkontingent des Mandanten erreicht - Datei wurde nicht gespeichert.",
            code="quota_exceeded",
        )


def enforce_tenant_storage_quota(db: Session, *, tenant_id: int, incoming_bytes: int) -> None:
    """Kontingentprüfung für Speicher ausserhalb von stored_file (Document-Studio-Assets): gleiche
    Sperre und gleiche Belegung wie bei Datei-Uploads. Wirft UploadRejected (code quota_exceeded)."""
    _enforce_tenant_storage_quota(db, tenant_id=tenant_id, repo=StoredFileRepository(), incoming_bytes=incoming_bytes)


# Audit MAIN-BE-015: ingest_file schreibt Original und Thumbnail vor dem Commit des Aufrufers.
# Scheitert dessen Commit (z. B. Sort-Index-Kollision bei parallelen Bild-Uploads), blieben die
# Dateien als Waisen liegen. Die Pfade werden deshalb an der Session vermerkt: ein Commit gibt
# sie frei, endet die Wurzel-Transaktion ohne Commit (Rollback/Close), werden sie gelöscht.
_UNCOMMITTED_UPLOAD_PATHS_KEY = "hocx_uncommitted_upload_paths"


def _track_uncommitted_path(db: Session, path: Path) -> None:
    db.info.setdefault(_UNCOMMITTED_UPLOAD_PATHS_KEY, []).append(path)


# Objekte im Objektspeicher (Original) werden sofort geschrieben, ihre Registrierung läuft in der
# Transaktion des Aufrufers. Ohne Commit bliebe ein unregistriertes Objekt zurück - es wird nach
# dem Rollback physisch wieder gelöscht (ohne Registereintrag, siehe discard_unregistered).
_UNCOMMITTED_UPLOAD_OBJECTS_KEY = "hocx_uncommitted_upload_objects"


def _track_uncommitted_object(db: Session, namespace: str, key: str) -> None:
    db.info.setdefault(_UNCOMMITTED_UPLOAD_OBJECTS_KEY, []).append((namespace, key))


@event.listens_for(Session, "after_commit")
def _forget_committed_upload_paths(session: Session) -> None:
    session.info.pop(_UNCOMMITTED_UPLOAD_PATHS_KEY, None)
    session.info.pop(_UNCOMMITTED_UPLOAD_OBJECTS_KEY, None)


@event.listens_for(Session, "after_transaction_end")
def _remove_uncommitted_upload_paths(session: Session, transaction) -> None:
    if transaction.parent is not None:
        return
    for path in session.info.pop(_UNCOMMITTED_UPLOAD_PATHS_KEY, None) or ():
        path.unlink(missing_ok=True)
    for namespace, key in session.info.pop(_UNCOMMITTED_UPLOAD_OBJECTS_KEY, None) or ():
        try:
            get_object_store().discard_unregistered(namespace, key)
        except Exception:  # noqa: BLE001 - best effort; ein Rest erscheint im Prüfbericht der Migration
            _logger.warning("Unregistriertes Upload-Objekt %s/%s konnte nicht entfernt werden", namespace, key, exc_info=True)


@dataclass(frozen=True)
class UploadPipelineResult:
    stored_file: StoredFile
    duplicate_warning: str | None


def ingest_file(
    db: Session,
    *,
    tenant_id: int,
    content: bytes,
    original_filename: str,
    scan_status: str,
    sniff: Callable[[bytes], str | None],
    max_bytes: int,
    storage_subdir_parts: tuple[str, ...],
    enable_perceptual_dedupe: bool,
    enable_thumbnail: bool,
    created_by: int | None,
    capture_quality_scores: bool = False,
    tags: list[str] | None = None,
    too_large_message: str | None = None,
    unsupported_format_message: str = "Dateiformat wird nicht unterstützt",
    infected_message: str = "Datei wurde von der Virenprüfung als infiziert erkannt und wurde nicht gespeichert",
    stored_file_repository: StoredFileRepository | None = None,
    tenant_hashes: list[tuple[int, str]] | None = None,
    similar_visible: Callable[[list[int]], bool] | None = None,
) -> UploadPipelineResult:
    """Validate -> (caller already scanned; here we only act on the verdict) -> write under
    upload_root/storage_subdir_parts/<uuid4><suffix> -> checksum -> optional pHash dedupe
    warning -> optional thumbnail -> StoredFile row. Flushes but does not commit - the caller
    attaches its own origin row (ProtocolImage/GalleryImage/WordImportDocument) in the same
    transaction and commits once, together.

    Every check here re-validates from scratch even when a caller (e.g. save_protocol_image's
    own pre-read Content-Type check) has already ruled out the same failure by a different
    route - harmless redundancy, not a behavior change, and it's what lets every upload path
    share this one function instead of trusting caller-specific bookkeeping.

    tenant_hashes lets a caller ingesting a whole batch in a loop (save_gallery_uploads)
    fetch the tenant's existing perceptual-hash list once up front and pass the same list
    into every call, instead of this function re-querying it per file (audit fix,
    2026-09-17: a 300-image ZIP into a tenant with 20k already-hashed images used to
    re-fetch and re-scan that ~20k-row list 300 times). This function appends each newly
    computed hash to the list it's given, so later files in the same batch still catch
    duplicates of earlier files in that same batch, not just pre-existing ones. A caller
    that ingests one file at a time (save_protocol_image, save_word_import_document)
    leaves this None and gets the previous per-call query behavior."""
    repo = stored_file_repository or StoredFileRepository()

    if len(content) > max_bytes:
        raise UploadRejected(
            413,
            too_large_message or f"Datei zu gross. Maximum {max_bytes // 1024 // 1024} MB",
            code="too_large",
            params={"max_mb": max_bytes // 1024 // 1024},
        )
    mime = sniff(content)
    if mime is None:
        raise UploadRejected(400, unsupported_format_message, code="unsupported_format")
    if scan_status == "error":
        raise UploadRejected(422, "Datei konnte nicht auf Schadsoftware geprüft werden (maximal 100 MB)", code="scan_failed")
    if scan_status == "infected":
        raise UploadRejected(400, infected_message, code="infected")

    _enforce_tenant_storage_quota(db, tenant_id=tenant_id, repo=repo, incoming_bytes=len(content))
    # Steuerzeichen (v. a. NUL) im Client-Dateinamen: PostgreSQL speichert NUL nicht, das INSERT
    # scheiterte mit DataError (400 plus Fehlerprotokoll; Nachtlauf 2026-11-25, Protokollbilder).
    # Ein Dateiname enthält nie sinnvoll Steuerzeichen - entfernen statt ablehnen.
    original_filename = _CONTROL_CHARS.sub("", original_filename or "").strip() or "datei"

    # Key relativ zu STORAGE_ROOT (Namespace "main"), wie bisher storage_path - die Endung wird
    # nur übernommen, wenn sie harmlos ist (safe_suffix), nie roh aus dem Client-Dateinamen.
    upload_prefix = Path(settings.upload_root).resolve().relative_to(Path(settings.storage_root).resolve()).as_posix()
    relative_path = new_object_key(
        *[part for part in (upload_prefix, *storage_subdir_parts) if part and part != "."],
        filename=original_filename,
    )
    # Schreibt über das Fence-/Journal-Protokoll in der Transaktion des Aufrufers (objstore_client).
    get_object_store().put_bytes(db, MAIN, relative_path, content, content_type=mime)
    _track_uncommitted_object(db, MAIN, relative_path)

    checksum = hashlib.sha256(content).hexdigest()
    perceptual_hash: str | None = None
    duplicate_warning: str | None = None
    if enable_perceptual_dedupe:
        perceptual_hash = _compute_perceptual_hash(content, mime)
        if perceptual_hash is not None:
            candidates = tenant_hashes if tenant_hashes is not None else repo.list_tenant_image_hashes(db, tenant_id)
            if similar_visible is not None:
                # Nur ähnliche Bilder, die die Person sehen darf (similar_visible fragt immer ab,
                # auch ohne Treffer - kein Orakel über unsichtbare Bilder, auch nicht über die Zeit)
                if similar_visible(_perceptual_matches(perceptual_hash, candidates)):
                    duplicate_warning = "Hinweis: Dieses Bild ähnelt einem bereits im Mandanten hochgeladenen Bild."
            elif _closest_perceptual_match(perceptual_hash, candidates) is not None:
                duplicate_warning = "Hinweis: Dieses Bild ähnelt einem bereits im Mandanten hochgeladenen Bild."

    stored_file = StoredFile(
        tenant_id=tenant_id,
        original_name=original_filename,
        mime_type=mime,
        storage_path=str(relative_path),
        file_size_bytes=len(content),
        checksum_sha256=checksum,
        perceptual_hash=perceptual_hash,
        tags=tags or [],
        created_by=created_by,
        scan_status=scan_status,
    )
    stored_file = repo.create(db, stored_file)  # add + flush, caller commits

    if tenant_hashes is not None and perceptual_hash is not None:
        tenant_hashes.append((stored_file.id, perceptual_hash))

    if capture_quality_scores:
        stored_file.sharpness_score, stored_file.exposure_score = compute_quality_scores(content)

    if enable_thumbnail:
        generated = generate_thumbnail_bytes(content)
        if generated is not None:
            thumbnail_bytes, width, height = generated
            thumbnail_root = Path(settings.thumbnail_root)
            thumbnail_root.mkdir(parents=True, exist_ok=True)
            thumbnail_target_path = thumbnail_root.resolve() / f"{stored_file.id}.jpg"
            thumbnail_target_path.write_bytes(thumbnail_bytes)
            _track_uncommitted_path(db, thumbnail_target_path)
            stored_file.thumbnail_path = thumbnail_target_path.name
            stored_file.width = width
            stored_file.height = height

    return UploadPipelineResult(stored_file=stored_file, duplicate_warning=duplicate_warning)


def sha256_of_file(path: Path) -> str:
    """SHA-256 in Blöcken (höchstens HASH_CHUNK_BYTES im Speicher)."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(HASH_CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def ingest_file_from_path(
    db: Session,
    *,
    tenant_id: int,
    path: Path,
    mime: str,
    checksum: str,
    original_filename: str,
    scan_status: str,
    max_bytes: int,
    storage_subdir_parts: tuple[str, ...],
    created_by: int | None,
    tags: list[str] | None = None,
    stored_file_repository: StoredFileRepository | None = None,
    count_quota: bool = True,
) -> StoredFile:
    """Wie ingest_file, aber für grosse Dateien (Galerie-Videos und ihre Kopien): die Datei liegt
    auf der Platte und wird nie ganz gelesen. Der Aufrufer hat Signatur (mime) und Prüfsumme
    (checksum, nach allen Änderungen an der Datei) bestimmt; hier: Grösse per stat, Virenbefund,
    Kontingent, Streaming in den Objektspeicher (Objekt wird bei Rollback wieder gelöscht), StoredFile
    ohne pHash und ohne Thumbnail. Flush, kein Commit."""
    repo = stored_file_repository or StoredFileRepository()
    size = path.stat().st_size
    if size > max_bytes:
        raise UploadRejected(413, f"Datei zu gross. Maximum {max_bytes // 1024 // 1024} MB", code="too_large",
                             params={"max_mb": max_bytes // 1024 // 1024})
    if scan_status == "error":
        raise UploadRejected(422, "Datei konnte nicht auf Schadsoftware geprüft werden", code="scan_failed")
    if scan_status == "infected":
        raise UploadRejected(400, "Datei wurde von der Virenprüfung als infiziert erkannt und wurde nicht gespeichert", code="infected")
    if count_quota:
        _enforce_tenant_storage_quota(db, tenant_id=tenant_id, repo=repo, incoming_bytes=size)
    original_filename = _CONTROL_CHARS.sub("", original_filename or "").strip() or "video"
    upload_prefix = Path(settings.upload_root).resolve().relative_to(Path(settings.storage_root).resolve()).as_posix()
    relative_path = new_object_key(
        *[part for part in (upload_prefix, *storage_subdir_parts) if part and part != "."],
        filename=original_filename,
    )
    get_object_store().put_large_file(db, MAIN, relative_path, path, sha256=checksum, content_type=mime)
    _track_uncommitted_object(db, MAIN, relative_path)
    stored_file = StoredFile(
        tenant_id=tenant_id,
        original_name=original_filename,
        mime_type=mime,
        storage_path=str(relative_path),
        file_size_bytes=size,
        checksum_sha256=checksum,
        tags=tags or [],
        created_by=created_by,
        scan_status=scan_status,
    )
    return repo.create(db, stored_file)

