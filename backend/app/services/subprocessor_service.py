"""Liste der Unterauftragsbearbeiter (LEG-004): pflegen (Plattform-Admin), öffentlich lesen,
Vereins-Admins über Änderungen benachrichtigen.

Die Einträge sind Plattformdaten ohne Mandantenbezug und ohne Personendaten; sie erscheinen
unverändert auf der öffentlichen Seite. Jede Änderung setzt den «Stand» der Liste. Die Vereine
werden NICHT automatisch benachrichtigt: der Betreiber löst die Information ausdrücklich aus
(«Vereine informieren», notifications/platform.py) - so kann er einen Wechsel vorab ankündigen.
Solange die Liste nach der letzten Information geändert wurde, gilt die Information als ausstehend.

Änderungen seit der letzten Mitteilung (1.11, Migration 0545): jede Mitteilung speichert eine
Momentaufnahme der Liste (``subprocessor_notice.snapshot``) und den Unterschied zur vorherigen
(``changes``). So bleiben entfernte Einträge für die Mitteilung erhalten, obwohl die Liste selbst
hart löscht (die öffentliche Seite zeigt nur den aktuellen Stand), und auch geänderte Felder sind
erkennbar. Ohne frühere Momentaufnahme (erste Mitteilung nach dem Update) helfen ``created_at``/
``updated_at`` gegen ``notified_at`` (entfallene sind dann nicht bekannt); wurden die Vereine noch
nie informiert, ist jeder Eintrag für sie neu.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.models.legal_entities import Subprocessor, SubprocessorListState, SubprocessorNoticeRecord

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


# ── Änderungen seit der letzten Mitteilung (1.11) ──────────────────────────────────────

# Felder, die eine Änderung ausmachen (die Reihenfolge allein ist keine Änderung für die Vereine)
CONTENT_FIELDS = ("name", "purpose", "country", "data_categories")
STATUS_ORDER = {"new": 0, "changed": 1, "removed": 2}


@dataclass(frozen=True)
class ChangeSet:
    basis: str  # snapshot | timestamps | initial
    changes: list[dict]


def _entry(row: Subprocessor) -> dict:
    return {"id": str(row.public_id), **{field: getattr(row, field) for field in CONTENT_FIELDS}}


def snapshot(db: Session) -> list[dict]:
    """Aktuelle Liste in der gespeicherten Form (Reihenfolge wie öffentlich)."""
    return [_entry(row) for row in list_entries(db)]


def latest_notice(db: Session) -> SubprocessorNoticeRecord | None:
    return db.scalar(select(SubprocessorNoticeRecord).order_by(SubprocessorNoticeRecord.sent_at.desc(), SubprocessorNoticeRecord.id.desc()).limit(1))


def get_notice(db: Session, public_id: uuid.UUID) -> SubprocessorNoticeRecord | None:
    # Plattformdaten ohne Mandantenbezug; der Verweis kommt aus der eigenen Benachrichtigung
    return db.scalar(select(SubprocessorNoticeRecord).where(SubprocessorNoticeRecord.public_id == public_id))


def _change(status: str, entry: dict, **extra) -> dict:
    return {"status": status, **{field: entry.get(field) or "" for field in ("id", *CONTENT_FIELDS)}, **extra}


def diff(previous: list[dict], current: list[dict]) -> list[dict]:
    """Unterschied zweier Momentaufnahmen, Schlüssel ist die öffentliche ID eines Eintrags:
    neu (nur aktuell), geändert (Inhalt anders; ``changed_fields``, bei neuem Namen auch
    ``previous_name``), entfällt (nur vorher, mit den damaligen Angaben). Reihenfolge: neu,
    geändert, entfällt, je wie in der Liste."""
    before = {item["id"]: item for item in previous}
    after_ids = {item["id"] for item in current}
    changes: list[dict] = []
    for item in current:
        old = before.get(item["id"])
        if old is None:
            changes.append(_change("new", item))
            continue
        fields = [field for field in CONTENT_FIELDS if (old.get(field) or "") != (item.get(field) or "")]
        if fields:
            extra = {"changed_fields": fields}
            if "name" in fields:
                extra["previous_name"] = old.get("name") or ""
            changes.append(_change("changed", item, **extra))
    changes += [_change("removed", item) for item in previous if item["id"] not in after_ids]
    return sorted(changes, key=lambda change: STATUS_ORDER[change["status"]])  # stabil: Listenreihenfolge bleibt


def pending_changes(db: Session) -> ChangeSet:
    """Was eine Mitteilung jetzt als Änderung mitteilen würde (Vorschau im Adminportal, Versand)."""
    current = snapshot(db)
    previous = latest_notice(db)
    if previous is not None:
        return ChangeSet("snapshot", diff(list(previous.snapshot or []), current))
    notified_at = row.notified_at if (row := state(db)) else None
    if notified_at is None:
        return ChangeSet("initial", [_change("new", item) for item in current])
    changes: list[dict] = []
    for entry in list_entries(db):
        if entry.created_at > notified_at:
            changes.append(_change("new", _entry(entry)))
        elif entry.updated_at > notified_at:
            changes.append(_change("changed", _entry(entry)))
    return ChangeSet("timestamps", sorted(changes, key=lambda change: STATUS_ORDER[change["status"]]))


def record_notice(db: Session, *, admin_id: int | None, effective_date: date | None, message: str | None) -> SubprocessorNoticeRecord:
    """Mitteilung mit Momentaufnahme und Änderungen festhalten (ohne Commit)."""
    changes = pending_changes(db)
    row = SubprocessorNoticeRecord(
        sent_by_admin_id=admin_id, effective_date=effective_date, message=message or None, basis=changes.basis,
        snapshot=snapshot(db), changes=changes.changes,
    )
    db.add(row)
    db.flush()
    return row


def public_changes(changes: list[dict] | None) -> list[dict]:
    """Änderungen für Popup und Mail, ohne interne Felder (die öffentliche ID braucht dort niemand)."""
    out = []
    for change in changes or []:
        if change.get("status") not in STATUS_ORDER:
            continue
        out.append({
            "status": change["status"], **{field: str(change.get(field) or "") for field in CONTENT_FIELDS},
            "previous_name": change.get("previous_name") or None,
        })
    return out
