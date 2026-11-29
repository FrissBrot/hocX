"""Videos: Mandanten-Einstellung «Abspielkopien speichern» (Mandanten-Einstellungen → Abo und Nutzung).

Nur Mandanten-Admins (settings.manage). Jede Änderung landet im audit_log.
- video_playback_copies (Standard an): für Videos, die nicht in jedem Browser laufen (z. B. iPhone-HEVC),
  eine MP4-Abspielkopie und eine kurze stumme Vorschau anlegen. Beides zählt zum Speicherkontingent
  (Speicherübersicht «Abspielkopien und Vorschauen»). Aus: keine Kopien und keine Vorschau für neue
  Uploads; vorhandene Kopien bleiben. Die bereinigte Fassung ohne Telemetrie für Personen ohne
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
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()


class MediaSettingsRead(BaseModel):
    video_playback_copies: bool


class MediaSettingsWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    video_playback_copies: bool


def _tenant(db: Session, user: CurrentUser) -> Tenant:
    tenant = db.get(Tenant, user.current_tenant_id) if user.current_tenant_id is not None else None
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return tenant


@router.get("/media-settings", response_model=MediaSettingsRead)
def get_media_settings(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    return MediaSettingsRead(video_playback_copies=_tenant(db, user).video_playback_copies)


@router.patch("/media-settings", response_model=MediaSettingsRead)
def update_media_settings(body: MediaSettingsWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    tenant = _tenant(db, user)
    before = tenant.video_playback_copies
    tenant.video_playback_copies = body.video_playback_copies
    audit.log(
        db, action="media_settings.updated", actor=user, entity_type="tenant", entity_id=tenant.id,
        details={"video_playback_copies": {"before": before, "after": body.video_playback_copies}},
    )
    db.commit()
    return MediaSettingsRead(video_playback_copies=tenant.video_playback_copies)
