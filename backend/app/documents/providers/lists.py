"""Strukturierte Listen und Formularwerte (Personen, Termine, Text) - Logik aus dem früheren
Export übernommen: gleiche Filter, Sortierung, Gruppierung und Mandantenprüfungen wie im Editor
(structured-list-table.tsx). Referenzen aus ``configuration_snapshot_json`` sind
benutzerkontrolliert und werden immer mandantengebunden aufgelöst (Audit 2026-08-25)."""
from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.core.permissions import P
from app.documents.catalog import BlockSpec, ListTableParams
from app.documents.context import BuildContext, DocumentNotFoundError, DocumentPermissionError, format_date_range
from app.documents.model import Cell, CellExport, ListTableBlock, TableColumn, TableData, TableGroup, TableRow
from app.documents.providers.common import inline_text, sort_key, spec_fields, text_cell
from app.models import Event, ListDefinition, ListEntry, Participant
from app.services import field_values, list_classification, list_columns, list_display, list_legacy_adapter


def _shown_event(ctx: BuildContext, ref: Any) -> Event | None:
    """Termin einer Liste/eines Formulars nur bis zur Stufe des Protokolls (mindestens «intern»,
    K6, wie ``protocol.event_title``): ein vertraulicher Termin nennt seinen Titel nicht in einem
    Dokument darunter."""
    event = ctx.entity_by_ref(Event, ref)
    if event is None:
        return None
    from app.services.content_access import effective_level
    from app.services.event_visibility import event_level_cap_for_protocol

    cap = event_level_cap_for_protocol(ctx.db, ctx.protocol.id if ctx.protocol is not None else None)
    return event if effective_level(event.classification, event.classification_min) <= cap else None


def _bool_words(ctx: BuildContext) -> tuple[str, str]:
    """Ja/Nein in der Sprache des Dokuments (documentPdf fieldValue.*)."""
    from app.documents.strings import strings_for

    strings = strings_for(getattr(ctx, "language", None))
    return strings.get("fieldValue.yes", "Ja"), strings.get("fieldValue.no", "Nein")


def form_row_value(ctx: BuildContext, row: dict, *, field: field_values.Field | None = None, no_word: bool = True) -> str:
    """Anzeigetext eines Werts (Formularzeile oder Listenzelle). Personen und Termine löst der
    Kontext mandantengebunden auf; alle anderen Typen formatiert das Feldwerte-Modul."""
    value_type = row.get("value_type") or row.get("row_type") or "text"
    if value_type in field_values.SCALAR_TYPES and value_type != field_values.TEXT:
        yes, no = _bool_words(ctx) if value_type == field_values.BOOLEAN else ("", "")
        return field_values.display_text(field or field_values.Field(value_type=value_type), row, yes=yes, no=no if no_word else "")
    if value_type == "participant" and row.get("participant_id"):
        participant = ctx.entity_by_ref(Participant, row["participant_id"])
        return participant.display_name if participant else ""
    if value_type == "participants" and row.get("participant_ids"):
        participants = [ctx.entity_by_ref(Participant, ref) for ref in row.get("participant_ids", [])]
        return ", ".join(participant.display_name for participant in participants if participant)
    if value_type == "event" and row.get("event_id"):
        event = _shown_event(ctx, row["event_id"])
        if not event:
            return ""
        return f"{format_date_range(event.event_date, event.event_end_date)} – {event.title}"
    # Text (und Formularzeilen-Typen ohne Listenbezug, die ihren Text in text_value tragen)
    return str(row.get("text_value") or "").strip()


class _View:
    """Liste für die Ausgabe: Spalten (Key, Titel, Typ) und Einträge mit Werten je Key - aus der
    Live-Liste oder aus einem eingefrorenen Snapshot (v1 über den Adapter, siehe
    services/list_legacy_adapter.py)."""

    def __init__(
        self,
        columns: list[tuple[str, str, str]],
        entries: list[dict],
        label_key: str | None = None,
        responsible_key: str | None = None,
        fields: dict[str, field_values.Field] | None = None,
    ):
        self.columns = columns
        self.entries = entries
        self.types = {key: value_type for key, _title, value_type in columns}
        # Feld-Beschreibung je Key (Optionen, Nachkommastellen, Einheit); Typ allein, wenn unbekannt
        self.fields: dict[str, field_values.Field] = {
            key: (fields or {}).get(key) or field_values.Field(value_type=value_type) for key, _title, value_type in columns
        }
        self.label_key = label_key if label_key in self.types else (columns[0][0] if columns else None)
        # Rolle «Verantwortliche» der Liste, sonst die erste Personen-Spalte (wie list_columns)
        persons = [key for key, _title, value_type in columns if value_type in list_columns.PARTICIPANT_TYPES]
        self.responsible_key = (
            responsible_key if responsible_key in self.types and self.types[responsible_key] in list_columns.PARTICIPANT_TYPES
            else (persons[0] if persons else None)
        )

    def has(self, key: str | None) -> bool:
        return bool(key) and key in self.types


def _live_view(definition: ListDefinition, entries: list[ListEntry]) -> _View:
    columns = [(column.key, column.title, column.value_type) for column in list_columns.columns_of(definition)]
    label = list_columns.label_column(definition)
    responsible = list_columns.responsible_column(definition)
    return _View(
        columns,
        [{"id": entry.id, "sort_index": entry.sort_index, "values": dict(entry.values_json or {})} for entry in entries],
        label.key if label else None,
        responsible.key if responsible else None,
        {column.key: list_columns.field_of(column) for column in list_columns.columns_of(definition)},
    )


def _snapshot_view(snapshot: dict, definition: ListDefinition | None) -> _View:
    snapshot = list_legacy_adapter.upgrade_list_snapshot(snapshot, definition=definition)
    raw_columns = [
        column for column in sorted(
            (column for column in snapshot.get("columns") or [] if isinstance(column, dict)),
            key=lambda column: column.get("sort_index") or 0,
        )
    ]
    columns = [(str(column.get("id")), str(column.get("title") or ""), str(column.get("value_type") or "text")) for column in raw_columns]
    # Eingefrorene Einstellungen (Optionstext vom Zeitpunkt des Einfrierens, PRUEFUNG 2.3)
    # Gespeicherter Snapshot ist benutzerkontrolliert: Einstellungen erst prüfen
    fields = {
        str(column.get("id")): field_values.Field.of({**column, "config": list_columns.snapshot_settings(column)["config"]})
        for column in raw_columns
    }
    entries = [
        {"id": item.get("id"), "sort_index": item.get("sort_index") or 0, "values": dict(item.get("values") or {})}
        for item in (snapshot.get("entries") or []) if isinstance(item, dict)
    ]
    # Rollen-IDs nur als Text übernehmen (gespeicherter Snapshot ist benutzerkontrolliert)
    roles = [snapshot.get(key) if isinstance(snapshot.get(key), str) else None for key in ("label_column_id", "responsible_column_id")]
    return _View(columns, entries, roles[0], roles[1], fields)


def _resolve_key(view: _View, definition: ListDefinition | None, key: Any) -> str | None:
    """Spalten-Key aus einer Konfiguration in der Sicht: direkt, oder (alter Key) über die Liste."""
    if key in (None, ""):
        return None
    text_key = str(key)
    if view.has(text_key):
        return text_key
    column = list_columns.resolve_column(definition, text_key)
    if column is not None and view.has(column.key):
        return column.key
    synthetic = f"legacy:{text_key}" if list_legacy_adapter.is_legacy_key(text_key) else None
    return synthetic if synthetic and view.has(synthetic) else None


def _list_value(ctx: BuildContext, view: "_View", key: str, value: dict, *, no_word: bool = False) -> str:
    """Zelltext einer Listenspalte; Ja/Nein in Tabellen nur «Ja» (Nein bleibt leer wie ein leerer
    Haken), in Formularzeilen beide Wörter."""
    field = view.fields.get(key)
    return form_row_value(ctx, {**(value or {}), "value_type": view.types[key]}, field=field, no_word=no_word)


def _sort_value(ctx: BuildContext, view: "_View", key: str, value: dict) -> tuple:
    """Typisierter Sortierschlüssel (field_values.sort_key): Zahl numerisch, Datum chronologisch,
    Auswahl in Optionsreihenfolge, Ja vor Nein; Text/Personen/Termin nach gefaltetem Text."""
    field = view.fields.get(key) or field_values.Field(value_type=view.types[key])
    text = sort_key(_sort_text(ctx, view.types[key], value)) if view.types[key] not in field_values.SCALAR_TYPES or view.types[key] == "text" else None
    return field_values.sort_key(field, value, text=text)


def _decimals(field: field_values.Field) -> int | None:
    decimals = field.config.get("decimals")
    return decimals if isinstance(decimals, int) and not isinstance(decimals, bool) and 0 <= decimals <= field_values.MAX_DECIMALS else None


def _value_cell(view: "_View", key: str, value: dict, text: str, *, highlight_empty: bool = False) -> Cell:
    """Zelle einer Listenspalte (1.17, L3): Zahl rechtsbündig (``amount``), Ja/Nein als Haken
    (``check``), sonst Text. ``export`` trägt Zahl/Datum/Ja-Nein typisiert für CSV/Excel."""
    value_type = view.types[key]
    if value_type == field_values.BOOLEAN:
        flag = field_values.bool_of(value)
        return Cell(k="check", checked=flag, export=CellExport(kind="bool", value="1" if flag else "0"))
    if not str(text or "").strip():
        return Cell(k="text", v="—", tone="warning") if highlight_empty else text_cell("")
    if value_type == field_values.NUMBER:
        number = field_values.number_of(value)
        field = view.fields.get(key) or field_values.Field(value_type=value_type)
        export = CellExport(kind="number", value=format(number, "f"), decimals=_decimals(field)) if number is not None else None
        return Cell(k="amount", v=text, export=export)
    if value_type == field_values.DATE:
        parsed = field_values.date_of(value)
        return text_cell(text, export=CellExport(kind="date", value=parsed.isoformat()) if parsed else None)
    return text_cell(text)


def _number_keys(view: "_View", keys: list[str]) -> list[str]:
    return [key for key in keys if view.types[key] in field_values.SUMMABLE_TYPES]


def _total_cells(ctx: BuildContext, view: "_View", keys: list[str], entries: list[dict], *, label: str) -> list[Cell]:
    """Summenzeile: Summe je Zahlspalte (exakt, Decimal), Beschriftung in der ersten anderen Spalte."""
    cells: list[Cell] = []
    labelled = False
    for key in keys:
        if view.types[key] in field_values.SUMMABLE_TYPES:
            field = view.fields.get(key) or field_values.Field(value_type=view.types[key])
            result = field_values.total(field, (entry["values"].get(key) for entry in entries))
            amount = result[0] if result else None
            cells.append(Cell(
                k="amount", v=field_values.format_total(field, amount) if result and result[1] else "",
                export=CellExport(kind="number", value=format(amount, "f"), decimals=_decimals(field)) if result and result[1] else None,
            ))
        elif not labelled:
            cells.append(text_cell(label))
            labelled = True
        else:
            cells.append(text_cell(""))
    return cells


def _total_label(ctx: BuildContext) -> str:
    from app.documents.strings import strings_for

    return strings_for(getattr(ctx, "language", None)).get("label.total", "")


def _sort_text(ctx: BuildContext, value_type: str, value: dict) -> str:
    if value_type == "participant":
        participant = ctx.entity_by_ref(Participant, value.get("participant_id"))
        return str(participant.display_name if participant else "").strip()
    if value_type == "participants":
        participants = [p for p in (ctx.entity_by_ref(Participant, ref) for ref in (value.get("participant_ids") or [])) if p is not None]
        participants.sort(key=lambda participant: (participant.display_name.casefold(), participant.id))
        return ", ".join(participant.display_name for participant in participants)
    if value_type == "event":
        event = _shown_event(ctx, value.get("event_id"))
        return str(event.title if event else "").strip()
    return field_values.display_text(field_values.Field(value_type=value_type), value)


def form_row_list_entry(ctx: BuildContext, row: dict) -> tuple[str, str]:
    """Formularzeile vom Typ «Listeneintrag»: (Label, Wert). Label aus der festen Spalte
    (``list_fixed_column``, sonst die Bezeichnungs-Spalte der Liste), Wert aus
    ``list_value_column`` (sonst die erste andere Spalte)."""
    live_definition = ctx.entity_by_ref(ListDefinition, row.get("linked_list_id")) if row.get("linked_list_id") else None
    snapshot = row.get("list_snapshot")
    if isinstance(snapshot, dict):
        if not snapshot.get("entry_exists", True):
            return str(row.get("label") or "").strip(), ""
        upgraded = list_legacy_adapter.upgrade_list_snapshot(snapshot, definition=live_definition)
        view = _snapshot_view({**upgraded, "entries": [{"id": 0, "values": upgraded.get("values") or {}}]}, live_definition)
    else:
        entry_id = ctx.ref_to_internal_id(ListEntry, row.get("linked_list_entry_id")) if row.get("linked_list_entry_id") else None
        entry = ctx.db.get(ListEntry, entry_id) if entry_id else None
        if live_definition is None or entry is None or entry.list_definition_id != live_definition.id:
            return str(row.get("label") or "").strip(), ""
        view = _live_view(live_definition, [entry])
    if not view.entries:
        return str(row.get("label") or "").strip(), ""
    values = view.entries[0]["values"]
    fixed = _resolve_key(view, live_definition, row.get("list_fixed_column")) or view.label_key
    variable = _resolve_key(view, live_definition, row.get("list_value_column"))
    if variable is None or variable == fixed:
        variable = next((key for key, _title, _type in view.columns if key != fixed), None)
    alias = str(row.get("label") or "").strip()
    label = alias or (_list_value(ctx, view, fixed, values.get(fixed) or {}, no_word=True) if fixed else "")
    value = _list_value(ctx, view, variable, values.get(variable) or {}, no_word=True) if variable else ""
    return label, value


def list_table(ctx: BuildContext, list_definition_id: int | None, config: dict | None) -> TableData | None:
    """Liste als Tabelle; ``config`` im Format der Blockkonfiguration (linked_list_*), optional
    mit eingefrorenem ``list_snapshot`` eines Protokollblocks."""
    config = config if isinstance(config, dict) else {}
    definition = ctx.db.get(ListDefinition, list_definition_id) if list_definition_id else None
    if definition is not None and definition.tenant_id != ctx.tenant_id:
        definition = None
    snapshot = config.get("list_snapshot")
    if isinstance(snapshot, dict) and isinstance(snapshot.get("entries"), list):
        view = _snapshot_view(snapshot, definition)
    else:
        if definition is None:
            return None
        entries = list(ctx.db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id).order_by(ListEntry.sort_index.asc(), ListEntry.id.asc())))
        view = _live_view(definition, entries)

    # Sichtbare Spalten des Blocks (None = alle, in der Reihenfolge der Liste)
    visible = config.get("linked_list_visible_columns")
    keys = [key for key, _title, _type in view.columns]
    if isinstance(visible, list) and visible:
        chosen = [resolved for resolved in (_resolve_key(view, definition, key) for key in visible) if resolved]
        keys = list(dict.fromkeys(chosen)) or keys
    group_by = _resolve_key(view, definition, config.get("linked_list_group_by")) or ""
    # Darstellung «Zuordnung» (nur mit Personen-Spalte, ohne Gruppierung - wie im Protokoll):
    # Bezeichnung zuerst, die Verantwortlichen-Spalte zuletzt, leere Zuordnung = «offen»
    display = list_display.resolve_display(config.get("linked_list_display"), view.types.values())
    assignment_key = view.responsible_key if display == list_display.DISPLAY_ASSIGNMENT and not group_by else None
    if assignment_key:
        label_key = view.label_key if view.label_key != assignment_key else None
        label_key = label_key or next((key for key, _title, _type in view.columns if key != assignment_key), None)
        others = [key for key in keys if key not in (label_key, assignment_key)]
        keys = ([label_key] if label_key else []) + others + [assignment_key]
    titles = {key: title for key, title, _type in view.columns}
    # Zahl rechtsbündig, Ja/Nein mittig (Haken)
    aligns = {field_values.NUMBER: "right", field_values.BOOLEAN: "center"}
    columns = [TableColumn(key=key, label=titles[key], align=aligns.get(view.types[key], "left")) for key in keys]
    items_source = view.entries

    filter_column = _resolve_key(view, definition, config.get("linked_list_filter_column"))
    if filter_column:
        filter_type = view.types[filter_column]
        filter_participant = ctx.ref_to_internal_id(Participant, config.get("linked_list_filter_participant_id"))
        filter_event = ctx.ref_to_internal_id(Event, config.get("linked_list_filter_event_id"))
        filter_text = str(config.get("linked_list_filter_text") or "").strip().lower()
        # Auswahl über die ID der Option, Ja/Nein über den Wert (1.17, L3)
        filter_option = config.get("linked_list_filter_option_id")
        filter_bool = config.get("linked_list_filter_bool")

        def matches(entry: dict) -> bool:
            value = entry["values"].get(filter_column) or {}
            if filter_type == field_values.CHOICE and isinstance(filter_option, str) and filter_option:
                return value.get("option_id") == filter_option
            if filter_type == field_values.BOOLEAN and isinstance(filter_bool, bool):
                return field_values.bool_of(value) is filter_bool
            if filter_type == "participant" and filter_participant:
                return ctx.ref_to_internal_id(Participant, value.get("participant_id")) == filter_participant
            if filter_type == "participants" and filter_participant:
                return filter_participant in [ctx.ref_to_internal_id(Participant, ref) for ref in (value.get("participant_ids") or [])]
            if filter_type == "event" and filter_event:
                return ctx.ref_to_internal_id(Event, value.get("event_id")) == filter_event
            if filter_text:
                return filter_text in str(_list_value(ctx, view, filter_column, value) or "").lower()
            return True

        items_source = [entry for entry in items_source if matches(entry)]

    sort_by = _resolve_key(view, definition, config.get("linked_list_sort_by")) or ""
    descending = str(config.get("linked_list_sort_direction") or "").lower() == "desc"

    items: list[dict] = []
    for entry in items_source:
        texts = {key: _list_value(ctx, view, key, entry["values"].get(key) or {}) for key in keys}
        if not any(str(text).strip() for text in texts.values()):
            continue
        item = {"entry": entry, "texts": texts, "sort": (1, 0, ""), "group": None}
        if sort_by:
            item["sort"] = _sort_value(ctx, view, sort_by, entry["values"].get(sort_by) or {})
        if group_by:
            item["group"] = inline_text(_list_value(ctx, view, group_by, entry["values"].get(group_by) or {}, no_word=True))
        items.append(item)

    items.sort(key=lambda item: (item["entry"].get("sort_index") or 0, item["entry"].get("id") or 0))
    if sort_by:
        # Leere Werte immer ans Ende, auch absteigend
        filled = sorted((item for item in items if item["sort"][0] == 0), key=lambda item: item["sort"], reverse=descending)
        items = filled + [item for item in items if item["sort"][0] != 0]

    highlight_empty = bool(config.get("linked_list_highlight_empty", False))
    # Summenzeile je Zahlspalte (Entscheid F4: Schalter am Block «Summe anzeigen»)
    show_totals = config.get("linked_list_show_totals") is True and bool(_number_keys(view, keys))
    shown_entries = [item["entry"] for item in items]
    totals = _total_cells(ctx, view, keys, shown_entries, label=_total_label(ctx)) if show_totals and items else None

    def cell(key: str, item: dict) -> Cell:
        return _value_cell(view, key, item["entry"]["values"].get(key) or {}, item["texts"][key], highlight_empty=highlight_empty)

    def assignment_cell(key: str, item: dict) -> Cell:
        value = item["texts"][key]
        if key != assignment_key:
            return _value_cell(view, key, item["entry"]["values"].get(key) or {}, value)
        if str(value or "").strip():
            return text_cell(value)
        return Cell(k="text", v="", note_key="listAssignment.open", tone="warning" if highlight_empty else "default")

    if assignment_key:
        rows = [TableRow(cells=[assignment_cell(key, item) for key in keys]) for item in items]
        return TableData(columns=columns, groups=[TableGroup(rows=rows)] if rows else [], totals=totals)

    if not group_by:
        rows = [TableRow(cells=[cell(key, item) for key in keys]) for item in items]
        return TableData(columns=columns, groups=[TableGroup(rows=rows)] if rows else [], totals=totals)

    # Gruppiert: eine Zeile pro Gruppenwert, die Werte der anderen Spalten zusammengefasst.
    # Mit «Summe anzeigen» stehen Zahlspalten als Summe der Gruppe statt als Aufzählung.
    grouped: dict[str, dict] = {}
    for item in items:
        group_key = sort_key(item["group"]) or "__empty__"
        bucket = grouped.setdefault(group_key, {"label": item["group"], "texts": {key: [] for key in keys}, "entries": []})
        bucket["entries"].append(item["entry"])
        for key in keys:
            bucket["texts"][key].append(inline_text(item["texts"][key]))
    summed = set(_number_keys(view, keys)) if show_totals else set()
    rows: list[TableRow] = []
    for bucket in grouped.values():
        label_cell = text_cell(bucket["label"]) if bucket["label"] else Cell(k="text", v="", note_key="group.noValue")
        group_sums = dict(zip(keys, _total_cells(ctx, view, keys, bucket["entries"], label=""))) if summed else {}
        rows.append(TableRow(cells=[
            label_cell if key == group_by
            else group_sums[key] if key in summed and key != group_by
            else text_cell(", ".join(value for value in bucket["texts"][key] if value))
            for key in keys
        ]))
    return TableData(columns=columns, groups=[TableGroup(rows=rows)] if rows else [], totals=totals)


def provide(ctx: BuildContext, spec: BlockSpec, params: ListTableParams):
    # Wie die Listen-API (/lists, /lists/{id}/entries) und /documents/sources/lists: nur mit
    # meetings.edit. Der Katalog-Zugriff "writer" lässt auch participants.manage zu (Mitgliederdaten),
    # das die Listen sonst nirgends öffnet.
    if ctx.user is not None and not ctx.user.can(P.MEETINGS_EDIT):
        ctx.note_missing("lists")
        raise DocumentPermissionError("lists")
    # Listen öffnet nur, wer Sitzungen bearbeitet: fertige PDFs ebenso (HIGH-1)
    ctx.note_used("lists")
    definition = ctx.require_entity(ListDefinition, params.list_id) if params.list_id else None
    if definition is not None and list_classification.is_confidential(definition):
        # 1.18, P5: vertrauliche Liste nur mit Stufe (sonst wie unbekannt); das Dokument wird
        # «vertraulich» (Datenmarke confidential_list, documents/permissions.document_level)
        if ctx.user is not None and not list_classification.can_see(ctx.user, definition):
            raise DocumentNotFoundError(ListDefinition.__name__)
        ctx.note_used("confidential_list")
    config = {
        "linked_list_group_by": params.group_by,
        "linked_list_sort_by": params.sort_by,
        "linked_list_sort_direction": params.sort_direction,
        "linked_list_filter_column": params.filter_column,
        "linked_list_filter_participant_id": params.filter_participant_id,
        "linked_list_filter_event_id": params.filter_event_id,
        "linked_list_filter_text": params.filter_text,
        "linked_list_filter_option_id": params.filter_option_id,
        "linked_list_filter_bool": {"yes": True, "no": False}.get(params.filter_bool),
        "linked_list_show_totals": params.show_totals,
        "linked_list_highlight_empty": params.highlight_empty,
        "linked_list_visible_columns": params.visible_columns,
        # Listen-Dokument (Document Studio): immer die Tabelle, die Zuordnung gibt es nur im Protokoll
        "linked_list_display": list_display.DISPLAY_TABLE,
    }
    table = list_table(ctx, definition.id if definition else None, config) if definition else None
    title = spec.title if spec.title is not None else (definition.name if definition else None)
    return [ListTableBlock(**spec_fields(spec, title=title), table=table or TableData(columns=[TableColumn(key="value")]))]
