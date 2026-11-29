"""Schemas der externen Quellen und Zeitmarker (routes/external_sources.py, routes/time_markers.py).

Zeiten der Zeitmarker gehen als Wanduhrzeit ohne Offset hin und her («2026-07-12T14:00»), damit
kein Browser sie in seine eigene Zone umrechnet. Zugangsdaten stehen nie in einer Antwort.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

AuthMode = Literal["once", "stored", "file"]
LinkState = Literal["auto", "confirmed", "rejected"]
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


class SourceUpdate(BaseModel):
    enabled: bool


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
    # «Aktivitäten verwalten» (time_markers.manage): Zuordnung bestätigen/entfernen anbieten
    can_decide: bool = False


class FileMarkerDecision(BaseModel):
    state: LinkState


class SourceOption(BaseModel):
    id: uuid.UUID
    title: str
    provider: str
    connection_name: str
