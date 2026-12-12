"""Tests for share_link_service.py: token-based public download links, either a fixed file
selection (share_link_file) or a "live" link onto an album's current contents."""

from datetime import UTC, datetime, timedelta

import pytest

from app.models.entities import PhotoAlbum, PhotoAlbumItem, PhotoAlbumTenantShare, ShareLinkFile, StoredFile
from app.services import photo_album_share_service, share_link_service
from tests.factories import make_tenant


def _make_file(db, tenant_id: int, name: str = "foto.png") -> StoredFile:
    stored_file = StoredFile(tenant_id=tenant_id, original_name=name, mime_type="image/png", storage_path=f"uploads/{name}")
    db.add(stored_file)
    db.flush()
    return stored_file


def test_create_for_files_rejects_empty_selection(db):
    tenant = make_tenant(db)
    with pytest.raises(share_link_service.ShareLinkError):
        share_link_service.create_for_files(db, tenant_id=tenant.id, name="Leer", file_ids=[], expires_at=None, created_by=None)


def test_create_for_files_rejects_more_than_200(db):
    tenant = make_tenant(db)
    files = [_make_file(db, tenant.id, f"f{i}.png") for i in range(201)]
    with pytest.raises(share_link_service.ShareLinkError):
        share_link_service.create_for_files(
            db, tenant_id=tenant.id, name="Zu viele", file_ids=[f.public_id for f in files], expires_at=None, created_by=None
        )


def test_create_for_files_persists_the_selection(db):
    tenant = make_tenant(db)
    a = _make_file(db, tenant.id, "a.png")
    b = _make_file(db, tenant.id, "b.png")

    link = share_link_service.create_for_files(
        db, tenant_id=tenant.id, name="Zwei Fotos", file_ids=[a.public_id, b.public_id], expires_at=None, created_by=None
    )

    assert link.tenant_id == tenant.id
    assert link.album_id is None
    assert link.token
    file_ids = {row.file_id for row in db.query(ShareLinkFile).filter_by(share_link_id=link.id)}
    assert file_ids == {a.public_id, b.public_id}


def test_create_for_album_is_live_and_carries_no_fixed_selection(db):
    tenant = make_tenant(db)
    album = PhotoAlbum(tenant_id=tenant.id, name="Album", kind="manual")
    db.add(album)
    db.flush()

    link = share_link_service.create_for_album(db, tenant_id=tenant.id, name="Album-Link", album=album, expires_at=None, created_by=None)

    assert link.album_id == album.id
    assert db.query(ShareLinkFile).filter_by(share_link_id=link.id).count() == 0


def test_file_ids_for_link_reflects_current_album_contents(db):
    """A live album link must show newly added items too, not just what was there at
    creation time - unlike the fixed file_ids case."""
    tenant = make_tenant(db)
    album = PhotoAlbum(tenant_id=tenant.id, name="Album", kind="manual")
    db.add(album)
    db.flush()
    link = share_link_service.create_for_album(db, tenant_id=tenant.id, name="Album-Link", album=album, expires_at=None, created_by=None)
    assert share_link_service.file_ids_for_link(db, link) == []

    photo = _make_file(db, tenant.id, "neu.png")
    db.add(PhotoAlbumItem(album_id=album.id, file_id=photo.public_id))
    db.commit()

    assert share_link_service.file_ids_for_link(db, link) == [photo.public_id]


def test_resolve_active_returns_none_for_unknown_token(db):
    assert share_link_service.resolve_active(db, "does-not-exist") is None


def test_resolve_active_returns_none_once_revoked(db):
    tenant = make_tenant(db)
    a = _make_file(db, tenant.id)
    link = share_link_service.create_for_files(db, tenant_id=tenant.id, name="X", file_ids=[a.public_id], expires_at=None, created_by=None)

    share_link_service.revoke(db, link)

    assert share_link_service.resolve_active(db, link.token) is None


def test_resolve_active_returns_none_once_expired(db):
    tenant = make_tenant(db)
    a = _make_file(db, tenant.id)
    link = share_link_service.create_for_files(
        db, tenant_id=tenant.id, name="X", file_ids=[a.public_id], expires_at=datetime.now(UTC) - timedelta(days=1), created_by=None
    )

    assert share_link_service.resolve_active(db, link.token) is None


def test_resolve_active_returns_the_link_before_expiry(db):
    tenant = make_tenant(db)
    a = _make_file(db, tenant.id)
    link = share_link_service.create_for_files(
        db, tenant_id=tenant.id, name="X", file_ids=[a.public_id], expires_at=datetime.now(UTC) + timedelta(days=1), created_by=None
    )

    resolved = share_link_service.resolve_active(db, link.token)

    assert resolved is not None
    assert resolved.id == link.id


def test_list_for_tenant_is_scoped_and_reports_counts(db):
    tenant_a = make_tenant(db)
    tenant_b = make_tenant(db)
    file_a = _make_file(db, tenant_a.id)
    file_b = _make_file(db, tenant_b.id)
    share_link_service.create_for_files(db, tenant_id=tenant_a.id, name="A-Link", file_ids=[file_a.public_id], expires_at=None, created_by=None)
    share_link_service.create_for_files(db, tenant_id=tenant_b.id, name="B-Link", file_ids=[file_b.public_id], expires_at=None, created_by=None)

    rows = share_link_service.list_for_tenant(db, tenant_a.id)

    assert len(rows) == 1
    assert rows[0].link.name == "A-Link"
    assert rows[0].file_count == 1
    assert rows[0].album_name is None


def test_status_for_reflects_active_expired_and_revoked(db):
    tenant = make_tenant(db)
    a = _make_file(db, tenant.id)
    active = share_link_service.create_for_files(db, tenant_id=tenant.id, name="Aktiv", file_ids=[a.public_id], expires_at=None, created_by=None)
    expired = share_link_service.create_for_files(
        db, tenant_id=tenant.id, name="Abgelaufen", file_ids=[a.public_id], expires_at=datetime.now(UTC) - timedelta(hours=1), created_by=None
    )
    revoked = share_link_service.create_for_files(db, tenant_id=tenant.id, name="Widerrufen", file_ids=[a.public_id], expires_at=None, created_by=None)
    share_link_service.revoke(db, revoked)

    assert share_link_service.status_for(active) == "active"
    assert share_link_service.status_for(expired) == "expired"
    assert share_link_service.status_for(revoked) == "revoked"


def _shared_album(db, owner_id: int, partner_id: int) -> PhotoAlbum:
    album = PhotoAlbum(tenant_id=owner_id, name="Gemeinsam", kind="manual")
    db.add(album)
    db.flush()
    db.add(PhotoAlbumTenantShare(album_id=album.id, tenant_id=partner_id, status="accepted"))
    db.flush()
    return album


def test_album_link_hides_photos_of_a_partner_who_switched_public_links_off(db):
    """Album-Freigabe-Schalter (Migration 0130): ein Partner kann seine Fotos aus öffentlichen
    Links des gemeinsamen Albums nehmen; die Fotos des Besitzers bleiben drin."""
    owner, partner = make_tenant(db, "Besitzer"), make_tenant(db, "Partner")
    album = _shared_album(db, owner.id, partner.id)
    own_photo, partner_photo = _make_file(db, owner.id, "eigen.png"), _make_file(db, partner.id, "partner.png")
    db.add_all([PhotoAlbumItem(album_id=album.id, file_id=own_photo.public_id), PhotoAlbumItem(album_id=album.id, file_id=partner_photo.public_id)])
    db.commit()
    link = share_link_service.create_for_album(db, tenant_id=owner.id, name="Link", album=album, expires_at=None, created_by=None)
    assert set(share_link_service.file_ids_for_link(db, link)) == {own_photo.public_id, partner_photo.public_id}

    photo_album_share_service.set_my_photos_public(db, album_id=album.id, tenant_id=partner.id, value=False)

    assert share_link_service.file_ids_for_link(db, link) == [own_photo.public_id]


def test_partner_album_link_needs_the_owners_permission(db):
    """Standardmässig darf der Partner das gemeinsame Album verlinken; schaltet der Besitzer das
    ab, gilt ein bestehender Partner-Link nicht mehr."""
    owner, partner = make_tenant(db, "Besitzer"), make_tenant(db, "Partner")
    album = _shared_album(db, owner.id, partner.id)
    assert photo_album_share_service.may_create_public_link(db, album, partner.id)
    link = share_link_service.create_for_album(db, tenant_id=partner.id, name="Partner-Link", album=album, expires_at=None, created_by=None)
    assert share_link_service.resolve_active(db, link.token) is not None

    photo_album_share_service.update_share_settings(db, album=album, tenant_id=partner.id, partner_public_links=False)

    assert not photo_album_share_service.may_create_public_link(db, album, partner.id)
    assert photo_album_share_service.may_create_public_link(db, album, owner.id)
    assert share_link_service.resolve_active(db, link.token) is None


@pytest.mark.parametrize("acting", ["partner", "owner"])
def test_partner_photos_leave_the_album_and_its_public_links_with_the_share(db, acting):
    """Endet die Freigabe (Partner tritt aus oder Besitzer widerruft), dürfen die Fotos des
    Partners weder im Album des Besitzers bleiben noch in dessen öffentlichem Link auftauchen -
    vorher hielt sie nur die (jetzt gelöschte) Freigabezeile mit partner_photos_public=False
    aus dem Link heraus."""
    owner, partner = make_tenant(db, "Besitzer"), make_tenant(db, "Partner")
    album = _shared_album(db, owner.id, partner.id)
    own_photo, partner_photo = _make_file(db, owner.id, "eigen.png"), _make_file(db, partner.id, "partner.png")
    db.add_all([PhotoAlbumItem(album_id=album.id, file_id=own_photo.public_id), PhotoAlbumItem(album_id=album.id, file_id=partner_photo.public_id)])
    db.commit()
    photo_album_share_service.set_my_photos_public(db, album_id=album.id, tenant_id=partner.id, value=False)
    link = share_link_service.create_for_album(db, tenant_id=owner.id, name="Link", album=album, expires_at=None, created_by=None)
    assert share_link_service.file_ids_for_link(db, link) == [own_photo.public_id]

    photo_album_share_service.revoke(
        db, album_id=album.id, tenant_id=partner.id, acting_tenant_id=partner.id if acting == "partner" else owner.id, album_owner_tenant_id=owner.id
    )

    assert share_link_service.file_ids_for_link(db, link) == [own_photo.public_id]
    assert not share_link_service.link_contains_file(db, link, partner_photo.public_id)
    assert {row.file_id for row in db.query(PhotoAlbumItem).filter_by(album_id=album.id)} == {own_photo.public_id}


def test_album_link_hides_photos_of_tenants_without_an_accepted_share(db):
    """Altbestand: Album-Einträge eines Mandanten, dessen Freigabe schon vor dem Fix endete."""
    owner, former = make_tenant(db, "Besitzer"), make_tenant(db, "Ehemaliger Partner")
    album = PhotoAlbum(tenant_id=owner.id, name="Album", kind="manual")
    db.add(album)
    db.flush()
    own_photo, stale = _make_file(db, owner.id, "eigen.png"), _make_file(db, former.id, "alt.png")
    db.add_all([PhotoAlbumItem(album_id=album.id, file_id=own_photo.public_id), PhotoAlbumItem(album_id=album.id, file_id=stale.public_id)])
    db.commit()
    link = share_link_service.create_for_album(db, tenant_id=owner.id, name="Link", album=album, expires_at=None, created_by=None)

    assert share_link_service.file_ids_for_link(db, link) == [own_photo.public_id]
    assert not share_link_service.link_contains_file(db, link, stale.public_id)


def test_link_overview_counts_only_the_files_the_public_page_shows(db):
    """Die Linkübersicht (Mandant-Einstellungen › Zugangslinks, «Geteilte Links») zeigt je
    Album-Link die Anzahl Dateien. Sie muss dieselben Regeln wie die öffentliche Seite anwenden:
    Fotos eines Partners, der sie aus öffentlichen Links genommen hat, zählen nicht mit
    (Nachtlauf 2026-11-20)."""
    owner, partner = make_tenant(db, "Besitzer"), make_tenant(db, "Partner")
    album = _shared_album(db, owner.id, partner.id)
    own_photo, partner_photo = _make_file(db, owner.id, "eigen.png"), _make_file(db, partner.id, "partner.png")
    db.add_all([PhotoAlbumItem(album_id=album.id, file_id=own_photo.public_id), PhotoAlbumItem(album_id=album.id, file_id=partner_photo.public_id)])
    db.commit()
    link = share_link_service.create_for_album(db, tenant_id=owner.id, name="Link", album=album, expires_at=None, created_by=None)

    def overview_count() -> int:
        return next(row.file_count for row in share_link_service.list_for_tenant(db, owner.id) if row.link.id == link.id)

    assert overview_count() == len(share_link_service.file_ids_for_link(db, link)) == 2

    photo_album_share_service.set_my_photos_public(db, album_id=album.id, tenant_id=partner.id, value=False)

    assert share_link_service.file_ids_for_link(db, link) == [own_photo.public_id]
    assert overview_count() == 1



@pytest.mark.parametrize("hash_plan", [False, True])
def test_file_link_order_does_not_depend_on_the_query_plan(db, hash_plan):
    """Die öffentliche Seite zeigt die Dateien eines Datei-Links in fester Reihenfolge (Upload-
    Reihenfolge, public_id ist uuidv7) - Blättern im Viewer (E2E videos-share) springt sonst falsch.
    Seit der Stufenprüfung (K4) hasht Postgres bei grossen Tabellen die Link-Einträge und lieferte
    in zufälliger Reihenfolge; ``hash_plan`` erzwingt diesen Plan auch in der kleinen Test-DB."""
    from sqlalchemy import text

    tenant = make_tenant(db)
    files = [_make_file(db, tenant.id, f"f{i:02}.png") for i in range(12)]
    db.commit()
    selection = [f.public_id for f in reversed(files)]
    selection[0], selection[5] = selection[5], selection[0]
    link = share_link_service.create_for_files(db, tenant_id=tenant.id, name="Reihenfolge", file_ids=selection, expires_at=None, created_by=None)

    if hash_plan:
        for setting in ("enable_nestloop", "enable_mergejoin", "enable_indexscan", "enable_bitmapscan", "enable_sort"):
            db.execute(text(f"SET LOCAL {setting} = off"))
    assert share_link_service.file_ids_for_link(db, link) == [f.public_id for f in files]
