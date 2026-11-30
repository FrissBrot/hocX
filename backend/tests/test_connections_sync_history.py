"""Verlauf der Abgleiche externer Quellen (integration_sync_run, Migration 0425)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import external_sources as routes
from app.models.connection_entities import IntegrationConnection, IntegrationSyncRun
from app.schemas.connections import SyncRequest
from app.services.cloud_import.fake_http import FakeResponse
from app.services.connections import history, sync
from tests.factories import make_current_user, make_tenant
from tests.test_connections_ecamp3 import LEADER, _admin, _create, _password, _row, fake  # noqa: F401 - Fixture

pytestmark = pytest.mark.usefixtures("fake")


def test_setup_manual_and_failed_runs_are_listed_newest_first(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin).connection.id
    routes.sync_connection(connection_id, SyncRequest(identifier=LEADER, password=_password()), db=db, user=admin)
    fake.failing = fake.failing | {LEADER}
    with pytest.raises(HTTPException):
        routes.sync_connection(connection_id, SyncRequest(identifier=LEADER, password=_password()), db=db, user=admin)
    runs = routes.list_sync_runs(connection_id, limit=50, db=db, user=admin)
    assert [(run.trigger, run.outcome, run.error_code) for run in runs] == [
        ("manual", "failed", "auth_failed"), ("manual", "ok", None), ("setup", "ok", None),
    ]
    setup = runs[-1]
    assert setup.created and setup.created > 0 and setup.sources == 1
    assert runs[1].unchanged == setup.created and runs[1].created == 0
    # Nur Codes und Zähler - nie Zugangsdaten
    dumped = " ".join(run.model_dump_json() for run in runs)
    assert LEADER not in dumped and "password" not in dumped


def test_background_runs_and_errors_are_recorded(db, fake, monkeypatch):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin, mode="stored").connection.id
    row = _row(db, connection_id)
    row.next_sync_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    assert sync.process_due(db)["synced"] == 1
    monkeypatch.setattr(fake, "handle", lambda request: FakeResponse(503, {"Retry-After": "120"}, b""))
    row = _row(db, connection_id)
    row.next_sync_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    sync.process_due(db)
    runs = history.runs(db, tenant_id=tenant.id, connection_id=connection_id)
    assert [(run.trigger, run.outcome) for run in runs[:2]] == [("auto", "failed"), ("auto", "ok")]
    assert runs[0].error_code and runs[0].started_at is not None and runs[0].created is None


def test_history_is_trimmed_per_connection(db, fake, monkeypatch):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin).connection.id
    monkeypatch.setattr(history, "KEEP_PER_CONNECTION", 3)
    for _ in range(5):
        history.record(db, tenant_id=tenant.id, connection_id=connection_id, trigger="manual", counts={"created": 1})
    assert len(history.runs(db, tenant_id=tenant.id, connection_id=connection_id)) == 3


def test_record_never_breaks_and_skips_missing_connection(db, fake):
    tenant = make_tenant(db)
    history.record(db, tenant_id=tenant.id, connection_id=uuid.uuid4(), trigger="manual")
    assert db.scalar(select(IntegrationSyncRun.id).where(IntegrationSyncRun.tenant_id == tenant.id)) is None
    # Unbekannter Auslöser: nichts geschrieben, kein Abbruch
    history.record(db, tenant_id=tenant.id, connection_id=uuid.uuid4(), trigger="bogus")
    assert db.scalar(select(IntegrationSyncRun.id).where(IntegrationSyncRun.tenant_id == tenant.id)) is None


def test_runs_route_rights_and_foreign_ids(db, fake):
    own, foreign = make_tenant(db, "Eigen"), make_tenant(db, "Fremd")
    admin, other_admin = _admin(db, own), _admin(db, foreign)
    foreign_id = _create(db, other_admin).connection.id
    with pytest.raises(HTTPException) as error:
        routes.list_sync_runs(foreign_id, limit=50, db=db, user=admin)
    assert error.value.status_code == 404
    with pytest.raises(HTTPException) as error:
        routes.list_sync_runs(uuid.uuid4(), limit=50, db=db, user=admin)
    assert error.value.status_code == 404
    # Ohne integrations.manage: 403, auch für die eigene Verbindung
    writer = make_current_user(foreign.id, role="writer", permissions=frozenset({"photos.read", "settings.manage"}))
    with pytest.raises(HTTPException) as error:
        routes.list_sync_runs(foreign_id, limit=50, db=db, user=writer)
    assert error.value.status_code == 403
    assert len(routes.list_sync_runs(foreign_id, limit=50, db=db, user=other_admin)) == 1


def test_history_cascades_with_connection(db, fake):
    tenant = make_tenant(db)
    admin = _admin(db, tenant)
    connection_id = _create(db, admin).connection.id
    assert history.runs(db, tenant_id=tenant.id, connection_id=connection_id)
    routes.delete_connection(connection_id, keep_markers=False, keep_events=True, db=db, user=admin)
    db.expire_all()
    assert db.get(IntegrationConnection, connection_id) is None
    assert history.runs(db, tenant_id=tenant.id, connection_id=connection_id) == []
