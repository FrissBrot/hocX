"""Termin löschen, während gleichzeitig ein Protokoll dazu angelegt wird.

delete_event prüft «hat der Termin ein Protokoll?» vor der Zeilensperre. Legt jemand im Fenster
danach (vor der Sperre) ein Protokoll an, scheitert das Löschen am Fremdschlüssel
(fk_protocol_event) mit einem rohen Datenbankfehler (Route: 400 plus Fehlerprotokoll) statt mit
der kuratierten Antwort «Termin gehört zu einem Protokoll» (409). Erwartet: EventHasProtocolError.
"""

from __future__ import annotations

import pytest
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import Event, Protocol, Tenant, Template
from app.services import deletion_service
from app.services.event_service import EventHasProtocolError, EventService
from tests.factories import make_event, make_protocol, make_template, make_tenant


def test_protocol_created_while_event_is_deleted_gives_curated_error(monkeypatch):
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Termin löschen Protokoll parallel")
        event = make_event(setup, tenant.id, title="Hauptversammlung")
        template = make_template(setup, tenant.id)
        setup.commit()
        tenant_id, event_id, template_id = tenant.id, event.id, template.id

    original_erase = deletion_service.erase_uploads_of
    created: list[int] = []

    def erase_then_concurrent_protocol(db, **kwargs):
        erased = original_erase(db, **kwargs)
        if not created:
            with Session(engine) as other:
                protocol = make_protocol(other, tenant_id, template_id, protocol_number="P-RACE-1")
                protocol.event_id = event_id
                other.commit()
                created.append(protocol.id)
        return erased

    monkeypatch.setattr(deletion_service, "erase_uploads_of", erase_then_concurrent_protocol)
    try:
        with Session(engine) as db:
            with pytest.raises(EventHasProtocolError):
                EventService().delete_event(db, event_id)
        with Session(engine) as check:
            assert check.get(Event, event_id) is not None
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(Protocol).where(Protocol.tenant_id == tenant_id))
            cleanup.execute(delete(Event).where(Event.tenant_id == tenant_id))
            cleanup.execute(delete(Template).where(Template.tenant_id == tenant_id))
            cleanup.execute(delete(Tenant).where(Tenant.id == tenant_id))
            cleanup.commit()
