"""Geschäftsjahre am Hauptzyklus (hocX 1.13, Migration 0860).

Ein Geschäftsjahr ist ein fester Eintrag (Beginn, Ende, Status offen/abgeschlossen). Es folgt dem
Hauptzyklus der Organisation (``cycle_config.is_primary``, Stichtag ``reset_month``/``reset_day``),
ohne Hauptzyklus dem Kalenderjahr. Jahre werden bei Bedarf lückenlos angelegt (``ensure_years``):

- vorwärts ab dem Ende des letzten Jahres, mit dem *heutigen* Stichtag. Ändert die Organisation den
  Stichtag, bleiben bestehende Jahre unverändert; das nächste Jahr beginnt nach dem letzten und
  endet am nächsten neuen Stichtag - ein kürzeres Übergangsjahr. Damit das laufende Jahr nicht
  nachträglich mit dem neuen Stichtag entsteht, legen Stichtag- und Hauptzyklus-Änderungen das
  laufende Jahr vorher an (``freeze_current_year``).
- rückwärts bis zur ältesten Buchung, mit dem heutigen Stichtag (frühere Stichtage kennt hocX nicht).
  Solche rückwirkend angelegten Jahre sind «angenommen» (``assumed``, 0880): solange sie offen sind,
  lassen sich Beginn und Ende korrigieren (``update_year_range``).

Abschliessen (``finances.manage``) nur, wenn alle früheren Jahre abgeschlossen sind - auch vor dem
letzten Tag (vorzeitiger Abschluss, 1.13): die Sperre gilt dann für das ganze Jahr bis zu seinem
Ende. Beim Abschluss friert ``hocx_fiscal_year_snapshot`` Nummer und Name jedes verwendeten Kontos
ein (``account_snapshot``); die Auswertung des Jahres zeigt diese, Wiedereröffnen verwirft sie. Wiedereröffnen nur das zuletzt abgeschlossene Jahr, mit ``history.edit`` und
Begründung (Route). Buchungen in einem abgeschlossenen Jahr verhindert zusätzlich die Datenbank
(Trigger ``hocx_finance_tx_guard``/``hocx_ledger_*_guard``, Fehlercode HX001).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.cycle_utils import cycle_bounds, format_cycle_name, get_cycle_year
from app.core.lock_ids import FISCAL_YEAR_LOCK_NAMESPACE
from app.core.swiss_date import swiss_today
from app.models.entities import CycleConfig, FinanceAccount, FinanceTransaction, FiscalYear

# Namensraum für pg_advisory_xact_lock(ns, tenant_id): Geschäftsjahre eines Mandanten anlegen (Register: core/lock_ids.py)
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


def lock_key(book_id: int) -> int:
    """Zweiter Schlüssel des Advisory-Locks je Buch: ``book_id % 2147483647`` wie ``public.hocx_lock_key`` (Migration
    2290) - passt immer in int4 (``finance_book.id`` ist bigint) und ist für alle heutigen IDs gleich der ID."""
    return int(book_id) % 2147483647


def _lock(db: Session, book_id: int) -> None:
    db.execute(text("SELECT pg_advisory_xact_lock(:ns, :book_id)"), {"ns": FISCAL_YEAR_LOCK_NAMESPACE, "book_id": lock_key(book_id)})


def lock_shared(db: Session, book_id: int) -> None:
    """Geteilte Sperre je Buch (gleicher Schlüssel wie ``_lock``): wer ein Datum aus ``locked_until`` ableitet und bucht,
    sieht keinen Jahresabschluss bzw. kein «MWST abgerechnet bis», das parallel gesetzt wird (wie der Trigger HX001)."""
    db.execute(text("SELECT pg_advisory_xact_lock_shared(:ns, :book_id)"), {"ns": FISCAL_YEAR_LOCK_NAMESPACE, "book_id": lock_key(book_id)})


def earliest_booking_date(db: Session, book_id: int) -> date | None:
    return db.scalar(
        select(func.min(FinanceTransaction.transaction_date)).where(FinanceTransaction.book_id == book_id)
    )


def ensure_years(db: Session, tenant_id: int, book_id: int, *, upto: date, since: date | None = None, today: date | None = None) -> int:
    """Legt fehlende Geschäftsjahre eines Buchs an, sodass ``since``..``upto`` lückenlos abgedeckt ist.
    Gibt die Zahl neuer Jahre zurück. Flush, kein Commit (der Aufrufer committet). Jahre, die
    ``today`` (Standard ``upto``) schon vorbei sind, gelten als angenommen."""
    _lock(db, book_id)
    today = upto if today is None else today
    cfg = primary_cycle(db, tenant_id)
    reset_month, reset_day = _reset_of(cfg)
    cfg_id = cfg.id if cfg is not None else None
    years = list(db.scalars(select(FiscalYear).where(FiscalYear.book_id == book_id).order_by(FiscalYear.start_date)))
    created = 0

    def add(start: date, end: date) -> FiscalYear:
        nonlocal created
        row = FiscalYear(
            tenant_id=tenant_id, book_id=book_id, cycle_config_id=cfg_id, start_date=start, end_date=end,
            label=_label(cfg, start, end), status="open", assumed=end < today,
        )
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


def freeze_current_year(db: Session, tenant_id: int, book_id: int, today: date) -> None:
    """Vor einer Stichtag- oder Hauptzyklus-Änderung: das laufende Jahr (und Lücken davor) des Buchs
    mit dem bisherigen Stichtag festschreiben - die Änderung wirkt erst ab dem nächsten Jahr. Nur für
    Bücher mit Finanzen (Konten oder schon angelegte Jahre)."""
    has_finance = db.scalar(select(FinanceAccount.id).where(FinanceAccount.book_id == book_id).limit(1)) is not None
    if not has_finance and db.scalar(select(FiscalYear.id).where(FiscalYear.book_id == book_id).limit(1)) is None:
        return
    ensure_years(db, tenant_id, book_id, upto=today, since=earliest_booking_date(db, book_id))


def list_years(db: Session, book_id: int) -> list[FiscalYear]:
    return list(db.scalars(select(FiscalYear).where(FiscalYear.book_id == book_id).order_by(FiscalYear.start_date.desc())))


def closed_until(db: Session, book_id: int) -> date | None:
    """Ende des zuletzt abgeschlossenen Geschäftsjahres eines Buchs. Abschlüsse laufen lückenlos von
    alt nach neu, deshalb ist alles bis zu diesem Tag fest - auch rückdatierte Buchungen vor dem
    ersten angelegten Jahr (gleiche Regel wie ``hocx_fiscal_year_closed`` in der Datenbank)."""
    return db.scalar(
        select(func.max(FiscalYear.end_date)).where(FiscalYear.book_id == book_id, FiscalYear.status == "closed")
    )


def closed_label_for(db: Session, book_id: int, on: date, until: date | None = None) -> str | None:
    """Beschriftung des abgeschlossenen Jahres, in das ``on`` fällt (vor dem ersten Jahr: das
    älteste abgeschlossene), sonst None."""
    until = closed_until(db, book_id) if until is None else until
    if until is None or on > until:
        return None
    covering = db.scalar(
        select(FiscalYear.label).where(
            FiscalYear.book_id == book_id, FiscalYear.start_date <= on, FiscalYear.end_date >= on
        ).order_by(FiscalYear.start_date).limit(1)
    )
    return covering or db.scalar(
        select(FiscalYear.label).where(FiscalYear.book_id == book_id, FiscalYear.status == "closed")
        .order_by(FiscalYear.start_date).limit(1)
    )


def closed_year_for(db: Session, book_id: int, on: date) -> str | None:
    """Beschriftung des abgeschlossenen Geschäftsjahres, wenn ``on`` gesperrt ist (sonst None)."""
    return closed_label_for(db, book_id, on)


def _locked_year(db: Session, tenant_id: int, public_id: uuid.UUID) -> FiscalYear | None:
    return db.scalar(
        select(FiscalYear)
        .where(FiscalYear.public_id == public_id, FiscalYear.tenant_id == tenant_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def close_year(db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID, *, actor_user_id: int | None, today: date) -> FiscalYear | None:
    """Abschliessen, auch vor dem letzten Tag (vorzeitig): danach ist alles bis zum Jahresende fest.
    Nur der Reihe nach (alle früheren Jahre desselben Buchs abgeschlossen) und nicht vor dem Beginn."""
    _lock(db, book_id)
    year = _locked_year(db, tenant_id, public_id)
    if year is None or year.book_id != book_id:
        return None
    if year.status == "closed":
        raise FiscalYearError("Das Geschäftsjahr ist schon abgeschlossen.", code="already_closed")
    if year.start_date > today:
        raise FiscalYearError("Ein Geschäftsjahr lässt sich erst ab seinem Beginn abschliessen.", code="not_started")
    earlier_open = db.scalar(
        select(FiscalYear.id).where(
            FiscalYear.book_id == book_id, FiscalYear.start_date < year.start_date, FiscalYear.status == "open"
        ).limit(1)
    )
    if earlier_open is not None:
        raise FiscalYearError("Zuerst die früheren Geschäftsjahre abschliessen.", code="previous_open")
    year.status = "closed"
    year.closed_at = datetime.now(UTC)
    year.closed_by = actor_user_id
    # Kontennamen dieses Jahres einfrieren (Umbenennen wirkt danach nur ab dem offenen Jahr)
    year.account_snapshot = db.scalar(text("SELECT public.hocx_fiscal_year_snapshot(:id)"), {"id": year.id})
    db.flush()
    return year


def reopen_year(
    db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID, *, actor_user_id: int | None, reason: str
) -> FiscalYear | None:
    _lock(db, book_id)
    year = _locked_year(db, tenant_id, public_id)
    if year is None or year.book_id != book_id:
        return None
    if year.status != "closed":
        raise FiscalYearError("Das Geschäftsjahr ist nicht abgeschlossen.", code="not_closed")
    later_closed = db.scalar(
        select(FiscalYear.id).where(
            FiscalYear.book_id == book_id, FiscalYear.start_date > year.start_date, FiscalYear.status == "closed"
        ).limit(1)
    )
    if later_closed is not None:
        raise FiscalYearError("Zuerst das spätere Geschäftsjahr wiedereröffnen.", code="later_closed")
    year.status = "open"
    year.reopened_at = datetime.now(UTC)
    year.reopened_by = actor_user_id
    year.reopen_reason = reason
    # Schnappschuss verwerfen, der nächste Abschluss erstellt ihn neu (CHECK ck_fiscal_year_snapshot)
    year.account_snapshot = None
    db.flush()
    return year


def _bookings_between(db: Session, book_id: int, start: date, end: date) -> bool:
    if start > end:
        return False
    return db.scalar(
        select(FinanceTransaction.id)
        .where(FinanceTransaction.book_id == book_id, FinanceTransaction.transaction_date >= start, FinanceTransaction.transaction_date <= end)
        .limit(1)
    ) is not None


def update_year_range(
    db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID, *, start: date, end: date
) -> tuple[FiscalYear, dict] | None:
    """Beginn/Ende eines offenen, angenommenen (rückwirkend angelegten) Jahres korrigieren. Die
    Nachbarjahre ziehen mit (lückenlos: Vorjahr endet am Tag vor dem neuen Beginn, Folgejahr beginnt
    am Tag nach dem neuen Ende); sie müssen dafür offen sein und dürfen nicht leer werden. Am Rand
    (kein Nachbar) darf kein Zeitraum mit Buchungen herausfallen. Gibt das Jahr und die alten Werte
    (für das Audit) zurück."""
    _lock(db, book_id)
    year = _locked_year(db, tenant_id, public_id)
    if year is None or year.book_id != book_id:
        return None
    if year.status != "open" or not year.assumed:
        raise FiscalYearError("Nur offene, angenommene Geschäftsjahre lassen sich anpassen.", code="range_not_editable")
    if end < start:
        raise FiscalYearError("Das Ende liegt vor dem Beginn.", code="range_invalid")
    if (end - start).days > 731:
        raise FiscalYearError("Ein Geschäftsjahr dauert höchstens zwei Jahre.", code="range_invalid")
    years = list(
        db.scalars(
            select(FiscalYear).where(FiscalYear.book_id == book_id).order_by(FiscalYear.start_date).with_for_update()
        )
    )
    index = next(i for i, row in enumerate(years) if row.id == year.id)
    previous = years[index - 1] if index > 0 else None
    following = years[index + 1] if index + 1 < len(years) else None
    before = {"start_date": year.start_date.isoformat(), "end_date": year.end_date.isoformat()}
    until = closed_until(db, book_id)
    if until is not None and start <= until:
        raise FiscalYearError("Der Zeitraum überschneidet ein abgeschlossenes Geschäftsjahr.", code="range_closed")
    if previous is not None and previous.end_date != start - timedelta(days=1) and previous.status != "open":
        raise FiscalYearError("Das Vorjahr ist abgeschlossen.", code="range_closed")
    if following is not None and end != year.end_date and following.status != "open":
        raise FiscalYearError("Das Folgejahr ist abgeschlossen.", code="range_closed")
    if previous is not None and start != year.start_date:
        if start - timedelta(days=1) < previous.start_date:
            raise FiscalYearError("Das Vorjahr würde leer.", code="range_invalid")
    elif previous is None and start > year.start_date and _bookings_between(db, book_id, year.start_date, start - timedelta(days=1)):
        raise FiscalYearError("Buchungen lägen ausserhalb der Geschäftsjahre.", code="bookings_outside")
    if following is not None and end != year.end_date:
        if end + timedelta(days=1) > following.end_date:
            raise FiscalYearError("Das Folgejahr würde leer.", code="range_invalid")
    elif following is None and end < year.end_date and _bookings_between(db, book_id, end + timedelta(days=1), year.end_date):
        raise FiscalYearError("Buchungen lägen ausserhalb der Geschäftsjahre.", code="bookings_outside")
    cfg = primary_cycle(db, tenant_id)
    # Reihenfolge wegen uq_fiscal_year_start: erst das Jahr, dessen Beginn nach hinten rückt
    if following is not None and end != year.end_date:
        following.start_date = end + timedelta(days=1)
        following.label = _label(cfg, following.start_date, following.end_date)
        db.flush()
    year.start_date, year.end_date = start, end
    year.label = _label(cfg, start, end)
    db.flush()
    if previous is not None and previous.end_date != start - timedelta(days=1) and previous.status == "open":
        previous.end_date = start - timedelta(days=1)
        previous.label = _label(cfg, previous.start_date, previous.end_date)
        db.flush()
    return year, before


def booking_date_in_open_year(db: Session, tenant_id: int, book_id: int, today: date) -> date:
    """Datum für Gegenbuchungen (Storno, Rückerstattung) im Buch: heute, oder - wenn heute schon in
    einem (vorzeitig) abgeschlossenen Jahr liegt - der erste Tag des nächsten offenen Jahres (wird bei
    Bedarf angelegt)."""
    until = closed_until(db, book_id)
    if until is None or today > until:
        return today
    on = until + timedelta(days=1)
    ensure_years(db, tenant_id, book_id, upto=on, today=today)
    return on


def vat_settled_until(db: Session, book_id: int) -> date | None:
    """«MWST abgerechnet bis» des Buchs (2230, Entscheid Nutzer 25.12.2026), NULL = nichts festgehalten."""
    from app.models.entities import FinanceBook

    return db.scalar(select(FinanceBook.vat_settled_until).where(FinanceBook.id == book_id))


def locked_until(db: Session, book_id: int) -> date | None:
    """Letzter Tag, bis zu dem ein Buch für nachträgliche Ertrags-/Aufwands- und MWST-Buchungen gesperrt ist: das
    spätere von Jahresabschluss (``closed_until``) und «MWST abgerechnet bis» (``vat_settled_until``)."""
    dates = [d for d in (closed_until(db, book_id), vat_settled_until(db, book_id)) if d is not None]
    return max(dates) if dates else None


def vat_settled_for(db: Session, book_id: int, on: date) -> date | None:
    """Das Sperrdatum «MWST abgerechnet bis», wenn ``on`` darin liegt (neue Rechnung/Gutschrift/Minderung ablehnen),
    sonst None."""
    until = vat_settled_until(db, book_id)
    return until if until is not None and on <= until else None


def booking_date_after_lock(db: Session, tenant_id: int, book_id: int, on: date) -> date:
    """Datum für MWST-wirksame Gegenbuchungen (Storno, Rückbuchung einer Minderung): ``on``, oder - liegt es im
    abgeschlossenen Jahr bzw. in der abgerechneten MWST-Periode - der erste offene Tag danach (Jahr bei Bedarf
    angelegt), wie ``booking_date_in_open_year`` beim Jahresabschluss."""
    until = locked_until(db, book_id)
    if until is None or on > until:
        return on
    after = until + timedelta(days=1)
    ensure_years(db, tenant_id, book_id, upto=after, today=on)
    return after


def opening_date(db: Session, tenant_id: int, book_id: int, document_date: date | None,
                 switch_date: date | None = None) -> date:
    """Datum der Eröffnungsbuchung eines offenen Postens beim Wechsel Kassenbuch → doppelt (Entscheid Nutzer 25.12.2026).

    Belegdatum (Rechnungsdatum), solange es nicht gesperrt ist (``locked_until``: Geschäftsjahr offen und MWST-Periode
    nicht abgerechnet, «MWST abgerechnet bis»). Sonst der Tag der Umstellung (``switch_date``, Standard heute: beim Einschalten der Umstelltag,
    beim Einmal-Job und beim Nachholen vor Zahlung/Gutschrift/Rückgängig der Tag der Ausführung - eine frühere Umstellung
    ist nicht gespeichert und läge selbst in einer womöglich abgerechneten Periode; beim Nachholen vor einer
    rückdatierten Zahlung/Gutschrift deren Datum, damit die Eröffnung nie nach ihr liegt). So fallen Ertrag/Aufwand und MWST nie
    in eine gesperrte Vorperiode. Ist auch der Umstelltag gesperrt (vorzeitiger Jahresabschluss), gilt der erste offene
    Tag danach (``booking_date_after_lock``)."""
    switch = switch_date or swiss_today()
    if document_date is not None:
        until = locked_until(db, book_id)
        if until is None or document_date > until:
            return document_date
    return booking_date_after_lock(db, tenant_id, book_id, switch)


def count_for_cycle(db: Session, cycle_config_id: int) -> int:
    return db.scalar(select(func.count()).select_from(FiscalYear).where(FiscalYear.cycle_config_id == cycle_config_id)) or 0
