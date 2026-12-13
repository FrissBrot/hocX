"""Benachrichtigungen in der App (1.11, app/notifications/inbox.py): Glocke, Liste, gelesen/ungelesen.

Nur eigene Einträge: jede Abfrage filtert auf das Konto und den aktuellen Mandanten (RLS zusätzlich
auf den Mandanten). Keine Berechtigung nötig (eigene Daten wie die Einstellungen im Profil);
Einträge aus Kategorien mit Berechtigung sieht nur, wer das Recht noch hat. Fremde und unbekannte
IDs ergeben dieselbe Antwort (404).
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.security import CurrentUser, get_current_user, get_current_user_passive
from app.models import InboxItem
from app.notifications import inbox
from app.schemas.notifications import InboxItemRead, InboxListRead, InboxReadAll, InboxReadState, InboxSeen, InboxSummaryRead

router = APIRouter()

MAX_LIMIT = 50


def _tenant(user: CurrentUser) -> int:
    if user.current_tenant_id is None:
        raise HTTPException(status_code=400, detail="No active tenant")
    return user.current_tenant_id


def _read(item: InboxItem, shown: dict[int, tuple[str, dict]]) -> InboxItemRead:
    # Titel/Parameter nach der Stufe des Objekts (K7): über «intern» nur neutral
    title, params = shown.get(item.id, ("", {"confidential": "yes"}))
    return InboxItemRead(
        id=str(item.public_id), category=item.category, kind=item.kind, subject_type=item.subject_type, subject_ref=item.subject_ref,
        title=title, params=params, count=item.event_count, created_at=item.created_at, updated_at=item.updated_at,
        read=item.read_at is not None or item.resolved_at is not None, resolved=item.resolved_at is not None,
    )


@router.get("/inbox/summary", response_model=InboxSummaryRead)
def get_inbox_summary(response: Response, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user_passive)):
    """Zähler der Glocke (eigene Daten). Wird im Takt abgefragt: kurz, ohne Cache und ohne
    Aktivitätsvermerk an der Session (sonst griffe die Abmeldung nach Inaktivität nie)."""
    _tenant(user)
    response.headers["Cache-Control"] = "no-store"
    return InboxSummaryRead(unread=inbox.unread_count(db, user))


@router.get("/inbox", response_model=InboxListRead)
def list_inbox(
    unread: bool = False,
    category: list[str] | None = Query(default=None, max_length=30),
    limit: int = Query(default=20, ge=1, le=MAX_LIMIT),
    before: uuid.UUID | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Eigene Benachrichtigungen, neueste zuerst (eigene Daten)."""
    _tenant(user)
    items = inbox.list_items(db, user, unread_only=unread, categories=category, limit=limit + 1, before=before)
    by_category = inbox.unread_by_category(db, user)
    shown = inbox.presented(db, items[:limit])
    return InboxListRead(
        items=[_read(item, shown) for item in items[:limit]], unread=sum(by_category.values()), unread_by_category=by_category,
        has_more=len(items) > limit,
    )


@router.post("/inbox/items/{item_id}/read", response_model=InboxItemRead)
def set_inbox_item_read(
    item_id: uuid.UUID, payload: InboxReadState, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Eigenen Eintrag als gelesen/ungelesen markieren (eigene Daten)."""
    _tenant(user)
    item = inbox.get_item(db, user, item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Notification not found")
    inbox.set_read(db, item, payload.read)
    db.commit()
    db.refresh(item)
    return _read(item, inbox.presented(db, [item]))


@router.post("/inbox/read-all", response_model=InboxSummaryRead)
def read_all_inbox(payload: InboxReadAll, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Alle eigenen (optional: einer Kategorie) als gelesen markieren (eigene Daten)."""
    _tenant(user)
    inbox.read_all(db, user, payload.categories)
    db.commit()
    return InboxSummaryRead(unread=inbox.unread_count(db, user))


@router.post("/inbox/seen", status_code=status.HTTP_204_NO_CONTENT)
def mark_inbox_subject_seen(payload: InboxSeen, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Die Person hat das Subjekt geöffnet (Detailansicht): ihre offenen Einträge dazu sind gelesen.
    Wirkt nur auf eigene Einträge; ob das Subjekt existiert, verrät die Antwort nicht (immer 204)."""
    tenant_id = _tenant(user)
    if payload.subject_type not in inbox.SEEN_SUBJECT_TYPES:
        raise HTTPException(status_code=422, detail="Unknown subject type")
    inbox.mark_subject_read(db, user_id=user.user_id, tenant_id=tenant_id, subject_type=payload.subject_type, subject_ref=payload.subject_ref)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
