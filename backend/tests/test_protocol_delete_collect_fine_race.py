"""Nebenläufigkeit: Protokoll löschen, während eine seiner Bussen kassiert wird.

Das Löschen prüft «keine einkassierte Busse» (409 protocol_has_collected_fines), las die Bussen aber
ohne Zeilensperre. Kassierte der Kassier im selben Moment, sah die Prüfung die Busse noch als offen;
das DELETE wartete auf dessen Commit und nahm die inzwischen kassierte Busse per ON DELETE CASCADE
mit. Die Einkassierung war damit spurlos weg (bis Migration 0493 samt Buchung, danach bliebe die
Buchung ohne Busse im Konto) - genau der Fall, den die Prüfung verhindern soll.

Erwartet: die Prüfung wartet auf das Kassieren und lehnt danach mit 409 ab.

Eigene Verbindungen statt der `db`-Fixture: Zeilensperren wirken nur zwischen echten Transaktionen
(siehe test_fines_collect_race.py).
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from sqlalchemy import delete
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from app.api.routes import protocols as protocol_routes
from app.core.db import engine
from app.models import AttendanceFine, FinanceTransaction, Protocol, Tenant
from app.repositories.fines_repository import FinesRepository
from tests.factories import make_current_user, make_finance_account, make_fine, make_protocol, make_template, make_tenant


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
def protocol_with_open_fine():
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Löschen und Kassieren parallel")
        template = make_template(setup, tenant.id)
        protocol = make_protocol(setup, tenant.id, template.id, status="durchgeführt")
        account = make_finance_account(setup, tenant.id)
        fine = make_fine(setup, protocol.id, account.id, fine_type="absent")
        setup.commit()
        data = {
            "tenant_id": tenant.id, "protocol_id": protocol.id, "protocol_public_id": protocol.public_id,
            "fine_id": fine.id, "account_id": account.id,
        }
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def test_delete_protocol_waits_for_collect_and_is_rejected(protocol_with_open_fine):
    data = protocol_with_open_fine
    admin = make_current_user(data["tenant_id"], role="admin")

    def delete_protocol():
        with Session(engine) as db:
            try:
                protocol_routes.delete_protocol(data["protocol_public_id"], db=db, user=admin)
            except HTTPException as exc:
                return exc.status_code, exc.detail
        return 200, None

    first = Session(engine)
    original_commit = first.commit
    with ThreadPoolExecutor(1) as pool:
        try:
            # Kassieren hat Buchung und Status geschrieben, der Commit steht noch aus.
            first.commit = first.flush
            collected = FinesRepository().collect_fine(first, data["fine_id"], data["tenant_id"], actor_user_id=None)
            assert collected is not None and collected.status == "collected"
            first.commit = original_commit

            future = pool.submit(delete_protocol)
            assert _wait_until_blocked(), "Löschen wartet nicht auf das laufende Kassieren"
            first.commit()
            status, detail = future.result(timeout=30)
        finally:
            first.commit = original_commit
            first.rollback()
            first.close()

    with Session(engine) as check:
        fine = check.get(AttendanceFine, data["fine_id"])
        bookings = check.query(FinanceTransaction).filter(FinanceTransaction.account_id == data["account_id"]).count()
        protocol = check.get(Protocol, data["protocol_id"])
    assert bookings == 1
    assert fine is not None and fine.status == "collected", "kassierte Busse mit dem Protokoll gelöscht"
    assert protocol is not None
    assert status == 409 and detail["code"] == "protocol_has_collected_fines"


def test_delete_protocol_waits_for_concurrent_booking_and_is_rejected(protocol_with_open_fine):
    """Eine gleichzeitig im Protokoll erfasste Buchung (noch nicht committet) wird abgewartet;
    danach lehnt das Löschen mit 409 ``protocol_has_transactions`` ab, die Buchung bleibt."""
    from datetime import date
    from decimal import Decimal

    data = protocol_with_open_fine
    admin = make_current_user(data["tenant_id"], role="admin")

    def delete_protocol():
        with Session(engine) as db:
            try:
                protocol_routes.delete_protocol(data["protocol_public_id"], db=db, user=admin)
            except HTTPException as exc:
                return exc.status_code, exc.detail
        return 200, None

    with Session(engine) as cleanup_fine:
        cleanup_fine.execute(delete(AttendanceFine).where(AttendanceFine.id == data["fine_id"]))
        cleanup_fine.commit()

    first = Session(engine)
    with ThreadPoolExecutor(1) as pool:
        try:
            first.add(FinanceTransaction(
                account_id=data["account_id"], amount=Decimal("15.00"), description="Getränke",
                transaction_date=date(2026, 1, 1), protocol_id=data["protocol_id"],
            ))
            first.flush()
            future = pool.submit(delete_protocol)
            assert _wait_until_blocked(), "Löschen wartet nicht auf die laufende Buchung"
            first.commit()
            status, detail = future.result(timeout=30)
        finally:
            first.rollback()
            first.close()

    with Session(engine) as check:
        bookings = check.query(FinanceTransaction).filter(FinanceTransaction.protocol_id == data["protocol_id"]).count()
        protocol = check.get(Protocol, data["protocol_id"])
    assert protocol is not None
    assert bookings == 1
    assert status == 409 and detail["code"] == "protocol_has_transactions"
