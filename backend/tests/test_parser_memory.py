"""Speicher des Parser-Dienstes (1.15, «parser-worker killed (out of memory)»): Budget nach geschätztem
Dekodier-Speicher, Gleichzeitigkeit und RLIMIT_AS aus dem Container-Limit, grosse Kinder ersetzen."""

from __future__ import annotations

import io
import sys
import threading
import time

import pytest
from PIL import Image

from app.parser import memory, protocol, server

MB = memory.MB


def test_plan_derives_slots_budget_and_child_limit_from_container_limit():
    small = memory.plan(2, 1536 * MB, 768 * MB)
    assert small.concurrency == 1  # zwei Plätze passen nicht in 768 MB
    assert small.child_memory_bytes <= 768 * MB - memory.SERVICE_RESERVE_BYTES
    release = memory.plan(2, 1536 * MB, 1536 * MB)
    assert release.concurrency == 2
    # Ein Kind darf nie mehr Adressraum haben, als neben Dienst und dem anderen Kind frei ist
    assert release.child_memory_bytes + memory.CHILD_KEEP_BYTES + memory.SERVICE_RESERVE_BYTES <= 1536 * MB
    assert release.budget_bytes + 2 * memory.CHILD_KEEP_BYTES + memory.SERVICE_RESERVE_BYTES <= 1536 * MB
    # Grösstes gemessenes Bild (49 MP RGBA, pHash: ~850 MB belegt, ~1.17 GB Adressraum) passt allein
    assert release.child_memory_bytes >= 1170 * MB
    # Ohne Limit: konfigurierte Werte
    free = memory.plan(3, 1536 * MB, None)
    assert (free.concurrency, free.child_memory_bytes) == (3, 1536 * MB)


def test_container_limit_reads_cgroup(tmp_path, monkeypatch):
    limit = tmp_path / "memory.max"
    monkeypatch.setattr(memory, "CGROUP_V2_MAX", limit)
    monkeypatch.setattr(memory, "CGROUP_V1_LIMIT", tmp_path / "fehlt")
    limit.write_text("1342177280\n")
    assert memory.container_limit_bytes() == 1280 * MB
    limit.write_text("max\n")
    assert memory.container_limit_bytes() is None


def test_estimate_follows_decoded_size_not_input_bytes():
    """Ein 250-KB-PNG mit 80 MP braucht dekodiert Hunderte MB - die Schätzung richtet sich nach den
    Bildpunkten, nicht nach den Bytes; JPEG mit draft() nach den verkleinerten Bildpunkten."""
    png = memory.estimate("thumbnail", {}, {"format": "PNG", "width": 10000, "height": 8000, "mode": "RGB"}, 250_000)
    assert png > 600 * MB
    jpeg_thumb = memory.estimate("thumbnail", {"max_dimension": 480}, {"format": "JPEG", "width": 8000, "height": 6000, "mode": "RGB"}, 12 * MB)
    jpeg_phash = memory.estimate("phash", {}, {"format": "JPEG", "width": 8000, "height": 6000, "mode": "RGB"}, 12 * MB)
    assert jpeg_thumb < 64 * MB < 400 * MB < jpeg_phash
    rgba = memory.estimate("phash", {}, {"format": "PNG", "width": 7000, "height": 7000, "mode": "RGBA"}, 200_000)
    assert rgba > 750 * MB  # gemessen +750 MB
    assert memory.estimate("metadata", {}, None, 1 * MB) < 32 * MB
    assert memory.estimate("thumbnail", {}, None, 10 * MB) >= 60 * MB  # kein lesbarer Kopf: nach Bytes


def test_budget_runs_large_jobs_one_after_another():
    budget = memory.DecodeBudget(500 * MB)
    deadline = time.monotonic() + 5
    assert budget.acquire(400 * MB, deadline)
    assert not budget.acquire(200 * MB, time.monotonic() + 0.1)  # passt nicht daneben
    assert budget.acquire(50 * MB, deadline)  # kleine Aufgabe passt
    budget.release(50 * MB)
    granted = threading.Event()
    thread = threading.Thread(target=lambda: budget.acquire(450 * MB, deadline) and granted.set())
    thread.start()
    time.sleep(0.1)
    assert not granted.is_set()
    budget.release(400 * MB)
    thread.join(2)
    assert granted.is_set()
    budget.release(450 * MB)
    # Über dem ganzen Budget: läuft allein, sobald nichts anderes läuft
    assert budget.acquire(900 * MB, deadline)
    budget.release(900 * MB)
    assert (budget.used, budget.running) == (0, 0)


def test_budget_serves_waiters_in_order():
    """Kleine Aufgaben überholen eine wartende grosse nicht (sonst würde sie verdrängt)."""
    budget = memory.DecodeBudget(500 * MB)
    deadline = time.monotonic() + 5
    assert budget.acquire(300 * MB, deadline)
    order: list[str] = []
    big = threading.Thread(target=lambda: budget.acquire(400 * MB, deadline) and order.append("gross"))
    big.start()
    time.sleep(0.1)
    small = threading.Thread(target=lambda: budget.acquire(10 * MB, deadline) and order.append("klein"))
    small.start()
    time.sleep(0.1)
    assert order == []
    budget.release(300 * MB)
    big.join(2)
    small.join(2)
    assert order == ["gross", "klein"]


@pytest.mark.skipif(sys.platform != "linux", reason="Parser-Dienst nur unter Linux")
def test_child_with_large_residue_is_replaced(tmp_path, monkeypatch):
    """Nach einer Aufgabe, die das Kind über CHILD_KEEP_BYTES wachsen liess, bleibt es nicht im
    Leerlauf stehen (glibc-Restspeicher), sondern wird ersetzt."""
    buffer = io.BytesIO()
    Image.new("RGB", (64, 48), (200, 30, 30)).save(buffer, format="JPEG")
    data = buffer.getvalue()
    head = protocol.encode_head({"version": protocol.PROTOCOL_VERSION, "op": "thumbnail", "params": {}}, [len(data)])
    pool = server.Pool(1, tmp_path)
    try:
        assert b'"ok":true' in pool.handle("thumbnail", [head, data], {})
        assert pool.idle.queue[0] is not None  # klein: Kind bleibt
        monkeypatch.setattr(memory, "CHILD_KEEP_BYTES", 1)
        assert b'"ok":true' in pool.handle("thumbnail", [head, data], {})
        assert pool.idle.queue[0] is None
        assert pool.stats["replaced_large"] == 1
    finally:
        pool.close()


@pytest.mark.skipif(sys.platform != "linux", reason="Parser-Dienst nur unter Linux")
def test_child_address_space_follows_plan(tmp_path):
    """RLIMIT_AS des Kindes kommt aus dem Plan (Container-Limit), nicht mehr fest 1536 MB."""
    plan = memory.Plan(concurrency=1, budget_bytes=256 * MB, child_memory_bytes=900 * MB, limit_bytes=1280 * MB)
    pool = server.Pool(1, tmp_path, plan)
    head = protocol.encode_head({"version": protocol.PROTOCOL_VERSION, "op": "ping", "params": {}}, [1])
    try:
        assert b'"ok":true' in pool.handle("ping", [head, b"\x00"])
        child = pool.idle.queue[0]
        with open(f"/proc/{child.process.pid}/limits", encoding="ascii") as handle:
            line = next(row for row in handle if row.startswith("Max address space"))
        assert str(900 * MB) in line
    finally:
        pool.close()


def test_unexpected_probe_reply_never_keeps_the_child(tmp_path):
    """Security-Review 1.15: eine probe-Antwort mit unerwartetem Fehler oder ausserhalb des Schemas
    wird wie ein unerwarteter Fehler behandelt - das Kind wird nie weiterverwendet."""

    class FakeChild:
        def __init__(self, reply):
            self.reply, self.killed = reply, False

        def exchange(self, parts, timeout):
            return self.reply, []

        def kill(self):
            self.killed = True

    pool = server.Pool(1, tmp_path)
    for reply in ({"ok": False, "error": "internal"}, {"ok": True, "result": {"format": "PNG", "width": -5}}):
        child = FakeChild(reply)
        with pytest.raises(server.ProbeInvalid):
            pool._estimate(child, "phash", {}, b"x" * 10)
    # Erwartete Fehler (keine lesbare Bilddatei): Schätzung nach Bytes, der Auftrag meldet den Fehler
    assert pool._estimate(FakeChild({"ok": False, "error": "unreadable"}), "phash", {}, b"x" * 10) > 0
