"""Nachgebaute hitobito-Instanz für Tests und den E2E-Stack (CONNECTIONS_FAKE_PROVIDERS, nur Test-Stacks).

Code-Modell nach Plan 13.6 d (keine Mitschnitte, keine echten Daten, nur Fantasienamen und
``example.org``-Adressen). Bildet nach, was der Abgleich braucht:

- ``/api/role_types`` öffentlich (ohne Token), ``/api/groups`` und ``/api/roles`` nur mit dem
  Token im Header ``X-Token`` (Query-Token wird abgelehnt, damit Tests merken, wenn er in die URL
  rutscht); falscher Token → 401.
- Default-Scope «heute aktiv», ``filter[active][eq]=<Datum>``, ``filter[group_id][eq]``,
  ``filter[type][eq]`` und ``filter[person_id][eq]`` mit Listen, ``filter[layer_group_id][eq]``,
  ``include=person|layer_group``, Seiten mit ``links.next``. Form wie echtes hitobito wählbar
  (``next_link``): ``relative`` (Produktion: Graphiti-``base_url`` ist nicht gesetzt →
  ``/api/roles?…``), ``schemeless`` (``host/api/roles?…``, hitobito-Testumgebung), ``http``
  (Rails hinter TLS-Proxy) oder ``absolute`` (``https://…``).
- Zugriffsbereiche wie ``ApiScopeAbility::REQUIRED_SCOPES``: Rollen brauchen «Personen» und
  «Gruppen», Gruppen brauchen «Gruppen»; fehlt einer → 403 (``scopes``).
- Jubla-Austritt-Automatik (``alumnus_manager.rb``): endet die letzte Rolle einer Person in einer
  Gruppe, entsteht dort eine Rolle ``…::Alumnus`` und eine Mitgliedschaft im Ehemaligenverein.
- «Rolle löschen» wie ``Role#destroy`` (hitobito ``app/models/role.rb``, 1.12.2): hat die Rolle
  vor heute begonnen, endet sie rückwirkend **gestern** (``end_on = Date.current.yesterday``),
  sonst wird sie hart gelöscht; danach die Jubla-Automatik (``Jubla::Role#alumnus_manager_create``,
  erst ab ``minimum_days_for_alumnus`` = 7 Tagen Rollenalter).
- Sichtbarkeit wie ``JsonApi::RoleReadables`` → ``PersonFullReadables``: Rollen und Personen
  sieht der Token nur, solange die Person heute irgendeine aktive Rolle hat (``default_scope``).
- Personen haben absichtlich weitere Attribute (Geburtsdatum, J+S-Nummer …). Die echten Fieldsets
  blenden sie aus; mit ``ignore_fieldsets=True`` liefert der Fake sie trotzdem, damit Tests prüfen,
  dass der Parser sie verwirft.

Die Rollentypen der Jubla folgen Plan 13.2 (aus dem Wagon-Code), die von Pfadi/Cevi sind
gekürzte, synthetische Beispiele für die Generik-Tests.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from urllib.parse import urlencode

from app.core.swiss_date import swiss_today
from app.services.cloud_import.fake_http import FakeRequest, FakeResponse, FakeTransport

# Nur für Tests/E2E: zufällig wirkender, fester Wert (kein Geheimnis, gilt nur gegen den Fake)
FAKE_TOKEN = "fakehitobito" + "0" * 38

JUBLA_ROLE_TYPES: list[tuple[str, str, str | None]] = [
    ("Group::Flock::Leader", "Scharleitung", "member"),
    ("Group::Flock::CampLeader", "Lagerleitung", "member"),
    ("Group::Flock::GroupAdmin", "Adressverwaltung", "member"),
    ("Group::Flock::Guide", "Leiter/in", "member"),
    ("Group::Flock::President", "Präses", "member"),
    ("Group::Flock::Treasurer", "Kassier*in", "member"),
    ("Group::Flock::Coach", "Coach", None),
    ("Group::Flock::Advisor", "Scharbegleitung", None),
    ("Group::Flock::External", "Extern", "external"),
    ("Group::Flock::DispatchAddress", "Versandadresse", "member"),
    ("Group::Flock::Alumnus", "Austritt", "alumnus"),
    ("Group::ChildGroup::Leader", "Leitung", "member"),
    ("Group::ChildGroup::GroupAdmin", "Adressverwaltung", "member"),
    ("Group::ChildGroup::Child", "Kind", "member"),
    ("Group::ChildGroup::Alumnus", "Austritt", "alumnus"),
    ("Group::SimpleGroup::Leader", "Leitung", "member"),
    ("Group::SimpleGroup::Member", "Mitglied", "member"),
    ("Group::SimpleGroup::Alumnus", "Austritt", "alumnus"),
    ("Group::FlockAlumnusGroup::Leader", "Leitung", "member"),
    ("Group::FlockAlumnusGroup::Member", "Mitglied", "member"),
]
PBS_ROLE_TYPES: list[tuple[str, str, str | None]] = [
    ("Group::Abteilung::Abteilungsleitung", "Abteilungsleiter*in", "member"),
    ("Group::Abteilung::Adressverwaltung", "Adressverwaltung", "member"),
    ("Group::Abteilung::Passivmitglied", "Passivmitglied", "passive"),
    ("Group::Pfadi::Einheitsleitung", "Einheitsleiter*in", "member"),
    ("Group::Pfadi::Pfadi", "Pfadi", "member"),
    ("Group::Ehemalige::Mitglied", "Mitglied", "member"),
]
CEVI_ROLE_TYPES: list[tuple[str, str, str | None]] = [
    ("Group::Jungschar::Abteilungsleiter", "Abteilungsleiter/-in", "member"),
    ("Group::Stufe::Stufenleiter", "Stufenleiter/-in", "member"),
    ("Group::Gruppe::Teilnehmer", "Teilnehmer/-in", "member"),
    ("Group::JungscharExterne::Externer", "Externe/-r", "member"),
]


@dataclass
class FakeGroup:
    id: int
    name: str
    type: str
    parent_id: int | None
    layer_group_id: int


@dataclass
class FakePerson:
    id: int
    first_name: str
    last_name: str
    email: str | None
    # Kontaktfelder (P6): werden nur mit den passenden Fieldsets geliefert
    birthday: str = "2012-04-01"
    nickname: str | None = None
    street: str | None = "Musterweg"
    housenumber: str | None = "3"
    zip_code: str | None = "3000"
    town: str | None = "Bern"
    country: str | None = "CH"
    # Liste (Nummer, Label); Label "mobile" → phone_mobile, sonst phone_other
    phone_numbers: list[tuple[str, str]] = field(default_factory=list)
    # Felder, die hocX nie übernehmen darf (Datenminimierung)
    gender: str = "w"
    j_s_number: str = "123456"


@dataclass
class FakeRole:
    id: int
    person_id: int
    group_id: int
    type: str
    start_on: date | None
    end_on: date | None = None
    created_at: str = "2024-08-01T10:00:00+02:00"


def _json(data, status: int = 200) -> FakeResponse:
    return FakeResponse(status=status, headers={"Content-Type": "application/vnd.api+json"}, body=json.dumps(data).encode("utf-8"))


def _error(status: int) -> FakeResponse:
    return _json({"errors": [{"status": str(status), "title": "Forbidden" if status == 403 else "Unauthorized"}]}, status)


@dataclass
class FakeHitobito:
    host: str = "db.jubla.ch"
    token: str = FAKE_TOKEN
    today: date = field(default_factory=swiss_today)
    groups: list[FakeGroup] = field(default_factory=list)
    people: dict[int, FakePerson] = field(default_factory=dict)
    roles: list[FakeRole] = field(default_factory=list)
    role_types: list[tuple[str, str, str | None]] = field(default_factory=lambda: list(JUBLA_ROLE_TYPES))
    fail_status: int | None = None
    # Seite n (1-basiert) antwortet mit diesem Status (unvollständiger Abruf)
    fail_page: tuple[int, int] | None = None
    foreign_next: bool = False
    # Form von links.next: "relative" (wie db.jubla.ch), "schemeless", "http" oder "absolute"
    next_link: str = "relative"
    # Zugriffsbereiche des Tokens (hitobito: people, groups, …)
    scopes: frozenset[str] = frozenset({"people", "groups"})
    # False: hitobito vor 2.11 (ohne /api/role_types) → 404
    role_types_endpoint: bool = True
    ignore_fieldsets: bool = False
    page_size_cap: int = 200
    requests: list[FakeRequest] = field(default_factory=list)
    _next_role_id: int = 1000
    # Anlässe/Teilnahmen (1.12, fake_events.py) und Bereiche am Token
    events: list = field(default_factory=list)
    participations: list = field(default_factory=list)
    scopes: set[str] = field(default_factory=lambda: {"people", "groups", "events", "event_participations"})

    # --- Szenario ------------------------------------------------------------------------------

    def add_role(self, person_id: int, group_id: int, role_type: str, start_on: date | None = None, end_on: date | None = None) -> FakeRole:
        self._next_role_id += 1
        role = FakeRole(self._next_role_id, person_id, group_id, role_type, start_on or date(2024, 8, 1), end_on)
        self.roles.append(role)
        return role

    def group(self, group_id: int) -> FakeGroup:
        return next(group for group in self.groups if group.id == group_id)

    def end_roles(self, person_id: int, on: date, *, alumni: bool = True) -> None:
        """Rollen der Person enden am Tag ``on``; danach Jubla-Austritt-Automatik."""
        ended_groups = []
        for role in self.roles:
            if role.person_id == person_id and role.end_on is None and "Alumnus" not in role.type and "AlumnusGroup" not in role.type:
                role.end_on = on
                ended_groups.append(role.group_id)
        if not alumni:
            return
        for group_id in dict.fromkeys(ended_groups):
            group = self.group(group_id)
            self.add_role(person_id, group_id, f"{group.type}::Alumnus", start_on=on + timedelta(days=1))
        alumni_group = next((group for group in self.groups if group.type.endswith("AlumnusGroup")), None)
        if alumni_group is not None and ended_groups:
            self.add_role(person_id, alumni_group.id, f"{alumni_group.type}::Member", start_on=on + timedelta(days=1))

    def delete_role(self, person_id: int, *, group_id: int | None = None, alumni: bool = True) -> None:
        """«Rolle löschen» in hitobito am Tag ``today`` (``Role#destroy`` + Jubla-Automatik)."""
        ended_groups = []
        for role in list(self.roles):
            if role.person_id != person_id or "Alumnus" in role.type or (group_id is not None and role.group_id != group_id):
                continue
            if not self._active(role, self.today):
                continue
            if role.start_on is None or role.start_on < self.today:
                role.end_on = self.today - timedelta(days=1)
                if role.start_on is None or (self.today - role.start_on).days >= 7:
                    ended_groups.append(role.group_id)
            else:
                self.roles.remove(role)  # ``vanilla_destroy``: noch nicht begonnen
        if not alumni:
            return
        for found in dict.fromkeys(ended_groups):
            if not any(role.person_id == person_id and role.group_id == found and self._active(role, self.today) for role in self.roles):
                self.add_role(person_id, found, f"{self.group(found).type}::Alumnus", start_on=self.today)
        alumni_group = next((group for group in self.groups if group.type.endswith("AlumnusGroup")), None)
        if alumni_group is not None and ended_groups:
            self.add_role(person_id, alumni_group.id, f"{alumni_group.type}::Member", start_on=self.today)

    def advance(self, days: int) -> None:
        self.today = self.today + timedelta(days=days)

    # --- HTTP ----------------------------------------------------------------------------------

    def _active(self, role: FakeRole, on: date) -> bool:
        return (role.start_on is None or role.start_on <= on) and (role.end_on is None or role.end_on >= on)

    def _paged(self, request: FakeRequest, items: list[dict], included: list[dict]) -> FakeResponse:
        query = request.query
        size = min(int(query.get("page[size]") or 20), self.page_size_cap)
        number = int(query.get("page[number]") or 1)
        if self.fail_page is not None and self.fail_page[0] == number:
            return _error(self.fail_page[1]) if self.fail_page[1] in (401, 403) else FakeResponse(status=self.fail_page[1], body=b"{}")
        chunk = items[(number - 1) * size : number * size]
        body: dict = {"data": chunk, "meta": {"total": len(items)}}
        ids = {(entry["type"], entry["id"]) for entry in chunk}
        wanted = set()
        for entry in chunk:
            for rel in (entry.get("relationships") or {}).values():
                data = rel.get("data") if isinstance(rel, dict) else None
                if isinstance(data, dict):
                    wanted.add((data["type"], data["id"]))
                elif isinstance(data, list):  # has_many (Anlass-Daten, Rollen einer Teilnahme)
                    wanted.update((entry["type"], entry["id"]) for entry in data if isinstance(entry, dict))
        # Verschachtelte includes (z. B. person.phone_numbers): Beziehungen bereits aufgenommener
        # included-Einträge mitziehen, bis nichts Neues mehr dazukommt.
        present = {(entry["type"], entry["id"]): entry for entry in included}
        changed = True
        while changed:
            changed = False
            for key in list(wanted):
                entry = present.get(key)
                if entry is None:
                    continue
                for rel in (entry.get("relationships") or {}).values():
                    data = rel.get("data") if isinstance(rel, dict) else None
                    refs = [data] if isinstance(data, dict) else (data if isinstance(data, list) else [])
                    for ref in refs:
                        if isinstance(ref, dict) and (ref.get("type"), ref.get("id")) not in wanted:
                            wanted.add((ref["type"], ref["id"]))
                            changed = True
        if included:
            body["included"] = [entry for entry in included if (entry["type"], entry["id"]) in wanted and (entry["type"], entry["id"]) not in ids]
        if number * size < len(items):
            params = dict(query)
            params["page[number]"] = str(number + 1)
            host = "evil.example.org" if self.foreign_next else self.host
            target = f"{request.path}?{urlencode(params)}"
            style = "absolute" if self.foreign_next and self.next_link == "relative" else self.next_link
            prefix = {"relative": "", "schemeless": host, "http": f"http://{host}"}.get(style, f"https://{host}")
            body["links"] = {"self": f"{prefix}{request.path}?{urlencode(query)}", "next": f"{prefix}{target}"}
        return _json(body)

    def _fields(self, query: dict, kind: str) -> set[str] | None:
        raw = query.get(f"fields[{kind}]")
        if raw is None or self.ignore_fieldsets:
            return None
        return set(raw.split(","))

    @staticmethod
    def _pick(attributes: dict, fields: set[str] | None) -> dict:
        return attributes if fields is None else {key: value for key, value in attributes.items() if key in fields}

    def _group_json(self, group: FakeGroup, fields: set[str] | None) -> dict:
        attributes = {
            "name": group.name, "display_name": group.name, "type": group.type,
            "parent_id": group.parent_id, "layer_group_id": group.layer_group_id,
        }
        return {"id": str(group.id), "type": "groups", "attributes": self._pick(attributes, fields)}

    def _roles(self, request: FakeRequest) -> FakeResponse:
        query = request.query
        on = date.fromisoformat(query["filter[active][eq]"]) if query.get("filter[active][eq]") else self.today
        groups = set(query["filter[group_id][eq]"].split(",")) if query.get("filter[group_id][eq]") else None
        types = set(query["filter[type][eq]"].split(",")) if query.get("filter[type][eq]") else None
        persons = set(query["filter[person_id][eq]"].split(",")) if query.get("filter[person_id][eq]") else None
        include = set((query.get("include") or "").split(",")) - {""}
        role_fields = self._fields(query, "roles")
        # RoleReadables/PersonFullReadables: nur Personen mit einer heute aktiven Rolle
        visible = {role.person_id for role in self.roles if self._active(role, self.today)}
        selected = [
            role for role in self.roles
            if self._active(role, on) and (groups is None or str(role.group_id) in groups) and (types is None or role.type in types)
            and (persons is None or str(role.person_id) in persons) and role.person_id in self.people and role.person_id in visible
        ]
        items = []
        for role in selected:
            group = self.group(role.group_id)
            attributes = {
                "person_id": role.person_id, "group_id": role.group_id, "type": role.type, "label": None,
                "start_on": role.start_on.isoformat() if role.start_on else None, "end_on": role.end_on.isoformat() if role.end_on else None,
                "created_at": role.created_at,
            }
            items.append({
                "id": str(role.id), "type": "roles", "attributes": self._pick(attributes, role_fields),
                "relationships": {
                    "person": {"data": {"type": "people", "id": str(role.person_id)}},
                    "layer_group": {"data": {"type": "groups", "id": str(group.layer_group_id)}},
                },
            })
        included: list[dict] = []
        want_phone = any("phone_numbers" in token for token in include)
        if "person" in include or any(token.startswith("person") for token in include):
            fields = self._fields(query, "people")
            phone_fields = self._fields(query, "phone_numbers")
            for person in self.people.values():
                if person.id not in visible:
                    continue
                attributes = {
                    "first_name": person.first_name, "last_name": person.last_name, "email": person.email, "nickname": person.nickname,
                    "birthday": person.birthday, "street": person.street, "housenumber": person.housenumber,
                    "zip_code": person.zip_code, "town": person.town, "country": person.country,
                    "gender": person.gender, "j_s_number": person.j_s_number,
                }
                entry: dict = {"id": str(person.id), "type": "people", "attributes": self._pick(attributes, fields)}
                if want_phone:
                    number_ids = [f"{person.id}-{index}" for index in range(len(person.phone_numbers))]
                    entry["relationships"] = {"phone_numbers": {"data": [{"type": "phone_numbers", "id": nid} for nid in number_ids]}}
                    for nid, (number, label) in zip(number_ids, person.phone_numbers, strict=False):
                        included.append({"id": nid, "type": "phone_numbers",
                                         "attributes": self._pick({"number": number, "label": label}, phone_fields)})
                included.append(entry)
        if "layer_group" in include:
            fields = self._fields(query, "groups")
            included.extend(self._group_json(group, fields) for group in self.groups if group.layer_group_id == group.id)
        return self._paged(request, items, included)

    def handle(self, request: FakeRequest) -> FakeResponse:
        self.requests.append(request)
        if self.fail_status is not None:
            return FakeResponse(status=self.fail_status, headers={"Retry-After": "60"}, body=b"{}")
        if request.method != "GET" or request.host != self.host:
            return FakeResponse(status=404, body=b"")
        query = request.query
        if "token" in query:
            return FakeResponse(status=400, body=b"{}")
        if request.path == "/api/role_types" and not self.role_types_endpoint:
            # Rails ohne Route (hitobito vor 2.11): 404 vor jeder Anmeldung
            return FakeResponse(status=404, body=b"")
        if request.path == "/api/role_types":
            items = [
                {"id": name, "type": "role_types", "attributes": {"label": label, "kind": kind}}
                for name, label, kind in self.role_types
            ]
            return self._paged(request, items, [])
        token = request.headers.get("X-Token")
        if token != self.token:
            return _error(401)
        needed = {"/api/groups": {"groups"}, "/api/roles": {"people", "groups"}}.get(request.path, set())
        if not needed <= self.scopes:
            return _error(403)
        if request.path == "/api/groups":
            layer = query.get("filter[layer_group_id][eq]")
            fields = self._fields(query, "groups")
            items = [self._group_json(group, fields) for group in self.groups if layer is None or str(group.layer_group_id) == layer]
            return self._paged(request, items, [])
        if request.path == "/api/roles":
            return self._roles(request)
        if request.path in ("/api/events", "/api/event_participations"):
            from app.services.connections.hitobito import fake_events

            if request.path == "/api/events":
                return fake_events.handle_events(self, request)
            return fake_events.handle_participations(self, request)
        return FakeResponse(status=404, body=b"")


def jubla_schar(*, today: date | None = None, second_flock: bool = False) -> FakeHitobito:
    """Schar «Jungwacht Muster» (Plan 13.6 d): Leitungsteam, zwei Kindergruppen mit je fünf Kindern
    (darunter zwei Geschwister mit gleicher E-Mail), einfache Gruppe, Ehemaligenverein, Coach,
    Versandadresse, Externe, zwei Ehemalige und eine Austritt-Rolle."""
    fake = FakeHitobito(today=today or swiss_today())
    fake.groups = [
        FakeGroup(100, "Jungwacht Muster", "Group::Flock", None, 100),
        FakeGroup(101, "Asterix", "Group::ChildGroup", 100, 100),
        FakeGroup(102, "Mickey", "Group::ChildGroup", 100, 100),
        FakeGroup(103, "Materialteam", "Group::SimpleGroup", 100, 100),
        FakeGroup(104, "Ehemalige", "Group::FlockAlumnusGroup", 100, 100),
    ]
    names = [
        (1, "Lena", "Sommer", "Group::Flock::Leader", 100),
        (2, "Tim", "Berger", "Group::Flock::CampLeader", 100),
        (3, "Pia", "Keller", "Group::Flock::President", 100),
        (4, "Kai", "Frei", "Group::Flock::Treasurer", 100),
        (5, "Noah", "Graf", "Group::ChildGroup::Leader", 101),
        (6, "Mia", "Huber", "Group::ChildGroup::Leader", 102),
        (17, "Rolf", "Coachmann", "Group::Flock::Coach", 100),
        (18, "Familie", "Post", "Group::Flock::DispatchAddress", 100),
        (19, "Eva", "Extern", "Group::Flock::External", 100),
        (20, "Alt", "Ehemalig", "Group::FlockAlumnusGroup::Member", 104),
        (21, "Ruth", "Ehemalig", "Group::FlockAlumnusGroup::Member", 104),
        (22, "Udo", "Ausgetreten", "Group::Flock::Alumnus", 100),
        (23, "Sara", "Material", "Group::SimpleGroup::Member", 103),
    ]
    for person_id, first, last, role_type, group_id in names:
        fake.people[person_id] = FakePerson(person_id, first, last, f"{first.lower()}.{last.lower()}@example.org")
        fake.add_role(person_id, group_id, role_type, start_on=date(2023, 8, 15))
    children = [
        (7, "Lia", "Meier", 101), (8, "Jan", "Roth", 101), (9, "Ida", "Kunz", 101), (10, "Max", "Wyss", 101), (11, "Ena", "Bühler", 101),
        (12, "Leo", "Moser", 102), (13, "Zoe", "Baumann", 102), (14, "Tom", "Schmid", 102),
        (15, "Anna", "Zwilling", 102), (16, "Ben", "Zwilling", 102),
    ]
    for person_id, first, last, group_id in children:
        email = "familie.zwilling@example.org" if last == "Zwilling" else f"eltern.{last.lower()}@example.org"
        fake.people[person_id] = FakePerson(person_id, first, last, email)
        fake.add_role(person_id, group_id, "Group::ChildGroup::Child", start_on=date(2024, 8, 20))
    if second_flock:
        fake.groups.append(FakeGroup(200, "Blauring Nachbar", "Group::Flock", None, 200))
        fake.people[30] = FakePerson(30, "Nora", "Nachbar", "nora.nachbar@example.org")
        fake.add_role(30, 200, "Group::Flock::Leader", start_on=date(2022, 1, 1))
    return fake


_shared: FakeHitobito | None = None


def shared() -> FakeHitobito:
    global _shared
    if _shared is None:
        from app.services.connections.hitobito import fake_events

        _shared = jubla_schar()
        fake_events.seed(_shared)
    return _shared


def transport() -> FakeTransport:
    """Transport für den E2E-Stack (``api.client_for`` im Fake-Modus). Antwortet für jeden
    erlaubten Host mit derselben Jubla-Schar."""

    def handle(request: FakeRequest) -> FakeResponse:
        fake = shared()
        fake.host = request.host
        return fake.handle(request)

    return FakeTransport(handle)
