"""Lesekreise aus Matrizen (hocX 1.17, Paket L4; Prüfung «termin-matrix-k9o1» §2, Entscheide 14.12.2026).

Eine Kreis-Quelle (``circle_source``) kann eine **Personen-Zeile eines Matrix-Blocks** einer
Sitzungsvorlage sein:

- ``matrix_row`` - ein Kreis ← die Personen der Zeile, über alle Spalten oder nur eine bestimmte.
- ``matrix_columns`` - je Spalte ein Kreis (Name = Spaltentitel). Nur Spalten mit stabiler ID: aus
  der Vorlage oder automatisch aus einer Liste (``gen-l-…``); im Protokoll frei angelegte Spalten
  zählen bei ``matrix_row`` mit, ergeben aber keinen eigenen Kreis.

**Anker** (Migration 1420): Traktandum der Vorlage (``template_element_id``) + Block-ID in der
Element-Definition (``matrix_block_key``) + Zeilen-ID (+ Spalten-ID). ``template_element_block``
ist Altbestand und wird von neuen Protokollblöcken nicht gesetzt; die Block-ID der Definition
bleibt beim Speichern und Kopieren gleich. Ein Protokollblock trägt sie seit 1.17 als
``source_block_id`` im Schnappschuss (vom Server gehalten, ``keep_anchor``); ältere Blöcke werden
wie im Vorlagen-Abgleich über ``source_sort_index`` zugeordnet. Im Editor angelegte Blöcke
(``origin = 'protocol'``) sind nie gebunden. Wiederholte Blöcke («pro Termin») desselben
Vorlagen-Blocks: Vereinigung.

**Massgebend** ist das jüngste abgeschlossene Protokoll der Vorlage (Sitzungsdatum; gleiches Datum:
das zuletzt abgeschlossene). ``source_protocol_id`` hält den geltenden Stand fest. Ein später
abgeschlossenes älteres Protokoll ändert nichts; Wiedereröffnen oder Löschen lässt den Kreis stehen
(kein Zurückrechnen, kein Abgleich aus einem offenen Protokoll). Fehlt Block oder Zeile im
Protokoll: kein Abgleich, Kreis bleibt (nie stilles Leeren).

**Ablauf beim Abschluss** (``on_protocol_closed``, aus ``ProtocolService._run_status_transition_hooks``
vor ``circle_freeze.on_protocol_status``): erst abgleichen, dann einfrieren - die neu Eingeteilten
lesen das Protokoll, das die Einteilung festlegt.

**Schutz wie L1** (Rechteausweitung):

- Binden/Lösen/Übernehmen nur ``reading_circles.manage`` (Routen).
- Zellen der gebundenen Zeile (Block-PATCH und ``…/matrix-cells``) nur mit MFA-Sitzung und Step-up
  (``guard_block_change``), kein Selbsteintrag ohne Kreis-Recht (403 ``circle_self_enrollment``),
  Audit je Änderung (``matrix.circle_row_changed``, + / − als public_ids). Übrige Zellen bleiben frei.
- Beim Abschluss: mehr als ``MASS_LIMIT`` neue Mitgliedschaften, ein Selbsteintrag der
  abschliessenden Person (z. B. über die Vorbelegung der Vorlage) oder ein Spaltentitel, der einem
  anderen Kreis gehört, ohne Kreis-Recht: das Protokoll schliesst, der Abgleich wird
  **zurückgehalten** (``pending_protocol_id``, Audit ``circle.sync_held``, Meldung
  ``circle.sync_held``) bis zur Übernahme durch Kreis-Verwaltende (``apply_pending``).
- Vorlage: Traktandum mit gebundener Matrix nicht löschbar, gebundener Block/Zeile nicht
  entfernbar und Zeilentyp nicht änderbar (409).

Mandantentrennung: Protokolle, Vorlagen und Personen immer über ``tenant_id``; Personen-IDs aus
Zellen (interne Zahl oder public UUID) nur im eigenen Mandanten, fremde und unbekannte fallen still
weg. ``template_element`` hat keine ``tenant_id`` - geprüft über die Vorlage.
"""
from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.element_types import element_type_code
from app.core.permissions import P
from app.core.security import CurrentUser
from app.models import Circle, CircleMember, ElementDefinition, Participant, Protocol, ProtocolElement, ProtocolElementBlock, Template, TemplateElement
from app.models.entities import CircleSource
from app.services import circle_source_service as base
from app.services.audit_service import AuditService
from app.services.block_config_shape import bigint_digits

audit = AuditService()

KIND_ROW = base.KIND_MATRIX_ROW
KIND_COLUMNS = base.KIND_MATRIX_COLUMNS
MATRIX_KINDS = base.MATRIX_KINDS
FINAL_STATUS = "abgeschlossen"
PERSON_ROW_TYPES = ("participant", "participants")
HELD_KIND = "circle.sync_held"
# Vom Server gehaltener Anker im Block-Schnappschuss (nicht über den Block-PATCH änderbar)
ANCHOR_KEYS = ("source_block_id", "source_sort_index", "circle_row_checked")
# Vom Server geführt: Personen der gebundenen Zeile, die zuletzt über den Zell-Schutz (MFA, Step-up,
# Audit) gingen, als "Zeile|Spalte|public_id". Was beim Abschluss darüber hinaus dazukommt (Vorbelegung
# der Vorlage, Liste einer automatischen Matrix, Word-Import, Vorlagen-Abgleich), ist ungeprüft.
CHECKED_KEY = "circle_row_checked"


def _error(status_code: int, code: str, message: str, **params: Any) -> HTTPException:
    return base._error(status_code, code, message, **params)


# ── Anker: Vorlage, Traktandum, Block ────────────────────────────────────────────────────────


def _template_element(db: Session, tenant_id: int, template_element_id: int | None) -> tuple[TemplateElement, Template] | None:
    if template_element_id is None:
        return None
    row = db.execute(
        select(TemplateElement, Template).join(Template, Template.id == TemplateElement.template_id)
        .where(TemplateElement.id == template_element_id, Template.tenant_id == tenant_id)
    ).first()
    return (row[0], row[1]) if row else None


def _definition_blocks(db: Session, template_element: TemplateElement) -> list[dict]:
    definition = db.get(ElementDefinition, template_element.element_definition_id)
    blocks = (definition.configuration_json or {}).get("blocks", []) if definition is not None else []
    return [block for block in blocks if isinstance(block, dict)]


def _definition_block(db: Session, template_element: TemplateElement, block_key: str | None) -> dict | None:
    if block_key is None:
        return None
    return next((block for block in _definition_blocks(db, template_element) if str(block.get("id")) == block_key), None)


def _is_matrix_type(element_type_id: Any) -> bool:
    try:
        return element_type_code(int(element_type_id)) == "matrix"
    except (TypeError, ValueError):
        return False


def _person_rows(config: dict) -> list[dict]:
    rows = config.get("rows") if isinstance(config.get("rows"), list) else []
    return [row for row in rows if isinstance(row, dict) and str(row.get("row_type") or "") in PERSON_ROW_TYPES and row.get("id") is not None]


def block_key_of(block: ProtocolElementBlock, definition_blocks: list[dict] | None) -> str | None:
    """Block-ID der Definition für einen Protokollblock (gespeicherter Stand): ``source_block_id``,
    sonst Zuordnung über ``source_sort_index`` wie beim Vorlagen-Abgleich. Im Editor angelegte
    Blöcke sind nie gebunden."""
    if block.origin == "protocol":
        return None
    config = block.configuration_snapshot_json or {}
    if config.get("source_block_id") not in (None, ""):
        return str(config["source_block_id"])
    sort_index = config.get("source_sort_index")
    if sort_index is None or not definition_blocks:
        return None
    match = next((item for item in definition_blocks if item.get("sort_index") == sort_index), None)
    return str(match.get("id")) if match is not None and match.get("id") is not None else None


def keep_anchor(new_config: dict, stored_config: dict | None) -> dict:
    """Block-PATCH: der Anker (Block-ID, Position in der Vorlage) bleibt der gespeicherte - sonst
    liesse sich eine gebundene Zeile durch Umschreiben des Ankers vom Zell-Schutz lösen."""
    stored = stored_config or {}
    result = dict(new_config)
    for key in ANCHOR_KEYS:
        if key in stored:
            result[key] = stored[key]
        else:
            result.pop(key, None)
    return result


def _protocol_matrix_blocks(db: Session, source: CircleSource, protocol: Protocol) -> list[ProtocolElementBlock]:
    """Blöcke des Protokolls zum Anker der Quelle (ausgeblendete zählen nicht)."""
    anchor = _template_element(db, source.tenant_id, source.template_element_id)
    if anchor is None or protocol.tenant_id != source.tenant_id or protocol.template_id != anchor[1].id:
        return []
    definition_blocks = _definition_blocks(db, anchor[0])
    blocks = db.scalars(
        select(ProtocolElementBlock).join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .where(ProtocolElement.protocol_id == protocol.id, ProtocolElement.template_element_id == anchor[0].id)
        .order_by(ProtocolElementBlock.sort_index, ProtocolElementBlock.id)
    ).all()
    return [
        block for block in blocks
        if _is_matrix_type(block.element_type_id) and not (block.configuration_snapshot_json or {}).get("manually_hidden")
        and block_key_of(block, definition_blocks) == source.matrix_block_key
    ]


# ── Personen aus Zellen ──────────────────────────────────────────────────────────────────────


def _cells(column: dict) -> dict:
    cells = column.get("row_values")
    if not isinstance(cells, dict):
        cells = column.get("values") if isinstance(column.get("values"), dict) else {}
    return cells


def _cell_refs(cell: Any) -> list[str]:
    if not isinstance(cell, dict):
        return []
    refs = []
    if cell.get("participant_id") not in (None, "") and not isinstance(cell.get("participant_id"), bool):
        refs.append(str(cell["participant_id"]))
    if isinstance(cell.get("participant_ids"), list):
        refs.extend(str(value) for value in cell["participant_ids"] if value not in (None, "") and not isinstance(value, bool))
    return refs


def _resolve(db: Session, tenant_id: int, refs: Iterable[str]) -> dict[str, int]:
    """Personenwerte (interne Zahl oder public UUID) → interne ID, nur im eigenen Mandanten."""
    numbers: dict[str, int] = {}
    uuids: dict[str, uuid.UUID] = {}
    for ref in set(refs):
        number = bigint_digits(ref)
        if number is not None:
            numbers[ref] = number
            continue
        try:
            uuids[ref] = uuid.UUID(ref)
        except ValueError:
            continue
    result: dict[str, int] = {}
    if numbers:
        known = set(db.scalars(select(Participant.id).where(Participant.tenant_id == tenant_id, Participant.id.in_(set(numbers.values())))))
        result.update({ref: number for ref, number in numbers.items() if number in known})
    if uuids:
        by_public = dict(db.execute(
            select(Participant.public_id, Participant.id).where(Participant.tenant_id == tenant_id, Participant.public_id.in_(set(uuids.values())))
        ).all())
        result.update({ref: by_public[value] for ref, value in uuids.items() if value in by_public})
    return result


@dataclass
class Snapshot:
    """Personen der gebundenen Zeile in einem Protokoll, je Spalte (Vereinigung über Wiederholungen)."""

    columns: dict[str, set[int]] = field(default_factory=dict)
    titles: dict[str, str] = field(default_factory=dict)
    # Spalten mit stabiler ID (Vorlage oder gen-l-) - nur sie ergeben bei «je Spalte» einen Kreis
    stable: set[str] = field(default_factory=set)

    def people(self, column_id: str | None = None) -> set[int]:
        if column_id is not None:
            return set(self.columns.get(column_id, set()))
        return set().union(*self.columns.values()) if self.columns else set()


def _template_column_ids(definition_block: dict | None) -> set[str]:
    config = (definition_block or {}).get("configuration_json") or {}
    columns = config.get("columns") if isinstance(config.get("columns"), list) else []
    return {str(column.get("id")) for column in columns if isinstance(column, dict) and column.get("id") is not None}


def _row_pairs(config: dict, row_ids: set[str]) -> set[tuple[str, str, str]]:
    """(Zeile, Spalte, Personenwert) aller Zellen der Zeilen - roh, für den Vergleich vorher/nachher."""
    columns = config.get("columns") if isinstance(config.get("columns"), list) else []
    pairs: set[tuple[str, str, str]] = set()
    for column in columns:
        if not isinstance(column, dict):
            continue
        cells = _cells(column)
        for row_id in row_ids:
            for ref in _cell_refs(cells.get(row_id)):
                pairs.add((row_id, str(column.get("id", "")), ref))
    return pairs


def snapshot(db: Session, source: CircleSource, protocol: Protocol) -> Snapshot | None:
    """Stand der gebundenen Zeile im Protokoll; None = Block oder Personen-Zeile fehlt."""
    blocks = _protocol_matrix_blocks(db, source, protocol)
    blocks = [block for block in blocks if any(str(row["id"]) == source.matrix_row_id for row in _person_rows(block.configuration_snapshot_json or {}))]
    if not blocks:
        return None
    anchor = _template_element(db, source.tenant_id, source.template_element_id)
    template_columns = _template_column_ids(_definition_block(db, anchor[0], source.matrix_block_key)) if anchor else set()
    raw: dict[str, list[str]] = {}
    result = Snapshot()
    for block in blocks:
        config = block.configuration_snapshot_json or {}
        for column in config.get("columns") or []:
            if not isinstance(column, dict) or column.get("id") in (None, ""):
                continue
            column_id = str(column["id"])
            raw.setdefault(column_id, []).extend(_cell_refs(_cells(column).get(source.matrix_row_id)))
            title = str(column.get("title") or "").strip()
            if title and column_id not in result.titles:
                result.titles[column_id] = title
            if column_id in template_columns or column_id.startswith("gen-l-"):
                result.stable.add(column_id)
    resolved = _resolve(db, source.tenant_id, [ref for refs in raw.values() for ref in refs])
    eligible = base._eligible(db, source.tenant_id, resolved.values())
    for column_id, refs in raw.items():
        result.columns[column_id] = {resolved[ref] for ref in refs if ref in resolved and resolved[ref] in eligible}
    return result


def _plans(db: Session, source: CircleSource, snap: Snapshot) -> tuple[list[base._Plan], set[str] | None]:
    circles = base._source_circles(db, source)
    if source.kind == KIND_ROW:
        desired = snap.people(source.matrix_column_id)
        return [base._Plan(circle=circle, entry_id=None, name=None, desired=desired) for circle in circles], None
    by_key = {circle.source_key: circle for circle in circles if circle.source_key is not None}
    plans = []
    stable = snap.stable
    for column_id in sorted(stable, key=lambda key: list(snap.columns).index(key) if key in snap.columns else 0):
        name = (snap.titles.get(column_id) or "")[: base.NAME_MAX].strip() or f"Spalte {column_id[-8:]}"
        circle = by_key.get(column_id)
        plans.append(base._Plan(circle=circle, entry_id=None, name=name, desired=snap.people(column_id), key=column_id, restore=True))
    return plans, set(stable)


def _diffs(db: Session, source: CircleSource, snap: Snapshot) -> list[base._Diff]:
    plans, live = _plans(db, source, snap)
    return base.diffs_for_plans(db, source, plans, live_keys=live)


def _protocol(db: Session, tenant_id: int, protocol_id: int | None) -> Protocol | None:
    if protocol_id is None:
        return None
    return db.scalar(select(Protocol).where(Protocol.id == protocol_id, Protocol.tenant_id == tenant_id))


def _lock(db: Session, source: CircleSource) -> None:
    db.execute(select(CircleSource.id).where(CircleSource.id == source.id).with_for_update())


def latest_closed_protocol(db: Session, tenant_id: int, template_id: int) -> Protocol | None:
    return db.scalar(
        select(Protocol).where(Protocol.tenant_id == tenant_id, Protocol.template_id == template_id, Protocol.status == FINAL_STATUS)
        .order_by(Protocol.protocol_date.desc(), Protocol.updated_at.desc(), Protocol.id.desc()).limit(1)
    )


def apply_current(
    db: Session, source: CircleSource, *, actor: CurrentUser | None, reason: str, audit_changes: bool = True, notify: bool = True,
    allow_create: bool = False,
) -> list[base._Diff]:
    """Nachrechnen aus dem geltenden Protokoll (Nachtjob, manuell, nach Mitgliederänderung). Nur
    aus einem abgeschlossenen Stand: ist er wiedereröffnet oder gelöscht, bleibt der Kreis."""
    _lock(db, source)
    protocol = _protocol(db, source.tenant_id, source.source_protocol_id)
    if protocol is None or protocol.status != FINAL_STATUS:
        return []
    snap = snapshot(db, source, protocol)
    if snap is None:
        return []
    diffs = _diffs(db, source, snap)
    if not allow_create:
        # Nachrechnen (Nachtjob, manuell) legt keine neuen Kreise an - neue Spalten kommen nur über
        # Binden, Abschluss oder Übernahme (mit Schutzregeln)
        diffs = [diff for diff in diffs if not diff.created]
    return base.write_diffs(db, source, diffs, actor=actor, reason=reason, audit_changes=audit_changes, notify=notify,
                            protocol_public_id=str(protocol.public_id))


def desired_users(db: Session, source: CircleSource, circle: Circle) -> set[int]:
    """Personen, die der geltende Stand dem Kreis gibt (Einfrieren L2)."""
    protocol = _protocol(db, source.tenant_id, source.source_protocol_id)
    if protocol is None or protocol.status != FINAL_STATUS:
        return set()
    snap = snapshot(db, source, protocol)
    if snap is None:
        return set()
    if source.kind == KIND_ROW:
        return snap.people(source.matrix_column_id)
    return snap.people(circle.source_key) if circle.source_key in snap.stable else set()


# ── Abschluss ────────────────────────────────────────────────────────────────────────────────


def sources_of_template(db: Session, tenant_id: int, template_id: int) -> list[CircleSource]:
    return list(db.scalars(
        select(CircleSource).join(TemplateElement, TemplateElement.id == CircleSource.template_element_id)
        .where(CircleSource.tenant_id == tenant_id, CircleSource.kind.in_(MATRIX_KINDS), TemplateElement.template_id == template_id)
        .order_by(CircleSource.id)
    ))


def _is_latest(db: Session, protocol: Protocol) -> bool:
    """Kein anderes abgeschlossenes Protokoll der Vorlage mit späterem Sitzungsdatum."""
    later = db.scalar(select(Protocol.id).where(
        Protocol.tenant_id == protocol.tenant_id, Protocol.template_id == protocol.template_id, Protocol.status == FINAL_STATUS,
        Protocol.id != protocol.id, Protocol.protocol_date > protocol.protocol_date,
    ).limit(1))
    return later is None


def _checked_people(db: Session, source: CircleSource, protocol: Protocol) -> dict[str | None, set[int]]:
    """Über den Zell-Schutz bestätigte Personen der gebundenen Zeile je Spalte (None = alle Spalten)."""
    result: dict[str | None, set[int]] = {None: set()}
    for block in _protocol_matrix_blocks(db, source, protocol):
        for row, column, pid in parse_checked(db, source.tenant_id, block.configuration_snapshot_json):
            if row != source.matrix_row_id:
                continue
            result[None].add(pid)
            result.setdefault(column, set()).add(pid)
    return result


def _unchecked_added(diffs: list[base._Diff], source: CircleSource, checked: dict[str | None, set[int]]) -> bool:
    for diff in diffs:
        if source.kind == KIND_COLUMNS:
            vouched = checked.get(diff.plan.key, set())
        else:
            vouched = checked.get(source.matrix_column_id, set()) if source.matrix_column_id else checked[None]
        if diff.added - vouched:
            return True
    return False


def _hold_reason(diffs: list[base._Diff], actor_user_id: int | None, is_manager: bool, *, unchecked: bool = False) -> str | None:
    """Zurückhalten ohne Kreis-Recht der abschliessenden Person: Selbsteintrag, viele Neue, fremder
    Kreisname oder Neue, die nicht über den Zell-Schutz kamen (Vorbelegung, Liste, Import). Ohne
    handelnde Person (z. B. Word-Import) wird jede Erweiterung zurückgehalten."""
    if is_manager:
        return None
    added = sum(len(diff.added) for diff in diffs)
    if actor_user_id is None and added:
        return "no_actor"
    if actor_user_id is not None and any(actor_user_id in diff.added for diff in diffs):
        return "self_enrollment"
    if added > base.MASS_LIMIT:
        return "mass_change"
    if any(diff.collides for diff in diffs):
        return "name_collision"
    if unchecked:
        return "unchecked_change"
    return None


def _hold(db: Session, source: CircleSource, protocol: Protocol, diffs: list[base._Diff], reason: str, actor_user_id: int | None) -> None:
    source.pending_protocol_id = protocol.id
    source.updated_at = base._now()
    circles = [diff.circle for diff in diffs if diff.circle is not None] or base._source_circles(db, source)
    added = sum(len(diff.added) for diff in diffs)
    for circle in circles:
        audit.log(db, action="circle.sync_held", actor_user_id=actor_user_id, tenant_id=source.tenant_id, entity_type="circle",
                  entity_id=circle.id, commit=False,
                  details={"source": str(source.public_id), "kind": source.kind, "protocol": str(protocol.public_id), "reason": reason,
                           "added_count": added, "removed_count": sum(len(diff.removed) for diff in diffs)})
    held = base._Diff(circle=circles[0] if circles else None, plan=base._Plan(None, None, None, set()), added=set().union(*(d.added for d in diffs)) if diffs else set(),
                      removed=set().union(*(d.removed for d in diffs)) if diffs else set())
    if held.circle is not None:
        base._notify(db, source.tenant_id, held, None, actor_user_id=actor_user_id, kind=HELD_KIND)
    db.flush()


def _refreeze(db: Session, protocol: Protocol, source: CircleSource, actor: CurrentUser) -> None:
    """Übernahme nach dem Abschluss: das festlegende Protokoll friert den neuen Stand ein (die neu
    Eingeteilten lesen es), wenn sein Lesekreis aus dieser Quelle stammt."""
    from app.services import circle_freeze

    current = db.scalar(select(Circle).where(Circle.id == protocol.reading_circle_id, Circle.tenant_id == protocol.tenant_id)) \
        if protocol.reading_circle_id is not None else None
    if current is None or current.frozen_from_id is None or protocol.status != FINAL_STATUS:
        return
    origin = circle_freeze.origin_of(db, current)
    if origin is None or origin.source_id != source.id:
        return
    previous_id = current.id
    protocol.reading_circle_id = origin.id
    db.flush()
    circle_freeze.after_assignment(db, actor, protocol, previous_id)


def on_protocol_closed(db: Session, protocol: Protocol, *, actor_user_id: int | None) -> None:
    """Haken beim Abschluss (ohne Commit), vor dem Einfrieren."""
    sources = sources_of_template(db, protocol.tenant_id, protocol.template_id)
    if not sources or not _is_latest(db, protocol):
        return
    managers = set(base.circle_managers(db, protocol.tenant_id))
    for source in sources:
        _lock(db, source)
        snap = snapshot(db, source, protocol)
        if snap is None:
            for circle in base._source_circles(db, source):
                audit.log(db, action="circle.source_missing", actor_user_id=actor_user_id, tenant_id=source.tenant_id, entity_type="circle",
                          entity_id=circle.id, commit=False, details={"source": str(source.public_id), "protocol": str(protocol.public_id)})
            continue
        diffs = _diffs(db, source, snap)
        unchecked = _unchecked_added(diffs, source, _checked_people(db, source, protocol))
        reason = _hold_reason(diffs, actor_user_id, actor_user_id in managers, unchecked=unchecked)
        if reason is not None:
            _hold(db, source, protocol, diffs, reason, actor_user_id)
            continue
        base.write_diffs(db, source, diffs, actor=None, actor_user_id=actor_user_id, reason="protocol_closed",
                         protocol_public_id=str(protocol.public_id))
        source.source_protocol_id = protocol.id
        source.pending_protocol_id = None
        db.flush()


def apply_pending(db: Session, actor: CurrentUser, source: CircleSource) -> base.CircleSourceSyncResult:
    """Zurückgehaltenen Abgleich übernehmen (nur ``reading_circles.manage``, Route). Das Protokoll
    muss noch abgeschlossen und das jüngste sein; sonst verfällt der Vorschlag (409)."""
    if source.kind not in MATRIX_KINDS or source.pending_protocol_id is None:
        raise _error(status.HTTP_409_CONFLICT, "circle_source_nothing_pending", "Es wartet kein Abgleich.")
    _lock(db, source)
    protocol = _protocol(db, source.tenant_id, source.pending_protocol_id)
    if protocol is None or protocol.status != FINAL_STATUS or not _is_latest(db, protocol):
        source.pending_protocol_id = None
        db.commit()
        raise _error(status.HTTP_409_CONFLICT, "circle_source_pending_stale", "Das Protokoll ist nicht mehr der massgebende Stand.")
    snap = snapshot(db, source, protocol)
    if snap is None:
        raise _error(status.HTTP_409_CONFLICT, "circle_source_missing_in_protocol", "Block oder Zeile fehlt im Protokoll.")
    diffs = base.write_diffs(db, source, _diffs(db, source, snap), actor=actor, reason="pending_applied", protocol_public_id=str(protocol.public_id))
    source.source_protocol_id = protocol.id
    source.pending_protocol_id = None
    db.flush()
    _refreeze(db, protocol, source, actor)
    count = len(base._source_circles(db, source))
    db.commit()
    return base._summary(diffs, count)


# ── Binden (nur reading_circles.manage, Routen) ──────────────────────────────────────────────


@dataclass
class Anchor:
    template: Template
    template_element: TemplateElement
    block: dict
    row: dict


def resolve_anchor(db: Session, tenant_id: int, *, template_element_id: uuid.UUID, block_key: str, row_id: str,
                   column_id: str | None = None) -> Anchor:
    """Anker aus der Auswahl (public_id des Traktandums) prüfen: Matrix-Block der Definition,
    Personen-Zeile, ggf. Spalte der Vorlage."""
    row = db.execute(
        select(TemplateElement, Template).join(Template, Template.id == TemplateElement.template_id)
        .where(TemplateElement.public_id == template_element_id, Template.tenant_id == tenant_id)
    ).first()
    if row is None:
        raise _error(status.HTTP_404_NOT_FOUND, "circle_source_template_not_found", "Traktandum nicht gefunden")
    template_element, template = row
    block = _definition_block(db, template_element, block_key)
    if block is None or not _is_matrix_type(block.get("element_type_id")):
        raise _error(status.HTTP_400_BAD_REQUEST, "circle_source_matrix_unknown", "Matrix-Block gehört nicht zu diesem Traktandum")
    person_row = next((item for item in _person_rows(block.get("configuration_json") or {}) if str(item["id"]) == row_id), None)
    if person_row is None:
        raise _error(status.HTTP_400_BAD_REQUEST, "circle_source_matrix_row", "Zeile ist keine Personen-Zeile dieser Matrix", field="row_id")
    if column_id is not None and column_id not in _template_column_ids(block) and not column_id.startswith("gen-l-"):
        raise _error(status.HTTP_400_BAD_REQUEST, "circle_source_matrix_column", "Spalte gehört nicht zu dieser Matrix", field="column_id")
    return Anchor(template, template_element, block, person_row)


def _set_anchor(source: CircleSource, anchor: Anchor, *, row_id: str, column_id: str | None, block_key: str) -> None:
    base.clear_list_fields(source)
    source.template_element_id = anchor.template_element.id
    source.matrix_block_key = block_key
    source.matrix_row_id = row_id
    source.matrix_column_id = column_id
    source.pending_protocol_id = None


def _initial_sync(db: Session, actor: CurrentUser, source: CircleSource, template: Template) -> None:
    """Beim Binden: Stand des jüngsten abgeschlossenen Protokolls (falls vorhanden) gleich anwenden."""
    latest = latest_closed_protocol(db, source.tenant_id, template.id)
    source.source_protocol_id = latest.id if latest is not None else None
    db.flush()
    if latest is not None:
        apply_current(db, source, actor=actor, reason="bound", allow_create=True)


def bind_row(db: Session, actor: CurrentUser, circle: Circle, *, template_element_id: uuid.UUID, block_key: str, row_id: str,
             column_id: str | None) -> Circle:
    """Ein Kreis ← Personen-Zeile (alle Spalten oder eine)."""
    base._ensure_bindable(circle)
    anchor = resolve_anchor(db, actor.current_tenant_id, template_element_id=template_element_id, block_key=block_key, row_id=row_id,
                            column_id=column_id)
    previous = db.scalar(select(CircleSource).where(CircleSource.id == circle.source_id, CircleSource.tenant_id == circle.tenant_id)) \
        if circle.source_id is not None else None
    if previous is not None and previous.kind not in base.SINGLE_KINDS:
        raise _error(status.HTTP_409_CONFLICT, "circle_source_is_set", "Der Kreis gehört zu einem Kreis-Satz.")
    if previous is not None:
        source = previous
        same = (source.kind == KIND_ROW and source.template_element_id == anchor.template_element.id and source.matrix_block_key == block_key
                and source.matrix_row_id == row_id)
        if not same:
            db.query(CircleMember).filter(CircleMember.source_id == source.id, CircleMember.tenant_id == source.tenant_id).delete(synchronize_session=False)
        source.kind = KIND_ROW
        _set_anchor(source, anchor, row_id=row_id, column_id=column_id, block_key=block_key)
        source.updated_at = base._now()
    else:
        source = CircleSource(tenant_id=circle.tenant_id, kind=KIND_ROW, created_by=actor.user_id)
        _set_anchor(source, anchor, row_id=row_id, column_id=column_id, block_key=block_key)
        db.add(source)
        db.flush()
        circle.source_id = source.id
    db.flush()
    audit.log(db, action="circle.source_bound", actor=actor, entity_type="circle", entity_id=circle.id, commit=False, details={
        "source": str(source.public_id), "kind": KIND_ROW, "template": str(anchor.template.public_id), "block": block_key, "row": row_id,
        "column": column_id, "changed": previous is not None,
    })
    _initial_sync(db, actor, source, anchor.template)
    circle.updated_at = base._now()
    db.commit()
    return circle


def create_column_set(db: Session, actor: CurrentUser, *, template_element_id: uuid.UUID, block_key: str, row_id: str,
                      column_ids: list[str] | None = None) -> CircleSource:
    """Je Spalte der Matrix ein Kreis (Personen aus der Zeile). Ohne ``column_ids`` alle Spalten mit fester
    Kennung als Kreis-Satz, auch später dazukommende. Mit ``column_ids`` (1.18, Häkchen im Dialog) wird je
    gewählter Spalte ein eigener Kreis angelegt und an diese Spalte gebunden (Name = Spaltentitel, bei
    gleichem Namen «(2)»); später dazukommende Spalten ergeben dann keinen Kreis."""
    anchor = resolve_anchor(db, actor.current_tenant_id, template_element_id=template_element_id, block_key=block_key, row_id=row_id)
    if column_ids is not None:
        return _create_chosen_columns(db, actor, anchor, template_element_id=template_element_id, block_key=block_key, row_id=row_id,
                                      column_ids=list(dict.fromkeys(column_ids)))
    source = CircleSource(tenant_id=anchor.template.tenant_id, kind=KIND_COLUMNS, created_by=actor.user_id)
    _set_anchor(source, anchor, row_id=row_id, column_id=None, block_key=block_key)
    db.add(source)
    db.flush()
    audit.log(db, action="circle.source_bound", actor=actor, entity_type="circle_source", entity_id=source.id, commit=False, details={
        "source": str(source.public_id), "kind": KIND_COLUMNS, "template": str(anchor.template.public_id), "block": block_key, "row": row_id,
    })
    _initial_sync(db, actor, source, anchor.template)
    db.commit()
    return source


def _create_chosen_columns(db: Session, actor: CurrentUser, anchor: "Anchor", *, template_element_id: uuid.UUID, block_key: str,
                           row_id: str, column_ids: list[str]) -> CircleSource:
    known = _template_column_ids(_definition_block(db, anchor.template_element, block_key))
    if not column_ids or any(key not in known and not key.startswith("gen-l-") for key in column_ids):
        raise _error(status.HTTP_422_UNPROCESSABLE_ENTITY, "circle_source_column_invalid", "Diese Spalten haben keine feste Kennung.")
    options_block = next((b for b in options(db, actor.current_tenant_id, anchor.template.public_id)["blocks"]
                          if b["block_key"] == block_key and b["template_element_id"] == template_element_id), None)
    titles = {column["id"]: column["title"] for column in (options_block or {}).get("columns", [])}
    latest = latest_closed_protocol(db, anchor.template.tenant_id, anchor.template.id)
    probe = CircleSource(tenant_id=anchor.template.tenant_id, kind=KIND_COLUMNS, template_element_id=anchor.template_element.id,
                         matrix_block_key=block_key, matrix_row_id=row_id)
    snap = snapshot(db, probe, latest) if latest is not None else None
    first: CircleSource | None = None
    refs: list[Circle] = []
    for key in column_ids:
        title = ((snap.titles.get(key) if snap else None) or titles.get(key) or "").strip()
        name = base._unique_name(db, anchor.template.tenant_id, title or f"Spalte {key[-8:]}")
        circle = Circle(tenant_id=anchor.template.tenant_id, name=name)
        db.add(circle)
        db.flush()
        bind_row(db, actor, circle, template_element_id=template_element_id, block_key=block_key, row_id=row_id, column_id=key)
        refs.append(circle)
        first = first or db.get(CircleSource, circle.source_id)
    assert first is not None
    first._chosen_circles = refs  # type: ignore[attr-defined]  # nur für die Antwort der Route
    return first


# ── Lesen (Auswahl, Vorschau, Kennzeichen) ───────────────────────────────────────────────────


def options(db: Session, tenant_id: int, template_id: uuid.UUID) -> dict[str, Any]:
    """Matrix-Blöcke einer Vorlage mit Personen-Zeilen und Spalten (Auswahl im Dialog)."""
    template = db.scalar(select(Template).where(Template.public_id == template_id, Template.tenant_id == tenant_id))
    if template is None:
        raise _error(status.HTTP_404_NOT_FOUND, "circle_source_template_not_found", "Vorlage nicht gefunden")
    result = []
    for template_element in db.scalars(select(TemplateElement).where(TemplateElement.template_id == template.id).order_by(TemplateElement.sort_index)):
        definition = db.get(ElementDefinition, template_element.element_definition_id)
        for block in _definition_blocks(db, template_element):
            if not _is_matrix_type(block.get("element_type_id")):
                continue
            config = block.get("configuration_json") or {}
            rows = _person_rows(config)
            if not rows:
                continue
            columns = [
                {"id": str(column["id"]), "title": str(column.get("title") or "")}
                for column in (config.get("columns") or []) if isinstance(column, dict) and column.get("id") is not None
            ]
            auto = config.get("auto_source") if isinstance(config.get("auto_source"), dict) else None
            result.append({
                "template_element_id": template_element.public_id, "section": template_element.section_name,
                "block_key": str(block.get("id")), "block_title": str(block.get("block_title") or block.get("title") or (definition.title if definition else "")),
                "rows": [{"id": str(row["id"]), "label": str(row.get("label") or "")} for row in rows],
                "columns": columns, "auto_columns": (auto or {}).get("type") if config.get("mode") == "auto" else None,
            })
    return {"template_id": template.public_id, "template_name": template.name, "blocks": result}


def _taken_names(db: Session, tenant_id: int, names: list[str]) -> dict[str, uuid.UUID]:
    """Bestehende Kreise (ohne eingefrorene Kopien) mit gleichem Namen: Name (klein) → public_id."""
    wanted = {name.strip().lower() for name in names if name.strip()}
    if not wanted:
        return {}
    rows = db.execute(select(Circle.name, Circle.public_id).where(
        Circle.tenant_id == tenant_id, Circle.frozen_from_id.is_(None), func.lower(func.btrim(Circle.name)).in_(wanted),
    ).order_by(Circle.id)).all()
    return {name.strip().lower(): public_id for name, public_id in rows}


def preview(db: Session, tenant_id: int, *, kind: str, template_element_id: uuid.UUID, block_key: str, row_id: str, column_id: str | None,
            circle: Circle | None) -> dict[str, Any]:
    """Was eine Bindung heute ergäbe (Stand des jüngsten abgeschlossenen Protokolls) - schreibt nichts."""
    anchor = resolve_anchor(db, tenant_id, template_element_id=template_element_id, block_key=block_key, row_id=row_id, column_id=column_id)
    latest = latest_closed_protocol(db, tenant_id, anchor.template.id)
    probe = CircleSource(tenant_id=tenant_id, kind=kind, template_element_id=anchor.template_element.id, matrix_block_key=block_key,
                         matrix_row_id=row_id, matrix_column_id=column_id)
    snap = snapshot(db, probe, latest) if latest is not None else None
    plans: list[tuple[str, str | None, set[int]]] = []
    if snap is not None:
        if kind == KIND_ROW:
            plans.append((circle.name if circle else "", None, snap.people(column_id)))
        else:
            for key in snap.columns:
                if key in snap.stable:
                    plans.append(((snap.titles.get(key) or "")[: base.NAME_MAX].strip() or f"Spalte {key[-8:]}", key, snap.people(key)))
    everyone = set().union(*(plan[2] for plan in plans)) if plans else set()
    info = base.people(db, tenant_id, everyone)
    persons = [info[pid] for pid in everyone if pid in info]
    taken = _taken_names(db, tenant_id, [name for name, _key, _ids in plans]) if kind == KIND_COLUMNS else {}
    return {
        "circles": [
            {"name": name, "column_id": key,
             "existing_circle_id": circle.public_id if (circle and kind == KIND_ROW) else taken.get(name.lower()),
             # Gleicher Name wie ein bestehender Kreis: neuer Kreis bekommt «(2)» (Entscheid 9), der bestehende bleibt unberührt
             "final_name": base._unique_name(db, tenant_id, name) if name.lower() in taken else None,
             "people": sorted((info[pid] for pid in ids if pid in info), key=lambda person: person.display_name.lower())}
            for name, key, ids in plans
        ],
        "people_count": len(persons), "lacks_read_count": sum(1 for p in persons if p.lacks_read),
        "lacks_login_count": sum(1 for p in persons if p.lacks_login), "list_editor_count": base.list_editor_count(db, tenant_id),
        "protocol_id": latest.public_id if latest is not None else None,
        "protocol_number": latest.protocol_number if latest is not None else None,
        "protocol_date": latest.protocol_date if latest is not None else None,
        "missing": latest is not None and snap is None,
    }


def read_fields(db: Session, source: CircleSource) -> dict[str, Any]:
    """Felder der Matrix-Quelle für ``CircleSourceRead`` (nur Kreis-Verwaltende)."""
    anchor = _template_element(db, source.tenant_id, source.template_element_id)
    if anchor is None:
        return {"missing": True, "matrix_block_key": source.matrix_block_key, "matrix_row_id": source.matrix_row_id,
                "matrix_column_id": source.matrix_column_id}
    template_element, template = anchor
    block = _definition_block(db, template_element, source.matrix_block_key) or {}
    config = block.get("configuration_json") or {}
    row = next((item for item in _person_rows(config) if str(item["id"]) == source.matrix_row_id), None)
    column = next((item for item in (config.get("columns") or []) if isinstance(item, dict) and str(item.get("id")) == source.matrix_column_id), None)
    current = _protocol(db, source.tenant_id, source.source_protocol_id)
    pending = _protocol(db, source.tenant_id, source.pending_protocol_id)
    latest = latest_closed_protocol(db, source.tenant_id, template.id)
    missing_in_latest = latest is not None and (current is None or latest.id == current.id) and snapshot(db, source, latest) is None
    return {
        "template_id": template.public_id, "template_name": template.name, "template_element_id": template_element.public_id,
        "matrix_block_key": source.matrix_block_key, "matrix_block_title": str(block.get("block_title") or block.get("title") or template_element.section_name),
        "matrix_row_id": source.matrix_row_id, "matrix_row_label": str(row.get("label") or "") if row else None,
        "matrix_column_id": source.matrix_column_id, "matrix_column_title": str(column.get("title") or "") if column else None,
        "source_protocol_id": current.public_id if current else None, "source_protocol_number": current.protocol_number if current else None,
        "source_protocol_date": current.protocol_date if current else None,
        "pending_protocol_id": pending.public_id if pending else None, "pending_protocol_number": pending.protocol_number if pending else None,
        "missing": row is None or not block, "missing_in_protocol": missing_in_latest,
    }


def _binding_circles(db: Session, sources: list[CircleSource]) -> dict[int, list[Circle]]:
    if not sources:
        return {}
    circles = db.scalars(select(Circle).where(
        Circle.tenant_id == sources[0].tenant_id, Circle.source_id.in_([s.id for s in sources]), Circle.frozen_from_id.is_(None),
        Circle.archived_at.is_(None),
    ).order_by(Circle.name))
    grouped: dict[int, list[Circle]] = {s.id: [] for s in sources}
    for circle in circles:
        grouped[circle.source_id].append(circle)
    return grouped


def bindings_for_protocol(db: Session, protocol: Protocol) -> list[dict[str, Any]]:
    """Kennzeichen im Editor: gebundene Zeilen der Matrix-Blöcke dieses Protokolls (nur Kreisnamen)."""
    sources = sources_of_template(db, protocol.tenant_id, protocol.template_id)
    if not sources:
        return []
    circles = _binding_circles(db, sources)
    result = []
    for source in sources:
        for block in _protocol_matrix_blocks(db, source, protocol):
            result.append({"block_id": block.public_id, "row_id": source.matrix_row_id, "column_id": source.matrix_column_id,
                           "per_column": source.kind == KIND_COLUMNS, "circles": [c.name for c in circles.get(source.id, [])],
                           "requires_mfa": True})
    return result


def bindings_for_template(db: Session, tenant_id: int, template: Template) -> list[dict[str, Any]]:
    """Kennzeichen in der Vorlage: Traktandum, Block, Zeile und Kreisnamen."""
    sources = sources_of_template(db, tenant_id, template.id)
    circles = _binding_circles(db, sources)
    elements = dict(db.execute(select(TemplateElement.id, TemplateElement.public_id).where(TemplateElement.template_id == template.id)).all())
    return [
        {"template_element_id": elements.get(source.template_element_id), "block_key": source.matrix_block_key, "row_id": source.matrix_row_id,
         "column_id": source.matrix_column_id, "per_column": source.kind == KIND_COLUMNS, "circles": [c.name for c in circles.get(source.id, [])],
         "requires_mfa": True}
        for source in sources
    ]


# ── Zell-Schutz der gebundenen Zeile ─────────────────────────────────────────────────────────


def _bound_sources(db: Session, protocol: Protocol, block: ProtocolElementBlock) -> list[CircleSource]:
    if not _is_matrix_type(block.element_type_id) or block.origin == "protocol":
        return []
    element = db.get(ProtocolElement, block.protocol_element_id)
    if element is None or element.template_element_id is None:
        return []
    sources = list(db.scalars(select(CircleSource).where(
        CircleSource.tenant_id == protocol.tenant_id, CircleSource.kind.in_(MATRIX_KINDS),
        CircleSource.template_element_id == element.template_element_id,
    )))
    if not sources:
        return []
    anchor = _template_element(db, protocol.tenant_id, element.template_element_id)
    key = block_key_of(block, _definition_blocks(db, anchor[0]) if anchor else None)
    return [source for source in sources if key is not None and source.matrix_block_key == key]


def _checked_pairs(db: Session, protocol: Protocol, pairs: set[tuple[str, str, int]]) -> list[str]:
    public = dict(db.execute(
        select(Participant.id, Participant.public_id).where(Participant.tenant_id == protocol.tenant_id, Participant.id.in_({p for *_, p in pairs}))
    ).all()) if pairs else {}
    return sorted(f"{row}|{column}|{public[pid]}" for row, column, pid in pairs if pid in public)


def guard_block_change(db: Session, user: CurrentUser, protocol: Protocol, block: ProtocolElementBlock, old_config: dict | None,
                       new_config: dict) -> dict:
    """Vor dem Speichern einer Matrix: ändert sich die gebundene Zeile, braucht es MFA-Sitzung und
    frische Bestätigung; ein Selbsteintrag nur mit Kreis-Recht. Danach Audit (ohne Commit; die
    Route committet mit der Änderung). Liefert die zu speichernde Konfiguration mit dem vom Server
    geführten Prüfstand (``circle_row_checked``)."""
    stored_checked = (old_config or {}).get(CHECKED_KEY)
    result = {key: value for key, value in new_config.items() if key != CHECKED_KEY}
    if stored_checked is not None:
        result[CHECKED_KEY] = stored_checked
    sources = _bound_sources(db, protocol, block)
    if not sources:
        return result
    rows = {source.matrix_row_id for source in sources if source.matrix_row_id}
    before = _row_pairs(old_config or {}, rows)
    after = _row_pairs(new_config or {}, rows)
    if before == after:
        return result
    resolved = _resolve(db, protocol.tenant_id, [ref for _, _, ref in before | after])
    old_pairs = {(row, column, resolved[ref]) for row, column, ref in before if ref in resolved}
    new_pairs = {(row, column, resolved[ref]) for row, column, ref in after if ref in resolved}
    if old_pairs == new_pairs:
        # Nur andere Schreibweise derselben Personen (interne Zahl ↔ public UUID): keine Änderung
        return result
    from app.auth_security.step_up import ADMIN, require_recent_auth

    if not user.mfa_verified:
        raise _error(status.HTTP_403_FORBIDDEN, "matrix_bound_mfa_required",
                     "Diese Matrix-Zeile steuert Lesekreise: Ändern nur in einer Sitzung mit zweitem Faktor.")
    require_recent_auth(user, kind=ADMIN, action="matrix.bound_row_change")
    added = {pid for *_, pid in new_pairs - old_pairs}
    removed = {pid for *_, pid in old_pairs - new_pairs}
    if user.user_id in added and not user.can(P.READING_CIRCLES_MANAGE):
        raise _error(status.HTTP_403_FORBIDDEN, "circle_self_enrollment",
                     "Diese Änderung brächte dich selbst in einen Lesekreis. Das darf nur, wer Kreise verwaltet.")
    audit.log(db, action="matrix.circle_row_changed", actor=user, entity_type="protocol", entity_id=protocol.id, commit=False, details={
        "protocol": str(protocol.public_id), "block": str(block.public_id), "sources": [str(source.public_id) for source in sources],
        "added": base._public_ids(db, protocol.tenant_id, added), "removed": base._public_ids(db, protocol.tenant_id, removed),
        "added_count": len(added), "removed_count": len(removed),
    })
    # Geprüft bleibt, was schon geprüft war und noch da ist, plus was diese Person eben (mit MFA,
    # auditiert) hinzugefügt hat; eine ungeprüfte Vorbelegung wird durch Mitspeichern nicht geprüft
    checked = (parse_checked(db, protocol.tenant_id, old_config) & new_pairs) | (new_pairs - old_pairs)
    result[CHECKED_KEY] = _checked_pairs(db, protocol, checked)
    return result


def parse_checked(db: Session, tenant_id: int, config: dict | None) -> set[tuple[str, str, int]]:
    """Gespeicherten Prüfstand lesen (public_ids im eigenen Mandanten)."""
    raw = (config or {}).get(CHECKED_KEY)
    if not isinstance(raw, list):
        return set()
    parts = [str(item).split("|") for item in raw if isinstance(item, str) and item.count("|") == 2]
    resolved = _resolve(db, tenant_id, [part[2] for part in parts])
    return {(row, column, resolved[ref]) for row, column, ref in parts if ref in resolved}


# ── Vorlage: Löschsperre ─────────────────────────────────────────────────────────────────────


def _bound_to_elements(db: Session, tenant_id: int, template_element_ids: list[int]) -> list[CircleSource]:
    if not template_element_ids:
        return []
    return list(db.scalars(select(CircleSource).where(
        CircleSource.tenant_id == tenant_id, CircleSource.template_element_id.in_(template_element_ids), CircleSource.kind.in_(MATRIX_KINDS),
    )))


def ensure_template_element_unbound(db: Session, tenant_id: int, template_element_id: int) -> None:
    if _bound_to_elements(db, tenant_id, [template_element_id]):
        raise _error(status.HTTP_409_CONFLICT, "matrix_bound_to_circle",
                     "Eine Matrix dieses Traktandums bestimmt Mitglieder eines Lesekreises. Zuerst die Bindung in der Kreis-Verwaltung lösen.")


def ensure_template_unbound(db: Session, tenant_id: int, template_id: int) -> None:
    if sources_of_template(db, tenant_id, template_id):
        raise _error(status.HTTP_409_CONFLICT, "matrix_bound_to_circle",
                     "Eine Matrix dieser Vorlage bestimmt Mitglieder eines Lesekreises. Zuerst die Bindung in der Kreis-Verwaltung lösen.")


def ensure_definition_keeps_bound(db: Session, definition: ElementDefinition, new_blocks: list[Any] | None) -> None:
    """Element-Definition speichern: gebundener Matrix-Block und Personen-Zeile müssen bleiben, der
    Zeilentyp bleibt Person(en) (409)."""
    template_element_ids = list(db.scalars(
        select(TemplateElement.id).join(Template, Template.id == TemplateElement.template_id)
        .where(TemplateElement.element_definition_id == definition.id, Template.tenant_id == definition.tenant_id)
    ))
    sources = _bound_to_elements(db, definition.tenant_id, template_element_ids)
    if not sources:
        return
    blocks = {str(block.get("id")): block for block in (new_blocks or []) if isinstance(block, dict)}
    for source in sources:
        block = blocks.get(str(source.matrix_block_key))
        rows = _person_rows((block or {}).get("configuration_json") or {}) if block and _is_matrix_type(block.get("element_type_id")) else []
        if not any(str(row["id"]) == source.matrix_row_id for row in rows):
            raise _error(status.HTTP_409_CONFLICT, "matrix_row_bound_to_circle",
                         "Diese Matrix-Zeile bestimmt Mitglieder eines Lesekreises. Zuerst die Bindung in der Kreis-Verwaltung lösen.")


# ── Nachtabgleich, Export ────────────────────────────────────────────────────────────────────


def job_sources(db: Session, tenant_id: int) -> list[CircleSource]:
    return list(db.scalars(select(CircleSource).where(
        CircleSource.tenant_id == tenant_id, CircleSource.kind.in_(MATRIX_KINDS), CircleSource.source_protocol_id.is_not(None),
    ).order_by(CircleSource.id)))


def job_tenants(db: Session) -> set[int]:
    return set(db.scalars(select(CircleSource.tenant_id).where(
        CircleSource.kind.in_(MATRIX_KINDS), CircleSource.source_protocol_id.is_not(None),
    )))
