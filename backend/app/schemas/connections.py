"""Schemas der externen Quellen und Zeitmarker (routes/external_sources.py, routes/time_markers.py).

Zeiten der Zeitmarker gehen als Wanduhrzeit ohne Offset hin und her («2026-07-12T14:00»), damit
kein Browser sie in seine eigene Zone umrechnet. Zugangsdaten stehen nie in einer Antwort.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

AuthMode = Literal["once", "stored", "file", "none", "token"]
# Zuordnung Foto → Aktivität (0355): automatisch nach der Regel oder fest (Mehrfachauswahl)
LinkState = Literal["auto", "manual"]
MarkerKind = Literal["period", "day", "activity", "event", "other"]
_WALL = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$"


class ProviderInfo(BaseModel):
    key: str
    enabled: bool
    host: str
    stored_available: bool
    default_interval_minutes: int
    min_interval_minutes: int
    max_interval_minutes: int


_REGION = r"^[A-Za-z]{2}(-[A-Za-z0-9]{1,12}){1,5}$"


class HolidayConfigIn(BaseModel):
    """Einstellung einer Feiertags-Verbindung (geprüft in holidays.normalize.HolidayConfig.parse)."""

    country: str = Field(pattern=r"^[A-Za-z]{2}$")
    regions: list[str] = Field(default_factory=list, max_length=30)
    groups: list[str] = Field(default_factory=list, max_length=30)
    public: bool = True
    # Neue Quellen: Schulferien aus (1.13); gespeicherte Einstellungen liest normalize.HolidayConfig.parse unverändert
    school: bool = False
    optional: bool = False
    bank: bool = False
    mode: Literal["info", "events"] = "info"
    language: str | None = Field(default=None, max_length=10)
    # Termine voraus laden: None = Standard (bis Ende übernächstes Jahr), sonst Monate ab heute
    months_ahead: Literal[3, 6, 12, 18, 24] | None = None

    @field_validator("regions", "groups")
    @classmethod
    def _codes(cls, value: list[str]) -> list[str]:
        import re

        for item in value:
            if not isinstance(item, str) or not re.match(_REGION, item):
                raise ValueError("invalid code")
        return value


class HolidayConnectionCreate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    display_name: str = Field(min_length=1, max_length=200)
    config: HolidayConfigIn


class HolidayConnectionUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    display_name: str | None = Field(default=None, max_length=200)
    config: HolidayConfigIn | None = None


class HolidayRegionOption(BaseModel):
    code: str
    short: str
    name: str
    category: str
    level: int = 1
    parent: str | None = None


class HolidayCountryOption(BaseModel):
    code: str
    name: str


class HolidayOptions(BaseModel):
    countries: list[HolidayCountryOption]
    country: str
    subdivisions: list[HolidayRegionOption]
    groups: list[HolidayRegionOption]
    # Vorschlag aus den Vereinsdaten (Fotostandorte), sonst CH ohne Region
    suggested_country: str
    suggested_regions: list[str]
    language: str


class HolidayPreviewYear(BaseModel):
    year: int
    events: int
    days: int


class HolidayPreviewItem(BaseModel):
    title: str
    kind: Literal["public", "optional", "bank", "school"]
    starts_on: date
    ends_on: date
    half_day: bool


class HolidayPreview(BaseModel):
    total: int
    years: list[HolidayPreviewYear]
    items: list[HolidayPreviewItem]


class SourceRead(BaseModel):
    id: uuid.UUID
    external_id: str
    title: str
    url: str | None
    enabled: bool
    marker_count: int
    last_success_at: datetime | None
    last_error_code: str | None
    # Zeitraum der Aktivitäten dieser Quelle (Wanduhrzeit wie MarkerRead), None ohne Aktivitäten
    first_starts_at: str | None = None
    last_ends_at: str | None = None


class RolesToFunctionRead(BaseModel):
    """P6 (1.18): Rollen → Funktion je Verbindung (ab Werk aus)."""

    enabled: bool = False
    include: list[str] = Field(default_factory=list)
    merge: dict[str, str] = Field(default_factory=dict)


class PeopleStatusRead(BaseModel):
    """Nur hitobito: Instanz, Ebene, Auswahl (IDs/Rollentypen) und Zähler - keine Personendaten."""

    instance: str
    layer_group_id: str | None
    layer_name: str | None
    group_ids: list[str]
    role_types: list[str]
    linked: int
    ignored: int
    pending: int
    conflicts: int
    # 1.12.2: davon ausgetreten (Austrittsdatum vor heute) bzw. fehlen im letzten Abruf, Austritt
    # noch nicht übernommen
    exited: int = 0
    missing: int = 0
    # P6 (1.18): Kontaktfelder übernehmen (4 Schalter) und Rollen → Funktion; ab Werk alles aus.
    person_fields: dict[str, bool] = Field(default_factory=dict)
    roles_to_function: RolesToFunctionRead = Field(default_factory=RolesToFunctionRead)
    # Ist die Funktions-Liste an einen Lesekreis gebunden? (Einschalten dann nur mit Kreis-Recht)
    function_circle_bound: bool = False


class ConnectionRead(BaseModel):
    id: uuid.UUID
    provider: str
    display_name: str
    status: str
    auth_mode: AuthMode
    instance_host: str
    account_label: str | None
    has_stored_password: bool
    consent_at: datetime | None
    sync_interval_minutes: int
    next_sync_at: datetime | None
    last_attempt_at: datetime | None
    last_success_at: datetime | None
    last_error_code: str | None
    paused_at: datetime | None
    created_at: datetime
    created_by_name: str | None
    is_own: bool
    sources: list[SourceRead]
    # Fotos, die den Aktivitäten dieser Verbindung zugeordnet sind (nur die, die der Aufrufer in
    # der Fotoliste sieht); None ohne «Fotos ansehen» (photos.read)
    photo_count: int | None = None
    # Nur OpenHolidays: Einstellung (Land, Regionen, Arten, Modus) und verknüpfte Termine
    holiday_config: HolidayConfigIn | None = None
    event_count: int | None = None
    modified_event_count: int | None = None
    # Nur hitobito (Mitglieder): Ebene, Auswahl und Zähler
    people: PeopleStatusRead | None = None


class _Login(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    identifier: str = Field(min_length=3, max_length=254)
    # SecretStr: erscheint nie in repr/Logs/Validierungsfehlern
    password: SecretStr = Field(min_length=1, max_length=512)


class CampListRequest(_Login):
    pass


class CampOption(BaseModel):
    external_id: str
    title: str
    url: str | None


class ConnectionCreate(_Login):
    provider: Literal["ecamp3"] = "ecamp3"
    camp_url: str = Field(min_length=12, max_length=500)
    auth_mode: Literal["once", "stored"] = "once"
    # Pflicht bei «stored»: ausdrückliche Zustimmung zum Speichern des Passworts
    consent: bool = False
    display_name: str | None = Field(default=None, max_length=200)
    sync_interval_minutes: int | None = Field(default=None, ge=60, le=1440)


class ConnectionUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    display_name: str | None = Field(default=None, max_length=200)
    sync_interval_minutes: int | None = Field(default=None, ge=60, le=1440)
    auth_mode: AuthMode | None = None
    identifier: str | None = Field(default=None, min_length=3, max_length=254)
    password: SecretStr | None = Field(default=None, min_length=1, max_length=512)
    consent: bool = False


class SyncRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    identifier: str | None = Field(default=None, min_length=3, max_length=254)
    password: SecretStr | None = Field(default=None, min_length=1, max_length=512)


class SyncResult(BaseModel):
    connection: ConnectionRead
    created: int = 0
    updated: int = 0
    deleted: int = 0
    unchanged: int = 0
    # OpenHolidays: von Hand geänderte/gelöschte Termine, die der Abgleich unberührt liess
    kept: int = 0


class SyncRunRead(BaseModel):
    """Ein Eintrag im Verlauf der Abgleiche (Migration 0425). ``error_code`` ist ein kuratierter
    Code (Frontend übersetzt), nie ein Fehlertext."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    trigger: Literal["auto", "manual", "setup", "upload"]
    outcome: Literal["ok", "failed"]
    error_code: str | None = None
    sources: int | None = None
    created: int | None = None
    updated: int | None = None
    deleted: int | None = None
    unchanged: int | None = None
    kept: int | None = None
    started_at: datetime | None = None
    finished_at: datetime


class SourceUpdate(BaseModel):
    enabled: bool


class UpcomingEntryRead(BaseModel):
    """Nächster Eintrag einer Verbindung für die Seitenleiste «Externe Quellen» (heute nur
    OpenHolidays: verknüpfte Termine ab heute, Datum und Titel wie im Termin)."""

    title: str
    starts_on: date
    ends_on: date
    modified: bool = False


class MarkerRead(BaseModel):
    id: uuid.UUID
    origin: Literal["external", "manual", "csv"]
    kind: MarkerKind
    title: str
    description: str | None
    location: str | None
    url: str | None
    starts_at: str
    ends_at: str
    all_day: bool
    tz: str
    source_id: uuid.UUID | None
    source_title: str | None
    provider: str | None
    photo_count: int
    metadata: dict
    editable: bool
    # Termin › Aktivitäten (1.12): bis zu 3 Vorschaubilder, nur mit ?previews=n gefüllt
    preview_thumbnail_urls: list[str] = []


class MarkerPage(BaseModel):
    items: list[MarkerRead]
    total: int


class MarkerWrite(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=300)
    starts_at: str = Field(pattern=_WALL)
    ends_at: str = Field(pattern=_WALL)
    all_day: bool = False
    kind: MarkerKind = "activity"
    location: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)

    @field_validator("starts_at", "ends_at")
    @classmethod
    def _valid(cls, value: str) -> str:
        datetime.fromisoformat(value)
        return value


class CsvPreviewRow(BaseModel):
    line: int
    title: str | None
    starts_at: str | None
    ends_at: str | None
    all_day: bool
    location: str | None
    error: str | None


class CsvPreviewRead(BaseModel):
    columns: dict[str, str | None]
    rows: list[CsvPreviewRow]
    valid: int
    invalid: int


class CsvImportResult(BaseModel):
    created: int
    skipped: int
    invalid: int


class FileMarkerRead(BaseModel):
    marker: MarkerRead
    state: LinkState


class SourceOption(BaseModel):
    id: uuid.UUID
    title: str
    provider: str
    connection_name: str
