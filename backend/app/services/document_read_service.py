"""Lesesicht auf logische Dokumente: Detail mit Versionen, Kurzstatus für den Dateien-Tab und
Zugriffsprüfung. Der Gesamtstatus wird aus den Aufträgen der aktuellen Version abgeleitet und
nicht gespeichert."""

from __future__ import annotations

import uuid
from collections import defaultdict

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser, require_permission
from app.models import AppUser, StoredFile, SubmissionUpload, SubmissionUploadFile
from app.models.document_entities import (
    DOCUMENT_SOURCE_PROTOCOL_EXPORT,
    FILE_ROLE_ORIGINAL,
    FILE_ROLE_PDF,
    FILE_ROLE_PREVIEW,
    JOB_KIND_EXTRACT,
    JOB_KIND_PDF,
    Document,
    DocumentExtraction,
    DocumentFile,
    DocumentJob,
    DocumentVersion,
)
from app.schemas.documents import (
    DocumentDetail,
    DocumentExtractionRead,
    DocumentFileRead,
    DocumentJobState,
    DocumentSummary,
    DocumentVersionRead,
)
from app.services import submission_reviewer_service
from app.services.access_service import AccessService

access_service = AccessService()

# Ergebnisse eines abgeschlossenen Extraktionsauftrags, die kein Fehler sind.
_EXTRACTION_OK = {"ready", "empty", "unsupported", "ocr_required"}


def file_url(document: Document, version: DocumentVersion, role: str, *, download: bool = False) -> str:
    url = f"/api/documents/{document.public_id}/versions/{version.public_id}/files/{role}"
    return f"{url}?download=1" if download else url


def text_url(document: Document, version: DocumentVersion) -> str:
    return f"/api/documents/{document.public_id}/versions/{version.public_id}/text"


def _job_state(job: DocumentJob | None) -> DocumentJobState:
    if job is None:
        return DocumentJobState(status="none")
    return DocumentJobState(status=job.status, result=job.result, attempts=job.attempts)


def overall_status(pdf_job: DocumentJob | None, extract_job: DocumentJob | None, extraction: DocumentExtraction | None, has_pdf: bool) -> str:
    jobs = [job for job in (pdf_job, extract_job) if job is not None]
    if any(job.status in ("queued", "running") for job in jobs):
        return "processing"
    pdf_ok = has_pdf or pdf_job is None or (pdf_job.status == "done" and pdf_job.result in ("unsupported", "already_pdf"))
    extraction_ok = extraction is not None and extraction.status in _EXTRACTION_OK
    if pdf_ok and extraction_ok:
        return "ready"
    if not has_pdf and (extraction is None or extraction.status == "failed"):
        return "failed"
    return "partial"


# ── Zugriff ───────────────────────────────────────────────────────────────────


def processing_stage(
    status_value: str, scan_status: str | None, pdf_job: DocumentJob | None, extract_job: DocumentJob | None, has_pdf: bool
) -> str | None:
    """Woran eine laufende Verarbeitung gerade steht (für «Wird verarbeitet · …» im Dateien-Tab).
    Die Aufträge warten, solange die Virenprüfung des Originals aussteht."""
    if status_value != "processing":
        return None
    if scan_status == "pending":
        return "scan"
    if not has_pdf and pdf_job is not None and pdf_job.status in ("queued", "running"):
        return "pdf"
    if extract_job is not None and extract_job.status in ("queued", "running"):
        return "text"
    return None


def original_of(db: Session, version_id: int) -> StoredFile | None:
    return db.scalar(
        select(StoredFile)
        .join(DocumentFile, DocumentFile.stored_file_id == StoredFile.id)
        .where(DocumentFile.document_version_id == version_id, DocumentFile.role == FILE_ROLE_ORIGINAL)
    )


def get_document_for_user(db: Session, user: CurrentUser, document_id: uuid.UUID) -> Document:
    """Gleiche (oder strengere) Regeln wie die Originaldatei bzw. das Protokoll. Ein Dokument
    eines anderen Mandanten ist immer 404 - auch über geteilte Alben gibt es keinen Zugriff."""
    document = db.scalar(select(Document).where(Document.public_id == document_id))
    if document is None or user.current_tenant_id is None or document.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dokument nicht gefunden")
    if document.source_kind == DOCUMENT_SOURCE_PROTOCOL_EXPORT:
        access_service.ensure_can_read_protocol(db, user, document.protocol_id, detail="Dokument nicht gefunden")
        return document
    if document.current_version_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dokument nicht gefunden")
    original = original_of(db, document.current_version_id)
    if original is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dokument nicht gefunden")
    if db.scalar(select(SubmissionUploadFile.id).where(SubmissionUploadFile.stored_file_id == original.id).limit(1)) is not None:
        # Abgabebox-Dokumente zusätzlich nur mit gebuchter Abgabebox (wie die Abgabe-Dateiroute).
        require_permission(user, P.SUBMISSIONS_READ)
        # Reichweite «zugewiesene» (Phase 4): nur Dokumente aus Aufträgen, denen das Konto als
        # Prüfer zugewiesen ist - sonst 404 wie ein fremdes Dokument.
        visible = submission_reviewer_service.visible_assignment_ids(db, user)
        if visible is not None and db.scalar(
            select(SubmissionUpload.assignment_id)
            .join(SubmissionUploadFile, SubmissionUploadFile.upload_id == SubmissionUpload.id)
            .where(SubmissionUploadFile.stored_file_id == original.id, SubmissionUpload.assignment_id.in_(visible))
            .limit(1)
        ) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dokument nicht gefunden")
    access_service.ensure_can_read_stored_file(db, user, original.id)
    return document


def get_version(db: Session, document: Document, version_id: uuid.UUID) -> DocumentVersion:
    version = db.scalar(
        select(DocumentVersion).where(DocumentVersion.public_id == version_id, DocumentVersion.document_id == document.id)
    )
    if version is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Version nicht gefunden")
    return version


# ── Detail ────────────────────────────────────────────────────────────────────


def _file_read(document: Document, version: DocumentVersion, role: str, stored_file: StoredFile | None) -> DocumentFileRead | None:
    if stored_file is None:
        return None
    return DocumentFileRead(
        name=stored_file.original_name,
        mime_type=stored_file.mime_type,
        size_bytes=stored_file.file_size_bytes,
        url=file_url(document, version, role),
        download_url=file_url(document, version, role, download=True),
    )


def version_view_allowed(db: Session, user: CurrentUser, document: Document, version_id: int) -> bool:
    """Protokollexport-Dokumente: eine Version (PDF, Vorschau, extrahierter Text) nach denselben
    Regeln wie Download, Exportliste und latest_pdf_url (AccessService.export_file_allows): PDFs aus
    der Entwurfszeit nur mit Bearbeitungsrecht, Daten ausserhalb des Protokolls nur mit dem
    passenden Recht, Fassungen aus der Zeit vor 1.14 nie. Andere Dokumente: True."""
    if document.source_kind != DOCUMENT_SOURCE_PROTOCOL_EXPORT:
        return True
    file_ids = db.scalars(select(DocumentFile.stored_file_id).where(DocumentFile.document_version_id == version_id))
    return all(access_service.export_file_allows(db, user, file_id) for file_id in file_ids)


def build_detail(db: Session, document: Document, *, can_write: bool, user: CurrentUser | None = None) -> DocumentDetail:
    versions = list(
        db.scalars(
            select(DocumentVersion).where(DocumentVersion.document_id == document.id).order_by(DocumentVersion.version_number.desc())
        )
    )
    current = document.current_version_id
    view_restricted = False
    if user is not None:
        versions = [version for version in versions if version_view_allowed(db, user, document, version.id)]
        view_restricted = current is not None and all(version.id != current for version in versions)
    version_ids = [version.id for version in versions]
    # Status der aktuellen Version auch, wenn sie für diese Person nicht sichtbar ist (nur der
    # Verarbeitungsstand, keine Datei-URLs) - sonst stand dort «Verarbeitung fehlgeschlagen»
    status_ids = version_ids + ([current] if view_restricted else [])
    files: dict[int, dict[str, StoredFile]] = defaultdict(dict)
    for row, stored_file in db.execute(
        select(DocumentFile, StoredFile)
        .join(StoredFile, StoredFile.id == DocumentFile.stored_file_id)
        .where(DocumentFile.document_version_id.in_(status_ids))
    ).all():
        files[row.document_version_id][row.role] = stored_file
    jobs: dict[int, dict[str, DocumentJob]] = defaultdict(dict)
    for job in db.scalars(select(DocumentJob).where(DocumentJob.document_version_id.in_(status_ids))):
        jobs[job.document_version_id][job.kind] = job
    extractions = {
        extraction.document_version_id: extraction
        for extraction in db.scalars(select(DocumentExtraction).where(DocumentExtraction.document_version_id.in_(status_ids)))
    }

    creator_ids = {version.created_by for version in versions if version.created_by is not None}
    creator_names: dict[int, str] = {}
    if creator_ids:
        # Wie uploaded_by_name in den Metadaten bzw. deleted_by_name im Papierkorb.
        creator_names = {
            user_id: name
            for user_id, name in db.execute(select(AppUser.id, AppUser.display_name).where(AppUser.id.in_(creator_ids))).all()
        }

    version_reads = []
    for version in versions:
        extraction = extractions.get(version.id)
        version_reads.append(
            DocumentVersionRead(
                id=version.public_id,
                version_number=version.version_number,
                label=version.label,
                created_at=version.created_at,
                is_current=version.id == document.current_version_id,
                original=_file_read(document, version, FILE_ROLE_ORIGINAL, files[version.id].get(FILE_ROLE_ORIGINAL)),
                pdf=_file_read(document, version, FILE_ROLE_PDF, files[version.id].get(FILE_ROLE_PDF)),
                preview=_file_read(document, version, FILE_ROLE_PREVIEW, files[version.id].get(FILE_ROLE_PREVIEW)),
                pdf_job=_job_state(jobs[version.id].get(JOB_KIND_PDF)),
                extract_job=_job_state(jobs[version.id].get(JOB_KIND_EXTRACT)),
                extraction=DocumentExtractionRead(
                    status=extraction.status,
                    parser=extraction.parser,
                    parser_version=extraction.parser_version,
                    schema_version=extraction.schema_version,
                    page_count=extraction.page_count,
                    char_count=extraction.char_count,
                    ocr_applied=extraction.ocr_applied,
                    warnings=[str(warning) for warning in extraction.warnings or []],
                    error=extraction.error,
                    text_url=text_url(document, version) if extraction.status in ("ready", "ocr_required") else None,
                ) if extraction is not None else None,
                created_by_name=creator_names.get(version.created_by) if version.created_by is not None else None,
            )
        )
    current_jobs = jobs.get(current, {}) if current else {}
    status_value = overall_status(
        current_jobs.get(JOB_KIND_PDF), current_jobs.get(JOB_KIND_EXTRACT), extractions.get(current), FILE_ROLE_PDF in files.get(current, {})
    ) if current else "failed"
    current_version = next((version for version in versions if version.id == current), None)
    return DocumentDetail(
        id=document.public_id,
        display_name=document.display_name,
        source_kind=document.source_kind,
        status=status_value,
        created_at=document.created_at,
        updated_at=document.updated_at,
        current_version_id=current_version.public_id if current_version else None,
        versions=version_reads,
        can_reprocess=can_write and not view_restricted and any(job.status in ("failed", "blocked") for job in current_jobs.values()),
        view_restricted=view_restricted,
    )


def mark_restricted_exports(db: Session, user: CurrentUser, items) -> None:
    """Dateien-Tab (1.12.2): Exporte, die diese Person nicht öffnen darf (Protokoll-PDF aus der
    Entwurfszeit ohne Bearbeitungsrecht, fremder Export mit Daten ausserhalb ihrer Rechte - dieselbe Regel wie
    ensure_can_read_stored_file), bekommen ``view_restricted`` und keine Datei-URLs. Vorher zeigte
    die Ablage «Verarbeitung fehlgeschlagen» und eine endlos ladende Vorschau."""
    from app.models.entities import DocumentExport

    with_document = {item.id: item for item in items if getattr(item, "document", None) is not None}
    if not with_document:
        return
    ids = dict(db.execute(
        select(StoredFile.public_id, StoredFile.id)
        .join(DocumentExport, DocumentExport.stored_file_id == StoredFile.id)
        .where(StoredFile.public_id.in_(list(with_document)), StoredFile.tenant_id == user.current_tenant_id)
    ).all())
    for public_id, stored_file_id in ids.items():
        if access_service.export_file_allows(db, user, stored_file_id):
            continue
        summary = with_document[public_id].document
        summary.view_restricted = True
        summary.pdf_url = summary.pdf_download_url = summary.preview_url = None
        summary.current_version_label = None  # wie im Detail: keine Angaben zur verborgenen Version


# ── Kurzstatus für den Dateien-Tab ───────────────────────────────────────────

# Feste Gründe für «nicht lesbar» im Dateien-Tab (Design Nr. 85); andere Fehlertexte bleiben intern.
EXTRACTION_REASONS = frozenset({"too_many_pages_for_ocr", "image_too_large_for_ocr", "ocr_unavailable", "input_too_large"})


def extraction_reason(extraction: DocumentExtraction | None) -> str | None:
    if extraction is None or extraction.status not in ("ocr_required", "failed"):
        return None
    return extraction.error if extraction.error in EXTRACTION_REASONS else None


def summaries_for_files(db: Session, tenant_id: int, stored_file_ids: list[int]) -> dict[int, DocumentSummary]:
    """stored_file.id (Original bzw. Export-PDF der aktuellen Version) -> Kurzstatus. Eine Abfrage
    je Tabelle für die ganze Seite."""
    if not stored_file_ids:
        return {}
    rows = db.execute(
        select(DocumentFile.stored_file_id, Document, DocumentVersion, StoredFile.scan_status)
        .join(StoredFile, StoredFile.id == DocumentFile.stored_file_id)
        .join(DocumentVersion, DocumentVersion.id == DocumentFile.document_version_id)
        .join(Document, Document.id == DocumentVersion.document_id)
        .where(
            DocumentFile.stored_file_id.in_(stored_file_ids),
            DocumentFile.role == FILE_ROLE_ORIGINAL,
            Document.tenant_id == tenant_id,
            Document.current_version_id == DocumentVersion.id,
        )
    ).all()
    if not rows:
        return {}
    version_ids = [version.id for _sid, _document, version, _scan in rows]
    document_ids = [document.id for _sid, document, _version, _scan in rows]
    jobs: dict[int, dict[str, DocumentJob]] = defaultdict(dict)
    for job in db.scalars(select(DocumentJob).where(DocumentJob.document_version_id.in_(version_ids))):
        jobs[job.document_version_id][job.kind] = job
    extractions = {
        row.document_version_id: row
        for row in db.scalars(select(DocumentExtraction).where(DocumentExtraction.document_version_id.in_(version_ids)))
    }
    roles_by_version: dict[int, set[str]] = defaultdict(set)
    for version_id, role in db.execute(
        select(DocumentFile.document_version_id, DocumentFile.role).where(
            DocumentFile.document_version_id.in_(version_ids), DocumentFile.role.in_((FILE_ROLE_PDF, FILE_ROLE_PREVIEW))
        )
    ).all():
        roles_by_version[version_id].add(role)
    counts = dict(
        db.execute(
            select(DocumentVersion.document_id, func.count()).where(DocumentVersion.document_id.in_(document_ids)).group_by(DocumentVersion.document_id)
        ).all()
    )
    result: dict[int, DocumentSummary] = {}
    for stored_file_id, document, version, scan_status in rows:
        pdf_job = jobs[version.id].get(JOB_KIND_PDF)
        extract_job = jobs[version.id].get(JOB_KIND_EXTRACT)
        extraction = extractions.get(version.id)
        has_pdf = FILE_ROLE_PDF in roles_by_version[version.id]
        has_preview = FILE_ROLE_PREVIEW in roles_by_version[version.id]
        status_value = overall_status(pdf_job, extract_job, extraction, has_pdf)
        result[stored_file_id] = DocumentSummary(
            id=document.public_id,
            status=status_value,
            processing_stage=processing_stage(status_value, scan_status, pdf_job, extract_job, has_pdf),
            pdf_status="done" if has_pdf else _job_state(pdf_job).status,
            extraction_status=extraction.status if extraction is not None else (extract_job.status if extract_job else None),
            extraction_reason=extraction_reason(extraction),
            pdf_url=file_url(document, version, FILE_ROLE_PDF) if has_pdf else None,
            pdf_download_url=file_url(document, version, FILE_ROLE_PDF, download=True) if has_pdf else None,
            preview_url=file_url(document, version, FILE_ROLE_PREVIEW) if has_preview else None,
            version_count=counts.get(document.id, 1),
            current_version_number=version.version_number,
            current_version_label=version.label,
            detail_url=f"/api/documents/{document.public_id}",
        )
    return result


# ── Sammelstatus Texterkennung (1.19, Design Nr. 85) ──────────────────────────


def text_recognition_summary(db: Session, tenant_id: int) -> dict[str, int]:
    """Anzahl Dateien je Stand der Texterkennung (aktuelle Version jedes Dokuments des Mandanten): gelesen
    (durchsuchbar / kein Text / nicht lesbar), noch offen (Auftrag wartet oder läuft). Nur Zahlen."""
    extract_status = (
        select(DocumentJob.status)
        .where(DocumentJob.document_version_id == Document.current_version_id, DocumentJob.kind == JOB_KIND_EXTRACT)
        .scalar_subquery()
    )
    rows = db.execute(
        select(DocumentExtraction.status, extract_status, func.count())
        .select_from(Document)
        .outerjoin(DocumentExtraction, DocumentExtraction.document_version_id == Document.current_version_id)
        .where(Document.tenant_id == tenant_id, Document.current_version_id.is_not(None))
        .group_by(DocumentExtraction.status, extract_status)
    ).all()
    counts = {"searchable": 0, "no_text": 0, "unreadable": 0, "pending": 0}
    for extraction, job, total in rows:
        if extraction == "ready":
            counts["searchable"] += int(total)
        elif extraction == "empty":
            counts["no_text"] += int(total)
        elif extraction in ("ocr_required", "failed"):
            counts["unreadable"] += int(total)
        elif extraction is None and job in ("queued", "running"):
            counts["pending"] += int(total)
    counts["read"] = counts["searchable"] + counts["no_text"] + counts["unreadable"]
    counts["total"] = counts["read"] + counts["pending"]
    return counts
