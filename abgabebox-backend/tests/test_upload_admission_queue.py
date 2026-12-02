"""CONC-007: Upload-Annahme der Abgabebox - nur Upload-Pfade zählen, Uploads warten auf einen
freien Platz statt sofort 503 zu bekommen."""
import asyncio

from app.upload_admission import UploadAdmissionMiddleware

UPLOAD = "/api/public/tok/assignments/a/elements/e/upload"
CAPTCHA = "/api/public/tok/assignments/a/elements/e/captcha-verify"


def _scope(path: str) -> dict:
    return {"type": "http", "method": "POST", "path": path, "headers": [(b"content-length", b"10")]}


async def _receive():
    return {"type": "http.request", "body": b"", "more_body": False}


def _run(middleware, paths):
    statuses = []

    async def call(path):
        async def send(message):
            if message["type"] == "http.response.start":
                statuses.append((path, message["status"]))
        await middleware(_scope(path), _receive, send)

    async def scenario():
        await asyncio.gather(*(call(path) for path in paths))

    asyncio.run(scenario())
    return statuses


def _app(active: list, peak: list, delay: float = 0.1):
    async def app(scope, receive, send):
        active.append(1)
        peak.append(len(active))
        await asyncio.sleep(delay)
        active.pop()
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})
    return app


def test_uploads_queue_instead_of_503_and_respect_the_limit():
    active, peak = [], []
    middleware = UploadAdmissionMiddleware(_app(active, peak), path="/api/public/", path_suffix="/upload", max_bytes=100, max_active=2, wait_seconds=5)
    statuses = _run(middleware, [UPLOAD] * 6)
    assert [status for _, status in statuses] == [200] * 6
    assert max(peak) == 2


def test_waiting_too_long_returns_503_with_retry_after():
    active, peak = [], []
    middleware = UploadAdmissionMiddleware(_app(active, peak, delay=0.5), path="/api/public/", path_suffix="/upload", max_bytes=100, max_active=1, wait_seconds=0.1)
    statuses = sorted(status for _, status in _run(middleware, [UPLOAD, UPLOAD]))
    assert statuses == [200, 503]


def test_captcha_and_verify_are_never_held_back_by_uploads():
    active, peak = [], []
    middleware = UploadAdmissionMiddleware(_app(active, peak, delay=0.3), path="/api/public/", path_suffix="/upload", max_bytes=100, max_active=1, wait_seconds=0)
    statuses = dict(_run(middleware, [UPLOAD, CAPTCHA, "/api/public/verify"]))
    assert statuses == {UPLOAD: 200, CAPTCHA: 200, "/api/public/verify": 200}


def test_non_upload_posts_keep_a_small_size_limit():
    active, peak = [], []
    middleware = UploadAdmissionMiddleware(_app(active, peak), path="/api/public/", path_suffix="/upload", max_bytes=10_000, small_max_bytes=5)
    statuses = dict(_run(middleware, [CAPTCHA]))
    assert statuses == {CAPTCHA: 413}


def test_exhausted_pool_answers_503_with_retry_after():
    from sqlalchemy.exc import TimeoutError as PoolTimeout

    from app.main import db_pool_timeout_handler

    response = asyncio.run(db_pool_timeout_handler(None, PoolTimeout("QueuePool limit")))
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "5"


def test_concurrent_uploads_reserve_disk_space(monkeypatch):
    """Security-Review 1.10 (M1): laufende Uploads reservieren ihren Platz, ein weiterer grosser Upload
    besteht die Platzprüfung nicht mehr nur deshalb, weil noch nichts geschrieben ist."""
    import shutil
    from collections import namedtuple

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(0, 0, 1000))
    started = asyncio.Event()
    statuses = []

    async def app(scope, receive, send):
        started.set()
        await asyncio.sleep(0.2)
        await send({"type": "http.response.start", "status": 200, "headers": []})

    middleware = UploadAdmissionMiddleware(
        app, path="/api/public/", path_suffix="/upload", max_bytes=10_000, max_active=4, staging_copies=2, disk_reserve_bytes=100,
    )

    def scope(length):
        return {"type": "http", "method": "POST", "path": UPLOAD, "headers": [(b"content-length", str(length).encode())]}

    async def send(message):
        if message["type"] == "http.response.start":
            statuses.append(message["status"])

    async def scenario():
        first = asyncio.create_task(middleware(scope(400), _receive, send))
        await started.wait()
        await middleware(scope(300), _receive, send)  # 2x400 + 2x300 + 100 > 1000
        await first

    asyncio.run(scenario())
    assert sorted(statuses) == [200, 507]
    assert middleware.reserved_bytes == 0


def test_stalled_upload_is_aborted():
    """Security-Review 1.10 (M2): ein Upload, der keine Daten mehr schickt, gibt seinen Platz frei."""
    statuses = []

    async def stalled():
        await asyncio.sleep(10)

    async def app(scope, receive, send):
        try:
            await receive()
        except Exception:
            await send({"type": "http.response.start", "status": 400, "headers": []})

    async def send(message):
        if message["type"] == "http.response.start":
            statuses.append(message["status"])

    middleware = UploadAdmissionMiddleware(
        app, path="/api/public/", path_suffix="/upload", max_bytes=10_000, max_active=1, idle_timeout_seconds=0.05,
    )
    asyncio.run(middleware(_scope(UPLOAD), stalled, send))
    assert statuses == [408]


# ── Security-Review 1.10: Abgabebox-Schutz ─────────────────────────────────────────────────────

import json


def _collect(statuses: list, bodies: list | None = None):
    async def send(message):
        if message["type"] == "http.response.start":
            statuses.append(message["status"])
        elif message["type"] == "http.response.body" and bodies is not None and message.get("body"):
            bodies.append(json.loads(message["body"]))
    return send


def test_upload_without_content_length_is_411():
    statuses: list = []
    middleware = UploadAdmissionMiddleware(_app([], []), path="/api/public/", path_suffix="/upload", max_bytes=100)
    scope = {"type": "http", "method": "POST", "path": UPLOAD, "headers": []}
    asyncio.run(middleware(scope, _receive, _collect(statuses)))
    assert statuses == [411]


def test_precheck_rejects_before_slot_and_body():
    from starlette.responses import JSONResponse

    received: list = []
    registry_calls: list = []

    async def receive():
        received.append(1)
        return {"type": "http.request", "body": b"", "more_body": False}

    async def precheck(scope):
        return JSONResponse({"code": "captcha_expired"}, 401)

    class Registry:
        def register(self, *a, **k):
            registry_calls.append(1)
            return "x"

    statuses: list = []
    middleware = UploadAdmissionMiddleware(_app([], []), path="/api/public/", path_suffix="/upload", max_bytes=100,
                                           precheck=precheck, registry=Registry())
    asyncio.run(middleware(_scope(UPLOAD), receive, _collect(statuses)))
    assert statuses == [401] and received == [] and registry_calls == []


def test_one_slot_per_source_across_workers(tmp_path):
    from app.upload_registry import UploadRegistry

    statuses: list = []
    bodies: list = []
    started = asyncio.Event()

    async def app(scope, receive, send):
        started.set()
        await asyncio.sleep(0.2)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    def worker():
        # zwei «Worker» = zwei Middleware-Instanzen auf demselben Registry-Verzeichnis
        return UploadAdmissionMiddleware(app, path="/api/public/", path_suffix="/upload", max_bytes=100, max_active=4,
                                         registry=UploadRegistry(tmp_path, max_age_seconds=60), slots_per_source=1,
                                         source_of=lambda scope: dict(scope["headers"]).get(b"x-src", b"").decode(), disk_reserve_bytes=0)

    first, second = worker(), worker()

    def scope(source):
        return {"type": "http", "method": "POST", "path": UPLOAD, "headers": [(b"content-length", b"10"), (b"x-src", source)]}

    async def scenario():
        task = asyncio.create_task(first(scope(b"a"), _receive, _collect(statuses)))
        await started.wait()
        await second(scope(b"a"), _receive, _collect(statuses, bodies))  # gleicher Absender: abgewiesen
        await second(scope(b"b"), _receive, _collect(statuses))          # anderer Absender: ok
        await task

    asyncio.run(scenario())
    assert sorted(statuses) == [200, 200, 503]
    assert bodies == [{"detail": bodies[0]["detail"], "code": "upload_busy", "params": {}}]
    # Nach dem Ende ist alles freigegeben
    assert UploadRegistry(tmp_path, max_age_seconds=60).active_entries() == 0


def test_disk_reservation_is_platform_wide(tmp_path, monkeypatch):
    import shutil
    from collections import namedtuple

    from app.upload_registry import UploadRegistry

    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(0, 0, 1000))
    statuses: list = []
    bodies: list = []
    started = asyncio.Event()

    async def app(scope, receive, send):
        started.set()
        await asyncio.sleep(0.2)
        await send({"type": "http.response.start", "status": 200, "headers": []})

    def worker():
        return UploadAdmissionMiddleware(app, path="/api/public/", path_suffix="/upload", max_bytes=10_000, max_active=4,
                                         staging_copies=2, disk_reserve_bytes=100, registry=UploadRegistry(tmp_path, max_age_seconds=60),
                                         source_of=lambda scope: dict(scope["headers"])[b"x-src"].decode())

    def scope(length, source):
        return {"type": "http", "method": "POST", "path": UPLOAD,
                "headers": [(b"content-length", str(length).encode()), (b"x-src", source)]}

    async def scenario():
        task = asyncio.create_task(worker()(scope(400, b"a"), _receive, _collect(statuses)))
        await started.wait()
        await worker()(scope(300, b"b"), _receive, _collect(statuses, bodies))  # 2x400 + 2x300 + 100 > 1000
        await task

    asyncio.run(scenario())
    assert sorted(statuses) == [200, 507]
    assert bodies[0]["code"] == "insufficient_storage"


def _trickle_app(statuses_out: list):
    async def app(scope, receive, send):
        try:
            while True:
                message = await receive()
                if not message.get("more_body"):
                    break
            status = 200
        except Exception:
            status = 400
        await send({"type": "http.response.start", "status": status, "headers": []})
        await send({"type": "http.response.body", "body": b"{}"})
    return app


def test_too_slow_upload_is_aborted_with_upload_timeout():
    statuses: list = []
    bodies: list = []

    async def trickle():
        await asyncio.sleep(0.02)
        return {"type": "http.request", "body": b"x", "more_body": True}

    middleware = UploadAdmissionMiddleware(_trickle_app(statuses), path="/api/public/", path_suffix="/upload", max_bytes=10_000,
                                           min_bytes_per_second=1000, rate_grace_seconds=0.05, idle_timeout_seconds=5)
    scope = {"type": "http", "method": "POST", "path": UPLOAD, "headers": [(b"content-length", b"5000")]}
    asyncio.run(middleware(scope, trickle, _collect(statuses, bodies)))
    assert statuses == [408]
    assert bodies == [{"detail": bodies[0]["detail"], "code": "upload_timeout", "params": {}}]


def test_overall_deadline_aborts_upload():
    statuses: list = []

    async def trickle():
        await asyncio.sleep(0.01)
        return {"type": "http.request", "body": b"x" * 100, "more_body": True}

    middleware = UploadAdmissionMiddleware(_trickle_app(statuses), path="/api/public/", path_suffix="/upload", max_bytes=10**9,
                                           max_seconds=0.1)
    scope = {"type": "http", "method": "POST", "path": UPLOAD, "headers": [(b"content-length", b"1000000000")]}
    asyncio.run(middleware(scope, trickle, _collect(statuses)))
    assert statuses == [408]


def test_fast_upload_passes_rate_check():
    statuses: list = []
    chunks = [{"type": "http.request", "body": b"x" * 100, "more_body": True}] * 3 + [{"type": "http.request", "body": b"", "more_body": False}]

    async def receive():
        return chunks.pop(0)

    middleware = UploadAdmissionMiddleware(_trickle_app(statuses), path="/api/public/", path_suffix="/upload", max_bytes=10_000,
                                           min_bytes_per_second=32768, max_seconds=3600, idle_timeout_seconds=120)
    scope = {"type": "http", "method": "POST", "path": UPLOAD, "headers": [(b"content-length", b"300")]}
    asyncio.run(middleware(scope, receive, _collect(statuses)))
    assert statuses == [200]


def test_slow_senders_do_not_block_other_uploads(tmp_path):
    """Entscheid M1: Empfang belegt keine knappen Plätze mehr - vier Absender, die nur tröpfeln,
    halten einen fünften schnellen Upload nicht auf."""
    from app.upload_registry import UploadRegistry

    statuses: dict = {}
    stalled = asyncio.Event()

    async def app(scope, receive, send):
        while True:
            message = await receive()
            if not message.get("more_body"):
                break
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    middleware = UploadAdmissionMiddleware(
        app, path="/api/public/", path_suffix="/upload", max_bytes=10_000, disk_reserve_bytes=0,
        registry=UploadRegistry(tmp_path, max_age_seconds=60), slots_per_source=4, slots_per_link=8, max_receiving=32,
        source_of=lambda scope: dict(scope["headers"])[b"x-src"].decode(), link_of=lambda scope: "link",
    )

    def scope(source):
        return {"type": "http", "method": "POST", "path": UPLOAD, "headers": [(b"content-length", b"100"), (b"x-src", source)]}

    async def slow():
        await stalled.wait()
        return {"type": "http.request", "body": b"", "more_body": False}

    async def run(name, receive):
        async def send(message):
            if message["type"] == "http.response.start":
                statuses[name] = message["status"]
        await middleware(scope(name.encode()), receive, send)

    async def scenario():
        slow_tasks = [asyncio.create_task(run(f"slow{i}", slow)) for i in range(4)]
        await asyncio.sleep(0.05)
        await asyncio.wait_for(run("fast", _receive), timeout=2)
        assert statuses == {"fast": 200}
        stalled.set()
        await asyncio.gather(*slow_tasks)

    asyncio.run(scenario())
    assert len(statuses) == 5 and set(statuses.values()) == {200}


def test_registry_limits_per_link_and_platform(tmp_path):
    from app.upload_registry import UploadRegistry

    registry = UploadRegistry(tmp_path, max_age_seconds=60)
    first = [registry.register(f"s{i}", per_source_max=4, link="a", per_link_max=2, total_max=3) for i in range(3)]
    assert first[0] and first[1] and first[2] is None  # dritter Upload über denselben Link
    assert registry.register("s9", per_source_max=4, link="b", per_link_max=2, total_max=3)
    assert registry.register("s10", per_source_max=4, link="c", per_link_max=2, total_max=3) is None  # Plattform voll
    registry.release(first[0])
    assert registry.register("s11", per_source_max=4, link="c", per_link_max=2, total_max=3)


def test_processing_slots_are_taken_only_after_receiving(monkeypatch):
    """Die knappen Verarbeitungsplätze sitzen in der Route: belegt → 503 upload_busy nach der Wartezeit."""
    import pytest

    from app.public_errors import PublicError
    from app.routes import public

    monkeypatch.setattr(public.settings, "upload_concurrency", 1)
    monkeypatch.setattr(public.settings, "upload_slot_wait_seconds", 0.05)
    monkeypatch.setattr(public, "_PROCESSING_SLOTS", {})

    async def scenario():
        await public._processing_semaphore().acquire()
        with pytest.raises(PublicError) as error:
            await public.upload(None, "t", "a", "e", files=[], include_gps=True, captcha_session_token="", db=None)
        assert error.value.status_code == 503 and error.value.code == "upload_busy"

    asyncio.run(scenario())
