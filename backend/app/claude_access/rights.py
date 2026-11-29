"""Rechtekürzung (Plan 4.1, Schritt 7): der CurrentUser einer Verbindung hat nur Leserechte aus der
festen Allowlist - nie manage/edit, Finanzen, Bussen, Personendaten, Einstellungen, Export und nie
meetings.read_drafts (Entscheid 11). Auch die Reichweite «nur zugewiesene» bleibt erhalten."""
from __future__ import annotations

from dataclasses import replace

from app.claude_access.constants import READ_ALLOWLIST
from app.core.security import CurrentUser


def cut_user(user: CurrentUser) -> CurrentUser:
    """Kopie von ``user`` mit ``permissions ∩ READ_ALLOWLIST``. Ohne Session und ohne starke
    Anmeldung: ein Connector-Aufruf ist nie ein Step-up."""
    return replace(
        user,
        permissions=frozenset(permission for permission in user.permissions if permission in READ_ALLOWLIST),
        session_id=None,
        auth_time=None,
        token_issued_at=None,
        token_expires_at=None,
    )
