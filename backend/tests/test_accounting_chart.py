"""Buchhaltung F1 (1.18, Migration 1700): Schalter, Kontenrahmen mit Gruppen, Spiegel-Trigger mit
Bilanzkonten, Recht «Geschäftsjahr abschliessen», Mandantentrennung.

Die Tests laufen in einer äusseren Transaktion (conftest.db): verzögerte Constraint-Trigger
(Soll = Haben) feuern dort erst mit ``SET CONSTRAINTS ALL IMMEDIATE``.
"""
from __future__ import annotations

import dataclasses
from contextlib import contextmanager
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import finance_accounting as routes
from app.api.routes import finance_ledger as ledger_routes
from app.core import accounting_switch
from app.models.entities import FiscalYear, LedgerAccount, LedgerEntry, LedgerLine, TenantFinanceSettings
from app.schemas.accounting import AccountCreate, AccountingSettingsWrite, AccountTemplateApply, AccountUpdate
from app.services import fiscal_year_service, ledger_service
from app.services.event_service import swiss_today
from tests.factories import DEFAULT_TEST_FEATURES, GRANDFATHERED_FEATURES, make_current_user, make_finance_account, make_tenant

FEATURES = DEFAULT_TEST_FEATURES | {"accounting"}
TODAY = swiss_today()


def _tenant(db, name: str, *, accounting: bool = True):
    features = GRANDFATHERED_FEATURES + ("finance",) + (("accounting",) if accounting else ())
    return make_tenant(db, name, features=features)


def _admin(tenant_id: int, features=FEATURES):
    return make_current_user(tenant_id, role="admin", features=frozenset(features))


def _key(db, tenant_id: int, key: str) -> LedgerAccount:
    return db.scalar(select(LedgerAccount).where(LedgerAccount.tenant_id == tenant_id, LedgerAccount.template_key == key))


def _enable(db, tenant, chart: str = "jugendverein", numbers=None):
    return routes.put_accounting_settings(
        AccountingSettingsWrite(enabled=True, chart=chart, money_account_numbers=numbers), db=db, user=_admin(tenant.id)
    )


def _off(user):
    """Konto, wie build_current_user es bei ausgeschaltetem Schalter liefert (security.py)."""
    return dataclasses.replace(
        user,
        current_tenant_features=user.current_tenant_features - {"accounting"},
        current_tenant_read_only_features=user.current_tenant_read_only_features - {"accounting"},
        current_tenant_disabled_features=frozenset({"accounting"}),
    )


@contextmanager
def _rejected(db):
    """Datenbank lehnt ab (Savepoint wie test_finance_ledger: die äussere Testtransaktion bleibt nutzbar)."""
    db.execute(text("SAVEPOINT rejected"))
    with pytest.raises(DBAPIError) as exc:
        yield exc
    db.execute(text("ROLLBACK TO SAVEPOINT rejected"))


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _insert_tx(db, account, amount: str, category_id: int | None):
    return db.execute(
        text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
            "VALUES (:a, CAST(:amount AS numeric), 'Test', :d, :c) RETURNING id"
        ),
        {"a": account.id, "amount": amount, "d": TODAY, "c": category_id},
    ).scalar_one()


# ── Schalter ──────────────────────────────────────────────────────────────────


def test_enable_applies_chart_groups_existing_and_numbers_money_accounts(db):
    tenant = _tenant(db, "Buchhaltung einschalten")
    cash = make_finance_account(db, tenant.id, "Kasse")
    bank = make_finance_account(db, tenant.id, "Bank")
    ledger_service.ensure_chart(db, tenant.id)

    before = routes.get_accounting_settings(db=db, user=_admin(tenant.id))
    assert before.enabled is False and before.feature == "full" and before.chart is None

    ledger_service.money_account_id(db, cash.id, tenant.id)
    ledger_service.money_account_id(db, bank.id, tenant.id)
    proposal = routes.get_accounting_settings(db=db, user=_admin(tenant.id))
    numbers = {item.finance_account_name: item.suggested_number for item in proposal.money_accounts}
    assert numbers == {"Kasse": "111", "Bank": "112"}

    result = _enable(db, tenant, numbers={item.account_id: item.suggested_number for item in proposal.money_accounts})
    assert result.enabled is True and result.chart == "jugendverein"
    settings = db.get(TenantFinanceSettings, tenant.id)
    assert settings.accounting_enabled and settings.accounting_enabled_at is not None

    assets = _key(db, tenant.id, "group_assets")
    assert assets.is_group and assets.number == "100"
    assert _key(db, tenant.id, "receivables").parent_id == assets.id
    assert _key(db, tenant.id, "equity").parent_id == _key(db, tenant.id, "group_liabilities").id
    # Bestehende Kategorien der minimalen Vorlage stehen jetzt in ihrer Hauptgruppe, Nummern unverändert
    fees = _key(db, tenant.id, "member_fees")
    assert fees.parent_id == _key(db, tenant.id, "group_income").id and fees.number == "410"
    assert _key(db, tenant.id, "transfer").parent_id is None  # Umbuchungen ohne Gruppe
    money = db.scalar(select(LedgerAccount).where(LedgerAccount.finance_account_id == cash.id))
    assert money.number == "111" and money.parent_id == assets.id
    actions = list(db.scalars(text("SELECT action FROM audit_log WHERE tenant_id = :t"), {"t": tenant.id}))
    assert "finance_accounting.switched" in actions

    # Gruppen sind keine Kategorien des Kassenbuchs
    assert all(not row.account.is_group for row in ledger_service.list_categories(db, tenant.id))
    assert ledger_service.get_category(db, tenant.id, _key(db, tenant.id, "group_expense").public_id) is None


def test_enable_requires_booked_feature_and_chart(db):
    tenant = _tenant(db, "Ohne Buchhaltung", accounting=False)
    with pytest.raises(HTTPException) as exc:
        routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="verein"), db=db, user=_admin(tenant.id))
    assert exc.value.status_code == 403 and exc.value.detail["code"] == "feature_not_booked"

    booked = _tenant(db, "Ohne Vorlage")
    with pytest.raises(HTTPException) as exc:
        routes.put_accounting_settings(AccountingSettingsWrite(enabled=True), db=db, user=_admin(booked.id))
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "chart_required"


def test_switch_requires_settings_manage(db):
    tenant = _tenant(db, "Schalter Kassier")
    kassier = make_current_user(tenant.id, role="kassier", features=FEATURES)
    with pytest.raises(HTTPException) as exc:
        routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="verein"), db=db, user=kassier)
    assert exc.value.status_code == 403


def test_disable_keeps_data(db):
    tenant = _tenant(db, "Ausschalten")
    _enable(db, tenant, chart="verein")
    count = db.scalar(select(func.count()).select_from(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id))
    routes.put_accounting_settings(AccountingSettingsWrite(enabled=False), db=db, user=_admin(tenant.id))
    assert db.get(TenantFinanceSettings, tenant.id).accounting_enabled is False
    assert db.scalar(select(func.count()).select_from(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id)) == count


def test_effective_features_hide_accounting_when_switch_off():
    full, read, hidden = accounting_switch.effective_features(
        frozenset({"finance", "accounting"}), frozenset(), switch_on=False
    )
    assert "accounting" not in full and hidden == {"accounting"}
    # accounting wirkt nie stärker als finance
    full, read, hidden = accounting_switch.effective_features(
        frozenset({"accounting"}), frozenset({"finance"}), switch_on=True
    )
    assert "accounting" not in full and "accounting" in read


def test_accounting_routes_refuse_when_switched_off(db):
    tenant = _tenant(db, "Schalter aus")
    off = _off(_admin(tenant.id))
    with pytest.raises(HTTPException) as exc:
        routes.list_accounts(fiscal_year_id=None, include_archived=False, db=db, user=off)
    assert exc.value.status_code == 403 and exc.value.detail["code"] == accounting_switch.DISABLED_CODE
    with pytest.raises(HTTPException) as exc:
        routes.create_account(AccountCreate(kind="asset", name="Darlehen"), db=db, user=off)
    assert exc.value.detail["code"] == accounting_switch.DISABLED_CODE


def test_build_current_user_reads_switch(db):
    from app.core.security import build_current_user
    from tests.factories import make_app_user

    tenant = _tenant(db, "Sitzung")
    account = make_app_user(db, email="sitzung-f1@example.invalid", tenant_id=tenant.id)
    user = build_current_user(db, account, mfa_verified=True)
    assert "accounting" not in user.current_tenant_features and "accounting" in user.current_tenant_disabled_features
    db.add(TenantFinanceSettings(tenant_id=tenant.id, accounting_enabled=True, accounting_chart="verein",
                                 accounting_enabled_at=db.scalar(text("SELECT now()"))))
    db.flush()
    user = build_current_user(db, account, mfa_verified=True)
    assert "accounting" in user.current_tenant_features
    assert accounting_switch.accounting_enabled(db, tenant.id, write=True) is True


# ── Kontenplan ────────────────────────────────────────────────────────────────


def test_chart_tree_groups_numbers_and_depth(db):
    tenant = _tenant(db, "Kontenplan")
    _enable(db, tenant)
    user = _admin(tenant.id)
    expense = _key(db, tenant.id, "group_expense")
    camp = routes.create_account(
        AccountCreate(kind="expense", name="Pfingstlager", number="330.5", parent_id=expense.public_id, is_group=True), db=db, user=user
    )
    food = routes.create_account(AccountCreate(kind="expense", name="Essen PfiLa", number="331.1", parent_id=camp.id), db=db, user=user)
    assert food.parent_id == camp.id and not food.is_group

    # Dritte Ebene unter einem Konto: abgelehnt
    sub = routes.create_account(AccountCreate(kind="expense", name="Untergruppe", parent_id=camp.id, is_group=True), db=db, user=user)
    with pytest.raises(HTTPException) as exc:
        routes.create_account(AccountCreate(kind="expense", name="Zu tief", parent_id=sub.id), db=db, user=user)
    assert exc.value.detail["code"] == "group_depth"
    # Falsche Kontoart-Familie, keine Gruppe, Nummer doppelt, Format
    cases = [
        (AccountCreate(kind="income", name="Falsch", parent_id=expense.public_id), "parent_kind_mismatch"),
        (AccountCreate(kind="expense", name="Kein Elter", parent_id=food.id), "parent_not_group"),
        (AccountCreate(kind="expense", name="Doppelt", number="331.1"), "number_taken"),
        (AccountCreate(kind="expense", name="Format", number="A1"), "invalid_number"),
    ]
    for payload, code in cases:
        with pytest.raises(HTTPException) as exc:
            routes.create_account(payload, db=db, user=user)
        assert exc.value.detail["code"] == code
    # Eigenkapital darf unter die Passiven-Gruppe
    liabilities = _key(db, tenant.id, "group_liabilities")
    routes.create_account(AccountCreate(kind="equity", name="Reserve", number="222", parent_id=liabilities.public_id), db=db, user=user)

    chart = routes.list_accounts(fiscal_year_id=None, include_archived=False, db=db, user=user)
    by_id = {item.id: item for item in chart.accounts}
    assert by_id[food.id].parent_id == camp.id and by_id[camp.id].parent_id == expense.public_id
    kinds = {item.kind for item in chart.accounts}
    assert {"asset", "liability", "equity", "income", "expense", "clearing"} <= kinds


def test_group_balances_sum_children_in_rappen(db):
    tenant = _tenant(db, "Saldo Gruppe")
    cash = make_finance_account(db, tenant.id, "Kasse")
    _enable(db, tenant)
    fees = _key(db, tenant.id, "member_fees")
    _insert_tx(db, cash, "12.35", fees.id)
    _insert_tx(db, cash, "-2.00", _key(db, tenant.id, "material").id)
    _immediate(db)
    chart = routes.list_accounts(fiscal_year_id=None, include_archived=False, db=db, user=_admin(tenant.id))
    by_key = {item.template_key: item for item in chart.accounts if item.template_key}
    assert by_key["member_fees"].balances[0].balance_rappen == 1235
    assert by_key["group_income"].balances[0].balance_rappen == 1235
    assert by_key["group_expense"].balances[0].balance_rappen == 200
    money = next(item for item in chart.accounts if item.is_money_account)
    assert money.balances[0].balance_rappen == 1035
    assert by_key["group_assets"].balances[0].balance_rappen == 1035


def test_update_delete_and_archive_rules(db):
    tenant = _tenant(db, "Ändern")
    _enable(db, tenant)
    user = _admin(tenant.id)
    loan = routes.create_account(AccountCreate(kind="liability", name="Darlehen", number="240"), db=db, user=user)
    updated = routes.update_account(loan.id, AccountUpdate(number="241", description="Darlehen Gemeinde"), db=db, user=user)
    assert updated.number == "241" and updated.description == "Darlehen Gemeinde"
    for key, code in (("receivables", "system_account"), ("group_assets", "system_account")):
        account = _key(db, tenant.id, key)
        with pytest.raises(HTTPException) as exc:
            if key == "receivables":
                routes.delete_account(account.public_id, db=db, user=user)
            else:
                routes.update_account(account.public_id, AccountUpdate(is_archived=True), db=db, user=user)
        assert exc.value.detail["code"] in (code, "group_not_empty")
    routes.delete_account(loan.id, db=db, user=user)
    assert db.scalar(select(LedgerAccount).where(LedgerAccount.public_id == loan.id)) is None


def test_apply_template_never_renumbers(db):
    tenant = _tenant(db, "Nummernkonflikt")
    ledger_service.ensure_chart(db, tenant.id)
    user = _admin(tenant.id)
    _enable(db, tenant, chart="verein")
    own = routes.create_account(AccountCreate(kind="asset", name="Vorrat eigen", number="115"), db=db, user=user)
    routes.apply_account_template(AccountTemplateApply(template="jugendverein"), db=db, user=user)
    stock = _key(db, tenant.id, "stock")
    assert stock is not None and stock.number is None
    assert db.scalar(select(LedgerAccount.number).where(LedgerAccount.public_id == own.id)) == "115"


def test_foreign_tenant_ids_are_not_found(db):
    tenant = _tenant(db, "Eigen")
    other = _tenant(db, "Fremd")
    _enable(db, tenant)
    _enable(db, other)
    foreign_group = _key(db, other.id, "group_expense")
    user = _admin(tenant.id)
    with pytest.raises(HTTPException) as exc:
        routes.update_account(foreign_group.public_id, AccountUpdate(name="X"), db=db, user=user)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        routes.delete_account(foreign_group.public_id, db=db, user=user)
    assert exc.value.status_code == 404
    with pytest.raises(HTTPException) as exc:
        routes.create_account(AccountCreate(kind="expense", name="X", parent_id=foreign_group.public_id), db=db, user=user)
    assert exc.value.detail["code"] == "parent_not_found"
    # Datenbank als Rückfall: Gruppe eines fremden Mandanten
    own = _key(db, tenant.id, "material")
    with _rejected(db) as _exc:
        db.execute(text("UPDATE ledger_account SET parent_id = :p WHERE id = :id"), {"p": foreign_group.id, "id": own.id})


def test_write_routes_need_finances_manage(db):
    tenant = _tenant(db, "Leser")
    _enable(db, tenant)
    reader = make_current_user(tenant.id, permissions=frozenset({"finances.read"}), features=FEATURES)
    routes.list_accounts(fiscal_year_id=None, include_archived=False, db=db, user=reader)
    group = _key(db, tenant.id, "group_expense")
    calls = [
        lambda: routes.create_account(AccountCreate(kind="expense", name="X"), db=db, user=reader),
        lambda: routes.update_account(group.public_id, AccountUpdate(name="X"), db=db, user=reader),
        lambda: routes.delete_account(group.public_id, db=db, user=reader),
        lambda: routes.apply_account_template(AccountTemplateApply(template="verein"), db=db, user=reader),
        lambda: routes.put_accounting_settings(AccountingSettingsWrite(enabled=False), db=db, user=reader),
    ]
    for call in calls:
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 403


# ── Datenbank: Gruppen, Spiegel-Trigger ──────────────────────────────────────


def test_group_never_carries_lines(db):
    tenant = _tenant(db, "Gruppe ohne Buchung")
    cash = make_finance_account(db, tenant.id, "Kasse")
    _enable(db, tenant)
    group = _key(db, tenant.id, "group_income")
    with _rejected(db) as exc:
        _insert_tx(db, cash, "5.00", group.id)  # Spiegel-Trigger: HX002
    assert "ledger_category_invalid" in str(exc.value)
    tx = _insert_tx(db, cash, "5.00", _key(db, tenant.id, "member_fees").id)
    entry = db.scalar(select(LedgerEntry.id).where(LedgerEntry.finance_transaction_id == tx))
    with _rejected(db) as exc:
        db.execute(text("UPDATE ledger_line SET ledger_account_id = :g WHERE entry_id = :e AND credit_rappen > 0"),
                   {"g": group.id, "e": entry})
    assert "ledger_account_is_group" in str(exc.value)
    # Ein Konto mit Buchungen wird keine Gruppe
    with _rejected(db) as _exc:
        db.execute(text("UPDATE ledger_account SET is_group = true WHERE template_key = 'member_fees' AND tenant_id = :t"),
                   {"t": tenant.id})


def test_mirror_trigger_accepts_balance_accounts_as_counter_account(db):
    """Kernbefund F1: «Bank an Debitoren» und «Kasse an Darlehen» als einfache Buchung."""
    tenant = _tenant(db, "Bilanzkonto Gegenkonto")
    bank = make_finance_account(db, tenant.id, "Bank")
    cash = make_finance_account(db, tenant.id, "Kasse")
    _enable(db, tenant)
    receivables = _key(db, tenant.id, "receivables")
    loan = routes.create_account(AccountCreate(kind="liability", name="Darlehen", number="240"), db=db, user=_admin(tenant.id))
    loan_id = db.scalar(select(LedgerAccount.id).where(LedgerAccount.public_id == loan.id))

    tx = _insert_tx(db, bank, "150.00", receivables.id)
    _insert_tx(db, cash, "500.00", loan_id)
    _immediate(db)
    entry = db.scalar(select(LedgerEntry).where(LedgerEntry.finance_transaction_id == tx))
    lines = {(line.ledger_account_id, line.debit_rappen, line.credit_rappen) for line in db.scalars(
        select(LedgerLine).where(LedgerLine.entry_id == entry.id))}
    money = db.scalar(select(LedgerAccount.id).where(LedgerAccount.finance_account_id == bank.id))
    assert lines == {(money, 15000, 0), (receivables.id, 0, 15000)}
    assert ledger_service.verify(db, tenant.id).ok

    # Nie ein Geldkonto als Gegenkonto (wäre eine Umbuchung) und nie ein fremdes Konto
    cash_ledger = db.scalar(select(LedgerAccount.id).where(LedgerAccount.finance_account_id == cash.id))
    with _rejected(db) as _exc:
        _insert_tx(db, bank, "1.00", cash_ledger)
    other = _tenant(db, "Fremdes Gegenkonto")
    _enable(db, other)
    with _rejected(db) as _exc:
        _insert_tx(db, bank, "1.00", _key(db, other.id, "receivables").id)


def test_mirror_trigger_respects_closed_year(db):
    tenant = _tenant(db, "Jahressperre")
    bank = make_finance_account(db, tenant.id, "Bank")
    _enable(db, tenant)
    last = TODAY.year - 1
    fiscal_year_service.ensure_years(db, tenant.id, upto=TODAY, since=date(last, 1, 1))
    year = db.scalar(select(FiscalYear).where(FiscalYear.tenant_id == tenant.id, FiscalYear.start_date == date(last, 1, 1)))
    ledger_routes.close_fiscal_year(year.public_id, db=db, user=_admin(tenant.id))
    with _rejected(db) as exc:
        db.execute(
            text("INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
                 "VALUES (:a, 10, 'alt', :d, :c)"),
            {"a": bank.id, "d": date(last, 6, 1), "c": _key(db, tenant.id, "receivables").id},
        )
    assert "fiscal_year_closed" in str(exc.value)
    snapshot = db.scalar(select(FiscalYear.account_snapshot).where(FiscalYear.id == year.id))
    groups = [item for item in snapshot if item.get("is_group")]
    assert groups and all("parent_number" in item for item in snapshot)


# ── Recht «Geschäftsjahr abschliessen» ───────────────────────────────────────


def test_close_needs_finances_close_with_accounting(db):
    tenant = _tenant(db, "Abschluss Recht")
    _enable(db, tenant)
    last = TODAY.year - 1
    fiscal_year_service.ensure_years(db, tenant.id, upto=TODAY, since=date(last, 1, 1))
    year = db.scalar(select(FiscalYear).where(FiscalYear.tenant_id == tenant.id, FiscalYear.start_date == date(last, 1, 1)))
    manager = make_current_user(tenant.id, permissions=frozenset({"finances.manage", "finances.read"}), features=FEATURES)
    with pytest.raises(HTTPException) as exc:
        ledger_routes.close_fiscal_year(year.public_id, db=db, user=manager)
    assert exc.value.status_code == 403
    # Ohne Buchhaltung genügt finances.manage wie bisher
    plain = make_current_user(tenant.id, permissions=frozenset({"finances.manage", "finances.read"}), features=DEFAULT_TEST_FEATURES)
    closed = ledger_routes.close_fiscal_year(year.public_id, db=db, user=plain)
    assert closed.status == "closed"


def test_kassier_role_does_not_get_finances_close_by_default(db):
    """MFA-Recht nicht in der Kassier-Rolle ab Werk: sonst würde jedes Kassier-Konto MFA-pflichtig."""
    tenant = _tenant(db, "Kassier Seed")
    keys = set(db.scalars(text(
        "SELECT p.permission_key FROM tenant_role r JOIN tenant_role_permission p ON p.role_id = r.id "
        "WHERE r.tenant_id = :t AND r.system_key = 'kassier'"), {"t": tenant.id}))
    assert "finances.close" not in keys


def test_close_readonly_accounting_falls_back_to_finances_manage(db):
    tenant = _tenant(db, "Nur lesen")
    _enable(db, tenant)
    last = TODAY.year - 1
    fiscal_year_service.ensure_years(db, tenant.id, upto=TODAY, since=date(last, 1, 1))
    year = db.scalar(select(FiscalYear).where(FiscalYear.tenant_id == tenant.id, FiscalYear.start_date == date(last, 1, 1)))
    user = make_current_user(tenant.id, permissions=frozenset({"finances.manage", "finances.read"}), features=DEFAULT_TEST_FEATURES)
    user = dataclasses.replace(user, current_tenant_read_only_features=frozenset({"accounting"}))
    assert ledger_routes.close_fiscal_year(year.public_id, db=db, user=user).status == "closed"


def test_switch_off_needs_finances_close_and_on_needs_finances_manage(db):
    tenant = _tenant(db, "Schalter Rechte")
    _enable(db, tenant)
    settings_only = make_current_user(tenant.id, permissions=frozenset({"settings.manage", "finances.manage", "finances.read"}),
                                      features=FEATURES)
    with pytest.raises(HTTPException) as exc:
        routes.put_accounting_settings(AccountingSettingsWrite(enabled=False), db=db, user=settings_only)
    assert exc.value.status_code == 403
    other = _tenant(db, "Schalter ohne Finanzrecht")
    no_finance = make_current_user(other.id, permissions=frozenset({"settings.manage", "finances.read"}), features=FEATURES)
    with pytest.raises(HTTPException) as exc:
        routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="verein"), db=db, user=no_finance)
    assert exc.value.status_code == 403


# ── Datenbank: tenant_finance_settings ───────────────────────────────────────


@pytest.mark.parametrize("role", ["hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker"])
def test_finance_settings_not_readable_by_side_roles(db, role):
    if not db.scalar(text("SELECT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :r)"), {"r": role}):
        pytest.skip(f"Rolle {role} fehlt in dieser Datenbank")
    assert db.scalar(text("SELECT has_table_privilege(:r, 'public.tenant_finance_settings', 'SELECT')"), {"r": role}) is False


def test_finance_settings_has_rls_policy(db):
    assert db.scalar(text(
        "SELECT relrowsecurity FROM pg_class WHERE oid = 'public.tenant_finance_settings'::regclass")) is True
    assert db.scalar(text(
        "SELECT count(*) FROM pg_policies WHERE tablename = 'tenant_finance_settings' AND policyname = 'tenant_isolation'")) == 1
