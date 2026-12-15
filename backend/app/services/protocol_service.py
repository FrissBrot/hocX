import re
import uuid
from datetime import date, timedelta
from types import SimpleNamespace

from fastapi import HTTPException
from sqlalchemy import func, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.core.cycle_utils import reset_boundary
from app.core.element_types import element_type_id_for_code
from app.services.template_patterns import TOKEN_RE, canonical_placeholder
from app.models import (
    AttendanceFine,
    ElementDefinition,
    ElementType,
    Event,
    ListDefinition,
    ListEntry,
    Participant,
    Protocol,
    ProtocolDisplaySnapshot,
    ProtocolElement,
    ProtocolElementBlock,
    ProtocolImage,
    ProtocolTodo,
    ProtocolTodoAssignee,
    ProtocolText,
    RenderType,
    Template,
    TemplateElement,
    TemplateParticipant,
    TodoStatus,
)
from app.services.content_access import effective_level_expr
from app.services import event_visibility
from app.services.event_visibility import event_level_cap_for_protocol, label_shown_everywhere
from app.services.access_service import AccessService
from app.core.lock_ids import PROTOCOL_NUMBERING_LOCK_NAMESPACE

# Namensraum für pg_advisory_xact_lock(ns, template_id): Nummernvergabe und Umnummerierung
# einer Vorlage nacheinander (Audit 2026-11). Andere Namensräume: upload_lock (909100001),
# submission_service (909100002), task_package_service (909100012).


def lock_protocol_numbering(db: Session, template_id: int) -> None:
    """Transaktions-Lock je Vorlage (frei bei Commit/Rollback). Zwei gleichzeitige Erstellungen
    derselben Vorlage verschoben sonst dieselben späteren Geschwister doppelt."""
    db.execute(
        text("SELECT pg_advisory_xact_lock(:ns, :template_id)"),
        {"ns": PROTOCOL_NUMBERING_LOCK_NAMESPACE, "template_id": template_id},
    )
from app.services.block_behavior import resolve_block_behavior
from app.services.event_filter import event_matches_filter, normalize_event_filter, resolve_cycle_event_ids, sort_and_limit
from app.repositories.participant_repository import participant_eligible_on
from app.services import collab_events, field_values, list_columns, list_snapshot_service
from app.services.protocol_todo_service import ProtocolTodoService
from app.services import todo_collective_service
from app.services.responsible_label_service import (
    resolve_display_section_title,
    resolve_responsible_label,
    resolve_responsible_labels_batch,
)
from app.repositories.protocol_repository import ProtocolRepository
from app.schemas.protocol import NextSessionAttendanceEntry, NextSessionRead, ProtocolCreateFromTemplate, ProtocolUpdate
from app.services import public_id_service


def _matrix_build_row_values(column: dict, rows: list[dict]) -> dict:
    """Builds a matrix column's per-row preset cell values: new schema stores explicit
    per-row overrides in `row_overrides`; rows without an override fall back to the row's
    own template_value/template_participant_id/template_participant_ids/template_event_id,
    picked based on the row's type."""
    overrides = column.get("row_overrides") or {}
    result: dict = {}
    for row in rows:
        row_id = str(row.get("id") or "")
        if row_id in overrides and isinstance(overrides[row_id], dict):
            result[row_id] = overrides[row_id]
        else:
            row_type = row.get("row_type") or "text"
            template_value = row.get("template_value") or ""
            if row_type == "text" and str(template_value).strip():
                result[row_id] = {"text_value": str(template_value)}
            elif row_type == "participant" and row.get("template_participant_id"):
                result[row_id] = {"participant_id": row["template_participant_id"]}
            elif row_type == "participants" and row.get("template_participant_ids"):
                result[row_id] = {"participant_ids": row["template_participant_ids"]}
            elif row_type == "event" and row.get("template_event_id"):
                result[row_id] = {"event_id": row["template_event_id"]}
    return result


def _matrix_auto_cell_value(row: dict, col_value: dict, column=None, *, yes: str = "Ja") -> dict:
    """Maps a list entry column value to a matrix cell value based on the row's row_type.
    Zahl, Datum, Auswahl und Ja/Nein kommen als formatierter Text in die Zelle (eingefroren beim
    Abgleich, PRUEFUNG 3.2); Ja/Nein: «Ja» bzw. leer."""
    field = list_columns.field_of(column) if column is not None else None
    if field is not None and field.value_type in field_values.SCALAR_TYPES and field.value_type != field_values.TEXT:
        text = field_values.display_text(field, col_value, yes=yes)
        return {"text_value": text} if text else {}
    row_type = row.get("row_type") or "text"
    ids = col_value.get("participant_ids") or []
    pid = col_value.get("participant_id")
    eid = col_value.get("event_id")
    if ids:
        if row_type == "participants":
            return {"participant_ids": ids}
        if row_type == "participant":
            return {"participant_id": ids[0]}
    if pid is not None:
        if row_type == "participants":
            return {"participant_ids": [pid]}
        return {"participant_id": pid}
    if eid is not None:
        return {"event_id": eid}
    text = str(col_value.get("text_value") or "").strip()
    return {"text_value": text} if text else {}


# --- Vorlagen-Abgleich offener Protokolle (ProtocolService.sync_with_template) ---------
# Schlüssel in configuration_snapshot_json, die im Protokoll erfasste Daten tragen. Alles
# andere stammt aus der Vorlage und wird beim Abgleich durch den aktuellen Stand ersetzt.
_SYNC_USER_CONFIG_KEYS = (
    "manually_hidden",
    "bullet_items",
    "attendance_entries",
    "entries",
    "selected_date",
    "selected_time",
    "session_label",
    "session_tag",
    "linked_list_group_by",
    "linked_list_sort_by",
    "linked_list_sort_direction",
    "quick_todos",
    "quick_todo_tag",
    "todo_items",
    "images",
)
# Zwischenplatz für bestehende Elemente/Blöcke während des Abgleichs (Sortierung ist
# eindeutig und nicht negativ).
_SYNC_PARKED_SORT_INDEX = 1_000_000
_SYNC_FORM_ROW_VALUE_KEYS = ("text_value", "participant_id", "participant_ids", "event_id")


def resequence_protocol_elements(db: Session, elements: list[ProtocolElement]) -> None:
    """Traktanden in genau dieser Reihenfolge auf 10, 20, ... setzen. Erst alle parken, weil
    (protocol_id, sort_index) eindeutig ist; die Session läuft ohne Autoflush, darum flush."""
    for position, element in enumerate(elements):
        element.sort_index = _SYNC_PARKED_SORT_INDEX + position
    db.flush()
    for position, element in enumerate(elements):
        element.sort_index = (position + 1) * 10
        element.section_order_snapshot = element.sort_index
    db.flush()


def _insert_after(sequence: list, item, anchor) -> None:
    """item hinter anchor einfügen (anchor None = an den Anfang)."""
    index = next((i for i, entry in enumerate(sequence) if entry is anchor), None) if anchor is not None else None
    sequence.insert(0 if index is None else index + 1, item)


def _sync_has_value(value) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return True


def _sync_form_row_has_value(row: dict) -> bool:
    return any(_sync_has_value(row.get(key)) for key in _SYNC_FORM_ROW_VALUE_KEYS)


def _sync_matrix_column_has_values(column: dict) -> bool:
    for key in ("row_values", "values"):
        cells = column.get(key)
        if not isinstance(cells, dict):
            continue
        for cell in cells.values():
            if isinstance(cell, dict) and any(_sync_has_value(value) for value in cell.values()):
                return True
    return False


def _sync_merge_form_rows(old_rows: list, fresh_rows: list) -> list[dict]:
    """Zeilen aus der Vorlage (Beschriftung, Typ, Listenverknüpfung) mit den im Protokoll
    erfassten Werten derselben Zeilen-ID. Nicht mehr vorhandene Zeilen fallen weg, ausser
    sie enthalten einen Wert."""
    old_by_id = {
        str(row["id"]): row for row in old_rows if isinstance(row, dict) and row.get("id") is not None
    }
    merged: list[dict] = []
    used_ids: set[str] = set()
    for fresh_row in fresh_rows:
        row_id = str(fresh_row["id"]) if fresh_row.get("id") is not None else None
        old_row = old_by_id.get(row_id) if row_id is not None else None
        if old_row is None:
            merged.append(fresh_row)
            continue
        used_ids.add(row_id)
        row = dict(fresh_row)
        if old_row.get("value_type") == fresh_row.get("value_type"):
            for key in _SYNC_FORM_ROW_VALUE_KEYS:
                if key in old_row:
                    row[key] = old_row[key]
        same_link = (old_row.get("linked_list_id"), old_row.get("linked_list_entry_id")) == (
            fresh_row.get("linked_list_id"),
            fresh_row.get("linked_list_entry_id"),
        )
        for key, value in old_row.items():
            if key == "list_snapshot" and not same_link:
                continue
            if key not in fresh_row or key == "list_snapshot":
                row[key] = value
        merged.append(row)
    for old_row in old_rows:
        if not isinstance(old_row, dict):
            continue
        if old_row.get("id") is not None and str(old_row["id"]) in used_ids:
            continue
        if _sync_form_row_has_value(old_row):
            merged.append(old_row)
    return merged


def _sync_merge_matrix_columns(old_columns: list, fresh_columns: list, *, allow_column_management: bool) -> list[dict]:
    """Spalten in der Reihenfolge der Vorlage, Zellwerte aus dem Protokoll. Im Protokoll
    erzeugte Spalten (gen-*, Spaltenverwaltung) und Spalten mit Werten bleiben erhalten."""
    old_by_id = {
        str(column["id"]): column for column in old_columns if isinstance(column, dict) and column.get("id") is not None
    }
    merged: list[dict] = []
    used_ids: set[str] = set()
    for fresh_column in fresh_columns:
        column_id = str(fresh_column["id"]) if fresh_column.get("id") is not None else None
        old_column = old_by_id.get(column_id) if column_id is not None else None
        if old_column is None:
            merged.append(fresh_column)
            continue
        used_ids.add(column_id)
        old_cells = old_column.get("row_values") if isinstance(old_column.get("row_values"), dict) else {}
        fresh_cells = fresh_column.get("row_values") if isinstance(fresh_column.get("row_values"), dict) else {}
        merged.append({
            **old_column,
            "title": fresh_column.get("title"),
            "title_placeholder": fresh_column.get("title_placeholder"),
            "event_tag_filter": fresh_column.get("event_tag_filter"),
            "sort_index": fresh_column.get("sort_index"),
            # Neue Vorlagen-Zeilen bekommen ihre Vorbelegung, erfasste Werte haben Vorrang.
            "row_values": {**fresh_cells, **old_cells},
        })
    for old_column in old_columns:
        if not isinstance(old_column, dict):
            continue
        column_id = str(old_column.get("id") or "")
        if column_id and column_id in used_ids:
            continue
        if column_id.startswith("gen-") or allow_column_management or _sync_matrix_column_has_values(old_column):
            merged.append(old_column)
    return merged


def _sync_merge_block_config(old: dict, fresh: dict, element_type_code: str | None) -> dict:
    """Neue Block-Konfiguration aus der Vorlage (`fresh`), ergänzt um die im Protokoll
    erfassten Daten des bestehenden Blocks (`old`)."""
    merged = dict(fresh)
    for key in _SYNC_USER_CONFIG_KEYS:
        if key in old:
            merged[key] = old[key]
    if element_type_code == "form":
        # Personen-Block (1.17, P4): Momentaufnahme nur behalten, wenn der Block die Art nicht wechselt
        # (sonst blieben Kontaktdaten unter einem Block, den die Klassifizierung nicht mehr erkennt)
        same_kind = (old.get("people_block") is True) == (fresh.get("people_block") is True)
        if same_kind and old.get("linked_list_id") == fresh.get("linked_list_id") and "list_snapshot" in old:
            merged["list_snapshot"] = old["list_snapshot"]
        merged["rows"] = _sync_merge_form_rows(old.get("rows") or [], fresh.get("rows") or [])
    elif element_type_code == "matrix":
        merged["columns"] = _sync_merge_matrix_columns(
            old.get("columns") or [],
            fresh.get("columns") or [],
            allow_column_management=bool(fresh.get("allow_column_management")),
        )
    return merged


class ProtocolService:
    def __init__(self, repository: ProtocolRepository | None = None) -> None:
        self.repository = repository or ProtocolRepository()
        self.access_service = AccessService()

    def list_protocols(
        self,
        db: Session,
        *,
        tenant_id: int,
        query: str | None = None,
        status: str | None = None,
        visible=None,
        skip: int = 0,
        limit: int = 100,
    ):
        """``visible``: SQL-Bedingung aus AccessService.protocol_read_scope (None = alle des Mandanten)."""
        return self.repository.list(db, tenant_id=tenant_id, query=query, status=status, visible=visible, skip=skip, limit=limit)

    def get_protocol(self, db: Session, protocol_id: int):
        return self.repository.get(db, protocol_id)

    def get_protocol_or_404_not_frozen(self, db: Session, protocol_id: int | None):
        """Shared guard for every write path that touches a protocol's content (element
        blocks, config snapshots, text blocks, tracked-change accepts, todos, ...): 404s if
        the protocol is missing, 409s if it's already abgeschlossen (permanently frozen -
        the only routes allowed to still touch it past this point are the status-revert
        endpoint and internal service code, both of which call the repository directly
        instead of going through this guard)."""
        protocol = self.get_protocol(db, protocol_id) if protocol_id else None
        if protocol is None:
            raise HTTPException(status_code=404, detail="Protocol not found")
        if protocol.status == "abgeschlossen":
            raise HTTPException(status_code=409, detail="Protocol is already abgeschlossen")
        return protocol

    def _attendance_type_id(self, db: Session) -> int | None:
        return db.scalar(select(ElementType.id).where(ElementType.code == "attendance"))

    def get_next_session_attendance(self, db: Session, tenant_id: int) -> NextSessionRead:
        protocols = self.repository.upcoming_open(db, tenant_id=tenant_id)
        return self._session_attendance(db, protocols[0]) if protocols else NextSessionRead()

    def get_upcoming_sessions_attendance(
        self, db: Session, tenant_id: int, *, protocol_ids: list[int] | None = None,
    ) -> list[NextSessionRead]:
        return [
            self._session_attendance(db, protocol)
            for protocol in self.repository.upcoming_open(db, tenant_id=tenant_id, protocol_ids=protocol_ids)
        ]

    def _session_attendance(self, db: Session, protocol: Protocol) -> NextSessionRead:
        self.refresh_membership_blocks(db, protocol.id)
        attendance_type_id = self._attendance_type_id(db)
        block = None
        if attendance_type_id is not None:
            block = db.scalar(
                select(ProtocolElementBlock)
                .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
                .where(
                    ProtocolElement.protocol_id == protocol.id,
                    ProtocolElementBlock.element_type_id == attendance_type_id,
                )
                .order_by(ProtocolElement.sort_index.asc(), ProtocolElementBlock.sort_index.asc())
                .limit(1)
            )

        entries: list[NextSessionAttendanceEntry] = []
        if block is not None:
            for entry in (block.configuration_snapshot_json or {}).get("attendance_entries", []):
                if entry.get("participant_id") is None:
                    continue
                participant_public_id = public_id_service.resolve_public_id(db, Participant, entry["participant_id"])
                if participant_public_id is None:
                    continue
                entries.append(
                    NextSessionAttendanceEntry(
                        participant_id=participant_public_id,
                        participant_name=entry.get("participant_name") or "",
                        status=entry.get("status") or "absent",
                    )
                )
            entries.sort(key=lambda e: e.participant_name.lower())

        attendance_block_public_id = public_id_service.resolve_public_id(db, ProtocolElementBlock, block.id) if block else None
        return NextSessionRead(protocol=protocol, attendance_block_id=attendance_block_public_id, entries=entries)

    def set_attendance_excused(
        self, db: Session, protocol_id: int, participant_id: int, excused: bool, *,
        clear_pending_fine: bool = True, removed_fine_ids: list[int] | None = None, commit: bool = True,
        actor_id: int | None = None,
    ) -> bool:
        """Toggles a participant between excused and unentschuldigt (absent) in every attendance
        block of this protocol. Marking someone excused also clears any pending fine for them
        there - mirrors the protocol editor's attendance behavior (excused never carries a fine).
        Toggling back to unentschuldigt does not recreate a fine; that still requires the
        protocol editor's attendance block, which knows the configured fine amounts.

        clear_pending_fine=False lässt die Busse stehen: Bussen löschen ist fines.manage plus
        Modul «finance» (wie DELETE /fines/{id}), das entscheidet die Route. removed_fine_ids
        nimmt die IDs entfernter Bussen auf (Audit in der Route). commit=False: die Route schreibt
        das Audit in derselben Transaktion und committet selbst (keine gelöschte Busse ohne Audit)."""
        attendance_type_id = self._attendance_type_id(db)
        if attendance_type_id is None:
            return False
        blocks = list(
            db.scalars(
                select(ProtocolElementBlock)
                .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
                .where(
                    ProtocolElement.protocol_id == protocol_id,
                    ProtocolElementBlock.element_type_id == attendance_type_id,
                )
            )
        )
        target_status = "excused" if excused else "absent"
        found = False
        for block in blocks:
            config = block.configuration_snapshot_json or {}
            changed = False
            new_entries = []
            for entry in config.get("attendance_entries", []):
                if entry.get("participant_id") == participant_id:
                    # Build a fresh dict rather than mutating in place: SQLAlchemy compares the
                    # new JSONB value against the old one to decide whether to emit an UPDATE,
                    # and an in-place mutation would make both sides look identical, so the
                    # change would silently be dropped.
                    new_entries.append({**entry, "status": target_status})
                    changed = True
                    found = True
                else:
                    new_entries.append(entry)
            if changed:
                block.configuration_snapshot_json = {**config, "attendance_entries": new_entries}
                db.add(block)
        if not found:
            return False
        # Seit 1.16 auch in die Zeile des Termins: Rückmeldung «abgemeldet durch die Leitung» + Status
        from app.services import event_attendance_service

        protocol = self.repository.get(db, protocol_id)
        if protocol is not None:
            event_attendance_service.record_excused_by_leader(db, protocol, participant_id, excused, actor_id=actor_id)

        if excused and clear_pending_fine:
            # Alle offenen Bussen der Person (je fine_type eine: «late» und «absent» können
            # gleichzeitig offen sein), nicht nur die erste.
            # Zeilensperre wie FinesRepository.delete_fine: wird eine Busse gerade kassiert, wartet
            # die Abfrage und prüft den Status danach neu - sonst würde die inzwischen kassierte
            # Busse gelöscht und ihre Buchung bliebe ohne Busse im Konto.
            pending_fines = db.scalars(
                select(AttendanceFine)
                .where(
                    AttendanceFine.protocol_id == protocol_id,
                    AttendanceFine.participant_id == participant_id,
                    AttendanceFine.status == "pending",
                )
                .with_for_update()
            ).all()
            for pending_fine in pending_fines:
                if removed_fine_ids is not None:
                    removed_fine_ids.append(pending_fine.id)
                db.delete(pending_fine)
        if commit:
            db.commit()
        else:
            db.flush()
        return True

    def _cycle_bounds(self, protocol_date: date, *, reset_month: int, reset_day: int) -> tuple[date, date]:
        # Uses reset_boundary() instead of a raw date(...) call so an invalid
        # (reset_month, reset_day) combination (e.g. Feb 30, schema-valid since
        # reset_month/reset_day are validated independently) gets clamped to the last
        # valid day of that month instead of raising ValueError and blocking every
        # protocol-numbering call for the whole template (audit D1, 2026-08-16). Mirrors
        # cycle_utils.get_cycle_year(), which already had this clamp.
        cutoff_this_year = reset_boundary(protocol_date.year, reset_month, reset_day)
        if protocol_date <= cutoff_this_year:
            cycle_end = cutoff_this_year
            previous_cutoff = reset_boundary(protocol_date.year - 1, reset_month, reset_day)
            cycle_start = previous_cutoff + timedelta(days=1)
        else:
            cycle_start = cutoff_this_year + timedelta(days=1)
            cycle_end = reset_boundary(protocol_date.year + 1, reset_month, reset_day)
        return cycle_start, cycle_end

    def _sequence_counts(
        self,
        db: Session,
        *,
        tenant_id: int,
        template_id: int,
        protocol_date: date,
        reset_month: int,
        reset_day: int,
        exclude_protocol_id: int | None = None,
        cycle_config_override: tuple[int | None] | None = None,
    ) -> dict[str, int]:
        """Counts are rank-based, not creation-order-based: a protocol's number reflects how
        many protocols in its scope already have a protocol_date on or before its own date, so
        the number always matches chronological order within the scope regardless of the order
        protocols were created/imported in. exclude_protocol_id lets a protocol that already
        exists recompute its own rank (see _renumber_later_siblings) without counting itself.

        n/n_year/n_month zählen pro Vorlage. n_cycle zählt über alle Vorlagen, die derselben
        CycleConfig zugeordnet sind (ein Zyklus ist eine gemeinsame Folge, z. B. zählen Hock
        und Arbeitsweekend im selben Scharjahr durch); eine Vorlage ohne Zyklus behält ein
        n_cycle pro Vorlage (Kalenderjahr).

        ``cycle_config_override`` (nur Vorschau im Vorlagen-Dialog): ``(id,)`` rechnet mit diesem
        statt dem gespeicherten Zyklus der Vorlage, ``(None,)`` ohne Zyklus."""
        cycle_start, cycle_end = self._cycle_bounds(protocol_date, reset_month=reset_month, reset_day=reset_day)
        base_filters = [Protocol.tenant_id == tenant_id, Protocol.template_id == template_id]
        if exclude_protocol_id is not None:
            base_filters.append(Protocol.id != exclude_protocol_id)
        if cycle_config_override is not None:
            cycle_config_id = cycle_config_override[0]
        else:
            template = db.get(Template, template_id)
            cycle_config_id = template.cycle_config_id if template is not None else None
        # Single query with conditional aggregation for per-template counts.
        row = db.execute(
            select(
                func.count(Protocol.id).filter(Protocol.protocol_date <= protocol_date).label("overall"),
                func.count(Protocol.id).filter(
                    func.extract("year", Protocol.protocol_date) == protocol_date.year,
                    Protocol.protocol_date <= protocol_date,
                ).label("yearly"),
                func.count(Protocol.id).filter(
                    func.extract("year", Protocol.protocol_date) == protocol_date.year,
                    func.extract("month", Protocol.protocol_date) == protocol_date.month,
                    Protocol.protocol_date <= protocol_date,
                ).label("monthly"),
                func.count(Protocol.id).filter(
                    Protocol.protocol_date >= cycle_start,
                    Protocol.protocol_date <= protocol_date,
                ).label("cycle"),
            ).where(*base_filters)
        ).one()
        # Cross-template cycle count: all protocols for this tenant within cycle bounds.
        cycle_all_filters = [
            Protocol.tenant_id == tenant_id,
            Protocol.protocol_date >= cycle_start,
            Protocol.protocol_date <= protocol_date,
        ]
        if exclude_protocol_id is not None:
            cycle_all_filters.append(Protocol.id != exclude_protocol_id)
        cycle_all = db.scalar(select(func.count(Protocol.id)).where(*cycle_all_filters)) or 0
        cycle_count = row.cycle
        if cycle_config_id is not None:
            cycle_count = (
                db.scalar(
                    select(func.count(Protocol.id))
                    .join(Template, Template.id == Protocol.template_id)
                    # die Vorlage selbst zählt immer mit (bei der Vorschau mit ungespeichertem
                    # Zyklus gehört sie in der DB noch nicht dazu; sonst ist es dieselbe Menge)
                    .where(*cycle_all_filters, or_(Template.cycle_config_id == cycle_config_id, Protocol.template_id == template_id))
                )
                or 0
            )
        return {
            "n": row.overall + 1,
            "n_year": row.yearly + 1,
            "n_month": row.monthly + 1,
            "n_cycle": cycle_count + 1,
            "n_cycle_all": cycle_all + 1,
            "cycle_year_start": cycle_start.year,
            "cycle_year_end": cycle_end.year,
        }

    def _add_virtual_dates(
        self,
        counts: dict[str, int],
        *,
        extra_dates: list[date],
        target_date: date,
        reset_month: int,
        reset_day: int,
        same_template: bool = True,
        same_cycle: bool = True,
    ) -> dict[str, int]:
        """Adds protocols that don't exist in the DB yet (or, for preview_title, may never
        exist as a Protocol row at all - see the word-import queue's still-open sibling
        documents) into rank counts already computed from real DB rows. Every extra_date must
        be <= target_date (it's being added because it ranks before/with target_date, same
        convention _sequence_counts uses for real rows) - later dates are ignored defensively.
        Cycle bounds are derived from target_date, not extra_date: the question is always
        "does this extra date fall into target_date's cycle", never the reverse.
        same_template/same_cycle: gehört das virtuelle Protokoll zu einer anderen Vorlage,
        zählt es nicht in n/n_year/n_month, und in n_cycle nur bei gleichem Zyklus (siehe
        _sequence_counts)."""
        cycle_start, cycle_end = self._cycle_bounds(target_date, reset_month=reset_month, reset_day=reset_day)
        for extra_date in extra_dates:
            if extra_date > target_date:
                continue
            if same_template:
                counts["n"] += 1
                if extra_date.year == target_date.year:
                    counts["n_year"] += 1
                    if extra_date.month == target_date.month:
                        counts["n_month"] += 1
            if cycle_start <= extra_date <= cycle_end:
                if same_cycle:
                    counts["n_cycle"] += 1
                counts["n_cycle_all"] += 1
        return counts

    def _pattern_uses_token(self, pattern: str | None, token: str) -> bool:
        """True if `pattern` references `{token}` or the equivalent `[token]` bracket form
        (both are accepted, see _format_pattern's square_bracket_tokens normalization)."""
        if not pattern:
            return False
        return f"{{{token}}}" in pattern or f"[{token}]" in pattern

    def _renumber_later_siblings(
        self,
        db: Session,
        *,
        tenant_id: int,
        template: Template,
        protocol_date: date,
        reset_month: int,
        reset_day: int,
    ) -> None:
        """Makes room for a protocol about to be auto-numbered at protocol_date (called before
        that protocol is inserted) by shifting every later-dated, still-open ("geplant" etc.,
        not abgeschlossen) sibling up by one rank, so numbers keep matching chronological order
        (see _sequence_counts) however out-of-order protocols get imported. abgeschlossen
        protocols are frozen and are deliberately left untouched even if that leaves a gap or a
        collision with a still-open sibling's freshly computed number - a manual edge case, not
        something to silently paper over by renumbering finalized ones.

        Considers two groups of siblings:
        - same-template siblings, whose n/n_year/n_month/n_cycle/n_cycle_all can all shift;
        - cross-template siblings (audit D2, 2026-08-16): {n_cycle_all} is deliberately a
          tenant-wide count (_sequence_counts's cycle_all query has no template_id filter), so
          inserting an earlier-dated protocol into THIS template can also shift the n_cycle_all
          rank of a later-dated, still-open protocol that belongs to a DIFFERENT template - but
          only if that other template's own pattern actually uses {n_cycle_all}, oder {n_cycle}
          wenn sie demselben Zyklus zugeordnet ist (n/n_year/n_month sind pro Vorlage und werden
          von einem Einschub anderswo nicht berührt). Cross-
          template siblings are recomputed against `reset_month`/`reset_day` - i.e. the inserted
          protocol's own cycle config - since {n_cycle_all} only makes sense as a single shared
          counter when every template using it shares the same cycle boundary.
        """
        if not template.protocol_number_pattern and not template.title_pattern:
            return
        same_template_siblings = list(
            db.execute(
                select(Protocol).where(
                    Protocol.tenant_id == tenant_id,
                    Protocol.template_id == template.id,
                    Protocol.protocol_date > protocol_date,
                    Protocol.status != "abgeschlossen",
                )
            ).scalars()
        )
        pairs: list[tuple[Protocol, Template]] = [(sibling, template) for sibling in same_template_siblings]

        cross_template_rows = db.execute(
            select(Protocol, Template)
            .join(Template, Template.id == Protocol.template_id)
            .where(
                Protocol.tenant_id == tenant_id,
                Protocol.template_id != template.id,
                Protocol.protocol_date > protocol_date,
                Protocol.status != "abgeschlossen",
            )
        ).all()
        for sibling, sibling_template in cross_template_rows:
            shift_tokens = ["n_cycle_all"]
            # n_cycle ist eine gemeinsame Folge aller Vorlagen desselben Zyklus (siehe
            # _sequence_counts) - ein Einschub hier verschiebt also auch deren n_cycle.
            if template.cycle_config_id is not None and sibling_template.cycle_config_id == template.cycle_config_id:
                shift_tokens.append("n_cycle")
            if any(
                self._pattern_uses_token(sibling_template.protocol_number_pattern, token)
                or self._pattern_uses_token(sibling_template.title_pattern, token)
                for token in shift_tokens
            ):
                pairs.append((sibling, sibling_template))

        if not pairs:
            return
        # Processed latest-first: the latest sibling's new slot never collides with anything
        # (nothing ranks after it), which frees the slot the next-latest sibling needs, and so
        # on down the chain - processing earliest-first would instead have each sibling try to
        # move into a slot its later neighbor is still occupying and get skipped as a "collision".
        pairs.sort(key=lambda pair: (pair[0].protocol_date, pair[0].id), reverse=True)

        for sibling, sibling_template in pairs:
            counts = self._sequence_counts(
                db,
                tenant_id=tenant_id,
                template_id=sibling.template_id,
                protocol_date=sibling.protocol_date,
                reset_month=reset_month,
                reset_day=reset_day,
                exclude_protocol_id=sibling.id,
            )
            # The protocol_date protocol isn't in the DB yet, so _sequence_counts can't see it -
            # it always ranks before this sibling (protocol_date is strictly earlier), so it
            # must be added into whichever of the sibling's scopes it actually falls into.
            counts = self._add_virtual_dates(
                counts,
                extra_dates=[protocol_date],
                target_date=sibling.protocol_date,
                reset_month=reset_month,
                reset_day=reset_day,
                same_template=sibling_template.id == template.id,
                same_cycle=sibling_template.id == template.id
                or (template.cycle_config_id is not None and sibling_template.cycle_config_id == template.cycle_config_id),
            )
            # number_blocked tracks whether the number's own collision check (below) refused
            # to apply the new rank - if so, the title must NOT be re-rendered with that same
            # (unapplied) rank either, or protocol_number and title would show two different
            # countings for the same protocol (audit D3, 2026-08-16). Only ever set when a
            # collision was actually found; a template with no protocol_number_pattern at all
            # never blocks its title.
            number_blocked = False
            if sibling_template.protocol_number_pattern:
                candidate = self._format_pattern(
                    sibling_template.protocol_number_pattern, counts=counts, protocol_date=sibling.protocol_date,
                    template_name=sibling_template.name,
                )
                if candidate and candidate != sibling.protocol_number:
                    collision = db.scalar(
                        select(Protocol.id).where(
                            Protocol.tenant_id == tenant_id, Protocol.protocol_number == candidate, Protocol.id != sibling.id
                        )
                    )
                    if collision:
                        number_blocked = True
                    else:
                        sibling.protocol_number = candidate
            if sibling_template.title_pattern and not number_blocked:
                candidate_title = self._format_pattern(
                    sibling_template.title_pattern, counts=counts, protocol_date=sibling.protocol_date,
                    template_name=sibling_template.name,
                )
                if candidate_title:
                    sibling.title = candidate_title
            # Flushed per-sibling (not once after the loop) so each subsequent collision check
            # sees this update rather than the stale pre-cascade protocol_number/title - without
            # this, autoflush=False sessions (like the test fixture) can spuriously "collide"
            # with a sibling whose number was already reassigned earlier in this same loop.
            db.flush()

    def _format_pattern(
        self, pattern: str | None, *, counts: dict[str, int], protocol_date: date, template_name: str | None = None
    ) -> str | None:
        """Setzt die Platzhalter ein, in eckigen oder geschweiften Klammern und ohne Rücksicht auf
        Gross-/Kleinschreibung (``{date:dd.mm.yyyy}`` = ``[DATE:DD.MM.YYYY]``). {vorlage} ist der
        aktuelle Vorlagenname (erst hier eingesetzt, folgt also Umbenennungen)."""
        if not pattern:
            return None
        values = {
            "n": str(counts["n"]),
            "n_year": str(counts["n_year"]),
            "n_month": str(counts["n_month"]),
            "n_cycle": str(counts["n_cycle"]),
            "n_cycle_all": str(counts["n_cycle_all"]),
            "date": protocol_date.strftime("%d.%m.%Y"),
            "dd.mm.yyyy": protocol_date.strftime("%d.%m.%Y"),
            "dd.mm.yy": protocol_date.strftime("%d.%m.%y"),
            "date:DD.MM.YYYY": protocol_date.strftime("%d.%m.%Y"),
            "date:DD.MM.YY": protocol_date.strftime("%d.%m.%y"),
            "date:YYYY-MM-DD": protocol_date.strftime("%Y-%m-%d"),
            "date:DD.MM": protocol_date.strftime("%d.%m"),
            "yyyy": protocol_date.strftime("%Y"),
            "yy": protocol_date.strftime("%y"),
            "mm": protocol_date.strftime("%m"),
            "m": str(protocol_date.month),
            "dd": protocol_date.strftime("%d"),
            "d": str(protocol_date.day),
            "cycle_yyyy_start": str(counts["cycle_year_start"]),
            "cycle_yyyy_end": str(counts["cycle_year_end"]),
            "vorlage": template_name or "",
        }

        def replace(match: re.Match[str]) -> str:
            # Ein Durchgang: eingesetzte Werte (z. B. ein Vorlagenname «{n}») werden nicht erneut
            # aufgelöst; Unbekanntes bleibt wörtlich stehen (gespeicherte Altwerte)
            token = canonical_placeholder(match.group(1) if match.group(1) is not None else match.group(2))
            return values[token] if token is not None else match.group(0)

        return TOKEN_RE.sub(replace, pattern)

    def _pick_available_number(self, db: Session, *, tenant_id: int, template: Template,
                               counts: dict[str, int], protocol_date: date) -> str | None:
        has_counter = any(self._pattern_uses_token(template.protocol_number_pattern, token)
                          for token in ("n", "n_year", "n_month", "n_cycle", "n_cycle_all"))
        for bump in range(100 if has_counter else 1):
            bumped = {**counts, **{key: counts[key] + bump
                       for key in ("n", "n_year", "n_month", "n_cycle", "n_cycle_all")}}
            candidate = self._format_pattern(template.protocol_number_pattern, counts=bumped, protocol_date=protocol_date,
                                             template_name=template.name)
            if not candidate:
                break
            if not db.scalar(select(Protocol.id).where(
                Protocol.tenant_id == tenant_id, Protocol.protocol_number == candidate
            )):
                return candidate
        return None

    def create_suggestion(self, db: Session, *, tenant_id: int, template: Template, today: date,
                          can_read_event, visible=None) -> dict[str, date | None]:
        """Datumsvorschlag für ein neues Protokoll (1.17, Dialog «Neues Protokoll»), nur lesend.

        Vorschlag ist die «nächste Sitzung» der Vorlage (``template.next_event_id``, gesetzt vom Block
        «Nächste Sitzung»), wenn der Termin zum Mandanten gehört, sichtbar und nicht abgesagt ist,
        nicht vor heute liegt und es dafür noch kein Protokoll dieser Vorlage gibt (am Termin oder am
        selben Datum). ``can_read_event``: Sichtbarkeit des Termins für das Konto (K6); ``visible``:
        Lese-Bedingung für Protokolle (Herkunftsdatum nur aus lesbaren Protokollen)."""
        empty: dict[str, date | None] = {"next_session_date": None, "source_protocol_date": None}
        if template.next_event_id is None:
            return empty
        event = db.get(Event, template.next_event_id)
        if (
            event is None or event.tenant_id != tenant_id or event.is_cancelled
            or event.event_date is None or event.event_date < today or not can_read_event(event)
        ):
            return empty
        taken = db.scalar(
            select(Protocol.id)
            .where(
                Protocol.tenant_id == tenant_id,
                Protocol.template_id == template.id,
                or_(Protocol.event_id == event.id, Protocol.protocol_date == event.event_date),
            )
            .limit(1)
        )
        # Bewusst ohne Lese-Scope: ein Datum, an dem es schon ein Protokoll gibt, wird nie
        # vorgeschlagen (das Erstellen liefe sonst in den Doppel-Fall)
        if taken is not None:
            return empty
        # Der Block «Nächste Sitzung» setzt den Zeiger nur aus dem jüngsten Protokoll der Vorlage
        source = db.scalar(
            select(func.max(Protocol.protocol_date)).where(
                Protocol.tenant_id == tenant_id,
                Protocol.template_id == template.id,
                Protocol.protocol_date < event.event_date,
                *([] if visible is None else [visible]),
            )
        )
        return {"next_session_date": event.event_date, "source_protocol_date": source}

    def preview_names(self, db: Session, *, tenant_id: int, template: Template,
                      protocol_date: date) -> dict[str, str | None]:
        """Dieselbe Nummernwahl wie beim Erstellen, ohne bleibende Änderungen.

        Rückdatierte Protokolle verschieben offene Geschwister. Diese Verschiebung
        wird in einem stets zurückgerollten Savepoint simuliert, damit auch dort
        die Vorschau die tatsächliche freie Nummer zeigt.
        """
        from app.models import CycleConfig
        cfg = db.get(CycleConfig, template.cycle_config_id) if template.cycle_config_id else None
        reset_month, reset_day = (cfg.reset_month, cfg.reset_day) if cfg else (12, 31)
        counts = self._sequence_counts(db, tenant_id=tenant_id, template_id=template.id,
                                      protocol_date=protocol_date, reset_month=reset_month, reset_day=reset_day)
        savepoint = db.begin_nested()
        try:
            self._renumber_later_siblings(db, tenant_id=tenant_id, template=template,
                                         protocol_date=protocol_date, reset_month=reset_month, reset_day=reset_day)
            return {
                "protocol_number": self._pick_available_number(db, tenant_id=tenant_id, template=template,
                                                               counts=counts, protocol_date=protocol_date),
                "title": self._format_pattern(template.title_pattern, counts=counts, protocol_date=protocol_date,
                                              template_name=template.name),
            }
        finally:
            savepoint.rollback()

    def preview_title(
        self,
        db: Session,
        *,
        tenant_id: int,
        template_id: int,
        protocol_date: date,
        fallback: str | None = None,
        extra_dates: list[date] | None = None,
    ) -> str:
        """Renders Template.title_pattern for a date that doesn't have a Protocol yet - used by
        the Word-Import queue to show a template-scheme name for a not-yet-committed document.
        Read-only preview: counts reflect protocols that exist right now plus extra_dates (the
        word-import queue passes the protocol_date of every other still-open, not-yet-committed
        document for the same template here - without it, several documents queued together in
        one batch would all preview with the identical number, since none of them are real
        Protocol rows _sequence_counts can see yet). The final title generated by
        create_from_template() may still differ slightly if queue items get committed in a
        different order than previewed, or a still-open sibling gets edited/deleted meanwhile."""
        template = db.get(Template, template_id)
        if template is None:
            return fallback or protocol_date.strftime("%d.%m.%Y")
        from app.models import CycleConfig

        cycle_cfg = db.get(CycleConfig, template.cycle_config_id) if template.cycle_config_id else None
        reset_month = cycle_cfg.reset_month if cycle_cfg else 12
        reset_day = cycle_cfg.reset_day if cycle_cfg else 31
        counts = self._sequence_counts(
            db,
            tenant_id=tenant_id,
            template_id=template_id,
            protocol_date=protocol_date,
            reset_month=reset_month,
            reset_day=reset_day,
        )
        if extra_dates:
            counts = self._add_virtual_dates(
                counts, extra_dates=extra_dates, target_date=protocol_date, reset_month=reset_month, reset_day=reset_day
            )
        rendered = self._format_pattern(template.title_pattern, counts=counts, protocol_date=protocol_date,
                                        template_name=template.name)
        return rendered or fallback or protocol_date.strftime("%d.%m.%Y")

    def preview_patterns(
        self,
        db: Session,
        *,
        tenant_id: int,
        template: Template | None,
        template_name: str | None,
        patterns: dict[str, str | None],
        protocol_date: date,
        cycle_config_id: int | None = None,
    ) -> dict[str, str | None]:
        """Rein lesende Vorschau für den Vorlagen-Dialog: was ergeben diese (noch ungespeicherten)
        Muster für ein Protokoll am ``protocol_date``? Die Zähler kommen aus den bestehenden
        Protokollen der Vorlage (ohne Vorlage, also bei einer neuen, zählt alles ab 1; n_cycle zählt
        dann über die Vorlagen des Zyklus). ``cycle_config_id`` ist der im Dialog gewählte Zyklus
        (bereits mandantengeprüft, None = kein Zyklus = Kalenderjahr). Nichts wird geschrieben, es
        gibt keine Sperre, keinen Savepoint und keine Kollisionsprüfung der Nummer.

        ``patterns``: Schlüssel -> Muster; die Antwort hat dieselben Schlüssel (None bei leerem Muster)."""
        from app.models import CycleConfig

        cfg = db.get(CycleConfig, cycle_config_id) if cycle_config_id else None
        if cfg is not None and cfg.tenant_id != tenant_id:
            cfg = None
        reset_month, reset_day = (cfg.reset_month, cfg.reset_day) if cfg else (12, 31)
        counts = self._sequence_counts(
            db, tenant_id=tenant_id, template_id=template.id if template is not None else 0,
            protocol_date=protocol_date, reset_month=reset_month, reset_day=reset_day,
            cycle_config_override=(cfg.id if cfg is not None else None,),
        )
        return {
            key: self._format_pattern(pattern, counts=counts, protocol_date=protocol_date, template_name=template_name)
            for key, pattern in patterns.items()
        }

    def _template_element_responsible_label(self, db: Session, configuration_json: dict | None, tenant_id: int | None) -> str:
        """Verantwortliche aus der Vorlage; mit einer Tabellenzeile verknüpfte Zuweisungen lesen den
        aktuellen Wert der Zeile (wie resolve_display_section_title im Protokoll)."""
        responsibility = (configuration_json or {}).get("responsibility")
        if not isinstance(responsibility, dict):
            return ""
        assignments = responsibility.get("assignments")
        if not isinstance(assignments, list):
            return ""
        return resolve_responsible_label(
            db, assignments, str(responsibility.get("name_display_mode") or "display_name"), live=True, tenant_id=tenant_id
        )

    def _payload_key(
        self,
        *,
        source_sort_index: int,
        repeat_source_type: str | None = None,
        repeat_source_id: int | None = None,
    ) -> tuple[int, str, int | None]:
        return (int(source_sort_index), repeat_source_type or "", int(repeat_source_id) if repeat_source_id is not None else None)

    def _render_context_text(self, value: str | None, context: dict | None) -> str | None:
        if value is None or not context:
            return value
        context_tokens = context.get("tokens", {}) if isinstance(context, dict) else {}
        if not context_tokens:
            return value
        rendered = value
        for token, replacement in context_tokens.items():
            rendered = rendered.replace(token, replacement)
        return rendered

    def _with_cycle_tokens(self, context: dict[str, object] | None, cycle_tokens: dict[str, str]) -> dict[str, object] | None:
        if not cycle_tokens:
            return context
        merged = dict(context) if context else {}
        merged["tokens"] = {**cycle_tokens, **(merged.get("tokens") or {})}
        return merged

    def _coerce_optional_int(self, value) -> int | None:
        if value in (None, ""):
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    def _coerce_int_list(self, values) -> list[int]:
        if not isinstance(values, list):
            return []
        result: list[int] = []
        for value in values:
            parsed = self._coerce_optional_int(value)
            if parsed is not None:
                result.append(parsed)
        return result

    def _recently_listed_event_ids(
        self,
        db: Session,
        *,
        tenant_id: int,
        template_id: int,
        template_element_id: int | None,
        protocol_date: date,
        current_protocol_id: int,
        lookback_protocols: int = 3,
    ) -> set[int]:
        if template_element_id is None or lookback_protocols <= 0:
            return set()
        recent_protocol_ids = list(
            db.scalars(
                select(Protocol.id)
                .where(
                    Protocol.tenant_id == tenant_id,
                    Protocol.template_id == template_id,
                    Protocol.id != current_protocol_id,
                    or_(
                        Protocol.protocol_date < protocol_date,
                        (Protocol.protocol_date == protocol_date) & (Protocol.id < current_protocol_id),
                    ),
                )
                .order_by(Protocol.protocol_date.desc(), Protocol.id.desc())
                .limit(lookback_protocols)
            )
        )
        if not recent_protocol_ids:
            return set()
        listed_ids: set[int] = set()
        rows = db.execute(
            select(ProtocolElementBlock.configuration_snapshot_json)
            .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
            .where(
                ProtocolElement.protocol_id.in_(recent_protocol_ids),
                ProtocolElement.template_element_id == template_element_id,
            )
        ).scalars()
        for config in rows:
            if not isinstance(config, dict):
                continue
            if str(config.get("repeat_source_type") or "") != "event":
                continue
            source_id = config.get("repeat_source_id")
            if source_id is None:
                continue
            try:
                listed_ids.add(int(source_id))
            except (TypeError, ValueError):
                continue
        return listed_ids

    def _latest_previous_protocol_id(
        self,
        db: Session,
        *,
        tenant_id: int,
        template_id: int,
        protocol_date: date,
        current_protocol_id: int,
    ) -> int | None:
        return db.scalar(
            select(Protocol.id)
            .where(
                Protocol.tenant_id == tenant_id,
                Protocol.template_id == template_id,
                Protocol.id != current_protocol_id,
                or_(
                    Protocol.protocol_date < protocol_date,
                    (Protocol.protocol_date == protocol_date) & (Protocol.id < current_protocol_id),
                ),
            )
            .order_by(Protocol.protocol_date.desc(), Protocol.id.desc())
            .limit(1)
        )

    def _entry_exit_entries(
        self,
        db: Session,
        *,
        tenant_id: int,
        template_id: int,
        protocol_date: date,
        current_protocol_id: int,
        block_config: dict,
    ) -> list[dict[str, object]]:
        """Participant joins/leaves (joined_at/left_at) since this block's prior use in an
        earlier protocol of the same template, up to and including this protocol's date - so
        consecutive protocols each report a disjoint date window and never repeat an entry.

        On the block's very first use (no earlier protocol of this template carried it), the
        lower bound is either open (report all history) or a configured cutoff date, per
        `entry_exit_first_use_mode`/`entry_exit_first_use_date` set on the template block.
        """
        latest_protocol_id = self._latest_previous_protocol_id(
            db,
            tenant_id=tenant_id,
            template_id=template_id,
            protocol_date=protocol_date,
            current_protocol_id=current_protocol_id,
        )
        since_date: date | None = None
        if latest_protocol_id is not None:
            since_date = db.scalar(select(Protocol.protocol_date).where(Protocol.id == latest_protocol_id))
        elif str(block_config.get("entry_exit_first_use_mode") or "all") == "since_date":
            raw_since_date = block_config.get("entry_exit_first_use_date")
            if raw_since_date:
                since_date = date.fromisoformat(str(raw_since_date))

        participants = list(
            db.execute(
                select(Participant)
                .join(TemplateParticipant, TemplateParticipant.participant_id == Participant.id)
                .where(
                    TemplateParticipant.template_id == template_id,
                    TemplateParticipant.exclude_from_attendance.is_(False),
                )
            ).scalars()
        )

        def in_window(change_date: date | None) -> bool:
            if change_date is None or change_date > protocol_date:
                return False
            return since_date is None or change_date > since_date

        entries: list[dict[str, object]] = []
        for participant in participants:
            if in_window(participant.joined_at):
                entries.append(
                    {
                        "participant_id": participant.id,
                        "participant_name": participant.display_name,
                        "type": "join",
                        "date": participant.joined_at.isoformat(),
                        "hidden": False,
                    }
                )
            if in_window(participant.left_at):
                entries.append(
                    {
                        "participant_id": participant.id,
                        "participant_name": participant.display_name,
                        "type": "leave",
                        "date": participant.left_at.isoformat(),
                        "hidden": False,
                    }
                )
        entries.sort(key=lambda entry: (str(entry["date"]), str(entry["type"]), str(entry["participant_name"])))
        return entries

    def refresh_membership_blocks(self, db: Session, protocol_id: int, *, commit: bool = True, persist_attendance: bool = False) -> None:
        """Mitgliedschaftsdaten offener Protokolle nachführen; manuelle Werte erhalten.

        Die bei Erstellung gespeicherten Listen veralten bei späteren Datumsänderungen.
        Abgeschlossene Protokolle behalten hingegen ihren historischen Stand.
        """
        protocol = self.repository.get(db, protocol_id)
        if protocol is None or protocol.status == "abgeschlossen":
            return
        rows = db.execute(
            select(ProtocolElementBlock, ElementType.code)
            .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
            .join(ElementType, ElementType.id == ProtocolElementBlock.element_type_id)
            .where(ProtocolElement.protocol_id == protocol_id, ElementType.code.in_(["attendance", "entry_exit", "matrix"]))
        ).all()
        if not rows:
            return
        # Anwesenheit gehört seit 1.16 zum Termin: Anwesenheitsblöcke und eingebettete Anwesenheit in
        # Matrix-Spalten mit Termin zeigen dessen Zeilen (event_attendance_service).
        from app.services import event_attendance_service

        # persist_attendance: Schreibpfade legen die Zeilen des Termins an; Lesepfade (GET) berechnen
        # fehlende Zeilen nur virtuell (SECURITY-RULES 3.1)
        changed = event_attendance_service.refresh_protocol_attendance(
            db, protocol, [(block, code) for block, code in rows if code in ("attendance", "matrix")], persist=persist_attendance,
        )
        changed = event_attendance_service.pop_changed(db) or changed
        rows = [(block, code) for block, code in rows if code == "entry_exit"]
        for block, code in rows:
            config = dict(block.configuration_snapshot_json or {})
            if code == "entry_exit":
                previous = {
                    (entry.get("participant_id"), entry.get("type"), entry.get("date")): entry
                    for entry in config.get("entries", [])
                }
                entries = self._entry_exit_entries(
                    db, tenant_id=protocol.tenant_id, template_id=protocol.template_id,
                    protocol_date=protocol.protocol_date, current_protocol_id=protocol.id,
                    block_config=config,
                )
                config["entries"] = [
                    {**entry, "hidden": bool(previous.get(
                        (entry["participant_id"], entry["type"], entry["date"]), {}
                    ).get("hidden", False))}
                    for entry in entries
                ]
            if config != (block.configuration_snapshot_json or {}):
                block.configuration_snapshot_json = config
                db.add(block)
                changed = True
        # Auch nachgeführte Zeilen des Termins (neu Eingeladene) sichern
        if changed:
            if commit:
                db.commit()
            else:
                db.flush()

    def _manually_hidden_event_ids(
        self,
        db: Session,
        *,
        tenant_id: int,
        template_id: int,
        template_element_id: int | None,
        current_protocol_id: int,
    ) -> set[int]:
        """Return event IDs that were manually hidden in any previous protocol for this template element."""
        if template_element_id is None:
            return set()
        previous_protocol_ids = list(
            db.scalars(
                select(Protocol.id)
                .where(
                    Protocol.tenant_id == tenant_id,
                    Protocol.template_id == template_id,
                    Protocol.id != current_protocol_id,
                )
            )
        )
        if not previous_protocol_ids:
            return set()
        hidden_ids: set[int] = set()
        rows = db.scalars(
            select(ProtocolElementBlock.configuration_snapshot_json)
            .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
            .where(
                ProtocolElement.protocol_id.in_(previous_protocol_ids),
                ProtocolElement.template_element_id == template_element_id,
            )
        )
        for config in rows:
            if not isinstance(config, dict):
                continue
            if str(config.get("repeat_source_type") or "") != "event":
                continue
            if not config.get("manually_hidden"):
                continue
            source_id = config.get("repeat_source_id")
            if source_id is None:
                continue
            try:
                hidden_ids.add(int(source_id))
            except (TypeError, ValueError):
                continue
        return hidden_ids

    def _event_repeat_contexts(
        self,
        db: Session,
        *,
        tenant_id: int,
        template_id: int,
        template_element_id: int | None,
        protocol_date: date,
        current_protocol_id: int,
        repeat_config: dict,
    ) -> list[dict[str, object]]:
        # Gemeinsamer Terminfilter (event_filter.py), gespeichert als repeat_event_filter.
        event_filter = normalize_event_filter(repeat_config.get("repeat_event_filter"), default_range_mode="window")
        include_unlisted_past = bool(repeat_config.get("event_include_unlisted_past", False))
        protocol_ref = SimpleNamespace(tenant_id=tenant_id, template_id=template_id, protocol_date=protocol_date)
        cycle_event_ids = resolve_cycle_event_ids(db, event_filter, protocol_ref)
        catchup_filter = {**event_filter, "range": {"mode": "all"}}
        # K6: nur Termine bis zur Stufe des Protokolls (mindestens «intern») - ein vertraulicher
        # Termin käme sonst mit Titel/Beschreibung in ein internes Protokoll (PDF, Links, Connector)
        statement = (
            select(Event)
            .where(Event.tenant_id == tenant_id, effective_level_expr(Event) <= event_level_cap_for_protocol(db, current_protocol_id))
            .order_by(Event.event_date.asc(), Event.id.asc())
        )
        recently_listed_ids = (
            self._recently_listed_event_ids(
                db,
                tenant_id=tenant_id,
                template_id=template_id,
                template_element_id=template_element_id,
                protocol_date=protocol_date,
                current_protocol_id=current_protocol_id,
            )
            if include_unlisted_past
            else set()
        )
        manually_hidden_ids = self._manually_hidden_event_ids(
            db,
            tenant_id=tenant_id,
            template_id=template_id,
            template_element_id=template_element_id,
            current_protocol_id=current_protocol_id,
        )
        # Der Termin des Protokolls selbst (seit 1.16 hat jedes Protokoll einen) ist kein «pro Termin»-Eintrag
        own_event_id = db.scalar(select(Protocol.event_id).where(Protocol.id == current_protocol_id))
        matching_events = []
        for event in db.scalars(statement):
            if event.id in manually_hidden_ids or event.id == own_event_id:
                continue
            event_end_date = event.event_end_date or event.event_date
            in_primary_window = event_matches_filter(
                event, event_filter, protocol_date=protocol_date, cycle_event_ids=cycle_event_ids
            )
            include_as_past_catchup = (
                include_unlisted_past
                and event_end_date < protocol_date
                and event.id not in recently_listed_ids
                and event_matches_filter(event, catchup_filter, protocol_date=protocol_date, cycle_event_ids=cycle_event_ids)
            )
            if in_primary_window or include_as_past_catchup:
                matching_events.append(event)
        contexts: list[dict[str, object]] = []
        for event in sort_and_limit(matching_events, event_filter):
            event_end_date = event.event_end_date or event.event_date
            date_range = event.event_date.strftime("%d.%m.%Y") if event_end_date == event.event_date else f"{event.event_date.strftime('%d.%m.%Y')} - {event_end_date.strftime('%d.%m.%Y')}"
            contexts.append(
                {
                    "tokens": {
                        "{title}": event.title or "",
                        "{Titel}": event.title or "",
                        "{description}": event.description or "",
                        "{Beschreibung}": event.description or "",
                        "{event_date}": event.event_date.strftime("%d.%m.%Y"),
                        "{event_end_date}": event_end_date.strftime("%d.%m.%Y"),
                        "{event_date_range}": date_range,
                        "{date}": event.event_date.strftime("%d.%m.%Y"),
                        "{tag}": event.tag or "",
                        "{id}": str(event.id),
                    },
                    "source_type": "event",
                    "source_id": event.id,
                    "source_label": event.title or "",
                }
            )
        return contexts

    def _todo_repeat_contexts(
        self,
        db: Session,
        *,
        tenant_id: int,
        template_id: int,
        protocol_date: date,
        current_protocol_id: int,
        repeat_config: dict,
    ) -> list[dict[str, object]]:
        latest_protocol_id = self._latest_previous_protocol_id(
            db,
            tenant_id=tenant_id,
            template_id=template_id,
            protocol_date=protocol_date,
            current_protocol_id=current_protocol_id,
        )
        if latest_protocol_id is None:
            return []
        closed_status_ids = list(db.scalars(select(TodoStatus.id).where(TodoStatus.code.in_(["done", "cancelled"]))))
        statement = (
            select(ProtocolTodo, ProtocolElementBlock.block_title_snapshot, Participant.display_name)
            .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolTodo.protocol_element_block_id)
            .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
            .join(Protocol, Protocol.id == ProtocolElement.protocol_id)
            .outerjoin(Participant, Participant.id == ProtocolTodo.assigned_participant_id)
            .where(
                Protocol.tenant_id == tenant_id,
                Protocol.template_id == template_id,
                Protocol.id == latest_protocol_id,
                ProtocolTodo.parent_id.is_(None),  # Kinder einer Sammelpendenz: keine eigenen Einträge
            )
            .order_by(Protocol.protocol_date.desc(), ProtocolTodo.sort_index.asc(), ProtocolTodo.id.asc())
        )
        if bool(repeat_config.get("todo_open_only", True)) and closed_status_ids:
            statement = statement.where(ProtocolTodo.todo_status_id.not_in(closed_status_ids))
        block_title_filter = str(repeat_config.get("todo_block_title_filter") or "").strip().lower()
        task_filter = str(repeat_config.get("todo_task_filter") or "").strip().lower()
        contexts: list[dict[str, str]] = []
        for todo, block_title, participant_name in db.execute(statement).all():
            if block_title_filter and block_title_filter not in (block_title or "").lower():
                continue
            if task_filter and task_filter not in (todo.task or "").lower():
                continue
            contexts.append(
                {
                    "tokens": {
                        "{title}": todo.task,
                        "{task}": todo.task,
                        "{Titel}": todo.task,
                        "{description}": todo.reference_link or "",
                        "{Beschreibung}": todo.reference_link or "",
                        "{due_date}": todo.due_date.strftime("%d.%m.%Y") if todo.due_date else "",
                        "{participant}": participant_name or "",
                        "{id}": str(todo.id),
                    },
                    "source_type": "todo",
                    "source_id": todo.id,
                    "source_label": todo.task,
                }
            )
        return contexts

    def _previous_protocol_element(
        self,
        db: Session,
        *,
        tenant_id: int,
        template_element_id: int | None,
        protocol_date: date,
        current_protocol_id: int,
        status: str | None = None,
    ):
        if template_element_id is None:
            return None
        query = (
            select(ProtocolElement)
            .join(Protocol, Protocol.id == ProtocolElement.protocol_id)
            .where(
                Protocol.tenant_id == tenant_id,
                ProtocolElement.template_element_id == template_element_id,
                Protocol.id != current_protocol_id,
                or_(
                    Protocol.protocol_date < protocol_date,
                    (Protocol.protocol_date == protocol_date) & (Protocol.id < current_protocol_id),
                ),
            )
        )
        if status is not None:
            query = query.where(Protocol.status == status)
        query = query.order_by(Protocol.protocol_date.desc(), Protocol.id.desc()).limit(1)
        element = db.scalar(query)
        if element is None or not self._carry_over_compatible(db, source_protocol_id=element.protocol_id, target_protocol_id=current_protocol_id):
            return None
        return element

    def _carry_over_compatible(self, db: Session, *, source_protocol_id: int, target_protocol_id: int) -> bool:
        """Inhalte («vom letzten Protokoll übernehmen», Listen-Momentaufnahmen) nur aus einem
        Protokoll mit demselben Lesekreis und keiner höheren wirksamen Stufe als das Zielprotokoll
        (K3, wie _carry_over_filter für Pendenzen) - sonst sähen Leser des neuen Protokolls Inhalte,
        die ihnen verborgen waren. Sonst wird nichts übernommen."""
        rows = {
            row.id: row for row in db.execute(
                select(Protocol.id, Protocol.tenant_id, Protocol.reading_circle_id, Protocol.classification, Protocol.classification_min)
                .where(Protocol.id.in_([source_protocol_id, target_protocol_id]))
            )
        }
        source, target = rows.get(source_protocol_id), rows.get(target_protocol_id)
        if source is None or target is None or source.tenant_id != target.tenant_id:
            return False
        source_level = max(int(source.classification), int(source.classification_min))
        target_level = max(int(target.classification), int(target.classification_min))
        # Eingefrorener Stand (1.16, L2) zählt wie sein Ursprungskreis
        from app.services import circle_freeze

        return circle_freeze.same_lineage(db, target.tenant_id, source.reading_circle_id, target.reading_circle_id) and source_level <= target_level

    def _previous_block_payloads(self, db: Session, *, protocol_element_id: int) -> dict[tuple[int, str, int | None], dict]:
        rows = db.execute(
            select(ProtocolElementBlock, ProtocolText.content)
            .outerjoin(ProtocolText, ProtocolText.protocol_element_block_id == ProtocolElementBlock.id)
            .where(ProtocolElementBlock.protocol_element_id == protocol_element_id)
            .order_by(ProtocolElementBlock.sort_index.asc(), ProtocolElementBlock.id.asc())
        ).all()
        payloads: dict[tuple[int, str, int | None], dict] = {}
        for row in rows:
            block = row.ProtocolElementBlock
            if block.origin == "protocol":
                # Im Editor angelegt (1.16): gehört zu keinem Baustein-Block der Vorlage
                continue
            block_config = block.configuration_snapshot_json or {}
            source_sort_index = int(block_config.get("source_sort_index") or block.sort_index)
            repeat_source_type = str(block_config.get("repeat_source_type") or "") or None
            repeat_source_id_raw = block_config.get("repeat_source_id")
            try:
                repeat_source_id = int(repeat_source_id_raw) if repeat_source_id_raw is not None else None
            except (TypeError, ValueError):
                repeat_source_id = None
            todos = list(
                db.scalars(
                    select(ProtocolTodo)
                    .where(ProtocolTodo.protocol_element_block_id == block.id)
                    .order_by(ProtocolTodo.sort_index.asc(), ProtocolTodo.id.asc())
                )
            )
            images = list(
                db.scalars(
                    select(ProtocolImage)
                    .where(ProtocolImage.protocol_element_block_id == block.id)
                    .order_by(ProtocolImage.sort_index.asc(), ProtocolImage.id.asc())
                )
            )
            payloads[self._payload_key(
                source_sort_index=source_sort_index,
                repeat_source_type=repeat_source_type,
                repeat_source_id=repeat_source_id,
            )] = {
                "text_content": row.content,
                "todos": todos,
                "images": images,
            }
        return payloads

    def _previous_completed_block_list_snapshots(self, db: Session, *, protocol_element_id: int) -> dict[tuple[int, str, int | None], dict]:
        """Same block-matching shape as _previous_block_payloads, but for the
        frozen list_snapshot data of the last abgeschlossen protocol - used as
        the track-changes baseline for newly-created list/form blocks (see
        create_from_template's form_type_id branch), so a fresh protocol shows
        changes since the last completed meeting instead of since its own
        creation time."""
        rows = db.execute(
            select(ProtocolElementBlock.configuration_snapshot_json)
            .where(ProtocolElementBlock.protocol_element_id == protocol_element_id)
        ).scalars()
        payloads: dict[tuple[int, str, int | None], dict] = {}
        for config in rows:
            if not isinstance(config, dict):
                continue
            source_sort_index = config.get("source_sort_index")
            if source_sort_index is None:
                continue
            repeat_source_type = str(config.get("repeat_source_type") or "") or None
            repeat_source_id_raw = config.get("repeat_source_id")
            try:
                repeat_source_id = int(repeat_source_id_raw) if repeat_source_id_raw is not None else None
            except (TypeError, ValueError):
                repeat_source_id = None
            payloads[self._payload_key(
                source_sort_index=int(source_sort_index),
                repeat_source_type=repeat_source_type,
                repeat_source_id=repeat_source_id,
            )] = {
                "list_snapshot": config.get("list_snapshot"),
                "rows": config.get("rows") if isinstance(config.get("rows"), list) else [],
            }
        return payloads

    def _open_todos_for_template_block(
        self,
        db: Session,
        *,
        tenant_id: int,
        template_id: int,
        template_element_id: int,
        block_sort_index: int,
        protocol_date: date,
        current_protocol_id: int,
        repeat_source_type: str | None = None,
        repeat_source_id: int | None = None,
        assignee_participant_id: int | None = None,
    ) -> list[ProtocolTodo]:
        latest_protocol_id = self._latest_previous_protocol_id(
            db,
            tenant_id=tenant_id,
            template_id=template_id,
            protocol_date=protocol_date,
            current_protocol_id=current_protocol_id,
        )
        if latest_protocol_id is None:
            return []
        closed_status_ids = list(
            db.scalars(select(TodoStatus.id).where(TodoStatus.code.in_(["done", "cancelled"])))
        )
        query = (
            select(ProtocolTodo, ProtocolElementBlock)
            .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolTodo.protocol_element_block_id)
            .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
            .join(Protocol, Protocol.id == ProtocolElement.protocol_id)
            .where(
                Protocol.tenant_id == tenant_id,
                Protocol.template_id == template_id,
                ProtocolElement.template_element_id == template_element_id,
                ProtocolElementBlock.sort_index == block_sort_index,
                Protocol.id == latest_protocol_id,
                ProtocolTodo.parent_id.is_(None),  # Kinder einer Sammelpendenz: keine eigenen Einträge
            )
            .order_by(Protocol.protocol_date.desc(), Protocol.id.desc(), ProtocolTodo.sort_index.asc(), ProtocolTodo.id.asc())
        )
        if closed_status_ids:
            query = query.where(ProtocolTodo.todo_status_id.not_in(closed_status_ids))
        if assignee_participant_id is not None:
            # Block-Option «Nur Todos dieser Person übernehmen» (todo_assignee_participant_id).
            # Sammelpendenz: wenn die Person eine ihrer Personen ist (übernommen mit allen Personen).
            member = aliased(ProtocolTodo)
            query = query.where(
                or_(
                    ProtocolTodo.assigned_participant_id == assignee_participant_id,
                    ProtocolTodo.id.in_(
                        select(ProtocolTodoAssignee.protocol_todo_id).where(ProtocolTodoAssignee.participant_id == assignee_participant_id)
                    ),
                    ProtocolTodo.id.in_(
                        select(member.parent_id).where(
                            member.assigned_participant_id == assignee_participant_id, member.pending_delete.is_(False),
                        )
                    ),
                )
            )
        todos: list[ProtocolTodo] = []
        for todo, block in db.execute(query).all():
            if block.origin == "protocol":
                continue  # im Editor angelegt (1.16): kein Baustein-Block der Vorlage
            block_config = block.configuration_snapshot_json or {}
            source_sort_index = int(block_config.get("source_sort_index") or block.sort_index)
            row_repeat_source_type = str(block_config.get("repeat_source_type") or "") or None
            row_repeat_source_id_raw = block_config.get("repeat_source_id")
            try:
                row_repeat_source_id = int(row_repeat_source_id_raw) if row_repeat_source_id_raw is not None else None
            except (TypeError, ValueError):
                row_repeat_source_id = None
            if source_sort_index != block_sort_index:
                continue
            if (repeat_source_type or row_repeat_source_type) and row_repeat_source_type != repeat_source_type:
                continue
            if (repeat_source_id is not None or row_repeat_source_id is not None) and row_repeat_source_id != repeat_source_id:
                continue
            todos.append(todo)
        return todos

    def _block_repeat_contexts(
        self,
        db: Session,
        *,
        tenant_id: int,
        template_id: int,
        template_element_id: int,
        protocol_date: date,
        current_protocol_id: int,
        block: dict,
        legacy_repeat_config: dict,
    ) -> list[dict[str, object] | None]:
        block_config = dict(block.get("configuration_json") or {})
        effective_repeat_config = dict(block_config)
        if not block_config.get("repeat_source") and legacy_repeat_config.get("repeat_source"):
            effective_repeat_config = {
                **legacy_repeat_config,
                **block_config,
            }
        repeat_source = str(effective_repeat_config.get("repeat_source") or "none")
        if repeat_source == "event":
            return self._event_repeat_contexts(
                db,
                tenant_id=tenant_id,
                template_id=template_id,
                template_element_id=template_element_id,
                protocol_date=protocol_date,
                current_protocol_id=current_protocol_id,
                repeat_config=effective_repeat_config,
            )
        if repeat_source == "todo":
            return self._todo_repeat_contexts(
                db,
                tenant_id=tenant_id,
                template_id=template_id,
                protocol_date=protocol_date,
                current_protocol_id=current_protocol_id,
                repeat_config=effective_repeat_config,
            )
        return [None]

    def _transform_field_row(self, row: dict, *, repeat_context: dict | None) -> dict:
        """Transforms a single raw ElementDefinition field-row (a "form"-block row, list or
        matrix) into the runtime row schema stored on ProtocolElementBlock
        configuration_snapshot_json: text_value/participant_id/participant_ids/event_id/
        linked_list_*, resolving the row_type vs. (legacy) value_type fallback. Shared by
        create_from_template's form_type_id branch and _build_event_repeat_form_snapshot
        (event-repeat "add block" flow) - both need byte-identical behavior since the
        latter is just a smaller, later invocation of the same transform for one freshly
        added block."""
        row_value_type = row.get("row_type") or row.get("value_type") or "text"
        row_config = row.get("row_config") or {}
        return {
            "id": row.get("id"),
            "label": (
                self._render_context_text(row.get("label") or "", repeat_context) or ""
                if row_value_type == "list_entry"
                else self._render_context_text(row.get("label") or row.get("title") or "Feld", repeat_context) or "Feld"
            ),
            "value_type": row_value_type,
            "sort_index": row.get("sort_index"),
            "text_value": self._render_context_text(row.get("template_value") or "", repeat_context) or "" if row_value_type == "text" else "",
            "participant_id": self._coerce_optional_int(row.get("template_participant_id")) if row_value_type == "participant" else None,
            "participant_ids": self._coerce_int_list(row.get("template_participant_ids")) if row_value_type == "participants" else [],
            "event_id": self._coerce_optional_int(row.get("template_event_id")) if row_value_type == "event" else None,
            "linked_list_id": self._coerce_optional_int(row_config.get("linked_list_id")) if row_value_type == "list_entry" else None,
            "linked_list_entry_id": self._coerce_optional_int(row_config.get("linked_list_entry_id")) if row_value_type == "list_entry" else None,
            "list_fixed_column": row_config.get("list_fixed_column") if row_value_type == "list_entry" else None,
            "list_value_column": row_config.get("list_value_column") if row_value_type == "list_entry" else None,
            "value_source": row_config.get("value_source") if row_value_type == "list_entry" else None,
        }

    def _todo_visible_to_template_readers(self, db: Session, *, tenant_id: int, template_id: int):
        """Sichtbarkeit einer Vorgänger-Pendenz ohne anlegende Person (Systemlauf): Pendenzen eines
        Protokolls sieht, wer das Protokoll lesen darf (todo_visibility). Das neue Protokoll bekommt
        die eingeschränkten Leser der Vorlage (add_protocol_access_for_template); Leser mit Zugriff
        auf alle Entwürfe sehen ohnehin beide, übrige Leser keinen Entwurf. Übernommen wird also nur,
        wenn jede Person mit Vorlagenzugriff auch das Vorgängerprotokoll lesen darf - sonst bekäme
        jemand über die Kopie Pendenzen zu sehen, die ihm bisher verborgen waren."""
        from app.models.entities import UserProtocolAccess, UserTemplateAccess

        template_readers = set(db.scalars(
            select(UserTemplateAccess.user_id).where(UserTemplateAccess.tenant_id == tenant_id, UserTemplateAccess.template_id == template_id)
        ))
        by_protocol: dict[int | None, bool] = {}

        def visible(todo_id: int) -> bool:
            protocol_id = self.access_service.repository.protocol_id_for_todo(db, todo_id=todo_id)
            if protocol_id not in by_protocol:
                if protocol_id is None:
                    by_protocol[protocol_id] = False
                else:
                    readers = set(db.scalars(
                        select(UserProtocolAccess.user_id).where(UserProtocolAccess.tenant_id == tenant_id, UserProtocolAccess.protocol_id == protocol_id)
                    ))
                    by_protocol[protocol_id] = template_readers <= readers
            return by_protocol[protocol_id]

        return visible

    def _carry_over_filter(self, db: Session, protocol: Protocol, base):
        """Übernahme offener Vorgänger-Pendenzen (K2-Rest, K3): zusätzlich zur Sicht der anlegenden
        Person (``base``) nur, wenn das neue Protokoll denselben Lesekreis hat wie das Protokoll der
        Pendenz und dessen wirksame Stufe nicht höher ist als die des neuen Protokolls - sonst sähe
        ein anderer Kreis bzw. eine tiefere Stufe über die Kopie Pendenzen, die ihm bisher verborgen
        waren. Sonst bleibt am Block der neutrale Hinweis (predecessor_todos_hidden)."""
        db.flush()
        db.refresh(protocol, attribute_names=["reading_circle_id"])
        from app.services import circle_freeze  # gleicher Kreis inkl. eingefrorener Stände (1.16, L2)

        new_level = int(protocol.classification)
        by_protocol: dict[int | None, bool] = {}

        def allowed(todo_id: int) -> bool:
            source_id = self.access_service.repository.protocol_id_for_todo(db, todo_id=todo_id)
            if source_id not in by_protocol:
                row = db.execute(
                    select(Protocol.reading_circle_id, Protocol.classification, Protocol.classification_min, Protocol.tenant_id)
                    .where(Protocol.id == source_id)
                ).one_or_none() if source_id is not None else None
                by_protocol[source_id] = bool(
                    row is not None
                    and row.tenant_id == protocol.tenant_id
                    and circle_freeze.same_lineage(db, protocol.tenant_id, row.reading_circle_id, protocol.reading_circle_id)
                    and max(int(row.classification), int(row.classification_min)) <= new_level
                )
            return by_protocol[source_id] and bool(base(todo_id))

        return allowed

    def create_from_template(
        self, db: Session, payload: ProtocolCreateFromTemplate, *, tenant_id: int, created_by: int | None, actor=None,
        creator_is_writer: bool = True,
    ) -> int:
        """``creator_is_writer``: ``created_by`` gilt als schreibende Person (Vier-Augen-Prinzip,
        Entscheid E2); nicht beim automatischen Folgeprotokoll, das den Verfasser nur übernimmt.
        ``actor``: anlegende Person (CurrentUser). Offene Pendenzen des Vorgängerprotokolls werden
        nur übernommen, soweit sie für sie sichtbar sind (can_read_todo); sonst bleibt am Block ein
        neutraler Hinweis (predecessor_todos_hidden). Ohne Person (Word-Import, automatisches
        Folgeprotokoll) gilt dieselbe Regel für alle künftigen Leser: übernommen wird nur, wenn jede
        Person mit Vorlagenzugriff auch das Vorgängerprotokoll lesen darf (Entscheid E14 R-12, 1.15)."""
        # payload's ids arrive as public UUIDs from the API - resolve to internal ids here,
        # scoped to tenant_id, before any of them are used as a raw PK/FK value below.
        template_id = public_id_service.resolve_internal_id(db, Template, payload.template_id, tenant_id=tenant_id)
        if template_id is None:
            raise ValueError("Template not found")
        template = db.get(Template, template_id)
        if not payload.protocol_number:
            # Vor dem Zählen sperren: Zählung, Umnummerierung und Einfügen derselben Vorlage
            # laufen damit nacheinander statt verschränkt.
            lock_protocol_numbering(db, template.id)
        event_id: int | None = None
        if payload.event_id is not None:
            # event_id is client-supplied - without this check a writer could link a
            # freshly created protocol to another tenant's Event.
            event_id = public_id_service.resolve_internal_id(db, Event, payload.event_id, tenant_id=tenant_id)
            if event_id is not None and actor is not None and not event_visibility.event_read_scope(actor).can_read(db.get(Event, event_id)):
                # Termin über der eigenen Stufe (K6-O1, K7): wie unbekannt, kein Existenz-Orakel
                event_id = None
            if event_id is None:
                raise ValueError("Event does not belong to current tenant")
            if db.scalar(select(Protocol.id).where(Protocol.event_id == event_id, Protocol.template_id == template.id).limit(1)) is not None:
                # Höchstens ein Protokoll je Sitzungsvorlage und Termin (1.16, Q4)
                raise ValueError("Event already has a protocol of this template")
        created_event = event_id is None
        if event_id is None and template.next_event_id is not None:
            # Kein Doppel (1.16, Konzept 3.3): die «nächste Sitzung» der Vorlage am selben Datum ist
            # der Termin dieses Protokolls, solange noch kein Protokoll der Vorlage an ihm hängt.
            next_event = db.get(Event, template.next_event_id)
            if (
                next_event is not None and next_event.tenant_id == tenant_id and next_event.event_date == payload.protocol_date
                and db.scalar(select(Protocol.id).where(Protocol.event_id == next_event.id, Protocol.template_id == template.id).limit(1)) is None
            ):
                event_id = next_event.id

        from app.models import CycleConfig
        cycle_cfg = db.get(CycleConfig, template.cycle_config_id) if template.cycle_config_id else None
        counts = self._sequence_counts(
            db,
            tenant_id=tenant_id,
            template_id=template.id,
            protocol_date=payload.protocol_date,
            reset_month=cycle_cfg.reset_month if cycle_cfg else 12,
            reset_day=cycle_cfg.reset_day if cycle_cfg else 31,
        )
        cycle_tokens: dict[str, str] = {}
        if cycle_cfg is not None:
            cycle_tokens = {
                "{cycle_name}": cycle_cfg.name,
                "{cycle_year_start}": str(counts["cycle_year_start"]),
                "{cycle_year_end}": str(counts["cycle_year_end"]),
            }

        def _pick_protocol_number(current_counts: dict[str, int]) -> str | None:
            return payload.protocol_number or self._pick_available_number(
                db, tenant_id=tenant_id, template=template,
                counts=current_counts, protocol_date=payload.protocol_date,
            )

        if not payload.protocol_number:
            # Auto-derived number/title: slot this protocol into its true chronological position
            # within the template's numbering scope by shifting later, still-open siblings out of
            # the way *before* picking this protocol's own number below - otherwise a still-open
            # sibling sitting on the number this protocol should rightfully get would just look
            # like an ordinary collision and push this protocol to the next free number instead.
            # An explicit payload.protocol_number is a deliberate manual choice, so it never
            # triggers a renumbering cascade.
            # Renumbering siblings never changes this protocol's own counts: every shifted
            # sibling has a later protocol_date, so none of them counted towards this
            # protocol's rank in the first place - the `counts` computed above still holds.
            self._renumber_later_siblings(
                db,
                tenant_id=tenant_id,
                template=template,
                protocol_date=payload.protocol_date,
                reset_month=cycle_cfg.reset_month if cycle_cfg else 12,
                reset_day=cycle_cfg.reset_day if cycle_cfg else 31,
            )

        # Auto-derived numbers race: the exists-check above only sees already-committed rows, so
        # two concurrent create_from_template calls for the same template can both land on the
        # same "next" number before either commits. Rather than let the loser hit the DB's
        # uq_protocol_tenant_number constraint and surface a generic 400, retry with a freshly
        # re-queried number a few times. An explicit payload.protocol_number is a deliberate
        # user choice rather than an auto-pick, so it is never retried - a collision there is a
        # real conflict and should fail immediately, same as before.
        max_attempts = 1 if payload.protocol_number else 5
        protocol: Protocol | None = None
        for attempt in range(max_attempts):
            protocol_number = _pick_protocol_number(counts)
            title = payload.title or self._format_pattern(
                template.title_pattern,
                counts=counts,
                protocol_date=payload.protocol_date,
                template_name=template.name,
            )
            if not protocol_number:
                raise ValueError("Protocol number is required or must be derivable from the template pattern")
            protocol = Protocol(
                tenant_id=tenant_id,
                template_id=template.id,
                template_version=template.version,
                protocol_number=protocol_number,
                title=title,
                protocol_date=payload.protocol_date,
                # Ohne Termin legt trg_protocol_ensure_event einen an (1.16, Q4)
                **({"event_id": event_id} if event_id is not None else {}),
                status="geplant",
                created_by=created_by,
                # Klassifizierung (K3): Standardstufe der Sitzungsvorlage
                classification=template.classification,
            )
            try:
                # SAVEPOINT scoped to just this insert attempt (same pattern as
                # ParticipantService.import_csv's per-row retry) - a unique-constraint collision
                # only unwinds the failed Protocol row, not the template/
                # cycle_cfg already read above, so the retry can immediately re-query fresh
                # counts and try again without disturbing anything else in the session.
                with db.begin_nested():
                    db.add(protocol)
                    db.flush()
                break
            except IntegrityError:
                protocol = None
                if attempt == max_attempts - 1:
                    raise
                # Re-fetch counts so the retry sees whatever the winning concurrent
                # transaction just committed.
                counts = self._sequence_counts(
                    db,
                    tenant_id=tenant_id,
                    template_id=template.id,
                    protocol_date=payload.protocol_date,
                    reset_month=cycle_cfg.reset_month if cycle_cfg else 12,
                    reset_day=cycle_cfg.reset_day if cycle_cfg else 31,
                )


        type_ids = self._element_type_ids(db)
        sort_index = 10
        todo_visible = self._carry_over_filter(
            db,
            protocol,
            (lambda todo_id: self.access_service.can_read_todo(db, actor, todo_id))
            if actor is not None
            else self._todo_visible_to_template_readers(db, tenant_id=tenant_id, template_id=template.id),
        )
        for template_element, definition in self._template_rows(db, template.id):
            created_element = self._materialize_template_element(
                db,
                protocol=protocol,
                template=template,
                template_element=template_element,
                definition=definition,
                sort_index=sort_index,
                cycle_tokens=cycle_tokens,
                type_ids=type_ids,
                todo_visible=todo_visible,
            )
            if created_element is not None:
                sort_index += 10
        self._carry_over_protocol_todo_blocks(db, protocol=protocol, template=template, todo_visible=todo_visible)
        # «Personen anzeigen» (1.17, P4): Momentaufnahme mit den Rechten der anlegenden Person (ohne
        # Person, z. B. Folgeprotokoll: ohne Kontaktdaten) - kein Umweg über Vorlagen
        from app.services import people_block_service

        people_block_service.refresh_protocol(db, protocol, actor=actor)

        if creator_is_writer:
            collab_events.record_writer(db, protocol.id, created_by)
        self._bind_new_protocol_event(db, protocol, created_event=created_event and event_id is None)
        db.commit()
        db.refresh(protocol)
        self.access_service.add_protocol_access_for_template(
            db,
            tenant_id=tenant_id,
            template_id=template.id,
            protocol_id=protocol.id,
        )
        db.commit()
        return int(protocol.id)

    def _carry_over_protocol_todo_blocks(self, db: Session, *, protocol: Protocol, template: Template, todo_visible) -> None:
        """Offene Pendenzen aus Blöcken, die im letzten Protokoll im Editor entstanden sind (Blöcke im
        Editor, Teil 2), ins neue Protokoll übernehmen - wie bei Pendenzen-Blöcken der Vorlage: Kopie
        mit Person, Status, Fälligkeit (Sammelpendenzen samt Personen), nur sichtbare Pendenzen
        (``todo_visible``: anlegende Person, Lesekreis, Stufe), sonst der neutrale Hinweis am Block.

        Der Block entsteht wieder als Block «nur in diesem Protokoll» im selben Traktandum der Vorlage;
        stammt das Traktandum selbst aus dem Protokoll (oder fehlt es in der Vorlage), entsteht es mit
        demselben Titel neu. Blöcke, die beim Abschliessen in die Vorlage übernommen wurden, sind
        Vorlagen-Blöcke und laufen über den normalen Weg (_open_todos_for_template_block)."""
        from app.services.protocol_agenda_service import ProtocolAgendaService, element_title
        from app.services.protocol_block_service import TITLE_MAX_LENGTH, ProtocolBlockService

        latest_protocol_id = self._latest_previous_protocol_id(
            db, tenant_id=protocol.tenant_id, template_id=template.id, protocol_date=protocol.protocol_date,
            current_protocol_id=protocol.id,
        )
        todo_type_id = element_type_id_for_code("todo")
        if latest_protocol_id is None or todo_type_id is None:
            return
        closed_status_ids = list(db.scalars(select(TodoStatus.id).where(TodoStatus.code.in_(["done", "cancelled"]))))
        sources = db.execute(
            select(ProtocolElementBlock, ProtocolElement)
            .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
            .where(
                ProtocolElement.protocol_id == latest_protocol_id,
                ProtocolElement.origin != "session",
                ProtocolElementBlock.origin == "protocol",
                ProtocolElementBlock.element_type_id == todo_type_id,
            )
            .order_by(ProtocolElement.sort_index.asc(), ProtocolElementBlock.sort_index.asc(), ProtocolElementBlock.id.asc())
        ).all()
        if not sources:
            return
        block_service = ProtocolBlockService()
        new_elements = list(db.scalars(select(ProtocolElement).where(ProtocolElement.protocol_id == protocol.id)))
        by_template_element = {element.template_element_id: element for element in new_elements if element.template_element_id is not None}
        recreated: dict[int, ProtocolElement] = {}
        for source_block, source_element in sources:
            query = select(ProtocolTodo).where(
                ProtocolTodo.protocol_element_block_id == source_block.id,
                ProtocolTodo.parent_id.is_(None),  # Kinder einer Sammelpendenz kommen mit der Eltern-Pendenz
            )
            if closed_status_ids:
                query = query.where(ProtocolTodo.todo_status_id.not_in(closed_status_ids))
            open_todos = list(db.scalars(query.order_by(ProtocolTodo.sort_index.asc(), ProtocolTodo.id.asc())))
            visible = [todo for todo in open_todos if todo_visible is None or todo_visible(todo.id)]
            if not visible:
                continue
            target = by_template_element.get(source_element.template_element_id) if source_element.template_element_id else None
            if target is None:
                target = recreated.get(source_element.id)
            if target is None:
                target = ProtocolAgendaService().add_element(db, protocol, title=element_title(source_element), after_element_id=None)
                recreated[source_element.id] = target
            source_config = source_block.configuration_snapshot_json or {}
            new_block = block_service.create_block(
                db, protocol, target, code="todo",
                # Gekürzt: ältere bzw. per API gesetzte Titel können länger sein - sonst scheiterte jedes
                # Folgeprotokoll der Vorlage am abgeschlossenen Vorgänger (BlockError title_too_long)
                title=" ".join((source_block.block_title_snapshot or source_block.title_snapshot or "").split())[:TITLE_MAX_LENGTH],
                after_block_id=None,
                extra_config={
                    key: source_config[key]
                    for key in ("title_as_subtitle", "todo_due_tag_filter", "todo_default_participant_id")
                    if key in source_config
                } | ({"predecessor_todos_hidden": True} if len(visible) < len(open_todos) else {}),
            )
            new_block.export_visible_snapshot = source_block.export_visible_snapshot
            db.add(new_block)
            for index, open_todo in enumerate(visible):
                copied = ProtocolTodo(
                    protocol_element_block_id=new_block.id,
                    sort_index=index * 10,
                    task=open_todo.task,
                    assigned_user_id=open_todo.assigned_user_id,
                    assigned_participant_id=open_todo.assigned_participant_id,
                    todo_status_id=open_todo.todo_status_id,
                    due_date=open_todo.due_date,
                    due_event_id=open_todo.due_event_id,
                    due_marker=open_todo.due_marker,
                    completed_at=open_todo.completed_at,
                    reference_link=open_todo.reference_link,
                    created_by=open_todo.created_by,
                )
                db.add(copied)
                if todo_collective_service.is_parent(open_todo):
                    todo_collective_service.copy_members(db, open_todo, copied)
        db.flush()

    def _bind_new_protocol_event(self, db: Session, protocol: Protocol, *, created_event: bool) -> None:
        """Termin des neuen Protokolls (1.16, Q4): ohne gewählten Termin hat trg_protocol_ensure_event
        einen Sitzungstermin angelegt - er bekommt die Zyklen wie jeder neue Termin. «Anwesenheit
        erfassen» ist an, wenn das Protokoll einen Anwesenheitsblock hat oder die Vorlage es vorgibt;
        die Liste des Blocks kommt danach aus dem Termin (refresh_membership_blocks)."""
        from app.services import event_attendance_service
        from app.services.event_service import EventService

        protocol.event_id = db.scalar(select(Protocol.event_id).where(Protocol.id == protocol.id))
        if created_event:
            EventService()._apply_default_cycle_assignments(db, protocol.event_id, protocol.protocol_date, tenant_id=protocol.tenant_id)
        event_attendance_service.enable_for_protocol(
            db, protocol, has_attendance_block=event_attendance_service.protocol_has_attendance_block(db, protocol.id),
        )
        db.flush()
        self.refresh_membership_blocks(db, protocol.id, commit=False, persist_attendance=True)

    def sync_with_template(self, db: Session, protocol_id: int, *, dry_run: bool = False) -> dict:
        """Elemente eines offenen Protokolls nach dem aktuellen Stand seiner Vorlage neu
        aufbauen, ohne erfasste Daten zu verlieren.

        Jedes Vorlagen-Element wird wie beim Erstellen frisch erzeugt (_materialize_template_
        element) und dann mit dem bestehenden Element zusammengeführt: Titel, Beschreibungen,
        Filter und übrige Einstellungen kommen aus der Vorlage, Texte, Todos, Bilder, Werte
        und Anwesenheiten bleiben an den bestehenden Blöcken (IDs bleiben gleich). Neue
        Elemente/Blöcke kommen dazu. Was nicht mehr in der Vorlage ist, wird entfernt, ausser
        es enthält Daten - dann bleibt es am Ende stehen. dry_run liefert nur die Übersicht.
        """
        protocol = self.get_protocol_or_404_not_frozen(db, protocol_id)
        # Gleiche Sperre wie Hinzufügen/Sortieren der Traktanden (protocol_agenda_service), damit der
        # Abgleich nicht mit einer gleichzeitigen Umsortierung kollidiert
        from app.documents.locking import lock_row

        protocol = lock_row(db, protocol)
        template = db.get(Template, protocol.template_id)
        if template is None:
            raise ValueError("Template not found")
        savepoint = db.begin_nested()
        try:
            summary = self._apply_template_sync(db, protocol, template)
        except Exception:
            savepoint.rollback()
            raise
        if dry_run:
            savepoint.rollback()
            return {**summary, "applied": False}
        savepoint.commit()
        protocol.template_version = template.version
        db.add(protocol)
        db.commit()
        return {**summary, "applied": True}

    def _sync_cycle_tokens(self, db: Session, template: Template, protocol_date: date) -> dict[str, str]:
        from app.models import CycleConfig

        cycle_cfg = db.get(CycleConfig, template.cycle_config_id) if template.cycle_config_id else None
        if cycle_cfg is None:
            return {}
        counts = self._sequence_counts(
            db,
            tenant_id=template.tenant_id,
            template_id=template.id,
            protocol_date=protocol_date,
            reset_month=cycle_cfg.reset_month,
            reset_day=cycle_cfg.reset_day,
        )
        return {
            "{cycle_name}": cycle_cfg.name,
            "{cycle_year_start}": str(counts["cycle_year_start"]),
            "{cycle_year_end}": str(counts["cycle_year_end"]),
        }

    def _apply_template_sync(self, db: Session, protocol: Protocol, template: Template) -> dict:
        type_ids = self._element_type_ids(db)
        type_codes = {type_id: code for code, type_id in type_ids.items()}
        cycle_tokens = self._sync_cycle_tokens(db, template, protocol.protocol_date)
        summary: dict = {
            "added_elements": [],
            "updated_elements": [],
            "removed_elements": [],
            "kept_elements": [],
            "added_blocks": 0,
            "removed_blocks": 0,
            "kept_blocks": 0,
        }

        old_elements = list(db.scalars(
            select(ProtocolElement)
            .where(ProtocolElement.protocol_id == protocol.id)
            .order_by(ProtocolElement.sort_index.asc(), ProtocolElement.id.asc())
        ))
        old_by_template_element: dict[int, ProtocolElement] = {}
        for element in old_elements:
            if element.template_element_id is not None:
                old_by_template_element.setdefault(element.template_element_id, element)
        # Sortier-Plätze freigeben (uq_protocol_element_protocol_sort, Werte >= 0), die neu
        # erzeugten Elemente belegen 10, 20, ...
        for position, element in enumerate(old_elements):
            element.sort_index = _SYNC_PARKED_SORT_INDEX + position
        db.flush()

        matched_ids: set[int] = set()
        added_ids: set[int] = set()
        deleted_ids: set[int] = set()
        sort_index = 10
        for template_element, definition in self._template_rows(db, template.id):
            fresh = self._materialize_template_element(
                db,
                protocol=protocol,
                template=template,
                template_element=template_element,
                definition=definition,
                sort_index=sort_index,
                cycle_tokens=cycle_tokens,
                type_ids=type_ids,
            )
            if fresh is None:
                continue
            sort_index += 10
            old = old_by_template_element.get(template_element.id)
            if old is None:
                added_ids.add(fresh.id)
                summary["added_elements"].append(fresh.element_title_snapshot or fresh.section_name_snapshot)
                continue
            matched_ids.add(old.id)
            self._merge_synced_element(db, old=old, fresh=fresh, type_codes=type_codes, summary=summary)
            summary["updated_elements"].append(old.element_title_snapshot or old.section_name_snapshot)

        for element in old_elements:
            if element.id in matched_ids:
                continue
            title = element.element_title_snapshot or element.section_name_snapshot
            if element.origin != "template" or (
                element.template_element_id is None and element.section_name_snapshot == self._SESSION_ELEMENT_NAME
            ):
                # Im Protokoll hinzugefügt, Sitzungsnotizen, Word-Import: nie löschen; bleibt
                # geparkt, den Platz bestimmt _restore_agenda_order unten.
                pass
            elif self._element_has_content(db, element, type_codes):
                element.sort_index = sort_index
                sort_index += 10
                summary["kept_elements"].append(title)
            else:
                deleted_ids.add(element.id)
                db.delete(element)
                summary["removed_elements"].append(title)
            db.flush()

        self._restore_agenda_order(
            db, protocol, old_elements=[element for element in old_elements if element.id not in deleted_ids], added_ids=added_ids
        )
        self.refresh_membership_blocks(db, protocol.id, commit=False, persist_attendance=True)
        db.flush()
        return summary

    def _restore_agenda_order(
        self, db: Session, protocol: Protocol, *, old_elements: list[ProtocolElement], added_ids: set[int]
    ) -> None:
        """Reihenfolge nach dem Abgleich (Editor 1a): Ohne eigene Reihenfolge im Protokoll gilt
        die der Vorlage; im Protokoll hinzugefügte Traktanden (und Word-Import) bleiben hinter
        ihrem bisherigen Vorgänger, «Sitzungsnotizen» am Ende. Hat das Protokoll eine eigene
        Reihenfolge (agenda_order_customized), bleibt sie, und neue Vorlagen-Traktanden kommen
        hinter ihren Vorgänger in der Vorlage. old_elements: überlebende Elemente in der
        Reihenfolge vor dem Abgleich."""
        current = list(db.scalars(
            select(ProtocolElement)
            .where(ProtocolElement.protocol_id == protocol.id)
            .order_by(ProtocolElement.sort_index.asc(), ProtocolElement.id.asc())
        ))
        local = [element for element in old_elements if element.origin != "template"]
        local_ids = {element.id for element in local}
        template_sequence = [element for element in current if element.id not in local_ids]
        if protocol.agenda_order_customized:
            result = list(old_elements)
            for index, element in enumerate(template_sequence):
                if element.id not in added_ids:
                    continue
                anchor = next((entry for entry in reversed(template_sequence[:index]) if entry in result), None)
                _insert_after(result, element, anchor)
        else:
            result = list(template_sequence)
            sessions = []
            for index, element in enumerate(old_elements):
                if element.origin == "template":
                    continue
                if element.origin == "session":
                    sessions.append(element)
                    continue
                anchor = next((entry for entry in reversed(old_elements[:index]) if entry in result), None)
                _insert_after(result, element, anchor)
            result.extend(sessions)
        # Sicherheitsnetz: nichts darf verloren gehen
        result.extend(element for element in current if element not in result)
        resequence_protocol_elements(db, result)

    def _block_sync_key(self, block: ProtocolElementBlock) -> tuple:
        config = block.configuration_snapshot_json or {}
        return (
            config.get("source_sort_index"),
            str(config.get("repeat_source_type") or "") or None,
            str(config["repeat_source_id"]) if config.get("repeat_source_id") is not None else None,
        )

    def _element_blocks(self, db: Session, protocol_element_id: int) -> list[ProtocolElementBlock]:
        return list(db.scalars(
            select(ProtocolElementBlock)
            .where(ProtocolElementBlock.protocol_element_id == protocol_element_id)
            .order_by(ProtocolElementBlock.sort_index.asc(), ProtocolElementBlock.id.asc())
        ))

    def _merge_synced_element(
        self,
        db: Session,
        *,
        old: ProtocolElement,
        fresh: ProtocolElement,
        type_codes: dict[int, str],
        summary: dict,
    ) -> None:
        if old.template_title_snapshot is not None:
            # Im Protokoll umbenannt: eigener Titel bleibt, nur der Vorlagentitel wird nachgeführt
            old.template_title_snapshot = fresh.element_title_snapshot or fresh.section_name_snapshot
        else:
            old.section_name_snapshot = fresh.section_name_snapshot
            old.element_title_snapshot = fresh.element_title_snapshot
        if not old.visibility_customized:
            old.is_visible_snapshot = fresh.is_visible_snapshot
        old.responsible_assignments_snapshot = fresh.responsible_assignments_snapshot
        old.responsible_name_display_mode = fresh.responsible_name_display_mode
        old.section_order_snapshot = fresh.section_order_snapshot
        target_sort_index = fresh.sort_index

        old_blocks = self._element_blocks(db, old.id)
        fresh_blocks = self._element_blocks(db, fresh.id)
        old_by_key: dict[tuple, ProtocolElementBlock] = {}
        for block in old_blocks:
            old_by_key.setdefault(self._block_sync_key(block), block)
        for position, block in enumerate(old_blocks):
            block.sort_index = _SYNC_PARKED_SORT_INDEX + position
        db.flush()

        matched_ids: set[int] = set()
        next_block_sort_index = 10
        for fresh_block in fresh_blocks:
            next_block_sort_index = max(next_block_sort_index, fresh_block.sort_index + 10)
            old_block = old_by_key.get(self._block_sync_key(fresh_block))
            if (
                old_block is None
                or old_block.id in matched_ids
                or old_block.element_type_id != fresh_block.element_type_id
            ):
                fresh_block.protocol_element_id = old.id
                db.flush()
                summary["added_blocks"] += 1
                continue
            matched_ids.add(old_block.id)
            self._merge_synced_block(db, old=old_block, fresh=fresh_block, type_codes=type_codes)
            new_sort_index, new_render_order = fresh_block.sort_index, fresh_block.render_order
            db.delete(fresh_block)
            db.flush()
            old_block.sort_index = new_sort_index
            old_block.render_order = new_render_order
            db.flush()

        for block in old_blocks:
            if block.id in matched_ids:
                continue
            if block.origin == "protocol":
                # Im Editor angelegt (1.16): nie löschen, Platz unten (_restore_block_order)
                summary["kept_blocks"] += 1
                continue
            if self._block_has_content(db, block, type_codes.get(block.element_type_id)):
                block.sort_index = next_block_sort_index
                block.render_order = next_block_sort_index
                next_block_sort_index += 10
                summary["kept_blocks"] += 1
            else:
                db.delete(block)
                summary["removed_blocks"] += 1
            db.flush()

        self._restore_block_order(db, old.id, old_blocks)
        db.delete(fresh)
        db.flush()
        old.sort_index = target_sort_index
        db.flush()

    def _restore_block_order(self, db: Session, element_id: int, old_blocks: list[ProtocolElementBlock]) -> None:
        """Blöcke aus dem Editor (1.16) bleiben nach dem Abgleich hinter ihrem bisherigen Vorgänger."""
        from app.services.protocol_block_service import resequence_blocks

        local = [block for block in old_blocks if block.origin == "protocol"]
        if not local:
            return
        current = self._element_blocks(db, element_id)
        local_ids = {block.id for block in local}
        result = [block for block in current if block.id not in local_ids]
        for index, block in enumerate(old_blocks):
            if block.id not in local_ids:
                continue
            anchor = next((entry for entry in reversed(old_blocks[:index]) if entry in result), None)
            _insert_after(result, block, anchor)
        resequence_blocks(db, result)

    def _merge_synced_block(
        self,
        db: Session,
        *,
        old: ProtocolElementBlock,
        fresh: ProtocolElementBlock,
        type_codes: dict[int, str],
    ) -> None:
        from app.services.protocol_block_service import ProtocolBlockService, template_state

        code = type_codes.get(fresh.element_type_id)
        old_config = dict(old.configuration_snapshot_json or {})
        # Im Protokoll angepasster Vorlagen-Block (1.16): Titel, im PDF und Einstellungen bleiben
        customized_state = template_state(old) if old.config_customized else None
        for attr in (
            "element_definition_id",
            "render_type_id",
            "title_snapshot",
            "display_title_snapshot",
            "description_snapshot",
            "block_title_snapshot",
            "is_editable_snapshot",
            "allows_multiple_values_snapshot",
            "is_required_snapshot",
            "export_visible_snapshot",
        ):
            setattr(old, attr, getattr(fresh, attr))
        if not old_config.get("manually_hidden"):
            old.is_visible_snapshot = fresh.is_visible_snapshot
        old.configuration_snapshot_json = _sync_merge_block_config(
            old_config, dict(fresh.configuration_snapshot_json or {}), code
        )
        if customized_state is not None:
            ProtocolBlockService().keep_customization(old, customized_state)

        if code in ("text", "static_text"):
            # Unveränderte Vorgabetexte (und nicht bearbeitbare feste Texte) folgen der
            # Vorlage, eigene Texte bleiben.
            fresh_content = db.scalar(
                select(ProtocolText.content).where(ProtocolText.protocol_element_block_id == fresh.id)
            ) or ""
            old_text = db.scalar(select(ProtocolText).where(ProtocolText.protocol_element_block_id == old.id))
            if old_text is None:
                db.add(ProtocolText(protocol_element_block_id=old.id, content=fresh_content))
            else:
                old_default = str(old_config.get("default_content") or "").strip()
                untouched = (old_text.content or "").strip() == old_default
                fixed_text = code == "static_text" and not fresh.is_editable_snapshot
                if (untouched or fixed_text) and old_text.content != fresh_content:
                    old_text.content = fresh_content
                    db.add(old_text)
        elif code == "display" and db.scalar(
            select(func.count()).select_from(ProtocolDisplaySnapshot)
            .where(ProtocolDisplaySnapshot.protocol_element_block_id == old.id)
        ) == 0:
            db.add(ProtocolDisplaySnapshot(
                protocol_element_block_id=old.id, source_type=None, source_id=None, compiled_text=None, snapshot_json={},
            ))
        db.add(old)

    def _block_has_content(self, db: Session, block: ProtocolElementBlock, code: str | None) -> bool:
        """Ob ein Block im Protokoll erfasste Daten trägt (dann wird er beim Vorlagen-
        Abgleich nicht gelöscht)."""
        for model in (ProtocolTodo, ProtocolImage):
            if db.scalar(
                select(func.count()).select_from(model).where(model.protocol_element_block_id == block.id)
            ):
                return True
        config = block.configuration_snapshot_json or {}
        if code in ("text", "static_text"):
            content = (db.scalar(
                select(ProtocolText.content).where(ProtocolText.protocol_element_block_id == block.id)
            ) or "").strip()
            return bool(content) and content != str(config.get("default_content") or "").strip()
        if code == "bullet_list":
            return any(_sync_has_value(item) for item in config.get("bullet_items") or [])
        if code == "form":
            return any(isinstance(row, dict) and _sync_form_row_has_value(row) for row in config.get("rows") or [])
        if code == "matrix":
            return any(
                isinstance(column, dict) and _sync_matrix_column_has_values(column)
                for column in config.get("columns") or []
            )
        if code == "attendance":
            return any(
                isinstance(entry, dict) and entry.get("status") not in (None, "", "absent")
                for entry in config.get("attendance_entries") or []
            )
        return False

    def _element_has_content(self, db: Session, element: ProtocolElement, type_codes: dict[int, str]) -> bool:
        return any(
            self._block_has_content(db, block, type_codes.get(block.element_type_id))
            for block in self._element_blocks(db, element.id)
        )

    def _element_type_ids(self, db: Session) -> dict[str, int]:
        return dict(db.execute(select(ElementType.code, ElementType.id)).tuples().all())

    def _template_rows(self, db: Session, template_id: int) -> list[tuple[TemplateElement, ElementDefinition]]:
        return [
            (template_element, definition)
            for template_element, definition in db.execute(
                select(TemplateElement, ElementDefinition)
                .join(ElementDefinition, ElementDefinition.id == TemplateElement.element_definition_id)
                .where(TemplateElement.template_id == template_id)
                .order_by(TemplateElement.sort_index.asc(), TemplateElement.id.asc())
            ).all()
        ]

    def _materialize_template_element(
        self,
        db: Session,
        *,
        protocol: Protocol,
        template: Template,
        template_element: TemplateElement,
        definition: ElementDefinition,
        sort_index: int,
        cycle_tokens: dict[str, str],
        type_ids: dict[str, int],
        todo_visible=None,
    ) -> ProtocolElement | None:
        """Legt ein Protokoll-Element samt Blöcken aus einem Vorlagen-Element an (inkl.
        Übernahmen aus dem Vorprotokoll und offenen Todos). None, wenn das Element ohne
        Blöcke ausgeblendet bleibt (show_when_empty aus). Genutzt von create_from_template
        und sync_with_template."""
        tenant_id = protocol.tenant_id
        text_type_id = type_ids.get("text")
        todo_type_id = type_ids.get("todo")
        display_type_id = type_ids.get("display")
        static_text_type_id = type_ids.get("static_text")
        form_type_id = type_ids.get("form")
        event_list_type_id = type_ids.get("event_list")
        bullet_list_type_id = type_ids.get("bullet_list")
        attendance_type_id = type_ids.get("attendance")
        session_date_type_id = type_ids.get("session_date")
        matrix_type_id = type_ids.get("matrix")
        image_type_id = type_ids.get("image")
        entry_exit_type_id = type_ids.get("entry_exit")
        legacy_repeat_config = template_element.configuration_json or {}
        responsible_label = self._template_element_responsible_label(db, legacy_repeat_config, tenant_id)
        element_title = self._render_context_text(definition.title, {"tokens": cycle_tokens}) if cycle_tokens else definition.title
        section_title = f"{element_title} ({responsible_label})" if responsible_label else element_title
        responsibility_config = legacy_repeat_config.get("responsibility")
        responsibility_config = responsibility_config if isinstance(responsibility_config, dict) else {}
        responsible_assignments = responsibility_config.get("assignments")
        responsible_assignments = responsible_assignments if isinstance(responsible_assignments, list) else None
        responsible_name_display_mode = str(responsibility_config.get("name_display_mode") or "display_name")
        definition_blocks = sorted(
            (definition.configuration_json or {}).get("blocks", []),
            key=lambda entry: (entry.get("sort_index", 0), entry.get("id", 0)),
        )
        generated_blocks: list[tuple[dict, dict[str, object] | None, int]] = []
        next_block_sort_index = 10
        for block in definition_blocks:
            repeat_contexts = self._block_repeat_contexts(
                db,
                tenant_id=tenant_id,
                template_id=template.id,
                template_element_id=template_element.id,
                protocol_date=protocol.protocol_date,
                current_protocol_id=protocol.id,
                block=block,
                legacy_repeat_config=legacy_repeat_config if len(definition_blocks) == 1 else {},
            )
            if not repeat_contexts:
                continue
            for repeat_context in repeat_contexts:
                generated_blocks.append((block, self._with_cycle_tokens(repeat_context, cycle_tokens), next_block_sort_index))
                next_block_sort_index += 10
        show_when_empty = bool((definition.configuration_json or {}).get("show_when_empty", False))
        if not generated_blocks and not show_when_empty:
            return None
        previous_element = self._previous_protocol_element(
            db,
            tenant_id=tenant_id,
            template_element_id=template_element.id,
            protocol_date=protocol.protocol_date,
            current_protocol_id=protocol.id,
        )
        previous_payloads = (
            self._previous_block_payloads(db, protocol_element_id=previous_element.id)
            if previous_element is not None
            else {}
        )
        last_completed_element = self._previous_protocol_element(
            db,
            tenant_id=tenant_id,
            template_element_id=template_element.id,
            protocol_date=protocol.protocol_date,
            current_protocol_id=protocol.id,
            status="abgeschlossen",
        )
        last_completed_list_snapshots = (
            self._previous_completed_block_list_snapshots(db, protocol_element_id=last_completed_element.id)
            if last_completed_element is not None
            else {}
        )
        protocol_element = ProtocolElement(
            protocol_id=protocol.id,
            template_element_id=template_element.id,
            sort_index=sort_index,
            section_name_snapshot=section_title,
            element_title_snapshot=element_title,
            responsible_assignments_snapshot=responsible_assignments,
            responsible_name_display_mode=responsible_name_display_mode,
            section_order_snapshot=sort_index,
            is_required_snapshot=False,
            # Ausblenden aus der Vorlage (0270; vorher ungenutzt und immer TRUE)
            is_visible_snapshot=template_element.is_visible,
            export_visible_snapshot=True,
        )
        db.add(protocol_element)
        db.flush()

        self._materialize_element_blocks(
            db,
            protocol=protocol,
            template=template,
            template_element=template_element,
            definition=definition,
            protocol_element=protocol_element,
            generated_blocks=generated_blocks,
            type_ids=type_ids,
            previous_payloads=previous_payloads,
            last_completed_element=last_completed_element,
            last_completed_list_snapshots=last_completed_list_snapshots,
            todo_visible=todo_visible,
        )
        return protocol_element

    def _materialize_element_blocks(
        self,
        db: Session,
        *,
        protocol: Protocol,
        template: Template,
        template_element: TemplateElement,
        definition: ElementDefinition,
        protocol_element: ProtocolElement,
        generated_blocks: list[tuple[dict, dict[str, object] | None, int]],
        type_ids: dict[str, int],
        previous_payloads: dict,
        last_completed_element: ProtocolElement | None,
        last_completed_list_snapshots: dict,
        todo_visible=None,
    ) -> list[ProtocolElementBlock]:
        """Legt die Blöcke eines Protokoll-Elements an: (Vorlagen-Block, Wiederholungs-Kontext,
        Sortierung) je Eintrag in generated_blocks, inkl. Übernahmen aus dem Vorprotokoll,
        Listen-Snapshots und offenen Todos. Genutzt beim Anlegen des Elements und beim
        nachträglichen Anhaken eines Termins (add_event_block_to_element), damit beide Wege
        dieselben Regeln pro Termin anwenden."""
        tenant_id = protocol.tenant_id
        text_type_id = type_ids.get("text")
        todo_type_id = type_ids.get("todo")
        display_type_id = type_ids.get("display")
        static_text_type_id = type_ids.get("static_text")
        form_type_id = type_ids.get("form")
        event_list_type_id = type_ids.get("event_list")
        bullet_list_type_id = type_ids.get("bullet_list")
        attendance_type_id = type_ids.get("attendance")
        session_date_type_id = type_ids.get("session_date")
        matrix_type_id = type_ids.get("matrix")
        image_type_id = type_ids.get("image")
        entry_exit_type_id = type_ids.get("entry_exit")
        legacy_repeat_config = template_element.configuration_json or {}
        created_blocks: list[ProtocolElementBlock] = []
        for block, repeat_context, resolved_sort_index in generated_blocks:
            block_config = dict(block.get("configuration_json") or {})
            behavior = resolve_block_behavior(template_element.configuration_json, block)
            carry_from_last_protocol = bool(behavior["copy_from_last_protocol"])
            repeat_source_type = str(repeat_context.get("source_type") or "") if repeat_context else ""
            repeat_source_id_raw = repeat_context.get("source_id") if repeat_context else None
            try:
                repeat_source_id = int(repeat_source_id_raw) if repeat_source_id_raw is not None else None
            except (TypeError, ValueError):
                repeat_source_id = None
            previous_payload = previous_payloads.get(
                self._payload_key(
                    source_sort_index=block["sort_index"],
                    repeat_source_type=repeat_source_type or None,
                    repeat_source_id=repeat_source_id,
                ),
                {},
            )
            last_completed_payload = last_completed_list_snapshots.get(
                self._payload_key(
                    source_sort_index=block["sort_index"],
                    repeat_source_type=repeat_source_type or None,
                    repeat_source_id=repeat_source_id,
                ),
                {},
            )
            carried_text = previous_payload.get("text_content") if carry_from_last_protocol else None
            rendered_default_content = self._render_context_text(block.get("default_content"), repeat_context) or ""
            protocol_block = ProtocolElementBlock(
                protocol_element_id=protocol_element.id,
                template_element_block_id=None,
                element_definition_id=definition.id,
                element_type_id=block["element_type_id"],
                render_type_id=block["render_type_id"],
                title_snapshot=self._render_context_text(block["title"], repeat_context) or block["title"],
                display_title_snapshot=self._render_context_text(block.get("title"), repeat_context),
                description_snapshot=self._render_context_text(block.get("description"), repeat_context),
                block_title_snapshot=self._render_context_text(block.get("block_title"), repeat_context),
                is_editable_snapshot=behavior["is_editable"],
                allows_multiple_values_snapshot=block.get("allows_multiple_values", False),
                sort_index=resolved_sort_index,
                render_order=resolved_sort_index,
                is_required_snapshot=False,
                is_visible_snapshot=behavior["is_visible"],
                export_visible_snapshot=behavior["export_visible"],
                configuration_snapshot_json={
                    **block_config,
                    "title_as_subtitle": behavior["title_as_subtitle"],
                    "default_content": self._render_context_text(block.get("default_content"), repeat_context),
                    "copy_from_last_protocol": carry_from_last_protocol,
                    "left_column_heading": block_config.get("left_column_heading") or legacy_repeat_config.get("left_column_heading"),
                    "value_column_heading": block_config.get("value_column_heading") or legacy_repeat_config.get("value_column_heading"),
                    "repeat_context": (repeat_context or {}).get("tokens", {}),
                    "source_sort_index": block["sort_index"],
                    # Stabiler Anker des Definitions-Blocks (1.17, L4: Lesekreise aus Matrizen)
                    "source_block_id": block.get("id"),
                    "repeat_source_type": repeat_source_type or None,
                    "repeat_source_id": repeat_source_id,
                    "repeat_source_label": (repeat_context or {}).get("source_label"),
                },
            )
            db.add(protocol_block)
            db.flush()
            created_blocks.append(protocol_block)

            if block["element_type_id"] == text_type_id:
                db.add(
                    ProtocolText(
                        protocol_element_block_id=protocol_block.id,
                        content=carried_text if carried_text is not None else rendered_default_content,
                    )
                )
            elif block["element_type_id"] == static_text_type_id:
                db.add(
                    ProtocolText(
                        protocol_element_block_id=protocol_block.id,
                        content=carried_text if carried_text is not None else rendered_default_content,
                    )
                )
            elif block["element_type_id"] == display_type_id:
                db.add(
                    ProtocolDisplaySnapshot(
                        protocol_element_block_id=protocol_block.id,
                        source_type=None,
                        source_id=None,
                        compiled_text=None,
                        snapshot_json={},
                    )
                )
            elif block["element_type_id"] == image_type_id and carry_from_last_protocol:
                for prev_img in previous_payload.get("images", []):
                    db.add(ProtocolImage(
                        protocol_element_block_id=protocol_block.id,
                        stored_file_id=prev_img.stored_file_id,
                        sort_index=prev_img.sort_index,
                        title=prev_img.title,
                        caption=prev_img.caption,
                    ))
            elif block["element_type_id"] == bullet_list_type_id:
                protocol_block.configuration_snapshot_json = {
                    **(protocol_block.configuration_snapshot_json or {}),
                    "bullet_items": [],
                }
                db.add(protocol_block)
            elif block["element_type_id"] == form_type_id:
                _form_cfg = protocol_block.configuration_snapshot_json or {}
                linked_list_id = self._coerce_optional_int(_form_cfg.get("linked_list_id"))
                _form_raw_rows = _form_cfg.get("rows") or []
                field_rows = (
                    []
                    if linked_list_id
                    else [self._transform_field_row(row, repeat_context=repeat_context) for row in _form_raw_rows]
                )
                _last_completed_rows = last_completed_payload.get("rows") or []
                _last_completed_rows_by_entry = {
                    row["linked_list_entry_id"]: row.get("list_snapshot")
                    for row in _last_completed_rows
                    if isinstance(row, dict) and row.get("linked_list_entry_id") is not None
                }
                for _field_row in field_rows:
                    if _field_row.get("linked_list_id") and _field_row.get("linked_list_entry_id"):
                        _live_row_snapshot = list_snapshot_service.compute_row_list_snapshot_for_protocol(
                            db,
                            list_definition_id=_field_row["linked_list_id"],
                            list_entry_id=_field_row["linked_list_entry_id"],
                            tenant_id=tenant_id,
                            value_source=_field_row.get("value_source"),
                            protocol=protocol,
                        )
                        _field_row["list_snapshot"] = list_snapshot_service.tag_initial_row_snapshot(
                            _live_row_snapshot,
                            _last_completed_rows_by_entry.get(_field_row["linked_list_entry_id"]),
                            # Only tag against a real prior baseline: with no last-completed
                            # protocol at all (the very first protocol for this template),
                            # there's nothing to have changed relative to - see
                            # tag_initial_list_entries call below for the whole-list case.
                            track_changes_active=protocol.track_changes_enabled and last_completed_element is not None,
                        )
                _whole_list_snapshot = (
                    list_snapshot_service.compute_whole_list_snapshot(db, linked_list_id, tenant_id) if linked_list_id else None
                )
                if _whole_list_snapshot is not None:
                    _last_completed_whole = last_completed_payload.get("list_snapshot")
                    _last_completed_entries = (
                        _last_completed_whole.get("entries")
                        if isinstance(_last_completed_whole, dict)
                        else None
                    )
                    _whole_list_snapshot["entries"] = list_snapshot_service.tag_initial_list_entries(
                        _whole_list_snapshot["entries"],
                        _last_completed_entries,
                        # Gate on an actual recorded snapshot existing for THIS block, not
                        # just on a last-completed protocol existing: a protocol completed
                        # before the list_snapshot feature shipped has no 'list_snapshot' on
                        # its blocks at all, which looks identical to "never captured" - if
                        # we tagged against that, every entry would come back "added" against
                        # a baseline that was simply never recorded, not one that was empty.
                        track_changes_active=protocol.track_changes_enabled and _last_completed_whole is not None,
                    )
                protocol_block.configuration_snapshot_json = {
                    **(protocol_block.configuration_snapshot_json or {}),
                    "linked_list_id": linked_list_id,
                    "rows": field_rows,
                    **({"list_snapshot": _whole_list_snapshot} if _whole_list_snapshot is not None else {}),
                }
                db.add(protocol_block)
            elif block["element_type_id"] == matrix_type_id:
                _matrix_cfg = protocol_block.configuration_snapshot_json or {}
                # Definitionen liegen im aktuellen Schema vor (Migration 0113, element_config.py).
                _raw_rows = _matrix_cfg.get("rows") or []
                _raw_columns = _matrix_cfg.get("columns") or []

                matrix_rows = [
                    {
                        "id": row.get("id"),
                        "label": self._render_context_text(row.get("label") or "Feld", repeat_context) or "Feld",
                        "row_type": str(row.get("row_type") or "text"),
                        "locked_in_protocol": bool(row.get("locked_in_protocol", False)),
                        "sort_index": row.get("sort_index"),
                        "row_config": row.get("row_config") if isinstance(row.get("row_config"), dict) else {},
                        "auto_source_field": row.get("auto_source_field"),
                        # Für den Dokument-Export (Provider) beibehalten
                        "template_value": self._render_context_text(row.get("template_value") or "", repeat_context) or "",
                        "template_participant_id": self._coerce_optional_int(row.get("template_participant_id")),
                        "template_participant_ids": self._coerce_int_list(row.get("template_participant_ids")),
                        "template_event_id": self._coerce_optional_int(row.get("template_event_id")),
                    }
                    for row in _raw_rows
                ]

                _auto_source = _matrix_cfg.get("auto_source") if isinstance(_matrix_cfg.get("auto_source"), dict) else None

                _matrix_mode = _matrix_cfg.get("mode") or "manual"
                if _matrix_mode == "auto" and isinstance(_auto_source, dict) and _auto_source.get("type") == "list":
                    _list_id = int(_auto_source.get("list_id") or 0)
                    # Defense in depth: ElementDefinitionService._validate_linked_lists
                    # already rejects a cross-tenant auto_source.list_id at definition
                    # save time, but re-check tenant ownership here too rather than
                    # trusting the stored configuration_json alone.
                    _auto_list_def = db.get(ListDefinition, _list_id) if _list_id else None
                    _list_entries = (
                        list(db.scalars(
                            select(ListEntry)
                            .where(ListEntry.list_definition_id == _list_id)
                            .order_by(ListEntry.sort_index.asc(), ListEntry.id.asc())
                        ))
                        if _auto_list_def is not None and _auto_list_def.tenant_id == tenant_id
                        else []
                    )
                    matrix_columns = []
                    # Spaltentitel aus der Spalte mit der Rolle «Bezeichnung» (Text), Zellwerte
                    # aus der Spalte, die die Matrix-Zeile als Quelle nennt (Spalten-Key, 0186)
                    _label_column = list_columns.label_column(_auto_list_def)
                    _row_sources = {
                        str(_row.get("id") or ""): list_columns.resolve_column(_auto_list_def, _row.get("auto_source_field"))
                        for _row in matrix_rows
                    }
                    _yes = "Ja"
                    if any(c is not None and c.value_type == field_values.BOOLEAN for c in _row_sources.values()):
                        from app.documents.strings import strings_for
                        from app.services.tenant_locale import default_language_for

                        _yes = strings_for(default_language_for(db, tenant_id)).get("fieldValue.yes", "Ja")
                    for _idx, _entry in enumerate(_list_entries):
                        _label_value = list_columns.get_value(_entry, _label_column)
                        # Spaltentitel: Text der Bezeichnungsspalte; Zahl/Datum/Auswahl formatiert
                        # (Personen/Termine wie bisher nicht, die bräuchten Namen)
                        _title = (
                            list_columns.text_of(_label_value, _label_column) if _label_column is not None
                            and _label_column.value_type in field_values.SCALAR_TYPES else ""
                        ) or f"Eintrag {_entry.id}"
                        _row_values: dict = {}
                        for _row in matrix_rows:
                            _row_id = str(_row.get("id") or "")
                            _source_column = _row_sources.get(_row_id)
                            if _source_column is not None:
                                _row_values[_row_id] = _matrix_auto_cell_value(_row, list_columns.get_value(_entry, _source_column), _source_column, yes=_yes)
                        matrix_columns.append({
                            "id": f"gen-l-{_entry.id}",
                            "title": _title,
                            "sort_index": (_idx + 1) * 10,
                            "event_tag_filter": None,
                            "row_values": _row_values,
                        })
                else:
                    matrix_columns = [
                        {
                            "id": column.get("id"),
                            "title": self._render_context_text(column.get("title") or "", repeat_context) or "",
                            "title_placeholder": column.get("title_placeholder"),
                            "event_tag_filter": column.get("event_tag_filter"),
                            "sort_index": column.get("sort_index"),
                            "row_values": _matrix_build_row_values(column, matrix_rows),
                        }
                        for column in _raw_columns
                    ]

                protocol_block.configuration_snapshot_json = {
                    **_matrix_cfg,
                    "block_kind": "matrix",
                    "mode": _matrix_cfg.get("mode") or "manual",
                    "allow_column_management": bool(_matrix_cfg.get("allow_column_management", False)),
                    "auto_source": _auto_source,
                    "rows": matrix_rows,
                    "columns": matrix_columns,
                }
                db.add(protocol_block)
            elif block["element_type_id"] == attendance_type_id:
                # Zusätzlich zur Vorlage (exclude_from_attendance) pro Block ausgeblendete Personen.
                excluded_ids = set(self._coerce_int_list(block_config.get("attendance_excluded_participant_ids")))
                participants = list(
                    db.execute(
                        select(Participant)
                        .join(TemplateParticipant, TemplateParticipant.participant_id == Participant.id)
                        .where(
                            TemplateParticipant.template_id == template.id,
                            TemplateParticipant.exclude_from_attendance.is_(False),
                            participant_eligible_on(protocol.protocol_date),
                        )
                        .order_by(Participant.display_name.asc(), Participant.id.asc())
                    ).scalars()
                )
                protocol_block.configuration_snapshot_json = {
                    **(protocol_block.configuration_snapshot_json or {}),
                    "attendance_entries": [
                        {
                            "participant_id": participant.id,
                            "participant_name": participant.display_name,
                            "status": "absent",
                        }
                        for participant in participants
                        if participant.id not in excluded_ids
                    ],
                }
                db.add(protocol_block)
            elif block["element_type_id"] == entry_exit_type_id:
                protocol_block.configuration_snapshot_json = {
                    **(protocol_block.configuration_snapshot_json or {}),
                    "entries": self._entry_exit_entries(
                        db,
                        tenant_id=tenant_id,
                        template_id=template.id,
                        protocol_date=protocol.protocol_date,
                        current_protocol_id=protocol.id,
                        block_config=block_config,
                    ),
                }
                db.add(protocol_block)
            elif block["element_type_id"] == session_date_type_id:
                next_event = db.get(Event, template.next_event_id) if template.next_event_id else None
                # Ist der «nächste» Termin die Sitzung dieses Protokolls selbst (Folgeprotokoll),
                # ist die nächste Sitzung noch offen: nur Bezeichnung und Tag übernehmen.
                upcoming = next_event if next_event is not None and next_event.id != protocol.event_id else None
                protocol_block.configuration_snapshot_json = {
                    **(protocol_block.configuration_snapshot_json or {}),
                    "selected_date": upcoming.event_date.isoformat() if upcoming else None,
                    "selected_time": upcoming.start_time.strftime("%H:%M") if upcoming and upcoming.start_time else None,
                    "session_label": next_event.title if label_shown_everywhere(next_event) else "Nächste Sitzung",  # K6
                    "session_tag": next_event.tag if next_event else "next_session",
                }
                db.add(protocol_block)
            elif block["element_type_id"] == event_list_type_id:
                protocol_block.configuration_snapshot_json = {
                    **(protocol_block.configuration_snapshot_json or {}),
                    "event_gray_past": bool((protocol_block.configuration_snapshot_json or {}).get("event_gray_past", True)),
                    "event_allow_end_date": bool((protocol_block.configuration_snapshot_json or {}).get("event_allow_end_date", False)),
                }
                db.add(protocol_block)

            if block["element_type_id"] == todo_type_id:
                open_todos = self._open_todos_for_template_block(
                    db,
                    tenant_id=tenant_id,
                    template_id=template.id,
                    template_element_id=template_element.id,
                    block_sort_index=block["sort_index"],
                    protocol_date=protocol.protocol_date,
                    current_protocol_id=protocol.id,
                    repeat_source_type=repeat_source_type or None,
                    repeat_source_id=repeat_source_id,
                    assignee_participant_id=self._coerce_optional_int(block_config.get("todo_assignee_participant_id")),
                )
                if todo_visible is not None:
                    # Pendenzen-Rest 1.14: nur übernehmen, was die anlegende Person sehen darf;
                    # sonst neutraler Hinweis am Block (ohne Anzahl, ohne Inhalt)
                    visible = [todo for todo in open_todos if todo_visible(todo.id)]
                    if len(visible) < len(open_todos):
                        protocol_block.configuration_snapshot_json = {
                            **(protocol_block.configuration_snapshot_json or {}),
                            "predecessor_todos_hidden": True,
                        }
                        db.add(protocol_block)
                    open_todos = visible
                next_sort_index = 0
                for open_todo in open_todos:
                    copied = ProtocolTodo(
                        protocol_element_block_id=protocol_block.id,
                        sort_index=next_sort_index,
                        task=open_todo.task,
                        assigned_user_id=open_todo.assigned_user_id,
                        assigned_participant_id=open_todo.assigned_participant_id,
                        todo_status_id=open_todo.todo_status_id,
                        due_date=open_todo.due_date,
                        due_event_id=open_todo.due_event_id,
                        due_marker=open_todo.due_marker,
                        completed_at=open_todo.completed_at,
                        reference_link=open_todo.reference_link,
                        created_by=open_todo.created_by,
                    )
                    db.add(copied)
                    if todo_collective_service.is_parent(open_todo):
                        # Nutzerentscheid 9.12.2026: Sammelpendenz mit allen Personen übernehmen,
                        # der Status jeder Person bleibt erhalten
                        todo_collective_service.copy_members(db, open_todo, copied)
                    next_sort_index += 10
        return created_blocks

    def _maybe_auto_create_next_protocol(self, db: Session, protocol: Protocol) -> None:
        template = db.get(Template, protocol.template_id)
        if template is None or not bool(template.auto_create_next_protocol):
            return
        if template.next_event_id is None:
            return
        followup_template = template
        session_date_blocks = list(
            db.scalars(
                select(ProtocolElementBlock)
                .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
                .where(ProtocolElement.protocol_id == protocol.id)
                .order_by(ProtocolElement.sort_index.asc(), ProtocolElementBlock.sort_index.asc())
            )
        )
        for block in session_date_blocks:
            config = block.configuration_snapshot_json or {}
            if config.get("block_kind") != "session_date":
                continue
            raw_followup_template_id = config.get("followup_template_id")
            if raw_followup_template_id is None:
                break
            # The editor stores the client-facing public UUID; older configs may still
            # hold the internal integer id.
            candidate_template_id: int | None
            try:
                candidate_template_id = public_id_service.resolve_internal_id(
                    db, Template, uuid.UUID(str(raw_followup_template_id)), tenant_id=protocol.tenant_id
                )
            except ValueError:
                try:
                    candidate_template_id = int(raw_followup_template_id)
                except (TypeError, ValueError):
                    break
            candidate_template = db.get(Template, candidate_template_id) if candidate_template_id is not None else None
            if candidate_template is not None and candidate_template.tenant_id == protocol.tenant_id:
                followup_template = candidate_template
            break
        next_event = db.get(Event, template.next_event_id)
        if next_event is None or next_event.event_date is None:
            return
        if next_event.event_date <= protocol.protocol_date:
            return

        existing_protocol_id = db.scalar(
            select(Protocol.id)
            .where(
                Protocol.tenant_id == protocol.tenant_id,
                Protocol.template_id == followup_template.id,
                or_(
                    Protocol.event_id == next_event.id,
                    Protocol.protocol_date == next_event.event_date,
                ),
            )
            .limit(1)
        )
        if existing_protocol_id is not None:
            return

        self.create_from_template(
            db,
            ProtocolCreateFromTemplate(
                # create_from_template expects client-facing public UUIDs and resolves
                # them back to internal ids itself.
                template_id=followup_template.public_id,
                protocol_date=next_event.event_date,
                event_id=next_event.public_id,
            ),
            tenant_id=protocol.tenant_id,
            # Verfasser bleibt sichtbar wie bisher, zählt aber nicht als schreibend (E2): fürs
            # Vier-Augen-Prinzip gilt nur, wer im Folgeprotokoll tatsächlich Inhalt schreibt.
            created_by=protocol.created_by,
            creator_is_writer=False,
        )
        refreshed_template = db.get(Template, template.id)
        if refreshed_template is not None and protocol.event_id:
            refreshed_template.last_event_id = protocol.event_id
            db.add(refreshed_template)
            db.commit()

    def _freeze_responsible_titles(self, db: Session, protocol_id: int, tenant_id: int, *, commit: bool = True) -> None:
        """Called right when a protocol transitions to abgeschlossen: resolves each
        list-linked responsible name one last time and bakes it into section_name_snapshot
        for good, so it keeps showing what the user last saw instead of reverting to the
        stale value from protocol-creation time."""
        elements = db.scalars(
            select(ProtocolElement).where(
                ProtocolElement.protocol_id == protocol_id,
                ProtocolElement.responsible_assignments_snapshot.is_not(None),
            )
        ).all()
        titled_elements = [element for element in elements if element.element_title_snapshot]
        labels_by_element_id = resolve_responsible_labels_batch(db, titled_elements, tenant_id)

        changed = False
        for element in titled_elements:
            label = labels_by_element_id.get(element.id, "")
            element.section_name_snapshot = f"{element.element_title_snapshot} ({label})" if label else element.element_title_snapshot
            db.add(element)
            changed = True
        if changed:
            if commit:
                db.commit()
            else:
                db.flush()

    def _clear_tracked_changes(self, db: Session, protocol_id: int, *, commit: bool = True) -> None:
        """Called once at vorbereitet -> durchgefuehrt (mirrors _freeze_responsible_titles):
        this is the point where every track-changes mark ever made on this protocol -
        regardless of the toggle's on/off history - permanently disappears. Todos created
        during tracking and then deleted before this point never had a pending_delete row
        (they hard-delete immediately, see ProtocolTodoService.delete_todo); anything still
        pending_delete here is a pre-existing todo that really gets removed only now."""
        todos = db.scalars(
            select(ProtocolTodo)
            .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolTodo.protocol_element_block_id)
            .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
            # Kinder einer Sammelpendenz gehen mit der Eltern-Pendenz (ON DELETE CASCADE)
            .where(ProtocolElement.protocol_id == protocol_id, ProtocolTodo.parent_id.is_(None))
        ).all()
        for todo in todos:
            if todo.pending_delete:
                db.delete(todo)
            elif todo.tracked_change is not None or todo.tracked_change_before_json is not None:
                todo.tracked_change = None
                todo.tracked_change_before_json = None
                db.add(todo)

        texts = db.scalars(
            select(ProtocolText)
            .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolText.protocol_element_block_id)
            .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
            .where(ProtocolElement.protocol_id == protocol_id)
        ).all()
        for protocol_text in texts:
            if protocol_text.tracked_dirty or protocol_text.tracked_baseline_content is not None:
                protocol_text.tracked_dirty = False
                protocol_text.tracked_baseline_content = None
                db.add(protocol_text)

        if commit:
            db.commit()
        else:
            db.flush()
        list_snapshot_service.clear_tracked_changes_for_protocol(db, protocol_id, commit=commit)

    # Full lifecycle in order. Verified against the DB's own
    # ck_protocol_status CHECK constraint (see models/entities.py) - these are the only
    # four values a protocol.status can ever hold.
    _STATUS_ORDER = ["geplant", "vorbereitet", "durchgeführt", "abgeschlossen"]

    def _validate_status_transition(self, previous_status: str, new_status: str) -> None:
        """Rejects anything that isn't a real state-machine move. Design decision (see audit
        finding "Statusübergänge sind keine validierte Zustandsmaschine"): forward jumps of
        more than one stage ARE legitimate here - word_import_service.commit() deliberately
        creates a protocol and takes it straight from 'geplant' to 'abgeschlossen' for
        historical imports, and the frontend's own step-by-step buttons are just the single-
        step special case of the same forward move. So forward skips are allowed, but
        _run_status_transition_hooks below replays every intermediate stage's hook (in
        particular _clear_tracked_changes) so a skip can no longer leave stale tracked-change
        markers behind the way the un-validated string field used to. Backward moves are only
        ever issued by the single-step /protocols/{id}/revert-status endpoint (see
        api/routes/protocols.py _PREVIOUS_STATUS) - no caller anywhere needs to jump back more
        than one stage, so that direction is rejected with 409 instead of silently allowed."""
        if previous_status not in self._STATUS_ORDER or new_status not in self._STATUS_ORDER:
            raise HTTPException(status_code=400, detail=f"Unknown protocol status '{new_status}'")
        prev_idx = self._STATUS_ORDER.index(previous_status)
        new_idx = self._STATUS_ORDER.index(new_status)
        if new_idx < prev_idx - 1:
            raise HTTPException(
                status_code=409,
                detail=f"Cannot move protocol status from '{previous_status}' back to '{new_status}' in one step",
            )

    def _run_status_transition_hooks(
        self, db: Session, protocol_id: int, previous_status: str, updated, *, notify_actor_id: int | None = None, notify_todos: bool = False,
    ):
        """Replays every stage-change hook between previous_status and updated.status, in
        order - so a validated forward skip (e.g. geplant -> abgeschlossen for Word-Import)
        still fires every hook a step-by-step transition would have fired instead of silently
        skipping them. Backward moves only discard the todo snapshot when leaving
        abgeschlossen; everything else frozen is reused as-is.

        The status change itself (already applied via repository.update(..., commit=False))
        and every hook below run uncommitted until the single db.commit() at the end, so a
        failure mid-sequence rolls back the whole transition instead of leaving the protocol
        with a new status but an incomplete freeze. _maybe_auto_create_next_protocol is a
        best-effort follow-up outside that atomic unit - its own failure shouldn't undo an
        already-successful, already-committed status transition."""
        prev_idx = self._STATUS_ORDER.index(previous_status)
        new_idx = self._STATUS_ORDER.index(updated.status)
        crossed_into_abgeschlossen = False
        if new_idx > prev_idx:
            # Veröffentlichung (K9-Zusatz): bei jedem Schritt Richtung Abschluss den Inhalt neu prüfen
            # und bei Inhalt über «öffentlich» mit Audit und Hinweis zurückziehen - vor apply_at_close,
            # dessen Mindeststufe sonst still über den Trigger zurückzöge. Gilt für alle Protokolle.
            from app.services import publication

            publication.withdraw_for_content(db, updated, actor_user_id=notify_actor_id)
            for idx in range(prev_idx, new_idx):
                stage_from, stage_to = self._STATUS_ORDER[idx], self._STATUS_ORDER[idx + 1]
                if stage_from == "vorbereitet" and stage_to == "durchgeführt":
                    self._clear_tracked_changes(db, protocol_id, commit=False)
                    # Wartende Anliegen mit diesem Zielprotokoll gehören ab jetzt fest dazu.
                    from app.services.agenda_item_service import AgendaItemService

                    AgendaItemService().bind_to_protocol(db, updated)
                if stage_to == "abgeschlossen":
                    # Korrekturweg (Datenschutz-Audit F): nach Zurückstufen und Ändern verschwinden
                    # die Änderungsmarkierungen samt alter Fassung (Baseline) und die PDFs des
                    # früheren Abschlusses. Beim ersten Abschluss ist beides schon leer.
                    self._clear_tracked_changes(db, protocol_id, commit=False)
                    from app.documents.service import supersede_closed_exports

                    supersede_closed_exports(db, updated)
                    # Klassifizierung (K3): Mindeststufe aus dem Inhalt mit dem Abschluss festlegen
                    from app.services import protocol_classification

                    protocol_classification.apply_at_close(db, updated)
                    self._freeze_responsible_titles(db, protocol_id, updated.tenant_id, commit=False)
                    list_snapshot_service.freeze_list_snapshots_for_protocol(db, protocol_id, updated.tenant_id, commit=False)
                    from app.services import people_block_service

                    people_block_service.freeze_for_protocol(db, updated)
                    # Todos bleiben danach live bearbeitbar - das Protokoll selbst zeigt ab
                    # jetzt diese Momentaufnahme (siehe ProtocolTodoService.frozen_snapshot).
                    updated.todos_snapshot_json = ProtocolTodoService().build_protocol_snapshot(db, updated)
                    db.add(updated)
                    crossed_into_abgeschlossen = True
                    # Benachrichtigungen (app/notifications/todos.py): offene Aufgaben dieses
                    # Protokolls gehen erst jetzt an die Verantwortlichen - in derselben
                    # Transaktion. Nur beim Abschluss durch eine Person, nicht beim Word-Import
                    # historischer Protokolle.
                    if notify_todos:
                        from app.notifications import todos as todo_notifications

                        todo_notifications.on_protocol_closed(db, protocol_id, actor_user_id=notify_actor_id)
                        # Anwesenheitsbussen sind erst mit dem Abschluss verbindlich (Mail «Busse erhalten»)
                        from app.notifications import fines as fine_notifications

                        fine_notifications.on_protocol_closed(db, updated)
        elif new_idx < prev_idx and previous_status == "abgeschlossen":
            # Zurücksetzen verwirft die Momentaufnahme (das Frontend warnt davor): das
            # Protokoll zeigt wieder die Live-Todos, inkl. aller Änderungen seit Abschluss.
            updated.todos_snapshot_json = None
            db.add(updated)
        if updated.status == "abgeschlossen" or previous_status == "abgeschlossen":
            # Anwesenheit des Termins mit dem Protokoll abschliessen bzw. wieder öffnen (1.16)
            from app.services import event_attendance_service

            event_attendance_service.on_protocol_status(db, updated, previous_status, updated.status)
            if crossed_into_abgeschlossen:
                # Lesekreise aus Matrizen (1.17, L4): erst abgleichen, dann einfrieren - die neu
                # Eingeteilten lesen das Protokoll, das die Einteilung festlegt
                from app.services import circle_source_matrix

                circle_source_matrix.on_protocol_closed(db, updated, actor_user_id=notify_actor_id)
            # Lesekreis mit Liste beim Abschluss einfrieren bzw. beim Wiedereröffnen freigeben (1.16, L2)
            from app.services import circle_freeze

            circle_freeze.on_protocol_status(db, updated, previous_status, updated.status, actor_user_id=notify_actor_id)
        try:
            db.commit()
        except Exception:
            db.rollback()
            raise
        if crossed_into_abgeschlossen:
            tenant_id = updated.tenant_id
            try:
                self._maybe_auto_create_next_protocol(db, updated)
            except Exception as exc:  # noqa: BLE001 - Nachlauf nach dem festgeschriebenen Abschluss
                # Der Abschluss steht schon (commit oben): ein Folgeprotokoll, das sich nicht anlegen lässt
                # (keine Nummer ableitbar, Kollision ...), darf ihn nicht als Fehler melden - sonst fehlen
                # Audit, PDF-Auftrag und Live-Meldung des Abschlusses. Der Fehler geht ins Fehlerprotokoll.
                db.rollback()
                from app.core.error_log import record_system_error

                record_system_error(db, exc=exc, tenant_id=tenant_id, actor_user_id=notify_actor_id)
        return self.repository.get(db, protocol_id) or updated

    def update_protocol(self, db: Session, protocol_id: int, payload: ProtocolUpdate, *, actor_user_id: int | None = None, notify_todos: bool = False):
        protocol = self.repository.get(db, protocol_id)
        if protocol is None:
            return None
        previous_status = protocol.status
        previous_protocol_date = protocol.protocol_date
        values = payload.model_dump(exclude_unset=True)
        # Concurrency precondition consumed by the route; it is not a database column.
        values.pop("expected_session_notes", None)
        # event_id arrives as a public UUID - resolve to an internal id, scoped to this
        # protocol's tenant, before it's used as a raw FK value below.
        if values.get("event_id") is not None:
            # event_id is client-supplied - without this check a writer could re-link an
            # existing protocol to another tenant's Event (see create_from_template above).
            resolved_event_id = public_id_service.resolve_internal_id(db, Event, values["event_id"], tenant_id=protocol.tenant_id)
            if resolved_event_id is None:
                raise ValueError("Event does not belong to current tenant")
            values["event_id"] = resolved_event_id
            if resolved_event_id != protocol.event_id and db.scalar(select(Protocol.id).where(
                Protocol.event_id == resolved_event_id, Protocol.template_id == protocol.template_id, Protocol.id != protocol.id,
            ).limit(1)) is not None:
                # Höchstens ein Protokoll je Sitzungsvorlage und Termin (1.16, Q4)
                raise ValueError("Event already has a protocol of this template")
        elif "event_id" in values:
            # Jedes Protokoll gehört zu einem Termin (1.16, Q4): «kein Termin» ist keine Änderung
            values.pop("event_id")
        new_status = values.get("status")
        if new_status is not None and new_status != previous_status:
            self._validate_status_transition(previous_status, new_status)
        if not values:
            return protocol
        has_status_transition = new_status is not None and new_status != previous_status
        # Vor dem Einfrieren auch ohne vorheriges Öffnen die aktuellen Mitgliedschaften sichern.
        if has_status_transition and new_status == "abgeschlossen":
            protocol.protocol_date = values.get("protocol_date", protocol.protocol_date)
            self.refresh_membership_blocks(db, protocol_id, commit=False, persist_attendance=True)
        updated = self.repository.update(db, protocol, values, commit=not has_status_transition)
        if has_status_transition:
            updated = self._run_status_transition_hooks(
                db, protocol_id, previous_status, updated, notify_actor_id=actor_user_id, notify_todos=notify_todos,
            )
        # D4, 2026-08-16: protocol_date is freely editable via PATCH, but until this fix
        # nothing re-derived protocol_number/title or cascaded to siblings for the new date -
        # the "number follows date rank" invariant b432393 established for imports broke
        # again the moment someone manually moved a protocol's date. "protocol_number" in
        # values is an explicit manual override in the SAME request (mirrors
        # create_from_template's payload.protocol_number convention) and skips this, same as
        # an already-frozen protocol (never renumbered, see _renumber_later_siblings).
        new_date = values.get("protocol_date")
        if (
            new_date is not None
            and new_date != previous_protocol_date
            and updated.status != "abgeschlossen"
            and "protocol_number" not in values
        ):
            self._renumber_for_date_change(db, updated)
        if new_date is not None and new_date != previous_protocol_date and "event_id" not in values:
            self._move_event_with_protocol(db, updated, previous_protocol_date)
        return updated

    def _move_event_with_protocol(self, db: Session, protocol: Protocol, previous_date: date) -> None:
        """Datum: der Termin führt, eine Angabe statt zwei (1.16, Konzept 3.1). Ein Termin, der nur
        dieses Protokoll trägt und noch am alten Datum steht, wandert mit (Zyklen und Rückmeldungen wie
        beim Verschieben im Termin-Dialog). Termine mit weiteren Protokollen bleiben unverändert."""
        event = db.get(Event, protocol.event_id)
        if event is None or event.event_date != previous_date or event.attendance_closed_at is not None:
            return
        if db.scalar(select(Protocol.id).where(Protocol.event_id == event.id, Protocol.id != protocol.id).limit(1)) is not None:
            return
        from app.schemas.event import EventUpdate
        from app.services.event_service import EventService

        changes: dict = {"event_date": protocol.protocol_date}
        if event.event_end_date is not None:
            changes["event_end_date"] = event.event_end_date + (protocol.protocol_date - previous_date)
        EventService().update_event(db, event.id, EventUpdate(**changes))

    def _renumber_for_date_change(self, db: Session, protocol: Protocol) -> None:
        """Re-derives protocol.protocol_number/title for their new protocol_date and cascades
        the shift to later, still-open siblings, mirroring create_from_template's
        auto-numbering (see update_protocol's call site for why/when this runs)."""
        from app.models import CycleConfig

        template = db.get(Template, protocol.template_id)
        if template is None or (not template.protocol_number_pattern and not template.title_pattern):
            return
        lock_protocol_numbering(db, template.id)
        cycle_cfg = db.get(CycleConfig, template.cycle_config_id) if template.cycle_config_id else None
        reset_month = cycle_cfg.reset_month if cycle_cfg else 12
        reset_day = cycle_cfg.reset_day if cycle_cfg else 31

        self._renumber_later_siblings(
            db, tenant_id=protocol.tenant_id, template=template, protocol_date=protocol.protocol_date,
            reset_month=reset_month, reset_day=reset_day,
        )
        counts = self._sequence_counts(
            db, tenant_id=protocol.tenant_id, template_id=template.id, protocol_date=protocol.protocol_date,
            reset_month=reset_month, reset_day=reset_day, exclude_protocol_id=protocol.id,
        )
        if template.protocol_number_pattern:
            candidate = self._format_pattern(template.protocol_number_pattern, counts=counts, protocol_date=protocol.protocol_date,
                                             template_name=template.name)
            if candidate and candidate != protocol.protocol_number:
                collision = db.scalar(
                    select(Protocol.id).where(
                        Protocol.tenant_id == protocol.tenant_id, Protocol.protocol_number == candidate, Protocol.id != protocol.id
                    )
                )
                # Unlike create_from_template's auto-pick, a real collision here just leaves
                # the number as-is rather than retrying with a bumped count - this is a rare
                # edge case (two protocols landing on the same rank after a manual date edit)
                # and the protocol already has a valid, if now slightly out-of-rank, number.
                if not collision:
                    protocol.protocol_number = candidate
        if template.title_pattern:
            candidate_title = self._format_pattern(template.title_pattern, counts=counts, protocol_date=protocol.protocol_date,
                                                   template_name=template.name)
            if candidate_title:
                protocol.title = candidate_title
        db.add(protocol)

    def delete_protocol(self, db: Session, protocol_id: int, *, bypass_freeze_check: bool = False) -> bool:
        """bypass_freeze_check is for internal cleanup only (see
        WordImportService.commit's except-block) - it must never be reachable from a public
        API route. word_import_service.commit() freezes the protocol (status="abgeschlossen",
        committed immediately by _run_status_transition_hooks) before its own later write
        steps (list snapshots, outcome rows) run; if one of those later steps then fails, the
        already-committed, now-broken protocol needs to be deleted for cleanup even though
        it's already frozen - the ordinary get_protocol_or_404_not_frozen guard below would
        otherwise reject that delete with a 409, masking the original error and leaving a
        permanently locked, broken protocol behind."""
        protocol = self.repository.get(db, protocol_id)
        if protocol is None:
            return False
        if not bypass_freeze_check:
            self.get_protocol_or_404_not_frozen(db, protocol_id)
        from app.services.agenda_item_service import AgendaItemService

        AgendaItemService().release_for_deleted_protocol(db, protocol.id)
        self.repository.delete(db, protocol)
        return True

    def _build_event_repeat_form_snapshot(self, db: Session, *, raw_config: dict, repeat_context: dict, tenant_id: int, protocol: Protocol) -> dict:
        """Same rows/value_type transform as create_from_template's form_type_id branch
        (raw ElementDefinition row schema -> runtime schema with text_value/participant_id/
        participant_ids/etc.), for a freshly-added single event-repeat "form" block. There
        is no "last completed protocol" to diff track-changes against here (this block is
        brand new to this protocol), so track_changes_active is always False - equivalent
        to leaving each row/entry untagged."""
        linked_list_id = self._coerce_optional_int(raw_config.get("linked_list_id"))
        raw_rows = raw_config.get("rows") or []
        field_rows = (
            []
            if linked_list_id
            else [self._transform_field_row(row, repeat_context=repeat_context) for row in raw_rows]
        )
        for field_row in field_rows:
            if field_row.get("linked_list_id") and field_row.get("linked_list_entry_id"):
                live_row_snapshot = list_snapshot_service.compute_row_list_snapshot_for_protocol(
                    db,
                    list_definition_id=field_row["linked_list_id"],
                    list_entry_id=field_row["linked_list_entry_id"],
                    tenant_id=tenant_id,
                    value_source=field_row.get("value_source"),
                    protocol=protocol,
                )
                field_row["list_snapshot"] = list_snapshot_service.tag_initial_row_snapshot(
                    live_row_snapshot, None, track_changes_active=False
                )
        whole_list_snapshot = list_snapshot_service.compute_whole_list_snapshot(db, linked_list_id, tenant_id) if linked_list_id else None
        if whole_list_snapshot is not None:
            whole_list_snapshot["entries"] = list_snapshot_service.tag_initial_list_entries(
                whole_list_snapshot["entries"], None, track_changes_active=False
            )
        return {
            "linked_list_id": linked_list_id,
            "rows": field_rows,
            **({"list_snapshot": whole_list_snapshot} if whole_list_snapshot is not None else {}),
        }

    def add_event_block_to_element(
        self,
        db: Session,
        *,
        protocol_element_id: int,
        event_id: int,
        tenant_id: int,
        block_sort_index: int | None = None,
        actor=None,
    ) -> ProtocolElementBlock:
        """Manually add an auto-generated event block to an existing protocol element.
        ``actor``: wie bei create_from_template (ohne Person: Regel für alle Vorlagenleser, E14)."""
        protocol_element = db.get(ProtocolElement, protocol_element_id)
        if protocol_element is None:
            raise ValueError("Protocol element not found")
        protocol = db.get(Protocol, protocol_element.protocol_id)
        if protocol is None or protocol.tenant_id != tenant_id:
            # Both current callers already validate this before calling, but this method
            # offered no defense of its own for a future caller that doesn't (audit
            # finding, 2026-08-25).
            raise ValueError("Protocol element not found")

        event = db.get(Event, event_id)
        if event is None or event.tenant_id != tenant_id:
            # event_id is client-supplied - without this check a writer in one tenant could
            # embed another tenant's Event title/date/description into their own protocol.
            raise ValueError("Event not found")

        # Load element definition from the template element
        if protocol_element.template_element_id is None:
            raise ValueError("Protocol element has no template element")

        template_element = db.get(TemplateElement, protocol_element.template_element_id)
        if template_element is None:
            raise ValueError("Template element not found")

        definition = db.get(ElementDefinition, template_element.element_definition_id)
        if definition is None:
            raise ValueError("Element definition not found")

        blocks = self._create_event_blocks(
            db, protocol=protocol, protocol_element=protocol_element, template_element=template_element,
            definition=definition, event=event, block_sort_index=block_sort_index, actor=actor,
        )
        return blocks[0]

    def add_event_blocks_to_element(
        self, db: Session, *, protocol_element_id: int, event_id: int, tenant_id: int, actor=None
    ) -> list[ProtocolElementBlock]:
        """Termin im Protokoll nachträglich anhaken: legt alle Blöcke an, die das Element pro
        Termin vorsieht - nach denselben Regeln wie beim Anlegen des Protokolls."""
        from app.documents.locking import lock_row

        protocol_element = db.get(ProtocolElement, protocol_element_id)
        protocol = db.get(Protocol, protocol_element.protocol_id) if protocol_element is not None else None
        if protocol_element is None or protocol is None or protocol.tenant_id != tenant_id:
            raise ValueError("Protocol element not found")
        # Elementzeile sperren: die Block-Sortierung (max + 10 * n) ist sonst nicht atomar, zwei
        # gleichzeitig angehakte Termine scheitern an UNIQUE (element, sort_index).
        protocol_element = lock_row(db, protocol_element)
        event = db.get(Event, event_id)
        if event is None or event.tenant_id != tenant_id:
            raise ValueError("Event not found")
        template_element = db.get(TemplateElement, protocol_element.template_element_id) if protocol_element.template_element_id else None
        definition = db.get(ElementDefinition, template_element.element_definition_id) if template_element is not None else None
        if template_element is None or definition is None:
            raise ValueError("Template element not found")
        return self._create_event_blocks(
            db, protocol=protocol, protocol_element=protocol_element, template_element=template_element,
            definition=definition, event=event, block_sort_index=None, actor=actor,
        )

    def _create_event_blocks(
        self,
        db: Session,
        *,
        protocol: Protocol,
        protocol_element: ProtocolElement,
        template_element: TemplateElement,
        definition: ElementDefinition,
        event: Event,
        block_sort_index: int | None,
        actor=None,
    ) -> list[ProtocolElementBlock]:
        """Blöcke eines Termins für ein bestehendes Element. Vorher entstand nur ein Block nach
        der ersten Vorlage und mit vereinfachter Logik (ohne Formular-/Matrix-Aufbau,
        Übernahmen, Zyklus-Platzhalter und offene Todos) - neu angehakte Termine bekamen so
        leere Blöcke. Jetzt derselbe Aufbau wie beim Anlegen (_materialize_element_blocks)."""
        definition_blocks = sorted(
            (definition.configuration_json or {}).get("blocks", []),
            key=lambda entry: (entry.get("sort_index", 0), entry.get("id", 0)),
        )
        legacy_repeat_config = (template_element.configuration_json or {}) if len(definition_blocks) == 1 else {}
        event_templates = []
        for block in definition_blocks:
            block_config = dict(block.get("configuration_json") or {})
            effective = {**legacy_repeat_config, **block_config} if not block_config.get("repeat_source") else block_config
            if str(effective.get("repeat_source") or "") != "event":
                continue
            if block_sort_index is not None and block.get("sort_index") != block_sort_index:
                continue
            event_templates.append(block)
        if not event_templates:
            raise ValueError("No event repeat block template found for this element")

        template = db.get(Template, protocol.template_id)
        if template is None:
            raise ValueError("Template not found")
        event_end_date = event.event_end_date or event.event_date
        date_range = (
            event.event_date.strftime("%d.%m.%Y")
            if event_end_date == event.event_date
            else f"{event.event_date.strftime('%d.%m.%Y')} - {event_end_date.strftime('%d.%m.%Y')}"
        )
        # Wie _event_repeat_contexts, plus Zyklus-Platzhalter wie beim Anlegen
        repeat_context = self._with_cycle_tokens(
            {
                "tokens": {
                    "{title}": event.title or "",
                    "{Titel}": event.title or "",
                    "{description}": event.description or "",
                    "{Beschreibung}": event.description or "",
                    "{event_date}": event.event_date.strftime("%d.%m.%Y"),
                    "{event_end_date}": event_end_date.strftime("%d.%m.%Y"),
                    "{event_date_range}": date_range,
                    "{date}": event.event_date.strftime("%d.%m.%Y"),
                    "{tag}": event.tag or "",
                    "{id}": str(event.id),
                },
                "source_type": "event",
                "source_id": event.id,
                "source_label": event.title or "",
            },
            self._sync_cycle_tokens(db, template, protocol.protocol_date),
        )

        max_sort = db.scalar(
            select(func.max(ProtocolElementBlock.sort_index)).where(ProtocolElementBlock.protocol_element_id == protocol_element.id)
        ) or 0
        generated_blocks = [
            (block, repeat_context, int(max_sort) + 10 * (index + 1)) for index, block in enumerate(event_templates)
        ]
        previous_element = self._previous_protocol_element(
            db, tenant_id=protocol.tenant_id, template_element_id=template_element.id,
            protocol_date=protocol.protocol_date, current_protocol_id=protocol.id,
        )
        last_completed_element = self._previous_protocol_element(
            db, tenant_id=protocol.tenant_id, template_element_id=template_element.id,
            protocol_date=protocol.protocol_date, current_protocol_id=protocol.id, status="abgeschlossen",
        )
        created = self._materialize_element_blocks(
            db,
            protocol=protocol,
            template=template,
            template_element=template_element,
            definition=definition,
            protocol_element=protocol_element,
            generated_blocks=generated_blocks,
            type_ids=self._element_type_ids(db),
            previous_payloads=self._previous_block_payloads(db, protocol_element_id=previous_element.id) if previous_element is not None else {},
            last_completed_element=last_completed_element,
            last_completed_list_snapshots=(
                self._previous_completed_block_list_snapshots(db, protocol_element_id=last_completed_element.id)
                if last_completed_element is not None
                else {}
            ),
            # Vorgänger-Pendenzen nur, soweit sichtbar - wie beim Anlegen (E14 R-12)
            todo_visible=(
                (lambda todo_id: self.access_service.can_read_todo(db, actor, todo_id))
                if actor is not None
                else self._todo_visible_to_template_readers(db, tenant_id=protocol.tenant_id, template_id=template.id)
            ),
        )
        db.commit()
        for block in created:
            db.refresh(block)
        return created

    # ── Session notes / quick-todos ───────────────────────────────────────────

    _SESSION_ELEMENT_NAME = "Sitzungsnotizen"
    _SESSION_ELEMENT_SORT = 9990

    def _get_or_create_session_element(self, db: Session, *, protocol_id: int) -> ProtocolElement:
        """Find or create the special 'Sitzungsnotizen' protocol element."""
        existing = db.scalar(
            select(ProtocolElement).where(
                ProtocolElement.protocol_id == protocol_id,
                ProtocolElement.section_name_snapshot == self._SESSION_ELEMENT_NAME,
            )
        )
        if existing is not None:
            return existing
        element = ProtocolElement(
            protocol_id=protocol_id,
            template_element_id=None,
            origin="session",
            sort_index=self._SESSION_ELEMENT_SORT,
            section_name_snapshot=self._SESSION_ELEMENT_NAME,
            section_order_snapshot=self._SESSION_ELEMENT_SORT,
            is_required_snapshot=False,
            is_visible_snapshot=True,
            export_visible_snapshot=True,
        )
        db.add(element)
        db.flush()
        return element

    def _get_or_create_session_block(
        self,
        db: Session,
        *,
        session_element: ProtocolElement,
        tag: str,
    ) -> ProtocolElementBlock:
        """Find or create a todo block inside the session element for the given tag."""
        tag_lower = tag.strip().lower()
        # Match on the canonicalized quick_todo_tag stored in configuration_snapshot_json
        # (see below), not the raw display title - comparing against block_title_snapshot
        # directly compared the *unnormalized* tag, so "Küche" and "küche " each created
        # their own separate session block instead of sharing one (audit finding,
        # 2026-08-25).
        existing_blocks = db.scalars(
            select(ProtocolElementBlock).where(ProtocolElementBlock.protocol_element_id == session_element.id)
        ).all()
        for block in existing_blocks:
            if (block.configuration_snapshot_json or {}).get("quick_todo_tag") == tag_lower:
                return block

        todo_type_id = db.scalar(select(ElementType.id).where(ElementType.code == "todo"))
        render_type_id = db.scalar(select(RenderType.id).where(RenderType.code == "todo_list"))
        if not todo_type_id or not render_type_id:
            raise ValueError("Required element/render types not found")

        # Place new blocks after existing ones
        max_sort = db.scalar(
            select(func.max(ProtocolElementBlock.sort_index))
            .where(ProtocolElementBlock.protocol_element_id == session_element.id)
        ) or 0
        sort_index = int(max_sort) + 10

        block = ProtocolElementBlock(
            protocol_element_id=session_element.id,
            template_element_block_id=None,
            element_definition_id=None,
            element_type_id=todo_type_id,
            render_type_id=render_type_id,
            title_snapshot=tag,
            display_title_snapshot=tag,
            block_title_snapshot=tag,
            is_editable_snapshot=True,
            allows_multiple_values_snapshot=True,
            sort_index=sort_index,
            render_order=sort_index,
            is_required_snapshot=False,
            is_visible_snapshot=True,
            export_visible_snapshot=True,
            configuration_snapshot_json={
                "quick_todos": True,
                "quick_todo_tag": tag_lower,
            },
        )
        db.add(block)
        db.flush()
        return block

    def create_quick_todo(
        self,
        db: Session,
        *,
        protocol_id: int,
        task: str,
        tag: str,
        created_by: int | None,
    ) -> tuple[ProtocolElementBlock, ProtocolTodo]:
        """Create a quick todo in the session element, auto-creating the element+block if needed."""
        # Protokollzeile sperren: «suchen, sonst anlegen» von Element und Block ist sonst nicht
        # atomar - zwei gleichzeitige erste Schnell-Pendenzen scheitern an
        # protocol_element_protocol_id_sort_index_key (400, Pendenz verloren, Fehlerprotokoll).
        db.execute(select(Protocol.id).where(Protocol.id == protocol_id).with_for_update())
        session_element = self._get_or_create_session_element(db, protocol_id=protocol_id)
        session_block = self._get_or_create_session_block(db, session_element=session_element, tag=tag)
        tag_lower = tag.strip().lower()
        # Gleiche Blocksperre wie ProtocolTodoService.create_todo (sort_index-Vergabe)
        db.execute(select(ProtocolElementBlock.id).where(ProtocolElementBlock.id == session_block.id).with_for_update())
        sort_index = int(
            db.scalar(
                select(func.count(ProtocolTodo.id))
                .where(ProtocolTodo.protocol_element_block_id == session_block.id)
            ) or 0
        ) * 10
        open_status_id = db.scalar(select(TodoStatus.id).where(TodoStatus.code == "open"))
        if not open_status_id:
            raise ValueError("Required todo status not found")
        todo = ProtocolTodo(
            protocol_element_block_id=session_block.id,
            sort_index=sort_index,
            task=task,
            todo_status_id=open_status_id,
            tags=[tag_lower],
            created_by=created_by,
        )
        db.add(todo)
        db.commit()
        db.refresh(todo)
        db.refresh(session_block)
        return session_block, todo

# Registriert den Session-Hook überall, wo Personen-Blöcke geschrieben werden (nicht in app/core/db.py:
# der storage-worker bleibt ohne Protokoll-Dienste, tests/test_process_kind_secrets.py)
from app.services import protocol_contact_level as _protocol_contact_level  # noqa: F401,E402  Session-Hook: Kontaktdaten im Personen-Block stufen das offene Protokoll sofort
