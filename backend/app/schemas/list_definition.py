from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.entities import Tenant
from app.schemas.base import PublicIdModel, reject_null
from app.schemas.protocol import PgInteger

ListValueType = Literal["text", "participant", "participants", "event"]


def _strip_not_blank(value: str | None) -> str | None:
    """Namen und Spaltentitel ohne Rand-Leerzeichen; nur Leerzeichen gilt als leer (F-392)."""
    if value is None:
        return value
    cleaned = value.strip()
    if not cleaned:
        raise ValueError("must not be blank")
    return cleaned


class ListColumnRead(BaseModel):
    """Eine Spalte einer Liste. ``id`` ist der Spalten-Key in ``ListEntryRead.values`` und in
    Konfigurationen (Gruppieren, Sortieren, Filtern, feste Spalte)."""

    id: str
    title: str
    value_type: ListValueType
    sort_index: int


class ListColumnCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    value_type: ListValueType = "text"

    _title_not_blank = field_validator("title")(_strip_not_blank)


class ListColumnUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    value_type: ListValueType | None = None

    _title_not_blank = field_validator("title")(_strip_not_blank)


class ListColumnOrder(BaseModel):
    column_ids: list[str] = Field(max_length=20)


class ListColumnUsage(BaseModel):
    kind: str
    label: str
    href: str | None = None


class ListDefinitionBase(BaseModel):
    name: str
    description: str | None = None
    is_active: bool = True
    # Quelle der Gruppenstatistik (Einträge = Termin-Tags, die als Gruppe zählen).
    is_group_source: bool = False


class ListDefinitionCreate(ListDefinitionBase):
    # Unbekannte Felder (z. B. alte column_one_value/first_value) ablehnen statt still zu
    # verwerfen - sonst gingen Daten alter Clients unbemerkt verloren (Migration 0186).
    model_config = ConfigDict(extra="forbid")

    _name_not_blank = field_validator("name")(_strip_not_blank)

    # Startspalten; ohne Angabe eine Text-Spalte (Titel aus der UI, z. B. «Name»)
    columns: list[ListColumnCreate] = Field(default_factory=list, max_length=20)


class ListDefinitionUpdate(BaseModel):
    # Unbekannte Felder (z. B. alte column_one_value/first_value) ablehnen statt still zu
    # verwerfen - sonst gingen Daten alter Clients unbemerkt verloren (Migration 0186).
    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    is_active: bool | None = None
    is_group_source: bool | None = None
    # NOT-NULL-Spalten: Weglassen ja, ausdrückliches null nein (sonst IntegrityError im Fehlerprotokoll)
    _reject_null = field_validator("name", "is_active", "is_group_source")(reject_null)
    _name_not_blank = field_validator("name")(_strip_not_blank)
    # Rollen: Spalte, die einen Eintrag benennt / Spalte mit den Verantwortlichen (null = keine)
    label_column_id: str | None = Field(default=None, max_length=64)
    responsible_column_id: str | None = Field(default=None, max_length=64)


class ListDefinitionRead(PublicIdModel, ListDefinitionBase):
    _fk_models: ClassVar[dict[str, type]] = {"tenant_id": Tenant}

    id: uuid.UUID
    tenant_id: uuid.UUID
    content_version: int
    columns: list[ListColumnRead] = Field(default_factory=list)
    label_column_id: str | None = None
    responsible_column_id: str | None = None
    created_at: datetime
    updated_at: datetime

    @field_validator("label_column_id", "responsible_column_id", mode="before")
    @classmethod
    def _role_key_only(cls, value: object) -> object:
        # Aus dem ORM-Objekt kommt die interne Spalten-ID (Zahl); nach aussen geht nur der
        # Spalten-Key, den ListService._definition_read einsetzt - die Zahl nie ausgeben.
        return None if isinstance(value, int) else value


class ListEntryBase(BaseModel):
    # INTEGER-Spalte: ohne Grenze scheiterte ein Wert über 2^31-1 erst in der Datenbank (DataError,
    # 400 plus Fehlerprotokoll; Nachtlauf 2026-12-10)
    sort_index: PgInteger = Field(default=0)
    # Spalten-Key -> Wert ({"text_value"}, {"participant_id"}, {"participant_ids"}, {"event_id"})
    values: dict[str, dict[str, Any]] = Field(default_factory=dict)


class ListEntryCreate(ListEntryBase):
    # Unbekannte Felder (z. B. alte column_one_value/first_value) ablehnen statt still zu
    # verwerfen - sonst gingen Daten alter Clients unbemerkt verloren (Migration 0186).
    model_config = ConfigDict(extra="forbid")


class ListEntryUpdate(BaseModel):
    # Unbekannte Felder (z. B. alte column_one_value/first_value) ablehnen statt still zu
    # verwerfen - sonst gingen Daten alter Clients unbemerkt verloren (Migration 0186).
    model_config = ConfigDict(extra="forbid")

    sort_index: PgInteger | None = None
    # Nur die genannten Spalten werden geändert; {} leert eine Spalte
    values: dict[str, dict[str, Any]] | None = None


class ListEntryRead(ListEntryBase):
    # Built via explicit keyword construction in ListService._entry_read (values need
    # type-aware id translation - see _denormalize_value), not from_attributes.
    id: uuid.UUID
    list_definition_id: uuid.UUID
    created_at: datetime
    updated_at: datetime
