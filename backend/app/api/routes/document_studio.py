"""Document Studio: Template Library, Visual Designer (Entwürfe, Revisionen, Veröffentlichung),
Brand Studio (Brand-Profile, Assets), wiederverwendbare Komponenten, Zuweisungen, Katalog.

Rechte siehe app/documents/permissions.py. Jede ID wird mandantengebunden aufgelöst;
Systemvorlagen sind für Mandanten nur lesbar. Fehler: kuratierte Meldungen (documentPdf
``apiError.*``), Konflikte beim Autosave als HTTP 409 mit aktueller ``lock_version``.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import threading
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.routes.documents import http_error, render_error
from app.core.features_generated import F
from app.core.config import settings
from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, load_role_permissions
from app.documents import assets as asset_service
from app.documents import brand_service, examples, permissions, session_design, template_service, tenant_logo
from app.documents.appearance import DESIGN_KEYS
from app.documents import service as document_service
from app.core.error_log import record_system_error
from app.documents.brand import BRAND_PRESETS, BrandTokens, color_references
from app.documents.builtin_fonts import builtin_font_file_names
from app.documents.compiler import validate_template
from app.documents.catalog import FINE_DOCUMENT_TYPES
from app.documents.components import catalog_payload
from app.documents.context import DocumentNotFoundError, DocumentPermissionError
from app.documents.layout import LayoutJson, LayoutValidationError, TemplateContent, layout_error_of, parse_content
from app.documents.renderer import FONTS_DIR, PRIORITY_THUMBNAIL, DocumentRenderError, get_renderer
from app.documents.strings import normalize_language, text
from app.models import (
    AppUser,
    DocumentAsset,
    DocumentBrand,
    DocumentBrandRevision,
    DocumentComponent,
    DocumentTemplate,
    DocumentTemplateAssignment,
    DocumentTemplateRevision,
    Protocol,
    Template,
)
from app.services import public_id_service
from app.services.access_service import AccessService
from app.services.audit_service import AuditService
from app.core.offload import run_coroutine_in_thread

router = APIRouter()
audit = AuditService()


def _lang(user: CurrentUser) -> str:
    return normalize_language(user.preferred_language)


def _not_found(user: CurrentUser) -> HTTPException:
    return HTTPException(status_code=404, detail=text(_lang(user), "apiError.notFound"))


def _curated(user: CurrentUser, key: str, status: int = 422) -> HTTPException:
    return HTTPException(status_code=status, detail=text(_lang(user), key))


def _conflict(user: CurrentUser, lock_version: int, *, db: Session | None = None, updated_by: int | None = None, updated_at: datetime | None = None) -> HTTPException:
    """409 der optimistischen Sperre. Mit ``db`` zusätzlich wer/wann (Studio P3, Zustand 18):
    ``updated_at`` des aktuellen Stands und ``updated_by_name`` nur, wenn die Person zum selben
    Mandanten gehört und selbst Vorlagen bearbeiten darf (``_studio_colleague_name``)."""
    detail: dict[str, Any] = {"message": text(_lang(user), "apiError.conflict"), "lock_version": lock_version}
    if db is not None:
        detail["updated_at"] = updated_at.isoformat() if updated_at is not None else None
        detail["updated_by_name"] = _studio_colleague_name(db, user, updated_by)
    return HTTPException(status_code=409, detail=detail)


def _studio_colleague_name(db: Session, user: CurrentUser, user_id: int | None) -> str | None:
    """Anzeigename der Person, die den Stand zuletzt geändert hat - nur für ein aktives Konto im
    Mandanten des Aufrufers mit Studio-Zugriff (``templates.edit``, wer Entwürfe speichern kann).
    Sonst ``None`` (gelöschtes Konto, Plattform-Wartung, inzwischen entzogenes Recht): der Dialog
    zeigt dann nur die Zeit. Keine Personendaten aus anderen Mandanten, kein Konto-Orakel."""
    if user_id is None:
        return None
    row = db.scalar(select(AppUser).where(AppUser.id == user_id, AppUser.tenant_id == user.current_tenant_id))
    if row is None or not row.is_active:
        return None
    granted, _roles = load_role_permissions(db, row.id)
    if P.TEMPLATES_EDIT.value not in granted:
        return None
    return row.display_name or None


def _validation_error(user: CurrentUser, exc: Exception) -> HTTPException:
    layout_error = layout_error_of(exc)
    if layout_error is not None:
        exc = layout_error
    if isinstance(exc, LayoutValidationError):
        return HTTPException(status_code=422, detail={"message": text(_lang(user), "apiError.templateInvalid"), "code": exc.code, "node_id": exc.node_id, "detail": exc.detail})
    if isinstance(exc, ValidationError):
        errors = exc.errors()
        first = errors[0] if errors else {}
        return HTTPException(status_code=422, detail={"message": text(_lang(user), "apiError.templateInvalid"), "code": "schema", "location": [str(part) for part in first.get("loc", [])], "detail": first.get("msg", "")})
    return http_error(user, exc)


def _user_name(db: Session, user_id: int | None) -> str | None:
    if user_id is None:
        return None
    row = db.get(AppUser, user_id)
    return row.display_name if row is not None else None


# ── Fähigkeiten und Katalog ──────────────────────────────────────────────────


@router.get("/document-studio/capabilities")
def get_capabilities(user: CurrentUser = Depends(get_current_user), db: Session = Depends(get_db)) -> dict[str, Any]:
    permissions.require_view(user)
    # complete_exports: Exporte enthalten alle Daten; sonst warnt das Frontend vor dem Export und
    # nennt die fehlenden Berechtigungen (eingeschränkte Fassung, siehe documents/service.py prepare)
    missing = document_service.missing_export_permissions(db, user)
    return {**permissions.capabilities(user), "complete_exports": not missing, "missing_export_permissions": missing}


# Mitgelieferte Schriften der Dokument-Engine für die Arbeitsfläche des Designers (dieselben
# Dateien wie im Typst-Compile, damit Zeilenumbrüche und Breiten übereinstimmen). Nur diese
# festen Dateinamen, nie ein Pfad aus der Anfrage.
# Nur Dateien der mitgelieferten Schriften (feste Liste, kein Pfad aus der Anfrage)
_BUILTIN_FONT_FILES = builtin_font_file_names()


@router.get("/document-studio/fonts/{file_name}")
def get_builtin_font(file_name: str, user: CurrentUser = Depends(get_current_user)) -> Response:
    permissions.require_view(user)
    if file_name not in _BUILTIN_FONT_FILES:
        raise _not_found(user)
    path = FONTS_DIR / file_name
    if not path.is_file():
        raise _not_found(user)
    return Response(content=path.read_bytes(), media_type="font/ttf", headers={"Cache-Control": "private, max-age=86400"})


def _fines_on(user: CurrentUser) -> bool:
    """Bussen wirksam (Abo + Organisationsschalter, core/fines_switch.py), lesend genügt."""
    return user.has_feature(F.FINES, write=False)


@router.get("/document-studio/catalog")
def get_studio_catalog(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    permissions.require_view(user)
    # Bussen aus (Abo oder Organisationsschalter): keine Bussen-Bausteine anbieten
    payload = catalog_payload(fines=_fines_on(user))
    brand = brand_service.ensure_default_brand(db, user.current_tenant_id)
    tokens = brand_service.tokens_of(brand_service.current_revision(db, brand))
    payload["color_references"] = color_references(tokens)
    from app.documents.brand import BUILTIN_FONTS

    fonts = list(BUILTIN_FONTS.values())
    fonts += [row.font_family for row in asset_service.list_assets(db, user.current_tenant_id, kind="font") if row.font_family and row.font_family not in fonts]
    payload["fonts"] = fonts
    payload["brand_presets"] = list(BRAND_PRESETS)
    db.commit()
    return payload


# ── Vorlagen ─────────────────────────────────────────────────────────────────


class RevisionRead(BaseModel):
    id: uuid.UUID
    revision_no: int
    status: str
    lock_version: int
    brand_mode: str
    schema_version: int
    note: str | None
    created_at: datetime
    updated_at: datetime
    published_at: datetime | None
    created_by_name: str | None = None
    published_by_name: str | None = None


def _revision_read(db: Session, revision: DocumentTemplateRevision | None, names: dict[int, str] | None = None) -> RevisionRead | None:
    if revision is None:
        return None
    name = (lambda user_id: names.get(user_id) if user_id is not None else None) if names is not None else (lambda user_id: _user_name(db, user_id))
    return RevisionRead(
        id=revision.public_id,
        revision_no=revision.revision_no,
        status=revision.status,
        lock_version=revision.lock_version,
        brand_mode=revision.brand_mode,
        schema_version=revision.schema_version,
        note=revision.note,
        created_at=revision.created_at,
        updated_at=revision.updated_at,
        published_at=revision.published_at,
        created_by_name=name(revision.created_by),
        published_by_name=name(revision.published_by),
    )


class SessionTemplateRef(BaseModel):
    id: uuid.UUID
    name: str


class TemplateRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    document_type: str
    variant: str | None
    category: str
    origin: str
    system_key: str | None
    source_system_key: str | None = None
    status: str
    editable: bool
    is_default: bool
    brand_id: uuid.UUID | None
    published_revision: RevisionRead | None
    draft_revision: RevisionRead | None
    created_at: datetime
    updated_at: datetime
    # Gestaltung, die allein zu einer Sitzungsvorlage gehört (Vorlagen-Editor)
    session_template_id: uuid.UUID | None = None
    session_template_name: str | None = None
    # Sitzungsvorlagen, deren Protokoll/Einladung/Traktandenliste diese Gestaltung verwenden
    # (eigene Zuweisung oder Standard); bei Kopien die Gestaltung, von der sie abstammen
    used_in: list[SessionTemplateRef] = Field(default_factory=list)
    source_template_name: str | None = None
    # Herkunft aus dem Katalog: übernommenes Design (examples) bzw. Systemvorlage der Kopie
    catalog_key: str | None = None
    # Kopie einer Systemvorlage, deren Katalog-Fassung inzwischen neuer ist: deren Nummer
    update_revision_no: int | None = None
    # Exporte der letzten zwölf Monate und letzter Export überhaupt
    export_count: int = 0
    last_export_at: datetime | None = None
    # Wird nicht verwendet und lässt sich archivieren («Aufräumen»)
    cleanup_candidate: bool = False
    # Feste Sprache der veröffentlichten Fassung (Vorbelegung im Export-Dialog); None = keine
    language: str | None = None


class TemplateDetail(TemplateRead):
    content: dict[str, Any]
    working_revision_id: uuid.UUID | None
    diagnostics: list[dict[str, Any]] = Field(default_factory=list)


@dataclass
class _Prefetched:
    """Vorab geladene Bezüge für viele Vorlagen (Bibliothek, STUDIO-015)."""

    brands: dict[int, DocumentBrand]
    sources: dict[int, DocumentTemplate]
    published: dict[int, DocumentTemplateRevision]
    owners: dict[int, Template]
    drafts: dict[int, DocumentTemplateRevision]
    names: dict[int, str]
    usage: dict[int, list[Template]]
    source_published: dict[int, DocumentTemplateRevision] = field(default_factory=dict)
    exports: dict[int, tuple[int, datetime | None]] = field(default_factory=dict)
    cleanup: set[int] = field(default_factory=set)


def _prefetch(db: Session, user: CurrentUser, templates: list[DocumentTemplate]) -> _Prefetched:
    def by_id(model, ids):
        ids = {item for item in ids if item}
        return {row.id: row for row in db.scalars(select(model).where(model.id.in_(ids)))} if ids else {}

    published = by_id(DocumentTemplateRevision, (template.published_revision_id for template in templates))
    template_ids = [template.id for template in templates]
    drafts = {
        row.template_id: row
        for row in db.scalars(
            select(DocumentTemplateRevision).where(DocumentTemplateRevision.template_id.in_(template_ids), DocumentTemplateRevision.status == "draft")
        )
    } if template_ids else {}
    user_ids = {user_id for revision in (*published.values(), *drafts.values()) for user_id in (revision.created_by, revision.published_by) if user_id}
    names = dict(db.execute(select(AppUser.id, AppUser.display_name).where(AppUser.id.in_(user_ids))).all()) if user_ids else {}
    owner_ids = template_service.session_owners(db, template_ids)
    # Eingeschränkte Leser sehen nur Namen ihrer eigenen Sitzungsvorlagen (wie bei ``used_in``)
    readable = AccessService().readable_template_ids(db, user)
    if readable is not None:
        owner_ids = {template_id: owner_id for template_id, owner_id in owner_ids.items() if owner_id in readable}
    owner_templates = by_id(Template, owner_ids.values())
    sources = by_id(DocumentTemplate, (template.source_template_id for template in templates))
    tenant_ids = [template.id for template in templates if template.tenant_id == user.current_tenant_id]
    # Aufräum-Kandidaten nur für Personen, die archivieren dürfen (vollständige Verwendung)
    cleanup = {item.id for item in template_service.cleanup_candidates(db, user.current_tenant_id)} if tenant_ids and user.can(P.TEMPLATES_EDIT) and permissions.capabilities(user)["publish_templates"] else set()
    return _Prefetched(
        brands=by_id(DocumentBrand, (template.brand_id for template in templates)),
        sources=sources,
        source_published=by_id(DocumentTemplateRevision, (source.published_revision_id for source in sources.values())),
        exports=template_service.export_stats(db, user.current_tenant_id, tenant_ids),
        cleanup=cleanup,
        published=published,
        owners={template_id: owner_templates[owner_id] for template_id, owner_id in owner_ids.items() if owner_id in owner_templates},
        drafts=drafts,
        names=names,
        usage=template_service.design_usage(db, user.current_tenant_id, visible_session_ids=readable) if any(template.document_type in template_service.SESSION_DOCUMENT_TYPES for template in templates) else {},
    )


def _design_usage(db: Session, user: CurrentUser) -> dict[int, list[Template]]:
    """Verwendung der Sitzungsgestaltungen; eingeschränkte Leser sehen nur ihre Sitzungsvorlagen."""
    return template_service.design_usage(db, user.current_tenant_id, visible_session_ids=AccessService().readable_template_ids(db, user))


def _template_read(
    db: Session, user: CurrentUser, template: DocumentTemplate, defaults: dict[str, int] | None = None, prefetched: _Prefetched | None = None,
) -> TemplateRead:
    defaults = defaults if defaults is not None else template_service.default_template_ids(db, user.current_tenant_id)
    if prefetched is None:
        prefetched = _prefetch(db, user, [template])
    brand = prefetched.brands.get(template.brand_id) if template.brand_id else None
    source = prefetched.sources.get(template.source_template_id) if template.source_template_id else None
    owner = prefetched.owners.get(template.id)
    return TemplateRead(
        id=template.public_id,
        name=template.name,
        description=template.description,
        document_type=template.document_type,
        variant=template.variant,
        category=template.category,
        origin=template.origin,
        system_key=template.system_key,
        source_system_key=source.system_key if source is not None else None,
        status=template.status,
        editable=template.tenant_id == user.current_tenant_id and user.can(P.TEMPLATES_EDIT),
        is_default=defaults.get(template.document_type) == template.id,
        brand_id=brand.public_id if brand is not None else None,
        published_revision=_revision_read(db, prefetched.published.get(template.published_revision_id), prefetched.names),
        draft_revision=_revision_read(db, prefetched.drafts.get(template.id), prefetched.names),
        created_at=template.created_at,
        updated_at=template.updated_at,
        session_template_id=owner.public_id if owner is not None else None,
        session_template_name=owner.name if owner is not None else None,
        used_in=[SessionTemplateRef(id=session.public_id, name=session.name) for session in prefetched.usage.get(template.id, [])],
        source_template_name=source.name if source is not None else None,
        catalog_key=template.catalog_key,
        update_revision_no=_update_revision_no(template, source, prefetched),
        export_count=prefetched.exports.get(template.id, (0, None))[0],
        last_export_at=prefetched.exports.get(template.id, (0, None))[1],
        cleanup_candidate=template.id in prefetched.cleanup,
        language=_fixed_language(prefetched.published.get(template.published_revision_id)),
    )


def _fixed_language(revision: DocumentTemplateRevision | None) -> str | None:
    """Feste Sprache einer Revision (``settings.language``) ohne den ganzen Inhalt zu validieren."""
    settings = (revision.content_json or {}).get("settings") if revision is not None else None
    language = settings.get("language") if isinstance(settings, dict) else None
    return normalize_language(language) if isinstance(language, str) and language.strip() else None


def _update_revision_no(template: DocumentTemplate, source: DocumentTemplate | None, prefetched: _Prefetched) -> int | None:
    """Neuere Katalog-Fassung einer übernommenen Systemvorlage («Update v3»)."""
    if source is None or source.tenant_id is not None or template.tenant_id is None or source.published_revision_id is None:
        return None
    if template.source_revision_id == source.published_revision_id:
        return None
    latest = prefetched.source_published.get(source.published_revision_id)
    return latest.revision_no if latest is not None else None


def _sees_drafts(user: CurrentUser) -> bool:
    """Entwürfe (Arbeitsstand) sehen nur Personen, die Vorlagen bearbeiten dürfen; alle anderen
    sehen die veröffentlichte Revision - wie bei der Vorschau mit ``revision_id``."""
    return permissions.capabilities(user)["edit_templates"]


def _visible_revision(db: Session, user: CurrentUser, template: DocumentTemplate) -> DocumentTemplateRevision | None:
    return template_service.working_revision(db, template) if _sees_drafts(user) else template_service.published_revision(db, template)


def _visible_revision_by_id(db: Session, user: CurrentUser, template: DocumentTemplate, revision_id: uuid.UUID) -> DocumentTemplateRevision | None:
    revision = template_service.get_revision(db, template, revision_id)
    if revision is not None and revision.status == "draft" and not _sees_drafts(user):
        return None
    return revision


def _template_detail(db: Session, user: CurrentUser, template: DocumentTemplate, *, diagnostics: list[Any] | None = None) -> TemplateDetail:
    base = _template_read(db, user, template)
    working = _visible_revision(db, user, template)
    content = template_service.revision_content(working) if working is not None else TemplateContent()
    if diagnostics is None:
        diagnostics = validate_template(db, template.tenant_id or user.current_tenant_id, content, document_type=template.document_type)
    return TemplateDetail(
        **base.model_dump(),
        content=content.model_dump(mode="json"),
        working_revision_id=working.public_id if working is not None else None,
        diagnostics=[item.as_dict() for item in diagnostics],
    )


def _template_or_404(db: Session, user: CurrentUser, template_id: uuid.UUID) -> DocumentTemplate:
    template = template_service.get_template(db, user.current_tenant_id, template_id)
    if template is None:
        raise _not_found(user)
    return template


def _editable_template(db: Session, user: CurrentUser, template_id: uuid.UUID) -> DocumentTemplate:
    permissions.require_edit(user)
    template = _template_or_404(db, user, template_id)
    if template.tenant_id != user.current_tenant_id:
        raise _curated(user, "apiError.systemTemplate", 403)
    return template


@router.get("/document-templates", response_model=list[TemplateRead])
def list_document_templates(
    document_type: str | None = Query(default=None, max_length=40),
    include_archived: bool = False,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    permissions.require_view(user)
    defaults = template_service.default_template_ids(db, user.current_tenant_id)
    templates = template_service.list_templates(db, user.current_tenant_id, document_type=document_type, include_archived=include_archived)
    if not _fines_on(user):
        # Bussen aus: Vorlagen des Dokumenttyps «Bussen» ausblenden (bleiben gespeichert)
        templates = [template for template in templates if template.document_type not in FINE_DOCUMENT_TYPES]
    prefetched = _prefetch(db, user, templates)
    return [_template_read(db, user, template, defaults, prefetched) for template in templates]


class TemplateCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=160)
    document_type: str = Field(..., max_length=40)
    description: str | None = Field(None, max_length=600)
    # Ausgangspunkt: Kopie einer bestehenden Vorlage (System oder eigene); leer = leere Vorlage
    from_template_id: uuid.UUID | None = None
    content: LayoutJson | None = None


@router.post("/document-templates", response_model=TemplateDetail, status_code=201)
def create_document_template(body: TemplateCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_design(user)
    permissions.require_edit(user)
    try:
        if body.from_template_id is not None:
            source = _template_or_404(db, user, body.from_template_id)
            template, _revision = template_service.duplicate_template(db, user.current_tenant_id, source, name=body.name, user_id=user.user_id)
            if body.description is not None:
                template.description = body.description
        else:
            content = TemplateContent.model_validate(body.content) if body.content is not None else None
            template, _revision = template_service.create_template(db, user.current_tenant_id, name=body.name, document_type=body.document_type, description=body.description, content=content, user_id=user.user_id)
        db.commit()
    except (ValidationError, LayoutValidationError) as exc:
        db.rollback()
        raise _validation_error(user, exc) from exc
    except ValueError as exc:
        db.rollback()
        raise http_error(user, exc) from exc
    audit.log(db, action="document_template.create", actor=user, entity_type="document_template", entity_id=template.id, details={"document_type": template.document_type})
    return _template_detail(db, user, template)


@router.get("/document-templates/{template_id}", response_model=TemplateDetail)
def get_document_template(template_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_view(user)
    return _template_detail(db, user, _template_or_404(db, user, template_id))


class ProtocolStructureBlock(BaseModel):
    key: str
    title: str
    element_type: str
    element_type_id: int
    appearance_kinds: list[str]


class ProtocolStructureElement(BaseModel):
    id: uuid.UUID
    title: str
    blocks: list[ProtocolStructureBlock]


class ProtocolStructureRead(BaseModel):
    # Gehört die Gestaltung allein einer Sitzungsvorlage, lassen sich deren Bausteine einzeln
    # gestalten (DataBlockNode.block_appearance); sonst bleibt die Liste leer.
    owned: bool
    session_template_name: str | None = None
    elements: list[ProtocolStructureElement] = Field(default_factory=list)


@router.get("/document-templates/{template_id}/protocol-structure", response_model=ProtocolStructureRead)
def get_protocol_structure(template_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Traktanden und Bausteine der Sitzungsvorlage, der diese Gestaltung gehört (Designer)."""
    from app.documents.providers.protocol import session_template_structure

    permissions.require_view(user)
    template = _template_or_404(db, user, template_id)
    owner_id = template_service.session_owners(db, [template.id]).get(template.id)
    owner = db.get(Template, owner_id) if owner_id is not None else None
    # Fremde oder nicht lesbare Sitzungsvorlagen: wie ohne eigene Gestaltung
    if owner is None or owner.tenant_id != user.current_tenant_id or not AccessService().can_read_template(db, user, owner.id):
        return ProtocolStructureRead(owned=False)
    return ProtocolStructureRead(owned=True, session_template_name=owner.name, elements=session_template_structure(db, owner))


class TemplateMetaUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, max_length=160)
    description: str | None = Field(None, max_length=600)
    category: str | None = Field(None, max_length=60)
    brand_id: uuid.UUID | None = None
    clear_brand: bool = False


@router.patch("/document-templates/{template_id}", response_model=TemplateRead)
def update_document_template(template_id: uuid.UUID, body: TemplateMetaUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_design(user)
    template = _editable_template(db, user, template_id)
    brand: uuid.UUID | None | Literal["unset"] = None if body.clear_brand else (body.brand_id if body.brand_id is not None else "unset")
    if brand != "unset" and template.published_revision_id is not None:
        # Das Brand-Profil wirkt sofort auf Exporte der veröffentlichten Revision
        # (brand_mode=follow) - wie Veröffentlichen nur mit Veröffentlichungsrecht
        permissions.require_publish(user)
    try:
        template_service.update_template_meta(db, template, name=body.name, description=body.description, category=body.category, brand_id=brand, user_id=user.user_id)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise http_error(user, exc) from exc
    return _template_read(db, user, template)


@router.delete("/document-templates/{template_id}", status_code=204)
def delete_document_template(template_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    template = _editable_template(db, user, template_id)
    permissions.require_publish(user)
    try:
        template_service.delete_template(db, template)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise http_error(user, exc) from exc
    audit.log(db, action="document_template.delete", actor=user, details={"template_id": str(template_id)})
    return Response(status_code=204)


class DuplicateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=160)


@router.post("/document-templates/{template_id}/duplicate", response_model=TemplateDetail, status_code=201)
def duplicate_document_template(template_id: uuid.UUID, body: DuplicateBody, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_design(user)
    permissions.require_edit(user)
    source = _template_or_404(db, user, template_id)
    try:
        template, _revision = template_service.duplicate_template(db, user.current_tenant_id, source, name=body.name, user_id=user.user_id)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise http_error(user, exc) from exc
    audit.log(db, action="document_template.duplicate", actor=user, entity_type="document_template", entity_id=template.id, details={"source": str(template_id)})
    return _template_detail(db, user, template)


class DraftSave(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: LayoutJson
    # lock_version des Entwurfs, den der Designer zuletzt geladen hat (None = neuer Entwurf)
    lock_version: int | None = None
    brand_mode: Literal["follow", "pinned"] | None = None
    note: str | None = Field(None, max_length=300)


class DraftSaved(BaseModel):
    revision: RevisionRead
    diagnostics: list[dict[str, Any]]


@router.put("/document-templates/{template_id}/draft", response_model=DraftSaved)
def save_document_template_draft(template_id: uuid.UUID, body: DraftSave, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_design(user)
    """Autosave des Designers. Ungültiges JSON wird nie gespeichert (Schemaprüfung);
    fachliche Hinweise (unbekannte Bindung, fehlendes Asset …) kommen als Diagnosen zurück."""
    template = _editable_template(db, user, template_id)
    try:
        content = TemplateContent.model_validate(body.content)
        revision = template_service.save_draft(db, template, content, expected_lock_version=body.lock_version, user_id=user.user_id, brand_mode=body.brand_mode, note=body.note)
        db.commit()
    except template_service.TemplateConflictError as exc:
        db.rollback()
        raise _conflict(user, exc.current_lock_version, db=db, updated_by=exc.updated_by, updated_at=exc.updated_at) from exc
    except (ValidationError, LayoutValidationError) as exc:
        db.rollback()
        raise _validation_error(user, exc) from exc
    except ValueError as exc:
        db.rollback()
        raise http_error(user, exc) from exc
    diagnostics = validate_template(db, user.current_tenant_id, content, document_type=template.document_type)
    return DraftSaved(revision=_revision_read(db, revision), diagnostics=[item.as_dict() for item in diagnostics])


@router.delete("/document-templates/{template_id}/draft", response_model=TemplateDetail)
def discard_document_template_draft(template_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    template = _editable_template(db, user, template_id)
    try:
        template_service.discard_draft(db, template)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise http_error(user, exc) from exc
    return _template_detail(db, user, template)


class ValidateBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: LayoutJson
    document_type: str | None = Field(None, max_length=40)


@router.post("/document-templates/validate")
def validate_document_template(body: ValidateBody, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    permissions.require_view(user)
    try:
        content = TemplateContent.model_validate(body.content)
    except (ValidationError, LayoutValidationError) as exc:
        raise _validation_error(user, exc) from exc
    diagnostics = validate_template(db, user.current_tenant_id, content, document_type=body.document_type)
    return {"diagnostics": [item.as_dict() for item in diagnostics]}


class PublishBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(None, max_length=300)


@router.post("/document-templates/{template_id}/publish", response_model=TemplateDetail)
def publish_document_template(template_id: uuid.UUID, body: PublishBody, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_design(user)
    template = _editable_template(db, user, template_id)
    # Gestaltungen, die allein einer Sitzungsvorlage gehören, veröffentlichen auch Schreibende
    # (sie passen ihre Vorlage selbst an); alle übrigen nur Admins.
    if not template_service.session_owners(db, [template.id]):
        permissions.require_publish(user)
    try:
        revision = template_service.publish(db, template, user_id=user.user_id, note=body.note)
        db.commit()
    except template_service.TemplatePublishError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail={"message": text(_lang(user), "apiError.templateInvalid"), "diagnostics": [item.as_dict() for item in exc.diagnostics]}) from exc
    except ValueError as exc:
        db.rollback()
        raise http_error(user, exc) from exc
    audit.log(db, action="document_template.publish", actor=user, entity_type="document_template", entity_id=template.id, details={"revision": revision.revision_no})
    return _template_detail(db, user, template)


class ArchiveBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    archived: bool


@router.post("/document-templates/{template_id}/archive", response_model=TemplateRead)
def archive_document_template(template_id: uuid.UUID, body: ArchiveBody, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    template = _editable_template(db, user, template_id)
    permissions.require_publish(user)
    template_service.set_archived(db, template, body.archived, user_id=user.user_id)
    db.commit()
    audit.log(db, action="document_template.archive" if body.archived else "document_template.unarchive", actor=user, entity_type="document_template", entity_id=template.id)
    return _template_read(db, user, template)


class ArchiveUnusedBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    template_ids: list[uuid.UUID] = Field(..., min_length=1, max_length=500)


class ArchiveUnusedResult(BaseModel):
    archived: int


@router.post("/document-templates/archive-unused", response_model=ArchiveUnusedResult)
def archive_unused_document_templates(body: ArchiveUnusedBody, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Aufräumen: gewählte, nicht verwendete Vorlagen archivieren. Die Auswahl wird gegen die
    aktuellen Kandidaten geprüft - inzwischen verwendete oder fremde Vorlagen bleiben unberührt."""
    permissions.require_edit(user)
    permissions.require_publish(user)
    wanted = set(body.template_ids)
    targets = [template for template in template_service.cleanup_candidates(db, user.current_tenant_id) if template.public_id in wanted]
    for template in targets:
        template_service.set_archived(db, template, True, user_id=user.user_id)
    db.commit()
    for template in targets:
        audit.log(db, action="document_template.archive", actor=user, entity_type="document_template", entity_id=template.id, details={"cleanup": True})
    return ArchiveUnusedResult(archived=len(targets))


@router.get("/document-templates/{template_id}/revisions", response_model=list[RevisionRead])
def list_document_template_revisions(template_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_view(user)
    template = _template_or_404(db, user, template_id)
    drafts = _sees_drafts(user)
    return [_revision_read(db, revision) for revision in template_service.list_revisions(db, template) if drafts or revision.status != "draft"]


@router.get("/document-templates/{template_id}/revisions/{revision_id}")
def get_document_template_revision(template_id: uuid.UUID, revision_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)) -> dict[str, Any]:
    permissions.require_view(user)
    template = _template_or_404(db, user, template_id)
    revision = _visible_revision_by_id(db, user, template, revision_id)
    if revision is None:
        raise _not_found(user)
    return {"revision": _revision_read(db, revision).model_dump(mode="json"), "content": template_service.revision_content(revision).model_dump(mode="json")}


@router.post("/document-templates/{template_id}/revisions/{revision_id}/restore", response_model=TemplateDetail)
def restore_document_template_revision(template_id: uuid.UUID, revision_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_design(user)
    template = _editable_template(db, user, template_id)
    revision = template_service.get_revision(db, template, revision_id)
    if revision is None:
        raise _not_found(user)
    template_service.restore_revision(db, template, revision, user_id=user.user_id)
    db.commit()
    audit.log(db, action="document_template.restore", actor=user, entity_type="document_template", entity_id=template.id, details={"revision": revision.revision_no})
    return _template_detail(db, user, template)


@router.get("/document-templates/{template_id}/compare")
def compare_document_template_revisions(
    template_id: uuid.UUID,
    from_revision: uuid.UUID = Query(..., alias="from"),
    to_revision: uuid.UUID = Query(..., alias="to"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict[str, Any]:
    permissions.require_view(user)
    template = _template_or_404(db, user, template_id)
    old = _visible_revision_by_id(db, user, template, from_revision)
    new = _visible_revision_by_id(db, user, template, to_revision)
    if old is None or new is None:
        raise _not_found(user)
    return template_service.compare_revisions(template_service.revision_content(old), template_service.revision_content(new))


# Vorschaubilder der Bibliothek: Beispieldaten, erste Seite, kleine Auflösung. Zwei Ebenen
# (STUDIO-015): im Prozess (LRU) und auf Platte je Mandant, damit ein Neustart oder ein anderer
# Worker nicht jede Vorlage neu rendert. Der Schlüssel enthält Revision, Bearbeitungsstand und
# Brand-Revision - ein geänderter Stand erzeugt eine neue Datei, alte verdrängt das Limit.
_THUMBNAILS: OrderedDict[str, bytes] = OrderedDict()
_THUMBNAIL_LOCK = threading.Lock()
_THUMBNAIL_LIMIT = 300
_THUMBNAIL_FILES_PER_TENANT = 500
THUMBNAIL_DIR = "document_thumbnails"


def _thumbnail_file(tenant_id: int, key: str) -> Path:
    return Path(settings.storage_root) / THUMBNAIL_DIR / f"tenant-{tenant_id}" / f"{key}.png"


def _store_thumbnail_file(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Eindeutige Temp-Datei: zwei gleichzeitige Requests für dasselbe Thumbnail schreiben sonst
    # in dieselbe Datei.
    temp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
    temp.write_bytes(content)
    temp.replace(path)
    files = sorted(path.parent.glob("*.png"), key=lambda item: item.stat().st_mtime)
    for stale in files[: max(0, len(files) - _THUMBNAIL_FILES_PER_TENANT)]:
        stale.unlink(missing_ok=True)


def _cached_thumbnail(tenant_id: int, key: str) -> tuple[Path, bytes | None]:
    with _THUMBNAIL_LOCK:
        cached = _THUMBNAILS.get(key)
    disk_file = _thumbnail_file(tenant_id, key)
    if cached is None and disk_file.is_file():
        cached = disk_file.read_bytes()
        with _THUMBNAIL_LOCK:
            _THUMBNAILS[key] = cached
    return disk_file, cached


async def _render_thumbnail(db: Session, user: CurrentUser, key: str, disk_file: Path, request: document_service.DocumentRequest) -> bytes:
    """Erste Seite als kleines PNG rendern und im Speicher sowie auf der Platte ablegen."""

    def prepare_and_release():
        # Savepoint sofort zurückrollen und Transaktion beenden: keine Verbindung über den
        # Compile halten (CONC-003).
        savepoint = db.begin_nested()
        try:
            return document_service.prepare(db, user, user.current_tenant_id, request, preview=True)
        finally:
            if savepoint.is_active:
                savepoint.rollback()
            db.commit()

    try:
        prepared = await run_in_threadpool(prepare_and_release)
        output = await get_renderer().render(
            prepared.compiled.data, document_service.RenderAssets(files=prepared.compiled.files, fonts=prepared.compiled.fonts),
            fmt="png", max_pages=1, ppi=40, priority=PRIORITY_THUMBNAIL, tenant_id=user.current_tenant_id,
        )
    except DocumentRenderError as exc:
        raise render_error(user, exc) from exc
    except (DocumentPermissionError, DocumentNotFoundError, ValueError) as exc:
        raise http_error(user, exc) from exc
    content = output.pages[0] if output.pages else b""
    if content:
        await run_in_threadpool(_store_thumbnail_file, disk_file, content)
    with _THUMBNAIL_LOCK:
        _THUMBNAILS[key] = content
        while len(_THUMBNAILS) > _THUMBNAIL_LIMIT:
            _THUMBNAILS.popitem(last=False)
    return content


@router.get("/document-templates/{template_id}/thumbnail")
async def get_document_template_thumbnail(template_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_view(user)

    def resolve() -> tuple[str, Path, bytes | None, str, uuid.UUID, uuid.UUID]:
        # Synchrone DB- und Datei-Arbeit nicht im Event-Loop (CONC-001).
        template = _template_or_404(db, user, template_id)
        revision = _visible_revision(db, user, template)
        if revision is None:
            raise _not_found(user)
        brand_revision = template_service.resolve_brand_revision(db, user.current_tenant_id, template_service.ResolvedTemplate(template=template, revision=revision, source="explicit", brand_id=None))
        key = hashlib.sha256(f"{user.current_tenant_id}:{revision.id}:{revision.lock_version}:{brand_revision.id if brand_revision else 0}:{_lang(user)}".encode()).hexdigest()
        disk_file, cached = _cached_thumbnail(user.current_tenant_id, key)
        return key, disk_file, cached, template.document_type, template.public_id, revision.public_id

    key, disk_file, cached, document_type, template_public_id, revision_public_id = await run_in_threadpool(resolve)
    if cached is None:
        request = document_service.DocumentRequest(document_type=document_type, template_id=template_public_id, revision_id=revision_public_id, data_mode="sample", language=user.preferred_language)
        cached = await _render_thumbnail(db, user, key, disk_file, request)
    return Response(content=cached, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


# ── Gestaltungsbeispiele ─────────────────────────────────────────────────────


class ExampleRead(BaseModel):
    key: str
    document_type: str
    # Design (Grundstil), zu dem das Beispiel gehört: «signal» auch für «signal-todos»
    design: str


@router.get("/document-studio/examples", response_model=list[ExampleRead])
def list_design_examples(user: CurrentUser = Depends(get_current_user)):
    permissions.require_view(user)
    fines_on = _fines_on(user)
    return [
        ExampleRead(key=item.key, document_type=item.document_type, design=item.appearance)
        for item in sorted(examples.EXAMPLES, key=lambda item: item.sort_index)
        if fines_on or item.document_type not in FINE_DOCUMENT_TYPES
    ]


@router.get("/document-studio/examples/{example_key}/thumbnail")
async def get_design_example_thumbnail(
    example_key: str,
    brand_id: uuid.UUID | None = Query(default=None),
    variant: Literal["brand", "design"] = Query(default="brand"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Vorschaubild eines Designs: standardmässig im Erscheinungsbild der Organisation (Standard-
    profil oder ``brand_id``) mit Beispielinhalten gerendert und je Brand-Revision gecacht;
    ``variant=design`` liefert das mitgelieferte Bild im Beispiel-CD des Designs."""
    permissions.require_view(user)
    # Direkt (ohne FastAPI) aufgerufen stehen hier die Query-Defaults
    brand_id = brand_id if isinstance(brand_id, uuid.UUID) else None
    variant = variant if variant in ("brand", "design") else "brand"
    example = examples.get_example(example_key)
    if example is None:
        raise _not_found(user)
    if variant == "design":
        if not examples.thumbnail_path(example).is_file():
            raise _not_found(user)
        return Response(content=examples.thumbnail_path(example).read_bytes(), media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    def resolve() -> tuple[str, Path, bytes | None]:
        brand = brand_service.get_brand(db, user.current_tenant_id, brand_id) if brand_id is not None else brand_service.ensure_default_brand(db, user.current_tenant_id)
        if brand is None or (brand_id is not None and brand.archived_at is not None):
            raise _not_found(user)
        revision = brand_service.current_revision(db, brand)
        db.commit()
        key = hashlib.sha256(
            f"example:{user.current_tenant_id}:{example.key}:{examples.content_hash(example)}:{revision.id if revision else 0}:{_lang(user)}".encode()
        ).hexdigest()
        disk_file, cached = _cached_thumbnail(user.current_tenant_id, key)
        return key, disk_file, cached

    key, disk_file, cached = await run_in_threadpool(resolve)
    if cached is None:
        request = document_service.DocumentRequest(document_type=example.document_type, example_key=example.key, brand_id=brand_id, data_mode="sample", language=user.preferred_language)
        cached = await _render_thumbnail(db, user, key, disk_file, request)
    return Response(content=cached, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


class ExampleImport(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Name der neuen Vorlage und ihres Brand-Profils (übersetzter Beispielname aus dem Frontend)
    name: str = Field(..., min_length=1, max_length=120, pattern=r"\S")
    # Standard (1.13): die Vorlage erscheint im Erscheinungsbild der Organisation - dem
    # Standardprofil oder ``brand_id``. ``with_brand``: stattdessen das Beispiel-CD des Designs
    # (Bilder, Farben, Schrift) als eigenes, verknüpftes Brand-Profil mitnehmen.
    with_brand: bool = False
    brand_id: uuid.UUID | None = None


@router.post("/document-studio/examples/{example_key}/import", response_model=TemplateDetail, status_code=201)
async def import_design_example(example_key: str, body: ExampleImport, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    # Asset-Anlage (Virenscan) mischt awaits mit synchronen DB-Zugriffen: im Worker-Thread (CONC-001).
    return await run_coroutine_in_thread(_import_design_example_impl, example_key=example_key, body=body, db=db, user=user)


async def _import_design_example_impl(example_key: str, body: ExampleImport, db: Session, user: CurrentUser):  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    """Design aus dem Katalog übernehmen: eine eigene Vorlage, auf Wunsch mit dem CD des Designs
    als verknüpftem Brand-Profil."""
    # Eigene Vorlage (Dokument-Designer)
    permissions.require_design(user)
    # Ein Brand-Profil anlegen darf wie im Brand Studio nur, wer das Erscheinungsbild verwaltet
    if body.with_brand:
        permissions.require_brand(user)
    example = examples.get_example(example_key)
    if example is None:
        raise _not_found(user)
    chosen_brand = None
    if body.brand_id is not None and not body.with_brand:
        # Fremde/unbekannte Profile wie «nicht gefunden»; archivierte nicht neu verknüpfen
        chosen_brand = brand_service.get_brand(db, user.current_tenant_id, body.brand_id)
        if chosen_brand is None or chosen_brand.archived_at is not None:
            raise _not_found(user)
    try:
        template, brand = await examples.import_example(
            db, user.current_tenant_id, example, name=body.name, user_id=user.user_id, with_brand=body.with_brand,
            brand_id=chosen_brand.public_id if chosen_brand is not None and not chosen_brand.is_default else None,
        )
        db.commit()
    except asset_service.AssetValidationError as exc:
        db.rollback()
        raise _curated(user, str(exc)) from exc
    except (ValidationError, LayoutValidationError) as exc:
        db.rollback()
        raise _validation_error(user, exc) from exc
    except ValueError as exc:
        db.rollback()
        raise http_error(user, exc) from exc
    details = {"example": example.key}
    if brand is not None:
        details["brand_id"] = str(brand.public_id)
    audit.log(db, action="document_template.import_example", actor=user, entity_type="document_template", entity_id=template.id, details=details)
    return _template_detail(db, user, template)


# ── Gestaltung einer Sitzungsvorlage ─────────────────────────────────────────


class SessionDesignRead(BaseModel):
    document_type: str
    template_id: uuid.UUID
    template_name: str
    template_origin: str
    template_system_key: str | None = None
    # protocol_template | tenant_default | platform_default | fallback
    source: str
    # Gehört allein dieser Sitzungsvorlage (direkt bearbeitbar)
    owned: bool
    # Alle Sitzungsvorlagen, die diese Gestaltung verwenden (inkl. dieser)
    used_in: list[SessionTemplateRef] = Field(default_factory=list)
    # Tenant-Gestaltung (bearbeitbar), keine hocX-Vorlage
    editable: bool = False


def _session_template_or_404(db: Session, user: CurrentUser, template_id: uuid.UUID) -> Template:
    template = public_id_service.get_by_public_id(db, Template, template_id, tenant_id=user.current_tenant_id)
    # Eingeschränkte Leser sehen nur ihre zugewiesenen Vorlagen (gleiche Antwort wie «fehlt»)
    if template is None or not AccessService().can_read_template(db, user, template.id):
        raise _not_found(user)
    return template


def _session_design_read(user: CurrentUser, state: session_design.SessionDesignState) -> SessionDesignRead:
    """Gemeinsame Antwort für den Reiter PDF/Einladung und das Panel im Protokoll (D4)."""
    template = state.template
    return SessionDesignRead(
        document_type=state.document_type,
        template_id=template.public_id,
        template_name=template.name,
        template_origin=template.origin,
        template_system_key=template.system_key,
        source=state.resolved.source,
        owned=state.owned,
        used_in=[SessionTemplateRef(id=session.public_id, name=session.name) for session in state.used_in],
        editable=state.tenant_design and user.can(P.TEMPLATES_EDIT),
    )


@router.get("/document-studio/session-templates/{template_id}/designs", response_model=list[SessionDesignRead])
def list_session_designs(template_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Geltende Seitengestaltung je Sitzungsdokument (Protokoll, Einladung, Traktandenliste)."""
    permissions.require_view(user)
    session_template = _session_template_or_404(db, user, template_id)
    result: list[SessionDesignRead] = []
    usage = _design_usage(db, user)
    for document_type in template_service.SESSION_DOCUMENT_TYPES:
        try:
            state = session_design.session_design_state(db, user.current_tenant_id, session_template, document_type, usage=usage)
        except ValueError:
            continue
        result.append(_session_design_read(user, state))
    return result


class SessionDesignCustomize(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=160)


@router.post("/document-studio/session-templates/{template_id}/designs/{document_type}", response_model=TemplateDetail)
def customize_session_design(
    template_id: uuid.UUID, document_type: str, body: SessionDesignCustomize, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Eigene Gestaltung für diese Sitzungsvorlage anlegen (Kopie der geltenden)."""
    permissions.require_design(user)
    session_template = _session_template_or_404(db, user, template_id)
    try:
        template = template_service.customize_session_design(db, user.current_tenant_id, session_template, document_type, name=body.name, user_id=user.user_id)
        db.commit()
    except template_service.TemplatePublishError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail={"message": text(_lang(user), "apiError.templateInvalid"), "diagnostics": [item.as_dict() for item in exc.diagnostics]}) from exc
    except ValueError as exc:
        db.rollback()
        raise http_error(user, exc) from exc
    audit.log(db, action="document_template.customize_session", actor=user, entity_type="document_template", entity_id=template.id, details={"document_type": document_type, "session_template": str(template_id)})
    return _template_detail(db, user, template)


# ── «Design ändern» im Protokoll (Designer D4) ──────────────────────────────


class ProtocolDesignSection(BaseModel):
    id: str
    # Baustein des Einfach-Modus (simple.SIMPLE_BLOCKS), None = «Eigener Bereich»
    block: str | None
    enabled: bool


class ProtocolDesignRead(BaseModel):
    """Seitenpanel «Design ändern»: geltende Gestaltung des Protokolls (über seine Sitzungsvorlage),
    Ausgangsstand für Vorschau und Änderungen und was die Person damit tun darf."""

    protocol_id: uuid.UUID
    session_template: SessionTemplateRef
    design: SessionDesignRead
    # Offener Entwurf im Designer: keiner, eigener (wird mitveröffentlicht) oder fremder (sperrt)
    draft: Literal["none", "own", "shared", "foreign"]
    # «So übernehmen» auf die geltende Gestaltung (allein dieser Sitzungsvorlage bzw. mit settings.manage)
    can_apply: bool
    # «Nur für diese Sitzungsvorlage» (Kopie), solange die Gestaltung nicht schon allein ihr gehört
    can_customize: bool
    content: dict[str, Any]
    sections: list[ProtocolDesignSection]
    styles: list[str]
    brand_name: str | None
    # Farben des Erscheinungsbilds (Haupt-, Zweit-, Akzent-, Überschriftenfarbe)
    brand_colors: list[str]


class ProtocolDesignApply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Gestaltung, die das Panel geladen hat (hat sie inzwischen gewechselt: 409)
    template_id: uuid.UUID
    scope: Literal["design", "session"]
    changes: session_design.QuickChanges
    # Name der Kopie bei scope «session» (vom Frontend übersetzt)
    copy_name: str | None = Field(None, min_length=1, max_length=160)


def _protocol_session_or_404(db: Session, user: CurrentUser, protocol_id: uuid.UUID) -> tuple[Protocol, Template]:
    protocol = public_id_service.get_by_public_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
    # Wer das Protokoll nicht lesen darf, erfährt nicht, dass es existiert (gleiche Antwort wie «fehlt»)
    if protocol is None or not AccessService().can_read_protocol(db, user, protocol.id):
        raise _not_found(user)
    session_template = db.get(Template, protocol.template_id)
    if session_template is None or session_template.tenant_id != user.current_tenant_id or not AccessService().can_read_template(db, user, session_template.id):
        raise _not_found(user)
    return protocol, session_template


def _protocol_design_read(db: Session, user: CurrentUser, protocol: Protocol, session_template: Template) -> ProtocolDesignRead:
    state = session_design.session_design_state(db, user.current_tenant_id, session_template, "protocol", usage=_design_usage(db, user))
    content, _base = session_design.working_content(db, state.template, user.user_id)
    draft = state.draft_state(user.user_id)
    brand_revision = template_service.resolve_brand_revision(db, user.current_tenant_id, state.resolved)
    tokens = brand_service.tokens_of(brand_revision)
    brand = db.get(DocumentBrand, brand_revision.brand_id) if brand_revision is not None else None
    owned_here = state.owned and state.tenant_design
    return ProtocolDesignRead(
        protocol_id=protocol.public_id,
        session_template=SessionTemplateRef(id=session_template.public_id, name=session_template.name),
        design=_session_design_read(user, state),
        draft=draft,
        can_apply=state.tenant_design and (state.owned or user.can(P.SETTINGS_MANAGE)) and draft not in ("foreign", "shared"),
        can_customize=not owned_here,
        content=content.model_dump(mode="json"),
        sections=[ProtocolDesignSection(**item) for item in session_design.sections(content)],
        styles=list(DESIGN_KEYS),
        brand_name=brand_service.display_name(db, brand) if brand is not None else None,
        brand_colors=[tokens.colors.primary, tokens.colors.secondary, tokens.colors.accent, tokens.colors.heading],
    )


@router.get("/document-studio/protocols/{protocol_id}/design", response_model=ProtocolDesignRead)
def get_protocol_design(protocol_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Seitenpanel «Design ändern»: nur wer gestalten darf (templates.edit + document_designer)."""
    permissions.require_design(user)
    protocol, session_template = _protocol_session_or_404(db, user, protocol_id)
    try:
        return _protocol_design_read(db, user, protocol, session_template)
    except ValueError as exc:
        raise http_error(user, exc) from exc


@router.post("/document-studio/protocols/{protocol_id}/design", response_model=ProtocolDesignRead)
def apply_protocol_design(
    protocol_id: uuid.UUID, body: ProtocolDesignApply, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """«So übernehmen»: Stil, Farbe und Abschnitte der Gestaltung der Sitzungsvorlage ändern, prüfen
    und sofort veröffentlichen (Entscheid 10.12.2026; Regeln in documents/session_design.py)."""
    permissions.require_design(user)
    protocol, session_template = _protocol_session_or_404(db, user, protocol_id)
    expected = _template_or_404(db, user, body.template_id)
    try:
        target, copied = session_design.apply_to_session_design(
            db,
            user.current_tenant_id,
            session_template,
            "protocol",
            expected_template=expected,
            scope=body.scope,
            changes=body.changes,
            copy_name=body.copy_name,
            user_id=user.user_id,
            may_publish_shared=user.can(P.SETTINGS_MANAGE),
        )
        db.commit()
    except PermissionError as exc:
        db.rollback()
        raise _curated(user, "apiError.permission", 403) from exc
    except session_design.DesignConflictError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"message": text(_lang(user), str(exc)), "code": str(exc).removeprefix("apiError.")}) from exc
    except template_service.TemplatePublishError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail={"message": text(_lang(user), "apiError.templateInvalid"), "diagnostics": [item.as_dict() for item in exc.diagnostics]}) from exc
    except (ValidationError, LayoutValidationError) as exc:
        db.rollback()
        raise _validation_error(user, exc) from exc
    except ValueError as exc:
        db.rollback()
        raise http_error(user, exc) from exc
    audit.log(
        db,
        action="document_template.quick_apply",
        actor=user,
        entity_type="document_template",
        entity_id=target.id,
        details={"protocol": str(protocol_id), "session_template": str(session_template.public_id), "scope": body.scope, "copied": copied},
    )
    return _protocol_design_read(db, user, protocol, session_template)


# ── Zuweisungen ──────────────────────────────────────────────────────────────


class AssignmentRead(BaseModel):
    document_type: str
    protocol_template_id: uuid.UUID | None
    protocol_template_name: str | None
    template_id: uuid.UUID | None
    brand_id: uuid.UUID | None


def _assignment_read(db: Session, row: DocumentTemplateAssignment) -> AssignmentRead:
    protocol_template = db.get(Template, row.protocol_template_id) if row.protocol_template_id else None
    template = db.get(DocumentTemplate, row.document_template_id) if row.document_template_id else None
    brand = db.get(DocumentBrand, row.brand_id) if row.brand_id else None
    return AssignmentRead(
        document_type=row.document_type,
        protocol_template_id=protocol_template.public_id if protocol_template else None,
        protocol_template_name=protocol_template.name if protocol_template else None,
        template_id=template.public_id if template else None,
        brand_id=brand.public_id if brand else None,
    )


@router.get("/document-template-assignments", response_model=list[AssignmentRead])
def list_document_template_assignments(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_view(user)
    return [_assignment_read(db, row) for row in template_service.list_assignments(db, user.current_tenant_id)]


class AssignmentWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_type: str = Field(..., max_length=40)
    protocol_template_id: uuid.UUID | None = None
    template_id: uuid.UUID | None = None
    brand_id: uuid.UUID | None = None


@router.put("/document-template-assignments", response_model=AssignmentRead | None)
def set_document_template_assignment(body: AssignmentWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Standardvorlage (und optional Brand-Profil) je Dokumenttyp bzw. Protokollvorlage setzen;
    ohne Vorlage und Brand wird die Zuweisung entfernt."""
    permissions.require_publish(user)
    tenant_id = user.current_tenant_id
    template = _template_or_404(db, user, body.template_id) if body.template_id else None
    brand = brand_service.get_brand(db, tenant_id, body.brand_id) if body.brand_id else None
    if body.brand_id and brand is None:
        raise _not_found(user)
    protocol_template = None
    if body.protocol_template_id is not None:
        protocol_template = public_id_service.get_by_public_id(db, Template, body.protocol_template_id, tenant_id=tenant_id)
        if protocol_template is None:
            raise _not_found(user)
    try:
        row = template_service.set_assignment(db, tenant_id, document_type=body.document_type, template=template, brand=brand, protocol_template=protocol_template, user_id=user.user_id)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise http_error(user, exc) from exc
    audit.log(db, action="document_template.assign", actor=user, details={"document_type": body.document_type, "template_id": str(body.template_id) if body.template_id else None, "protocol_template_id": str(body.protocol_template_id) if body.protocol_template_id else None})
    return _assignment_read(db, row) if row is not None else None


# ── Brand-Profile ────────────────────────────────────────────────────────────


class BrandRead(BaseModel):
    id: uuid.UUID
    name: str
    # Standardprofil ohne eigenen Namen: ``name`` ist der aktuelle Organisationsname (1.13)
    name_follows_tenant: bool = False
    description: str | None
    is_default: bool
    archived: bool
    revision: int
    lock_version: int
    tokens: dict[str, Any]
    updated_at: datetime
    # Aktive eigene Vorlagen, die dieses Erscheinungsbild nutzen (Standard: auch alle ohne
    # eigenes Profil), und ob eine Zuweisung darauf verweist
    template_count: int = 0
    assigned: bool = False


def _brand_usage(db: Session, tenant_id: int) -> tuple[dict[int | None, int], set[int]]:
    """Vorlagen je Brand-Profil (``None`` = ohne eigenes Profil) und zugewiesene Profile."""
    counts = dict(
        db.execute(
            select(DocumentTemplate.brand_id, func.count(DocumentTemplate.id))
            .where(DocumentTemplate.tenant_id == tenant_id, DocumentTemplate.status == "active")
            .group_by(DocumentTemplate.brand_id)
        ).all()
    )
    assigned = set(
        db.scalars(
            select(DocumentTemplateAssignment.brand_id).where(DocumentTemplateAssignment.tenant_id == tenant_id, DocumentTemplateAssignment.brand_id.is_not(None))
        )
    )
    return counts, assigned


def _brand_read(db: Session, brand: DocumentBrand, usage: tuple[dict[int | None, int], set[int]] | None = None) -> BrandRead:
    counts, assigned = usage if usage is not None else _brand_usage(db, brand.tenant_id)
    return BrandRead(
        template_count=counts.get(brand.id, 0) + (counts.get(None, 0) if brand.is_default else 0),
        assigned=brand.id in assigned,
        id=brand.public_id,
        name=brand_service.display_name(db, brand),
        name_follows_tenant=brand.name_follows_tenant,
        description=brand.description,
        is_default=brand.is_default,
        archived=brand.archived_at is not None,
        revision=brand.current_revision,
        lock_version=brand.lock_version,
        tokens=brand_service.tokens_of(brand_service.current_revision(db, brand)).model_dump(mode="json"),
        updated_at=brand.updated_at,
    )


def _brand_or_404(db: Session, user: CurrentUser, brand_id: uuid.UUID) -> DocumentBrand:
    brand = brand_service.get_brand(db, user.current_tenant_id, brand_id)
    if brand is None:
        raise _not_found(user)
    return brand


def _brand_error(user: CurrentUser, exc: Exception) -> HTTPException:
    if isinstance(exc, brand_service.BrandConflictError):
        return _conflict(user, exc.current_lock_version)
    if isinstance(exc, ValidationError):
        return _validation_error(user, exc)
    if isinstance(exc, brand_service.BrandValidationError):
        return _curated(user, str(exc))
    return http_error(user, exc)


@router.get("/document-brands", response_model=list[BrandRead])
def list_document_brands(include_archived: bool = False, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_view(user)
    brand_service.ensure_default_brand(db, user.current_tenant_id)
    db.commit()
    usage = _brand_usage(db, user.current_tenant_id)
    return [_brand_read(db, brand, usage) for brand in brand_service.list_brands(db, user.current_tenant_id, include_archived=include_archived)]


class BrandCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(..., min_length=1, max_length=120)
    description: str | None = Field(None, max_length=600)
    preset: str | None = Field(None, max_length=40)
    from_brand_id: uuid.UUID | None = None
    tokens: dict[str, Any] | None = None
    is_default: bool = False


@router.post("/document-brands", response_model=BrandRead, status_code=201)
def create_document_brand(body: BrandCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_brand(user)
    try:
        if body.from_brand_id is not None:
            brand = brand_service.duplicate_brand(db, _brand_or_404(db, user, body.from_brand_id), name=body.name, user_id=user.user_id)
        else:
            tokens = BrandTokens.model_validate(body.tokens) if body.tokens is not None else None
            brand = brand_service.create_brand(db, user.current_tenant_id, name=body.name, tokens=tokens, preset=body.preset if body.preset in BRAND_PRESETS else None, description=body.description, is_default=body.is_default, user_id=user.user_id)
        db.commit()
    except (ValidationError, ValueError) as exc:
        db.rollback()
        raise _brand_error(user, exc) from exc
    audit.log(db, action="document_brand.create", actor=user, entity_type="document_brand", entity_id=brand.id)
    return _brand_read(db, brand)


@router.get("/document-brands/{brand_id}", response_model=BrandRead)
def get_document_brand(brand_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_view(user)
    return _brand_read(db, _brand_or_404(db, user, brand_id))


class BrandUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lock_version: int
    name: str | None = Field(None, max_length=120)
    description: str | None = Field(None, max_length=600)
    tokens: dict[str, Any] | None = None
    is_default: bool | None = None
    note: str | None = Field(None, max_length=300)
    # true: Name folgt wieder der Organisation; false: eigener Name (auch implizit durch ``name``)
    name_follows_tenant: bool | None = None


@router.patch("/document-brands/{brand_id}", response_model=BrandRead)
def update_document_brand(brand_id: uuid.UUID, body: BrandUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_brand(user)
    brand = _brand_or_404(db, user, brand_id)
    try:
        tokens = BrandTokens.model_validate(body.tokens) if body.tokens is not None else None
        brand_service.update_brand(db, brand, expected_lock_version=body.lock_version, name=body.name, description=body.description, tokens=tokens, is_default=body.is_default, note=body.note, user_id=user.user_id, name_follows_tenant=body.name_follows_tenant)
        db.commit()
    except (brand_service.BrandConflictError, ValidationError, ValueError) as exc:
        db.rollback()
        raise _brand_error(user, exc) from exc
    audit.log(db, action="document_brand.update", actor=user, entity_type="document_brand", entity_id=brand.id, details={"revision": brand.current_revision})
    return _brand_read(db, brand)


@router.post("/document-brands/{brand_id}/archive", response_model=BrandRead)
def archive_document_brand(brand_id: uuid.UUID, body: ArchiveBody, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_brand(user)
    brand = _brand_or_404(db, user, brand_id)
    try:
        brand_service.archive_brand(db, brand, archived=body.archived)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise _brand_error(user, exc) from exc
    return _brand_read(db, brand)


@router.delete("/document-brands/{brand_id}", status_code=204)
def delete_document_brand(brand_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_brand(user)
    brand = _brand_or_404(db, user, brand_id)
    try:
        brand_service.delete_brand(db, brand)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise _brand_error(user, exc) from exc
    audit.log(db, action="document_brand.delete", actor=user, details={"brand_id": str(brand_id)})
    return Response(status_code=204)


class BrandRevisionRead(BaseModel):
    id: uuid.UUID
    revision: int
    note: str | None
    created_at: datetime
    created_by_name: str | None


@router.get("/document-brands/{brand_id}/revisions", response_model=list[BrandRevisionRead])
def list_document_brand_revisions(brand_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_view(user)
    brand = _brand_or_404(db, user, brand_id)
    return [
        BrandRevisionRead(id=row.public_id, revision=row.revision, note=row.note, created_at=row.created_at, created_by_name=_user_name(db, row.created_by))
        for row in brand_service.list_revisions(db, brand)
    ]


@router.post("/document-brands/{brand_id}/revisions/{revision_id}/restore", response_model=BrandRead)
def restore_document_brand_revision(brand_id: uuid.UUID, revision_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_brand(user)
    brand = _brand_or_404(db, user, brand_id)
    revision = db.scalar(select(DocumentBrandRevision).where(DocumentBrandRevision.brand_id == brand.id, DocumentBrandRevision.public_id == revision_id))
    if revision is None:
        raise _not_found(user)
    try:
        brand_service.restore_revision(db, brand, revision, user_id=user.user_id)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise _brand_error(user, exc) from exc
    return _brand_read(db, brand)


# ── Assets ───────────────────────────────────────────────────────────────────


class AssetRead(BaseModel):
    id: uuid.UUID
    # Spiegel des Organisationslogos (1.15, documents/tenant_logo.py): folgt dem Organisationsprofil
    tenant_logo: bool = False
    kind: str
    category: str
    name: str
    original_name: str | None
    mime_type: str | None
    file_size_bytes: int | None
    width_px: int | None
    height_px: int | None
    font_family: str | None
    content_url: str
    created_at: datetime
    # Aktive Brand-Profile, Vorlagen und Komponenten, die es nutzen
    used_in: list[str] = Field(default_factory=list)
    # Anzahl gleicher Dateien im Verein (0 = keine Duplikate) und Schlüssel ihrer Gruppe
    duplicate_count: int = 0
    duplicate_group: str | None = None


def _asset_read(asset: DocumentAsset, used_in: list[str] | None = None, duplicate: tuple[int, str] | None = None) -> AssetRead:
    return AssetRead(
        tenant_logo=asset.tenant_logo_source is not None,
        used_in=used_in or [],
        duplicate_count=duplicate[0] if duplicate else 0,
        duplicate_group=duplicate[1] if duplicate else None,
        id=asset.public_id,
        kind=asset.kind,
        category=asset.category,
        name=asset.name,
        original_name=asset.original_name,
        mime_type=asset.mime_type,
        file_size_bytes=asset.file_size_bytes,
        width_px=asset.width_px,
        height_px=asset.height_px,
        font_family=asset.font_family,
        content_url=f"/api/document-assets/{asset.public_id}/content",
        created_at=asset.created_at,
    )


def _asset_or_404(db: Session, user: CurrentUser, asset_id: uuid.UUID) -> DocumentAsset:
    asset = asset_service.get_asset(db, user.current_tenant_id, asset_id)
    if asset is None:
        raise _not_found(user)
    return asset


@router.get("/document-assets", response_model=list[AssetRead])
def list_document_assets(kind: Literal["image", "font"] | None = None, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_view(user)
    # Logo der Organisation als Bibliothekseintrag nachziehen (1.15, Bestand nach dem Update und
    # verpasste Änderungen; idempotent, ohne Knopf). Bewusste Ausnahme zu SECURITY-RULES 3.1 wie
    # ensure_default_brand in list_document_brands: kein Wert aus der Anfrage, das Ergebnis spiegelt
    # nur den Serverzustand. Ein unerwarteter Fehler blendet nur das Logo aus.
    try:
        if tenant_logo.ensure_tenant_logo_asset(db, user.current_tenant_id, user_id=user.user_id):
            db.commit()
    except Exception as exc:  # noqa: BLE001 - Bibliothek trotzdem anzeigen, Fehler protokollieren
        db.rollback()
        record_system_error(db, exc=exc, tenant_id=user.current_tenant_id, actor_user_id=user.user_id)
    assets = asset_service.list_assets(db, user.current_tenant_id, kind=kind)
    usage = asset_service.asset_usage(db, user.current_tenant_id, assets, include_drafts=_sees_drafts(user))
    duplicates = asset_service.duplicate_groups(assets)
    return [_asset_read(asset, usage.get(asset.id), duplicates.get(asset.id)) for asset in assets]


class MergeDuplicatesResult(BaseModel):
    removed: int


@router.post("/document-assets/merge-duplicates", response_model=MergeDuplicatesResult)
def merge_duplicate_document_assets(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Gleiche Dateien zusammenführen: nicht verwendete Kopien entfernen."""
    permissions.require_brand(user)
    try:
        removed = asset_service.merge_duplicates(db, user.current_tenant_id)
        db.commit()
    except asset_service.AssetValidationError as exc:
        db.rollback()
        raise _curated(user, str(exc)) from exc
    audit.log(db, action="document_asset.merge_duplicates", actor=user, details={"removed": removed})
    return MergeDuplicatesResult(removed=removed)


@router.post("/document-assets", response_model=AssetRead, status_code=201)
async def upload_document_asset(
    kind: Literal["image", "font"] = Form(...),
    category: str | None = Form(None),
    name: str | None = Form(None),
    # Schriften: die Organisation darf die Schrift verwenden (Pflicht)
    license_confirmed: bool = Form(False),
    # Briefpapier als PDF: diese Seite wird übernommen (1 = Seite 1, 2 = Folgeseiten)
    pdf_page: int = Form(1, ge=1, le=2),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    # Ganze Verarbeitung im Worker-Thread (Concurrency-Audit CONC-001): sie mischt synchrone
    # DB-Zugriffe mit awaits und blockierte sonst den Event-Loop des ganzen Workers.
    # Direkt (ohne FastAPI) aufgerufen stehen hier die Form-Defaults: nur echte Werte gelten
    return await run_coroutine_in_thread(
        _upload_document_asset_impl, kind=kind, category=category, name=name,
        license_confirmed=license_confirmed is True, pdf_page=pdf_page if isinstance(pdf_page, int) else 1, file=file, db=db, user=user,
    )


async def _upload_document_asset_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    kind: Literal["image", "font"] = Form(...),
    category: str | None = Form(None),
    name: str | None = Form(None),
    license_confirmed: bool = False,
    pdf_page: int = 1,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    permissions.require_brand(user)
    # Höchstens ein Byte über der Grenze lesen: create_asset lehnt das ab, ohne dass eine grosse
    # Datei ganz in den Speicher geladen wird.
    content = await file.read(asset_service.MAX_UPLOAD_BYTES + 1)
    try:
        asset = await asset_service.create_asset(
            db, user.current_tenant_id, kind=kind, filename=file.filename or "", content=content, user_id=user.user_id, category=category, name=name,
            license_confirmed=license_confirmed, pdf_page=pdf_page,
        )
        db.commit()
    except asset_service.AssetValidationError as exc:
        db.rollback()
        raise _curated(user, str(exc)) from exc
    details: dict[str, Any] = {"kind": kind}
    if kind == "font":
        details["license_confirmed"] = True
    audit.log(db, action="document_asset.upload", actor=user, entity_type="document_asset", entity_id=asset.id, details=details)
    return _asset_read(asset)


class AssetUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, max_length=120)
    category: str | None = Field(None, max_length=40)


@router.patch("/document-assets/{asset_id}", response_model=AssetRead)
def update_document_asset(asset_id: uuid.UUID, body: AssetUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_brand(user)
    asset = _asset_or_404(db, user, asset_id)
    asset_service.rename_asset(asset, name=body.name, category=body.category)
    db.commit()
    return _asset_read(asset)


@router.get("/document-assets/{asset_id}/content")
def get_document_asset_content(asset_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_view(user)
    asset = _asset_or_404(db, user, asset_id)
    content = asset_service.read_asset(asset)
    if content is None:
        raise _not_found(user)
    media_type, download = asset_service.served_media_type(asset.mime_type)
    headers = {"Cache-Control": "private, max-age=3600", "X-Content-Type-Options": "nosniff"}
    if download:
        headers["Content-Disposition"] = "attachment"
    return Response(content=content, media_type=media_type, headers=headers)


@router.get("/document-assets/{asset_id}/references")
def get_document_asset_references(asset_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)) -> list[dict[str, Any]]:
    permissions.require_view(user)
    return asset_service.asset_references(db, _asset_or_404(db, user, asset_id))


@router.delete("/document-assets/{asset_id}", status_code=204)
def delete_document_asset(asset_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_brand(user)
    asset = _asset_or_404(db, user, asset_id)
    try:
        asset_service.delete_asset(db, asset)
        db.commit()
    except asset_service.AssetValidationError as exc:
        db.rollback()
        raise _curated(user, str(exc)) from exc
    audit.log(db, action="document_asset.delete", actor=user, details={"asset_id": str(asset_id)})
    return Response(status_code=204)


# ── Wiederverwendbare Komponenten ────────────────────────────────────────────


class ComponentRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    category: str
    lock_version: int
    node: dict[str, Any]
    updated_at: datetime
    # Vorlagen dieses Mandanten, deren Entwurf oder veröffentlichte Fassung die Komponente einsetzt
    usage_count: int = 0


def _component_read(component: DocumentComponent, usage: dict[str, int] | None = None) -> ComponentRead:
    return ComponentRead(
        id=component.public_id,
        name=component.name,
        description=component.description,
        category=component.category,
        lock_version=component.lock_version,
        node=component.node_json,
        updated_at=component.updated_at,
        usage_count=(usage or {}).get(str(component.public_id), 0),
    )


class ComponentWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(None, max_length=120)
    description: str | None = Field(None, max_length=600)
    category: str | None = Field(None, max_length=60)
    node: LayoutJson | None = None
    lock_version: int | None = None


@router.get("/document-components", response_model=list[ComponentRead])
def list_document_components(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_view(user)
    usage = template_service.component_usage(db, user.current_tenant_id)
    return [_component_read(row, usage) for row in template_service.list_components(db, user.current_tenant_id)]


@router.post("/document-components", response_model=ComponentRead, status_code=201)
def create_document_component(body: ComponentWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_design(user)
    permissions.require_edit(user)
    try:
        component = template_service.save_component(db, user.current_tenant_id, component=None, name=body.name, node=body.node, description=body.description, category=body.category, user_id=user.user_id)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise http_error(user, exc) from exc
    return _component_read(component)


@router.patch("/document-components/{component_id}", response_model=ComponentRead)
def update_document_component(component_id: uuid.UUID, body: ComponentWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_design(user)
    permissions.require_edit(user)
    component = template_service.get_component(db, user.current_tenant_id, component_id)
    if component is None:
        raise _not_found(user)
    try:
        template_service.save_component(db, user.current_tenant_id, component=component, name=body.name, node=body.node, description=body.description, category=body.category, expected_lock_version=body.lock_version, user_id=user.user_id)
        db.commit()
    except template_service.TemplateConflictError as exc:
        db.rollback()
        raise _conflict(user, exc.current_lock_version, db=db, updated_by=exc.updated_by, updated_at=exc.updated_at) from exc
    except ValueError as exc:
        db.rollback()
        raise http_error(user, exc) from exc
    return _component_read(component, template_service.component_usage(db, user.current_tenant_id))


@router.delete("/document-components/{component_id}", status_code=204)
def delete_document_component(component_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    permissions.require_edit(user)
    component = template_service.get_component(db, user.current_tenant_id, component_id)
    if component is None:
        raise _not_found(user)
    try:
        template_service.delete_component(db, component)
        db.commit()
    except ValueError as exc:
        db.rollback()
        raise http_error(user, exc) from exc
    return Response(status_code=204)


__all__ = ["router", "asyncio", "parse_content"]
