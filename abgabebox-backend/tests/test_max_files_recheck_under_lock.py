"""Zwei gleichzeitige Uploads in dasselbe Element (Audit 2026-12-23): die Prüfung von
max_files_per_element läuft unter dem Mandanten-Lock, der aber vor dem Einfügen (nach Quarantäne,
Scan und Verschieben) freigegeben wird. Beide Anfragen sehen «0 Dateien» und speichern. Die
endgültige Prüfung gehört deshalb in insert_full_upload unter den Element-Lock."""
import asyncio
import hashlib
import io

import pytest
from starlette.datastructures import UploadFile
from starlette.requests import Request

from app import repository
from app.routes import public
from tests.test_element_closed_during_upload import _FakeDb
from tests.test_exact_upload_duplicates import NEW, setup_upload


def test_insert_refuses_when_limit_was_reached_meanwhile(monkeypatch):
    monkeypatch.setattr(repository, "latest_status_by_element", lambda db, assignment_id: {})
    monkeypatch.setattr(repository, "_upload_target_exists", lambda db, **kwargs: True)
    # Die parallele Anfrage hat ihre Datei inzwischen eingefügt.
    monkeypatch.setattr(repository, "count_files_by_element", lambda db, assignment_id: {(7, None, None): 1})
    db = _FakeDb()
    with pytest.raises(repository.TooManyFilesError):
        repository.insert_full_upload(
            db, assignment_id=3, event_id=7, list_entry_id=None, files=[{"x": 1}], max_files=1,
        )
    assert len(db.statements) == 1 and db.rolled_back == 1  # nur der Lock, nichts eingefügt


def test_upload_answers_400_and_removes_files_when_limit_reached_meanwhile(monkeypatch):
    setup_upload(monkeypatch)
    monkeypatch.setattr(public.repository, "count_files_by_element", lambda *a, **k: {})
    monkeypatch.setattr(public, "save_to_quarantine", lambda db, content, **k: ("quarantine/x.pdf", hashlib.sha256(content.read_bytes()).hexdigest()))
    monkeypatch.setattr(public, "move_from_quarantine", lambda *a: "x.pdf")

    async def scan(paths):
        return ["clean"] * len(paths)

    monkeypatch.setattr(public, "_scan_files", scan)

    def full(*a, **k):
        raise repository.TooManyFilesError(already=1, max_files=1)

    monkeypatch.setattr(public.repository, "insert_full_upload", full)
    deleted = []
    monkeypatch.setattr(public, "delete_object", lambda db, key: deleted.append(key))

    class Db:
        def rollback(self):
            pass

        def commit(self):
            pass

    with pytest.raises(public.PublicError) as excinfo:
        asyncio.run(public.upload(
            Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1)}),
            "token", "assignment", "event-1", captcha_session_token="token", db=Db(),
            files=[UploadFile(io.BytesIO(NEW), filename="0.pdf")],
        ))
    assert excinfo.value.status_code == 400 and excinfo.value.code == "too_many_files_total"
    assert deleted == ["x.pdf"]
