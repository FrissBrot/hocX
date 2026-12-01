"""Plattform-Admin: Versionen des Auftragsbearbeitungsvertrags (AVV) pflegen und veröffentlichen,
Übersicht der Annahmen je Verein (Privacy-Audit 2026-11-28, LEG-003).

Lesen: jeder angemeldete Plattform-Admin (Vereinsname, Version, Zeitpunkt, Rolle - keine Personen).
Ändern und Veröffentlichen: owner mit Passkey (Zweck platform-settings) und Audit-Eintrag.
«Veröffentlicht» ist der Schalter, ab dem Vereine eine Version sehen - ein Entwurf geht nie an Kunden.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.admin_security import CurrentAdmin, get_current_admin, require_admin_owner
from app.core.admin_step_up import require_step_up
from app.core.db import get_db
from app.models.legal_entities import DpaVersion, TenantDpaAcceptance
from app.notifications import platform as platform_notices
from app.services import dpa_service
from app.services.audit_service import AuditService

router = APIRouter(dependencies=[Depends(get_current_admin)])
audit = AuditService()

BODY_MAX = 200_000
VersionLabel = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[0-9A-Za-z][0-9A-Za-z._-]{0,31}$")]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Body = Annotated[str, StringConstraints(min_length=1, max_length=BODY_MAX)]
SourceRef = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]
ChangeSummary = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]


class AdminDpaVersionRead(BaseModel):
    id: uuid.UUID
    version: str
    valid_from: date
    title: str
    source_ref: str | None
    # «Was ist neu?» - kurze Änderungsübersicht (1.10), bei der ersten Version meist leer
    change_summary: str | None
    content_sha256: str
    published_at: datetime | None
    created_at: datetime
    is_current: bool
    acceptance_count: int


class AdminDpaVersionDetail(AdminDpaVersionRead):
    body_markdown: str
    # Nur in der Antwort auf «Veröffentlichen»: Zahl der benachrichtigten Konten (None = keine Mail)
    notified_recipients: int | None = None


class AdminDpaPublish(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # Vereins-Admins per E-Mail informieren (Standard, 1.10). Aus nur für eine bewusst stille
    # Veröffentlichung; das Popup beim Öffnen erscheint so oder so.
    notify: bool = True


class AdminDpaRecipientPreview(BaseModel):
    tenants: int
    recipients: int


class AdminDpaVersionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version: VersionLabel
    valid_from: date
    title: Title
    body_markdown: Body
    source_ref: SourceRef | None = None
    change_summary: ChangeSummary | None = None


class AdminDpaVersionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    valid_from: date | None = None
    title: Title | None = None
    body_markdown: Body | None = None
    # "" entfernt den Verweis
    source_ref: SourceRef | None = None
    # "" entfernt die Übersicht
    change_summary: ChangeSummary | None = None


def _counts(db: Session) -> dict[int, int]:
    return dict(db.execute(select(TenantDpaAcceptance.dpa_version_id, func.count()).group_by(TenantDpaAcceptance.dpa_version_id)).all())


def _read(row: DpaVersion, *, current_id: int | None, count: int, detail: bool = False):
    values = dict(
        id=row.public_id, version=row.version, valid_from=row.valid_from, title=row.title, source_ref=row.source_ref,
        change_summary=row.change_summary,
        content_sha256=row.content_sha256, published_at=row.published_at, created_at=row.created_at,
        is_current=current_id is not None and row.id == current_id, acceptance_count=count,
    )
    return AdminDpaVersionDetail(**values, body_markdown=row.body_markdown) if detail else AdminDpaVersionRead(**values)


def _get_or_404(db: Session, version_id: uuid.UUID) -> DpaVersion:
    row = dpa_service.get_version(db, version_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Version nicht gefunden")
    return row


def _conflict(exc: dpa_service.DpaError) -> HTTPException:
    return HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)})


def _detail(db: Session, row: DpaVersion) -> AdminDpaVersionDetail:
    current = dpa_service.current_version(db)
    return _read(row, current_id=current.id if current else None, count=_counts(db).get(row.id, 0), detail=True)


@router.get("/dpa/versions", response_model=list[AdminDpaVersionRead])
def list_dpa_versions(db: Session = Depends(get_db)):
    current = dpa_service.current_version(db)
    counts = _counts(db)
    return [_read(row, current_id=current.id if current else None, count=counts.get(row.id, 0)) for row in dpa_service.list_versions(db)]


@router.get("/dpa/versions/{version_id}", response_model=AdminDpaVersionDetail)
def get_dpa_version(version_id: uuid.UUID, db: Session = Depends(get_db)):
    return _detail(db, _get_or_404(db, version_id))


@router.post("/dpa/versions", status_code=201, response_model=AdminDpaVersionDetail, dependencies=[Depends(require_step_up("platform-settings"))])
def create_dpa_version(payload: AdminDpaVersionCreate, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    """Legt einen ENTWURF an (für Vereine unsichtbar, bis er veröffentlicht wird)."""
    try:
        row = dpa_service.create_version(
            db, version=payload.version, valid_from=payload.valid_from, title=payload.title, body_markdown=payload.body_markdown,
            source_ref=payload.source_ref, admin_id=admin.admin_id, change_summary=payload.change_summary,
        )
    except dpa_service.DpaError as exc:
        raise _conflict(exc) from None
    audit.log(db, action="admin.dpa_version_created", actor_email=admin.email, entity_type="dpa_version", entity_id=row.id,
              details={"version": row.version, "valid_from": row.valid_from.isoformat(), "content_sha256": row.content_sha256})
    db.commit()
    return _detail(db, row)


@router.patch("/dpa/versions/{version_id}", response_model=AdminDpaVersionDetail, dependencies=[Depends(require_step_up("platform-settings"))])
def update_dpa_version(
    version_id: uuid.UUID, payload: AdminDpaVersionUpdate, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner),
):
    row = _get_or_404(db, version_id)
    try:
        dpa_service.update_draft(
            db, row, valid_from=payload.valid_from, title=payload.title, body_markdown=payload.body_markdown,
            source_ref=payload.source_ref or None, clear_source_ref=payload.source_ref == "",
            change_summary=payload.change_summary,
        )
    except dpa_service.DpaError as exc:
        raise _conflict(exc) from None
    audit.log(db, action="admin.dpa_version_updated", actor_email=admin.email, entity_type="dpa_version", entity_id=row.id,
              details={"version": row.version, "fields": sorted(payload.model_fields_set), "content_sha256": row.content_sha256})
    db.commit()
    return _detail(db, row)


@router.delete("/dpa/versions/{version_id}", status_code=204, dependencies=[Depends(require_step_up("platform-settings"))])
def delete_dpa_version(version_id: uuid.UUID, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    row = _get_or_404(db, version_id)
    version, row_id = row.version, row.id
    try:
        dpa_service.delete_draft(db, row)
    except dpa_service.DpaError as exc:
        raise _conflict(exc) from None
    audit.log(db, action="admin.dpa_version_deleted", actor_email=admin.email, entity_type="dpa_version", entity_id=row_id,
              details={"version": version})
    db.commit()


@router.get("/dpa/notify-preview", response_model=AdminDpaRecipientPreview, dependencies=[Depends(require_admin_owner)])
def preview_dpa_notice(db: Session = Depends(get_db)):
    """Empfängerkreis der Mail beim Veröffentlichen: Zahl der Vereine und Konten mit settings.manage."""
    return AdminDpaRecipientPreview(**platform_notices.recipient_preview(db))


@router.post("/dpa/versions/{version_id}/publish", response_model=AdminDpaVersionDetail, dependencies=[Depends(require_step_up("platform-settings"))])
def publish_dpa_version(
    version_id: uuid.UUID, payload: AdminDpaPublish | None = None, db: Session = Depends(get_db),
    admin: CurrentAdmin = Depends(require_admin_owner),
):
    """Veröffentlichen: ab jetzt sehen Vereine diese Version (sobald Gültig-ab erreicht ist) und
    können sie annehmen. Nicht umkehrbar. Standardmässig erhalten die Vereins-Admins eine Mail
    (Pflichtmitteilung); beim nächsten Öffnen von hocX erscheint ab Gültig-ab ein Popup."""
    notify = payload.notify if payload is not None else True
    row = _get_or_404(db, version_id)
    try:
        dpa_service.publish(db, row, admin_id=admin.admin_id)
    except dpa_service.DpaError as exc:
        raise _conflict(exc) from None
    result = platform_notices.notify_dpa_published(db, row) if notify else None
    audit.log(db, action="admin.dpa_version_published", actor_email=admin.email, entity_type="dpa_version", entity_id=row.id,
              details={"version": row.version, "valid_from": row.valid_from.isoformat(), "content_sha256": row.content_sha256,
                       "notified": result})
    db.commit()
    detail = _detail(db, row)
    detail.notified_recipients = result["recipients"] if result is not None else None
    return detail


@router.get("/dpa/acceptances")
def list_dpa_acceptances(
    status: Literal["all", "current", "outdated", "none"] = "all",
    offset: int = Query(0, ge=0, le=1_000_000),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
):
    """Welcher Verein hat welche Version angenommen (zuletzt angenommene je Verein)."""
    return dpa_service.overview(db, status=status, offset=offset, limit=limit)
