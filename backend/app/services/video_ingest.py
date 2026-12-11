"""Galerie-Videos aus dem Direkt-Upload übernehmen (job-worker, gallery_upload_ingest).

Pfadbasiert, die Datei liegt im Upload-Staging auf der Platte und wird nie ganz gelesen
(höchstens Pufferblöcke von 8 MiB, ``moov`` bis 64 MiB):

1. Betriebsschalter, Abgabe-Regeln, Signatur (ftyp/QuickTime), Grösse (1 GiB).
2. Box-Parser (video_container): Datum, Dauer, Abmessungen, Kamera, Standort und dessen Byte-Bereiche.
   Lässt sich die Datei nicht lesen, wird sie abgelehnt - sonst wäre nicht sicher, dass kein
   Standort gespeichert wird.
3. Prüfsumme vor dem Entfernen des Standorts (source_checksum_sha256, Duplikaterkennung), Virenprüfung
   (scan_large_file, plattformweiter Einzel-Slot).
4. Standort in place entfernen (gleiche Länge); die Originalbytes kommen nur mit «GPS mitsenden»
   in video_asset.meta_regions (für Download/Export an Standortberechtigte).
5. Unter dem Upload-Lock: Duplikate erneut prüfen, Kontingent, Streaming in den Objektspeicher,
   stored_file + gallery_image + video_asset (Warteschlange des Media-Workers), Termin-Zuordnung.

Protokolliert werden nie Dateinamen oder Metadaten.
"""

from __future__ import annotations

import asyncio
import logging
import struct
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.swiss_date import swiss_today
from app.core.config import settings
from app.models import StoredFile, Tenant
from app.models.entities import Event, GalleryImage, GalleryUploadJob
from app.models.video_entities import VideoAsset
from app import scanner
from app.services import image_metadata_service, photo_event_link_service
from app.services.upload_lock import BACKGROUND_TIMEOUT_SECONDS, acquire_upload_lock
from app.services.upload_pipeline import (
    GALLERY_VIDEO_MAX_BYTES,
    UploadRejected,
    _enforce_tenant_storage_quota,
    ingest_file_from_path,
    sha256_of_file,
    upload_failure,
)
from app.services.video_container import ContainerError, parse_video_file, sniff_video_file, strip_location_in_place

_logger = logging.getLogger("hocx.video_ingest")


def _reject(name: str, status_code: int, detail: str, code: str, params: dict | None = None) -> dict:
    return upload_failure(name, UploadRejected(status_code, detail, code=code, params=params))


def _metadata_from_container(info, *, include_gps: bool) -> image_metadata_service.ImageMetadata:
    return image_metadata_service.ImageMetadata(
        width=info.width,
        height=info.height,
        taken_at=info.taken_at,
        taken_offset=info.taken_offset,
        camera_make=info.camera_make,
        camera_model=info.camera_model,
        gps_latitude=info.latitude if include_gps else None,
        gps_longitude=info.longitude if include_gps else None,
        gps_altitude_m=info.altitude_m if include_gps else None,
    )


@dataclass
class VideoTarget:
    """Wohin ein Video gespeichert wird (Galerie-Upload, Datei-Import, Galerie-ZIP)."""

    tenant_id: int
    requested_by: int | None
    tags: list[str]
    include_gps: bool
    estimated_taken_on: date | None = None
    upload_event_id: int | None = None
    upload_assignment: object | None = None
    upload_element_ref: str | None = None
    upload_element_label: str | None = None


class VideoHooks:
    """Rückmeldungen des Kerns an den Aufrufer. ``record`` läuft vor dem Commit, der das Ergebnis
    festhält (gleiche Transaktion wie die neue Datei); ``before_store`` direkt vor dem Speichern
    (Reservierung freigeben), ``after_rollback`` nach einem Rollback (Objekte neu laden), ``after_lock``
    nach dem Upload-Lock."""

    def record(self, result: dict, error: str | None, imported: str | None) -> None:  # pragma: no cover - Schnittstelle
        raise NotImplementedError

    def before_store(self) -> None:
        return None

    def after_rollback(self) -> None:
        return None

    def after_lock(self) -> None:
        return None


async def ingest_video_file(  # loop-ok: nur im Worker-Thread (Galerie-Ingest bzw. Datei-Import, asyncio.run je Batch)
    service,
    db: Session,
    target: VideoTarget,
    staged_path: Path,
    filename: str,
    *,
    viewer,
    hooks: VideoHooks,
) -> StoredFile | None:
    """Ein Video pfadbasiert übernehmen (Schritte siehe Modul-Docstring). Jedes Ergebnis geht über
    ``hooks.record`` und wird committet; gibt die gespeicherte Datei zurück (sonst None)."""
    label = filename or "Video"
    size = staged_path.stat().st_size

    def fail(result: dict) -> None:
        hooks.record(result, f"{label}: {result['message']}", None)
        db.commit()

    if not settings.video_uploads_enabled:
        fail(_reject(label, 400, "Video-Uploads sind derzeit abgeschaltet", "videos_disabled"))
        return None
    mime = await asyncio.to_thread(sniff_video_file, staged_path)
    if mime is None:
        fail(_reject(label, 400, "kein unterstütztes Videoformat", "unsupported_format"))
        return None
    if size > GALLERY_VIDEO_MAX_BYTES:
        max_mb = GALLERY_VIDEO_MAX_BYTES // 1024**2
        fail(_reject(label, 413, f"zu gross (maximal {max_mb} MB)", "too_large", {"max_mb": max_mb}))
        return None
    try:
        info = await asyncio.to_thread(parse_video_file, staged_path)
    except (ContainerError, OSError, struct.error):
        fail(_reject(label, 400, "Video konnte nicht gelesen werden", "unsupported_format"))
        return None

    source_checksum = await asyncio.to_thread(sha256_of_file, staged_path)
    if viewer is not None and service.visible_duplicate_ids(db, viewer, target.tenant_id, [source_checksum]):
        _duplicate(service, db, viewer, target.tenant_id, label, source_checksum, hooks)
        return None
    db.commit()  # keine Transaktion über Scan und Hashing halten

    scan_status = await asyncio.to_thread(
        scanner.scan_large_file, staged_path, host=settings.clamav_host, port=settings.clamav_port
    )
    if scan_status in ("error", "infected"):
        detail = (
            "wurde von der Virenprüfung als infiziert erkannt und wurde nicht gespeichert"
            if scan_status == "infected" else "konnte nicht auf Schadsoftware geprüft werden"
        )
        fail(_reject(label, 400 if scan_status == "infected" else 422, detail, "infected" if scan_status == "infected" else "scan_failed"))
        return None

    await acquire_upload_lock(db, target.tenant_id, timeout_seconds=BACKGROUND_TIMEOUT_SECONDS)
    hooks.after_lock()
    if viewer is not None and service.visible_duplicate_ids(db, viewer, target.tenant_id, [source_checksum]):
        _duplicate(service, db, viewer, target.tenant_id, label, source_checksum, hooks)
        return None
    # Standort an Ort und Stelle entfernen (das Staging ist unsere eigene Kopie) - erst unter dem
    # Upload-Lock: ein Job, der vorher wegen belegtem Lock neu eingereiht wird, liest so beim
    # nächsten Versuch noch die unveränderte Datei (sonst gingen Originalwerte und Prüfsumme verloren)
    regions = info.location_regions
    try:
        await asyncio.to_thread(strip_location_in_place, staged_path, regions)
    except (ContainerError, OSError):
        db.rollback()
        hooks.after_rollback()
        fail(_reject(label, 400, "Video konnte nicht ohne Standort gespeichert werden", "unsupported_format"))
        return None
    checksum = await asyncio.to_thread(sha256_of_file, staged_path) if regions else source_checksum
    tenant = db.get(Tenant, target.tenant_id)
    # Kontingentprüfung unten zählt die Reservierungen offener Jobs: die eigene vorher freigeben
    hooks.before_store()
    db.flush()
    try:
        stored_file = ingest_file_from_path(
            db,
            tenant_id=target.tenant_id,
            path=staged_path,
            mime=mime,
            checksum=checksum,
            original_filename=filename or "video",
            scan_status=scan_status,
            max_bytes=GALLERY_VIDEO_MAX_BYTES,
            storage_subdir_parts=(f"tenant-{target.tenant_id}", "gallery"),
            created_by=target.requested_by,
            tags=list(target.tags or []),
            stored_file_repository=service.stored_file_repository,
        )
    except HTTPException as exc:
        db.rollback()
        hooks.after_rollback()
        hooks.record(upload_failure(label, exc), f"{label}: {exc.detail}", None)
        db.commit()
        return None
    stored_file.source_checksum_sha256 = source_checksum
    metadata = _metadata_from_container(info, include_gps=target.include_gps)
    outcome = image_metadata_service.apply_server_analysis(stored_file, metadata, source="server")
    applied = list(outcome.applied)
    applied += image_metadata_service.apply_estimated_date(stored_file, target.estimated_taken_on, user_id=target.requested_by).applied
    if not target.include_gps:
        from app.services.file_service import _clear_gps

        _clear_gps(stored_file)

    upload_event = db.get(Event, target.upload_event_id) if target.upload_event_id is not None else None
    matched_event = (
        photo_event_link_service.find_matching_event(db, target.tenant_id, photo_event_link_service.capture_date(stored_file))
        if upload_event is None
        else None
    )
    linked_event = upload_event or matched_event
    assignment = target.upload_assignment
    db.add(
        GalleryImage(
            tenant_id=target.tenant_id,
            stored_file_id=stored_file.id,
            event_id=linked_event.id if linked_event is not None else None,
            event_auto_linked=matched_event is not None,
            submission_assignment_id=assignment.id if assignment is not None else None,
            submission_element_ref=target.upload_element_ref if assignment is not None else None,
            submission_element_label=target.upload_element_label if assignment is not None else None,
            created_by=target.requested_by,
        )
    )
    keep_original = bool(target.include_gps)
    db.add(
        VideoAsset(
            tenant_id=target.tenant_id,
            stored_file_id=stored_file.id,
            duration_ms=info.duration_ms,
            rotation=info.rotation,
            has_telemetry=info.has_telemetry,
            copies_allowed=bool(tenant.video_playback_copies) if tenant is not None else True,
            meta_regions={
                **({"location": [region.as_json(keep_original=keep_original) for region in regions]} if regions else {}),
                # «GPS nicht mitsenden»: Spuren (Telemetrie, nicht erkannte Metadaten) erhält niemand
                **({"location_withheld": True} if not keep_original else {}),
                # Datum/Kamera für öffentliche Links (1.10): Bereiche zum Ausblenden beim Ausliefern
                "overlay": info.overlay_json(),
            },
        )
    )
    db.flush()
    hooks.record({"name": label, "status": "uploaded", "file_id": str(stored_file.public_id), "applied": applied}, None, str(stored_file.public_id))
    db.commit()
    _logger.info("Galerie-Video %s gespeichert (Mandant %s)", stored_file.id, target.tenant_id)
    return stored_file


class _GalleryJobHooks(VideoHooks):
    """Galerie-Upload-Job: Fortschritt, Fehlertexte, Upload-Verlauf und Reservierung."""

    def __init__(self, db: Session, job: GalleryUploadJob, size: int) -> None:
        self.db = db
        self.job = job
        self.size = size
        # Reservierung dieses Videos genau einmal freigeben, und nur in der Transaktion, die das
        # Ergebnis festhält (record + commit) bzw. die gespeicherte Datei anlegt (Review N6): vorher
        # wurde sie vor dem ersten Zwischen-Commit abgezogen und bei einer Wiederholung (Upload-Lock
        # belegt, Job neu eingereiht) ein zweites Mal - das Kontingent stimmte dann nicht mehr.
        self.released = False

    def before_store(self) -> None:
        if not self.released:
            self.job.reserved_bytes = max(0, (self.job.reserved_bytes or 0) - self.size)
            self.released = True

    def after_rollback(self) -> None:
        self.db.refresh(self.job)
        self.released = False  # der Rollback hat die Freigabe zurückgenommen

    def after_lock(self) -> None:
        self.db.refresh(self.job)

    def record(self, result: dict, error: str | None, imported: str | None) -> None:
        job = self.job
        self.before_store()
        if job.upload_job_id is not None:
            from app.models.upload_history_entities import UploadJob
            from app.services import upload_job_service

            upload_job_service.record_results(self.db, self.db.get(UploadJob, job.upload_job_id), [result])
        job.imported_file_ids = [*job.imported_file_ids, *([imported] if imported else [])]
        job.errors = [*job.errors, *([error] if error else [])]
        job.file_results = [*job.file_results, result]
        job.processed_files += 1


async def ingest_gallery_video(  # loop-ok: nur im Worker-Thread (Galerie-Ingest, asyncio.run je Job)
    service,
    db: Session,
    job: GalleryUploadJob,
    staged_path: Path,
    filename: str,
    *,
    upload_assignment,
    upload_cycle_config,
) -> None:
    """Ein Video eines Galerie-Jobs; Ergebnis, Fortschritt und Upload-Verlauf wie bei Fotos."""
    from app.services.file_service import _gallery_job_viewer

    label = filename or "Video"
    db.refresh(job)
    hooks = _GalleryJobHooks(db, job, staged_path.stat().st_size)
    if not settings.video_uploads_enabled:
        result = _reject(label, 400, "Video-Uploads sind derzeit abgeschaltet", "videos_disabled")
        hooks.record(result, f"{label}: {result['message']}", None)
        db.commit()
        return
    if upload_assignment is not None and job.upload_element_ref is not None:
        from app.services import submission_upload_rules

        rules = submission_upload_rules.load_rules(db, upload_assignment, job.upload_element_ref)
        problem = rules.check_extension(label) or rules.check_size(hooks.size, label)
        if problem is None and rules.remaining is not None and rules.remaining <= 0:
            problem = "Limit der Abgabe erreicht (keine weiteren Dateien möglich)"
        if problem is not None:
            hooks.record({"name": label, "status": "failed", "message": f"{label}: {problem}", "code": "rule_violation"}, f"{label}: {problem}", None)
            db.commit()
            return
    target = VideoTarget(
        tenant_id=job.tenant_id, requested_by=job.requested_by, tags=list(job.tags or []), include_gps=bool(job.include_gps),
        estimated_taken_on=job.estimated_taken_on, upload_event_id=job.upload_event_id, upload_assignment=upload_assignment,
        upload_element_ref=job.upload_element_ref, upload_element_label=job.upload_element_label,
    )
    stored_file = await ingest_video_file(service, db, target, staged_path, filename, viewer=_gallery_job_viewer(db, job), hooks=hooks)
    if stored_file is not None:
        _assign_albums(service, db, job, stored_file, upload_assignment=upload_assignment, upload_cycle_config=upload_cycle_config)


def _duplicate(service, db: Session, viewer, tenant_id: int, label: str, checksum: str, hooks: VideoHooks) -> None:
    found = service.visible_duplicate_ids(db, viewer, tenant_id, [checksum]) if viewer is not None else {}
    hooks.record(
        {"name": label, "status": "skipped", "file_id": str(found[checksum]) if checksum in found else None, "applied": [], "conflicts": []},
        f"{label}: Exaktes Duplikat – bereits vorhanden, nicht erneut gespeichert.",
        None,
    )
    db.commit()


def _assign_albums(service, db: Session, job, stored_file: StoredFile, *, upload_assignment, upload_cycle_config) -> None:
    from datetime import date

    from app.services import photo_album_service

    if upload_cycle_config is not None:
        on_date = (stored_file.exif_taken_at.date() if stored_file.exif_taken_at else stored_file.estimated_taken_on) or swiss_today()
        photo_album_service.assign_uploaded_files(
            db, service, tenant_id=job.tenant_id, stored_file_public_ids=[stored_file.public_id],
            cycle_config=upload_cycle_config, fallback_date=on_date, release_shared=job.release_to_shared_albums,
        )
    elif job.upload_event_id is not None or (upload_assignment is not None and job.upload_element_ref is not None):
        photo_album_service.assign_uploaded_files(
            db, service, tenant_id=job.tenant_id, stored_file_public_ids=[stored_file.public_id],
            event_id=job.upload_event_id, assignment=upload_assignment, element_ref=job.upload_element_ref,
            element_label=job.upload_element_label, release_shared=job.release_to_shared_albums,
        )


def enforce_quota(db: Session, tenant_id: int, incoming: int) -> None:
    """Kontingent für Kopien und Vorschauen (media-worker) - gleiche Sperre wie Uploads."""
    from app.repositories.file_repository import StoredFileRepository

    _enforce_tenant_storage_quota(db, tenant_id=tenant_id, repo=StoredFileRepository(), incoming_bytes=incoming)
