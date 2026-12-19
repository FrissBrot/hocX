"""Berichte der doppelten Buchhaltung (F3, hocX 1.18): Bilanz, Erfolgsrechnung, Auswertung je
Gruppe/Termin, Konsolidierung über mehrere Bücher und Liquidität gesamt.

Rechenkern über ``ledger_service.balances`` (Soll/Haben je Konto und Währung in Rappen) und
``accounting_math`` (Vorzeichen, Gruppen-Summen). Qualitätsregel Finanzen: Geld nur als Ganzzahl in
Rappen, keine Rundung in diesem Modul. Jeder Bericht ist im Test unabhängig nachgerechnet
(``tests/test_accounting_reports.py``), dazu ein Golden-File je Methode.

Buch-fähig (FB/1730): alle Berichte sind auf ein Buch (``book_id``) gefiltert. Die Konsolidierung
rechnet **nur über ``double``-Bücher** gleicher Währung (gleicher Stichtag/Zeitraum); ``cashbook``-
Bücher werden nicht gemischt, sondern als Einnahmen-/Ausgaben-Summe daneben gezeigt. Die Liquidität
gesamt summiert die Salden der Geldkonten über **alle** Bücher einer Währung.

Innentransfer-Elimination (Paket 5, 1910): Eine buchübergreifende Umbuchung ist zwei verknüpfte
Buchungen (``transfer_group``), je eine pro Buch über das System-Umbuchungskonto («transfer»,
``clearing``). In der Konsolidierung über ``double``-Bücher gleicher Währung heben sich die über
``transfer_group`` verbundenen Gegenpositionen eines **vollständig im Konsolidierungskreis liegenden**
Transfers exakt auf: die Geldkonto-Beine (Aktiven) summieren sich zu 0 (Geld bleibt im Kreis, nur ein
anderes Buch) und die Umbuchungskonto-Beine (clearing, auf der Passivseite) summieren sich zu 0. In die
Erfolgsrechnung fliesst ein Innentransfer nie ein, weil beide Beine auf ``clearing`` (nicht
Ertrag/Aufwand) buchen. So schlägt sich ein Innentransfer in der konsolidierten Bilanz/ER nicht doppelt
nieder (unabhängig nachgerechnet, ``tests/test_accounting_reports.py``). Liegt nur ein Bein im Kreis
(Transfer von/zu einem ``cashbook`` oder einem Buch anderer Währung), bleibt das Bein stehen (sonst
hinge das Buch schief) - dokumentiert, die Gesamtsicht ist ohnehin «konsolidiert, keine testierte
Rechnung». Zur Transparenz nennt die Konsolidierung das eliminierte Brutto-Volumen
(``internal_transfer_rappen``).

Kein neues Schema in F3 selbst (rein lesend/rechnend); die Referenzspalte ``finance_transaction.transfer_group``
kommt aus Migration 1910 (Paket 5). Das Import-Protokoll (Kontenrahmen-Import) läuft über den
bestehenden ``audit_log`` (``finance.chart_imported``).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from sqlalchemy import and_, func, select
from sqlalchemy.orm import Session

from app.models.entities import (
    FinanceAccount,
    FinanceBook,
    FinanceTransaction,
    FiscalYear,
    LedgerAccount,
    LedgerEntry,
    LedgerLine,
)
from app.services import accounting_math, ledger_service

# Kontoart-Familien der Bilanz
ASSET_KINDS = ("asset",)
LIABILITY_KINDS = ("liability", "equity")  # Eigenkapital steht auf der Passivseite
RESULT_KINDS = ("income", "expense")
CLEARING_KINDS = ("clearing",)


# ── Namen abgeschlossener Jahre (Schnappschuss) ────────────────────────────────


def _display_name(account: LedgerAccount, snapshot_name: str | None, finance_account_name: str | None) -> str:
    """Anzeigename: eingefrorener Name (abgeschlossenes Jahr), sonst Kontoname, sonst der Name des
    Geldkontos (Kasse/Bank tragen keinen eigenen Namen), sonst der Vorlagen-Schlüssel."""
    if snapshot_name:
        return snapshot_name
    return account.name or finance_account_name or (account.template_key or "?")


def _snapshot_names(snapshot: list | None) -> dict[int, tuple[str | None, str | None]]:
    """``account_id → (Nummer, Name)`` aus dem eingefrorenen ``account_snapshot`` eines
    abgeschlossenen Jahres (0880/1730). Leer, wenn das Jahr offen ist."""
    if not snapshot:
        return {}
    names: dict[int, tuple[str | None, str | None]] = {}
    for item in snapshot:
        try:
            account_id = int(item["account_id"])
        except (KeyError, TypeError, ValueError):
            continue
        names[account_id] = (item.get("number"), item.get("name"))
    return names


# ── Berichts-Strukturen ────────────────────────────────────────────────────────


@dataclass
class ReportRow:
    """Eine Zeile eines Berichts (Konto, Gruppe oder virtuelle Zeile wie «Jahresergebnis»)."""

    account_id: int | None
    public_id: uuid.UUID | None
    number: str | None
    name: str
    kind: str
    is_group: bool
    parent_id: int | None
    amount_rappen: int
    prior_rappen: int | None = None
    is_virtual: bool = False
    is_archived: bool = False


@dataclass
class ReportSection:
    rows: list[ReportRow]
    total_rappen: int
    prior_total_rappen: int | None = None


@dataclass
class BalanceSheet:
    book_id: int
    book_name: str
    currency: str
    as_of: date
    fiscal_year_label: str | None
    is_closed: bool
    assets: ReportSection
    liabilities: ReportSection  # Passiven inkl. Eigenkapital und Ergebnis
    assets_total_rappen: int
    liabilities_total_rappen: int
    result_current_rappen: int
    carryforward_rappen: int
    clearing_rappen: int
    difference_rappen: int

    @property
    def balanced(self) -> bool:
        return self.difference_rappen == 0


@dataclass
class IncomeStatement:
    book_id: int
    book_name: str
    currency: str
    fiscal_year_label: str | None
    prior_label: str | None
    is_closed: bool
    income: ReportSection
    expense: ReportSection
    result_rappen: int
    prior_result_rappen: int | None


@dataclass
class GroupReport:
    book_id: int
    book_name: str
    currency: str
    fiscal_year_label: str | None
    group: ReportRow
    rows: list[ReportRow]
    total_rappen: int
    event_id: uuid.UUID | None = None


# ── Hilfen: Salden je Konto/Währung ────────────────────────────────────────────


def _leaf_amounts(
    rows: list[ledger_service.BalanceRow], kinds: tuple[str, ...], currency: str
) -> dict[int, int]:
    """Signierter Saldo (Rappen) je Konto der gewählten Arten in der Zielwährung (nur Konten mit
    Zeilen, keine Gruppen). Vorzeichen aus ``accounting_math`` (einzige Stelle)."""
    out: dict[int, int] = {}
    for row in rows:
        account = row.account
        if account.is_group or account.kind not in kinds or (row.currency or "") != currency:
            continue
        signed = accounting_math.signed_balance(account.kind, row.debit_rappen, row.credit_rappen)
        out[account.id] = out.get(account.id, 0) + signed
    return out


def _parents(rows: list[ledger_service.BalanceRow]) -> dict[int, int | None]:
    return {row.account.id: row.account.parent_id for row in rows}


def _accounts(rows: list[ledger_service.BalanceRow]) -> dict[int, LedgerAccount]:
    return {row.account.id: row.account for row in rows}


def _group_totals(rows: list[ledger_service.BalanceRow], kinds: tuple[str, ...], currency: str) -> dict[int, int]:
    """Gruppensumme (signiert, Rappen) je Gruppe = Summe der Konten darunter (alle Ebenen).

    ``roll_up`` erwartet Soll/Haben je Währung; wir füllen es aus den rohen Zeilen (nicht signiert) und
    signieren die Gruppensumme nach der Art der Gruppe."""
    debit_credit: dict[int, dict[str, tuple[int, int]]] = {}
    for row in rows:
        account = row.account
        if account.is_group or account.kind not in kinds or (row.currency or "") != currency:
            continue
        by_cur = debit_credit.setdefault(account.id, {})
        d, c = by_cur.get(currency, (0, 0))
        by_cur[currency] = (d + row.debit_rappen, c + row.credit_rappen)
    totals = accounting_math.roll_up(_parents(rows), debit_credit)
    result: dict[int, int] = {}
    accounts = _accounts(rows)
    for group_id, by_cur in totals.items():
        group = accounts.get(group_id)
        if group is None:
            continue
        d, c = by_cur.get(currency, (0, 0))
        result[group_id] = accounting_math.signed_balance(group.kind, d, c)
    return result


def _ordered_rows(
    rows: list[ledger_service.BalanceRow],
    kinds: tuple[str, ...],
    currency: str,
    *,
    names: dict[int, tuple[str | None, str | None]],
    prior_leaf: dict[int, int] | None = None,
) -> tuple[list[ReportRow], int, int | None]:
    """Berichtszeilen (Gruppen + Konten) in Kontenplan-Reihenfolge, Gruppen mit Summe. Konten/Gruppen
    ohne Betrag (und ohne Vorjahr) fallen weg. Rückgabe: Zeilen, Sektionssumme, Vorjahressumme."""
    leaf = _leaf_amounts(rows, kinds, currency)
    groups = _group_totals(rows, kinds, currency)
    seen: set[int] = set()
    out: list[ReportRow] = []
    for row in rows:
        account = row.account
        if account.id in seen or account.kind not in kinds:
            continue
        seen.add(account.id)
        if account.is_group:
            amount = groups.get(account.id, 0)
            prior = None  # Gruppen-Vorjahr brauchen wir in der Erfolgsrechnung nicht separat
            if amount == 0:
                continue
        else:
            amount = leaf.get(account.id, 0)
            prior = prior_leaf.get(account.id) if prior_leaf is not None else None
            if amount == 0 and not prior:
                continue
        number, name = names.get(account.id, (account.number, account.name))
        out.append(
            ReportRow(
                account_id=account.id,
                public_id=account.public_id,
                number=number if number is not None else account.number,
                name=_display_name(account, name, row.finance_account_name),
                kind=account.kind,
                is_group=account.is_group,
                parent_id=account.parent_id,
                amount_rappen=amount,
                prior_rappen=prior,
                is_archived=account.is_archived,
            )
        )
    total = sum(leaf.values())
    prior_total = sum(prior_leaf.values()) if prior_leaf is not None else None
    return out, total, prior_total


# ── Bilanz ──────────────────────────────────────────────────────────────────────


def _fiscal_year_at(db: Session, book_id: int, on: date) -> FiscalYear | None:
    return db.scalar(
        select(FiscalYear)
        .where(FiscalYear.book_id == book_id, FiscalYear.start_date <= on, FiscalYear.end_date >= on)
        .order_by(FiscalYear.start_date.desc())
        .limit(1)
    )


def balance_sheet(db: Session, book: FinanceBook, *, as_of: date, currency: str | None = None) -> BalanceSheet:
    """Bilanz zum Stichtag: kumulative Salden aller Bestandskonten bis ``as_of``, Gruppen-Summen.
    Ergebnis des laufenden Jahres (Ertrag − Aufwand bis Stichtag) und der Gewinn-/Verlustvortrag der
    Vorjahre stehen virtuell im Eigenkapital. Es gilt Aktiven = Passiven (inkl. Ergebnis), weil Soll =
    Haben je Buchung erzwungen ist; ``difference_rappen`` ist der Beleg (muss 0 sein)."""
    cur = currency or book.currency
    year = _fiscal_year_at(db, book.id, as_of)
    names = _snapshot_names(year.account_snapshot) if year and year.status == "closed" else {}

    cum = ledger_service.balances(db, book.id, start=None, end=as_of)
    asset_rows, assets_total, _ = _ordered_rows(cum, ASSET_KINDS, cur, names=names)
    liability_rows, liabilities_real, _ = _ordered_rows(cum, LIABILITY_KINDS, cur, names=names)
    clearing = sum(_leaf_amounts(cum, CLEARING_KINDS, cur).values())

    income_to = sum(_leaf_amounts(cum, ("income",), cur).values())
    expense_to = sum(_leaf_amounts(cum, ("expense",), cur).values())
    result_to_date = income_to - expense_to

    if year is not None:
        year_rows = ledger_service.balances(db, book.id, start=year.start_date, end=as_of)
        year_income = sum(_leaf_amounts(year_rows, ("income",), cur).values())
        year_expense = sum(_leaf_amounts(year_rows, ("expense",), cur).values())
        result_current = year_income - year_expense
    else:
        result_current = result_to_date
    carryforward = result_to_date - result_current

    # Virtuelle Eigenkapital-Zeilen: Vortrag und Jahresergebnis (keine Konten, is_virtual)
    if carryforward != 0:
        liability_rows.append(
            ReportRow(
                account_id=None, public_id=None, number=None, name="carryforward", kind="equity",
                is_group=False, parent_id=None, amount_rappen=carryforward, is_virtual=True,
            )
        )
    liability_rows.append(
        ReportRow(
            account_id=None, public_id=None, number=None, name="result", kind="equity",
            is_group=False, parent_id=None, amount_rappen=result_current, is_virtual=True,
        )
    )
    if clearing != 0:
        liability_rows.append(
            ReportRow(
                account_id=None, public_id=None, number=None, name="clearing_open", kind="clearing",
                is_group=False, parent_id=None, amount_rappen=clearing, is_virtual=True,
            )
        )

    liabilities_total = liabilities_real + carryforward + result_current + clearing
    difference = assets_total - liabilities_total

    return BalanceSheet(
        book_id=book.id, book_name=book.name, currency=cur, as_of=as_of,
        fiscal_year_label=year.label if year else None,
        is_closed=bool(year and year.status == "closed"),
        assets=ReportSection(asset_rows, assets_total),
        liabilities=ReportSection(liability_rows, liabilities_total),
        assets_total_rappen=assets_total, liabilities_total_rappen=liabilities_total,
        result_current_rappen=result_current, carryforward_rappen=carryforward,
        clearing_rappen=clearing, difference_rappen=difference,
    )


# ── Erfolgsrechnung ──────────────────────────────────────────────────────────────


def _prior_year(db: Session, book_id: int, year: FiscalYear) -> FiscalYear | None:
    return db.scalar(
        select(FiscalYear)
        .where(FiscalYear.book_id == book_id, FiscalYear.start_date < year.start_date)
        .order_by(FiscalYear.start_date.desc())
        .limit(1)
    )


def income_statement(db: Session, book: FinanceBook, *, year: FiscalYear, currency: str | None = None) -> IncomeStatement:
    """Erfolgsrechnung je Geschäftsjahr: Bewegung der Ertrags-/Aufwandkonten (Gruppen 4xx/3xx) mit
    Vorjahresspalte und Ergebnis (Ertrag − Aufwand)."""
    cur = currency or book.currency
    names = _snapshot_names(year.account_snapshot) if year.status == "closed" else {}
    rows = ledger_service.balances(db, book.id, start=year.start_date, end=year.end_date)

    prior = _prior_year(db, book.id, year)
    prior_income_leaf: dict[int, int] = {}
    prior_expense_leaf: dict[int, int] = {}
    prior_result: int | None = None
    if prior is not None:
        prior_rows = ledger_service.balances(db, book.id, start=prior.start_date, end=prior.end_date)
        prior_income_leaf = _leaf_amounts(prior_rows, ("income",), cur)
        prior_expense_leaf = _leaf_amounts(prior_rows, ("expense",), cur)
        prior_result = sum(prior_income_leaf.values()) - sum(prior_expense_leaf.values())

    income_rows, income_total, prior_income_total = _ordered_rows(
        rows, ("income",), cur, names=names, prior_leaf=prior_income_leaf if prior else None
    )
    expense_rows, expense_total, prior_expense_total = _ordered_rows(
        rows, ("expense",), cur, names=names, prior_leaf=prior_expense_leaf if prior else None
    )
    return IncomeStatement(
        book_id=book.id, book_name=book.name, currency=cur, fiscal_year_label=year.label,
        prior_label=prior.label if prior else None, is_closed=year.status == "closed",
        income=ReportSection(income_rows, income_total, prior_income_total),
        expense=ReportSection(expense_rows, expense_total, prior_expense_total),
        result_rappen=income_total - expense_total, prior_result_rappen=prior_result,
    )


# ── Auswertung je Gruppe / Termin ────────────────────────────────────────────────


def _event_leaf_amounts(
    db: Session, book_id: int, *, start: date, end: date, event_id: int, currency: str
) -> dict[int, int]:
    """Signierter Saldo je Konto, nur Zeilen mit diesem Termin (Kostenstelle), im Zeitraum."""
    rows = db.execute(
        select(
            LedgerLine.ledger_account_id,
            LedgerAccount.kind,
            func.coalesce(func.sum(LedgerLine.debit_rappen), 0),
            func.coalesce(func.sum(LedgerLine.credit_rappen), 0),
        )
        .join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(
            LedgerLine.book_id == book_id,
            LedgerLine.event_id == event_id,
            (LedgerLine.currency == currency),
            LedgerEntry.entry_date >= start,
            LedgerEntry.entry_date <= end,
        )
        .group_by(LedgerLine.ledger_account_id, LedgerAccount.kind)
    ).all()
    return {
        account_id: accounting_math.signed_balance(kind, int(debit), int(credit))
        for account_id, kind, debit, credit in rows
    }


def _descendants(accounts: dict[int, LedgerAccount], root_id: int) -> set[int]:
    children: dict[int, list[int]] = {}
    for account in accounts.values():
        if account.parent_id is not None:
            children.setdefault(account.parent_id, []).append(account.id)
    out: set[int] = set()
    stack = [root_id]
    while stack:
        current = stack.pop()
        for child in children.get(current, ()):
            if child not in out:
                out.add(child)
                stack.append(child)
    return out


def group_report(
    db: Session, book: FinanceBook, *, group: LedgerAccount, year: FiscalYear, event_internal_id: int | None,
    event_public_id: uuid.UUID | None, currency: str | None = None,
) -> GroupReport:
    """Auswertung einer Gruppe (z. B. 330 Pfingstlager) im Geschäftsjahr: alle Konten darunter mit
    Saldo und Gruppen-Summe. Mit ``event`` nur die Zeilen dieses Termins (Kostenstelle)."""
    cur = currency or book.currency
    names = _snapshot_names(year.account_snapshot) if year.status == "closed" else {}
    rows = ledger_service.balances(db, book.id, start=year.start_date, end=year.end_date)
    accounts = _accounts(rows)
    member_ids = _descendants(accounts, group.id) | {group.id}

    if event_internal_id is not None:
        leaf = _event_leaf_amounts(db, book.id, start=year.start_date, end=year.end_date, event_id=event_internal_id, currency=cur)
    else:
        leaf = _leaf_amounts(rows, ("income", "expense", "asset", "liability", "equity", "clearing"), cur)

    out: list[ReportRow] = []
    total = 0
    for row in rows:
        account = row.account
        if account.id not in member_ids or account.id == group.id or account.is_group:
            continue
        amount = leaf.get(account.id, 0)
        if amount == 0:
            continue
        number, name = names.get(account.id, (account.number, account.name))
        out.append(
            ReportRow(
                account_id=account.id, public_id=account.public_id,
                number=number if number is not None else account.number,
                name=_display_name(account, name, row.finance_account_name),
                kind=account.kind, is_group=False, parent_id=account.parent_id, amount_rappen=amount,
                is_archived=account.is_archived,
            )
        )
        total += amount

    g_number, g_name = names.get(group.id, (group.number, group.name))
    group_row = ReportRow(
        account_id=group.id, public_id=group.public_id,
        number=g_number if g_number is not None else group.number,
        name=_display_name(group, g_name, None),
        kind=group.kind, is_group=True, parent_id=group.parent_id, amount_rappen=total,
    )
    return GroupReport(
        book_id=book.id, book_name=book.name, currency=cur, fiscal_year_label=year.label,
        group=group_row, rows=out, total_rappen=total, event_id=event_public_id,
    )


# ── Konsolidierung & Liquidität (über mehrere Bücher) ──────────────────────────


@dataclass
class BookBalanceSummary:
    book_id: int
    book_name: str
    assets_rappen: int
    liabilities_rappen: int
    difference_rappen: int


@dataclass
class CashbookSummary:
    book_id: int
    book_name: str
    income_rappen: int
    expense_rappen: int
    net_rappen: int


@dataclass
class ConsolidatedBalanceSheet:
    currency: str
    as_of: date
    books: list[BookBalanceSummary]
    cashbooks: list[CashbookSummary]
    assets_total_rappen: int
    liabilities_total_rappen: int
    difference_rappen: int
    # Brutto-Volumen der im Kreis vollständig eliminierten Innentransfers (Paket 5): sie heben sich in
    # den Summen gegenseitig auf; die Zahl macht die Elimination sichtbar.
    internal_transfer_rappen: int = 0

    @property
    def balanced(self) -> bool:
        return self.difference_rappen == 0


@dataclass
class ConsolidatedIncomeStatement:
    currency: str
    start: date
    end: date
    books: list[CashbookSummary]  # double-Bücher: Ertrag/Aufwand/Ergebnis im Zeitraum
    cashbooks: list[CashbookSummary]
    income_total_rappen: int
    expense_total_rappen: int
    result_total_rappen: int
    # Innentransfers fliessen nie in Ertrag/Aufwand (buchen auf clearing); die Zahl zeigt das im Zeitraum
    # eliminierte Brutto-Volumen (Transparenz).
    internal_transfer_rappen: int = 0


def _double_books(db: Session, tenant_id: int, currency: str) -> list[FinanceBook]:
    return list(
        db.scalars(
            select(FinanceBook).where(
                FinanceBook.tenant_id == tenant_id, FinanceBook.method == "double",
                FinanceBook.currency == currency, FinanceBook.is_archived.is_(False),
            ).order_by(FinanceBook.sort_index, FinanceBook.id)
        )
    )


def _cashbooks(db: Session, tenant_id: int, currency: str) -> list[FinanceBook]:
    return list(
        db.scalars(
            select(FinanceBook).where(
                FinanceBook.tenant_id == tenant_id, FinanceBook.method == "cashbook",
                FinanceBook.currency == currency, FinanceBook.is_archived.is_(False),
            ).order_by(FinanceBook.sort_index, FinanceBook.id)
        )
    )


def _internal_transfer_volume(db: Session, tenant_id: int, book_ids: list[int], *, currency: str, start: date, end: date) -> int:
    """Brutto-Volumen (Rappen) der Innentransfers, deren **beide** Beine in den konsolidierten Büchern
    ``book_ids`` liegen, im Zeitraum (Buchungsdatum). Gezählt wird die Zufluss-Seite (Betrag > 0) der
    aktiven, nicht stornierten Original-Beine - stornierte Transfers zählen nicht mehr. Nur Beine in der
    Zielwährung ``currency`` (ein double-Buch darf ein Fremdwährungs-Geldkonto führen; dessen Beine
    werden - wie in balance_sheet/_leaf_amounts - nach Währung gefiltert und sonst gar nicht
    eliminiert, dürfen also auch hier nicht als Franken gezählt werden). Diese Transfers heben sich in
    der Konsolidierung gegenseitig auf (Elimination, siehe Modul-Docstring); die Zahl macht sie in der
    Oberfläche sichtbar («davon Innentransfers, eliminiert»)."""
    if not book_ids:
        return 0
    # Gruppen, deren beide Beine im Konsolidierungskreis liegen (genau zwei Bücher) - in der Zielwährung.
    inscope = (
        select(FinanceTransaction.transfer_group)
        .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
        .where(
            FinanceTransaction.transfer_group.is_not(None),
            FinanceAccount.tenant_id == tenant_id,
            FinanceAccount.currency_label == currency,
        )
        .group_by(FinanceTransaction.transfer_group)
        .having(func.bool_and(FinanceTransaction.book_id.in_(book_ids)))
        .having(func.count(func.distinct(FinanceTransaction.book_id)) == 2)
    ).scalar_subquery()
    # Stornos derselben Organisation (mandanten-gescoped wie der Rest dieser Auswertung).
    reversed_legs = (
        select(FinanceTransaction.reversal_of_id)
        .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
        .where(FinanceTransaction.reversal_of_id.is_not(None), FinanceAccount.tenant_id == tenant_id)
    )
    total = db.scalar(
        select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0))
        .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
        .where(
            FinanceTransaction.transfer_group.in_(inscope),
            FinanceAccount.currency_label == currency,
            FinanceTransaction.reversal_of_id.is_(None),
            FinanceTransaction.amount > 0,
            FinanceTransaction.id.not_in(reversed_legs),
            FinanceTransaction.transaction_date >= start,
            FinanceTransaction.transaction_date <= end,
        )
    )
    return int(total or 0)


def _ea_in_period(db: Session, book_id: int, *, start: date, end: date, currency: str) -> tuple[int, int]:
    """Einnahmen/Ausgaben (Rappen) eines Buchs im Zeitraum über das Hauptbuch (der Spiegel läuft auch
    im Kassenbuch). Ertrag = Haben − Soll der Ertragskonten, Aufwand = Soll − Haben der Aufwandkonten."""
    rows = ledger_service.balances(db, book_id, start=start, end=end)
    income = sum(_leaf_amounts(rows, ("income",), currency).values())
    expense = sum(_leaf_amounts(rows, ("expense",), currency).values())
    return income, expense


def consolidated_balance_sheet(db: Session, tenant_id: int, *, currency: str, as_of: date) -> ConsolidatedBalanceSheet:
    """Konsolidierte Bilanz über alle ``double``-Bücher gleicher Währung zum Stichtag (einfache Summe,
    ohne Innentransfer-Elimination — siehe Modul-Docstring). ``cashbook``-Bücher stehen als E/A-Summe
    daneben, nie gemischt. «konsolidiert, keine testierte Rechnung» (Kennzeichen in der Oberfläche)."""
    books: list[BookBalanceSummary] = []
    assets_total = liabilities_total = 0
    for book in _double_books(db, tenant_id, currency):
        sheet = balance_sheet(db, book, as_of=as_of, currency=currency)
        books.append(
            BookBalanceSummary(
                book_id=book.id, book_name=book.name,
                assets_rappen=sheet.assets_total_rappen, liabilities_rappen=sheet.liabilities_total_rappen,
                difference_rappen=sheet.difference_rappen,
            )
        )
        assets_total += sheet.assets_total_rappen
        liabilities_total += sheet.liabilities_total_rappen

    cashbooks: list[CashbookSummary] = []
    for book in _cashbooks(db, tenant_id, currency):
        income, expense = _ea_in_period(db, book.id, start=date.min, end=as_of, currency=currency)
        cashbooks.append(
            CashbookSummary(book.id, book.name, income, expense, income - expense)
        )
    # Elimination (Paket 5): Innentransfers, deren beide Beine in den konsolidierten double-Büchern
    # liegen, heben sich in ``assets_total``/``liabilities_total`` bereits auf (Geld- und
    # Umbuchungskonto-Beine summieren je zu 0). Das Brutto-Volumen (kumulativ bis as_of) wird für die
    # Transparenz ausgewiesen.
    double_book_ids = [b.book_id for b in books]
    internal_transfer = _internal_transfer_volume(db, tenant_id, double_book_ids, currency=currency, start=date.min, end=as_of)
    return ConsolidatedBalanceSheet(
        currency=currency, as_of=as_of, books=books, cashbooks=cashbooks,
        assets_total_rappen=assets_total, liabilities_total_rappen=liabilities_total,
        difference_rappen=assets_total - liabilities_total, internal_transfer_rappen=internal_transfer,
    )


def consolidated_income_statement(
    db: Session, tenant_id: int, *, currency: str, start: date, end: date
) -> ConsolidatedIncomeStatement:
    """Konsolidierte Erfolgsrechnung über ``double``-Bücher gleicher Währung im Zeitraum (einfache
    Summe). ``cashbook``-Bücher als E/A-Summe daneben."""
    books: list[CashbookSummary] = []
    income_total = expense_total = 0
    for book in _double_books(db, tenant_id, currency):
        income, expense = _ea_in_period(db, book.id, start=start, end=end, currency=currency)
        books.append(CashbookSummary(book.id, book.name, income, expense, income - expense))
        income_total += income
        expense_total += expense
    cashbooks: list[CashbookSummary] = []
    for book in _cashbooks(db, tenant_id, currency):
        income, expense = _ea_in_period(db, book.id, start=start, end=end, currency=currency)
        cashbooks.append(CashbookSummary(book.id, book.name, income, expense, income - expense))
    # Innentransfers buchen auf clearing und fliessen nie in Ertrag/Aufwand - die konsolidierte ER ist
    # dadurch schon frei von Innentransfers. Das im Zeitraum eliminierte Brutto-Volumen zeigen wir an.
    double_book_ids = [b.book_id for b in books]
    internal_transfer = _internal_transfer_volume(db, tenant_id, double_book_ids, currency=currency, start=start, end=end)
    return ConsolidatedIncomeStatement(
        currency=currency, start=start, end=end, books=books, cashbooks=cashbooks,
        income_total_rappen=income_total, expense_total_rappen=expense_total,
        result_total_rappen=income_total - expense_total, internal_transfer_rappen=internal_transfer,
    )


@dataclass
class BookLiquidity:
    book_id: int
    book_name: str
    method: str
    balance_rappen: int


@dataclass
class LiquidityTotal:
    currency: str
    as_of: date
    books: list[BookLiquidity]
    total_rappen: int


def liquidity_total(db: Session, tenant_id: int, *, currency: str, as_of: date) -> LiquidityTotal:
    """Liquidität gesamt: Summe der Salden aller Geldkonten (Kasse/Bank) über **alle** Bücher einer
    Währung (beide Methoden), kumulativ bis zum Stichtag."""
    rows = db.execute(
        select(
            FinanceBook.id, FinanceBook.name, FinanceBook.method,
            func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0),
        )
        .select_from(FinanceBook)
        .outerjoin(LedgerAccount, and_(LedgerAccount.book_id == FinanceBook.id, LedgerAccount.finance_account_id.is_not(None)))
        .outerjoin(
            LedgerLine,
            and_(
                LedgerLine.ledger_account_id == LedgerAccount.id,
                LedgerLine.currency == currency,
                LedgerLine.entry_id.in_(
                    select(LedgerEntry.id).where(LedgerEntry.entry_date <= as_of)
                ),
            ),
        )
        .where(
            FinanceBook.tenant_id == tenant_id, FinanceBook.currency == currency,
            FinanceBook.is_archived.is_(False),
        )
        .group_by(FinanceBook.id, FinanceBook.name, FinanceBook.method, FinanceBook.sort_index)
        .order_by(FinanceBook.sort_index, FinanceBook.id)
    ).all()
    books = [BookLiquidity(int(bid), name, method, int(balance)) for bid, name, method, balance in rows]
    return LiquidityTotal(currency=currency, as_of=as_of, books=books, total_rappen=sum(b.balance_rappen for b in books))
