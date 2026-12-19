"""Aufgabenpaket-Budget je Aufgabenpaket (app/services/task_package_budget_service.py) -
Qualitätsregel Finanzen 1.18, Paket 3b.

- Golden: feste Rappen-Werte für Budget/Ist je Konto und Gruppe eines Aufgabenpakets, von Hand
  nachgerechnet.
- Unabhängige Nachrechnung: zweite Referenz direkt auf ``ledger_line`` (kein Produktcode), mit der
  vereinheitlichten Kostenstelle ``COALESCE(ledger_line.task_package_id, finance_transaction.task_package_id)``.
- Kassenbuch- UND Journalbuchung auf das Aufgabenpaket zählen; Buchungen ohne Aufgabenpaket bzw. auf
  ein anderes Aufgabenpaket zählen nicht.
- Gruppen-Rollup, «subsumierte» Summen ohne Doppelzählung.
- Überschreitung warnt (Aufwand), blockiert nie; Ertrag warnt nie.
- Orthogonalität: eine Buchung mit Termin UND Aufgabenpaket zählt in beide Achsen unabhängig.
- Mandanten-/Buch-Isolation und die DB-Invarianten (HX010 fremdes Buch, HX011 nur Ertrag/Aufwand,
  HX023 fremdes Aufgabenpaket, HX022 fremdes Buch beim Geschäftsjahr).
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance_accounting as acc_routes
from app.models.entities import LedgerAccount, TaskPackage
from app.schemas.accounting import AccountingSettingsWrite
from app.services import finance_book_service, fiscal_year_service, journal_service, project_budget_service, task_package_budget_service
from app.services.event_service import swiss_today
from app.services.task_package_budget_service import TaskPackageBudgetError
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    GRANDFATHERED_FEATURES,
    make_current_user,
    make_event,
    make_finance_account,
    make_tenant,
)

TODAY = swiss_today()


def _ensure_year(db, book):
    fiscal_year_service.ensure_years(db, book.tenant_id, book.id, upto=TODAY, since=TODAY)
    return db.scalar(
        select(fiscal_year_service.FiscalYear).where(
            fiscal_year_service.FiscalYear.book_id == book.id,
            fiscal_year_service.FiscalYear.start_date <= TODAY,
            fiscal_year_service.FiscalYear.end_date >= TODAY,
        )
    )


def _make_package(db, tenant_id, name="Sommerlager"):
    package = TaskPackage(tenant_id=tenant_id, name=name)
    db.add(package)
    db.flush()
    return package


def _book_tx(db, account, amount: str, category_id: int | None, *, task_package_id: int | None = None, event_id: int | None = None):
    db.execute(
        text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id, task_package_id, event_id) "
            "VALUES (:a, :amount, 'tpb', :on, :c, :tp, :e)"
        ),
        {"a": account.id, "amount": Decimal(amount), "on": TODAY, "c": category_id, "tp": task_package_id, "e": event_id},
    )


def _flush_triggers(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _setup(db, name="AufgabenpaketBudget"):
    tenant = make_tenant(db, name, features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    cash = make_finance_account(db, tenant.id, "Kasse")
    bank = make_finance_account(db, tenant.id, "Bank")
    acc_routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    accounts = {
        row.template_key: row
        for row in db.scalars(
            select(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key.is_not(None))
        )
    }
    book = finance_book_service.ensure_default(db, tenant.id)
    year = _ensure_year(db, book)
    return tenant, admin, cash, bank, book, year, accounts


# ── Unabhängige Referenz direkt auf ledger_line (vereinheitlichte Kostenstelle) ──


def _ref_actual(db, book_id, account_id, year, task_package_id, currency="CHF"):
    """Signiertes Ist eines Kontos (oder einer Gruppe) dieses Aufgabenpakets im Jahr, direkt aus den
    Rohzeilen - bewusst ohne Produktcode. Kostenstelle = COALESCE(Zeile, Transaktion)."""
    accounts = {a.id: a for a in db.scalars(select(LedgerAccount).where(LedgerAccount.book_id == book_id)).all()}
    members = {account_id}
    changed = True
    while changed:
        changed = False
        for aid, a in accounts.items():
            if a.parent_id in members and aid not in members:
                members.add(aid)
                changed = True
    rows = db.execute(
        text(
            """
            SELECT la.kind, ll.debit_rappen, ll.credit_rappen
              FROM ledger_line ll
              JOIN ledger_entry e ON e.id = ll.entry_id
              JOIN ledger_account la ON la.id = ll.ledger_account_id
              LEFT JOIN finance_transaction ft ON ft.id = e.finance_transaction_id
             WHERE ll.book_id = :book
               AND ll.ledger_account_id = ANY(:members)
               AND ll.currency = :cur
               AND la.is_group = false
               AND e.entry_date >= :start AND e.entry_date <= :end
               AND COALESCE(ll.task_package_id, ft.task_package_id) = :tp
            """
        ),
        {"book": book_id, "members": list(members), "cur": currency, "start": year.start_date,
         "end": year.end_date, "tp": task_package_id},
    ).all()
    total = 0
    for kind, debit, credit in rows:
        total += (int(debit) - int(credit)) if kind == "expense" else (int(credit) - int(debit))
    return int(total)


# ── Golden + unabhängige Nachrechnung (Kassenbuch-Kostenstelle) ─────────────────


def test_task_package_budget_golden_and_independent(db):
    _t, admin, cash, bank, book, year, accounts = _setup(db)
    camp = _make_package(db, book.tenant_id, "Sommerlager")
    other = _make_package(db, book.tenant_id, "Herbstlager")
    # Ist auf das Sommerlager: Ertrag 1200.00, Aufwände 800.00 (Pfila-Verpflegung) und 120.50 (Material).
    _book_tx(db, bank, "1200.00", accounts["member_fees"].id, task_package_id=camp.id)
    _book_tx(db, bank, "-800.00", accounts["pfila_food"].id, task_package_id=camp.id)
    _book_tx(db, cash, "-120.50", accounts["material"].id, task_package_id=camp.id)
    # Dieselben Konten ohne Aufgabenpaket und auf ein anderes Aufgabenpaket: dürfen NICHT zählen.
    _book_tx(db, cash, "-500.00", accounts["material"].id, task_package_id=None)
    _book_tx(db, cash, "-300.00", accounts["material"].id, task_package_id=other.id)
    _flush_triggers(db)
    db.flush()

    pb = task_package_budget_service.ensure_task_package_budget(db, book.tenant_id, book.id, year.id, camp.id, actor_user_id=admin.user_id)
    task_package_budget_service.set_line(db, pb, accounts["member_fees"].public_id, amount_rappen=200_000, note=None, actor_user_id=admin.user_id)
    task_package_budget_service.set_line(db, pb, accounts["material"].public_id, amount_rappen=10_000, note="knapp", actor_user_id=admin.user_id)
    task_package_budget_service.set_line(db, pb, accounts["exp_pentecost_camp"].public_id, amount_rappen=100_000, note=None, actor_user_id=admin.user_id)
    db.flush()

    comp = task_package_budget_service.comparison(db, book, year, camp.id)
    by_number = {line.number: line for line in comp.lines}

    income = by_number["410"]
    assert income.actual_rappen == 120_000 and income.budget_rappen == 200_000
    assert income.remaining_rappen == 80_000 and income.over_budget is False and income.usage_permille == 600

    material = by_number["310"]
    assert material.actual_rappen == 12_050 and material.budget_rappen == 10_000
    assert material.remaining_rappen == -2_050 and material.over_budget is True

    group = by_number["330"]
    assert group.is_group is True and group.actual_rappen == 80_000 and group.over_budget is False

    assert comp.over_count == 1
    assert comp.income_budget_rappen == 200_000 and comp.income_actual_rappen == 120_000
    assert comp.expense_budget_rappen == 110_000 and comp.expense_actual_rappen == 92_050
    assert comp.expense_remaining_rappen == 17_950

    # Unabhängige Nachrechnung je budgetiertem Konto (nur Kostenstelle «Sommerlager»).
    assert income.actual_rappen == _ref_actual(db, book.id, accounts["member_fees"].id, year, camp.id)
    assert material.actual_rappen == _ref_actual(db, book.id, accounts["material"].id, year, camp.id)
    assert group.actual_rappen == _ref_actual(db, book.id, accounts["exp_pentecost_camp"].id, year, camp.id)


def test_journal_line_task_package_counts(db):
    """Journalbuchung mit Kostenstelle direkt auf der Zeile (``ledger_line.task_package_id``, ohne
    ``finance_transaction``) zählt ebenfalls zum Aufgabenpaket."""
    _t, admin, cash, _bank, book, year, accounts = _setup(db)
    camp = _make_package(db, book.tenant_id, "Herbstlager")
    money = db.scalar(
        select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.finance_account_id.is_not(None))
    )
    entry_id = db.execute(
        text(
            "INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) "
            "VALUES (:t, :b, :on, 'journal', 'journal') RETURNING id"
        ),
        {"t": book.tenant_id, "b": book.id, "on": TODAY},
    ).scalar()
    db.execute(
        text(
            "INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency, task_package_id) "
            "VALUES (:t, :b, :e, :acc, 40000, 0, 'CHF', :tp)"
        ),
        {"t": book.tenant_id, "b": book.id, "e": entry_id, "acc": accounts["material"].id, "tp": camp.id},
    )
    db.execute(
        text(
            "INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency, task_package_id) "
            "VALUES (:t, :b, :e, :acc, 0, 40000, 'CHF', NULL)"
        ),
        {"t": book.tenant_id, "b": book.id, "e": entry_id, "acc": money.id},
    )
    _flush_triggers(db)
    db.flush()
    actual = task_package_budget_service.package_actuals(db, book, year, camp.id)
    assert actual.get(accounts["material"].id) == 40_000
    assert actual.get(accounts["material"].id) == _ref_actual(db, book.id, accounts["material"].id, year, camp.id)


def test_create_journal_endtoend_with_task_package_no_double_count(db):
    """End-to-end durch den echten ``journal_service.create_journal``-Pfad: eine Journalbuchung mit
    einer Zeile auf ein geldkonto-gemapptes Konto erzeugt zusätzlich eine gespiegelte
    ``finance_transaction`` (journal_entry_id). Das Ist des Aufgabenpakets darf den Aufwand GENAU
    einmal zählen - die gespiegelte Transaktion wird vom Ist-Join nie erfasst (kein
    finance_transaction_id auf der Journal-``ledger_entry``, Spiegel-Trigger überspringt
    journal_entry_id)."""
    from app.schemas.journal import JournalLineWrite

    _t, admin, _cash, _bank, book, year, accounts = _setup(db)
    camp = _make_package(db, book.tenant_id, "Sommerlager")
    money = db.scalar(
        select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.finance_account_id.is_not(None))
    )
    # Aufwand Material 300.00 (Soll) mit Aufgabenpaket auf der Aufwandzeile, Geldkonto 300.00 (Haben)
    # ohne Aufgabenpaket - genau wie es die Buchungsmaske schickt.
    journal_service.create_journal(
        db, book.tenant_id, book.id, actor_user_id=admin.user_id, entry_date=TODAY,
        description="Lager-Material", source="journal",
        lines=[
            JournalLineWrite(account_id=accounts["material"].public_id, debit_rappen=30_000, credit_rappen=0, task_package_id=camp.public_id),
            JournalLineWrite(account_id=money.public_id, debit_rappen=0, credit_rappen=30_000),
        ],
    )
    _flush_triggers(db)
    db.flush()
    actual = task_package_budget_service.package_actuals(db, book, year, camp.id)
    assert actual.get(accounts["material"].id) == 30_000
    # Das Geldkonto (Aktiv) erscheint nie im Ist (Filter auf Ertrag/Aufwand).
    assert money.id not in actual
    # Unabhängige Rohzeilen-Nachrechnung bestätigt: genau einmal gezählt.
    assert actual.get(accounts["material"].id) == _ref_actual(db, book.id, accounts["material"].id, year, camp.id)


def test_cashbook_and_journal_same_package_additive(db):
    """Kassenbuch- UND Journalbuchung auf DASSELBE Aufgabenpaket und Konto summieren sich, ohne
    Doppelzählung (Beweis der gegenseitigen Ausschliesslichkeit end-to-end)."""
    _t, admin, cash, _bank, book, year, accounts = _setup(db)
    camp = _make_package(db, book.tenant_id, "Sommerlager")
    _book_tx(db, cash, "-120.50", accounts["material"].id, task_package_id=camp.id)
    money = db.scalar(
        select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.finance_account_id.is_not(None))
    )
    entry_id = db.execute(
        text("INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) "
             "VALUES (:t, :b, :on, 'journal', 'journal') RETURNING id"),
        {"t": book.tenant_id, "b": book.id, "on": TODAY},
    ).scalar()
    db.execute(
        text("INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency, task_package_id) "
             "VALUES (:t, :b, :e, :acc, 40000, 0, 'CHF', :tp)"),
        {"t": book.tenant_id, "b": book.id, "e": entry_id, "acc": accounts["material"].id, "tp": camp.id},
    )
    db.execute(
        text("INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency, task_package_id) "
             "VALUES (:t, :b, :e, :acc, 0, 40000, 'CHF', NULL)"),
        {"t": book.tenant_id, "b": book.id, "e": entry_id, "acc": money.id},
    )
    _flush_triggers(db)
    db.flush()
    actual = task_package_budget_service.package_actuals(db, book, year, camp.id)
    # 120.50 (Kassenbuch) + 400.00 (Journal) = 520.50, genau einmal gezählt.
    assert actual.get(accounts["material"].id) == 52_050
    assert actual.get(accounts["material"].id) == _ref_actual(db, book.id, accounts["material"].id, year, camp.id)


def test_orthogonal_to_event_axis(db):
    """Eine einzige Buchung mit Termin UND Aufgabenpaket zählt in beide Kostenstellen-Achsen
    unabhängig, ohne dass die eine die andere beeinflusst (orthogonale Achsen)."""
    _t, admin, _cash, bank, book, year, accounts = _setup(db)
    camp = _make_package(db, book.tenant_id, "Sommerlager")
    meeting = make_event(db, book.tenant_id, "Pfingstlager", event_date=TODAY)
    _book_tx(db, bank, "-250.00", accounts["material"].id, task_package_id=camp.id, event_id=meeting.id)
    _flush_triggers(db)
    db.flush()
    tp_actual = task_package_budget_service.package_actuals(db, book, year, camp.id)
    ev_actual = project_budget_service.event_actuals(db, book, year, meeting.id)
    assert tp_actual.get(accounts["material"].id) == 25_000
    assert ev_actual.get(accounts["material"].id) == 25_000


def test_foreign_currency_excluded_for_package(db):
    """Fremdwährungsbuchung auf das Aufgabenpaket fliesst nicht ins Ist der Buchwährung."""
    _t, admin, _cash, _bank, book, year, accounts = _setup(db)
    camp = _make_package(db, book.tenant_id, "Lager")
    eur = make_finance_account(db, book.tenant_id, "EUR-Kasse", book_id=book.id, currency_label="EUR")
    _book_tx(db, eur, "-200.00", accounts["material"].id, task_package_id=camp.id)
    _book_tx(db, _cash, "-120.50", accounts["material"].id, task_package_id=camp.id)
    _flush_triggers(db)
    db.flush()
    actual = task_package_budget_service.package_actuals(db, book, year, camp.id)
    assert actual.get(accounts["material"].id) == 12_050
    assert actual.get(accounts["material"].id) == _ref_actual(db, book.id, accounts["material"].id, year, camp.id, currency=book.currency)


def test_income_over_actual_no_warning(db):
    """Ertrag mit Ist > Budget warnt nie (mehr eingenommen ist kein Problem)."""
    _t, admin, _cash, bank, book, year, accounts = _setup(db)
    camp = _make_package(db, book.tenant_id, "Lager")
    _book_tx(db, bank, "1500.00", accounts["member_fees"].id, task_package_id=camp.id)
    _flush_triggers(db)
    db.flush()
    pb = task_package_budget_service.ensure_task_package_budget(db, book.tenant_id, book.id, year.id, camp.id, actor_user_id=admin.user_id)
    task_package_budget_service.set_line(db, pb, accounts["member_fees"].public_id, amount_rappen=100_000, note=None, actor_user_id=admin.user_id)
    db.flush()
    comp = task_package_budget_service.comparison(db, book, year, camp.id)
    income = {line.number: line for line in comp.lines}["410"]
    assert income.actual_rappen == 150_000 and income.budget_rappen == 100_000
    assert income.over_budget is False and comp.over_count == 0


def test_subsumed_totals_no_double_count(db):
    _t, admin, cash, bank, book, year, accounts = _setup(db)
    camp = _make_package(db, book.tenant_id, "Sommerlager")
    _book_tx(db, bank, "-700.00", accounts["pfila_food"].id, task_package_id=camp.id)
    _book_tx(db, cash, "-120.50", accounts["material"].id, task_package_id=camp.id)
    _flush_triggers(db)
    db.flush()
    pb = task_package_budget_service.ensure_task_package_budget(db, book.tenant_id, book.id, year.id, camp.id, actor_user_id=admin.user_id)
    task_package_budget_service.set_line(db, pb, accounts["exp_pentecost_camp"].public_id, amount_rappen=100_000, note=None, actor_user_id=admin.user_id)
    task_package_budget_service.set_line(db, pb, accounts["pfila_food"].public_id, amount_rappen=70_000, note=None, actor_user_id=admin.user_id)
    task_package_budget_service.set_line(db, pb, accounts["material"].public_id, amount_rappen=10_000, note=None, actor_user_id=admin.user_id)
    db.flush()
    comp = task_package_budget_service.comparison(db, book, year, camp.id)
    by_number = {line.number: line for line in comp.lines}
    assert by_number["332"].subsumed is True
    assert by_number["330"].subsumed is False and by_number["310"].subsumed is False
    assert comp.expense_budget_rappen == 110_000  # Gruppe 1000.00 + Material 100.00 (feine Zeile 332 nicht)


# ── Verwaltung / Validierung ─────────────────────────────────────────────────────


def test_set_update_remove_and_idempotent(db):
    _t, admin, _cash, _bank, book, year, accounts = _setup(db)
    camp = _make_package(db, book.tenant_id, "Lager")
    a = task_package_budget_service.ensure_task_package_budget(db, book.tenant_id, book.id, year.id, camp.id, actor_user_id=admin.user_id)
    b = task_package_budget_service.ensure_task_package_budget(db, book.tenant_id, book.id, year.id, camp.id, actor_user_id=admin.user_id)
    assert a.id == b.id
    line = task_package_budget_service.set_line(db, a, accounts["member_fees"].public_id, amount_rappen=100_00, note=None, actor_user_id=admin.user_id)
    v0 = line.lock_version
    line2 = task_package_budget_service.set_line(db, a, accounts["member_fees"].public_id, amount_rappen=200_00, note="mehr", actor_user_id=admin.user_id)
    assert line2.id == line.id and line2.amount_rappen == 200_00 and line2.lock_version == v0 + 1
    assert task_package_budget_service.remove_line(db, a, accounts["member_fees"].public_id, actor_user_id=admin.user_id) is True
    assert task_package_budget_service.remove_line(db, a, accounts["member_fees"].public_id, actor_user_id=admin.user_id) is False


def test_set_line_rejects_non_pl_and_negative(db):
    _t, admin, _cash, _bank, book, year, accounts = _setup(db)
    camp = _make_package(db, book.tenant_id, "Lager")
    pb = task_package_budget_service.ensure_task_package_budget(db, book.tenant_id, book.id, year.id, camp.id, actor_user_id=admin.user_id)
    with pytest.raises(TaskPackageBudgetError) as exc:
        task_package_budget_service.set_line(db, pb, accounts["receivables"].public_id, amount_rappen=100_00, note=None, actor_user_id=admin.user_id)
    assert exc.value.code == "account_kind"
    with pytest.raises(TaskPackageBudgetError) as exc2:
        task_package_budget_service.set_line(db, pb, accounts["member_fees"].public_id, amount_rappen=-1, note=None, actor_user_id=admin.user_id)
    assert exc2.value.code == "invalid_amount"


def test_overview_lists_all_budgeted_packages(db):
    """overview() liefert eine Vergleichsrechnung je budgetiertem Aufgabenpaket des Buchs/Jahres (rein
    finanziell, nach interner Id). Sichtbarkeit macht die Route über finance_task_package_service."""
    _t, admin, _cash, bank, book, year, accounts = _setup(db)
    a = _make_package(db, book.tenant_id, "Sommerlager")
    b = _make_package(db, book.tenant_id, "Herbstlager")
    for tp in (a, b):
        pb = task_package_budget_service.ensure_task_package_budget(db, book.tenant_id, book.id, year.id, tp.id, actor_user_id=admin.user_id)
        task_package_budget_service.set_line(db, pb, accounts["material"].public_id, amount_rappen=50_000, note=None, actor_user_id=admin.user_id)
    db.flush()
    comps = task_package_budget_service.overview(db, book, year)
    assert {c.task_package_id for c in comps} == {a.id, b.id}
    assert [c.task_package_id for c in comps] == sorted([a.id, b.id])  # nach interner Id


# ── Mandanten-/Buch-Isolation und DB-Invarianten ────────────────────────────────


def test_foreign_account_rejected(db):
    _t1, admin1, _c1, _b1, book1, year1, _a1 = _setup(db, name="TPB A")
    _t2, _admin2, _c2, _b2, _book2, _year2, accounts2 = _setup(db, name="TPB B")
    camp1 = _make_package(db, book1.tenant_id, "Lager A")
    pb = task_package_budget_service.ensure_task_package_budget(db, book1.tenant_id, book1.id, year1.id, camp1.id, actor_user_id=admin1.user_id)
    with pytest.raises(TaskPackageBudgetError) as exc:
        task_package_budget_service.set_line(db, pb, accounts2["member_fees"].public_id, amount_rappen=100_00, note=None, actor_user_id=admin1.user_id)
    assert exc.value.code == "account_not_found"


def test_db_guard_rejects_balance_sheet_account(db):
    """HX011: Direkter Insert einer Zeile auf ein Aktivkonto wird von der DB abgelehnt."""
    _t, admin, _cash, _bank, book, year, accounts = _setup(db)
    camp = _make_package(db, book.tenant_id, "Lager")
    pb = task_package_budget_service.ensure_task_package_budget(db, book.tenant_id, book.id, year.id, camp.id, actor_user_id=admin.user_id)
    db.flush()
    with pytest.raises(DBAPIError) as exc:
        db.execute(
            text(
                "INSERT INTO task_package_budget_line (tenant_id, book_id, task_package_budget_id, ledger_account_id, amount_rappen) "
                "VALUES (:t, :b, :pb, :acc, 1000)"
            ),
            {"t": book.tenant_id, "b": book.id, "pb": pb.id, "acc": accounts["receivables"].id},
        )
    assert "HX011" in str(exc.value)
    db.rollback()


def test_db_guard_rejects_foreign_tenant_package(db):
    """HX023: Aufgabenpaket-Budget auf ein Aufgabenpaket eines anderen Mandanten wird abgelehnt."""
    _t1, _admin1, _c1, _b1, book1, year1, _a1 = _setup(db, name="TPB Tenant A")
    tenant2 = make_tenant(db, "TPB Tenant B", features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    foreign_package = _make_package(db, tenant2.id, "Fremdes Lager")
    with pytest.raises(DBAPIError) as exc:
        db.execute(
            text(
                "INSERT INTO task_package_budget (tenant_id, book_id, fiscal_year_id, task_package_id) "
                "VALUES (:t, :b, :y, :tp)"
            ),
            {"t": book1.tenant_id, "b": book1.id, "y": year1.id, "tp": foreign_package.id},
        )
    assert "HX023" in str(exc.value)
    db.rollback()


def test_db_guard_rejects_foreign_tenant_book(db):
    """HX022: Aufgabenpaket-Budget mit eigenem Paket, aber auf ein Buch eines anderen Mandanten (dessen
    Geschäftsjahr) wird abgelehnt (Defense-in-depth Buch→Mandant)."""
    _t1, _admin1, _c1, _b1, book1, _year1, _a1 = _setup(db, name="TPB Tenant A2")
    own_package = _make_package(db, book1.tenant_id, "Eigenes Lager")
    _t2, _admin2, _c2, _b2, book2, year2, _a2 = _setup(db, name="TPB Tenant B2")
    # tenant_id/package = A, book/fiscal_year = B: HX023 (Paket A) und HX021 (Jahr zu Buch B) passen,
    # erst HX022 (Buch B gehört Mandant B, nicht A) schlägt zu.
    with pytest.raises(DBAPIError) as exc:
        db.execute(
            text("INSERT INTO task_package_budget (tenant_id, book_id, fiscal_year_id, task_package_id) "
                 "VALUES (:t, :b, :y, :tp)"),
            {"t": book1.tenant_id, "b": book2.id, "y": year2.id, "tp": own_package.id},
        )
    assert "HX022" in str(exc.value)
    db.rollback()
