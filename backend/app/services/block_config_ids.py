"""Translates internal ids embedded in an ElementDefinitionBlock/TemplateElement block's
configuration_json to/from public ids, for the two spots this JSON is read/written
directly by an HTTP client: element_definition_service.py and template_element_service.py
(the "block designer" UI - list/matrix/table blocks referencing a ListDefinition,
Participant, Event, FinanceAccount by id). Every OTHER consumer of this same stored JSON
(protocol_service.py building a real protocol from a template, word_import_service.py,
list_snapshot_service.py, tenant_transfer_common.py's clone/export/import remapping) reads
it purely internally and is untouched by this module or by the public_id migration -
those ids stay internal ints in storage, exactly as before. Only the two designer-service
read/write boundaries route through encode/decode here.

Field inventory (kept in sync with element-definition-manager.tsx/template-builder.tsx's
BlockFormState -> configuration_json mapping):
- top-level: linked_list_id, finance_account_id, fine_list_account_id, auto_source.list_id
  (Bussen-Konto und -Beträge liegen seit 0113 zentral in fine_tariff)
- per-row (config["rows"]): template_participant_id, template_participant_ids[],
  template_event_id, row_config.linked_list_id, row_config.linked_list_entry_id
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Event, FinanceAccount, ListDefinition, ListEntry, Participant
from app.services import public_id_service


def _encode_id(db: Session, model: type, value: Any) -> Any:
    if value is None:
        return None
    return public_id_service.resolve_public_id(db, model, int(value))


def _as_uuid(model: type, value: Any) -> uuid.UUID:
    """Id aus der Konfiguration als UUID lesen; alles andere (Text, Zahl, Objekt, Liste) ist wie eine
    unbekannte Id ein ValueError. Sonst ginge der Wert ungeprüft an die Abfrage: PostgreSQL meldet
    «invalid input syntax for type uuid» bzw. «uuid = integer» als DataError/ProgrammingError, die
    Route antwortet 400 und schreibt einen Eintrag ins Fehlerprotokoll, obwohl nur die Eingabe falsch war."""
    if isinstance(value, uuid.UUID):
        return value
    if isinstance(value, str):
        try:
            return uuid.UUID(value)
        except ValueError:
            pass
    raise ValueError(f"{model.__name__} {str(value)[:60]!r} not found")


def _id_list(model: type, value: Any) -> list[Any]:
    """Liste von Ids aus der Konfiguration; ein anderer Typ (Zahl, Text, Objekt) ist ein ValueError."""
    if value is None:
        return []
    if not isinstance(value, list):
        raise ValueError(f"{model.__name__} ids must be a list")
    return value


def _decode_id(db: Session, model: type, value: Any, *, tenant_id: int) -> Any:
    """Raises directly on an unresolvable/foreign uuid, rather than returning a sentinel -
    element_definition_service.py's/template_element_service.py's existing
    _validate_linked_lists re-validates these same ids afterward, but its `if candidate:`-
    style truthiness checks would silently skip a falsy sentinel (e.g. 0) and let an
    invalid reference through, so this has to fail closed here instead."""
    if value is None:
        return None
    internal_id = public_id_service.resolve_internal_id(db, model, _as_uuid(model, value), tenant_id=tenant_id)
    if internal_id is None:
        raise ValueError(f"{model.__name__} {value} not found")
    return internal_id


def _decode_list_entry(db: Session, value: Any, *, tenant_id: int, list_definition_id: Any) -> Any:
    """Listeneintrag nur aus der genannten Liste des eigenen Mandanten. ListEntry hat keine eigene
    tenant_id - _decode_id (get_by_public_id) würde den Mandanten stillschweigend ignorieren und
    Einträge fremder Mandanten oder anderer Listen annehmen (Nachtlauf 2026-11-19)."""
    if value is None:
        return None
    statement = (
        select(ListEntry.id)
        .join(ListDefinition, ListDefinition.id == ListEntry.list_definition_id)
        .where(ListEntry.public_id == _as_uuid(ListEntry, value), ListDefinition.tenant_id == tenant_id)
    )
    if list_definition_id is not None:
        statement = statement.where(ListEntry.list_definition_id == list_definition_id)
    internal_id = db.scalar(statement)
    if internal_id is None:
        raise ValueError(f"ListEntry {value} not found")
    return internal_id


def _encode_row(db: Session, row: Any) -> Any:
    if not isinstance(row, dict):
        return row
    row = dict(row)
    row["template_participant_id"] = _encode_id(db, Participant, row.get("template_participant_id"))
    raw_ids = row.get("template_participant_ids") or []
    ids = [int(pid) for pid in raw_ids if pid]
    mapping = public_id_service.resolve_public_ids(db, Participant, ids) if ids else {}
    row["template_participant_ids"] = [mapping[i] for i in ids if i in mapping]
    row["template_event_id"] = _encode_id(db, Event, row.get("template_event_id"))
    row_config = row.get("row_config")
    if isinstance(row_config, dict):
        row_config = dict(row_config)
        row_config["linked_list_id"] = _encode_id(db, ListDefinition, row_config.get("linked_list_id"))
        row_config["linked_list_entry_id"] = _encode_id(db, ListEntry, row_config.get("linked_list_entry_id"))
        row["row_config"] = row_config
    return row


def _decode_row(db: Session, row: Any, *, tenant_id: int) -> Any:
    if not isinstance(row, dict):
        return row
    row = dict(row)
    row["template_participant_id"] = _decode_id(db, Participant, row.get("template_participant_id"), tenant_id=tenant_id)
    row["template_participant_ids"] = [
        _decode_id(db, Participant, pid, tenant_id=tenant_id) for pid in _id_list(Participant, row.get("template_participant_ids")) if pid
    ]
    row["template_event_id"] = _decode_id(db, Event, row.get("template_event_id"), tenant_id=tenant_id)
    row_config = row.get("row_config")
    if isinstance(row_config, dict):
        row_config = dict(row_config)
        row_config["linked_list_id"] = _decode_id(db, ListDefinition, row_config.get("linked_list_id"), tenant_id=tenant_id)
        row_config["linked_list_entry_id"] = _decode_list_entry(
            db, row_config.get("linked_list_entry_id"), tenant_id=tenant_id, list_definition_id=row_config["linked_list_id"]
        )
        row["row_config"] = row_config
    return row


def _encode_responsibility_assignment(db: Session, assignment: Any) -> Any:
    if not isinstance(assignment, dict):
        return assignment
    assignment = dict(assignment)
    assignment["participant_id"] = _encode_id(db, Participant, assignment.get("participant_id"))
    assignment["list_definition_id"] = _encode_id(db, ListDefinition, assignment.get("list_definition_id"))
    assignment["list_entry_id"] = _encode_id(db, ListEntry, assignment.get("list_entry_id"))
    return assignment


def _decode_responsibility_assignment(db: Session, assignment: Any, *, tenant_id: int) -> Any:
    if not isinstance(assignment, dict):
        return assignment
    assignment = dict(assignment)
    assignment["participant_id"] = _decode_id(db, Participant, assignment.get("participant_id"), tenant_id=tenant_id)
    assignment["list_definition_id"] = _decode_id(db, ListDefinition, assignment.get("list_definition_id"), tenant_id=tenant_id)
    assignment["list_entry_id"] = _decode_list_entry(
        db, assignment.get("list_entry_id"), tenant_id=tenant_id, list_definition_id=assignment["list_definition_id"]
    )
    return assignment


def encode_block_config(db: Session, config: dict | None) -> dict:
    if not config:
        return config or {}
    result = dict(config)
    if result.get("linked_list_id") is not None:
        result["linked_list_id"] = _encode_id(db, ListDefinition, result["linked_list_id"])
    if result.get("finance_account_id") is not None:
        result["finance_account_id"] = _encode_id(db, FinanceAccount, result["finance_account_id"])
    if result.get("fine_list_account_id") is not None:
        result["fine_list_account_id"] = _encode_id(db, FinanceAccount, result["fine_list_account_id"])
    if result.get("todo_assignee_participant_id") is not None:
        result["todo_assignee_participant_id"] = _encode_id(db, Participant, result["todo_assignee_participant_id"])
    excluded = [int(pid) for pid in (result.get("attendance_excluded_participant_ids") or []) if pid]
    if excluded:
        mapping = public_id_service.resolve_public_ids(db, Participant, excluded)
        result["attendance_excluded_participant_ids"] = [mapping[pid] for pid in excluded if pid in mapping]
    auto_source = result.get("auto_source")
    if isinstance(auto_source, dict) and auto_source.get("list_id") is not None:
        result["auto_source"] = {**auto_source, "list_id": _encode_id(db, ListDefinition, auto_source["list_id"])}
    rows = result.get("rows")
    if isinstance(rows, list):
        result["rows"] = [_encode_row(db, row) for row in rows]
    responsibility = result.get("responsibility")
    if isinstance(responsibility, dict) and isinstance(responsibility.get("assignments"), list):
        result["responsibility"] = {
            **responsibility,
            "assignments": [_encode_responsibility_assignment(db, a) for a in responsibility["assignments"]],
        }
    return result


def decode_block_config(db: Session, config: dict | None, *, tenant_id: int) -> dict:
    if not config:
        return config or {}
    result = dict(config)
    if result.get("linked_list_id") is not None:
        result["linked_list_id"] = _decode_id(db, ListDefinition, result["linked_list_id"], tenant_id=tenant_id)
    if result.get("finance_account_id") is not None:
        result["finance_account_id"] = _decode_id(db, FinanceAccount, result["finance_account_id"], tenant_id=tenant_id)
    if result.get("fine_list_account_id") is not None:
        result["fine_list_account_id"] = _decode_id(db, FinanceAccount, result["fine_list_account_id"], tenant_id=tenant_id)
    if result.get("todo_assignee_participant_id") is not None:
        result["todo_assignee_participant_id"] = _decode_id(db, Participant, result["todo_assignee_participant_id"], tenant_id=tenant_id)
    if result.get("attendance_excluded_participant_ids"):
        result["attendance_excluded_participant_ids"] = [
            _decode_id(db, Participant, pid, tenant_id=tenant_id)
            for pid in _id_list(Participant, result["attendance_excluded_participant_ids"]) if pid
        ]
    auto_source = result.get("auto_source")
    if isinstance(auto_source, dict) and auto_source.get("list_id") is not None:
        result["auto_source"] = {**auto_source, "list_id": _decode_id(db, ListDefinition, auto_source["list_id"], tenant_id=tenant_id)}
    rows = result.get("rows")
    if isinstance(rows, list):
        result["rows"] = [_decode_row(db, row, tenant_id=tenant_id) for row in rows]
    responsibility = result.get("responsibility")
    if isinstance(responsibility, dict) and isinstance(responsibility.get("assignments"), list):
        result["responsibility"] = {
            **responsibility,
            "assignments": [
                _decode_responsibility_assignment(db, a, tenant_id=tenant_id) for a in responsibility["assignments"]
            ],
        }
    return result
