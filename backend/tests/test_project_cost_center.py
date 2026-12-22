"""Projekt als Kostenstelle (1.19 P3) - Qualitätsregel Finanzen.

- Golden: feste Rappen-Werte für Ist/Budget/Abweichung eines Projekts, von Hand nachgerechnet.
- Unabhängige Nachrechnung: Referenz direkt auf den Rohzeilen (``ledger_line`` + ``finance_transaction``), ohne
  Produktcode, mit der Regel «wirksames Projekt = Zeile vor Transaktion».
- Eine Quelle, keine Doppelzählung: Termin, Aufgabenpaket und Projekt gemischt (Kassenbuch und Journal); eine
  Buchung mit Termin UND Projekt zählt einmal, eine Buchung auf einen Termin des Projekts ohne Projekt zählt nicht
  (Hinweis), eine Zeile mit Termin eines anderen Projekts wird gemeldet.
- Budget = Termin-Budgets der Termine des Projekts (subsumierte Zeilen ausgeschlossen) + direktes Kostenziel.
- Buchungsliste: Summe = Ergebnis-Ist.
- Datenbank-Invarianten: Jahressperre (HX001), Journal (HX007), Mandant (HX003/FK), eine Quelle (HX003),
  Löschsperre (FK ohne SET NULL, 409 im Dienst).
- Routen: Rechte, Sicht aufs Projekt, fremde Mandanten (404), beendete Projekte, Audit.
- Tageslauf meldet, korrigiert nie.
"""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance as finance_routes
from app.api.routes import finance_accounting as acc_routes
from app.api.routes import finance_journal as journal_routes
from app.api.routes import finance_project_finances as pf_routes
from app.core.permissions import P
from app.models.entities import FinanceTransaction, LedgerAccount, LedgerEntry, LedgerLine, TaskPackage
from app.models.project_entities import Project, ProjectType
from app.schemas.accounting import AccountingSettingsWrite
from app.schemas.finance import FinanceTransactionCreate, FinanceTransactionReverse, FinanceTransactionUpdate
from app.schemas.journal import JournalCreate, JournalLineWrite
from app.services import (
    finance_book_service,
    fiscal_year_service,
    project_budget_service,
    project_finance_service,
    project_service,
)
from app.services.event_service import swiss_today
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    GRANDFATHERED_FEATURES,
    make_app_user,
    make_current_user,
    make_event,
    make_finance_account,
    make_tenant,
)

TODAY = swiss_today()
FEATURES = frozenset(DEFAULT_TEST_FEATURES | {"accounting", "projects"})


# ── Aufbau ───────────────────────────────────────────────────────────────


def _ensure_year(db, book):
    fiscal_year_service.ensure_years(db, book.tenant_id, book.id, upto=TODAY, since=TODAY)
    return db.scalar(
        select(fiscal_year_service.FiscalYear).where(
            fiscal_year_service.FiscalYear.book_id == book.id,
            fiscal_year_service.FiscalYear.start_date <= TODAY,
            fiscal_year_service.FiscalYear.end_date >= TODAY,
        )
    )


def make_project(db, tenant_id: int, title: str = "Sommerlager", *, budget_rappen: int | None = None, status: str = "active",
                 circle_id: int | None = None, classification: int = 1) -> Project:
    project_type = db.scalar(select(ProjectType).where(ProjectType.tenant_id == tenant_id).order_by(ProjectType.id).limit(1))
    project = Project(tenant_id=tenant_id, title=title, project_type_id=project_type.id, status=status,
                      budget_rappen=budget_rappen, circle_id=circle_id, classification=classification,
                      closed_at=(TODAY if status in ("closed", "cancelled") else None))
    db.add(project)
    db.flush()
    return project


def _setup(db, name="Projekt-Kostenstelle"):
    tenant = make_tenant(db, name, features=GRANDFATHERED_FEATURES + ("finance", "accounting", "projects", "invoicing"))
    admin = make_current_user(tenant.id, role="admin", user_id=make_app_user(db, email=f"admin-{uuid.uuid4().hex[:8]}@example.com",
                                                                          tenant_id=tenant.id, role_code="admin").id, features=FEATURES)
    cash = make_finance_account(db, tenant.id, "Kasse")
    bank = make_finance_account(db, tenant.id, "Bank")
    acc_routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    accounts = {
        row.template_key: row
        for row in db.scalars(select(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key.is_not(None)))
    }
    book = finance_book_service.ensure_default(db, tenant.id)
    year = _ensure_year(db, book)
    return tenant, admin, cash, bank, book, year, accounts


def _flush(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    db.flush()


def _tx(db, account, amount: str, category_id, *, project_id=None, event_id=None, task_package_id=None, on=None) -> int:
    tx_id = db.execute(
        text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id, project_id, event_id, task_package_id) "
            "VALUES (:a, :amount, 'pk', :on, :c, :p, :e, :tp) RETURNING id"
        ),
        {"a": account.id, "amount": Decimal(amount), "on": on or TODAY, "c": category_id, "p": project_id, "e": event_id,
         "tp": task_package_id},
    ).scalar_one()
    return tx_id


def _money(db, book, finance_account):
    return db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.finance_account_id == finance_account.id))


def _journal(db, admin, book, lines):
    from app.services import journal_service

    return journal_service.create_journal(
        db, book.tenant_id, book.id, actor_user_id=admin.user_id, entry_date=TODAY, description="Journal", source="journal", lines=lines,
    )


# ── Unabhängige Referenz (ohne Produktcode) ──────────────────────────────


def _ref(db, book, year, project_id):
    """(Ertrag-Ist, Aufwand-Ist, Anzahl Zeilen) des Projekts direkt aus den Rohzeilen."""
    rows = db.execute(
        text(
            """
            SELECT la.kind, ll.debit_rappen, ll.credit_rappen
              FROM ledger_line ll
              JOIN ledger_entry e ON e.id = ll.entry_id
              JOIN ledger_account la ON la.id = ll.ledger_account_id
              LEFT JOIN finance_transaction ft ON ft.id = e.finance_transaction_id
             WHERE ll.book_id = :book AND ll.currency = 'CHF' AND la.is_group = false
               AND la.kind IN ('income', 'expense')
               AND e.entry_date BETWEEN :start AND :end
               AND COALESCE(ll.project_id, ft.project_id) = :p
            """
        ),
        {"book": book.id, "start": year.start_date, "end": year.end_date, "p": project_id},
    ).all()
    income = sum(int(c) - int(d) for kind, d, c in rows if kind == "income")
    expense = sum(int(d) - int(c) for kind, d, c in rows if kind == "expense")
    return income, expense, len(rows)


def _raw_er(db, book, year, *, without_project=False):
    """Erfolgsrechnung (Ertrag, Aufwand) direkt aus den Rohzeilen, ohne Projekt-Gruppierung."""
    extra = "AND COALESCE(ll.project_id, ft.project_id) IS NULL" if without_project else ""
    row = db.execute(text(
        f"""
        SELECT COALESCE(sum(ll.credit_rappen - ll.debit_rappen) FILTER (WHERE la.kind = 'income'), 0),
               COALESCE(sum(ll.debit_rappen - ll.credit_rappen) FILTER (WHERE la.kind = 'expense'), 0)
          FROM ledger_line ll
          JOIN ledger_entry e ON e.id = ll.entry_id
          JOIN ledger_account la ON la.id = ll.ledger_account_id
          LEFT JOIN finance_transaction ft ON ft.id = e.finance_transaction_id
         WHERE ll.book_id = :book AND ll.currency = 'CHF' AND la.is_group = false
           AND e.entry_date BETWEEN :start AND :end {extra}
        """  # sql-ok: fester Zusatz aus diesem Test
    ), {"book": book.id, "start": year.start_date, "end": year.end_date}).one()
    return int(row[0]), int(row[1])


# ── Golden + Nachrechnung + keine Doppelzählung ───────────────────────────


def test_golden_mixed_cost_centers_no_double_count(db):
    _t, admin, cash, bank, book, year, accounts = _setup(db)
    lager = make_project(db, book.tenant_id, "Sommerlager", budget_rappen=50_000)
    andere = make_project(db, book.tenant_id, "Herbstlager")
    camp_day = make_event(db, book.tenant_id, "Lagertag", event_date=TODAY)
    camp_day.project_id = lager.id
    other_event = make_event(db, book.tenant_id, "Herbsttag", event_date=TODAY)
    other_event.project_id = andere.id
    free_event = make_event(db, book.tenant_id, "Ohne Projekt", event_date=TODAY)
    package = TaskPackage(tenant_id=book.tenant_id, name="Material")
    db.add(package)
    db.flush()

    # Zählt zum Sommerlager (project_id gesetzt), egal ob mit Termin/Aufgabenpaket:
    _tx(db, bank, "1200.00", accounts["member_fees"].id, project_id=lager.id, event_id=camp_day.id)            # Ertrag 120000
    _tx(db, bank, "-800.00", accounts["pfila_food"].id, project_id=lager.id, task_package_id=package.id)       # Aufwand 80000
    _tx(db, cash, "-120.50", accounts["material"].id, project_id=lager.id, event_id=free_event.id)             # Aufwand 12050
    _tx(db, cash, "10.25", accounts["material"].id, project_id=lager.id)                                        # Aufwand -1025 (Rückgabe)
    # Zählt NICHT: Termin des Projekts, aber ohne Projekt (Hinweis «ohne Projekt»)
    _tx(db, cash, "-300.00", accounts["material"].id, event_id=camp_day.id)
    # Zählt NICHT: anderes Projekt, auch nicht über den Termin des Sommerlagers (Hinweis «Konflikt»)
    _tx(db, cash, "-44.40", accounts["material"].id, project_id=andere.id, event_id=camp_day.id)
    # Zählt NICHT: Bilanz-Gegenkonto (Debitoren) - nur Ertrag/Aufwand bilden das Ist
    _tx(db, bank, "-99.00", accounts["receivables"].id, project_id=lager.id)
    # Journal: Aufwandzeile mit Projekt (zählt), Geldkonto-Zeile ohne Projekt (Bilanz, zählt nie)
    money = _money(db, book, cash)
    _journal(db, admin, book, [
        JournalLineWrite(account_id=accounts["material"].public_id, debit_rappen=30_000, credit_rappen=0, project_id=lager.public_id,
                         event_id=other_event.public_id),
        JournalLineWrite(account_id=money.public_id, debit_rappen=0, credit_rappen=30_000),
    ])
    _flush(db)

    result = project_finance_service.finances(db, book, year, lager)
    # Von Hand: Ertrag 120000; Aufwand 80000 + 12050 - 1025 + 30000 = 121025
    assert result.income_actual_rappen == 120_000
    assert result.expense_actual_rappen == 121_025
    assert result.result_actual_rappen == -1_025
    income, expense, count = _ref(db, book, year, lager.id)
    assert (result.income_actual_rappen, result.expense_actual_rappen) == (income, expense)
    assert result.line_count == count == 5
    # Kein Termin-Budget: Jahresbudget 0; das direkte Kostenziel (500.00) steht getrennt gegen den Aufwand aller Jahre
    assert (result.income_budget_rappen, result.expense_budget_rappen) == (0, 0)
    assert result.expense_remaining_rappen == -121_025
    assert result.income_deviation_rappen == 120_000
    assert result.direct_budget_rappen == 50_000
    assert result.direct_expense_actual_rappen == 121_025 and result.direct_remaining_rappen == 50_000 - 121_025
    # Hinweise: 1 Zeile ohne Projekt auf einem Termin des Projekts (-300.00 Aufwand), 2 Konflikte
    # (Journalzeile Sommerlager auf Herbst-Termin, Buchung Herbstlager auf Sommerlager-Termin)
    assert result.unassigned_line_count == 1
    assert result.unassigned_result_rappen == -30_000
    assert result.conflicting_line_count == 2

    # Gruppe 330 (Pfingstlager) rollt den Aufwand pfila_food auf
    by_number = {row.account.number: row for row in result.accounts}
    assert by_number["310"].actual_rappen == 12_050 - 1_025 + 30_000
    assert by_number["330"].account.is_group and by_number["330"].actual_rappen == 80_000

    # Summe der Projekte (Produktcode) + Zeilen ohne Projekt = Erfolgsrechnung (Rohsumme ohne Projekt-Gruppierung):
    # keine Zeile doppelt, keine verloren
    other = project_finance_service.finances(db, book, year, andere)
    assert other.expense_actual_rappen == 4_440
    raw_income, raw_expense = _raw_er(db, book, year)
    none_income, none_expense = _raw_er(db, book, year, without_project=True)
    assert result.income_actual_rappen + other.income_actual_rappen + none_income == raw_income
    assert result.expense_actual_rappen + other.expense_actual_rappen + none_expense == raw_expense

    # Buchungsliste: genau die Ist-Zeilen, Summe = Ergebnis
    items, has_more = project_finance_service.lines(db, book, year, lager, offset=0, limit=200)
    assert not has_more and len(items) == 5
    assert sum(item.signed_rappen for item in items) == result.result_actual_rappen
    page1, more = project_finance_service.lines(db, book, year, lager, offset=0, limit=2)
    page2, _ = project_finance_service.lines(db, book, year, lager, offset=2, limit=200)
    assert more and len(page1) == 2 and {i.line.id for i in page1}.isdisjoint({i.line.id for i in page2})
    assert len(page1) + len(page2) == 5

    # Termin-Achse bleibt unabhängig: das Ist des Termins «Lagertag» zählt weiter über event_id
    event_actual = project_budget_service.event_actuals(db, book, year, camp_day.id)
    assert event_actual[accounts["member_fees"].id] == 120_000
    assert event_actual[accounts["material"].id] == 30_000 + 4_440


def test_budget_from_event_budgets_plus_direct_each_once(db):
    _t, admin, cash, bank, book, year, accounts = _setup(db)
    lager = make_project(db, book.tenant_id, "Sommerlager", budget_rappen=10_000)
    day1 = make_event(db, book.tenant_id, "Tag 1", event_date=TODAY)
    day2 = make_event(db, book.tenant_id, "Tag 2", event_date=TODAY)
    outside = make_event(db, book.tenant_id, "Fremd", event_date=TODAY)
    day1.project_id = lager.id
    day2.project_id = lager.id
    db.flush()
    b1 = project_budget_service.ensure_project_budget(db, book.tenant_id, book.id, year.id, day1.id, actor_user_id=admin.user_id)
    # Gruppe 330 budgetiert UND ein Konto darunter: das Konto ist subsumiert (zählt nicht doppelt)
    project_budget_service.set_line(db, b1, accounts["exp_pentecost_camp"].public_id, amount_rappen=100_000, note=None, actor_user_id=None)
    project_budget_service.set_line(db, b1, accounts["pfila_food"].public_id, amount_rappen=40_000, note=None, actor_user_id=None)
    project_budget_service.set_line(db, b1, accounts["member_fees"].public_id, amount_rappen=150_000, note=None, actor_user_id=None)
    b2 = project_budget_service.ensure_project_budget(db, book.tenant_id, book.id, year.id, day2.id, actor_user_id=admin.user_id)
    project_budget_service.set_line(db, b2, accounts["material"].public_id, amount_rappen=25_000, note=None, actor_user_id=None)
    project_budget_service.set_line(db, b2, accounts["pfila_food"].public_id, amount_rappen=5_000, note=None, actor_user_id=None)
    # Budget eines Termins ohne dieses Projekt: zählt nicht
    b3 = project_budget_service.ensure_project_budget(db, book.tenant_id, book.id, year.id, outside.id, actor_user_id=admin.user_id)
    project_budget_service.set_line(db, b3, accounts["material"].public_id, amount_rappen=999_900, note=None, actor_user_id=None)
    db.flush()

    result = project_finance_service.finances(db, book, year, lager)
    # Von Hand: Ertrag 150000; Aufwand Tag 1: 100000 (40000 subsumiert) + Tag 2: 25000 + 5000; direkt 10000 getrennt
    assert result.income_budget_rappen == 150_000
    assert result.expense_budget_rappen == 100_000 + 30_000
    assert result.direct_budget_rappen == 10_000 and result.direct_remaining_rappen == 10_000
    assert sorted(p.event_id for p in result.event_budgets) == sorted([day1.id, day2.id])
    # Je Termin dieselben Summen wie die Termin-Budgetrechnung
    for part in result.event_budgets:
        comp = project_budget_service.comparison(db, book, year, part.event_id)
        assert (part.income_budget_rappen, part.expense_budget_rappen) == (comp.income_budget_rappen, comp.expense_budget_rappen)
    by_number = {row.account.number: row for row in result.accounts}
    # Budget je Konto: nicht subsumierte Zeilen beider Termin-Budgets; je Art ergeben die Zeilen genau die Summen
    assert by_number[accounts["pfila_food"].number].budget_rappen == 5_000
    assert by_number[accounts["exp_pentecost_camp"].number].budget_rappen == 100_000
    assert by_number[accounts["material"].number].budget_rappen == 25_000
    for kind, total in (("income", result.income_budget_rappen), ("expense", result.expense_budget_rappen)):
        assert sum(row.budget_rappen or 0 for row in result.accounts if row.account.kind == kind) == total


def test_reversal_keeps_project_and_nets_to_zero(db):
    tenant, admin, cash, _bank, book, year, accounts = _setup(db)
    lager = make_project(db, tenant.id)
    created = finance_routes.create_transaction(
        cash.public_id,
        FinanceTransactionCreate(amount=Decimal("-250.00"), description="Zelt", transaction_date=TODAY,
                                 category_id=accounts["material"].public_id, project_id=lager.public_id),
        db=db, user=admin,
    )
    assert created.project_id == lager.public_id and created.project_title == "Sommerlager"
    assert project_finance_service.finances(db, book, year, lager).expense_actual_rappen == 25_000
    reversal = finance_routes.reverse_transaction(created.id, FinanceTransactionReverse(reason="falsch"), db=db, user=admin)
    assert reversal.project_id == lager.public_id
    _flush(db)
    result = project_finance_service.finances(db, book, year, lager)
    assert result.expense_actual_rappen == 0 == _ref(db, book, year, lager.id)[1]
    assert result.line_count == 2


# ── Datenbank-Invarianten ────────────────────────────────────────────────


def _rejects(db, sql, params, code):
    connection = db.connection()
    connection.execute(text("SAVEPOINT p3_check"))
    with pytest.raises(DBAPIError) as caught:
        connection.execute(text(sql), params)
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    connection.execute(text("ROLLBACK TO SAVEPOINT p3_check"))
    assert code in str(caught.value), str(caught.value)


def test_db_guard_closed_year_and_journal(db):
    tenant, admin, cash, _bank, book, year, accounts = _setup(db)
    lager = make_project(db, tenant.id)
    tx_id = _tx(db, cash, "-10.00", accounts["material"].id)
    # Offenes Jahr: reine Verknüpfungsänderung erlaubt
    db.execute(text("UPDATE finance_transaction SET project_id = :p WHERE id = :t"), {"p": lager.id, "t": tx_id})
    entry = _journal(db, admin, book, [
        JournalLineWrite(account_id=accounts["material"].public_id, debit_rappen=500, credit_rappen=0, project_id=lager.public_id),
        JournalLineWrite(account_id=_money(db, book, cash).public_id, debit_rappen=0, credit_rappen=500, project_id=lager.public_id),
    ])
    _flush(db)
    journal_tx = db.scalar(select(FinanceTransaction.id).where(FinanceTransaction.journal_entry_id == entry.id))
    assert db.scalar(select(FinanceTransaction.project_id).where(FinanceTransaction.id == journal_tx)) == lager.id
    # Journal-Geldbuchung: Projekt nie direkt ändern (HX007)
    _rejects(db, "UPDATE finance_transaction SET project_id = NULL WHERE id = :t", {"t": journal_tx}, "finance_tx_journal_locked")
    # Abgeschlossenes Jahr: Projekt unveränderlich (HX001), auch an der Journalzeile
    fiscal_year_service.close_year(db, tenant.id, book.id, year.public_id, actor_user_id=admin.user_id, today=TODAY)
    db.flush()
    _rejects(db, "UPDATE finance_transaction SET project_id = NULL WHERE id = :t", {"t": tx_id}, "fiscal_year_closed")
    _rejects(db, "UPDATE ledger_line SET project_id = NULL WHERE entry_id = :e", {"e": entry.id}, "fiscal_year_closed")


def test_db_invariants_tenant_and_single_source(db):
    tenant, admin, cash, _bank, book, _year, accounts = _setup(db, "P3 A")
    foreign_tenant = make_tenant(db, "P3 B", features=GRANDFATHERED_FEATURES + ("projects",))
    foreign = make_project(db, foreign_tenant.id, "Fremd")
    mine = make_project(db, tenant.id)
    # Fremdes Projekt an einer einfachen Buchung: HX003 (Mandant über das Konto)
    _rejects(db, "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, project_id) "
                 "VALUES (:a, -1, 'x', :on, :p)", {"a": cash.id, "on": TODAY, "p": foreign.id}, "finance_tx_project_tenant")
    tx_id = _tx(db, cash, "-1.00", accounts["material"].id)
    _rejects(db, "UPDATE finance_transaction SET project_id = :p WHERE id = :t", {"p": foreign.id, "t": tx_id}, "finance_tx_project_tenant")
    _flush(db)
    # Projekt an der Spiegelzeile einer einfachen Buchung: HX003 (eine Quelle)
    line_id = db.scalar(select(LedgerLine.id).join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
                        .where(LedgerEntry.finance_transaction_id == tx_id).limit(1))
    _rejects(db, "UPDATE ledger_line SET project_id = :p WHERE id = :l", {"p": mine.id, "l": line_id}, "ledger_line_project_on_simple_booking")
    # Fremdes Projekt an einer Journalzeile: zusammengesetzter FK
    entry_id = db.execute(text("INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) "
                               "VALUES (:t, :b, :on, 'j', 'journal') RETURNING id"), {"t": tenant.id, "b": book.id, "on": TODAY}).scalar_one()
    _rejects(db, "INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency, project_id) "
                 "VALUES (:t, :b, :e, :a, 1, 0, 'CHF', :p)",
             {"t": tenant.id, "b": book.id, "e": entry_id, "a": accounts["material"].id, "p": foreign.id}, "fk_ledger_line_project")
    # Rechnung und Rechnungszeile an fremdes Projekt: zusammengesetzter FK
    invoice = _draft_invoice(db, tenant, admin, book, accounts, project_id=None)
    _rejects(db, "UPDATE invoice SET project_id = :p WHERE id = :i", {"p": foreign.id, "i": invoice.id}, "fk_invoice_project")
    _rejects(db, "UPDATE invoice_line SET project_id = :p WHERE invoice_id = :i", {"p": foreign.id, "i": invoice.id}, "fk_invoice_line_project")
    db.execute(text("UPDATE invoice SET project_id = :p WHERE id = :i"), {"p": mine.id, "i": invoice.id})


def _draft_invoice(db, tenant, admin, book, accounts, *, project_id, amount=25_000):
    from app.models import TenantOrganizationDetails
    from app.services import invoice_service

    if not book.qr_iban:
        book.qr_iban = "CH4431999123000889012"
        db.add(TenantOrganizationDetails(tenant_id=tenant.id, street="Rue du Lac", house_number="12", postal_code="2501",
                                         city="Biel", country="CH", iban="CH4431999123000889012", bank_name="Testbank"))
        db.flush()
    invoice = invoice_service.create_draft(
        db, tenant_id=tenant.id, book_id=book.id, actor_user_id=admin.user_id, recipient_user_public_id=None,
        third_party={"name": "Pia Dritt", "street": "Gasse", "building_number": "2", "postal_code": "9400", "town": "Rorschach", "country": "CH"},
        currency="CHF", message=None, event_public_id=None, project_id=project_id,
        line_inputs=[{"description": "Lagerbeitrag", "quantity": 1, "unit_rappen": amount, "income_account_id": accounts["member_fees"].public_id}],
    )
    db.flush()
    return invoice


def test_project_with_bookings_cannot_be_deleted(db):
    tenant, admin, cash, _bank, _book, _year, accounts = _setup(db)
    lager = make_project(db, tenant.id)
    _tx(db, cash, "-5.00", accounts["material"].id, project_id=lager.id)
    _flush(db)
    assert project_service.references(db, lager)["finance"] == 1
    manager = make_current_user(tenant.id, role="admin", features=FEATURES)
    with pytest.raises(project_service.ProjectError):
        project_service.delete_project(db, manager, lager)
    _rejects(db, "DELETE FROM project WHERE id = :p", {"p": lager.id}, "finance_transaction")


# ── Routen: Rechte, Sicht, Mandant ────────────────────────────────────────


_DB = {}


def _person(tenant_id, permissions, *, features=FEATURES, max_classification=None):
    """CurrentUser mit echtem Konto (Audit-Fremdschlüssel)."""
    user = make_app_user(_DB["db"], email=f"p3-{uuid.uuid4().hex[:10]}@example.com", tenant_id=tenant_id, role_code="reader")
    return make_current_user(tenant_id, user_id=user.id, permissions=frozenset(permissions), features=features,
                             max_classification=max_classification)


@pytest.fixture(autouse=True)
def _bind_db(db):
    _DB["db"] = db
    yield
    _DB.clear()


def _kassier(tenant_id, *, projects=True):
    permissions = {P.FINANCES_READ.value, P.FINANCES_MANAGE.value}
    if projects:
        permissions.add(P.PROJECTS_READ.value)
    return _person(tenant_id, permissions)


def _create(db, user, account, project_id, **extra):
    return finance_routes.create_transaction(
        account.public_id,
        FinanceTransactionCreate(amount=Decimal("-12.00"), description="Material", transaction_date=TODAY, project_id=project_id, **extra),
        db=db, user=user,
    )


def test_booking_route_resolves_only_visible_open_projects(db):
    tenant, admin, cash, _bank, book, year, accounts = _setup(db, "P3 Routen")
    other_tenant = make_tenant(db, "P3 Routen fremd", features=GRANDFATHERED_FEATURES + ("projects",))
    foreign = make_project(db, other_tenant.id, "Fremd")
    lager = make_project(db, tenant.id)
    closed = make_project(db, tenant.id, "Alt", status="closed")
    secret = make_project(db, tenant.id, "Geheim", classification=2)
    kassier = _kassier(tenant.id)
    for bad in (foreign.public_id, uuid.uuid4(), closed.public_id):
        with pytest.raises(HTTPException) as denied:
            _create(db, kassier, cash, bad)
        assert denied.value.status_code == 404
    # Vertrauliches Projekt über der Stufe der Person: wie unbekannt
    low = _person(tenant.id, _kassier(tenant.id).permissions, max_classification=1)
    with pytest.raises(HTTPException) as hidden:
        _create(db, low, cash, secret.public_id)
    assert hidden.value.status_code == 404
    # Ohne projects.read: kein Projekt wählbar
    with pytest.raises(HTTPException) as no_right:
        _create(db, _kassier(tenant.id, projects=False), cash, lager.public_id)
    assert no_right.value.status_code == 404
    # Ohne Feature: ebenso
    no_feature = _person(tenant.id, _kassier(tenant.id).permissions, features=frozenset(DEFAULT_TEST_FEATURES))
    with pytest.raises(HTTPException):
        _create(db, no_feature, cash, lager.public_id)

    created = _create(db, kassier, cash, lager.public_id)
    assert created.project_id == lager.public_id and created.project_number == lager.number
    audit = db.execute(text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'finance_transaction.created' "
                            "ORDER BY id DESC LIMIT 1"), {"t": tenant.id}).scalar_one()
    assert audit["project_id"] == str(lager.public_id)
    # Ohne Projekt-Sicht: ID bleibt, Titel nicht
    blind = finance_routes.list_transactions(cash.public_id, skip=0, limit=50, year=None, fiscal_year_id=None, event_id=None,
                                             project_id=None, db=db, user=_kassier(tenant.id, projects=False))
    row = next(item for item in blind if item.id == created.id)
    assert row.project_id == lager.public_id and row.project_title is None
    # Filter «Projekt» in der Kasse
    filtered = finance_routes.list_transactions(cash.public_id, skip=0, limit=50, year=None, fiscal_year_id=None, event_id=None,
                                                project_id=lager.public_id, db=db, user=kassier)
    assert [item.id for item in filtered] == [created.id]

    # Projekt nachträglich abschliessen: das bisherige Projekt bleibt beim Speichern erlaubt, lösen geht
    lager.status = "closed"
    lager.closed_at = TODAY
    db.flush()
    kept = finance_routes.update_transaction(created.id, FinanceTransactionUpdate(description="Material 2", project_id=lager.public_id),
                                             db=db, user=kassier)
    assert kept.project_id == lager.public_id
    cleared = finance_routes.update_transaction(created.id, FinanceTransactionUpdate(project_id=None), db=db, user=kassier)
    assert cleared.project_id is None
    with pytest.raises(HTTPException):
        finance_routes.update_transaction(created.id, FinanceTransactionUpdate(project_id=lager.public_id), db=db, user=kassier)


def test_project_options_and_event_suggestion(db):
    tenant, admin, cash, _bank, _book, _year, _accounts = _setup(db, "P3 Optionen")
    lager = make_project(db, tenant.id, "Sommerlager")
    make_project(db, tenant.id, "Abgeschlossen", status="closed")
    event = make_event(db, tenant.id, "Lagertag", event_date=TODAY)
    event.project_id = lager.id
    db.flush()
    kassier = _person(tenant.id, frozenset(
        {P.FINANCES_READ.value, P.FINANCES_MANAGE.value, P.PROJECTS_READ.value, P.MEETINGS_READ.value}))
    options = finance_routes.list_project_options(q=None, limit=30, project_id=None, db=db, user=kassier)
    assert [o.title for o in options] == ["Sommerlager"]
    assert [o.title for o in finance_routes.list_project_options(q=str(lager.number), limit=30, project_id=None, db=db, user=kassier)] == ["Sommerlager"]
    assert finance_routes.list_project_options(q=None, limit=30, project_id=uuid.uuid4(), db=db, user=kassier) == []
    events = finance_routes.list_event_options(q="Lagertag", limit=30, event_id=None, db=db, user=kassier)
    assert events[0].project_id == lager.public_id
    # Ohne Projekt-Sicht kein Vorschlag (keine Leckage)
    blind = _person(tenant.id, frozenset({P.FINANCES_READ.value, P.MEETINGS_READ.value}))
    assert finance_routes.list_event_options(q="Lagertag", limit=30, event_id=None, db=db, user=blind)[0].project_id is None
    assert finance_routes.list_project_options(q=None, limit=30, project_id=None, db=db, user=blind) == []


def test_financials_route_rights_visibility_and_tenant(db):
    tenant, admin, cash, _bank, book, year, accounts = _setup(db, "P3 Rechnung")
    lager = make_project(db, tenant.id, budget_rappen=1_000)
    _tx(db, cash, "-7.35", accounts["material"].id, project_id=lager.id)
    _flush(db)
    reader = _person(tenant.id, frozenset({P.FINANCES_READ.value, P.PROJECTS_READ.value}))
    body = pf_routes.read_project_finances(lager.public_id, book=None, fiscal_year=None, db=db, user=reader)
    assert body.expense_actual_rappen == 735 and body.expense_budget_rappen == 0
    assert body.direct_budget_rappen == 1_000 and body.direct_expense_actual_rappen == 735 and body.direct_remaining_rappen == 265
    page = pf_routes.list_project_lines(lager.public_id, book=None, fiscal_year=None, offset=0, limit=50, db=db, user=reader)
    assert sum(item.signed_rappen for item in page.items) == body.result_actual_rappen == -735
    # Ohne finances.read: 403; ohne Projekt-Sicht: 404; fremder Mandant: 404; fremdes Buch: 404
    with pytest.raises(HTTPException) as no_finance:
        pf_routes.read_project_finances(lager.public_id, book=None, fiscal_year=None, db=db,
                                        user=_person(tenant.id, frozenset({P.PROJECTS_READ.value})))
    assert no_finance.value.status_code == 403
    with pytest.raises(HTTPException) as no_project:
        pf_routes.read_project_finances(lager.public_id, book=None, fiscal_year=None, db=db,
                                        user=_person(tenant.id, frozenset({P.FINANCES_READ.value})))
    assert no_project.value.status_code == 404
    other = make_tenant(db, "P3 Rechnung fremd", features=GRANDFATHERED_FEATURES + ("finance", "projects"))
    outsider = _person(other.id, frozenset({P.FINANCES_READ.value, P.PROJECTS_READ.value}))
    for call in (pf_routes.read_project_finances, ):
        with pytest.raises(HTTPException) as foreign:
            call(lager.public_id, book=None, fiscal_year=None, db=db, user=outsider)
        assert foreign.value.status_code == 404
    with pytest.raises(HTTPException) as foreign_lines:
        pf_routes.list_project_lines(lager.public_id, book=None, fiscal_year=None, offset=0, limit=50, db=db, user=outsider)
    assert foreign_lines.value.status_code == 404
    other_book = finance_book_service.ensure_default(db, other.id)
    with pytest.raises(HTTPException) as foreign_book:
        pf_routes.read_project_finances(lager.public_id, book=other_book.public_id, fiscal_year=None, db=db, user=reader)
    assert foreign_book.value.status_code == 404


def test_journal_route_rejects_invisible_project(db):
    tenant, admin, cash, _bank, book, year, accounts = _setup(db, "P3 Journal")
    other = make_tenant(db, "P3 Journal fremd", features=GRANDFATHERED_FEATURES + ("projects",))
    foreign = make_project(db, other.id)
    lager = make_project(db, tenant.id)
    money = _money(db, book, cash)

    def payload(project_id):
        return JournalCreate(entry_date=TODAY, description="Lagermaterial", source="journal", lines=[
            JournalLineWrite(account_id=accounts["material"].public_id, debit_rappen=1_000, credit_rappen=0, project_id=project_id),
            JournalLineWrite(account_id=money.public_id, debit_rappen=0, credit_rappen=1_000),
        ])

    with pytest.raises(HTTPException) as denied:
        journal_routes.create_journal(payload(foreign.public_id), book=None, db=db, user=admin)
    assert denied.value.status_code == 422
    entry = journal_routes.create_journal(payload(lager.public_id), book=None, db=db, user=admin)
    assert [line.project_title for line in entry.lines] == ["Sommerlager", None]
    assert project_finance_service.finances(db, book, year, lager).expense_actual_rappen == 1_000


# ── Rechnung ─────────────────────────────────────────────────────────────


@pytest.mark.serial
def test_invoice_project_flows_into_bookings_and_freezes(db):
    from app.services import invoice_service

    tenant, admin, cash, bank, book, year, accounts = _setup(db, "P3 Rechnung Fluss")
    lager = make_project(db, tenant.id)
    invoice = _draft_invoice(db, tenant, admin, book, accounts, project_id=lager.id)
    invoice_service.issue_invoice(db, invoice, actor_user_id=admin.user_id, issue_date=TODAY)
    db.flush()
    _flush(db)
    result = project_finance_service.finances(db, book, year, lager)
    assert result.income_actual_rappen == 25_000 == _ref(db, book, year, lager.id)[0]
    _rejects(db, "UPDATE invoice SET project_id = NULL WHERE id = :i", {"i": invoice.id}, "invoice_immutable")


# ── Tageslauf ────────────────────────────────────────────────────────────


def test_consistency_job_reports_and_never_corrects(db):
    tenant, admin, cash, _bank, book, _year, accounts = _setup(db, "P3 Tageslauf")
    lager = make_project(db, tenant.id)
    andere = make_project(db, tenant.id, "Anderes")
    event = make_event(db, tenant.id, "Tag", event_date=TODAY)
    event.project_id = andere.id
    tx_id = _tx(db, cash, "-3.00", accounts["material"].id, project_id=lager.id, event_id=event.id)
    _flush(db)
    check = project_finance_service.check_tenant(db, tenant.id)
    assert check.integrity_failures == 0 and check.event_other_project == 2  # beide Zeilen der Buchung
    # Verletzung von aussen (Trigger umgangen): gemeldet, nicht korrigiert
    line_id = db.scalar(select(LedgerLine.id).join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
                        .where(LedgerEntry.finance_transaction_id == tx_id).limit(1))
    db.execute(text("SET LOCAL session_replication_role = replica"))
    db.execute(text("UPDATE ledger_line SET project_id = :p WHERE id = :l"), {"p": andere.id, "l": line_id})
    db.execute(text("SET LOCAL session_replication_role = origin"))
    check = project_finance_service.check_tenant(db, tenant.id)
    assert check.line_on_simple_booking == 1 and check.integrity_failures == 1
    assert db.scalar(select(LedgerLine.project_id).where(LedgerLine.id == line_id)) == andere.id


# ── Export / Import / Klon ───────────────────────────────────────────────


def test_export_import_clone_map_booking_project(db):
    from app.models import Tenant
    from app.services import tenant_clone_service as clone
    from app.services.tenant_export_service import TenantExportService
    from app.services.tenant_import_service import TenantImportService

    tenant, _admin, cash, _bank, _book, _year, accounts = _setup(db, "P3 Export")
    lager = make_project(db, tenant.id)
    tx_id = _tx(db, cash, "-9.90", accounts["material"].id, project_id=lager.id)
    _flush(db)
    tx = db.get(FinanceTransaction, tx_id)
    exported = TenantExportService()._row(tx, "finance_transaction")
    assert exported["project_id"] == lager.id

    # Import: nur über die Zuordnung dieses Imports, nie die ID aus dem Archiv
    service = TenantImportService.__new__(TenantImportService)
    service.db = db
    service._project_map = {lager.id: 777}
    archived = {key: value for key, value in exported.items() if key != "public_id"}
    row = service._build(FinanceTransaction, {**archived, "account_id": cash.id}, {"account_id": cash.id})
    assert row.project_id == 777
    service._project_map = {}
    assert service._build(FinanceTransaction, {**archived, "account_id": cash.id}, {"account_id": cash.id}).project_id is None

    # Klon: auf das kopierte Projekt umgeschlüsselt, ohne Zuordnung leer
    target = Tenant(name="P3 Klon")
    db.add(target)
    db.flush()
    copied_project = make_project(db, target.id, "Sommerlager Kopie")
    token = clone._PROJECT_MAP.set({lager.id: copied_project.id})
    try:
        assert clone._copy_row(tx).project_id == copied_project.id
    finally:
        clone._PROJECT_MAP.reset(token)
    assert clone._copy_row(tx).project_id is None


def test_consistency_detects_foreign_project_under_tenant_scope_and_job_fails(db):
    """Security-Review P3: ein Projekt eines anderen Mandanten an einer Buchung (Trigger umgangen) fällt auch unter
    der Mandanten-Bindung auf; der Lauf schlägt fehl und ändert nichts."""
    from app.core.tenant_scope import tenant_scope

    tenant, admin, cash, _bank, _book, _year, accounts = _setup(db, "P3 Fremdprojekt")
    other = make_tenant(db, "P3 Fremdprojekt B", features=GRANDFATHERED_FEATURES + ("projects",))
    foreign = make_project(db, other.id)
    tx_id = _tx(db, cash, "-2.00", accounts["material"].id)
    _flush(db)
    db.execute(text("SET LOCAL session_replication_role = replica"))
    db.execute(text("UPDATE finance_transaction SET project_id = :p WHERE id = :t"), {"p": foreign.id, "t": tx_id})
    db.execute(text("SET LOCAL session_replication_role = origin"))
    with tenant_scope(db, tenant.id):
        check = project_finance_service.check_tenant(db, tenant.id)
    assert check.foreign_project == 1 and check.integrity_failures == 1
    assert db.scalar(select(FinanceTransaction.project_id).where(FinanceTransaction.id == tx_id)) == foreign.id


def test_financials_need_accounting_and_hide_invisible_event_budgets(db):
    tenant, admin, cash, _bank, book, year, accounts = _setup(db, "P3 Sicht Budget")
    lager = make_project(db, tenant.id)
    visible = make_event(db, tenant.id, "Offen", event_date=TODAY)
    hidden = make_event(db, tenant.id, "Geheim", event_date=TODAY)
    hidden.classification = 2
    for event in (visible, hidden):
        event.project_id = lager.id
    db.flush()
    for event, amount in ((visible, 1_000), (hidden, 2_000)):
        budget = project_budget_service.ensure_project_budget(db, tenant.id, book.id, year.id, event.id, actor_user_id=None)
        project_budget_service.set_line(db, budget, accounts["material"].public_id, amount_rappen=amount, note=None, actor_user_id=None)
    db.flush()
    reader = _person(tenant.id, {P.FINANCES_READ.value, P.PROJECTS_READ.value, P.MEETINGS_READ.value}, max_classification=1)
    body = pf_routes.read_project_finances(lager.public_id, book=None, fiscal_year=None, db=db, user=reader)
    assert [b.event_title for b in body.event_budgets] == ["Offen"] and body.hidden_event_budget_count == 1
    assert body.expense_budget_rappen == 3_000  # Summe unabhängig vom Betrachter
    no_accounting = _person(tenant.id, {P.FINANCES_READ.value, P.PROJECTS_READ.value}, features=frozenset(DEFAULT_TEST_FEATURES | {"projects"}))
    for call in (pf_routes.read_project_finances,):
        with pytest.raises(HTTPException) as denied:
            call(lager.public_id, book=None, fiscal_year=None, db=db, user=no_accounting)
        assert denied.value.status_code == 403
    with pytest.raises(HTTPException) as denied_lines:
        pf_routes.list_project_lines(lager.public_id, book=None, fiscal_year=None, offset=0, limit=50, db=db, user=no_accounting)
    assert denied_lines.value.status_code == 403


def test_scoping_other_year_other_book_and_closed_year(db):
    """Filter Geschäftsjahr, Buch und Währung: Buchungen ausserhalb zählen nicht zum Jahres-Ist, aber zum
    direkten Kostenziel (alle Jahre dieses Buchs); ein abgeschlossenes Vorjahr bleibt gezählt und gesperrt."""
    from datetime import timedelta

    tenant, admin, cash, _bank, book, year, accounts = _setup(db, "P3 Bereiche")
    lager = make_project(db, tenant.id, budget_rappen=100_000)
    last_year_day = year.start_date - timedelta(days=1)
    fiscal_year_service.ensure_years(db, tenant.id, book.id, upto=TODAY, since=last_year_day)
    _tx(db, cash, "-40.00", accounts["material"].id, project_id=lager.id, on=last_year_day)
    _tx(db, cash, "-10.00", accounts["material"].id, project_id=lager.id)
    # Zweites Buch (gleiche Organisation): eigene Zeilen, zählen dort und nicht hier
    from app.services import ledger_service

    second = finance_book_service.create_book(db, tenant.id, name="Lagerkasse", method="cashbook", chart=None, currency="CHF",
                                              actor_user_id=None)
    ledger_service.ensure_chart(db, second.id)
    second_cash = make_finance_account(db, tenant.id, "Lagerkasse", book_id=second.id)
    _tx(db, second_cash, "-7.00", None, project_id=lager.id)  # «Übrige Ausgaben» im zweiten Buch
    _flush(db)
    previous = db.scalar(select(fiscal_year_service.FiscalYear).where(
        fiscal_year_service.FiscalYear.book_id == book.id, fiscal_year_service.FiscalYear.end_date == last_year_day))
    fiscal_year_service.close_year(db, tenant.id, book.id, previous.public_id, actor_user_id=admin.user_id, today=TODAY)
    db.flush()
    current = project_finance_service.finances(db, book, year, lager)
    assert current.expense_actual_rappen == 1_000 == _ref(db, book, year, lager.id)[1]
    earlier = project_finance_service.finances(db, book, previous, lager)
    assert earlier.expense_actual_rappen == 4_000 and earlier.fiscal_year.status == "closed"
    assert current.direct_expense_actual_rappen == 5_000 and current.direct_remaining_rappen == 95_000
    other_year = _ensure_year(db, second)
    assert project_finance_service.finances(db, second, other_year, lager).expense_actual_rappen == 700


def test_reversal_invariant_and_bank_undo_keep_project(db):
    """Storno trägt immer das Projekt des Originals (DB-Invariante), auch der Storno aus dem Bankabgleich; das Projekt
    einer stornierten Buchung ist fest."""
    from app.services import bank_statement_service

    tenant, admin, cash, _bank, book, year, accounts = _setup(db, "P3 Storno")
    lager = make_project(db, tenant.id)
    andere = make_project(db, tenant.id, "Anderes")
    tx_id = _tx(db, cash, "250.00", accounts["member_fees"].id, project_id=lager.id)
    _rejects(db, "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id, reversal_of_id, reversal_reason, project_id) "
                 "VALUES (:a, -250, 'x', :on, :c, :r, 'Fehler', NULL)", {"a": cash.id, "on": TODAY, "c": accounts["member_fees"].id, "r": tx_id},
             "finance_tx_reversal_project")
    bank_statement_service._reverse_transaction(db, db.get(FinanceTransaction, tx_id), reverse_on=TODAY)
    _flush(db)
    reversal = db.scalar(select(FinanceTransaction).where(FinanceTransaction.reversal_of_id == tx_id))
    assert reversal.project_id == lager.id
    assert project_finance_service.finances(db, book, year, lager).income_actual_rappen == 0
    _rejects(db, "UPDATE finance_transaction SET project_id = :p WHERE id = :t", {"p": andere.id, "t": tx_id}, "finance_tx_reversal_project")
    _rejects(db, "UPDATE finance_transaction SET project_id = :p WHERE id = :t", {"p": andere.id, "t": reversal.id}, "finance_tx_reversal_project")
