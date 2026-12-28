"""Listen-Import aus CSV/Excel (hocX 1.15): Vorschau und Ergebnis."""
from __future__ import annotations

import uuid
from datetime import datetime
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


class TabularSheet(BaseModel):
    name: str
    rows: int | None = None


class TabularNote(BaseModel):
    """Hinweis statt stillem Verlust (1.20, T2): formulas, formulas_empty, percent, currency, merged, merged_vertical,
    header_skipped - nur Anzahl und Spaltenköpfe der eigenen Datei."""

    code: str
    count: int = 0
    columns: list[str] = Field(default_factory=list)


class TabularReadingRead(BaseModel):
    sheets: list[TabularSheet] = Field(default_factory=list)
    sheet_index: int | None = None
    header_row: int
    suggested_header_row: int
    notes: list[TabularNote] = Field(default_factory=list)


class ImportedListRef(BaseModel):
    id: uuid.UUID
    name: str
    imported_at: datetime
    active: bool = True


class ListImportSourceFile(BaseModel):
    """Quelldatei aus «Dateien» (1.20, T1): Name, Version, Stufe und Listen, in die sie schon übernommen wurde."""

    id: uuid.UUID
    name: str
    version: int | None = None
    level: int
    imported_lists: list[ImportedListRef] = Field(default_factory=list)


class ImportTargetSuggestion(BaseModel):
    target: Literal["list", "events", "participants", "finance"]
    reason: str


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
    # 1.20 (T1/T2): Blatt, Kopfzeile, Hinweise und Quelldatei aus «Dateien»
    reading: TabularReadingRead | None = None
    source_file: ListImportSourceFile | None = None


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
    # Import-Stapel (1.20, T6): «Rückgängig» 30 Tage
    batch_id: uuid.UUID | None = None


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
    # 1.20 (T3): Zielvorschlag aus den Spaltentiteln; Stufe der neuen Liste (erbt mindestens die der Datei)
    target_suggestion: ImportTargetSuggestion | None = None
    classification: int = 1


class ListFromFileResult(BaseModel):
    list_id: uuid.UUID
    created: int
    people_created: int
    open_count: int
    invalid: int = 0
    batch_id: uuid.UUID | None = None
    classification: int = 1


# ── Import-Stapel der Listen (1.20, T6) ─────────────────────────────────────────────────────


class ListImportFileRef(BaseModel):
    id: uuid.UUID
    name: str
    version: int | None = None


class ListImportBatchRead(BaseModel):
    id: uuid.UUID
    created_at: datetime
    created_by_name: str | None = None
    source: str
    created_count: int
    updated_count: int = 0
    skipped_count: int = 0
    status: Literal["active", "expired", "undone"]
    undone_at: datetime | None = None
    undone_count: int | None = None
    kept_count: int | None = None
    undo_until: datetime
    source_file: ListImportFileRef | None = None


class ListImportKeptEntry(BaseModel):
    id: uuid.UUID
    label: str
    reason: Literal["changed", "linked"]


class ListImportUndoPreview(BaseModel):
    status: Literal["active", "expired", "undone"]
    created_at: datetime
    delete_count: int
    kept_count: int
    kept: list[ListImportKeptEntry] = Field(default_factory=list)
    updated_count: int = 0


class ListImportUndoResult(BaseModel):
    deleted_count: int
    kept_count: int
    kept: list[ListImportKeptEntry] = Field(default_factory=list)
    updated_count: int = 0


class ListSourceFileRead(ListImportFileRef):
    imported_at: datetime
