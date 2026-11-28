"""Mail an die Person, die eine externe Quelle mit gespeichertem Passwort eingerichtet hat
(Kategorie «Externe Quellen», verlangt integrations.manage - dispatch prüft das vor dem Versand):

- ``integration.paused``: Anmeldung bei eCamp abgelehnt (z. B. Passwort geändert) oder der Abgleich
  schlug wiederholt fehl - die Verbindung ist pausiert. Nur Name der Verbindung, Grund als Code und
  der Link zu den Einstellungen; nie Zugangsdaten."""
from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from app.models.connection_entities import IntegrationConnection
from app.notifications import publish

SETTINGS_PATH = "/tenant-settings/external-sources"


def on_paused(db: Session, connection: IntegrationConnection) -> None:
    """Ohne Commit; einmal je Pause (dedupe mit dem Zeitpunkt)."""
    if connection.created_by is None:
        return
    publish(
        db, kind="integration.paused", tenant_id=connection.tenant_id, recipient_ids=[connection.created_by],
        payload={"connection_id": str(connection.id)},
        dedupe=f"{connection.id}:{connection.paused_at.isoformat() if connection.paused_at else ''}",
    )


def items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    items: dict[int, dict] = {}
    for notification in notifications:
        try:
            connection_id = uuid.UUID(str(notification.payload.get("connection_id")))
        except ValueError:
            continue
        connection = db.get(IntegrationConnection, connection_id)
        # Überholt, sobald die Verbindung fortgesetzt oder gelöscht wurde
        if (
            connection is None or connection.tenant_id != notification.tenant_id or connection.created_by != recipient_id
            or connection.status not in ("needs_reauth", "error")
        ):
            continue
        items[notification.id] = {"name": connection.display_name, "reason": connection.last_error_code or "", "provider": connection.provider}
    return items
