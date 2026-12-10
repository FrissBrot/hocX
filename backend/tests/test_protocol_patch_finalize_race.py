"""Nebenläufigkeit: Titel/Datum eines Protokolls ändern, während es gleichzeitig abgeschlossen wird.

``patch_protocol`` sperrte die Protokollzeile nur bei Statuswechsel und Sitzungsnotizen. Eine
Titeländerung prüfte die Frozen-Regel am ungesperrten Stand («geplant») und schrieb danach in das
inzwischen abgeschlossene Protokoll. Erwartet: die Änderung wartet und wird mit 409 abgelehnt.

Ohne ``db``-Fixture: zwei echte Transaktionen, die zweite läuft in einem Thread.
"""
from __future__ import annotations

import threading

import pytest
from fastapi import HTTPException
from sqlalchemy import text, update
from sqlalchemy.orm import Session

from app.api.routes import protocols as routes
from app.core.db import engine
from app.models import Protocol
from app.schemas.protocol import ProtocolUpdate
from tests.factories import make_current_user, make_protocol, make_template, make_tenant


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
        tenant = make_tenant(session, "Protokoll abschliessen parallel")
        template = make_template(session, tenant.id)
        protocol = make_protocol(session, tenant.id, template.id, status="durchgeführt")
        session.commit()
        values = (tenant.id, protocol.id, protocol.public_id)
    finally:
        _close(session)
    yield values
    with engine.connect() as connection:
        connection.execute(text("DELETE FROM tenant WHERE id = :tid"), {"tid": values[0]})
        connection.commit()


def test_title_change_during_finalize_is_rejected(protocol_ids):
    tenant_id, protocol_id, protocol_public_id = protocol_ids
    user = make_current_user(tenant_id, role="admin")
    outcome: dict = {}

    def patch_title() -> None:
        session = _session()
        try:
            routes.patch_protocol(protocol_public_id, ProtocolUpdate(title="Neuer Titel"), db=session, user=user)
            session.commit()
            outcome["status"] = 200
        except HTTPException as exc:
            session.rollback()
            outcome["status"] = exc.status_code
        except Exception as exc:  # noqa: BLE001 - im Test sichtbar machen
            session.rollback()
            outcome["status"] = exc
        finally:
            _close(session)

    first = _session()
    try:
        # Erste Anfrage: Zeile gesperrt und abgeschlossen, noch nicht festgeschrieben
        first.execute(update(Protocol).where(Protocol.id == protocol_id).values(status="abgeschlossen"))
        worker = threading.Thread(target=patch_title)
        worker.start()
        worker.join(timeout=2)
        first.commit()
        worker.join(timeout=30)
        assert not worker.is_alive()
    finally:
        _close(first)

    assert outcome["status"] == 409, outcome
    with Session(engine) as check:
        assert check.get(Protocol, protocol_id).title != "Neuer Titel"
