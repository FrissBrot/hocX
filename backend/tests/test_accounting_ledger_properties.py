"""Eigenschaftstests Buchhaltung F1 auf der Datenbank (Qualitätsregel Finanzen 1.18).

Hypothesis erzeugt zufällige Buchungsfolgen je neuer Organisation mit eingeschalteter Buchhaltung
(Kontenrahmen «jugendverein»):

- einfache Buchungen auf drei Geldkonten (Kasse CHF, Bank CHF, Kasse EUR), Beträge 0 bis ±10^13
  Rappen, an den Jahresgrenzen (31.12. Vorjahr, 1.1.) und heute;
- Gegenkonto Ertrag, Aufwand, ohne Kategorie (Rückfall «Übrige …»), Debitoren, Darlehen;
- Stornos (auch von Buchungen ohne Kategorie und im abgeschlossenen Jahr), Abschluss des Vorjahres
  mitten in der Folge, Archivieren, Verschieben von Konten zwischen Gruppen (auch Ebene 2).

Danach müssen immer gelten:

- Soll = Haben je Buchung (zurückgestellter Trigger HX004 feuert hier sofort) und über alles;
- Kassenbuch-Saldo = Hauptbuch-Saldo je Geldkonto (``ledger_service.verify``);
- Buchungen ins abgeschlossene Jahr scheitern (HX001), Stornos laufen im offenen Jahr;
- ein Bestandskonto mit Saldo lässt sich nicht archivieren;
- der Kontenplan (je Konto, Gruppe und Währung) stimmt auf den Rappen mit ``_reference`` überein.

Die Referenz rechnet aus der **fachlichen Regel**, nicht aus dem Produktcode: Eine Buchung ohne
Kategorie geht nach ihrem Vorzeichen auf «Übrige Einnahmen» bzw. «Übrige Ausgaben»; ein Storno bucht
spiegelbildlich auf dasselbe Gegenkonto wie das Original (Netto 0). Gruppen summieren alle Konten
darunter, auch archivierte; die sichtbare Liste muss diese Summe ergeben.

Mutationstest der SQL-Aggregation (``ledger_service.balances``) und des Zusammenbaus
(``accounting_service.chart``), 15.12.2026: elf gezielte Mutanten (Datumsgrenzen, Soll/Haben vertauscht,
Vorzeichen Anfangsbestand, ohne Anfangsbestand, Gruppen-Vorzeichen, Gruppen-Blätter, archivierte
ausgeblendet, Null-Einträge) - alle von diesem Test, dem Golden-Test oder test_accounting_chart erkannt,
nachdem die Jahresgrenze 31.12. des laufenden Jahres dazukam. Gleichwertig und darum überlebend: der
Mandantenfilter auf ``ledger_entry`` (die Zeilen sind schon über ``ledger_line.tenant_id`` gefiltert).
"""
from __future__ import annotations

import dataclasses
from datetime import date
from decimal import Decimal

from fastapi import HTTPException
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance as finance_routes
from app.api.routes import finance_accounting as routes
from app.api.routes import finance_ledger as ledger_routes
from app.models.entities import FiscalYear, LedgerAccount, LedgerLine
from app.schemas.accounting import AccountCreate, AccountingSettingsWrite, AccountUpdate
from app.schemas.finance import FinanceTransactionReverse
from app.services import fiscal_year_service, ledger_service
from app.services import finance_book_service
from app.services.event_service import swiss_today
from tests.factories import DEFAULT_TEST_FEATURES, GRANDFATHERED_FEATURES, make_current_user, make_finance_account, make_tenant

TODAY = swiss_today()
THIS = TODAY.year
LAST = THIS - 1
# Jahresgrenzen beidseitig (Erfolgskonten zählen nur bis zum letzten Tag des Geschäftsjahres)
DATE_KEYS = ("last_dec31", "this_jan1", "today", "this_dec31")  # fest: die Strategie bindet sie beim def
DATES = {"last_dec31": date(LAST, 12, 31), "this_jan1": date(THIS, 1, 1), "today": TODAY, "this_dec31": date(THIS, 12, 31)}
MONEY = (("Kasse", "CHF"), ("Bank", "CHF"), ("Kasse EUR", "EUR"))
CATEGORIES = ("member_fees", "material", "none", "receivables", "loan")
# Art des Gegenkontos (fachlich, für die Referenz)
KIND = {"member_fees": "income", "material": "expense", "receivables": "asset", "loan": "liability",
        "other_income": "income", "other_expense": "expense"}
# Verschieben: Ziele je Konto (gleiche Kontoart-Familie; «loan_group» = eigene Untergruppe der Passiven)
MOVES = {"loan": ("group_liabilities", "loan_group"), "member_fees": ("group_income", "income_group")}

amounts = st.one_of(
    st.integers(min_value=-500_000, max_value=500_000),
    st.integers(min_value=-(10**13), max_value=10**13),
    st.sampled_from((0, 1, -1, 5, -5, 10**13, -(10**13))),
)
operations = st.lists(
    st.one_of(
        st.tuples(st.just("book"), st.integers(0, 2), amounts, st.sampled_from(DATE_KEYS), st.sampled_from(CATEGORIES)),
        st.tuples(st.just("reverse"), st.integers(0, 60)),
        st.tuples(st.just("close")),
        st.tuples(st.just("archive"), st.sampled_from(("loan", "member_fees")), st.booleans()),
        st.tuples(st.just("move"), st.sampled_from(tuple(MOVES)), st.integers(0, 2)),
    ),
    min_size=1, max_size=30,
)


@dataclasses.dataclass
class Booking:
    public_id: object
    money: int  # Index in MONEY
    rappen: int
    on: date
    category: str  # fachliches Gegenkonto (aufgelöst, nie «none»)
    reversible: bool = True


def _fallback(rappen: int) -> str:
    """Fachliche Regel ohne Kategorie: Einnahme → Übrige Einnahmen, Ausgabe → Übrige Ausgaben."""
    return "other_income" if rappen >= 0 else "other_expense"


def _reference(bookings: list[Booking], year_start: date, year_end: date):
    """Unabhängige Nachrechnung aus den Rohbuchungen je Währung: Saldo je Gegenkonto (Erfolgskonten
    nur im laufenden Jahr, Bestandskonten bis Jahresende) und je Geldkonto (Bestand bis Jahresende)."""
    counter: dict[tuple[str, str], int] = {}
    money: dict[int, int] = {}
    for booking in bookings:
        if booking.on > year_end:
            continue
        currency = MONEY[booking.money][1]
        money[booking.money] = money.get(booking.money, 0) + booking.rappen
        kind = KIND[booking.category]
        if kind in ("income", "expense") and booking.on < year_start:
            continue
        # Geldkonto Soll bei Einnahme; Gegenkonto Haben. Saldo aus Sicht der Kontoart des Gegenkontos.
        effect = booking.rappen if kind in ("income", "liability") else -booking.rappen
        key = (booking.category, currency)
        counter[key] = counter.get(key, 0) + effect
    return counter, money


@settings(max_examples=80, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(ops=operations)
def test_random_booking_sequences_keep_all_invariants(db, ops):
    tenant = make_tenant(db, "Eigenschaften", features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    money_accounts = []
    for name, currency in MONEY:
        account = make_finance_account(db, tenant.id, name)
        account.currency_label = currency
        money_accounts.append(account)
    db.flush()
    routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    keys = {
        row.template_key: row
        for row in db.scalars(select(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key.is_not(None)))
    }
    loan_group = routes.create_account(
        AccountCreate(kind="liability", name="Darlehen", number="240", parent_id=keys["group_liabilities"].public_id, is_group=True),
        db=db, user=admin,
    )
    loan = routes.create_account(AccountCreate(kind="liability", name="Darlehen Gemeinde", number="241", parent_id=loan_group.id),
                                 db=db, user=admin)
    income_group = routes.create_account(
        AccountCreate(kind="income", name="Beiträge", number="405", parent_id=keys["group_income"].public_id, is_group=True),
        db=db, user=admin,
    )
    public = {key: row.public_id for key, row in keys.items()}
    public["loan_group"], public["loan"], public["income_group"] = loan_group.id, loan.id, income_group.id
    ids = {key: row.id for key, row in keys.items()}
    ids["loan"] = db.scalar(select(LedgerAccount.id).where(LedgerAccount.public_id == loan.id))
    fiscal_year_service.ensure_years(db, tenant.id, finance_book_service.ensure_default(db, tenant.id).id, upto=TODAY, since=date(LAST, 1, 1))
    last_year = db.scalar(select(FiscalYear).where(FiscalYear.tenant_id == tenant.id, FiscalYear.start_date == date(LAST, 1, 1)))
    this_year = db.scalar(select(FiscalYear).where(
        FiscalYear.tenant_id == tenant.id, FiscalYear.start_date <= TODAY, FiscalYear.end_date >= TODAY))
    bookings: list[Booking] = []
    closed = False
    archived: set[str] = set()

    for op in ops:
        if op[0] == "book":
            _, money, rappen, when, category = op
            on = DATES[when]
            db.execute(text("SAVEPOINT booking"))
            try:
                row = db.execute(
                    text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
                         "VALUES (:a, :amount, 'Zufall', :on, :c) RETURNING public_id"),
                    {"a": money_accounts[money].id, "amount": Decimal(rappen) / 100, "on": on,
                     "c": None if category == "none" else ids[category]},
                ).one()
            except DBAPIError as exc:
                db.execute(text("ROLLBACK TO SAVEPOINT booking"))
                # Einzige erlaubte Ablehnung: Buchung ins abgeschlossene Vorjahr
                assert closed and on <= last_year.end_date and "fiscal_year_closed" in str(exc)
                continue
            assert not (closed and on <= last_year.end_date), "Buchung ins abgeschlossene Jahr wurde angenommen"
            resolved = _fallback(rappen) if category == "none" else category
            bookings.append(Booking(row.public_id, money, rappen, on, resolved, reversible=rappen != 0))
        elif op[0] == "reverse":
            candidates = [booking for booking in bookings if booking.reversible]
            if not candidates:
                continue
            original = candidates[op[1] % len(candidates)]
            reversal = finance_routes.reverse_transaction(
                original.public_id, FinanceTransactionReverse(reason="Zufallsstorno"), db=db, user=admin)
            original.reversible = False
            # Fachlich: Storno heute, spiegelbildlich auf dasselbe Gegenkonto wie das Original
            bookings.append(Booking(reversal.id, original.money, -original.rappen, TODAY, original.category, reversible=False))
        elif op[0] == "close" and not closed:
            ledger_routes.close_fiscal_year(last_year.public_id, db=db, user=admin)
            closed = True
        elif op[0] == "archive":
            _, key, archive = op
            if archive == (key in archived):
                continue
            per_currency: dict[str, int] = {}
            for b in bookings:
                if b.category == key:
                    currency = MONEY[b.money][1]
                    per_currency[currency] = per_currency.get(currency, 0) + b.rappen
            balance_all_years = any(per_currency.values())
            try:
                routes.update_account(public[key], AccountUpdate(is_archived=archive), db=db, user=admin)
            except HTTPException as exc:
                # Nur ein Bestandskonto mit Saldo darf das Archivieren ablehnen
                assert archive and KIND[key] in ("asset", "liability") and balance_all_years
                assert exc.detail["code"] == "account_has_balance"
                continue
            assert not (archive and KIND[key] in ("asset", "liability") and balance_all_years)
            (archived.add if archive else archived.discard)(key)
        elif op[0] == "move":
            _, key, target_index = op
            targets = MOVES[key]
            target = targets[target_index % len(targets)]
            routes.update_account(public[key], AccountUpdate(parent_id=public[target]), db=db, user=admin)

    # Zurückgestellter Soll=Haben-Trigger jetzt (scheitert bei jeder unausgeglichenen Buchung)
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    for currency in ("CHF", "EUR"):
        totals = db.execute(
            select(func.coalesce(func.sum(LedgerLine.debit_rappen), 0), func.coalesce(func.sum(LedgerLine.credit_rappen), 0))
            .where(LedgerLine.tenant_id == tenant.id, LedgerLine.currency == currency)
        ).one()
        assert totals[0] == totals[1]
    check = ledger_service.verify(db, tenant.id)
    assert check.ok and check.transactions == len(bookings) == check.entries

    chart = routes.list_accounts(fiscal_year_id=this_year.public_id, include_archived=False, db=db, user=admin)
    counter, money = _reference(bookings, this_year.start_date, this_year.end_date)
    by_id = {item.id: item for item in chart.accounts}
    key_of = {value: key for key, value in public.items()}

    def balance(item, currency: str) -> int:
        values = [entry.balance_rappen for entry in item.balances if entry.currency == currency]
        assert len(values) <= 1 and all(entry.debit_rappen or entry.credit_rappen for entry in item.balances)
        return values[0] if values else 0

    # Je Gegenkonto und Währung (archivierte mit Bewegung bleiben sichtbar)
    for key in ("member_fees", "material", "receivables", "loan", "other_income", "other_expense"):
        expected = {currency: counter.get((key, currency), 0) for currency in ("CHF", "EUR")}
        item = by_id.get(public[key])
        if item is None:
            assert key in archived and not any(expected.values()), key
            continue
        assert {currency: balance(item, currency) for currency in ("CHF", "EUR")} == expected, key
    money_rows = {item.finance_account_name: (balance(item, "CHF"), balance(item, "EUR")) for item in chart.accounts if item.is_money_account}
    assert money_rows == {
        "Kasse": (money.get(0, 0), 0), "Bank": (money.get(1, 0), 0), "Kasse EUR": (0, money.get(2, 0)),
    }

    # Gruppen: Summe aller Konten darunter (Struktur aus der Liste, Beträge aus der Referenz)
    parents = {item.id: item.parent_id for item in chart.accounts}
    leaf = {public[key]: key for key in ("member_fees", "material", "receivables", "loan", "other_income", "other_expense")}
    for item in chart.accounts:
        if not item.is_group:
            continue
        for currency in ("CHF", "EUR"):
            expected = 0
            for account_id, key in leaf.items():
                if account_id not in parents:
                    continue  # ausgeblendet = archiviert ohne Bewegung (oben geprüft: Referenz 0)
                cursor = parents[account_id]
                while cursor is not None and cursor != item.id:
                    cursor = parents.get(cursor)
                if cursor == item.id:
                    sign = 1 if (KIND[key] in ("asset", "expense")) == (item.kind in ("asset", "expense")) else -1
                    expected += sign * counter.get((key, currency), 0)
            if item.kind == "asset":
                expected += sum(money.get(index, 0) for index, (_n, cur) in enumerate(MONEY) if cur == currency)
            assert balance(item, currency) == expected, (key_of.get(item.id), currency)
        # Sichtbare Unterkonten ergeben die Gruppe (nichts Verstecktes zählt mit)
        children = [child for child in chart.accounts if child.parent_id == item.id]
        for currency in ("CHF", "EUR"):
            visible = 0
            for child in children:
                sign = 1 if (child.kind in ("asset", "expense")) == (item.kind in ("asset", "expense")) else -1
                visible += sign * balance(child, currency)
            assert visible == balance(item, currency), (key_of.get(item.id), currency)
    if closed:
        snapshot = db.scalar(select(FiscalYear.account_snapshot).where(FiscalYear.id == last_year.id))
        assert snapshot and any(item.get("is_group") for item in snapshot)
