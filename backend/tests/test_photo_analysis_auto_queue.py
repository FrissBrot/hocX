"""Automatic off-peak queuing for Phase 3 (face-quality) analysis:
main.py's window/load gates and FileService.create_pending_analysis_jobs."""

import asyncio
import io
from datetime import datetime, timezone

import pytest
from PIL import Image
from sqlalchemy import text

from app.core.config import settings
from app.core.loops import _host_load_is_low, _photo_analysis_auto_queue_window_is_open
from app.models.entities import PhotoAnalysisJob
from app.services.file_service import FileService
from tests.factories import make_tenant


def _png_bytes(color=(10, 20, 30)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (48, 48), color=color).save(buffer, format="PNG")
    return buffer.getvalue()


service = FileService()


def _mark_clean(db, tenant_id: int) -> None:
    """Test uploads land as scan_status='pending' here - there's no ClamAV in this test
    environment, see app/scanner.py's fail-open-to-pending behavior when it's unreachable.
    create_pending_analysis_jobs deliberately only ever auto-queues 'clean' files (never
    one still awaiting AV clearance), so exercising it needs this forced past that gate."""
    db.execute(text("UPDATE stored_file SET scan_status = 'clean' WHERE tenant_id = :tenant_id"), {"tenant_id": tenant_id})
    db.commit()


@pytest.fixture(autouse=True)
def _isolated_storage_root(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_root", str(tmp_path))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "uploads"))
    monkeypatch.setattr(settings, "thumbnail_root", str(tmp_path / "thumbnails"))


class _FixedDatetime(datetime):
    fixed_hour = 0

    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 1, 1, cls.fixed_hour, 0, tzinfo=tz)


def _set_hour(monkeypatch, hour: int):
    _FixedDatetime.fixed_hour = hour
    monkeypatch.setattr("app.core.loops.datetime", _FixedDatetime)


def test_window_is_open_for_a_plain_non_wrapping_range(monkeypatch):
    monkeypatch.setattr(settings, "photo_analysis_auto_queue_start_hour", 1)
    monkeypatch.setattr(settings, "photo_analysis_auto_queue_end_hour", 6)

    _set_hour(monkeypatch, 3)
    assert _photo_analysis_auto_queue_window_is_open() is True

    _set_hour(monkeypatch, 6)
    assert _photo_analysis_auto_queue_window_is_open() is False

    _set_hour(monkeypatch, 12)
    assert _photo_analysis_auto_queue_window_is_open() is False


def test_window_wraps_past_midnight_when_start_is_after_end(monkeypatch):
    monkeypatch.setattr(settings, "photo_analysis_auto_queue_start_hour", 22)
    monkeypatch.setattr(settings, "photo_analysis_auto_queue_end_hour", 5)

    _set_hour(monkeypatch, 23)
    assert _photo_analysis_auto_queue_window_is_open() is True

    _set_hour(monkeypatch, 2)
    assert _photo_analysis_auto_queue_window_is_open() is True

    _set_hour(monkeypatch, 12)
    assert _photo_analysis_auto_queue_window_is_open() is False


def test_host_load_is_low_compares_against_cpu_count_times_factor(monkeypatch):
    monkeypatch.setattr(settings, "photo_analysis_auto_queue_max_load_factor", 0.5)
    monkeypatch.setattr("os.cpu_count", lambda: 4)

    monkeypatch.setattr("os.getloadavg", lambda: (1.5, 1.0, 1.0))
    assert _host_load_is_low() is True

    monkeypatch.setattr("os.getloadavg", lambda: (2.5, 1.0, 1.0))
    assert _host_load_is_low() is False


def test_host_load_is_low_defaults_to_true_when_getloadavg_unavailable(monkeypatch):
    def _raise():
        raise OSError("not supported on this platform")

    monkeypatch.setattr("os.getloadavg", _raise)
    assert _host_load_is_low() is True


def test_create_pending_analysis_jobs_queues_one_job_per_tenant_with_unanalyzed_images(db):
    tenant_a = make_tenant(db)
    tenant_b = make_tenant(db)
    asyncio.run(service.save_gallery_uploads(db, tenant_id=tenant_a.id, files=[("a.png", _png_bytes())], tags=[], created_by=None))
    asyncio.run(service.save_gallery_uploads(db, tenant_id=tenant_b.id, files=[("b.png", _png_bytes())], tags=[], created_by=None))
    db.commit()
    _mark_clean(db, tenant_a.id)
    _mark_clean(db, tenant_b.id)

    created = service.create_pending_analysis_jobs(db)

    # >= rather than == : a seeded demo tenant with its own unanalyzed images may also
    # legitimately qualify, this only asserts the two tenants under test were found.
    created_by_tenant = {job.tenant_id: job for job in created}
    assert tenant_a.id in created_by_tenant
    assert tenant_b.id in created_by_tenant
    assert created_by_tenant[tenant_a.id].status == "queued"
    assert created_by_tenant[tenant_a.id].requested_by is None


def test_create_pending_analysis_jobs_skips_a_tenant_with_an_already_active_job(db):
    tenant = make_tenant(db)
    asyncio.run(service.save_gallery_uploads(db, tenant_id=tenant.id, files=[("a.png", _png_bytes())], tags=[], created_by=None))
    db.commit()
    _mark_clean(db, tenant.id)
    service.create_pending_analysis_jobs(db)  # first sweep queues it

    second_sweep = service.create_pending_analysis_jobs(db)

    assert tenant.id not in {job.tenant_id for job in second_sweep}
    assert db.query(PhotoAnalysisJob).filter_by(tenant_id=tenant.id).count() == 1


def test_create_pending_analysis_jobs_finds_nothing_once_everything_is_already_scored(db):
    tenant = make_tenant(db)
    items, _errors = asyncio.run(service.save_gallery_uploads(db, tenant_id=tenant.id, files=[("a.png", _png_bytes())], tags=[], created_by=None))
    db.commit()
    _mark_clean(db, tenant.id)
    stored_file_id = service.stored_file_repository.get_by_public_id(db, items[0].id, tenant_id=tenant.id).id
    stored_file = service.stored_file_repository.get(db, stored_file_id)
    stored_file.face_quality_score = 42.0
    stored_file.face_analyzed_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    db.commit()

    created = service.create_pending_analysis_jobs(db)

    assert tenant.id not in {job.tenant_id for job in created}


def test_create_pending_analysis_jobs_never_requeues_a_photo_with_no_detected_face(db):
    """Regression for the bug this feature's face_analyzed_at column fixes: the worker
    legitimately writes face_quality_score=None when no face is found (see
    photo-analysis-worker/app/worker.py), so face_quality_score alone can never
    distinguish "not analyzed yet" from "analyzed, no face" - using it as the auto-queue's
    predicate re-queued every faceless photo forever. face_analyzed_at is the fix; this
    photo is analyzed (face_analyzed_at set) but has no face (face_quality_score still
    None), and must not be picked up again."""
    tenant = make_tenant(db)
    items, _errors = asyncio.run(service.save_gallery_uploads(db, tenant_id=tenant.id, files=[("a.png", _png_bytes())], tags=[], created_by=None))
    db.commit()
    _mark_clean(db, tenant.id)
    stored_file_id = service.stored_file_repository.get_by_public_id(db, items[0].id, tenant_id=tenant.id).id
    stored_file = service.stored_file_repository.get(db, stored_file_id)
    assert stored_file.face_quality_score is None
    stored_file.face_analyzed_at = datetime(2026, 1, 1, tzinfo=timezone.utc)
    db.commit()

    created = service.create_pending_analysis_jobs(db)

    assert tenant.id not in {job.tenant_id for job in created}


def test_stale_running_job_no_longer_blocks_the_tenant(db):
    """CONC-017: ein abgestürzter Foto-Worker liess den Auftrag für immer "running" - der Mandant
    bekam danach nie wieder eine Analyse."""
    from datetime import UTC, datetime, timedelta

    from app.models.entities import PhotoAnalysisJob
    from app.services.file_service import FileService, PHOTO_ANALYSIS_STALE_RUNNING
    from tests.factories import make_tenant

    tenant = make_tenant(db)
    stale = PhotoAnalysisJob(tenant_id=tenant.id, status="running", stored_file_ids=[], started_at=datetime.now(UTC) - PHOTO_ANALYSIS_STALE_RUNNING - timedelta(minutes=1))
    fresh_tenant = make_tenant(db)
    fresh = PhotoAnalysisJob(tenant_id=fresh_tenant.id, status="running", stored_file_ids=[], started_at=datetime.now(UTC))
    db.add_all([stale, fresh])
    db.flush()
    FileService().create_pending_analysis_jobs(db)
    db.refresh(stale)
    db.refresh(fresh)
    assert stale.status == "failed"
    assert fresh.status == "running"


def _photo_failure_entries(db, job_id):
    from app.models import SystemErrorLog

    return (
        db.query(SystemErrorLog)
        .filter(SystemErrorLog.error_type == "PhotoAnalysisJobFailed", SystemErrorLog.error_message.contains(str(job_id)))
        .all()
    )


def test_failed_analysis_job_reaches_error_log_once_without_worker_error_text(db):
    """BG-01: der Foto-Worker darf nicht ins Fehlerprotokoll schreiben - das Backend überträgt
    fehlgeschlagene Aufträge (nur Auftrags-ID und Fehlerart, nie den Fehlertext mit Pfaden)."""
    from datetime import UTC, datetime, timedelta

    tenant = make_tenant(db)
    job = PhotoAnalysisJob(
        tenant_id=tenant.id,
        status="failed",
        stored_file_ids=[],
        finished_at=datetime.now(UTC) - timedelta(minutes=5),
        error="UnidentifiedImageError: cannot identify image file 'ferienlager-geheim.jpg'",
    )
    db.add(job)
    db.commit()

    assert service.report_failed_analysis_jobs(db) >= 1
    entries = _photo_failure_entries(db, job.id)
    assert len(entries) == 1
    entry = entries[0]
    assert entry.source == "backend"
    assert entry.tenant_id == tenant.id
    assert "UnidentifiedImageError" in entry.error_message
    assert "ferienlager" not in entry.error_message
    assert "ferienlager" not in (entry.traceback or "")

    # Nächster Tick: keine Doppelmeldung
    service.report_failed_analysis_jobs(db)
    assert len(_photo_failure_entries(db, job.id)) == 1


def test_old_failed_and_unfinished_jobs_are_not_reported(db):
    from datetime import UTC, datetime, timedelta

    from app.services.file_service import PHOTO_ANALYSIS_FAILURE_LOOKBACK

    tenant = make_tenant(db)
    old = PhotoAnalysisJob(tenant_id=tenant.id, status="failed", stored_file_ids=[], finished_at=datetime.now(UTC) - PHOTO_ANALYSIS_FAILURE_LOOKBACK - timedelta(hours=1), error="ValueError: x")
    done = PhotoAnalysisJob(tenant_id=tenant.id, status="done", stored_file_ids=[], finished_at=datetime.now(UTC))
    db.add_all([old, done])
    db.commit()

    service.report_failed_analysis_jobs(db)

    assert _photo_failure_entries(db, old.id) == []
    assert _photo_failure_entries(db, done.id) == []


def test_stale_job_is_reported_by_the_quality_tick_outside_the_window(db):
    from datetime import UTC, datetime, timedelta

    from app.services.file_service import PHOTO_ANALYSIS_STALE_RUNNING

    tenant = make_tenant(db)
    stale = PhotoAnalysisJob(tenant_id=tenant.id, status="running", stored_file_ids=[], started_at=datetime.now(UTC) - PHOTO_ANALYSIS_STALE_RUNNING - timedelta(minutes=1))
    db.add(stale)
    db.commit()

    service.create_pending_analysis_jobs(db)  # setzt den hängenden Auftrag auf «failed»
    assert _photo_failure_entries(db, stale.id) == []
    service.photo_quality_tick(db)  # durchgehender Job meldet ihn (kein Zeitfenster)

    entries = _photo_failure_entries(db, stale.id)
    assert len(entries) == 1
    assert "Fehlerart: stale" in entries[0].error_message


def test_photo_analysis_error_kind_only_takes_the_leading_class_name():
    from app.services.file_service import photo_analysis_error_kind

    assert photo_analysis_error_kind("OSError: /pfad/datei.jpg kaputt") == "OSError"
    assert photo_analysis_error_kind("cannot identify 'a: b.jpg'") == "unbekannt"
    assert photo_analysis_error_kind(None) == "unbekannt"
    assert photo_analysis_error_kind("bild.jpg: kaputt") == "unbekannt"
    assert photo_analysis_error_kind("stale: worker hat den Auftrag nicht abgeschlossen") == "stale"


def test_failed_jobs_of_one_tenant_and_kind_become_one_entry(db):
    """1.17: scheitern mehrere Aufträge einer Organisation am selben Ausfall, entsteht EIN Eintrag
    (mit allen Auftrags-IDs) statt einer Flut; der nächste Lauf meldet sie nicht erneut."""
    from datetime import UTC, datetime, timedelta

    from app.models import SystemErrorLog

    tenant = make_tenant(db)
    jobs = [
        PhotoAnalysisJob(
            tenant_id=tenant.id,
            status="failed",
            stored_file_ids=[],
            finished_at=datetime.now(UTC) - timedelta(minutes=5),
            error="ParserUnavailable: Parser-Dienst ausgelastet",
        )
        for _ in range(3)
    ]
    other = PhotoAnalysisJob(
        tenant_id=tenant.id, status="failed", stored_file_ids=[], finished_at=datetime.now(UTC) - timedelta(minutes=5), error="ValueError: x"
    )
    db.add_all([*jobs, other])
    db.commit()

    assert service.report_failed_analysis_jobs(db) >= 4
    entries = (
        db.query(SystemErrorLog)
        .filter(SystemErrorLog.error_type == "PhotoAnalysisJobFailed", SystemErrorLog.tenant_id == tenant.id)
        .all()
    )
    assert len(entries) == 2
    parser_entry = next(entry for entry in entries if "ParserUnavailable" in entry.error_message)
    for job in jobs:
        assert f"#{job.id};" in parser_entry.error_message
    assert "Anzahl: 3" in parser_entry.error_message

    service.report_failed_analysis_jobs(db)
    assert (
        db.query(SystemErrorLog)
        .filter(SystemErrorLog.error_type == "PhotoAnalysisJobFailed", SystemErrorLog.tenant_id == tenant.id)
        .count()
        == 2
    )
