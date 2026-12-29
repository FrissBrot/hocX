"""KI-Assistent A1 (Hilfe zu hocX) in der Haupt-App.

- ``GET /assistant/status``: kann die Person fragen (ohne Recht: nur «nein», kein Grund ausser dem
  eigenen fehlenden Recht).
- ``POST /assistant/ask``: Frage stellen (Recht ``assistant.use``, Feature ``assistant``, Opt-in der
  Organisation, Plattform verfügbar, Limit je Person). Antwort ohne Organisationsdaten.
- ``POST /assistant/feedback``: Daumen ohne Kommentar für eine eigene Frage.
- ``GET/PUT /assistant/tenant``: Opt-in der Organisation (Recht settings.manage).
- ``POST /assistant/ask/stream`` (A2, 1.17): wie ``ask``, aber als Server-Sent Events: feste
  Schritt-Codes mit Zahlen (nie Inhalte), am Ende das Ergebnis. Schliesst die Person den Stream
  (Abbrechen), endet die Frage nach dem laufenden Aufruf ohne Abbuchung.
- ``PUT /assistant/tenant/data`` (A2): zweites Opt-in «Fragen zu euren Daten», Bereiche, vertraulich
  mit Bestätigung je Frage (Recht settings.manage, Hinweis bestätigen, frische Anmeldung, Audit).

- ``GET /assistant/history``, ``GET/DELETE /assistant/history/{id}``, ``DELETE /assistant/history``
  (Verlauf, 1630): nur die eigenen Unterhaltungen der Person, nur wenn die Organisation einen Verlauf
  gewählt hat; beim Öffnen werden die Quellen erneut geprüft (``history.open_conversation``).
- ``PUT /assistant/tenant/history`` (1630): Verlauf der Organisation aus / 7 / 30 Tage (Recht
  settings.manage, Audit); Verkürzen oder Ausschalten löscht sofort.

Fragen und Antworten werden nie geloggt; gespeichert nur im Verlauf, wenn die Organisation ihn gewählt
hat (app/assistant/history.py).
"""
from __future__ import annotations

import asyncio
import json
import logging
import queue
import threading
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, StringConstraints
from sqlalchemy.orm import Session

from app.assistant import credits, data_service, history, provider, service, settings_service
from app.auth_security.step_up import ADMIN, require_recent_auth
from app.core.db import get_db, release_for_stream
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.services.audit_service import AuditService
from app.core.offload import run_coroutine_in_thread
from app.api.routes.events import EventFreeImportTextRequest
from app.schemas.event import EventFreeImportAiReplay, EventFreeImportAnalysis
from app.schemas.list_import import ListFromFilePreview

router = APIRouter()
audit = AuditService()
_logger = logging.getLogger("hocx.assistant")

# Obergrenze der Plattform-Einstellung (assistant_platform.max_question_chars <= 4000); die
# eigentliche Grenze prüft der Dienst und lehnt mit Meldung ab statt zu kürzen.
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
Area = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{0,31}$")]


class PageObject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["protocol", "event", "list", "project"]
    id: uuid.UUID


class AskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question: Question
    # Bereich der Seite (z. B. «todos»), nie der Pfad mit IDs
    area: Area = "other"
    locale: Literal["de", "en", "fr", "it"] = "de"
    # A2: Bestätigung «vertraulich» aus einer vorherigen Antwort (signiert, kurzlebig, an die Frage gebunden)
    confidential_token: Annotated[str, StringConstraints(pattern=r"^\d{1,12}\.\d{1,6}\.[0-9a-f]{40}$")] | None = None
    # 1.19: «Gründlicher versuchen» - Stufe L nur nach diesem ausdrücklichen Klick (nie automatisch)
    deep: bool = False
    # Verlauf (1630): Unterhaltung, zu der die Frage gehört (nur mit Verlauf der Organisation wirksam)
    conversation_id: uuid.UUID | None = None
    # 1.19 (A6): im offenen Fenster stehen schon Fragen - ohne Verlauf nutzt hocX dann das Kurzgedächtnis
    follow_up: bool = False
    # 1.20 (U2): Antwort auf eine Rückfrage «Meinst du …?» - fester Gruppen-Code, ohne neue Einordnung
    group: Literal["todos", "protocols", "events", "files", "lists", "stats", "people", "projects", "submissions", "settings",
                   "finance"] | None = None
    # 1.20 (S3): geöffnetes Objekt der Seite (nur Art und Kennung; hocX prüft die Rechte wie bei jeder Kennung)
    page_object: PageObject | None = None


class TenantHistoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    days: Literal[0, 7, 30]


class TenantDataUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    areas: list[Literal["protocols", "todos", "events", "files"]]
    confidential: bool = False
    # Finanzzahlen (1.18): Teil von Schritt 3 «vertraulich», nur zusammen mit ``confidential`` wirksam
    finance: bool = False
    acknowledged: bool = False
    confidential_acknowledged: bool = False


class FeedbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    question_id: uuid.UUID
    value: Literal[-1, 1]
    # 1.19 (QW6): fester Grund zu Daumen runter, kein Freitext
    reason: Literal["wrong", "incomplete", "nothing_found", "slow"] | None = None


class TenantImportUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    # 1.19 I5: «Bei Bedarf mit KI deuten» (None = unverändert); Einschalten nur mit bestätigtem Hinweis
    ai_enabled: bool | None = None
    ai_acknowledged: bool = False


class TenantUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool
    acknowledged: bool = False


def _status(db: Session, user: CurrentUser) -> dict:
    platform = settings_service.platform(db)
    reason = settings_service.availability_reason(db, user, platform)
    access = settings_service.data_access(db, user, platform) if reason is None else None
    data_available = access is not None and access.reason is None
    # Ziele der Importe über den Assistenten (Termine, seit 1.20 Mitglieder), je nach Recht der Person
    targets = settings_service.import_targets(db, user, platform) if reason is None else []
    importable = bool(targets)
    # Stand des Monatskontingents der Organisation für die Anzeige im Dock («noch x von y Fragen»);
    # nur Zahlen der Organisation, nichts je Person
    quota = None
    if reason is None:
        usage = credits.tenant_usage(db, user.current_tenant_id)
        quota = {"quota": usage["quota"], "remaining": usage["remaining"], "limit_reached": usage["limit_reached"],
                 "help_tariff": platform.models.S.tariff, "can_request_package": user.can(P.SETTINGS_MANAGE)}
    return {"available": reason is None, "quota": quota, "reason": reason, "max_question_chars": platform.max_question_chars,
            "data_available": data_available,
            "data_confidential": bool(data_available and access is not None and data_service.can_confirm(user, access)),
            "tariffs": {stage: getattr(platform.models, stage).tariff for stage in settings_service.TARIFF_STAGES},
            # Verlauf (1630): wirksame Frist in Tagen (0 = kein Verlauf)
            "history_days": history.retention_days(db, user.current_tenant_id, platform.history_max_days),
            # Importe über den Assistenten (1.19 I4): Datei/Text → lokaler Vorschlag, Ziele (Termine, Mitglieder)
            "import_available": importable,
            "import_targets": targets,
            # 1.19 I5: KI-Deutung von Importen möglich (Angebot je Datei in der Antwort der Deutung)
            "import_ai_available": importable and settings_service.import_ai_reason(db, user, platform, target=targets[0]) is None}


@router.get("/assistant/status")
def get_assistant_status(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    if not user.can(P.ASSISTANT_USE):
        return {"available": False, "reason": "permission_missing", "max_question_chars": 0, "data_available": False,
                "data_confidential": False, "tariffs": {}, "history_days": 0, "quota": None, "import_available": False,
                "import_targets": [], "import_ai_available": False}
    return _status(db, user)


@router.get("/assistant/my-week")
def get_assistant_my_week(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Meine Woche» (1.20, P1, A10 b): eigene Pendenzen, Abgaben, Einladungen und Termine der nächsten sieben Tage -
    ohne KI-Anbieter und ohne Kontingent, mit den Rechten der Person. Ohne Datenfragen: ``{"available": false}``."""
    from app.assistant import my_week

    require_permission(user, P.ASSISTANT_USE)
    platform = settings_service.platform(db)
    if settings_service.availability_reason(db, user, platform) is not None:
        return {"available": False}
    week = my_week.collect(db, user, platform=platform)
    return {"available": week is not None, "week": week}


def _unavailable(reason: str) -> HTTPException:
    return HTTPException(status_code=403, detail={"code": "assistant_unavailable", "message": "Der Assistent ist nicht verfügbar.",
                                                  "params": {"reason": reason}})


def _ask_error(exc: Exception) -> HTTPException | None:
    """Kuratierte Fehler einer Frage als HTTPException (gleich für JSON und Stream)."""
    if isinstance(exc, HTTPException):
        return exc
    if isinstance(exc, service.AssistantUnavailable):
        return _unavailable(exc.reason)
    if isinstance(exc, service.QuotaExhausted):
        return HTTPException(status_code=429, detail={"code": "assistant_quota_exhausted", "message": "Kontingent aufgebraucht.",
                                                      "params": {"reason": exc.reason}})
    if isinstance(exc, service.QuestionInvalid):
        return HTTPException(status_code=422, detail={"code": f"assistant_question_{exc.code}", "message": "Frage ungültig.",
                                                      "params": {}})
    if isinstance(exc, data_service.ConfidentialInvalid):
        return HTTPException(status_code=403, detail={"code": "assistant_confidential_invalid",
                                                      "message": "Die Bestätigung ist abgelaufen.", "params": {}})
    if isinstance(exc, provider.ProviderError):
        return HTTPException(status_code=424, detail={"code": "assistant_provider_failed", "message": "Der Assistent antwortet gerade nicht.",
                                                      "params": {"reason": exc.code}})
    return None


@router.post("/assistant/ask")
def ask_assistant(payload: AskRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.ASSISTANT_USE)
    try:
        result = service.ask(db, user, question=payload.question, area=payload.area, locale=payload.locale,
                             confidential_token=payload.confidential_token, conversation_id=payload.conversation_id,
                             deep=payload.deep,
                             follow_up=payload.follow_up, group=payload.group,
                             page_object=payload.page_object.model_dump() if payload.page_object else None)
    except data_service.ConfidentialInvalid as exc:
        raise _ask_error(exc) from None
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
    return result.payload()


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


def _ask_worker(tenant_id: int, user: CurrentUser, payload: AskRequest, events: queue.Queue, cancel: threading.Event) -> None:
    """Frage in eigenem Thread mit eigener, an den Mandanten gebundener Session (der Stream lebt
    länger als die Session der Anfrage). Liefert Schritte und am Ende Ergebnis oder Fehler."""
    from app.core.db import SessionLocal
    from app.core.error_log import record_system_error
    from app.core.tenant_scope import bind_tenant_scope

    def progress(step: str, group: str | None = None, count: int | None = None) -> None:
        events.put(("step", {"step": step, "group": group, "count": count}))

    db = SessionLocal()
    try:
        bind_tenant_scope(db, tenant_id)
        try:
            result = service.ask(db, user, question=payload.question, area=payload.area, locale=payload.locale,
                                 confidential_token=payload.confidential_token, deep=payload.deep, progress=progress, cancel=cancel,
                                 conversation_id=payload.conversation_id, follow_up=payload.follow_up, group=payload.group,
                                 page_object=payload.page_object.model_dump() if payload.page_object else None)
            db.commit()
            events.put(("result", result.payload()))
        except Exception as exc:  # noqa: BLE001 - kuratiert an die Person, Unerwartetes ins Fehlerprotokoll
            db.rollback()
            error = _ask_error(exc)
            if error is None:
                _logger.exception("assistant: Frage (Stream) fehlgeschlagen")
                record_system_error(db, exc=exc, tenant_id=tenant_id, actor_user_id=user.user_id)
                error = HTTPException(status_code=500, detail={"code": "internal_error", "message": "Interner Fehler.", "params": {}})
            events.put(("error", {"status": error.status_code, "detail": error.detail}))
    finally:
        db.close()
        events.put(None)


@router.post("/assistant/ask/stream")
def ask_assistant_stream(payload: AskRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Frage mit Schritten (SSE). Rechte und Grenzen prüft ``service.ask`` wie bei ``/assistant/ask``."""
    require_permission(user, P.ASSISTANT_USE)
    tenant_id = user.current_tenant_id
    events: queue.Queue = queue.Queue()
    cancel = threading.Event()

    async def stream():
        worker = threading.Thread(target=_ask_worker, args=(tenant_id, user, payload, events, cancel), daemon=True,
                                  name="assistant-ask")
        worker.start()
        try:
            while True:
                try:
                    item = await asyncio.to_thread(events.get, True, 5)
                except queue.Empty:
                    # Kommentarzeile hält die Verbindung offen (Proxys), ohne Inhalt
                    yield ": warte\n\n"
                    continue
                if item is None:
                    break
                yield _sse(*item)
        finally:
            # Stream geschlossen (fertig oder abgebrochen): die Schleife endet nach dem laufenden Aufruf
            cancel.set()

    # Die Session der Anfrage gibt ihre Verbindung vor dem Stream frei (die Frage läuft mit eigener
    # Session im Worker)
    return release_for_stream(db, StreamingResponse(stream(), media_type="text/event-stream",
                                                    headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}))


@router.post("/assistant/feedback", status_code=204)
def post_assistant_feedback(payload: FeedbackRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.ASSISTANT_USE)
    if payload.reason is not None and payload.value != -1:
        raise HTTPException(status_code=422, detail={"code": "invalid", "message": "Grund nur zu Daumen runter.", "params": {}})
    if not service.record_feedback(db, user, payload.question_id, payload.value, payload.reason):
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
        # A2: zweites Opt-in «Fragen zu euren Daten»
        "data": {
            "offer_reason": settings_service.data_offer_reason(db, user, platform),
            "enabled": bool(row and row.data_enabled),
            "areas": list(row.data_areas) if row is not None else list(settings_service.DATA_AREAS),
            "all_areas": list(settings_service.DATA_AREAS),
            "confidential": bool(row and row.data_confidential),
            # Finanzzahlen (1.18): Org-Schalter, nur zusammen mit «vertraulich» wirksam
            "finance": bool(row and row.data_finance),
        },
        # Verlauf (1630): Wahl der Organisation und Obergrenze der Plattform
        "history": {"days": int(row.history_days) if row is not None else 0, "max_days": platform.history_max_days},
        # Importe über den Assistenten (1.19 I4): Schalter der Organisation, Ziele
        "import": {"enabled": bool(row and row.import_enabled), "targets": list(settings_service.IMPORT_TARGET_PERMISSIONS),
                   # 1.19 I5: KI-Deutung (Schalter, Grund falls nicht angeboten, Tarif wie eine Datenfrage)
                   "ai_enabled": bool(row and row.import_ai_enabled),
                   "ai_offer_reason": settings_service.import_ai_offer_reason(db, user, platform),
                   "ai_tariff": platform.models.I.tariff},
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


@router.put("/assistant/tenant/data")
def put_assistant_tenant_data(payload: TenantDataUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Zweites Opt-in der Organisation (A2). Ausschalten und Bereiche abwählen gehen immer; Einschalten
    und «vertraulich» einschalten nur mit bestätigtem Hinweis und frischer Anmeldung."""
    require_permission(user, P.SETTINGS_MANAGE)
    row = settings_service.tenant_row(db, user.current_tenant_id)
    was_enabled = bool(row and row.data_enabled)
    was_confidential = bool(row and row.data_confidential)
    was_finance = bool(row and row.data_finance)
    enabling = payload.enabled and not was_enabled
    confidential_on = payload.enabled and payload.confidential and not was_confidential
    # Finanzzahlen einschalten (nur zusammen mit «vertraulich»): weitet aus, darum wie beim Opt-in
    finance_on = payload.enabled and payload.confidential and payload.finance and not was_finance
    # Mehr Bereiche = mehr Inhalte an den Anbieter: ebenfalls frische Anmeldung
    widening = payload.enabled and was_enabled and bool(set(payload.areas) - set(row.data_areas if row is not None else []))
    if payload.enabled and not payload.areas:
        raise HTTPException(status_code=422, detail={"code": "assistant_data_areas_required", "message": "Mindestens einen Bereich wählen.",
                                                     "params": {}})
    if enabling or confidential_on or finance_on or widening:
        require_feature(user, F.ASSISTANT)
        reason = settings_service.data_offer_reason(db, user)
        if reason is not None:
            raise _unavailable(reason)
        if enabling and not payload.acknowledged:
            raise HTTPException(status_code=422, detail={"code": "assistant_ack_required", "message": "Hinweis bestätigen", "params": {}})
        if confidential_on and not payload.confidential_acknowledged:
            raise HTTPException(status_code=422, detail={"code": "assistant_confidential_ack_required", "message": "Hinweis bestätigen",
                                                         "params": {}})
        # Inhalte der Organisation an einen externen Anbieter: frische Anmeldung wie beim ersten Opt-in
        require_recent_auth(user, kind=ADMIN, action="assistant.tenant_data_enable")
    settings_service.set_tenant_data(db, user.current_tenant_id, enabled=payload.enabled, areas=list(payload.areas),
                                     confidential=payload.confidential, finance=payload.finance, actor_user_id=user.user_id)
    confidential_saved = bool(payload.confidential and payload.enabled)
    audit.log(db, action="assistant.tenant_data_updated", actor=user, tenant_id=user.current_tenant_id, entity_type="assistant_tenant",
              details={"enabled": payload.enabled, "areas": sorted(set(payload.areas)),
                       "confidential": confidential_saved, "finance": bool(payload.finance and confidential_saved)})
    db.commit()
    return _tenant(db, user)


@router.put("/assistant/tenant/import")
def put_assistant_tenant_import(payload: TenantImportUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Importe über den Assistenten (1.19 I4, E4): Ausschalten geht immer, Einschalten nur mit gebuchter
    Funktion, angebotenem Assistenten und frischer Anmeldung. Ohne eigene Bestätigung: nichts geht an den
    Anbieter, die Deutung ist lokal, angelegt wird nur über den Import mit dem Recht der Person."""
    require_permission(user, P.SETTINGS_MANAGE)
    previous = settings_service.tenant_row(db, user.current_tenant_id)
    was_enabled = bool(previous and previous.import_enabled)
    was_ai = bool(previous and previous.import_ai_enabled)
    ai_on = bool(payload.enabled and payload.ai_enabled and not was_ai)
    if payload.enabled and (not was_enabled or ai_on):
        require_feature(user, F.ASSISTANT)
        reason = settings_service.offer_reason(db, user)
        if reason is not None:
            raise _unavailable(reason)
    if ai_on:
        # 1.19 I5: KI-Deutung schickt künftig Spaltenprofile und pseudonymisierten Text an den Anbieter
        reason = settings_service.import_ai_offer_reason(db, user)
        if reason is not None:
            raise _unavailable(reason)
        if not payload.ai_acknowledged:
            raise HTTPException(status_code=422, detail={"code": "assistant_ack_required", "message": "Hinweis bestätigen", "params": {}})
    if payload.enabled and (not was_enabled or ai_on):
        # Neue Möglichkeit für alle Personen der Organisation: frische Anmeldung wie bei den anderen Schaltern
        require_recent_auth(user, kind=ADMIN, action="assistant.tenant_import_enable")
    settings_service.set_tenant_import(db, user.current_tenant_id, payload.enabled, actor_user_id=user.user_id)
    if payload.ai_enabled is not None:
        settings_service.set_tenant_import_ai(db, user.current_tenant_id, bool(payload.ai_enabled and payload.enabled), actor_user_id=user.user_id)
    current = settings_service.tenant_row(db, user.current_tenant_id)
    audit.log(db, action="assistant.tenant_import_updated", actor=user, tenant_id=user.current_tenant_id, entity_type="assistant_tenant",
              details={"enabled": payload.enabled, "previous": was_enabled,
                       "ai_enabled": bool(current and current.import_ai_enabled), "ai_previous": was_ai})
    db.commit()
    return _tenant(db, user)


# ── Importe über den Assistenten (1.19 I4) ─────────────────────────────────────────────────────
# Der Assistent schreibt nie: diese Routen deuten nur lokal (ohne Modell, ohne Anbieter, ohne Kontingent)
# und geben einen Vorschlag zurück. Angelegt wird erst mit «Übernehmen» über POST /events/import-rows,
# einen gewöhnlichen Aufruf der Person mit ihrem Recht «Termine bearbeiten» (Stapel, Audit, Rückgängig).

IMPORT_FILES_PER_HOUR = 10  # = import_ai.FILES_PER_HOUR (Test prüft die Gleichheit)


def _require_import(db: Session, user: CurrentUser) -> None:
    require_permission(user, P.ASSISTANT_USE)
    require_permission(user, P.MEETINGS_EDIT)
    reason = settings_service.import_reason(db, user)
    if reason is not None:
        raise HTTPException(status_code=403, detail={"code": "assistant_import_unavailable", "message": "Import nicht verfügbar",
                                                     "params": {"reason": reason}})


class AssistantImportTextRequest(EventFreeImportTextRequest):
    """Text im Dock (E13) und Wunsch zur KI-Deutung (1.19 I5): ``ai`` = jetzt mit KI deuten, ``ai_ack`` = der
    Bestätigungssatz für diesen Text wurde gezeigt und bestätigt (E5), ``ai_replay`` = Ergebnis einer früheren
    KI-Deutung desselben Texts (Antworten auf Rückfragen, ohne neuen Aufruf)."""

    ai: bool = False
    ai_ack: bool = False
    ai_replay: EventFreeImportAiReplay | None = None


def _parse_replay(raw: str) -> dict | None:
    if not raw:
        return None
    if len(raw) > 100_000:
        raise HTTPException(status_code=400, detail={"code": "import_options_invalid", "message": "ai_replay ist zu lang"})
    try:
        return EventFreeImportAiReplay.model_validate_json(raw).model_dump()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "import_options_invalid", "message": "ai_replay ist ungültig"}) from exc


def _analysis_error(exc: ValueError) -> HTTPException:
    from app.services import event_free_import

    code = str(exc) if str(exc) in event_free_import.ERROR_CODES else "free_import_unreadable"
    return HTTPException(status_code=400, detail={"code": code, "message": code})


def _with_ai(db: Session, user: CurrentUser, grid: list[list[str]], request, *, filename: str | None, answers,
             uncertain: set[int] | None = None, reading: dict | None = None) -> dict:
    """Lokale Deutung (I2/I3) und - wenn freigegeben, nötig und bestätigt - die KI-Deutung (I5, ``import_ai``).
    Beides nur als Vorschlag; angelegt wird erst über ``POST /events/import-rows``."""
    from app.api.routes import events as event_routes
    from app.assistant import import_ai
    from app.services import event_free_import

    def analyze(*, grid: list[list[str]] = grid, evidence=None, ai_roles=None, ai_header_index=None) -> dict:
        try:
            return event_free_import.analyze(
                db, user, grid, source="assistant", filename=filename, answers=answers.as_answers(), uncertain_source_rows=uncertain,
                reading=reading, ai_roles=ai_roles, ai_header_index=ai_header_index, evidence=evidence,
                **event_routes._import_scope(user, None),
            )
        except ValueError as exc:
            raise _analysis_error(exc) from exc

    return import_ai.augment(db, user, grid, analyze(), request, analyze)


@router.post("/assistant/import/analyze-text", response_model=EventFreeImportAnalysis)
def assistant_import_text(payload: AssistantImportTextRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eingefügter Text im Dock (E13) → Terminvorschlag, lokal gedeutet (I2), auf Wunsch mit KI (I5, Form B)."""
    from app.assistant import import_ai
    from app.services import event_free_import, tabular_import

    _require_import(db, user)
    tabular_import.prepare_import(db, user)
    try:
        grid = event_free_import.grid_from_text(payload.text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": f"free_import_{exc}", "message": str(exc)}) from exc
    request = import_ai.Request(run=payload.ai, acknowledged=payload.ai_ack,
                                replay=payload.ai_replay.model_dump() if payload.ai_replay else None)
    return _with_ai(db, user, grid, request, filename=None, answers=payload.answers)


@router.post("/assistant/import/analyze-file", response_model=EventFreeImportAnalysis)
async def assistant_import_file(
    file: UploadFile = File(...),
    answers: str = Form(default=""),
    ai: bool = Form(default=False),
    ai_ack: bool = Form(default=False),
    ai_replay: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return await run_coroutine_in_thread(_assistant_import_file_impl, file=file, answers=answers, ai=ai, ai_ack=ai_ack,
                                         ai_replay=ai_replay, db=db, user=user)


async def _assistant_import_file_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile = File(...),
    answers: str = Form(default=""),
    ai: bool = Form(default=False),
    ai_ack: bool = Form(default=False),
    ai_replay: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Datei im Dock → Terminvorschlag: Excel/CSV/Text über die Tabellen-Sandbox (I2), Foto/PDF über die lokale
    Texterkennung (I3), auf Wunsch mit KI (I5: Tabellen nur als Spaltenprofil, Text aus Bildern pseudonymisiert, das
    Bild selbst nie). Höchstens 10 Dateien je Stunde und Person; nichts wird gespeichert."""
    from app.api.routes import events as event_routes
    from app.assistant import import_ai
    from app.core.rate_limit import enforce_rate_limit
    from app.services import event_image_import, tabular_import

    _require_import(db, user)
    parsed_answers = event_routes._parse_answers(answers if isinstance(answers, str) else "")
    request = import_ai.Request(run=ai is True, acknowledged=ai_ack is True, replay=_parse_replay(ai_replay if isinstance(ai_replay, str) else ""))
    tabular_import.prepare_import(db, user)
    raw_bytes = await tabular_import.read_upload_limited(file, event_image_import.MAX_IMAGE_BYTES)
    if raw_bytes is None:
        raise HTTPException(status_code=413, detail={"code": "free_import_image_too_large", "message": "too large",
                                                     "params": {"max_mb": event_image_import.MAX_IMAGE_BYTES // 1024 // 1024}})
    # Dieselbe Datei erneut mit KI deuten (bestätigt, freigegeben) zählt auf die eigene Grenze der KI-Deutung
    # (``import_ai.AI_FILES_PER_HOUR``), nicht ein zweites Mal auf die Dateigrenze
    if import_ai.runnable(db, user, request):
        # Zählt erst nach dem Entscheid: KI-Grenze, wenn die KI wirklich gefragt wird, sonst doch die Dateigrenze
        # (auch wenn das Lesen vorher scheitert, siehe finally)
        request.file_limit_pending = True
    else:
        enforce_rate_limit(f"assistant-import:{user.user_id}", limit=IMPORT_FILES_PER_HOUR, period_seconds=3600, fail_open=True)
    try:
        return _assistant_import_file_body(db, user, file.filename, raw_bytes, request, parsed_answers)
    finally:
        import_ai.count_file(user, request)


def _assistant_import_file_body(db: Session, user: CurrentUser, filename: str | None, raw_bytes: bytes, request, parsed_answers):
    """Lesen und Deuten einer Datei im Dock (ohne Grenzen und Rechte, die prüft der Aufrufer)."""
    from app.core.csv_limits import CsvTooManyRows
    from app.core.rate_limit import enforce_rate_limit
    from app.services import event_image_import, tabular_import
    if event_image_import.is_image_or_pdf(raw_bytes, filename):
        # Texterkennung: gemeinsame Grenze mit dem Bild-Import der Terminseite (nicht 10 + 10 je Stunde)
        from app.api.routes.events import IMAGE_RATE_LIMIT, IMAGE_RATE_PERIOD_SECONDS

        enforce_rate_limit(f"event-image-import:{user.user_id}", limit=IMAGE_RATE_LIMIT, period_seconds=IMAGE_RATE_PERIOD_SECONDS, fail_open=True)
        try:
            reading = event_image_import.read(raw_bytes, filename)
        except event_image_import.ImageImportError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
        uncertain = {index + 1 for index in reading.layout.low_confidence_rows()}
        return _with_ai(db, user, reading.layout.grid, request, filename=filename, answers=parsed_answers, uncertain=uncertain,
                        reading=reading.summary())
    if len(raw_bytes) > tabular_import.MAX_TABULAR_IMPORT_BYTES:
        max_mb = tabular_import.MAX_TABULAR_IMPORT_BYTES // 1024 // 1024
        raise HTTPException(status_code=413, detail={"code": "tabular_too_large", "message": "too large", "params": {"max_mb": max_mb}})
    try:
        grid = tabular_import.parse_grid(raw_bytes, filename)
    except CsvTooManyRows as exc:
        raise HTTPException(status_code=400, detail=exc.detail()) from exc
    except tabular_import.TabularImportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    return _with_ai(db, user, grid, request, filename=filename, answers=parsed_answers)


# ── Listen über den Assistenten (1.20 I7, Entscheid E6) ────────────────────────────────────────
# Tabelle (Upload oder aus «Dateien»), Foto (lokale Texterkennung) oder eingefügter Text → Vorschlag «Neue Liste».
# Angelegt wird erst mit «Übernehmen» über POST /lists/from-file bzw. /lists/{id}/import, mit dem Recht der Person
# (Stapel, Audit, Rückgängig). Die KI sieht höchstens das Spaltenprofil (Form A), Listen mit Personenspalten nie.


class AssistantListAnalysis(BaseModel):
    preview: ListFromFilePreview
    # Foto und Text: die lokal erkannten Zeilen; «Übernehmen» sendet sie als geprüfte Zeilen (``rows``)
    rows: list[list[str]] | None = None
    source: Literal["file", "stored_file", "rows"]
    name: str
    ai: dict | None = None


def _list_analysis_error(exc: Exception) -> HTTPException:
    from app.core.csv_limits import CsvTooManyRows
    from app.services.tabular_import import TabularImportError

    if isinstance(exc, CsvTooManyRows):
        return HTTPException(status_code=400, detail=exc.detail())
    if isinstance(exc, TabularImportError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail())
    return HTTPException(status_code=400, detail={"code": "free_import_unreadable", "message": "unreadable"})


def _list_name(filename: str) -> str:
    """Vorschlag für den Listennamen aus dem Dateinamen (wie ``listNameFromFile`` im Frontend)."""
    import re

    stem = re.sub(r"\.[^.]+$", "", filename or "")
    return " ".join(re.sub(r"[_-]+", " ", stem).split())[:200]


@router.post("/assistant/import/list/analyze", response_model=AssistantListAnalysis)
async def assistant_import_list(
    file: Annotated[UploadFile | None, File()] = None,
    stored_file_id: Annotated[uuid.UUID | None, Form()] = None,
    text: Annotated[str, Form(max_length=20_000)] = "",
    sheet: Annotated[int | None, Form(ge=0, le=19)] = None,
    header_row: Annotated[int | None, Form(ge=1, le=30)] = None,
    ai: bool = Form(default=False),
    ai_ack: bool = Form(default=False),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return await run_coroutine_in_thread(_assistant_import_list_impl, file=file, stored_file_id=stored_file_id, text=text, sheet=sheet,
                                         header_row=header_row, ai=ai, ai_ack=ai_ack, db=db, user=user)


async def _assistant_import_list_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile | None, stored_file_id: uuid.UUID | None, text: str, sheet: int | None, header_row: int | None, ai: bool,
    ai_ack: bool, db: Session, user: CurrentUser,
) -> AssistantListAnalysis:
    """Vorschlag «Neue Liste» im Dock: lokal gedeutet (Spaltentypen wie «Neue Liste aus Datei»), auf Wunsch mit KI nur
    über das Spaltenprofil. Schreibt nichts, speichert nichts; höchstens 10 Dateien je Stunde und Person."""
    from app.api.routes import lists as list_routes
    from app.assistant import import_ai, list_import_ai
    from app.core.rate_limit import enforce_rate_limit
    from app.schemas.list_import import ListFromFileSpec
    from app.services import event_image_import, list_from_file_service, list_import_source, tabular_import

    _require_import(db, user)
    given = sum((file is not None, stored_file_id is not None, bool(text.strip())))
    if given != 1:
        raise HTTPException(status_code=400, detail={"code": "list_import_source_invalid", "message": "Genau eine Quelle"})
    request = import_ai.Request(run=ai is True, acknowledged=ai_ack is True)
    tabular_import.prepare_import(db, user)
    if import_ai.runnable(db, user, request):
        request.file_limit_pending = True
    elif file is not None or stored_file_id is not None:
        enforce_rate_limit(f"assistant-import:{user.user_id}", limit=IMPORT_FILES_PER_HOUR, period_seconds=3600, fail_open=True)
    rows: list[list[str]] | None = None
    stored = None
    try:
        if stored_file_id is not None:
            data, name, stored = list_import_source.read_stored(db, user, stored_file_id)
            reading = tabular_import.read_tabular(data, name, sheet=sheet, header_row=header_row, fallback_encoding="cp1252")
            source, display = "stored_file", stored.stored_file.original_name
        elif file is not None:
            raw_bytes = await tabular_import.read_upload_limited(file, event_image_import.MAX_IMAGE_BYTES)
            if raw_bytes is None:
                raise HTTPException(status_code=413, detail={"code": "free_import_image_too_large", "message": "too large",
                                                             "params": {"max_mb": event_image_import.MAX_IMAGE_BYTES // 1024 // 1024}})
            display = file.filename or ""
            if event_image_import.is_image_or_pdf(raw_bytes, file.filename):
                # Texterkennung lokal: gemeinsame Grenze mit dem Bild-Import der Terminseite; das Bild geht nie hinaus
                from app.api.routes.events import IMAGE_RATE_LIMIT, IMAGE_RATE_PERIOD_SECONDS

                enforce_rate_limit(f"event-image-import:{user.user_id}", limit=IMAGE_RATE_LIMIT, period_seconds=IMAGE_RATE_PERIOD_SECONDS,
                                   fail_open=True)
                try:
                    image = event_image_import.read(raw_bytes, file.filename)
                except event_image_import.ImageImportError as exc:
                    raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
                rows = [[str(cell) for cell in row] for row in image.layout.grid]
                reading = tabular_import.read_grid(rows, header_row=header_row)
                source = "rows"
            else:
                if len(raw_bytes) > tabular_import.MAX_TABULAR_IMPORT_BYTES:
                    max_mb = tabular_import.MAX_TABULAR_IMPORT_BYTES // 1024 // 1024
                    raise HTTPException(status_code=413, detail={"code": "tabular_too_large", "message": "too large", "params": {"max_mb": max_mb}})
                reading = tabular_import.read_tabular(raw_bytes, file.filename, sheet=sheet, header_row=header_row, fallback_encoding="cp1252")
                source = "file"
        else:
            rows = tabular_import._csv_rows(text)
            reading = tabular_import.read_grid(rows, header_row=header_row)
            source, display = "rows", ""
        level = list_import_source.new_list_level(stored)
        preview = list_from_file_service.preview(db, reading.table, ListFromFileSpec(), scope=list_routes._import_scope(user), classification=level)
    except HTTPException:
        import_ai.count_file(user, request)
        raise
    except ValueError as exc:
        import_ai.count_file(user, request)
        raise _list_analysis_error(exc) from exc
    wrapped = list_routes._Source(reading=reading, stored=stored, kind=source)
    preview = preview.model_copy(update={"preview": list_routes._with_source(db, user, preview.preview, wrapped)})
    columns = [column.model_dump() for column in preview.columns]
    header_known = header_row is not None or not any(note["code"] == "header_skipped" for note in reading.notes)
    ai_info = list_import_ai.augment(db, user, reading.table, columns, request, level=stored.level if stored is not None else 1,
                                     header_known=header_known)
    return AssistantListAnalysis(preview=preview, rows=rows, source=source, name=_list_name(display), ai=ai_info)


@router.put("/assistant/tenant/history")
def put_assistant_tenant_history(payload: TenantHistoryUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Verlauf der Organisation (1630): aus / 7 / 30 Tage, höchstens die Obergrenze der Plattform.
    Bleibt in hocX (nichts geht dadurch an den Anbieter); Verkürzen oder Ausschalten löscht sofort."""
    require_permission(user, P.SETTINGS_MANAGE)
    if payload.days > 0:
        require_feature(user, F.ASSISTANT)
        if payload.days > settings_service.platform(db).history_max_days:
            raise HTTPException(status_code=422, detail={"code": "assistant_history_above_platform",
                                                         "message": "Die Plattform erlaubt keinen so langen Verlauf.", "params": {}})
    previous = settings_service.tenant_row(db, user.current_tenant_id)
    settings_service.set_tenant_history(db, user.current_tenant_id, payload.days, actor_user_id=user.user_id)
    audit.log(db, action="assistant.tenant_history_updated", actor=user, tenant_id=user.current_tenant_id, entity_type="assistant_tenant",
              details={"days": payload.days, "previous": int(previous.history_days) if previous is not None else 0})
    db.commit()
    return _tenant(db, user)


def _history_days(db: Session, user: CurrentUser) -> int:
    return history.retention_days(db, user.current_tenant_id)


@router.get("/assistant/history")
def get_assistant_history(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eigene Unterhaltungen (nur die Person selbst; ohne Verlauf leer)."""
    require_permission(user, P.ASSISTANT_USE)
    days = _history_days(db, user)
    return {"days": days, "conversations": history.list_conversations(db, user, days)}


@router.get("/assistant/history/{conversation_id}")
def get_assistant_conversation(conversation_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eine eigene Unterhaltung; jede Antwort mit Daten wird erneut gegen Rechte und Stufe geprüft."""
    require_permission(user, P.ASSISTANT_USE)
    found = history.open_conversation(db, user, conversation_id, _history_days(db, user))
    if found is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Nicht gefunden.", "params": {}})
    return found


@router.delete("/assistant/history/{conversation_id}", status_code=204)
def delete_assistant_conversation(conversation_id: uuid.UUID, db: Session = Depends(get_db),
                                  user: CurrentUser = Depends(get_current_user)):
    """Eigene Unterhaltung löschen - auch ohne Recht (eigene Daten); fremde und unbekannte: 404."""
    if not history.delete_conversation(db, user, conversation_id):
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Nicht gefunden.", "params": {}})
    db.commit()


@router.delete("/assistant/history", status_code=204)
def delete_assistant_history(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Ganzen eigenen Verlauf löschen - auch ohne Recht (eigene Daten)."""
    history.delete_all(db, user)
    db.commit()
