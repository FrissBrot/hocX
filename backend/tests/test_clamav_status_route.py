"""GET /api/clamav/status meldet der Abgabe-Ansicht nur online/offline (PUB-01).

Die Version von Engine und Signaturen sieht nur die Plattform-Administration im
Systemmonitoring (system_health_service), nie ein Mandantenkonto."""
from __future__ import annotations

import sys
import types

import pytest
from fastapi.testclient import TestClient

from app.core.db import get_db
from app.core.security import get_current_user
from app.main import app
from tests.factories import make_current_user, make_tenant


@pytest.fixture()
def client(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        yield TestClient(app, raise_server_exceptions=False)
    finally:
        app.dependency_overrides.pop(get_db, None)
        app.dependency_overrides.pop(get_current_user, None)


def _fake_pyclamd(monkeypatch, *, ping):
    class _Socket:
        def __init__(self, **_kwargs):
            pass

        def ping(self):
            return ping()

        def version(self):  # darf nie mehr ausgeliefert werden
            return "ClamAV 9.9.9/12345/Mon Jan  1 00:00:00 2026"

    module = types.ModuleType("pyclamd")
    module.ClamdNetworkSocket = _Socket
    monkeypatch.setitem(sys.modules, "pyclamd", module)


def test_online_status_has_no_version(client, monkeypatch):
    _fake_pyclamd(monkeypatch, ping=lambda: True)
    response = client.get("/api/clamav/status")
    assert response.status_code == 200
    assert response.json() == {"status": "online"}
    assert "9.9.9" not in response.text


def test_unreachable_clamav_is_offline_without_version(client, monkeypatch):
    def _fail():
        raise ConnectionError("clamd nicht erreichbar")

    _fake_pyclamd(monkeypatch, ping=_fail)
    response = client.get("/api/clamav/status")
    assert response.status_code == 200
    assert response.json() == {"status": "offline"}
