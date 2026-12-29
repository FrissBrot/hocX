"""Finanz-Diagramme (FD, hocX 1.18): eine Datenquelle für Statistikseite, Protokoll-Block und PDF.

Qualitätsregel Finanzen (Nutzer 15.12.2026, «absolut keine Fehler»):
- **Unabhängige Nachrechnung:** jede Kennzahl wird im Test ein zweites Mal direkt aus den Rohdaten
  (``ledger_line``/``invoice``) hergeleitet und mit dem Produktcode verglichen (Golden-Werte aus dem
  Jungwacht-Jahr von ``test_accounting_reports``/``test_accounting_golden``).
- **Mandanten-Isolation und Buch-Scoping:** ein fremder Mandant und ein fremdes Buch tauchen nie in
  den Datenpunkten auf.
- **Freeze = Snapshot:** mit festem Bezugsdatum ändert eine spätere Buchung die Zahlen nicht (Beleg
  für das Einfrieren im PDF/Protokoll beim Abschluss).
- **Keine Personendaten:** kein Datenpunkt trägt einen Personennamen; nur Konten-/Gruppen-/Monatswerte.
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select, text

from app.models.entities import FinanceAccount, Invoice, InvoicePayment, LedgerAccount, LedgerEntry, LedgerLine
from app.services import finance_book_service, finance_charts, fiscal_year_service, ledger_service
import pytest
from fastapi import HTTPException

from app.api.routes import finance_charts as fc_routes
from tests.factories import make_current_user, make_finance_account
from tests.test_accounting_reports import TODAY, _setup_jungwacht


def _compute(db, tenant_id, book, *, today=None, consolidated=False, all_books=None, group=None, period="full"):
    today = today or TODAY  # erst beim Aufruf (tests/_swiss_day.py)
    books = finance_book_service.list_books(db, tenant_id) if all_books is None else all_books
    target = [b for b in books if b.method == "double"] if consolidated else [book]
    return finance_charts.compute(
        db, tenant_id, books=target, consolidated=consolidated, all_books=books, currency="CHF", today=today,
        group=group, period=period,
    )


# ── Saldo je Geldkonto: unabhängige Nachrechnung ─────────────────────────────────


def _raw_account_balance(db, book_id, name, as_of):
    """Signierter Saldo eines Geldkontos direkt aus den Rohzeilen (kein Produktcode)."""
    rows = db.execute(
        select(LedgerAccount.kind, LedgerLine.debit_rappen, LedgerLine.credit_rappen)
        .select_from(LedgerLine)
        .join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .join(FinanceAccount, FinanceAccount.id == LedgerAccount.finance_account_id)
        .where(LedgerLine.book_id == book_id, LedgerEntry.entry_date <= as_of, FinanceAccount.name == name)
    ).all()
    total = 0
    for kind, debit, credit in rows:
        total += (debit - credit) if kind in ("asset", "expense") else (credit - debit)
    return total


def test_account_balances_match_golden(db):
    _tenant, _admin, book, _year, _accounts, _loan = _setup_jungwacht(db)
    data = _compute(db, book.tenant_id, book)
    balances = {p.account_name: p.balance_rappen for p in data.account_balances}
    # Golden-Werte wie die Bilanz in test_accounting_reports.
    assert balances["Kasse"] == 137_950
    assert balances["Bank"] == 343_760
    # Unabhängige Nachrechnung direkt aus den Rohzeilen.
    assert balances["Kasse"] == _raw_account_balance(db, book.id, "Kasse", TODAY)
    assert balances["Bank"] == _raw_account_balance(db, book.id, "Bank", TODAY)
    # Keine Personendaten: nur Kontonamen.
    assert set(balances) == {"Kasse", "Bank"}


# ── Gruppen-Jahresvergleich ──────────────────────────────────────────────────────


def test_group_year_matches_income_statement(db):
    _tenant, _admin, book, _year, _accounts, _loan = _setup_jungwacht(db)
    data = _compute(db, book.tenant_id, book)
    income = {p.number: p.current_rappen for p in data.group_year.income}
    expense = {p.number: p.current_rappen for p in data.group_year.expense}
    # Top-Level-Ertragsgruppen (410 Beiträge, 430 Spenden) – Summe = ER-Ertrag 180000.
    assert income["410"] == 150_000 and income["430"] == 30_000
    assert sum(p.current_rappen for p in data.group_year.income) == 180_000
    # Aufwandgruppen (300-Wurzel wird nicht doppelt gezählt); Summe = ER-Aufwand 93290.
    assert sum(p.current_rappen for p in data.group_year.expense) == 93_290
    assert expense.get("330") == 80_000  # Pfingstlager-Gruppe
    # Kein Vorjahr -> prior überall 0.
    assert all(p.prior_rappen == 0 for p in data.group_year.income + data.group_year.expense)


def test_group_year_with_prior(db):
    tenant, _admin, book, year, accounts, _loan = _setup_jungwacht(db)
    # Vorjahr anlegen und eine Spende buchen.
    last = date(TODAY.year - 1, 6, 15)
    fiscal_year_service.ensure_years(db, tenant.id, book.id, upto=TODAY, since=date(TODAY.year - 1, 1, 1))
    bank = db.scalar(select(LedgerAccount).where(LedgerAccount.book_id == book.id, LedgerAccount.template_key == "donations"))
    cash = db.execute(text("SELECT id FROM finance_account WHERE tenant_id=:t AND name='Bank'"), {"t": tenant.id}).scalar_one()
    db.execute(
        text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
             "VALUES (:a, :amount, 'Vorjahr', :on, :c)"),
        {"a": cash, "amount": Decimal("200.00"), "on": last, "c": bank.id},
    )
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    data = _compute(db, tenant.id, book)
    donations = next(p for p in data.group_year.income if p.number == "430")
    assert donations.current_rappen == 30_000
    assert donations.prior_rappen == 20_000  # nur die Vorjahresbuchung


# ── Monatsverlauf ────────────────────────────────────────────────────────────────


def test_month_trend_single_month(db):
    _tenant, _admin, book, _year, _accounts, _loan = _setup_jungwacht(db)
    data = _compute(db, book.tenant_id, book)
    this_month = f"{TODAY.year:04d}-{TODAY.month:02d}"
    by_month = {p.month: p.current_net_rappen for p in data.month_trend}
    # Alle Golden-Buchungen liegen auf TODAY -> das Nettoergebnis steht in diesem Monat.
    assert by_month[this_month] == 86_710
    assert sum(by_month.values()) == 86_710  # kein anderer Monat trägt etwas


# ── Hochrechnung (deterministische Formel) ───────────────────────────────────────


def test_projection_formula(db):
    _tenant, _admin, book, year, _accounts, _loan = _setup_jungwacht(db)
    data = _compute(db, book.tenant_id, book)
    proj = data.projection
    assert proj is not None
    elapsed = (TODAY - year.start_date).days + 1
    total = (year.end_date - year.start_date).days + 1
    assert proj.income_to_date_rappen == 180_000 and proj.expense_to_date_rappen == 93_290
    assert proj.income_projected_rappen == finance_charts._project(180_000, elapsed, total)
    assert proj.expense_projected_rappen == finance_charts._project(93_290, elapsed, total)
    assert proj.result_projected_rappen == proj.income_projected_rappen - proj.expense_projected_rappen


def test_project_helper_bounds():
    assert finance_charts._project(1000, 0, 365) == 1000
    assert finance_charts._project(1000, 365, 365) == 1000
    assert finance_charts._project(1000, 400, 365) == 1000  # über das Jahr hinaus -> Stand selbst
    assert finance_charts._project(1000, 100, 365) == round(1000 * 365 / 100)


# ── Offene/überfällige Posten ────────────────────────────────────────────────────


def _make_invoice(db, tenant_id, book_id, *, total, due, status="issued", number="RB-1", seq=1, issue=None, payments=()):
    """Rechnung + echte Zahlungszeilen (invoice_payment). ``payments`` = Liste (amount_rappen, paid_on).
    Freeze der offenen Posten rechnet aus diesen Zeilen, nicht aus paid_rappen."""
    issue_date = issue if issue is not None else due - timedelta(days=30)
    paid = sum(amount for amount, _on in payments)
    invoice = Invoice(
        tenant_id=tenant_id, book_id=book_id, status=status, number=number, number_year=issue_date.year, number_seq=seq,
        recipient_snapshot={"name": "Hans Muster"}, creditor_snapshot={"name": "Verein"}, currency="CHF",
        total_rappen=total, paid_rappen=paid, issue_date=issue_date, due_date=due, reference_type="NON",
    )
    db.add(invoice)
    db.flush()
    for amount, paid_on in payments:
        db.add(InvoicePayment(tenant_id=tenant_id, invoice_id=invoice.id, amount_rappen=amount, paid_on=paid_on, source="manual"))
    db.flush()
    return invoice


def test_open_items_overdue_and_open(db):
    _tenant, _admin, book, _year, _accounts, _loan = _setup_jungwacht(db)
    overdue_due = TODAY - timedelta(days=40)
    future_due = TODAY + timedelta(days=40)
    # Überfällig, Teilzahlung 4000 vor dem Stichtag -> offen 6000.
    _make_invoice(db, book.tenant_id, book.id, total=10000, due=overdue_due, status="partially_paid", number="RB-1", seq=1,
                  payments=[(4000, overdue_due - timedelta(days=5))])
    # Noch nicht fällig (vor dem Stichtag ausgestellt), unbezahlt -> offen 5000.
    _make_invoice(db, book.tenant_id, book.id, total=5000, due=future_due, number="RB-2", seq=2, issue=TODAY - timedelta(days=5))
    # Vollständig vor dem Stichtag bezahlt -> zählt nicht.
    _make_invoice(db, book.tenant_id, book.id, total=9999, due=overdue_due, status="paid", number="RB-3", seq=3,
                  payments=[(9999, overdue_due)])
    data = _compute(db, book.tenant_id, book)
    overdue_month = f"{overdue_due.year:04d}-{overdue_due.month:02d}"
    future_month = f"{future_due.year:04d}-{future_due.month:02d}"
    by_month = {p.month: p for p in data.open_items}
    assert by_month[overdue_month].overdue_rappen == 6_000 and by_month[overdue_month].open_rappen == 0
    assert by_month[future_month].open_rappen == 5_000 and by_month[future_month].overdue_rappen == 0
    assert sum(p.overdue_rappen + p.open_rappen for p in data.open_items) == 11_000


def test_open_items_frozen_against_future(db):
    """Freeze: weder eine nach dem Stichtag AUSGESTELLTE Rechnung noch eine nach dem Stichtag
    EINGEGANGENE Zahlung verändert den eingefrorenen Stand (as_of = TODAY)."""
    _tenant, _admin, book, _year, _accounts, _loan = _setup_jungwacht(db)
    due = TODAY - timedelta(days=10)
    inv = _make_invoice(db, book.tenant_id, book.id, total=8000, due=due, status="partially_paid", number="RB-F1", seq=1,
                        payments=[(3000, TODAY - timedelta(days=2))])
    # Zukünftige Rechnung (erst nach dem Stichtag ausgestellt) darf nicht auftauchen.
    _make_invoice(db, book.tenant_id, book.id, total=1234, due=TODAY + timedelta(days=20), number="RB-F2", seq=2, issue=TODAY + timedelta(days=5))
    before = _compute(db, book.tenant_id, book, today=TODAY)
    month = f"{due.year:04d}-{due.month:02d}"
    assert {p.month: p.overdue_rappen for p in before.open_items}.get(month) == 5_000  # 8000 − 3000
    assert sum(p.overdue_rappen + p.open_rappen for p in before.open_items) == 5_000  # Zukunfts-Rechnung fehlt
    # Spätere Zahlung (nach dem Stichtag) darf den eingefrorenen Stand nicht senken.
    db.add(InvoicePayment(tenant_id=book.tenant_id, invoice_id=inv.id, amount_rappen=5000, paid_on=TODAY + timedelta(days=3), source="manual"))
    db.flush()
    after = _compute(db, book.tenant_id, book, today=TODAY)
    assert {p.month: p.overdue_rappen for p in after.open_items} == {p.month: p.overdue_rappen for p in before.open_items}


# ── Mandanten-Isolation und Buch-Scoping ─────────────────────────────────────────


def test_tenant_isolation(db):
    _t1, _a1, book1, _y1, _acc1, _l1 = _setup_jungwacht(db)
    _t2, _a2, book2, _y2, _acc2, _l2 = _setup_jungwacht(db)
    data1 = _compute(db, book1.tenant_id, book1, all_books=[book1])
    names = {p.account_name for p in data1.account_balances}
    assert names == {"Kasse", "Bank"}  # nur eigene Konten
    # Buch von Mandant 2 taucht nicht in der Buchliste von Mandant 1 auf.
    assert all(b.public_id != book2.public_id for b in data1.books)


def test_book_scoping_and_consolidation(db):
    tenant, admin, book1, _year, _accounts, _loan = _setup_jungwacht(db)
    # Zweites double-Buch im selben Mandanten mit eigener Kasse + Buchung.
    book2 = finance_book_service.create_book(db, tenant.id, name="Lager", method="double", chart="jugendverein", currency="CHF", actor_user_id=admin.user_id)
    ledger_service.ensure_chart(db, book2.id)
    ledger_service.apply_template(db, book2.id, "jugendverein")
    fiscal_year_service.ensure_years(db, tenant.id, book2.id, upto=TODAY, since=TODAY)
    kasse2 = make_finance_account(db, tenant.id, "Lagerkasse", book_id=book2.id)
    acc2 = {r.template_key: r for r in db.scalars(select(LedgerAccount).where(LedgerAccount.book_id == book2.id, LedgerAccount.template_key.is_not(None)))}
    db.execute(
        text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
             "VALUES (:a, :amount, 'B2', :on, :c)"),
        {"a": kasse2.id, "amount": Decimal("777.00"), "on": TODAY, "c": acc2["donations"].id},
    )
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))

    # Nur Buch 1: Lagerkasse fehlt.
    only1 = _compute(db, tenant.id, book1)
    assert {p.account_name for p in only1.account_balances} == {"Kasse", "Bank"}
    # Konsolidiert: beide Bücher, Lagerkasse mit Buchname.
    cons = _compute(db, tenant.id, book1, consolidated=True)
    names = {p.account_name for p in cons.account_balances}
    assert "Lagerkasse" in names and "Kasse" in names
    assert any(p.book_name == "Lager" for p in cons.account_balances)
    # Konsolidierter Ertrag = Summe beider Bücher (180000 + 77700).
    assert sum(p.current_rappen for p in cons.group_year.income) == 180_000 + 77_700


# ── Freeze = Snapshot ────────────────────────────────────────────────────────────


def test_freeze_is_snapshot(db):
    _tenant, _admin, book, _year, accounts, _loan = _setup_jungwacht(db)
    before = _compute(db, book.tenant_id, book, today=TODAY)
    # Spätere Buchung (nach dem Bezugsdatum) darf den eingefrorenen Stand nicht verändern.
    later = TODAY + timedelta(days=5)
    bank = db.execute(text("SELECT id FROM finance_account WHERE tenant_id=:t AND name='Bank'"), {"t": book.tenant_id}).scalar_one()
    db.execute(
        text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
             "VALUES (:a, :amount, 'spaeter', :on, :c)"),
        {"a": bank, "amount": Decimal("500.00"), "on": later, "c": accounts["donations"].id},
    )
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    after = _compute(db, book.tenant_id, book, today=TODAY)  # gleiches Bezugsdatum
    # Alle vom Ledger abhängigen Datensätze bleiben eingefroren (Saldo, Gruppen, Monatsverlauf, Hochrechnung).
    assert {p.account_name: p.balance_rappen for p in after.account_balances} == {p.account_name: p.balance_rappen for p in before.account_balances}
    assert sum(p.current_rappen for p in after.group_year.income) == sum(p.current_rappen for p in before.group_year.income)
    assert sum(p.current_net_rappen for p in after.month_trend) == sum(p.current_net_rappen for p in before.month_trend)
    assert after.projection.income_to_date_rappen == before.projection.income_to_date_rappen
    assert after.projection.result_projected_rappen == before.projection.result_projected_rappen


# ── Keine Personendaten in Datenpunkten ──────────────────────────────────────────


def test_no_person_data_in_points(db):
    _tenant, _admin, book, _year, _accounts, _loan = _setup_jungwacht(db)
    _make_invoice(db, book.tenant_id, book.id, total=10000, due=TODAY - timedelta(days=5), number="RB-9", seq=9)
    data = _compute(db, book.tenant_id, book)
    labels: list[str] = []
    for p in data.group_year.income + data.group_year.expense:
        labels.append(p.name)
    labels += [p.account_name for p in data.account_balances]
    labels += [b.name for b in data.books]
    # "Hans Muster" ist der Rechnungsempfänger – er darf in keinem Diagramm-Datenpunkt stehen.
    assert all("Hans" not in label and "Muster" not in label for label in labels)
    # Offene-Posten-Punkte tragen nur Monat + Beträge, keinerlei Text-Label.
    assert all(not getattr(p, "name", None) and not getattr(p, "label", None) for p in data.open_items)


# ── Endpunkt: Recht + Feature-Gate ───────────────────────────────────────────────


def test_endpoint_returns_data_for_finance_reader(db):
    _tenant, admin, book, _year, _accounts, _loan = _setup_jungwacht(db)
    result = fc_routes.get_finance_charts(book=None, consolidated=False, db=db, user=admin)
    balances = {p.account_name: p.balance_rappen for p in result.account_balances}
    assert balances == {"Kasse": 137_950, "Bank": 343_760}
    assert result.currency == "CHF"
    assert any(b.is_default for b in result.books)


def test_endpoint_requires_finance_feature(db):
    tenant, _admin, _book, _year, _accounts, _loan = _setup_jungwacht(db)
    # Admin ohne wirksames Feature «finance» -> 403 (wie die übrige Finanzseite).
    no_feature = make_current_user(tenant.id, role="admin", features=frozenset({"abgabebox"}))
    with pytest.raises(HTTPException) as exc:
        fc_routes.get_finance_charts(book=None, consolidated=False, db=db, user=no_feature)
    assert exc.value.status_code == 403


def test_endpoint_requires_finances_read(db):
    tenant, _admin, _book, _year, _accounts, _loan = _setup_jungwacht(db)
    # Konto mit Feature, aber ohne Recht finances.read -> 403.
    no_read = make_current_user(tenant.id, role="writer", permissions=frozenset({"meetings.read"}))
    with pytest.raises(HTTPException) as exc:
        fc_routes.get_finance_charts(book=None, consolidated=False, db=db, user=no_read)
    assert exc.value.status_code == 403


# ── Document-Studio-Baustein (PDF) + Freeze ──────────────────────────────────────

from app.documents.compiler import build_blocks  # noqa: E402
from app.documents.catalog import BlockSpec  # noqa: E402
from app.documents.context import BuildContext, DocumentPermissionError  # noqa: E402


def _pdf_chart(db, tenant_id, user, chart_type, today=None):
    today = today or TODAY  # erst beim Aufruf (tests/_swiss_day.py)
    ctx = BuildContext(db=db, tenant_id=tenant_id, language="de", protocol=None, today=today, user=user)
    blocks = build_blocks(ctx, [BlockSpec(type="chart", params={"chart_type": chart_type}, hide_if_empty=False)])
    assert len(blocks) == 1
    return blocks[0]


def test_pdf_account_balance_block(db):
    _tenant, admin, book, _year, _accounts, _loan = _setup_jungwacht(db)
    block = _pdf_chart(db, book.tenant_id, admin, "finance_account_balance")
    assert block.value_format == "amount"
    values = dict(zip(block.categories, block.series[0].values))
    # Rappen -> Einheiten: Kasse 137950 -> 1379.50, Bank 343760 -> 3437.60.
    assert values["Kasse"] == 1379.50 and values["Bank"] == 3437.60


def test_pdf_group_year_block(db):
    _tenant, admin, book, _year, _accounts, _loan = _setup_jungwacht(db)
    block = _pdf_chart(db, book.tenant_id, admin, "finance_group_year")
    assert len(block.series) == 2  # laufend + Vorjahr
    assert sum(block.series[0].values) == (180_000 + 93_290) / 100  # Ertrags- + Aufwandgruppen


def test_pdf_finance_chart_requires_feature(db):
    tenant, _admin, book, _year, _accounts, _loan = _setup_jungwacht(db)
    no_finance = make_current_user(tenant.id, role="admin", features=frozenset())
    ctx = BuildContext(db=db, tenant_id=tenant.id, language="de", protocol=None, today=TODAY, user=no_finance)
    with pytest.raises(DocumentPermissionError):
        build_blocks(ctx, [BlockSpec(type="chart", params={"chart_type": "finance_account_balance"}, hide_if_empty=False)])


def test_pdf_block_is_frozen_at_reference_date(db):
    _tenant, admin, book, _year, accounts, _loan = _setup_jungwacht(db)
    before = _pdf_chart(db, book.tenant_id, admin, "finance_account_balance", today=TODAY)
    bank = db.execute(text("SELECT id FROM finance_account WHERE tenant_id=:t AND name='Bank'"), {"t": book.tenant_id}).scalar_one()
    db.execute(
        text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
             "VALUES (:a, :amount, 'spaeter', :on, :c)"),
        {"a": bank, "amount": Decimal("900.00"), "on": TODAY + timedelta(days=10), "c": accounts["donations"].id},
    )
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    after = _pdf_chart(db, book.tenant_id, admin, "finance_account_balance", today=TODAY)
    assert dict(zip(after.categories, after.series[0].values)) == dict(zip(before.categories, before.series[0].values))


# ── Gruppen-/Zeitraum-Filter (Mockup Nr. 50, nur Einzelbuch) ─────────────────────
# Diese Tests würden eine reine Frontend-Filterung durchfallen lassen: der Jahresvergleich muss in die
# KINDER der Gruppe (331–335) hineinzoomen (nicht nur andere Balken ausblenden), Monatsverlauf und
# Hochrechnung müssen auf die Konten der Gruppe eingeschränkt sein, und der Zeitraum muss serverseitig
# je Quartal gerechnet werden – all das liegt nur dem Backend vor.

import uuid as _uuid  # noqa: E402


def _raw_subtree(db, book_id, numbers, *, start=None, end=None):
    """Unabhängige Nachrechnung: signierter Saldo (Rappen) je Konto einer Nummernmenge direkt aus
    ``ledger_line`` (kein Produktcode)."""
    conditions = [LedgerLine.book_id == book_id, LedgerLine.currency == "CHF", LedgerAccount.number.in_(numbers)]
    if start is not None:
        conditions.append(LedgerEntry.entry_date >= start)
    if end is not None:
        conditions.append(LedgerEntry.entry_date <= end)
    rows = db.execute(
        select(LedgerAccount.number, LedgerAccount.kind, LedgerLine.debit_rappen, LedgerLine.credit_rappen)
        .join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(*conditions)
    ).all()
    out: dict[str, int] = {}
    for number, kind, debit, credit in rows:
        signed = (debit - credit) if kind in ("asset", "expense") else (credit - debit)
        out[number] = out.get(number, 0) + int(signed)
    return out


def _quarter_of(year, on):
    for q in (1, 2, 3, 4):
        bounds = finance_charts._quarter_bounds(year.start_date, year.end_date, q)
        if bounds is not None and bounds[0] <= on <= bounds[1]:
            return q
    raise AssertionError("Bezugsdatum in keinem Quartal")


def test_group_filter_drills_into_children(db):
    _tenant, _admin, book, _year, accounts, _loan = _setup_jungwacht(db)
    camp = accounts["exp_pentecost_camp"]  # Gruppe 330 Pfingstlager, Kinder 331–335
    data = _compute(db, book.tenant_id, book, group=camp)
    # Nur die Aufwand-Familie, verankert an 330 -> deren Kinder (nicht die Sektion 300).
    assert data.group_year.income == []
    numbers = {p.number: p.current_rappen for p in data.group_year.expense}
    ref = _raw_subtree(db, book.id, ["331", "332", "333", "334", "335"])
    assert numbers == {n: v for n, v in ref.items() if v != 0}
    assert numbers == {"332": 80_000}  # nur pfila_food (800.00)
    # Echo + Auswahlliste (Sektionsgruppen 300/400 Tiefe 0, 330 Tiefe 1).
    assert data.group_id == camp.public_id
    assert {g.number for g in data.groups} >= {"300", "330", "400"}
    assert any(g.number == "330" and g.depth == 1 for g in data.groups)
    assert all(g.kind in ("income", "expense") for g in data.groups)


def test_group_filter_restricts_trend_and_projection(db):
    _tenant, _admin, book, _year, accounts, _loan = _setup_jungwacht(db)
    camp = accounts["exp_pentecost_camp"]
    data = _compute(db, book.tenant_id, book, group=camp)
    # Monatsverlauf der reinen Aufwandgruppe -> Netto genau -80000 (sonst käme das ganze Buch).
    assert sum(p.current_net_rappen for p in data.month_trend) == -80_000
    # Hochrechnung nur über die Gruppenkonten: Ertrag 0, Aufwand 80000.
    assert data.projection.income_to_date_rappen == 0
    assert data.projection.expense_to_date_rappen == 80_000


def test_period_full_unchanged(db):
    _tenant, _admin, book, _year, _accounts, _loan = _setup_jungwacht(db)
    # "Ganzes Jahr" ist das bisherige Verhalten (kein Regress gegenüber den Golden-Werten).
    data = _compute(db, book.tenant_id, book, period="full")
    assert sum(p.current_rappen for p in data.group_year.income) == 180_000
    assert sum(p.current_rappen for p in data.group_year.expense) == 93_290
    assert {p.account_name: p.balance_rappen for p in data.account_balances} == {"Kasse": 137_950, "Bank": 343_760}
    assert data.period == "full"


def test_period_quarter_windows(db):
    _tenant, _admin, book, year, _accounts, _loan = _setup_jungwacht(db)
    q_today = _quarter_of(year, TODAY)  # alle Golden-Buchungen liegen auf TODAY
    same = _compute(db, book.tenant_id, book, period=f"q{q_today}")
    assert sum(p.current_rappen for p in same.group_year.income) == 180_000
    assert sum(p.current_rappen for p in same.group_year.expense) == 93_290
    assert same.period == f"q{q_today}"
    # Ein Quartal ohne Buchungen (vor dem Bezugsdatum): leer, Salden zum Quartalsende = 0.
    empty_q = next(q for q in (1, 2, 3, 4) if q != q_today and finance_charts._quarter_bounds(year.start_date, year.end_date, q))
    empty = _compute(db, book.tenant_id, book, period=f"q{empty_q}")
    assert empty.group_year.income == [] and empty.group_year.expense == []
    assert sum(p.current_net_rappen for p in empty.month_trend) == 0
    assert empty.account_balances == []  # keine Buchung bis zum Quartalsende
    # Unabhängig: keine Ertrags-/Aufwandzeile im leeren Quartal.
    bounds = finance_charts._quarter_bounds(year.start_date, year.end_date, empty_q)
    assert sum(_raw_subtree(db, book.id, ["410", "420", "430", "310", "320", "332"], start=bounds[0], end=bounds[1]).values()) == 0


def test_filters_ignored_when_consolidated(db):
    tenant, admin, book1, _year, accounts, _loan = _setup_jungwacht(db)
    book2 = finance_book_service.create_book(db, tenant.id, name="Lager", method="double", chart="jugendverein", currency="CHF", actor_user_id=admin.user_id)
    ledger_service.ensure_chart(db, book2.id)
    ledger_service.apply_template(db, book2.id, "jugendverein")
    fiscal_year_service.ensure_years(db, tenant.id, book2.id, upto=TODAY, since=TODAY)
    all_books = finance_book_service.list_books(db, tenant.id)
    data = finance_charts.compute(
        db, tenant.id, books=[b for b in all_books if b.method == "double"], consolidated=True,
        all_books=all_books, currency="CHF", today=TODAY, group=accounts["exp_pentecost_camp"], period="q1",
    )
    assert data.group_id is None and data.period == "full" and data.groups == []


def test_endpoint_rejects_filter_in_consolidated(db):
    _tenant, admin, _book, _year, accounts, _loan = _setup_jungwacht(db)
    for kwargs in ({"period": "q1"}, {"group": accounts["exp_pentecost_camp"].public_id}):
        with pytest.raises(HTTPException) as exc:
            fc_routes.get_finance_charts(book=None, consolidated=True, db=db, user=admin, **kwargs)
        assert exc.value.status_code == 400


def test_endpoint_rejects_foreign_or_invalid_group(db):
    _tenant, admin, _book, _year, accounts, _loan = _setup_jungwacht(db)
    # Unbekannte Gruppe.
    with pytest.raises(HTTPException) as exc:
        fc_routes.get_finance_charts(book=None, consolidated=False, group=_uuid.uuid4(), db=db, user=admin)
    assert exc.value.status_code == 404
    # Kein Gruppen-Konto (Blatt 310 Material).
    with pytest.raises(HTTPException) as exc2:
        fc_routes.get_finance_charts(book=None, consolidated=False, group=accounts["material"].public_id, db=db, user=admin)
    assert exc2.value.status_code == 404
    # Gruppe eines fremden Mandanten -> 404 (kein Existenz-Orakel).
    _t2, _a2, _book2, _y2, accounts2, _l2 = _setup_jungwacht(db)
    with pytest.raises(HTTPException) as exc3:
        fc_routes.get_finance_charts(book=None, consolidated=False, group=accounts2["exp_pentecost_camp"].public_id, db=db, user=admin)
    assert exc3.value.status_code == 404


def test_endpoint_group_filter_returns_children(db):
    _tenant, admin, _book, _year, accounts, _loan = _setup_jungwacht(db)
    result = fc_routes.get_finance_charts(
        book=None, consolidated=False, group=accounts["exp_pentecost_camp"].public_id, period="full", db=db, user=admin
    )
    assert result.group_id == accounts["exp_pentecost_camp"].public_id
    assert {p.number: p.current_rappen for p in result.group_year.expense} == {"332": 80_000}
    assert result.group_year.income == []
    assert any(g.number == "330" for g in result.groups)


def test_group_filter_prior_year_month_alignment(db):
    # Regression: unter dem Gruppen-Filter hat das Vorjahr oft Lückenmonate. Die Vorjahreslinie muss
    # ordinal am richtigen Monat liegen (Aug/Nov), nicht durch Lücken auf Jan/Feb verschoben werden.
    tenant, _admin, book, _year, accounts, _loan = _setup_jungwacht(db)
    camp = accounts["exp_pentecost_camp"]  # Gruppe 330 mit Kind 332 pfila_food
    fiscal_year_service.ensure_years(db, tenant.id, book.id, upto=TODAY, since=date(TODAY.year - 1, 1, 1))
    bank = db.execute(text("SELECT id FROM finance_account WHERE tenant_id=:t AND name='Bank'"), {"t": tenant.id}).scalar_one()
    for month, amount in ((8, "-500.00"), (11, "-300.00")):  # nur Aug + Nov im Vorjahr
        db.execute(
            text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
                 "VALUES (:a, :amount, 'VJ', :on, :c)"),
            {"a": bank, "amount": Decimal(amount), "on": date(TODAY.year - 1, month, 15), "c": accounts["pfila_food"].id},
        )
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    data = _compute(db, tenant.id, book, group=camp)
    prior = {p.month: p.prior_net_rappen for p in data.month_trend}
    assert prior[f"{TODAY.year}-08"] == -50_000  # nicht auf Januar verschoben
    assert prior[f"{TODAY.year}-11"] == -30_000
    assert prior[f"{TODAY.year}-01"] == 0 and prior[f"{TODAY.year}-02"] == 0
