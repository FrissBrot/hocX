"""Anlässe und Teilnahmen der nachgebauten hitobito-Instanz (Tests, E2E; nur Fantasiedaten).

Bildet nach (siehe events_api.py für die Belege im hitobito-Quellcode):

- ``/api/events``: Filter ``group_id``, ``after_or_on``, ``id`` (Listen), ``include=dates``,
  Seiten mit ``links.next``; ohne Bereich ``events`` am Token → 403.
- ``/api/event_participations``: Filter ``event_id`` (Liste), ``include=roles``, nur aktive
  Teilnahmen; ohne Bereich ``event_participations`` → 403. Personen werden nie mitgeliefert.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

from app.services.cloud_import.fake_http import FakeRequest, FakeResponse


@dataclass
class FakeEvent:
    id: int
    name: str
    type: str
    group_ids: list[int]
    dates: list[tuple[str, str | None]]  # (start_at, finish_at) ISO
    location: str | None = None
    description: str | None = None
    motto: str | None = None
    cost: str | None = None
    state: str | None = None


@dataclass
class FakeParticipation:
    id: int
    event_id: int
    person_id: int | None  # None = Gast (Event::Guest)
    roles: list[str] = field(default_factory=list)
    active: bool = True


def _starts(event: FakeEvent) -> date:
    return min(datetime.fromisoformat(start).date() for start, _ in event.dates)


def _ends(event: FakeEvent) -> date:
    return max(datetime.fromisoformat(finish or start).date() for start, finish in event.dates)


def handle_events(fake, request: FakeRequest) -> FakeResponse:
    from app.services.connections.hitobito.fake import _error

    if "events" not in fake.scopes:
        return _error(403)
    query = request.query
    groups = set(query["filter[group_id][eq]"].split(",")) if query.get("filter[group_id][eq]") else None
    ids = set(query["filter[id][eq]"].split(",")) if query.get("filter[id][eq]") else None
    after = date.fromisoformat(query["filter[after_or_on][eq]"]) if query.get("filter[after_or_on][eq]") else None
    include = set((query.get("include") or "").split(",")) - {""}
    items: list[dict] = []
    included: list[dict] = []
    date_id = 9000
    for event in fake.events:
        if groups is not None and not {str(group) for group in event.group_ids} & groups:
            continue
        if ids is not None and str(event.id) not in ids:
            continue
        if after is not None and _ends(event) < after:
            continue
        attributes = {
            "name": event.name, "type": event.type, "group_ids": event.group_ids, "description": event.description,
            "location": event.location, "motto": event.motto, "cost": event.cost, "application_contact_id": 7,
            "updated_at": "2026-11-01T10:00:00+01:00",
        }
        if event.type == "Event::Course" and event.state:
            attributes["state"] = event.state
        refs = []
        for start, finish in event.dates:
            date_id += 1
            refs.append({"type": "event_dates", "id": str(date_id)})
            included.append({"id": str(date_id), "type": "event_dates", "attributes": {"start_at": start, "finish_at": finish}})
        items.append({"id": str(event.id), "type": "events", "attributes": attributes, "relationships": {"dates": {"data": refs}}})
    return fake._paged(request, items, included if "dates" in include else [])


def handle_participations(fake, request: FakeRequest) -> FakeResponse:
    from app.services.connections.hitobito.fake import _error

    if "event_participations" not in fake.scopes:
        return _error(403)
    query = request.query
    events = set(query["filter[event_id][eq]"].split(",")) if query.get("filter[event_id][eq]") else None
    include = set((query.get("include") or "").split(",")) - {""}
    items: list[dict] = []
    included: list[dict] = []
    role_id = 50000
    for part in fake.participations:
        if not part.active or (events is not None and str(part.event_id) not in events):
            continue
        refs = []
        for role_type in part.roles:
            role_id += 1
            refs.append({"type": "event_roles", "id": str(role_id)})
            included.append({"id": str(role_id), "type": "event_roles", "attributes": {"type": role_type, "label": None, "participation_id": part.id}})
        attributes = {
            "event_id": part.event_id, "participant_id": part.person_id if part.person_id is not None else 900 + part.id,
            "participant_type": "Person" if part.person_id is not None else "Event::Guest", "additional_information": "Allergie",
        }
        items.append({"id": str(part.id), "type": "event_participations", "attributes": attributes, "relationships": {"roles": {"data": refs}}})
    return fake._paged(request, items, included if "roles" in include else [])


def seed(fake, *, year: int | None = None) -> None:
    """Sommerlager und Gruppenstunde der Jungwacht Muster (Leitung = verknüpfbare Leitende, Kinder)."""
    year = year or fake.today.year
    camp_year = year if date(year, 7, 20) >= fake.today else year + 1
    fake.events = [
        FakeEvent(
            500, f"Sommerlager {camp_year}", "Event::Camp", [100], [(f"{camp_year}-07-12T14:00:00+02:00", f"{camp_year}-07-20T11:00:00+02:00")],
            location="Lagerhaus Waldegg", description="Zwei Wochen im Zelt.", motto="Ritter und Burgen", cost="CHF 280",
        ),
        FakeEvent(
            501, "Chlausabend", "Event", [101], [(f"{camp_year}-12-06T18:00:00+01:00", f"{camp_year}-12-06T21:00:00+01:00")],
            location="Pfarreisaal",
        ),
    ]
    parts = [
        FakeParticipation(1, 500, 2, ["Event::Role::Leader"]),
        FakeParticipation(2, 500, 5, ["Event::Role::AssistantLeader"]),
        FakeParticipation(3, 500, 6, ["Event::Role::AssistantLeader"]),
        FakeParticipation(4, 500, 23, ["Event::Role::Cook"]),
        FakeParticipation(5, 500, 17, ["Event::Camp::Role::Coach"]),
        FakeParticipation(6, 500, None, ["Event::Role::Helper"]),
    ]
    next_id = 7
    for person_id in range(7, 17):
        parts.append(FakeParticipation(next_id, 500, person_id, ["Event::Role::Participant"]))
        next_id += 1
    parts.append(FakeParticipation(next_id, 500, 16, ["Event::Role::Participant"], active=False))
    parts.append(FakeParticipation(next_id + 1, 501, 5, ["Event::Role::Leader"]))
    parts.append(FakeParticipation(next_id + 2, 501, 7, ["Event::Role::Participant"]))
    fake.participations = parts
