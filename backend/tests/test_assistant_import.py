"""Importe über den Assistenten (1.19 I4): Schalter der Organisation (Standard aus), Rechte (E4: Assistent
benutzen + Termine bearbeiten + Schalter), lokaler Vorschlag aus Text, Tabelle und Bild ohne Anbieter und
ohne Kontingent, 10 Dateien je Stunde, Übernehmen nur über den normalen Import der Person."""
from __future__ import annotations

import asyncio
import io
from datetime import UTC, date, datetime

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import select, text
from starlette.datastructures import Headers

from app.api.routes import assistant as routes
from app.api.routes import events as event_routes
from app.assistant import credits, provider, settings_service
from app.assistant.provider import FakeProvider
from app.core.config import settings
from app.core.features_generated import F
from app.core.security import build_current_user
from app.models import Event, ImportBatch
from app.services.event_import_review import EventImportOptions
from tests.factories import grant_tenant_feature, make_app_user, make_tenant


@pytest.fixture(autouse=True)
def fake_provider(monkeypatch):
    fake = FakeProvider()
    provider.set_provider_override(fake)
    monkeypatch.setattr(settings, "assistant_global_requests_per_minute", 100_000)
    monkeypatch.setattr("app.services.event_service.swiss_today", lambda: date(2026, 12, 24))
    yield fake
    provider.set_provider_override(None)


def _ready(db, *, role: str = "writer", import_on: bool = True):
    tenant = make_tenant(db, f"Import {role}")
    grant_tenant_feature(db, tenant.id, F.ASSISTANT.value)
    person = make_app_user(db, f"imp-{role}-{tenant.id}@example.com", tenant_id=tenant.id, role_code=role)
    settings_service.update_platform(db, admin_id=None, availability="all", paused=False, user_per_minute=60,
                                     max_question_chars=2000, models=settings_service.DEFAULT_MODELS)
    settings_service.set_tenant_enabled(db, tenant.id, True, actor_user_id=person.id)
    if import_on:
        settings_service.set_tenant_import(db, tenant.id, True, actor_user_id=person.id)
    db.flush()
    user = build_current_user(db, person)
    user.auth_time = datetime.now(UTC)
    return tenant, user


def _text(db, user, value: str):
    return routes.assistant_import_text(payload=routes.AssistantImportTextRequest(text=value), db=db, user=user)


def _file(db, user, data: bytes, filename: str):
    upload = UploadFile(file=io.BytesIO(data), filename=filename, headers=Headers({"content-type": "application/octet-stream"}))
    return asyncio.run(routes._assistant_import_file_impl(file=upload, answers="", db=db, user=user))


def test_switch_is_off_by_default_and_status_reflects_it(db):
    tenant, user = _ready(db, import_on=False)
    status = routes.get_assistant_status(db=db, user=user)
    assert status["import_available"] is False and status["import_targets"] == []
    assert settings_service.import_reason(db, user) == "import_disabled"
    with pytest.raises(HTTPException) as caught:
        _text(db, user, "Jahresprogramm 2027\n14.3. Waldtag")
    assert caught.value.status_code == 403 and caught.value.detail["params"]["reason"] == "import_disabled"


def test_admin_switches_import_on_and_off_with_audit(db):
    tenant, writer = _ready(db, import_on=False)
    admin_person = make_app_user(db, f"admin-{tenant.id}@example.com", tenant_id=tenant.id, role_code="admin")
    admin = build_current_user(db, admin_person)
    admin.auth_time = datetime.now(UTC)
    assert routes.put_assistant_tenant_import(payload=routes.TenantImportUpdate(enabled=True), db=db, user=admin)["import"]["enabled"] is True
    status = routes.get_assistant_status(db=db, user=writer)
    # Schreiberin darf Termine bearbeiten und Personen verwalten: alle drei Ziele (1.20 I7/I8)
    assert status["import_available"] is True and status["import_targets"] == ["events", "lists", "members"]
    routes.put_assistant_tenant_import(payload=routes.TenantImportUpdate(enabled=False), db=db, user=admin)
    actions = db.execute(text("SELECT details_json FROM audit_log WHERE action = 'assistant.tenant_import_updated' AND tenant_id = :t ORDER BY id"),
                         {"t": tenant.id}).scalars().all()
    assert actions == [{"enabled": True, "previous": False, "ai_enabled": False, "ai_previous": False},
                       {"enabled": False, "previous": True, "ai_enabled": False, "ai_previous": False}]
    with pytest.raises(HTTPException) as caught:
        routes.put_assistant_tenant_import(payload=routes.TenantImportUpdate(enabled=True), db=db, user=writer)
    assert caught.value.status_code == 403


def test_needs_meetings_edit_and_assistant_use(db):
    _tenant, reader = _ready(db, role="reader")
    assert routes.get_assistant_status(db=db, user=reader)["import_available"] is False
    with pytest.raises(HTTPException) as caught:
        _text(db, reader, "14.3.2027 Waldtag")
    assert caught.value.status_code == 403


def test_text_proposal_is_local_free_and_imports_via_normal_route(db, fake_provider):
    tenant, user = _ready(db)
    before = credits.tenant_usage(db, tenant.id)
    analysis = _text(db, user, "Jahresprogramm 2027\nMärz\n14. Waldtag 14–17 Uhr, Wald\njeden Dienstag 19 Uhr Probe ab 5.1.2027 bis 19.1.2027")
    # Der Assistent schreibt nie und fragt kein Modell: kein Anbieter-Aufruf, kein Kontingent
    assert fake_provider.requests == [] and fake_provider.tool_requests == []
    assert credits.tenant_usage(db, tenant.id) == before
    assert db.scalar(select(Event.id).where(Event.tenant_id == tenant.id)) is None
    rows = analysis["preview"]["rows"]
    assert [(row["event_date"], row["title"]) for row in rows] == [
        ("2027-01-05", "Probe"), ("2027-01-12", "Probe"), ("2027-01-19", "Probe"), ("2027-03-14", "Waldtag"),
    ] or sorted((row["event_date"], row["title"]) for row in rows) == [
        ("2027-01-05", "Probe"), ("2027-01-12", "Probe"), ("2027-01-19", "Probe"), ("2027-03-14", "Waldtag"),
    ]
    payload = event_routes.EventImportRowsRequest(
        headers=analysis["headers"], rows=analysis["rows"], column_map=analysis["column_map"], source="assistant",
        options=EventImportOptions(selected_rows=[row["row_number"] for row in rows]),
    )
    result = event_routes.import_events_rows(payload=payload, db=db, user=user)
    assert result.created_count == 4
    assert db.scalar(select(ImportBatch.source).where(ImportBatch.public_id == result.batch_id)) == "assistant"


def test_table_file_and_limits(db, monkeypatch):
    _tenant, user = _ready(db)
    analysis = _file(db, user, "Datum;Anlass\n14.03.2027;Waldtag\n".encode(), "liste.csv")
    assert [(row["event_date"], row["title"]) for row in analysis["preview"]["rows"]] == [("2027-03-14", "Waldtag")]
    with pytest.raises(HTTPException) as caught:
        _file(db, user, b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"x" * 100, "alt.xls")
    assert caught.value.detail["code"] == "tabular_xls_unsupported"
    calls: list[str] = []

    def fake_limit(key, **kwargs):
        calls.append(key)
        if key.startswith("assistant-import:") and kwargs["limit"] == routes.IMPORT_FILES_PER_HOUR:
            raise HTTPException(status_code=429, detail={"code": "rate_limited"})

    monkeypatch.setattr("app.core.rate_limit.enforce_rate_limit", fake_limit)
    with pytest.raises(HTTPException) as caught:
        _file(db, user, "Datum;Anlass\n14.03.2027;Waldtag\n".encode(), "liste.csv")
    assert caught.value.status_code == 429 and any(key.startswith("assistant-import:") for key in calls)


def test_image_goes_through_local_ocr(db, monkeypatch):
    """Foto/PDF: dieselbe lokale Texterkennung wie im Termin-Import (I3); hier ohne Tesseract nachgebaut."""
    from app.services import event_image_import
    from app.services.documents import ocr_layout

    _tenant, user = _ready(db)
    layout = ocr_layout.Layout(grid=[["Programm 2027"], ["14.3. Waldtag"]], confidence=[(95, 90), (50, 40)], words=4, mean_confidence=72,
                               is_table=False)
    seen: list[bytes] = []

    def fake_read(data, filename):
        seen.append(data)
        return event_image_import.ImageReading(layout=layout, pages=1, cropped=True)

    monkeypatch.setattr(event_image_import, "read", fake_read)
    analysis = _file(db, user, b"\x89PNG\r\n\x1a\n" + b"\x00" * 32, "programm.png")
    assert seen and analysis["reading"]["cropped"] is True
    [row] = analysis["preview"]["rows"]
    assert row["title"] == "Waldtag" and [note["code"] for note in row["notes"]] == ["ocrLowConfidence"]


def test_enabling_needs_recent_auth(db):
    tenant, _writer = _ready(db, import_on=False)
    admin_person = make_app_user(db, f"stale-{tenant.id}@example.com", tenant_id=tenant.id, role_code="admin")
    admin = build_current_user(db, admin_person)
    admin.auth_time = None
    with pytest.raises(HTTPException) as caught:
        routes.put_assistant_tenant_import(payload=routes.TenantImportUpdate(enabled=True), db=db, user=admin)
    assert caught.value.status_code in (401, 403)
    # Ausschalten geht immer
    assert routes.put_assistant_tenant_import(payload=routes.TenantImportUpdate(enabled=False), db=db, user=admin)["import"]["enabled"] is False
