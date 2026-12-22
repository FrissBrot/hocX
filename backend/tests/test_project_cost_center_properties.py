"""Eigenschaftstests Projekt-Kostenstelle (1.19 P3, Qualitätsregel Finanzen 4).

Hypothesis erzeugt je Beispiel eine neue Organisation und zufällige Buchungen - Kassenbuch und Journal, mit
Termin, Aufgabenpaket und Projekt beliebig gemischt (auch Termin des einen Projekts mit dem anderen Projekt), dazu
Stornos. Die Referenz zählt in Python aus der fachlichen Regel mit (nicht aus dem Produktcode):

- Projekt-Ist = Summe der Ertrags-/Aufwandzeilen mit *diesem* ``project_id`` - nie über Termin/Aufgabenpaket;
- Summe über alle Projekte + «ohne Projekt» = Erfolgsrechnung (keine Doppelzählung, nichts verloren);
- die Termin-Achse bleibt unabhängig (Ist je Termin unverändert durch die Projekt-Zuordnung);
- Buchungsliste: Summe = Ergebnis-Ist, Anzahl = Zeilenzahl;
- Integritätsprüfung meldet nie eine Invariante.
"""
from __future__ import annotations

from decimal import Decimal

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import select, text

from app.api.routes import finance_accounting as acc_routes
from app.models.entities import FinanceTransaction, LedgerAccount, TaskPackage
from app.repositories.finance_repository import FinanceRepository
from app.schemas.accounting import AccountingSettingsWrite
from app.schemas.journal import JournalLineWrite
from app.services import finance_book_service, journal_service, project_budget_service, project_finance_service
from tests.factories import GRANDFATHERED_FEATURES, make_current_user, make_event, make_finance_account, make_tenant
from tests.test_project_cost_center import TODAY, _ensure_year, _raw_er, make_project

CATEGORIES = {"member_fees": "income", "donations": "income", "material": "expense", "pfila_food": "expense"}
PROJECTS = (0, 1, None)     # Index in [P0, P1] oder ohne
EVENTS = (0, 1, 2, None)    # E0 gehört P0, E1 gehört P1, E2 keinem Projekt
PACKAGES = (0, None)

cash_op = st.tuples(st.just("cash"), st.sampled_from(sorted(CATEGORIES)), st.integers(-10**9, 10**9).filter(bool),
                    st.sampled_from(PROJECTS), st.sampled_from(EVENTS), st.sampled_from(PACKAGES))
journal_op = st.tuples(st.just("journal"), st.sampled_from(sorted(CATEGORIES)), st.integers(1, 10**9), st.booleans(),
                       st.sampled_from(PROJECTS), st.sampled_from(EVENTS), st.sampled_from(PACKAGES))
reverse_op = st.tuples(st.just("reverse"), st.integers(0, 40))
ops = st.lists(st.one_of(cash_op, journal_op, reverse_op), min_size=1, max_size=20)


def _flush(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    db.flush()


@settings(max_examples=30, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(ops=ops)
def test_project_actuals_one_source_no_double_count(db, ops):
    tenant = make_tenant(db, "P3 Eigenschaften", features=(*GRANDFATHERED_FEATURES, "finance", "accounting", "projects"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset({"finance", "accounting", "projects"} | set(GRANDFATHERED_FEATURES)))
    cash = make_finance_account(db, tenant.id, "Kasse")
    acc_routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    book = finance_book_service.ensure_default(db, tenant.id)
    year = _ensure_year(db, book)
    accounts = {a.template_key: a for a in db.scalars(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key.is_not(None)))}
    money = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.finance_account_id == cash.id))
    projects = [make_project(db, tenant.id, "P0"), make_project(db, tenant.id, "P1")]
    events = [make_event(db, tenant.id, f"E{i}", event_date=TODAY) for i in range(3)]
    events[0].project_id = projects[0].id
    events[1].project_id = projects[1].id
    package = TaskPackage(tenant_id=tenant.id, name="Paket")
    db.add(package)
    db.flush()

    # Referenz: (Ertrag, Aufwand) je Projekt-Index/None und je Termin-Index/None, Zeilen je Projekt
    by_project: dict = {}
    by_event: dict = {}
    lines_of: dict = {}
    cash_ops: list[tuple[int, str, int, object, object]] = []

    def add(kind, signed_result, project, event):
        # signed_result: Beitrag zum Ergebnis (Haben − Soll der Ertrags-/Aufwandzeile)
        for bucket, key in ((by_project, project), (by_event, event)):
            slot = bucket.setdefault(key, [0, 0])
            if kind == "income":
                slot[0] += signed_result
            else:
                slot[1] -= signed_result
        lines_of[project] = lines_of.get(project, 0) + 1

    repo = FinanceRepository()
    for op in ops:
        if op[0] == "cash":
            _, key, rappen, p, e, k = op
            project = projects[p].id if p is not None else None
            event = events[e].id if e is not None else None
            tx_id = db.execute(text(
                "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id, project_id, event_id, task_package_id) "
                "VALUES (:a, :amt, 'prop', :on, :c, :p, :e, :tp) RETURNING id"
            ), {"a": cash.id, "amt": Decimal(rappen) / 100, "on": TODAY, "c": accounts[key].id, "p": project, "e": event,
                "tp": package.id if k is not None else None}).scalar_one()
            # Spiegel: Betrag > 0 = Haben auf der Kategorie (Ergebnis +), < 0 = Soll (Ergebnis −)
            add(CATEGORIES[key], rappen, p, e)
            cash_ops.append((tx_id, key, rappen, p, e))
        elif op[0] == "journal":
            _, key, rappen, debit_category, p, e, k = op
            category_line = JournalLineWrite(
                account_id=accounts[key].public_id, debit_rappen=rappen if debit_category else 0,
                credit_rappen=0 if debit_category else rappen,
                project_id=projects[p].public_id if p is not None else None,
                event_id=events[e].public_id if e is not None else None,
                task_package_id=package.public_id if k is not None else None,
            )
            money_line = JournalLineWrite(account_id=money.public_id, debit_rappen=0 if debit_category else rappen,
                                          credit_rappen=rappen if debit_category else 0,
                                          project_id=projects[p].public_id if p is not None else None)
            journal_service.create_journal(db, tenant.id, book.id, actor_user_id=admin.user_id, entry_date=TODAY,
                                           description="prop", source="journal", lines=[category_line, money_line])
            add(CATEGORIES[key], -rappen if debit_category else rappen, p, e)
        else:
            if not cash_ops:
                continue
            tx_id, key, rappen, p, e = cash_ops[op[1] % len(cash_ops)]
            already = db.scalar(select(FinanceTransaction.id).where(FinanceTransaction.reversal_of_id == tx_id))
            if already is not None:
                continue
            repo.reverse_transaction(db, tx_id, tenant.id, reason="prop", today=TODAY)
            add(CATEGORIES[key], -rappen, p, e)
    _flush(db)

    total = [0, 0]
    for income, expense in by_project.values():
        total[0] += income
        total[1] += expense
    seen_total = [0, 0]
    for index, project in enumerate(projects):
        result = project_finance_service.finances(db, book, year, project)
        expected = by_project.get(index, [0, 0])
        assert (result.income_actual_rappen, result.expense_actual_rappen) == tuple(expected)
        assert result.line_count == lines_of.get(index, 0)
        items, has_more = project_finance_service.lines(db, book, year, project, offset=0, limit=200)
        if not has_more:
            assert sum(item.signed_rappen for item in items) == result.result_actual_rappen
            assert len(items) == result.line_count
        seen_total[0] += result.income_actual_rappen
        seen_total[1] += result.expense_actual_rappen
    # Gegen die Rohsumme der Erfolgsrechnung (ohne Projekt-Gruppierung): Referenz-Modell und Datenbank stimmen
    # überein, und Projekte (Produktcode) + Zeilen ohne Projekt (Rohzeilen) ergeben genau die Erfolgsrechnung
    raw_total = _raw_er(db, book, year)
    raw_none = _raw_er(db, book, year, without_project=True)
    assert list(raw_total) == total
    assert list(raw_none) == by_project.get(None, [0, 0])
    assert (seen_total[0] + raw_none[0], seen_total[1] + raw_none[1]) == raw_total

    # Termin-Achse unabhängig von der Projekt-Zuordnung
    for index, event in enumerate(events):
        actual = project_budget_service.event_actuals(db, book, year, event.id)
        income = sum(actual.get(accounts[key].id, 0) for key, kind in CATEGORIES.items() if kind == "income")
        expense = sum(actual.get(accounts[key].id, 0) for key, kind in CATEGORIES.items() if kind == "expense")
        assert [income, expense] == by_event.get(index, [0, 0])

    assert project_finance_service.check_tenant(db, tenant.id).integrity_failures == 0
