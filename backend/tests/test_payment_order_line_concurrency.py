"""Nebenläufigkeit: zwei Zeilen gleichzeitig zu einem Zahlungsauftrag hinzufügen.

``add_line`` zählte die Zeilen und las die höchste Position ohne Sperre auf den Auftrag. Zwei
gleichzeitige Requests (Doppelklick, zweites Gerät, Import-Skript) vergaben dieselbe Position; der
zweite INSERT scheiterte an ``uq_payment_order_line_position`` → HTTP 500 «Speichern fehlgeschlagen»
und ein Eintrag im Fehlerprotokoll. Das 500-Zeilen-Limit liess sich auf dieselbe Weise überlaufen.

Erwartet: der zweite Request wartet auf den ersten, danach haben beide Zeilen eine eigene Position.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

import pytest
from sqlalchemy import delete, select
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Session

from app.api.routes import finance_payment_orders as routes
from app.core.db import engine
from app.models import Tenant
from app.models.entities import PaymentOrder, PaymentOrderLine
from app.schemas.payment_order import PaymentOrderCreate, PaymentOrderLineWrite
from app.services import finance_book_service, payment_order_service as svc
from tests.factories import make_current_user, make_tenant

_IBAN = "CH9300762011623852957"


def _wait_until_blocked(timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            if probe.scalar(sql_text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
                return True
            probe.commit()
            time.sleep(0.05)
    return False


def _line(name: str) -> PaymentOrderLineWrite:
    return PaymentOrderLineWrite(
        creditor_name=name, creditor_street="Weg", creditor_building="2", creditor_postal_code="3000",
        creditor_town="Bern", creditor_country="CH", creditor_iban=_IBAN, amount_rappen=1000,
        reference_type="NON", reference=None, message="Miete",
    )


@pytest.fixture
def committed_order():
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Zahlungsauftrag parallel")
        book = finance_book_service.ensure_default(setup, tenant.id)
        order = svc.create_order(
            setup, tenant.id, book.id,
            PaymentOrderCreate(title="Dezember", debtor_name="Musterverein", debtor_iban=_IBAN,
                               execution_date=date(2026, 12, 31), lines=[]),
            actor_user_id=None,
        )
        setup.commit()
        data = {"tenant_id": tenant.id, "order_public_id": order.public_id, "order_id": order.id}
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def _add(db: Session, data: dict, name: str) -> None:
    routes.add_payment_order_line(
        data["order_public_id"], _line(name), db=db, user=make_current_user(data["tenant_id"], role="admin")
    )


def test_parallel_add_line_gets_distinct_positions(committed_order):
    first = Session(engine)
    original_commit = first.commit

    def second():
        with Session(engine) as db:
            _add(db, committed_order, "Zweite")

    with ThreadPoolExecutor(1) as pool:
        try:
            first.commit = first.flush
            _add(first, committed_order, "Erste")
            first.commit = original_commit
            future = pool.submit(second)
            blocked = _wait_until_blocked()
            first.commit()
            future.result(timeout=30)
        finally:
            first.commit = original_commit
            first.rollback()
            first.close()

    with Session(engine) as check:
        positions = list(check.scalars(
            select(PaymentOrderLine.position).where(PaymentOrderLine.order_id == committed_order["order_id"])
            .order_by(PaymentOrderLine.position)
        ))
    assert positions == [1, 2]
    assert blocked, "Zeile hinzufügen wartet nicht auf die laufende Änderung desselben Auftrags"
