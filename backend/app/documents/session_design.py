"""Gestaltung der Sitzungsdokumente einer Sitzungsvorlage (Designer D4, 1.15).

Gemeinsame Logik für den Reiter PDF/Einladung im Vorlagen-Editor (``list_session_designs``) und das
Seitenpanel «Design ändern» im Protokoll: welche Gestaltung gilt (Zuweisung der Sitzungsvorlage,
sonst Standard der Organisation, sonst hocX), ob sie allein dieser Sitzungsvorlage gehört, wer sie
sonst noch verwendet und ob im Designer ein offener Entwurf liegt.

«So übernehmen» im Protokoll (Entscheid 10.12.2026) wirkt immer auf die Gestaltung der
Sitzungsvorlage, nie auf das einzelne Protokoll. Es prüft und veröffentlicht direkt; der Designer
bleibt zweistufig. Regeln:

- Gehört die Gestaltung allein dieser Sitzungsvorlage, genügt ``templates.edit`` (wie beim
  Veröffentlichen im Designer). Eine geteilte oder Standard-Gestaltung ändern nur Personen mit
  ``settings.manage``; alle anderen gehen den Weg «nur für diese Sitzungsvorlage» (Kopie). Eine
  Vorlage von hocX lässt sich nur so anpassen.
- Ein offener Entwurf einer anderen Person sperrt das Übernehmen (er würde sonst mitveröffentlicht).
  Der eigene Entwurf wird mitveröffentlicht; das Panel zeigt ihn deshalb schon in der Vorschau.
- Das Panel ändert nur Stil, Hauptfarbe und Abschnitte ein/aus (``QuickChanges``); alles andere
  bleibt im Designer. Der Vermerk der Klassifizierung (K3) gehört nicht zur Vorlage und lässt sich
  hier nicht übersteuern (typst/main.typ, Vordergrund jeder Seite).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.documents import template_service
from app.documents.appearance import AppearanceBase
from app.documents.layout import TemplateContent, content_json, parse_content
from app.documents.locking import lock_row
from app.documents.simple import match_block
from app.documents.template_service import ResolvedTemplate, TemplateStateError
from app.models import DocumentTemplate, DocumentTemplateRevision, Template

# Abschnitte, die das Panel nicht zum Ein-/Ausschalten anbietet (reine Abstände und Umbrüche)
_LAYOUT_ONLY = {"divider", "spacer", "page_break"}

DraftState = Literal["none", "own", "shared", "foreign"]


class DesignConflictError(TemplateStateError):
    """Zustand passt nicht mehr (HTTP 409): andere Gestaltung als geladen oder fremder Entwurf."""


@dataclass
class SessionDesignState:
    document_type: str
    resolved: ResolvedTemplate
    # Gehört allein dieser Sitzungsvorlage (Schreibende veröffentlichen selbst)
    owned: bool
    # Sitzungsvorlagen, die diese Gestaltung verwenden (inkl. dieser)
    used_in: list[Template]
    # Gestaltung der Organisation (keine Vorlage von hocX)
    tenant_design: bool
    draft: DocumentTemplateRevision | None

    @property
    def template(self) -> DocumentTemplate:
        return self.resolved.template

    @property
    def is_default(self) -> bool:
        return self.resolved.source != "protocol_template"

    def draft_state(self, user_id: int | None) -> DraftState:
        return draft_state(self.draft, user_id)


def draft_state(draft: DocumentTemplateRevision | None, user_id: int | None) -> DraftState:
    """``own``: Entwurf, den diese Person angelegt und allein geändert hat. ``shared``: von dieser Person
    angelegt, aber (auch) von anderen geändert; bleibt so, selbst wenn sie zuletzt wieder speichert.
    ``foreign``: von einer anderen Person angelegt."""
    if draft is None:
        return "none"
    if user_id is None or draft.created_by != user_id:
        return "foreign"
    if draft.shared_draft or draft.updated_by != user_id:
        return "shared"
    return "own"


def session_design_state(
    db: Session, tenant_id: int, session_template: Template, document_type: str, *, usage: dict[int, list[Template]] | None = None,
) -> SessionDesignState:
    """Geltende Gestaltung eines Sitzungsdokuments (``ValueError``, wenn keine verfügbar ist)."""
    resolved = template_service.resolve_template(db, tenant_id, document_type, protocol_template_id=session_template.id)
    owner = template_service.session_owners(db, [resolved.template.id]).get(resolved.template.id)
    if usage is None:
        usage = template_service.design_usage(db, tenant_id)
    tenant_design = resolved.template.tenant_id == tenant_id
    return SessionDesignState(
        document_type=document_type,
        resolved=resolved,
        # Eine Vorlage von hocX gehört nie einer Sitzungsvorlage, auch wenn sie ihr allein zugewiesen ist
        owned=tenant_design and resolved.source == "protocol_template" and owner == session_template.id,
        used_in=list(usage.get(resolved.template.id, [])),
        tenant_design=tenant_design,
        draft=template_service.draft_revision(db, resolved.template) if tenant_design else None,
    )


# ── Schnellanpassung im Protokoll ────────────────────────────────────────────


class QuickChanges(BaseModel):
    """Was das Panel ändert. Nicht gesendete Felder bleiben, ``null`` = wie im Erscheinungsbild."""

    model_config = ConfigDict(extra="forbid")

    appearance_base: AppearanceBase | None = None
    primary: str | None = Field(None, pattern=r"^#[0-9A-Fa-f]{6}$")
    # Knoten-ID (oberste Ebene des Inhalts) → eingeblendet
    sections: dict[str, bool] = Field(default_factory=dict, max_length=500)


def working_content(db: Session, template: DocumentTemplate, user_id: int | None) -> tuple[TemplateContent, DraftState]:
    """Ausgangsstand des Panels: der eigene Entwurf, sonst die veröffentlichte Fassung."""
    draft = template_service.draft_revision(db, template) if template.tenant_id is not None else None
    state = draft_state(draft, user_id)
    revision = draft if state == "own" else template_service.published_revision(db, template)
    if revision is None:
        raise TemplateStateError("apiError.templateNotPublished")
    return template_service.revision_content(revision), state


def sections(content: TemplateContent) -> list[dict[str, Any]]:
    """Abschnitte (oberste Ebene des Inhalts) mit Baustein-Schlüssel des Einfach-Modus."""
    result = []
    for node in content.body:
        if node.type in _LAYOUT_ONLY:
            continue
        raw = node.model_dump(mode="json")
        result.append({"id": node.id, "block": match_block(raw), "enabled": node.enabled})
    return result


def apply_quick_changes(content: TemplateContent, changes: QuickChanges) -> TemplateContent:
    """Änderungen des Panels auf einen Inhalt anwenden (dieselbe Wirkung wie im Einfach-Modus:
    Farbe setzt Haupt- und Überschriftenfarbe). Unbekannte Abschnitte: Stand hat sich geändert."""
    data = content_json(content)
    overrides = dict(data["settings"].get("brand_overrides") or {})
    if "appearance_base" in changes.model_fields_set:
        overrides["appearance_base"] = changes.appearance_base
    if "primary" in changes.model_fields_set:
        overrides["primary"] = changes.primary
        overrides["heading"] = changes.primary
    data["settings"]["brand_overrides"] = overrides
    by_id = {node["id"]: node for node in data["body"]}
    for node_id, enabled in changes.sections.items():
        node = by_id.get(node_id)
        if node is None or node.get("type") in _LAYOUT_ONLY:
            raise DesignConflictError("apiError.designChanged")
        node["enabled"] = enabled
    return parse_content(data)


def apply_to_session_design(
    db: Session,
    tenant_id: int,
    session_template: Template,
    document_type: str,
    *,
    expected_template: DocumentTemplate,
    scope: Literal["design", "session"],
    changes: QuickChanges,
    copy_name: str | None,
    user_id: int | None,
    may_publish_shared: bool,
) -> tuple[DocumentTemplate, bool]:
    """«So übernehmen»: Änderungen speichern und sofort veröffentlichen. ``scope="design"`` ändert
    die geltende Gestaltung (geteilt nur mit ``may_publish_shared``), ``scope="session"`` legt
    vorher die eigene Kopie für diese Sitzungsvorlage an (``customize_session_design``).
    Gibt die geänderte Gestaltung zurück und ob eine Kopie entstand."""
    # Zuweisungen des Mandanten nacheinander (wie customize_session_design, F-130): zwei
    # gleichzeitige Übernahmen sehen so denselben Stand und legen keine zweite Kopie an.
    template_service.lock_session_assignments(db, tenant_id)
    state = session_design_state(db, tenant_id, session_template, document_type)
    if state.template.id != expected_template.id:
        raise DesignConflictError("apiError.designChanged")
    base, base_state = working_content(db, state.template, user_id)
    copied = False
    if scope == "design" or state.owned:
        if not state.tenant_design:
            raise TemplateStateError("apiError.systemTemplate")
        if not state.owned and not may_publish_shared:
            raise PermissionError("publish_shared")
        target = state.template
    else:
        target = template_service.customize_session_design(db, tenant_id, session_template, document_type, name=copy_name or state.template.name, user_id=user_id)
        copied = target.id != state.template.id
    if target.tenant_id != tenant_id:
        # Nie eine Vorlage von hocX (oder eines anderen Mandanten) ändern
        raise TemplateStateError("apiError.systemTemplate")
    target = lock_row(db, target)
    draft = template_service.draft_revision(db, target, refresh=True)
    current = draft_state(draft, user_id)
    if current in ("foreign", "shared") or (current == "own" and base_state != "own" and not copied):
        # Fremder Entwurf, oder seit dem Laden ist ein Entwurf entstanden: nicht mitveröffentlichen
        raise DesignConflictError("apiError.foreignDraft")
    content = apply_quick_changes(base, changes)
    template_service.save_draft(db, target, content, expected_lock_version=None, user_id=user_id, note="quick:protocol")
    template_service.publish(db, target, user_id=user_id)
    return target, copied
