"""Golden-Test Buchhaltung F1 (Qualitätsregel Finanzen Punkt 5): ein kleines Vereinsjahr, von Hand
nachgerechnet, Kontenrahmen «Jugendorganisation» (Jungwacht-Vorlage, Mockup «Kontenplan» 1.18).

Buchungen im laufenden Geschäftsjahr (alle Beträge in CHF):

| Nr. | Geldkonto | Betrag    | Gegenkonto                      |
|-----|-----------|-----------|---------------------------------|
| 1   | Kasse     | +500.00   | 501 Eröffnungsbilanz            |
| 2   | Bank      | +2000.00  | 501 Eröffnungsbilanz            |
| 3   | Bank      | +1500.00  | 410 Mitgliederbeiträge          |
| 4   | Bank      | -800.00   | 332 Verpflegung (Pfingstlager)  |
| 5   | Kasse     | -120.50   | 310 Material                    |
| 6   | Bank      | +300.00   | 430 Spenden                     |
| 7   | Bank      | +450.00   | 114 Debitoren (Zahlung)         |
| 8   | Kasse     | +1000.00  | 241 Darlehen (eigenes Konto)    |
| 9   | Kasse     | -35.80    | ohne Kategorie (Übrige Ausgaben)|
| 10  | Kasse     | +35.80    | Storno von 9                    |
| 11  | Bank      | -12.40    | 340 Bank- und Postgebühren      |

Von Hand (Rappen):
- Kasse 500 − 120.50 + 1000 − 35.80 + 35.80 = 1379.50 → 137 950
- Bank 2000 + 1500 − 800 + 300 + 450 − 12.40 = 3437.60 → 343 760
- Debitoren (Aktiven, Soll − Haben) −450.00 → −45 000
- 100 Aktiven = 137 950 + 343 760 − 45 000 = 436 710
- Darlehen 241 = 100 000; 200 Passiven = 100 000 (Gruppe 240 «Darlehen» dazwischen = 100 000)
- 501 Eröffnungsbilanz (Haben − Soll) = 250 000; Gruppe 500 Eröffnung = 250 000
- Ertrag: 410 = 150 000, 430 = 30 000; 400 Ertrag = 180 000
- Aufwand: 332 = 80 000 (Gruppe 330 Pfingstlager = 80 000), 310 = 12 050, 340 = 1 240 (Kategorie ab Werk,
  nicht im Rahmen, in der Hauptgruppe), 390 Übrige Ausgaben = 0 (Soll 3 580, Haben 3 580; Storno auf
  dasselbe Konto); 300 Aufwand = 93 290
- Ergebnis = 180 000 − 93 290 = 86 710
- Kontrolle Bilanz: Aktiven 436 710 = Passiven 100 000 + Eröffnung 250 000 + Ergebnis 86 710 ✓
"""
from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select, text

from app.api.routes import finance as finance_routes
from app.api.routes import finance_accounting as routes
from app.models.entities import FiscalYear, LedgerAccount
from app.schemas.accounting import AccountCreate, AccountingSettingsWrite
from app.schemas.finance import FinanceTransactionReverse
from app.services import fiscal_year_service
from app.services import finance_book_service
from app.services.event_service import swiss_today
from tests.factories import DEFAULT_TEST_FEATURES, GRANDFATHERED_FEATURES, make_current_user, make_finance_account, make_tenant

TODAY = swiss_today()

EXPECTED = {
    # Konten
    "member_fees": ("410", 150_000), "donations": ("430", 30_000), "pfila_food": ("332", 80_000),
    "material": ("310", 12_050), "bank_fees": ("340", 1_240), "other_expense": ("390", 0), "other_income": ("490", None),
    "receivables": ("114", -45_000), "opening": ("501", 250_000),
    # Gruppen
    "group_assets": ("100", 436_710), "group_liabilities": ("200", 100_000), "group_income": ("400", 180_000),
    "group_expense": ("300", 93_290), "exp_pentecost_camp": ("330", 80_000), "group_opening": ("500", 250_000),
}

def test_golden_association_year_jugendverein(db):
    tenant = make_tenant(db, "Golden Jungwacht", features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    cash, bank = make_finance_account(db, tenant.id, "Kasse"), make_finance_account(db, tenant.id, "Bank")
    routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    accounts = {
        row.template_key: row
        for row in db.scalars(select(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key.is_not(None)))
    }
    loan_group = routes.create_account(AccountCreate(kind="liability", name="Darlehen", number="240", is_group=True,
                                                     parent_id=accounts["group_liabilities"].public_id), db=db, user=admin)
    loan = routes.create_account(AccountCreate(kind="liability", name="Darlehen Gemeinde", number="241", parent_id=loan_group.id),
                                 db=db, user=admin)
    loan_id = db.scalar(select(LedgerAccount.id).where(LedgerAccount.public_id == loan.id))
    fiscal_year_service.ensure_years(db, tenant.id, finance_book_service.ensure_default(db, tenant.id).id, upto=TODAY, since=TODAY)
    year = db.scalar(select(FiscalYear).where(FiscalYear.tenant_id == tenant.id, FiscalYear.start_date <= TODAY,
                                              FiscalYear.end_date >= TODAY))

    def book(account, amount: str, category: str | int | None):
        category_id = accounts[category].id if isinstance(category, str) else category
        return db.execute(
            text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
                 "VALUES (:a, :amount, 'Golden', :on, :c) RETURNING public_id"),
            {"a": account.id, "amount": Decimal(amount), "on": TODAY, "c": category_id},
        ).scalar_one()

    book(cash, "500.00", "opening")
    book(bank, "2000.00", "opening")
    book(bank, "1500.00", "member_fees")
    book(bank, "-800.00", "pfila_food")
    book(cash, "-120.50", "material")
    book(bank, "300.00", "donations")
    book(bank, "450.00", "receivables")
    book(cash, "1000.00", loan_id)
    unknown = book(cash, "-35.80", None)
    finance_routes.reverse_transaction(unknown, FinanceTransactionReverse(reason="Falsch erfasst"), db=db, user=admin)
    book(bank, "-12.40", "bank_fees")
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))

    chart = routes.list_accounts(fiscal_year_id=year.public_id, include_archived=False, db=db, user=admin)
    by_key = {item.template_key: item for item in chart.accounts if item.template_key}

    def chf(item) -> int | None:
        values = [entry.balance_rappen for entry in item.balances if entry.currency == "CHF"]
        return values[0] if values else None

    for key, (number, rappen) in EXPECTED.items():
        item = by_key[key]
        assert item.number == number, key
        assert chf(item) == rappen, (key, chf(item))  # None = keine Bewegung (kein Eintrag «0»)
    other_expense = next(entry for entry in by_key["other_expense"].balances if entry.currency == "CHF")
    assert (other_expense.debit_rappen, other_expense.credit_rappen) == (3_580, 3_580)
    money = {item.finance_account_name: chf(item) for item in chart.accounts if item.is_money_account}
    assert money == {"Kasse": 137_950, "Bank": 343_760}
    by_id = {item.id: item for item in chart.accounts}
    assert chf(by_id[loan.id]) == 100_000 and chf(by_id[loan_group.id]) == 100_000
    # Bilanz-Kontrolle: Aktiven = Passiven + Eröffnung + Ergebnis
    result = chf(by_key["group_income"]) - chf(by_key["group_expense"])
    assert result == 86_710
    assert chf(by_key["group_assets"]) == chf(by_key["group_liabilities"]) + chf(by_key["opening"]) + result
