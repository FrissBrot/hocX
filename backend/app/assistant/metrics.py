"""Kennzahlen des KI-Assistenten für die Plattform-Konsole (Betrieb › Assistent).

Nur Zahlen und Fehlercodes, nie Inhalte (PRUEFUNG v2, «Nur Zahlen und Kosten»): Anzahl Fragen,
Ergebnis, Bereich der Seite (nicht das Thema der Frage), Daumen, Dauer, Tokens, Credits. Der
Bereich erscheint nur über alle Organisationen zusammengefasst. Läuft im Plattformkontext.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Date, Integer, case, cast, func, select, true
from sqlalchemy.orm import Session

from app.core.features_generated import F
from app.models import (
    AssistantCreditPackage, AssistantQuestion, AssistantTenant, AssistantUsageMonth, Plan, Tenant, TenantAssistantCreditPackage, TenantFeature,
)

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


# Kleinste Zelle der Aufschlüsselung (darunter: Zeile «andere»)
MIN_CELL = 5


def feedback_breakdown(db: Session, *, since: datetime) -> list[dict[str, Any]]:
    """1.19 (QW6, Analyse Q2): Rückmeldungen je Pfad, Ergebnis und Stufe über alle Organisationen - Fragen,
    Daumen hoch/runter und die festen Gründe zu Daumen runter. Nur Zahlen aus der Zählzeile (keine Inhalte)."""
    from app.assistant.service import FEEDBACK_REASONS

    columns = [func.count(), func.count().filter(Q.feedback == 1), func.count().filter(Q.feedback == -1)]
    columns += [func.count().filter(Q.feedback == -1, Q.feedback_reason == reason) for reason in FEEDBACK_REASONS]
    rows = db.execute(
        select(Q.path, Q.outcome, Q.stage, *columns).where(Q.at >= since)
        .group_by(Q.path, Q.outcome, Q.stage).order_by(func.count().desc(), Q.path, Q.outcome).limit(100)
    ).all()
    result: list[dict[str, Any]] = []
    other = {"path": "other", "outcome": "other", "stage": "none", "questions": 0, "up": 0, "down": 0,
             "reasons": {reason: 0 for reason in FEEDBACK_REASONS}}
    for path, outcome, stage, total, up, down, *rest in rows:
        row = {"path": path, "outcome": outcome, "stage": stage or "none", "questions": _int(total), "up": _int(up), "down": _int(down),
               "reasons": {reason: _int(value) for reason, value in zip(FEEDBACK_REASONS, rest, strict=True)}}
        if row["questions"] < MIN_CELL:
            # Kleine Zellen zusammengefasst (Security-Review): keine Zuordnung einzelner Fragen zu einer Organisation
            for key in ("questions", "up", "down"):
                other[key] += row[key]
            for reason in FEEDBACK_REASONS:
                other["reasons"][reason] += row["reasons"][reason]
        else:
            result.append(row)
    if other["questions"]:
        result.append(other)
    return result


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


def _package_sums(db: Session) -> dict[int, tuple[int, int]]:
    """Je Organisation: «Fragen» aus Paketen je Monat und Erlös in Rappen je Monat (anteiliger
    Paketpreis: Monatspreis, sonst Jahrespreis / 12)."""
    P, T = AssistantCreditPackage, TenantAssistantCreditPackage
    monthly = func.coalesce(P.price_monthly_rp, func.round(P.price_yearly_rp / 12.0), 0)
    rows = db.execute(
        select(T.tenant_id, func.sum(P.credits * T.quantity), func.sum(monthly * T.quantity))
        .select_from(T).join(P, P.code == T.package_code).group_by(T.tenant_id)
    ).all()
    return {int(row[0]): (_int(row[1]), _int(row[2])) for row in rows}


def usage_month(db: Session, *, month: date, limit: int = 200) -> list[dict[str, Any]]:
    """B1/B2: Monatskonto je Organisation (Monat) - Kontingent (Abo + Pakete), abgebucht, reserviert,
    Fragen, gemessene Credits, Einkauf, Erlös (anteiliger Paketpreis) und Marge. Nur Plattform
    (Kosten/Marge), nie Inhalte oder Personen. Organisationen mit Paket erscheinen auch ohne Verbrauch."""
    U = AssistantUsageMonth
    packages = _package_sums(db)
    with_usage = select(U.tenant_id).where(U.month == month)
    tenant_ids = select(Tenant.id).where(Tenant.id.in_(with_usage) | Tenant.id.in_(list(packages) or [-1]))
    rows = db.execute(
        select(Tenant.id, Tenant.public_id, Tenant.name, Plan.included_assistant_credits, U.booked, U.reserved, U.measured, U.cost_uchf,
               U.questions_help, U.questions_data, U.questions_deep, U.questions_free,
               case((AssistantTenant.cost_cap_override.is_(True), AssistantTenant.cost_cap_rp), else_=Plan.assistant_cost_cap_rp))
        .select_from(Tenant).outerjoin(U, (U.tenant_id == Tenant.id) & (U.month == month))
        .outerjoin(Plan, Plan.code == Tenant.plan_code)
        .outerjoin(AssistantTenant, AssistantTenant.tenant_id == Tenant.id)
        .where(Tenant.id.in_(tenant_ids))
        .order_by(func.coalesce(U.cost_uchf, 0).desc(), Tenant.name)
        .limit(limit)
    ).all()
    result = []
    for row in rows:
        package_credits, revenue_rp = packages.get(int(row[0]), (0, 0))
        quota = _int(row[3]) + package_credits
        cost_uchf = _int(row[7])
        result.append({
            "id": str(row[1]), "name": row[2], "quota": quota, "plan_quota": _int(row[3]), "package_quota": package_credits,
            "used": _int(row[4]), "reserved": _int(row[5]), "percent": round(_int(row[4]) * 100 / quota, 1) if quota else None,
            "measured": _int(row[6]), "cost_chf": round(cost_uchf / 1_000_000, 4),
            "questions": _int(row[8]) + _int(row[9]) + _int(row[10]), "free": _int(row[11]),
            "questions_help": _int(row[8]), "questions_data": _int(row[9]), "questions_deep": _int(row[10]),
            # B2: Erlös = anteiliger Paketpreis des Monats, Marge = Erlös - Einkauf (CHF)
            "revenue_chf": round(revenue_rp / 100, 2), "margin_chf": round(revenue_rp / 100 - cost_uchf / 1_000_000, 4),
            # 1605: wirksamer Kostendeckel (Rappen, None = keiner) und ob erreicht
            "cap_rp": row[12], "cap_reached": row[12] is not None and cost_uchf >= row[12] * 10_000,
        })
    return result


def breakdown(db: Session, *, since: datetime) -> dict[str, Any]:
    """B2: Aufteilung über alle Organisationen aus den A2-Spalten der Zählzeile - Fragen und Tokens je
    Stufe, Werkzeugaufrufe (Summe, Schnitt je Datenfrage), Fragen mit bestätigten vertraulichen
    Inhalten, gesendete Platzhalter je Typ. Nur Zahlen."""
    stages = []
    for stage, total, tools, tokens_in, tokens_out, confidential in db.execute(
        select(Q.stage, func.count(), func.coalesce(func.sum(Q.tool_calls), 0), func.coalesce(func.sum(Q.tokens_in), 0),
               func.coalesce(func.sum(Q.tokens_out), 0), func.count().filter(Q.confidential.is_(True)))
        .where(Q.at >= since).group_by(Q.stage).order_by(Q.stage)
    ).all():
        stages.append({"stage": stage or "none", "questions": _int(total), "tool_calls": _int(tools),
                       "tool_calls_avg": round(_int(tools) / _int(total), 2) if total else 0.0,
                       "tokens_in": _int(tokens_in), "tokens_out": _int(tokens_out), "confidential": _int(confidential)})
    entries = func.jsonb_each_text(Q.placeholders).table_valued("key", "value").render_derived(with_types=False)
    placeholders = [
        {"type": key, "count": _int(total)}
        for key, total in db.execute(
            select(entries.c.key, func.sum(cast(entries.c.value, Integer)))
            .select_from(Q).join(entries, true())
            .where(Q.at >= since, Q.placeholders.is_not(None), func.jsonb_typeof(Q.placeholders) == "object",
                   entries.c.value.op("~")("^[0-9]{1,9}$"))
            .group_by(entries.c.key).order_by(func.sum(cast(entries.c.value, Integer)).desc())
        ).all()
    ]
    return {"stages": stages, "placeholders": placeholders}


# Warnschwellen der Kennzahlen (1.20, Q3): Anteil «nichts gefunden» bzw. «Gründlicher» an den Datenfragen
WARN_NO_SOURCE_PERCENT = 40.0
WARN_DEEP_PERCENT = 20.0


def quality(db: Session, *, since: datetime) -> dict[str, Any]:
    """1.20 (Q3): Kennzahlen über alle Organisationen - Anteil «nichts gefunden» und «Gründlicher» an den Datenfragen,
    abgebuchte Fragen je beantworteter Datenfrage, mittlere Dauer, Rückfragen; mit Warnung über der Schwelle. Nur
    Zahlen der Zählzeile."""
    row = db.execute(
        select(func.count().filter(Q.path == "data"),
               func.count().filter(Q.path == "data", Q.outcome == "no_source"),
               func.count().filter(Q.path == "data", Q.stage == "L"),
               func.count().filter(Q.path == "data", Q.outcome == "answered"),
               func.coalesce(func.sum(Q.credits).filter(Q.path == "data", Q.outcome == "answered"), 0),
               func.avg(Q.duration_ms).filter(Q.path == "data"),
               func.count().filter(Q.outcome == "clarify"),
               func.count().filter(Q.topic == "my_week"))
        .where(Q.at >= since)
    ).one()
    data, no_source, deep, answered, credits, duration, clarify, my_week = row

    def share(part: Any) -> float | None:
        return round(100.0 * _int(part) / _int(data), 1) if _int(data) else None

    no_source_percent, deep_percent = share(no_source), share(deep)
    return {
        "data_questions": _int(data), "no_source_percent": no_source_percent, "deep_percent": deep_percent,
        "credits_per_answer": round(_int(credits) / _int(answered), 2) if _int(answered) else None,
        "avg_ms": _int(round(duration)) if duration is not None else 0, "clarify": _int(clarify), "my_week": _int(my_week),
        "warn_no_source": no_source_percent is not None and no_source_percent > WARN_NO_SOURCE_PERCENT,
        "warn_deep": deep_percent is not None and deep_percent > WARN_DEEP_PERCENT,
    }


def topics(db: Session, *, since: datetime, limit: int = 40) -> list[dict[str, Any]]:
    """1.20 (Q4, A11 b): Fragen je Themen-Code über alle Organisationen - gestellt, beantwortet, nichts gefunden,
    Daumen runter. Kleine Zellen (< MIN_CELL) als «other» zusammengefasst."""
    rows = db.execute(
        select(Q.topic, func.count(), func.count().filter(Q.outcome == "answered"),
               func.count().filter(Q.outcome == "no_source"), func.count().filter(Q.feedback == -1))
        .where(Q.at >= since).group_by(Q.topic).order_by(func.count().desc()).limit(limit)
    ).all()
    result: list[dict[str, Any]] = []
    other = {"topic": "other", "questions": 0, "answered": 0, "no_source": 0, "down": 0}
    for topic, total, answered, no_source, down in rows:
        topic = topic or "other"
        item = {"topic": topic, "questions": _int(total), "answered": _int(answered), "no_source": _int(no_source), "down": _int(down)}
        if item["questions"] < MIN_CELL or topic == "other":
            for key in ("questions", "answered", "no_source", "down"):
                other[key] += item[key]
        else:
            result.append(item)
    if other["questions"]:
        result.append(other)
    return result
