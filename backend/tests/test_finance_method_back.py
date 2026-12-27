"""Rückweg doppelte Buchhaltung -> Kassenbuch (1.19): Stichtag, Prüfliste, nichts umgebucht (Salden vor = nach),
Journal-Sperre ab dem Stichtag, Planung und Job, sicherer Organisationsschalter, Rechte und Mandant.

Qualitätsregel Finanzen: Hand-Nachrechnung der Salden, unabhängige Referenz (Saldo je Bilanzkonto direkt aus den Zeilen),
Hypothesis über zufällige Journalfolgen.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance_accounting as accounting_routes
from app.api.routes import finance_book as routes
from app.models.entities import FinanceBook, FiscalYear, LedgerAccount
from app.schemas.accounting import AccountingSettingsWrite
from app.schemas.finance_book import MethodBackRequest
from app.services import finance_method_back_service as svc
from app.services import fiscal_year_service, journal_service
from app.services.event_service import swiss_today
from tests.bank_setup import FEATURES, make_open_invoice, setup_book
from tests.factories import make_current_user

PERMS = frozenset({"finances.read", "finances.manage", "finances.close", "settings.manage", "participants.contact_details"})


def _admin(admin):
    return make_current_user(admin.current_tenant_id, role="admin", user_id=admin.user_id, features=FEATURES, permissions=PERMS)


def _acc(db, book_id: int, key: str):
    return db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == key))


def _journal(db, book, admin, on: date, lines: list[tuple[str, int, int]]):
    fiscal_year_service.ensure_years(db, book.tenant_id, book.id, upto=max(on, swiss_today()), since=on)
    return journal_service.create_journal(
        db, book.tenant_id, book.id, actor_user_id=admin.user_id, entry_date=on, description="Test", source="journal",
        lines=[SimpleNamespace(account_id=_acc(db, book.id, key).public_id, debit_rappen=d, credit_rappen=c, text=None, event_id=None)
               for key, d, c in lines],
    )


def _cash(db, bank, rappen: int, key: str, on: date | None = None):
    category = db.scalar(select(LedgerAccount.id).where(LedgerAccount.template_key == key, LedgerAccount.book_id == bank.book_id))
    db.execute(text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
                    "VALUES (:a, :x, 'Kasse', :d, :c)"), {"a": bank.id, "x": Decimal(rappen) / 100, "d": on or swiss_today(), "c": category})
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _fingerprint(db, book) -> tuple:
    """Unabhängige Referenz: alle Hauptbuch-Zeilen und Saldo je Konto direkt aus den Zeilen."""
    p = {"b": book.id}
    lines = tuple(db.execute(text("SELECT l.id, l.ledger_account_id, l.debit_rappen, l.credit_rappen, e.entry_date FROM ledger_line l "
                                  "JOIN ledger_entry e ON e.id = l.entry_id WHERE l.book_id = :b ORDER BY l.id"), p).all())
    balances = tuple(db.execute(text("SELECT ledger_account_id, sum(debit_rappen - credit_rappen) FROM ledger_line WHERE book_id = :b "
                                     "GROUP BY ledger_account_id ORDER BY 1"), p).all())
    years = tuple(db.execute(text("SELECT start_date, end_date, status FROM fiscal_year WHERE book_id = :b ORDER BY 1"), p).all())
    return lines, balances, years


def _close_before(db, book, admin, start: date) -> None:
    """Alle Geschäftsjahre vor ``start`` der Reihe nach abschliessen (vorzeitiger Abschluss ist erlaubt)."""
    for year in db.scalars(select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date < start,
                                                    FiscalYear.status == "open").order_by(FiscalYear.start_date)).all():
        fiscal_year_service.close_year(db, book.tenant_id, book.id, year.public_id, actor_user_id=admin.user_id, today=swiss_today())
    db.flush()


def _current_year(db, book) -> FiscalYear:
    today = swiss_today()
    fiscal_year_service.ensure_years(db, book.tenant_id, book.id, upto=today)
    return db.scalar(select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date <= today,
                                              FiscalYear.end_date >= today))


def test_immediate_switch_changes_nothing_and_locks_journal(db):
    tenant, bank, book, admin = setup_book(db, "MB Sofort")
    admin = _admin(admin)
    year = _current_year(db, book)
    _cash(db, bank, 12_345, "member_fees")  # Kassenbuch-Buchung: in beiden Methoden gleich
    # Vorjahr: doppelte Buchung, ausgeglichen (Abgrenzung gebildet und aufgelöst)
    last_year = year.start_date - timedelta(days=10)
    _journal(db, book, admin, last_year, [("prepaid_expenses", 5_000, 0), ("material", 0, 5_000)])
    _journal(db, book, admin, last_year, [("material", 5_000, 0), ("prepaid_expenses", 0, 5_000)])
    # Offenes Vorjahr blockiert (dort entstünden sonst wieder Bilanzsalden, Finanz-Review H2)
    state = routes.check_method_back(book_id=book.public_id, db=db, user=admin)
    assert not state.allowed and [b.code for b in state.blockers] == ["open_years"]
    _close_before(db, book, admin, year.start_date)
    before = _fingerprint(db, book)
    state = routes.check_method_back(book_id=book.public_id, db=db, user=admin)
    assert state.immediate and state.allowed and state.effective_from == year.start_date and state.blockers == []
    assert state.closed_years >= 1 and state.open_years_before == 0
    result = routes.request_method_back(book_id=book.public_id, payload=MethodBackRequest(understood=True), db=db, user=admin)
    assert result.immediate
    db.expire_all()
    fresh = db.get(FinanceBook, book.id)
    assert (fresh.method, fresh.cashbook_since) == ("cashbook", year.start_date)
    assert _fingerprint(db, fresh) == before  # Salden vor = nach, nichts umgebucht
    # Hand-Nachrechnung: Ertrag 123.45, Abgrenzung 0
    assert db.scalar(text("SELECT sum(credit_rappen - debit_rappen) FROM ledger_line WHERE book_id = :b AND ledger_account_id = :a"),
                     {"b": book.id, "a": _acc(db, book.id, "member_fees").id}) == 12_345
    assert db.scalar(text("SELECT coalesce(sum(debit_rappen - credit_rappen), 0) FROM ledger_line WHERE book_id = :b "
                          "AND ledger_account_id = :a"), {"b": book.id, "a": _acc(db, book.id, "prepaid_expenses").id}) == 0
    # Ab dem Stichtag keine Journalbuchung mehr (DB)
    nested = db.begin_nested()
    with pytest.raises(DBAPIError) as exc:
        _journal(db, fresh, admin, swiss_today(), [("prepaid_expenses", 100, 0), ("material", 0, 100)])
    assert "HX030" in str(exc.value)
    nested.rollback()
    # Auch ein wiedereröffnetes Vorjahr bekommt keine doppische Buchung mehr (Finanz-Review N1)
    prior = db.scalar(select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.end_date < year.start_date)
                      .order_by(FiscalYear.start_date.desc()).limit(1))
    fiscal_year_service.reopen_year(db, tenant.id, book.id, prior.public_id, actor_user_id=admin.user_id, reason="Test")
    db.flush()
    nested = db.begin_nested()
    with pytest.raises(DBAPIError) as exc:
        _journal(db, fresh, admin, last_year, [("material", 1_000, 0), ("accrued_liabilities", 0, 1_000)])
    assert "HX030" in str(exc.value)
    nested.rollback()
    # Stichtag eines Kassenbuchs ist fest
    nested = db.begin_nested()
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE finance_book SET cashbook_since = :d WHERE id = :b"), {"d": date(2100, 1, 1), "b": book.id})
    nested.rollback()
    # Kassenbuch-Buchungen laufen weiter
    _cash(db, bank, 500, "member_fees")
    assert svc.violations(db) == 0
    audit = db.execute(text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'finance_book.method_switched'"),
                       {"t": tenant.id}).scalar()
    assert audit == 1


def test_db_guard_refuses_switch_with_balance_or_invalid_date(db):
    """Der Buch-Schutz selbst (unabhängig vom Dienst): Saldo auf einem Bilanzkonto, Stichtag kein Jahresbeginn oder offenes
    Vorjahr -> keine Umstellung."""
    tenant, bank, book, admin = setup_book(db, "MB Schutz")
    admin = _admin(admin)
    year = _current_year(db, book)
    last = year.start_date - timedelta(days=5)
    _journal(db, book, admin, last, [("prepaid_expenses", 700, 0), ("material", 0, 700)])
    for since in (year.start_date, year.start_date + timedelta(days=1)):
        nested = db.begin_nested()
        with pytest.raises(DBAPIError):
            db.execute(text("UPDATE finance_book SET method = 'cashbook', cashbook_since = :d WHERE id = :b"), {"d": since, "b": book.id})
        nested.rollback()
    _journal(db, book, admin, last, [("material", 700, 0), ("prepaid_expenses", 0, 700)])
    nested = db.begin_nested()
    with pytest.raises(DBAPIError):  # Vorjahr noch offen
        db.execute(text("UPDATE finance_book SET method = 'cashbook', cashbook_since = :d WHERE id = :b"), {"d": year.start_date, "b": book.id})
    nested.rollback()
    _close_before(db, book, admin, year.start_date)
    db.execute(text("UPDATE finance_book SET method = 'cashbook', cashbook_since = :d WHERE id = :b"), {"d": year.start_date, "b": book.id})


def test_current_year_with_double_bookings_blocks(db):
    tenant, bank, book, admin = setup_book(db, "MB Laufend")
    admin = _admin(admin)
    year = _current_year(db, book)
    _close_before(db, book, admin, year.start_date)
    _journal(db, book, admin, swiss_today(), [("prepaid_expenses", 300, 0), ("material", 0, 300)])
    _journal(db, book, admin, swiss_today(), [("material", 300, 0), ("prepaid_expenses", 0, 300)])
    state = routes.check_method_back(book_id=book.public_id, db=db, user=admin)
    assert not state.immediate and not state.allowed and state.effective_from == year.end_date + timedelta(days=1)
    assert state.blockers[0].code == "year_started" and state.blockers[0].count == 2
    with pytest.raises(HTTPException) as exc:
        routes.request_method_back(book_id=book.public_id, payload=MethodBackRequest(understood=True), db=db, user=admin)
    assert exc.value.detail["code"] == "blocked" and db.get(FinanceBook, book.id).method == "double"


def test_double_era_invoice_frozen_after_switch(db):
    """Finanz-Review H1: eine bezahlte Rechnung aus der Doppel-Zeit lässt sich im Kassenbuch nicht mehr gutschreiben,
    stornieren oder neu bezahlen (sonst Ertrag doppelt / Debitoren offen). Hand: Ertrag 49.95 bleibt genau einmal."""
    from app.services import invoice_service

    tenant, bank, book, admin = setup_book(db, "MB Rechnung")
    admin = _admin(admin)
    year = _current_year(db, book)
    invoice = make_open_invoice(db, book, admin, amount_rappen=4_995, overdue_days=400)
    assert invoice.issue_date < year.start_date
    fiscal_year_service.ensure_years(db, tenant.id, book.id, upto=swiss_today(), since=invoice.issue_date)
    invoice_service.add_payment(db, invoice, actor_user_id=admin.user_id, amount_rappen=4_995, paid_on=invoice.issue_date,
                                finance_account_public_id=bank.public_id)
    db.flush()
    _close_before(db, book, admin, year.start_date)
    routes.request_method_back(book_id=book.public_id, payload=MethodBackRequest(understood=True), db=db, user=admin)
    income = _acc(db, book.id, "member_fees").id
    before = db.scalar(text("SELECT sum(credit_rappen - debit_rappen) FROM ledger_line WHERE book_id = :b AND ledger_account_id = :a"),
                       {"b": book.id, "a": income})
    assert before == 4_995
    db.refresh(invoice)
    with pytest.raises(invoice_service.InvoiceError) as exc:
        invoice_service.credit_invoice(db, invoice, actor_user_id=admin.user_id, amount_rappen=4_995, reason="Test")
    assert exc.value.code == "double_era_invoice"
    assert db.scalar(text("SELECT sum(credit_rappen - debit_rappen) FROM ledger_line WHERE book_id = :b AND ledger_account_id = :a"),
                     {"b": book.id, "a": income}) == 4_995


def test_blockers_open_invoice_and_balance(db):
    tenant, bank, book, admin = setup_book(db, "MB Prüfliste")
    admin = _admin(admin)
    year = _current_year(db, book)
    invoice = make_open_invoice(db, book, admin, amount_rappen=4_995)
    before = _fingerprint(db, book)
    state = svc.check(db, db.get(FinanceBook, book.id))
    codes = {b.code: b for b in state.blockers}
    assert codes["receivables"].count == 1 and codes["receivables"].amount_rappen == 4_995
    assert codes["receivables"].details == [invoice.number]
    # Debitoren-Saldo zeigt die generische Bilanzprüfung zusätzlich (Hand: 49.95 auf 114)
    assert codes["balances"].amount_rappen == 4_995 and any("114" in d for d in codes["balances"].details)
    assert not state.allowed and state.effective_from > year.start_date  # Rechnung = doppelte Buchung im laufenden Jahr
    with pytest.raises(HTTPException) as exc:
        routes.request_method_back(book_id=book.public_id, payload=MethodBackRequest(understood=True), db=db, user=admin)
    assert exc.value.status_code == 409 and exc.value.detail["code"] == "blocked"
    assert db.get(FinanceBook, book.id).method == "double" and _fingerprint(db, book) == before


def test_not_understood_rights_and_foreign_tenant(db):
    tenant, _bank, book, admin = setup_book(db, "MB Rechte")
    admin = _admin(admin)
    with pytest.raises(HTTPException) as exc:
        routes.request_method_back(book_id=book.public_id, payload=MethodBackRequest(understood=False), db=db, user=admin)
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "not_understood"
    no_close = make_current_user(tenant.id, role="admin", user_id=admin.user_id, features=FEATURES,
                                 permissions=PERMS - {"finances.close"})
    with pytest.raises(HTTPException) as exc:
        routes.check_method_back(book_id=book.public_id, db=db, user=no_close)
    assert exc.value.status_code == 403
    _other, _ob, _obook, other_admin = setup_book(db, "MB Fremd")
    for call in (lambda: routes.check_method_back(book_id=book.public_id, db=db, user=_admin(other_admin)),
                 lambda: routes.request_method_back(book_id=book.public_id, payload=MethodBackRequest(understood=True), db=db,
                                                    user=_admin(other_admin))):
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404
    assert db.get(FinanceBook, book.id).method == "double"


def test_org_switch_off_only_without_double_books(db):
    tenant, bank, book, admin = setup_book(db, "MB Schalter")
    admin = _admin(admin)
    with pytest.raises(HTTPException) as exc:
        accounting_routes.put_accounting_settings(AccountingSettingsWrite(enabled=False), db=db, user=admin)
    assert exc.value.detail["code"] == "books_double"
    assert db.get(FinanceBook, book.id).method == "double"
    routes.request_method_back(book_id=book.public_id, payload=MethodBackRequest(understood=True), db=db, user=admin)
    off = accounting_routes.put_accounting_settings(AccountingSettingsWrite(enabled=False), db=db, user=admin)
    assert off.enabled is False


def test_property_balance_blocker_matches_reference(db):
    """Zufällige Abgrenzungen (gebildet, teils aufgelöst): die Prüfliste blockiert genau dann, wenn ein Bilanzkonto
    ausser Geld/Eigenkapital einen Saldo hat - nachgerechnet direkt aus den Zeilen und von Hand aus den Zügen."""
    tenant, bank, book, admin = setup_book(db, "MB Eigenschaft")
    admin = _admin(admin)
    on = swiss_today()
    fiscal_year_service.ensure_years(db, book.tenant_id, book.id, upto=on)

    @settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.too_slow])
    @given(moves=st.lists(st.tuples(st.sampled_from(["prepaid_expenses", "accrued_liabilities"]), st.integers(1, 50_000),
                                    st.booleans()), min_size=1, max_size=6))
    def run(moves):
        nested = db.begin_nested()
        try:
            for key, amount, reverse in moves:
                counter = "material" if key == "prepaid_expenses" else "member_fees"
                lines = [(key, amount, 0), (counter, 0, amount)] if key == "prepaid_expenses" else [(counter, amount, 0), (key, 0, amount)]
                _journal(db, book, admin, on, lines)
                if reverse:
                    _journal(db, book, admin, on, [(account, credit, debit) for account, debit, credit in lines])
            reference = {int(a): int(b) for a, b in db.execute(text(
                "SELECT l.ledger_account_id, sum(l.debit_rappen - l.credit_rappen) FROM ledger_line l JOIN ledger_account a "
                "ON a.id = l.ledger_account_id WHERE l.book_id = :b AND a.kind IN ('asset', 'liability') AND a.is_group = false "
                "AND a.finance_account_id IS NULL GROUP BY 1"), {"b": book.id})}
            expected_open = sum(1 for v in reference.values() if v != 0)
            expected_sum = sum(abs(v) for v in reference.values())
            by_hand: dict[str, int] = {}
            for key, amount, reverse in moves:
                if not reverse:
                    by_hand[key] = by_hand.get(key, 0) + amount
            assert expected_sum == sum(by_hand.values()) and expected_open == len(by_hand)
            state = svc.check(db, db.get(FinanceBook, book.id))
            balances = next((b for b in state.blockers if b.code == "balances"), None)
            if expected_open:
                assert balances is not None and balances.count == expected_open and balances.amount_rappen == expected_sum
                assert not state.allowed
            else:
                assert balances is None
        finally:
            nested.rollback()

    run()




def test_unarchive_double_book_needs_accounting_on(db):
    """Security-Review M2: ein doppisches Buch lässt sich bei ausgeschalteter Buchhaltung nicht wieder aktivieren."""
    from app.services import finance_book_service

    tenant, bank, book, admin = setup_book(db, "MB Archiv")
    admin = _admin(admin)
    other = finance_book_service.create_book(db, tenant.id, name="Lager", method="double", chart="verein", currency=None,
                                             actor_user_id=admin.user_id)
    db.flush()
    finance_book_service.set_archived(db, tenant.id, other, archived=True, actor_user_id=admin.user_id)
    _close_before(db, book, admin, _current_year(db, book).start_date)
    routes.request_method_back(book_id=book.public_id, payload=MethodBackRequest(understood=True), db=db, user=admin)
    accounting_routes.put_accounting_settings(AccountingSettingsWrite(enabled=False), db=db, user=admin)
    with pytest.raises(finance_book_service.BookError) as exc:
        finance_book_service.set_archived(db, tenant.id, other, archived=False, actor_user_id=admin.user_id)
    assert exc.value.code == "accounting_disabled"


def test_consistency_job_reports_violation(db, monkeypatch):
    tenant, bank, book, admin = setup_book(db, "MB Lauf")
    admin = _admin(admin)
    assert svc.run_job.__name__ == "run_job"
    monkeypatch.setattr(db, "rollback", lambda: None)
    assert svc.run_job(db) == {"violations": 0}
    db.execute(text("ALTER TABLE ledger_entry DISABLE TRIGGER trg_ledger_entry_cashbook_guard"))
    try:
        year = _current_year(db, book)
        _close_before(db, book, admin, year.start_date)
        routes.request_method_back(book_id=book.public_id, payload=MethodBackRequest(understood=True), db=db, user=admin)
        _journal(db, db.get(FinanceBook, book.id), admin, swiss_today(), [("prepaid_expenses", 1, 0), ("material", 0, 1)])
    finally:
        db.execute(text("ALTER TABLE ledger_entry ENABLE TRIGGER trg_ledger_entry_cashbook_guard"))
    with pytest.raises(svc.MethodConsistencyError):
        svc.run_job(db)
