"""Geschäftsjahre am Hauptzyklus (hocX 1.13, Migration 0740).

Ein Geschäftsjahr ist ein fester Eintrag (Beginn, Ende, Status offen/abgeschlossen). Es folgt dem
Hauptzyklus der Organisation (``cycle_config.is_primary``, Stichtag ``reset_month``/``reset_day``),
ohne Hauptzyklus dem Kalenderjahr. Jahre werden bei Bedarf lückenlos angelegt (``ensure_years``):

- vorwärts ab dem Ende des letzten Jahres, mit dem *heutigen* Stichtag. Ändert die Organisation den
  Stichtag, bleiben bestehende Jahre unverändert; das nächste Jahr beginnt nach dem letzten und
  endet am nächsten neuen Stichtag - ein kürzeres Übergangsjahr. Damit das laufende Jahr nicht
  nachträglich mit dem neuen Stichtag entsteht, legen Stichtag- und Hauptzyklus-Änderungen das
  laufende Jahr vorher an (``freeze_current_year``).
- rückwärts bis zur ältesten Buchung, mit dem heutigen Stichtag (frühere Stichtage kennt hocX nicht).

Abschliessen (``finances.manage``) nur nach dem Ende des Jahres und nur, wenn alle früheren Jahre
abgeschlossen sind. Wiedereröffnen nur das zuletzt abgeschlossene Jahr, mit ``history.edit`` und
Begründung (Route). Buchungen in einem abgeschlossenen Jahr verhindert zusätzlich die Datenbank
(Trigger ``hocx_finance_tx_guard``/``hocx_ledger_*_guard``, Fehlercode HX001).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.cycle_utils import cycle_bounds, format_cycle_name, get_cycle_year
from app.models.entities import CycleConfig, FinanceAccount, FinanceTransaction, FiscalYear

# Namensraum für pg_advisory_xact_lock(ns, tenant_id): Geschäftsjahre eines Mandanten anlegen
FISCAL_YEAR_LOCK_NAMESPACE = 909100074
# Schutz gegen Endlosschleifen bei absurden Daten (Buchungen ab 1900 sind ~130 Jahre)
_MAX_NEW_YEARS = 400
DEFAULT_RESET = (12, 31)


class FiscalYearError(ValueError):
    """Erwartete, kuratierte Ablehnung (Route: 409 mit ``code``, Oberfläche übersetzt
    ``finances.fiscalYears.errors.<code>``)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


def primary_cycle(db: Session, tenant_id: int) -> CycleConfig | None:
    return db.scalar(
        select(CycleConfig).where(CycleConfig.tenant_id == tenant_id, CycleConfig.is_primary.is_(True)).limit(1)
    )


def _reset_of(cfg: CycleConfig | None) -> tuple[int, int]:
    if cfg is None or cfg.reset_month is None or cfg.reset_day is None:
        return DEFAULT_RESET
    return int(cfg.reset_month), int(cfg.reset_day)


def _label(cfg: CycleConfig | None, start: date, end: date) -> str:
    reset_month, reset_day = _reset_of(cfg)
    full = cycle_bounds(get_cycle_year(start, reset_month, reset_day), reset_month, reset_day) == (start, end)
    if not full:
        # Übergangsjahr (Stichtag geändert): Zeitraum statt Zyklusname
        return f"{start:%d.%m.%Y}–{end:%d.%m.%Y}"
    if cfg is not None and cfg.name_pattern:
        return format_cycle_name(cfg.name_pattern, start.year)
    return str(start.year) if start.year == end.year else f"{start.year}/{end.year}"


def _lock(db: Session, tenant_id: int) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(:ns, :tenant_id)"), {"ns": FISCAL_YEAR_LOCK_NAMESPACE, "tenant_id": tenant_id})


def earliest_booking_date(db: Session, tenant_id: int) -> date | None:
    return db.scalar(
        select(func.min(FinanceTransaction.transaction_date))
        .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
        .where(FinanceAccount.tenant_id == tenant_id)
    )


def ensure_years(db: Session, tenant_id: int, *, upto: date, since: date | None = None) -> int:
    """Legt fehlende Geschäftsjahre an, sodass ``since``..``upto`` lückenlos abgedeckt ist.
    Gibt die Zahl neuer Jahre zurück. Flush, kein Commit (der Aufrufer committet)."""
    _lock(db, tenant_id)
    cfg = primary_cycle(db, tenant_id)
    reset_month, reset_day = _reset_of(cfg)
    cfg_id = cfg.id if cfg is not None else None
    years = list(db.scalars(select(FiscalYear).where(FiscalYear.tenant_id == tenant_id).order_by(FiscalYear.start_date)))
    created = 0

    def add(start: date, end: date) -> FiscalYear:
        nonlocal created
        row = FiscalYear(tenant_id=tenant_id, cycle_config_id=cfg_id, start_date=start, end_date=end, label=_label(cfg, start, end), status="open")
        db.add(row)
        created += 1
        if created > _MAX_NEW_YEARS:
            raise FiscalYearError("Zu viele Geschäftsjahre", code="range_too_large")
        return row

    if not years:
        anchor = since if since is not None and since < upto else upto
        start, end = cycle_bounds(get_cycle_year(anchor, reset_month, reset_day), reset_month, reset_day)
        years = [add(start, end)]
    first, last = years[0], years[-1]
    # Jahre vor einem abgeschlossenen Jahr sind ebenfalls fest (Abschlüsse laufen von alt nach neu)
    backward_closed = first.status == "closed"
    while since is not None and first.start_date > since:
        end = first.start_date - timedelta(days=1)
        start, _ = cycle_bounds(get_cycle_year(end, reset_month, reset_day), reset_month, reset_day)
        first = add(start, end)
        if backward_closed:
            first.status = "closed"
            first.closed_at = datetime.now(UTC)
    while last.end_date < upto:
        start = last.end_date + timedelta(days=1)
        _, end = cycle_bounds(get_cycle_year(start, reset_month, reset_day), reset_month, reset_day)
        last = add(start, end)
    if created:
        db.flush()
    return created


def freeze_current_year(db: Session, tenant_id: int, today: date) -> None:
    """Vor einer Stichtag- oder Hauptzyklus-Änderung: das laufende Jahr (und Lücken davor) mit dem
    bisherigen Stichtag festschreiben - die Änderung wirkt erst ab dem nächsten Jahr. Nur für
    Organisationen mit Finanzen (Konten oder schon angelegte Jahre)."""
    has_finance = db.scalar(select(FinanceAccount.id).where(FinanceAccount.tenant_id == tenant_id).limit(1)) is not None
    if not has_finance and db.scalar(select(FiscalYear.id).where(FiscalYear.tenant_id == tenant_id).limit(1)) is None:
        return
    ensure_years(db, tenant_id, upto=today, since=earliest_booking_date(db, tenant_id))


def list_years(db: Session, tenant_id: int) -> list[FiscalYear]:
    return list(db.scalars(select(FiscalYear).where(FiscalYear.tenant_id == tenant_id).order_by(FiscalYear.start_date.desc())))


def closed_until(db: Session, tenant_id: int) -> date | None:
    """Ende des zuletzt abgeschlossenen Geschäftsjahres. Abschlüsse laufen lückenlos von alt nach
    neu, deshalb ist alles bis zu diesem Tag fest - auch rückdatierte Buchungen vor dem ersten
    angelegten Jahr (gleiche Regel wie ``hocx_fiscal_year_closed`` in der Datenbank)."""
    return db.scalar(
        select(func.max(FiscalYear.end_date)).where(FiscalYear.tenant_id == tenant_id, FiscalYear.status == "closed")
    )


def closed_label_for(db: Session, tenant_id: int, on: date, until: date | None = None) -> str | None:
    """Beschriftung des abgeschlossenen Jahres, in das ``on`` fällt (vor dem ersten Jahr: das
    älteste abgeschlossene), sonst None."""
    until = closed_until(db, tenant_id) if until is None else until
    if until is None or on > until:
        return None
    covering = db.scalar(
        select(FiscalYear.label).where(
            FiscalYear.tenant_id == tenant_id, FiscalYear.start_date <= on, FiscalYear.end_date >= on
        ).order_by(FiscalYear.start_date).limit(1)
    )
    return covering or db.scalar(
        select(FiscalYear.label).where(FiscalYear.tenant_id == tenant_id, FiscalYear.status == "closed")
        .order_by(FiscalYear.start_date).limit(1)
    )


def closed_year_for(db: Session, tenant_id: int, on: date) -> str | None:
    """Beschriftung des abgeschlossenen Geschäftsjahres, wenn ``on`` gesperrt ist (sonst None)."""
    return closed_label_for(db, tenant_id, on)


def _locked_year(db: Session, tenant_id: int, public_id: uuid.UUID) -> FiscalYear | None:
    return db.scalar(
        select(FiscalYear)
        .where(FiscalYear.public_id == public_id, FiscalYear.tenant_id == tenant_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def close_year(db: Session, tenant_id: int, public_id: uuid.UUID, *, actor_user_id: int | None, today: date) -> FiscalYear | None:
    _lock(db, tenant_id)
    year = _locked_year(db, tenant_id, public_id)
    if year is None:
        return None
    if year.status == "closed":
        raise FiscalYearError("Das Geschäftsjahr ist schon abgeschlossen.", code="already_closed")
    if year.end_date >= today:
        raise FiscalYearError("Ein Geschäftsjahr lässt sich erst nach seinem Ende abschliessen.", code="not_ended")
    earlier_open = db.scalar(
        select(FiscalYear.id).where(
            FiscalYear.tenant_id == tenant_id, FiscalYear.start_date < year.start_date, FiscalYear.status == "open"
        ).limit(1)
    )
    if earlier_open is not None:
        raise FiscalYearError("Zuerst die früheren Geschäftsjahre abschliessen.", code="previous_open")
    year.status = "closed"
    year.closed_at = datetime.now(UTC)
    year.closed_by = actor_user_id
    db.flush()
    return year


def reopen_year(
    db: Session, tenant_id: int, public_id: uuid.UUID, *, actor_user_id: int | None, reason: str
) -> FiscalYear | None:
    _lock(db, tenant_id)
    year = _locked_year(db, tenant_id, public_id)
    if year is None:
        return None
    if year.status != "closed":
        raise FiscalYearError("Das Geschäftsjahr ist nicht abgeschlossen.", code="not_closed")
    later_closed = db.scalar(
        select(FiscalYear.id).where(
            FiscalYear.tenant_id == tenant_id, FiscalYear.start_date > year.start_date, FiscalYear.status == "closed"
        ).limit(1)
    )
    if later_closed is not None:
        raise FiscalYearError("Zuerst das spätere Geschäftsjahr wiedereröffnen.", code="later_closed")
    year.status = "open"
    year.reopened_at = datetime.now(UTC)
    year.reopened_by = actor_user_id
    year.reopen_reason = reason
    db.flush()
    return year


def count_for_cycle(db: Session, cycle_config_id: int) -> int:
    return db.scalar(select(func.count()).select_from(FiscalYear).where(FiscalYear.cycle_config_id == cycle_config_id)) or 0
