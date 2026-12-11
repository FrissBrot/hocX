"""Werkzeug «Termine»: Liste (nur lesend, ohne Personenlisten)."""
from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict

from app.core.swiss_date import swiss_today
from app.claude_access.policy import Output, Principal
from app.claude_access.sources import events as source
from app.claude_access.sources import protocols as protocol_source
from app.claude_access.tools.common import Cursor, Limit, TagText, masked, next_cursor, offset_of
from app.claude_access.tools.registry import tool
from app.core.permissions import P

# Freitexte eines Termins höchstens so lang (Programm kann sehr lang sein)
TEXT_MAX = 4000


class EventsListInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date_from: date | None = None
    date_to: date | None = None
    tag: TagText | None = None
    cursor: Cursor | None = None
    limit: Limit = 30


def _clip(value: str | None) -> str | None:
    if not value:
        return None
    return value if len(value) <= TEXT_MAX else value[:TEXT_MAX] + " […]"


def _event_item(event, masker, categories: dict[int, str]) -> dict:
    def text(value: str | None) -> str | None:
        return _clip(masked(masker, value))

    return {
        "id": str(event.public_id), "titel": text(event.title), "datum": event.event_date.isoformat(),
        "enddatum": event.event_end_date.isoformat() if event.event_end_date else None,
        "beginn": event.start_time.strftime("%H:%M") if event.start_time else None,
        "ende": event.end_time.strftime("%H:%M") if event.end_time else None,
        "ort": text(event.location), "beschreibung": text(event.description), "programm": text(event.program),
        "tag": masked(masker, event.tag), "kategorie": categories.get(event.event_category_id), "abgesagt": bool(event.is_cancelled),
        "personen_anzahl": source.people_count(event),
    }


@tool(
    name="events_list", title="hocX: Termine auflisten", area="events", permission=P.MEETINGS_READ, input_model=EventsListInput,
    description=(
        "Listet Termine des Vereins, die diese Verbindung freigibt, nach Datum aufsteigend: Datum, Zeit, Titel, Ort, "
        "Beschreibung, Programm, Tag, Kategorie, abgesagt, Anzahl Personen (ohne Namen). Ohne date_from/date_to: ab heute. "
        "Filter: date_from/date_to (JJJJ-MM-TT), tag (bei Namensmaskierung nicht verfügbar). Mit cursor aus next_cursor weiterblättern."
    ),
)
def events_list(db, principal: Principal, args: EventsListInput) -> Output:
    offset = offset_of(args.cursor)
    date_from = args.date_from if (args.date_from or args.date_to) else swiss_today()
    masked = principal.mask_names_for("events")
    # Mit Namensmaskierung kein frei gewählter Tag-Filter (Tags können Namen enthalten; wie
    # files_search, N1). Die Tags der Verbindung gelten weiter.
    tag = None if masked else args.tag
    events = source.list_events(db, principal, source.ListArgs(date_from=date_from, date_to=args.date_to, tag=tag),
                                offset=offset, limit=args.limit)
    masker = protocol_source.masker(db, principal.tenant_id) if masked else None
    categories = source.category_codes(db, {event.event_category_id for event in events})

    items = [_event_item(event, masker, categories) for event in events]
    data = {"termine": items, "namen_maskiert": masked, "next_cursor": next_cursor(offset, args.limit, len(items))}
    if masked and args.tag:
        data["hinweis"] = "Der Tag-Filter ist bei Namensmaskierung nicht verfügbar; es wurden alle passenden Termine geliefert."
    return Output(
        data=data,
        area="events", items=[("events", event.public_id) for event in events],
    )
