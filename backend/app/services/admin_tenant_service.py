from __future__ import annotations

import logging
import re
import shutil
import unicodedata
import uuid
from datetime import date, timedelta
from pathlib import Path

from fastapi import UploadFile
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.trash_scope import include_trashed
from app.core.config import settings
from app.core.storage import ABGABEBOX, MAIN, StorageError, delete_prefix, get_object_store
from app.core.features_generated import FEATURES, MODULES, F
from app.core.error_log import record_system_error
from app.models import (
    AppUser,
    DocumentAsset,
    Feature,
    Participant,
    Plan,
    PlanFeature,
    Protocol,
    StoragePackage,
    StoredFile,
    SubmissionAssignment,
    SubmissionUpload,
    SubmissionUploadFile,
    Template,
    Tenant,
    TenantFeature,
    TenantStoragePackage,
)
from app.schemas.admin import (
    AdminFeatureRead,
    AdminFeatureUpdate,
    AdminPlanRead,
    AdminPlanWrite,
    AdminStoragePackageRead,
    AdminStoragePackageWrite,
    AdminTenantCreate,
    AdminTenantPage,
    AdminTenantRead,
    AdminTenantStatusCounts,
    AdminTenantStoragePackageItem,
    AdminTenantStoragePackageRead,
    AdminTenantSubscriptionUpdate,
)
from app.schemas.public_catalog import PublicCustomerCountRead, PublicCustomerLogo, PublicCustomerRead, PublicFeatureRead, PublicPlanComparisonRead, PublicPlanFeature, PublicPlanRead
from app.schemas.user import TenantUpdate
from app.services.file_service import _safe_storage_path
from app.services import nonprofit_service, plan_pricing, website_customer_logo_service
from app.services import cashflow_service, identity_verification_service, photo_album_service, submission_link_service, traefik_config_service, user_limit_service
from app.services.storage_service import StorageService
from app.services.tenant_service import apply_tenant_profile_image
from app.core.sql_like import LIKE_ESCAPE, contains_pattern
from app.core.swiss_date import swiss_today

_logger = logging.getLogger(__name__)

# Öffentliche Anzahl Organisationen (Website): erst ab dieser Zahl, abgerundet auf die Stufe
PUBLIC_COUNT_MINIMUM = 20


def round_public_count(total: int) -> int | None:
    """20-99 auf Zehner, 100-999 auf Fünfziger, darüber auf Hunderter abrunden; darunter None."""
    if total < PUBLIC_COUNT_MINIMUM:
        return None
    step = 10 if total < 100 else 50 if total < 1000 else 100
    return total // step * step


_logger = logging.getLogger(__name__)

def build_admin_tenant_profile_image_url(tenant_public_id: uuid.UUID, profile_image_path: str | None) -> str | None:
    if not profile_image_path:
        return None
    return f"/api/admin/tenants/{tenant_public_id}/profile-image"


# «Vertrag endet»: Vertragsende in weniger als so vielen Tagen (Admin-Redesign §2 B, wie die Detailseite).
CONTRACT_ENDING_DAYS = 30
# Warnschwelle «Speicher fast voll» der Mandantenliste (wie STORAGE_WARNING_RATIO im Frontend).
STORAGE_FULL_RATIO = 0.85


def count_storage_full(quotas: list[tuple[int, int | None]], storage_totals: dict[int, int], ratio: float = STORAGE_FULL_RATIO) -> int:
    """Anzahl Mandanten mit Kontingent, deren Belegung die Schwelle erreicht. Ohne Kontingent (None
    oder 0) gibt es kein «voll»."""
    return sum(1 for tenant_id, quota in quotas if quota and storage_totals.get(tenant_id, 0) / quota >= ratio)

# Features, deren Buchung bestimmt, ob Traefik Mandanten-Domains bedient
# (traefik_config_service.FEATURE_BY_PURPOSE)
_DOMAIN_FEATURES = frozenset(traefik_config_service.FEATURE_BY_PURPOSE.values())


class AdminTenantService:
    """Cross-tenant tenant management for the platform-admin panel - unscoped by design."""

    def __init__(self) -> None:
        self.storage_service = StorageService()

    def _read_model(
        self,
        db: Session,
        tenant: Tenant,
        *,
        storage_used_bytes: int | None = None,
        enabled_features: list[str] | None = None,
        read_only_features: list[str] | None = None,
        addon_features: list[str] | None = None,
        plans_by_code: dict[str, Plan] | None = None,
        assigned_storage_packages: list[AdminTenantStoragePackageRead] | None = None,
    ) -> AdminTenantRead:
        participant_count = int(
            db.scalar(select(func.count(Participant.id)).where(Participant.tenant_id == tenant.id)) or 0
        )
        # Benutzer im Sinn des Abos: aktive Konten mit Login (user_limit_service)
        user_count = user_limit_service.login_account_count(db, tenant.id)
        # Single-tenant callers (get_tenant, create/update/clone/import) don't have a
        # prefetched totals dict - fall back to one query for just this tenant.
        if storage_used_bytes is None:
            storage_used_bytes = self.storage_service.total_bytes_by_tenant(db).get(tenant.id, 0)
        if enabled_features is None or read_only_features is None or addon_features is None:
            rows = db.execute(select(TenantFeature.feature_code, TenantFeature.access, TenantFeature.source).where(TenantFeature.tenant_id == tenant.id)).all()
            enabled_features = sorted(row.feature_code for row in rows if row.access == "full")
            read_only_features = sorted(row.feature_code for row in rows if row.access == "read_only")
            addon_features = sorted(row.feature_code for row in rows if row.access == "full" and row.source == "addon")
        if assigned_storage_packages is None:
            assigned_storage_packages = self._assigned_storage_packages(db, tenant.id)
        plan: Plan | None = None
        if tenant.plan_code is not None:
            plan = plans_by_code.get(tenant.plan_code) if plans_by_code is not None else db.get(Plan, tenant.plan_code)
        effective_user_limit = tenant.user_limit_override if tenant.user_limit_override is not None else (
            plan.included_user_limit if plan is not None else None
        )
        package_storage_bytes = sum(p.total_bytes for p in assigned_storage_packages)
        return AdminTenantRead(
            id=tenant.public_id,
            name=tenant.name,
            profile_image_path=tenant.profile_image_path,
            profile_image_url=build_admin_tenant_profile_image_url(tenant.public_id, tenant.profile_image_path),
            participant_count=participant_count,
            user_count=user_count,
            created_at=tenant.created_at,
            storage_used_bytes=storage_used_bytes,
            storage_quota_bytes=tenant.storage_quota_bytes,
            enabled_features=enabled_features,
            read_only_features=read_only_features,
            addon_features=addon_features,
            plan_code=tenant.plan_code,
            plan_name=plan.name if plan is not None else None,
            billing_cycle=tenant.billing_cycle,
            user_limit_override=tenant.user_limit_override,
            effective_user_limit=effective_user_limit,
            plan_storage_bytes=plan.included_storage_bytes if plan is not None else None,
            package_storage_bytes=package_storage_bytes,
            effective_storage_quota_bytes=tenant.storage_quota_bytes,
            assigned_storage_packages=assigned_storage_packages,
            discount_percent=tenant.discount_percent,
            billing_note=tenant.billing_note,
            billing_start_date=tenant.billing_start_date,
            contract_ends_on=tenant.contract_ends_on,
            show_on_website=tenant.show_on_website,
            identity_verified_at=tenant.identity_verified_at,
            nonprofit_approved_at=tenant.nonprofit_approved_at,
            nonprofit_eligible=nonprofit_service.is_eligible(tenant),
            plan_nonprofit_only=bool(plan is not None and plan.nonprofit_only),
            deletion_scheduled_at=tenant.deletion_scheduled_at,
            deletion_due_at=tenant.deletion_due_at,
        )

    def _assigned_storage_packages(self, db: Session, tenant_id: int) -> list[AdminTenantStoragePackageRead]:
        rows = db.execute(
            select(TenantStoragePackage.package_code, TenantStoragePackage.quantity, StoragePackage.name, StoragePackage.bytes)
            .join(StoragePackage, StoragePackage.code == TenantStoragePackage.package_code)
            .where(TenantStoragePackage.tenant_id == tenant_id)
            .order_by(StoragePackage.bytes.asc(), StoragePackage.code.asc())
        ).all()
        return [
            AdminTenantStoragePackageRead(package_code=code, name=name, bytes=pkg_bytes, quantity=quantity, total_bytes=pkg_bytes * quantity)
            for code, quantity, name, pkg_bytes in rows
        ]

    def list_tenants(
        self,
        db: Session,
        *,
        limit: int | None = None,
        offset: int = 0,
        q: str | None = None,
        plan_code: str | None = None,
        needs_rebooking: bool = False,
        sort: str = "name",
        descending: bool = False,
        status: str | None = None,
        storage_min_ratio: float | None = None,
        today: date | None = None,
    ) -> AdminTenantPage:
        query = db.query(Tenant)
        # Applied before the offset/limit slice (audit A1, 2026-08-16) - the frontend used
        # to filter only the already-fetched current page, so a match on a later page was
        # invisible while browsing an earlier one.
        if q and q.strip():
            query = query.filter(Tenant.name.ilike(contains_pattern(q.strip()), escape=LIKE_ESCAPE))
        # Plan-Filter der Mandantenliste (Chips "Alle / <Plan>") - ebenfalls vor der Paginierung.
        if plan_code:
            query = query.filter(Tenant.plan_code == plan_code)
        # Übersicht "Umbuchen" im Preiskatalog: Mandanten auf einem nicht (mehr) buchbaren Plan
        # oder mit einem nicht buchbaren Speicherpaket, z.B. nach einem Katalog-Import mit
        # Überschreiben (catalog_config_service).
        if needs_rebooking:
            non_bookable_plan = select(Plan.code).where(Plan.is_bookable.is_(False))
            non_bookable_package_tenants = (
                select(TenantStoragePackage.tenant_id)
                .join(StoragePackage, StoragePackage.code == TenantStoragePackage.package_code)
                .where(StoragePackage.is_bookable.is_(False))
            )
            # hocX Nonprofit: Nonprofit-Plan ohne (weiterhin gültige) Berechtigung - läuft bis
            # Periodenende, wird nicht verlängert (nonprofit_service, cashflow_service).
            query = query.filter(
                or_(
                    Tenant.plan_code.in_(non_bookable_plan), Tenant.id.in_(non_bookable_package_tenants),
                    nonprofit_service.needs_rebooking_condition(),
                )
            )
        # Abgeleiteter Status (Admin-Redesign §2 B) - es gibt kein Statusfeld, nur diese Regeln.
        today = today or swiss_today()
        query = self._filter_status(query, status, today)
        storage_totals = self.storage_service.total_bytes_by_tenant(db)
        status_counts = self._status_counts(db, storage_totals, today)
        if sort in ("storage", "users") or storage_min_ratio is not None:
            # Speicher und Benutzerzahl sind keine Spalten: über alle gefilterten Mandanten in Python
            # sortieren/filtern und erst danach paginieren (Mandantenzahl im Bereich Hunderter).
            candidates = query.order_by(Tenant.name.asc()).all()
            if storage_min_ratio is not None:
                candidates = [
                    tenant for tenant in candidates
                    if tenant.storage_quota_bytes and storage_totals.get(tenant.id, 0) / tenant.storage_quota_bytes >= storage_min_ratio
                ]
            if sort == "storage":
                candidates.sort(key=lambda tenant: storage_totals.get(tenant.id, 0), reverse=descending)
            elif sort == "users":
                user_counts = self._login_account_counts(db)
                candidates.sort(key=lambda tenant: user_counts.get(tenant.id, 0), reverse=descending)
            elif descending:
                candidates.reverse()
            total = len(candidates)
            tenants = candidates[offset:offset + limit] if limit is not None else candidates[offset:]
        else:
            column = {"created": Tenant.created_at, "plan": Tenant.plan_code}.get(sort, func.lower(Tenant.name))
            ordering = column.desc().nulls_last() if descending else column.asc().nulls_last()
            query = query.order_by(ordering, Tenant.name.asc(), Tenant.id.asc())
            total = query.count()
            query = query.offset(offset)
            if limit is not None:
                query = query.limit(limit)
            tenants = query.all()
        # One query for every tenant's storage total / booked features / plan / storage
        # packages instead of N+1 - list_tenants can return up to 500 rows (see the route's
        # `le=500` cap).
        features_by_tenant: dict[int, list[str]] = {}
        read_only_by_tenant: dict[int, list[str]] = {}
        addons_by_tenant: dict[int, list[str]] = {}
        for tenant_id, feature_code, access, source in db.execute(select(TenantFeature.tenant_id, TenantFeature.feature_code, TenantFeature.access, TenantFeature.source)).all():
            (features_by_tenant if access == "full" else read_only_by_tenant).setdefault(tenant_id, []).append(feature_code)
            if access == "full" and source == "addon":
                addons_by_tenant.setdefault(tenant_id, []).append(feature_code)
        plans_by_code = {plan.code: plan for plan in db.query(Plan).all()}
        packages_by_tenant: dict[int, list[AdminTenantStoragePackageRead]] = {}
        package_rows = db.execute(
            select(
                TenantStoragePackage.tenant_id,
                TenantStoragePackage.package_code,
                TenantStoragePackage.quantity,
                StoragePackage.name,
                StoragePackage.bytes,
            )
            .join(StoragePackage, StoragePackage.code == TenantStoragePackage.package_code)
            .order_by(StoragePackage.bytes.asc(), StoragePackage.code.asc())
        ).all()
        for tenant_id, package_code, quantity, name, pkg_bytes in package_rows:
            packages_by_tenant.setdefault(tenant_id, []).append(
                AdminTenantStoragePackageRead(package_code=package_code, name=name, bytes=pkg_bytes, quantity=quantity, total_bytes=pkg_bytes * quantity)
            )
        return AdminTenantPage(
            status_counts=status_counts,
            items=[
                self._read_model(
                    db,
                    tenant,
                    storage_used_bytes=storage_totals.get(tenant.id, 0),
                    enabled_features=sorted(features_by_tenant.get(tenant.id, [])),
                    read_only_features=sorted(read_only_by_tenant.get(tenant.id, [])),
                    addon_features=sorted(addons_by_tenant.get(tenant.id, [])),
                    plans_by_code=plans_by_code,
                    assigned_storage_packages=packages_by_tenant.get(tenant.id, []),
                )
                for tenant in tenants
            ],
            total=total,
        )

    def _login_account_counts(self, db: Session) -> dict[int, int]:
        """Wie user_limit_service.login_account_count, aber für alle Mandanten in einer Abfrage."""
        from app.services.todo_fine_service import today as today_local

        rows = db.execute(
            select(AppUser.tenant_id, func.count(AppUser.id))
            .where(
                AppUser.login_enabled.is_(True), AppUser.is_active.is_(True),
                or_(AppUser.left_at.is_(None), AppUser.left_at >= today_local()),
            )
            .group_by(AppUser.tenant_id)
        ).all()
        return {tenant_id: int(count) for tenant_id, count in rows}

    @staticmethod
    def _filter_status(query, status: str | None, today: date):
        if status == "read_only":
            return query.filter(Tenant.id.in_(select(TenantFeature.tenant_id).where(TenantFeature.access == "read_only")))
        if status == "contract_ending":
            return query.filter(Tenant.contract_ends_on.is_not(None), Tenant.contract_ends_on < today + timedelta(days=CONTRACT_ENDING_DAYS))
        if status == "unverified":
            return query.filter(Tenant.identity_verified_at.is_(None))
        return query

    def _status_counts(self, db: Session, storage_totals: dict[int, int], today: date) -> AdminTenantStatusCounts:
        """Zähler der Status-Chips über alle Mandanten (nicht über die gefilterte Liste), mit denselben
        Regeln wie der Filter. Drei Zählabfragen plus die ohnehin geladenen Speichersummen."""
        def count(status: str | None) -> int:
            return int(self._filter_status(db.query(func.count(Tenant.id)), status, today).scalar() or 0)

        quotas = db.query(Tenant.id, Tenant.storage_quota_bytes).filter(Tenant.storage_quota_bytes.is_not(None)).all()
        return AdminTenantStatusCounts(
            all=count(None),
            read_only=count("read_only"),
            contract_ending=count("contract_ending"),
            unverified=count("unverified"),
            storage_full=count_storage_full(quotas, storage_totals),
        )

    def list_features(self, db: Session) -> list[AdminFeatureRead]:
        features = db.query(Feature).order_by(Feature.code.asc()).all()
        # Ein Aggregat für alle Features statt einer Zählabfrage je Zeile.
        tenant_counts = dict(
            db.query(TenantFeature.feature_code, func.count(func.distinct(TenantFeature.tenant_id))).group_by(TenantFeature.feature_code).all()
        )
        return [
            AdminFeatureRead(
                code=f.code, name=f.name, description=f.description, standalone_price_monthly_rp=f.standalone_price_monthly_rp,
                tenant_count=int(tenant_counts.get(f.code, 0)),
            )
            for f in features
        ]

    def update_feature(self, db: Session, code: str, payload: AdminFeatureUpdate) -> AdminFeatureRead | None:
        feature = db.get(Feature, code)
        if feature is None:
            return None
        feature.name = payload.name
        feature.description = payload.description
        feature.standalone_price_monthly_rp = payload.standalone_price_monthly_rp
        db.add(feature)
        db.commit()
        return AdminFeatureRead(
            code=feature.code,
            name=feature.name,
            description=feature.description,
            standalone_price_monthly_rp=feature.standalone_price_monthly_rp,
            tenant_count=int(
                db.scalar(select(func.count(func.distinct(TenantFeature.tenant_id))).where(TenantFeature.feature_code == feature.code)) or 0
            ),
        )

    def _plan_read_model(self, db: Session, plan: Plan, *, tenant_count: int | None = None) -> AdminPlanRead:
        feature_codes = sorted(
            db.scalars(select(PlanFeature.feature_code).where(PlanFeature.plan_code == plan.code))
        )
        if tenant_count is None:
            tenant_count = int(db.scalar(select(func.count(Tenant.id)).where(Tenant.plan_code == plan.code)) or 0)
        return AdminPlanRead(
            code=plan.code,
            name=plan.name,
            price_monthly_rp=plan.price_monthly_rp,
            price_yearly_rp=plan.price_yearly_rp,
            included_user_limit=plan.included_user_limit,
            included_storage_bytes=plan.included_storage_bytes,
            included_assistant_credits=plan.included_assistant_credits,
            assistant_cost_cap_rp=plan.assistant_cost_cap_rp,
            sort_order=plan.sort_order,
            feature_codes=feature_codes,
            description=plan.description,
            is_bookable=plan.is_bookable,
            is_featured=plan.is_featured,
            load_priority=plan.load_priority,
            nonprofit_only=plan.nonprofit_only,
            tenant_count=tenant_count,
        )

    def list_plans(self, db: Session) -> list[AdminPlanRead]:
        # Guenstigster Plan zuerst (im Admin links), Plaene ohne Preis (individuell) zuletzt.
        plans = (
            db.query(Plan)
            .order_by(
                Plan.price_monthly_rp.asc().nulls_last(), Plan.price_yearly_rp.asc().nulls_last(), Plan.code.asc()
            )
            .all()
        )
        tenant_counts = dict(
            db.execute(select(Tenant.plan_code, func.count(Tenant.id)).where(Tenant.plan_code.is_not(None)).group_by(Tenant.plan_code)).all()
        )
        return [self._plan_read_model(db, plan, tenant_count=int(tenant_counts.get(plan.code, 0))) for plan in plans]

    def set_tenant_website_listing(self, db: Session, tenant_id: int, show_on_website: bool) -> AdminTenantRead | None:
        tenant = db.get(Tenant, tenant_id)
        if tenant is None:
            return None
        tenant.show_on_website = show_on_website
        db.commit()
        # Website zeigt die Änderung sofort (zwischengespeicherte Kundenliste dieses Prozesses)
        website_customer_logo_service.invalidate_listing()
        return self.get_tenant(db, tenant_id)

    def public_customer_count(self, db: Session) -> PublicCustomerCountRead:
        """Gerundete Anzahl Organisationen für die Website - ohne Namen, also ohne Zustimmung
        zulässig. Abgerundet (nie mehr versprechen als wahr ist), erst ab PUBLIC_COUNT_MINIMUM,
        damit kleine Zahlen keine Rückschlüsse erlauben."""
        # Nur laufende Verträge: ein abgelaufenes Vertragsende zählt nicht mehr (Offboarding, 0146)
        today = swiss_today()
        total = int(
            db.scalar(select(func.count(Tenant.id)).where(or_(Tenant.contract_ends_on.is_(None), Tenant.contract_ends_on >= today))) or 0
        )
        return PublicCustomerCountRead(organizations_at_least=round_public_count(total))

    def list_public_customers(self, db: Session) -> list[PublicCustomerRead]:
        """Für die Website freigegebene Mandanten, alphabetisch, mit Logo, falls eines lesbar ist."""
        customers: list[PublicCustomerRead] = []
        storage_ok = True
        for tenant in website_customer_logo_service.listed_tenants(db):
            rendered = None
            if storage_ok:
                try:
                    rendered = website_customer_logo_service.rendered_logo(tenant)
                except StorageError as exc:
                    # Speicher nicht erreichbar/falsch konfiguriert: die Website zeigt dann nur Namen
                    # (kein Timeout je Mandant), der Fehler landet trotzdem im Fehlerprotokoll.
                    _logger.warning("Website-Logos: Speicher nicht erreichbar", exc_info=True)
                    record_system_error(db, exc=exc)
                    storage_ok = False
            logo = None
            if rendered is not None:
                key, image = rendered
                logo = PublicCustomerLogo(url=website_customer_logo_service.logo_url(key), width=image.width, height=image.height)
            customers.append(PublicCustomerRead(name=tenant.name, logo=logo))
        return customers

    def list_public_plans(self, db: Session) -> list[PublicPlanRead]:
        """Buchbare Plaene fuer die oeffentliche Website, gleiche Reihenfolge wie im Adminportal
        (guenstigster zuerst). Feature-Namen kommen aus dem Katalog, damit Umbenennungen im
        Adminportal ebenfalls direkt sichtbar sind."""
        plans = (
            db.query(Plan)
            .filter(Plan.is_bookable.is_(True))
            .order_by(
                Plan.price_yearly_rp.asc().nulls_last(), Plan.price_monthly_rp.asc().nulls_last(), Plan.code.asc()
            )
            .all()
        )
        features_by_plan: dict[str, list[PublicPlanFeature]] = {}
        rows = db.execute(
            select(PlanFeature.plan_code, Feature.code, Feature.name)
            .join(Feature, Feature.code == PlanFeature.feature_code)
            .order_by(Feature.name.asc())
        ).all()
        for plan_code, feature_code, feature_name in rows:
            features_by_plan.setdefault(plan_code, []).append(PublicPlanFeature(code=feature_code, name=feature_name))
        return [
            PublicPlanRead(
                code=plan.code,
                name=plan.name,
                description=plan.description,
                price_monthly_rp=plan.price_monthly_rp,
                price_yearly_rp=plan.price_yearly_rp,
                included_user_limit=plan.included_user_limit,
                included_storage_bytes=plan.included_storage_bytes,
                is_featured=plan.is_featured,
                nonprofit_only=plan.nonprofit_only,
                features=features_by_plan.get(plan.code, []),
            )
            for plan in plans
        ]

    def public_plan_comparison(self, db: Session) -> PublicPlanComparisonRead:
        """Vergleichstabelle der Website: buchbare Abos (wie die Preiskarten) und alle Features,
        die in einem davon stecken oder einzeln zubuchbar sind - nach Produktmodul, dann Name.
        Features, die weder enthalten noch zubuchbar sind, kann man nicht kaufen und fehlen."""
        plans = self.list_public_plans(db)
        in_plans = {feature.code for plan in plans for feature in plan.features}
        module_order = {module: index for index, module in enumerate(MODULES)}
        features = [
            PublicFeatureRead(
                code=feature.code,
                name=feature.name,
                description=feature.description,
                module=FEATURES[F(feature.code)].module if feature.code in FEATURES else "other",
                standalone_price_monthly_rp=feature.standalone_price_monthly_rp,
            )
            for feature in db.query(Feature).all()
            if feature.code in in_plans or feature.standalone_price_monthly_rp is not None
        ]
        features.sort(key=lambda item: (module_order.get(item.module, len(module_order)), item.name.lower()))
        storage_packages = db.scalar(select(StoragePackage.code).where(StoragePackage.is_bookable.is_(True)).limit(1)) is not None
        return PublicPlanComparisonRead(plans=plans, features=features, storage_packages_available=storage_packages)

    @staticmethod
    def _generate_code(db: Session, model: type, name: str) -> str:
        """Katalog-Code (PK) aus dem Namen ableiten - im Adminportal wird kein Code mehr
        eingegeben. Bei Kollision wird _2, _3, ... angehaengt."""
        base = re.sub(r"[^a-z0-9]+", "_", unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()).strip("_")
        base = base or "item"
        code, suffix = base, 2
        while db.get(model, code) is not None:
            code, suffix = f"{base}_{suffix}", suffix + 1
        return code

    def delete_plan(self, db: Session, code: str) -> bool:
        # Sperre verhindert eine neue FK-Zuweisung zwischen Prüfung und Löschen.
        plan = db.scalar(select(Plan).where(Plan.code == code).with_for_update())
        if plan is None:
            return False
        if db.scalar(select(Tenant.id).where(Tenant.plan_code == code).limit(1)) is not None:
            raise ValueError("Plan is still assigned to an organization")
        db.delete(plan)
        db.commit()
        return True

    def delete_storage_package(self, db: Session, code: str) -> bool:
        package = db.scalar(select(StoragePackage).where(StoragePackage.code == code).with_for_update())
        if package is None:
            return False
        if db.scalar(select(TenantStoragePackage.tenant_id).where(TenantStoragePackage.package_code == code).limit(1)) is not None:
            raise ValueError("Storage package is still assigned to an organization")
        db.delete(package)
        db.commit()
        return True

    def create_plan(self, db: Session, payload: AdminPlanWrite, *, admin_id: int | None = None) -> AdminPlanRead:
        """Legt einen neuen Plan an. Ein vorgegebener Code darf noch nicht existieren (ValueError),
        sonst wuerde "Plan anlegen" still einen bestehenden Plan ueberschreiben."""
        if payload.code:
            if db.get(Plan, payload.code) is not None:
                raise ValueError(f"Plan-Code '{payload.code}' ist bereits vergeben")
            return self.upsert_plan(db, payload.code, payload, admin_id=admin_id)
        return self.upsert_plan(db, self._generate_code(db, Plan, payload.name), payload, admin_id=admin_id)

    def upsert_plan(self, db: Session, code: str, payload: AdminPlanWrite, *, admin_id: int | None = None) -> AdminPlanRead:
        # Plan zuerst sperren: eine gleichzeitige Zuweisung dieses Plans (update_tenant_subscription
        # sperrt ihn FOR SHARE) wartet, bis die neuen Plan-Features stehen, bzw. ist hier schon
        # sichtbar und wird unten nachgeführt. Reihenfolge überall Plan -> Mandant.
        # Wird der Plan empfohlen, auch den bisher empfohlenen Plan mitsperren - alle in Code-Reihenfolge
        # wie _lock_plans_shared, sonst gegenseitiges Warten mit einem gleichzeitigen Planwechsel.
        unknown = set(payload.feature_codes) - set(db.scalars(select(Feature.code).where(Feature.code.in_(payload.feature_codes))).all())
        if unknown:
            raise ValueError(f"Unbekanntes Feature: {', '.join(sorted(unknown))}")
        locked = Plan.code == code if not payload.is_featured else or_(Plan.code == code, Plan.is_featured.is_(True))
        db.execute(select(Plan.code).where(locked).order_by(Plan.code).with_for_update()).all()
        plan = db.scalar(select(Plan).where(Plan.code == code).execution_options(populate_existing=True))
        if plan is None:
            plan = Plan(code=code)
        if payload.is_featured:
            # Markierung umhängen: der alte und der neue empfohlene Plan dürfen innerhalb dieser
            # Transaktion kurz gleichzeitig markiert sein, geprüft wird beim Commit.
            db.execute(text("SET CONSTRAINTS ex_plan_single_featured DEFERRED"))
        plan.name = payload.name
        plan.price_monthly_rp, plan.price_yearly_rp = plan_pricing.complete(payload.price_monthly_rp, payload.price_yearly_rp)
        plan.included_user_limit = payload.included_user_limit
        plan.included_storage_bytes = payload.included_storage_bytes
        plan.included_assistant_credits = payload.included_assistant_credits
        plan.assistant_cost_cap_rp = payload.assistant_cost_cap_rp
        plan.sort_order = payload.sort_order
        plan.description = (payload.description or "").strip() or None
        plan.is_bookable = payload.is_bookable
        plan.is_featured = payload.is_featured
        plan.load_priority = payload.load_priority
        plan.nonprofit_only = payload.nonprofit_only
        db.add(plan)
        db.flush()
        if plan.is_featured:
            db.execute(update(Plan).where(Plan.code != code, Plan.is_featured.is_(True)).values(is_featured=False))

        wanted = set(payload.feature_codes)
        current = {
            row.feature_code: row for row in db.query(PlanFeature).filter(PlanFeature.plan_code == code).all()
        }
        for feature_code, row in current.items():
            if feature_code not in wanted:
                db.delete(row)
        for feature_code in wanted - current.keys():
            db.add(PlanFeature(plan_code=code, feature_code=feature_code))
        db.flush()

        # Bestehende Mandanten auf diesem Plan nachführen (Audit 08, 2026-11): früher wirkte eine
        # Änderung am Plan nur bei einer neuen Zuweisung - wer «custom_domain» aus dem Plan nahm,
        # liess allen Mandanten Domain und Modul. Gleiche Regeln wie beim Planwechsel (nur lesen
        # bzw. wegfallen), einzeln gebuchte Zusatzmodule bleiben unangetastet.
        changed: set[str] = set()
        # Feste Reihenfolge: apply_effective_storage_quota sperrt je Mandant (kein Deadlock mit dem Katalog-Import)
        for tenant_id in db.scalars(select(Tenant.id).where(Tenant.plan_code == code).order_by(Tenant.id)).all():
            tenant = self._lock_tenant_row(db, tenant_id)
            if tenant is None or tenant.plan_code != code:
                continue  # inzwischen gelöscht oder auf einen anderen Plan gewechselt
            changed |= self._apply_plan_features(db, tenant_id, code, admin_id=admin_id)
            self.apply_effective_storage_quota(db, tenant_id)
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            if "ex_plan_single_featured" in str(exc.orig):
                raise ValueError("Ein anderer Plan wurde gleichzeitig als empfohlen markiert. Bitte neu laden.") from exc
            raise
        if _DOMAIN_FEATURES & changed:
            traefik_config_service.regenerate(db)
        return self._plan_read_model(db, plan)

    def update_tenant_subscription(
        self, db: Session, tenant_id: int, payload: AdminTenantSubscriptionUpdate, *, admin_id: int | None
    ) -> AdminTenantRead | None:
        tenant = db.get(Tenant, tenant_id)
        if tenant is None:
            return None
        # Same validation as create_tenant - without it, an unknown/typo'd plan_code relied
        # entirely on the plan_code FK constraint to reject the commit below, surfacing as an
        # unhandled 500 instead of a clean 4xx (hardening fix, audit 2026-09-24).
        if payload.plan_code is not None and db.get(Plan, payload.plan_code) is None:
            raise ValueError(f"Plan '{payload.plan_code}' existiert nicht")
        # Bisherigen und neuen Plan FOR SHARE sperren, bevor der Mandant gesperrt wird (Reihenfolge
        # Plan -> Mandant wie upsert_plan): ändert ein Admin gleichzeitig die Features eines dieser
        # Pläne, läuft das eine nach dem anderen, und der Mandant bekommt den neuen Feature-Stand.
        self._lock_plans_shared(db, {tenant.plan_code, payload.plan_code})
        # hocX Nonprofit: Wechsel auf einen Nonprofit-Plan nur mit Zulassung und Verifizierung -
        # gilt für jeden Weg hierher (Einzelwechsel, Sammelaktion, «Neuer Mandant»). Mandant vorher
        # sperren und neu lesen (gleiche Sperre wie Entscheid/Entzug), sonst könnte ein gleichzeitiger
        # Entzug zwischen Prüfung und Schreiben durchrutschen.
        nonprofit_service.lock_tenant(db, tenant)
        nonprofit_service.ensure_plan_allowed(db, tenant, payload.plan_code)
        tenant.plan_code = payload.plan_code
        tenant.billing_cycle = payload.billing_cycle
        tenant.user_limit_override = payload.user_limit_override
        tenant.discount_percent = payload.discount_percent
        tenant.billing_note = (payload.billing_note or "").strip() or None
        tenant.contract_ends_on = payload.contract_ends_on
        if payload.billing_start_date != tenant.billing_start_date:
            tenant.billing_start_date = payload.billing_start_date
            # Offene Forderungen ab dem neuen Abo-Start neu erzeugen lassen (Cashflow).
            cashflow_service.reset_open_charges(db, tenant)
        db.add(tenant)
        db.flush()

        # Planwechsel (docs/FEATURE_ENTITLEMENT_ARCHITECTURE.md, Abschnitt Up-/Downgrade):
        # Features des neuen Plans werden voll gebucht. Features, die aus dem bisherigen Plan
        # kamen und im neuen fehlen, wechseln je permissions/features.json in «nur lesen» (Daten
        # bleiben lesbar) oder fallen weg (Domains). Einzeln gebuchte Zusatzmodule und
        # Bestandsschutz (source 'addon') bleiben unangetastet.
        changed: set[str] = set()
        if payload.plan_code is not None:
            changed = self._apply_plan_features(db, tenant_id, payload.plan_code, admin_id=admin_id)
        # hocX Nonprofit: «nur lesen» nach Entzug gilt weiter, solange der Mandant ohne Berechtigung
        # auf dem Nonprofit-Plan bleibt; ein anderes Abo beendet den Zustand (nonprofit_lifecycle_service).
        from app.services import nonprofit_lifecycle_service

        nonprofit_lifecycle_service.after_subscription_change(db, tenant)
        db.commit()
        if _DOMAIN_FEATURES & changed:
            traefik_config_service.regenerate(db)
        self.recompute_effective_storage_quota(db, tenant_id)
        return self._read_model(db, tenant)

    @staticmethod
    def _lock_plans_shared(db: Session, codes: set[str | None]) -> None:
        wanted = sorted(code for code in codes if code)
        if wanted:
            db.execute(select(Plan.code).where(Plan.code.in_(wanted)).order_by(Plan.code).with_for_update(read=True)).all()

    @staticmethod
    def _lock_tenant_row(db: Session, tenant_id: int) -> Tenant | None:
        """Mandantenzeile sperren und neu lesen (FOR NO KEY UPDATE, dieselbe Sperre wie
        nonprofit_service.lock_tenant und apply_effective_storage_quota)."""
        return db.scalar(
            select(Tenant).where(Tenant.id == tenant_id).with_for_update(key_share=True).execution_options(populate_existing=True)
        )

    def _apply_plan_features(self, db: Session, tenant_id: int, plan_code: str, *, admin_id: int | None) -> set[str]:
        """Feature-Stand eines Mandanten an seinen Plan angleichen; Rückgabe: geänderte Codes.
        Sperrt den Mandanten (Features setzen, Planwechsel und Planänderung warten aufeinander)."""
        self._lock_tenant_row(db, tenant_id)
        plan_codes = set(db.scalars(select(PlanFeature.feature_code).where(PlanFeature.plan_code == plan_code)))
        rows = {row.feature_code: row for row in db.scalars(select(TenantFeature).where(TenantFeature.tenant_id == tenant_id))}
        changed: set[str] = set()
        for code in plan_codes:
            row = rows.get(code)
            if row is None:
                db.add(TenantFeature(tenant_id=tenant_id, feature_code=code, enabled_by_admin_id=admin_id, access="full", source="plan"))
                changed.add(code)
            elif row.access != "full" or row.source != "plan":
                row.access, row.source = "full", "plan"
                changed.add(code)
        for code, row in rows.items():
            if code in plan_codes or row.source != "plan":
                continue
            definition = FEATURES.get(code)
            if definition is not None and definition.downgrade == "read_only":
                if row.access != "read_only":
                    row.access = "read_only"
                    changed.add(code)
            else:
                db.delete(row)
                changed.add(code)
        db.flush()
        return changed

    def recompute_effective_storage_quota(self, db: Session, tenant_id: int) -> None:
        """effective = plan.included_storage_bytes + sum(package.bytes * quantity) - called
        after a plan change or a storage-package assignment change (0087_storage_packages).
        There is no manual override any more (0136_drop_manual_storage_quota).

        If the plan has no storage limit (included_storage_bytes is NULL, e.g. the 'legacy'
        plan) and no packages are assigned, the quota is left at NULL (unlimited) rather than
        0 - upload_pipeline.py's _enforce_tenant_storage_quota treats NULL as "no limit" and 0
        as "no uploads allowed at all", and naively defaulting a NULL plan limit to 0 would
        silently lock out every tenant on a plan without a storage cap."""
        if self.apply_effective_storage_quota(db, tenant_id):
            db.commit()

    def apply_effective_storage_quota(self, db: Session, tenant_id: int) -> bool:
        """Wie recompute_effective_storage_quota, aber ohne Commit - für Aufrufer, die mehrere
        Mandanten in einer Transaktion nachführen (Katalog-Import). True, wenn etwas gesetzt wurde."""
        # Lesen, Rechnen und Schreiben als Einheit je Mandant: ohne Zeilensperre schreibt eine
        # gleichzeitige Neuberechnung mit älterem Lesestand (Pakete bzw. Plan vor der Änderung
        # eines zweiten Admins) zuletzt, und das Kontingent passt dauerhaft nicht mehr zu Plan und
        # Paketen. Die Sperre hält bis zum Commit des Aufrufers; wer wartet, liest danach frisch
        # (populate_existing, Plan-Speicher als Spalte statt aus der Identity-Map). Vorher flushen,
        # damit populate_existing keine offenen Änderungen am Mandanten verwirft.
        db.flush()
        tenant = db.scalar(
            select(Tenant).where(Tenant.id == tenant_id).with_for_update(key_share=True).execution_options(populate_existing=True)
        )
        if tenant is None:
            return False
        plan_bytes = (
            db.scalar(select(Plan.included_storage_bytes).where(Plan.code == tenant.plan_code)) if tenant.plan_code is not None else None
        )
        package_bytes = int(
            db.scalar(
                select(func.coalesce(func.sum(StoragePackage.bytes * TenantStoragePackage.quantity), 0))
                .select_from(TenantStoragePackage)
                .join(StoragePackage, StoragePackage.code == TenantStoragePackage.package_code)
                .where(TenantStoragePackage.tenant_id == tenant_id)
            )
            or 0
        )
        tenant.storage_quota_bytes = None if plan_bytes is None and package_bytes == 0 else (plan_bytes or 0) + package_bytes
        db.add(tenant)
        return True

    def list_storage_packages(self, db: Session) -> list[AdminStoragePackageRead]:
        packages = db.query(StoragePackage).order_by(StoragePackage.bytes.asc(), StoragePackage.code.asc()).all()
        tenant_counts = dict(
            db.execute(
                select(TenantStoragePackage.package_code, func.count(TenantStoragePackage.tenant_id)).group_by(
                    TenantStoragePackage.package_code
                )
            ).all()
        )
        return [
            self._storage_package_read_model(db, package, tenant_count=int(tenant_counts.get(package.code, 0)))
            for package in packages
        ]

    def _storage_package_read_model(
        self, db: Session, package: StoragePackage, *, tenant_count: int | None = None
    ) -> AdminStoragePackageRead:
        if tenant_count is None:
            tenant_count = int(
                db.scalar(
                    select(func.count(TenantStoragePackage.tenant_id)).where(TenantStoragePackage.package_code == package.code)
                )
                or 0
            )
        return AdminStoragePackageRead(
            code=package.code,
            name=package.name,
            bytes=package.bytes,
            price_monthly_rp=package.price_monthly_rp,
            price_yearly_rp=package.price_yearly_rp,
            sort_order=package.sort_order,
            is_bookable=package.is_bookable,
            tenant_count=tenant_count,
        )

    def create_storage_package(self, db: Session, payload: AdminStoragePackageWrite) -> AdminStoragePackageRead:
        return self.upsert_storage_package(db, self._generate_code(db, StoragePackage, payload.name), payload)

    def upsert_storage_package(self, db: Session, code: str, payload: AdminStoragePackageWrite) -> AdminStoragePackageRead:
        package = db.get(StoragePackage, code)
        if package is None:
            package = StoragePackage(code=code)
        package.name = payload.name
        package.bytes = payload.bytes
        package.price_monthly_rp, package.price_yearly_rp = plan_pricing.complete(payload.price_monthly_rp, payload.price_yearly_rp)
        package.sort_order = payload.sort_order
        package.is_bookable = payload.is_bookable
        db.add(package)
        db.commit()
        return self._storage_package_read_model(db, package)

    def update_tenant_storage_packages(
        self, db: Session, tenant_id: int, items: list[AdminTenantStoragePackageItem], *, admin_id: int
    ) -> AdminTenantRead | None:
        tenant = db.get(Tenant, tenant_id)
        if tenant is None:
            return None
        wanted = {item.package_code: item.quantity for item in items}
        current = {
            row.package_code: row
            for row in db.query(TenantStoragePackage).filter(TenantStoragePackage.tenant_id == tenant_id).all()
        }
        for package_code, row in current.items():
            if package_code not in wanted:
                db.delete(row)
            elif row.quantity != wanted[package_code]:
                row.quantity = wanted[package_code]
                db.add(row)
        for package_code in wanted.keys() - current.keys():
            db.add(
                TenantStoragePackage(
                    tenant_id=tenant_id, package_code=package_code, quantity=wanted[package_code], added_by_admin_id=admin_id
                )
            )
        db.commit()
        self.recompute_effective_storage_quota(db, tenant_id)
        return self._read_model(db, tenant)

    def update_tenant_features(
        self, db: Session, tenant_id: int, enabled_codes: list[str], *, admin_id: int, read_only_codes: list[str] | None = None
    ) -> AdminTenantRead | None:
        # Mandant sperren und neu lesen: ein gleichzeitiger Planwechsel (update_tenant_subscription)
        # schreibt dieselben tenant_feature-Zeilen und wartet bzw. wird abgewartet.
        tenant = self._lock_tenant_row(db, tenant_id)
        if tenant is None:
            return None
        wanted = set(enabled_codes)
        read_only = set(read_only_codes or ()) - wanted
        blocked = sorted(code for code in read_only if (definition := FEATURES.get(code)) is None or definition.downgrade != "read_only")
        if blocked:
            raise ValueError(f"Kein Nur-Lesen-Zustand für: {', '.join(blocked)}")
        plan_codes = set(db.scalars(select(PlanFeature.feature_code).where(PlanFeature.plan_code == tenant.plan_code))) if tenant.plan_code else set()
        current = {
            row.feature_code: row
            for row in db.query(TenantFeature).filter(TenantFeature.tenant_id == tenant_id).all()
        }
        before = {code for code, row in current.items() if row.access == "full"}
        for code, row in current.items():
            if code in wanted:
                row.access = "full"
            elif code in read_only:
                row.access = "read_only"
            else:
                db.delete(row)
        for code in (wanted | read_only) - current.keys():
            db.add(TenantFeature(
                tenant_id=tenant_id, feature_code=code, enabled_by_admin_id=admin_id,
                access="full" if code in wanted else "read_only", source="plan" if code in plan_codes else "addon",
            ))
        db.commit()
        if _DOMAIN_FEATURES & (before ^ wanted):
            # security-audit FEAT-01: regenerate() only runs at startup and after domain
            # create/verify/delete - without this call, revoking the feature here would leave
            # an already-active domain routed until one of those unrelated events happens to
            # trigger a regenerate. Ebenso beim Wieder-Zubuchen: eine noch aktive Domain soll
            # sofort wieder bedient werden, nicht erst beim nächsten Start.
            traefik_config_service.regenerate(db)
        return self._read_model(db, tenant)

    def get_tenant(self, db: Session, tenant_id: int) -> AdminTenantRead | None:
        tenant = db.get(Tenant, tenant_id)
        if tenant is None:
            return None
        return self._read_model(db, tenant)

    def create_tenant(self, db: Session, payload: AdminTenantCreate, *, admin_id: int | None = None) -> AdminTenantRead:
        """Legt einen Mandanten an. Ungueltiger Plan -> ValueError (die Route macht daraus eine
        lesbare 4xx-Meldung statt des generischen DB-Fehlers)."""
        if payload.plan_code is not None and db.get(Plan, payload.plan_code) is None:
            raise ValueError(f"Plan '{payload.plan_code}' existiert nicht")
        # Ein neuer Mandant ist nie als Nonprofit zugelassen: vor dem Anlegen prüfen, sonst bliebe
        # bei einem Nonprofit-Plan ein Mandant ohne Plan zurück.
        nonprofit_service.ensure_plan_allowed(db, None, payload.plan_code)
        # Neue Vereine starten mit dem Einrichtungs-Assistenten (Einrichtung 1.11); die Spalte
        # steht sonst auf «card» (Bestand, Kopien, Testdaten).
        tenant = Tenant(name=payload.name, profile_image_path=None, setup_mode="wizard")
        db.add(tenant)
        db.commit()
        db.refresh(tenant)
        from app.documents import brand_service

        # Jeder Mandant startet mit einem Standard-Brand-Profil (Document Studio).
        brand_service.ensure_default_brand(db, tenant.id)
        # System-Liste «Funktionen» (1.17, P3): jede Organisation hat genau eine, ohne Knopf
        from app.services import list_profile_service

        list_profile_service.ensure_function_list(db, tenant.id)
        db.commit()
        # Every new tenant starts with a default Abgabe link (preselected for new Abgaben).
        submission_link_service.create_default_link(db, tenant.id)
        if payload.plan_code is not None:
            # Gleicher Weg wie ein Plan-Wechsel im Adminportal: Plan-Module als Baseline
            # eintragen und das Speicherkontingent aus dem Plan ableiten.
            result = self.update_tenant_subscription(
                db,
                tenant.id,
                AdminTenantSubscriptionUpdate(plan_code=payload.plan_code, billing_cycle=payload.billing_cycle),
                admin_id=admin_id,
            )
            if result is not None:
                return result
        return self._read_model(db, tenant)

    async def update_tenant(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread bzw. Galerie-Ingest)
        self,
        db: Session,
        tenant_id: int,
        payload: TenantUpdate,
        profile_image: UploadFile | None = None,
        *,
        admin_email: str | None = None,
    ) -> AdminTenantRead | None:
        tenant = db.get(Tenant, tenant_id)
        if tenant is None:
            return None
        if payload.name is not None and payload.name != tenant.name:
            # Support-Weg (1.12): auch ein verifizierter Name darf hier geändert werden, mit Audit
            identity_verification_service.rename_by_admin(db, tenant, payload.name, admin_email=admin_email)
        if profile_image is not None:
            await apply_tenant_profile_image(db, tenant, profile_image)
            # Logo auch in der Bibliothek des Document Studio (1.15, documents/tenant_logo.py)
            from app.documents import tenant_logo

            tenant_logo.ensure_tenant_logo_asset(db, tenant.id)
        db.add(tenant)
        db.commit()
        db.refresh(tenant)
        return self._read_model(db, tenant)

    def delete_tenant(self, db: Session, tenant_id: int) -> dict | None:
        # Offboarding entfernt alles endgültig, auch den Papierkorb: ohne include_trashed fehlten
        # dessen Speicherobjekte und Vorschaubilder in der Liste unten und blieben liegen.
        with include_trashed(db):
            return self._delete_tenant(db, tenant_id)

    def _delete_tenant(self, db: Session, tenant_id: int) -> dict | None:
        """Deletes a tenant and everything under it.

        Plain `DELETE FROM tenant` would fail: several tenant-scoped tables have an
        `ondelete="RESTRICT"` FK into another tenant-scoped table that Postgres may not have
        gotten around to cascading away yet within the same statement - e.g. protocol_image
        RESTRICTs into stored_file, but both cascade from tenant independently, and Postgres
        doesn't guarantee it resolves the longer chain (tenant->protocol->...->protocol_image)
        before the shorter one (tenant->stored_file). Deleting these three tables explicitly
        first (each cascading its own dependents in one self-contained statement) clears every
        such RESTRICT before the final tenant delete ever touches its cascade targets:
        - protocol: takes protocol_element/_block/_image/_text/... and attendance_fine with it,
          clearing protocol_image's restrict into stored_file and protocol's own restrict into
          template.
        - submission_assignment: takes submission_upload/_file with it, clearing
          submission_upload_file's restrict into stored_file and its own restrict into
          list_definition.
        - template: takes template_element/_block with it, clearing their restrict into
          element_definition, and its own restricts.
        """
        # Mandantenzeile exklusiv sperren, bevor die Speicherobjekte gesammelt werden: jede Zeile,
        # die auf den Mandanten verweist (Upload, Logo, Asset, Export), braucht beim Einfügen eine
        # KEY-SHARE-Sperre auf genau diese Zeile. Ohne FOR UPDATE konnte ein Upload seine Datei
        # festschreiben, nachdem die Liste unten gelesen war - die Zeile ging per Kaskade weg, ihr
        # Objekt stand nicht auf der Liste und blieb für immer im Speicher. Laufende Schreiber
        # werden abgewartet (ihre Dateien stehen dann auf der Liste), spätere scheitern am
        # Fremdschlüssel, sobald der Mandant weg ist.
        tenant = db.scalar(select(Tenant).where(Tenant.id == tenant_id).with_for_update().execution_options(populate_existing=True))
        if tenant is None:
            return None

        # Captured before any DB delete below (audit finding, 2026-08-25): this method
        # only ever removed DB rows - not one unlink() for protocol images, document
        # style assets, abgabebox uploads, or the tenant's profile image. Every full
        # tenant delete permanently leaked every physical file the tenant ever had,
        # exactly the failure class behind this app's two prior real disk-full outages.
        # stored_file cascades from tenant_id (ondelete="CASCADE"), so every row for this
        # tenant is about to disappear from the DB regardless - this only needs to record
        # enough to find the physical files afterwards.
        upload_ids = list(
            db.scalars(
                select(SubmissionUpload.id)
                .join(SubmissionAssignment, SubmissionAssignment.id == SubmissionUpload.assignment_id)
                .where(SubmissionAssignment.tenant_id == tenant_id)
            )
        )
        abgabebox_stored_file_ids: set[int] = (
            set(db.scalars(select(SubmissionUploadFile.stored_file_id).where(SubmissionUploadFile.upload_id.in_(upload_ids))))
            if upload_ids
            else set()
        )
        # Unter Sperre lesen: ein gleichzeitig laufender Job (capture_date_file_sync) legt eine Datei
        # sonst als neues Objekt ab, nachdem hier der alte Schlüssel gelesen wurde - das neue Objekt
        # bliebe nach der Löschung des Vereins im Speicher (Security-Review 1.5.2).
        stored_files = db.execute(
            select(StoredFile.storage_path, StoredFile.id, StoredFile.thumbnail_path)
            .where(StoredFile.tenant_id == tenant_id)
            .order_by(StoredFile.id)
            .with_for_update(of=StoredFile)
            .execution_options(include_trashed=True)
        ).all()
        stored_file_paths = [
            (row.storage_path, ABGABEBOX if row.id in abgabebox_stored_file_ids else MAIN)
            for row in stored_files
        ]
        # Vorschaubilder liegen getrennt im thumbnail_root (Audit MAIN-BE-005); nur die eigene
        # "<id>.jpg" löschen - ein übernommener Fremdname gehört einer anderen Datei.
        thumbnail_paths = [row.thumbnail_path for row in stored_files if row.thumbnail_path == f"{row.id}.jpg"]
        profile_image_path = tenant.profile_image_path
        # Studio-Assets einzeln merken: aus alten Dokumentvorlagen übernommene (Migration 0115,
        # von 0118 als document_asset weitergeführt) liegen weiter unter document_template_parts/.
        style_asset_paths = list(db.scalars(select(DocumentAsset.storage_path).where(DocumentAsset.tenant_id == tenant_id)))
        # Fertige Vereinsexporte (AES-ZIP mit allen Personendaten): die Zeile verschwindet per
        # CASCADE, danach fände der Ablauf-Job (data_export/tenant.py::_expire) das Objekt nie mehr.
        from app.models import FinanceArchiveExport, TenantDataExport

        export_object_keys = [
            key for key in db.scalars(select(TenantDataExport.object_key).where(TenantDataExport.tenant_id == tenant_id)) if key
        ]
        # Dasselbe für das Finanzarchiv (Rechnungs-PDFs mit Empfängeradressen, Journale, Belege): der
        # Plattform-Admin baut es gerade vor der Löschung, es ist bis zu 7 Tage abrufbar.
        export_object_keys += [
            key for key in db.scalars(select(FinanceArchiveExport.object_key).where(FinanceArchiveExport.tenant_id == tenant_id)) if key
        ]

        # Album-Einträge in Alben ANDERER Mandanten (geteilte Alben) haben keinen Fremdschlüssel auf
        # die Datei (photo_album_item.file_id = public_id) und überlebten die Kaskade - ein später
        # importierter Mandant mit derselben public_id hing dann wieder im fremden Album
        # (Security-Audit release/1.2.0, Nachtrag zu SEC-001).
        own_file_public_ids = list(db.scalars(select(StoredFile.public_id).where(StoredFile.tenant_id == tenant_id)))
        if upload_ids:
            own_file_public_ids += list(db.scalars(select(SubmissionUploadFile.public_id).where(SubmissionUploadFile.upload_id.in_(upload_ids))))
        photo_album_service.drop_items_for_files(db, own_file_public_ids)

        # Löschbericht (PRIV-023) und E-Mail-Adressen der Konten aus dem Audit-Log entfernen.
        from app.services.audit_service import AuditService

        report = {
            "users": db.scalar(select(func.count()).select_from(AppUser).where(AppUser.tenant_id == tenant_id)) or 0,
            "stored_files": len(stored_files),
            "object_delete_errors": 0,
        }
        # Vor dem Löschen: Konto, E-Mail und IP-Hash der Konten leeren - danach wären tenant_id und
        # actor_user_id per FK NULL, und ein zweites SET NULL derselben Zeile in dieser Transaktion
        # verletzte den Fremdschlüssel (0162).
        AuditService().forget_tenant(db, tenant_id)
        from app.services import erasure_journal

        erasure_journal.record(db, "tenant", tenant.public_id, tenant_public_id=tenant.public_id)
        db.execute(delete(Protocol).where(Protocol.tenant_id == tenant_id))
        db.execute(delete(SubmissionAssignment).where(SubmissionAssignment.tenant_id == tenant_id))
        db.execute(delete(Template).where(Template.tenant_id == tenant_id))
        db.delete(tenant)
        db.flush()
        # Anmeldeereignisse und Vorfälle erst nach dem Löschen des Mandanten (gleiche Transaktion):
        # die DEFINER-Funktionen (Migration 0370, M18) löschen nur für nicht mehr bestehende Mandanten.
        from app.auth_security import events as auth_events

        auth_events.forget_tenant(db, tenant_id)
        db.commit()

        # Only after the DB transaction has actually committed - a deletion can't be rolled
        # back, so it must never run ahead of the delete it depends on succeeding. Die
        # Löschungen laufen in einer eigenen Transaktion über den Objektspeicher (Journal), damit
        # eine laufende Storage-Migration sie übernimmt.
        for storage_path, namespace in stored_file_paths:
            if not self._delete_object_quietly(db, namespace, storage_path):
                report["object_delete_errors"] += 1
        if profile_image_path:
            self._delete_object_quietly(db, MAIN, profile_image_path)
        for thumbnail_path in thumbnail_paths:
            self._unlink_quietly(settings.thumbnail_root, thumbnail_path)
        # Ansichtsstufe (1.12): verkleinerte Fassungen im lokalen Cache
        from app.services import photo_display_cache

        for row in stored_files:
            photo_display_cache.unlink_entries(row.id, row.storage_path)
        # Videos (0337): Standbilder und bereinigte Fassungen (lokale Caches) aller Dateien des Vereins
        from app.services import video_service

        for row in stored_files:
            for cache_path in video_service.cache_paths(row.id)[1:]:
                try:
                    cache_path.unlink(missing_ok=True)
                except OSError:
                    pass
        for storage_path in style_asset_paths:
            self._delete_object_quietly(db, MAIN, storage_path)
        for object_key in export_object_keys:
            if not self._delete_object_quietly(db, MAIN, object_key):
                report["object_delete_errors"] += 1
        self._remove_tenant_directories(db, tenant_id)
        return report

    def _remove_tenant_directories(self, db: Session, tenant_id: int) -> None:
        for relative_dir in (
            # Document-Studio-Assets (ältere Uploads liegen noch unter document_style_assets)
            f"document_assets/tenant-{tenant_id}",
            f"document_style_assets/tenant-{tenant_id}",
            f"document_template_parts/tenant-{tenant_id}",
            f"document_thumbnails/tenant-{tenant_id}",
            f"tenant_imports/tenant-{tenant_id}",
            f"tenant_clones/tenant-{tenant_id}",
        ):
            try:
                delete_prefix(db, MAIN, relative_dir)
                db.commit()
            except StorageError as exc:
                db.rollback()
                _logger.warning("Objekte unter %s konnten nicht gelöscht werden: %s", relative_dir, exc)
            # Lokale Caches (materialisierte Vorlagen) ebenfalls entfernen.
            directory = _safe_storage_path(settings.storage_root, relative_dir)
            if directory.exists():
                shutil.rmtree(directory, ignore_errors=True)
        # Import und Klon legen Abgabebox-Dateien unter dem Abgabebox-Root ab (MAIN-BE-006).
        for relative_dir in (f"tenant_imports/tenant-{tenant_id}", f"tenant_clones/tenant-{tenant_id}"):
            directory = _safe_storage_path(settings.abgabebox_storage_root, relative_dir)
            if directory.exists():
                shutil.rmtree(directory, ignore_errors=True)

    def cleanup_partial_tenant(self, db: Session, tenant_id: int, *, original: BaseException) -> None:
        """Räumt einen halb importierten/geklonten Mandanten ab (Audit MAIN-BE-006).

        Nutzt delete_tenant (RESTRICT-Reihenfolge, Dateien, Thumbnails, Verzeichnisse) statt
        eines nackten DELETE FROM tenant. Scheitert das Aufräumen selbst, wird dieser Fehler
        protokolliert (system_error_log), die ursprüngliche Exception bleibt aber die, die der
        Aufrufer weiterwirft.
        """
        try:
            db.rollback()
            if not self.delete_tenant(db, tenant_id):
                # Mandantenzeile schon weg (z. B. nichts committet) - kopierte Dateien liegen
                # trotzdem in den Mandantenverzeichnissen.
                self._remove_tenant_directories(db, tenant_id)
        except Exception as cleanup_exc:
            db.rollback()
            _logger.exception(
                "Aufräumen des unvollständigen Mandanten %s ist fehlgeschlagen (Ursache: %r)", tenant_id, original
            )
            # tenant_id bewusst None: die Zeile kann halb gelöscht sein (FK auf tenant).
            record_system_error(db, exc=cleanup_exc)

    def _delete_object_quietly(self, db: Session, namespace: str, key: str) -> bool:
        """Best effort wie bisher _unlink_quietly: eine verbliebene Datei ist danach ein
        unreferenziertes Objekt, das der Prüfbericht der nächsten Migration ausweist."""
        try:
            get_object_store().delete(db, namespace, key)
            db.commit()
            return True
        except (StorageError, ValueError) as exc:
            db.rollback()
            _logger.warning("Objekt %s/%s konnte nicht gelöscht werden: %s", namespace, key, exc)
            return False

    def _unlink_quietly(self, root: str, relative_path: str) -> None:
        try:
            path = _safe_storage_path(root, relative_path)
        except Exception:
            return
        if path.exists():
            try:
                path.unlink()
            except OSError:
                pass
