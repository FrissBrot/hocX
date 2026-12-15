"""Klassifizierung der Listen - die eine Stelle (hocX 1.18, P5, Migration 1540).

Plan: audit-reports/plans/release-1.18/personen-abschlusscheck-BAU-PRUEFUNG.md (P5), Konzept
personen-listen-KONZEPT-v2 (P5), Entscheide Nutzer 15.12.2026 (Punkt 12).

- **Stufen:** «intern» (1, Standard, ganzer Bestand) und «vertraulich» (2). Wirksam ist wie überall
  ``GREATEST(classification, classification_min)`` (``content_access``). Eine Liste sieht in der App
  nur, wer die Stufe sieht (``clearance_for(user, "app")``: «vertraulich» nur mit Höchststufe 2 der
  Rolle UND MFA-Nachweis der Sitzung). Eine unsichtbare Liste **fehlt ganz** (404, kein Zähler, kein
  Titel) - in ``/lists``, Profil, Personen-Block, Suche, Document Studio, Statistik und
  Tabellen-Momentaufnahmen.
- **Ausgänge ohne Person:** Abgabebox (Kanal share), Claude-Connector und KI-Assistent erreichen eine
  vertrauliche Liste nie - der Assistent nur in einer bestätigten Frage (wie andere vertrauliche
  Objekte). Durchgesetzt im Code (Quellen) und in der Datenbank (RESTRICTIVE-Policies 1540).
- **Quellen sperren:** eine vertrauliche Liste lässt sich nicht als Verantwortlichen-Spalte, Quelle
  einer Abgabe, Matrix-Quelle (``auto_source.list_id``) oder Kreis-Quelle mit Kreisnamen aus der
  Liste (``list_entries``) bzw. Pendenzen-Gruppe nutzen - über diese Wege lecken Bezeichnungen an
  Personen ohne Stufe. Erlaubt bleibt der Kreis aus einer Personen-Spalte (``list_column``, nur mit
  Kreis-Recht; die Mitgliedschaft zeigt keinen Listeninhalt). Wer eine gebundene Liste auf
  «vertraulich» hebt, erhält 409 mit den Bindungen.
- **Ändern:** Heben mit ``meetings.edit`` (Route), Senken nur mit ``settings.manage``, Begründung,
  MFA-Sitzung und Step-up (``classification_change.ensure_lowering_allowed``); Audit
  ``list.classification_changed`` (vorher/nachher, beim Senken mit Begründung).
- **Protokolle:** ein Listen-Block (``linked_list_id``, Zeilen aus Listen, Matrix-Quelle) oder ein
  Personen-Block mit Spalte, Gruppe oder Quelle aus einer vertraulichen Liste macht das Protokoll
  «vertraulich», ohne Ausnahme - im offenen Protokoll sofort (``protocol_classification``,
  Session-Hook ``protocol_contact_level``), beim Abschluss erneut (``apply_at_close``).
- **Hinweis «Prüfen, ob vertraulich»** (Entscheid 12): interne Listen mit heiklen Spaltentiteln
  (Telefon, Adresse, Gesundheit, Allergie …, ``SENSITIVE_TITLE``) - live aus den Titeln gerechnet,
  ohne Datenänderung und ohne Knopf.
"""
from __future__ import annotations

import re
import unicodedata
import uuid
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import Text, cast, false, or_, select
from sqlalchemy.orm import Session

from app.models import ListDefinition
from app.services import content_access

INTERNAL = content_access.INTERNAL
CONFIDENTIAL = content_access.CONFIDENTIAL
SELECTABLE_LEVELS: tuple[int, ...] = (INTERNAL, CONFIDENTIAL)
AUDIT_ACTION = "list.classification_changed"

# Kontakt- und vertrauliche Personenangaben in Spaltentiteln (ohne Akzente, klein). Auch der
# KI-Assistent blendet solche Spalten aus (``claude_access/sources/lists.py``).
SENSITIVE_TITLE = re.compile(
    r"(e-?mail|mail|telefon|tel\b|natel|handy|mobil|phone|adresse|address|strasse|street|plz|postleitzahl|wohnort|"
    r"geburt|birth|jahrgang|alter\b|iban|konto|bank|ahv|avs|sozialvers|versicherten|krankenkasse|gesundheit|allergi|"
    r"medizin|medikament|notfall|religion|konfession|nationalit|pass\b|ausweis|"
    # Kennnummern (ANON-Grundsatz): Mitglieder-, Kunden-, Lizenz-Nr. u. ä. - der Wert allein («JV-1023»)
    # trägt kein Stichwort, das die Pseudonymisierung erkennen könnte (Fund der Evaluation 1.17)
    r"kennnummer|(mitglied|member|membre|socio|kunden|client|lizenz|licen|versicherung|personal|j\+s|midata)\w*[ .-]?"
    r"(nr\b|nr\.|nummer|number|numero|no\b|n°|id\b))"
)


def fold(value: str | None) -> str:
    return "".join(char for char in unicodedata.normalize("NFKD", value or "") if not unicodedata.combining(char)).lower()


def sensitive_title(title: str | None) -> bool:
    return bool(SENSITIVE_TITLE.search(fold(title)))


# ── Stufe und Sicht ──────────────────────────────────────────────────────────────────────────


def level_of(definition: ListDefinition) -> int:
    return content_access.effective_level(definition.classification, definition.classification_min)


def is_confidential(definition: ListDefinition | None) -> bool:
    return definition is not None and level_of(definition) > INTERNAL


def max_level(user: Any) -> int:
    """Höchste Listen-Stufe, die die Person in der App sieht (ohne MFA-Nachweis höchstens «intern»)."""
    return content_access.clearance_for(user, "app").max_level


def can_see(user: Any, definition: ListDefinition | None) -> bool:
    return definition is not None and content_access.clearance_for(user, "app").can_see_object(definition)


def visible_clause(user: Any):
    """SQL-Bedingung auf ``ListDefinition``: Mandant der Person und Stufe sichtbar."""
    return content_access.clearance_for(user, "app").allows(ListDefinition)


def level_clause(level: int):
    """SQL-Bedingung auf ``ListDefinition``: wirksame Stufe höchstens ``level`` (ohne Mandant)."""
    if level < 0:
        return false()
    return content_access.effective_level_expr(ListDefinition) <= level


def hidden_ids(db: Session, tenant_id: int, level: int) -> set[int]:
    """Interne IDs der Listen des Mandanten über ``level`` (Filter für Momentaufnahmen, Statistik)."""
    return set(db.scalars(select(ListDefinition.id).where(
        ListDefinition.tenant_id == tenant_id, content_access.effective_level_expr(ListDefinition) > level,
    )))


def review_hint(definition: ListDefinition) -> bool:
    """Hinweis «Prüfen, ob vertraulich»: interne Liste mit heiklem Spaltentitel."""
    if is_confidential(definition):
        return False
    return any(sensitive_title(column.title) for column in definition.columns or [])


def read_fields(definition: ListDefinition, user: Any | None) -> dict[str, Any]:
    """Felder für ``ListDefinitionRead``: Stufe, ob die Person senken darf, Hinweis."""
    from app.core.permissions import P

    level = level_of(definition)
    can_lower = bool(
        user is not None and int(definition.classification) > INTERNAL and user.can(P.SETTINGS_MANAGE)
    )
    return {"classification": level, "can_lower": can_lower, "review_hint": review_hint(definition)}


# ── Quellen ──────────────────────────────────────────────────────────────────────────────────

SOURCE_KINDS = ("responsible_column", "submission", "matrix_source", "circle_entries")


def source_error(kind: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "list_confidential_source",
            "message": "Eine vertrauliche Liste lässt sich hier nicht als Quelle wählen.",
            "params": {"kind": kind},
        },
    )


def ensure_usable_as_source(definition: ListDefinition | None, kind: str, db: Session | None = None) -> None:
    """Vertrauliche Liste als Quelle (Verantwortliche, Abgabe, Matrix, Kreisnamen): 409. Mit ``db``
    wird die Liste bis zum Commit gesperrt (FOR SHARE) und die Stufe neu gelesen - gleichzeitiges
    Hochstufen (FOR UPDATE in PUT …/classification) sieht die Bindung dann sicher."""
    if definition is not None and db is not None and definition.id is not None:
        ensure_ids_usable_as_source(db, [definition.id], kind)
        return
    if is_confidential(definition):
        raise source_error(kind)


def ensure_ids_usable_as_source(db: Session, list_ids, kind: str) -> None:
    ids = sorted({int(list_id) for list_id in list_ids if list_id})
    if not ids:
        return
    levels = db.execute(
        select(ListDefinition.id, content_access.effective_level_expr(ListDefinition))
        .where(ListDefinition.id.in_(ids)).order_by(ListDefinition.id).with_for_update(read=True)
    ).all()
    if any(level > INTERNAL for _id, level in levels):
        raise source_error(kind)


def _matrix_patterns(list_id: int) -> list[str]:
    # jsonb::text schreibt ``"list_id": 12``; Präfixtreffer prüft _auto_source_refers danach exakt
    return [f'%"list_id": {list_id}%', f'%"list_id": "{list_id}%']


def _auto_source_refers(config: Any, list_id: int) -> bool:
    if not isinstance(config, dict):
        return False
    auto = config.get("auto_source")
    try:
        return isinstance(auto, dict) and auto.get("list_id") is not None and int(auto["list_id"]) == list_id
    except (TypeError, ValueError):
        return False


def bindings(db: Session, definition: ListDefinition, *, limit: int = 20) -> list[dict[str, Any]]:
    """Wege, über die die Liste als Quelle dient und die «vertraulich» ausschliesst."""
    from app.models import ElementDefinition, SubmissionAssignment, TemplateElement
    from app.models.entities import CircleSource
    from app.services import circle_source_service

    found: list[dict[str, Any]] = []
    if definition.responsible_column_id is not None:
        found.append({"kind": "responsible_column", "name": None})
    for row in db.execute(
        select(SubmissionAssignment.public_id, SubmissionAssignment.title).where(
            SubmissionAssignment.tenant_id == definition.tenant_id, SubmissionAssignment.list_definition_id == definition.id,
        ).limit(limit)
    ):
        found.append({"kind": "submission", "id": str(row.public_id), "name": row.title})
    for row in db.execute(
        select(CircleSource.public_id).where(
            CircleSource.tenant_id == definition.tenant_id, CircleSource.list_definition_id == definition.id,
            CircleSource.kind == circle_source_service.KIND_ENTRIES,
        ).limit(limit)
    ):
        found.append({"kind": "circle_entries", "id": str(row.public_id), "name": None})
    patterns = _matrix_patterns(definition.id)
    for row in db.execute(
        select(ElementDefinition.public_id, ElementDefinition.title, ElementDefinition.configuration_json).where(
            ElementDefinition.tenant_id == definition.tenant_id,
            or_(*[cast(ElementDefinition.configuration_json, Text).like(pattern) for pattern in patterns]),
        )
    ):
        blocks = (row.configuration_json or {}).get("blocks") if isinstance(row.configuration_json, dict) else None
        if any(_auto_source_refers((block or {}).get("configuration_json"), definition.id) for block in blocks or [] if isinstance(block, dict)):
            found.append({"kind": "matrix_source", "id": str(row.public_id), "name": row.title})
    from app.models import Template

    for row in db.execute(
        select(TemplateElement.id, TemplateElement.configuration_json, Template.name)
        .join(Template, Template.id == TemplateElement.template_id)
        .where(
            Template.tenant_id == definition.tenant_id,
            or_(*[cast(TemplateElement.configuration_json, Text).like(pattern) for pattern in patterns]),
        )
    ):
        if _auto_source_refers(row.configuration_json, definition.id):
            found.append({"kind": "matrix_source", "id": None, "name": row.name})
    return found[:limit]


# ── Ändern ───────────────────────────────────────────────────────────────────────────────────


def change(db: Session, user: Any, definition: ListDefinition, level: int, *, reason: str | None) -> tuple[int, int]:
    """Gewählte Stufe ändern (ohne Commit). Recht zum Bearbeiten (meetings.edit) prüft die Route."""
    from app.core.permissions import P
    from app.core.security import permission_denied
    from app.services import classification_change
    from app.services.audit_service import AuditService

    if level not in SELECTABLE_LEVELS:
        raise HTTPException(status_code=422, detail={"code": "classification_level_invalid", "message": "classification_level_invalid"})
    before = int(definition.classification)
    lowering = level < before
    if lowering:
        if not user.can(P.SETTINGS_MANAGE):
            raise permission_denied()
        classification_change.ensure_lowering_allowed(user, action="list.classification_lower", reason=reason)
    elif level > max_level(user):
        # Nur wählen, was man danach selbst noch sieht (keine Selbstaussperrung)
        raise HTTPException(status_code=403, detail={"code": "classification_above_clearance", "message": "classification_above_clearance"})
    if level == before:
        return before, level
    if level > INTERNAL:
        found = bindings(db, definition)
        if found:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "list_classification_bound",
                    "message": "Die Liste dient noch als Quelle (Verantwortliche, Abgabe, Matrix oder Kreisnamen).",
                    "bindings": found,
                },
            )
    definition.classification = level
    db.add(definition)
    AuditService().log(
        db, action=AUDIT_ACTION, actor=user, entity_type="list_definition", entity_id=definition.id,
        details=classification_change.audit_details(before, level, lowering=lowering, reason=reason), commit=False,
    )
    db.flush()
    sync_open_protocols(db, definition, removed=lowering)
    return before, level


# ── Protokolle ───────────────────────────────────────────────────────────────────────────────

LIST_PREFIX = "list:"


_BIGINT_MAX = 2**63 - 1


def _int(value: Any) -> int | None:
    """Interne Listen-ID aus einer frei setzbaren Konfiguration; ausserhalb von BIGINT: keine."""
    try:
        number = int(value) if value not in (None, "", False) and not isinstance(value, bool) else None
    except (TypeError, ValueError):
        return None
    return number if number is not None and 0 < number <= _BIGINT_MAX else None


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except (TypeError, ValueError):
        return None


def config_list_refs(config: Any) -> tuple[set[int], set[uuid.UUID]]:
    """Listen, auf die eine Block-Konfiguration zeigt: interne IDs (Listen-Block, Zeilen aus Listen,
    Matrix-Quelle) und öffentliche IDs (Personen-Block: Spalten, Gruppe, Quelle)."""
    ids: set[int] = set()
    public: set[uuid.UUID] = set()
    if not isinstance(config, dict):
        return ids, public
    for value in (config.get("linked_list_id"), (config.get("auto_source") or {}).get("list_id") if isinstance(config.get("auto_source"), dict) else None):
        number = _int(value)
        if number is not None:
            ids.add(number)
    rows = config.get("rows")
    if isinstance(rows, list):
        for row in rows:
            if isinstance(row, dict):
                number = _int(row.get("linked_list_id"))
                if number is not None:
                    ids.add(number)
    if config.get("people_block") is True:
        for key in config.get("people_columns") or []:
            if isinstance(key, str) and key.startswith(LIST_PREFIX):
                ref = _uuid(key.removeprefix(LIST_PREFIX))
                if ref is not None:
                    public.add(ref)
        for key in ("people_group_list_id", "people_list_id"):
            ref = _uuid(config.get(key))
            if ref is not None:
                public.add(ref)
    return ids, public


def refers_to_list(config: Any) -> bool:
    ids, public = config_list_refs(config)
    return bool(ids or public)


def protocol_list_level(db: Session, protocol_id: int) -> int:
    """«Vertraulich», sobald ein Block des Protokolls auf eine vertrauliche Liste zeigt, sonst
    «öffentlich» (keine Wirkung). Ohne Ausnahme der Organisation/Vorlage."""
    from app.models import Protocol, ProtocolElement, ProtocolElementBlock

    tenant_id = db.scalar(select(Protocol.tenant_id).where(Protocol.id == protocol_id))
    if tenant_id is None:
        return content_access.PUBLIC
    ids: set[int] = set()
    public: set[uuid.UUID] = set()
    for config in db.scalars(
        select(ProtocolElementBlock.configuration_snapshot_json)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .where(ProtocolElement.protocol_id == protocol_id)
    ):
        block_ids, block_public = config_list_refs(config)
        ids |= block_ids
        public |= block_public
    if not ids and not public:
        return content_access.PUBLIC
    conditions = []
    if ids:
        conditions.append(ListDefinition.id.in_(ids))
    if public:
        conditions.append(ListDefinition.public_id.in_(public))
    confidential = db.scalar(select(ListDefinition.id).where(
        ListDefinition.tenant_id == tenant_id, or_(*conditions), content_access.effective_level_expr(ListDefinition) > INTERNAL,
    ).limit(1))
    return CONFIDENTIAL if confidential is not None else content_access.PUBLIC


def _open_protocols_referencing(db: Session, definition: ListDefinition) -> set[int]:
    from app.models import Protocol, ProtocolElement, ProtocolElementBlock
    from app.services.protocol_read_scope import FINAL_PROTOCOL_STATUS

    text_config = cast(ProtocolElementBlock.configuration_snapshot_json, Text)
    patterns = [f"%{definition.public_id}%", f'%"linked_list_id": {definition.id}%', f'%"linked_list_id": "{definition.id}%',
                *_matrix_patterns(definition.id)]
    rows = db.execute(
        select(Protocol.id, ProtocolElementBlock.configuration_snapshot_json)
        .join(ProtocolElement, ProtocolElement.protocol_id == Protocol.id)
        .join(ProtocolElementBlock, ProtocolElementBlock.protocol_element_id == ProtocolElement.id)
        .where(Protocol.tenant_id == definition.tenant_id, Protocol.status != FINAL_PROTOCOL_STATUS,
               or_(*[text_config.like(pattern) for pattern in patterns]))
    ).all()
    result: set[int] = set()
    for protocol_id, config in rows:
        ids, public = config_list_refs(config)
        if definition.id in ids or definition.public_id in public:
            result.add(protocol_id)
    return result


def sync_open_protocols(db: Session, definition: ListDefinition, *, removed: bool) -> None:
    """Offene Protokolle, die die Liste zeigen, sofort nachführen (Heben: «vertraulich»; Senken:
    zurück auf die Stufe vor der Anhebung, wenn sie von hier stammte)."""
    from app.services import protocol_classification

    for protocol_id in sorted(_open_protocols_referencing(db, definition)):
        protocol_classification.sync_contact_level(db, protocol_id, removed=removed)
