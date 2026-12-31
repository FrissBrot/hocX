"""Plattform-Konsole › Betrieb › Assistent (hocX 1.16, PRUEFUNG v2 k1-k3, Entscheide 10.12.).

Nur Verwaltung, kein Assistent in der Konsole. Alle Seiten nur für ``owner`` (Entscheid 15a, wie
Claude-Zugriff). Angezeigt werden nur Zahlen, Kosten und Fehlercodes, nie Fragen oder Antworten.
Anbieter, Endpunkt und Schlüssel stehen nur in der Server-Konfiguration: die Konsole zeigt
Anbieter, Host und «Schlüssel gesetzt ja/nein», nie den Wert, und kann sie nicht ändern.
"""
from __future__ import annotations

import time
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.assistant import credits, metrics, packages, provider, reconcile, settings_service
from app.assistant.provider import ChatRequest, ProviderError
from app.auth_security import admin_action_alert
from app.core.admin_security import CurrentAdmin, get_current_admin, require_admin_owner
from app.core.admin_step_up import require_step_up
from app.core.config import settings
from app.core.db import get_db
from app.core.rate_limit import enforce_rate_limit
from app.models import AssistantTenant, Tenant
from app.services import package_request_service
from app.services.audit_service import AuditService

router = APIRouter(dependencies=[Depends(get_current_admin)])
audit = AuditService()


class PlatformUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    availability: Literal["none", "pilot", "all"]
    paused: bool
    user_per_minute: int = Field(ge=1, le=60)
    max_question_chars: int = Field(ge=200, le=4000)
    models: settings_service.ModelTable
    # B1: Plattform-Monatsbudget in CHF Einkauf (None = keines) und Tageslimit Hilfe bei leerem Kontingent
    # Pflichtfelder: ein Client ohne diese Felder darf das Budget nicht still löschen
    monthly_budget_chf: int | None = Field(ge=0, le=1_000_000)
    help_per_day: int = Field(ge=1, le=500)
    # A2: Datenfragen (eigene Verfügbarkeit) - von «niemand» weg nur mit schriftlicher Bestätigung
    # des Anbieters (Datum, Referenz). Pflichtfelder wie oben.
    data_availability: Literal["none", "pilot", "all"]
    provider_confirmed_on: date | None
    provider_confirmed_ref: str | None = Field(max_length=200)
    # Verlauf (1630): Obergrenze für alle Organisationen (None = unverändert)
    history_max_days: Literal[0, 7, 30] | None = None
    # 1.19 I5: KI-Deutung von Importdateien (None = unverändert); von «niemand» weg nur mit Bestätigung des Anbieters
    import_ai_availability: Literal["none", "pilot", "all"] | None = None


class CostCapUpdate(BaseModel):
    """1605: Kostendeckel einer Organisation. ``override`` = False: Standard des Abos gilt."""

    model_config = ConfigDict(extra="forbid")
    tenant_id: uuid.UUID
    override: bool
    # Rappen Einkauf je Monat; None = kein Deckel (nur mit override)
    cost_cap_rp: int | None = Field(default=None, ge=0, le=10_000_000)


class PilotUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tenant_id: uuid.UUID
    pilot: bool


def _budget(db: Session, platform: settings_service.Platform) -> dict:
    """Plattform-Monatsbudget: Einkauf des laufenden Monats (aus gemessenen Tokens × Einkaufspreis)."""
    month = credits.month_of()
    cost = credits.platform_cost_uchf(db, month)
    budget = platform.monthly_budget_chf
    return {
        "month": month.isoformat(), "budget_chf": budget, "cost_chf": round(cost / 1_000_000, 4),
        "percent": None if not budget else round(cost / (budget * 10_000), 1),
        "reached": credits.budget_reached(db, budget, month),
    }


def _read(db: Session) -> dict:
    platform = settings_service.platform(db)
    now = datetime.now(UTC)
    month_ago = now - timedelta(days=30)
    return {
        "provider": {
            "name": provider.provider_label(),
            "host": provider.endpoint_host(),
            "key_set": bool(settings.assistant_api_key.strip()),
            "configured": provider.configured(),
        },
        "availability": platform.availability,
        "data_availability": platform.data_availability,
        "import_ai_availability": platform.import_ai_availability,
        "provider_confirmed_on": platform.provider_confirmed_on,
        "provider_confirmed_ref": platform.provider_confirmed_ref,
        "paused": platform.paused,
        "user_per_minute": platform.user_per_minute,
        "max_question_chars": platform.max_question_chars,
        "global_per_minute": settings.assistant_global_requests_per_minute,
        "models": platform.models.model_dump(),
        "models_fallback": platform.models_fallback,
        "updated_at": platform.updated_at,
        "paused_reason": platform.paused_reason,
        "help_per_day": platform.help_per_day,
        "history_max_days": platform.history_max_days,
        "budget": _budget(db, platform),
        "usage_month": metrics.usage_month(db, month=credits.month_of(now)),
        # B2: Aufteilung nach Stufe/Werkzeugaufrufen/Platzhaltern (30 Tage), Pakete, Anfragen, Abgleich
        "breakdown_30d": metrics.breakdown(db, since=month_ago),
        "packages": packages.catalog(db),
        "requests_open": package_request_service.open_count(db),
        "checks": reconcile.read_all(db),
        "global_data_concurrency": settings.assistant_global_data_concurrency,
        "cost_caps": metrics.cost_caps(db, month=credits.month_of(now)),
        "metrics": metrics.overview(db, now=now),
        "outcomes_30d": metrics.outcomes(db, since=month_ago),
        "areas_30d": metrics.areas(db, since=month_ago),
        "feedback_30d": metrics.feedback(db, since=month_ago),
        # 1.19 (QW6): Rückmeldungen je Pfad/Ergebnis/Stufe mit festen Gründen
        "feedback_by_30d": metrics.feedback_breakdown(db, since=month_ago),
        "errors_30d": metrics.errors(db, since=month_ago),
        "daily": metrics.daily(db, since=(now - timedelta(days=29)).date()),
        "tenants": metrics.tenants(db, since=month_ago),
    }


@router.get("/assistant")
def get_assistant(db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    return _read(db)


@router.get("/assistant/feedback")
def get_assistant_feedback(days: Literal[7, 30, 90] = Query(default=30), db: Session = Depends(get_db),
                           admin: CurrentAdmin = Depends(require_admin_owner)):
    """1.19 (Design Nr. 119, Reiter «Rückmeldungen»): Daumen hoch/runter je Pfad, Ergebnis und Stufe für den
    gewählten Zeitraum. Nur Zahlen über alle Organisationen (kleine Zellen zusammengefasst), nie Fragen, Texte
    oder Mandantennamen."""
    since = datetime.now(UTC) - timedelta(days=days)
    return {"days": days, **metrics.feedback(db, since=since), "rows": metrics.feedback_breakdown(db, since=since)}


@router.put("/assistant", dependencies=[Depends(require_step_up("platform-settings"))])
def put_assistant(payload: PlatformUpdate, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    try:
        settings_service.update_platform(
            db, admin_id=admin.admin_id, availability=payload.availability, paused=payload.paused,
            user_per_minute=payload.user_per_minute, max_question_chars=payload.max_question_chars, models=payload.models,
            monthly_budget_chf=payload.monthly_budget_chf, help_per_day=payload.help_per_day,
            data_availability=payload.data_availability, provider_confirmed_on=payload.provider_confirmed_on,
            provider_confirmed_ref=payload.provider_confirmed_ref, history_max_days=payload.history_max_days,
            import_ai_availability=payload.import_ai_availability,
        )
    except settings_service.ProviderConfirmationMissing as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail={"code": "assistant_provider_confirmation_required",
                                                     "message": "Schriftliche Bestätigung des Anbieters fehlt.", "params": {}}) from exc
    audit.log(db, action="assistant.platform_updated", actor_email=admin.email, entity_type="assistant_platform",
              details={"availability": payload.availability, "paused": payload.paused, "user_per_minute": payload.user_per_minute,
                       "max_question_chars": payload.max_question_chars, "monthly_budget_chf": payload.monthly_budget_chf,
                       "help_per_day": payload.help_per_day, "data_availability": payload.data_availability,
                       "provider_confirmed_on": payload.provider_confirmed_on.isoformat() if payload.provider_confirmed_on else None,
                       "provider_confirmed_ref": payload.provider_confirmed_ref, "history_max_days": payload.history_max_days,
                       "import_ai_availability": payload.import_ai_availability,
                       "models": {stage: {"model": row.model, "fallback": row.fallback, "tariff": row.tariff} for stage, row in
                                  ((stage, getattr(payload.models, stage)) for stage in settings_service.STAGES)}})
    db.commit()
    admin_action_alert.alert(db, "security_settings_changed", actor=admin, area="assistant")
    return _read(db)


class CloseCheckModeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["active", "quiet", "shadow", "off"]


def _close_check_rules(db: Session) -> dict:
    """Abschluss-Check (1.18): Regeln mit Modus und Zählern der letzten 30 Tage (nur Zahlen, kein Inhalt)."""
    from app.services.close_check import store
    from app.services.close_check.rules import RULES

    modes = store.modes(db)
    states = store.states(db)
    numbers = store.stats(db, since=store.window_start(30))
    rows = []
    for code, rule in RULES.items():
        state = states.get(code)
        rows.append({
            # Quelle der Zähler: bis zur KI-Stufe (D3) überall «local»
            "rule": code, "group": rule.group, "level": rule.level, "default_mode": rule.default_mode, "mode": modes[code], "source": "local",
            "mode_reason": state.mode_reason if state else "default",
            "changed_at": state.changed_at.isoformat() if state and state.changed_at else None,
            "review_cases": state.review_cases if state else None, "review_ignored": state.review_ignored if state else None,
            "last_30_days": {outcome: numbers.get(code, {}).get(outcome, 0) for outcome in ("shown", "accepted", "ignored", "shadow")},
        })
    return {"rules": rows}


@router.get("/assistant/close-check")
def get_close_check_rules(db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    return _close_check_rules(db)


@router.put("/assistant/close-check/{rule}", dependencies=[Depends(require_step_up("platform-settings"))])
def put_close_check_rule(rule: str, payload: CloseCheckModeUpdate, db: Session = Depends(get_db),
                         admin: CurrentAdmin = Depends(require_admin_owner)):
    """Modus einer Regel von Hand setzen (Schattenregel freischalten, leiser, aus). Der Job
    ``close_check_rule_review`` ändert eine von Hand gesetzte Regel nicht mehr."""
    from app.services.close_check import store
    from app.services.close_check.rules import RULES

    if rule not in RULES:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Nicht gefunden.", "params": {}})
    before = store.modes(db)[rule]
    store.set_mode(db, rule, payload.mode, reason="console")
    audit.log(db, action="close_check.rule_mode_changed", actor_email=admin.email, entity_type="close_check_rule",
              details={"rule": rule, "before": before, "after": payload.mode})
    db.commit()
    return _close_check_rules(db)


@router.put("/assistant/pilot", dependencies=[Depends(require_step_up("platform-settings"))])
def put_assistant_pilot(payload: PilotUpdate, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    tenant_id = db.scalar(select(Tenant.id).where(Tenant.public_id == payload.tenant_id))
    if tenant_id is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Nicht gefunden.", "params": {}})
    settings_service.set_tenant_pilot(db, tenant_id, payload.pilot)
    audit.log(db, action="assistant.pilot_updated", actor_email=admin.email, tenant_id=tenant_id, entity_type="assistant_tenant",
              details={"pilot": payload.pilot})
    db.commit()
    return _read(db)


@router.put("/assistant/cost-cap", dependencies=[Depends(require_step_up("platform-settings"))])
def put_assistant_cost_cap(payload: CostCapUpdate, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    """Kostendeckel je Organisation (Konsole, Owner, frische Bestätigung), mit Audit."""
    tenant_id = db.scalar(select(Tenant.id).where(Tenant.public_id == payload.tenant_id))
    if tenant_id is None:
        raise HTTPException(status_code=404, detail={"code": "not_found", "message": "Nicht gefunden.", "params": {}})
    previous = credits.cost_cap_rp(db, tenant_id)
    previous_override = bool(db.scalar(select(AssistantTenant.cost_cap_override).where(AssistantTenant.tenant_id == tenant_id)))
    settings_service.set_tenant_cost_cap(db, tenant_id, override=payload.override, cost_cap_rp=payload.cost_cap_rp)
    audit.log(db, action="assistant.cost_cap_updated", actor_email=admin.email, tenant_id=tenant_id, entity_type="assistant_tenant",
              details={"override": payload.override, "cost_cap_rp": payload.cost_cap_rp if payload.override else None,
                       "previous_rp": previous, "previous_override": previous_override})
    db.commit()
    return _read(db)


@router.post("/assistant/test")
def post_assistant_test(db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    """Verbindungstest mit fester Anfrage. Ergebnis nur erreichbar ja/nein, Dauer, Fehlercode -
    nie Antworttext, Kopfzeilen oder Schlüssel."""
    enforce_rate_limit(f"assistant_test:{admin.admin_id}", limit=5, period_seconds=600)
    stage = settings_service.platform(db).models.R
    started = time.monotonic()
    code = None
    try:
        provider.get_provider().complete(ChatRequest(
            model=stage.model, system="Antworte nur mit JSON nach Schema.", user="Verbindungstest", max_tokens=20,
            schema={"type": "object", "additionalProperties": False, "required": ["ok"], "properties": {"ok": {"type": "boolean"}}},
            schema_name="test",
        ))
    except ProviderError as exc:
        code = exc.code
    duration = int((time.monotonic() - started) * 1000)
    audit.log(db, action="assistant.connection_test", actor_email=admin.email, entity_type="assistant_platform",
              details={"ok": code is None, "code": code, "duration_ms": duration})
    db.commit()
    return {"ok": code is None, "code": code, "duration_ms": duration}


# ── B2 (1.17): Pakete «Fragen je Monat», Abgleich mit dem Anbieter, CSV ───────────────────────


class PackageWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=120)
    credits: int = Field(ge=1, le=1_000_000)
    price_monthly_rp: int | None = Field(default=None, ge=0, le=100_000_000)
    price_yearly_rp: int | None = Field(default=None, ge=0, le=1_000_000_000)
    sort_order: int = Field(default=0, ge=0, le=10_000)
    is_bookable: bool = True


class TenantPackageUpdate(BaseModel):
    """Menge eines Pakets für eine Organisation (0 = entfernen), wie die Speicherpakete."""

    model_config = ConfigDict(extra="forbid")
    tenant_id: uuid.UUID
    package_code: str = Field(min_length=1, max_length=40)
    quantity: int = Field(ge=0, le=1000)


_CODE = r"^[a-z0-9][a-z0-9_-]{0,39}$"


def _not_found() -> HTTPException:
    return HTTPException(status_code=404, detail={"code": "not_found", "message": "Nicht gefunden.", "params": {}})


@router.put("/assistant/packages/{code}")
def put_assistant_package(code: str, payload: PackageWrite, db: Session = Depends(get_db),
                          admin: CurrentAdmin = Depends(require_admin_owner)):
    """Paket im Katalog anlegen oder ändern (Owner). Bestehende Zuweisungen bleiben."""
    import re

    if not re.fullmatch(_CODE, code):
        raise HTTPException(status_code=422, detail={"code": "assistant_package_code", "message": "Ungültiger Code.", "params": {}})
    packages.upsert(db, code, name=payload.name.strip(), credits=payload.credits, price_monthly_rp=payload.price_monthly_rp,
                    price_yearly_rp=payload.price_yearly_rp, sort_order=payload.sort_order, is_bookable=payload.is_bookable)
    audit.log(db, action="assistant.package_upserted", actor_email=admin.email, entity_type="assistant_credit_package",
              details={"code": code, "credits": payload.credits, "price_monthly_rp": payload.price_monthly_rp,
                       "price_yearly_rp": payload.price_yearly_rp, "is_bookable": payload.is_bookable})
    db.commit()
    return _read(db)


@router.delete("/assistant/packages/{code}", dependencies=[Depends(require_step_up("catalog-change"))])
def delete_assistant_package(code: str, db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    try:
        removed = packages.delete(db, code)
    except packages.PackageInUse as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "assistant_package_in_use", "message": "Paket ist noch zugewiesen.",
                                                     "params": {}}) from exc
    if not removed:
        raise _not_found()
    audit.log(db, action="assistant.package_deleted", actor_email=admin.email, entity_type="assistant_credit_package",
              details={"code": code})
    db.commit()
    return _read(db)


@router.put("/assistant/tenant-packages")
def put_assistant_tenant_package(payload: TenantPackageUpdate, db: Session = Depends(get_db),
                                 admin: CurrentAdmin = Depends(require_admin_owner)):
    """Paket einer Organisation zuweisen bzw. Menge ändern (0 = entfernen), mit Audit."""
    tenant_id = db.scalar(select(Tenant.id).where(Tenant.public_id == payload.tenant_id))
    if tenant_id is None or packages.get(db, payload.package_code) is None:
        raise _not_found()
    packages.set_quantity(db, tenant_id, payload.package_code, payload.quantity, admin_id=admin.admin_id)
    audit.log(db, action="assistant.tenant_package_updated", actor_email=admin.email, tenant_id=tenant_id,
              entity_type="tenant_assistant_credit_package", details={"code": payload.package_code, "quantity": payload.quantity})
    db.commit()
    return _read(db)


@router.get("/assistant/tenant-packages")
def get_assistant_tenant_packages(db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    """Alle Zuweisungen (Organisation, Paket, Menge) für die Konsole."""
    from app.models import AssistantCreditPackage, TenantAssistantCreditPackage

    rows = db.execute(
        select(Tenant.public_id, Tenant.name, TenantAssistantCreditPackage.package_code, AssistantCreditPackage.name,
               TenantAssistantCreditPackage.quantity, AssistantCreditPackage.credits)
        .join(Tenant, Tenant.id == TenantAssistantCreditPackage.tenant_id)
        .join(AssistantCreditPackage, AssistantCreditPackage.code == TenantAssistantCreditPackage.package_code)
        .order_by(Tenant.name, AssistantCreditPackage.sort_order).limit(500)
    ).all()
    return [{"tenant_id": str(row[0]), "tenant_name": row[1], "package_code": row[2], "package_name": row[3],
             "quantity": int(row[4]), "credits": int(row[5])} for row in rows]


@router.post("/assistant/checks/run")
def post_assistant_checks_run(db: Session = Depends(get_db), admin: CurrentAdmin = Depends(require_admin_owner)):
    """Beide Abgleiche sofort ausführen (sonst täglich). Gedrosselt, auditiert."""
    enforce_rate_limit(f"assistant_checks:{admin.admin_id}", limit=6, period_seconds=3600)
    reconcile.run_consumptions(db)
    reconcile.run_models(db)
    audit.log(db, action="assistant.checks_run", actor_email=admin.email, entity_type="assistant_check", details={})
    db.commit()
    return _read(db)


@router.post("/assistant/checks/{kind}/acknowledge")
def post_assistant_check_acknowledge(kind: Literal["consumptions", "models"], db: Session = Depends(get_db),
                                     admin: CurrentAdmin = Depends(require_admin_owner)):
    """Fund zur Kenntnis nehmen (verschwindet aus «Braucht Aufmerksamkeit», bis sich die Funde ändern)."""
    if reconcile.acknowledge(db, kind, admin_id=admin.admin_id):
        audit.log(db, action="assistant.check_acknowledged", actor_email=admin.email, entity_type="assistant_check",
                  details={"kind": kind})
        db.commit()
        from app.services import admin_overview_service

        admin_overview_service.invalidate_nav_counts()
    return _read(db)


CSV_HEADER = [
    "month", "tenant_id", "name", "quota", "plan_quota", "package_quota", "used", "percent", "questions", "questions_help",
    "questions_data", "questions_deep", "questions_free", "measured_credits", "cost_chf", "revenue_chf", "margin_chf", "cap_chf",
]


@router.get("/assistant/export.csv")
def export_assistant_csv(month: str | None = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"), db: Session = Depends(get_db),
                         admin: CurrentAdmin = Depends(require_admin_owner)):
    """Monatszahlen je Organisation als CSV: nur Zahlen (Kontingent, Verbrauch, Einkauf, Erlös, Marge),
    nie Fragen, Antworten oder Personen. Owner, gedrosselt, auditiert (wie der Cashflow-Export)."""
    from app.services import admin_csv_export

    enforce_rate_limit(f"admin-assistant-export:{admin.admin_id}", limit=20, period_seconds=3600)
    target = date.fromisoformat(f"{month}-01") if month else credits.month_of()
    rows = metrics.usage_month(db, month=target, limit=5000)
    content = admin_csv_export.render_csv(CSV_HEADER, [[
        target.isoformat()[:7], row["id"], row["name"], row["quota"], row["plan_quota"], row["package_quota"], row["used"],
        row["percent"], row["questions"], row["questions_help"], row["questions_data"], row["questions_deep"], row["free"],
        row["measured"], row["cost_chf"], row["revenue_chf"], row["margin_chf"],
        None if row["cap_rp"] is None else admin_csv_export.francs(row["cap_rp"]),
    ] for row in rows])
    audit.log(db, action="admin.assistant_exported", actor_email=admin.email, entity_type="assistant_usage_month",
              details={"month": target.isoformat()[:7], "rows": len(rows)})
    db.commit()
    return Response(content=content, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="hocx-assistent-{target.isoformat()[:7]}.csv"', "Cache-Control": "no-store"})
