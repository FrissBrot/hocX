"""Finanzbeschluss → Budget → Ausgaben (app/services/finance_decision_service.py) - Qualitätsregel
Finanzen 1.18 (Paket 2).

- Ein Beschluss schafft ein Budget: Budgetzeile mit Rückverweis ``decision_id`` (``source = decision``).
- Unabhängige Nachrechnung: das Ist gegen den beschlossenen Betrag kommt aus einer zweiten Referenz
  direkt auf ``ledger_line`` (kein Produktcode).
- Überschreitung warnt (Aufwand), blockiert nie; Ertrag warnt nie (Entscheid 18.12.).
- Beschluss-Zeilen sind im manuellen Budget gesperrt (``decision_managed``); Einfrieren beim Abschluss.
- Mandanten-/Buch-Isolation und die DB-Guards (HX010 fremdes Buch, HX011 nur Ertrag/Aufwand,
  HX013 Buchung↔Beschluss anderes Buch).
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance_accounting as acc_routes
from app.models.entities import (
    Budget,
    BudgetLine,
    FinanceDecision,
    LedgerAccount,
    LedgerEntry,
    LedgerLine,
)
from app.schemas.accounting import AccountingSettingsWrite
from app.services import budget_service, finance_book_service, finance_decision_service, fiscal_year_service
from app.services.budget_service import BudgetError
from app.services.event_service import swiss_today
from app.services.finance_decision_service import DecisionError
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    GRANDFATHERED_FEATURES,
    make_current_user,
    make_finance_account,
    make_protocol,
    make_protocol_element,
    make_template,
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


def _book_tx(db, account, amount: str, category_id: int | None, *, decision_id: int | None = None):
    db.execute(
        text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id, decision_id) "
            "VALUES (:a, :amount, 'beschluss', :on, :c, :d)"
        ),
        {"a": account.id, "amount": Decimal(amount), "on": TODAY, "c": category_id, "d": decision_id},
    )


def _flush_triggers(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _setup(db, name="Beschluss"):
    tenant = make_tenant(db, name, features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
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
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    element = make_protocol_element(db, protocol.id)
    db.flush()
    return tenant, admin, book, year, accounts, protocol, element, bank


def _ref_actual(db, book_id, account_id, year, currency="CHF"):
    """Signiertes Ist eines Kontos im Jahr, direkt aus den Rohzeilen - bewusst ohne Produktcode."""
    rows = db.execute(
        select(LedgerAccount.kind, LedgerLine.debit_rappen, LedgerLine.credit_rappen)
        .join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(
            LedgerLine.book_id == book_id,
            LedgerLine.ledger_account_id == account_id,
            LedgerLine.currency == currency,
            LedgerEntry.entry_date >= year.start_date,
            LedgerEntry.entry_date <= year.end_date,
        )
    ).all()
    total = 0
    for kind, debit, credit in rows:
        total += (debit - credit) if kind == "expense" else (credit - debit)
    return int(total)


# ── Beschluss schafft Budget + unabhängige Nachrechnung ─────────────────────────


def test_create_decision_creates_budget_line_with_backref(db):
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    account = accounts["pfila_food"]  # Aufwand
    decision = finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=account.public_id,
        title="Pfila-Verpflegung", amount_rappen=100_000, note="Budget Pfila", actor_user_id=admin.user_id,
    )
    db.flush()
    budget = budget_service.get_budget(db, book.id, year.id)
    assert budget is not None
    line = db.scalar(
        select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == account.id)
    )
    assert line is not None
    assert line.decision_id == decision.id  # Rückverweis (source = decision)
    assert int(line.amount_rappen) == 100_000


def test_comparison_actual_matches_independent_reference(db):
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    account = accounts["pfila_food"]
    _book_tx(db, bank, "-800.00", account.id)  # 800.00 Aufwand = 80 000 Rappen Ist
    _flush_triggers(db)
    db.flush()
    decision = finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=account.public_id,
        title="Pfila", amount_rappen=100_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    comp = finance_decision_service.comparison(db, decision)
    assert comp.actual_rappen == _ref_actual(db, book.id, account.id, year) == 80_000
    assert comp.budget_rappen == 100_000
    assert comp.remaining_rappen == 20_000
    assert comp.over_budget is False


def test_expense_over_budget_warns_but_income_never(db):
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    expense = accounts["pfila_food"]
    income = accounts["member_fees"]
    _book_tx(db, bank, "-900.00", expense.id)  # 90 000 Ist > 50 000 Budget -> Warnung
    _book_tx(db, bank, "2000.00", income.id)  # 200 000 Ist > 100 000 Budget -> KEINE Warnung (Ertrag)
    _flush_triggers(db)
    db.flush()
    e2 = make_protocol_element(db, protocol.id, sort_index=1)
    dec_exp = finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=expense.public_id,
        title="Aufwand", amount_rappen=50_000, note=None, actor_user_id=admin.user_id,
    )
    dec_inc = finance_decision_service.create_decision(
        db, tenant.id, e2, book, year, account_public_id=income.public_id,
        title="Ertrag", amount_rappen=100_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    assert finance_decision_service.comparison(db, dec_exp).over_budget is True
    assert finance_decision_service.comparison(db, dec_inc).over_budget is False


def test_account_signal_for_booking_warning(db):
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    account = accounts["material"]
    finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=account.public_id,
        title="Material", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    # Keine Buchung: nicht über Budget.
    assert finance_decision_service and budget_service.account_signal(db, book, year, account.id).over_budget is False
    _book_tx(db, bank, "-150.00", account.id)  # 15 000 > 10 000 -> über Budget
    _flush_triggers(db)
    db.flush()
    signal = budget_service.account_signal(db, book, year, account.id)
    assert signal.over_budget is True
    assert signal.from_decision is True
    assert signal.remaining_rappen == -5_000


# ── Entwurf gesperrt im manuellen Budget; Einfrieren ────────────────────────────


def test_group_budget_warning_names_the_group(db):
    """Buchung auf ein Blatt unter einer budgetierten Gruppe: die Warnung nennt die GRUPPE (die
    budgetierte Ebene) mit DEREN Zahlen, nicht das Blatt (Review-Befund «falsches Konto»)."""
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    all_accounts = db.scalars(select(LedgerAccount).where(LedgerAccount.book_id == book.id)).all()
    group = leaf = None
    for candidate in all_accounts:
        if candidate.is_group and candidate.kind == "expense":
            children = [a for a in all_accounts if a.parent_id == candidate.id and not a.is_group and a.kind == "expense"]
            if children:
                group, leaf = candidate, children[0]
                break
    if group is None or leaf is None:
        pytest.skip("Kein Aufwand-Gruppe/Blatt-Paar im Kontenrahmen")
    finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=group.public_id,
        title="Gruppenbudget", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    _book_tx(db, bank, "-150.00", leaf.id)  # 15 000 auf dem Blatt -> Gruppe über 10 000
    _flush_triggers(db)
    db.flush()
    signal = budget_service.account_signal(db, book, year, leaf.id)
    assert signal is not None and signal.over_budget is True
    assert signal.account_id == group.id  # die Gruppe, nicht das Blatt
    assert signal.budget_rappen == 10_000 and signal.remaining_rappen == -5_000


def test_manual_budget_blocked_on_decision_line(db):
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    account = accounts["material"]
    finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=account.public_id,
        title="Material", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    budget = budget_service.get_budget(db, book.id, year.id)
    with pytest.raises(BudgetError) as exc:
        budget_service.set_line(db, budget, account.public_id, amount_rappen=9_999, note=None, actor_user_id=admin.user_id)
    assert exc.value.code == "decision_managed"
    with pytest.raises(BudgetError) as exc2:
        budget_service.remove_line(db, budget, account.public_id, actor_user_id=admin.user_id)
    assert exc2.value.code == "decision_managed"


def test_update_decision_syncs_budget_line_and_amount(db):
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    account = accounts["material"]
    decision = finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=account.public_id,
        title="Material", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    finance_decision_service.update_decision(db, decision, amount_rappen=25_000, actor_user_id=admin.user_id)
    db.flush()
    budget = budget_service.get_budget(db, book.id, year.id)
    line = db.scalar(select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == account.id))
    assert int(line.amount_rappen) == 25_000


def test_update_decision_account_change_moves_budget_line(db):
    """Konto eines Beschlusses wechseln: die Summenzeile des alten Kontos verschwindet (verwaist), die des
    neuen entsteht - der Trigger rechnet beide Seiten neu."""
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    old_acc = accounts["material"]
    new_acc = accounts["pfila_food"]
    decision = finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=old_acc.public_id,
        title="Kredit", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    finance_decision_service.update_decision(
        db, decision, account_public_id=new_acc.public_id, actor_user_id=admin.user_id,
    )
    db.flush()
    db.expire_all()
    budget = budget_service.get_budget(db, book.id, year.id)
    old_line = db.scalar(select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == old_acc.id))
    new_line = db.scalar(select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == new_acc.id))
    assert old_line is None
    assert new_line is not None and int(new_line.amount_rappen) == 10_000 and new_line.decision_id == decision.id


def test_freeze_on_close_then_immutable(db):
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    account = accounts["material"]
    decision = finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=account.public_id,
        title="Material", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    frozen = finance_decision_service.freeze_for_protocol(db, protocol)
    assert frozen == 1
    db.refresh(decision)
    assert decision.status == "decided" and decision.decided_at is not None
    # Idempotent: ein zweiter Lauf friert nichts mehr ein.
    assert finance_decision_service.freeze_for_protocol(db, protocol) == 0
    with pytest.raises(DecisionError) as exc:
        finance_decision_service.update_decision(db, decision, amount_rappen=1, actor_user_id=admin.user_id)
    assert exc.value.code == "decided_frozen"
    with pytest.raises(DecisionError):
        finance_decision_service.delete_decision(db, decision, actor_user_id=admin.user_id)


def test_delete_decision_removes_budget_line(db):
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    account = accounts["material"]
    decision = finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=account.public_id,
        title="Material", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    budget = budget_service.get_budget(db, book.id, year.id)
    finance_decision_service.delete_decision(db, decision, actor_user_id=admin.user_id)
    db.flush()
    assert db.scalar(select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == account.id)) is None
    assert db.get(FinanceDecision, decision.id) is None


# ── DB-Guards / Validierung ─────────────────────────────────────────────────────


def test_decision_takes_over_manual_budget_with_hint(db):
    """Paket 2b (iii): statt Ablehnung übernimmt der erste Beschluss ein bestehendes manuelles Budget
    desselben Kontos - die Zeile wird auf ``source = decision`` umgestellt und mit dem Beschluss
    verknüpft; der Beschluss merkt sich den Hinweis ``replaced_manual_budget``."""
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    account = accounts["material"]
    # Manuelles Budget zuerst setzen.
    budget = budget_service.ensure_budget(db, tenant.id, book.id, year.id, actor_user_id=admin.user_id)
    manual = budget_service.set_line(db, budget, account.public_id, amount_rappen=5_000, note="manuell", actor_user_id=admin.user_id)
    db.flush()
    assert manual.decision_id is None
    decision = finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=account.public_id,
        title="Material", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    db.expire_all()
    line = db.scalar(select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == account.id))
    # Dieselbe (ehemals manuelle) Zeile, jetzt auf den Beschluss umgestellt und auf dessen Betrag.
    assert line is not None and line.decision_id == decision.id
    assert int(line.amount_rappen) == 10_000
    assert decision.replaced_manual_budget is True
    # Zweiter Beschluss auf demselben Konto übernimmt kein manuelles Budget mehr.
    e2 = make_protocol_element(db, protocol.id, sort_index=1)
    second = finance_decision_service.create_decision(
        db, tenant.id, e2, book, year, account_public_id=account.public_id,
        title="Nachtrag", amount_rappen=3_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    assert second.replaced_manual_budget is False


def test_multiple_decisions_sum_into_budget_line(db):
    """Paket 2b (ii): mehrere Beschlüsse je Konto/Jahr summieren sich (Nachtragskredit). Unabhängige
    Nachrechnung: die summierte Budgetzeile = Summe der ``finance_decision``-Beträge."""
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    account = accounts["material"]
    amounts = [10_000, 3_500, 1_250, 90]
    decisions = []
    for i, amount in enumerate(amounts):
        el = element if i == 0 else make_protocol_element(db, protocol.id, sort_index=i)
        decisions.append(finance_decision_service.create_decision(
            db, tenant.id, el, book, year, account_public_id=account.public_id,
            title=f"Beschluss {i}", amount_rappen=amount, note=None, actor_user_id=admin.user_id,
        ))
        db.flush()
    db.expire_all()
    budget = budget_service.get_budget(db, book.id, year.id)
    line = db.scalar(select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == account.id))
    # Unabhängige Nachrechnung direkt aus den Beschluss-Zeilen.
    ref = db.scalar(select(func.coalesce(func.sum(FinanceDecision.amount_rappen), 0)).where(
        FinanceDecision.book_id == book.id, FinanceDecision.fiscal_year_id == year.id,
        FinanceDecision.ledger_account_id == account.id,
    ))
    assert int(line.amount_rappen) == int(ref) == sum(amounts)
    # Genau eine Zeile je Konto (uq_budget_line_account bleibt), decision_id = kleinste Beschluss-Id.
    assert line.decision_id == min(d.id for d in decisions)
    # comparison() zeigt die Gesamtsumme und den eigenen Betrag je Beschluss, plus den Verlauf.
    comp = finance_decision_service.comparison(db, decisions[1])
    assert comp.budget_rappen == sum(amounts)
    assert comp.decision_amount_rappen == amounts[1]
    assert [s.amount_rappen for s in comp.supplements] == amounts
    assert sum(1 for s in comp.supplements if s.is_current) == 1


def test_delete_one_supplement_keeps_remaining_sum(db):
    """Einen Nachtrag löschen reduziert die Summe; die Zeile bleibt, solange ein Beschluss bleibt.
    Erst der letzte entfernt sie (FK-CASCADE räumt ab, der Trigger legt sie aus dem Rest neu an)."""
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    account = accounts["material"]
    e2 = make_protocol_element(db, protocol.id, sort_index=1)
    d1 = finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=account.public_id,
        title="Kredit", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    d2 = finance_decision_service.create_decision(
        db, tenant.id, e2, book, year, account_public_id=account.public_id,
        title="Nachtrag", amount_rappen=4_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    budget = budget_service.get_budget(db, book.id, year.id)

    def _line():
        db.expire_all()
        return db.scalar(select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == account.id))

    assert int(_line().amount_rappen) == 14_000
    # d1 (die kleinste, als decision_id eingetragene) löschen: Zeile bleibt, Summe = d2.
    finance_decision_service.delete_decision(db, d1, actor_user_id=admin.user_id)
    db.flush()
    line = _line()
    assert line is not None and int(line.amount_rappen) == 4_000 and line.decision_id == d2.id
    # letzten löschen: Zeile verschwindet.
    finance_decision_service.delete_decision(db, d2, actor_user_id=admin.user_id)
    db.flush()
    assert _line() is None


def test_element_delete_recomputes_sum(db):
    """Löschen des Protokoll-Elements (FK-CASCADE auf finance_decision) rechnet die Summe über den
    Trigger neu - auch ohne den Dienst."""
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    account = accounts["material"]
    e2 = make_protocol_element(db, protocol.id, sort_index=1)
    finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=account.public_id,
        title="Kredit", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    finance_decision_service.create_decision(
        db, tenant.id, e2, book, year, account_public_id=account.public_id,
        title="Nachtrag", amount_rappen=4_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    budget = budget_service.get_budget(db, book.id, year.id)
    db.delete(element)  # ein Element -> ein Beschluss weg
    db.flush()
    db.expire_all()
    line = db.scalar(select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == account.id))
    assert line is not None and int(line.amount_rappen) == 4_000


def test_delete_non_representative_supplement_lowers_sum(db):
    """Einen Nachtrag löschen, der NICHT der eingetragene (kleinste) Beschluss ist: die Summe sinkt, die
    Zeile und ihr decision_id (= kleinste Id) bleiben. Deckt den UPDATE-nach-unten-Zweig des Triggers ab."""
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    account = accounts["material"]
    e2 = make_protocol_element(db, protocol.id, sort_index=1)
    d1 = finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=account.public_id,
        title="Kredit", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    d2 = finance_decision_service.create_decision(
        db, tenant.id, e2, book, year, account_public_id=account.public_id,
        title="Nachtrag", amount_rappen=4_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    budget = budget_service.get_budget(db, book.id, year.id)
    # d2 (NICHT die kleinste) löschen -> Summe = d1, decision_id bleibt d1.
    finance_decision_service.delete_decision(db, d2, actor_user_id=admin.user_id)
    db.flush()
    db.expire_all()
    line = db.scalar(select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == account.id))
    assert line is not None and int(line.amount_rappen) == 10_000 and line.decision_id == d1.id


def test_whole_protocol_delete_recomputes_multi_row_cascade(db):
    """Ganzes Protokoll löschen (Mehrfach-CASCADE in EINER Anweisung) mit zwei Beschlüssen auf demselben
    Konto: die summierte Zeile verschwindet (Reihenfolge-Unabhängigkeit des Triggers)."""
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    account = accounts["material"]
    e2 = make_protocol_element(db, protocol.id, sort_index=1)
    finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=account.public_id,
        title="Kredit", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    finance_decision_service.create_decision(
        db, tenant.id, e2, book, year, account_public_id=account.public_id,
        title="Nachtrag", amount_rappen=4_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    budget = budget_service.get_budget(db, book.id, year.id)
    # Beide Elemente in EINER Anweisung löschen -> zwei finance_decision-Zeilen per CASCADE weg (Mehrfach).
    db.execute(text("DELETE FROM protocol_element WHERE protocol_id = :p"), {"p": protocol.id})
    db.flush()
    db.expire_all()
    assert db.scalar(select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == account.id)) is None
    assert db.scalar(select(func.count(FinanceDecision.id)).where(FinanceDecision.book_id == book.id)) == 0


def test_update_account_change_onto_manual_budget_sets_hint(db):
    """Ein Entwurf wird auf ein Konto umgehängt, das bereits ein manuelles Budget hat: der Beschluss
    übernimmt es und setzt den Hinweis replaced_manual_budget (keine stille Datenänderung)."""
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    acc_a = accounts["material"]
    acc_b = accounts["pfila_food"]
    budget = budget_service.ensure_budget(db, tenant.id, book.id, year.id, actor_user_id=admin.user_id)
    budget_service.set_line(db, budget, acc_b.public_id, amount_rappen=7_000, note=None, actor_user_id=admin.user_id)
    db.flush()
    decision = finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=acc_a.public_id,
        title="Kredit", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    assert decision.replaced_manual_budget is False
    finance_decision_service.update_decision(db, decision, account_public_id=acc_b.public_id, actor_user_id=admin.user_id)
    db.flush()
    db.expire_all()
    assert decision.replaced_manual_budget is True
    line = db.scalar(select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == acc_b.id))
    assert line is not None and line.decision_id == decision.id and int(line.amount_rappen) == 10_000


def test_element_delete_cascades_budget_line(db):
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    account = accounts["material"]
    decision = finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=account.public_id,
        title="Material", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    budget = budget_service.get_budget(db, book.id, year.id)
    decision_id = decision.id
    # Protokoll-Element löschen -> Beschluss (FK CASCADE) und abgeleitete Budgetzeile (FK CASCADE) weg.
    db.delete(element)
    db.flush()
    db.expire_all()
    assert db.get(FinanceDecision, decision_id) is None
    assert db.scalar(
        select(BudgetLine).where(BudgetLine.budget_id == budget.id, BudgetLine.ledger_account_id == account.id)
    ) is None


def test_balance_account_rejected(db):
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    # Ein Bilanzkonto (Geldkonto Bank) ist kein Ertrags-/Aufwandkonto.
    cash_account = db.scalar(
        select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.kind == "asset").limit(1)
    )
    assert cash_account is not None
    with pytest.raises(DecisionError) as exc:
        finance_decision_service.create_decision(
            db, tenant.id, element, book, year, account_public_id=cash_account.public_id,
            title="Falsch", amount_rappen=1000, note=None, actor_user_id=admin.user_id,
        )
    assert exc.value.code == "account_kind"


def test_tenant_isolation(db):
    tenant_a, admin_a, book_a, year_a, accounts_a, protocol_a, element_a, bank_a = _setup(db, name="A")
    decision = finance_decision_service.create_decision(
        db, tenant_a.id, element_a, book_a, year_a, account_public_id=accounts_a["material"].public_id,
        title="Material", amount_rappen=10_000, note=None, actor_user_id=admin_a.user_id,
    )
    db.flush()
    tenant_b, admin_b, *_ = _setup(db, name="B")
    # Mandant B sieht den Beschluss von A nicht (RLS-gescopter Lookup).
    assert finance_decision_service.get_decision(db, tenant_b.id, decision.public_id) is None
    assert finance_decision_service.get_decision(db, tenant_a.id, decision.public_id) is not None


def test_tx_decision_other_book_rejected(db):
    tenant, admin, book, year, accounts, protocol, element, bank = _setup(db)
    decision = finance_decision_service.create_decision(
        db, tenant.id, element, book, year, account_public_id=accounts["material"].public_id,
        title="Material", amount_rappen=10_000, note=None, actor_user_id=admin.user_id,
    )
    db.flush()
    # Zweites Buch mit eigenem Geldkonto; eine Buchung dort mit Bezug auf den Beschluss (anderes Buch)
    # muss der Trigger HX013 ablehnen.
    book2 = finance_book_service.create_book(
        db, tenant.id, name="Lager", method="cashbook", chart=None, currency=None, actor_user_id=admin.user_id
    )
    db.flush()
    other_cash = make_finance_account(db, tenant.id, "Lagerkasse", book_id=book2.id)
    with pytest.raises(DBAPIError):
        _book_tx(db, other_cash, "-50.00", None, decision_id=decision.id)
        _flush_triggers(db)
        db.flush()
    db.rollback()
