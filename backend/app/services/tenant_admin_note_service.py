"""Interne Notizen der Plattform-Admins je Mandant (hocX 1.10, Plan Admin-Panel §6.2, Migration 0440).

Nur das Adminportal liest und schreibt sie. Der Text wird nie auditiert (kann Personen nennen),
nur dass eine Notiz angelegt/geändert/gelöscht wurde. Löschen des Mandanten löscht sie (CASCADE).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import Session, aliased

from app.models import PlatformAdmin, TenantAdminNote
from app.schemas.admin_actions import TenantAdminNoteRead

MAX_NOTES_PER_TENANT = 200


def _read(note: TenantAdminNote, author_name: str | None, author_email: str | None, editor_name: str | None) -> TenantAdminNoteRead:
    return TenantAdminNoteRead(
        id=note.public_id, body=note.body, author_name=author_name, author_email=author_email, edited_by_name=editor_name,
        created_at=note.created_at, updated_at=note.updated_at,
    )


def list_notes(db: Session, tenant_id: int) -> list[TenantAdminNoteRead]:
    author = aliased(PlatformAdmin)
    editor = aliased(PlatformAdmin)
    rows = db.execute(
        select(TenantAdminNote, author.display_name, author.email, editor.display_name)
        .outerjoin(author, author.id == TenantAdminNote.created_by_admin_id)
        .outerjoin(editor, editor.id == TenantAdminNote.updated_by_admin_id)
        .where(TenantAdminNote.tenant_id == tenant_id)
        .order_by(TenantAdminNote.created_at.desc(), TenantAdminNote.id.desc())
        .limit(MAX_NOTES_PER_TENANT)
    ).all()
    return [_read(note, name, email, editor_name) for note, name, email, editor_name in rows]


def _get(db: Session, tenant_id: int, note_id: uuid.UUID) -> TenantAdminNote | None:
    # Notiz immer über Mandant UND öffentliche ID: eine Notiz-ID eines anderen Mandanten ergibt 404.
    return db.scalar(select(TenantAdminNote).where(TenantAdminNote.public_id == note_id, TenantAdminNote.tenant_id == tenant_id))


def create_note(db: Session, tenant_id: int, body: str, *, admin_id: int) -> TenantAdminNote:
    count = db.scalar(select(TenantAdminNote.id).where(TenantAdminNote.tenant_id == tenant_id).offset(MAX_NOTES_PER_TENANT - 1).limit(1))
    if count is not None:
        raise ValueError("Zu viele Notizen für diesen Mandanten")
    note = TenantAdminNote(tenant_id=tenant_id, body=body.strip(), created_by_admin_id=admin_id)
    db.add(note)
    db.flush()
    return note


def update_note(db: Session, tenant_id: int, note_id: uuid.UUID, body: str, *, admin_id: int) -> TenantAdminNote | None:
    note = _get(db, tenant_id, note_id)
    if note is None:
        return None
    note.body = body.strip()
    note.updated_by_admin_id = admin_id
    note.updated_at = datetime.now(timezone.utc)
    db.flush()
    return note


def delete_note(db: Session, tenant_id: int, note_id: uuid.UUID) -> TenantAdminNote | None:
    note = _get(db, tenant_id, note_id)
    if note is None:
        return None
    db.delete(note)
    db.flush()
    return note
