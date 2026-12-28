"""Schemas «Pendenzen aus früherem Termin übernehmen» (1.20, services/todo_takeover_service.py)."""
from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.protocol import require_task_text

TAKEOVER_ITEMS_MAX = 200
TAKEOVER_TASK_MAX = 2000


class TakeoverCandidate(BaseModel):
    id: uuid.UUID
    title: str
    event_date: date
    tag: str | None = None
    # Übernehmbare (sichtbare) Pendenzen, davon vorausgewählte (verknüpfte, noch nicht übernommene)
    todo_count: int
    preselect_count: int
    # Warum vorgeschlagen: gleicher Tag, ähnlicher Titel; None = nur über die Suche
    match: Literal["tag", "title"] | None = None


class TakeoverCandidates(BaseModel):
    suggestions: list[TakeoverCandidate] = []
    others: list[TakeoverCandidate] = []
    # Dezenter Hinweis am Termin: bester Vorschlag mit mindestens einer vorausgewählten Pendenz
    hint: TakeoverCandidate | None = None


class TakeoverReason(BaseModel):
    code: str
    # Name der Funktion nur bei Sicht auf die Funktions-Liste
    function: str | None = None


class TakeoverRow(BaseModel):
    source_todo_id: uuid.UUID
    task: str
    kind: Literal["linked", "protocol", "package", "submission"]
    preselected: bool
    already_taken: bool
    collective: bool
    assignee_ids: list[uuid.UUID]
    reasons: list[TakeoverReason]
    due_date: date | None = None
    due_event: bool = False
    due_marker: str | None = None
    offset_days: int | None = None
    due_in_past: bool = False
    file_count: int = 0
    tags: list[str] = []


class TakeoverEventRef(BaseModel):
    id: uuid.UUID
    title: str
    event_date: date


class TakeoverProposal(BaseModel):
    source: TakeoverEventRef
    target: TakeoverEventRef
    can_see_people: bool
    rows: list[TakeoverRow]


class TakeoverItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_todo_id: uuid.UUID
    task: str = Field(max_length=TAKEOVER_TASK_MAX)
    assignee_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    due_date: date | None = None
    due_event: bool = False
    keep_marker: bool = False

    _require_task_text = field_validator("task")(require_task_text)


class TakeoverApply(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source_event_id: uuid.UUID
    items: list[TakeoverItem] = Field(min_length=1, max_length=TAKEOVER_ITEMS_MAX)


class TakeoverResult(BaseModel):
    created: int
    skipped: int
