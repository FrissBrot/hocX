"""Block-Konfiguration mit Ids in falscher Form (Bug-Bounty 2026-12-14, finanzen/eingaben).

``configuration_json`` ist ``dict[str, Any]``; ``decode_block_config`` reichte Werte wie
``finance_account_id: "abc"`` oder ``5`` ungeprüft an die UUID-Abfrage. PostgreSQL meldet dann
«invalid input syntax for type uuid» bzw. «uuid = integer» (DataError/ProgrammingError): die Route
antwortete 400 «could not be created» und schrieb einen Eintrag ins Fehlerprotokoll, obwohl nur die
Eingabe falsch war (Zahl statt Liste bei den Teilnehmer-Listen sogar ein TypeError). Jetzt gilt
wie bei einer unbekannten Id: ValueError, die Routen antworten 4xx ohne Systemfehler."""
from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
from app.models import SystemErrorLog
from app.services.block_config_ids import decode_block_config
from tests.factories import (
    make_app_user,
    make_current_user,
    make_element_definition,
    make_participant,
    make_template,
    make_tenant,
)

JUNK = ["abc", "99999999999999999999", 5, 2**70, {}, [], ["x"], True, 1.5, "", " "]
ID_KEYS = ["linked_list_id", "finance_account_id", "fine_list_account_id", "todo_assignee_participant_id"]


@pytest.mark.parametrize("value", JUNK, ids=repr)
@pytest.mark.parametrize("key", ID_KEYS)
def test_decode_rejects_non_uuid_ids(db, key, value):
    tenant = make_tenant(db, "Konfig Id")
    with pytest.raises(ValueError):
        decode_block_config(db, {key: value}, tenant_id=tenant.id)


@pytest.mark.parametrize("value", ["abc", 5, {}, True])
def test_decode_rejects_junk_in_nested_ids(db, value):
    tenant = make_tenant(db, "Konfig Verschachtelt")
    for config in (
        {"auto_source": {"list_id": value}},
        {"rows": [{"template_event_id": value}]},
        {"rows": [{"template_participant_ids": value}]},
        {"rows": [{"row_config": {"linked_list_entry_id": value}}]},
        {"responsibility": {"assignments": [{"list_entry_id": value}]}},
        {"attendance_excluded_participant_ids": value or "abc"},  # leer/falsch = ausgelassen, nie abgefragt
    ):
        with pytest.raises(ValueError):
            decode_block_config(db, config, tenant_id=tenant.id)


def test_decode_still_accepts_own_ids(db):
    tenant = make_tenant(db, "Konfig Eigene")
    person = make_participant(db, tenant.id)
    config = decode_block_config(db, {"todo_assignee_participant_id": str(person.public_id)}, tenant_id=tenant.id)
    assert config["todo_assignee_participant_id"] == person.id
    assert decode_block_config(db, {"finance_account_id": None}, tenant_id=tenant.id) == {"finance_account_id": None}


def test_create_template_element_with_junk_id_is_no_system_error(db):
    tenant = make_tenant(db, "Konfig Route")
    admin = make_app_user(db, f"{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id, role_code="admin")
    actor = make_current_user(tenant.id, role="admin", user_id=admin.id)
    template = make_template(db, tenant.id)
    blocks = [{"id": 1, "title": "Block", "sort_index": 10, "element_type_id": 6, "render_type_id": 5, "configuration_json": {}}]
    definition = make_element_definition(db, tenant.id, "Formular", blocks, element_type_id_=6, render_type_id=5)
    db.commit()
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: actor
    try:
        client = TestClient(app, raise_server_exceptions=False)
        before = db.scalar(select(func.count()).select_from(SystemErrorLog))
        response = client.post(
            f"/api/templates/{template.public_id}/elements",
            json={"element_definition_id": str(definition.public_id), "sort_index": 10, "configuration_json": {"finance_account_id": "abc"}},
        )
        assert response.status_code == 404
        assert db.scalar(select(func.count()).select_from(SystemErrorLog)) == before
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)
