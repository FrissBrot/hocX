"""Interaktive Parser-Aufrufe mit Gesamtbudget (1.17, Security-Review M1).

Seit 1.17 warten Aufrufer auf einen der Prozess-Plätze und versuchen «busy» mit Backoff erneut. Für
Anfragen mit optionalem Ergebnis (pHash, Vorschau, Qualität, Metadaten) darf das nicht minutenlang
dauern: dort gilt ein kurzes Gesamtbudget, danach fährt der Upload ohne Ergebnis fort. Hintergrund-
Jobs behalten das lange Warten.
"""

from __future__ import annotations

import asyncio
import sys
import time
from contextlib import contextmanager

import pytest

from app.parser import client, protocol

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Parser-Dienst nur unter Linux")


@contextmanager
def _all_slots_taken():
    """Simuliert Last: alle Plätze dieses Prozesses sind von anderen Aufträgen belegt."""
    taken = 0
    try:
        for _ in range(protocol.CLIENT_CONCURRENCY):
            assert protocol._client_slots.acquire(timeout=1)
            taken += 1
        yield
    finally:
        for _ in range(taken):
            protocol._client_slots.release()


def test_interactive_call_returns_within_budget_when_slots_are_taken():
    with _all_slots_taken():
        started = time.monotonic()
        with pytest.raises(protocol.ParserUnavailable):
            protocol.call_socket("phash", b"x", {"variant": "plain"}, budget=protocol.INTERACTIVE_BUDGET_SECONDS)
        elapsed = time.monotonic() - started
    assert elapsed <= protocol.INTERACTIVE_BUDGET_SECONDS + 0.5
    assert elapsed <= protocol.INTERACTIVE_SLOT_WAIT_SECONDS + 0.5


def test_interactive_call_retries_busy_at_most_once_within_budget(monkeypatch):
    calls: list[float | None] = []

    def fake_once(op, head, data, *, path, timeout):
        calls.append(timeout)
        raise protocol.ParserUnavailable("busy", "zu viele Verbindungen")

    monkeypatch.setattr(protocol, "_call_once", fake_once)
    started = time.monotonic()
    with pytest.raises(protocol.ParserUnavailable):
        protocol.call_socket("phash", b"x", budget=2.0)
    assert time.monotonic() - started <= 2.5
    assert len(calls) == 1 + protocol.INTERACTIVE_RETRIES
    # jeder Versuch bekommt nur das restliche Budget als Frist (nicht OP_TIMEOUTS + 40 s)
    assert all(timeout is not None and timeout <= 2.0 for timeout in calls)


def test_exhausted_budget_stops_before_the_next_attempt(monkeypatch):
    calls = {"n": 0}

    def slow_busy(op, head, data, *, path, timeout):
        calls["n"] += 1
        time.sleep(0.3)
        raise protocol.ParserUnavailable("busy", "x")

    monkeypatch.setattr(protocol, "_call_once", slow_busy)
    with pytest.raises(protocol.ParserUnavailable) as info:
        protocol.call_socket("phash", b"x", budget=0.2)
    assert calls["n"] == 1
    assert info.value.code == "busy"


def test_background_call_keeps_long_wait_and_backoff(monkeypatch):
    calls = {"n": 0}
    monkeypatch.setattr(protocol.time, "sleep", lambda seconds: None)

    def fake_once(op, head, data, *, path, timeout):
        calls["n"] += 1
        assert timeout is None  # Frist aus OP_TIMEOUTS + Warteschlange wie bisher
        raise protocol.ParserUnavailable("busy", "x")

    monkeypatch.setattr(protocol, "_call_once", fake_once)
    with pytest.raises(protocol.ParserUnavailable):
        protocol.call_socket("phash", b"x")
    assert calls["n"] == len(protocol.BUSY_RETRY_DELAYS) + 1


@pytest.fixture
def _socket_mode(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "parser_mode", "socket")
    budgets: list[float | None] = []

    def fake_call_socket(op, data, params=None, *, path=None, timeout=None, budget=None):
        budgets.append(budget)
        return protocol.Reply(result={"hash": "ab"})

    monkeypatch.setattr(client, "call_socket", fake_call_socket)
    return budgets


def test_only_optional_calls_inside_a_request_get_the_budget(_socket_mode):
    client.call("phash", b"x", optional=True)  # Job: kein Budget
    with client.interactive_scope():
        client.call("phash", b"x", optional=True)  # Anfrage, optional: Budget
        client.try_call("phash", b"x")  # try_call ist immer optional
        client.call("profile_image", b"x")  # Anfrage, Ergebnis nötig: langes Warten
    assert _socket_mode == [None, protocol.INTERACTIVE_BUDGET_SECONDS, protocol.INTERACTIVE_BUDGET_SECONDS, None]


def test_middleware_marks_http_requests_interactive_and_reaches_threads(_socket_mode):
    seen: list[float | None] = []

    async def endpoint(scope, receive, send):
        # wie run_in_threadpool / asyncio.to_thread: der Kontext geht in den Thread mit
        seen.append(await asyncio.to_thread(client.budget_for, True))

    middleware = client.InteractiveParserMiddleware(endpoint)
    asyncio.run(middleware({"type": "http"}, None, None))
    asyncio.run(middleware({"type": "lifespan"}, None, None))
    assert seen == [protocol.INTERACTIVE_BUDGET_SECONDS, None]
    assert client.budget_for(True) is None


def test_unavailable_is_logged_without_tenant(monkeypatch):
    """Review T3: der gedrosselte Ausfall gehört dem Dienst, nicht dem zufällig ersten Mandanten."""
    recorded: list[int | None] = []

    @contextmanager
    def fake_session(_name):
        yield object()

    monkeypatch.setattr(client, "_last_report", {})
    monkeypatch.setattr(client, "_recently_recorded", lambda db, kind, seconds: False)
    monkeypatch.setattr("app.core.db.system_session", fake_session)
    monkeypatch.setattr("app.core.error_log.record_system_error", lambda db, *, exc, tenant_id=None: recorded.append(tenant_id))
    client.report_unavailable(protocol.ParserUnavailable("busy", "x"), tenant_id=42)
    client.report_unavailable(protocol.ParserFailed("timeout", "x"), tenant_id=42)
    assert recorded == [None, 42]


def _png() -> bytes:
    import io

    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (32, 32), (200, 40, 40)).save(buffer, format="PNG")
    return buffer.getvalue()


def test_upload_under_load_is_stored_without_phash_within_budget(db, monkeypatch, tmp_path):
    """Plätze belegt: der Upload aus einer Anfrage gelingt rasch, ohne pHash, Vorschau folgt per Backfill."""
    from app.core.config import settings
    from app.services.upload_pipeline import ingest_file
    from tests.factories import make_tenant

    monkeypatch.setattr(settings, "storage_root", str(tmp_path))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "thumbnail_root", str(tmp_path / "thumbs"))
    monkeypatch.setattr(settings, "parser_mode", "socket")
    monkeypatch.setattr(client, "report_unavailable", lambda exc, *, tenant_id=None: None)
    tenant = make_tenant(db)

    with _all_slots_taken(), client.interactive_scope():
        started = time.monotonic()
        result = ingest_file(
            db, tenant_id=tenant.id, content=_png(), original_filename="bild.png", scan_status="clean",
            sniff=lambda content: "image/png", max_bytes=10_000_000, storage_subdir_parts=("parser-budget-test",),
            enable_perceptual_dedupe=True, enable_thumbnail=True, capture_quality_scores=True, created_by=None,
        )
        elapsed = time.monotonic() - started

    assert result.stored_file.id is not None
    assert result.stored_file.perceptual_hash is None
    assert result.preview_pending is True
    # drei optionale Aufrufe (pHash, Qualität, Vorschau), je höchstens das Budget - nie Minuten
    assert elapsed <= 3 * protocol.INTERACTIVE_BUDGET_SECONDS + 1
