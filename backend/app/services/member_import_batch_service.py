"""Import-Stapel der Mitglieder: auflisten, rückgängig machen, aufräumen (hocX 1.20 I8, wie Termine E7).

- Ein Mitglieder-Import ist ein Stapel (``import_batch``, Ziel ``participant``). Angelegte Personen tragen
  ``app_user.import_batch_id``; jede Änderung an einer bestehenden Person steht mit altem und neuem Wert in
  ``import_batch_change``.
- **Rückgängig** höchstens ``UNDO_DAYS`` nach dem Import, einmal je Stapel, mit ``participants.manage``:
  - angelegte Personen werden gelöscht, wenn sie seither **nicht verändert** (``updated_at`` = ``created_at``,
    keine Kontaktänderung ausser durch den Import), **ohne Login** und **nicht verknüpft** sind (kein Fremdschlüssel
    ausser den automatischen Bezügen, keine Listen-Zelle); die übrigen bleiben und werden genannt;
  - geänderte Felder bekommen den alten Wert zurück, wenn sie seither **unverändert** sind (aktueller Wert = Wert des
    Imports) und nicht inzwischen von hitobito geführt werden; Kontaktfelder nur mit Kontaktdaten-Recht + zweitem Faktor.
- Die alten Werte in ``import_batch_change`` werden nach «Rückgängig» bzw. nach Ablauf der Frist gelöscht
  (``purge_expired``, im täglichen Job ``contact_history_purge``).
- Audit ``participant.import_undone`` mit Stapel und Zahlen, ohne Personendaten.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import delete, or_, select, text
from sqlalchemy.orm import Session

from app.models import AppUser, ImportBatch, ImportBatchChange, Participant, PersonContact, PersonContactChange
from app.services.audit_service import AuditService

if TYPE_CHECKING:
    from app.core.security import CurrentUser

UNDO_DAYS = 30
MAX_LISTED_BATCHES = 50
MAX_LISTED_KEPT = 50
TARGET = "participant"
BASE_FIELDS = ("first_name", "last_name", "display_name", "email", "joined_at")

# Bezüge auf eine Person, die beim Anlegen über den Import entstehen (Kontaktdaten und ihr Verlauf, das Journal dieses
# Imports). Rollen zählen gesondert: nur die eine Standardrolle ist automatisch (``_extra_roles``)
_AUTOMATIC_REFERENCES = {
    ("user_role", "user_id"), ("person_contact", "user_id"), ("person_contact_change", "user_id"),
    ("import_batch_change", "user_id"),
}
# Kontaktänderungen nach so langer Zeit nach dem Import stammen nicht mehr vom Import selbst (der läuft in einer Transaktion)
_IMPORT_WINDOW = timedelta(minutes=15)
# Personen-Verweise in JSON ohne Fremdschlüssel (wie beim Termin-Undo): Listen-Zellen, Protokoll-Blöcke (Anwesenheit,
# Formulare), Vorlagen-Blöcke, Tabellen-Schnappschüsse - an jeder Tiefe, als interne Zahl oder public_id
_JSON_REFERENCE_SOURCES = (
    ("list_entry", "values_json"),
    ("protocol_element_block", "configuration_snapshot_json"),
    ("template_element_block", "configuration_override_json"),
    ("table_snapshot", "snapshot_json"),
)
_JSON_REFERENCE_KEYS = ("participant_id", "participant_ids", "template_participant_id", "template_participant_ids")
_JSON_REFERENCE_PATH = "strict $.** ? (@.type() == \"object\")"

audit = AuditService()


class BatchUndoRefused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def _status(batch: ImportBatch, now: datetime) -> str:
    if batch.undone_at is not None:
        return "undone"
    if now - batch.created_at > timedelta(days=UNDO_DAYS):
        return "expired"
    return "active"


def list_batches(db: Session, user: CurrentUser) -> list[dict]:
    now = datetime.now(UTC)
    rows = db.execute(
        select(ImportBatch, AppUser.display_name)
        .outerjoin(AppUser, AppUser.id == ImportBatch.created_by)
        .where(ImportBatch.tenant_id == user.current_tenant_id, ImportBatch.target == TARGET)
        .order_by(ImportBatch.created_at.desc(), ImportBatch.id.desc())
        .limit(MAX_LISTED_BATCHES)
    ).all()
    return [
        {
            "id": batch.public_id, "created_at": batch.created_at, "created_by_name": name, "source": batch.source,
            "created_count": batch.created_count, "updated_count": batch.updated_count, "skipped_count": batch.skipped_count,
            "status": _status(batch, now), "undone_at": batch.undone_at, "undone_count": batch.undone_count,
            "kept_count": batch.kept_count, "undo_until": batch.created_at + timedelta(days=UNDO_DAYS),
        }
        for batch, name in rows
    ]


def get_batch(db: Session, user: CurrentUser, batch_public_id: uuid.UUID, *, for_update: bool = False) -> ImportBatch | None:
    query = select(ImportBatch).where(
        ImportBatch.public_id == batch_public_id, ImportBatch.tenant_id == user.current_tenant_id, ImportBatch.target == TARGET,
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    return db.scalar(query)


def linked_person_ids(db: Session, tenant_id: int, person_ids: list[int]) -> set[int]:
    """Personen aus ``person_ids`` mit Bezügen, die jemand gesetzt hat: alle Fremdschlüssel auf ``app_user`` aus dem
    Katalog (neue Tabellen zählen automatisch mit), ausser den automatischen; dazu Verweise in JSON ohne Fremdschlüssel
    (Listen-Zellen, Protokoll-Anwesenheit, Vorlagen-Blöcke, Schnappschüsse, ``_json_referenced``)."""
    if not person_ids:
        return set()
    linked: set[int] = set()
    references = db.execute(text(
        """
        SELECT c.conrelid::regclass::text AS table_name, a.attname AS column_name, quote_ident(a.attname) AS quoted_column
        FROM pg_constraint c
        CROSS JOIN LATERAL unnest(c.conkey, c.confkey) AS k(local_attnum, ref_attnum)
        JOIN pg_attribute ra ON ra.attrelid = c.confrelid AND ra.attnum = k.ref_attnum AND ra.attname = 'id'
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.local_attnum
        WHERE c.contype = 'f' AND c.confrelid = 'public.app_user'::regclass
        """
    )).all()
    for table_name, column_name, quoted_column in references:
        if (table_name, column_name) in _AUTOMATIC_REFERENCES:
            continue
        found = db.scalars(
            text(f"SELECT DISTINCT {quoted_column} FROM {table_name} WHERE {quoted_column} = ANY(:ids)"),  # sql-ok: Bezeichner aus dem Systemkatalog, Werte gebunden
            {"ids": person_ids},
        ).all()
        linked.update(int(value) for value in found if value is not None)
    linked.update(_json_referenced(db, person_ids))
    return linked


def _json_referenced(db: Session, person_ids: list[int]) -> set[int]:
    rows = db.execute(select(Participant.id, Participant.public_id).where(Participant.id.in_(person_ids))).all()
    by_text = {str(person_id): person_id for person_id, _public in rows}
    by_text.update({str(public_id).lower(): person_id for person_id, public_id in rows})
    keys = ", ".join(f"'{key}'" for key in _JSON_REFERENCE_KEYS)
    found: set[int] = set()
    for table_name, column in _JSON_REFERENCE_SOURCES:
        values = db.scalars(text(  # sql-ok: feste Tabellen-/Spaltennamen, Schlüssel und Pfad aus diesem Modul, Werte gebunden
            f"SELECT DISTINCT lower(v.value #>> '{{}}') FROM {table_name} t "  # sql-ok: feste Tabellen- und Spaltennamen
            f"CROSS JOIN LATERAL jsonb_path_query(t.{column}, '{_JSON_REFERENCE_PATH}') AS o(value) "  # sql-ok: feste Spalte und Pfad
            f"CROSS JOIN LATERAL unnest(ARRAY[{keys}]) AS k(key) "  # sql-ok: feste Schlüssel
            "CROSS JOIN LATERAL jsonb_array_elements(CASE WHEN jsonb_typeof(o.value -> k.key) = 'array' THEN o.value -> k.key "
            "ELSE jsonb_build_array(o.value -> k.key) END) AS v(value) "
            "WHERE o.value ? k.key AND lower(v.value #>> '{}') = ANY(:ids)"
        ), {"ids": list(by_text)}).all()
        found.update(by_text[value] for value in values if value in by_text)
    return found


def _extra_roles(db: Session, tenant_id: int, person_ids: list[int]) -> set[int]:
    """Personen mit mehr als der einen Standardrolle des Imports (jemand hat seither eine Rolle zugeteilt)."""
    if not person_ids:
        return set()
    return set(db.scalars(text(
        "SELECT user_id FROM user_role WHERE tenant_id = :t AND user_id = ANY(:ids) GROUP BY user_id HAVING count(*) > 1"
    ), {"t": tenant_id, "ids": person_ids}).all())


def forget_fields(db: Session, tenant_id: int, user_id: int, fields: list[str]) -> int:
    """Löschbegehren bzw. Austrittsfrist (``person_contact_service``): gemerkte alte/neue Werte dieser Felder mitlöschen."""
    result = db.execute(delete(ImportBatchChange).where(
        ImportBatchChange.tenant_id == tenant_id, ImportBatchChange.user_id == user_id, ImportBatchChange.field.in_(fields),
    ))
    return int(result.rowcount or 0)


@dataclass
class UndoPlan:
    deletable: list[Participant] = field(default_factory=list)
    kept_people: list[tuple[Participant, str]] = field(default_factory=list)  # (Person, Grund: changed|linked|login)
    restorable: list[ImportBatchChange] = field(default_factory=list)
    kept_fields: list[tuple[ImportBatchChange, str]] = field(default_factory=list)  # Grund: changed|managed|rights|login


def _current_value(person: Participant, contact: PersonContact | None, name: str) -> str | None:
    if name in BASE_FIELDS:
        value = getattr(person, name)
    elif name == "nickname":
        value = person.nickname
    else:
        value = getattr(contact, name) if contact is not None else None
    if value is None:
        return None
    return value.isoformat() if isinstance(value, date) else str(value)


def _plan(db: Session, user: CurrentUser, batch: ImportBatch, *, for_update: bool) -> UndoPlan:
    from app.services.connections.hitobito import ownership
    from app.services.person_contact_service import can_see_contact_details

    tenant_id = batch.tenant_id
    plan = UndoPlan()
    query = select(Participant).where(Participant.tenant_id == tenant_id, Participant.import_batch_id == batch.id).order_by(Participant.id)
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    created = list(db.scalars(query).all())
    created_ids = [person.id for person in created]
    linked = linked_person_ids(db, tenant_id, created_ids)
    # Kontaktdaten, die nach dem Import jemand anders als der Import geändert hat
    touched = set(db.scalars(
        select(PersonContactChange.user_id).where(
            PersonContactChange.tenant_id == tenant_id, PersonContactChange.user_id.in_(created_ids or [0]),
            or_(PersonContactChange.source != "import", PersonContactChange.changed_at > batch.created_at + _IMPORT_WINDOW),
        )
    ).all()) | _extra_roles(db, tenant_id, created_ids)
    for person in created:
        if person.login_enabled:
            plan.kept_people.append((person, "login"))
        elif person.updated_at != person.created_at or person.id in touched:
            plan.kept_people.append((person, "changed"))
        elif person.id in linked:
            plan.kept_people.append((person, "linked"))
        else:
            plan.deletable.append(person)
    deleted = {person.id for person in plan.deletable}
    changes = list(db.scalars(
        select(ImportBatchChange).where(ImportBatchChange.tenant_id == tenant_id, ImportBatchChange.batch_id == batch.id)
        .order_by(ImportBatchChange.user_id, ImportBatchChange.id)
    ).all())
    people_ids = sorted({change.user_id for change in changes} - deleted)
    people = {person.id: person for person in db.scalars(select(Participant).where(
        Participant.tenant_id == tenant_id, Participant.id.in_(people_ids or [0]))).all()}
    contacts = {row.user_id: row for row in db.scalars(select(PersonContact).where(
        PersonContact.tenant_id == tenant_id, PersonContact.user_id.in_(people_ids or [0]))).all()}
    managed = ownership.managed_for(db, tenant_id, people_ids)
    contact_managed = ownership.managed_contact_fields_for(db, tenant_id, managed)
    may_contact = can_see_contact_details(user)
    for change in changes:
        if change.user_id in deleted:
            continue
        person = people.get(change.user_id)
        if person is None:
            continue
        if change.field in BASE_FIELDS and person.id in managed and change.field in ownership.MANAGED_FIELDS:
            plan.kept_fields.append((change, "managed"))
        elif change.field in contact_managed.get(person.id, []):
            plan.kept_fields.append((change, "managed"))
        elif change.field == "email" and person.login_enabled:
            plan.kept_fields.append((change, "login"))
        elif change.field not in (*BASE_FIELDS, "nickname") and not may_contact:
            plan.kept_fields.append((change, "rights"))
        elif _current_value(person, contacts.get(person.id), change.field) != change.new_value:
            plan.kept_fields.append((change, "changed"))
        else:
            plan.restorable.append(change)
    return plan


def _kept_listing(plan: UndoPlan, names: dict[int, str]) -> tuple[list[dict], int]:
    kept = [{"id": person.public_id, "display_name": person.display_name, "field": None, "reason": reason}
            for person, reason in plan.kept_people]
    kept += [{"id": None, "display_name": names.get(change.user_id, ""), "field": change.field, "reason": reason}
             for change, reason in plan.kept_fields]
    return kept[:MAX_LISTED_KEPT], max(0, len(kept) - MAX_LISTED_KEPT)


def _names(db: Session, tenant_id: int, plan: UndoPlan) -> dict[int, str]:
    ids = {change.user_id for change, _reason in plan.kept_fields}
    if not ids:
        return {}
    return dict(db.execute(select(Participant.id, Participant.display_name).where(
        Participant.tenant_id == tenant_id, Participant.id.in_(ids))).all())


def _restored_people(plan: UndoPlan) -> int:
    return len({change.user_id for change in plan.restorable})


def undo_preview(db: Session, user: CurrentUser, batch: ImportBatch) -> dict:
    status = _status(batch, datetime.now(UTC))
    plan = _plan(db, user, batch, for_update=False) if status == "active" else UndoPlan()
    kept, hidden = _kept_listing(plan, _names(db, batch.tenant_id, plan))
    return {
        "status": status, "created_at": batch.created_at, "delete_count": len(plan.deletable),
        "restore_count": _restored_people(plan), "restore_field_count": len(plan.restorable),
        "kept_count": len(plan.kept_people) + len(plan.kept_fields), "kept": kept, "kept_hidden_count": hidden,
    }


def _restore(db: Session, user: CurrentUser, changes: list[ImportBatchChange]) -> None:
    from app.schemas.participant import ParticipantUpdate
    from app.services import person_contact_service
    from app.services.participant_service import ParticipantService

    service = ParticipantService()
    by_person: dict[int, list[ImportBatchChange]] = {}
    for change in changes:
        by_person.setdefault(change.user_id, []).append(change)
    for person_id, items in by_person.items():
        base: dict[str, Any] = {}
        contact: dict[str, Any] = {}
        for change in items:
            value: Any = change.old_value
            if change.field == "joined_at" and value is not None:
                value = date.fromisoformat(value)
            if change.field in BASE_FIELDS:
                base[change.field] = value
            else:
                contact[change.field] = value
        if "display_name" in base and not base["display_name"]:
            base.pop("display_name")
        if base:
            service.update_participant(db, person_id, ParticipantUpdate(**base), tenant_id=user.current_tenant_id, actor=user,
                                       commit=False, source="import")
        if contact:
            person_contact_service.update(db, tenant_id=user.current_tenant_id, user_id=person_id, values=contact, actor=user,
                                          source="import", commit=False)


def undo(db: Session, user: CurrentUser, batch_public_id: uuid.UUID) -> dict:
    """Löscht die unveränderten, unverknüpften angelegten Personen und setzt unveränderte Felder zurück; committet."""
    from app.services.participant_service import ParticipantService

    batch = get_batch(db, user, batch_public_id, for_update=True)
    if batch is None:
        raise LookupError("import batch not found")
    status = _status(batch, datetime.now(UTC))
    if status == "undone":
        raise BatchUndoRefused("import_already_undone")
    if status == "expired":
        raise BatchUndoRefused("import_undo_expired")
    claimed = db.execute(
        text("UPDATE import_batch SET undone_at = now(), undone_by = :u, undone_count = 0, kept_count = 0 "
             "WHERE id = :id AND tenant_id = :t AND undone_at IS NULL RETURNING id"),
        {"u": user.user_id, "id": batch.id, "t": user.current_tenant_id},
    ).scalar()
    if claimed is None:
        raise BatchUndoRefused("import_already_undone")
    db.refresh(batch)
    plan = _plan(db, user, batch, for_update=True)
    kept, hidden = _kept_listing(plan, _names(db, batch.tenant_id, plan))
    _restore(db, user, plan.restorable)
    deleted_ids = [person.public_id for person in plan.deletable]
    restored = _restored_people(plan)
    batch.undone_count = len(deleted_ids)
    batch.kept_count = len(plan.kept_people) + len(plan.kept_fields)
    # Die alten Werte werden nicht mehr gebraucht
    db.execute(delete(ImportBatchChange).where(ImportBatchChange.tenant_id == batch.tenant_id, ImportBatchChange.batch_id == batch.id))
    audit.log(
        db, action="participant.import_undone", actor=user, entity_type="import_batch", entity_id=batch.id, commit=False,
        details={"batch_id": str(batch.public_id), "deleted": len(deleted_ids), "restored": restored,
                 "restored_fields": len(plan.restorable), "kept": batch.kept_count},
    )
    kept_count = batch.kept_count
    if plan.deletable:
        # Wie das Löschen in der Personenliste (Listenverweise, Rechnungen, Löschjournal, Audit-Spuren); committet alles
        ParticipantService().delete_participants(db, [person.id for person in plan.deletable], tenant_id=batch.tenant_id)
    else:
        db.commit()
    return {"deleted_count": len(deleted_ids), "deleted_ids": deleted_ids, "restored_count": restored,
            "restored_field_count": len(plan.restorable), "kept_count": kept_count, "kept": kept, "kept_hidden_count": hidden}


def purge_expired(db: Session) -> int:
    """Alte Werte abgelaufener Stapel löschen (Systemkontext, alle Mandanten; täglicher Job). Gibt die Anzahl zurück."""
    cutoff = datetime.now(UTC) - timedelta(days=UNDO_DAYS + 1)
    result = db.execute(delete(ImportBatchChange).where(ImportBatchChange.created_at < cutoff))
    db.commit()
    return int(result.rowcount or 0)
