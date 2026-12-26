"""Nebenläufigkeit: Listen-Import (Aktualisieren über Schlüsselspalte) gegen Zellenänderung.

run_import sperrte erst die Liste und aktualisierte danach bestehende Einträge; das Speichern
einer Zelle sperrt erst den Eintrag und zählt dann die content_version der Liste hoch. Läuft
beides gleichzeitig, blockieren sich die Anfragen gegenseitig (Deadlock, eine bricht ab); ohne
Deadlock würde der Import den gleichzeitig gespeicherten Wert mit dem alten Stand überschreiben.
Erwartet: erst die Einträge sperren, dann die Liste - der Import wartet, nichts geht verloren.
"""

from __future__ import annotations

import asyncio
import io
import json
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout

import pytest
from fastapi import UploadFile
from sqlalchemy import delete
from sqlalchemy.orm import Session
from starlette.datastructures import Headers

from app.api.routes import lists as lists_routes
from app.core.db import engine
from app.models import ListEntry, Tenant
from app.schemas.list_definition import ListEntryUpdate
from app.services.list_import_service import ListImportService
from tests.factories import make_current_user, make_list_definition, make_list_entry, make_tenant


@pytest.fixture
def committed_list():
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Import parallel")
        definition = make_list_definition(setup, tenant.id)
        entry = make_list_entry(setup, definition.id, first_value={"text_value": "Zelte"}, second_value={"text_value": "alt"})
        setup.commit()
        data = {"tenant_id": tenant.id, "definition_public_id": definition.public_id, "entry_id": entry.id, "entry_public_id": entry.public_id}
    yield data
    with Session(engine) as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == data["tenant_id"]))
        cleanup.commit()


def test_import_update_does_not_deadlock_with_or_overwrite_cell_edit(committed_list, monkeypatch):
    data = committed_list
    user = make_current_user(data["tenant_id"], role="admin")
    pool = ThreadPoolExecutor(1)
    state: dict = {}

    def parallel_edit():
        with Session(engine) as db:
            lists_routes.patch_entry(data["entry_public_id"], ListEntryUpdate(values={"k2": {"text_value": "neu"}}), db=db, user=user)

    original = ListImportService._analyze

    def analyze_with_parallel_edit(self, *args, **kwargs):
        # Der Import hält die Sperren, hat aber noch nichts geschrieben: jetzt speichert jemand eine Zelle.
        state["future"] = pool.submit(parallel_edit)
        try:
            state["future"].result(timeout=3)
        except FutureTimeout:
            pass  # wartet auf den Import: richtig
        return original(self, *args, **kwargs)

    monkeypatch.setattr(ListImportService, "_analyze", analyze_with_parallel_edit)
    upload = UploadFile(file=io.BytesIO("Name\nzelte\n".encode()), filename="liste.csv", headers=Headers({"content-type": "text/csv"}))
    with Session(engine) as db:
        result = asyncio.run(lists_routes._import_list_impl(
            list_definition_id=data["definition_public_id"], file=upload, column_map="",
            options=json.dumps({"key_column": "k1"}), db=db, user=user,
        ))
    state["future"].result(timeout=30)
    pool.shutdown(wait=True)

    assert result.updated == 1
    with Session(engine) as check:
        values = check.get(ListEntry, data["entry_id"]).values_json
    assert values["k1"] == {"text_value": "zelte"}
    assert values["k2"] == {"text_value": "neu"}, "gleichzeitig gespeicherte Zelle wurde vom Import überschrieben"
