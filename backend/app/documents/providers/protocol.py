"""Protokoll: Meta, Elemente mit ihren Blöcken (alle Element-Typen), Sitzungsdatum,
Sitzungsnotizen, Matrix, Bilder.

Die Blöcke eines Protokolls kommen aus dem Protokoll selbst; jede Referenz in
``configuration_snapshot_json`` (Teilnehmende, Termine, Listen, Konten …) ist
benutzerkontrolliert und wird mandantengebunden aufgelöst (Audit-Findings 2026-08-25)."""
from __future__ import annotations

import logging
import re
from decimal import Decimal
from typing import Any

from sqlalchemy import select

from app.core.config import settings
from app.core.element_types import element_type_code
from app.documents.appearance import block_source
from app.documents.catalog import (
    FINE_CHARTS,
    BlockSpec,
    ChartParams,
    ImageGalleryParams,
    ImageParams,
    ProtocolBlockRefParams,
    ProtocolElementParams,
    ProtocolRefParams,
    SessionDateParams,
)
from app.services.block_config_shape import bigint_digits
from app.documents.context import BuildContext, DocumentNotFoundError, format_date, format_date_range
from app.documents.model import (
    AttendanceBlock,
    BulletList,
    BulletListBlock,
    Cell,
    EntryExitBlock,
    EventTableBlock,
    FinanceBalanceBlock,
    FinanceTransactionsBlock,
    FinesBlock,
    FormBlock,
    FormRow,
    ImageBlock,
    ImageGalleryBlock,
    InlineTable,
    LineBreak,
    ListTableBlock,
    MatrixBlock,
    Paragraph,
    ProtocolElementBlock as ElementModel,
    RichTextBlock,
    SessionDateBlock,
    SessionNotesBlock,
    StaticTextBlock,
    TableColumn,
    TableData,
    TableGroup,
    TableRow,
    TextSpan,
    TodoTableBlock,
)
from app.documents.providers import events as event_provider
from app.documents.providers import finance as finance_provider
from app.documents.providers import lists as list_provider
from app.documents.providers import people as people_provider
from app.documents.providers import statistics as statistics_provider
from app.documents.providers import todos as todo_provider
from app.documents.providers.common import PROTOCOL_STATUS_CODES, spec_fields, text_cell
from app.documents.richtext import markdown_to_rich, plain_to_rich
from app.documents.strings import text as pdf_text
from app.services.content_access import effective_level
from app.services.event_visibility import event_level_cap_for_protocol
from app.models import Event, FinanceAccount, ListDefinition, Participant, Protocol, ProtocolElementBlock, StoredFile, Tenant
from app.schemas.event_field_config import EventFieldConfig
from app.services.element_config import parse_session_time
from app.services.linked_todo import TODO_FIELDS, linked_todo_id, load_linked_todo
from app.services.event_filter import filter_events, normalize_event_filter
from app.core.storage import MAIN, InvalidObjectKey, ObjectNotFound, get_object_store

logger = logging.getLogger(__name__)

SESSION_NOTES_SECTION = "sitzungsnotizen"


def protocol_status_code(protocol: Protocol) -> str | None:
    return PROTOCOL_STATUS_CODES.get(protocol.status)


def trim_section_name(name: str) -> str:
    return re.sub(r"\s*\(.*\)$", "", name or "").strip()


def resolve_protocol(ctx: BuildContext, ref: Any) -> Protocol:
    protocol = ctx.require_entity(Protocol, ref) if ref else ctx.protocol
    if protocol is None:
        raise DocumentNotFoundError("Protocol")
    ctx.ensure_can_read_protocol(protocol.id)
    return protocol


# ── Blöcke eines Protokollelements ──────────────────────────────────────────


def _rich_lines(text: str) -> list[Any]:
    lines = [line for line in str(text or "").splitlines() if line.strip()]
    if not lines:
        return []
    spans: list[Any] = []
    for index, line in enumerate(lines):
        if index:
            spans.append(LineBreak())
        spans.append(TextSpan(v=line.strip()))
    return [Paragraph(c=spans)]


def _split_responsible(element: Any, section_title: str) -> tuple[str | None, str | None]:
    """Titel ohne Verantwortliche und die Namen, wenn ``section_title`` die Form
    «<element_title_snapshot> (<Namen>)» hat (responsible_label_service)."""
    plain = str(getattr(element, "element_title_snapshot", None) or "")
    if plain and section_title.startswith(f"{plain} (") and section_title.endswith(")"):
        names = section_title[len(plain) + 2:-1].strip()
        if names:
            return plain, names
    return None, None


def _todo_block(rows: list[Any], fields: dict) -> TodoTableBlock:
    columns = ["status"]
    if any(getattr(row, "assigned_participant_name", None) for row in rows):
        columns.append("assignee")
    if any(getattr(row, "resolved_due_date", None) or getattr(row, "resolved_due_label", None) for row in rows):
        columns.append("due")
    table_columns = todo_provider.todo_columns(columns)
    table = TableData(columns=table_columns, groups=[TableGroup(rows=[todo_provider.todo_row(row, table_columns) for row in rows])] if rows else [])
    return TodoTableBlock(**fields, table=table)


def _image_ref(ctx: BuildContext, stored_file: StoredFile, caption: str | None):
    # Wie der Datei-Endpunkt: nur vom Virenscan freigegebene Dateien (nicht pending/infected/
    # error) werden dekodiert und eingebettet, sonst gilt das Bild als fehlend.
    if stored_file.scan_status == "clean":
        try:
            # Liest aus dem Objektspeicher (Namespace «main»); erst beim ersten Bedarf.
            return ctx.assets.add_image(
                lambda: get_object_store().get_bytes(MAIN, stored_file.storage_path),
                key=f"file:{stored_file.id}",
                caption=caption,
            )
        except (ObjectNotFound, InvalidObjectKey):
            pass
    from app.documents.model import ImageRef

    return ImageRef(path="assets/missing.png", caption=caption or stored_file.original_name, missing=True)


def _linked_event(ctx: BuildContext, config: dict) -> Event | None:
    """Termin eines Blocks aus «Pro Termin» (repeat_source_type «event»), nur aus dem eigenen Mandanten."""
    if config.get("repeat_source_type") != "event":
        return None
    event_id = bigint_digits(str(config.get("repeat_source_id") or ""))
    event = ctx.db.get(Event, event_id) if event_id else None
    if event is None or event.tenant_id != ctx.tenant_id:
        return None
    # K6 (Security-Review P1): repeat_source_id ist per Block-PATCH frei setzbar - Felder eines
    # Termins nur bis zur Stufe des Protokolls (mindestens «intern»)
    cap = event_level_cap_for_protocol(ctx.db, getattr(ctx.protocol, "id", None))
    return event if effective_level(event.classification, event.classification_min) <= cap else None


EVENT_TIME_FIELDS = ("start_time", "end_time", "spezial_time1", "spezial_time2")
EVENT_MARKDOWN_FIELDS = ("description", "program", "spezial_text1", "spezial_text2", "spezial_text3")


def _event_field_rows(ctx: BuildContext, config: dict) -> list[FormRow]:
    """Mit dem Termin verknüpfte Felder («aus Termin» im Editor) - wie im Editor zuerst, mit
    eigenem Label des Blocks, sonst dem Alias der Spezialfelder (Mandant) oder dem Standardnamen.
    Ausgeblendete Spezialfelder fehlen, leere Werte ebenso (wie bei den übrigen Formularzeilen)."""
    if linked_todo_id(config) is not None:
        return _todo_field_rows(ctx, config)
    event = _linked_event(ctx, config)
    # Gespeicherte Reihenfolge (im Editor sortierbar); abgewählte Felder (enabled: false) fehlen,
    # ältere Snapshots ohne «enabled» gelten als gewählt.
    event_fields = [
        item for item in config.get("event_fields") or []
        if isinstance(item, dict) and item.get("field") and item.get("enabled", True) is not False
    ]
    if event is None or not event_fields:
        return []
    special = ctx.memo(("event_field_config", ctx.tenant_id), lambda: EventFieldConfig.from_stored(
        ctx.db.scalar(select(Tenant.event_field_config_json).where(Tenant.id == ctx.tenant_id))
    ))
    person_ids = {
        int(pid) for item in event_fields if str(item["field"]).endswith("_ids")
        for pid in (getattr(event, str(item["field"]), None) or []) if str(pid).isdigit()
    }
    names = dict(ctx.db.execute(
        select(Participant.id, Participant.display_name).where(Participant.id.in_(person_ids), Participant.tenant_id == ctx.tenant_id)
    ).all()) if person_ids else {}
    rows: list[FormRow] = []
    for item in event_fields:
        field = str(item["field"])
        if not hasattr(Event, field) or field in {"id", "tenant_id"}:
            continue
        setting = getattr(special, field, None)
        if setting is not None and setting.hidden:
            continue
        raw = getattr(event, field, None)
        if field.endswith("_ids"):
            value = ", ".join(names[int(pid)] for pid in (raw or []) if str(pid).isdigit() and int(pid) in names)
        elif field in ("event_date", "event_end_date"):
            value = format_date(raw)
        elif field in EVENT_TIME_FIELDS:
            value = raw.strftime("%H:%M") if raw is not None else ""
        else:
            value = "" if raw is None else str(raw)
        if not value.strip():
            continue
        label = str(item.get("label") or "").strip() or (setting.label.strip() if setting is not None and setting.label else "") or pdf_text(ctx.language, f"eventField.{field}")
        # Textfelder eines Termins sind Markdown (Editor im Terminformular), die übrigen Klartext.
        rows.append(FormRow(label=label, value=markdown_to_rich(value) if field in EVENT_MARKDOWN_FIELDS else plain_to_rich(value)))
    return rows


def _todo_field_rows(ctx: BuildContext, config: dict) -> list[FormRow]:
    """«Pro Pendenz»: Felder der Pendenz («aus Pendenz» im Editor) zuoberst, leere fallen weg."""
    todo_fields = [
        item for item in config.get("todo_fields") or []
        if isinstance(item, dict) and item.get("field") in TODO_FIELDS and item.get("enabled", True) is not False
    ]
    # Nur eine Pendenz, die die exportierende Person sehen darf (todo_read_scope; ohne Person alle),
    # sonst wie eine gelöschte: keine Zeilen
    todo = load_linked_todo(ctx.db, config, ctx.tenant_id, scope=todo_provider.todo_scope_for(ctx)) if todo_fields else None
    if todo is None:
        if todo_fields and ctx.user is not None:
            from app.services.todo_visibility import TodoReadScope

            if load_linked_todo(ctx.db, config, ctx.tenant_id, scope=TodoReadScope.whole_tenant(ctx.tenant_id)) is not None:
                # Die Pendenz gibt es, die Person sieht sie nicht: Export unvollständig (1.14)
                ctx.note_missing("todos")
        return []
    if todo.standalone:
        # Pendenz ohne Protokoll: fertiges Dokument nur für wer alle Pendenzen sieht (mark_todo_rows_used)
        ctx.used_access.add("todos")
        ctx.tenant_wide_access = True
    rows: list[FormRow] = []
    for item in todo_fields:
        field = str(item["field"])
        if field == "due_date":
            value = format_date(todo.due_date) if todo.due_date else (todo.due_marker or "")
        elif field == "status":
            value = pdf_text(ctx.language, f"todoStatus.{todo.status_code}") if todo.status_code else ""
        elif field == "origin":
            value = todo.origin
        else:
            value = str(getattr(todo, field) or "")
        if not value.strip():
            continue
        label = str(item.get("label") or "").strip() or pdf_text(ctx.language, f"todoField.{field}")
        rows.append(FormRow(label=label, value=plain_to_rich(value)))
    return rows


def _people_block(ctx: BuildContext, config: dict, fields: dict):
    """«Personen anzeigen» (1.17, P4) aus der Momentaufnahme: Tabelle (Baustein ``list_table``), Gruppen
    (eine Zeile je Gruppe) oder Namensliste als Fliesstext. Für Connector und Assistent
    (``people_names_only``) nur die Namen, ohne Übernamen, Profil-Listen, Gruppen und Kontaktdaten."""
    from app.services import people_block_service as people

    snapshot = config.get("list_snapshot") if isinstance(config.get("list_snapshot"), dict) else None
    empty = ListTableBlock(**fields, table=TableData(columns=[TableColumn(key="value")]))
    if snapshot is None or not isinstance(snapshot.get("entries"), list):
        return empty
    meta = snapshot.get("people_meta") if isinstance(snapshot.get("people_meta"), dict) else {}
    columns = [column for column in snapshot.get("columns") or [] if isinstance(column, dict)]
    entries = [entry for entry in snapshot["entries"] if isinstance(entry, dict) and isinstance(entry.get("values"), dict)]

    def text_of(entry: dict, key: str) -> str:
        value = entry["values"].get(key)
        return str(value.get("text_value") or "").strip() if isinstance(value, dict) else ""

    if ctx.people_names_only:
        seen: dict[str, dict] = {}
        for entry in entries:
            name = text_of(entry, people.NAME_KEY)
            if name and name not in seen:
                seen[name] = {"id": len(seen) + 1, "sort_index": len(seen) + 1, "values": {people.NAME_KEY: {"text_value": name}}}
        reduced = {**snapshot, "columns": [column for column in columns if column.get("id") == people.NAME_KEY],
                   "entries": list(seen.values()), "label_column_id": people.NAME_KEY}
        return ListTableBlock(**fields, table=list_provider.list_table(ctx, None, {"list_snapshot": reduced}) or empty.table)
    display = config.get("people_display") if config.get("people_display") in people.DISPLAYS else "table"
    group_key = meta.get("group_column") if meta.get("group_column") in {column.get("id") for column in columns} else None
    if display == "names":
        lines: list[str] = []
        if group_key:
            groups: dict[str, list[str]] = {}
            for entry in entries:
                groups.setdefault(text_of(entry, group_key), []).append(text_of(entry, people.NAME_KEY))
            for label, names in groups.items():
                names = [name for name in names if name]
                heading = label or pdf_text(ctx.language, "group.unassigned")
                lines.append(f"{heading}: {', '.join(names) if names else pdf_text(ctx.language, 'listAssignment.open')}")
        else:
            names = [text_of(entry, people.NAME_KEY) for entry in entries]
            lines.append(", ".join(name for name in names if name))
        content = [Paragraph(c=[TextSpan(v=line)]) for line in lines if line.strip()]
        return RichTextBlock(**fields, content=content)
    table_config = {"list_snapshot": snapshot, "linked_list_group_by": group_key if display == "groups" else None}
    return ListTableBlock(**fields, table=list_provider.list_table(ctx, None, table_config) or empty.table)


def _form_block(ctx: BuildContext, config: dict, fields: dict):
    if config.get("people_block") is True:
        return _people_block(ctx, config, fields)
    linked_list_id = ctx.ref_to_internal_id(ListDefinition, config.get("linked_list_id"))
    if linked_list_id:
        table = list_provider.list_table(ctx, linked_list_id, config)
        return ListTableBlock(**fields, table=table or TableData(columns=[TableColumn(key="value")]))
    rows: list[FormRow] = _event_field_rows(ctx, config)
    for row in config.get("rows") or []:
        if not isinstance(row, dict):
            continue
        row_type = row.get("value_type") or row.get("row_type") or "text"
        if row_type == "list_entry":
            label, value = list_provider.form_row_list_entry(ctx, row)
        else:
            label, value = str(row.get("label") or "").strip(), list_provider.form_row_value(ctx, row)
        if str(value).strip():
            rows.append(FormRow(label=label, value=plain_to_rich(value)))
    return FormBlock(
        **fields,
        label_heading=str(config.get("left_column_heading") or "").strip() or None,
        value_heading=str(config.get("value_column_heading") or "").strip() or None,
        rows=rows,
    )


def _event_list_block(ctx: BuildContext, protocol: Protocol, config: dict, fields: dict, column: dict | None = None) -> EventTableBlock:
    normalized = normalize_event_filter(config.get("event_filter"), default_range_mode="future")
    events = filter_events(ctx.db, event_provider.tenant_events(ctx), normalized, protocol=protocol, column=column)
    columns = [
        key for key, default in (
            ("date", True), ("tag", True), ("title", True), ("description", True), ("participant_count", False),
            ("location", False), ("organizers", False), ("cancelled", False),
        )
        if (config.get(f"event_show_{key}", default) is not False if default else config.get(f"event_show_{key}", False) is True)
    ]
    table = event_provider.event_table(
        ctx,
        events,
        columns,
        gray_past=bool(config.get("event_gray_past", True)),
        show_tag_colors=bool(config.get("event_show_tag_colors", False)),
        reference_date=protocol.protocol_date,
    )
    return EventTableBlock(**fields, table=table)


def _finance_hidden(ctx: BuildContext, protocol: Protocol | None = None) -> str | None:
    """Kontostand und Buchungen im Protokoll nur mit finances.read inkl. gebuchtem Modul - wie
    /api/finance/* und die Bausteine mit access="finance". Sonst bleibt der Block leer, mit
    sichtbarem Platzhalter (eingeschränkte Fassung). Ohne Benutzer (Auto-PDF) alles."""
    from app.core.permissions import P

    # Abgeschlossenes Protokoll: seine Finanzblöcke für alle Leser (Nutzerentscheid 1.12.2)
    if ctx.user is None or ctx.user.can(P.FINANCES_READ) or ctx.full_for(protocol):
        # Finanzdaten im Dokument: fremde Exporte nur mit finances.read (permissions.may_read_export)
        ctx.used_access.add("finance")
        return None
    return ctx.restriction_note("financeHidden")


def _finance_balance_block(ctx: BuildContext, protocol: Protocol, config: dict, fields: dict) -> FinanceBalanceBlock:
    hidden = _finance_hidden(ctx, protocol)
    if hidden is not None:
        return FinanceBalanceBlock(**fields, balances=[], restricted=hidden)
    account = ctx.entity_by_ref(FinanceAccount, config.get("finance_account_id"))
    if account is None:
        return FinanceBalanceBlock(**fields, balances=[])
    as_of = protocol.protocol_date if config.get("finance_balance_date") == "protocol_date" else None
    return FinanceBalanceBlock(**fields, balances=[finance_provider.balance_line(ctx, account, as_of)])


def _finance_decision_block(ctx: BuildContext, protocol: Protocol, block, fields: dict):
    """Finanzbeschluss (1860) im Protokoll/PDF: der beschlossene Betrag und das Konto, eingefroren mit
    dem Abschluss (die Werte stehen auf dem Beschluss selbst). Wie die übrigen Finanzblöcke nur mit
    finances.read bzw. im abgeschlossenen Protokoll für alle Leser (``_finance_hidden``)."""
    from app.models.entities import FinanceDecision, LedgerAccount

    hidden = _finance_hidden(ctx, protocol)
    if hidden is not None:
        return RichTextBlock(**fields, content=plain_to_rich(hidden))
    decision = ctx.db.scalar(
        select(FinanceDecision).where(
            FinanceDecision.protocol_element_id == block.protocol_element_id,
            FinanceDecision.tenant_id == protocol.tenant_id,
        )
    )
    if decision is None:
        return RichTextBlock(**fields, content=plain_to_rich(""))
    account = ctx.db.get(LedgerAccount, decision.ledger_account_id)
    whole, frac = divmod(int(decision.amount_rappen), 100)
    amount = f"{whole}.{frac:02d}"
    label = (f"{account.number} " if account and account.number else "") + (account.name if account and account.name else "")
    lines = [f"**{decision.title}**", f"{amount}{(' ' + label) if label.strip() else ''}"]
    return RichTextBlock(**fields, content=markdown_to_rich("\n\n".join(lines)))


def _finance_transactions_block(ctx: BuildContext, protocol: Protocol, config: dict, fields: dict) -> FinanceTransactionsBlock:
    from app.services.protocol_period_service import protocol_period, transaction_matches

    hidden = _finance_hidden(ctx, protocol)
    if hidden is not None:
        return FinanceTransactionsBlock(**fields, table=TableData(columns=[TableColumn(key="date")]), restricted=hidden)
    account = ctx.entity_by_ref(FinanceAccount, config.get("finance_account_id"))
    if account is None:
        return FinanceTransactionsBlock(**fields, table=TableData(columns=[TableColumn(key="date")]))
    transactions = finance_provider.account_transactions(ctx, account)  # gleiche Momentaufnahme wie der Kontostand (F-284)
    period = protocol_period(ctx.db, protocol)
    filtered = [tx for tx in transactions if transaction_matches(tx.transaction_date, config, protocol_date=protocol.protocol_date, period=period)]
    if str(config.get("finance_filter_type") or "all") == "last_n":
        last_n = int(config.get("finance_last_n") or 10)
        filtered = filtered[-last_n:]
    opening = Decimal(0)
    if filtered:
        index = transactions.index(filtered[0])
        opening = sum((Decimal(str(tx.amount)) for tx in transactions[:index]), Decimal(0))
    return FinanceTransactionsBlock(
        **fields,
        table=finance_provider.transactions_table(
            account, filtered, opening_balance=opening,
            fine_names=None if ctx.full_for(protocol) else finance_provider.masked_fine_names(ctx, filtered),
            hidden_tasks=finance_provider.masked_fine_tasks(ctx, filtered),
        ),
    )


def _chart_block(ctx: BuildContext, config: dict, spec: BlockSpec):
    raw = {key: config.get(key) for key in ("chart_type", "cycle_config_id", "cycle_offset", "cycle_key") if config.get(key) not in (None, "")}
    try:
        params = ChartParams.model_validate(raw)
    except ValueError:
        params = ChartParams()
    return statistics_provider.provide_chart(ctx, spec, params)[0]


def _session_date_text(config: dict) -> str:
    """Datum der nächsten Sitzung, mit Uhrzeit falls gesetzt: «TT.MM.JJJJ, HH:MM»."""
    date_text = format_date(config.get("selected_date"))
    session_time = parse_session_time(config.get("selected_time"))
    if date_text and session_time is not None:
        return f"{date_text}, {session_time.strftime('%H:%M')}"
    return date_text


def _session_date_block(config: dict, fields: dict) -> SessionDateBlock:
    return SessionDateBlock(**fields, label=str(config.get("session_label") or "").strip() or None, date=_session_date_text(config) or None)


def map_block(ctx: BuildContext, protocol: Protocol, block: ProtocolElementBlock) -> Any | None:
    """Ein Protokollblock → Katalog-Block. Unbekannte Typen ergeben den Beschreibungstext."""
    # «Wofür» ein Recht fehlt (BuildContext.note_missing): der Titel des Protokollblocks
    # Bussen ausgeschaltet (core/fines_switch.py): Bussenliste ganz weglassen (kein leerer Kasten)
    if element_type_code(block.element_type_id) == "fine_list" and not ctx.fines_on():
        return None
    outer_block = ctx.current_block
    ctx.current_block = block.block_title_snapshot or block.display_title_snapshot or block.title_snapshot or outer_block
    try:
        return _map_block_or_placeholder(ctx, protocol, block)
    finally:
        ctx.current_block = outer_block


def _map_block_or_placeholder(ctx: BuildContext, protocol: Protocol, block: ProtocolElementBlock) -> Any | None:
    if ctx.unavailable_block_text is None:
        return _map_block(ctx, protocol, block)
    # Claude-Zugriff: ausgeschlossene Typen nicht aufbauen, Rechtefehler je Block als Platzhalter
    from app.documents.context import DocumentPermissionError

    title = block.block_title_snapshot or block.display_title_snapshot or block.title_snapshot
    placeholder = StaticTextBlock(title=title, level=2, content=markdown_to_rich(ctx.unavailable_block_text))
    if element_type_code(block.element_type_id) in ctx.skip_block_codes:
        return placeholder
    try:
        return _map_block(ctx, protocol, block)
    except DocumentPermissionError:
        return placeholder


def _map_block(ctx: BuildContext, protocol: Protocol, block: ProtocolElementBlock) -> Any | None:
    code = element_type_code(block.element_type_id)
    config = block.configuration_snapshot_json or {}
    title = block.block_title_snapshot or block.display_title_snapshot or block.title_snapshot
    fields = {"title": title, "level": 2}
    spec = BlockSpec(type="chart", title=title, level=2)

    if code == "text":
        text = ctx.protocol_content(protocol).text(block.id)
        return RichTextBlock(**fields, content=markdown_to_rich(text.content if text else ""))
    if code == "todo":
        return _todo_block(ctx.protocol_content(protocol).block_todos(block.id), fields)
    if code == "image":
        images = [
            _image_ref(ctx, row.StoredFile, row.ProtocolImage.caption or row.ProtocolImage.title or row.StoredFile.original_name)
            for row in ctx.protocol_content(protocol).images(block.id)
        ]
        return ImageGalleryBlock(**fields, images=images, columns=1)
    if code == "form":
        return _form_block(ctx, config, fields)
    if code == "event_list":
        return _event_list_block(ctx, protocol, config, fields)
    if code == "bullet_list":
        return BulletListBlock(**fields, items=[str(item) for item in (config.get("bullet_items") or []) if str(item).strip()])
    if code == "attendance":
        return AttendanceBlock(**fields, entries=people_provider.attendance_entries(ctx, config))
    if code == "session_date":
        return _session_date_block(config, fields)
    if code == "matrix":
        return MatrixBlock(**fields, tables=matrix_tables(ctx, protocol, config))
    if code == "finance_balance":
        return _finance_balance_block(ctx, protocol, config, fields)
    if code == "finance_transactions":
        return _finance_transactions_block(ctx, protocol, config, fields)
    if code == "finance_decision":
        return _finance_decision_block(ctx, protocol, block, fields)
    if code == "fine_list":
        # Bussen sind Personendaten: ohne reports.personal nur die eigenen (wie GET /api/fines,
        # /protocols/{id}/fines und der Baustein «Bussen»), die übrigen als Platzhalter
        own_participant_id = None if ctx.full_for(protocol) else ctx.own_fines_participant_id()
        table = finance_provider.protocol_fines(ctx, protocol, config, only_participant_id=own_participant_id)
        hidden = finance_provider.protocol_fines(ctx, protocol, config).row_count() - table.row_count() if own_participant_id is not None else 0
        if table.row_count() and not ctx.full_for(protocol):
            ctx.note_used("fines_all")  # Entwurf: Bussen aller nur mit reports.personal (HIGH-1)
        return FinesBlock(**fields, table=table, restricted=ctx.restriction_note("finesHidden", count=hidden) if hidden else None)
    if code == "chart":
        if config.get("chart_type") in FINE_CHARTS and not ctx.fines_on():
            return None  # Bussen-Diagramm bei ausgeschalteten Bussen weglassen
        return _chart_block(ctx, config, spec)
    if code == "entry_exit":
        joins, leaves = people_provider.entry_exit_from_config(config)
        return EntryExitBlock(**fields, joins=joins, leaves=leaves)
    if code == "session_notes":
        return SessionNotesBlock(**fields, content=markdown_to_rich(protocol.session_notes or "", hard_breaks=True))
    return StaticTextBlock(**fields, content=markdown_to_rich(block.description_snapshot or ""))


def invitation_visible(configuration_json: dict | None) -> bool:
    """Traktandum erscheint in Einladung und Traktandenliste (Schalter in der Protokollvorlage,
    TemplateElement.configuration_json["invitation_visible"], Standard an)."""
    return (configuration_json or {}).get("invitation_visible", True) is not False


def _hidden_from_invitation(ctx: BuildContext, elements: list) -> set[int]:
    from app.models import TemplateElement

    template_element_ids = {element.template_element_id for element in elements if element.template_element_id is not None}
    if not template_element_ids:
        return set()
    hidden = {row.id for row in ctx.db.scalars(select(TemplateElement).where(TemplateElement.id.in_(template_element_ids))) if not invitation_visible(row.configuration_json)}
    return {element.id for element in elements if element.template_element_id in hidden}


def removed_in_editor(block: ProtocolElementBlock) -> bool:
    """Im Editor entfernter Termin einer Serie («Termin entfernen», protocol-editor.tsx
    setEventBlockVisible): der Block bleibt als Merker stehen (manually_hidden, damit Folgeprotokolle
    ihn nicht neu erzeugen), ``export_visible_snapshot`` aber unverändert - ohne diese Prüfung
    erschien er mit seinen leeren Vorgaben im PDF."""
    return bool((block.configuration_snapshot_json or {}).get("manually_hidden"))


def _template_rows(ctx: BuildContext, template_element_ids: set[int]) -> dict[int, tuple[Any, Any]]:
    """TemplateElement-ID → (TemplateElement, ElementDefinition) der Vorlage des Protokolls."""
    from app.models import ElementDefinition, TemplateElement

    if not template_element_ids:
        return {}
    rows = ctx.db.execute(
        select(TemplateElement, ElementDefinition)
        .join(ElementDefinition, ElementDefinition.id == TemplateElement.element_definition_id)
        .where(TemplateElement.id.in_(template_element_ids))
    )
    return {template_element.id: (template_element, definition) for template_element, definition in rows}


def _definition_block_id(definition: Any, source_sort_index: Any) -> Any:
    if definition is None or source_sort_index is None:
        return None
    for block in (definition.configuration_json or {}).get("blocks", []):
        if block.get("sort_index") == source_sort_index:
            return block.get("id")
    return None


def _norm_title(value: Any) -> str:
    return " ".join(str(value or "").split()).casefold()


def _apply_block_title_rule(mapped: Any, block: ProtocolElementBlock, section_titles: tuple[Any, ...]) -> Any:
    """Blocktitel als Unterüberschrift nur, wenn er gesetzt ist, «Titel im PDF als Untertitel»
    nicht aus ist und er nicht gleich dem Traktandentitel ist (ohne Gross/klein, Leerzeichen) -
    1.16, Fehler «doppelter Titel»."""
    if mapped is None or not getattr(mapped, "title", None):
        return mapped
    config = block.configuration_snapshot_json or {}
    if config.get("title_as_subtitle") is False or _norm_title(mapped.title) in {_norm_title(t) for t in section_titles if t}:
        mapped.title = None
    return mapped


def _with_source(mapped: Any, template_element: Any, block_id: Any) -> Any:
    """Herkunft des Bausteins in der Sitzungsvorlage: Schlüssel seiner Darstellung im Designer
    (DataBlockNode.block_appearance, vom Compiler angewendet)."""
    if mapped is not None and template_element is not None:
        mapped.source = block_source(template_element.public_id, block_id)
    return mapped


def element_blocks(ctx: BuildContext, protocol: Protocol | None, *, element_ref: Any = None, include_session_todos: bool = True, invitation_only: bool = False) -> list[ElementModel]:
    """Alle exportsichtbaren Elemente (oder eines) eines Protokolls als ``protocol_element``.
    ``invitation_only``: nur Traktanden, die in Einladung/Traktandenliste erscheinen.
    In der Vorschau des Vorlagen-Editors (``ctx.session_template``) bestimmt die Vorlage
    Traktanden, Reihenfolge und Sichtbarkeit (session_template_blocks)."""
    from app.services.responsible_label_service import resolve_display_section_titles_batch

    if ctx.session_template is not None and element_ref is None:
        return session_template_blocks(ctx, protocol, include_session_todos=include_session_todos, invitation_only=invitation_only)
    if protocol is None:
        raise DocumentNotFoundError("Protocol")
    content = ctx.protocol_content(protocol)
    elements = list(content.elements)
    if element_ref is not None:
        from app.models import ProtocolElement

        element_id = ctx.ref_to_internal_id(ProtocolElement, element_ref)
        elements = [element for element in elements if element.id == element_id]
        if not elements:
            raise DocumentNotFoundError("ProtocolElement")
    if invitation_only:
        hidden = _hidden_from_invitation(ctx, elements)
        elements = [element for element in elements if element.id not in hidden]
    titles = resolve_display_section_titles_batch(ctx.db, elements, protocol.status, protocol.tenant_id)
    agenda_by_element, agenda_other = _agenda_blocks(ctx, protocol)
    # Darstellung der Bausteine gilt live aus der Vorlage (wie «In Einladung zeigen»)
    template_rows = _template_rows(ctx, {element.template_element_id for element in elements if element.template_element_id is not None})
    result: list[ElementModel] = []
    for element in elements:
        # Im Protokoll ausgeblendete Traktanden (Editor 1a) erscheinen wie nicht exportierte nicht
        if not element.export_visible_snapshot or not element.is_visible_snapshot:
            continue
        section_title = titles.get(element.id) or element.section_name_snapshot
        if trim_section_name(section_title).lower() == SESSION_NOTES_SECTION:
            continue
        template_element, definition = template_rows.get(element.template_element_id, (None, None))
        children = []
        for block in content.blocks(element.id):
            if not block.export_visible_snapshot or removed_in_editor(block):
                continue
            source = (block.configuration_snapshot_json or {}).get("source_sort_index")
            mapped = _with_source(map_block(ctx, protocol, block), template_element, _definition_block_id(definition, source))
            mapped = _apply_block_title_rule(
                mapped, block, (section_title, element.element_title_snapshot, element.section_name_snapshot)
            )
            if mapped is not None:
                mapped.origin = str(block.public_id)
                children.append(mapped)
        # Anliegen (agenda_item) erscheinen ohne eigenen Block unter ihrem Punkt.
        children.extend(agenda_by_element.get(element.id, []))
        # Dynamische Sitzungs-Todos: Todos mit dem Abschnittsnamen als Tag.
        tag = trim_section_name(section_title).lower()
        if include_session_todos and tag:
            rows = content.todos_by_tag(tag)
            if rows:
                children.append(_todo_block(rows, {"title": None, "title_key": "label.sessionTodos", "level": 2}))
        title_plain, responsible = _split_responsible(element, section_title)
        result.append(ElementModel(title=section_title, title_plain=title_plain, responsible=responsible, level=1, children=children, origin=str(element.public_id)))
    if element_ref is None and agenda_other:
        result.append(ElementModel(title=None, title_key="label.agendaOther", level=1, children=agenda_other))
    return result


# Bausteine, deren Inhalt nur aus der Konfiguration kommt: in der Vorschau ohne Sitzung echt
# dargestellt; alle übrigen erscheinen dort als Platzhalter mit ihrem Titel.
_CONFIG_ONLY_TYPES = frozenset({"bullet_list", "form", "attendance", "entry_exit", "display", "static_text"})


def _transient_block(definition: Any, block: dict) -> ProtocolElementBlock:
    """Protokollblock im Speicher (nie gespeichert) aus einem Vorlagen-Baustein."""
    return ProtocolElementBlock(
        id=None,
        element_definition_id=definition.id,
        element_type_id=block["element_type_id"],
        render_type_id=block["render_type_id"],
        title_snapshot=block.get("title") or "",
        display_title_snapshot=block.get("title"),
        description_snapshot=block.get("description"),
        block_title_snapshot=block.get("block_title"),
        is_editable_snapshot=True,
        sort_index=block.get("sort_index", 0),
        configuration_snapshot_json=dict(block.get("configuration_json") or {}),
    )


def _placeholder_block(block: dict) -> RichTextBlock:
    title = block.get("block_title") or block.get("title")
    return RichTextBlock(title=title, level=2, hide_if_empty=False, content=markdown_to_rich(str(block.get("default_content") or "")))


def session_template_structure(db: Any, template: Any) -> list[dict[str, Any]]:
    """Traktanden und exportierte Bausteine einer Sitzungsvorlage für den Designer: je Baustein
    Schlüssel (block_source), Titel, Element-Typ und die Elementarten, deren Darstellung er
    übersteuern kann. Sitzungsnotizen erscheinen nie im PDF und fehlen deshalb."""
    from app.documents.appearance import APPEARANCE_KINDS_BY_ELEMENT_TYPE
    from app.models import ElementDefinition, TemplateElement
    from app.services.block_behavior import resolve_block_behavior

    rows = db.execute(
        select(TemplateElement, ElementDefinition)
        .join(ElementDefinition, ElementDefinition.id == TemplateElement.element_definition_id)
        .where(TemplateElement.template_id == template.id, ElementDefinition.tenant_id == template.tenant_id)
        .order_by(TemplateElement.sort_index.asc(), TemplateElement.id.asc())
    )
    result: list[dict[str, Any]] = []
    for template_element, definition in rows:
        title = definition.title
        if trim_section_name(title).lower() == SESSION_NOTES_SECTION:
            continue
        blocks = []
        definition_blocks = sorted((definition.configuration_json or {}).get("blocks", []), key=lambda item: (item.get("sort_index", 0), item.get("id", 0)))
        for block in definition_blocks:
            code = element_type_code(block["element_type_id"])
            if code == "session_notes" or not resolve_block_behavior(template_element.configuration_json, block)["export_visible"]:
                continue
            blocks.append({
                "key": block_source(template_element.public_id, block.get("id")),
                "title": block.get("block_title") or block.get("title") or "",
                "element_type": code,
                "element_type_id": block["element_type_id"],
                "appearance_kinds": list(APPEARANCE_KINDS_BY_ELEMENT_TYPE.get(code, ())),
            })
        result.append({"id": template_element.public_id, "title": title, "blocks": blocks})
    return result


def session_template_blocks(ctx: BuildContext, protocol: Protocol | None, *, include_session_todos: bool = True, invitation_only: bool = False) -> list[ElementModel]:
    """Vorschau im Vorlagen-Editor: Traktanden und Bausteine in Reihenfolge und Sichtbarkeit der
    Vorlage (ungespeicherte Änderungen sind dort sofort gespeichert), Inhalte aus der gewählten
    bzw. letzten Sitzung. Bausteine ohne Inhalt in der Sitzung erscheinen als Platzhalter."""
    from app.models import ElementDefinition, TemplateElement
    from app.services.block_behavior import resolve_block_behavior
    from app.services.responsible_label_service import resolve_display_section_titles_batch

    template = ctx.session_template
    rows = list(ctx.db.execute(
        select(TemplateElement, ElementDefinition)
        .join(ElementDefinition, ElementDefinition.id == TemplateElement.element_definition_id)
        .where(TemplateElement.template_id == template.id, ElementDefinition.tenant_id == template.tenant_id)
        .order_by(TemplateElement.sort_index.asc(), TemplateElement.id.asc())
    ))
    content = ctx.protocol_content(protocol) if protocol is not None else None
    elements = list(content.elements) if content is not None else []
    by_template_element = {element.template_element_id: element for element in elements if element.template_element_id is not None}
    titles = resolve_display_section_titles_batch(ctx.db, elements, protocol.status, protocol.tenant_id) if protocol is not None else {}
    agenda_by_element, agenda_other = _agenda_blocks(ctx, protocol) if protocol is not None else ({}, [])
    result: list[ElementModel] = []
    for template_element, definition in rows:
        if invitation_only and not invitation_visible(template_element.configuration_json):
            continue
        if not template_element.is_visible:
            continue
        element = by_template_element.get(template_element.id)
        section_title = (titles.get(element.id) if element is not None else None) or (element.section_name_snapshot if element is not None else definition.title)
        if trim_section_name(section_title).lower() == SESSION_NOTES_SECTION:
            continue
        existing: dict[Any, list[ProtocolElementBlock]] = {}
        if element is not None:
            for block in content.blocks(element.id):
                source = (block.configuration_snapshot_json or {}).get("source_sort_index", block.sort_index)
                existing.setdefault(source, []).append(block)
        children: list[Any] = []
        definition_blocks = sorted((definition.configuration_json or {}).get("blocks", []), key=lambda item: (item.get("sort_index", 0), item.get("id", 0)))
        for block in definition_blocks:
            if not resolve_block_behavior(template_element.configuration_json, block)["export_visible"]:
                continue
            matches = existing.get(block.get("sort_index"), [])
            if matches and protocol is not None:
                # Auch wenn alle Termine entfernt wurden: kein Platzhalter für den Baustein
                for match in matches:
                    if removed_in_editor(match):
                        continue
                    mapped = _with_source(map_block(ctx, protocol, match), template_element, block.get("id"))
                    if mapped is not None:
                        mapped.origin = str(match.public_id)
                        children.append(mapped)
                continue
            code = element_type_code(block["element_type_id"])
            if code == "fine_list" and not ctx.fines_on():
                continue  # Bussen ausgeschaltet: auch keinen Platzhalter zeigen
            if code in _CONFIG_ONLY_TYPES or (protocol is not None and code not in {"text", "todo", "image", "session_notes"}):
                mapped = map_block(ctx, protocol, _transient_block(definition, block)) if protocol is not None or code in _CONFIG_ONLY_TYPES else None
                if mapped is not None:
                    mapped.hide_if_empty = False
                    children.append(_with_source(mapped, template_element, block.get("id")))
                    continue
            children.append(_with_source(_placeholder_block(block), template_element, block.get("id")))
        if element is not None:
            children.extend(agenda_by_element.get(element.id, []))
            tag = trim_section_name(section_title).lower()
            if include_session_todos and tag and protocol is not None:
                todo_rows = content.todos_by_tag(tag)
                if todo_rows:
                    children.append(_todo_block(todo_rows, {"title": None, "title_key": "label.sessionTodos", "level": 2}))
        title_plain, responsible = _split_responsible(element, section_title) if element is not None else (None, None)
        result.append(ElementModel(title=section_title, title_plain=title_plain, responsible=responsible, level=1, children=children))
    if agenda_other:
        result.append(ElementModel(title=None, title_key="label.agendaOther", level=1, children=agenda_other))
    return result


def _agenda_blocks(ctx: BuildContext, protocol: Protocol) -> tuple[dict[int, list[RichTextBlock]], list[RichTextBlock]]:
    """Anliegen des Protokolls je Element; ohne passendes Element in der zweiten Liste."""
    from app.services.agenda_item_service import AgendaItemService

    agenda = AgendaItemService()
    items = agenda.items_for_protocol(ctx.db, protocol)
    placements = agenda.placements(ctx.db, protocol, items)
    by_element: dict[int, list[RichTextBlock]] = {}
    other: list[RichTextBlock] = []
    for item in items:
        block = RichTextBlock(
            title=None,
            level=2,
            content=[Paragraph(c=[TextSpan(v=item.title, b=True)]), *markdown_to_rich(item.body or "")],
        )
        element_id = placements.get(item.id)
        if element_id is None:
            other.append(block)
        else:
            by_element.setdefault(element_id, []).append(block)
    return by_element, other


# ── Matrix ──────────────────────────────────────────────────────────────────


def _matrix_cell(column: dict, row_id: str) -> dict:
    values = column.get("row_values") or column.get("values") or {}
    cell = values.get(row_id) if isinstance(values, dict) else None
    return cell if isinstance(cell, dict) else {}


def _matrix_events(ctx: BuildContext, protocol: Protocol, row_config: dict, column: dict) -> list[Any]:
    event_filter = normalize_event_filter(row_config.get("event_filter"), default_range_mode="future")
    return filter_events(ctx.db, event_provider.tenant_events(ctx), event_filter, protocol=protocol, column=column)


def _matrix_event_lines(ctx: BuildContext, protocol: Protocol, row: dict, column: dict) -> list[Any]:
    row_config = row.get("row_config") if isinstance(row.get("row_config"), dict) else {}
    events = _matrix_events(ctx, protocol, row_config, column)
    show_date = bool(row_config.get("event_show_date", True))
    show_count = bool(row_config.get("event_show_participant_count", False))
    gray_past = bool(row_config.get("event_gray_past", True))
    spans: list[Any] = []
    for event in events:
        end = event.event_end_date or event.event_date
        line = format_date_range(event.event_date, end) if show_date else event.title
        if show_count and event.participant_count:
            line = f"{line} ({event.participant_count})"
        if not line.strip():
            continue
        if spans:
            spans.append(LineBreak())
        spans.append(TextSpan(v=line, muted=bool(gray_past and end < protocol.protocol_date)))
    return [Paragraph(c=spans)] if spans else []


def _embedded_block(ctx: BuildContext, protocol: Protocol, embedded: dict, column: dict | None) -> list[Any]:
    try:
        type_id = int(embedded.get("element_type_id") or 0)
    except (TypeError, ValueError):
        return []
    config = embedded.get("configuration_snapshot_json") if isinstance(embedded.get("configuration_snapshot_json"), dict) else {}
    code = element_type_code(type_id)
    if code in ("text", "static_text"):
        return markdown_to_rich(str(embedded.get("text_content") or ""))
    if code == "todo":
        items = [item for item in (config.get("todo_items") or []) if isinstance(item, dict) and str(item.get("task") or "").strip()]
        return [BulletList(items=[[Paragraph(c=[TextSpan(v=("☑ " if item.get("done") else "☐ ") + str(item["task"]).strip())])] for item in items])] if items else []
    if code == "image":
        labels = [str(item.get("caption") or item.get("url") or "").strip() for item in (config.get("images") or []) if isinstance(item, dict)]
        return _rich_lines("\n".join(label for label in labels if label))
    if code == "form":
        block = _form_block(ctx, config, {})
        if isinstance(block, ListTableBlock):
            rows = [[cell.v for cell in row.cells] for group in block.table.groups for row in group.rows]
            header = [column.label or "" for column in block.table.columns]
            return [InlineTable(header=header, rows=rows)] if rows else []
        rows = [[row.label, " ".join(span.v for node in row.value for span in getattr(node, "c", []) if isinstance(span, TextSpan))] for row in block.rows]
        return [InlineTable(rows=rows)] if rows else []
    if code == "event_list":
        # Je Termin eine Zeile; vergangene gedämpft wie in der Terminliste (event_gray_past)
        block = _event_list_block(ctx, protocol, config, {}, column)
        spans: list[Any] = []
        for group in block.table.groups:
            for row in group.rows:
                line = " · ".join(cell.v for cell in row.cells if cell.v and cell.v != "–")
                if not line:
                    continue
                if spans:
                    spans.append(LineBreak())
                spans.append(TextSpan(v=line, muted=row.muted))
        return [Paragraph(c=spans)] if spans else []
    if code == "bullet_list":
        items = [str(item).strip() for item in (config.get("bullet_items") or []) if str(item or "").strip()]
        return [BulletList(items=[[Paragraph(c=[TextSpan(v=item)])] for item in items])] if items else []
    if code == "attendance":
        entries = people_provider.attendance_entries(ctx, config)
        rows: list[Any] = []
        for entry in entries:
            if rows:
                rows.append(LineBreak())
            rows.append(TextSpan(v=f"{entry.name}: "))
            rows.append(TextSpan(v="–", key=f"attendanceStatus.{entry.status}" if entry.status else None))
        return [Paragraph(c=rows)] if rows else []
    if code == "session_date":
        label = str(config.get("session_label") or "").strip()
        date_text = _session_date_text(config)
        spans: list[Any] = [TextSpan(v=label, key=None if label else "label.nextSession"), TextSpan(v=": ")]
        spans.append(TextSpan(v=date_text) if date_text else TextSpan(v="", key="label.open"))
        return [Paragraph(c=spans)]
    return []


def _single_value(ctx: BuildContext, protocol: Protocol, value_type: str, cell: dict, row: dict, column: dict) -> list[Any]:
    from app.models import Event, Participant

    if value_type == "participant":
        participant = ctx.entity_by_ref(Participant, cell.get("participant_id") or row.get("template_participant_id"))
        return _rich_lines(participant.display_name if participant else "")
    if value_type == "participants":
        refs = cell.get("participant_ids") or row.get("template_participant_ids") or []
        names = [participant.display_name for participant in (ctx.entity_by_ref(Participant, ref) for ref in refs) if participant]
        return _rich_lines(", ".join(names))
    if value_type == "event":
        event = ctx.entity_by_ref(Event, cell.get("event_id") or row.get("template_event_id"))
        return _rich_lines(event_provider.event_inline_label(event) if event else "")
    if value_type == "events":
        row_config = row.get("row_config") if isinstance(row.get("row_config"), dict) else {}
        events = _matrix_events(ctx, protocol, row_config, column)
        return _rich_lines("\n".join(event_provider.event_inline_label(event, row_config) for event in events))
    return _rich_lines(str(cell.get("text_value") or row.get("template_value") or "").strip())


def _matrix_value(ctx: BuildContext, protocol: Protocol, row: dict, column: dict) -> list[Any]:
    cell = _matrix_cell(column, str(row.get("id") or ""))
    embedded = cell.get("embedded_block")
    if isinstance(embedded, dict) and embedded.get("element_type_id"):
        return _embedded_block(ctx, protocol, embedded, column)
    row_type = str(row.get("row_type") or "text")
    if row_type not in {"text", "participant", "participants", "event", "events"}:
        try:
            embedded_type = int(row_type)
        except (TypeError, ValueError):
            return []
        if element_type_code(embedded_type) == "event_list":
            return _matrix_event_lines(ctx, protocol, row, column)
        return []
    return _single_value(ctx, protocol, row_type, cell, row, column)


def matrix_tables(ctx: BuildContext, protocol: Protocol, config: dict) -> list[TableData]:
    """Matrix in Gruppen zu drei Spalten (wie bisher), Zellen als Rich Text."""
    rows = sorted(config.get("rows") or [], key=lambda entry: (entry.get("sort_index", 0), str(entry.get("id", ""))))
    columns = [column for column in (config.get("columns") or []) if isinstance(column, dict) and not column.get("hidden")]
    if not rows or not columns:
        return []
    left_heading = str(config.get("left_column_heading") or "").strip()
    tables: list[TableData] = []
    for start in range(0, len(columns), 3):
        group = columns[start:start + 3]
        table_columns = [TableColumn(key="label", label=left_heading or "", width="auto")] + [
            TableColumn(key=f"c{index}", label=str(column.get("title") or "").strip(), width="fill") for index, column in enumerate(group)
        ]
        table_rows: list[TableRow] = []
        for row in rows:
            values = [_matrix_value(ctx, protocol, row, column) for column in group]
            if not any(values):
                continue
            label = str(row.get("label") or "").strip()
            table_rows.append(TableRow(cells=[text_cell(label), *(Cell(k="rich", rich=value) for value in values)]))
        if table_rows:
            show_header = bool(left_heading or any(str(column.get("title") or "").strip() for column in group))
            tables.append(TableData(columns=table_columns, groups=[TableGroup(rows=table_rows)], show_header=show_header))
    return tables


# ── Katalog-Provider ────────────────────────────────────────────────────────


# Inhaltsfilter der Elemente (Kurz-/Beschlussprotokoll): erlaubte Kind-Blöcke, None = alle
_TEXT_BLOCKS = frozenset({"richtext", "static_text", "bullet_list", "form", "session_date", "session_notes"})
CONTENT_FILTERS: dict[str, frozenset[str] | None] = {"all": None, "text": _TEXT_BLOCKS, "text_and_todos": _TEXT_BLOCKS | {"todo_table"}}


def provide_protocol_element(ctx: BuildContext, spec: BlockSpec, params: ProtocolElementParams):
    if ctx.session_template is not None and params.protocol_id is None and params.element_id is None:
        # Vorlagen-Editor: auch ohne bisherige Sitzung (dann nur Platzhalter und Konfiguration)
        protocol = ctx.protocol
        if protocol is not None:
            ctx.ensure_can_read_protocol(protocol.id)
    else:
        protocol = resolve_protocol(ctx, params.protocol_id)
        if params.protocol_id is None or (ctx.protocol is not None and protocol.id == ctx.protocol.id):
            _refresh_membership(ctx, protocol)
    blocks = _element_blocks_for(ctx, protocol, params)
    if params.titles_only:
        return [BulletListBlock(**spec_fields(spec), items=[block.title or "" for block in blocks if block.title])]
    allowed = CONTENT_FILTERS.get(params.content)
    for block in blocks:
        block.children = [
            child
            for child in block.children
            if (allowed is None or child.type in allowed) and (params.include_images or child.type not in ("image", "image_gallery"))
        ]
    if spec.title and len(blocks) == 1:
        blocks[0].title = spec.title
    for block in blocks:
        block.hide_if_empty = spec.hide_if_empty
        block.level = spec.level
        for child in block.children:
            child.level = min(spec.level + 1, 4)
    return blocks


def _element_blocks_for(ctx: BuildContext, protocol: Protocol | None, params: ProtocolElementParams) -> list[ElementModel]:
    """``element_blocks`` - in der PDF-Abdeckung (``ctx.reuse_protocol_elements``) einmal je
    Protokoll und Parametern gemappt und danach als Kopie wiederverwendet (der Aufrufer
    verändert die Blöcke). Sonst wie bisher bei jedem Aufruf neu."""
    def build() -> list[ElementModel]:
        return element_blocks(ctx, protocol, element_ref=params.element_id, include_session_todos=params.include_session_todos, invitation_only=params.invitation_only)

    if not ctx.reuse_protocol_elements or protocol is None or ctx.session_template is not None:
        return build()
    key = ("protocol_element_blocks", protocol.id, str(params.element_id), params.include_session_todos, params.invitation_only)
    # Flache Kopien genügen: der Aufrufer filtert die Kinderliste und setzt Titel/Ebenen an
    # Traktandum und Kind, nichts tiefer. Eine tiefe Kopie kostete so viel wie neu zu mappen.
    return [
        block.model_copy(update={"children": [child.model_copy() for child in block.children]})
        for block in ctx.memo(key, build)
    ]


def _refresh_membership(ctx: BuildContext, protocol: Protocol) -> None:
    """Mitgliedschaftsblöcke offener Protokolle nachführen (wie vor jedem früheren Export).
    Ohne Commit: der Render-Service committet, die Vorschau rollt zurück. Einmal je Aufbau:
    ein zweiter Traktanden-Baustein derselben Vorlage fände nichts Neues, verwürfe aber die
    schon geladenen Inhalte."""
    from app.services.protocol_service import ProtocolService

    if not ctx.first_time(("refresh_membership", protocol.id)):
        return
    ProtocolService().refresh_membership_blocks(ctx.db, protocol.id, commit=False)
    ctx.forget_protocol_content(protocol.id)


def provide_session_date(ctx: BuildContext, spec: BlockSpec, params: SessionDateParams):
    if params.session_date is not None:
        return [SessionDateBlock(**spec_fields(spec), label=params.label, date=format_date(params.session_date))]
    if params.protocol_id is None and ctx.protocol is None:
        return [SessionDateBlock(**spec_fields(spec), label=params.label, date=None)]
    protocol = resolve_protocol(ctx, params.protocol_id)
    content = ctx.protocol_content(protocol)
    for element in content.elements:
        for block in content.blocks(element.id):
            if element_type_code(block.element_type_id) == "session_date":
                result = _session_date_block(block.configuration_snapshot_json or {}, spec_fields(spec))
                result.origin = str(block.public_id)
                if params.label:
                    result.label = params.label
                return [result]
    return [SessionDateBlock(**spec_fields(spec), label=params.label, date=None)]


def provide_session_notes(ctx: BuildContext, spec: BlockSpec, params: ProtocolRefParams):
    protocol = resolve_protocol(ctx, params.protocol_id)
    return [SessionNotesBlock(**spec_fields(spec), content=markdown_to_rich(protocol.session_notes or "", hard_breaks=True))]


def _protocol_block(ctx: BuildContext, ref: Any) -> tuple[Protocol, ProtocolElementBlock]:
    from app.models import ProtocolElement

    block_id = ctx.ref_to_internal_id(ProtocolElementBlock, ref)
    block = ctx.db.get(ProtocolElementBlock, block_id) if block_id else None
    element = ctx.db.get(ProtocolElement, block.protocol_element_id) if block is not None else None
    protocol = ctx.db.get(Protocol, element.protocol_id) if element is not None else None
    if protocol is None or protocol.tenant_id != ctx.tenant_id:
        raise DocumentNotFoundError("ProtocolElementBlock")
    ctx.ensure_can_read_protocol(protocol.id)
    return protocol, block


def provide_matrix(ctx: BuildContext, spec: BlockSpec, params: ProtocolBlockRefParams):
    if params.protocol_block_id is None:
        return [MatrixBlock(**spec_fields(spec), tables=[])]
    protocol, block = _protocol_block(ctx, params.protocol_block_id)
    if element_type_code(block.element_type_id) != "matrix":
        raise DocumentNotFoundError("ProtocolElementBlock")
    title = spec.title if spec.title is not None else (block.block_title_snapshot or block.title_snapshot)
    return [MatrixBlock(**spec_fields(spec, title=title), tables=matrix_tables(ctx, protocol, block.configuration_snapshot_json or {}), origin=str(block.public_id))]


def provide_image(ctx: BuildContext, spec: BlockSpec, params: ImageParams):
    if params.file_id is None:
        return [ImageBlock(**spec_fields(spec), image=None)]
    stored_file = ctx.require_entity(StoredFile, params.file_id)
    if ctx.user is not None:
        from app.services.access_service import AccessService

        try:
            # Einbetten in ein Dokument = Weitergabe: nur Rollenrechte, keine Kontext-Freigabe (Phase 5)
            AccessService().ensure_can_read_stored_file(ctx.db, ctx.user, stored_file.id, allow_context_grant=False)
        except Exception as exc:  # HTTPException aus dem Access-Service → Rechtefehler
            from app.documents.context import DocumentPermissionError

            raise DocumentPermissionError("file") from exc
    # Bild aus Fotos bzw. Ablage: Marke = Einbettungsregel (_ensure_role_can_read_stored_file).
    # Fremde Exporte verlangen dann photos.read bzw. files.read oder meetings.read_drafts
    # (permissions.lacking_export_access). Ein Protokollbild ist über sein Protokoll lesbar und
    # bekommt keine Marke.
    from app.repositories.access_repository import AccessRepository

    repository = AccessRepository()
    if not repository.protocol_ids_for_stored_file(ctx.db, stored_file_id=stored_file.id):
        ctx.used_access.add("photos" if repository.stored_file_is_media(ctx.db, stored_file_id=stored_file.id) else "files")
    return [ImageBlock(**spec_fields(spec), image=_image_ref(ctx, stored_file, params.caption))]


def provide_image_gallery(ctx: BuildContext, spec: BlockSpec, params: ImageGalleryParams):
    images = []
    if params.file_ids:
        for ref in params.file_ids:
            image = provide_image(ctx, BlockSpec(type="image"), ImageParams(file_id=ref))[0].image
            if image is not None:
                images.append(image)
    elif params.protocol_id is not None or ctx.protocol is not None:
        protocol = resolve_protocol(ctx, params.protocol_id)
        content = ctx.protocol_content(protocol)
        for element in content.elements:
            for block in content.blocks(element.id):
                if element_type_code(block.element_type_id) == "image" and block.export_visible_snapshot:
                    for row in content.images(block.id):
                        images.append(_image_ref(ctx, row.StoredFile, row.ProtocolImage.caption or row.ProtocolImage.title))
    return [ImageGalleryBlock(**spec_fields(spec), images=images, columns=params.columns)]
