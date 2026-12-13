"""Gruppen zum Zuweisen einer neuen Pendenz (hocX 1.15, Paket E «Neue Pendenz», Entscheid E4)."""
from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel

TodoAssignGroupKind = Literal["role", "circle"]


class TodoAssignGroup(BaseModel):
    """Rolle oder Kreis mit den heutigen Personen. Die Oberfläche fügt die Personen einmalig als
    einzelne Zuständige ein - ohne spätere Nachführung."""

    kind: TodoAssignGroupKind
    # public_id der Rolle bzw. des Kreises
    id: uuid.UUID
    # Rolle: eigener Name (None bei unbenannten Standardrollen, die Oberfläche übersetzt system_key)
    name: str | None = None
    system_key: str | None = None
    # public_ids der Personen (wie GET /participants), nur auswählbare des eigenen Mandanten
    participant_ids: list[uuid.UUID] = []
    # 1.16 (L3): Kreis mit Quelle aus einer Liste - die Gruppenwahl beschriftet ihn «aus Liste»
    from_list: bool = False
