"""Scheitert das Einfügen der Einreichung, nachdem die Dateien schon aus der Quarantäne in den
regulären Speicher verschoben wurden, löscht der Upload sie wieder. Lässt sich eine davon nicht
löschen (z. B. Schreibsperre), muss sie wie in _delete_moved im Fehlerprotokoll stehen, statt
still als Datei ohne Datenbankzeile liegen zu bleiben."""
import asyncio
import io

import pytest
from starlette.datastructures import UploadFile
from starlette.requests import Request

from app.routes import public
from tests.test_exact_upload_duplicates import setup_upload


def test_insert_failure_with_undeletable_file_lands_in_error_log(monkeypatch):
    setup_upload(monkeypatch)
    monkeypatch.setattr(public, "_get_assignment_or_404", lambda *a: {
        "id": 1, "title": "Test", "max_files_per_element": None,
        "allowed_file_types": ["pdf"], "max_file_size_mb": 20})
    monkeypatch.setattr(public.repository, "list_checksums_for_element", lambda *a, **k: set())
    monkeypatch.setattr(public.repository, "count_files_by_element", lambda *a, **k: {})
    monkeypatch.setattr(public, "save_to_quarantine", lambda db, source, **k: ("quarantine/tenant-1/1.pdf", None))

    async def scan(paths):
        return ["clean"] * len(paths)

    monkeypatch.setattr(public, "_scan_files", scan)
    monkeypatch.setattr(public, "move_from_quarantine", lambda db, key: key.removeprefix("quarantine/"))

    def boom(*a, **k):
        raise RuntimeError("Datenbank weg")

    monkeypatch.setattr(public.repository, "insert_full_upload", boom)

    def fenced(db, key):
        raise public.StorageWriteFenced("wartung")

    monkeypatch.setattr(public, "delete_object", fenced)
    logged = []
    monkeypatch.setattr(public.repository, "insert_error_log", lambda db, **kw: logged.append(kw))

    class Db:
        def commit(self): pass
        def rollback(self): pass

    files = [UploadFile(io.BytesIO(b"%PDF-1.7\nx"), filename="a.pdf")]
    with pytest.raises(RuntimeError):
        asyncio.run(public.upload(
            Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1)}),
            "token", "assignment", "event-1", captcha_session_token="token", db=Db(), files=files))
    assert [e["error_type"] for e in logged] == ["orphaned_upload_file"]
    assert "tenant-1/1.pdf" in logged[0]["error_message"]
