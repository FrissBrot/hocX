"""Kennzahlen des KI-Assistenten für die Plattform-Konsole (Betrieb › Assistent).

Nur Zahlen und Fehlercodes, nie Inhalte (PRUEFUNG v2, «Nur Zahlen und Kosten»): Anzahl Fragen,
Ergebnis, Bereich der Seite (nicht das Thema der Frage), Daumen, Dauer, Tokens, Credits. Der
Bereich erscheint nur über alle Organisationen zusammengefasst. Läuft im Plattformkontext.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Date, case, cast, func, select
from sqlalchemy.orm import Session

from app.core.features_generated import F
from app.models import AssistantQuestion, AssistantTenant, AssistantUsageMonth, Plan, Tenant, TenantFeature

Q = AssistantQuestion


def _int(value: Any) -> int:
    return int(value or 0)


def overview(db: Session, *, now: datetime | None = None) -> dict[str, Any]:
    now = now or datetime.now(UTC)
    day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = day_start.replace(day=1)
    day_ago = now - timedelta(hours=24)

    def count(*conditions) -> int:
        return _int(db.scalar(select(func.count()).select_from(Q).where(*conditions)))

    durations = db.execute(
        select(func.percentile_cont(0.5).within_group(Q.duration_ms), func.percentile_cont(0.95).within_group(Q.duration_ms))
        .where(Q.at >= day_ago, Q.path != "rule")
    ).one()
    month = db.execute(
        select(func.count(), func.coalesce(func.sum(Q.credits), 0), func.coalesce(func.sum(Q.tokens_in), 0),
               func.coalesce(func.sum(Q.tokens_out), 0))
        .where(Q.at >= month_start)
    ).one()
    return {
        "tenants_enabled": _int(db.scalar(select(func.count()).select_from(AssistantTenant).where(AssistantTenant.enabled.is_(True)))),
        "tenants_pilot": _int(db.scalar(select(func.count()).select_from(AssistantTenant).where(AssistantTenant.pilot.is_(True)))),
        "tenants_with_feature": _int(db.scalar(select(func.count()).select_from(TenantFeature).where(
            TenantFeature.feature_code == F.ASSISTANT.value, TenantFeature.access == "full"))),
        "questions_today": count(Q.at >= day_start),
        "questions_month": _int(month[0]),
        "credits_month": _int(month[1]),
        "tokens_in_month": _int(month[2]),
        "tokens_out_month": _int(month[3]),
        "errors_24h": count(Q.at >= day_ago, Q.outcome == "error"),
        "questions_24h": count(Q.at >= day_ago),
        "p50_ms_24h": _int(durations[0]),
        "p95_ms_24h": _int(durations[1]),
    }


def outcomes(db: Session, *, since: datetime) -> dict[str, int]:
    rows = db.execute(select(Q.outcome, func.count()).where(Q.at >= since).group_by(Q.outcome)).all()
    return {outcome: _int(total) for outcome, total in rows}


def areas(db: Session, *, since: datetime, limit: int = 12) -> list[dict[str, Any]]:
    """Bereich der Seite beim Fragen, über alle Organisationen zusammengefasst."""
    rows = db.execute(
        select(Q.area, func.count().label("total")).where(Q.at >= since).group_by(Q.area).order_by(func.count().desc()).limit(limit)
    ).all()
    return [{"area": area, "questions": _int(total)} for area, total in rows]


def feedback(db: Session, *, since: datetime) -> dict[str, int]:
    row = db.execute(
        select(func.count().filter(Q.feedback == 1), func.count().filter(Q.feedback == -1)).where(Q.at >= since)
    ).one()
    return {"up": _int(row[0]), "down": _int(row[1])}


def errors(db: Session, *, since: datetime) -> list[dict[str, Any]]:
    rows = db.execute(
        select(Q.error_code, func.count()).where(Q.at >= since, Q.outcome == "error").group_by(Q.error_code).order_by(func.count().desc())
    ).all()
    return [{"code": code or "unknown", "count": _int(total)} for code, total in rows]


def daily(db: Session, *, since: date) -> list[dict[str, Any]]:
    day = cast(func.timezone("UTC", Q.at), Date)
    rows = db.execute(
        select(day.label("day"), func.count().label("questions"),
               func.count().filter(Q.outcome == "answered").label("answered"),
               func.count().filter(Q.outcome == "no_source").label("no_source"),
               func.count().filter(Q.outcome == "error").label("errors"))
        .where(Q.at >= datetime.combine(since, datetime.min.time(), UTC))
        .group_by(day).order_by(day)
    ).all()
    by_day = {row.day: row for row in rows}
    result = []
    current = since
    today = datetime.now(UTC).date()
    while current <= today:
        row = by_day.get(current)
        result.append({"day": current, "questions": _int(row.questions if row else 0), "answered": _int(row.answered if row else 0),
                       "no_source": _int(row.no_source if row else 0), "errors": _int(row.errors if row else 0)})
        current += timedelta(days=1)
    return result


def tenants(db: Session, *, since: datetime, limit: int = 200) -> list[dict[str, Any]]:
    """Organisationen mit Freigabe, Pilot oder Verbrauch: Betriebszahlen wie beim Speicher."""
    usage = (
        select(Q.tenant_id.label("tenant_id"), func.count().label("questions"), func.coalesce(func.sum(Q.credits), 0).label("credits"))
        .where(Q.at >= since).group_by(Q.tenant_id).subquery()
    )
    rows = db.execute(
        select(Tenant.public_id, Tenant.name, AssistantTenant.enabled, AssistantTenant.pilot, usage.c.questions, usage.c.credits)
        .select_from(Tenant)
        .outerjoin(AssistantTenant, AssistantTenant.tenant_id == Tenant.id)
        .outerjoin(usage, usage.c.tenant_id == Tenant.id)
        .where((AssistantTenant.tenant_id.is_not(None)) | (usage.c.tenant_id.is_not(None)))
        .order_by(func.coalesce(usage.c.questions, 0).desc(), Tenant.name)
        .limit(limit)
    ).all()
    return [{"id": str(row[0]), "name": row[1], "enabled": bool(row[2]), "pilot": bool(row[3]), "questions": _int(row[4]),
             "credits": _int(row[5])} for row in rows]


def cost_caps(db: Session, *, month: date, limit: int = 200) -> list[dict[str, Any]]:
    """1605: Organisationen mit eigenem Kostendeckel (Konsole) - Deckel, Standard des Abos, Einkauf im
    Monat und ob erreicht. Nur Plattform."""
    U = AssistantUsageMonth
    rows = db.execute(
        select(Tenant.public_id, Tenant.name, AssistantTenant.cost_cap_rp, Plan.assistant_cost_cap_rp, U.cost_uchf)
        .select_from(AssistantTenant).join(Tenant, Tenant.id == AssistantTenant.tenant_id)
        .outerjoin(Plan, Plan.code == Tenant.plan_code)
        .outerjoin(U, (U.tenant_id == AssistantTenant.tenant_id) & (U.month == month))
        .where(AssistantTenant.cost_cap_override.is_(True))
        .order_by(Tenant.name)
        .limit(limit)
    ).all()
    return [{"id": str(row[0]), "name": row[1], "cap_rp": row[2], "plan_cap_rp": row[3],
             "cost_chf": round(_int(row[4]) / 1_000_000, 4),
             "reached": row[2] is not None and _int(row[4]) >= row[2] * 10_000} for row in rows]


def usage_month(db: Session, *, month: date, limit: int = 200) -> list[dict[str, Any]]:
    """B1: Monatskonto je Organisation (laufender Monat) - Kontingent, abgebucht, reserviert, Fragen,
    gemessene Credits und Einkauf. Nur Plattform (Kosten/Marge), nie Inhalte oder Personen."""
    U = AssistantUsageMonth
    rows = db.execute(
        select(Tenant.public_id, Tenant.name, Plan.included_assistant_credits, U.booked, U.reserved, U.measured, U.cost_uchf,
               U.questions_help, U.questions_data, U.questions_deep, U.questions_free,
               case((AssistantTenant.cost_cap_override.is_(True), AssistantTenant.cost_cap_rp), else_=Plan.assistant_cost_cap_rp))
        .select_from(U).join(Tenant, Tenant.id == U.tenant_id).outerjoin(Plan, Plan.code == Tenant.plan_code)
        .outerjoin(AssistantTenant, AssistantTenant.tenant_id == U.tenant_id)
        .where(U.month == month)
        .order_by(U.cost_uchf.desc(), Tenant.name)
        .limit(limit)
    ).all()
    return [{"id": str(row[0]), "name": row[1], "quota": _int(row[2]), "used": _int(row[3]), "reserved": _int(row[4]),
             "measured": _int(row[5]), "cost_chf": round(_int(row[6]) / 1_000_000, 4),
             "questions": _int(row[7]) + _int(row[8]) + _int(row[9]), "free": _int(row[10]),
             # 1605: wirksamer Kostendeckel (Rappen, None = keiner) und ob erreicht
             "cap_rp": row[11], "cap_reached": row[11] is not None and _int(row[6]) >= row[11] * 10_000} for row in rows]
