"""Schemas der hitobito-Anbindung (routes/hitobito_sources.py). Der Service-Token kommt nur im Body
(``SecretStr``: nie in repr, Logs oder Validierungsfehlern) und steht nie in einer Antwort."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.schemas.connections import ConnectionRead

_HOST = r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$"
_ID = r"^[0-9]{1,18}$"
_TYPE = r"^[A-Z][A-Za-z0-9]*(::[A-Z][A-Za-z0-9]*){1,4}$"


class HitobitoInstanceRead(BaseModel):
    host: str
    # midata | jubla | cevi | other (Texte instances.<key> in der Oberfläche)
    key: str
    profile: str
    known: bool


class HitobitoInstances(BaseModel):
    enabled: bool
    token_storage_available: bool
    instances: list[HitobitoInstanceRead]
    default_interval_minutes: int
    min_interval_minutes: int
    max_interval_minutes: int


class _Access(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    host: str = Field(max_length=253, pattern=_HOST)
    token: SecretStr = Field(min_length=20, max_length=200)


class HitobitoOptionsRequest(_Access):
    layer_group_id: str | None = Field(default=None, pattern=_ID)


class HitobitoLayerRead(BaseModel):
    id: str
    name: str
    type: str
    role_count: int


class HitobitoGroupRead(BaseModel):
    id: str
    name: str
    type: str
    parent_id: str | None
    kind: Literal["layer", "child", "simple", "alumni"]
    selectable: bool
    default_on: bool


class HitobitoRoleTypeRead(BaseModel):
    type: str
    label: str
    group_type: str
    category: str
    selectable: bool
    default_on: bool


class HitobitoOptions(BaseModel):
    instance: str
    profile: str
    layers: list[HitobitoLayerRead]
    layer_group_id: str | None
    groups: list[HitobitoGroupRead]
    role_types: list[HitobitoRoleTypeRead]
    warnings: list[str]


class HitobitoSelectionIn(BaseModel):
    layer_group_id: str = Field(pattern=_ID)
    group_ids: list[str] = Field(min_length=1, max_length=200)
    role_types: list[str] = Field(min_length=1, max_length=200)

    def cleaned(self) -> tuple[str, list[str], list[str]]:
        import re

        groups = [item for item in self.group_ids if re.match(_ID, item)]
        types = [item for item in self.role_types if re.match(_TYPE, item)]
        if len(groups) != len(self.group_ids) or len(types) != len(self.role_types):
            raise ValueError("invalid_selection")
        return self.layer_group_id, groups, types


class HitobitoPreviewRequest(_Access):
    selection: HitobitoSelectionIn


class HitobitoCandidateRead(BaseModel):
    id: uuid.UUID
    display_name: str
    has_login: bool


class HitobitoPreviewPerson(BaseModel):
    external_id: str
    first_name: str | None
    last_name: str | None
    # nur mit participants.contacts, sonst None
    email: str | None
    level: Literal["sure", "suggestion", "ambiguous", "new"]
    shared_email: bool
    candidates: list[HitobitoCandidateRead]
    roles: list[str]


class HitobitoPreview(BaseModel):
    layer_name: str
    people: list[HitobitoPreviewPerson]
    only_in_hocx: int
    warnings: list[str]


class HitobitoDecisionIn(BaseModel):
    external_id: str = Field(pattern=_ID)
    action: Literal["link", "create", "ignore", "later"]
    participant_id: uuid.UUID | None = None


class HitobitoConnectionCreate(_Access):
    selection: HitobitoSelectionIn
    # Pflicht: «Ich bin berechtigt, diese Daten für den Verein in hocX zu nutzen.» (Plan 6)
    consent: bool = False
    decisions: list[HitobitoDecisionIn] = Field(default_factory=list, max_length=2000)
    display_name: str | None = Field(default=None, max_length=200)
    sync_interval_minutes: int | None = Field(default=None, ge=60, le=1440)


class HitobitoConnectionUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    display_name: str | None = Field(default=None, max_length=200)
    sync_interval_minutes: int | None = Field(default=None, ge=60, le=1440)
    # Token ersetzen (nach Ablehnung oder Wechsel der verantwortlichen Person), nur mit Zustimmung
    token: SecretStr | None = Field(default=None, min_length=20, max_length=200)
    consent: bool = False
    paused: bool | None = None
    selection: HitobitoSelectionIn | None = None


class HitobitoPersonRef(BaseModel):
    id: uuid.UUID
    display_name: str
    has_login: bool


class HitobitoConflictRead(BaseModel):
    id: uuid.UUID
    kind: Literal["field", "exit", "return", "email_login", "match"]
    field: str
    person: HitobitoPersonRef | None
    # Name aus hitobito (nur bei «match»: Person noch nicht in hocX)
    external_name: str | None
    hocx_value: str | None
    external_value: str | None
    shared_email: bool = False
    candidate: HitobitoPersonRef | None
    created_at: datetime


class HitobitoConflictPage(BaseModel):
    items: list[HitobitoConflictRead]
    total: int


class HitobitoResolveRequest(BaseModel):
    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    # «keep» (hocX behalten) gibt es seit der Datenhoheit 1.12 nicht mehr (400 invalid_action)
    action: Literal["take", "keep", "unlink", "link", "create", "ignore"]
    participant_id: uuid.UUID | None = None


class HitobitoResolveResult(BaseModel):
    resolved: int
    failed: int
    codes: list[str]
    connection: ConnectionRead


class HitobitoSyncResult(BaseModel):
    connection: ConnectionRead
    created: int
    updated: int
    deleted: int
    unchanged: int
    kept: int
    linked: int
    exited: int
    pending: int
    conflicts: int
    errors: int


class HitobitoPersonLinkRead(BaseModel):
    """Verknüpfte bzw. ignorierte hitobito-Person (Verbindungsverwaltung, 1.12). Bei ``ignored``
    ist ``person`` das bisherige Mitglied, falls die Verknüpfung von Hand aufgehoben wurde."""

    id: uuid.UUID
    state: Literal["linked", "ignored"]
    external_id: str
    person: HitobitoPersonRef | None
    url: str | None
    updated_at: datetime
    # 1.13 «Fehlen im letzten Abruf» (state=missing): zuletzt im Abruf gesehen, Zahl der Läufe ohne
    # die Person und wie der Austritt übernommen wird («next_sync»: beim Abgleich ``exit_expected_at``,
    # «confirmation»: wartet auf Bestätigung, «paused»: Abgleich pausiert)
    last_seen_on: date | None = None
    missing_runs: int | None = None
    exit_status: Literal["next_sync", "confirmation", "paused"] | None = None
    exit_expected_at: datetime | None = None


class HitobitoPersonLinkPage(BaseModel):
    items: list[HitobitoPersonLinkRead]
    total: int


class HitobitoRelinkRequest(BaseModel):
    # link: mit bestehendem Mitglied (participant_id), reevaluate: beim nächsten Abgleich wie neu
    action: Literal["link", "reevaluate"]
    participant_id: uuid.UUID | None = None


class HitobitoLinkActionResult(BaseModel):
    result: str
    connection: ConnectionRead | None = None


class HitobitoPersonFieldsUpdate(BaseModel):
    """P6 (1.18): welche Kontaktfelder die Verbindung übernimmt (ab Werk alle aus)."""

    nickname: bool = False
    address: bool = False
    phone: bool = False
    birthdate: bool = False


class HitobitoRolesToFunctionUpdate(BaseModel):
    """P6 (1.18): Rollen → Funktion. ``include`` = gezählte Rollentypen (leer = alle gewählten),
    ``merge`` = Rollentyp → Ziel (zusammenlegen). ``confirm_circle`` bestätigt «Leserechte folgen dann
    hitobito», falls die Funktions-Liste kreisgebunden ist."""

    enabled: bool = False
    include: list[str] = Field(default_factory=list, max_length=200)
    merge: dict[str, str] = Field(default_factory=dict)
    confirm_circle: bool = False
