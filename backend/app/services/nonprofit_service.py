"""hocX Nonprofit (1.13): Antrag, Prüfung und Tarifberechtigung.

Ablauf: Eine Organisation startet regulär (z. B. mit dem kostenlosen Starter-Abo). Ein
Mandanten-Admin (``settings.manage``) beantragt in den Einstellungen unter «Abo & Nutzung» den
Nonprofit-Status (``nonprofit_application``, höchstens ein offener Antrag je Mandant). Der Antrag
selbst ändert weder Verifizierung noch Abo noch Berechtigung.

Ein Plattform-Admin genehmigt oder lehnt mit Begründung ab. Eine Genehmigung setzt in derselben
Transaktion die Zulassung (``tenant.nonprofit_approved_*``) und - falls noch nicht vorhanden - die
Verifizierung der Organisation über die bestehende Logik (``identity_verification_service.approve``,
damit gilt auch die 1.12-Regel «verifizierter Name nur über den Support»). Eine bestehende
Verifizierung bleibt unverändert; eine Ablehnung ändert keine Verifizierung. Eine Genehmigung bucht
nichts: der Mandant bleibt auf seinem Abo, bis ein Tarif gewählt wird.

Berechtigung für Nonprofit-Pläne (``plan.nonprofit_only``) = Zulassung UND gültige Verifizierung.
Geprüft wird serverseitig bei jedem Wechsel auf einen solchen Plan (``ensure_plan_allowed``, über
``AdminTenantService.update_tenant_subscription`` für Einzelwechsel, Sammelaktion und «Neuer
Mandant»); Tarifnamen oder Preise sind nie das Merkmal.

Entzug (Zulassung oder Verifizierung) bei laufendem Nonprofit-Abo (Nutzer-Entscheid 3.12.2026):
das Abo läuft bis zum Ende der bereits abgerechneten Periode, danach entsteht keine neue Forderung
(``cashflow_service.sync_charges``); das Adminportal meldet den Mandanten zum Umbuchen
(``needs_rebooking_condition``). Keine automatische Umbuchung, keine Datenlöschung.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.models import NonprofitApplication, Plan, Tenant
from app.services import identity_verification_service as verification
from app.services.audit_service import AuditService

audit = AuditService()

LEGAL_FORMS = ("association", "foundation", "cooperative", "group", "other")
# Bereiche des gesellschaftlichen Nutzens (Website «Wer mitmachen kann»)
AREAS = ("youth", "sport", "culture", "social", "health", "nature", "education", "neighbourhood", "humanitarian")
NOTE_MAX = 2000


class NonprofitStateError(ValueError):
    """Kuratierter Zustandsfehler (Schlüssel ``apiError.*``), z. B. schon offen, kein Antrag."""


class NonprofitPlanNotAllowedError(ValueError):
    """Wechsel auf einen Nonprofit-Plan ohne Zulassung und Verifizierung."""

    code = "nonprofit_plan_not_allowed"


@dataclass(frozen=True)
class ApplicationInput:
    legal_form: str
    purpose: str
    contribution: str
    areas: list[str]
    website_url: str | None
    evidence: str | None
    contact_name: str
    contact_role: str
    confirms_no_profit: bool
    confirms_volunteer_led: bool


def is_approved(tenant: Tenant) -> bool:
    return tenant.nonprofit_approved_at is not None


def is_eligible(tenant: Tenant) -> bool:
    """Darf Nonprofit-Pläne buchen: zugelassen UND (weiterhin) verifiziert."""
    return tenant.nonprofit_approved_at is not None and tenant.identity_verified_at is not None


def eligible_condition():
    """SQL-Bedingung zu is_eligible (für Listen und den Forderungsabgleich)."""
    return and_(Tenant.nonprofit_approved_at.is_not(None), Tenant.identity_verified_at.is_not(None))


def needs_rebooking_condition():
    """Mandant steht auf einem Nonprofit-Plan, ist aber (nicht mehr) berechtigt."""
    nonprofit_plans = select(Plan.code).where(Plan.nonprofit_only.is_(True))
    return and_(Tenant.plan_code.in_(nonprofit_plans), ~eligible_condition())


def ensure_plan_allowed(db: Session, tenant: Tenant | None, plan_code: str | None) -> None:
    """Wirft NonprofitPlanNotAllowedError, wenn auf einen Nonprofit-Plan gewechselt werden soll und
    der Mandant nicht berechtigt ist. Bleibt der Plan gleich, ist das kein Wechsel (der Betreiber
    kann Zyklus, Rabatt oder Vertragsende eines gemeldeten Mandanten weiter pflegen)."""
    if plan_code is None:
        return
    if tenant is not None and tenant.plan_code == plan_code:
        return
    plan = db.get(Plan, plan_code)
    if plan is None or not plan.nonprofit_only:
        return
    if tenant is None or not is_eligible(tenant):
        raise NonprofitPlanNotAllowedError(NonprofitPlanNotAllowedError.code)


def nonprofit_plans(db: Session) -> list[Plan]:
    """Buchbare Nonprofit-Pläne, günstigster zuerst (wie die Website)."""
    return list(
        db.scalars(
            select(Plan)
            .where(Plan.nonprofit_only.is_(True), Plan.is_bookable.is_(True))
            .order_by(Plan.price_yearly_rp.asc().nulls_last(), Plan.price_monthly_rp.asc().nulls_last(), Plan.code.asc())
        )
    )


def pending_application(db: Session, tenant_id: int) -> NonprofitApplication | None:
    return db.scalar(
        select(NonprofitApplication).where(NonprofitApplication.tenant_id == tenant_id, NonprofitApplication.status == "pending")
    )


def applications(db: Session, tenant_id: int, *, limit: int = 20) -> list[NonprofitApplication]:
    return list(
        db.scalars(
            select(NonprofitApplication)
            .where(NonprofitApplication.tenant_id == tenant_id)
            .order_by(NonprofitApplication.requested_at.desc(), NonprofitApplication.id.desc())
            .limit(limit)
        )
    )


def _clean(value: str | None, limit: int) -> str | None:
    cleaned = (value or "").strip()
    return cleaned[:limit] or None


def lock_tenant(db: Session, tenant: Tenant) -> None:
    """Mandantenzeile sperren und neu lesen (FOR NO KEY UPDATE) - vor Prüfung und Wechsel."""
    _lock(db, tenant)


def _lock(db: Session, tenant: Tenant) -> None:
    # Gleiche Sperre wie die Verifizierung (Mandant zuerst): parallele Anträge/Entscheidungen
    # warten aufeinander statt am Unique-Index zu scheitern.
    db.flush()
    db.refresh(tenant, with_for_update={"key_share": True})


def submit(db: Session, tenant: Tenant, *, actor: CurrentUser, data: ApplicationInput) -> NonprofitApplication:
    _lock(db, tenant)
    if is_approved(tenant):
        raise NonprofitStateError("apiError.nonprofitAlreadyApproved")
    if pending_application(db, tenant.id) is not None:
        raise NonprofitStateError("apiError.nonprofitAlreadyPending")
    if data.legal_form not in LEGAL_FORMS or any(area not in AREAS for area in data.areas):
        raise NonprofitStateError("apiError.nonprofitInvalid")
    purpose = _clean(data.purpose, 4000)
    contribution = _clean(data.contribution, 4000)
    contact_name = _clean(data.contact_name, 200)
    contact_role = _clean(data.contact_role, 200)
    if not (purpose and contribution and contact_name and contact_role and data.confirms_no_profit and data.confirms_volunteer_led):
        raise NonprofitStateError("apiError.nonprofitIncomplete")
    row = NonprofitApplication(
        tenant_id=tenant.id,
        tenant_name=tenant.name,
        legal_form=data.legal_form,
        purpose=purpose,
        contribution=contribution,
        areas=sorted(set(data.areas), key=AREAS.index),
        website_url=_clean(data.website_url, 500),
        evidence=_clean(data.evidence, 2000),
        contact_name=contact_name,
        contact_role=contact_role,
        confirms_no_profit=True,
        confirms_volunteer_led=True,
        requested_by=actor.user_id,
    )
    db.add(row)
    db.flush()
    audit.log(
        db, action="nonprofit.requested", actor=actor, tenant_id=tenant.id, entity_type="nonprofit_application", entity_id=row.id, commit=False,
    )
    return row


def withdraw(db: Session, tenant: Tenant, *, actor: CurrentUser) -> None:
    _lock(db, tenant)
    row = pending_application(db, tenant.id)
    if row is None:
        raise NonprofitStateError("apiError.nonprofitNoPending")
    row.status = "withdrawn"
    row.decided_at = datetime.now(UTC)
    audit.log(
        db, action="nonprofit.withdrawn", actor=actor, tenant_id=tenant.id, entity_type="nonprofit_application", entity_id=row.id, commit=False,
    )


def approve(db: Session, tenant: Tenant, *, admin_id: int, admin_email: str, note: str | None, expected_name: str) -> bool:
    """Genehmigt den offenen Antrag: Zulassung und - falls nötig - Verifizierung in einer
    Transaktion (der Aufrufer committet einmal). Rückgabe: True, wenn die Organisation dabei neu
    verifiziert wurde. Bucht kein Abo."""
    _lock(db, tenant)
    if expected_name != tenant.name:
        raise NonprofitStateError("apiError.nonprofitNameChanged")
    row = pending_application(db, tenant.id)
    if row is None:
        raise NonprofitStateError("apiError.nonprofitNoPending")
    if is_approved(tenant):
        raise NonprofitStateError("apiError.nonprofitAlreadyApproved")
    now = datetime.now(UTC)
    cleaned_note = _clean(note, NOTE_MAX)
    row.status = "approved"
    row.decided_at = now
    row.decided_by_admin_id = admin_id
    row.decision_note = cleaned_note
    tenant.nonprofit_approved_at = now
    tenant.nonprofit_approved_by_admin_id = admin_id
    tenant.nonprofit_revoked_at = None
    tenant.nonprofit_revoked_note = None
    db.add(tenant)
    newly_verified = tenant.identity_verified_at is None
    if newly_verified:
        # Bestehende Verifizierungslogik (schliesst auch einen offenen Verifizierungsantrag ab und
        # prüft den Namen erneut); ein Fehler dort bricht die ganze Genehmigung ab.
        try:
            verification.approve(db, tenant, admin_id=admin_id, admin_email=admin_email, note=cleaned_note, expected_name=expected_name, commit=False)
        except verification.VerificationStateError as exc:
            raise NonprofitStateError(str(exc)) from exc
        # Ein Zeitpunkt für beide Status (eine Entscheidung)
        if tenant.identity_verified_at is not None:
            tenant.nonprofit_approved_at = row.decided_at = tenant.identity_verified_at
    audit.log(
        db, action="admin.nonprofit_approved", actor_email=admin_email, tenant_id=tenant.id, entity_type="nonprofit_application",
        entity_id=row.id, details={"name": tenant.name, "verified_with_approval": newly_verified}, commit=False,
    )
    return newly_verified


def reject(db: Session, tenant: Tenant, *, admin_id: int, admin_email: str, note: str | None) -> None:
    """Lehnt den offenen Antrag mit Begründung ab (sieht der Mandanten-Admin). Verifizierung und
    eine allfällige frühere Zulassung bleiben unverändert."""
    _lock(db, tenant)
    row = pending_application(db, tenant.id)
    if row is None:
        raise NonprofitStateError("apiError.nonprofitNoPending")
    reason = _clean(note, NOTE_MAX)
    if not reason:
        raise NonprofitStateError("apiError.nonprofitReasonRequired")
    row.status = "rejected"
    row.decided_at = datetime.now(UTC)
    row.decided_by_admin_id = admin_id
    row.decision_note = reason
    audit.log(
        db, action="admin.nonprofit_rejected", actor_email=admin_email, tenant_id=tenant.id, entity_type="nonprofit_application",
        entity_id=row.id, commit=False,
    )


def revoke(db: Session, tenant: Tenant, *, admin_email: str, note: str | None) -> None:
    """Entzieht die Zulassung. Verifizierung und Abo bleiben; ein laufendes Nonprofit-Abo wird
    nicht verlängert und erscheint im Adminportal zum Umbuchen."""
    _lock(db, tenant)
    if not is_approved(tenant):
        raise NonprofitStateError("apiError.nonprofitNotApproved")
    reason = _clean(note, NOTE_MAX)
    if not reason:
        raise NonprofitStateError("apiError.nonprofitReasonRequired")
    tenant.nonprofit_approved_at = None
    tenant.nonprofit_approved_by_admin_id = None
    tenant.nonprofit_revoked_at = datetime.now(UTC)
    tenant.nonprofit_revoked_note = reason
    db.add(tenant)
    audit.log(db, action="admin.nonprofit_revoked", actor_email=admin_email, tenant_id=tenant.id, entity_type="tenant", entity_id=tenant.id, commit=False)
