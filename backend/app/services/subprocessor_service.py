"""Liste der Unterauftragsbearbeiter (LEG-004): pflegen (Plattform-Admin), öffentlich lesen,
Vereins-Admins über Änderungen benachrichtigen.

Die Einträge sind Plattformdaten ohne Mandantenbezug und ohne Personendaten; sie erscheinen
unverändert auf der öffentlichen Seite. Jede Änderung setzt den «Stand» der Liste. Die Vereine
werden NICHT automatisch benachrichtigt: der Betreiber löst die Information ausdrücklich aus
(«Vereine informieren», notifications/platform.py) - so kann er einen Wechsel vorab ankündigen.
Solange die Liste nach der letzten Information geändert wurde, gilt die Information als ausstehend.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.legal_entities import Subprocessor, SubprocessorListState

MAX_ENTRIES = 200


class SubprocessorError(ValueError):
    """Kuratierte, erwartete Ablehnung."""


def list_entries(db: Session) -> list[Subprocessor]:
    return list(db.scalars(select(Subprocessor).order_by(Subprocessor.sort_order, Subprocessor.id)))


def changed_at(db: Session) -> datetime | None:
    return db.scalar(select(SubprocessorListState.changed_at))


def state(db: Session) -> SubprocessorListState | None:
    return db.scalar(select(SubprocessorListState))


def notice_pending(db: Session) -> bool:
    """Die Liste hat Einträge und wurde seit der letzten Information der Vereine geändert (oder
    die Vereine wurden noch nie informiert). Eine leere, nie gepflegte Liste zählt nicht."""
    row = state(db)
    if row is None or row.changed_at is None:
        return False
    return row.notified_at is None or row.notified_at < row.changed_at


def mark_notified(db: Session, *, admin_id: int | None) -> datetime:
    now = datetime.now(UTC)
    if db.execute(update(SubprocessorListState).values(notified_at=now, notified_by_admin_id=admin_id)).rowcount == 0:
        db.add(SubprocessorListState(id=True, notified_at=now, notified_by_admin_id=admin_id))
    db.flush()
    return now


def count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(Subprocessor)) or 0


def get_entry(db: Session, public_id: uuid.UUID) -> Subprocessor | None:
    # Plattformdaten ohne Mandantenbezug: keine tenant_id zu prüfen
    return db.scalar(select(Subprocessor).where(Subprocessor.public_id == public_id))


def _touch(db: Session) -> None:
    now = datetime.now(UTC)
    if db.execute(update(SubprocessorListState).values(changed_at=now)).rowcount == 0:
        db.add(SubprocessorListState(id=True, changed_at=now))
    db.flush()


def create_entry(db: Session, *, name: str, purpose: str, country: str, data_categories: str, sort_order: int = 0) -> Subprocessor:
    if count(db) >= MAX_ENTRIES:
        raise SubprocessorError(f"Die Liste kann höchstens {MAX_ENTRIES} Einträge enthalten.")
    row = Subprocessor(name=name, purpose=purpose, country=country, data_categories=data_categories, sort_order=sort_order)
    db.add(row)
    db.flush()
    _touch(db)
    return row


def update_entry(db: Session, row: Subprocessor, **changes: str | int | None) -> bool:
    """Übernimmt die gesetzten Felder; True, wenn sich etwas geändert hat."""
    changed = False
    for field in ("name", "purpose", "country", "data_categories", "sort_order"):
        value = changes.get(field)
        if value is not None and value != getattr(row, field):
            setattr(row, field, value)
            changed = True
    if changed:
        row.updated_at = datetime.now(UTC)
        db.flush()
        _touch(db)
    return changed


def delete_entry(db: Session, row: Subprocessor) -> None:
    db.delete(row)
    db.flush()
    _touch(db)
