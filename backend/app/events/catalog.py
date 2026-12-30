"""Ereigniskatalog der Outbox (1.20 K12): welche Ereignisse es gibt und was ihr Payload enthalten darf.

Nur hier eingetragene Typen lassen sich schreiben (``events.emit``). Je Typ: Ressource, Version und die erlaubten
Payload-Schlüssel. Der Payload ist bewusst klein und flach - opake Referenzen und Status, nie Tokens, Kontaktdaten,
Belege, Beträge ab «vertraulich» oder Freitexte (Bau-Prüfung ``fundament-BAU-PRUEFUNG.md`` §2.2/§7). Ein Empfänger lädt
den aktuellen Stand selbst und prüft Rechte erneut.

Das Gerüst (FU1) enthält noch keine fachlichen Ereignisse; sie kommen mit den Paketen FU2 ff. nach den Entscheiden.
Ändert sich die Bedeutung eines Payloads, steigt ``version`` (Empfänger prüfen sie).
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_NAME = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)+$")


@dataclass(frozen=True)
class EventType:
    name: str
    resource_type: str
    payload_keys: frozenset[str] = frozenset()
    version: int = 1

    def __post_init__(self) -> None:
        if not _NAME.match(self.name) or len(self.name) > 80:
            raise ValueError(f"Ungültiger Ereignisname: {self.name}")
        if not 1 <= len(self.resource_type) <= 60:
            raise ValueError(f"Ungültiger Ressourcentyp: {self.resource_type}")


# name -> EventType. Neue Einträge nur zusammen mit ihrem Fachpaket (Ereignis + Test im selben Change).
# Entscheid E1 a (28.12.2026): nur die gebrauchten Ereignisse - Anfragen, Auslagen, Lieferantenrechnung zur Freigabe.
_APPROVAL_KEYS = frozenset({"kind", "status"})
EVENT_TYPES: dict[str, EventType] = {
    spec.name: spec for spec in (
        # Anfrage mit Entscheid (FU2): neu bzw. neue Fassung, entschieden (inkl. Rückfrage), zurückgezogen
        EventType("approval_request.opened", "approval_request", _APPROVAL_KEYS),
        EventType("approval_request.decided", "approval_request", _APPROVAL_KEYS),
        EventType("approval_request.withdrawn", "approval_request", _APPROVAL_KEYS),
        # Lieferantenrechnung mit Vier-Augen erfasst bzw. freigegeben (E5 a: anzeigen und benachrichtigen)
        EventType("supplier_invoice.approval_requested", "supplier_invoice"),
        EventType("supplier_invoice.approved", "supplier_invoice"),
        # Auslage ausbezahlt (FU4): die Lieferantenrechnung der Auslage ist ganz bezahlt
        EventType("expense_claim.paid", "expense_claim"),
    )
}
