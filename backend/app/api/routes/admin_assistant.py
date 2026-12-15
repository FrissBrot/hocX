"""Plattform-Konsole › Betrieb › Assistent (hocX 1.16, PRUEFUNG v2 k1-k3, Entscheide 10.12.).

Nur Verwaltung, kein Assistent in der Konsole. Alle Seiten nur für ``owner`` (Entscheid 15a, wie
Claude-Zugriff). Angezeigt werden nur Zahlen, Kosten und Fehlercodes, nie Fragen oder Antworten.
Anbieter, Endpunkt und Schlüssel stehen nur in der Server-Konfiguration: die Konsole zeigt
Anbieter, Host und «Schlüssel gesetzt ja/nein», nie den Wert, und kann sie nicht ändern.
"""
from __future__ import annotations

import time
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.assistant import credits, metrics, provider, settings_service
from app.assistant.provider import ChatRequest, ProviderError
from app.auth_security import admin_action_alert
from app.core.admin_security import CurrentAdmin, get_current_admin, require_admin_owner
from app.core.admin_step_up import require_step_up
from app.core.config import settings
from app.core.db import get_db
from app.core.rate_limit import enforce_rate_limit
from app.models import AssistantTenant, Tenant
from app.services.audit_service import AuditService

router = APIRouter(dependencies=[Depends(get_current_admin)])
audit = AuditService()


class PlatformUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    availability: Literal["none", "pilot", "all"]
    paused: bool
    user_per_minute: int = Field(ge=1, le=60)
    max_question_chars: int = Field(ge=200, le=4000)
    models: settings_service.ModelTable
    # B1: Plattform-Monatsbudget in CHF Einkauf (None = keines) und Tageslimit Hilfe bei leerem Kontingent
    # Pflichtfelder: ein Client ohne diese Felder darf das Budget nicht still löschen
    monthly_budget_chf: int | None = Field(ge=0, le=1_000_000)
    help_per_day: int = Field(ge=1, le=500)
    # A2: Datenfragen (eigene Verfügbarkeit) - von «niemand» weg nur mit schriftlicher Bestätigung
    # des Anbieters (Datum, Referenz). Pflichtfelder wie oben.
    data_availability: Literal["none", "pilot", "all"]
    provider_confirmed_on: date | None
    provider_confirmed_ref: str | None = Field(max_length=200)
    # Verlauf (1630): Obergrenze für alle Organisationen (None = unverändert)
    history_max_days: Literal[0, 7, 30] | None = None


class CostCapUpdate(BaseModel):
    """1605: Kostendeckel einer Organisation. ``override`` = False: Standard des Abos gilt."""

    model_config = ConfigDict(extra="forbid")
    tenant_id: uuid.UUID
    override: bool
    # Rappen Einkauf je Monat; None = kein Deckel (nur mit override)
    cost_cap_rp: int | None = Field(default=None, ge=0, le=10_000_000)


class PilotUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: uuid.UUID
    pilot: bool


def _budget(db: Session, platform: settings_service.Platform) -> dict:
    """Plattform-Monatsbudget: Einkauf des laufenden Monats (aus gemessenen Tokens × Einkaufspreis)."""
    month = credits.month_of()
    cost = credits.platform_cost_uchf(db, month)
    budget = platform.monthly_budget_chf
    return {
        "month": month.isoformat(), "budget_chf": budget, "cost_chf": round(cost / 1_000_000, 4),
        "percent": None if not budget else round(cost / (budget * 10_000), 1),
        "reached": credits.budget_reached(db, budget, month),
    }


def _read(db: Session) -> dict:
    platform = settings_service.platform(db)
    now = datetime.now(UTC)
    month_ago = now - timedelta(days=30)
    return {
        "provider": {
            "name": provider.provider_label(),
            "host": provider.endpoint_host(),
            "key_set": bool(settings.assistant_api_key.strip()),
            "configured": provider.configured(),
        },
        "availability": platform.availability,
        "data_availability": platform.data_availability,
        "provider_confirmed_on": platform.provider_confirmed_on,
        "provider_confirmed_ref": platform.provider_confirmed_ref,
        "paused": platform.paused,
        "user_per_minute": platform.user_per_minute,
        "max_question_chars": platform.max_question_chars,
        "global_per_minute": settings.assistant_global_requests_per_minute,
        "models": platform.models.model_dump(),
        "models_fallback": platform.models_fallback,
        "updated_at": platform.updated_at,
        "paused_reason": platform.paused_reason,
        "help_per_day": platform.help_per_day,
        "history_max_days": platform.history_max_days,
        "budget": _budget(db, platform),
        "usage_month": metrics.usage_month(db, month=credits.month_of(now)),
        "cost_caps": metrics.cost_caps(db, month=credits.month_of(now)),
        "metrics": metrics.overview(db, now=now),
        "outcomes_30d": metrics.outcomes(db, since=month_ago),
        "areas_30d": metrics.areas(db, since=month_ago),
        "feedback_30d": metrics.feedback(db, since=month_ago),
        "errors_30d": metrics.errors(db, since=month_ago),
        "daily": metrics.daily(db, since=(now - timedelta(days=29)).date()),
        "tenants": metrics.tenants(db, since=month_ago),
    }


@router.get("/assistant")
def get_assistant(db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    return _read(db)


@router.put("/assistant", dependencies=[Depends(require_step_up("platform-settings"))])
def put_assistant(payload: PlatformUpdate, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    try:
        settings_service.update_platform(
            db, admin_id=admin.admin_id, availability=payload.availability, paused=payload.paused,
            user_per_minute=payload.user_per_minute, max_question_chars=payload.max_question_chars, models=payload.models,
            monthly_budget_chf=payload.monthly_budget_chf, help_per_day=payload.help_per_day,
            data_availability=payload.data_availability, provider_confirmed_on=payload.provider_confirmed_on,
            provider_confirmed_ref=payload.provider_confirmed_ref, history_max_days=payload.history_max_days,
        )
    except settings_service.ProviderConfirmationMissing as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail={"code": "assistant_provider_confirmation_required",
                                                     "message": "Schriftliche Bestätigung des Anbieters fehlt.", "params": {}}) from exc
    audit.log(db, action="assistant.platform_updated", actor_email=admin.email, entity_type="assistant_platform",
              details={"availability": payload.availability, "paused": payload.paused, "user_per_minute": payload.user_per_minute,
                       "max_question_chars": payload.max_question_chars, "monthly_budget_chf": payload.monthly_budget_chf,
                       "help_per_day": payload.help_per_day, "data_availability": payload.data_availability,
                       "provider_confirmed_on": payload.provider_confirmed_on.isoformat() if payload.provider_confirmed_on else None,
                       "provider_confirmed_ref": payload.provider_confirmed_ref, "history_max_days": payload.history_max_days,
                       "models": {stage: {"model": row.model, "fallback": row.fallback, "tariff": row.tariff} for stage, row in
                                  ((stage, getattr(payload.models, stage)) for stage in settings_service.STAGES)}})
    db.commit()
    admin_action_alert.alert(db, "security_settings_changed", actor=admin, area="assistant")
    return _read(db)


@router.put("/assistant/pilot", dependencies=[Depends(require_step_up("platform-settings"))])
def put_assistant_pilot(payload: PilotUpdate, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    tenant_id = db.scalar(select(Tenant.id).where(Tenant.public_id == payload.tenant_id))
    if tenant_id is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Nicht gefunden.", "params": {}})
    settings_service.set_tenant_pilot(db, tenant_id, payload.pilot)
    audit.log(db, action="assistant.pilot_updated", actor_email=admin.email, tenant_id=tenant_id, entity_type="assistant_tenant",
              details={"pilot": payload.pilot})
    db.commit()
    return _read(db)


@router.put("/assistant/cost-cap", dependencies=[Depends(require_step_up("platform-settings"))])
def put_assistant_cost_cap(payload: CostCapUpdate, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    """Kostendeckel je Organisation (Konsole, Owner, frische Bestätigung), mit Audit."""
    tenant_id = db.scalar(select(Tenant.id).where(Tenant.public_id == payload.tenant_id))
    if tenant_id is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Nicht gefunden.", "params": {}})
    previous = credits.cost_cap_rp(db, tenant_id)
    previous_override = bool(db.scalar(select(AssistantTenant.cost_cap_override).where(AssistantTenant.tenant_id == tenant_id)))
    settings_service.set_tenant_cost_cap(db, tenant_id, override=payload.override, cost_cap_rp=payload.cost_cap_rp)
    audit.log(db, action="assistant.cost_cap_updated", actor_email=admin.email, tenant_id=tenant_id, entity_type="assistant_tenant",
              details={"override": payload.override, "cost_cap_rp": payload.cost_cap_rp if payload.override else None,
                       "previous_rp": previous, "previous_override": previous_override})
    db.commit()
    return _read(db)


@router.post("/assistant/test")
def post_assistant_test(db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    """Verbindungstest mit fester Anfrage. Ergebnis nur erreichbar ja/nein, Dauer, Fehlercode -
    nie Antworttext, Kopfzeilen oder Schlüssel."""
    enforce_rate_limit(f"assistant_test:{admin.admin_id}", limit=5, period_seconds=600)
    stage = settings_service.platform(db).models.R
    started = time.monotonic()
    code = None
    try:
        provider.get_provider().complete(ChatRequest(
            model=stage.model, system="Antworte nur mit JSON nach Schema.", user="Verbindungstest", max_tokens=20,
            schema={"type": "object", "additionalProperties": False, "required": ["ok"], "properties": {"ok": {"type": "boolean"}}},
            schema_name="test",
        ))
    except ProviderError as exc:
        code = exc.code
    duration = int((time.monotonic() - started) * 1000)
    audit.log(db, action="assistant.connection_test", actor_email=admin.email, entity_type="assistant_platform",
              details={"ok": code is None, "code": code, "duration_ms": duration})
    db.commit()
    return {"ok": code is None, "code": code, "duration_ms": duration}
