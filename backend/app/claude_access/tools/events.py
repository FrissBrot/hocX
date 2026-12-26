"""Werkzeuge «Termine»: Liste und ein Termin (nur lesend).

Connector: ohne Personenlisten (nur die Anzahl, Datensparsamkeit). Kanal assistant (1.19, Entscheid A2):
alle Terminfelder, Personen nur als ANON-Platzhalter («[Person 3]», wie Zuständige von Pendenzen), siehe
``sources/events.py``.
"""
from __future__ import annotations

import uuid
from datetime import UTC, date, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.core.swiss_date import SWISS_TZ, swiss_today
from app.claude_access.context import ToolContext
from app.claude_access.policy import Output
from app.claude_access.search_text import resolve_query, terms
from app.claude_access.sources import events as source
from app.claude_access.sources import protocols as protocol_source
from app.claude_access import source_anchor
from app.claude_access.tools.common import Cursor, Limit, SearchText, TagText, masked, next_cursor, offset_of, source_ref
from app.claude_access.tools.registry import tool
from app.core.permissions import P

# Freitexte eines Termins höchstens so lang (Programm kann sehr lang sein)
TEXT_MAX = 4000
# In der Liste kürzer (viele Termine je Aufruf); den ganzen Text liefert event_get
LIST_TEXT_MAX = 1200
# Personen je Rollenfeld bzw. Anwesenheitszeilen in event_get (die Anzahl steht immer dabei)
PEOPLE_MAX = 40
# Kategorie-Code (z. B. «holiday»), wie in der Ausgabe «kategorie»
CategoryCode = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9_-]{1,40}$")]
# Die Terminliste der App hat (noch) keinen Link auf einen einzelnen Termin
EVENTS_PATH = "/events"
# Längster relativer Zeitraum (Tage) für upcoming_days/past_days
RELATIVE_DAYS_MAX = 366
# Rollenfelder mit festem Namen (Ausgabeschlüssel) und die Spezialrollen mit Namen aus den Einstellungen
_FIXED_ROLES = (("organizer_ids", "organisation"), ("leadership_ids", "leitung"), ("participant_ids", "teilnehmende"))
_SPECIAL_ROLES = (("spezial1_ids", "Spezialrolle 1"), ("spezial2_ids", "Spezialrolle 2"), ("spezial3_ids", "Spezialrolle 3"))
_SPECIAL_TEXTS = (("spezial_text1", "Zusatztext 1"), ("spezial_text2", "Zusatztext 2"), ("spezial_text3", "Zusatztext 3"))
_SPECIAL_TIMES = (("spezial_time1", "Zusatzzeit 1"), ("spezial_time2", "Zusatzzeit 2"))
_SPECIAL_COUNTS = (("spezial_count1", "Zusatzzahl 1"), ("spezial_count2", "Zusatzzahl 2"), ("spezial_count3", "Zusatzzahl 3"))
_LEVEL_TEXT = {0: "öffentlich", 1: "intern", 2: "vertraulich"}
_RSVP_TEXT = {"accepted": "zugesagt", "declined": "abgemeldet"}
_STATUS_TEXT = {"present": "anwesend", "late": "verspätet", "excused": "entschuldigt", "absent": "abwesend"}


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
    # 1.19 (QW2): «letzter/zuletzt» -> newest (ohne Zeitraum: bis heute, neueste zuerst)
    order: Literal["oldest", "newest"] = "oldest"
    # 1.19: nur Termine, in denen die fragende Person eine Rolle hat
    only_mine: bool = False
    cursor: Cursor | None = None
    limit: Limit = 30


def _clip(value: str | None, limit: int = TEXT_MAX) -> str | None:
    if not value:
        return None
    return value if len(value) <= limit else value[:limit] + " […]"


def _label(config, field: str, default: str) -> str | None:
    """Name eines Zusatzfelds aus Einstellungen › Termine; None = ausgeblendet."""
    setting = getattr(config, field, None)
    if setting is None:
        return default
    if setting.hidden:
        return None
    return setting.label or default


def _deadline(value) -> str | None:
    if value is None:
        return None
    moment = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
    return moment.astimezone(SWISS_TZ).strftime("%Y-%m-%dT%H:%M")


class _People:
    """Personenfelder eines Termins für den Kanal assistant (nur Platzhalter aus ANON)."""

    def __init__(self, db, principal: ToolContext, masker) -> None:
        self.masker = masker
        self.me = principal.user.user_id
        self.field_names = source.field_config(db, principal.tenant_id)

    def text(self, value: str | None) -> str | None:
        return masked(self.masker, value)

    def roles(self, event, *, full: bool) -> dict:
        result: dict = {}
        mine: list[str] = []
        for field, key in _FIXED_ROLES:
            ids = source.role_ids(event, field)
            if self.me in ids:
                mine.append(key)
            if key == "teilnehmende" and not full:
                # In der Liste nur die Anzahl (Teilnehmerlisten können lang sein); die Personen liefert event_get
                continue
            result[key] = [self.masker.label(person_id) for person_id in ids[:PEOPLE_MAX]]
            if len(ids) > PEOPLE_MAX:
                result[f"{key}_weitere"] = len(ids) - PEOPLE_MAX
        special = []
        for field, default in _SPECIAL_ROLES:
            name = _label(self.field_names, field, default)
            ids = source.role_ids(event, field)
            if name is None or not ids:
                continue
            if self.me in ids:
                mine.append(self.text(name))
            if full:
                special.append({"rolle": self.text(name), "personen": [self.masker.label(person_id) for person_id in ids[:PEOPLE_MAX]]})
        if special:
            result["spezialrollen"] = special
        result["meine_rollen"] = mine
        return result

    def extras(self, event, *, clip: int) -> list[dict]:
        """Zusatztexte und -zeiten mit ihrem Namen (ausgeblendete und leere nie)."""
        items = []
        for field, default in _SPECIAL_TEXTS:
            name, value = _label(self.field_names, field, default), getattr(event, field)
            if name is not None and value:
                items.append({"feld": self.text(name), "wert": _clip(self.text(value), clip)})
        for field, default in _SPECIAL_TIMES:
            name, value = _label(self.field_names, field, default), getattr(event, field)
            if name is not None and value is not None:
                items.append({"feld": self.text(name), "wert": value.strftime("%H:%M")})
        return items

    def counts(self, event) -> tuple[dict, list[dict]]:
        """Zusatzzahlen als Zahlenblock (das Modell nennt sie nur über die Kennung) und ihre Namen."""
        numbers, names = {}, []
        for index, (field, default) in enumerate(_SPECIAL_COUNTS, start=1):
            name, value = _label(self.field_names, field, default), getattr(event, field)
            if name is not None and value is not None:
                numbers[f"zusatzzahl_{index}"] = int(value)
                names.append({"feld": self.text(name), "zahl": f"zusatzzahl_{index}"})
        return numbers, names


from app.services import event_rsvp_link_service  # noqa: E402 - nur die Regel «Link erlaubt»


def _event_item(event, masker, categories: dict[int, str], *, people: _People | None = None, cycles=None,
                clip: int = TEXT_MAX, principal=None) -> dict:
    def text(value: str | None) -> str | None:
        return _clip(masked(masker, value), clip)

    item = {
        "id": str(event.public_id), "titel": text(event.title), "datum": event.event_date.isoformat(),
        "enddatum": event.event_end_date.isoformat() if event.event_end_date else None,
        "beginn": event.start_time.strftime("%H:%M") if event.start_time else None,
        "ende": event.end_time.strftime("%H:%M") if event.end_time else None,
        "ort": text(event.location),
    }
    if people is not None:
        # Personen zuerst (vor langen Texten): ``emit`` kürzt am Ende
        item.update(people.roles(event, full=False))
        item["teilnehmende_anzahl"] = len(source.role_ids(event, "participant_ids"))
    item.update({
        "beschreibung": text(event.description), "programm": text(event.program),
        "tag": masked(masker, event.tag), "kategorie": categories.get(event.event_category_id), "abgesagt": bool(event.is_cancelled),
        "personen_anzahl": source.people_count(event),
    })
    if people is not None:
        extras = people.extras(event, clip=clip)
        if extras:
            item["zusatzfelder"] = extras
        if cycles:
            item["zyklus"] = [{"name": masked(masker, name), "jahr": year} for name, year in cycles]
        item["anmeldeschluss"] = _deadline(event.rsvp_deadline_at)
        item["anwesenheit_erfasst"] = bool(event.attendance_enabled)
        # An-/Abmelden per Link (1.19 D1): nur, wenn es für diesen Termin gilt (Schalter, Stufe ≤ intern)
        item["anmelden_per_link"] = event_rsvp_link_service.link_available(event)
        item["stufe"] = _LEVEL_TEXT.get(max(int(event.classification or 0), int(event.classification_min or 0)), "intern")
    # Pfad mit Kennung (1.19): ``/events?event=`` öffnet den Termin; Fundstelle: Felder des Termins im Rohtext
    item["quelle"] = source_anchor.attach(
        source_ref(text(event.title), event.event_date, f"{EVENTS_PATH}?event={event.public_id}"), principal,
        [source_anchor.candidate(event.title, field="title"), source_anchor.candidate(event.location, field="location"),
         source_anchor.candidate(event.description, field="description"), source_anchor.candidate(event.program, field="program")],
        kind="event")
    return item


@tool(
    name="events_list", group="events", channels=("connector", "assistant"), title="hocX: Termine auflisten", area="events", permission=P.MEETINGS_READ, input_model=EventsListInput,
    description=(
        "Listet Termine des Vereins, die diese Verbindung freigibt, nach Datum (Standard aufsteigend): Datum, Zeit, Titel, Ort, "
        "Beschreibung, Programm, Tag, Kategorie, abgesagt, Anzahl Personen (ohne Namen). Ohne date_from/date_to: ab heute "
        "(mit order=newest bis heute). Filter: date_from/date_to (JJJJ-MM-TT), query (alle Wörter in Titel oder Tag, Gross/klein "
        "und Akzente egal; bei Namensmaskierung Personen nur als Platzhalter), tag (exakt), category (Kategorie-Code), "
        "exclude_cancelled, upcoming_days (ab heute die nächsten n Tage), past_days (die letzten n Tage bis heute), "
        "order (oldest = älteste zuerst, Standard; newest = neueste zuerst), only_mine (Termine mit eigener Rolle). "
        "Mit cursor aus next_cursor weiterblättern."
    ),
    assistant_description=(
        "Termine mit Datum, Zeit, Titel, Ort, Organisation und Leitung (Platzhalter «[Person 3]»), meine_rollen, Beschreibung, "
        "Programm, Kategorie, abgesagt, Zusatzfelder, Zyklus, Anmeldeschluss. Ohne Zeitraum ab heute aufsteigend: «nächster "
        "…» -> erstes Ergebnis. «letzter/zuletzt/vorheriger …» -> order=\"newest\" (bis heute, neueste zuerst; erstes Ergebnis). "
        "Bestimmter Anlass -> query mit 1 bis 2 Wörtern aus dem Titel (z. B. «Scharanlass», «Sommerlager»). «Wer organisiert/"
        "leitet …» -> Felder organisation/leitung. «Meine Termine / wo bin ich dabei» -> only_mine=true. Zeiträume rechnet "
        "hocX: «in den nächsten 14 Tagen» -> upcoming_days=14; «letzte 30 Tage» -> past_days=30; ein Jahr oder Monat -> "
        "date_from/date_to (JJJJ-MM-TT). Teilnehmende, Spezialrollen, Anwesenheit und den ganzen Text liefert event_get. "
        "Was an einer Sitzung beschlossen wurde, steht in Protokollen (protocol_search)."
    ),
)
def events_list(db, principal: ToolContext, args: EventsListInput) -> Output:
    offset = offset_of(args.cursor)
    today = swiss_today()
    date_from, date_to = args.date_from, args.date_to
    newest = args.order == "newest"
    if not (date_from or date_to):
        if args.past_days is not None:
            date_from, date_to = today - timedelta(days=args.past_days), today
        elif args.upcoming_days is not None:
            date_from, date_to = today, today + timedelta(days=args.upcoming_days)
        elif newest:
            # «letzter …»: bis heute, neueste zuerst
            date_to = today
        else:
            date_from = today
    masked_names = principal.mask_names_for("events")
    # Titel-/Tag-Suche wie todos_list/protocol_search (1.19, QW2): Platzhalter werden aufgelöst, Klarnamen abgelehnt
    # (Connector: «query_names», dasselbe bewusst akzeptierte Muster wie protocol_search) bzw. treffen nie
    # (Assistent, kein Orakel gegenüber dem Anbieter); Themenwörter bleiben erlaubt. Die Tags der Verbindung gelten weiter.
    words = tuple(terms(resolve_query(db, principal, "events", args.query))) if args.query else ()
    tag = resolve_query(db, principal, "events", args.tag) if args.tag else None
    person_id = principal.user.user_id if args.only_mine else None
    # «meine Termine» zählt nur sichtbare Rollenfelder (ausgeblendete Spezialrollen nie, wie meine_rollen)
    person_fields: tuple[str, ...] = ()
    if args.only_mine:
        config = source.field_config(db, principal.tenant_id)
        person_fields = tuple(field for field, _ in _FIXED_ROLES) + tuple(
            field for field, default in _SPECIAL_ROLES if _label(config, field, default) is not None)
    category, category_note = source.known_category(db, args.category)
    events = source.list_events(
        db, principal, source.ListArgs(date_from=date_from, date_to=date_to, words=words, tag_exact=tag, category=category,
                                       exclude_cancelled=args.exclude_cancelled, person_id=person_id, person_fields=person_fields,
                                       order="desc" if newest else "asc"),
        offset=offset, limit=args.limit,
    )
    masker = principal.masker(db) if masked_names else None
    categories = source.category_codes(db, {event.event_category_id for event in events})
    # Personen nur im Kanal assistant (immer pseudonymisiert); der Connector bleibt bei der Anzahl
    people = _People(db, principal, masker) if principal.channel == "assistant" and masker is not None else None
    cycles = source.cycles(db, events) if people is not None else {}

    items = [_event_item(event, masker, categories, people=people, cycles=cycles.get(event.id),
                         clip=LIST_TEXT_MAX if people is not None else TEXT_MAX, principal=principal) for event in events]
    data = {"zeitraum": {"von": date_from.isoformat() if date_from else None, "bis": date_to.isoformat() if date_to else None},
            "reihenfolge": "neueste zuerst" if newest else "älteste zuerst",
            "termine": items, "namen_maskiert": masked_names, "next_cursor": next_cursor(offset, args.limit, len(items))}
    if category_note:
        data["hinweis"] = category_note
    return Output(
        data=data,
        area="events", items=[("events", event.public_id) for event in events],
    )


class EventGetInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_id: uuid.UUID


@tool(
    name="event_get", group="events", channels=("assistant",), title="hocX: Termin lesen", area="events", permission=P.MEETINGS_READ,
    input_model=EventGetInput,
    description=(
        "Ein Termin mit allen Feldern (event_id aus events_list): Organisation, Leitung, Teilnehmende und Spezialrollen "
        "(Platzhalter), Ort, Zeiten, Beschreibung, Programm, Zusatzfelder, Zyklus, Anmeldeschluss; Zahlen zur Anwesenheit "
        "in zahlen, Erinnerung (an/aus, Tage vorher, nächste). Rückmeldung und Anwesenheit je Person nur mit dem Recht «Anwesenheit führen»."
    ),
    assistant_description=(
        "Alle Felder eines Termins (event_id aus events_list): Teilnehmende, Spezialrollen, ganzer Text von Beschreibung "
        "und Programm, Zusatzfelder, Zahlen zur Anwesenheit (zahlen: eingeladen, zugesagt, abgemeldet, offen, anwesend …) "
        "und - nur wenn freigegeben - Rückmeldung/Anwesenheit je Person. Für «wer nimmt teil», «wie viele haben zugesagt», "
        "«was steht im Programm», «wann wird an den Termin erinnert» (Feld erinnerung) zu einem bestimmten Termin. "
        "zahlen.anwesenheit.davon_per_link = Rückmeldungen über den persönlichen Link aus der Mail; termin.anmelden_per_link = "
        "An-/Abmelden per Link für diesen Termin erlaubt."
    ),
)
def event_get(db, principal: ToolContext, args: EventGetInput) -> Output:
    event = source.get_event(db, principal, args.event_id)
    masker = principal.masker(db)
    categories = source.category_codes(db, {event.event_category_id})
    people = _People(db, principal, masker)
    item = _event_item(event, masker, categories, people=people, cycles=source.cycles(db, [event]).get(event.id), principal=principal)
    roles = people.roles(event, full=True)
    numbers, count_names = people.counts(event)
    if event.attendance_enabled:
        summary = source.attendance_summary(db, principal, event)
        numbers["anwesenheit"] = {"eingeladen": summary.invited, "zugesagt": summary.accepted, "abgemeldet": summary.declined,
                                  "offen": summary.open, "anwesend": summary.present, "verspaetet": summary.late,
                                  "entschuldigt": summary.excused, "abwesend": summary.absent,
                                  # 1.19 D1: Rückmeldungen über den persönlichen Link (ohne Login)
                                  "davon_per_link": summary.via_link}
    if event.rsvp_deadline_hours is not None:
        numbers["abmeldefrist_stunden_vor_beginn"] = int(event.rsvp_deadline_hours)
    data: dict = {"termin": {**{key: value for key, value in item.items() if key != "quelle"}, **roles}}
    # Erinnerung (1.19 D2): wann hocX an den Termin erinnert (Datum rechnet hocX)
    data["termin"]["erinnerung"] = source.reminder_info(db, principal, event)
    # Einladung aus hocX (1.19 D3): Datum und Anzahl, keine Empfänger
    data["termin"]["einladung"] = protocol_source.dispatch_info(db, principal, event_id=event.id, kind="invitation") or "nicht aus hocX versendet"
    if count_names:
        data["termin"]["zusatzzahlen"] = count_names
    if numbers:
        data["zahlen"] = numbers
    # Lesenachweis «Anwesenheit führen» der vollen Rolle (assistant_context.ATTENDANCE_PROOFS)
    if event.attendance_enabled and P.ATTENDANCE_MANAGE.value in principal.read_proofs:
        rows = source.attendance_rows(db, principal, event)
        data["anwesenheit_je_person"] = [
            {"person": masker.label(person_id) if person_id is not None else "[Gast]",
             "rueckmeldung": _RSVP_TEXT.get(rsvp or "", "offen"), "anwesenheit": _STATUS_TEXT.get(status or "")}
            for person_id, rsvp, status in rows[:PEOPLE_MAX]
        ]
        if len(rows) > PEOPLE_MAX:
            data["anwesenheit_weitere"] = len(rows) - PEOPLE_MAX
    elif event.attendance_enabled:
        data["hinweis"] = "Rückmeldungen je Person nur mit dem Recht «Anwesenheit führen»; hier nur die Zahlen."
    data["quelle"] = item["quelle"]
    return Output(data=data, area="events", items=[("events", event.public_id)])
