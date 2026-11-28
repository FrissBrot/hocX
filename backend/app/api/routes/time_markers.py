"""Aktivitäten (Zeitmarker) unter Fotos › «Aktivitäten» und im Fotodetail (Plan 2026-11-27, 1.7).

Lesen mit Fotos-Leserecht (photos.read), Anlegen/Ändern/CSV und Bestätigen/Ablehnen von
Zuordnungen mit «Aktivitäten verwalten» (time_markers.manage, 0301). Externe Marker sind schreibgeschützt (Änderungen über
die Quelle). Nur eigener Mandant, fremde IDs ergeben 404.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models.entities import StoredFile
from app.schemas.connections import (
    CsvImportResult,
    CsvPreviewRead,
    CsvPreviewRow,
    FileMarkerDecision,
    FileMarkerRead,
    MarkerPage,
    MarkerRead,
    MarkerWrite,
    SourceOption,
)
from app.repositories.file_repository import StoredFileRepository
from app.services import context_visibility_service, public_id_service
from app.services.access_service import AccessService
from app.services.audit_service import AuditService
from app.services.connections import markers, matching, views

router = APIRouter()
access_service = AccessService()
file_repository = StoredFileRepository()


def _tenant(user: CurrentUser) -> int:
    if user.current_tenant_id is None:
        raise HTTPException(status_code=400, detail="No active tenant")
    return user.current_tenant_id


def _visible_files(db: Session, user: CurrentUser):
    """Fotos, die die Fotoliste dieser Person zeigt (gleiche Reichweite wie GET /files): die
    Fotozähler der Aktivitäten zählen nur diese (Security-Review 1.7, H5)."""
    return file_repository.visible_image_ids(
        user.current_tenant_id,
        readable_assignment_ids=context_visibility_service.readable_assignment_ids(db, user),
        protocol_scope=access_service.protocol_read_scope(db, user),
    )


def _fail(exc: markers.MarkerError) -> HTTPException:
    return HTTPException(status_code=422, detail={"code": exc.code, "message": exc.code, "params": exc.params})


def _input(payload: MarkerWrite) -> markers.MarkerInput:
    return markers.MarkerInput(
        title=payload.title, starts_at=datetime.fromisoformat(payload.starts_at), ends_at=datetime.fromisoformat(payload.ends_at),
        all_day=payload.all_day, kind=payload.kind, location=payload.location, description=payload.description,
    )


def _marker(db: Session, tenant_id: int, marker_id: uuid.UUID):
    marker = views.marker_for_tenant(db, tenant_id, marker_id)
    if marker is None:
        raise HTTPException(status_code=404, detail="Aktivität nicht gefunden")
    return marker


@router.get("/time-markers", response_model=MarkerPage)
def list_markers(
    source_id: uuid.UUID | None = Query(default=None),
    origin: Literal["all", "manual"] = Query(default="all"),
    kind: Literal["period", "day", "activity", "event", "other"] | None = Query(default=None),
    q: str | None = Query(default=None, max_length=100),
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.PHOTOS_READ)
    tenant_id = _tenant(user)
    if source_id is not None and views.source_for_tenant(db, tenant_id, source_id) is None:
        raise HTTPException(status_code=404, detail="Quelle nicht gefunden")
    items, total = views.list_markers(
        db, tenant_id, source_id=source_id, manual_only=origin == "manual", query=q, date_from=date_from, date_to=date_to,
        kind=kind, limit=limit, offset=offset, visible_files=_visible_files(db, user),
    )
    return MarkerPage(items=items, total=total)


@router.get("/time-markers/sources", response_model=list[SourceOption])
def list_marker_sources(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.PHOTOS_READ)
    tenant_id = _tenant(user)
    return views.source_options(db, tenant_id)


@router.get("/time-markers/{marker_id}", response_model=MarkerRead)
def get_marker(marker_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.PHOTOS_READ)
    tenant_id = _tenant(user)
    return views.marker_read(db, _marker(db, tenant_id, marker_id), visible_files=_visible_files(db, user))


@router.post("/time-markers", response_model=MarkerRead, status_code=status.HTTP_201_CREATED)
def create_marker(payload: MarkerWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.TIME_MARKERS_MANAGE)
    tenant_id = _tenant(user)
    try:
        marker = markers.create_marker(db, tenant_id, _input(payload), user_id=user.user_id)
    except markers.MarkerError as exc:
        raise _fail(exc) from None
    AuditService().log(db, action="time_marker.created", actor=user, entity_type="time_marker", details={"marker_id": str(marker.id)}, commit=False)
    db.commit()
    return views.marker_read(db, marker, visible_files=_visible_files(db, user))


@router.patch("/time-markers/{marker_id}", response_model=MarkerRead)
def update_marker(marker_id: uuid.UUID, payload: MarkerWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.TIME_MARKERS_MANAGE)
    tenant_id = _tenant(user)
    marker = _marker(db, tenant_id, marker_id)
    try:
        markers.update_marker(db, marker, _input(payload))
    except markers.MarkerError as exc:
        raise _fail(exc) from None
    AuditService().log(db, action="time_marker.updated", actor=user, entity_type="time_marker", details={"marker_id": str(marker.id)}, commit=False)
    db.commit()
    return views.marker_read(db, marker, visible_files=_visible_files(db, user))


@router.delete("/time-markers/{marker_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_marker(marker_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.TIME_MARKERS_MANAGE)
    tenant_id = _tenant(user)
    marker = _marker(db, tenant_id, marker_id)
    try:
        markers.delete_marker(db, marker)
    except markers.MarkerError as exc:
        raise _fail(exc) from None
    AuditService().log(db, action="time_marker.deleted", actor=user, entity_type="time_marker", details={"marker_id": str(marker_id)}, commit=False)
    db.commit()


def _csv(file: UploadFile) -> markers.CsvPreview:
    raw = file.file.read(markers.CSV_MAX_BYTES + 1)
    try:
        return markers.parse_csv(raw)
    except markers.MarkerError as exc:
        raise _fail(exc) from None


@router.post("/time-markers/import-csv/preview", response_model=CsvPreviewRead)
def preview_csv(file: UploadFile = File(...), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.TIME_MARKERS_MANAGE)
    _tenant(user)
    preview = _csv(file)
    return CsvPreviewRead(
        columns=preview.columns,
        rows=[
            CsvPreviewRow(
                line=row.line, title=row.title, starts_at=row.starts_at.strftime("%Y-%m-%dT%H:%M") if row.starts_at else None,
                ends_at=row.ends_at.strftime("%Y-%m-%dT%H:%M") if row.ends_at else None, all_day=row.all_day,
                location=row.location, error=row.error,
            )
            for row in preview.rows[:500]
        ],
        valid=len(preview.valid), invalid=len(preview.rows) - len(preview.valid),
    )


@router.post("/time-markers/import-csv", response_model=CsvImportResult)
def import_csv(file: UploadFile = File(...), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.TIME_MARKERS_MANAGE)
    tenant_id = _tenant(user)
    preview = _csv(file)
    try:
        result = markers.import_csv(db, tenant_id, preview, user_id=user.user_id)
    except markers.MarkerError as exc:
        raise _fail(exc) from None
    AuditService().log(db, action="time_marker.csv_imported", actor=user, entity_type="time_marker", details=result, commit=False)
    db.commit()
    return CsvImportResult(**result)


def _photo(db: Session, user: CurrentUser, file_id: uuid.UUID, *, write: bool) -> StoredFile:
    stored = public_id_service.get_by_public_id(db, StoredFile, file_id, tenant_id=user.current_tenant_id)
    if stored is None or not (stored.mime_type or "").startswith("image/"):
        raise HTTPException(status_code=404, detail="Foto nicht gefunden")
    access_service.ensure_can_read_stored_file(db, user, stored.id, allow_context_grant=not write)
    return stored


@router.get("/stored-files/{file_id}/time-markers", response_model=list[FileMarkerRead])
def file_markers(
    file_id: uuid.UUID, include_rejected: bool = Query(default=False), db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.PHOTOS_READ)
    tenant_id = _tenant(user)
    stored = _photo(db, user, file_id, write=False)
    can_decide = user.can(P.TIME_MARKERS_MANAGE)
    return views.markers_for_file(
        db, tenant_id, stored.id, include_rejected=include_rejected and can_decide, can_decide=can_decide,
        visible_files=_visible_files(db, user),
    )


@router.put("/stored-files/{file_id}/time-markers/{marker_id}", response_model=list[FileMarkerRead])
def decide_file_marker(
    file_id: uuid.UUID, marker_id: uuid.UUID, payload: FileMarkerDecision, db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Zuordnung bestätigen (auch ohne passende Zeit), ablehnen oder an die Regel zurückgeben (auto)."""
    require_permission(user, P.TIME_MARKERS_MANAGE)
    tenant_id = _tenant(user)
    stored = _photo(db, user, file_id, write=True)
    marker = _marker(db, tenant_id, marker_id)
    matching.set_decision(db, tenant_id, stored.id, marker.id, payload.state, user_id=user.user_id)
    AuditService().log(
        db, action="time_marker.link_decided", actor=user, entity_type="stored_file", entity_id=stored.id,
        details={"marker_id": str(marker.id), "state": payload.state}, commit=False,
    )
    db.commit()
    return views.markers_for_file(db, tenant_id, stored.id, include_rejected=True, can_decide=True, visible_files=_visible_files(db, user))
