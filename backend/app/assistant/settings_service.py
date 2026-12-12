"""Freigaben des KI-Assistenten: Plattform (Verfügbarkeit dreistufig, Notschalter, Grenzen,
Modelltabelle), Organisation (Opt-in, Pilot), Person (Recht ``assistant.use``).

«Aus als Standard» auf jeder Ebene: Verfügbarkeit ``none``, Organisation aus, Feature in keinem
Plan. Anbieter, Endpunkt und Schlüssel stehen nie hier (nur Server-Konfiguration).
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session
from typing import Annotated

from app.assistant import provider
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser
from app.models import AssistantPlatform, AssistantTenant

AVAILABILITY = ("none", "pilot", "all")
# Stufen in A1: R = Einordnung, S = einfache Hilfe. M/L (Werkzeuge, gründlich) folgen mit A2.
STAGES = ("R", "S")
ModelName = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/:-]{0,119}$")]


class StageModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: ModelName
    fallback: ModelName | None = None
    max_tokens: int = Field(ge=50, le=4000)
    # Credits je 1000 Tokens (Plan 6), intern; angezeigt werden «Fragen»
    weight_in: float = Field(ge=0, le=100)
    weight_out: float = Field(ge=0, le=100)


class ModelTable(BaseModel):
    model_config = ConfigDict(extra="forbid")

    R: StageModel
    S: StageModel


DEFAULT_MODELS = ModelTable(
    R=StageModel(model="google/gemma-4-31B-it", fallback="mistralai/Ministral-3-14B-Instruct-2512", max_tokens=200,
                 weight_in=0.16, weight_out=0.32),
    S=StageModel(model="google/gemma-4-31B-it", fallback="mistralai/Ministral-3-14B-Instruct-2512", max_tokens=700,
                 weight_in=0.16, weight_out=0.32),
)


@dataclass(frozen=True)
class Platform:
    availability: str = "none"
    paused: bool = False
    user_per_minute: int = 6
    max_question_chars: int = 2000
    models: ModelTable = field(default_factory=lambda: DEFAULT_MODELS)
    updated_at: datetime | None = None


def parse_models(raw: object) -> ModelTable:
    """Gespeicherte Tabelle; ungültig/leer = Standard (nie eine halbe Tabelle verwenden)."""
    try:
        return ModelTable.model_validate(raw)
    except ValueError:
        return DEFAULT_MODELS


def platform(db: Session) -> Platform:
    row = db.get(AssistantPlatform, True)
    if row is None:
        return Platform()
    return Platform(availability=row.availability, paused=row.paused, user_per_minute=row.user_per_minute,
                    max_question_chars=row.max_question_chars, models=parse_models(row.models), updated_at=row.updated_at)


def update_platform(db: Session, *, admin_id: int | None, availability: str, paused: bool, user_per_minute: int,
                    max_question_chars: int, models: ModelTable) -> AssistantPlatform:
    if availability not in AVAILABILITY:
        raise ValueError("availability")
    row = db.get(AssistantPlatform, True)
    if row is None:
        row = AssistantPlatform(id=True)
        db.add(row)
    row.availability = availability
    row.paused = paused
    row.user_per_minute = user_per_minute
    row.max_question_chars = max_question_chars
    row.models = models.model_dump()
    row.updated_at = datetime.now(UTC)
    row.updated_by_admin_id = admin_id
    db.flush()
    return row


def tenant_row(db: Session, tenant_id: int) -> AssistantTenant | None:
    return db.scalar(select(AssistantTenant).where(AssistantTenant.tenant_id == tenant_id))


def _upsert_tenant(db: Session, tenant_id: int, values: dict) -> None:
    stmt = pg_insert(AssistantTenant).values(tenant_id=tenant_id, **values)
    db.execute(stmt.on_conflict_do_update(index_elements=[AssistantTenant.tenant_id], set_=values,
                                          where=AssistantTenant.tenant_id == tenant_id))
    db.flush()


def set_tenant_enabled(db: Session, tenant_id: int, enabled: bool, *, actor_user_id: int) -> None:
    """Opt-in der Organisation. Ändert nie das Pilot-Kennzeichen."""
    _upsert_tenant(db, tenant_id, {"enabled": enabled, "updated_by": actor_user_id})


def set_tenant_pilot(db: Session, tenant_id: int, pilot: bool) -> None:
    """Nur Plattform-Administration (Systemkontext)."""
    _upsert_tenant(db, tenant_id, {"pilot": pilot})


def offer_reason(db: Session, user: CurrentUser, settings: Platform | None = None) -> str | None:
    """Warum die Organisation den Assistenten gerade nicht einschalten/nutzen kann (unabhängig von
    ihrem eigenen Opt-in). None = angeboten."""
    settings = settings or platform(db)
    if not provider.configured():
        return "not_configured"
    if settings.availability == "none":
        return "platform_off"
    if not user.has_feature(F.ASSISTANT):
        return "feature_not_booked"
    if settings.availability == "pilot":
        row = tenant_row(db, user.current_tenant_id)
        if row is None or not row.pilot:
            return "not_in_pilot"
    return None


def availability_reason(db: Session, user: CurrentUser, settings: Platform | None = None) -> str | None:
    """Warum die Person gerade nicht fragen kann (None = kann fragen). Reihenfolge: Plattform,
    Abo, Pilot, Organisation, Notschalter, Recht."""
    settings = settings or platform(db)
    reason = offer_reason(db, user, settings)
    if reason is not None:
        return reason
    row = tenant_row(db, user.current_tenant_id)
    if row is None or not row.enabled:
        return "tenant_disabled"
    if settings.paused:
        return "paused"
    if not user.can(P.ASSISTANT_USE):
        return "permission_missing"
    return None


def credits(stage: StageModel, tokens_in: int, tokens_out: int) -> int:
    """Credits aus dem Verbrauch (aufgerundet, mindestens 1 bei Verbrauch)."""
    value = tokens_in / 1000 * stage.weight_in + tokens_out / 1000 * stage.weight_out
    return max(1, math.ceil(value)) if tokens_in or tokens_out else 0
