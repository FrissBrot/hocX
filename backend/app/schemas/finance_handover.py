"""Schemas des Kassenübergabe-Assistenten (Paket 6, hocX 1.18).

Beträge rein lesend in Rappen-Ganzzahlen (der Snapshot ist eingefroren, es wird nichts gebucht). Die
Namen der Parteien sind optional (Person per ``public_id`` ODER freier Text), der Stichtag ist ein
Datum, die Bemerkung ist auf 2000 Zeichen begrenzt (wie andere Finanz-Bemerkungen)."""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, StringConstraints

PartyName = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
HandoverNote = Annotated[str, StringConstraints(max_length=2000)]


class HandoverCreate(BaseModel):
    # Stichtag: der Snapshot zählt Buchungen mit transaction_date <= as_of_date.
    as_of_date: date
    # Übergebende/übernehmende Person: entweder eine Person (public_id) oder ein freier Name.
    outgoing_person_id: uuid.UUID | None = None
    incoming_person_id: uuid.UUID | None = None
    outgoing_name: PartyName | None = None
    incoming_name: PartyName | None = None
    note: HandoverNote | None = None


class HandoverNoteUpdate(BaseModel):
    note: HandoverNote | None = None


class HandoverConfirm(BaseModel):
    side: Literal["outgoing", "incoming"]


class HandoverLineRead(BaseModel):
    line_id: uuid.UUID
    account_id: uuid.UUID
    account_name: str
    currency: str
    # Eingefrorener Saldo zum Stichtag (Rappen, kann negativ sein).
    balance_rappen: int
    # Aktuell nachgerechneter Saldo zum selben Stichtag und die Abweichung zum eingefrorenen Wert
    # (für die Anzeige im Schritt «Stand prüfen»; nur bei offenen Übergaben relevant).
    live_balance_rappen: int
    drift_rappen: int


class HandoverTotalRead(BaseModel):
    currency: str
    total_rappen: int


class HandoverConfirmationRead(BaseModel):
    confirmed: bool
    confirmed_at: datetime | None = None
    confirmed_by_name: str | None = None


class HandoverRead(BaseModel):
    id: uuid.UUID
    book_id: uuid.UUID
    as_of_date: date
    status: Literal["open", "confirmed", "cancelled"]
    outgoing_name: str | None = None
    incoming_name: str | None = None
    note: str | None = None
    outgoing: HandoverConfirmationRead
    incoming: HandoverConfirmationRead
    both_confirmed: bool
    confirmed_at: datetime | None = None
    lines: list[HandoverLineRead]
    totals: list[HandoverTotalRead]
    # Mindestens eine Zeile weicht vom aktuell nachgerechneten Stand ab (z. B. rückdatierte Buchung) –
    # Hinweis, vor dem Bestätigen neu zu berechnen. Immer false bei bestätigten/abgebrochenen Übergaben.
    has_drift: bool
    created_at: datetime


class HandoverSummaryRead(BaseModel):
    id: uuid.UUID
    book_id: uuid.UUID
    as_of_date: date
    status: Literal["open", "confirmed", "cancelled"]
    outgoing_name: str | None = None
    incoming_name: str | None = None
    both_confirmed: bool
    confirmed_at: datetime | None = None
    account_count: int
    created_at: datetime
