"""Dokumente: Export (PDF), Vorschau, Zusatzformate, Exporthistorie (Export Center),
Auswahlquellen und Dokumenteinstellungen des Mandanten.

Gestaltung (Vorlagen, Brand-Profile, Assets) liegt in document_studio.py. Fehler: kuratierte
Meldungen in der Sprache des Benutzers (documentPdf/apiError.*, error.*). Renderfehler gehen mit
``from exc`` an den globalen Handler und damit ins Admin-Log (system_error_log), samt
Typst-Diagnose und Knotenname.
"""
from __future__ import annotations

import asyncio
import base64
import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import and_, false, or_, select, true
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.schemas.base import MAX_QUERY_OFFSET
from app.core.config import settings
from app.core.db import get_db
from app.core.rate_limit import enforce_rate_limit
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_any_permission, require_permission
from app.documents import exports as extra_formats
from app.documents import permissions
from app.documents import service as document_service
from app.documents.compiler import CompileError
from app.documents.context import DocumentAccessMissing, DocumentNotFoundError, DocumentPermissionError
from app.documents.doc_types import DOCUMENT_TYPES
from app.documents.renderer import DocumentRenderError
from app.documents.service import DocumentRequest
from app.documents.strings import normalize_language, text
from app.documents.template_service import TemplateStateError
from app.models import DocumentExport, DocumentTemplate, DocumentTemplateRevision, Protocol, StoredFile, Tenant
from app.services.content_access import INTERNAL as INTERNAL_LEVEL, effective_level_expr
from app.services.event_visibility import event_read_scope
from app.services import content_access, document_render_jobs, protected_download, public_id_service
from app.services.access_service import AccessService
from app.services.audit_service import AuditService
from app.services.tenant_locale import tenant_document_language
from app.services.data_export.archive import encrypt_single

router = APIRouter()
audit = AuditService()
access_service = AccessService()


def _lang(user: CurrentUser) -> str:
    return normalize_language(user.preferred_language)


_VALUE_ERRORS = {
    "protocol_required": "apiError.protocolRequired",
    "unknown_document_type": "apiError.unknownType",
    "noTable": "apiError.noTable",
    "noColumns": "apiError.noColumns",
    "previewOnly": "apiError.previewOnly",
    "passwordRequired": "apiError.passwordRequired",
}


def http_error(user: CurrentUser, exc: Exception, *, pdf: bool = True) -> HTTPException:
    """Erwartete Fehler → kuratierte HTTP-Fehler (ohne Admin-Log). Fehlende Datenrechte (1.14,
    «alles oder nichts»): 403 mit den fehlenden Rechten, wofür sie gebraucht werden und einer
    Meldung in der Sprache der Person (permissions.missing_access_detail)."""
    language = _lang(user)
    if isinstance(exc, DocumentAccessMissing):
        return HTTPException(status_code=403, detail=permissions.missing_access_detail(language, exc.missing, pdf=pdf))
    if isinstance(exc, DocumentPermissionError):
        return HTTPException(status_code=403, detail=text(language, "apiError.permission"))
    if isinstance(exc, DocumentNotFoundError):
        return HTTPException(status_code=404, detail=text(language, "apiError.notFound"))
    if isinstance(exc, CompileError):
        return HTTPException(status_code=422, detail={"message": text(language, "apiError.templateInvalid"), "code": exc.code, "node_id": exc.node_id, "detail": exc.detail})
    if isinstance(exc, TemplateStateError):
        return HTTPException(status_code=422, detail=text(language, str(exc)))
    if isinstance(exc, ValueError):
        key = _VALUE_ERRORS.get(str(exc), "apiError.invalidBlock")
        return HTTPException(status_code=422, detail=text(language, key, detail=str(exc)))
    raise exc


def render_error(user: CurrentUser, exc: DocumentRenderError) -> HTTPException:
    language = _lang(user)
    if exc.key == "error.block":
        return HTTPException(status_code=422, detail={"message": text(language, "error.block", block=exc.block_label or ""), "node_id": exc.node_id})
    if exc.key == "error.timeout":
        return HTTPException(status_code=503, detail=text(language, "error.timeout"))
    if exc.key == "error.busy":
        return HTTPException(status_code=503, detail=text(language, "error.busy"))
    return HTTPException(status_code=500, detail=text(language, "error.render"))


def check_preview_rights(user: CurrentUser, body: DocumentRequest) -> None:
    """Studio-Vorschau: ungespeicherte Vorlage/Revision nur mit Bearbeitungsrecht,
    ungespeichertes Brand-Profil nur mit Brand-Recht."""
    if body.content is not None or body.revision_id is not None:
        permissions.require_edit(user)
    if body.brand_tokens is not None:
        permissions.require_brand(user)


# ── Export und Vorschau ─────────────────────────────────────────────────────


class DocumentExportRead(BaseModel):
    id: uuid.UUID
    document_type: str
    title: str | None
    version_label: str | None
    # Kurz-ID und Prüf-Link, wie sie im PDF stehen
    short_id: str
    verify_url: str
    language: str | None
    template_id: uuid.UUID | None = None
    template_name: str | None = None
    template_system_key: str | None = None
    template_revision: int | None = None
    content_hash: str | None = None
    design_hash: str | None = None
    generated_file_id: uuid.UUID | None
    content_url: str | None
    created_at: datetime
    # Klassifizierung (K8): wirksame Stufe; ab «vertraulich» Download nur verschlüsselt
    classification: int = 1


def export_read(db: Session, export: DocumentExport) -> DocumentExportRead:
    stored = db.get(StoredFile, export.stored_file_id) if export.stored_file_id else None
    template = db.get(DocumentTemplate, export.template_id) if export.template_id else None
    revision = db.get(DocumentTemplateRevision, export.template_revision_id) if export.template_revision_id else None
    return DocumentExportRead(
        id=export.public_id,
        document_type=export.document_type,
        title=export.title,
        version_label=export.version_label,
        short_id=document_service.short_document_id(export.public_id),
        # Exporte vor 1.2.0 (bzw. ohne Prüf-Domain) tragen die zentrale Prüfseite
        verify_url=(export.options_json or {}).get("verify_url") or f"{settings.verify_base_url}?id={export.public_id}",
        language=export.language,
        template_id=template.public_id if template else None,
        template_name=template.name if template else None,
        template_system_key=template.system_key if template else None,
        template_revision=revision.revision_no if revision else None,
        content_hash=export.content_hash,
        design_hash=export.design_hash,
        generated_file_id=stored.public_id if stored else None,
        content_url=f"/api/stored-files/{stored.public_id}/content" if stored else None,
        created_at=export.created_at,
        classification=max(
            content_access.effective_level(export.classification, export.classification_min),
            protected_download.download_level(db, stored.id) if stored else 0,
        ),
    )


class DocumentRenderJobRead(BaseModel):
    """PDF-Auftrag (Migration 0150). status: queued | running | done | failed. Bei done steht der
    Export in export, bei failed die kuratierte Fehlerantwort (wie früher die Route) in error."""

    id: uuid.UUID
    status: str
    export: DocumentExportRead | None = None
    error_status: int | None = None
    error: Any = None
    created_at: datetime


def _render_job_read(db: Session, job) -> DocumentRenderJobRead:
    export = db.get(DocumentExport, job.export_id) if job.export_id is not None else None
    return DocumentRenderJobRead(
        id=job.id,
        status=job.status,
        export=export_read(db, export) if export is not None else None,
        error_status=job.error_status,
        error=job.error,
        created_at=job.created_at,
    )


def _audit_render(db: Session, user: CurrentUser, job, export_id: int) -> None:
    """Gleicher Audit-Eintrag wie beim fertigen Auftrag im job-worker (document_render_jobs)."""
    from app.services.audit_service import AuditService

    export = db.get(DocumentExport, export_id)
    if export is None:
        return
    AuditService().log(
        db,
        action="document.render",
        actor=user,
        tenant_id=job.tenant_id,
        entity_type="document_export",
        entity_id=export.id,
        details={
            "document_type": export.document_type,
            "version": export.version_label,
            "protocol_id": job.request_json.get("protocol_id"),
            "template_id": job.request_json.get("template_id"),
        },
    )


@router.post("/documents/render", response_model=DocumentRenderJobRead, status_code=202)
async def render_document(body: DocumentRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """PDF-Export als Auftrag (Concurrency-Audit CONC-003/-004, Nutzerentscheid «Job mit
    Benachrichtigung»): Rechte, Existenz und Vorlage werden hier sofort geprüft (prepare ohne
    Typst, danach zurückgerollt), das Rendern übernimmt der job-worker. Der Client fragt
    GET /documents/render-jobs/{id} ab."""
    permissions.require_export(user)

    def validate_and_enqueue() -> DocumentRenderJobRead:
        reused_export_id: int | None = None
        savepoint = db.begin_nested()
        try:
            prepared = document_service.prepare(db, user, user.current_tenant_id, body, defer_missing=True)
            protocol_id = prepared.protocol.id if prepared.protocol is not None else None
            # Abgeschlossenes Protokoll mit finalem PDF: sofort liefern statt über den job-worker
            # (der würde dasselbe PDF nach erneuter Vorbereitung zurückgeben, der Nutzer sah so bei
            # jedem «PDF öffnen» die Ladeseite). Leserecht hat prepare() eben geprüft; ein PDF pro
            # Protokollstand, dasselbe für alle Leser (1.14). Die Regeln für Sprache/Vorlage/
            # Optionen/Titel sind dieselben wie im Worker (_reuse_closed_export).
            reused = document_service.reuse_closed_export(db, user, body, prepared)
            reused_export_id = reused.export.id if reused is not None else None
            if reused is None:
                # Neues PDF nur mit allen Datenrechten des Inhalts (1.14, «alles oder nichts»)
                document_service.ensure_complete(prepared)
        finally:
            if savepoint.is_active:
                savepoint.rollback()
        request_json = body.model_dump(mode="json", exclude_unset=True)
        if reused_export_id is not None:
            job = document_render_jobs.record_reused(
                db, tenant_id=user.current_tenant_id, user_id=user.user_id,
                request_json=request_json, protocol_id=protocol_id, export_id=reused_export_id,
            )
            _audit_render(db, user, job, reused_export_id)
            return _render_job_read(db, job)
        job = document_render_jobs.enqueue(
            db, tenant_id=user.current_tenant_id, user_id=user.user_id,
            request_json=request_json, protocol_id=protocol_id,
        )
        return _render_job_read(db, job)

    try:
        return await run_in_threadpool(validate_and_enqueue)
    except (DocumentPermissionError, DocumentNotFoundError, ValueError) as exc:
        raise http_error(user, exc) from exc


@router.get("/documents/render-jobs/{job_id}", response_model=DocumentRenderJobRead)
def get_render_job(job_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Stand eines eigenen PDF-Auftrags (fremde und fehlende: 404)."""
    permissions.require_export(user)
    job = document_render_jobs.get_job(db, job_id, tenant_id=user.current_tenant_id, user_id=user.user_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Not found")
    return _render_job_read(db, job)


class DiagnosticRead(BaseModel):
    node_id: str | None
    severity: str
    code: str
    detail: str = ""


class NodeBoxRead(BaseModel):
    node_id: str
    page: int
    x: float
    y: float
    width: float
    height: float


class PreviewRead(BaseModel):
    pages: list[str]
    page_count: int
    diagnostics: list[DiagnosticRead]
    template_id: uuid.UUID | None = None
    template_source: str | None = None
    design_hash: str | None = None
    # Nur mit node_boxes=true: wo jeder Knoten steht (Seite ab 1, x/y/Breite/Höhe in pt) und die
    # Seitengrösse in pt; Bausteine einer Sitzungsvorlage als «source:<schlüssel>»
    node_boxes: list[NodeBoxRead] | None = None
    page_size: tuple[float, float] | None = None
    # Fehlende Datenrechte (1.14): die Vorschau zeigt Platzhalter, ein PDF oder Export entstünde
    # nicht - gleicher Inhalt wie die 403-Antwort des Exports (permissions.missing_access_detail)
    missing_access: dict[str, Any] | None = None


async def _until_disconnected(request: Request) -> None:
    while not await request.is_disconnected():
        await asyncio.sleep(0.25)


@router.post("/documents/preview", response_model=PreviewRead)
async def preview_document(
    body: DocumentRequest,
    request: Request,
    max_pages: int = Query(default=4, ge=1, le=20),
    node_boxes: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    permissions.require_view(user)
    check_preview_rights(user, body)
    # Bricht der Browser die Vorschau ab (neuere Eingabe, Dialog geschlossen), wartet der Server
    # nicht weiter: noch wartende Renders entfallen ganz (TYPST-005).
    render = asyncio.ensure_future(document_service.preview(db, user, user.current_tenant_id, body, max_pages=max_pages, with_node_boxes=node_boxes))  # loop-ok: preview lagert DB-Arbeit selbst aus
    watcher = asyncio.ensure_future(_until_disconnected(request))
    try:
        await asyncio.wait({render, watcher}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        watcher.cancel()
    if not render.done():
        render.cancel()
        return Response(status_code=499)
    try:
        result = render.result()
    except DocumentRenderError as exc:
        raise render_error(user, exc) from exc
    except (DocumentPermissionError, DocumentNotFoundError, ValueError) as exc:
        raise http_error(user, exc) from exc
    return PreviewRead(
        pages=["data:image/png;base64," + base64.b64encode(page).decode("ascii") for page in result.pages],
        page_count=result.page_count,
        diagnostics=[DiagnosticRead(**item.as_dict()) for item in result.diagnostics],
        template_id=result.template_id,
        template_source=result.template_source,
        design_hash=result.design_hash,
        node_boxes=[NodeBoxRead(**box) for box in result.node_boxes] if result.node_boxes is not None else None,
        page_size=result.page_size,
        missing_access=permissions.missing_access_detail(_lang(user), result.missing, pdf=True) if result.missing else None,
    )


PREVIEW_PDF_LIMIT_PER_MINUTE = 10
# Ganzes PDF im API-Prozess: zusätzlich je Organisation begrenzen
PREVIEW_PDF_TENANT_LIMIT_PER_MINUTE = 30


@router.post("/documents/preview/pdf")
async def preview_document_pdf(body: DocumentRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«PDF herunterladen» in der Vorschau des Studios (1.14, Entscheid 9.12.2026).

    Beispieldaten: frei für alle, die die Vorschau sehen dürfen. Echte Daten: dieselben Rechte wie
    der normale Export (``require_export`` und «alles oder nichts»: alle Datenrechte des Inhalts,
    Entwurf eines Protokolls nur mit Bearbeitungsrecht, 1.14), immer mit Wasserzeichen «Entwurf» (nicht abwählbar), ohne
    Register-Eintrag und ohne Version - auditiert wie ein Export (``document.preview_pdf``). Als echte
    Daten gilt auch ``data_mode="sample"`` mit Protokoll oder Sitzungsvorlage: dann kommen Traktanden,
    Inhalte und Kopfdaten aus der echten Sitzung (Security-Review P2)."""
    permissions.require_view(user)
    check_preview_rights(user, body)
    real_data = body.data_mode == "data" or body.protocol_id is not None or body.protocol_template_id is not None
    if real_data:
        permissions.require_export(user)
        body = body.model_copy(update={"options": body.options.model_copy(update={"watermark": "on"})})
    await run_in_threadpool(
        enforce_rate_limit, f"document-preview-pdf:{user.user_id}", limit=PREVIEW_PDF_LIMIT_PER_MINUTE, period_seconds=60, fail_open=True
    )
    await run_in_threadpool(
        enforce_rate_limit, f"document-preview-pdf-tenant:{user.current_tenant_id}", limit=PREVIEW_PDF_TENANT_LIMIT_PER_MINUTE, period_seconds=60, fail_open=True
    )
    try:
        result = await document_service.preview_pdf(db, user, user.current_tenant_id, body, real_data=real_data)
    except DocumentRenderError as exc:
        raise render_error(user, exc) from exc
    except (DocumentPermissionError, DocumentNotFoundError, ValueError) as exc:
        raise http_error(user, exc) from exc
    if real_data and protected_download.requires_encryption(result.level):
        # Klassifizierung K8: vertrauliche Inhalte nie als unverschlüsseltes Vorschau-PDF - das
        # erzeugte PDF steht im Exportverlauf zum verschlüsselten Download bereit
        raise HTTPException(
            status_code=409,
            detail={"code": "export_encryption_required", "message": text(_lang(user), "apiError.previewPdfConfidential")},
        )
    if real_data:

        def record() -> None:
            audit.log(
                db,
                action="document.preview_pdf",
                actor=user,
                details={
                    "document_type": result.document_type,
                    "protocol_id": str(result.protocol_id) if result.protocol_id else None,
                    "template_id": str(result.template_id) if result.template_id else None,
                    "unsaved": body.content is not None,
                    "data_mode": body.data_mode,
                    "session_template_id": str(body.protocol_template_id) if body.protocol_template_id else None,
                    "watermark": "draft",
                },
            )
            db.commit()

        await run_in_threadpool(record)
    return Response(
        content=result.pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{result.filename}"', "Cache-Control": "no-store"},
    )


class CanvasRead(BaseModel):
    """Werte für die Arbeitsfläche des Designers (service.canvas)."""

    hints: dict[str, Any]
    brand: dict[str, Any]
    numbering: bool
    # Schlüssel <node_id>@<instanz> → SVG als data-URL
    snippets: dict[str, str]
    # Rand oben/unten je Ausschnitt in mm (die Arbeitsfläche zieht ihn ab)
    snippet_pad: float
    diagnostics: list[DiagnosticRead]


@router.post("/documents/preview/canvas", response_model=CanvasRead)
async def preview_canvas(
    body: DocumentRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Nur für den Designer: aufgelöste Texte und Ausschnitte statt ganzer Seiten."""
    permissions.require_view(user)
    if body.content is None:
        raise http_error(user, ValueError("previewOnly"))
    check_preview_rights(user, body)
    work = asyncio.ensure_future(document_service.canvas(db, user, user.current_tenant_id, body))  # loop-ok: canvas lagert DB-Arbeit selbst aus
    watcher = asyncio.ensure_future(_until_disconnected(request))
    try:
        await asyncio.wait({work, watcher}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        watcher.cancel()
    if not work.done():
        work.cancel()
        return Response(status_code=499)
    try:
        result = work.result()
    except (DocumentPermissionError, DocumentNotFoundError, ValueError) as exc:
        raise http_error(user, exc) from exc
    return CanvasRead(
        hints=result.hints,
        brand=result.brand,
        numbering=result.numbering,
        snippets={key: "data:image/svg+xml;base64," + base64.b64encode(svg).decode("ascii") for key, svg in result.snippets.items()},
        snippet_pad=result.snippet_pad,
        diagnostics=[DiagnosticRead(**item.as_dict()) for item in result.diagnostics],
    )


class FormatExportRequest(DocumentRequest):
    format: Literal["csv", "xlsx", "ics", "markdown"] = "csv"
    # Im Export-Dialog abgewählte Spalten (Spaltenköpfe in der Dokumentsprache)
    exclude_columns: list[Annotated[str, StringConstraints(max_length=200)]] = Field(default_factory=list, max_length=100)
    # CSV/XLSX enthalten fast immer Personendaten (Namen in Pendenzen, Bussen, Anwesenheit,
    # Organisatoren von Terminen) und gehen deshalb standardmässig als Excel-Datei mit diesem
    # Passwort raus (SECURITY-RULES §4.4) - auch bei «CSV», weil reiner Text kein Passwort tragen
    # kann. Im Body, nie in der URL. ICS (nur Termine ohne Personen) und Markdown (wird nur in die
    # Zwischenablage kopiert, keine Datei) brauchen keins.
    password: str | None = Field(None, min_length=12, max_length=200)
    # Standard an. Abwählen ist eine bewusste Entscheidung im Export-Dialog und wird auditiert
    # (Ausnahme zu SECURITY-RULES §4.4, Entscheid 2026-11-13).
    encrypt: bool = True
    # Art der Verschlüsselung: «excel» (Standard) = Excel-Datei mit Passwort, öffnet ohne
    # Zusatzsoftware in Excel/Numbers/LibreOffice, auch bei CSV; «zip» = AES-256-ZIP, CSV bleibt CSV,
    # braucht aber 7-Zip, Keka oder WinRAR (Windows-Explorer und macOS können kein AES-ZIP).
    encryption: Literal["excel", "zip"] = "excel"


class ExportColumnsRead(BaseModel):
    columns: list[str]


# Dateiexporte mit Personendaten: standardmässig verschlüsselt (FormatExportRequest.password/encrypt)
ENCRYPTED_FORMATS = frozenset({"csv", "xlsx"})

_FORMAT_TYPES = {
    "csv": ("text/csv; charset=utf-8", "csv"),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
    "ics": ("text/calendar; charset=utf-8", "ics"),
    "markdown": ("text/markdown; charset=utf-8", "md"),
}


def _format_tables(prepared, exclude_columns: list[str]) -> list[tuple[str, list[list[str]]]]:
    """Tabellen für CSV/Excel: Termin-Dokumente im Importformat aller Felder (1.15), sonst die
    Tabellen der Vorlage."""
    if extra_formats.is_event_data_export(prepared):
        return extra_formats.event_data_tables(prepared, exclude_columns=exclude_columns)
    return extra_formats.all_tables(
        prepared.compiled.blocks, prepared.compiled.data, prepared.compiled.data["strings"], exclude_columns=exclude_columns
    )


@router.post("/documents/export")
def export_document_format(body: FormatExportRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """CSV/XLSX aus den Tabellen, ICS aus den Termin-Komponenten, Markdown aus den
    Aufgaben-Komponenten der aufgelösten Vorlage - immer aus den fachlichen Daten."""
    permissions.require_export(user)
    if body.format in ENCRYPTED_FORMATS and body.encrypt and not body.password:
        raise http_error(user, ValueError("passwordRequired"))
    request = DocumentRequest.model_validate(body.model_dump(exclude={"format", "exclude_columns", "password", "encrypt", "encryption"}))
    savepoint = db.begin_nested()
    try:
        prepared = document_service.prepare(db, user, user.current_tenant_id, request)
        if body.format in ("csv", "xlsx"):
            tables = _format_tables(prepared, body.exclude_columns)
            # «Excel mit Passwort» macht aus CSV eine Excel-Datei (Text kann kein Passwort tragen)
            as_excel = body.format == "xlsx" or (body.encrypt and body.encryption == "excel")
            content = extra_formats.to_xlsx(tables) if as_excel else extra_formats.to_csv(tables)
        elif body.format == "ics":
            content = extra_formats.ics_content(prepared)
        else:
            content = extra_formats.markdown_content(prepared, exclude_columns=body.exclude_columns)
    except (DocumentPermissionError, DocumentNotFoundError, ValueError) as exc:
        raise http_error(user, exc, pdf=False) from exc
    finally:
        if savepoint.is_active:
            savepoint.rollback()
    if protected_download.requires_encryption(int(prepared.level or 0)) and not (body.format in ENCRYPTED_FORMATS and body.encrypt and body.password):
        # Klassifizierung K8: vertrauliche Dokumente verlassen hocX nur verschlüsselt - kein
        # Abwählen, kein ICS/Text (Ausnahme SECURITY-RULES 4.4 gilt nur bis «intern»)
        raise HTTPException(
            status_code=409,
            detail={"code": "export_encryption_required", "message": text(_lang(user), "apiError.exportEncryptionRequired")},
        )
    media_type, extension = _FORMAT_TYPES[body.format]
    filename = f"{document_service._filename(prepared.meta.title, None)[:-4]}.{extension}"
    encrypted = body.format in ENCRYPTED_FORMATS and body.encrypt
    if encrypted and body.encryption == "zip":
        try:
            content = encrypt_single(filename, content, body.password or "")
        except ValueError as exc:
            raise http_error(user, ValueError("passwordRequired")) from exc
        filename, media_type = f"{filename}.zip", "application/zip"
    elif encrypted:
        try:
            content = extra_formats.encrypt_xlsx(content, body.password or "")
        except ValueError as exc:
            raise http_error(user, exc) from exc
        media_type, extension = _FORMAT_TYPES["xlsx"]
        filename = f"{filename.rsplit('.', 1)[0]}.{extension}"
    audit.log(
        db, action=f"document.export_{body.format}", actor=user,
        details={
            "document_type": prepared.document_type, "encrypted": encrypted, "encryption": body.encryption if encrypted else None,
            "level": int(prepared.level or 0),
        },
    )
    return Response(content=content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{filename}"'})


class ExportPreviewTable(BaseModel):
    title: str
    rows: list[list[str]]
    total_rows: int


class ExportPreviewRead(BaseModel):
    tables: list[ExportPreviewTable] = Field(default_factory=list)
    text: str | None = None


_PREVIEW_ROWS = 100


@router.post("/documents/export/preview", response_model=ExportPreviewRead)
def export_document_preview(body: FormatExportRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Vorschau für CSV/Excel (Tabellen, höchstens 100 Zeilen je Tabelle) und Text (Markdown) im
    Export-Dialog. Gleiche Prüfung und gleiche Daten wie POST /documents/export, aber nur zur
    Anzeige: kein Download, deshalb wie die PDF-Vorschau ohne Audit-Eintrag (sonst entstünde
    bei jeder Filteränderung einer). Der eigentliche Export bleibt auditiert."""
    permissions.require_export(user)
    if body.format == "ics":
        raise HTTPException(status_code=422, detail="Keine Vorschau für Kalenderdateien")
    request = DocumentRequest.model_validate(body.model_dump(exclude={"format", "exclude_columns", "password", "encrypt", "encryption"}))
    savepoint = db.begin_nested()
    try:
        prepared = document_service.prepare(db, user, user.current_tenant_id, request)
        if body.format == "markdown":
            result = ExportPreviewRead(text=extra_formats.markdown_content(prepared, exclude_columns=body.exclude_columns).decode("utf-8"))
        else:
            tables = _format_tables(prepared, body.exclude_columns)
            result = ExportPreviewRead(
                tables=[ExportPreviewTable(title=title, rows=rows[: _PREVIEW_ROWS + 1], total_rows=max(len(rows) - 1, 0)) for title, rows in tables]
            )
    except (DocumentPermissionError, DocumentNotFoundError, ValueError) as exc:
        raise http_error(user, exc, pdf=False) from exc
    finally:
        if savepoint.is_active:
            savepoint.rollback()
    return result


@router.post("/documents/export/columns", response_model=ExportColumnsRead)
def export_document_columns(body: DocumentRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Spalten, die der Export-Dialog zum An- und Abwählen anbietet: Spaltenköpfe aller Tabellen
    (CSV/Excel) plus die Felder des Markdown-Exports, in der Dokumentsprache."""
    permissions.require_export(user)
    savepoint = db.begin_nested()
    try:
        prepared = document_service.prepare(db, user, user.current_tenant_id, body)
        strings = prepared.compiled.data["strings"]
        if extra_formats.is_event_data_export(prepared):
            columns = extra_formats.event_data_tables(prepared)[0][1][0]
        else:
            columns = extra_formats.column_labels(prepared.compiled.blocks, prepared.compiled.data, strings)
        doc_type = DOCUMENT_TYPES.get(prepared.document_type)
        if doc_type is not None and "markdown" in doc_type.formats:
            columns += [label for label in extra_formats.markdown_columns(strings) if label not in columns]
    except (DocumentPermissionError, DocumentNotFoundError, ValueError) as exc:
        raise http_error(user, exc, pdf=False) from exc
    finally:
        if savepoint.is_active:
            savepoint.rollback()
    return ExportColumnsRead(columns=columns)


@router.get("/documents/exports", response_model=list[DocumentExportRead])
def list_document_exports(
    protocol_id: uuid.UUID | None = None,
    document_type: str | None = Query(default=None, max_length=40),
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0, le=MAX_QUERY_OFFSET),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    permissions.require_view(user)
    statement = select(DocumentExport).where(DocumentExport.tenant_id == user.current_tenant_id)
    if protocol_id is not None:
        internal = public_id_service.resolve_internal_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
        if internal is None:
            raise HTTPException(status_code=404, detail=text(_lang(user), "apiError.notFound"))
        access_service.ensure_can_read_protocol(db, user, internal, detail=text(_lang(user), "apiError.notFound"))
        statement = statement.where(DocumentExport.protocol_id == internal)
    elif access_service.is_restricted_reader(db, user):
        statement = statement.where(DocumentExport.created_by == user.user_id)
    elif (read_scope := access_service.protocol_read_scope(db, user)) is not None:
        # Exporte eines Protokolls nur, wenn das Protokoll lesbar ist (wie protocol_visibility:
        # ohne meetings.read_drafts nur abgeschlossene, mit Lesekreis nur für Mitglieder) - sonst
        # zeigte die Liste Titel und Prüf-ID von Entwurfsexporten (Nachtlauf 2026-11-18).
        statement = statement.where(or_(DocumentExport.protocol_id.is_(None), read_scope.readable(DocumentExport.protocol_id)))
    # Gleiche Regeln wie AccessService.export_file_allows (1.14, ein PDF pro Protokollstand):
    # - Protokoll-PDF: das finale PDF abgeschlossener Protokolle für alle Leser, PDFs aus der
    #   Entwurfszeit nur für Personen mit Bearbeitungsrecht und den Datenrechten des Inhalts
    # - andere Exporte mit Protokollbezug: eigene, fremde nur mit den Datenrechten ihres Inhalts
    # - ohne Protokollbezug: eigene, fremde zusätzlich nur, wenn die Person alle Personen-, Bussen-
    #   und Protokolldaten sieht (exports_are_complete) - sonst stünde z. B. die Mitgliederliste
    #   mit E-Mail-Adressen für die Kasse zum Download bereit
    # Eingeschränkte bzw. persönliche Fassungen aus der Zeit vor 1.14 nie (legacy_variant_clause).
    from sqlalchemy import not_

    non_protocol_ok = document_service.export_access_clause(user, protocol=False) if document_service.exports_are_complete(db, user) else false()
    protocol_pdf_ok = or_(document_service.closed_protocol_export_clause(db, user), document_service.draft_protocol_export_clause(db, user))
    variant = DocumentExport.options_json.contains({"variant": True})
    # Klassifizierung (K3): Exporte mit Protokollbezug, deren Datenmarken ausserhalb des Protokolls
    # «vertraulich» sind, nur mit dieser Clearance (wie export_file_allows / document_level)
    from app.documents.permissions import CONFIDENTIAL_PROTOCOL_EXPORT_TAGS

    clearance = content_access.clearance_for(user, "app")
    protocol_marks_ok = true()
    if clearance.max_level < content_access.CONFIDENTIAL:
        options = DocumentExport.options_json
        protocol_marks_ok = and_(
            *(not_(options.contains({"access": [tag]})) for tag in sorted(CONFIDENTIAL_PROTOCOL_EXPORT_TAGS)),
            *(not_(and_(options.contains({"tenant_wide": True}), options.contains({"access": [tag]}))) for tag in ("finance",)),
        )
    access_ok = or_(
        and_(DocumentExport.protocol_id.is_not(None), DocumentExport.document_type == "protocol", not_(variant), protocol_pdf_ok, protocol_marks_ok),
        and_(
            DocumentExport.protocol_id.is_not(None), protocol_marks_ok, or_(DocumentExport.document_type != "protocol", variant),
            # Altbestand vor Version 3 zählt als «todos» (permissions.may_read_protocol_context_export)
            or_(DocumentExport.created_by == user.user_id, document_service.export_access_clause(user, protocol=False)),
        ),
        and_(
            DocumentExport.protocol_id.is_(None), or_(DocumentExport.created_by == user.user_id, non_protocol_ok),
            # Klassifizierung (K3): Stufe des Exports höchstens die Clearance (wie export_file_allows)
            content_access.effective_level_expr(DocumentExport) <= clearance.max_level,
        ),
    )
    statement = statement.where(not_(document_service.legacy_variant_clause()), access_ok)
    if document_type:
        statement = statement.where(DocumentExport.document_type == document_type)
    exports = db.scalars(statement.order_by(DocumentExport.created_at.desc(), DocumentExport.id.desc()).offset(offset).limit(limit))
    return [export_read(db, export) for export in exports]


# ── Dokumenteinstellungen des Mandanten ─────────────────────────────────────


class DocumentSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    language: str | None = None


@router.get("/document-settings", response_model=DocumentSettings)
def get_document_settings(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_view(user)
    tenant = db.get(Tenant, user.current_tenant_id)
    return DocumentSettings(language=tenant_document_language(tenant))


@router.patch("/document-settings", response_model=DocumentSettings)
def update_document_settings(body: DocumentSettings, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Seit 1.16 gilt für Dokumente die Sprache der Organisation (Einstellungen › Organisation).
    Hier lässt sich nur noch eine ältere, abweichende Dokumentsprache zurücksetzen (``language: null``,
    Migration 1350); eine neue Dokumentsprache wird nicht mehr gesetzt."""
    require_permission(user, P.SETTINGS_MANAGE)
    if body.language is not None:
        raise HTTPException(status_code=422, detail=text(_lang(user), "apiError.invalidBlock", detail="language"))
    tenant = db.get(Tenant, user.current_tenant_id)
    previous = tenant.document_language
    if previous is None:
        return DocumentSettings(language=tenant_document_language(tenant))
    tenant.document_language = None
    db.commit()
    audit.log(db, action="document_settings.update", actor=user, details={"language": None, "previous": previous})
    return DocumentSettings(language=tenant_document_language(tenant))


# ── Auswahlquellen für die Parameterformulare ───────────────────────────────


class SourceOption(BaseModel):
    # Meist eine public_id; Spalten einer Liste haben ihren Spalten-Key (list_column.key)
    id: uuid.UUID | str
    label: str
    detail: str | None = None


SOURCES = {
    "participants", "protocols", "protocol_elements", "protocol_blocks", "images", "cycles", "templates", "lists", "list_columns",
    "list_choice_options", "events", "finance_accounts",
}


@router.get("/documents/sources/{source}", response_model=list[SourceOption])
def list_source_options(
    source: str,
    protocol_id: uuid.UUID | None = None,
    list_id: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Optionen für Referenzfelder (``x-source`` im Katalog-Schema), mandantengebunden und mit
    denselben Rechten wie die Blöcke, die sie füllen."""
    from app.documents.context import format_date
    from app.models import CycleConfig, Event, FinanceAccount, ListDefinition, Participant, ProtocolElement, ProtocolElementBlock, Template

    require_permission(user, P.MEETINGS_READ)
    tenant_id = user.current_tenant_id
    if source not in SOURCES:
        raise HTTPException(status_code=404, detail=text(_lang(user), "apiError.notFound"))
    if source == "participants":
        # Wie GET /participants: die Personenliste nur für Teilnehmerpflege und Protokollführung
        # (E-12, vorher für jeden Leser).
        require_any_permission(user, P.PARTICIPANTS_MANAGE, P.MEETINGS_EDIT)
        rows = db.scalars(select(Participant).where(Participant.tenant_id == tenant_id, Participant.is_active.is_(True)).order_by(Participant.display_name))
        return [SourceOption(id=row.public_id, label=row.display_name) for row in rows]
    if source == "protocols":
        # Sichtbarkeit in der Abfrage (Audit 07, C7): vorher die 300 neuesten des Mandanten und
        # danach je Zeile can_read_protocol - ein eingeschränkter Leser mit nur älteren
        # Protokollen bekam eine leere Auswahl. Regel wie AccessService.protocol_visibility.
        conditions = [Protocol.tenant_id == tenant_id]
        read_scope = access_service.protocol_read_scope(db, user)
        if read_scope is not None:
            # inkl. Lesekreise (K2)
            conditions.append(read_scope.condition(Protocol))
        rows = db.scalars(select(Protocol).where(*conditions).order_by(Protocol.protocol_date.desc()).limit(300))
        return [
            SourceOption(id=row.public_id, label=row.title or row.protocol_number, detail=f"{row.protocol_number} · {format_date(row.protocol_date)}")
            for row in rows
        ]
    if source in ("protocol_elements", "protocol_blocks"):
        internal = public_id_service.resolve_internal_id(db, Protocol, protocol_id, tenant_id=tenant_id) if protocol_id else None
        # Nicht lesbares Protokoll (z. B. Entwurf ohne meetings.read_drafts) wie ein unbekanntes:
        # leere Auswahl statt 403 (kein Existenz-Orakel, SECURITY-RULES 1.6).
        if internal is None or not access_service.can_read_protocol(db, user, internal):
            return []
        elements = list(db.scalars(select(ProtocolElement).where(ProtocolElement.protocol_id == internal).order_by(ProtocolElement.sort_index)))
        if source == "protocol_elements":
            return [SourceOption(id=element.public_id, label=element.section_name_snapshot) for element in elements]
        # Alle Blöcke des Protokolls in einer Abfrage statt einer je Element (C7).
        element_by_id = {element.id: element for element in elements}
        blocks = db.scalars(
            select(ProtocolElementBlock)
            .where(ProtocolElementBlock.protocol_element_id.in_(list(element_by_id)))
            .order_by(ProtocolElementBlock.sort_index)
        ) if element_by_id else []
        order = {element.id: index for index, element in enumerate(elements)}
        ordered = sorted(blocks, key=lambda block: (order[block.protocol_element_id], block.sort_index))
        return [
            SourceOption(
                id=block.public_id,
                label=block.block_title_snapshot or block.title_snapshot,
                detail=element_by_id[block.protocol_element_id].section_name_snapshot,
            )
            for block in ordered
        ]
    if source == "images":
        # Wie der Bild-Baustein (AccessService.ensure_can_read_stored_file): Dateien ausserhalb
        # lesbarer Protokolle nur mit photos.read - vorher bekam jeder Leser die Namen aller Bilder
        # des Mandanten (Nachtlauf 2026-11-18, dokumente/rechte); meetings.read_drafts öffnet seit
        # 1.15 keine Fotos ausserhalb von Protokollen mehr (F-153, Entscheid E3 a).
        require_permission(user, P.PHOTOS_READ)
        if access_service.is_restricted_reader(db, user):
            return []
        rows = db.scalars(
            select(StoredFile)
            .where(StoredFile.tenant_id == tenant_id, StoredFile.mime_type.like("image/%"), StoredFile.scan_status == "clean")
            .order_by(StoredFile.created_at.desc())
            .limit(300)
        )
        return [SourceOption(id=row.public_id, label=row.original_name) for row in rows]
    if source == "cycles":
        # Hauptzyklus zuerst: die Auswahl im Document Studio übernimmt den ersten Eintrag als Vorgabe
        rows = db.scalars(select(CycleConfig).where(CycleConfig.tenant_id == tenant_id).order_by(CycleConfig.is_primary.desc(), CycleConfig.name))
        return [SourceOption(id=row.public_id, label=row.name) for row in rows]
    if source == "templates":
        readable = access_service.readable_template_ids(db, user)
        conditions = [Template.tenant_id == tenant_id, Template.status == "active"]
        if readable is not None:
            conditions.append(Template.id.in_(list(readable)))
        rows = db.scalars(select(Template).where(*conditions).order_by(Template.name))
        return [SourceOption(id=row.public_id, label=row.name) for row in rows]
    if source == "lists":
        # Wie die Listen-API und der Block list_table: nur Schreibende.
        require_permission(user, P.MEETINGS_EDIT)
        from app.services import list_classification

        # 1.18, P5: vertrauliche Listen nur mit Stufe (sonst fehlen sie ganz)
        rows = db.scalars(select(ListDefinition).where(
            ListDefinition.tenant_id == tenant_id, ListDefinition.is_active.is_(True), list_classification.visible_clause(user),
        ).order_by(ListDefinition.name))
        return [SourceOption(id=row.public_id, label=row.name) for row in rows]
    if source == "list_columns":
        # Spalten der gewählten Liste (Gruppieren, Sortieren, Filtern, sichtbare Spalten)
        require_permission(user, P.MEETINGS_EDIT)
        definition = public_id_service.get_by_public_id(db, ListDefinition, list_id, tenant_id=tenant_id) if list_id else None
        if definition is None or not _list_visible(user, definition):
            return []
        from app.services import list_columns

        return [SourceOption(id=column.key, label=column.title) for column in list_columns.columns_of(definition)]
    if source == "list_choice_options":
        # Optionen der Auswahl-Spalten der gewählten Liste (Filter «Option», 1.17 L3): ID der Option,
        # Text, Spaltentitel als Zusatz
        require_permission(user, P.MEETINGS_EDIT)
        definition = public_id_service.get_by_public_id(db, ListDefinition, list_id, tenant_id=tenant_id) if list_id else None
        if definition is None or not _list_visible(user, definition):
            return []
        from app.services import field_values, list_columns

        return [
            SourceOption(id=option["id"], label=option["label"], detail=column.title)
            for column in list_columns.columns_of(definition) if column.value_type == field_values.CHOICE
            for option in field_values.options_of(column.config_json)
        ]
    if source == "events":
        # K6: Dokumente enthalten nur Termine bis «intern» (providers/events.tenant_events)
        rows = db.scalars(select(Event).where(
            event_read_scope(user).clause(), effective_level_expr(Event) <= INTERNAL_LEVEL, Event.is_session_marker.is_(False),
        ).order_by(Event.event_date.desc()).limit(500))
        return [SourceOption(id=row.public_id, label=row.title, detail=format_date(row.event_date)) for row in rows]
    require_permission(user, P.FINANCES_READ)
    rows = db.scalars(select(FinanceAccount).where(FinanceAccount.tenant_id == tenant_id).order_by(FinanceAccount.name))
    return [SourceOption(id=row.public_id, label=row.name) for row in rows]


def _list_visible(user: CurrentUser, definition) -> bool:
    """Vertrauliche Liste (1.18, P5) nur mit Stufe - sonst wie unbekannt."""
    from app.services import list_classification

    return list_classification.can_see(user, definition)
