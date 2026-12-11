"""Geteilte Alben (1.15, Paket P2): Album-Zähler ohne Schadware-Dateien, «Beste» eines Partners
nur für Fotos, die er sieht, und schreibende Partner-Wege mit gesperrter Freigabe."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routes import files as files_routes
from app.schemas.files import PhotoAlbumItemBestUpdate, PhotoAlbumItemsUpdate
from app.services import photo_album_service, photo_album_share_service
from tests.factories import make_current_user, make_tenant
from tests.test_album_share_pending import _make_cycle_album, _make_gallery_file, _share, service


def test_album_counter_skips_infected_files(db):
    owner = make_tenant(db)
    album = _make_cycle_album(db, owner.id)
    clean = _make_gallery_file(db, owner.id, "sauber.png")
    infected = _make_gallery_file(db, owner.id, "schadware.png")
    infected.scan_status = "infected"
    photo_album_service.add_items(db, album, [clean.public_id, infected.public_id], release=True)
    db.flush()

    [stats] = [row for row in photo_album_service.list_albums_with_stats(db, service, owner.id) if row.album.id == album.id]

    assert stats.photo_count == 1


def test_partner_cannot_star_a_pending_owner_photo(db):
    owner = make_tenant(db)
    partner = make_tenant(db)
    album = _make_cycle_album(db, owner.id)
    _share(db, owner, partner, album)
    pending = _make_gallery_file(db, owner.id)
    photo_album_service.add_items(db, album, [pending.public_id])  # automatisch: vorgemerkt
    db.commit()
    partner_user = make_current_user(partner.id, role="writer")

    with pytest.raises(HTTPException) as excinfo:
        files_routes.set_album_item_best(album.id, pending.public_id, PhotoAlbumItemBestUpdate(best_override="include"), db, partner_user)
    assert excinfo.value.status_code == 404

    # Der Besitzer sieht das vorgemerkte Foto und darf es markieren
    owner_user = make_current_user(owner.id, role="writer")
    files_routes.set_album_item_best(album.id, pending.public_id, PhotoAlbumItemBestUpdate(best_override="include"), db, owner_user)


@pytest.mark.parametrize("action", ["best", "remove"])
def test_partner_writes_check_the_share_under_lock(db, monkeypatch, action):
    """Endet die Freigabe zwischen Lesen und Schreiben, schreibt der Partner nichts mehr."""
    owner = make_tenant(db)
    partner = make_tenant(db)
    album = _make_cycle_album(db, owner.id)
    _share(db, owner, partner, album)
    own = _make_gallery_file(db, partner.id, "partner.png")
    photo_album_service.add_items(db, album, [own.public_id], release=True)
    db.commit()
    partner_user = make_current_user(partner.id, role="writer")
    calls = []

    def ended(session, locked_album, tenant_id):
        calls.append(tenant_id)
        return False

    monkeypatch.setattr(photo_album_share_service, "lock_accepted_share", ended)
    with pytest.raises(HTTPException) as excinfo:
        if action == "best":
            files_routes.set_album_item_best(album.id, own.public_id, PhotoAlbumItemBestUpdate(best_override="include"), db, partner_user)
        else:
            files_routes.remove_album_items(album.id, PhotoAlbumItemsUpdate(file_ids=[own.public_id]), db, partner_user)
    assert excinfo.value.status_code == 404
    assert calls == [partner.id]
    assert photo_album_service.album_item_ids(db, album, [own.public_id]) == {own.public_id}
