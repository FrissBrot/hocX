"""Profil aus Listen und Funktions-Liste (hocX 1.17, P3)."""
from __future__ import annotations

import uuid
from datetime import date

from pydantic import BaseModel, ConfigDict


class ProfileAssignmentRead(BaseModel):
    """Eine Zeile «Funktionen und Zuweisungen»: nur Bezeichnung des Eintrags, Spaltentitel (bei
    mehreren zählenden Personenspalten) und Zeitraum. ``list_id`` nur für Personen mit
    ``meetings.edit`` (Verweis «Liste >»)."""

    list_id: uuid.UUID | None = None
    list_name: str
    label: str
    is_function: bool
    value: str
    column_title: str | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    current: bool


class FunctionListOption(BaseModel):
    id: uuid.UUID
    name: str
    entries: int


class FunctionListPreview(BaseModel):
    """Zahlen zur Rückfrage beim Wechsel der Funktions-Liste (1.18)."""

    list_id: uuid.UUID
    name: str
    entries: int
    # Personen, die im Profil die Einträge dieser Liste sehen
    people: int
    # Lesekreise, die an der Liste hängen (bleiben an ihr gebunden)
    circles: int


class FunctionListSettings(BaseModel):
    current: FunctionListOption | None = None
    candidates: list[FunctionListOption]


class FunctionListUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    list_id: uuid.UUID
