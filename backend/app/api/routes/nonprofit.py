"""hocX Nonprofit aus Sicht des Mandanten (Einstellungen › Abo & Nutzung › Nonprofit).

- Stand lesen: Zulassung, Verifizierung, Berechtigung, Anträge (inkl. Ablehnungsgrund) und die
  Nonprofit-Pläne aus dem Preiskatalog.
- Antrag stellen bzw. offenen Antrag zurückziehen. Genehmigt oder abgelehnt wird im Adminportal
  (routes/admin_nonprofit.py). Ein Antrag ändert weder Verifizierung noch Abo noch Berechtigung.
- Zulassung alle 2 Jahre bestätigen (ab 30 Tage vor Ablauf, ``POST /nonprofit/confirmation``):
  vor Ablauf verlängert das sofort, die Angaben gehen zur Kenntnis ans Adminportal; nach Ablauf
  wird daraus ein Antrag auf Verlängerung, den der Plattform-Admin prüft (0722).

Alles nur für den eigenen Mandanten (``user.current_tenant_id``) und mit ``settings.manage``
(Antragsangaben sind Verwaltungsdaten). Gebucht wird über die bestehende Abo-Verwaltung des
Betreibers; einen Buchungsweg für Mandanten gibt es hier bewusst nicht.
"""
from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_permission
from app.documents.strings import normalize_language, text
from app.models import NonprofitApplication, NonprofitConfirmation, NonprofitDraft, Tenant
from app.services import nonprofit_service as nonprofit

router = APIRouter()


class NonprofitApplicationRead(BaseModel):
    status: str
    tenant_name: str
    legal_form: str
    purpose: str
    contribution: str
    areas: list[str]
    website_url: str | None
    evidence: str | None
    contact_name: str
    contact_role: str
    requested_at: datetime
    decided_at: datetime | None
    # Begründung einer Ablehnung (bzw. Notiz der Genehmigung) - sieht der Mandanten-Admin
    decision_note: str | None


class NonprofitPlanRead(BaseModel):
    code: str
    name: str
    description: str | None
    price_monthly_rp: int | None
    price_yearly_rp: int | None
    included_user_limit: int | None
    included_storage_bytes: int | None
    current: bool


class NonprofitConfirmationRead(BaseModel):
    confirmed_at: datetime
    changed: bool
    # 0722: nach Ablauf bestätigt - Antrag auf Verlängerung
    renewal_requested: bool = False


class NonprofitDetailsRead(BaseModel):
    """Letzter bestätigter Stand (Vorbelegung des Bestätigen-Formulars)."""

    legal_form: str
    purpose: str
    contribution: str
    areas: list[str]
    website_url: str | None
    evidence: str | None
    contact_name: str
    contact_role: str


class NonprofitDraftRead(BaseModel):
    """Zwischengespeicherter Antrag der Organisation (0930): für alle Administratoren sichtbar, nie für das Adminportal."""

    legal_form: str
    purpose: str
    contribution: str
    areas: list[str]
    website_url: str
    evidence: str
    contact_name: str
    contact_role: str
    updated_at: datetime
    # Anzeigename des letzten Bearbeiters (None, wenn das Konto nicht mehr existiert)
    updated_by: str | None


class NonprofitStatusRead(BaseModel):
    # none | pending | approved | rejected (letzter Antrag) - «approved» nur mit aktiver Zulassung
    status: str
    approved_at: datetime | None
    revoked_at: datetime | None
    # Grund des Entzugs: admin | verification_revoked (Text übersetzt die Oberfläche)
    revoked_reason: str | None = None
    # Gültigkeit (alle 2 Jahre bestätigen): Ablauf, letzte Bestätigung, Formular offen, abgelaufen
    expires_at: datetime | None = None
    reconfirmed_at: datetime | None = None
    confirm_due: bool = False
    expired: bool = False
    # Nach Ablauf bestätigt (0722): Antrag auf Verlängerung wartet auf den Plattform-Admin
    renewal_requested_at: datetime | None = None
    # Nach Entzug und Ende der bezahlten Periode: Features des Nonprofit-Plans nur lesbar
    read_only_since: datetime | None = None
    details: NonprofitDetailsRead | None = None
    draft: NonprofitDraftRead | None = None
    confirmations: list[NonprofitConfirmationRead] = []
    verified_at: datetime | None
    # Zulassung UND Verifizierung: Nonprofit-Pläne sind buchbar
    eligible: bool
    current_plan_code: str | None
    applications: list[NonprofitApplicationRead]
    plans: list[NonprofitPlanRead]
    legal_forms: list[str]
    areas: list[str]


class NonprofitApplicationWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    legal_form: str = Field(..., max_length=40)
    purpose: str = Field(..., min_length=1, max_length=4000)
    contribution: str = Field(..., min_length=1, max_length=4000)
    areas: list[str] = Field(default_factory=list, max_length=len(nonprofit.AREAS))
    website_url: str | None = Field(None, max_length=500, pattern=r"^(https?://\S+)?$")
    evidence: str | None = Field(None, max_length=2000)
    contact_name: str = Field(..., min_length=1, max_length=200)
    contact_role: str = Field(..., min_length=1, max_length=200)
    confirms_no_profit: bool
    confirms_volunteer_led: bool


class NonprofitDraftWrite(BaseModel):
    """Entwurf: dieselben Felder wie der Antrag, keine Pflichtprüfung (alles darf leer sein), keine Bestätigungen."""

    model_config = ConfigDict(extra="forbid")

    legal_form: str = Field("", max_length=40)
    purpose: str = Field("", max_length=4000)
    contribution: str = Field("", max_length=4000)
    areas: list[str] = Field(default_factory=list, max_length=len(nonprofit.AREAS))
    website_url: str = Field("", max_length=500, pattern=r"^(https?://\S+)?$")
    evidence: str = Field("", max_length=2000)
    contact_name: str = Field("", max_length=200)
    contact_role: str = Field("", max_length=200)


def _draft_read(db: Session, row: NonprofitDraft | None) -> NonprofitDraftRead | None:
    if row is None:
        return None
    return NonprofitDraftRead(
        legal_form=row.legal_form, purpose=row.purpose, contribution=row.contribution, areas=list(row.areas or []),
        website_url=row.website_url, evidence=row.evidence, contact_name=row.contact_name, contact_role=row.contact_role,
        updated_at=row.updated_at, updated_by=nonprofit.draft_author_name(db, row),
    )


def _application_read(row: NonprofitApplication) -> NonprofitApplicationRead:
    return NonprofitApplicationRead(
        status=row.status, tenant_name=row.tenant_name, legal_form=row.legal_form, purpose=row.purpose,
        contribution=row.contribution, areas=list(row.areas or []), website_url=row.website_url, evidence=row.evidence,
        contact_name=row.contact_name, contact_role=row.contact_role, requested_at=row.requested_at,
        decided_at=row.decided_at, decision_note=row.decision_note,
    )


def _status(tenant: Tenant, rows: list[NonprofitApplication]) -> str:
    if nonprofit.is_approved(tenant):
        return "approved"
    latest = next((row for row in rows if row.status != "withdrawn"), None)
    if latest is None or latest.status == "approved":
        # Ein früher genehmigter Antrag ohne aktive Zulassung (entzogen) zählt als «kein Antrag»
        return "none"
    return latest.status


def _details(row: NonprofitApplication | NonprofitConfirmation | None) -> NonprofitDetailsRead | None:
    if row is None:
        return None
    return NonprofitDetailsRead(
        legal_form=row.legal_form, purpose=row.purpose, contribution=row.contribution, areas=list(row.areas or []),
        website_url=row.website_url, evidence=row.evidence, contact_name=row.contact_name, contact_role=row.contact_role,
    )


def _read(db: Session, tenant: Tenant) -> NonprofitStatusRead:
    rows = nonprofit.applications(db, tenant.id)
    approved = nonprofit.is_approved(tenant)
    renewal = nonprofit.open_renewal(db, tenant.id) if approved else None
    return NonprofitStatusRead(
        status=_status(tenant, rows),
        approved_at=tenant.nonprofit_approved_at,
        revoked_at=tenant.nonprofit_revoked_at,
        revoked_reason=tenant.nonprofit_revoked_reason,
        expires_at=tenant.nonprofit_expires_at if approved else None,
        reconfirmed_at=tenant.nonprofit_reconfirmed_at if approved else None,
        confirm_due=nonprofit.confirm_window_open(tenant),
        expired=nonprofit.is_expired(tenant),
        renewal_requested_at=renewal.confirmed_at if renewal is not None else None,
        read_only_since=tenant.nonprofit_lapsed_at,
        details=_details(nonprofit.latest_details(db, tenant.id)) if approved else None,
        draft=_draft_read(db, nonprofit.get_draft(db, tenant.id)),
        confirmations=[NonprofitConfirmationRead(confirmed_at=row.confirmed_at, changed=row.changed, renewal_requested=row.renewal_requested) for row in nonprofit.confirmations(db, tenant.id)],
        verified_at=tenant.identity_verified_at,
        eligible=nonprofit.is_eligible(tenant),
        current_plan_code=tenant.plan_code,
        applications=[_application_read(row) for row in rows],
        plans=[
            NonprofitPlanRead(
                code=plan.code, name=plan.name, description=plan.description, price_monthly_rp=plan.price_monthly_rp,
                price_yearly_rp=plan.price_yearly_rp, included_user_limit=plan.included_user_limit,
                included_storage_bytes=plan.included_storage_bytes, current=plan.code == tenant.plan_code,
            )
            for plan in nonprofit.nonprofit_plans(db)
        ],
        legal_forms=list(nonprofit.LEGAL_FORMS),
        areas=list(nonprofit.AREAS),
    )


def _tenant(db: Session, user: CurrentUser) -> Tenant:
    tenant = db.get(Tenant, user.current_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail=text(normalize_language(user.preferred_language), "apiError.notFound"))
    return tenant


def _state_error(user: CurrentUser, exc: ValueError) -> HTTPException:
    return HTTPException(status_code=409, detail=text(normalize_language(user.preferred_language), str(exc)))


@router.get("/nonprofit", response_model=NonprofitStatusRead)
def get_nonprofit_status(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    return _read(db, _tenant(db, user))


@router.post("/nonprofit/application", response_model=NonprofitStatusRead)
def submit_nonprofit_application(body: NonprofitApplicationWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    # Einreichen/Zurückziehen in Schleife würde Zeilen bis zur Aufbewahrungsfrist anhäufen
    enforce_rate_limit(f"nonprofit-application:{user.current_tenant_id}", limit=10, period_seconds=3600)
    tenant = _tenant(db, user)
    data = nonprofit.ApplicationInput(**body.model_dump())
    try:
        nonprofit.submit(db, tenant, actor=user, data=data)
    except nonprofit.NonprofitStateError as exc:
        db.rollback()
        raise _state_error(user, exc) from None
    db.commit()
    return _read(db, tenant)


@router.delete("/nonprofit/application", response_model=NonprofitStatusRead)
def withdraw_nonprofit_application(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    tenant = _tenant(db, user)
    try:
        nonprofit.withdraw(db, tenant, actor=user)
    except nonprofit.NonprofitStateError as exc:
        db.rollback()
        raise _state_error(user, exc) from None
    db.commit()
    return _read(db, tenant)


@router.put("/nonprofit/draft", response_model=NonprofitStatusRead)
def save_nonprofit_draft(body: NonprofitDraftWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Entwurf des Antrags speichern (Autosave der Oberfläche); ersetzt den bisherigen Entwurf der Organisation."""
    require_permission(user, P.SETTINGS_MANAGE)
    # Autosave ~1 s nach der letzten Eingabe: grosszügig, aber nicht unbegrenzt
    enforce_rate_limit(f"nonprofit-draft:{user.current_tenant_id}", limit=240, period_seconds=3600)
    tenant = _tenant(db, user)
    try:
        nonprofit.save_draft(db, tenant, actor=user, data=nonprofit.DraftInput(**{**body.model_dump(), "areas": tuple(body.areas)}))
    except nonprofit.NonprofitStateError as exc:
        db.rollback()
        raise _state_error(user, exc) from None
    db.commit()
    return _read(db, tenant)


@router.delete("/nonprofit/draft", response_model=NonprofitStatusRead)
def discard_nonprofit_draft(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    tenant = _tenant(db, user)
    nonprofit.delete_draft(db, tenant.id)
    db.commit()
    return _read(db, tenant)


class NonprofitConfirmationWrite(NonprofitApplicationWrite):
    """Bestätigung alle 2 Jahre: dieselben Angaben wie der Antrag (vorbelegt, aktualisierbar)."""


@router.post("/nonprofit/confirmation", response_model=NonprofitStatusRead)
def confirm_nonprofit(body: NonprofitConfirmationWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    enforce_rate_limit(f"nonprofit-confirmation:{user.current_tenant_id}", limit=10, period_seconds=3600)
    tenant = _tenant(db, user)
    data = nonprofit.ConfirmationInput(**body.model_dump())
    try:
        row = nonprofit.confirm(db, tenant, actor=user, data=data)
    except nonprofit.NonprofitStateError as exc:
        db.rollback()
        raise _state_error(user, exc) from None
    db.commit()
    if row.renewal_requested:
        from app.services.admin_overview_service import invalidate_nav_counts

        # Verlängerungsantrag sofort im Adminportal zählen (Glocke/Navigation)
        invalidate_nav_counts()
    return _read(db, tenant)
