"""Vorgaben je Terminart (1.19): ``PATCH /tag-config`` mit Erinnerung, ``GET /tag-config/tags`` und die
Herkunft («Terminart») im Assistenten-Werkzeug ``event_get``.
"""
from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import tag_config
from app.claude_access.sources import events as event_source
from app.core.db import get_db
from app.core.swiss_date import swiss_today
from app.core.security import get_current_user
from tests.factories import make_current_user, make_event, make_tenant


def _client(db, actor):
    app = FastAPI()
    app.include_router(tag_config.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: actor
    return TestClient(app)


def test_reminder_override_can_be_set_and_removed_without_touching_other_fields(db):
    tenant = make_tenant(db, "Terminart Erinnerung")
    client = _client(db, make_current_user(tenant.id, role="admin"))

    client.patch("/api/tag-config", json={"Höck": {"color": "#112233", "attendance": True}})
    response = client.patch("/api/tag-config", json={"Höck": {"reminder": {"days": [1, 7], "audience": "unanswered"}}})
    assert response.status_code == 200
    assert response.json()["Höck"] == {
        "color": "#112233", "attendance": True, "reminder": {"days": [7, 1], "audience": "unanswered"},
    }

    # Ausdrückliches null = zurück zur Vorgabe der Organisation; Farbe und Anwesenheit bleiben
    response = client.patch("/api/tag-config", json={"Höck": {"reminder": None}})
    assert response.json()["Höck"] == {"color": "#112233", "attendance": True}

    # Ohne das Feld bleibt eine vorhandene Erinnerung unberührt
    client.patch("/api/tag-config", json={"Höck": {"reminder": {"days": [3], "audience": None}}})
    response = client.patch("/api/tag-config", json={"Höck": {"important": True}})
    assert response.json()["Höck"]["reminder"] == {"days": [3], "audience": None}

    # Leerer Eintrag räumt weiterhin die ganze Terminart auf (Umbenennen)
    assert client.patch("/api/tag-config", json={"Höck": {}}).json()["Höck"] == {}


def test_empty_color_removes_color_only(db):
    tenant = make_tenant(db, "Terminart Farbe")
    client = _client(db, make_current_user(tenant.id, role="admin"))
    client.patch("/api/tag-config", json={"Lager": {"color": "#112233", "important": True}})
    assert client.patch("/api/tag-config", json={"Lager": {"color": ""}}).json()["Lager"] == {"important": True}
    assert client.patch("/api/tag-config", json={"Lager": {"color": "rot"}}).status_code == 422


@pytest.mark.parametrize("days", [[], [0], [31], [1, 2, 3, 4], ["2"], [True], None])
def test_reminder_override_rejects_invalid_days(db, days):
    tenant = make_tenant(db, "Terminart Ungültig")
    client = _client(db, make_current_user(tenant.id, role="admin"))
    assert client.patch("/api/tag-config", json={"Höck": {"reminder": {"days": days}}}).status_code == 422


def test_settings_manage_alone_may_patch_and_list(db):
    tenant = make_tenant(db, "Terminart Recht")
    only_settings = make_current_user(tenant.id, role="reader", permissions=frozenset({"settings.manage", "meetings.read"}))
    client = _client(db, only_settings)
    assert client.patch("/api/tag-config", json={"Höck": {"attendance": True}}).status_code == 200
    assert [row["tag"] for row in client.get("/api/tag-config/tags").json()] == ["Höck"]
    reader = _client(db, make_current_user(tenant.id, role="reader"))
    assert reader.patch("/api/tag-config", json={"Höck": {"attendance": False}}).status_code == 403
    assert reader.get("/api/tag-config/tags").status_code == 403


def test_tags_list_joins_event_tags_and_configured_tags(db):
    tenant = make_tenant(db, "Terminart Liste")
    other = make_tenant(db, "Fremde Organisation")
    today = swiss_today() + timedelta(days=10)
    for tenant_id, tag in ((tenant.id, "Höck"), (tenant.id, "Höck"), (tenant.id, "Lager"), (other.id, "Fremd")):
        make_event(db, tenant_id, title=f"{tag} Termin", event_date=today).tag = tag
    tenant.tag_config_json = {"Konzert": {"color": "#112233"}}
    db.flush()
    rows = _client(db, make_current_user(tenant.id, role="admin")).get("/api/tag-config/tags").json()
    assert {row["tag"]: row["event_count"] for row in rows} == {"Höck": 2, "Konzert": 0, "Lager": 1}


def test_event_get_names_the_event_type_as_source_of_reminder_times(db):
    tenant = make_tenant(db, "Terminart Assistent")
    tenant.event_reminder_config = {"enabled": True, "days": [2], "audience": "invited"}
    tenant.tag_config_json = {"Höck": {"reminder": {"days": [3], "audience": "accepted"}}}
    event = make_event(db, tenant.id, title="Höck Leitungsteam", event_date=swiss_today() + timedelta(days=30))
    event.tag, event.attendance_enabled = "Höck", True
    db.flush()
    info = event_source.reminder_info(db, SimpleNamespace(tenant_id=tenant.id), event)
    assert info["zeitpunkte_aus"] == "eigene Zeitpunkte der Terminart"
    assert info["tage_vorher"] == [3] and info["an_wen"] == "nur Angemeldete"
    event.tag = "Anderes"
    db.flush()
    assert event_source.reminder_info(db, SimpleNamespace(tenant_id=tenant.id), event)["zeitpunkte_aus"] == "Vorgabe der Organisation"
