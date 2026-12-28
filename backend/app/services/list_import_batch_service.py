"""Import-Stapel der Listen: anlegen, auflisten, rückgängig machen, Verweis Datei <-> Liste (hocX 1.20, T1/T6).

Konzept Dokument-Editor §14.3.4 (Rückverweis, Rückgängig), Entscheide Nutzer 24.12.2026 (O2) und 28.12.2026 (E6:
«Rückgängig wie beim Termin-Import»). Grundlage ist der Stapel der Termine (``event_import_batch_service``, 1.19 I1):

- Jeder Listen-Import (neue Liste aus Datei, Einträge in eine bestehende Liste, über den Assistenten) bekommt einen
  Stapel ``import_batch`` mit ``target = 'list'`` und der Liste; neu angelegte Einträge tragen
  ``list_entry.import_batch_id``. Gespeichert werden nur Person, Zeit, Herkunft, Anzahl und - bei der Übernahme aus
  «Dateien» - die Quelldatei (``source_stored_file_id``), nie Inhalte oder Dateinamen.
- **Rückgängig** höchstens ``UNDO_DAYS`` nach dem Import, einmal je Stapel, mit «Termine bearbeiten» (wie der Import
  selbst). Gelöscht werden nur Einträge, die seither **nicht verändert** (``updated_at`` = ``created_at``) und **nicht
  verknüpft** sind (Fremdschlüssel ausser dem Zuweisungs-Journal, Verweise in Protokoll-/Vorlagen-Blöcken, Pendenzen-
  Verantwortlichen und Tabellen-Schnappschüssen). Über die Schlüsselspalte **geänderte** Einträge und neu angelegte
  Personen bleiben (gezählt, nicht zurückgesetzt) - das sagt die Vorschau.
- Verweis Datei <-> Liste (O2): die Datei zeigt «Übernommen in Liste X» (nur Listen, die die Person sieht), die Liste
  «Übernommen aus Datei Y» (nur Dateien, die die Person lesen darf).
- Audit ``list.imported`` / ``list.created_from_file`` (Routen) und ``list.import_undone`` mit Stapel und Anzahl.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models import AppUser, ImportBatch, ListDefinition, ListEntry, StoredFile
from app.models.document_entities import FILE_ROLE_ORIGINAL, DocumentFile, DocumentVersion
from app.services import list_classification
from app.services.audit_service import AuditService

if TYPE_CHECKING:
    from app.core.security import CurrentUser

UNDO_DAYS = 30
MAX_LISTED_BATCHES = 50
MAX_LISTED_KEPT = 20
MAX_LINKED_LISTS = 20

TARGET = "list"
# Fremdschlüssel auf list_entry, die ohne Zutun einer Person entstehen (Zuweisungs-Journal der Profil-Listen)
_AUTOMATIC_REFERENCES = {("list_assignment", "list_entry_id")}
# Verweise auf Einträge in JSON (Verantwortliche «Ämtli», Formular-/Matrixzeilen, eingefrorene Listen) - an jeder
# Tiefe unter diesen Schlüsseln, als interne Zahl oder public_id
_JSON_REFERENCE_SOURCES = (
    ("protocol_element", "responsible_assignments_snapshot"),
    ("protocol_element_block", "configuration_snapshot_json"),
    ("protocol_element_block", "template_config_snapshot"),
    ("template_element", "configuration_json"),
    ("template_element_block", "configuration_override_json"),
    ("table_snapshot", "snapshot_json"),
    ("task_package_item", "responsible_json"),
    ("protocol", "todos_snapshot_json"),
)
_JSON_KEYS = ("list_entry_id", "entry_id", "source_entry_id")
_JSON_REFERENCE_PATH = "strict $.** ? (@.type() == \"object\")"

audit = AuditService()


class BatchUndoRefused(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def create_batch(db: Session, user: CurrentUser, definition: ListDefinition, *, source: str, source_file_id: int | None = None) -> ImportBatch:
    batch = ImportBatch(
        tenant_id=definition.tenant_id, target=TARGET, source=source, created_by=user.user_id, list_definition_id=definition.id,
        source_stored_file_id=source_file_id,
    )
    db.add(batch)
    db.flush()
    return batch


def finish_batch(batch: ImportBatch, *, created: int, updated: int, skipped: int) -> None:
    batch.created_count = created
    batch.updated_count = updated
    batch.skipped_count = skipped


def _status(batch: ImportBatch, now: datetime) -> str:
    if batch.undone_at is not None:
        return "undone"
    if now - batch.created_at > timedelta(days=UNDO_DAYS):
        return "expired"
    return "active"


def list_batches(db: Session, user: CurrentUser, definition: ListDefinition) -> list[dict]:
    """Stapel einer (sichtbaren) Liste, neueste zuerst - mit der Quelldatei, wenn die Person sie lesen darf."""
    now = datetime.now(UTC)
    rows = db.execute(
        select(ImportBatch, AppUser.display_name)
        .outerjoin(AppUser, AppUser.id == ImportBatch.created_by)
        .where(ImportBatch.tenant_id == definition.tenant_id, ImportBatch.target == TARGET, ImportBatch.list_definition_id == definition.id)
        .order_by(ImportBatch.created_at.desc(), ImportBatch.id.desc())
        .limit(MAX_LISTED_BATCHES)
    ).all()
    files = readable_files(db, user, {batch.source_stored_file_id for batch, _name in rows if batch.source_stored_file_id})
    return [
        {
            "id": batch.public_id,
            "created_at": batch.created_at,
            "created_by_name": name,
            "source": batch.source,
            "created_count": batch.created_count,
            "updated_count": batch.updated_count,
            "skipped_count": batch.skipped_count,
            "status": _status(batch, now),
            "undone_at": batch.undone_at,
            "undone_count": batch.undone_count,
            "kept_count": batch.kept_count,
            "undo_until": batch.created_at + timedelta(days=UNDO_DAYS),
            "source_file": files.get(batch.source_stored_file_id) if batch.source_stored_file_id else None,
        }
        for batch, name in rows
    ]


def get_batch(db: Session, user: CurrentUser, batch_public_id: uuid.UUID, *, for_update: bool = False) -> ImportBatch | None:
    """Stapel im eigenen Mandanten, dessen Liste die Person sieht (sonst None = 404 wie unbekannt)."""
    query = select(ImportBatch).where(
        ImportBatch.public_id == batch_public_id, ImportBatch.tenant_id == user.current_tenant_id, ImportBatch.target == TARGET,
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    batch = db.scalar(query)
    if batch is None:
        return None
    definition = db.get(ListDefinition, batch.list_definition_id)
    if definition is None or definition.tenant_id != user.current_tenant_id or not list_classification.can_see(user, definition):
        return None
    return batch


def linked_entry_ids(db: Session, entry_ids: list[int]) -> set[int]:
    """Einträge aus ``entry_ids`` mit Bezügen, die eine Person gesetzt hat: alle Fremdschlüssel auf ``list_entry`` aus
    dem Katalog (neue Tabellen zählen automatisch mit) ausser dem Zuweisungs-Journal, dazu JSON-Verweise."""
    if not entry_ids:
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
        WHERE c.contype = 'f' AND c.confrelid = 'public.list_entry'::regclass
        """
    )).all()
    for table_name, column_name, quoted_column in references:
        if (table_name, column_name) in _AUTOMATIC_REFERENCES:
            continue
        found = db.scalars(
            text(f"SELECT DISTINCT {quoted_column} FROM {table_name} WHERE {quoted_column} = ANY(:ids)"),  # sql-ok: Bezeichner aus dem Systemkatalog, Werte gebunden
            {"ids": entry_ids},
        ).all()
        linked.update(int(value) for value in found if value is not None)
    linked.update(_json_referenced(db, entry_ids))
    return linked


def _json_referenced(db: Session, entry_ids: list[int]) -> set[int]:
    rows = db.execute(select(ListEntry.id, ListEntry.public_id).where(ListEntry.id.in_(entry_ids))).all()
    by_text = {str(entry_id): entry_id for entry_id, _public in rows}
    by_text.update({str(public_id).lower(): entry_id for entry_id, public_id in rows})
    keys = "ARRAY[" + ", ".join(f"'{key}'" for key in _JSON_KEYS) + "]"
    found: set[int] = set()
    for table_name, column in _JSON_REFERENCE_SOURCES:
        values = db.scalars(text(  # sql-ok: feste Tabellen-/Spaltennamen, fester Pfad und feste Schlüssel aus diesem Modul, Werte gebunden
            f"SELECT DISTINCT lower(o.value ->> k.key) FROM {table_name} t "  # sql-ok: feste Tabellen- und Spaltennamen aus _JSON_REFERENCE_SOURCES
            f"CROSS JOIN LATERAL jsonb_path_query(COALESCE(to_jsonb(t.{column}), 'null'::jsonb), '{_JSON_REFERENCE_PATH}') AS o(value) "  # sql-ok: feste Spalte und fester Pfad
            f"CROSS JOIN LATERAL unnest({keys}) AS k(key) "  # sql-ok: feste Schlüssel aus _JSON_KEYS
            "WHERE (o.value ->> k.key) = ANY(:ids)"
        ), {"ids": list(by_text)}).all()
        found.update(by_text[value] for value in values if value in by_text)
    return found


@dataclass
class UndoPlan:
    deletable: list[ListEntry]
    kept: list[tuple[ListEntry, str]]  # (Eintrag, Grund: changed|linked)


def _plan(db: Session, batch: ImportBatch, *, for_update: bool) -> UndoPlan:
    query = (
        select(ListEntry)
        .where(ListEntry.list_definition_id == batch.list_definition_id, ListEntry.import_batch_id == batch.id)
        .order_by(ListEntry.sort_index, ListEntry.id)
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    entries = list(db.scalars(query).all())
    linked = linked_entry_ids(db, [entry.id for entry in entries])
    deletable: list[ListEntry] = []
    kept: list[tuple[ListEntry, str]] = []
    for entry in entries:
        if entry.updated_at != entry.created_at:
            kept.append((entry, "changed"))
        elif entry.id in linked:
            kept.append((entry, "linked"))
        else:
            deletable.append(entry)
    return UndoPlan(deletable=deletable, kept=kept)


def _entry_label(definition: ListDefinition, entry: ListEntry) -> str:
    """Bezeichnung eines Eintrags für «bleibt»: Wert der Bezeichnungs-Spalte bzw. der ersten Textspalte (wie die Liste
    sie zeigt, ohne Personen- oder Terminnamen nachzuladen)."""
    from app.services import list_columns

    columns = list_columns.columns_of(definition)
    preferred = [column for column in columns if column.id == definition.label_column_id] + [column for column in columns if column.value_type == "text"]
    for column in preferred:
        value = (entry.values_json or {}).get(column.key) or {}
        label = value.get("text_value") if isinstance(value, dict) else None
        if label:
            return str(label)[:120]
    return ""


def _kept_listing(definition: ListDefinition, kept: list[tuple[ListEntry, str]]) -> list[dict]:
    return [{"id": entry.public_id, "label": _entry_label(definition, entry), "reason": reason} for entry, reason in kept[:MAX_LISTED_KEPT]]


def undo_preview(db: Session, user: CurrentUser, batch: ImportBatch) -> dict:
    status = _status(batch, datetime.now(UTC))
    definition = db.get(ListDefinition, batch.list_definition_id)
    plan = _plan(db, batch, for_update=False) if status == "active" else UndoPlan([], [])
    return {
        "status": status, "created_at": batch.created_at, "delete_count": len(plan.deletable), "kept_count": len(plan.kept),
        "kept": _kept_listing(definition, plan.kept), "updated_count": batch.updated_count,
    }


def undo(db: Session, user: CurrentUser, batch_public_id: uuid.UUID) -> tuple[ListDefinition, dict]:
    """Löscht die unveränderten, unverknüpften Einträge des Stapels; flusht (die Route committet nach dem Nachführen)."""
    from app.repositories.list_repository import ListRepository

    batch = get_batch(db, user, batch_public_id, for_update=True)
    if batch is None:
        raise LookupError("import batch not found")
    # Liste sperren wie der Import: kein gleichzeitiges Spaltenändern/Löschen
    definition = db.scalar(select(ListDefinition).where(ListDefinition.id == batch.list_definition_id).with_for_update())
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
    plan = _plan(db, batch, for_update=True)
    kept = _kept_listing(definition, plan.kept)
    for entry in plan.deletable:
        db.delete(entry)
    batch.undone_count = len(plan.deletable)
    batch.kept_count = len(plan.kept)
    db.flush()
    if plan.deletable:
        ListRepository()._bump_content_version(db, definition.id)
    audit.log(
        db, action="list.import_undone", actor=user, entity_type="list_definition", entity_id=definition.id,
        details={"batch_id": str(batch.public_id), "deleted": len(plan.deletable), "kept": len(plan.kept)}, commit=False,
    )
    return definition, {"deleted_count": batch.undone_count, "kept_count": batch.kept_count, "kept": kept, "updated_count": batch.updated_count}


# ── Verweis Datei <-> Liste (O2) ───────────────────────────────────────────────────────────────


def _version_numbers(db: Session, stored_file_ids: set[int]) -> dict[int, int]:
    if not stored_file_ids:
        return {}
    rows = db.execute(
        select(DocumentFile.stored_file_id, DocumentVersion.version_number)
        .join(DocumentVersion, DocumentVersion.id == DocumentFile.document_version_id)
        .where(DocumentFile.stored_file_id.in_(stored_file_ids), DocumentFile.role == FILE_ROLE_ORIGINAL)
    ).all()
    return {int(file_id): int(number) for file_id, number in rows}


def readable_files(db: Session, user: CurrentUser, stored_file_ids: set[int]) -> dict[int, dict]:
    """Quelldateien, die die Person lesen darf (Rechte wie beim Öffnen, ohne Kontext-Freigaben) - die übrigen fehlen
    ganz (kein Name, kein Hinweis)."""
    from fastapi import HTTPException

    from app.services.access_service import AccessService

    result: dict[int, dict] = {}
    if not stored_file_ids:
        return result
    files = db.scalars(select(StoredFile).where(StoredFile.id.in_(stored_file_ids), StoredFile.tenant_id == user.current_tenant_id)).all()
    versions = _version_numbers(db, {file.id for file in files})
    for stored_file in files:
        if stored_file.deleted_at is not None:
            continue
        try:
            AccessService().ensure_can_read_stored_file(db, user, stored_file.id, allow_context_grant=False)
        except HTTPException:
            continue
        result[stored_file.id] = {"id": stored_file.public_id, "name": stored_file.original_name, "version": versions.get(stored_file.id)}
    return result


def lists_from_files(db: Session, user: CurrentUser, stored_file_ids: list[int]) -> list[dict]:
    """Listen, in die eine der Dateien (alle Versionen eines Dokuments) übernommen wurde - nur Listen, die die Person
    sieht; je Liste die letzte Übernahme."""
    if not stored_file_ids:
        return []
    rows = db.execute(
        select(ListDefinition, func.max(ImportBatch.created_at), func.bool_or(ImportBatch.undone_at.is_(None)))
        .join(ImportBatch, ImportBatch.list_definition_id == ListDefinition.id)
        .where(
            ImportBatch.tenant_id == user.current_tenant_id, ImportBatch.target == TARGET,
            ImportBatch.source_stored_file_id.in_(stored_file_ids), ListDefinition.tenant_id == user.current_tenant_id,
            list_classification.visible_clause(user),
        )
        .group_by(ListDefinition.id)
        .order_by(func.max(ImportBatch.created_at).desc())
        .limit(MAX_LINKED_LISTS)
    ).all()
    return [
        {"id": definition.public_id, "name": definition.name, "imported_at": imported_at, "active": bool(active)}
        for definition, imported_at, active in rows
    ]


def document_file_ids(db: Session, stored_file: StoredFile) -> list[int]:
    """Alle Originale (Versionen) des Dokuments dieser Datei, sonst nur die Datei selbst."""
    version = db.scalar(
        select(DocumentVersion.document_id)
        .join(DocumentFile, DocumentFile.document_version_id == DocumentVersion.id)
        .where(DocumentFile.stored_file_id == stored_file.id, DocumentFile.role == FILE_ROLE_ORIGINAL)
    )
    if version is None:
        return [stored_file.id]
    ids = db.scalars(
        select(DocumentFile.stored_file_id)
        .join(DocumentVersion, DocumentVersion.id == DocumentFile.document_version_id)
        .where(DocumentVersion.document_id == version, DocumentFile.role == FILE_ROLE_ORIGINAL)
    ).all()
    return sorted({int(value) for value in ids} | {stored_file.id})


def source_files_of_list(db: Session, user: CurrentUser, definition: ListDefinition) -> list[dict]:
    """Quelldateien einer Liste («Übernommen aus …»), neueste Übernahme zuerst, nur lesbare Dateien."""
    rows = db.execute(
        select(ImportBatch.source_stored_file_id, func.max(ImportBatch.created_at))
        .where(
            ImportBatch.tenant_id == definition.tenant_id, ImportBatch.target == TARGET, ImportBatch.list_definition_id == definition.id,
            ImportBatch.source_stored_file_id.is_not(None),
        )
        .group_by(ImportBatch.source_stored_file_id)
        .order_by(func.max(ImportBatch.created_at).desc())
        .limit(MAX_LINKED_LISTS)
    ).all()
    files = readable_files(db, user, {int(file_id) for file_id, _at in rows})
    return [{**files[int(file_id)], "imported_at": imported_at} for file_id, imported_at in rows if int(file_id) in files]
