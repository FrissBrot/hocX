"""Methode eines Finanzbuchs zurückstellen: doppelte Buchhaltung -> Kassenbuch (1.19, Mockup Nr. 91 Fassung 2).

Regeln (Brief Nr. 91, Entscheid «blockieren bis erledigt», Finanz-Review 27.12.):

* **Nur auf einen Jahresbeginn, sofort.** Stichtag = Beginn des laufenden Geschäftsjahrs (``fiscal_year``-Zeile). Erlaubt
  nur, wenn alle früheren Geschäftsjahre **abgeschlossen** sind (sonst entstünden dort per Abgrenzung/Journal wieder
  Bilanzsalden, die das Kassenbuch nicht kennt) und das laufende Jahr noch keine Buchung der doppelten Buchhaltung
  enthält (Hauptbuch-Buchung ohne einfache Kassenbuch-Buchung, ``ledger_entry.finance_transaction_id IS NULL``: Journal,
  Rechnung, Zahlung auf Debitoren, Eröffnung, Abschreibung …). Sonst ist der Wechsel erst zu Beginn eines späteren
  Geschäftsjahrs möglich (Jahr abschliessen, dann umstellen, bevor doppisch gebucht wird). Keine Planung auf Vorrat:
  eine geplante Umstellung bliebe in der Praxis an offenen Posten des Jahreswechsels hängen.
* **Prüfliste, was entgegensteht** (alles muss erledigt sein, sonst blockiert): offene Vorjahre, offene Kundenrechnungen
  (Debitoren inkl. Mahnungen) und offene Mahngebühren, offene Lieferantenrechnungen (Kreditoren), offene Guthaben aus
  Überzahlungen, jedes Bilanzkonto ausser Geldkonten und Eigenkapital mit Saldo ≠ 0 (Debitoren, Kreditoren,
  Abgrenzungen, Anlagen, MWST, Darlehen …) und Buchungen der doppelten Buchhaltung ab dem Stichtag.
* **Nichts wird umgebucht.** Die Umstellung ändert nur die Methode und hält ``cashbook_since`` fest. Abgeschlossene Jahre
  bleiben in ihrer Methode (Bilanz, Erfolgsrechnung, Journal lesbar). Nach der Umstellung verhindert die Datenbank
  jede neue Buchung der doppelten Buchhaltung, an jedem Datum (auch in einem wiedereröffneten Vorjahr) (Trigger ``hocx_ledger_entry_cashbook_guard``, HX030); Rechnungen und
  Lieferantenrechnungen aus der Doppel-Zeit lassen sich im Kassenbuch nicht mehr ändern (``double_era_invoice``).
  Salden vorher = nachher (Tests). Der Integritätslauf ``finance_method_consistency`` meldet Verstösse.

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

JOB_NAME = "finance_method_consistency"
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
    """Stichtag: Beginn des laufenden Jahres; ``True``, wenn das Jahr noch keine Buchung der doppelten Buchhaltung hat
    (sonst frühestens der Beginn des nächsten Jahres, ``False``)."""
    start, end, label = _bounds(db, book, today)
    if _double_entries_from(db, book.id, start) == 0:
        return start, label, True
    return end + timedelta(days=1), _bounds(db, book, end + timedelta(days=1))[2], False


def _open_years_before(db: Session, book: FinanceBook, start: date) -> list[str]:
    return list(db.scalars(select(FiscalYear.label).where(
        FiscalYear.tenant_id == book.tenant_id, FiscalYear.book_id == book.id, FiscalYear.status == "open",
        FiscalYear.start_date < start).order_by(FiscalYear.start_date)))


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
    open_years = _open_years_before(db, book, effective_from)
    if open_years:
        out.insert(0, Blocker("open_years", len(open_years), 0, open_years[:MAX_DETAILS]))
    return out


def check(db: Session, book: FinanceBook, *, today: date | None = None) -> BackCheck:
    if book.is_archived:
        raise MethodBackError("Ein archiviertes Buch kann nicht umgestellt werden.", code="book_archived")
    if book.method != "double":
        raise MethodBackError("Das Buch führt schon ein Kassenbuch.", code="already_cashbook")
    today = today or swiss_today()
    start, label, immediate = effective_date(db, book, today)
    closed = int(db.scalar(select(func.count()).select_from(FiscalYear).where(
        FiscalYear.tenant_id == book.tenant_id, FiscalYear.book_id == book.id, FiscalYear.status == "closed",
        FiscalYear.end_date < start)) or 0)
    found = blockers(db, book, start)
    if not immediate:
        # Das laufende Jahr hat schon doppische Buchungen: heute gar nicht möglich (nur zu Beginn eines späteren Jahres)
        found.insert(0, Blocker("year_started", _double_entries_from(db, book.id, _bounds(db, book, today)[0]), 0))
    return BackCheck(book=book, effective_from=start, effective_label=label, immediate=immediate,
                     blockers=found, closed_years=closed, open_years_before=len(_open_years_before(db, book, start)))


def request(db: Session, book: FinanceBook, *, understood: bool, actor_user_id: int, today: date | None = None) -> BackCheck:
    """Umstellen zum Beginn des laufenden Jahres. Pflicht: «Ich habe verstanden». Sperrt die Buchzeile und exklusiv das
    Buch (wie der Jahresabschluss), prüft alles erneut; bei einem Hindernis nichts geändert (``blocked``). Flush."""
    if not understood:
        raise MethodBackError("Bitte bestätigen: «Ich habe verstanden».", code="not_understood")
    # Sperrreihenfolge wie die Buchungsdienste (erst Beratungssperre je Buch, dann Zeile) - keine Verklemmung (Review N2)
    fiscal_year_service._lock(db, book.id)
    book = lock_row(db, book)
    today = today or swiss_today()
    result = check(db, book, today=today)
    if not result.allowed:
        raise MethodBackError("Die Umstellung ist blockiert.", code="blocked")
    # Stichtag ist der Beginn einer echten Geschäftsjahr-Zeile (legt das laufende Jahr bei Bedarf an, Review M2)
    fiscal_year_service.ensure_years(db, book.tenant_id, book.id, upto=today, today=today)
    year = db.scalar(select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date <= today,
                                              FiscalYear.end_date >= today))
    if year is None or year.start_date != result.effective_from:
        raise MethodBackError("Der Stichtag passt nicht zum Geschäftsjahr.", code="blocked")
    book.method = "cashbook"
    book.cashbook_since = year.start_date
    book.updated_at = datetime.now(UTC)
    book.updated_by = actor_user_id
    db.flush()
    return result


class MethodConsistencyError(RuntimeError):
    """Verstoss gefunden: /admin/jobs zeigt den Lauf als fehlgeschlagen (Braucht Aufmerksamkeit), korrigiert wird nichts."""


def violations(db: Session) -> int:
    """Invarianten (Integritätslauf): ein Kassenbuch mit ``cashbook_since`` hat ab dort keine Buchung der doppelten
    Buchhaltung (Saldi trägt das Kassenbuch über Kategorien selbst, z. B. Guthaben); ``cashbook_since`` ist ein
    Geschäftsjahr-Beginn. Zählt Bücher mit Verstoss (mandantenübergreifend nur die Zahl)."""
    return int(db.scalar(sql("""
        SELECT count(*) FROM finance_book fb
         WHERE fb.method = 'cashbook' AND fb.cashbook_since IS NOT NULL AND (
               EXISTS (SELECT 1 FROM ledger_entry le WHERE le.book_id = fb.id AND le.tenant_id = fb.tenant_id
                        AND le.entry_date >= fb.cashbook_since AND le.finance_transaction_id IS NULL)
            OR NOT EXISTS (SELECT 1 FROM fiscal_year fy WHERE fy.book_id = fb.id AND fy.start_date = fb.cashbook_since))
    """)) or 0)


def run_job(db: Session) -> dict[str, int]:
    broken = violations(db)
    db.rollback()
    if broken:
        raise MethodConsistencyError(f"Kassenbuch nach Rückweg: {broken} Buch/Bücher mit Buchung der doppelten Buchhaltung, "
                                     "oder ungültigem Stichtag")
    return {"violations": broken}
