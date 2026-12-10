"""Klassifizierung (hocX 1.15, Paket K1): Organisationseinstellung «Protokolle dürfen trotz Bussen /
Personal- / Gesundheitsdaten intern bleiben».

Standard: solche Protokolle werden automatisch «vertraulich» (Mindeststufe aus dem Inhalt,
``services/content_access.content_minimum``). Die Organisation kann die Ausnahme einmal global
erlauben; wirksam wird sie erst je Sitzungsvorlage (``template.sensitive_content_internal``).
Einschalten schwächt den Schutz und verlangt darum frische Anmeldung und die Bestätigung im Vorgang;
jede Änderung wird auditiert. Streng vertrauliche Inhalte bleiben immer streng vertraulich.
Abschalten setzt die Ausnahme aller Vorlagen zurück. Die Oberfläche folgt mit K3.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.auth_security.action_confirm import ActionConfirmation, action_confirmation
from app.auth_security.step_up import ADMIN, require_recent_auth
from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models import Tenant
from app.models.entities import Template
from app.schemas.classification import ClassificationPolicyRead, ClassificationPolicyUpdate
from app.services import content_access, role_service
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()


def _read(tenant: Tenant) -> ClassificationPolicyRead:
    return ClassificationPolicyRead(
        levels=list(content_access.CLASSIFICATION_LEVELS),
        default_level=content_access.DEFAULT_LEVEL,
        max_stored_level=content_access.MAX_STORED_LEVEL,
        sensitive_internal_allowed=bool(tenant.classification_sensitive_internal_allowed),
    )


def _tenant(db: Session, user: CurrentUser) -> Tenant:
    tenant = db.get(Tenant, user.current_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return tenant


@router.get("/classification/policy", response_model=ClassificationPolicyRead)
def get_classification_policy(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    return _read(_tenant(db, user))


@router.put("/classification/policy", response_model=ClassificationPolicyRead)
def put_classification_policy(
    payload: ClassificationPolicyUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("tenant.security_policy")),
):
    require_permission(user, P.SETTINGS_MANAGE)
    require_recent_auth(user, kind=ADMIN, action="tenant.classification_policy")
    tenant = _tenant(db, user)
    before = bool(tenant.classification_sensitive_internal_allowed)
    # Ausnahme erlauben = weniger Schutz: Bestätigung im Vorgang (wie MFA-Pflicht abschalten)
    if payload.sensitive_internal_allowed and not before:
        # Nur wer selbst «vertraulich» sieht, erlaubt das Senken vertraulicher Protokolle
        role_service.ensure_clearance(user, content_access.CONFIDENTIAL)
    confirmation.require(user, skip=before or not payload.sensitive_internal_allowed)
    tenant.classification_sensitive_internal_allowed = payload.sensitive_internal_allowed
    reset_templates: list[int] = []
    if before and not payload.sensitive_internal_allowed:
        # Abschalten setzt die Ausnahme aller Vorlagen zurück - ein späteres Wiedereinschalten
        # aktiviert keine alten Ausnahmen still (Security-Review K1)
        reset_templates = list(db.scalars(
            update(Template).where(Template.tenant_id == tenant.id, Template.sensitive_content_internal.is_(True))
            .values(sensitive_content_internal=False).returning(Template.id)
        ))
    db.commit()
    if before != payload.sensitive_internal_allowed:
        audit.log(db, action="tenant.classification_policy_updated", actor=user, entity_type="tenant", entity_id=tenant.id,
                  details={"sensitive_internal_allowed": payload.sensitive_internal_allowed, "templates_reset": len(reset_templates)})
    return _read(tenant)
