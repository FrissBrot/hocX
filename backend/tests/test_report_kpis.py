"""Golden-Test der Berichts-Kennzahlen (Berichte-PDF, 1.18, Finanz-Qualitätsregel Punkt 5):
dasselbe von Hand nachgerechnete Vereinsjahr wie ``test_accounting_golden`` dient den Kacheln oben
auf der Berichtsseite (Aktiven, Ergebnis, Liquidität) und dem «Jahr abgeschlossen»-Flag.

Von Hand (Rappen, Kontenrahmen «jugendverein», Buchungen 1–11 wie im Golden-Test):
- Aktiven am Stichtag (Gruppe 100)            = 436 710
- Ergebnis Geschäftsjahr (Ertrag − Aufwand)   =  86 710
- Liquidität gesamt (Kasse 137 950 + Bank 343 760) = 481 710
Die Werte kommen aus ``accounting_reports`` (eine Quelle für Berichte und Kacheln → keine
Doppelzählung); der Test rechnet sie unabhängig nach und prüft Mandanten-/Buch-Isolation."""
from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import finance as finance_routes
from app.api.routes import finance_accounting as acc_routes
from app.api.routes import finance_reports as routes
from app.models.entities import FiscalYear, LedgerAccount
from app.schemas.accounting import AccountCreate, AccountingSettingsWrite
from app.schemas.finance import FinanceTransactionReverse
from app.services import finance_book_service, fiscal_year_service
from app.services.event_service import swiss_today
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    GRANDFATHERED_FEATURES,
    make_current_user,
    make_finance_account,
    make_tenant,
)

TODAY = swiss_today()


def _build_golden_year(db):
    tenant = make_tenant(db, "KPI Jungwacht", features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    cash, bank = make_finance_account(db, tenant.id, "Kasse"), make_finance_account(db, tenant.id, "Bank")
    acc_routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    accounts = {
        row.template_key: row
        for row in db.scalars(select(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key.is_not(None)))
    }
    loan_group = acc_routes.create_account(
        AccountCreate(kind="liability", name="Darlehen", number="240", is_group=True, parent_id=accounts["group_liabilities"].public_id),
        db=db, user=admin,
    )
    loan = acc_routes.create_account(
        AccountCreate(kind="liability", name="Darlehen Gemeinde", number="241", parent_id=loan_group.id), db=db, user=admin
    )
    loan_id = db.scalar(select(LedgerAccount.id).where(LedgerAccount.public_id == loan.id))
    book = finance_book_service.ensure_default(db, tenant.id)
    fiscal_year_service.ensure_years(db, tenant.id, book.id, upto=TODAY, since=TODAY)
    year = db.scalar(select(FiscalYear).where(FiscalYear.tenant_id == tenant.id, FiscalYear.start_date <= TODAY, FiscalYear.end_date >= TODAY))

    def post(account, amount: str, category):
        category_id = accounts[category].id if isinstance(category, str) else category
        return db.execute(
            text(
                "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
                "VALUES (:a, :amount, 'Golden', :on, :c) RETURNING public_id"
            ),
            {"a": account.id, "amount": Decimal(amount), "on": TODAY, "c": category_id},
        ).scalar_one()

    post(cash, "500.00", "opening")
    post(bank, "2000.00", "opening")
    post(bank, "1500.00", "member_fees")
    post(bank, "-800.00", "pfila_food")
    post(cash, "-120.50", "material")
    post(bank, "300.00", "donations")
    post(bank, "450.00", "receivables")
    post(cash, "1000.00", loan_id)
    unknown = post(cash, "-35.80", None)
    finance_routes.reverse_transaction(unknown, FinanceTransactionReverse(reason="Falsch erfasst"), db=db, user=admin)
    post(bank, "-12.40", "bank_fees")
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    return tenant, admin, book, year


def test_report_kpis_golden(db):
    _tenant, admin, _book, year = _build_golden_year(db)

    kpis = routes.report_kpis(date_=TODAY, fiscal_year=year.public_id, book=None, db=db, user=admin)

    assert kpis.assets_total_rappen == 436_710
    assert kpis.result_rappen == 86_710
    assert kpis.liquidity_total_rappen == 481_710  # Kasse 137 950 + Bank 343 760
    assert kpis.prior_result_rappen is None  # kein Vorjahr angelegt
    assert kpis.prior_label is None
    assert kpis.fiscal_year_is_closed is False
    assert kpis.fiscal_year_label == year.label
    assert kpis.currency == "CHF"


def test_report_kpis_closed_year_flag(db):
    tenant, admin, book, year = _build_golden_year(db)

    fiscal_year_service.close_year(db, tenant.id, book.id, year.public_id, actor_user_id=admin.user_id, today=TODAY)
    db.commit()

    kpis = routes.report_kpis(date_=TODAY, fiscal_year=year.public_id, book=None, db=db, user=admin)
    assert kpis.fiscal_year_is_closed is True
    # Prüft das Flag; die Beträge werden weiterhin aus dem Hauptbuch gelesen (Namen aus dem Snapshot)
    # und bleiben hier unverändert, weil nach dem Abschluss nicht mehr gebucht wird.
    assert kpis.assets_total_rappen == 436_710
    assert kpis.result_rappen == 86_710


def test_report_kpis_other_tenant_isolated(db):
    _a_tenant, _a_admin, a_book, a_year = _build_golden_year(db)
    # Zweiter Mandant mit eigenem, identisch aufgebautem Buch: seine Zahlen stammen aus SEINEN Daten.
    _b_tenant, b_admin, _b_book, _b_year = _build_golden_year(db)

    own = routes.report_kpis(date_=TODAY, fiscal_year=None, book=None, db=db, user=b_admin)
    assert own.assets_total_rappen == 436_710
    assert own.result_rappen == 86_710
    assert own.liquidity_total_rappen == 481_710

    # Fremde Buch-ID → 404 (keine Daten des anderen Mandanten, kein Existenz-Orakel).
    with pytest.raises(HTTPException) as exc_book:
        routes.report_kpis(date_=TODAY, fiscal_year=None, book=a_book.public_id, db=db, user=b_admin)
    assert exc_book.value.status_code == 404

    # Fremde Geschäftsjahr-ID → 404 (gehört nicht zum eigenen Buch/Mandanten).
    with pytest.raises(HTTPException) as exc_year:
        routes.report_kpis(date_=TODAY, fiscal_year=a_year.public_id, book=None, db=db, user=b_admin)
    assert exc_year.value.status_code == 404
