"""Import-Stapel der Termine: anlegen, auflisten, rückgängig machen (1.19 I1, Entscheid E7).

- Jeder Termin-Import bekommt einen Stapel (``import_batch``, Migration 2090); die Termine tragen
  ``event.import_batch_id``. Gespeichert werden nur Person, Zeit, Herkunft und Anzahl - nie Inhalte.
- **Rückgängig** höchstens ``UNDO_DAYS`` nach dem Import, einmal je Stapel, mit «Termine bearbeiten».
  Gelöscht werden nur Termine, die seither **nicht verändert** (``updated_at`` = ``created_at``,
  ``lock_version`` 1) und **nicht verknüpft** sind (kein Fremdschlüssel ausser den automatischen
  Bezügen, keine Listen-Zelle, kein weiterer Protokoll-Block). Die übrigen bleiben und werden genannt.
- Audit ``event.imported`` / ``event.import_undone`` mit Stapel und Anzahl, ohne Inhalte.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.models import AppUser, Event, ImportBatch
from app.services import erasure_journal
from app.services.audit_service import AuditService
from app.services.event_visibility import event_read_scope

UNDO_DAYS = 30
MAX_LISTED_BATCHES = 50
MAX_LISTED_KEPT = 50

# Bezüge, die beim Anlegen bzw. ohne Zutun einer Person entstehen (wie protocol_block_event): Zyklus-
# Zuordnung, Vorlagen-Zeiger «nächster/letzter Termin» (SET NULL)
_AUTOMATIC_REFERENCES = {("event_cycle", "event_id"), ("template", "next_event_id"), ("template", "last_event_id")}
# Bezüge, die nur unter einer Bedingung als Verknüpfung durch eine Person zählen
_REFERENCE_CONDITIONS = {
    ("event_attendance", "event_id"): " AND (rsvp IS NOT NULL OR status IS NOT NULL)",
    ("protocol_todo", "due_event_id"): " AND submission_assignment_id IS NULL AND task_package_item_id IS NULL",
    # Fotos, die das Datum automatisch zugeordnet hat, lösen sich beim Löschen (SET NULL)
    ("gallery_image", "event_id"): " AND event_auto_linked IS FALSE",
}

if TYPE_CHECKING:
    from app.core.security import CurrentUser

audit = AuditService()


class BatchUndoRefused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def create_batch(db: Session, user: CurrentUser, *, source: str) -> ImportBatch:
    batch = ImportBatch(tenant_id=user.current_tenant_id, target="event", source=source, created_by=user.user_id)
    db.add(batch)
    db.flush()
    return batch


def finish_batch(db: Session, user: CurrentUser, batch: ImportBatch, *, created: int, skipped: int, file_format: str | None) -> None:
    batch.created_count = created
    batch.skipped_count = skipped
    details = {"batch_id": str(batch.public_id), "count": created, "skipped": skipped, "source": batch.source}
    if file_format:
        details["format"] = file_format
    audit.log(db, action="event.imported", actor=user, entity_type="import_batch", entity_id=batch.id, details=details, commit=False)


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
        .where(ImportBatch.tenant_id == user.current_tenant_id, ImportBatch.target == "event")
        .order_by(ImportBatch.created_at.desc(), ImportBatch.id.desc())
        .limit(MAX_LISTED_BATCHES)
    ).all()
    return [
        {
            "id": batch.public_id,
            "created_at": batch.created_at,
            "created_by_name": name,
            "source": batch.source,
            "created_count": batch.created_count,
            "skipped_count": batch.skipped_count,
            "status": _status(batch, now),
            "undone_at": batch.undone_at,
            "undone_count": batch.undone_count,
            "kept_count": batch.kept_count,
            "undo_until": batch.created_at + timedelta(days=UNDO_DAYS),
        }
        for batch, name in rows
    ]


def get_batch(db: Session, user: CurrentUser, batch_public_id: uuid.UUID, *, for_update: bool = False) -> ImportBatch | None:
    query = select(ImportBatch).where(
        ImportBatch.public_id == batch_public_id, ImportBatch.tenant_id == user.current_tenant_id, ImportBatch.target == "event",
    )
    if for_update:
        # populate_existing: ein vorher ohne Sperre geladener Stapel steht sonst mit altem Stand in der
        # Identity-Map (zweites, gleichzeitiges Rückgängig sähe undone_at = None)
        query = query.with_for_update().execution_options(populate_existing=True)
    return db.scalar(query)


def linked_event_ids(db: Session, event_ids: list[int]) -> set[int]:
    """Termine aus ``event_ids`` mit Bezügen, die eine Person gesetzt hat. Alle Fremdschlüssel auf
    ``event`` aus dem Katalog (neue Tabellen zählen automatisch mit), ausser den automatischen; dazu
    Listen-Zellen vom Typ Termin und Protokoll-Blöcke, die den Termin zeigen."""
    if not event_ids:
        return set()
    linked: set[int] = set()
    references = db.execute(text(
        """
        SELECT c.conrelid::regclass::text AS table_name, a.attname AS column_name,
               quote_ident(a.attname) AS quoted_column
        FROM pg_constraint c
        CROSS JOIN LATERAL unnest(c.conkey, c.confkey) AS k(local_attnum, ref_attnum)
        JOIN pg_attribute ra ON ra.attrelid = c.confrelid AND ra.attnum = k.ref_attnum AND ra.attname = 'id'
        JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.local_attnum
        WHERE c.contype = 'f' AND c.confrelid = 'public.event'::regclass
        """
    )).all()
    for table_name, column_name, quoted_column in references:
        if (table_name, column_name) in _AUTOMATIC_REFERENCES:
            continue
        condition = _REFERENCE_CONDITIONS.get((table_name, column_name), "")
        found = db.scalars(
            text(f"SELECT DISTINCT {quoted_column} FROM {table_name} WHERE {quoted_column} = ANY(:ids){condition}"),  # sql-ok: Bezeichner aus dem Systemkatalog bzw. feste Bedingungen, Werte gebunden
            {"ids": event_ids},
        ).all()
        linked.update(int(value) for value in found if value is not None)
    linked.update(_json_referenced(db, event_ids))
    return linked


# Termin-Verweise in JSON (Security-Review I1): Listen-Zellen, Protokoll-Blöcke (Formular-/Matrixzeilen,
# eingefrorene Listen, Wiederholungsquelle), Vorlagen-Blöcke und Tabellen-Schnappschüsse - an jeder Tiefe
# unter den Schlüsseln event_id, template_event_id, repeat_source_id, als interne Zahl oder public_id.
_JSON_REFERENCE_SOURCES = (
    ("list_entry", "values_json"),
    ("protocol_element_block", "configuration_snapshot_json"),
    ("template_element_block", "configuration_override_json"),
    ("table_snapshot", "snapshot_json"),
)
_JSON_REFERENCE_PATH = "strict $.** ? (@.type() == \"object\")"


def _json_referenced(db: Session, event_ids: list[int]) -> set[int]:
    rows = db.execute(select(Event.id, Event.public_id).where(Event.id.in_(event_ids))).all()
    by_text = {str(event_id): event_id for event_id, _public in rows}
    by_text.update({str(public_id).lower(): event_id for event_id, public_id in rows})
    found: set[int] = set()
    for table_name, column in _JSON_REFERENCE_SOURCES:
        values = db.scalars(text(  # sql-ok: feste Tabellen-/Spaltennamen und fester Pfad aus diesem Modul, Werte gebunden
            f"SELECT DISTINCT lower(o.value ->> k.key) FROM {table_name} t "  # sql-ok: feste Tabellen- und Spaltennamen aus _JSON_REFERENCE_SOURCES
            f"CROSS JOIN LATERAL jsonb_path_query(t.{column}, '{_JSON_REFERENCE_PATH}') AS o(value) "  # sql-ok: feste Spalte und fester Pfad
            "CROSS JOIN LATERAL unnest(ARRAY['event_id', 'template_event_id', 'repeat_source_id']) AS k(key) "
            "WHERE (o.value ->> k.key) = ANY(:ids)"
        ), {"ids": list(by_text)}).all()
        found.update(by_text[value] for value in values if value in by_text)
    return found


@dataclass
class UndoPlan:
    deletable: list[Event]
    kept: list[tuple[Event, str]]  # (Termin, Grund: changed|linked)


def _plan(db: Session, batch: ImportBatch, *, for_update: bool, scope=None) -> UndoPlan:
    query = select(Event).where(Event.tenant_id == batch.tenant_id, Event.import_batch_id == batch.id).order_by(Event.event_date, Event.id)
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    events = list(db.scalars(query).all())
    linked = linked_event_ids(db, [event.id for event in events])
    deletable: list[Event] = []
    kept: list[tuple[Event, str]] = []
    for event in events:
        if scope is not None and not scope.can_read(event):
            # Nie löschen, was die Person nicht sieht (wie DELETE /events/{id})
            kept.append((event, "hidden"))
        elif event.updated_at != event.created_at or (event.lock_version or 1) != 1:
            kept.append((event, "changed"))
        elif event.id in linked:
            kept.append((event, "linked"))
        else:
            deletable.append(event)
    return UndoPlan(deletable=deletable, kept=kept)


def _kept_listing(user: CurrentUser, kept: list[tuple[Event, str]]) -> tuple[list[dict], int]:
    scope = event_read_scope(user)
    visible = [
        {"id": event.public_id, "title": event.title, "event_date": event.event_date, "reason": reason}
        for event, reason in kept if scope.can_read(event)
    ]
    return visible[:MAX_LISTED_KEPT], len(kept) - min(len(visible), MAX_LISTED_KEPT)


def undo_preview(db: Session, user: CurrentUser, batch: ImportBatch) -> dict:
    status = _status(batch, datetime.now(UTC))
    plan = _plan(db, batch, for_update=False, scope=event_read_scope(user)) if status == "active" else UndoPlan([], [])
    kept, hidden = _kept_listing(user, plan.kept)
    return {
        "status": status, "created_at": batch.created_at, "delete_count": len(plan.deletable),
        "kept_count": len(plan.kept), "kept": kept, "kept_hidden_count": hidden,
    }


def undo(db: Session, user: CurrentUser, batch_public_id: uuid.UUID) -> dict:
    """Löscht die unveränderten, unverknüpften Termine des Stapels; committet."""
    from app.services.event_cycle_service import lock_cycle_assignments

    # Wie EventService.delete_event: geteilter Zyklus-Lock vor den Zeilensperren
    lock_cycle_assignments(db, user.current_tenant_id, exclusive=False)
    batch = get_batch(db, user, batch_public_id, for_update=True)
    if batch is None:
        raise LookupError("import batch not found")
    status = _status(batch, datetime.now(UTC))
    if status == "undone":
        raise BatchUndoRefused("import_already_undone")
    if status == "expired":
        raise BatchUndoRefused("import_undo_expired")
    # Atomarer Wächter: nur ein Rückgängig je Stapel, auch bei gleichzeitigen Anfragen
    claimed = db.execute(
        text("UPDATE import_batch SET undone_at = now(), undone_by = :u, undone_count = 0, kept_count = 0 "
             "WHERE id = :id AND tenant_id = :t AND undone_at IS NULL RETURNING id"),
        {"u": user.user_id, "id": batch.id, "t": user.current_tenant_id},
    ).scalar()
    if claimed is None:
        raise BatchUndoRefused("import_already_undone")
    db.refresh(batch)
    plan = _plan(db, batch, for_update=True, scope=event_read_scope(user))
    kept, hidden = _kept_listing(user, plan.kept)
    tenant_public_id = None
    for event in plan.deletable:
        if tenant_public_id is None:
            from app.models import Tenant

            tenant_public_id = db.scalar(select(Tenant.public_id).where(Tenant.id == event.tenant_id))
        erasure_journal.record(db, "event", event.public_id, tenant_public_id=tenant_public_id)
        db.delete(event)
    tags = sorted({event.tag for event in plan.deletable if event.tag})
    deleted_ids = [event.public_id for event in plan.deletable]
    batch.undone_count = len(plan.deletable)
    batch.kept_count = len(plan.kept)
    audit.log(
        db, action="event.import_undone", actor=user, entity_type="import_batch", entity_id=batch.id,
        details={"batch_id": str(batch.public_id), "deleted": len(plan.deletable), "kept": len(plan.kept)}, commit=False,
    )
    db.commit()
    return {"deleted_count": batch.undone_count, "deleted_ids": deleted_ids, "kept_count": batch.kept_count, "kept": kept, "kept_hidden_count": hidden, "tags": tags}
