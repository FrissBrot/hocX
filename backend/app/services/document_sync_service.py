"""Backend-Loop document_sync: legt Dokumente für Dateien an, die nicht über einen Backend-
Uploadweg kamen, und räumt auf.

1. Abgabebox-Uploads: abgabebox-backend schreibt mit einer eingeschränkten Rolle nur in seine
   eigenen Tabellen (Isolationsgrenze) und kann deshalb kein Dokument anlegen. Das übernimmt
   dieser Loop, sobald die Zeilen sichtbar sind.
2. Bestand (Backfill): dieselbe Abfrage findet auch alle vor der Einführung hochgeladenen
   Dokumente. Wiederholbar und ohne Duplikate (Unique-Index auf dem Original), in Batches.
   Zugeordnet wird ausschliesslich über die bestehenden Herkunftstabellen, nie über Dateinamen:
   Dateien-Uploads (gallery_image), Abgaben und - seit 1.19 - Protokollanhänge (protocol_image,
   z. B. Word-Originale aus dem früheren Word-Import). Frische Abgabebox-Uploads sofort, der
   Bestand gedrosselt wie die Texterkennung (3a): Vorrang 1, gemeinsames Limit
   ``document_ocr_backfill_max_queued`` offener Bestandsaufträge, neueste zuerst.
3. Protokollexporte der Dokument-Engine aus document_export (protocol_export_document_service.backfill).
3a. Texterkennung im Bestand (1.19, Paket B): Bilder aus Dateien-/Abgabe-Uploads (nie die
   Foto-Galerie) bekommen schrittweise ein Dokument mit Extraktionsauftrag - neueste zuerst, mit
   Vorrang 1 (neue Uploads zuerst) und höchstens ``document_ocr_backfill_max_queued`` offenen
   Aufträgen. Fortsetzbar ohne eigenen Zustand: die Abfrage findet genau die noch fehlenden.
3b. Suchindex für vorhandene Texte (``search_vector``, Migration 1960) in kleinen Batches.
4. Aufräumen: Versionen ohne Original (Löschpfade über ON DELETE CASCADE) und verwaiste,
   von der Verarbeitung erzeugte Dateien.
"""

from __future__ import annotations

import logging

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.models import GalleryImage, ProtocolImage, StoredFile, SubmissionUploadFile
from app.models.document_entities import FILE_ROLE_ORIGINAL, DocumentFile, DocumentJob
from app.services import document_service
from app.services.documents import formats

_logger = logging.getLogger(__name__)


def document_origin():
    """Datei mit Herkunft, die in der Dateien-Seite erscheint und eine Dokumentebene bekommt:
    Dateien-Upload (gallery_image), Abgabe (nicht entfernt) oder Protokollanhang (protocol_image,
    1.19). Protokollexporte haben ihren eigenen Weg (protocol_export_document_service)."""
    return or_(
        select(GalleryImage.id).where(GalleryImage.stored_file_id == StoredFile.id).exists(),
        select(SubmissionUploadFile.id)
        .where(SubmissionUploadFile.stored_file_id == StoredFile.id, SubmissionUploadFile.delete_comment.is_(None))
        .exists(),
        select(ProtocolImage.id).where(ProtocolImage.stored_file_id == StoredFile.id).exists(),
    )


def _missing_upload_documents(db: Session, *, limit: int, fresh: bool | None = None) -> list[StoredFile]:
    """``fresh``: True nur die letzte Stunde, False nur ältere, None alle (Betriebswerkzeug)."""
    cutoff = datetime.now(UTC) - _FRESH_UPLOAD
    age = () if fresh is None else (StoredFile.created_at >= cutoff if fresh else StoredFile.created_at < cutoff,)
    return list(
        db.scalars(
            select(StoredFile)
            .where(
                *age,
                StoredFile.mime_type.in_(sorted(formats.DOCUMENT_MIMES)),
                StoredFile.scan_status != "infected",
                StoredFile.deleted_at.is_(None),
                document_origin(),
                ~select(DocumentFile.id)
                .where(DocumentFile.stored_file_id == StoredFile.id, DocumentFile.role == FILE_ROLE_ORIGINAL)
                .exists(),
            )
            # Neueste zuerst: was gerade gebraucht wird, hat zuerst eine PDF-Ansicht
            .order_by(StoredFile.id.desc())
            .limit(limit)
        )
    )


# Älter als das: Bestand (Vorrang 1), sonst frischer Abgabebox-Upload (Vorrang 0)
_FRESH_UPLOAD = timedelta(hours=1)
# Bilder des Dokument-Uploadwegs (Dateien-Seite, Pendenz-Dialog, persönlicher Abgabe-Link) liegen
# unter uploads/tenant-<id>/documents/ (file_service.save_document_uploads), Galerie-Fotos unter
# .../gallery/. Erzeugte Dateien (documents/tenant-...) passen nicht und haben keine Herkunftszeile.
_DOCUMENT_ROUTE_PATH = "%tenant-%/documents/%"


def _priority(stored_file: StoredFile) -> int:
    created = stored_file.created_at
    if created is None:
        return 1
    return 1 if created < datetime.now(UTC) - _FRESH_UPLOAD else 0


def _register(db: Session, stored_files: list[StoredFile], *, include_images: bool) -> int:
    created = 0
    for stored_file in stored_files:
        try:
            with db.begin_nested():
                if document_service.register_upload(
                    db, stored_file, include_images=include_images, priority=_priority(stored_file)
                ) is not None:
                    created += 1
        except IntegrityError:
            # Gleichzeitig von einem Upload-Request angelegt - dann gibt es das Dokument schon.
            continue
    return created


def register_missing_documents(db: Session, *, limit: int, throttled: bool = True) -> int:
    """Frische Uploads (letzte Stunde, v. a. Abgabebox) sofort; der Bestand gedrosselt - nie mehr
    als ``document_ocr_backfill_max_queued`` offene Bestandsaufträge (gemeinsam mit der
    Texterkennung). ``throttled=False`` (Betriebswerkzeug document_admin backfill): ohne Limit."""
    if not throttled:
        return _register(db, _missing_upload_documents(db, limit=limit), include_images=False)
    created = _register(db, _missing_upload_documents(db, limit=limit, fresh=True), include_images=False)
    # Ein Dokument bringt bis zu zwei Aufträge (PDF und Text)
    room = min(limit, (settings.document_ocr_backfill_max_queued - open_backfill_jobs(db)) // 2)
    if room > 0:
        created += _register(db, _missing_upload_documents(db, limit=room, fresh=False), include_images=False)
    return created


def ocr_image_origin():
    """Bild gehört zu Dateien/Abgaben (Texterkennung), nicht zur Foto-Galerie: Abgabebox-Datei,
    Galerie-Zeile mit Abgabe-Auftrag oder Upload über den Dokument-Uploadweg."""
    return or_(
        select(SubmissionUploadFile.id)
        .where(SubmissionUploadFile.stored_file_id == StoredFile.id, SubmissionUploadFile.delete_comment.is_(None))
        .exists(),
        select(GalleryImage.id)
        .where(
            GalleryImage.stored_file_id == StoredFile.id,
            or_(GalleryImage.submission_assignment_id.is_not(None), StoredFile.storage_path.like(_DOCUMENT_ROUTE_PATH)),
        )
        .exists(),
    )


def _missing_image_documents(db: Session, *, limit: int, fresh: bool) -> list[StoredFile]:
    cutoff = datetime.now(UTC) - _FRESH_UPLOAD
    return list(
        db.scalars(
            select(StoredFile)
            .where(
                StoredFile.created_at >= cutoff if fresh else StoredFile.created_at < cutoff,
                StoredFile.mime_type.in_(sorted(formats.OCR_IMAGE_MIMES)),
                StoredFile.scan_status != "infected",
                StoredFile.deleted_at.is_(None),
                ocr_image_origin(),
                ~select(DocumentFile.id)
                .where(DocumentFile.stored_file_id == StoredFile.id, DocumentFile.role == FILE_ROLE_ORIGINAL)
                .exists(),
            )
            # Neueste zuerst: aktuelle Belege und Abgaben sind schneller durchsuchbar
            .order_by(StoredFile.id.desc())
            .limit(limit)
        )
    )


def open_backfill_jobs(db: Session) -> int:
    return db.scalar(
        select(func.count()).select_from(DocumentJob).where(DocumentJob.priority == 1, DocumentJob.status.in_(("queued", "running")))
    ) or 0


def register_missing_image_documents(db: Session, *, limit: int) -> int:
    """Frische Abgabebox-Bilder (letzte Stunde) sofort; der Bestand gedrosselt - nie mehr als
    ``document_ocr_backfill_max_queued`` offene Bestandsaufträge."""
    created = _register(db, _missing_image_documents(db, limit=limit, fresh=True), include_images=True)
    room = min(limit, settings.document_ocr_backfill_max_queued - open_backfill_jobs(db))
    if room > 0:
        created += _register(db, _missing_image_documents(db, limit=room, fresh=False), include_images=True)
    return created


def index_missing_search_vectors(db: Session, *, limit: int) -> int:
    """Suchindex für Texte von vor 1.19: plain_text neu setzen löst den Trigger aus (Migration 1960)."""
    result = db.execute(
        text(
            "UPDATE document_extraction SET plain_text = plain_text WHERE id IN ("
            "SELECT id FROM document_extraction WHERE search_indexed_at IS NULL AND plain_text IS NOT NULL "
            "ORDER BY id LIMIT :limit FOR UPDATE SKIP LOCKED)"
        ),
        {"limit": limit},
    )
    return result.rowcount or 0


def run_tick(db: Session) -> dict[str, int]:
    from app.services import protocol_export_document_service

    batch = settings.document_sync_batch_size
    stats = {"registered": 0, "exports": 0, "images": 0, "indexed": 0, "removed_versions": 0, "removed_files": 0}
    if settings.document_backfill_enabled:
        stats["registered"] = register_missing_documents(db, limit=batch)
        stats["exports"] = protocol_export_document_service.backfill(db, limit=batch)
        stats["images"] = register_missing_image_documents(db, limit=batch)
        stats["indexed"] = index_missing_search_vectors(db, limit=settings.document_search_backfill_batch_size)
    stats["removed_versions"] = document_service.remove_versions_without_original(db, limit=batch)
    stats["removed_files"] = document_service.remove_orphaned_generated_files(db, limit=batch)
    db.commit()
    if any(stats.values()):
        _logger.info("document_sync: %s", stats)
    return stats
