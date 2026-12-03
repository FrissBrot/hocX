"""Herkunft eines Termins aus einer externen Quelle (OpenHolidays, services/connections/holidays;
Anlässe aus hitobito, services/connections/hitobito/events.py).

Für ``EventRead.integration_source``: ``{"provider": "openholidays", "managed": bool}`` oder None.
``managed`` = der Abgleich führt den Termin noch nach; False, sobald er von Hand geändert wurde
(Hash der vom Abgleich verwalteten Felder weicht ab, wie ``holidays.sync.apply``). Immer im
Mandanten des Termins gebunden. Listen laden die Angaben mit ``prime`` in einer Abfrage vor.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session, object_session

from app.models.connection_entities import IntegrationConnection, IntegrationEventLink, IntegrationSource
from app.services.connections.holidays.hashing import event_hash

ATTRIBUTE = "_integration_source"


def _info(event, provider: str, content_hash: str, modified_at) -> dict:
    return {"provider": provider, "managed": modified_at is None and event_hash(event) == content_hash}


def prime(db: Session, events: list) -> None:
    """Herkunft für viele Termine (eines Mandanten oder mehrerer) mit einer Abfrage je Mandant."""
    by_tenant: dict[int, dict[int, object]] = {}
    for event in events:
        if getattr(event, "id", None) is None:
            continue
        setattr(event, ATTRIBUTE, None)
        by_tenant.setdefault(event.tenant_id, {})[event.id] = event
    for tenant_id, by_id in by_tenant.items():
        rows = db.execute(
            select(IntegrationEventLink.event_id, IntegrationConnection.provider, IntegrationEventLink.content_hash, IntegrationEventLink.modified_at)
            .join(IntegrationSource, (IntegrationSource.id == IntegrationEventLink.source_id) & (IntegrationSource.tenant_id == IntegrationEventLink.tenant_id))
            .join(IntegrationConnection, (IntegrationConnection.id == IntegrationSource.connection_id) & (IntegrationConnection.tenant_id == IntegrationSource.tenant_id))
            .where(IntegrationEventLink.tenant_id == tenant_id, IntegrationEventLink.event_id.in_(list(by_id)))
        ).all()
        for event_id, provider, content_hash, modified_at in rows:
            event = by_id.get(event_id)
            if event is not None:
                setattr(event, ATTRIBUTE, _info(event, provider, content_hash, modified_at))
        # Anlässe aus hitobito (1.12): verknüpft bzw. Verknüpfung aufgehoben, gesperrte Felder
        from app.services.connections.hitobito import event_info as hitobito_event_info

        for event_id, info in hitobito_event_info.source_info(db, tenant_id, list(by_id)).items():
            event = by_id.get(event_id)
            if event is not None:
                setattr(event, ATTRIBUTE, info)


def for_event(event) -> dict | None:
    """Herkunft eines einzelnen Termins (vorgeladen oder nachgeladen)."""
    if ATTRIBUTE in getattr(event, "__dict__", {}):
        return getattr(event, ATTRIBUTE)
    db = object_session(event)
    if db is None or getattr(event, "id", None) is None:
        return None
    prime(db, [event])
    return getattr(event, ATTRIBUTE, None)
