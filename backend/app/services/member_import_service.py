"""Mitglieder über den Assistenten: Vorschau mit Dubletten und geprüfte Übernahme (hocX 1.20 I8, Entscheid E5).

Konzept ``release-1.19/assistent-import-KONZEPT.md`` (I8, 2.3–2.6). Eine Tabelle (CSV/Excel, nie ein Bild) wird
lokal gelesen (``tabular_import``); jede Zeile wird mit den Personen der Organisation abgeglichen:

- **neu** - keine passende Person: wird angelegt (Name, Vor-/Nachname, Übername, E-Mail, Eintritt, mit Recht die
  Kontaktfelder);
- **aktualisieren** / **unverändert** - genau eine Person passt (E-Mail und Name, sonst eindeutiger Name, wie
  ``participant_update_import``): geänderte Felder werden gezeigt, leere Zellen ändern nichts;
- **unklar** - mehrere Personen passen (Geschwister mit derselben E-Mail, gleiche Namen) oder E-Mail und Name
  widersprechen sich: standardmässig ausgelassen, die Person wählt eine der Personen oder «neu anlegen»;
- **ähnlich** - ein bestehender Name ist bis auf Gross-/Kleinschreibung, Akzente, Satzzeichen oder die Reihenfolge
  gleich («Muster Anna» = «Anna Muster»): standardmässig ausgelassen (Dubletten-Vorschau), Wahl wie bei «unklar»;
- **doppelt in der Datei** - dieselbe Person steht weiter oben schon: ausgelassen;
- **Fehler** - fehlender Name, ungültige Werte: ausgelassen (Teilimport nach ausdrücklicher Wahl im Dock).

Von hitobito geführte Felder einer verknüpften Person («Verwaltet über …») werden nie überschrieben, die Login-
Adresse einer Person mit Login ändert nur der Bestätigungsweg. **Kontaktfelder** (Adresse, Telefon, Geburtsdatum)
nur mit ``participants.contact_details`` **und** zweitem Faktor der Sitzung (``can_see_contact_details``); ohne sie
werden die Spalten erkannt, aber weder gezeigt noch übernommen.

Übernommen wird nur über ``apply``: ein gewöhnlicher Aufruf der Person (``participants.manage``) mit derselben Datei
und ihren Entscheiden je Zeile - hocX plant jede Zeile erneut und lässt nur Entscheide zu, die es selbst anbietet
(eine «Person wählen» nur unter den eigenen Kandidaten der Zeile). Jeder Import ist ein Stapel (``import_batch``,
Ziel ``participant``): angelegte Personen tragen ``app_user.import_batch_id``, jede Änderung steht mit altem Wert
in ``import_batch_change`` - beides nur für «Rückgängig» (30 Tage, ``member_import_batch_service``). Audit ohne
Personendaten (nur Zahlen). Nichts davon wird gespeichert, bevor die Person bestätigt; die Datei nie.
"""
from __future__ import annotations

import logging
import unicodedata
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.models import ImportBatch, ImportBatchChange, Participant, Tenant
from app.services import person_contact_service, tabular_import
from app.services import participant_update_import as pui
from app.services.audit_service import AuditService
from app.services.tabular_import import TabularData

_logger = logging.getLogger(__name__)
audit = AuditService()

FIELDS: tuple[str, ...] = tuple(pui.UPDATE_COLUMNS)
CONTACT_FIELDS: tuple[str, ...] = pui.CONTACT_FIELDS
VALUE_MAX_CHARS = 200
MAX_CANDIDATES = 3
SOURCES = ("assistant", "file")

STATUS_NEW = "new"
STATUS_UPDATE = "update"
STATUS_UNCHANGED = "unchanged"
STATUS_UNCLEAR = "unclear"
STATUS_SIMILAR = "similar"
STATUS_FILE_DUPLICATE = "file_duplicate"
STATUS_ERROR = "error"

ACTION_CREATE = "create"
ACTION_UPDATE = "update"
ACTION_SKIP = "skip"
ACTION_MATCH = "match:"  # + public_id einer Kandidatin der Zeile


class DecisionError(ValueError):
    """Ungültige Entscheide (Form), nicht: ein Entscheid, den die Zeile nicht mehr anbietet (der wird ausgelassen)."""


# ── Spalten ───────────────────────────────────────────────────────────────────────────────────


@dataclass
class Columns:
    """Zielfeld → Spaltenkopf (je Feld höchstens eine Spalte, je Spalte höchstens ein Feld) und woher die Zuordnung
    stammt (``rule`` = Spaltentitel, ``ai`` = KI-Deutung, ``user`` = von der Person gewählt)."""

    by_field: dict[str, str]
    source: dict[str, str]

    def resolved(self) -> dict[str, list[str]]:
        return {name: [header] for name, header in self.by_field.items()}


def rule_columns(headers: list[str]) -> dict[str, str]:
    """Zuordnung aus den bekannten Spaltentiteln (vier Sprachen, ``UPDATE_COLUMNS``): je Feld die erste passende
    Spalte, die noch frei ist."""
    matched = tabular_import.matching_columns(headers, pui.UPDATE_COLUMNS)
    result: dict[str, str] = {}
    used: set[str] = set()
    for name in FIELDS:
        for header in matched.get(name, ()):
            if header not in used:
                result[name] = header
                used.add(header)
                break
    return result


def resolve_columns(headers: list[str], *, column_map: dict[str, str] | None, ai_roles: dict[int, str] | None = None) -> Columns:
    """``column_map`` (Feld → Kopf) ist die vollständige Wahl der Person und gilt allein; sonst die Regeln, ergänzt
    um die KI-Deutung (nur für Spalten und Felder, die die Regeln offen liessen)."""
    known = set(headers)
    if column_map is not None:
        by_field: dict[str, str] = {}
        used: set[str] = set()
        for name in FIELDS:
            header = column_map.get(name)
            if header in known and header not in used:
                by_field[name] = header
                used.add(header)
        return Columns(by_field=by_field, source={name: "user" for name in by_field})
    by_field = rule_columns(headers)
    source = {name: "rule" for name in by_field}
    used = set(by_field.values())
    for index, role in sorted((ai_roles or {}).items()):
        if role not in FIELDS or role in by_field or not 0 <= index < len(headers) or headers[index] in used:
            continue
        by_field[role] = headers[index]
        source[role] = "ai"
        used.add(headers[index])
    return Columns(by_field=by_field, source=source)


# ── Dubletten ─────────────────────────────────────────────────────────────────────────────────


def name_key(value: str | None) -> str:
    """Vergleichsschlüssel für «ähnlich»: ohne Akzente, Gross-/Kleinschreibung, Satzzeichen und Reihenfolge der
    Wörter («Müller-Bach, Anna» = «anna muller bach»)."""
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(char for char in text if not unicodedata.combining(char)).casefold()
    words = "".join(char if char.isalnum() else " " for char in text).split()
    return " ".join(sorted(words))


@dataclass
class _People:
    people: list[pui._Existing]
    by_email: dict[str, list[pui._Existing]]
    by_name: dict[str, list[pui._Existing]]
    by_key: dict[str, list[pui._Existing]]
    managed_source: dict[int, str]
    by_public_id: dict[str, pui._Existing]


def _load_people(db: Session, tenant_id: int) -> _People:
    from app.services.connections.hitobito import ownership

    people = pui._load_existing(db, tenant_id)
    managed = ownership.managed_for(db, tenant_id, [person.id for person in people])
    contact_managed = ownership.managed_contact_fields_for(db, tenant_id, managed)
    for person in people:
        if person.id in managed:
            person.managed = set(ownership.MANAGED_FIELDS) | set(contact_managed.get(person.id, []))
    by_email, by_name = pui._indexes(people)
    by_key: dict[str, list[pui._Existing]] = {}
    for person in people:
        keys = {name_key(person.display_name), name_key(" ".join(part for part in (person.first_name, person.last_name) if part))}
        for key in keys - {""}:
            by_key.setdefault(key, []).append(person)
    return _People(
        people=people, by_email=by_email, by_name=by_name, by_key=by_key,
        managed_source={person_id: entry.source_name for person_id, entry in managed.items()},
        by_public_id={str(person.public_id): person for person in people},
    )


def _match(values: pui.RowValues, people: _People) -> tuple[str, list[pui._Existing]]:
    """Wie ``participant_update_import._match`` (nie geraten), dazu die Kandidaten für «unklar» und «ähnlich»."""
    name, email = values.display_name, values.email
    if email:
        found = people.by_email.get(email.strip().lower(), [])
        if len(found) > 1:
            return STATUS_UNCLEAR, found[:MAX_CANDIDATES]
        if len(found) == 1:
            if found[0].display_name.strip().lower() == name.strip().lower():
                return "match", found
            return STATUS_UNCLEAR, found
    found = people.by_name.get(name.strip().lower(), [])
    if len(found) > 1:
        return STATUS_UNCLEAR, found[:MAX_CANDIDATES]
    if len(found) == 1:
        return "match", found
    keys = {name_key(name), name_key(" ".join(part for part in (values.first_name, values.last_name) if part))} - {""}
    similar: list[pui._Existing] = []
    for key in sorted(keys):
        for person in people.by_key.get(key, []):
            if person not in similar:
                similar.append(person)
    if similar:
        return STATUS_SIMILAR, similar[:MAX_CANDIDATES]
    return STATUS_NEW, []


# ── Zeilen planen ─────────────────────────────────────────────────────────────────────────────


@dataclass
class Candidate:
    person: pui._Existing
    planned: pui.PlannedChanges


@dataclass
class PlannedRow:
    row_number: int
    status: str
    display_name: str
    email: str | None
    values: pui.RowValues | None = None
    person: pui._Existing | None = None
    planned: pui.PlannedChanges | None = None
    create_values: dict[str, Any] = field(default_factory=dict)
    create_contact: dict[str, Any] = field(default_factory=dict)
    candidates: list[Candidate] = field(default_factory=list)
    error_code: str | None = None
    duplicate_of: int | None = None

    @property
    def default_action(self) -> str:
        if self.status == STATUS_NEW:
            return ACTION_CREATE
        if self.status == STATUS_UPDATE:
            return ACTION_UPDATE
        return ACTION_SKIP

    def actions(self) -> list[str]:
        if self.status == STATUS_NEW:
            return [ACTION_CREATE, ACTION_SKIP]
        if self.status == STATUS_UPDATE:
            return [ACTION_UPDATE, ACTION_SKIP]
        if self.status in (STATUS_UNCLEAR, STATUS_SIMILAR):
            choices = [ACTION_SKIP]
            if self.create_values:
                choices.append(ACTION_CREATE)
            choices += [ACTION_MATCH + str(candidate.person.public_id) for candidate in self.candidates if not candidate.planned.error_code]
            return choices
        return [ACTION_SKIP]


def _plan_create(values: pui.RowValues, *, may_contact: bool) -> tuple[str | None, dict[str, Any], dict[str, Any]]:
    """Werte einer neuen Person prüfen. Rückgabe: (Fehlercode, Personenfelder, Kontaktfelder inkl. Übername)."""
    from app.notifications import account as account_notifications
    from app.services.participant_service import _parse_joined_at

    base: dict[str, Any] = {"display_name": values.display_name}
    for name in ("first_name", "last_name"):
        text = getattr(values, name)
        if text:
            base[name] = text
    if values.email:
        if not account_notifications.is_single_address(values.email.strip()):
            return "emailInvalid", {}, {}
        base["email"] = values.email.strip()
    if values.joined_raw:
        try:
            base["joined_at"] = _parse_joined_at(values.joined_raw)
        except ValueError:
            return "joinedAtInvalid", {}, {}
    contact: dict[str, Any] = {}
    for name in ("nickname", *CONTACT_FIELDS):
        raw = values.value(name)
        if raw is None or (name != "nickname" and not may_contact):
            continue
        try:
            normalized = person_contact_service.normalize({name: pui.contact_input(name, raw)})[name]
        except person_contact_service.ContactValueError:
            return "valueInvalid", {}, {}
        if normalized is not None:
            contact[name] = normalized
    return None, base, contact


def plan_rows(table: TabularData, columns: Columns, people: _People, *, may_contact: bool) -> list[PlannedRow]:
    resolved = columns.resolved()
    seen: dict[tuple[str, str], int] = {}
    rows: list[PlannedRow] = []
    for index, cells in enumerate(table.rows):
        values = pui.row_values(index, cells, table, resolved)
        if values is None:
            continue
        row = PlannedRow(row_number=values.row_number, status=STATUS_NEW, display_name=values.display_name, email=values.email,
                         values=values)
        rows.append(row)
        texts = [text for text in values.by_header.values() if text]
        if any("\x00" in text for text in texts):
            row.status, row.error_code = STATUS_ERROR, "invalidCharacters"
            continue
        if not values.display_name:
            row.status, row.error_code = STATUS_ERROR, "nameMissing"
            continue
        if any(len(text) > VALUE_MAX_CHARS for text in (values.display_name, values.first_name, values.last_name, values.email) if text):
            row.status, row.error_code = STATUS_ERROR, "valueTooLong"
            continue
        # Doppelt in der Datei: gleicher Name (Schlüssel) und gleiche E-Mail wie eine Zeile weiter oben
        key = (name_key(values.display_name), (values.email or "").strip().lower())
        if key in seen:
            row.status, row.duplicate_of = STATUS_FILE_DUPLICATE, seen[key]
            continue
        seen[key] = row.row_number
        kind, found = _match(values, people)
        if kind == "match":
            person = found[0]
            planned = pui.plan_changes(person, values, may_contact=may_contact)
            if planned.error_code:
                row.status, row.error_code = STATUS_ERROR, planned.error_code
                continue
            row.person, row.planned = person, planned
            row.status = STATUS_UPDATE if planned.changes else STATUS_UNCHANGED
            continue
        error, base, contact = _plan_create(values, may_contact=may_contact)
        if kind == STATUS_NEW:
            if error:
                row.status, row.error_code = STATUS_ERROR, error
                continue
            row.create_values, row.create_contact = base, contact
            continue
        row.status = kind
        if not error:
            row.create_values, row.create_contact = base, contact
        row.candidates = [Candidate(person=person, planned=pui.plan_changes(person, values, may_contact=may_contact)) for person in found]
    return rows


# ── Vorschau ──────────────────────────────────────────────────────────────────────────────────


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def _changes(planned: pui.PlannedChanges | None) -> list[dict]:
    return [change.model_dump() for change in (planned.changes if planned else [])]


def _create_changes(row: PlannedRow) -> list[dict]:
    merged = {**row.create_values, **row.create_contact}
    return [{"field": name, "old": None, "new": _text(merged[name])} for name in FIELDS if merged.get(name) is not None]


def row_preview(row: PlannedRow, people: _People) -> dict:
    person = row.person
    return {
        "row_number": row.row_number,
        "status": row.status,
        "display_name": row.display_name,
        "email": row.email,
        "person_id": str(person.public_id) if person else None,
        "person_name": person.display_name if person else None,
        "changes": _create_changes(row) if row.status == STATUS_NEW else _changes(row.planned),
        "skipped_managed": sorted(set(row.planned.skipped_managed)) if row.planned else [],
        "managed_source": people.managed_source.get(person.id) if person else None,
        "candidates": [
            {
                "id": str(candidate.person.public_id), "display_name": candidate.person.display_name, "email": candidate.person.email,
                "joined_at": candidate.person.joined_at, "managed_source": people.managed_source.get(candidate.person.id),
                "changes": _changes(candidate.planned), "skipped_managed": sorted(set(candidate.planned.skipped_managed)),
                "error_code": candidate.planned.error_code,
            }
            for candidate in row.candidates
        ],
        "can_create": bool(row.create_values),
        "error_code": row.error_code,
        "duplicate_of": row.duplicate_of,
        "default_action": row.default_action,
        "actions": row.actions(),
    }


def preview(db: Session, user: CurrentUser, table: TabularData, columns: Columns) -> dict:
    """Vorschau ohne Schreiben: Spalten, Zeilen mit Status und Entscheidungsmöglichkeiten, Zahlen."""
    from app.services.person_contact_service import can_see_contact_details

    may_contact = can_see_contact_details(user)
    people = _load_people(db, user.current_tenant_id)
    rows = plan_rows(table, columns, people, may_contact=may_contact)
    by_header = {header: name for name, header in columns.by_field.items()}
    column_list = []
    for index, header in enumerate(table.headers):
        name = by_header.get(header)
        column_list.append({
            "index": index, "header": header, "field": name, "source": columns.source.get(name) if name else None,
            # Kontaktspalte ohne Recht + zweiten Faktor: erkannt, aber nie gezeigt oder übernommen
            "ignored": bool(name in CONTACT_FIELDS and not may_contact),
        })
    counts = {status: 0 for status in (STATUS_NEW, STATUS_UPDATE, STATUS_UNCHANGED, STATUS_UNCLEAR, STATUS_SIMILAR, STATUS_FILE_DUPLICATE, STATUS_ERROR)}
    for row in rows:
        counts[row.status] += 1
    return {
        "format": table.format,
        "header_row": table.header_row,
        "columns": column_list,
        "column_map": dict(columns.by_field),
        "fields": list(FIELDS),
        "contact_fields": list(CONTACT_FIELDS),
        "may_contact": may_contact,
        "rows": [row_preview(row, people) for row in rows],
        "counts": counts,
        "total": len(rows),
    }


# ── Übernehmen ────────────────────────────────────────────────────────────────────────────────


def parse_decisions(raw: Any) -> dict[int, str]:
    """``{"<Zeilennummer>": "create"|"update"|"skip"|"match:<id>"}``; Form prüfen, Inhalt prüft ``apply``."""
    if raw is None:
        return {}
    if not isinstance(raw, dict) or len(raw) > tabular_import.MAX_TOTAL_CHARS:
        raise DecisionError("decisions")
    result: dict[int, str] = {}
    for key, value in raw.items():
        if not str(key).isascii() or not str(key).isdigit() or len(str(key)) > 7 or not isinstance(value, str) or len(value) > 64:
            raise DecisionError("decisions")
        if value not in (ACTION_CREATE, ACTION_UPDATE, ACTION_SKIP) and not value.startswith(ACTION_MATCH):
            raise DecisionError("decisions")
        if value.startswith(ACTION_MATCH):
            try:
                uuid.UUID(value[len(ACTION_MATCH):])
            except ValueError as exc:
                raise DecisionError("decisions") from exc
        result[int(key)] = value
    return result


@dataclass
class ApplyResult:
    batch: ImportBatch | None
    created: list[Participant] = field(default_factory=list)
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    errors: list[int] = field(default_factory=list)
    managed_skipped: set[str] = field(default_factory=set)


@contextmanager
def _savepoint(db: Session):
    """Savepoint je Zeile (ohne verschachtelten Kontextmanager der Session: ein Commit der äusseren Transaktion
    zwischendurch, etwa nach ``prepare_import``, darf das Freigeben nicht stören)."""
    savepoint = db.begin_nested()
    try:
        yield
        db.flush()
    except Exception:
        if savepoint.is_active:
            savepoint.rollback()
        raise
    if savepoint.is_active:
        savepoint.commit()


def _journal(db: Session, batch: ImportBatch, person_id: int, changes: list[tuple[str, Any, Any]]) -> None:
    for name, old, new in changes:
        db.add(ImportBatchChange(tenant_id=batch.tenant_id, batch_id=batch.id, user_id=person_id, field=name,
                                 old_value=_text(old), new_value=_text(new)))


def _apply_update(db: Session, service, user: CurrentUser, batch: ImportBatch, person: pui._Existing, planned: pui.PlannedChanges) -> None:
    from app.schemas.participant import ParticipantUpdate

    tenant_id = user.current_tenant_id
    old = {change.field: change.old for change in planned.changes}
    changes: list[tuple[str, Any, Any]] = []
    with _savepoint(db):
        if planned.base_values:
            service.update_participant(db, person.id, ParticipantUpdate(**planned.base_values), tenant_id=tenant_id, actor=user,
                                       commit=False, source="import")
            changes += [(name, old.get(name), value) for name, value in planned.base_values.items()]
        if planned.contact_values:
            current_country = person.contact.country if person.contact is not None else None
            changed = person_contact_service.update(db, tenant_id=tenant_id, user_id=person.id, values=planned.contact_values,
                                                    actor=user, source="import", commit=False)
            for name in changed:
                if name == "country":
                    changes.append(("country", current_country, "CH" if current_country is None else current_country))
                elif name in planned.contact_values:
                    changes.append((name, old.get(name), planned.contact_values[name]))
        db.flush()
        _journal(db, batch, person.id, changes)
        db.flush()


def _apply_create(db: Session, user: CurrentUser, batch: ImportBatch, row: PlannedRow, language: str) -> Participant:
    from app.services import role_service

    tenant_id = user.current_tenant_id
    with _savepoint(db):
        person = Participant(tenant_id=tenant_id, login_enabled=False, preferred_language=language, is_active=True,
                             import_batch_id=batch.id, **row.create_values)
        db.add(person)
        db.flush()
        role_service.assign_default_role(db, person)
        if row.create_contact:
            person_contact_service.update(db, tenant_id=tenant_id, user_id=person.id, values=row.create_contact, actor=user,
                                          source="import", commit=False)
        db.flush()
    return person


def apply(db: Session, service, user: CurrentUser, table: TabularData, columns: Columns, decisions: dict[int, str], *,
          source: str) -> ApplyResult:
    """Führt die Entscheide aus (je Zeile ein Savepoint: eine kaputte Zeile verhindert die übrigen nicht); committet.
    Zeilen ohne Entscheid bekommen die Vorgabe der Vorschau; ein Entscheid, den die Zeile (inzwischen) nicht anbietet,
    wird ausgelassen. ``service`` ist die ``ParticipantService``-Instanz."""
    from app.core.error_log import record_system_error
    from app.services.participant_service import _import_language
    from app.services.person_contact_service import can_see_contact_details

    if source not in SOURCES:
        raise ValueError("source")
    tenant_id = user.current_tenant_id
    # Doppelt abgeschickt (wie import_rows, F-375): Mandantenzeile sperren, bevor die Personen gelesen werden
    db.execute(select(Tenant.id).where(Tenant.id == tenant_id).with_for_update())
    may_contact = can_see_contact_details(user)
    people = _load_people(db, tenant_id)
    rows = plan_rows(table, columns, people, may_contact=may_contact)
    batch = ImportBatch(tenant_id=tenant_id, target="participant", source=source, created_by=user.user_id)
    db.add(batch)
    db.flush()
    language = _import_language(db, tenant_id)
    result = ApplyResult(batch=batch)
    failures: list[Exception] = []
    for row in rows:
        action = decisions.get(row.row_number, row.default_action)
        if action not in row.actions():
            action = ACTION_SKIP
        if row.status == STATUS_UNCHANGED:
            result.unchanged += 1
            continue
        if action == ACTION_SKIP:
            if row.status == STATUS_ERROR:
                result.errors.append(row.row_number)
            else:
                result.skipped += 1
            continue
        try:
            if action == ACTION_CREATE:
                result.created.append(_apply_create(db, user, batch, row, language))
            elif action == ACTION_UPDATE:
                result.managed_skipped.update(row.planned.skipped_managed)
                if row.planned.changes:
                    _apply_update(db, service, user, batch, row.person, row.planned)
                    result.updated += 1
            else:
                chosen = next(candidate for candidate in row.candidates if ACTION_MATCH + str(candidate.person.public_id) == action)
                result.managed_skipped.update(chosen.planned.skipped_managed)
                if chosen.planned.changes:
                    _apply_update(db, service, user, batch, chosen.person, chosen.planned)
                    result.updated += 1
                else:
                    result.unchanged += 1
        except Exception as exc:  # noqa: BLE001 - kaputte Zeile auslassen, Rest übernehmen (Teilimport)
            # Keine Werte ins Log (SECURITY-RULES 4.3), nur die Zeilennummer; der Fehler ins Fehlerprotokoll nach dem Commit
            _logger.warning("Mitglieder-Import: Zeile %s nicht übernommen (%s)", row.row_number, type(exc).__name__)
            failures.append(exc)
            result.errors.append(row.row_number)
    batch.created_count = len(result.created)
    batch.updated_count = result.updated
    batch.skipped_count = result.skipped + len(result.errors)
    batch_ref: str | None = str(batch.public_id)
    entity_id: int | None = batch.id
    if not result.created and not result.updated:
        # Ohne Wirkung kein Stapel (nichts rückgängig zu machen; die Liste bleibt übersichtlich), das Audit bleibt
        db.delete(batch)
        db.flush()
        result.batch, batch_ref, entity_id = None, None, None
    audit.log(
        db, action="participant.imported", actor=user, entity_type="import_batch", entity_id=entity_id, commit=False,
        details={"batch_id": batch_ref, "source": source, "format": table.format, "created": len(result.created),
                 "updated": result.updated, "unchanged": result.unchanged, "skipped": result.skipped, "errors": len(result.errors),
                 "managed_skipped": len(result.managed_skipped)},
    )
    db.commit()
    for exc in failures:
        record_system_error(db, exc=exc, tenant_id=tenant_id)
    return result
