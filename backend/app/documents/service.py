"""Orchestrierung: Anfrage → Vorlage + Brand + Daten → Layout-Compiler → Typst → XMP → Register.

Ablauf (``prepare``): Mandant, Protokoll (Leserecht) und Sprache bestimmen, Vorlage nach der
Prioritätsregel auflösen (template_service.resolve_template), Brand-Revision auflösen, Inhalts-
Hash und Version berechnen, Layout kompilieren (compiler.py). ``preview`` rendert PNG-Seiten
ohne Seiteneffekte, ``render`` erzeugt das PDF/A-2b, ergänzt das XMP und trägt es im
Dokumentenregister ein.

Jedes ausgelieferte PDF wird im Dokumentenregister (document_registry) mit dem SHA-256 der
exakt ausgelieferten Bytes eingetragen. Die Dokument-ID steht vorher fest und im PDF (Prüfvermerk,
QR-Code, XMP); die öffentliche Prüfseite der Abgabebox vergleicht nur den Hash.

Versionierung (nur Dokumenttyp «protocol»): v0.x für Entwürfe, v1.x für abgeschlossene
Protokolle mit getrennten Zählern. Weicht der Inhalts-Hash (hashing.py, kanonischer Inhalt
unabhängig von der Vorlage) vom letzten Protokoll-Export ab, steigt der passende Zähler **vor**
dem Rendern. Gleicher Inhalt ergibt dieselbe Version; eine andere Vorlage, ein anderes
Brand-Profil oder eine andere Sprache allein ändern sie nie.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import unicodedata
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func, not_, or_, select, update
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.db import SessionLocal
from app.core.permissions import P
from app.core.security import CurrentUser
from app.core.storage import MAIN, InvalidObjectKey, StorageError, StorageWriteFenced, get_object_store, key_from_legacy_path, validate_key
from app.core.tenant_scope import bind_system_scope
from app.documents import brand_service, template_service
from app.documents.brand import BrandTokens, apply_overrides
from app.documents.catalog import BlockSpec, EventExportFilter
from app.documents.compiler import CompiledDocument, CompileInput, Diagnostic, compile_document
from app.documents.context import AssetCollector, BuildContext, DocumentAccessMissing, DocumentNotFoundError, DocumentPermissionError, MissingAccess, swiss_today
from app.documents.doc_types import get_type
from app.documents.hashing import content_hash, design_hash
from app.documents.layout import LayoutJson, TemplateContent, content_json, parse_content
from app.documents.model import DocumentMeta, RenderInfo
from app.documents.permissions import EXPORT_ACCESS_VERSION, FULL_VIEW, document_level, is_legacy_variant, level_missing
from app.documents.node_boxes import node_boxes, page_size_pt
from app.documents.providers.common import PROTOCOL_STATUS_CODES
from app.documents.locking import lock_row
from app.documents.renderer import DocumentRenderError, RenderAssets, RenderOutput, get_renderer
from app.documents.strings import normalize_language, strings_for
from app.documents import page_fingerprints
from app.documents.xmp import DocumentXmp, add_document_xmp
from app.services import verify_domain_service
from app.services.content_access import CONFIDENTIAL, INTERNAL, PUBLIC, effective_level
from app.services.tenant_locale import tenant_document_language
from app.models import (
    DocumentBrandRevision,
    DocumentExport,
    DocumentRegistry,
    DocumentTemplate,
    DocumentTemplateRevision,
    Protocol,
    StorageObject,
    StoredFile,
    Template,
    Tenant,
)
from app.models.document_entities import DocumentFile

logger = logging.getLogger(__name__)

GENERATED_DIR = "generated"
PROTOCOL_CONTEXT_TYPES = ("protocol", "invitation", "agenda", "attendance")


class ExportOptions(BaseModel):
    """Optionen pro Export (Export Center). Leer = aus Vorlage bzw. automatisch."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(None, max_length=300)
    subtitle: str | None = Field(None, max_length=300)
    # auto = Wasserzeichen «Entwurf» bei nicht abgeschlossenen Protokollen
    watermark: Literal["auto", "on", "off"] = "auto"


class DocumentRequest(BaseModel):
    """Body von ``POST /api/documents/render`` und ``/preview``.

    ``content``, ``revision_id``, ``brand_tokens`` und ``data_mode="sample"`` sind nur für die
    Vorschau im Document Studio (Designer, Brand Studio) und nie beim Export erlaubt."""

    model_config = ConfigDict(extra="forbid")

    document_type: str | None = Field(None, max_length=40)
    protocol_id: uuid.UUID | None = None
    template_id: uuid.UUID | None = None
    revision_id: uuid.UUID | None = None
    content: LayoutJson | None = None
    # Design aus dem Katalog (examples.py) als Vorlage der Vorschau, z. B. im eigenen CD
    example_key: str | None = Field(None, max_length=60, pattern=r"^[a-z0-9_-]+$")
    brand_id: uuid.UUID | None = None
    brand_tokens: dict[str, Any] | None = None
    # Seitenkontext (z. B. aktive Filter der Todo-Seite, gewählte Liste)
    params: dict[str, Any] = Field(default_factory=dict)
    options: ExportOptions = Field(default_factory=ExportOptions)
    language: str | None = Field(None, max_length=10)
    data_mode: Literal["data", "sample"] = "data"
    # Vorlagen-Editor: Traktanden aus dieser Sitzungsvorlage, Inhalte aus ``protocol_id`` bzw.
    # der letzten Sitzung der Vorlage (nur Vorschau)
    protocol_template_id: uuid.UUID | None = None

    @field_validator("params")
    @classmethod
    def _check_export_filter(cls, value: dict[str, Any]) -> dict[str, Any]:
        # Filter des Export-Dialogs (Termine) streng prüfen, bevor etwas geladen wird: ungültige
        # Werte ergeben 422 statt eines Fehlerblocks bzw. eines stillschweigend ungefilterten Exports.
        if "export_filter" in value:
            checked = EventExportFilter.model_validate(value["export_filter"])
            value = {**value, "export_filter": checked.model_dump(mode="json")}
        return value

    def is_studio_preview(self) -> bool:
        return (
            self.content is not None or self.revision_id is not None or self.brand_tokens is not None
            or self.data_mode == "sample" or self.protocol_template_id is not None or self.example_key is not None
        )


@dataclass
class PreparedDocument:
    compiled: CompiledDocument
    meta: DocumentMeta
    document_type: str
    protocol: Protocol | None
    template: DocumentTemplate | None
    revision: DocumentTemplateRevision | None
    template_source: str | None
    brand_revision: DocumentBrandRevision | None
    content_hash: str
    design_hash: str
    version: tuple[int, int, int] | None  # (major, minor, final_minor) nach diesem Export
    language: str
    ctx: BuildContext
    content: TemplateContent
    params: dict[str, Any] = field(default_factory=dict)
    diagnostics: list[Diagnostic] = field(default_factory=list)
    # Protokolltitel beim Export überschrieben (STUDIO-007): im Register vermerkt
    title_overridden: bool = False
    # Fehlende Datenrechte des Inhalts (BuildContext.missing): ein Export entsteht dann nicht
    # (ensure_complete, 1.14 «alles oder nichts»); die Bildschirm-Vorschau zeigt Platzhalter
    missing: list[MissingAccess] = field(default_factory=list)
    # Abgeschlossenes Protokoll in der vollen Sicht gebaut (closed_protocol_full_view)
    full_view: bool = False
    # PDF eines offenen Protokolls (Entwurf) durch jemanden ohne Bearbeitungsrecht (ensure_complete)
    draft_without_edit: bool = False
    # Klassifizierung (K3): Mindeststufe des Dokuments (Protokoll + Datenmarken) und - falls der
    # Person die Clearance dafür fehlt - «classification» bzw. «classification_mfa» (ensure_complete)
    level: int = 0
    level_gap: str | None = None
    # Vermerk «Öffentlich» (K9-Zusatz): Protokoll und Dokument auf Stufe 0 - nur veröffentlichte
    # Protokolle erreichen sie. Ein abgeschlossenes Protokoll bekommt damit eine neue Fassung
    # (_reuse_closed_export verwendet nur PDFs mit demselben Vermerk wieder).
    public_mark: bool = False


def closed_protocol_full_view(db: Session, user: CurrentUser | None, protocol: Protocol | None, document_type: str | None) -> bool:
    """Nutzerentscheid 1.12.2: Ein abgeschlossenes Protokoll sehen alle mit «Sitzungen ansehen»,
    die es lesen dürfen, vollständig - auch Bussen, Finanzen, Anwesenheit und Bilder. Gilt nur für
    das Protokoll selbst (document_type «protocol»), nie für Entwürfe (Entwurfsregel unverändert)."""
    from app.services.access_service import AccessService

    if protocol is None or document_type != "protocol" or protocol.status != "abgeschlossen":
        return False
    # Systemlauf (Auto-PDF beim Abschliessen): dieselbe Sicht wie alle Leser
    return user is None or AccessService().can_read_protocol(db, user, protocol.id)


def ensure_complete(prepared: "PreparedDocument") -> None:
    """«Alles oder nichts» (1.14): ein Dokument entsteht nur, wenn die Person alle Datenrechte hat,
    die sein Inhalt braucht, und das PDF eines offenen Protokolls nur für Personen, die es
    bearbeiten dürfen. Sonst DocumentAccessMissing (403 mit den fehlenden Rechten)."""
    missing = list(prepared.missing)
    if prepared.draft_without_edit:
        missing.append(MissingAccess(tag="draft_edit"))
    if prepared.level_gap and not missing:
        # Stufe/MFA erst nennen, wenn alle Datenrechte da sind (sonst zählt zuerst das fehlende Recht)
        missing.append(MissingAccess(tag=prepared.level_gap))
    if missing:
        raise DocumentAccessMissing(missing)


def _is_variant(db: Session, user: CurrentUser | None, request: DocumentRequest, prepared: "PreparedDocument") -> bool:
    """Ausdrücklich abweichender Export eines abgeschlossenen Protokolls (eigener Titel/Untertitel,
    Wasserzeichen, andere Sprache oder Vorlage) durch eine Person ohne Bearbeitungsrecht: eine
    Variante für sie - nie das finale PDF, verdrängt es nicht und wird nicht wiederverwendet
    (Security-Review 10.12.2026 MEDIUM-2: sonst ersetzte jede lesende Person das offizielle PDF).
    Das finale PDF bestimmen der Systemlauf und Personen, die Sitzungen bearbeiten."""
    protocol = prepared.protocol
    if protocol is None or prepared.document_type != "protocol" or protocol.status != "abgeschlossen":
        return False
    if user is None or user.can(P.MEETINGS_EDIT):
        return False
    options = request.options
    if prepared.title_overridden or options.subtitle or options.watermark != "auto":
        return True
    # Abweichende Sprache = anders als ohne Wahl im Dialog (feste Sprache der Vorlage, sonst Organisation)
    tenant = db.get(Tenant, protocol.tenant_id)
    if request.language and normalize_language(request.language) != document_language(prepared.content.settings.language, None, tenant):
        return True
    if request.template_id is not None:
        standard = template_service.resolve_template(db, protocol.tenant_id, "protocol", protocol_template_id=protocol.template_id)
        return prepared.template is None or standard.template.id != prepared.template.id
    return False


def _draft_without_edit(db: Session, user: CurrentUser | None, protocol: Protocol | None, document_type: str) -> bool:
    """Entwurfsregel (Entscheid 10.12.2026): Leser sehen als PDF nur das fertige Protokoll."""
    if user is None or protocol is None or document_type != "protocol" or protocol.status == "abgeschlossen":
        return False
    # Leserecht am Protokoll hat prepare() bereits geprüft (ensure_can_read_protocol)
    return not user.can(P.MEETINGS_EDIT)


@dataclass
class RenderResult:
    export: DocumentExport
    stored_file: StoredFile


def version_label(major: int, minor: int) -> str | None:
    return f"v{major}.{minor}" if (major > 0 or minor > 0) else None


def _public_base_url() -> str | None:
    return f"https://{settings.traefik_domain}" if settings.traefik_domain else None


def latest_protocol_export(db: Session, protocol_id: int, *, major: int | None = None) -> DocumentExport | None:
    """Letzter versionierter Protokoll-Export; mit ``major`` nur Entwürfe (0) bzw. Endfassungen (1)."""
    query = select(DocumentExport).where(
        DocumentExport.protocol_id == protocol_id,
        DocumentExport.document_type == "protocol",
        DocumentExport.content_hash.is_not(None),
    )
    if major is not None:
        query = query.where(DocumentExport.version_major == major)
    return db.scalar(query.order_by(DocumentExport.created_at.desc(), DocumentExport.id.desc()))


def next_version(db: Session, protocol: Protocol, new_hash: str) -> tuple[int, int, int]:
    is_final = protocol.status == "abgeschlossen"
    # Verglichen wird nur mit dem letzten Export desselben Status: die erste Endfassung ist
    # immer v1.0, auch wenn sich der Inhalt seit dem letzten Entwurfs-Export geändert hat.
    previous = latest_protocol_export(db, protocol.id, major=1 if is_final else 0)
    minor = protocol.version_minor
    final_minor = protocol.version_final_minor
    if previous is not None and previous.content_hash != new_hash:
        if is_final:
            final_minor += 1
        else:
            minor += 1
    return (1 if is_final else 0, minor, final_minor)


def short_document_id(document_id: str | uuid.UUID) -> str:
    """Kurz-ID im Prüfvermerk: letzte 8 Hex-Zeichen (zufälliger Teil der UUIDv7), gruppiert."""
    tail = uuid.UUID(str(document_id)).hex[-8:].upper()
    return f"{tail[:4]}-{tail[4:]}"


def verify_render_info(document_id: uuid.UUID | None, *, preview: bool = False, base: str | None = None) -> RenderInfo:
    """``base``: Prüfseite des Mandanten (verify_domain_service.tenant_verify_base_url), sonst
    die zentrale Prüfseite."""
    base = (base or settings.verify_base_url).rstrip("/")
    display = re.sub(r"^https?://", "", base)
    if preview or document_id is None:
        return RenderInfo(preview=True, short_id="VORSCHAU", verify_display=display, verify_link=base)
    return RenderInfo(
        document_id=str(document_id),
        short_id=short_document_id(document_id),
        verify_display=display,
        verify_link=f"{base}?id={document_id}",
    )


def _protocol_meta(protocol: Protocol, document_type: str, strings: dict[str, str], tenant_name: str, language: str) -> DocumentMeta:
    from app.documents.context import format_date

    return DocumentMeta(
        document_type=document_type,
        title=protocol.title or protocol.protocol_number or strings.get(f"docType.{document_type}", ""),
        number=protocol.protocol_number,
        date=format_date(protocol.protocol_date),
        status=PROTOCOL_STATUS_CODES.get(protocol.status),
        tenant_name=tenant_name,
        language=language,
    )


def canonical_protocol_hash(ctx: BuildContext, protocol: Protocol, strings: dict[str, str], tenant_name: str) -> str:
    """Inhalts-Hash eines Protokolls über alle exportsichtbaren Elemente - unabhängig von der
    Vorlage (siehe hashing.py). Eigene Bildsammlung, damit nur Inhaltsbilder zählen. Ohne Person
    (vollständiger Inhalt): ein Protokollstand hat einen Hash, egal wer exportiert (1.14, ein PDF
    pro Stand). Ausgeliefert wird daraus nichts; das Leserecht am Protokoll hat ``prepare`` geprüft."""
    from app.documents.compiler import run_component

    probe = BuildContext(db=ctx.db, tenant_id=ctx.tenant_id, language=ctx.language, user=None, today=ctx.today, protocol=protocol, public_base_url=ctx.public_base_url, assets=AssetCollector())
    blocks = run_component(probe, BlockSpec(type="protocol_element"))
    meta = _protocol_meta(protocol, "protocol", strings, tenant_name, ctx.language)
    digest = content_hash(meta, blocks, probe.assets.files)
    # Klassifizierung (K3): der Vermerk «Vertraulich» gehört zum Stand - eine andere Stufe ergibt
    # ein neues PDF. «Öffentlich» (K9-Zusatz, nur nach dem Veröffentlichen) ebenso. Bei «intern»
    # bleibt der Hash wie bisher (bestehende Versionen gültig).
    level = effective_level(protocol.classification, protocol.classification_min)
    if level != INTERNAL:
        digest = hashlib.sha256(f"{digest}|classification:{level}".encode()).hexdigest()
    return digest


def _latest_readable_protocol(db: Session, user: CurrentUser | None, template: Template) -> Protocol | None:
    """Letzte Sitzung einer Sitzungsvorlage, die der Benutzer lesen darf (Vorschau mit echten Daten)."""
    from app.services.access_service import AccessService

    access = AccessService()
    candidates = db.scalars(
        select(Protocol)
        .where(Protocol.template_id == template.id, Protocol.tenant_id == template.tenant_id)
        .order_by(Protocol.protocol_date.desc(), Protocol.id.desc())
        .limit(20)
    )
    for protocol in candidates:
        if user is None or access.can_read_protocol(db, user, protocol.id):
            return protocol
    return None


def _resolve_explicit_template(db: Session, tenant_id: int, request: DocumentRequest) -> DocumentTemplate | None:
    if request.template_id is None:
        return None
    template = template_service.get_template(db, tenant_id, request.template_id)
    if template is None:
        raise DocumentNotFoundError("DocumentTemplate")
    return template


def document_language(template_language: str | None, requested: str | None, tenant: Tenant | None) -> str:
    """Sprache eines Dokuments (1.16): ausdrückliche Wahl im Export-Dialog, sonst die feste Sprache
    der Vorlage (der Dialog zeigt sie als Vorbelegung), sonst die Sprache der Organisation
    (seit 1.16 die einzige Quelle, tenant_locale)."""
    return normalize_language(requested or template_language or tenant_document_language(tenant))


def prepare(
    db: Session,
    user: CurrentUser | None,
    tenant_id: int,
    request: DocumentRequest,
    *,
    today: date | None = None,
    preview: bool = False,
    render_info: RenderInfo | None = None,
    assets: AssetCollector | None = None,
    skip_version: bool = False,
    shared_data_from: BuildContext | None = None,
    defer_missing: bool = False,
) -> PreparedDocument:
    """Ein Export (``preview=False``) bricht mit DocumentAccessMissing ab, wenn der Person
    Datenrechte für den Inhalt fehlen (ensure_complete); ``defer_missing`` überlässt das dem
    Aufrufer (PDF eines abgeschlossenen Protokolls: erst das bestehende PDF suchen). Die Vorschau
    zeigt Platzhalter und nennt die fehlenden Rechte (PreparedDocument.missing).

    ``assets``/``skip_version``/``shared_data_from`` nur für die PDF-Abdeckung
    (export_coverage.py): Bilder nicht laden, keine Versionsvergabe und keinen kanonischen Hash
    berechnen; bereits geladene Protokollinhalte und Termine des Aufbaus ``shared_data_from``
    wiederverwenden (sprachunabhängige Rohdaten, gleicher Mandant und dieselbe DB-Session)."""
    if not preview and request.is_studio_preview():
        raise ValueError("previewOnly")
    tenant = db.get(Tenant, tenant_id)
    tenant_name = tenant.name if tenant else ""
    protocol = None
    if request.protocol_id is not None:
        protocol = db.scalar(select(Protocol).where(Protocol.public_id == request.protocol_id, Protocol.tenant_id == tenant_id))
        if protocol is None:
            raise DocumentNotFoundError("Protocol")

    session_template = None
    if request.protocol_template_id is not None:
        session_template = db.scalar(select(Template).where(Template.public_id == request.protocol_template_id, Template.tenant_id == tenant_id))
        if session_template is None:
            raise DocumentNotFoundError("Template")
        if user is not None:
            from app.services.access_service import AccessService

            if not AccessService().can_read_template(db, user, session_template.id):
                raise DocumentNotFoundError("Template")
        if protocol is None and request.data_mode == "data":
            protocol = _latest_readable_protocol(db, user, session_template)
        elif protocol is not None and protocol.template_id != session_template.id:
            raise DocumentNotFoundError("Protocol")

    # Design aus dem Katalog (nur Vorschau): bestimmt den Dokumenttyp, bevor die Pflicht zu einem
    # Protokoll geprüft wird; ein anderer angefragter Typ ist «nicht gefunden»
    example_content = None
    example_type = None
    if request.example_key is not None:
        from app.documents import examples

        example = examples.get_example(request.example_key)
        if example is None or request.content is not None or request.revision_id is not None:
            raise DocumentNotFoundError("DesignExample")
        if request.document_type is not None and request.document_type != example.document_type:
            raise DocumentNotFoundError("DesignExample")
        example_content = examples.example_content(example)
        example_type = example.document_type
    explicit = _resolve_explicit_template(db, tenant_id, request)
    document_type = example_type or request.document_type or (explicit.document_type if explicit is not None else None) or ("protocol" if protocol else "custom")
    doc_type = get_type(document_type)
    sample = request.data_mode == "sample"
    if doc_type.needs_protocol and protocol is None and not sample and session_template is None:
        raise ValueError("protocol_required")

    # Fremde oder unbekannte Brand vor allem anderen ablehnen (Security-Audit SEC-018): die
    # Vorlagenauflösung darf mit ihren eigenen Fehlern die Mandantenprüfung nicht verdecken.
    explicit_brand = brand_service.get_brand(db, tenant_id, request.brand_id) if request.brand_id else None
    if request.brand_id and explicit_brand is None:
        raise DocumentNotFoundError("DocumentBrand")

    # Vorlage: ungespeicherter Inhalt (Designer) > bestimmte Revision > Prioritätsregel
    resolved = None
    revision: DocumentTemplateRevision | None = None
    template: DocumentTemplate | None = explicit
    template_source = None
    if request.revision_id is not None:
        if explicit is None:
            raise ValueError("unknown_document_type")
        revision = template_service.get_revision(db, explicit, request.revision_id)
        if revision is None:
            raise DocumentNotFoundError("DocumentTemplateRevision")
        template_source = "revision"
    if request.content is None and revision is None and example_content is None:
        resolved = template_service.resolve_template(
            db, tenant_id, document_type, explicit=explicit, protocol_template_id=session_template.id if session_template is not None else protocol.template_id if protocol is not None else None
        )
        template, revision, template_source = resolved.template, resolved.revision, resolved.source
    if example_content is not None:
        content = example_content
        template_source = "example"
    elif request.content is not None:
        content = TemplateContent.model_validate(request.content)
        template_source = "unsaved"
    else:
        content = template_service.revision_content(revision)

    language = document_language(content.settings.language, request.language, tenant)
    strings = strings_for(language)
    # Volle Sicht nur für den echten Export des Protokolls (keine Vorschau ungespeicherter oder
    # gewählter Revisionen, keine Beispieldaten, keine Sitzungsvorlagen-Vorschau)
    full_view = (
        closed_protocol_full_view(db, user, protocol, document_type)
        and request.content is None and request.revision_id is None and request.protocol_template_id is None and request.data_mode == "data"
    )
    ctx = BuildContext(
        db=db, tenant_id=tenant_id, language=language, user=user, today=today or swiss_today(), protocol=protocol,
        public_base_url=_public_base_url(), session_template=session_template, assets=assets if assets is not None else AssetCollector(),
        closed_full_protocol_id=protocol.id if full_view else None,
    )
    if shared_data_from is not None and shared_data_from.tenant_id == tenant_id and shared_data_from.db is db and shared_data_from.user is user:
        ctx._protocol_contents = shared_data_from._protocol_contents
        ctx._memo = shared_data_from._memo
        ctx.reuse_protocol_elements = shared_data_from.reuse_protocol_elements
    if protocol is not None:
        ctx.ensure_can_read_protocol(protocol.id)

    # Brand: ungespeicherte Tokens (Brand Studio) > explizit > Zuweisung > Vorlage > Standard
    # (explicit_brand ist oben bereits mandantengebunden geladen.)
    if resolved is None and template is not None and revision is not None:
        resolved = template_service.ResolvedTemplate(template=template, revision=revision, source=template_source or "explicit", brand_id=None)
    brand_revision = template_service.resolve_brand_revision(db, tenant_id, resolved, explicit_brand=explicit_brand)
    override_tokens = BrandTokens.model_validate(request.brand_tokens) if request.brand_tokens is not None else None
    base_tokens = override_tokens if override_tokens is not None else brand_service.tokens_of(brand_revision)
    effective_tokens = apply_overrides(base_tokens, content.settings.brand_overrides)
    brand = brand_service.resolve_brand(db, tenant_id, brand_revision, tokens=effective_tokens)

    # Meta (fachliche Angaben, Grundlage des Inhalts-Hashes)
    options = request.options
    title_overridden = False
    if protocol is not None and document_type in PROTOCOL_CONTEXT_TYPES:
        meta = _protocol_meta(protocol, document_type, strings, tenant_name, language)
        if options.title:
            title_overridden = options.title != meta.title
            meta.title = options.title
        meta.subtitle = options.subtitle
        if document_type != "protocol":
            meta.status = None
    else:
        from app.documents.context import format_date

        meta = DocumentMeta(
            document_type=document_type,
            title=options.title or strings.get(f"docType.{document_type}", strings.get("docType.custom", "")),
            subtitle=options.subtitle,
            date=format_date(ctx.today),
            tenant_name=tenant_name,
            language=language,
        )

    version = None
    protocol_hash = None
    if protocol is not None and document_type == "protocol" and not sample and not skip_version:
        protocol_hash = canonical_protocol_hash(ctx, protocol, strings, tenant_name)
        version = next_version(db, protocol, protocol_hash)
        major, minor, final_minor = version
        meta.version = version_label(major, final_minor if major else minor)

    protocol_draft = protocol is not None and document_type == "protocol" and protocol.status != "abgeschlossen"
    is_draft = protocol_draft
    if options.watermark == "on":
        is_draft = True
    # Ein Entwurf trägt immer das Wasserzeichen «Entwurf» - auch mit Schreibrecht nicht abwählbar
    # (früher STUDIO-007: nur Leser behielten es). «off» wirkt deshalb nur bei Nicht-Entwürfen,
    # die ohnehin keines haben; der Wert bleibt für ältere Clients gültig.

    render = render_info or verify_render_info(None, preview=True, base=verify_domain_service.tenant_verify_base_url(db, tenant_id))
    document_env = {
        "title": meta.title,
        "subtitle": meta.subtitle,
        "type": strings.get(f"docType.{document_type}", ""),
        "date": protocol.protocol_date if protocol is not None and document_type in PROTOCOL_CONTEXT_TYPES else ctx.today,
        "number": meta.number,
        "version": meta.version,
        "status": strings.get(f"protocolStatus.{meta.status}", "") if meta.status else "",
        "language": language,
        "is_draft": is_draft,
        "short_id": render.short_id,
        "created_by": user.display_name if user is not None else "",
    }
    def compile_with(draft: bool):
        return compile_document(
            db,
            CompileInput(
                content=content,
                brand=brand,
                ctx=ctx,
                meta=meta,
                strings=strings,
                render=render,
                mode=request.data_mode,
                strict=not preview,
                params=request.params,
                is_draft=draft,
                document_env=document_env,
            ),
        )

    # Fehlen Datenrechte, sammelt der Aufbau sie in ctx.missing (statt Platzhaltern im Export);
    # ensure_complete bricht danach ab - eingeschränkte Fassungen gibt es seit 1.14 nicht mehr
    try:
        compiled = compile_with(is_draft)
    except DocumentAccessMissing:
        raise
    except DocumentPermissionError as exc:
        # Ausserhalb eines Bausteins abgebrochen (z. B. Datenquelle einer Wiederholung): mit den
        # bis dahin gesammelten fehlenden Rechten melden, sonst wie bisher
        if ctx.missing and not preview:
            raise DocumentAccessMissing(list(ctx.missing)) from exc
        raise
    # Klassifizierung (K3): Stufe des Dokuments, Vermerk im PDF und Clearance der Person. Die Stufe
    # des Protokolls hat das Leserecht schon geprüft (ensure_can_read_protocol, inkl. Lesekreis);
    # für die Person zählen hier nur Daten ausserhalb des Protokolls (Datenmarken).
    protocol_level = None
    if protocol is not None and document_type in PROTOCOL_CONTEXT_TYPES and not sample:
        protocol_level = effective_level(protocol.classification, protocol.classification_min)
    level = PUBLIC if sample else document_level(ctx.used_access, protocol_level=protocol_level, tenant_wide=ctx.tenant_wide_access)
    marks_level = PUBLIC if sample else document_level(
        ctx.used_access, protocol_level=PUBLIC if protocol_level is not None else None, tenant_wide=ctx.tenant_wide_access,
    )
    level_gap = level_missing(user, marks_level) if user is not None else None
    if level >= CONFIDENTIAL:
        compiled.data.setdefault("flags", {})["classification"] = strings.get("classificationMark.confidential", "")
    # K9-Zusatz: veröffentlichtes Protokoll (Stufe 0) trägt den Vermerk «Öffentlich»
    public_mark = protocol_level == PUBLIC and level == PUBLIC
    if public_mark:
        compiled.data.setdefault("flags", {})["classification"] = strings.get("classificationMark.public", "")
    # Ohne Version (PDF-Abdeckung) braucht niemand den Inhalts-Hash
    digest = protocol_hash or ("" if skip_version else content_hash(meta, compiled.blocks, ctx.assets.files))
    design = design_hash(content_json(content), brand.tokens.model_dump(mode="json"), {**brand.asset_checksums, **compiled.template_asset_checksums})
    prepared = PreparedDocument(
        compiled=compiled,
        meta=meta,
        document_type=document_type,
        protocol=protocol,
        template=template,
        revision=revision if request.content is None else None,
        template_source=template_source,
        brand_revision=brand_revision if override_tokens is None else None,
        content_hash=digest,
        design_hash=design,
        version=version,
        language=language,
        ctx=ctx,
        content=content,
        params=dict(request.params),
        diagnostics=compiled.diagnostics,
        title_overridden=title_overridden,
        missing=list(ctx.missing),
        full_view=full_view,
        draft_without_edit=_draft_without_edit(db, user, protocol, document_type),
        level=level,
        level_gap=level_gap,
        public_mark=public_mark,
    )
    if not preview and not defer_missing:
        ensure_complete(prepared)
    return prepared


@dataclass
class PreviewResult:
    pages: list[bytes]
    diagnostics: list[Diagnostic]
    page_count: int
    template_id: uuid.UUID | None
    template_source: str | None
    design_hash: str
    # Nur mit node_boxes=True: wo jeder Knoten steht (node_boxes.NodeBox als dict) und die
    # Seitengrösse in pt (Klick in der Vorschau des Designers)
    node_boxes: list[dict[str, Any]] | None = None
    page_size: tuple[float, float] | None = None
    # Fehlende Datenrechte (1.14): die Vorschau zeigt Platzhalter, ein Export entstünde nicht
    missing: list[MissingAccess] = field(default_factory=list)


class _PreviewCache:
    """Zuletzt gerenderte Vorschauen je Worker-Prozess (Designer: Rückgängig, Hin- und
    Herschalten, mehrere Ansichten). Schlüssel ist ein Hash über Mandant, das vollständig
    aufgelöste Dokument (mit den Rechten der anfragenden Person), Dateien, Schriften und
    Seitenzahl - ein Treffer ist also genau dieselbe Ausgabe. Begrenzt auf ``MAX_BYTES``."""

    MAX_BYTES = 40 * 1024 * 1024

    def __init__(self) -> None:
        self._items: OrderedDict[str, tuple[RenderOutput, int]] = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()

    @staticmethod
    def key(tenant_id: int, data: dict[str, Any], assets: RenderAssets, max_pages: int | None) -> str:
        digest = hashlib.sha256()
        digest.update(f"{tenant_id}|{max_pages}|".encode())
        digest.update(json.dumps(data, sort_keys=True, ensure_ascii=False, default=str).encode())
        for name, content in sorted({**assets.files, **{f"font:{key}": value for key, value in assets.fonts.items()}}.items()):
            digest.update(name.encode())
            digest.update(hashlib.sha256(content).digest())
        return digest.hexdigest()

    def get(self, key: str) -> RenderOutput | None:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                return None
            self._items.move_to_end(key)
            return item[0]

    def put(self, key: str, output: RenderOutput) -> None:
        size = sum(len(page) for page in output.pages)
        if size > self.MAX_BYTES:
            return
        with self._lock:
            if key in self._items:
                return
            self._items[key] = (output, size)
            self._bytes += size
            while self._bytes > self.MAX_BYTES and self._items:
                _key, (_output, removed) = self._items.popitem(last=False)
                self._bytes -= removed


_preview_cache = _PreviewCache()


async def _prepare_off_loop(db: Session, user: CurrentUser | None, tenant_id: int, request: DocumentRequest, **kwargs: Any) -> PreparedDocument:
    """``prepare`` (Provider-Abfragen, Bildnormalisierung mit Pillow) im Threadpool, damit die
    Event-Loop des Workers währenddessen andere Requests und WebSockets bedient (TYPST-004). Die
    Session wird dabei nie gleichzeitig benutzt: die Route wartet auf das Ergebnis."""
    return await run_in_threadpool(prepare, db, user, tenant_id, request, **kwargs)


async def preview(db: Session, user: CurrentUser | None, tenant_id: int, request: DocumentRequest, *, max_pages: int | None = None, with_node_boxes: bool = False) -> PreviewResult:
    """Seiten als PNG: ohne Register-Eintrag, ohne Speicherung, ohne Versionserhöhung.
    ``with_node_boxes``: zusätzlich, wo jeder Knoten steht (Designer, Klick in der Vorschau)."""

    def prepare_and_release() -> tuple[PreparedDocument, uuid.UUID | None]:
        # Die Vorschau darf nichts verändern (z. B. nachgeführte Mitgliedschaftsblöcke): alles in
        # einem Savepoint, der sofort zurückgerollt wird. Danach endet die Transaktion, damit die
        # Verbindung nicht über Warteschlange und Compile (bis 80 s) belegt bleibt (CONC-003).
        savepoint = db.begin_nested()
        try:
            prepared = prepare(db, user, tenant_id, request, preview=True)
            template_public_id = prepared.template.public_id if prepared.template is not None else None
        finally:
            if savepoint.is_active:
                savepoint.rollback()
        db.commit()
        return prepared, template_public_id

    prepared, template_public_id = await run_in_threadpool(prepare_and_release)
    compiled = prepared.compiled
    data = {**compiled.data, "node_marks": True} if with_node_boxes else compiled.data
    assets = RenderAssets(files=compiled.files, fonts=compiled.fonts)
    cache_key = _PreviewCache.key(tenant_id, data, assets, max_pages)
    output = _preview_cache.get(cache_key)
    if output is None:
        output = await get_renderer().render_preview(data, assets, max_pages=max_pages, tenant_id=tenant_id)
        _preview_cache.put(cache_key, output)
    boxes = [box.as_dict() for box in node_boxes(output.marks, data["page"])] if with_node_boxes else None
    return PreviewResult(
        pages=output.pages,
        diagnostics=prepared.diagnostics,
        page_count=output.page_count or len(output.pages),
        template_id=template_public_id,
        template_source=prepared.template_source,
        design_hash=prepared.design_hash,
        node_boxes=boxes,
        page_size=page_size_pt(data["page"]) if with_node_boxes else None,
        missing=list(prepared.missing) if request.data_mode == "data" else [],
    )


@dataclass
class PreviewPdf:
    pdf: bytes
    filename: str
    document_type: str
    protocol_id: uuid.UUID | None
    template_id: uuid.UUID | None
    # Klassifizierung (K8): Mindeststufe des Inhalts - ab «vertraulich» lehnt die Route den Download ab
    level: int = 0


async def preview_pdf(db: Session, user: CurrentUser | None, tenant_id: int, request: DocumentRequest, *, real_data: bool = True) -> PreviewPdf:
    """Vorschau des Studios als PDF zum Herunterladen (1.14, Studio P2): wie ``preview`` ohne
    Register-Eintrag, ohne Speicherung und ohne Versionsvergabe, aber als ganzes PDF. Das
    Wasserzeichen «Entwurf» setzt die Route bei echten Daten. ``real_data``: wie ein Export «alles
    oder nichts» (ensure_complete, 1.14) - fehlen Datenrechte oder ist es das PDF eines offenen
    Protokolls ohne Bearbeitungsrecht, entsteht kein PDF."""

    def prepare_and_release() -> tuple[PreparedDocument, uuid.UUID | None]:
        savepoint = db.begin_nested()
        try:
            prepared = prepare(db, user, tenant_id, request, preview=True)
            if real_data:
                ensure_complete(prepared)
            template_public_id = prepared.template.public_id if prepared.template is not None else None
        finally:
            if savepoint.is_active:
                savepoint.rollback()
        db.commit()
        return prepared, template_public_id

    prepared, template_public_id = await run_in_threadpool(prepare_and_release)
    compiled = prepared.compiled
    output = await get_renderer().render_pdf(compiled.data, RenderAssets(files=compiled.files, fonts=compiled.fonts), tenant_id=tenant_id)
    return PreviewPdf(
        pdf=output.pdf or b"",
        filename=_filename(prepared.meta.title or prepared.document_type, None),
        document_type=prepared.document_type,
        protocol_id=prepared.protocol.public_id if prepared.protocol is not None else None,
        template_id=template_public_id,
        level=int(prepared.level or 0),
    )


# Ausschnitte der Arbeitsfläche: höchstens so viele je Anfrage, höchstens so hoch (mm)
CANVAS_MAX_SNIPPETS = 24
CANVAS_SNIPPET_MAX_HEIGHT_MM = 600
# Rand oben/unten je Ausschnitt (Ober-/Unterlängen); die Arbeitsfläche zieht ihn wieder ab
CANVAS_SNIPPET_PAD_MM = 2


@dataclass
class CanvasResult:
    hints: dict[str, Any]
    brand: dict[str, Any]
    numbering: bool
    snippets: dict[str, bytes]
    diagnostics: list[Diagnostic]
    snippet_pad: float = CANVAS_SNIPPET_PAD_MM


def _area_width(content: TemplateContent, area: str) -> float:
    """Breite des Inhaltsbereichs in mm (Ausschnitte werden in dieser Breite gesetzt)."""
    width, _ = content.page.dimensions_mm()
    if area == "title_page":
        master = content.master(content.title_page.master) if content.title_page.master else None
    else:
        master = content.master(content.settings.default_master)
    if master is not None and master.orientation is not None:
        short, long = sorted(content.page.dimensions_mm())
        width = long if master.orientation == "landscape" else short
    margins = master.margins if master is not None and master.margins is not None else content.page.margins
    usable = width - margins.left - margins.right
    if area == "body" and content.page.columns > 1:
        usable = (usable - content.page.column_gap * (content.page.columns - 1)) / content.page.columns
    return max(usable, 10)


def _heading_counter(headings: list[dict[str, Any]]) -> list[int]:
    """Stand des Überschriftenzählers (wie Typsts counter(heading)) nach diesen Überschriften,
    damit die Nummern im Ausschnitt an der richtigen Stelle weiterzählen."""
    counts: list[int] = []
    for heading in headings:
        level = max(1, int(heading.get("level", 1)))
        while len(counts) < level:
            counts.append(0)
        counts = counts[:level]
        counts[level - 1] += 1
    return counts


def _without_breaks(node: Any) -> Any:
    """Seitenumbrüche entfernen: ein Ausschnitt ist genau eine Seite."""
    if isinstance(node, dict):
        return {key: _without_breaks(value) for key, value in node.items() if key != "break"} if node.get("t") != "pagebreak" else {"t": "stack", "id": node.get("id"), "s": {}, "children": [], "gap": 0}
    if isinstance(node, list):
        return [_without_breaks(item) for item in node]
    return node


async def canvas(db: Session, user: CurrentUser | None, tenant_id: int, request: DocumentRequest) -> CanvasResult:
    """Werte für die Arbeitsfläche des Designers: dieselbe Kompilierung wie die Vorschau, aber statt
    ganzer Seiten die aufgelösten Texte/Sichtbarkeiten (CanvasHints) und Fachkomponenten bzw.
    Tabellen als einzeln gerenderte SVG-Ausschnitte."""

    def prepare_and_release() -> PreparedDocument:
        # Wie preview(): nichts verändern, Verbindung vor dem Compile wieder freigeben.
        savepoint = db.begin_nested()
        try:
            prepared = prepare(db, user, tenant_id, request, preview=True)
        finally:
            if savepoint.is_active:
                savepoint.rollback()
        db.commit()
        return prepared

    prepared = await run_in_threadpool(prepare_and_release)
    compiled = prepared.compiled
    hints = compiled.canvas
    entries = list(hints.snippets.items())[:CANVAS_MAX_SNIPPETS]
    snippets: dict[str, bytes] = {}
    if entries:
        document = {
            **compiled.data,
            "snippets": [
                {
                    "width": _area_width(prepared.content, area),
                    "max_height": CANVAS_SNIPPET_MAX_HEIGHT_MM,
                    "pad": CANVAS_SNIPPET_PAD_MM,
                    "headings": _heading_counter(hints.headings[:before]),
                    "node": _without_breaks(node),
                }
                for _, (area, node, before) in entries
            ],
        }
        try:
            output = await get_renderer().render_svg(document, RenderAssets(files=compiled.files, fonts=compiled.fonts), tenant_id=tenant_id)
        except DocumentRenderError:
            # Erwartet bei fehlerhaften Vorlagen: die Vorschau meldet den Fehler am Element, die
            # Arbeitsfläche zeigt dann ihre Platzhalter.
            output = None
        if output is not None and len(output.pages) == len(entries):
            snippets = {key: page for (key, _), page in zip(entries, output.pages)}
    return CanvasResult(
        hints=hints.as_dict(),
        brand=compiled.data["brand"],
        numbering=compiled.data["settings"]["numbering"],
        snippets=snippets,
        diagnostics=prepared.diagnostics,
    )


# Länge des Titelteils im Dateinamen: der Name wird Teil des Objekt-Keys (validate_key, höchstens
# 1024 Zeichen; manche S3-Backends begrenzen ein Pfadsegment auf 255 Bytes). Ein Protokolltitel
# über ~980 Zeichen verhinderte sonst die PDF-Ablage (Nachtlauf 2026-11-25). Der volle Titel steht
# weiter in DocumentExport.title und im PDF.
_FILENAME_BASE_MAX = 120


_FILENAME_TRANSLIT = str.maketrans({"ä": "ae", "ö": "oe", "ü": "ue", "Ä": "Ae", "Ö": "Oe", "Ü": "Ue", "ß": "ss"})


def _filename(title: str, version: str | None) -> str:
    """Dateiname nur aus ASCII (Content-Disposition, Objektschlüssel). Umlaute und Akzente werden
    umschrieben statt ersetzt: «Präsenzliste» → «Praesenzliste», «Clôture» → «Cloture» (F-340)."""
    ascii_title = unicodedata.normalize("NFKD", (title or "").strip().translate(_FILENAME_TRANSLIT))
    ascii_title = "".join(char for char in ascii_title if not unicodedata.combining(char))
    base = re.sub(r"[^A-Za-z0-9._ -]+", "-", ascii_title).strip(" .-_") or "dokument"
    base = base[:_FILENAME_BASE_MAX].rstrip(" .-_") or "dokument"
    return f"{base}-{version}.pdf" if version else f"{base}.pdf"


def _generated_prefix() -> str:
    """Key-Präfix der erzeugten PDFs im Objektspeicher (Namespace «main», relativ zu STORAGE_ROOT)."""
    return key_from_legacy_path(str(Path(settings.export_root) / GENERATED_DIR))


def _store_pdf(db: Session, tenant_id: int, pdf: bytes, filename: str, user_id: int | None) -> StoredFile:
    """Legt das PDF im Objektspeicher ab und registriert es in der Transaktion des Aufrufers.
    Rollt der Aufrufer zurück, entfernt er das Objekt mit ``_discard_pdf``."""
    key = validate_key(f"{_generated_prefix()}/{uuid.uuid4().hex}-{filename}")
    store = get_object_store()
    store.put_bytes(db, MAIN, key, pdf, content_type="application/pdf")
    stored = StoredFile(
        tenant_id=tenant_id,
        original_name=filename,
        mime_type="application/pdf",
        storage_path=key,
        file_size_bytes=len(pdf),
        checksum_sha256=hashlib.sha256(pdf).hexdigest(),
        created_by=user_id,
    )
    db.add(stored)
    try:
        db.flush()
    except Exception:
        _discard_pdf(key)
        raise
    return stored


def _discard_pdf(key: str) -> None:
    """Objekt eines zurückgerollten Exports entfernen (die Registrierung ist mit zurückgerollt)."""
    try:
        get_object_store().discard_unregistered(MAIN, key)
    except StorageError as exc:
        logger.warning("Objekt %s eines abgebrochenen Exports nicht entfernt: %s", key, exc)


async def render(db: Session, user: CurrentUser | None, tenant_id: int, request: DocumentRequest) -> RenderResult:
    """PDF erzeugen und registrieren. DB-Arbeit (Vorbereitung, Speichern, Register) läuft im
    Threadpool, nur der Compile wird im Event-Loop erwartet (CONC-001/-003). Ändert sich die
    Protokollversion zwischen Vorbereitung und Speichern (paralleler Export), wird einmal neu
    gerendert - sonst trügen zwei PDFs dieselbe Versionsnummer (CONC-019).

    «Alles oder nichts» (1.14): fehlen der Person Datenrechte für den Inhalt, entsteht kein PDF
    (DocumentAccessMissing). Ausnahme ist nur das bereits gespeicherte PDF eines abgeschlossenen
    Protokolls, das sie lesen darf - ein PDF pro Protokollstand, dasselbe für alle Leser."""
    for attempt in range(2):
        export_public_id = _uuid7()
        # Prüfseite einmal festlegen: Vermerk, QR-Code, XMP und Export müssen dieselbe URL tragen.
        render_info = await run_in_threadpool(
            lambda: verify_render_info(export_public_id, base=verify_domain_service.tenant_verify_base_url(db, tenant_id))
        )
        prepared = await _prepare_off_loop(db, user, tenant_id, request, render_info=render_info, defer_missing=True)
        reused = await run_in_threadpool(_reuse_existing_export, db, request, prepared, render_info.verify_link, user=user)
        if reused is not None:
            return reused
        ensure_complete(prepared)
        compiled = prepared.compiled
        output = await get_renderer().render_pdf(compiled.data, RenderAssets(files=compiled.files, fonts=compiled.fonts), tenant_id=tenant_id)
        result = await run_in_threadpool(
            _finalize_render, db, user, tenant_id, request, prepared, output, export_public_id, render_info, retry_allowed=attempt == 0
        )
        if result is not None:
            return result
    raise RuntimeError("Protokollversion änderte sich während des Exports wiederholt")


# Register-Modell für Abfragen; DocumentRegistry (Modulname) erzeugt Einträge in _finalize_render
from app.models.entities import DocumentRegistry as _Registry  # noqa: E402


def missing_export_permissions(db: Session, user: CurrentUser) -> list[str]:
    """Berechtigungen, ohne die manche Exporte nicht möglich sind (Katalogschlüssel, z. B.
    «reports.personal»). Der Export-Dialog nennt sie vorab; fehlt eines davon für den konkreten
    Inhalt, entsteht kein Dokument (1.14, «alles oder nichts», ensure_complete).

    - reports.personal: Bussen anderer Personen und Ranglisten je Person
    - meetings.read_drafts: alle Protokolle statt nur der zugeordneten Vorlagen (eingeschränkter
      Leser) - betrifft Pendenzen, Sitzungen und Statistik
    - todos.read_all: alle Pendenzen ohne Protokoll statt nur der eigenen (1.14) - betrifft
      Pendenzenlisten und Statistik. Für fremde Exporte prüft der Inhalt dieses Recht
      (CONTENT_CHECKED_PERMISSIONS, exports_are_complete)."""
    from app.core.permissions import P
    from app.services.access_service import AccessService

    missing: list[str] = []
    if not user.can(P.REPORTS_PERSONAL):
        missing.append(str(P.REPORTS_PERSONAL))
    if AccessService()._is_restricted_reader(db, user):
        missing.append(str(P.MEETINGS_READ_DRAFTS))
    if not user.can(P.TODOS_READ_ALL):
        missing.append(str(P.TODOS_READ_ALL))
    return missing


# Rechte, die nicht pauschal, sondern je Inhalt über die Datenrechte-Marken eines Exports geprüft
# werden (permissions.lacking_export_access): «todos.read_all» ↔ Marke «todos» (Nutzerentscheid
# 9.12.2026 - ein Export ohne Pendenzen ohne Protokoll ist für alle offen, die den übrigen Inhalt
# lesen dürfen).
CONTENT_CHECKED_PERMISSIONS = frozenset({"todos.read_all"})


def exports_are_complete(db: Session, user: CurrentUser) -> bool:
    """Ob die Person alle Personen-, Bussen- und Protokolldaten sieht, soweit das nicht je Inhalt
    geprüft wird (siehe missing_export_permissions, CONTENT_CHECKED_PERMISSIONS). Grundlage dafür,
    ob fremde Exporte ohne Protokollbezug überhaupt lesbar sind (AccessService.export_file_allows):
    sie enthalten seit 1.14 immer alles, was ihr Inhalt verlangt."""
    return not [key for key in missing_export_permissions(db, user) if key not in CONTENT_CHECKED_PERMISSIONS]


def legacy_variant_clause():
    """SQL-Gegenstück zu permissions.is_legacy_variant: eingeschränkte bzw. persönliche Fassungen
    aus der Zeit vor 1.14 (nie mehr ausliefern, nie wiederverwenden)."""
    from sqlalchemy import and_

    options = DocumentExport.options_json
    return or_(
        options.contains({"personal": True}),
        func.coalesce(options["restricted"].astext, "[]").notin_(["[]", "false", "null", ""]),
        and_(DocumentExport.protocol_id.is_not(None), func.coalesce(options["view"].astext, FULL_VIEW) != FULL_VIEW),
    )


def export_access_clause(user: CurrentUser, *, protocol: bool):
    """SQL-Gegenstück zu permissions.may_read_export für Listen: Exporte, deren Inhalt nur
    Datenrechte verlangte, die die Person hat. Altbestand ohne Angabe: ohne Protokollbezug nur mit
    EXPORT_ACCESS_TAGS, vor Version 3 zusätzlich «todos». Eigene Exporte, Sicht und Altbestand
    eingeschränkter Fassungen regeln die Aufrufer (legacy_variant_clause)."""
    from sqlalchemy import and_, not_

    from app.documents.permissions import CONTACTS_ACCESS_VERSIONS, EXPORT_ACCESS_TAGS, TODOS_ACCESS_VERSION, lacking_export_access

    options = DocumentExport.options_json
    lacking = lacking_export_access(user)
    has_access = options.has_key("access").is_(True)
    conditions = [not_(options.contains({"access": [tag]})) for tag in lacking]
    if "contacts" in lacking:
        # Vor Version 2 schloss «writer» die E-Mail-Adressen ein
        current = or_(*(options.contains({"access_version": version}) for version in CONTACTS_ACCESS_VERSIONS))
        conditions.append(or_(current, not_(options.contains({"access": ["writer"]}))))
    if "todos" in lacking and not protocol:
        # Vor Version 3 waren Pendenzen ohne Protokoll nicht markiert
        conditions.append(options.contains({"access_version": TODOS_ACCESS_VERSION}))
    access_ok = and_(has_access, *conditions)
    legacy_ok = not ({*EXPORT_ACCESS_TAGS, *(() if protocol else ("todos",))} & set(lacking))
    return or_(not_(has_access), access_ok) if legacy_ok else access_ok


def closed_protocol_export_clause(db: Session, user: CurrentUser):
    """SQL-Gegenstück zu AccessService.closed_protocol_export + permissions.may_read_final_protocol_pdf:
    das PDF abgeschlossener, für ``user`` lesbarer Protokolle (Register «abgeschlossen») - dasselbe
    für alle Leser, ausser es enthält Kontaktdaten/Rollen bzw. Daten ausserhalb des Protokolls ohne
    das passende Recht. Eingeschränkte/persönliche Fassungen (Altbestand) nie."""
    from sqlalchemy import and_, false, not_

    from app.documents.permissions import CLOSED_PROTOCOL_GUARDED_TAGS, CONTACTS_ACCESS_VERSIONS, lacking_export_access
    from app.services.access_service import AccessService

    scope = AccessService().protocol_read_scope(db, user)
    if scope is not None and scope.mode == "none":
        return false()
    closed = select(Protocol.id).where(Protocol.tenant_id == user.current_tenant_id, Protocol.status == "abgeschlossen")
    if scope is not None:
        # Dieselbe Regel wie die App inkl. Lesekreisen (K2): ein Protokoll mit Kreis nur für Mitglieder
        closed = closed.where(scope.condition(Protocol))
    options = DocumentExport.options_json
    lacking = set(lacking_export_access(user))
    conditions = []
    for tag in sorted(lacking & CLOSED_PROTOCOL_GUARDED_TAGS):
        conditions.append(not_(options.contains({"access": [tag]})))
        if tag == "contacts":
            # Vor Version 2 schloss «writer» die E-Mail-Adressen ein
            current = or_(*(options.contains({"access_version": version}) for version in CONTACTS_ACCESS_VERSIONS))
            conditions.append(or_(current, not_(options.contains({"access": ["writer"]}))))
    # Mandantenweite Personen-/Finanzdaten nur mit denselben Rechten (permissions.may_read_final_protocol_pdf)
    for tag in sorted(lacking & {"writer", "finance"}):
        conditions.append(not_(and_(options.contains({"tenant_wide": True}), options.contains({"access": [tag]}))))
    # Nur das finale PDF (Register «abgeschlossen»), keine PDFs aus der Entwurfszeit
    final = select(_Registry.public_id).where(_Registry.tenant_id == user.current_tenant_id, _Registry.status_code == "abgeschlossen")
    return and_(
        DocumentExport.document_type == "protocol",
        DocumentExport.protocol_id.in_(closed),
        DocumentExport.public_id.in_(final),
        not_(legacy_variant_clause()),
        *conditions,
    )


def draft_protocol_export_clause(db: Session, user: CurrentUser):
    """SQL-Gegenstück zu permissions.may_read_draft_protocol_pdf: Protokoll-PDFs, die nicht das
    finale PDF eines abgeschlossenen Protokolls sind (Entwurf), nur für Personen mit
    Bearbeitungsrecht und den Datenrechten des Inhalts (Entscheid 10.12.2026)."""
    from sqlalchemy import and_, false, not_

    from app.services.access_service import AccessService

    if not user.can(P.MEETINGS_EDIT):
        return false()
    scope = AccessService().protocol_read_scope(db, user)
    readable = select(Protocol.id).where(Protocol.tenant_id == user.current_tenant_id)
    if scope is not None:
        if scope.mode == "none":
            return false()
        readable = readable.where(scope.readable(Protocol.id))
    return and_(
        DocumentExport.document_type == "protocol",
        DocumentExport.protocol_id.in_(readable),
        not_(legacy_variant_clause()),
        not_(DocumentExport.options_json.contains({"variant": True})),
        # Altbestand vor Version 3 zählt als «todos» (permissions.may_read_draft_protocol_pdf)
        export_access_clause(user, protocol=False),
    )


def _reusable_for(db: Session, export: DocumentExport, user: CurrentUser | None) -> bool:
    """Ein bestehendes Protokoll-PDF nur liefern, wenn die Person es auch laden darf
    (AccessService.export_file_allows) - sonst bekäme sie 404 statt eines PDFs. Ohne Person
    (Auto-PDF, Systemlauf) jedes PDF, das keine Fassung aus der Zeit vor 1.14 ist."""
    if is_legacy_variant(export.options_json, protocol_related=True):
        return False
    if user is None or export.stored_file_id is None:
        return user is None
    from app.services.access_service import AccessService

    return AccessService().export_file_allows(db, user, export.stored_file_id)


def _verify_base(url: str | None) -> str:
    return (url or "").split("?", 1)[0].rstrip("/")


def _reuse_existing_export(
    db: Session, request: DocumentRequest, prepared: PreparedDocument, verify_link: str | None, *, user: CurrentUser | None = None
) -> RenderResult | None:
    """Ein Protokoll-PDF entsteht nur, wenn sich etwas geändert hat - ein PDF pro Protokollstand,
    dasselbe für alle (1.14). Abgeschlossen: immer das finale PDF (_reuse_closed_export). Sonst das
    letzte PDF, wenn Inhalt (content_hash), Gestaltung (design_hash), Status, Sprache, Vorlage,
    Optionen und Prüf-Link gleich sind - gleiche Dokument-ID, gleiche Version; jede Änderung ergibt
    wie bisher ein neues PDF (next_version zählt die Version dann hoch). Auszüge und Exporte mit
    eigenem Titel werden nie wiederverwendet. Fehlen der Person Datenrechte für den Entwurf,
    wird nichts geliefert (ensure_complete prüft danach)."""
    protocol = prepared.protocol
    if protocol is None or prepared.document_type != "protocol" or prepared.version is None or prepared.title_overridden:
        return None
    if protocol.status == "abgeschlossen":
        return _reuse_closed_export(db, request, prepared, user=user)
    if prepared.missing or prepared.draft_without_edit:
        return None
    from sqlalchemy import not_

    latest = db.execute(
        select(DocumentExport, _Registry.status_code)
        .join(_Registry, _Registry.public_id == DocumentExport.public_id)
        .where(
            DocumentExport.tenant_id == protocol.tenant_id,
            DocumentExport.protocol_id == protocol.id,
            DocumentExport.document_type == "protocol",
            DocumentExport.content_hash.is_not(None),
            not_(legacy_variant_clause()),
            not_(DocumentExport.options_json.contains({"variant": True})),
        )
        .order_by(DocumentExport.created_at.desc(), DocumentExport.id.desc())
        .limit(1)
    ).first()
    if latest is None:
        return None
    export, status_code = latest
    options = export.options_json or {}
    unchanged = (
        export.stored_file_id is not None
        and status_code == protocol.status
        and export.content_hash == prepared.content_hash
        and export.design_hash == prepared.design_hash
        and export.language == prepared.language
        and export.template_id == (prepared.template.id if prepared.template is not None else None)
        and options.get("options") == request.options.model_dump(mode="json")
        # Prüf-Adresse ohne Dokument-ID («…?id=<id>» ist bei jedem PDF anders): gewechselte
        # Prüf-Domain ergibt ein neues PDF, sonst bleibt es dasselbe
        and _verify_base(options.get("verify_url")) == _verify_base(verify_link)
        # Anzeige der Organisation auf der Prüfseite (Mandanten-ID im XMP) unverändert
        and bool(options.get("identity")) == bool(db.scalar(select(Tenant.verify_show_identity).where(Tenant.id == protocol.tenant_id)))
        and _reusable_for(db, export, user)
    )
    if not unchanged:
        return None
    stored = db.get(StoredFile, export.stored_file_id)
    if stored is None or stored.tenant_id != protocol.tenant_id:
        return None
    return RenderResult(export=export, stored_file=stored)


def reuse_closed_export(db: Session, user: CurrentUser | None, request: DocumentRequest, prepared: PreparedDocument) -> RenderResult | None:
    """Finales PDF eines abgeschlossenen Protokolls, falls vorhanden und für diese Person lesbar -
    für die Route, die damit den Umweg über den job-worker spart. Gleiche Regeln wie render()."""
    return _reuse_closed_export(db, request, prepared, user=user)


def _reuse_closed_export(
    db: Session, request: DocumentRequest, prepared: PreparedDocument, *, user: CurrentUser | None = None
) -> RenderResult | None:
    """Abgeschlossenes Protokoll: das finale PDF bleibt dasselbe (gleiche Dokument-ID, gleiche
    Bytes, gleicher Prüf-Hash) - für alle Leser und egal wie oft es geöffnet wird; erst nach
    Zurückstufen und erneutem Abschluss entsteht eine neue Version (supersede_closed_exports gibt
    dann die alten Dateien frei und nimmt ihren Titel aus dem Register). Neu gerendert wird nur,
    wenn jemand ausdrücklich etwas anderes verlangt: andere Sprache, andere Vorlage, andere Optionen
    oder ein abweichender Titel - oder wenn es noch kein finales PDF gibt. Das Leserecht am
    Protokoll hat prepare() geprüft; geliefert wird nur ein PDF, das die Person laden darf."""
    protocol = prepared.protocol
    if protocol is None or prepared.document_type != "protocol" or protocol.status != "abgeschlossen" or prepared.title_overridden:
        return None
    from sqlalchemy import not_

    closed = select(_Registry.public_id).where(
        _Registry.tenant_id == protocol.tenant_id,
        _Registry.source_public_id == protocol.public_id,
        _Registry.document_type == "protocol",
        _Registry.status_code == "abgeschlossen",
        # Titel fehlt nur bei PDFs eines früheren, inzwischen ersetzten Abschlusses
        _Registry.title.is_not(None),
    )
    candidates = db.scalars(
        select(DocumentExport)
        .where(
            DocumentExport.tenant_id == protocol.tenant_id,
            DocumentExport.protocol_id == protocol.id,
            DocumentExport.document_type == "protocol",
            DocumentExport.stored_file_id.is_not(None),
            DocumentExport.public_id.in_(closed),
            # Eingeschränkte bzw. persönliche Fassungen aus der Zeit vor 1.14 nie
            not_(legacy_variant_clause()),
        )
        .order_by(DocumentExport.created_at.desc(), DocumentExport.id.desc())
    ).all()
    # Nur ausdrücklich Verlangtes zählt: das Auto-PDF beim Abschliessen entsteht ohne Person (Sprache
    # des Mandanten, Standardoptionen); «PDF öffnen» in einer anderen UI-Sprache ist dasselbe Dokument.
    wanted_template = prepared.template.id if prepared.template is not None else None
    wanted_options = request.options.model_dump(mode="json")
    explicit_options = "options" in request.model_fields_set
    for export in candidates:
        if request.language and export.language != prepared.language:
            continue
        if request.template_id is not None and export.template_id != wanted_template:
            continue
        if explicit_options and (export.options_json or {}).get("options") != wanted_options:
            continue
        # K9-Zusatz: nach dem Veröffentlichen gilt nur ein PDF mit Vermerk «Öffentlich»; das
        # frühere bleibt als Fassung im Verlauf und auf der Prüfseite (als ersetzt) prüfbar
        if bool((export.options_json or {}).get("public_mark")) != prepared.public_mark:
            continue
        if not _reusable_for(db, export, user):
            continue
        stored = db.get(StoredFile, export.stored_file_id)
        if stored is None or stored.tenant_id != protocol.tenant_id:
            continue
        return RenderResult(export=export, stored_file=stored)
    return None


def _finalize_render(
    db: Session,
    user: CurrentUser | None,
    tenant_id: int,
    request: DocumentRequest,
    prepared: PreparedDocument,
    output: RenderOutput,
    export_public_id: uuid.UUID,
    render_info: RenderInfo,
    *,
    retry_allowed: bool,
) -> RenderResult | None:
    """Nacharbeit eines Renders im Threadpool. None: Version hat sich inzwischen geändert, der
    Aufrufer rendert neu."""
    meta = prepared.meta
    if prepared.version is not None and prepared.protocol is not None:
        # Versionsvergabe serialisieren: Sperre bis zum Commit unten, dann mit dem aktuellen Stand
        # vergleichen.
        locked = lock_row(db, prepared.protocol)
        # Gleichzeitig entstandenes PDF (z. B. Auto-PDF beim Abschliessen und «PDF öffnen»
        # parallel): unter der Sperre erneut prüfen, dann bleibt es bei einem einzigen.
        reused = _reuse_existing_export(db, request, prepared, render_info.verify_link, user=user)
        if reused is not None:
            db.rollback()  # Sperre freigeben; gespeichert wird nichts
            db.refresh(reused.export)
            db.refresh(reused.stored_file)
            return reused
        if next_version(db, locked, prepared.content_hash) != prepared.version and retry_allowed:
            db.rollback()
            return None
    tenant = db.get(Tenant, tenant_id)
    pdf = add_document_xmp(
        output.pdf or b"",
        DocumentXmp(
            document_id=str(export_public_id),
            # Mandanten-ID nur, wenn der Mandant seine Anzeige auf der Prüfseite freigegeben hat.
            tenant_id=str(tenant.public_id) if tenant is not None and tenant.verify_show_identity else "",
            document_type=prepared.document_type,
            version=meta.version or "",
            content_hash=prepared.content_hash,
            design_hash=prepared.design_hash,
            template_revision=str(prepared.revision.public_id) if prepared.revision is not None else "",
            verify_url=render_info.verify_link or "",
        ),
    )
    # Hash über genau die Bytes, die ausgeliefert werden.
    sha256 = hashlib.sha256(pdf).hexdigest()

    major = minor = None
    protocol = prepared.protocol
    if prepared.version is not None and protocol is not None:
        major, new_minor, new_final = prepared.version
        protocol.version_major = major
        protocol.version_minor = new_minor
        protocol.version_final_minor = new_final
        minor = new_final if major else new_minor
        db.add(protocol)
    # Seit 1.14 entsteht ein PDF nur vollständig (ensure_complete): jedes Protokoll-PDF ist das
    # gemeinsame PDF dieses Stands - keine Fassungen je Person oder Sicht mehr. Ausdrücklich
    # abweichende Exporte abgeschlossener Protokolle bleiben Varianten (_is_variant).
    ensure_complete(prepared)
    variant = _is_variant(db, user, request, prepared)
    # Datei, StoredFile, Export und Register-Eintrag gemeinsam: scheitert ein Teil, gibt es
    # nichts (die Datei wird beim Rollback entfernt).
    stored = _store_pdf(db, tenant_id, pdf, _filename(meta.title, meta.version), user.user_id if user else None)
    try:
        export = DocumentExport(
            public_id=export_public_id,
            tenant_id=tenant_id,
            protocol_id=protocol.id if protocol is not None else None,
            document_type=prepared.document_type,
            title=meta.title,
            version_label=meta.version,
            version_major=major,
            version_minor=minor,
            content_hash=prepared.content_hash,
            design_hash=prepared.design_hash,
            template_id=prepared.template.id if prepared.template is not None else None,
            template_revision_id=prepared.revision.id if prepared.revision is not None else None,
            brand_revision_id=prepared.brand_revision.id if prepared.brand_revision is not None else None,
            options_json={
                "options": request.options.model_dump(mode="json"),
                "params": request.params,
                "template_source": prepared.template_source,
                # Prüf-Link genau wie im PDF (Prüf-Domain des Mandanten kann später wechseln)
                "verify_url": render_info.verify_link,
                # Seit 1.14 immer die volle Sicht (permissions.is_legacy_variant erkennt Altbestand)
                "view": FULL_VIEW,
                **({"variant": True} if variant else {}),
                # Datenrechte, die der Inhalt verlangte (Mitgliederdaten, Finanzen): fremde Exporte
                # ohne Protokollbezug nur mit denselben Rechten (permissions.may_read_export)
                "access": sorted(prepared.ctx.used_access),
                # Mandantenweite Personen-/Finanzdaten: finales PDF eines abgeschlossenen Protokolls
                # nur mit denselben Rechten (permissions.may_read_final_protocol_pdf)
                **({"tenant_wide": True} if prepared.ctx.tenant_wide_access else {}),
                "access_version": EXPORT_ACCESS_VERSION,
                # Mandanten-ID im XMP nur mit freigegebener Anzeige (TYPST-011): Wechsel ergibt ein neues PDF
                "identity": bool(tenant is not None and tenant.verify_show_identity),
                # Vermerk «Öffentlich» (K9-Zusatz): _reuse_closed_export unterscheidet danach
                **({"public_mark": True} if prepared.public_mark else {}),
            },
            language=prepared.language,
            stored_file_id=stored.id,
            created_by=user.user_id if user else None,
            # Klassifizierung (K3): Mindeststufe aus Protokoll und Datenmarken; die Datei erbt sie
            classification_min=prepared.level,
        )
        stored.classification_min = prepared.level
        db.add(stored)
        db.add(export)
        db.add(
            DocumentRegistry(
                public_id=export_public_id,
                tenant_id=tenant_id,
                sha256=sha256,
                document_type=prepared.document_type,
                title=meta.title,
                status_code=protocol.status if protocol is not None and prepared.document_type == "protocol" and not variant else None,
                version_major=major,
                version_minor=minor,
                version_label=meta.version,
                content_hash=prepared.content_hash,
                design_hash=prepared.design_hash,
                source_public_id=protocol.public_id if protocol is not None else None,
                title_overridden=prepared.title_overridden,
                # Seitenvergleich der Prüfseite, falls die Datei später verändert wird
                page_fingerprints=page_fingerprints.compute(str(export_public_id), pdf),
                created_by=user.user_id if user else None,
                # Klassifizierung (K8): ab «vertraulich» bestätigt die Prüfseite nur «echt»
                classification=int(prepared.level or 0),
            )
        )
        db.flush()
        if protocol is not None and not variant:
            # Logisches Dokument im Dateien-Tab (feature/document-management): neuer Inhalt = neue
            # Version, gleicher Inhalt ersetzt nur die Darstellung. Vor dem Freigeben älterer
            # Dateien, damit der Backfill sie noch als Versionen übernehmen kann.
            from app.services import protocol_export_document_service

            protocol_export_document_service.record_export(db, protocol=protocol, export=export, stored_file=stored)
        # Ältere Dateien als Tombstones in derselben Transaktion (S3-008); physisch löscht der
        # Job storage_purge nach dem Commit. Dateien von Dokumentversionen bleiben (_release_files).
        if not variant:
            _prune_superseded_files(db, export)
        db.commit()
    except Exception:
        db.rollback()
        _discard_pdf(stored.storage_path)
        raise
    db.refresh(export)
    return RenderResult(export=export, stored_file=stored)


def _without_document_versions(db: Session, exports: list[DocumentExport]) -> list[DocumentExport]:
    """Exporte, deren Datei zu einer Version eines logischen Dokuments gehört (document_file,
    Dateien-Tab), werden nie freigegeben - sonst verschwände die Version still aus der Historie."""
    candidate_ids = {export.stored_file_id for export in exports if export.stored_file_id is not None}
    if not candidate_ids:
        return exports
    versioned = set(db.scalars(select(DocumentFile.stored_file_id).where(DocumentFile.stored_file_id.in_(candidate_ids))))
    return [export for export in exports if export.stored_file_id not in versioned]


def _release_files(db: Session, exports: list[DocumentExport]) -> list[str]:
    """Löst die PDF-Datei (StoredFile) von Exporten; Export-Zeile und Register-Eintrag bleiben
    (Verlauf und Echtheitsprüfung über den Hash). Die Objekte werden in der Transaktion des
    Aufrufers als gelöscht registriert (Tombstone, S3-008) - ein Rollback nimmt beides zurück,
    physisch entfernt sie der Job storage_purge nach dem Commit. Gibt die Keys zurück."""
    exports = _without_document_versions(db, exports)
    file_ids = {export.stored_file_id for export in exports if export.stored_file_id is not None}
    for export in exports:
        export.stored_file_id = None
    db.flush()
    keys: list[str] = []
    store = get_object_store()
    for file_id in file_ids:
        still_used = db.scalar(select(DocumentExport.id).where(DocumentExport.stored_file_id == file_id).limit(1))
        stored = db.get(StoredFile, file_id)
        if still_used is not None or stored is None:
            continue
        keys.append(stored.storage_path)
        db.delete(stored)
    db.flush()
    for key in keys:
        try:
            store.delete(db, MAIN, key)
        except InvalidObjectKey:
            logger.warning("Ungültiger Speicher-Key eines Exports übersprungen: %s", key)
    return keys


def _prune_superseded_files(db: Session, export: DocumentExport) -> list[str]:
    """Audit MAIN-BE-004 (aus main übernommen): Jeder Export legte eine neue Datei samt StoredFile
    an, die nie gelöscht wurde - das Speicherkontingent wuchs mit jedem Export. Bei Protokollen
    bleibt nur die Datei des neuesten Exports: ein PDF pro Protokollstand (1.14). Ältere Fassungen
    je Person oder Sicht aus früheren Versionen werden dabei mit freigegeben. Auszüge und andere
    Dokumente sind jeweils eigene Dokumente und laufen über die Altersfrist
    (cleanup_old_generated_exports)."""
    if export.protocol_id is None or export.document_type != "protocol":
        return []
    older = list(db.scalars(
        select(DocumentExport).where(
            DocumentExport.protocol_id == export.protocol_id,
            DocumentExport.document_type == "protocol",
            DocumentExport.id != export.id,
            DocumentExport.stored_file_id.is_not(None),
            # Varianten (eigener Titel, Sprache …) bleiben bis zur Aufbewahrungsfrist
            not_(DocumentExport.options_json.contains({"variant": True})),
        )
    ))
    return _release_files(db, older)


def supersede_closed_exports(db: Session, protocol: Protocol) -> list[str]:
    """Erneuter Abschluss nach einer Korrektur (Datenschutz-Audit F, Paket 7): die PDFs des
    früheren Abschlusses zeigen den alten, ggf. falschen Inhalt. Ihre Dateien werden sofort
    gelöscht (nicht erst nach der Aufbewahrungsfrist), die Register-Einträge behalten nur den
    Hash - ohne Titel. Die Prüfseite meldet sie über is_superseded als ersetzt, sobald das neue PDF
    erzeugt ist. In Dokumentenverwaltung übernommene Versionen bleiben (_without_document_versions).
    In der Transaktion des Aufrufers; gibt die gelöschten Keys zurück."""
    previous = select(DocumentRegistry.public_id).where(
        DocumentRegistry.tenant_id == protocol.tenant_id,
        DocumentRegistry.source_public_id == protocol.public_id,
        DocumentRegistry.document_type == "protocol",
        DocumentRegistry.status_code == "abgeschlossen",
    )
    exports = list(db.scalars(
        select(DocumentExport).where(
            DocumentExport.protocol_id == protocol.id,
            DocumentExport.document_type == "protocol",
            DocumentExport.public_id.in_(previous),
            DocumentExport.stored_file_id.is_not(None),
        )
    ))
    keys = _release_files(db, exports) if exports else []
    db.execute(
        update(DocumentRegistry)
        .where(DocumentRegistry.public_id.in_(previous), DocumentRegistry.title.is_not(None))
        .values(title=None)
        .execution_options(synchronize_session=False)
    )
    return keys


def _protected_export_ids(db: Session) -> set[int]:
    """Neuester Protokoll-Export abgeschlossener Protokolle: das finale PDF bleibt über die
    Aufbewahrungsfrist hinaus abrufbar (MAIN-BE-004). Fassungen je Person oder Sicht aus der Zeit
    vor 1.14 zählen nicht (nie mehr ausgeliefert) und laufen über die Frist aus."""
    from sqlalchemy import not_

    ranked = (
        select(
            DocumentExport.id,
            func.row_number()
            .over(
                partition_by=DocumentExport.protocol_id,
                order_by=(DocumentExport.created_at.desc(), DocumentExport.id.desc()),
            )
            .label("rank"),
        )
        .join(Protocol, Protocol.id == DocumentExport.protocol_id)
        .where(
            Protocol.status == "abgeschlossen", DocumentExport.document_type == "protocol", not_(legacy_variant_clause()),
            not_(DocumentExport.options_json.contains({"variant": True})),
        )
        .subquery()
    )
    return set(db.scalars(select(ranked.c.id).where(ranked.c.rank == 1)))


def _uuid7() -> uuid.UUID:
    """UUIDv7 wie die DB-Vorgabe (uuidv7()), damit die Dokument-ID vor dem Rendern feststeht."""
    import os
    import time

    timestamp_ms = int(time.time() * 1000) & ((1 << 48) - 1)
    rand_a = int.from_bytes(os.urandom(2), "big") & 0xFFF
    rand_b = int.from_bytes(os.urandom(8), "big") & ((1 << 62) - 1)
    return uuid.UUID(int=(timestamp_ms << 80) | (0x7 << 76) | (rand_a << 64) | (0b10 << 62) | rand_b)


def cleanup_old_generated_exports(db: Session | None = None, *, retention_days: int | None = None) -> dict:
    """Retention-Job (main.py export_cleanup_loop): löscht alte Objekte unter
    EXPORT_ROOT/generated im Objektspeicher. Das Dokumentenregister bleibt unangetastet:
    ausgelieferte PDFs sind über ihren Hash dauerhaft prüfbar.

    Mit ``db`` (Hintergrund-Loop, MAIN-BE-004 aus main) zuerst auf DB-Basis: Exporte älter als
    die Frist verlieren ihre Datei samt StoredFile (sonst blieben die Bytes im
    Speicherkontingent und ein Link zeigte auf eine fehlende Datei), ausgenommen der neueste
    Export abgeschlossener Protokolle. Danach entfernt der Objekt-Sweep verwaiste Objekte ohne
    Zeile, ebenfalls ohne die geschützten. Löschungen sind Tombstones, die der Job
    storage_purge nach dem Commit physisch entfernt; bei einem Write-Fence (Cutover/Wartung)
    ist für diesen Lauf Schluss (S3-008)."""
    retention = retention_days if retention_days is not None else settings.export_retention_days
    cutoff_timestamp = datetime.now(UTC).timestamp() - retention * 86400
    released = 0
    protected_keys: set[str] = set()
    session = db if db is not None else SessionLocal()
    if db is None:
        bind_system_scope(session, "job:export_cleanup")
    store = get_object_store()
    try:
        if db is not None:
            protected = _protected_export_ids(db)
            cutoff = datetime.fromtimestamp(cutoff_timestamp, tz=UTC)
            expired = _without_document_versions(db, [
                export
                for export in db.scalars(
                    select(DocumentExport).where(DocumentExport.created_at < cutoff, DocumentExport.stored_file_id.is_not(None))
                )
                if export.id not in protected
            ])
            try:
                _release_files(db, expired)
                db.commit()
            except StorageWriteFenced:
                db.rollback()
                return {"deleted": 0, "released": 0}
            released = len(expired)
            if protected:
                protected_keys = set(
                    db.scalars(
                        select(StoredFile.storage_path)
                        .join(DocumentExport, DocumentExport.stored_file_id == StoredFile.id)
                        .where(DocumentExport.id.in_(protected))
                    )
                )
        deleted = 0
        try:
            prefix = _generated_prefix() + "/"
        except ValueError:
            prefix = None
        if prefix is not None:
            referenced = set(session.scalars(select(StoredFile.storage_path).where(StoredFile.storage_path.startswith(prefix))))
            stale = [
                info.key
                for info in store.list(MAIN, prefix)
                if info.last_modified is not None
                and info.last_modified.timestamp() < cutoff_timestamp
                and info.key not in protected_keys
                and info.key not in referenced
            ]
            if stale:
                # Schon gelöscht, nur physisch noch nicht entfernt: nicht erneut registrieren.
                pending = set(session.scalars(select(StorageObject.key).where(
                    StorageObject.namespace == MAIN, StorageObject.status == "deleted",
                    StorageObject.purge_pending.is_(True), StorageObject.key.in_(stale))))
                stale = [key for key in stale if key not in pending]
            try:
                for key in stale:
                    store.delete(session, MAIN, key)
                session.commit()
                deleted = len(stale)
            except StorageWriteFenced:
                session.rollback()
    finally:
        if db is None:
            session.close()
    if db is not None:
        return {"deleted": deleted, "released": released}
    return {"deleted": deleted}


__all__ = [
    "DocumentPermissionError",
    "DocumentRequest",
    "ExportOptions",
    "PreparedDocument",
    "PreviewResult",
    "RenderResult",
    "canonical_protocol_hash",
    "cleanup_old_generated_exports",
    "content_json",
    "parse_content",
    "prepare",
    "preview",
    "render",
    "short_document_id",
    "verify_render_info",
]
