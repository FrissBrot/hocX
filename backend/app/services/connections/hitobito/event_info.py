"""Leichte Hilfen zu Anlässen aus hitobito ohne Abhängigkeit vom Abgleich (hocX 1.12).

``event_sources.prime`` (über ``models.entities.Event.integration_source``) braucht nur die Herkunft
eines Termins und die gesperrten Felder. Dieses Modul importiert deshalb nur Modelle: sonst zöge
jedes Laden der Modelle den ganzen Abgleich samt ``EventService`` und Secret-Modulen nach (auch in
den storage-workern, test_process_kind_secrets). ``events.py`` nutzt dieselben Funktionen.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.models.connection_entities import IntegrationConnection
from app.models.hitobito_event_entities import HitobitoEventLink
from app.services.connections.hitobito import instances

PROVIDER_KEY = "hitobito"
STANDARD_FIELDS: dict[str, tuple[str, ...]] = {
    "title": ("title",),
    "dates": ("event_date", "event_end_date", "start_time", "end_time"),
    "location": ("location",),
    "description": ("description",),
    "cancelled": ("is_cancelled",),
}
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


def unlinked_people(stats: dict, role_map: dict) -> int:
    """Teilnahmen in Rollen mit Personenfeld, die (noch) nicht mit hocX verknüpft sind."""
    missing = 0
    for role_type, entry in (stats.get("roles") or {}).items():
        mapped = _entry_for(role_map, role_type)
        if mapped and mapped.get("people"):
            missing += max(0, int(entry.get("total", 0)) - int(entry.get("linked", 0)))
    return missing


def source_info(db: Session, tenant_id: int, event_ids: list[int]) -> dict[int, dict[str, Any]]:
    """Herkunft hitobito für ``EventRead.integration_source`` (eine Abfrage)."""
    if not event_ids:
        return {}
    rows = db.execute(
        select(HitobitoEventLink, IntegrationConnection.display_name, IntegrationConnection.instance_host)
        .join(IntegrationConnection, and_(
            IntegrationConnection.id == HitobitoEventLink.connection_id, IntegrationConnection.tenant_id == HitobitoEventLink.tenant_id,
        ))
        .where(HitobitoEventLink.tenant_id == tenant_id, HitobitoEventLink.event_id.in_(event_ids),
               HitobitoEventLink.state.in_(("linked", "unlinked")))
    ).all()
    result: dict[int, dict[str, Any]] = {}
    for link, name, host in rows:
        linked = link.state == "linked"
        stats = (link.snapshot or {}).get("stats") or {}
        result[int(link.event_id)] = {
            "provider": PROVIDER_KEY, "managed": linked,
            "locked_fields": locked_fields(link.field_map or {}, link.role_map or {}, link.snapshot or {}) if linked else [],
            "link_id": link.id, "link_state": link.state, "remote_state": link.remote_state, "connection_name": name,
            # Name der Datenbank für «Verwaltet über {source}» (MiData, jubla.db, cevi.db bzw. Verbindungsname)
            "source_name": instances.display_name(host, name),
            "counts": {key: int(value) for key, value in ((link.snapshot or {}).get("applied") or {}).items() if isinstance(value, int)},
            "unlinked_people": unlinked_people(stats, link.role_map or {}) if linked else 0,
        }
    return result
