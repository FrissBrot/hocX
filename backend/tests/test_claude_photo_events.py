"""Claude 1.11: Fotos nach Termin finden (photos_search: event/event_id/event_date, query trifft
Termin-Titel) und Termin je Foto - innerhalb der Freigabe der Verbindung (Default-Deny), nur für
Personen, die Termine lesen dürfen, nie Termine/Fotos eines anderen Vereins."""
from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select

from app.claude_access.sources import photo_events
from app.models.entities import GalleryImage, Protocol
from tests.factories import make_event
from tests.test_claude_access import (  # noqa: F401 - Fixtures club, connector_settings, jpeg
    _call,
    _connection,
    _payload,
    _photo,
    club,
    connector_settings,
    jpeg,
)


@pytest.fixture
def snow(db, club):
    """Termin «Schneetag» mit einem Galeriefoto (Dateiname ohne Bezug), ein Termin gleichen Namens
    im fremden Verein mit dessen Foto, ein Protokollbild-Termin."""
    event = make_event(db, club["tenant"].id, "Schneetag Hoch-Ybrig", date(2026, 1, 17), date(2026, 1, 18))
    photo = _photo(db, club["tenant"].id, "IMG_4711.jpg")
    db.execute(GalleryImage.__table__.update().where(GalleryImage.stored_file_id == photo.id).values(event_id=event.id))
    foreign_event = make_event(db, club["other"].id, "Schneetag Fremd", date(2026, 1, 17))
    db.execute(GalleryImage.__table__.update().where(GalleryImage.stored_file_id == club["foreign_photo"].id)
               .values(event_id=foreign_event.id))
    # Vereins-Obergrenze «Termine» an (sonst gibt es keine Termin-Angaben über Fotos)
    from sqlalchemy import text

    db.execute(text("UPDATE claude_access_tenant SET area_events = true"))
    db.flush()
    return {"event": event, "photo": photo, "photo_id": str(photo.public_id), "event_id": str(event.public_id),
            "foreign_event_id": str(foreign_event.public_id)}


def _names(result) -> list[str]:
    assert not result.is_error, result.text
    return [item["dateiname"] for item in _payload(result)["fotos"]]


def test_search_by_event_title_id_and_date(db, club, snow):
    _row, access, _ = _connection(db, club["anna"], {"photos": {}})
    assert _names(_call(db, access, "photos_search", {"event": "schneetag"})) == ["IMG_4711.jpg"]
    assert _names(_call(db, access, "photos_search", {"event_id": snow["event_id"]})) == ["IMG_4711.jpg"]
    assert _names(_call(db, access, "photos_search", {"event_date": "2026-01-18"})) == ["IMG_4711.jpg"]
    assert _names(_call(db, access, "photos_search", {"event_date": "2026-01-19"})) == []
    assert _names(_call(db, access, "photos_search", {"event": "Sommerlager"})) == []
    # Freitext trifft den Termin-Titel zusätzlich zum Dateinamen
    found = _names(_call(db, access, "photos_search", {"query": "Hoch-Ybrig"}))
    assert found == ["IMG_4711.jpg"]
    assert "lager.jpg" in _names(_call(db, access, "photos_search", {"query": "lager"}))


def test_every_photo_carries_its_event(db, club, snow, jpeg):
    _row, access, _ = _connection(db, club["anna"], {"photos": {}})
    items = {item["dateiname"]: item for item in _payload(_call(db, access, "photos_search", {}))["fotos"]}
    termin = items["IMG_4711.jpg"]["termin"]
    assert termin == {"id": snow["event_id"], "titel": "Schneetag Hoch-Ybrig", "datum": "2026-01-17", "bis": "2026-01-18"}
    assert items["lager.jpg"]["termin"] is None
    image = _payload(_call(db, access, "photo_get_image", {"photo_id": snow["photo_id"]}))
    assert image["termin"]["id"] == snow["event_id"]


def test_event_link_never_widens_the_release(db, club, snow):
    # Nur das Album «Sommerlager» freigegeben: das Termin-Foto liegt nicht darin
    _row, access, _ = _connection(db, club["anna"], {"photos": {"album_ids": [str(club["album"].id)]}}, legacy=False)
    assert _names(_call(db, access, "photos_search", {"event": "Schneetag"})) == []
    assert _names(_call(db, access, "photos_search", {"query": "Schneetag"})) == []
    assert _call(db, access, "photo_get_image", {"photo_id": snow["photo_id"]}).reason == "not_found"
    # Termine-Bereich ist nicht nötig, aber Fotos ohne Freigabe zeigen nichts
    _r, nothing, _ = _connection(db, club["admin"], {"photos": {}}, legacy=False)
    assert _names(_call(db, nothing, "photos_search", {"event": "Schneetag"})) == []


def test_foreign_events_and_photos_stay_invisible(db, club, snow):
    _row, access, _ = _connection(db, club["anna"], {"photos": {}})
    assert _names(_call(db, access, "photos_search", {"event_id": snow["foreign_event_id"]})) == []
    assert "fremd.jpg" not in _names(_call(db, access, "photos_search", {"event": "Fremd"}))
    # Umgekehrt sieht der fremde Verein nur sein eigenes Foto
    _r, stranger, _ = _connection(db, club["stranger"], {"photos": {}})
    assert _names(_call(db, stranger, "photos_search", {"event": "Schneetag"})) == ["fremd.jpg"]


def test_without_event_read_right_no_titles_and_no_event_search(db, club, snow, monkeypatch):
    monkeypatch.setattr(photo_events, "events_readable", lambda principal: False)
    _row, access, _ = _connection(db, club["anna"], {"photos": {}})
    assert _names(_call(db, access, "photos_search", {"event": "Schneetag"})) == []
    assert _names(_call(db, access, "photos_search", {"event_id": snow["event_id"]})) == []
    items = _payload(_call(db, access, "photos_search", {}))["fotos"]
    assert all("termin" not in item for item in items)


def test_events_readable_follows_meetings_read(db, club, snow):
    from app.claude_access import policy
    from app.core.permissions import P

    _row, access, _ = _connection(db, club["anna"], {"photos": {}})
    principal = policy.resolve(db, access)
    assert photo_events.events_readable(principal) is principal.user.can(P.MEETINGS_READ)
    principal.user.permissions = frozenset(p for p in principal.user.permissions if p != P.MEETINGS_READ.value)
    assert not principal.user.can(P.MEETINGS_READ) and not photo_events.events_readable(principal)


def test_event_titles_are_masked(db, club, snow):
    db.execute(GalleryImage.__table__.update().where(GalleryImage.stored_file_id == snow["photo"].id).values(event_id=None))
    birthday = make_event(db, club["tenant"].id, "Geburtstag Anna Muster", date(2026, 2, 2))
    db.execute(GalleryImage.__table__.update().where(GalleryImage.stored_file_id == snow["photo"].id).values(event_id=birthday.id))
    db.flush()
    _row, access, _ = _connection(db, club["anna"], {"photos": {}})
    item = next(item for item in _payload(_call(db, access, "photos_search", {}))["fotos"] if item["dateiname"] == "IMG_4711.jpg")
    assert "Anna" not in item["termin"]["titel"] and "Muster" not in item["termin"]["titel"]


def test_protocol_images_link_through_their_protocol(db, club, snow):
    from tests.factories import make_protocol_element, make_protocol_element_block

    from app.models.entities import ProtocolImage, StoredFile

    event = make_event(db, club["tenant"].id, "Hauptversammlung", date(2026, 3, 1))
    db.execute(Protocol.__table__.update().where(Protocol.id == club["final"].id).values(event_id=event.id))
    element = make_protocol_element(db, club["final"].id, section_name="Bilder", sort_index=9)
    block = make_protocol_element_block(db, element.id, {}, element_type_code="image")
    stored = StoredFile(tenant_id=club["tenant"].id, original_name="hv.jpg", mime_type="image/jpeg", storage_path="uploads/hv.jpg")
    db.add(stored)
    db.flush()
    db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=stored.id))
    db.flush()
    _row, access, _ = _connection(db, club["anna"], {"photos": {"sources": ["protocol_image"]}})
    assert _names(_call(db, access, "photos_search", {"event": "Hauptversammlung"})) == ["hv.jpg"]
    assert db.scalar(select(Protocol.event_id).where(Protocol.id == club["final"].id)) == event.id


def test_event_details_follow_tenant_cap_and_connection_event_release(db, club, snow):
    from sqlalchemy import text

    # Verbindung mit Bereich «Termine», freigegeben nur Tag «Lager»: der Schneetag (ohne Tag) bleibt verborgen
    _row, access, _ = _connection(db, club["anna"], {"photos": {"all_photos": True}, "events": {"tags_any": ["Lager"]}}, legacy=False)
    db.execute(text("UPDATE claude_access_tenant SET area_events = true WHERE tenant_id = :t"), {"t": club["tenant"].id})
    db.flush()
    assert _names(_call(db, access, "photos_search", {"event": "Schneetag"})) == []
    item = next(i for i in _payload(_call(db, access, "photos_search", {}))["fotos"] if i["dateiname"] == "IMG_4711.jpg")
    assert item.get("termin") is None
    # Ohne Bereich «Termine» in der Verbindung, aber Verein hat Termine für Claude ausgeschaltet
    _r, plain, _ = _connection(db, club["admin"], {"photos": {}})
    db.execute(text("UPDATE claude_access_tenant SET area_events = false WHERE tenant_id = :t"), {"t": club["tenant"].id})
    db.flush()
    assert _names(_call(db, plain, "photos_search", {"event": "Schneetag"})) == []
    db.execute(text("UPDATE claude_access_tenant SET area_events = true WHERE tenant_id = :t"), {"t": club["tenant"].id})
    db.flush()
    assert _names(_call(db, plain, "photos_search", {"event": "Schneetag"})) == ["IMG_4711.jpg"]


@pytest.mark.parametrize(("source", "released", "visible"), [
    ("dropbox", False, False), ("dropbox", True, True), ("google_photos", True, False),
])
def test_event_search_keeps_cloud_import_block(db, club, snow, source, released, visible):
    """Merge 1.10.2/1.11: die Termin-Suche zeigt blockierte Cloud-Importe nicht (Google nie)."""
    from app.models.import_entities import ImportItem, ImportJob

    job = ImportJob(tenant_id=club["tenant"].id, source=source, status="done")
    db.add(job)
    db.flush()
    db.add(ImportItem(tenant_id=club["tenant"].id, job_id=job.id, path="c/1.jpg", kind="image", status="imported",
                      stored_file_id=snow["photo"].id))
    db.flush()
    _row, access, _ = _connection(db, club["anna"], {"photos": {"exclude_cloud_imports": not released, "all_photos": True}})
    expected = ["IMG_4711.jpg"] if visible else []
    assert _names(_call(db, access, "photos_search", {"event": "schneetag"})) == expected
    assert _names(_call(db, access, "photos_search", {"event_id": snow["event_id"]})) == expected
