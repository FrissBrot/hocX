"""Nebenläufigkeit: Buchungen und Bussen während ein Protokoll abgeschlossen wird.

Der Abschluss (ProtocolService.update_protocol) setzt den Status und hält die Transaktion offen,
bis alle Abschluss-Hooks (Snapshots, Einfrieren) durch sind. Die Finanzpfade lasen den Status in
dieser Zeit ohne Sperre, sahen also noch «durchgeführt» und schrieben am Freeze-Schutz vorbei:

- Buchung anlegen mit Protokollbezug: die Buchung hängt danach an einem abgeschlossenen Protokoll
  und ist für immer gesperrt (409 protocol_finalized beim Ändern und Löschen).
- Buchung des Protokolls ändern/löschen, Busse kassieren/wiedereröffnen/löschen/wiederherstellen:
  der eingefrorene Stand ändert sich nach dem Abschluss.

Erwartet (wie FinesRepository.create_fine, das die Protokollzeile sperrt): der zweite Request
wartet auf den Abschluss und wird dann wie bei einem abgeschlossenen Protokoll abgelehnt.

Eigene Verbindungen statt der `db`-Fixture: Zeilensperren wirken nur zwischen echten Transaktionen
(siehe test_fines_collect_race.py).
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import Tenant
from app.models.entities import AttendanceFine, FinanceTransaction, Protocol
from app.repositories.finance_repository import FinanceConflictError, FinanceRepository
from app.repositories.fines_repository import FineDeleteError, FinesRepository
from app.schemas.finance import FinanceTransactionCreate, FinanceTransactionUpdate
from tests.factories import make_finance_account, make_fine, make_protocol, make_template, make_tenant


def _wait_until_blocked(timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            if probe.scalar(sql_text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
                return True
            probe.commit()
            time.sleep(0.05)
    return False


def _transaction(db: Session, account_id: int, protocol_id: int, amount: str = "10.00") -> FinanceTransaction:
    tx = FinanceTransaction(
        account_id=account_id, amount=Decimal(amount), description="Getränke", transaction_date=date(2026, 1, 1), protocol_id=protocol_id
    )
    db.add(tx)
    db.flush()
    return tx


@pytest.fixture
def closing_protocol():
    """Protokoll kurz vor dem Abschluss: eine Buchung, je eine offene, kassierte und (aus einem
    früheren Protokoll mitgeführte) gelöschte Busse. Es gibt kein anderes offenes Protokoll."""
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Abschluss parallel")
        template = make_template(setup, tenant.id)
        earlier = make_protocol(setup, tenant.id, template.id, protocol_number="A-0", protocol_date=date(2025, 12, 1), status="abgeschlossen")
        protocol = make_protocol(setup, tenant.id, template.id, protocol_number="A-1", status="durchgeführt")
        account = make_finance_account(setup, tenant.id)
        booking = _transaction(setup, account.id, protocol.id)
        pending = make_fine(setup, protocol.id, account.id, participant_name_snapshot="Offen")
        collected = make_fine(setup, protocol.id, account.id, participant_name_snapshot="Kassiert")
        collected_tx = _transaction(setup, account.id, protocol.id, "5.00")
        collected.status = "collected"
        collected.collected_at = datetime.now(timezone.utc)
        collected.collected_transaction_id = collected_tx.id
        removed = make_fine(setup, earlier.id, account.id, participant_name_snapshot="Gelöscht")
        removed.status = "deleted"
        removed.delete_comment = "Irrtum"
        removed.deleted_at = datetime.now(timezone.utc)
        removed.closed_in_protocol_id = protocol.id
        setup.commit()
        data = {
            "tenant_id": tenant.id,
            "protocol_id": protocol.id,
            "protocol_public_id": protocol.public_id,
            "account_id": account.id,
            "booking_id": booking.id,
            "pending_fine_id": pending.id,
            "collected_fine_id": collected.id,
            "collected_tx_id": collected_tx.id,
            "removed_fine_id": removed.id,
        }
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def _run_during_finalize(data, action):
    """Der Abschluss hat den Status geschrieben, aber noch nicht committet; `action` läuft parallel
    auf einer eigenen Verbindung. Liefert (Ergebnis oder Exception, hat gewartet)."""

    def second():
        with Session(engine) as db:
            try:
                return action(db)
            except Exception as exc:  # noqa: BLE001 - das Ergebnis des Tests ist die Exception selbst
                db.rollback()
                return exc

    pool = ThreadPoolExecutor(1)
    first = Session(engine)
    try:
        first.execute(update(Protocol).where(Protocol.id == data["protocol_id"]).values(status="abgeschlossen"))
        future = pool.submit(second)
        blocked = _wait_until_blocked()
        first.commit()
        return future.result(timeout=30), blocked
    finally:
        first.rollback()
        first.close()
        pool.shutdown(wait=True)


def _count(model, *conditions) -> int:
    with Session(engine) as check:
        return check.scalar(select(func.count()).select_from(model).where(*conditions)) or 0


def test_create_transaction_waits_for_finalize_and_is_rejected(closing_protocol):
    data = closing_protocol
    payload = FinanceTransactionCreate(
        amount=Decimal("25.00"), description="Nachzügler", transaction_date=date(2026, 1, 1), protocol_id=data["protocol_public_id"]
    )
    result, blocked = _run_during_finalize(
        data, lambda db: FinanceRepository().create_transaction(db, data["account_id"], data["tenant_id"], payload)
    )
    assert blocked, "Buchung wartet nicht auf den laufenden Abschluss"
    assert isinstance(result, FinanceConflictError) and result.code == "protocol_finalized", result
    assert _count(FinanceTransaction, FinanceTransaction.protocol_id == data["protocol_id"]) == 2


def test_update_transaction_waits_for_finalize_and_is_rejected(closing_protocol):
    data = closing_protocol
    result, blocked = _run_during_finalize(
        data,
        lambda db: FinanceRepository().update_transaction(
            db, data["booking_id"], data["tenant_id"], FinanceTransactionUpdate(amount=Decimal("99.00"))
        ),
    )
    assert blocked, "Änderung wartet nicht auf den laufenden Abschluss"
    assert isinstance(result, FinanceConflictError) and result.code == "protocol_finalized", result
    with Session(engine) as check:
        assert check.get(FinanceTransaction, data["booking_id"]).amount == Decimal("10.00")


def test_delete_transaction_waits_for_finalize_and_is_rejected(closing_protocol):
    data = closing_protocol
    result, blocked = _run_during_finalize(
        data, lambda db: FinanceRepository().delete_transaction(db, data["booking_id"], data["tenant_id"])
    )
    assert blocked, "Löschen wartet nicht auf den laufenden Abschluss"
    assert isinstance(result, FinanceConflictError) and result.code == "protocol_finalized", result
    assert _count(FinanceTransaction, FinanceTransaction.id == data["booking_id"]) == 1


def test_collect_fine_waits_for_finalize_and_is_rejected(closing_protocol):
    data = closing_protocol
    result, blocked = _run_during_finalize(
        data, lambda db: FinesRepository().collect_fine(db, data["pending_fine_id"], data["tenant_id"], actor_user_id=None)
    )
    assert blocked, "Kassieren wartet nicht auf den laufenden Abschluss"
    # Kein anderes offenes Protokoll: nach dem Abschluss kann die Busse hier nicht mehr kassiert werden.
    assert result is None, result
    with Session(engine) as check:
        assert check.get(AttendanceFine, data["pending_fine_id"]).status == "pending"
    assert _count(FinanceTransaction, FinanceTransaction.protocol_id == data["protocol_id"]) == 2


def test_reopen_fine_waits_for_finalize_and_is_rejected(closing_protocol):
    data = closing_protocol
    result, blocked = _run_during_finalize(
        data, lambda db: FinesRepository().reopen_fine(db, data["collected_fine_id"], data["tenant_id"])
    )
    assert blocked, "Wiedereröffnen wartet nicht auf den laufenden Abschluss"
    assert result is None, result
    with Session(engine) as check:
        assert check.get(AttendanceFine, data["collected_fine_id"]).status == "collected"
    assert _count(FinanceTransaction, FinanceTransaction.id == data["collected_tx_id"]) == 1


def test_delete_fine_waits_for_finalize_and_keeps_the_fine(closing_protocol):
    data = closing_protocol
    result, blocked = _run_during_finalize(
        data, lambda db: FinesRepository().delete_fine(db, data["pending_fine_id"], data["tenant_id"])
    )
    assert blocked, "Löschen der Busse wartet nicht auf den laufenden Abschluss"
    # Nach dem Abschluss ist nur noch das Löschen mit Begründung möglich, nie das harte Löschen.
    assert isinstance(result, FineDeleteError) and result.code == "reason_required", result
    assert _count(AttendanceFine, AttendanceFine.id == data["pending_fine_id"]) == 1


def test_restore_fine_waits_for_finalize_and_is_rejected(closing_protocol):
    data = closing_protocol
    result, blocked = _run_during_finalize(
        data, lambda db: FinesRepository().restore_fine(db, data["removed_fine_id"], data["tenant_id"])
    )
    assert blocked, "Wiederherstellen wartet nicht auf den laufenden Abschluss"
    assert result is None, result
    with Session(engine) as check:
        assert check.get(AttendanceFine, data["removed_fine_id"]).status == "deleted"
