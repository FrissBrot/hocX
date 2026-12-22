"""Fällt beim Melden eines Ticks (record_job_run) auch die Datenbank aus, beendet das den Loop nicht."""
import asyncio
import contextlib
from datetime import datetime, timezone
from types import SimpleNamespace

from sqlalchemy.exc import OperationalError

from app.core import background_loops as loops
from app.core import job_runs


class _Down:
    def __enter__(self):
        raise OperationalError("SELECT 1", {}, Exception("Datenbank nicht erreichbar"))

    def __exit__(self, *exc):
        return False


def test_loop_survives_unreportable_tick(monkeypatch):
    """DB-Neustart (Update): Tick-Meldung scheitert, das Fehlerprotokoll ebenso. Der Loop läuft weiter."""
    monkeypatch.setattr(job_runs, "engine", SimpleNamespace(begin=lambda: _Down()))
    monkeypatch.setattr(job_runs, "system_session", lambda reason: _Down())
    monkeypatch.setattr(loops, "engine", SimpleNamespace(begin=lambda: _Down()))
    monkeypatch.setattr(loops, "SessionLocal", lambda: _Down())
    monkeypatch.setattr(loops, "bind_system_scope", lambda db, reason: None)
    monkeypatch.setattr(loops.random, "uniform", lambda a, b: 0)
    ticks: list[datetime] = []
    real_record = loops.record_job_run

    def counting(*args, **kwargs):
        ticks.append(datetime.now(timezone.utc))
        return real_record(*args, **kwargs)

    monkeypatch.setattr(loops, "record_job_run", counting)

    async def main() -> bool:
        task = asyncio.create_task(
            loops.run_advisory_locked_loop(name="export_cleanup", interval_seconds=0.05, task=lambda db: None)
        )
        await asyncio.sleep(0.5)
        alive = not task.done()
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task
        return alive

    assert asyncio.run(main()), "Loop ist nach einem nicht meldbaren Tick beendet"
    assert len(ticks) >= 2
