"""Abruf der Anlässe und Lager aus der hitobito-JSON:API (hocX 1.12, Plan 2026-12-03).

Belegt im Open-Source-Quellcode (github.com/hitobito/hitobito, master, Stand 2026-12):

- ``GET /api/events`` (``JsonApi::EventsController``, ``EventResource``): Attribute ``name``,
  ``description`` (Klartext), ``location``, ``motto``, ``cost``, ``type`` (``Event``,
  ``Event::Course``, in den Wagons ``Event::Camp``), ``group_ids``, ``updated_at``; nur bei Kursen
  (``Event::CourseResource``) zusätzlich ``state`` (z. B. ``canceled``). Beziehung ``dates``
  (``Event::DateResource``: ``start_at``, ``finish_at``, ``label``, ``location``). Filter
  ``filter[group_id][eq]`` (Liste), ``filter[after_or_on][eq]``, ``filter[id][eq]`` (Graphiti).
  Zugriff: ``authorize!(:list_available, Event)``; ohne Token-Bereich ``events`` lehnt
  ``ApiScopeAbility`` ab → 403. Sichtbar sind die Anlässe der eigenen Ebene (``EventReadables``).
- ``GET /api/event_participations`` (``Event::ParticipationResource``): ``event_id``,
  ``participant_id``, ``participant_type`` (``Person`` oder ``Event::Guest``), Beziehung ``roles``
  (``Event::RoleResource``: ``type``, ``label``). Nur aktive Teilnahmen (``base_scope … .active``).
  Token-Bereich ``event_participations`` nötig (sonst 403 über ``authorize!(:index, …)``), lesbar
  über ``layer_read``/``layer_and_below_read`` auf die Anlässe der Ebene
  (``JsonApi::EventParticipationReadables``).

Datenminimierung: Teilnahmen nur mit ``event_id``, ``participant_id``, ``participant_type`` und den
Rollentypen - **keine** Personenattribute (kein ``include=person``). hocX braucht die hitobito-ID
nur, um bereits verknüpfte Mitglieder zu erkennen; alle anderen zählen nur als Zahl. Die IDs werden
nicht gespeichert. Bei Anlässen verwirft der Parser alles ausser der Allowlist unten
(``application_contact_id`` u. ä. landen nie in hocX).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any

from app.services.cloud_import.http import SafeHttpClient
from app.services.connections.hitobito import api
from app.services.connections.providers.base import InvalidSourceData

MAX_EVENTS = 500
MAX_PARTICIPATIONS = 6000
ID_BATCH = 40
DESCRIPTION_MAX = 4000
TEXT_MAX = 300
CANCELLED_STATES = frozenset({"canceled", "cancelled"})


class ScopeMissing(api.TokenRejected):
    """Token gültig, aber ohne Bereich «Anlässe» bzw. «Teilnahmen» (hitobito antwortet 403)."""

    def __init__(self, scope: str) -> None:
        super().__init__(403)
        self.scope = scope


@dataclass
class EventRecord:
    external_id: str
    title: str
    type: str
    starts_on: date
    ends_on: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    location: str | None = None
    description: str | None = None
    motto: str | None = None
    cost: str | None = None
    cancelled: bool = False
    # Liefert hitobito einen Zustand (``state``)? Nur Kurse; Lager (Event::Camp) und einfache
    # Anlässe nicht - dort führt hocX «abgesagt» selbst (Nutzer-Entscheid 03.12.2026).
    has_state: bool = False
    group_ids: list[str] = field(default_factory=list)
    updated_at: str | None = None

    def as_snapshot(self) -> dict[str, Any]:
        return {
            "title": self.title, "type": self.type, "starts_on": self.starts_on.isoformat(),
            "ends_on": self.ends_on.isoformat() if self.ends_on else None,
            "start_time": self.start_time.strftime("%H:%M") if self.start_time else None,
            "end_time": self.end_time.strftime("%H:%M") if self.end_time else None,
            "location": self.location, "description": self.description, "motto": self.motto, "cost": self.cost,
            "cancelled": self.cancelled, "has_state": self.has_state, "group_ids": self.group_ids[:20],
        }


@dataclass(frozen=True)
class Participation:
    event_id: str
    person_id: str | None  # None bei Gästen (Event::Guest): zählen, nie verknüpfen
    role_types: tuple[str, ...]


def _datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _local(value: datetime) -> datetime:
    from zoneinfo import ZoneInfo

    return value.astimezone(ZoneInfo("Europe/Zurich")) if value.tzinfo else value


def _clock(value: datetime | None) -> time | None:
    """Uhrzeit nur, wenn hitobito eine angegeben hat (Mitternacht = ganztägig)."""
    if value is None:
        return None
    local = _local(value).time().replace(second=0, microsecond=0)
    return None if local == time(0, 0) else local


def parse_event(item: dict, dates: list[dict]) -> EventRecord | None:
    external_id = api._id(item.get("id"))
    attributes = api._attributes(item)
    event_type = str(attributes.get("type") or item.get("type") or "Event")
    if event_type == "events":
        event_type = "Event"
    if not api.TYPE_RE.match(event_type) and event_type != "Event":
        event_type = "Event"
    starts: list[datetime] = []
    ends: list[datetime] = []
    for entry in dates:
        date_attributes = api._attributes(entry)
        start = _datetime(date_attributes.get("start_at"))
        if start is None:
            continue
        starts.append(start)
        ends.append(_datetime(date_attributes.get("finish_at")) or start)
    title = api._text(attributes.get("name"), TEXT_MAX)
    if external_id is None or not title or not starts:
        return None
    first = min(starts, key=lambda value: _local(value))
    last = max(ends, key=lambda value: _local(value))
    start_day, end_day = _local(first).date(), _local(last).date()
    description = attributes.get("description")
    description = description.replace("\x00", "").strip()[:DESCRIPTION_MAX] if isinstance(description, str) else None
    group_ids = [gid for gid in (api._id(value) for value in (attributes.get("group_ids") or [])) if gid] if isinstance(attributes.get("group_ids"), list) else []
    state = str(attributes.get("state") or "").lower()
    return EventRecord(
        external_id=external_id, title=title, type=event_type, starts_on=start_day,
        ends_on=end_day if end_day > start_day else None, start_time=_clock(first), end_time=_clock(last) if last != first else None,
        location=api._text(attributes.get("location"), TEXT_MAX), description=description or None,
        motto=api._text(attributes.get("motto"), TEXT_MAX), cost=api._text(attributes.get("cost"), TEXT_MAX),
        cancelled=state in CANCELLED_STATES, has_state=bool(state), group_ids=group_ids,
        updated_at=str(attributes.get("updated_at"))[:40] if attributes.get("updated_at") else None,
    )


def _guard(path: str, scope: str, call):
    try:
        return call()
    except api.TokenRejected as exc:
        if exc.status == 403:
            raise ScopeMissing(scope) from None
        raise


def _parse_events(data: list[dict], included: list[dict]) -> list[EventRecord]:
    dates_by_id = {str(entry.get("id")): entry for entry in included if entry.get("type") in ("event_dates", "dates")}
    result: list[EventRecord] = []
    for item in data:
        relationships = item.get("relationships") if isinstance(item.get("relationships"), dict) else {}
        rel = relationships.get("dates") if isinstance(relationships, dict) else None
        refs = rel.get("data") if isinstance(rel, dict) else None
        dates = [dates_by_id[str(ref.get("id"))] for ref in (refs or []) if isinstance(ref, dict) and str(ref.get("id")) in dates_by_id]
        record = parse_event(item, dates)
        if record is not None:
            result.append(record)
    if len(result) > MAX_EVENTS:
        raise InvalidSourceData("too_many_events")
    return result


def events(client: SafeHttpClient, host: str, token: str, *, group_ids: list[str], after_or_on: date) -> list[EventRecord]:
    """Anlässe/Lager der Gruppen ab ``after_or_on`` (mit Daten)."""
    wanted = sorted({group for group in group_ids if api.ID_RE.match(group)})
    if not wanted:
        raise InvalidSourceData("nothing_selected")
    params = {
        "filter[group_id][eq]": ",".join(wanted[: api.MAX_GROUPS]),
        "filter[after_or_on][eq]": after_or_on.isoformat(),
        "include": "dates",
        "fields[event_dates]": "start_at,finish_at",
    }
    data, included = _guard("/api/events", "events", lambda: api._pages(client, host, "/api/events", params, token))
    allowed = set(wanted)
    # Server-Filter nicht blind vertrauen: nur Anlässe der gewählten Gruppen
    return [record for record in _parse_events(data, included) if not record.group_ids or allowed & set(record.group_ids)]


def events_by_id(client: SafeHttpClient, host: str, token: str, ids: list[str]) -> dict[str, EventRecord]:
    """Gezielte Nachfrage für verknüpfte Anlässe ausserhalb des Zeitfensters (gelöscht → fehlt)."""
    wanted = [value for value in dict.fromkeys(ids) if api.ID_RE.match(value)]
    found: dict[str, EventRecord] = {}
    for start in range(0, len(wanted), ID_BATCH):
        params = {"filter[id][eq]": ",".join(wanted[start : start + ID_BATCH]), "include": "dates", "fields[event_dates]": "start_at,finish_at"}
        data, included = _guard("/api/events", "events", lambda: api._pages(client, host, "/api/events", params, token))
        for record in _parse_events(data, included):
            found[record.external_id] = record
    return found


def participations(client: SafeHttpClient, host: str, token: str, event_ids: list[str]) -> list[Participation]:
    """Aktive Teilnahmen mit Rollentypen, ohne Personenattribute."""
    wanted = [value for value in dict.fromkeys(event_ids) if api.ID_RE.match(value)]
    result: list[Participation] = []
    allowed = set(wanted)
    for start in range(0, len(wanted), ID_BATCH):
        params = {
            "filter[event_id][eq]": ",".join(wanted[start : start + ID_BATCH]),
            "include": "roles",
            "fields[event_participations]": "event_id,participant_id,participant_type",
            "fields[event_roles]": "type",
        }
        data, included = _guard(
            "/api/event_participations", "event_participations",
            lambda: api._pages(client, host, "/api/event_participations", params, token),
        )
        roles_by_id: dict[str, str] = {}
        for entry in included:
            if entry.get("type") not in ("event_roles", "roles"):
                continue
            role_type = str(api._attributes(entry).get("type") or "")
            if api.TYPE_RE.match(role_type):
                roles_by_id[str(entry.get("id"))] = role_type
        for item in data:
            attributes = api._attributes(item)
            event_id = api._id(attributes.get("event_id")) or api._relation_id(item, "event")
            if event_id not in allowed:
                continue  # Server-Filter nicht blind vertrauen
            kind = str(attributes.get("participant_type") or "Person")
            person_id = api._id(attributes.get("participant_id")) if kind == "Person" else None
            relationships = item.get("relationships") if isinstance(item.get("relationships"), dict) else {}
            rel = relationships.get("roles") if isinstance(relationships, dict) else None
            refs = rel.get("data") if isinstance(rel, dict) else None
            types = tuple(sorted({roles_by_id[str(ref.get("id"))] for ref in (refs or []) if isinstance(ref, dict) and str(ref.get("id")) in roles_by_id}))
            if not types:
                continue
            result.append(Participation(event_id=event_id, person_id=person_id, role_types=types))
            if len(result) > MAX_PARTICIPATIONS:
                raise InvalidSourceData("too_many_people")
    return result
