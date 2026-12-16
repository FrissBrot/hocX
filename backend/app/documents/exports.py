"""Zusatzformate aus den fachlichen Datenmodellen eines Exports: CSV/XLSX (Tabellen der
Fachkomponenten und gebundene Tabellen der Vorlage), ICS (Termine der Termin-Komponenten),
Markdown (Todo-Liste wie der frühere WhatsApp-Export). Grundlage ist dieselbe aufgelöste
Vorlage wie beim PDF, nie das Layout selbst.

Spaltenköpfe, Status und Gruppen werden mit den Texten der Dokumentsprache aufgelöst; es gibt
keine fest codierten Texte."""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any, Iterable

from app.documents.catalog import BlockSpec
from app.documents.model import Cell, ProtocolElementBlock, TableColumn, TableData, TextSpan
from app.services.data_export.workbook import excel_text, sheet_title


def _walk_blocks(blocks: list[Any]):
    for block in blocks:
        if isinstance(block, ProtocolElementBlock):
            yield from _walk_blocks(block.children)
        else:
            yield block


def table_blocks(blocks: list[Any], strings: dict[str, str]) -> list[tuple[str, TableData]]:
    """Alle Tabellen der Fachkomponenten (Tabellen-Blöcke und Matrix-Gruppen) mit Titel."""
    result: list[tuple[str, TableData]] = []
    for block in _walk_blocks(blocks):
        title = block.title or (strings.get(block.title_key, "") if block.title_key else "") or strings.get(f"blockType.{block.type}", block.type)
        table = getattr(block, "table", None)
        if isinstance(table, TableData):
            result.append((title, table))
        for table in getattr(block, "tables", []) or []:
            if isinstance(table, TableData):
                result.append((title, table))
    return result


def _rich_text(nodes: list[Any]) -> str:
    parts: list[str] = []

    def walk(value: Any) -> None:
        if isinstance(value, TextSpan):
            parts.append(value.v)
        elif isinstance(value, list):
            for item in value:
                walk(item)
        elif hasattr(value, "c"):
            walk(value.c)
            parts.append(" ")
        elif hasattr(value, "items"):
            for item in value.items:
                walk(item)
                parts.append("; ")
        elif hasattr(value, "rows"):
            parts.append("; ".join(" ".join(row) for row in value.rows))
        elif hasattr(value, "v"):
            parts.append(str(value.v))

    walk(nodes)
    return " ".join("".join(parts).split())


def cell_text(cell: Cell, strings: dict[str, str]) -> str:
    if cell.k == "status" and cell.status:
        text = strings.get(cell.status, cell.status)
        return f"{text} ({cell.v})" if cell.v else text
    if cell.k == "tags":
        return ", ".join(tag.label for tag in cell.tags)
    if cell.k == "rich":
        return _rich_text(cell.rich)
    if cell.k == "check":
        return "x" if cell.checked else ""
    value = cell.v
    if cell.note_key:
        note = strings.get(cell.note_key, "")
        value = f"{value} ({note})" if value else note
    return value


@dataclass(frozen=True)
class TypedCell:
    """Zelle mit echtem Typ für CSV/Excel (Listen, 1.17 L3): Excel bekommt eine Zahl- bzw.
    Datumszelle, CSV den Text ``text`` (Zahl ohne Tausendertrenner, Datum TT.MM.JJJJ, Ja/Nein in
    der Dokumentsprache)."""

    value: Decimal | date | str
    text: str
    decimals: int | None = None

    def __str__(self) -> str:
        return self.text


def cell_value(cell: Cell, strings: dict[str, str]) -> "str | TypedCell":
    """Wie ``cell_text``, aber typisiert, wenn die Zelle einen Exportwert trägt (``Cell.export``)."""
    export = cell.export
    if export is None:
        return cell_text(cell, strings)
    if export.kind == "bool":
        word = strings.get("fieldValue.yes" if export.value == "1" else "fieldValue.no", "")
        return TypedCell(word, word)
    if export.kind == "date":
        try:
            parsed = date.fromisoformat(export.value)
        except ValueError:
            return cell_text(cell, strings)
        return TypedCell(parsed, parsed.strftime("%d.%m.%Y"))
    try:
        number = Decimal(export.value)
    except InvalidOperation:
        return cell_text(cell, strings)
    if not number.is_finite():
        return cell_text(cell, strings)
    if export.decimals is not None and 0 <= export.decimals <= 4:
        try:
            number = number.quantize(Decimal(1).scaleb(-export.decimals), rounding=ROUND_HALF_UP)
        except InvalidOperation:
            return cell_text(cell, strings)
    return TypedCell(number, format(number, "f"), export.decimals)


def header_text(column: TableColumn, strings: dict[str, str]) -> str:
    if column.label_key:
        return strings.get(column.label_key, column.label_key)
    return column.label or ""


def table_rows(table: TableData, strings: dict[str, str]) -> list[list[Any]]:
    """Kopfzeile plus Zeilen; bei Gruppen eine zusätzliche Spalte mit dem Gruppenlabel. Zellen mit
    Exportwert (Listen: Zahl, Datum, Ja/Nein) kommen als ``TypedCell``, alle anderen als Text."""
    grouped = any(group.label or group.label_key for group in table.groups)
    header = [header_text(column, strings) for column in table.columns]
    rows = [([strings.get("col.group", "")] if grouped else []) + header]
    for group in table.groups:
        label = group.label or (strings.get(group.label_key, "") if group.label_key else "")
        for row in group.rows:
            rows.append(([label] if grouped else []) + [cell_value(cell, strings) for cell in row.cells])
        if group.subtotal:
            rows.append(([label] if grouped else []) + [cell_value(cell, strings) for cell in group.subtotal])
    if table.totals:
        rows.append(([""] if grouped else []) + [cell_value(cell, strings) for cell in table.totals])
    return rows


def _span_text(spans: list[dict[str, Any]]) -> str:
    return "".join(span.get("v", " ") for span in spans).strip()


def layout_tables(compiled_data: dict[str, Any]) -> list[tuple[str, list[list[str]], bool]]:
    """Gebundene und feste Tabellen der Vorlage (kompilierte ``table``-Knoten) als Textzeilen;
    das dritte Feld sagt, ob die erste Zeile eine Kopfzeile ist."""
    result: list[tuple[str, list[list[str]], bool]] = []

    def walk(nodes: list[dict[str, Any]]) -> None:
        for node in nodes:
            if node.get("t") == "table" and node.get("rows"):
                header = [_span_text(column.get("header") or []) for column in node.get("columns", [])]
                rows = [[_span_text(cell) for cell in row] for row in node["rows"]]
                has_header = any(header)
                result.append((header[0] if header else "", ([header] if has_header else []) + rows, has_header))
            walk(node.get("children") or [])

    for segment in compiled_data.get("segments", []):
        walk(segment.get("nodes", []))
    return result


def all_tables(
    blocks: list[Any], compiled_data: dict[str, Any], strings: dict[str, str], *, exclude_columns: Iterable[str] = ()
) -> list[tuple[str, list[list[str]]]]:
    """Alle Tabellen als Textzeilen. ``exclude_columns`` sind Spaltenköpfe, die der Benutzer im
    Export-Dialog abgewählt hat; sie fallen in jeder Tabelle weg."""
    tables = [(title, table_rows(table, strings), True) for title, table in table_blocks(blocks, strings)]
    tables += layout_tables(compiled_data)
    excluded = set(exclude_columns)
    return [(title, _drop_columns(rows, excluded) if has_header else rows) for title, rows, has_header in tables]


def column_labels(blocks: list[Any], compiled_data: dict[str, Any], strings: dict[str, str]) -> list[str]:
    """Spaltenköpfe aller Tabellen (ohne Duplikate, in Reihenfolge) für die Auswahl im Dialog."""
    labels: list[str] = []
    for _title, rows, has_header in [(title, table_rows(table, strings), True) for title, table in table_blocks(blocks, strings)] + layout_tables(compiled_data):
        if has_header and rows:
            labels.extend(label for label in rows[0] if label and label not in labels)
    return labels


def _drop_columns(rows: list[list[str]], excluded: set[str]) -> list[list[str]]:
    if not excluded or not rows:
        return rows
    keep = [index for index, label in enumerate(rows[0]) if label not in excluded]
    if not keep:
        raise ValueError("noColumns")
    return [[row[index] for index in keep if index < len(row)] for row in rows]


# Formel-/CSV-Injection: Zellinhalte stammen von Mitgliedern (Namen, Listeneinträge,
# Anliegen). Excel/LibreOffice werten Zellen mit diesen Anfangszeichen als Formel aus; in der
# CSV-Datei bekommen sie ein führendes «'» (OWASP), reine Zahlen wie «-3» bleiben unverändert.
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
# Reine Zahl, optional mit Währung dahinter («-12.50 CHF», «+50.00 €»): kein Formelanfang, bekommt
# kein Apostroph (F-340). Nur ein dreistelliges Währungskürzel (ISO) oder -zeichen am Ende - «-1+A1» bleibt geschützt.
_PLAIN_NUMBER = re.compile(r"[+-]?\d+(?:[.,'’]\d+)*%?(?: ?(?:[A-Z]{3}|[€$£]))?")


def _csv_cell(value: Any) -> Any:
    if isinstance(value, TypedCell):
        # Zahl aus geprüftem Decimal (auch negativ ohne Apostroph), Datum, Ja/Nein-Wort: kein
        # Benutzertext, aber trotzdem durch dieselbe Prüfung (Ja/Nein-Wörter sind Übersetzungen)
        value = value.text
    if isinstance(value, str) and value.startswith(_FORMULA_PREFIXES) and not _PLAIN_NUMBER.fullmatch(value):
        return "'" + value
    return value


def _ensure_complete(ctx: Any) -> None:
    """Zusatzformate lesen die Daten teils erneut (Termine, Pendenzen): fehlt dabei ein Datenrecht,
    entsteht wie beim PDF kein Export (1.14, «alles oder nichts»)."""
    from app.documents.context import DocumentAccessMissing

    if ctx.missing:
        raise DocumentAccessMissing(ctx.missing)


def to_csv(tables: list[tuple[str, list[list[str]]]]) -> bytes:
    if not tables:
        raise ValueError("noTable")
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    for index, (title, rows) in enumerate(tables):
        if len(tables) > 1:
            if index:
                writer.writerow([])
            writer.writerow([_csv_cell(title)])
        writer.writerows([[_csv_cell(cell) for cell in row] for row in rows])
    # BOM, damit Excel UTF-8 erkennt
    return ("﻿" + buffer.getvalue()).encode("utf-8")


def to_xlsx(tables: list[tuple[str, list[list[str]]]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    if not tables:
        raise ValueError("noTable")
    workbook = Workbook()
    workbook.remove(workbook.active)
    used: set[str] = set()
    for title, rows in tables:
        candidate = sheet_title(title, used)
        sheet = workbook.create_sheet(candidate)
        for row_index, row in enumerate(rows, start=1):
            # Steuerzeichen entfernt (#46); openpyxl speichert Strings mit führendem «=» als Formel:
            # Zellinhalte sind immer Text (Formel-Injection, siehe _FORMULA_PREFIXES).
            sheet.append([_excel_value(cell) for cell in row])
            for source, cell in zip(row, sheet[row_index]):
                if isinstance(cell.value, str) and cell.data_type == "f":
                    cell.data_type = "s"
                if isinstance(source, TypedCell) and isinstance(source.value, Decimal):
                    cell.number_format = _number_format(source.decimals)
                elif isinstance(source, TypedCell) and isinstance(source.value, date):
                    cell.number_format = "DD.MM.YYYY"
            if row_index == 1:
                for cell in sheet[1]:
                    cell.font = Font(bold=True)
        for column in sheet.columns:
            width = max((len(str(cell.value or "")) for cell in column), default=8)
            sheet.column_dimensions[column[0].column_letter].width = min(max(width + 2, 8), 60)
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _excel_value(value: Any) -> Any:
    """Echte Zahl/Datum für typisierte Zellen; alles andere als Text (excel_text: Steuerzeichen
    entfernt, Formelschutz)."""
    if isinstance(value, TypedCell):
        if isinstance(value.value, (Decimal, date)):
            return value.value
        return excel_text(value.text)
    return excel_text(value)


def _number_format(decimals: int | None) -> str:
    # Tausendertrenner und Dezimalzeichen setzt Excel nach Gebietsschema; Nachkommastellen aus der Spalte
    if decimals is None:
        return "General"
    return "#,##0" + ("." + "0" * decimals if decimals else "")


def encrypt_xlsx(content: bytes, password: str) -> bytes:
    """Excel-Datei mit Passwort (Office-Verschlüsselung «Agile», AES). Excel, Numbers und
    LibreOffice fragen beim Öffnen nach dem Passwort - ohne Zusatzsoftware (anders als AES-ZIP)."""
    from msoffcrypto.format.ooxml import OOXMLFile

    # Unverändert verwenden (wie archive.validate_password): Excel fragt genau die Eingabe ab
    secret = password or ""
    if len(secret.strip()) < 12:
        raise ValueError("passwordRequired")
    target = io.BytesIO()
    OOXMLFile(io.BytesIO(content)).encrypt(secret, target)
    return target.getvalue()


# ── ICS und Markdown aus den Fachkomponenten der Vorlage ─────────────────────

EVENT_COMPONENTS = ("event_table", "event_calendar_month", "event_agenda")


def component_specs(content: Any, params: dict[str, Any], components: tuple[str, ...]) -> list[BlockSpec]:
    """Aktive ``data_block``-Knoten der gewünschten Komponenten mit Seitenkontext-Parametern."""
    from app.documents.catalog import CATALOG
    from app.documents.layout import all_node_lists, iter_nodes

    specs: list[BlockSpec] = []
    for area, nodes in all_node_lists(content):
        if area.startswith("master:"):
            continue
        for node, _depth in iter_nodes(nodes):
            if node.type == "data_block" and node.enabled and node.component in components:
                allowed = set(CATALOG[node.component].params.model_fields)
                specs.append(BlockSpec(type=node.component, params={**node.params, **{key: value for key, value in params.items() if key in allowed}}))
    return specs


def _selected_events(prepared: Any) -> list[Any]:
    """Termine der Termin-Komponenten der Vorlage (ohne Komponente bei Termin-Dokumenten: der
    Filter des Export-Dialogs), ohne Duplikate, nach Datum."""
    from app.documents.catalog import EventSelectionParams, validate_spec
    from app.documents.providers import events

    ctx = prepared.ctx
    specs = component_specs(prepared.content, prepared.params, EVENT_COMPONENTS)
    if not specs:
        if prepared.document_type not in ("events", "calendar"):
            raise ValueError("noTable")
        selected = events.select_events(
            ctx, EventSelectionParams(event_filter={"range": {"mode": "future"}}, export_filter=prepared.params.get("export_filter"))
        )
    else:
        selected = []
        for spec in specs:
            selected.extend(events.select_events(ctx, validate_spec(spec)))
    unique = {event.id: event for event in selected}
    return sorted(unique.values(), key=lambda event: (event.event_date, event.id))


def is_event_data_export(prepared: Any) -> bool:
    """CSV/Excel der Terminseite (Dokumenttyp «events»): statt der Tabelle des Layouts alle Felder
    im Importformat (event_table_format.py) - Export, bearbeiten, wieder importieren."""
    return prepared.document_type == "events"


def event_data_tables(prepared: Any, *, exclude_columns: Iterable[str] = ()) -> list[tuple[str, list[list[str]]]]:
    from sqlalchemy import select

    from app.models import Tenant
    from app.schemas.event_field_config import EventFieldConfig
    from app.services import event_table_format

    ctx = prepared.ctx
    strings = prepared.compiled.data["strings"]
    selected = _selected_events(prepared)
    _ensure_complete(ctx)
    field_config = EventFieldConfig.from_stored(ctx.db.scalar(select(Tenant.event_field_config_json).where(Tenant.id == ctx.tenant_id)))
    rows = event_table_format.export_rows(ctx.db, ctx.tenant_id, selected, strings, field_config)
    return [(strings.get("eventImport.sheet", ""), _drop_columns(rows, set(exclude_columns)))]


def ics_content(prepared: Any) -> bytes:
    from app.documents.providers import events
    from app.models import Tenant

    ctx = prepared.ctx
    selected = _selected_events(prepared)
    _ensure_complete(ctx)
    tenant = ctx.db.get(Tenant, ctx.tenant_id)
    return events.ics(selected, tenant_name=tenant.name if tenant else "").encode("utf-8")


def markdown_columns(strings: dict[str, str]) -> list[str]:
    """Felder des Markdown-Exports (Aufgabe steht immer da)."""
    return [strings[key] for key in ("col.status", "col.assignee", "col.due", "col.protocol", "col.tags", "col.fine") if key in strings]


def markdown_content(prepared: Any, *, exclude_columns: Iterable[str] = ()) -> bytes:
    from app.documents.catalog import validate_spec
    from app.documents.providers import todos

    ctx = prepared.ctx
    specs = component_specs(prepared.content, prepared.params, ("todo_table",))
    if not specs:
        raise ValueError("noTable")
    rows: list[Any] = []
    seen: set[int] = set()
    group_by_person = show_status = False
    for spec in specs:
        params = validate_spec(spec)
        # Überlappen die Filter zweier Pendenzen-Bausteine, steht jede Pendenz nur einmal im Text
        # (wie der ICS-Export nach ID dedupliziert)
        for row in todos.filter_rows(ctx, todos.list_tenant_todo_rows(ctx), params):
            todo_id = row.ProtocolTodo.id
            if todo_id not in seen:
                seen.add(todo_id)
                rows.append(row)
        group_by_person = group_by_person or params.group_by == "person"
        show_status = show_status or params.status != "open"
    todos.mark_todo_rows_used(ctx, rows)
    strings = prepared.compiled.data["strings"]
    show_fines = any(validate_spec(spec).show_fines for spec in specs)
    text = todos.markdown(
        rows, strings=strings, title=prepared.meta.title, group_by_person=group_by_person, show_status=show_status,
        today=ctx.today, exclude_columns=set(exclude_columns), fines=todos.load_todo_fines(ctx, rows) if show_fines else None,
    )
    _ensure_complete(ctx)
    return text.encode("utf-8")
