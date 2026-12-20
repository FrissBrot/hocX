"""Buchübergreifende Umbuchung / Innentransfer (Paket 5, 1.18) - Dienstlogik + Elimination.

Qualitätsregel Finanzen: Rappen-Ganzzahlen, Invariante (Summe über die Gruppe = 0, genau zwei Bücher),
unabhängige Nachrechnung (ein Innentransfer verschiebt Liquidität zwischen den Büchern, lässt die
Gesamtliquidität und die konsolidierten Summen aber unverändert - die Gegenpositionen eliminieren
sich). Atomarität und Jahressperre je Buch werden hier geprüft; die Route-/Rechte-Fälle in
``test_finance_transfer_api.py``.
"""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import func, select, text

from app.models.entities import FinanceTransaction, FiscalYear, LedgerAccount
from app.services import (
    accounting_reports,
    finance_book_service,
    finance_transfer_service,
    fiscal_year_service,
    ledger_service,
)
from app.services.event_service import swiss_today
from app.services.finance_transfer_service import TransferError
from tests.factories import DEFAULT_TEST_FEATURES, GRANDFATHERED_FEATURES, make_current_user, make_finance_account, make_tenant

TODAY = swiss_today()


def _flush_triggers(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _enable_double(db, book):
    book.method, book.chart = "double", "jugendverein"
    ledger_service.ensure_chart(db, book.id)
    ledger_service.apply_template(db, book.id, "jugendverein")
    db.flush()


def _ensure_year(db, book) -> FiscalYear:
    fiscal_year_service.ensure_years(db, book.tenant_id, book.id, upto=TODAY, since=TODAY)
    return db.scalar(
        select(FiscalYear).where(FiscalYear.book_id == book.id, FiscalYear.start_date <= TODAY, FiscalYear.end_date >= TODAY)
    )


def _two_books(db, name="Transfer"):
    """Organisation mit zwei doppisch geführten Büchern und je einem Geldkonto; Hauptkasse mit 500.00."""
    tenant = make_tenant(db, name, features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    main = finance_book_service.ensure_default(db, tenant.id)
    main_cash = make_finance_account(db, tenant.id, "Hauptkasse", book_id=main.id)
    _enable_double(db, main)
    lager = finance_book_service.create_book(db, tenant.id, name="Lagerkasse", method="double", chart="jugendverein", currency=None, actor_user_id=admin.user_id)
    _enable_double(db, lager)
    lager_cash = make_finance_account(db, tenant.id, "Lagerkasse-Konto", book_id=lager.id)
    main_year = _ensure_year(db, main)
    lager_year = _ensure_year(db, lager)
    opening = db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == main.id, LedgerAccount.template_key == "opening"))
    db.execute(
        text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) VALUES (:a, 500.00, 'Start', :on, :c)"),
        {"a": main_cash.id, "on": TODAY, "c": opening},
    )
    _flush_triggers(db)
    return tenant, admin, main, main_cash, main_year, lager, lager_cash, lager_year


def _group_net_rappen(db, transfer_group):
    return int(db.scalar(select(func.coalesce(func.sum(func.round(FinanceTransaction.amount * 100)), 0)).where(FinanceTransaction.transfer_group == transfer_group)))


def test_create_transfer_two_linked_legs_net_zero(db):
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    result = finance_transfer_service.create_transfer(
        db, tenant.id, actor_user_id=admin.user_id, amount_rappen=20_000,
        from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id, from_book_id=main.public_id, to_book_id=lager.public_id, on=TODAY, description="Übertrag",
    )
    _flush_triggers(db)
    legs = list(db.scalars(select(FinanceTransaction).where(FinanceTransaction.transfer_group == result.transfer_group)))
    assert len(legs) == 2
    assert {leg.book_id for leg in legs} == {main.id, lager.id}
    assert _group_net_rappen(db, result.transfer_group) == 0
    for leg in legs:
        cat = db.get(LedgerAccount, leg.category_id)
        assert cat.template_key == "transfer" and cat.kind == "clearing"
    out = next(leg for leg in legs if leg.book_id == main.id)
    inc = next(leg for leg in legs if leg.book_id == lager.id)
    assert int(out.amount * 100) == -20_000 and int(inc.amount * 100) == 20_000
    assert finance_transfer_service.transfer_consistency(db, tenant.id) == []
    assert ledger_service.verify(db, tenant.id).ok


def test_transfer_moves_liquidity_but_keeps_total(db):
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    before = accounting_reports.liquidity_total(db, tenant.id, currency="CHF", as_of=TODAY).total_rappen
    finance_transfer_service.create_transfer(
        db, tenant.id, actor_user_id=admin.user_id, amount_rappen=20_000,
        from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id, from_book_id=main.public_id, to_book_id=lager.public_id, on=TODAY, description="Übertrag",
    )
    _flush_triggers(db)
    liq = accounting_reports.liquidity_total(db, tenant.id, currency="CHF", as_of=TODAY)
    by_name = {b.book_name: b.balance_rappen for b in liq.books}
    assert by_name["Hauptbuch"] == 50_000 - 20_000
    assert by_name["Lagerkasse"] == 20_000
    assert liq.total_rappen == before


def test_consolidation_eliminates_internal_transfer(db):
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    before_bs = accounting_reports.consolidated_balance_sheet(db, tenant.id, currency="CHF", as_of=TODAY)
    before_is = accounting_reports.consolidated_income_statement(db, tenant.id, currency="CHF", start=date(TODAY.year, 1, 1), end=TODAY)
    finance_transfer_service.create_transfer(
        db, tenant.id, actor_user_id=admin.user_id, amount_rappen=20_000,
        from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id, from_book_id=main.public_id, to_book_id=lager.public_id, on=TODAY, description="Übertrag",
    )
    _flush_triggers(db)
    after_bs = accounting_reports.consolidated_balance_sheet(db, tenant.id, currency="CHF", as_of=TODAY)
    after_is = accounting_reports.consolidated_income_statement(db, tenant.id, currency="CHF", start=date(TODAY.year, 1, 1), end=TODAY)
    assert after_bs.assets_total_rappen == before_bs.assets_total_rappen
    assert after_bs.liabilities_total_rappen == before_bs.liabilities_total_rappen
    assert after_bs.difference_rappen == 0 and after_bs.balanced
    assert after_bs.internal_transfer_rappen == 20_000
    assert after_is.income_total_rappen == before_is.income_total_rappen
    assert after_is.expense_total_rappen == before_is.expense_total_rappen
    assert after_is.result_total_rappen == before_is.result_total_rappen
    assert after_is.internal_transfer_rappen == 20_000


def test_reverse_transfer_cancels_both_legs(db):
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    result = finance_transfer_service.create_transfer(
        db, tenant.id, actor_user_id=admin.user_id, amount_rappen=20_000,
        from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id, from_book_id=main.public_id, to_book_id=lager.public_id, on=TODAY, description="Übertrag",
    )
    _flush_triggers(db)
    rev = finance_transfer_service.reverse_transfer(
        db, tenant.id, actor_user_id=admin.user_id, transfer_group=result.transfer_group, reason="Versehen", today=TODAY,
    )
    _flush_triggers(db)
    assert len(rev.reversals) == 2
    assert _group_net_rappen(db, result.transfer_group) == 0
    liq = accounting_reports.liquidity_total(db, tenant.id, currency="CHF", as_of=TODAY)
    by_name = {b.book_name: b.balance_rappen for b in liq.books}
    assert by_name["Hauptbuch"] == 50_000 and by_name["Lagerkasse"] == 0
    with pytest.raises(TransferError) as exc:
        finance_transfer_service.reverse_transfer(db, tenant.id, actor_user_id=admin.user_id, transfer_group=result.transfer_group, reason="nochmal", today=TODAY)
    assert exc.value.code == "already_reversed"
    assert finance_transfer_service.transfer_consistency(db, tenant.id) == []
    assert ledger_service.verify(db, tenant.id).ok


def test_reversed_transfer_drops_out_of_consolidation_figure(db):
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    result = finance_transfer_service.create_transfer(
        db, tenant.id, actor_user_id=admin.user_id, amount_rappen=20_000,
        from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id, from_book_id=main.public_id, to_book_id=lager.public_id, on=TODAY, description="Übertrag",
    )
    _flush_triggers(db)
    assert accounting_reports.consolidated_balance_sheet(db, tenant.id, currency="CHF", as_of=TODAY).internal_transfer_rappen == 20_000
    finance_transfer_service.reverse_transfer(db, tenant.id, actor_user_id=admin.user_id, transfer_group=result.transfer_group, reason="Versehen", today=TODAY)
    _flush_triggers(db)
    # Nach dem Storno fällt der Transfer aus dem eliminierten Volumen heraus
    after = accounting_reports.consolidated_balance_sheet(db, tenant.id, currency="CHF", as_of=TODAY)
    after_is = accounting_reports.consolidated_income_statement(db, tenant.id, currency="CHF", start=date(TODAY.year, 1, 1), end=TODAY)
    assert after.internal_transfer_rappen == 0
    assert after_is.internal_transfer_rappen == 0


def test_cross_scope_transfer_not_eliminated(db):
    """Transfer double -> cashbook: das double-Bein mindert die konsolidierten Aktiven (kein Gegenbein
    im Kreis), internal_transfer_rappen bleibt 0 (keine Elimination über den Kreis hinaus)."""
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    bar = finance_book_service.create_book(db, tenant.id, name="Barkasse", method="cashbook", chart=None, currency=None, actor_user_id=admin.user_id)
    bar_cash = make_finance_account(db, tenant.id, "Barkasse-Konto", book_id=bar.id)
    _ensure_year(db, bar)
    _flush_triggers(db)
    before = accounting_reports.consolidated_balance_sheet(db, tenant.id, currency="CHF", as_of=TODAY)
    finance_transfer_service.create_transfer(
        db, tenant.id, actor_user_id=admin.user_id, amount_rappen=15_000,
        from_account_id=main_cash.public_id, to_account_id=bar_cash.public_id, from_book_id=main.public_id, to_book_id=bar.public_id, on=TODAY, description="an Barkasse",
    )
    _flush_triggers(db)
    after = accounting_reports.consolidated_balance_sheet(db, tenant.id, currency="CHF", as_of=TODAY)
    assert after.internal_transfer_rappen == 0  # Gegenbein liegt im Kassenbuch, nicht im Konsolidierungskreis
    assert after.assets_total_rappen == before.assets_total_rappen - 15_000  # double-Bein mindert die Aktiven


def test_foreign_currency_legs_not_counted_in_chf_figure(db):
    """Fremdwährungs-Geldkonten (EUR) in CHF-Büchern: ihre Innentransfer-Beine werden nach Währung
    gefiltert und dürfen nicht als CHF ins eliminierte Volumen zählen (Medium-Fund Review). Zum Beleg
    läuft parallel ein CHF-Transfer, der sehr wohl zählt."""
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    main_eur = make_finance_account(db, tenant.id, "Haupt-EUR", book_id=main.id, currency_label="EUR")
    lager_eur = make_finance_account(db, tenant.id, "Lager-EUR", book_id=lager.id, currency_label="EUR")
    _flush_triggers(db)
    finance_transfer_service.create_transfer(
        db, tenant.id, actor_user_id=admin.user_id, amount_rappen=20_000,
        from_account_id=main_eur.public_id, to_account_id=lager_eur.public_id, from_book_id=main.public_id, to_book_id=lager.public_id, on=TODAY, description="EUR Übertrag",
    )
    finance_transfer_service.create_transfer(
        db, tenant.id, actor_user_id=admin.user_id, amount_rappen=10_000,
        from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id, from_book_id=main.public_id, to_book_id=lager.public_id, on=TODAY, description="CHF Übertrag",
    )
    _flush_triggers(db)
    chf = accounting_reports.consolidated_balance_sheet(db, tenant.id, currency="CHF", as_of=TODAY)
    # Nur der CHF-Transfer zählt; die EUR-Beine (Fremdwährung) sind nach Währung ausgefiltert.
    assert chf.internal_transfer_rappen == 10_000


def test_rejects_archived_book(db):
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    lager.is_archived = True
    db.flush()
    with pytest.raises(TransferError) as exc:
        finance_transfer_service.create_transfer(
            db, tenant.id, actor_user_id=admin.user_id, amount_rappen=10_000,
            from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id, from_book_id=main.public_id, to_book_id=lager.public_id, on=TODAY, description="x",
        )
    assert exc.value.code == "book_archived"


def test_rejects_same_book_same_account_and_bad_amount(db):
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    second_main = make_finance_account(db, tenant.id, "Hauptkasse 2", book_id=main.id)
    db.flush()
    cases = [
        (dict(amount_rappen=0, from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id, from_book_id=main.public_id, to_book_id=lager.public_id), "amount_not_positive"),
        (dict(amount_rappen=-5, from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id, from_book_id=main.public_id, to_book_id=lager.public_id), "amount_not_positive"),
        (dict(amount_rappen=100, from_account_id=main_cash.public_id, to_account_id=main_cash.public_id, from_book_id=main.public_id, to_book_id=main.public_id), "same_account"),
        (dict(amount_rappen=100, from_account_id=main_cash.public_id, to_account_id=second_main.public_id, from_book_id=main.public_id, to_book_id=main.public_id), "same_book"),
    ]
    for kwargs, code in cases:
        with pytest.raises(TransferError) as exc:
            finance_transfer_service.create_transfer(db, tenant.id, actor_user_id=admin.user_id, on=TODAY, description="x", **kwargs)
        assert exc.value.code == code


def test_rejects_account_not_in_declared_book(db):
    """Buch-Konto-Treue (Bugfix 1.18): ein nach einem Buchwechsel stehengebliebenes/fremdes Konto, das
    nicht zum angegebenen Buch gehört, wird abgelehnt - beide Seiten -, damit nie im falschen Buch
    gebucht wird. Das korrekte Gegenstück beweist, dass gültige Transfers unberührt bleiben."""
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    other_tenant_main = _two_books(db, name="Transfer 3")[2]
    # Von-Seite: Konto aus Buch "main", aber als Buch wird "lager" angegeben -> Ablehnung.
    with pytest.raises(TransferError) as exc:
        finance_transfer_service.create_transfer(
            db, tenant.id, actor_user_id=admin.user_id, amount_rappen=10_000,
            from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id,
            from_book_id=lager.public_id, to_book_id=lager.public_id, on=TODAY, description="stale",
        )
    assert exc.value.code == "from_account_book_mismatch"
    # Nach-Seite: Konto aus Buch "lager", aber als Buch wird "main" angegeben -> Ablehnung.
    with pytest.raises(TransferError) as exc:
        finance_transfer_service.create_transfer(
            db, tenant.id, actor_user_id=admin.user_id, amount_rappen=10_000,
            from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id,
            from_book_id=main.public_id, to_book_id=main.public_id, on=TODAY, description="stale",
        )
    assert exc.value.code == "to_account_book_mismatch"
    # Fremdes Buch (anderer Mandant) ist wie ein unbekanntes Buch: dieselbe Ablehnung, kein Orakel.
    with pytest.raises(TransferError) as exc:
        finance_transfer_service.create_transfer(
            db, tenant.id, actor_user_id=admin.user_id, amount_rappen=10_000,
            from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id,
            from_book_id=other_tenant_main.public_id, to_book_id=lager.public_id, on=TODAY, description="fremd",
        )
    assert exc.value.code == "from_account_book_mismatch"
    # Nichts gebucht (Abweisung vor jedem Schreiben).
    assert db.scalar(select(func.count()).select_from(FinanceTransaction).where(FinanceTransaction.transfer_group.is_not(None))) == 0
    # Gegenprobe: korrekte Bücher -> Transfer geht durch.
    ok = finance_transfer_service.create_transfer(
        db, tenant.id, actor_user_id=admin.user_id, amount_rappen=10_000,
        from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id,
        from_book_id=main.public_id, to_book_id=lager.public_id, on=TODAY, description="ok",
    )
    _flush_triggers(db)
    assert _group_net_rappen(db, ok.transfer_group) == 0


def test_year_lock_per_book_blocks_transfer_atomically(db):
    tenant, admin, main, main_cash, _my, lager, lager_cash, lager_year = _two_books(db)
    # Lagerkasse-Jahr abschliessen -> Transfer am heutigen Datum muss scheitern, bevor etwas gebucht wird
    fiscal_year_service.close_year(db, lager.tenant_id, lager.id, lager_year.public_id, actor_user_id=admin.user_id, today=TODAY)
    _flush_triggers(db)
    with pytest.raises(TransferError) as exc:
        finance_transfer_service.create_transfer(
            db, tenant.id, actor_user_id=admin.user_id, amount_rappen=10_000,
            from_account_id=main_cash.public_id, to_account_id=lager_cash.public_id, from_book_id=main.public_id, to_book_id=lager.public_id, on=TODAY, description="x",
        )
    assert exc.value.code == "fiscal_year_closed"
    # Atomarität: keine einzige transfer_group-Buchung entstanden
    assert db.scalar(select(func.count()).select_from(FinanceTransaction).where(FinanceTransaction.transfer_group.is_not(None))) == 0


def test_foreign_tenant_account_not_found(db):
    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db)
    _o, _oa, _om, other_cash, _omy, _ol, _olc, _oly = _two_books(db, name="Transfer 2")
    with pytest.raises(TransferError) as exc:
        finance_transfer_service.create_transfer(
            db, tenant.id, actor_user_id=admin.user_id, amount_rappen=100,
            from_account_id=main_cash.public_id, to_account_id=other_cash.public_id, from_book_id=main.public_id, to_book_id=lager.public_id, on=TODAY, description="x",
        )
    assert exc.value.code == "account_not_found"
