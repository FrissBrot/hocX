"""Nebenläufigkeit: Busse anlegen, während das (leere) Konto gelöscht wird.

Das Löschen zählt Buchungen und Bussen des Kontos und löscht es, wenn keine da sind. Eine
gleichzeitig angelegte Busse scheiterte danach am Fremdschlüssel (400 plus Fehlerprotokoll).
Erwartet: die Busse wartet auf das Löschen und wird danach wie bei einem unbekannten Konto
abgelehnt (Repository: None, Route: 404).
"""
from __future__ import annotations

import threading

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import FinanceAccount
from app.models.entities import AttendanceFine
from app.repositories.finance_repository import FinanceRepository
from app.repositories.fines_repository import FinesRepository
from app.schemas.fines import AttendanceFineCreate
from tests.factories import make_finance_account, make_protocol, make_template, make_tenant


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def ids():
    session = _session()
    try:
        tenant = make_tenant(session, "Busse Konto parallel")
        template = make_template(session, tenant.id)
        protocol = make_protocol(session, tenant.id, template.id)
        account = make_finance_account(session, tenant.id, name="Bussenkasse")
        session.commit()
        values = {"tenant_id": tenant.id, "protocol": protocol.public_id, "account_id": account.id, "account": account.public_id}
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values["tenant_id"]})
        connection.commit()


def test_fine_created_while_its_account_is_deleted_is_rejected(ids):
    outcome: dict = {}

    def create_fine() -> None:
        session = _session()
        try:
            payload = AttendanceFineCreate(
                protocol_id=ids["protocol"], participant_name_snapshot="Anna", fine_type="late", amount=5, account_id=ids["account"],
            )
            outcome["result"] = FinesRepository().create_fine(session, payload, ids["tenant_id"])
        except Exception as exc:  # noqa: BLE001 - im Test sichtbar machen
            session.rollback()
            outcome["result"] = exc
        finally:
            _close(session)

    first = _session()
    original_commit = first.commit
    try:
        first.commit = first.flush
        assert FinanceRepository().delete_account(first, ids["account_id"], ids["tenant_id"]) is True
        first.commit = original_commit
        worker = threading.Thread(target=create_fine)
        worker.start()
        worker.join(timeout=2)
        first.commit()
        worker.join(timeout=30)
        assert not worker.is_alive()
    finally:
        first.commit = original_commit
        _close(first)

    assert outcome["result"] is None, outcome
    with Session(engine) as check:
        assert check.get(FinanceAccount, ids["account_id"]) is None
        assert check.scalar(select(func.count()).select_from(AttendanceFine).where(AttendanceFine.account_id == ids["account_id"])) == 0
