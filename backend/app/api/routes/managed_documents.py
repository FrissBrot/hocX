"""Logische Dokumente: Details mit Versionshistorie, PDF-/Original-Dateien je Version, extrahierter
Text und erneute Verarbeitung (siehe docs-site/docs/technik/dokumente.md).

Zugriff wie auf die Originaldatei bzw. das Protokoll (document_read_service.get_document_for_user),
nie mandantenübergreifend. Dateien werden nur ausgeliefert, wenn die Virenprüfung der Datei und
des Originals abgeschlossen und sauber ist."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from starlette.concurrency import run_in_threadpool
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db, release_for_stream
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_any_permission, require_permission
from app.core.storage import object_response
from app.models import StoredFile
from app.models.document_entities import FILE_ROLE_PREVIEW, JOB_KIND_EXTRACT, DocumentExtraction, DocumentFile, DocumentJob, DocumentVersion
from app.schemas.documents import DocumentCropDecision, DocumentCropRead, DocumentDetail, DocumentReprocessResult, DocumentText
from app.services import document_crop_service, document_read_service, document_service, protected_download
from app.services.access_service import AccessService
from app.services.audit_service import AuditService
from app.services.documents.content import to_markdown
from app.services.stored_file_location import namespace_for_stored_file

router = APIRouter()
audit = AuditService()


def _ensure_clean(stored_file: StoredFile) -> None:
    if stored_file.scan_status == "infected":
        raise HTTPException(status_code=403, detail="Datei wurde von der Virenprüfung als infiziert erkannt und ist gesperrt")
    if stored_file.scan_status == "error":
        raise HTTPException(status_code=422, detail="Virenprüfung fehlgeschlagen – Datei ist gesperrt")
    if stored_file.scan_status == "pending":
        raise HTTPException(status_code=425, detail="Datei wird noch auf Schadsoftware geprüft, bitte in Kürze erneut versuchen")


@router.get("/documents/{document_id}", response_model=DocumentDetail)
def get_document(document_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_READ)
    document = document_read_service.get_document_for_user(db, user, document_id)
    return document_read_service.build_detail(db, document, can_write=user.can(P.MEETINGS_EDIT), user=user)


@router.get("/documents/{document_id}/versions/{version_id}/files/{role}")
def get_document_file(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    role: Literal["pdf", "original", "preview"],
    request: Request = None,  # type: ignore[assignment]  # None nur bei direktem Aufruf in Tests
    download: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return _document_file(document_id, version_id, role, request, download, db, user, protected=False)


@router.post("/documents/{document_id}/versions/{version_id}/files/{role}/protected-download")
async def protected_download_document_file(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    role: Literal["pdf", "original", "preview"],
    payload: protected_download.ProtectedDownloadRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Datei eines Ablage-Dokuments mit Passwort (K8), Prüfungen wie GET .../files/{role}."""
    password = protected_download.validated_password(payload)
    await run_in_threadpool(protected_download.enforce_limit, user.user_id)
    plain = await run_in_threadpool(_document_file, document_id, version_id, role, request, True, db, user, protected=True)
    await run_in_threadpool(db.commit)  # Verbindung nicht während des Verschlüsselns halten
    response, method = await protected_download.protect_response(
        plain, password=password, method=payload.method, fallback_name="dokument", work_dir=protected_download.work_dir(),
    )
    await run_in_threadpool(
        audit.log, db, action="document.download_protected", actor=user,
        details={"document_id": str(document_id), "version_id": str(version_id), "role": role, "method": method},
    )
    return response


def _document_file(document_id, version_id, role, request, download: bool, db: Session, user: CurrentUser, *, protected: bool):
    require_permission(user, P.MEETINGS_READ)
    document = document_read_service.get_document_for_user(db, user, document_id)
    version = document_read_service.get_version(db, document, version_id)
    if not document_read_service.version_view_allowed(db, user, document, version.id):
        raise HTTPException(status_code=404, detail="Datei nicht vorhanden")
    stored_file = db.scalar(
        select(StoredFile)
        .join(DocumentFile, DocumentFile.stored_file_id == StoredFile.id)
        .where(DocumentFile.document_version_id == version.id, DocumentFile.role == role)
    )
    if stored_file is None or stored_file.tenant_id != document.tenant_id:
        raise HTTPException(status_code=404, detail="Datei nicht vorhanden")
    _ensure_clean(stored_file)
    original = document_read_service.original_of(db, version.id)
    if original is not None:
        # Eine erzeugte Darstellung ist nie freier zugänglich als ihr Original.
        _ensure_clean(original)
    # Inline nur für verifizierte PDFs und das selbst erzeugte PNG-Vorschaubild; alles andere als
    # Download, nie MIME-Sniffing.
    mime = (stored_file.mime_type or "").lower()
    is_pdf = mime == "application/pdf" or (role == "preview" and mime == "image/png")
    attachment = download or not is_pdf
    level = protected_download.download_level(db, stored_file.id)
    if original is not None and original.id != stored_file.id:
        # Die erzeugte Darstellung kennt Protokoll/Abgabe des Originals nicht (keine Herkunftszeile):
        # Stufe des Originals zählt mit, sonst ginge das PDF eines vertraulichen Protokollanhangs
        # unverschlüsselt und cachebar hinaus (Security-Review 1.19)
        level = max(level, protected_download.download_level(db, original.id))
    if attachment and not protected:
        # Klassifizierung K8: Speichern vertraulicher Dokumente nur verschlüsselt
        protected_download.gate(
            request, level, filename=stored_file.original_name,
            protected_path=f"/api/documents/{document_id}/versions/{version_id}/files/{role}/protected-download",
        )
    return release_for_stream(db, object_response(
        request,
        namespace_for_stored_file(db, stored_file),
        stored_file.storage_path,
        media_type=stored_file.mime_type or "application/octet-stream",
        filename=stored_file.original_name,
        attachment=attachment,
        headers={"X-Content-Type-Options": "nosniff", "Cache-Control": protected_download.cache_headers(level, "private, max-age=3600")},
        not_found_detail="Datei fehlt im Speicher",
    ))


@router.get("/documents/{document_id}/versions/{version_id}/text", response_model=DocumentText)
def get_document_text(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    format: Literal["plain", "markdown", "json"] = Query(default="plain"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_READ)
    document = document_read_service.get_document_for_user(db, user, document_id)
    version = document_read_service.get_version(db, document, version_id)
    if not document_read_service.version_view_allowed(db, user, document, version.id):
        raise HTTPException(status_code=404, detail="Noch kein extrahierter Text vorhanden")
    original = document_read_service.original_of(db, version.id)
    if original is not None:
        _ensure_clean(original)
    extraction = db.scalar(select(DocumentExtraction).where(DocumentExtraction.document_version_id == version.id))
    if extraction is None:
        raise HTTPException(status_code=404, detail="Noch kein extrahierter Text vorhanden")
    if extraction.content is None:
        return DocumentText(format=format, status=extraction.status)
    if format == "json":
        return DocumentText(format=format, status=extraction.status, content=extraction.content)
    if format == "markdown":
        return DocumentText(format=format, status=extraction.status, text=to_markdown(extraction.content))
    return DocumentText(format=format, status=extraction.status, text=extraction.plain_text)


@router.post("/documents/{document_id}/reprocess", response_model=DocumentReprocessResult)
def reprocess_document(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Fehlgeschlagene/gesperrte Verarbeitung der aktuellen Version erneut einreihen."""
    require_permission(user, P.MEETINGS_EDIT)
    document = document_read_service.get_document_for_user(db, user, document_id)
    try:
        requeued = document_service.requeue_failed(db, document)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Verarbeitung konnte nicht neu gestartet werden") from exc
    return DocumentReprocessResult(requeued=requeued)



# ── Zuschnitt-Vorschlag (1.19 B+) ────────────────────────────────────────────


def _crop_read(db: Session, document, extraction) -> DocumentCropRead:
    state = extraction.crop or {}
    version = db.get(DocumentVersion, document.current_version_id)
    has_preview = db.scalar(
        select(DocumentFile.id).where(DocumentFile.document_version_id == version.id, DocumentFile.role == FILE_ROLE_PREVIEW)
    ) is not None
    job_status = db.scalar(
        select(DocumentJob.status).where(DocumentJob.document_version_id == version.id, DocumentJob.kind == JOB_KIND_EXTRACT)
    )
    detected = state.get("detected") or {}
    return DocumentCropRead(
        status=state["status"],
        corners=state.get("applied"),
        confidence=detected.get("confidence"),
        preview_url=document_read_service.file_url(document, version, FILE_ROLE_PREVIEW) if has_preview else None,
        processing=job_status in ("queued", "running"),
    )


@router.get("/documents/{document_id}/crop", response_model=DocumentCropRead)
def get_document_crop(document_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Zuschnitt-Vorschlag eines Bildes (nur lesen, gleiche Regeln wie Text und Dateien des Dokuments)."""
    require_permission(user, P.MEETINGS_READ)
    document = document_read_service.get_document_for_user(db, user, document_id)
    if document.current_version_id is None or not document_read_service.version_view_allowed(db, user, document, document.current_version_id):
        raise HTTPException(status_code=404, detail="Kein Zuschnitt-Vorschlag vorhanden")
    original = document_read_service.original_of(db, document.current_version_id)
    if original is not None:
        _ensure_clean(original)
    extraction = document_crop_service.extraction_for(db, document)
    if extraction is None or not extraction.crop:
        raise HTTPException(status_code=404, detail="Kein Zuschnitt-Vorschlag vorhanden")
    return _crop_read(db, document, extraction)


@router.post("/documents/{document_id}/crop", response_model=DocumentCropRead)
def decide_document_crop(
    document_id: uuid.UUID,
    payload: DocumentCropDecision,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Zuschnitt übernehmen, Ecken anpassen oder verwerfen. Das Original bleibt immer unverändert.
    Schreiben strenger als Lesen: Schreibrecht für Dateien oder Fotos (wie Tags/Keywords) und
    Rollenrecht auf die Originaldatei (keine Kontext-Freigabe)."""
    require_any_permission(user, P.FILES_MANAGE, P.PHOTOS_MANAGE)
    # Anpassen/Verwerfen liest den Text neu (Auftrag mit Vorrang) - gedrosselt je Konto
    enforce_rate_limit(f"document-crop:{user.user_id}", limit=20, period_seconds=60)
    document = document_read_service.get_document_for_user(db, user, document_id)
    original = document_read_service.original_of(db, document.current_version_id) if document.current_version_id else None
    if original is None:
        raise HTTPException(status_code=404, detail="Dokument nicht gefunden")
    AccessService().ensure_can_read_stored_file(db, user, original.id, allow_context_grant=False)
    try:
        state = document_crop_service.decide(
            db, document, payload.action, [list(point) for point in payload.corners] if payload.corners else None,
        )
        audit.log(db, action="document.crop_decided", actor=user,
                  details={"document_id": str(document_id), "decision": state["status"]}, commit=False)
        db.commit()
    except document_crop_service.CropDecisionError as exc:
        db.rollback()
        code = {"no_proposal": 404, "busy": 409}.get(str(exc), 422)
        raise HTTPException(status_code=code, detail="Zuschnitt nicht möglich") from exc
    return _crop_read(db, document, document_crop_service.extraction_for(db, document))
