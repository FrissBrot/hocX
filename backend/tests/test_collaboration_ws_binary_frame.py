"""Binärer WebSocket-Frame (Nachtlauf 2026-12-13, protokolle/fehlerbehandlung).

`receive_text()` wirft bei einem Binär-Frame KeyError('text'). Die Schleife meldete das als
Serverfehler ins Fehlerprotokoll und schloss die Verbindung - ein Client, der nur das falsche
Frame-Format sendet, ist ein Eingabefehler, kein Programmfehler."""
from __future__ import annotations

import time

from fastapi.testclient import TestClient

from app.api.routes import collaboration_ws as ws_module
from app.main import app
from tests.factories import make_current_user


def test_binary_frame_is_ignored_not_logged(monkeypatch):
    user = make_current_user(1, role="admin")
    recorded: list[Exception] = []

    async def _allowed(_websocket):
        return True

    monkeypatch.setattr(ws_module, "_origin_allowed", _allowed)
    monkeypatch.setattr(ws_module, "_authenticate", lambda token, websocket: user)
    monkeypatch.setattr(ws_module, "_load_and_authorize", lambda protocol_id, u: 1)
    monkeypatch.setattr(ws_module, "_origin_allowed_for_tenant", lambda origin, tenant_id, db=None: True)
    monkeypatch.setattr(ws_module, "_record_ws_error", lambda exc, u: recorded.append(exc))

    client = TestClient(app, raise_server_exceptions=False)
    with client.websocket_connect(
        "/api/ws/protocols/00000000-0000-0000-0000-000000000001", headers={"origin": "http://localhost"},
    ) as socket:
        socket.send_bytes(b"\x00\x01")
        # Die Schleife verarbeitet den Frame in ihrem eigenen Thread: kurz warten, ob ein Fehler gemeldet wird
        for _ in range(30):
            if recorded:
                break
            time.sleep(0.1)
    assert recorded == []
