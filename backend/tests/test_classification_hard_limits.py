"""Harte Grenzen der Klassifizierung (1.15, Paket K4) mit Datenbank.

- Geteilte Links (Kanal ``share``): «vertraulich» ist nie per Link teilbar - beim Anlegen abgelehnt,
  nach dem Hochstufen bei jeder Auslieferung ausgeblendet (Seite, Einzelabruf, Zählung), ein
  hochgestuftes Album macht den Link wertlos (wie unbekannt, kein Orakel). Interne Inhalte bleiben
  teilbar und bestehende Links laufen weiter (Entscheid 10.12.2026).
- Kalender-Abos (Kanal ``feed``): vertrauliche Termine fehlen.
- Claude-Connector (Kanal ``connector``): gekürzter Benutzer höchstens «intern», ``emit`` prüft die
  Stufe jedes ausgegebenen Objekts.
"""
from __future__ import annotations

import uuid
from datetime import date

import pytest
from fastapi import HTTPException

from app.api.routes import public_share as public_share_routes
from app.api.routes import share_links as share_links_routes
from app.models.entities import PhotoAlbum, PhotoAlbumItem
from app.schemas.files import ShareLinkCreate
from app.services import calendar_feed_service, share_link_service
from tests.factories import make_current_user, make_event, make_tenant
from tests.test_share_link_routes import _FakeRequest, _isolated_storage_root, _make_file  # noqa: F401 - Fixture

CONFIDENTIAL = 2


def _token(created) -> str:
    return created.url.removeprefix("/share/")


# ── Geteilte Links ───────────────────────────────────────────────────────────


def test_confidential_file_cannot_be_shared(db):
    tenant = make_tenant(db)
    # Admin sieht «vertraulich» (K5: für Schreibende bis «intern» ist die Datei wie unbekannt, 404)
    user = make_current_user(tenant.id, role="admin")
    secret = _make_file(db, tenant.id, "geheim.png")
    secret.classification = CONFIDENTIAL
    db.flush()

    with pytest.raises(HTTPException) as exc_info:
        share_links_routes.create_share_link(ShareLinkCreate(name="X", file_ids=[secret.public_id]), db, user)
    assert exc_info.value.status_code == 422
    assert exc_info.value.detail == share_link_service.NOT_SHAREABLE_MESSAGE


def test_minimum_level_from_content_also_blocks_sharing(db):
    """Wirksam ist das Maximum aus gewählter Stufe und Mindeststufe (z. B. Export mit Bussenliste)."""
    tenant = make_tenant(db)
    stored = _make_file(db, tenant.id, "export.png")
    stored.classification_min = CONFIDENTIAL
    db.flush()
    with pytest.raises(share_link_service.NotShareable):
        share_link_service.create_for_files(db, tenant_id=tenant.id, name="X", file_ids=[stored.public_id], expires_at=None, created_by=None)


def test_internal_files_stay_shareable_and_upgraded_files_disappear_on_delivery(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer")
    keep = _make_file(db, tenant.id, "bleibt.png")
    later = _make_file(db, tenant.id, "spaeter.png")
    created = share_links_routes.create_share_link(ShareLinkCreate(name="Zwei", file_ids=[keep.public_id, later.public_id]), db, user)
    token = _token(created)
    assert {f.id for f in public_share_routes.get_public_share(token, _FakeRequest(), db).files} == {keep.public_id, later.public_id}

    later.classification = CONFIDENTIAL  # nach dem Anlegen hochgestuft (K3/K5)
    db.commit()

    assert [f.id for f in public_share_routes.get_public_share(token, _FakeRequest(), db).files] == [keep.public_id]
    for call in (public_share_routes.download_public_share_file, public_share_routes.get_public_share_thumbnail):
        with pytest.raises(HTTPException) as exc_info:
            call(token, later.public_id, _FakeRequest(), db)
        assert exc_info.value.status_code == 404
    overview = {row.link.id: row.file_count for row in share_link_service.list_for_tenant(db, tenant.id)}
    assert overview[created.id] == 1


def test_link_with_only_confidential_files_answers_like_an_unknown_link(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer")
    only = _make_file(db, tenant.id, "nur.png")
    token = _token(share_links_routes.create_share_link(ShareLinkCreate(name="Eins", file_ids=[only.public_id]), db, user))
    only.classification = CONFIDENTIAL
    db.commit()

    with pytest.raises(HTTPException) as unknown:
        public_share_routes.get_public_share("gibt-es-nicht", _FakeRequest(), db)
    with pytest.raises(HTTPException) as upgraded:
        public_share_routes.get_public_share(token, _FakeRequest(), db)
    assert (upgraded.value.status_code, upgraded.value.detail) == (unknown.value.status_code, unknown.value.detail)


def test_album_link_hides_confidential_photos_and_dies_with_a_confidential_album(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer")
    album = PhotoAlbum(tenant_id=tenant.id, name="Lager", kind="manual")
    db.add(album)
    db.flush()
    public_photo = _make_file(db, tenant.id, "a.png")
    secret_photo = _make_file(db, tenant.id, "b.png")
    secret_photo.classification = CONFIDENTIAL
    db.add_all([PhotoAlbumItem(album_id=album.id, file_id=public_photo.public_id), PhotoAlbumItem(album_id=album.id, file_id=secret_photo.public_id)])
    db.flush()
    token = _token(share_links_routes.create_share_link(ShareLinkCreate(name="Album", album_id=album.id), db, user))

    assert [f.id for f in public_share_routes.get_public_share(token, _FakeRequest(), db).files] == [public_photo.public_id]
    with pytest.raises(HTTPException):
        public_share_routes.get_public_share_thumbnail(token, secret_photo.public_id, _FakeRequest(), db)

    album.classification = CONFIDENTIAL
    db.commit()
    with pytest.raises(HTTPException) as exc_info:
        public_share_routes.get_public_share(token, _FakeRequest(), db)
    assert exc_info.value.status_code == 404
    # Neuer Link auf das vertrauliche Album: abgelehnt
    with pytest.raises(HTTPException) as rejected:
        share_links_routes.create_share_link(ShareLinkCreate(name="Neu", album_id=album.id), db, user)
    assert rejected.value.status_code == 422


def test_share_thumbnail_is_revalidated_on_every_request(db):
    """R-17: kein Browser-Cache über Tage; unverändert 304 ohne Inhalt, aber erst nach der Prüfung."""
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer")
    photo = _make_file(db, tenant.id, "c.png")
    token = _token(share_links_routes.create_share_link(ShareLinkCreate(name="C", file_ids=[photo.public_id]), db, user))

    first = public_share_routes.get_public_share_thumbnail(token, photo.public_id, _FakeRequest(), db)
    assert first.headers["cache-control"] == "private, no-cache"
    etag = first.headers["etag"]
    again = _FakeRequest()
    again.headers = {"if-none-match": etag}
    assert public_share_routes.get_public_share_thumbnail(token, photo.public_id, again, db).status_code == 304

    photo.classification = CONFIDENTIAL
    db.commit()
    with pytest.raises(HTTPException) as exc_info:
        public_share_routes.get_public_share_thumbnail(token, photo.public_id, again, db)
    assert exc_info.value.status_code == 404


# ── Kalender-Abos ────────────────────────────────────────────────────────────


def test_calendar_feed_never_shows_confidential_events(db):
    tenant = make_tenant(db)
    today = date(2026, 7, 1)
    internal = make_event(db, tenant.id, "Sommerlager", event_date=date(2026, 7, 10))
    secret = make_event(db, tenant.id, "Personalgespräch", event_date=date(2026, 7, 11))
    secret.classification = CONFIDENTIAL
    db.flush()
    # Auch eine Rolle bis «vertraulich» mit MFA sieht im Abo höchstens «intern» (Kanal feed)
    user = make_current_user(tenant.id, role="admin", max_classification=CONFIDENTIAL)
    entries = calendar_feed_service.event_entries(db, user, filter_tags=[], include_holidays=False, hide_details=False, today=today)
    titles = " ".join(str(entry) for entry in entries)
    assert internal.title in titles and secret.title not in titles


# ── Claude-Connector ─────────────────────────────────────────────────────────


def test_cut_user_caps_the_level_at_internal():
    from dataclasses import replace

    from app.claude_access.rights import cut_user
    from app.services.content_access import clearance_for

    admin = replace(make_current_user(1, role="admin", max_classification=CONFIDENTIAL), mfa_verified=True)
    assert clearance_for(admin, "app").max_level == CONFIDENTIAL
    cut = cut_user(admin)
    assert cut.max_classification == 1 and cut.mfa_verified is False
    assert clearance_for(cut, "app").max_level == 1


def test_emit_rejects_objects_above_internal(db):
    from types import SimpleNamespace

    from app.claude_access import policy
    from app.models.entities import StoredFile

    tenant = make_tenant(db)
    keep = StoredFile(tenant_id=tenant.id, original_name="a.pdf", mime_type="application/pdf", storage_path=f"uploads/{uuid.uuid4().hex}")
    secret = StoredFile(tenant_id=tenant.id, original_name="b.pdf", mime_type="application/pdf", storage_path=f"uploads/{uuid.uuid4().hex}",
                        classification=CONFIDENTIAL)
    db.add_all([keep, secret])
    db.flush()
    from app.services.content_access import clearance_for

    principal = SimpleNamespace(tenant_id=tenant.id, clearance=clearance_for(make_current_user(tenant.id, max_classification=CONFIDENTIAL), "connector"))
    allowed = policy.classification_allowed(db, principal, "files", [keep.public_id, secret.public_id])
    assert allowed == {keep.public_id}
    assert policy.classification_allowed(db, principal, "unbekannt", [keep.public_id]) == set()


# ── Markierung «Geteilt» ─────────────────────────────────────────────────────


def test_shared_marker_follows_active_links(db):
    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer")
    linked = _make_file(db, tenant.id, "geteilt.png")
    in_album = _make_file(db, tenant.id, "album.png")
    alone = _make_file(db, tenant.id, "allein.png")
    album = PhotoAlbum(tenant_id=tenant.id, name="Fest", kind="manual")
    db.add(album)
    db.flush()
    db.add(PhotoAlbumItem(album_id=album.id, file_id=in_album.public_id))
    db.flush()
    created = share_links_routes.create_share_link(ShareLinkCreate(name="L", file_ids=[linked.public_id]), db, user)
    share_links_routes.create_share_link(ShareLinkCreate(name="A", album_id=album.id), db, user)
    ids = [linked.public_id, in_album.public_id, alone.public_id]

    assert share_link_service.shared_file_ids(db, tenant.id, ids) == {linked.public_id, in_album.public_id}
    assert share_link_service.albums_with_active_link(db, tenant.id, [album.id]) == {album.id}
    # Fremder Mandant sieht keine Markierung auf Dateien, die ihm nicht gehören
    other = make_tenant(db)
    assert share_link_service.shared_file_ids(db, other.id, ids) == set()

    share_links_routes.revoke_share_link(created.id, db, user)
    assert share_link_service.shared_file_ids(db, tenant.id, ids) == {in_album.public_id}


def test_photo_inherits_the_level_of_a_confidential_protocol_in_shared_links(db):
    """Stufe je Kontext (Security-Review K4): ein internes Foto in einem vertraulichen Protokoll
    verlässt hocX nicht über einen Link - weder neu geteilt noch über einen bestehenden Album-Link."""
    from app.models.entities import ProtocolImage
    from tests.factories import make_protocol, make_protocol_element, make_protocol_element_block, make_template

    tenant = make_tenant(db)
    user = make_current_user(tenant.id, role="writer")
    photo = _make_file(db, tenant.id, "sitzung.png")
    album = PhotoAlbum(tenant_id=tenant.id, name="Sitzung", kind="manual")
    db.add(album)
    db.flush()
    db.add(PhotoAlbumItem(album_id=album.id, file_id=photo.public_id))
    token = _token(share_links_routes.create_share_link(ShareLinkCreate(name="Album", album_id=album.id), db, user))
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="abgeschlossen")
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {}, element_type_code="text")
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=photo.id))
    db.flush()
    assert [f.id for f in public_share_routes.get_public_share(token, _FakeRequest(), db).files] == [photo.public_id]

    protocol.classification = CONFIDENTIAL
    db.commit()

    assert public_share_routes.get_public_share(token, _FakeRequest(), db).files == []
    with pytest.raises(share_link_service.NotShareable):
        share_link_service.ensure_shareable_files(db, tenant.id, [photo.public_id])
