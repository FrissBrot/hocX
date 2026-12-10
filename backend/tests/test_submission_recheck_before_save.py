"""Abgaben (1.15, Paket P2): vor dem Speichern erneut prüfen (Entscheid E8), Höchstzahl beim
Wiederherstellen zurückgezogener Dateien, Wiederöffnen unter dem Element-Lock."""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.api.routes import submission_assignments as assignment_routes
from app.models import SubmissionUploadFile
from app.services import submission_access_service as access_service
from app.services import submission_service as submission_service_module
from app.services.submission_service import SubmissionService
from tests.factories import make_current_user
from tests.test_submission_done_notifications import _submit, box  # noqa: F401 (Fixture)
from tests.test_submission_owner_access import _client, _element_ref, _issue, _manage, _no_rate_limit  # noqa: F401
from tests.test_submission_owner_access import route
from tests.test_submission_upload_rules import PDF


def _file_count(db) -> int:
    return db.scalar(select(func.count(SubmissionUploadFile.id))) or 0


def test_personal_link_upload_is_discarded_when_the_element_closes_meanwhile(db, box, monkeypatch):
    from app.services import file_service as file_service_module
    from app.services.submission_service import local_today

    box["event"].event_date = local_today()  # Zeitfenster offen
    _manage(box)
    token = _issue(db, box)
    ref = _element_ref(db, box)

    async def scan_and_close(contents, **kwargs):
        # Während Staging und Virenscan schliesst die Verwaltung das Element
        SubmissionService().close_element(db, box["assignment"], ref)
        return ["clean"] * len(contents)

    monkeypatch.setattr(file_service_module.scanner, "scan_many", scan_and_close)
    before = _file_count(db)
    response = _client(db).post(
        "/api/public/submission-access/upload", headers={route.TOKEN_HEADER: token}, files=[("files", ("bericht.pdf", PDF, "application/pdf"))],
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "upload_discarded"
    assert _file_count(db) == before
    element = SubmissionService().get_assignment_elements(db, box["assignment"])[0]
    assert element.files == []


def test_restore_withdrawn_respects_the_file_maximum(db, box, monkeypatch):
    _manage(box)
    box["assignment"].max_files_per_element = 1
    _submit(db, box)
    token = _issue(db, box)
    access = access_service.resolve(db, token)
    assert access_service.withdraw(db, access) == 1
    db.flush()
    _submit(db, box)  # Ersatz-Datei belegt den einzigen Platz
    user = make_current_user(box["tenant"].id, role="admin")
    restored = []
    monkeypatch.setattr(access_service, "restore", lambda *a, **k: restored.append(a) or 0)
    with pytest.raises(HTTPException) as excinfo:
        assignment_routes.restore_withdrawn_element(box["assignment"].public_id, _element_ref(db, box), db=db, user=user)
    assert excinfo.value.status_code == 400 and "Maximal 1" in str(excinfo.value.detail)
    assert restored == []  # (die Route rollt ihre Transaktion zurück)


def test_reopen_element_takes_the_element_lock(db, box, monkeypatch):
    service = SubmissionService()
    ref = _element_ref(db, box)
    service.close_element(db, box["assignment"], ref)
    locked = []
    original = submission_service_module.lock_submission_element
    monkeypatch.setattr(submission_service_module, "lock_submission_element", lambda session, assignment_id: (locked.append(assignment_id), original(session, assignment_id)))
    service.reopen_element(db, box["assignment"], ref)
    assert locked == [box["assignment"].id]
