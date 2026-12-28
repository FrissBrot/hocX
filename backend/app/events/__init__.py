"""Ereignis-Outbox (1.20 K12 FU1, Migration 3000_domain_event_outbox).

Fachcode ruft ``emit`` in **seiner** Transaktion auf (kein Commit): Fachänderung und Ereignis werden gemeinsam
geschrieben oder gemeinsam verworfen. Für jeden registrierten Empfänger (``consumers.py``) entsteht dabei eine
Zustellzeile; der Loop ``domain_event_dispatch`` (``dispatch.py``) verarbeitet sie danach mindestens einmal.
Nur Typen aus ``catalog.EVENT_TYPES`` mit ihren erlaubten Payload-Schlüsseln. Benachrichtigungen an Personen laufen
weiter über ``app.notifications.publish`` - ein Empfänger kann das aufrufen.
"""
from __future__ import annotations

import json
from typing import Any

from sqlalchemy.orm import Session

from app.core.audit_context import current_request_meta
from app.core.tenant_scope import bound_tenant_id
from app.events.catalog import EVENT_TYPES
from app.events.consumers import consumers_for
from app.models import DomainEvent, DomainEventDelivery

MAX_PAYLOAD_BYTES = 4000
MAX_TEXT_VALUE = 200


def _check_payload(event_type: str, allowed: frozenset[str], payload: dict[str, Any]) -> None:
    unknown = set(payload) - allowed
    if unknown:
        raise ValueError(f"{event_type}: nicht erlaubte Payload-Schlüssel {sorted(unknown)}")
    for key, value in payload.items():
        if value is not None and not isinstance(value, (str, int, bool)):
            raise ValueError(f"{event_type}: Payload-Wert {key} muss Text, Zahl, Ja/Nein oder leer sein")
        if isinstance(value, str) and len(value) > MAX_TEXT_VALUE:
            raise ValueError(f"{event_type}: Payload-Wert {key} ist zu lang")
    if len(json.dumps(payload, ensure_ascii=False).encode()) > MAX_PAYLOAD_BYTES:
        raise ValueError(f"{event_type}: Payload zu gross")


def emit(
    db: Session,
    *,
    event_type: str,
    tenant_id: int,
    resource_id: str | int,
    resource_revision: int | None = None,
    actor_user_id: int | None = None,
    payload: dict[str, Any] | None = None,
    caused_by: DomainEvent | None = None,
) -> DomainEvent:
    """Schreibt ein Ereignis samt Zustellzeilen in die laufende Transaktion (flush, kein Commit) und liefert es.

    ``caused_by``: auslösendes Ereignis (in einem Empfänger) - übernimmt dessen Korrelation und setzt die Ursache."""
    spec = EVENT_TYPES.get(event_type)
    if spec is None:
        raise ValueError(f"Unbekannter Ereignistyp: {event_type}")
    bound = bound_tenant_id(db)
    if bound is not None and bound != tenant_id:
        raise ValueError("Ereignis für einen anderen Mandanten als den gebundenen")
    data = dict(payload or {})
    _check_payload(event_type, spec.payload_keys, data)
    resource = str(resource_id)
    if not 1 <= len(resource) <= 80:
        raise ValueError("resource_id muss 1-80 Zeichen haben")
    if caused_by is not None:
        correlation = caused_by.correlation_id or str(caused_by.public_id)
        causation = caused_by.public_id
    else:
        correlation = (current_request_meta().get("request_id") or None)
        causation = None
    event = DomainEvent(
        tenant_id=tenant_id, event_type=event_type, event_version=spec.version, resource_type=spec.resource_type,
        resource_id=resource, resource_revision=resource_revision, actor_user_id=actor_user_id,
        correlation_id=correlation[:100] if correlation else None, causation_id=causation, payload=data,
    )
    db.add(event)
    db.flush()
    for consumer in consumers_for(event_type):
        db.add(DomainEventDelivery(tenant_id=tenant_id, event_id=event.id, consumer=consumer.name))
    db.flush()
    return event


def idempotency_key(event: DomainEvent, consumer: str) -> str:
    return f"{event.public_id}:{consumer}"
