"""Klassifizierung (hocX 1.15, Paket K1) - Organisationseinstellung der Ausnahme für Protokolle."""
from __future__ import annotations

from pydantic import BaseModel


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
