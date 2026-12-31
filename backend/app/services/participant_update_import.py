"""Import «Bestehende aktualisieren» (hocX 1.18, P8).

Ergänzt den Personen-Import (``participant_service``) um den Modus ``update_existing``: eine Zeile
wird einer bestehenden Person zugeordnet und aktualisiert statt neu angelegt.

**Zuordnung** (nie geraten, Spez): hitobito-Kennung, sonst E-Mail **und** Name. Teilen sich mehrere
Personen dieselbe E-Mail (Geschwister), ist die Zeile «unklar» - der Mensch wählt. Ohne E-Mail zählt
der eindeutige Name; mehrere gleiche Namen sind ebenfalls «unklar».

**Felder:** Name, Übername, Eintritt und E-Mail (nur bei Personen ohne Login) sowie - mit
``participants.manage`` **und** ``participants.contact_details`` - Adresse, Telefon und Geburtsdatum.
Leere Zellen ändern nichts (Entscheid 10). Von hitobito geführte Felder (P6) werden übersprungen und
gezählt. Der Verlauf trägt die Quelle ``import``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.models import Participant, PersonContact
from app.schemas.participant import (
    ParticipantRead,
    ParticipantUpdateFieldChange,
    ParticipantUpdatePreview,
    ParticipantUpdatePreviewRow,
    ParticipantUpdateResult,
)
from app.services import person_contact_service, tabular_import
from app.services.tabular_import import TabularData

# Zielfelder des Abgleich-Imports: Namensfelder + Eintritt + E-Mail (aus dem Basis-Import) plus die
# Kontaktfelder. Köpfe in allen UI-Sprachen; der erste passende gewinnt.
UPDATE_COLUMNS: dict[str, tuple[str, ...]] = {
    "display_name": ("name", "anzeigename", "display name", "nom affiché", "nome visualizzato"),
    "first_name": ("vorname", "first name", "firstname", "given name", "rufname", "prénom"),
    "last_name": ("nachname", "last name", "lastname", "surname", "family name", "familienname", "nom de famille", "cognome"),
    "nickname": ("übername", "pfadiname", "scoutname", "vulgo", "spitzname", "nickname", "totem", "soprannome"),
    "email": ("haupt-e-mail", "e-mail", "email", "e-mail-adresse", "mail", "courriel", "indirizzo e-mail"),
    "joined_at": ("eintritt", "eintrittsdatum", "mitglied seit", "joined", "member since", "date d'entrée", "data di entrata"),
    "birthdate": ("geburtsdatum", "geburtstag", "birthdate", "date of birth", "dob", "date de naissance", "data di nascita"),
    "phone_mobile": ("telefon", "mobil", "mobile", "handy", "natel", "phone", "téléphone", "telefono", "cellulare"),
    "street": ("strasse", "straße", "street", "rue", "via", "indirizzo", "adresse"),
    "zip": ("plz", "postleitzahl", "zip", "npa", "cap"),
    "town": ("ort", "wohnort", "stadt", "town", "city", "localité", "lieu", "città"),
    "address_extra": ("adresszusatz", "zusatz", "address extra", "complément d'adresse", "complemento"),
}
# Kontaktfelder dieses Imports (Recht contact_details). ``nickname`` ist frei (participants.manage).
CONTACT_FIELDS: tuple[str, ...] = ("birthdate", "phone_mobile", "street", "zip", "town", "address_extra")
BASE_TEXT_FIELDS: tuple[str, ...] = ("first_name", "last_name")


@dataclass
class _Existing:
    id: int
    display_name: str
    first_name: str | None
    last_name: str | None
    nickname: str | None
    email: str | None
    joined_at: date | None
    login_enabled: bool
    notify_without_login: bool = False
    contact: PersonContact | None = None
    managed: set[str] = field(default_factory=set)


def _load_existing(db: Session, tenant_id: int) -> list[_Existing]:
    rows = db.scalars(
        select(Participant).where(Participant.tenant_id == tenant_id)
    ).all()
    contacts = {
        row.user_id: row
        for row in db.scalars(select(PersonContact).where(PersonContact.tenant_id == tenant_id))
    }
    return [
        _Existing(
            id=p.id, display_name=p.display_name, first_name=p.first_name, last_name=p.last_name, nickname=p.nickname,
            email=p.email, joined_at=p.joined_at, login_enabled=p.login_enabled,
            notify_without_login=bool(p.notify_without_login), contact=contacts.get(p.id),
        )
        for p in rows
    ]


def _managed_for(db: Session, tenant_id: int, people: list[_Existing]) -> None:
    """Je verknüpfter Person die von hitobito geführten Felder (P6), gebündelt in zwei Abfragen."""
    from app.services.connections.hitobito import ownership

    ids = [p.id for p in people]
    managed = ownership.managed_for(db, tenant_id, ids)
    contact_managed = ownership.managed_contact_fields_for(db, tenant_id, managed)
    for person in people:
        if person.id in managed:
            person.managed = set(ownership.MANAGED_FIELDS) | set(contact_managed.get(person.id, []))


def _indexes(people: list[_Existing]) -> tuple[dict[str, list[_Existing]], dict[str, list[_Existing]]]:
    by_email: dict[str, list[_Existing]] = {}
    by_name: dict[str, list[_Existing]] = {}
    for person in people:
        if person.email and person.email.strip():
            by_email.setdefault(person.email.strip().lower(), []).append(person)
        by_name.setdefault(person.display_name.strip().lower(), []).append(person)
    return by_email, by_name


def _match(name: str, email: str | None, by_email, by_name) -> tuple[str, _Existing | None]:
    """Zuordnung. Rückgabe: ('match', person) / ('new', None) / ('unclear', None)."""
    if email:
        people = by_email.get(email.strip().lower(), [])
        if len(people) > 1:
            return "unclear", None  # Geschwister: gleiche E-Mail, nie geraten
        if len(people) == 1:
            person = people[0]
            if person.display_name.strip().lower() == name.strip().lower():
                return "match", person
            return "unclear", None  # E-Mail passt, Name nicht: nie geraten
        # E-Mail passt zu niemandem: über den Namen weiter
    people = by_name.get(name.strip().lower(), [])
    if len(people) > 1:
        return "unclear", None
    if len(people) == 1:
        return "match", people[0]
    return "new", None


def _contact_current(contact: PersonContact | None, field_name: str) -> Any:
    if field_name == "nickname":
        return None
    return getattr(contact, field_name) if contact is not None else None


def _plan_update_row(
    index: int, cells: list[str], table: TabularData, columns: dict[str, list[str]], by_email, by_name,
    *, may_contact: bool, may_access: bool = False,
) -> tuple[ParticipantUpdatePreviewRow | None, _Existing | None, dict[str, Any], dict[str, Any]]:
    """Wertet eine Zeile aus. Rückgabe: (Vorschauzeile oder None bei leer, Zielperson, Basisfelder,
    Kontaktfelder) - die Felder-Dicts enthalten nur anwendbare Änderungen."""
    from app.services.participant_service import _parse_joined_at

    if not any(cell.strip() for cell in cells):
        return None, None, {}, {}
    row_number = table.row_number(index)
    by_header = {header: (cells[i].strip() if i < len(cells) else "") for i, header in enumerate(table.headers)}

    def value(field_name: str) -> str | None:
        for header in columns.get(field_name, ()):
            text = by_header.get(header, "")
            if text:
                return text
        return None

    first_name = value("first_name")
    last_name = value("last_name")
    email = value("email")
    nickname = value("nickname")
    joined_raw = value("joined_at")
    explicit_display = value("display_name")
    display_name = explicit_display or " ".join(part for part in (first_name, last_name) if part) or nickname or ""
    row = ParticipantUpdatePreviewRow(row_number=row_number, status="new", display_name=display_name, email=email)
    if any("\x00" in (text or "") for text in by_header.values()):
        return row.model_copy(update={"status": "error", "error_code": "invalidCharacters"}), None, {}, {}
    if not display_name:
        return row.model_copy(update={"status": "error", "error_code": "nameMissing"}), None, {}, {}

    kind, person = _match(display_name, email, by_email, by_name)
    if kind == "unclear":
        return row.model_copy(update={"status": "unclear"}), None, {}, {}
    if kind == "new":
        return row.model_copy(update={"status": "new"}), None, {}, {}

    # Felder vergleichen (nur gefüllte Zellen; leere ändern nichts, Entscheid 10)
    changes: list[ParticipantUpdateFieldChange] = []
    skipped_managed: list[str] = []
    base_values: dict[str, Any] = {}
    contact_values: dict[str, Any] = {}

    def register(field_name: str, old: Any, new: Any) -> None:
        changes.append(ParticipantUpdateFieldChange(field=field_name, old=_text(old), new=_text(new)))

    # Basisfelder
    for field_name, raw in (("first_name", first_name), ("last_name", last_name)):
        if raw is None:
            continue
        if field_name in person.managed:
            skipped_managed.append(field_name)
            continue
        if raw != (getattr(person, field_name) or ""):
            base_values[field_name] = raw
            register(field_name, getattr(person, field_name), raw)
    if explicit_display is not None:
        # Eine ausdrücklich zugeordnete «Name»-Spalte ist massgebend (Rundlauf Export→Import).
        if "display_name" in person.managed:
            skipped_managed.append("display_name")
        elif explicit_display != person.display_name:
            base_values["display_name"] = explicit_display
            register("display_name", person.display_name, explicit_display)
    elif first_name is not None or last_name is not None:
        new_display = " ".join(part for part in (base_values.get("first_name", person.first_name), base_values.get("last_name", person.last_name)) if part)
        if new_display and new_display != person.display_name and "display_name" not in person.managed:
            base_values["display_name"] = new_display
            register("display_name", person.display_name, new_display)
    if joined_raw is not None:
        try:
            joined = _parse_joined_at(joined_raw)
        except ValueError:
            return row.model_copy(update={"status": "error", "error_code": "joinedAtInvalid"}), None, {}, {}
        if "joined_at" in person.managed:
            skipped_managed.append("joined_at")
        elif joined != person.joined_at:
            base_values["joined_at"] = joined
            register("joined_at", person.joined_at, joined)
    if email is not None:
        if "email" in person.managed:
            skipped_managed.append("email")
        elif person.login_enabled:
            # Login-Adresse nur über den Bestätigungsweg (1.10), nie per Import
            skipped_managed.append("email")
        elif person.notify_without_login and not may_access:
            # Mitteilungen an eine frei eingetragene Adresse sind Zugangsverwaltung (E10): eine neue
            # Adresse bei eingeschalteten Mitteilungen nur mit access.manage, nie über participants.manage
            skipped_managed.append("email")
        elif email.strip().lower() != (person.email or "").strip().lower():
            base_values["email"] = email.strip()
            register("email", person.email, email.strip())
    # Kontaktfelder (Übername frei; Adresse/Telefon/Geburtsdatum nur mit Recht)
    for field_name in ("nickname", *CONTACT_FIELDS):
        raw = value(field_name)
        if raw is None:
            continue
        if field_name != "nickname" and not may_contact:
            continue  # ohne Recht ignoriert (Hinweis im Frontend), nicht als managed gezählt
        if field_name in person.managed:
            skipped_managed.append(field_name)
            continue
        try:
            normalized = person_contact_service.normalize({field_name: raw})[field_name]
        except person_contact_service.ContactValueError:
            return row.model_copy(update={"status": "error", "error_code": "valueInvalid"}), None, {}, {}
        current = person.nickname if field_name == "nickname" else _contact_current(person.contact, field_name)
        if normalized != current:
            contact_values[field_name] = normalized
            register(field_name, current, normalized)

    status = "updated" if changes else "unchanged"
    return (
        row.model_copy(update={"status": status, "changes": changes, "skipped_managed": skipped_managed}),
        person, base_values, contact_values,
    )


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def preview(db: Session, table: TabularData, *, tenant_id: int, column_map: dict[str, str] | None, may_contact: bool,
            may_access: bool = False) -> ParticipantUpdatePreview:
    columns = tabular_import.resolve_columns(table.headers, UPDATE_COLUMNS, column_map)
    people = _load_existing(db, tenant_id)
    _managed_for(db, tenant_id, people)
    by_email, by_name = _indexes(people)
    rows: list[ParticipantUpdatePreviewRow] = []
    managed_skipped: set[str] = set()
    for index, cells in enumerate(table.rows):
        planned, _person, _base, _contact = _plan_update_row(index, cells, table, columns, by_email, by_name, may_contact=may_contact, may_access=may_access)
        if planned is None:
            continue
        managed_skipped.update(planned.skipped_managed)
        rows.append(planned)
    return ParticipantUpdatePreview(
        format=table.format,
        detected_columns=table.headers,
        resolved_map={field_name: headers[0] for field_name, headers in columns.items()},
        rows=rows,
        new_count=sum(1 for r in rows if r.status == "new"),
        updated_count=sum(1 for r in rows if r.status == "updated"),
        unchanged_count=sum(1 for r in rows if r.status == "unchanged"),
        unclear_count=sum(1 for r in rows if r.status == "unclear"),
        error_count=sum(1 for r in rows if r.status == "error"),
        managed_fields_skipped=sorted(managed_skipped),
    )


def apply(db: Session, service, table: TabularData, *, tenant_id: int, column_map: dict[str, str] | None, actor: CurrentUser,
          may_contact: bool, may_access: bool = False) -> ParticipantUpdateResult:
    """Führt den Abgleich aus: neue Personen anlegen, bestehende aktualisieren (Verlauf ``import``),
    «unklar»/Fehler überspringen. ``service`` ist die ``ParticipantService``-Instanz (für das Anlegen)."""
    from app.schemas.participant import ParticipantCreate

    columns = tabular_import.resolve_columns(table.headers, UPDATE_COLUMNS, column_map)
    people = _load_existing(db, tenant_id)
    _managed_for(db, tenant_id, people)
    by_email, by_name = _indexes(people)
    created: list[ParticipantRead] = []
    updated_count = unchanged_count = 0
    unclear: list[str] = []
    errors: list[str] = []
    managed_skipped: set[str] = set()
    for index, cells in enumerate(table.rows):
        planned, person, base_values, contact_values = _plan_update_row(
            index, cells, table, columns, by_email, by_name, may_contact=may_contact, may_access=may_access
        )
        if planned is None:
            continue
        label = str(planned.row_number)
        managed_skipped.update(planned.skipped_managed)
        if planned.status == "error":
            errors.append(label)
            continue
        if planned.status == "unclear":
            unclear.append(label)
            continue
        if planned.status == "new":
            try:
                new_person = service.create_participant(db, ParticipantCreate(
                    display_name=planned.display_name, email=planned.email, is_active=True,
                ), tenant_id=tenant_id)
                created.append(ParticipantRead.model_validate(new_person))
            except (HTTPException, ValidationError):
                # Eingabefehler (z. B. ungültige Adresse) vor jedem DB-Zugriff: nichts zurückrollen, sonst
                # gingen frühere, noch nicht festgeschriebene Aktualisierungen dieser Datei verloren.
                errors.append(label)
            except Exception:  # noqa: BLE001 - kaputte Zeile überspringt der Import (best effort)
                db.rollback()
                errors.append(label)
            continue
        if planned.status == "unchanged" or (not base_values and not contact_values):
            unchanged_count += 1
            continue
        try:
            with db.begin_nested():
                if base_values:
                    from app.schemas.participant import ParticipantUpdate

                    service.update_participant(db, person.id, ParticipantUpdate(**base_values), tenant_id=tenant_id, actor=actor, commit=False, source="import")
                if contact_values:
                    person_contact_service.update(db, tenant_id=tenant_id, user_id=person.id, values=contact_values, actor=actor, source="import", commit=False)
            updated_count += 1
        except Exception:  # noqa: BLE001 - Zeile überspringen, Rest importieren
            errors.append(label)
    db.commit()
    return ParticipantUpdateResult(
        created=created, updated_count=updated_count, unchanged_count=unchanged_count, unclear=unclear,
        errors=errors, managed_fields_skipped=sorted(managed_skipped),
    )
