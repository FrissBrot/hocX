"""Kreise / Lesekreise (hocX 1.15, Paket K2)."""
from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field, field_validator

MemberKind = Literal["role", "user"]


class CircleMemberRef(BaseModel):
    kind: MemberKind
    # public_id der Rolle bzw. Person - immer im eigenen Mandanten aufgelöst
    id: uuid.UUID


class CircleMemberRead(BaseModel):
    kind: MemberKind
    id: uuid.UUID
    # Rolle: eigener Name (None bei unbenannten Standardrollen, die Oberfläche übersetzt system_key);
    # Person: Anzeigename
    label: str | None = None
    system_key: str | None = None
    # Mitglied ohne «Sitzungen ansehen» (meetings.read): liest erst mit diesem Recht (Entscheid F4)
    lacks_read: bool = False


class CircleRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None = None
    archived: bool = False
    members: list[CircleMemberRead] = []
    # Verwendung: Protokolle mit diesem Lesekreis, Vorlagen mit ihm als Standard
    protocol_count: int = 0
    template_count: int = 0


def _clean_name(value: str) -> str:
    value = value.strip()
    if not value:
        raise ValueError("Name is required")
    return value


class CircleCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    members: list[CircleMemberRef] = Field(default_factory=list, max_length=500)

    _name = field_validator("name")(_clean_name)


class CircleUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    archived: bool | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        return None if value is None else _clean_name(value)


class CircleMembersUpdate(BaseModel):
    members: list[CircleMemberRef] = Field(default_factory=list, max_length=500)


class CircleRoleOption(BaseModel):
    id: uuid.UUID
    name: str | None = None
    system_key: str | None = None


class CirclePersonOption(BaseModel):
    id: uuid.UUID
    display_name: str


class CircleMemberOptions(BaseModel):
    """Auswahl für die Mitglieder eines Kreises - nur Namen, keine Rechte oder Kontaktdaten."""

    roles: list[CircleRoleOption] = []
    people: list[CirclePersonOption] = []


class ReadingCircleAssignment(BaseModel):
    """Lesekreis eines Protokolls bzw. Standard einer Vorlage; None = bisherige Regel."""

    circle_id: uuid.UUID | None = None
