"""Datenexport/-import des Kontenrahmens (F1-Review M5): Bilanzkonten, Gruppen mit parent_id,
Beschreibung, Nummern der Geldkonten und der Buchhaltungs-Schalter überstehen den Rundlauf; Buchungen
mit einem Bilanzkonto als Gegenkonto fallen nie still auf «Übrige Einnahmen/Ausgaben»."""
from __future__ import annotations

from sqlalchemy import select, text

from app.api.routes import finance_accounting as routes
from app.models.entities import FinanceAccount, FinanceTransaction, LedgerAccount, LedgerEntry, LedgerLine, TenantFinanceSettings
from app.schemas.accounting import AccountCreate, AccountingSettingsWrite, AccountUpdate
from app.services import ledger_service
from app.services import finance_book_service
from app.services.event_service import swiss_today
from tests.factories import DEFAULT_TEST_FEATURES, GRANDFATHERED_FEATURES, make_current_user, make_finance_account, make_tenant
from tests.test_tenant_export_import import _export_import


def _counter_keys(db, tenant_id: int) -> dict[str, str]:
    """Beschreibung der Buchung → Name/Vorlage des Gegenkontos im Hauptbuch."""
    rows = db.execute(
        select(FinanceTransaction.description, LedgerAccount.template_key, LedgerAccount.name)
        .join(FinanceAccount, FinanceAccount.id == FinanceTransaction.account_id)
        .join(LedgerEntry, LedgerEntry.finance_transaction_id == FinanceTransaction.id)
        .join(LedgerLine, LedgerLine.entry_id == LedgerEntry.id)
        .join(LedgerAccount, LedgerAccount.id == LedgerLine.ledger_account_id)
        .where(FinanceAccount.tenant_id == tenant_id, LedgerAccount.finance_account_id.is_(None))
    ).all()
    return {row.description: row.template_key or row.name for row in rows}


def test_export_import_keeps_the_whole_chart_and_switch(db):
    tenant = make_tenant(db, "Export Kontenrahmen", features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    cash = make_finance_account(db, tenant.id, "Kasse")
    ledger_service.money_account_id(db, cash.id, finance_book_service.ensure_default(db, tenant.id).id)
    proposal = routes.get_accounting_settings(chart="jugendverein", db=db, user=admin)
    routes.put_accounting_settings(AccountingSettingsWrite(
        enabled=True, chart="jugendverein", money_account_numbers={item.account_id: item.suggested_number for item in proposal.money_accounts},
    ), db=db, user=admin)
    liabilities = db.scalar(select(LedgerAccount.public_id).where(
        LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key == "group_liabilities"))
    group = routes.create_account(AccountCreate(kind="liability", name="Darlehen", number="240", parent_id=liabilities, is_group=True),
                                  db=db, user=admin)
    loan = routes.create_account(AccountCreate(kind="liability", name="Darlehen Gemeinde", number="241", parent_id=group.id,
                                               description="Zinslos"), db=db, user=admin)
    routes.update_account(loan.id, AccountUpdate(description="Zinslos bis 2030"), db=db, user=admin)
    ids = {row.template_key or row.name: row.id for row in db.scalars(select(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id))}
    for description, amount, category in (
        ("Debitor bezahlt", "45.00", ids["receivables"]), ("Darlehen erhalten", "1000.00", ids["Darlehen Gemeinde"]),
        ("Beitrag", "30.00", ids["member_fees"]),
    ):
        db.execute(text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
                        "VALUES (:a, :amount, :d, :on, :c)"),
                   {"a": cash.id, "amount": amount, "d": description, "on": swiss_today(), "c": category})
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))
    before = _counter_keys(db, tenant.id)
    assert before == {"Debitor bezahlt": "receivables", "Darlehen erhalten": "Darlehen Gemeinde", "Beitrag": "member_fees"}

    new_tenant, warnings = _export_import(db, tenant.id)
    new_id = new_tenant.id
    assert not [warning for warning in warnings if "ledger_account" in warning]

    # Gegenkonten unverändert (nichts fällt auf «Übrige …»)
    assert _counter_keys(db, new_id) == before
    accounts = {row.template_key or row.name: row for row in db.scalars(select(LedgerAccount).where(LedgerAccount.tenant_id == new_id))}
    assert accounts["Darlehen Gemeinde"].parent_id == accounts["Darlehen"].id and accounts["Darlehen"].is_group
    assert accounts["Darlehen Gemeinde"].description == "Zinslos bis 2030" and accounts["Darlehen Gemeinde"].number == "241"
    assert accounts["Darlehen"].parent_id == accounts["group_liabilities"].id
    assert accounts["member_fees"].number == "410" and accounts["donations"].number == "430"
    assert accounts["pfila_food"].parent_id == accounts["exp_pentecost_camp"].id and accounts["exp_pentecost_camp"].number == "330"
    assert accounts["member_fees"].parent_id == accounts["group_income"].id
    money = db.scalar(select(LedgerAccount).join(FinanceAccount, FinanceAccount.id == LedgerAccount.finance_account_id)
                      .where(FinanceAccount.tenant_id == new_id))
    assert money.number == "111" and money.parent_id == accounts["group_assets"].id
    settings = db.get(TenantFinanceSettings, new_id)
    assert settings is not None and settings.accounting_enabled and settings.accounting_chart == "jugendverein"
    assert ledger_service.verify(db, new_id).ok
