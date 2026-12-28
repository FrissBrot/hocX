"""WS-Snapshot mit Präsenz/Sperre eines inzwischen gelöschten Kontos (Nachtlauf 2026-12-27,
protokolle/fehlerbehandlung).

Präsenz und Sperren liegen in Redis (mit Lebensdauer); das Konto kann in der Zwischenzeit gelöscht
worden sein. Dann fehlt seine ID in der Übersetzungstabelle: der Snapshot darf diesen Eintrag
auslassen (wie beim Fokus), statt mit KeyError die ganze Verbindung ins Fehlerprotokoll zu werfen."""
from __future__ import annotations

import threading

from fastapi.testclient import TestClient

from app.api.routes import collaboration_ws as ws_module
from app.main import app
from tests.factories import make_current_user


def test_snapshot_skips_presence_of_unknown_user(monkeypatch):
    user = make_current_user(1, role="admin")
    recorded: list[Exception] = []

    async def _allowed(_websocket):
        return True

    monkeypatch.setattr(ws_module, "_origin_allowed", _allowed)
    monkeypatch.setattr(ws_module, "_authenticate", lambda token, websocket: user)
    monkeypatch.setattr(ws_module, "_load_and_authorize", lambda protocol_id, u: 1)
    monkeypatch.setattr(ws_module, "_origin_allowed_for_tenant", lambda origin, tenant_id, db=None: True)
    monkeypatch.setattr(ws_module, "_record_ws_error", lambda exc, u: recorded.append(exc))
    # Konto unbekannt (gelöscht): die Übersetzung liefert für seine ID nichts
    monkeypatch.setattr(ws_module, "_public_user_id_map", lambda ids, tenant_id: {})

    client = TestClient(app, raise_server_exceptions=False)
    with client.websocket_connect(
        "/api/ws/protocols/00000000-0000-0000-0000-000000000001", headers={"origin": "http://localhost"},
    ) as socket:
        # Läuft der Snapshot in KeyError, kommt nie eine Antwort: im Thread lesen, damit der Test nicht hängt
        box: list[dict] = []
        reader = threading.Thread(target=lambda: box.append(socket.receive_json()), daemon=True)
        reader.start()
        reader.join(timeout=10)
        recorded_now = list(recorded)
    assert box and box[0]["type"] == "snapshot", f"kein Snapshot, Fehler: {recorded_now!r}"
    assert box[0]["presence"] == []
    assert recorded_now == []
