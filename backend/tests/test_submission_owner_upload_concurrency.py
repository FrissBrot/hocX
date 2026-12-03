"""Persönlicher Abgabe-Link: zwei gleichzeitige Uploads derselben Datei (Doppelklick, Wiederholung
nach einem Zeitüberlauf, zweiter Tab).

Die Route sortiert exakte Duplikate des Elements vor der Virenprüfung aus (_element_checksums),
ohne Sperre. Die zweite Anfrage sieht die Datei der ersten noch nicht, und beim Speichern unter
dem Upload-Lock des Mandanten wird nicht erneut geprüft (allow_duplicates=True): dieselbe Datei
liegt danach zweimal im Element und belegt zwei Plätze von max_files_per_element. Die Abgabebox
prüft für denselben Fall unter dem Lock erneut («gespeichert wird weiterhin nur eine»).

Erwartet: unter dem Lock wird das Element erneut auf dieselbe Datei geprüft; die zweite Anfrage
speichert nichts und antwortet wie ein normaler Upload.
"""

from __future__ import annotations

from sqlalchemy import func, select

from app.api.routes import public_submission_access as route
from app.models.entities import GalleryImage
from app.models.upload_history_entities import UploadJob
from app.services import file_service as file_service_module
from app.services.submission_service import local_today
from tests.test_submission_done_notifications import _enable_email, box, sent  # noqa: F401 (Fixtures)
from tests.test_submission_owner_access import _client, _issue, _manage, _no_rate_limit  # noqa: F401 (Fixture)
from tests.test_submission_upload_rules import PDF


def _post(db, token: str):
    return _client(db).post(
        "/api/public/submission-access/upload", headers={route.TOKEN_HEADER: token},
        files=[("files", ("bericht.pdf", PDF, "application/pdf"))],
    )


def test_identical_upload_arriving_during_the_virus_scan_is_stored_once(db, box, monkeypatch):
    box["event"].event_date = local_today()  # Zeitfenster offen
    _manage(box)
    token = _issue(db, box)
    parallel: list = []

    async def scan(contents, **kwargs):
        if not parallel:
            # Die erste Anfrage prüft noch auf Viren, da trifft dieselbe Datei erneut ein und
            # wird vollständig gespeichert.
            parallel.append(None)
            parallel[0] = _post(db, token)
        return ["clean"] * len(contents)

    monkeypatch.setattr(file_service_module.scanner, "scan_many", scan)

    response = _post(db, token)

    assert parallel[0].status_code == 200, parallel[0].text
    assert response.status_code == 200, response.text
    body = response.json()
    stored = db.scalar(
        select(func.count(GalleryImage.id)).where(GalleryImage.submission_assignment_id == box["assignment"].id)
    )
    assert stored == 1, "dieselbe Datei liegt zweimal im Element"
    # Antwort wie ein normaler Upload, mit der Datei des Elements
    assert body["errors"] == []
    assert [file["name"] for file in body["view"]["files"]] == ["bericht.pdf"]
    assert [result["status"] for result in body["file_results"]] == ["uploaded"]
    assert body["file_results"][0]["file_id"] == parallel[0].json()["file_results"][0]["file_id"]
    # Kein leerer Vorgang im Upload-Verlauf für die Anfrage, die nichts gespeichert hat
    jobs = db.scalar(select(func.count(UploadJob.id)).where(UploadJob.submission_assignment_id == box["assignment"].id))
    assert jobs == 1
