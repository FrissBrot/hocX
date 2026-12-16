"""Listenzelle «Personen»: dieselbe Person mehrfach in participant_ids wird nur einmal gespeichert.

Ohne Deduplizierung speicherte eine Zelle jede Wiederholung (bis zum Body-Limit von 10 MB rund
250 000 IDs je Zelle), und dieselbe Person erschien mehrfach als Verantwortliche/-r."""
from __future__ import annotations

from app.api.routes import lists as lists_route
from app.schemas.list_definition import ListEntryCreate, ListEntryUpdate
from tests.factories import make_current_user, make_list_definition, make_participant, make_tenant


def test_create_entry_stores_each_participant_once(db):
    tenant = make_tenant(db, "Liste Doppelte Personen")
    person = make_participant(db, tenant.id)
    other = make_participant(db, tenant.id, "Zweite Person")
    definition = make_list_definition(db, tenant.id, first_type="participants")
    user = make_current_user(tenant.id)
    ids = [str(person.public_id), str(other.public_id), str(person.public_id), str(person.public_id)]
    created = lists_route.create_entry(definition.public_id, ListEntryCreate(values={"k1": {"participant_ids": ids}}), db=db, user=user)
    stored = [str(i) for i in created.values["k1"]["participant_ids"]]
    assert stored == [str(person.public_id), str(other.public_id)]


def test_update_entry_stores_each_participant_once(db):
    tenant = make_tenant(db, "Liste Doppelte Personen 2")
    person = make_participant(db, tenant.id)
    definition = make_list_definition(db, tenant.id, first_type="participants")
    user = make_current_user(tenant.id)
    created = lists_route.create_entry(definition.public_id, ListEntryCreate(), db=db, user=user)
    pid = str(person.public_id)
    updated = lists_route.patch_entry(created.id, ListEntryUpdate(values={"k1": {"participant_ids": [pid] * 50}}), db=db, user=user)
    assert [str(i) for i in updated.values["k1"]["participant_ids"]] == [pid]
