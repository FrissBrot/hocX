from __future__ import annotations

import uuid
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, Field, PlainSerializer, field_validator, model_validator

from app.schemas.finance import MAX_AMOUNT

_CENTS = Decimal("0.01")


def _decimal_to_json_float(value: Decimal) -> float:
    """Quantizes to the DB's actual precision (Numeric(15,2)) before the JSON boundary, so a
    Decimal with stray extra digits (e.g. from any future intermediate computation) can't leak
    visible floating-point noise (like 3.499999999999998) into the API response instead of the
    clean 2-decimal value every caller expects."""
    return float(value.quantize(_CENTS, rounding=ROUND_HALF_UP))


FinanceDecimal = Annotated[Decimal, PlainSerializer(_decimal_to_json_float, return_type=float, when_used="json")]

# Fines are always a charge against a participant, never a rebate - unlike
# FinanceTransactionCreate.amount (app/schemas/finance.py), where a negative amount
# intentionally represents an expense. gt=0 rejects zero/negative fine amounts at the API boundary.
PositiveFineAmount = Annotated[Decimal, PlainSerializer(_decimal_to_json_float, return_type=float, when_used="json"), Field(gt=0)]


class AttendanceFineCreate(BaseModel):
    protocol_id: uuid.UUID
    participant_id: uuid.UUID | None = None
    # Name zum Zeitpunkt der Busse (Liste, PDF, Kassenbuch): begrenzt (F-383), grosszügig, weil
    # Anzeigenamen selbst keine Obergrenze haben
    participant_name_snapshot: str = Field(min_length=1, max_length=1000)
    fine_type: Literal["late", "absent"]
    # Ohne use_tariff Pflicht. Mit use_tariff (Protokoll-Editor) bestimmt der Server den Betrag aus
    # dem Tarif der Person (Migration 0172) - die Beträge je Person verlassen den Server nicht.
    amount: PositiveFineAmount | None = None
    use_tariff: bool = False
    account_id: uuid.UUID

    @field_validator("amount")
    @classmethod
    def _amount_fits_column(cls, value: Decimal | None) -> Decimal | None:
        # attendance_fine.amount ist numeric(15,2) mit CHECK amount > 0. PostgreSQL rundet auf
        # Rappen: 0.004 wurde zu 0.00 (CHECK verletzt), 10^14 sprengte die Spalte - beides
        # erst beim INSERT, als 400 plus Eintrag im Fehlerprotokoll. Gleich runden wie die
        # Datenbank (bisher gültige Beträge bleiben gültig) und danach prüfen.
        if value is None:
            return value
        # Obergrenze zuerst: quantize() auf sehr grosse Werte wirft InvalidOperation (kein ValueError)
        if value > MAX_AMOUNT:
            raise ValueError(f"amount must not exceed {MAX_AMOUNT}")
        rounded = value.quantize(_CENTS, rounding=ROUND_HALF_UP)
        if rounded <= 0:
            raise ValueError("amount must be at least 0.01")
        return rounded

    @model_validator(mode="after")
    def _amount_or_tariff(self) -> "AttendanceFineCreate":
        if self.amount is None and not self.use_tariff:
            raise ValueError("amount is required")
        return self


class AttendanceFineRead(BaseModel):
    # Built via explicit keyword construction (FinesRepository._to_read, a joined query
    # row) - every FK field is resolved to a public_id there directly.
    id: uuid.UUID
    protocol_id: uuid.UUID
    participant_id: uuid.UUID | None
    participant_name_snapshot: str
    fine_type: str
    amount: FinanceDecimal
    account_id: uuid.UUID
    status: str
    collected_at: datetime | None
    collected_transaction_id: uuid.UUID | None
    closed_in_protocol_id: uuid.UUID | None = None
    collected_by_user_id: uuid.UUID | None = None
    collected_by_display_name: str | None = None
    can_reopen: bool = False
    # Löschen mit Begründung (MAIN-BE-002)
    delete_comment: str | None = None
    deleted_at: datetime | None = None
    deleted_by_display_name: str | None = None
    delete_requires_reason: bool = False
    can_restore: bool = False
    # Zurückerstattet (0880); can_refund: einkassiert, Rückerstattung möglich
    refunded_at: datetime | None = None
    refund_reason: str | None = None
    can_refund: bool = False
    created_at: datetime


class AttendanceFineListItem(AttendanceFineRead):
    # Eigene Bussen (GET /fines ohne reports.personal): bei einem nicht lesbaren Protokoll leer
    # (fines_repository.list_fines_for_user, B-10)
    protocol_id: uuid.UUID | None  # type: ignore[assignment]
    protocol_number: str | None = None
    protocol_date: str | None = None
    currency_label: str | None = None
    # Herkunftsprotokoll noch nicht abgeschlossen (Entwurf): im Editor sichtbar (meetings.read_drafts),
    # im PDF nicht (E5-Nachtrag) - die Oberfläche markiert solche Bussen.
    origin_draft: bool = False


class OpenFinesCurrencyTotal(BaseModel):
    currency_label: str
    amount: FinanceDecimal
    count: int


class OpenFinesSummary(BaseModel):
    """Offene Bussen fürs Dashboard: Summe je Währung über alle offenen Bussen (serverseitig,
    nicht aus einer Seite der Liste) und Anzahl betroffener Personen."""
    totals: list[OpenFinesCurrencyTotal]
    count: int
    people: int
    own_only: bool


class CollectFinePayload(BaseModel):
    collecting_protocol_id: uuid.UUID | None = None


class FineTariffRead(BaseModel):
    """Zentraler Bussentarif (fine_tariff). Ohne Konto werden keine Bussen erzeugt."""

    account_id: uuid.UUID | None = None
    amount_late: FinanceDecimal = Decimal("0")
    amount_absent: FinanceDecimal = Decimal("0")


class FineTariffUpdate(BaseModel):
    account_id: uuid.UUID | None = None
    amount_late: Decimal = Field(default=Decimal("0"), ge=0, le=100000)
    amount_absent: Decimal = Field(default=Decimal("0"), ge=0, le=100000)


class TemplateFineTariffRead(BaseModel):
    """Bussentarif einer Protokollvorlage (0137). override=False: der Mandantentarif gilt,
    tenant_tariff zeigt ihn zur Orientierung mit an."""

    override: bool = False
    account_id: uuid.UUID | None = None
    amount_late: FinanceDecimal = Decimal("0")
    amount_absent: FinanceDecimal = Decimal("0")
    tenant_tariff: FineTariffRead = FineTariffRead()


class TemplateFineTariffUpdate(BaseModel):
    override: bool = False
    account_id: uuid.UUID | None = None
    amount_late: Decimal = Field(default=Decimal("0"), ge=0, le=100000)
    amount_absent: Decimal = Field(default=Decimal("0"), ge=0, le=100000)


class DeleteFinePayload(BaseModel):
    """Optionaler Body für DELETE /fines/{id}. Begründung ist nur für Bussen aus einem
    abgeschlossenen Protokoll nötig; protocol_id ist das Protokoll, in dem gelöscht wird
    (sonst das nächste offene)."""

    reason: str | None = Field(default=None, max_length=1000)
    protocol_id: uuid.UUID | None = None
