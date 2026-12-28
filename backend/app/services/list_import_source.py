"""Quelle eines Listen-Imports: Upload, abgelegte Datei aus «Dateien» oder geprüfte Zeilen (hocX 1.20, T1/T4, I7).

Konzept Dokument-Editor §14.3.1 und §14.6 «Sicherheit», Entscheide Nutzer 24.12.2026 (O2, O9):

- **Abgelegte Datei** (``stored_file_id``): gelesen wird nur mit den Rechten der Person wie beim Öffnen - eigener
  Mandant (nie ein Partner-Foto), nicht im Papierkorb, ``ensure_can_read_stored_file`` ohne Kontext-Freigaben (die
  Daten landen in einer Liste, die andere sehen: Weitergabeweg), Stufe über der Clearance = 404 wie unbekannt
  (vertraulich nur mit MFA-Sitzung), Virenprüfung «sauber». Nie über eine vom Client genannte Speicheradresse; die
  Bytes gehen an dasselbe ``tabular_import`` (gleiche Grenzen, gleiche Sandbox).
- **.xls/.ods** (T4): gelesen wird die Tabellenfassung (``document_file.role = 'xlsx'``), die der document-worker beim
  Upload in seiner Sandbox mit LibreOffice erzeugt. Fehlt sie bei einer älteren Datei, reiht hocX die Umwandlung
  einmal ein (kein Massenlauf) und meldet «wird umgewandelt» (409, später erneut versuchen).
- Eine Stufe über der Clearance (auch aus Protokoll oder Abgabe) ergibt 404 wie unbekannt.
- **Einstufung** (O9): die neue Liste erbt mindestens die Stufe der Datei (``protected_download.download_level``, also
  auch eine höhere Stufe aus Protokoll oder Abgabe); «streng vertraulich» gibt es für Listen nicht → gesperrt. Beim
  Ergänzen einer bestehenden Liste ist eine vertrauliche Datei in eine tiefer eingestufte Liste gesperrt. Tiefere
  Stufen als «intern» kennen Listen nicht - die Warnung mit Bestätigung entfällt darum.
"""
from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.models import StoredFile
from app.models.document_entities import FILE_ROLE_ORIGINAL, FILE_ROLE_XLSX, DocumentFile, DocumentJob, DocumentVersion
from app.services import content_access, list_classification, tabular_import
from app.services.documents import formats
from app.services.tabular_import import TabularImportError

SPREADSHEET_SUFFIXES = (".xlsx", ".xlsm", ".csv")
CONVERTED_SUFFIXES = (".xls", ".ods")
CONVERTED_MIMES = (formats.XLS, formats.ODS)
DIRECT_MIMES = (formats.XLSX, formats.CSV, "application/vnd.ms-excel.sheet.macroenabled.12")
# Ergebnis des PDF-Auftrags, wenn die Tabellenfassung nicht erzeugt werden konnte (document_processing_service)
CONVERSION_FAILED_RESULT = "converted_no_table"


class ConversionPending(TabularImportError):
    status_code = 409

    def __init__(self) -> None:
        super().__init__("tabular_conversion_pending", "Die Datei wird gerade umgewandelt - bitte in Kürze erneut versuchen.")


class SourceRefused(TabularImportError):
    status_code = 409


@dataclass
class StoredSource:
    stored_file: StoredFile
    level: int
    version: int | None


def _suffix(name: str | None) -> str:
    return Path(name or "").suffix.lower()


def is_spreadsheet(stored_file: StoredFile) -> bool:
    """Tabellen-Datei, die sich als Liste übernehmen lässt (Excel, CSV, .xls/.ods über die Umwandlung)."""
    mime = (stored_file.mime_type or "").lower()
    suffix = _suffix(stored_file.original_name)
    if mime in CONVERTED_MIMES or suffix in CONVERTED_SUFFIXES:
        return mime in CONVERTED_MIMES or mime in ("", "application/octet-stream")
    return mime in DIRECT_MIMES or (suffix in SPREADSHEET_SUFFIXES and mime in ("", "application/octet-stream", "text/plain"))


def _needs_conversion(stored_file: StoredFile) -> bool:
    return (stored_file.mime_type or "").lower() in CONVERTED_MIMES


def _version_of(db: Session, stored_file: StoredFile) -> DocumentVersion | None:
    return db.scalar(
        select(DocumentVersion)
        .join(DocumentFile, DocumentFile.document_version_id == DocumentVersion.id)
        .where(DocumentFile.stored_file_id == stored_file.id, DocumentFile.role == FILE_ROLE_ORIGINAL)
    )


def load_readable(db: Session, user: CurrentUser, stored_file_public_id: uuid.UUID) -> StoredFile:
    """Datei des eigenen Mandanten, die die Person lesen darf; sonst 404 (kein Existenz-Orakel)."""
    from fastapi import HTTPException

    from app.services import public_id_service
    from app.services.access_service import AccessService

    stored_file = public_id_service.get_by_public_id(db, StoredFile, stored_file_public_id, tenant_id=user.current_tenant_id)
    if stored_file is None or stored_file.deleted_at is not None:
        raise HTTPException(status_code=404, detail="Stored file not found")
    # Übernahme = Weitergabe in eine Liste: nur Rollenrechte, keine Kontext-Freigaben (wie Einbetten/ZIP)
    AccessService().ensure_can_read_stored_file(db, user, stored_file.id, allow_context_grant=False)
    return stored_file


def read_stored(db: Session, user: CurrentUser, stored_file_public_id: uuid.UUID) -> tuple[bytes, str, StoredSource]:
    """Bytes der Tabellen-Datei (bzw. ihrer Tabellenfassung) mit den Rechten der Person."""
    from app.core.objstore_client import ObjectNotFound, StorageError
    from app.core.storage import get_object_store
    from app.services import protected_download
    from app.services.stored_file_location import namespace_for_stored_file

    stored_file = load_readable(db, user, stored_file_public_id)
    if not is_spreadsheet(stored_file):
        raise TabularImportError("tabular_unsupported_format", "Diese Datei ist keine Tabelle (Excel oder CSV).")
    if stored_file.scan_status == "pending":
        raise SourceRefused("tabular_scan_pending", "Die Datei wird noch auf Schadsoftware geprüft.")
    if stored_file.scan_status != "clean":
        raise SourceRefused("tabular_scan_blocked", "Die Datei ist nach der Virenprüfung gesperrt.")
    level = protected_download.download_level(db, stored_file.id)
    if level > list_classification.max_level(user):
        # Stufe aus Protokoll/Abgabe über der Clearance: wie unbekannt (kein Orakel)
        from fastapi import HTTPException

        raise HTTPException(status_code=404, detail="Stored file not found")
    version = _version_of(db, stored_file)
    source = stored_file
    if _needs_conversion(stored_file):
        source = _converted(db, stored_file, version)
    if (source.file_size_bytes or 0) > tabular_import.MAX_TABULAR_IMPORT_BYTES:
        raise TabularImportError("tabular_too_large", "Die Datei ist zu gross.", max_mb=tabular_import.MAX_TABULAR_IMPORT_BYTES // 1024 // 1024)
    try:
        data = get_object_store().get_bytes(
            namespace_for_stored_file(db, source), source.storage_path, max_bytes=tabular_import.MAX_TABULAR_IMPORT_BYTES + 1,
        )
    except ObjectNotFound as exc:
        raise TabularImportError("tabular_source_missing", "Die Datei fehlt im Speicher.") from exc
    except StorageError as exc:
        # get_bytes meldet eine Überschreitung von max_bytes als StorageError
        raise TabularImportError("tabular_too_large", "Die Datei ist zu gross.", max_mb=tabular_import.MAX_TABULAR_IMPORT_BYTES // 1024 // 1024) from exc
    name = stored_file.original_name if source is stored_file else f"{Path(stored_file.original_name).stem}.xlsx"
    return data, name, StoredSource(stored_file=stored_file, level=level, version=version.version_number if version else None)


def _converted(db: Session, stored_file: StoredFile, version: DocumentVersion | None) -> StoredFile:
    """Tabellenfassung einer .xls/.ods-Datei; fehlt sie, einmal einreihen und «wird umgewandelt» melden."""
    from app.models.document_entities import JOB_KIND_PDF, Document
    from app.services import document_service

    if version is None:
        raise TabularImportError("tabular_conversion_failed", "Die Datei liess sich nicht in eine Tabelle umwandeln.")
    converted = db.scalar(
        select(StoredFile)
        .join(DocumentFile, DocumentFile.stored_file_id == StoredFile.id)
        .where(DocumentFile.document_version_id == version.id, DocumentFile.role == FILE_ROLE_XLSX, StoredFile.tenant_id == stored_file.tenant_id)
    )
    if converted is not None:
        return converted
    job = db.scalar(select(DocumentJob).where(DocumentJob.document_version_id == version.id, DocumentJob.kind == JOB_KIND_PDF))
    if job is not None and job.status in ("queued", "running"):
        raise ConversionPending()
    if job is not None and job.result == "too_large":
        raise TabularImportError("tabular_too_large", "Die Datei ist zu gross.", max_mb=tabular_import.MAX_TABULAR_IMPORT_BYTES // 1024 // 1024)
    if job is not None and job.result != "converted":
        # fehlgeschlagen, gesperrt, nur PDF oder Tabellenfassung gescheitert: nie endlos neu einreihen (Security-Review)
        raise TabularImportError("tabular_conversion_failed", "Die Datei liess sich nicht in eine Tabelle umwandeln.")
    # Ältere Datei (vor 1.20 als PDF umgewandelt, ohne Tabellenfassung): einmal neu einreihen, nur bei Bedarf (kein
    # Massenlauf). Danach steht entweder die Tabellenfassung oder das Ergebnis CONVERSION_FAILED_RESULT.
    document = db.get(Document, version.document_id)
    if document is None or document.tenant_id != stored_file.tenant_id:
        raise TabularImportError("tabular_conversion_failed", "Die Datei liess sich nicht in eine Tabelle umwandeln.")
    document_service.enqueue_job(db, version, JOB_KIND_PDF, tenant_id=stored_file.tenant_id, reset=job is not None, priority=0)
    db.commit()
    raise ConversionPending()


def new_list_level(source: StoredSource | None) -> int:
    """Stufe der neuen Liste: mindestens «intern», sonst die der Datei; «streng vertraulich» gibt es für Listen nicht."""
    if source is None:
        return list_classification.INTERNAL
    if source.level > list_classification.CONFIDENTIAL:
        raise SourceRefused("list_import_source_level", "Aus einer streng vertraulichen Datei entsteht keine Liste.")
    return max(list_classification.INTERNAL, source.level)


def ensure_target_level(source: StoredSource | None, definition) -> None:
    """Ergänzen einer bestehenden Liste: aus einer vertraulichen Datei nie in eine tiefer eingestufte Liste (O9)."""
    if source is None:
        return
    target = list_classification.level_of(definition)
    if source.level >= content_access.CONFIDENTIAL and source.level > target:
        raise SourceRefused("list_import_classification_blocked", "Die Liste ist tiefer eingestuft als die Datei.")


def parse_rows_field(raw: str) -> object:
    if len(raw) > tabular_import.MAX_GRID_JSON_CHARS:
        raise TabularImportError("tabular_too_large", "Die Zeilen sind zu umfangreich.", max_mb=1)
    try:
        return json.loads(raw)
    except (json.JSONDecodeError, RecursionError) as exc:
        raise TabularImportError("tabular_unreadable", "Die Zeilen sind ungültig.") from exc
