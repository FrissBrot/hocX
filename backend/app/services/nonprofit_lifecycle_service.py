"""hocX Nonprofit: täglicher Job ``nonprofit_lifecycle`` (Nutzer-Entscheide 4.12.2026, Migration 0721).

Drei Prüfungen, alle idempotent (Zeitstempel am Mandanten + Dedupe der Benachrichtigungen):

1. **Nur lesen nach Entzug.** Steht ein Mandant auf einem Nonprofit-Plan, ist aber nicht (mehr)
   berechtigt (Zulassung oder Verifizierung entzogen), und ist die bezahlte Periode vorbei
   (``paid_until``: Ende der letzten Forderung, frühestens der Entzugstag), setzt der Job die
   Features des Plans mit ``downgrade: read_only`` (nur nach einem Entzug, ``nonprofit_revoked_at``) auf ``tenant_feature.access = 'read_only'``.
   Daten bleiben vollständig, Dienste mit ``downgrade: blocked`` (Domains, Claude-Zugriff) bleiben
   unverändert - darüber entscheidet der Plattform-Admin. Erstmalig: ``nonprofit_lapsed_at`` setzen,
   Organisations-Admins (In-App + Mail) und Plattform-Owner (Mail, Adminportal-Glocke) informieren.
   Danach jeden Tag still erneut anwenden (eine Abo-Pflege des Betreibers stellt sonst «voll» her).
   Bucht der Betreiber ein anderes Abo oder ist die Berechtigung wieder da, wird ``nonprofit_lapsed_at``
   geleert; das Planwechsel-Verfahren (admin_tenant_service) setzt die Features neu.
2. **Erinnerung 30 Tage vor Ablauf** der Zulassung an die Organisations-Admins (In-App + Mail) mit
   Link zum Bestätigen-Formular (Abo & Nutzung › Nonprofit). Einmal je Frist.
3. **Ablauf ohne Bestätigung:** Meldung an die Plattform-Owner (Mail + Glocke), keine Sperre.

Mails an Plattform-Owner gehen über die Plattform-Mail (wie die Vorfall-Meldung), ersatzweise ntfy.
Sie werden erst nach dem Commit verschickt; ein Versandfehler landet im Fehlerprotokoll.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.error_log import record_system_error
from app.core.features_generated import FEATURES
from app.models import Plan, PlanFeature, Tenant, TenantCharge, TenantFeature
from app.services import nonprofit_service
from app.services.cashflow_service import today_local

_logger = logging.getLogger(__name__)

KIND_LAPSED = "platform.nonprofit_lapsed"
KIND_EXPIRING = "platform.nonprofit_expiring"
# Plattform-Owner haben keine gespeicherte Sprache; Betreibersprache wie die übrigen Owner-Meldungen
OWNER_LANGUAGE = "de"


def _revoked_on(tenant: Tenant) -> date:
    moment = tenant.nonprofit_revoked_at or tenant.identity_verification_revoked_at
    return moment.astimezone(UTC).date() if moment is not None else today_local()


def paid_until(db: Session, tenant: Tenant) -> date:
    """Erster Tag nach der bezahlten Periode: Ende der letzten Forderung (``period_end`` ist der
    erste Tag der nächsten Periode), frühestens der Tag des Entzugs. Nach dem Entzug entstehen für
    den Nonprofit-Plan keine Forderungen mehr (cashflow_service.sync_charges)."""
    last_end = db.scalar(select(func.max(TenantCharge.period_end)).where(TenantCharge.tenant_id == tenant.id))
    revoked = _revoked_on(tenant)
    return max(last_end, revoked) if last_end is not None else revoked


def _on_nonprofit_plan(db: Session, tenant: Tenant) -> bool:
    plan = db.get(Plan, tenant.plan_code) if tenant.plan_code else None
    return bool(plan is not None and plan.nonprofit_only)


def is_lapsed(db: Session, tenant: Tenant, *, today: date | None = None) -> bool:
    """Nonprofit-Plan ohne Berechtigung und bezahlte Periode vorbei."""
    if not _on_nonprofit_plan(db, tenant) or nonprofit_service.is_eligible(tenant):
        return False
    # Nur nach einem Entzug: ein Mandant, der nie zugelassen war (z. B. ein Bestandsplan wird erst
    # später als Nonprofit gekennzeichnet), wird nicht automatisch eingeschränkt - das meldet das
    # Adminportal zum Umbuchen.
    if tenant.nonprofit_revoked_at is None:
        return False
    return (today or today_local()) >= paid_until(db, tenant)


def apply_read_only(db: Session, tenant: Tenant) -> set[str]:
    """Features des aktuellen Plans (``downgrade: read_only``, aus dem Plan gebucht) auf «nur lesen».
    Einzeln gebuchte Zusatzmodule (source ``addon``) und ``blocked``-Dienste bleiben. Rückgabe:
    geänderte Feature-Codes."""
    plan_codes = set(db.scalars(select(PlanFeature.feature_code).where(PlanFeature.plan_code == tenant.plan_code)))
    changed: set[str] = set()
    for row in db.scalars(select(TenantFeature).where(TenantFeature.tenant_id == tenant.id)):
        definition = FEATURES.get(row.feature_code)
        if row.feature_code not in plan_codes or row.source != "plan" or row.access != "full":
            continue
        if definition is None or definition.downgrade != "read_only":
            continue
        row.access = "read_only"
        changed.add(row.feature_code)
    db.flush()
    return changed


def after_subscription_change(db: Session, tenant: Tenant) -> None:
    """Nach einer Abo-Pflege im Adminportal (admin_tenant_service, ohne Commit): bleibt der Mandant
    auf dem Nonprofit-Plan und ist weiterhin ohne Berechtigung, gilt «nur lesen» weiter; sonst
    (anderes Abo, Berechtigung zurück) ist der Zustand vorbei."""
    if tenant.nonprofit_lapsed_at is None:
        return
    # Einmal abgelaufen, bleibt die bezahlte Periode vorbei (ohne Berechtigung entstehen keine
    # Forderungen mehr) - entscheidend ist nur noch Plan und Berechtigung.
    if _on_nonprofit_plan(db, tenant) and not nonprofit_service.is_eligible(tenant):
        apply_read_only(db, tenant)
    else:
        tenant.nonprofit_lapsed_at = None
        db.add(tenant)


# ── Meldungen an die Plattform-Owner ─────────────────────────────────────────────────────────


@dataclass
class OwnerNotice:
    lapsed: list[str] = field(default_factory=list)  # Mandantennamen
    expired: list[str] = field(default_factory=list)

    def __bool__(self) -> bool:
        return bool(self.lapsed or self.expired)



def _owner_condition():
    from app.core import platform_authz

    return platform_authz.owner_condition()

def _send_owner_notice(db: Session, notice: OwnerNotice) -> None:
    """Mail an alle aktiven Owner (Plattform-Mail), ohne Mail ersatzweise ntfy. Wirft nie."""
    from app.models import PlatformAdmin, PlatformNotificationSettings
    from app.notifications import delivery_status, email_transport
    from app.notifications.render import render_nonprofit_owner

    try:
        owners = [
            owner for owner in db.scalars(
                select(PlatformAdmin).where(PlatformAdmin.is_active.is_(True), _owner_condition()).order_by(PlatformAdmin.id)
            )
            if (owner.email or "").strip()
        ]
        settings_row = db.get(PlatformNotificationSettings, 1)
        admin_url = (settings_row.admin_url or "").rstrip("/") if settings_row is not None else ""
        url = f"{admin_url}/admin/nonprofit" if admin_url else None
        config = email_transport.load_config(db)
        if config is not None and owners:
            sent = 0
            for owner in owners:
                rendered = render_nonprofit_owner(
                    lang=OWNER_LANGUAGE, lapsed=notice.lapsed, expired=notice.expired, url=url,
                    recipient_name=owner.display_name or owner.email,
                )
                try:
                    email_transport.send(config, email_transport.OutgoingEmail(
                        to=owner.email.strip(), subject=rendered.subject, text=rendered.text, html=rendered.html,
                    ))
                    sent += 1
                except email_transport.EmailError as exc:
                    _logger.warning("Nonprofit-Meldung an Owner per Mail fehlgeschlagen: %s", exc)
                    delivery_status.record_failure(db, exc, kind="nonprofit_owner")
            if sent:
                delivery_status.record_success(db)
            return
        if settings_row is not None and settings_row.ntfy_enabled:
            from app.documents.strings import text
            from app.services import ntfy_client
            from app.services.notification_settings_service import NotificationSettingsService
            from app.services.system_alert_service import _instance_label

            names = ", ".join([*notice.lapsed, *notice.expired])
            NotificationSettingsService().send(db, ntfy_client.NtfyMessage(
                title=f"[{_instance_label()}] {text(OWNER_LANGUAGE, 'email.nonprofitOwner.title')}",
                message=text(OWNER_LANGUAGE, "email.nonprofitOwner.ntfy", lapsed=len(notice.lapsed), expired=len(notice.expired), names=names),
                priority=3,
                tags=["seedling"],
                click="/admin/nonprofit",
            ))
            return
        _logger.warning("Nonprofit-Meldung an Owner: weder Mail noch ntfy eingerichtet, nur Glocke im Adminportal")
    except Exception as exc:  # noqa: BLE001 - der Job-Zustand ist gespeichert; Meldung bestmöglich
        db.rollback()
        record_system_error(db, exc=exc)


# ── Job ──────────────────────────────────────────────────────────────────────────────────────


def run_job(db: Session, *, now: datetime | None = None, notify_owners: bool = True) -> dict[str, int]:
    """Ein Lauf (täglich). Committet; Mails an Owner danach. Rückgabe: Zähler für /admin/jobs."""
    from app.notifications import publish
    from app.notifications.platform import settings_managers_by_tenant

    now = now or datetime.now(UTC)
    today = now.date() if now.tzinfo is None else now.astimezone(UTC).date()
    result = {"lapsed": 0, "reapplied": 0, "cleared": 0, "reminded": 0, "expired": 0}
    notice = OwnerNotice()
    managers: dict[int, list[int]] | None = None

    def tenant_managers(tenant_id: int) -> list[int]:
        nonlocal managers
        if managers is None:
            managers = settings_managers_by_tenant(db)
        return managers.get(tenant_id, [])

    # 1. Nur lesen nach Entzug und Periodenende (Kandidaten: Nonprofit-Plan ohne Berechtigung oder schon gemeldet)
    nonprofit_plans = select(Plan.code).where(Plan.nonprofit_only.is_(True))
    candidates = db.scalars(
        select(Tenant)
        .where((Tenant.plan_code.in_(nonprofit_plans) & ~nonprofit_service.eligible_condition()) | Tenant.nonprofit_lapsed_at.is_not(None))
        # Zur Löschung vorgemerkt (0810): gesperrt, keine Änderungen und keine Mails mehr
        .where(Tenant.deletion_due_at.is_(None))
        .order_by(Tenant.id)
    ).all()
    for tenant in candidates:
        nonprofit_service.lock_tenant(db, tenant)
        if not is_lapsed(db, tenant, today=today):
            if tenant.nonprofit_lapsed_at is not None:
                tenant.nonprofit_lapsed_at = None
                result["cleared"] += 1
            continue
        apply_read_only(db, tenant)
        if tenant.nonprofit_lapsed_at is not None:
            result["reapplied"] += 1
            continue
        tenant.nonprofit_lapsed_at = now
        result["lapsed"] += 1
        notice.lapsed.append(tenant.name)
        publish(
            db, kind=KIND_LAPSED, tenant_id=tenant.id, recipient_ids=tenant_managers(tenant.id),
            payload={"since": now.isoformat()}, dedupe=now.isoformat(timespec="seconds"),
        )
        from app.services.audit_service import AuditService

        AuditService().log(
            db, action="nonprofit.lapsed_read_only", actor_email=None, tenant_id=tenant.id, entity_type="tenant", entity_id=tenant.id,
            details={"plan_code": tenant.plan_code}, commit=False,
        )

    # 2. Erinnerung 30 Tage vor Ablauf (einmal je Frist)
    window_end = now + timedelta(days=nonprofit_service.CONFIRM_WINDOW_DAYS)
    for tenant in db.scalars(
        select(Tenant)
        .where(
            Tenant.nonprofit_approved_at.is_not(None), Tenant.nonprofit_expires_at.is_not(None),
            Tenant.nonprofit_expires_at > now, Tenant.nonprofit_expires_at <= window_end, Tenant.nonprofit_reminder_sent_at.is_(None),
            Tenant.deletion_due_at.is_(None),
        )
        .order_by(Tenant.id)
    ).all():
        # Sperren und neu prüfen: eine gleichzeitige Bestätigung/Verlängerung setzt die Frist neu
        nonprofit_service.lock_tenant(db, tenant)
        if not (
            nonprofit_service.is_approved(tenant) and tenant.nonprofit_expires_at is not None and tenant.nonprofit_reminder_sent_at is None
            and now < tenant.nonprofit_expires_at <= window_end
        ):
            continue
        tenant.nonprofit_reminder_sent_at = now
        result["reminded"] += 1
        publish(
            db, kind=KIND_EXPIRING, tenant_id=tenant.id, recipient_ids=tenant_managers(tenant.id),
            payload={"expires_at": tenant.nonprofit_expires_at.isoformat()}, dedupe=tenant.nonprofit_expires_at.isoformat(),
        )

    # 3. Ablauf ohne Bestätigung: nur melden, nichts sperren
    for tenant in db.scalars(
        select(Tenant)
        .where(
            Tenant.nonprofit_approved_at.is_not(None), Tenant.nonprofit_expires_at.is_not(None),
            Tenant.nonprofit_expires_at <= now, Tenant.nonprofit_expiry_reported_at.is_(None),
            Tenant.deletion_due_at.is_(None),
        )
        .order_by(Tenant.id)
    ).all():
        nonprofit_service.lock_tenant(db, tenant)
        if not (nonprofit_service.is_expired(tenant, now) and tenant.nonprofit_expiry_reported_at is None):
            continue
        tenant.nonprofit_expiry_reported_at = now
        result["expired"] += 1
        notice.expired.append(tenant.name)

    db.commit()
    if notice:
        from app.services.admin_overview_service import invalidate_nav_counts

        invalidate_nav_counts()
        if notify_owners:
            _send_owner_notice(db, notice)
    return result


# ── Benachrichtigungen an Organisations-Admins (Versand-Loop, dispatch.ITEM_LOADERS) ─────────


def items_for(db: Session, notifications: list, recipient_id: int, *, base_url: str | None = None, **_) -> dict[int, dict]:
    """Aktueller Stand je Benachrichtigung; überholt (kein Versand), wenn sich der Zustand erledigt
    hat (Erinnerung: inzwischen bestätigt/verlängert/entzogen; Nur-Lesen: neues Abo gebucht)."""
    del recipient_id
    items: dict[int, dict] = {}
    for notification in notifications:
        tenant = db.get(Tenant, notification.tenant_id)
        if tenant is None:
            continue
        payload = notification.payload or {}
        if notification.kind == KIND_EXPIRING:
            if not nonprofit_service.is_approved(tenant) or tenant.nonprofit_expires_at is None:
                continue
            if tenant.nonprofit_expires_at.isoformat() != payload.get("expires_at"):
                continue
            item = {"kind": notification.kind, "expires_at": tenant.nonprofit_expires_at.isoformat()}
        elif notification.kind == KIND_LAPSED:
            if tenant.nonprofit_lapsed_at is None:
                continue
            item = {"kind": notification.kind}
        else:
            continue
        item["url"] = f"{base_url}/tenant-settings/abo?tab=nonprofit" if base_url else None
        items[notification.id] = item
    return items
