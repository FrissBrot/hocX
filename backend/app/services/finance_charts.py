"""Finanz-Diagramme (FD, hocX 1.18): eine Datenquelle für alle drei Darstellungen (Statistikseite,
Protokoll-Block «Diagramm», Document-Studio-Baustein für PDF).

Grundsatz «eine Datenquelle, drei Darstellungen»: Statistikseite, Protokoll und PDF rechnen über
genau dieses Modul, damit die Zahlen nie auseinanderlaufen (gleiche Quelle wie F3-Berichte und die
FK-Kennzahlen). Gerechnet wird über ``accounting_reports``/``ledger_service`` (Soll/Haben je Konto in
Rappen) und direkt auf ``invoice`` - derselbe Rechenkern wie die Berichte.

Qualitätsregel Finanzen (Nutzer 15.12.2026, «absolut keine Fehler»):
- Geld ausschliesslich als Ganzzahl in Rappen; die Hochrechnung rundet an genau einer dokumentierten
  Stelle (``_project``) und ist ausdrücklich eine Schätzung, kein Buchwert.
- Mandanten-Isolation und Buch-Scoping in jedem Query (``tenant_id`` + ``book_id``); RLS bleibt
  ``tenant_isolation``, das Buch ist ein fachlicher Filter (FB/1730).
- **Keine Personendaten in den Datenpunkten.** Diagramme zeigen nur Aggregate: Gruppen-/Monats-/
  Kontosummen, nie Einzelpersonen, nie Rechnungsnummern, Referenzen oder IBAN. Harte Datenschutz-
  grenze - im Test bewiesen (``tests/test_finance_charts.py``).

Buch-fähig (FB/1730) wie die F3-Berichte: je Buch gefiltert; **konsolidiert** summiert nur über
``double``-Bücher gleicher Währung (einfache Summe, keine testierte Rechnung - wie
``accounting_reports.consolidated_*``). ``cashbook``-Bücher spiegeln ihre Buchungen ebenfalls ins
Hauptbuch, deshalb rechnet die Einzelbuch-Sicht für beide Methoden über den Ledger.

Kein neues Schema: FD ist rein lesend/rechnend (Muster F3, das bewusst ohne Migration auskam).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.models.entities import (
    FinanceAccount,
    FinanceBook,
    FiscalYear,
    Invoice,
    InvoicePayment,
    LedgerAccount,
    LedgerEntry,
    LedgerLine,
)
from app.services import accounting_reports, ledger_service

_INCOME = ("income",)
_EXPENSE = ("expense",)
_MONEY_KINDS = ("asset", "expense")  # Vorzeichen Soll - Haben; sonst Haben - Soll (signed_balance)


# ── Datenstrukturen (alle Beträge in Rappen, nur Aggregate) ──────────────────────


@dataclass(frozen=True)
class GroupPoint:
    """Eine Gruppe/Kategorie: Betrag laufendes Jahr vs. Vorjahr (Magnitude, Rappen)."""

    name: str
    number: str | None
    current_rappen: int
    prior_rappen: int

    @property
    def delta_rappen(self) -> int:
        return self.current_rappen - self.prior_rappen


@dataclass
class GroupYearChart:
    current_label: str | None
    prior_label: str | None
    income: list[GroupPoint] = field(default_factory=list)
    expense: list[GroupPoint] = field(default_factory=list)


@dataclass(frozen=True)
class MonthTrendPoint:
    month: str  # "YYYY-MM"
    current_net_rappen: int
    prior_net_rappen: int | None


@dataclass(frozen=True)
class Projection:
    fiscal_year_label: str | None
    income_to_date_rappen: int
    expense_to_date_rappen: int
    income_projected_rappen: int
    expense_projected_rappen: int
    elapsed_days: int
    total_days: int

    @property
    def result_to_date_rappen(self) -> int:
        return self.income_to_date_rappen - self.expense_to_date_rappen

    @property
    def result_projected_rappen(self) -> int:
        return self.income_projected_rappen - self.expense_projected_rappen


@dataclass(frozen=True)
class OpenItemsPoint:
    month: str  # Fälligkeits-Monat "YYYY-MM"
    overdue_rappen: int  # fällig vor dem Stichtag
    open_rappen: int  # noch nicht fällig


@dataclass(frozen=True)
class AccountBalancePoint:
    account_name: str
    book_name: str | None  # nur in der konsolidierten Sicht gesetzt
    balance_rappen: int


@dataclass(frozen=True)
class BookRef:
    public_id: uuid.UUID
    name: str
    method: str
    is_default: bool


@dataclass
class FinanceChartData:
    currency: str
    consolidated: bool
    book_id: uuid.UUID | None
    book_name: str | None
    books: list[BookRef]
    group_year: GroupYearChart
    month_trend: list[MonthTrendPoint]
    projection: Projection | None
    open_items: list[OpenItemsPoint]
    account_balances: list[AccountBalancePoint]


# ── Jahr-Auflösung ───────────────────────────────────────────────────────────────


def _year_containing(db: Session, book_id: int, on: date) -> FiscalYear | None:
    return db.scalar(
        select(FiscalYear)
        .where(FiscalYear.book_id == book_id, FiscalYear.start_date <= on, FiscalYear.end_date >= on)
        .order_by(FiscalYear.start_date.desc())
        .limit(1)
    ) or db.scalar(
        select(FiscalYear).where(FiscalYear.book_id == book_id).order_by(FiscalYear.start_date.desc()).limit(1)
    )


def _prior_year(db: Session, book_id: int, year: FiscalYear) -> FiscalYear | None:
    return db.scalar(
        select(FiscalYear)
        .where(FiscalYear.book_id == book_id, FiscalYear.start_date < year.start_date)
        .order_by(FiscalYear.start_date.desc())
        .limit(1)
    )


# ── Gruppen-Jahresvergleich ──────────────────────────────────────────────────────


def _section_group_amounts(rows: list[ledger_service.BalanceRow], kinds: tuple[str, ...], currency: str) -> list[tuple[int, str, str | None, int]]:
    """Haupt-Gruppen/Kategorien einer Kontoart-Familie mit signiertem Betrag (Rappen).

    Gezeigt wird eine Ebene unter der Sektionswurzel («Ertrag»/«Aufwand»): die direkten Kinder der
    Wurzel-Gruppen (Gruppe mit Gruppen-Summe, Blatt mit Blatt-Saldo). Ohne Gruppen (flache
    Kategorienliste) sind es die Konten der obersten Ebene selbst. So summieren die Balken zum
    ER-Total, ohne eine Gruppe doppelt zu zählen. Reihenfolge wie der Kontenplan.
    Rückgabe je Eintrag: ``(account_id, name, number, amount_rappen)``."""
    accounts: dict[int, LedgerAccount] = {}
    for row in rows:
        accounts.setdefault(row.account.id, row.account)
    group_totals = accounting_reports._group_totals(rows, kinds, currency)
    leaf_totals = accounting_reports._leaf_amounts(rows, kinds, currency)

    def parent_in_family(account: LedgerAccount) -> LedgerAccount | None:
        parent = accounts.get(account.parent_id) if account.parent_id is not None else None
        return parent if (parent is not None and parent.kind in kinds) else None

    # Sektionswurzeln: Konten/Gruppen der Familie ohne Elternteil derselben Familie.
    roots = {acc.id for acc in accounts.values() if acc.kind in kinds and parent_in_family(acc) is None}

    # Anzeigename je Konto aus den Zeilen (Geldkonto trägt keinen eigenen Kontonamen).
    finance_names = {row.account.id: row.finance_account_name for row in rows if row.finance_account_name}
    has_root_children = {root_id for root_id in roots if any(parent_in_family(a) is not None and parent_in_family(a).id == root_id for a in accounts.values())}

    out: list[tuple[int, str, str | None, int]] = []
    seen: set[int] = set()
    # Gruppen haben keine eigenen Zeilen (currency == ""); ihr Betrag kommt aus den bereits
    # währungsgefilterten ``group_totals``/``leaf_totals``. Deshalb iterieren wir je Konto genau einmal
    # in Kontenplan-Reihenfolge (rows sind nach kind/sort_index/number sortiert), ohne Währungs-Gate.
    for row in rows:
        account = row.account
        if account.id in seen or account.kind not in kinds:
            continue
        seen.add(account.id)
        parent = parent_in_family(account)
        is_direct_child = parent is not None and parent.id in roots
        is_childless_root = account.id in roots and account.id not in has_root_children
        if not (is_direct_child or is_childless_root):
            continue
        amount = group_totals.get(account.id, 0) if account.is_group else leaf_totals.get(account.id, 0)
        name = account.name or finance_names.get(account.id) or (account.template_key or "?")
        out.append((account.id, name, account.number, amount))
    return out


def _same_period(current: FiscalYear, prior: FiscalYear | None, today: date) -> tuple[date, tuple[date, date] | None]:
    """Vergleichszeitraum: laufendes Jahr bis zum Bezugsdatum (Stand-zum-Stichtag, eingefroren beim
    Abschluss), Vorjahr derselbe Abschnitt (gleiche verstrichene Tage) - faire «gleicher Zeitraum im
    Vorjahr»-Sicht, die nur vom Bezugsdatum abhängt. Ist das Jahr vorbei (Stichtag ≥ Jahresende), ist
    es das volle Jahr gegen das volle Vorjahr."""
    cur_end = min(current.end_date, today)
    if prior is None:
        return cur_end, None
    elapsed = (cur_end - current.start_date).days
    prior_end = min(prior.start_date + timedelta(days=elapsed), prior.end_date)
    return cur_end, (prior.start_date, prior_end)


def _group_year(db: Session, book: FinanceBook, *, current: FiscalYear | None, prior: FiscalYear | None, currency: str, today: date) -> GroupYearChart:
    chart = GroupYearChart(
        current_label=current.label if current else None,
        prior_label=prior.label if prior else None,
    )
    if current is None:
        return chart
    cur_end, prior_period = _same_period(current, prior, today)
    cur_rows = ledger_service.balances(db, book.id, start=current.start_date, end=cur_end)
    prior_rows = ledger_service.balances(db, book.id, start=prior_period[0], end=prior_period[1]) if prior_period else []
    for kinds, target in ((_INCOME, chart.income), (_EXPENSE, chart.expense)):
        cur = _section_group_amounts(cur_rows, kinds, currency)
        prior_amounts = {acc_id: amount for acc_id, _n, _num, amount in _section_group_amounts(prior_rows, kinds, currency)}
        cur_ids = {acc_id for acc_id, *_ in cur}
        for acc_id, name, number, amount in cur:
            if amount == 0 and prior_amounts.get(acc_id, 0) == 0:
                continue
            target.append(GroupPoint(name=name, number=number, current_rappen=amount, prior_rappen=prior_amounts.get(acc_id, 0)))
        # Gruppen, die es nur im Vorjahr gab (dieses Jahr keine Buchung)
        for acc_id, name, number, amount in _section_group_amounts(prior_rows, kinds, currency):
            if acc_id not in cur_ids and amount != 0:
                target.append(GroupPoint(name=name, number=number, current_rappen=0, prior_rappen=amount))
    return chart


# ── Monatsverlauf (laufendes vs. Vorjahr) ────────────────────────────────────────


def _net_by_month(db: Session, book_id: int, *, start: date, end: date, currency: str) -> dict[str, int]:
    """Nettoergebnis (Ertrag − Aufwand, Rappen) je Monat ``YYYY-MM`` im Zeitraum. Ertrag = Haben − Soll
    der Ertragskonten, Aufwand = Soll − Haben der Aufwandkonten (wie ``accounting_math.signed_balance``)."""
    month = func.to_char(LedgerEntry.entry_date, "YYYY-MM")  # sql-ok: festes Formatliteral
    income = func.coalesce(
        func.sum(LedgerLine.credit_rappen - LedgerLine.debit_rappen).filter(LedgerAccount.kind == "income"), 0
    )
    expense = func.coalesce(
        func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen).filter(LedgerAccount.kind == "expense"), 0
    )
    rows = db.execute(
        select(month, income, expense)
        .select_from(LedgerLine)
        .join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(
            LedgerLine.book_id == book_id,
            LedgerLine.currency == currency,
            LedgerAccount.kind.in_(("income", "expense")),
            LedgerAccount.is_group.is_(False),
            LedgerEntry.entry_date >= start,
            LedgerEntry.entry_date <= end,
        )
        .group_by(month)
    ).all()
    return {str(m): int(inc) - int(exp) for m, inc, exp in rows}


def _month_trend(db: Session, book: FinanceBook, *, current: FiscalYear | None, prior: FiscalYear | None, currency: str, today: date) -> list[MonthTrendPoint]:
    if current is None:
        return []
    # Laufendes Jahr nur bis zum Bezugsdatum (eingefroren beim Abschluss); künftige Monate = 0.
    cur = _net_by_month(db, book.id, start=current.start_date, end=min(current.end_date, today), currency=currency)
    prior_net = _net_by_month(db, book.id, start=prior.start_date, end=prior.end_date, currency=currency) if prior else {}
    # Vorjahr ordinal (Position im Geschäftsjahr) zuordnen, damit nicht-kalendarische Jahre passen.
    prior_ordered = [prior_net[m] for m in sorted(prior_net)] if prior_net else []
    months = _fiscal_months(current.start_date, current.end_date)
    points: list[MonthTrendPoint] = []
    for index, month in enumerate(months):
        prior_value = prior_ordered[index] if index < len(prior_ordered) else None
        points.append(MonthTrendPoint(month=month, current_net_rappen=cur.get(month, 0), prior_net_rappen=prior_value))
    return points


def _fiscal_months(start: date, end: date) -> list[str]:
    months: list[str] = []
    y, m = start.year, start.month
    while (y, m) <= (end.year, end.month):
        months.append(f"{y:04d}-{m:02d}")
        m += 1
        if m > 12:
            m, y = 1, y + 1
        if len(months) >= 24:  # Schutz gegen entartete Geschäftsjahre
            break
    return months


# ── Hochrechnung ─────────────────────────────────────────────────────────────────


def _project(to_date_rappen: int, elapsed_days: int, total_days: int) -> int:
    """Hochrechnung aufs Jahresende «bei gleichem Tempo»: ``to_date / elapsed_fraction``, auf den Rappen
    gerundet (einzige Rundungsstelle). Schätzung, kein Buchwert. Vor dem ersten Tag = Stand selbst."""
    if elapsed_days <= 0 or total_days <= 0 or elapsed_days >= total_days:
        return to_date_rappen
    return round(to_date_rappen * total_days / elapsed_days)


def _projection(db: Session, book: FinanceBook, *, current: FiscalYear | None, as_of: date, currency: str) -> Projection | None:
    if current is None:
        return None
    end = min(as_of, current.end_date)
    rows = ledger_service.balances(db, book.id, start=current.start_date, end=end)
    income = sum(accounting_reports._leaf_amounts(rows, _INCOME, currency).values())
    expense = sum(accounting_reports._leaf_amounts(rows, _EXPENSE, currency).values())
    elapsed = (end - current.start_date).days + 1
    total = (current.end_date - current.start_date).days + 1
    return Projection(
        fiscal_year_label=current.label,
        income_to_date_rappen=income,
        expense_to_date_rappen=expense,
        income_projected_rappen=_project(income, elapsed, total),
        expense_projected_rappen=_project(expense, elapsed, total),
        elapsed_days=max(0, elapsed),
        total_days=max(0, total),
    )


# ── Offene/überfällige Posten im Zeitverlauf (Fälligkeits-Monat) ─────────────────


def _open_items(db: Session, tenant_id: int, book_ids: list[int], *, as_of: date, currency: str) -> list[OpenItemsPoint]:
    """Ausstehender Betrag (Rappen) offener Rechnungen je Fälligkeits-Monat, getrennt in überfällig
    (``due_date < as_of``) und noch offen (``due_date >= as_of``).

    **Eingefroren zum Stichtag (as_of):** gezählt werden nur Rechnungen, die bis ``as_of`` ausgestellt
    sind (``issue_date <= as_of``), und der ausstehende Betrag ist ``total − bis as_of eingegangene
    Zahlungen`` (``invoice_payment.paid_on <= as_of``), nicht das veränderliche ``paid_rappen``/der
    aktuelle Status. So ändert eine spätere Ausstellung oder Zahlung den eingefrorenen Stand nicht
    (Freeze = Snapshot). Entwürfe und stornierte Rechnungen zählen nie. Keine Personendaten, keine
    Nummern - nur Monat und Summen."""
    if not book_ids:
        return []
    paid_as_of = (
        select(
            InvoicePayment.invoice_id.label("invoice_id"),
            func.coalesce(func.sum(InvoicePayment.amount_rappen), 0).label("paid"),
        )
        .where(InvoicePayment.tenant_id == tenant_id, InvoicePayment.paid_on <= as_of)
        .group_by(InvoicePayment.invoice_id)
        .subquery()
    )
    outstanding = (Invoice.total_rappen - func.coalesce(paid_as_of.c.paid, 0)).label("outstanding")
    inner = (
        select(Invoice.due_date.label("due"), outstanding)
        .select_from(Invoice)
        .outerjoin(paid_as_of, paid_as_of.c.invoice_id == Invoice.id)
        .where(
            Invoice.tenant_id == tenant_id,
            Invoice.book_id.in_(book_ids),
            Invoice.currency == currency,
            Invoice.status.notin_(("draft", "cancelled")),
            Invoice.issue_date.is_not(None),
            Invoice.issue_date <= as_of,
            Invoice.due_date.is_not(None),
        )
        .subquery()
    )
    month = func.to_char(inner.c.due, "YYYY-MM")  # sql-ok: festes Formatliteral
    rows = db.execute(
        select(
            month,
            func.coalesce(func.sum(case((inner.c.due < as_of, inner.c.outstanding), else_=0)), 0),
            func.coalesce(func.sum(case((inner.c.due >= as_of, inner.c.outstanding), else_=0)), 0),
        )
        .where(inner.c.outstanding > 0)
        .group_by(month)
        .order_by(month)
    ).all()
    return [OpenItemsPoint(month=str(m), overdue_rappen=int(ov), open_rappen=int(op)) for m, ov, op in rows if (int(ov) or int(op))]


# ── Saldo je Geldkonto ───────────────────────────────────────────────────────────


def _account_balances(db: Session, tenant_id: int, books: list[FinanceBook], *, as_of: date, currency: str, with_book_name: bool) -> list[AccountBalancePoint]:
    """Signierter Saldo (Rappen) je Geldkonto (Kasse/Bank) bis zum Stichtag. Nur Kontoname, nie IBAN,
    nie Personendaten. Vorzeichen nach Kontoart wie ``signed_balance``."""
    if not books:
        return []
    book_by_id = {b.id: b for b in books}
    # Vorzeichen nach Kontoart wie signed_balance: Aktiven/Aufwand Soll − Haben, sonst Haben − Soll.
    signed = case(
        (LedgerAccount.kind.in_(_MONEY_KINDS), LedgerLine.debit_rappen - LedgerLine.credit_rappen),
        else_=LedgerLine.credit_rappen - LedgerLine.debit_rappen,
    )
    rows = db.execute(
        select(
            LedgerLine.book_id,
            FinanceAccount.name,
            func.coalesce(func.sum(signed), 0),
        )
        .select_from(LedgerAccount)
        .join(FinanceAccount, FinanceAccount.id == LedgerAccount.finance_account_id)
        .join(LedgerLine, LedgerLine.ledger_account_id == LedgerAccount.id)
        .join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .where(
            LedgerAccount.tenant_id == tenant_id,
            LedgerAccount.book_id.in_(list(book_by_id)),
            LedgerAccount.finance_account_id.is_not(None),
            LedgerLine.currency == currency,
            LedgerEntry.entry_date <= as_of,
        )
        .group_by(LedgerLine.book_id, FinanceAccount.id, FinanceAccount.name, LedgerAccount.sort_index)
        .order_by(LedgerLine.book_id, LedgerAccount.sort_index, FinanceAccount.name)
    ).all()
    out: list[AccountBalancePoint] = []
    for book_id, name, balance in rows:
        book = book_by_id.get(int(book_id))
        out.append(
            AccountBalancePoint(
                account_name=name,
                book_name=book.name if (with_book_name and book is not None) else None,
                balance_rappen=int(balance or 0),
            )
        )
    return out


# ── Öffentliche Berechnung ──────────────────────────────────────────────────────


def _books_of_currency(db: Session, tenant_id: int, currency: str, *, method: str | None = None) -> list[FinanceBook]:
    stmt = select(FinanceBook).where(
        FinanceBook.tenant_id == tenant_id,
        FinanceBook.currency == currency,
        FinanceBook.is_archived.is_(False),
    )
    if method is not None:
        stmt = stmt.where(FinanceBook.method == method)
    return list(db.scalars(stmt.order_by(FinanceBook.sort_index, FinanceBook.id)))


def _merge_group_year(parts: list[GroupYearChart]) -> GroupYearChart:
    """Konsolidierung: gleichnamige Gruppen (Name+Nummer) über die Bücher summieren."""
    base = GroupYearChart(
        current_label=next((p.current_label for p in parts if p.current_label), None),
        prior_label=next((p.prior_label for p in parts if p.prior_label), None),
    )
    for attr in ("income", "expense"):
        merged: dict[tuple[str, str | None], list[int]] = {}
        order: list[tuple[str, str | None]] = []
        for part in parts:
            for point in getattr(part, attr):
                key = (point.name, point.number)
                if key not in merged:
                    merged[key] = [0, 0]
                    order.append(key)
                merged[key][0] += point.current_rappen
                merged[key][1] += point.prior_rappen
        getattr(base, attr).extend(
            GroupPoint(name=name, number=number, current_rappen=cur, prior_rappen=pri)
            for (name, number), (cur, pri) in ((key, merged[key]) for key in order)
        )
    return base


def _merge_month_trend(parts: list[list[MonthTrendPoint]]) -> list[MonthTrendPoint]:
    cur: dict[str, int] = {}
    prior: dict[str, int | None] = {}
    order: list[str] = []
    for part in parts:
        for point in part:
            if point.month not in cur:
                cur[point.month] = 0
                prior[point.month] = None
                order.append(point.month)
            cur[point.month] += point.current_net_rappen
            if point.prior_net_rappen is not None:
                prior[point.month] = (prior[point.month] or 0) + point.prior_net_rappen
    order.sort()
    return [MonthTrendPoint(month=m, current_net_rappen=cur[m], prior_net_rappen=prior[m]) for m in order]


def _merge_projection(parts: list[Projection]) -> Projection | None:
    parts = [p for p in parts if p is not None]
    if not parts:
        return None
    return Projection(
        fiscal_year_label=None,
        income_to_date_rappen=sum(p.income_to_date_rappen for p in parts),
        expense_to_date_rappen=sum(p.expense_to_date_rappen for p in parts),
        income_projected_rappen=sum(p.income_projected_rappen for p in parts),
        expense_projected_rappen=sum(p.expense_projected_rappen for p in parts),
        elapsed_days=max((p.elapsed_days for p in parts), default=0),
        total_days=max((p.total_days for p in parts), default=0),
    )


def compute(
    db: Session,
    tenant_id: int,
    *,
    books: list[FinanceBook],
    consolidated: bool,
    all_books: list[FinanceBook],
    currency: str,
    today: date,
) -> FinanceChartData:
    """Alle fünf Datensätze für ``books`` (ein Buch oder - konsolidiert - alle ``double``-Bücher einer
    Währung). ``today`` ist der Bezugspunkt (im PDF/Protokoll beim Abschluss eingefroren)."""
    group_parts: list[GroupYearChart] = []
    trend_parts: list[list[MonthTrendPoint]] = []
    projection_parts: list[Projection | None] = []
    for book in books:
        current = _year_containing(db, book.id, today)
        prior = _prior_year(db, book.id, current) if current else None
        group_parts.append(_group_year(db, book, current=current, prior=prior, currency=currency, today=today))
        trend_parts.append(_month_trend(db, book, current=current, prior=prior, currency=currency, today=today))
        projection_parts.append(_projection(db, book, current=current, as_of=today, currency=currency))

    with_book_name = consolidated and len(books) > 1
    book_ids = [b.id for b in books]
    single = None if consolidated else (books[0] if books else None)

    if consolidated:
        group_year = _merge_group_year(group_parts)
        month_trend = _merge_month_trend(trend_parts)
        projection = _merge_projection([p for p in projection_parts if p is not None])
    else:
        group_year = group_parts[0] if group_parts else GroupYearChart(None, None)
        month_trend = trend_parts[0] if trend_parts else []
        projection = projection_parts[0] if projection_parts else None

    return FinanceChartData(
        currency=currency,
        consolidated=consolidated,
        book_id=None if consolidated else (single.public_id if single else None),
        book_name=None if consolidated else (single.name if single else None),
        books=[BookRef(public_id=b.public_id, name=b.name, method=b.method, is_default=b.is_default) for b in all_books],
        group_year=group_year,
        month_trend=month_trend,
        projection=projection,
        open_items=_open_items(db, tenant_id, book_ids, as_of=today, currency=currency),
        account_balances=_account_balances(db, tenant_id, books, as_of=today, currency=currency, with_book_name=with_book_name),
    )
