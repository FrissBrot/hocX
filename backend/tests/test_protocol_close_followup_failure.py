"""Abschluss mit gescheitertem Folgeprotokoll (Nachtlauf 2026-12-13, protokolle/fehlerbehandlung).

`_maybe_auto_create_next_protocol` ist ein Nachlauf nach dem bereits festgeschriebenen Abschluss
(Docstring von `_run_status_transition_hooks`: sein Scheitern darf den Abschluss nicht rückgängig
machen). Der Aufruf war aber nicht abgesichert: liess sich keine Nummer ableiten (Vorlage ohne
Nummernmuster, fest vergebenes Muster), brach das PATCH mit 400 ab - der Status stand schon auf
«abgeschlossen», aber Audit-Eintrag, PDF-Auftrag und Live-Meldung fehlten."""
from __future__ import annotations

from datetime import date

from sqlalchemy import text

from app.api.routes import protocols as protocols_route
from app.schemas.protocol import ProtocolUpdate
from tests.factories import make_current_user, make_event, make_protocol, make_template, make_tenant


def test_failed_followup_does_not_break_the_close(db, monkeypatch):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    template.auto_create_next_protocol = True
    template.next_event_id = make_event(db, tenant.id, event_date=date(2026, 9, 1)).id
    template.protocol_number_pattern = None  # keine Nummer ableitbar -> Folgeprotokoll scheitert
    db.flush()
    protocol = make_protocol(db, tenant.id, template.id, status="durchgeführt", protocol_date=date(2026, 6, 1))
    user = make_current_user(tenant.id)
    enqueued: list[int] = []
    monkeypatch.setattr(protocols_route.document_render_jobs, "enqueue_protocol_pdf", lambda db, protocol: enqueued.append(protocol.id))

    # Die Test-Session liegt in einer äusseren Transaktion: ein echtes Rollback nähme auch die Testdaten mit
    monkeypatch.setattr(db, "rollback", lambda: None)

    result = protocols_route.patch_protocol(protocol.public_id, ProtocolUpdate(status="abgeschlossen"), db=db, user=user)

    assert result.status == "abgeschlossen"
    assert enqueued == [protocol.id]
    audited = db.execute(
        text("SELECT 1 FROM audit_log WHERE entity_type = 'protocol' AND action = 'protocol.status_changed' AND entity_id = :id"),
        {"id": protocol.id},
    ).first()
    assert audited is not None
