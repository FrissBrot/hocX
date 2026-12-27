"""Methode eines Finanzbuchs zurückstellen: doppelte Buchhaltung -> Kassenbuch (1.19, Mockup Nr. 91 Fassung 2).

Regeln (Brief Nr. 91, Entscheid «blockieren bis erledigt»):

* **Nur auf einen Jahresbeginn.** Stichtag = Beginn des laufenden Geschäftsjahrs, wenn es noch keine Buchung der
  doppelten Buchhaltung enthält (nur Kassenbuch-Buchungen, die in beiden Methoden gleich sind); sonst Beginn des
  nächsten Geschäftsjahrs - dann wird die Umstellung **geplant** und am Stichtag vom Job ``finance_method_switch``
  ausgeführt (nach erneuter Prüfung). «Buchung der doppelten Buchhaltung» = Hauptbuch-Buchung ohne einfache
  Kassenbuch-Buchung (``ledger_entry.finance_transaction_id IS NULL``: Journal, Rechnung, Zahlung, Eröffnung,
  Abschreibung …).
* **Prüfliste, was entgegensteht** (alles muss erledigt sein, sonst blockiert): offene Kundenrechnungen (offene
  Debitoren inkl. Mahnungen) und offene Mahngebühren, offene Lieferantenrechnungen (Kreditoren), offene Guthaben aus
  Überzahlungen, und jedes Bilanzkonto ausser Geldkonten und Eigenkapital mit einem Saldo ≠ 0 (Debitoren,
  Kreditoren, Abgrenzungen, Anlagen, MWST, Darlehen …) - im Kassenbuch gäbe es dafür keinen Ort mehr. Buchungen der
  doppelten Buchhaltung nach dem Stichtag (vordatiert) blockieren ebenfalls.
* **Nichts wird umgebucht.** Die Umstellung ändert nur die Methode des Buchs und hält ``cashbook_since`` (erster Tag
  im Kassenbuch) fest. Frühere Jahre bleiben in ihrer Methode: ihre Bilanz, Erfolgsrechnung und das Journal bleiben
  lesbar; Buchungen der doppelten Buchhaltung ab ``cashbook_since`` verhindert die Datenbank
  (Trigger ``hocx_ledger_entry_cashbook_guard``, HX030). Salden vorher = nachher (Tests).

Die Organisation bleibt beim Schalter «Buchhaltung»; ihn auszuschalten ist erst möglich, wenn kein Buch mehr doppelt
geführt wird (``accounting_service.update_settings``).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import func, select, text as sql
from sqlalchemy.orm import Session

from app.core.cycle_utils import cycle_bounds, get_cycle_year
from app.core.swiss_date import swiss_today
from app.documents.locking import lock_row
from app.models.entities import FinanceBook, FiscalYear
from app.services import fiscal_year_service

JOB_NAME = "finance_method_switch"
MAX_DETAILS = 10


class MethodBackError(ValueError):
    """Erwartete Ablehnung (Route 409/422 mit ``code``; Frontend ``finances.books.methodBack.errors.<code>``)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class Blocker:
    code: str  # receivables | fees | payables | credits | balances | future_entries
    count: int
    amount_rappen: int
    details: list[str] = field(default_factory=list)


@dataclass
class BackCheck:
    book: FinanceBook
    effective_from: date  # erster Tag im Kassenbuch
    effective_label: str
    immediate: bool  # True = sofort (laufendes Jahr ohne Buchungen der doppelten Buchhaltung)
    blockers: list[Blocker]
    closed_years: int  # abgeschlossene Jahre, die doppelt bleiben
    open_years_before: int  # offene Jahre vor dem Stichtag (bleiben doppelt, Korrekturen dort weiter möglich)

    @property
    def allowed(self) -> bool:
        return not self.blockers


def _bounds(db: Session, book: FinanceBook, day: date) -> tuple[date, date, str]:
    """Geschäftsjahr des Buchs, das ``day`` enthält: vorhandenes Jahr, sonst der Zyklus mit dem heutigen Stichtag (wie
    ``fiscal_year_service.ensure_years``). Legt nichts an."""
    year = db.scalar(select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date <= day,
                                              FiscalYear.end_date >= day).limit(1))
    if year is not None:
        return year.start_date, year.end_date, year.label
    cfg = fiscal_year_service.primary_cycle(db, book.tenant_id)
    reset_month, reset_day = fiscal_year_service._reset_of(cfg)
    start, end = cycle_bounds(get_cycle_year(day, reset_month, reset_day), reset_month, reset_day)
    return start, end, fiscal_year_service._label(cfg, start, end)


def _double_entries_from(db: Session, book_id: int, start: date) -> int:
    """Buchungen der doppelten Buchhaltung (ohne Kassenbuch-Buchung) ab ``start``."""
    return int(db.scalar(sql(
        "SELECT count(*) FROM ledger_entry WHERE book_id = :b AND entry_date >= :s AND finance_transaction_id IS NULL"
    ), {"b": book_id, "s": start}) or 0)


def effective_date(db: Session, book: FinanceBook, today: date) -> tuple[date, str, bool]:
    """Stichtag der Umstellung: Beginn des laufenden Jahres (sofort), wenn es keine Buchung der doppelten Buchhaltung
    enthält; sonst Beginn des nächsten Jahres (geplant)."""
    start, end, label = _bounds(db, book, today)
    if _double_entries_from(db, book.id, start) == 0:
        return start, label, True
    next_start, _next_end, next_label = _bounds(db, book, end + timedelta(days=1))
    return next_start, next_label, False


def blockers(db: Session, book: FinanceBook, effective_from: date) -> list[Blocker]:
    """Was der Umstellung entgegensteht (alles mandanten- und buchscharf). Leer = Umstellung erlaubt."""
    p = {"t": book.tenant_id, "b": book.id}
    out: list[Blocker] = []

    rows = db.execute(sql("""
        SELECT number, total_rappen - paid_rappen AS open_rappen FROM invoice
         WHERE tenant_id = :t AND book_id = :b AND status IN ('issued', 'partially_paid')
         ORDER BY issue_date NULLS LAST, id
    """), p).all()
    if rows:
        out.append(Blocker("receivables", len(rows), sum(int(r.open_rappen or 0) for r in rows),
                           [r.number or "?" for r in rows[:MAX_DETAILS]]))
    rows = db.execute(sql("""
        SELECT number, fees_rappen - fees_paid_rappen AS open_rappen FROM invoice
         WHERE tenant_id = :t AND book_id = :b AND fees_rappen > fees_paid_rappen
           AND status NOT IN ('issued', 'partially_paid', 'cancelled', 'credited', 'written_off')
         ORDER BY issue_date NULLS LAST, id
    """), p).all()
    if rows:
        out.append(Blocker("fees", len(rows), sum(int(r.open_rappen or 0) for r in rows), [r.number or "?" for r in rows[:MAX_DETAILS]]))
    rows = db.execute(sql("""
        SELECT i.number, i.total_rappen - COALESCE((SELECT SUM(p.amount_rappen) FROM supplier_invoice_payment p
                                                     WHERE p.invoice_id = i.id AND p.tenant_id = i.tenant_id), 0) AS open_rappen
          FROM supplier_invoice i
         WHERE i.tenant_id = :t AND i.book_id = :b AND i.status IN ('open', 'partially_paid')
         ORDER BY i.due_date NULLS LAST, i.id
    """), p).all()
    if rows:
        out.append(Blocker("payables", len(rows), sum(int(r.open_rappen or 0) for r in rows), [r.number or "?" for r in rows[:MAX_DETAILS]]))
    rows = db.execute(sql("""
        SELECT amount_rappen FROM finance_credit_balance
         WHERE tenant_id = :t AND book_id = :b AND status IN ('open', 'refund_pending')
    """), p).all()
    if rows:
        out.append(Blocker("credits", len(rows), sum(int(r.amount_rappen) for r in rows)))
    # Bilanzkonten ausser Geldkonten und Eigenkapital: Saldo (Soll − Haben) je Konto und Währung ≠ 0
    rows = db.execute(sql("""
        SELECT la.number, la.name, la.template_key, ll.currency, SUM(ll.debit_rappen - ll.credit_rappen) AS balance
          FROM ledger_line ll
          JOIN ledger_account la ON la.id = ll.ledger_account_id AND la.tenant_id = ll.tenant_id
         WHERE ll.tenant_id = :t AND ll.book_id = :b AND la.kind IN ('asset', 'liability')
           AND la.is_group = false AND la.finance_account_id IS NULL
         GROUP BY la.id, la.number, la.name, la.template_key, ll.currency
        HAVING SUM(ll.debit_rappen - ll.credit_rappen) <> 0
         ORDER BY la.number NULLS LAST, la.id
    """), p).all()
    if rows:
        out.append(Blocker("balances", len(rows), sum(abs(int(r.balance)) for r in rows),
                           [" ".join(x for x in (r.number, r.name or r.template_key) if x) for r in rows[:MAX_DETAILS]]))
    future = _double_entries_from(db, book.id, effective_from)
    if future:
        out.append(Blocker("future_entries", future, 0))
    return out


def check(db: Session, book: FinanceBook, *, today: date | None = None) -> BackCheck:
    if book.is_archived:
        raise MethodBackError("Ein archiviertes Buch kann nicht umgestellt werden.", code="book_archived")
    if book.method != "double":
        raise MethodBackError("Das Buch führt schon ein Kassenbuch.", code="already_cashbook")
    today = today or swiss_today()
    if book.cashbook_planned_from is not None:
        start = book.cashbook_planned_from
        _s, _e, label = _bounds(db, book, start)
        immediate = start <= today
    else:
        start, label, immediate = effective_date(db, book, today)
    closed = int(db.scalar(select(func.count()).select_from(FiscalYear).where(
        FiscalYear.book_id == book.id, FiscalYear.status == "closed", FiscalYear.end_date < start)) or 0)
    open_before = int(db.scalar(select(func.count()).select_from(FiscalYear).where(
        FiscalYear.book_id == book.id, FiscalYear.status == "open", FiscalYear.end_date < start)) or 0)
    return BackCheck(book=book, effective_from=start, effective_label=label, immediate=immediate,
                     blockers=blockers(db, book, start), closed_years=closed, open_years_before=open_before)


def _apply(db: Session, book: FinanceBook, start: date) -> None:
    book.method = "cashbook"
    book.cashbook_since = start
    book.cashbook_planned_from = None
    book.cashbook_planned_by = None
    book.cashbook_planned_at = None
    book.updated_at = datetime.now(UTC)
    db.flush()


def request(db: Session, book: FinanceBook, *, understood: bool, actor_user_id: int, today: date | None = None) -> BackCheck:
    """Umstellen (sofort) bzw. planen (nächstes Jahr). Pflicht: «Ich habe verstanden». Sperrt die Buchzeile, prüft alles
    erneut; bei einem Hindernis nichts geändert (``blocked``). Flush, kein Commit."""
    if not understood:
        raise MethodBackError("Bitte bestätigen: «Ich habe verstanden».", code="not_understood")
    book = lock_row(db, book)
    fiscal_year_service.lock_shared(db, book.id)
    if book.cashbook_planned_from is not None:
        raise MethodBackError("Die Umstellung ist schon geplant.", code="already_planned")
    result = check(db, book, today=today)
    if not result.allowed:
        raise MethodBackError("Die Umstellung ist blockiert.", code="blocked")
    if result.immediate:
        _apply(db, book, result.effective_from)
    else:
        book.cashbook_planned_from = result.effective_from
        book.cashbook_planned_by = actor_user_id
        book.cashbook_planned_at = datetime.now(UTC)
        book.updated_by = actor_user_id
        db.flush()
    return result


def cancel(db: Session, book: FinanceBook, *, actor_user_id: int) -> None:
    book = lock_row(db, book)
    if book.cashbook_planned_from is None:
        raise MethodBackError("Es ist keine Umstellung geplant.", code="not_planned")
    book.cashbook_planned_from = None
    book.cashbook_planned_by = None
    book.cashbook_planned_at = None
    book.updated_by = actor_user_id
    db.flush()


@dataclass
class DueResult:
    applied: int = 0
    blocked: int = 0
    books: list[uuid.UUID] = field(default_factory=list)


def apply_due(db: Session, *, today: date | None = None) -> DueResult:
    """Job ``finance_method_switch``: fällige, geplante Umstellungen ausführen - je Buch erneut geprüft. Blockiert etwas,
    bleibt die Planung stehen (die Einstellungen zeigen die Hindernisse) und der Lauf meldet es."""
    from app.core.error_log import record_system_error
    from app.core.tenant_scope import tenant_scope
    from app.services.audit_service import AuditService

    today = today or swiss_today()
    result = DueResult()
    due = [(row.id, row.tenant_id) for row in db.execute(
        select(FinanceBook.id, FinanceBook.tenant_id).where(FinanceBook.cashbook_planned_from <= today).order_by(FinanceBook.id))]
    db.rollback()
    for book_id, tenant_id in due:
        try:
            with tenant_scope(db, tenant_id):
                book = lock_row(db, db.get(FinanceBook, book_id))
                fiscal_year_service.lock_shared(db, book.id)
                if book.cashbook_planned_from is None or book.cashbook_planned_from > today or book.method != "double":
                    db.rollback()
                    continue
                state = check(db, book, today=today)
                if not state.allowed:
                    result.blocked += 1
                    db.rollback()
                    continue
                planned_by = book.cashbook_planned_by
                _apply(db, book, state.effective_from)
                AuditService().log(
                    db, action="finance_book.method_switched", tenant_id=tenant_id, actor_user_id=planned_by,
                    entity_type="finance_book", entity_id=book.id,
                    details={"method": "cashbook", "cashbook_since": state.effective_from.isoformat(), "planned": True},
                    commit=False,
                )
                db.commit()
                result.applied += 1
                result.books.append(book.public_id)
        except Exception as exc:  # noqa: BLE001 - nächstes Buch; Fehler sichtbar im Fehlerprotokoll
            db.rollback()
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            result.blocked += 1
    return result


class MethodSwitchJobError(RuntimeError):
    """Lauf mit blockierten Umstellungen: /admin/jobs zeigt ihn als fehlgeschlagen (Braucht Aufmerksamkeit)."""


def violations(db: Session) -> int:
    """Invariante (Integritätslauf): ein Kassenbuch mit ``cashbook_since`` hat ab dort keine Buchung der doppelten
    Buchhaltung; eine Planung gibt es nur für doppisch geführte Bücher (DB-Check)."""
    return int(db.scalar(sql("""
        SELECT count(*) FROM ledger_entry le JOIN finance_book fb ON fb.id = le.book_id AND fb.tenant_id = le.tenant_id
         WHERE fb.method = 'cashbook' AND fb.cashbook_since IS NOT NULL AND le.entry_date >= fb.cashbook_since
           AND le.finance_transaction_id IS NULL
    """)) or 0)


def run_job(db: Session) -> dict[str, int]:
    result = apply_due(db)
    broken = violations(db)
    db.rollback()
    if result.blocked or broken:
        raise MethodSwitchJobError(
            f"Umstellung auf Kassenbuch: {result.blocked} blockiert, {broken} Buchung(en) der doppelten Buchhaltung im Kassenbuch")
    return {"applied": result.applied, "blocked": result.blocked, "violations": broken}
