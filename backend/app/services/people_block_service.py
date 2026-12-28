"""Protokoll-Block «Personen anzeigen» (hocX 1.17, P4; Konzept personen-listen-KONZEPT-v2, Abschnitt 5).

**Kein eigener Elementtyp:** der Block ist ein Formular-Block (Typ ``form``) mit ``people_block = true``,
wie «Liste anzeigen» und «Termin verknüpfen» (``protocol_block_service.block_kind`` → «people»). Ein
Adapter übersetzt Personen in die Momentaufnahme v2 des Listen-Blocks (``list_snapshot``: ``columns``
mit ``value_type``, ``entries`` mit ``values``). Anzeige, PDF-Baustein ``list_table``, «Rückgängig» und
der Vorlagen-Abgleich bleiben ein Code. Darum keine Migration (1530 entfällt).

**Einstellungen** (Konfiguration des Blocks, Verweise als öffentliche IDs, bei jeder Berechnung
mandantengebunden aufgelöst):

- ``people_source``: ``members`` (aktive Mitglieder per Sitzungsdatum) · ``participants`` (Anwesenheit
  dieses Protokolls, sonst Personen der Vorlage) · ``circle`` (Mitglieder eines Kreises; nur wer Kreise
  verwaltet, sieht deren Mitglieder - wie bei den Pendenzen-Gruppen) · ``profile_list`` (zugewiesen in
  einer Profil-Liste, optional nur ein Eintrag).
- ``people_columns``: Name steht immer; ``nickname``, ``list:<id>`` (Bezeichnungen der Profil-Liste),
  ``address``, ``phone``, ``birthdate`` (Kontaktspalten nur mit ``participants.contact_details`` und
  zweitem Faktor, ``person_contact_service.can_see_contact_details``).
- ``people_display``: ``table`` · ``groups`` · ``names`` (Namensliste); ``people_group_list_id`` gruppiert
  nach einer Profil-Liste (eine Person steht in jeder ihrer Gruppen, Gruppe «ohne»),
  ``people_show_vacant`` zeigt unbesetzte Einträge. ``people_sort``: Nachname, Vorname oder eine Spalte.

**Stand:** Zuweisungen aus dem Journal ``list_assignment`` per Sitzungsdatum (nicht «heute»); Namen und
Kontaktdaten aktuell. Liegt das Datum vor dem ältesten Journal-Eintrag, trägt die Momentaufnahme
``people_meta.known_from``. «Daten aktualisieren» nur im offenen Protokoll; beim Abschliessen eingefroren.

**Kontaktdaten und Rechte:** berechnet wird immer mit den Rechten der handelnden Person. Ohne das Recht
(oder ohne Person: Abschluss, automatisches Folgeprotokoll) bleiben die Kontaktwerte der bisherigen
Momentaufnahme unverändert; gab es keine, bleibt die Spalte leer (``people_meta.hidden_columns``,
Hinweis «Spalte ausgeblendet»). Damit führt kein Weg (Vorlage, Aktualisieren ohne Recht) zu
Kontaktdaten, die die handelnde Person nicht sehen darf.

**Klassifizierung:** Kontaktspalten im Block machen das Protokoll sofort «vertraulich» - schon das
offene Protokoll, ohne Ausnahme der Organisation oder Vorlage (Nutzer-Entscheid 15.12.2026). Die
Mindeststufe ``classification_min`` wird beim Speichern mitgeführt (``protocol_contact_level``:
Session-Hook auf jede Änderung eines Personen-Blocks, ``protocol_classification.sync_contact_level``);
alle Lesewege (Liste, Suche, PDF, Connector/Assistent, Postfach, RLS-Hilfsfunktionen) lesen ohnehin
``GREATEST(classification, classification_min)``. Jede Anhebung steht im Audit; ohne Kontaktspalten
fällt sie auf die Stufe davor zurück, ausser ein früherer Abschluss oder vertrauliche Bilder halten
sie oben (ohne Audit-Eintrag senkt der Hook nie). Beim Abschluss bleibt
``apply_at_close`` (``contact_level`` neben ``image_level``) die zweite Absicherung.

**Connector und Assistent:** ``documents.providers.protocol`` zeigt den Block dort nur als Namensliste
(``BuildContext.people_names_only``): keine Übernamen, Profil-Listen, Gruppen oder Kontaktdaten; die
Namen laufen danach durch Maskierung bzw. ANON.
"""
from __future__ import annotations

import uuid
from datetime import date
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.models import (
    Circle,
    CircleMember,
    ListAssignment,
    ListDefinition,
    ListEntry,
    Participant,
    PersonContact,
    Protocol,
    ProtocolElement,
    ProtocolElementBlock,
    TemplateParticipant,
    UserRole,
)
from app.services import content_access, list_columns, list_profile_service, person_contact_service

FLAG = "people_block"
SOURCES: tuple[str, ...] = ("members", "participants", "circle", "profile_list")
DISPLAYS: tuple[str, ...] = ("table", "groups", "names")
NICKNAME = "nickname"
CONTACT_COLUMNS: tuple[str, ...] = ("address", "phone", "birthdate")
BASE_SORTS: tuple[str, ...] = ("last_name", "first_name")
LIST_PREFIX = "list:"
NAME_KEY = "name"
GROUP_KEY = "group"
MAX_COLUMNS = 12
MAX_PEOPLE = 2000
DEFAULT_COUNTRY = "CH"

# Einstellungen des Blocks (protocol_block_service.SETTINGS_KEYS["people"])
SETTING_KEYS: tuple[str, ...] = (
    "people_source", "people_circle_id", "people_list_id", "people_entry_id", "people_columns", "people_display",
    "people_group_list_id", "people_show_vacant", "people_sort",
)

# Spaltentitel der Momentaufnahme in der Standardsprache der Organisation
_TITLES: dict[str, dict[str, str]] = {
    "de": {NAME_KEY: "Name", NICKNAME: "Übername", "address": "Adresse", "phone": "Telefon", "birthdate": "Geburtsdatum"},
    "fr": {NAME_KEY: "Nom", NICKNAME: "Surnom", "address": "Adresse", "phone": "Téléphone", "birthdate": "Date de naissance"},
    "it": {NAME_KEY: "Nome", NICKNAME: "Soprannome", "address": "Indirizzo", "phone": "Telefono", "birthdate": "Data di nascita"},
    "en": {NAME_KEY: "Name", NICKNAME: "Nickname", "address": "Address", "phone": "Phone", "birthdate": "Date of birth"},
}


class PeopleBlockError(ValueError):
    """Ungültige Einstellung (Route: 400/403 mit Code)."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def is_people_block(config: Any) -> bool:
    return isinstance(config, dict) and config.get(FLAG) is True


def default_config() -> dict[str, Any]:
    return {
        FLAG: True, "people_source": "members", "people_columns": [], "people_display": "table",
        "people_group_list_id": None, "people_show_vacant": False, "people_sort": "last_name",
    }


def may_use_circles(user: Any) -> bool:
    """Mitglieder eines Kreises sieht nur, wer Kreise verwaltet (wie todo_assign_groups.may_see_circles)."""
    return user is not None and user.can(P.READING_CIRCLES_MANAGE)


def _uuid(value: Any) -> uuid.UUID | None:
    if value in (None, ""):
        return None
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _profile_list(db: Session, tenant_id: int, ref: Any) -> ListDefinition | None:
    public_id = _uuid(ref)
    if public_id is None:
        return None
    return db.scalar(select(ListDefinition).where(
        ListDefinition.tenant_id == tenant_id, ListDefinition.public_id == public_id, ListDefinition.show_in_profile.is_(True),
    ))


def _visible_profile_lists(db: Session, actor: Any) -> dict[uuid.UUID, ListDefinition]:
    return {definition.public_id: definition for definition in list_profile_service.visible_lists(db, actor, own=False)}


# ── Einstellungen prüfen ─────────────────────────────────────────────────────────────────────


def clean_settings(db: Session, actor: Any, raw: Any, current: dict[str, Any]) -> dict[str, Any]:
    """Einstellungen aus dem Body streng prüfen und in die Konfigurationsform bringen. Verweise nur auf
    eigene Objekte: Profil-Listen, die ``actor`` sieht; Kreise nur mit Kreis-Recht; Kontaktspalten nur
    mit Kontaktdaten-Recht (vorhandene Kontaktspalten darf auch ohne Recht nur entfernen, wer sie hat)."""
    if not isinstance(raw, dict) or set(raw) - {key.removeprefix("people_") for key in SETTING_KEYS}:
        raise PeopleBlockError("setting_not_allowed", "Unbekannte Einstellung")
    tenant_id = actor.current_tenant_id
    lists = _visible_profile_lists(db, actor)
    values: dict[str, Any] = {}

    def list_ref(value: Any) -> str | None:
        if value in (None, ""):
            return None
        public_id = _uuid(value)
        if public_id is None or public_id not in lists:
            raise PeopleBlockError("list_not_found", "Profil-Liste nicht gefunden")
        return str(public_id)

    if "source" in raw:
        if raw["source"] not in SOURCES:
            raise PeopleBlockError("invalid_setting", "Ungültige Auswahl")
        values["people_source"] = raw["source"]
    if "circle_id" in raw:
        circle_ref = _uuid(raw["circle_id"]) if raw["circle_id"] not in (None, "") else None
        if raw["circle_id"] not in (None, "") and circle_ref is None:
            raise PeopleBlockError("circle_not_found", "Kreis nicht gefunden")
        if circle_ref is not None:
            if not may_use_circles(actor):
                raise PeopleBlockError("circle_not_allowed", "Kreismitglieder sieht nur, wer Kreise verwaltet", 403)
            circle = db.scalar(select(Circle).where(Circle.tenant_id == tenant_id, Circle.public_id == circle_ref))
            if circle is None:
                raise PeopleBlockError("circle_not_found", "Kreis nicht gefunden")
        values["people_circle_id"] = str(circle_ref) if circle_ref else None
    if "list_id" in raw:
        values["people_list_id"] = list_ref(raw["list_id"])
        values.setdefault("people_entry_id", None)
    if "entry_id" in raw:
        entry_ref = _uuid(raw["entry_id"]) if raw["entry_id"] not in (None, "") else None
        if raw["entry_id"] not in (None, "") and entry_ref is None:
            raise PeopleBlockError("entry_not_found", "Eintrag nicht gefunden")
        if entry_ref is not None:
            list_public = _uuid(values.get("people_list_id", current.get("people_list_id")))
            definition = lists.get(list_public) if list_public else None
            entry = db.scalar(select(ListEntry).where(ListEntry.public_id == entry_ref)) if definition is not None else None
            if definition is None or entry is None or entry.list_definition_id != definition.id:
                raise PeopleBlockError("entry_not_found", "Eintrag nicht gefunden")
        values["people_entry_id"] = str(entry_ref) if entry_ref else None
    if "columns" in raw:
        columns = raw["columns"]
        if not isinstance(columns, list) or len(columns) > MAX_COLUMNS or not all(isinstance(item, str) and len(item) <= 64 for item in columns):
            raise PeopleBlockError("invalid_setting", "Ungültige Spalten")
        existing = [key for key in (current.get("people_columns") or []) if key in CONTACT_COLUMNS]
        result: list[str] = []
        for key in dict.fromkeys(columns):
            if key == NICKNAME:
                result.append(key)
            elif key in CONTACT_COLUMNS:
                if not person_contact_service.can_see_contact_details(actor) and key not in existing:
                    raise PeopleBlockError("contact_details_required", "Kontaktspalten nur mit dem Recht «Kontaktdaten ansehen»", 403)
                result.append(key)
            elif key.startswith(LIST_PREFIX):
                result.append(LIST_PREFIX + str(list_ref(key.removeprefix(LIST_PREFIX))))
            else:
                raise PeopleBlockError("invalid_setting", "Ungültige Spalten")
        values["people_columns"] = result
    if "display" in raw:
        if raw["display"] not in DISPLAYS:
            raise PeopleBlockError("invalid_setting", "Ungültige Darstellung")
        values["people_display"] = raw["display"]
    if "group_list_id" in raw:
        values["people_group_list_id"] = list_ref(raw["group_list_id"])
    if "show_vacant" in raw:
        if not isinstance(raw["show_vacant"], bool):
            raise PeopleBlockError("invalid_setting", "Ungültige Einstellung")
        values["people_show_vacant"] = raw["show_vacant"]
    if "sort" in raw:
        sort = raw["sort"]
        merged_columns = values.get("people_columns", current.get("people_columns") or [])
        if sort not in BASE_SORTS and not (isinstance(sort, str) and sort in merged_columns and sort not in ("address", "phone")):
            raise PeopleBlockError("invalid_setting", "Ungültige Sortierung")
        values["people_sort"] = sort
    merged = {**current, **values}
    if merged.get("people_source") == "circle" and not merged.get("people_circle_id") and "people_source" in values:
        values["people_circle_id"] = None
    if merged.get("people_sort") not in BASE_SORTS and merged.get("people_sort") not in (merged.get("people_columns") or []):
        values["people_sort"] = "last_name"
    return values


def protect_config(previous: dict[str, Any], incoming: Any) -> Any:
    """Freies Konfigurations-JSON (PATCH des Blocks): Schlüssel des Personen-Blocks und seine
    Momentaufnahme bleiben, wie der Server sie gesetzt hat. Sonst könnte jemand ohne Kontaktdaten-Recht
    Kontaktspalten eintragen (die erst beim Aktualisieren durch eine berechtigte Person gefüllt würden),
    Werte in die Momentaufnahme schreiben oder einen anderen Block zum Personen-Block machen."""
    if not isinstance(incoming, dict) or not (is_people_block(previous) or is_people_block(incoming)):
        return incoming
    result = dict(incoming)
    for key in (FLAG, *SETTING_KEYS, "list_snapshot"):
        if key in previous:
            result[key] = previous[key]
        else:
            result.pop(key, None)
    return result


def check_template_blocks(db: Session, actor: Any, blocks: Any, stored: Any = None) -> None:
    """Sitzungsvorlage speichern (Konzept 5.3): Einstellungen eines Personen-Blocks gelten nur, wenn die
    speichernde Person sie selbst wählen dürfte (Listen, Kreis, Kontaktspalten). Unveränderte
    Kontaktspalten eines gespeicherten Blocks (gleiche ID) bleiben auch ohne Recht erlaubt."""
    stored_by_id = {
        str(block.get("id")): (block.get("configuration_json") or {}) for block in (stored or []) if isinstance(block, dict)
    }
    for block in blocks or []:
        data = block if isinstance(block, dict) else block.model_dump()
        config = data.get("configuration_json") or {}
        if not is_people_block(config):
            continue
        raw = {key.removeprefix("people_"): config.get(key) for key in SETTING_KEYS if config.get(key) is not None}
        clean_settings(db, actor, raw, stored_by_id.get(str(data.get("id")), {}))


# ── Momentaufnahme berechnen ─────────────────────────────────────────────────────────────────


def format_phone(value: str | None) -> str:
    """Wie frontend/lib/contacts/contact-format.ts formatPhone (E.164 gruppiert)."""
    raw = (value or "").strip()
    if not raw.startswith("+") or not raw[1:].isdigit() or not 8 <= len(raw) <= 16:
        return raw
    if raw.startswith("+41") and len(raw) == 12:
        rest = raw[3:]
        return f"+41 {rest[0:2]} {rest[2:5]} {rest[5:7]} {rest[7:]}"
    if raw.startswith("+423") and len(raw) == 11:
        rest = raw[4:]
        return f"+423 {rest[0:3]} {rest[3:5]} {rest[5:]}"
    cc_length = 1 if raw[1] in "17" else 2
    rest = raw[1 + cc_length:]
    return f"+{raw[1:1 + cc_length]} " + " ".join(rest[i:i + 3] for i in range(0, len(rest), 3))


def _address(row: PersonContact) -> str:
    town = " ".join(part for part in (row.zip, row.town) if part)
    parts = [part for part in (row.address_extra, row.street, town) if part]
    if row.country and row.country != DEFAULT_COUNTRY:
        parts.append(row.country)
    return ", ".join(parts)


def _text(value: str | None) -> dict[str, str]:
    value = (value or "").strip()
    return {"text_value": value} if value else {}


def _people_for_source(db: Session, protocol: Protocol, config: dict[str, Any], actor: Any, as_of: date,
                       assignments: dict[int, list[ListAssignment]], previous: Any = None) -> list[int] | None:
    """Interne IDs der Personen nach «Wer». None = nicht berechenbar (Kreis ohne Recht): bisheriger
    Stand bleibt."""
    tenant_id = protocol.tenant_id
    source = config.get("people_source") if config.get("people_source") in SOURCES else "members"
    if source == "participants":
        ids: list[int] = []
        for block in db.scalars(
            select(ProtocolElementBlock).join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
            .where(ProtocolElement.protocol_id == protocol.id)
        ):
            for entry in (block.configuration_snapshot_json or {}).get("attendance_entries") or []:
                if isinstance(entry, dict) and isinstance(entry.get("participant_id"), int):
                    ids.append(entry["participant_id"])
        if not ids and protocol.template_id is not None:
            ids = list(db.scalars(select(TemplateParticipant.participant_id).where(TemplateParticipant.template_id == protocol.template_id)))
        return ids
    if source == "circle":
        if actor is not None and not may_use_circles(actor):
            return None
        if actor is None and isinstance(previous, dict):
            # Ohne Person (Abschluss) nie weiter als der letzte Stand einer berechtigten Person
            return None
        circle_ref = _uuid(config.get("people_circle_id"))
        circle = db.scalar(select(Circle).where(Circle.tenant_id == tenant_id, Circle.public_id == circle_ref)) if circle_ref else None
        if circle is None:
            return []
        roles = select(CircleMember.role_id).where(CircleMember.circle_id == circle.id, CircleMember.kind == "role")
        return list(db.scalars(
            select(Participant.id).where(
                Participant.tenant_id == tenant_id,
                or_(
                    Participant.id.in_(select(CircleMember.user_id).where(CircleMember.circle_id == circle.id, CircleMember.kind == "user")),
                    Participant.id.in_(select(UserRole.user_id).where(UserRole.tenant_id == tenant_id, UserRole.role_id.in_(roles))),
                ),
            )
        ))
    if source == "profile_list":
        definition = _profile_list(db, tenant_id, config.get("people_list_id"))
        if definition is None:
            return []
        entry_ref = _uuid(config.get("people_entry_id"))
        entry_id = db.scalar(select(ListEntry.id).where(ListEntry.public_id == entry_ref, ListEntry.list_definition_id == definition.id)) if entry_ref else None
        if entry_ref is not None and entry_id is None:
            return []
        return [row.user_id for row in assignments.get(definition.id, []) if entry_id is None or row.list_entry_id == entry_id]
    # Aktive Mitglieder per Sitzungsdatum
    return list(db.scalars(
        select(Participant.id).where(
            Participant.tenant_id == tenant_id,
            Participant.is_active.is_(True),
            or_(Participant.joined_at.is_(None), Participant.joined_at <= as_of),
            or_(Participant.left_at.is_(None), Participant.left_at > as_of),
        )
    ))


def _assignments_at(db: Session, tenant_id: int, list_ids: set[int], as_of: date) -> dict[int, list[ListAssignment]]:
    """Zuweisungen der Listen am Stichtag (``valid_from`` leer = seit unbekannt; ``valid_to`` = erster Tag ohne)."""
    if not list_ids:
        return {}
    # «Seit» am Stichtag: korrigierter Beginn (manual_valid_from, P10) hat Vorrang vor valid_from.
    effective_from = func.coalesce(ListAssignment.manual_valid_from, ListAssignment.valid_from)
    rows = db.scalars(
        select(ListAssignment).where(
            ListAssignment.tenant_id == tenant_id,
            ListAssignment.list_definition_id.in_(list_ids),
            or_(effective_from.is_(None), effective_from <= as_of),
            or_(ListAssignment.valid_to.is_(None), ListAssignment.valid_to > as_of),
        ).order_by(ListAssignment.id)
    ).all()
    result: dict[int, list[ListAssignment]] = {}
    for row in rows:
        result.setdefault(row.list_definition_id, []).append(row)
    return result


def _label(row: ListAssignment) -> str:
    label = (row.label_text or "").strip()
    return f"{label} ({row.column_title})" if label and row.column_title else label


def _previous_contacts(previous: Any) -> dict[str, dict[str, Any]]:
    """Kontaktwerte der bisherigen Momentaufnahme je Person (``ref``)."""
    result: dict[str, dict[str, Any]] = {}
    if not isinstance(previous, dict):
        return result
    for entry in previous.get("entries") or []:
        if not isinstance(entry, dict) or not isinstance(entry.get("ref"), str):
            continue
        values = entry.get("values") if isinstance(entry.get("values"), dict) else {}
        result.setdefault(entry["ref"], {key: values[key] for key in CONTACT_COLUMNS if key in values})
    return result


def compute_snapshot(db: Session, protocol: Protocol, config: dict[str, Any], *, actor: Any, previous: Any = None) -> dict[str, Any] | None:
    """Momentaufnahme v2 des Blocks. ``actor`` = handelnde Person (None: Abschluss/Folgeprotokoll).
    None = nicht berechenbar (Kreis ohne Kreis-Recht): der Aufrufer lässt den Stand stehen."""
    tenant_id = protocol.tenant_id
    as_of = protocol.protocol_date
    language = list_profile_service._language(db, tenant_id)
    titles = _TITLES.get(language, _TITLES["de"])
    visible: Any = _visible_profile_lists(db, actor) if actor is not None else None
    if actor is None and isinstance(previous, dict):
        # Ohne Person (Abschluss): nur Listen, die der letzte Stand schon zeigte - nie mehr
        known = (previous.get("people_meta") or {}).get("lists") if isinstance(previous.get("people_meta"), dict) else None
        visible = {_uuid(ref) for ref in known if _uuid(ref)} if isinstance(known, list) else set()

    def usable_list(ref: Any) -> ListDefinition | None:
        definition = _profile_list(db, tenant_id, ref)
        if definition is None or (visible is not None and definition.public_id not in visible):
            return None
        return definition

    requested = [key for key in (config.get("people_columns") or []) if isinstance(key, str)][:MAX_COLUMNS]
    column_lists: dict[str, ListDefinition] = {}
    for key in requested:
        if key.startswith(LIST_PREFIX):
            definition = usable_list(key.removeprefix(LIST_PREFIX))
            if definition is not None:
                column_lists[key] = definition
    display = config.get("people_display") if config.get("people_display") in DISPLAYS else "table"
    group_list = usable_list(config.get("people_group_list_id")) if display in ("groups", "names") else None
    source_list = usable_list(config.get("people_list_id")) if config.get("people_source") == "profile_list" else None
    if config.get("people_source") == "profile_list" and source_list is None:
        config = {**config, "people_list_id": None}
    list_ids = {definition.id for definition in column_lists.values()}
    if group_list is not None:
        list_ids.add(group_list.id)
    if source_list is not None:
        list_ids.add(source_list.id)
    assignments = _assignments_at(db, tenant_id, list_ids, as_of)
    person_ids = _people_for_source(db, protocol, config, actor, as_of, assignments, previous)
    if person_ids is None:
        return None
    people = db.scalars(
        select(Participant).where(Participant.tenant_id == tenant_id, Participant.id.in_(set(person_ids)))
    ).all()[:MAX_PEOPLE]
    by_id = {person.id: person for person in people}

    columns: list[dict[str, Any]] = [{"id": NAME_KEY, "title": titles[NAME_KEY], "value_type": "text", "sort_index": 0}]
    for key in requested:
        if key == NICKNAME or key in CONTACT_COLUMNS:
            columns.append({"id": key, "title": titles[key], "value_type": "date" if key == "birthdate" else "text"})
        elif key in column_lists:
            columns.append({"id": key, "title": list_profile_service.profile_label_of(column_lists[key]), "value_type": "text"})
    if group_list is not None:
        columns.insert(0, {"id": GROUP_KEY, "title": list_profile_service.profile_label_of(group_list), "value_type": "text"})
    for index, column in enumerate(columns):
        column["sort_index"] = index
        column.setdefault("config", {})
        column.setdefault("required", False)

    # Bezeichnungen je Liste und Person
    labels: dict[int, dict[int, list[str]]] = {}
    for list_id, rows in assignments.items():
        per_person = labels.setdefault(list_id, {})
        for row in rows:
            text = _label(row)
            if text and text not in per_person.setdefault(row.user_id, []):
                per_person[row.user_id].append(text)

    contact_keys = [key for key in requested if key in CONTACT_COLUMNS]
    may_contacts = actor is not None and person_contact_service.can_see_contact_details(actor)
    contacts: dict[int, PersonContact] = {}
    if contact_keys and may_contacts and by_id:
        contacts = {row.user_id: row for row in db.scalars(
            select(PersonContact).where(PersonContact.tenant_id == tenant_id, PersonContact.user_id.in_(list(by_id)))
        )}
    kept = _previous_contacts(previous) if contact_keys and not may_contacts else {}
    hidden = [key for key in contact_keys if not may_contacts and not any(key in values for values in kept.values())]

    def person_values(person: Participant) -> dict[str, Any]:
        values: dict[str, Any] = {NAME_KEY: _text(person.display_name)}
        for key in requested:
            if key == NICKNAME:
                values[key] = _text(person.nickname)
            elif key in column_lists:
                values[key] = _text(", ".join(labels.get(column_lists[key].id, {}).get(person.id, [])))
        if may_contacts:
            row = contacts.get(person.id)
            for key in contact_keys:
                if row is None:
                    values[key] = {}
                elif key == "address":
                    values[key] = _text(_address(row))
                elif key == "phone":
                    values[key] = _text(" · ".join(format_phone(phone) for phone in (row.phone_mobile, row.phone_other) if phone))
                else:
                    values[key] = {"date_value": row.birthdate.isoformat()} if row.birthdate else {}
        else:
            for key, value in kept.get(str(person.public_id), {}).items():
                if key in contact_keys:
                    values[key] = value
        return values

    sort = config.get("people_sort") or "last_name"

    def sort_key(person: Participant) -> tuple:
        first, last = (person.first_name or "").casefold(), (person.last_name or "").casefold()
        name = (person.display_name or "").casefold()
        if sort == "first_name":
            return (0, first or name, last, name)
        if sort in requested and sort not in BASE_SORTS:
            value = person_values(person).get(sort) or {}
            text = str(value.get("text_value") or value.get("date_value") or "").casefold()
            return (0 if text else 1, text, last or name, first)
        return (0, last or name, first, name)

    ordered = sorted(by_id.values(), key=sort_key)
    entries: list[dict[str, Any]] = []

    def add(person: Participant | None, group: str | None) -> None:
        values = person_values(person) if person is not None else {NAME_KEY: {}}
        if group_list is not None:
            values[GROUP_KEY] = _text(group)
        index = len(entries) + 1
        entries.append({"id": index, "sort_index": index, "ref": str(person.public_id) if person is not None else None, "values": values})

    if group_list is None:
        for person in ordered:
            add(person, None)
    else:
        group_labels = labels.get(group_list.id, {})
        groups: dict[str, list[Participant]] = {}
        for person in ordered:
            for label in group_labels.get(person.id, []) or [""]:
                groups.setdefault(label, []).append(person)
        names = list(groups)
        if config.get("people_show_vacant") is True:
            label_column = list_profile_service.label_column(group_list)
            if label_column is not None:
                for entry in db.scalars(select(ListEntry).where(ListEntry.list_definition_id == group_list.id).order_by(ListEntry.sort_index, ListEntry.id)):
                    text = (list_columns.text_of((entry.values_json or {}).get(label_column.key), label_column) or "").strip()
                    if text and text not in groups and not any(name.startswith(f"{text} (") for name in names):
                        groups[text] = []
        for label in sorted(groups, key=lambda value: (value == "", value.casefold())):
            if groups[label]:
                for person in groups[label]:
                    add(person, label)
            else:
                add(None, label)

    known_from = None
    if list_ids:
        first_day = db.scalar(select(func.min(ListAssignment.created_at)).where(
            ListAssignment.tenant_id == tenant_id, ListAssignment.list_definition_id.in_(list_ids),
        ))
        if first_day is not None and as_of < first_day.date():
            known_from = first_day.date().isoformat()
    return {
        "snapshot_version": 2,
        "synced_version": 0,
        "columns": columns,
        "label_column_id": NAME_KEY,
        "responsible_column_id": None,
        "entries": entries,
        "previous": None,
        "people_meta": {
            "as_of": as_of.isoformat(),
            "known_from": known_from,
            "hidden_columns": hidden,
            "group_column": GROUP_KEY if group_list is not None else None,
            "display": display,
            "truncated": len(set(person_ids)) > MAX_PEOPLE,
            # Verwendete Profil-Listen: Grenze für spätere Berechnungen ohne Person (Abschluss)
            "lists": sorted(str(definition.public_id) for definition in (*column_lists.values(), group_list, source_list) if definition is not None),
        },
    }


# ── Aktualisieren, Einfrieren ────────────────────────────────────────────────────────────────


def refresh_block(db: Session, block: ProtocolElementBlock, protocol: Protocol, *, actor: Any, keep_undo: bool) -> bool:
    """Momentaufnahme neu berechnen und am Block speichern (ohne Commit). ``keep_undo``: die bisherige
    als einen Schritt «Rückgängig» behalten (Daten aktualisieren); sonst einen vorhandenen behalten."""
    config = dict(block.configuration_snapshot_json or {})
    if not is_people_block(config):
        return False
    old = config.get("list_snapshot") if isinstance(config.get("list_snapshot"), dict) else None
    snapshot = compute_snapshot(db, protocol, config, actor=actor, previous=old)
    if snapshot is None:
        return False
    if keep_undo and old is not None:
        snapshot["previous"] = {key: value for key, value in old.items() if key != "previous"}
    elif old is not None and old.get("previous") is not None:
        snapshot["previous"] = old["previous"]
    if not _config_has_contact_columns(config) and _snapshot_has_contacts(snapshot.get("previous")):
        # Kontaktspalten entfernt: auch der Schritt «Rückgängig» darf keine Kontaktdaten mehr halten,
        # sonst bliebe das Protokoll «vertraulich» (has_contacts zählt die frühere Momentaufnahme mit)
        snapshot.pop("previous", None)
    config["list_snapshot"] = snapshot
    block.configuration_snapshot_json = config
    db.add(block)
    db.flush()
    return True


def _people_blocks(db: Session, protocol_id: int) -> list[ProtocolElementBlock]:
    return list(db.scalars(
        select(ProtocolElementBlock)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .where(ProtocolElement.protocol_id == protocol_id, ProtocolElementBlock.configuration_snapshot_json[FLAG].as_boolean().is_(True))
    ))


def refresh_protocol(db: Session, protocol: Protocol, *, actor: Any) -> None:
    """Alle Personen-Blöcke eines (neuen) Protokolls berechnen (Anlegen aus der Vorlage)."""
    for block in _people_blocks(db, protocol.id):
        refresh_block(db, block, protocol, actor=actor, keep_undo=False)


def freeze_for_protocol(db: Session, protocol: Protocol) -> None:
    """Beim Abschliessen: Zuweisungen per Sitzungsdatum ein letztes Mal, Kontaktwerte bleiben wie
    zuletzt berechnet (kein Recht ohne Person), «Rückgängig» entfällt."""
    for block in _people_blocks(db, protocol.id):
        refresh_block(db, block, protocol, actor=None, keep_undo=False)
        config = dict(block.configuration_snapshot_json or {})
        snapshot = config.get("list_snapshot")
        if isinstance(snapshot, dict) and snapshot.get("previous") is not None:
            config["list_snapshot"] = {key: value for key, value in snapshot.items() if key != "previous"}
            block.configuration_snapshot_json = config
            db.add(block)
    db.flush()


def scrub_contact_values(db: Session, tenant_id: int, user_id: int, columns: set[str]) -> int:
    """Löschbegehren/Austritt: Werte der Spalten ``columns`` («address», «phone», «birthdate»,
    «nickname») einer Person aus den Momentaufnahmen der Personen-Blöcke noch nicht abgeschlossener
    Protokolle entfernen (auch aus «Rückgängig»). Abgeschlossene Protokolle bleiben unberührt (Stand
    beim Abschluss). Committet nicht. Gibt die Zahl geänderter Blöcke zurück."""
    person = db.get(Participant, user_id)
    if person is None or person.tenant_id != tenant_id or not columns:
        return 0
    ref = str(person.public_id)

    def scrub(snapshot: Any) -> tuple[Any, bool]:
        if not isinstance(snapshot, dict):
            return snapshot, False
        changed = False
        entries = []
        for entry in snapshot.get("entries") or []:
            values = entry.get("values") if isinstance(entry, dict) else None
            if isinstance(values, dict) and entry.get("ref") == ref and any(key in values for key in columns):
                entry = {**entry, "values": {key: value for key, value in values.items() if key not in columns}}
                changed = True
            entries.append(entry)
        result = {**snapshot, "entries": entries} if changed else dict(snapshot)
        previous, previous_changed = scrub(snapshot.get("previous"))
        if previous_changed:
            result["previous"] = previous
        return result, changed or previous_changed

    count = 0
    blocks = db.scalars(
        select(ProtocolElementBlock)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .join(Protocol, Protocol.id == ProtocolElement.protocol_id)
        .where(
            Protocol.tenant_id == tenant_id, Protocol.status != "abgeschlossen",
            ProtocolElementBlock.configuration_snapshot_json[FLAG].as_boolean().is_(True),
        )
        .with_for_update(of=ProtocolElementBlock)
    ).all()
    for block in blocks:
        config = dict(block.configuration_snapshot_json or {})
        snapshot, changed = scrub(config.get("list_snapshot"))
        if changed:
            config["list_snapshot"] = snapshot
            block.configuration_snapshot_json = config
            db.add(block)
            count += 1
    db.flush()
    return count


# ── Klassifizierung ──────────────────────────────────────────────────────────────────────────


def _config_has_contact_columns(config: dict[str, Any]) -> bool:
    return any(key in CONTACT_COLUMNS for key in (config.get("people_columns") or []) if isinstance(key, str))


def _snapshot_has_contacts(snapshot: Any) -> bool:
    return isinstance(snapshot, dict) and any(
        isinstance(column, dict) and column.get("id") in CONTACT_COLUMNS for column in snapshot.get("columns") or []
    )


def has_contacts(config: Any) -> bool:
    """Personen-Block mit Adresse, Telefon oder Geburtsdatum - in der Einstellung, der Momentaufnahme
    oder dem Schritt «Rückgängig». Andere Blöcke: False."""
    if not is_people_block(config):
        return False
    if _config_has_contact_columns(config):
        return True
    snapshot = config.get("list_snapshot")
    return _snapshot_has_contacts(snapshot) or (isinstance(snapshot, dict) and _snapshot_has_contacts(snapshot.get("previous")))


def contact_level(db: Session, protocol_id: int) -> int:
    """«Vertraulich», sobald ein Personen-Block Adresse, Telefon oder Geburtsdatum enthält (Einstellung
    oder Momentaufnahme), sonst «öffentlich» (keine Wirkung). Ohne Ausnahme der Organisation/Vorlage."""
    for block in _people_blocks(db, protocol_id):
        if has_contacts(block.configuration_snapshot_json or {}):
            return content_access.CONFIDENTIAL
    return content_access.PUBLIC


# ── Auswahl für die Einstellungen ────────────────────────────────────────────────────────────


def options(db: Session, actor: Any) -> dict[str, Any]:
    """Auswahl im Einstellungsdialog: sichtbare Profil-Listen samt Einträgen (Bezeichnung), Kreise nur mit
    Kreis-Recht, und ob Kontaktspalten wählbar sind."""
    tenant_id = actor.current_tenant_id
    lists = []
    for definition in sorted(_visible_profile_lists(db, actor).values(), key=lambda item: (not list_profile_service.is_system(item), item.name.casefold())):
        label_column = list_profile_service.label_column(definition)
        entries = []
        if label_column is not None:
            for entry in db.scalars(select(ListEntry).where(ListEntry.list_definition_id == definition.id).order_by(ListEntry.sort_index, ListEntry.id).limit(500)):
                text = (list_columns.text_of((entry.values_json or {}).get(label_column.key), label_column) or "").strip()
                if text:
                    entries.append({"id": str(entry.public_id), "label": text})
        lists.append({"id": str(definition.public_id), "name": definition.name, "label": list_profile_service.profile_label_of(definition), "entries": entries})
    circles = []
    if may_use_circles(actor):
        circles = [
            {"id": str(circle.public_id), "name": circle.name}
            for circle in db.scalars(select(Circle).where(Circle.tenant_id == tenant_id, Circle.archived_at.is_(None)).order_by(Circle.name))
        ]
    return {"lists": lists, "circles": circles, "can_contact_details": person_contact_service.can_see_contact_details(actor)}


def reader_counts(db: Session, tenant_id: int, protocol_id: int) -> dict[str, Any] | None:
    """Wer ein «vertrauliches» Protokoll lesen könnte (1.18, Hinweis im Einstellungsdialog): Mitglieder des
    Lesekreises des Protokolls (direkt oder über Rolle, aktive Konten mit Login) und davon die mit
    Höchststufe «vertraulich» und eingerichtetem zweiten Faktor. Ob jemand in dieser Sitzung mit dem
    zweiten Faktor angemeldet ist, hängt an der Sitzung und ist nicht zählbar. None = Protokoll ohne
    Lesekreis (dann gilt die bisherige Regel, keine Zahl)."""
    from app.models import CircleMember, Protocol, TenantRole, UserMfaFactor, UserRole

    circle_id = db.scalar(select(Protocol.reading_circle_id).where(Protocol.id == protocol_id, Protocol.tenant_id == tenant_id))
    if circle_id is None:
        return None
    direct = select(CircleMember.user_id).where(CircleMember.tenant_id == tenant_id, CircleMember.circle_id == circle_id, CircleMember.kind == "user")
    roles = select(CircleMember.role_id).where(CircleMember.tenant_id == tenant_id, CircleMember.circle_id == circle_id, CircleMember.kind == "role")
    via_role = select(UserRole.user_id).where(UserRole.tenant_id == tenant_id, UserRole.role_id.in_(roles))
    members = set(db.scalars(
        select(Participant.id).where(
            Participant.tenant_id == tenant_id, Participant.is_active.is_(True), Participant.login_enabled.is_(True),
            Participant.id.in_(direct.union(via_role)),
        )
    ))
    name = db.scalar(select(Circle.name).where(Circle.id == circle_id, Circle.tenant_id == tenant_id))
    if not members:
        return {"total": 0, "ready": 0, "circle": name}
    high = set(db.scalars(
        select(UserRole.user_id).join(TenantRole, TenantRole.id == UserRole.role_id).where(
            UserRole.tenant_id == tenant_id, UserRole.user_id.in_(members), TenantRole.max_classification >= content_access.CONFIDENTIAL,
        )
    ))
    with_factor = set(db.scalars(select(UserMfaFactor.user_id).where(UserMfaFactor.user_id.in_(high)))) if high else set()
    return {"total": len(members), "ready": len(with_factor), "circle": name}


__all__ = [
    "CONTACT_COLUMNS", "DISPLAYS", "FLAG", "PeopleBlockError", "SETTING_KEYS", "SOURCES", "clean_settings", "compute_snapshot",
    "contact_level", "default_config", "freeze_for_protocol", "has_contacts", "is_people_block", "options", "reader_counts", "refresh_block", "refresh_protocol",
]


# Registriert den Session-Hook überall, wo Personen-Blöcke geschrieben werden (nicht in app/core/db.py:
# der storage-worker bleibt ohne Protokoll-Dienste, tests/test_process_kind_secrets.py)
from app.services import protocol_contact_level as _protocol_contact_level  # noqa: F401,E402  Session-Hook: Kontaktdaten im Personen-Block stufen das offene Protokoll sofort
