"""Journal (Buchhaltung F2, 1.18, Migration 1710): Soll/Haben-Buchungen, Geldkonto im Journal,
Storno, Buchungsnummer, Vorlagen, Belege, Mandantentrennung.

Die Tests laufen in einer äusseren Transaktion (conftest.db): der verzögerte Soll=Haben-Trigger
feuert dort erst mit ``SET CONSTRAINTS ALL IMMEDIATE`` (``_immediate``).
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance as finance_routes
from app.api.routes import finance_accounting as accounting_routes
from app.api.routes import finance_journal as routes
from app.api.routes import finance_ledger as ledger_routes
from app.models.entities import FinanceTransaction, FiscalYear, LedgerAccount, LedgerEntry, LedgerLine
from app.repositories.finance_repository import FinanceRepository
from app.schemas.accounting import AccountingSettingsWrite
from app.schemas.finance import FinanceTransactionReverse
from app.schemas.journal import JournalCreate, JournalLineWrite, JournalReverse, JournalTemplateLine, JournalTemplateWrite
from app.services import fiscal_year_service, ledger_service
from app.services import finance_book_service
from app.services.event_service import swiss_today
from tests.factories import GRANDFATHERED_FEATURES, make_current_user, make_finance_account, make_tenant

TODAY = swiss_today()
LAST = TODAY.year - 1
FEATURES = frozenset({"finance", "accounting"} | set(GRANDFATHERED_FEATURES))


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


@contextmanager
def _rejected(db):
    db.execute(text("SAVEPOINT rejected"))
    with pytest.raises(DBAPIError) as exc:
        yield exc
    db.execute(text("ROLLBACK TO SAVEPOINT rejected"))


def _admin(tenant_id: int):
    return make_current_user(tenant_id, role="admin", features=FEATURES)


def _setup(db, name: str, *, with_bank: bool = True):
    """Organisation mit eingeschalteter Buchhaltung (jugendverein), Kasse (+ Bank) als Geldkonten."""
    tenant = make_tenant(db, name, features=(*GRANDFATHERED_FEATURES, "finance", "accounting"))
    cash = make_finance_account(db, tenant.id, "Kasse")
    bank = make_finance_account(db, tenant.id, "Bank") if with_bank else None
    ledger_service.ensure_chart(db, finance_book_service.ensure_default(db, tenant.id).id)
    ledger_service.money_account_id(db, cash.id, finance_book_service.ensure_default(db, tenant.id).id)
    if bank is not None:
        ledger_service.money_account_id(db, bank.id, finance_book_service.ensure_default(db, tenant.id).id)
    admin = _admin(tenant.id)
    numbers = {
        item.account_id: item.suggested_number
        for item in accounting_routes.get_accounting_settings(chart="jugendverein", db=db, user=admin).money_accounts
    }
    accounting_routes.put_accounting_settings(
        AccountingSettingsWrite(enabled=True, chart="jugendverein", money_account_numbers=numbers), db=db, user=admin
    )
    return tenant, cash, bank, admin


def _pid(db, tenant_id: int, key: str):
    return db.scalar(select(LedgerAccount.public_id).where(LedgerAccount.tenant_id == tenant_id, LedgerAccount.template_key == key))


def _money_pid(db, finance_account_id: int):
    return db.scalar(select(LedgerAccount.public_id).where(LedgerAccount.finance_account_id == finance_account_id))


def _line(account_id, *, debit=0, credit=0, text=None, event_id=None):
    return JournalLineWrite(account_id=account_id, debit_rappen=debit, credit_rappen=credit, text=text, event_id=event_id)


# ── Buchen ──────────────────────────────────────────────────────────────────────


def test_simple_journal_entry_balances_and_numbers(db):
    tenant, cash, _bank, admin = _setup(db, "Journal einfach", with_bank=False)
    first = routes.create_journal(
        JournalCreate(entry_date=TODAY, description="Beitrag bar", lines=[
            _line(_money_pid(db, cash.id), debit=10_000),
            _line(_pid(db, tenant.id, "member_fees"), credit=10_000),
        ]),
        db=db, user=admin,
    )
    assert first.entry_number == 1 and first.total_rappen == 10_000 and first.currency == "CHF"
    assert first.affects_cashbook is True
    second = routes.create_journal(
        JournalCreate(entry_date=TODAY, description="Spende bar", lines=[
            _line(_money_pid(db, cash.id), debit=5_000),
            _line(_pid(db, tenant.id, "donations"), credit=5_000),
        ]),
        db=db, user=admin,
    )
    assert second.entry_number == 2  # laufend je Geschäftsjahr, keine Lücke

    # Kassenbuch-Saldo = Hauptbuch-Saldo je Geldkonto, alle Invarianten halten
    assert ledger_service.verify(db, tenant.id).ok
    cash_balance = db.scalar(
        select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0)).where(FinanceTransaction.account_id == cash.id)
    )
    assert int(cash_balance) == 15_000


def test_entry_number_serialized_by_tenant_advisory_lock(db):
    """Keine Lücke/Doppelung bei gleichzeitigen Buchungen: der Trigger vergibt die Nummer unter einem
    Transaktions-Advisory-Lock je Mandant (909101710). Geprüft wird (1) die lückenlose Vergabe und
    (2), dass der Lock während der Buchung tatsächlich gehalten wird - der einzige Schutz gegen das
    Rennen. Fehlt der Lock, liefen zwei parallele INSERTs beide auf dieselbe max()+1."""
    tenant, cash, _bank, admin = _setup(db, "Journal Nummernvergabe", with_bank=False)
    for expected in (1, 2, 3):
        entry = routes.create_journal(
            JournalCreate(entry_date=TODAY, description=f"Nr {expected}", lines=[
                _line(_money_pid(db, cash.id), debit=1_000),
                _line(_pid(db, tenant.id, "member_fees"), credit=1_000),
            ]),
            db=db, user=admin,
        )
        assert entry.entry_number == expected  # lückenlos je Geschäftsjahr
    # Der 2er-Schlüssel-Lock pg_advisory_xact_lock(909101710, BUCH) wird bis Transaktionsende
    # gehalten (die Testtransaktion ist noch offen): classid = Namensraum, objid = Buch (FB/1730,
    # vorher der Mandant).
    book_id = finance_book_service.ensure_default(db, tenant.id).id
    held = db.execute(
        text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = 909101710 AND objid = :b"),
        {"b": book_id},
    ).scalar()
    assert held >= 1, "hocx_ledger_entry_number nimmt den Buch-Lock nicht – Nummernvergabe nicht serialisiert"


def test_integrity_check_detects_injected_inconsistency(db):
    """Der Integritätscheck (ledger_service.verify) meldet eine künstlich erzeugte Abweichung, statt
    sie stillschweigend zu übersehen (Qualitätsregel Finanzen Punkt 8). Hier: eine zusätzliche,
    falsche einfache Buchung an einer Journalbuchung lässt Kassenbuch- und Hauptbuch-Saldo auseinander."""
    tenant, cash, _bank, admin = _setup(db, "Journal Integrität", with_bank=False)
    entry = routes.create_journal(
        JournalCreate(entry_date=TODAY, description="Beitrag bar", lines=[
            _line(_money_pid(db, cash.id), debit=10_000),
            _line(_pid(db, tenant.id, "member_fees"), credit=10_000),
        ]),
        db=db, user=admin,
    )
    assert ledger_service.verify(db, tenant.id).ok
    # Korruption: eine weitere Geld-Buchung an derselben Journalbuchung (ohne passende Hauptbuchzeile)
    db.execute(
        text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, journal_entry_id) "
            "VALUES (:a, 5, 'korrupt', :d, (SELECT id FROM ledger_entry WHERE public_id = :e))"
        ),
        {"a": cash.id, "d": TODAY, "e": str(entry.id)},
    )
    db.flush()
    result = ledger_service.verify(db, tenant.id)
    assert not result.ok and (result.journal_money_mismatches >= 1 or result.mismatched_accounts >= 1)


def test_unbalanced_rejected(db):
    tenant, cash, _bank, admin = _setup(db, "Journal unausgeglichen", with_bank=False)
    with pytest.raises(HTTPException) as exc:
        routes.create_journal(
            JournalCreate(entry_date=TODAY, description="Schief", lines=[
                _line(_money_pid(db, cash.id), debit=10_000),
                _line(_pid(db, tenant.id, "member_fees"), credit=9_000),
            ]),
            db=db, user=admin,
        )
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "unbalanced"


def test_group_line_rejected(db):
    tenant, cash, _bank, admin = _setup(db, "Journal Gruppe", with_bank=False)
    with pytest.raises(HTTPException) as exc:
        routes.create_journal(
            JournalCreate(entry_date=TODAY, description="Auf Gruppe", lines=[
                _line(_money_pid(db, cash.id), debit=10_000),
                _line(_pid(db, tenant.id, "group_income"), credit=10_000),
            ]),
            db=db, user=admin,
        )
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "account_is_group"


def test_db_trigger_rejects_unbalanced_directly(db):
    """Selbst wenn der Dienst einmal nicht prüfte: der verzögerte Trigger lehnt Soll≠Haben ab (HX004)."""
    tenant, cash, _bank, admin = _setup(db, "Journal Trigger", with_bank=False)
    money = db.scalar(select(LedgerAccount).where(LedgerAccount.finance_account_id == cash.id))
    other = db.scalar(select(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key == "member_fees"))
    entry = LedgerEntry(tenant_id=tenant.id, book_id=money.book_id, entry_date=TODAY, description="Direkt", source="journal")
    db.add(entry)
    db.flush()
    db.add(LedgerLine(tenant_id=tenant.id, book_id=money.book_id, entry_id=entry.id, ledger_account_id=money.id, debit_rappen=10_000, credit_rappen=0, currency="CHF"))
    db.add(LedgerLine(tenant_id=tenant.id, book_id=money.book_id, entry_id=entry.id, ledger_account_id=other.id, debit_rappen=0, credit_rappen=7_000, currency="CHF"))
    db.flush()
    with _rejected(db) as exc:
        _immediate(db)
    assert "ledger_entry_unbalanced" in str(exc.value) or "HX004" in str(exc.value)


# ── Geldkonto / Kassenbuch ───────────────────────────────────────────────────────


def test_journal_money_transaction_locked_in_cashbook(db):
    tenant, cash, _bank, admin = _setup(db, "Journal Kassenbuch", with_bank=False)
    entry = routes.create_journal(
        JournalCreate(entry_date=TODAY, description="Umbuchung", lines=[
            _line(_money_pid(db, cash.id), debit=10_000),
            _line(_pid(db, tenant.id, "member_fees"), credit=10_000),
        ]),
        db=db, user=admin,
    )
    tx = db.scalar(select(FinanceTransaction).where(FinanceTransaction.journal_entry_id.is_not(None)))
    assert tx is not None and tx.account_id == cash.id

    # Im Kassenbuch gesperrt: Nummer als Hinweis, nicht direkt änder-/stornierbar (Repository direkt,
    # da die Route beim In-Prozess-Aufruf die FastAPI-Query-Defaults nicht auflöst)
    repo = FinanceRepository()
    items = repo.list_transactions(db, cash.id, skip=0, limit=50)
    locked = next(item for item in items if item.locked_reason == "journal_entry")
    assert locked.locked_detail == str(entry.entry_number)
    with pytest.raises(HTTPException) as exc:
        finance_routes.reverse_transaction(locked.id, FinanceTransactionReverse(reason="nope"), db=db, user=admin)
    assert exc.value.detail["code"] == "journal_entry"
    with pytest.raises(HTTPException):
        finance_routes.delete_transaction(locked.id, db=db, user=admin)


# ── Storno ────────────────────────────────────────────────────────────────────


def test_reverse_journal_counterbooks_and_blocks_double(db):
    tenant, cash, _bank, admin = _setup(db, "Journal Storno", with_bank=False)
    entry = routes.create_journal(
        JournalCreate(entry_date=TODAY, description="Beitrag", lines=[
            _line(_money_pid(db, cash.id), debit=10_000, text="Kasse"),
            _line(_pid(db, tenant.id, "member_fees"), credit=10_000),
        ]),
        db=db, user=admin,
    )
    reversal = routes.reverse_journal(entry.id, JournalReverse(reason="Falsch gebucht"), db=db, user=admin)
    assert reversal.is_reversal and reversal.reversal_of_number == entry.entry_number
    # Seiten vertauscht → netto 0 je Konto
    assert ledger_service.verify(db, tenant.id).ok
    assert db.scalar(
        select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0)).where(FinanceTransaction.account_id == cash.id)
    ) == 0
    with pytest.raises(HTTPException) as exc:
        routes.reverse_journal(entry.id, JournalReverse(reason="nochmal"), db=db, user=admin)
    assert exc.value.detail["code"] == "already_reversed"


def test_reverse_in_closed_year_blocked(db):
    tenant, cash, _bank, admin = _setup(db, "Journal Jahr zu", with_bank=False)
    fiscal_year_service.ensure_years(db, tenant.id, finance_book_service.ensure_default(db, tenant.id).id, upto=TODAY, since=date(LAST, 1, 1))
    last_year = db.scalar(select(FiscalYear).where(FiscalYear.tenant_id == tenant.id, FiscalYear.start_date == date(LAST, 1, 1)))
    entry = routes.create_journal(
        JournalCreate(entry_date=date(LAST, 6, 1), description="Vorjahr", lines=[
            _line(_money_pid(db, cash.id), debit=10_000),
            _line(_pid(db, tenant.id, "member_fees"), credit=10_000),
        ]),
        db=db, user=admin,
    )
    ledger_routes.close_fiscal_year(last_year.public_id, db=db, user=admin)
    # Storno läge im abgeschlossenen Jahr (dasselbe Datum) → HX001
    with pytest.raises((HTTPException, DBAPIError)) as exc:
        routes.reverse_journal(entry.id, JournalReverse(reason="zu spät"), db=db, user=admin)
        _immediate(db)
    assert "fiscal_year_closed" in str(exc.value) or "HX001" in str(getattr(exc.value, "detail", exc.value))


def test_book_into_closed_year_blocked(db):
    tenant, cash, _bank, admin = _setup(db, "Journal Buchung Jahr zu", with_bank=False)
    fiscal_year_service.ensure_years(db, tenant.id, finance_book_service.ensure_default(db, tenant.id).id, upto=TODAY, since=date(LAST, 1, 1))
    last_year = db.scalar(select(FiscalYear).where(FiscalYear.tenant_id == tenant.id, FiscalYear.start_date == date(LAST, 1, 1)))
    ledger_routes.close_fiscal_year(last_year.public_id, db=db, user=admin)
    with pytest.raises((HTTPException, DBAPIError)):
        routes.create_journal(
            JournalCreate(entry_date=date(LAST, 6, 1), description="Rückdatiert", lines=[
                _line(_money_pid(db, cash.id), debit=10_000),
                _line(_pid(db, tenant.id, "member_fees"), credit=10_000),
            ]),
            db=db, user=admin,
        )


# ── Vorlagen ────────────────────────────────────────────────────────────────────


def test_templates_crud(db):
    tenant, cash, bank, admin = _setup(db, "Vorlagen")
    created = routes.create_template(
        JournalTemplateWrite(name="Umbuchung Bank → Kasse", lines=[
            JournalTemplateLine(account_id=_money_pid(db, cash.id), side="debit"),
            JournalTemplateLine(account_id=_money_pid(db, bank.id), side="credit"),
        ]),
        db=db, user=admin,
    )
    assert created.name == "Umbuchung Bank → Kasse" and len(created.lines) == 2
    listed = routes.list_templates(db=db, user=admin)
    assert [t.id for t in listed] == [created.id]
    routes.delete_template(created.id, db=db, user=admin)
    assert routes.list_templates(db=db, user=admin) == []


# ── Mandantentrennung ─────────────────────────────────────────────────────────


def test_foreign_account_not_found(db):
    tenant_a, cash_a, _bank, admin_a = _setup(db, "Mandant A", with_bank=False)
    tenant_b, cash_b, _bank_b, _admin_b = _setup(db, "Mandant B", with_bank=False)
    with pytest.raises(HTTPException) as exc:
        routes.create_journal(
            JournalCreate(entry_date=TODAY, description="Fremdes Konto", lines=[
                _line(_money_pid(db, cash_a.id), debit=10_000),
                _line(_money_pid(db, cash_b.id), credit=10_000),  # Konto des anderen Mandanten
            ]),
            db=db, user=admin_a,
        )
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "account_not_found"
