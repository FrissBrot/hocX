"""Abgabe-Bilder: Anzeigedatum automatisch aufs Termin-Datum (1.19 B++, Migration 2350).

Abgedeckt: Termin-Datum gesetzt / fehlt (Listenabgabe), mehrtägiger Termin, eigenes Datum im Termin,
Korrektur von Hand geht vor, vertraulicher Termin, Virenscan läuft noch, Rückgängig (einzeln und
gesammelt), Bestätigen, Aufnahmedatum schreiben (EXIF-Weg nur auf Aktion), EXIF unverändert,
fremder Mandant (404/nichts geändert), Rechte, Galerie-Datum/Überschrift und Bestand.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

import pytest
from fastapi import HTTPException

from app.api.routes import submission_assignments as routes
from app.models.entities import StoredFile, SubmissionAssignment, SubmissionDisplayDateNotice, SubmissionUpload, SubmissionUploadFile
from app.repositories.file_repository import StoredFileRepository
from app.schemas.submission import SubmissionDisplayDateNoticeAction
from app.services import submission_display_date_service as service
from app.services.capture_date import effective_capture
from tests.factories import make_app_user, make_current_user, make_event, make_list_definition, make_list_entry, make_tenant

CAMERA = datetime(2026, 6, 2, 10, 15, tzinfo=timezone.utc)  # Kamera-Datum weit vor dem Termin


def _events_assignment(db, tenant_id: int, title: str = "Bilder Scharanlass") -> SubmissionAssignment:
    assignment = SubmissionAssignment(
        tenant_id=tenant_id, title=title, public_slug=f"bpp-{uuid.uuid4().hex[:10]}", source_type="events", tag_filter="lager",
    )
    db.add(assignment)
    db.flush()
    return assignment


def _upload(db, assignment, *, event=None, list_entry=None) -> SubmissionUpload:
    upload = SubmissionUpload(
        assignment_id=assignment.id, event_id=event.id if event else None, list_entry_id=list_entry.id if list_entry else None,
        status="submitted", submitted_at=datetime.now(timezone.utc),
    )
    db.add(upload)
    db.flush()
    return upload


def _image(db, tenant_id, upload, *, exif=CAMERA, mime="image/jpeg", scan="clean", corrected=None) -> StoredFile:
    stored = StoredFile(
        tenant_id=tenant_id, original_name=f"{uuid.uuid4().hex[:6]}.jpg", mime_type=mime,
        storage_path=f"abgabebox/{uuid.uuid4().hex}.jpg", scan_status=scan, exif_taken_at=exif, capture_corrected_at=corrected,
    )
    db.add(stored)
    db.flush()
    count = db.query(SubmissionUploadFile).filter_by(upload_id=upload.id).count()
    db.add(SubmissionUploadFile(upload_id=upload.id, stored_file_id=stored.id, sort_index=count))
    db.flush()
    return stored


@pytest.fixture
def org(db):
    tenant = make_tenant(db)
    account = make_app_user(db, email=f"bpp-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id, role_code="admin")
    user = make_current_user(tenant.id, role="admin", user_id=account.id)
    assignment = _events_assignment(db, tenant.id)
    event = make_event(db, tenant.id, title="Waldtag", event_date=date(2026, 6, 14))
    db.commit()
    return {"tenant": tenant, "user": user, "assignment": assignment, "event": event}


def _notices(db, assignment):
    return db.query(SubmissionDisplayDateNotice).filter_by(assignment_id=assignment.id).all()


def test_sets_display_date_to_event_date_and_keeps_exif(db, org):
    upload = _upload(db, org["assignment"], event=org["event"])
    first, second = _image(db, org["tenant"].id, upload), _image(db, org["tenant"].id, upload, exif=None)
    db.commit()

    assert service.apply_pending(db, tenant_id=org["tenant"].id) == 2

    for stored in (first, second):
        db.refresh(stored)
        assert stored.display_date == date(2026, 6, 14)
        assert effective_capture(stored) == (date(2026, 6, 14), "display")
    # EXIF-Aufnahmedatum und Datei unverändert, keine Korrektur, kein Dateiabgleich
    assert first.exif_taken_at == CAMERA and first.capture_corrected_at is None and first.capture_file_state is None
    (notice,) = _notices(db, org["assignment"])
    assert (notice.status, notice.file_count, notice.target_date) == ("pending", 2, date(2026, 6, 14))
    assert notice.element_ref == f"event-{org['event'].public_id}"
    # Zweiter Lauf: nichts mehr offen
    assert service.apply_pending(db, tenant_id=org["tenant"].id) == 0


def test_no_event_date_means_nothing_changes(db, org):
    """Listenabgabe: kein Termin, kein Termin-Datum - kein Anzeigedatum, kein Hinweis."""
    definition = make_list_definition(db, org["tenant"].id)
    entry = make_list_entry(db, definition.id)
    assignment = SubmissionAssignment(
        tenant_id=org["tenant"].id, title="Liste", public_slug=f"bpp-l-{entry.id}", source_type="list", list_definition_id=definition.id,
    )
    db.add(assignment)
    db.flush()
    stored = _image(db, org["tenant"].id, _upload(db, assignment, list_entry=entry))
    db.commit()

    assert service.apply_pending(db, tenant_id=org["tenant"].id) == 0
    db.refresh(stored)
    assert stored.display_date is None and _notices(db, assignment) == []


def test_multi_day_event_keeps_photos_inside_and_moves_the_others(db, org):
    camp = make_event(db, org["tenant"].id, title="Pfingstlager", event_date=date(2026, 6, 12), event_end_date=date(2026, 6, 15))
    upload = _upload(db, org["assignment"], event=camp)
    inside = _image(db, org["tenant"].id, upload, exif=datetime(2026, 6, 14, 9, 0, tzinfo=timezone.utc))
    outside = _image(db, org["tenant"].id, upload, exif=datetime(2026, 6, 20, 9, 0, tzinfo=timezone.utc))
    db.commit()

    assert service.apply_pending(db, tenant_id=org["tenant"].id) == 1
    db.refresh(inside)
    db.refresh(outside)
    assert inside.display_date is None
    assert outside.display_date == date(2026, 6, 12)


def test_manual_correction_pending_scan_video_and_document_are_left_alone(db, org):
    upload = _upload(db, org["assignment"], event=org["event"])
    corrected = _image(db, org["tenant"].id, upload, corrected=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc))
    scanning = _image(db, org["tenant"].id, upload, scan="pending")
    document = _image(db, org["tenant"].id, upload, mime="application/pdf")
    db.commit()

    assert service.apply_pending(db, tenant_id=org["tenant"].id) == 0
    for stored in (corrected, scanning, document):
        db.refresh(stored)
        assert stored.display_date is None
    # Scan läuft noch: bleibt offen und kommt nach «clean» dran
    scanning.scan_status = "clean"
    db.commit()
    assert service.apply_pending(db, tenant_id=org["tenant"].id) == 1


def test_confidential_event_never_sets_a_display_date(db, org):
    secret = make_event(db, org["tenant"].id, title="Geheimsitzung", event_date=date(2026, 6, 30))
    secret.classification = 2
    db.flush()
    stored = _image(db, org["tenant"].id, _upload(db, org["assignment"], event=secret))
    db.commit()

    assert service.apply_pending(db, tenant_id=org["tenant"].id) == 0
    db.refresh(stored)
    assert stored.display_date is None


def test_undo_restores_the_own_date_and_blocks_later_files(db, org):
    upload = _upload(db, org["assignment"], event=org["event"])
    stored = _image(db, org["tenant"].id, upload)
    db.commit()
    service.apply_pending(db, tenant_id=org["tenant"].id)
    (notice,) = _notices(db, org["assignment"])

    result = routes.undo_display_date_notices(
        org["assignment"].public_id, SubmissionDisplayDateNoticeAction(notice_ids=[notice.public_id]), db=db, user=org["user"],
    )
    assert (result.updated, result.files) == (1, 1)
    db.refresh(stored)
    db.refresh(notice)
    assert stored.display_date is None and effective_capture(stored) == (CAMERA.date(), "exif")
    assert notice.status == "undone" and notice.decided_by == org["user"].user_id

    # Später fertig geprüfte Datei derselben Einreichung bekommt kein Anzeigedatum mehr
    late = _image(db, org["tenant"].id, upload)
    db.commit()
    assert service.apply_pending(db, tenant_id=org["tenant"].id) == 0
    db.refresh(late)
    assert late.display_date is None

    # Erledigt: nochmals «Rückgängig»/«Bestätigen» ändert nichts
    again = routes.confirm_display_date_notices(
        org["assignment"].public_id, SubmissionDisplayDateNoticeAction(notice_ids=[notice.public_id]), db=db, user=org["user"],
    )
    assert again.updated == 0


def test_bulk_confirm_and_undo_several_uploads(db, org):
    uploads = [_upload(db, org["assignment"], event=org["event"]) for _ in range(3)]
    files = [_image(db, org["tenant"].id, upload) for upload in uploads for _ in range(2)]
    db.commit()
    assert service.apply_pending(db, tenant_id=org["tenant"].id) == 6
    notices = _notices(db, org["assignment"])
    assert len(notices) == 3

    result = routes.undo_display_date_notices(
        org["assignment"].public_id, SubmissionDisplayDateNoticeAction(notice_ids=[n.public_id for n in notices[:2]]), db=db, user=org["user"],
    )
    assert (result.updated, result.files) == (2, 4)
    confirmed = routes.confirm_display_date_notices(
        org["assignment"].public_id, SubmissionDisplayDateNoticeAction(notice_ids=[n.public_id for n in notices]), db=db, user=org["user"],
    )
    assert confirmed.updated == 1
    for stored in files:
        db.refresh(stored)
    assert sum(1 for stored in files if stored.display_date is not None) == 2

    listing = routes.get_display_date_notices(org["assignment"].public_id, element_ref=None, db=db, user=org["user"])
    assert {n.status for n in listing.notices} == {"undone", "confirmed"}
    assert listing.can_manage and listing.can_write_capture
    assert all(n.decided_by_name for n in listing.notices)


def test_write_capture_sets_the_correction_only_on_request(db, org):
    upload = _upload(db, org["assignment"], event=org["event"])
    stored = _image(db, org["tenant"].id, upload)
    db.commit()
    service.apply_pending(db, tenant_id=org["tenant"].id)
    (notice,) = _notices(db, org["assignment"])
    db.refresh(stored)
    assert stored.capture_corrected_at is None  # Standard: nur weich

    result = routes.write_capture_display_date_notices(
        org["assignment"].public_id, SubmissionDisplayDateNoticeAction(notice_ids=[notice.public_id]), db=db, user=org["user"],
    )
    assert (result.updated, result.files, result.failed) == (1, 1, 0)
    db.refresh(stored)
    db.refresh(notice)
    assert stored.capture_corrected_at is not None and stored.capture_corrected_at.date() == date(2026, 6, 14)
    assert stored.exif_taken_at == CAMERA  # «ursprünglich» bleibt gespeichert, Rückweg über die Korrektur
    assert stored.capture_file_state == "pending"  # Datei folgt über capture_date_file_sync
    assert notice.status == "capture_written"


def test_permissions_and_foreign_tenant(db, org):
    upload = _upload(db, org["assignment"], event=org["event"])
    stored = _image(db, org["tenant"].id, upload)
    db.commit()
    service.apply_pending(db, tenant_id=org["tenant"].id)
    (notice,) = _notices(db, org["assignment"])
    action = SubmissionDisplayDateNoticeAction(notice_ids=[notice.public_id])

    # Lesen ohne Verwaltung: Hinweis sichtbar, keine Aktionen
    reader = make_current_user(org["tenant"].id, role="admin", user_id=org["user"].user_id,
                               permissions=frozenset({"submissions.read"}))
    listing = routes.get_display_date_notices(org["assignment"].public_id, element_ref=None, db=db, user=reader)
    assert len(listing.notices) == 1 and not listing.can_manage and not listing.can_write_capture
    with pytest.raises(HTTPException) as denied:
        routes.undo_display_date_notices(org["assignment"].public_id, action, db=db, user=reader)
    assert denied.value.status_code == 403

    # Fremder Mandant: Abgabe wie unbekannt (404), nichts geändert
    other = make_tenant(db)
    stranger_account = make_app_user(db, email=f"bpp-x-{uuid.uuid4().hex[:8]}@example.com", tenant_id=other.id, role_code="admin")
    stranger = make_current_user(other.id, role="admin", user_id=stranger_account.id)
    for call in (routes.undo_display_date_notices, routes.confirm_display_date_notices, routes.write_capture_display_date_notices):
        with pytest.raises(HTTPException) as missing:
            call(org["assignment"].public_id, action, db=db, user=stranger)
        assert missing.value.status_code == 404
    # Fremde Hinweis-ID in der eigenen Abgabe: ebenfalls 404
    own_assignment = _events_assignment(db, other.id)
    db.commit()
    with pytest.raises(HTTPException) as foreign:
        routes.undo_display_date_notices(own_assignment.public_id, action, db=db, user=stranger)
    assert foreign.value.status_code == 404
    db.refresh(stored)
    db.refresh(notice)
    assert stored.display_date == date(2026, 6, 14) and notice.status == "pending"


def test_gallery_uses_display_date_and_day_heading_with_event(db, org):
    upload = _upload(db, org["assignment"], event=org["event"])
    stored = _image(db, org["tenant"].id, upload)
    db.commit()
    service.apply_pending(db, tenant_id=org["tenant"].id)

    rows = StoredFileRepository().list_tenant_files(db, org["tenant"].id, only_images=True, limit=50)
    row = next(item for item in rows if item.id == stored.id)
    assert row.group_date == date(2026, 6, 14) and row.date_source == "display"
    assert row.context_label == "Waldtag · Bilder Scharanlass"
    assert row.ref_date == date(2026, 6, 14)


def test_day_heading_by_date_match_for_list_submission_and_never_confidential(db, org):
    """Abgabe ohne Termin: Termin über das Aufnahmedatum wie bei direkt hochgeladenen Fotos; ein
    vertraulicher Termin erscheint nie."""
    definition = make_list_definition(db, org["tenant"].id)
    entry = make_list_entry(db, definition.id)
    assignment = SubmissionAssignment(
        tenant_id=org["tenant"].id, title="Fotos Liste", public_slug=f"bpp-m-{entry.id}", source_type="list", list_definition_id=definition.id,
    )
    db.add(assignment)
    db.flush()
    make_event(db, org["tenant"].id, title="Schneetag", event_date=CAMERA.date())
    secret = make_event(db, org["tenant"].id, title="Geheim", event_date=date(2026, 7, 1))
    secret.classification = 2
    upload = _upload(db, assignment, list_entry=entry)
    matched = _image(db, org["tenant"].id, upload)
    hidden = _image(db, org["tenant"].id, upload, exif=datetime(2026, 7, 1, 8, 0, tzinfo=timezone.utc))
    db.commit()

    rows = {row.id: row for row in StoredFileRepository().list_tenant_files(db, org["tenant"].id, only_images=True, limit=50)}
    assert rows[matched.id].context_label == "Schneetag · Fotos Liste"
    assert rows[hidden.id].context_label == "Fotos Liste" and rows[hidden.id].ref_date is None


def test_confidential_own_event_is_not_used_as_heading(db, org):
    secret = make_event(db, org["tenant"].id, title="Geheimsitzung", event_date=CAMERA.date())
    secret.classification = 2
    stored = _image(db, org["tenant"].id, _upload(db, org["assignment"], event=secret))
    db.commit()
    rows = {row.id: row for row in StoredFileRepository().list_tenant_files(db, org["tenant"].id, only_images=True, limit=50)}
    assert rows[stored.id].context_label == "Bilder Scharanlass"
    assert "Geheim" not in (rows[stored.id].context_label or "")


def test_existing_files_are_handled_after_the_update(db, org):
    """Bestand: Zeilen von vor 2350 haben display_date_checked_at NULL - der Lauf holt sie nach."""
    upload = _upload(db, org["assignment"], event=org["event"])
    stored = _image(db, org["tenant"].id, upload)
    row = db.query(SubmissionUploadFile).filter_by(stored_file_id=stored.id).one()
    row.album_synced_at = datetime(2026, 1, 1, tzinfo=timezone.utc)  # früher schon in Alben einsortiert
    db.commit()
    assert row.display_date_checked_at is None
    assert service.apply_pending(db, tenant_id=org["tenant"].id, batch=1) == 1
    db.refresh(stored)
    assert stored.display_date == date(2026, 6, 14)


def test_future_event_is_not_used(db, org):
    """Bilder, die vor dem Termin eingehen, stammen nicht von ihm; ein künftiges Datum ist kein Aufnahmedatum."""
    future = make_event(db, org["tenant"].id, title="Herbstlager", event_date=date(2099, 10, 1))
    stored = _image(db, org["tenant"].id, _upload(db, org["assignment"], event=future))
    db.commit()
    assert service.apply_pending(db, tenant_id=org["tenant"].id) == 0
    db.refresh(stored)
    assert stored.display_date is None


def test_undo_and_count_never_touch_images_above_clearance(db, org):
    """K5: «Rückgängig» ändert nur sichtbare Bilder, die Zählung verrät keine verborgenen."""
    upload = _upload(db, org["assignment"], event=org["event"])
    visible = _image(db, org["tenant"].id, upload)
    hidden = _image(db, org["tenant"].id, upload)
    hidden.classification = 2
    db.commit()
    service.apply_pending(db, tenant_id=org["tenant"].id)
    (notice,) = _notices(db, org["assignment"])
    internal = make_current_user(org["tenant"].id, user_id=org["user"].user_id,
                                 permissions=frozenset({"submissions.read", "submissions.manage"}))

    listing = routes.get_display_date_notices(org["assignment"].public_id, element_ref=None, db=db, user=internal)
    assert [n.file_count for n in listing.notices] == [1]
    result = routes.undo_display_date_notices(
        org["assignment"].public_id, SubmissionDisplayDateNoticeAction(notice_ids=[notice.public_id]), db=db, user=internal,
    )
    assert result.files == 1
    db.refresh(visible)
    db.refresh(hidden)
    db.refresh(notice)
    assert visible.display_date is None and hidden.display_date == date(2026, 6, 14)
    assert notice.status == "pending"  # bleibt für eine Person mit höherer Stufe offen
    assert routes.get_display_date_notices(org["assignment"].public_id, element_ref=None, db=db, user=internal).notices == []
