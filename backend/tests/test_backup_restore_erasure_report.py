"""Datenschutz-Audit 2026-11-28, DEL-03: ein nicht nachspielbarer Journal-Eintrag bricht den
Voll-Restore mit ``erasure_replay_failed`` ab. Ohne Datenbank und ohne Borg: alles um den
Replay-Schritt herum ist ersetzt."""
from __future__ import annotations

import uuid
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

from app.backup import jobs, run_restore


class _Db:
    def get(self, _model, _key):
        return SimpleNamespace()

    def commit(self) -> None:
        pass


class _Store:
    def __init__(self) -> None:
        self.bound = 0

    @contextmanager
    def bound_to(self, connect):
        self.bound += 1
        yield


def _verify_with(monkeypatch, tmp_path, erasures, *, smoke: bool = True):
    monkeypatch.setattr(run_restore, "load_restore_point", lambda view, archive: {"snapshot_at": "2026-11-01T00:00:00+00:00"})
    monkeypatch.setattr(run_restore, "_profile_values", lambda profile: {})
    monkeypatch.setattr(run_restore, "configure_restored_database", lambda *args, **kwargs: {})
    monkeypatch.setattr(run_restore, "restored_keys_from_manifest", lambda *args, **kwargs: iter(()))
    monkeypatch.setattr(run_restore, "reference_report", lambda *args, **kwargs: {"registry_without_object_count": 0})
    monkeypatch.setattr(run_restore, "_replay_erasures", lambda *args, **kwargs: erasures)
    if smoke:
        monkeypatch.setattr(run_restore, "smoke_test_database", lambda url: pytest.fail("Smoke-Test darf nach einem Replay-Fehler nicht mehr laufen"))
    monkeypatch.setattr(jobs, "progress", lambda *args, **kwargs: None)
    store = _Store()
    env = SimpleNamespace(database_url="postgresql+psycopg://x:x@127.0.0.1:1/x", config=SimpleNamespace(staging_dir=tmp_path), store=store)
    ctx = SimpleNamespace(job_id=uuid.uuid4())
    job = SimpleNamespace(archive_name="hocx-rp-test", options={})
    cp = {"restore_db": "hocx_restore_test", "schema": {"state": "same"}, "profile_id": 1, "generation": 2}
    try:
        run_restore._verify(env, _Db(), ctx, job, SimpleNamespace(), cp)
    finally:
        # Das Replay läuft mit dem an die wiederhergestellte Datenbank gebundenen Objektspeicher.
        assert store.bound == 1


def test_full_restore_aborts_when_an_erasure_cannot_be_replayed(monkeypatch, tmp_path):
    subject = "0193a5c0-0000-7000-8000-000000000001"
    erasures = {"applied": 3, "missing": 0, "failed": 1, "skipped": 0, "relinked": 0, "relinked_items": [],
                "failures": [{"kind": "stored_file", "id": subject, "reason": "IntegrityError"}]}

    with pytest.raises(jobs.JobFailure) as exc:
        _verify_with(monkeypatch, tmp_path, erasures)

    assert exc.value.code == "erasure_replay_failed"
    # Der Bericht nennt den Eintrag einzeln (Art, ID, Grund), nicht nur eine Zahl.
    assert f"stored_file {subject} (IntegrityError)" in str(exc.value)


def test_full_restore_continues_when_files_were_only_kept_as_relinked(monkeypatch, tmp_path):
    erasures = {"applied": 1, "missing": 0, "failed": 0, "skipped": 0, "relinked": 1, "failures": [],
                "relinked_items": [{"kind": "stored_file", "id": "x", "reason": "neu verknüpft: gallery_image"}]}
    monkeypatch.setattr(run_restore, "smoke_test_database", lambda url: {"ok": False, "problems": ["stop"]})

    with pytest.raises(jobs.JobFailure) as exc:
        _verify_with(monkeypatch, tmp_path, erasures, smoke=False)

    assert exc.value.code == "smoke_test_failed"  # der Replay-Schritt selbst hat nicht abgebrochen


def test_object_store_is_bound_to_another_database_only_inside_the_block():
    from app.core.objstore_client import ObjectStore

    def live():
        raise AssertionError("laufende Datenbank darf im Block nicht gefragt werden")

    def restored():
        raise RuntimeError("restored")

    store = ObjectStore(service="backend", connect=live, credentials_key=None)
    store._active = object()  # zwischengespeicherter Stand der laufenden Datenbank
    with pytest.raises(RuntimeError, match="restored"), store.bound_to(restored):
        assert store._active is None
        store.active_state()
    assert store._connect is live and store._active is None
