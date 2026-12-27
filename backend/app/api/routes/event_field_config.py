"""Spezialfelder der Termine: Alias und Ausblenden je Mandant (Mandanten-Einstellungen)."""
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models.entities import Tenant
from app.schemas.event_field_config import EventFieldConfig
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()


@router.get("/event-field-config", response_model=EventFieldConfig)
def get_event_field_config(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    # Jede Termin-Ansicht braucht die Namen; lesen darf, wer Termine sieht
    require_permission(user, P.MEETINGS_READ)
    tenant = db.get(Tenant, user.current_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return EventFieldConfig.from_stored(tenant.event_field_config_json)


@router.put("/event-field-config", response_model=EventFieldConfig)
def put_event_field_config(payload: EventFieldConfig, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    tenant = db.get(Tenant, user.current_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    tenant.event_field_config_json = payload.model_dump()
    db.commit()
    audit.log(db, action="tenant.event_field_config_updated", actor=user, entity_type="tenant", entity_id=tenant.id)
    return EventFieldConfig.from_stored(tenant.event_field_config_json)


# ── Erinnerungen an Sitzungen (1.19 D2, Einstellungen › Termine) ─────────────────────────────


class EventReminderSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    # Bis zu drei Zeitpunkte in Tagen vor dem Termin (1-30), Versand ab 07:00 Ortszeit
    days: list[int] = Field(min_length=1, max_length=3)
    # «An wen»: invited (alle Eingeladenen ausser Abgemeldeten, Vorgabe) | unanswered | accepted
    audience: str = "invited"


class EventReminderSettingsRead(EventReminderSettings):
    # E-Mail-Versand der Plattform eingerichtet (Hinweis in der Karte)
    email_enabled: bool = False


def _reminder_read(db: Session, tenant: Tenant) -> EventReminderSettingsRead:
    from app.models import PlatformNotificationSettings
    from app.notifications import event_reminders

    config = event_reminders.config_of(tenant)
    platform = db.get(PlatformNotificationSettings, 1)
    return EventReminderSettingsRead(
        enabled=config["enabled"], days=config["days"], audience=config["audience"], email_enabled=bool(platform and platform.email_enabled),
    )


@router.get("/event-reminder-settings", response_model=EventReminderSettingsRead)
def get_event_reminder_settings(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    tenant = db.get(Tenant, user.current_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return _reminder_read(db, tenant)


@router.put("/event-reminder-settings", response_model=EventReminderSettingsRead)
def put_event_reminder_settings(payload: EventReminderSettings, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    from app.notifications import event_reminders

    require_permission(user, P.SETTINGS_MANAGE)
    tenant = db.get(Tenant, user.current_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    try:
        config = event_reminders.write_config(tenant, enabled=payload.enabled, days=payload.days, audience=payload.audience)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "event_reminder_days_invalid", "message": str(exc)}) from exc
    db.commit()
    audit.log(db, action="tenant.event_reminders_updated", actor=user, entity_type="tenant", entity_id=tenant.id, details=config)
    return _reminder_read(db, tenant)


class EventReminderPreview(BaseModel):
    subject: str
    html: str
    # Knöpfe «Ich komme» / «Ich komme nicht» sind in der Nachricht (Link für den Termin erlaubt)
    has_links: bool
    confidential: bool
    # Beispieltermin (es gibt keinen kommenden Termin mit Anwesenheit)
    sample: bool


@router.get("/event-reminder-settings/preview", response_model=EventReminderPreview)
def get_event_reminder_preview(
    days: int | None = Query(default=None, ge=1, le=30), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Vorschau der Nachricht - gleiches Rendering wie der echte Versand, nur lesend, ohne Link anzulegen."""
    from app.core.swiss_date import swiss_today
    from app.notifications import event_reminders
    from app.services.event_visibility import event_read_scope

    require_permission(user, P.SETTINGS_MANAGE)
    tenant = db.get(Tenant, user.current_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    result = event_reminders.preview(
        db, tenant, lang=user.preferred_language, today=swiss_today(), recipient_name=user.first_name or user.display_name, days=days,
        scope=event_read_scope(user),
    )
    return EventReminderPreview(**result)
