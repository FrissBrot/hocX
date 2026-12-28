"""Eigene Zeiterfassung für den KI-Assistenten (hocX 1.19, Entscheid 28.12.2026 «nur eigene Zeit») - nur lesend,
nur Kanal ``assistant``.

**Nur die fragende Person**: ``person_user_id`` = Person der Frage - wie ``time_service.EntryFilter(mine=True)``.
Das sind auch Einträge, die jemand anderes für die Person erfasst hat (``entered_by``), nicht aber Einträge, die die
Person als Leitung für eine Person ohne Login erfasst hat (die gehören der anderen Person). Nie Zeiten anderer, auch
nicht als Leitung oder mit «Alle Zeiten ansehen» (kein Lesenachweis dafür im Kanal). Voraussetzung wie in der App:
Recht ``time.track`` und Abo-Funktion ``time_tracking`` mindestens lesend, dazu der Bereich «projects» des Kanals.

Gelesen wird ausschliesslich die Sicht ``v_assistant_time_entry`` (Migration 2420, Eigentümer ``hocx_app``): ohne
Sätze, Beschreibungen, Korrekturbegründungen. Projekte oberhalb der Stufe der Werkzeug-Session sind dort ohne
Projekt/Tätigkeit/Begründung und mit ``level_hidden`` markiert; ihre Stunden zählen als «nicht angezeigt».
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.claude_access.context import ToolContext
from app.core.permissions import P

AREA = "projects"
STATUSES = ("draft", "submitted", "approved", "rejected", "billed")

_COLUMNS = ("e.public_id, e.work_date, e.minutes, e.rounded_minutes, e.billable, e.status, e.level_hidden, "
            "e.project_id, e.project_public_id, e.project_number, e.project_title, e.project_level, e.activity_name, e.reject_reason")


def allowed(principal: ToolContext) -> bool:
    user = principal.user
    return (user.user_id is not None and principal.area_denial(AREA) is None and user.can(P.TIME_TRACK)
            and user.has_feature("time_tracking", write=False))


@dataclass(frozen=True)
class Filter:
    date_from: date | None = None
    date_to: date | None = None
    project_id: uuid.UUID | None = None
    status: str | None = None


def _where(principal: ToolContext, flt: Filter) -> tuple[str, dict]:
    clauses = ["e.tenant_id = :tenant", "e.person_user_id = :person"]
    params: dict = {"tenant": principal.tenant_id, "person": principal.user.user_id}
    if flt.date_from is not None:
        clauses.append("e.work_date >= :date_from")
        params["date_from"] = flt.date_from
    if flt.date_to is not None:
        clauses.append("e.work_date <= :date_to")
        params["date_to"] = flt.date_to
    if flt.project_id is not None:
        clauses.append("e.project_public_id = :project")
        params["project"] = flt.project_id
    if flt.status is not None:
        clauses.append("e.status = :status")
        params["status"] = flt.status
    return " AND ".join(clauses), params


def totals(db: Session, principal: ToolContext, flt: Filter) -> list:
    """Anzahl und Minuten je Status und Sichtbarkeit (``level_hidden``)."""
    where, params = _where(principal, flt)
    sql = f"SELECT e.status, e.level_hidden, count(*)::bigint AS entries, COALESCE(sum(e.rounded_minutes), 0)::bigint AS rounded FROM public.v_assistant_time_entry e WHERE {where} GROUP BY e.status, e.level_hidden"  # sql-ok: feste Bedingungen aus _where, Werte gebunden
    return list(db.execute(text(sql), params))


def by_project(db: Session, principal: ToolContext, flt: Filter, limit: int) -> list:
    """Stunden je Projekt (ohne Rückgewiesene), grösste zuerst; nur sichtbare Projekte."""
    where, params = _where(principal, flt)
    sql = f"SELECT e.project_id, e.project_public_id, e.project_number, e.project_title, e.project_level, count(*)::bigint AS entries, COALESCE(sum(e.rounded_minutes), 0)::bigint AS rounded FROM public.v_assistant_time_entry e WHERE {where} AND e.status <> 'rejected' AND NOT e.level_hidden GROUP BY e.project_id, e.project_public_id, e.project_number, e.project_title, e.project_level ORDER BY rounded DESC, e.project_number LIMIT :limit"  # sql-ok: feste Bedingungen aus _where, Werte gebunden
    return list(db.execute(text(sql), {**params, "limit": limit}))


def entries(db: Session, principal: ToolContext, flt: Filter, *, offset: int, limit: int) -> list:
    where, params = _where(principal, flt)
    sql = f"SELECT {_COLUMNS} FROM public.v_assistant_time_entry e WHERE {where} AND NOT e.level_hidden ORDER BY e.work_date DESC, e.id DESC OFFSET :offset LIMIT :limit"  # sql-ok: feste Spalten/Bedingungen, Werte gebunden
    return list(db.execute(text(sql), {**params, "offset": offset, "limit": limit}))


@dataclass(frozen=True)
class Settings:
    """Regeln der Organisation für die Erfassung (Migration 2470): Rundung, «Text ist Pflicht», Wochen-Erinnerung."""

    rounding_unit: int = 15
    text_required: bool = False
    week_reminder: bool = True


def settings(db: Session, principal: ToolContext) -> Settings:
    """Aus der Sicht ``v_assistant_time_settings`` (nur der eigene Mandant); ohne Zeile die Vorgaben der App."""
    row = db.execute(text("SELECT s.rounding_unit, s.text_required, s.week_reminder FROM public.v_assistant_time_settings s "
                          "WHERE s.tenant_id = :tenant"), {"tenant": principal.tenant_id}).first()
    if row is None:
        return Settings()
    return Settings(rounding_unit=int(row.rounding_unit), text_required=bool(row.text_required), week_reminder=bool(row.week_reminder))
