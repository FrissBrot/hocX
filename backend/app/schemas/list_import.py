"""Listen-Import aus CSV/Excel (hocX 1.15): Vorschau und Ergebnis."""
from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TokenStatus = Literal["ok", "ambiguous", "notFound", "notAllowed", "invalid", "newOption"]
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
    # «invalid» (1.17): notNumber, notDate, notBoolean, unknownOption, optionLimit, tooLong
    reason: str | None = None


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
    # Pflichtspalten ohne gültigen Wert (neue Zeile wird dann ausgelassen, Entscheid F8)
    missing_required: list[str] = Field(default_factory=list)


class ListImportPreview(BaseModel):
    detected_columns: list[str]
    resolved_map: dict[str, str]
    rows: list[ListImportRow]
    create_count: int
    update_count: int
    open_count: int
    invalid_count: int = 0  # Zellen, die nicht zum Typ passen (bleiben leer)
    skip_count: int = 0  # neue Zeilen ohne Pflichtwert (ohne Auswahl in der Vorschau)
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
    # Auswahl-Spalten: unbekannte Werte als neue Optionen anlegen (bis zur Grenze, 1.17)
    create_missing_options: bool = True


class ListImportResult(BaseModel):
    created: int
    updated: int
    people_created: int
    open_count: int
    skipped: int = 0  # ausgelassen: Pflichtwert fehlt
    invalid: int = 0  # Zellen, die nicht zum Typ passten (leer importiert)
    options_created: int = 0  # neue Optionen in Auswahl-Spalten


class ListImportFormatColumn(BaseModel):
    """Wie ImportFormatColumn des Termin-Imports (components/import/import-format-example.tsx):
    ``format`` ist die Art (importFormat.kinds.<format>), hier der Spaltentyp der Liste."""

    field: str
    header: str
    format: str
    required: bool = False


class ListImportFormat(BaseModel):
    columns: list[ListImportFormatColumn]
    # Zwei Beispielzeilen: Werte aus bestehenden Einträgen, sonst neutrale Platzhalter
    rows: list[list[str]]


# ── Neue Liste aus Datei (1.16) ─────────────────────────────────────────────────────────────


class ListFromFileColumn(BaseModel):
    """Eine Spalte der Datei im Dialog «Neue Liste aus Datei»: Spaltenkopf der Datei (``source``),
    Name und Typ der neuen Spalte, ``include`` = übernehmen."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1, max_length=300)
    title: str = Field(min_length=1, max_length=200)
    value_type: Literal["text", "participant", "participants", "event", "number", "date", "choice", "boolean"] = "text"
    include: bool = True


class ListFromFileColumnRead(ListFromFileColumn):
    # Spalten-ID in der Vorschau (``ListImportCell.column_id`` und Auswahl-Schlüssel)
    key: str


class ListFromFileSpec(BaseModel):
    """Form-Feld ``spec`` (JSON) von Vorschau und Anlegen. Ohne Spalten schlägt die Vorschau sie vor."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=200)
    columns: list[ListFromFileColumn] = Field(default_factory=list, max_length=50)
    # Wie ListImportOptions.choices, Spalten-ID aus der Vorschau
    choices: dict[str, uuid.UUID] = Field(default_factory=dict, max_length=20_000)
    create_missing_people: bool = False


class ListFromFilePreview(BaseModel):
    columns: list[ListFromFileColumnRead]
    max_columns: int
    preview: ListImportPreview


class ListFromFileResult(BaseModel):
    list_id: uuid.UUID
    created: int
    people_created: int
    open_count: int
    invalid: int = 0
