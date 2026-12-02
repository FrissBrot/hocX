"""Nebenläufigkeit: Buchung oder Konto wird gelöscht, während ein zweiter Request damit arbeitet.

Die Routen lasen Buchung bzw. Konto ohne Zeilensperre. Löschte ein gleichzeitiger Request die Zeile
(zwei Kassiere, Doppelklick, zweites Gerät), lief der zweite ins Leere:

- Buchung ändern: UPDATE auf eine verschwundene Zeile (StaleDataError) → 400 «Transaction could not
  be updated» und Eintrag im Fehlerprotokoll statt 404.
- Buchung ein zweites Mal löschen: 200 «Transaction deleted» und ein zweiter Audit-Eintrag, obwohl
  dieser Request nichts gelöscht hat.
- Konto ändern: wie bei der Buchung 400 + Fehlerprotokoll statt 404.
- Buchung im gerade gelöschten Konto anlegen: Fremdschlüssel-Fehler → 400 + Fehlerprotokoll statt 404.

Erwartet: der zweite Request wartet auf den ersten und antwortet danach mit 404 (wie bei einer
unbekannten ID).
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import delete
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from app.api.routes import finance as finance_routes
from app.core.db import engine
from app.models import FinanceAccount, Tenant
from app.models.entities import FinanceTransaction
from app.repositories.finance_repository import FinanceRepository
from app.schemas.finance import FinanceAccountUpdate, FinanceTransactionCreate, FinanceTransactionUpdate
from tests.factories import make_current_user, make_finance_account, make_tenant


def _wait_until_blocked(timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            if probe.scalar(sql_text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
                return True
            probe.commit()
            time.sleep(0.05)
    return False


@pytest.fixture
def committed_account():
    """Konto mit einer Buchung und ein zweites, leeres Konto (nur leere Konten sind löschbar)."""
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Kasse parallel")
        account = make_finance_account(setup, tenant.id, name="Kasse")
        empty = make_finance_account(setup, tenant.id, name="Leer")
        booking = FinanceTransaction(account_id=account.id, amount=Decimal("10.00"), description="Getränke", transaction_date=date(2026, 1, 1))
        setup.add(booking)
        setup.commit()
        data = {
            "tenant_id": tenant.id,
            "booking_id": booking.id,
            "booking_public_id": booking.public_id,
            "empty_account_id": empty.id,
            "empty_account_public_id": empty.public_id,
        }
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def _status_of(call) -> int:
    with Session(engine) as db:
        try:
            call(db)
        except HTTPException as exc:
            return exc.status_code
    return 200


def _run_against_open_first(first_action, second_call) -> int:
    """Der erste Request hat gelöscht, aber noch nicht committet; der zweite läuft parallel auf
    einer eigenen Verbindung. Liefert dessen HTTP-Status."""
    first = Session(engine)
    original_commit = first.commit
    with ThreadPoolExecutor(1) as pool:
        try:
            first.commit = first.flush
            first_action(first)
            first.commit = original_commit
            future = pool.submit(_status_of, second_call)
            assert _wait_until_blocked(), "zweiter Request wartet nicht auf das laufende Löschen"
            first.commit()
            return future.result(timeout=30)
        finally:
            first.commit = original_commit
            first.rollback()
            first.close()


def _delete_booking(data):
    return lambda first: FinanceRepository().delete_transaction(first, data["booking_id"], data["tenant_id"])


def _delete_empty_account(data):
    return lambda first: FinanceRepository().delete_account(first, data["empty_account_id"], data["tenant_id"])


def test_update_transaction_while_it_is_deleted_returns_404(committed_account):
    data = committed_account
    user = make_current_user(data["tenant_id"], role="admin")
    status = _run_against_open_first(
        _delete_booking(data),
        lambda db: finance_routes.update_transaction(
            data["booking_public_id"], FinanceTransactionUpdate(amount=Decimal("99.00")), db=db, user=user
        ),
    )
    assert status == 404


def test_second_delete_of_the_same_transaction_returns_404(committed_account):
    data = committed_account
    user = make_current_user(data["tenant_id"], role="admin")
    status = _run_against_open_first(
        _delete_booking(data), lambda db: finance_routes.delete_transaction(data["booking_public_id"], db=db, user=user)
    )
    assert status == 404
    with Session(engine) as check:
        audited = check.scalar(
            sql_text("SELECT count(*) FROM audit_log WHERE tenant_id = :tenant_id AND action = 'finance_transaction.deleted'"),
            {"tenant_id": data["tenant_id"]},
        )
    assert audited == 0, "zweiter Request protokolliert ein Löschen, das er nicht ausgeführt hat"


def test_update_account_while_it_is_deleted_returns_404(committed_account):
    data = committed_account
    user = make_current_user(data["tenant_id"], role="admin")
    status = _run_against_open_first(
        _delete_empty_account(data),
        lambda db: finance_routes.update_account(data["empty_account_public_id"], FinanceAccountUpdate(name="Neu"), db=db, user=user),
    )
    assert status == 404


def test_create_transaction_while_account_is_deleted_returns_404(committed_account):
    data = committed_account
    user = make_current_user(data["tenant_id"], role="admin")
    payload = FinanceTransactionCreate(amount=Decimal("5.00"), description="Spät", transaction_date=date(2026, 1, 2))
    status = _run_against_open_first(
        _delete_empty_account(data),
        lambda db: finance_routes.create_transaction(data["empty_account_public_id"], payload, db=db, user=user),
    )
    assert status == 404
    with Session(engine) as check:
        assert check.get(FinanceAccount, data["empty_account_id"]) is None
