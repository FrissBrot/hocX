"""Pydantic-Schemas der Beiträge/Rechnungsläufe (F5, 1.18). Beträge als Rappen-Integer (Grundsatz F0).

Lesemodelle baut die Route zusammen; Schreibmodelle verbieten Zusatzfelder und prüfen Querbezüge im
Validator (kuratierte ``ValueError``-Codes, die die Route auf 422 abbildet).
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

DuesRunStatus = Literal["draft", "ready", "issuing", "issued", "cancelled"]
Delivery = Literal["email", "print"]

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
Rappen = Annotated[int, Field(ge=0, le=99_999_999_99)]


# --- Beitragsart -------------------------------------------------------------------------------

class DuesTypeWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    amount_rappen: Rappen
    income_account_id: uuid.UUID
    assign_list_id: uuid.UUID | None = None
    assign_role_id: uuid.UUID | None = None
    priority: Annotated[int, Field(ge=0, le=1000)] = 0

    @model_validator(mode="after")
    def _one_assignment(self):
        # Keine Personenfelder: genau eine Zuordnung (Liste ODER Funktion/Rolle).
        if (self.assign_list_id is None) == (self.assign_role_id is None):
            raise ValueError("assign_required")
        return self


class DuesTypeRead(BaseModel):
    id: uuid.UUID
    name: str
    amount_rappen: int
    income_account_id: uuid.UUID
    income_account_name: str | None
    assign_list_id: uuid.UUID | None
    assign_role_id: uuid.UUID | None
    assign_label: str
    priority: int
    is_archived: bool


class DuesTypeListRead(BaseModel):
    dues_types: list[DuesTypeRead]


# --- Lauf --------------------------------------------------------------------------------------

class DuesRunCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title
    fiscal_year_id: uuid.UUID
    dues_type_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)
    is_followup: bool = False
    issue_date: date | None = None
    due_date: date | None = None


class DuesRunItemPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    excluded: bool | None = None
    amount_rappen: Rappen | None = None


class DuesIssueRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    preview_hash: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class DuesPreview(BaseModel):
    count: int
    sum_rappen: int
    email: int
    print: int
    without_address_email: int
    excluded: int
    total_members: int
    # Rechnungen an einen Zahler statt an das Mitglied (1.19 GP4; ältere Vorschauen ohne Wert = 0)
    payer_routed: int = 0


class DuesRunItemRead(BaseModel):
    id: uuid.UUID
    member_name: str
    dues_type_id: uuid.UUID
    dues_type_name: str
    amount_rappen: int
    excluded: bool
    exclude_reason: str | None
    delivery: Delivery | None
    has_email: bool
    has_address: bool
    # «Rechnung an» (1.19 GP4): Name des tatsächlichen Empfängers (Zahler oder Mitglied), keine Adresse.
    # has_email/has_address gelten für diesen Empfänger.
    bill_to_name: str = ""
    bill_to_payer: bool = False
    invoice_id: uuid.UUID | None
    invoice_number: str | None
    invoice_status: str | None


class DuesRunRead(BaseModel):
    id: uuid.UUID
    book_id: uuid.UUID
    title: str
    status: DuesRunStatus
    fiscal_year_id: uuid.UUID
    issue_date: date | None
    due_date: date | None
    is_followup: bool
    preview: DuesPreview | None
    preview_hash: str | None
    issued_count: int
    total_count: int
    created_at: datetime
    issued_at: datetime | None
    items: list[DuesRunItemRead]


class DuesRunListItem(BaseModel):
    id: uuid.UUID
    title: str
    status: DuesRunStatus
    is_followup: bool
    issue_date: date | None
    due_date: date | None
    total_count: int
    issued_count: int
    sum_rappen: int
    created_at: datetime


class DuesRunListRead(BaseModel):
    runs: list[DuesRunListItem]
