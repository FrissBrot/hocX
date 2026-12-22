"""Aufgabenpaket-Budget-Routen (app/api/routes/finance_task_package_budget.py): Rechte-/Feature-
Gating, Happy Path, Aufgabenpaket-Auflösung (nur sichtbar, sonst 404) und - analog zur
Termin-Klassifizierung (test_event_classification) - keine Leckage von Aufgabenpaket-Namen an eine
Person ohne ``templates.manage``. Rechnung und Isolation sind in test_task_package_budget_service
abgedeckt."""
from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import finance_accounting as acc_routes
from app.api.routes import finance_task_package_budget as routes
from app.models.entities import LedgerAccount, TaskPackage
from app.schemas.accounting import AccountingSettingsWrite
from app.schemas.task_package_budget import TaskPackageBudgetLineWrite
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


def _make_package(db, tenant_id, name="Sommerlager"):
    package = TaskPackage(tenant_id=tenant_id, name=name)
    db.add(package)
    db.flush()
    return package


def _setup(db, name="TPB-API"):
    tenant = make_tenant(db, name, features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    bank = make_finance_account(db, tenant.id, "Bank")
    acc_routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    book = finance_book_service.ensure_default(db, tenant.id)
    fiscal_year_service.ensure_years(db, tenant.id, book.id, upto=TODAY, since=TODAY)
    member_fees = db.scalar(
        select(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key == "member_fees")
    )
    camp = _make_package(db, tenant.id, "Sommerlager")
    db.execute(
        text(
            "INSERT INTO finance_transaction (account_id, amount, description, transaction_date, category_id, task_package_id) "
            "VALUES (:a, :amt, 'api', :on, :c, :tp)"
        ),
        {"a": bank.id, "amt": Decimal("1500.00"), "on": TODAY, "c": member_fees.id, "tp": camp.id},
    )
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.flush()
    return tenant, admin, book, member_fees, camp


def test_put_then_get_happy_path(db):
    _tenant, admin, _book, member_fees, camp = _setup(db)
    result = routes.set_task_package_budget_line(
        camp.public_id, member_fees.public_id, TaskPackageBudgetLineWrite(amount_rappen=100_000, note=None),
        db=db, user=admin,
    )
    assert result.has_budget is True and result.task_package_id == camp.public_id
    assert result.task_package_name == "Sommerlager"
    line = next(line for line in result.lines if line.number == "410")
    assert line.budget_rappen == 100_000 and line.actual_rappen == 150_000
    assert line.over_budget is False  # Ertrag warnt nie

    detail = routes.read_package_budget(camp.public_id, db=db, user=admin)
    assert detail.has_budget is True and len(detail.lines) == 1

    overview = routes.read_overview(db=db, user=admin)
    assert len(overview.items) == 1 and overview.items[0].task_package_id == camp.public_id

    routes.delete_task_package_budget_line(camp.public_id, member_fees.public_id, db=db, user=admin)
    assert routes.read_package_budget(camp.public_id, db=db, user=admin).lines == []


def test_overview_sorted_by_name(db):
    """Die Übersicht ordnet die Aufgabenpakete nach Name (Route über die sichtbaren Labels)."""
    _tenant, admin, _book, member_fees, camp = _setup(db)
    anfang = _make_package(db, admin.current_tenant_id, "Anfangslager")
    routes.set_task_package_budget_line(camp.public_id, member_fees.public_id, TaskPackageBudgetLineWrite(amount_rappen=1000), db=db, user=admin)
    routes.set_task_package_budget_line(anfang.public_id, member_fees.public_id, TaskPackageBudgetLineWrite(amount_rappen=1000), db=db, user=admin)
    overview = routes.read_overview(db=db, user=admin)
    assert [item.task_package_id for item in overview.items] == [anfang.public_id, camp.public_id]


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
        routes.set_task_package_budget_line(
            camp.public_id, member_fees.public_id, TaskPackageBudgetLineWrite(amount_rappen=1), db=db, user=reader
        )
    assert exc.value.status_code == 403


def test_unknown_package_is_404(db):
    _tenant, admin, _book, member_fees, _camp = _setup(db)
    with pytest.raises(HTTPException) as exc:
        routes.read_package_budget(uuid.uuid4(), db=db, user=admin)
    assert exc.value.status_code == 404


def test_foreign_tenant_package_is_404(db):
    """Aufgabenpaket eines anderen Mandanten ist nicht sichtbar -> 404 (kein Existenz-Orakel)."""
    _tenant, admin, _book, _member, _camp = _setup(db)
    other = make_tenant(db, "TPB-API Fremd", features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    foreign_package = _make_package(db, other.id, "Fremdes Lager")
    with pytest.raises(HTTPException) as exc:
        routes.read_package_budget(foreign_package.public_id, db=db, user=admin)
    assert exc.value.status_code == 404


def test_no_name_leak_without_templates_manage(db):
    """Analog test_event_classification: Eine Person mit ``finances.read`` + Feature ``accounting``,
    aber OHNE ``templates.manage`` sieht in der Übersicht keine Aufgabenpaket-Namen (das budgetierte
    Paket fällt ganz aus der Antwort) und bekommt im Detail 404 - keine Leckage von Paket-Namen."""
    _tenant, admin, _book, member_fees, camp = _setup(db)
    routes.set_task_package_budget_line(camp.public_id, member_fees.public_id, TaskPackageBudgetLineWrite(amount_rappen=100_000), db=db, user=admin)
    # finances.read, aber kein templates.manage (nur Lesen der Finanzen):
    finance_only = make_current_user(
        admin.current_tenant_id, permissions=frozenset({"finances.read"}),
        features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}),
    )
    overview = routes.read_overview(db=db, user=finance_only)
    assert overview.items == []  # kein sichtbares Aufgabenpaket -> keine Zeile, kein Name
    with pytest.raises(HTTPException) as exc:
        routes.read_package_budget(camp.public_id, db=db, user=finance_only)
    assert exc.value.status_code == 404


def test_budget_amount_has_upper_bound(db):
    """Budgetbetrag ohne Obergrenze: 2**63 scheiterte erst in der Datenbank (409 «konnte nicht gespeichert
    werden»), Beträge über 2**53 verliert die Oberfläche (JavaScript-Zahl). Wie bei Rechnungen
    (finance_invoice) deckelt das Schema auf 99 999 999 999 Rappen -> 422 mit klarer Meldung."""
    from pydantic import ValidationError

    TaskPackageBudgetLineWrite(amount_rappen=99_999_999_999)
    for too_big in (100_000_000_000, 2**53 + 1, 2**63):
        with pytest.raises(ValidationError):
            TaskPackageBudgetLineWrite(amount_rappen=too_big)
