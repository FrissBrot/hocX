"""Support-Admin sieht über die Sicherungspunkte keine rohen Objektschlüssel (Rechte-Stufe).

`redact_job` verbirgt Schlüssel fehlender/beschädigter Objekte vor der Rolle «support»; die
Warnungen eines Sicherungspunkts (`missing_objects`, `dangling_references`) tragen dieselben
Schlüssel und müssen für Support genauso verborgen bleiben.
"""
from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import admin_backups
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.db import get_db
from app.models import BackupSet

SECRET_KEY = "tenants/4711/files/geheim-objekt-schluessel.bin"


def _client(db, role: str) -> TestClient:
    app = FastAPI()
    app.include_router(admin_backups.router, prefix="/api/admin")
    current = CurrentAdmin(admin_id=1, admin_public_id=uuid.uuid4(), email=f"{role}@example.com", display_name=role, role=role)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: current
    return TestClient(app)


def _set_with_missing(db) -> BackupSet:
    row = BackupSet(
        id=uuid.uuid4(), target_id=1, archive_name=f"hocx-rp-20261015T000000Z-{uuid.uuid4().hex}", state="partial",
        snapshot_at=datetime.now(UTC), object_count=1, object_bytes=1, db_dump_bytes=10, tenants=[],
        warnings=[{"code": "missing_objects", "count": 1, "items": [SECRET_KEY]}],
    )
    db.add(row)
    db.flush()
    return row


def test_owner_sees_missing_object_keys(db):
    _set_with_missing(db)
    body = _client(db, "owner").get("/api/admin/backups/sets").json()
    assert SECRET_KEY in str(body)


def test_support_does_not_see_missing_object_keys(db):
    _set_with_missing(db)
    response = _client(db, "support").get("/api/admin/backups/sets")
    assert response.status_code == 200
    assert SECRET_KEY not in response.text
