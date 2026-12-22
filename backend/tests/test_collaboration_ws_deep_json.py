"""Tief verschachtelter WebSocket-Text-Frame (Nachtlauf 2026-12-21, protokolle/eingaben).

`json.loads("[" * 100_000)` wirft RecursionError (kein ValueError). Die Schleife meldete das als
Serverfehler ins Fehlerprotokoll und schloss die Verbindung - ein Frame mit ungültigem Inhalt ist
ein Eingabefehler wie jeder andere Nicht-JSON-Frame und wird ignoriert."""
from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app.api.routes import collaboration_ws as ws_module
from app.main import app
from tests.factories import make_current_user


def _connect(monkeypatch, recorded):
    user = make_current_user(1, role="admin")

    async def _allowed(_websocket):
        return True

    monkeypatch.setattr(ws_module, "_origin_allowed", _allowed)
    monkeypatch.setattr(ws_module, "_authenticate", lambda token, websocket: user)
    monkeypatch.setattr(ws_module, "_load_and_authorize", lambda protocol_id, u: 1)
    monkeypatch.setattr(ws_module, "_origin_allowed_for_tenant", lambda origin, tenant_id, db=None: True)
    monkeypatch.setattr(ws_module, "_record_ws_error", lambda exc, u: recorded.append(exc))
    return TestClient(app, raise_server_exceptions=False).websocket_connect(
        "/api/ws/protocols/00000000-0000-0000-0000-000000000001", headers={"origin": "http://localhost"},
    )


def test_deeply_nested_frame_is_ignored_not_logged(monkeypatch):
    recorded: list[Exception] = []
    with _connect(monkeypatch, recorded) as socket:
        socket.send_text("[" * 100_000)
        for _ in range(30):
            if recorded:
                break
            time.sleep(0.1)
    assert recorded == []
