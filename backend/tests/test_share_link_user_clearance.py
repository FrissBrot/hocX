"""Geteilte Links und die Clearance der Person (K5): wer «intern» nicht sieht, darf es auch nicht per Link öffnen."""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routes import share_links as share_links_routes
from app.models.entities import PhotoAlbum, PhotoAlbumItem
from app.schemas.files import ShareLinkCreate
from tests.factories import make_current_user, make_tenant
from tests.test_share_link_routes import _isolated_storage_root, _make_file  # noqa: F401 - Fixture

PUBLIC, INTERNAL = 0, 1


def test_account_without_internal_clearance_cannot_link_an_internal_file(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer", max_classification=PUBLIC)
    stored = _make_file(db, tenant.id, "intern.png")
    stored.classification = INTERNAL
    db.flush()
    with pytest.raises(HTTPException) as exc:
        share_links_routes.create_share_link(ShareLinkCreate(name="X", file_ids=[stored.public_id]), db, user)
    assert exc.value.status_code in (403, 404, 422)


def test_account_without_internal_clearance_cannot_link_an_internal_album(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer", max_classification=PUBLIC)
    album = PhotoAlbum(tenant_id=tenant.id, name="Intern", kind="manual", classification=INTERNAL)
    db.add(album)
    db.flush()
    photo = _make_file(db, tenant.id, "a.png")
    db.add(PhotoAlbumItem(album_id=album.id, file_id=photo.public_id))
    db.flush()
    with pytest.raises(HTTPException) as exc:
        share_links_routes.create_share_link(ShareLinkCreate(name="X", album_id=album.id), db, user)
    assert exc.value.status_code in (403, 404, 422)


def test_account_without_internal_clearance_cannot_link_an_album_holding_internal_photos(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer", max_classification=PUBLIC)
    album = PhotoAlbum(tenant_id=tenant.id, name="Offen", kind="manual", classification=PUBLIC)
    db.add(album)
    db.flush()
    photo = _make_file(db, tenant.id, "a.png")
    photo.classification = INTERNAL
    db.add(PhotoAlbumItem(album_id=album.id, file_id=photo.public_id))
    db.flush()
    with pytest.raises(HTTPException) as exc:
        share_links_routes.create_share_link(ShareLinkCreate(name="X", album_id=album.id), db, user)
    assert exc.value.status_code in (403, 404)


def test_account_with_internal_clearance_still_links_an_internal_album(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer", max_classification=INTERNAL)
    album = PhotoAlbum(tenant_id=tenant.id, name="Intern", kind="manual", classification=INTERNAL)
    db.add(album)
    db.flush()
    photo = _make_file(db, tenant.id, "a.png")
    db.add(PhotoAlbumItem(album_id=album.id, file_id=photo.public_id))
    db.flush()
    created = share_links_routes.create_share_link(ShareLinkCreate(name="X", album_id=album.id), db, user)
    assert created.url.startswith("/share/")
