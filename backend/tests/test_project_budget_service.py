"""Projekt-/Lagerbudget je Termin (app/services/project_budget_service.py) - Qualitätsregel Finanzen 1.18.

- Golden: feste Rappen-Werte für Budget/Ist je Konto und Gruppe eines Termins, von Hand nachgerechnet.
- Unabhängige Nachrechnung: zweite Referenz direkt auf ``ledger_line`` (kein Produktcode), mit dem
  vereinheitlichten Anlass ``COALESCE(ledger_line.event_id, finance_transaction.event_id)``.
- Kassenbuch- UND Journalbuchung auf den Anlass zählen; Buchungen ohne Anlass bzw. auf einen anderen
  Termin zählen nicht.
- Gruppen-Rollup, «subsumierte» Summen ohne Doppelzählung.
- Überschreitung warnt (Aufwand), blockiert nie; Ertrag warnt nie.
- Mandanten-/Buch-Isolation und die DB-Invarianten (HX010 fremdes Buch, HX011 nur Ertrag/Aufwand,
  HX020 fremder Termin, HX021 fremdes Buch beim Geschäftsjahr).
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance_accounting as acc_routes
from app.models.entities import LedgerAccount, LedgerEntry, LedgerLine
from app.schemas.accounting import AccountingSettingsWrite
from app.services import finance_book_service, fiscal_year_service, project_budget_service
from app.services.event_service import swiss_today
from app.services.project_budget_service import ProjectBudgetError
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


def _book_tx(db, account, amount: str, category_id: int | None, *, event_id: int | None = None):
    db.execute(
        text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id, event_id) "
            "VALUES (:a, :amount, 'pb', :on, :c, :e)"
        ),
        {"a": account.id, "amount": Decimal(amount), "on": TODAY, "c": category_id, "e": event_id},
    )


def _flush_triggers(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _setup(db, name="ProjektBudget"):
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


# ── Unabhängige Referenz direkt auf ledger_line (vereinheitlichter Anlass) ──────


def _ref_actual(db, book_id, account_id, year, event_id, currency="CHF"):
    """Signiertes Ist eines Kontos (oder einer Gruppe) dieses Anlasses im Jahr, direkt aus den
    Rohzeilen - bewusst ohne Produktcode. Anlass = COALESCE(Zeile, Transaktion)."""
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
               AND COALESCE(ll.event_id, ft.event_id) = :event
            """
        ),
        {"book": book_id, "members": list(members), "cur": currency, "start": year.start_date,
         "end": year.end_date, "event": event_id},
    ).all()
    total = 0
    for kind, debit, credit in rows:
        total += (int(debit) - int(credit)) if kind == "expense" else (int(credit) - int(debit))
    return int(total)


# ── Golden + unabhängige Nachrechnung (Kassenbuch-Anlass) ───────────────────────


def test_project_budget_golden_and_independent(db):
    _t, admin, cash, bank, book, year, accounts = _setup(db)
    camp = make_event(db, book.tenant_id, "Pfingstlager", event_date=TODAY)
    other = make_event(db, book.tenant_id, "Sommerlager", event_date=TODAY)
    # Ist auf das Pfingstlager: Ertrag 1200.00, Aufwände 800.00 (Pfila-Verpflegung) und 120.50 (Material).
    _book_tx(db, bank, "1200.00", accounts["member_fees"].id, event_id=camp.id)
    _book_tx(db, bank, "-800.00", accounts["pfila_food"].id, event_id=camp.id)
    _book_tx(db, cash, "-120.50", accounts["material"].id, event_id=camp.id)
    # Dieselben Konten ohne Anlass und auf ein anderes Lager: dürfen NICHT zum Pfingstlager zählen.
    _book_tx(db, cash, "-500.00", accounts["material"].id, event_id=None)
    _book_tx(db, cash, "-300.00", accounts["material"].id, event_id=other.id)
    _flush_triggers(db)
    db.flush()

    pb = project_budget_service.ensure_project_budget(db, book.tenant_id, book.id, year.id, camp.id, actor_user_id=admin.user_id)
    project_budget_service.set_line(db, pb, accounts["member_fees"].public_id, amount_rappen=200_000, note=None, actor_user_id=admin.user_id)
    project_budget_service.set_line(db, pb, accounts["material"].public_id, amount_rappen=10_000, note="knapp", actor_user_id=admin.user_id)
    project_budget_service.set_line(db, pb, accounts["exp_pentecost_camp"].public_id, amount_rappen=100_000, note=None, actor_user_id=admin.user_id)
    db.flush()

    comp = project_budget_service.comparison(db, book, year, camp.id)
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

    # Unabhängige Nachrechnung je budgetiertem Konto (nur Anlass «Pfingstlager»).
    assert income.actual_rappen == _ref_actual(db, book.id, accounts["member_fees"].id, year, camp.id)
    assert material.actual_rappen == _ref_actual(db, book.id, accounts["material"].id, year, camp.id)
    assert group.actual_rappen == _ref_actual(db, book.id, accounts["exp_pentecost_camp"].id, year, camp.id)


def test_journal_line_event_counts(db):
    """Journalbuchung mit Kostenstelle direkt auf der Zeile (``ledger_line.event_id``, ohne
    ``finance_transaction``) zählt ebenfalls zum Anlass."""
    _t, admin, cash, _bank, book, year, accounts = _setup(db)
    camp = make_event(db, book.tenant_id, "Herbstlager", event_date=TODAY)
    money = db.scalar(
        select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.finance_account_id.is_not(None))
    )
    # Balancierte Journalbuchung: Aufwand Material 400.00 (Soll), Geldkonto 400.00 (Haben); Kostenstelle
    # nur auf der Aufwandzeile.
    entry_id = db.execute(
        text(
            "INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) "
            "VALUES (:t, :b, :on, 'journal', 'journal') RETURNING id"
        ),
        {"t": book.tenant_id, "b": book.id, "on": TODAY},
    ).scalar()
    db.execute(
        text(
            "INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency, event_id) "
            "VALUES (:t, :b, :e, :acc, 40000, 0, 'CHF', :ev)"
        ),
        {"t": book.tenant_id, "b": book.id, "e": entry_id, "acc": accounts["material"].id, "ev": camp.id},
    )
    db.execute(
        text(
            "INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency, event_id) "
            "VALUES (:t, :b, :e, :acc, 0, 40000, 'CHF', NULL)"
        ),
        {"t": book.tenant_id, "b": book.id, "e": entry_id, "acc": money.id},
    )
    _flush_triggers(db)
    db.flush()
    actual = project_budget_service.event_actuals(db, book, year, camp.id)
    assert actual.get(accounts["material"].id) == 40_000
    assert actual.get(accounts["material"].id) == _ref_actual(db, book.id, accounts["material"].id, year, camp.id)


def test_cashbook_and_journal_same_event_additive(db):
    """Kassenbuch- UND Journalbuchung auf DENSELBEN Termin und dasselbe Konto summieren sich, ohne
    Doppelzählung (Beweis der gegenseitigen Ausschliesslichkeit end-to-end)."""
    _t, admin, cash, _bank, book, year, accounts = _setup(db)
    camp = make_event(db, book.tenant_id, "Pfingstlager", event_date=TODAY)
    # (a) Kassenbuchung: Aufwand Material 120.50 mit Termin auf der Transaktion.
    _book_tx(db, cash, "-120.50", accounts["material"].id, event_id=camp.id)
    # (b) Journalbuchung: Aufwand Material 400.00 mit Termin auf der Zeile (ohne finance_transaction).
    money = db.scalar(
        select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.finance_account_id.is_not(None))
    )
    entry_id = db.execute(
        text("INSERT INTO ledger_entry (tenant_id, book_id, entry_date, description, source) "
             "VALUES (:t, :b, :on, 'journal', 'journal') RETURNING id"),
        {"t": book.tenant_id, "b": book.id, "on": TODAY},
    ).scalar()
    db.execute(
        text("INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency, event_id) "
             "VALUES (:t, :b, :e, :acc, 40000, 0, 'CHF', :ev)"),
        {"t": book.tenant_id, "b": book.id, "e": entry_id, "acc": accounts["material"].id, "ev": camp.id},
    )
    db.execute(
        text("INSERT INTO ledger_line (tenant_id, book_id, entry_id, ledger_account_id, debit_rappen, credit_rappen, currency, event_id) "
             "VALUES (:t, :b, :e, :acc, 0, 40000, 'CHF', NULL)"),
        {"t": book.tenant_id, "b": book.id, "e": entry_id, "acc": money.id},
    )
    _flush_triggers(db)
    db.flush()
    actual = project_budget_service.event_actuals(db, book, year, camp.id)
    # 120.50 (Kassenbuch) + 400.00 (Journal) = 520.50, genau einmal gezählt.
    assert actual.get(accounts["material"].id) == 52_050
    assert actual.get(accounts["material"].id) == _ref_actual(db, book.id, accounts["material"].id, year, camp.id)


def test_foreign_currency_excluded_for_event(db):
    """Fremdwährungsbuchung auf den Termin fliesst nicht ins Ist der Buchwährung."""
    _t, admin, _cash, _bank, book, year, accounts = _setup(db)
    camp = make_event(db, book.tenant_id, "Lager", event_date=TODAY)
    eur = make_finance_account(db, book.tenant_id, "EUR-Kasse", book_id=book.id, currency_label="EUR")
    _book_tx(db, eur, "-200.00", accounts["material"].id, event_id=camp.id)
    _book_tx(db, _cash, "-120.50", accounts["material"].id, event_id=camp.id)
    _flush_triggers(db)
    db.flush()
    actual = project_budget_service.event_actuals(db, book, year, camp.id)
    # Nur die CHF-Buchung (120.50) zählt; die EUR-Buchung bleibt aussen vor.
    assert actual.get(accounts["material"].id) == 12_050
    assert actual.get(accounts["material"].id) == _ref_actual(db, book.id, accounts["material"].id, year, camp.id, currency=book.currency)


def test_income_over_actual_no_warning(db):
    """Ertrag mit Ist > Budget warnt nie (mehr eingenommen ist kein Problem)."""
    _t, admin, _cash, bank, book, year, accounts = _setup(db)
    camp = make_event(db, book.tenant_id, "Lager", event_date=TODAY)
    _book_tx(db, bank, "1500.00", accounts["member_fees"].id, event_id=camp.id)
    _flush_triggers(db)
    db.flush()
    pb = project_budget_service.ensure_project_budget(db, book.tenant_id, book.id, year.id, camp.id, actor_user_id=admin.user_id)
    project_budget_service.set_line(db, pb, accounts["member_fees"].public_id, amount_rappen=100_000, note=None, actor_user_id=admin.user_id)
    db.flush()
    income = {line.number: line for line in project_budget_service.comparison(db, book, year, camp.id).lines}["410"]
    assert income.actual_rappen == 150_000 and income.budget_rappen == 100_000
    assert income.over_budget is False and comparison_over_count(db, book, year, camp) == 0


def comparison_over_count(db, book, year, event):
    return project_budget_service.comparison(db, book, year, event.id).over_count


def test_subsumed_totals_no_double_count(db):
    _t, admin, cash, bank, book, year, accounts = _setup(db)
    camp = make_event(db, book.tenant_id, "Pfingstlager", event_date=TODAY)
    _book_tx(db, bank, "-700.00", accounts["pfila_food"].id, event_id=camp.id)
    _book_tx(db, cash, "-120.50", accounts["material"].id, event_id=camp.id)
    _flush_triggers(db)
    db.flush()
    pb = project_budget_service.ensure_project_budget(db, book.tenant_id, book.id, year.id, camp.id, actor_user_id=admin.user_id)
    project_budget_service.set_line(db, pb, accounts["exp_pentecost_camp"].public_id, amount_rappen=100_000, note=None, actor_user_id=admin.user_id)
    project_budget_service.set_line(db, pb, accounts["pfila_food"].public_id, amount_rappen=70_000, note=None, actor_user_id=admin.user_id)
    project_budget_service.set_line(db, pb, accounts["material"].public_id, amount_rappen=10_000, note=None, actor_user_id=admin.user_id)
    db.flush()
    comp = project_budget_service.comparison(db, book, year, camp.id)
    by_number = {line.number: line for line in comp.lines}
    assert by_number["332"].subsumed is True
    assert by_number["330"].subsumed is False and by_number["310"].subsumed is False
    assert comp.expense_budget_rappen == 110_000  # Gruppe 1000.00 + Material 100.00 (feine Zeile 332 nicht)


# ── Verwaltung / Validierung ─────────────────────────────────────────────────────


def test_set_update_remove_and_idempotent(db):
    _t, admin, _cash, _bank, book, year, accounts = _setup(db)
    camp = make_event(db, book.tenant_id, "Lager", event_date=TODAY)
    a = project_budget_service.ensure_project_budget(db, book.tenant_id, book.id, year.id, camp.id, actor_user_id=admin.user_id)
    b = project_budget_service.ensure_project_budget(db, book.tenant_id, book.id, year.id, camp.id, actor_user_id=admin.user_id)
    assert a.id == b.id
    line = project_budget_service.set_line(db, a, accounts["member_fees"].public_id, amount_rappen=100_00, note=None, actor_user_id=admin.user_id)
    v0 = line.lock_version
    line2 = project_budget_service.set_line(db, a, accounts["member_fees"].public_id, amount_rappen=200_00, note="mehr", actor_user_id=admin.user_id)
    assert line2.id == line.id and line2.amount_rappen == 200_00 and line2.lock_version == v0 + 1
    assert project_budget_service.remove_line(db, a, accounts["member_fees"].public_id, actor_user_id=admin.user_id) is True
    assert project_budget_service.remove_line(db, a, accounts["member_fees"].public_id, actor_user_id=admin.user_id) is False


def test_set_line_rejects_non_pl_and_negative(db):
    _t, admin, _cash, _bank, book, year, accounts = _setup(db)
    camp = make_event(db, book.tenant_id, "Lager", event_date=TODAY)
    pb = project_budget_service.ensure_project_budget(db, book.tenant_id, book.id, year.id, camp.id, actor_user_id=admin.user_id)
    with pytest.raises(ProjectBudgetError) as exc:
        project_budget_service.set_line(db, pb, accounts["receivables"].public_id, amount_rappen=100_00, note=None, actor_user_id=admin.user_id)
    assert exc.value.code == "account_kind"
    with pytest.raises(ProjectBudgetError) as exc2:
        project_budget_service.set_line(db, pb, accounts["member_fees"].public_id, amount_rappen=-1, note=None, actor_user_id=admin.user_id)
    assert exc2.value.code == "invalid_amount"


def test_overview_lists_all_budgeted_events(db):
    """overview() liefert eine Vergleichsrechnung je budgetiertem Termin des Buchs/Jahres (rein
    finanziell, nach interner Termin-Id). Termin-Sichtbarkeit und Datums-Sortierung macht die Route
    über EventReadScope (finance_event_service.event_labels) - hier nur die Vollständigkeit prüfen."""
    _t, admin, _cash, bank, book, year, accounts = _setup(db)
    from datetime import timedelta

    later = make_event(db, book.tenant_id, "Sommerlager", event_date=TODAY)
    earlier = make_event(db, book.tenant_id, "Pfingstlager", event_date=TODAY - timedelta(days=30))
    for ev in (later, earlier):
        pb = project_budget_service.ensure_project_budget(db, book.tenant_id, book.id, year.id, ev.id, actor_user_id=admin.user_id)
        project_budget_service.set_line(db, pb, accounts["material"].public_id, amount_rappen=50_000, note=None, actor_user_id=admin.user_id)
    db.flush()
    comps = project_budget_service.overview(db, book, year)
    assert {c.event_id for c in comps} == {earlier.id, later.id}
    assert [c.event_id for c in comps] == sorted([earlier.id, later.id])  # nach interner Id


# ── Mandanten-/Buch-Isolation und DB-Invarianten ────────────────────────────────


def test_foreign_account_rejected(db):
    _t1, admin1, _c1, _b1, book1, year1, _a1 = _setup(db, name="PB A")
    _t2, _admin2, _c2, _b2, _book2, _year2, accounts2 = _setup(db, name="PB B")
    camp1 = make_event(db, book1.tenant_id, "Lager A", event_date=TODAY)
    pb = project_budget_service.ensure_project_budget(db, book1.tenant_id, book1.id, year1.id, camp1.id, actor_user_id=admin1.user_id)
    with pytest.raises(ProjectBudgetError) as exc:
        project_budget_service.set_line(db, pb, accounts2["member_fees"].public_id, amount_rappen=100_00, note=None, actor_user_id=admin1.user_id)
    assert exc.value.code == "account_not_found"


def test_db_guard_rejects_balance_sheet_account(db):
    """HX011: Direkter Insert einer Zeile auf ein Aktivkonto wird von der DB abgelehnt."""
    _t, admin, _cash, _bank, book, year, accounts = _setup(db)
    camp = make_event(db, book.tenant_id, "Lager", event_date=TODAY)
    pb = project_budget_service.ensure_project_budget(db, book.tenant_id, book.id, year.id, camp.id, actor_user_id=admin.user_id)
    db.flush()
    with pytest.raises(DBAPIError) as exc:
        db.execute(
            text(
                "INSERT INTO project_budget_line (tenant_id, book_id, project_budget_id, ledger_account_id, amount_rappen) "
                "VALUES (:t, :b, :pb, :acc, 1000)"
            ),
            {"t": book.tenant_id, "b": book.id, "pb": pb.id, "acc": accounts["receivables"].id},
        )
    assert "HX011" in str(exc.value)
    db.rollback()


def test_db_guard_rejects_foreign_tenant_event(db):
    """HX020: Projekt-Budget auf einen Termin eines anderen Mandanten wird von der DB abgelehnt."""
    _t1, _admin1, _c1, _b1, book1, year1, _a1 = _setup(db, name="PB Tenant A")
    tenant2 = make_tenant(db, "PB Tenant B", features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    foreign_event = make_event(db, tenant2.id, "Fremdes Lager", event_date=TODAY)
    with pytest.raises(DBAPIError) as exc:
        db.execute(
            text(
                "INSERT INTO project_budget (tenant_id, book_id, fiscal_year_id, event_id) "
                "VALUES (:t, :b, :y, :e)"
            ),
            {"t": book1.tenant_id, "b": book1.id, "y": year1.id, "e": foreign_event.id},
        )
    assert "HX020" in str(exc.value)
    db.rollback()


def test_db_guard_rejects_foreign_tenant_book(db):
    """HX022: Projekt-Budget mit eigenem Termin, aber auf ein Buch eines anderen Mandanten (dessen
    Geschäftsjahr) wird von der DB abgelehnt (Defense-in-depth Buch→Mandant)."""
    _t1, _admin1, _c1, _b1, book1, _year1, _a1 = _setup(db, name="PB Tenant A2")
    own_event = make_event(db, book1.tenant_id, "Eigenes Lager", event_date=TODAY)
    _t2, _admin2, _c2, _b2, book2, year2, _a2 = _setup(db, name="PB Tenant B2")
    # tenant_id/event = A, book/fiscal_year = B: HX020 (Termin A) und HX021 (Jahr zu Buch B) passen,
    # erst HX022 (Buch B gehört Mandant B, nicht A) schlägt zu.
    with pytest.raises(DBAPIError) as exc:
        db.execute(
            text("INSERT INTO project_budget (tenant_id, book_id, fiscal_year_id, event_id) "
                 "VALUES (:t, :b, :y, :e)"),
            {"t": book1.tenant_id, "b": book2.id, "y": year2.id, "e": own_event.id},
        )
    assert "HX022" in str(exc.value)
    db.rollback()
