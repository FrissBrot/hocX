"""Datenhoheit hitobito (hocX 1.12, Nutzer-Entscheid 03.12.2026).

Bei einer **verknüpften** Person (``integration_person_link.state = 'linked'``) einer hitobito-
Verbindung im Zustand ``active`` oder ``error`` gehören die übernommenen Felder hitobito:
Vorname, Nachname, Anzeigename (abgeleitet), E-Mail, Eintritt, Austritt. In hocX sind sie nur
lesbar; geändert wird in hitobito, der nächste Abgleich übernimmt den Wert.

- Durchgesetzt im Backend: ``ParticipantService.update_participant``, ``UserService`` (Verwaltung)
  und die eigene Login-Adresse (``/users/me/email-change``) lehnen eine Änderung dieser Felder mit
  409 ``hitobito_managed`` ab. Unveränderte Werte (Formulare schicken alle Felder) gehen durch.
- Ausnahme: das Plattform-Admin-Panel (``actor=None``) - mit Audit ``user.hitobito_managed_override``
  (nur Feldnamen, keine Werte).
- Gesperrt ist nur, solange die Verbindung läuft bzw. nur vorübergehend scheitert. Pausiert,
  braucht neue Anmeldung oder getrennt bzw. Person ignoriert/Verknüpfung aufgehoben: Felder wieder
  frei (bei einer pausierten Verbindung gewinnt nach dem Fortsetzen wieder hitobito).
- Leerer Wert in hitobito: der Wert in hocX bleibt stehen und bleibt gesperrt.

Der Link zur Person in hitobito (``https://<host>/people/<id>``) ist sicher ableitbar: der Host ist
einer der zugelassenen Instanzen (``instances.is_allowed``), die ID nur Ziffern (CHECK der Tabelle).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.connection_entities import IntegrationConnection, IntegrationPersonLink
from app.services.connections.hitobito import instances

PROVIDER_KEY = "hitobito"
# Zustände der Verbindung, in denen hitobito die Felder führt
LOCKING_STATUSES = ("active", "error")
MANAGED_FIELDS = ("first_name", "last_name", "display_name", "email", "joined_at", "left_at")
MANAGED_ERROR = "hitobito_managed"


@dataclass(frozen=True)
class Managed:
    link_id: Any
    connection_id: Any
    instance: str
    url: str | None
    # Anzeigename der Datenbank (MiData, jubla.db, cevi.db bzw. Name der Verbindung), instances.display_name
    source_name: str
    # Login-Adresse aus hitobito, für die ein Bestätigungslink unterwegs ist (applied_values)
    email_requested: str | None
    # Abweichende Login-Adresse aus hitobito, übernehmbar (1.12); hidden = Hinweis ausgeblendet
    email_suggested: str | None = None
    email_suggestion_hidden: bool = False


def person_url(host: str, external_id: str) -> str | None:
    if not instances.is_allowed(host) or not external_id.isdigit():
        return None
    return f"https://{host}/people/{external_id}"


def managed_for(db: Session, tenant_id: int, user_ids: list[int]) -> dict[int, Managed]:
    """Verknüpfte Personen (je Konto höchstens eine Verbindung führend) mit Instanz und Link."""
    if not user_ids:
        return {}
    rows = db.execute(
        select(IntegrationPersonLink, IntegrationConnection.instance_host, IntegrationConnection.display_name)
        .join(IntegrationConnection, (IntegrationConnection.id == IntegrationPersonLink.connection_id)
              & (IntegrationConnection.tenant_id == IntegrationPersonLink.tenant_id))
        .where(
            IntegrationPersonLink.tenant_id == tenant_id, IntegrationPersonLink.state == "linked",
            IntegrationPersonLink.app_user_id.in_(user_ids), IntegrationConnection.provider == PROVIDER_KEY,
            IntegrationConnection.status.in_(LOCKING_STATUSES),
        )
        .order_by(IntegrationPersonLink.linked_at)
    ).all()
    result: dict[int, Managed] = {}
    for link, host, connection_name in rows:
        if link.app_user_id in result:
            continue
        requested = (link.applied_values or {}).get("email_requested")
        suggested = (link.applied_values or {}).get("email_suggested")
        result[int(link.app_user_id)] = Managed(
            link_id=link.id, connection_id=link.connection_id, instance=instances.instance_key(host),
            url=person_url(host, link.external_id), source_name=instances.display_name(host, connection_name),
            email_requested=requested if isinstance(requested, str) else None,
            email_suggested=suggested if isinstance(suggested, str) and suggested else None,
            email_suggestion_hidden=bool(suggested) and (link.applied_values or {}).get("email_ignored") == suggested,
        )
    return result


def is_managed(db: Session, tenant_id: int, user_id: int) -> Managed | None:
    return managed_for(db, tenant_id, [user_id]).get(user_id)


def _norm(name: str, value: Any) -> Any:
    if name in ("joined_at", "left_at"):
        if value is None or isinstance(value, date):
            return value
        try:
            return date.fromisoformat(str(value))
        except ValueError:
            return value
    text = " ".join(str(value or "").split())
    return text.lower() if name == "email" else text


def changed_fields(person, values: dict) -> list[str]:
    """Übernommene Felder, die ``values`` gegenüber der Person wirklich ändert."""
    return [
        name for name in MANAGED_FIELDS
        if name in values and _norm(name, values[name]) != _norm(name, getattr(person, name, None))
    ]


def managed_error(fields: list[str], instance: str, source_name: str) -> HTTPException:
    # source_name: Anzeigename der Datenbank für die Meldung (security.apiErrors.hitobito_managed {source})
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": MANAGED_ERROR, "fields": fields, "instance": instance, "params": {"source": source_name},
            "message": f"Diese Angaben werden über {source_name} verwaltet und lassen sich nur dort ändern.",
        },
    )


def ensure_editable(db: Session, person, values: dict) -> None:
    """409 ``hitobito_managed``, wenn ``values`` ein von hitobito geführtes Feld ändert. Bei einer
    verknüpften Person fallen unveränderte geführte Felder aus ``values`` heraus (``values`` wird
    verändert), damit z. B. « Tim » statt «Tim» den Wert aus hitobito nicht umschreibt."""
    if not any(name in values for name in MANAGED_FIELDS):
        return
    managed = is_managed(db, person.tenant_id, person.id)
    if managed is None:
        return
    fields = changed_fields(person, values)
    if fields:
        raise managed_error(fields, managed.instance, managed.source_name)
    for name in MANAGED_FIELDS:
        values.pop(name, None)


# ── Kontaktfelder (P6, 1.18) ──────────────────────────────────────────────────────────────────
# Je Verbindung schaltbar (``config["person_fields"]``, ab Werk alle aus). Ein eingeschaltetes Feld
# wird beim Abgleich übernommen und ist in hocX gesperrt (409 ``hitobito_managed``); geändert wird in
# hitobito. ``erase_field`` bleibt als Löschbegehren erlaubt (der nächste Abgleich übernimmt neu).
PERSON_FIELD_GROUPS: dict[str, tuple[str, ...]] = {
    "nickname": ("nickname",),
    # Nur Felder, die hitobito liefert; ``address_extra`` bleibt frei (hitobito kennt es nicht und
    # würde es nie füllen - gesperrt-und-leer wäre sinnlos).
    "address": ("street", "zip", "town", "country"),
    "phone": ("phone_mobile", "phone_other"),
    "birthdate": ("birthdate",),
}
PERSON_FIELD_KEYS: tuple[str, ...] = tuple(PERSON_FIELD_GROUPS)


def person_fields_config(connection: IntegrationConnection) -> dict[str, bool]:
    """Schalter je Kontaktfeld-Gruppe (ab Werk alle aus)."""
    raw = (connection.config or {}).get("person_fields")
    raw = raw if isinstance(raw, dict) else {}
    return {key: bool(raw.get(key)) for key in PERSON_FIELD_KEYS}


def enabled_contact_fields(connection: IntegrationConnection) -> set[str]:
    """Die einzelnen ``person_contact``-Felder, die diese Verbindung führt."""
    config = person_fields_config(connection)
    return {field for key, fields in PERSON_FIELD_GROUPS.items() if config.get(key) for field in fields}


def _leading_connection(db: Session, person) -> tuple[Managed, IntegrationConnection] | None:
    managed = is_managed(db, person.tenant_id, person.id)
    if managed is None:
        return None
    connection = db.scalar(select(IntegrationConnection).where(
        IntegrationConnection.id == managed.connection_id, IntegrationConnection.tenant_id == person.tenant_id,
    ))
    return (managed, connection) if connection is not None else None


def managed_contact_fields(db: Session, person) -> set[str]:
    """Eingeschaltete Kontaktfelder der führenden Verbindung (leer, wenn keine oder nichts an)."""
    found = _leading_connection(db, person)
    return enabled_contact_fields(found[1]) if found is not None else set()


def managed_contact_fields_for(db: Session, tenant_id: int, managed: dict[int, "Managed"]) -> dict[int, list[str]]:
    """Gebündelt (eine Abfrage): je verknüpftem Konto die eingeschalteten Kontaktfelder seiner
    führenden Verbindung. ``managed`` ist das bereits geladene Ergebnis von ``managed_for`` (nicht
    erneut abfragen - das Abfragebudget der Personenliste). Leere Einträge fehlen."""
    if not managed:
        return {}
    connection_ids = {entry.connection_id for entry in managed.values()}
    connections = {
        connection.id: connection
        for connection in db.scalars(select(IntegrationConnection).where(
            IntegrationConnection.tenant_id == tenant_id, IntegrationConnection.id.in_(connection_ids),
        ))
    }
    result: dict[int, list[str]] = {}
    for user_id, entry in managed.items():
        connection = connections.get(entry.connection_id)
        if connection is None:
            continue
        fields = enabled_contact_fields(connection)
        if fields:
            result[user_id] = sorted(fields)
    return result


def managed_fields(db: Session, person) -> set[str]:
    """Von hitobito geführte Felder: Grundfelder plus die eingeschalteten Kontaktfelder der
    führenden Verbindung (P6, statt des globalen Tupels). Leer ohne führende Verbindung."""
    found = _leading_connection(db, person)
    if found is None:
        return set()
    return set(MANAGED_FIELDS) | enabled_contact_fields(found[1])


def ensure_contact_editable(db: Session, person, fields: list[str]) -> None:
    """409 ``hitobito_managed``, wenn ein über die Verbindung geführtes Kontaktfeld (P6) geändert
    würde. ``fields`` sind die tatsächlich geänderten ``person_contact``-Felder (leer = frei)."""
    if not fields:
        return
    found = _leading_connection(db, person)
    if found is None:
        return
    managed, connection = found
    enabled = enabled_contact_fields(connection)
    hit = [field for field in fields if field in enabled]
    if hit:
        raise managed_error(hit, managed.instance, managed.source_name)


def audit_platform_override(db: Session, person, values: dict) -> None:
    """Plattform-Admin ändert ein von hitobito geführtes Feld: erlaubt, aber protokolliert (nur
    Feldnamen). Der nächste Abgleich überschreibt den Wert wieder mit dem aus hitobito."""
    fields = changed_fields(person, values)
    if not fields or is_managed(db, person.tenant_id, person.id) is None:
        return
    from app.services.audit_service import AuditService

    AuditService().log(
        db, action="user.hitobito_managed_override", tenant_id=person.tenant_id, entity_type="app_user", entity_id=person.id,
        details={"fields": fields}, commit=False,
    )
