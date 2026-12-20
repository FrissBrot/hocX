"""Aufgabenpaket-Budget je Aufgabenpaket (Kostenstelle) (Paket 3b, hocX 1.18).

Budget je **Aufgabenpaket** (``task_package_budget``), die Werte je Ertrags-/Aufwandkonto oder
-Gruppe (``task_package_budget_line``, beide Ebenen wie der Budget-Kern). Das Aufgabenpaket ist eine
zum Termin **orthogonale** Kostenstelle: eine Buchung kann einen Termin UND/ODER ein Aufgabenpaket
tragen (unabhängige Kostenobjekte). Das **Ist** rechnet dieser Dienst aus den Hauptbuch-Zeilen
(``ledger_line``) **dieses Aufgabenpakets** desselben Buchs im Zeitraum des Geschäftsjahres - dieselbe
Datenquelle und Vorzeichen-Regel wie die Erfolgsrechnung (F3), das Projekt-/Lagerbudget (Paket 3) und
der Budget-Kern, zusätzlich auf das Aufgabenpaket gefiltert. Das Aufgabenpaket einer Zeile kommt
vereinheitlicht aus ``COALESCE(ledger_line.task_package_id, finance_transaction.task_package_id)``
(Journal trägt es auf der Zeile; die einfache Buchung auf der Transaktion, 1890) - siehe
``package_actuals``. Überschreitungen werden nur gemeldet, nie blockiert (Entscheid 18.12.,
``budget_math``).

Qualitätsregel Finanzen: Beträge nur als Ganzzahl in Rappen; keine Personendaten in den Aggregaten.
Die Rechenkerne ``budget_math``/``accounting_math`` sind datenbankfrei und werden durch eine
unabhängige Nachrechnung direkt auf den Rohzeilen geprüft (tests/test_task_package_budget_service.py).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.entities import (
    FinanceBook,
    FinanceTransaction,
    FiscalYear,
    LedgerAccount,
    LedgerEntry,
    LedgerLine,
    TaskPackageBudget,
    TaskPackageBudgetLine,
)
from app.services import accounting_math, budget_math, public_id_service


class TaskPackageBudgetError(ValueError):
    """Erwartete, kuratierte Ablehnung (Route: 422 mit ``code``, Oberfläche übersetzt
    ``finances.taskPackageBudget.errors.<code>``)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


# ── Aufgabenpaket-Budget und Zeilen verwalten ──────────────────────────────────


def get_task_package_budget(db: Session, book_id: int, fiscal_year_id: int, task_package_id: int) -> TaskPackageBudget | None:
    return db.scalar(
        select(TaskPackageBudget).where(
            TaskPackageBudget.book_id == book_id,
            TaskPackageBudget.fiscal_year_id == fiscal_year_id,
            TaskPackageBudget.task_package_id == task_package_id,
        )
    )


def ensure_task_package_budget(
    db: Session, tenant_id: int, book_id: int, fiscal_year_id: int, task_package_id: int, *, actor_user_id: int | None
) -> TaskPackageBudget:
    """Aufgabenpaket-Budget je Buch/Jahr/Aufgabenpaket holen oder anlegen (idempotent; die eindeutige
    Regel ``uq_task_package_budget_book_year_package`` fängt Parallelität)."""
    existing = get_task_package_budget(db, book_id, fiscal_year_id, task_package_id)
    if existing is not None:
        return existing
    budget = TaskPackageBudget(
        tenant_id=tenant_id, book_id=book_id, fiscal_year_id=fiscal_year_id, task_package_id=task_package_id,
        created_by=actor_user_id, updated_by=actor_user_id,
    )
    db.add(budget)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        again = get_task_package_budget(db, book_id, fiscal_year_id, task_package_id)
        if again is None:
            raise
        return again
    return budget


def _budgetable_account(db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID) -> LedgerAccount:
    account = public_id_service.get_by_public_id(db, LedgerAccount, public_id, tenant_id=tenant_id)
    if account is None or account.book_id != book_id:
        raise TaskPackageBudgetError("Konto nicht gefunden.", code="account_not_found")
    if account.is_archived:
        raise TaskPackageBudgetError("Konto ist archiviert.", code="account_archived")
    if account.kind not in budget_math.BUDGET_KINDS:
        raise TaskPackageBudgetError("Budget nur auf Ertrags- und Aufwandkonten.", code="account_kind")
    return account


def set_line(
    db: Session, budget: TaskPackageBudget, account_public_id: uuid.UUID, *, amount_rappen: int, note: str | None,
    actor_user_id: int | None,
) -> TaskPackageBudgetLine:
    """Budgetwert eines Kontos im Aufgabenpaket-Budget setzen (anlegen oder aktualisieren). Betrag in
    Rappen, ≥ 0."""
    if type(amount_rappen) is not int or amount_rappen < 0:
        raise TaskPackageBudgetError("Betrag nur als Ganzzahl in Rappen, nicht negativ.", code="invalid_amount")
    account = _budgetable_account(db, budget.tenant_id, budget.book_id, account_public_id)
    clean_note = (note or "").strip() or None
    line = db.scalar(
        select(TaskPackageBudgetLine).where(
            TaskPackageBudgetLine.task_package_budget_id == budget.id, TaskPackageBudgetLine.ledger_account_id == account.id
        )
    )
    if line is None:
        line = TaskPackageBudgetLine(
            tenant_id=budget.tenant_id, book_id=budget.book_id, task_package_budget_id=budget.id,
            ledger_account_id=account.id, amount_rappen=amount_rappen, note=clean_note,
            created_by=actor_user_id, updated_by=actor_user_id,
        )
        db.add(line)
    else:
        line.amount_rappen = amount_rappen
        line.note = clean_note
        line.updated_by = actor_user_id
        line.lock_version += 1
    budget.updated_by = actor_user_id
    budget.lock_version += 1
    db.flush()
    return line


def remove_line(db: Session, budget: TaskPackageBudget, account_public_id: uuid.UUID, *, actor_user_id: int | None) -> bool:
    account = public_id_service.get_by_public_id(db, LedgerAccount, account_public_id, tenant_id=budget.tenant_id)
    if account is None:
        return False
    line = db.scalar(
        select(TaskPackageBudgetLine).where(
            TaskPackageBudgetLine.task_package_budget_id == budget.id, TaskPackageBudgetLine.ledger_account_id == account.id
        )
    )
    if line is None:
        return False
    db.delete(line)
    budget.updated_by = actor_user_id
    budget.lock_version += 1
    db.flush()
    return True


# ── Ist-Abgleich je Aufgabenpaket (unabhängig nachgerechnet gegen die Rohzeilen) ──


def package_actuals(db: Session, book: FinanceBook, year: FiscalYear, task_package_id: int, *, accounts: list[LedgerAccount] | None = None) -> dict[int, int]:
    """Signiertes Ist je Ertrags-/Aufwandkonto **und** je Gruppe dieses **Aufgabenpakets**
    (Kostenstelle) im Geschäftsjahr, in der Buchwährung. Richtung: Ertrag Haben − Soll, Aufwand
    Soll − Haben (``accounting_math.signed_balance``); Gruppen über ``accounting_math.roll_up``. Nur die
    Buchwährung zählt (wie die Erfolgsrechnung/der Budget-Kern/das Projekt-Budget).

    Das Aufgabenpaket einer Hauptbuch-Zeile steckt an zwei Stellen und wird hier vereinheitlicht: beim
    **Journal** (F2) trägt die Zeile selbst ``ledger_line.task_package_id``; bei der **einfachen
    Buchung** (Kassenbuch) liegt es auf der ``finance_transaction`` (der Spiegel-Trigger lässt
    ``ledger_line.task_package_id`` leer, wie bei ``event_id``), erreichbar über
    ``ledger_entry.finance_transaction_id``. Beide Wege sind sich gegenseitig ausschliessend, darum ist
    das wirksame Aufgabenpaket ``COALESCE(ledger_line.task_package_id, finance_transaction.task_package_id)``
    - so zählt das Ist Kassenbuch- UND Journalbuchungen auf das Aufgabenpaket, ohne Doppelzählung (genau
    eine Hauptbuch-Zeile je Betrag)."""
    cur = book.currency
    if accounts is None:
        accounts = list(db.scalars(select(LedgerAccount).where(LedgerAccount.book_id == book.id)).all())
    by_id = {a.id: a for a in accounts}
    parents: dict[int, int | None] = {a.id: a.parent_id for a in accounts}
    kinds: dict[int, str] = {a.id: a.kind for a in accounts}
    effective_package = func.coalesce(LedgerLine.task_package_id, FinanceTransaction.task_package_id)
    rows = db.execute(
        select(
            LedgerLine.ledger_account_id,
            func.coalesce(func.sum(LedgerLine.debit_rappen), 0),
            func.coalesce(func.sum(LedgerLine.credit_rappen), 0),
        )
        .join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .outerjoin(FinanceTransaction, FinanceTransaction.id == LedgerEntry.finance_transaction_id)
        .where(
            LedgerLine.book_id == book.id,
            effective_package == task_package_id,
            LedgerLine.currency == cur,
            LedgerEntry.entry_date >= year.start_date,
            LedgerEntry.entry_date <= year.end_date,
        )
        .group_by(LedgerLine.ledger_account_id)
    ).all()
    leaf_dc: dict[int, tuple[int, int]] = {}
    for account_id, debit, credit in rows:
        account = by_id.get(account_id)
        # Nur Blätter der Erfolgsrechnung (Ertrag/Aufwand, keine Gruppe) fliessen direkt ins Ist;
        # Gruppen entstehen über den Rollup.
        if account is None or account.is_group or account.kind not in budget_math.BUDGET_KINDS:
            continue
        leaf_dc[account_id] = (int(debit or 0), int(credit or 0))
    actual: dict[int, int] = {
        account_id: accounting_math.signed_balance(kinds[account_id], debit, credit)
        for account_id, (debit, credit) in leaf_dc.items()
    }
    group_totals = accounting_math.roll_up(parents, {aid: {cur: dc} for aid, dc in leaf_dc.items()})
    for group_id, by_currency in group_totals.items():
        debit, credit = by_currency.get(cur, (0, 0))
        actual[group_id] = accounting_math.signed_balance(kinds.get(group_id, "expense"), debit, credit)
    return actual


@dataclass
class TaskPackageBudgetLineResult:
    account_public_id: uuid.UUID
    number: str | None
    name: str | None
    kind: str
    is_group: bool
    parent_public_id: uuid.UUID | None
    budget_rappen: int
    actual_rappen: int
    remaining_rappen: int
    over_budget: bool
    usage_permille: int | None
    # «subsumiert»: ein übergeordnetes Konto ist ebenfalls budgetiert (zählt nicht in die Summen).
    subsumed: bool
    note: str | None
    line_public_id: uuid.UUID
    lock_version: int


@dataclass
class TaskPackageBudgetComparison:
    # Interne Aufgabenpaket-Id (Kostenstelle). Name des Aufgabenpakets liefert der Aufrufer über die
    # Sichtregel (finance_task_package_service) - dieser Dienst lädt bewusst keine Aufgabenpaket-Zeilen
    # und entscheidet nicht über die Sichtbarkeit (keine Leckage von Namen).
    task_package_id: int
    budget: TaskPackageBudget | None
    currency: str
    fiscal_year_label: str | None
    fiscal_year_closed: bool
    note: str | None = None
    lines: list[TaskPackageBudgetLineResult] = field(default_factory=list)
    income_budget_rappen: int = 0
    income_actual_rappen: int = 0
    expense_budget_rappen: int = 0
    expense_actual_rappen: int = 0
    over_count: int = 0

    @property
    def expense_remaining_rappen(self) -> int:
        """Rest zum Aufwandbudget (Budget − Ist); negativ = über dem Budget."""
        return budget_math.remaining_rappen(self.expense_budget_rappen, self.expense_actual_rappen)


def comparison(
    db: Session, book: FinanceBook, year: FiscalYear, task_package_id: int, *, accounts: list[LedgerAccount] | None = None
) -> TaskPackageBudgetComparison:
    """Budget und Ist je Konto/Gruppe für ein Aufgabenpaket (interne Id) im Geschäftsjahr. Reihenfolge
    wie der Kontenplan (Art, Sortierung, Nummer). ``accounts`` kann vorgeladen übergeben werden
    (Übersicht), sonst lädt der Dienst sie selbst. Die **Sichtbarkeit** des Aufgabenpakets prüft der
    Aufrufer (Route über ``finance_task_package_service``); dieser Dienst rechnet nur und lädt keine
    Aufgabenpaket-Zeile."""
    budget = get_task_package_budget(db, book.id, year.id, task_package_id)
    result = TaskPackageBudgetComparison(
        task_package_id=task_package_id, budget=budget, currency=book.currency, fiscal_year_label=year.label,
        fiscal_year_closed=year.status == "closed", note=budget.note if budget is not None else None,
    )
    if budget is None:
        return result
    if accounts is None:
        accounts = list(db.scalars(select(LedgerAccount).where(LedgerAccount.book_id == book.id)).all())
    actual = package_actuals(db, book, year, task_package_id, accounts=accounts)
    parent_of: dict[int, int | None] = {a.id: a.parent_id for a in accounts}
    public_of: dict[int, uuid.UUID] = {a.id: a.public_id for a in accounts}
    rows = db.execute(
        select(TaskPackageBudgetLine, LedgerAccount)
        .join(LedgerAccount, LedgerAccount.id == TaskPackageBudgetLine.ledger_account_id)
        .where(TaskPackageBudgetLine.task_package_budget_id == budget.id)
        .order_by(LedgerAccount.kind, LedgerAccount.sort_index, LedgerAccount.number, LedgerAccount.id)
    ).all()
    budgeted_ids = {account.id for _, account in rows}

    def _subsumed(account_id: int) -> bool:
        seen = {account_id}
        parent = parent_of.get(account_id)
        while parent is not None and parent not in seen:
            if parent in budgeted_ids:
                return True
            seen.add(parent)
            parent = parent_of.get(parent)
        return False

    for line, account in rows:
        actual_rappen = int(actual.get(account.id, 0))
        over = budget_math.is_over_budget(account.kind, int(line.amount_rappen), actual_rappen)
        subsumed = _subsumed(account.id)
        result.lines.append(TaskPackageBudgetLineResult(
            account_public_id=account.public_id, number=account.number, name=account.name, kind=account.kind,
            is_group=account.is_group,
            parent_public_id=public_of.get(account.parent_id) if account.parent_id else None,
            budget_rappen=int(line.amount_rappen), actual_rappen=actual_rappen,
            remaining_rappen=budget_math.remaining_rappen(int(line.amount_rappen), actual_rappen),
            over_budget=over, usage_permille=budget_math.usage_permille(int(line.amount_rappen), actual_rappen),
            subsumed=subsumed, note=line.note, line_public_id=line.public_id, lock_version=int(line.lock_version),
        ))
        # over_count zählt JEDE überschrittene Aufwandzeile (auch subsumierte feine Vorgaben); die
        # Summen schliessen subsumierte Zeilen dagegen aus (keine Doppelzählung) - wie der Budget-Kern.
        if over:
            result.over_count += 1
        if not subsumed:
            if account.kind == "income":
                result.income_budget_rappen += int(line.amount_rappen)
                result.income_actual_rappen += actual_rappen
            else:
                result.expense_budget_rappen += int(line.amount_rappen)
                result.expense_actual_rappen += actual_rappen
    return result


def overview(db: Session, book: FinanceBook, year: FiscalYear) -> list[TaskPackageBudgetComparison]:
    """Alle Aufgabenpaket-Budgets eines Buchs und Geschäftsjahres, je eine Vergleichsrechnung (nach
    interner Aufgabenpaket-Id). Nur Budgets des eigenen Mandanten (RLS über ``book``/
    ``task_package_budget``). Dieser Dienst lädt **keine** Aufgabenpaket-Zeilen und prüft **nicht** die
    Sichtbarkeit - das macht die Route über ``finance_task_package_service.task_package_labels``: ein
    Budget auf einem für die Person nicht sichtbaren Aufgabenpaket bekommt dort kein Label und fällt aus
    der Antwort (Muster ``label_transactions`` des Projekt-Budgets)."""
    budgets = db.scalars(
        select(TaskPackageBudget)
        .where(TaskPackageBudget.book_id == book.id, TaskPackageBudget.fiscal_year_id == year.id)
        .order_by(TaskPackageBudget.task_package_id)
    ).all()
    if not budgets:
        return []
    accounts = list(db.scalars(select(LedgerAccount).where(LedgerAccount.book_id == book.id)).all())
    return [comparison(db, book, year, budget.task_package_id, accounts=accounts) for budget in budgets]
