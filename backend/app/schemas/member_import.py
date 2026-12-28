"""Mitglieder über den Assistenten (hocX 1.20 I8): Vorschau, Übernahme, Stapel."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel


class MemberImportChange(BaseModel):
    field: str
    old: str | None = None
    new: str | None = None


class MemberImportCandidate(BaseModel):
    id: uuid.UUID
    display_name: str
    email: str | None = None
    joined_at: date | None = None
    managed_source: str | None = None
    changes: list[MemberImportChange] = []
    skipped_managed: list[str] = []
    error_code: str | None = None


class MemberImportRow(BaseModel):
    row_number: int
    status: str
    display_name: str
    email: str | None = None
    person_id: uuid.UUID | None = None
    person_name: str | None = None
    changes: list[MemberImportChange] = []
    skipped_managed: list[str] = []
    managed_source: str | None = None
    candidates: list[MemberImportCandidate] = []
    can_create: bool = False
    error_code: str | None = None
    duplicate_of: int | None = None
    default_action: str
    actions: list[str]


class MemberImportColumn(BaseModel):
    index: int
    header: str
    field: str | None = None
    source: str | None = None
    ignored: bool = False


class MemberImportAi(BaseModel):
    form: str | None = None
    offered: bool = False
    blocked: str | None = None
    used: bool = False
    error: str | None = None
    dropped: int = 0
    provider: str | None = None
    tariff: int = 0
    replay: dict | None = None


class MemberImportAnalysis(BaseModel):
    format: str
    header_row: int
    columns: list[MemberImportColumn]
    column_map: dict[str, str]
    fields: list[str]
    contact_fields: list[str]
    may_contact: bool
    rows: list[MemberImportRow]
    counts: dict[str, int]
    total: int
    ai: MemberImportAi | None = None


class MemberImportResult(BaseModel):
    batch_id: uuid.UUID | None = None
    created_count: int
    created: list[dict] = []
    updated_count: int
    unchanged_count: int
    skipped_count: int
    errors: list[int] = []
    managed_fields_skipped: list[str] = []


class MemberImportBatchRead(BaseModel):
    id: uuid.UUID
    created_at: datetime
    created_by_name: str | None = None
    source: str
    created_count: int
    updated_count: int
    skipped_count: int
    status: str
    undone_at: datetime | None = None
    undone_count: int | None = None
    kept_count: int | None = None
    undo_until: datetime


class MemberImportKept(BaseModel):
    id: uuid.UUID | None = None
    display_name: str
    field: str | None = None
    reason: str


class MemberImportUndoPreview(BaseModel):
    status: str
    created_at: datetime
    delete_count: int
    restore_count: int
    restore_field_count: int
    kept_count: int
    kept: list[MemberImportKept]
    kept_hidden_count: int


class MemberImportUndoResult(BaseModel):
    deleted_count: int
    deleted_ids: list[uuid.UUID]
    restored_count: int
    restored_field_count: int
    kept_count: int
    kept: list[MemberImportKept]
    kept_hidden_count: int
