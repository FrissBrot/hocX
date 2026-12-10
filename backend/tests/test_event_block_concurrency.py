"""Nebenläufigkeit: zwei Termine gleichzeitig im Protokoll anhaken («Block aus Termin»).

``add_event_blocks_to_element`` vergibt die Block-Sortierung als ``max + 10 * n`` ohne Sperre;
``UNIQUE (protocol_element_id, sort_index)``. Haken zwei Personen gleichzeitig je einen Termin am
selben Element an, scheitert die zweite (400 «Block could not be created», Eingabe verloren,
IntegrityError im Fehlerprotokoll). Erwartet: beide Termine haben ihre Blöcke.

Ohne ``db``-Fixture: zwei echte Transaktionen; die erste bleibt bis zum Ende offen (commit = flush).
"""

from __future__ import annotations

import threading
from datetime import date

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import ProtocolElementBlock
from app.services.protocol_service import ProtocolService
from tests.factories import make_element_definition, make_event, make_template, make_template_element, make_tenant
from tests.test_protocol_template_sync import _block, _create, _elements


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
        tenant = make_tenant(session, "Termin anhaken parallel")
        template = make_template(session, tenant.id)
        first_event = make_event(session, tenant.id, title="Hock", event_date=date(2026, 10, 5))
        second_event = make_event(session, tenant.id, title="Schneetag", event_date=date(2027, 1, 23))
        third_event = make_event(session, tenant.id, title="Lager", event_date=date(2027, 2, 23))
        for event in (first_event, second_event, third_event):
            event.tag = "anlass"
        session.flush()
        repeat = {
            "repeat_source": "event",
            "repeat_event_filter": {"tags": ["anlass"], "range": {"mode": "window", "start_days": 0, "end_days": 14}},
        }
        definition = make_element_definition(
            session, tenant.id, "Rückblick",
            blocks=[_block(session, code="text", title="{title}", sort_index=10, default_content="Bericht", configuration_json=repeat)],
        )
        make_template_element(session, template.id, definition.id, sort_index=10, section_name="Rückblick")
        protocol = _create(session, template)
        element = _elements(session, protocol.id)[0]
        session.commit()
        values = (tenant.id, element.id, second_event.id, third_event.id)
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM protocol WHERE tenant_id = :tid"), {"tid": values[0]})
        connection.execute(text("DELETE FROM template WHERE tenant_id = :tid"), {"tid": values[0]})
        connection.execute(text("DELETE FROM element_definition WHERE tenant_id = :tid"), {"tid": values[0]})
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.commit()


def test_two_events_checked_at_once(ids):
    tenant_id, element_id, second_event_id, third_event_id = ids
    svc = ProtocolService()
    errors: list[BaseException] = []
    first = _session()
    try:
        first.commit = first.flush  # type: ignore[method-assign]  # Transaktion bleibt bis zum Ende offen
        svc.add_event_blocks_to_element(first, protocol_element_id=element_id, event_id=second_event_id, tenant_id=tenant_id)

        def run_second() -> None:
            second = _session()
            try:
                svc.add_event_blocks_to_element(second, protocol_element_id=element_id, event_id=third_event_id, tenant_id=tenant_id)
            except BaseException as exc:  # noqa: BLE001 - im Test sichtbar machen
                second.rollback()
                errors.append(exc)
            finally:
                _close(second)

        worker = threading.Thread(target=run_second)
        worker.start()
        worker.join(timeout=2)
        Session.commit(first)
        worker.join(timeout=30)
        assert not worker.is_alive()
    finally:
        _close(first)

    assert not errors, errors
    with Session(engine) as check:
        titles = sorted(
            check.scalars(select(ProtocolElementBlock.title_snapshot).where(ProtocolElementBlock.protocol_element_id == element_id)).all()
        )
    assert titles == ["Hock", "Lager", "Schneetag"]
