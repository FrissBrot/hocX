"""Sammelaktionen im Plattform-Adminportal (hocX 1.10, Plan Admin-Panel §6.1).

- Mandanten: Plan ändern (Vorschau mit Preis, Downgrade-Folgen und Limits), Mitteilung per E-Mail
  an die Vereins-Admins (Vorschau mit Empfängerzahl und Mustertext, Obergrenze).
- Forderungen: als bezahlt bzw. erlassen markieren.

Je Mandant bzw. Forderung alles oder nichts: ein Fehler bei einem Eintrag wird zurückgerollt und
steht in der Ergebnisliste, die übrigen laufen weiter. Auditiert wird je Eintrag (in der Route).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.error_log import record_system_error
from app.core.features_generated import FEATURES
from app.models import Plan, PlanFeature, Tenant, TenantCharge, TenantFeature, TenantStoragePackage, StoragePackage
from app.notifications import platform as platform_notices
from app.notifications.render import render
from app.schemas.admin import AdminTenantSubscriptionUpdate
from app.schemas.admin_actions import (
    BulkAnnouncementPreview,
    BulkAnnouncementPreviewItem,
    BulkResultItem,
    BulkSubscriptionPreview,
    BulkSubscriptionPreviewItem,
)
from app.schemas.cashflow import TenantChargeUpdate
from app.services import cashflow_service, user_limit_service
from app.services.storage_service import StorageService

_logger = logging.getLogger(__name__)

# Höchstzahl Empfänger je Mitteilung (über alle gewählten Mandanten)
MAX_ANNOUNCEMENT_RECIPIENTS = 1000


@dataclass
class ResolvedTenant:
    public_id: uuid.UUID
    tenant: Tenant | None


def resolve_tenants(db: Session, public_ids: list[uuid.UUID]) -> list[ResolvedTenant]:
    """Mandanten in der Reihenfolge der Anfrage, doppelte IDs nur einmal (Plattform-Admin: ohne Mandantenbindung)."""
    unique = list(dict.fromkeys(public_ids))
    found = {tenant.public_id: tenant for tenant in db.scalars(select(Tenant).where(Tenant.public_id.in_(unique)))}
    return [ResolvedTenant(public_id, found.get(public_id)) for public_id in unique]


# ── Plan ändern ──────────────────────────────────────────────────────────────────────────────


def subscription_preview(db: Session, tenants: list[ResolvedTenant], plan: Plan) -> BulkSubscriptionPreview:
    plan_features = set(db.scalars(select(PlanFeature.feature_code).where(PlanFeature.plan_code == plan.code)))
    storage_totals = StorageService().total_bytes_by_tenant(db)
    items: list[BulkSubscriptionPreviewItem] = []
    for resolved in tenants:
        tenant = resolved.tenant
        if tenant is None:
            items.append(BulkSubscriptionPreviewItem(id=resolved.public_id, found=False))
            continue
        current = db.get(Plan, tenant.plan_code) if tenant.plan_code else None
        read_only: list[str] = []
        removed: list[str] = []
        for row in db.scalars(select(TenantFeature).where(TenantFeature.tenant_id == tenant.id, TenantFeature.source == "plan")):
            if row.feature_code in plan_features:
                continue
            definition = FEATURES.get(row.feature_code)
            if definition is not None and definition.downgrade == "read_only":
                if row.access != "read_only":
                    read_only.append(row.feature_code)
            else:
                removed.append(row.feature_code)
        user_limit = tenant.user_limit_override if tenant.user_limit_override is not None else plan.included_user_limit
        user_count = user_limit_service.login_account_count(db, tenant.id)
        packages = sum(
            int(package_bytes) * int(quantity)
            for package_bytes, quantity in db.execute(
                select(StoragePackage.bytes, TenantStoragePackage.quantity)
                .join(StoragePackage, StoragePackage.code == TenantStoragePackage.package_code)
                .where(TenantStoragePackage.tenant_id == tenant.id)
            )
        )
        quota = None if plan.included_storage_bytes is None and not packages else (plan.included_storage_bytes or 0) + packages
        used = int(storage_totals.get(tenant.id, 0))
        price = plan.price_yearly_rp if tenant.billing_cycle == "yearly" else plan.price_monthly_rp
        items.append(BulkSubscriptionPreviewItem(
            id=resolved.public_id, name=tenant.name, current_plan_code=tenant.plan_code, current_plan_name=current.name if current else None,
            unchanged=tenant.plan_code == plan.code, billing_cycle=tenant.billing_cycle, new_price_rp=price,
            discount_percent=float(tenant.discount_percent or 0), read_only_features=sorted(read_only), removed_features=sorted(removed),
            user_count=user_count, new_user_limit=user_limit, exceeds_user_limit=user_limit is not None and user_count > user_limit,
            storage_used_bytes=used, new_storage_quota_bytes=quota, exceeds_storage=quota is not None and used > quota,
        ))
    return BulkSubscriptionPreview(plan_code=plan.code, plan_name=plan.name, items=items)


def apply_subscription(db: Session, resolved: ResolvedTenant, plan_code: str, *, admin_id: int) -> BulkResultItem:
    """Nur der Plan wechselt; Zyklus, Rabatt, Limits, Notiz und Vertragsdaten des Mandanten bleiben.
    Gleicher Weg wie der Einzelwechsel (AdminTenantService.update_tenant_subscription)."""
    from app.services.admin_tenant_service import AdminTenantService

    tenant = resolved.tenant
    if tenant is None:
        return BulkResultItem(id=resolved.public_id, outcome="not_found")
    if tenant.plan_code == plan_code:
        return BulkResultItem(id=resolved.public_id, name=tenant.name, outcome="unchanged")
    payload = AdminTenantSubscriptionUpdate(
        plan_code=plan_code, billing_cycle=tenant.billing_cycle, user_limit_override=tenant.user_limit_override,
        discount_percent=tenant.discount_percent, billing_note=tenant.billing_note,
        billing_start_date=tenant.billing_start_date, contract_ends_on=tenant.contract_ends_on,
    )
    name = tenant.name
    try:
        AdminTenantService().update_tenant_subscription(db, tenant.id, payload, admin_id=admin_id)
    except ValueError as exc:
        db.rollback()
        return BulkResultItem(id=resolved.public_id, name=name, outcome="error", detail=str(exc)[:200])
    except SQLAlchemyError as exc:
        db.rollback()
        _logger.exception("Sammelaktion: Planwechsel für Mandant %s fehlgeschlagen", tenant.id)
        record_system_error(db, exc=exc, tenant_id=tenant.id, actor_admin_id=admin_id)
        return BulkResultItem(id=resolved.public_id, name=name, outcome="error")
    return BulkResultItem(id=resolved.public_id, name=name, outcome="ok")


# ── Mitteilung an die Vereins-Admins ─────────────────────────────────────────────────────────


def announcement_preview(db: Session, tenants: list[ResolvedTenant], subject: str, message: str) -> BulkAnnouncementPreview:
    managers = platform_notices.managers_for(db, [resolved.tenant.id for resolved in tenants if resolved.tenant is not None])
    items = [
        BulkAnnouncementPreviewItem(
            id=resolved.public_id, name=resolved.tenant.name if resolved.tenant else None, found=resolved.tenant is not None,
            recipients=len(managers.get(resolved.tenant.id, [])) if resolved.tenant else 0,
        )
        for resolved in tenants
    ]
    # Mustertext in der Sprache des Portals (Deutsch), mit Platzhalter-Namen statt echter Empfänger
    sample = render(
        lang="de", group="platform.announcement", items=[{"subject": subject, "message": message}],
        recipient_name="…", tenant_name=next((item.name for item in items if item.name), "…"), base_url=None, can_login=False,
    )
    return BulkAnnouncementPreview(
        items=items, total_recipients=sum(item.recipients for item in items), max_recipients=MAX_ANNOUNCEMENT_RECIPIENTS,
        sample_subject=sample.subject, sample_text=sample.text,
    )


def apply_announcement(
    db: Session, resolved: ResolvedTenant, recipient_ids: list[int], *, subject: str, message: str, announcement_id: str, admin_id: int,
) -> tuple[BulkResultItem, int]:
    tenant = resolved.tenant
    if tenant is None:
        return BulkResultItem(id=resolved.public_id, outcome="not_found"), 0
    if not recipient_ids:
        return BulkResultItem(id=resolved.public_id, name=tenant.name, outcome="unchanged", detail="no_recipients"), 0
    try:
        created = platform_notices.publish_announcement(
            db, tenant_id=tenant.id, recipient_ids=recipient_ids, subject=subject, message=message, announcement_id=announcement_id,
        )
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        _logger.exception("Sammelaktion: Mitteilung an Mandant %s fehlgeschlagen", tenant.id)
        record_system_error(db, exc=exc, tenant_id=tenant.id, actor_admin_id=admin_id)
        return BulkResultItem(id=resolved.public_id, name=tenant.name, outcome="error"), 0
    return BulkResultItem(id=resolved.public_id, name=tenant.name, outcome="ok"), created


# ── Forderungen ──────────────────────────────────────────────────────────────────────────────


def apply_charge_status(db: Session, charge_id: uuid.UUID, status: str, paid_on: date | None, *, admin_id: int) -> tuple[BulkResultItem, TenantCharge | None]:
    charge = db.get(TenantCharge, charge_id)
    if charge is None:
        return BulkResultItem(id=charge_id, outcome="not_found"), None
    if charge.status == status:
        return BulkResultItem(id=charge_id, name=charge.tenant_name, outcome="unchanged"), charge
    name = charge.tenant_name
    try:
        cashflow_service.update_charge(db, charge_id, TenantChargeUpdate(status=status, paid_on=paid_on))
    except SQLAlchemyError as exc:
        db.rollback()
        _logger.exception("Sammelaktion: Forderung %s nicht geändert", charge_id)
        record_system_error(db, exc=exc, actor_admin_id=admin_id)
        return BulkResultItem(id=charge_id, name=name, outcome="error"), None
    return BulkResultItem(id=charge_id, name=name, outcome="ok"), charge
