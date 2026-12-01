"""Audit MAIN-BE-018: Der Checkout der Lock-Verbindung blockiert den Event-Loop nicht."""
import asyncio
import contextlib
import time
from types import SimpleNamespace

from app.core import background_loops as loops


class _SlowBegin:
    def __enter__(self):
        time.sleep(0.6)  # wie ein Pool-Checkout, der auf den Timeout wartet
        raise RuntimeError("Pool erschöpft")

    def __exit__(self, *exc):
        return False


def test_lock_checkout_runs_off_the_event_loop(monkeypatch):
    monkeypatch.setattr(loops, "engine", SimpleNamespace(begin=lambda: _SlowBegin()))
    monkeypatch.setattr(loops, "record_job_run", lambda *args, **kwargs: None)
    monkeypatch.setattr(loops, "record_system_error", lambda *args, **kwargs: None)
    monkeypatch.setattr(loops, "SessionLocal", lambda: contextlib.nullcontext(None))
    monkeypatch.setattr(loops, "bind_system_scope", lambda db, reason: None)  # Platzhalter-Session ohne info
    monkeypatch.setattr(loops.random, "uniform", lambda a, b: 0)

    async def main() -> float:
        started = time.monotonic()
        loop_task = asyncio.create_task(
            loops.run_advisory_locked_loop(name="export_cleanup", interval_seconds=3600, task=lambda db: None)
        )
        for _ in range(7):
            await asyncio.sleep(0.05)
        elapsed = time.monotonic() - started
        loop_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await loop_task
        return elapsed

    elapsed = asyncio.run(main())
    # Blockierte der Checkout den Loop, dauerten die sieben Mini-Sleeps (0.35 s) mindestens 0.6 s länger.
    assert elapsed < 0.55


def test_tick_paused_by_maintenance_is_retried_soon(monkeypatch):
    """Ein wegen voller Wartung ausgefallener Tick (Update-Fenster von deploy.sh) verbraucht nicht
    das ganze Intervall: sonst liefe ein Tagesjob nach jedem Update erst 24 h später und ein neuer
    Job stünde so lange als «nie gelaufen» im Systemstatus (Produktion, 2026-11-28)."""
    from app.services import maintenance_service

    states = iter([True, True, False])
    monkeypatch.setattr(
        maintenance_service, "current_effective_state", lambda **_: SimpleNamespace(full_active=next(states, False))
    )
    runs: list[str] = []
    recorded: list[str] = []

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, *args, **kwargs):
            return SimpleNamespace(scalar=lambda: True)

    monkeypatch.setattr(loops, "engine", SimpleNamespace(begin=lambda: _Conn()))
    monkeypatch.setattr(loops, "SessionLocal", lambda: contextlib.nullcontext(None))
    monkeypatch.setattr(loops, "bind_system_scope", lambda db, reason: None)  # Platzhalter-Session ohne info
    monkeypatch.setattr(loops, "record_job_run", lambda name, **kwargs: recorded.append(name))
    monkeypatch.setattr(loops.random, "uniform", lambda a, b: 0)
    monkeypatch.setattr(loops, "_MAINTENANCE_RETRY_SECONDS", 0.01)

    async def main() -> None:
        loop_task = asyncio.create_task(
            loops.run_advisory_locked_loop(name="export_cleanup", interval_seconds=3600, task=lambda db: runs.append("run"))
        )
        for _ in range(40):
            if recorded:
                break
            await asyncio.sleep(0.02)
        loop_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await loop_task

    asyncio.run(main())
    # Zwei Ticks fielen wegen Wartung aus, der dritte lief - lange vor Ablauf der 3600 s.
    assert runs == ["run"]
    assert recorded == ["export_cleanup"]
