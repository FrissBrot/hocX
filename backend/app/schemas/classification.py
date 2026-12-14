"""Klassifizierung (hocX 1.15, Pakete K1/K3) - Organisationseinstellung der Ausnahme für Protokolle,
Stufe am Protokoll, Übersicht der Abweichungen."""
from __future__ import annotations

import uuid
from datetime import date, datetime

from pydantic import BaseModel, Field


class ClassificationPolicyRead(BaseModel):
    # Stufen-Schlüssel in Reihenfolge (0 öffentlich, 1 intern, 2 vertraulich, 3 streng vertraulich = nur Vault)
    levels: list[str]
    default_level: int
    # Höchste Stufe, die in hocX gespeichert werden kann (darüber nur im Vault)
    max_stored_level: int
    # Organisation erlaubt, dass Protokolle trotz Bussen / Personal- / Gesundheitsdaten «intern»
    # bleiben dürfen - wirksam erst, wenn eine Sitzungsvorlage es zusätzlich einschaltet
    sensitive_internal_allowed: bool


class ClassificationPolicyUpdate(BaseModel):
    sensitive_internal_allowed: bool


class ProtocolClassificationRead(BaseModel):
    """Stufe eines Protokolls (K3). ``level`` = wirksam (Maximum aus gewählter Stufe und Mindeststufe)."""

    classification: int
    classification_min: int
    level: int
    # Warum der Inhalt «vertraulich» verlangt: fines (Bussen), personnel (Ein-/Austritte)
    reasons: list[str]
    # Mindeststufe beim (nächsten) Abschluss; None = Protokoll aus der Zeit vor 1.15 (bleibt intern)
    projected_minimum: int | None = None
    # Ausnahme der Organisation und Vorlage greift (Inhalt verlangt «vertraulich», bleibt «intern»)
    exception_active: bool
    final: bool
    can_raise: bool
    can_lower: bool


class ProtocolClassificationUpdate(BaseModel):
    classification: int = Field(ge=0, le=3)
    # Pflicht beim Herabstufen (mindestens 3 Zeichen, wird auditiert)
    reason: str | None = Field(default=None, max_length=1000)


class ClassificationDeviationRead(BaseModel):
    """Eintrag der Übersicht «Klassifizierungs-Abweichungen» (Admins)."""

    protocol_id: uuid.UUID
    protocol_number: str
    title: str | None = None
    protocol_date: date
    level: int
    content_level: int
    # exception: Ausnahme der Organisation/Vorlage; legacy: Protokoll aus der Zeit vor 1.15;
    # lowered: bewusst herabgestuft
    cause: str


class PublicationRequest(BaseModel):
    """Veröffentlichen (K9). ``reason`` nur nötig, wenn die Stufe dabei auf «öffentlich» sinkt."""

    reason: str | None = Field(default=None, max_length=1000)


class PublicationRead(BaseModel):
    """Stand der Veröffentlichung eines Objekts (K9, Schnittstelle für ein späteres hocX CMS)."""

    published: bool
    published_at: datetime | None = None
    # Wirksame Stufe danach (0 öffentlich)
    classification: int
