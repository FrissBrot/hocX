"""Videos: Mandanten-Einstellung «Abspielkopien speichern» (Mandanten-Einstellungen → Abo und Nutzung).

Nur Mandanten-Admins (settings.manage). Jede Änderung landet im audit_log.
- video_playback_copies (Standard an): für Videos, die nicht in jedem Browser laufen (z. B. iPhone-HEVC),
  eine MP4-Abspielkopie und eine kurze stumme Vorschau anlegen. Beides zählt zum Speicherkontingent
  (Speicherübersicht «Abspielkopien und Vorschauen»). Aus: keine Kopien und keine Vorschau für neue
  Uploads. Vorhandene Kopien bleiben, ausser der Verein lässt sie beim Ausschalten löschen
  (Entscheid 1.8: Rückfrage im Frontend mit der freiwerdenden Grösse, ``delete_existing_copies``).
  Beim Wiedereinschalten fragt das Frontend, ob auch bestehende Videos Kopien bekommen sollen
  (``regenerate_existing_copies``: erneut in die Warteschlange des media-workers).
  Die bereinigte Fassung ohne Telemetrie für Personen ohne
  Standortrecht bleibt (Cache, zählt nicht zum Kontingent).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models import Tenant
from app.services import video_service
from app.services.audit_service import AuditService
from app.services.upload_lock import acquire_upload_lock_sync

router = APIRouter()
audit = AuditService()


class MediaSettingsRead(BaseModel):
    video_playback_copies: bool
    # Vorhandene Abspielkopien und Vorschauen (für die Rückfrage beim Ausschalten)
    copies_count: int = 0
    copies_bytes: int = 0
    # Nur nach dem Löschen: so viel ist frei geworden
    freed_bytes: int | None = None
    # Fertige Videos ohne Kopie wegen der Einstellung (Rückfrage beim Wiedereinschalten)
    videos_without_copies: int = 0
    # Nur nach dem Wiedereinschalten mit Nachholen: so viele Videos sind eingereiht
    requeued_videos: int | None = None


class MediaSettingsWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    video_playback_copies: bool
    # Nur zusammen mit video_playback_copies=false: vorhandene Kopien und Vorschauen löschen
    delete_existing_copies: bool = False
    # Nur zusammen mit video_playback_copies=true: Kopien auch für bestehende Videos erzeugen
    regenerate_existing_copies: bool = False


def _tenant(db: Session, user: CurrentUser) -> Tenant:
    tenant = db.get(Tenant, user.current_tenant_id) if user.current_tenant_id is not None else None
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return tenant


@router.get("/media-settings", response_model=MediaSettingsRead)
def get_media_settings(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    return _read(db, _tenant(db, user))


def _read(db: Session, tenant: Tenant, *, freed_bytes: int | None = None, requeued: int | None = None) -> MediaSettingsRead:
    usage = video_service.copies_usage(db, tenant.id)
    return MediaSettingsRead(
        video_playback_copies=tenant.video_playback_copies, copies_count=usage.count, copies_bytes=usage.bytes, freed_bytes=freed_bytes,
        videos_without_copies=video_service.count_without_copies(db, tenant.id), requeued_videos=requeued,
    )


@router.patch("/media-settings", response_model=MediaSettingsRead)
def update_media_settings(body: MediaSettingsWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    tenant = _tenant(db, user)
    if body.delete_existing_copies and body.video_playback_copies:
        raise HTTPException(status_code=422, detail="Kopien löschen geht nur zusammen mit dem Ausschalten")
    if body.regenerate_existing_copies and not body.video_playback_copies:
        raise HTTPException(status_code=422, detail="Kopien nachholen geht nur zusammen mit dem Einschalten")
    before = tenant.video_playback_copies
    tenant.video_playback_copies = body.video_playback_copies
    freed = None
    eraser = None
    if body.delete_existing_copies:
        # Gleiche Sperre wie Uploads und media-worker (Kontingent und Ablage zusammen); belegt → 503 mit Retry-After (main.py)
        acquire_upload_lock_sync(db, tenant.id)
        usage, eraser = video_service.drop_tenant_copies(db, tenant.id)
        freed = usage.bytes
    requeued = video_service.requeue_for_copies(db, tenant.id) if body.regenerate_existing_copies else None
    audit.log(
        db, action="media_settings.updated", actor=user, entity_type="tenant", entity_id=tenant.id,
        details={
            "video_playback_copies": {"before": before, "after": body.video_playback_copies},
            **({"deleted_copies": {"count": usage.count, "bytes": usage.bytes}} if eraser is not None else {}),
            **({"requeued_videos": requeued} if requeued is not None else {}),
        },
    )
    db.commit()
    if eraser is not None:
        eraser.after_commit(db)
    return _read(db, tenant, freed_bytes=freed, requeued=requeued)
