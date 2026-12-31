from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any, ClassVar, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.models.entities import Tenant
from app.schemas.base import PublicIdModel, reject_null
from app.schemas.protocol import PgInteger

# Gleiche Reihenfolge wie services/field_values.FIELD_TYPES (Test prüft das)
ListValueType = Literal["text", "participant", "participants", "event", "number", "date", "choice", "boolean"]


MAX_LIST_NAME = 200  # wie ListColumnCreate.title
MAX_LIST_DESCRIPTION = 5000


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
    # Einstellungen des Typs (Zahl: decimals/unit, Auswahl: options[{id, label}]) und Pflicht (1.17)
    config: dict[str, Any] = Field(default_factory=dict)
    is_required: bool = False
    # Pflichtspalte: Anzahl Einträge ohne Wert (Bestand wird nur markiert, Entscheid F2)
    missing_count: int = 0
    # Zahlspalte: exakte Summe aller Einträge als Dezimaltext («1234.5»), sonst null; Anzeige im
    # Client nach config (Nachkommastellen, Einheit)
    total: str | None = None


class ListColumnCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    value_type: ListValueType = "text"
    # Form und Grenzen prüft services/field_values.normalize_config
    config: dict[str, Any] | None = None
    is_required: bool = False

    _title_not_blank = field_validator("title")(_strip_not_blank)


class ListColumnUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    value_type: ListValueType | None = None
    # Ganze Einstellungen ersetzen; Optionen mit bekannter id behalten sie, neue bekommen eine vom Server
    config: dict[str, Any] | None = None
    is_required: bool | None = None
    # Auswahl (1.17 L2): wegfallende, noch gewählte Optionen -> Ziel-Option (umhängen) oder null
    # (Werte leeren). Ohne Eintrag für eine benutzte Option antwortet die API 409 mit der Anzahl.
    option_moves: dict[Annotated[str, StringConstraints(max_length=32)], Annotated[str, StringConstraints(max_length=32)] | None] | None = Field(default=None, max_length=50)
    # Umwandlung (1.17 L4) bei Typwechsel Text <-> Zahl/Datum/Auswahl/Ja-Nein: Werte umrechnen statt
    # leeren. «clear_failing» leert Unpassendes (Entscheid F7), «strict» bricht dann mit 409 ab.
    convert: Literal["clear_failing", "strict"] | None = None

    _title_not_blank = field_validator("title")(_strip_not_blank)


class ListColumnConvertRequest(BaseModel):
    """Vorschau einer Umwandlung (POST, schreibt nichts)."""

    model_config = ConfigDict(extra="forbid")

    value_type: ListValueType
    config: dict[str, Any] | None = None


class ListColumnConvertExample(BaseModel):
    text: str
    result: str


class ListColumnConvertPreview(BaseModel):
    target: str
    total: int  # Einträge der Liste
    filled: int  # davon mit Wert in der Spalte
    convertible: int  # passt
    failing: int  # passt nicht (wird beim Umwandeln geleert)
    empty: int
    examples: list[ListColumnConvertExample]  # bis 5 Beispiele «vorher → nachher»
    failing_examples: list[str]  # bis 20 verschiedene unpassende Werte
    options: list[str]  # Auswahl: Optionen aus den vorhandenen Werten
    too_many_options: bool
    locked: bool  # Spalte bestimmt Lesekreis-Mitglieder: Umwandlung gesperrt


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
    # Auf (tenant_id, name) liegt ein Unique-Index: ein extrem langer Name sprengte dessen Zeilengrösse (500)
    name: str = Field(max_length=MAX_LIST_NAME)
    description: str | None = Field(default=None, max_length=MAX_LIST_DESCRIPTION)

    # Startspalten; ohne Angabe eine Text-Spalte (Titel aus der UI, z. B. «Name»)
    columns: list[ListColumnCreate] = Field(default_factory=list, max_length=20)
    # Stufe beim Anlegen (1.18, P5): 1 intern (Standard), 2 vertraulich
    classification: Literal[1, 2] = 1


class ListDefinitionUpdate(BaseModel):
    # Unbekannte Felder (z. B. alte column_one_value/first_value) ablehnen statt still zu
    # verwerfen - sonst gingen Daten alter Clients unbemerkt verloren (Migration 0186).
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=MAX_LIST_NAME)
    description: str | None = Field(default=None, max_length=MAX_LIST_DESCRIPTION)
    is_active: bool | None = None
    is_group_source: bool | None = None
    # NOT-NULL-Spalten: Weglassen ja, ausdrückliches null nein (sonst IntegrityError im Fehlerprotokoll)
    _reject_null = field_validator("name", "is_active", "is_group_source")(reject_null)
    _name_not_blank = field_validator("name")(_strip_not_blank)
    # Rollen: Spalte, die einen Eintrag benennt / Spalte mit den Verantwortlichen (null = keine)
    label_column_id: str | None = Field(default=None, max_length=64)
    responsible_column_id: str | None = Field(default=None, max_length=64)
    # Profil aus Listen (1.17, P3): Schalter, Bezeichnung im Profil, zählende Personenspalten und
    # Rolle «gültig seit» (Spalten-Keys; leere Liste = Verantwortliche, null = keine «seit»-Spalte)
    show_in_profile: bool | None = None
    profile_label: str | None = Field(default=None, max_length=60)
    profile_person_columns: list[Annotated[str, StringConstraints(max_length=64)]] | None = Field(default=None, max_length=20)
    since_column_id: str | None = Field(default=None, max_length=64)
    _reject_null_profile = field_validator("show_in_profile")(reject_null)


class ListDefinitionRead(PublicIdModel, ListDefinitionBase):
    _fk_models: ClassVar[dict[str, type]] = {"tenant_id": Tenant}

    id: uuid.UUID
    tenant_id: uuid.UUID
    content_version: int
    columns: list[ListColumnRead] = Field(default_factory=list)
    label_column_id: str | None = None
    responsible_column_id: str | None = None
    # Profil aus Listen (1.17, P3): system_key 'function' = Funktions-Liste (nicht löschbar,
    # Kernspalten geschützt, immer im Profil); Spalten als Keys, wirksam aufgelöst
    show_in_profile: bool = False
    profile_label: str | None = None
    profile_person_columns: list[str] = Field(default_factory=list)
    since_column_id: str | None = None
    system_key: Literal["function"] | None = None
    protected_column_ids: list[str] = Field(default_factory=list)
    # Klassifizierung (1.18, P5): wirksame Stufe (1 intern, 2 vertraulich); can_lower nur in GET /lists
    # und PUT …/classification mit der Person gesetzt (Senken: settings.manage); review_hint = Hinweis
    # «Prüfen, ob vertraulich» (interne Liste mit heiklem Spaltentitel)
    classification: int = 1
    can_lower: bool = False
    review_hint: bool = False
    created_at: datetime
    updated_at: datetime

    @field_validator("label_column_id", "responsible_column_id", mode="before")
    @classmethod
    def _role_key_only(cls, value: object) -> object:
        # Aus dem ORM-Objekt kommt die interne Spalten-ID (Zahl); nach aussen geht nur der
        # Spalten-Key, den ListService._definition_read einsetzt - die Zahl nie ausgeben.
        return None if isinstance(value, int) else value


class ListClassificationChange(BaseModel):
    """Stufe einer Liste ändern (1.18, P5): 1 intern, 2 vertraulich; Senken mit Begründung."""

    model_config = ConfigDict(extra="forbid")

    classification: Literal[1, 2]
    reason: str | None = Field(default=None, max_length=500)


class ListEntryBase(BaseModel):
    # INTEGER-Spalte: ohne Grenze scheiterte ein Wert über 2^31-1 erst in der Datenbank (DataError,
    # 400 plus Fehlerprotokoll; Nachtlauf 2026-12-10)
    sort_index: PgInteger = Field(default=0)
    # Spalten-Key -> Wert ({"text_value"}, {"participant_id"}, {"participant_ids"}, {"event_id"},
    # {"number_value"}, {"date_value": "JJJJ-MM-TT"}, {"option_id"}, {"bool_value"}; services/field_values)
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
    # Keys der Pflichtspalten ohne Wert (Altbestand; neue Einträge sind vollständig)
    missing_required: list[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
