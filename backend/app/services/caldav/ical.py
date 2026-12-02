"""iCalendar für die CalDAV-Sammlungen: VTODO (eine Pendenz je Ressource, dazu das Lesen eines PUT)
und VEVENT (ein Termin je Ressource, nur Ausgabe - die Sammlung «Termine» ist nur lesend).

Ausgabe mit denselben Escape-/Faltregeln wie das Kalender-Abo (calendar_feed_service, RFC 5545).
Beim PUT interessiert nur: welche Pendenz (UID), welcher Status, und ob Titel oder Fälligkeit
verändert wurden (das lehnen wir ab - nur erledigt/wieder offen ist schreibbar)."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.schemas.protocol import TodoListItem
from app.services.calendar_feed_service import TIMED_EVENT_DURATION, EventEntry, _escape, _fold, _timestamp, vevent_lines

PRODID = "-//hocX//Pendenzen//DE"
EVENT_PRODID = "-//hocX//Termine//DE"
_LOCAL_TZ = ZoneInfo("Europe/Zurich")
MAX_ICS_BYTES = 256 * 1024

STATUS_DONE = "COMPLETED"
_OPEN_CODES = {"open": "NEEDS-ACTION", "in_progress": "IN-PROCESS"}


def uid_for(todo_public_id) -> str:
    return f"todo-{todo_public_id}@hocx"


def vtodo_status(todo: TodoListItem) -> str:
    code = todo.todo_status_code or "open"
    if code == "done":
        return STATUS_DONE
    if code == "cancelled":
        return "CANCELLED"
    return _OPEN_CODES.get(code, "NEEDS-ACTION")


def _description(todo: TodoListItem) -> str | None:
    lines = []
    if todo.protocol_number or todo.protocol_title:
        lines.append(" · ".join(part for part in (todo.protocol_number, todo.protocol_title) if part))
    names = todo.assigned_participant_names or ([todo.assigned_participant_name] if todo.assigned_participant_name else [])
    if names:
        lines.append(", ".join(names))
    if todo.resolved_due_label and not todo.resolved_due_date:
        lines.append(todo.resolved_due_label)
    if todo.tags:
        lines.append(" ".join(f"#{tag}" for tag in todo.tags))
    if todo.reference_link:
        lines.append(todo.reference_link)
    return "\n".join(lines) or None


def render(todo: TodoListItem, *, url: str | None) -> str:
    """Ein VCALENDAR mit genau einem VTODO. Byte-gleich bei unveränderten Daten (ETag)."""
    modified = _timestamp(todo.updated_at)
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{PRODID}",
        "CALSCALE:GREGORIAN",
        "BEGIN:VTODO",
        f"UID:{uid_for(todo.id)}",
        f"DTSTAMP:{modified}",
        f"CREATED:{_timestamp(todo.created_at)}",
        f"LAST-MODIFIED:{modified}",
        f"SUMMARY:{_escape(todo.task)}",
    ]
    if todo.resolved_due_date:
        lines.append(f"DUE;VALUE=DATE:{todo.resolved_due_date.strftime('%Y%m%d')}")
    status = vtodo_status(todo)
    lines.append(f"STATUS:{status}")
    if status == STATUS_DONE:
        lines.append(f"COMPLETED:{_timestamp(todo.completed_at or todo.updated_at)}")
        lines.append("PERCENT-COMPLETE:100")
    description = _description(todo)
    if description:
        lines.append(f"DESCRIPTION:{_escape(description)}")
    if url:
        lines.append(f"URL;VALUE=URI:{url}")
    if todo.tags:
        lines.append("CATEGORIES:" + ",".join(_escape(tag) for tag in todo.tags))
    lines += ["END:VTODO", "END:VCALENDAR"]
    return "".join(_fold(line) + "\r\n" for line in lines)


# --- Termine (VEVENT) -------------------------------------------------------------------------


def event_resource_name(entry: EventEntry) -> str:
    """«event-<uuid>.ics» aus der UID des Abos («event-<uuid>@hocx») - stabil je Termin."""
    return entry.uid.split("@", 1)[0] + ".ics"


def render_event(entry: EventEntry, *, url: str | None) -> str:
    """Ein VCALENDAR mit genau einem VEVENT, gleich dargestellt wie im Kalender-Abo
    (calendar_feed_service.vevent_lines). Byte-gleich bei unveränderten Daten (ETag)."""
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", f"PRODID:{EVENT_PRODID}", "CALSCALE:GREGORIAN", *vevent_lines(entry, url=url), "END:VCALENDAR"]
    return "".join(_fold(line) + "\r\n" for line in lines)


def event_span(entry: EventEntry) -> tuple[datetime, datetime]:
    """Belegter Zeitraum [Beginn, Ende) in UTC für den time-range-Filter (RFC 4791 9.9).
    Ganztägig: Tage in Schweizer Zeit, wie die Kalender-Apps sie zeigen."""
    if entry.start_time is not None and entry.end_inclusive == entry.start:
        start = datetime.combine(entry.start, entry.start_time, tzinfo=_LOCAL_TZ)
        if entry.end_time is not None and entry.end_time > entry.start_time:
            end = datetime.combine(entry.start, entry.end_time, tzinfo=_LOCAL_TZ)
        else:
            end = start + TIMED_EVENT_DURATION
    else:
        start = datetime.combine(entry.start, datetime.min.time(), tzinfo=_LOCAL_TZ)
        end = datetime.combine(entry.end_inclusive + timedelta(days=1), datetime.min.time(), tzinfo=_LOCAL_TZ)
    return start.astimezone(UTC), end.astimezone(UTC)


def parse_utc(value: str | None) -> datetime | None:
    """Zeitpunkt aus einem time-range-Attribut (``20261201T000000Z``); ungültig = None."""
    if not value:
        return None
    try:
        return datetime.strptime(value.strip(), "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None


# --- PUT lesen -------------------------------------------------------------------------------


class IcsRequestError(ValueError):
    """Kein lesbares VTODO im PUT."""


@dataclass(frozen=True)
class IncomingTodo:
    uid: str
    status: str
    summary: str | None
    due: date | None
    has_due: bool


def _unfold(text: str) -> list[str]:
    lines: list[str] = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        elif raw:
            lines.append(raw)
    return lines


def _unescape(value: str) -> str:
    out = []
    i = 0
    while i < len(value):
        ch = value[i]
        if ch == "\\" and i + 1 < len(value):
            nxt = value[i + 1]
            out.append("\n" if nxt in "nN" else nxt)
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _parse_date(value: str) -> date | None:
    """Datum eines DUE; UTC-Zeitpunkte (…Z) zählen als Tag in Schweizer Zeit (Clients wandeln
    ganztägige Fälligkeiten teils in Mitternacht UTC um)."""
    value = value.strip()
    try:
        if len(value) >= 16 and value.endswith("Z") and value[8] == "T":
            moment = datetime.strptime(value, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            return moment.astimezone(_LOCAL_TZ).date()
        if len(value) >= 8:
            return date(int(value[0:4]), int(value[4:6]), int(value[6:8]))
    except (ValueError, OverflowError):
        # OverflowError: 99991231T235959Z liegt in Schweizer Zeit schon im Jahr 10000
        return None
    return None


def parse_put(body: bytes) -> IncomingTodo:
    if len(body) > MAX_ICS_BYTES:
        raise IcsRequestError("Anfrage zu gross")
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise IcsRequestError("Kein UTF-8") from exc
    in_todo = False
    depth = 0
    seen_todo = 0
    props: dict[str, tuple[str, str]] = {}
    for line in _unfold(text):
        name_part, sep, value = line.partition(":")
        if not sep:
            continue
        name, _, params = name_part.partition(";")
        name = name.strip().upper()
        if name == "BEGIN":
            component = value.strip().upper()
            if component == "VTODO" and not in_todo:
                in_todo = True
                seen_todo += 1
                depth = 0
            elif in_todo:
                depth += 1  # VALARM o. ä. im VTODO
            continue
        if name == "END":
            component = value.strip().upper()
            if in_todo and depth:
                depth -= 1
            elif in_todo and component == "VTODO":
                in_todo = False
            continue
        if in_todo and depth == 0 and name not in props:
            props[name] = (params, value)
    if seen_todo != 1 or "UID" not in props:
        raise IcsRequestError("Genau ein VTODO mit UID erwartet")
    if "STATUS" in props:
        status = props["STATUS"][1].strip().upper()
    else:
        # Manche Clients setzen nur COMPLETED/PERCENT-COMPLETE, nicht STATUS
        status = STATUS_DONE if "COMPLETED" in props else "NEEDS-ACTION"
    due_raw = props.get("DUE")
    return IncomingTodo(
        uid=props["UID"][1].strip(),
        status=status,
        summary=_unescape(props["SUMMARY"][1]) if "SUMMARY" in props else None,
        due=_parse_date(due_raw[1]) if due_raw else None,
        has_due=due_raw is not None,
    )

