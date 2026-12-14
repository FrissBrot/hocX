"""KI-Assistent A1 (Hilfe zu hocX) in der Haupt-App.

- ``GET /assistant/status``: kann die Person fragen (ohne Recht: nur «nein», kein Grund ausser dem
  eigenen fehlenden Recht).
- ``POST /assistant/ask``: Frage stellen (Recht ``assistant.use``, Feature ``assistant``, Opt-in der
  Organisation, Plattform verfügbar, Limit je Person). Antwort ohne Organisationsdaten.
- ``POST /assistant/feedback``: Daumen ohne Kommentar für eine eigene Frage.
- ``GET/PUT /assistant/tenant``: Opt-in der Organisation (Recht settings.manage).

Fragen und Antworten werden nie gespeichert oder geloggt (app/assistant/service.py).
"""
from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy.orm import Session

from app.assistant import credits, provider, service, settings_service
from app.auth_security.step_up import ADMIN, require_recent_auth
from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.services.audit_service import AuditService

router = APIRouter()
audit = AuditService()

# Obergrenze der Plattform-Einstellung (assistant_platform.max_question_chars <= 4000); die
# eigentliche Grenze prüft der Dienst und lehnt mit Meldung ab statt zu kürzen.
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Area = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{0,31}$")]


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Question
    # Bereich der Seite (z. B. «todos»), nie der Pfad mit IDs
    area: Area = "other"
    locale: Literal["de", "en", "fr", "it"] = "de"


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: uuid.UUID
    value: Literal[-1, 1]


class TenantUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    acknowledged: bool = False


def _status(db: Session, user: CurrentUser) -> dict:
    platform = settings_service.platform(db)
    reason = settings_service.availability_reason(db, user, platform)
    return {"available": reason is None, "reason": reason, "max_question_chars": platform.max_question_chars}


@router.get("/assistant/status")
def get_assistant_status(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if not user.can(P.ASSISTANT_USE):
        return {"available": False, "reason": "permission_missing", "max_question_chars": 0}
    return _status(db, user)


def _unavailable(reason: str) -> HTTPException:
    return HTTPException(status_code=403, detail={"code": "assistant_unavailable", "message": "Der Assistent ist nicht verfügbar.",
                                                  "params": {"reason": reason}})


@router.post("/assistant/ask")
def ask_assistant(payload: AskRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.ASSISTANT_USE)
    try:
        result = service.ask(db, user, question=payload.question, area=payload.area, locale=payload.locale)
    except service.AssistantUnavailable as exc:
        raise _unavailable(exc.reason) from None
    except service.QuotaExhausted as exc:
        # Kontingent leer und Tageslimit für Hilfe-Fragen erreicht (B1); kein Modellaufruf
        raise HTTPException(status_code=429, detail={"code": "assistant_quota_exhausted", "message": "Kontingent aufgebraucht.",
                                                     "params": {"reason": exc.reason}}) from None
    except service.QuestionInvalid as exc:
        raise HTTPException(status_code=422, detail={"code": f"assistant_question_{exc.code}", "message": "Frage ungültig.",
                                                     "params": {}}) from None
    except provider.ProviderError as exc:
        # 424 statt 502/504 (Traefik ersetzt diese durch die Wartungsseite, cloud_import/http.py)
        raise HTTPException(status_code=424, detail={"code": "assistant_provider_failed", "message": "Der Assistent antwortet gerade nicht.",
                                                     "params": {"reason": exc.code}}) from exc
    db.commit()
    return {
        "kind": result.kind, "question_id": str(result.question_id) if result.question_id else None, "language": result.language,
        "text": result.text, "sources": result.sources, "target": result.target, "access": result.access,
        "suggestions": result.suggestions, "notice": result.notice,
    }


@router.post("/assistant/feedback", status_code=204)
def post_assistant_feedback(payload: FeedbackRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.ASSISTANT_USE)
    if not service.record_feedback(db, user, payload.question_id, payload.value):
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Nicht gefunden.", "params": {}})
    db.commit()


def _tenant(db: Session, user: CurrentUser) -> dict:
    platform = settings_service.platform(db)
    row = settings_service.tenant_row(db, user.current_tenant_id)
    return {
        "enabled": bool(row and row.enabled),
        "offer_reason": settings_service.offer_reason(db, user, platform),
        "paused": platform.paused,
        "provider": provider.provider_label(),
        # B1: Verbrauch und Rest in «Fragen» (nur lesend, keine Aufschlüsselung je Person)
        "usage": credits.tenant_usage(db, user.current_tenant_id),
        "tariffs": {stage: getattr(platform.models, stage).tariff for stage in settings_service.TARIFF_STAGES},
        "help_per_day": platform.help_per_day,
    }


@router.get("/assistant/tenant")
def get_assistant_tenant(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    return _tenant(db, user)


@router.put("/assistant/tenant")
def put_assistant_tenant(payload: TenantUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    # Ausschalten geht immer (auch ohne gebuchte Funktion), Einschalten nur mit Funktion
    if payload.enabled:
        require_feature(user, F.ASSISTANT)
    row = settings_service.tenant_row(db, user.current_tenant_id)
    was_enabled = bool(row and row.enabled)
    if payload.enabled and not was_enabled:
        reason = settings_service.offer_reason(db, user)
        if reason is not None:
            raise _unavailable(reason)
        if not payload.acknowledged:
            raise HTTPException(status_code=422, detail={"code": "assistant_ack_required", "message": "Hinweis bestätigen", "params": {}})
        # Einschalten schickt künftig Fragen an einen externen Anbieter: frische Anmeldung wie bei
        # anderen Freigaben nach aussen
        require_recent_auth(user, kind=ADMIN, action="assistant.tenant_enable")
    settings_service.set_tenant_enabled(db, user.current_tenant_id, payload.enabled, actor_user_id=user.user_id)
    audit.log(db, action="assistant.tenant_updated", actor=user, tenant_id=user.current_tenant_id, entity_type="assistant_tenant",
              details={"enabled": payload.enabled})
    db.commit()
    return _tenant(db, user)
