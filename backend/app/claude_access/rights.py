"""Rechtekürzung (Plan 4.1, Schritt 7): der CurrentUser einer Verbindung hat nur Leserechte aus der
festen Allowlist - nie manage/edit, Finanzen, Bussen, Personendaten, Einstellungen, Export und nie
meetings.read_drafts (Entscheid 11). Auch die Reichweite «nur zugewiesene» bleibt erhalten.
Stufe: höchstens «intern» (Kanal connector, K4) - Vertrauliches geht nie über den Connector."""
from __future__ import annotations

from dataclasses import replace

from app.claude_access.constants import READ_ALLOWLIST
from app.core.security import CurrentUser
from app.services.content_access import clearance_for


def cut_user(user: CurrentUser, *, allowlist: frozenset[str] = READ_ALLOWLIST, channel: str = "connector") -> CurrentUser:
    """Kopie von ``user`` mit ``permissions ∩ allowlist``. Ohne Session und ohne starke
    Anmeldung: ein Werkzeugaufruf ist nie ein Step-up. ``channel``: Kanal der Klassifizierung
    (``connector`` bzw. seit 1.17 ``assistant``, beide höchstens «intern»)."""
    if channel not in ("connector", "assistant"):
        raise ValueError(f"cut_user: Kanal {channel!r} ist kein Werkzeug-Kanal")
    # Klassifizierung (1.15, K4): höchstens die Obergrenze des Kanals («intern») und nie ein
    # MFA-Nachweis - so sieht auch jede Leseregel der App, die den gekürzten Benutzer im Kanal app
    # prüft, über Claude bzw. den Assistenten nie «vertraulich». Opt-in der Organisation frühestens 1.16 (K8).
    channel_cap = clearance_for(user, channel).max_level
    return replace(
        user,
        permissions=frozenset(permission for permission in user.permissions if permission in allowlist),
        max_classification=min(int(user.max_classification), channel_cap),
        mfa_verified=False,
        session_id=None,
        auth_time=None,
        token_issued_at=None,
        token_expires_at=None,
    )
