"""Parser-Dienst unter Last (1.17): «zu viele Verbindungen» und Fehlerprotokoll-Flut.

- Aufrufer begrenzen sich je Prozess (protocol.CLIENT_CONCURRENCY) und versuchen «busy» nach kurzen
  Pausen erneut, statt sofort ParserUnavailable zu melden.
- Der Dienst lässt Verbindungen über dem Limit warten (Warteschlange) statt sie sofort abzulehnen.
- Ein Ausfall landet höchstens einmal je Zeitfenster im Fehlerprotokoll - auch über Prozesse hinweg.
"""

from __future__ import annotations

import sys
import threading
import time
from contextlib import contextmanager

import pytest

from app.parser import client, protocol, server

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Parser-Dienst nur unter Linux")


def _ok_reply() -> protocol.Reply:
    return protocol.Reply(result={"ok": True})


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr(protocol.time, "sleep", lambda seconds: sleeps.append(seconds))
    return sleeps


def test_busy_is_retried_with_backoff_then_succeeds(monkeypatch, _no_sleep):
    calls = {"n": 0}

    def fake_once(op, head, data, *, path, timeout):
        calls["n"] += 1
        if calls["n"] <= 2:
            raise protocol.ParserUnavailable("busy", "zu viele Verbindungen")
        return _ok_reply()

    monkeypatch.setattr(protocol, "_call_once", fake_once)
    reply = protocol.call_socket("ping", b"\x00")
    assert reply.result == {"ok": True}
    assert calls["n"] == 3
    assert len(_no_sleep) == 2
    # gestreut um die Grundwerte, wachsend
    assert 0.25 <= _no_sleep[0] <= 0.75
    assert 1.0 <= _no_sleep[1] <= 3.0


def test_busy_gives_up_after_all_retries(monkeypatch, _no_sleep):
    calls = {"n": 0}

    def fake_once(op, head, data, *, path, timeout):
        calls["n"] += 1
        raise protocol.ParserUnavailable("busy", "zu viele Verbindungen")

    monkeypatch.setattr(protocol, "_call_once", fake_once)
    with pytest.raises(protocol.ParserUnavailable):
        protocol.call_socket("ping", b"\x00")
    assert calls["n"] == len(protocol.BUSY_RETRY_DELAYS) + 1


def test_unreachable_service_and_explicit_timeout_are_not_retried(monkeypatch, _no_sleep, tmp_path):
    calls = {"n": 0}

    def fake_once(op, head, data, *, path, timeout):
        calls["n"] += 1
        raise protocol.ParserUnavailable("busy", "x")

    monkeypatch.setattr(protocol, "_call_once", fake_once)
    with pytest.raises(protocol.ParserUnavailable):
        protocol.call_socket("ping", b"\x00", timeout=5.0)  # Gesundheitsprüfung: sofortiges Bild
    assert calls["n"] == 1
    monkeypatch.undo()
    with pytest.raises(protocol.ParserUnavailable) as info:
        protocol.call_socket("ping", b"\x00", path=str(tmp_path / "missing.sock"))
    assert info.value.code == "unavailable"


def test_client_concurrency_is_limited_per_process(monkeypatch):
    active = {"now": 0, "max": 0}
    lock = threading.Lock()

    def fake_once(op, head, data, *, path, timeout):
        with lock:
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
        threading.Event().wait(0.05)
        with lock:
            active["now"] -= 1
        return _ok_reply()

    monkeypatch.setattr(protocol, "_call_once", fake_once)
    threads = [threading.Thread(target=protocol.call_socket, args=("ping", b"\x00")) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(10)
    assert active["max"] <= protocol.CLIENT_CONCURRENCY


class _NoPool:
    def handle(self, *args, **kwargs):  # pragma: no cover - hier nie erreicht
        raise AssertionError


def test_server_queues_connections_over_the_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "MAX_CONNECTIONS", 1)
    monkeypatch.setattr(server, "MAX_WAITING", 1)
    monkeypatch.setattr(server, "CONNECTION_WAIT_SECONDS", 5.0)
    instance = server.ParserServer(str(tmp_path / "p.sock"), _NoPool())
    try:
        assert instance.request_queue_size >= 32
        assert instance.acquire_connection()  # einziger Platz belegt
        got: list[bool] = []
        waiter = threading.Thread(target=lambda: got.append(instance.acquire_connection()))
        waiter.start()
        deadline = time.monotonic() + 5
        while instance._waiting == 0 and time.monotonic() < deadline:
            threading.Event().wait(0.01)
        # Warteschlange voll (MAX_WAITING=1): sofort «busy»
        assert instance.acquire_connection() is False
        instance.connections.release()  # Platz wird frei -> der Wartende bekommt ihn
        waiter.join(5)
        assert got == [True]
    finally:
        instance.server_close()


def test_server_waiting_connection_times_out(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "MAX_CONNECTIONS", 1)
    monkeypatch.setattr(server, "CONNECTION_WAIT_SECONDS", 0.05)
    instance = server.ParserServer(str(tmp_path / "p.sock"), _NoPool())
    try:
        assert instance.acquire_connection()
        assert instance.acquire_connection() is False
        assert instance._waiting == 0
    finally:
        instance.server_close()


def test_unavailable_report_is_throttled_per_kind(monkeypatch):
    recorded: list[str] = []

    @contextmanager
    def fake_session(_name):
        yield object()

    monkeypatch.setattr(client, "_last_report", {})
    monkeypatch.setattr(client, "_recently_recorded", lambda db, kind, seconds: False)
    monkeypatch.setattr("app.core.db.system_session", fake_session)
    monkeypatch.setattr("app.core.error_log.record_system_error", lambda db, *, exc, tenant_id=None: recorded.append(type(exc).__name__))

    for _ in range(5):
        client.report_unavailable(protocol.ParserUnavailable("busy", "zu viele Verbindungen"))
    client.report_unavailable(protocol.ParserFailed("timeout", "x"))
    assert recorded == ["ParserUnavailable", "ParserFailed"]

    # anderes Fenster abgelaufen: nächster Prozess-Eintrag nur, wenn kein anderer Prozess schon meldete
    monkeypatch.setattr(client, "_last_report", {})
    monkeypatch.setattr(client, "_recently_recorded", lambda db, kind, seconds: True)
    client.report_unavailable(protocol.ParserUnavailable("busy", "zu viele Verbindungen"))
    assert recorded == ["ParserUnavailable", "ParserFailed"]
