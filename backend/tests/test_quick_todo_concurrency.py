"""Nebenläufigkeit: zwei Schnell-Pendenzen gleichzeitig in einem Protokoll ohne «Sitzungsnotizen».

``create_quick_todo`` sucht das Element «Sitzungsnotizen» und legt es sonst an (Prüfen, dann Einfügen,
ohne Sperre, ohne Unique-Constraint). Legen zwei Personen gleichzeitig die erste Schnell-Pendenz an,
sehen beide «kein Element» und es entstehen zwei Elemente «Sitzungsnotizen» (Protokoll und PDF
zeigen den Abschnitt doppelt, die Pendenzen verteilen sich). Erwartet: genau ein Element.

Ohne ``db``-Fixture: zwei echte Transaktionen, die zweite läuft in einem Thread.
"""

from __future__ import annotations

import threading

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import Protocol, ProtocolElement
from app.services.protocol_service import ProtocolService
from tests.factories import make_protocol, make_template, make_tenant


def _session() -> Session:
    return Session(bind=engine.connect(), autoflush=False, future=True)


def _close(session: Session) -> None:
    connection = session.connection()
    session.close()
    connection.close()


@pytest.fixture
def protocol_ids():
    session = _session()
    try:
        tenant = make_tenant(session, "Schnell-Pendenz parallel")
        template = make_template(session, tenant.id)
        protocol = make_protocol(session, tenant.id, template.id)
        session.commit()
        values = (tenant.id, protocol.id)
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.commit()


def test_first_quick_todo_created_twice_at_once(protocol_ids):
    _tenant_id, protocol_id = protocol_ids
    svc = ProtocolService()
    errors: list[BaseException] = []
    first = _session()
    try:
        # Erste Anfrage: Protokollzeile sperren und Element anlegen (wie create_quick_todo), noch nicht festgeschrieben
        first.execute(select(Protocol.id).where(Protocol.id == protocol_id).with_for_update())
        svc._get_or_create_session_element(first, protocol_id=protocol_id)

        def run_second() -> None:
            second = _session()
            try:
                svc.create_quick_todo(second, protocol_id=protocol_id, task="Zweite", tag="Küche", created_by=None)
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
        count = check.scalar(
            select(func.count(ProtocolElement.id)).where(
                ProtocolElement.protocol_id == protocol_id, ProtocolElement.origin == "session"
            )
        )
    assert count == 1
