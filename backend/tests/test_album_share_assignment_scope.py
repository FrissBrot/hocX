"""Album mit einem anderen Mandanten teilen: Reichweite «nur zugewiesene» (Abgabe-Aufträge).

Der öffentliche Album-Link prüft sie (``test_album_link_respects_the_assignment_scope_of_the_creator``,
1.5.2): ein Konto, das die Dateien eines Auftrags nicht sehen darf, kann das Album nicht per Link
weitergeben. Die Einladung eines Partner-Mandanten gibt dieselben Fotos weiter (Freigabe gilt für das
Album als Ganzes) und muss dieselbe Grenze einhalten.
"""

from __future__ import annotations

import dataclasses

import pytest
from fastapi import HTTPException

from app.api.routes import files as files_routes
from app.core.config import settings
from app.models.entities import PhotoAlbum, PhotoAlbumItem, PhotoAlbumTenantShare
from app.schemas.files import AlbumShareCreate
from app.services import context_visibility_service
from tests.factories import make_current_user, make_tenant
from tests.test_share_link_routes import _make_submission_photo


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "storage" / "uploads"))


def _setup(db, monkeypatch):
    tenant = make_tenant(db)
    partner = make_tenant(db, "Partner")
    writer = make_current_user(tenant.id, role="writer")
    scoped = dataclasses.replace(writer, user_id=3, permissions=frozenset({"photos.read", "photos.manage", "submissions.read"}))
    assignment, photo = _make_submission_photo(db, tenant.id)
    submission_album = PhotoAlbum(tenant_id=tenant.id, name="Abgabe", kind="submission", submission_assignment_id=assignment.id)
    mixed_album = PhotoAlbum(tenant_id=tenant.id, name="Gemischt", kind="manual")
    db.add_all([submission_album, mixed_album])
    db.flush()
    db.add_all([
        PhotoAlbumItem(album_id=submission_album.id, file_id=photo.public_id),
        PhotoAlbumItem(album_id=mixed_album.id, file_id=photo.public_id),
    ])
    db.commit()
    original = context_visibility_service.readable_assignment_ids
    monkeypatch.setattr(
        context_visibility_service, "readable_assignment_ids", lambda db_, user: set() if user.user_id == 3 else original(db_, user)
    )
    return scoped, partner, submission_album, mixed_album


def test_album_invite_respects_the_assignment_scope_of_the_inviter(db, monkeypatch):
    scoped, partner, submission_album, mixed_album = _setup(db, monkeypatch)

    with pytest.raises(HTTPException) as hidden:
        files_routes.create_album_share(submission_album.id, AlbumShareCreate(target_tenant_public_id=partner.public_id), db, scoped)
    assert hidden.value.status_code == 404
    with pytest.raises(HTTPException) as denied:
        files_routes.create_album_share(mixed_album.id, AlbumShareCreate(target_tenant_public_id=partner.public_id), db, scoped)
    assert denied.value.status_code == 403
    assert db.query(PhotoAlbumTenantShare).filter(PhotoAlbumTenantShare.tenant_id == partner.id).count() == 0
