"""Schemas der Geschäftspartner (1.19 GP1). Fachliche Prüfung/Normalisierung im Dienst."""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PartnerKind = Literal["person", "organization"]
PartnerRole = Literal["debtor", "creditor", "customer", "supplier"]

_TEXT = Field(default=None, max_length=300)


class PartnerFields(BaseModel):
    """Eigene Felder eines Partners (nicht bei Mitglieds-Partnern). Nur gesetzte Felder zählen."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = _TEXT
    first_name: str | None = _TEXT
    last_name: str | None = _TEXT
    address_extra: str | None = _TEXT
    street: str | None = _TEXT
    building_number: str | None = _TEXT
    postal_code: str | None = _TEXT
    town: str | None = _TEXT
    country: str | None = Field(default=None, max_length=8)
    email: str | None = _TEXT
    language: str | None = Field(default=None, max_length=8)
    iban: str | None = Field(default=None, max_length=64)
    note: str | None = Field(default=None, max_length=4000)

    def changes(self) -> dict[str, str | None]:
        return {key: getattr(self, key) for key in self.model_fields_set}


class PartnerCreate(PartnerFields):
    kind: PartnerKind
    member_id: uuid.UUID | None = None
    roles: list[PartnerRole] = Field(default_factory=list, max_length=4)

    def changes(self) -> dict[str, str | None]:
        return {key: getattr(self, key) for key in self.model_fields_set if key not in ("kind", "member_id", "roles")}


class PartnerUpdate(PartnerFields):
    kind: PartnerKind | None = None
    lock_version: int = Field(ge=1)

    def changes(self) -> dict[str, str | None]:
        return {key: getattr(self, key) for key in self.model_fields_set if key not in ("kind", "lock_version")}


class PartnerRolesUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    roles: list[PartnerRole] = Field(max_length=4)


class PartnerListItem(BaseModel):
    id: uuid.UUID
    number: int
    kind: PartnerKind
    display_name: str
    is_member: bool
    roles: list[str]
    status: str
    anonymized: bool


class PartnerListResponse(BaseModel):
    items: list[PartnerListItem]
    total: int


class PartnerRead(BaseModel):
    """Detail. Privatdaten (Adresse, E-Mail, IBAN einer Person) nur mit Kontaktdaten-Recht + MFA:
    sonst ``None`` und ``private_hidden = true``. Bei Mitglieds-Partnern kommen Name/Adresse aus
    der Person (``member_id``)."""

    id: uuid.UUID
    number: int
    kind: PartnerKind
    member_id: uuid.UUID | None
    display_name: str
    name: str | None
    first_name: str | None
    last_name: str | None
    address_extra: str | None
    street: str | None
    building_number: str | None
    postal_code: str | None
    town: str | None
    country: str | None
    email: str | None
    language: str | None
    iban: str | None
    note: str | None
    roles: list[str]
    source: str
    status: str
    archived_at: datetime | None
    anonymized_at: datetime | None
    private_hidden: bool
    lock_version: int
    created_at: datetime
    updated_at: datetime


# ── Zahler-Zuordnung (1.19 GP4) ──────────────────────────────────────────

PayerLinkStatus = Literal["suggested", "confirmed", "rejected", "ended"]


class PayerAssign(BaseModel):
    """Zahler von Hand festlegen (= bestätigt). Genau eines: ``partner_id`` oder ``parent_fallback``
    (Partner «Eltern von <Kind>» an die Adresse des Kindes, Entscheid E1 b)."""

    model_config = ConfigDict(extra="forbid")

    member_id: uuid.UUID
    partner_id: uuid.UUID | None = None
    parent_fallback: bool = False
    valid_from: date | None = None
    # Bisherigen bestätigten Zahler ab heute beenden (sonst 409 payer_other_assigned)
    replace: bool = False


class PayerDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lock_version: int | None = Field(default=None, ge=1)
    replace: bool = False


class PayerLinkRead(BaseModel):
    """Zuordnung ohne Adressen: Name und Nummer des Partners, Name des Mitglieds."""

    id: uuid.UUID
    member_id: uuid.UUID | None
    member_name: str
    partner_id: uuid.UUID
    partner_number: int
    partner_name: str
    status: PayerLinkStatus
    source: str
    valid_from: date
    valid_to: date | None
    confirmed_at: datetime | None
    lock_version: int


class PayerLinkList(BaseModel):
    items: list[PayerLinkRead]
