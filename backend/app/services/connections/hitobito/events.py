"""Anlässe und Lager aus hitobito → hocX-Termine (hocX 1.12, Plan 2026-12-03).

Richtung: nur hitobito → hocX, nur lesend, je hitobito-Verbindung (Ebene) zuschaltbar.

Ablauf
1. Abruf der Anlässe der Ebene ab heute − ``WINDOW_PAST_DAYS`` (``events_api``) samt aktiven
   Teilnahmen mit Rollentypen.
2. Neue Anlässe landen als ``pending`` (Meldung in der Glocke, Kategorie «Anlässe aus hitobito»
   für die Verwaltung). Entscheid je Anlass: neu erstellen, mit bestehendem Termin verknüpfen
   (Vorschläge nach Datum/Titel, nie automatisch) oder ignorieren.
3. Zuordnung: Standardfelder (Titel, Daten/Zeiten, Ort, Beschreibung, abgesagt) je einzeln
   übernehmen oder nicht; Texte (Motto, Kosten) → Spezial-Text; Zeiten → Spezial-Zeit; Rollen
   (je Rollentyp oder Rollengruppe Leitung/Helfende/Teilnehmende/Weitere) → Personenfeld
   und/oder Zahl (``participant_count``, ``spezial_count1..3``).
4. **Personenlisten nur mit verknüpften Mitgliedern** (Mitglieder-Abgleich derselben Verbindung);
   alle anderen nur als Zahl. **Zahlen zählen alle** aktiven Teilnahmen der Rolle (auch Gäste und
   nicht verknüpfte), ohne Personendaten. Keine hitobito-Personen-IDs werden gespeichert.
5. Übernommene Felder sind in hocX gesperrt («Verwaltet über hitobito», ``locked_fields`` →
   ``EventService.update_event`` lehnt Änderungen ab). Verknüpfung aufheben → alles frei,
   Anlass gilt als erledigt (``unlinked``), «wieder verknüpfen» möglich.
6. Laufender Abgleich (Job ``hitobito_events_sync``, Takt der Verbindung): übernommene Felder
   nachführen, Personenlisten ersetzen. In hitobito abgesagt (``state=canceled``, nur Kurse liefern
   den Zustand) → «abgesagt» (wenn zugeordnet) bzw. Hinweis; gelöscht/unsichtbar → Hinweis
   ``remote_state=deleted``, **nie** löschen.
7. Vorlagen fürs Folgejahr (``hitobito_event_rule``): Schlüssel Art + Hauptgruppe + Titel ohne
   Zahlen; ein ähnlicher Anlass übernimmt die Zuordnung (Entscheid vorausgefüllt, Vorschlag zum
   Verknüpfen, falls der Termin schon erfasst ist). ``auto_apply``: neu erstellen ohne Rückfrage,
   wenn kein bestehender Termin in Frage kommt.

Termine schreibt nur ``EventService`` (``create_external_event``/``apply_external_values``, ohne
Commit, inkl. Absage-Folgen und Zyklen). Audit nur mit Zählern/IDs, nie mit Namen.
"""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.models.connection_entities import IntegrationConnection, IntegrationPersonLink
from app.models.entities import Event
from app.models.hitobito_event_entities import HitobitoEventLink, HitobitoEventRule, HitobitoEventSync
from app.services.audit_service import AuditService
from app.services.cloud_import.http import ProviderError
from app.services.connections import providers, secrets
from app.services.connections import sync as base_sync
from app.services.connections.hitobito import api, events_api
from app.services.connections.providers.base import InvalidSourceData

PROVIDER_KEY = "hitobito"
WINDOW_PAST_DAYS = 60
DUE_BATCH = 10
SUGGESTION_LIMIT = 5
SUGGESTION_DAYS = 3
# Verknüpfte/neue Anlässe ausserhalb des Zeitfensters höchstens so alt und so viele gezielt nachfragen
FOLLOW_DAYS = 180
MAX_FOLLOW = 200
PENDING_PAGE_MAX = 200

PEOPLE_TARGETS = ("leadership_ids", "participant_ids", "organizer_ids", "spezial1_ids", "spezial2_ids", "spezial3_ids")
COUNT_TARGETS = ("participant_count", "spezial_count1", "spezial_count2", "spezial_count3")
TEXT_SOURCES = ("motto", "cost")
TEXT_TARGETS = ("spezial_text1", "spezial_text2", "spezial_text3")
TIME_SOURCES = ("start_time", "end_time")
TIME_TARGETS = ("spezial_time1", "spezial_time2")
STANDARD_FIELDS: dict[str, tuple[str, ...]] = {
    "title": ("title",),
    "dates": ("event_date", "event_end_date", "start_time", "end_time"),
    "location": ("location",),
    "description": ("description",),
    "cancelled": ("is_cancelled",),
}
ROLE_KINDS = ("leader", "helper", "participant", "other")
# Rollentypen aus dem hitobito-Quellcode (app/models/event/role/*.rb, Wagons jubla/pbs): ``kind``
KNOWN_ROLE_KINDS: dict[str, str] = {
    "Event::Role::Leader": "leader",
    "Event::Role::AssistantLeader": "leader",
    "Event::Role::Cook": "helper",
    "Event::Role::Helper": "helper",
    "Event::Role::Treasurer": "helper",
    "Event::Role::Speaker": "helper",
    "Event::Role::Participant": "participant",
    "Event::Camp::Role::Coach": "other",
    "Event::Camp::Role::Leader": "leader",
    "Event::Camp::Role::AssistantLeader": "leader",
    "Event::Camp::Role::Helper": "helper",
    "Event::Camp::Role::Participant": "participant",
    "Event::Course::Role::Leader": "leader",
    "Event::Course::Role::ClassLeader": "leader",
    "Event::Course::Role::Helper": "helper",
    "Event::Course::Role::Advisor": "other",
}
DEFAULT_FIELD_MAP: dict[str, Any] = {
    "title": True, "dates": True, "location": True, "description": True, "cancelled": True,
    "texts": {}, "times": {}, "category_id": None, "tag": None,
}
DEFAULT_ROLE_MAP: dict[str, dict[str, str | None]] = {
    "kind:leader": {"people": "leadership_ids", "count": None},
    "kind:participant": {"people": "participant_ids", "count": "participant_count"},
}
# Feste Kategorien (event_categories.CATEGORY_IDS_BY_CODE), «Ferien & Feiertage» nie
ALLOWED_CATEGORY_IDS = frozenset({1, 2, 3, 4})
CAMP_CATEGORY_ID = 1
TAG_MAX = 100


def _now() -> datetime:
    return datetime.now(UTC)


# --- Rollen und Zuordnung -----------------------------------------------------------------------


def role_kind(role_type: str) -> str:
    known = KNOWN_ROLE_KINDS.get(role_type)
    if known:
        return known
    last = role_type.rsplit("::", 1)[-1].lower()
    if "participant" in last or "teilnehm" in last:
        return "participant"
    if "leader" in last or "leit" in last:
        return "leader"
    if any(word in last for word in ("helper", "cook", "treasurer", "speaker", "kitchen")):
        return "helper"
    return "other"


def role_key(role_type: str) -> str:
    """Übersetzungsschlüssel im Frontend (letzter Teil in snake_case, z. B. ``assistant_leader``)."""
    last = role_type.rsplit("::", 1)[-1]
    return re.sub(r"(?<!^)(?=[A-Z])", "_", last).lower()[:60]


class MappingError(ValueError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def clean_field_map(raw: dict | None) -> dict[str, Any]:
    raw = raw or {}
    result: dict[str, Any] = {key: bool(raw.get(key, DEFAULT_FIELD_MAP[key])) for key in STANDARD_FIELDS}
    texts: dict[str, str] = {}
    for source, target in (raw.get("texts") or {}).items():
        if target in (None, ""):
            continue
        if source not in TEXT_SOURCES or target not in TEXT_TARGETS or target in texts.values():
            raise MappingError("invalid_mapping")
        texts[source] = target
    times: dict[str, str] = {}
    for source, target in (raw.get("times") or {}).items():
        if target in (None, ""):
            continue
        if source not in TIME_SOURCES or target not in TIME_TARGETS or target in times.values():
            raise MappingError("invalid_mapping")
        times[source] = target
    category = raw.get("category_id")
    if category is not None and (not isinstance(category, int) or category not in ALLOWED_CATEGORY_IDS):
        raise MappingError("invalid_mapping")
    tag = raw.get("tag")
    tag = " ".join(str(tag).replace("\x00", "").split())[:TAG_MAX] or None if tag else None
    result.update({"texts": texts, "times": times, "category_id": category, "tag": tag})
    return result


def clean_role_map(raw: dict | None) -> dict[str, dict[str, str | None]]:
    result: dict[str, dict[str, str | None]] = {}
    for key, entry in (raw or {}).items():
        if not isinstance(key, str) or not isinstance(entry, dict) or len(key) > 120:
            raise MappingError("invalid_mapping")
        if key.startswith("kind:"):
            if key[5:] not in ROLE_KINDS:
                raise MappingError("invalid_mapping")
        elif not api.TYPE_RE.match(key):
            raise MappingError("invalid_mapping")
        people = entry.get("people") or None
        count = entry.get("count") or None
        if people is not None and people not in PEOPLE_TARGETS:
            raise MappingError("invalid_mapping")
        if count is not None and count not in COUNT_TARGETS:
            raise MappingError("invalid_mapping")
        if people or count:
            result[key] = {"people": people, "count": count}
        else:
            result[key] = {"people": None, "count": None}
        if len(result) > 60:
            raise MappingError("invalid_mapping")
    return result


def _entry_for(role_map: dict, role_type: str) -> dict | None:
    """Zuordnung eines Rollentyps: eigener Eintrag vor dem der Rollengruppe."""
    if role_type in role_map:
        return role_map[role_type]
    return role_map.get(f"kind:{role_kind(role_type)}")


def provides_state(snapshot: dict | None) -> bool:
    """Liefert hitobito für diesen Anlass einen Zustand (abgesagt ja/nein)? Nur Kurse haben ``state``
    in JSON:API; bei Lagern (Event::Camp) und einfachen Anlässen ist «abgesagt» in hocX frei setzbar
    und wird nie übernommen. Ältere Abzüge ohne ``has_state``: nach Art (Kurs ja, sonst nein)."""
    snap = snapshot or {}
    if "has_state" in snap:
        return bool(snap["has_state"])
    return "Course" in str(snap.get("type") or "")


def locked_fields(field_map: dict, role_map: dict, snapshot: dict | None = None) -> list[str]:
    """hocX-Felder mit Datenhoheit hitobito (in hocX gesperrt). «abgesagt» nur, wenn hitobito einen
    Zustand liefert (``provides_state``); ohne Abzug (Vorschau der Zuordnung) wie zugeordnet."""
    fields: list[str] = []
    for key, columns in STANDARD_FIELDS.items():
        if key == "cancelled" and snapshot is not None and not provides_state(snapshot):
            continue
        if field_map.get(key):
            fields.extend(columns)
    fields.extend((field_map.get("texts") or {}).values())
    fields.extend((field_map.get("times") or {}).values())
    for entry in role_map.values():
        for target in (entry.get("people"), entry.get("count")):
            if target:
                fields.append(target)
    return sorted(set(fields))


# --- Schlüssel fürs Folgejahr -------------------------------------------------------------------


def normalize_title(title: str) -> str:
    text = unicodedata.normalize("NFKD", title or "").encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[0-9]+", " ", text)
    text = re.sub(r"[^a-z]+", " ", text)
    return " ".join(text.split())[:200]


def match_key(snapshot: dict) -> str:
    groups = snapshot.get("group_ids") or []
    return f"{snapshot.get('type') or 'Event'}|{groups[0] if groups else ''}|{normalize_title(str(snapshot.get('title') or ''))}"[:300]


def _title_similarity(a: str, b: str) -> float:
    left, right = set(normalize_title(a).split()), set(normalize_title(b).split())
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


# --- Zahlen und Personen je Anlass --------------------------------------------------------------


@dataclass
class EventStats:
    roles: dict[str, dict[str, int]] = field(default_factory=dict)  # Typ → {total, linked}
    participations: int = 0
    guests: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "roles": {key: {**value, "kind": role_kind(key), "key": role_key(key)} for key, value in sorted(self.roles.items())},
            "participations": self.participations, "guests": self.guests,
        }


def stats_for(parts: list[events_api.Participation], linked_people: dict[str, int]) -> EventStats:
    stats = EventStats()
    for part in parts:
        stats.participations += 1
        if part.person_id is None:
            stats.guests += 1
        for role_type in part.role_types:
            entry = stats.roles.setdefault(role_type, {"total": 0, "linked": 0})
            entry["total"] += 1
            if part.person_id is not None and part.person_id in linked_people:
                entry["linked"] += 1
    return stats


def desired_values(
    record_snapshot: dict, parts: list[events_api.Participation], linked_people: dict[str, int], field_map: dict, role_map: dict,
) -> dict[str, Any]:
    """Werte, die hitobito für den Termin vorgibt (nur zugeordnete Felder)."""
    values: dict[str, Any] = {}
    snap = record_snapshot
    if field_map.get("title"):
        values["title"] = snap.get("title") or ""
    if field_map.get("dates"):
        values["event_date"] = date.fromisoformat(snap["starts_on"])
        values["event_end_date"] = date.fromisoformat(snap["ends_on"]) if snap.get("ends_on") else None
        values["start_time"] = time.fromisoformat(snap["start_time"]) if snap.get("start_time") else None
        values["end_time"] = time.fromisoformat(snap["end_time"]) if snap.get("end_time") else None
    if field_map.get("location"):
        values["location"] = snap.get("location")
    if field_map.get("description"):
        values["description"] = snap.get("description")
    if field_map.get("cancelled") and provides_state(snap):
        values["is_cancelled"] = bool(snap.get("cancelled"))
    for source, target in (field_map.get("texts") or {}).items():
        values[target] = snap.get(source)
    for source, target in (field_map.get("times") or {}).items():
        raw = snap.get(source)
        values[target] = time.fromisoformat(raw) if raw else None
    people: dict[str, list[int]] = {}
    counted: dict[str, int] = {}
    for target in {entry.get("people") for entry in role_map.values() if entry.get("people")}:
        people[target] = []
    for target in {entry.get("count") for entry in role_map.values() if entry.get("count")}:
        counted[target] = 0
    for part in parts:
        hit_counts: set[str] = set()
        for role_type in part.role_types:
            entry = _entry_for(role_map, role_type)
            if not entry:
                continue
            if entry.get("count"):
                hit_counts.add(entry["count"])
            target = entry.get("people")
            if target and part.person_id is not None and part.person_id in linked_people:
                user_id = linked_people[part.person_id]
                if user_id not in people[target]:
                    people[target].append(user_id)
        for target in hit_counts:
            counted[target] += 1
    for target, ids in people.items():
        values[target] = sorted(ids)
    values.update(counted)
    return values


def _hash(values: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode("utf-8")).hexdigest()


def unlinked_people(stats: dict, role_map: dict) -> int:
    """Teilnahmen in Rollen mit Personenfeld, die (noch) nicht mit hocX verknüpft sind."""
    missing = 0
    for role_type, entry in (stats.get("roles") or {}).items():
        mapped = _entry_for(role_map, role_type)
        if mapped and mapped.get("people"):
            missing += max(0, int(entry.get("total", 0)) - int(entry.get("linked", 0)))
    return missing


# --- Verbindung, Einstellungen ------------------------------------------------------------------


def get_sync(db: Session, connection: IntegrationConnection, *, create: bool = False) -> HitobitoEventSync | None:
    row = db.get(HitobitoEventSync, (connection.tenant_id, connection.id))
    if row is None and create:
        row = HitobitoEventSync(tenant_id=connection.tenant_id, connection_id=connection.id, enabled=False, failure_count=0)
        db.add(row)
        db.flush()
    return row


def set_enabled(db: Session, connection: IntegrationConnection, enabled: bool, *, actor=None) -> HitobitoEventSync:
    row = get_sync(db, connection, create=True)
    assert row is not None
    row.enabled = enabled
    row.next_sync_at = _now() if enabled else None
    row.updated_at = _now()
    if not enabled:
        row.last_error_code = None
    AuditService().log(
        db, action="integration.events_enabled" if enabled else "integration.events_disabled", actor=actor,
        tenant_id=connection.tenant_id, entity_type="integration_connection",
        details={"connection_id": str(connection.id), "provider": PROVIDER_KEY}, commit=False,
    )
    return row


def _linked_people(db: Session, connection: IntegrationConnection) -> dict[str, int]:
    """hitobito-Personen-ID → hocX-Person (nur verknüpfte Mitglieder derselben Verbindung)."""
    return {
        external_id: int(user_id) for external_id, user_id in db.execute(
            select(IntegrationPersonLink.external_id, IntegrationPersonLink.app_user_id).where(
                IntegrationPersonLink.tenant_id == connection.tenant_id, IntegrationPersonLink.connection_id == connection.id,
                IntegrationPersonLink.state == "linked", IntegrationPersonLink.app_user_id.is_not(None),
            )
        ).all()
    }


def _layer_groups(client, host: str, token: str, connection: IntegrationConnection) -> list[str]:
    layer = str((connection.config or {}).get("layer_group_id") or "")
    if not api.ID_RE.match(layer):
        raise InvalidSourceData("invalid_layer")
    found = [group.id for group in api.groups(client, host, token, layer)]
    return sorted(set(found) | {layer})


# --- Ein Lauf -----------------------------------------------------------------------------------


@dataclass
class EventsResult:
    new: int = 0
    updated: int = 0
    unchanged: int = 0
    created: int = 0
    cancelled: int = 0
    deleted: int = 0
    errors: int = 0
    touched_event_ids: list[int] = field(default_factory=list)
    new_link_ids: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, int]:
        return {
            "new": self.new, "updated": self.updated, "unchanged": self.unchanged, "created": self.created,
            "cancelled": self.cancelled, "deleted": self.deleted, "errors": self.errors,
        }


def _record_failure(db: Session, row: HitobitoEventSync, connection: IntegrationConnection, code: str) -> None:
    now = _now()
    row.failure_count = (row.failure_count or 0) + 1
    row.last_error_code = code[:60]
    row.last_attempt_at = row.updated_at = now
    if code in ("events_scope_missing", "participations_scope_missing", "token_rejected", "connection_inactive", "token_missing"):
        # Ohne passenden Bereich hilft Wiederholen nicht: erst nach «Jetzt abrufen»/neuem Token
        row.next_sync_at = now + timedelta(minutes=connection.sync_interval_minutes)
        return
    minutes = base_sync.BACKOFF_MINUTES[min(row.failure_count, len(base_sync.BACKOFF_MINUTES)) - 1]
    row.next_sync_at = now + timedelta(minutes=minutes)


def _token(connection: IntegrationConnection) -> str:
    stored = secrets.decrypt(connection.secret_encrypted) if connection.secret_encrypted is not None else None
    token = (stored or {}).get("token")
    if not token:
        raise base_sync.SyncFailure("token_missing", 409)
    return token


def run(db: Session, connection: IntegrationConnection, *, actor=None, today: date | None = None) -> EventsResult:
    """Ein Abruf der Anlässe (ohne Commit). Fehler als ``SyncFailure`` mit gesetztem Fehlerstand."""
    from app.services.connections.hitobito import instances

    row = get_sync(db, connection, create=True)
    assert row is not None
    day = today or api.today()
    if connection.status != "active" or not instances.is_allowed(connection.instance_host) or not api.enabled():
        # Fehlerstand setzen, sonst bliebe die Zeile fällig und blockierte den Job für alle Mandanten
        _record_failure(db, row, connection, "connection_inactive")
        raise base_sync.SyncFailure("connection_inactive", 409)
    try:
        token = _token(connection)
    except (secrets.SecretDecryptError, base_sync.SyncFailure):
        _record_failure(db, row, connection, "token_missing")
        raise base_sync.SyncFailure("token_missing", 409) from None
    row.last_attempt_at = _now()
    host = connection.instance_host
    try:
        client = api.client_for(host)
        group_ids = _layer_groups(client, host, token, connection)
        records = {record.external_id: record for record in events_api.events(
            client, host, token, group_ids=group_ids, after_or_on=day - timedelta(days=WINDOW_PAST_DAYS),
        )}
        links = {
            link.external_id: link for link in db.scalars(
                select(HitobitoEventLink).where(
                    HitobitoEventLink.tenant_id == connection.tenant_id, HitobitoEventLink.connection_id == connection.id,
                ).with_for_update()
            )
        }
        # Gezielt nachfragen nur für jüngere Anlässe (Rate-Budget der Instanz teilen sich alle Mandanten)
        recent = day - timedelta(days=FOLLOW_DAYS)
        outside = [
            external_id for external_id, link in sorted(links.items(), key=lambda item: item[1].starts_on or day, reverse=True)
            if external_id not in records and link.state in ("linked", "pending") and (link.starts_on is None or link.starts_on >= recent)
        ][:MAX_FOLLOW]
        extra = events_api.events_by_id(client, host, token, outside) if outside else {}
        records.update(extra)
        wanted = [external_id for external_id in records if external_id not in links or links[external_id].state in ("pending", "linked")]
        parts = events_api.participations(client, host, token, wanted) if wanted else []
    except events_api.ScopeMissing as exc:
        code = "events_scope_missing" if exc.scope == "events" else "participations_scope_missing"
        _record_failure(db, row, connection, code)
        raise base_sync.SyncFailure(code, 409) from None
    except api.TokenRejected:
        _record_failure(db, row, connection, "token_rejected")
        raise base_sync.SyncFailure("token_rejected", 409) from None
    except ProviderError as exc:
        code = base_sync._provider_code(exc)
        _record_failure(db, row, connection, code)
        raise base_sync.SyncFailure(code, 502) from exc
    except InvalidSourceData as exc:
        _record_failure(db, row, connection, exc.code)
        raise base_sync.SyncFailure(exc.code, 422) from None
    result = apply_records(db, connection, records, parts, links=links, today=day, asked=set(outside))
    now = _now()
    row.last_success_at = row.updated_at = now
    row.last_error_code = None
    row.failure_count = 0
    row.next_sync_at = now + timedelta(minutes=connection.sync_interval_minutes) if row.enabled else None
    AuditService().log(
        db, action="integration.events_sync", actor=actor, tenant_id=connection.tenant_id, entity_type="integration_connection",
        details={"connection_id": str(connection.id), "provider": PROVIDER_KEY, **result.as_dict()}, commit=False,
    )
    if result.new_link_ids:
        notify_new(db, connection, result.new_link_ids)
    return result


def apply_records(
    db: Session, connection: IntegrationConnection, records: dict[str, events_api.EventRecord], parts: list[events_api.Participation],
    *, links: dict[str, HitobitoEventLink], today: date, asked: set[str] | None = None,
) -> EventsResult:
    """``asked``: Anlässe ausserhalb des Zeitfensters, nach denen gezielt gefragt wurde - nur
    diese gelten als gelöscht, wenn sie fehlen."""
    result = EventsResult()
    linked_people = _linked_people(db, connection)
    by_event: dict[str, list[events_api.Participation]] = {}
    for part in parts:
        by_event.setdefault(part.event_id, []).append(part)
    now = _now()
    for external_id, link in links.items():
        if external_id in records:
            continue
        # Nur Anlässe, nach denen gezielt gefragt wurde (verknüpft/neu): ein aufgehobener Anlass, der
        # nur aus dem Zeitfenster fällt, ist nicht gelöscht
        if link.state in ("linked", "pending") and link.remote_state != "deleted" and (asked is None or external_id in asked):
            # In hitobito gelöscht oder für den Token nicht mehr sichtbar: nie löschen, nur Hinweis
            link.remote_state = "deleted"
            link.updated_at = now
            result.deleted += 1
    for external_id, record in records.items():
        snapshot = record.as_snapshot()
        stats = stats_for(by_event.get(external_id, []), linked_people).as_dict()
        link = links.get(external_id)
        if link is None and (record.ends_on or record.starts_on) < today:
            continue  # Vergangene Anlässe nicht als «neu» melden (Fenster dient nur dem Nachführen)
        if link is None:
            link = HitobitoEventLink(
                tenant_id=connection.tenant_id, connection_id=connection.id, external_id=external_id, state="pending",
                remote_state="cancelled" if record.cancelled else "active", snapshot={**snapshot, "stats": stats},
                field_map={}, role_map={}, starts_on=record.starts_on, missing_runs=0,
            )
            db.add(link)
            db.flush()
            links[external_id] = link
            result.new += 1
            rule = _rule_for(db, connection, snapshot)
            if rule is not None:
                link.rule_id = rule.id
                if rule.auto_apply and not suggestions(db, connection.tenant_id, link, limit=1):
                    try:
                        # Savepoint: ein Fehler (z. B. ungültige alte Regel) lässt den Anlass als «neu» stehen
                        from app.services.connections.hitobito.people import savepoint

                        with savepoint(db):
                            decide(db, connection, link, action="create", field_map=rule.field_map, role_map=rule.role_map, user=None,
                                   save_rule=False, parts=by_event.get(external_id, []), linked_people=linked_people)
                        result.created += 1
                        if link.event_id:
                            result.touched_event_ids.append(link.event_id)
                        continue
                    except (MappingError, ValueError, base_sync.SyncFailure):
                        db.refresh(link)
                        result.errors += 1
            result.new_link_ids.append(str(link.id))
            continue
        was_cancelled = link.remote_state == "cancelled"
        link.remote_state = "cancelled" if record.cancelled else "active"
        if record.cancelled and not was_cancelled:
            result.cancelled += 1
        if link.state in ("ignored", "unlinked") or (link.state == "linked" and not (link.field_map or {}).get("description")):
            # Datenminimierung: Beschreibung (Freitext) nur, solange sie gebraucht wird
            snapshot["description"] = None
        link.snapshot = {**snapshot, "stats": stats, **({"applied": link.snapshot.get("applied")} if link.snapshot.get("applied") else {})}
        link.starts_on = record.starts_on
        link.missing_runs = 0
        link.last_synced_at = now
        if link.state != "linked" or link.event_id is None:
            continue
        changed = _apply_to_event(db, connection, link, by_event.get(external_id, []), linked_people)
        if changed:
            result.updated += 1
            result.touched_event_ids.append(link.event_id)
        else:
            result.unchanged += 1
    db.flush()
    return result


def _apply_to_event(
    db: Session, connection: IntegrationConnection, link: HitobitoEventLink, parts: list[events_api.Participation],
    linked_people: dict[str, int],
) -> bool:
    from app.services.event_service import EventService

    values = desired_values(link.snapshot, parts, linked_people, link.field_map or {}, link.role_map or {})
    digest = _hash(values)
    event = db.scalar(
        select(Event).where(Event.id == link.event_id, Event.tenant_id == connection.tenant_id)
        .with_for_update().execution_options(populate_existing=True)
    )
    if event is None:
        return False
    applied = {key: value for key, value in values.items() if key in COUNT_TARGETS}
    link.snapshot = {**link.snapshot, "applied": applied}
    if link.content_hash == digest and all(_same(getattr(event, key), value) for key, value in values.items()):
        return False
    EventService().apply_external_values(db, event, values)
    link.content_hash = digest
    link.last_synced_at = _now()
    return True


def _same(current: Any, value: Any) -> bool:
    if isinstance(value, list):
        return sorted(current or []) == sorted(value)
    if value is None and current in (None, ""):
        return True
    return current == value


# --- Vorschläge, Regeln -------------------------------------------------------------------------


def suggestions(db: Session, tenant_id: int, link: HitobitoEventLink, *, limit: int = SUGGESTION_LIMIT) -> list[dict[str, Any]]:
    """Bestehende Termine, die zum Anlass passen könnten (Datum ±3 Tage bzw. Überschneidung, Titel).
    Nur Termine ohne aktive Verknüpfung. Nie automatisch verknüpfen."""
    snap = link.snapshot or {}
    try:
        start = date.fromisoformat(snap["starts_on"])
    except (KeyError, TypeError, ValueError):
        return []
    end = date.fromisoformat(snap["ends_on"]) if snap.get("ends_on") else start
    taken = select(HitobitoEventLink.event_id).where(
        HitobitoEventLink.tenant_id == tenant_id, HitobitoEventLink.event_id.is_not(None), HitobitoEventLink.state == "linked",
    )
    rows = db.scalars(
        select(Event).where(
            Event.tenant_id == tenant_id, Event.event_category_id != 5, Event.is_session_marker.is_(False), Event.id.not_in(taken),
            Event.event_date <= end + timedelta(days=SUGGESTION_DAYS),
            func.coalesce(Event.event_end_date, Event.event_date) >= start - timedelta(days=SUGGESTION_DAYS),
        ).order_by(Event.event_date).limit(50)
    ).all()
    scored = []
    for event in rows:
        similarity = _title_similarity(event.title, str(snap.get("title") or ""))
        same_day = event.event_date == start
        score = similarity + (0.5 if same_day else 0.0)
        scored.append((score, event, similarity, same_day))
    scored.sort(key=lambda item: (-item[0], item[1].event_date))
    return [
        {
            "id": str(event.public_id), "title": event.title, "event_date": event.event_date.isoformat(),
            "event_end_date": event.event_end_date.isoformat() if event.event_end_date else None,
            "score": round(score, 2), "same_day": same_day, "similar_title": similarity >= 0.5,
        }
        for score, event, similarity, same_day in scored[:limit]
    ]


def _rule_for(db: Session, connection: IntegrationConnection, snapshot: dict) -> HitobitoEventRule | None:
    return db.scalar(select(HitobitoEventRule).where(
        HitobitoEventRule.tenant_id == connection.tenant_id, HitobitoEventRule.connection_id == connection.id,
        HitobitoEventRule.match_key == match_key(snapshot),
    ))


def _save_rule(db: Session, connection: IntegrationConnection, link: HitobitoEventLink, *, user, auto_apply: bool | None) -> HitobitoEventRule:
    key = match_key(link.snapshot or {})
    rule = db.scalar(select(HitobitoEventRule).where(
        HitobitoEventRule.tenant_id == connection.tenant_id, HitobitoEventRule.connection_id == connection.id,
        HitobitoEventRule.match_key == key,
    ).with_for_update())
    if rule is None:
        rule = HitobitoEventRule(tenant_id=connection.tenant_id, connection_id=connection.id, match_key=key, auto_apply=False)
        db.add(rule)
    rule.label = str((link.snapshot or {}).get("title") or "")[:200]
    rule.field_map = dict(link.field_map or {})
    rule.role_map = dict(link.role_map or {})
    if auto_apply is not None:
        rule.auto_apply = bool(auto_apply)
    rule.last_event_id = link.event_id
    rule.created_by = getattr(user, "user_id", None) if user is not None else rule.created_by
    rule.updated_at = _now()
    db.flush()
    link.rule_id = rule.id
    return rule


def default_maps(db: Session, connection: IntegrationConnection, link: HitobitoEventLink) -> tuple[dict, dict, bool]:
    """Voreinstellung für den Entscheid: Regel des Vorjahrs oder Standard. Liefert (field_map,
    role_map, aus_regel)."""
    rule = db.get(HitobitoEventRule, link.rule_id) if link.rule_id else _rule_for(db, connection, link.snapshot or {})
    if rule is not None and rule.tenant_id == connection.tenant_id:
        return clean_field_map(rule.field_map), clean_role_map(rule.role_map), True
    field_map = dict(DEFAULT_FIELD_MAP)
    if (link.snapshot or {}).get("type") == "Event::Camp":
        field_map["category_id"] = CAMP_CATEGORY_ID
    return clean_field_map(field_map), clean_role_map(DEFAULT_ROLE_MAP), False


# --- Entscheide ---------------------------------------------------------------------------------


def _fetch_parts(connection: IntegrationConnection, external_id: str) -> list[events_api.Participation]:
    token = _token(connection)
    host = connection.instance_host
    try:
        return events_api.participations(api.client_for(host), host, token, [external_id])
    except events_api.ScopeMissing:
        raise base_sync.SyncFailure("participations_scope_missing", 409) from None
    except api.TokenRejected:
        raise base_sync.SyncFailure("token_rejected", 409) from None
    except ProviderError as exc:
        raise base_sync.SyncFailure(base_sync._provider_code(exc), 502) from exc


def decide(
    db: Session, connection: IntegrationConnection, link: HitobitoEventLink, *, action: str, user,
    field_map: dict | None = None, role_map: dict | None = None, event_id: int | None = None, save_rule: bool = True,
    auto_apply: bool | None = None, parts: list[events_api.Participation] | None = None, linked_people: dict[str, int] | None = None,
) -> str:
    """Entscheid zu einem Anlass (ohne Commit): ``create``, ``link`` (mit ``event_id``), ``ignore``,
    ``remap`` (Zuordnung eines verknüpften Anlasses ändern). Liefert den Ergebniscode."""
    from app.services.event_service import EventService

    now = _now()
    if action == "ignore":
        if link.state == "linked":
            raise base_sync.SyncFailure("invalid_action", 400)
        link.state, link.decided_at = "ignored", now
        link.decided_by = getattr(user, "user_id", None)
        link.snapshot = {**(link.snapshot or {}), "description": None}
        db.flush()
        return "ignored"
    if action not in ("create", "link", "remap"):
        raise base_sync.SyncFailure("invalid_action", 400)
    if action in ("create", "link") and link.state not in ("pending", "ignored", "unlinked"):
        raise base_sync.SyncFailure("invalid_action", 400)
    if action == "remap" and link.state != "linked":
        raise base_sync.SyncFailure("invalid_action", 400)
    if link.remote_state == "deleted" and action != "remap":
        raise base_sync.SyncFailure("event_deleted", 409)
    if (field_map is None or role_map is None) and link.state != "linked":
        # Ohne Angabe: Voreinstellung (Vorlage des Vorjahrs bzw. Standard)
        default_fields, default_roles, _ = default_maps(db, connection, link)
        field_map = default_fields if field_map is None else field_map
        role_map = default_roles if role_map is None else role_map
    clean_fields = clean_field_map(field_map if field_map is not None else link.field_map)
    clean_roles = clean_role_map(role_map if role_map is not None else link.role_map)
    if parts is None:
        parts = _fetch_parts(connection, link.external_id)
    if linked_people is None:
        linked_people = _linked_people(db, connection)
    link.field_map, link.role_map = clean_fields, clean_roles
    service = EventService()
    if action == "create":
        values = desired_values(link.snapshot, parts, linked_people, clean_fields, clean_roles)
        snap = link.snapshot or {}
        base = {
            "title": snap.get("title") or "", "event_date": date.fromisoformat(snap["starts_on"]),
            "event_end_date": date.fromisoformat(snap["ends_on"]) if snap.get("ends_on") else None,
        }
        event = service.create_external_event(
            db, tenant_id=connection.tenant_id, values={**base, **values}, category_id=clean_fields.get("category_id"),
            tag=clean_fields.get("tag"),
        )
        link.event_id = event.id
    elif action == "link":
        if event_id is None:
            raise base_sync.SyncFailure("event_required", 400)
        event = db.scalar(select(Event).where(Event.id == event_id, Event.tenant_id == connection.tenant_id))
        if event is None:
            raise base_sync.SyncFailure("not_found", 404)
        if not linkable(db, event):
            raise base_sync.SyncFailure("event_not_linkable", 409)
        other = db.scalar(select(HitobitoEventLink).where(
            HitobitoEventLink.tenant_id == connection.tenant_id, HitobitoEventLink.event_id == event_id, HitobitoEventLink.id != link.id,
        ).with_for_update())
        if other is not None:
            if other.state == "linked":
                raise base_sync.SyncFailure("already_linked", 409)
            other.event_id = None
            other.state = "ignored"
            db.flush()
        # Kategorie/Tag gelten nur beim Neu-Erstellen; ein bestehender Termin behält seine
        link.event_id = event.id
    link.state = "linked"
    link.decided_at = now
    link.decided_by = getattr(user, "user_id", None)
    link.content_hash = None
    db.flush()
    _apply_to_event(db, connection, link, parts, linked_people)
    if save_rule:
        _save_rule(db, connection, link, user=user, auto_apply=auto_apply)
    AuditService().log(
        db, action="integration.event_decided", actor=user, tenant_id=connection.tenant_id, entity_type="event", entity_id=link.event_id,
        details={"connection_id": str(connection.id), "provider": PROVIDER_KEY, "action": action, "link_id": str(link.id),
                 "fields": len(locked_fields(clean_fields, clean_roles))},
        commit=False,
    )
    return {"create": "created", "link": "linked", "remap": "remapped"}[action]


def linkable(db: Session, event: Event) -> bool:
    """Ferien/Feiertage, Sitzungstermine (Protokoll schreibt sie direkt) und Termine einer anderen
    Quelle (OpenHolidays) lassen sich nicht mit einem hitobito-Anlass verknüpfen."""
    from app.models.connection_entities import IntegrationEventLink

    if event.event_category_id == 5 or event.is_session_marker:
        return False
    return db.scalar(select(IntegrationEventLink.event_id).where(
        IntegrationEventLink.tenant_id == event.tenant_id, IntegrationEventLink.event_id == event.id,
    ).limit(1)) is None


def unlink(db: Session, connection: IntegrationConnection, link: HitobitoEventLink, *, user) -> None:
    """Verknüpfung aufheben: Termin bleibt mit den letzten Werten, alles in hocX wieder frei."""
    if link.state != "linked":
        raise base_sync.SyncFailure("invalid_action", 400)
    link.state = "unlinked"
    link.decided_at, link.decided_by = _now(), getattr(user, "user_id", None)
    db.flush()
    AuditService().log(
        db, action="integration.event_unlinked", actor=user, tenant_id=connection.tenant_id, entity_type="event", entity_id=link.event_id,
        details={"connection_id": str(connection.id), "provider": PROVIDER_KEY, "link_id": str(link.id)}, commit=False,
    )


def relink(db: Session, connection: IntegrationConnection, link: HitobitoEventLink, *, user) -> str:
    """Wieder verknüpfen (gleiche Zuordnung wie vorher): hitobito übernimmt die Felder wieder."""
    if link.state != "unlinked" or link.event_id is None:
        raise base_sync.SyncFailure("invalid_action", 400)
    return decide(db, connection, link, action="link", user=user, event_id=link.event_id, save_rule=False)


def reopen(db: Session, connection: IntegrationConnection, link: HitobitoEventLink) -> None:
    """Ignorierten Anlass wieder aufnehmen (→ neu, wartet auf Entscheid)."""
    if link.state != "ignored":
        raise base_sync.SyncFailure("invalid_action", 400)
    link.state = "pending"
    link.event_id = None
    db.flush()


# --- Sperre (EventService.update_event) ---------------------------------------------------------


def locked_for_event(db: Session, event_id: int, tenant_id: int) -> list[str]:
    link = db.scalar(select(HitobitoEventLink).where(
        HitobitoEventLink.tenant_id == tenant_id, HitobitoEventLink.event_id == event_id, HitobitoEventLink.state == "linked",
    ))
    if link is None:
        return []
    return locked_fields(link.field_map or {}, link.role_map or {}, link.snapshot or {})


# --- Lesen --------------------------------------------------------------------------------------


def get_link(db: Session, connection: IntegrationConnection, link_id: uuid.UUID, *, lock: bool = False) -> HitobitoEventLink | None:
    query = select(HitobitoEventLink).where(
        HitobitoEventLink.id == link_id, HitobitoEventLink.tenant_id == connection.tenant_id,
        HitobitoEventLink.connection_id == connection.id,
    )
    if lock:
        query = query.with_for_update()
    return db.scalar(query)


def link_for_event(db: Session, tenant_id: int, event_id: int, *, lock: bool = False) -> HitobitoEventLink | None:
    query = select(HitobitoEventLink).where(
        HitobitoEventLink.tenant_id == tenant_id, HitobitoEventLink.event_id == event_id,
        HitobitoEventLink.state.in_(("linked", "unlinked")),
    )
    if lock:
        query = query.with_for_update()
    return db.scalar(query)


def counts(db: Session, connection: IntegrationConnection) -> dict[str, int]:
    rows = dict(db.execute(
        select(HitobitoEventLink.state, func.count()).where(
            HitobitoEventLink.tenant_id == connection.tenant_id, HitobitoEventLink.connection_id == connection.id,
        ).group_by(HitobitoEventLink.state)
    ).all())
    deleted = db.scalar(select(func.count()).select_from(HitobitoEventLink).where(
        HitobitoEventLink.tenant_id == connection.tenant_id, HitobitoEventLink.connection_id == connection.id,
        HitobitoEventLink.state == "linked", HitobitoEventLink.remote_state == "deleted",
    )) or 0
    return {key: int(rows.get(key, 0)) for key in ("pending", "linked", "ignored", "unlinked")} | {"deleted": int(deleted)}


def list_links(db: Session, connection: IntegrationConnection, *, state: str) -> list[HitobitoEventLink]:
    return list(db.scalars(
        select(HitobitoEventLink).where(
            HitobitoEventLink.tenant_id == connection.tenant_id, HitobitoEventLink.connection_id == connection.id,
            HitobitoEventLink.state == state,
        ).order_by(HitobitoEventLink.starts_on.asc().nulls_last(), HitobitoEventLink.external_id).limit(PENDING_PAGE_MAX)
    ))


def source_info(db: Session, tenant_id: int, event_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Herkunft hitobito für ``EventRead.integration_source`` (eine Abfrage)."""
    if not event_ids:
        return {}
    rows = db.execute(
        select(HitobitoEventLink, IntegrationConnection.display_name)
        .join(IntegrationConnection, and_(
            IntegrationConnection.id == HitobitoEventLink.connection_id, IntegrationConnection.tenant_id == HitobitoEventLink.tenant_id,
        ))
        .where(HitobitoEventLink.tenant_id == tenant_id, HitobitoEventLink.event_id.in_(event_ids),
               HitobitoEventLink.state.in_(("linked", "unlinked")))
    ).all()
    result: dict[int, dict[str, Any]] = {}
    for link, name in rows:
        linked = link.state == "linked"
        stats = (link.snapshot or {}).get("stats") or {}
        result[int(link.event_id)] = {
            "provider": PROVIDER_KEY, "managed": linked,
            "locked_fields": locked_fields(link.field_map or {}, link.role_map or {}, link.snapshot or {}) if linked else [],
            "link_id": link.id, "link_state": link.state, "remote_state": link.remote_state, "connection_name": name,
            "counts": {key: int(value) for key, value in ((link.snapshot or {}).get("applied") or {}).items() if isinstance(value, int)},
            "unlinked_people": unlinked_people(stats, link.role_map or {}) if linked else 0,
        }
    return result


# --- Meldung (Glocke) ---------------------------------------------------------------------------


def managers(db: Session, tenant_id: int) -> list[int]:
    """Aktive Konten mit «Externe Quellen verwalten» und «Personen verwalten» im Mandanten."""
    from app.core.permissions import effective_permissions
    from app.models import Participant, TenantRole, TenantRolePermission, UserRole

    rows = db.execute(
        select(UserRole.user_id, TenantRole.system_key, TenantRolePermission.permission_key)
        .join(TenantRole, (TenantRole.id == UserRole.role_id) & (TenantRole.tenant_id == UserRole.tenant_id))
        .join(Participant, (Participant.id == UserRole.user_id) & (Participant.tenant_id == UserRole.tenant_id))
        .outerjoin(TenantRolePermission, TenantRolePermission.role_id == TenantRole.id)
        .where(UserRole.tenant_id == tenant_id, Participant.is_active.is_(True))
    ).all()
    keys: dict[int, list[str]] = {}
    systems: dict[int, list[str | None]] = {}
    for user_id, system_key, permission_key in rows:
        keys.setdefault(user_id, [])
        systems.setdefault(user_id, []).append(system_key)
        if permission_key is not None:
            keys[user_id].append(permission_key)
    result = []
    for user_id, permission_keys in sorted(keys.items()):
        effective = effective_permissions(permission_keys, systems[user_id])
        if P.INTEGRATIONS_MANAGE in effective and P.PARTICIPANTS_MANAGE in effective:
            result.append(int(user_id))
    return result


def notify_new(db: Session, connection: IntegrationConnection, link_ids: list[str]) -> int:
    from app.notifications import publish

    recipients = managers(db, connection.tenant_id)
    if not recipients:
        return 0
    digest = hashlib.sha256(",".join(sorted(link_ids)).encode()).hexdigest()[:24]
    return publish(
        db, kind="hitobito.events_new", tenant_id=connection.tenant_id, recipient_ids=recipients,
        payload={"connection_id": str(connection.id), "count": len(link_ids)}, dedupe=f"{connection.id}:{digest}",
    )


# --- Hintergrund --------------------------------------------------------------------------------


def process_due(db: Session) -> dict[str, int]:
    """Job ``hitobito_events_sync``: fällige Verbindungen mit eingeschalteten Anlässen abrufen.
    Jede in eigener Transaktion, gesperrt mit SKIP LOCKED."""
    from app.core.error_log import record_system_error
    from app.core.tenant_scope import tenant_scope
    from app.services.connections.hitobito import people as hitobito_people
    from app.services.setup import service as setup_service

    stats = {"synced": 0, "failed": 0, "skipped": 0}
    if not providers.is_enabled(PROVIDER_KEY) or not secrets.is_configured():
        return stats
    for _ in range(DUE_BATCH):
        row = db.scalar(
            select(HitobitoEventSync).where(
                HitobitoEventSync.enabled.is_(True), HitobitoEventSync.next_sync_at.is_not(None), HitobitoEventSync.next_sync_at <= _now(),
            ).order_by(HitobitoEventSync.next_sync_at).with_for_update(skip_locked=True).limit(1)
        )
        if row is None:
            break
        tenant_id, connection_id = row.tenant_id, row.connection_id
        try:
            with tenant_scope(db, tenant_id):
                connection = db.scalar(select(IntegrationConnection).where(
                    IntegrationConnection.id == connection_id, IntegrationConnection.tenant_id == tenant_id,
                ).with_for_update(skip_locked=True))
                if connection is None:
                    row.next_sync_at = _now() + timedelta(hours=1)
                    db.commit()
                    stats["skipped"] += 1
                    continue
                if (
                    connection.status != "active" or setup_service.dpa_block_active(db, tenant_id)
                    or not hitobito_people.creator_may_manage(db, connection)
                ):
                    # Pausierte Verbindung bzw. ohne AVV/Recht: später erneut (der Personen-Abgleich pausiert selbst)
                    row.next_sync_at = _now() + timedelta(hours=1)
                    db.commit()
                    stats["skipped"] += 1
                    continue
                result = run(db, connection)
                db.commit()
                stats["synced"] += 1
            resync_events(db, result.touched_event_ids)
        except base_sync.SyncFailure:
            db.commit()  # Fehlerstand/Backoff sind gesetzt
            stats["failed"] += 1
        except Exception as exc:  # noqa: BLE001 - unerwartet: protokollieren, Verbindung zurückstellen
            db.rollback()
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            fresh = db.get(HitobitoEventSync, (tenant_id, connection_id))
            if fresh is not None:
                fresh.failure_count = (fresh.failure_count or 0) + 1
                fresh.last_error_code = "internal"
                fresh.next_sync_at = _now() + timedelta(hours=1)
                db.commit()
            stats["failed"] += 1
    return stats


def resync_events(db: Session, event_ids: list[int]) -> None:
    """Nach dem Commit: Fotos und Abgabe-Pendenzen der geänderten Termine nachführen (wie die
    Termin-Route; beide committen selbst). Fehler landen im Fehlerprotokoll, der Abgleich gilt."""
    from app.core.error_log import record_system_error
    from app.services.photo_event_link_service import sync_photos_for_event
    from app.services.submission_service import SubmissionService

    for event_id in dict.fromkeys(event_ids):
        event = db.get(Event, event_id)
        if event is None:
            continue
        try:
            SubmissionService().sync_todos_for_event(db, event)
            sync_photos_for_event(db, event)
        except Exception as exc:  # noqa: BLE001 - Nacharbeit, der Abgleich selbst ist gespeichert
            db.rollback()
            record_system_error(db, exc=exc, tenant_id=event.tenant_id)


def delete_for_connection(db: Session, connection: IntegrationConnection) -> int:
    """Beim Trennen der Verbindung verschwinden Links/Regeln per Kaskade; die Termine bleiben."""
    return int(db.scalar(select(func.count()).select_from(HitobitoEventLink).where(
        HitobitoEventLink.tenant_id == connection.tenant_id, HitobitoEventLink.connection_id == connection.id,
        HitobitoEventLink.state == "linked",
    )) or 0)

