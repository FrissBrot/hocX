"""Sammelaktion «Zuordnen» im Upload-Verlauf (1.12, POST /files/bulk-assign-target).

Seit 1.12 fehlt die Bezugswahl im Galerie-Upload-Dialog; Fotos eines Vorgangs ordnet man danach
einem Abgabe-Element oder einem Zyklus zu. Geprüft:
- Zyklus: Album der Periode nach Aufnahmedatum wird angelegt, beim zweiten Aufruf wiederverwendet.
- Abgabe-Element: Element- und Abgabe-Album angelegt, Fotos zählen fürs Element, idempotent.
- Mandantentrennung: fremde Dateien wie unbekannte (not_found_ids), fremde/unbekannte Ziele 404.
- Rechte: photos.manage, für ein Abgabe-Element zusätzlich submissions.manage.
- Parallel: zwei gleichzeitige Aufrufe legen dasselbe Auto-Album nur einmal an.
"""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import delete, func, select, text
from sqlalchemy.orm import Session

from app.api.routes import files as files_routes
from app.api.routes import submission_assignments as assignment_routes
from app.core.db import engine
from app.models import GalleryImage, StoredFile, SubmissionAssignment, Tenant
from app.models.entities import CycleConfig, PhotoAlbum, PhotoAlbumItem
from app.schemas.files import FileBulkAssignTarget
from app.schemas.submission import SubmissionAssignmentCreate, SubmissionAssignmentUpdate, SubmissionLinkCreate, SubmissionManualElementWrite
from app.services import photo_album_service
from app.services.submission_link_service import SubmissionLinkService
from tests.factories import make_current_user, make_cycle_config, make_tenant


def _photo(db, tenant_id: int, name: str, taken: datetime | None = None) -> StoredFile:
    stored = StoredFile(
        tenant_id=tenant_id, original_name=name, mime_type="image/jpeg", storage_path=f"main/{uuid.uuid4().hex}.jpg",
        scan_status="clean", exif_taken_at=taken,
    )
    db.add(stored)
    db.flush()
    db.add(GalleryImage(tenant_id=tenant_id, stored_file_id=stored.id))
    db.flush()
    return stored


def _albums(db, tenant_id: int, kind: str) -> list[PhotoAlbum]:
    return list(db.scalars(select(PhotoAlbum).where(PhotoAlbum.tenant_id == tenant_id, PhotoAlbum.kind == kind).order_by(PhotoAlbum.cycle_year)))


def _items(db, album: PhotoAlbum) -> set[uuid.UUID]:
    return set(db.scalars(select(PhotoAlbumItem.file_id).where(PhotoAlbumItem.album_id == album.id)))


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Zuordnen")
    other = make_tenant(db, "Fremd")
    return {"tenant": tenant, "other": other, "user": make_current_user(tenant.id, role="admin")}


def _single_assignment(db, org) -> tuple[SubmissionAssignment, str]:
    link = SubmissionLinkService().create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=org["tenant"].id)
    read = assignment_routes.create_assignment(
        SubmissionAssignmentCreate(
            title="Lager", public_slug=f"lager-{uuid.uuid4().hex[:6]}", source_type="manual", link_ids=[link.id],
            manual_elements=[SubmissionManualElementWrite(name="Fotos")],
        ),
        db=db,
        user=org["user"],
    )
    assignment = db.scalar(select(SubmissionAssignment).where(SubmissionAssignment.public_id == read.id))
    return assignment, read.manual_elements[0].element_ref


def test_cycle_target_creates_period_albums_by_capture_date_and_reuses_them(db, org):
    tenant_id = org["tenant"].id
    config = make_cycle_config(db, tenant_id, name="Jahr", reset_month=12, reset_day=31)
    first = _photo(db, tenant_id, "a.jpg", datetime(2025, 6, 1, 12))
    second = _photo(db, tenant_id, "b.jpg", datetime(2026, 3, 1, 12))
    assert _albums(db, tenant_id, "cycle") == []

    payload = FileBulkAssignTarget(file_ids=[first.public_id, second.public_id], cycle_config_id=config.public_id)
    result = files_routes.bulk_assign_target(payload, db=db, user=org["user"])
    assert set(result.updated_ids) == {first.public_id, second.public_id} and result.not_found_ids == []
    albums = _albums(db, tenant_id, "cycle")
    assert [album.cycle_year for album in albums] == [2025, 2026]
    assert _items(db, albums[0]) == {first.public_id} and _items(db, albums[1]) == {second.public_id}

    # Erneut: dieselben Alben, keine doppelten Einträge.
    files_routes.bulk_assign_target(payload, db=db, user=org["user"])
    again = _albums(db, tenant_id, "cycle")
    assert [album.id for album in again] == [album.id for album in albums]
    assert db.scalar(select(func.count()).select_from(PhotoAlbumItem).where(PhotoAlbumItem.album_id.in_([a.id for a in again]))) == 2


def test_submission_element_target_creates_albums_and_counts_for_the_element(db, org):
    tenant_id = org["tenant"].id
    assignment, element_ref = _single_assignment(db, org)
    photo = _photo(db, tenant_id, "c.jpg")
    payload = FileBulkAssignTarget(file_ids=[photo.public_id], submission_assignment_id=assignment.public_id, submission_element_ref=element_ref)

    result = files_routes.bulk_assign_target(payload, db=db, user=org["user"])
    assert result.updated_ids == [photo.public_id]
    element_albums = _albums(db, tenant_id, "submission_element")
    assert len(element_albums) == 1 and _items(db, element_albums[0]) == {photo.public_id}
    assert len(_albums(db, tenant_id, "submission")) == 1
    gallery = db.scalar(select(GalleryImage).where(GalleryImage.stored_file_id == photo.id))
    assert (gallery.submission_assignment_id, gallery.submission_element_ref) == (assignment.id, element_ref)

    files_routes.bulk_assign_target(payload, db=db, user=org["user"])
    assert [album.id for album in _albums(db, tenant_id, "submission_element")] == [element_albums[0].id]


def test_foreign_and_unknown_files_are_not_found_alike(db, org):
    tenant_id = org["tenant"].id
    config = make_cycle_config(db, tenant_id)
    own = _photo(db, tenant_id, "own.jpg")
    foreign = _photo(db, org["other"].id, "foreign.jpg")
    unknown = uuid.uuid4()
    result = files_routes.bulk_assign_target(
        FileBulkAssignTarget(file_ids=[own.public_id, foreign.public_id, unknown], cycle_config_id=config.public_id), db=db, user=org["user"]
    )
    assert result.updated_ids == [own.public_id]
    assert result.not_found_ids == [foreign.public_id, unknown]
    # Fremdes Foto landet in keinem Album
    assert not db.scalar(select(func.count()).select_from(PhotoAlbumItem).where(PhotoAlbumItem.file_id == foreign.public_id))


def test_foreign_or_unknown_targets_give_the_same_404(db, org):
    tenant_id = org["tenant"].id
    photo = _photo(db, tenant_id, "d.jpg")
    foreign_config = make_cycle_config(db, org["other"].id)
    for target in (foreign_config.public_id, uuid.uuid4()):
        with pytest.raises(HTTPException) as excinfo:
            files_routes.bulk_assign_target(FileBulkAssignTarget(file_ids=[photo.public_id], cycle_config_id=target), db=db, user=org["user"])
        assert excinfo.value.status_code == 404 and excinfo.value.detail == "Zyklus nicht gefunden"


def test_rights_photos_manage_and_for_elements_submissions_manage(db, org):
    tenant_id = org["tenant"].id
    config = make_cycle_config(db, tenant_id)
    assignment, element_ref = _single_assignment(db, org)
    photo = _photo(db, tenant_id, "e.jpg")
    reader = make_current_user(tenant_id, permissions=frozenset({"photos.read"}))
    with pytest.raises(HTTPException) as excinfo:
        files_routes.bulk_assign_target(FileBulkAssignTarget(file_ids=[photo.public_id], cycle_config_id=config.public_id), db=db, user=reader)
    assert excinfo.value.status_code == 403

    photo_writer = make_current_user(tenant_id, permissions=frozenset({"photos.read", "photos.manage"}))
    with pytest.raises(HTTPException) as excinfo:
        files_routes.bulk_assign_target(
            FileBulkAssignTarget(file_ids=[photo.public_id], submission_assignment_id=assignment.public_id, submission_element_ref=element_ref),
            db=db,
            user=photo_writer,
        )
    assert excinfo.value.status_code == 403
    assert _albums(db, tenant_id, "submission_element") == []


def test_payload_needs_exactly_one_target_and_limits_the_list():
    with pytest.raises(ValidationError):
        FileBulkAssignTarget(file_ids=[uuid.uuid4()])
    with pytest.raises(ValidationError):
        FileBulkAssignTarget(file_ids=[uuid.uuid4()], cycle_config_id=uuid.uuid4(), submission_assignment_id=uuid.uuid4(), submission_element_ref="manual")
    with pytest.raises(ValidationError):
        FileBulkAssignTarget(file_ids=[uuid.uuid4()], submission_assignment_id=uuid.uuid4())
    with pytest.raises(ValidationError):
        FileBulkAssignTarget(file_ids=[uuid.uuid4() for _ in range(201)], cycle_config_id=uuid.uuid4())


@pytest.mark.serial
def test_parallel_calls_create_the_auto_album_only_once():
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Zuordnen parallel")
        config = CycleConfig(tenant_id=tenant.id, name="Jahr", reset_month=12, reset_day=31)
        setup.add(config)
        setup.commit()
        tenant_id, config_id = tenant.id, config.id

    def create() -> str:
        with Session(engine) as db:
            try:
                cycle_config = db.get(CycleConfig, config_id)
                album = photo_album_service.get_or_create_cycle_album(db, tenant_id=tenant_id, cycle_config=cycle_config, cycle_year=2026)
                db.commit()
                return str(album.public_id if hasattr(album, "public_id") else album.id)
            except Exception as exc:  # Befund festhalten
                db.rollback()
                return type(exc).__name__

    try:
        with ThreadPoolExecutor(4) as pool:
            outcomes = list(pool.map(lambda _: create(), range(4)))
        with Session(engine) as check:
            count = check.scalar(select(func.count()).select_from(PhotoAlbum).where(PhotoAlbum.tenant_id == tenant_id, PhotoAlbum.kind == "cycle"))
        assert count == 1
        assert len(set(outcomes)) == 1, outcomes
    finally:
        with Session(engine) as cleanup:
            cleanup.execute(delete(PhotoAlbum).where(PhotoAlbum.tenant_id == tenant_id))
            cleanup.execute(delete(CycleConfig).where(CycleConfig.tenant_id == tenant_id))
            cleanup.execute(delete(Tenant).where(Tenant.id == tenant_id))
            cleanup.commit()


def test_blocked_photos_never_land_in_an_album(db, org):
    tenant_id = org["tenant"].id
    config = make_cycle_config(db, tenant_id)
    infected = _photo(db, tenant_id, "virus.jpg")
    infected.scan_status = "infected"
    db.flush()
    result = files_routes.bulk_assign_target(FileBulkAssignTarget(file_ids=[infected.public_id], cycle_config_id=config.public_id), db=db, user=org["user"])
    assert result.updated_ids == [] and result.not_found_ids == [infected.public_id]
    assert _albums(db, tenant_id, "cycle") == []


def test_element_ref_in_another_spelling_is_stored_canonically(db, org):
    tenant_id = org["tenant"].id
    assignment, _ = _single_assignment(db, org)
    # Zweites Element mit UUID-Referenz («manual-<uuid>»), in Grossbuchstaben angefragt
    read = assignment_routes.patch_assignment(
        assignment.public_id,
        SubmissionAssignmentUpdate(manual_elements=[SubmissionManualElementWrite(name="Fotos"), SubmissionManualElementWrite(name="Videos")]),
        db=db,
        user=org["user"],
    )
    canonical = read.manual_elements[1].element_ref
    shouting = canonical.split("-", 1)[0] + "-" + canonical.split("-", 1)[1].upper()
    photo = _photo(db, tenant_id, "f.jpg")
    files_routes.bulk_assign_target(
        FileBulkAssignTarget(file_ids=[photo.public_id], submission_assignment_id=assignment.public_id, submission_element_ref=shouting), db=db, user=org["user"]
    )
    gallery = db.scalar(select(GalleryImage).where(GalleryImage.stored_file_id == photo.id))
    assert gallery.submission_element_ref == canonical
    assert [album.submission_element_ref for album in _albums(db, tenant_id, "submission_element")] == [canonical]


def test_element_file_rules_apply_like_on_upload(db, org):
    tenant_id = org["tenant"].id
    assignment, element_ref = _single_assignment(db, org)
    assignment.allowed_file_types = ["pdf"]
    db.flush()
    photo = _photo(db, tenant_id, "g.jpg")
    with pytest.raises(HTTPException) as excinfo:
        files_routes.bulk_assign_target(
            FileBulkAssignTarget(file_ids=[photo.public_id], submission_assignment_id=assignment.public_id, submission_element_ref=element_ref), db=db, user=org["user"]
        )
    assert excinfo.value.status_code == 400 and "nicht erlaubt" in excinfo.value.detail
    assert _albums(db, tenant_id, "submission_element") == []


def _two_element_assignment(db, org) -> tuple[SubmissionAssignment, str, str]:
    link = SubmissionLinkService().create_link(db, SubmissionLinkCreate(name="Leitende"), tenant_id=org["tenant"].id)
    read = assignment_routes.create_assignment(
        SubmissionAssignmentCreate(
            title="Herbstlager", public_slug=f"hela-{uuid.uuid4().hex[:6]}", source_type="manual", link_ids=[link.id],
            manual_elements=[SubmissionManualElementWrite(name="Tag 1"), SubmissionManualElementWrite(name="Tag 2")],
        ),
        db=db,
        user=org["user"],
    )
    assignment = db.scalar(select(SubmissionAssignment).where(SubmissionAssignment.public_id == read.id))
    return assignment, read.manual_elements[0].element_ref, read.manual_elements[1].element_ref


def _manual_album(db, tenant_id: int, name: str, file_ids: list[uuid.UUID]) -> PhotoAlbum:
    album = PhotoAlbum(tenant_id=tenant_id, name=name, kind="manual")
    db.add(album)
    db.flush()
    photo_album_service.add_items(db, album, file_ids, manual=True)
    db.flush()
    return album


def test_element_to_element_moves_the_photo_and_keeps_manual_albums(db, org):
    """Nutzer-Entscheid 03.12.2026: Abgabe-Element → anderes Element verschiebt - das Foto verlässt
    das Auto-Album des bisherigen Elements (und bei einer anderen Abgabe deren Abgabe-Album),
    die Element-Verknüpfung zeigt aufs neue Element, manuelle Alben bleiben, Audit nennt die Zahl."""
    tenant_id = org["tenant"].id
    assignment, first_ref, second_ref = _two_element_assignment(db, org)
    other_assignment, other_ref = _single_assignment(db, org)
    photo = _photo(db, tenant_id, "move.jpg")
    stay = _photo(db, tenant_id, "stay.jpg")
    first = FileBulkAssignTarget(file_ids=[photo.public_id, stay.public_id], submission_assignment_id=assignment.public_id, submission_element_ref=first_ref)
    files_routes.bulk_assign_target(first, db=db, user=org["user"])
    manual = _manual_album(db, tenant_id, "Beste Bilder", [photo.public_id])

    # Gleiche Abgabe, anderes Element
    files_routes.bulk_assign_target(
        FileBulkAssignTarget(file_ids=[photo.public_id], submission_assignment_id=assignment.public_id, submission_element_ref=second_ref),
        db=db, user=org["user"],
    )
    by_ref = {album.submission_element_ref: album for album in _albums(db, tenant_id, "submission_element")}
    assert _items(db, by_ref[first_ref]) == {stay.public_id}
    assert _items(db, by_ref[second_ref]) == {photo.public_id}
    submission_album = next(a for a in _albums(db, tenant_id, "submission") if a.submission_assignment_id == assignment.id)
    assert _items(db, submission_album) == {photo.public_id, stay.public_id}
    gallery = db.scalar(select(GalleryImage).where(GalleryImage.stored_file_id == photo.id))
    assert (gallery.submission_assignment_id, gallery.submission_element_ref) == (assignment.id, second_ref)

    # Andere Abgabe: auch aus dem Abgabe-Album der bisherigen Abgabe heraus
    files_routes.bulk_assign_target(
        FileBulkAssignTarget(file_ids=[photo.public_id], submission_assignment_id=other_assignment.public_id, submission_element_ref=other_ref),
        db=db, user=org["user"],
    )
    db.expire_all()
    assert _items(db, by_ref[second_ref]) == set()
    assert _items(db, submission_album) == {stay.public_id}
    assert _items(db, manual) == {photo.public_id}
    last = db.scalar(text(
        "SELECT details_json FROM audit_log WHERE action = 'photo.target_assigned' AND tenant_id = :t ORDER BY id DESC LIMIT 1"
    ), {"t": tenant_id})
    assert last["moved"] == 1 and last["removed_from_albums"] == 2


def test_cycle_reassignment_leaves_the_previous_period_album(db, org):
    tenant_id = org["tenant"].id
    old = make_cycle_config(db, tenant_id, name="Alt", reset_month=12, reset_day=31)
    new = make_cycle_config(db, tenant_id, name="Neu", reset_month=12, reset_day=31)
    photo = _photo(db, tenant_id, "f.jpg", datetime(2026, 3, 1, 12))
    files_routes.bulk_assign_target(FileBulkAssignTarget(file_ids=[photo.public_id], cycle_config_id=old.public_id), db=db, user=org["user"])
    manual = _manual_album(db, tenant_id, "Auswahl", [photo.public_id])
    files_routes.bulk_assign_target(FileBulkAssignTarget(file_ids=[photo.public_id], cycle_config_id=new.public_id), db=db, user=org["user"])
    albums = {album.cycle_config_id: album for album in _albums(db, tenant_id, "cycle")}
    assert _items(db, albums[old.id]) == set()
    assert _items(db, albums[new.id]) == {photo.public_id}
    assert _items(db, manual) == {photo.public_id}


def test_moving_between_elements_still_needs_submissions_manage(db, org):
    tenant_id = org["tenant"].id
    assignment, first_ref, second_ref = _two_element_assignment(db, org)
    photo = _photo(db, tenant_id, "g.jpg")
    files_routes.bulk_assign_target(
        FileBulkAssignTarget(file_ids=[photo.public_id], submission_assignment_id=assignment.public_id, submission_element_ref=first_ref),
        db=db, user=org["user"],
    )
    photo_writer = make_current_user(tenant_id, permissions=frozenset({"photos.read", "photos.manage"}))
    with pytest.raises(HTTPException) as excinfo:
        files_routes.bulk_assign_target(
            FileBulkAssignTarget(file_ids=[photo.public_id], submission_assignment_id=assignment.public_id, submission_element_ref=second_ref),
            db=db, user=photo_writer,
        )
    assert excinfo.value.status_code == 403
    first_album = next(a for a in _albums(db, tenant_id, "submission_element") if a.submission_element_ref == first_ref)
    assert _items(db, first_album) == {photo.public_id}
