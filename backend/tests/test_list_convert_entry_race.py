"""Nebenläufigkeit: Spalte umwandeln gegen gleichzeitiges Bearbeiten eines Eintrags.

_convert_column liest die gespeicherten Werte der Spalte, ohne die Einträge zu sperren, und
schreibt später den umgerechneten (alten) Wert per Patch zurück. Speichert in der Zwischenzeit
jemand dieselbe Zelle, ging seine bestätigte Änderung still verloren. Erwartet: die Änderung
wartet auf die Umwandlung (Einträge gesperrt) und wird danach gegen den neuen Typ geprüft -
sie darf nie «erfolgreich» sein und trotzdem überschrieben werden.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

import pytest
from fastapi import HTTPException
from sqlalchemy import delete
from sqlalchemy.orm import Session

from app.api.routes import lists as lists_routes
from app.core.db import engine
from app.models import ListEntry, Tenant
from app.schemas.list_definition import ListColumnUpdate, ListEntryUpdate
from app.services.field_values import convert
from tests.factories import make_current_user, make_list_definition, make_list_entry, make_tenant


@pytest.fixture
def committed_list():
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Liste umwandeln parallel")
        definition = make_list_definition(setup, tenant.id)
        entry = make_list_entry(setup, definition.id, first_value={"text_value": "a"}, second_value={"text_value": "10"})
        setup.commit()
        data = {"tenant_id": tenant.id, "definition_public_id": definition.public_id, "entry_id": entry.id, "entry_public_id": entry.public_id}
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def test_cell_edit_during_column_conversion_is_not_overwritten(committed_list, monkeypatch):
    data = committed_list
    user = make_current_user(data["tenant_id"])
    pool = ThreadPoolExecutor(1)
    outcome: dict = {}

    def parallel_edit():
        with Session(engine) as db:
            try:
                lists_routes.patch_entry(data["entry_public_id"], ListEntryUpdate(values={"k2": {"text_value": "20"}}), db=db, user=user)
                outcome["ok"] = True
            except HTTPException:
                outcome["ok"] = False

    original_plan = convert.plan
    state = {"future": None}

    def plan_with_parallel_edit(*args, **kwargs):
        # Die Umwandlung hat die Werte gelesen, schreibt aber noch nicht: jetzt speichert jemand die Zelle.
        state["future"] = pool.submit(parallel_edit)
        try:
            state["future"].result(timeout=3)
        except FutureTimeout:
            pass  # wartet auf die Umwandlung: richtig
        return original_plan(*args, **kwargs)

    monkeypatch.setattr(convert, "plan", plan_with_parallel_edit)
    with Session(engine) as db:
        lists_routes.patch_column(
            data["definition_public_id"], "k2", ListColumnUpdate(value_type="number", convert="clear_failing"), db=db, user=user,
        )
    state["future"].result(timeout=30)
    pool.shutdown(wait=True)

    with Session(engine) as check:
        stored = check.get(ListEntry, data["entry_id"]).values_json["k2"]
    if outcome["ok"]:
        assert stored != {"number_value": 10}, "bestätigte Änderung der Zelle wurde von der Umwandlung überschrieben"
