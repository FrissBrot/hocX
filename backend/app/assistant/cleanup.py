"""Aufräumjob ``assistant_cleanup`` (täglich, Backend-Loop, Lock-ID in BACKGROUND_LOCK_IDS):
Zählzeilen ohne Inhalt (``assistant_question``) nach 90 Tagen löschen und den Verlauf (1630) jeder
Organisation auf ihre Frist kürzen (Wahl der Organisation, Obergrenze der Plattform; Assistent aus oder
Verlauf aus = alles). Läuft im Systemkontext über alle Organisationen, in Stapeln."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.models import AssistantQuestion

RETENTION_DAYS = 90
BATCH = 5000


def run(db: Session) -> dict[str, int]:
    cutoff = datetime.now(UTC) - timedelta(days=RETENTION_DAYS)
    total = 0
    while True:
        ids = list(db.scalars(select(AssistantQuestion.id).where(AssistantQuestion.at < cutoff).limit(BATCH)))
        if not ids:
            break
        db.execute(delete(AssistantQuestion).where(AssistantQuestion.id.in_(ids)))
        db.commit()
        total += len(ids)
        if len(ids) < BATCH:
            break
    from app.assistant import history

    return {"deleted": total, **history.purge(db)}
