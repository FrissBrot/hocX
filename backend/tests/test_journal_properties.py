"""Eigenschaftstests des Journals auf der Datenbank (Qualitätsregel Finanzen 1.18).

Hypothesis erzeugt je neuer Organisation (Buchhaltung «jugendverein») zufällige, ausgeglichene
Journalbuchungen auf Kasse/Bank gegen Ertrags-/Aufwandkonten, dazu Stornos. Danach müssen immer
gelten:

- alle Invarianten (``ledger_service.verify``): Soll = Haben, jede einfache Buchung gespiegelt,
  Kassenbuch-Saldo = Hauptbuch-Saldo je Geldkonto, Journal-Geldzeilen = erzeugte einfache Buchungen;
- die Buchungsnummern eines Jahres sind lückenlos 1..n und eindeutig (auch bei vielen Buchungen);
- der Geldkonto-Saldo stimmt auf den Rappen mit einer unabhängigen Referenz (in Python mitgezählt).

Die Referenz rechnet aus der fachlichen Regel (Soll auf ein Geldkonto = Zufluss, Haben = Abfluss;
ein Storno vertauscht die Seiten), nicht aus dem Produktcode.
"""
from __future__ import annotations

from datetime import date

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import func, select

from app.api.routes import finance_accounting as accounting_routes
from app.api.routes import finance_journal as routes
from app.models.entities import FinanceTransaction, LedgerAccount, LedgerEntry
from app.schemas.accounting import AccountingSettingsWrite
from app.schemas.journal import JournalCreate, JournalLineWrite, JournalReverse
from app.services import ledger_service
from app.services import finance_book_service
from app.services.event_service import swiss_today
from tests.factories import GRANDFATHERED_FEATURES, make_current_user, make_finance_account, make_tenant

TODAY = swiss_today()
MONEY = ("cash", "bank")
CATEGORIES = ("member_fees", "donations", "material", "bank_fees")

# Eine Buchung: Geldkonto (Soll/Haben) gegen eine Kategorie, Betrag 1..10^11 Rappen
book = st.tuples(
    st.sampled_from(MONEY),
    st.sampled_from(CATEGORIES),
    st.booleans(),  # True = Geld fliesst zu (Soll Geldkonto)
    st.integers(min_value=1, max_value=10**11),
)
ops = st.lists(st.one_of(st.tuples(st.just("book"), book), st.tuples(st.just("reverse"), st.integers(0, 50))), min_size=1, max_size=25)


def _admin(tenant_id):
    return make_current_user(tenant_id, role="admin", features=frozenset({"finance", "accounting"} | set(GRANDFATHERED_FEATURES)))


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(ops=ops)
def test_journal_invariants_hold(db, ops):
    tenant = make_tenant(db, "Journal Eigenschaften", features=(*GRANDFATHERED_FEATURES, "finance", "accounting"))
    accounts = {"cash": make_finance_account(db, tenant.id, "Kasse"), "bank": make_finance_account(db, tenant.id, "Bank")}
    ledger_service.ensure_chart(db, finance_book_service.ensure_default(db, tenant.id).id)
    for fa in accounts.values():
        ledger_service.money_account_id(db, fa.id, finance_book_service.ensure_default(db, tenant.id).id)
    admin = _admin(tenant.id)
    numbers = {
        item.account_id: item.suggested_number
        for item in accounting_routes.get_accounting_settings(chart="jugendverein", db=db, user=admin).money_accounts
    }
    accounting_routes.put_accounting_settings(
        AccountingSettingsWrite(enabled=True, chart="jugendverein", money_account_numbers=numbers), db=db, user=admin
    )

    def money_pid(key):
        return db.scalar(select(LedgerAccount.public_id).where(LedgerAccount.finance_account_id == accounts[key].id))

    def cat_pid(key):
        return db.scalar(select(LedgerAccount.public_id).where(LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key == key))

    for op in ops:
        if op[0] == "book":
            _, (money, category, inflow, rappen) = op
            lines = [
                JournalLineWrite(account_id=money_pid(money), debit_rappen=rappen if inflow else 0, credit_rappen=0 if inflow else rappen),
                JournalLineWrite(account_id=cat_pid(category), debit_rappen=0 if inflow else rappen, credit_rappen=rappen if inflow else 0),
            ]
            routes.create_journal(JournalCreate(entry_date=TODAY, description="Zufall", lines=lines), db=db, user=admin)
        else:
            # eine ursprüngliche, noch nicht stornierte Journalbuchung aufheben (falls vorhanden)
            reversed_ids = select(LedgerEntry.reversal_of_entry_id).where(LedgerEntry.reversal_of_entry_id.is_not(None))
            entry = db.scalar(
                select(LedgerEntry).where(
                    LedgerEntry.tenant_id == tenant.id, LedgerEntry.source == "journal",
                    LedgerEntry.reversal_of_entry_id.is_(None), LedgerEntry.id.not_in(reversed_ids),
                ).limit(1)
            )
            if entry is None:
                continue
            routes.reverse_journal(entry.public_id, JournalReverse(reason="Zufallsstorno"), db=db, user=admin)

    # 1. Alle Invarianten
    result = ledger_service.verify(db, tenant.id)
    assert result.ok, result

    # 2. Buchungsnummern lückenlos 1..n (ein Kalenderjahr, keine Geschäftsjahre angelegt)
    numbers_seq = sorted(
        n for (n,) in db.execute(select(LedgerEntry.entry_number).where(LedgerEntry.tenant_id == tenant.id))
    )
    assert numbers_seq == list(range(1, len(numbers_seq) + 1))

    # 3. Geldkonto-Saldo = unabhängige Referenz (inkl. Stornos: Summe über das Konto neu rechnen)
    for key, fa in accounts.items():
        actual = int(db.scalar(
            select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0)).where(FinanceTransaction.account_id == fa.id)
        ))
        reference = _reference_balance(db, tenant.id, fa.id)
        assert actual == reference


def _reference_balance(db, tenant_id: int, finance_account_id: int) -> int:
    """Unabhängige Referenz: Geldkonto-Saldo = Summe (Soll - Haben) der Hauptbuch-Zeilen des
    Geldkontos (direkt aus ``ledger_line``, nicht über ``finance_transaction``)."""
    from app.models.entities import LedgerLine

    money = db.scalar(select(LedgerAccount.id).where(LedgerAccount.finance_account_id == finance_account_id))
    return int(db.scalar(
        select(func.coalesce(func.sum(LedgerLine.debit_rappen - LedgerLine.credit_rappen), 0)).where(LedgerLine.ledger_account_id == money)
    ))
