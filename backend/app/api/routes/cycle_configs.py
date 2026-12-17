import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.cycle_utils import format_cycle_name, get_cycle_year
from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models.entities import CycleConfig, PhotoAlbum, PhotoAlbumItem, Protocol, SubmissionAssignment, TableSnapshot, TaskPackageCycle, Template
from app.schemas.cycle_config import CycleConfigCreate, CycleConfigRead, CycleConfigUpdate, CycleInfo
from app.schemas.event import EVENT_DATE_MAX, EVENT_DATE_MIN
from app.services import finance_book_service, fiscal_year_service, public_id_service
from app.services.access_service import AccessService
from app.services.event_cycle_service import lock_cycle_assignments
from app.services.event_service import EventService, swiss_today

router = APIRouter()
event_service = EventService()


def _get_owned(db: Session, cycle_config_id: uuid.UUID, tenant_id: int) -> CycleConfig:
    obj = public_id_service.get_by_public_id(db, CycleConfig, cycle_config_id, tenant_id=tenant_id)
    if obj is None:
        raise HTTPException(status_code=404, detail="Cycle config not found")
    return obj


def _reload_owned(db: Session, obj: CycleConfig, tenant_id: int) -> CycleConfig:
    """Stand nach dem Warten auf den Lock; gleichzeitig gelöscht = 404 statt ObjectDeletedError (500)."""
    public_id = obj.public_id
    db.expire(obj)
    return _get_owned(db, public_id, tenant_id)


@router.get("/cycle-configs", response_model=list[CycleConfigRead])
def list_cycle_configs(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_READ)
    return db.scalars(
        select(CycleConfig)
        .where(CycleConfig.tenant_id == user.current_tenant_id)
        # Hauptzyklus zuerst: die Oberflächen wählen ihn vor (Entscheid 2.12.2026)
        .order_by(CycleConfig.is_primary.desc(), CycleConfig.name)
    ).all()


def _has_primary(db: Session, tenant_id: int) -> bool:
    return db.scalar(
        select(CycleConfig.id).where(CycleConfig.tenant_id == tenant_id, CycleConfig.is_primary.is_(True)).limit(1)
    ) is not None


def _clear_primary(db: Session, tenant_id: int) -> None:
    db.execute(
        update(CycleConfig)
        .where(CycleConfig.tenant_id == tenant_id, CycleConfig.is_primary.is_(True))
        .values(is_primary=False)
    )
    db.flush()


@router.post("/cycle-configs", response_model=CycleConfigRead, status_code=status.HTTP_201_CREATED)
def create_cycle_config(
    payload: CycleConfigCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_MANAGE)
    # Nicht gleichzeitig mit dem Anlegen eines Termins (der sonst keine Zuordnung erhält).
    lock_cycle_assignments(db, user.current_tenant_id, exclusive=True)
    # Der erste Zyklus eines Mandanten ist immer der Hauptzyklus; danach nur auf Wunsch.
    make_primary = payload.is_primary or not _has_primary(db, user.current_tenant_id)
    obj = CycleConfig(
        tenant_id=user.current_tenant_id,
        name=payload.name,
        reset_month=payload.reset_month,
        reset_day=payload.reset_day,
        name_pattern=payload.name_pattern,
        is_primary=make_primary,
    )
    try:
        if make_primary:
            # Geschäftsjahre (1.13): das laufende Jahr mit dem bisherigen Stichtag festschreiben,
            # der neue Hauptzyklus gilt ab dem nächsten Geschäftsjahr.
            _today = swiss_today()
            # Stichtag-/Hauptzyklus-Änderung friert das laufende Jahr JE BUCH ein (FB/1730).
            for _book in finance_book_service.list_books(db, user.current_tenant_id):
                if not _book.is_archived:
                    fiscal_year_service.freeze_current_year(db, user.current_tenant_id, _book.id, _today)
            _clear_primary(db, user.current_tenant_id)
        db.add(obj)
        db.flush()
        # Bestehende Termine gehören ab sofort zum Zyklus, in den ihr Datum fällt (wie neu angelegte).
        event_service.apply_cycle_config_to_events(db, obj)
        db.commit()
        db.refresh(obj)
    except fiscal_year_service.FiscalYearError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Could not create cycle config") from exc
    return obj


@router.get("/cycle-configs/{cycle_config_id}", response_model=CycleConfigRead)
def get_cycle_config(
    cycle_config_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_READ)
    return _get_owned(db, cycle_config_id, user.current_tenant_id)


@router.put("/cycle-configs/{cycle_config_id}", response_model=CycleConfigRead)
def update_cycle_config(
    cycle_config_id: uuid.UUID,
    payload: CycleConfigUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_MANAGE)
    obj = _get_owned(db, cycle_config_id, user.current_tenant_id)
    values = payload.model_dump(exclude_unset=True)
    if "reset_month" in values or "reset_day" in values:
        lock_cycle_assignments(db, user.current_tenant_id, exclusive=True)
        db.refresh(obj)  # Stand nach dem Warten auf laufende Termin-Anlagen
    previous_reset = (obj.reset_month, obj.reset_day)
    if obj.is_primary and (
        ("reset_month" in values and values["reset_month"] != obj.reset_month)
        or ("reset_day" in values and values["reset_day"] != obj.reset_day)
    ):
        # Stichtag des Hauptzyklus geändert: wirkt für die Geschäftsjahre erst ab dem nächsten Jahr
        try:
            _today = swiss_today()
            # Stichtag-/Hauptzyklus-Änderung friert das laufende Jahr JE BUCH ein (FB/1730).
            for _book in finance_book_service.list_books(db, user.current_tenant_id):
                if not _book.is_archived:
                    fiscal_year_service.freeze_current_year(db, user.current_tenant_id, _book.id, _today)
        except fiscal_year_service.FiscalYearError as exc:
            db.rollback()
            raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    for k, v in values.items():
        setattr(obj, k, v)
    try:
        if obj.reset_month is not None and obj.reset_day is not None and (obj.reset_month, obj.reset_day) != previous_reset:
            # Stichtag verschoben: Standard-Zuordnungen der Termine neu berechnen, manuelle bleiben.
            event_service.apply_cycle_config_to_events(db, obj, previous_reset=previous_reset)
        db.commit()
        db.refresh(obj)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Could not update cycle config") from exc
    return obj


@router.post("/cycle-configs/{cycle_config_id}/primary", response_model=CycleConfigRead)
def set_primary_cycle_config(
    cycle_config_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Diesen Zyklus zum Hauptzyklus machen (der bisherige verliert die Markierung)."""
    require_permission(user, P.TEMPLATES_MANAGE)
    obj = _get_owned(db, cycle_config_id, user.current_tenant_id)
    # Gleiche Sperre wie Anlegen/Löschen: kein gleichzeitiger zweiter Hauptzyklus, kein Löschen dazwischen
    lock_cycle_assignments(db, user.current_tenant_id, exclusive=True)
    obj = _reload_owned(db, obj, user.current_tenant_id)
    if not obj.is_primary:
        try:
            _today = swiss_today()
            # Stichtag-/Hauptzyklus-Änderung friert das laufende Jahr JE BUCH ein (FB/1730).
            for _book in finance_book_service.list_books(db, user.current_tenant_id):
                if not _book.is_archived:
                    fiscal_year_service.freeze_current_year(db, user.current_tenant_id, _book.id, _today)
            _clear_primary(db, user.current_tenant_id)
            obj.is_primary = True
            db.commit()
            db.refresh(obj)
        except fiscal_year_service.FiscalYearError as exc:
            db.rollback()
            raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
        except SQLAlchemyError as exc:
            db.rollback()
            raise HTTPException(status_code=400, detail="Could not update cycle config") from exc
    return obj


class CycleDeleteImpact(BaseModel):
    table_snapshot_count: int
    task_package_count: int
    album_count: int
    album_photo_count: int
    # Geschäftsjahre am Zyklus (1.13): solange es welche gibt, ist der Zyklus nicht löschbar
    fiscal_year_count: int = 0


@router.get("/cycle-configs/{cycle_config_id}/delete-impact", response_model=CycleDeleteImpact)
def cycle_config_delete_impact(
    cycle_config_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Für den Löschdialog (Fachentscheid 2026-11-25): was mit dem Zyklus per Kaskade wegfällt -
    Tabellen-Verlauf (table_snapshot), Zuordnungen von Aufgabenpaketen und Zyklus-Alben (die Fotos
    selbst bleiben in der Galerie)."""
    require_permission(user, P.TEMPLATES_MANAGE)
    obj = _get_owned(db, cycle_config_id, user.current_tenant_id)
    album_ids = select(PhotoAlbum.id).where(PhotoAlbum.cycle_config_id == obj.id, PhotoAlbum.tenant_id == obj.tenant_id)
    return CycleDeleteImpact(
        table_snapshot_count=db.scalar(select(func.count()).select_from(TableSnapshot).where(TableSnapshot.cycle_config_id == obj.id)) or 0,
        task_package_count=db.scalar(select(func.count()).select_from(TaskPackageCycle).where(TaskPackageCycle.cycle_config_id == obj.id)) or 0,
        album_count=db.scalar(select(func.count()).select_from(album_ids.subquery())) or 0,
        album_photo_count=db.scalar(select(func.count()).select_from(PhotoAlbumItem).where(PhotoAlbumItem.album_id.in_(album_ids))) or 0,
        fiscal_year_count=fiscal_year_service.count_for_cycle(db, obj.id),
    )


@router.delete("/cycle-configs/{cycle_config_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_cycle_config(
    cycle_config_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_MANAGE)
    obj = _get_owned(db, cycle_config_id, user.current_tenant_id)
    # Ein parallel angelegter Termin schriebe sonst eine Zuordnung auf den gelöschten Zyklus.
    lock_cycle_assignments(db, user.current_tenant_id, exclusive=True)
    obj = _reload_owned(db, obj, user.current_tenant_id)
    # Der Hauptzyklus bleibt, solange es andere gibt: zuerst einen anderen markieren.
    if obj.is_primary and db.scalar(
        select(CycleConfig.id).where(CycleConfig.tenant_id == obj.tenant_id, CycleConfig.id != obj.id).limit(1)
    ):
        raise HTTPException(
            status_code=409,
            detail={"code": "primary_cycle", "message": "Mark another cycle as primary before deleting this one"},
        )
    # Check if any template is still using this config
    in_use = db.scalar(select(Template.id).where(Template.cycle_config_id == obj.id).limit(1))
    if in_use:
        raise HTTPException(status_code=409, detail="Cycle config is still assigned to one or more templates")
    if db.scalar(select(SubmissionAssignment.id).where(SubmissionAssignment.cycle_config_id == obj.id).limit(1)):
        raise HTTPException(status_code=409, detail="Cycle config is still used by one or more submission assignments")
    if fiscal_year_service.count_for_cycle(db, obj.id):
        # Geschäftsjahre sind feste Einträge am Zyklus (1.13): der Zyklus bleibt
        raise HTTPException(
            status_code=409, detail={"code": "fiscal_years", "message": "Cycle config has fiscal years and cannot be deleted"}
        )
    try:
        db.delete(obj)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Could not delete cycle config") from exc


@router.get("/cycle-configs/{cycle_config_id}/cycles", response_model=list[CycleInfo])
def list_cycles(
    cycle_config_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_READ)
    cfg = _get_owned(db, cycle_config_id, user.current_tenant_id)

    # Collect all protocol dates for templates using this cycle config
    conditions = [
        Template.tenant_id == user.current_tenant_id,
        Template.cycle_config_id == cfg.id,
        # Altbestand ausserhalb des Datumsbereichs (vor der Grenze in ProtocolCreate/Update
        # entstanden, z. B. Jahr 1) liesse get_cycle_year mit ValueError abbrechen.
        Protocol.protocol_date.between(EVENT_DATE_MIN, EVENT_DATE_MAX),
    ]
    # Nur Protokolle, die das Konto lesen darf (Berechtigungs-Konsistenz B-8): sonst verriete ein
    # Zyklusjahr, dass es einen Entwurf bzw. ein nicht zugeordnetes Protokoll in diesem Jahr gibt.
    scope = AccessService().protocol_read_scope(db, user)
    if scope is not None:
        conditions.append(scope.readable(Protocol.id))
    protocol_dates = db.scalars(
        select(Protocol.protocol_date)
        .join(Template, Template.id == Protocol.template_id)
        .where(*conditions)
        .order_by(Protocol.protocol_date)
    ).all()

    cycle_years: set[int] = {get_cycle_year(d, cfg.reset_month, cfg.reset_day) for d in protocol_dates}

    today = swiss_today()
    current_cycle_year = get_cycle_year(today, cfg.reset_month, cfg.reset_day)
    cycle_years.add(current_cycle_year)
    cycle_years.add(current_cycle_year + 1)

    return sorted(
        [CycleInfo(cycle_year=cy, name=format_cycle_name(cfg.name_pattern, cy)) for cy in cycle_years],
        key=lambda c: c.cycle_year,
    )
