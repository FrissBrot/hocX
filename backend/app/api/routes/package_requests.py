"""Paket-Anfragen der Organisation (hocX 1.17, KI-Assistent B2): Organisation, Abo & Nutzung ›
«Paket anfragen» für Assistent- und Speicherpakete.

Nur Konten mit «Einstellungen verwalten» (``settings.manage``), nur der eigene Mandant. Eine
Anfrage bucht nichts: der Plattform-Admin bucht oder lehnt ab (``admin_package_requests.py``).
"""
from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.services import admin_overview_service, package_request_service as pkg_requests
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()

_MESSAGES = {
    "package_unknown": "Dieses Paket kann nicht angefragt werden.",
    "request_open_exists": "Es gibt schon eine offene Anfrage.",
    "request_not_open": "Die Anfrage ist nicht mehr offen.",
}


class RequestCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["assistant", "storage"]
    package_code: str = Field(min_length=1, max_length=80)
    quantity: int = Field(default=1, ge=1, le=pkg_requests.MAX_QUANTITY)


def _state(db: Session, user: CurrentUser) -> dict:
    return {"items": pkg_requests.list_for_tenant(db, user.current_tenant_id), "options": pkg_requests.options(db),
            "max_quantity": pkg_requests.MAX_QUANTITY}


def _error(exc: pkg_requests.RequestError) -> HTTPException:
    status = 422 if exc.code == "package_unknown" else 409
    return HTTPException(status_code=status, detail={"code": exc.code, "message": _MESSAGES.get(exc.code, exc.code), "params": {}})


@router.get("/package-requests")
def get_package_requests(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    return _state(db, user)


@router.post("/package-requests", status_code=201)
def post_package_request(payload: RequestCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    if payload.kind == "assistant":
        # Pakete «Fragen» nur mit gebuchtem Assistenten
        require_feature(user, F.ASSISTANT)
    enforce_rate_limit(f"package_request:{user.user_id}", limit=10, period_seconds=3600)
    try:
        row = pkg_requests.create(db, tenant_id=user.current_tenant_id, user_id=user.user_id, kind=payload.kind,
                              package_code=payload.package_code, quantity=payload.quantity)
    except pkg_requests.RequestError as exc:
        raise _error(exc) from exc
    audit.log(db, action="package_request.created", actor=user, tenant_id=user.current_tenant_id, entity_type="package_request",
              entity_id=row.id, details={"kind": row.kind, "package_code": row.package_code, "quantity": row.quantity})
    db.commit()
    admin_overview_service.invalidate_nav_counts()
    return _state(db, user)


@router.post("/package-requests/{request_id}/withdraw")
def withdraw_package_request(request_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    try:
        row = pkg_requests.withdraw(db, tenant_id=user.current_tenant_id, public_id=request_id)
    except pkg_requests.RequestError as exc:
        raise _error(exc) from exc
    if row is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Nicht gefunden.", "params": {}})
    audit.log(db, action="package_request.withdrawn", actor=user, tenant_id=user.current_tenant_id, entity_type="package_request",
              entity_id=row.id, details={"kind": row.kind})
    db.commit()
    admin_overview_service.invalidate_nav_counts()
    return _state(db, user)
