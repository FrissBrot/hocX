"""Kreise aus Listen (hocX 1.16, Paket L1). Spalten werden über ihren Key benannt (wie in
``ListDefinitionRead.columns[].id``), Listen, Kreise und Personen über ihre public_id."""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator

SourceKind = Literal["list_column", "list_entries", "matrix_row", "matrix_columns"]
ListSourceKind = Literal["list_column", "list_entries"]
MatrixSourceKind = Literal["matrix_row", "matrix_columns"]
_KEY = Field(min_length=1, max_length=128)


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
    kind: ListSourceKind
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
    # Matrix «je Spalte ein Kreis»: Spalten-ID
    column_id: str | None = None


class CircleSourceRead(BaseModel):
    id: uuid.UUID
    kind: SourceKind
    # Matrix-Quelle (1.17, L4): Vorlage, Traktandum, Block, Zeile (+ Spalte), geltender und wartender Stand
    template_id: uuid.UUID | None = None
    template_name: str | None = None
    template_element_id: uuid.UUID | None = None
    matrix_block_key: str | None = None
    matrix_block_title: str | None = None
    matrix_row_id: str | None = None
    matrix_row_label: str | None = None
    matrix_column_id: str | None = None
    matrix_column_title: str | None = None
    source_protocol_id: uuid.UUID | None = None
    source_protocol_number: str | None = None
    source_protocol_date: date | None = None
    pending_protocol_id: uuid.UUID | None = None
    pending_protocol_number: str | None = None
    # Block/Zeile fehlt im jüngsten abgeschlossenen Protokoll: kein Abgleich, Kreis bleibt
    missing_in_protocol: bool = False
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


# ── Matrix-Quellen (1.17, Paket L4, services/circle_source_matrix.py) ─────────────────────────


class MatrixAnchor(BaseModel):
    """Personen-Zeile eines Matrix-Blocks einer Sitzungsvorlage: Traktandum (public_id), Block-ID der
    Element-Definition, Zeilen-ID (+ optional Spalten-ID bei «ein Kreis ← eine Spalte»)."""

    template_element_id: uuid.UUID
    block_key: str = Field(min_length=1, max_length=64)
    row_id: str = _KEY
    column_id: str | None = Field(default=None, min_length=1, max_length=128)


class CircleMatrixSetCreate(MatrixAnchor):
    """Je Spalte der Matrix ein Kreis (ohne Spalten-Auswahl ``column_id``). ``column_ids`` (1.18): nur
    die angehakten Spalten; ohne Angabe alle Spalten mit fester Kennung."""

    column_ids: list[str] | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def _no_column(self) -> "CircleMatrixSetCreate":
        if self.column_id is not None:
            raise ValueError("column_id nur bei «ein Kreis ← Zeile»")
        return self


class CircleMatrixPreviewRequest(MatrixAnchor):
    kind: MatrixSourceKind
    circle_id: uuid.UUID | None = None


class MatrixOptionRow(BaseModel):
    id: str
    label: str


class MatrixOptionColumn(BaseModel):
    id: str
    title: str


class MatrixOptionBlock(BaseModel):
    template_element_id: uuid.UUID
    section: str
    block_key: str
    block_title: str
    rows: list[MatrixOptionRow] = []
    columns: list[MatrixOptionColumn] = []
    # Automatische Spalten (participants/events/list): «je Spalte» nur bei list sinnvoll
    auto_columns: str | None = None


class MatrixOptions(BaseModel):
    template_id: uuid.UUID
    template_name: str
    blocks: list[MatrixOptionBlock] = []


class MatrixPreviewCircle(BaseModel):
    name: str
    column_id: str | None = None
    # «Je Spalte»: bestehender Kreis mit gleichem Namen; der neue Kreis heisst dann ``final_name`` («Name (2)»)
    existing_circle_id: uuid.UUID | None = None
    final_name: str | None = None
    people: list[CircleSourcePerson] = []


class MatrixPreview(BaseModel):
    circles: list[MatrixPreviewCircle] = []
    people_count: int = 0
    lacks_read_count: int = 0
    lacks_login_count: int = 0
    list_editor_count: int = 0
    # Stand, aus dem die Vorschau rechnet (jüngstes abgeschlossenes Protokoll); None = noch keines
    protocol_id: uuid.UUID | None = None
    protocol_number: str | None = None
    protocol_date: date | None = None
    missing: bool = False


class MatrixCircleBinding(BaseModel):
    """Kennzeichen an einer gebundenen Matrix-Zeile (Protokoll: block_id; Vorlage: Traktandum + Block)."""

    block_id: uuid.UUID | None = None
    template_element_id: uuid.UUID | None = None
    block_key: str | None = None
    row_id: str
    column_id: str | None = None
    per_column: bool = False
    circles: list[str] = []
    requires_mfa: bool = True
