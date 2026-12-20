"""Profil aus Listen und Funktions-Liste (hocX 1.17, P3)."""
from __future__ import annotations

import uuid
from datetime import date

from pydantic import BaseModel, ConfigDict, Field


class ProfileAssignmentRead(BaseModel):
    """Eine Zeile «Funktionen und Zuweisungen»: nur Bezeichnung des Eintrags, Spaltentitel (bei
    mehreren zählenden Personenspalten) und Zeitraum. ``list_id`` nur für Personen mit
    ``meetings.edit`` (Verweis «Liste >»)."""

    list_id: uuid.UUID | None = None
    # Journal-Zeile (P10): nur für Personen mit ``meetings.edit`` (Pflege-Aktionen); sonst None.
    assignment_id: uuid.UUID | None = None
    list_name: str
    label: str
    is_function: bool
    value: str
    column_title: str | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    current: bool
    # ``sync`` = abgeglichen, ``manual`` = von Hand nachgetragen (nur diese sind löschbar).
    origin: str = "sync"
    # Eintrag kommt aus der Mitgliederdatenbank (hitobito, P6): in hocX nur lesend, Badge «Verwaltet über …».
    managed: bool = False
    # Darf die betrachtende Person diese Zeile pflegen (Recht ``meetings.edit`` und nicht fremdverwaltet)?
    can_edit: bool = False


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


class AssignmentDateCorrection(BaseModel):
    """``PATCH /list-assignments/{id}``: Datum korrigieren. Beendete Zeile ``valid_from``/``valid_to``,
    laufende nur ``valid_from``. Nicht gesetzte Felder bleiben; ``valid_from=null`` = «seit unbekannt»."""

    model_config = ConfigDict(extra="forbid")

    valid_from: date | None = None
    valid_to: date | None = None
    note: str | None = Field(default=None, max_length=200)


class AssignmentHistoryCreate(BaseModel):
    """``POST /lists/{id}/assignments/history``: frühere Besetzung nachtragen (Eintrag ODER freie
    Bezeichnung, Person, von–bis Pflicht, in der Vergangenheit)."""

    model_config = ConfigDict(extra="forbid")

    person_id: uuid.UUID
    entry_id: uuid.UUID | None = None
    label: str | None = Field(default=None, max_length=500)
    valid_from: date
    valid_to: date
    note: str | None = Field(default=None, max_length=200)


class AssignmentSuccessionCreate(BaseModel):
    """``POST /lists/{id}/entries/{entry}/succession``: Person A → Person B per Datum D."""

    model_config = ConfigDict(extra="forbid")

    from_user: uuid.UUID
    to_user: uuid.UUID
    on_date: date
    column_key: str | None = None
    note: str | None = Field(default=None, max_length=200)


class AssignmentWriteResult(BaseModel):
    """Ergebnis einer Pflege-Aktion (die Oberfläche lädt den Abschnitt danach neu)."""

    assignment_id: uuid.UUID
    valid_from: date | None = None
    valid_to: date | None = None
    current: bool
    origin: str


class AssignmentSuccessionResult(BaseModel):
    entry_id: uuid.UUID
    column_key: str
    closed: int
    opened: int


class EntryAssignmentRow(BaseModel):
    """Eine Verlauf-Zeile eines Listen-Eintrags (Seitenbereich «Verlauf», 1.18, P10)."""

    assignment_id: uuid.UUID
    person: str
    person_id: uuid.UUID | None = None
    valid_from: date | None = None
    valid_to: date | None = None
    current: bool
    origin: str
    note: str | None = Field(default=None, max_length=200)
