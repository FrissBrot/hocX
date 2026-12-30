"""Regressionstest Mandantentrennung (Richtung 2): Ein Konto ruft Routen
auf eigenen Protokollen, Blöcken und Pendenzen auf, setzt im Body aber IDs eines fremden Mandanten
(Person, Termin, Liste, Kreis, Vorlage, Protokoll, Element, Block). Erwartet: abgelehnt (4xx) und die
Antwort nennt nichts Fremdes; ein Block, dessen Konfiguration auf eine fremde Liste zeigt, liefert
beim Auffrischen/Lesen nichts aus ihr."""
from __future__ import annotations

import json
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.api.routes import protocol_elements
from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
from app.models import Circle
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    list_column_key,
    make_current_user,
    make_event,
    make_list_definition,
    make_list_entry,
    make_participant,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)


@pytest.fixture()
def world(db):
    a = make_tenant(db, "Angreifer")
    f = make_tenant(db, "Fremd")
    tpl_a = make_template(db, a.id)
    pa = make_protocol(db, a.id, tpl_a.id, status="geplant")
    ea1 = make_protocol_element(db, pa.id, 0)
    ea2 = make_protocol_element(db, pa.id, 1)
    ba = make_protocol_element_block(db, ea1.id, configuration_snapshot_json={}, element_type_code="text")
    ba2 = make_protocol_element_block(db, ea1.id, configuration_snapshot_json={}, element_type_code="text", sort_index=1)
    ta = make_protocol_todo(db, ba.id, "eigene Pendenz")
    tpl_f = make_template(db, f.id, "Fremdvorlage")
    pf = make_protocol(db, f.id, tpl_f.id, protocol_number="F-1", status="geplant")
    ef = make_protocol_element(db, pf.id)
    bf = make_protocol_element_block(db, ef.id, configuration_snapshot_json={}, element_type_code="text")
    tf = make_protocol_todo(db, bf.id, "fremde Pendenz")
    person_f = make_participant(db, f.id, "Fremde Person")
    event_f = make_event(db, f.id, "Fremder Termin", date(2027, 1, 5))
    list_f = make_list_definition(db, f.id, "Fremde Liste")
    circle_f = Circle(tenant_id=f.id, name="Fremdkreis")
    db.add(circle_f); db.flush()
    db.commit()
    user = make_current_user(a.id, role="admin", features=frozenset(DEFAULT_TEST_FEATURES | {"todo_fines"}))
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield TestClient(app, raise_server_exceptions=False), dict(
            PA=pa.public_id, EA1=ea1.public_id, EA2=ea2.public_id, BA=ba.public_id, BA2=ba2.public_id, TA=ta.public_id,
            TPLA=tpl_a.public_id, TPLF=tpl_f.public_id, PF=pf.public_id, EF=ef.public_id, BF=bf.public_id, TF=tf.public_id,
            PERSON=person_f.public_id, EVENT=event_f.public_id, LIST=list_f.public_id, CIRCLE=circle_f.public_id,
            EVENT_INT=event_f.id, LIST_INT=list_f.id, PERSON_INT=person_f.id,
        )
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


def fill(v, ids):
    if isinstance(v, str):
        for k in sorted(ids, key=len, reverse=True):
            if v == "{" + k + "}":
                return ids[k] if isinstance(ids[k], int) else str(ids[k])
            v = v.replace("{" + k + "}", str(ids[k]))
        return v
    if isinstance(v, list): return [fill(i, ids) for i in v]
    if isinstance(v, dict): return {k: fill(i, ids) for k, i in v.items()}
    return v

def fill(v, ids):
    if isinstance(v, str):
        for k in sorted(ids, key=len, reverse=True):
            if v == "{" + k + "}":
                return ids[k] if isinstance(ids[k], int) else str(ids[k])
            v = v.replace("{" + k + "}", str(ids[k]))
        return v
    if isinstance(v, list): return [fill(i, ids) for i in v]
    if isinstance(v, dict): return {k: fill(i, ids) for k, i in v.items()}
    return v

CALLS = [
 ("PATCH", "/api/protocols/{PA}", {"event_id": "{EVENT}"}),
 ("POST", "/api/protocols/from-template", {"template_id": "{TPLF}", "protocol_date": "2027-02-01"}),
 ("POST", "/api/protocols/from-template", {"template_id": "{TPLA}", "protocol_date": "2027-02-02", "event_id": "{EVENT}"}),
 ("PUT", "/api/protocols/{PA}/reading-circle", {"circle_id": "{CIRCLE}"}),
 ("PUT", "/api/protocols/{PA}/scroll-position", {"element_id": "{EF}"}),
 ("POST", "/api/protocols/{PA}/attendance/{PERSON}/excuse", {"excused": True}),
 ("PUT", "/api/protocols/{PA}/element-order", {"element_ids": ["{EA1}", "{EA2}", "{EF}"], "expected_element_ids": ["{EA1}", "{EA2}"]}),
 ("PUT", "/api/protocols/{PA}/element-order", {"element_ids": ["{EA2}", "{EF}"], "expected_element_ids": ["{EA1}", "{EA2}"]}),
 ("POST", "/api/protocols/{PA}/elements", {"title": "neu", "after_element_id": "{EF}"}),
 ("POST", "/api/protocol-elements/{EA1}/blocks", {"element_type": "text", "after_block_id": "{BF}"}),
 ("POST", "/api/protocol-elements/{EA1}/blocks/from-event", {"event_id": "{EVENT}"}),
 ("POST", "/api/protocol-elements/{EA1}/blocks", {"element_type": "list", "list_id": "{LIST}"}),
 ("POST", "/api/protocol-elements/{EA1}/blocks", {"element_type": "event_link", "event_id": "{EVENT}"}),
 ("POST", "/api/protocol-elements/{EA1}/blocks", {"element_type": "people", "people": {"source": "circle", "circle_id": "{CIRCLE}"}}),
 ("POST", "/api/protocol-elements/{EA1}/blocks", {"element_type": "people", "people": {"source": "profile_list", "list_id": "{LIST}"}}),
 ("PUT", "/api/protocol-elements/{EA1}/block-order", {"block_ids": ["{BA}", "{BA2}", "{BF}"], "expected_block_ids": ["{BA}", "{BA2}"]}),
 ("PUT", "/api/protocol-elements/{EA1}/block-order", {"block_ids": ["{BF}", "{BA2}"], "expected_block_ids": ["{BA}", "{BA2}"]}),
 ("PATCH", "/api/protocol-todos/{TA}", {"assigned_participant_id": "{PERSON}"}),
 ("PATCH", "/api/protocol-todos/{TA}", {"assigned_participant_ids": ["{PERSON}"]}),
 ("PATCH", "/api/protocol-todos/{TA}", {"due_event_id": "{EVENT}"}),
 ("PATCH", "/api/protocol-todos/{TA}", {"closed_in_protocol_id": "{PF}"}),
 ("POST", "/api/protocol-todos/{TA}/collective/members", {"participant_ids": ["{PERSON}"]}),
 ("POST", "/api/protocol-element-blocks/{BA}/attendance/{PERSON}", {"status": "present"}),
 ("PATCH", "/api/protocol-element-blocks/{BA}/settings", {"todo_default_participant_id": "{PERSON}"}),
 ("PATCH", "/api/protocol-element-blocks/{BA}/settings", {"event_id": "{EVENT}"}),
 ("PATCH", "/api/protocol-element-blocks/{BA}/settings", {"list_id": "{LIST}"}),
 ("PATCH", "/api/protocol-element-blocks/{BA}/settings", {"people": {"source": "circle", "circle_id": "{CIRCLE}"}}),
 ("PATCH", "/api/protocol-element-blocks/{BA}", {"configuration_snapshot_json": {"repeat_source_type": "event", "repeat_source_id": "{EVENT_INT}"}}),
]


@pytest.mark.parametrize("index", range(len(CALLS)))
def test_foreign_body_ids_are_rejected(db, world, index):
    client, ids = world
    method, path, body = CALLS[index]
    response = client.request(method, fill(path, ids), json=fill(body, ids))
    assert 400 <= response.status_code < 500, (method, path, response.status_code, response.text[:200])
    for secret in ("Fremde Person", "Fremder Termin", "Fremde Liste", "Fremdkreis", "Fremdvorlage", "fremde Pendenz"):
        assert secret not in response.text, (method, path, secret)


def test_block_pointing_at_foreign_list_shows_nothing_of_it(db):
    a, b = make_tenant(db, "A"), make_tenant(db, "B")
    foreign = make_list_definition(db, b.id, "GEHEIMLISTE-B")
    entry = make_list_entry(db, foreign.id, first_value={"text_value": "GEHEIMWERT-B"})
    protocol = make_protocol(db, a.id, make_template(db, a.id).id)
    element = make_protocol_element(db, protocol.id)
    block = make_protocol_element_block(db, element.id, configuration_snapshot_json={
        "linked_list_id": foreign.id,
        "rows": [{"id": "r1", "value_type": "list_entry", "linked_list_id": foreign.id, "linked_list_entry_id": entry.id,
                  "list_fixed_column": list_column_key(foreign, 0), "label": ""}],
    })
    db.commit()
    user = make_current_user(a.id, role="admin")
    seen = []
    for name in ("refresh_block_list_snapshot", "sync_block_list_snapshot"):
        try:
            seen.append(getattr(protocol_elements, name)(block.public_id, db=db, user=user).model_dump_json())
        except Exception as exc:  # noqa: BLE001 - Ablehnung ist erlaubt, ein Treffer nicht
            seen.append(repr(exc))
    seen.append(json.dumps(
        [e.model_dump(mode="json") for e in protocol_elements.list_protocol_elements(protocol.public_id, db=db, user=user)], default=str,
    ))
    db.refresh(block)
    seen.append(json.dumps(block.configuration_snapshot_json, default=str))
    blob = "\n".join(seen)
    assert "GEHEIMLISTE-B" not in blob and "GEHEIMWERT-B" not in blob
