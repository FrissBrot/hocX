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

Nachträge (Nutzer-Entscheide 4.12.2026, Migration 0721):
- Entzug der Verifizierung entzieht die Zulassung in derselben Transaktion
  (``revoke_with_verification``, Grund ``verification_revoked``). Eine erneute Verifizierung stellt
  sie nicht wieder her - es braucht einen neuen Antrag.
- Nach Ende der bezahlten Periode ohne Umbuchung setzt der Job ``nonprofit_lifecycle`` die Features
  des Nonprofit-Plans auf «nur lesen» (nonprofit_lifecycle_service), bis ein anderes Abo gebucht ist.
- Die Zulassung gilt 24 Monate ab Genehmigung bzw. letzter Bestätigung (``nonprofit_expires_at``).
  30 Tage vorher werden Mandanten-Admins erinnert und bestätigen die Angaben (``confirm``, jederzeit
  auch als «Angaben aktualisieren» möglich); das verlängert sofort
  und geht zur Kenntnis ans Adminportal. Ein Ablauf ohne Bestätigung sperrt nichts: der
  Plattform-Admin verlängert (``extend``) oder entzieht.
- Nach Ablauf verlängert eine Bestätigung nicht mehr selbst (Nutzer-Entscheid 5.12.2026, Migration
  0722): sie wird zum Antrag auf Verlängerung (``renewal_requested``), den der Plattform-Admin unter
  /admin/nonprofit mit «Verlängern» (``extend``) oder «Entziehen» (``revoke``) erledigt.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.models import NonprofitApplication, NonprofitConfirmation, NonprofitDraft, Participant, Plan, Tenant
from app.services import identity_verification_service as verification
from app.services.audit_service import AuditService

audit = AuditService()

LEGAL_FORMS = ("association", "foundation", "cooperative", "group", "other")
# Bereiche des gesellschaftlichen Nutzens (Website «Wer mitmachen kann»)
AREAS = ("youth", "sport", "culture", "social", "health", "nature", "education", "neighbourhood", "humanitarian")
NOTE_MAX = 2000
# Bestätigung alle 2 Jahre, Erinnerung und Bestätigungsfenster 30 Tage vor Ablauf
VALIDITY_MONTHS = 24
CONFIRM_WINDOW_DAYS = 30
REVOKED_BY_ADMIN = "admin"
REVOKED_WITH_VERIFICATION = "verification_revoked"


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


def add_months(moment: datetime, months: int) -> datetime:
    """Gleicher Tag n Monate später (31. -> letzter Tag des Monats)."""
    import calendar

    month_index = moment.month - 1 + months
    year, month = moment.year + month_index // 12, month_index % 12 + 1
    day = min(moment.day, calendar.monthrange(year, month)[1])
    return moment.replace(year=year, month=month, day=day)


def _reset_validity(tenant: Tenant, start: datetime) -> None:
    """Neue Gültigkeit ab ``start``; Erinnerung und Ablaufmeldung gelten wieder für die neue Frist."""
    tenant.nonprofit_expires_at = add_months(start, VALIDITY_MONTHS)
    tenant.nonprofit_reminder_sent_at = None
    tenant.nonprofit_expiry_reported_at = None


def confirm_window_open(tenant: Tenant, now: datetime | None = None) -> bool:
    """Bestätigung fällig: ab 30 Tage vor Ablauf (auch nach Ablauf, solange nicht entzogen)."""
    if not is_approved(tenant) or tenant.nonprofit_expires_at is None:
        return False
    return (now or datetime.now(UTC)) >= tenant.nonprofit_expires_at - timedelta(days=CONFIRM_WINDOW_DAYS)


def is_expired(tenant: Tenant, now: datetime | None = None) -> bool:
    return is_approved(tenant) and tenant.nonprofit_expires_at is not None and tenant.nonprofit_expires_at <= (now or datetime.now(UTC))


def open_renewal_condition():
    """SQL-Bedingung: der Mandant hat einen offenen Antrag auf Verlängerung (Bestätigung nach Ablauf)."""
    return (
        select(NonprofitConfirmation.id)
        .where(
            NonprofitConfirmation.tenant_id == Tenant.id, NonprofitConfirmation.renewal_requested.is_(True),
            NonprofitConfirmation.acknowledged_at.is_(None),
        )
        .exists()
    )


def open_renewal(db: Session, tenant_id: int) -> NonprofitConfirmation | None:
    row = open_confirmation(db, tenant_id)
    return row if row is not None and row.renewal_requested else None


def _close_renewal(db: Session, tenant: Tenant, *, admin_id: int | None) -> NonprofitConfirmation | None:
    """Ein offener Verlängerungsantrag ist mit der Entscheidung des Plattform-Admins erledigt."""
    row = open_renewal(db, tenant.id)
    if row is not None:
        row.acknowledged_at = datetime.now(UTC)
        row.acknowledged_by_admin_id = admin_id
        db.add(row)
    return row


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
    delete_draft(db, tenant.id)
    db.flush()
    audit.log(
        db, action="nonprofit.requested", actor=actor, tenant_id=tenant.id, entity_type="nonprofit_application", entity_id=row.id, commit=False,
    )
    return row


@dataclass(frozen=True)
class DraftInput:
    """Entwurf (0920): dieselben Felder wie der Antrag, alle optional; die Bestätigungen gehören nicht dazu."""

    legal_form: str = ""
    purpose: str = ""
    contribution: str = ""
    areas: tuple[str, ...] = ()
    website_url: str = ""
    evidence: str = ""
    contact_name: str = ""
    contact_role: str = ""


def get_draft(db: Session, tenant_id: int) -> NonprofitDraft | None:
    return db.scalars(select(NonprofitDraft).where(NonprofitDraft.tenant_id == tenant_id)).first()


def draft_author_name(db: Session, draft: NonprofitDraft) -> str | None:
    if draft.updated_by is None:
        return None
    return db.scalar(select(Participant.display_name).where(Participant.id == draft.updated_by, Participant.tenant_id == draft.tenant_id))


def save_draft(db: Session, tenant: Tenant, *, actor: CurrentUser, data: DraftInput) -> NonprofitDraft:
    """Entwurf des Mandanten anlegen oder überschreiben (eine Zeile je Mandant, kein Pflichtfeld)."""
    if data.legal_form and data.legal_form not in LEGAL_FORMS or any(area not in AREAS for area in data.areas):
        raise NonprofitStateError("apiError.nonprofitInvalid")
    values = {
        "legal_form": data.legal_form,
        "purpose": data.purpose,
        "contribution": data.contribution,
        "areas": sorted(set(data.areas), key=AREAS.index),
        "website_url": data.website_url,
        "evidence": data.evidence,
        "contact_name": data.contact_name,
        "contact_role": data.contact_role,
        "updated_by": actor.user_id,
        "updated_at": datetime.now(UTC),
    }
    stmt = pg_insert(NonprofitDraft).values(tenant_id=tenant.id, **values)
    db.execute(stmt.on_conflict_do_update(index_elements=[NonprofitDraft.tenant_id], set_=values))
    db.flush()
    draft = get_draft(db, tenant.id)
    db.refresh(draft)
    return draft


def delete_draft(db: Session, tenant_id: int) -> bool:
    return db.execute(delete(NonprofitDraft).where(NonprofitDraft.tenant_id == tenant_id)).rowcount > 0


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
    tenant.nonprofit_revoked_reason = None
    tenant.nonprofit_reconfirmed_at = None
    tenant.nonprofit_lapsed_at = None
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
    _reset_validity(tenant, tenant.nonprofit_approved_at)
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


def revoke(db: Session, tenant: Tenant, *, admin_email: str, note: str | None, admin_id: int | None = None) -> None:
    """Entzieht die Zulassung. Verifizierung und Abo bleiben; ein laufendes Nonprofit-Abo wird
    nicht verlängert und erscheint im Adminportal zum Umbuchen."""
    _lock(db, tenant)
    if not is_approved(tenant):
        raise NonprofitStateError("apiError.nonprofitNotApproved")
    reason = _clean(note, NOTE_MAX)
    if not reason:
        raise NonprofitStateError("apiError.nonprofitReasonRequired")
    _clear_approval(tenant, reason=REVOKED_BY_ADMIN, note=reason)
    db.add(tenant)
    renewal = _close_renewal(db, tenant, admin_id=admin_id)
    audit.log(
        db, action="admin.nonprofit_revoked", actor_email=admin_email, tenant_id=tenant.id, entity_type="tenant", entity_id=tenant.id,
        details={"reason": REVOKED_BY_ADMIN, "renewal_request": renewal is not None}, commit=False,
    )


def _clear_approval(tenant: Tenant, *, reason: str, note: str | None) -> None:
    tenant.nonprofit_approved_at = None
    tenant.nonprofit_approved_by_admin_id = None
    tenant.nonprofit_revoked_at = datetime.now(UTC)
    tenant.nonprofit_revoked_note = note
    tenant.nonprofit_revoked_reason = reason
    tenant.nonprofit_expires_at = None
    tenant.nonprofit_reminder_sent_at = None
    tenant.nonprofit_expiry_reported_at = None


def revoke_with_verification(db: Session, tenant: Tenant, *, actor_email: str | None) -> bool:
    """Teil von identity_verification_service.revoke (gleiche Transaktion, Mandant ist bereits
    gesperrt): ohne Verifizierung keine Zulassung. Begründung «Verifizierung entzogen» als Grund
    ``verification_revoked`` (die Oberfläche übersetzt ihn). Eine spätere Verifizierung stellt
    die Zulassung nicht wieder her. Rückgabe: True, wenn eine Zulassung entzogen wurde."""
    if not is_approved(tenant):
        return False
    _clear_approval(tenant, reason=REVOKED_WITH_VERIFICATION, note=None)
    db.add(tenant)
    _close_renewal(db, tenant, admin_id=None)
    audit.log(
        db, action="admin.nonprofit_revoked", actor_email=actor_email, tenant_id=tenant.id, entity_type="tenant", entity_id=tenant.id,
        details={"reason": REVOKED_WITH_VERIFICATION}, commit=False,
    )
    return True


def extend(db: Session, tenant: Tenant, *, admin_email: str, note: str | None, admin_id: int | None = None) -> None:
    """Plattform-Admin verlängert die Zulassung um 24 Monate ab heute (nach Ablauf ohne Bestätigung,
    nach einem Verlängerungsantrag oder nach telefonischer Rückfrage). Ein offener
    Verlängerungsantrag ist damit erledigt; seine Angaben gelten als bestätigt."""
    _lock(db, tenant)
    if not is_approved(tenant):
        raise NonprofitStateError("apiError.nonprofitNotApproved")
    previous = tenant.nonprofit_expires_at
    _reset_validity(tenant, datetime.now(UTC))
    renewal = _close_renewal(db, tenant, admin_id=admin_id)
    if renewal is not None:
        tenant.nonprofit_reconfirmed_at = renewal.confirmed_at
    db.add(tenant)
    audit.log(
        db, action="admin.nonprofit_extended", actor_email=admin_email, tenant_id=tenant.id, entity_type="tenant", entity_id=tenant.id,
        details={
            "previous_expires_at": previous.isoformat() if previous else None,
            "expires_at": tenant.nonprofit_expires_at.isoformat() if tenant.nonprofit_expires_at else None,
            "note": _clean(note, NOTE_MAX),
            "renewal_request": renewal is not None,
        },
        commit=False,
    )


@dataclass(frozen=True)
class ConfirmationInput:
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


_COMPARED = ("legal_form", "purpose", "contribution", "areas", "website_url", "evidence", "contact_name", "contact_role")


def open_confirmation(db: Session, tenant_id: int) -> NonprofitConfirmation | None:
    """Noch nicht zur Kenntnis genommene Bestätigung (höchstens eine je Mandant: eine weitere
    Bestätigung aktualisiert sie, statt die Liste im Adminportal zu füllen)."""
    return db.scalar(
        select(NonprofitConfirmation)
        .where(NonprofitConfirmation.tenant_id == tenant_id, NonprofitConfirmation.acknowledged_at.is_(None))
        .order_by(NonprofitConfirmation.confirmed_at.desc(), NonprofitConfirmation.id.desc())
        .limit(1)
    )


def latest_details(db: Session, tenant_id: int, *, acknowledged_only: bool = False) -> NonprofitApplication | NonprofitConfirmation | None:
    """Letzter bestätigter Stand: jüngste Bestätigung, sonst der genehmigte Antrag."""
    query = select(NonprofitConfirmation).where(NonprofitConfirmation.tenant_id == tenant_id)
    if acknowledged_only:
        query = query.where(NonprofitConfirmation.acknowledged_at.is_not(None))
    confirmation = db.scalar(query.order_by(NonprofitConfirmation.confirmed_at.desc(), NonprofitConfirmation.id.desc()).limit(1))
    if confirmation is not None:
        return confirmation
    return db.scalar(
        select(NonprofitApplication)
        .where(NonprofitApplication.tenant_id == tenant_id, NonprofitApplication.status == "approved")
        .order_by(NonprofitApplication.decided_at.desc(), NonprofitApplication.id.desc())
        .limit(1)
    )


def confirmations(db: Session, tenant_id: int, *, limit: int = 10) -> list[NonprofitConfirmation]:
    return list(
        db.scalars(
            select(NonprofitConfirmation)
            .where(NonprofitConfirmation.tenant_id == tenant_id)
            .order_by(NonprofitConfirmation.confirmed_at.desc(), NonprofitConfirmation.id.desc())
            .limit(limit)
        )
    )


def confirm(db: Session, tenant: Tenant, *, actor: CurrentUser, data: ConfirmationInput) -> NonprofitConfirmation:
    """Mandanten-Admin bestätigt bzw. aktualisiert die Angaben. Fällig ab 30 Tage vor Ablauf
    (Erinnerung, Formular offen); früher geht es als «Angaben aktualisieren». Vor Ablauf verlängert
    das die Zulassung sofort um 24 Monate ab jetzt (Bestätigung zur Kenntnis an /admin/nonprofit).
    Nach Ablauf verlängert nichts automatisch: die Bestätigung wird zum Antrag auf Verlängerung,
    den der Plattform-Admin prüft (``extend`` bzw. ``revoke``)."""
    _lock(db, tenant)
    if not is_approved(tenant):
        raise NonprofitStateError("apiError.nonprofitNotApproved")
    if data.legal_form not in LEGAL_FORMS or any(area not in AREAS for area in data.areas):
        raise NonprofitStateError("apiError.nonprofitInvalid")
    values = {
        "legal_form": data.legal_form,
        "purpose": _clean(data.purpose, 4000),
        "contribution": _clean(data.contribution, 4000),
        "areas": sorted(set(data.areas), key=AREAS.index),
        "website_url": _clean(data.website_url, 500),
        "evidence": _clean(data.evidence, 2000),
        "contact_name": _clean(data.contact_name, 200),
        "contact_role": _clean(data.contact_role, 200),
    }
    if not (values["purpose"] and values["contribution"] and values["contact_name"] and values["contact_role"]
            and data.confirms_no_profit and data.confirms_volunteer_led):
        raise NonprofitStateError("apiError.nonprofitIncomplete")
    # Vergleich mit dem zuletzt vom Plattform-Admin gesehenen Stand (zur Kenntnis genommene
    # Bestätigung bzw. genehmigter Antrag), nicht mit einer noch offenen Bestätigung
    previous = latest_details(db, tenant.id, acknowledged_only=True)
    changed = previous is None or any(
        (list(getattr(previous, key) or []) if key == "areas" else getattr(previous, key)) != values[key] for key in _COMPARED
    )
    now = datetime.now(UTC)
    renewal = is_expired(tenant, now)
    row = open_confirmation(db, tenant.id)
    if row is None:
        row = NonprofitConfirmation(tenant_id=tenant.id, previous_expires_at=tenant.nonprofit_expires_at)
        db.add(row)
    elif renewal and not row.renewal_requested:
        # Eine ältere, noch offene Bestätigung wird zum Antrag für die jetzt abgelaufene Frist
        row.previous_expires_at = tenant.nonprofit_expires_at
    # Eine noch offene Bestätigung wird aktualisiert (eine Zeile je Mandant in «Zur Kenntnis»)
    row.tenant_name = tenant.name
    row.changed = changed
    row.confirmed_by = actor.user_id
    row.confirmed_at = now
    row.renewal_requested = renewal
    for key, value in values.items():
        setattr(row, key, value)
    if not renewal:
        tenant.nonprofit_reconfirmed_at = now
        _reset_validity(tenant, now)
        db.add(tenant)
    delete_draft(db, tenant.id)
    db.flush()
    audit.log(
        db, action="nonprofit.renewal_requested" if renewal else "nonprofit.confirmed", actor=actor, tenant_id=tenant.id,
        entity_type="nonprofit_confirmation", entity_id=row.id, details={"changed": changed}, commit=False,
    )
    return row


def acknowledge_confirmation(db: Session, row: NonprofitConfirmation, *, admin_id: int, admin_email: str) -> None:
    # Sperren und neu lesen: eine gleichzeitige Bestätigung nach Ablauf macht dieselbe offene Zeile
    # zum Verlängerungsantrag (Security-Review Integration 1.13, N4)
    tenant = db.get(Tenant, row.tenant_id)
    if tenant is not None:
        _lock(db, tenant)
    db.refresh(row)
    if row.acknowledged_at is not None:
        return
    # Ein Verlängerungsantrag braucht eine Entscheidung (Verlängern oder Entziehen), keine Kenntnisnahme
    if row.renewal_requested:
        raise NonprofitStateError("apiError.nonprofitRenewalNeedsDecision")
    row.acknowledged_at = datetime.now(UTC)
    row.acknowledged_by_admin_id = admin_id
    audit.log(
        db, action="admin.nonprofit_confirmation_acknowledged", actor_email=admin_email, tenant_id=row.tenant_id,
        entity_type="nonprofit_confirmation", entity_id=row.id, commit=False,
    )
