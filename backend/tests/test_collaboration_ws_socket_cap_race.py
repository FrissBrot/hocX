"""Socket-Obergrenze je Konto (Nachtlauf 2026-12-19, protokolle/auth).

`MAX_SOCKETS_PER_USER` wurde vor `await websocket.accept()` geprüft, der Zähler aber erst danach
erhöht: öffnet ein Konto viele Verbindungen gleichzeitig, sehen alle noch den alten Stand und
umgehen die Härtung (P2-1)."""
from __future__ import annotations

import asyncio
import uuid

from app.api.routes import collaboration_ws as ws_module
from tests.factories import make_current_user


class _FakeSocket:
    def __init__(self, gate: asyncio.Event, accepted: list, closed: list) -> None:
        self.headers = {"origin": "http://localhost"}
        self.cookies: dict[str, str] = {}
        self._gate, self._accepted, self._closed = gate, accepted, closed

    async def accept(self) -> None:
        self._accepted.append(self)
        await self._gate.wait()  # Handshake-Antwort «unterwegs»: andere Verbindungen laufen weiter

    async def close(self, code: int = 1000) -> None:
        self._closed.append(code)


def test_parallel_connects_respect_socket_cap(monkeypatch):
    user = make_current_user(1, role="admin")

    async def _allowed(_websocket):
        return True

    class _Guard:
        @classmethod
        async def start(cls, redis, tenant_id):
            return cls()

    monkeypatch.setattr(ws_module, "_origin_allowed", _allowed)
    monkeypatch.setattr(ws_module, "_authenticate", lambda token, websocket: user)
    monkeypatch.setattr(ws_module, "_load_and_authorize", lambda protocol_id, u: 1)
    monkeypatch.setattr(ws_module, "_origin_allowed_for_tenant", lambda origin, tenant_id, db=None: True)
    monkeypatch.setattr(ws_module, "AccessGuard", _Guard)
    monkeypatch.setattr(ws_module, "_sockets_per_user", {})
    monkeypatch.setattr(ws_module, "_local_sockets", {})

    async def scenario() -> tuple[int, list]:
        gate = asyncio.Event()
        accepted: list = []
        closed: list = []
        tasks = [
            asyncio.create_task(ws_module.protocol_collaboration(_FakeSocket(gate, accepted, closed), uuid.uuid4()))
            for _ in range(ws_module.MAX_SOCKETS_PER_USER + 8)
        ]
        for _ in range(100):
            await asyncio.sleep(0.02)
            if len(accepted) + len(closed) >= len(tasks):
                break
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        return len(accepted), closed

    accepted, closed = asyncio.run(scenario())
    assert accepted <= ws_module.MAX_SOCKETS_PER_USER, f"{accepted} Verbindungen angenommen (Grenze {ws_module.MAX_SOCKETS_PER_USER}), abgelehnt: {closed}"


def test_failed_subscribe_releases_socket_slot(monkeypatch):
    """Scheitert das Abo (Redis), blieb der Platz des Kontos belegt: nach 10 Fehlversuchen war das
    Konto bis zum Neustart ausgesperrt."""
    user = make_current_user(1, role="admin")

    async def _allowed(_websocket):
        return True

    class _Guard:
        @classmethod
        async def start(cls, redis, tenant_id):
            return cls()

    class _BrokenFanout:
        async def subscribe(self, channel):
            raise RuntimeError("redis weg")

    monkeypatch.setattr(ws_module, "_origin_allowed", _allowed)
    monkeypatch.setattr(ws_module, "_authenticate", lambda token, websocket: user)
    monkeypatch.setattr(ws_module, "_load_and_authorize", lambda protocol_id, u: 1)
    monkeypatch.setattr(ws_module, "_origin_allowed_for_tenant", lambda origin, tenant_id, db=None: True)
    monkeypatch.setattr(ws_module, "AccessGuard", _Guard)
    monkeypatch.setattr(ws_module, "get_collaboration_fanout", lambda: _BrokenFanout())
    monkeypatch.setattr(ws_module, "_record_ws_error", lambda exc, u: None)
    monkeypatch.setattr(ws_module, "_sockets_per_user", {})
    monkeypatch.setattr(ws_module, "_local_sockets", {})

    async def scenario() -> None:
        gate = asyncio.Event()
        gate.set()
        for _ in range(ws_module.MAX_SOCKETS_PER_USER + 3):
            await ws_module.protocol_collaboration(_FakeSocket(gate, [], []), uuid.uuid4())

    asyncio.run(scenario())
    assert ws_module._sockets_per_user == {}
    assert ws_module._local_sockets == {}
