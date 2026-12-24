"""Pydantic-Schemas der Zahlungsaufträge (pain.001-Export, Paket 9, 1.18).

Beträge als Rappen-Integer (Grundsatz F0). Schreibmodelle verbieten zusätzliche Felder; die
fachliche Prüfung (IBAN-Prüfziffer, QRR/SCOR-Referenz, Zeichensatz) macht der Dienst über
``pain001``/``qr_bill`` und liefert kuratierte ``ValueError``-Codes.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ReferenceType = Literal["QRR", "SCOR", "NON"]
PaymentOrderStatus = Literal["draft", "exported"]

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=70)]
Iban = Annotated[str, StringConstraints(strip_whitespace=True, min_length=15, max_length=34)]
Street = Annotated[str, StringConstraints(strip_whitespace=True, max_length=70)]
Building = Annotated[str, StringConstraints(strip_whitespace=True, max_length=16)]
Postal = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=16)]
Town = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=35)]
Country = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=2)]
Reference = Annotated[str, StringConstraints(strip_whitespace=True, max_length=35)]
Message = Annotated[str, StringConstraints(max_length=140)]
AmountRappen = Annotated[int, Field(ge=1, le=99_999_999_999)]


class PaymentOrderLineWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")
    creditor_name: Name
    creditor_street: Street = ""
    creditor_building: Building = ""
    creditor_postal_code: Postal
    creditor_town: Town
    creditor_country: Country = "CH"
    creditor_iban: Iban
    amount_rappen: AmountRappen
    reference_type: ReferenceType = "NON"
    reference: Reference | None = None
    message: Message | None = None


class PaymentOrderCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title
    debtor_name: Name
    debtor_iban: Iban
    account_id: uuid.UUID | None = None
    execution_date: date | None = None
    lines: list[PaymentOrderLineWrite] = Field(default_factory=list, max_length=500)


class PaymentOrderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: Title
    debtor_name: Name
    debtor_iban: Iban
    account_id: uuid.UUID | None = None
    execution_date: date | None = None


class PaymentOrderLineRead(BaseModel):
    id: uuid.UUID
    position: int
    creditor_name: str
    creditor_street: str | None
    creditor_building: str | None
    creditor_postal_code: str
    creditor_town: str
    creditor_country: str
    creditor_iban: str
    amount_rappen: int
    reference_type: ReferenceType
    reference: str | None
    message: str | None
    # Zeile aus einer Lieferantenrechnung (1.19 GP6): gesperrt, Verweis; address_hidden = Privatperson ohne Recht
    supplier_invoice_id: uuid.UUID | None = None
    supplier_invoice_number: str | None = None
    address_hidden: bool = False
    supplier_discount_rappen: int | None = None


class PaymentOrderRead(BaseModel):
    id: uuid.UUID
    book_id: uuid.UUID
    title: str
    debtor_name: str
    debtor_iban: str
    account_id: uuid.UUID | None
    execution_date: date | None
    currency: str
    status: PaymentOrderStatus
    exported_at: datetime | None
    total_rappen: int
    line_count: int
    lines: list[PaymentOrderLineRead]


class PaymentOrderListItem(BaseModel):
    id: uuid.UUID
    title: str
    status: PaymentOrderStatus
    execution_date: date | None
    exported_at: datetime | None
    total_rappen: int
    line_count: int


class PaymentOrderListResponse(BaseModel):
    orders: list[PaymentOrderListItem]
