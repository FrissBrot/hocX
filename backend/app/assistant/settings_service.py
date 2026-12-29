"""Freigaben des KI-Assistenten: Plattform (Verfügbarkeit dreistufig, Notschalter, Grenzen,
Modelltabelle), Organisation (Opt-in, Pilot), Person (Recht ``assistant.use``).

«Aus als Standard» auf jeder Ebene: Verfügbarkeit ``none``, Organisation aus, Feature in keinem
Plan. Anbieter, Endpunkt und Schlüssel stehen nie hier (nur Server-Konfiguration).
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session
from typing import Annotated

from app.assistant import provider
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser
from app.models import AssistantPlatform, AssistantTenant

_logger = logging.getLogger("hocx.assistant")

AVAILABILITY = ("none", "pilot", "all")
# Stufen: R = Einordnung, S = einfache Hilfe, M = Daten (Werkzeuge, A2), L = gründlich (A2). M/L sind
# seit B1 (1.17) Pflicht in der Tabelle, damit Tarif und Preise feststehen, bevor A2 sie nutzt.
# I = Deutung von Importdateien (1.19 I5): ein Aufruf ohne Werkzeuge mit festem JSON-Schema; Tarif wie eine
# Datenfrage (Entscheid E6). Gespeicherte Tabellen ohne I bekommen die Standardzeile (kein Rückfall der ganzen Tabelle).
STAGES = ("R", "S", "M", "L", "I")
ModelName = Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[A-Za-z0-9][A-Za-z0-9._/:-]{0,119}$")]


class StageModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    model: ModelName
    fallback: ModelName | None = None
    max_tokens: int = Field(ge=50, le=4000)
    # Credits je 1000 Tokens (Plan 6), intern; angezeigt werden «Fragen»
    weight_in: float = Field(ge=0, le=100)
    weight_out: float = Field(ge=0, le=100)
    # B1: Tarif = abgebuchte «Fragen» je Frage dieser Stufe (fest, vorhersehbar; R wird nie abgebucht)
    tariff: int = Field(ge=0, le=1000)
    # B1: Einkaufspreis in CHF je 1 Mio. Tokens (Monatsbudget, Einkauf/Marge nur für die Plattform)
    price_in: float = Field(ge=0, le=1000)
    price_out: float = Field(ge=0, le=1000)


class ModelTable(BaseModel):
    model_config = ConfigDict(extra="forbid")

    R: StageModel
    S: StageModel
    M: StageModel
    L: StageModel
    I: StageModel = Field(default_factory=lambda: _DEFAULT_IMPORT_STAGE)


# Tarif-Stufe je Art der Frage (Anzeige «Fragen»): Hilfe = S, Daten = M, Gründlich = L
TARIFF_STAGES = ("S", "M", "L")

_GEMMA = "google/gemma-4-31B-it"
_MINISTRAL = "mistralai/Ministral-3-14B-Instruct-2512"
# Entscheid 26.12.2026 (Modellvergleich Testset 259, release-1.19/ki-eval-MODELLVERGLEICH-2026-12-25.md): alle
# Stufen Gemma 4 31B, Rückfall überall Ministral 3 14B (gleicher Preis, kein Beta). Gemma auf M/L: 229/259 statt
# 175/259 mit Mistral Small 4, Quellen 91 %, Zahlen 96 %, halbe Kosten je Datenfrage. Tarife je Stufe unverändert.
# Bisherige Standardtabellen, die eine Instanz unverändert gespeichert hat, ersetzt die Migration «assistant_models_gemma» (nur bei
# exakter Gleichheit; eine angepasste Tabelle bleibt).
# Import-Stufe (1.19 I5): Gemma 4 wie die übrigen Stufen, kurze Antwort (Zuordnung bzw. höchstens 100 Zeilen als JSON),
# Tarif 5 = eine Datenfrage (E6)
_DEFAULT_IMPORT_STAGE = StageModel(model=_GEMMA, fallback=_MINISTRAL, max_tokens=4000, weight_in=0.16, weight_out=0.32, tariff=5,
                                   price_in=0.20, price_out=0.40)
DEFAULT_MODELS = ModelTable(
    R=StageModel(model=_GEMMA, fallback=_MINISTRAL, max_tokens=400, weight_in=0.16, weight_out=0.32, tariff=0, price_in=0.20,
                 price_out=0.40),
    S=StageModel(model=_GEMMA, fallback=_MINISTRAL, max_tokens=700, weight_in=0.16, weight_out=0.32, tariff=1, price_in=0.20,
                 price_out=0.40),
    M=StageModel(model=_GEMMA, fallback=_MINISTRAL, max_tokens=900, weight_in=0.16, weight_out=0.32, tariff=5, price_in=0.20,
                 price_out=0.40),
    L=StageModel(model=_GEMMA, fallback=_MINISTRAL, max_tokens=2500, weight_in=0.16, weight_out=0.32, tariff=25, price_in=0.20,
                 price_out=0.40),
    I=_DEFAULT_IMPORT_STAGE,
)


@dataclass(frozen=True)
class Platform:
    availability: str = "none"
    paused: bool = False
    user_per_minute: int = 6
    max_question_chars: int = 2000
    models: ModelTable = field(default_factory=lambda: DEFAULT_MODELS)
    updated_at: datetime | None = None
    # B1: Monatsbudget (CHF Einkauf, None = keines), Tageslimit Hilfe bei leerem Kontingent, Grund
    # des Notschalters (manual/budget)
    monthly_budget_chf: int | None = None
    help_per_day: int = 20
    paused_reason: str | None = None
    models_fallback: bool = False
    # A2 (1620): Datenfragen - eigene Verfügbarkeit (Standard niemand) und schriftliche Bestätigung des
    # Anbieters (ohne sie bleibt die Verfügbarkeit bei «niemand», CHECK in der Datenbank)
    data_availability: str = "none"
    provider_confirmed_on: date | None = None
    provider_confirmed_ref: str | None = None
    # Verlauf (1630): Obergrenze der Plattform in Tagen (0 / 7 / 30)
    history_max_days: int = 30
    # 1.19 I5: KI-Deutung von Importdateien (eigene Verfügbarkeit, Standard niemand, wie Datenfragen nur mit
    # schriftlicher Bestätigung des Anbieters; ob sie Datei-Text abdeckt, prüft der Betreiber vor dem Einschalten, E12)
    import_ai_availability: str = "none"


def parse_models(raw: object) -> ModelTable:
    """Gespeicherte Tabelle; ungültig/leer = Standard (nie eine halbe Tabelle verwenden). Der Rückfall
    wird gemeldet (Log, Konsole) - Migration 1600 ergänzt gespeicherte Tabellen um M/L, Tarif und Preise."""
    try:
        return ModelTable.model_validate(raw)
    except ValueError:
        if raw:
            _logger.warning("assistant: gespeicherte Modelltabelle ungültig, Standardtabelle aktiv")
        return DEFAULT_MODELS


def platform(db: Session) -> Platform:
    row = db.get(AssistantPlatform, True)
    if row is None:
        return Platform()
    models = parse_models(row.models)
    return Platform(availability=row.availability, paused=row.paused, user_per_minute=row.user_per_minute,
                    max_question_chars=row.max_question_chars, models=models, updated_at=row.updated_at,
                    monthly_budget_chf=row.monthly_budget_chf, help_per_day=row.help_per_day, paused_reason=row.paused_reason,
                    models_fallback=bool(row.models) and models is DEFAULT_MODELS, data_availability=row.data_availability,
                    provider_confirmed_on=row.provider_confirmed_on, provider_confirmed_ref=row.provider_confirmed_ref,
                    history_max_days=row.history_max_days, import_ai_availability=row.import_ai_availability)


_KEEP = object()


class ProviderConfirmationMissing(ValueError):
    """Datenfragen lassen sich ohne schriftliche Bestätigung des Anbieters nicht von «niemand» wegstellen."""


def update_platform(db: Session, *, admin_id: int | None, availability: str, paused: bool, user_per_minute: int,
                    max_question_chars: int, models: ModelTable, monthly_budget_chf: int | None | object = _KEEP,
                    help_per_day: int | None = None, data_availability: str | None = None,
                    provider_confirmed_on: date | None | object = _KEEP, provider_confirmed_ref: str | None | object = _KEEP,
                    history_max_days: int | None = None, import_ai_availability: str | None = None) -> AssistantPlatform:
    """Konsole (Owner). Der Notschalter von Hand gilt als ``manual``; bleibt er gesetzt, bleibt ein
    vom Budget gesetzter Grund stehen (der Monatswechsel hebt nur Budget-Pausen auf)."""
    if availability not in AVAILABILITY:
        raise ValueError("availability")
    if data_availability is not None and data_availability not in AVAILABILITY:
        raise ValueError("data_availability")
    if import_ai_availability is not None and import_ai_availability not in AVAILABILITY:
        raise ValueError("import_ai_availability")
    row = db.get(AssistantPlatform, True)
    if row is None:
        row = AssistantPlatform(id=True)
        db.add(row)
    if provider_confirmed_on is not _KEEP:
        row.provider_confirmed_on = provider_confirmed_on  # type: ignore[assignment]
    if provider_confirmed_ref is not _KEEP:
        ref = (provider_confirmed_ref or "").strip() if isinstance(provider_confirmed_ref, str) else None
        row.provider_confirmed_ref = ref or None
    if data_availability is not None:
        if data_availability != "none" and (row.provider_confirmed_on is None or not row.provider_confirmed_ref):
            # Ohne schriftliche Bestätigung des Anbieters keine Datenfragen (Plan A2 5)
            raise ProviderConfirmationMissing()
        row.data_availability = data_availability
    if import_ai_availability is not None:
        if import_ai_availability != "none" and (row.provider_confirmed_on is None or not row.provider_confirmed_ref):
            # Ohne schriftliche Bestätigung des Anbieters keine KI-Deutung von Dateien (E12, auch CHECK in der Datenbank)
            raise ProviderConfirmationMissing()
        row.import_ai_availability = import_ai_availability
    elif row.provider_confirmed_on is None or not row.provider_confirmed_ref:
        # Bestätigung entfernt: KI-Deutung fällt mit den Datenfragen auf «niemand» zurück
        row.import_ai_availability = "none"
    row.availability = availability
    if not paused:
        row.paused_reason = None
        row.paused_month = None
    elif not row.paused:
        row.paused_reason = "manual"
    row.paused = paused
    if monthly_budget_chf is not _KEEP:
        row.monthly_budget_chf = monthly_budget_chf  # type: ignore[assignment]
    if help_per_day is not None:
        row.help_per_day = help_per_day
    if history_max_days is not None:
        if history_max_days not in HISTORY_DAYS:
            raise ValueError("history_max_days")
        lowered = history_max_days < int(row.history_max_days if row.history_max_days is not None else 30)
        row.history_max_days = history_max_days
        if lowered:
            db.flush()
            from app.assistant import history

            history.purge_all(db, history_max_days)
    row.user_per_minute = user_per_minute
    row.max_question_chars = max_question_chars
    row.models = models.model_dump()
    row.updated_at = datetime.now(UTC)
    row.updated_by_admin_id = admin_id
    db.flush()
    return row


def tenant_row(db: Session, tenant_id: int) -> AssistantTenant | None:
    # Immer frisch aus der Datenbank: die Schalter ändert ein UPSERT ohne ORM (sonst alter Stand im Identity-Map)
    return db.scalar(select(AssistantTenant).where(AssistantTenant.tenant_id == tenant_id).execution_options(populate_existing=True))


def _upsert_tenant(db: Session, tenant_id: int, values: dict) -> None:
    stmt = pg_insert(AssistantTenant).values(tenant_id=tenant_id, **values)
    db.execute(stmt.on_conflict_do_update(index_elements=[AssistantTenant.tenant_id], set_=values,
                                          where=AssistantTenant.tenant_id == tenant_id))
    db.flush()


def set_tenant_enabled(db: Session, tenant_id: int, enabled: bool, *, actor_user_id: int) -> None:
    """Opt-in der Organisation. Ändert nie das Pilot-Kennzeichen."""
    _upsert_tenant(db, tenant_id, {"enabled": enabled, "updated_by": actor_user_id})
    if not enabled:
        # Assistent aus: kein Verlauf mehr (Verlauf 1630, sofort gelöscht)
        from app.assistant import history

        history.purge_tenant(db, tenant_id, 0)


DATA_AREAS = ("protocols", "todos", "events", "files")


def set_tenant_data(db: Session, tenant_id: int, *, enabled: bool, areas: list[str], confidential: bool,
                    finance: bool = False, actor_user_id: int) -> None:
    """Zweites Opt-in der Organisation (A2): Datenfragen, Bereiche, vertraulich mit Bestätigung je Frage.
    Vertraulich nur zusammen mit Datenfragen (sonst aus, auch CHECK in der Datenbank). Finanzzahlen (1.18)
    sind vertrauliche Inhalte: nur zusammen mit «vertraulich» (sonst aus, auch CHECK in der Datenbank)."""
    cleaned = [area for area in DATA_AREAS if area in set(areas)]
    confidential_on = bool(confidential and enabled)
    _upsert_tenant(db, tenant_id, {"data_enabled": enabled, "data_areas": cleaned, "data_confidential": confidential_on,
                                   "data_finance": bool(finance and confidential_on), "updated_by": actor_user_id})


def set_tenant_import(db: Session, tenant_id: int, enabled: bool, *, actor_user_id: int) -> None:
    """Importe über den Assistenten (1.19 I4, E4): Datei oder Text → lokal gedeuteter Vorschlag. Geht nicht
    an den Anbieter; angelegt wird nur über den normalen Import mit dem Recht der Person."""
    values: dict = {"import_enabled": enabled, "updated_by": actor_user_id}
    if not enabled:
        # Ohne Import keine KI-Deutung (CHECK ck_assistant_tenant_import_ai)
        values["import_ai_enabled"] = False
    _upsert_tenant(db, tenant_id, values)


def set_tenant_import_ai(db: Session, tenant_id: int, enabled: bool, *, actor_user_id: int) -> None:
    """KI-Deutung von Importdateien (1.19 I5, E1): Standard aus, nur zusammen mit «Importe über den Assistenten»
    (sonst aus, auch CHECK in der Datenbank). An den Anbieter gehen nur Spaltenprofil (Form A) bzw. pseudonymisierter
    Text (Form B), nie Bilder."""
    row = tenant_row(db, tenant_id)
    on = bool(enabled and row is not None and row.import_enabled)
    # Die Einfügezeile des UPSERT muss den CHECK selbst erfüllen: mit «an» auch den (bestehenden) Import mitgeben
    values: dict = {"import_ai_enabled": on, "updated_by": actor_user_id}
    if on:
        values["import_enabled"] = True
    _upsert_tenant(db, tenant_id, values)


def import_ai_offer_reason(db: Session, user: CurrentUser, settings: Platform | None = None) -> str | None:
    """Warum die Organisation die KI-Deutung von Importen gerade nicht einschalten/nutzen kann (unabhängig von
    ihrem Schalter). Reihenfolge wie bei Datenfragen: Anbieter -> Plattform -> Abo -> Pilot. None = angeboten."""
    settings = settings or platform(db)
    if not provider.configured():
        return "not_configured"
    if settings.import_ai_availability == "none" or settings.provider_confirmed_on is None or not settings.provider_confirmed_ref:
        return "platform_off"
    if not user.has_feature(F.ASSISTANT):
        return "feature_not_booked"
    if settings.import_ai_availability == "pilot":
        row = tenant_row(db, user.current_tenant_id)
        if row is None or not row.pilot:
            return "not_in_pilot"
    return None


def import_ai_reason(db: Session, user: CurrentUser, settings: Platform | None = None, *, target: str = "events") -> str | None:
    """Warum die Person gerade keine KI-Deutung für einen Import bekommt (None = möglich). Nötig: Import über den
    Assistenten möglich (``import_reason``), Plattform/Abo/Pilot (``import_ai_offer_reason``), Schalter der
    Organisation. Kein eigenes Recht (E4). Kontingent prüft ``import_ai.quota_reason`` (braucht die Zählung)."""
    settings = settings or platform(db)
    reason = import_reason(db, user, settings, target=target)
    if reason is not None:
        return reason
    reason = import_ai_offer_reason(db, user, settings)
    if reason is not None:
        return reason
    row = tenant_row(db, user.current_tenant_id)
    if row is None or not row.import_ai_enabled:
        return "import_ai_disabled"
    return None


# Ziele der Importe über den Assistenten und das Recht, das die Person dafür braucht (E4: kein neues Recht).
# Mitglieder (1.20 I8, E5): «Personen verwalten»; Kontaktfelder zusätzlich nur mit Kontaktdaten-Recht + MFA.
# 1.20 I7: Listen mit demselben Recht wie «Liste anlegen» bzw. «Importieren» (meetings.edit)
IMPORT_TARGET_PERMISSIONS = {"events": P.MEETINGS_EDIT, "lists": P.MEETINGS_EDIT, "members": P.PARTICIPANTS_MANAGE}


def import_reason(db: Session, user: CurrentUser, settings: Platform | None = None, *, target: str | None = "events") -> str | None:
    """Warum die Person dem Assistenten gerade keine Datei/Liste zum Import geben kann (None = kann).
    Nötig (E4): Assistent nutzbar (inkl. «Assistent benutzen»), Schalter der Organisation, Recht des Ziels
    (``IMPORT_TARGET_PERMISSIONS``). ``target=None``: irgendein Ziel."""
    settings = settings or platform(db)
    reason = availability_reason(db, user, settings)
    if reason is not None:
        return reason
    row = tenant_row(db, user.current_tenant_id)
    if row is None or not row.import_enabled:
        return "import_disabled"
    if target is None:
        return None if any(user.can(permission) for permission in IMPORT_TARGET_PERMISSIONS.values()) else "permission_missing"
    permission = IMPORT_TARGET_PERMISSIONS.get(target)
    if permission is None or not user.can(permission):
        return "permission_missing"
    return None


def import_targets(db: Session, user: CurrentUser, settings: Platform | None = None) -> list[str]:
    """Ziele, die die Person gerade über den Assistenten importieren kann."""
    settings = settings or platform(db)
    if import_reason(db, user, settings, target=None) is not None:
        return []
    return [target for target, permission in IMPORT_TARGET_PERMISSIONS.items() if user.can(permission)]


HISTORY_DAYS = (0, 7, 30)


def set_tenant_history(db: Session, tenant_id: int, days: int, *, actor_user_id: int) -> None:
    """Verlauf der Organisation (1630): 0 = kein Verlauf (Standard), 7 oder 30 Tage. Verkürzen oder
    Ausschalten löscht sofort, was ausserhalb der neuen Frist liegt (kein Knopf zum Aufräumen)."""
    if days not in HISTORY_DAYS:
        raise ValueError("history_days")
    _upsert_tenant(db, tenant_id, {"history_days": days, "updated_by": actor_user_id})
    from app.assistant import history

    history.purge_tenant(db, tenant_id, history.retention_days(db, tenant_id))


def set_tenant_pilot(db: Session, tenant_id: int, pilot: bool) -> None:
    """Nur Plattform-Administration (Systemkontext)."""
    _upsert_tenant(db, tenant_id, {"pilot": pilot})


def set_tenant_cost_cap(db: Session, tenant_id: int, *, override: bool, cost_cap_rp: int | None) -> None:
    """Kostendeckel der Organisation (1605). Nur Plattform-Administration (Systemkontext; mit
    gebundenem Mandanten hält der Wächter-Trigger die Spalten fest). ``override`` = False: Standard
    des Abos gilt wieder (der gespeicherte Wert wird geleert)."""
    _upsert_tenant(db, tenant_id, {"cost_cap_override": override, "cost_cap_rp": cost_cap_rp if override else None})


def offer_reason(db: Session, user: CurrentUser, settings: Platform | None = None) -> str | None:
    """Warum die Organisation den Assistenten gerade nicht einschalten/nutzen kann (unabhängig von
    ihrem eigenen Opt-in). None = angeboten."""
    settings = settings or platform(db)
    if not provider.configured():
        return "not_configured"
    if settings.availability == "none":
        return "platform_off"
    if not user.has_feature(F.ASSISTANT):
        return "feature_not_booked"
    if settings.availability == "pilot":
        row = tenant_row(db, user.current_tenant_id)
        if row is None or not row.pilot:
            return "not_in_pilot"
    return None


def availability_reason(db: Session, user: CurrentUser, settings: Platform | None = None) -> str | None:
    """Warum die Person gerade nicht fragen kann (None = kann fragen). Reihenfolge: Plattform,
    Abo, Pilot, Organisation, Notschalter, Recht."""
    settings = settings or platform(db)
    reason = offer_reason(db, user, settings)
    if reason is not None:
        return reason
    row = tenant_row(db, user.current_tenant_id)
    if row is None or not row.enabled:
        return "tenant_disabled"
    if settings.paused:
        return "paused"
    # Plattform-Monatsbudget erreicht: sofort wie Notschalter (der Job setzt ihn innert Minuten)
    from app.assistant import credits

    if credits.budget_reached(db, settings.monthly_budget_chf):
        return "paused"
    if not user.can(P.ASSISTANT_USE):
        return "permission_missing"
    return None


def data_offer_reason(db: Session, user: CurrentUser, settings: Platform | None = None) -> str | None:
    """Warum die Organisation Datenfragen gerade nicht einschalten/nutzen kann (unabhängig von ihrem
    zweiten Opt-in). Reihenfolge (Plan A2 5): Anbieter -> Plattform Datenfragen -> Abo -> Pilot ->
    Hilfe der Organisation eingeschaltet. None = angeboten."""
    settings = settings or platform(db)
    if not provider.configured():
        return "not_configured"
    if settings.data_availability == "none":
        return "platform_off"
    if not user.has_feature(F.ASSISTANT):
        return "feature_not_booked"
    row = tenant_row(db, user.current_tenant_id)
    if settings.data_availability == "pilot" and (row is None or not row.pilot):
        return "not_in_pilot"
    if row is None or not row.enabled:
        return "assistant_disabled"
    return None


@dataclass(frozen=True)
class DataAccess:
    """Ergebnis der Vorprüfung einer Datenfrage: ``reason`` None = erlaubt."""

    reason: str | None
    areas: frozenset[str] = frozenset()
    confidential: bool = False
    # Finanzzahlen (1.18): die Organisation erlaubt Fragen zu Finanzzahlen (nur Summen und Anzahlen).
    # Nur mit ``confidential`` sinnvoll; das Datenwerkzeug (Paket KI-Finanzzahlen) dockt hier an.
    finance: bool = False


def data_access(db: Session, user: CurrentUser, settings: Platform | None = None) -> DataAccess:
    """Kann die Person Datenfragen stellen? Nach ``availability_reason`` (Hilfe) zusätzlich:
    Plattform Datenfragen, Pilot, Organisation Datenfragen, Recht ``assistant.data``, mindestens ein
    Bereich mit Leserecht. ``confidential``: die Organisation erlaubt vertrauliche Inhalte mit
    Bestätigung je Frage (die Stufe der Person entscheidet erst die Werkzeug-Phase)."""
    settings = settings or platform(db)
    reason = data_offer_reason(db, user, settings)
    if reason in ("not_configured", "feature_not_booked", "assistant_disabled"):
        # In der Frage selbst schon von availability_reason abgefangen; hier als «aus» behandeln
        reason = "platform_off" if reason == "not_configured" else "tenant_disabled"
    if reason is not None:
        return DataAccess(reason=reason)
    row = tenant_row(db, user.current_tenant_id)
    if row is None or not row.data_enabled:
        return DataAccess(reason="tenant_disabled")
    if not user.can(P.ASSISTANT_DATA):
        return DataAccess(reason="permission_missing")
    from app.claude_access.constants import AREA_PERMISSION

    areas = set(area for area in (row.data_areas or []) if area in DATA_AREAS and user.can(AREA_PERMISSION[area]))
    # Finanzzahlen (1.18, Paket FK): eigener Org-Schalter (``data_finance``, #519), kein Eintrag in
    # ``data_areas``. ``finance`` bleibt der Org-Entscheid (nur mit «vertraulich»). Der Assistenten-Bereich
    # «finance» (Werkzeug ``finance_numbers``) kommt zusätzlich nur dazu, wenn die Person Leserecht Finanzen
    # hat und das Finanzmodul gebucht ist; er darf allein stehen (auch ohne andere Datenbereiche).
    finance_on = bool(row.data_finance and row.data_confidential)
    if finance_on and user.can(P.FINANCES_READ) and user.has_feature(F.FINANCE):
        areas.add("finance")
    if not areas:
        return DataAccess(reason="area_none")
    # 1.19: Personen-Stammdaten und Zugriffe anderer Personen folgen den Rechten der Person in der App
    # (Personenseite bzw. «Logins & Rollen»), kein eigener Bereich der Organisation; nur zusammen mit
    # mindestens einem freigegebenen Datenbereich. Zugriffe nur aus einer Sitzung mit zweitem Faktor.
    if user.can(P.PARTICIPANTS_READ):
        areas.add("people")
    if user.can(P.ACCESS_MANAGE) and user.mfa_verified:
        areas.add("access")
    # 1.19 (P9): Projekte ebenso nach den Rechten der Person (Projekte ansehen, Abo-Funktion mindestens lesend)
    if user.can(P.PROJECTS_READ) and user.has_feature(F.PROJECTS, write=False):
        areas.add("projects")
    # 1.20 (N8): das eigene Konto (Rollen, Abo, Kontingent, Schalter) - jede Person mit Datenfragen
    areas.add("account")
    # 1.20 (N4, Entscheid A4 b): Abgaben-Stand ohne Inhalte, nach dem Leserecht Abgaben der Person (Abo-Funktion gebucht)
    if user.can(P.SUBMISSIONS_READ) and user.has_feature(F.ABGABEBOX, write=False):
        areas.add("submission_status")
    return DataAccess(reason=None, areas=frozenset(areas), confidential=bool(row.data_confidential),
                      finance=finance_on)


def credits(stage: StageModel, tokens_in: int, tokens_out: int) -> int:
    """Credits aus dem Verbrauch (aufgerundet, mindestens 1 bei Verbrauch)."""
    value = tokens_in / 1000 * stage.weight_in + tokens_out / 1000 * stage.weight_out
    return max(1, math.ceil(value)) if tokens_in or tokens_out else 0
