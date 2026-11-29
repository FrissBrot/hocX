"""Zeitmarker und Foto-Zuordnung auf die Minute (Plan 2026-11-27, Migration 0300).

Schwerpunkte: Wanduhrzeit wie exif_taken_at (eCamp liefert +00:00, gemeint ist Lokalzeit),
Sommerzeitwechsel, Überschneidungen, über Mitternacht, fehlende Uhrzeit, Korrektur (Trigger),
manuelle Entscheide, CSV, Suche, Galerie-Filter, Mandantentrennung und Rechte."""

from __future__ import annotations

import io
import uuid
from datetime import UTC, date, datetime

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import select, text

from app.api.routes import files as file_routes
from app.api.routes import time_markers as routes
from app.models.connection_entities import PhotoTimeMarkerLink, TimeMarker
from app.models.entities import GalleryImage, StoredFile, SubmissionUpload, SubmissionUploadFile
from app.schemas.connections import FileMarkerDecision, MarkerWrite
from app.services.connections import markers, matching
from app.services.connections.providers.ecamp3 import wall_clock
from tests.factories import make_app_user, make_current_user, make_tenant
from tests.test_submission_done_notifications import box  # noqa: F401 (Fixture)
from tests.test_tenant_rls import as_app


def _floating(*parts: int) -> datetime:
    """Wanduhrzeit wie exif_taken_at: lokale Uhrzeit im UTC-Feld."""
    return datetime(*parts, tzinfo=UTC)


def _photo(db, tenant_id: int, *, taken: datetime | None = None, corrected: datetime | None = None, has_time: bool = True,
           estimated: date | None = None, mime: str = "image/jpeg") -> StoredFile:
    stored = StoredFile(
        tenant_id=tenant_id, original_name=f"{uuid.uuid4().hex[:8]}.jpg", mime_type=mime, storage_path=f"uploads/{uuid.uuid4().hex}.jpg",
        exif_taken_at=taken, capture_corrected_at=corrected, capture_corrected_has_time=has_time if corrected else False,
        estimated_taken_on=estimated,
    )
    db.add(stored)
    db.flush()
    return stored


def _marker(db, tenant_id: int, title: str, start: datetime, end: datetime, *, all_day: bool = False) -> TimeMarker:
    return markers.create_marker(db, tenant_id, markers.MarkerInput(title, start, end, all_day=all_day), user_id=None)


def _links(db, stored: StoredFile) -> dict[str, str]:
    rows = db.execute(
        select(TimeMarker.title, PhotoTimeMarkerLink.state)
        .join(TimeMarker, TimeMarker.id == PhotoTimeMarkerLink.marker_id)
        .where(PhotoTimeMarkerLink.stored_file_id == stored.id)
    ).all()
    return {title: state for title, state in rows}


def _user(db, tenant, role="admin", **kwargs):
    account = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id, role_code=role)
    return make_current_user(tenant.id, role=role, user_id=account.id, **kwargs)


# --- Zeitzone / Wanduhrzeit -------------------------------------------------------------------


def test_ecamp_utc_suffix_is_wall_clock_not_converted():
    # eCamp schreibt Lokalzeit als «UTC»: 14:00+00:00 heisst 14:00 im Lager, nicht 16:00
    assert wall_clock("2026-07-12T14:00:00+00:00") == datetime(2026, 7, 12, 14, 0)
    assert wall_clock("2026-01-12T14:00:00+00:00") == datetime(2026, 1, 12, 14, 0)
    # ein künftiger echter Offset würde ebenfalls nicht umgerechnet
    assert wall_clock("2026-07-12T14:00:00+02:00") == datetime(2026, 7, 12, 14, 0)


def test_summer_and_winter_photo_matches_same_wall_time(db):
    tenant = make_tenant(db)
    summer = _marker(db, tenant.id, "Sommer", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    winter = _marker(db, tenant.id, "Winter", datetime(2026, 1, 12, 14), datetime(2026, 1, 12, 16))
    in_summer = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 14, 5))
    in_winter = _photo(db, tenant.id, taken=_floating(2026, 1, 12, 15, 59))
    before = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 13, 59))
    at_end = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 16, 0))  # halboffen: Ende zählt nicht
    assert _links(db, in_summer) == {"Sommer": "auto"}
    assert _links(db, in_winter) == {"Winter": "auto"}
    assert _links(db, before) == {} and _links(db, at_end) == {}
    assert summer.starts_at.hour == 14 and winter.starts_at.hour == 14  # gespeichert ohne Umrechnung


def test_dst_spring_forward_and_fall_back(db):
    tenant = make_tenant(db)
    # 29.3.2026: 02:00 → 03:00 (Europe/Zurich). Aktivität 01:30-03:30 Wanduhr, Foto 03:10 Wanduhr
    _marker(db, tenant.id, "Nachtgeländespiel", datetime(2026, 3, 29, 1, 30), datetime(2026, 3, 29, 3, 30))
    spring = _photo(db, tenant.id, taken=_floating(2026, 3, 29, 3, 10))
    assert _links(db, spring) == {"Nachtgeländespiel": "auto"}
    # 25.10.2026: doppelte Stunde 02:00-03:00 - beide Marker mit dieser Wanduhrzeit, keiner bevorzugt
    _marker(db, tenant.id, "Wache A", datetime(2026, 10, 25, 2, 0), datetime(2026, 10, 25, 2, 45))
    _marker(db, tenant.id, "Wache B", datetime(2026, 10, 25, 2, 15), datetime(2026, 10, 25, 3, 0))
    fall = _photo(db, tenant.id, taken=_floating(2026, 10, 25, 2, 30))
    assert _links(db, fall) == {"Wache A": "auto", "Wache B": "auto"}


# --- Zuordnungsregeln -------------------------------------------------------------------------


def test_overlap_overnight_and_all_day(db):
    tenant = make_tenant(db)
    _marker(db, tenant.id, "Geländespiel", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16, 30))
    _marker(db, tenant.id, "Workshop", datetime(2026, 7, 12, 15), datetime(2026, 7, 12, 17))
    _marker(db, tenant.id, "Nachtwache", datetime(2026, 7, 13, 22), datetime(2026, 7, 14, 2))
    _marker(db, tenant.id, "SoLa", datetime(2026, 7, 11), datetime(2026, 7, 19), all_day=True)
    both = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 15, 30))
    night = _photo(db, tenant.id, taken=_floating(2026, 7, 14, 1, 0))
    assert _links(db, both) == {"Geländespiel": "auto", "Workshop": "auto", "SoLa": "auto"}
    assert _links(db, night) == {"Nachtwache": "auto", "SoLa": "auto"}


def test_unreliable_times_never_link_to_activities(db):
    tenant = make_tenant(db)
    _marker(db, tenant.id, "Geländespiel", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    _marker(db, tenant.id, "SoLa", datetime(2026, 7, 11), datetime(2026, 7, 19), all_day=True)
    estimated = _photo(db, tenant.id, estimated=date(2026, 7, 12))
    upload_only = _photo(db, tenant.id)
    date_only = _photo(db, tenant.id, corrected=_floating(2026, 7, 12, 12), has_time=False)
    video = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 15), mime="video/mp4")
    assert _links(db, estimated) == {} and _links(db, upload_only) == {} and _links(db, video) == {}
    # reines Datum: nur das ganztägige Lager, keine Aktivität
    assert _links(db, date_only) == {"SoLa": "auto"}


def test_correction_relinks_via_trigger_and_keeps_manual_decisions(db):
    tenant = make_tenant(db)
    game = _marker(db, tenant.id, "Geländespiel", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    fire = _marker(db, tenant.id, "Lagerfeuer", datetime(2026, 7, 12, 20), datetime(2026, 7, 12, 22))
    photo = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 15))
    other = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 15, 30))
    assert _links(db, photo) == {"Geländespiel": "auto"}
    matching.set_decision(db, tenant.id, other.id, game.id, "rejected", user_id=None)
    # Kamera ging 6 h nach: Korrektur auf 21:00 (wie capture_change_service/Datumsdialog)
    photo.capture_corrected_at, photo.capture_corrected_has_time = _floating(2026, 7, 12, 21), True
    other.capture_corrected_at, other.capture_corrected_has_time = _floating(2026, 7, 12, 15, 45), True
    db.flush()
    assert _links(db, photo) == {"Lagerfeuer": "auto"}
    # abgelehnt bleibt abgelehnt, auch nach Neuberechnung
    assert _links(db, other) == {"Geländespiel": "rejected"}
    # Rückgängig: Korrektur weg → wieder Geländespiel
    # wie image_metadata_service: ohne Datum keine Uhrzeit-Angabe (ck_stored_file_capture_corrected_time)
    photo.capture_corrected_at, photo.capture_corrected_has_time = None, False
    db.flush()
    assert _links(db, photo) == {"Geländespiel": "auto"}
    # bestätigt (auch ohne passende Zeit) überlebt eine Markeränderung
    matching.set_decision(db, tenant.id, photo.id, fire.id, "confirmed", user_id=None)
    markers.update_marker(db, game, markers.MarkerInput("Geländespiel", datetime(2026, 7, 12, 9), datetime(2026, 7, 12, 10)))
    assert _links(db, photo) == {"Lagerfeuer": "confirmed"}
    # Entscheid aufheben → wieder Regel
    matching.set_decision(db, tenant.id, photo.id, fire.id, "auto", user_id=None)
    assert _links(db, photo) == {}


def test_marker_change_only_touches_its_window(db):
    tenant = make_tenant(db)
    marker = _marker(db, tenant.id, "Postenlauf", datetime(2026, 7, 13, 9), datetime(2026, 7, 13, 11))
    photo = _photo(db, tenant.id, taken=_floating(2026, 7, 13, 12))
    assert _links(db, photo) == {}
    markers.update_marker(db, marker, markers.MarkerInput("Postenlauf", datetime(2026, 7, 13, 9), datetime(2026, 7, 13, 12, 30)))
    assert _links(db, photo) == {"Postenlauf": "auto"}
    markers.delete_marker(db, marker)
    assert _links(db, photo) == {}


def test_search_finds_photo_by_activity_title(db):
    tenant = make_tenant(db)
    _marker(db, tenant.id, "Seilbrückenbau", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    photo = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 15))
    # Keywords (0217) bleiben neben dem Aktivitätstitel im Suchdokument (0300 baut auf dem Stand 0260 auf)
    db.execute(text("UPDATE stored_file SET keywords = ARRAY['zeltplatz'] WHERE id = :id"), {"id": photo.id})
    db.flush()
    terms = db.scalar(text("SELECT strong_terms FROM photo_search_doc WHERE stored_file_id = :id"), {"id": photo.id})
    assert {"seilbruckenbau", "zeltplatz"} <= set(terms)


# --- CSV ----------------------------------------------------------------------------------------


def test_csv_parse_and_import(db):
    tenant = make_tenant(db)
    raw = (
        "Titel;Beginn;Ende;Ort\n"
        "Geländespiel;12.07.2026 14:00;12.07.2026 16:30;Wald\n"
        "SoLa;11.07.2026;18.07.2026;\n"
        ";12.07.2026 10:00;12.07.2026 11:00;\n"
        "Kaputt;32.07.2026 10:00;;\n"
        "Rückwärts;12.07.2026 10:00;12.07.2026 09:00;\n"
    ).encode("utf-8")
    preview = markers.parse_csv(raw)
    assert [row.error for row in preview.rows] == [None, None, "title_required", "invalid_date", "end_before_start"]
    sola = preview.rows[1]
    assert sola.all_day and sola.ends_at == datetime(2026, 7, 19)
    result = markers.import_csv(db, tenant.id, preview, user_id=None)
    assert result == {"created": 2, "skipped": 0, "invalid": 3}
    # zweiter Import derselben Datei legt nichts doppelt an
    assert markers.import_csv(db, tenant.id, markers.parse_csv(raw), user_id=None)["skipped"] == 2


def test_csv_rejects_missing_columns_and_size():
    with pytest.raises(markers.MarkerError) as error:
        markers.parse_csv(b"foo,bar\n1,2\n")
    assert error.value.code == "csv_columns_missing"
    with pytest.raises(markers.MarkerError):
        markers.parse_csv(b"x" * (markers.CSV_MAX_BYTES + 1))


def test_csv_routes_preview_and_import(db):
    tenant = make_tenant(db)
    user = _user(db, tenant)
    content = b"title,start,end\nWanderung,2026-07-15 08:00,2026-07-15 17:00\n"
    preview = routes.preview_csv(file=UploadFile(io.BytesIO(content), filename="a.csv"), user=user)
    assert preview.valid == 1 and preview.rows[0].starts_at == "2026-07-15T08:00"
    result = routes.import_csv(file=UploadFile(io.BytesIO(content), filename="a.csv"), db=db, user=user)
    assert result.created == 1


# --- Routen, Rechte, Mandanten ------------------------------------------------------------------


def test_marker_routes_and_rights(db):
    tenant = make_tenant(db)
    admin = _user(db, tenant)
    payload = MarkerWrite(title="Abschlussabend", starts_at="2026-07-17T19:00", ends_at="2026-07-17T23:30", location="Zelt")
    created = routes.create_marker(payload, db=db, user=admin)
    assert created.starts_at == "2026-07-17T19:00" and created.editable
    reader = make_current_user(tenant.id, role="reader", permissions=frozenset({"meetings.read"}))
    with pytest.raises(HTTPException) as error:
        routes.list_markers(db=db, user=reader, source_id=None, origin="all", kind=None, q=None, date_from=None, date_to=None, limit=10, offset=0)
    assert error.value.status_code == 403
    viewer = make_current_user(tenant.id, role="reader", permissions=frozenset({"photos.read"}))
    page = routes.list_markers(db=db, user=viewer, source_id=None, origin="all", kind=None, q="abschluss", date_from=None, date_to=None, limit=10, offset=0)
    assert [item.title for item in page.items] == ["Abschlussabend"]
    # Eigenes Recht «Aktivitäten verwalten» (0301): Fotos verwalten allein genügt nicht
    photo_manager = make_current_user(tenant.id, role="writer", permissions=frozenset({"photos.read", "photos.manage"}))
    for denied in (viewer, photo_manager):
        with pytest.raises(HTTPException) as error:
            routes.create_marker(payload, db=db, user=denied)
        assert error.value.status_code == 403
    activity_manager = make_current_user(tenant.id, role="writer", permissions=frozenset({"photos.read", "time_markers.manage"}))
    assert routes.create_marker(payload, db=db, user=activity_manager).title == "Abschlussabend"
    bad = MarkerWrite(title="x", starts_at="2026-07-17T19:00", ends_at="2026-07-17T18:00")
    with pytest.raises(HTTPException) as error:
        routes.create_marker(bad, db=db, user=admin)
    assert error.value.detail["code"] == "end_before_start"


def test_foreign_marker_and_photo_ids_are_404(db):
    own, foreign = make_tenant(db, "Eigener"), make_tenant(db, "Fremder")
    admin = _user(db, own)
    foreign_marker = _marker(db, foreign.id, "Fremd", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    foreign_photo = _photo(db, foreign.id, taken=_floating(2026, 7, 12, 15))
    own_photo = _photo(db, own.id, taken=_floating(2026, 7, 12, 15))
    # fremde Marker passen nie auf eigene Fotos
    assert _links(db, own_photo) == {}
    for call in (
        lambda: routes.get_marker(foreign_marker.id, db=db, user=admin),
        lambda: routes.update_marker(foreign_marker.id, MarkerWrite(title="x", starts_at="2026-07-12T14:00", ends_at="2026-07-12T15:00"), db=db, user=admin),
        lambda: routes.delete_marker(foreign_marker.id, db=db, user=admin),
        lambda: routes.decide_file_marker(own_photo.public_id, foreign_marker.id, FileMarkerDecision(state="confirmed"), db=db, user=admin),
        lambda: routes.file_markers(foreign_photo.public_id, db=db, user=admin, include_rejected=False),
        lambda: file_routes._visible_time_marker(db, admin, foreign_marker.id),
    ):
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 404


def test_photo_detail_decisions_route(db):
    tenant = make_tenant(db)
    admin = _user(db, tenant)
    game = _marker(db, tenant.id, "Geländespiel", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    photo = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 15))
    listed = routes.file_markers(photo.public_id, db=db, user=admin, include_rejected=False)
    assert [(item.marker.title, item.state) for item in listed] == [("Geländespiel", "auto")]
    after = routes.decide_file_marker(photo.public_id, game.id, FileMarkerDecision(state="rejected"), db=db, user=admin)
    assert [(item.marker.title, item.state) for item in after] == [("Geländespiel", "rejected")]
    assert routes.file_markers(photo.public_id, db=db, user=admin, include_rejected=False) == []


def test_external_marker_is_read_only(db):
    tenant = make_tenant(db)
    marker = _marker(db, tenant.id, "Extern", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    marker.origin = "external"
    with pytest.raises(markers.MarkerError) as error:
        markers.update_marker(db, marker, markers.MarkerInput("x", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 15)))
    assert error.value.code == "managed_externally"


def test_rls_hides_foreign_markers_and_links(db):
    own, foreign = make_tenant(db, "A"), make_tenant(db, "B")
    _marker(db, own.id, "Eigen", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    other = _marker(db, foreign.id, "Fremd", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    foreign_photo = _photo(db, foreign.id, taken=_floating(2026, 7, 12, 15))
    # IDs vor dem Rollenwechsel lesen: as_app verwirft den Objektzustand, und die fremde Zeile
    # liesse sich unter RLS nicht mehr nachladen
    other_id, foreign_photo_id = other.id, foreign_photo.id
    assert _links(db, foreign_photo) == {"Fremd": "auto"}
    with as_app(db, own.id):
        titles = set(db.scalars(select(TimeMarker.title)))
        assert titles == {"Eigen"}
        assert db.scalar(select(PhotoTimeMarkerLink.marker_id).where(PhotoTimeMarkerLink.marker_id == other_id)) is None
        assert db.scalar(select(PhotoTimeMarkerLink.marker_id).where(PhotoTimeMarkerLink.stored_file_id == foreign_photo_id)) is None


def test_link_trigger_rejects_cross_tenant_rows(db):
    own, foreign = make_tenant(db, "A"), make_tenant(db, "B")
    marker = _marker(db, own.id, "Eigen", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    foreign_photo = _photo(db, foreign.id)
    with pytest.raises(Exception):
        with db.begin_nested():
            db.execute(
                text("INSERT INTO photo_time_marker_link (tenant_id, stored_file_id, marker_id) VALUES (:t, :f, :m)"),
                {"t": own.id, "f": foreign_photo.id, "m": marker.id},
            )


def test_gallery_filter_by_activity(db):
    tenant = make_tenant(db)
    admin = _user(db, tenant, permissions=None)
    game = _marker(db, tenant.id, "Geländespiel", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    inside = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 15))
    outside = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 18))
    # Die Übersicht zeigt nur Dateien mit Herkunft (hier: Galerie-Upload), keine nackten stored_file-Zeilen
    db.add_all([GalleryImage(tenant_id=tenant.id, stored_file_id=stored.id) for stored in (inside, outside)])
    db.flush()
    from app.services.file_service import FileService

    assert len(FileService().list_tenant_files(db, tenant.id, only_images=True)) == 2

    items = FileService().list_tenant_files(db, tenant.id, only_images=True, time_marker_id=game.id)
    assert [item.id for item in items] == [inside.public_id]
    assert file_routes._visible_time_marker(db, admin, game.id) == game.id


def test_photo_count_follows_the_callers_reach(db, box, monkeypatch):
    """Security-Review 1.7 (H5): der Fotozähler einer Aktivität zählt nur Fotos, die die Fotoliste
    der Person auch zeigt - bei Reichweite «nur zugewiesene» keine Abgabe-Fotos fremder Aufträge."""
    from app.services import context_visibility_service
    from app.services.file_service import FileService

    tenant = box["tenant"]
    admin = _user(db, tenant)
    game = _marker(db, tenant.id, "Geländespiel", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    gallery = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 15))
    submitted = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 15, 30))
    orphan = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 15, 45))  # ohne Herkunft: in keiner Liste
    db.add(GalleryImage(tenant_id=tenant.id, stored_file_id=gallery.id))
    upload = SubmissionUpload(assignment_id=box["assignment"].id, event_id=box["event"].id, status="submitted", submitted_at=datetime.now(UTC))
    db.add(upload)
    db.flush()
    db.add(SubmissionUploadFile(upload_id=upload.id, stored_file_id=submitted.id, sort_index=0))
    db.flush()
    assert set(_links(db, orphan)) == {"Geländespiel"}

    def counts():
        listed = routes.list_markers(db=db, user=admin, source_id=None, origin="all", kind=None, q=None, date_from=None, date_to=None, limit=10, offset=0)
        single = routes.get_marker(game.id, db=db, user=admin)
        on_photo = routes.file_markers(gallery.public_id, db=db, user=admin, include_rejected=False)
        visible = FileService().list_tenant_files(
            db, tenant.id, only_images=True, time_marker_id=game.id,
            readable_assignment_ids=context_visibility_service.readable_assignment_ids(db, admin),
        )
        return listed.items[0].photo_count, single.photo_count, on_photo[0].marker.photo_count, len(visible)

    assert counts() == (2, 2, 2, 2)
    monkeypatch.setattr(context_visibility_service, "readable_assignment_ids", lambda db_, user: set())
    assert counts() == (1, 1, 1, 1)
