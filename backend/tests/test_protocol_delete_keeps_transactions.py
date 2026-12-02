"""Protokoll löschen (meetings.edit) darf keine Buchungen aus der Kasse entfernen.

finance_transaction.protocol_id war in der Datenbank ON DELETE CASCADE (das Modell beschreibt
SET NULL): Wer ein offenes Protokoll löschte, löschte dessen Buchungen mit - die Standardrolle
«writer» darf Protokolle löschen, Buchungen aber nur lesen. Der Kontostand änderte sich ohne
finances.manage und ohne Audit-Eintrag. Fachentscheid 1.10.1: ein Protokoll mit Buchungen lässt
sich nicht löschen (409 ``protocol_has_transactions``); der Fremdschlüssel ist zusätzlich
ON DELETE SET NULL (Migration 0493), falls ein anderer Weg das Protokoll entfernt.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, func, select

from app.api.routes import protocols as protocol_routes
from app.models import AttendanceFine, FinanceTransaction, Protocol
from app.repositories.fines_repository import FinesRepository
from tests.factories import make_current_user, make_finance_account, make_fine, make_protocol, make_template, make_tenant


def _booking(db, account_id: int, protocol_id: int) -> FinanceTransaction:
    booking = FinanceTransaction(
        account_id=account_id, amount=Decimal("120.00"), description="Getränke Hock", transaction_date=date(2026, 1, 1), protocol_id=protocol_id
    )
    db.add(booking)
    db.flush()
    return booking


@pytest.mark.parametrize("role", ["writer", "admin"])
def test_deleting_protocol_with_transactions_is_rejected(db, role):
    tenant = make_tenant(db, f"Löschen mit Buchung {role}")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="durchgeführt")
    account = make_finance_account(db, tenant.id)
    booking = _booking(db, account.id, protocol.id)
    booking_id, protocol_id, account_id = booking.id, protocol.id, account.id
    user = make_current_user(tenant.id, role=role)

    with pytest.raises(HTTPException) as exc_info:
        protocol_routes.delete_protocol(protocol.public_id, db=db, user=user)
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["code"] == "protocol_has_transactions"
    db.expire_all()

    assert db.scalar(select(Protocol.id).where(Protocol.id == protocol_id)) == protocol_id
    kept = db.scalar(select(FinanceTransaction).where(FinanceTransaction.id == booking_id))
    assert kept is not None and kept.protocol_id == protocol_id
    balance = db.scalar(select(func.coalesce(func.sum(FinanceTransaction.amount), 0)).where(FinanceTransaction.account_id == account_id))
    assert balance == Decimal("120.00")


def test_deleting_protocol_without_transactions_still_works(db):
    tenant = make_tenant(db, "Löschen ohne Buchung")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="durchgeführt")
    other = make_protocol(db, tenant.id, template.id, protocol_number="P-2", status="durchgeführt")
    account = make_finance_account(db, tenant.id)
    _booking(db, account.id, other.id)
    protocol_id = protocol.id

    protocol_routes.delete_protocol(protocol.public_id, db=db, user=make_current_user(tenant.id, role="writer"))
    db.expire_all()
    assert db.scalar(select(Protocol.id).where(Protocol.id == protocol_id)) is None


def test_foreign_key_keeps_transactions_when_protocol_row_disappears(db):
    """Zweite Linie (0493): verschwindet das Protokoll auf einem anderen Weg, bleibt die Buchung
    im Konto, nur der Protokollbezug fällt weg."""
    tenant = make_tenant(db, "FK Buchung")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="durchgeführt")
    account = make_finance_account(db, tenant.id)
    booking_id = _booking(db, account.id, protocol.id).id

    db.execute(delete(Protocol).where(Protocol.id == protocol.id))
    db.expire_all()
    kept = db.scalar(select(FinanceTransaction).where(FinanceTransaction.id == booking_id))
    assert kept is not None, "Buchung mit dem Protokoll gelöscht"
    assert kept.protocol_id is None


def test_deleting_the_collecting_protocol_is_rejected_and_keeps_the_fine_transaction(db):
    """Mitgeführte Busse aus einem abgeschlossenen Protokoll, im nächsten kassiert: die Buchung hängt
    am kassierenden Protokoll. Wurde dieses gelöscht, verschwand die Buchung, die Busse blieb
    «kassiert» - ohne Geld im Konto."""
    tenant = make_tenant(db, "Löschen mit mitgeführter Busse")
    template = make_template(db, tenant.id)
    origin = make_protocol(db, tenant.id, template.id, protocol_number="M-1", protocol_date=date(2025, 12, 1), status="abgeschlossen")
    collecting = make_protocol(db, tenant.id, template.id, protocol_number="M-2", status="durchgeführt")
    account = make_finance_account(db, tenant.id)
    fine = make_fine(db, origin.id, account.id, amount=20.0)
    db.flush()
    collected = FinesRepository().collect_fine(db, fine.id, tenant.id, actor_user_id=None, collecting_protocol_id=collecting.id)
    assert collected is not None and collected.status == "collected"
    fine_id, account_id = fine.id, account.id

    with pytest.raises(HTTPException) as exc_info:
        protocol_routes.delete_protocol(collecting.public_id, db=db, user=make_current_user(tenant.id, role="writer"))
    assert exc_info.value.status_code == 409
    assert exc_info.value.detail["code"] == "protocol_has_transactions"
    db.expire_all()

    kept_fine = db.scalar(select(AttendanceFine).where(AttendanceFine.id == fine_id))
    assert kept_fine is not None and kept_fine.status == "collected"
    assert kept_fine.collected_transaction_id is not None
    balance = db.scalar(select(func.coalesce(func.sum(FinanceTransaction.amount), 0)).where(FinanceTransaction.account_id == account_id))
    assert balance == Decimal("20.00")
