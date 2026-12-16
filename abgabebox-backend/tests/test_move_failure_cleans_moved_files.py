"""Schlägt das Verschieben aus der Quarantäne bei einer späteren Datei fehl, dürfen die schon
verschobenen Dateien nicht ohne Datenbankzeile im regulären Speicher bleiben (dort räumt kein
Cleanup-Lauf auf): Personendaten ohne Besitzer, nie löschbar."""
import asyncio
import io

import pytest
from starlette.datastructures import UploadFile
from starlette.requests import Request

from app.public_errors import PublicError
from app.routes import public
from tests.test_exact_upload_duplicates import setup_upload


def test_failed_move_deletes_files_already_moved(monkeypatch):
    setup_upload(monkeypatch)
    monkeypatch.setattr(public, "_get_assignment_or_404", lambda *a: {
        "id": 1, "title": "Test", "max_files_per_element": None,
        "allowed_file_types": ["pdf"], "max_file_size_mb": 20})
    monkeypatch.setattr(public.repository, "list_checksums_for_element", lambda *a, **k: set())
    monkeypatch.setattr(public.repository, "count_files_by_element", lambda *a, **k: {})
    counter = {"n": 0}

    def quarantine(db, source, **k):
        counter["n"] += 1
        return f"quarantine/tenant-1/{counter['n']}.pdf", None

    monkeypatch.setattr(public, "save_to_quarantine", quarantine)

    async def scan(paths):
        return ["clean"] * len(paths)

    monkeypatch.setattr(public, "_scan_files", scan)
    moves = []

    def move(db, key):
        if moves:
            raise OSError("Speicher kurz weg")
        moves.append(key)
        return key.removeprefix("quarantine/")

    monkeypatch.setattr(public, "move_from_quarantine", move)
    deleted = []
    monkeypatch.setattr(public, "delete_object", lambda db, key: deleted.append(key))

    class Db:
        def commit(self): pass
        def rollback(self): pass

    files = [UploadFile(io.BytesIO(b"%PDF-1.7\n" + bytes([i])), filename=f"{i}.pdf") for i in range(2)]
    with pytest.raises(PublicError):
        asyncio.run(public.upload(
            Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1)}),
            "token", "assignment", "event-1", captcha_session_token="token", db=Db(), files=files))
    # Datei 1 liegt schon im regulären Speicher (tenant-1/1.pdf) und muss wieder weg
    assert "tenant-1/1.pdf" in deleted


def test_undeletable_moved_file_lands_in_error_log(monkeypatch):
    """Lässt sich eine schon verschobene Datei nicht löschen (z. B. Schreibsperre), steht sie im
    Fehlerprotokoll, statt still liegen zu bleiben."""
    logged = []
    monkeypatch.setattr(public.repository, "insert_error_log", lambda db, **kw: logged.append(kw))

    def fenced(db, key):
        raise public.StorageWriteFenced("wartung")

    monkeypatch.setattr(public, "delete_object", fenced)

    class Db:
        def commit(self): pass
        def rollback(self): pass

    asyncio.run(public._delete_moved(Db(), [{"scan_status": "clean", "storage_path": "tenant-1/1.pdf"}]))
    assert len(logged) == 1
    assert logged[0]["error_type"] == "orphaned_upload_file"
    assert "tenant-1/1.pdf" in logged[0]["error_message"]
