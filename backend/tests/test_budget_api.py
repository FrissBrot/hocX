"""Budget-Routen (app/api/routes/finance_budget.py): Rechte- und Feature-Gating, Happy Path.

Aufrufe direkt auf die Route-Funktionen (wie test_accounting_reports), mit Nutzern verschiedener
Rechte/Features. Mandanten-/Buch-Isolation und Rechnung sind in test_budget_service abgedeckt.
"""
from __future__ import annotations

from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import finance_accounting as acc_routes
from app.api.routes import finance_budget as routes
from app.models.entities import LedgerAccount
from app.schemas.accounting import AccountingSettingsWrite
from app.schemas.budget import BudgetLineWrite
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


def _setup(db):
    tenant = make_tenant(db, "Budget-API", features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    bank = make_finance_account(db, tenant.id, "Bank")
    acc_routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    book = finance_book_service.ensure_default(db, tenant.id)
    fiscal_year_service.ensure_years(db, tenant.id, book.id, upto=TODAY, since=TODAY)
    member_fees = db.scalar(
        select(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key == "member_fees")
    )
    db.execute(
        text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id) "
            "VALUES (:a, :amt, 'api', :on, :c)"
        ),
        {"a": bank.id, "amt": Decimal("1500.00"), "on": TODAY, "c": member_fees.id},
    )
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.flush()
    return tenant, admin, book, member_fees


def test_put_then_get_happy_path(db):
    tenant, admin, _book, member_fees = _setup(db)
    result = routes.set_budget_line(
        member_fees.public_id, BudgetLineWrite(amount_rappen=100_000, note=None), db=db, user=admin
    )
    assert result.has_budget is True
    line = next(line for line in result.lines if line.number == "410")
    assert line.budget_rappen == 100_000 and line.actual_rappen == 150_000
    assert line.over_budget is False  # Ertrag warnt nie

    read = routes.read_budget(db=db, user=admin)
    assert read.has_budget is True and len(read.lines) == 1

    routes.delete_budget_line(member_fees.public_id, db=db, user=admin)
    assert routes.read_budget(db=db, user=admin).lines == []


def test_read_requires_accounting_feature(db):
    tenant, _admin, _book, _member = _setup(db)
    # Nutzer ohne Feature «accounting» (nur finance): 403 feature.
    no_acc = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES))
    with pytest.raises(HTTPException) as exc:
        routes.read_budget(db=db, user=no_acc)
    assert exc.value.status_code == 403


def test_write_requires_manage(db):
    tenant, _admin, _book, member_fees = _setup(db)
    # Reader hat kein finances.manage: PUT 403 (require_permission vor Feature).
    reader = make_current_user(tenant.id, role="reader", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    with pytest.raises(HTTPException) as exc:
        routes.set_budget_line(member_fees.public_id, BudgetLineWrite(amount_rappen=1), db=db, user=reader)
    assert exc.value.status_code == 403
