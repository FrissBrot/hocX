"""Aufbewahrung (Mandanten-Einstellungen → Aufbewahrung, Datenschutz-Audit G / Paket 8).

Nur Mandanten-Admins. Fristen speichern, Vorschläge ansehen, bestätigen oder verwerfen.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth_security.step_up import ADMIN, require_recent_auth
from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models import RetentionProposal
from app.services import finance_retention_service, tenant_retention_service as retention
from app.services.audit_service import AuditService

router = APIRouter()


class RetentionPolicyRead(BaseModel):
    submissions_months: int | None = None
    unlinked_gallery_years: int | None = None
    # Verlauf der Kontaktdaten (1.17): Monate, None = unbegrenzt (ab Werk)
    contact_history_months: int | None = None
    # Löschfrist Kontaktdaten Ausgetretener (P7, 1.18): Monate nach Austritt, None = aus (ab Werk)
    contact_exit_months: int | None = None
    # Aufbewahrung Finanzen (FX, 1.18): Jahre, Pflichtfrist >= 10, nicht abschaltbar
    finance_years: int = 10
    auto_apply: bool = False


class RetentionPolicyUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    submissions_months: int | None = Field(default=None, ge=1, le=240)
    unlinked_gallery_years: int | None = Field(default=None, ge=1, le=50)
    # Nur wenn mitgeschickt (ältere Oberflächen setzen die Frist so nicht still auf «unbegrenzt» zurück)
    contact_history_months: int | None = Field(default=None, ge=1, le=600)
    # Löschfrist Kontaktdaten Ausgetretener (P7): 1..600 Monate; None = aus (ab Werk)
    contact_exit_months: int | None = Field(default=None, ge=1, le=600)
    # Finanz-Aufbewahrung lässt sich verlängern, aber nie unter die gesetzlichen 10 Jahre senken.
    finance_years: int | None = Field(default=None, ge=10, le=100)
    auto_apply: bool = False

    @field_validator("finance_years")
    @classmethod
    def _finance_years_not_null(cls, value: int | None) -> int | None:
        # Weglassen = unverändert; ein ausdrückliches null gäbe es in der DB nicht (NOT NULL, >= 10)
        if value is None:
            raise ValueError("finance_years darf nicht null sein (weglassen lässt die Frist unverändert)")
        return value


class RetentionProposalRead(BaseModel):
    id: uuid.UUID
    kind: Literal["submission_upload", "gallery_image", "finance_year", "contact_exit", "finance_archive"]
    label: str | None = None
    reference_date: date | None = None
    created_at: datetime


class RetentionDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: list[uuid.UUID] = Field(min_length=1, max_length=500)
    action: Literal["apply", "dismiss"]


class RetentionDecisionResult(BaseModel):
    applied: int = 0
    dismissed: int = 0
    failed: int = 0
    missing: int = 0


def _policy_read(policy) -> RetentionPolicyRead:
    return RetentionPolicyRead(
        submissions_months=policy.submissions_months,
        unlinked_gallery_years=policy.unlinked_gallery_years, contact_history_months=policy.contact_history_months,
        contact_exit_months=policy.contact_exit_months,
        finance_years=policy.finance_years if policy.finance_years is not None else 10,
        auto_apply=bool(policy.auto_apply),
    )


@router.get("/retention/policy", response_model=RetentionPolicyRead)
def get_retention_policy(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    return _policy_read(retention.get_policy(db, user.current_tenant_id))


@router.put("/retention/policy", response_model=RetentionPolicyRead)
def update_retention_policy(payload: RetentionPolicyUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    # B-10 (1.19, Entscheid): Fristen und «automatisch umsetzen» bestimmen, was gelöscht wird -
    # frische Bestätigung wie bei den übrigen Sicherheitseinstellungen
    require_recent_auth(user, kind=ADMIN, action="retention.policy")
    values = payload.model_dump()
    if "contact_history_months" not in payload.model_fields_set:
        values.pop("contact_history_months")
    # Ebenso: ältere Oberflächen ohne das Feld schalten die Löschfrist nicht still ab.
    if "contact_exit_months" not in payload.model_fields_set:
        values.pop("contact_exit_months")
    # finance_years nur setzen, wenn mitgeschickt (NOT NULL in der DB, >= 10): ältere Oberflächen
    # dürfen die Pflichtfrist nicht auf NULL zurückschreiben.
    if "finance_years" not in payload.model_fields_set:
        values.pop("finance_years")
    policy = retention.save_policy(db, user.current_tenant_id, values)
    AuditService().log(db, action="retention.policy_updated", actor=user, entity_type="tenant", entity_id=user.current_tenant_id, details=values)
    return _policy_read(policy)


@router.get("/retention/proposals", response_model=list[RetentionProposalRead])
def list_retention_proposals(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    return [
        RetentionProposalRead(id=p.id, kind=p.kind, label=p.label, reference_date=p.reference_date, created_at=p.created_at)
        for p in retention.list_open(db, user.current_tenant_id)
    ]


@router.post("/retention/proposals/refresh", response_model=list[RetentionProposalRead])
def refresh_retention_proposals(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Vorschläge sofort berechnen statt auf den nächtlichen Job zu warten (setzt nichts um)."""
    require_permission(user, P.SETTINGS_MANAGE)
    retention.refresh_proposals(db, user.current_tenant_id)
    db.commit()
    return list_retention_proposals(db, user)


@router.post("/retention/proposals/decide", response_model=RetentionDecisionResult)
def decide_retention_proposals(payload: RetentionDecision, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    if payload.action == "apply" and db.scalar(select(RetentionProposal.id).where(
        RetentionProposal.id.in_(payload.ids), RetentionProposal.tenant_id == user.current_tenant_id,
        RetentionProposal.kind == finance_retention_service.KIND,
    ).limit(1)) is not None:
        # Löscht Finanzdaten abgeschlossener Jahre endgültig: wie das übrige Löschen in der Kasse
        # nur mit finances.manage (eine Rolle mit settings.manage allein genügt nicht).
        require_permission(user, P.FINANCES_MANAGE)
    if payload.action == "apply":
        # B-10 (1.19, Entscheid): Umsetzen löscht endgültig -> frische Bestätigung; Verwerfen löscht nichts.
        # Nach den Rechteprüfungen, damit eine fehlende Berechtigung nicht erst nach dem Faktor fragt.
        require_recent_auth(user, kind=ADMIN, action="retention.apply")
    return RetentionDecisionResult(**retention.decide(db, user.current_tenant_id, payload.ids, action=payload.action, user_id=user.user_id))
