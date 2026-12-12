"""Nebenläufigkeit beim Bearbeiten eines Listeneintrags.

update_entry las den Eintrag ohne Sperre, mischte die genannten Spalten in den gelesenen Stand
und schrieb values_json komplett zurück. Ändern zwei Personen gleichzeitig verschiedene Zellen
desselben Eintrags (Inline-Bearbeitung im Protokoll-Editor sendet nur die geänderte Zelle), ging
die Änderung der ersten still verloren. Erwartet: der zweite Request wartet auf den ersten und
arbeitet auf dessen Stand - beide Zellen sind danach gespeichert.
"""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import delete, text
from sqlalchemy.orm import Session

from app.api.routes import lists as lists_routes
from app.core.db import engine
from app.models import ListEntry, Tenant
from app.schemas.list_definition import ListEntryUpdate
from app.services.list_service import ListService
from tests.factories import make_current_user, make_list_definition, make_list_entry, make_tenant


def _wait_until_blocked(timeout: float = 10.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            if probe.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
                return True
            time.sleep(0.05)
    return False


@pytest.fixture
def committed_entry():
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Liste parallel")
        definition = make_list_definition(setup, tenant.id)
        entry = make_list_entry(setup, definition.id, first_value={"text_value": "alt"}, second_value={"text_value": "alt"})
        setup.commit()
        data = {"tenant_id": tenant.id, "definition_id": definition.id, "entry_id": entry.id, "entry_public_id": entry.public_id}
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def _second_patch(data, payload: ListEntryUpdate) -> None:
    user = make_current_user(data["tenant_id"])
    with Session(engine) as db:
        lists_routes.patch_entry(data["entry_public_id"], payload, db=db, user=user)


def test_parallel_cell_edits_of_one_entry_both_survive(committed_entry):
    data = committed_entry
    pool = ThreadPoolExecutor(1)
    first = Session(engine)
    try:
        original_commit = first.commit
        first.commit = first.flush  # erster Request: geschrieben, Commit noch nicht durch
        ListService().update_entry(first, data["entry_id"], ListEntryUpdate(values={"k1": {"text_value": "neu1"}}))
        first.commit = original_commit
        future = pool.submit(_second_patch, data, ListEntryUpdate(values={"k2": {"text_value": "neu2"}}))
        blocked = _wait_until_blocked()
        first.commit()
        future.result(timeout=30)
    finally:
        first.rollback()
        first.close()
        pool.shutdown(wait=True)
    assert blocked, "zweiter PATCH wartet nicht auf den ersten"

    with Session(engine) as check:
        values = check.get(ListEntry, data["entry_id"]).values_json
    assert values["k1"] == {"text_value": "neu1"}, "Änderung des ersten Requests ging verloren"
    assert values["k2"] == {"text_value": "neu2"}
