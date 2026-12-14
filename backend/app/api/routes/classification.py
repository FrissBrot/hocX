"""Klassifizierung (hocX 1.15, Paket K1): Organisationseinstellung «Protokolle dürfen trotz Bussen /
Personal- / Gesundheitsdaten intern bleiben».

Standard: solche Protokolle werden automatisch «vertraulich» (Mindeststufe aus dem Inhalt,
``services/content_access.content_minimum``). Die Organisation kann die Ausnahme einmal global
erlauben; wirksam wird sie erst je Sitzungsvorlage (``template.sensitive_content_internal``).
Einschalten schwächt den Schutz und verlangt darum frische Anmeldung und die Bestätigung im Vorgang;
jede Änderung wird auditiert. Streng vertrauliche Inhalte bleiben immer streng vertraulich.
Abschalten setzt die Ausnahme aller Vorlagen zurück.

Paket K3 (Protokoll und PDF):

- ``GET /protocols/{id}/classification``: Stufe, Mindeststufe, Gründe aus dem Inhalt - wer das
  Protokoll lesen darf.
- ``PUT /protocols/{id}/classification``: gewählte Stufe eines offenen Protokolls ändern
  (meetings.edit, Protokoll lesbar). Herabstufen zusätzlich: Sitzung mit MFA-Nachweis, frische
  Bestätigung mit dem zweiten Faktor (Step-up), Begründung; alles auditiert. Nie über die eigene
  Clearance (services/protocol_classification.change).
- ``GET /classification/deviations``: Übersicht «Klassifizierungs-Abweichungen» (settings.manage),
  nur Protokolle, die die Person lesen darf.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.auth_security.action_confirm import ActionConfirmation, action_confirmation
from app.auth_security.step_up import ADMIN, require_recent_auth
from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models import Tenant
from app.models.entities import Protocol, Template
from app.schemas.classification import (
    ClassificationDeviationRead,
    ClassificationPolicyRead,
    ClassificationPolicyUpdate,
    ProtocolClassificationRead,
    PublicationRead,
    PublicationRequest,
    ProtocolClassificationUpdate,
)
from app.services import classification_change, content_access, protocol_classification, public_id_service, publication, role_service
from app.services.access_service import AccessService
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()
access_service = AccessService()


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


def _readable_protocol(db: Session, user: CurrentUser, protocol_id: uuid.UUID) -> Protocol:
    protocol = public_id_service.get_by_public_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
    if protocol is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Protocol not found")
    # 404 wie unbekannt: wer das Protokoll (Stufe, Kreis, Entwurf) nicht liest, erfährt nichts
    access_service.ensure_can_read_protocol(db, user, protocol.id)
    return protocol


def _info(db: Session, user: CurrentUser, protocol: Protocol) -> ProtocolClassificationRead:
    info = protocol_classification.info(db, user, protocol)
    return ProtocolClassificationRead(**info.__dict__)


@router.get("/protocols/{protocol_id}/classification", response_model=ProtocolClassificationRead)
def get_protocol_classification(protocol_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_READ)
    return _info(db, user, _readable_protocol(db, user, protocol_id))


@router.put("/protocols/{protocol_id}/classification", response_model=ProtocolClassificationRead)
def put_protocol_classification(
    protocol_id: uuid.UUID,
    payload: ProtocolClassificationUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    protocol = _readable_protocol(db, user, protocol_id)
    lowering = payload.classification < int(protocol.classification)
    if lowering:
        # Herabstufen: Begründung, Sitzung mit MFA-Nachweis, Step-up - eine Regel für alle Arten (K8)
        classification_change.ensure_lowering_allowed(user, action="protocol.classification_lower", reason=payload.reason)
    # Zeile sperren bis zum Commit: ein gleichzeitiger Abschluss ändert sonst die Stufe eines
    # gerade abgeschlossenen Protokolls (Vermerk im PDF stimmte nicht mehr)
    db.execute(select(Protocol).where(Protocol.id == protocol.id).with_for_update().execution_options(populate_existing=True))
    try:
        before, after = protocol_classification.change(db, user, protocol, payload.classification, reason=payload.reason)
    except protocol_classification.ClassificationChangeError as exc:
        # change() prüft vor jeder Änderung - nichts zurückzurollen
        raise HTTPException(status_code=exc.status, detail={"code": exc.code, "message": exc.code}) from exc
    if before != after:
        audit.log(
            db, action=classification_change.audit_action("protocol", lowering), actor=user,
            entity_type="protocol", entity_id=protocol.id,
            details=classification_change.audit_details(before, after, lowering=lowering, reason=payload.reason),
            commit=False,
        )
    db.commit()
    db.refresh(protocol)
    return _info(db, user, protocol)


def _locked_protocol(db: Session, user: CurrentUser, protocol_id: uuid.UUID) -> Protocol:
    protocol = _readable_protocol(db, user, protocol_id)
    db.execute(select(Protocol).where(Protocol.id == protocol.id).with_for_update().execution_options(populate_existing=True))
    return protocol


@router.post("/protocols/{protocol_id}/publication", response_model=PublicationRead)
def publish_protocol(
    protocol_id: uuid.UUID, payload: PublicationRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Protokoll veröffentlichen (K9): Stufe «öffentlich» + ``published_at`` - die Schnittstelle für
    ein späteres hocX CMS. meetings.edit und sharing.public; Regeln in ``services/publication.py``.
    Abgeschlossene Protokolle bekommen eine neue PDF-Fassung mit Vermerk «Öffentlich» (K9-Zusatz)."""
    require_permission(user, P.MEETINGS_EDIT)
    require_permission(user, P.SHARING_PUBLIC)
    protocol = _locked_protocol(db, user, protocol_id)
    changed = publication.publish(db, user, "protocol", [protocol], reason=payload.reason)
    if changed and protocol.status == protocol_classification.FINAL_PROTOCOL_STATUS:
        # Abgeschlossen (K9-Zusatz): neue PDF-Fassung mit Vermerk «Öffentlich» als Auftrag für den
        # job-worker; enqueue committet Veröffentlichung und Auftrag gemeinsam
        from app.services import document_render_jobs

        document_render_jobs.enqueue_protocol_pdf(db, protocol=protocol, after_change=True)
    db.commit()
    db.refresh(protocol)
    return PublicationRead(**publication.state(protocol).__dict__)


@router.delete("/protocols/{protocol_id}/publication", response_model=PublicationRead)
def withdraw_protocol(protocol_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Veröffentlichung zurückziehen (K9): leert ``published_at``; die Stufe bleibt."""
    require_permission(user, P.MEETINGS_EDIT)
    protocol = _locked_protocol(db, user, protocol_id)
    publication.withdraw(db, user, "protocol", [protocol])
    db.commit()
    db.refresh(protocol)
    return PublicationRead(**publication.state(protocol).__dict__)


@router.get("/classification/deviations", response_model=list[ClassificationDeviationRead])
def get_classification_deviations(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    tenant = _tenant(db, user)
    visible = access_service.protocol_visibility(db, user)
    template_exception = dict(db.execute(
        select(Template.id, Template.sensitive_content_internal).where(Template.tenant_id == tenant.id)
    ).all())
    result = []
    for protocol in protocol_classification.deviations(db, tenant.id):
        if not visible(protocol):
            continue
        if not protocol.classification_auto:
            cause = "legacy"
        elif tenant.classification_sensitive_internal_allowed and template_exception.get(protocol.template_id):
            cause = "exception"
        else:
            cause = "lowered"
        result.append(ClassificationDeviationRead(
            protocol_id=protocol.public_id,
            protocol_number=protocol.protocol_number,
            title=protocol.title,
            protocol_date=protocol.protocol_date,
            level=content_access.effective_level(protocol.classification, protocol.classification_min),
            content_level=int(protocol.classification_content),
            cause=cause,
        ))
    return result
