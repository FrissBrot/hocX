"""Zusätzliche Bestätigung für Finanzaktionen (P4-O1, 1.17; app/services/finance_confirm.py).

Buchung ändern, löschen, stornieren, Konto oder Beleg löschen, Geschäftsjahr wiedereröffnen und
Bussen zurückerstatten verlangen eine frische Bestätigung (403 ``step_up_required``) - geprüft vor
jeder Änderung und vor dem Laden des Objekts. Mit frischer Anmeldung laufen sie wie bisher.
"""
from __future__ import annotations

import ast
import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import finance as finance_routes
from app.api.routes import finance_ledger as ledger_routes
from app.api.routes import finance_receipts as receipt_routes
from app.api.routes import fines as fines_routes
from app.api.routes import todo_fines as todo_fines_routes
from app.models.entities import FinanceTransaction
from app.schemas.finance import (
    FinanceTransactionCreate,
    FinanceTransactionReverse,
    FinanceTransactionUpdate,
    FineRefund,
    FiscalYearReopen,
)
from app.services import finance_confirm
from app.services.event_service import swiss_today
from tests.factories import DEFAULT_TEST_FEATURES, make_current_user, make_finance_account, make_tenant

ROUTES = Path(__file__).resolve().parents[1] / "app" / "api" / "routes"


def _stale(user):
    return replace(user, auth_time=datetime.now(UTC) - timedelta(hours=2))


def _step_up(call) -> None:
    with pytest.raises(HTTPException) as exc:
        call()
    assert exc.value.status_code == 403 and exc.value.detail["code"] == "step_up_required"


@pytest.fixture
def booked(db):
    tenant = make_tenant(db, f"Step-up Finanzen {uuid.uuid4().hex[:6]}")
    account = make_finance_account(db, tenant.id)
    user = make_current_user(tenant.id, role="kassier")
    tx = finance_routes.create_transaction(
        account.public_id, FinanceTransactionCreate(amount=Decimal("12.50"), description="Material", transaction_date=swiss_today()),
        db=db, user=user,
    )
    return tenant, account, user, tx


def test_changing_or_deleting_a_booking_needs_a_fresh_confirmation(db, booked):
    _tenant, account, user, tx = booked
    stale = _stale(user)
    _step_up(lambda: finance_routes.update_transaction(tx.id, FinanceTransactionUpdate(amount=Decimal("99")), db=db, user=stale))
    _step_up(lambda: finance_routes.reverse_transaction(tx.id, FinanceTransactionReverse(reason="Fehlbuchung"), db=db, user=stale))
    _step_up(lambda: finance_routes.delete_transaction(tx.id, db=db, user=stale))
    _step_up(lambda: finance_routes.delete_account(account.public_id, db=db, user=stale))
    row = db.scalar(select(FinanceTransaction).where(FinanceTransaction.public_id == tx.id))
    assert row is not None and row.amount == Decimal("12.50")
    # Frisch bestätigt: wie bisher
    finance_routes.update_transaction(tx.id, FinanceTransactionUpdate(amount=Decimal("13")), db=db, user=user)
    finance_routes.delete_transaction(tx.id, db=db, user=user)
    assert db.scalar(select(FinanceTransaction).where(FinanceTransaction.public_id == tx.id)) is None


def test_unknown_ids_answer_with_the_confirmation_first(db, booked):
    """Kein Unterschied zwischen fremder und eigener ID, solange nicht bestätigt ist."""
    _tenant, _account, user, _tx = booked
    stale = _stale(user)
    unknown = uuid.uuid4()
    _step_up(lambda: receipt_routes.delete_receipt(unknown, db=db, user=stale))
    _step_up(lambda: ledger_routes.reopen_fiscal_year(unknown, FiscalYearReopen(reason="Korrektur nötig"), db=db, user=_stale(
        make_current_user(user.current_tenant_id, role="admin"))))
    _step_up(lambda: fines_routes.refund_fine(unknown, FineRefund(reason="Doppelt bezahlt"), db=db, user=_stale(
        make_current_user(user.current_tenant_id, role="admin"))))
    _step_up(lambda: fines_routes.reopen_fine(unknown, db=db, user=_stale(make_current_user(user.current_tenant_id, role="admin"))))
    _step_up(lambda: todo_fines_routes.reopen_todo_fine(unknown, db=db, user=_stale(
        make_current_user(user.current_tenant_id, role="admin", features=DEFAULT_TEST_FEATURES | {"todo_fines"}))))
    _step_up(lambda: todo_fines_routes.refund_todo_fine(unknown, FineRefund(reason="Doppelt bezahlt"), db=db, user=_stale(
        make_current_user(user.current_tenant_id, role="admin", features=DEFAULT_TEST_FEATURES | {"todo_fines"}))))


def test_every_confirmed_finance_action_is_wired_to_a_route():
    used: set[str] = set()
    for path in ROUTES.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "require_confirmation"
                    and node.args[1:] and isinstance(node.args[1], ast.Constant)):
                used.add(node.args[1].value)
    assert used == set(finance_confirm.ACTIONS)
    with pytest.raises(ValueError):
        finance_confirm.require_confirmation(make_current_user(1, role="kassier"), "finance.unknown")


def test_ledger_reversals_need_a_fresh_confirmation(db):
    """Storno einer Journalbuchung, Rückgängig einer Bankzeile und Storno einer Abschreibung stornieren
    Buchungen wie ``reverse_transaction`` und brauchen dieselbe frische Bestätigung (vor dem Laden des Objekts)."""
    from app.api.routes import finance_assets as asset_routes
    from app.api.routes import finance_bank as bank_routes
    from app.api.routes import finance_journal as journal_routes
    from app.schemas.finance_asset import DepreciationReverse
    from app.schemas.journal import JournalReverse

    tenant = make_tenant(db, f"Step-up Journal {uuid.uuid4().hex[:6]}")
    stale = _stale(make_current_user(tenant.id, role="kassier", features=frozenset(DEFAULT_TEST_FEATURES | {"accounting"})))
    unknown = uuid.uuid4()
    _step_up(lambda: journal_routes.reverse_journal(unknown, JournalReverse(reason="Fehlbuchung"), db=db, user=stale))
    _step_up(lambda: bank_routes.undo_line(unknown, db=db, user=stale))
    _step_up(lambda: asset_routes.reverse_depreciation(unknown, 2025, DepreciationReverse(reason="Fehler"), db=db, user=stale))
