"""Kreise / Lesekreise (hocX 1.15, Paket K2)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.schemas.circle_source import CircleSourceRead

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
    # 1.16 (L1): aus der Quelle des Kreises (Liste) - in der Verwaltung nicht einzeln änderbar
    from_source: bool = False
    # Person ohne Login: geführt (Anwesenheit, Pendenzen), beim Lesen ohne Wirkung (Entscheid 6)
    lacks_login: bool = False
    # 1.16 (L2): Person gehört fest zum eingefrorenen Stand (beim Abschluss aus der Liste oder
    # nachträglich zugelassen); übrige Mitglieder eines Stands sind lebend aus dem Ursprungskreis
    frozen: bool = False


class CircleRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None = None
    archived: bool = False
    members: list[CircleMemberRead] = []
    # Verwendung: Protokolle mit diesem Lesekreis, Vorlagen mit ihm als Standard
    protocol_count: int = 0
    template_count: int = 0
    # 1.16 (L1): Quelle der Mitglieder (Liste) bzw. None = nur von Hand
    source: CircleSourceRead | None = None
    # Gruppenliste: Eintrag, aus dem der Kreis stammt (fehlt er, ist der Kreis archiviert)
    source_entry_id: uuid.UUID | None = None
    # Eingefrorene Kopie beim Abschluss (Paket L2): nicht wählbar
    frozen: bool = False
    frozen_at: datetime | None = None
    frozen_from_id: uuid.UUID | None = None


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


class FrozenMemberAdmit(BaseModel):
    """Person nachträglich zu einem eingefrorenen Stand zulassen (1.16, L2)."""

    person_id: uuid.UUID


class FrozenStateProtocol(BaseModel):
    id: uuid.UUID
    protocol_number: str


class FrozenStateRead(BaseModel):
    """Eingefrorener Stand eines Kreises mit den Protokollen, die ihn tragen (1.16, L2)."""

    circle: CircleRead
    protocols: list[FrozenStateProtocol] = []


class ProtocolReadingCircleRead(BaseModel):
    """Lesekreis eines Protokolls für die Anzeige im Protokoll-Kopf (1.16, L2/L3): bei einem
    eingefrorenen Stand «<Ursprung> · Stand vom <frozen_at>». ``circle`` None = bisherige Regel.
    Mitglieder nur für Kreis-Verwaltende."""

    circle: CircleRead | None = None
    frozen: bool = False
    frozen_at: datetime | None = None
    # Ursprungskreis (wählbar, heutiger Name); bei nicht eingefrorenem Kreis = circle
    origin_id: uuid.UUID | None = None
    origin_name: str | None = None
    origin_archived: bool = False
