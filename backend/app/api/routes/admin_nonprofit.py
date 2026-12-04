"""Plattform-Admin: hocX Nonprofit prüfen (Seite «Nonprofit» im Adminportal, Tab im Mandanten).

Anträge stellen Mandanten-Admins (routes/nonprofit.py). Hier werden sie genehmigt (Zulassung und
Verifizierung atomar, nonprofit_service.approve) oder mit Begründung abgelehnt; eine Zulassung kann
entzogen werden. Entscheidungen nur mit ``require_admin_write`` und immer im Audit-Log. Lesen dürfen
alle Plattform-Admins; die E-Mail des Antragstellers (Personendaten eines fremden Mandanten) sieht
wie bei der Verifizierung nur «owner».
"""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.admin_security import CurrentAdmin, get_current_admin, require_admin_write
from app.core.db import get_db
from app.models import NonprofitApplication, Plan, Tenant
from app.models.entities import AppUser, PlatformAdmin
from app.services import nonprofit_service as nonprofit
from app.services import public_id_service

router = APIRouter()

STATUSES = ("pending", "approved", "rejected", "withdrawn")


class AdminNonprofitApplicationRead(BaseModel):
    id: uuid.UUID
    tenant_id: uuid.UUID
    current_tenant_name: str
    tenant_name: str
    status: str
    legal_form: str
    purpose: str
    contribution: str
    areas: list[str]
    website_url: str | None
    evidence: str | None
    contact_name: str | None
    contact_role: str | None
    requested_by_email: str | None
    requested_at: datetime
    decided_at: datetime | None
    decided_by_email: str | None
    decision_note: str | None
    # Aktueller Stand des Mandanten (nicht zum Antragszeitpunkt)
    tenant_verified_at: datetime | None
    tenant_approved_at: datetime | None
    tenant_plan_name: str | None


class AdminTenantNonprofitRead(BaseModel):
    tenant_id: uuid.UUID
    tenant_name: str
    approved_at: datetime | None
    approved_by_email: str | None
    revoked_at: datetime | None
    revoked_note: str | None
    verified_at: datetime | None
    eligible: bool
    plan_code: str | None
    plan_name: str | None
    plan_nonprofit_only: bool
    # Nonprofit-Plan ohne Berechtigung: läuft bis Periodenende, danach keine Verlängerung
    needs_rebooking: bool
    applications: list[AdminNonprofitApplicationRead]


class AdminNonprofitDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    note: str | None = Field(None, max_length=2000)
    # Beim Genehmigen Pflicht: der Name, den der Plattform-Admin geprüft hat (wird mitverifiziert)
    expected_name: str | None = Field(None, max_length=500)


def _email(db: Session, model: type, row_id: int | None) -> str | None:
    if row_id is None:
        return None
    row = db.get(model, row_id)
    return getattr(row, "email", None) if row is not None else None


def _is_owner(admin: CurrentAdmin) -> bool:
    return admin.role == "owner"  # rbac-ok: Plattform-Admin-Rolle (owner/support), kein Mandanten-Rollencode


def _application_read(db: Session, row: NonprofitApplication, tenant: Tenant, *, owner: bool) -> AdminNonprofitApplicationRead:
    plan = db.get(Plan, tenant.plan_code) if tenant.plan_code else None
    return AdminNonprofitApplicationRead(
        id=row.public_id,
        tenant_id=tenant.public_id,
        current_tenant_name=tenant.name,
        tenant_name=row.tenant_name,
        status=row.status,
        legal_form=row.legal_form,
        purpose=row.purpose,
        contribution=row.contribution,
        areas=list(row.areas or []),
        website_url=row.website_url,
        evidence=row.evidence,
        # Personendaten eines fremden Mandanten: wie die E-Mail nur für owner-Admins
        contact_name=row.contact_name if owner else None,
        contact_role=row.contact_role if owner else None,
        requested_by_email=_email(db, AppUser, row.requested_by) if owner else None,
        requested_at=row.requested_at,
        decided_at=row.decided_at,
        decided_by_email=_email(db, PlatformAdmin, row.decided_by_admin_id),
        decision_note=row.decision_note,
        tenant_verified_at=tenant.identity_verified_at,
        tenant_approved_at=tenant.nonprofit_approved_at,
        tenant_plan_name=plan.name if plan is not None else None,
    )


def _tenant_or_404(db: Session, tenant_id: uuid.UUID) -> Tenant:
    tenant = public_id_service.get_by_public_id(db, Tenant, tenant_id)  # nosemgrep: public-id-lookup-without-tenant -- Plattform-Admin-Route (get_current_admin), mandantenübergreifend gewollt
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return tenant


def _tenant_read(db: Session, tenant: Tenant, *, owner: bool) -> AdminTenantNonprofitRead:
    plan = db.get(Plan, tenant.plan_code) if tenant.plan_code else None
    nonprofit_plan = bool(plan is not None and plan.nonprofit_only)
    return AdminTenantNonprofitRead(
        tenant_id=tenant.public_id,
        tenant_name=tenant.name,
        approved_at=tenant.nonprofit_approved_at,
        approved_by_email=_email(db, PlatformAdmin, tenant.nonprofit_approved_by_admin_id),
        revoked_at=tenant.nonprofit_revoked_at,
        revoked_note=tenant.nonprofit_revoked_note,
        verified_at=tenant.identity_verified_at,
        eligible=nonprofit.is_eligible(tenant),
        plan_code=tenant.plan_code,
        plan_name=plan.name if plan is not None else None,
        plan_nonprofit_only=nonprofit_plan,
        needs_rebooking=nonprofit_plan and not nonprofit.is_eligible(tenant),
        applications=[_application_read(db, row, tenant, owner=owner) for row in nonprofit.applications(db, tenant.id)],
    )


@router.get("/nonprofit-applications", response_model=list[AdminNonprofitApplicationRead])
def list_nonprofit_applications(
    status: str = Query("pending", pattern="^(pending|approved|rejected|withdrawn|all)$"),
    db: Session = Depends(get_db),
    admin: CurrentAdmin = Depends(get_current_admin),
):
    owner = _is_owner(admin)
    query = select(NonprofitApplication, Tenant).join(Tenant, Tenant.id == NonprofitApplication.tenant_id)
    if status != "all":
        query = query.where(NonprofitApplication.status == status)
    rows = db.execute(query.order_by(NonprofitApplication.requested_at.asc()).limit(200)).all()
    return [_application_read(db, row, tenant, owner=owner) for row, tenant in rows]


@router.get("/nonprofit-applications/counts", response_model=dict[str, int])
def count_nonprofit_applications(db: Session = Depends(get_db), _: CurrentAdmin = Depends(get_current_admin)):
    """Zähler der Filter (nur Anzahlen) plus Mandanten, die zum Umbuchen gemeldet sind."""
    counts = dict.fromkeys(STATUSES, 0)
    for status, count in db.execute(select(NonprofitApplication.status, func.count()).group_by(NonprofitApplication.status)).all():
        if status in counts:
            counts[status] = int(count)
    counts["all"] = sum(counts.values())
    counts["needs_rebooking"] = int(db.scalar(select(func.count(Tenant.id)).where(nonprofit.needs_rebooking_condition())) or 0)
    return counts


@router.get("/tenants/{tenant_id}/nonprofit", response_model=AdminTenantNonprofitRead)
def get_tenant_nonprofit(tenant_id: uuid.UUID, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(get_current_admin)):
    return _tenant_read(db, _tenant_or_404(db, tenant_id), owner=_is_owner(admin))


def _decide(db: Session, tenant_id: uuid.UUID, action) -> AdminTenantNonprofitRead:
    tenant = _tenant_or_404(db, tenant_id)
    try:
        action(tenant)
    except nonprofit.NonprofitStateError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(exc)) from None
    db.commit()
    return _tenant_read(db, tenant, owner=True)  # Entscheidungen nur mit require_admin_write (owner)


@router.post("/tenants/{tenant_id}/nonprofit/approve", response_model=AdminTenantNonprofitRead)
def approve_nonprofit(tenant_id: uuid.UUID, body: AdminNonprofitDecision, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_write)):
    if body.expected_name is None:
        raise HTTPException(status_code=422, detail="expected_name is required")
    expected_name = body.expected_name
    return _decide(
        db, tenant_id,
        lambda tenant: nonprofit.approve(db, tenant, admin_id=admin.admin_id, admin_email=admin.email, note=body.note, expected_name=expected_name),
    )


@router.post("/tenants/{tenant_id}/nonprofit/reject", response_model=AdminTenantNonprofitRead)
def reject_nonprofit(tenant_id: uuid.UUID, body: AdminNonprofitDecision, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_write)):
    return _decide(db, tenant_id, lambda tenant: nonprofit.reject(db, tenant, admin_id=admin.admin_id, admin_email=admin.email, note=body.note))


@router.post("/tenants/{tenant_id}/nonprofit/revoke", response_model=AdminTenantNonprofitRead)
def revoke_nonprofit(tenant_id: uuid.UUID, body: AdminNonprofitDecision, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_write)):
    return _decide(db, tenant_id, lambda tenant: nonprofit.revoke(db, tenant, admin_email=admin.email, note=body.note))
