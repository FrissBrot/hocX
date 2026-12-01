"""Verlauf der Abgleiche externer Quellen (Tabelle ``integration_sync_run``, Migration 0425).

Ein Eintrag je Abgleich: Zeitpunkt, Auslöser (``auto`` Job, ``manual`` «Jetzt abgleichen» bzw.
neues Passwort, ``setup`` Einrichtung, ``upload`` Programmdatei), Ergebnis (``ok``/``failed``),
Zähler und ein kuratierter Fehlercode (``SyncFailure.code``). Nie Zugangsdaten, URLs oder Texte.

``record`` wird NACH dem Commit bzw. Rollback des Abgleichs aufgerufen und committet selbst - so
bleibt ein Fehlschlag sichtbar, auch wenn die Route die Änderungen des Laufs zurückrollt. Ein
Fehler beim Schreiben bricht den Abgleich nie ab, landet aber im Fehlerprotokoll.
Aufbewahrung: je Verbindung die letzten ``KEEP_PER_CONNECTION`` Einträge (beim Schreiben getrimmt).
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.models.connection_entities import SYNC_RUN_TRIGGERS, IntegrationConnection, IntegrationSource, IntegrationSyncRun

_logger = logging.getLogger(__name__)

KEEP_PER_CONNECTION = 50
COUNT_KEYS = ("created", "updated", "deleted", "unchanged", "kept")


def record(
    db: Session, *, tenant_id: int, connection_id: uuid.UUID, trigger: str, error_code: str | None = None,
    counts: dict[str, int] | None = None, sources: int | None = None, started_at: datetime | None = None,
) -> None:
    """Schreibt einen Lauf (Ergebnis ``failed``, sobald ``error_code`` gesetzt ist) und committet.
    Fehlt die Verbindung (Einrichtung gescheitert, inzwischen gelöscht), wird nichts geschrieben."""
    if trigger not in SYNC_RUN_TRIGGERS:
        _logger.error("Abgleich-Verlauf: unbekannter Auslöser %s", trigger)
        return
    try:
        exists = db.scalar(
            select(IntegrationConnection.id).where(IntegrationConnection.id == connection_id, IntegrationConnection.tenant_id == tenant_id)
        )
        if exists is None:
            return
        if sources is None and not error_code:
            sources = int(db.scalar(select(func.count()).select_from(IntegrationSource).where(
                IntegrationSource.tenant_id == tenant_id, IntegrationSource.connection_id == connection_id,
                IntegrationSource.enabled.is_(True),
            )) or 0)
        values = {key: int(counts[key]) for key in COUNT_KEYS if counts and counts.get(key) is not None}
        db.add(IntegrationSyncRun(
            tenant_id=tenant_id, connection_id=connection_id, trigger=trigger, outcome="failed" if error_code else "ok",
            error_code=(error_code or None) and error_code[:64], sources=sources, started_at=started_at, **values,
        ))
        db.flush()
        keep = (
            select(IntegrationSyncRun.id)
            .where(IntegrationSyncRun.tenant_id == tenant_id, IntegrationSyncRun.connection_id == connection_id)
            .order_by(IntegrationSyncRun.finished_at.desc(), IntegrationSyncRun.id.desc())
            .limit(KEEP_PER_CONNECTION)
        )
        db.execute(
            delete(IntegrationSyncRun).where(
                IntegrationSyncRun.tenant_id == tenant_id, IntegrationSyncRun.connection_id == connection_id,
                IntegrationSyncRun.id.not_in(keep.scalar_subquery()),
            )
        )
        db.commit()
    except Exception as exc:  # noqa: BLE001 - der Verlauf darf den Abgleich nie brechen, Fehler aber erfassen
        db.rollback()
        from app.core.error_log import record_system_error

        _logger.exception("Abgleich-Verlauf konnte nicht geschrieben werden")
        record_system_error(db, exc=exc, tenant_id=tenant_id)


def runs(db: Session, *, tenant_id: int, connection_id: uuid.UUID, limit: int = KEEP_PER_CONNECTION) -> list[IntegrationSyncRun]:
    return list(db.scalars(
        select(IntegrationSyncRun)
        .where(IntegrationSyncRun.tenant_id == tenant_id, IntegrationSyncRun.connection_id == connection_id)
        .order_by(IntegrationSyncRun.finished_at.desc(), IntegrationSyncRun.id.desc())
        .limit(limit)
    ))
