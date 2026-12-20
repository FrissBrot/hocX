"""Schemas der buchübergreifenden Umbuchung / Innentransfer (Paket 5, hocX 1.18).

Betrag als Dezimalzahl in der Anzeigewährung (wie die übrigen Finanz-Eingaben, rappen-genau gerundet);
die Route rechnet in Rappen-Ganzzahlen um, der Dienst bucht ausschliesslich in Rappen."""
from __future__ import annotations

import uuid
from datetime import date

from pydantic import BaseModel

from app.schemas.finance import AmountInput, Reason, TransactionDate, TransactionDescription


class TransferCreate(BaseModel):
    # Geldkonto, von dem das Geld abgeht (Buch A), und Geldkonto, auf das es zugeht (Buch B).
    from_account_id: uuid.UUID
    to_account_id: uuid.UUID
    # Das je Seite gewählte Buch. Pflicht: der Dienst prüft, dass das Konto wirklich zu diesem Buch
    # gehört (sonst Ablehnung), damit ein veraltetes/fremdes Konto nie im falschen Buch landet.
    from_book_id: uuid.UUID
    to_book_id: uuid.UUID
    # Betrag > 0 (der Dienst lehnt <= 0 ab); gleicher Betrag in beiden Büchern.
    amount: AmountInput
    transaction_date: TransactionDate
    description: TransactionDescription


class TransferReverse(BaseModel):
    reason: Reason


class TransferRead(BaseModel):
    transfer_group: uuid.UUID
    out_transaction_id: uuid.UUID
    in_transaction_id: uuid.UUID
    amount_rappen: int
    transaction_date: date


class TransferReverseRead(BaseModel):
    transfer_group: uuid.UUID
    reversal_ids: list[uuid.UUID]
