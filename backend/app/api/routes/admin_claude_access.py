"""Plattform-Admin: Claude-Zugriff (globaler Notschalter, Kennzahlen). Keine Inhalte, keine
Objekt-IDs und keine Vereinsnamen im Plattform-Panel (Plan 6, «Plattform-Admin»)."""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.auth_security import admin_action_alert
from app.claude_access import metrics, settings_service
from app.core.admin_security import CurrentAdmin, get_current_admin, require_admin_owner
from app.core.admin_step_up import require_step_up
from app.core.config import settings
from app.core.db import get_db
from app.models import ClaudeAccessPlatform
from app.services.audit_service import AuditService

router = APIRouter(dependencies=[Depends(get_current_admin)])
audit = AuditService()


class PlatformMetrics(BaseModel):
    tenants_enabled: int
    tenants_with_feature: int
    active_connections: int
    pending_connections: int
    calls_24h: int
    calls_30d: int
    denied_24h: int
    limited_24h: int
    errors_24h: int
    token_reuse_30d: int


class PlatformDay(BaseModel):
    day: date
    calls: int
    denied: int
    limited: int
    errors: int


class PlatformClaudeAccess(BaseModel):
    enabled: bool
    updated_at: datetime | None
    connector_configured: bool
    connector_url: str | None
    metrics: PlatformMetrics
    daily: list[PlatformDay]


class PlatformClaudeAccessUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool


def _read(db: Session) -> PlatformClaudeAccess:
    row = db.get(ClaudeAccessPlatform, True)
    now = datetime.now(UTC)
    return PlatformClaudeAccess(
        enabled=bool(row and row.enabled), updated_at=row.updated_at if row else None,
        connector_configured=bool(settings.claude_resource_url), connector_url=settings.claude_resource_url or None,
        metrics=PlatformMetrics(**metrics.platform_metrics(db, now=now)),
        daily=[PlatformDay(**day) for day in metrics.daily(db, since=(now - timedelta(days=29)).date())],
    )


@router.get("/claude-access", response_model=PlatformClaudeAccess)
def get_claude_access(db: Session = Depends(get_db)):
    return _read(db)


@router.put("/claude-access", response_model=PlatformClaudeAccess, dependencies=[Depends(require_step_up("platform-settings"))])
def put_claude_access(payload: PlatformClaudeAccessUpdate, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    settings_service.set_platform_enabled(db, payload.enabled, admin_id=admin.admin_id)
    audit.log(db, action="claude_access.platform_switch", actor_email=admin.email, entity_type="claude_access_platform",
              details={"enabled": payload.enabled})
    db.commit()
    admin_action_alert.alert(db, "security_settings_changed", actor=admin, area="claude_access")
    return _read(db)
