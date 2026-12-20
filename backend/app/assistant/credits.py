"""Kontingent und Zählung des KI-Assistenten (B1, hocX 1.17, Migration 1600).

PRUEFUNG ``ki-assistent-A2-B-PRUEFUNG.md`` Abschnitt 4, Entscheide 14.12.:

- **Tarif je Stufe** (Anzeige «Fragen»): Hilfe = S, Daten = M, Gründlich = L, Werte in der
  Modelltabelle (``tariff``). Intern zusätzlich gemessene Credits (Tokens × Gewicht, alle Stufen
  inkl. Einordnung R) und Einkauf in Mikrofranken (Tokens × Preis je 1 Mio.) - nur für die Plattform.
- **Monatskonto** ``assistant_usage_month`` je Organisation und Kalendermonat (Schweizer Zeit),
  bleibt bestehen. Kontingent = ``plan.included_assistant_credits`` (NULL = keines) + Summe der
  gebuchten Pakete × Menge (B2, ``tenant_assistant_credit_package``).
- **Reservierung vor der Frage, Abrechnung danach:** ``reserve`` bucht den Tarif als ``reserved``
  mit einer einzigen bedingten UPDATE-Anweisung (Zeilensperre, unter READ COMMITTED nach dem
  Warten neu geprüft) - gleichzeitige Fragen überbuchen nie. ``settle``/``release`` ändern nur eine
  Reservierung im Zustand ``reserved``; eine Wiederholung bucht nie doppelt. Hängende
  Reservierungen (Absturz zwischen Reservierung und Abrechnung) gibt der Job ``assistant_credits``
  nach 15 Minuten frei.
- **Kontingent leer:** Datenfragen pausieren (``data_allowed``), Hilfe-Fragen laufen ohne Abbuchung
  weiter, begrenzt je Person und Tag (``help_used_today``).
- **«Gründlicher»** (A2): ``upgrade`` stockt eine Reservierung nur auf, wenn das Kontingent reicht.
- **Plattform-Monatsbudget** (CHF Einkauf): ``assistant_platform_month`` summiert den Einkauf aller
  Organisationen. Ist das Budget erreicht, lehnt ``budget_reached`` neue Fragen sofort ab und der
  Job setzt den Notschalter (Grund ``budget``); im neuen Monat hebt er ihn wieder auf.

- **Kostendeckel je Organisation** (1605): Einkauf der Organisation im Monat (``cost_uchf``, alle
  Stufen inkl. Gratis-Hilfe) gegen den Deckel in Rappen - Standard des Abos
  (``plan.assistant_cost_cap_rp``), je Organisation in der Konsole abweichend
  (``assistant_tenant.cost_cap_override``/``cost_cap_rp``). Erreicht pausiert der Assistent nur für
  diese Organisation (``cost_cap_reached``), bis zum neuen Monat.
- **Tageslimit Gratis-Hilfe atomar** (1605): ``take_help_slot`` zählt je Person und Tag mit einer
  einzigen bedingten UPSERT-Anweisung - parallele Anfragen überschreiten das Limit nie.

Kein Inhalt, keine Person in den Monatszahlen. ``reserve`` und ``upgrade`` schreiben sofort fest
(eigene kurze Transaktion), damit während des Modellaufrufs keine Zeilensperre gehalten wird.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.models import (
    AssistantCreditPackage, AssistantPlatform, AssistantPlatformMonth, AssistantTenant, AssistantUsageMonth, Plan, Tenant,
    TenantAssistantCreditPackage,
)

ZURICH = ZoneInfo("Europe/Zurich")
STALE_MINUTES = 15
CLOSED_RETENTION_DAYS = 2
HISTORY_MONTHS = 6
# Art der Frage -> Zählspalte im Monatskonto
KINDS = {"help": "questions_help", "data": "questions_data", "deep": "questions_deep"}
STAGE_KIND = {"S": "help", "M": "data", "L": "deep"}


def month_of(now: datetime | None = None) -> date:
    """Kalendermonat nach Schweizer Zeit (erster Tag)."""
    local = (now or datetime.now(UTC)).astimezone(ZURICH)
    return local.date().replace(day=1)


def _day_start(now: datetime | None = None) -> datetime:
    local = (now or datetime.now(UTC)).astimezone(ZURICH)
    return local.replace(hour=0, minute=0, second=0, microsecond=0)


def plan_quota(db: Session, tenant_id: int) -> int:
    """Gratis-Kontingent des Abos in «Fragen» (NULL/kein Abo = 0)."""
    value = db.scalar(
        select(Plan.included_assistant_credits).select_from(Tenant).join(Plan, Plan.code == Tenant.plan_code).where(Tenant.id == tenant_id)
    )
    return int(value or 0)


def tenant_packages(db: Session, tenant_id: int) -> list[dict]:
    """Gebuchte Assistent-Pakete der Organisation (B2): Code, Name, «Fragen» je Paket, Menge, Preis."""
    rows = db.execute(
        select(AssistantCreditPackage.code, AssistantCreditPackage.name, AssistantCreditPackage.credits, TenantAssistantCreditPackage.quantity,
               AssistantCreditPackage.price_monthly_rp, AssistantCreditPackage.price_yearly_rp)
        .select_from(TenantAssistantCreditPackage).join(AssistantCreditPackage, AssistantCreditPackage.code == TenantAssistantCreditPackage.package_code)
        .where(TenantAssistantCreditPackage.tenant_id == tenant_id)
        .order_by(AssistantCreditPackage.sort_order, AssistantCreditPackage.code)
    ).all()
    return [{"code": row[0], "name": row[1], "credits": int(row[2]), "quantity": int(row[3]), "price_monthly_rp": row[4],
             "price_yearly_rp": row[5]} for row in rows]


def package_quota(db: Session, tenant_id: int) -> int:
    """Summe der gebuchten Pakete × Menge in «Fragen» je Monat."""
    return int(db.scalar(
        select(func.coalesce(func.sum(AssistantCreditPackage.credits * TenantAssistantCreditPackage.quantity), 0))
        .select_from(TenantAssistantCreditPackage).join(AssistantCreditPackage, AssistantCreditPackage.code == TenantAssistantCreditPackage.package_code)
        .where(TenantAssistantCreditPackage.tenant_id == tenant_id)
    ) or 0)


def quota(db: Session, tenant_id: int) -> int:
    """Monatskontingent in «Fragen»: Gratis-Kontingent des Abos + gebuchte Pakete (B2)."""
    return plan_quota(db, tenant_id) + package_quota(db, tenant_id)


def _ensure_month(db: Session, tenant_id: int, month: date) -> None:
    db.execute(pg_insert(AssistantUsageMonth).values(tenant_id=tenant_id, month=month).on_conflict_do_nothing())


_RESERVE = text(
    """
    WITH m AS (
        UPDATE assistant_usage_month SET reserved = reserved + :amount, updated_at = now()
         WHERE tenant_id = :tenant_id AND month = :month AND booked + reserved + :amount <= :quota
        RETURNING tenant_id, month
    )
    INSERT INTO assistant_credit_hold (tenant_id, month, stage, amount)
    SELECT tenant_id, month, :stage, :amount FROM m
    RETURNING id
    """
)


def reserve(db: Session, tenant_id: int, *, stage: str, amount: int, quota_value: int, month: date | None = None) -> uuid.UUID | None:
    """Reserviert ``amount`` im Monatskonto und schreibt sofort fest. None = Kontingent reicht nicht
    (oder Tarif 0: dann ist nichts zu reservieren)."""
    if amount <= 0 or stage not in STAGE_KIND:
        return None
    month = month or month_of()
    _ensure_month(db, tenant_id, month)
    hold_id = db.scalar(_RESERVE, {"tenant_id": tenant_id, "month": month, "stage": stage, "amount": amount, "quota": quota_value})
    db.commit()
    return hold_id


_UPGRADE = text(
    """
    WITH h AS (
        SELECT id, tenant_id, month, amount FROM assistant_credit_hold
         WHERE id = :hold_id AND tenant_id = :tenant_id AND state = 'reserved' AND amount < :amount
         FOR UPDATE
    ), m AS (
        UPDATE assistant_usage_month u SET reserved = u.reserved + (:amount - h.amount), updated_at = now()
          FROM h
         WHERE u.tenant_id = h.tenant_id AND u.month = h.month
           AND u.booked + u.reserved + (:amount - h.amount) <= :quota
        RETURNING h.id
    )
    UPDATE assistant_credit_hold c SET amount = :amount, stage = :stage FROM m WHERE c.id = m.id
    RETURNING c.id
    """
)


def upgrade(db: Session, tenant_id: int, hold_id: uuid.UUID, *, stage: str, amount: int, quota_value: int) -> bool:
    """«Gründlicher» (A2): Reservierung auf den Tarif einer höheren Stufe aufstocken, nur wenn das
    Kontingent reicht. False = nicht hochstufen (die Antwort sagt es). Schreibt sofort fest."""
    if stage not in STAGE_KIND:
        raise ValueError("stage")
    done = db.scalar(_UPGRADE, {"hold_id": hold_id, "tenant_id": tenant_id, "stage": stage, "amount": amount, "quota": quota_value})
    db.commit()
    return done is not None


_SETTLE = text(
    """
    WITH h AS (
        UPDATE assistant_credit_hold SET state = :state, closed_at = now()
         WHERE id = :hold_id AND tenant_id = :tenant_id AND state = 'reserved'
        RETURNING tenant_id, month, amount
    )
    UPDATE assistant_usage_month u
       SET reserved = greatest(u.reserved - h.amount, 0), booked = u.booked + least(:charge, h.amount), updated_at = now()
      FROM h
     WHERE u.tenant_id = h.tenant_id AND u.month = h.month
    RETURNING least(:charge, h.amount)
    """
)


def settle(db: Session, tenant_id: int, hold_id: uuid.UUID, *, charge: int) -> int | None:
    """Reservierung abrechnen (``charge`` höchstens der reservierte Betrag). None = war nicht (mehr)
    reserviert - nichts gebucht. Läuft in der Transaktion der Zählzeile."""
    return db.scalar(_SETTLE, {"hold_id": hold_id, "tenant_id": tenant_id, "state": "settled", "charge": max(0, charge)})


def release(db: Session, tenant_id: int, hold_id: uuid.UUID) -> bool:
    """Reservierung verfallen lassen (keine Quelle, Absage, Fehler, Abbruch)."""
    return db.scalar(_SETTLE, {"hold_id": hold_id, "tenant_id": tenant_id, "state": "released", "charge": 0}) is not None


def available(db: Session, tenant_id: int, quota_value: int, month: date | None = None) -> int:
    """Frei verfügbare «Fragen» im Monat (Kontingent - abgebucht - reserviert). Nur lesend."""
    row = db.execute(
        select(AssistantUsageMonth.booked, AssistantUsageMonth.reserved)
        .where(AssistantUsageMonth.tenant_id == tenant_id, AssistantUsageMonth.month == (month or month_of()))
    ).one_or_none()
    used = (row[0] + row[1]) if row else 0
    return max(0, quota_value - used)


def data_allowed(db: Session, tenant_id: int, tariff: int, quota_value: int) -> bool:
    """Vorprüfung einer Datenfrage ohne Modellaufruf: reicht das Kontingent für den Tarif?"""
    return tariff <= 0 or available(db, tenant_id, quota_value) >= tariff


_HELP_SLOT = text(
    """
    INSERT INTO assistant_help_day AS h (tenant_id, user_id, day, count) VALUES (:tenant_id, :user_id, :day, 1)
    ON CONFLICT (tenant_id, user_id, day) DO UPDATE SET count = h.count + 1 WHERE h.count < :limit
    RETURNING h.count
    """
)


def help_day(now: datetime | None = None) -> date:
    return _day_start(now).date()


def take_help_slot(db: Session, tenant_id: int, user_id: int, *, limit: int, now: datetime | None = None) -> bool:
    """Eine Hilfe-Frage ohne Abbuchung im Tageslimit der Person belegen (Schweizer Tag). Eine einzige
    Anweisung mit Zeilensperre: gleichzeitige Anfragen zählen nacheinander, über ``limit`` gibt es
    keine. False = Limit erreicht. Schreibt sofort fest (vor dem Modellaufruf, wie ``reserve``)."""
    if limit <= 0:
        return False
    count = db.scalar(_HELP_SLOT, {"tenant_id": tenant_id, "user_id": user_id, "day": help_day(now), "limit": limit})
    db.commit()
    return count is not None


def help_used_today(db: Session, tenant_id: int, user_id: int, now: datetime | None = None) -> int:
    """Belegte Hilfe-Fragen ohne Abbuchung der Person heute (Anzeige/Tests). Nur lesend."""
    return int(db.scalar(text(
        "SELECT count FROM assistant_help_day WHERE tenant_id = :tenant_id AND user_id = :user_id AND day = :day"
    ), {"tenant_id": tenant_id, "user_id": user_id, "day": help_day(now)}) or 0)


# ── Kostendeckel je Organisation (1605) ─────────────────────────────────────────────────────


def cost_cap_rp(db: Session, tenant_id: int) -> int | None:
    """Wirksamer Deckel in Rappen: Abweichung der Organisation (Konsole) oder Standard des Abos.
    None = kein Deckel."""
    row = db.execute(
        select(AssistantTenant.cost_cap_override, AssistantTenant.cost_cap_rp).where(AssistantTenant.tenant_id == tenant_id)
    ).one_or_none()
    if row is not None and row[0]:
        return row[1]
    return db.scalar(
        select(Plan.assistant_cost_cap_rp).select_from(Tenant).join(Plan, Plan.code == Tenant.plan_code).where(Tenant.id == tenant_id)
    )


def tenant_cost_uchf(db: Session, tenant_id: int, month: date | None = None) -> int:
    return int(db.scalar(select(AssistantUsageMonth.cost_uchf).where(
        AssistantUsageMonth.tenant_id == tenant_id, AssistantUsageMonth.month == (month or month_of()))) or 0)


def cost_cap_reached(db: Session, tenant_id: int, month: date | None = None) -> bool:
    """Einkauf der Organisation im Monat hat den Deckel erreicht? Ohne Deckel nie. Nur lesend."""
    cap = cost_cap_rp(db, tenant_id)
    if cap is None:
        return False
    return tenant_cost_uchf(db, tenant_id, month) >= cap * 10_000


@dataclass
class Measured:
    tokens_in: int = 0
    tokens_out: int = 0
    credits: int = 0
    cost_uchf: int = 0


def record_usage(db: Session, tenant_id: int, *, kind: str, free: bool, measured: Measured,
                 quota_value: int | None = None, month: date | None = None) -> None:
    """Monatskonto (Zähler, gemessene Credits, Einkauf) und Plattform-Einkauf nachführen - in der
    Transaktion der Zählzeile. ``kind`` None-artig (``none``) zählt keine Frage (Gruss, Absage).

    ``quota_value`` ist das zum Zeitpunkt der Nutzung geltende Monats-Kontingent (Abo + gebuchte
    Pakete); es wird als Snapshot in die Monatszeile geschrieben (überschreibend, zählt nicht), damit
    vergangene Monate ihren damaligen Wert behalten (1840, Entscheid 18.12.). None lässt den Snapshot
    unverändert."""
    month = month or month_of()
    values = {"measured": measured.credits, "cost_uchf": measured.cost_uchf, "tokens_in": measured.tokens_in,
              "tokens_out": measured.tokens_out}
    if kind in KINDS:
        values[KINDS[kind]] = 1
        if free:
            values["questions_free"] = 1
    if not any(values.values()):
        return
    table = AssistantUsageMonth.__table__
    # Snapshot des Kontingents wird gesetzt (nicht addiert); die Zähler werden aufsummiert.
    overwrite = {"quota": quota_value} if quota_value is not None else {}
    stmt = pg_insert(AssistantUsageMonth).values(tenant_id=tenant_id, month=month, **values, **overwrite)
    db.execute(stmt.on_conflict_do_update(
        index_elements=[AssistantUsageMonth.tenant_id, AssistantUsageMonth.month],
        set_={**{key: table.c[key] + stmt.excluded[key] for key in values}, **overwrite, "updated_at": func.now()},
    ))
    if measured.cost_uchf:
        pstmt = pg_insert(AssistantPlatformMonth).values(month=month, cost_uchf=measured.cost_uchf)
        db.execute(pstmt.on_conflict_do_update(
            index_elements=[AssistantPlatformMonth.month],
            set_={"cost_uchf": AssistantPlatformMonth.__table__.c.cost_uchf + pstmt.excluded.cost_uchf, "updated_at": func.now()},
        ))


def platform_cost_uchf(db: Session, month: date | None = None) -> int:
    return int(db.scalar(select(AssistantPlatformMonth.cost_uchf).where(AssistantPlatformMonth.month == (month or month_of()))) or 0)


def budget_reached(db: Session, budget_chf: int | None, month: date | None = None) -> bool:
    """Plattform-Monatsbudget erreicht? Ohne Budget nie. Nur lesend (auch auf GET-Wegen)."""
    if budget_chf is None:
        return False
    return platform_cost_uchf(db, month) >= budget_chf * 1_000_000


def tenant_usage(db: Session, tenant_id: int, now: datetime | None = None) -> dict:
    """Anzeige für die Organisation (Einstellungen › Assistent): nur «Fragen», keine gemessenen
    Credits, kein Einkauf, keine Aufschlüsselung je Person. Nur lesend."""
    month = month_of(now)
    plan_value = plan_quota(db, tenant_id)
    packages = tenant_packages(db, tenant_id)
    quota_value = plan_value + sum(item["credits"] * item["quantity"] for item in packages)
    first = month
    for _ in range(HISTORY_MONTHS - 1):
        first = (first - timedelta(days=1)).replace(day=1)
    rows = {row.month: row for row in db.scalars(
        select(AssistantUsageMonth).where(AssistantUsageMonth.tenant_id == tenant_id, AssistantUsageMonth.month >= first)
    )}
    current = rows.get(month)
    used = current.booked if current else 0
    reserved = current.reserved if current else 0
    history = []
    cursor = first
    while cursor <= month:
        row = rows.get(cursor)
        # Monats-Kontingent als Snapshot (1840, Entscheid 18.12.): vergangene Monate behalten ihren
        # damaligen Wert (``row.quota``, von ``record_usage`` zur Nutzungszeit geschrieben). Fallback
        # auf das aktuelle Kontingent nur für Monate vor Einführung (kein Snapshot, ``quota`` NULL)
        # oder ohne jede Nutzung.
        history.append({"month": cursor.isoformat(), "used": row.booked if row else 0,
                        "questions": (row.questions_help + row.questions_data + row.questions_deep) if row else 0,
                        "quota": row.quota if (row is not None and row.quota is not None) else quota_value})
        cursor = (cursor + timedelta(days=32)).replace(day=1)
    return {
        "month": month.isoformat(), "quota": quota_value, "used": used, "reserved": reserved,
        # B2: Zusammensetzung (Abo + Pakete), ohne Einkauf
        "composition": {"plan": plan_value, "packages": [{key: item[key] for key in ("code", "name", "credits", "quantity")}
                                                         for item in packages]},
        "remaining": max(0, quota_value - used - reserved),
        "questions": {"help": current.questions_help if current else 0, "data": current.questions_data if current else 0,
                      "deep": current.questions_deep if current else 0, "free": current.questions_free if current else 0},
        "history": history,
        # Monatsgrenze der Organisation erreicht (Kostendeckel, 1605): Assistent pausiert bis Monatsende.
        # Nur Ja/Nein - Deckel und Einkauf bleiben intern.
        "limit_reached": cost_cap_reached(db, tenant_id, month),
    }


# ── Job assistant_credits (Systemkontext, alle Organisationen) ───────────────────────────────

_RELEASE_STALE = text(
    """
    WITH released AS (
        UPDATE assistant_credit_hold SET state = 'released', closed_at = now()
         WHERE state = 'reserved' AND created_at < :cutoff
        RETURNING tenant_id, month, amount
    ), sums AS (
        SELECT tenant_id, month, sum(amount) AS amount, count(*) AS holds FROM released GROUP BY tenant_id, month
    )
    UPDATE assistant_usage_month u SET reserved = greatest(u.reserved - sums.amount, 0), updated_at = now()
      FROM sums WHERE u.tenant_id = sums.tenant_id AND u.month = sums.month
    RETURNING sums.holds
    """
)
_DELETE_CLOSED = text("DELETE FROM assistant_credit_hold WHERE state <> 'reserved' AND closed_at < :cutoff")
_DELETE_HELP_DAYS = text("DELETE FROM assistant_help_day WHERE day < :cutoff")


def run(db: Session, now: datetime | None = None) -> dict[str, int]:
    """Job ``assistant_credits`` (alle 5 Minuten): hängende Reservierungen freigeben, abgeschlossene
    nach zwei Tagen löschen, Notschalter bei erreichtem Monatsbudget setzen und im neuen Monat
    wieder lösen. Idempotent."""
    from app.services.audit_service import AuditService

    now = now or datetime.now(UTC)
    month = month_of(now)
    released = sum(int(n) for n in db.scalars(_RELEASE_STALE, {"cutoff": now - timedelta(minutes=STALE_MINUTES)}))
    deleted = db.execute(_DELETE_CLOSED, {"cutoff": now - timedelta(days=CLOSED_RETENTION_DAYS)}).rowcount or 0
    # Tageszähler der Gratis-Hilfe (Personenbezug): nur heute und gestern werden gebraucht
    db.execute(_DELETE_HELP_DAYS, {"cutoff": help_day(now) - timedelta(days=CLOSED_RETENTION_DAYS)})
    paused = resumed = 0
    row = db.scalar(select(AssistantPlatform).where(AssistantPlatform.id.is_(True)).with_for_update())
    if row is not None:
        audit = AuditService()
        if row.paused and row.paused_reason == "budget" and (row.paused_month is None or row.paused_month < month) \
                and not budget_reached(db, row.monthly_budget_chf, month):
            row.paused, row.paused_reason, row.paused_month = False, None, None
            resumed = 1
            audit.log(db, action="assistant.budget_resumed", actor_email=None, entity_type="assistant_platform",
                      details={"month": month.isoformat()}, commit=False)
        elif not row.paused and budget_reached(db, row.monthly_budget_chf, month):
            row.paused, row.paused_reason, row.paused_month = True, "budget", month
            paused = 1
            pstmt = pg_insert(AssistantPlatformMonth).values(month=month, budget_paused_at=now)
            db.execute(pstmt.on_conflict_do_update(index_elements=[AssistantPlatformMonth.month], set_={"budget_paused_at": now}))
            audit.log(db, action="assistant.budget_paused", actor_email=None, entity_type="assistant_platform",
                      details={"month": month.isoformat(), "budget_chf": row.monthly_budget_chf}, commit=False)
    db.commit()
    return {"released": released, "deleted": int(deleted), "paused": paused, "resumed": resumed}
