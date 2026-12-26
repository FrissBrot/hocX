"""Einladung und Protokoll versenden (Roadmap D3, 1.19; Kategorie ``meeting_mail``).

Arten ``event.invitation`` (Gruppe ``meeting.invitation``) und ``protocol.sent`` (``meeting.protocol``),
je Versand eine eigene Mail (``publish(group_suffix=<Versand>)``). Vor dem Versand prüft der Lader
die Rechte neu (Einladungskreis bzw. Lesebefugnis); Inhalte höchstens «intern».

Gerüst aus D0: bis der Versand-Dialog gebaut ist, gilt jeder Eintrag als überholt (fail-closed).
"""
from __future__ import annotations

from sqlalchemy.orm import Session


def items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    return {}
