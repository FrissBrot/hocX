"""Nebenläufigkeit: «Busse von Hand festlegen» während dieselbe Pendenzen-Busse kassiert wird.

sync_todo(recalculate=True) las die offenen eingefrorenen Bussen ohne Zeilensperre, löschte sie und
rechnete neu. Kassierte der Kassier eine davon im selben Moment, wartete das DELETE auf dessen
Commit und löschte dann die inzwischen kassierte Busse. Danach galt die Person als «ohne Busse» und
bekam eine neue offene: die Buchung der ersten blieb ohne Busse im Konto, die Person schuldete
denselben Betrag ein zweites Mal.

Erwartet: die Abfrage sperrt die Zeilen und prüft den Status nach dem Warten neu - eine kassierte
Busse bleibt stehen und verhindert eine zweite (wie überall sonst in sync_todo).

Eigene Verbindungen statt der `db`-Fixture: Zeilensperren wirken nur zwischen echten Transaktionen
(siehe test_fines_collect_race.py).
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import delete, select
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from app.api.routes import todo_fines as route
from app.core.db import engine
from app.models import FinanceTransaction, Tenant, TodoFine, TodoStatus
from app.schemas.protocol import ProtocolTodoUpdate
from app.schemas.todo_fines import FineTariffGroupWrite, TodoFineRuleFilter, TodoFineRuleRateWrite, TodoFineRuleWrite, TodoFineSettings
from app.services import todo_fine_service as fines
from app.services.protocol_todo_service import ProtocolTodoService
from app.services.task_package_service import set_todo_assignees
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    GRANDFATHERED_FEATURES,
    make_current_user,
    make_finance_account,
    make_participant,
    make_protocol_todo,
    make_tenant,
)

FEATURES = DEFAULT_TEST_FEATURES | {"todo_fines"}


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
def frozen_fine():
    """Erledigte, verspätete Pendenz von Anna mit einer offenen eingefrorenen Busse."""
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Neu rechnen parallel", features=GRANDFATHERED_FEATURES + ("finance", "todo_fines"))
        account = make_finance_account(setup, tenant.id, "Bussenkasse")
        anna = make_participant(setup, tenant.id, "Anna")
        manager = make_current_user(tenant.id, role="admin", user_id=anna.id, features=FEATURES)
        tariff = route.create_tariff(FineTariffGroupWrite(name="Standard"), db=setup, user=manager)
        route.create_rule(
            TodoFineRuleWrite(
                name="Pendenzen", applies_from=date(2020, 1, 1), interval_days=1, split_mode="each", account_id=account.public_id,
                filter=TodoFineRuleFilter(tags=[]),
                rates=[TodoFineRuleRateWrite(tariff_group_id=tariff.id, base_amount=Decimal("2"), interval_amount=Decimal("1"))],
            ),
            db=setup, user=manager,
        )
        today = fines.today()
        todo = make_protocol_todo(setup, None, task="Material bringen", tenant_id=tenant.id)
        todo.due_date = today - timedelta(days=5)
        set_todo_assignees(setup, todo, [anna.id])
        setup.flush()
        done = setup.scalar(select(TodoStatus.id).where(TodoStatus.code == "done"))
        ProtocolTodoService().update_todo(setup, todo.id, ProtocolTodoUpdate(todo_status_id=done))
        completed = today - timedelta(days=3)
        todo.completed_at = datetime(completed.year, completed.month, completed.day, 12, tzinfo=timezone.utc)
        fines.sync_todo(setup, todo, recalculate=True)
        setup.commit()
        fine = setup.scalar(select(TodoFine).where(TodoFine.protocol_todo_id == todo.id))
        assert fine is not None and fine.status == "pending"
        data = {
            "tenant_id": tenant.id, "user_id": anna.id, "todo_id": todo.id, "todo_public_id": todo.public_id,
            "fine_id": fine.id, "fine_public_id": fine.public_id, "account_id": account.id,
        }
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def test_recalculate_does_not_replace_a_fine_collected_at_the_same_time(frozen_fine):
    data = frozen_fine
    manager = make_current_user(data["tenant_id"], role="admin", user_id=data["user_id"], features=FEATURES)

    def recalculate() -> None:
        with Session(engine) as db:
            route.put_todo_fine(data["todo_public_id"], TodoFineSettings(fine_mode="auto"), db=db, user=manager)

    first = Session(engine)
    original_commit = first.commit
    with ThreadPoolExecutor(1) as pool:
        try:
            # Kassieren hat Buchung und Status geschrieben, der Commit steht noch aus.
            first.commit = first.flush
            collected = route.collect_todo_fine(data["fine_public_id"], db=first, user=manager)
            assert collected.status == "collected"
            first.commit = original_commit

            future = pool.submit(recalculate)
            assert _wait_until_blocked(), "Neu rechnen wartet nicht auf das laufende Kassieren"
            first.commit()
            future.result(timeout=30)
        finally:
            first.commit = original_commit
            first.rollback()
            first.close()

    with Session(engine) as check:
        stored = check.scalars(select(TodoFine).where(TodoFine.protocol_todo_id == data["todo_id"])).all()
        bookings = check.scalars(select(FinanceTransaction).where(FinanceTransaction.account_id == data["account_id"])).all()
    assert len(bookings) == 1
    assert [(fine.id, fine.status) for fine in stored] == [(data["fine_id"], "collected")], (
        "kassierte Busse durch eine neue offene ersetzt, ihre Buchung bleibt ohne Busse im Konto"
    )
