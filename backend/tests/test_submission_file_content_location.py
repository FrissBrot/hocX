"""Abgabe-Einzeldatei (GET /submission-uploads/{id}/files/{id}/content): Fotos ohne Standort für Personen
ohne Standortrecht - dieselbe Regel wie im Abgabe-ZIP (Entscheid 1.8) und in der Galerie (_strips_location)."""
from __future__ import annotations

from types import SimpleNamespace

from fastapi import Response
from sqlalchemy import select

from app.api.routes import submission_assignments as routes
from app.models import StoredFile, SubmissionUpload, SubmissionUploadFile
from tests.factories import make_current_user
from tests.test_submission_box_consistency import _has_gps, _jpeg_with_gps, box  # noqa: F401  (Fixture)


def test_single_photo_download_has_no_location_for_people_without_location_right(db, box, monkeypatch):
    original = _jpeg_with_gps()
    assert _has_gps(original)
    store = SimpleNamespace(exists=lambda namespace, key: True, get_bytes=lambda namespace, key, **_: original)
    monkeypatch.setattr(routes, "get_object_store", lambda: store)
    monkeypatch.setattr(routes, "read_bytes_or_404", lambda namespace, key, **_: original)
    monkeypatch.setattr(routes, "object_response", lambda request, namespace, key, **kwargs: Response(content=original, media_type="image/jpeg"))

    upload = SubmissionUpload(assignment_id=box["assignment"].id, event_id=box["event"].id, status="submitted")
    db.add(upload)
    db.flush()
    photo = StoredFile(tenant_id=box["tenant"].id, original_name="gipfel.jpg", mime_type="image/jpeg", storage_path="abgabe/gipfel.jpg", scan_status="clean")
    db.add(photo)
    db.flush()
    db.add(SubmissionUploadFile(upload_id=upload.id, stored_file_id=photo.id, sort_index=0))
    db.flush()

    reader = make_current_user(box["tenant"].id, role="reader", permissions=frozenset({"submissions.read", "photos.read", "meetings.read"}))
    response = routes.get_submission_file_content(upload.public_id, photo.public_id, db=db, user=reader)
    assert not _has_gps(response.body), "Leser ohne Standortrecht bekommt das Foto mit GPS"

    admin = make_current_user(box["tenant"].id, role="admin")
    response = routes.get_submission_file_content(upload.public_id, photo.public_id, db=db, user=admin)
    assert _has_gps(response.body)


def test_submission_file_metadata_has_no_location_for_people_without_location_right(db, box, monkeypatch):
    upload = SubmissionUpload(assignment_id=box["assignment"].id, event_id=box["event"].id, status="submitted")
    db.add(upload)
    db.flush()
    photo = StoredFile(tenant_id=box["tenant"].id, original_name="gipfel.jpg", mime_type="image/jpeg", storage_path="abgabe/gipfel-meta.jpg", scan_status="clean")
    db.add(photo)
    db.flush()
    db.add(SubmissionUploadFile(upload_id=upload.id, stored_file_id=photo.id, sort_index=0))
    db.flush()
    gps = {"latitude": 46.5, "longitude": 7.9}
    monkeypatch.setattr(
        routes.file_service, "get_stored_file_metadata",
        lambda db, stored_file, root, tenant_id: SimpleNamespace(gps=gps, model_copy=lambda update: SimpleNamespace(gps=update["gps"])),
    )

    reader = make_current_user(box["tenant"].id, role="reader", permissions=frozenset({"submissions.read", "photos.read", "meetings.read"}))
    assert routes.get_submission_file_metadata(upload.public_id, photo.public_id, db=db, user=reader).gps is None

    admin = make_current_user(box["tenant"].id, role="admin")
    assert routes.get_submission_file_metadata(upload.public_id, photo.public_id, db=db, user=admin).gps == gps
