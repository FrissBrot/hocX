"""Einmalige Nachprüfung bestehender Live-Photo-Paare (1.12, Migration 0670) im media-worker.

Bis 1.12 wurden Foto und Live-Clip nur über den Dateinamen gepaart (apple_media.pair_live_clips).
Ein gleichnamiges normales Video - zweites iPhone, Nummern-Überlauf IMG_9999 → IMG_0001, zwei Ordner
im selben Upload - wurde dabei als Live-Clip angehängt und auf höchstens 6 s ohne Ton umgewandelt.
Die Apple-Kennung, mit der 1.12 neue Uploads paart, ist im umgewandelten Clip nicht mehr vorhanden;
deshalb prüft dieser Job jedes beim Update vorhandene Paar einmal mit belegbaren Merkmalen:

- **Seitenverhältnis**: Clip (nach Drehung) und Foto (nach EXIF-Drehung, stored_file.width/height)
  weichen um mehr als den Faktor ``ASPECT_RATIO_LIMIT`` ab. Live-Clips sind 4:3/3:4 wie das Foto;
  ein normales Hochformat-Video ist 9:16 (Faktor 1.33 gegenüber 3:4). Ein zugeschnittenes Foto
  (4:5) liegt mit 1.07 darunter, ein quadratisches (1.33) darüber - deshalb nie allein entscheidend.
- **Dauer**: über ``DURATION_LIMIT_MS``. Live-Clips dauern 1.5-3 s; ein normales Video wurde beim
  Umwandeln auf 6 s gekürzt.
- **Bildähnlichkeit**: pHash eines Bildes aus der Clip-Mitte gegen den pHash des Fotos
  (gleiche Definition wie die Duplikaterkennung, upload_pipeline.perceptual_hash_of_image), Abstand
  mindestens ``PHASH_DISTANCE_LIMIT`` von 64 Bit. Zwei zufällige Bilder liegen bei etwa 32, ein
  Live-Clip und sein Foto deutlich darunter.

Gehandelt wird nur bei klarem Verdacht: mindestens zwei Merkmale (``MIN_FINDINGS``). Dann wird der
Clip vom Foto gelöst. Hat er einen eigenen Galerie-Eintrag, bleibt er als Video stehen; sonst (der
Normalfall: ein Live-Clip ist nie ein eigener Eintrag) wird er ein eigenes Galerie-Video im
Papierkorb der Organisation - ein Fehlalarm lässt sich wiederherstellen (normales Video), sonst
löscht der Papierkorb ihn nach der üblichen Frist. Das Foto bleibt unverändert. Wer das Paar richtig haben will,
lädt es neu hoch: seit 1.12 hängt der Upload den Clip an das vorhandene Foto (file_service).

ffprobe/ffmpeg laufen wie alle Clip-Arbeiten nur in der Sandbox des media-workers. Protokolliert
werden nur Zähler je Mandant (audit_log ``gallery.live_pair_check``), sobald ein Mandant fertig ist;
danach verschwinden seine Zeilen. ``dry_run`` (Tests, Auswertung) entscheidet, ändert aber nichts.
"""

from __future__ import annotations

import logging
import os
import shutil
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from PIL import Image
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.objstore_client import ObjectNotFound, StorageError
from app.core.storage import MAIN, get_object_store, storage_work_dir
from app.core.tenant_scope import bind_tenant_scope
from app.models import GalleryImage, StoredFile
from app.models.video_entities import LiveClipJob, LivePairCheck
from app.core.lock_ids import RESERVED_LOCK_IDS

_logger = logging.getLogger(__name__)

JOB_NAME = "live_pair_check"
# Nur ein media-worker schreibt die Zähler (Abschluss je Mandant); eindeutig, siehe background_loops.
REPORT_LOCK_ID = RESERVED_LOCK_IDS["live_pair_check_report"]

ASPECT_RATIO_LIMIT = 1.2
DURATION_LIMIT_MS = 4500
PHASH_DISTANCE_LIMIT = 26
MIN_FINDINGS = 2
# Clip wird gerade noch umgewandelt/bereinigt: später erneut, höchstens so oft
POSTPONE_DELAY = timedelta(minutes=10)
MAX_ATTEMPTS = 12
FRAME_EDGE = 256


@dataclass(frozen=True)
class Findings:
    aspect: bool | None
    duration: bool | None
    phash: bool | None

    @property
    def count(self) -> int:
        return sum(1 for value in (self.aspect, self.duration, self.phash) if value)

    @property
    def suspicious(self) -> bool:
        return self.count >= MIN_FINDINGS


def assess(
    *, photo_width: int | None, photo_height: int | None, clip_width: int | None, clip_height: int | None,
    duration_ms: int | None, phash_distance: int | None,
) -> Findings:
    """Merkmale eines Paars; None = nicht bestimmbar (zählt nicht)."""
    aspect = None
    if photo_width and photo_height and clip_width and clip_height:
        photo_ratio = photo_width / photo_height
        clip_ratio = clip_width / clip_height
        aspect = max(photo_ratio, clip_ratio) / min(photo_ratio, clip_ratio) > ASPECT_RATIO_LIMIT
    duration = duration_ms > DURATION_LIMIT_MS if duration_ms is not None else None
    phash = phash_distance >= PHASH_DISTANCE_LIMIT if phash_distance is not None else None
    return Findings(aspect=aspect, duration=duration, phash=phash)


def _now() -> datetime:
    return datetime.now(UTC)


def claim(db: Session, owner: str) -> int | None:
    row = db.execute(
        text(
            """
            UPDATE live_pair_check SET
                state = 'processing', lease_owner = :owner,
                lease_expires_at = NOW() + make_interval(secs => :lease),
                attempts = attempts + 1, updated_at = NOW()
            WHERE id = (
                SELECT id FROM live_pair_check
                WHERE attempts < :max_attempts
                  AND ((state = 'pending' AND next_attempt_at <= NOW())
                    OR (state = 'processing' AND lease_expires_at < NOW()))
                ORDER BY next_attempt_at, id
                LIMIT 1
                FOR UPDATE SKIP LOCKED
            )
            RETURNING id
            """
        ),
        {"owner": owner, "lease": settings.media_job_lease_seconds, "max_attempts": MAX_ATTEMPTS},
    ).first()
    db.commit()
    return row[0] if row else None


def _finish(db: Session, row: LivePairCheck, verdict: str) -> str:
    row.state, row.verdict, row.lease_owner, row.lease_expires_at, row.updated_at = "done", verdict, None, None, _now()
    db.commit()
    return verdict


def _measure(clip: StoredFile) -> tuple[int | None, int | None, int | None, Image.Image | None] | None:
    """(Breite, Höhe, Dauer ms, Mittelbild) des Clips aus der Sandbox; None, wenn er fehlt."""
    from app.services import media_processing_service as processing
    from app.services.documents import sandbox

    work_dir = storage_work_dir("media", uuid.uuid4().hex)
    try:
        try:
            with get_object_store().local_copy(MAIN, clip.storage_path, work_dir=work_dir, suffix=".video") as local:
                os.replace(local, work_dir / "input.video")
        except ObjectNotFound:
            return None
        try:
            probe = processing.parse_probe(processing._run(processing.ffprobe_args("input.video"), work_dir, processing.PROBE_LIMITS))
        except (sandbox.SandboxError, ValueError):
            return 0, 0, None, None  # unlesbar: keine Merkmale
        middle = round((probe.duration_ms or 0) / 2000, 3)
        frame = None
        try:
            processing._run(
                ["ffmpeg", *processing._COMMON_ARGS, "-ss", str(middle), *processing.INPUT_FORMAT_ARGS, "-i", "input.video",
                 "-frames:v", "1", "-an", "-dn", "-sn", "-map_metadata", "-1", "-vf", f"scale={FRAME_EDGE}:-2", "-y", "frame.png"],
                work_dir, processing.STILL_LIMITS,
            )
            with Image.open(work_dir / "frame.png") as still:
                still.load()
                frame = still.copy()
        except (sandbox.SandboxError, OSError, ValueError, Image.DecompressionBombError):
            frame = None
        return probe.width, probe.height, probe.duration_ms, frame
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _phash_distance(photo: StoredFile, frame: Image.Image | None) -> int | None:
    if frame is None or not photo.perceptual_hash:
        return None
    import imagehash

    from app.services.upload_pipeline import perceptual_hash_of_image

    try:
        return int(perceptual_hash_of_image(frame) - imagehash.hex_to_hash(photo.perceptual_hash))
    except (ValueError, TypeError):
        return None


def process(db: Session, row_id: int, owner: str, *, dry_run: bool = False) -> str:
    """Ein Paar prüfen. Ausgang: ok | detached | trashed | suspicious (dry_run) | skipped | gone |
    postponed | retry (Speicher nicht erreichbar)."""
    row = db.get(LivePairCheck, row_id)
    if row is None or row.lease_owner != owner:
        return "gone"
    bind_tenant_scope(db, row.tenant_id)
    image = db.get(GalleryImage, row.gallery_image_id)
    if image is None or image.live_video_stored_file_id is None:
        return _finish(db, row, "gone")
    clip_id = image.live_video_stored_file_id
    if db.scalar(select(LiveClipJob.id).where(LiveClipJob.source_stored_file_id == clip_id)) is not None:
        # Roh oder noch nicht bereinigt: erst nach dem Umwandeln prüfen
        if row.attempts >= MAX_ATTEMPTS:
            return _finish(db, row, "skipped")
        row.state, row.lease_owner, row.lease_expires_at, row.next_attempt_at = "pending", None, None, _now() + POSTPONE_DELAY
        db.commit()
        return "postponed"
    photo = db.execute(select(StoredFile).where(StoredFile.id == image.stored_file_id).execution_options(include_trashed=True)).scalar_one_or_none()
    clip = db.execute(select(StoredFile).where(StoredFile.id == clip_id).execution_options(include_trashed=True)).scalar_one_or_none()
    if photo is None or clip is None:
        return _finish(db, row, "gone")
    db.commit()  # keine Sperre während ffmpeg
    try:
        measured = _measure(clip)
    except StorageError:
        row = db.get(LivePairCheck, row_id)
        if row.attempts >= MAX_ATTEMPTS:
            return _finish(db, row, "skipped")
        row.state, row.lease_owner, row.lease_expires_at, row.next_attempt_at = "pending", None, None, _now() + POSTPONE_DELAY
        db.commit()
        return "retry"
    row = db.get(LivePairCheck, row_id)
    if measured is None:
        return _finish(db, row, "skipped")
    clip_width, clip_height, duration_ms, frame = measured
    findings = assess(
        photo_width=photo.width, photo_height=photo.height, clip_width=clip_width, clip_height=clip_height,
        duration_ms=duration_ms, phash_distance=_phash_distance(photo, frame),
    )
    if not findings.suspicious:
        return _finish(db, row, "ok")
    if dry_run:
        return _finish(db, row, "suspicious")
    verdict = _finish(db, row, _detach(db, image.id, clip_id, duration_ms))
    _logger.info("Live-Paar %s (Mandant %s): %s, Merkmale %s", image.id, row.tenant_id, verdict, findings)
    return verdict


def _detach(db: Session, gallery_image_id: int, clip_id: int, duration_ms: int | None) -> str:
    """Clip vom Foto lösen; ohne eigenen Galerie-Eintrag als Galerie-Video in den Papierkorb."""
    image = db.execute(select(GalleryImage).where(GalleryImage.id == gallery_image_id).with_for_update()).scalar_one_or_none()
    if image is None or image.live_video_stored_file_id != clip_id:
        return "gone"
    image.live_video_stored_file_id = None
    db.flush()
    if db.scalar(select(GalleryImage.id).where(GalleryImage.stored_file_id == clip_id)) is not None:
        return "detached"
    # Reiner Clip (Normalfall): als eigenes Galerie-Video anlegen und in den Papierkorb legen -
    # ein Fehlalarm lässt sich so wiederherstellen (ergibt ein normales Video), sonst löscht der
    # Papierkorb ihn nach der üblichen Frist endgültig (Entscheid 1.12).
    from app.models import Tenant
    from app.models.video_entities import VideoAsset

    clip = db.execute(select(StoredFile).where(StoredFile.id == clip_id).execution_options(include_trashed=True)).scalar_one_or_none()
    if clip is None:
        return "gone"
    if db.scalar(select(GalleryImage.id).where(GalleryImage.live_video_stored_file_id == clip_id)) is not None:
        return "detached"  # hängt (gleicher Inhalt) noch an einem anderen Foto - nicht anfassen
    tenant = db.get(Tenant, image.tenant_id)
    db.add(GalleryImage(tenant_id=image.tenant_id, stored_file_id=clip_id, created_by=None))
    if db.scalar(select(VideoAsset.id).where(VideoAsset.stored_file_id == clip_id)) is None:
        db.add(VideoAsset(
            tenant_id=image.tenant_id, stored_file_id=clip_id, duration_ms=duration_ms, rotation=0,
            copies_allowed=bool(tenant.video_playback_copies) if tenant is not None else True, meta_regions={},
        ))
    if clip.deleted_at is None:
        clip.deleted_at, clip.deleted_by = _now(), None
    db.flush()
    return "trashed"


def report_finished(db: Session) -> dict[int, dict[str, int]]:
    """Mandanten ohne offene Zeilen: Zähler ins Audit, Zeilen löschen. Gibt {tenant_id: Zähler}."""
    from app.services.audit_service import AuditService

    if not db.scalar(text("SELECT pg_try_advisory_xact_lock(:id)"), {"id": REPORT_LOCK_ID}):
        return {}
    # Zeilen, die wiederholt unerwartet scheiterten (Lease abgelaufen, Versuche aufgebraucht): als
    # übersprungen abschliessen, sonst würde der Mandant nie fertig (Security-Review 1.12)
    db.execute(
        text(
            "UPDATE live_pair_check SET state = 'done', verdict = 'skipped', lease_owner = NULL, updated_at = NOW() "
            "WHERE state <> 'done' AND attempts >= :max_attempts AND (state = 'pending' OR lease_expires_at < NOW())"
        ),
        {"max_attempts": MAX_ATTEMPTS},
    )
    open_tenants = select(LivePairCheck.tenant_id).where(LivePairCheck.state != "done")
    rows = db.execute(
        select(LivePairCheck.tenant_id, LivePairCheck.verdict, func.count())
        .where(LivePairCheck.tenant_id.not_in(open_tenants))
        .group_by(LivePairCheck.tenant_id, LivePairCheck.verdict)
    ).all()
    counts: dict[int, dict[str, int]] = {}
    for tenant_id, verdict, count in rows:
        counts.setdefault(tenant_id, {})[verdict or "unknown"] = int(count)
    audit = AuditService()
    for tenant_id, by_verdict in counts.items():
        audit.log(
            db, action="gallery.live_pair_check", tenant_id=tenant_id, entity_type="tenant", entity_id=tenant_id,
            details={"checked": sum(by_verdict.values()), **by_verdict}, commit=False,
        )
        db.execute(LivePairCheck.__table__.delete().where(LivePairCheck.tenant_id == tenant_id))
    db.commit()
    return counts


def pending_count(db: Session) -> int:
    return int(db.scalar(select(func.count()).select_from(LivePairCheck).where(LivePairCheck.state != "done")) or 0)
