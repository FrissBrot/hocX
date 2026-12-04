"""Live Photos 1.12: einmalige Nachprüfung bestehender Paare (live_pair_check, Migration 0670) und
erneuter Upload eines Live Photos, dessen Bild schon vorhanden ist (Clip an das vorhandene Foto)."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select, text

from app.api.routes import files as files_routes
from app.core.config import settings
from app.models import GalleryImage, StoredFile
from app.models.video_entities import LivePairCheck
from app.schemas.files import UploadPrecheckFile, UploadPrecheckRequest
from app.services import file_service as file_service_module, file_trash_service, live_pair_check, upload_precheck_service
from app.services.file_service import FileService
from app.models.entities import GalleryUploadJob
from tests.factories import make_app_user, make_current_user, make_tenant
from tests.test_live_photo_pairing import ID_A, ID_B, _clip, _photo, _upload, _upload_file
from app.core.tenant_scope import bind_tenant_scope
from tests.video_fixtures import needs_ffmpeg, process_live_clips

service = FileService()


@pytest.fixture(autouse=True)
def _isolated_storage_root(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", str(tmp_path))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "uploads"))
    monkeypatch.setattr(file_service_module.scanner, "scan_bytes", lambda content, host, port=3310: "clean")
    monkeypatch.setattr(settings, "storage_work_root", str(tmp_path / "work"))
    monkeypatch.setattr(settings, "video_cache_root", str(tmp_path / "video-cache"))


# --- Merkmale ------------------------------------------------------------------------------


def test_assess_needs_two_findings():
    # Live-Clip 3:4 zum 3:4-Foto, 2.5 s, ähnlich: unverdächtig
    assert not live_pair_check.assess(photo_width=3024, photo_height=4032, clip_width=1080, clip_height=1440, duration_ms=2500, phash_distance=8).suspicious
    # Quadratisch zugeschnittenes Foto: nur das Seitenverhältnis weicht ab - kein Verdacht
    findings = live_pair_check.assess(photo_width=3000, photo_height=3000, clip_width=1080, clip_height=1440, duration_ms=2500, phash_distance=12)
    assert findings.aspect and findings.count == 1 and not findings.suspicious
    # Normales 9:16-Video, auf 6 s gekürzt: Seitenverhältnis + Dauer
    assert live_pair_check.assess(photo_width=3024, photo_height=4032, clip_width=720, clip_height=1280, duration_ms=6000, phash_distance=None).suspicious
    # Ohne Masse: Dauer + Bildähnlichkeit genügen
    assert live_pair_check.assess(photo_width=None, photo_height=None, clip_width=None, clip_height=None, duration_ms=6000, phash_distance=31).suspicious
    # Unbekanntes zählt nie
    assert live_pair_check.assess(photo_width=None, photo_height=None, clip_width=None, clip_height=None, duration_ms=None, phash_distance=None).count == 0


# --- Testdaten: Paare wie vor 1.12 (nur nach Namen gepaart) -------------------------------


def _frame_photo(tmp_path: Path, clip: bytes, name: str, at: float = 0.5) -> bytes:
    """Foto = Bild aus der Clip-Mitte (wie ein echtes Live Photo), Hochformat."""
    source = tmp_path / f"{name}-src.mov"
    source.write_bytes(clip)
    target = tmp_path / f"{name}.jpg"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-ss", str(at), "-i", str(source), "-frames:v", "1", "-q:v", "3", str(target)],
                   check=True, timeout=60)
    return target.read_bytes()


def _foreign_video(tmp_path: Path, name: str) -> bytes:
    """Normales Hochformat-Video 9:16, 7 s - wurde vor 1.12 bei gleichem Namen zum «Live-Clip»."""
    target = tmp_path / f"{name}.mov"
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i", "smptehdbars=size=180x320:rate=15:duration=7",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-f", "mov", str(target)], check=True, timeout=120)
    return target.read_bytes()


def _legacy_pair(db, tenant_id: int, name: str, photo: bytes, clip: bytes) -> GalleryImage:
    asyncio.run(service.save_gallery_uploads(db, tenant_id=tenant_id, files=[(name, photo)], tags=[], created_by=None, live_clips={name: clip}))
    process_live_clips(db)
    row = db.execute(
        select(GalleryImage).join(StoredFile, StoredFile.id == GalleryImage.stored_file_id)
        .where(GalleryImage.tenant_id == tenant_id, StoredFile.original_name == name)
    ).scalar_one()
    assert row.live_video_stored_file_id is not None
    return row


def _enqueue_like_migration(db) -> None:
    db.execute(text(
        "INSERT INTO live_pair_check (tenant_id, gallery_image_id) SELECT tenant_id, id FROM gallery_image "
        "WHERE live_video_stored_file_id IS NOT NULL ON CONFLICT (gallery_image_id) DO NOTHING"
    ))
    db.commit()


def _drain(db, *, dry_run: bool = False) -> list[str]:
    results = []
    for _ in range(20):
        row_id = live_pair_check.claim(db, "test")
        if row_id is None:
            break
        results.append(live_pair_check.process(db, row_id, "test", dry_run=dry_run))
        bind_tenant_scope(db, None)  # media-worker: neue Session je Auftrag
    return results


def _audit_details(db, tenant_id: int) -> list[dict]:
    return [row[0] for row in db.execute(text(
        "SELECT details_json FROM audit_log WHERE action = 'gallery.live_pair_check' AND tenant_id = :tenant ORDER BY id"
    ), {"tenant": tenant_id})]


@needs_ffmpeg
def test_job_keeps_real_pairs_and_removes_foreign_clips_per_tenant(db, tmp_path):
    tenant = make_tenant(db, name="Mandant A")
    other = make_tenant(db, name="Mandant B")
    live_clip = _clip(tmp_path, ID_A, size="400x300", rotation=90, name="live")
    good = _legacy_pair(db, tenant.id, "IMG_0001.jpg", _frame_photo(tmp_path, live_clip, "good"), live_clip)
    foreign_clip = _foreign_video(tmp_path, "foreign")
    bad = _legacy_pair(db, tenant.id, "IMG_0002.jpg", _frame_photo(tmp_path, live_clip, "bad", 0.3), foreign_clip)
    bad_clip_id = bad.live_video_stored_file_id
    # Fremder Mandant: eigenes, fehlgepaartes Foto - wird getrennt gezählt
    other_bad = _legacy_pair(db, other.id, "IMG_0002.jpg", _frame_photo(tmp_path, live_clip, "other", 0.7), foreign_clip)
    _enqueue_like_migration(db)

    # Trockenlauf: erkennt, ändert nichts
    assert sorted(_drain(db, dry_run=True)) == ["ok", "suspicious", "suspicious"]
    db.expire_all()
    assert db.get(GalleryImage, bad.id).live_video_stored_file_id == bad_clip_id
    db.execute(text("UPDATE live_pair_check SET state = 'pending', verdict = NULL"))
    db.commit()

    assert sorted(_drain(db)) == ["ok", "trashed", "trashed"]
    db.expire_all()
    assert db.get(GalleryImage, good.id).live_video_stored_file_id is not None
    assert db.get(GalleryImage, bad.id).live_video_stored_file_id is None
    assert db.get(GalleryImage, other_bad.id).live_video_stored_file_id is None
    # Reiner Fremd-Clip (kein eigener Galerie-Eintrag): eigenes Galerie-Video im Papierkorb, das Foto bleibt
    trashed_clip = db.execute(select(StoredFile).where(StoredFile.id == bad_clip_id).execution_options(include_trashed=True)).scalar_one()
    assert trashed_clip.deleted_at is not None and trashed_clip.mime_type == "video/mp4"
    assert db.scalar(select(GalleryImage.id).where(GalleryImage.stored_file_id == bad_clip_id)) is not None
    assert db.get(StoredFile, bad.stored_file_id) is not None
    # Fehlalarm? «Wiederherstellen» ergibt ein normales Video, nicht wieder angehängt
    writer = make_current_user(tenant.id, role="writer")
    assert trashed_clip.public_id in [entry.stored_file.public_id for entry in file_trash_service.list_trash(db, writer)]
    restored, _errors = file_trash_service.restore(db, writer, [trashed_clip.public_id])
    assert restored == [trashed_clip.public_id]
    db.expire_all()
    assert db.get(StoredFile, bad_clip_id).deleted_at is None
    assert db.get(GalleryImage, bad.id).live_video_stored_file_id is None

    finished = live_pair_check.report_finished(db)
    assert finished == {tenant.id: {"ok": 1, "trashed": 1}, other.id: {"trashed": 1}}
    assert _audit_details(db, tenant.id) == [{"checked": 2, "ok": 1, "trashed": 1}]
    assert _audit_details(db, other.id) == [{"checked": 1, "trashed": 1}]
    # Erledigt: Warteschlange leer, ein zweiter Lauf tut nichts
    assert db.scalar(select(LivePairCheck.id).limit(1)) is None
    assert _drain(db) == [] and live_pair_check.report_finished(db) == {}


@needs_ffmpeg
def test_job_detaches_a_clip_that_is_its_own_gallery_video(db, tmp_path):
    tenant = make_tenant(db)
    live_clip = _clip(tmp_path, ID_A, size="400x300", rotation=90, name="live")
    pair = _legacy_pair(db, tenant.id, "IMG_0003.jpg", _frame_photo(tmp_path, live_clip, "p"), _foreign_video(tmp_path, "f"))
    clip_id = pair.live_video_stored_file_id
    db.add(GalleryImage(tenant_id=tenant.id, stored_file_id=clip_id))  # war zugleich ein eigenes Galerie-Video
    db.commit()
    _enqueue_like_migration(db)

    assert _drain(db) == ["detached"]
    db.expire_all()
    assert db.get(GalleryImage, pair.id).live_video_stored_file_id is None
    assert db.get(StoredFile, clip_id) is not None
    assert db.scalar(select(GalleryImage.id).where(GalleryImage.stored_file_id == clip_id)) is not None


# --- Erneuter Upload: Clip an das vorhandene Foto -----------------------------------------


def _writer(db, tenant_id: int, email: str):
    """Echtes Konto: der Galerie-Job sieht Duplikate nur mit den Rechten des Auftraggebers."""
    account = make_app_user(db, email=email, tenant_id=tenant_id, role_code="writer")
    db.commit()
    return make_current_user(tenant_id, role="writer", user_id=account.id)


@needs_ffmpeg
def test_reupload_attaches_the_clip_to_the_existing_photo(db, tmp_path):
    tenant = make_tenant(db)
    writer = _writer(db, tenant.id, "reupload@example.com")
    photo, clip = _photo(ID_A, size=(300, 400)), _clip(tmp_path, ID_A, name="a")
    first = _upload(db, writer, [_upload_file(photo, "IMG_0005.jpeg")])
    service.process_pending_gallery_upload_jobs(db)
    assert db.get(GalleryUploadJob, first.id).status == "done"
    row = db.query(GalleryImage).filter_by(tenant_id=tenant.id).one()
    assert row.live_video_stored_file_id is None
    # Vorab-Abgleich meldet «vorhanden, ohne Live-Video» - der Browser lädt das Paar dann hoch
    stored = db.get(StoredFile, row.stored_file_id)
    request = UploadPrecheckRequest(context="gallery", files=[UploadPrecheckFile(client_id="0", sha256=stored.checksum_sha256, name="IMG_0005.jpeg", size=len(photo))])
    [result] = upload_precheck_service.precheck(db, tenant_id=tenant.id, request=request, user_id=None, viewer=writer)
    assert result.status == "already_exists" and result.has_live_video is False

    again = _upload(db, writer, [_upload_file(photo, "IMG_0005.jpeg"), _upload_file(clip, "IMG_0005.MOV")])
    service.process_pending_gallery_upload_jobs(db)
    job = db.get(GalleryUploadJob, again.id)
    assert job.status == "done", job.errors
    [file_result] = job.file_results
    assert file_result["status"] == "metadata_updated" and "live_video" in file_result["applied"]
    assert process_live_clips(db) == ["done"]
    db.expire_all()
    row = db.query(GalleryImage).filter_by(tenant_id=tenant.id).one()  # kein zweites Foto
    assert row.live_video_stored_file_id is not None
    [result] = upload_precheck_service.precheck(db, tenant_id=tenant.id, request=request, user_id=None, viewer=writer)
    assert result.has_live_video is True

    # Noch einmal: das Foto hat schon einen Clip - nichts ändert sich, «bereits vorhanden»
    clip_before = row.live_video_stored_file_id
    third = _upload(db, writer, [_upload_file(photo, "IMG_0005.jpeg"), _upload_file(clip, "IMG_0005.MOV")])
    service.process_pending_gallery_upload_jobs(db)
    job = db.get(GalleryUploadJob, third.id)
    assert [entry["status"] for entry in job.file_results] == ["skipped"]
    db.expire_all()
    assert db.query(GalleryImage).filter_by(tenant_id=tenant.id).one().live_video_stored_file_id == clip_before


@needs_ffmpeg
def test_reupload_with_a_foreign_clip_does_not_attach_it(db, tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "video_uploads_enabled", True)
    tenant = make_tenant(db)
    writer = _writer(db, tenant.id, "foreign@example.com")
    photo = _photo(ID_A, size=(300, 400))
    _upload(db, writer, [_upload_file(photo, "IMG_0006.jpeg")])
    service.process_pending_gallery_upload_jobs(db)

    _upload(db, writer, [_upload_file(photo, "IMG_0006.jpeg"), _upload_file(_clip(tmp_path, ID_B, name="b"), "IMG_0006.MOV")])
    service.process_pending_gallery_upload_jobs(db)

    db.expire_all()
    photo_row = db.execute(
        select(GalleryImage).join(StoredFile, StoredFile.id == GalleryImage.stored_file_id)
        .where(GalleryImage.tenant_id == tenant.id, StoredFile.mime_type.like("image/%"))
    ).scalar_one()
    assert photo_row.live_video_stored_file_id is None
    # Das Video ist ein eigener Galerie-Eintrag
    videos = db.execute(
        select(StoredFile.original_name).join(GalleryImage, GalleryImage.stored_file_id == StoredFile.id)
        .where(GalleryImage.tenant_id == tenant.id, StoredFile.mime_type.like("video/%"))
    ).scalars().all()
    assert videos == ["IMG_0006.MOV"]

