"""Projekt als Kostenstelle (1.19 P3): Budget, Ist, Abweichung und Buchungsliste je Projekt.

**Eine Zahlenquelle** (Bau-Prüfung 2.2/2.3): das Ist liest ausschliesslich das wirksame Projekt der
Hauptbuch-Zeile, ``COALESCE(ledger_line.project_id, finance_transaction.project_id)`` (Journal auf der Zeile,
einfache Buchung auf der Transaktion - genau eine Hauptbuch-Zeile je Betrag). Nie zusätzlich über den Termin
oder das Aufgabenpaket: eine Buchung mit Termin *und* Projekt zählt einmal zum Projekt (über ``project_id``),
und eine Buchung auf einen Termin des Projekts ohne ``project_id`` zählt **nicht** zum Projekt. Solche Zeilen
und Zeilen, deren Termin zu einem anderen Projekt gehört, werden gemeldet (``unassigned_*``, ``conflicting_*``,
Tageslauf ``run_consistency_job``), nie still korrigiert.

**Budget** (2.3, keine Datenmigration): die Termin-Budgets (``project_budget``) der Termine des Projekts - Summen
genau so, wie sie die Termin-Budgetrechnung zeigt (``project_budget_service.comparison``, subsumierte Zeilen
ausgeschlossen) - je Buch und Geschäftsjahr. Das direkte Kostenziel ``project.budget_rappen`` gilt für die ganze
Projektdauer und steht darum getrennt gegen den Aufwand aller Jahre (sonst zählte es in jedem Jahr und jedem Buch
erneut). Aufgabenpaket-Budgets fliessen
ein, sobald Aufgabenpakete einem Projekt gehören (heute hat ``task_package`` keine Projekt-Verknüpfung). Jede
Quelle genau einmal (``project_finance_math.combine_budgets``).

Buch, Geschäftsjahr und Buchwährung wie die Erfolgsrechnung. Nur Rappen-Ganzzahlen. Die Sicht aufs Projekt und
die Rechte prüft die Route; dieser Dienst rechnet nur (alle Abfragen zusätzlich je Mandant/Buch).
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session, aliased

from app.models import Event
from app.models.entities import (
    FinanceAccount,
    FinanceBook,
    FinanceTransaction,
    FiscalYear,
    LedgerAccount,
    LedgerEntry,
    LedgerLine,
    ProjectBudget,
)
from app.models.project_entities import Project
from app.services import project_budget_service, project_finance_math
from app.services.project_finance_math import BudgetSource

_logger = logging.getLogger(__name__)

LINE_LIST_LIMIT_MAX = 200


def effective_project_expr():
    return func.coalesce(LedgerLine.project_id, FinanceTransaction.project_id)


def effective_event_expr():
    return func.coalesce(LedgerLine.event_id, FinanceTransaction.event_id)


def _lines_base(book: FinanceBook, year: FiscalYear | None):
    """Hauptbuch-Zeilen des Buchs in der Buchwährung, mit Transaktion (einfache Buchung); mit ``year`` nur im
    Geschäftsjahr, ohne über alle Jahre (direktes Kostenziel, das für die ganze Projektdauer gilt)."""
    statement = (
        select()
        .select_from(LedgerLine)
        .join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .outerjoin(FinanceTransaction, FinanceTransaction.id == LedgerEntry.finance_transaction_id)
        .where(LedgerLine.book_id == book.id, LedgerLine.currency == book.currency)
    )
    if year is not None:
        statement = statement.where(LedgerEntry.entry_date >= year.start_date, LedgerEntry.entry_date <= year.end_date)
    return statement


def _result_accounts(accounts: list[LedgerAccount]) -> dict[int, LedgerAccount]:
    """Blätter der Erfolgsrechnung (Ertrag/Aufwand, keine Gruppe)."""
    return {a.id: a for a in accounts if not a.is_group and a.kind in project_finance_math.RESULT_KINDS}


def _events_of(project: Project):
    return select(Event.id).where(Event.tenant_id == project.tenant_id, Event.project_id == project.id)


def leaf_debit_credit(db: Session, book: FinanceBook, year: FiscalYear | None, project: Project, accounts: list[LedgerAccount]) -> dict[int, tuple[int, int]]:
    """Soll/Haben je Ertrags-/Aufwand-Blatt, wirksames Projekt = ``project`` (``year`` None = alle Jahre)."""
    leaves = _result_accounts(accounts)
    rows = db.execute(
        _lines_base(book, year)
        .add_columns(
            LedgerLine.ledger_account_id,
            func.coalesce(func.sum(LedgerLine.debit_rappen), 0),
            func.coalesce(func.sum(LedgerLine.credit_rappen), 0),
        )
        .where(effective_project_expr() == project.id, LedgerLine.tenant_id == project.tenant_id)
        .group_by(LedgerLine.ledger_account_id)
    ).all()
    return {int(aid): (int(d or 0), int(c or 0)) for aid, d, c in rows if aid in leaves}


@dataclass
class EventBudgetPart:
    event_id: int
    income_budget_rappen: int
    expense_budget_rappen: int
    over_count: int


@dataclass
class AccountRow:
    account: LedgerAccount
    budget_rappen: int | None
    actual_rappen: int


@dataclass
class ProjectFinances:
    project_id: int
    currency: str
    fiscal_year: FiscalYear | None
    event_budgets: list[EventBudgetPart] = field(default_factory=list)
    # Direktes Kostenziel am Projekt (project.budget_rappen): gilt für die ganze Projektdauer, darum NICHT in den
    # Jahresbudgets, sondern gegen den Aufwand aller Jahre dieses Buchs; nur in einem Buch in der Währung der
    # Organisation (sonst None)
    direct_budget_rappen: int | None = None
    direct_expense_actual_rappen: int = 0
    income_budget_rappen: int = 0
    expense_budget_rappen: int = 0
    income_actual_rappen: int = 0
    expense_actual_rappen: int = 0
    line_count: int = 0
    accounts: list[AccountRow] = field(default_factory=list)
    # Buchungen auf Termine dieses Projekts ohne Projekt (zählen NICHT zum Ist; Hinweis)
    unassigned_line_count: int = 0
    unassigned_result_rappen: int = 0
    # Zeilen, deren Termin zu einem anderen Projekt gehört (in beide Richtungen; Hinweis)
    conflicting_line_count: int = 0

    @property
    def result_actual_rappen(self) -> int:
        return self.income_actual_rappen - self.expense_actual_rappen

    @property
    def result_budget_rappen(self) -> int:
        return self.income_budget_rappen - self.expense_budget_rappen

    @property
    def expense_remaining_rappen(self) -> int:
        return project_finance_math.deviation_rappen(self.expense_budget_rappen, self.expense_actual_rappen)

    @property
    def direct_remaining_rappen(self) -> int | None:
        if self.direct_budget_rappen is None:
            return None
        return project_finance_math.deviation_rappen(self.direct_budget_rappen, self.direct_expense_actual_rappen)

    @property
    def income_deviation_rappen(self) -> int:
        """Ist − Budget beim Ertrag (positiv = mehr Ertrag als geplant)."""
        return self.income_actual_rappen - self.income_budget_rappen


def _budget_sources(db: Session, book: FinanceBook, year: FiscalYear, project: Project, accounts: list[LedgerAccount]) -> tuple[list[BudgetSource], list[EventBudgetPart], dict[int, int]]:
    """Termin-Budgets der Termine des Projekts (eine Quelle je Termin-Budget) und Budget je Konto: Summe der
    nicht subsumierten Zeilen über alle Termin-Budgets - so ergeben die Konto-Zeilen je Art genau die Summen."""
    budgets = db.scalars(
        select(ProjectBudget)
        .where(
            ProjectBudget.tenant_id == project.tenant_id, ProjectBudget.book_id == book.id,
            ProjectBudget.fiscal_year_id == year.id, ProjectBudget.event_id.in_(_events_of(project)),
        )
        .order_by(ProjectBudget.event_id)
    ).all()
    sources: list[BudgetSource] = []
    parts: list[EventBudgetPart] = []
    per_account: dict[int, int] = {}
    for budget in budgets:
        comp = project_budget_service.comparison(db, book, year, budget.event_id, accounts=accounts)
        sources.append(BudgetSource("event", budget.id, comp.income_budget_rappen, comp.expense_budget_rappen))
        parts.append(EventBudgetPart(budget.event_id, comp.income_budget_rappen, comp.expense_budget_rappen, comp.over_count))
        by_public = {a.public_id: a.id for a in accounts}
        for line in comp.lines:
            if line.subsumed:
                continue
            account_id = by_public[line.account_public_id]
            per_account[account_id] = per_account.get(account_id, 0) + line.budget_rappen
    return sources, parts, per_account


def _hints(db: Session, book: FinanceBook, year: FiscalYear, project: Project, leaves: dict[int, LedgerAccount]) -> tuple[int, int, int]:
    """(Zeilen ohne Projekt auf Terminen des Projekts, deren Ergebnis-Rappen, Zeilen mit Termin eines anderen
    Projekts) - nur Ertrags-/Aufwand-Blätter, wie das Ist."""
    leaf_ids = sorted(leaves)
    if not leaf_ids:
        return 0, 0, 0
    event_project = aliased(Event)
    base = _lines_base(book, year).where(LedgerLine.ledger_account_id.in_(leaf_ids), LedgerLine.tenant_id == project.tenant_id)
    unassigned = db.execute(
        base.add_columns(LedgerLine.ledger_account_id, LedgerLine.debit_rappen, LedgerLine.credit_rappen)
        .where(effective_project_expr().is_(None), effective_event_expr().in_(_events_of(project)))
    ).all()
    unassigned_rappen = sum(
        project_finance_math.signed_line(leaves[aid].kind, int(d), int(c)) for aid, d, c in unassigned
    )
    conflicting = db.scalar(
        base.add_columns(func.count())
        .join(event_project, event_project.id == effective_event_expr())
        .where(
            event_project.project_id.is_not(None),
            effective_project_expr().is_not(None),
            event_project.project_id != effective_project_expr(),
            or_(effective_project_expr() == project.id, event_project.project_id == project.id),
        )
    ) or 0
    return len(unassigned), int(unassigned_rappen), int(conflicting)


def finances(db: Session, book: FinanceBook, year: FiscalYear | None, project: Project) -> ProjectFinances:
    """Budget/Ist/Abweichung des Projekts im Buch und Geschäftsjahr. Ohne Geschäftsjahr: leer."""
    result = ProjectFinances(project_id=project.id, currency=book.currency, fiscal_year=year)
    if project.tenant_id != book.tenant_id:
        return result
    accounts = list(db.scalars(select(LedgerAccount).where(LedgerAccount.book_id == book.id)).all())
    kinds = {a.id: a.kind for a in accounts}
    parents = {a.id: a.parent_id for a in accounts}
    leaves = _result_accounts(accounts)
    from app.models.entities import Tenant

    tenant_currency = db.scalar(select(Tenant.finance_currency).where(Tenant.id == project.tenant_id))
    if project.budget_rappen is not None and book.currency == tenant_currency:
        result.direct_budget_rappen = int(project.budget_rappen)
        result.direct_expense_actual_rappen = project_finance_math.actual_totals(
            leaf_debit_credit(db, book, None, project, accounts), kinds)[1]
    if year is None:
        return result

    sources, parts, budget_per_account = _budget_sources(db, book, year, project, accounts)
    result.event_budgets = parts
    result.income_budget_rappen, result.expense_budget_rappen = project_finance_math.combine_budgets(sources)

    leaf_dc = leaf_debit_credit(db, book, year, project, accounts)
    result.income_actual_rappen, result.expense_actual_rappen = project_finance_math.actual_totals(leaf_dc, kinds)
    result.line_count = line_count(db, book, year, project, leaves)
    actual = project_finance_math.account_actuals(leaf_dc, parents, kinds)
    by_id = {a.id: a for a in accounts}
    shown = set(actual) | set(budget_per_account)
    ordered = sorted((by_id[aid] for aid in shown if aid in by_id and by_id[aid].kind in project_finance_math.RESULT_KINDS),
                     key=lambda a: (a.kind, a.sort_index or 0, a.number or "", a.id))
    result.accounts = [AccountRow(a, budget_per_account.get(a.id), int(actual.get(a.id, 0))) for a in ordered]
    result.unassigned_line_count, result.unassigned_result_rappen, result.conflicting_line_count = _hints(db, book, year, project, leaves)
    return result


def line_count(db: Session, book: FinanceBook, year: FiscalYear, project: Project, leaves: dict[int, LedgerAccount] | None = None) -> int:
    if leaves is None:
        leaves = _result_accounts(list(db.scalars(select(LedgerAccount).where(LedgerAccount.book_id == book.id)).all()))
    if not leaves:
        return 0
    return int(db.scalar(
        _lines_base(book, year).add_columns(func.count())
        .where(effective_project_expr() == project.id, LedgerLine.tenant_id == project.tenant_id,
               LedgerLine.ledger_account_id.in_(sorted(leaves)))
    ) or 0)


@dataclass
class ProjectLine:
    line: LedgerLine
    entry: LedgerEntry
    account: LedgerAccount
    transaction: FinanceTransaction | None
    event_id: int | None
    signed_rappen: int


def lines(db: Session, book: FinanceBook, year: FiscalYear, project: Project, *, offset: int, limit: int) -> tuple[list[ProjectLine], bool]:
    """Buchungsliste des Projekts: genau die Zeilen, die das Ist bilden (Ertrags-/Aufwand-Blätter, wirksames
    Projekt), neueste zuerst. Summe ``signed_rappen`` über alle Zeilen = Ertrag-Ist − Aufwand-Ist."""
    limit = max(1, min(limit, LINE_LIST_LIMIT_MAX))
    leaves = _result_accounts(list(db.scalars(select(LedgerAccount).where(LedgerAccount.book_id == book.id)).all()))
    if not leaves:
        return [], False
    rows = db.execute(
        _lines_base(book, year)
        .add_columns(LedgerLine, LedgerEntry, FinanceTransaction, effective_event_expr())
        .where(effective_project_expr() == project.id, LedgerLine.tenant_id == project.tenant_id,
               LedgerLine.ledger_account_id.in_(sorted(leaves)))
        .order_by(LedgerEntry.entry_date.desc(), LedgerEntry.id.desc(), LedgerLine.id.asc())
        .offset(offset).limit(limit + 1)
    ).all()
    items = [
        ProjectLine(line=line, entry=entry, account=leaves[line.ledger_account_id], transaction=tx, event_id=event_id,
                    signed_rappen=project_finance_math.signed_line(leaves[line.ledger_account_id].kind, int(line.debit_rappen), int(line.credit_rappen)))
        for line, entry, tx, event_id in rows
    ]
    return items[:limit], len(items) > limit


def project_reference_count(db: Session, project: Project) -> int:
    """Buchungen, Journalzeilen und Rechnungen am Projekt - für die Löschsperre (``project_service.references``),
    unabhängig von der Sicht der Person."""
    from app.models.entities import Invoice, InvoiceLine

    total = 0
    total += int(db.scalar(
        select(func.count()).select_from(FinanceTransaction)
        .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
        .where(FinanceAccount.tenant_id == project.tenant_id, FinanceTransaction.project_id == project.id)
    ) or 0)
    from app.models.supplier_invoice_entities import SupplierInvoiceLine

    # Zeilen von Lieferantenrechnungen (1.19 GP6, FK fk_supplier_invoice_line_project sperrt ebenso)
    for model in (LedgerLine, Invoice, InvoiceLine, SupplierInvoiceLine):
        total += int(db.scalar(
            select(func.count()).select_from(model).where(model.tenant_id == project.tenant_id, model.project_id == project.id)
        ) or 0)
    return total


# ── Tageslauf: Abweichungen melden, nie still korrigieren ─────────────────────


class ProjectCostCenterIntegrityError(RuntimeError):
    """Eine Invariante der Projekt-Kostenstelle ist verletzt (darf nie vorkommen). Der Job meldet sie als
    Fehlschlag (/admin/jobs, «Braucht Aufmerksamkeit»); korrigiert wird nichts."""


@dataclass
class TenantCheck:
    # Invarianten (Soll 0): Projekt an der Spiegelzeile einer einfachen Buchung, Projekt einer Journal-Geldbuchung
    # weicht von ihrer Journalzeile ab, Projekt einer Buchung aus einem anderen Mandanten
    line_on_simple_booking: int = 0
    journal_money_mismatch: int = 0
    foreign_project: int = 0
    # Hinweis (Datenlage der Organisation): Zeilen, deren Termin zu einem anderen Projekt gehört
    event_other_project: int = 0

    @property
    def integrity_failures(self) -> int:
        return self.line_on_simple_booking + self.journal_money_mismatch + self.foreign_project


def check_tenant(db: Session, tenant_id: int) -> TenantCheck:
    result = TenantCheck()
    result.line_on_simple_booking = int(db.scalar(
        select(func.count()).select_from(LedgerLine).join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .where(LedgerLine.tenant_id == tenant_id, LedgerLine.project_id.is_not(None), LedgerEntry.finance_transaction_id.is_not(None))
    ) or 0)
    # Journal-Geldbuchung: dieselbe Kostenstelle wie mindestens eine Zeile ihrer Buchung auf dem Geldkonto
    money_line = aliased(LedgerLine)
    money_account = aliased(LedgerAccount)
    matching = (
        select(money_line.id)
        .join(money_account, money_account.id == money_line.ledger_account_id)
        .where(
            money_line.entry_id == FinanceTransaction.journal_entry_id,
            money_account.finance_account_id == FinanceTransaction.account_id,
            money_line.project_id.is_not_distinct_from(FinanceTransaction.project_id),
        )
        .exists()
    )
    result.journal_money_mismatch = int(db.scalar(
        select(func.count()).select_from(FinanceTransaction)
        .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
        .where(FinanceAccount.tenant_id == tenant_id, FinanceTransaction.journal_entry_id.is_not(None), ~matching)
    ) or 0)
    # Unter tenant_scope ist ein fremdes Projekt unsichtbar (RLS): der FK garantiert, dass es existiert - fehlt es
    # im eigenen Mandanten, gehört es einem anderen.
    result.foreign_project = int(db.scalar(
        select(func.count()).select_from(FinanceTransaction)
        .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
        .outerjoin(Project, (Project.id == FinanceTransaction.project_id) & (Project.tenant_id == FinanceAccount.tenant_id))
        .where(FinanceAccount.tenant_id == tenant_id, FinanceTransaction.project_id.is_not(None), Project.id.is_(None))
    ) or 0)
    event_project = aliased(Event)
    result.event_other_project = int(db.scalar(
        select(func.count()).select_from(LedgerLine)
        .join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .outerjoin(FinanceTransaction, FinanceTransaction.id == LedgerEntry.finance_transaction_id)
        .join(event_project, event_project.id == effective_event_expr())
        .where(
            LedgerLine.tenant_id == tenant_id,
            and_(event_project.project_id.is_not(None), effective_project_expr().is_not(None)),
            event_project.project_id != effective_project_expr(),
        )
    ) or 0)
    return result


def run_consistency_job(db: Session) -> dict[str, int]:
    """Täglich je Mandant mit Projekt-Buchungen: Invarianten prüfen (Fund = Fehlschlag des Jobs, damit er
    unter «Braucht Aufmerksamkeit» erscheint) und Zeilen zählen, deren Termin zu einem anderen Projekt gehört
    (Hinweis im Log; die Organisation sieht sie live in der Projektrechnung). Ändert nie Daten."""
    from sqlalchemy import union

    from app.core.error_log import record_system_error
    from app.core.tenant_scope import tenant_scope

    stats = {"tenants": 0, "integrity_failures": 0, "event_other_project": 0, "failed": 0}
    tenant_ids = sorted(set(db.scalars(union(
        select(LedgerLine.tenant_id).where(LedgerLine.project_id.is_not(None)),
        select(FinanceAccount.tenant_id).join(FinanceTransaction, FinanceTransaction.account_id == FinanceAccount.id)
        .where(FinanceTransaction.project_id.is_not(None)),
    ))))
    db.rollback()
    affected = 0
    for tenant_id in tenant_ids:
        try:
            with tenant_scope(db, tenant_id):
                check = check_tenant(db, tenant_id)
                db.rollback()
        except Exception as exc:  # noqa: BLE001 - nächster Mandant; Fehler sichtbar im Fehlerprotokoll
            db.rollback()
            stats["failed"] += 1
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            continue
        stats["tenants"] += 1
        stats["integrity_failures"] += check.integrity_failures
        stats["event_other_project"] += check.event_other_project
        if check.integrity_failures:
            affected += 1
    # Verrechnung (1.19 P8): unabhängige Nachrechnung Zeilenbetrag = Menge × Satz der Leistungen, Status der Quellen
    from app.models.billing_entities import BillingItem
    from app.services import project_billing_service

    stats["billing_failures"] = 0
    billing_tenants = sorted(set(db.scalars(select(BillingItem.tenant_id).distinct())))
    db.rollback()
    for tenant_id in billing_tenants:
        try:
            with tenant_scope(db, tenant_id):
                problems = project_billing_service.check_tenant(db, tenant_id)
                db.rollback()
        except Exception as exc:  # noqa: BLE001 - nächster Mandant; Fehler sichtbar im Fehlerprotokoll
            db.rollback()
            stats["failed"] += 1
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            continue
        stats["billing_failures"] += problems
        if problems:
            affected += 1
    stats["integrity_failures"] += stats["billing_failures"]
    if stats["event_other_project"]:
        _logger.warning("Projekt-Kostenstelle: %s Zeilen mit Termin eines anderen Projekts", stats["event_other_project"])
    if stats["integrity_failures"] or stats["failed"]:
        raise ProjectCostCenterIntegrityError(
            f"Projekt-Kostenstelle: {stats['integrity_failures']} Abweichungen in {affected} Organisation(en), "
            f"{stats['failed']} Prüfung(en) fehlgeschlagen - nichts korrigiert"
        )
    return stats


def public_event_ids(db: Session, ids: set[int]) -> dict[int, uuid.UUID]:
    from app.services import public_id_service

    return public_id_service.resolve_public_ids(db, Event, list(ids)) if ids else {}

