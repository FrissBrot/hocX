"""Werkzeug «Termine»: Liste (nur lesend, ohne Personenlisten)."""
from __future__ import annotations

from datetime import date, timedelta
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.swiss_date import swiss_today
from app.claude_access.context import ToolContext
from app.claude_access.policy import Output
from app.claude_access.sources import events as source
from app.claude_access import source_anchor
from app.claude_access.tools.common import Cursor, Limit, SearchText, TagText, masked, next_cursor, offset_of, source_ref
from app.claude_access.tools.registry import tool
from app.core.permissions import P

# Freitexte eines Termins höchstens so lang (Programm kann sehr lang sein)
TEXT_MAX = 4000
# Kategorie-Code (z. B. «holiday»), wie in der Ausgabe «kategorie»
CategoryCode = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9_-]{1,40}$")]
# Die Terminliste der App hat (noch) keinen Link auf einen einzelnen Termin
EVENTS_PATH = "/events"
# Längster relativer Zeitraum (Tage) für upcoming_days/past_days
RELATIVE_DAYS_MAX = 366


class EventsListInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date_from: date | None = None
    date_to: date | None = None
    # Relative Zeiträume (1.18): hocX rechnet ab heute; gehen date_from/date_to vor
    upcoming_days: Annotated[int, Field(ge=0, le=RELATIVE_DAYS_MAX)] | None = None
    past_days: Annotated[int, Field(ge=1, le=RELATIVE_DAYS_MAX)] | None = None
    tag: TagText | None = None
    query: SearchText | None = None
    category: CategoryCode | None = None
    exclude_cancelled: bool = False
    cursor: Cursor | None = None
    limit: Limit = 30


def _clip(value: str | None) -> str | None:
    if not value:
        return None
    return value if len(value) <= TEXT_MAX else value[:TEXT_MAX] + " […]"


def _event_item(event, masker, categories: dict[int, str], principal=None) -> dict:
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
        # Pfad mit Kennung (1.19): ``/events?event=`` öffnet den Termin
        "quelle": source_anchor.attach(
            source_ref(text(event.title), event.event_date, f"{EVENTS_PATH}?event={event.public_id}"), principal,
            # Fundstelle (1.19): Felder des Termins im Rohtext
            [source_anchor.candidate(event.title, field="title"), source_anchor.candidate(event.location, field="location"),
             source_anchor.candidate(event.description, field="description"), source_anchor.candidate(event.program, field="program")],
            kind="event"),
    }


@tool(
    name="events_list", group="events", channels=("connector", "assistant"), title="hocX: Termine auflisten", area="events", permission=P.MEETINGS_READ, input_model=EventsListInput,
    description=(
        "Listet Termine des Vereins, die diese Verbindung freigibt, nach Datum aufsteigend: Datum, Zeit, Titel, Ort, "
        "Beschreibung, Programm, Tag, Kategorie, abgesagt, Anzahl Personen (ohne Namen). Ohne date_from/date_to: ab heute. "
        "Filter: date_from/date_to (JJJJ-MM-TT), tag und query (Titel; beide bei Namensmaskierung nicht verfügbar), "
        "category (Kategorie-Code), exclude_cancelled, upcoming_days (ab heute die nächsten n Tage), past_days (die letzten "
        "n Tage bis heute). Mit cursor aus next_cursor weiterblättern."
    ),
    assistant_description=(
        "Termine (Datum, Zeit, Titel, Ort, Beschreibung, Programm, Kategorie, abgesagt) nach Datum aufsteigend; ohne "
        "Zeitraum ab heute. Für «wann/wo ist …», «nächster …», «welche Termine …». Zeiträume rechnet hocX: «in den "
        "nächsten 14 Tagen» -> upcoming_days=14; «letzte 30 Tage» -> past_days=30; ein Jahr oder Monat -> date_from/date_to "
        "(JJJJ-MM-TT, z. B. 2025-01-01 bis 2025-12-31). Vergangene Termine (z. B. «Wo war das Sommerlager 2025?») immer mit "
        "date_from/date_to suchen. Was an einer Sitzung beschlossen wurde, steht in Protokollen (protocol_search)."
    ),
)
def events_list(db, principal: ToolContext, args: EventsListInput) -> Output:
    offset = offset_of(args.cursor)
    today = swiss_today()
    date_from, date_to = args.date_from, args.date_to
    if not (date_from or date_to):
        if args.past_days is not None:
            date_from, date_to = today - timedelta(days=args.past_days), today
        elif args.upcoming_days is not None:
            date_from, date_to = today, today + timedelta(days=args.upcoming_days)
        else:
            date_from = today
    masked = principal.mask_names_for("events")
    # Mit Namensmaskierung kein frei gewählter Tag-Filter (Tags können Namen enthalten; wie
    # files_search, N1). Die Tags der Verbindung gelten weiter.
    tag = None if masked else args.tag
    # Ebenso keine Titelsuche: der unmaskierte Titel verriete über die Treffer Namen (wie protocols_list, N2)
    query = None if masked else args.query
    events = source.list_events(
        db, principal, source.ListArgs(date_from=date_from, date_to=date_to, tag=tag, query=query, category=args.category,
                                       exclude_cancelled=args.exclude_cancelled),
        offset=offset, limit=args.limit,
    )
    masker = principal.masker(db) if masked else None
    categories = source.category_codes(db, {event.event_category_id for event in events})

    items = [_event_item(event, masker, categories, principal) for event in events]
    data = {"zeitraum": {"von": date_from.isoformat() if date_from else None, "bis": date_to.isoformat() if date_to else None},
            "termine": items, "namen_maskiert": masked, "next_cursor": next_cursor(offset, args.limit, len(items))}
    if masked and (args.tag or args.query):
        data["hinweis"] = "Tag-Filter und Titelsuche sind bei Namensmaskierung nicht verfügbar; es wurden alle passenden Termine geliefert."
    return Output(
        data=data,
        area="events", items=[("events", event.public_id) for event in events],
    )
