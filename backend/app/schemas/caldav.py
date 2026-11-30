"""Verwaltung der Verbindungen «Pendenzen in Apple Erinnerungen» (CalDAV, routes/caldav_connections.py)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.base import reject_nul_characters


class CalDavConnectionWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Gerätename (Vorschlag im Assistenten, z. B. «iPhone») und Name der Liste in der App - beide
    # vom Frontend in der UI-Sprache vorbelegt
    name: str = Field(min_length=1, max_length=200)
    list_name: str = Field(min_length=1, max_length=200)
    todo_scope: Literal["mine", "all"] = "mine"
    filter_tags: list[str] = Field(default_factory=list, max_length=20)
    # Standard: nur lesend (Entscheid User)
    allow_complete: bool = False

    @field_validator("*")
    @classmethod
    def _no_nul_characters(cls, value: Any) -> Any:
        return reject_nul_characters(value)


class CalDavPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    todo_scope: Literal["mine", "all"] = "mine"
    filter_tags: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("*")
    @classmethod
    def _no_nul_characters(cls, value: Any) -> Any:
        return reject_nul_characters(value)


class CalDavPreviewRead(BaseModel):
    count: int


class CalDavConnectionRead(BaseModel):
    id: uuid.UUID
    name: str
    list_name: str
    username: str
    todo_scope: Literal["mine", "all"]
    filter_tags: list[str]
    allow_complete: bool
    # on | off | blocked (Verein sperrt) | no_permission (Person darf in hocX nicht erledigen)
    write_state: Literal["on", "off", "blocked", "no_permission"]
    # invalid: Passwort gilt nicht mehr («überall abgemeldet», Konto ohne Login, Recht entzogen)
    status: Literal["active", "invalid"]
    created_at: datetime
    secret_created_at: datetime
    last_accessed_at: datetime | None = None
    last_client: Literal["apple", "davx5", "thunderbird", "other"] | None = None
    # Für die manuelle Einrichtung (ohne Profil)
    server_url: str
    principal_url: str
    list_url: str


class CalDavCredentials(BaseModel):
    """Nur in der Antwort auf Anlegen bzw. «Neues Passwort» - danach nie wieder abrufbar."""

    connection: CalDavConnectionRead
    password: str
    # Einmal-Ticket für das Apple-Profil (10 min); gehört ins URL-Fragment bzw. in den POST-Body
    profile_token: str
    profile_expires_at: datetime


class CalDavTenantSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    write_allowed: bool
