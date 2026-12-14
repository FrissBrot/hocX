"""Kreise aus Listen (hocX 1.16, Paket L1). Spalten werden über ihren Key benannt (wie in
``ListDefinitionRead.columns[].id``), Listen, Kreise und Personen über ihre public_id."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

SourceKind = Literal["list_column", "list_entries"]


def _clean_filter(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    return value or None


class CircleSourceBind(BaseModel):
    """Ein Kreis ← Personenspalte einer Liste, optional nur Einträge mit «Spalte = Wert»."""

    list_id: uuid.UUID
    person_column: str = Field(min_length=1, max_length=64)
    filter_column: str | None = Field(default=None, max_length=64)
    filter_value: str | None = Field(default=None, max_length=200)

    _filter = field_validator("filter_value")(_clean_filter)

    @model_validator(mode="after")
    def _filter_pair(self) -> "CircleSourceBind":
        if (self.filter_column is None) != (self.filter_value is None):
            raise ValueError("filter_column und filter_value nur zusammen")
        return self


class CircleSetCreate(BaseModel):
    """Je Eintrag einer Gruppenliste ein Kreis: Name aus der Bezeichnungsspalte, Mitglieder aus der
    Personenspalte."""

    list_id: uuid.UUID
    label_column: str = Field(min_length=1, max_length=64)
    person_column: str = Field(min_length=1, max_length=64)


class CircleSourcePreviewRequest(BaseModel):
    kind: SourceKind
    list_id: uuid.UUID
    person_column: str = Field(min_length=1, max_length=64)
    label_column: str | None = Field(default=None, max_length=64)
    filter_column: str | None = Field(default=None, max_length=64)
    filter_value: str | None = Field(default=None, max_length=200)
    # Bestehenden Kreis neu binden: Vorschau zählt dessen von Hand gesetzte Personen nicht doppelt
    circle_id: uuid.UUID | None = None

    _filter = field_validator("filter_value")(_clean_filter)

    @model_validator(mode="after")
    def _filter_pair(self) -> "CircleSourcePreviewRequest":
        if (self.filter_column is None) != (self.filter_value is None):
            raise ValueError("filter_column und filter_value nur zusammen")
        return self


class CircleSourcePerson(BaseModel):
    id: uuid.UUID
    display_name: str
    # Ohne «Sitzungen ansehen» bzw. ohne Login: geführt, beim Lesen ohne Wirkung (Entscheid 6)
    lacks_read: bool = False
    lacks_login: bool = False


class CircleSourcePreviewCircle(BaseModel):
    # Gruppenliste: Name, den der Kreis bekäme, und ob es ihn schon gibt
    name: str
    entry_id: uuid.UUID | None = None
    existing_circle_id: uuid.UUID | None = None
    people: list[CircleSourcePerson] = []


class CircleSourcePreview(BaseModel):
    circles: list[CircleSourcePreviewCircle] = []
    people_count: int = 0
    lacks_read_count: int = 0
    lacks_login_count: int = 0
    # «N Personen können diese Liste bearbeiten» (meetings.edit, aktiv, mit Login)
    list_editor_count: int = 0


class CircleSourceCircleRef(BaseModel):
    id: uuid.UUID
    name: str
    archived: bool = False
    entry_id: uuid.UUID | None = None


class CircleSourceRead(BaseModel):
    id: uuid.UUID
    kind: SourceKind
    # None = Quelle fehlt (Import ohne die Liste): die Kreise behalten die letzten Mitglieder
    list_id: uuid.UUID | None = None
    list_name: str | None = None
    person_column: str | None = None
    label_column: str | None = None
    filter_column: str | None = None
    filter_value: str | None = None
    missing: bool = False
    last_synced_at: datetime | None = None
    circles: list[CircleSourceCircleRef] = []


class CircleSourceSyncResult(BaseModel):
    circles: int = 0
    added: int = 0
    removed: int = 0
    created: int = 0
    archived: int = 0


class CircleHistoryEntry(BaseModel):
    """Eintrag im Reiter «Verlauf» eines Kreises (aus dem Audit-Log, keine eigene Tabelle)."""

    at: datetime
    action: str
    actor_name: str | None = None
    # Personen als public_id (die Oberfläche löst Namen über die Mitgliederauswahl auf)
    added: list[uuid.UUID] = []
    removed: list[uuid.UUID] = []
    reason: str | None = None
    details: dict = {}


class ListCircleBinding(BaseModel):
    """Kennzeichen an einer Liste: steuert diese Kreise; Bearbeiten verlangt einen MFA-Nachweis."""

    list_id: uuid.UUID
    circles: list[CircleSourceCircleRef] = []
    # Spalten-Keys, die eine Quelle benutzt (Löschen/Typwechsel gesperrt)
    columns: list[str] = []
    requires_mfa: bool = True
