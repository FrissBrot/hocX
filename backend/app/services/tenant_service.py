from __future__ import annotations

import hashlib
import secrets
import uuid
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import HTTPException, Request, Response, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from sqlalchemy.orm.exc import StaleDataError

from app.core.config import settings
from app.core.storage import MAIN, InvalidObjectKey, get_object_store, object_response, validate_key
from app.core.permissions import P
from app.core.security import CurrentUser, require_feature, require_permission
from app.models import AppUser, Feature, Plan, PlanFeature, StoragePackage, Tenant, TenantDomain, TenantStoragePackage
from app.schemas.user import (
    TenantDomainCreate,
    TenantDomainRead,
    TenantRead,
    TenantSubscriptionFeatureRead,
    TenantSubscriptionRead,
    TenantUpdate,
)
from app.schemas.cashflow import TenantPortalCharges
from app.services import cashflow_service, tenant_locale, user_limit_service
from app.services import domain_verification_service, identity_verification_service, traefik_config_service
from app.services.audit_service import AuditService
from app.services.storage_service import StorageService


TENANT_NAME_MAX = 200


def _invalid_name_error(code: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": code, "message": code})


def _name_locked_error() -> HTTPException:
    """409 mit stabilem Code: verifizierter Name, Änderung nur über den Support (Frontend übersetzt
    ``tenantSettings.errors.tenant_name_verified``)."""
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"code": identity_verification_service.NAME_LOCKED_CODE, "message": "Verified organisation name can only be changed by support"},
    )


def build_tenant_profile_image_url(tenant_public_id: uuid.UUID, profile_image_path: str | None) -> str | None:
    if not profile_image_path:
        return None
    # Version aus dem Speicherschlüssel (bei jedem Upload neu): neues Logo = neue URL trotz
    # Browser-Cache; gehasht, damit der Schlüssel (enthält die interne ID) nicht nach aussen geht.
    version = hashlib.sha256(profile_image_path.encode()).hexdigest()[:12]
    return f"/api/tenants/{tenant_public_id}/profile-image?v={version}"


TENANT_PROFILE_IMAGE_MAX_BYTES = 5 * 1024 * 1024
_TENANT_PROFILE_IMAGE_MAX_PIXELS = 40_000_000
# Formate und Kantenlänge prüft der Parser-Dienst (app/parser/ops/images.py, profile_image)

# Auslieferung: Content-Type nur aus dieser Whitelist, alles andere als Download
# (Altbestände/Importe können noch beliebige Endungen haben).
TENANT_PROFILE_IMAGE_MEDIA_TYPES = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".gif": "image/gif",
    ".webp": "image/webp",
}
TENANT_PROFILE_IMAGE_SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Content-Security-Policy": "default-src 'none'; sandbox",
}


def tenant_card(db: Session, public_id):
    """Schmale Karte einer beliebigen Organisation (ID, Name, Logo-Pfad, Freigabe der Identität) über
    die DEFINER-Funktion hocx_tenant_card (Migration 0900). Für die Einladungs-Vorschau per ID und das
    Logo ohne Anmeldung: die Mandantenzeile selbst ist per RLS nur für den eigenen Mandanten,
    Systempfade und Organisationen mit Beziehung (Album-Freigabe, Vertrauen) lesbar - Vertrags-,
    Abrechnungs- und Prüfnotizen fremder Organisationen bleiben unsichtbar."""
    from sqlalchemy import text as _text

    return db.execute(_text("SELECT * FROM public.hocx_tenant_card(:public_id)"), {"public_id": public_id}).first()


def tenant_logo_is_public(db: Session, tenant: Tenant) -> bool:
    """Ob das Vereinslogo ohne Anmeldung abrufbar sein muss - nur dort, wo hocX es ohnehin
    öffentlich zeigt:

    - Login-Branding einer eigenen App-Domain: ``/api/auth/tenant-by-domain`` liefert für eine
      aktive App-Domain (mit gebuchtem ``custom_domain``) Name und Logo an jeden Besucher.
    - Prüfseite für Dokumente (Abgabebox ``/verify/logo/<id>``): nur mit ``verify_show_identity``
      (gleiche Bedingung wie die View ``document_verification_public``).
    """
    if tenant.verify_show_identity:
        return True
    from app.core.tenant_scope import tenant_scope_suspended

    # tenant_feature steht unter RLS: angemeldet sähe man die Buchung eines fremden Mandanten nicht
    # und bekäme 404 für ein Logo, das anonym öffentlich ist.
    with tenant_scope_suspended(db):  # rls-ok: nur Ja/Nein, gibt keine fremden Daten zurück
        return db.scalar(
            select(TenantDomain.id).where(
                TenantDomain.tenant_id == tenant.id,
                TenantDomain.purpose == "app",
                TenantDomain.status == "active",
                TenantDomain.tenant_id.in_(traefik_config_service.tenant_ids_with_custom_domain_feature(db)),
            ).limit(1)
        ) is not None


def can_view_tenant_logo(db: Session, tenant: Tenant, user: CurrentUser | None) -> bool:
    """Angemeldete sehen das Logo des eigenen Mandanten und vertrauter Partner (geteilte Alben,
    tenant_trust_service - dieselbe Regel wie Name/Logo im Teilen-Dialog); alle anderen nur, wenn
    es ohnehin öffentlich ist (tenant_logo_is_public)."""
    from app.services import tenant_trust_service

    if user is not None and user.current_tenant_id is not None:
        if user.current_tenant_id == tenant.id or tenant_trust_service.is_trusted(db, user.current_tenant_id, tenant.id):
            return True
    return tenant_logo_is_public(db, tenant)


def tenant_profile_image_media_type(key: str) -> str | None:
    """Content-Type eines Profilbilds aus der Whitelist (nur Raster), None für alles andere."""
    return TENANT_PROFILE_IMAGE_MEDIA_TYPES.get(Path(key).suffix.lower())


def tenant_profile_image_response(request: Request | None, key: str, *, extra_headers: dict[str, str] | None = None) -> Response:
    """Liefert ein Mandanten-Profilbild mit festem Typ und CSP aus (Audit MAIN-SEC-002), aus dem
    Objektspeicher (Namespace «main»).

    Die Route ist öffentlich und läuft im Origin der Hauptanwendung bzw. des Admin-Panels;
    ein als Profilbild abgelegtes HTML/SVG darf dort nie als Dokument ausgeführt werden.
    """
    media_type = tenant_profile_image_media_type(key)
    headers = {**TENANT_PROFILE_IMAGE_SECURITY_HEADERS, **(extra_headers or {})}
    if media_type is None:
        return object_response(
            request, MAIN, key, media_type="application/octet-stream", filename=Path(key).name, attachment=True,
            headers=headers, not_found_detail="Tenant profile image missing",
        )
    return object_response(request, MAIN, key, media_type=media_type, headers=headers, not_found_detail="Tenant profile image missing")


def _normalize_tenant_profile_image(content: bytes) -> bytes:
    """Prüft das Bild (nur JPEG/PNG/GIF/WebP) und kodiert es neu als PNG - im Parser-Dienst.

    Das Neukodieren entfernt eingebettete Fremdinhalte (Polyglot-Dateien, Metadaten);
    die Dateiendung kommt damit nie mehr aus dem Client-Dateinamen (Audit MAIN-SEC-002).
    """
    # Mit Code: die Oberfläche übersetzt (common.profileImage.*); ein zu grosses Bild hiess früher
    # irreführend «muss ein JPEG-, PNG-… sein» (Nachtlauf 2026-11-26)
    invalid = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={"code": "profile_image_invalid", "message": "Das Profilbild muss ein JPEG-, PNG-, GIF- oder WebP-Bild sein"},
    )
    too_many_pixels = HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={
            "code": "profile_image_too_many_pixels",
            "message": "Das Profilbild hat zu viele Bildpunkte (höchstens 40 Megapixel)",
            "params": {"max_megapixels": _TENANT_PROFILE_IMAGE_MAX_PIXELS // 1_000_000},
        },
    )
    from app.parser import client as parser_client

    # Prüfen und neu kodieren im Parser-Dienst (C-06): nur JPEG/PNG/GIF/WebP, höchstens 40 MP,
    # höchstens 1024 px, PNG ohne Metadaten (app/parser/ops/images.py, profile_image).
    try:
        return parser_client.call("profile_image", content).blobs[0]
    except parser_client.ParserRejected as exc:
        raise (too_many_pixels if exc.code == "too_large" else invalid) from exc
    except parser_client.ParserUnavailable as exc:
        parser_client.report_unavailable(exc, tenant_id=None)
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={"code": "profile_image_processing_unavailable", "message": "Bildverarbeitung vorübergehend nicht verfügbar - bitte später erneut versuchen"},
        ) from exc
    except parser_client.ParserFailed as exc:
        raise invalid from exc


async def apply_tenant_profile_image(db: Session, tenant: Tenant, profile_image: UploadFile) -> None:  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread bzw. Galerie-Ingest)
    """Prüft und normalisiert ein hochgeladenes Profilbild (MAIN-SEC-002), legt es im
    Objektspeicher ab (Key relativ zu STORAGE_ROOT, Namespace «main») und setzt
    tenant.profile_image_path."""
    content = await profile_image.read(TENANT_PROFILE_IMAGE_MAX_BYTES + 1)
    if len(content) > TENANT_PROFILE_IMAGE_MAX_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail={"code": "profile_image_too_large", "message": "Das Profilbild ist zu gross (maximal 5 MB)"},
        )
    normalized = _normalize_tenant_profile_image(content)
    upload_prefix = Path(settings.upload_root).resolve().relative_to(Path(settings.storage_root).resolve()).as_posix()
    key = validate_key(f"{upload_prefix}/tenant-profiles/tenant-{tenant.id}-{uuid4().hex}.png")
    get_object_store().put_bytes(db, MAIN, key, normalized, content_type="image/png")
    tenant.profile_image_path = key



def _sync_library_logo(db: Session, tenant: Tenant, user_id: int | None) -> None:
    """Logo der Organisation in der Bibliothek des Document Studio nachführen (1.15,
    documents/tenant_logo.py). Scheitert das (Kontingent voll, Parser kurz weg), bleibt das neue
    Logo trotzdem gespeichert; die Bibliothek holt es beim nächsten Öffnen nach."""
    from app.documents import tenant_logo

    tenant_logo.ensure_tenant_logo_asset(db, tenant.id, user_id=user_id)


def _domain_error(code: str, message: str, **params: str) -> dict:
    """Fehler der Domain-Routen als Code + deutscher Rückfalltext; die Oberfläche übersetzt den
    Code (Audit 08, 2026-11)."""
    return {"code": f"domain_{code}", "message": message, **params}

class TenantService:
    def __init__(self) -> None:
        self.storage_service = StorageService()

    def _manageable_tenant_ids(self, actor: CurrentUser) -> set[int]:
        """The one tenant the actor administers (none without settings.manage)."""
        return {actor.current_tenant_id} if actor.can(P.SETTINGS_MANAGE) else set()

    def _read_model(self, tenant: Tenant, actor: CurrentUser) -> TenantRead:
        # actor.current_tenant_features already reflects tenant_feature for this exact tenant
        # (_manageable_tenant_ids only ever admits the actor's own tenant, see below) - no
        # extra DB join needed here, unlike the platform-admin service which spans tenants.
        return TenantRead(
            id=tenant.public_id,
            name=tenant.name,
            profile_image_path=tenant.profile_image_path,
            profile_image_url=build_tenant_profile_image_url(tenant.public_id, tenant.profile_image_path),
            created_at=tenant.created_at,
            updated_at=tenant.updated_at,
            enabled_features=sorted(actor.current_tenant_features),
            finance_currency=tenant.finance_currency,
            identity_verified=tenant.identity_verified_at is not None,
            default_language=tenant.default_language,
            document_language=tenant.document_language,
        )

    def list_tenants(self, db: Session, actor: CurrentUser) -> list[TenantRead]:
        tenant_ids = self._manageable_tenant_ids(actor)
        tenants = db.query(Tenant).filter(Tenant.id.in_(tenant_ids)).order_by(Tenant.name.asc()).all()
        return [self._read_model(tenant, actor) for tenant in tenants]

    def get_tenant(self, db: Session, tenant_id: int, actor: CurrentUser) -> TenantRead | None:
        tenant = db.get(Tenant, tenant_id)
        if tenant is None:
            return None
        if tenant_id not in self._manageable_tenant_ids(actor):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tenant not accessible")
        return self._read_model(tenant, actor)

    def get_charges(self, db: Session, tenant_id: int, actor: CurrentUser) -> TenantPortalCharges | None:
        """Forderungen des Betreibers an diesen Mandanten (Cashflow im Adminportal), nur für
        Mandanten-Admins - wie get_subscription."""
        tenant = db.get(Tenant, tenant_id)
        if tenant is None:
            return None
        if tenant_id not in self._manageable_tenant_ids(actor):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tenant not accessible")
        return cashflow_service.tenant_charges(db, tenant)

    def get_subscription(self, db: Session, tenant_id: int, actor: CurrentUser) -> TenantSubscriptionRead | None:
        tenant = db.get(Tenant, tenant_id)
        if tenant is None:
            return None
        if tenant_id not in self._manageable_tenant_ids(actor):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tenant not accessible")

        plan = db.get(Plan, tenant.plan_code) if tenant.plan_code is not None else None
        plan_feature_codes = (
            set(db.scalars(select(PlanFeature.feature_code).where(PlanFeature.plan_code == tenant.plan_code)))
            if plan is not None
            else set()
        )
        # Nur-Lesen-Module nach einem Downgrade gehören dazu - sonst fehlen sie auf der Abo-Seite
        # und niemand erfährt, warum ein Modul plötzlich gesperrt ist (Audit 08, 2026-11).
        read_only_codes = set(actor.current_tenant_read_only_features) - set(actor.current_tenant_features)
        booked_codes = sorted(set(actor.current_tenant_features) | read_only_codes)
        catalog = {f.code: f for f in db.query(Feature).filter(Feature.code.in_(booked_codes)).all()} if booked_codes else {}
        features = [
            TenantSubscriptionFeatureRead(
                code=code,
                name=catalog[code].name if code in catalog else code,
                description=catalog[code].description if code in catalog else None,
                standalone_price_monthly_rp=catalog[code].standalone_price_monthly_rp if code in catalog else None,
                included_in_plan=code in plan_feature_codes,
                read_only=code in read_only_codes,
            )
            for code in booked_codes
        ]
        extra_monthly_rp = sum(
            f.standalone_price_monthly_rp
            for f in features
            if not f.included_in_plan and not f.read_only and f.standalone_price_monthly_rp is not None
        )
        estimated_monthly_cost_rp = None
        estimated_yearly_cost_rp = None
        if plan is not None and (plan.price_monthly_rp is not None or extra_monthly_rp > 0):
            estimated_monthly_cost_rp = (plan.price_monthly_rp or 0) + extra_monthly_rp
        if plan is not None and (plan.price_yearly_rp is not None or extra_monthly_rp > 0):
            estimated_yearly_cost_rp = (plan.price_yearly_rp or 0) + extra_monthly_rp * 12
        # Rabatt aus dem Adminportal (0089_plan_catalog_details) - gleiche Rechnung wie die
        # Kostenvorschau im Admin-Tab "Plan & Abo". Der Preis ohne Rabatt bleibt für die Anzeige.
        list_monthly_cost_rp = estimated_monthly_cost_rp
        list_yearly_cost_rp = estimated_yearly_cost_rp
        if tenant.discount_percent:
            if estimated_monthly_cost_rp is not None:
                estimated_monthly_cost_rp = cashflow_service.discounted_rp(estimated_monthly_cost_rp, tenant.discount_percent)
            if estimated_yearly_cost_rp is not None:
                estimated_yearly_cost_rp = cashflow_service.discounted_rp(estimated_yearly_cost_rp, tenant.discount_percent)

        # Benutzer im Sinn des Abos: aktive Konten mit Login (user_limit_service)
        user_count = user_limit_service.login_account_count(db, tenant_id)
        effective_user_limit = tenant.user_limit_override if tenant.user_limit_override is not None else (
            plan.included_user_limit if plan is not None else None
        )
        storage_used_bytes = self.storage_service.breakdown_for_tenant(db, tenant_id).total_bytes
        package_storage_bytes = int(
            db.scalar(
                select(func.coalesce(func.sum(StoragePackage.bytes * TenantStoragePackage.quantity), 0))
                .select_from(TenantStoragePackage)
                .join(StoragePackage, StoragePackage.code == TenantStoragePackage.package_code)
                .where(TenantStoragePackage.tenant_id == tenant_id)
            )
            or 0
        )

        return TenantSubscriptionRead(
            plan_code=tenant.plan_code,
            plan_name=plan.name if plan is not None else None,
            billing_cycle=tenant.billing_cycle,
            plan_price_monthly_rp=plan.price_monthly_rp if plan is not None else None,
            plan_price_yearly_rp=plan.price_yearly_rp if plan is not None else None,
            included_user_limit=plan.included_user_limit if plan is not None else None,
            included_storage_bytes=plan.included_storage_bytes if plan is not None else None,
            user_limit_override=tenant.user_limit_override,
            effective_user_limit=effective_user_limit,
            user_count=user_count,
            pending_invite_count=user_limit_service.pending_invite_count(db, tenant_id),
            storage_used_bytes=storage_used_bytes,
            storage_quota_bytes=tenant.storage_quota_bytes,
            package_storage_bytes=package_storage_bytes,
            features=features,
            estimated_monthly_cost_rp=estimated_monthly_cost_rp,
            estimated_yearly_cost_rp=estimated_yearly_cost_rp,
            discount_percent=float(tenant.discount_percent or 0),
            list_monthly_cost_rp=list_monthly_cost_rp,
            list_yearly_cost_rp=list_yearly_cost_rp,
        )

    async def update_tenant(  # loop-ok: nur im Worker-Thread (core/offload.run_coroutine_in_thread bzw. Galerie-Ingest)
        self,
        db: Session,
        tenant_id: int,
        actor: CurrentUser,
        payload: TenantUpdate,
        profile_image: UploadFile | None = None,
    ) -> TenantRead | None:
        tenant = db.get(Tenant, tenant_id)
        if tenant is None:
            return None
        if tenant_id not in self._manageable_tenant_ids(actor):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tenant cannot be edited by current user")
        require_permission(actor, P.SETTINGS_MANAGE)
        if payload.name is not None:
            # Name der Organisation: nie leer (Kopfzeile, Mails, Dokumente), nie überlang
            payload.name = payload.name.strip()
            if not payload.name:
                raise _invalid_name_error("tenant_name_empty")
            if len(payload.name) > TENANT_NAME_MAX:
                raise _invalid_name_error("tenant_name_too_long")

        # Verifizierter Name (1.12): Mandanten können ihn nicht mehr ändern, nur der Support
        # (Plattform-Admin, admin_tenant_service.update_tenant). Vor dem Logo-Upload prüfen und
        # danach unter Zeilensperre erneut (identity_verification_service.rename_by_tenant).
        if payload.name is not None and payload.name != tenant.name and identity_verification_service.name_locked(tenant):
            raise _name_locked_error()
        self._apply_locale(db, tenant, actor, payload)

        if profile_image is not None:
            await apply_tenant_profile_image(db, tenant, profile_image)
            # Logo: nur protokollieren - bestätigt wird die Organisation, nicht ihr Bild
            # commit=False: Logo, Sprache und Name werden gemeinsam festgeschrieben - scheitert die
            # Umbenennung unter der Sperre (409), bleibt nichts halb gespeichert (Security-Review 1.12)
            AuditService().log(db, action="tenant.profile_image_changed", actor=actor, tenant_id=tenant.id, commit=False)
        if payload.name is not None and payload.name != tenant.name:
            try:
                identity_verification_service.rename_by_tenant(db, tenant, payload.name, actor=actor)
            except identity_verification_service.TenantNameLockedError as exc:
                db.rollback()
                raise _name_locked_error() from exc
        if profile_image is not None:
            # Erst nach allen Prüfungen, die noch scheitern können: die Bibliotheksdatei liegt sonst
            # nach einem Rollback ohne Verweis im Objektspeicher (Security-Review 1.15)
            _sync_library_logo(db, tenant, actor.user_id)

        db.add(tenant)
        db.commit()
        db.refresh(tenant)
        return self._read_model(tenant, actor)

    def remove_profile_image(self, db: Session, tenant_id: int, actor: CurrentUser) -> TenantRead | None:
        """Logo der Organisation entfernen (Einrichtung/Einstellungen). Die Datei wird im
        Objektspeicher zum Löschen vorgemerkt (Job storage_purge), ohne Logo zeigt hocX das Kürzel."""
        tenant = db.get(Tenant, tenant_id)
        if tenant is None:
            return None
        if tenant_id not in self._manageable_tenant_ids(actor):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tenant cannot be edited by current user")
        require_permission(actor, P.SETTINGS_MANAGE)
        key = tenant.profile_image_path
        if key:
            tenant.profile_image_path = None
            try:
                get_object_store().delete(db, MAIN, key)
            except InvalidObjectKey:
                pass  # Altbestand mit ungültigem Key: nur den Verweis entfernen
            AuditService().log(db, action="tenant.profile_image_removed", actor=actor, tenant_id=tenant.id, commit=False)
            _sync_library_logo(db, tenant, actor.user_id)
        db.add(tenant)
        db.commit()
        db.refresh(tenant)
        return self._read_model(tenant, actor)

    def _apply_locale(self, db: Session, tenant: Tenant, actor: CurrentUser, payload: TenantUpdate) -> None:
        """Sprache der Organisation (Einrichtung 1.11). Nur, wenn mitgeschickt; eine ungültige
        Sprache als 422 mit stabilem Code (Frontend übersetzt), bevor etwas gespeichert ist.
        Der Kanton der Organisation ist seit 1.12 entfernt (Migration 0620)."""
        if "default_language" not in payload.model_fields_set:
            return
        try:
            language = tenant_locale.normalize_default_language(payload.default_language)
        except tenant_locale.TenantLocaleError as exc:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail={"code": exc.code, "message": exc.code}) from exc
        if language == tenant.default_language:
            return
        before = {"default_language": tenant.default_language, "document_language": tenant.document_language}
        tenant.default_language = language
        # Eine ältere Dokumentsprache (Ausnahme, Migration 1350), die jetzt der Sprache der
        # Organisation entspricht, ist keine Ausnahme mehr
        if tenant.document_language is not None and tenant.document_language == tenant_locale.tenant_default_language(tenant):
            tenant.document_language = None
        after = {"default_language": language, "document_language": tenant.document_language}
        AuditService().log(db, action="tenant.locale_region_changed", actor=actor, tenant_id=tenant.id, details={"before": before, "after": after}, commit=False)

    def require_manageable(self, tenant_id: int, actor: CurrentUser) -> None:
        """Öffentliche Variante für Routen, die vor dem Service z. B. ein Rate-Limit zählen."""
        self._require_manageable(tenant_id, actor)

    def _require_manageable(self, tenant_id: int, actor: CurrentUser) -> None:
        if tenant_id not in self._manageable_tenant_ids(actor):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Tenant not accessible")
        require_permission(actor, P.SETTINGS_MANAGE)

    def _domain_read_model(self, row: TenantDomain, *, replaces_domain: str | None = None) -> TenantDomainRead:
        return TenantDomainRead(
            id=row.public_id,
            purpose=row.purpose,
            domain=row.domain,
            status=row.status,
            verification_token=row.verification_token,
            challenge_record_name=domain_verification_service.challenge_record_name(row.domain),
            target_host=traefik_config_service.target_host_for_purpose(row.purpose),
            verified_at=row.verified_at,
            is_healthy=row.is_healthy,
            last_checked_at=row.last_checked_at,
            replaces_domain=replaces_domain,
        )

    def list_domains(self, db: Session, tenant_id: int, actor: CurrentUser) -> list[TenantDomainRead]:
        self._require_manageable(tenant_id, actor)
        rows = (
            db.query(TenantDomain)
            .filter(TenantDomain.tenant_id == tenant_id)
            .order_by(TenantDomain.purpose.asc(), (TenantDomain.status == "active").desc())
            .all()
        )
        active_by_purpose = {row.purpose: row.domain for row in rows if row.status == "active"}
        return [
            self._domain_read_model(row, replaces_domain=active_by_purpose.get(row.purpose) if row.status == "pending" else None)
            for row in rows
        ]

    def _ensure_domain_not_active_elsewhere(self, db: Session, domain: str, *, excluding_domain_id: int | None = None) -> None:
        query = db.query(TenantDomain.id).filter(TenantDomain.domain == domain, TenantDomain.status == "active")
        if excluding_domain_id is not None:
            query = query.filter(TenantDomain.id != excluding_domain_id)
        if query.first() is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_domain_error("domain_taken", "Domain ist bereits vergeben"))

    def _active_domain_for_purpose(self, db: Session, tenant_id: int, purpose: str, *, lock: bool = False) -> TenantDomain | None:
        query = db.query(TenantDomain).filter(
            TenantDomain.tenant_id == tenant_id, TenantDomain.purpose == purpose, TenantDomain.status == "active"
        )
        if lock:
            query = query.with_for_update()
        return query.one_or_none()

    def create_domain(
        self, db: Session, tenant_id: int, actor: CurrentUser, payload: TenantDomainCreate
    ) -> TenantDomainRead:
        self._require_manageable(tenant_id, actor)
        # Prüf-Domain ('verify') hat ein eigenes Feature, unabhängig von custom_domain
        require_feature(actor, traefik_config_service.FEATURE_BY_PURPOSE[payload.purpose])

        domain = domain_verification_service.normalize_domain(payload.domain)
        if not domain_verification_service.is_valid_domain_format(domain):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_domain_error("invalid_format", "Ungültiges Domain-Format"))
        # Haupt-, Admin-, Abgabebox-, Docs-, Website-Domain und Subdomains der Admin-Domain (SEC-AUTH-001)
        if traefik_config_service.is_reserved_domain(domain):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=_domain_error("reserved", "Diese Domain ist bereits durch hocX belegt")
            )
        # Audit 08 (2026-11, Migration 0179): eine aktive Domain desselben Zwecks bleibt bestehen,
        # bis die neue verifiziert ist (verify_domain tauscht dann). Früher wurde sie hier sofort
        # gelöscht - ein Tippfehler nahm die laufende Vereins-Domain aus dem Routing. Nur eine
        # ältere, ebenfalls noch ausstehende Domain desselben Zwecks wird ersetzt.
        active = self._active_domain_for_purpose(db, tenant_id, payload.purpose)
        if active is not None and active.domain == domain:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=_domain_error("already_active", "Diese Domain ist bereits aktiv")
            )
        # Nur eine aktive (verifizierte) Domain belegt den Namen (Migration 0129, SEC-004); eine
        # unbestätigte Domain eines anderen Mandanten blockiert nicht mehr.
        self._ensure_domain_not_active_elsewhere(db, domain)
        db.query(TenantDomain).filter(
            TenantDomain.tenant_id == tenant_id, TenantDomain.purpose == payload.purpose, TenantDomain.status == "pending"
        ).delete(synchronize_session=False)
        db.flush()

        row = TenantDomain(
            tenant_id=tenant_id,
            purpose=payload.purpose,
            domain=domain,
            verification_token=secrets.token_hex(16),
            status="pending",
        )
        db.add(row)
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_domain_error("domain_taken", "Domain ist bereits vergeben")) from exc
        db.refresh(row)
        return self._domain_read_model(row, replaces_domain=active.domain if active is not None else None)

    def verify_domain(self, db: Session, tenant_id: int, actor: CurrentUser, domain_id: int) -> TenantDomainRead:
        self._require_manageable(tenant_id, actor)
        # Gated same as create_domain (security fix, audit 2026-09-24): activating a pending
        # domain is the feature's actual value, not incidental - without this check, a tenant
        # could create a pending domain while custom_domain was booked, lose the feature (plan
        # downgrade/admin revoke), and still activate it afterwards via this route. Only
        # delete_domain stays deliberately ungated, so an existing domain remains removable after
        # a downgrade.
        row = db.query(TenantDomain).filter(TenantDomain.id == domain_id, TenantDomain.tenant_id == tenant_id).one_or_none()
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_domain_error("not_found", "Domain nicht gefunden"))
        require_feature(actor, traefik_config_service.FEATURE_BY_PURPOSE[row.purpose])
        if traefik_config_service.is_reserved_domain(row.domain):
            # Vor SEC-AUTH-001 angelegte, noch ausstehende Domain: nie aktivieren
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=_domain_error("reserved", "Diese Domain ist bereits durch hocX belegt")
            )

        target_host = traefik_config_service.target_host_for_purpose(row.purpose)
        if not target_host:
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=_domain_error("server_not_configured", "Server-Domain nicht konfiguriert"))

        ok, code = domain_verification_service.verify_domain(row.domain, row.verification_token, target_host)
        if not ok:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=_domain_error(
                    code, domain_verification_service.failure_message(code, row.domain, target_host),
                    record=domain_verification_service.challenge_record_name(row.domain), target=target_host, domain=row.domain,
                ),
            )
        self._ensure_domain_not_active_elsewhere(db, row.domain, excluding_domain_id=row.id)

        # Erst jetzt ersetzt die neue Domain die bisher aktive desselben Zwecks (Migration 0179).
        previous = self._active_domain_for_purpose(db, tenant_id, row.purpose, lock=True)
        if previous is not None and previous.id != row.id:
            # Sitzungen über die abgelöste Domain enden mit ihr (wie beim Entfernen)
            from app.auth_security import sessions as session_register

            session_register.revoke_for_host(db, tenant_id, previous.domain, reason="domain_replaced")
            db.delete(previous)
            db.flush()

        row.status = "active"
        row.verified_at = datetime.now(timezone.utc)
        row.is_healthy = True
        row.last_checked_at = row.verified_at
        db.add(row)
        try:
            db.commit()
        except IntegrityError as exc:
            # Gleichzeitige Verifizierung derselben Domain: der partielle Unique-Index entscheidet.
            db.rollback()
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_domain_error("domain_taken", "Domain ist bereits vergeben")) from exc
        except StaleDataError as exc:
            # Die Domain wurde während der DNS-Prüfung entfernt oder durch eine gleichzeitig
            # bestätigte ersetzt: wie unbekannt (404) statt 500 plus Fehlerprotokoll.
            db.rollback()
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_domain_error("not_found", "Domain nicht gefunden")) from exc
        db.refresh(row)

        traefik_config_service.regenerate(db)
        return self._domain_read_model(row)

    def delete_domain(self, db: Session, tenant_id: int, actor: CurrentUser, domain_id: int) -> None:
        self._require_manageable(tenant_id, actor)
        row = db.query(TenantDomain).filter(TenantDomain.id == domain_id, TenantDomain.tenant_id == tenant_id).one_or_none()
        if row is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_domain_error("not_found", "Domain nicht gefunden"))

        was_active = row.status == "active"
        # Sitzungen, die über diese Domain liefen, enden mit ihr (Nachtlauf 2026-12-03)
        from app.auth_security import sessions as session_register

        session_register.revoke_for_host(db, tenant_id, row.domain, reason="domain_removed")
        db.delete(row)
        try:
            db.commit()
        except StaleDataError as exc:
            # Gleichzeitig entfernt oder durch eine neu bestätigte Domain ersetzt: wie unbekannt (404)
            db.rollback()
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_domain_error("not_found", "Domain nicht gefunden")) from exc

        if was_active:
            traefik_config_service.regenerate(db)
