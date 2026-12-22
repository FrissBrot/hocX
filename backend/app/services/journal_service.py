"""Journal (Buchhaltung F2, 1.18): freie Soll/Haben-Buchungen auf dem Hauptbuch (0860/0880/1700).

Eine Journalbuchung (``ledger_entry.source = 'journal'`` bzw. ``'opening'`` für die Eröffnung) hat
≥ 2 Zeilen; Soll = Haben je Währung (eine Währung je Buchung in 1.18). Gruppen tragen keine Zeilen.
Gebucht heisst unveränderlich - korrigiert wird nur per Storno (:func:`reverse_journal`, Gegenbuchung
mit vertauschten Seiten, dasselbe Datum; ein Storno in einem abgeschlossenen Jahr scheitert an HX001).

Geldkonto im Journal (B4): eine Zeile auf einem Geldkonto (Kasse/Bank) schreibt zusätzlich eine
einfache Buchung (``finance_transaction.journal_entry_id``), damit der aus ``finance_transaction``
gerechnete Kassenbuch-Saldo = Hauptbuch-Saldo bleibt. Der Spiegel-Trigger überspringt sie.

Alle Funktionen prüfen erst vollständig und ändern dann (kein halber Stand bei einer Ablehnung);
Ablehnungen sind ``ledger_service.LedgerError`` mit ``code`` (Route: 409/422). Die Datenbank-Trigger
(HX001 Jahressperre, HX004 Soll=Haben, HX005 Gruppe) sind der Rückfall, nicht der einzige Schutz.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.entities import (
    Event,
    FinanceAccount,
    FinanceTransaction,
    LedgerAccount,
    LedgerEntry,
    LedgerEntryTemplate,
    LedgerLine,
    TaskPackage,
    Tenant,
)
from app.models.project_entities import Project
from app.services import journal_math, public_id_service
from app.services.ledger_service import LedgerError

# Quellen, die über das Journal erfasst/storniert werden (Rechnung/Zahlung/Bank kommen aus F4/F6)
MANUAL_SOURCES = ("journal", "opening")
MAX_LINES = 200


# ── Hilfen ──────────────────────────────────────────────────────────────────────


@dataclass
class _ResolvedLine:
    account: LedgerAccount
    debit_rappen: int
    credit_rappen: int
    currency: str
    text: str | None
    event_internal_id: int | None
    task_package_internal_id: int | None = None
    # Projekt als dritte Kostenstelle (1.19 P3): auf der Journalzeile UND der Geldkonto-Buchung (Kassenbuch-
    # Saldo); die Projektrechnung liest nur die Zeile (die Geldkonto-Buchung hat keinen eigenen Hauptbuch-Eintrag)
    project_internal_id: int | None = None


def _tenant_currency(db: Session, tenant_id: int) -> str:
    return db.scalar(select(Tenant.finance_currency).where(Tenant.id == tenant_id)) or "CHF"


def _resolve_account(db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID) -> LedgerAccount:
    account = public_id_service.get_by_public_id(db, LedgerAccount, public_id, tenant_id=tenant_id)
    if account is None or account.book_id != book_id:
        raise LedgerError("Konto nicht gefunden", code="account_not_found")
    if account.is_group:
        raise LedgerError("Gruppen tragen keine Buchungen.", code="account_is_group")
    if account.is_archived:
        raise LedgerError("Das Konto ist archiviert.", code="account_archived")
    return account


def _resolve_event(db: Session, tenant_id: int, public_id: uuid.UUID | None) -> int | None:
    if public_id is None:
        return None
    internal = public_id_service.resolve_internal_id(db, Event, public_id, tenant_id=tenant_id)
    if internal is None:
        raise LedgerError("Termin nicht gefunden", code="event_not_found")
    return internal


def _resolve_task_package(db: Session, tenant_id: int, public_id: uuid.UUID | None) -> int | None:
    """Aufgabenpaket (Kostenstelle, Paket 3b) einer Journalzeile mandanten-scoped auflösen; fremd oder
    unbekannt = dieselbe Ablehnung wie ein ungültiger Wert (kein Cross-Tenant-Paket)."""
    if public_id is None:
        return None
    internal = public_id_service.resolve_internal_id(db, TaskPackage, public_id, tenant_id=tenant_id)
    if internal is None:
        raise LedgerError("Aufgabenpaket nicht gefunden", code="task_package_not_found")
    return internal


def _resolve_project(db: Session, tenant_id: int, public_id: uuid.UUID | None) -> int | None:
    """Projekt (Kostenstelle, 1.19 P3) einer Journalzeile mandanten-scoped auflösen; fremd oder unbekannt =
    dieselbe Ablehnung wie ein ungültiger Wert. Die Sicht aufs Projekt prüft die Route zusätzlich
    (``finance_project_service``)."""
    if public_id is None:
        return None
    internal = public_id_service.resolve_internal_id(db, Project, public_id, tenant_id=tenant_id)
    if internal is None:
        raise LedgerError("Projekt nicht gefunden", code="project_not_found")
    return internal


def _prepare_lines(db: Session, tenant_id: int, book_id: int, lines: list) -> tuple[list[_ResolvedLine], str]:
    """Zeilen auflösen und prüfen: Konten im Buch, keine Gruppen, eine Währung, Soll = Haben.

    ``lines`` sind ``JournalLineWrite`` (Pydantic hat «genau eine Seite > 0» schon geprüft)."""
    if not (2 <= len(lines) <= MAX_LINES):
        raise LedgerError("Eine Buchung hat zwischen 2 und 200 Zeilen.", code="line_count")
    tenant_currency = _tenant_currency(db, tenant_id)
    money_currencies: set[str] = set()
    resolved: list[_ResolvedLine] = []
    for line in lines:
        account = _resolve_account(db, tenant_id, book_id, line.account_id)
        currency = tenant_currency
        if account.finance_account_id is not None:
            account_currency = db.scalar(select(FinanceAccount.currency_label).where(FinanceAccount.id == account.finance_account_id))
            currency = account_currency or tenant_currency
            money_currencies.add(currency)
        resolved.append(
            _ResolvedLine(
                account=account, debit_rappen=int(line.debit_rappen), credit_rappen=int(line.credit_rappen),
                currency=currency, text=line.text or None, event_internal_id=_resolve_event(db, tenant_id, line.event_id),
                task_package_internal_id=_resolve_task_package(db, tenant_id, getattr(line, "task_package_id", None)),
                project_internal_id=_resolve_project(db, tenant_id, getattr(line, "project_id", None)),
            )
        )
    if len(money_currencies) > 1:
        raise LedgerError("Eine Buchung mit mehreren Geldkonten muss dieselbe Währung haben.", code="cross_currency")
    # Eine Währung je Buchung (1.18 nur CHF): die Geldkonto-Währung gewinnt, sonst die Organisationswährung
    entry_currency = next(iter(money_currencies), tenant_currency)
    for line in resolved:
        line.currency = entry_currency
    if journal_math.difference_rappen([(line.debit_rappen, line.credit_rappen) for line in resolved]) != 0:
        raise LedgerError("Soll und Haben sind nicht ausgeglichen.", code="unbalanced")
    return resolved, entry_currency


def _write_entry(
    db: Session, tenant_id: int, book_id: int, *, actor_user_id: int, entry_date: date, description: str, source: str,
    resolved: list[_ResolvedLine], reversal_of_entry_id: int | None = None, reversal_reason: str | None = None,
) -> LedgerEntry:
    """Buchung und Zeilen schreiben; je Geldkonto-Zeile eine einfache Buchung (Kassenbuch-Saldo).
    Die Buchungsnummer vergibt der Trigger; HX001 (Jahr zu) / HX004 (Soll≠Haben) sind der Rückfall."""
    entry = LedgerEntry(
        tenant_id=tenant_id, book_id=book_id, entry_date=entry_date, description=description, source=source,
        reversal_of_entry_id=reversal_of_entry_id, reversal_reason=reversal_reason, created_by=actor_user_id,
    )
    db.add(entry)
    db.flush()
    for line in resolved:
        db.add(
            LedgerLine(
                tenant_id=tenant_id, book_id=book_id, entry_id=entry.id, ledger_account_id=line.account.id,
                debit_rappen=line.debit_rappen, credit_rappen=line.credit_rappen, currency=line.currency,
                event_id=line.event_internal_id, task_package_id=line.task_package_internal_id,
                project_id=line.project_internal_id, text=line.text,
            )
        )
        if line.account.finance_account_id is not None:
            amount_rappen = journal_math.money_amount_rappen(line.debit_rappen, line.credit_rappen)
            if amount_rappen != 0:
                db.add(
                    FinanceTransaction(
                        account_id=line.account.finance_account_id,
                        book_id=book_id,  # = Buch des Geldkontos (Trigger füllt/prüft zusätzlich)
                        amount=(Decimal(amount_rappen) / Decimal(100)),
                        description=line.text or description,
                        transaction_date=entry_date,
                        event_id=line.event_internal_id,
                        task_package_id=line.task_package_internal_id,
                        project_id=line.project_internal_id,
                        journal_entry_id=entry.id,
                    )
                )
    db.flush()
    db.refresh(entry, ["entry_number"])
    return entry


def create_journal(
    db: Session, tenant_id: int, book_id: int, *, actor_user_id: int, entry_date: date, description: str, source: str,
    lines: list,
) -> LedgerEntry:
    if source not in MANUAL_SOURCES:
        raise LedgerError("Ungültige Quelle", code="invalid_source")
    resolved, _currency = _prepare_lines(db, tenant_id, book_id, lines)
    entry = _write_entry(
        db, tenant_id, book_id, actor_user_id=actor_user_id, entry_date=entry_date, description=description,
        source=source, resolved=resolved,
    )
    db.flush()
    return entry


def reverse_journal(db: Session, tenant_id: int, book_id: int, *, actor_user_id: int, entry_public_id: uuid.UUID, reason: str) -> LedgerEntry:
    """Journalbuchung durch eine Gegenbuchung aufheben (Soll/Haben je Zeile vertauscht, dasselbe
    Datum). Nur manuelle Buchungen (journal/opening); Kassenbuch-Buchungen über die Kasse stornieren."""
    original = db.scalar(
        select(LedgerEntry).where(
            LedgerEntry.public_id == entry_public_id, LedgerEntry.tenant_id == tenant_id, LedgerEntry.book_id == book_id
        ).with_for_update()
    )
    if original is None:
        raise LedgerError("Buchung nicht gefunden", code="entry_not_found")
    if original.source not in MANUAL_SOURCES:
        raise LedgerError("Nur Journalbuchungen lassen sich hier stornieren.", code="not_a_journal_entry")
    if original.reversal_of_entry_id is not None:
        raise LedgerError("Ein Storno lässt sich nicht stornieren.", code="reversal_not_reversible")
    if db.scalar(select(LedgerEntry.id).where(LedgerEntry.reversal_of_entry_id == original.id)) is not None:
        raise LedgerError("Diese Buchung ist schon storniert.", code="already_reversed")
    lines = db.scalars(select(LedgerLine).where(LedgerLine.entry_id == original.id).order_by(LedgerLine.id)).all()
    resolved = [
        _ResolvedLine(
            account=db.get(LedgerAccount, line.ledger_account_id),
            # Seiten vertauschen: das Gegenkonto der Originalbuchung (F1-Storno-Logik gilt hier
            # ausdrücklich je Zeile, kein Rückfall nach Vorzeichen)
            debit_rappen=line.credit_rappen, credit_rappen=line.debit_rappen,
            currency=line.currency, text=line.text, event_internal_id=line.event_id,
            task_package_internal_id=getattr(line, "task_package_id", None),
            # Storno zählt zum selben Projekt: die Projektrechnung gleicht sich aus
            project_internal_id=line.project_id,
        )
        for line in lines
    ]
    entry = _write_entry(
        db, tenant_id, original.book_id, actor_user_id=actor_user_id, entry_date=original.entry_date,
        description=original.description, source="reversal", resolved=resolved,
        reversal_of_entry_id=original.id, reversal_reason=reason,
    )
    db.flush()
    return entry


# ── Lesen ─────────────────────────────────────────────────────────────────────


@dataclass
class JournalFilter:
    fiscal_year_range: tuple[date, date] | None = None
    account_id: int | None = None
    event_id: int | None = None
    source: str | None = None
    text: str | None = None


@dataclass
class JournalEntryData:
    entry: LedgerEntry
    lines: list[tuple[LedgerLine, LedgerAccount]]
    currency: str
    total_rappen: int
    reversal_of_number: int | None
    reversal_of_public_id: uuid.UUID | None
    reversed_by_public_id: uuid.UUID | None
    is_reversed: bool
    affects_cashbook: bool
    fiscal_year_closed: bool
    created_by_name: str | None
    receipt_count: int
    event_titles: dict[int, str] = field(default_factory=dict)


def list_entries(
    db: Session, book_id: int, *, flt: JournalFilter, offset: int, limit: int,
    year_closed: "set[date] | None" = None,
) -> tuple[list[LedgerEntry], bool]:
    """Buchungen des Buchs (neueste zuerst), gefiltert. ``+1`` holt, um ``has_more`` zu erkennen."""
    query = select(LedgerEntry).where(LedgerEntry.book_id == book_id)
    if flt.fiscal_year_range is not None:
        lo, hi = flt.fiscal_year_range
        query = query.where(LedgerEntry.entry_date >= lo, LedgerEntry.entry_date <= hi)
    if flt.source is not None:
        query = query.where(LedgerEntry.source == flt.source)
    if flt.text:
        query = query.where(LedgerEntry.description.ilike(f"%{flt.text}%"))
    if flt.account_id is not None or flt.event_id is not None:
        line_query = select(LedgerLine.entry_id).where(LedgerLine.book_id == book_id)
        if flt.account_id is not None:
            line_query = line_query.where(LedgerLine.ledger_account_id == flt.account_id)
        if flt.event_id is not None:
            line_query = line_query.where(LedgerLine.event_id == flt.event_id)
        query = query.where(LedgerEntry.id.in_(line_query))
    query = query.order_by(LedgerEntry.entry_date.desc(), LedgerEntry.id.desc()).offset(offset).limit(limit + 1)
    rows = list(db.scalars(query))
    return rows[:limit], len(rows) > limit


# ── Vorlagen ──────────────────────────────────────────────────────────────────


def list_templates(db: Session, book_id: int) -> list[LedgerEntryTemplate]:
    return list(
        db.scalars(
            select(LedgerEntryTemplate)
            .where(LedgerEntryTemplate.book_id == book_id)
            .order_by(LedgerEntryTemplate.sort_index, LedgerEntryTemplate.id)
        )
    )


def _validate_template_lines(db: Session, tenant_id: int, book_id: int, lines: list) -> list[dict]:
    """Konten der Vorlagen-Zeilen prüfen (im Buch, keine Gruppen) und als JSON ablegen
    (``public_id`` als Text, Seite, fester Betrag in Rappen, Zeilentext)."""
    stored: list[dict] = []
    for line in lines:
        account = _resolve_account(db, tenant_id, book_id, line.account_id)
        stored.append(
            {
                "account": str(account.public_id), "side": line.side,
                "amount_rappen": int(line.amount_rappen) if line.amount_rappen is not None else None,
                "text": line.text or None,
            }
        )
    return stored


def create_template(db: Session, tenant_id: int, book_id: int, *, actor_user_id: int, name: str, lines: list) -> LedgerEntryTemplate:
    stored = _validate_template_lines(db, tenant_id, book_id, lines)
    max_sort = db.scalar(select(func.max(LedgerEntryTemplate.sort_index)).where(LedgerEntryTemplate.book_id == book_id)) or 0
    template = LedgerEntryTemplate(
        tenant_id=tenant_id, book_id=book_id, name=name, lines=stored, sort_index=int(max_sort) + 1, created_by=actor_user_id
    )
    db.add(template)
    db.flush()
    return template


def get_template(db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID) -> LedgerEntryTemplate | None:
    template = public_id_service.get_by_public_id(db, LedgerEntryTemplate, public_id, tenant_id=tenant_id)
    if template is None or template.book_id != book_id:
        return None
    return template


def update_template(
    db: Session, template: LedgerEntryTemplate, *, fields: set[str], name: str | None, lines: list | None
) -> LedgerEntryTemplate:
    if "lines" in fields and lines is not None:
        template.lines = _validate_template_lines(db, template.tenant_id, template.book_id, lines)
    if "name" in fields and name:
        template.name = name
    db.flush()
    return template


def delete_template(db: Session, template: LedgerEntryTemplate) -> None:
    db.delete(template)
    db.flush()


# ── Integritätsprüfung (Qualitätsregel Finanzen) ────────────────────────────────


@dataclass
class JournalMoneyMismatch:
    entry_id: int
    finance_account_id: int
    ledger_rappen: int
    transaction_rappen: int


def money_consistency(db: Session, tenant_id: int) -> list[JournalMoneyMismatch]:
    """Je Journalbuchung **und Geldkonto**: Summe der Geldkonto-Zeilen (Soll - Haben) = Summe der
    einfachen Buchungen, die sie erzeugt hat. Je (Eintrag, Geldkonto) getrennt, damit sich ein
    Vorzeichenfehler bei einer Umbuchung zwischen zwei Geldkonten nicht innerhalb des Eintrags
    aufhebt. Eine Abweichung darf nie vorkommen (täglicher Integritätsjob, Tests)."""
    # Nur Journalbuchungen mit Geldkonto (eine einfache Buchung mit journal_entry_id erzeugt): die
    # Geldzeilen einfacher Kassenbuch-Buchungen sind über ihre eigene finance_transaction gespiegelt
    # (finance_transaction_id) und gehören nicht hierher.
    journal_entries = select(FinanceTransaction.journal_entry_id).where(FinanceTransaction.journal_entry_id.is_not(None))
    ledger_sums = {
        (row.entry_id, row.finance_account_id): int(row.saldo)
        for row in db.execute(
            select(
                LedgerLine.entry_id,
                LedgerAccount.finance_account_id.label("finance_account_id"),
                func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0).label("saldo"),
            )
            .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
            .where(
                LedgerLine.tenant_id == tenant_id,
                LedgerAccount.finance_account_id.is_not(None),
                LedgerLine.entry_id.in_(journal_entries),
            )
            .group_by(LedgerLine.entry_id, LedgerAccount.finance_account_id)
        )
    }
    tx_sums = {
        (row.journal_entry_id, row.account_id): int(row.saldo)
        for row in db.execute(
            select(
                FinanceTransaction.journal_entry_id,
                FinanceTransaction.account_id,
                func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0).label("saldo"),
            )
            .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
            .where(FinanceTransaction.journal_entry_id.is_not(None), FinanceAccount.tenant_id == tenant_id)
            .group_by(FinanceTransaction.journal_entry_id, FinanceTransaction.account_id)
        )
    }
    mismatches: list[JournalMoneyMismatch] = []
    for key in set(ledger_sums) | set(tx_sums):
        ledger = ledger_sums.get(key, 0)
        tx = tx_sums.get(key, 0)
        if ledger != tx:
            mismatches.append(JournalMoneyMismatch(key[0], key[1], ledger, tx))
    return mismatches
