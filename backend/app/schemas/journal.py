"""Schemas des Journals (Buchhaltung F2, 1.18). Beträge immer als Ganzzahl in Rappen (F0).

Eine Buchung hat ≥ 2 Zeilen; je Zeile genau eine Seite (Soll ``debit_rappen`` oder Haben
``credit_rappen``) > 0, die andere 0. Soll = Haben je Währung prüft der Dienst und der verzögerte
Constraint-Trigger (HX004). Gruppen tragen keine Zeilen (HX005).
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.schemas.finance import MAX_RAPPEN

JournalSource = Literal["journal", "opening"]
LineText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
EntryText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ReversalReason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
TemplateName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Side = Literal["debit", "credit"]


class JournalLineWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: uuid.UUID
    debit_rappen: int = Field(default=0, le=MAX_RAPPEN)
    credit_rappen: int = Field(default=0, le=MAX_RAPPEN)
    text: LineText | None = None
    event_id: uuid.UUID | None = None
    # Aufgabenpaket als zweite, zum Termin orthogonale Kostenstelle (1.18, Paket 3b): nur ein
    # Aufgabenpaket, das die Person sieht (sonst 422 wie unbekannt). Unabhängig vom Termin.
    task_package_id: uuid.UUID | None = None
    # Projekt (1.19 P3): nur ein sichtbares, nicht beendetes Projekt (sonst 422 wie unbekannt)
    project_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one_side(self) -> "JournalLineWrite":
        if self.debit_rappen < 0 or self.credit_rappen < 0:
            raise ValueError("line_amount_negative")
        if (self.debit_rappen > 0) == (self.credit_rappen > 0):
            # beide 0 oder beide > 0: genau eine Seite muss gesetzt sein
            raise ValueError("line_one_side")
        return self


class JournalCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry_date: date
    description: EntryText
    source: JournalSource = "journal"
    lines: list[JournalLineWrite]

    @model_validator(mode="after")
    def _min_lines(self) -> "JournalCreate":
        if len(self.lines) < 2:
            raise ValueError("too_few_lines")
        return self


class JournalReverse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: ReversalReason


class JournalLineRead(BaseModel):
    account_id: uuid.UUID
    account_number: str | None
    account_name: str | None
    is_group: bool
    debit_rappen: int
    credit_rappen: int
    currency: str
    text: str | None
    event_id: uuid.UUID | None
    event_title: str | None = None
    task_package_id: uuid.UUID | None = None
    task_package_name: str | None = None
    project_id: uuid.UUID | None = None
    project_title: str | None = None


class JournalEntryRead(BaseModel):
    id: uuid.UUID
    entry_number: int | None
    entry_date: date
    description: str
    source: str
    currency: str
    total_rappen: int
    # Storno: Verweis auf das Original bzw. auf das Storno dieser Buchung
    reversal_of_id: uuid.UUID | None = None
    reversal_of_number: int | None = None
    reversed_by_id: uuid.UUID | None = None
    reversal_reason: str | None = None
    is_reversal: bool = False
    is_reversed: bool = False
    # Buchung in abgeschlossenem Jahr: nur noch lesbar (kein Storno)
    fiscal_year_closed: bool = False
    # Erscheint im Kassenbuch (Geldkonto-Zeile) als «Journalbuchung Nr. n»
    affects_cashbook: bool = False
    created_at: datetime
    created_by_name: str | None = None
    receipt_count: int = 0
    lines: list[JournalLineRead] = []
    # Innentransfer (1.19, Design Nr. 90): Buch der Gegenseite derselben Umbuchung (Badge + Link im Journal)
    transfer_counterpart_book_id: uuid.UUID | None = None
    transfer_counterpart_book_name: str | None = None


class JournalListRead(BaseModel):
    items: list[JournalEntryRead]
    has_more: bool = False


class JournalTemplateLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: uuid.UUID
    side: Side
    amount_rappen: int | None = Field(default=None, le=MAX_RAPPEN)
    text: LineText | None = None

    @model_validator(mode="after")
    def _amount(self) -> "JournalTemplateLine":
        if self.amount_rappen is not None and self.amount_rappen <= 0:
            raise ValueError("template_amount_invalid")
        return self


class JournalTemplateWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: TemplateName
    lines: list[JournalTemplateLine]

    @model_validator(mode="after")
    def _min_lines(self) -> "JournalTemplateWrite":
        if len(self.lines) < 2:
            raise ValueError("too_few_lines")
        return self


class JournalTemplateLineRead(BaseModel):
    account_id: uuid.UUID
    account_number: str | None
    account_name: str | None
    side: Side
    amount_rappen: int | None
    text: str | None


class JournalTemplateRead(BaseModel):
    id: uuid.UUID
    name: str
    sort_index: int
    lines: list[JournalTemplateLineRead] = []
