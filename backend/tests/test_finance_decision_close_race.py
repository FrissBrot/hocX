"""Finanzbeschluss anlegen/ändern/löschen, während das Protokoll abgeschlossen wird.

Die Routen prüften den Protokollstatus ohne Sperre (``_writable_element``). Der Abschluss hält die
Transaktion bis nach allen Hooks offen (``freeze_for_protocol`` setzt die Beschlüsse auf «decided»).
Ein gleichzeitiger Request sah noch den alten Status und schrieb am Freeze-Schutz vorbei: Betrag/
Titel eines eingefrorenen Beschlusses änderte sich (und damit das Budget), ein eingefrorener
Beschluss verschwand, oder ein neuer Entwurf hing an einem abgeschlossenen Protokoll.

Erwartet (wie Buchungen, test_finance_protocol_freeze_race.py): der Request wartet auf den Abschluss
und wird dann mit 409 abgelehnt; der eingefrorene Stand bleibt unverändert.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session

from app.api.routes import finance_decision as decision_routes
from app.core.db import engine
from app.models import Protocol, Template, Tenant
from app.models.entities import FinanceDecision
from app.schemas.finance_decision import FinanceDecisionCreate, FinanceDecisionUpdate
from tests.factories import make_protocol_element
from tests.test_finance_decision_route import _setup


def _wait_until_blocked(timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            if probe.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
                return True
            time.sleep(0.05)
    return False


@pytest.fixture
def committed():
    with Session(engine) as setup:
        tenant, admin, _book, accounts, protocol, element, _bank = _setup(setup, "BeschlussRace")
        decision = decision_routes.create_decision(
            FinanceDecisionCreate(
                element_id=element.public_id, account_id=accounts["material"].public_id,
                title="Material", amount_rappen=10_000, note=None,
            ),
            db=setup, user=admin,
        )
        second_element = make_protocol_element(setup, protocol.id, sort_index=1)
        setup.commit()
        data = {
            "tenant_id": tenant.id, "admin": admin, "protocol_id": protocol.id, "decision": decision.id,
            "account": accounts["material"].public_id, "second_element": second_element.public_id,
        }
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(FinanceDecision).where(FinanceDecision.tenant_id == data["tenant_id"]))
        cleanup.execute(delete(Protocol).where(Protocol.tenant_id == data["tenant_id"]))
        cleanup.execute(delete(Template).where(Template.tenant_id == data["tenant_id"]))
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def _call(data, action: str):
    with Session(engine) as db:
        try:
            if action == "update":
                decision_routes.update_decision(data["decision"], FinanceDecisionUpdate(amount_rappen=99_000), db=db, user=data["admin"])
            elif action == "remove":
                decision_routes.delete_decision(data["decision"], db=db, user=data["admin"])
            else:
                decision_routes.create_decision(
                    FinanceDecisionCreate(element_id=data["second_element"], account_id=data["account"], title="Spät", amount_rappen=5_000, note=None),
                    db=db, user=data["admin"],
                )
        except HTTPException as exc:
            return exc.status_code
        except Exception as exc:  # noqa: BLE001 - die Ausnahme selbst ist der Befund
            return f"ungefangen: {type(exc).__name__}"
    return 200


@pytest.mark.parametrize("action", ["update", "remove", "create"])
def test_decision_write_while_protocol_is_closed_returns_409(committed, action):
    data = committed
    pool = ThreadPoolExecutor(1)
    closing = Session(engine)
    try:
        # Abschluss läuft: Status gesetzt, Beschlüsse eingefroren, Commit steht aus
        closing.execute(update(Protocol).where(Protocol.id == data["protocol_id"]).values(status="abgeschlossen"))
        closing.execute(update(FinanceDecision).where(FinanceDecision.tenant_id == data["tenant_id"]).values(status="decided", decided_at=func.now()))
        future = pool.submit(_call, data, action)
        blocked = _wait_until_blocked()
        closing.commit()
        status = future.result(timeout=30)
    finally:
        closing.rollback()
        closing.close()
        pool.shutdown(wait=True)

    with Session(engine) as check:
        rows = check.execute(
            select(FinanceDecision.amount_rappen, FinanceDecision.status).where(FinanceDecision.tenant_id == data["tenant_id"])
        ).all()
    assert status == 409, f"{action} während Abschluss: {status}"
    assert rows == [(10_000, "decided")]
    assert blocked, "Anfrage hat nicht auf den Abschluss gewartet"
