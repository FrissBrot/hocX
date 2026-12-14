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


# ID einer Auswahl-Option (field_values.OPTION_ID_PATTERN)
_OPTION_ID = r"^[A-Za-z0-9_-]{4,32}$"


def _check_filter(filter_column: str | None, *values: object) -> None:
    """Filter: Spalte und genau ein Wert (Text, Option oder Ja/Nein) - oder gar nichts."""
    given = sum(value is not None for value in values)
    if filter_column is None and given:
        raise ValueError("Filterwert nur mit filter_column")
    if filter_column is not None and given != 1:
        raise ValueError("filter_column braucht genau einen Filterwert (filter_value, filter_option_id oder filter_bool)")


class CircleSourceBind(BaseModel):
    """Ein Kreis ← Personenspalte einer Liste, optional nur Einträge mit «Spalte = Wert»."""

    list_id: uuid.UUID
    person_column: str = Field(min_length=1, max_length=64)
    filter_column: str | None = Field(default=None, max_length=64)
    filter_value: str | None = Field(default=None, max_length=200)
    # Auswahl-Spalte: Option über ihre ID (1.17, L3); Ja/Nein-Spalte: true = «Ja», false = «Nein»
    filter_option_id: str | None = Field(default=None, pattern=_OPTION_ID)
    filter_bool: bool | None = None

    _filter = field_validator("filter_value")(_clean_filter)

    @model_validator(mode="after")
    def _filter_pair(self) -> "CircleSourceBind":
        _check_filter(self.filter_column, self.filter_value, self.filter_option_id, self.filter_bool)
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
    # Auswahl-Spalte: Option über ihre ID (1.17, L3); Ja/Nein-Spalte: true = «Ja», false = «Nein»
    filter_option_id: str | None = Field(default=None, pattern=_OPTION_ID)
    filter_bool: bool | None = None
    # Bestehenden Kreis neu binden: Vorschau zählt dessen von Hand gesetzte Personen nicht doppelt
    circle_id: uuid.UUID | None = None

    _filter = field_validator("filter_value")(_clean_filter)

    @model_validator(mode="after")
    def _filter_pair(self) -> "CircleSourcePreviewRequest":
        _check_filter(self.filter_column, self.filter_value, self.filter_option_id, self.filter_bool)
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
    filter_option_id: str | None = None
    filter_bool: bool | None = None
    missing: bool = False
    # Gefilterte Option gibt es nicht mehr (gelöscht, Werte geleert): Abgleich ruht, Kreis behält
    # seine letzten Mitglieder, bis die Bindung neu gesetzt wird (1.17, L3)
    filter_missing: bool = False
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
