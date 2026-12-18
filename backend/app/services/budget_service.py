"""Jahresbudget je Finanzbuch und Geschäftsjahr (Budget-Kern, hocX 1.18).

Budget wird je Buch und Geschäftsjahr geführt (``budget``), die Werte je Ertrags-/Aufwandkonto oder
-Gruppe (``budget_line``, Entscheid 18.12.: beide Ebenen). Das **Ist** rechnet dieser Dienst aus den
Hauptbuch-Zeilen (``ledger_line``) desselben Buchs im Zeitraum des Geschäftsjahres - dieselbe
Datenquelle wie die Erfolgsrechnung (F3), über ``ledger_service.balances`` und
``accounting_math``. Überschreitungen werden nur gemeldet, nie blockiert (``budget_math``).

Qualitätsregel Finanzen: Beträge nur als Ganzzahl in Rappen; keine Personendaten in den Aggregaten.
Die Rechenkerne ``budget_math``/``accounting_math`` sind datenbankfrei und werden zusätzlich durch
eine unabhängige Nachrechnung direkt auf den Rohzeilen geprüft (tests/test_budget_service.py)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.entities import Budget, BudgetLine, FinanceBook, FiscalYear, LedgerAccount
from app.services import accounting_math, budget_math, ledger_service, public_id_service


class BudgetError(ValueError):
    """Erwartete, kuratierte Ablehnung (Route: 409/422 mit ``code``, Oberfläche übersetzt
    ``finances.budget.errors.<code>``)."""

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


# ── Budget und Zeilen verwalten ───────────────────────────────────────────────


def get_budget(db: Session, book_id: int, fiscal_year_id: int) -> Budget | None:
    return db.scalar(select(Budget).where(Budget.book_id == book_id, Budget.fiscal_year_id == fiscal_year_id))


def ensure_budget(db: Session, tenant_id: int, book_id: int, fiscal_year_id: int, *, actor_user_id: int | None) -> Budget:
    """Budget je Buch/Jahr holen oder anlegen (idempotent; ``uq_budget_book_year`` fängt Parallelität)."""
    existing = get_budget(db, book_id, fiscal_year_id)
    if existing is not None:
        return existing
    budget = Budget(
        tenant_id=tenant_id, book_id=book_id, fiscal_year_id=fiscal_year_id, source="manual",
        created_by=actor_user_id, updated_by=actor_user_id,
    )
    db.add(budget)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        again = get_budget(db, book_id, fiscal_year_id)
        if again is None:
            raise
        return again
    return budget


def _budgetable_account(db: Session, tenant_id: int, book_id: int, public_id: uuid.UUID) -> LedgerAccount:
    account = public_id_service.get_by_public_id(db, LedgerAccount, public_id, tenant_id=tenant_id)
    if account is None or account.book_id != book_id:
        raise BudgetError("Konto nicht gefunden.", code="account_not_found")
    if account.is_archived:
        raise BudgetError("Konto ist archiviert.", code="account_archived")
    if account.kind not in budget_math.BUDGET_KINDS:
        raise BudgetError("Budget nur auf Ertrags- und Aufwandkonten.", code="account_kind")
    return account


def set_line(
    db: Session, budget: Budget, account_public_id: uuid.UUID, *, amount_rappen: int, note: str | None,
    actor_user_id: int | None,
) -> BudgetLine:
    """Budgetwert eines Kontos setzen (anlegen oder aktualisieren). Betrag in Rappen, ≥ 0."""
    if type(amount_rappen) is not int or amount_rappen < 0:
        raise BudgetError("Betrag nur als Ganzzahl in Rappen, nicht negativ.", code="invalid_amount")
    account = _budgetable_account(db, budget.tenant_id, budget.book_id, account_public_id)
    clean_note = (note or "").strip() or None
    line = db.scalar(
        select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == account.id)
    )
    if line is not None and line.decision_id is not None:
        # Aus einem Finanzbeschluss abgeleitete Zeile (1860): sie wird nur über den Beschluss
        # geändert, nicht über das manuelle Budget (sonst liefen Beschluss und Budget auseinander).
        raise BudgetError("Diese Budgetzeile stammt aus einem Finanzbeschluss.", code="decision_managed")
    if line is None:
        line = BudgetLine(
            tenant_id=budget.tenant_id, book_id=budget.book_id, budget_id=budget.id,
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


def remove_line(db: Session, budget: Budget, account_public_id: uuid.UUID, *, actor_user_id: int | None) -> bool:
    account = public_id_service.get_by_public_id(db, LedgerAccount, account_public_id, tenant_id=budget.tenant_id)
    if account is None:
        return False
    line = db.scalar(
        select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == account.id)
    )
    if line is None:
        return False
    if line.decision_id is not None:
        # Aus einem Finanzbeschluss abgeleitete Zeile (1860): nur über den Beschluss entfernbar.
        raise BudgetError("Diese Budgetzeile stammt aus einem Finanzbeschluss.", code="decision_managed")
    db.delete(line)
    budget.updated_by = actor_user_id
    budget.lock_version += 1
    db.flush()
    return True


def set_decision_line(
    db: Session, budget: Budget, account: LedgerAccount, *, amount_rappen: int, decision_id: int, note: str | None,
    actor_user_id: int | None,
) -> BudgetLine:
    """Budgetzeile aus einem Finanzbeschluss setzen/abgleichen (1860). Wie ``set_line``, aber die Zeile
    trägt ``decision_id`` (``source = decision``); nur der Beschluss-Dienst ruft das auf. ``account``
    ist bereits aufgelöst und geprüft (Ertrag/Aufwand, gleiches Buch) - der Guard ``hocx_budget_line_guard``
    erzwingt zusätzlich HX010/HX011/HX012."""
    if type(amount_rappen) is not int or amount_rappen < 0:
        raise BudgetError("Betrag nur als Ganzzahl in Rappen, nicht negativ.", code="invalid_amount")
    clean_note = (note or "").strip() or None
    line = db.scalar(
        select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == account.id)
    )
    if line is not None and line.decision_id is None:
        # Für dieses Konto besteht bereits ein manuell erfasstes Budget: ein Beschluss überschreibt es
        # nicht still (Finanz-Null-Fehler); das manuelle Budget zuerst entfernen.
        raise BudgetError("Für dieses Konto besteht bereits ein manuelles Budget.", code="account_has_manual_budget")
    if line is not None and line.decision_id != decision_id:
        # Für dieses Konto gibt es im selben Jahr bereits einen anderen Finanzbeschluss.
        raise BudgetError("Für dieses Konto besteht bereits ein anderer Finanzbeschluss.", code="account_has_decision")
    if line is None:
        line = BudgetLine(
            tenant_id=budget.tenant_id, book_id=budget.book_id, budget_id=budget.id,
            ledger_account_id=account.id, amount_rappen=amount_rappen, note=clean_note,
            decision_id=decision_id, created_by=actor_user_id, updated_by=actor_user_id,
        )
        db.add(line)
    else:
        line.amount_rappen = amount_rappen
        line.note = clean_note
        line.decision_id = decision_id
        line.updated_by = actor_user_id
        line.lock_version += 1
    budget.updated_by = actor_user_id
    budget.lock_version += 1
    db.flush()
    return line


def remove_decision_line(db: Session, budget_id: int, decision_id: int) -> None:
    """Die aus einem Beschluss abgeleitete Budgetzeile entfernen (beim Löschen des Beschlusses)."""
    line = db.scalar(
        select(BudgetLine).where(BudgetLine.budget_id == budget_id, BudgetLine.decision_id == decision_id)
    )
    if line is not None:
        db.delete(line)
        db.flush()


@dataclass
class BudgetSignal:
    """Budgetstand eines Kontos für die Warnung beim Buchen (1860, Entscheid 18.12.: warnen, nie
    blockieren). ``over_budget`` nur beim Aufwand, wenn das Ist das Budget übersteigt. ``account_id``
    ist die **budgetierte** Ebene, auf die sich die Zahlen beziehen (das gebuchte Blatt **oder** eine
    budgetierte Vorfahren-Gruppe darüber) - die Warnung nennt genau dieses Konto, nie ein anderes."""

    account_id: int
    has_budget: bool
    budget_rappen: int
    actual_rappen: int
    remaining_rappen: int
    over_budget: bool
    usage_permille: int | None
    from_decision: bool


def account_signal(db: Session, book: FinanceBook, year: FiscalYear, ledger_account_id: int) -> BudgetSignal | None:
    """Budget/Ist für die Buchungs-Warnung des gebuchten Kontos. Prüft das Konto selbst **und** seine
    budgetierten Vorfahren-Gruppen (eine Buchung auf ein Blatt soll auch warnen, wenn die budgetierte
    Gruppe darüber überzogen ist); gibt die **nächstgelegene** budgetierte Ebene zurück, die über dem
    Budget liegt, sonst die nächstgelegene budgetierte Ebene überhaupt, sonst ``None`` (keine Warnung).
    Das Ist rechnet ``account_actuals`` unabhängig aus den Hauptbuch-Zeilen (Gruppen über Rollup)."""
    budget = get_budget(db, book.id, year.id)
    if budget is None:
        return None
    account = db.get(LedgerAccount, ledger_account_id)
    if account is None:
        return None
    # Vorfahren-Kette (Konto, dann Eltern), damit das nächstgelegene budgetierte Konto zuerst kommt.
    chain: list[int] = []
    seen: set[int] = set()
    current: int | None = ledger_account_id
    while current is not None and current not in seen:
        chain.append(current)
        seen.add(current)
        parent = db.get(LedgerAccount, current)
        current = parent.parent_id if parent is not None else None
    lines = {
        line.ledger_account_id: line
        for line in db.scalars(
            select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id.in_(chain))
        ).all()
    }
    if not lines:
        return None
    actuals = account_actuals(db, book, year)

    def _signal_for(account_id: int, line: BudgetLine) -> BudgetSignal:
        acct = db.get(LedgerAccount, account_id)
        actual = int(actuals.get(account_id, 0))
        budget_rappen = int(line.amount_rappen)
        return BudgetSignal(
            account_id=account_id, has_budget=True, budget_rappen=budget_rappen, actual_rappen=actual,
            remaining_rappen=budget_math.remaining_rappen(budget_rappen, actual),
            over_budget=budget_math.is_over_budget(acct.kind, budget_rappen, actual),
            usage_permille=budget_math.usage_permille(budget_rappen, actual),
            from_decision=line.decision_id is not None,
        )

    signals = [_signal_for(account_id, lines[account_id]) for account_id in chain if account_id in lines]
    # Zuerst die nächstgelegene überzogene Ebene (deutlich warnen), sonst die nächstgelegene budgetierte.
    for signal in signals:
        if signal.over_budget:
            return signal
    return signals[0]


# ── Ist-Abgleich (unabhängig nachgerechnet gegen die Rohzeilen) ────────────────


def account_actuals(db: Session, book: FinanceBook, year: FiscalYear) -> dict[int, int]:
    """Signiertes Ist je Ertrags-/Aufwandkonto **und** je Gruppe (Summe der Konten darunter) im
    Geschäftsjahr, in der Buchwährung. Richtung: Ertrag Haben − Soll, Aufwand Soll − Haben
    (``accounting_math.signed_balance``). Gruppen über ``accounting_math.roll_up``."""
    cur = book.currency
    rows = ledger_service.balances(db, book.id, start=year.start_date, end=year.end_date)
    parents: dict[int, int | None] = {}
    kinds: dict[int, str] = {}
    leaf_dc: dict[int, tuple[int, int]] = {}
    for row in rows:
        account = row.account
        parents[account.id] = account.parent_id
        kinds[account.id] = account.kind
        if account.is_group or account.kind not in budget_math.BUDGET_KINDS:
            continue
        # Nur die Buchwährung summieren (wie die Erfolgsrechnung F3, accounting_reports._ordered_rows):
        # Fremdwährungszeilen fliessen nicht ins Ist. Leere Platzhalter-Währung (Null-Betrag) zählt 0.
        if (row.currency or "") != cur:
            continue
        debit, credit = leaf_dc.get(account.id, (0, 0))
        leaf_dc[account.id] = (debit + int(row.debit_rappen), credit + int(row.credit_rappen))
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
class BudgetLineResult:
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
    # Eine Zeile ist «subsumiert», wenn ein übergeordnetes Konto ebenfalls budgetiert ist (feine
    # Verfeinerung einer groben Gruppen-Vorgabe): in den Summen zählt dann die Gruppe, nicht die Zeile.
    subsumed: bool
    note: str | None
    line_public_id: uuid.UUID
    lock_version: int
    # Zeile stammt aus einem Finanzbeschluss (1860): im manuellen Budget gesperrt, Badge «aus Beschluss».
    from_decision: bool = False


@dataclass
class BudgetComparison:
    budget: Budget | None
    currency: str
    fiscal_year_label: str | None
    fiscal_year_closed: bool
    lines: list[BudgetLineResult] = field(default_factory=list)
    income_budget_rappen: int = 0
    income_actual_rappen: int = 0
    expense_budget_rappen: int = 0
    expense_actual_rappen: int = 0
    over_count: int = 0


def comparison(db: Session, book: FinanceBook, year: FiscalYear) -> BudgetComparison:
    """Budget und Ist je Konto/Gruppe für das Geschäftsjahr (Oberfläche/Bericht). Reihenfolge wie der
    Kontenplan (Art, Sortierung, Nummer)."""
    budget = get_budget(db, book.id, year.id)
    result = BudgetComparison(
        budget=budget, currency=book.currency, fiscal_year_label=year.label,
        fiscal_year_closed=year.status == "closed",
    )
    if budget is None:
        return result
    actual = account_actuals(db, book, year)
    rows = db.execute(
        select(BudgetLine, LedgerAccount)
        .join(LedgerAccount, LedgerAccount.id == BudgetLine.ledger_account_id)
        .where(BudgetLine.budget_id == budget.id)
        .order_by(LedgerAccount.kind, LedgerAccount.sort_index, LedgerAccount.number, LedgerAccount.id)
    ).all()
    budgeted_ids = {account.id for _, account in rows}
    # Eltern je Konto, um «subsumierte» Zeilen zu erkennen (Vorfahr ebenfalls budgetiert).
    parent_of: dict[int, int | None] = {}
    public_of: dict[int, uuid.UUID] = {}
    for account in db.scalars(select(LedgerAccount).where(LedgerAccount.book_id == book.id)).all():
        parent_of[account.id] = account.parent_id
        public_of[account.id] = account.public_id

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
        result.lines.append(BudgetLineResult(
            account_public_id=account.public_id, number=account.number, name=account.name, kind=account.kind,
            is_group=account.is_group,
            parent_public_id=public_of.get(account.parent_id) if account.parent_id else None,
            budget_rappen=int(line.amount_rappen), actual_rappen=actual_rappen,
            remaining_rappen=budget_math.remaining_rappen(int(line.amount_rappen), actual_rappen),
            over_budget=over, usage_permille=budget_math.usage_permille(int(line.amount_rappen), actual_rappen),
            subsumed=subsumed, note=line.note, line_public_id=line.public_id, lock_version=int(line.lock_version),
            from_decision=line.decision_id is not None,
        ))
        # over_count zählt JEDE überschrittene Aufwandzeile (auch subsumierte, feine Vorgaben) - eine
        # überschrittene Fein-Vorgabe soll warnen, auch wenn ihre Gruppe im Rahmen bleibt. Die Summen
        # unten schliessen subsumierte Zeilen dagegen aus (keine Doppelzählung) - bewusst verschieden.
        if over:
            result.over_count += 1
        # Summen ohne Doppelzählung: nur Zeilen, deren Budget nicht schon in einer übergeordneten,
        # ebenfalls budgetierten Gruppe steckt.
        if not subsumed:
            if account.kind == "income":
                result.income_budget_rappen += int(line.amount_rappen)
                result.income_actual_rappen += actual_rappen
            else:
                result.expense_budget_rappen += int(line.amount_rappen)
                result.expense_actual_rappen += actual_rappen
    return result
