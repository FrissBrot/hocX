"""Auftragsbearbeitungsvertrag (AVV) im Vereinsprofil: ansehen, herunterladen, annehmen, Verlauf.

Mandanten-Einstellungen → Datenschutz, nur mit settings.manage (Vereins-Admin). Angeboten wird der
Vertrag erst, wenn der Betreiber eine Version veröffentlicht hat. Die Annahme verlangt eine frische
starke Anmeldung (Step-up wie andere Verwaltungsaktionen) und steht im Audit-Log. Eine fehlende
Annahme sperrt nichts.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth_security.step_up import ADMIN, require_recent_auth
from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models.legal_entities import DpaVersion
from app.services import dpa_service
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()


class DpaVersionRead(BaseModel):
    id: uuid.UUID
    version: str
    valid_from: date
    title: str
    body_markdown: str
    content_sha256: str
    published_at: datetime | None


class DpaAcceptanceRead(BaseModel):
    version_id: uuid.UUID
    version: str
    title: str
    accepted_at: datetime
    # Name des Kontos, solange es existiert (gespeichert ist nur die ID)
    accepted_by_name: str | None
    accepted_role: str
    content_sha256: str


class DpaStateRead(BaseModel):
    # False: der Betreiber hat (noch) keine Version veröffentlicht - nichts anzubieten
    available: bool
    current: DpaVersionRead | None
    accepted_current: bool
    # Es gibt eine aktuelle Version, die dieser Verein noch nicht angenommen hat (Hinweis, keine Sperre)
    pending: bool
    history: list[DpaAcceptanceRead]


class DpaAccept(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_id: uuid.UUID


def _version(row: DpaVersion) -> DpaVersionRead:
    return DpaVersionRead(
        id=row.public_id, version=row.version, valid_from=row.valid_from, title=row.title, body_markdown=row.body_markdown,
        content_sha256=row.content_sha256, published_at=row.published_at,
    )


def _state(db: Session, tenant_id: int) -> DpaStateRead:
    current = dpa_service.current_version(db)
    history = dpa_service.acceptances_for_tenant(db, tenant_id)
    accepted_current = current is not None and any(item.version.id == current.id for item in history)
    return DpaStateRead(
        available=current is not None,
        current=_version(current) if current is not None else None,
        accepted_current=accepted_current,
        pending=current is not None and not accepted_current,
        history=[
            DpaAcceptanceRead(
                version_id=item.version.public_id, version=item.version.version, title=item.version.title,
                accepted_at=item.acceptance.accepted_at, accepted_by_name=item.accepted_by_name,
                accepted_role=item.acceptance.accepted_role, content_sha256=item.acceptance.content_sha256,
            )
            for item in history
        ],
    )


def _role_label(user: CurrentUser) -> str:
    """Rolle(n) zum Zeitpunkt der Annahme als Text für den Nachweis (Standardrolle: ihr Schlüssel)."""
    labels = [role.system_key or role.name or "" for role in user.roles]
    return ", ".join(label for label in labels if label) or "-"


@router.get("/dpa", response_model=DpaStateRead)
def get_dpa_state(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    return _state(db, user.current_tenant_id)


@router.get("/dpa/{version_id}/document")
def download_dpa_document(version_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Vertragstext als Markdown-Datei: die aktuelle Version oder eine vom Verein angenommene.
    Entwürfe und unbekannte IDs ergeben dieselbe 404."""
    require_permission(user, P.SETTINGS_MANAGE)
    row = dpa_service.published_version_for_tenant(db, user.current_tenant_id, version_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Version nicht gefunden")
    return Response(
        content=row.body_markdown.encode("utf-8"),
        media_type="text/markdown; charset=utf-8",
        headers={
            # Version erfüllt ck_dpa_version_version (nur A-Z, a-z, 0-9, . _ -): sicher im Dateinamen
            "Content-Disposition": f'attachment; filename="avv-{row.version}.md"',
            "X-Content-Type-Options": "nosniff",
            "Cache-Control": "no-store",
        },
    )


@router.post("/dpa/accept", response_model=DpaStateRead)
def accept_dpa(payload: DpaAccept, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    require_recent_auth(user, kind=ADMIN, action="dpa.accept")
    try:
        acceptance = dpa_service.accept(
            db, tenant_id=user.current_tenant_id, version_public_id=payload.version_id, user_id=user.user_id, role=_role_label(user),
        )
    except dpa_service.DpaError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from None
    except IntegrityError:
        # Erwartet und kuratiert (kein Eintrag im Fehlerprotokoll): zwei Admins gleichzeitig, die
        # zweite Annahme derselben Version scheitert an uq_tenant_dpa_acceptance.
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "already_accepted", "message": "Diese Version wurde bereits angenommen."}) from None
    current = dpa_service.current_version(db)
    audit.log(db, action="dpa.accepted", actor=user, entity_type="tenant", entity_id=user.current_tenant_id,
              details={"version": current.version if current else None, "content_sha256": acceptance.content_sha256,
                       "role": acceptance.accepted_role})
    db.commit()
    return _state(db, user.current_tenant_id)
