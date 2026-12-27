"""Termine für den Claude-Zugriff (1.10, Plan 2.3/5).

Lesbar ist, was die Terminliste der App zeigt (``GET /events``: alle Termine des Mandanten mit
``meetings.read``), eingegrenzt durch die Verbindung (Zeitraum, Termin-Tags). Personenlisten
(Organisation, Leitung, Teilnehmende, Spezialrollen) gehen über den **Connector** nie hinaus, nur ihre
Anzahl (Datensparsamkeit); Namen in Freitexten je nach Maskierung.

Kanal **assistant** (1.19, Entscheid A2 24.12.2026): alle Terminfelder, Personen nur als
ANON-Platzhalter («[Person 3]», wie Zuständige von Pendenzen) - Organisation, Leitung, Teilnehmende,
Spezialrollen, Zusatzfelder mit ihrem Namen aus Einstellungen › Termine (ausgeblendete Felder nie), Zyklus,
Anmeldeschluss. Rückmeldung/Anwesenheit je Person nur mit dem Recht «Anwesenheit führen» der vollen
Rolle (Lesenachweis, ``assistant_context.ATTENDANCE_PROOFS``), nie Abmeldegründe (eigene Tabelle ohne
Recht der Werkzeug-Rolle).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

import json

from sqlalchemy import String, and_, cast, func, literal, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from app.claude_access.context import ToolContext
from app.claude_access.policy import NotFound, register_verifier
from app.core.sql_like import LIKE_ESCAPE, contains_pattern, escape_like
from app.models import Event, EventCategory
from app.models.entities import CycleConfig, EventAttendance, Tenant

# Personenfelder eines Termins (wie routes/events._EVENT_PERSON_FIELDS)
ROLE_FIELDS = ("organizer_ids", "leadership_ids", "participant_ids", "spezial1_ids", "spezial2_ids", "spezial3_ids")


@dataclass(frozen=True)
class ListArgs:
    date_from: date | None = None
    date_to: date | None = None
    tag: str | None = None
    # 1.16 (W6): Suche im Titel (nur ohne Namensmaskierung, siehe tools/events.py), Kategorie-Code,
    # abgesagte ausblenden
    query: str | None = None
    category: str | None = None
    exclude_cancelled: bool = False
    # 1.19 (QW2): Textsuche wie todos_list - jedes Wort in Titel oder Tag (Gross/klein und Akzente egal),
    # serverseitig aus ``search_text.resolve_query`` (Namen treffen nie); Tag exakt (aufgelöst wie query)
    words: tuple[str, ...] = ()
    tag_exact: str | None = None
    # 1.19: nur Termine, in denen diese Person eine Rolle hat (Organisation, Leitung, Teilnehmende, Spezial);
    # ``person_fields``: die dafür zählenden Rollenfelder (ohne ausgeblendete Spezialrollen), Standard alle
    person_id: int | None = None
    person_fields: tuple[str, ...] = ()
    # Reihenfolge nach Datum: "asc" (älteste zuerst, Standard) oder "desc" (neueste zuerst)
    order: str = "asc"


def _role_contains(column, person_id: int):
    # Altdaten können IDs als Ziffern-Text tragen (wie routes/events.list_event_people, bigint_digits)
    value = func.coalesce(column, cast(literal("[]"), JSONB))
    return or_(value.op("@>")(cast(literal(json.dumps([person_id]), type_=String), JSONB)),
               value.op("@>")(cast(literal(json.dumps([str(person_id)]), type_=String), JSONB)))


def _words_clause(words: tuple[str, ...]):
    haystack = func.hocx_search_fold(func.concat_ws(" ", Event.title, func.coalesce(Event.tag, "")))
    return and_(*[haystack.like(func.concat("%", func.hocx_search_fold(escape_like(word)), "%"), escape=LIKE_ESCAPE)
                  for word in words])


def _query(principal: ToolContext, args: ListArgs | None = None):
    filters = principal.filters("events")
    # 1.11: ohne Freigabe (Tags oder «alle») zeigt der Bereich nichts
    if filters is None or not filters.has_release() or principal.area_denial("events") is not None:
        return None
    args = args or ListArgs()
    # Harte Grenze K4: höchstens «intern» (Kanal connector)
    statement = select(Event).where(Event.tenant_id == principal.tenant_id, principal.clearance.allows(Event))
    # Zeitraum: die Grenzen der Verbindung gelten immer, die Werkzeug-Argumente grenzen weiter ein
    froms = [value for value in (filters.date_from, args.date_from) if value is not None]
    tos = [value for value in (filters.date_to, args.date_to) if value is not None]
    if froms:
        # Mehrtägige Termine zählen, solange sie in den Zeitraum hineinreichen
        statement = statement.where(func.coalesce(Event.event_end_date, Event.event_date) >= max(froms))
    if tos:
        statement = statement.where(Event.event_date <= min(tos))
    if not filters.all_events:
        statement = statement.where(func.lower(Event.tag).in_([tag.lower() for tag in filters.tags_any]))
    if args.tag:
        statement = statement.where(func.lower(Event.tag) == args.tag.lower())
    if args.query:
        statement = statement.where(Event.title.ilike(contains_pattern(args.query), escape=LIKE_ESCAPE))
    if args.words:
        statement = statement.where(_words_clause(args.words))
    if args.tag_exact:
        statement = statement.where(func.hocx_search_fold(func.coalesce(Event.tag, "")) == func.hocx_search_fold(args.tag_exact))
    if args.person_id is not None:
        fields = [field for field in (args.person_fields or ROLE_FIELDS) if field in ROLE_FIELDS]
        statement = statement.where(or_(*[_role_contains(getattr(Event, field), args.person_id) for field in fields]))
    if args.category:
        statement = statement.where(Event.event_category_id.in_(
            select(EventCategory.id).where(func.lower(EventCategory.code) == args.category.lower())))
    if args.exclude_cancelled:
        statement = statement.where(Event.is_cancelled.is_(False))
    return statement


def list_events(db: Session, principal: ToolContext, args: ListArgs, *, offset: int, limit: int) -> list[Event]:
    statement = _query(principal, args)
    if statement is None:
        return []
    if args.order == "desc":
        ordering = (Event.event_date.desc(), Event.start_time.desc().nulls_last(), Event.id.desc())
    else:
        ordering = (Event.event_date.asc(), Event.start_time.asc().nulls_last(), Event.id.asc())
    return list(db.scalars(statement.order_by(*ordering).offset(offset).limit(limit)))


def get_event(db: Session, principal: ToolContext, public_id: uuid.UUID) -> Event:
    """Ein Termin, den ``events_list`` zeigen würde - sonst ``NotFound`` (fremd, unbekannt, über der Stufe
    oder ausserhalb der Freigabe: dieselbe Antwort, kein Orakel)."""
    statement = _query(principal)
    event = db.scalar(statement.where(Event.public_id == public_id)) if statement is not None else None
    if event is None:
        raise NotFound()
    return event


def count(db: Session, principal: ToolContext) -> int:
    statement = _query(principal)
    if statement is None:
        return 0
    return int(db.scalar(select(func.count()).select_from(statement.with_only_columns(Event.id).subquery())) or 0)


def verify(db: Session, principal: ToolContext, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    statement = _query(principal)
    if statement is None or not ids:
        return set()
    return set(db.scalars(statement.with_only_columns(Event.public_id).where(Event.public_id.in_(list(dict.fromkeys(ids))))))


register_verifier("events", verify)


def known_category(db: Session, code: str | None) -> tuple[str | None, str | None]:
    """Kategorie-Filter eines Werkzeugs prüfen (1.19, Modellvergleich 26.12.: das Modell erfand Codes wie «kinder» und
    zählte dann null Termine). Bekannter Code -> (code, None); unbekannter -> (None, Hinweis mit den gültigen Codes),
    gefiltert wird dann nicht nach Kategorie. Terminkategorien sind globale Referenzdaten (kein Organisationsinhalt)."""
    if not code:
        return None, None
    codes = sorted(db.scalars(select(EventCategory.code)))
    if code.lower() in {item.lower() for item in codes}:
        return code, None
    return None, (f"Die Kategorie «{code}» gibt es nicht; ohne Kategorie-Filter gezählt bzw. gelistet. Gültige "
                  f"Kategorien: {', '.join(codes)}. Personen (z. B. Kinder, Mitglieder) sind keine Kategorie.")


def category_codes(db: Session, ids: set[int]) -> dict[int, str]:
    if not ids:
        return {}
    return dict(db.execute(select(EventCategory.id, EventCategory.code).where(EventCategory.id.in_(ids))).all())


def role_ids(event: Event, field: str) -> list[int]:
    """Personen-IDs eines Rollenfelds (Reihenfolge wie gespeichert, ohne Doppelte und Fremdwerte)."""
    from app.services.block_config_shape import bigint_digits

    ids = []
    for value in getattr(event, field) or []:
        if isinstance(value, bool):
            continue
        number = value if isinstance(value, int) else bigint_digits(str(value)) if isinstance(value, str) else None
        if number is not None:
            ids.append(number)
    return list(dict.fromkeys(ids))


def field_config(db: Session, tenant_id: int):
    """Namen und Sichtbarkeit der Zusatzfelder (Einstellungen › Termine) des eigenen Mandanten."""
    from app.schemas.event_field_config import EventFieldConfig

    return EventFieldConfig.from_stored(db.scalar(select(Tenant.event_field_config_json).where(Tenant.id == tenant_id)))


def cycles(db: Session, events: list[Event]) -> dict[int, list[tuple[str, int]]]:
    """Zyklen je Termin (Name der Zyklus-Einstellung, Jahr) - nur Zyklen des eigenen Mandanten."""
    pairs = [(event.id, item.cycle_config_id, item.cycle_year) for event in events for item in (event.cycle_assignments or [])]
    if not pairs:
        return {}
    tenant_ids = {event.tenant_id for event in events}
    names = dict(db.execute(select(CycleConfig.id, CycleConfig.name).where(
        CycleConfig.id.in_({config for _, config, _ in pairs}), CycleConfig.tenant_id.in_(tenant_ids))).all())
    result: dict[int, list[tuple[str, int]]] = {}
    for event_id, config_id, year in pairs:
        if config_id in names:
            result.setdefault(event_id, []).append((names[config_id], int(year)))
    return result


def attendance_rows(db: Session, principal: ToolContext, event: Event) -> list[tuple[int | None, str | None, str | None]]:
    """Rückmeldung und Anwesenheit je Person (Personen-ID, rsvp, status) eines Termins mit
    Anwesenheitserfassung - ohne «nicht mehr eingeladen», ohne Gründe, ohne erfassende Personen.
    Der Aufrufer prüft den Lesenachweis «Anwesenheit führen»."""
    if not event.attendance_enabled:
        return []
    return [tuple(row) for row in db.execute(
        select(EventAttendance.participant_id, EventAttendance.rsvp, EventAttendance.status)
        .where(EventAttendance.tenant_id == principal.tenant_id, EventAttendance.event_id == event.id,
               EventAttendance.no_longer_invited.is_(False))
        .order_by(EventAttendance.id.asc())
    ).all()]


def reminder_info(db: Session, principal: ToolContext, event: Event) -> dict:
    """Erinnerung an den Termin (1.19 D2): Zustand, Zeitpunkte (Tage vorher), nächste Erinnerung -
    hocX rechnet das Datum. Nur Einstellungen, keine Personen."""
    from app.core.swiss_date import swiss_today
    from app.models import Tenant
    from app.notifications import event_reminders

    info = event_reminders.next_reminder(db, db.get(Tenant, principal.tenant_id), event, today=swiss_today())
    text = {"org_off": "aus (Organisation)", "event_off": "für diesen Termin aus", "on": "an", "none": "keine (ohne Anwesenheit, abgesagt oder abgeschlossen)"}
    audience = {"invited": "alle Eingeladenen ausser Abgemeldeten", "unanswered": "nur wer noch nicht geantwortet hat", "accepted": "nur Angemeldete"}
    source = {"org": "Vorgabe der Organisation", "template": "eigene Zeitpunkte der Sitzungsvorlage", "tag": "eigene Zeitpunkte der Terminart"}
    on = info["state"] == "on"
    return {
        "zustand": text[info["state"]], "tage_vorher": info["days"] if on else [], "naechste": info["next"],
        "an_wen": audience[info["audience"]] if on else None, "zeitpunkte_aus": source[info["source"]] if on else None,
    }


def attendance_summary(db: Session, principal: ToolContext, event: Event):
    """Zahlen zur Rückmeldung/Anwesenheit eines Termins (wie ``attendance_stats``)."""
    from app.services import event_attendance_service

    return event_attendance_service.summaries(db, principal.tenant_id, [event.id]).get(event.id) or event_attendance_service.Summary()


def people_count(event: Event) -> int:
    """Anzahl der Personen in allen Rollen des Termins (ohne Namen)."""
    ids: set[int] = set()
    for column in (event.organizer_ids, event.leadership_ids, event.participant_ids, event.spezial1_ids, event.spezial2_ids, event.spezial3_ids):
        ids.update(int(value) for value in (column or []) if isinstance(value, int))
    return len(ids) or int(event.participant_count or 0)
