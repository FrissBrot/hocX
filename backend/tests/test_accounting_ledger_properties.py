"""Eigenschaftstests Buchhaltung F1 auf der Datenbank (Qualitätsregel Finanzen 1.18).

Hypothesis erzeugt zufällige Buchungsfolgen je neuer Organisation mit eingeschalteter Buchhaltung:
einfache Buchungen auf zwei Geldkonten (Ertrag, Aufwand, ohne Kategorie, Debitoren, Darlehen als
Gegenkonto), Stornos, Buchungen im Vorjahr und Abschluss des Vorjahres mitten in der Folge. Danach
müssen immer gelten:

- Soll = Haben je Buchung (zurückgestellter Trigger HX004 feuert hier sofort) und über alles;
- Kassenbuch-Saldo = Hauptbuch-Saldo je Geldkonto (``ledger_service.verify``);
- jede einfache Buchung gespiegelt, auch mit Bilanzkonto als Gegenkonto;
- Buchungen ins abgeschlossene Jahr scheitern (HX001), Stornos laufen im offenen Jahr;
- der Kontenplan (Saldo je Konto und Gruppe im laufenden Jahr) stimmt auf den Rappen mit einer
  unabhängigen Nachrechnung direkt aus den Rohbuchungen (``_reference``) überein.
"""
from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance as finance_routes
from app.api.routes import finance_accounting as routes
from app.api.routes import finance_ledger as ledger_routes
from app.models.entities import FiscalYear, LedgerAccount, LedgerLine
from app.schemas.accounting import AccountCreate, AccountingSettingsWrite
from app.schemas.finance import FinanceTransactionReverse
from app.services import fiscal_year_service, ledger_service
from app.services.event_service import swiss_today
from tests.factories import DEFAULT_TEST_FEATURES, GRANDFATHERED_FEATURES, make_current_user, make_finance_account, make_tenant

TODAY = swiss_today()
LAST = TODAY.year - 1
CATEGORIES = ("member_fees", "material", "none", "receivables", "loan")
# Art des Gegenkontos (für die Referenz; «none» = Rückfall je Vorzeichen auf Übrige Einnahmen/Ausgaben)
KIND = {"member_fees": "income", "material": "expense", "receivables": "asset", "loan": "liability",
        "other_income": "income", "other_expense": "expense"}

amounts = st.integers(min_value=-500_000, max_value=500_000).filter(lambda value: value != 0)
operations = st.lists(
    st.one_of(
        st.tuples(st.just("book"), st.integers(0, 1), amounts, st.sampled_from(("last", "this")), st.sampled_from(CATEGORIES)),
        st.tuples(st.just("reverse"), st.integers(0, 40)),
        st.tuples(st.just("close")),
    ),
    min_size=1, max_size=18,
)


@dataclasses.dataclass
class Booking:
    public_id: object
    money: int  # Index des Geldkontos
    rappen: int
    on: date
    category: str  # Schlüssel des Gegenkontos (aufgelöst, nie «none»)
    reversible: bool = True


def _resolve(category: str, rappen: int) -> str:
    if category == "none":
        return "other_income" if rappen >= 0 else "other_expense"
    return category


def _reference(bookings: list[Booking], year_start: date, year_end: date) -> tuple[dict[str, int], dict[int, int]]:
    """Unabhängige Nachrechnung aus den Rohbuchungen: Saldo je Gegenkonto (Erfolgskonten nur im
    laufenden Jahr, Bestandskonten bis Jahresende) und je Geldkonto (Bestand bis Jahresende)."""
    counter: dict[str, int] = {}
    money: dict[int, int] = {}
    for booking in bookings:
        if booking.on > year_end:
            continue
        money[booking.money] = money.get(booking.money, 0) + booking.rappen
        kind = KIND[booking.category]
        if kind in ("income", "expense") and booking.on < year_start:
            continue
        # Geldkonto im Soll (+) bzw. Haben (-); Gegenkonto spiegelbildlich
        effect = booking.rappen if kind in ("income", "liability") else -booking.rappen
        counter[booking.category] = counter.get(booking.category, 0) + effect
    return counter, money


@settings(max_examples=40, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(ops=operations)
def test_random_booking_sequences_keep_all_invariants(db, ops):
    tenant = make_tenant(db, "Eigenschaften", features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    cash, bank = make_finance_account(db, tenant.id, "Kasse"), make_finance_account(db, tenant.id, "Bank")
    routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    liabilities = db.scalar(select(LedgerAccount.public_id).where(
        LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key == "group_liabilities"))
    loan = routes.create_account(AccountCreate(kind="liability", name="Darlehen", number="240", parent_id=liabilities), db=db, user=admin)
    ids = {
        row.template_key: row.id
        for row in db.execute(select(LedgerAccount.template_key, LedgerAccount.id).where(
            LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key.is_not(None)))
    }
    ids["loan"] = db.scalar(select(LedgerAccount.id).where(LedgerAccount.public_id == loan.id))
    fiscal_year_service.ensure_years(db, tenant.id, upto=TODAY, since=date(LAST, 1, 1))
    last_year = db.scalar(select(FiscalYear).where(FiscalYear.tenant_id == tenant.id, FiscalYear.start_date == date(LAST, 1, 1)))
    this_year = db.scalar(select(FiscalYear).where(
        FiscalYear.tenant_id == tenant.id, FiscalYear.start_date <= TODAY, FiscalYear.end_date >= TODAY))
    accounts = (cash, bank)
    bookings: list[Booking] = []
    closed = False

    for op in ops:
        if op[0] == "book":
            _, money, rappen, when, category = op
            on = date(LAST, 6, 15) if when == "last" else TODAY
            category_id = None if category == "none" else ids[category]
            db.execute(text("SAVEPOINT booking"))
            try:
                row = db.execute(
                    text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
                         "VALUES (:a, :amount, 'Zufall', :on, :c) RETURNING public_id"),
                    {"a": accounts[money].id, "amount": Decimal(rappen) / 100, "on": on, "c": category_id},
                ).one()
            except DBAPIError as exc:
                db.execute(text("ROLLBACK TO SAVEPOINT booking"))
                # Einzige erlaubte Ablehnung: Buchung ins abgeschlossene Vorjahr
                assert closed and on <= last_year.end_date and "fiscal_year_closed" in str(exc)
                continue
            assert not (closed and on <= last_year.end_date), "Buchung ins abgeschlossene Jahr wurde angenommen"
            bookings.append(Booking(row.public_id, money, rappen, on, _resolve(category, rappen)))
        elif op[0] == "reverse":
            candidates = [booking for booking in bookings if booking.reversible]
            if not candidates:
                continue
            original = candidates[op[1] % len(candidates)]
            reversal = finance_routes.reverse_transaction(
                original.public_id, FinanceTransactionReverse(reason="Zufallsstorno"), db=db, user=admin)
            original.reversible = False
            # Storno heute (offenes Jahr), gleiches Gegenkonto bzw. Rückfall nach eigenem Vorzeichen
            source = original.category if original.category not in ("other_income", "other_expense") else "none"
            bookings.append(Booking(reversal.id, original.money, -original.rappen, TODAY,
                                    _resolve(source, -original.rappen), reversible=False))
        elif op[0] == "close" and not closed:
            ledger_routes.close_fiscal_year(last_year.public_id, db=db, user=admin)
            closed = True

    # Zurückgestellter Soll=Haben-Trigger jetzt (scheitert bei jeder unausgeglichenen Buchung)
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    totals = db.execute(select(func.coalesce(func.sum(LedgerLine.debit_rappen), 0), func.coalesce(func.sum(LedgerLine.credit_rappen), 0))
                        .where(LedgerLine.tenant_id == tenant.id)).one()
    assert totals[0] == totals[1]
    check = ledger_service.verify(db, tenant.id)
    assert check.ok and check.transactions == len(bookings) == check.entries

    chart = routes.list_accounts(fiscal_year_id=this_year.public_id, include_archived=False, db=db, user=admin)
    counter, money = _reference(bookings, this_year.start_date, this_year.end_date)

    def balance(item) -> int:
        chf = [entry.balance_rappen for entry in item.balances if entry.currency == "CHF"]
        assert len(item.balances) <= 1
        return chf[0] if chf else 0

    by_key = {item.template_key: item for item in chart.accounts if item.template_key}
    by_key["loan"] = next(item for item in chart.accounts if item.id == loan.id)
    for key in ("member_fees", "material", "receivables", "loan", "other_income", "other_expense"):
        assert balance(by_key[key]) == counter.get(key, 0), key
    money_rows = {item.finance_account_name: balance(item) for item in chart.accounts if item.is_money_account}
    assert money_rows == {"Kasse": money.get(0, 0), "Bank": money.get(1, 0)}
    # Gruppen = Summe ihrer Konten (unabhängig: aus der Referenz)
    assert balance(by_key["group_income"]) == counter.get("member_fees", 0) + counter.get("other_income", 0)
    assert balance(by_key["group_expense"]) == counter.get("material", 0) + counter.get("other_expense", 0)
    assert balance(by_key["group_assets"]) == money.get(0, 0) + money.get(1, 0) + counter.get("receivables", 0)
    assert balance(by_key["group_liabilities"]) == counter.get("loan", 0)
    if closed:
        snapshot = db.scalar(select(FiscalYear.account_snapshot).where(FiscalYear.id == last_year.id))
        assert snapshot and any(item.get("is_group") for item in snapshot)
