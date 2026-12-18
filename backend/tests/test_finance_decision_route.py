"""Finanzbeschluss-Routen (app/api/routes/finance_decision.py) und Budget-Warnung beim Buchen
(app/api/routes/finance.py) - Qualitätsregel Finanzen 1.18 (Paket 2).

Ruft die Routenfunktionen direkt mit DB und Nutzer auf (wie test_budget_service). Prüft:
- Beschluss anlegen/lesen über die Route (mit Ist gegen den beschlossenen Betrag),
- Ausgabe mit Bezug auf den Beschluss (Part 2) -> ``decision_id`` in der Antwort,
- Budget-Warnung beim Buchen über das Budget (Part 3, Entscheid 18.12.: warnen, nie blockieren),
- Beschluss eines fremden Mandanten ist nicht lesbar (404 statt Orakel).
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import finance as finance_routes
from app.api.routes import finance_accounting as acc_routes
from app.api.routes import finance_decision as decision_routes
from app.models.entities import FinanceAccount, LedgerAccount
from app.schemas.accounting import AccountingSettingsWrite
from app.schemas.finance import FinanceTransactionCreate
from app.schemas.finance_decision import FinanceDecisionCreate
from app.services import finance_book_service, fiscal_year_service
from app.services.event_service import swiss_today
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    GRANDFATHERED_FEATURES,
    make_current_user,
    make_finance_account,
    make_protocol,
    make_protocol_element,
    make_template,
    make_tenant,
)

TODAY = swiss_today()


def _setup(db, name="BeschlussRoute"):
    tenant = make_tenant(db, name, features=GRANDFATHERED_FEATURES + ("finance", "accounting"))
    admin = make_current_user(tenant.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"}))
    bank = make_finance_account(db, tenant.id, "Bank")
    acc_routes.put_accounting_settings(AccountingSettingsWrite(enabled=True, chart="jugendverein"), db=db, user=admin)
    book = finance_book_service.ensure_default(db, tenant.id)
    fiscal_year_service.ensure_years(db, tenant.id, book.id, upto=TODAY, since=TODAY)
    accounts = {
        row.template_key: row
        for row in db.scalars(
            select(LedgerAccount).where(LedgerAccount.tenant_id == tenant.id, LedgerAccount.template_key.is_not(None))
        )
    }
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    element = make_protocol_element(db, protocol.id)
    db.flush()
    return tenant, admin, book, accounts, protocol, element, bank


def test_decision_route_create_and_read(db):
    tenant, admin, book, accounts, protocol, element, bank = _setup(db)
    created = decision_routes.create_decision(
        FinanceDecisionCreate(
            element_id=element.public_id, account_id=accounts["material"].public_id,
            title="Materialbudget", amount_rappen=20_000, note="per Beschluss",
        ),
        db=db, user=admin,
    )
    assert created.amount_rappen == 20_000
    assert created.editable is True and created.status == "draft"
    assert created.actual_rappen == 0 and created.over_budget is False
    read = decision_routes.read_decision(created.id, db=db, user=admin)
    assert read.id == created.id and read.title == "Materialbudget"
    listed = decision_routes.list_decisions(protocol=protocol.public_id, element=None, db=db, user=admin)
    assert [d.id for d in listed] == [created.id]


def test_booking_reference_and_over_budget_warning(db):
    tenant, admin, book, accounts, protocol, element, bank = _setup(db)
    decision = decision_routes.create_decision(
        FinanceDecisionCreate(
            element_id=element.public_id, account_id=accounts["material"].public_id,
            title="Materialbudget", amount_rappen=10_000, note=None,
        ),
        db=db, user=admin,
    )
    # Ausgabe 150.00 > 100.00 Budget, mit Bezug auf den Beschluss (Part 2).
    tx = finance_routes.create_transaction(
        bank.public_id,
        FinanceTransactionCreate(
            amount=Decimal("-150.00"), description="Material gekauft", transaction_date=TODAY,
            category_id=accounts["material"].public_id, decision_id=decision.id,
        ),
        db=db, user=admin,
    )
    assert tx.decision_id == decision.id  # Part 2: Bezug gespeichert
    # Part 3: Warnung, aber die Buchung ist gültig (nicht blockiert).
    assert tx.budget_warning is not None
    assert tx.budget_warning.remaining_rappen == -5_000
    assert tx.budget_warning.from_decision is True
    assert tx.budget_warning.account_id == accounts["material"].public_id


def test_booking_without_budget_has_no_warning(db):
    tenant, admin, book, accounts, protocol, element, bank = _setup(db)
    tx = finance_routes.create_transaction(
        bank.public_id,
        FinanceTransactionCreate(
            amount=Decimal("-50.00"), description="Ohne Budget", transaction_date=TODAY,
            category_id=accounts["material"].public_id,
        ),
        db=db, user=admin,
    )
    assert tx.budget_warning is None


def test_foreign_tenant_decision_not_readable(db):
    tenant_a, admin_a, book_a, accounts_a, protocol_a, element_a, bank_a = _setup(db, name="A")
    decision = decision_routes.create_decision(
        FinanceDecisionCreate(
            element_id=element_a.public_id, account_id=accounts_a["material"].public_id,
            title="A", amount_rappen=10_000, note=None,
        ),
        db=db, user=admin_a,
    )
    _, admin_b, *_ = _setup(db, name="B")
    with pytest.raises(HTTPException) as exc:
        decision_routes.read_decision(decision.id, db=db, user=admin_b)
    assert exc.value.status_code == 404
