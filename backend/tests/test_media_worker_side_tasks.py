"""media-worker: Nebenaufgaben (Verfall, Paar-Abschluss) beenden den Worker nicht, wenn auch das Fehlerprotokoll ausfällt."""
import contextlib

import pytest

from app.workers import media_worker


class _DbDown:
    def __enter__(self):
        raise RuntimeError("Datenbank nicht erreichbar")

    def __exit__(self, *exc):
        return False


@pytest.fixture(autouse=True)
def _db_down(monkeypatch):
    monkeypatch.setattr(media_worker, "system_session", lambda reason: _DbDown())


def test_expire_does_not_crash_worker_when_db_is_down():
    media_worker._expire()


def test_report_pair_check_idle_does_not_crash_worker_when_db_is_down():
    media_worker._report_pair_check_idle()
