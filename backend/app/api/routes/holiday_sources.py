"""Feiertage und Schulferien (OpenHolidays API) unter Einstellungen › Externe Quellen (hocX 1.9).

Alle Endpunkte verlangen «Externe Quellen verwalten» (integrations.manage) und arbeiten nur im
eigenen Mandanten (fremde IDs: 404). Die API ist öffentlich und braucht keinen Zugang; ausgehend nur
über ``SafeHttpClient`` mit Host-Allowlist (``OPENHOLIDAYS_HOST``). Auswahllisten und Vorschau rufen
die API direkt ab und sind darum je Person und Verein begrenzt (Schutz der API). Abgleich, Trennen
und Pausieren laufen über die gemeinsamen Endpunkte in ``external_sources.py`` (sie leiten an
``services/connections/holidays/sync.py`` weiter). Fehler als detail={code, message}.
"""

from __future__ import annotations

import uuid
from typing import NoReturn

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_any_permission, require_permission
from app.models import Tenant
from app.models.place_entities import PhotoLocation
from app.schemas.connections import (
    ConnectionRead,
    HolidayConnectionCreate,
    HolidayConnectionUpdate,
    HolidayConfigIn,
    HolidayCountryOption,
    HolidayOptions,
    HolidayPreview,
    HolidayRegionOption,
    SyncResult,
)
from app.services.audit_service import AuditService
from app.services.cloud_import.http import UPSTREAM_FAILED_STATUS, ProviderError, is_upstream_failure
from app.services.connections import history, providers, views
from app.services.connections import sync as base_sync
from app.services.connections.holidays import api as holiday_api
from app.services.connections.holidays import sync as holiday_sync
from app.services.connections.holidays.normalize import HolidayConfig
from app.services.connections.providers.base import InvalidSourceData

router = APIRouter()

DEFAULT_COUNTRY = "CH"


def _tenant(user: CurrentUser) -> int:
    require_permission(user, P.INTEGRATIONS_MANAGE)
    if user.current_tenant_id is None:
        raise HTTPException(status_code=400, detail="No active tenant")
    return user.current_tenant_id


def _fail(code: str, status_code: int = 400) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": code})


def _raise_sync_failure(exc: base_sync.SyncFailure) -> NoReturn:
    """Kuratierte Abgleichsfehler (4xx: Quelle deaktiviert, Name fehlt …) sind erwartet und
    landen nicht im Fehlerprotokoll; ein Ausfall der API (5xx) schon - mit der Ursache in der
    Kette (CLAUDE.md, Zentrale Fehlererfassung)."""
    if is_upstream_failure(exc.status):
        raise _fail(exc.code, exc.status) from exc
    raise _fail(exc.code, exc.status) from None


def _api_rate_limit(user: CurrentUser, tenant_id: int) -> None:
    enforce_rate_limit(f"holidays-api-user:{user.user_id}", limit=60, period_seconds=600)
    enforce_rate_limit(f"holidays-api-tenant:{tenant_id}", limit=240, period_seconds=3600)


def _config(payload: HolidayConfigIn) -> HolidayConfig:
    try:
        return HolidayConfig.parse(payload.model_dump())
    except InvalidSourceData as exc:
        raise _fail(exc.code) from exc


def _audit(db: Session, user: CurrentUser, action: str, connection_id: uuid.UUID | None, **details) -> None:
    AuditService().log(
        db, action=action, actor=user, entity_type="integration_connection",
        details={"connection_id": str(connection_id) if connection_id else None, "provider": holiday_sync.PROVIDER_KEY, **details},
        commit=False,
    )


def _read(db: Session, connection, user: CurrentUser) -> ConnectionRead:
    return views.connection_read(db, connection, viewer_id=user.user_id)


def _suggestion(db: Session, tenant_id: int, subdivisions: list[dict]) -> tuple[str, list[str]]:
    """Kanton des Vereins (``tenant.region_code``, Einrichtung 1.11), sonst Land/Region, in dem die
    meisten Fotos des Vereins aufgenommen wurden (Fotostandorte), sonst die Schweiz ohne Region.
    Nur Codes, keine Orte oder Personendaten."""
    known = {item["code"] for item in subdivisions if item["level"] == 1}
    region_code = db.scalar(select(Tenant.region_code).where(Tenant.id == tenant_id))
    if region_code and holiday_api.COUNTRY_RE.match(region_code[:2]):
        country = region_code[:2]
        # Regionen kennt die Vorschlagsliste nur für die Schweiz; andere Länder wurden beim
        # Speichern gegen die API geprüft (services/tenant_locale.py)
        if country != DEFAULT_COUNTRY or region_code in known:
            return country, [region_code]
    row = db.execute(
        select(PhotoLocation.country_code, PhotoLocation.admin1_code, func.count().label("n"))
        .where(PhotoLocation.tenant_id == tenant_id, PhotoLocation.country_code.is_not(None))
        .group_by(PhotoLocation.country_code, PhotoLocation.admin1_code)
        .order_by(func.count().desc())
        .limit(1)
    ).first()
    if row is None or not row.country_code:
        return DEFAULT_COUNTRY, []
    country = str(row.country_code).upper()
    if not holiday_api.COUNTRY_RE.match(country):
        return DEFAULT_COUNTRY, []
    region = f"{country}-{str(row.admin1_code or '').upper()}"
    return country, [region] if country == DEFAULT_COUNTRY and region in known else []


@router.get("/integrations/openholidays/options", response_model=HolidayOptions)
def holiday_options(
    country: str | None = Query(default=None, pattern=r"^[A-Za-z]{2}$"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Länder, Regionen (Kanton › Bezirk › Gemeinde) und Schulgruppen für die Einrichtung, Namen in
    der Vereinssprache. Nur Lesen; Antworten der API werden 24 h zwischengespeichert. Auch mit
    settings.manage: die Organisationsseite wählt daraus den Kanton des Vereins (Einrichtung 1.11)."""
    require_any_permission(user, P.INTEGRATIONS_MANAGE, P.SETTINGS_MANAGE)
    if user.current_tenant_id is None:
        raise HTTPException(status_code=400, detail="No active tenant")
    tenant_id = user.current_tenant_id
    _api_rate_limit(user, tenant_id)
    try:
        found = holiday_sync.provider()
    except base_sync.SyncFailure as exc:
        _raise_sync_failure(exc)
    language = holiday_sync.language_for(db, tenant_id, HolidayConfig())
    client = providers.client_for(found)
    try:
        countries = found.countries(client)
        suggested_country, suggested_regions = DEFAULT_COUNTRY, []
        if country is None:
            base = holiday_api.flatten_subdivisions(found.subdivisions(client, DEFAULT_COUNTRY), language, max_depth=1)
            suggested_country, suggested_regions = _suggestion(db, tenant_id, base)
        chosen = (country or suggested_country).upper()
        if not any(str(item.get("isoCode") or "").upper() == chosen for item in countries):
            chosen = DEFAULT_COUNTRY
        subdivisions = holiday_api.flatten_subdivisions(found.subdivisions(client, chosen), language)
        groups = holiday_api.flatten_groups(found.groups(client, chosen), language)
    except ProviderError as exc:
        raise _fail(base_sync._provider_code(exc), UPSTREAM_FAILED_STATUS) from exc
    except InvalidSourceData as exc:
        raise _fail(exc.code) from exc
    country_options = [
        HolidayCountryOption(code=str(item.get("isoCode")).upper(), name=(holiday_api.pick_text(item.get("name"), language.upper()) or str(item.get("isoCode")))[:120])
        for item in countries
        if holiday_api.COUNTRY_RE.match(str(item.get("isoCode") or "").upper())
    ]
    return HolidayOptions(
        countries=sorted(country_options, key=lambda option: option.name.lower()),
        country=chosen,
        subdivisions=[HolidayRegionOption(**item) for item in subdivisions],
        groups=[HolidayRegionOption(**item) for item in groups],
        suggested_country=suggested_country,
        suggested_regions=suggested_regions,
        language=language,
    )


@router.post("/integrations/openholidays/preview", response_model=HolidayPreview)
def holiday_preview(payload: HolidayConfigIn, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Vorschau «so viele Termine/Tage je Jahr» ohne zu speichern (POST: Einstellung im Body)."""
    tenant_id = _tenant(user)
    _api_rate_limit(user, tenant_id)
    config = _config(payload)
    try:
        return HolidayPreview(**holiday_sync.preview(db, tenant_id, config))
    except base_sync.SyncFailure as exc:
        _raise_sync_failure(exc)
    except ProviderError as exc:
        raise _fail(base_sync._provider_code(exc), UPSTREAM_FAILED_STATUS) from exc
    except InvalidSourceData as exc:
        raise _fail(exc.code, 422) from exc


@router.post("/integrations/openholidays/connections", response_model=SyncResult, status_code=status.HTTP_201_CREATED)
def create_holiday_connection(payload: HolidayConnectionCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    tenant_id = _tenant(user)
    _api_rate_limit(user, tenant_id)
    config = _config(payload.config)
    try:
        # Savepoint: scheitert der erste Abgleich, verschwindet die angefangene Verbindung samt Terminen
        with db.begin_nested():
            connection, result = holiday_sync.create(db, tenant_id=tenant_id, user=user, config=config, display_name=payload.display_name)
    except base_sync.SyncFailure as exc:
        db.rollback()
        _raise_sync_failure(exc)
    _audit(db, user, "integration.connection_created", connection.id, auth_mode="none", mode=config.mode, **result.as_dict())
    db.commit()
    history.record(db, tenant_id=tenant_id, connection_id=connection.id, trigger="setup", counts=result.as_dict())
    holiday_sync.resync_photos(db, result.touched_event_ids)
    return SyncResult(connection=_read(db, connection, user), **result.as_dict())


@router.patch("/integrations/openholidays/connections/{connection_id}", response_model=SyncResult)
def update_holiday_connection(
    connection_id: uuid.UUID, payload: HolidayConnectionUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Name bzw. Einstellung ändern; eine neue Einstellung gilt sofort (Abgleich, Weggefallenes
    verschwindet gleich, von Hand geänderte Termine bleiben)."""
    tenant_id = _tenant(user)
    connection = holiday_sync.get_connection(db, tenant_id, connection_id, lock=True)
    if connection is None:
        if holiday_sync.get_connection(db, tenant_id, connection_id) is not None:
            raise _fail("sync_running", status.HTTP_409_CONFLICT)
        raise HTTPException(status_code=404, detail="Verbindung nicht gefunden")
    config = _config(payload.config) if payload.config is not None else None
    if config is not None:
        _api_rate_limit(user, tenant_id)
    before = dict(connection.config or {})
    try:
        result = holiday_sync.update(db, connection, config=config, display_name=payload.display_name)
    except base_sync.SyncFailure as exc:
        db.rollback()
        _raise_sync_failure(exc)
    totals = result.as_dict() if result is not None else {}
    _audit(db, user, "integration.connection_updated", connection.id, before=before, after=dict(connection.config or {}), synced=totals or None)
    db.commit()
    if result is not None:
        history.record(db, tenant_id=tenant_id, connection_id=connection_id, trigger="manual", counts=totals)
        holiday_sync.resync_photos(db, result.touched_event_ids)
    return SyncResult(connection=_read(db, connection, user), **totals)
