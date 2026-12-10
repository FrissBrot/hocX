"""Geteilte Alben: schreibende Wege und das Beenden einer Freigabe laufen nacheinander.

Wer nach dem Beenden der Freigabe kommt, sieht sie nicht mehr und bekommt 404; es bleibt kein
Zustand zurück, der zur beendeten Freigabe gehört.
"""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.api.routes import files as files_routes
from app.core.config import settings
from app.core.db import engine
from app.models import Tenant
from app.models.entities import GalleryImage, PhotoAlbum, PhotoAlbumItem, StoredFile
from app.schemas.files import AlbumShareCreate, AlbumShareRespond, PhotoAlbumItemsUpdate
from app.services import photo_album_share_service
from tests.factories import make_current_user, make_tenant
from tests.test_share_link_routes import _make_file


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "storage" / "uploads"))


def _wait_until_blocked(timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            if probe.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
                return True
            probe.rollback()
            time.sleep(0.05)
    return False


@pytest.fixture()
def shared_album():
    with Session(engine) as setup:
        owner = make_tenant(setup, "Besitzer parallel")
        partner = make_tenant(setup, "Partner parallel")
        album = PhotoAlbum(tenant_id=owner.id, name="Geteilt", kind="manual")
        setup.add(album)
        setup.flush()
        photo = _make_file(setup, partner.id, f"{uuid.uuid4().hex[:8]}.png")
        setup.commit()
        owner_id, partner_id, album_id, photo_public_id = owner.id, partner.id, album.id, photo.public_id
        files_routes.create_album_share(
            album_id, AlbumShareCreate(target_tenant_public_id=partner.public_id), setup, make_current_user(owner_id, role="writer")
        )
        files_routes.respond_album_share(album_id, AlbumShareRespond(accept=True), setup, make_current_user(partner_id, role="writer"))
    yield owner_id, partner_id, album_id, photo_public_id
    with Session(engine) as cleanup:
        cleanup.execute(text("DELETE FROM storage_object WHERE namespace = 'main' AND key LIKE :p"), {"p": f"uploads/tenant-{partner_id}/%"})
        cleanup.execute(delete(PhotoAlbumItem).where(PhotoAlbumItem.album_id == album_id))
        cleanup.execute(delete(GalleryImage).where(GalleryImage.tenant_id == partner_id))
        cleanup.execute(delete(StoredFile).where(StoredFile.tenant_id == partner_id))
        cleanup.execute(delete(PhotoAlbum).where(PhotoAlbum.id == album_id))
        cleanup.execute(delete(Tenant).where(Tenant.id.in_([owner_id, partner_id])))
        cleanup.commit()


def _item_count(album_id, photo_public_id) -> int:
    with Session(engine) as check:
        return len(list(check.scalars(select(PhotoAlbumItem).where(PhotoAlbumItem.album_id == album_id, PhotoAlbumItem.file_id == photo_public_id))))


@pytest.mark.owner_setup(reason="Vorbereitung oder Aufräumen ändert Vertrauens- und Protokolltabellen")
def test_partner_add_and_revoke_are_serialized(shared_album):
    owner_id, partner_id, album_id, photo_public_id = shared_album

    def partner_adds():
        with Session(engine) as db:
            try:
                files_routes.add_album_items(
                    album_id, PhotoAlbumItemsUpdate(file_ids=[photo_public_id]), db, make_current_user(partner_id, role="writer")
                )
                return "added"
            except HTTPException as exc:
                return exc.status_code

    pool = ThreadPoolExecutor(1)
    revoking = Session(engine)
    try:
        original_commit = revoking.commit
        revoking.commit = revoking.flush
        photo_album_share_service.revoke(
            revoking, album_id=album_id, tenant_id=partner_id, acting_tenant_id=owner_id, album_owner_tenant_id=owner_id
        )
        revoking.commit = original_commit
        future = pool.submit(partner_adds)
        _wait_until_blocked()
        revoking.commit()
        result = future.result(timeout=30)
    finally:
        revoking.rollback()
        revoking.close()
        pool.shutdown(wait=True)

    assert _item_count(album_id, photo_public_id) == 0, f"Album-Eintrag nach Ende der Freigabe vorhanden (Hinzufügen: {result})"
    assert result == 404


@pytest.fixture()
def pending_share():
    with Session(engine) as setup:
        owner = make_tenant(setup, "Besitzer Anfrage")
        partner = make_tenant(setup, "Partner Anfrage")
        album = PhotoAlbum(tenant_id=owner.id, name="Angefragt", kind="manual")
        setup.add(album)
        setup.commit()
        owner_id, partner_id, album_id = owner.id, partner.id, album.id
        files_routes.create_album_share(
            album_id, AlbumShareCreate(target_tenant_public_id=partner.public_id), setup, make_current_user(owner_id, role="writer")
        )
    yield owner_id, partner_id, album_id
    with Session(engine) as cleanup:
        cleanup.execute(delete(PhotoAlbum).where(PhotoAlbum.id == album_id))
        cleanup.execute(delete(Tenant).where(Tenant.id.in_([owner_id, partner_id])))
        cleanup.commit()


@pytest.mark.owner_setup(reason="Vorbereitung oder Aufräumen ändert Vertrauens- und Protokolltabellen")
def test_respond_and_revoke_are_serialized(pending_share):
    owner_id, partner_id, album_id = pending_share

    def partner_responds():
        with Session(engine) as db:
            try:
                files_routes.respond_album_share(album_id, AlbumShareRespond(accept=True), db, make_current_user(partner_id, role="writer"))
                return "accepted"
            except HTTPException as exc:
                return exc.status_code

    pool = ThreadPoolExecutor(1)
    revoking = Session(engine)
    try:
        original_commit = revoking.commit
        revoking.commit = revoking.flush
        photo_album_share_service.revoke(
            revoking, album_id=album_id, tenant_id=partner_id, acting_tenant_id=owner_id, album_owner_tenant_id=owner_id
        )
        revoking.commit = original_commit
        future = pool.submit(partner_responds)
        _wait_until_blocked()
        revoking.commit()
        result = future.result(timeout=30)
    finally:
        revoking.rollback()
        revoking.close()
        pool.shutdown(wait=True)

    assert result == 404
