"""Listen-Import aus CSV/Excel (hocX 1.15): Vorschau und Ergebnis."""
from __future__ import annotations

import uuid
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

TokenStatus = Literal["ok", "ambiguous", "notFound", "notAllowed", "invalid"]
RowAction = Literal["create", "update"]


class ListImportCandidate(BaseModel):
    id: uuid.UUID
    label: str
    inactive: bool = False


class ListImportToken(BaseModel):
    """Ein Wert einer Personen-/Termin-Zelle (eine Zelle «Anna; Max» hat zwei)."""

    text: str
    status: TokenStatus
    id: uuid.UUID | None = None
    label: str | None = None
    candidates: list[ListImportCandidate] = Field(default_factory=list)


class ListImportCell(BaseModel):
    column_id: str
    text: str = ""
    tokens: list[ListImportToken] = Field(default_factory=list)


class ListImportRow(BaseModel):
    index: int  # 0-basierte Datenzeile (Schlüssel der Auswahl beim Import)
    row_number: int  # Zeilennummer in der Datei
    action: RowAction
    cells: list[ListImportCell] = Field(default_factory=list)
    open_count: int = 0  # Werte ohne eindeutige Zuordnung


class ListImportPreview(BaseModel):
    detected_columns: list[str]
    resolved_map: dict[str, str]
    rows: list[ListImportRow]
    create_count: int
    update_count: int
    open_count: int
    skipped_empty: int
    people_allowed: bool
    can_create_people: bool


class ListImportOptions(BaseModel):
    """Form-Feld ``options`` (JSON) des Imports."""

    model_config = ConfigDict(extra="forbid")

    # "<Zeile>:<Spalten-Key>:<Wert-Nr.>" → öffentliche ID der gewählten Person/des Termins
    choices: dict[str, uuid.UUID] = Field(default_factory=dict, max_length=20_000)
    create_missing_people: bool = False
    # Bestehende Einträge über diese Spalte aktualisieren (None = nur anhängen)
    key_column: str | None = Field(default=None, max_length=64)


class ListImportResult(BaseModel):
    created: int
    updated: int
    people_created: int
    open_count: int


class ListImportFormatColumn(BaseModel):
    id: str
    title: str
    value_type: str
    # Bis zu zwei Beispielwerte aus den bestehenden Einträgen (im Importformat); leer = Platzhalter
    examples: list[str] = Field(default_factory=list)


class ListImportFormat(BaseModel):
    columns: list[ListImportFormatColumn]


class ListImportTemplateRequest(BaseModel):
    """Beispieldatei: Kopfzeile aus der Liste, Beispielzeilen aus der Format-Ansicht des Dialogs."""

    model_config = ConfigDict(extra="forbid")

    format: Literal["csv", "xlsx"] = "csv"
    rows: list[Annotated[list[Annotated[str, StringConstraints(max_length=500)]], Field(max_length=50)]] = Field(default_factory=list, max_length=3)
