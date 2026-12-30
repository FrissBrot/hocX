"""Empfänger-Register der Outbox (1.20 K12): wer auf welche Ereignisse reagiert.

Für jeden hier eingetragenen Empfänger eines Typs legt ``events.emit`` beim Schreiben eine Zustellzeile an; der Loop
``domain_event_dispatch`` ruft ``handler(db, event, idempotency_key)`` im Mandantenkontext des Ereignisses auf und
markiert die Zeile im selben Commit als erledigt. Regeln für Handler:

* idempotent: ein Ereignis kann mehr als einmal ankommen (Lease-Ablauf, Restore). Externe Nebenwirkungen (Mail, Datei)
  nutzen ``idempotency_key`` (``<event.public_id>:<consumer>``) als stabilen Schlüssel, z. B. ``publish(dedupe=...)``.
* nie committen: der Dispatcher committet Handler-Wirkung und Erledigt-Markierung gemeinsam.
* den aktuellen Stand neu laden und Rechte/Module erneut prüfen; Veraltetes still als erledigt behandeln.
* ein Fehler (Exception) führt zu Rollback und Wiederholung mit wachsendem Abstand.

Die Empfänger selbst stehen in ``app/events/handlers.py`` (beim ersten Gebrauch geladen, damit Fachmodule ohne
Import-Zyklus registrieren können).
"""
from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from app.models import DomainEvent

_NAME = re.compile(r"^[a-z][a-z0-9_.]*$")


@dataclass(frozen=True)
class Consumer:
    name: str
    event_types: frozenset[str]
    handler: Callable[["Session", "DomainEvent", str], None]

    def __post_init__(self) -> None:
        if not _NAME.match(self.name) or len(self.name) > 80:
            raise ValueError(f"Ungültiger Empfängername: {self.name}")


# name -> Consumer
CONSUMERS: dict[str, Consumer] = {}


_LOADED = False


def ensure_loaded() -> None:
    global _LOADED
    if not _LOADED:
        _LOADED = True
        from app.events import handlers  # noqa: F401 - registriert die Empfänger



def register(consumer: Consumer) -> Consumer:
    existing = CONSUMERS.get(consumer.name)
    if existing is not None and existing != consumer:
        raise ValueError(f"Empfänger doppelt registriert: {consumer.name}")
    CONSUMERS[consumer.name] = consumer
    return consumer


def consumers_for(event_type: str) -> list[Consumer]:
    ensure_loaded()
    return [c for c in CONSUMERS.values() if event_type in c.event_types]


def get(name: str) -> Consumer | None:
    ensure_loaded()
    return CONSUMERS.get(name)
