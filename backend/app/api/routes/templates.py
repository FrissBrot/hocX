import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy import select

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.features_generated import F
from app.core.permissions import P
from app.services.list_classification import max_level as list_max_level
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.core.db import get_db
from app.api.routes.protocol_elements import broadcast_template_block_config
from app.models.entities import CycleConfig, ElementDefinition, Template, TemplateElement
from app.schemas.template import (
    ElementDefinitionCreate,
    ElementDefinitionRead,
    ElementDefinitionUpdate,
    TemplateCreate,
    TemplateDuplicateRequest,
    TemplateElementBehaviorUpdate,
    TemplateElementCreate,
    TemplateElementRead,
    TemplateElementUpdate,
    TemplateRead,
    TemplateUpdate,
)
from app.core.swiss_date import swiss_today
from app.schemas.fines import TemplateFineTariffRead, TemplateFineTariffUpdate
from app.services import fine_account_guard
from app.auth_security.action_confirm import ActionConfirmation, action_confirmation
from app.auth_security.step_up import ADMIN, MFA, require_recent_auth
from app.services import circle_source_matrix, content_access, fine_tariff_service, public_id_service, role_service
from app.services.audit_service import AuditService
from app.services.element_definition_service import ElementDefinitionService, FineListPermissionError
from app.services.access_service import AccessService
from app.services.template_element_service import TemplateElementService
from app.services.protocol_service import ProtocolService
from app.services.template_patterns import DEFAULT_PROTOCOL_NUMBER_PATTERN, DEFAULT_TITLE_PATTERN, PLACEHOLDERS, unknown_placeholders
from app.services.template_service import TemplateService
from app.services.setup import template_presets
from app.schemas.base import reject_nul_characters

router = APIRouter()
service = TemplateService()
audit = AuditService()
element_definition_service = ElementDefinitionService()
template_element_service = TemplateElementService()
access_service = AccessService()


def _get_template_or_404(db: Session, template_id: uuid.UUID, user: CurrentUser) -> Template:
    template = public_id_service.get_by_public_id(db, Template, template_id, tenant_id=user.current_tenant_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    return template


def _get_readable_template_or_404(db: Session, template_id: uuid.UUID, user: CurrentUser) -> Template:
    """Lesen: nicht zugewiesene Vorlagen antworten wie nicht vorhandene mit 404 (kein
    Existenz-Orakel für eingeschränkte Leser, Audit 07 C14 - vorher 403)."""
    template = _get_template_or_404(db, template_id, user)
    if not access_service.can_read_template(db, user, template.id):
        raise HTTPException(status_code=404, detail="Template not found")
    return template


def _get_element_definition_or_404(db: Session, element_definition_id: uuid.UUID, user: CurrentUser) -> ElementDefinition:
    definition = public_id_service.get_by_public_id(db, ElementDefinition, element_definition_id, tenant_id=user.current_tenant_id)
    if definition is None:
        raise HTTPException(status_code=404, detail="Element definition not found")
    return definition


def _reject_unknown_placeholders(values: dict[str, str | None], stored: Template | None = None) -> None:
    """422, wenn ein neu gesetztes Muster einen Platzhalter enthält, den hocX nicht kennt (sonst
    stünde er wörtlich in Nummer oder Titel). Unverändert gespeicherte Altwerte bleiben erlaubt,
    damit Speichern anderer Felder nicht an einem alten Muster scheitert (keine Migration)."""
    for field, value in values.items():
        if stored is not None and value == getattr(stored, field):
            continue
        unknown = unknown_placeholders(value)
        if unknown:
            raise HTTPException(
                status_code=422,
                detail={"code": "unknown_placeholder", "field": field, "token": unknown[0]["token"],
                        "suggestion": unknown[0]["suggestion"],
                        "message": f"Unbekannter Platzhalter {unknown[0]['token']}"},
            )


@router.get("/templates", response_model=list[TemplateRead])
def list_templates(
    q: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_READ)
    return service.list_templates(
        db,
        tenant_id=user.current_tenant_id,
        query=q,
        status=status_filter,
        user_id=user.user_id,
        restrict_to_assigned=access_service.is_restricted_reader(db, user),
    )


@router.post("/templates", response_model=TemplateRead, status_code=status.HTTP_201_CREATED)
def create_template(
    payload: TemplateCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_MANAGE)
    _reject_unknown_placeholders({"protocol_number_pattern": payload.protocol_number_pattern, "title_pattern": payload.title_pattern})
    try:
        return service.create_template(db, payload, tenant_id=user.current_tenant_id, created_by=user.user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Template could not be created") from exc


class TemplatePresetCreate(BaseModel):
    """Vorlage aus einem Preset (Einrichtung 1.11, E3). Ohne Zyklus: Hauptzyklus des Mandanten."""

    name: str | None = Field(default=None, max_length=200)
    cycle_config_id: uuid.UUID | None = None

    @field_validator("name")
    @classmethod
    def _no_nul(cls, value: str | None) -> str | None:
        return reject_nul_characters(value)


@router.post("/templates/presets/{preset}", response_model=TemplateRead, status_code=status.HTTP_201_CREATED)
def create_template_from_preset(
    payload: TemplatePresetCreate,
    preset: Literal["leitersitzung", "vorstand", "gv", "leer"],
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Sitzungsvorlage mit typischen Traktanden anlegen (Leitersitzung, Vorstand, GV, leer)."""
    require_permission(user, P.TEMPLATES_MANAGE)
    require_permission(user, P.TEMPLATES_EDIT)
    cycle_id = None
    if payload.cycle_config_id is not None:
        cycle_id = public_id_service.resolve_internal_id(db, CycleConfig, payload.cycle_config_id, tenant_id=user.current_tenant_id)
        if cycle_id is None:
            raise HTTPException(status_code=404, detail="Cycle config not found")
    try:
        template = template_presets.create_from_preset(
            db, preset, tenant_id=user.current_tenant_id, created_by=user.user_id, name=payload.name, cycle_config_id=cycle_id,
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Template could not be created") from exc
    audit.log(db, action="template.created_from_preset", actor=user, entity_type="template", entity_id=template.id, details={"preset": preset})
    return template


class TemplatePatternPreview(BaseModel):
    """Vorschau im Vorlagen-Dialog (1.16). ``protocol_number``/``title``: was die übergebenen
    Muster für das nächste Protokoll ergeben (None bei leerem Muster). ``suggested_*``: das
    Standardmuster «Pro Zyklus» für neue Vorlagen und was es hier ergäbe (Knopf «Übernehmen»).
    ``sensitive_internal_allowed``: erlaubt die Organisation die Ausnahme «trotzdem intern»?
    (Der Dialog sperrt sonst den Schalter, statt erst beim Speichern zu scheitern.)"""

    protocol_date: date
    protocol_number: str | None = None
    title: str | None = None
    suggested_protocol_number_pattern: str
    suggested_title_pattern: str
    suggested_protocol_number: str | None = None
    suggested_title: str | None = None
    sensitive_internal_allowed: bool
    # Beispielwert je Platzhalter (Schlüssel ohne Klammern, z. B. "n_cycle": "3")
    placeholders: dict[str, str] = Field(default_factory=dict)
    # Unbekannte Platzhalter je Feld mit Vorschlag (der Dialog markiert das Feld sofort)
    unknown_protocol_number_placeholders: list[dict[str, str | None]] = Field(default_factory=list)
    unknown_title_placeholders: list[dict[str, str | None]] = Field(default_factory=list)


@router.get("/templates/pattern-preview", response_model=TemplatePatternPreview)
def preview_template_patterns(
    template_id: uuid.UUID | None = None,
    name: str | None = Query(default=None, max_length=200),
    cycle_config_id: uuid.UUID | None = None,
    protocol_number_pattern: str | None = Query(default=None, max_length=500),
    title_pattern: str | None = Query(default=None, max_length=500),
    protocol_date: date | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Vorschau der Muster im Vorlagen-Dialog, nur lesend (GET, kein Schreiben, keine Sperre).

    Die Zähler kommen aus den Protokollen der Vorlage ``template_id`` (ohne: neue Vorlage, alles
    ab 1). Die übrigen Parameter sind die noch ungespeicherten Werte im Dialog: ``name`` für
    ``{vorlage}`` (Standard: gespeicherter Name), ``cycle_config_id`` für den Zyklus (fehlt er,
    rechnet die Vorschau ohne Zyklus, also im Kalenderjahr). Alles ist auf den Mandanten des
    Aufrufers beschränkt; fremde Vorlagen und Zyklen antworten mit 404."""
    require_permission(user, P.TEMPLATES_MANAGE)
    template = _get_template_or_404(db, template_id, user) if template_id is not None else None
    cycle_id = None
    if cycle_config_id is not None:
        cycle_id = public_id_service.resolve_internal_id(db, CycleConfig, cycle_config_id, tenant_id=user.current_tenant_id)
        if cycle_id is None:
            raise HTTPException(status_code=404, detail="Cycle config not found")
    day = protocol_date or swiss_today()  # nicht date.today(): UTC liegt 00:00-02:00 Schweizer Zeit noch beim Vortag
    rendered = ProtocolService().preview_patterns(
        db,
        tenant_id=user.current_tenant_id,
        template=template,
        template_name=(name if name is not None else (template.name if template else "")),
        patterns={
            "protocol_number": protocol_number_pattern,
            "title": title_pattern,
            "suggested_protocol_number": DEFAULT_PROTOCOL_NUMBER_PATTERN,
            "suggested_title": DEFAULT_TITLE_PATTERN,
            **{f"placeholder:{token}": f"[{token}]" for token in PLACEHOLDERS},
        },
        protocol_date=day,
        cycle_config_id=cycle_id,
    )
    placeholders = {key.removeprefix("placeholder:"): rendered.pop(key) or "" for key in list(rendered) if key.startswith("placeholder:")}
    return TemplatePatternPreview(
        protocol_date=day,
        placeholders=placeholders,
        unknown_protocol_number_placeholders=unknown_placeholders(protocol_number_pattern),
        unknown_title_placeholders=unknown_placeholders(title_pattern),
        suggested_protocol_number_pattern=DEFAULT_PROTOCOL_NUMBER_PATTERN,
        suggested_title_pattern=DEFAULT_TITLE_PATTERN,
        sensitive_internal_allowed=content_access.tenant_allows_sensitive_internal(db, user.current_tenant_id),
        **rendered,
    )


@router.get("/templates/{template_id}", response_model=TemplateRead)
def get_template(template_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_READ)
    template = _get_readable_template_or_404(db, template_id, user)
    return template


@router.patch("/templates/{template_id}", response_model=TemplateRead)
def patch_template(
    template_id: uuid.UUID,
    payload: TemplateUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("tenant.security_policy")),
):
    require_permission(user, P.TEMPLATES_MANAGE)
    existing = _get_template_or_404(db, template_id, user)
    _reject_unknown_placeholders(
        {field: getattr(payload, field) for field in ("protocol_number_pattern", "title_pattern") if field in payload.model_fields_set},
        stored=existing,
    )
    exception_before = bool(existing.sensitive_content_internal)
    exception_after = payload.sensitive_content_internal if "sensitive_content_internal" in payload.model_fields_set else None
    if exception_after is None and "sensitive_content_internal" in payload.model_fields_set:
        raise HTTPException(status_code=400, detail="sensitive_content_internal must be true or false")
    # Klassifizierung (1.15): die Ausnahme je Vorlage nur, wenn die Organisation sie erlaubt
    if exception_after and not exception_before and not content_access.tenant_allows_sensitive_internal(db, user.current_tenant_id):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "classification_exception_not_allowed",
                    "message": "Die Organisation erlaubt nicht, dass Protokolle trotz Bussen, Personal- oder Gesundheitsdaten intern bleiben."},
        )
    if exception_after and not exception_before:
        # Ausnahme einschalten senkt künftig die Stufe vertraulicher Protokolle: nur wer selbst
        # «vertraulich» sieht, mit frischer Anmeldung und Bestätigung im Vorgang (Security-Review K1)
        role_service.ensure_clearance(user, content_access.CONFIDENTIAL)
        require_recent_auth(user, kind=ADMIN, action="template.classification_exception")
        confirmation.require(user)
    level_before = int(existing.classification)
    level_after = payload.classification if "classification" in payload.model_fields_set else None
    if "classification" in payload.model_fields_set and level_after is None:
        raise HTTPException(status_code=400, detail="classification must be 1 or 2")
    if level_after is not None and level_after != level_before:
        # Standardstufe neuer Protokolle (K3): nur wer beide Stufen selbst sieht; tiefer setzen ist
        # ein Herabstufen künftiger Protokolle - frische Bestätigung wie bei der Ausnahme
        role_service.ensure_clearance(user, max(level_before, level_after))
        if level_after < level_before:
            # wie beim Herabstufen eines Protokolls: Sitzung mit MFA-Nachweis und frische Bestätigung
            if not user.mfa_verified:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "classification_mfa_required", "message": "Herabstufen nur mit zweitem Faktor"},
                )
            require_recent_auth(user, kind=MFA, action="template.classification_lower")
    try:
        template = service.update_template(db, existing.id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Template could not be updated") from exc
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    if exception_after is not None and exception_after != exception_before:
        audit.log(db, action="template.classification_exception_updated", actor=user, entity_type="template", entity_id=template.id,
                  details={"sensitive_content_internal": exception_after})
    if level_after is not None and level_after != level_before:
        audit.log(db, action="template.classification_updated", actor=user, entity_type="template", entity_id=template.id,
                  details={"from": level_before, "to": level_after})
    return template


@router.post("/templates/{template_id}/duplicate", response_model=TemplateRead, status_code=status.HTTP_201_CREATED)
def duplicate_template(
    template_id: uuid.UUID,
    payload: TemplateDuplicateRequest,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_MANAGE)
    existing = _get_template_or_404(db, template_id, user)
    try:
        duplicate = service.duplicate_template(db, existing.id, new_name=payload.name, created_by=user.user_id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Template could not be duplicated") from exc
    if duplicate is None:
        raise HTTPException(status_code=404, detail="Template not found")
    return duplicate


@router.delete("/templates/{template_id}", response_model=dict[str, str])
def delete_template(
    template_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_MANAGE)
    existing = _get_template_or_404(db, template_id, user)
    # Lesekreise aus Matrizen (1.17, L4): gebundene Vorlage erst nach dem Lösen der Bindung
    circle_source_matrix.ensure_template_unbound(db, user.current_tenant_id, existing.id)
    try:
        deleted = service.delete_template(db, existing.id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Template could not be deleted") from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Template not found")
    return {"message": "Template deleted"}


@router.get("/templates/{template_id}/fine-tariff", response_model=TemplateFineTariffRead)
def get_template_fine_tariff(template_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Bussentarif der Vorlage (eigener oder Mandantentarif, FAR-002). Bussen aus
    (core/fines_switch.py): 403 fines_disabled."""
    require_permission(user, P.TEMPLATES_MANAGE)
    require_feature(user, "finance")
    require_feature(user, F.FINES, write=False)
    template = _get_template_or_404(db, template_id, user)
    return fine_tariff_service.read_template_tariff(db, template)


@router.put("/templates/{template_id}/fine-tariff", response_model=TemplateFineTariffRead)
def update_template_fine_tariff(
    template_id: uuid.UUID,
    payload: TemplateFineTariffUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_MANAGE)
    require_feature(user, "finance")
    # Tarif-Override je Vorlage ändern: nur mit wirksamen Bussen (sonst 403 fines_disabled)
    require_feature(user, F.FINES)
    template = _get_template_or_404(db, template_id, user)
    try:
        result = fine_tariff_service.update_template_tariff(db, template, payload)
    except fine_account_guard.ForeignCurrencyAccountError as exc:
        # Vor jeder Änderung geprüft: nichts zurückzurollen
        raise HTTPException(status_code=422, detail={"code": exc.code, "message": str(exc)}) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    audit.log(
        db, action="template.fine_tariff_updated", actor=user, entity_type="template", entity_id=template.id,
        details={"override": result.override, "amount_late": float(result.amount_late), "amount_absent": float(result.amount_absent)},
    )
    return result


@router.get("/templates/{template_id}/elements", response_model=list[TemplateElementRead])
def list_template_elements(
    template_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_READ)
    template = _get_readable_template_or_404(db, template_id, user)
    return template_element_service.list_template_elements(db, template.id)


@router.post("/templates/{template_id}/elements", response_model=TemplateElementRead, status_code=status.HTTP_201_CREATED)
def create_template_element(
    template_id: uuid.UUID,
    payload: TemplateElementCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_EDIT)
    template = _get_template_or_404(db, template_id, user)
    try:
        return template_element_service.create_template_element(
            db, template.id, payload, can_configure_fines=_can_configure_fines(user), list_max_level=list_max_level(user),
        )
    except FineListPermissionError as exc:
        # Geprüft wird vor jedem Schreiben: nichts zurückzurollen
        raise _fine_list_forbidden(exc) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Template element could not be created") from exc


def _ensure_template_element_in_tenant(db: Session, user: CurrentUser, template_element_id: uuid.UUID) -> int:
    """Same tenant check create_template_element/list_template_elements above already do via
    their template_id path param - here the id in the path is the *element's* id, so we have
    to resolve its owning template ourselves before allowing a write. 404 (not 403) on
    mismatch, matching this file's existing convention of not confirming a foreign id exists.
    Returns the element's internal id for the caller to use."""
    entity = public_id_service.get_by_public_id(db, TemplateElement, template_element_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Template element not found")
    template = service.get_template(db, entity.template_id)
    if template is None or template.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=404, detail="Template element not found")
    return entity.id


@router.patch("/template-elements/{template_element_id}", response_model=TemplateElementRead)
def patch_template_element(
    template_element_id: uuid.UUID,
    payload: TemplateElementUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_EDIT)
    internal_id = _ensure_template_element_in_tenant(db, user, template_element_id)
    try:
        template_element = template_element_service.update_template_element(db, internal_id, payload, list_max_level=list_max_level(user))
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Template element could not be updated") from exc
    if template_element is None:
        raise HTTPException(status_code=404, detail="Template element not found")
    return template_element


@router.patch("/template-elements/{template_element_id}/behavior", response_model=TemplateElementRead)
def patch_template_element_behavior(
    template_element_id: uuid.UUID,
    payload: TemplateElementBehaviorUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_EDIT)
    internal_id = _ensure_template_element_in_tenant(db, user, template_element_id)
    try:
        template_element = template_element_service.update_block_behavior(db, internal_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Behavior could not be updated") from exc
    if template_element is None:
        raise HTTPException(status_code=404, detail="Template element not found")
    return template_element


@router.post("/template-elements/{template_element_id}/detach", response_model=TemplateElementRead)
def detach_template_element(
    template_element_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """«Nur in dieser Vorlage ändern»: das Traktandum bekommt eine eigene Kopie seines Inhalts."""
    require_permission(user, P.TEMPLATES_EDIT)
    internal_id = _ensure_template_element_in_tenant(db, user, template_element_id)
    try:
        template_element = template_element_service.detach_definition(db, internal_id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Template element could not be detached") from exc
    if template_element is None:
        raise HTTPException(status_code=404, detail="Template element not found")
    audit.log(db, action="template_element.detach", actor=user, entity_type="template_element", entity_id=internal_id)
    return template_element


@router.delete("/template-elements/{template_element_id}", response_model=dict[str, str])
def delete_template_element(
    template_element_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_EDIT)
    internal_id = _ensure_template_element_in_tenant(db, user, template_element_id)
    circle_source_matrix.ensure_template_element_unbound(db, user.current_tenant_id, internal_id)
    deleted = template_element_service.delete_template_element(db, internal_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Template element not found")
    return {"message": "Template element deleted"}


@router.get("/element-definitions", response_model=list[ElementDefinitionRead])
def list_element_definitions(
    library: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """``library=true``: nur die wiederverwendbaren Bausteine (ohne Einzelstücke von Vorlagen)."""
    require_permission(user, P.MEETINGS_READ)
    return element_definition_service.list_element_definitions(db, tenant_id=user.current_tenant_id, library_only=library)


@router.get("/element-definitions/{element_definition_id}", response_model=ElementDefinitionRead)
def get_element_definition(
    element_definition_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_READ)
    definition = _get_element_definition_or_404(db, element_definition_id, user)
    return element_definition_service.get_element_definition(db, definition.id)


def _can_configure_fines(user: CurrentUser) -> bool:
    """Bussenliste anlegen/einstellen: Finanzen lesen und Bussen wirksam (Abo + Organisations-
    schalter, core/fines_switch.py). Bestehende, unveränderte Bussenlisten bleiben erlaubt."""
    return user.can(P.FINANCES_READ) and user.has_feature(F.FINES)


def _fine_list_forbidden(exc: FineListPermissionError) -> HTTPException:
    """Bussenliste ohne Finanzzugriff: erwartete Ablehnung mit stabilem Code fürs Frontend."""
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": "fine_list_requires_finance", "message": "Eine Bussenliste anlegen oder einstellen darf nur, wer Zugriff auf die Finanzen hat."},
    )


def _check_people_blocks(db: Session, user: CurrentUser, blocks, stored=None) -> None:
    """Block «Personen anzeigen» (1.17, P4): nur Einstellungen, die die Person selbst wählen dürfte
    (Kontaktspalten nur mit Kontaktdaten-Recht, Kreise nur mit Kreis-Recht, sichtbare Profil-Listen)."""
    from app.services import people_block_service

    try:
        people_block_service.check_template_blocks(db, user, blocks, stored)
    except people_block_service.PeopleBlockError as exc:
        raise HTTPException(status_code=exc.status if exc.status == 403 else 422, detail={"code": exc.code, "message": exc.message}) from exc


@router.post("/element-definitions", response_model=ElementDefinitionRead, status_code=status.HTTP_201_CREATED)
def create_element_definition(
    payload: ElementDefinitionCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_EDIT)
    _check_people_blocks(db, user, payload.blocks)
    try:
        return element_definition_service.create_element_definition(
            db, payload, tenant_id=user.current_tenant_id, can_configure_fines=_can_configure_fines(user), list_max_level=list_max_level(user),
        )
    except FineListPermissionError as exc:
        # Geprüft wird vor jedem Schreiben: nichts zurückzurollen
        raise _fine_list_forbidden(exc) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Element definition could not be created") from exc


@router.patch("/element-definitions/{element_definition_id}", response_model=ElementDefinitionRead)
def patch_element_definition(
    element_definition_id: uuid.UUID,
    payload: ElementDefinitionUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_EDIT)
    current = _get_element_definition_or_404(db, element_definition_id, user)
    if payload.blocks is not None:
        _check_people_blocks(db, user, payload.blocks, (current.configuration_json or {}).get("blocks"))
    changed_protocol_blocks: list = []
    try:
        element_definition = element_definition_service.update_element_definition(
            db, current.id, payload, can_configure_fines=_can_configure_fines(user),
            changed_protocol_blocks=changed_protocol_blocks, list_max_level=list_max_level(user),
        )
    except FineListPermissionError as exc:
        # Geprüft wird vor jedem Schreiben: nichts zurückzurollen
        raise _fine_list_forbidden(exc) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Element definition could not be updated") from exc
    if element_definition is None:
        raise HTTPException(status_code=404, detail="Element definition not found")
    # Geplante Protokolle mit angepasster Feldanordnung «aus Termin/Pendenz» live nachziehen
    for block in changed_protocol_blocks:
        broadcast_template_block_config(db, block, user)
    return element_definition


@router.delete("/element-definitions/{element_definition_id}", response_model=dict[str, str])
def delete_element_definition(
    element_definition_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_EDIT)  # E-10: wer Bausteine anlegt, darf sie auch entfernen
    current = _get_element_definition_or_404(db, element_definition_id, user)
    try:
        deleted = element_definition_service.delete_element_definition(db, current.id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Element definition could not be deleted") from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Element definition not found")
    return {"message": "Element definition deleted"}
