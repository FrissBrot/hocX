"""Richtigkeit der Finanz-Lese-Sichten des KI-Assistenten (Paket FK, Migration 1780).

Finanzregel «null Fehler» (1.18): die Zahlen der Sichten werden unabhängig nachgerechnet - einmal
gegen den Produkt-Bericht (``accounting_reports.income_statement``) und einmal gegen eine
Roh-Referenz direkt auf ``ledger_line``/``invoice`` (kein Werkzeug-/Berichtscode). Die Sichten sind
mandantengebunden (``hocx_rls_tenant()``); darum bindet jeder Test den Mandanten.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from app.core.tenant_scope import bind_tenant_scope
from app.services import accounting_reports
from tests.test_accounting_reports import _raw_signed, _setup_jungwacht

pytestmark = pytest.mark.serial


def _year_rows(db, tenant_id: int) -> list[dict]:
    bind_tenant_scope(db, tenant_id)
    try:
        return [dict(r) for r in db.execute(text(
            "SELECT book_name, fiscal_year_label, ertrag_rappen, aufwand_rappen FROM public.v_assistant_finance_year"
        )).mappings().all()]
    finally:
        bind_tenant_scope(db, None)


def _open_rows(db, tenant_id: int, metric: str) -> list[dict]:
    bind_tenant_scope(db, tenant_id)
    try:
        return [dict(r) for r in db.execute(text(
            "SELECT metric, label, item_count, sum_rappen FROM public.v_assistant_finance_open WHERE metric = :m"
        ), {"m": metric}).mappings().all()]
    finally:
        bind_tenant_scope(db, None)


def test_year_view_matches_income_statement_and_raw_reference(db):
    tenant, _admin, book, year, _accounts, _loan = _setup_jungwacht(db)
    report = accounting_reports.income_statement(db, book, year=year)
    ref = _raw_signed(db, book.id, start=year.start_date, end=year.end_date)

    rows = [r for r in _year_rows(db, tenant.id) if r["fiscal_year_label"] == year.label]
    assert len(rows) == 1, rows
    row = rows[0]
    # Ertrag/Aufwand gegen die Roh-Referenz (income = Haben-Soll, expense = Soll-Haben)
    assert row["ertrag_rappen"] == ref["income"]
    assert row["aufwand_rappen"] == ref["expense"]
    # Ergebnis gegen den Produkt-Bericht
    assert row["ertrag_rappen"] - row["aufwand_rappen"] == report.result_rappen


def test_open_view_invoices_and_account_balance(db):
    from tests import bank_setup

    tenant, bank, book, admin = bank_setup.setup_book(db, "FK Offen")
    # Zwei offene Rechnungen, davon eine überfällig
    future = bank_setup.make_open_invoice(db, book, admin, amount_rappen=12000, name="Noch offen", overdue_days=0)
    overdue = bank_setup.make_open_invoice(db, book, admin, amount_rappen=4995, name="Überfällig", overdue_days=40)
    db.flush()

    open_rows = _open_rows(db, tenant.id, "invoices_open")
    assert len(open_rows) == 1
    assert open_rows[0]["item_count"] == 2
    assert open_rows[0]["sum_rappen"] == future.total_rappen - future.paid_rappen + overdue.total_rappen - overdue.paid_rappen

    overdue_rows = _open_rows(db, tenant.id, "invoices_overdue")
    assert len(overdue_rows) == 1
    assert overdue_rows[0]["item_count"] == 1
    assert overdue_rows[0]["sum_rappen"] == overdue.total_rappen - overdue.paid_rappen

    # Saldo je Geldkonto: Referenz direkt aus den Rohzeilen des Hauptbuchkontos des Geldkontos
    balances = {r["label"]: r["sum_rappen"] for r in _open_rows(db, tenant.id, "account_balance")}
    assert "Bank" in balances, balances
    ref = db.execute(text(
        "SELECT COALESCE(SUM(CASE WHEN la.kind IN ('asset','expense') THEN ll.debit_rappen - ll.credit_rappen "
        "ELSE ll.credit_rappen - ll.debit_rappen END), 0) "
        "FROM public.ledger_account la LEFT JOIN public.ledger_line ll ON ll.ledger_account_id = la.id "
        "JOIN public.finance_account fa ON fa.id = la.finance_account_id "
        "WHERE la.book_id = :b AND fa.name = 'Bank'"
    ), {"b": book.id}).scalar()
    assert balances["Bank"] == ref


def test_views_are_tenant_scoped(db):
    """Zwei Mandanten mit je einem Buch: jede Sicht zeigt nur das eigene Buch (kein Vermischen)."""
    from tests import bank_setup

    tenant_a, _bank_a, _book_a, admin_a = bank_setup.setup_book(db, "FK Mandant A")
    bank_setup.make_open_invoice(db, _book_a, admin_a, amount_rappen=5000, name="A offen", overdue_days=0)
    tenant_b, _bank_b, _book_b, _admin_b = bank_setup.setup_book(db, "FK Mandant B")
    db.flush()

    a_open = _open_rows(db, tenant_a.id, "invoices_open")
    assert len(a_open) == 1 and a_open[0]["item_count"] == 1
    # Mandant B hat keine offene Rechnung und sieht A nie
    assert _open_rows(db, tenant_b.id, "invoices_open") == []
    a_books = {r["label"] for r in _open_rows(db, tenant_a.id, "account_balance")}
    b_books = {r["label"] for r in _open_rows(db, tenant_b.id, "account_balance")}
    # Kontonamen beider Mandanten heissen «Bank», aber je Mandant genau eine Zeile (nicht vermischt)
    assert len(_open_rows(db, tenant_a.id, "account_balance")) == 1
    assert len(_open_rows(db, tenant_b.id, "account_balance")) == 1
    assert a_books == {"Bank"} and b_books == {"Bank"}


# ── Konsolidierte Erfolgsrechnung (1.19 Finanz-Reste C1, Sicht v_assistant_finance_month aus Migration 2280) ───────

from datetime import timedelta  # noqa: E402
from decimal import Decimal  # noqa: E402

from hypothesis import HealthCheck, given, settings  # noqa: E402
from hypothesis import strategies as st  # noqa: E402
from sqlalchemy import select  # noqa: E402

from app.claude_access.sources import finance as finance_source  # noqa: E402
from app.claude_access.tools.finance import consolidated_totals  # noqa: E402
from app.models.entities import LedgerAccount  # noqa: E402
from app.services import finance_book_service, finance_transfer_service, ledger_service  # noqa: E402
from app.services.event_service import swiss_today  # noqa: E402

TODAY = swiss_today()
MONTH = TODAY.replace(day=1)


def _cat(db, book_id: int, key: str) -> int:
    return db.scalar(select(LedgerAccount.id).where(LedgerAccount.book_id == book_id, LedgerAccount.template_key == key))


def _tx(db, account, rappen: int, category_id: int | None) -> None:
    db.execute(text(
        "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
        "VALUES (:a, :amount, 'C1', :on, :c)"
    ), {"a": account.id, "amount": Decimal(rappen) / 100, "on": TODAY, "c": category_id})


def _flush(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _month_rows(db, tenant_id: int):
    bind_tenant_scope(db, tenant_id)
    try:
        return finance_source.finance_month(db, None, month_from=MONTH, month_to=MONTH)
    finally:
        bind_tenant_scope(db, None)


def _org(db, name: str):
    """Zwei double-Bücher (Hauptbuch mit CHF 500.00 Eröffnung, Lagerkasse), ein Kassenbuch «Barkasse» und ein
    archiviertes double-Buch; je ein Geldkonto."""
    from tests.test_finance_transfer_service import _enable_double, _ensure_year, _two_books
    from tests.factories import make_finance_account

    tenant, admin, main, main_cash, _my, lager, lager_cash, _ly = _two_books(db, name)
    bar = finance_book_service.create_book(db, tenant.id, name="Barkasse", method="cashbook", chart=None, currency=None,
                                           actor_user_id=admin.user_id)
    ledger_service.ensure_chart(db, bar.id)
    bar_cash = make_finance_account(db, tenant.id, "Bar-Kasse", book_id=bar.id)
    _ensure_year(db, bar)
    old = finance_book_service.create_book(db, tenant.id, name="Altkasse", method="double", chart="jugendverein",
                                           currency=None, actor_user_id=admin.user_id)
    _enable_double(db, old)
    old_cash = make_finance_account(db, tenant.id, "Alt-Kasse", book_id=old.id)
    _ensure_year(db, old)
    return tenant, admin, (main, main_cash), (lager, lager_cash), (bar, bar_cash), (old, old_cash)


def _transfer(db, tenant, admin, src, dst, rappen: int):
    return finance_transfer_service.create_transfer(
        db, tenant.id, actor_user_id=admin.user_id, amount_rappen=rappen,
        from_account_id=src[1].public_id, to_account_id=dst[1].public_id, from_book_id=src[0].public_id,
        to_book_id=dst[0].public_id, on=TODAY, description="Übertrag",
    )


def _assert_same_as_report(db, tenant_id: int, totals: dict) -> None:
    """Werkzeug-Summe = Produkt-Bericht (gleicher Zeitraum = ganzer Monat), Rappen genau."""
    end = MONTH.replace(year=MONTH.year + MONTH.month // 12, month=MONTH.month % 12 + 1) - timedelta(days=1)
    report = accounting_reports.consolidated_income_statement(db, tenant_id, currency="CHF", start=MONTH, end=end)
    chf = totals.get("CHF", {"books": {}, "cashbooks": {}, "ertrag": 0, "aufwand": 0, "innentransfer": 0})
    assert chf["ertrag"] == report.income_total_rappen
    assert chf["aufwand"] == report.expense_total_rappen
    assert chf["ertrag"] - chf["aufwand"] == report.result_total_rappen
    assert chf["innentransfer"] == report.internal_transfer_rappen
    by_name = {b["name"]: (b["ertrag"], b["aufwand"]) for b in chf["books"].values()}
    for book in report.books:
        assert by_name.get(book.book_name, (0, 0)) == (book.income_rappen, book.expense_rappen), book.book_name
    cash = {b["name"]: (b["ertrag"], b["aufwand"]) for b in chf["cashbooks"].values()}
    for book in report.cashbooks:
        assert cash.get(book.book_name, (0, 0)) == (book.income_rappen, book.expense_rappen), book.book_name


def test_consolidated_month_view_golden_by_hand(db):
    """Von Hand nachgerechnet: Hauptbuch Mitgliederbeiträge +1500.00, Material -120.50; Lagerkasse Spenden +300.00,
    Lagerverpflegung -800.00; Innentransfer Hauptbuch -> Lager 200.00 (zählt), Lager -> Hauptbuch 50.00 storniert
    (zählt nicht); Barkasse (Kassenbuch) +250.00 / -40.00 daneben; archivierte Altkasse Spende +99.00 fehlt.
    Ertrag 1500.00 + 300.00 = 1800.00, Aufwand 120.50 + 800.00 = 920.50, Ergebnis 879.50, Innentransfer 200.00."""
    from tests.factories import make_finance_account

    tenant, admin, main, lager, bar, old = _org(db, "C1 Golden")
    _tx(db, main[1], 150_000, _cat(db, main[0].id, "member_fees"))
    _tx(db, main[1], -12_050, _cat(db, main[0].id, "material"))
    _tx(db, lager[1], 30_000, _cat(db, lager[0].id, "donations"))
    _tx(db, lager[1], -80_000, _cat(db, lager[0].id, "pfila_food"))
    _tx(db, bar[1], 25_000, _cat(db, bar[0].id, "member_fees"))
    _tx(db, bar[1], -4_000, _cat(db, bar[0].id, "material"))
    _tx(db, old[1], 9_900, _cat(db, old[0].id, "donations"))
    # Fremdwährungs-Geldkonto im CHF-Hauptbuch: Ertrag in EUR zählt nirgends (wie der Bericht)
    eur_cash = make_finance_account(db, tenant.id, "Haupt-EUR", book_id=main[0].id, currency_label="EUR")
    _tx(db, eur_cash, 7_700, _cat(db, main[0].id, "donations"))
    _flush(db)
    _transfer(db, tenant, admin, main, lager, 20_000)
    _transfer(db, tenant, admin, main, bar, 3_000)   # ins Kassenbuch: nicht eliminiert (Gruppe nicht ganz double)
    _transfer(db, tenant, admin, lager, old, 1_100)  # ins später archivierte Buch: nicht eliminiert
    _transfer(db, tenant, admin, bar, lager, 700)     # aus dem Kassenbuch: Zufluss in double-Buch, nicht eliminiert
    _transfer(db, tenant, admin, old, main, 400)      # aus dem später archivierten Buch: nicht eliminiert
    back = _transfer(db, tenant, admin, lager, main, 5_000)
    finance_transfer_service.reverse_transfer(db, tenant.id, actor_user_id=admin.user_id,
                                              transfer_group=back.transfer_group, reason="falsch", today=TODAY)
    finance_book_service.set_archived(db, tenant.id, old[0], archived=True, actor_user_id=admin.user_id)
    _flush(db)

    totals = consolidated_totals(_month_rows(db, tenant.id))
    chf = totals["CHF"]
    assert (chf["ertrag"], chf["aufwand"], chf["ertrag"] - chf["aufwand"]) == (180_000, 92_050, 87_950)
    assert chf["innentransfer"] == 20_000
    assert {b["name"]: (b["ertrag"], b["aufwand"]) for b in chf["books"].values()} == {
        "Hauptbuch": (150_000, 12_050), "Lagerkasse": (30_000, 80_000)}
    assert {b["name"]: (b["ertrag"], b["aufwand"]) for b in chf["cashbooks"].values()} == {"Barkasse": (25_000, 4_000)}
    assert set(totals) == {"CHF"}  # EUR-Konto im CHF-Buch erscheint nirgends
    _assert_same_as_report(db, tenant.id, totals)


def test_consolidated_month_view_is_tenant_scoped(db):
    tenant_a, _admin, main_a, _lager, _bar, _old = _org(db, "C1 Mandant A")
    _tx(db, main_a[1], 7_000, _cat(db, main_a[0].id, "member_fees"))
    tenant_b, *_rest = _org(db, "C1 Mandant B")
    _flush(db)
    assert consolidated_totals(_month_rows(db, tenant_a.id))["CHF"]["ertrag"] == 7_000
    assert all(r.ertrag_rappen == 0 for r in _month_rows(db, tenant_b.id))
    bind_tenant_scope(db, None)


_ops = st.lists(
    st.one_of(
        st.tuples(st.just("tx"), st.integers(0, 3), st.sampled_from(("member_fees", "donations", "material", "pfila_food")),
                  st.integers(1, 10**9)),
        st.tuples(st.just("transfer"), st.integers(0, 1), st.booleans(), st.integers(1, 10**9)),
    ),
    min_size=0, max_size=12,
)
_INCOME = {"member_fees", "donations"}


@settings(max_examples=25, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow])
@given(ops=_ops)
def test_consolidated_month_view_matches_report_and_raw_model(db, ops):
    """Hypothesis: zufällige Buchungen in vier Büchern (zwei double, Kassenbuch, archiviert) und Innentransfers (teils
    storniert). Werkzeug-Summe = Produkt-Bericht = einfaches Python-Modell der Regeln (Rappen genau)."""
    tenant, admin, main, lager, bar, old = _org(db, "C1 Property")
    books = [main, lager, bar, old]
    model = {i: [0, 0] for i in range(4)}
    transfer_in = 0
    for op in ops:
        if op[0] == "tx":
            _, idx, key, amount = op
            book, cash = books[idx]
            income = key in _INCOME
            _tx(db, cash, amount if income else -amount, _cat(db, book.id, key))
            model[idx][0 if income else 1] += amount
        else:
            _, direction, reverse, amount = op
            src, dst = (main, lager) if direction == 0 else (lager, main)
            result = _transfer(db, tenant, admin, src, dst, amount)
            if reverse:
                finance_transfer_service.reverse_transfer(db, tenant.id, actor_user_id=admin.user_id,
                                                          transfer_group=result.transfer_group, reason="x", today=TODAY)
            else:
                transfer_in += amount
    finance_book_service.set_archived(db, tenant.id, old[0], archived=True, actor_user_id=admin.user_id)
    _flush(db)

    totals = consolidated_totals(_month_rows(db, tenant.id))
    chf = totals.get("CHF", {"ertrag": 0, "aufwand": 0, "innentransfer": 0, "cashbooks": {}})
    assert chf["ertrag"] == model[0][0] + model[1][0]
    assert chf["aufwand"] == model[0][1] + model[1][1]
    assert chf["innentransfer"] == transfer_in
    cash = {b["name"]: (b["ertrag"], b["aufwand"]) for b in chf["cashbooks"].values()}
    assert cash.get("Barkasse", (0, 0)) == tuple(model[2])
    _assert_same_as_report(db, tenant.id, totals)


def test_consolidated_eur_book_and_two_months(db):
    """Zweite Währung: ein EUR-double-Buch erscheint getrennt und gleich wie der EUR-Bericht; Monatsbereich über zwei
    Monate summiert beide (sofern der Vormonat im selben Geschäftsjahr liegt)."""
    from app.claude_access.tools.finance import _month_range
    from tests.factories import make_finance_account
    from tests.test_finance_transfer_service import _enable_double, _ensure_year

    tenant, admin, main, lager, _bar, _old = _org(db, "C1 EUR")
    eur = finance_book_service.create_book(db, tenant.id, name="Euro-Lager", method="double", chart="jugendverein",
                                           currency="EUR", actor_user_id=admin.user_id)
    _enable_double(db, eur)
    eur_cash = make_finance_account(db, tenant.id, "Euro-Kasse", book_id=eur.id, currency_label="EUR")
    _ensure_year(db, eur)
    _tx(db, eur_cash, 5_050, _cat(db, eur.id, "donations"))
    _tx(db, main[1], 1_000, _cat(db, main[0].id, "member_fees"))
    _flush(db)
    totals = consolidated_totals(_month_rows(db, tenant.id))
    assert totals["EUR"]["ertrag"] == 5_050 and totals["CHF"]["ertrag"] == 1_000
    end = MONTH.replace(year=MONTH.year + MONTH.month // 12, month=MONTH.month % 12 + 1) - timedelta(days=1)
    report = accounting_reports.consolidated_income_statement(db, tenant.id, currency="EUR", start=MONTH, end=end)
    assert report.income_total_rappen == 5_050

    # Bereich über zwei Monate (nur wenn der Vormonat im laufenden Geschäftsjahr liegt)
    if MONTH.month > 1:
        prev = MONTH.replace(month=MONTH.month - 1)
        db.execute(text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
            "VALUES (:a, 12.34, 'Vormonat', :on, :c)"
        ), {"a": main[1].id, "on": prev, "c": _cat(db, main[0].id, "member_fees")})
        _flush(db)
        bind_tenant_scope(db, tenant.id)
        try:
            rows = finance_source.finance_month(db, None, month_from=prev, month_to=MONTH)
        finally:
            bind_tenant_scope(db, None)
        assert consolidated_totals(rows)["CHF"]["ertrag"] == 1_000 + 1_234
        assert consolidated_totals(_month_rows(db, tenant.id))["CHF"]["ertrag"] == 1_000

    # Monatsbereich: Dezember-Übergang, vertauscht, Deckel 36 Monate
    from datetime import date as _d

    assert _month_range("2026-12", "2026-12") == (_d(2026, 12, 1), _d(2026, 12, 1), _d(2026, 12, 31))
    assert _month_range("2027-02", "2026-11") == (_d(2026, 11, 1), _d(2027, 2, 1), _d(2027, 2, 28))
    assert _month_range("2024-01", "2030-12") == (_d(2024, 1, 1), _d(2026, 12, 1), _d(2026, 12, 31))
