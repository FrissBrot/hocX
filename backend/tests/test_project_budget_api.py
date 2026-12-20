"""Projekt-/Lagerbudget-Routen (app/api/routes/finance_project_budget.py): Rechte-/Feature-Gating,
Happy Path, Termin-Auflösung (nur sichtbar, sonst 404). Rechnung und Isolation sind in
test_project_budget_service abgedeckt."""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import finance_accounting as acc_routes
from app.api.routes import finance_project_budget as routes
from app.models.entities import LedgerAccount
from app.schemas.accounting import AccountingSettingsWrite
from app.schemas.project_budget import ProjectBudgetLineWrite
from app.services import finance_book_service, fiscal_year_service
from app.services.event_service import swiss_today
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    GRANDFATHERED_FEATURES,
    make_current_user,
    make_event,
    make_finance_account,
    make_tenant,
)

TODAY = swiss_today()


def _setup(db, name="PB-API"):
    tenant = make_tenant(db, name, features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    bank = make_finance_account(db, tenant.id, "Bank")
    acc_routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    book = finance_book_service.ensure_default(db, tenant.id)
    fiscal_year_service.ensure_years(db, tenant.id, book.id, upto=TODAY, since=TODAY)
    member_fees = db.scalar(
        select(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key == "member_fees")
    )
    camp = make_event(db, tenant.id, "Pfingstlager", event_date=TODAY)
    db.execute(
        text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id, event_id) "
            "VALUES (:a, :amt, 'api', :on, :c, :e)"
        ),
        {"a": bank.id, "amt": Decimal("1500.00"), "on": TODAY, "c": member_fees.id, "e": camp.id},
    )
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.flush()
    return tenant, admin, book, member_fees, camp


def test_put_then_get_happy_path(db):
    _tenant, admin, _book, member_fees, camp = _setup(db)
    result = routes.set_project_budget_line(
        camp.public_id, member_fees.public_id, ProjectBudgetLineWrite(amount_rappen=100_000, note=None),
        db=db, user=admin,
    )
    assert result.has_budget is True and result.event_id == camp.public_id
    line = next(line for line in result.lines if line.number == "410")
    assert line.budget_rappen == 100_000 and line.actual_rappen == 150_000
    assert line.over_budget is False  # Ertrag warnt nie

    detail = routes.read_event_budget(camp.public_id, db=db, user=admin)
    assert detail.has_budget is True and len(detail.lines) == 1

    overview = routes.read_overview(db=db, user=admin)
    assert len(overview.items) == 1 and overview.items[0].event_id == camp.public_id

    routes.delete_project_budget_line(camp.public_id, member_fees.public_id, db=db, user=admin)
    assert routes.read_event_budget(camp.public_id, db=db, user=admin).lines == []


def test_overview_sorted_by_event_date(db):
    """Die Übersicht ordnet die Termine nach Datum (Route über die sichtbaren Labels)."""
    from datetime import timedelta

    _tenant, admin, _book, member_fees, camp = _setup(db)
    earlier = make_event(db, admin.current_tenant_id, "Frühlingslager", event_date=TODAY - timedelta(days=60))
    routes.set_project_budget_line(camp.public_id, member_fees.public_id, ProjectBudgetLineWrite(amount_rappen=1000), db=db, user=admin)
    routes.set_project_budget_line(earlier.public_id, member_fees.public_id, ProjectBudgetLineWrite(amount_rappen=1000), db=db, user=admin)
    overview = routes.read_overview(db=db, user=admin)
    assert [item.event_id for item in overview.items] == [earlier.public_id, camp.public_id]


def test_read_requires_accounting_feature(db):
    tenant, _admin, _book, _member, _camp = _setup(db)
    no_acc = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES))
    with pytest.raises(HTTPException) as exc:
        routes.read_overview(db=db, user=no_acc)
    assert exc.value.status_code == 403


def test_write_requires_manage(db):
    tenant, _admin, _book, member_fees, camp = _setup(db)
    reader = make_current_user(tenant.id, role="reader", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    with pytest.raises(HTTPException) as exc:
        routes.set_project_budget_line(
            camp.public_id, member_fees.public_id, ProjectBudgetLineWrite(amount_rappen=1), db=db, user=reader
        )
    assert exc.value.status_code == 403


def test_unknown_event_is_404(db):
    _tenant, admin, _book, member_fees, _camp = _setup(db)
    with pytest.raises(HTTPException) as exc:
        routes.read_event_budget(uuid.uuid4(), db=db, user=admin)
    assert exc.value.status_code == 404


def test_foreign_tenant_event_is_404(db):
    """Termin eines anderen Mandanten ist nicht sichtbar -> 404 (kein Existenz-Orakel, keine
    Cross-Tenant-Termine)."""
    _tenant, admin, _book, _member, _camp = _setup(db)
    other = make_tenant(db, "PB-API Fremd", features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    foreign_event = make_event(db, other.id, "Fremdes Lager", event_date=TODAY)
    with pytest.raises(HTTPException) as exc:
        routes.read_event_budget(foreign_event.public_id, db=db, user=admin)
    assert exc.value.status_code == 404
