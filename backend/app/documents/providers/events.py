"""Termine: Tabelle (Spalten wie im Element-Editor), Monatskalender, Jahresprogramm.

Sichtbarkeit wie ``GET /api/events``: automatisch erzeugte «Nächster Hock»-Platzhalter ohne
Protokoll erscheinen nicht. Filter über den gemeinsamen Terminfilter (event_filter.py)."""
from __future__ import annotations

import calendar
from datetime import date
from sqlalchemy import exists, or_, select

from app.documents.catalog import BlockSpec, EventAgendaParams, EventCalendarParams, EventSelectionParams, EventTableParams
from app.documents.context import BuildContext, DocumentNotFoundError, format_date, format_date_range
from app.documents.model import (
    AgendaItem,
    AgendaMonth,
    CalendarEvent,
    CalendarMonth,
    Cell,
    EventAgendaBlock,
    EventCalendarMonthBlock,
    EventTableBlock,
    TableColumn,
    TableData,
    TableGroup,
    TableRow,
    Tag,
)
from app.documents.providers.common import col, safe_color, spec_fields, split_tag_text, tags_cell, text_cell
from app.documents.richtext import markdown_to_rich
from app.models import Event, Participant, Protocol, Tenant
from app.repositories.event_repository import visible_event_condition
from app.services.content_access import INTERNAL, effective_level_expr
from app.services.event_filter import apply_export_filter, default_event_filter, filter_events, normalize_event_filter, split_tags

EVENT_COLUMN_ORDER = [
    "date", "tag", "title", "description", "participant_count", "spezial_count1", "spezial_count2", "spezial_count3", "location",
    "organizers", "cancelled",
]
COUNT_COLUMNS = ("spezial_count1", "spezial_count2", "spezial_count3")


def tenant_events(ctx: BuildContext) -> list[Event]:
    """Alle Termine des Mandanten, einmal je Aufbau geladen (jede Terminliste filtert daraus).

    Klassifizierung (K6): nur Termine bis «intern». Ein Dokument (PDF, Tabelle, ICS, Markdown)
    wird gespeichert und von anderen gelesen, seine Stufe kennt keine Termine - vertrauliche
    Termine kommen darum in keine Terminliste eines Dokuments (wie im Kalender-Abo ohne Inhalt)."""
    events = ctx.memo(
        ("tenant_events", ctx.tenant_id),
        lambda: list(
            ctx.db.scalars(
                select(Event)
                .where(Event.tenant_id == ctx.tenant_id, visible_event_condition(), effective_level_expr(Event) <= INTERNAL)
                .order_by(Event.event_date.asc(), Event.id.asc())
            )
        ),
    )
    return list(events)


def tag_config(ctx: BuildContext) -> dict:
    tenant = ctx.db.get(Tenant, ctx.tenant_id)
    return (tenant.tag_config_json or {}) if tenant is not None else {}


def select_events(ctx: BuildContext, params: EventSelectionParams, *, default_range_mode: str = "all") -> list[Event]:
    events = tenant_events(ctx)
    if params.export_filter is not None:
        # Export-Dialog: ersetzt die Auswahl der Vorlage (event_filter.apply_export_filter)
        try:
            return apply_export_filter(ctx.db, events, params.export_filter.model_dump(), tenant_id=ctx.tenant_id, today=ctx.today)
        except LookupError as exc:
            raise DocumentNotFoundError("cycle_config") from exc
    if params.event_filter:
        normalized = normalize_event_filter(params.event_filter, default_range_mode=default_range_mode)
        # Schalter des Bausteins gilt auch mit gespeichertem Filter (einer von beiden genügt)
        normalized["include_holidays"] = normalized["include_holidays"] or params.include_holidays
        selected = filter_events(ctx.db, events, normalized, protocol=ctx.reference_protocol())
    else:
        event_filter = default_event_filter(range_mode="all")
        event_filter["include_holidays"] = params.include_holidays
        if params.tags:
            event_filter["tags"] = split_tags(params.tags)
        selected = filter_events(ctx.db, events, event_filter, protocol=ctx.reference_protocol())
        if params.date_from is not None:
            selected = [event for event in selected if (event.event_end_date or event.event_date) >= params.date_from]
        if params.date_to is not None:
            selected = [event for event in selected if event.event_date <= params.date_to]
    if not params.include_cancelled:
        selected = [event for event in selected if not event.is_cancelled]
    return selected


def organizer_names(ctx: BuildContext, events: list[Event]) -> dict[int, str]:
    ids = {int(pid) for event in events for pid in (event.organizer_ids or []) if str(pid).isdigit()}
    if not ids:
        return {}
    names = dict(
        ctx.db.execute(select(Participant.id, Participant.display_name).where(Participant.id.in_(ids), Participant.tenant_id == ctx.tenant_id)).all()
    )
    return {
        event.id: ", ".join(names[int(pid)] for pid in (event.organizer_ids or []) if str(pid).isdigit() and int(pid) in names)
        for event in events
    }


def event_columns(columns: list[str], aliases: dict[str, str] | None = None) -> list[TableColumn]:
    """``aliases``: eigene Namen der Zahlen-Spezialfelder (Mandant), sonst der Standardname."""
    wanted = [key for key in EVENT_COLUMN_ORDER if key in columns]
    content_keys = {"date", "tag", "title", "description", "participant_count", *COUNT_COLUMNS}
    if not any(key in content_keys for key in wanted):
        wanted.insert(0, "title")
    labels = {
        "date": ("col.date", "left", "auto"),
        "tag": ("col.tags", "left", "auto"),
        "title": ("col.title", "left", "fill"),
        "description": ("col.description", "left", "fill"),
        "participant_count": ("col.participants", "right", "narrow"),
        "spezial_count1": ("col.spezialCount1", "right", "narrow"),
        "spezial_count2": ("col.spezialCount2", "right", "narrow"),
        "spezial_count3": ("col.spezialCount3", "right", "narrow"),
        "location": ("col.location", "left", "auto"),
        "organizers": ("col.organizers", "left", "auto"),
        "cancelled": ("col.cancelled", "left", "narrow"),
    }
    aliases = aliases or {}
    return [
        col(key, None if aliases.get(key) else labels[key][0], label=aliases.get(key) or None, align=labels[key][1], width=labels[key][2])
        for key in wanted
    ]


def count_aliases(ctx: BuildContext) -> dict[str, str]:
    """Eigene Namen der Zahlen-Spezialfelder (event_field_config), einmal je Aufbau."""
    from app.schemas.event_field_config import EventFieldConfig

    config = ctx.memo(("event_field_config", ctx.tenant_id), lambda: EventFieldConfig.from_stored(
        ctx.db.scalar(select(Tenant.event_field_config_json).where(Tenant.id == ctx.tenant_id))
    ))
    return {key: getattr(config, key).label.strip() for key in COUNT_COLUMNS if getattr(config, key).label.strip()}


def event_table(
    ctx: BuildContext,
    events: list[Event],
    columns: list[str],
    *,
    gray_past: bool = True,
    show_tag_colors: bool = False,
    reference_date: date | None = None,
) -> TableData:
    table_columns = event_columns(columns, count_aliases(ctx) if any(key in COUNT_COLUMNS for key in columns) else None)
    keys = [column.key for column in table_columns]
    organizers = organizer_names(ctx, events) if "organizers" in keys else {}
    # Tags immer in ihrer Farbe (wie bei den Pendenzen); «Tag-Farben» färbt zusätzlich die Zeile ein
    config = tag_config(ctx) if show_tag_colors or "tag" in keys else {}
    rows: list[TableRow] = []
    for event in events:
        end = event.event_end_date or event.event_date
        cells: list[Cell] = []
        for key in keys:
            if key == "date":
                cells.append(text_cell(format_date_range(event.event_date, end)))
            elif key == "tag":
                tags = split_tag_text(event.tag)
                cells.append(tags_cell(tags, config) if tags else text_cell("–"))
            elif key == "title":
                cells.append(text_cell(event.title, strike=bool(event.is_cancelled)))
            elif key == "description":
                # Beschreibung ist Markdown (Terminformular), daher als Rich-Text-Zelle
                cells.append(Cell(k="rich", rich=markdown_to_rich(event.description)) if (event.description or "").strip() else text_cell("–"))
            elif key == "participant_count":
                cells.append(text_cell(max(0, int(event.participant_count or 0))))
            elif key in COUNT_COLUMNS:
                value = getattr(event, key, None)
                cells.append(text_cell(value if value is not None else "–"))
            elif key == "location":
                cells.append(text_cell(event.location or "–"))
            elif key == "organizers":
                cells.append(text_cell(organizers.get(event.id) or "–"))
            elif key == "cancelled":
                cells.append(Cell(k="text", v="", note_key="label.cancelled") if event.is_cancelled else text_cell("–"))
        muted = bool(gray_past and reference_date and end < reference_date)
        # «Tag-Farben»: die ganze Zeile in der Farbe des (ersten farbigen) Tags hinterlegen - auch
        # ohne Tag-Spalte erkennt man so die Art des Termins.
        tint = next((color for tag in split_tag_text(event.tag) if (color := safe_color((config.get(tag) or {}).get("color")))), None) if show_tag_colors else None
        rows.append(TableRow(cells=cells, muted=muted, tint=tint))
    return TableData(columns=table_columns, groups=[TableGroup(rows=rows)] if rows else [])


def provide_table(ctx: BuildContext, spec: BlockSpec, params: EventTableParams):
    events = select_events(ctx, params)
    table = event_table(ctx, events, list(params.columns), gray_past=params.gray_past, show_tag_colors=params.show_tag_colors, reference_date=ctx.reference_protocol().protocol_date)
    return [EventTableBlock(**spec_fields(spec), table=table)]


def _event_color(event: Event, config: dict) -> str | None:
    for tag in split_tag_text(event.tag):
        color = safe_color((config.get(tag) or {}).get("color"))
        if color:
            return color
    return None


def calendar_months(events: list[Event], config: dict, *, start: date, end: date, reference_date: date) -> list[CalendarMonth]:
    months: list[CalendarMonth] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month) and len(months) < 24:
        first_weekday, days = calendar.monthrange(year, month)
        by_day: dict[str, list[CalendarEvent]] = {}
        for event in events:
            event_end = event.event_end_date or event.event_date
            for day in range(1, days + 1):
                current = date(year, month, day)
                if event.event_date <= current <= event_end:
                    by_day.setdefault(str(day), []).append(
                        CalendarEvent(title=event.title, muted=event_end < reference_date, color=_event_color(event, config), cancelled=bool(event.is_cancelled))
                    )
        months.append(CalendarMonth(year=year, month=month, first_weekday=first_weekday, days=days, events=by_day))
        month += 1
        if month > 12:
            year, month = year + 1, 1
    return months


def provide_calendar(ctx: BuildContext, spec: BlockSpec, params: EventCalendarParams):
    events = select_events(ctx, params)
    reference = ctx.reference_protocol().protocol_date or ctx.today
    # Export-Dialog mit Zeitraum von–bis: genau diese Monate zeigen
    custom = params.export_filter if params.export_filter is not None and params.export_filter.range == "custom" else None
    date_from = (custom.date_from if custom else None) or params.date_from
    date_to = (custom.date_to if custom else None) or params.date_to
    start = date_from or (min((event.event_date for event in events), default=None)) or reference
    end = date_to or (max(((event.event_end_date or event.event_date) for event in events), default=None)) or start
    if end < start:
        end = start
    months = calendar_months(events, tag_config(ctx), start=start, end=end, reference_date=reference) if events or date_from else []
    return [EventCalendarMonthBlock(**spec_fields(spec), months=months)]


def provide_agenda(ctx: BuildContext, spec: BlockSpec, params: EventAgendaParams):
    events = select_events(ctx, params)
    config = tag_config(ctx)
    reference = ctx.reference_protocol().protocol_date or ctx.today
    months: dict[tuple[int, int], AgendaMonth] = {}
    for event in events:
        key = (event.event_date.year, event.event_date.month)
        month = months.setdefault(key, AgendaMonth(year=key[0], month=key[1]))
        end = event.event_end_date or event.event_date
        date_label = event.event_date.strftime("%d.%m.") if end == event.event_date else f"{event.event_date.strftime('%d.%m.')}–{end.strftime('%d.%m.')}"
        month.items.append(
            AgendaItem(
                date=date_label,
                title=event.title,
                detail=event.location if params.show_location and event.location else None,
                tags=[Tag(label=tag, color=safe_color((config.get(tag) or {}).get("color"))) for tag in split_tag_text(event.tag)],
                muted=end < reference,
                cancelled=bool(event.is_cancelled),
            )
        )
    return [EventAgendaBlock(**spec_fields(spec), months=[months[key] for key in sorted(months)])]


def ics(events: list[Event], *, tenant_name: str) -> str:
    """Termine als iCalendar: ganztägig, eintägige Termine mit Uhrzeit zur erfassten Zeit (wie
    das Kalender-Abo, calendar_feed_service.vevent_lines)."""
    from datetime import UTC, date, datetime, timedelta

    # Gleiche Regeln wie das Kalender-Abo: Steuerzeichen (auch ein einzelnes CR) entfernen, damit
    # kein Termintext eine neue iCal-Zeile beginnt, und Zeilen auf 75 Oktette falten.
    from app.services.calendar_feed_service import _LOCAL_TZ, TIMED_EVENT_DURATION, _escape, _fold

    def escape(value: str) -> str:
        return _escape(str(value or ""))

    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//hocX//Dokument-Engine//DE", f"X-WR-CALNAME:{escape(tenant_name)}"]
    for event in events:
        # Wie das Kalender-Abo: Enddatum vor dem Beginn ignorieren und vor date.max kappen -
        # DTEND ist exklusiv (+1 Tag), ein Altdatum 9999-12-31 liefe sonst mit OverflowError über.
        last = event.event_end_date if event.event_end_date and event.event_end_date >= event.event_date else event.event_date
        end = min(last, date.max - timedelta(days=1)) + timedelta(days=1)
        lines += ["BEGIN:VEVENT", f"UID:{event.public_id}@hocx", f"DTSTAMP:{stamp}"]
        start_time = getattr(event, "start_time", None)
        if start_time is not None and last == event.event_date:
            # Mit Uhrzeit (Schweizer Zeit): in UTC mit Suffix Z, ohne VTIMEZONE-Block. Ohne Endzeit
            # (oder Ende nicht nach dem Beginn) gilt die Dauer des Kalender-Abos.
            start_utc = datetime.combine(event.event_date, start_time, tzinfo=_LOCAL_TZ).astimezone(UTC)
            end_time = getattr(event, "end_time", None)
            if end_time is not None and end_time > start_time:
                end_utc = datetime.combine(event.event_date, end_time, tzinfo=_LOCAL_TZ).astimezone(UTC)
            else:
                end_utc = start_utc + TIMED_EVENT_DURATION
            lines += [f"DTSTART:{start_utc.strftime('%Y%m%dT%H%M%SZ')}", f"DTEND:{end_utc.strftime('%Y%m%dT%H%M%SZ')}"]
        else:
            lines += [f"DTSTART;VALUE=DATE:{event.event_date.strftime('%Y%m%d')}", f"DTEND;VALUE=DATE:{end.strftime('%Y%m%d')}"]
        lines.append(f"SUMMARY:{escape(event.title)}")
        if event.description:
            lines.append(f"DESCRIPTION:{escape(event.description)}")
        if event.location:
            lines.append(f"LOCATION:{escape(event.location)}")
        if event.is_cancelled:
            lines.append("STATUS:CANCELLED")
        lines.append("END:VEVENT")
    lines.append("END:VCALENDAR")
    return "".join(_fold(line) + "\r\n" for line in lines)


def event_inline_label(event: Event, row_config: dict | None = None) -> str:
    """Ein Termin in einer Matrixzelle «Mehrere Termine» (Felder wie im Editor)."""
    config = row_config or {}
    parts: list[str] = []
    if config.get("event_show_date", True) is not False:
        parts.append(format_date_range(event.event_date, event.event_end_date))
    if config.get("event_show_title", False) is True:
        parts.append(event.title)
    if config.get("event_show_location", False) is True and event.location:
        parts.append(event.location)
    label = " ".join(parts)
    if config.get("event_show_description", True) is not False and event.description:
        label += f" ({event.description})"
    return label.strip()


def event_short_label(event: Event) -> str:
    return f"{format_date_range(event.event_date, event.event_end_date)} – {event.title}"
