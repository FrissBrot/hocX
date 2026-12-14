"""Statistik «Pendenzen»: zum Löschen vorgemerkte Pendenzen zählen nicht (wie bei den Kennzahlen)."""
from __future__ import annotations

from datetime import date

from app.api.routes.statistics import get_statistics_overview
from tests.factories import (
    make_current_user, make_protocol, make_protocol_element, make_protocol_element_block,
    make_protocol_todo, make_template, make_tenant,
)


def test_zum_loeschen_vorgemerkte_pendenz_zaehlt_nicht(db):
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="P-1", protocol_date=date(2026, 3, 1), status="durchgeführt")
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, configuration_snapshot_json={})
    make_protocol_todo(db, block.id, task="bleibt")
    gone = make_protocol_todo(db, block.id, task="vorgemerkt", sort_index=1)
    gone.pending_delete = True
    db.flush()

    overview = get_statistics_overview(db=db, user=make_current_user(tenant.id))
    assert overview.todos.total == 1
    assert overview.todos.open == 1
