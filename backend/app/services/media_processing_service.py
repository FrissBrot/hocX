"""Verarbeitung der Galerie-Videos im media-worker (Warteschlange video_asset, Migration 0337).

Ablauf je Video (wie document_processing_service):
1. ``claim_next``: atomar per FOR UPDATE SKIP LOCKED mit Lease; fair je Mandant (der am längsten
   nicht bediente Mandant zuerst). Abgelaufene Leases werden neu übernommen; nach MAX_ATTEMPTS
   ist der Auftrag ``failed``.
2. Freigabe: nur Originale mit scan_status 'clean'; 'pending' wartet ohne Versuch, 'infected' und
   'error' sperren (``blocked``).
3. In der Sandbox (documents/sandbox.py: eigener Prozess, Prozessgruppe, RLIMITs, leere Umgebung,
   leerer Arbeitsordner): ffprobe → Entscheid original/remux/transcode/none → Kopie, Standbild,
   Hover-Vorschau. Ein Fehler beim Umwandeln kostet nie das Original.
4. Ergebnis nur speichern, wenn die Lease noch diesem Worker gehört.

Daneben: bereinigte Fassungen ohne Telemetriespuren auf Anforderung (clean_*) und deren Verfall
(14 Tage nach dem letzten Abruf, Gesamtgrenze je Mandant). Protokolliert werden nur IDs, Zustände
und Fehlercodes - nie Dateinamen oder Metadaten.
"""

from __future__ import annotations

import io
import json
import logging
import os
import shutil
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.objstore_client import ObjectNotFound, StorageError
from app.core.storage import MAIN, get_object_store, storage_work_dir
from app.services.stored_file_location import namespace_for_stored_file
from app.core.tenant_scope import bind_tenant_scope
from app.models import StoredFile, Tenant
from app.models.video_entities import VideoAsset
from app.services import video_service
from app.services.documents import sandbox
from app.services.upload_lock import UploadLockBusy
from app.services.upload_pipeline import UploadRejected, ingest_file_from_path, sha256_of_file

_logger = logging.getLogger("hocx.media_worker")

MAX_ATTEMPTS = 3
SCAN_PENDING_DELAY = timedelta(minutes=10)
BACKOFF_BASE_SECONDS = 60
MAX_TRANSCODE_SECONDS = 30 * 60  # Entscheid 2026-11-29: bis 30 min umrechnen, länger nur Download
PREVIEW_SECONDS = 3
POSTER_MAX_EDGE = 1280
THUMB_MAX_EDGE = 480
PLAYBACK_MAX_EDGE = 1920
PROBE_LIMITS = sandbox.Limits(timeout_seconds=60, memory_bytes=1024**3, file_size_bytes=16 * 1024**2)
STILL_LIMITS = sandbox.Limits(timeout_seconds=120, memory_bytes=4 * 1024**3, file_size_bytes=64 * 1024**2, cpu_seconds=245)
# RLIMIT_AS begrenzt den Adressraum, nicht den Speicher: Thread-Stacks und malloc-Arenen reservieren
# viel mehr, als belegt wird (WP0: 4K-Transcode belegt ~0.8 GB, scheiterte aber mit 1.5 GiB Adressraum).
# Den echten Speicher begrenzt mem_limit des Containers; MALLOC_ARENA_MAX hält die Reservierung klein.
_FFMPEG_MEMORY = 4 * 1024**3
_OUTPUT_LIMIT = 1200 * 1024**2
STDOUT_LIMIT = 2 * 1024**2

_MP4_BRANDS = {"isom", "iso2", "iso3", "iso4", "iso5", "iso6", "mp41", "mp42", "avc1", "M4V ", "M4VH", "M4VP", "mmp4", "MSNV"}
_H264_PROFILES = {"baseline", "constrained baseline", "main", "high"}
_HDR_TRANSFERS = {"smpte2084", "arib-std-b67"}
_COMMON_ARGS = ["-nostdin", "-hide_banner", "-loglevel", "error", "-protocol_whitelist", "file", "-threads", "2"]
# Demuxer erzwingen (Review 1.10): Galerie-Videos und Live-Clips sind nach Signatur MP4/MOV; eine
# präparierte Datei darf keinen anderen Demuxer (hls, concat, image2 …) auslösen
INPUT_FORMAT_ARGS = ["-f", "mov", "-format_whitelist", "mov,mp4,m4a,3gp,3g2,mj2"]


class LeaseLost(Exception):
    pass


@dataclass
class Probe:
    duration_ms: int | None
    format_name: str | None
    major_brand: str | None
    video_codec: str | None
    video_profile: str | None
    pix_fmt: str | None
    width: int | None
    height: int | None
    rotation: int
    frame_rate: float | None
    color_transfer: str | None
    audio_codec: str | None
    audio_profile: str | None
    has_audio: bool
    has_telemetry: bool
    creation_time: datetime | None


def _now() -> datetime:
    return datetime.now(UTC)


# ── ffprobe auswerten und entscheiden ────────────────────────────────────────────────────────


def _rate(value: str | None) -> float | None:
    if not value or value in ("0/0", "0"):
        return None
    try:
        if "/" in value:
            num, den = value.split("/", 1)
            return round(float(num) / float(den), 3) if float(den) else None
        return round(float(value), 3)
    except ValueError:
        return None


def parse_probe(raw: bytes) -> Probe:
    data = json.loads(raw.decode("utf-8", "replace") or "{}")
    streams = data.get("streams") if isinstance(data.get("streams"), list) else []
    fmt = data.get("format") if isinstance(data.get("format"), dict) else {}
    video = next((s for s in streams if s.get("codec_type") == "video" and not (s.get("disposition") or {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if video is None:
        raise ValueError("keine Videospur")
    telemetry = any(s.get("codec_type") in ("data", "subtitle") for s in streams)
    rotation = 0
    for side in video.get("side_data_list") or []:
        if isinstance(side, dict) and "rotation" in side:
            try:
                rotation = int(round(float(side["rotation"]))) % 360
            except (TypeError, ValueError):
                rotation = 0
    width, height = video.get("width"), video.get("height")
    if isinstance(width, int) and isinstance(height, int) and rotation in (90, 270):
        width, height = height, width
    duration = None
    for candidate in (fmt.get("duration"), video.get("duration")):
        try:
            if candidate is not None:
                duration = int(float(candidate) * 1000)
                break
        except (TypeError, ValueError):
            continue
    tags = fmt.get("tags") if isinstance(fmt.get("tags"), dict) else {}
    created = None
    raw_created = tags.get("creation_time")
    if isinstance(raw_created, str):
        try:
            created = datetime.fromisoformat(raw_created.replace("Z", "+00:00"))
            if created.tzinfo is None:
                created = created.replace(tzinfo=UTC)
        except ValueError:
            created = None
    return Probe(
        duration_ms=duration,
        format_name=fmt.get("format_name"),
        major_brand=tags.get("major_brand"),
        video_codec=video.get("codec_name"),
        video_profile=video.get("profile"),
        pix_fmt=video.get("pix_fmt"),
        width=width if isinstance(width, int) else None,
        height=height if isinstance(height, int) else None,
        rotation=rotation,
        frame_rate=_rate(video.get("avg_frame_rate")) or _rate(video.get("r_frame_rate")),
        color_transfer=video.get("color_transfer"),
        audio_codec=audio.get("codec_name") if audio else None,
        audio_profile=audio.get("profile") if audio else None,
        has_audio=audio is not None,
        has_telemetry=telemetry,
        creation_time=created,
    )


def browser_compatible_codecs(probe: Probe) -> bool:
    """H.264 8-Bit 4:2:0 (Baseline/Main/High), Ton fehlt oder AAC-LC/MP3, kein HDR."""
    if probe.video_codec != "h264" or probe.pix_fmt not in ("yuv420p", "yuvj420p"):
        return False
    if (probe.video_profile or "").lower() not in _H264_PROFILES:
        return False
    if probe.color_transfer in _HDR_TRANSFERS:
        return False
    if probe.has_audio and not (
        (probe.audio_codec == "aac" and (probe.audio_profile or "LC") == "LC") or probe.audio_codec == "mp3"
    ):
        return False
    return True


def is_mp4_container(probe: Probe, brand: str | None) -> bool:
    candidate = brand or probe.major_brand
    return candidate in _MP4_BRANDS


def decide(probe: Probe, *, brand: str | None, copies_allowed: bool) -> tuple[str, str | None]:
    """(playback_mode, error_code). original | remux | transcode | none."""
    compatible = browser_compatible_codecs(probe)
    if compatible and is_mp4_container(probe, brand):
        return "original", None
    if compatible:
        # Gleiche Codecs im MOV/3GP: in Sekunden als MP4 neu verpackt; ohne Kopien läuft das
        # Original in den meisten Browsern trotzdem (H.264 in QuickTime)
        return ("remux", None) if copies_allowed else ("original", None)
    if not copies_allowed:
        return "none", "copies_disabled"
    if probe.duration_ms is not None and probe.duration_ms > MAX_TRANSCODE_SECONDS * 1000:
        return "none", "too_long"
    return "transcode", None


def transcode_timeout_seconds(duration_ms: int | None) -> float:
    """4x Dauer (WP0: 4K-HEVC 2.6x Echtzeit bei 1.5 CPU), mindestens 10 min, höchstens 150 min."""
    seconds = (duration_ms or 0) / 1000
    return min(max(4 * seconds, 600), 150 * 60)


def _edge_size(max_edge: int) -> tuple[str, str]:
    return f"'if(gte(iw,ih),min({max_edge},iw),-2)'", f"'if(gte(iw,ih),-2,min({max_edge},ih))'"


def _edge_scale(max_edge: int) -> str:
    width, height = _edge_size(max_edge)
    return f"scale={width}:{height}"


def _video_filter(probe: Probe, max_edge: int, *, extra: str | None = None) -> str:
    chain = []
    if extra:
        chain.append(extra)
    if probe.color_transfer in _HDR_TRANSFERS:
        # HDR (iPhone HLG/PQ) → SDR. Der erste zscale verkleinert schon auf die Zielgrösse: die
        # Umrechnung rechnet mit 32-Bit-Gleitkomma je Kanal (gbrpf32le) und belegte auf vollen 4K-Bildern
        # bis ~1.3 GB (1.15, Systemstatus «media-worker almost out of memory»), verkleinert ~1.0 GB;
        # das Ergebnis ist praktisch gleich (SSIM 0.99 gegenüber erst umrechnen, dann verkleinern).
        width, height = _edge_size(max_edge)
        chain.append(
            f"zscale=w={width}:h={height}:t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=tonemap=hable:desat=0,"
            "zscale=t=bt709:m=bt709:r=tv"
        )
    chain.append(_edge_scale(max_edge))
    chain.append("format=yuv420p")
    return ",".join(chain)


def ffprobe_args(name: str) -> list[str]:
    return [
        "ffprobe", "-v", "error", "-hide_banner", "-protocol_whitelist", "file", "-probesize", "50M", "-analyzeduration", "20M",
        *INPUT_FORMAT_ARGS, "-show_format", "-show_streams", "-of", "json", name,
    ]


def transcode_args(name: str, out: str, probe: Probe) -> list[str]:
    return [
        "ffmpeg", *_COMMON_ARGS, *INPUT_FORMAT_ARGS, "-i", name, "-map", "0:v:0", "-map", "0:a:0?", "-dn", "-sn", "-map_metadata", "-1",
        "-map_chapters", "-1", "-vf", _video_filter(probe, PLAYBACK_MAX_EDGE), "-fpsmax", "60",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "23", "-profile:v", "high", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-ac", "2", "-movflags", "+faststart", "-f", "mp4", "-y", out,
    ]


def remux_args(name: str, out: str, *, all_streams: bool = False) -> list[str]:
    """MP4 ohne Daten-/Untertitelspuren und ohne Metadaten, ohne neu zu kodieren. all_streams: alle
    Video-/Tonspuren behalten (bereinigte Fassung des Originals)."""
    mapping = ["-map", "0:v", "-map", "0:a?"] if all_streams else ["-map", "0:v:0", "-map", "0:a:0?"]
    return [
        "ffmpeg", *_COMMON_ARGS, *INPUT_FORMAT_ARGS, "-i", name, *mapping, "-dn", "-sn", "-map_metadata", "-1", "-map_chapters", "-1",
        "-c", "copy", "-movflags", "+faststart", "-f", "mp4", "-y", out,
    ]


def seek_seconds(duration_ms: int | None) -> float:
    if not duration_ms:
        return 0.0
    return round(min(duration_ms / 1000 * 0.1, 3.0), 3)


def poster_args(name: str, out: str, probe: Probe) -> list[str]:
    return [
        "ffmpeg", *_COMMON_ARGS, "-ss", str(seek_seconds(probe.duration_ms)), *INPUT_FORMAT_ARGS, "-i", name, "-frames:v", "1", "-an", "-dn", "-sn",
        "-map_metadata", "-1", "-vf", _video_filter(probe, POSTER_MAX_EDGE).replace(",format=yuv420p", "") + ",thumbnail=24",
        "-q:v", "3", "-y", out,
    ]


def preview_args(name: str, out: str, probe: Probe) -> list[str]:
    return [
        "ffmpeg", *_COMMON_ARGS, "-ss", str(seek_seconds(probe.duration_ms)), "-t", str(PREVIEW_SECONDS), *INPUT_FORMAT_ARGS, "-i", name,
        "-map", "0:v:0", "-an", "-dn", "-sn", "-map_metadata", "-1", "-map_chapters", "-1",
        "-vf", _video_filter(probe, THUMB_MAX_EDGE, extra="fps=24"), "-c:v", "libx264", "-preset", "veryfast", "-crf", "30",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-f", "mp4", "-y", out,
    ]


def _run(args: list[str], work_dir: Path, limits: sandbox.Limits) -> bytes:
    env = sandbox.minimal_env(work_dir, {"MALLOC_ARENA_MAX": "2"})
    result = sandbox.run(args, work_dir=work_dir, limits=limits, env=env, capture=sandbox.CaptureLimits(stdout_bytes=STDOUT_LIMIT), confine=True)
    return result.stdout or b""


# ── Warteschlange ────────────────────────────────────────────────────────────────────────────


def claim_next(db: Session, owner: str) -> int | None:
    """Nächstes fälliges Video; Mandanten, die am längsten nicht bedient wurden, zuerst."""
    row = db.execute(
        text(
            """
            UPDATE video_asset SET
                state = 'processing', lease_owner = :owner,
                lease_expires_at = NOW() + make_interval(secs => :lease),
                attempts = attempts + 1, updated_at = NOW()
            WHERE id = (
                SELECT va.id FROM video_asset va
                WHERE (va.state = 'pending' AND va.next_attempt_at <= NOW())
                   OR (va.state = 'processing' AND va.lease_expires_at < NOW())
                ORDER BY (
                    SELECT max(other.processed_at) FROM video_asset other WHERE other.tenant_id = va.tenant_id
                ) ASC NULLS FIRST, va.next_attempt_at, va.id
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            )
            RETURNING id
            """
        ),
        {"owner": owner, "lease": settings.media_job_lease_seconds},
    ).first()
    db.commit()
    return row[0] if row else None


def renew_lease(db: Session, asset_id: int, owner: str) -> bool:
    result = db.execute(
        text(
            "UPDATE video_asset SET lease_expires_at = NOW() + make_interval(secs => :lease), updated_at = NOW() "
            "WHERE id = :id AND lease_owner = :owner AND state = 'processing'"
        ),
        {"id": asset_id, "owner": owner, "lease": settings.media_job_lease_seconds},
    )
    db.commit()
    return result.rowcount == 1


def _lock_owned(db: Session, asset_id: int, owner: str) -> VideoAsset:
    asset = db.scalar(
        select(VideoAsset).where(VideoAsset.id == asset_id).with_for_update().execution_options(populate_existing=True)
    )
    if asset is None or asset.state != "processing" or asset.lease_owner != owner:
        raise LeaseLost(f"Video {asset_id} gehört nicht mehr diesem Worker")
    return asset


@dataclass
class Outcome:
    state: str
    error: str | None = None


def _finish(db: Session, asset_id: int, owner: str, *, state: str, error_code: str | None, delay: timedelta | None = None) -> Outcome:
    asset = _lock_owned(db, asset_id, owner)
    asset.state = state
    asset.error_code = error_code
    asset.lease_owner = None
    asset.lease_expires_at = None
    asset.updated_at = _now()
    if delay is not None:
        asset.next_attempt_at = _now() + delay
    if state in ("ready", "failed", "blocked"):
        asset.processed_at = _now()
    db.commit()
    return Outcome(state, error_code)


def process(db: Session, asset_id: int, owner: str) -> Outcome:
    asset = db.get(VideoAsset, asset_id)
    if asset is None:
        return Outcome("gone")
    bind_tenant_scope(db, asset.tenant_id)
    stored_file = db.execute(
        select(StoredFile).where(StoredFile.id == asset.stored_file_id).execution_options(include_trashed=True)
    ).scalar_one_or_none()
    if stored_file is None:
        return Outcome("gone")
    if stored_file.scan_status == "pending":
        # Warten ohne Versuch zu zählen
        locked = _lock_owned(db, asset_id, owner)
        locked.attempts = max(locked.attempts - 1, 0)
        db.flush()
        return _finish(db, asset_id, owner, state="pending", error_code=None, delay=SCAN_PENDING_DELAY)
    if stored_file.scan_status != "clean":
        return _finish(db, asset_id, owner, state="blocked", error_code="scan")
    if asset.attempts > MAX_ATTEMPTS:
        return _finish(db, asset_id, owner, state="failed", error_code=asset.error_code or "attempts")
    storage_path, tenant_id, file_id = stored_file.storage_path, stored_file.tenant_id, stored_file.id
    # Abgabebox-Videos (1.10) liegen im Namespace der Abgabebox, Kopien immer im Haupt-Namespace
    namespace = namespace_for_stored_file(db, file_id)
    original_name = stored_file.original_name
    copies_allowed = asset.copies_allowed and bool(db.scalar(select(Tenant.video_playback_copies).where(Tenant.id == tenant_id)))
    db.commit()  # keine Transaktion über Download und ffmpeg halten

    work_dir = storage_work_dir("media", uuid.uuid4().hex)
    try:
        try:
            with get_object_store().local_copy(namespace, storage_path, work_dir=work_dir, suffix=".video") as source:
                input_path = work_dir / "input.video"
                os.replace(source, input_path)
        except ObjectNotFound:
            return _finish(db, asset_id, owner, state="failed", error_code="storage")
        except StorageError:
            return _retry(db, asset_id, owner, "storage")
        try:
            probe = parse_probe(_run(ffprobe_args(input_path.name), work_dir, PROBE_LIMITS))
        except (sandbox.SandboxError, ValueError):
            _logger.info("Video %s: nicht lesbar", file_id)
            return _finish(db, asset_id, owner, state="failed", error_code="unreadable")

        brand = _brand(input_path)
        mode, decision_error = decide(probe, brand=brand, copies_allowed=copies_allowed)
        _store_probe(db, asset_id, owner, file_id, probe, mode)

        poster_ok = _make_stills(input_path, work_dir, probe, file_id)
        playback_file_id: int | None = None
        error_code = decision_error
        state = "ready"
        if mode in ("remux", "transcode"):
            out = work_dir / "playback.mp4"
            try:
                if mode == "remux":
                    _run(remux_args(input_path.name, out.name), work_dir, _limits(600))
                else:
                    _run(transcode_args(input_path.name, out.name, probe), work_dir, _limits(transcode_timeout_seconds(probe.duration_ms)))
                playback_file_id = _store_companion(db, tenant_id, out, original_name, "playback")
            except sandbox.SandboxTimeout:
                error_code = "timeout"
            except sandbox.SandboxError:
                error_code = "unreadable"
            except UploadRejected:
                error_code = "quota"
                db.rollback()
            except UploadLockBusy:
                db.rollback()
                return _retry(db, asset_id, owner, "storage")
            if playback_file_id is None:
                if mode == "remux":
                    mode = "original"  # gleiche Codecs: das Original läuft meist trotzdem
                else:
                    mode, state = "none", "failed"
        preview_file_id = None
        if copies_allowed and poster_ok is not None:
            preview = work_dir / "preview.mp4"
            try:
                _run(preview_args(input_path.name, preview.name, probe), work_dir, _limits(180))
                preview_file_id = _store_companion(db, tenant_id, preview, original_name, "preview")
            except (sandbox.SandboxError, UploadRejected, UploadLockBusy):
                db.rollback()
                preview_file_id = None
        asset = _lock_owned(db, asset_id, owner)
        if (playback_file_id is not None or preview_file_id is not None) and not (
            asset.copies_allowed and db.scalar(select(Tenant.video_playback_copies).where(Tenant.id == tenant_id))
        ):
            # Während der Verarbeitung ausgeschaltet (und vorhandene Kopien gelöscht): die eben
            # erzeugten nicht mehr anhängen, sonst belegten sie das Kontingent unbemerkt weiter
            playback_file_id, preview_file_id, mode, error_code = _discard_new_companions(
                db, [playback_file_id, preview_file_id], mode, error_code
            )
        asset.playback_mode = mode
        asset.playback_stored_file_id = playback_file_id
        asset.preview_stored_file_id = preview_file_id
        asset.poster_state = "ready" if poster_ok else "failed"
        db.flush()
        if poster_ok:
            locked_file = db.get(StoredFile, file_id)
            if locked_file is not None:
                locked_file.thumbnail_path = f"{file_id}.jpg"
        return _finish(db, asset_id, owner, state=state, error_code=error_code)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _discard_new_companions(db: Session, file_ids: list[int | None], mode: str, error_code: str | None):
    from app.services.file_eraser import FileEraser

    eraser = FileEraser()
    for file_id in file_ids:
        companion = db.get(StoredFile, file_id) if file_id is not None else None
        if companion is not None:
            eraser.erase(db, companion, namespace=MAIN)
    db.flush()  # Begleitdateien haben kein eigenes Vorschaubild: after_commit ist nicht nötig
    if mode == "remux":
        return None, None, "original", error_code
    if mode == "transcode":
        return None, None, "none", "copies_disabled"
    return None, None, mode, error_code


def _limits(timeout: float) -> sandbox.Limits:
    # -threads 2: bis zu doppelt so viel CPU-Zeit wie Wanduhr
    return sandbox.Limits(timeout_seconds=timeout, memory_bytes=_FFMPEG_MEMORY, file_size_bytes=_OUTPUT_LIMIT, cpu_seconds=int(timeout * 2) + 5)


def _retry(db: Session, asset_id: int, owner: str, code: str) -> Outcome:
    asset = _lock_owned(db, asset_id, owner)
    if asset.attempts >= MAX_ATTEMPTS:
        return _finish(db, asset_id, owner, state="failed", error_code=code)
    delay = timedelta(seconds=BACKOFF_BASE_SECONDS * 2 ** max(asset.attempts - 1, 0))
    return _finish(db, asset_id, owner, state="pending", error_code=code, delay=delay)


def _brand(path: Path) -> str | None:
    with path.open("rb") as handle:
        head = handle.read(12)
    return head[8:12].decode("latin-1") if head[4:8] == b"ftyp" else None


def _store_probe(db: Session, asset_id: int, owner: str, file_id: int, probe: Probe, mode: str) -> None:
    from app.services import image_metadata_service, photo_event_link_service

    asset = _lock_owned(db, asset_id, owner)
    asset.duration_ms = asset.duration_ms or probe.duration_ms
    asset.container = (probe.format_name or "")[:60] or None
    asset.video_codec, asset.video_profile, asset.pix_fmt = probe.video_codec, probe.video_profile, probe.pix_fmt
    asset.audio_codec, asset.has_audio = probe.audio_codec, probe.has_audio
    asset.frame_rate = probe.frame_rate
    asset.rotation = asset.rotation if asset.rotation is not None else probe.rotation
    asset.has_telemetry = asset.has_telemetry or probe.has_telemetry
    asset.playback_mode = mode
    stored_file = db.get(StoredFile, file_id)
    date_changed = False
    if stored_file is not None:
        if stored_file.width is None and probe.width:
            stored_file.width, stored_file.height = probe.width, probe.height
        if stored_file.exif_taken_at is None and probe.creation_time is not None and probe.creation_time.year >= 1990:
            # Lücke füllen (z. B. ohne Apple-/QuickTime-Datum): UTC → Zürich, floating wie beim Upload
            from zoneinfo import ZoneInfo

            local = probe.creation_time.astimezone(ZoneInfo("Europe/Zurich"))
            if local.replace(tzinfo=None) <= datetime.now() + timedelta(days=2):
                offset = local.utcoffset() or timedelta()
                minutes = int(offset.total_seconds() // 60)
                image_metadata_service.merge_missing_metadata(
                    stored_file,
                    image_metadata_service.ImageMetadata(
                        taken_at=local.replace(tzinfo=None), taken_offset=f"{'+' if minutes >= 0 else '-'}{abs(minutes) // 60:02d}:{abs(minutes) % 60:02d}"
                    ),
                    source="server",
                )
                date_changed = stored_file.exif_taken_at is not None
        if date_changed:
            photo_event_link_service.resync_photo_after_date_change(db, stored_file)
    db.commit()
    if date_changed:
        _logger.info("Video %s: Aufnahmedatum aus ffprobe ergänzt", file_id)


def _make_stills(input_path: Path, work_dir: Path, probe: Probe, file_id: int) -> bool | None:
    """Standbild (bis 1280 px) und Vorschaubild (480 px) in den Cache; None bei Fehler."""
    from PIL import Image

    poster = work_dir / "poster.jpg"
    try:
        _run(poster_args(input_path.name, poster.name, probe), work_dir, STILL_LIMITS)
    except sandbox.SandboxError:
        return None
    if not poster.is_file() or poster.stat().st_size == 0:
        return None
    try:
        with Image.open(poster) as image:
            if image.width * image.height > 4096 * 4096:  # Grösse vor dem Dekodieren prüfen
                return None
            image.load()
            thumb = image.convert("RGB")
            thumb.thumbnail((THUMB_MAX_EDGE, THUMB_MAX_EDGE))
            buffer = io.BytesIO()
            thumb.save(buffer, format="JPEG", quality=78)
    except Exception:  # noqa: BLE001 - kaputtes Standbild: Video bleibt ohne Vorschau
        return None
    poster_target = video_service.still_path(file_id, "poster")
    thumb_target = video_service.still_path(file_id, "thumbnail")
    poster_target.parent.mkdir(parents=True, exist_ok=True)
    tmp_poster = poster_target.with_name(f".{poster_target.name}.part")
    shutil.copyfile(poster, tmp_poster)
    os.replace(tmp_poster, poster_target)
    tmp_thumb = thumb_target.with_name(f".{thumb_target.name}.part")
    tmp_thumb.write_bytes(buffer.getvalue())
    os.replace(tmp_thumb, thumb_target)
    return True


def _store_companion(db: Session, tenant_id: int, path: Path, original_name: str, kind: str) -> int:
    """Abspielkopie bzw. Vorschau als eigene stored_file (zählt zum Kontingent, ohne Herkunft)."""
    if not path.is_file() or path.stat().st_size == 0:
        raise sandbox.SandboxError("leere Ausgabe")
    stem = PurePosixPath(original_name or "video").stem[:80] or "video"
    from app.services.upload_lock import BACKGROUND_TIMEOUT_SECONDS, acquire_upload_lock_sync

    # Gleiche Sperre wie Uploads: Kontingent und Ablage zusammen
    acquire_upload_lock_sync(db, tenant_id, timeout_seconds=BACKGROUND_TIMEOUT_SECONDS)
    stored = ingest_file_from_path(
        db,
        tenant_id=tenant_id,
        path=path,
        mime="video/mp4",
        checksum=sha256_of_file(path),
        original_filename=f"{stem}-{kind}.mp4",
        # Aus dem geprüften Original erzeugt
        scan_status="clean",
        max_bytes=_OUTPUT_LIMIT,
        storage_subdir_parts=(f"tenant-{tenant_id}", "gallery", "video"),
        created_by=None,
    )
    db.commit()
    return stored.id


# ── Bereinigte Fassungen (Telemetrie) ────────────────────────────────────────────────────────


def claim_clean(db: Session) -> int | None:
    row = db.execute(
        text(
            """
            UPDATE video_asset SET clean_state = 'processing', clean_attempts = clean_attempts + 1,
                clean_lease_expires_at = NOW() + make_interval(secs => :lease), updated_at = NOW()
            WHERE id = (
                SELECT id FROM video_asset
                WHERE (clean_state = 'requested'
                   OR (clean_state = 'processing' AND clean_lease_expires_at < NOW()))
                  AND clean_attempts < :max_attempts
                ORDER BY clean_requested_at NULLS LAST, id
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            )
            RETURNING id
            """
        ),
        {"lease": settings.media_job_lease_seconds, "max_attempts": MAX_ATTEMPTS},
    ).first()
    # Abgestürzte Läufe (z. B. OOM) ohne Versuche übrig: endgültig gescheitert statt Endlosschleife
    db.execute(text(
        "UPDATE video_asset SET clean_state = 'failed', updated_at = NOW() WHERE clean_state IN ('requested', 'processing') "
        "AND clean_attempts >= :max_attempts AND (clean_state = 'requested' OR clean_lease_expires_at < NOW())"
    ), {"max_attempts": MAX_ATTEMPTS})
    db.commit()
    return row[0] if row else None


def process_clean(db: Session, asset_id: int) -> str:
    asset = db.get(VideoAsset, asset_id)
    if asset is None:
        return "gone"
    bind_tenant_scope(db, asset.tenant_id)
    stored_file = db.get(StoredFile, asset.stored_file_id)
    if stored_file is None or stored_file.scan_status != "clean":
        asset.clean_state = "failed"
        db.commit()
        return "failed"
    storage_path, tenant_id, file_id = stored_file.storage_path, asset.tenant_id, stored_file.id
    namespace = namespace_for_stored_file(db, file_id)
    db.commit()
    work_dir = storage_work_dir("media", uuid.uuid4().hex)
    try:
        with get_object_store().local_copy(namespace, storage_path, work_dir=work_dir, suffix=".video") as source:
            input_path = work_dir / "input.video"
            os.replace(source, input_path)
        out = work_dir / "clean.mp4"
        _run(remux_args(input_path.name, out.name, all_streams=True), work_dir, _limits(900))
        size = out.stat().st_size
        _evict_for(db, tenant_id, size)
        target = video_service.clean_cache_path(file_id)
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_name(f".{target.name}.part")
        shutil.move(str(out), tmp)
        os.replace(tmp, target)
        asset = db.get(VideoAsset, asset_id)
        if asset is None:
            target.unlink(missing_ok=True)
            return "gone"
        asset.clean_state = "ready"
        asset.clean_size_bytes = size
        asset.clean_last_access_at = asset.clean_last_access_at or _now()
        asset.clean_lease_expires_at = None
        db.commit()
        return "ready"
    except (sandbox.SandboxError, StorageError, OSError):
        db.rollback()
        asset = db.get(VideoAsset, asset_id)
        if asset is not None:
            asset.clean_state = "failed" if asset.clean_attempts >= MAX_ATTEMPTS else "requested"
            asset.clean_lease_expires_at = None
            db.commit()
        return "failed"
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _evict_for(db: Session, tenant_id: int, incoming: int) -> None:
    """Gesamtgrenze je Mandant: am längsten nicht abgerufene bereinigte Fassungen zuerst löschen."""
    limit = settings.video_clean_cache_max_bytes_per_tenant
    rows = db.execute(
        select(VideoAsset.id, VideoAsset.stored_file_id, VideoAsset.clean_size_bytes)
        .where(VideoAsset.tenant_id == tenant_id, VideoAsset.clean_state == "ready")
        .order_by(VideoAsset.clean_last_access_at.asc().nulls_first())
    ).all()
    total = sum(int(row.clean_size_bytes or 0) for row in rows) + incoming
    for row in rows:
        if total <= limit:
            break
        _drop_clean(db, row.id, row.stored_file_id)
        total -= int(row.clean_size_bytes or 0)
    db.commit()


def _drop_clean(db: Session, asset_id: int, stored_file_id: int) -> None:
    video_service.clean_cache_path(stored_file_id).unlink(missing_ok=True)
    db.execute(
        text("UPDATE video_asset SET clean_state = 'none', clean_size_bytes = NULL, updated_at = NOW() WHERE id = :id"),
        {"id": asset_id},
    )


def expire_clean_cache(db: Session) -> int:
    """Bereinigte Fassungen 14 Tage (VIDEO_CLEAN_CACHE_DAYS) nach dem letzten Abruf löschen."""
    cutoff = _now() - timedelta(days=settings.video_clean_cache_days)
    rows = db.execute(
        select(VideoAsset.id, VideoAsset.stored_file_id).where(
            VideoAsset.clean_state == "ready",
            (VideoAsset.clean_last_access_at.is_(None)) | (VideoAsset.clean_last_access_at < cutoff),
        )
    ).all()
    for row in rows:
        _drop_clean(db, row.id, row.stored_file_id)
    db.commit()
    return len(rows)


def queue_stats(db: Session) -> tuple[int, datetime | None, int]:
    """(wartend, ältester Auftrag, in 24 h gescheitert) für die Systemprüfung video_queue."""
    queued, oldest = db.execute(
        text("SELECT count(*), min(created_at) FROM video_asset WHERE state IN ('pending', 'processing')")
    ).one()
    failed = db.scalar(
        text("SELECT count(*) FROM video_asset WHERE state = 'failed' AND processed_at >= NOW() - interval '24 hours'")
    ) or 0
    return int(queued or 0), oldest, int(failed)


# ── Live-Photo-Clips (1.10, Migration 0400, services/live_clip_service.py) ─────────────────

LIVE_CLIP_LIMITS = sandbox.Limits(timeout_seconds=90, memory_bytes=_FFMPEG_MEMORY, file_size_bytes=64 * 1024**2, cpu_seconds=185)


def claim_live_clip(db: Session, owner: str, mode: str) -> int | None:
    """Nächster fälliger Clip-Auftrag einer Art (transcode = neue Uploads, sanitize = Bestand)."""
    row = db.execute(
        text(
            """
            UPDATE live_clip_job SET
                state = 'processing', lease_owner = :owner,
                lease_expires_at = NOW() + make_interval(secs => :lease),
                attempts = attempts + 1, updated_at = NOW()
            WHERE id = (
                SELECT id FROM live_clip_job
                WHERE mode = :mode
                  AND ((state = 'pending' AND next_attempt_at <= NOW())
                    OR (state = 'processing' AND lease_expires_at < NOW()))
                ORDER BY next_attempt_at, id
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            )
            RETURNING id
            """
        ),
        {"owner": owner, "lease": settings.media_job_lease_seconds, "mode": mode},
    ).first()
    db.commit()
    return row[0] if row else None


def process_live_clip(db: Session, job_id: int, owner: str) -> str:
    """Clip umwandeln (transcode) bzw. ohne Metadaten neu verpacken (sanitize), Ergebnis an das Bild
    hängen, alten Clip löschen. Gibt den Ausgang zurück: done | dropped | retry | failed | gone."""
    from app.models.entities import GalleryImage
    from app.models.video_entities import LiveClipJob
    from app.services.apple_media import live_clip_sanitize_args, live_clip_transcode_args

    job = db.get(LiveClipJob, job_id)
    if job is None or job.lease_owner != owner:
        return "gone"
    bind_tenant_scope(db, job.tenant_id)
    image = db.get(GalleryImage, job.gallery_image_id)
    source = db.execute(
        select(StoredFile).where(StoredFile.id == job.source_stored_file_id).execution_options(include_trashed=True)
    ).scalar_one_or_none()
    if image is None or source is None or image.live_video_stored_file_id != source.id:
        # Bild gelöscht oder Clip inzwischen ersetzt: Auftrag erledigt
        db.delete(job)
        db.commit()
        return "gone"
    if source.scan_status == "pending":
        job.state, job.lease_owner, job.lease_expires_at = "pending", None, None
        job.attempts = max(job.attempts - 1, 0)
        job.next_attempt_at = _now() + SCAN_PENDING_DELAY
        db.commit()
        return "retry"
    mode, tenant_id, attempts = job.mode, job.tenant_id, job.attempts
    storage_path, original_name, deleted_at, deleted_by = source.storage_path, source.original_name, source.deleted_at, source.deleted_by
    scan_status = source.scan_status
    db.commit()
    if scan_status != "clean":
        return _live_clip_give_up(db, job_id, mode, "scan", owner)

    work_dir = storage_work_dir("media", uuid.uuid4().hex)
    try:
        try:
            with get_object_store().local_copy(MAIN, storage_path, work_dir=work_dir, suffix=".video") as local:
                os.replace(local, work_dir / "input.video")
        except ObjectNotFound:
            return _live_clip_give_up(db, job_id, mode, "storage", owner)
        except StorageError:
            return _live_clip_retry(db, job_id, attempts, "storage", count=False)
        out = work_dir / "clip.mp4"
        builders = [live_clip_transcode_args] if mode == "transcode" else [live_clip_sanitize_args, live_clip_transcode_args]
        produced = False
        for build in builders:
            out.unlink(missing_ok=True)
            try:
                _run(build("input.video", out.name), work_dir, LIVE_CLIP_LIMITS)
            except sandbox.SandboxError:
                continue
            if out.is_file() and out.stat().st_size > 0:
                produced = True
                break
        if not produced:
            if attempts >= MAX_ATTEMPTS:
                return _live_clip_give_up(db, job_id, mode, "unreadable", owner)
            return _live_clip_retry(db, job_id, attempts, "unreadable")
        from app.services.upload_lock import BACKGROUND_TIMEOUT_SECONDS, acquire_upload_lock_sync

        try:
            acquire_upload_lock_sync(db, tenant_id, timeout_seconds=BACKGROUND_TIMEOUT_SECONDS)
            stored = ingest_file_from_path(
                db, tenant_id=tenant_id, path=out, mime="video/mp4", checksum=sha256_of_file(out),
                original_filename=str(PurePosixPath(original_name or "live").with_suffix(".mp4")),
                scan_status="clean",  # aus dem geprüften Clip erzeugt
                max_bytes=64 * 1024**2, storage_subdir_parts=(f"tenant-{tenant_id}", "gallery"), created_by=None,
                # Ersetzt den gleich gelöschten Clip; das Kontingent prüft schon der Upload
                count_quota=False,
            )
        except UploadLockBusy:
            db.rollback()
            return _live_clip_retry(db, job_id, attempts, "storage", count=False)
        stored.deleted_at, stored.deleted_by = deleted_at, deleted_by  # Papierkorb wie das Bild
        return _live_clip_swap(db, job_id, owner, stored.id)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _live_clip_swap(db: Session, job_id: int, owner: str, new_id: int) -> str:
    from app.models.entities import GalleryImage
    from app.models.video_entities import LiveClipJob
    from app.services.file_eraser import FileEraser

    job = db.scalar(select(LiveClipJob).where(LiveClipJob.id == job_id).with_for_update())
    image = db.scalar(select(GalleryImage).where(GalleryImage.id == job.gallery_image_id).with_for_update()) if job is not None else None
    eraser = FileEraser()
    new_file = db.execute(select(StoredFile).where(StoredFile.id == new_id).execution_options(include_trashed=True)).scalar_one()
    if job is None or job.lease_owner != owner or image is None or image.live_video_stored_file_id != job.source_stored_file_id:
        # Inzwischen gelöscht, ersetzt oder von einem anderen Worker übernommen: Ergebnis verwerfen
        eraser.erase(db, new_file, namespace=MAIN)
        db.commit()
        return "gone"
    old = db.execute(
        select(StoredFile).where(StoredFile.id == job.source_stored_file_id).execution_options(include_trashed=True)
    ).scalar_one_or_none()
    image.live_video_stored_file_id = new_id
    db.delete(job)
    db.flush()
    if old is not None:
        eraser.erase(db, old, namespace=MAIN)
    db.commit()
    eraser.after_commit(db)
    return "done"


def _live_clip_retry(db: Session, job_id: int, attempts: int, code: str, *, count: bool = True) -> str:
    """count=False: vorübergehend (Upload-Lock belegt, Speicher nicht erreichbar) - zählt nicht als
    Versuch, damit ein Clip deswegen nie verloren geht (Review 1.10 L1)."""
    from app.models.video_entities import LiveClipJob

    if count and attempts >= MAX_ATTEMPTS:
        return _live_clip_give_up(db, job_id, None, code)
    job = db.get(LiveClipJob, job_id)
    if job is None:
        return "gone"
    if not count:
        job.attempts = max(job.attempts - 1, 0)
    job.state, job.error_code, job.lease_owner, job.lease_expires_at = "pending", code, None, None
    job.next_attempt_at = _now() + timedelta(seconds=BACKOFF_BASE_SECONDS * 2 ** max(attempts - 1, 0))
    job.updated_at = _now()
    db.commit()
    return "retry"


def _live_clip_give_up(db: Session, job_id: int, mode: str | None, code: str, owner: str | None = None) -> str:
    """Endgültig gescheitert. Neuer Clip (transcode): wie bisher bei einem unlesbaren Clip bleibt das
    Bild ein normales Foto, der rohe Clip wird gelöscht. Bestand (sanitize): Clip bleibt, aber nur für
    Personen mit Standortrecht (Auftrag bleibt als failed stehen)."""
    from app.models.entities import GalleryImage
    from app.models.video_entities import LiveClipJob
    from app.services.file_eraser import FileEraser

    job = db.scalar(select(LiveClipJob).where(LiveClipJob.id == job_id).with_for_update())
    if job is None or (owner is not None and job.lease_owner != owner):
        # Inzwischen von einem anderen Worker übernommen (Lease abgelaufen): nichts löschen
        db.commit()
        return "gone"
    if (mode or job.mode) == "sanitize":
        job.state, job.error_code, job.lease_owner, job.lease_expires_at = "failed", code, None, None
        job.updated_at = _now()
        db.commit()
        _logger.info("Live-Clip-Auftrag %s: Bereinigung gescheitert (%s)", job_id, code)
        return "failed"
    image = db.scalar(select(GalleryImage).where(GalleryImage.id == job.gallery_image_id).with_for_update())
    source = db.execute(
        select(StoredFile).where(StoredFile.id == job.source_stored_file_id).execution_options(include_trashed=True)
    ).scalar_one_or_none()
    if image is not None and image.live_video_stored_file_id == job.source_stored_file_id:
        image.live_video_stored_file_id = None
    db.delete(job)
    db.flush()
    eraser = FileEraser()
    if source is not None:
        eraser.erase(db, source, namespace=MAIN)
    db.commit()
    eraser.after_commit(db)
    _logger.info("Live-Clip-Auftrag %s: nicht umwandelbar (%s), Bild bleibt ein Foto", job_id, code)
    return "dropped"


def live_clip_queue_length(db: Session) -> int:
    return int(db.scalar(text("SELECT count(*) FROM live_clip_job WHERE state IN ('pending', 'processing')")) or 0)
