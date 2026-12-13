from __future__ import annotations

import asyncio
import hashlib
import os
import re
import shutil
import threading
import time
import uuid
from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Callable, Iterator, Literal

from fastapi import HTTPException, UploadFile
from PIL import Image
from sqlalchemy import Text, cast, delete, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session, aliased

from app import scanner
from app.core.config import settings
from app.core.cycle_utils import get_cycle_year
from app.core.storage import ABGABEBOX, MAIN, InvalidObjectKey, ObjectNotFound, get_object_store, namespace_for_root, storage_work_dir
from app.core.error_log import record_system_error
from app.models import AppUser, Event, GalleryImage, Protocol, ProtocolElement, ProtocolElementBlock, ProtocolImage, StoredFile, SystemErrorLog
from app.models.entities import (
    CycleConfig,
    GalleryUploadJob,
    PhotoAlbum,
    PhotoAlbumItem,
    PhotoAnalysisJob,
    PhotoSimilarityResult,
    SubmissionAssignment,
    SubmissionUploadFile,
    WordImportDocument,
)
from app.repositories.file_repository import ProtocolImageRepository, StoredFileRepository
from app.schemas.files import (
    FileAlbumRef,
    FileOverviewItem,
    PhotoTimelineDay,
    FileStats,
    GpsMetadataRead,
    PhotoAnalysisProgress,
    SimilarityGroup,
    SimilarityGroupList,
    StoredFileMetadata,
    UploadFileResult,
    UploadPrecheckRequest,
    UploadPrecheckResult,
)
from app.schemas.protocol import ProtocolImageRead
from app.services.event_visibility import label_shown_everywhere
from app.services import document_service, public_id_service
from app.services.stored_file_location import abgabebox_stored_file_ids
from app.services.apple_media import (
    convert_heic_to_jpeg,
    image_content_identifier,
    is_heic,
    is_live_clip_name,
    jpeg_filename,
    live_pair_candidates,
    MAX_LIVE_CLIP_BYTES,
    pair_live_clips,
)
from app.services.video_container import clip_content_identifier
from app.core.tenant_scope import bind_tenant_scope, tenant_scope_suspended
from app.services import gps_strip, image_metadata_service, photo_event_link_service, upload_precheck_service
from app.services.capture_date import effective_capture
from app.services.media_kind import gallery_media_sql, is_gallery_media_mime, is_gallery_video_name, is_video_mime, media_kind_for
from app.services.photo_quality import compute_quality_scores
from app.parser.client import ParserError, ParserUnavailable
from app.parser.client import report_unavailable as report_parser_unavailable
from app.services.photo_similarity import (
    MAX_BACKGROUND_GROUPING_IMAGES,
    MAX_GROUPING_IMAGES,
    DUPLICATE_MAX_CAPTURE_GAP,
    SERIES_HAMMING_THRESHOLD,
    SERIES_MAX_CAPTURE_GAP,
    SIMILARITY_RULES_VERSION,
    GroupableImage,
    capture_times_compatible,
    group_similar_images,
    duplicate_signature,
    same_photo,
    series_colors_match,
    sort_best_first,
    verified_duplicate_groups,
)
from app.services.upload_lock import BACKGROUND_TIMEOUT_SECONDS, UPLOAD_LOCK_NAMESPACE, UploadLockBusy, acquire_upload_lock, acquire_upload_lock_sync
from app.services.upload_pipeline import (
    ALLOWED_IMAGE_MIME_TYPES,
    GALLERY_DIRECT_IMAGE_MAX_BYTES,
    GalleryZipClip,
    GalleryZipVideo,
    GalleryZipRejection,
    MAX_UPLOAD_BYTES,
    MAX_ZIP_TOTAL_BYTES,
    PDF_MIME_TYPE,
    WORD_IMPORT_ALLOWED_MIME_TYPES,
    WORD_IMPORT_MIME_TYPE,
    _closest_perceptual_match,
    _compute_perceptual_hash,
    _content_matches_mime,
    _sniff_document_mime,
    _sniff_image_mime,
    _sniff_live_clip_mime,
    _sniff_word_import_mime,
    extract_word_import_files_from_zip,
    upload_failure,
    generate_thumbnail_bytes,
    ingest_file,
    iter_gallery_zip_entries,
)

# Max number of tags a suggestion query returns to the frontend's autocomplete dropdown.
MAX_TAG_SUGGESTIONS = 50
# Upload-Verlauf: höchstens so viele Ablehnungs-Zeilen je ZIP (der Rest steht zusammengefasst in errors)
MAX_ZIP_REJECTION_ITEMS = 5000
# Hard cap on tags per file and on each tag's length - guards against a pathological client
# sending an unbounded array/strings into a jsonb column with a GIN index.
MAX_TAGS_PER_FILE = 30
MAX_TAG_LENGTH = 60

# Distinct namespace (paired with tenant_id as the advisory lock's two int32 keys) from
# the fixed single-bigint lock ids main.py's background loops use (202600xxx range).
_PROTOCOL_IMAGE_QUOTA_LOCK_NAMESPACE = UPLOAD_LOCK_NAMESPACE


@contextmanager
def _tenant_protocol_image_upload_lock(db: Session, tenant_id: int) -> Iterator[None]:
    """Serializes the storage-quota check-then-write sequence in save_protocol_image per
    tenant (mirrors the abgabebox subapp's tenant_upload_lock, closing the same H12-class
    TOCTOU: two near-simultaneous uploads for the same tenant could otherwise both observe
    "under quota" before either has written its bytes). A Postgres advisory lock, not an
    in-process lock - this app runs multiple uvicorn workers (separate OS processes), and
    Postgres is the one piece of state they all already share.

    Transaction-scoped (pg_advisory_xact_lock), not session-scoped - Postgres releases it
    automatically when this Session's current transaction ends (commit or rollback), so
    there is no manual unlock call to get wrong. Audit fix, 2026-09-17: this used to be a
    session-scoped pg_advisory_lock paired with an explicit pg_advisory_unlock in a
    `finally`, but save_protocol_image calls db.commit() *inside* this locked block -
    Session.commit() checks the underlying DBAPI connection back into the pool, so the
    `finally`'s unlock could then run on a *different* physical connection than the one
    that acquired the lock. Postgres advisory-unlock is a silent no-op when the calling
    connection doesn't hold the lock, so the lock stayed held forever on the now-idle,
    pooled first connection - every later protocol-image upload for that tenant that
    landed on a different connection would then block on pg_advisory_lock indefinitely.
    The abgabebox sibling this was meant to mirror already used the transaction-scoped
    form for exactly this reason; this module just picked the wrong one of the two safe
    options."""
    db.execute(text("SELECT pg_advisory_xact_lock(:ns, :tenant_id)"), {"ns": _PROTOCOL_IMAGE_QUOTA_LOCK_NAMESPACE, "tenant_id": tenant_id})
    yield


# Phase 3: cap on how many images a single photo_analysis_job can queue. The worker
# processes one job at a time (see photo-analysis-worker/app/worker.py), so an
# unreasonably large job would monopolize it and starve every other tenant's queued jobs
# behind it - narrower than MAX_GROUPING_IMAGES since this work is genuinely slower
# per-image (face detection) even though it doesn't block a request the way Phase 2 does.
MAX_ANALYSIS_JOB_IMAGES = 2000
QUALITY_BACKFILL_COMMIT_EVERY = 50
# Ein Analyseauftrag, der so lange "running" bleibt, ist mit dem Foto-Worker gestorben (OOM,
# Neustart) - ohne Rücksetzen bekam der Mandant nie wieder einen Auftrag (CONC-017).
PHOTO_ANALYSIS_STALE_RUNNING = timedelta(hours=6)
# Fehlgeschlagene Analyseaufträge ins Fehlerprotokoll (BG-01): der Foto-Worker hat bewusst
# kein Recht auf system_error_log, das Backend überträgt sie im durchgehend laufenden Job
# photo_quality_backfill (photo_quality_tick, ohne Nacht-/Lastfenster). Der Rückblick überbrückt
# auch längere Ausfälle des Jobs; die Suche nach bereits gemeldeten Aufträgen reicht etwas weiter
# zurück, damit nichts doppelt erscheint.
PHOTO_ANALYSIS_FAILURE_LOOKBACK = timedelta(days=3)
PHOTO_ANALYSIS_FAILURE_DEDUP = timedelta(days=4)
PHOTO_ANALYSIS_FAILURE_BATCH = 50
# Nur ein Klassenname (bzw. «stale» aus create_pending_analysis_jobs) vor dem ersten Doppelpunkt
# zählt als Fehlerart - kein Punkt, kein Leerzeichen, damit kein Dateiname durchrutscht.
_PHOTO_ANALYSIS_ERROR_KIND = re.compile(r"^(stale|[A-Z][A-Za-z0-9_]{0,79}):")


class PhotoAnalysisJobFailed(Exception):
    """Eintrag im Fehlerprotokoll für einen fehlgeschlagenen Foto-Analyseauftrag. Trägt nur
    Auftrags-ID und Fehlerart - nie den Fehlertext des Workers (kann Speicherpfade enthalten)."""


def photo_analysis_error_kind(error: str | None) -> str:
    """Fehlerart aus photo_analysis_job.error («Fehlerart: Text», siehe Worker)."""
    match = _PHOTO_ANALYSIS_ERROR_KIND.match(error or "")
    return match.group(1) if match else "unbekannt"


def _extract_image_metadata(content: bytes) -> tuple[int | None, int | None, datetime | None, str | None]:
    """(width, height, exif_taken_at, exif_camera) - schmale Kompatibilitaetsschicht ueber
    image_metadata_service.extract_image_metadata, das zusaetzlich GPS, Zeitzonen-Offset und
    Ausrichtung liefert. All-None for non-images or content PIL can't decode."""
    metadata = image_metadata_service.extract_image_metadata(content)
    if metadata.status in ("unreadable", "source_unavailable"):
        return None, None, None, None
    return metadata.width, metadata.height, metadata.taken_at, metadata.camera_label


# Overview page a document's Bezug links to, by StoredFileRepository's `ref_kind` label.
GALLERY_REF_HREFS = {
    "event": "/events",
    "submission_assignment": "/submission-assignments",
    "cycle": "/cycles",
}


def _normalize_tags(tags: list[str]) -> list[str]:
    """Trims/dedupes/caps a user-submitted tag list before it hits the JSONB column - same
    spirit as the trim-and-filter TagInput already does client-side, but enforced server-side
    since this is a real API input, not just a UI convenience."""
    seen: dict[str, None] = {}
    for raw in tags:
        tag = raw.strip()
        if not tag or len(tag) > MAX_TAG_LENGTH:
            continue
        seen.setdefault(tag, None)
        if len(seen) >= MAX_TAGS_PER_FILE:
            break
    return list(seen.keys())


def _read_object(namespace: str, key: str) -> bytes | None:
    """Inhalt eines persistenten Objekts oder None, wenn es fehlt - für die Stellen, die eine
    fehlende Datei bisher per Path.exists() still übergangen haben."""
    try:
        return get_object_store().get_bytes(namespace, key)
    except ObjectNotFound:
        return None
    except InvalidObjectKey as exc:
        raise HTTPException(status_code=400, detail="Invalid file path") from exc


@dataclass
class CaptureChange:
    """Ein geändertes Foto einer Datumskorrektur: Korrekturwert davor und danach (Rückgängig)."""

    stored_file: StoredFile
    prev_corrected_at: datetime | None
    prev_has_time: bool
    new_corrected_at: datetime | None
    new_has_time: bool
    # Zuordnungstag (Termin) vor der Änderung - für die Vorschau der Auswirkungen
    old_link_day: date | None = None


@dataclass
class CaptureCorrectionOutcome:
    """Ergebnis von FileService.correct_capture_dates (je Liste die öffentlichen IDs)."""

    updated_ids: list[uuid.UUID] = field(default_factory=list)
    unchanged_ids: list[uuid.UUID] = field(default_factory=list)
    skipped_no_date_ids: list[uuid.UUID] = field(default_factory=list)
    invalid_ids: list[uuid.UUID] = field(default_factory=list)
    not_found_ids: list[uuid.UUID] = field(default_factory=list)
    # Verschieben, Fotos ohne Uhrzeit (nur der Tagesanteil wirkt, 1.5.1): unverändert, weil der
    # Versatz keinen ganzen Tag enthält ...
    no_time_unchanged_ids: list[uuid.UUID] = field(default_factory=list)
    # ... bzw. geändert, aber nur um die ganzen Tage (Stunden ignoriert; Teilmenge von updated_ids).
    date_only_ids: list[uuid.UUID] = field(default_factory=list)
    # Von follow_capture_date_change geänderte Alben (Bestenauswahl nach dem Commit neu berechnen).
    touched_album_ids: set[uuid.UUID] = field(default_factory=set)
    # Je geändertem Foto Wert davor/danach (Rückgängig, Vorschau)
    changes: list[CaptureChange] = field(default_factory=list)


@dataclass
class _CaptureView:
    """Minimaler Traeger fuer capture_date.effective_capture, wenn exif_taken_at nur live
    gelesen (noch nicht gespeichert) wurde."""

    exif_taken_at: datetime | None
    estimated_taken_on: date | None
    created_at: datetime
    capture_corrected_at: datetime | None = None


def _safe_storage_path(storage_root: str, relative_path: str) -> Path:
    root = Path(storage_root).resolve()
    full = (root / relative_path).resolve()
    if not str(full).startswith(str(root) + "/") and full != root:
        raise HTTPException(status_code=400, detail="Invalid file path")
    return full


def owned_thumbnail_path(stored_file: StoredFile) -> Path | None:
    """Pfad der eigenen Vorschau ("<id>.jpg" im thumbnail_root) oder None.

    Nur dieser Name gehört sicher zur Datei (Audit MAIN-BE-003): ältere Importe/Klone haben
    thumbnail_path einer anderen StoredFile übernommen - beim Löschen darf deren Vorschau
    nicht mit entfernt werden.
    """
    if stored_file.thumbnail_path != f"{stored_file.id}.jpg":
        return None
    return _safe_storage_path(settings.thumbnail_root, stored_file.thumbnail_path)


def _clear_gps(stored_file: StoredFile) -> None:
    """GPS-Spalten leeren (Upload ohne «GPS-Daten des Bildes mitsenden»)."""
    for column in ("gps_latitude", "gps_longitude", "gps_altitude_m", "gps_direction_deg", "gps_accuracy_m", "gps_timestamp", "gps_source"):
        setattr(stored_file, column, None)


# Thumbnails auf Abruf (CONC-014): fehlt eine Vorschau (Abgabebox-Uploads, verlorener Cache),
# lädt der Request das Original (bis 100 MiB) und dekodiert es. Eine neue Galerie-Ansicht stösst
# das für jede Kachel gleichzeitig an - begrenzt auf wenige gleichzeitige Erzeugungen je Prozess
# und wenige Wartende (jeder Wartende belegt einen Threadpool-Platz); der Rest bekommt 503 und
# der Thumbnail-Backfill im job-worker holt sie nach.
THUMBNAIL_GENERATION_CONCURRENCY = 3
THUMBNAIL_MAX_WAITING = 8
THUMBNAIL_WAIT_SECONDS = 30.0
_thumbnail_slots = threading.BoundedSemaphore(THUMBNAIL_GENERATION_CONCURRENCY)
_thumbnail_waiting = 0
_thumbnail_waiting_lock = threading.Lock()
# Backfill (job-worker): je Lauf so viele Bilder; nicht dekodierbare merkt sich der Prozess.
THUMBNAIL_BACKFILL_BATCH = 200
THUMBNAIL_BACKFILL_FAILED_LIMIT = 10_000
_THUMBNAIL_BACKFILL_FAILED: set[int] = set()


class ThumbnailBusy(Exception):
    """Gerade zu viele Thumbnails in Arbeit - später erneut versuchen (HTTP 503)."""


@contextmanager
def _thumbnail_generation_slot():
    global _thumbnail_waiting
    with _thumbnail_waiting_lock:
        if _thumbnail_waiting >= THUMBNAIL_MAX_WAITING:
            raise ThumbnailBusy
        _thumbnail_waiting += 1
    try:
        acquired = _thumbnail_slots.acquire(timeout=THUMBNAIL_WAIT_SECONDS)
    finally:
        with _thumbnail_waiting_lock:
            _thumbnail_waiting -= 1
    if not acquired:
        raise ThumbnailBusy
    try:
        yield
    finally:
        _thumbnail_slots.release()


def _written_since(path: Path, since: float) -> bool:
    try:
        return path.stat().st_mtime >= since - 1
    except FileNotFoundError:
        return False


def _write_atomic(path: Path, content: bytes) -> None:
    """Temp-Datei + replace: ein paralleler Leser sieht nie eine halb geschriebene Vorschau."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        temp.write_bytes(content)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


# Ähnlichkeitsgruppen: die Tabs "Duplikate"/"Ähnliche" lesen nur noch das Ergebnis, das der
# job-worker im Hintergrund berechnet (refresh_similarity_results, Tabelle photo_similarity_result).
# Im Request liefen sonst bis 1500 Bilder paarweise samt Originalen - länger als der Browser wartete.
# - Fingerabdruck je Mandant aus IDs, Prüfsumme und pHash der gruppierten Bilder: nur wenn er sich
#   ändert, rechnet der Job neu. Qualitätswerte gehören nicht dazu - die beste Aufnahme bestimmt der
#   Abruf mit den aktuellen Werten.
# - Signatur-Cache je Prozess (LRU): Signaturen hängen nur am Dateiinhalt (Prüfsumme).
# So gross wie die erlaubte Gruppierung (je ~49 KB, 128 x 128 x RGB uint8, also bis ~73 MB je
# Prozess): mit 600 Plätzen und 861 Kandidaten verdrängte der LRU bei jedem Neuaufbau alles
# (Trefferquote 0), jeder neue Upload kostete im Lasttest 73 s statt Sekundenbruchteilen.
SIMILARITY_SIGNATURE_CACHE_SIZE = MAX_GROUPING_IMAGES
_similarity_signatures: "OrderedDict[tuple[int, str | None], tuple[float, object] | None]" = OrderedDict()
_similarity_signatures_lock = threading.Lock()
SIMILARITY_KINDS: tuple[Literal["duplicate", "series"], ...] = ("duplicate", "series")
# Fehlten Originale (Speicher kurz nicht erreichbar), wird höchstens so oft neu versucht.
SIMILARITY_INCOMPLETE_RETRY = timedelta(hours=1)
# Ein Tick hört nach dieser Zeit mit dem nächsten Mandanten auf; der Rest folgt im nächsten Tick.
SIMILARITY_REFRESH_TICK_BUDGET_SECONDS = 240


SIMILARITY_LOCAL_SIGNATURES = 512


def _groupable(row) -> GroupableImage:
    return GroupableImage(
        id=row.id,
        perceptual_hash=row.perceptual_hash,
        sharpness_score=row.sharpness_score,
        exposure_score=row.exposure_score,
        face_quality_score=row.face_quality_score,
        taken_at=getattr(row, "exif_taken_at", None),
    )


def _similarity_fingerprint(images: list[GroupableImage], file_paths: dict) -> str:
    digest = hashlib.sha256(f"rules:{SIMILARITY_RULES_VERSION}".encode())
    for image in sorted(images, key=lambda item: item.id):
        checksum = file_paths.get(image.id, (None, None))[0]
        digest.update(repr((image.id, checksum, image.perceptual_hash)).encode())
    return digest.hexdigest()


def _cached_duplicate_signature(stored_file_id: int, checksum: str | None, namespace: str, storage_path: str):
    """duplicate_signature mit Prozess-Cache; ohne Prüfsumme nicht gecacht (Inhalt unbekannt)."""
    import numpy as np

    key = (stored_file_id, checksum)
    if checksum:
        with _similarity_signatures_lock:
            if key in _similarity_signatures:
                _similarity_signatures.move_to_end(key)
                cached = _similarity_signatures[key]
                return None if cached is None else (cached[0], cached[1].astype(np.float32))
    content = _read_object(namespace, storage_path)
    if content is None:
        # Original (vorübergehend) nicht lesbar: weder Signatur noch Gruppenergebnis cachen.
        raise _SignatureUnavailable
    try:
        signature = duplicate_signature(content)
    except ParserUnavailable as exc:
        # Parser-Dienst nicht erreichbar: weder Signatur noch Gruppenergebnis cachen (wie fehlendes Original)
        report_parser_unavailable(exc)
        raise _SignatureUnavailable from exc
    del content
    if checksum:
        # uint8 statt float32: das Bild ist ganzzahlig (PIL RGB), es geht nichts verloren.
        stored = None if signature is None else (signature[0], signature[1].astype(np.uint8))
        with _similarity_signatures_lock:
            _similarity_signatures[key] = stored
            while len(_similarity_signatures) > SIMILARITY_SIGNATURE_CACHE_SIZE:
                _similarity_signatures.popitem(last=False)
    return signature


class _SignatureUnavailable(Exception):
    pass


# Kuratierter Fehlercode für GalleryUploadJob.error bei unerwarteten Fehlern - das Frontend
# übersetzt ihn (photos.galleryJobFailed); Details stehen nur in system_error_log.
GALLERY_JOB_FAILED_CODE = "ingest_failed"

# Scan-Status, unter denen eine Datei gesperrt ist und nicht als exaktes Duplikat zählt.
BLOCKED_SCAN_STATUSES = ("infected", "error")


class _IngestYield(Exception):
    """Galerie-Ingest gibt seine Zeitscheibe ab (andere Mandanten warten)."""


def _owner_image_mime(data: bytes) -> str | None:
    """Bilder für Uploads über den persönlichen Abgabe-Link (ohne HEIC, siehe save_document_uploads)."""
    mime = _sniff_image_mime(data)
    return None if mime in (None, "image/heic", "image/heif") else mime


# Herkunft eines Fotos aus einem fremden Mandanten (geteiltes Album) - wie die übrigen
# origin_tag-Werte ("Direkt hochgeladen") ein fester Text aus dem Backend.
SHARED_ALBUM_ORIGIN_TAG = "Geteiltes Album"


class _NoVisibility:
    """Betrachter ohne Leserechte: jedes Duplikat gilt als unbekannt (eigene Kopie)."""

    def __init__(self, tenant_id: int) -> None:
        self.current_tenant_id = tenant_id

    def can(self, _permission) -> bool:
        return False


def _gallery_job_viewer(db: Session, job: GalleryUploadJob):
    """Sichtbarkeit wie beim Auftraggeber des Galerie-Jobs (Muster document_render_jobs): nur
    dessen sichtbare Duplikate werden übersprungen. Konto weg, gesperrt, Sitzungen nach dem
    Auftrag beendet oder anderer Mandant: niemand sieht etwas - alle Duplikate werden Kopien."""
    from app.core.security import build_current_user

    account = db.get(AppUser, job.requested_by) if job.requested_by is not None else None
    if (
        account is None
        or account.tenant_id != job.tenant_id
        or not account.is_active
        or not account.login_enabled
        or account.has_left
        or (account.session_revoke_at is not None and account.session_revoke_at > job.created_at)
    ):
        return _NoVisibility(job.tenant_id)
    return build_current_user(db, account, mfa_verified=True)


def _hide_owner_context(item: FileOverviewItem) -> None:
    """Kontext des Besitzer-Mandanten aus einem Übersichtseintrag entfernen (Partner-Sicht)."""
    item.ref_label = ""
    item.ref_date = None
    item.ref_end_date = None
    item.ref_href = None
    item.element_label = None
    item.element_date = None
    item.context_label = None
    item.tags = []
    item.origin_tag = SHARED_ALBUM_ORIGIN_TAG
    item.document = None


class FileService:
    def __init__(
        self,
        stored_file_repository: StoredFileRepository | None = None,
        protocol_image_repository: ProtocolImageRepository | None = None,
    ) -> None:
        self.stored_file_repository = stored_file_repository or StoredFileRepository()
        self.protocol_image_repository = protocol_image_repository or ProtocolImageRepository()

    def ensure_storage(self) -> None:
        for path in [
            settings.storage_root,
            settings.export_root,
            settings.upload_root,
            settings.thumbnail_root,
            # Gallery-upload staging area (see upload_pipeline.stage_upload_to_disk) - must
            # stay under upload_root (the bind-mounted storage volume), never the process's
            # default tempfile location, which is RAM-backed tmpfs in the release deployment.
            Path(settings.upload_root) / "_staging" / "gallery",
        ]:
            Path(path).mkdir(parents=True, exist_ok=True)

    def build_content_url(self, stored_file_public_id: uuid.UUID) -> str:
        return f"/api/stored-files/{stored_file_public_id}/content"

    def build_thumbnail_url(self, stored_file_public_id: uuid.UUID) -> str:
        return f"/api/stored-files/{stored_file_public_id}/thumbnail"

    def build_tags_url(self, stored_file_public_id: uuid.UUID) -> str:
        return f"/api/stored-files/{stored_file_public_id}/tags"

    def build_metadata_url(self, stored_file_public_id: uuid.UUID) -> str:
        return f"/api/stored-files/{stored_file_public_id}/metadata"

    def ensure_thumbnail(
        self, db: Session, stored_file: StoredFile, storage_root: str, thumbnail_root: str | None = None, *, strict: bool = False
    ) -> Path | None:
        """Returns the path to a small JPEG preview of stored_file's content, generating and
        persisting it on first request if none exists yet (covers files uploaded before this
        feature existed, and submission uploads written by abgabebox-backend's restricted DB
        role, which never sets thumbnail_path itself). None for non-images or files whose
        content that can't be decoded - callers fall back to the original in that case. Erzeugt
        im Parser-Dienst (C-06); ``strict`` (Backfill) wirft ParserUnavailable/ParserFailed weiter,
        statt None zu liefern.

        Thumbnails live under thumbnail_root (a local-only, regenerable cache) - the original
        itself comes from the object store (app.core.storage), never from a local path. Named by stored_file.id
        rather than mirroring the original's path, since storage_root differs between callers
        (tenant files vs. abgabebox submissions) but thumbnail_root is shared."""
        thumbnail_root = thumbnail_root or settings.thumbnail_root
        if is_video_mime(stored_file.mime_type):
            # Videos: nie ffmpeg im Request - nur das vom Media-Worker erzeugte Standbild (Cache)
            from app.services import video_service

            return video_service.cached_still(stored_file, "thumbnail", thumbnail_root=thumbnail_root)
        if not stored_file.mime_type or not stored_file.mime_type.startswith("image/"):
            return None
        # Nur der eigene Name "<id>.jpg" gilt (Audit MAIN-BE-003): ein aus Import/Klon oder
        # Altbestand übernommener Name kann auf die Vorschau einer fremden Datei zeigen.
        if stored_file.thumbnail_path and stored_file.thumbnail_path == f"{stored_file.id}.jpg":
            existing = _safe_storage_path(thumbnail_root, stored_file.thumbnail_path)
            if existing.exists():
                return existing

        thumbnail_path = Path(thumbnail_root).resolve() / f"{stored_file.id}.jpg"
        storage_path = stored_file.storage_path
        # Keine DB-Verbindung über Download und Dekodierung halten (CONC-014).
        db.commit()
        requested_at = time.time()
        with _thumbnail_generation_slot():
            # Ein paralleler Request für dasselbe Bild kann es inzwischen erzeugt haben. Nur eine
            # während dieses Aufrufs geschriebene Datei gilt: eine ältere "<id>.jpg" kann nach
            # einem DB-Restore (neu vergebene IDs) zu einem anderen Bild gehören.
            if not _written_since(thumbnail_path, requested_at):
                original = _read_object(namespace_for_root(storage_root), storage_path)
                if original is None:
                    return None
                generated = generate_thumbnail_bytes(original, strict=strict, tenant_id=stored_file.tenant_id)
                del original
                if generated is None:
                    return None
                thumbnail_bytes, width, height = generated
                _write_atomic(thumbnail_path, thumbnail_bytes)
                stored_file.width = width
                stored_file.height = height
        stored_file.thumbnail_path = thumbnail_path.name
        db.add(stored_file)
        db.commit()
        return thumbnail_path

    def list_protocol_images(self, db: Session, protocol_element_block_id: int) -> list[ProtocolImageRead]:
        rows = self.protocol_image_repository.list_for_protocol_block(db, protocol_element_block_id)
        block_public_id = public_id_service.resolve_public_id(db, ProtocolElementBlock, protocol_element_block_id)
        return [
            ProtocolImageRead(
                id=row.ProtocolImage.public_id,
                protocol_element_block_id=block_public_id,
                stored_file_id=row.StoredFile.public_id,
                sort_index=row.ProtocolImage.sort_index,
                title=row.ProtocolImage.title,
                caption=row.ProtocolImage.caption,
                original_name=row.StoredFile.original_name,
                mime_type=row.StoredFile.mime_type,
                file_size_bytes=row.StoredFile.file_size_bytes,
                content_url=self.build_content_url(row.StoredFile.public_id),
            )
            for row in rows
        ]

    def list_tenant_files(
        self,
        db: Session,
        tenant_id: int | None,
        *,
        skip: int = 0,
        limit: int = 50,
        source: str | None = None,
        only_images: bool = False,
        exclude_images: bool = False,
        search: str | None = None,
        tags: list[str] | None = None,
        sort_by: str = "created_at",
        sort_dir: str = "desc",
        file_ids: list[uuid.UUID] | None = None,
        album_id: uuid.UUID | None = None,
        exclude_album_id: uuid.UUID | None = None,
        album_share_pending: bool | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        viewer_tenant_id: int | None = None,
        readable_assignment_ids: set[int] | None = None,
        upload_job_id: uuid.UUID | None = None,
        protocol_scope=None,
        near=None,
        near_sort: bool = True,
        time_marker_id: uuid.UUID | None = None,
        media_kind: str | None = None,
        connector_scope=None,
    ) -> list[FileOverviewItem]:
        """tenant_id=None drops the tenant filter entirely (see
        StoredFileRepository._files_overview_branches) - used when album_id or file_ids
        already fully scope the result to a specific, already-access-checked set (a
        mandantenuebergreifend geteiltes Album's items can span two tenants' StoredFile
        rows; recompute_best_of/cover-thumbnail lookups pass an explicit file_ids list),
        so no separate single-tenant filter is needed on top.

        viewer_tenant_id (geteilte Alben): Fotos anderer Mandanten kommen ohne deren Kontext -
        der Partner sieht nur die Fotos, nicht die Termine, Abgaben, Zyklen, Protokolle und Tags
        des Besitzers (siehe photo_album_share_service)."""
        rows = self.stored_file_repository.list_tenant_files(
            db,
            tenant_id,
            skip=skip,
            limit=limit,
            source=source,
            only_images=only_images,
            exclude_images=exclude_images,
            search=search,
            tags=tags,
            sort_by=sort_by,
            sort_dir=sort_dir,
            file_ids=file_ids,
            album_id=album_id,
            exclude_album_id=exclude_album_id,
            album_share_pending=album_share_pending,
            date_from=date_from,
            date_to=date_to,
            viewer_tenant_id=viewer_tenant_id,
            readable_assignment_ids=readable_assignment_ids,
            upload_job_id=upload_job_id,
            protocol_scope=protocol_scope,
            near=near,
            near_sort=near_sort,
            time_marker_id=time_marker_id,
            media_kind=media_kind,
            connector_scope=connector_scope,
        )
        items = [self._build_overview_item(row) for row in rows]
        from app.services import video_service

        video_service.attach_video_info(db, rows, items)
        self._attach_documents(db, rows, items)
        self._attach_submission_elements(db, rows, items)
        self._attach_classification(db, rows, items)
        if connector_scope is None:
            # Markierung «Geteilt» (K4): nur eigene Dateien, nie für den Claude-Connector
            # (seine DB-Rolle liest keine Freigabelinks, und Claude braucht die Angabe nicht)
            self._attach_share_links(db, rows, items, tenant_id if tenant_id is not None else viewer_tenant_id)
        if viewer_tenant_id is not None:
            for row, item in zip(rows, items):
                if row.tenant_id != viewer_tenant_id:
                    _hide_owner_context(item)
        return items

    @staticmethod
    def _attach_classification(db: Session, rows, items: list[FileOverviewItem]) -> None:
        """Wirksame Stufe je Datei (K5) - eine Abfragerunde je Seite."""
        if not items:
            return
        from app.services.file_classification import levels_for

        levels = levels_for(db, [row.id for row in rows])
        for row, item in zip(rows, items):
            info = levels.get(row.id)
            if info is not None:
                item.classification = info.level
                item.classification_context = info.context

    @staticmethod
    def _attach_share_links(db: Session, rows, items: list[FileOverviewItem], own_tenant_id: int | None) -> None:
        if own_tenant_id is None or not items:
            return
        from app.services.share_link_service import shared_file_ids

        own = [item.id for row, item in zip(rows, items) if row.tenant_id == own_tenant_id]
        shared = shared_file_ids(db, own_tenant_id, own)
        for item in items:
            item.shared_by_link = item.id in shared

    def tenant_files_timeline(self, db: Session, tenant_id: int, *, sort_dir: str = "desc", **filters) -> list[PhotoTimelineDay]:
        """Fotos je Tag (group_date) für Zeitstrahl und feste Höhen der Galerie - dieselben Filter
        wie list_tenant_files (only_images, search, tags)."""
        rows = self.stored_file_repository.tenant_files_timeline(db, tenant_id, sort_dir=sort_dir, **filters)
        return [PhotoTimelineDay(date=row.day, count=int(row.count)) for row in rows]

    def _attach_submission_elements(self, db: Session, rows, items: list[FileOverviewItem]) -> None:
        """Element der Abgabe je Abgabe-Upload: Termin (Titel, Datum), Listeneintrag (Bezeichnung)
        oder Element einer Einzelabgabe (Name, Stichtag; ohne Ziel = Standard-Element) - eine
        Abfragerunde je Seite, immer im Mandanten der Datei."""
        from app.models.entities import ListDefinition, ListEntry, SubmissionManualElement, SubmissionUpload
        from app.services.list_columns import label_of

        pairs = [(row, item) for row, item in zip(rows, items) if row.source == "submission_upload" and row.upload_id is not None]
        if not pairs:
            return
        tenant_ids = {row.tenant_id for row, _ in pairs}
        uploads = {
            upload_id: (event_id, list_entry_id, manual_element_id, assignment_id, source_type)
            for upload_id, event_id, list_entry_id, manual_element_id, assignment_id, source_type in db.execute(
                select(
                    SubmissionUpload.id, SubmissionUpload.event_id, SubmissionUpload.list_entry_id,
                    SubmissionUpload.manual_element_id, SubmissionUpload.assignment_id, SubmissionAssignment.source_type,
                )
                .join(SubmissionAssignment, SubmissionAssignment.id == SubmissionUpload.assignment_id)
                .where(SubmissionUpload.id.in_({row.upload_id for row, _ in pairs}), SubmissionAssignment.tenant_id.in_(tenant_ids))
            ).all()
        }
        event_ids = {u[0] for u in uploads.values() if u[0] is not None}
        entry_ids = {u[1] for u in uploads.values() if u[1] is not None}
        manual_assignment_ids = {u[3] for u in uploads.values() if u[4] == "manual"}
        events = {event.id: event for event in db.scalars(select(Event).where(Event.id.in_(event_ids))).all()} if event_ids else {}
        entries = {entry.id: entry for entry in db.scalars(select(ListEntry).where(ListEntry.id.in_(entry_ids))).all()} if entry_ids else {}
        definitions = {
            definition.id: definition
            for definition in db.scalars(select(ListDefinition).where(ListDefinition.id.in_({entry.list_definition_id for entry in entries.values()}))).all()
        } if entries else {}
        manual_elements = list(db.scalars(
            select(SubmissionManualElement).where(
                SubmissionManualElement.assignment_id.in_(manual_assignment_ids), SubmissionManualElement.tenant_id.in_(tenant_ids)
            )
        ).all()) if manual_assignment_ids else []
        manual_by_id = {element.id: element for element in manual_elements}
        default_by_assignment = {element.assignment_id: element for element in manual_elements if element.is_default}
        for row, item in pairs:
            event_id, entry_id, manual_id, assignment_id, source_type = uploads.get(row.upload_id, (None, None, None, None, None))
            event = events.get(event_id) if event_id is not None else None
            if event is not None and event.tenant_id == row.tenant_id:
                # Klassifizierung (K6): vertraulicher Termin ohne Titel
                item.element_label = (event.title or None) if label_shown_everywhere(event) else None
                item.element_date = event.event_date
                continue
            entry = entries.get(entry_id) if entry_id is not None else None
            if entry is not None:
                definition = definitions.get(entry.list_definition_id)
                if definition is not None and definition.tenant_id == row.tenant_id:
                    item.element_label = label_of(entry, definition) or None
                continue
            if source_type == "manual":
                element = manual_by_id.get(manual_id) if manual_id is not None else default_by_assignment.get(assignment_id)
                if element is not None and element.tenant_id == row.tenant_id:
                    item.element_label = element.name
                    item.element_date = element.window_end

    def _attach_documents(self, db: Session, rows, items: list[FileOverviewItem]) -> None:
        """Kurzstatus des logischen Dokuments je Eintrag (eine Abfragerunde je Seite). Nur für
        Nicht-Bilder - Fotoseiten zahlen dafür nichts."""
        candidates = [(row, item) for row, item in zip(rows, items) if not item.is_image]
        if not candidates:
            return
        # Lazy: document_read_service -> access_service -> ... -> document_template_service ->
        # file_service wäre beim Modulimport zirkulär.
        from app.services import document_read_service

        by_tenant: dict[int, list[int]] = {}
        for row, _item in candidates:
            by_tenant.setdefault(row.tenant_id, []).append(row.id)
        summaries = {}
        for tenant_id, stored_file_ids in by_tenant.items():
            summaries.update(document_read_service.summaries_for_files(db, tenant_id, stored_file_ids))
        for row, item in candidates:
            item.document = summaries.get(row.id)

    def analysis_progress(self, db: Session, tenant_id: int) -> PhotoAnalysisProgress:
        """Backs the Fotos page's tenant-wide "Foto-Analyse läuft - X von Y Bildern
        bewertet" progress bar and the "Analyse läuft · N Bilder" pill."""
        counts = self.stored_file_repository.tenant_photo_analysis_progress(db, tenant_id)
        active_jobs = list(
            db.scalars(
                select(PhotoAnalysisJob).where(
                    PhotoAnalysisJob.tenant_id == tenant_id,
                    PhotoAnalysisJob.status.in_(["queued", "running"]),
                )
            )
        )
        active_job_image_count = sum(len(job.stored_file_ids) for job in active_jobs)
        return PhotoAnalysisProgress(
            total_images=counts.total,
            total_media=counts.total + counts.videos,
            analyzed_images=counts.analyzed,
            pending_images=counts.total - counts.analyzed,
            active_jobs=len(active_jobs),
            active_job_image_count=active_job_image_count,
        )

    def file_stats(self, db: Session, tenant_id: int, *, readable_assignment_ids: set[int] | None = None, protocol_scope=None) -> FileStats:
        """Backs the Dateien page's Dokumente/Fotos/Speicher stat cards."""
        counts = self.stored_file_repository.tenant_file_stats(
            db, tenant_id, readable_assignment_ids=readable_assignment_ids, protocol_scope=protocol_scope
        )
        return FileStats(
            document_count=counts.document_count,
            photo_count=counts.photo_count,
            total_bytes=int(counts.total_bytes),
            video_count=counts.video_count,
        )

    def attach_album_context(self, db: Session, tenant_id: int, items: list[FileOverviewItem], *, max_level: int | None = None) -> None:
        """Fills item.albums (and, since is_best has no meaning outside an album, the
        unscoped item.is_best = "best-of in at least one album") for a page of items - one
        extra query per page, mirroring the album-scoped best-of lookup list_files already
        does when an album_id filter is given."""
        if not items:
            return
        items_by_id = {item.id: item for item in items}
        rows = db.execute(
            select(PhotoAlbumItem.file_id, PhotoAlbumItem.is_best, PhotoAlbum.id, PhotoAlbum.name, PhotoAlbum.kind)
            .join(PhotoAlbum, PhotoAlbum.id == PhotoAlbumItem.album_id)
            .where(
                PhotoAlbum.tenant_id == tenant_id, PhotoAlbumItem.file_id.in_(items_by_id.keys()),
                # Klassifizierung (K5): Namen von Alben über der Clearance nicht nennen
                *((func.greatest(PhotoAlbum.classification, PhotoAlbum.classification_min) <= max_level,) if max_level is not None else ()),
            )
        ).all()
        for file_id, is_best, album_id, album_name, album_kind in rows:
            item = items_by_id.get(file_id)
            if item is None:
                continue
            item.albums.append(FileAlbumRef(id=album_id, name=album_name, kind=album_kind, is_best=is_best))
        for item in items:
            if item.albums:
                item.is_best = any(album.is_best for album in item.albums)

    def _build_overview_item(self, row) -> FileOverviewItem:
        is_image = bool(row.mime_type and row.mime_type.startswith("image/"))
        # Galerie-Video: Vorschaubild ist das Standbild des Media-Workers (video_service)
        has_still = is_image or (row.source == "gallery_upload" and is_video_mime(row.mime_type))
        if row.source == "submission_upload":
            content_url = f"/api/submission-uploads/{row.upload_public_id}/files/{row.public_id}/content"
            # Abgabebox-Videos (1.10): Standbild des Media-Workers wie in der Galerie
            thumbnail_url = (
                f"/api/submission-uploads/{row.upload_public_id}/files/{row.public_id}/thumbnail"
                if is_image or is_video_mime(row.mime_type) else None
            )
            tags_url = f"/api/submission-uploads/{row.upload_public_id}/files/{row.public_id}/tags"
            metadata_url = f"/api/submission-uploads/{row.upload_public_id}/files/{row.public_id}/metadata"
            # Öffentliche ID; die Seite öffnet die Abgabe über ?assignment= (es gibt keine Detailroute)
            ref_href = f"/submission-assignments?assignment={row.ref_public_id}" if row.ref_public_id is not None else None
        elif row.source == "protocol_export":
            content_url = self.build_content_url(row.public_id)
            thumbnail_url = None
            tags_url = self.build_tags_url(row.public_id)
            metadata_url = self.build_metadata_url(row.public_id)
            ref_href = f"/protocols/{row.ref_public_id}" if row.ref_public_id is not None else None
        elif row.source == "protocol_image":
            content_url = self.build_content_url(row.public_id)
            thumbnail_url = self.build_thumbnail_url(row.public_id) if is_image else None
            tags_url = self.build_tags_url(row.public_id)
            metadata_url = self.build_metadata_url(row.public_id)
            ref_href = f"/protocols/{row.ref_public_id}" if row.ref_public_id is not None else None
        else:  # word_import / gallery_upload - no dedicated per-document frontend route to link to
            content_url = self.build_content_url(row.public_id)
            thumbnail_url = self.build_thumbnail_url(row.public_id) if has_still else None
            tags_url = self.build_tags_url(row.public_id)
            metadata_url = self.build_metadata_url(row.public_id)
            # A document's Bezug (see save_document_uploads) has no per-record page either -
            # the best it can do is the matching overview page.
            ref_href = GALLERY_REF_HREFS.get(row.ref_kind) if row.source == "gallery_upload" else None
        return FileOverviewItem(
            id=row.public_id,
            original_name=row.original_name,
            mime_type=row.mime_type,
            file_size_bytes=row.file_size_bytes,
            created_at=row.created_at,
            source=row.source,
            is_image=is_image,
            content_url=content_url,
            thumbnail_url=thumbnail_url,
            tags_url=tags_url,
            metadata_url=metadata_url,
            ref_label=row.ref_label,
            ref_date=row.ref_date,
            ref_end_date=row.ref_end_date,
            ref_href=ref_href,
            tags=list(row.tags or []),
            origin_tag=row.origin_tag,
            sharpness_score=row.sharpness_score,
            exposure_score=row.exposure_score,
            face_quality_score=row.face_quality_score,
            face_analyzed_at=row.face_analyzed_at,
            width=row.width,
            height=row.height,
            group_date=row.group_date,
            date_source=row.date_source,
            exif_taken_at=row.exif_taken_at,
            estimated_taken_on=row.estimated_taken_on,
            capture_corrected_at=row.capture_corrected_at,
            context_label=row.context_label,
            live_video_url=self.build_content_url(row.live_video_public_id) if row.live_video_public_id else None,
            scan_status=getattr(row, "scan_status", None) or "clean",
            media_kind=media_kind_for(row.mime_type),
            is_video=is_video_mime(row.mime_type),
        )

    def list_similarity_groups(
        self,
        db: Session,
        tenant_id: int,
        *,
        kind: Literal["duplicate", "series"],
        source: str | None = None,
        search: str | None = None,
        tags: list[str] | None = None,
        file_ids: list[uuid.UUID] | None = None,
        readable_assignment_ids: set[int] | None = None,
        protocol_scope=None,
    ) -> SimilarityGroupList:
        """Tabs "Duplikate"/"Ähnliche": liest die vom job-worker vorberechneten Gruppen
        (refresh_similarity_results) und filtert sie gegen die aktuellen Bilder - dieselben
        Filter wie GET /files, gelöschte Bilder fallen sofort heraus, Gruppen mit weniger als
        zwei verbleibenden Bildern entfallen. Die beste Aufnahme je Gruppe kommt aus den
        aktuellen Qualitätswerten. Kein Lesen von Originalen im Request."""
        result = db.get(PhotoSimilarityResult, (tenant_id, kind))
        if result is None:
            return SimilarityGroupList(status="pending", groups=[])
        if result.status == "too_many":
            return SimilarityGroupList(status="too_many", computed_at=result.computed_at, groups=[])
        wanted = {uuid.UUID(member) for group in result.groups for member in group}
        if file_ids is not None:
            wanted &= set(file_ids)
        rows = []
        if wanted:
            rows = self.stored_file_repository.list_tenant_files(
                db,
                tenant_id,
                skip=0,
                limit=len(wanted),
                source=source,
                only_images=True,
                search=search,
                tags=tags,
                file_ids=list(wanted),
                readable_assignment_ids=readable_assignment_ids,
                protocol_scope=protocol_scope,
            )
        rows_by_public_id = {row.public_id: row for row in rows}
        groups: list[SimilarityGroup] = []
        for group in result.groups:
            members = [rows_by_public_id[public_id] for public_id in map(uuid.UUID, group) if public_id in rows_by_public_id]
            if len(members) < 2:
                continue
            by_id = {row.id: row for row in members}
            ranked = [by_id[image.id] for image in sort_best_first([_groupable(row) for row in members])]
            groups.append(
                SimilarityGroup(best_id=ranked[0].public_id, images=[self._build_overview_item(row) for row in ranked])
            )
        return SimilarityGroupList(status="ready", computed_at=result.computed_at, groups=groups)

    def refresh_similarity_results(self, db: Session) -> None:
        """job-worker-Loop photo_similarity_refresh: gruppiert je Mandant alle Bilder für beide
        Tabs und speichert das Ergebnis in photo_similarity_result. Gerechnet wird nur, wenn sich
        die Bildmenge (Fingerabdruck) geändert hat; Mandanten ohne Ergebnis zuerst, dann die am
        längsten nicht aktualisierten. Nach SIMILARITY_REFRESH_TICK_BUDGET_SECONDS folgt der Rest
        im nächsten Tick."""
        deadline = time.monotonic() + SIMILARITY_REFRESH_TICK_BUDGET_SECONDS
        tenant_ids = list(
            db.scalars(select(StoredFile.tenant_id).where(StoredFile.mime_type.like("image/%")).distinct())
        )
        last_computed = dict(
            db.execute(
                select(PhotoSimilarityResult.tenant_id, func.min(PhotoSimilarityResult.computed_at)).group_by(
                    PhotoSimilarityResult.tenant_id
                )
            ).all()
        )
        db.commit()
        never = datetime.min.replace(tzinfo=UTC)
        tenant_ids.sort(key=lambda tenant_id: last_computed.get(tenant_id) or never)
        for tenant_id in tenant_ids:
            if time.monotonic() > deadline:
                break
            self._refresh_tenant_similarity(db, tenant_id)

    def _refresh_tenant_similarity(self, db: Session, tenant_id: int) -> None:
        rows = self.stored_file_repository.list_tenant_files(
            db, tenant_id, skip=0, limit=MAX_BACKGROUND_GROUPING_IMAGES + 1, only_images=True
        )
        existing = {
            result.kind: result
            for result in db.scalars(select(PhotoSimilarityResult).where(PhotoSimilarityResult.tenant_id == tenant_id))
        }
        if len(rows) > MAX_BACKGROUND_GROUPING_IMAGES:
            if all(existing.get(kind) is not None and existing[kind].status == "too_many" for kind in SIMILARITY_KINDS):
                db.commit()
                return
            self._store_similarity_results(db, tenant_id, "too_many", "too_many", len(rows), {kind: [] for kind in SIMILARITY_KINDS})
            return

        groupable = [_groupable(row) for row in rows]
        # checksum_sha256/storage_path aren't part of the overview rows list_tenant_files
        # returns (see _shared_file_overview_columns) - fetched separately.
        file_paths = self.stored_file_repository.list_checksum_and_storage_path(db, [row.id for row in rows])
        fingerprint = _similarity_fingerprint(groupable, file_paths)
        retry_after = datetime.now(UTC) - SIMILARITY_INCOMPLETE_RETRY
        if all(
            (result := existing.get(kind)) is not None
            and result.fingerprint == fingerprint
            and (result.status == "ready" or result.computed_at > retry_after)
            for kind in SIMILARITY_KINDS
        ):
            db.commit()
            return
        # Ab hier nur noch Originale lesen und rechnen (bei kaltem Signatur-Cache bis Minuten): die
        # DB-Verbindung nicht so lange idle in transaction halten. Die Zeilen sind Core-Rows und
        # verfallen nicht.
        db.commit()
        id_groups, incomplete = self._compute_similarity_groups(rows, groupable, file_paths)
        public_ids = {row.id: str(row.public_id) for row in rows}
        groups = {kind: [[public_ids[image_id] for image_id in group] for group in id_groups[kind]] for kind in SIMILARITY_KINDS}
        self._store_similarity_results(db, tenant_id, "incomplete" if incomplete else "ready", fingerprint, len(rows), groups)

    @staticmethod
    def _store_similarity_results(
        db: Session, tenant_id: int, status: str, fingerprint: str, image_count: int, groups: dict[str, list[list[str]]]
    ) -> None:
        for kind in SIMILARITY_KINDS:
            values = {
                "status": status,
                "fingerprint": fingerprint,
                "image_count": image_count,
                "groups": groups[kind],
                "computed_at": func.now(),
            }
            db.execute(
                pg_insert(PhotoSimilarityResult)
                .values(tenant_id=tenant_id, kind=kind, **values)
                .on_conflict_do_update(index_elements=["tenant_id", "kind"], set_=values)
            )
        db.commit()

    def _compute_similarity_groups(
        self, rows: list, groupable: list[GroupableImage], file_paths: dict
    ) -> tuple[dict[str, list[list[int]]], bool]:
        """Beide Tabs in einem Durchgang (gemeinsame Pixel-Signaturen). "duplicate": enger
        pHash-Schwellwert, zusätzlich gegen normalisierte Pixel bestätigt; "series": lockerer
        Schwellwert, reine Kopien ausgenommen. Liefert nur Gruppen mit mindestens zwei Bildern
        (beste zuerst) und ob Originale fehlten."""
        rows_by_id = {row.id: row for row in rows}
        # Gruppenweise verglichen, darum genügt ein kleiner lokaler LRU (float32, ~196 KB je
        # Bild); der Prozess-Cache in _cached_duplicate_signature hält uint8 über Ticks hinweg.
        signatures: OrderedDict[int, object] = OrderedDict()
        incomplete: list[int] = []

        def signature(key: int):
            if key in signatures:
                signatures.move_to_end(key)
                return signatures[key]
            row = rows_by_id[key]
            checksum, path = file_paths[key]
            try:
                value = _cached_duplicate_signature(key, checksum, ABGABEBOX if row.source == "submission_upload" else MAIN, path)
            except _SignatureUnavailable:
                # Fehlende Originale sind kein Beleg für ein Duplikat - wie bisher.
                value = None
                incomplete.append(key)
            signatures[key] = value
            while len(signatures) > SIMILARITY_LOCAL_SIGNATURES:
                signatures.popitem(last=False)
            return value

        groupable_by_id = {image.id: image for image in groupable}

        def matches(a: int, b: int) -> bool:
            checksum_a = file_paths[a][0]
            if checksum_a and checksum_a == file_paths[b][0]:
                return True
            if not capture_times_compatible(groupable_by_id[a], groupable_by_id[b], DUPLICATE_MAX_CAPTURE_GAP):
                return False
            return same_photo(signature(a), signature(b))

        def series_linked(a: GroupableImage, b: GroupableImage) -> bool:
            return capture_times_compatible(a, b, SERIES_MAX_CAPTURE_GAP) and series_colors_match(signature(a.id), signature(b.id))

        duplicates = verified_duplicate_groups(groupable, matches, max_images=MAX_BACKGROUND_GROUPING_IMAGES)
        series = group_similar_images(
            groupable, threshold=SERIES_HAMMING_THRESHOLD, max_images=MAX_BACKGROUND_GROUPING_IMAGES, linked=series_linked
        )
        # Reine Kopien gehören ausschliesslich unter Duplikate; gemischte Serien mit tatsächlich
        # unterschiedlichen Aufnahmen unter Ähnliche.
        series = [group for group in series if len(group) > 1 and any(not matches(group[0].id, image.id) for image in group[1:])]
        result = {
            "duplicate": [[image.id for image in group] for group in duplicates if len(group) >= 2],
            "series": [[image.id for image in group] for group in series],
        }
        return result, bool(incomplete)

    def create_pending_analysis_jobs(self, db: Session) -> list[PhotoAnalysisJob]:
        """The only way analysis jobs are queued (the manual "Gesichtsqualität analysieren"
        button and its POST /files/analysis-jobs route are gone): one job per tenant that has at least one clean image
        not yet analyzed and no job already queued/running - called from main.py's
        photo_analysis_auto_queue_loop. Skips a tenant with an in-flight job rather than
        piling on a second one; it'll be picked up again next loop iteration once that job
        finishes and still leaves unanalyzed images.

        Filters on face_analyzed_at, not face_quality_score - the worker legitimately
        writes a NULL score when no face is detected, so face_quality_score IS NULL means
        either "not analyzed yet" or "analyzed, no face found"; using it here would
        re-queue every faceless photo forever."""
        db.execute(
            update(PhotoAnalysisJob)
            .where(PhotoAnalysisJob.status == "running", PhotoAnalysisJob.started_at < datetime.now(UTC) - PHOTO_ANALYSIS_STALE_RUNNING)
            .values(status="failed", finished_at=datetime.now(UTC), error="stale: worker hat den Auftrag nicht abgeschlossen")
        )
        db.commit()
        tenants_with_active_jobs = set(
            db.scalars(select(PhotoAnalysisJob.tenant_id).where(PhotoAnalysisJob.status.in_(["queued", "running"])))
        )
        pending_tenant_ids = db.scalars(
            select(StoredFile.tenant_id)
            .where(
                StoredFile.mime_type.like("image/%"),
                StoredFile.scan_status == "clean",
                StoredFile.face_analyzed_at.is_(None),
            )
            .distinct()
        ).all()

        created: list[PhotoAnalysisJob] = []
        for tenant_id in pending_tenant_ids:
            if tenant_id in tenants_with_active_jobs:
                continue
            stored_file_ids = list(
                db.scalars(
                    select(StoredFile.id)
                    .where(
                        StoredFile.tenant_id == tenant_id,
                        StoredFile.mime_type.like("image/%"),
                        StoredFile.scan_status == "clean",
                        StoredFile.face_analyzed_at.is_(None),
                    )
                    .limit(MAX_ANALYSIS_JOB_IMAGES)
                )
            )
            if not stored_file_ids:
                continue
            job = PhotoAnalysisJob(tenant_id=tenant_id, stored_file_ids=stored_file_ids, requested_by=None)
            db.add(job)
            created.append(job)

        if created:
            db.commit()
            for job in created:
                db.refresh(job)
        return created

    def report_failed_analysis_jobs(self, db: Session) -> int:
        """Überträgt kürzlich fehlgeschlagene Foto-Analyseaufträge ins Fehlerprotokoll (BG-01).
        Der Foto-Worker schreibt nur photo_analysis_job.error; ohne diesen Schritt sah die
        Plattform-Administration Fehler beim Verarbeiten nicht vertrauenswürdiger Bilder nur im
        Container-Log. Ein Auftrag erscheint höchstens einmal: bereits gemeldete (gleiche
        Fehlerart-Klasse, Auftrags-ID in der Meldung) werden übersprungen. Ins Protokoll gehen
        nur Auftrags-ID, Mandant und Fehlerart, nie Dateinamen oder der Fehlertext."""
        now = datetime.now(UTC)
        already_reported = (
            select(SystemErrorLog.id)
            .where(
                SystemErrorLog.error_type == PhotoAnalysisJobFailed.__name__,
                SystemErrorLog.created_at >= now - PHOTO_ANALYSIS_FAILURE_DEDUP,
                # ganze Wendung, nicht nur die Zahl (Auftrag 12 ist nicht «in» Auftrag 123)
                SystemErrorLog.error_message.contains(func.concat("Foto-Analyseauftrag ", cast(PhotoAnalysisJob.id, Text), " fehlgeschlagen")),
            )
            .exists()
        )
        failed = db.execute(
            select(PhotoAnalysisJob.id, PhotoAnalysisJob.tenant_id, PhotoAnalysisJob.error)
            .where(
                PhotoAnalysisJob.status == "failed",
                PhotoAnalysisJob.finished_at >= now - PHOTO_ANALYSIS_FAILURE_LOOKBACK,
                ~already_reported,
            )
            .order_by(PhotoAnalysisJob.finished_at)
            .limit(PHOTO_ANALYSIS_FAILURE_BATCH)
        ).all()
        for job_id, tenant_id, error in failed:
            exc = PhotoAnalysisJobFailed(f"Foto-Analyseauftrag {job_id} fehlgeschlagen (Fehlerart: {photo_analysis_error_kind(error)})")
            record_system_error(db, exc=exc, tenant_id=tenant_id)
        return len(failed)

    def photo_quality_tick(self, db: Session) -> int:
        """Ein Lauf von photo_quality_backfill (durchgehend, ohne Zeitfenster): zuerst
        fehlgeschlagene Analyseaufträge ins Fehlerprotokoll (BG-01), dann fehlende Qualitätswerte."""
        self.report_failed_analysis_jobs(db)
        return self.backfill_missing_quality_scores(db)

    def backfill_missing_quality_scores(self, db: Session, *, limit: int = MAX_ANALYSIS_JOB_IMAGES) -> int:
        """Phase 1 (sharpness_score/exposure_score) is computed inline for protocol-image
        and gallery uploads (see save_protocol_image/save_gallery_uploads above), but the
        abgabebox-backend submission-upload path never computes it - that service runs as
        the separate, minimally-privileged hocx_abgabebox role and doesn't import this
        module (see sql/baseline_schema.sql). Called from main.py's
        photo_quality_backfill_loop to fill it in afterwards, from here, for any clean image
        never yet attempted (quality_analyzed_at IS NULL) regardless of source. Returns the
        number of files updated.

        A file whose disk content is missing still gets quality_analyzed_at stamped (audit
        fix, 2026-09-17) even though no score could be computed - previously such a row
        was silently `continue`d past with both scores left NULL, so the exact same
        unfixable row matched this method's query and was re-attempted on every future
        tick, forever, same failure class as photo-analysis-worker's face-quality
        equivalent (see that worker's comment on writing a NULL score deliberately, for
        the same reason)."""
        pending = list(
            db.scalars(
                select(StoredFile)
                .where(
                    StoredFile.mime_type.like("image/%"),
                    StoredFile.scan_status == "clean",
                    StoredFile.quality_analyzed_at.is_(None),
                )
                .limit(limit)
            )
        )
        updated = 0
        # Abgabebox-Bilder liegen im eigenen Namespace (früher: falscher Stamm, Datei "fehlte").
        abgabebox_ids = abgabebox_stored_file_ids(db, [stored_file.id for stored_file in pending])
        for position, stored_file in enumerate(pending, start=1):
            content = _read_object(ABGABEBOX if stored_file.id in abgabebox_ids else MAIN, stored_file.storage_path)
            if content is not None:
                try:
                    stored_file.sharpness_score, stored_file.exposure_score = compute_quality_scores(content, strict=True)
                except ParserUnavailable as exc:
                    # Parser-Dienst nicht erreichbar: nichts als «analysiert» markieren, nächster Lauf
                    report_parser_unavailable(exc)
                    db.commit()
                    return updated
                # Re-hash files that already carry a perceptual_hash (migration 0077 requeues
                # them after the hash definition changed to EXIF-rotated + border-cropped) -
                # never adds a hash to a file that had none (e.g. abgabebox submissions).
                if stored_file.perceptual_hash is not None:
                    stored_file.perceptual_hash = _compute_perceptual_hash(content, stored_file.mime_type) or stored_file.perceptual_hash
                updated += 1
            stored_file.quality_analyzed_at = datetime.now(UTC)
            # In Batches festschreiben (Concurrency-Audit CONC-006): eine Transaktion über bis zu
            # 2000 Bilder lief in den Idle-Timeout der Rolle - dann waren alle Ergebnisse verloren
            # und der nächste Lauf begann mit denselben Bildern von vorn.
            if position % QUALITY_BACKFILL_COMMIT_EVERY == 0:
                db.commit()
        if pending:
            db.commit()
        return updated

    def backfill_missing_thumbnails(self, db: Session, *, limit: int = THUMBNAIL_BACKFILL_BATCH) -> int:
        """Vorschaubilder für saubere Bilder ohne eigene Vorschau nachziehen (CONC-014) - vor
        allem Abgabebox-Uploads, deren eingeschränkte DB-Rolle nie eines anlegt. Sonst erzeugt
        die erste Galerie-Ansicht sie alle gleichzeitig auf Abruf. Bilder, die sich nicht
        dekodieren lassen, merkt sich der Prozess und versucht sie nicht bei jedem Lauf neu.
        Gibt die Zahl der erzeugten Vorschauen zurück."""
        query = select(StoredFile.id).where(
            StoredFile.mime_type.like("image/%"),
            StoredFile.scan_status == "clean",
            or_(StoredFile.thumbnail_path.is_(None), StoredFile.thumbnail_path != func.concat(StoredFile.id, ".jpg")),
        )
        if _THUMBNAIL_BACKFILL_FAILED:
            query = query.where(StoredFile.id.not_in(list(_THUMBNAIL_BACKFILL_FAILED)))
        candidates = list(db.scalars(query.order_by(StoredFile.id.desc()).limit(limit)))
        abgabebox_ids = abgabebox_stored_file_ids(db, candidates)
        db.commit()
        created = 0
        for stored_file_id in candidates:
            stored_file = db.get(StoredFile, stored_file_id)
            if stored_file is None:
                continue
            root = settings.abgabebox_storage_root if stored_file_id in abgabebox_ids else settings.storage_root
            tenant_id = stored_file.tenant_id
            try:
                path = self.ensure_thumbnail(db, stored_file, root, strict=True)
            except ThumbnailBusy:
                break  # Requests erzeugen gerade selbst Vorschauen - nächster Lauf
            except ParserUnavailable as exc:
                # Parser-Dienst aus/ausgelastet: die Datei ist nicht schuld - nicht als «fehlgeschlagen»
                # merken, nächster Lauf versucht sie wieder (/admin/system meldet den Ausfall).
                db.rollback()
                report_parser_unavailable(exc, tenant_id=tenant_id)
                break
            except ParserError as exc:
                # Zeitlimit/Absturz bei genau dieser Datei: wie unlesbar merken und protokollieren
                db.rollback()
                report_parser_unavailable(exc, tenant_id=tenant_id)
                path = None
            except Exception as exc:  # noqa: BLE001 - ein Bild darf den Backfill nicht dauerhaft anhalten
                from app.core.error_log import record_system_error

                db.rollback()
                record_system_error(db, exc=exc, tenant_id=tenant_id)
                path = None
            if path is None:
                if len(_THUMBNAIL_BACKFILL_FAILED) >= THUMBNAIL_BACKFILL_FAILED_LIMIT:
                    _THUMBNAIL_BACKFILL_FAILED.clear()  # gelegentlich erneut versuchen statt unbegrenzt merken
                _THUMBNAIL_BACKFILL_FAILED.add(stored_file_id)
                db.rollback()
            else:
                created += 1
        return created

    def list_distinct_tags(
        self, db: Session, tenant_id: int, *, query: str | None = None, limit: int = MAX_TAG_SUGGESTIONS,
        readable_assignment_ids: set[int] | None = None, protocol_scope=None,
    ) -> list[str]:
        """Every tag currently in use by this tenant's files (custom + auto origin tags),
        deduped and sorted, for the tag-filter/editor autocomplete."""
        rows = self.stored_file_repository.list_tag_sources(
            db, tenant_id, readable_assignment_ids=readable_assignment_ids, protocol_scope=protocol_scope
        )
        seen: set[str] = set()
        needle = query.strip().lower() if query else None
        for row in rows:
            for tag in [*(row.tags or []), row.origin_tag]:
                if not tag or tag in seen:
                    continue
                if needle and needle not in tag.lower():
                    continue
                seen.add(tag)
        return sorted(seen, key=str.lower)[:limit]

    def update_stored_file_tags(self, db: Session, stored_file: StoredFile, tags: list[str]) -> list[str]:
        normalized = _normalize_tags(tags)
        self.stored_file_repository.update_tags(db, stored_file, normalized)
        return normalized

    def get_stored_file_metadata(
        self, db: Session, stored_file: StoredFile, storage_root: str, tenant_id: int, *, can_edit: bool = False, protocol_scope=None
    ) -> StoredFileMetadata | None:
        row = self.stored_file_repository.get_file_overview_row(db, tenant_id, stored_file.id, protocol_scope=protocol_scope)
        if row is None:
            return None
        is_image = bool(stored_file.mime_type and stored_file.mime_type.startswith("image/"))
        width, height = stored_file.width, stored_file.height
        exif_taken_at = stored_file.exif_taken_at
        camera_make, camera_model = stored_file.camera_make, stored_file.camera_model
        if is_image and stored_file.metadata_scanned_at is None:
            # Noch nie analysiert (Upload vor Einfuehrung der Metadatenspalten bzw. vor dem
            # Backfill): wie bisher live aus der Datei lesen, ohne zu speichern - ein GET
            # schreibt nichts, das Nachtragen ist Sache des Backfills.
            content = _read_object(namespace_for_root(storage_root), stored_file.storage_path)
            if content is not None:
                live = image_metadata_service.extract_image_metadata(content)
                width, height = width or live.width, height or live.height
                # Von hocX geschriebene Datumsfelder (Migration 0203) sind nie das Original.
                if exif_taken_at is None and live.taken_at is not None and stored_file.capture_exif_original is None:
                    exif_taken_at = live.taken_at.replace(tzinfo=UTC)
                camera_make, camera_model = camera_make or live.camera_make, camera_model or live.camera_model
        from app.services import video_service

        camera = image_metadata_service.ImageMetadata(camera_make=camera_make, camera_model=camera_model).camera_label
        # created_by is NULL for files this backend never attributed to a logged-in user -
        # notably abgabebox submission uploads (written by an anonymous public submitter
        # through a separate restricted DB role that never sets this column) and any file
        # uploaded before its upload path started passing created_by through.
        uploaded_by_name = None
        if stored_file.created_by is not None:
            uploader = db.get(AppUser, stored_file.created_by)
            if uploader is not None:
                uploaded_by_name = uploader.display_name
        estimated_by_name = None
        if stored_file.estimated_taken_set_by is not None:
            estimator = db.get(AppUser, stored_file.estimated_taken_set_by)
            estimated_by_name = estimator.display_name if estimator is not None else None
        corrected_by_name = None
        if stored_file.capture_corrected_set_by is not None:
            corrector = db.get(AppUser, stored_file.capture_corrected_set_by)
            corrected_by_name = corrector.display_name if corrector is not None else None
        effective_date, date_source = effective_capture(
            _CaptureView(
                exif_taken_at=exif_taken_at,
                estimated_taken_on=stored_file.estimated_taken_on,
                created_at=stored_file.created_at,
                capture_corrected_at=stored_file.capture_corrected_at,
            )
        )
        gps = None
        if stored_file.gps_latitude is not None and stored_file.gps_longitude is not None:
            gps = GpsMetadataRead(
                latitude=stored_file.gps_latitude,
                longitude=stored_file.gps_longitude,
                altitude_m=stored_file.gps_altitude_m,
                direction_deg=stored_file.gps_direction_deg,
                accuracy_m=stored_file.gps_accuracy_m,
                timestamp=stored_file.gps_timestamp,
                source=stored_file.gps_source,
            )
        return StoredFileMetadata(
            id=stored_file.public_id,
            original_name=stored_file.original_name,
            mime_type=stored_file.mime_type,
            file_size_bytes=stored_file.file_size_bytes,
            created_at=stored_file.created_at,
            checksum_sha256=stored_file.checksum_sha256,
            source=row.source,
            ref_label=row.ref_label,
            ref_date=row.ref_date,
            tags=list(stored_file.tags or []),
            origin_tag=row.origin_tag,
            width=width,
            height=height,
            exif_taken_at=exif_taken_at,
            exif_camera=camera,
            uploaded_by_name=uploaded_by_name,
            exif_taken_offset=stored_file.exif_taken_offset,
            exif_taken_source=stored_file.exif_taken_source,
            estimated_taken_on=stored_file.estimated_taken_on,
            estimated_taken_set_at=stored_file.estimated_taken_set_at,
            estimated_taken_set_by_name=estimated_by_name,
            capture_corrected_at=stored_file.capture_corrected_at,
            capture_corrected_has_time=bool(stored_file.capture_corrected_has_time) if stored_file.capture_corrected_at else False,
            capture_corrected_set_at=stored_file.capture_corrected_set_at,
            capture_corrected_set_by_name=corrected_by_name,
            capture_file_state=stored_file.capture_file_state if is_image else None,
            effective_date=effective_date,
            date_source=date_source,
            camera_make=camera_make,
            camera_model=camera_model,
            gps=gps,
            # Videos: Datum gilt nur in hocX (wird nicht in die Datei geschrieben)
            can_edit_capture_date=can_edit and is_gallery_media_mime(stored_file.mime_type),
            video=video_service.video_metadata(db, stored_file),
        )

    def update_estimated_capture_date(
        self, db: Session, stored_file: StoredFile, estimated: date | None, *, user_id: int | None
    ) -> bool:
        """Expliziter Bearbeitungsweg fuer das geschaetzte Aufnahmedatum (setzen, aendern,
        loeschen). Echtes Aufnahmedatum und Uploaddatum bleiben unveraendert; automatische
        Termin-Verknuepfungen werden neu bewertet. Committet."""
        if not is_gallery_media_mime(stored_file.mime_type):
            raise ValueError("Nur Bilder haben ein Aufnahmedatum")
        changed = image_metadata_service.set_estimated_date(stored_file, estimated, user_id=user_id)
        if changed:
            from app.services import photo_album_service  # Importzyklus, siehe save_gallery_uploads

            photo_event_link_service.resync_photo_after_date_change(db, stored_file)
            touched = photo_album_service.follow_capture_date_change(db, tenant_id=stored_file.tenant_id, stored_files=[stored_file])
            db.commit()
            photo_album_service.recompute_best_of_for_albums(db, self, touched)
        return changed

    def correct_capture_dates(
        self,
        db: Session,
        tenant_id: int,
        file_ids: list[uuid.UUID],
        *,
        mode: str,
        corrected: tuple[datetime, bool] | None = None,
        shift: timedelta | None = None,
        user_id: int | None,
        dry_run: bool = False,
    ) -> CaptureCorrectionOutcome:
        """Korrigiertes Aufnahmedatum für mehrere Bilder setzen ("set"), verschieben ("shift")
        oder entfernen ("reset") - Einzelbearbeitung im Foto-Viewer und Mehrfachauswahl der
        Galerie. Nur Bilder des eigenen Mandanten (tenant_id gebunden): unbekannte IDs, Fotos
        anderer Mandanten (auch Partner-Fotos geteilter Alben) und Nicht-Bilder landen
        gleichermassen in not_found. Das EXIF-Datum bleibt als Original gespeichert; die Datei
        selbst zieht der Job capture_date_file_sync nach (capture_file_state, Migration 0203). Danach
        werden automatische Termin-Verknüpfungen neu bewertet - nur für Fotos, deren Zuordnungstag
        sich ändert, mit einmal geladenen Terminen (Plan «Upload-Verlauf» 7.6) - und datumsabhängige
        Auto-Alben nachgezogen (photo_album_service.follow_capture_date_change). Verschieben bei
        Fotos ohne Uhrzeit: nur der Tagesanteil wirkt (no_time_unchanged_ids/date_only_ids).

        outcome.changes hält je geändertem Foto den Wert davor und danach (Rückgängig, 0251).
        dry_run (Vorschau): nichts sperren, nichts schreiben - gleiche Klassifizierung.
        Committet NICHT - der Aufrufer schreibt den Audit-Eintrag in dieselbe Transaktion und
        ruft danach recompute_capture_albums(outcome) auf."""
        from app.services import photo_album_service  # Importzyklus, siehe save_gallery_uploads
        from app.services.capture_date import auto_link_date

        outcome = CaptureCorrectionOutcome()
        changed_files: list[StoredFile] = []
        relink_files: list[StoredFile] = []
        shift_whole_days = shift is None or image_metadata_service.shift_is_whole_days(shift)
        requested = list(dict.fromkeys(file_ids))
        query = select(StoredFile).where(
            StoredFile.tenant_id == tenant_id,
            StoredFile.public_id.in_(requested),
            gallery_media_sql(StoredFile.mime_type),  # Videos: Korrektur nur in der DB (capture_date_file_sync nur Fotos)
        )
        if not dry_run:
            query = query.with_for_update()
        found = {stored_file.public_id: stored_file for stored_file in db.scalars(query)}
        for public_id in requested:
            stored_file = found.get(public_id)
            if stored_file is None:
                outcome.not_found_ids.append(public_id)
                continue
            if mode == "reset":
                target: tuple[datetime, bool] | None = None
            elif mode == "set":
                target = corrected
            else:
                target = image_metadata_service.shifted_correction(stored_file, shift or timedelta())
                if target is None:
                    outcome.skipped_no_date_ids.append(public_id)
                    continue
                if not target[1] and image_metadata_service.whole_shift_days(shift or timedelta()) == 0:
                    # Ohne Uhrzeit und ohne ganzen Tag im Versatz: nichts schreiben (auch keine
                    # Korrektur gleich der Schätzung anlegen, kein Datei-Sync).
                    outcome.no_time_unchanged_ids.append(public_id)
                    continue
            prev = (stored_file.capture_corrected_at, bool(stored_file.capture_corrected_has_time))
            old_link_day = auto_link_date(stored_file)
            if dry_run:
                status = image_metadata_service.correction_status(stored_file, target)
                if status == "invalid":
                    outcome.invalid_ids.append(public_id)
                    continue
                if status == "unchanged":
                    outcome.unchanged_ids.append(public_id)
                    continue
                new_at = target[0].replace(tzinfo=UTC) if target is not None else None
                outcome.changes.append(
                    CaptureChange(stored_file, prev[0], prev[1], new_at, bool(target[1]) if target is not None else False, old_link_day)
                )
                outcome.updated_ids.append(public_id)
                if mode == "shift" and target is not None and not target[1] and not shift_whole_days:
                    outcome.date_only_ids.append(public_id)
                continue
            try:
                changed = image_metadata_service.set_capture_correction(
                    stored_file,
                    target[0] if target is not None else None,
                    has_time=target[1] if target is not None else False,
                    user_id=user_id,
                )
            except ValueError:
                outcome.invalid_ids.append(public_id)
                continue
            if changed:
                outcome.changes.append(
                    CaptureChange(
                        stored_file, prev[0], prev[1], stored_file.capture_corrected_at, bool(stored_file.capture_corrected_has_time),
                        old_link_day,
                    )
                )
                if auto_link_date(stored_file) != old_link_day:
                    relink_files.append(stored_file)
                outcome.updated_ids.append(public_id)
                changed_files.append(stored_file)
                if mode == "shift" and target is not None and not target[1] and not shift_whole_days:
                    outcome.date_only_ids.append(public_id)
            else:
                outcome.unchanged_ids.append(public_id)
        if dry_run:
            return outcome
        photo_event_link_service.resync_photos_after_date_change(db, tenant_id, relink_files)
        db.flush()
        outcome.touched_album_ids = photo_album_service.follow_capture_date_change(db, tenant_id=tenant_id, stored_files=changed_files)
        return outcome

    def visible_overview_items(self, db: Session, user, public_ids: list[uuid.UUID]) -> dict[uuid.UUID, FileOverviewItem]:
        """Die Dateien aus public_ids, die die Person in der Dateisuche (GET /files) sähe: eigener
        Mandant, files.read/photos.read getrennt, Reichweite für Abgabe-Dateien, kein Papierkorb.
        Fragt immer ab (auch mit leerer Liste), damit Aufrufer kein Zeit-Orakel bilden."""
        from app.core.permissions import P
        from app.services import context_visibility_service
        from app.services.access_service import AccessService

        if user.current_tenant_id is None:
            return {}
        if not user.can(P.FILES_READ) and not user.can(P.PHOTOS_READ):
            return {}
        only_images = not user.can(P.FILES_READ)
        exclude_images = not only_images and not user.can(P.PHOTOS_READ)
        items = self.list_tenant_files(
            db,
            user.current_tenant_id,
            limit=max(len(public_ids), 1),
            file_ids=list(public_ids),
            only_images=only_images,
            exclude_images=exclude_images,
            readable_assignment_ids=context_visibility_service.readable_assignment_ids(db, user),
            protocol_scope=AccessService().protocol_read_scope(db, user),
        )
        return {item.id: item for item in items}

    def _similar_visible(self, db: Session, viewer):
        """Prüfung für den Ähnlichkeitshinweis (ingest_file): sieht die Person mindestens eines der
        ähnlichen Bilder? Fragt immer ab, auch ohne Treffer. Ohne viewer: bisheriges Verhalten."""
        if viewer is None:
            return None

        def check(stored_file_ids: list[int]) -> bool:
            public_ids = list(db.scalars(select(StoredFile.public_id).where(StoredFile.id.in_(stored_file_ids))))
            return bool(self.visible_overview_items(db, viewer, public_ids))

        return check

    def visible_duplicate_ids(self, db: Session, viewer, tenant_id: int, checksums: list[str]) -> dict[str, uuid.UUID]:
        """Je Hash die älteste Datei mit diesem Inhalt, die die Person sehen darf (siehe
        visible_overview_items). Unsichtbare Treffer fehlen - für die Person ist der Inhalt dann
        «unbekannt» (kein Existenz-Orakel, Security-Review V-1/V-2). Die Sichtbarkeitsabfrage läuft
        immer, auch ohne Treffer (gleiche Antwortzeit-Logik wie POST /files/duplicate-check)."""
        existing = upload_precheck_service.find_existing(db, tenant_id, checksums)
        candidate_ids = list(dict.fromkeys(row.public_id for rows in existing.values() for row in rows))
        visible = self.visible_overview_items(db, viewer, candidate_ids)
        result: dict[str, uuid.UUID] = {}
        for checksum, rows in existing.items():
            match = next((row.public_id for row in rows if row.public_id in visible), None)
            if match is not None:
                result[checksum] = match
        return result

    def precheck_uploads(
        self, db: Session, *, tenant_id: int, request: UploadPrecheckRequest, user_id: int | None, viewer=None
    ) -> list[UploadPrecheckResult]:
        return upload_precheck_service.precheck(db, tenant_id=tenant_id, request=request, user_id=user_id, viewer=viewer)
    def recompute_capture_albums(self, db: Session, outcome: CaptureCorrectionOutcome) -> None:
        """Nach dem Commit von correct_capture_dates: Bestenauswahl der nachgezogenen Alben."""
        if outcome.touched_album_ids:
            from app.services import photo_album_service

            photo_album_service.recompute_best_of_for_albums(db, self, outcome.touched_album_ids)


    def _filter_exact_duplicates(
        self,
        db: Session,
        tenant_id: int,
        files: list[tuple[str, bytes]],
        duplicates_out: list[tuple[str, str]] | None = None,
        viewer=None,
    ) -> tuple[list[tuple[str, bytes]], list[str]]:
        """One indexed lookup per batch, before scanning or decoding any file. duplicates_out
        (optional) receives (filename, sha256) of every skipped file, so a caller can still
        enrich the existing image's metadata (see upload_precheck_service.enrich_existing).

        viewer (Upload mit angemeldeter Person): nur Duplikate, die diese Person sehen darf,
        werden übersprungen; ein unsichtbares gilt als unbekannt und wird als eigene Kopie
        gespeichert (keine fremde ID, kein Duplikat-Text)."""
        checksums = [hashlib.sha256(content).hexdigest() for _, content in files]
        if not checksums:
            return [], []
        if viewer is not None:
            seen = set(self.visible_duplicate_ids(db, viewer, tenant_id, checksums))
            return self._split_duplicates(files, checksums, seen, duplicates_out)
        rows = db.execute(
            select(StoredFile.checksum_sha256, StoredFile.source_checksum_sha256).where(
                StoredFile.tenant_id == tenant_id,
                # Gesperrte Dateien (Scan-Fehler) zählen nicht als vorhanden, sonst liesse sich nie
                # eine nutzbare Kopie hochladen (Audit Dateien/Fotos); "pending" wird noch geprüft.
                StoredFile.scan_status.notin_(BLOCKED_SCAN_STATUSES),
                or_(StoredFile.checksum_sha256.in_(checksums),
                    StoredFile.source_checksum_sha256.in_(checksums)),
            )
        )
        seen = {value for row in rows for value in row if value}
        return self._split_duplicates(files, checksums, seen, duplicates_out)

    @staticmethod
    def _split_duplicates(
        files: list[tuple[str, bytes]], checksums: list[str], seen: set[str], duplicates_out: list[tuple[str, str]] | None
    ) -> tuple[list[tuple[str, bytes]], list[str]]:
        accepted, warnings = [], []
        for file, checksum in zip(files, checksums):
            if checksum in seen:
                warnings.append(f"{file[0] or 'Datei'}: Exaktes Duplikat – bereits vorhanden, nicht erneut gespeichert.")
                if duplicates_out is not None:
                    duplicates_out.append((file[0] or "Datei", checksum))
            else:
                accepted.append(file)
                seen.add(checksum)
        return accepted, warnings

    async def save_protocol_image(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread bzw. Galerie-Ingest)
        self,
        db: Session,
        *,
        protocol_element_block: ProtocolElementBlock,
        file: UploadFile,
        title: str | None = None,
        caption: str | None = None,
        created_by: int | None = None,
        include_gps: bool = True,
        viewer=None,
        before_commit: Callable[[StoredFile], None] | None = None,
    ) -> ProtocolImageRead:
        """before_commit (Upload-Verlauf): erhält die neue Datei, noch in derselben Transaktion."""
        self.ensure_storage()

        mime = (file.content_type or "").split(";")[0].strip().lower()
        if mime not in ALLOWED_IMAGE_MIME_TYPES:
            raise HTTPException(status_code=400, detail=f"Unsupported file type '{mime}'. Allowed: JPEG, PNG, GIF, WebP, BMP, TIFF")

        content = await file.read()
        if len(content) > MAX_UPLOAD_BYTES:
            raise HTTPException(status_code=413, detail=f"File too large. Maximum size is {MAX_UPLOAD_BYTES // 1024 // 1024} MB")
        if not _content_matches_mime(content, mime):
            raise HTTPException(status_code=400, detail="Dateiinhalt passt nicht zum angegebenen Bildformat")
        if not include_gps:
            # «GPS-Daten des Bildes mitsenden» aus (Paket 9.3): nur der Standort fällt weg.
            content = await asyncio.to_thread(gps_strip.strip_gps, content, mime)

        tenant_id = self._resolve_tenant_id(db, protocol_element_block.id)
        checksum = hashlib.sha256(content).hexdigest()

        def reject_duplicates() -> None:
            existing_block_images = self.protocol_image_repository.list_for_protocol_block(db, protocol_element_block.id)
            if any(row.StoredFile.checksum_sha256 == checksum for row in existing_block_images):
                raise HTTPException(status_code=409, detail="Dieses Bild wurde bereits in diesen Block hochgeladen")
            # Mandantenweit nur sichtbare Duplikate melden; ein unsichtbares wird eigene Kopie
            _, duplicates = self._filter_exact_duplicates(db, tenant_id, [(file.filename or "Bild", content)], viewer=viewer)
            if duplicates:
                raise HTTPException(status_code=409, detail=duplicates[0])

        # Vorprüfung ohne Lock; Scan und Metadaten-Analyse ebenfalls ohne den Upload-Lock des
        # Mandanten (CONC-008), danach unter Lock erneut prüfen und speichern.
        reject_duplicates()

        # Unlike word-import documents and abgabebox uploads, protocol images were never
        # scanned at all (audit finding, 2026-08-25) - scan_status defaulted to "clean" in
        # the DB, so the image was treated as already-verified even though it never was.
        # scan_many() (not scan_bytes()) even for this single file: this method runs on the
        # request's event loop, and a direct scan_bytes() call would block the whole uvicorn
        # worker for every tenant until ClamAV answers (up to 30s on timeout).
        scan_status = (await scanner.scan_many([content], host=settings.clamav_host, port=settings.clamav_port))[0]
        # Metadaten-Analyse (PIL/pillow-heif) aus demselben Grund nicht auf dem Event-Loop.
        upload_metadata = await asyncio.to_thread(image_metadata_service.extract_image_metadata, content)
        await acquire_upload_lock(db, tenant_id)
        reject_duplicates()

        # No per-tenant total quota existed at all before this fix (audit finding,
        # 2026-08-25) - only the per-file MAX_UPLOAD_BYTES check above. Quota check and
        # the write that changes what the next check sees (the StoredFile insert, flushed
        # but not committed until the very end of this method) both happen inside a
        # per-tenant advisory lock so two near-simultaneous uploads can't both pass the
        # check before either has committed - see _tenant_protocol_image_upload_lock.
        quota_bytes = settings.protocol_image_storage_quota_mb * 1024 * 1024
        with _tenant_protocol_image_upload_lock(db, tenant_id):
            current_bytes = int(
                db.scalar(
                    select(func.coalesce(func.sum(StoredFile.file_size_bytes), 0))
                    .join(ProtocolImage, ProtocolImage.stored_file_id == StoredFile.id)
                    .where(StoredFile.tenant_id == tenant_id)
                )
                or 0
            )
            if current_bytes + len(content) > quota_bytes:
                raise HTTPException(
                    status_code=400,
                    detail=f"Speicherlimit für Protokollbilder erreicht (max. {settings.protocol_image_storage_quota_mb} MB pro Mandant)",
                )

            result = ingest_file(
                db,
                tenant_id=tenant_id,
                content=content,
                original_filename=file.filename or "bild",
                scan_status=scan_status,
                sniff=lambda c: mime if _content_matches_mime(c, mime) else None,
                max_bytes=MAX_UPLOAD_BYTES,
                storage_subdir_parts=(f"tenant-{tenant_id}", f"block-{protocol_element_block.id}"),
                enable_perceptual_dedupe=True,
                enable_thumbnail=True,
                capture_quality_scores=True,
                created_by=created_by,
                stored_file_repository=self.stored_file_repository,
                similar_visible=self._similar_visible(db, viewer),
            )
            stored_file = result.stored_file
            # Aufnahmedatum, GPS und Kamera wie beim Galerie-Upload festhalten - die Datei
            # liegt bereits als Original vor, Client-Angaben braucht es hier nicht.
            self._apply_upload_metadata(
                stored_file, content, converted=False, hint=None, estimated_taken_on=None, user_id=created_by, metadata=upload_metadata
            )

            protocol_image = ProtocolImage(
                protocol_element_block_id=protocol_element_block.id,
                stored_file_id=stored_file.id,
                sort_index=self.protocol_image_repository.next_sort_index(db, protocol_element_block.id),
                title=title,
                caption=caption,
            )
            protocol_image = self.protocol_image_repository.create(db, protocol_image)
            if before_commit is not None:
                before_commit(stored_file)
            db.commit()

        return ProtocolImageRead(
            id=protocol_image.public_id,
            protocol_element_block_id=protocol_element_block.public_id,
            stored_file_id=stored_file.public_id,
            sort_index=protocol_image.sort_index,
            title=protocol_image.title,
            caption=protocol_image.caption,
            original_name=stored_file.original_name,
            mime_type=stored_file.mime_type,
            file_size_bytes=stored_file.file_size_bytes,
            content_url=self.build_content_url(stored_file.public_id),
            duplicate_warning=result.duplicate_warning,
        )

    async def save_gallery_uploads(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread bzw. Galerie-Ingest)
        self,
        db: Session,
        *,
        tenant_id: int,
        files: list[tuple[str, bytes]],
        tags: list[str],
        created_by: int | None,
        upload_event_id: int | None = None,
        upload_assignment: SubmissionAssignment | None = None,
        upload_element_ref: str | None = None,
        upload_element_label: str | None = None,
        upload_cycle_config: CycleConfig | None = None,
        release_to_shared_albums: bool = False,
        live_clips: dict[str, bytes] | None = None,
        before_commit: Callable[[list[FileOverviewItem], list[str]], None] | None = None,
        estimated_taken_on: date | None = None,
        file_hints: dict[str, dict] | None = None,
        file_results: list[dict] | None = None,
        include_gps: bool = True,
        viewer=None,
    ) -> tuple[list[FileOverviewItem], list[str]]:
        """Persists a batch of already-decoded (filename, bytes) images for the "Dateien"/
        "Fotos" gallery upload window - only genuine images (magic bytes, not filename)
        should ever reach here; a .zip's entries are the caller's job to expand first (see
        process_pending_gallery_upload_jobs/iter_gallery_zip_entries, which calls this once per small
        batch of extracted entries rather than once for a whole ZIP - keeps this method
        itself simple/synchronous-shaped and reusable as the plain bytes-in/items-out
        fixture helper several other services' tests already use it as). Runs the same
        upload_pipeline.ingest_file() every internal upload path shares: magic-byte
        content verification (never the client-supplied filename/Content-Type), a size cap, a
        checksum + tenant-wide perceptual-hash duplicate check (same "sieht aus wie ein bereits
        hochgeladenes Bild" warning as protocol images), and thumbnail generation for the
        "Fotos" grid. Filters exact duplicates before scanning the remaining batch via scanner.scan_many()
        rather than one blocking scan_bytes() call per file. One bad file never aborts the
        whole batch - problems are collected into `errors` and returned alongside whatever did
        succeed.

        The upload_* kwargs are the optional Termin/Abgabe-Element/Zyklus target picker on
        the upload window - at most one of upload_event_id, (upload_assignment +
        upload_element_ref) or upload_cycle_config is ever set by a caller (see
        upload_gallery_images), and files land in the matching auto-album(s) once the whole
        batch is saved (see the end of this method). upload_cycle_config resolves each
        file's own EXIF capture date to a period independently (see the loop below) since a
        multi-file batch can span more than one Periode; the other two targets apply to
        every file in the batch alike.

        HEIC/HEIF images (iPhone photos, see apple_media) are converted to JPEG here, after the
        virus scan and before ingest_file - everything downstream only ever sees the JPEG.
        live_clips maps a file's name in `files` to the .mov/.mp4 of its Live Photo; the clip is
        transcoded to a small H.264 MP4, stored as its own StoredFile (no gallery_image row - it
        is not a gallery item itself) and linked via gallery_image.live_video_stored_file_id, so
        the grid can play it on hover. A clip that can't be used (infected, no ffmpeg, corrupt,
        over quota) never fails its image: it is stored as a plain photo plus a note in `errors`.

        Metadaten (siehe image_metadata_service): jedes neue Bild wird serverseitig analysiert
        (EXIF-Datum, Zeitzonen-Offset, GPS, Kamera; bei HEIC das Original vor der Konvertierung).
        estimated_taken_on (Schaetzdatum aus dem Upload-Popup) gilt fuer jedes Bild, fuer das der
        Server kein echtes Aufnahmedatum findet. file_hints sind clientseitig extrahierte
        Metadaten je SHA-256 - nur fuer konvertierte Bilder relevant und nur angewendet, wenn der
        hier neu berechnete Hash passt. Exakte Duplikate werden nicht gespeichert, ergaenzen aber
        fehlende Metadaten des vorhandenen Bildes. file_results (optional) erhaelt je Datei
        {name, status, file_id?, applied, conflicts, message?} fuer die Ergebnisanzeige."""
        self.ensure_storage()
        normalized_tags = _normalize_tags(tags)
        upload_event = db.get(Event, upload_event_id) if upload_event_id is not None else None
        file_hints = file_hints or {}
        results: list[dict] = file_results if file_results is not None else []
        duplicates: list[tuple[str, str]] = []
        # Vorfilter ohne Lock (bekannte Duplikate nicht scannen), dann der Virenscan - der
        # langsamste Schritt - ebenfalls ohne den Upload-Lock des Mandanten (Concurrency-Audit
        # CONC-008: vorher warteten alle anderen Uploads des Vereins inkl. Abgabebox so lange).
        # viewer (Auftraggeber des Galerie-Jobs): nur sichtbare Duplikate überspringen/ergänzen,
        # unsichtbare werden eigene Kopien (keine fremde ID, keine Metadaten - Security-Review V-2)
        live_clips = live_clips or {}
        # Auch Clips zu Bildern, die schon vorhanden sind: sie werden an das vorhandene Foto gehängt,
        # wenn es noch keinen Clip hat (1.12, _attach_clips_to_duplicates) - also mitprüfen.
        clip_names = [filename for filename, _content in files if filename in live_clips]
        files, duplicate_errors = self._filter_exact_duplicates(db, tenant_id, files, duplicates, viewer=viewer)
        scan_results = await scanner.scan_many(
            [content for _filename, content in files] + [live_clips[name] for name in clip_names],
            host=settings.clamav_host,
            port=settings.clamav_port,
        ) if files or clip_names else []
        scanned = list(zip(files, scan_results[: len(files)]))
        clip_scan_status = dict(zip(clip_names, scan_results[len(files) :]))
        # Ab hier bis zum Commit unter Lock: erneut auf Duplikate prüfen - ein paralleler Upload
        # desselben Bildes kann inzwischen gespeichert sein.
        await acquire_upload_lock(db, tenant_id, timeout_seconds=BACKGROUND_TIMEOUT_SECONDS)
        still_new, late_duplicate_errors = self._filter_exact_duplicates(db, tenant_id, files, duplicates, viewer=viewer)
        duplicate_errors += late_duplicate_errors
        keep = {id(file) for file in still_new}
        scanned = [(file, status) for file, status in scanned if id(file) in keep]
        files = [file for file, _status in scanned]
        scan_statuses = [status for _file, status in scanned]
        self._enrich_duplicates(
            db, tenant_id, duplicates, file_hints=file_hints, estimated_taken_on=estimated_taken_on, user_id=created_by, results=results,
            viewer=viewer,
        )
        duplicate_errors += await self._attach_clips_to_duplicates(
            db, tenant_id, duplicates, live_clips, clip_scan_status, results=results, created_by=created_by,
            include_gps=include_gps, viewer=viewer,
        )
        if not files:
            if before_commit:
                before_commit([], duplicate_errors)
            db.commit()
            return [], duplicate_errors

        # Fetched once and passed into every ingest_file() call below instead of letting
        # each call re-query it (audit fix, 2026-09-17 - see ingest_file's tenant_hashes
        # docstring) - ingest_file appends each newly-hashed file to this same list, so a
        # duplicate within this batch (not just against pre-existing uploads) still gets
        # caught for whichever file in the batch comes after it.
        tenant_hashes = self.stored_file_repository.list_tenant_image_hashes(db, tenant_id)

        items: list[FileOverviewItem] = []
        item_taken_at: dict[uuid.UUID, date | None] = {}
        errors: list[str] = list(duplicate_errors)
        for (filename, content), scan_status in zip(files, scan_statuses):
            label = filename or "Bild"
            source_checksum = hashlib.sha256(content).hexdigest()
            source_filename = filename
            if not include_gps:
                # «GPS-Daten des Bildes mitsenden» aus (Paket 9.3): Standort vor Konvertierung,
                # Analyse und Speichern entfernen; Datum, Kamera und Bilddaten bleiben.
                content = await asyncio.to_thread(gps_strip.strip_gps, content)
            original_content = content
            converted_from_heic = False
            heic_kept = False
            if scan_status not in ("infected", "error") and is_heic(content):
                try:
                    converted = await asyncio.to_thread(convert_heic_to_jpeg, content)
                except ParserUnavailable as exc:
                    # Parser-Dienst nicht erreichbar (C-06): nie den Upload verlieren - das HEIC-Original
                    # wird unverändert gespeichert (wie HEIC aus der Abgabebox). Vorschau, Ansichtsstufe,
                    # Metadaten und Analyse lesen HEIC im Parser-Dienst; thumbnail_backfill und die
                    # Metadaten-/Qualitäts-Backfills holen sie nach, sobald er wieder läuft.
                    report_parser_unavailable(exc, tenant_id=tenant_id)
                    converted = content
                    heic_kept = True
                if converted is None:
                    errors.append(f"{label}: HEIC-Datei konnte nicht gelesen werden")
                    results.append({"name": label, "status": "failed", "message": "HEIC-Datei konnte nicht gelesen werden", "code": "heic_unreadable"})
                    continue
                if not heic_kept:
                    content, filename = converted, jpeg_filename(filename)
                    converted_from_heic = True
            try:
                result = ingest_file(
                    db,
                    tenant_id=tenant_id,
                    content=content,
                    original_filename=filename or "bild",
                    scan_status=scan_status,
                    sniff=_sniff_image_mime,
                    max_bytes=GALLERY_DIRECT_IMAGE_MAX_BYTES,
                    storage_subdir_parts=(f"tenant-{tenant_id}", "gallery"),
                    enable_perceptual_dedupe=True,
                    enable_thumbnail=True,
                    capture_quality_scores=True,
                    created_by=created_by,
                    tags=normalized_tags,
                    too_large_message=f"zu gross (maximal {GALLERY_DIRECT_IMAGE_MAX_BYTES // 1024 // 1024} MB)",
                    unsupported_format_message="kein unterstütztes Bildformat",
                    infected_message="wurde von der Virenprüfung als infiziert erkannt und wurde nicht gespeichert",
                    stored_file_repository=self.stored_file_repository,
                    tenant_hashes=tenant_hashes,
                    similar_visible=self._similar_visible(db, viewer),
                )
            except HTTPException as exc:
                errors.append(f"{label}: {exc.detail}")
                results.append(upload_failure(label, exc))
                continue

            stored_file = result.stored_file
            stored_file.source_checksum_sha256 = source_checksum
            applied = self._apply_upload_metadata(
                stored_file,
                original_content,
                converted=converted_from_heic,
                hint=file_hints.get(source_checksum) if include_gps else None,
                estimated_taken_on=estimated_taken_on,
                user_id=created_by,
            )
            if not include_gps:
                _clear_gps(stored_file)
            item_taken_at[stored_file.public_id] = (
                stored_file.exif_taken_at.date() if stored_file.exif_taken_at is not None else stored_file.estimated_taken_on
            )

            # Auto-link to a Termin by capture date only when the uploader didn't already
            # target one themselves (GalleryUploadModal's Termin/Zyklus/Abgabe-Element
            # picker) - an explicit choice always wins over date matching, and
            # event_auto_linked is how photo_event_link_service.sync_photos_for_event later
            # tells the two apart when a Termin's own dates change.
            matched_event = (
                photo_event_link_service.find_matching_event(
                    db, tenant_id, photo_event_link_service.capture_date(stored_file)
                )
                if upload_event is None
                else None
            )
            linked_event = upload_event or matched_event

            live_video_file: StoredFile | None = None
            if source_filename in live_clips:
                live_video_file, clip_note = await self._store_live_clip(
                    db,
                    tenant_id=tenant_id,
                    image_filename=filename,
                    clip=live_clips[source_filename],
                    include_gps=include_gps,
                    scan_status=clip_scan_status[source_filename],
                    created_by=created_by,
                )
                if clip_note is not None:
                    errors.append(f"{label}: {clip_note}")

            db.add(
                GalleryImage(
                    tenant_id=tenant_id,
                    stored_file_id=stored_file.id,
                    live_video_stored_file_id=live_video_file.id if live_video_file is not None else None,
                    event_id=linked_event.id if linked_event is not None else None,
                    event_auto_linked=matched_event is not None,
                    # Stored so the Abgabe's max_files_per_element also counts photos uploaded
                    # this way (see submission_upload_rules.load_rules).
                    submission_assignment_id=upload_assignment.id if upload_assignment is not None else None,
                    submission_element_ref=upload_element_ref if upload_assignment is not None else None,
                    submission_element_label=upload_element_label if upload_assignment is not None else None,
                    created_by=created_by,
                )
            )
            db.flush()
            if live_video_file is not None:
                from app.services import live_clip_service

                gallery_row_id = db.scalar(select(GalleryImage.id).where(GalleryImage.stored_file_id == stored_file.id))
                live_clip_service.enqueue(db, tenant_id=tenant_id, gallery_image_id=gallery_row_id, clip_id=live_video_file.id, mode="transcode")
                db.flush()

            if result.duplicate_warning is not None:
                errors.append(f"{label}: Hinweis - ähnelt einem bereits im Mandanten hochgeladenen Bild")
            uploaded = {"name": label, "status": "uploaded", "file_id": str(stored_file.public_id), "applied": applied}
            if result.preview_pending or heic_kept:
                uploaded["notice"] = "preview_pending"
            results.append(uploaded)
            effective_day, date_source = effective_capture(stored_file)

            items.append(
                FileOverviewItem(
                    id=stored_file.public_id,
                    original_name=stored_file.original_name,
                    mime_type=stored_file.mime_type,
                    file_size_bytes=stored_file.file_size_bytes,
                    created_at=stored_file.created_at,
                    source="gallery_upload",
                    is_image=True,
                    content_url=self.build_content_url(stored_file.public_id),
                    thumbnail_url=self.build_thumbnail_url(stored_file.public_id),
                    tags_url=self.build_tags_url(stored_file.public_id),
                    metadata_url=self.build_metadata_url(stored_file.public_id),
                    ref_label="",
                    ref_date=linked_event.event_date if linked_event is not None else None,
                    ref_end_date=linked_event.event_end_date if linked_event is not None else None,
                    ref_href=None,
                    tags=list(stored_file.tags or []),
                    origin_tag="Direkt hochgeladen",
                    sharpness_score=stored_file.sharpness_score,
                    exposure_score=stored_file.exposure_score,
                    face_quality_score=stored_file.face_quality_score,
                    face_analyzed_at=stored_file.face_analyzed_at,
                    width=stored_file.width,
                    height=stored_file.height,
                    scan_status=stored_file.scan_status or "clean",
                    group_date=effective_day,
                    date_source=date_source,
                    exif_taken_at=stored_file.exif_taken_at,
                    estimated_taken_on=stored_file.estimated_taken_on,
                    capture_corrected_at=stored_file.capture_corrected_at,
                    context_label=linked_event.title if label_shown_everywhere(linked_event) else None,  # K6
                    # Clip erst nach der Umwandlung im media-worker abspielbar (1.10, live_clip_service)
                    live_video_url=None,
                )
            )

        if before_commit:
            before_commit(items, errors)
        db.commit()

        if items:
            # Deferred import: photo_album_service reuses SubmissionService's element-ref
            # helpers, and importing it at module level here would form an import cycle
            # (file_service -> photo_album_service -> submission_service -> file_service,
            # for submission_service's own _safe_storage_path import).
            from app.services import photo_album_service
            from app.services.event_service import swiss_today

            if upload_cycle_config is not None:
                # Group by cycle_year (a multi-file batch can span more than one Periode -
                # see the docstring), keeping one representative on_date per group so each
                # group can route through assign_uploaded_files' cycle_config/fallback_date
                # branch below instead of hand-rolling the same
                # get_or_create_cycle_album/add_items/commit/recompute_best_of sequence
                # here a second time (audit fix, 2026-09-17 - that branch had no caller at
                # all before this, while this method reimplemented its exact logic inline).
                groups: dict[int, list[uuid.UUID]] = {}
                representative_date_by_year: dict[int, date] = {}
                for item in items:
                    # Echtes, sonst geschaetztes Aufnahmedatum, sonst heute (= Uploaddatum, Schweizer Zeit).
                    on_date = item_taken_at.get(item.id) or swiss_today()
                    cycle_year = get_cycle_year(on_date, upload_cycle_config.reset_month, upload_cycle_config.reset_day)
                    groups.setdefault(cycle_year, []).append(item.id)
                    representative_date_by_year.setdefault(cycle_year, on_date)
                for cycle_year, file_ids in groups.items():
                    photo_album_service.assign_uploaded_files(
                        db,
                        self,
                        tenant_id=tenant_id,
                        stored_file_public_ids=file_ids,
                        cycle_config=upload_cycle_config,
                        fallback_date=representative_date_by_year[cycle_year],
                        release_shared=release_to_shared_albums,
                    )
            elif upload_event_id is not None or (upload_assignment is not None and upload_element_ref is not None):
                photo_album_service.assign_uploaded_files(
                    db,
                    self,
                    tenant_id=tenant_id,
                    stored_file_public_ids=[item.id for item in items],
                    event_id=upload_event_id,
                    assignment=upload_assignment,
                    element_ref=upload_element_ref,
                    element_label=upload_element_label,
                    release_shared=release_to_shared_albums,
                )

        return items, errors

    def _apply_upload_metadata(
        self,
        stored_file: StoredFile,
        original_content: bytes,
        *,
        converted: bool,
        hint: dict | None,
        estimated_taken_on: date | None,
        user_id: int | None,
        metadata: image_metadata_service.ImageMetadata | None = None,
    ) -> list[str]:
        """Serverseitige Analyse eines neu gespeicherten Bildes (bei HEIC das Original vor der
        Konvertierung), danach - nur fuer konvertierte Bilder - validierte Client-Hinweise und
        zuletzt das Schaetzdatum, falls kein echtes Aufnahmedatum gefunden wurde. Gibt die
        ergaenzten Feldgruppen zurueck, die NICHT aus der Datei selbst stammen. `metadata` ist
        eine bereits (z. B. per asyncio.to_thread) berechnete Analyse von original_content."""
        if metadata is None:
            metadata = image_metadata_service.extract_image_metadata(original_content)
        if converted:
            # Ausrichtung/Abmessungen des HEIC gelten nicht fuer das bereits gedrehte JPEG.
            metadata.orientation = None
            metadata.width = metadata.height = None
        image_metadata_service.apply_server_analysis(stored_file, metadata, source="server")
        extra = image_metadata_service.MergeOutcome()
        if converted and hint:
            incoming = image_metadata_service.metadata_from_client(hint.get("metadata"))
            extra.extend(image_metadata_service.merge_missing_metadata(stored_file, incoming, source="client", include_geometry=False))
        extra.extend(image_metadata_service.apply_estimated_date(stored_file, estimated_taken_on, user_id=user_id))
        return extra.applied

    def _enrich_duplicates(
        self,
        db: Session,
        tenant_id: int,
        duplicates: list[tuple[str, str]],
        *,
        file_hints: dict[str, dict],
        estimated_taken_on: date | None,
        user_id: int | None,
        results: list[dict],
        viewer=None,
    ) -> None:
        """Exakte Duplikate eines Uploads: vorhandenes Bild mit fehlenden Metadaten ergaenzen
        (gleiche Regeln wie der Vorab-Abgleich) und das Ergebnis je Datei festhalten.
        Mit viewer nur Dateien, die die Person sieht (ID) bzw. verwalten darf (Ergänzen)."""
        if not duplicates:
            return
        existing = upload_precheck_service.find_existing(db, tenant_id, [checksum for _, checksum in duplicates], lock=True)
        if viewer is not None:
            from app.services.file_trash_service import may_manage

            candidate_ids = list(dict.fromkeys(row.public_id for rows in existing.values() for row in rows))
            visible = self.visible_overview_items(db, viewer, candidate_ids)
            existing = {checksum: [row for row in rows if row.public_id in visible] for checksum, rows in existing.items()}
        for name, checksum in duplicates:
            shown = existing.get(checksum, [])
            # Ergänzen ist Schreiben: nur verwaltbare Treffer (ohne viewer wie bisher alle)
            matches = shown if viewer is None else [row for row in shown if may_manage(viewer, row.mime_type)]
            hint = file_hints.get(checksum) or {}
            outcome = upload_precheck_service.enrich_existing(
                db,
                matches,
                checksum,
                incoming=image_metadata_service.metadata_from_client(hint.get("metadata")),
                estimated=estimated_taken_on,
                user_id=user_id,
            ) if matches else image_metadata_service.MergeOutcome()
            results.append(
                {
                    "name": name,
                    "status": "metadata_updated" if outcome.applied else "skipped",
                    "file_id": str(shown[0].public_id) if shown else None,
                    "applied": outcome.applied,
                    "conflicts": outcome.conflicts,
                }
            )
        db.flush()

    async def _attach_clips_to_duplicates(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread bzw. Galerie-Ingest)
        self,
        db: Session,
        tenant_id: int,
        duplicates: list[tuple[str, str]],
        live_clips: dict[str, bytes],
        clip_scan_status: dict[str, str],
        *,
        results: list[dict],
        created_by: int | None,
        include_gps: bool,
        viewer=None,
    ) -> list[str]:
        """Live Photo erneut hochgeladen, das Bild ist schon da (1.12): der Clip kommt an das vorhandene
        Foto, wenn es noch keinen hat - so lässt sich ein Foto, dessen falscher Clip entfernt wurde
        (live_pair_check), durch erneutes Hochladen reparieren. Dass Bild und Clip zusammengehören,
        hat die Paarung schon über die Apple-Kennung geprüft (das Bild ist bytegleich mit dem
        vorhandenen). Hat das Foto schon einen Clip, bleibt alles, wie es ist («bereits vorhanden»).
        Mit viewer nur Fotos, die die Person sieht und verwalten darf. Gibt Hinweise zurück."""
        wanted = [(name, checksum) for name, checksum in duplicates if name in live_clips]
        if not wanted:
            return []
        from app.services import live_clip_service
        from app.services.file_trash_service import may_manage

        existing = upload_precheck_service.find_existing(db, tenant_id, [checksum for _name, checksum in wanted], lock=True)
        notes: list[str] = []
        for name, checksum in wanted:
            rows = existing.get(checksum, [])
            if viewer is not None:
                visible = self.visible_overview_items(db, viewer, [row.public_id for row in rows])
                rows = [row for row in rows if row.public_id in visible and may_manage(viewer, row.mime_type)]
            gallery = None
            target = None
            for row in rows:
                gallery = db.execute(
                    select(GalleryImage).where(GalleryImage.stored_file_id == row.id, GalleryImage.tenant_id == tenant_id).with_for_update()
                ).scalar_one_or_none()
                if gallery is not None:
                    target = row
                    break
            if gallery is None or target is None or gallery.live_video_stored_file_id is not None:
                continue
            clip, note = await self._store_live_clip(
                db, tenant_id=tenant_id, image_filename=target.original_name, clip=live_clips[name],
                scan_status=clip_scan_status.get(name, "error"), created_by=created_by, include_gps=include_gps,
            )
            if clip is None:
                notes.append(f"{name}: {note}")
                continue
            gallery.live_video_stored_file_id = clip.id
            db.flush()
            live_clip_service.enqueue(db, tenant_id=tenant_id, gallery_image_id=gallery.id, clip_id=clip.id, mode="transcode")
            db.flush()
            for result in reversed(results):
                if result.get("name") == name and result.get("status") in ("skipped", "metadata_updated"):
                    result["status"] = "metadata_updated"
                    result["applied"] = [*(result.get("applied") or []), "live_video"]
                    result["file_id"] = str(target.public_id)
                    break
        return notes

    async def _store_live_clip(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread bzw. Galerie-Ingest)
        self,
        db: Session,
        *,
        tenant_id: int,
        image_filename: str,
        clip: bytes,
        scan_status: str,
        created_by: int | None,
        include_gps: bool = True,
    ) -> tuple[StoredFile | None, str | None]:
        """(StoredFile, None) for a stored Live-Photo clip, else (None, Hinweis) - see
        save_gallery_uploads for why a bad clip only ever costs the "live" part."""
        if scan_status == "error":
            return None, "Live-Photo-Video konnte nicht auf Schadsoftware geprüft werden"
        if scan_status == "infected":
            return None, "Live-Photo-Video wurde von der Virenprüfung als infiziert erkannt und nicht gespeichert"
        # Seit 1.10 kein ffmpeg mehr hier (job-worker mit Secrets): der Clip wird roh gespeichert und
        # vom media-worker in der Sandbox umgewandelt (live_clip_service, Auftrag nach dem Bild).
        # Standort-Texte vorher entfernen, damit auch der rohe Clip keinen Standort enthält.
        from app.services.video_container import sniff_video_mime

        clip_mime = sniff_video_mime(clip[:64 * 1024])
        if clip_mime is None:
            return None, "Live-Photo-Video konnte nicht verarbeitet werden, als normales Foto gespeichert"
        stripped = await asyncio.to_thread(gps_strip.strip_gps, clip, clip_mime)
        try:
            result = ingest_file(
                db,
                tenant_id=tenant_id,
                content=stripped,
                original_filename=str(PurePosixPath(image_filename).with_suffix(".mp4")),
                scan_status=scan_status,
                sniff=lambda content: clip_mime if _sniff_live_clip_mime(content) is not None else None,
                max_bytes=MAX_LIVE_CLIP_BYTES,
                storage_subdir_parts=(f"tenant-{tenant_id}", "gallery"),
                enable_perceptual_dedupe=False,
                enable_thumbnail=False,
                created_by=created_by,
                stored_file_repository=self.stored_file_repository,
            )
        except HTTPException as exc:
            return None, f"Live-Photo-Video nicht gespeichert ({exc.detail}), als normales Foto gespeichert"
        return result.stored_file, None

    def _recheck_element_capacity(
        self, db: Session, tenant_id: int, assignment: SubmissionAssignment, element_ref: str, incoming: int
    ) -> None:
        """Takes the tenant upload lock (held until this transaction commits, i.e. across the
        caller's whole save) and re-counts the Abgabe-Element's remaining capacity - the
        authoritative version of the route's early check."""
        from app.services import submission_upload_rules  # deferred: import cycle, see photo_album_service below

        with _tenant_protocol_image_upload_lock(db, tenant_id):
            problem = submission_upload_rules.load_rules(db, assignment, element_ref).check_count(incoming)
        if problem is not None:
            db.rollback()
            raise HTTPException(status_code=400, detail=problem)

    async def save_document_uploads(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread bzw. Galerie-Ingest)
        self,
        db: Session,
        *,
        tenant_id: int,
        files: list[tuple[str, bytes]],
        tags: list[str],
        created_by: int | None,
        upload_event_id: int | None = None,
        upload_assignment: SubmissionAssignment | None = None,
        upload_element_ref: str | None = None,
        upload_element_label: str | None = None,
        upload_cycle_config_id: int | None = None,
        file_results: list[dict] | None = None,
        allow_images: bool = False,
        allow_duplicates: bool = False,
        viewer=None,
        include_gps: bool = True,
        before_commit: Callable[[], None] | None = None,
        locked_filter: Callable[[list[tuple[str, bytes]]], list[tuple[str, bytes]]] | None = None,
    ) -> tuple[list[FileOverviewItem], list[str]]:
        """"Dateien"-page counterpart of save_gallery_uploads for non-image documents (PDF,
        Office/OpenDocument, RTF, plain text, ZIP - see _sniff_document_mime). Same shared
        ingest_file() pipeline (magic-byte check instead of trusting the filename, size cap,
        ClamAV verdict, tenant storage quota), but no perceptual dedupe/thumbnail/quality
        scoring - none of that means anything for a document - and it runs inline in the
        request rather than as a background job, since a single document is capped at
        MAX_UPLOAD_BYTES. The optional upload_* Bezug (at most one of Termin / Zyklus / Abgabe
        + Abgabe-Element, validated by the route) is stored on the gallery_image row itself,
        which StoredFileRepository turns into the overview's ref_label. One bad file never
        aborts the batch - problems come back in `errors` next to whatever did succeed.

        With an Abgabe-Element Bezug the Abgabe's own file rules apply. The route has already
        rejected a batch violating them (see upload_documents); the Dateianzahl is checked
        once more here, under the tenant upload lock, because two near-simultaneous uploads
        into the same element could otherwise both pass the route's check.

        before_commit (Datei-Import, services/cloud_import/worker.py): wird aufgerufen, wenn
        file_results vollständig ist, noch in derselben Transaktion wie die neuen Dateien - so
        halten Import-Einträge und gespeicherte Dateien immer denselben Stand. Ohne neue Dateien
        (nur Duplikate) committet diese Methode nicht; der Aufrufer committet dann selbst.

        locked_filter (persönlicher Abgabe-Link): wird unter dem Upload-Lock des Mandanten mit den
        noch zu speichernden Dateien aufgerufen und gibt die zurück, die bleiben (dieselben
        Tupel). Der Aufrufer prüft damit seine eigene Duplikatregel erneut, nachdem eine
        gleichzeitige Anfrage committet hat; verworfene Dateien erscheinen nicht in file_results."""
        self.ensure_storage()
        normalized_tags = _normalize_tags(tags)
        results: list[dict] = file_results if file_results is not None else []
        duplicates: list[tuple[str, str]] = []
        # Vorfilter und Virenscan ohne den Upload-Lock des Mandanten (CONC-008), danach unter Lock
        # erneut auf Duplikate prüfen.
        # allow_duplicates (Pendenz-Dialog, «Kopie hochladen»): kein Überspringen exakter Duplikate,
        # jede Datei wird wie neu gespeichert (Virenscan, Magic-Byte, Quota gelten unverändert).
        duplicate_errors: list[str] = []
        if allow_images and not include_gps:
            # Bilder ohne Standort wie beim Galerie-Upload (gps_strip, Datenschutz-Paket 9.3);
            # Dokumente bleiben unverändert.
            files = [
                (name, await asyncio.to_thread(gps_strip.strip_gps, content, mime) if (mime := _owner_image_mime(content)) else content)
                for name, content in files
            ]
        if not allow_duplicates:
            files, duplicate_errors = self._filter_exact_duplicates(db, tenant_id, files, duplicates, viewer=viewer)
        scanned = list(zip(files, await scanner.scan_many(
            [content for _filename, content in files], host=settings.clamav_host, port=settings.clamav_port
        ))) if files else []
        await acquire_upload_lock(db, tenant_id)
        still_new = files
        if not allow_duplicates:
            still_new, late_duplicate_errors = self._filter_exact_duplicates(db, tenant_id, files, duplicates, viewer=viewer)
            duplicate_errors += late_duplicate_errors
        if locked_filter is not None:
            still_new = locked_filter(still_new)
        keep = {id(file) for file in still_new}
        scanned = [(file, status) for file, status in scanned if id(file) in keep]
        files = [file for file, _status in scanned]
        scan_statuses = [status for _file, status in scanned]
        if viewer is not None:
            # Nur sichtbare Treffer wurden übersprungen - deren ID meldet der Upload zurück
            visible_ids = self.visible_duplicate_ids(db, viewer, tenant_id, [checksum for _, checksum in duplicates])
            for name, checksum in duplicates:
                match_id = visible_ids.get(checksum)
                results.append({"name": name, "status": "skipped", "file_id": str(match_id) if match_id else None})
        else:
            existing = upload_precheck_service.find_existing(db, tenant_id, [checksum for _, checksum in duplicates])
            for name, checksum in duplicates:
                match = existing.get(checksum)
                results.append({"name": name, "status": "skipped", "file_id": str(match[0].public_id) if match else None})
        if not files:
            if before_commit:
                before_commit()
            return [], duplicate_errors
        if upload_assignment is not None and upload_element_ref is not None:
            self._recheck_element_capacity(db, tenant_id, upload_assignment, upload_element_ref, len(files))

        saved_public_ids: list[uuid.UUID] = []
        errors: list[str] = list(duplicate_errors)
        for (filename, content), scan_status in zip(files, scan_statuses):
            label = filename or "Datei"
            try:
                result = ingest_file(
                    db,
                    tenant_id=tenant_id,
                    content=content,
                    original_filename=filename or "datei",
                    scan_status=scan_status,
                    # ingest_file's sniff callback only receives the bytes - the filename's
                    # extension is what picks the signature to check them against.
                    # allow_images (persönlicher Abgabe-Link): Fotos zählen wie Dokumente, ohne
                    # Galerie-Verarbeitung; HEIC bleibt aussen vor (bräuchte die Umwandlung)
                    sniff=lambda data, name=filename: _sniff_document_mime(data, name or "") or (
                        _owner_image_mime(data) if allow_images else None
                    ),
                    max_bytes=MAX_UPLOAD_BYTES,
                    storage_subdir_parts=(f"tenant-{tenant_id}", "documents"),
                    enable_perceptual_dedupe=False,
                    enable_thumbnail=False,
                    created_by=created_by,
                    tags=normalized_tags,
                    too_large_message=f"zu gross (maximal {MAX_UPLOAD_BYTES // 1024 // 1024} MB)",
                    unsupported_format_message="kein unterstütztes Dokumentformat oder Inhalt passt nicht zur Dateiendung",
                    infected_message="wurde von der Virenprüfung als infiziert erkannt und wurde nicht gespeichert",
                    stored_file_repository=self.stored_file_repository,
                )
            except HTTPException as exc:
                errors.append(f"{label}: {exc.detail}")
                results.append(upload_failure(label, exc))
                continue

            stored_file = result.stored_file
            results.append({"name": label, "status": "uploaded", "file_id": str(stored_file.public_id)})
            db.add(
                GalleryImage(
                    tenant_id=tenant_id,
                    stored_file_id=stored_file.id,
                    event_id=upload_event_id,
                    cycle_config_id=upload_cycle_config_id,
                    submission_assignment_id=upload_assignment.id if upload_assignment is not None else None,
                    submission_element_ref=upload_element_ref,
                    submission_element_label=upload_element_label,
                    created_by=created_by,
                )
            )
            db.flush()
            # Logisches Dokument samt PDF-/Extraktionsauftrag in derselben Transaktion (ZIP und
            # andere Nicht-Dokumente bekommen keins, siehe documents/formats.py).
            document_service.register_upload(db, stored_file)
            saved_public_ids.append(stored_file.public_id)

        if before_commit:
            before_commit()
        db.commit()
        if not saved_public_ids:
            return [], errors
        items = self.list_tenant_files(
            db, tenant_id, source="gallery_upload", file_ids=saved_public_ids, limit=len(saved_public_ids)
        )
        return items, errors

    # Images per save_gallery_uploads() call while working through a gallery_upload_job -
    # bounds peak memory to roughly this many decoded images at once (each up to
    # MAX_UPLOAD_BYTES), independent of the job's total size, instead of the old route's
    # "decode the whole batch, then ingest all of it" shape.
    GALLERY_INGEST_BATCH_SIZE = 4
    GALLERY_INGEST_SLICE_SECONDS = 120

    def cleanup_gallery_staging(self, db: Session) -> None:
        active_paths = {
            path for paths in db.scalars(select(GalleryUploadJob.staged_paths).where(
                GalleryUploadJob.status.in_(["queued", "running"])
            )) for path in paths
        }
        cutoff = time.time() - 24 * 60 * 60  # deutlich länger als der 3-h-Empfang
        # _staging/download: temporäre Download-Kopien (gefilterte Fotos öffentlicher Links, Live-
        # Photo-ZIPs, Clips ohne Metadaten). Ihr BackgroundTask-unlink läuft nur nach vollständigem
        # Senden - bei einem Abbruch durch den Client blieben sie sonst für immer liegen (Nachtlauf
        # 2026-11-25). Nur Dateien direkt darin; der Album-ZIP-Cache (share-zip/) hat eigene Fristen.
        # _staging/documents, _staging/submission-access (persönlicher Abgabe-Link, auch von nicht
        # angemeldeten Personen) und _staging/live (Arbeitsordner der Live-Photo-Umwandlung) leeren
        # ihre Requests per finally/Kontextmanager - nach einem harten Abbruch (OOM, Deploy) blieben
        # ungeprüfte Uploads sonst unbefristet liegen (Security-Audit 2026-11-28, C-08).
        staging = Path(settings.upload_root) / "_staging"
        for directory, with_dirs in (
            (Path(settings.upload_root) / "_multipart", False),
            (staging / "gallery", False),
            (staging / "download", False),
            (staging / "documents", False),
            (staging / "submission-access", False),
            # Verschlüsselte Downloads (K8): Klartextkopie und verschlüsseltes ZIP nach Abbruch
            (staging / "protected-download", False),
            (staging / "live", True),
        ):
            if not directory.exists():
                continue
            for path in directory.iterdir():
                try:
                    if path.is_symlink() or path.stat().st_mtime >= cutoff:
                        continue
                    if path.is_file():
                        if str(path.relative_to(settings.storage_root)) not in active_paths:
                            path.unlink(missing_ok=True)
                    elif with_dirs and path.is_dir():
                        shutil.rmtree(path, ignore_errors=True)
                except FileNotFoundError:
                    pass  # ein gerade abgeschlossener Request hat die Datei übernommen

    def process_pending_gallery_upload_jobs(self, db: Session) -> None:
        """Background-loop task (see app/main.py's gallery_upload_ingest_loop): works
        through every currently-queued gallery_upload_job, oldest first, one at a time -
        called under run_advisory_locked_loop's cluster-wide lock, which doubles as the
        concurrency guard against two huge batches (each already up to GALLERY_ZIP_MAX_BYTES)
        being processed at once. Runs plain synchronously since run_advisory_locked_loop
        already offloads task(db) to its own thread via asyncio.to_thread -
        _run_gallery_upload_job is async (it awaits save_gallery_uploads' scan_many), so
        each job gets its own asyncio.run() here rather than this whole method being async
        itself."""
        self.cleanup_gallery_staging(db)
        # Der aufrufende Hintergrundloop hält den globalen Ingest-Lock. Ein running-Job
        # kann hier nur von einem abgebrochenen Vorgänger stammen. Quelldateien bleiben
        # bis zum erfolgreichen Abschluss erhalten; exakte Duplikate machen Replay sicher.
        for interrupted in db.scalars(select(GalleryUploadJob).where(GalleryUploadJob.status == "running")):
            interrupted.status = "queued"
            interrupted.total_files = None
        db.commit()
        while True:
            bind_tenant_scope(db, None)  # Auswahl des nächsten Jobs mandantenübergreifend
            job = self._next_fair_gallery_job(db)
            if job is None:
                return
            job.status = "running"
            job.started_at = datetime.now(UTC)
            # Zweites Sicherheitsnetz: der Job arbeitet nur im Mandanten des Auftrags (RLS, wie ein
            # Request des Auftraggebers). Vor dem Commit binden: die nächste Transaktion bekommt den
            # Mandanten über den after_begin-Hook (in der Savepoint-Testsitzung brach die Bindung
            # nach dem Commit das anschliessende Rollback der Fehlerbehandlung).
            bind_tenant_scope(db, job.tenant_id)
            db.commit()
            # Zeitscheibe (Concurrency-Audit CONC-008): ein grosser ZIP gibt nach
            # GALLERY_INGEST_SLICE_SECONDS ab, sobald andere Mandanten warten.
            self._ingest_slice_deadline = time.monotonic() + self.GALLERY_INGEST_SLICE_SECONDS
            try:
                asyncio.run(self._run_gallery_upload_job(db, job))
            except _IngestYield:
                # Fortschritt (processed_files, gespeicherte Bilder) ist committet; der Job wird beim
                # nächsten Durchgang an derselben Stelle fortgesetzt (resume in _run_gallery_upload_job).
                db.rollback()
                db.refresh(job)
                job.status = "queued"
                job.total_files = None
                db.commit()
                continue
            except UploadLockBusy:
                # Upload-Lock des Mandanten länger belegt (z. B. Word-Import) - Job bleibt in der
                # Warteschlange und wird beim nächsten Tick fortgesetzt (processed_files bleibt).
                db.rollback()
                db.refresh(job)
                job.status = "queued"
                db.commit()
                bind_tenant_scope(db, None)
                return
            except Exception as exc:
                from app.core.error_log import record_system_error

                db.rollback()
                # Hintergrundjob ausserhalb eines Requests: selbst ins Fehlerprotokoll (Audit Dateien/Fotos);
                # der Benutzer sieht nur den kuratierten Code, nie str(exc) mit Pfaden/Bucket-Namen.
                record_system_error(db, exc=exc, tenant_id=job.tenant_id)
                db.refresh(job)
                # _run_gallery_upload_job already cleans up each staged file as it finishes
                # with it, but an unexpected failure can abort partway through job.staged_paths
                # - sweep whatever's left so a persistently-failing job doesn't leak staged
                # files on disk forever (missing_ok since most will already be gone).
                for relative_path in job.staged_paths:
                    (Path(settings.storage_root) / relative_path).unlink(missing_ok=True)
                job.status = "failed"
                job.reserved_bytes = 0
                job.file_hints = {}  # Browser-Hinweise (u. a. GPS) nicht über das Jobende hinaus aufbewahren
                job.error = GALLERY_JOB_FAILED_CODE
                job.finished_at = datetime.now(UTC)
                db.commit()
                self._finish_upload_job(db, job)
            else:
                job.status = "done"
                job.reserved_bytes = 0
                job.file_hints = {}  # Browser-Hinweise (u. a. GPS) nicht über das Jobende hinaus aufbewahren
                job.finished_at = datetime.now(UTC)
                db.commit()
                for relative_path in job.staged_paths:
                    (Path(settings.storage_root) / relative_path).unlink(missing_ok=True)
                self._finish_upload_job(db, job)

    def _finish_upload_job(self, db: Session, job: GalleryUploadJob) -> None:
        """Upload-Verlauf: Vorgang abschliessen, wenn der Browser fertig ist und kein weiteres
        Paket mehr läuft. Fehler hier dürfen den Ingest nie aufhalten."""
        if job.upload_job_id is None:
            return
        from app.services import upload_job_service

        try:
            upload_job_service.maybe_finish(db, job.upload_job_id, job.tenant_id)
            db.commit()
        except Exception as exc:  # noqa: BLE001 - Verlauf ist nachrangig, der Upload ist gespeichert
            from app.core.error_log import record_system_error

            db.rollback()
            record_system_error(db, exc=exc, tenant_id=job.tenant_id)

    def _next_fair_gallery_job(self, db: Session) -> GalleryUploadJob | None:
        """Nächster wartender Job: zuerst Mandanten, die am längsten nicht bedient wurden (statt
        globaler FIFO - ein Verein mit vielen/grossen Uploads hielt alle anderen auf)."""
        candidate = aliased(GalleryUploadJob)
        # Letzter Start eines Jobs des Mandanten, unabhängig vom Status: ein Job, der seine
        # Zeitscheibe abgegeben hat, steht wieder auf "queued", behält aber started_at - sonst
        # käme sein Mandant (NULL, nulls_first) sofort wieder dran.
        last_served = (
            select(func.max(GalleryUploadJob.started_at))
            .where(GalleryUploadJob.tenant_id == candidate.tenant_id, GalleryUploadJob.started_at.is_not(None))
            .correlate(candidate)
            .scalar_subquery()
        )
        return db.scalars(
            select(candidate).where(candidate.status == "queued").order_by(last_served.asc().nulls_first(), candidate.created_at).limit(1)
        ).first()

    def _yield_if_others_wait(self, db: Session, job: GalleryUploadJob) -> None:
        deadline = getattr(self, "_ingest_slice_deadline", None)
        if deadline is None or time.monotonic() < deadline:
            return
        with tenant_scope_suspended(db):  # rls-ok: nur eine Anzahl wartender Jobs anderer Mandanten (Fairness)
            waiting = db.scalar(
                select(func.count()).select_from(GalleryUploadJob).where(GalleryUploadJob.status == "queued", GalleryUploadJob.tenant_id != job.tenant_id)
            )
        if waiting:
            raise _IngestYield()

    async def _run_gallery_upload_job(self, db: Session, job: GalleryUploadJob) -> None:  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread bzw. Galerie-Ingest)
        upload_assignment = db.get(SubmissionAssignment, job.upload_assignment_id) if job.upload_assignment_id else None
        upload_cycle_config = db.get(CycleConfig, job.upload_cycle_config_id) if job.upload_cycle_config_id else None

        # total_files is None exactly when the batch contains at least one ZIP (see
        # upload_gallery_images) - its matching entries aren't known until drained, so this
        # job counts every file (ZIP entries and any plain images alongside it alike)
        # incrementally instead of trusting the upfront count a pure-images batch gets.
        counting_incrementally = job.total_files is None
        if counting_incrementally:
            job.total_files = job.processed_files
            db.commit()
        resume = {"remaining": job.processed_files}

        # Live Photos selected as separate files (IMG_1.HEIC + IMG_1.MOV): the clip is read
        # together with its image below and skipped as a file of its own. A ZIP is never
        # paired with a clip - only its own entries are (see iter_gallery_zip_entries).
        plain_indexes = [i for i, path in enumerate(job.staged_paths) if not path.lower().endswith(".zip")]
        plain_names = [job.original_filenames[i] for i in plain_indexes]
        # Seit 1.12 entscheidet die Apple-Kennung mit (apple_media.pair_live_clips): ein gleichnamiges
        # normales Video oder der Clip eines anderen Fotos wird nicht mehr angehängt.
        def read_identifiers() -> list[str | None]:
            candidates = live_pair_candidates(plain_names)
            return [
                (clip_content_identifier if is_live_clip_name(name) else image_content_identifier)(
                    Path(settings.storage_root) / job.staged_paths[plain_indexes[position]]
                )
                if position in candidates
                else None
                for position, name in enumerate(plain_names)
            ]

        pairs_by_plain_position = pair_live_clips(plain_names, await asyncio.to_thread(read_identifiers))
        clip_index_for_image = {plain_indexes[image]: plain_indexes[clip] for image, clip in pairs_by_plain_position.items()}
        paired_clip_indexes = set(clip_index_for_image.values())
        if not counting_incrementally:
            # Die Route zählt nur nach Namen; ein nicht gepaarter Clip ist eine eigene Datei
            job.total_files = len(job.staged_paths) - len(paired_clip_indexes)
            db.commit()

        for index, (relative_path, original_filename) in enumerate(zip(job.staged_paths, job.original_filenames)):
            if index in paired_clip_indexes:
                continue
            staged_path = Path(settings.storage_root) / relative_path
            clip_path = (
                Path(settings.storage_root) / job.staged_paths[clip_index_for_image[index]]
                if index in clip_index_for_image
                else None
            )
            if staged_path.suffix.lower() == ".zip":
                await self._ingest_gallery_zip(
                    db, job, staged_path, upload_assignment=upload_assignment,
                    upload_cycle_config=upload_cycle_config, resume=resume, zip_name=original_filename,
                )
            elif resume["remaining"]:
                resume["remaining"] -= 1
            elif is_gallery_video_name(original_filename) and clip_path is None:
                # Galerie-Video (1.8.0): pfadbasiert, nie read_bytes() (bis 1 GiB)
                from app.services.video_ingest import ingest_gallery_video

                self._yield_if_others_wait(db, job)
                await ingest_gallery_video(
                    self, db, job, staged_path, original_filename,
                    upload_assignment=upload_assignment, upload_cycle_config=upload_cycle_config,
                )
                if counting_incrementally:
                    db.refresh(job)
                    job.total_files += 1
                    db.commit()
            else:
                self._yield_if_others_wait(db, job)
                await self._ingest_gallery_batch(
                    db, job, [(original_filename, staged_path.read_bytes())],
                    upload_assignment=upload_assignment, upload_cycle_config=upload_cycle_config,
                    live_clips={original_filename: clip_path.read_bytes()} if clip_path is not None else None,
                )
                if counting_incrementally:
                    db.refresh(job)
                    job.total_files += 1
                    db.commit()

    async def _ingest_gallery_zip(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread bzw. Galerie-Ingest)
        self,
        db: Session,
        job: GalleryUploadJob,
        staged_path: Path,
        *,
        upload_assignment: SubmissionAssignment | None,
        upload_cycle_config: CycleConfig | None,
        resume: dict[str, int] | None = None,
        zip_name: str | None = None,
    ) -> None:
        """Streams staged_path via iter_gallery_zip_entries and ingests it in bounded
        batches - see GALLERY_INGEST_BATCH_SIZE. A queued job's total_files starts at 0 (see
        _run_gallery_upload_job's counting_incrementally) and grows here as matching entries
        are discovered, one batch at a time, rather than only being known once the whole ZIP
        is drained - otherwise the status bar's "X von Y" denominator would stay blank for
        this job's entire (potentially long) run, exactly for the large-ZIP case this job
        exists to handle well. Unlike the old in-memory extract_image_files_from_zip, the
        streaming generator itself has no way to know upfront whether the ZIP will turn out
        to contain zero images - saw_anything tracks that here instead, so a ZIP with no
        images and no per-entry problems still gets one clear error rather than silently
        importing nothing."""
        resume = resume if resume is not None else {"remaining": 0}
        skip_clip = False
        batch: list[tuple[str, bytes]] = []
        live_clips: dict[str, bytes] = {}
        saw_anything = False
        # Upload-Verlauf: abgelehnte Einträge als Zeilen im Vorgang (gepuffert, mit den Bildern
        # committet). Bei einem fortgesetzten Ingest nur Ablehnungen nach dem Wiederaufnahmepunkt -
        # die davor hat der erste Lauf schon erfasst.
        rejections: list[dict] = []
        rejection_count = 0
        archive = (zip_name or "")[:120]

        def remember(rejection: GalleryZipRejection) -> None:
            nonlocal rejection_count
            if resume["remaining"] > 0 or job.upload_job_id is None or rejection_count >= MAX_ZIP_REJECTION_ITEMS:
                return
            rejection_count += 1
            rejections.append({
                "name": rejection.name or zip_name or "ZIP", "status": "failed", "code": rejection.code,
                "params": {"archive": archive} if rejection.name else {}, "size": rejection.size,
            })

        def record_rejections() -> None:
            nonlocal rejections
            if not rejections:
                return
            from app.models.upload_history_entities import UploadJob
            from app.services import upload_job_service

            upload_job_service.record_results(db, db.get(UploadJob, job.upload_job_id), rejections)
            rejections = []

        async def flush() -> None:  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread bzw. Galerie-Ingest)
            nonlocal batch, live_clips
            record_rejections()
            db.refresh(job)
            job.total_files += len(batch)
            db.commit()
            await self._ingest_gallery_batch(
                db, job, batch, upload_assignment=upload_assignment, upload_cycle_config=upload_cycle_config, live_clips=live_clips
            )
            batch, live_clips = [], {}

        for item in iter_gallery_zip_entries(staged_path):
            if isinstance(item, GalleryZipRejection):
                remember(item)
                if item.message is None:
                    continue  # Nicht-Bild: nur als Zeile, der Text bleibt zusammengefasst
                saw_anything = True
                job.errors = list(dict.fromkeys([*job.errors, item.message]))
                record_rejections()
                db.commit()
                continue
            saw_anything = True
            if isinstance(item, str):
                job.errors = list(dict.fromkeys([*job.errors, item]))
                db.commit()
                continue
            if isinstance(item, GalleryZipVideo):
                # Video (1.10): einzeln, pfadbasiert wie ein direkt hochgeladenes Video; die Bilder
                # davor zuerst, damit die Reihenfolge (und die Wiederaufnahme) stimmt
                skip_clip = False
                if resume["remaining"] > 0:
                    resume["remaining"] -= 1
                    continue
                if batch:
                    await flush()
                self._yield_if_others_wait(db, job)
                await self._ingest_gallery_zip_video(
                    db, job, item, upload_assignment=upload_assignment, upload_cycle_config=upload_cycle_config, remember=remember,
                )
                continue
            if isinstance(item, GalleryZipClip):
                # Always directly follows its image (see iter_gallery_zip_entries), which is
                # why a batch is only flushed *before* the next image is added, never right
                # after one - otherwise a pair could be split across two batches.
                if not skip_clip:
                    live_clips[item.image_name] = item.content
                continue
            skip_clip = resume["remaining"] > 0
            if skip_clip:
                resume["remaining"] -= 1
                continue
            # Clips are matched to images by name, so two same-named images (different ZIP
            # folders) must not share a batch.
            if len(batch) >= self.GALLERY_INGEST_BATCH_SIZE or any(name == item[0] for name, _content in batch):
                await flush()
                self._yield_if_others_wait(db, job)
            batch.append(item)
        if batch:
            await flush()
        if not saw_anything:
            db.refresh(job)
            job.errors = [*job.errors, "ZIP enthält keine Bilddateien"]
            if not rejection_count:
                remember(GalleryZipRejection(name="", code="zip_no_images", message=None))
        record_rejections()
        db.commit()

    async def _ingest_gallery_zip_video(  # loop-ok: nur im Worker-Thread (Galerie-Ingest)
        self, db: Session, job: GalleryUploadJob, item: "GalleryZipVideo", *, upload_assignment, upload_cycle_config, remember,
    ) -> None:
        from app.services.video_ingest import ingest_gallery_video

        db.refresh(job)
        job.total_files += 1
        db.commit()
        work_dir = Path(settings.upload_root) / "_staging" / "gallery-zip-video"
        extracted = await asyncio.to_thread(item.extract, work_dir)
        if isinstance(extracted, str):
            remember(GalleryZipRejection(item.name, extracted, None, item.size))
            db.refresh(job)
            job.errors = [*job.errors, f"{item.name}: Video konnte nicht aus dem ZIP gelesen werden, übersprungen"]
            job.processed_files += 1
            db.commit()
            return
        try:
            await ingest_gallery_video(
                self, db, job, extracted, item.name, upload_assignment=upload_assignment, upload_cycle_config=upload_cycle_config,
            )
        finally:
            extracted.unlink(missing_ok=True)

    async def _ingest_gallery_batch(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread bzw. Galerie-Ingest)
        self,
        db: Session,
        job: GalleryUploadJob,
        batch: list[tuple[str, bytes]],
        *,
        upload_assignment: SubmissionAssignment | None,
        upload_cycle_config: CycleConfig | None,
        live_clips: dict[str, bytes] | None = None,
    ) -> None:
        # Den Upload-Lock nimmt save_gallery_uploads erst nach dem Virenscan (CONC-008) - ausser
        # bei Abgabe-Element-Bezug: dort hält ihn die Regelprüfung unten schon bis zum Commit. Die
        # Reservierung dieses Batches wird in derselben Transaktion durch StoredFiles
        # ersetzt. Abgewiesene/Duplikat-Dateien geben ihre Reservierung ebenfalls frei.
        db.refresh(job)
        job.reserved_bytes = max(0, (job.reserved_bytes or 0) - sum(len(data) for _, data in batch) - sum(len(data) for data in (live_clips or {}).values()))
        db.flush()
        rule_errors: list[str] = []
        if upload_assignment is not None and job.upload_element_ref is not None:
            from app.services import submission_upload_rules  # deferred: import cycle, see photo_album_service below

            # The lock stays held until save_gallery_uploads' commit, so the count below can't
            # go stale before this batch's rows are written.
            with _tenant_protocol_image_upload_lock(db, job.tenant_id):
                rules = submission_upload_rules.load_rules(db, upload_assignment, job.upload_element_ref)
            batch, rule_errors = rules.filter_batch(batch)
        # Regeltexte (Abgabe-Regeln des Mandanten) bleiben Text; der Code ordnet sie nur ein.
        batch_results: list[dict] = [
            {"name": error.split(":", 1)[0], "status": "failed", "message": error, "code": "rule_violation"} for error in rule_errors
        ]

        def checkpoint(items: list[FileOverviewItem], errors: list[str]) -> None:
            # Upload-Verlauf (0250): Items dieses Pakets in derselben Transaktion wie die Dateien
            if job.upload_job_id is not None:
                from app.models.upload_history_entities import UploadJob
                from app.services import upload_job_service

                upload_job_service.record_results(db, db.get(UploadJob, job.upload_job_id), batch_results)
            job.imported_file_ids = [*job.imported_file_ids, *(str(item.id) for item in items)]
            job.errors = [*job.errors, *rule_errors, *errors]
            job.file_results = [*job.file_results, *batch_results]
            job.processed_files += len(batch) + len(rule_errors)

        if not batch:
            checkpoint([], [])
            db.commit()
        else:
            await self._save_gallery_batch(
                db, job, batch, upload_assignment=upload_assignment,
                upload_cycle_config=upload_cycle_config, live_clips=live_clips,
                before_commit=checkpoint, file_results=batch_results,
            )

    async def _save_gallery_batch(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread bzw. Galerie-Ingest)
        self,
        db: Session,
        job: GalleryUploadJob,
        batch: list[tuple[str, bytes]],
        *,
        upload_assignment: SubmissionAssignment | None,
        upload_cycle_config: CycleConfig | None,
        live_clips: dict[str, bytes] | None = None,
        before_commit: Callable[[list[FileOverviewItem], list[str]], None] | None = None,
        file_results: list[dict] | None = None,
    ) -> tuple[list[FileOverviewItem], list[str]]:
        return await self.save_gallery_uploads(
            db,
            tenant_id=job.tenant_id,
            files=batch,
            tags=list(job.tags),
            created_by=job.requested_by,
            upload_event_id=job.upload_event_id,
            upload_assignment=upload_assignment,
            upload_element_ref=job.upload_element_ref,
            upload_element_label=job.upload_element_label,
            upload_cycle_config=upload_cycle_config,
            release_to_shared_albums=job.release_to_shared_albums,
            live_clips=live_clips,
            before_commit=before_commit,
            estimated_taken_on=job.estimated_taken_on,
            file_hints=dict(job.file_hints or {}),
            file_results=file_results,
            include_gps=job.include_gps,
            viewer=_gallery_job_viewer(db, job),
        )

    def save_word_import_document(
        self,
        db: Session,
        *,
        tenant_id: int,
        filename: str,
        content: bytes,
        created_by: int | None = None,
        viewer=None,
    ) -> StoredFile:
        """Stays a plain synchronous method (unlike save_protocol_image/save_gallery_uploads):
        its caller, WordImportQueueService.ingest(), itself runs inside run_in_threadpool()
        (see routes/word_import.py) because analyze() is a long, synchronous parse - there is
        no event loop to block here in the first place, so the plain blocking scanner.scan_bytes()
        is the right tool, not scan_many()."""
        acquire_upload_lock_sync(db, tenant_id)
        # viewer: 409 nur für Dateien, die die Person sieht; sonst eigene Kopie (kein Orakel)
        _, duplicates = self._filter_exact_duplicates(db, tenant_id, [(filename, content)], viewer=viewer)
        if duplicates:
            raise HTTPException(status_code=409, detail=duplicates[0])
        self.ensure_storage()

        # SECURITY: scan before anything ever touches disk - an uploaded .docx/.pdf is
        # opened later by every writer/admin of the tenant via "Original-Dokument öffnen"
        # (GET /stored-files/{id}/content), so this is the point where malware smuggled
        # in a structurally-valid document must be caught. 'infected' is rejected outright
        # (nothing is written, no StoredFile row created). 'pending' (ClamAV unreachable)
        # still gets stored - fail-open, same convention as the abgabebox scanner - but is
        # blocked from download until the periodic rescan sweep resolves it, see
        # get_stored_file_content() in routes/files.py and rescan_pending_internal_files()
        # below.
        scan_status = scanner.scan_bytes(content, host=settings.clamav_host, port=settings.clamav_port)

        result = ingest_file(
            db,
            tenant_id=tenant_id,
            content=content,
            original_filename=filename,
            scan_status=scan_status,
            sniff=_sniff_word_import_mime,
            max_bytes=MAX_UPLOAD_BYTES,
            storage_subdir_parts=("word-imports", f"tenant-{tenant_id}"),
            enable_perceptual_dedupe=False,
            enable_thumbnail=False,
            created_by=created_by,
            too_large_message=f"Datei zu gross. Maximum {MAX_UPLOAD_BYTES // 1024 // 1024} MB",
            unsupported_format_message="Datei ist keine gültige .docx- oder .pdf-Datei",
            infected_message=f"Datei '{filename}' wurde von der Virenprüfung als infiziert erkannt und wurde nicht gespeichert",
            stored_file_repository=self.stored_file_repository,
        )
        # Allgemeine Dokumentebene (PDF-Ansicht, Textextraktion) - unabhängig vom
        # protokollspezifischen Import, der die Datei weiter selbst liest.
        document_service.register_upload(db, result.stored_file)
        return result.stored_file

    def rescan_pending_internal_files(self, db: Session) -> dict:
        """Periodic sweep (see main.py's upload_pipeline_rescan_loop) for the three internal
        upload paths' StoredFile rows still marked 'pending' because ClamAV was unreachable at
        upload time - fail-open + rescan convention shared with the abgabebox scanner
        (submission_service.py's rescan_all_pending, handled by its own, separate
        abgabebox_rescan_loop since it also has to move files out of quarantine). None of the
        three internal paths ever quarantine into a separate directory (they're written to
        their final path directly), so a clean/infected verdict here is just a status flip, no
        file move needed."""
        pending = self.stored_file_repository.list_pending_internal_files(db)
        results = {"scanned": len(pending), "clean": 0, "infected": 0, "still_pending": 0}
        store = get_object_store()
        for stored_file in pending:
            try:
                # Arbeitsordner auf Platte (Videos bis 1 GiB, /tmp ist im Container ein kleines tmpfs)
                with store.local_copy(MAIN, stored_file.storage_path, work_dir=storage_work_dir("scan")) as file_path:
                    if is_video_mime(stored_file.mime_type):
                        result = scanner.scan_large_file(file_path, host=settings.clamav_host, port=settings.clamav_port, wait_seconds=30)
                    else:
                        result = scanner.scan_file(file_path, host=settings.clamav_host, port=settings.clamav_port)
            except ObjectNotFound:
                # Wie bisher scan_file() auf eine fehlende Datei: kein Befund, nicht "clean".
                result = "error"
            if result == "pending":
                results["still_pending"] += 1
                continue
            self.stored_file_repository.update_scan_status(db, stored_file, scan_status=result)
            results[result if result in ("clean", "infected") else "still_pending"] += 1
        db.commit()
        return results

    def read_stored_file_bytes(self, stored_file: StoredFile) -> bytes:
        content = _read_object(MAIN, stored_file.storage_path)
        if content is None:
            raise HTTPException(status_code=404, detail="Datei fehlt im Speicher")
        return content

    def delete_stored_file(self, db: Session, stored_file: StoredFile) -> None:
        """Datei überall entfernen (Objekt, Vorschau, Dokumente, Album- und Linkeinträge), siehe
        file_eraser.FileEraser. Der Aufrufer committet; die eigene Vorschau "<id>.jpg" wird wie
        bisher sofort gelöscht (Audit MAIN-BE-005)."""
        from app.services.file_eraser import FileEraser

        eraser = FileEraser()
        eraser.erase(db, stored_file, namespace=MAIN)
        eraser.after_commit(db)

    def delete_gallery_images(
        self, db: Session, tenant_id: int, file_ids: list[uuid.UUID], *, eraser=None
    ) -> tuple[list[uuid.UUID], list[str]]:
        """Bulk hard-delete for the Fotos page's multi-select "Löschen" action and the
        "Ähnliche" tab's "Nur beste behalten" - gallery uploads only. Protocol images,
        word-import source documents and submission uploads each have their own deletion
        semantics this must not bypass (a dedicated permission-checked route, or a soft-
        delete owned by the abgabebox sync), so any id resolving to one of those sources is
        reported back as an error instead of deleted - same partial-success shape as
        save_gallery_uploads' (items, errors) return. Caller commits.

        Album- und Linkeinträge entfernt erst FileEraser.erase, und zwar nur für Dateien, die
        hier tatsächlich gelöscht werden (Audit Dateien/Fotos: der frühere Vorab-Drop durch den
        Aufrufer nahm abgelehnte Fotos still aus allen Alben). Mit ``eraser`` (FileEraser) sammelt
        der Aufrufer Vorschaubilder und betroffene Alben und ruft nach dem Commit
        ``eraser.after_commit(db)`` auf."""
        from app.services.file_eraser import FileEraser

        own_eraser = eraser is None
        if eraser is None:
            eraser = FileEraser()
        rows = self.stored_file_repository.list_tenant_files(db, tenant_id, file_ids=file_ids, limit=max(len(file_ids), 1))
        rows_by_public_id = {row.public_id: row for row in rows}
        deleted: list[uuid.UUID] = []
        errors: list[str] = []
        for file_id in file_ids:
            row = rows_by_public_id.get(file_id)
            if row is None:
                errors.append("Datei nicht gefunden")
                continue
            if row.source != "gallery_upload":
                errors.append(f"{row.original_name}: kann von hier aus nicht gelöscht werden (Quelle: {row.origin_tag})")
                continue
            stored_file = self.stored_file_repository.get(db, row.id)
            if stored_file is None:
                errors.append(f"{row.original_name}: nicht gefunden")
                continue
            live_video_id = db.scalar(select(GalleryImage.live_video_stored_file_id).where(GalleryImage.stored_file_id == stored_file.id))
            db.execute(delete(GalleryImage).where(GalleryImage.stored_file_id == stored_file.id))
            eraser.erase(db, stored_file, namespace=MAIN)
            live_video = self.stored_file_repository.get(db, live_video_id) if live_video_id is not None else None
            if live_video is not None:
                eraser.erase(db, live_video, namespace=MAIN)
            deleted.append(file_id)
        if own_eraser:
            eraser.after_commit(db)
        return deleted, errors

    def bulk_update_tags(
        self, db: Session, tenant_id: int, file_ids: list[uuid.UUID], add_tags: list[str], remove_tags: list[str]
    ) -> int:
        """Backs the Fotos page's multi-select "Tags hinzufügen" bulk action. Returns the
        number of files actually changed (a file already carrying every add_tag and none of
        remove_tags is left untouched)."""
        rows = self.stored_file_repository.list_tenant_files(db, tenant_id, file_ids=file_ids, limit=max(len(file_ids), 1))
        add = set(_normalize_tags(add_tags))
        remove = set(_normalize_tags(remove_tags))
        updated = 0
        # Zeilen in fester Reihenfolge sperren und frisch lesen: zwei gleichzeitige Sammelaktionen
        # mischten sonst beide den alten Stand und der zuerst committete Tag ging verloren
        # (kein Deadlock zwischen zwei Aufrufern dank gleicher Reihenfolge).
        for row in sorted(rows, key=lambda item: item.id):
            stored_file = db.get(StoredFile, row.id, with_for_update={"key_share": True}, populate_existing=True)
            if stored_file is None:
                continue
            next_tags = _normalize_tags(list((set(stored_file.tags or []) | add) - remove))
            if next_tags != list(stored_file.tags or []):
                stored_file.tags = next_tags
                db.add(stored_file)
                updated += 1
        db.commit()
        return updated

    def get_stored_file(self, db: Session, stored_file_id: int, *, tenant_id: int | None = None) -> StoredFile | None:
        # tenant_id is optional only for callers that already did their own equivalent
        # check upstream (e.g. files.py's ensure_can_read_stored_file) - every other
        # caller should pass it. A bare PK lookup with no tenant filter at all was a
        # latent IDOR trap for any future caller that reused this without adding its own
        # check (audit finding, 2026-08-25); not currently reachable cross-tenant since
        # every existing caller already reaches this via a separately tenant-checked path.
        if tenant_id is not None:
            return self.stored_file_repository.get_for_tenant(db, stored_file_id, tenant_id)
        return self.stored_file_repository.get(db, stored_file_id)

    def delete_protocol_image(self, db: Session, image_id: int) -> bool:
        from app.services.file_eraser import FileEraser

        protocol_image = self.protocol_image_repository.get(db, image_id)
        if protocol_image is None:
            return False
        stored_file_id = protocol_image.stored_file_id
        self.protocol_image_repository.delete(db, protocol_image)
        db.flush()
        # Audit MAIN-BE-001: "Aus letztem Protokoll übernehmen" legt ProtocolImage-Zeilen mit
        # derselben stored_file_id an. Die Datei nur löschen, wenn nichts anderes mehr auf sie zeigt;
        # das Vorschaubild erst nach dem Commit entfernen.
        eraser = FileEraser(self)
        eraser.erase_if_unreferenced(db, [stored_file_id])
        db.commit()
        eraser.after_commit(db)
        return True

    def _resolve_tenant_id(self, db: Session, protocol_element_block_id: int) -> int:
        protocol_element_block = db.get(ProtocolElementBlock, protocol_element_block_id)
        if protocol_element_block is None:
            raise ValueError("Protocol element block not found")
        protocol_element = db.get(ProtocolElement, protocol_element_block.protocol_element_id)
        if protocol_element is None:
            raise ValueError("Protocol element not found")
        protocol = db.get(Protocol, protocol_element.protocol_id)
        if protocol is None:
            raise ValueError("Protocol not found")
        return protocol.tenant_id
