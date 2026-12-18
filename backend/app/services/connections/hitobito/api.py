"""Abruf der hitobito-JSON:API (Plan 2026-11-29, Abschnitte 1, 5 und 13.7 e).

Regeln, die hier und nur hier gelten:

- **Service-Token nur im Header** ``X-Token`` (hitobito erlaubt auch ``?token=``, das nutzen wir
  nie: Geheimnisse gehören nicht in URLs). Der Token steht nie in Logs, Fehlertexten oder
  Ausnahmen; ``SafeHttpClient`` loggt nur Methode, Host und Pfad.
- **Feste Pfade** (``ALLOWED_PATHS``): nie die alten ``.json``-Pfade - die Jubla gibt dort über
  ``Jubla::PersonSerializer`` Elternnamen, Versicherungs- und Bankdaten aus (Plan 13.3).
- **Hosts** nur aus ``instances.allowed_hosts()``; ``links.next`` muss auf denselben Host und Pfad
  zeigen, sonst bricht der Abruf ab (kein Weiterreichen des Tokens an fremde Server). Von
  ``links.next`` übernehmen wir nur Pfad und Query und bauen die URL mit ``https://<Host>`` neu:
  hitobito erzeugt die Links mit Graphiti aus ``ApplicationResource.base_url`` =
  ``routes.default_url_options[:host]`` (hitobito ``app/resources/application_resource.rb``,
  graphiti ``delegates/pagination.rb#pagination_link``), in Produktion nicht gesetzt - der Link
  ist dann relativ (``/api/roles?page[number]=2…``), je nach Instanz auch ohne Schema oder mit
  ``http://`` (1.12.0: «Gruppen laden» brach bei mehr als einer Seite mit ``host_not_allowed`` ab).
- **Datenminimierung:** Sparse Fieldsets fragen nur Vorname, Nachname, E-Mail bzw. Gruppe, Typ und
  Daten der Rollen ab. Der Parser verwirft trotzdem jedes andere Attribut (Geburtsdatum,
  Geschlecht, Adresse, J+S-Nummer …), bevor etwas gespeichert oder geloggt wird.
- Obergrenzen: höchstens ``MAX_PEOPLE`` Personen (Schutz vor einem Kantons-Token), ``MAX_PAGES``
  Seiten je Abruf, ``MAX_JSON_BYTES`` je Antwort.
- Ein Fehler auf irgendeiner Seite bricht den ganzen Abruf ab: dann wird nichts geändert und
  niemand als ausgetreten gewertet.

Annahmen, die vor dem ersten echten Einsatz an einer Testumgebung zu bestätigen sind (Plan 13.6):
Höchstwert von ``page[size]``, ``include=layer_group`` auf dem Rollen-Index und die genaue Form der
Antwort von ``/api/role_types``. Der Parser ist darum tolerant (Attribute oder Beziehungen).
"""

from __future__ import annotations

import re
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

from app.core.config import settings
from app.services.cloud_import import pacing
from app.services.cloud_import.http import (
    MAX_JSON_BYTES, UPSTREAM_FAILED_STATUS, HostPolicy, ProviderError, RealTransport, SafeHttpClient, Transport, check_url,
    raise_for_status,
)
from app.services.connections.hitobito import instances
from app.services.connections.hitobito.instances import RoleType
from app.services.connections.providers.base import IntegrationProvider, InvalidSourceData

# Anlässe/Teilnahmen (1.12, events_api.py): Bereiche «Anlässe» bzw. «Teilnahmen» am Token nötig
ALLOWED_PATHS = frozenset({"/api/roles", "/api/groups", "/api/role_types", "/api/events", "/api/event_participations"})
ID_RE = re.compile(r"^[0-9]{1,18}$")
TYPE_RE = re.compile(r"^[A-Z][A-Za-z0-9]*(::[A-Z][A-Za-z0-9]*){1,4}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-]{20,200}$")
EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,253}\.[^@\s]{2,63}$")
MAX_PEOPLE = 2000
# Warnung «sieht dieser Schlüssel mehr als eine Schar?» (Plan 13.7 b)
MANY_ROLES = 600
PAGE_SIZE = 200
MAX_PAGES = 40
MAX_NAME = 200
EMAIL_MAX = 254
MAX_GROUPS = 500
CACHE_SECONDS = 24 * 3600
_cache: dict[tuple[str, ...], tuple[float, Any]] = {}
_cache_lock = threading.Lock()


# Status für «hitobito hat versagt» an den Browser (nie 502/504, siehe cloud_import.http)
UPSTREAM_STATUS = UPSTREAM_FAILED_STATUS


class TokenRejected(ProviderError):
    """hitobito lehnt den Token ab.

    401: Token unbekannt oder gelöscht (``JsonApiController#authenticate_person!``).
    403: Token gültig, aber ``authorize!(:index, Role|Group)`` scheitert - dem Schlüssel fehlt ein
    Zugriffsbereich (``ApiScopeAbility::REQUIRED_SCOPES``: Rollen brauchen «Personen» UND «Gruppen»,
    Gruppen brauchen «Gruppen»)."""

    def __init__(self, status: int, path: str | None = None) -> None:
        super().__init__("token_rejected", status=status)
        self.path = path

    @property
    def reason(self) -> str:
        """Kuratierter Fehlercode für die Oberfläche."""
        if self.status == 403 and self.path == "/api/groups":
            return "scope_missing_groups"
        if self.status == 403:
            return "scope_missing"
        return "token_rejected"


@dataclass(frozen=True)
class Membership:
    person_id: str
    group_id: str
    type: str
    start_on: date | None
    end_on: date | None


@dataclass
class PersonRecord:
    external_id: str
    first_name: str | None
    last_name: str | None
    email: str | None
    # P6 (1.18): nur gefüllt, wenn das Feld an der Verbindung eingeschaltet ist (sparse fieldsets).
    # Rohwerte aus hitobito; normalisiert wird erst beim Anwenden (person_contact_service, P1).
    nickname: str | None = None
    birthday: str | None = None
    street: str | None = None
    housenumber: str | None = None
    zip_code: str | None = None
    town: str | None = None
    country: str | None = None
    phone_mobile: str | None = None
    phone_other: str | None = None

    def __repr__(self) -> str:  # keine Personendaten in Tracebacks/Logs
        return f"PersonRecord(external_id={self.external_id!r})"


@dataclass
class PeopleSnapshot:
    people: dict[str, PersonRecord] = field(default_factory=dict)
    roles: list[Membership] = field(default_factory=list)


@dataclass
class Layer:
    id: str
    name: str
    type: str
    role_count: int = 0


@dataclass
class Group:
    id: str
    name: str
    type: str
    parent_id: str | None
    layer_group_id: str | None


class HitobitoProvider(IntegrationProvider):
    """hitobito hat keinen festen Host (Instanz je Verbindung) und keine Zeitmarker: die Methoden
    des Zeitmarker-Rahmens sind nicht anwendbar, der Abgleich läuft über ``hitobito.people``."""

    key = "hitobito"
    # Mehrere Vereine teilen sich eine Instanz: höchstens 2 Anfragen/s je Host, Burst 10
    request_rate: tuple[float, int] | None = (2.0, 10)

    def host(self) -> str:
        return next(iter(instances.FIXED_INSTANCES))

    def host_policy(self) -> HostPolicy:
        return HostPolicy(api_hosts=frozenset(instances.allowed_hosts()))

    def parse_source_url(self, url: str):  # pragma: no cover - nicht anwendbar
        raise InvalidSourceData("not_supported")

    def login(self, client, identifier, password):  # pragma: no cover - nicht anwendbar
        raise InvalidSourceData("not_supported")

    def refresh(self, client, session):  # pragma: no cover - nicht anwendbar
        raise InvalidSourceData("not_supported")

    def list_sources(self, client, session):  # pragma: no cover - nicht anwendbar
        raise InvalidSourceData("not_supported")

    def fetch_snapshot(self, client, session, source_external_id):  # pragma: no cover - nicht anwendbar
        raise InvalidSourceData("not_supported")

    def parse_upload(self, documents, source_external_id):  # pragma: no cover - nicht anwendbar
        raise InvalidSourceData("not_supported")

    def fake_transport(self):  # pragma: no cover - nur Test-Stacks
        from app.services.connections.hitobito import fake

        return fake.transport()


class _PacedTransport:
    """Drosselt je hitobito-Host (Token-Bucket in Redis, geteilt von allen Vereinen)."""

    def __init__(self, inner: Transport, host: str, rate: tuple[float, int] | None) -> None:
        self._inner = inner
        self._pace = pacing.pacer("connections:hitobito", host, rate)

    def open(self, method, host, target, headers, body):
        self._pace()
        return self._inner.open(method, host, target, headers, body)


def client_for(host: str) -> SafeHttpClient:
    """HTTP-Client nur für genau diesen (erlaubten) Host."""
    from app.services.connections import providers

    if not instances.is_allowed(host):
        raise InvalidSourceData("instance_not_allowed")
    provider = providers.get("hitobito")
    inner: Transport = RealTransport()
    if providers.fake_mode() and provider is not None:
        inner = provider.fake_transport() or inner
    rate = provider.request_rate if provider is not None else None
    return SafeHttpClient(HostPolicy(api_hosts=frozenset({host})), transport=_PacedTransport(inner, host, rate))


def check_token(token: str) -> str:
    value = (token or "").strip()
    if not TOKEN_RE.match(value):
        raise InvalidSourceData("invalid_token")
    return value


# --- Anfragen -----------------------------------------------------------------------------------


def _url(host: str, path: str, params: dict[str, str]) -> str:
    if path not in ALLOWED_PATHS:
        raise ProviderError("bad_request", detail="path")
    return f"https://{host}{path}?{urlencode(params)}"


def _get(client: SafeHttpClient, host: str, url: str, path: str, token: str | None) -> dict:
    found_host, target = check_url(url, client.policy)
    if found_host != host or urlsplit(target).path != path:
        # links.next auf einen anderen Host oder Pfad: Token nie dorthin
        raise ProviderError("bad_response", detail="foreign_next")
    headers = {"Accept": "application/vnd.api+json"}
    if token:
        headers["X-Token"] = token
    response = client.request("GET", url, headers=headers, max_bytes=MAX_JSON_BYTES)
    if 300 <= response.status < 400:
        raise ProviderError("bad_response", status=response.status, detail="redirect")
    if token and response.status in (401, 403):
        raise TokenRejected(response.status, path)
    raise_for_status(response)
    return response.json()


def _pages(client: SafeHttpClient, host: str, path: str, params: dict[str, str], token: str | None) -> tuple[list[dict], list[dict]]:
    """Alle Seiten (``links.next``). Ein Fehler auf einer Seite bricht alles ab."""
    base = {**params, "page[size]": str(PAGE_SIZE)}
    url = _url(host, path, base)
    number = 1
    data: list[dict] = []
    included: list[dict] = []
    for _ in range(MAX_PAGES):
        body = _get(client, host, url, path, token)
        page = body.get("data")
        if not isinstance(page, list):
            raise ProviderError("bad_response", detail="data")
        data.extend(item for item in page if isinstance(item, dict))
        extra = body.get("included")
        if isinstance(extra, list):
            included.extend(item for item in extra if isinstance(item, dict))
        links = body.get("links") if isinstance(body.get("links"), dict) else {}
        following = links.get("next")
        if not following or not page:
            return data, included
        number = _next_page(host, path, following, number)
        url = _url(host, path, {**base, "page[number]": str(number)})
    raise InvalidSourceData("too_many_people")


def _next_page(host: str, path: str, following: Any, current: int) -> int:
    """Seitennummer aus ``links.next``. Akzeptiert absolute (``https``/``http``), schemalose
    (``host/api/…``, ``//host/api/…``) und relative Links (``/api/…``), aber nur für genau diesen
    Host und Pfad. Übernommen wird nur ``page[number]`` (muss steigen); Filter, Felder und
    ``include`` bleiben unsere eigenen, gesendet wird immer über https an den konfigurierten Host."""
    if not isinstance(following, str) or not following.strip() or len(following) > 4000:
        raise ProviderError("bad_response", detail="next")
    value = following.strip()
    if any(not 33 <= ord(char) <= 126 or char == "\\" for char in value):
        raise ProviderError("bad_response", detail="next")
    if not re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", value) and not value.startswith(("/", "?")):
        # Graphiti mit base_url ohne Schema: «db.jubla.ch/api/roles?…»
        value = f"//{value}"
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise ProviderError("bad_response", detail="next") from None
    if parts.scheme not in ("", "http", "https"):
        raise ProviderError("bad_response", detail="next")
    if parts.netloc:
        found = (parts.hostname or "").lower().rstrip(".")
        if parts.username or parts.password or port not in (None, 80, 443) or found != host:
            # Token nie an einen anderen Server (oder Port) weiterreichen
            raise ProviderError("bad_response", detail="foreign_next")
    target = parts.path or path
    if target != path or path not in ALLOWED_PATHS:
        raise ProviderError("bad_response", detail="foreign_next")
    found_number = parse_qs(parts.query).get("page[number]") or []
    if len(found_number) != 1 or not found_number[0].isdigit() or len(found_number[0]) > 6:
        raise ProviderError("bad_response", detail="next")
    following_number = int(found_number[0])
    if following_number <= current:
        # Seite zurück oder dieselbe: sonst Endlosschleife bis MAX_PAGES
        raise ProviderError("bad_response", detail="next")
    return following_number


def _attributes(item: dict) -> dict:
    value = item.get("attributes")
    return value if isinstance(value, dict) else {}


def _relation_id(item: dict, name: str) -> str | None:
    relationships = item.get("relationships")
    if not isinstance(relationships, dict):
        return None
    rel = relationships.get(name)
    data = rel.get("data") if isinstance(rel, dict) else None
    value = data.get("id") if isinstance(data, dict) else None
    return str(value) if value is not None else None


def _relation_ids(item: dict, name: str) -> list[str]:
    """IDs einer has_many-Beziehung (z. B. ``phone_numbers`` einer Person), in Reihenfolge."""
    relationships = item.get("relationships")
    if not isinstance(relationships, dict):
        return []
    rel = relationships.get(name)
    data = rel.get("data") if isinstance(rel, dict) else None
    if not isinstance(data, list):
        return []
    return [str(entry.get("id")) for entry in data if isinstance(entry, dict) and entry.get("id") is not None]


def _id(value: Any) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text if ID_RE.match(text) else None


def _date(value: Any) -> date | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _text(value: Any, limit: int = MAX_NAME) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(value.replace("\x00", "").split())
    return cleaned[:limit] or None


def _email(value: Any) -> str | None:
    text = _text(value, EMAIL_MAX)
    if not text:
        return None
    text = text.lower()
    return text if EMAIL_RE.match(text) else None


# --- Öffentliche Metadaten (ohne Token) ---------------------------------------------------------


def _cached(key: tuple[str, ...], loader):
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None and hit[0] > now:
            return hit[1]
    value = loader()
    with _cache_lock:
        if len(_cache) > 50:
            _cache.clear()
        _cache[key] = (now + CACHE_SECONDS, value)
    return value


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()


def role_types(client: SafeHttpClient, host: str) -> dict[str, RoleType]:
    """Rollentypen der Instanz (öffentlich, ohne Personendaten), 24 h zwischengespeichert."""

    def load() -> dict[str, RoleType]:
        data, _ = _pages(client, host, "/api/role_types", {}, None)
        result: dict[str, RoleType] = {}
        for item in data:
            attributes = _attributes(item)
            name = str(item.get("id") or attributes.get("name") or attributes.get("type") or "")
            if not TYPE_RE.match(name):
                continue
            kind = attributes.get("kind")
            result[name] = RoleType(
                type=name, label=_text(attributes.get("label"), 120) or name.rsplit("::", 1)[-1],
                kind=str(kind).lower()[:20] if isinstance(kind, str) and kind else None,
                group_type=instances.group_type_of(name),
            )
        return result

    return _cached((host, "role_types"), load)


# --- Mit Token ----------------------------------------------------------------------------------


def layers(client: SafeHttpClient, host: str, token: str) -> list[Layer]:
    """Ebenen, deren Rollen der Token sieht (ohne Personen: nur Gruppe und Typ der Rollen)."""
    data, included = _pages(client, host, "/api/roles", {
        "include": "layer_group", "fields[roles]": "group_id,type", "fields[groups]": "name,display_name,type",
    }, token)
    found: dict[str, Layer] = {}
    for item in included:
        if item.get("type") != "groups":
            continue
        group_id = _id(item.get("id"))
        attributes = _attributes(item)
        group_type = str(attributes.get("type") or "")
        if group_id and TYPE_RE.match(group_type):
            found[group_id] = Layer(
                id=group_id, name=_text(attributes.get("display_name"), 200) or _text(attributes.get("name"), 200) or group_id, type=group_type,
            )
    for item in data:
        layer_id = _id(_attributes(item).get("layer_group_id")) or _relation_id(item, "layer_group")
        if layer_id and layer_id in found:
            found[layer_id].role_count += 1
    return sorted(found.values(), key=lambda layer: (-layer.role_count, layer.name.lower()))


def groups(client: SafeHttpClient, host: str, token: str, layer_group_id: str) -> list[Group]:
    if not ID_RE.match(layer_group_id or ""):
        raise InvalidSourceData("invalid_layer")
    data, _ = _pages(client, host, "/api/groups", {
        "filter[layer_group_id][eq]": layer_group_id, "fields[groups]": "name,display_name,type,parent_id,layer_group_id",
    }, token)
    result: list[Group] = []
    for item in data:
        group_id = _id(item.get("id"))
        attributes = _attributes(item)
        group_type = str(attributes.get("type") or "")
        layer = _id(attributes.get("layer_group_id"))
        if not group_id or not TYPE_RE.match(group_type) or (layer is not None and layer != layer_group_id):
            continue
        result.append(Group(
            id=group_id, name=_text(attributes.get("name"), 200) or group_id, type=group_type,
            parent_id=_id(attributes.get("parent_id")), layer_group_id=layer,
        ))
        if len(result) > MAX_GROUPS:
            raise InvalidSourceData("too_many_groups")
    return result


def people(
    client: SafeHttpClient, host: str, token: str, *, group_ids: list[str], role_types: list[str],
    active_on: date | None = None, person_ids: list[str] | None = None, reference: date | None = None,
    person_fields: set[str] | None = None,
) -> PeopleSnapshot:
    """Gezählte Rollen in den gewählten Gruppen samt Person (nur Vorname, Nachname, E-Mail).

    Ohne ``active_on`` liefert hitobito nur heute aktive Rollen: ``RoleResource`` hat keinen eigenen
    ``base_scope``, es gilt der ``default_scope { active_scope }`` von ``Role`` (hitobito
    ``app/models/role.rb``: ``start_on <= heute OR NULL`` und ``end_on >= heute OR NULL``);
    ``filter[active][eq]`` ersetzt ihn durch ``with_inactive.active_scope(Datum)``
    (``app/resources/role_resource.rb``). ``active_on`` + ``person_ids`` ist die gezielte
    Nachfrage für das genaue Austrittsdatum (``end_on``, Plan 13.7 b).

    Fix 1.12.2: Wir verlassen uns nicht blind darauf, sondern zählen nur Rollen, die am Stichtag
    (``active_on``, sonst ``reference`` bzw. heute) aktiv sind - eine beendete oder künftige Rolle
    hielte eine ausgetretene Person sonst im Abruf."""
    groups_wanted = {group for group in group_ids if ID_RE.match(group)}
    types_wanted = {kind for kind in role_types if TYPE_RE.match(kind)}
    if not groups_wanted or not types_wanted:
        raise InvalidSourceData("nothing_selected")
    # Datenminimierung: Grundfelder plus die an der Verbindung eingeschalteten Kontaktfelder (P6).
    # Sparse Fieldsets fragen nur Eingeschaltetes ab; der Parser verwirft trotzdem jedes andere
    # Attribut. Telefon kommt über die has_many-Beziehung ``phone_numbers`` (nested include).
    # [Annahme 13.7 e: ``include=person.phone_numbers`` + ``fields[phone_numbers]=number,label``; vor
    # dem ersten echten Einsatz an einer Instanz bestätigen, bis dahin konservativ, Test über den Fake.]
    want = person_fields or set()
    people_fields = ["first_name", "last_name", "email"]
    includes = ["person"]
    if "nickname" in want:
        people_fields.append("nickname")
    if "address" in want:
        people_fields += ["street", "housenumber", "zip_code", "town", "country"]
    if "birthdate" in want:
        people_fields.append("birthday")
    params = {
        "filter[group_id][eq]": ",".join(sorted(groups_wanted)),
        "filter[type][eq]": ",".join(sorted(types_wanted)),
        "fields[roles]": "person_id,group_id,type,start_on,end_on,created_at",
        "fields[people]": ",".join(people_fields),
    }
    if "phone" in want:
        includes.append("person.phone_numbers")
        params["fields[phone_numbers]"] = "number,label"
    params["include"] = ",".join(includes)
    if active_on is not None:
        params["filter[active][eq]"] = active_on.isoformat()
    if person_ids is not None:
        wanted = [person for person in person_ids if ID_RE.match(person)]
        if not wanted:
            return PeopleSnapshot()
        params["filter[person_id][eq]"] = ",".join(wanted)
    data, included = _pages(client, host, "/api/roles", params, token)
    snapshot = PeopleSnapshot()
    on = active_on or reference or today()
    for item in data:
        attributes = _attributes(item)
        person_id = _id(attributes.get("person_id")) or _id(_relation_id(item, "person"))
        group_id = _id(attributes.get("group_id")) or _id(_relation_id(item, "group"))
        role_type = str(attributes.get("type") or "")
        # Allowlist auch hier: nie mehr zählen, als ausgewählt wurde (Server-Filter nicht blind vertrauen)
        if not person_id or group_id not in groups_wanted or role_type not in types_wanted:
            continue
        start_on, end_on = _date(attributes.get("start_on")), _date(attributes.get("end_on"))
        if (start_on is not None and start_on > on) or (end_on is not None and end_on < on):
            # am Stichtag nicht aktiv (künftig bzw. beendet): zählt nicht
            continue
        start = start_on or _date(attributes.get("created_at"))
        snapshot.roles.append(Membership(person_id, group_id, role_type, start, end_on))
    wanted_people = {role.person_id for role in snapshot.roles}
    if len(wanted_people) > MAX_PEOPLE:
        raise InvalidSourceData("too_many_people")
    # Telefonnummern vorab sammeln (nur wenn eingeschaltet); je ID (Nummer, Label).
    phone_by_id: dict[str, tuple[str | None, str | None]] = {}
    if "phone" in want:
        for item in included:
            if item.get("type") != "phone_numbers":
                continue
            number_id = str(item.get("id"))
            attributes = _attributes(item)
            phone_by_id[number_id] = (_text(attributes.get("number"), 60), _text(attributes.get("label"), 40))
    for item in included:
        if item.get("type") != "people":
            continue
        person_id = _id(item.get("id"))
        if person_id is None or person_id not in wanted_people:
            continue
        attributes = _attributes(item)
        # Grundfelder plus die eingeschalteten Kontaktfelder; jedes andere Attribut (Geschlecht,
        # J+S-Nummer …) wird hier verworfen, auch wenn die Instanz die Fieldsets ignoriert.
        record = PersonRecord(
            external_id=person_id, first_name=_text(attributes.get("first_name")), last_name=_text(attributes.get("last_name")),
            email=_email(attributes.get("email")),
        )
        if "nickname" in want:
            record.nickname = _text(attributes.get("nickname"))
        if "birthdate" in want:
            record.birthday = _text(attributes.get("birthday"), 40)
        if "address" in want:
            record.street = _text(attributes.get("street"))
            record.housenumber = _text(attributes.get("housenumber"), 40)
            record.zip_code = _text(attributes.get("zip_code"), 20)
            record.town = _text(attributes.get("town"))
            record.country = _text(attributes.get("country"), 60)
        if "phone" in want:
            record.phone_mobile, record.phone_other = _pick_phones(_relation_ids(item, "phone_numbers"), phone_by_id)
        snapshot.people[person_id] = record
    # Rollen ohne mitgelieferte Person zählen nicht (Person für den Token unsichtbar, z. B. minimiert)
    snapshot.roles = [role for role in snapshot.roles if role.person_id in snapshot.people]
    return snapshot


def _pick_phones(ids: list[str], phone_by_id: dict[str, tuple[str | None, str | None]]) -> tuple[str | None, str | None]:
    """Mobile-Nummer → ``phone_mobile``, die erste andere → ``phone_other`` (P6). Label «mobil*»
    (case-insensitive) gilt als Mobile; Reihenfolge wie geliefert."""
    mobile: str | None = None
    other: str | None = None
    for number_id in ids:
        number, label = phone_by_id.get(number_id, (None, None))
        if not number:
            continue
        if label and "mobil" in label.lower():
            mobile = mobile or number
        else:
            other = other or number
    return mobile, other


def today() -> date:
    from app.services.todo_fine_service import today as swiss_today

    return swiss_today()


def utcnow() -> datetime:
    from datetime import UTC

    return datetime.now(UTC)


def enabled() -> bool:
    return bool(settings.hitobito_enabled)
