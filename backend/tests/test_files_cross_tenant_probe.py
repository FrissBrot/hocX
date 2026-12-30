"""Regressionstest Mandantentrennung: ein fremder Mandant und ein
Album-Partner rufen jede Einzeldatei-Route auf eine Datei des Besitzers auf, die NICHT im geteilten
Album liegt (bzw. nirgends). Erwartet: überall dasselbe 404 «wie unbekannt», nie ein Treffer."""

from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routes import files as files_routes
from app.schemas.files import (
    CaptureCorrectionUpdate,
    CaptureDateUpdate,
    ClassificationChange,
    PhotoAlbumItemsUpdate,
    StoredFileKeywordsUpdate,
    StoredFileRename,
    StoredFileTagsUpdate,
)
from app.schemas.classification import PublicationRequest
from app.services import photo_album_service
from tests.factories import make_current_user, make_tenant
from tests.test_album_share_pending import _make_cycle_album, _make_gallery_file, _share

OK_DETAILS = {"Stored file not found", "Datei nicht gefunden", "Album nicht gefunden", "Datei nicht im Papierkorb"}
# set_file_best_everywhere arbeitet nur auf Alben des eigenen Mandanten: eine fremde Datei antwortet
# gleich wie eine eigene ohne Album (422) - kein Treffer, kein Orakel.
NOT_IN_ANY_ALBUM = "Dieses Foto gehört zu keinem Album"


def _calls(file_id, album_id):
    f = files_routes
    return {
        "content": lambda db, u: f.get_stored_file_content(file_id, None, db, u),
        "thumbnail": lambda db, u: f.get_stored_file_thumbnail(file_id, db, u, None),
        "display": lambda db, u: f.get_stored_file_display(file_id, 1280, db, u, None),
        "download": lambda db, u: f.download_stored_file(file_id, None, "image", db, u),
        "metadata": lambda db, u: f.get_stored_file_metadata(file_id, db, u),
        "keywords_get": lambda db, u: f.get_stored_file_keywords(file_id, db, u),
        "keywords_patch": lambda db, u: f.update_stored_file_keywords(file_id, StoredFileKeywordsUpdate(keywords=["x"]), db, u),
        "tags": lambda db, u: f.update_stored_file_tags(file_id, StoredFileTagsUpdate(tags=["x"]), db, u),
        "rename": lambda db, u: f.rename_stored_file(file_id, StoredFileRename(name="neu.png"), db, u),
        "capture_date": lambda db, u: f.update_stored_file_capture_date(file_id, CaptureDateUpdate(estimated_taken_on="2026-01-01"), db, u),
        "capture_corr": lambda db, u: f.update_stored_file_capture_correction(file_id, CaptureCorrectionUpdate(corrected_date="2026-01-01"), db, u),
        "classification": lambda db, u: f.put_stored_file_classification(file_id, ClassificationChange(classification=2), db, u),
        "publish": lambda db, u: f.publish_stored_file(file_id, PublicationRequest(), db, u),
        "withdraw": lambda db, u: f.withdraw_stored_file(file_id, db, u),
        "trash_thumb": lambda db, u: f.get_trash_thumbnail(file_id, db, u),
        "best": lambda db, u: f.set_file_best_everywhere(file_id, f.PhotoAlbumItemBestUpdate(best_override="include"), db, u),
        "album_best": lambda db, u: f.set_album_item_best(album_id, file_id, f.PhotoAlbumItemBestUpdate(best_override="include"), db, u),
        "album_add": lambda db, u: f.add_album_items(album_id, PhotoAlbumItemsUpdate(file_ids=[file_id]), db, u),
        "album_remove": lambda db, u: f.remove_album_items(album_id, PhotoAlbumItemsUpdate(file_ids=[file_id]), db, u),
    }


@pytest.mark.parametrize("who", ["foreign", "partner"])
def test_other_tenant_cannot_touch_unshared_owner_file(db, who):
    owner = make_tenant(db)
    other = make_tenant(db)
    album = _make_cycle_album(db, owner.id)
    shared_photo = _make_gallery_file(db, owner.id, "geteilt.png")
    photo_album_service.add_items(db, album, [shared_photo.public_id], release=True)
    secret = _make_gallery_file(db, owner.id, "geheim.png")
    if who == "partner":
        _share(db, owner, other, album)
    db.commit()
    user = make_current_user(other.id, role="writer")

    bad = []
    for name, call in _calls(secret.public_id, album.id).items():
        try:
            result = call(db, user)
        except HTTPException as exc:
            same_as_own_unalbumed = name == "best" and exc.status_code == 422 and str(exc.detail).startswith(NOT_IN_ANY_ALBUM)
            if not same_as_own_unalbumed and (exc.status_code != 404 or exc.detail not in OK_DETAILS):
                bad.append((name, exc.status_code, exc.detail))
        else:
            bad.append((name, "ok", repr(result)[:80]))
        db.rollback()
    assert not bad, bad


def test_partner_cannot_write_owner_photo_in_shared_album(db):
    from sqlalchemy import select
    from app.models.entities import PhotoAlbumItem, StoredFile

    owner = make_tenant(db)
    partner = make_tenant(db)
    album = _make_cycle_album(db, owner.id)
    photo = _make_gallery_file(db, owner.id, "geteilt.png")
    photo_album_service.add_items(db, album, [photo.public_id], release=True)
    _share(db, owner, partner, album)
    db.commit()
    user = make_current_user(partner.id, role="writer")

    bad = []
    for name, call in _calls(photo.public_id, album.id).items():
        if name in {"content", "thumbnail", "display", "download", "metadata", "keywords_get", "trash_thumb", "album_best"}:
            continue  # Lesewege bzw. bewusst erlaubt (Partner markiert «Beste»)
        try:
            result = call(db, user)
        except HTTPException as exc:
            if exc.status_code not in (403, 404, 422):
                bad.append((name, exc.status_code, exc.detail))
        else:
            bad.append((name, "ok", repr(result)[:80]))
        row = db.execute(select(StoredFile.original_name, StoredFile.tags).where(StoredFile.id == photo.id)).first()
        item = db.get(PhotoAlbumItem, {"album_id": album.id, "file_id": photo.public_id})
        if row is None or row.original_name != "geteilt.png" or row.tags or item is None:
            bad.append((name, "ZUSTAND GEAENDERT", repr(row)))
            break
    assert not bad, bad
