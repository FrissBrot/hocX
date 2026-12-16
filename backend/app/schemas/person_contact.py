"""Kontaktdaten der Personen (1.17, P1, services/person_contact_service.py)."""
from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ContactField = Literal["nickname", "birthdate", "phone_mobile", "phone_other", "address_extra", "street", "zip", "town", "country"]
ContactSource = Literal["self", "manual", "import", "hitobito", "retention"]


class PersonContactRead(BaseModel):
    """Übername immer; Adresse, Telefon, Geburtsdatum nur für die Person selbst bzw. mit
    participants.contact_details und MFA-Nachweis (sonst gibt es die Route nicht)."""

    nickname: str | None = None
    birthdate: date | None = None
    phone_mobile: str | None = None
    phone_other: str | None = None
    address_extra: str | None = None
    street: str | None = None
    zip: str | None = None
    town: str | None = None
    country: str | None = None
    updated_at: datetime | None = None


class PersonContactUpdate(BaseModel):
    """Nur übergebene Felder werden geändert; leerer Wert oder null entfernt den Wert. Telefon in
    beliebiger Schreibweise (gespeichert als +41791234567), Land als ISO-Code (Vorgabe CH)."""

    model_config = ConfigDict(extra="forbid")

    nickname: str | None = Field(default=None, max_length=200)
    birthdate: date | None = None
    phone_mobile: str | None = Field(default=None, max_length=40)
    phone_other: str | None = Field(default=None, max_length=40)
    address_extra: str | None = Field(default=None, max_length=400)
    street: str | None = Field(default=None, max_length=400)
    zip: str | None = Field(default=None, max_length=40)
    town: str | None = Field(default=None, max_length=200)
    country: str | None = Field(default=None, max_length=10)

    def changes(self) -> dict[str, object]:
        return {field: getattr(self, field) for field in self.model_fields_set}


class PersonContactChangeRead(BaseModel):
    field: ContactField
    old_value: str | None = None
    new_value: str | None = None
    source: ContactSource
    changed_at: datetime
    actor_name: str | None = None


class PersonContactErase(BaseModel):
    """«Wert samt Verlauf entfernen» (Löschbegehren)."""

    model_config = ConfigDict(extra="forbid")

    field: ContactField


class PersonContactEraseResult(BaseModel):
    field: ContactField
    history_removed: int
