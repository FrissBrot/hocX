"""Template Library: Dokumentvorlagen, Revisionen, Veröffentlichung, Zuweisungen, Komponenten.

Lebenszyklus einer Vorlage:

- Jede Vorlage hat höchstens einen **Entwurf** (``draft``). Der Designer speichert ihn per
  Autosave; ``lock_version`` erkennt parallele Bearbeitung (optimistische Sperre, HTTP 409).
- **Veröffentlichen** prüft die Vorlage (compiler.validate_template), macht den Entwurf zur
  gültigen Revision (``published``) und die vorherige zur abgelösten (``superseded``).
  Veröffentlichte und abgelöste Revisionen sind unveränderlich (zusätzlich per DB-Trigger).
- **Systemvorlagen** (tenant_id NULL) kommen aus system_templates.py und sind für Mandanten
  nur lesbar; anpassen heisst duplizieren (``origin=copy``).
- **Zuweisung** (document_template_assignment): Standardvorlage je Dokumenttyp, optional je
  Protokollvorlage, optional mit eigenem Brand-Profil.

Priorität beim Export (``resolve_template``): explizit gewählt > Zuweisung der
Protokollvorlage > Mandanten-Standard des Dokumenttyps > Plattform-Standard (Systemvorlage) >
erste veröffentlichte Systemvorlage des Typs.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import delete, false, func, or_, select, text, update
from sqlalchemy.orm import Session

from app.documents import brand_service
from app.documents.compiler import Diagnostic, has_errors, validate_template
from app.documents.doc_types import DOCUMENT_TYPES, get_type
from app.documents.hashing import json_hash
from app.documents.layout import LAYOUT_SCHEMA_VERSION, Node, TemplateContent, all_node_lists, content_json, iter_nodes, parse_content
from app.documents.locking import lock_row
from app.models import (
    DocumentBrand,
    DocumentBrandRevision,
    DocumentComponent,
    DocumentExport,
    DocumentTemplate,
    DocumentTemplateAssignment,
    DocumentTemplateRevision,
    Template,
)
from app.core.lock_ids import ASSIGNMENT_LOCK_NAMESPACE, TEMPLATE_ASSIGNMENT_LOCK_NAMESPACE

_NODE_ADAPTER = TypeAdapter(Node)

# Namensraum für pg_advisory_xact_lock(ns, tenant_id) in set_assignment (erste Zuweisung je
# Mandant, #99) - eine andere Ressource als TEMPLATE_ASSIGNMENT_LOCK_NAMESPACE unten (je Vorlage).


# Namensraum für pg_advisory_xact_lock(ns, document_template.id): Archivieren (exklusiv) gegen
# Standard-Zuweisung (geteilt). Andere Namensräume: upload_lock (909100001), submission_service
# (909100002), protocol_service (909100011), task_package_service (909100012),
# event_cycle_service (909100013), data_export/tenant (909100014), Zuweisung je Mandant (909100016).


def _lock_template_assignments(db: Session, template_id: int, *, exclusive: bool) -> None:
    """Transaktions-Lock je Dokumentvorlage (frei bei Commit/Rollback, Issue #102).

    Archivieren entfernt alle Zuweisungen der Vorlage; eine gleichzeitige Zuweisung prüfte
    «aktiv» aber am alten Stand, und das Archivieren sah die noch nicht festgeschriebene
    Zuweisung nicht - die archivierte Vorlage blieb Standard. Ein Advisory-Lock statt
    ``SELECT … FOR SHARE`` auf die Vorlage: Systemvorlagen (``tenant_id IS NULL``) darf ein
    Mandant lesen, aber nicht sperren (Zeilensperren prüfen die Schreib-Policy der RLS, die
    Zeile wäre unsichtbar)."""
    function = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    db.execute(
        text(f"SELECT {function}(:ns, :template_id)"),  # sql-ok: Funktionsname fest aus dem Code
        {"ns": TEMPLATE_ASSIGNMENT_LOCK_NAMESPACE, "template_id": template_id},
    )


class TemplateConflictError(Exception):
    """Der Entwurf wurde inzwischen geändert (optimistische Sperre). ``updated_by``/``updated_at``:
    letzte Änderung des aktuellen Stands (für den Konfliktdialog «wer, wann»; der Name wird erst in
    der Route und nur unter Bedingungen aufgelöst, siehe document_studio._conflict)."""

    def __init__(self, current_lock_version: int, *, updated_by: int | None = None, updated_at: datetime | None = None) -> None:
        super().__init__("conflict")
        self.current_lock_version = current_lock_version
        self.updated_by = updated_by
        self.updated_at = updated_at


class TemplateStateError(ValueError):
    """Kuratierter Zustandsfehler (Text-Schlüssel aus documentPdf ``apiError.*``)."""


class TemplatePublishError(ValueError):
    def __init__(self, diagnostics: list[Diagnostic]) -> None:
        super().__init__("apiError.templateInvalid")
        self.diagnostics = diagnostics


# ── Lesen ────────────────────────────────────────────────────────────────────


def visible_filter(tenant_id: int):
    """Vorlagen, die ein Mandant sieht: eigene und Systemvorlagen."""
    return or_(DocumentTemplate.tenant_id == tenant_id, DocumentTemplate.tenant_id.is_(None))


def list_templates(
    db: Session,
    tenant_id: int,
    *,
    document_type: str | None = None,
    include_archived: bool = False,
    origin: str | None = None,
) -> list[DocumentTemplate]:
    statement = select(DocumentTemplate).where(visible_filter(tenant_id))
    if document_type:
        statement = statement.where(DocumentTemplate.document_type == document_type)
    if not include_archived:
        statement = statement.where(DocumentTemplate.status == "active")
    if origin:
        statement = statement.where(DocumentTemplate.origin == origin)
    return list(db.scalars(statement.order_by(DocumentTemplate.document_type, DocumentTemplate.tenant_id.is_(None), DocumentTemplate.sort_index, DocumentTemplate.name)))


def get_template(db: Session, tenant_id: int | None, public_id: uuid.UUID) -> DocumentTemplate | None:
    """Vorlage des Mandanten oder Systemvorlage; ``tenant_id=None`` = nur Systemvorlagen."""
    statement = select(DocumentTemplate).where(DocumentTemplate.public_id == public_id)
    statement = statement.where(DocumentTemplate.tenant_id.is_(None) if tenant_id is None else visible_filter(tenant_id))
    return db.scalar(statement)


def is_editable_by_tenant(template: DocumentTemplate, tenant_id: int) -> bool:
    return template.tenant_id == tenant_id


def get_revision(db: Session, template: DocumentTemplate, public_id: uuid.UUID) -> DocumentTemplateRevision | None:
    return db.scalar(select(DocumentTemplateRevision).where(DocumentTemplateRevision.template_id == template.id, DocumentTemplateRevision.public_id == public_id))


def draft_revision(db: Session, template: DocumentTemplate, *, refresh: bool = False) -> DocumentTemplateRevision | None:
    query = select(DocumentTemplateRevision).where(DocumentTemplateRevision.template_id == template.id, DocumentTemplateRevision.status == "draft")
    if refresh:
        # Nach lock_row: aktuellen Stand statt des Objekts aus der Identity Map lesen
        query = query.execution_options(populate_existing=True)
    return db.scalar(query)


def published_revision(db: Session, template: DocumentTemplate) -> DocumentTemplateRevision | None:
    return db.get(DocumentTemplateRevision, template.published_revision_id) if template.published_revision_id else None


def list_revisions(db: Session, template: DocumentTemplate, limit: int = 100) -> list[DocumentTemplateRevision]:
    return list(
        db.scalars(
            select(DocumentTemplateRevision).where(DocumentTemplateRevision.template_id == template.id).order_by(DocumentTemplateRevision.revision_no.desc()).limit(limit)
        )
    )


def revision_content(revision: DocumentTemplateRevision) -> TemplateContent:
    return parse_content(revision.content_json)


def working_revision(db: Session, template: DocumentTemplate) -> DocumentTemplateRevision | None:
    """Entwurf, sonst die veröffentlichte Revision (Ausgangspunkt im Designer)."""
    return draft_revision(db, template) or published_revision(db, template)


# ── Schreiben ────────────────────────────────────────────────────────────────


def _next_revision_no(db: Session, template: DocumentTemplate) -> int:
    return (db.scalar(select(func.max(DocumentTemplateRevision.revision_no)).where(DocumentTemplateRevision.template_id == template.id)) or 0) + 1


def _new_revision(
    db: Session,
    template: DocumentTemplate,
    content: TemplateContent,
    *,
    status: str,
    user_id: int | None,
    brand_mode: str = "follow",
    note: str | None = None,
) -> DocumentTemplateRevision:
    data = content_json(content)
    _share_lock_components(db, template.tenant_id, data)
    revision = DocumentTemplateRevision(
        template_id=template.id,
        revision_no=_next_revision_no(db, template),
        status=status,
        schema_version=LAYOUT_SCHEMA_VERSION,
        content_json=data,
        content_hash=json_hash(data),
        brand_mode=brand_mode,
        note=note,
        created_by=user_id,
        updated_by=user_id,
    )
    db.add(revision)
    db.flush()
    return revision


def _check_brand(db: Session, tenant_id: int, brand_id: uuid.UUID | None) -> int | None:
    if brand_id is None:
        return None
    brand = brand_service.get_brand(db, tenant_id, brand_id)
    if brand is None:
        raise TemplateStateError("apiError.notFound")
    return brand.id


def create_template(
    db: Session,
    tenant_id: int,
    *,
    name: str,
    document_type: str,
    content: TemplateContent | None = None,
    description: str | None = None,
    category: str | None = None,
    brand_id: uuid.UUID | None = None,
    user_id: int | None = None,
    origin: Literal["tenant", "copy"] = "tenant",
    source: DocumentTemplate | None = None,
    source_revision: DocumentTemplateRevision | None = None,
) -> tuple[DocumentTemplate, DocumentTemplateRevision]:
    doc_type = get_type(document_type)
    template = DocumentTemplate(
        tenant_id=tenant_id,
        origin=origin,
        source_template_id=source.id if source is not None else None,
        source_revision_id=source_revision.id if source_revision is not None else None,
        name=name.strip()[:160] or document_type,
        description=(description or "").strip()[:600] or None,
        document_type=document_type,
        variant=source.variant if source is not None else None,
        category=category or doc_type.category,
        brand_id=_check_brand(db, tenant_id, brand_id),
        status="active",
        created_by=user_id,
        updated_by=user_id,
    )
    db.add(template)
    db.flush()
    revision = _new_revision(db, template, content or TemplateContent(), status="draft", user_id=user_id)
    return template, revision


def duplicate_template(
    db: Session, tenant_id: int, source: DocumentTemplate, *, name: str, user_id: int | None, published_only: bool = False,
) -> tuple[DocumentTemplate, DocumentTemplateRevision]:
    """Kopie als neue Mandantenvorlage. Von einer Systemvorlage entsteht eine «angepasste
    Kopie» (Herkunft bleibt sichtbar), Basis ist die veröffentlichte Revision; bei eigenen
    Vorlagen der aktuelle Arbeitsstand (``published_only``: auch hier die veröffentlichte)."""
    base = published_revision(db, source) if source.tenant_id is None or published_only else working_revision(db, source)
    if base is None:
        raise TemplateStateError("apiError.templateNotPublished")
    content = revision_content(base)
    return create_template(
        db,
        tenant_id,
        name=name,
        document_type=source.document_type,
        content=content,
        description=source.description if source.tenant_id is not None else None,
        category=source.category,
        brand_id=None,
        user_id=user_id,
        origin="copy" if source.tenant_id is None else "tenant",
        source=source,
        source_revision=base,
    )


def update_template_meta(
    db: Session,
    template: DocumentTemplate,
    *,
    name: str | None = None,
    description: str | None = None,
    brand_id: uuid.UUID | None | Literal["unset"] = "unset",
    category: str | None = None,
    user_id: int | None = None,
) -> DocumentTemplate:
    if name is not None and name.strip():
        template.name = name.strip()[:160]
    if description is not None:
        template.description = description.strip()[:600] or None
    if brand_id != "unset":
        template.brand_id = _check_brand(db, template.tenant_id, brand_id) if template.tenant_id is not None else None
    if category is not None and category.strip():
        template.category = category.strip()[:60]
    template.updated_by = user_id
    db.flush()
    return template


def _share_lock_components(db: Session, tenant_id: int | None, data: dict[str, Any]) -> None:
    """Eingebundene Komponenten bis zum Ende der Transaktion gegen Löschen sperren (FOR SHARE).
    ``delete_component`` sperrt die Komponente zuerst und zählt danach die Verwendung: so sieht
    es einen gleichzeitig gespeicherten, noch nicht festgeschriebenen Verweis. Feste Reihenfolge
    (id) gegen Deadlocks; Verweise auf nicht vorhandene Komponenten bleiben erlaubt."""
    found: set[str] = set()
    _component_refs(data, found)
    public_ids = []
    for raw in found:
        try:
            public_ids.append(uuid.UUID(raw))
        except ValueError:
            continue
    if tenant_id is None or not public_ids:
        return
    db.execute(
        select(DocumentComponent.id)
        .where(DocumentComponent.tenant_id == tenant_id, DocumentComponent.public_id.in_(public_ids))
        .order_by(DocumentComponent.id)
        .with_for_update(read=True)
    ).all()


def save_draft(
    db: Session,
    template: DocumentTemplate,
    content: TemplateContent,
    *,
    expected_lock_version: int | None,
    user_id: int | None,
    brand_mode: str | None = None,
    note: str | None = None,
) -> DocumentTemplateRevision:
    """Autosave: Entwurf anlegen oder ersetzen. Ohne vorhandenen Entwurf entsteht einer aus dem
    gesendeten Inhalt (``expected_lock_version`` wird dann ignoriert)."""
    lock_row(db, template)
    draft = draft_revision(db, template, refresh=True)
    data = content_json(content)
    _share_lock_components(db, template.tenant_id, data)
    if draft is None:
        published = published_revision(db, template)
        return _new_revision(
            db,
            template,
            content,
            status="draft",
            user_id=user_id,
            brand_mode=brand_mode or (published.brand_mode if published is not None else "follow"),
            note=note,
        )
    if expected_lock_version is not None and expected_lock_version != draft.lock_version:
        raise TemplateConflictError(draft.lock_version, updated_by=draft.updated_by, updated_at=draft.updated_at)
    draft.content_json = data
    draft.content_hash = json_hash(data)
    draft.schema_version = LAYOUT_SCHEMA_VERSION
    if brand_mode is not None:
        draft.brand_mode = brand_mode
    if note is not None:
        draft.note = note.strip()[:300] or None
    if draft.created_by != user_id:
        # Eine andere Person als die anlegende ändert: der Entwurf bleibt von nun an «geteilt»
        draft.shared_draft = True
    draft.lock_version += 1
    draft.updated_by = user_id
    draft.updated_at = datetime.now(UTC)
    template.updated_by = user_id
    template.updated_at = datetime.now(UTC)
    db.flush()
    return draft


def discard_draft(db: Session, template: DocumentTemplate) -> None:
    lock_row(db, template)
    draft = draft_revision(db, template, refresh=True)
    if draft is None:
        return
    if template.published_revision_id is None:
        raise TemplateStateError("apiError.lastRevision")
    db.delete(draft)
    db.flush()


def _brand_for_pin(db: Session, template: DocumentTemplate, tenant_id: int) -> DocumentBrandRevision | None:
    brand = db.get(DocumentBrand, template.brand_id) if template.brand_id else brand_service.default_brand(db, tenant_id)
    return brand_service.current_revision(db, brand) if brand is not None else None


def publish(db: Session, template: DocumentTemplate, *, user_id: int | None, note: str | None = None, tenant_id: int | None = None) -> DocumentTemplateRevision:
    lock_row(db, template)
    draft = draft_revision(db, template, refresh=True)
    if draft is None:
        raise TemplateStateError("apiError.noDraft")
    content = revision_content(draft)
    diagnostics = validate_template(db, template.tenant_id, content, document_type=template.document_type)
    if has_errors(diagnostics):
        raise TemplatePublishError(diagnostics)
    previous = published_revision(db, template)
    if previous is not None:
        previous.status = "superseded"
        db.flush()
    draft.status = "published"
    draft.published_at = datetime.now(UTC)
    draft.published_by = user_id
    if note is not None:
        draft.note = note.strip()[:300] or None
    if draft.brand_mode == "pinned" and template.tenant_id is not None:
        pinned = _brand_for_pin(db, template, template.tenant_id)
        draft.brand_revision_id = pinned.id if pinned is not None else None
    template.published_revision_id = draft.id
    template.updated_by = user_id
    db.flush()
    return draft


def restore_revision(db: Session, template: DocumentTemplate, revision: DocumentTemplateRevision, *, user_id: int | None) -> DocumentTemplateRevision:
    """Älteren Stand als Entwurf übernehmen (ersetzt einen vorhandenen Entwurf)."""
    content = revision_content(revision)
    lock_row(db, template)
    draft = draft_revision(db, template, refresh=True)
    if draft is not None and draft.id == revision.id:
        return draft
    if draft is not None:
        return save_draft(db, template, content, expected_lock_version=None, user_id=user_id, brand_mode=revision.brand_mode, note=f"restore:{revision.revision_no}")
    return _new_revision(db, template, content, status="draft", user_id=user_id, brand_mode=revision.brand_mode, note=f"restore:{revision.revision_no}")


def _detach_assignments(db: Session, template_id: int) -> None:
    """Zuweisungen von der Vorlage lösen (ohne eigenes Brand-Profil: löschen, sonst nur die Vorlage
    entfernen). Als bedingte Massenänderung: hat eine gleichzeitige Zuweisung die Zeile inzwischen
    auf eine andere Vorlage umgestellt, bleibt sie unberührt (das ORM hätte nur über die ID
    gelöscht bzw. mit StaleDataError abgebrochen; Review 1.5.2, N6)."""
    db.flush()
    db.execute(
        delete(DocumentTemplateAssignment)
        .where(DocumentTemplateAssignment.document_template_id == template_id, DocumentTemplateAssignment.brand_id.is_(None))
        .execution_options(synchronize_session="fetch")
    )
    db.execute(
        update(DocumentTemplateAssignment)
        .where(DocumentTemplateAssignment.document_template_id == template_id)
        .values(document_template_id=None)
        .execution_options(synchronize_session="fetch")
    )


def set_archived(db: Session, template: DocumentTemplate, archived: bool, *, user_id: int | None) -> DocumentTemplate:
    # Wartet auf laufende Zuweisungen dieser Vorlage; die Abfrage der Zuweisungen unten sieht
    # sie danach (READ COMMITTED), spätere Zuweisungen sehen «archiviert» (Issue #102).
    _lock_template_assignments(db, template.id, exclusive=True)
    template.status = "archived" if archived else "active"
    template.updated_by = user_id
    if archived:
        # Archivierte Vorlagen sind nirgends mehr Standard
        _detach_assignments(db, template.id)
        if template.tenant_id is None:
            template.is_platform_default = False
    db.flush()
    return template


def delete_template(db: Session, template: DocumentTemplate) -> None:
    """Nur nie exportierte Mandantenvorlagen: sonst ginge die Herkunft historischer PDFs
    verloren - dafür gibt es «Archivieren»."""
    if template.tenant_id is None:
        raise TemplateStateError("apiError.systemTemplate")
    # Erst sperren, dann zählen: Ein gerade entstehender Export (noch nicht festgeschrieben) hält
    # eine Schlüsselsperre auf der Vorlage. FOR UPDATE wartet darauf, die Zählung danach sieht den
    # Export (READ COMMITTED). Ohne Sperre sah sie ihn nicht, und das DELETE setzte die
    # template_id des neuen Exports per ON DELETE SET NULL zurück.
    lock_row(db, template)
    exported = db.scalar(select(func.count(DocumentExport.id)).where(DocumentExport.template_id == template.id))
    if exported:
        raise TemplateStateError("apiError.templateInUse")
    # Zuweisungen mit eigenem Brand-Profil behalten das Profil (wie beim Archivieren); sonst
    # entfernte der FK (ON DELETE CASCADE) die ganze Zuweisung samt Brand
    _detach_assignments(db, template.id)
    template.published_revision_id = None
    db.flush()
    db.delete(template)
    db.flush()


# ── Vergleich ────────────────────────────────────────────────────────────────


def _node_index(content: TemplateContent) -> dict[str, tuple[str, Any, str | None]]:
    index: dict[str, tuple[str, Any, str | None]] = {}
    for area, nodes in all_node_lists(content):

        def walk(items: list[Any], parent: str | None) -> None:
            for node in items:
                index[node.id] = (area, node, parent)
                children = getattr(node, "children", None)
                if children:
                    walk(children, node.id)

        walk(nodes, None)
    return index


# Alt-/Neuwerte im Vergleich: nur einfache Werte (Text, Zahl, Ja/Nein), gekürzt; verschachtelte
# Objekte werden bis zu den Blättern aufgelöst («style.width»), Listen (Rich Text, Spalten …) nur
# als geändertes Feld gemeldet.
DIFF_VALUE_MAX = 80
DIFF_VALUES_PER_ITEM = 8
DIFF_MAX_DEPTH = 4


def _diff_scalar(value: Any) -> Any:
    if isinstance(value, str) and len(value) > DIFF_VALUE_MAX:
        return value[: DIFF_VALUE_MAX - 1] + "…"
    return value


def _is_scalar(value: Any) -> bool:
    return value is None or isinstance(value, (str, int, float, bool))


def _value_changes(old: Any, new: Any, path: str = "", depth: int = 0) -> list[dict[str, Any]] | None:
    """Geänderte Blätter zweier JSON-Werte als ``[{path, old, new}]``; ``None``, wenn sich der
    Unterschied nicht als einfache Werte zeigen lässt (Listen, zu tief)."""
    if old == new:
        return []
    if _is_scalar(old) and _is_scalar(new):
        return [{"path": path, "old": _diff_scalar(old), "new": _diff_scalar(new)}]
    if depth < DIFF_MAX_DEPTH and isinstance(old, (dict, type(None))) and isinstance(new, (dict, type(None))):
        old_dict, new_dict = old or {}, new or {}
        result: list[dict[str, Any]] = []
        for key in sorted(set(old_dict) | set(new_dict)):
            nested = _value_changes(old_dict.get(key), new_dict.get(key), f"{path}.{key}" if path else key, depth + 1)
            if nested is None:
                return None
            result.extend(nested)
        return result
    return None


def _field_values(old: dict[str, Any], new: dict[str, Any], fields: list[str]) -> list[dict[str, Any]]:
    values: list[dict[str, Any]] = []
    for field_name in fields:
        changes = _value_changes(old.get(field_name), new.get(field_name), field_name)
        if changes:
            values.extend({"field": field_name, **change} for change in changes)
        if len(values) >= DIFF_VALUES_PER_ITEM:
            return values[:DIFF_VALUES_PER_ITEM]
    return values


def _moved_in_order(old_ids: list[str], new_ids: list[str]) -> set[str]:
    """Knoten, die innerhalb derselben Ebene die Reihenfolge gewechselt haben: alles ausserhalb der
    längsten gemeinsamen Teilfolge (so zählt das Verschieben eines Elements nur dieses eine). Die IDs
    sind eindeutig, die Teilfolge ist daher die längste aufsteigende Folge der alten Positionen
    (Patience-Verfahren, O(n log n), auch bei grossen flachen Ebenen günstig)."""
    old_position = {node_id: index for index, node_id in enumerate(old_ids)}
    sequence = [node_id for node_id in new_ids if node_id in old_position]
    positions = [old_position[node_id] for node_id in sequence]
    if positions == sorted(positions):
        return set()
    tails: list[int] = []  # tails[k]: Index in ``positions`` des kleinsten Endes einer Folge der Länge k+1
    previous: list[int] = [-1] * len(positions)
    for index, value in enumerate(positions):
        slot = _bisect_tails(tails, positions, value)
        if slot > 0:
            previous[index] = tails[slot - 1]
        if slot == len(tails):
            tails.append(index)
        else:
            tails[slot] = index
    keep: set[str] = set()
    cursor = tails[-1] if tails else -1
    while cursor >= 0:
        keep.add(sequence[cursor])
        cursor = previous[cursor]
    return set(sequence) - keep


def _bisect_tails(tails: list[int], positions: list[int], value: int) -> int:
    low, high = 0, len(tails)
    while low < high:
        middle = (low + high) // 2
        if positions[tails[middle]] < value:
            low = middle + 1
        else:
            high = middle
    return low


def _children_order(index: dict[str, tuple[str, Any, str | None]]) -> dict[tuple[str, str | None], list[str]]:
    order: dict[tuple[str, str | None], list[str]] = {}
    for node_id, (area, _node, parent) in index.items():
        order.setdefault((area, parent), []).append(node_id)
    return order


def compare_revisions(old: TemplateContent, new: TemplateContent) -> dict[str, Any]:
    """Strukturvergleich zweier Revisionen: hinzugefügte, entfernte, geänderte und verschobene
    Knoten sowie geänderte Seiten-/Dokumenteinstellungen. Geänderte Knoten und Einstellungen
    tragen Alt-/Neuwerte (``values``: ``[{field, path, old, new}]``, nur einfache Werte); verschobene
    Knoten nennen den neuen Nachfolger (``before``), auch beim Umsortieren innerhalb einer Ebene."""
    old_index, new_index = _node_index(old), _node_index(new)

    def own(node: Any) -> dict[str, Any]:
        return node.model_dump(mode="json", exclude={"children"})

    def ref(node_id: str | None) -> dict[str, Any] | None:
        if node_id is None or node_id not in new_index:
            return None
        node = new_index[node_id][1]
        return {"node_id": node_id, "type": node.type, "name": node.name}

    old_order, new_order = _children_order(old_index), _children_order(new_index)
    reordered: set[str] = set()
    for key, ids in new_order.items():
        reordered |= _moved_in_order(old_order.get(key, []), ids)

    sibling_position = {node_id: index for ids in new_order.values() for index, node_id in enumerate(ids)}

    def next_sibling(node_id: str) -> str | None:
        area, _node, parent = new_index[node_id]
        siblings = new_order[(area, parent)]
        position = sibling_position[node_id]
        return siblings[position + 1] if position + 1 < len(siblings) else None

    changes: list[dict[str, Any]] = []
    for node_id, (area, node, parent) in new_index.items():
        base = {"node_id": node_id, "type": node.type, "name": node.name, "area": area}
        if node_id not in old_index:
            changes.append({"change": "added", **base})
            continue
        old_area, old_node, old_parent = old_index[node_id]
        old_own, new_own = own(old_node), own(node)
        if old_own != new_own:
            fields = sorted(key for key in set(old_own) | set(new_own) if old_own.get(key) != new_own.get(key))
            changes.append({"change": "modified", **base, "fields": fields, "values": _field_values(old_own, new_own, fields)})
        if old_parent != parent or old_area != area or node_id in reordered:
            moved = {"change": "moved", **base, "before": ref(next_sibling(node_id))}
            if old_area != area:
                moved["from_area"] = old_area
            changes.append(moved)
    for node_id, (area, node, _parent) in old_index.items():
        if node_id not in new_index:
            changes.append({"change": "removed", "node_id": node_id, "type": node.type, "name": node.name, "area": area})
    settings: list[str] = []
    setting_values: list[dict[str, Any]] = []
    for key in ("page", "settings", "title_page"):
        old_dump = getattr(old, key).model_dump(mode="json", exclude={"children"})
        new_dump = getattr(new, key).model_dump(mode="json", exclude={"children"})
        if old_dump != new_dump:
            settings.append(key)
            fields = sorted(name for name in set(old_dump) | set(new_dump) if old_dump.get(name) != new_dump.get(name))
            setting_values.extend({"area": key, **item} for item in _field_values(old_dump, new_dump, fields))
    masters_changed = [master.id for master in new.masters if (old.master(master.id) is None or old.master(master.id).model_dump(mode="json", exclude={"header", "footer", "background"}) != master.model_dump(mode="json", exclude={"header", "footer", "background"}))]
    return {"nodes": changes, "settings": settings, "setting_values": setting_values, "masters": masters_changed}


# ── Zuweisungen und Auflösung ────────────────────────────────────────────────


def list_assignments(db: Session, tenant_id: int) -> list[DocumentTemplateAssignment]:
    return list(db.scalars(select(DocumentTemplateAssignment).where(DocumentTemplateAssignment.tenant_id == tenant_id).order_by(DocumentTemplateAssignment.document_type, DocumentTemplateAssignment.protocol_template_id.is_not(None))))


def lock_session_assignments(db: Session, tenant_id: int) -> None:
    """Transaktions-Lock auf die Zuweisungen eines Mandanten (frei bei Commit/Rollback). Mehrfach
    in derselben Transaktion möglich (Advisory-Locks sind wiederholbar)."""
    db.execute(text("SELECT pg_advisory_xact_lock(:ns, :tenant_id)"), {"ns": ASSIGNMENT_LOCK_NAMESPACE, "tenant_id": tenant_id})


def set_assignment(
    db: Session,
    tenant_id: int,
    *,
    document_type: str,
    template: DocumentTemplate | None,
    brand: DocumentBrand | None,
    protocol_template: Template | None = None,
    user_id: int | None = None,
) -> DocumentTemplateAssignment | None:
    """Standard setzen oder (ohne Vorlage und Brand) entfernen."""
    doc_type = get_type(document_type)
    if template is not None:
        # Status nach dem Lock frisch aus der Datenbank: das Objekt kann vor einem gleichzeitigen
        # Archivieren geladen worden sein (Issue #102).
        _lock_template_assignments(db, template.id, exclusive=False)
        current = db.execute(
            select(DocumentTemplate.status, DocumentTemplate.published_revision_id).where(DocumentTemplate.id == template.id)
        ).one_or_none()
        if template.document_type != document_type:
            raise TemplateStateError("apiError.templateTypeMismatch")
        if current is None or current.status != "active" or current.published_revision_id is None:
            raise TemplateStateError("apiError.templateNotPublished")
        if template.tenant_id not in (None, tenant_id):
            raise TemplateStateError("apiError.notFound")
    if brand is not None and (brand.tenant_id != tenant_id or brand.archived_at is not None):
        raise TemplateStateError("apiError.notFound")
    if protocol_template is not None:
        if protocol_template.tenant_id != tenant_id:
            raise TemplateStateError("apiError.notFound")
        if not doc_type.needs_protocol:
            raise TemplateStateError("apiError.assignmentScope")
    # Zuweisungen eines Mandanten nacheinander: zwei gleichzeitige erste Zuweisungen sahen sonst
    # beide keine Zeile, die zweite scheiterte am Unique-Index (IntegrityError, HTTP 500). Mit dem
    # Lock wartet sie und findet danach (READ COMMITTED) die Zeile der ersten.
    lock_session_assignments(db, tenant_id)
    statement = select(DocumentTemplateAssignment).where(
        DocumentTemplateAssignment.tenant_id == tenant_id,
        DocumentTemplateAssignment.document_type == document_type,
        DocumentTemplateAssignment.protocol_template_id == protocol_template.id if protocol_template is not None else DocumentTemplateAssignment.protocol_template_id.is_(None),
    )
    assignment = db.scalar(statement)
    if template is None and brand is None:
        if assignment is not None:
            db.delete(assignment)
            db.flush()
        return None
    if assignment is None:
        assignment = DocumentTemplateAssignment(tenant_id=tenant_id, document_type=document_type, protocol_template_id=protocol_template.id if protocol_template is not None else None, created_by=user_id)
        db.add(assignment)
    assignment.document_template_id = template.id if template is not None else None
    assignment.brand_id = brand.id if brand is not None else None
    db.flush()
    return assignment


# ── Gestaltung einer Sitzungsvorlage ─────────────────────────────────────────
#
# Im Vorlagen-Editor gehört zu jeder Sitzungsvorlage ihre Seitengestaltung je Sitzungsdokument
# (Protokoll, Einladung, Traktandenliste). Gespeichert wird das wie bisher als Zuweisung mit
# ``protocol_template_id``; eine Dokumentvorlage, die nur über solche Zuweisungen einer einzigen
# Sitzungsvorlage verwendet wird, «gehört» dieser Vorlage (Schreibende dürfen sie veröffentlichen).

SESSION_DOCUMENT_TYPES: tuple[str, ...] = ("protocol", "invitation", "agenda")


def session_owners(db: Session, template_ids: list[int]) -> dict[int, int]:
    """Dokumentvorlage → Sitzungsvorlage, der sie allein gehört (eine Abfrage für viele)."""
    if not template_ids:
        return {}
    scopes: dict[int, set[int | None]] = {}
    for document_template_id, protocol_template_id in db.execute(
        select(DocumentTemplateAssignment.document_template_id, DocumentTemplateAssignment.protocol_template_id).where(
            DocumentTemplateAssignment.document_template_id.in_(template_ids)
        )
    ):
        scopes.setdefault(document_template_id, set()).add(protocol_template_id)
    return {template_id: next(iter(owners)) for template_id, owners in scopes.items() if len(owners) == 1 and None not in owners}


def customize_session_design(
    db: Session, tenant_id: int, protocol_template: Template, document_type: str, *, name: str, user_id: int | None
) -> DocumentTemplate:
    """Eigene Gestaltung eines Sitzungsdokuments für genau diese Sitzungsvorlage: Kopie der
    bisher geltenden (veröffentlichten) Gestaltung - ein offener Entwurf im Designer geht nicht
    mit -, veröffentlicht und dieser Vorlage zugewiesen. Gehört die geltende Gestaltung schon
    allein dieser Vorlage, bleibt es bei ihr."""
    if document_type not in SESSION_DOCUMENT_TYPES:
        raise TemplateStateError("apiError.assignmentScope")
    if protocol_template.tenant_id != tenant_id:
        raise TemplateStateError("apiError.notFound")
    # F-130: Doppelklick bzw. zwei gleichzeitige Anfragen sahen beide die geteilte Gestaltung und
    # legten je eine Kopie an; die erste blieb verwaist. Mit dem Lock wartet die zweite und findet
    # danach (READ COMMITTED) die Zuweisung der ersten - es bleibt bei einer Kopie.
    lock_session_assignments(db, tenant_id)
    resolved = resolve_template(db, tenant_id, document_type, protocol_template_id=protocol_template.id)
    # Nur eine Gestaltung der Organisation «gehört» der Sitzungsvorlage; eine allein zugewiesene
    # Vorlage von hocX (tenant_id NULL) wird immer kopiert, nie selbst geändert (Security-Review D4)
    if (
        resolved.template.tenant_id == tenant_id
        and resolved.source == "protocol_template"
        and session_owners(db, [resolved.template.id]).get(resolved.template.id) == protocol_template.id
    ):
        return resolved.template
    copy, _revision = duplicate_template(db, tenant_id, resolved.template, name=name, user_id=user_id, published_only=True)
    publish(db, copy, user_id=user_id)
    brand = db.get(DocumentBrand, resolved.brand_id) if resolved.brand_id else None
    set_assignment(db, tenant_id, document_type=document_type, template=copy, brand=brand, protocol_template=protocol_template, user_id=user_id)
    return copy


def design_usage(db: Session, tenant_id: int, *, visible_session_ids: set[int] | None = None) -> dict[int, list[Template]]:
    """Dokumentvorlage → Sitzungsvorlagen, deren Sitzungsdokumente sie tatsächlich verwenden
    (eigene Zuweisung der Sitzungsvorlage, sonst Standard des Mandanten bzw. von hocX) - dieselbe
    Auflösung wie ``resolve_template``, gebündelt für alle aktiven Sitzungsvorlagen.
    ``visible_session_ids``: nur diese Sitzungsvorlagen nennen (eingeschränkte Leser)."""
    defaults = default_template_ids(db, tenant_id)
    sessions = [
        session
        for session in db.scalars(select(Template).where(Template.tenant_id == tenant_id, Template.status == "active").order_by(Template.name, Template.id))
        if visible_session_ids is None or session.id in visible_session_ids
    ]
    if not sessions:
        return {}
    scoped_rows = list(
        db.scalars(
            select(DocumentTemplateAssignment).where(
                DocumentTemplateAssignment.tenant_id == tenant_id,
                DocumentTemplateAssignment.protocol_template_id.is_not(None),
                DocumentTemplateAssignment.document_template_id.is_not(None),
                DocumentTemplateAssignment.document_type.in_(SESSION_DOCUMENT_TYPES),
            )
        )
    )
    referenced = {row.document_template_id for row in scoped_rows}
    templates = {template.id: template for template in db.scalars(select(DocumentTemplate).where(DocumentTemplate.id.in_(referenced)))} if referenced else {}
    scoped = {
        (row.protocol_template_id, row.document_type): row.document_template_id
        for row in scoped_rows
        if _usable(templates.get(row.document_template_id), tenant_id, row.document_type)
    }
    usage: dict[int, list[Template]] = {}
    for document_type in SESSION_DOCUMENT_TYPES:
        for session in sessions:
            template_id = scoped.get((session.id, document_type)) or defaults.get(document_type)
            if template_id is not None:
                usage.setdefault(template_id, []).append(session)
    return usage


# ── Aufräumen (Gestaltung auf Abruf) ─────────────────────────────────────────

# Wie lange ein Export eine Vorlage als «verwendet» gelten lässt
CLEANUP_EXPORT_WINDOW = timedelta(days=365)
# Frisch angelegte oder übernommene Vorlagen sind nie Aufräum-Kandidaten
CLEANUP_MIN_AGE = timedelta(days=30)


def export_stats(db: Session, tenant_id: int, template_ids: list[int], *, since: datetime | None = None) -> dict[int, tuple[int, datetime | None]]:
    """Vorlage → (Anzahl Exporte seit ``since``, letzter Export überhaupt)."""
    if not template_ids:
        return {}
    since = since or datetime.now(UTC) - CLEANUP_EXPORT_WINDOW
    rows = db.execute(
        select(
            DocumentExport.template_id,
            func.count(DocumentExport.id).filter(DocumentExport.created_at >= since),
            func.max(DocumentExport.created_at),
        )
        .where(DocumentExport.tenant_id == tenant_id, DocumentExport.template_id.in_(template_ids))
        .group_by(DocumentExport.template_id)
    ).all()
    return {row[0]: (int(row[1] or 0), row[2]) for row in rows}


def cleanup_candidates(db: Session, tenant_id: int, *, now: datetime | None = None) -> list[DocumentTemplate]:
    """Eigene, aktive Vorlagen, die niemand braucht: nicht Standard, keiner Sitzungsvorlage
    zugewiesen (auch nicht über den Standard), keiner allein gehörend und in den letzten zwölf
    Monaten nicht exportiert. Archivieren ist umkehrbar; der Katalog bleibt unberührt."""
    now = now or datetime.now(UTC)
    templates = list(
        db.scalars(
            select(DocumentTemplate).where(
                DocumentTemplate.tenant_id == tenant_id,
                DocumentTemplate.status == "active",
                DocumentTemplate.created_at <= now - CLEANUP_MIN_AGE,
            )
        )
    )
    if not templates:
        return []
    ids = [template.id for template in templates]
    defaults = set(default_template_ids(db, tenant_id).values())
    assigned = set(
        db.scalars(
            select(DocumentTemplateAssignment.document_template_id).where(
                DocumentTemplateAssignment.tenant_id == tenant_id, DocumentTemplateAssignment.document_template_id.in_(ids)
            )
        )
    )
    used = set(design_usage(db, tenant_id))
    owned = set(session_owners(db, ids))
    exported = {template_id for template_id, (count, _last) in export_stats(db, tenant_id, ids, since=now - CLEANUP_EXPORT_WINDOW).items() if count}
    blocked = defaults | assigned | used | owned | exported
    return [template for template in templates if template.id not in blocked]


@dataclass
class ResolvedTemplate:
    template: DocumentTemplate
    revision: DocumentTemplateRevision
    source: str
    brand_id: int | None  # Brand aus der Zuweisung (Protokollvorlage oder Mandant)


def _usable(template: DocumentTemplate | None, tenant_id: int, document_type: str) -> bool:
    return (
        template is not None
        and template.status == "active"
        and template.published_revision_id is not None
        and template.document_type == document_type
        and template.tenant_id in (None, tenant_id)
    )


def resolve_template(
    db: Session,
    tenant_id: int,
    document_type: str,
    *,
    explicit: DocumentTemplate | None = None,
    protocol_template_id: int | None = None,
    use_draft: bool = False,
) -> ResolvedTemplate:
    get_type(document_type)
    assignments = {
        (row.protocol_template_id is not None): row
        for row in db.scalars(
            select(DocumentTemplateAssignment).where(
                DocumentTemplateAssignment.tenant_id == tenant_id,
                DocumentTemplateAssignment.document_type == document_type,
                or_(
                    DocumentTemplateAssignment.protocol_template_id.is_(None),
                    DocumentTemplateAssignment.protocol_template_id == protocol_template_id if protocol_template_id is not None else false(),
                ),
            )
        )
    }
    scoped, tenant_default = assignments.get(True), assignments.get(False)
    brand_id = (scoped.brand_id if scoped is not None and scoped.brand_id else None) or (tenant_default.brand_id if tenant_default is not None else None)

    def done(template: DocumentTemplate, source: str) -> ResolvedTemplate:
        revision = (draft_revision(db, template) if use_draft else None) or published_revision(db, template)
        if revision is None:
            raise TemplateStateError("apiError.templateNotPublished")
        return ResolvedTemplate(template=template, revision=revision, source=source, brand_id=brand_id)

    if explicit is not None:
        if explicit.tenant_id not in (None, tenant_id) or explicit.document_type != document_type:
            raise TemplateStateError("apiError.templateTypeMismatch")
        if use_draft and draft_revision(db, explicit) is not None:
            return done(explicit, "explicit")
        if not _usable(explicit, tenant_id, document_type):
            raise TemplateStateError("apiError.templateNotPublished")
        return done(explicit, "explicit")
    for assignment, source in ((scoped, "protocol_template"), (tenant_default, "tenant_default")):
        if assignment is not None and assignment.document_template_id:
            template = db.get(DocumentTemplate, assignment.document_template_id)
            if _usable(template, tenant_id, document_type):
                return done(template, source)
    platform = db.scalar(
        select(DocumentTemplate).where(
            DocumentTemplate.tenant_id.is_(None),
            DocumentTemplate.document_type == document_type,
            DocumentTemplate.is_platform_default.is_(True),
            DocumentTemplate.status == "active",
            DocumentTemplate.published_revision_id.is_not(None),
        )
    )
    if platform is not None:
        return done(platform, "platform_default")
    fallback = db.scalar(
        select(DocumentTemplate)
        .where(
            DocumentTemplate.tenant_id.is_(None),
            DocumentTemplate.document_type == document_type,
            DocumentTemplate.status == "active",
            DocumentTemplate.published_revision_id.is_not(None),
        )
        .order_by(DocumentTemplate.sort_index, DocumentTemplate.id)
    )
    if fallback is None:
        raise TemplateStateError("apiError.noTemplate")
    return done(fallback, "fallback")


def default_template_ids(db: Session, tenant_id: int) -> dict[str, int]:
    """Dokumenttyp → ID der aktuell geltenden Standardvorlage (für die Bibliothek).

    Dieselbe Auflösung wie ``resolve_template`` ohne Protokollvorlage, aber gebündelt in drei
    Abfragen statt bis zu fünf je Dokumenttyp (STUDIO-015)."""
    tenant_defaults = {
        row.document_type: row
        for row in db.scalars(
            select(DocumentTemplateAssignment).where(
                DocumentTemplateAssignment.tenant_id == tenant_id, DocumentTemplateAssignment.protocol_template_id.is_(None)
            )
        )
    }
    assigned_ids = {row.document_template_id for row in tenant_defaults.values() if row.document_template_id}
    assigned = {template.id: template for template in db.scalars(select(DocumentTemplate).where(DocumentTemplate.id.in_(assigned_ids)))} if assigned_ids else {}
    system = list(
        db.scalars(
            select(DocumentTemplate)
            .where(DocumentTemplate.tenant_id.is_(None), DocumentTemplate.status == "active", DocumentTemplate.published_revision_id.is_not(None))
            .order_by(DocumentTemplate.sort_index, DocumentTemplate.id)
        )
    )
    result: dict[str, int] = {}
    for document_type in DOCUMENT_TYPES:
        assignment = tenant_defaults.get(document_type)
        template = assigned.get(assignment.document_template_id) if assignment is not None and assignment.document_template_id else None
        if _usable(template, tenant_id, document_type):
            result[document_type] = template.id
            continue
        candidates = [candidate for candidate in system if candidate.document_type == document_type]
        chosen = next((candidate for candidate in candidates if candidate.is_platform_default), None) or (candidates[0] if candidates else None)
        if chosen is not None:
            result[document_type] = chosen.id
    return result


def resolve_brand_revision(
    db: Session,
    tenant_id: int,
    resolved: ResolvedTemplate | None,
    *,
    explicit_brand: DocumentBrand | None = None,
) -> DocumentBrandRevision | None:
    """Brand-Revision eines Exports. Priorität: explizit > Zuweisung > Brand der Vorlage >
    Standard-Brand des Mandanten. Eine veröffentlichte Revision mit ``brand_mode=pinned``
    verwendet die beim Veröffentlichen festgehaltene Revision (sofern noch vorhanden)."""
    if explicit_brand is not None:
        return brand_service.current_revision(db, explicit_brand)
    if resolved is not None:
        revision = resolved.revision
        if revision.status != "draft" and revision.brand_mode == "pinned" and revision.brand_revision_id:
            pinned = brand_service.get_revision(db, tenant_id, revision.brand_revision_id)
            if pinned is not None:
                return pinned
        for brand_id in (resolved.brand_id, resolved.template.brand_id):
            if brand_id:
                brand = db.get(DocumentBrand, brand_id)
                if brand is not None and brand.tenant_id == tenant_id:
                    return brand_service.current_revision(db, brand)
    brand = brand_service.ensure_default_brand(db, tenant_id)
    return brand_service.current_revision(db, brand)


# ── Wiederverwendbare Komponenten ────────────────────────────────────────────


def list_components(db: Session, tenant_id: int) -> list[DocumentComponent]:
    return list(db.scalars(select(DocumentComponent).where(DocumentComponent.tenant_id == tenant_id).order_by(DocumentComponent.category, DocumentComponent.name)))


def get_component(db: Session, tenant_id: int, public_id: uuid.UUID) -> DocumentComponent | None:
    return db.scalar(select(DocumentComponent).where(DocumentComponent.tenant_id == tenant_id, DocumentComponent.public_id == public_id))


def parse_component_node(raw: dict[str, Any]) -> Any:
    node = _NODE_ADAPTER.validate_python(raw)
    if node.type in ("component_ref",):
        raise ValueError("Komponente darf kein Verweis sein")
    for child, _depth in iter_nodes([node]):
        if child.type == "component_ref":
            raise ValueError("Komponenten dürfen keine Komponentenverweise enthalten")
    return node


def save_component(
    db: Session,
    tenant_id: int,
    *,
    component: DocumentComponent | None,
    name: str | None,
    node: dict[str, Any] | None,
    description: str | None = None,
    category: str | None = None,
    expected_lock_version: int | None = None,
    user_id: int | None = None,
) -> DocumentComponent:
    if component is None:
        if node is None:
            raise TemplateStateError("apiError.invalidBlock")
        component = DocumentComponent(tenant_id=tenant_id, name=(name or "").strip()[:120] or "Komponente", schema_version=LAYOUT_SCHEMA_VERSION, node_json={}, created_by=user_id)
        db.add(component)
    else:
        lock_row(db, component)
        if expected_lock_version is not None and expected_lock_version != component.lock_version:
            raise TemplateConflictError(component.lock_version, updated_by=component.updated_by, updated_at=component.updated_at)
        component.lock_version += 1
    if name is not None and name.strip():
        component.name = name.strip()[:120]
    if description is not None:
        component.description = description.strip()[:600] or None
    if category is not None and category.strip():
        component.category = category.strip()[:60]
    if node is not None:
        try:
            parsed = parse_component_node(node)
        except ValidationError as exc:
            raise TemplateStateError("apiError.invalidBlock") from exc
        component.node_json = parsed.model_dump(mode="json")
        component.schema_version = LAYOUT_SCHEMA_VERSION
    component.updated_by = user_id
    db.flush()
    return component


def _component_refs(value: Any, found: set[str]) -> None:
    """Alle ``component_id`` von ``component_ref``-Knoten im Inhalt (rohes JSON, ohne Schema)."""
    if isinstance(value, dict):
        if value.get("type") == "component_ref" and isinstance(value.get("component_id"), str):
            found.add(value["component_id"])
        for item in value.values():
            if isinstance(item, (dict, list)):
                _component_refs(item, found)
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, (dict, list)):
                _component_refs(item, found)


def component_usage(db: Session, tenant_id: int) -> dict[str, int]:
    """Verwendung der Komponenten eines Mandanten: Anzahl Vorlagen (``public_id`` als Text ->
    Anzahl), deren Entwurf oder veröffentlichte Revision die Komponente einsetzt. Entwürfe zählen
    mit (Entscheid 4.12.2026): eine Änderung an der Komponente wirkt sofort auch dort. Abgelöste
    Revisionen zählen nicht; nur Vorlagen desselben Mandanten (Komponenten sind mandantengebunden)."""
    from sqlalchemy import Text

    rows = db.execute(
        select(DocumentTemplateRevision.template_id, DocumentTemplateRevision.content_json)
        .join(DocumentTemplate, DocumentTemplate.id == DocumentTemplateRevision.template_id)
        .where(
            DocumentTemplate.tenant_id == tenant_id,
            DocumentTemplateRevision.status.in_(("draft", "published")),
            DocumentTemplateRevision.content_json.cast(Text()).contains("component_ref"),
        )
    ).all()
    templates: dict[str, set[int]] = {}
    for template_id, content in rows:
        found: set[str] = set()
        _component_refs(content, found)
        for component_id in found:
            templates.setdefault(component_id, set()).add(template_id)
    return {component_id: len(ids) for component_id, ids in templates.items()}


def delete_component(db: Session, component: DocumentComponent) -> None:
    """Nur unbenutzte Komponenten (kein Verweis in Entwürfen oder veröffentlichten Revisionen)."""
    from sqlalchemy import Text

    # Zuerst sperren (wartet auf parallel gespeicherte Entwürfe mit Verweis), danach zählen
    if db.execute(select(DocumentComponent.id).where(DocumentComponent.id == component.id).with_for_update()).first() is None:
        return  # parallel schon gelöscht: nichts zu tun
    needle = str(component.public_id)
    used = db.scalar(
        select(func.count(DocumentTemplateRevision.id))
        .join(DocumentTemplate, DocumentTemplate.id == DocumentTemplateRevision.template_id)
        .where(DocumentTemplate.tenant_id == component.tenant_id, DocumentTemplateRevision.content_json.cast(Text()).contains(needle))
    )
    if used:
        raise TemplateStateError("apiError.componentInUse")
    db.delete(component)
    db.flush()


def clear_platform_default(db: Session, document_type: str) -> None:
    db.execute(update(DocumentTemplate).where(DocumentTemplate.tenant_id.is_(None), DocumentTemplate.document_type == document_type).values(is_platform_default=False))
