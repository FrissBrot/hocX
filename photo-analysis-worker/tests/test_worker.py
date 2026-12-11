"""Unit tests for worker.py's _process_job loop body - all collaborators (fetch_files,
score_face_quality, write_face_quality_scores_batch, finish_job) are monkeypatched, so
these don't need a database or the real YuNet model."""

from app import worker


class _FsStore:
    """Minimaler Ersatz für ObjectStore: Objekte liegen als Dateien in tmp_path (Key = Dateiname)."""

    def __init__(self, root):
        self.root = root

    def get_bytes(self, namespace, key):
        from app.objstore_client import ObjectNotFound

        path = self.root / key
        if not path.is_file():
            raise ObjectNotFound(key)
        return path.read_bytes()


def test_process_job_marks_an_unreadable_file_as_analyzed_with_no_score(monkeypatch, tmp_path):
    """Regression for the bug fixed alongside face_analyzed_at: a file missing from disk
    used to be silently skipped (never marked analyzed), so it got retried by every future
    off-peak run forever. It must now be written back with score=None instead."""
    monkeypatch.setattr(worker, "fetch_files", lambda engine, ids, **_kwargs: [{"id": 1, "storage_path": "does-not-exist.png", "mime_type": "image/png"}])

    written: list[list[tuple[int, float | None]]] = []
    monkeypatch.setattr(worker, "write_face_quality_scores_batch", lambda engine, results, **_kwargs: written.append(results))

    finished: list[tuple[str, str]] = []
    monkeypatch.setattr(worker, "finish_job", lambda engine, job_id, *, status, error=None: finished.append((job_id, status)))

    worker._process_job(engine=None, detector=None, store=_FsStore(tmp_path), job={"id": "job-1", "tenant_id": 1, "stored_file_ids": [1]})

    assert written == [[(1, None)]]
    assert finished == [("job-1", "done")]


def test_process_job_scores_a_readable_file_and_marks_it_done(monkeypatch, tmp_path):
    image_path = tmp_path / "photo.png"
    image_path.write_bytes(b"fake-image-bytes")
    monkeypatch.setattr(worker, "fetch_files", lambda engine, ids, **_kwargs: [{"id": 7, "storage_path": "photo.png", "mime_type": "image/png"}])
    monkeypatch.setattr(worker, "score_face_quality", lambda detector, image_bytes: 8.25)

    written: list[list[tuple[int, float | None]]] = []
    monkeypatch.setattr(worker, "write_face_quality_scores_batch", lambda engine, results, **_kwargs: written.append(results))

    finished: list[tuple[str, str]] = []
    monkeypatch.setattr(worker, "finish_job", lambda engine, job_id, *, status, error=None: finished.append((job_id, status)))

    worker._process_job(engine=None, detector=None, store=_FsStore(tmp_path), job={"id": "job-2", "tenant_id": 1, "stored_file_ids": [7]})

    assert written == [[(7, 8.25)]]
    assert finished == [("job-2", "done")]


def test_process_job_handles_a_mix_of_readable_and_missing_files(monkeypatch, tmp_path):
    """Regression coverage for the batched write (audit fix, 2026-09-17): both files in
    the job must land in the SAME batch call, not two separate ones - that's the whole
    point of batching (previously one connection-checkout+BEGIN/COMMIT cycle per file)."""
    (tmp_path / "ok.png").write_bytes(b"fake-image-bytes")
    monkeypatch.setattr(
        worker,
        "fetch_files",
        lambda engine, ids, **_kwargs: [
            {"id": 1, "storage_path": "ok.png", "mime_type": "image/png"},
            {"id": 2, "storage_path": "missing.png", "mime_type": "image/png"},
        ],
    )
    monkeypatch.setattr(worker, "score_face_quality", lambda detector, image_bytes: 5.0)

    written: list[list[tuple[int, float | None]]] = []
    monkeypatch.setattr(worker, "write_face_quality_scores_batch", lambda engine, results, **_kwargs: written.append(results))
    monkeypatch.setattr(worker, "finish_job", lambda engine, job_id, *, status, error=None: None)

    worker._process_job(engine=None, detector=None, store=_FsStore(tmp_path), job={"id": "job-3", "tenant_id": 1, "stored_file_ids": [1, 2]})

    assert written == [[(1, 5.0), (2, None)]]


class _UnavailableStore:
    def get_bytes(self, namespace, key):
        from app.objstore_client import StorageUnavailable

        raise StorageUnavailable("ConnectTimeoutError")


def test_process_job_fails_on_transient_storage_errors_instead_of_marking_files_analyzed(monkeypatch):
    """S3-011: S3 kurz nicht erreichbar darf Dateien nicht dauerhaft als "analysiert ohne Score"
    markieren - der Job scheitert und die Dateien werden später erneut eingeplant."""
    import pytest

    from app.objstore_client import StorageUnavailable

    monkeypatch.setattr(worker, "fetch_files", lambda engine, ids, **_kwargs: [{"id": 1, "storage_path": "a.png", "mime_type": "image/png"}])
    written: list = []
    monkeypatch.setattr(worker, "write_face_quality_scores_batch", lambda engine, results, **_kwargs: written.append(results))
    finished: list = []
    monkeypatch.setattr(worker, "finish_job", lambda engine, job_id, *, status, error=None: finished.append((job_id, status)))

    with pytest.raises(StorageUnavailable):
        worker._process_job(engine=None, detector=None, store=_UnavailableStore(), job={"id": "job-1", "tenant_id": 1, "stored_file_ids": [1]})

    assert written == []
    assert finished == []


def test_parser_unavailable_requeues_the_job_instead_of_failing_it(monkeypatch):
    """1.15 (Fehlerprotokoll 1.14: nach einem Parser-Ausfall eine Stunde lang PhotoAnalysisJobFailed):
    Parser-Dienst ausgelastet oder im Neustart ist kein Fehler des Auftrags - er geht mit wachsender
    Pause zurück in die Warteschlange, ohne «failed» und ohne Fehllauf in /admin/jobs."""
    from app.parser_protocol import ParserUnavailable

    def unavailable(engine, detector, job, store, **_kwargs):
        raise ParserUnavailable("busy", "Parser-Dienst ausgelastet")

    calls: list = []
    sleeps: list = []
    monkeypatch.setattr(worker, "_process_job", unavailable)
    monkeypatch.setattr(worker, "requeue_job", lambda engine, job_id, *, count: calls.append(("requeue", job_id, count)))
    monkeypatch.setattr(worker, "finish_job", lambda engine, job_id, **_kwargs: calls.append(("finish", job_id)))
    monkeypatch.setattr(worker, "record_job_run", lambda engine, **kwargs: calls.append(("run", kwargs["status"])))
    monkeypatch.setattr(worker.time, "sleep", sleeps.append)

    for attempt in range(worker.MAX_REQUEUES):
        error = f"requeued:{attempt}" if attempt else None
        worker._run_job(engine=None, detector=None, job={"id": "job-9", "tenant_id": 1, "stored_file_ids": [1], "error": error}, store=None)

    assert calls == [("requeue", "job-9", n) for n in range(1, worker.MAX_REQUEUES + 1)]
    assert sleeps == [worker.PARSER_UNAVAILABLE_PAUSE_SECONDS * 2**n for n in range(worker.MAX_REQUEUES)]


def test_photo_still_unavailable_after_max_requeues_is_skipped_not_failed(monkeypatch, tmp_path):
    """Nach MAX_REQUEUES läuft der Auftrag ein letztes Mal: ein Foto, das der Parser-Dienst weiterhin
    nicht annimmt, gilt als analysiert ohne Wert («übersprungen»), die übrigen bekommen ihren Wert;
    der Auftrag ist «done» - kein Fehler-Job, kein endloses Wiederholen."""
    from app.parser_protocol import ParserUnavailable

    (tmp_path / "gross.jpg").write_bytes(b"a")
    (tmp_path / "ok.jpg").write_bytes(b"b")
    monkeypatch.setattr(
        worker, "fetch_files", lambda engine, ids, **_kwargs: [{"id": 1, "storage_path": "gross.jpg"}, {"id": 2, "storage_path": "ok.jpg"}]
    )

    def score(detector, image_bytes):
        if image_bytes == b"a":
            raise ParserUnavailable("busy", "Speicher des Dienstes erschöpft")
        return 4.0

    monkeypatch.setattr(worker, "score_face_quality", score)
    written: list = []
    calls: list = []
    monkeypatch.setattr(worker, "write_face_quality_scores_batch", lambda engine, results, **_kwargs: written.append(results))
    monkeypatch.setattr(worker, "finish_job", lambda engine, job_id, *, status, error=None: calls.append(("finish", status)))
    monkeypatch.setattr(worker, "record_job_run", lambda engine, **kwargs: calls.append(("run", kwargs["status"])))
    monkeypatch.setattr(worker, "requeue_job", lambda *args, **kwargs: calls.append(("requeue",)))

    job = {"id": "job-10", "tenant_id": 1, "stored_file_ids": [1, 2], "error": f"requeued:{worker.MAX_REQUEUES}"}
    worker._run_job(engine=None, detector=None, job=job, store=_FsStore(tmp_path))

    assert written == [[(1, None), (2, 4.0)]]
    assert calls == [("finish", "done"), ("run", "success")]
