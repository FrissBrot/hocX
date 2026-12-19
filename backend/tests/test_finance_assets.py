"""Abschreibungen (Anlagegüter, 1.18 Paket 4, Migration 1900): Anlage, Plan, Buchen (idempotent),
Storno, Mandantentrennung, Rechte/Feature, Kassenbuch-Ablehnung, Jahressperre, Integrität.

Nur in doppischen Büchern. Die Buchung läuft über den Journalweg (Soll Abschreibungsaufwand /
Haben Anlagekonto); der verzögerte Soll=Haben-Trigger wird mit ``_immediate`` erzwungen.
"""
from __future__ import annotations

from datetime import UTC, date, datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import finance_accounting as accounting_routes
from app.api.routes import finance_assets as routes
from app.models.entities import FinanceAssetDepreciation, FiscalYear, LedgerAccount, LedgerEntry, LedgerLine
from app.schemas.accounting import AccountingSettingsWrite
from app.schemas.finance_asset import AssetCreate, AssetUpdate, DepreciationBook, DepreciationReverse
from app.services import finance_asset_service, finance_book_service, journal_service, ledger_service
from app.services.event_service import swiss_today
from tests.factories import GRANDFATHERED_FEATURES, make_current_user, make_finance_account, make_tenant

TODAY = swiss_today()
FEATURES = frozenset({"finance", "accounting"} | set(GRANDFATHERED_FEATURES))
ACQ_YEAR = TODAY.year - 3  # Anschaffung in der Vergangenheit, damit die ersten Jahre buchbar sind


def _immediate(db):
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("SET CONSTRAINTS ALL DEFERRED"))


def _admin(tenant_id: int):
    return make_current_user(tenant_id, role="admin", features=FEATURES)


def _mk_account(db, tenant_id, book_id, *, kind, number, name):
    acct = LedgerAccount(tenant_id=tenant_id, book_id=book_id, kind=kind, number=number, name=name)
    db.add(acct)
    db.flush()
    return acct


def _setup(db, name: str):
    """Organisation mit eingeschalteter Buchhaltung (doppisches Standard-Buch) sowie je einem
    Anlagekonto (Aktiv) und Abschreibungskonto (Aufwand)."""
    tenant = make_tenant(db, name, features=(*GRANDFATHERED_FEATURES, "finance", "accounting"))
    cash = make_finance_account(db, tenant.id, "Kasse")
    book = finance_book_service.ensure_default(db, tenant.id)
    ledger_service.ensure_chart(db, book.id)
    ledger_service.money_account_id(db, cash.id, book.id)
    admin = _admin(tenant.id)
    numbers = {
        item.account_id: item.suggested_number
        for item in accounting_routes.get_accounting_settings(chart="jugendverein", db=db, user=admin).money_accounts
    }
    accounting_routes.put_accounting_settings(
        AccountingSettingsWrite(enabled=True, chart="jugendverein", money_account_numbers=numbers), db=db, user=admin
    )
    asset_acct = _mk_account(db, tenant.id, book.id, kind="asset", number="1500", name="Mobiliar")
    expense_acct = _mk_account(db, tenant.id, book.id, kind="expense", number="6900", name="Abschreibungen")
    return tenant, book, admin, asset_acct, expense_acct


def _create(db, admin, asset_acct, expense_acct, *, value=120000, years=3, mode="full", month=6):
    return routes.create_asset(
        AssetCreate(
            name="Mobiliar", acquisition_value_rappen=value, acquisition_date=date(ACQ_YEAR, month, 1),
            useful_life_years=years, asset_account_id=asset_acct.public_id,
            depreciation_account_id=expense_acct.public_id, first_year_mode=mode,
        ),
        db=db, user=admin,
    )


# ── Anlage + Plan ──────────────────────────────────────────────────────────────


def test_create_builds_plan(db):
    _tenant, _book, admin, asset_acct, expense_acct = _setup(db, "Anlage Plan")
    plan = _create(db, admin, asset_acct, expense_acct)
    assert plan.asset.acquisition_value_rappen == 120000
    assert [p.year for p in plan.periods] == [ACQ_YEAR, ACQ_YEAR + 1, ACQ_YEAR + 2]
    assert [p.depreciation_rappen for p in plan.periods] == [40000, 40000, 40000]
    assert all(not p.booked for p in plan.periods)
    assert plan.asset.residual_rappen == 120000
    assert plan.periods[0].can_book and plan.periods[-1].can_book  # alle drei Jahre liegen in der Vergangenheit


def test_cashbook_asset_rejected(db):
    tenant, _book, admin, asset_acct, expense_acct = _setup(db, "Kassenbuch")
    cash_book = finance_book_service.create_book(db, tenant.id, name="Milchbüchlein", method="cashbook", chart=None, currency="CHF", actor_user_id=1)
    with pytest.raises(HTTPException) as exc:
        routes.create_asset(
            AssetCreate(
                name="X", acquisition_value_rappen=1000, acquisition_date=date(ACQ_YEAR, 1, 1), useful_life_years=2,
                asset_account_id=asset_acct.public_id, depreciation_account_id=expense_acct.public_id, first_year_mode="full",
            ),
            book=cash_book.public_id, db=db, user=admin,
        )
    assert exc.value.detail["code"] == "not_double_book"


def test_wrong_account_kinds_rejected(db):
    _tenant, _book, admin, asset_acct, expense_acct = _setup(db, "Kontoart")
    # Anlagekonto und Abschreibungskonto vertauscht -> Anlagekonto ist Aufwand, ungültig.
    with pytest.raises(HTTPException) as exc:
        routes.create_asset(
            AssetCreate(
                name="X", acquisition_value_rappen=1000, acquisition_date=date(ACQ_YEAR, 1, 1), useful_life_years=2,
                asset_account_id=expense_acct.public_id, depreciation_account_id=asset_acct.public_id, first_year_mode="full",
            ),
            db=db, user=admin,
        )
    assert exc.value.status_code == 422 and exc.value.detail["code"] == "asset_account_invalid"


# ── Buchen (idempotent) ──────────────────────────────────────────────────────────


def test_book_year_is_idempotent_and_posts_journal(db):
    tenant, _book, admin, asset_acct, expense_acct = _setup(db, "Buchen")
    _create(db, admin, asset_acct, expense_acct)
    asset = finance_asset_service.list_assets(db, _book_id(db, tenant.id))[0]
    plan = routes.book_year(asset.public_id, DepreciationBook(year=ACQ_YEAR), db=db, user=admin)
    _immediate(db)
    booked = [p for p in plan.periods if p.year == ACQ_YEAR][0]
    assert booked.booked and booked.booked_rappen == 40000 and booked.booked_entry_number is not None
    assert plan.asset.booked_total_rappen == 40000 and plan.asset.residual_rappen == 80000
    # Journalbuchung: Soll Abschreibungskonto 40000, Haben Anlagekonto 40000
    debit = db.scalar(select(LedgerLine.debit_rappen).where(LedgerLine.ledger_account_id == expense_acct.id))
    credit = db.scalar(select(LedgerLine.credit_rappen).where(LedgerLine.ledger_account_id == asset_acct.id))
    assert debit == 40000 and credit == 40000
    # Zweites Buchen desselben Jahres -> abgelehnt (idempotent, kein Doppelbuchen)
    with pytest.raises(HTTPException) as exc:
        routes.book_year(asset.public_id, DepreciationBook(year=ACQ_YEAR), db=db, user=admin)
    assert exc.value.detail["code"] == "already_booked"


def test_book_due_catches_up_all_open_years(db):
    tenant, _book, admin, asset_acct, expense_acct = _setup(db, "Nachbuchen")
    _create(db, admin, asset_acct, expense_acct)
    asset = finance_asset_service.list_assets(db, _book_id(db, tenant.id))[0]
    plan = routes.book_due(asset.public_id, db=db, user=admin)
    _immediate(db)
    assert all(p.booked for p in plan.periods)  # alle drei Jahre liegen in der Vergangenheit
    assert plan.asset.residual_rappen == 0 and plan.asset.fully_depreciated


def test_future_year_not_bookable(db):
    tenant, _book, admin, asset_acct, expense_acct = _setup(db, "Zukunft")
    # Anschaffung in diesem Jahr, Nutzungsdauer 5 -> spätere Jahre liegen in der Zukunft.
    routes.create_asset(
        AssetCreate(
            name="Laptop", acquisition_value_rappen=100000, acquisition_date=date(TODAY.year, 1, 1), useful_life_years=5,
            asset_account_id=asset_acct.public_id, depreciation_account_id=expense_acct.public_id, first_year_mode="full",
        ),
        db=db, user=admin,
    )
    asset = finance_asset_service.list_assets(db, _book_id(db, tenant.id))[0]
    with pytest.raises(HTTPException) as exc:
        routes.book_year(asset.public_id, DepreciationBook(year=TODAY.year + 1), db=db, user=admin)
    assert exc.value.detail["code"] == "future_year"


# ── Storno ───────────────────────────────────────────────────────────────────────


def test_reverse_makes_year_bookable_again(db):
    tenant, _book, admin, asset_acct, expense_acct = _setup(db, "Storno")
    _create(db, admin, asset_acct, expense_acct)
    asset = finance_asset_service.list_assets(db, _book_id(db, tenant.id))[0]
    routes.book_year(asset.public_id, DepreciationBook(year=ACQ_YEAR), db=db, user=admin)
    _immediate(db)
    plan = routes.reverse_depreciation(asset.public_id, ACQ_YEAR, DepreciationReverse(reason="Betrag korrigieren"), db=db, user=admin)
    _immediate(db)
    reopened = [p for p in plan.periods if p.year == ACQ_YEAR][0]
    assert not reopened.booked and reopened.can_book
    assert plan.asset.booked_total_rappen == 0
    # Nach dem Storno ist das Jahr wieder buchbar (Teilindex nur auf aktive Buchungen)
    plan2 = routes.book_year(asset.public_id, DepreciationBook(year=ACQ_YEAR), db=db, user=admin)
    _immediate(db)
    assert [p for p in plan2.periods if p.year == ACQ_YEAR][0].booked


def test_closed_year_booking_rejected(db):
    tenant, book, admin, asset_acct, expense_acct = _setup(db, "Jahressperre")
    _create(db, admin, asset_acct, expense_acct)
    db.add(FiscalYear(
        tenant_id=tenant.id, book_id=book.id, start_date=date(ACQ_YEAR, 1, 1), end_date=date(ACQ_YEAR, 12, 31),
        label=str(ACQ_YEAR), status="closed", closed_at=datetime.now(UTC),
    ))
    db.flush()
    asset = finance_asset_service.list_assets(db, book.id)[0]
    with pytest.raises(HTTPException) as exc:
        routes.book_year(asset.public_id, DepreciationBook(year=ACQ_YEAR), db=db, user=admin)
    assert exc.value.detail["code"] == "fiscal_year_closed"


# ── Rechte / Feature / Mandantentrennung ─────────────────────────────────────────


def test_read_only_user_cannot_create(db):
    tenant, _book, _admin, asset_acct, expense_acct = _setup(db, "Nur lesen")
    reader = make_current_user(tenant.id, permissions=frozenset({"finances.read"}), features=FEATURES)
    with pytest.raises(HTTPException) as exc:
        _create(db, reader, asset_acct, expense_acct)
    assert exc.value.status_code == 403


def test_feature_off_blocks_access(db):
    tenant, _book, _admin, asset_acct, expense_acct = _setup(db, "Feature aus")
    no_accounting = make_current_user(tenant.id, role="admin", features=frozenset({"finance"} | set(GRANDFATHERED_FEATURES)))
    with pytest.raises(HTTPException) as exc:
        routes.list_assets(db=db, user=no_accounting)
    assert exc.value.status_code == 403


def test_tenant_isolation(db):
    tenant_a, book_a, admin_a, asset_a, expense_a = _setup(db, "Mandant A")
    _create(db, admin_a, asset_a, expense_a)
    asset = finance_asset_service.list_assets(db, book_a.id)[0]
    _tenant_b, _book_b, admin_b, _asset_b, _expense_b = _setup(db, "Mandant B")
    with pytest.raises(HTTPException) as exc:
        routes.get_asset(asset.public_id, db=db, user=admin_b)
    assert exc.value.status_code == 404


# ── Integrität / Änderungssperre ─────────────────────────────────────────────────


def test_edit_financial_fields_blocked_after_booking(db):
    tenant, book, admin, asset_acct, expense_acct = _setup(db, "Sperre")
    _create(db, admin, asset_acct, expense_acct)
    asset = finance_asset_service.list_assets(db, book.id)[0]
    routes.book_year(asset.public_id, DepreciationBook(year=ACQ_YEAR), db=db, user=admin)
    _immediate(db)
    # Name darf, Wert nicht
    routes.update_asset(asset.public_id, AssetUpdate(name="Mobiliar neu"), db=db, user=admin)
    with pytest.raises(HTTPException) as exc:
        routes.update_asset(asset.public_id, AssetUpdate(acquisition_value_rappen=99999), db=db, user=admin)
    assert exc.value.detail["code"] == "asset_in_use"


def test_consistency_clean_and_detects_tamper(db):
    tenant, book, admin, asset_acct, expense_acct = _setup(db, "Integrität")
    _create(db, admin, asset_acct, expense_acct)
    asset = finance_asset_service.list_assets(db, book.id)[0]
    routes.book_year(asset.public_id, DepreciationBook(year=ACQ_YEAR), db=db, user=admin)
    _immediate(db)
    assert finance_asset_service.depreciation_consistency(db, tenant.id) == []
    # Betrag der Buchungszeile verfälschen -> Integritätsprüfung schlägt an
    row = db.scalar(select(FinanceAssetDepreciation).where(FinanceAssetDepreciation.asset_id == asset.id))
    db.execute(text("UPDATE finance_asset_depreciation SET amount_rappen = amount_rappen + 1 WHERE id = :i"), {"i": row.id})
    db.flush()
    db.expire_all()  # Roh-UPDATE umgeht die ORM-Identität: neu laden, sonst sieht die Prüfung den alten Betrag
    mismatches = finance_asset_service.depreciation_consistency(db, tenant.id)
    assert any(m.reason == "entry_amount" for m in mismatches)


def test_consistency_detects_journal_side_reversal(db):
    # Wird die Journalbuchung direkt über das Journal storniert (nicht über die Anlage), bleibt die
    # Abschreibungs-Zeile aktiv (reversed_at NULL) -> die Integritätsprüfung muss das melden.
    tenant, book, admin, asset_acct, expense_acct = _setup(db, "Journal-Storno")
    _create(db, admin, asset_acct, expense_acct)
    asset = finance_asset_service.list_assets(db, book.id)[0]
    routes.book_year(asset.public_id, DepreciationBook(year=ACQ_YEAR), db=db, user=admin)
    _immediate(db)
    row = db.scalar(select(FinanceAssetDepreciation).where(FinanceAssetDepreciation.asset_id == asset.id))
    entry = db.get(LedgerEntry, row.ledger_entry_id)
    journal_service.reverse_journal(db, tenant.id, book.id, actor_user_id=1, entry_public_id=entry.public_id, reason="Direkt im Journal")
    _immediate(db)
    db.expire_all()
    mismatches = finance_asset_service.depreciation_consistency(db, tenant.id)
    assert any(m.reason == "entry_reversed_in_journal" for m in mismatches)


def _book_id(db, tenant_id: int) -> int:
    return finance_book_service.ensure_default(db, tenant_id).id
