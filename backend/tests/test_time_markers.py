"""Zeitmarker und Foto-Zuordnung auf die Minute (Plan 2026-11-27, Migrationen 0300 und 0355).

Schwerpunkte: Wanduhrzeit wie exif_taken_at (eCamp liefert +00:00, gemeint ist Lokalzeit),
Sommerzeitwechsel, die kürzesten passenden Aktivitäten je Foto (parallele Programme: alle gleich
kurzen), nie das Uploaddatum, über Mitternacht, fehlende Uhrzeit, Korrektur (Trigger), Neuberechnung bei
Markeränderungen, feste Zuordnung wie bei Terminen, Bestand (0355), CSV, Suche, Galerie-Filter,
Fotozähler, Mandantentrennung und Rechte."""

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
from app.schemas.connections import MarkerWrite
from app.schemas.files import FileBulkTimeMarkerLink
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
    # 25.10.2026: doppelte Stunde 02:00-03:00 - beide Marker passen auf die Wanduhrzeit, beide
    # 45 Minuten lang: gleich kurz → beide (parallel)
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
    free = _photo(db, tenant.id, taken=_floating(2026, 7, 15, 10, 0))
    # drei passen, die kürzeste gewinnt (Workshop 2 h vor Geländespiel 2.5 h vor SoLa 8 Tage)
    assert _links(db, both) == {"Workshop": "auto"}
    assert _links(db, night) == {"Nachtwache": "auto"}
    # ohne Aktivität zur Zeit: das Lager
    assert _links(db, free) == {"SoLa": "auto"}


def test_smallest_time_frame_wins_example_from_the_request(db):
    """Foto am 15.07. 11:00 → «Zaubertrank / Kräuterkunde» (10:00-12:00), nicht «Hauptlager»."""
    tenant = make_tenant(db)
    _marker(db, tenant.id, "Hauptlager", datetime(2026, 7, 7), datetime(2026, 7, 21), all_day=True)
    _marker(db, tenant.id, "Lagertag 15.07.", datetime(2026, 7, 15), datetime(2026, 7, 16), all_day=True)
    _marker(db, tenant.id, "Zaubertrank / Kräuterkunde", datetime(2026, 7, 15, 10), datetime(2026, 7, 15, 12))
    photo = _photo(db, tenant.id, taken=_floating(2026, 7, 15, 11))
    afternoon = _photo(db, tenant.id, taken=_floating(2026, 7, 15, 15))
    other_day = _photo(db, tenant.id, taken=_floating(2026, 7, 16, 11))
    assert _links(db, photo) == {"Zaubertrank / Kräuterkunde": "auto"}
    assert _links(db, afternoon) == {"Lagertag 15.07.": "auto"}
    assert _links(db, other_day) == {"Hauptlager": "auto"}


def test_parallel_programmes_link_all_equally_short_activities(db):
    """Parallele Programme (User-Entscheid 2026-11-29): gleich kurze passende Aktivitäten → alle, die
    übergeordneten (Lager, Wanderung über zwei Tage) nicht."""
    tenant = make_tenant(db)
    _marker(db, tenant.id, "Hauptlager", datetime(2026, 8, 1), datetime(2026, 8, 15), all_day=True)
    _marker(db, tenant.id, "Zweitageswanderung", datetime(2026, 8, 2, 8), datetime(2026, 8, 3, 17))
    groups = ["Knochenknacker", "Bigfoots", "Waldläufer", "Murmeltiere"]
    for group in groups:
        _marker(db, tenant.id, f"Zweitageswanderung {group}", datetime(2026, 8, 2, 9), datetime(2026, 8, 2, 11))
    photo = _photo(db, tenant.id, taken=_floating(2026, 8, 2, 10))
    assert _links(db, photo) == {f"Zweitageswanderung {group}": "auto" for group in groups}
    # gleich lang, aber verschoben: zählt ebenfalls (nur die Dauer entscheidet)
    _marker(db, tenant.id, "Kochen", datetime(2026, 8, 2, 9, 30), datetime(2026, 8, 2, 11, 30))
    assert set(_links(db, photo)) == {f"Zweitageswanderung {group}" for group in groups} | {"Kochen"}
    # eine kürzere verdrängt alle parallelen
    _marker(db, tenant.id, "Znüni", datetime(2026, 8, 2, 9, 45), datetime(2026, 8, 2, 10, 15))
    assert _links(db, photo) == {"Znüni": "auto"}
    # nach 11:00: nur noch die längere Wanderung
    later = _photo(db, tenant.id, taken=_floating(2026, 8, 2, 14))
    assert _links(db, later) == {"Zweitageswanderung": "auto"}


def test_manual_replaces_parallel_links_and_is_exclusive(db):
    tenant = make_tenant(db)
    first = _marker(db, tenant.id, "Gruppe A", datetime(2026, 8, 2, 9), datetime(2026, 8, 2, 11))
    second = _marker(db, tenant.id, "Gruppe B", datetime(2026, 8, 2, 9), datetime(2026, 8, 2, 11))
    photo = _photo(db, tenant.id, taken=_floating(2026, 8, 2, 10))
    assert _links(db, photo) == {"Gruppe A": "auto", "Gruppe B": "auto"}
    matching.set_manual(db, tenant.id, [photo.id], second.id, user_id=None)
    assert _links(db, photo) == {"Gruppe B": "manual"}
    # neue gleich kurze Aktivität: die feste Zuordnung bleibt allein
    _marker(db, tenant.id, "Gruppe C", datetime(2026, 8, 2, 9), datetime(2026, 8, 2, 11))
    assert _links(db, photo) == {"Gruppe B": "manual"}
    # umsetzen auf eine andere
    matching.set_manual(db, tenant.id, [photo.id], first.id, user_id=None)
    assert _links(db, photo) == {"Gruppe A": "manual"}
    # höchstens eine feste je Foto (Datenbank)
    with pytest.raises(Exception):
        with db.begin_nested():
            db.execute(
                text("INSERT INTO photo_time_marker_link (tenant_id, stored_file_id, marker_id, state) VALUES (:t, :f, :m, 'manual')"),
                {"t": tenant.id, "f": photo.id, "m": second.id},
            )
    matching.clear_manual(db, tenant.id, [photo.id])
    assert _links(db, photo) == {"Gruppe A": "auto", "Gruppe B": "auto", "Gruppe C": "auto"}


def test_upload_date_is_never_used(db):
    """Nur korrigierte Aufnahmezeit vor EXIF, nie created_at (Uploaddatum)."""
    tenant = make_tenant(db)
    _marker(db, tenant.id, "Postenlauf", datetime(2026, 7, 12, 9), datetime(2026, 7, 12, 11))
    _marker(db, tenant.id, "SoLa", datetime(2026, 7, 11), datetime(2026, 7, 19), all_day=True)
    uploaded_during = _photo(db, tenant.id)
    db.execute(text("UPDATE stored_file SET created_at = :at WHERE id = :id"), {"at": datetime(2026, 7, 12, 10, tzinfo=UTC), "id": uploaded_during.id})
    matching.relink_files(db, tenant.id, [uploaded_during.id])
    assert _links(db, uploaded_during) == {}
    # EXIF ausserhalb, Upload innerhalb: EXIF zählt (nur das Lager)
    exif_outside = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 14))
    db.execute(text("UPDATE stored_file SET created_at = :at WHERE id = :id"), {"at": datetime(2026, 7, 12, 10, tzinfo=UTC), "id": exif_outside.id})
    matching.relink_files(db, tenant.id, [exif_outside.id])
    assert _links(db, exif_outside) == {"SoLa": "auto"}
    # Korrektur geht vor EXIF
    exif_outside.capture_corrected_at, exif_outside.capture_corrected_has_time = _floating(2026, 7, 12, 10), True
    db.flush()
    assert _links(db, exif_outside) == {"Postenlauf": "auto"}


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


def test_correction_relinks_via_trigger(db):
    tenant = make_tenant(db)
    _marker(db, tenant.id, "Geländespiel", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    _marker(db, tenant.id, "Lagerfeuer", datetime(2026, 7, 12, 20), datetime(2026, 7, 12, 22))
    photo = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 15))
    assert _links(db, photo) == {"Geländespiel": "auto"}
    # Kamera ging 6 h nach: Korrektur auf 21:00 (wie capture_change_service/Datumsdialog)
    photo.capture_corrected_at, photo.capture_corrected_has_time = _floating(2026, 7, 12, 21), True
    db.flush()
    assert _links(db, photo) == {"Lagerfeuer": "auto"}
    # Rückgängig: Korrektur weg → wieder Geländespiel
    # wie image_metadata_service: ohne Datum keine Uhrzeit-Angabe (ck_stored_file_capture_corrected_time)
    photo.capture_corrected_at, photo.capture_corrected_has_time = None, False
    db.flush()
    assert _links(db, photo) == {"Geländespiel": "auto"}
    # Papierkorb: keine Zuordnung mehr
    photo.deleted_at = datetime.now(UTC)
    db.flush()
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


def test_smaller_marker_displaces_larger_and_falls_back(db):
    """Neuer, geänderter und gelöschter Marker: alle Fotos im alten ∪ neuen Zeitraum neu."""
    tenant = make_tenant(db)
    camp = _marker(db, tenant.id, "Hauptlager", datetime(2026, 7, 7), datetime(2026, 7, 21), all_day=True)
    morning = _photo(db, tenant.id, taken=_floating(2026, 7, 15, 10, 30))
    noon = _photo(db, tenant.id, taken=_floating(2026, 7, 15, 11, 30))
    assert _links(db, morning) == _links(db, noon) == {"Hauptlager": "auto"}
    # neue kleinere Aktivität verdrängt das Lager
    herbs = _marker(db, tenant.id, "Kräuterkunde", datetime(2026, 7, 15, 10), datetime(2026, 7, 15, 12))
    assert _links(db, morning) == _links(db, noon) == {"Kräuterkunde": "auto"}
    # verkürzt: das herausfallende Foto fällt aufs Lager zurück
    markers.update_marker(db, herbs, markers.MarkerInput("Kräuterkunde", datetime(2026, 7, 15, 10), datetime(2026, 7, 15, 11)))
    assert _links(db, morning) == {"Kräuterkunde": "auto"}
    assert _links(db, noon) == {"Hauptlager": "auto"}
    # gelöscht (hart): zurück aufs Lager (Trigger trg_time_marker_link_refill)
    markers.delete_marker(db, herbs)
    assert _links(db, morning) == {"Hauptlager": "auto"}
    # Tombstone aus dem Abgleich (deleted_at) über relink_markers: ebenso
    trip = _marker(db, tenant.id, "Ausflug", datetime(2026, 7, 15, 10), datetime(2026, 7, 15, 12))
    assert _links(db, morning) == {"Ausflug": "auto"}
    trip.deleted_at = datetime.now(UTC)
    db.flush()
    matching.relink_markers(db, tenant.id, [trip.id])
    assert _links(db, morning) == {"Hauptlager": "auto"}
    # Lager gelöscht: keine Zuordnung mehr
    markers.delete_marker(db, camp)
    assert _links(db, morning) == {} and _links(db, noon) == {}


def test_manual_link_like_events_survives_rule_and_returns_to_auto(db):
    tenant = make_tenant(db)
    camp = _marker(db, tenant.id, "Hauptlager", datetime(2026, 7, 7), datetime(2026, 7, 21), all_day=True)
    fire = _marker(db, tenant.id, "Lagerfeuer", datetime(2026, 7, 12, 20), datetime(2026, 7, 12, 22))
    photo = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 15))
    assert _links(db, photo) == {"Hauptlager": "auto"}
    # fest zuordnen, auch ohne passende Zeit (Kamerauhr falsch)
    matching.set_manual(db, tenant.id, [photo.id], fire.id, user_id=None)
    assert _links(db, photo) == {"Lagerfeuer": "manual"}
    # Neuberechnung (Marker neu, Korrektur) lässt die feste Zuordnung stehen
    _marker(db, tenant.id, "Geländespiel", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    photo.capture_corrected_at, photo.capture_corrected_has_time = _floating(2026, 7, 12, 14, 30), True
    db.flush()
    assert _links(db, photo) == {"Lagerfeuer": "manual"}
    # zurück an die Regel
    matching.clear_manual(db, tenant.id, [photo.id])
    assert _links(db, photo) == {"Geländespiel": "auto"}
    # feste Zuordnung zu einem gelöschten Marker fällt an die Regel zurück
    matching.set_manual(db, tenant.id, [photo.id], fire.id, user_id=None)
    markers.delete_marker(db, fire)
    assert _links(db, photo) == {"Geländespiel": "auto"}
    assert camp.id


def test_bulk_link_route_set_auto_and_tenant_checks(db):
    own, foreign = make_tenant(db, "Eigen"), make_tenant(db, "Fremd")
    manager = _user(db, own)
    _marker(db, own.id, "Hauptlager", datetime(2026, 7, 7), datetime(2026, 7, 21), all_day=True)
    fire = _marker(db, own.id, "Lagerfeuer", datetime(2026, 7, 12, 20), datetime(2026, 7, 12, 22))
    foreign_marker = _marker(db, foreign.id, "Fremd", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    photo = _photo(db, own.id, taken=_floating(2026, 7, 12, 15))
    video = _photo(db, own.id, taken=_floating(2026, 7, 12, 15), mime="video/mp4")
    foreign_photo = _photo(db, foreign.id, taken=_floating(2026, 7, 12, 15))
    db.add_all([GalleryImage(tenant_id=own.id, stored_file_id=photo.id), GalleryImage(tenant_id=own.id, stored_file_id=video.id)])
    db.flush()
    result = file_routes.bulk_link_time_marker(
        FileBulkTimeMarkerLink(file_ids=[photo.public_id, video.public_id, foreign_photo.public_id], mode="set", time_marker_id=fire.id),
        db=db, user=manager,
    )
    assert result.updated_ids == [photo.public_id]
    assert set(result.not_found_ids) == {video.public_id, foreign_photo.public_id}
    assert _links(db, photo) == {"Lagerfeuer": "manual"}
    assert _links(db, foreign_photo) == {"Fremd": "auto"}
    # fremde Aktivität: 404
    with pytest.raises(HTTPException) as error:
        file_routes.bulk_link_time_marker(
            FileBulkTimeMarkerLink(file_ids=[photo.public_id], mode="set", time_marker_id=foreign_marker.id), db=db, user=manager,
        )
    assert error.value.status_code == 404
    # ohne Fotos verwalten: 403 (wie «Termin»)
    reader = make_current_user(own.id, role="reader", permissions=frozenset({"photos.read", "time_markers.manage"}))
    with pytest.raises(HTTPException) as error:
        file_routes.bulk_link_time_marker(FileBulkTimeMarkerLink(file_ids=[photo.public_id], mode="auto"), db=db, user=reader)
    assert error.value.status_code == 403
    file_routes.bulk_link_time_marker(FileBulkTimeMarkerLink(file_ids=[photo.public_id], mode="auto"), db=db, user=manager)
    assert _links(db, photo) == {"Hauptlager": "auto"}
    with pytest.raises(ValueError):
        FileBulkTimeMarkerLink(file_ids=[photo.public_id], mode="set")


def test_search_finds_photo_by_activity_title(db):
    tenant = make_tenant(db)
    _marker(db, tenant.id, "Seilbrückenbau", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    photo = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 15))
    # Keywords (0217) bleiben neben dem Aktivitätstitel im Suchdokument (0300 baut auf dem Stand 0260 auf)
    db.execute(text("UPDATE stored_file SET keywords = ARRAY['zeltplatz'] WHERE id = :id"), {"id": photo.id})
    db.flush()
    terms = db.scalar(text("SELECT strong_terms FROM photo_search_doc WHERE stored_file_id = :id"), {"id": photo.id})
    assert {"seilbruckenbau", "zeltplatz"} <= set(terms)


def test_search_follows_the_assigned_activities(db):
    """Suche folgt der Regel: nur die Titel der zugeordneten (kürzesten) Aktivitäten, bei parallelen
    Programmen alle."""
    tenant = make_tenant(db)
    _marker(db, tenant.id, "Hauptlager", datetime(2026, 7, 7), datetime(2026, 7, 21), all_day=True)
    photo = _photo(db, tenant.id, taken=_floating(2026, 7, 15, 11))

    def terms():
        return set(db.scalar(text("SELECT strong_terms FROM photo_search_doc WHERE stored_file_id = :id"), {"id": photo.id}) or [])

    assert "hauptlager" in terms()
    herbs = _marker(db, tenant.id, "Kräuterkunde", datetime(2026, 7, 15, 10), datetime(2026, 7, 15, 12))
    assert "krauterkunde" in terms() and "hauptlager" not in terms()
    potions = _marker(db, tenant.id, "Zaubertrank", datetime(2026, 7, 15, 10), datetime(2026, 7, 15, 12))
    assert {"krauterkunde", "zaubertrank"} <= terms() and "hauptlager" not in terms()
    markers.delete_marker(db, herbs)
    markers.delete_marker(db, potions)
    assert "hauptlager" in terms() and "krauterkunde" not in terms()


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
        lambda: routes.file_markers(foreign_photo.public_id, db=db, user=admin),
        lambda: file_routes._visible_time_marker(db, admin, foreign_marker.id),
    ):
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 404


def test_photo_detail_route_lists_only_the_shortest_activities(db):
    tenant = make_tenant(db)
    reader = make_current_user(tenant.id, role="reader", permissions=frozenset({"photos.read"}))
    _marker(db, tenant.id, "Hauptlager", datetime(2026, 7, 7), datetime(2026, 7, 21), all_day=True)
    _marker(db, tenant.id, "Geländespiel", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    photo = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 15))
    db.add(GalleryImage(tenant_id=tenant.id, stored_file_id=photo.id))
    db.flush()
    listed = routes.file_markers(photo.public_id, db=db, user=reader)
    assert [(item.marker.title, item.state) for item in listed] == [("Geländespiel", "auto")]
    # keine Entscheidungsrechte mehr in der Antwort (Knöpfe entfallen)
    assert "can_decide" not in listed[0].model_dump()
    assert not hasattr(routes, "decide_file_marker")
    # parallel: beide gleich kurzen, nach Titel
    _marker(db, tenant.id, "Bastelecke", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    listed = routes.file_markers(photo.public_id, db=db, user=reader)
    assert [item.marker.title for item in listed] == ["Bastelecke", "Geländespiel"]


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
        on_photo = routes.file_markers(gallery.public_id, db=db, user=admin)
        visible = FileService().list_tenant_files(
            db, tenant.id, only_images=True, time_marker_id=game.id,
            readable_assignment_ids=context_visibility_service.readable_assignment_ids(db, admin),
        )
        return listed.items[0].photo_count, single.photo_count, on_photo[0].marker.photo_count, len(visible)

    assert counts() == (2, 2, 2, 2)
    monkeypatch.setattr(context_visibility_service, "readable_assignment_ids", lambda db_, user: set())
    assert counts() == (1, 1, 1, 1)


def test_counts_and_gallery_follow_the_assigned_activities(db):
    """Fotozähler und Galerie-Filter: je Aktivität nur Fotos mit dieser Aktivität als Zuordnung -
    eine kleinere Aktivität nimmt dem Lager Fotos weg (User-Entscheid: so lassen); ein parallel
    zugeordnetes Foto zählt bei jeder der parallelen Aktivitäten."""
    from app.services.file_service import FileService

    tenant = make_tenant(db)
    admin = _user(db, tenant)
    camp = _marker(db, tenant.id, "Lager", datetime(2026, 7, 11), datetime(2026, 7, 19), all_day=True)
    game = _marker(db, tenant.id, "Geländespiel", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    photos = [_photo(db, tenant.id, taken=_floating(2026, 7, 12, hour)) for hour in (10, 15, 15)]
    db.add_all([GalleryImage(tenant_id=tenant.id, stored_file_id=stored.id) for stored in photos])
    db.flush()

    def state():
        page = routes.list_markers(db=db, user=admin, source_id=None, origin="all", kind=None, q=None, date_from=None, date_to=None, limit=10, offset=0)
        listed = {item.title: item.photo_count for item in page.items}
        gallery = {
            marker.title: len(FileService().list_tenant_files(db, tenant.id, only_images=True, time_marker_id=marker.id))
            for marker in (camp, game) if marker.title in listed
        }
        return listed, gallery

    assert state() == ({"Lager": 1, "Geländespiel": 2}, {"Lager": 1, "Geländespiel": 2})
    craft = _marker(db, tenant.id, "Bastelecke", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 16))
    page = routes.list_markers(db=db, user=admin, source_id=None, origin="all", kind=None, q=None, date_from=None, date_to=None, limit=10, offset=0)
    assert {item.title: item.photo_count for item in page.items} == {"Lager": 1, "Geländespiel": 2, "Bastelecke": 2}
    assert len(FileService().list_tenant_files(db, tenant.id, only_images=True, time_marker_id=craft.id)) == 2
    markers.delete_marker(db, craft)
    markers.delete_marker(db, game)
    assert state() == ({"Lager": 3}, {"Lager": 3})


def test_delete_tenant_with_activities_and_linked_photos(db):
    """Security-Review 0355: der Lösch-Trigger darf beim Löschen eines Vereins nichts für den schon
    gelöschten Mandanten neu anlegen (Kaskaden tenant → Link/Datei/Marker in beliebiger Reihenfolge)."""
    from app.services.admin_tenant_service import AdminTenantService

    tenant, other = make_tenant(db, "Weg"), make_tenant(db, "Bleibt")
    _marker(db, tenant.id, "Hauptlager", datetime(2026, 7, 7), datetime(2026, 7, 21), all_day=True)
    herbs = _marker(db, tenant.id, "Kräuterkunde", datetime(2026, 7, 15, 10), datetime(2026, 7, 15, 12))
    photos = [_photo(db, tenant.id, taken=_floating(2026, 7, 15, 11)) for _ in range(3)]
    matching.set_manual(db, tenant.id, [photos[0].id], herbs.id, user_id=None)
    _marker(db, other.id, "Fremd", datetime(2026, 7, 15, 10), datetime(2026, 7, 15, 12))
    kept = _photo(db, other.id, taken=_floating(2026, 7, 15, 11))
    tenant_id = tenant.id
    assert AdminTenantService().delete_tenant(db, tenant_id)
    assert db.scalar(text("SELECT count(*) FROM photo_time_marker_link WHERE tenant_id = :t"), {"t": tenant_id}) == 0
    assert db.scalar(text("SELECT count(*) FROM time_marker WHERE tenant_id = :t"), {"t": tenant_id}) == 0
    assert _links(db, kept) == {"Fremd": "auto"}


def test_list_previews_follow_the_callers_reach(db, box, monkeypatch):
    """Termin › Aktivitäten (Design 53288f050355, 1.12): ``previews=n`` liefert bis zu n
    Vorschaubilder je Aktivität - nur Fotos, die der Zähler auch zählt (Reichweite der Person),
    älteste Aufnahme zuerst; ohne Parameter bleibt die Liste leer."""
    from app.services import context_visibility_service

    tenant = box["tenant"]
    admin = _user(db, tenant)
    _marker(db, tenant.id, "Postenlauf", datetime(2026, 7, 12, 14), datetime(2026, 7, 12, 17))
    gallery = [_photo(db, tenant.id, taken=_floating(2026, 7, 12, 14, minute)) for minute in (50, 10, 30)]
    db.add_all([GalleryImage(tenant_id=tenant.id, stored_file_id=stored.id) for stored in gallery])
    submitted = _photo(db, tenant.id, taken=_floating(2026, 7, 12, 14, 0))
    upload = SubmissionUpload(assignment_id=box["assignment"].id, event_id=box["event"].id, status="submitted", submitted_at=datetime.now(UTC))
    db.add(upload)
    db.flush()
    db.add(SubmissionUploadFile(upload_id=upload.id, stored_file_id=submitted.id, sort_index=0))
    db.flush()

    def previews(count: int) -> list[str]:
        page = routes.list_markers(db=db, user=admin, source_id=None, origin="all", kind=None, q=None, date_from=date(2026, 7, 12),
                                   date_to=date(2026, 7, 12), limit=10, offset=0, previews=count)
        return page.items[0].preview_thumbnail_urls

    def url(stored: StoredFile) -> str:
        return f"/api/stored-files/{stored.public_id}/thumbnail"

    assert previews(0) == []
    assert previews(2) == [url(submitted), url(gallery[1])]
    monkeypatch.setattr(context_visibility_service, "readable_assignment_ids", lambda db_, user: set())
    assert previews(3) == [url(gallery[1]), url(gallery[2]), url(gallery[0])]



@pytest.mark.parametrize("params", [{"date_to": "9999-12-31"}, {"date_from": "0001-01-01"}])
def test_list_filters_at_date_limits_do_not_crash(db, box, params):
    """Datumsfilter an den Grenzen des Datentyps: 422 statt 500 (OverflowError bei «Enddatum + 1 Tag»)."""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.core.db import get_db
    from app.core.security import get_current_user

    user = _user(db, box["tenant"])
    app = FastAPI()
    app.include_router(routes.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: user
    response = TestClient(app, raise_server_exceptions=False).get("/api/time-markers", params=params)
    assert response.status_code == 422, response.text
