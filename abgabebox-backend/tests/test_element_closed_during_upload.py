"""Schliessen von Hand und ein laufender Upload (Audit 2026-11-12): die Abgabe prüft unter dem
Element-Lock nochmals, ob das Element inzwischen geschlossen ist, und speichert dann nichts."""
import hashlib

import pytest
from fastapi import HTTPException

from app import repository
from app.routes import public
from tests.test_exact_upload_duplicates import NEW, setup_upload, upload


class _FakeDb:
    def __init__(self):
        self.statements = []
        self.rolled_back = 0

    def execute(self, statement, params=None):
        self.statements.append((str(statement), params))

    def rollback(self):
        self.rolled_back += 1

    def commit(self):
        pass


def test_insert_refuses_when_element_was_closed_meanwhile(monkeypatch):
    monkeypatch.setattr(repository, "latest_status_by_element", lambda db, assignment_id: {(7, None, None): "closed"})
    db = _FakeDb()
    with pytest.raises(repository.ElementClosedError):
        repository.insert_full_upload(db, assignment_id=3, event_id=7, list_entry_id=None, files=[])
    sql, params = db.statements[0]
    assert "pg_advisory_xact_lock" in sql
    assert params == {"ns": repository.SUBMISSION_ELEMENT_LOCK_NAMESPACE, "assignment_id": 3}
    assert len(db.statements) == 1 and db.rolled_back == 1  # nichts eingefügt


def test_lock_namespace_matches_the_backend():
    assert repository.SUBMISSION_ELEMENT_LOCK_NAMESPACE == 909100002


def test_upload_answers_400_and_removes_files_when_closed_meanwhile(monkeypatch):
    setup_upload(monkeypatch)
    monkeypatch.setattr(public.repository, "count_files_by_element", lambda *a, **k: {})
    monkeypatch.setattr(public, "save_to_quarantine", lambda db, content, **k: ("quarantine/x.pdf", hashlib.sha256(content.read_bytes()).hexdigest()))
    monkeypatch.setattr(public, "move_from_quarantine", lambda *a: "x.pdf")

    async def scan(contents, **kwargs):
        return ["clean"] * len(contents)

    monkeypatch.setattr(public, "_scan_files", scan)

    def closed(*a, **k):
        raise repository.ElementClosedError()

    monkeypatch.setattr(public.repository, "insert_full_upload", closed)
    deleted = []
    monkeypatch.setattr(public, "delete_object", lambda db, key: deleted.append(key))

    class Db:
        def rollback(self):
            pass

        def commit(self):
            pass

    import asyncio
    import io

    from starlette.datastructures import UploadFile
    from starlette.requests import Request

    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(public.upload(
            Request({"type": "http", "headers": [], "client": ("127.0.0.1", 1)}),
            "token", "assignment", "event-1", captcha_session_token="token", db=Db(),
            files=[UploadFile(io.BytesIO(NEW), filename="0.pdf")],
        ))
    assert excinfo.value.status_code == 400
    assert deleted == ["x.pdf"]


def test_upload_is_refused_early_when_closed_by_hand(monkeypatch):
    setup_upload(monkeypatch)
    monkeypatch.setattr(public.repository, "latest_status_by_element", lambda *a, **k: {(1, None, None): "closed"})
    with pytest.raises(HTTPException) as excinfo:
        upload([NEW])
    assert excinfo.value.status_code == 400


class _Result:
    def __init__(self, row):
        self._row = row

    def first(self):
        return self._row


class _AssignmentDb:
    """Liefert für die Abfrage «gibt es die Abgabe noch?» die gegebene Zeile."""

    def __init__(self, row):
        self._row = row

    def execute(self, statement, params=None):
        return _Result(self._row)


def test_insert_refuses_when_target_was_deleted_meanwhile(monkeypatch):
    """Abgabe bzw. Element während des Uploads gelöscht (Backend löscht unter demselben Lock):
    nichts speichern, sonst fiele die Einreichung per Kaskade weg und die Datei bliebe verwaist."""
    monkeypatch.setattr(repository, "latest_status_by_element", lambda db, assignment_id: {})
    monkeypatch.setattr(repository, "_upload_target_exists", lambda db, **kwargs: False)
    db = _FakeDb()
    with pytest.raises(repository.ElementClosedError):
        repository.insert_full_upload(db, assignment_id=3, event_id=None, list_entry_id=None, manual_element_id=9, files=[])
    assert len(db.statements) == 1 and db.rolled_back == 1  # nur der Lock, nichts eingefügt


def test_target_is_gone_when_the_assignment_was_deleted():
    assert repository._upload_target_exists(_AssignmentDb(None), assignment_id=3, key=(None, None, None)) is False


@pytest.mark.parametrize(
    ("elements", "key", "expected"),
    [
        ([{"id": 5, "is_default": False}], (None, None, 5), True),
        ([{"id": 5, "is_default": False}], (None, None, 6), False),  # Element entfernt
        ([{"id": 5, "is_default": False}], (None, None, None), False),  # Standard-Element entfernt
        ([{"id": 4, "is_default": True}], (None, None, None), True),
        ([], (None, None, None), True),  # Altbestand ohne Elemente: die Abgabe selbst
    ],
)
def test_target_of_a_manual_assignment(monkeypatch, elements, key, expected):
    monkeypatch.setattr(repository, "list_manual_elements", lambda db, assignment_id: elements)
    assert repository._upload_target_exists(_AssignmentDb((3,)), assignment_id=3, key=key) is expected


def test_event_and_list_targets_rely_on_the_foreign_key(monkeypatch):
    def unexpected(db, assignment_id):
        raise AssertionError("Elemente werden für Termine/Listeneinträge nicht gelesen")

    monkeypatch.setattr(repository, "list_manual_elements", unexpected)
    assert repository._upload_target_exists(_AssignmentDb((3,)), assignment_id=3, key=(7, None, None)) is True
    assert repository._upload_target_exists(_AssignmentDb((3,)), assignment_id=3, key=(None, 8, None)) is True
