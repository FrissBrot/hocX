"""Ansichtsstufe der Galerie (1.12): verkleinerte Fassung eines Fotos für den Foto-Viewer.

Zwischen Vorschaubild (480 px, Raster) und Original (3-10 MB aus dem Objektspeicher) liefert
``GET /api/stored-files/{id}/display?w=1280|2048`` eine Fassung in Bildschirmgrösse:

- WebP (JPEG, falls Pillow ohne WebP gebaut ist), Qualität 80, Orientierung angewendet, nie grösser
  als das Original, Farben nach sRGB umgerechnet und **ohne jede Metadaten** (kein EXIF/GPS/XMP/ICC).
  Darum ist die Fassung für alle Betrachter gleich - auch für Personen ohne Standortrecht - und darf
  im Browser lange zwischengespeichert werden.
- Lokaler Cache (``PHOTO_DISPLAY_CACHE_ROOT``) mit fester Obergrenze (``PHOTO_DISPLAY_CACHE_MAX_MB``):
  LRU nach letzter Nutzung (mtime, beim Abruf höchstens alle 10 Minuten aufgefrischt). Aufgeräumt
  wird opportunistisch nach dem Schreiben und vom Job ``photo_display_cache_cleanup``, der zusätzlich
  Einträge gelöschter bzw. ersetzter Dateien entfernt (auch nach einem Restore mit neu vergebenen
  IDs). Regenerierbar, kein Backup, kein Kontingent.
- Name ``<stored_file.id>-<sha256(storage_path)[:20]>-<breite>.<ext>``: der Objektschlüssel ist
  eindeutig je Inhalt. Ein nach einem Restore wiederverwendeter ID-Wert oder ein neu geschriebenes
  Objekt (Aufnahmedatum, capture_date_file_sync) trifft deshalb nie eine veraltete Fassung.
- Atomar geschrieben (tmp + rename); dasselbe Bild wird je Breite nur einmal gleichzeitig erzeugt
  (Datei-Lock über die uvicorn-Worker hinweg), höchstens ``GENERATION_CONCURRENCY`` Bilder je
  Prozess gleichzeitig, wenige Wartende, der Rest bekommt 503.
"""

from __future__ import annotations

import errno
import fcntl
import hashlib
import io
import logging
import os
import re
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError, features

from app.core.config import settings
from app.core.image_limits import ImageTooLarge, ensure_decodable

_logger = logging.getLogger(__name__)

try:  # HEIC/HEIF (iPhone) wie im übrigen Backend
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # pragma: no cover - pillow_heif ist Teil der Abhängigkeiten  # noqa: BLE001
    pass

DISPLAY_WIDTHS = (1280, 2048)
DISPLAY_QUALITY = 80
# Sehr hohe Bilder (Panorama hochkant) nicht beliebig hoch: höchstens doppelte Breite.
_MAX_HEIGHT_FACTOR = 2

USE_WEBP = bool(features.check("webp"))
DISPLAY_FORMAT = "WEBP" if USE_WEBP else "JPEG"
DISPLAY_MEDIA_TYPE = "image/webp" if USE_WEBP else "image/jpeg"
DISPLAY_EXTENSION = "webp" if USE_WEBP else "jpg"
# Nur Fotoformate dekodieren (Pillow erkennt das Format am Inhalt, nicht am MIME-Typ).
_INPUT_FORMATS = ("JPEG", "PNG", "WEBP", "HEIF", "TIFF", "GIF")


def _input_formats() -> list[str]:
    Image.init()
    return [name for name in _INPUT_FORMATS if name in Image.OPEN]

GENERATION_CONCURRENCY = 2
# Höchstens so viele Anfragen je Prozess warten auf eine Erzeugung (Datei-Lock oder Platz) - jede
# belegt einen Threadpool-Platz; der Rest bekommt sofort 503 (Security-Review 1.12).
MAX_WAITING = 6
WAIT_SECONDS = 20.0
_slots = threading.BoundedSemaphore(GENERATION_CONCURRENCY)
_in_flight = 0
_in_flight_lock = threading.Lock()

# LRU: Zugriffszeit nur alle 10 Minuten auffrischen (spart Schreibzugriffe bei schnellem Blättern).
TOUCH_INTERVAL_SECONDS = 600
# Opportunistisches Aufräumen nach dem Schreiben: frühestens alle 60 s oder nach 5 % der Obergrenze.
_PRUNE_MIN_INTERVAL_SECONDS = 60.0
_PRUNE_WRITE_RATIO = 0.05
# Aufräumen bis auf 90 % der Obergrenze, damit nicht jeder Schreibvorgang wieder aufräumt.
PRUNE_TARGET_RATIO = 0.9
# Liegengebliebene Temp-/Lock-Dateien (abgebrochener Prozess) nach einer Stunde entfernen.
_STALE_SECONDS = 3600
# Negativ-Cache: ein nicht dekodierbares (oder zu grosses) Bild wird eine Stunde lang nicht erneut
# geladen. Marker ".<eintrag>.bad" - der Aufräumer entfernt ihn wie andere Punkt-Dateien nach 1 h.
NEGATIVE_CACHE_SECONDS = _STALE_SECONDS
# Ohne DCT-Skalierung (alles ausser JPEG) wird das Bild voll dekodiert: für die Ansicht höchstens
# 50 MP (~150-200 MB dekodiert) statt der allgemeinen 80 MP. Grössere bekommen 404, der Viewer
# fällt aufs Original zurück. JPEG bis zum allgemeinen Limit (draft() dekodiert verkleinert).
NON_JPEG_PIXEL_LIMIT = 50_000_000

_NAME_RE = re.compile(r"^(\d+)-([0-9a-f]{20})-(\d+)\.(webp|jpg)$")
_prune_state_lock = threading.Lock()
_last_prune = 0.0
_written_since_prune = 0
_unwritable_logged = False


class DisplayBusy(Exception):
    """Gerade zu viele Ansichten in Arbeit - später erneut versuchen (HTTP 503)."""


@dataclass(frozen=True)
class DisplaySource:
    """Was für die Erzeugung nötig ist - ohne ORM-Objekt, damit die DB-Verbindung vorher frei ist."""

    stored_file_id: int
    storage_path: str
    namespace: str


def cache_root() -> Path:
    return Path(settings.photo_display_cache_root).resolve()


def max_bytes() -> int:
    return int(settings.photo_display_cache_max_mb) * 1024 * 1024


def _key_hash(storage_path: str) -> str:
    return hashlib.sha256(storage_path.encode("utf-8")).hexdigest()[:20]


def entry_name(stored_file_id: int, storage_path: str, width: int, extension: str = DISPLAY_EXTENSION) -> str:
    return f"{int(stored_file_id)}-{_key_hash(storage_path)}-{int(width)}.{extension}"


def entry_path(stored_file_id: int, storage_path: str, width: int) -> Path:
    return cache_root() / entry_name(stored_file_id, storage_path, width)


def entry_paths(stored_file_id: int, storage_path: str | None) -> list[Path]:
    """Alle möglichen Einträge einer Datei (Löschen nach dem Commit, FileEraser/Mandant-Löschung)."""
    if not storage_path:
        return []
    root = cache_root()
    return [root / entry_name(stored_file_id, storage_path, width, ext) for width in DISPLAY_WIDTHS for ext in ("webp", "jpg")]


def unlink_entries(stored_file_id: int, storage_path: str | None) -> None:
    for path in entry_paths(stored_file_id, storage_path):
        try:
            path.unlink(missing_ok=True)
        except OSError:  # Cache: der Aufräumjob holt es nach
            _logger.warning("Ansicht %s konnte nicht gelöscht werden", path.name, exc_info=True)


# ── Erzeugung ────────────────────────────────────────────────────────────────────────────────


def _to_srgb(image: Image.Image) -> Image.Image:
    """Eingebettetes Farbprofil (z. B. Display P3 vom iPhone) nach sRGB umrechnen, damit die Farben
    ohne Profil stimmen. Best effort: ein kaputtes Profil ändert nur die Farbtreue."""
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


def render_display(content: bytes, width: int) -> bytes | None:
    """Verkleinerte Fassung ohne Metadaten oder None, wenn Pillow das Bild nicht dekodieren kann.
    JPEG wird per draft() direkt verkleinert dekodiert (DCT-Skalierung), andere Formate über
    reduce() in thumbnail() - der Speicherbedarf bleibt weit unter dem des vollen Bildes."""
    if width not in DISPLAY_WIDTHS:
        raise ValueError("Ungültige Breite")
    try:
        with Image.open(io.BytesIO(content), formats=_input_formats()) as opened:
            ensure_decodable(opened)
            if opened.format not in ("JPEG", "MPO"):
                ensure_decodable(opened, limit=NON_JPEG_PIXEL_LIMIT)
            image = opened
            if getattr(image, "is_animated", False):
                image.seek(0)
            if image.format in ("JPEG", "MPO"):
                # DCT-Skalierung beim Dekodieren: beide Seiten bleiben >= Zielbreite, unabhängig
                # von einer späteren Drehung.
                image.draft(image.mode, (width, width))
            image = ImageOps.exif_transpose(image) or image
            # Höchstens Zielbreite, sehr hohe Bilder höchstens doppelt so hoch; nie vergrössern.
            image.thumbnail((width, width * _MAX_HEIGHT_FACTOR), Image.Resampling.LANCZOS, reducing_gap=3.0)
            image = _to_srgb(image)
            if image.mode not in ("RGB", "RGBA", "L"):
                image = image.convert("RGBA" if "A" in image.mode or "transparency" in image.info else "RGB")
            if DISPLAY_FORMAT == "JPEG" and image.mode == "RGBA":
                image = image.convert("RGB")
            # Keine Metadaten übernehmen: Pillow schreibt nur, was in info/encoderinfo steht.
            image.info = {}
            buffer = io.BytesIO()
            if DISPLAY_FORMAT == "WEBP":
                image.save(buffer, format="WEBP", quality=DISPLAY_QUALITY, method=4)
            else:
                image.save(buffer, format="JPEG", quality=DISPLAY_QUALITY, optimize=True, progressive=True)
            return buffer.getvalue()
    except (ImageTooLarge, UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError, EOFError):
        # Erwartet (zu gross, kein/kaputtes Bild): 404, der Viewer fällt aufs Original zurück.
        # Alles andere läuft weiter in den globalen Handler (system_error_log).
        return None


@contextmanager
def _admission() -> Iterator[None]:
    """Begrenzt alle Anfragen eines Prozesses, die auf eine Erzeugung warten oder sie ausführen."""
    global _in_flight
    with _in_flight_lock:
        if _in_flight >= GENERATION_CONCURRENCY + MAX_WAITING:
            raise DisplayBusy
        _in_flight += 1
    try:
        yield
    finally:
        with _in_flight_lock:
            _in_flight -= 1


@contextmanager
def _generation_slot() -> Iterator[None]:
    if not _slots.acquire(timeout=WAIT_SECONDS):
        raise DisplayBusy
    try:
        yield
    finally:
        _slots.release()


@contextmanager
def _entry_lock(path: Path) -> Iterator[None]:
    """Single-flight über Prozesse: wer den Lock bekommt, erzeugt; die anderen finden danach die
    fertige Datei. Wird die Lock-Datei gerade entfernt, entsteht höchstens eine doppelte Erzeugung
    (harmlos, atomares Schreiben)."""
    lock_path = path.with_name(f".{path.name}.lock")
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR, 0o660)
    try:
        deadline = time.monotonic() + WAIT_SECONDS
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if exc.errno not in (errno.EAGAIN, errno.EACCES):
                    raise
                if time.monotonic() > deadline:
                    raise DisplayBusy from exc
                time.sleep(0.05)
        try:
            yield
        finally:
            try:
                lock_path.unlink(missing_ok=True)
            except OSError:
                pass
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def _write_atomic(path: Path, content: bytes) -> None:
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_bytes(content)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _read_cached(path: Path) -> bytes | None:
    try:
        content = path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError:
        return None
    try:
        if time.time() - path.stat().st_mtime > TOUCH_INTERVAL_SECONDS:
            os.utime(path)
    except OSError:
        pass
    return content or None


def _load_original(source: DisplaySource) -> bytes | None:
    from app.core.storage import InvalidObjectKey, ObjectNotFound, get_object_store

    try:
        return get_object_store().get_bytes(source.namespace, source.storage_path)
    except (ObjectNotFound, InvalidObjectKey):
        return None


def get_or_create(source: DisplaySource, width: int) -> bytes | None:
    """Ansicht aus dem Cache oder neu erzeugt. None: nicht dekodierbar bzw. Original fehlt.
    DisplayBusy: zu viele gleichzeitige Erzeugungen. Die DB-Verbindung muss vorher frei sein."""
    global _unwritable_logged
    if width not in DISPLAY_WIDTHS:
        raise ValueError("Ungültige Breite")
    root = cache_root()
    path = root / entry_name(source.stored_file_id, source.storage_path, width)
    cached = _read_cached(path)
    if cached is not None:
        return cached
    if _recently_undecodable(path):
        return None
    try:
        root.mkdir(parents=True, exist_ok=True)
        writable = os.access(root, os.W_OK)
    except OSError:
        writable = False
    if not writable:
        # Cache nicht beschreibbar (Volume fehlt): trotzdem ausliefern, nur ohne Ablage.
        if not _unwritable_logged:
            _logger.warning("Ansichts-Cache %s nicht beschreibbar - Ansichten werden nicht zwischengespeichert", root)
            _unwritable_logged = True
        with _admission():
            rendered = _render_from_original(source, width)
        return None if rendered is _UNDECODABLE else rendered
    with _admission(), _entry_lock(path):
        cached = _read_cached(path)
        if cached is not None:
            return cached
        if _recently_undecodable(path):
            return None
        rendered = _render_from_original(source, width)
        if rendered is _UNDECODABLE:
            _mark_undecodable(path)
            return None
        if rendered is None:
            return None
        try:
            _write_atomic(path, rendered)
        except OSError:
            _logger.warning("Ansicht %s konnte nicht gespeichert werden", path.name, exc_info=True)
            return rendered
    _after_write(len(rendered))
    return rendered


_UNDECODABLE = object()


def _render_from_original(source: DisplaySource, width: int):
    """Bytes, None (Original fehlt - kann vorübergehend sein) oder _UNDECODABLE."""
    with _generation_slot():
        original = _load_original(source)
        if original is None:
            return None
        rendered = render_display(original, width)
        return _UNDECODABLE if rendered is None else rendered


def _bad_marker(path: Path) -> Path:
    return path.with_name(f".{path.name}.bad")


def _recently_undecodable(path: Path) -> bool:
    try:
        return time.time() - _bad_marker(path).stat().st_mtime < NEGATIVE_CACHE_SECONDS
    except OSError:
        return False


def _mark_undecodable(path: Path) -> None:
    try:
        _bad_marker(path).touch()
    except OSError:
        pass


# ── Obergrenze, LRU, Aufräumen ──────────────────────────────────────────────────────────────


@dataclass
class CacheUsage:
    files: int
    bytes: int


@dataclass
class PruneResult:
    removed: int = 0
    freed_bytes: int = 0
    orphaned: int = 0
    stale: int = 0
    files: int = 0
    bytes: int = 0


def _scan(root: Path) -> tuple[list[tuple[float, int, Path, re.Match[str]]], list[Path]]:
    entries: list[tuple[float, int, Path, re.Match[str]]] = []
    stale: list[Path] = []
    now = time.time()
    try:
        iterator = os.scandir(root)
    except FileNotFoundError:
        return [], []
    with iterator:
        for item in iterator:
            try:
                if not item.is_file(follow_symlinks=False):
                    continue
                stat = item.stat(follow_symlinks=False)
            except OSError:
                continue
            match = _NAME_RE.match(item.name)
            if match is None:
                if item.name.startswith(".") and item.name != ".prune.lock" and now - stat.st_mtime > _STALE_SECONDS:
                    stale.append(Path(item.path))
                continue
            entries.append((stat.st_mtime, stat.st_size, Path(item.path), match))
    return entries, stale


def cache_usage() -> CacheUsage:
    entries, _ = _scan(cache_root())
    return CacheUsage(files=len(entries), bytes=sum(size for _, size, _, _ in entries))


def _unlink(path: Path) -> bool:
    try:
        path.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError:
        _logger.warning("Ansicht %s konnte nicht gelöscht werden", path.name, exc_info=True)
        return False


@contextmanager
def _prune_lock() -> Iterator[bool]:
    """Nur ein Aufräumer zur Zeit (über Prozesse); belegt = überspringen."""
    root = cache_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
        fd = os.open(root / ".prune.lock", os.O_CREAT | os.O_RDWR, 0o660)
    except OSError:
        yield False
        return
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        try:
            yield True
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


def prune(limit_bytes: int | None = None, *, valid_keys: dict[int, str] | None = None) -> PruneResult:
    """Älteste Einträge (mtime) löschen, bis höchstens 90 % der Obergrenze belegt sind.
    ``valid_keys`` (stored_file.id → Hash des aktuellen Objektschlüssels): Einträge ohne passende
    Datei vorher entfernen (gelöscht, ersetzt oder nach einem Restore neu vergeben)."""
    global _last_prune, _written_since_prune
    limit = max_bytes() if limit_bytes is None else limit_bytes
    result = PruneResult()
    with _prune_lock() as acquired:
        if not acquired:
            return result
        entries, stale = _scan(cache_root())
        for path in stale:
            if _unlink(path):
                result.stale += 1
        kept: list[tuple[float, int, Path, re.Match[str]]] = []
        for entry in entries:
            _, size, path, match = entry
            if valid_keys is not None and valid_keys.get(int(match.group(1))) != match.group(2):
                if _unlink(path):
                    result.orphaned += 1
                    result.freed_bytes += size
                continue
            kept.append(entry)
        total = sum(size for _, size, _, _ in kept)
        if total > limit:
            target = int(limit * PRUNE_TARGET_RATIO)
            kept.sort(key=lambda entry: entry[0])
            remaining: list[tuple[float, int, Path, re.Match[str]]] = []
            for index, (mtime, size, path, match) in enumerate(kept):
                if total <= target:
                    remaining.extend(kept[index:])
                    break
                if _unlink(path):
                    result.removed += 1
                    result.freed_bytes += size
                total -= size
            kept = remaining
        result.files = len(kept)
        result.bytes = total
        with _prune_state_lock:
            _last_prune = time.monotonic()
            _written_since_prune = 0
    return result


def _after_write(size: int) -> None:
    """Opportunistisch aufräumen, ohne jeden Schreibvorgang mit einem Verzeichnis-Scan zu belasten."""
    global _written_since_prune
    with _prune_state_lock:
        _written_since_prune += size
        due = (
            time.monotonic() - _last_prune >= _PRUNE_MIN_INTERVAL_SECONDS
            or _written_since_prune >= max_bytes() * _PRUNE_WRITE_RATIO
        )
    if due:
        try:
            prune()
        except Exception:  # noqa: BLE001 - Cache: der Job räumt beim nächsten Lauf auf
            _logger.warning("Ansichts-Cache: opportunistisches Aufräumen fehlgeschlagen", exc_info=True)


def _current_keys(db, ids: list[int]) -> dict[int, str]:
    from sqlalchemy import select

    from app.models.entities import StoredFile

    keys: dict[int, str] = {}
    for start in range(0, len(ids), 1000):
        chunk = ids[start:start + 1000]
        rows = db.execute(
            select(StoredFile.id, StoredFile.storage_path)
            .where(StoredFile.id.in_(chunk))
            .execution_options(include_trashed=True)
        ).all()
        keys.update({row.id: _key_hash(row.storage_path) for row in rows if row.storage_path})
    return keys


def cleanup(db) -> dict[str, int]:
    """Job ``photo_display_cache_cleanup``: Einträge gelöschter/ersetzter Dateien entfernen und die
    Obergrenze durchsetzen. Läuft im Backend (dort liegt das Volume); Papierkorb-Dateien bleiben
    (wiederherstellbar), endgültig gelöschte räumt FileEraser sofort bzw. dieser Job ab."""
    entries, _ = _scan(cache_root())
    ids = sorted({int(match.group(1)) for _, _, _, match in entries})
    valid = _current_keys(db, ids) if ids else {}
    db.commit()  # Verbindung vor dem Dateisystem-Teil freigeben
    result = prune(valid_keys=valid)
    return {
        "removed": result.removed,
        "orphaned": result.orphaned,
        "stale": result.stale,
        "files": result.files,
        "bytes": result.bytes,
    }
