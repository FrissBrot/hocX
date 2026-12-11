"""Stammdaten der Organisation (1.15): Kontakt- und Rechnungsangaben für Dokumente.

GET/PUT ``/api/organization-details`` - immer der aktuelle Mandant des Kontos (keine ID aus der
Anfrage). Lesen und Ändern nur mit ``settings.manage`` wie das Organisationsprofil: Bank/IBAN sind
intern und erscheinen sonst nur in der Fusszeile erzeugter Dokumente. Jede Änderung landet im
audit_log, nur mit den Namen der geänderten Felder (keine Werte).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.services import organization_details_service as service
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()


@router.get("/organization-details", response_model=service.OrganizationDetailsData)
def get_organization_details(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    return service.OrganizationDetailsData.model_validate(service.details_dict(service.get_details(db, user.current_tenant_id)))


@router.put("/organization-details", response_model=service.OrganizationDetailsData)
def update_organization_details(body: service.OrganizationDetailsData, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    try:
        row, changed = service.update_details(db, user.current_tenant_id, body, user_id=user.user_id)
    except service.OrganizationDetailsError as exc:
        db.rollback()
        # Kuratierter Fehler mit Feld und Code (Frontend übersetzt organizationDetails.errors.<code>)
        raise HTTPException(status_code=422, detail={"code": exc.code, "field": exc.field}) from exc
    if changed:
        audit.log(db, action="tenant.organization_details_changed", actor=user, tenant_id=user.current_tenant_id, details={"fields": changed}, commit=False)
    db.commit()
    return service.OrganizationDetailsData.model_validate(service.details_dict(row))
