"""Schemas der Abschreibungen (Anlagegüter, 1.18 Paket 4). Beträge immer als Ganzzahl in Rappen (F0).

Eine Anlage wird linear über die Nutzungsdauer abgeschrieben, nur in doppischen Büchern. Der
Abschreibungsplan (Soll je Jahr, Buchwert, bereits gebucht) kommt aus ``depreciation_math.plan`` und
den tatsächlichen Jahresbuchungen – nie vom Client.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

AssetName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
AssetDescription = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000)]
ReversalReason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
FirstYearMode = Literal["full", "prorata"]

# Anschaffungswert und Nutzungsdauer: harte Grenzen (Rechenkern erlaubt 1..100 Jahre, Wert > 0).
AcquisitionValue = Annotated[int, Field(gt=0, le=10**15)]
UsefulLife = Annotated[int, Field(ge=1, le=100)]


class AssetAccountRef(BaseModel):
    id: uuid.UUID
    number: str | None
    name: str | None


class AssetCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: AssetName
    acquisition_value_rappen: AcquisitionValue
    acquisition_date: date
    useful_life_years: UsefulLife
    asset_account_id: uuid.UUID
    depreciation_account_id: uuid.UUID
    first_year_mode: FirstYearMode = "full"
    description: AssetDescription | None = None


class AssetUpdate(BaseModel):
    """Alle Felder optional (PATCH). Nach der ersten Buchung lehnt der Dienst/Trigger die Änderung der
    finanzrelevanten Felder ab (HX014); Name, Beschreibung und Archiv bleiben immer änderbar."""

    model_config = ConfigDict(extra="forbid")

    name: AssetName | None = None
    acquisition_value_rappen: AcquisitionValue | None = None
    acquisition_date: date | None = None
    useful_life_years: UsefulLife | None = None
    asset_account_id: uuid.UUID | None = None
    depreciation_account_id: uuid.UUID | None = None
    first_year_mode: FirstYearMode | None = None
    description: AssetDescription | None = None
    is_archived: bool | None = None


class DepreciationPeriodRead(BaseModel):
    """Eine Jahresperiode des Abschreibungsplans mit Soll (Plan) und bereits gebuchtem Stand."""

    year: int
    # Plan (unabhängig von den Buchungen): Soll dieser Periode und Buchwert Anfang/Ende.
    depreciation_rappen: int
    opening_rappen: int
    closing_rappen: int
    # Tatsächlich gebucht (aktive Buchung): Betrag, Verweis, ob buchbar bzw. durch Jahressperre gesperrt.
    booked: bool
    booked_rappen: int
    booked_entry_id: uuid.UUID | None = None
    booked_entry_number: int | None = None
    year_closed: bool
    can_book: bool


class AssetRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    acquisition_value_rappen: int
    acquisition_date: date
    useful_life_years: int
    method: str
    first_year_mode: FirstYearMode
    currency: str
    asset_account: AssetAccountRef
    depreciation_account: AssetAccountRef
    is_archived: bool
    # Kurzfassung des Plans für die Liste: gebucht, Restbuchwert, nächstes buchbares Jahr.
    booked_total_rappen: int
    residual_rappen: int
    fully_depreciated: bool
    next_bookable_year: int | None
    created_at: datetime
    lock_version: int


class AssetPlanRead(BaseModel):
    asset: AssetRead
    periods: list[DepreciationPeriodRead]


class DepreciationBook(BaseModel):
    model_config = ConfigDict(extra="forbid")

    year: int


class DepreciationReverse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: ReversalReason
