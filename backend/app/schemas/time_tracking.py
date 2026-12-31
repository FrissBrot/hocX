"""Schemas der Zeiterfassung (1.19 P6). Fachliche Prüfung/Normalisierung im Dienst (time_service)."""
from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TimeStatus = Literal["draft", "submitted", "approved", "rejected", "billed"]
GroupBy = Literal["project", "person", "activity"]

_MAX_RATE = 100_000_000


class Changes(BaseModel):
    model_config = ConfigDict(extra="forbid")

    def changes(self) -> dict:
        return {key: getattr(self, key) for key in self.model_fields_set if key not in ("lock_version", "reason")}


class TimeSettingsRead(BaseModel):
    rounding_unit: int
    # «Text ist Pflicht» und Erinnerung Montag 07:00 für die Vorwoche (Migration 2470)
    text_required: bool = False
    week_reminder: bool = True
    lock_version: int


class TimeSettingsUpdate(BaseModel):
    """Nur übergebene Felder ändern sich (mindestens eines)."""

    model_config = ConfigDict(extra="forbid")

    rounding_unit: Literal[15, 6] | None = None
    text_required: bool | None = None
    week_reminder: bool | None = None
    lock_version: int = Field(ge=0)


class ActivityFields(Changes):
    name: str | None = Field(default=None, max_length=200)
    billable_default: bool | None = None
    rate_rappen: int | None = Field(default=None, ge=0, le=_MAX_RATE)
    sort_index: int | None = Field(default=None, ge=0, le=10000)
    # Ertragskonto der Rechnungszeilen (None = Konto der Verrechnung); ändern nur mit «Finanzen verwalten»
    income_account_id: uuid.UUID | None = None


class ActivityCreate(ActivityFields):
    name: str = Field(max_length=200)


class ActivityUpdate(ActivityFields):
    lock_version: int = Field(ge=1)


class ActivityAccountRead(BaseModel):
    id: uuid.UUID
    number: str | None
    name: str | None
    book_id: uuid.UUID | None = None


class ActivityRead(BaseModel):
    id: uuid.UUID
    name: str
    billable_default: bool
    rate_rappen: int | None = None
    # Nur für Einrichtung und «Alle Zeiten ansehen» (wie der Grundsatz); None = Konto der Verrechnung
    income_account: ActivityAccountRead | None = None
    # Konto hinterlegt (ohne Einzelheiten, für «Zeiterfassung einrichten» ohne Leserecht Finanzen)
    has_income_account: bool = False
    sort_index: int
    archived_at: datetime | None = None
    lock_version: int


class RateCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    valid_from: date
    rate_rappen: int = Field(ge=0, le=_MAX_RATE)
    project_id: uuid.UUID | None = None
    partner_id: uuid.UUID | None = None


class RateRead(BaseModel):
    id: uuid.UUID
    valid_from: date
    rate_rappen: int
    scope: Literal["base", "project", "partner"]
    project_id: uuid.UUID | None = None
    partner_id: uuid.UUID | None = None


class EntryFields(Changes):
    project_id: uuid.UUID | None = None
    activity_id: uuid.UUID | None = None
    work_date: date | None = None
    minutes: int | None = Field(default=None, ge=1, le=1440)
    start_time: time | None = None
    end_time: time | None = None
    break_minutes: int | None = Field(default=None, ge=0, le=1440)
    billable: bool | None = None
    description: str | None = Field(default=None, max_length=4000)


class EntryCreate(EntryFields):
    project_id: uuid.UUID
    activity_id: uuid.UUID
    work_date: date
    # Erfassung für eine Person ohne Login (nur Leitung/Stellvertretung des Projekts); leer = selbst
    person_id: uuid.UUID | None = None


class EntryUpdate(EntryFields):
    lock_version: int = Field(ge=1)


class EntryCorrect(EntryFields):
    reason: str = Field(max_length=2000)
    lock_version: int = Field(ge=1)


class BatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class RejectRequest(BatchRequest):
    reason: str = Field(max_length=2000)


class BatchResult(BaseModel):
    count: int
    submitted: int | None = None
    approved: int | None = None


class Ref(BaseModel):
    id: uuid.UUID | None = None
    name: str


class ProjectRef(BaseModel):
    id: uuid.UUID
    number: int
    title: str


class EntryRead(BaseModel):
    id: uuid.UUID
    person: Ref
    entered_by_other: bool
    project: ProjectRef | None = None
    activity: Ref | None = None
    work_date: date
    start_time: time | None = None
    end_time: time | None = None
    break_minutes: int | None = None
    minutes: int
    rounded_minutes: int
    rounding_unit: int
    billable: bool
    description: str | None = None
    status: TimeStatus
    reject_reason: str | None = None
    submitted_at: datetime | None = None
    decided_at: datetime | None = None
    corrected_at: datetime | None = None
    correction_reason: str | None = None
    # Nur für Freigebende des Projekts und «Alle Zeiten ansehen». Kein Betrag je Eintrag: Beträge nur je Position
    # (Auswertung, time_math Rundungsstelle 2), damit Summen mit Auswertung und Rechnung übereinstimmen.
    rate_rappen: int | None = None
    lock_version: int
    # Nur Benutzerführung (time_service.abilities); die Schreibwege prüfen selbst
    can_edit: bool = False
    can_decide: bool = False
    can_correct: bool = False


class EntryListResponse(BaseModel):
    items: list[EntryRead]
    total: int


class ReportGroup(BaseModel):
    key: Ref | ProjectRef | None = None
    minutes: int
    billable_minutes: int
    entries: int
    amount_rappen: int | None = None


class ReportResponse(BaseModel):
    group_by: GroupBy
    groups: list[ReportGroup]
    minutes: int
    billable_minutes: int
    entries: int
    amount_rappen: int | None = None
    # Rundungsregel des Betrags (time_math, Rundungsstelle 2)
    amount_rule: str = "position_half_up"


class LockRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    month: date
    include_open: bool = False


class LockRead(BaseModel):
    month: date
    locked_at: datetime
    # Wer gesperrt hat (Anzeigename, «Gesperrt am … von …»); None, wenn das Konto gelöscht ist
    locked_by: str | None = None


class ExportRequest(BaseModel):
    """Export immer verschlüsselt (SECURITY-RULES 4.4: Personendaten): Excel mit Passwort oder AES-ZIP (CSV)."""

    model_config = ConfigDict(extra="forbid")

    format: Literal["csv", "xlsx"] = "csv"
    encryption: Literal["excel", "zip"] = "zip"
    password: str = Field(min_length=12, max_length=200)
    date_from: date | None = None
    date_to: date | None = None
    project_id: uuid.UUID | None = None
    person_id: uuid.UUID | None = None
    status: list[TimeStatus] = Field(default_factory=list, max_length=5)


class SuggestionRead(BaseModel):
    """Vorschlag «Zeit aus Termin übernehmen» (Brief 74) - nichts wird automatisch erfasst."""

    event_id: uuid.UUID
    title: str
    work_date: date
    start_time: time | None = None
    end_time: time | None = None
    minutes: int | None = None
    project: ProjectRef


class TimesheetRequest(BaseModel):
    """Stundennachweis-PDF aus der Zeiterfassung (Brief 77): je Projekt oder je Person, Zeitraum, mit/ohne Text,
    Personen und Unterschriftszeilen. Standard: nur freigegebene und verrechnete Zeit."""

    model_config = ConfigDict(extra="forbid")

    date_from: date
    date_to: date
    project_id: uuid.UUID | None = None
    person_id: uuid.UUID | None = None
    mine: bool = False
    status: list[TimeStatus] = Field(default_factory=lambda: ["approved", "billed"], min_length=1, max_length=5)
    with_texts: bool = True
    with_persons: bool = True
    with_signatures: bool = False
    # Personendaten verlassen den Server nur verschlüsselt (SECURITY-RULES 4.4): AES-ZIP mit diesem Passwort
    password: str = Field(min_length=12, max_length=200)

