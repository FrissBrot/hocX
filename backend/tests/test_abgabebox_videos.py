"""Videos aus der Abgabebox (1.10, Migration 0410).

- ``abgabebox_register_video`` (SECURITY DEFINER) legt die video_asset-Zeile nur für ein Video des
  Mandanten hinter dem gebundenen Upload-Link an, das in einer seiner Abgaben eingereicht wurde,
  und übernimmt den Vereins-Schalter «Abspielkopien».
- Verarbeitung und Auslieferung: der media-worker liest das Original aus dem Namespace der
  Abgabebox, Abspielen/Download/ZIP wie bei Galerie-Videos (Standort nur für Berechtigte).
- Grenze je Abgabe: Videos nach max_video_size_mb, alles andere nach max_file_size_mb.
"""
from __future__ import annotations

import asyncio
import zipfile
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app import scanner
from app.api.routes import files as files_routes
from app.api.routes import submission_assignments as submission_routes
from app.core.config import settings
from app.core.storage import ABGABEBOX
from app.models.video_entities import VideoAsset
from app.schemas.submission import SubmissionLinkCreate
from app.services import media_processing_service as processing
from app.services import video_container, video_service
from app.services.file_service import FileService
from app.services.stored_file_location import namespace_for_stored_file
from app.services.submission_link_service import SubmissionLinkService
from app.services.submission_upload_rules import SubmissionUploadRules
from tests.document_support import gallery_document, submission_document
from tests.factories import make_current_user, make_tenant
from tests.video_fixtures import LOCATION, h264_mov_with_location, needs_ffmpeg

links = SubmissionLinkService()
OWNER = "test-worker"
REGISTER = "SELECT public.abgabebox_register_video(:id, 2500, 90, 320, 240, false, CAST(:regions AS jsonb))"


def _register_as_abgabebox(db, stored_file_id: int, *, link_token: str | None, regions: str = '{"location_withheld": true}'):
    """(video_asset-Zeile oder None, Fehlertext oder None). Ruft die Funktion als hocx_abgabebox mit
    gebundenem Link auf und liest das Ergebnis danach als Eigentümer; SAVEPOINT-Rollback räumt auf."""
    connection = db.connection()
    connection.execute(text("SAVEPOINT register_video_probe"))
    try:
        connection.execute(text("SET LOCAL SESSION AUTHORIZATION hocx_abgabebox"))
        connection.execute(text("SELECT set_config('app.abgabebox_link', :token, true)"), {"token": link_token or ""})
        try:
            connection.execute(text(REGISTER), {"id": stored_file_id, "regions": regions})
        except DBAPIError as exc:
            return None, str(exc.orig)
        connection.execute(text("SET LOCAL SESSION AUTHORIZATION DEFAULT"))
        row = connection.execute(
            text("SELECT copies_allowed, duration_ms, rotation, meta_regions, state FROM video_asset WHERE stored_file_id = :id"),
            {"id": stored_file_id},
        ).mappings().first()
        size = connection.execute(text("SELECT width, height FROM stored_file WHERE id = :id"), {"id": stored_file_id}).one()
        return ({**dict(row), "width": size[0], "height": size[1]} if row else None), None
    finally:
        connection.execute(text("ROLLBACK TO SAVEPOINT register_video_probe"))


def _box_video(db, tenant_id: int, *, mime: str = "video/mp4"):
    return submission_document(db, tenant_id, "clip.mp4", b"\x00\x00\x00\x18ftypisom\x00\x00\x02\x00isommp41", mime_type=mime)


@pytest.mark.owner_setup(reason="wechselt per SET SESSION AUTHORIZATION auf hocx_abgabebox (nur Eigentümerrolle)")
def test_register_video_creates_the_queue_row_for_the_link_tenant(db):
    tenant = make_tenant(db)
    link = links.create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=tenant.id)
    _assignment, _upload, stored = _box_video(db, tenant.id)
    db.flush()

    row, error = _register_as_abgabebox(db, stored.id, link_token=link.token)

    assert error is None, error
    assert row["state"] == "pending" and row["copies_allowed"] is True
    assert (row["duration_ms"], row["rotation"], row["width"], row["height"]) == (2500, 90, 320, 240)
    assert row["meta_regions"] == {"location_withheld": True}


@pytest.mark.owner_setup(reason="wechselt per SET SESSION AUTHORIZATION auf hocx_abgabebox (nur Eigentümerrolle)")
def test_register_video_follows_the_club_switch_for_playback_copies(db):
    tenant = make_tenant(db)
    tenant.video_playback_copies = False
    link = links.create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=tenant.id)
    _assignment, _upload, stored = _box_video(db, tenant.id)
    db.flush()

    row, error = _register_as_abgabebox(db, stored.id, link_token=link.token)

    assert error is None and row["copies_allowed"] is False


@pytest.mark.owner_setup(reason="wechselt per SET SESSION AUTHORIZATION auf hocx_abgabebox (nur Eigentümerrolle)")
def test_register_video_refuses_everything_outside_the_link(db):
    tenant, other = make_tenant(db), make_tenant(db)
    link = links.create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=tenant.id)
    _a, _u, foreign = _box_video(db, other.id)
    _a, _u, document = submission_document(db, tenant.id, "bericht.pdf", b"%PDF-1.7\n", mime_type="application/pdf")
    gallery = gallery_document(db, tenant.id, "galerie.mp4", b"\x00" * 32, mime_type="video/mp4")
    _a, _u, own = _box_video(db, tenant.id)
    db.flush()

    for stored_file_id, token in ((foreign.id, link.token), (document.id, link.token), (gallery.id, link.token), (own.id, None)):
        row, error = _register_as_abgabebox(db, stored_file_id, link_token=token)
        assert row is None and "not permitted" in error, (stored_file_id, token)
    for regions in (
        "[]",
        '{"other": 1}',
        '{"location": [{"offset": 20, "length": 10}]}',  # ausserhalb der Datei (24 Byte)
        '{"location": [{"offset": 0, "length": 5000}]}',
        '{"location_withheld": "ja"}',
    ):
        row, error = _register_as_abgabebox(db, own.id, link_token=link.token, regions=regions)
        assert row is None and "invalid meta_regions" in error, regions
    row, error = _register_as_abgabebox(db, own.id, link_token=link.token, regions='{"location": [{"offset": 8, "length": 4, "original": "AAAAAA=="}]}')
    assert error is None and row["meta_regions"]["location"][0]["offset"] == 8


def test_abgabebox_role_has_no_direct_rights_on_video_asset(db):
    granted = db.execute(text(
        "SELECT privilege_type FROM information_schema.role_table_grants "
        "WHERE grantee = 'hocx_abgabebox' AND table_name = 'video_asset'"
    )).all()
    assert granted == []


def test_upload_rules_use_the_video_limit_for_videos():
    rules = SubmissionUploadRules(allowed_extensions=frozenset(), max_file_size_mb=20, remaining=None, max_video_size_mb=500)
    assert rules.check_size(400 * 1024 * 1024, "clip.MOV") is None
    assert rules.check_size(501 * 1024 * 1024, "clip.mp4") == "zu gross (max. 500 MB)"
    assert rules.check_size(21 * 1024 * 1024, "foto.jpg") == "zu gross (max. 20 MB)"
    assert rules.max_bytes_for("bericht.pdf") == 20 * 1024 * 1024


def test_videos_can_be_switched_off_per_assignment_and_in_app_uploads_keep_the_file_limit(db):
    """NULL = Abgabebox ohne Videos (Bestand vor 1.10); In-App-Uploads messen Videos dann wie
    bis 1.9 an max_file_size_mb."""
    tenant = make_tenant(db)
    assignment, _upload, _stored = submission_document(db, tenant.id, "a.pdf", b"%PDF-1.7\n", mime_type="application/pdf")
    assignment.max_video_size_mb = None
    db.flush()
    db.refresh(assignment)
    assert assignment.max_video_size_mb is None
    assert db.scalar(text(
        "SELECT column_default FROM information_schema.columns "
        "WHERE table_name = 'submission_assignment' AND column_name = 'max_video_size_mb'"
    )) == "1024"
    rules = SubmissionUploadRules(allowed_extensions=frozenset(), max_file_size_mb=20, remaining=None, max_video_size_mb=None)
    assert rules.check_size(21 * 1024 * 1024, "clip.mp4") == "zu gross (max. 20 MB)"


def test_new_assignments_default_to_the_gallery_limit(db):
    tenant = make_tenant(db)
    assignment, _upload, _stored = submission_document(db, tenant.id, "a.pdf", b"%PDF-1.7\n", mime_type="application/pdf")
    db.refresh(assignment)
    assert assignment.max_video_size_mb == 1024


# ── Verarbeitung und Auslieferung (echtes ffmpeg) ────────────────────────────────────────────


@pytest.fixture
def _isolated(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", str(tmp_path))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "thumbnail_root", str(tmp_path / "thumbnails"))
    monkeypatch.setattr(settings, "video_cache_root", str(tmp_path / "video-cache"))
    monkeypatch.setattr(settings, "storage_work_root", str(tmp_path / "work"))


def _body(response) -> bytes:
    if hasattr(response, "body_iterator"):
        async def collect():
            return b"".join([chunk async for chunk in response.body_iterator])
        return asyncio.run(collect())
    return Path(response.path).read_bytes()


def _submitted_video(db, tenant_id: int, source: Path):
    """Wie die Abgabebox: Standort an Ort und Stelle entfernt, Original nur in meta_regions."""
    original = source.read_bytes()
    info = video_container.parse_video_file(source)
    video_container.strip_location_in_place(source, info.location_regions)
    assignment, upload, stored = submission_document(db, tenant_id, "abgabe.mov", source.read_bytes(), mime_type=info.mime_type)
    db.add(VideoAsset(
        tenant_id=tenant_id, stored_file_id=stored.id, duration_ms=info.duration_ms, rotation=info.rotation,
        has_telemetry=info.has_telemetry,
        meta_regions={"location": [region.as_json(keep_original=True) for region in info.location_regions]},
    ))
    db.flush()
    return original, assignment, upload, stored


@needs_ffmpeg
def test_abgabebox_video_is_processed_from_its_namespace_and_delivered_like_a_gallery_video(db, tmp_path, _isolated):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    reader = make_current_user(tenant.id, role="reader", permissions=frozenset({"meetings.read", "photos.read", "submissions.read"}))
    original, assignment, upload, stored = _submitted_video(db, tenant.id, h264_mov_with_location(tmp_path / "src.mov"))
    assert namespace_for_stored_file(db, stored) == ABGABEBOX
    asset = db.scalar(select(VideoAsset).where(VideoAsset.stored_file_id == stored.id))

    db.commit()
    claimed = processing.claim_next(db, OWNER)
    assert claimed == asset.id
    outcome = processing.process(db, claimed, OWNER)
    assert outcome.state == "ready", outcome
    db.refresh(asset)
    assert asset.playback_mode in ("original", "remux")
    assert video_service.cached_still(stored, "thumbnail") is not None

    # Galerie-Übersicht: Abgabe-Video mit Standbild und Wiedergabe
    item = next(item for item in FileService().list_tenant_files(db, tenant.id, only_images=True, limit=10) if item.id == stored.public_id)
    assert item.playback_url and item.thumbnail_url and item.thumbnail_url.startswith("/api/submission-uploads/")
    assert _body(files_routes.get_video_playback(stored.public_id, db=db, user=writer))[4:8] == b"ftyp"

    # Abgabe-Seite: Original mit Standort nur für Standortberechtigte, sonst ohne
    with_location = submission_routes.get_submission_file_content(upload.public_id, stored.public_id, db=db, user=writer)
    assert _body(with_location) == original
    without = _body(submission_routes.get_submission_file_content(upload.public_id, stored.public_id, db=db, user=reader))
    assert LOCATION.encode() not in without and len(without) == len(original)
    thumb = submission_routes.get_submission_file_thumbnail(upload.public_id, stored.public_id, db=db, user=writer)
    assert thumb.media_type == "image/jpeg"

    # ZIP der Abgabe: Leser ohne Standortrecht bekommt das Video ohne Standort
    response = submission_routes.download_all_files_zip(assignment.public_id, db=db, user=reader)
    with zipfile.ZipFile(response.path) as archive:
        [name] = [name for name in archive.namelist() if name.endswith(".mov")]
        assert LOCATION.encode() not in archive.read(name)
    Path(response.path).unlink(missing_ok=True)


def test_abgabebox_video_without_asset_is_never_served_raw(db, tmp_path, _isolated):
    tenant = make_tenant(db)
    writer = make_current_user(tenant.id, role="writer")
    _assignment, upload, stored = submission_document(db, tenant.id, "clip.mp4", b"\x00" * 64, mime_type="video/mp4")
    with pytest.raises(HTTPException) as caught:
        submission_routes.get_submission_file_content(upload.public_id, stored.public_id, db=db, user=writer)
    assert caught.value.status_code == 404
    with pytest.raises(HTTPException) as caught:
        files_routes.get_stored_file_content(stored.public_id, db=db, user=writer)
    assert caught.value.status_code == 404


def test_other_tenant_gets_404_for_abgabebox_videos(db, tmp_path, _isolated):
    tenant, other = make_tenant(db), make_tenant(db)
    stranger = make_current_user(other.id, role="writer")
    _assignment, upload, stored = _box_video(db, tenant.id)
    db.add(VideoAsset(tenant_id=tenant.id, stored_file_id=stored.id, meta_regions={}))
    db.flush()
    for call in (
        lambda: submission_routes.get_submission_file_content(upload.public_id, stored.public_id, db=db, user=stranger),
        lambda: files_routes.get_video_playback(stored.public_id, db=db, user=stranger),
    ):
        with pytest.raises(HTTPException) as caught:
            call()
        assert caught.value.status_code == 404


def test_rescan_uses_the_large_file_scan_for_pending_videos(db, monkeypatch, tmp_path, _isolated):
    """Nachscan (abgabebox_rescan): Videos über 100 MB brauchen den plattformweiten Slot; die
    Arbeitskopie liegt auf der Platte (STORAGE_WORK_ROOT), nie im RAM-/tmp."""
    from app.services.submission_service import RESCAN_LARGE_SLOT_WAIT_SECONDS, SubmissionService

    tenant = make_tenant(db)
    seen = []

    def large(path, *, host, port=3310, wait_seconds=600, connect=None):
        seen.append((Path(path).parent, wait_seconds))
        return "pending"

    monkeypatch.setattr(scanner, "scan_large_file", large)
    assignment, _upload, _stored = submission_document(
        db, tenant.id, "clip.mp4", b"\x00" * 64, mime_type="video/mp4", scan_status="pending"
    )

    result = SubmissionService().rescan_pending(db, assignment.id)

    assert result["still_pending"] == 1
    [(folder, wait)] = seen
    assert folder == Path(settings.storage_work_root) / "abgabebox-rescan"
    assert wait == RESCAN_LARGE_SLOT_WAIT_SECONDS
