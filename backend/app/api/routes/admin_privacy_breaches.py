"""Plattform-Admin: Verzeichnis der Datenschutzverletzungen (1.10, DSV Art. 15, DSGVO Art. 33 Abs. 5).

Lesen und Schreiben nur Owner-Admins (``require_admin_owner``), Änderungen mit Passkey (Zweck
``privacy-breach``). Jede Änderung, jede Meldung an Vereine und jedes Öffnen eines Eintrags steht im
Audit-Log; Freitexte nie im Audit (nur Feldnamen). Fachlogik: services/privacy_breach_service.py.
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.admin_security import CurrentAdmin, get_current_admin, require_admin_owner
from app.core.admin_step_up import require_step_up
from app.core.db import get_db
from app.core.rate_limit import enforce_rate_limit
from app.models.legal_entities import PrivacyBreach
from app.notifications import platform as platform_notices
from app.services import privacy_breach_service as service
from app.services.audit_service import AuditService

# Jede Route verlangt zusätzlich require_admin_owner (auch Lesen: Verzeichnis nur für Owner)
router = APIRouter(dependencies=[Depends(get_current_admin)])
audit = AuditService()
NOTICE_LIMIT_PER_HOUR = 20

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
Long = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]
Count = Annotated[int, Field(ge=0, le=100_000_000)]

Status = Literal["suspected", "confirmed", "contained", "closed", "dismissed"]
Source = Literal["monitoring", "security_incident", "tenant", "data_subject", "subprocessor", "third_party", "internal", "other"]
BreachType = Literal["confidentiality", "integrity", "availability"]
Role = Literal["processor", "controller", "both"]
Category = Literal[
    "master_data", "contact", "protocol_content", "financial", "photos_location", "submissions", "credentials", "operator_customer", "other",
]
Sensitive = Literal["yes", "no", "unknown"]
Risk = Literal["unknown", "none", "low", "medium", "high"]
Authority = Literal["open", "not_required", "notified"]
Subjects = Literal["open", "not_required", "tenant", "notified"]


class BreachFields(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Status | None = None
    occurred_from: AwareDatetime | None = None
    occurred_until: AwareDatetime | None = None
    detection_source: Source | None = None
    detection_note: Note | None = None
    nature: Long | None = None
    breach_types: list[BreachType] | None = Field(default=None, max_length=3)
    operator_role: Role | None = None
    data_categories: list[Category] | None = Field(default=None, max_length=9)
    sensitive_data: Sensitive | None = None
    persons_estimate: Count | None = None
    records_estimate: Count | None = None
    cause: Long | None = None
    risk_level: Risk | None = None
    risk_assessment: Long | None = None
    immediate_measures: Long | None = None
    preventive_measures: Long | None = None
    authority_status: Authority | None = None
    authority_name: Short | None = None
    authority_notified_at: AwareDatetime | None = None
    authority_note: Note | None = None
    subjects_status: Subjects | None = None
    subjects_notified_at: AwareDatetime | None = None
    subjects_note: Note | None = None
    evidence_ref: Note | None = None
    responsible: Short | None = None


class BreachCreate(BreachFields):
    title: Title
    discovered_at: AwareDatetime


class BreachUpdate(BreachFields):
    title: Title | None = None
    discovered_at: AwareDatetime | None = None


class BreachTenantRead(BaseModel):
    id: int
    tenant_id: uuid.UUID | None
    tenant_name: str
    persons_estimate: int | None
    notified_at: datetime | None
    notified_recipients: int | None


class BreachSummaryRead(BaseModel):
    id: uuid.UUID
    reference: str
    title: str
    status: str
    discovered_at: datetime
    deadline_at: datetime
    operator_role: str
    risk_level: str
    authority_status: str
    tenants: int
    tenants_notified: int
    overdue: bool
    closed_at: datetime | None
    updated_at: datetime


class BreachRead(BreachSummaryRead):
    occurred_from: datetime | None
    occurred_until: datetime | None
    detection_source: str
    detection_note: str | None
    nature: str | None
    breach_types: list[str]
    data_categories: list[str]
    sensitive_data: str
    persons_estimate: int | None
    records_estimate: int | None
    cause: str | None
    risk_assessment: str | None
    immediate_measures: str | None
    preventive_measures: str | None
    authority_name: str | None
    authority_notified_at: datetime | None
    authority_note: str | None
    subjects_status: str
    subjects_notified_at: datetime | None
    subjects_note: str | None
    evidence_ref: str | None
    responsible: str | None
    created_at: datetime
    retention_years: int
    affected_tenants: list[BreachTenantRead]


class BreachList(BaseModel):
    items: list[BreachSummaryRead]
    total: int
    offset: int
    limit: int
    counts: dict[str, int]


class BreachTenantAdd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: uuid.UUID
    persons_estimate: Count | None = None


class BreachNotify(BaseModel):
    model_config = ConfigDict(extra="forbid")

    entry_ids: list[int] = Field(min_length=1, max_length=service.MAX_TENANTS)
    message: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=platform_notices.BREACH_MESSAGE_MAX)]


class BreachNotifyPreview(BaseModel):
    entry_id: int
    recipients: int


def _summary_values(row: PrivacyBreach, summary: service.TenantSummary | None) -> dict:
    return dict(
        id=row.public_id, reference=row.reference, title=row.title, status=row.status, discovered_at=row.discovered_at,
        deadline_at=service.deadline(row), operator_role=row.operator_role, risk_level=row.risk_level,
        authority_status=row.authority_status, tenants=summary.total if summary else 0,
        tenants_notified=summary.notified if summary else 0, overdue=service.is_overdue(row, summary),
        closed_at=row.closed_at, updated_at=row.updated_at,
    )


def _read(db: Session, row: PrivacyBreach) -> BreachRead:
    summary = service._tenant_summaries(db, [row.id]).get(row.id)
    tenants = [
        BreachTenantRead(
            id=entry.id, tenant_id=public_id, tenant_name=entry.tenant_name, persons_estimate=entry.persons_estimate,
            notified_at=entry.notified_at, notified_recipients=entry.notified_recipients,
        )
        for entry, public_id in service.tenants_of(db, row.id)
    ]
    return BreachRead(
        **_summary_values(row, summary),
        occurred_from=row.occurred_from, occurred_until=row.occurred_until, detection_source=row.detection_source,
        detection_note=row.detection_note, nature=row.nature, breach_types=list(row.breach_types or []),
        data_categories=list(row.data_categories or []), sensitive_data=row.sensitive_data, persons_estimate=row.persons_estimate,
        records_estimate=row.records_estimate, cause=row.cause, risk_assessment=row.risk_assessment,
        immediate_measures=row.immediate_measures, preventive_measures=row.preventive_measures, authority_name=row.authority_name,
        authority_notified_at=row.authority_notified_at, authority_note=row.authority_note, subjects_status=row.subjects_status,
        subjects_notified_at=row.subjects_notified_at, subjects_note=row.subjects_note, evidence_ref=row.evidence_ref,
        responsible=row.responsible, created_at=row.created_at, retention_years=service.RETENTION_YEARS, affected_tenants=tenants,
    )


def _get_or_404(db: Session, breach_id: uuid.UUID) -> PrivacyBreach:
    row = service.get(db, breach_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden")
    return row


def _rejected(exc: service.BreachError) -> HTTPException:
    """Kuratierte Ablehnung. Die Änderung selbst läuft in einem Savepoint (``db.begin_nested()``),
    der bei der Ablehnung schon zurückgerollt ist - nichts Halbfertiges bleibt in der Session."""
    return HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)})


def _log(db: Session, admin: CurrentAdmin, action: str, row: PrivacyBreach, **details) -> None:
    audit.log(db, action=action, actor_email=admin.email, entity_type="privacy_breach", entity_id=row.id,
              details={"reference": row.reference, **details})


@router.get("/privacy-breaches", response_model=BreachList)
def list_privacy_breaches(
    status: Literal["all", "open", "suspected", "confirmed", "contained", "closed", "dismissed"] = "all",
    offset: int = Query(0, ge=0, le=1_000_000),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    admin: CurrentAdmin = Depends(require_admin_owner),
):
    del admin
    data = service.list_breaches(db, status=status, offset=offset, limit=limit)
    return BreachList(
        items=[BreachSummaryRead(**_summary_values(row, data["summaries"].get(row.id))) for row in data["rows"]],
        total=data["total"], offset=offset, limit=limit, counts=data["counts"],
    )


@router.get("/privacy-breaches/{breach_id}", response_model=BreachRead)
def get_privacy_breach(breach_id: uuid.UUID, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    row = _get_or_404(db, breach_id)
    # Auch das Ansehen steht im Audit-Log (Verzeichnis mit Angaben zu Vorfällen, nur Owner)
    _log(db, admin, "admin.privacy_breach_viewed", row)
    db.commit()
    return _read(db, row)


@router.post("/privacy-breaches", status_code=201, response_model=BreachRead, dependencies=[Depends(require_step_up("privacy-breach"))])
def create_privacy_breach(payload: BreachCreate, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    try:
        with db.begin_nested():
            row = service.create(db, admin_id=admin.admin_id, **payload.model_dump())
    except service.BreachError as exc:
        raise _rejected(exc) from None
    _log(db, admin, "admin.privacy_breach_created", row, fields=sorted(payload.model_fields_set))
    db.commit()
    return _read(db, row)


@router.patch("/privacy-breaches/{breach_id}", response_model=BreachRead, dependencies=[Depends(require_step_up("privacy-breach"))])
def update_privacy_breach(
    breach_id: uuid.UUID, payload: BreachUpdate, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner),
):
    row = _get_or_404(db, breach_id)
    before = row.status
    try:
        with db.begin_nested():
            changed = service.update(db, row, payload.model_dump(include=payload.model_fields_set))
    except service.BreachError as exc:
        raise _rejected(exc) from None
    if changed:
        _log(db, admin, "admin.privacy_breach_updated", row, fields=changed,
             status={"from": before, "to": row.status} if before != row.status else None)
        db.commit()
    return _read(db, row)


@router.post("/privacy-breaches/{breach_id}/tenants", response_model=BreachRead, dependencies=[Depends(require_step_up("privacy-breach"))])
def add_privacy_breach_tenant(
    breach_id: uuid.UUID, payload: BreachTenantAdd, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner),
):
    row = _get_or_404(db, breach_id)
    try:
        with db.begin_nested():
            entry = service.add_tenant(db, row, payload.tenant_id, persons_estimate=payload.persons_estimate)
    except service.BreachError as exc:
        raise _rejected(exc) from None
    except IntegrityError as exc:
        # Erwartet nur: zwei gleichzeitige Einträge desselben Vereins (uq_privacy_breach_tenant).
        # Jede andere Verletzung ist unerwartet und gehört ins Fehlerprotokoll (from exc).
        if "uq_privacy_breach_tenant" not in str(exc.orig):
            raise HTTPException(status_code=500, detail="Die Organisation konnte nicht eingetragen werden.") from exc
        raise HTTPException(status_code=409, detail={"code": "tenant_exists", "message": "Diese Organisation ist bereits eingetragen."}) from None
    _log(db, admin, "admin.privacy_breach_tenant_added", row, tenant_id=entry.tenant_id)
    db.commit()
    return _read(db, row)


@router.delete("/privacy-breaches/{breach_id}/tenants/{entry_id}", response_model=BreachRead, dependencies=[Depends(require_step_up("privacy-breach"))])
def remove_privacy_breach_tenant(
    breach_id: uuid.UUID, entry_id: int, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner),
):
    row = _get_or_404(db, breach_id)
    entry = service.tenant_entry(db, row, entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Organisation nicht gefunden")
    tenant_id = entry.tenant_id
    try:
        with db.begin_nested():
            service.remove_tenant(db, row, entry)
    except service.BreachError as exc:
        raise _rejected(exc) from None
    _log(db, admin, "admin.privacy_breach_tenant_removed", row, tenant_id=tenant_id)
    db.commit()
    return _read(db, row)


@router.get("/privacy-breaches/{breach_id}/notify-preview", response_model=list[BreachNotifyPreview])
def preview_privacy_breach_notice(breach_id: uuid.UUID, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    """Empfängerzahl je eingetragenem Verein (Konten mit settings.manage), keine Namen."""
    del admin
    row = _get_or_404(db, breach_id)
    managers = platform_notices.settings_managers_by_tenant(db)
    return [
        BreachNotifyPreview(entry_id=entry.id, recipients=len(managers.get(entry.tenant_id, [])) if entry.tenant_id else 0)
        for entry, _public_id in service.tenants_of(db, row.id)
    ]


@router.post("/privacy-breaches/{breach_id}/notify", response_model=BreachRead, dependencies=[Depends(require_step_up("privacy-breach"))])
def notify_privacy_breach_tenants(
    breach_id: uuid.UUID, payload: BreachNotify, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Meldung an die Vereins-Admins der gewählten Vereine (Erst- oder Nachmeldung). Der Text geht
    an die Empfänger, steht aber nicht im Audit-Log."""
    row = _get_or_404(db, breach_id)
    enforce_rate_limit("admin-privacy-breach-notice:platform", limit=NOTICE_LIMIT_PER_HOUR, period_seconds=3600)
    wanted = list(dict.fromkeys(payload.entry_ids))
    entries = [service.tenant_entry(db, row, entry_id) for entry_id in wanted]
    if any(entry is None for entry in entries):
        raise HTTPException(status_code=404, detail="Organisation nicht gefunden")
    try:
        with db.begin_nested():
            results = service.notify_tenants(db, row, [entry for entry in entries if entry is not None], message=payload.message)
    except service.BreachError as exc:
        raise _rejected(exc) from None
    _log(db, admin, "admin.privacy_breach_tenants_notified", row,
         tenants=[{"tenant_id": item["tenant_id"], "recipients": item["recipients"]} for item in results])
    db.commit()
    return _read(db, row)
