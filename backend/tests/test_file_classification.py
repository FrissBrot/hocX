"""Klassifizierung von Dateien, Bildern, Alben und Abgaben (1.16, Paket K5) mit Datenbank.

- Lesen: eigene Stufe der Datei (und ihres Abgabe-Auftrags) höchstens auf der Clearance - Einzelabruf
  (Vorschau, Download) und Übersicht mit derselben Regel; «vertraulich» nur mit MFA-Nachweis.
- Ändern: Hochstufen bis zur eigenen Clearance, Herabstufen mit Begründung (Step-up in der Route),
  Dateien mit Protokollbezug folgen dem Protokoll, Mehrfachauswahl, Album-Standard.
- Lücken aus K4: Partner-Alben, persönliche Abgabe-Links, Abgabebox (Datenbank-Policy).
"""
from __future__ import annotations

import uuid
from dataclasses import replace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import files as files_routes
from app.api.routes import submission_assignments as submission_routes
from app.models.entities import (
    PhotoAlbum,
    PhotoAlbumItem,
    PhotoAlbumTenantShare,
    ProtocolImage,
    StoredFile,
    SubmissionAccessToken,
)
from app.schemas.files import AlbumClassificationChange, ClassificationChange, FileBulkClassificationUpdate
from app.services import file_classification, photo_album_service, photo_album_share_service, protocol_classification
from app.services import submission_access_service
from app.services.access_service import AccessService
from app.services.context_visibility_service import readable_assignment_ids
from app.services.file_service import FileService
from app.services.submission_reviewer_service import visible_assignment_ids
from tests.document_support import submission_document
from tests.factories import (
    make_current_user,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_tenant,
)
from tests.test_share_link_routes import _isolated_storage_root, _make_file  # noqa: F401 - Fixture

CONFIDENTIAL = 2
INTERNAL = 1
access = AccessService()
service = FileService()


def _readable(db, user, stored: StoredFile) -> bool:
    try:
        access.ensure_can_read_stored_file(db, user, stored.id)
    except HTTPException as exc:
        assert exc.status_code == 404
        return False
    return True


def _listed(db, user) -> dict:
    items = service.list_tenant_files(
        db, user.current_tenant_id, limit=200,
        readable_assignment_ids=readable_assignment_ids(db, user), protocol_scope=access.protocol_read_scope(db, user),
    )
    return {item.id: item for item in items}


# ── Lesen ────────────────────────────────────────────────────────────────────


def test_confidential_photo_only_for_confidential_clearance_with_mfa(db):
    tenant = make_tenant(db)
    photo = _make_file(db, tenant.id, "geheim.png")
    photo.classification = CONFIDENTIAL
    plain = _make_file(db, tenant.id, "normal.png")
    db.flush()
    writer = make_current_user(tenant.id, role="writer")  # bis «intern»
    admin = make_current_user(tenant.id, role="admin")  # bis «vertraulich», MFA-Sitzung
    admin_without_mfa = replace(admin, mfa_verified=False)

    assert not _readable(db, writer, photo) and _readable(db, writer, plain)
    assert _readable(db, admin, photo)
    assert not _readable(db, admin_without_mfa, photo)

    listed = _listed(db, writer)
    assert plain.public_id in listed and photo.public_id not in listed
    admin_listed = _listed(db, admin)
    assert admin_listed[photo.public_id].classification == CONFIDENTIAL
    assert admin_listed[plain.public_id].classification == INTERNAL
    assert photo.public_id not in _listed(db, admin_without_mfa)


def test_abgabe_files_inherit_the_level_of_their_assignment(db):
    tenant = make_tenant(db)
    assignment, _upload, stored = submission_document(db, tenant.id, "bericht.pdf", b"%PDF-1.4 test")
    writer = make_current_user(tenant.id, role="writer")
    admin = make_current_user(tenant.id, role="admin")
    assert _readable(db, writer, stored)

    assignment.classification = CONFIDENTIAL
    db.flush()
    assert not _readable(db, writer, stored)
    assert _readable(db, admin, stored)
    assert assignment.id not in (visible_assignment_ids(db, writer) or set())
    assert visible_assignment_ids(db, admin) is None
    assert stored.public_id not in _listed(db, writer)
    with pytest.raises(HTTPException) as exc_info:
        submission_routes._get_assignment_or_404(db, assignment.public_id, writer)
    assert exc_info.value.status_code == 404


# ── Ändern ───────────────────────────────────────────────────────────────────


def test_raise_only_up_to_own_clearance_and_lower_needs_a_reason(db):
    tenant = make_tenant(db)
    photo = _make_file(db, tenant.id, "foto.png")
    writer = make_current_user(tenant.id, role="writer")
    admin = make_current_user(tenant.id, role="admin")

    with pytest.raises(HTTPException) as above:
        files_routes.put_stored_file_classification(photo.public_id, ClassificationChange(classification=CONFIDENTIAL), db, writer)
    assert above.value.status_code == 403 and above.value.detail["code"] == "classification_above_clearance"

    raised = files_routes.put_stored_file_classification(photo.public_id, ClassificationChange(classification=CONFIDENTIAL), db, admin)
    assert raised.classification == CONFIDENTIAL

    with pytest.raises(HTTPException) as no_reason:
        files_routes.put_stored_file_classification(photo.public_id, ClassificationChange(classification=INTERNAL), db, admin)
    assert no_reason.value.status_code == 422 and no_reason.value.detail["code"] == "classification_reason_required"
    with pytest.raises(HTTPException) as no_mfa:
        files_routes.put_stored_file_classification(
            photo.public_id, ClassificationChange(classification=INTERNAL, reason="Versehen"), db, replace(admin, mfa_verified=False),
        )
    assert no_mfa.value.status_code in (403, 404)

    lowered = files_routes.put_stored_file_classification(photo.public_id, ClassificationChange(classification=INTERNAL, reason="Versehen"), db, admin)
    assert lowered.classification == INTERNAL
    with pytest.raises(HTTPException) as public:
        files_routes.put_stored_file_classification(photo.public_id, ClassificationChange(classification=0), db, admin)
    assert public.value.status_code == 422


def test_bulk_change_skips_protocol_images_and_unknown_ids_are_404(db):
    tenant = make_tenant(db)
    admin = make_current_user(tenant.id, role="admin")
    first = _make_file(db, tenant.id, "a.png")
    second = _make_file(db, tenant.id, "b.png")
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="abgeschlossen")
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {}, element_type_code="image")
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=second.id, sort_index=0))
    db.flush()

    result = files_routes.bulk_file_classification(
        FileBulkClassificationUpdate(file_ids=[first.public_id, second.public_id], classification=CONFIDENTIAL), db, admin,
    )
    assert result.updated_ids == [first.public_id]
    assert result.skipped_ids == [second.public_id]
    db.refresh(second)
    assert second.classification == INTERNAL

    with pytest.raises(HTTPException) as exc_info:
        files_routes.bulk_file_classification(
            FileBulkClassificationUpdate(file_ids=[first.public_id, uuid.uuid4()], classification=CONFIDENTIAL), db, admin,
        )
    assert exc_info.value.status_code == 404


def test_confidential_image_raises_the_protocol_at_close(db):
    tenant = make_tenant(db)
    photo = _make_file(db, tenant.id, "bild.png")
    photo.classification = CONFIDENTIAL
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id)
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {}, element_type_code="image")
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=photo.id, sort_index=0))
    db.flush()

    assert protocol_classification.image_level(db, protocol.id) == CONFIDENTIAL
    protocol_classification.apply_at_close(db, protocol)
    assert protocol.classification_min == CONFIDENTIAL


# ── Alben ────────────────────────────────────────────────────────────────────


def _album(db, tenant_id: int, name: str = "Lager") -> PhotoAlbum:
    album = PhotoAlbum(tenant_id=tenant_id, name=name, kind="manual")
    db.add(album)
    db.flush()
    return album


def test_album_level_hides_the_album_and_is_the_standard_for_new_photos(db):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    admin = make_current_user(tenant.id, role="admin")
    album = _album(db, tenant.id)
    inside = _make_file(db, tenant.id, "drin.png")
    photo_album_service.add_items(db, album, [inside.public_id])
    db.commit()

    result = files_routes.put_album_classification(album.id, AlbumClassificationChange(classification=CONFIDENTIAL, apply_to_items=True), db, admin)
    assert result.classification == CONFIDENTIAL and result.raised_items == 1
    db.refresh(inside)
    assert inside.classification == CONFIDENTIAL

    later = _make_file(db, tenant.id, "spaeter.png")
    photo_album_service.add_items(db, album, [later.public_id])
    db.flush()
    db.refresh(later)
    assert later.classification == CONFIDENTIAL  # Album-Standard

    with pytest.raises(HTTPException) as hidden:
        files_routes._get_album(db, writer, album.id)
    assert hidden.value.status_code == 404
    assert album.id not in {entry.album.id for entry in photo_album_service.list_albums_with_stats(
        db, service, tenant.id, max_level=file_classification.app_cap(writer),
    )}
    assert files_routes._get_album(db, admin, album.id).id == album.id


def test_partner_never_sees_a_confidential_album_or_photo(db):
    owner, partner = make_tenant(db), make_tenant(db)
    album = _album(db, owner.id, "Gemeinsam")
    photo = _make_file(db, owner.id, "gemeinsam.png")
    db.add(PhotoAlbumItem(album_id=album.id, file_id=photo.public_id))
    db.add(PhotoAlbumTenantShare(album_id=album.id, tenant_id=partner.id, status="accepted"))
    db.flush()
    partner_admin = make_current_user(partner.id, role="admin")
    assert photo_album_share_service.get_accessible_album(db, album.id, partner.id) is not None
    assert _readable(db, partner_admin, photo)

    photo.classification = CONFIDENTIAL
    db.flush()
    assert not _readable(db, partner_admin, photo)

    album.classification = CONFIDENTIAL
    db.flush()
    assert photo_album_share_service.get_accessible_album(db, album.id, partner.id) is None
    assert album.id not in photo_album_share_service.accessible_album_ids_for_tenant(db, partner.id)
    other = make_tenant(db)
    with pytest.raises(photo_album_share_service.AlbumShareError):
        photo_album_share_service.invite(db, album, target_tenant_id=other.id, invited_by=None)


# ── Persönliche Abgabe-Links und Abgabebox ───────────────────────────────────


def test_personal_link_of_a_confidential_assignment_is_dead(db):
    tenant = make_tenant(db)
    assignment, _upload, stored = submission_document(db, tenant.id, "bericht.pdf", b"%PDF-1.4 test")
    assert submission_access_service.assignment_shareable(assignment)
    assert submission_access_service.shareable_file_ids(db, tenant.id, [stored.public_id]) == {stored.public_id}
    stored.classification = CONFIDENTIAL
    db.flush()
    assert submission_access_service.shareable_file_ids(db, tenant.id, [stored.public_id]) == set()
    assignment.classification = CONFIDENTIAL
    db.flush()
    assert not submission_access_service.assignment_shareable(assignment)
    assert SubmissionAccessToken  # Modell bleibt Teil der Registry (persönlicher Link)


@pytest.mark.owner_setup(reason="wechselt per SET SESSION AUTHORIZATION auf die Laufzeitrolle hocx_abgabebox")
def test_abgabebox_role_never_sees_a_confidential_assignment(db):
    from app.schemas.submission import SubmissionLinkCreate
    from app.services.submission_link_service import SubmissionLinkService

    tenant = make_tenant(db)
    link = SubmissionLinkService().create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=tenant.id)
    assignment, _upload, _stored = submission_document(db, tenant.id, "bericht.pdf", b"%PDF-1.4 test")
    db.flush()

    def visible() -> list[int]:
        connection = db.connection()
        connection.execute(text("SAVEPOINT k5_probe"))
        try:
            connection.execute(text("SET LOCAL SESSION AUTHORIZATION hocx_abgabebox"))
            connection.execute(text("SELECT set_config('app.abgabebox_link', :token, true)"), {"token": link.token})
            return list(connection.execute(text("SELECT id FROM public.submission_assignment WHERE id = :id"), {"id": assignment.id}).scalars())
        except DBAPIError as exc:  # pragma: no cover - Fehlerdiagnose
            raise AssertionError(str(exc.orig)) from exc
        finally:
            connection.execute(text("ROLLBACK TO SAVEPOINT k5_probe"))

    assert visible() == [assignment.id]
    assignment.classification = CONFIDENTIAL
    db.flush()
    assert visible() == []
    assert db.scalar(select(StoredFile.id).where(StoredFile.id == _stored.id)) is not None


def test_abgabe_file_routes_check_the_own_level_of_the_file(db):
    """Security-Review K5 (H1): Auftrag «intern», Datei selbst «vertraulich»."""
    tenant = make_tenant(db)
    assignment, upload, stored = submission_document(db, tenant.id, "bericht.pdf", b"%PDF-1.4 test")
    stored.classification = CONFIDENTIAL
    db.flush()
    writer = make_current_user(tenant.id, role="writer")
    admin = make_current_user(tenant.id, role="admin")

    with pytest.raises(HTTPException) as exc_info:
        submission_routes.get_submission_file_content(upload.public_id, stored.public_id, None, db, writer)
    assert exc_info.value.status_code == 404
    names = [file.id for element in submission_routes.list_elements(assignment.public_id, db, writer) for file in element.files]
    assert stored.public_id not in names
    admin_names = [file.id for element in submission_routes.list_elements(assignment.public_id, db, admin) for file in element.files]
    assert stored.public_id in admin_names


def test_trash_hides_files_above_the_clearance(db):
    from app.services import file_trash_service

    tenant = make_tenant(db)
    photo = _make_file(db, tenant.id, "geheim.png")
    photo.classification = CONFIDENTIAL
    db.flush()
    writer = make_current_user(tenant.id, role="writer")
    admin = make_current_user(tenant.id, role="admin")

    trashed, errors = file_trash_service.trash_files(db, writer, [photo.public_id])
    assert trashed == [] and errors == [file_trash_service.NOT_FOUND]
    trashed, _errors = file_trash_service.trash_files(db, admin, [photo.public_id])
    assert trashed == [photo.public_id]
    assert photo.public_id not in {entry.stored_file.public_id for entry in file_trash_service.list_trash(db, writer)}
    assert photo.public_id in {entry.stored_file.public_id for entry in file_trash_service.list_trash(db, admin)}


def test_pending_invitation_disappears_when_the_album_is_raised_to_confidential(db):
    """Bug-Bounty 1.16: eine offene Einladung nannte dem Partner den Namen eines danach
    hochgestuften Albums, und Annehmen begründete Freigabe und Trust."""
    from app.schemas.files import AlbumShareRespond

    owner, partner = make_tenant(db), make_tenant(db)
    album = _album(db, owner.id, "Disziplinarfall Meier")
    photo_album_share_service.invite(db, album, target_tenant_id=partner.id, invited_by=None)
    partner_admin = make_current_user(partner.id, role="admin")
    assert [row.album_name for row in files_routes.list_album_share_requests(db, partner_admin)] == ["Disziplinarfall Meier"]

    album.classification = CONFIDENTIAL
    db.flush()
    assert files_routes.list_album_share_requests(db, partner_admin) == []
    with pytest.raises(HTTPException) as refused:
        files_routes.respond_album_share(album.id, AlbumShareRespond(accept=True), db, partner_admin)
    assert refused.value.status_code == 404
    assert db.get(PhotoAlbumTenantShare, {"album_id": album.id, "tenant_id": partner.id}).status == "pending"
    # Ablehnen bleibt möglich, damit keine Einladung hängen bleibt
    files_routes.respond_album_share(album.id, AlbumShareRespond(accept=False), db, partner_admin)
    assert db.get(PhotoAlbumTenantShare, {"album_id": album.id, "tenant_id": partner.id}).status == "declined"


def test_abgabe_delete_routes_respect_the_own_level_of_the_file(db):
    """Auftrag «intern», Datei selbst «vertraulich». Wer Abgaben verwaltet,
    aber nur bis «intern» lesen darf, sieht die Datei weder im Lösch-Dialog noch löscht er sie."""
    tenant = make_tenant(db)
    assignment, upload, stored = submission_document(db, tenant.id, "geheim-bericht.pdf", b"%PDF-1.4 test")
    stored.classification = CONFIDENTIAL
    db.flush()
    manager = make_current_user(tenant.id, role="writer", permissions=frozenset({"submissions.manage", "submissions.read"}), max_classification=1)

    preview = submission_routes.preview_assignment_deletion(assignment.public_id, db, manager)
    assert stored.public_id not in [file.id for file in preview.files]

    with pytest.raises(HTTPException) as exc_info:
        submission_routes.delete_submission_file(upload.public_id, stored.public_id, db, manager)
    assert exc_info.value.status_code == 404
    assert db.scalar(select(StoredFile.id).where(StoredFile.id == stored.id)) is not None

    with pytest.raises(HTTPException) as exc_info:
        submission_routes.delete_submission_upload(upload.public_id, db, manager)
    assert exc_info.value.status_code == 404
    assert db.scalar(select(StoredFile.id).where(StoredFile.id == stored.id)) is not None

    with pytest.raises(HTTPException) as exc_info:
        submission_routes.delete_assignment(assignment.public_id, db, manager)
    assert exc_info.value.status_code == 404
    assert db.scalar(select(StoredFile.id).where(StoredFile.id == stored.id)) is not None

    # Mit voller Clearance bleibt alles beim Alten
    admin = make_current_user(tenant.id, role="admin")
    assert stored.public_id in [file.id for file in submission_routes.preview_assignment_deletion(assignment.public_id, db, admin).files]
