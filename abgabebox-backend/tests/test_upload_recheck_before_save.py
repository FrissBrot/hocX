"""Entscheid E8 (1.15): ein laufender Upload wird vor dem Speichern erneut geprüft. Wurde die Abgabe
inzwischen deaktiviert, vom Link genommen oder der Link entzogen, wird nichts gespeichert und der
Absender bekommt eine eigene Meldung (``upload_discarded``)."""
import hashlib

import pytest
from fastapi import HTTPException

from app import repository
from app.public_errors import PublicError
from app.routes import public
from tests.test_exact_upload_duplicates import NEW, setup_upload, upload


def _prepare(monkeypatch):
    setup_upload(monkeypatch)
    monkeypatch.setattr(public.repository, "count_files_by_element", lambda *a, **k: {})
    monkeypatch.setattr(public, "save_to_quarantine", lambda db, content, **k: ("quarantine/x.pdf", hashlib.sha256(content.read_bytes()).hexdigest()))
    moved = []
    monkeypatch.setattr(public, "move_from_quarantine", lambda db, key: moved.append(key) or "x.pdf")

    async def scan(contents, **kwargs):
        return ["clean"] * len(contents)

    monkeypatch.setattr(public, "_scan_files", scan)
    deleted = []
    monkeypatch.setattr(public, "delete_object", lambda db, key: deleted.append(key))
    return moved, deleted


class _Db:
    def rollback(self):
        pass

    def commit(self):
        pass


def _run():
    import asyncio
    import io

    from starlette.datastructures import UploadFile
    from starlette.requests import Request

    return asyncio.run(public.upload(
        Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1)}),
        "token", "assignment", "event-1", captcha_session_token="token", db=_Db(),
        files=[UploadFile(io.BytesIO(NEW), filename="0.pdf")],
    ))


def test_upload_is_discarded_when_the_link_is_gone_before_saving(monkeypatch):
    moved, deleted = _prepare(monkeypatch)
    inserted = []
    monkeypatch.setattr(public.repository, "insert_full_upload", lambda *a, **k: inserted.append(k))
    calls = {"n": 0}

    def tenant(db, token):
        calls["n"] += 1
        if calls["n"] > 1:  # zweite Prüfung vor dem Speichern: Link entzogen
            raise public.NOT_FOUND
        return {"id": 1, "link_id": 5}

    monkeypatch.setattr(public, "_get_tenant_or_404", tenant)
    with pytest.raises(PublicError) as excinfo:
        _run()
    assert excinfo.value.status_code == 409 and excinfo.value.code == "upload_discarded"
    assert moved == [] and inserted == []  # nie aus der Quarantäne verschoben
    assert deleted == ["quarantine/x.pdf"]


def test_upload_is_discarded_when_the_element_is_no_longer_open(monkeypatch):
    moved, deleted = _prepare(monkeypatch)
    calls = {"n": 0}

    def element(*a):
        calls["n"] += 1
        return {"event_id": 1, "list_entry_id": None, "label": "Test"} if calls["n"] == 1 else None

    monkeypatch.setattr(public.element_resolver, "resolve_single_element", element)
    with pytest.raises(PublicError) as excinfo:
        _run()
    assert excinfo.value.code == "upload_discarded"
    assert moved == [] and deleted == ["quarantine/x.pdf"]


def test_unchanged_target_is_saved(monkeypatch):
    moved, deleted = _prepare(monkeypatch)
    saved = []
    monkeypatch.setattr(public.repository, "insert_full_upload", lambda *a, **k: saved.append(k))
    result = upload([NEW])
    assert result.ok and len(saved) == 1 and deleted == []


def test_deactivated_meanwhile_under_the_element_lock(monkeypatch):
    """Zwischen der Prüfung und dem Einfügen deaktiviert: insert_full_upload lehnt ab, die schon
    verschobenen Dateien werden wieder gelöscht."""
    moved, deleted = _prepare(monkeypatch)

    def discarded(*a, **k):
        raise repository.UploadDiscardedError()

    monkeypatch.setattr(public.repository, "insert_full_upload", discarded)
    with pytest.raises(HTTPException) as excinfo:
        _run()
    assert excinfo.value.status_code == 409 and excinfo.value.code == "upload_discarded"
    assert deleted == ["x.pdf"]


class _ReachDb:
    def __init__(self, reachable: bool):
        self.reachable = reachable
        self.statements = []
        self.rolled_back = 0

    def execute(self, statement, params=None):
        self.statements.append(str(statement))
        db = self

        class _Result:
            def first(self):
                return (3,) if db.reachable else None

        return _Result()

    def rollback(self):
        self.rolled_back += 1


def test_insert_checks_active_and_linked_when_a_link_is_given(monkeypatch):
    monkeypatch.setattr(repository, "latest_status_by_element", lambda db, assignment_id: {})
    monkeypatch.setattr(repository, "_upload_target_exists", lambda db, **kwargs: True)
    db = _ReachDb(reachable=False)
    with pytest.raises(repository.UploadDiscardedError):
        repository.insert_full_upload(db, assignment_id=3, event_id=7, list_entry_id=None, files=[], link_id=5)
    assert db.rolled_back == 1
    assert "is_active" in db.statements[-1] and "submission_assignment_link" in db.statements[-1]
