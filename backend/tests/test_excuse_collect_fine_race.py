"""Nebenläufigkeit: «Entschuldigen» (Dashboard) während die Busse derselben Person kassiert wird.

set_attendance_excused las die offenen Bussen der Person ohne Zeilensperre und löschte sie danach.
Kassierte der Kassier die Busse im selben Moment, wartete das DELETE zwar auf dessen Commit, löschte
dann aber die inzwischen kassierte Busse: die Buchung blieb ohne Busse im Konto stehen (niemand
sieht mehr, wofür sie war, und «Wieder öffnen» gibt es nicht mehr).

Erwartet: wie delete_fine (Zeilensperre, Status danach neu prüfen) bleibt eine kassierte Busse
stehen; nur offene Bussen verschwinden beim Entschuldigen.

Eigene Verbindungen statt der `db`-Fixture: Zeilensperren wirken nur zwischen echten Transaktionen
(siehe test_fines_collect_race.py).
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import Tenant
from app.models.entities import AttendanceFine, FinanceTransaction
from app.repositories.fines_repository import FinesRepository
from app.services.protocol_service import ProtocolService
from tests.factories import (
    make_finance_account,
    make_fine,
    make_participant,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_tenant,
)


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
def absent_with_fine():
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Entschuldigen parallel")
        person = make_participant(setup, tenant.id, "Anna")
        template = make_template(setup, tenant.id)
        protocol = make_protocol(setup, tenant.id, template.id, protocol_number="E-1")
        make_protocol_element_block(
            setup,
            make_protocol_element(setup, protocol.id).id,
            {"attendance_entries": [{"participant_id": person.id, "participant_name": person.display_name, "status": "absent"}]},
            element_type_code="attendance",
        )
        account = make_finance_account(setup, tenant.id)
        fine = make_fine(setup, protocol.id, account.id, fine_type="absent", participant_name_snapshot=person.display_name)
        fine.participant_id = person.id
        setup.commit()
        data = {"tenant_id": tenant.id, "protocol_id": protocol.id, "participant_id": person.id, "fine_id": fine.id, "account_id": account.id}
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def test_excuse_does_not_delete_a_fine_collected_at_the_same_time(absent_with_fine):
    data = absent_with_fine

    def excuse() -> bool:
        with Session(engine) as db:
            return ProtocolService().set_attendance_excused(db, data["protocol_id"], data["participant_id"], True)

    first = Session(engine)
    original_commit = first.commit
    with ThreadPoolExecutor(1) as pool:
        try:
            # Kassieren hat Buchung und Status geschrieben, der Commit steht noch aus.
            first.commit = first.flush
            collected = FinesRepository().collect_fine(first, data["fine_id"], data["tenant_id"], actor_user_id=None)
            assert collected is not None and collected.status == "collected"
            booking_id = first.get(AttendanceFine, data["fine_id"]).collected_transaction_id
            first.commit = original_commit

            future = pool.submit(excuse)
            assert _wait_until_blocked(), "Entschuldigen wartet nicht auf das laufende Kassieren"
            first.commit()
            assert future.result(timeout=30) is True
        finally:
            first.commit = original_commit
            first.rollback()
            first.close()

    with Session(engine) as check:
        fine = check.get(AttendanceFine, data["fine_id"])
        assert check.get(FinanceTransaction, booking_id) is not None
        assert fine is not None, "kassierte Busse gelöscht, ihre Buchung bleibt ohne Busse im Konto"
        assert fine.status == "collected"
