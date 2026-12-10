"""Nebenläufigkeit: zwei Pendenzen gleichzeitig im selben Protokollblock anlegen.

``create_todo`` vergibt ``sort_index`` als ``max + 1`` und fügt dann ein; es gibt keine Sperre, aber
``UNIQUE (protocol_element_block_id, sort_index)``. Legen zwei Personen im Editor gleichzeitig eine
Pendenz im selben Block an (Zusammenarbeit), lesen beide denselben Maximalwert, die zweite scheitert:
400 «Todo could not be created», die Pendenz ist weg, im Fehlerprotokoll steht ein IntegrityError.
Erwartet: beide gelingen.

Ohne ``db``-Fixture: zwei echte Transaktionen, die zweite läuft in einem Thread.
"""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import ProtocolElementBlock, ProtocolTodo
from app.schemas.protocol import ProtocolTodoCreate
from app.services.protocol_todo_service import ProtocolTodoService
from tests.factories import (
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_tenant,
)


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def block_ids():
    session = _session()
    try:
        tenant = make_tenant(session, "Pendenz parallel")
        template = make_template(session, tenant.id)
        protocol = make_protocol(session, tenant.id, template.id)
        element = make_protocol_element(session, protocol.id)
        block = make_protocol_element_block(session, element.id, {}, element_type_code="todo")
        session.commit()
        values = (tenant.id, block.id)
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.commit()


def test_two_todos_in_same_block_at_once(block_ids):
    _tenant_id, block_id = block_ids
    svc = ProtocolTodoService()
    errors: list[BaseException] = []
    first = _session()
    try:
        # Erste Anfrage hat ihre Pendenz angelegt (wie create_todo), aber noch nicht festgeschrieben
        first.execute(select(ProtocolElementBlock.id).where(ProtocolElementBlock.id == block_id).with_for_update())
        first.add(
            ProtocolTodo(
                protocol_element_block_id=block_id,
                sort_index=svc.repository.next_sort_index(first, block_id),
                task="Erste",
                todo_status_id=1,
            )
        )
        first.flush()

        def run_second() -> None:
            second = _session()
            try:
                svc.create_todo(second, block_id, ProtocolTodoCreate(task="Zweite", todo_status_id=1))
            except BaseException as exc:  # noqa: BLE001 - im Test sichtbar machen
                second.rollback()
                errors.append(exc)
            finally:
                _close(second)

        worker = threading.Thread(target=run_second)
        worker.start()
        worker.join(timeout=2)
        first.commit()
        worker.join(timeout=30)
        assert not worker.is_alive()
    finally:
        _close(first)

    assert not errors, errors
    with Session(engine) as check:
        tasks = sorted(
            check.scalars(select(ProtocolTodo.task).where(ProtocolTodo.protocol_element_block_id == block_id)).all()
        )
    assert tasks == ["Erste", "Zweite"]
