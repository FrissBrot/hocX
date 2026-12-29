"""Schemas der Kundenakte (1.19 P5) und der Übernahme aus Rechnungen (E6 b)."""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

_TEXT = Field(default=None, max_length=300)


class ContactWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    first_name: str | None = _TEXT
    last_name: str | None = _TEXT
    function: str | None = _TEXT
    email: str | None = _TEXT
    phone: str | None = Field(default=None, max_length=60)
    is_primary: bool | None = None
    note: str | None = Field(default=None, max_length=4000)

    def changes(self) -> dict:
        return {key: getattr(self, key) for key in self.model_fields_set if key != "lock_version"}


class ContactUpdate(ContactWrite):
    lock_version: int = Field(ge=1)


class ContactArchive(BaseModel):
    model_config = ConfigDict(extra="forbid")

    archived: bool


class ContactRead(BaseModel):
    id: uuid.UUID
    first_name: str | None
    last_name: str | None
    function: str | None
    email: str | None
    phone: str | None
    is_primary: bool
    note: str | None
    archived_at: datetime | None
    anonymized_at: datetime | None
    lock_version: int
    created_at: datetime
    updated_at: datetime


class NoteWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=8000)


class NoteRead(BaseModel):
    id: uuid.UUID
    body: str
    created_at: datetime
    author: str | None
    own: bool


class Suggestion(BaseModel):
    """Vorschlag aus eingetippten Rechnungsempfängern. Adresse nur mit Kontaktdaten-Recht + MFA."""

    key: str
    name: str
    variants: list[str]
    count: int
    last_issue_date: date | None
    has_address: bool
    address_hidden: bool
    street: str | None
    postal_code: str | None
    town: str | None
    similar_id: uuid.UUID | None
    similar_name: str | None


class SuggestionList(BaseModel):
    items: list[Suggestion]
    # Übernehmen braucht Kontaktdaten-Recht + MFA (der neue Partner trägt die Adresse)
    can_adopt: bool


_KEY = Field(pattern=r"^[0-9a-f]{64}$")


class AdoptItem(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = _KEY
    kind: Literal["person", "organization"]


class AdoptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[AdoptItem] = Field(min_length=1, max_length=200)


class AdoptResult(BaseModel):
    created: int
    ids: list[uuid.UUID]


class DismissRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    keys: list[Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]] = Field(min_length=1, max_length=200)


class DismissResult(BaseModel):
    dismissed: int
