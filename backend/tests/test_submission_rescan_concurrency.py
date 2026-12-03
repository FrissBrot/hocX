"""Nebenläufigkeit im Nachscan der Abgabebox (Job abgabebox_rescan und Knopf «Erneut prüfen»).

Beide lesen die Liste der Dateien mit scan_status='pending' und arbeiten sie ohne Sperre ab. Läuft
der Knopf, während der Job dieselbe Abgabe prüft (oder zwei Personen drücken ihn gleichzeitig),
bearbeitet der zweite Lauf eine Datei, die der erste schon freigegeben und aus der Quarantäne
verschoben hat:

1. Vor dem Scan: die Datei liegt nicht mehr in der Quarantäne -> ObjectNotFound -> der zweite Lauf
   setzt die eben freigegebene, saubere Datei auf «error» (in der Verwaltung gesperrt, kein
   weiterer Nachscan).
2. Während des Scans: das Verschieben scheitert mit ObjectNotFound -> der Knopf antwortet 500, der
   Job bricht ab und lässt alle übrigen Abgaben ungeprüft.
3. Wird die Datei während des Scans gelöscht, bricht der Lauf ebenso ab.

Erwartet: Vor dem Übernehmen des Ergebnisses wird die Zeile gesperrt und neu gelesen; ist sie
nicht mehr «pending» (oder weg), überspringt der Lauf sie.
"""

from __future__ import annotations

import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from app import scanner
from app.core.storage import ABGABEBOX, get_object_store
from app.services.submission_service import SubmissionService
from tests.document_support import document_storage, submission_document  # noqa: F401  (Fixture)
from tests.factories import make_tenant


def _pending_in_quarantine(db, tenant_id: int):
    """Eine Einreichung, deren Datei noch ungeprüft in der Quarantäne liegt (ClamAV war beim Upload
    nicht erreichbar)."""
    assignment, _upload, stored = submission_document(db, tenant_id, "bericht.pdf", b"%PDF-1.7\n", scan_status="pending")
    key = f"quarantine/tenant-{tenant_id}/assignment-{assignment.id}/{uuid.uuid4().hex}.pdf"
    get_object_store().put_bytes(db, ABGABEBOX, key, b"%PDF-1.7\n")
    stored.storage_path = key
    db.flush()
    return assignment, stored.id, key


def _other_session(db) -> Session:
    """Zweiter Lauf: eigene Session (eigener Objekt-Cache) auf der Verbindung des Testrahmens."""
    return Session(bind=db.connection(), autoflush=False, future=True, join_transaction_mode="create_savepoint")


def _parallel_rescan(db, assignment_id: int) -> dict:
    with _other_session(db) as other:
        return SubmissionService().rescan_pending(other, assignment_id)


def _row(db, stored_file_id: int):
    return db.execute(
        text("SELECT scan_status, storage_path FROM stored_file WHERE id = :id"), {"id": stored_file_id}
    ).one_or_none()


def _log_statuses(db, assignment_id: int) -> list[str]:
    return [row[0] for row in db.execute(
        text("SELECT status FROM submission_upload_log WHERE assignment_id = :id ORDER BY id"), {"id": assignment_id}
    )]


def test_rescan_does_not_lock_a_file_another_run_released_before_the_scan(db, monkeypatch, document_storage):
    tenant = make_tenant(db)
    assignment, stored_id, quarantine_key = _pending_in_quarantine(db, tenant.id)
    target = quarantine_key.removeprefix("quarantine/")
    monkeypatch.setattr(scanner, "scan_large_file", lambda path, **kw: "clean")
    service = SubmissionService()
    original = service.repository.list_pending_files_for_assignment
    parallel: list[dict] = []

    def list_then_other_run(session, *, assignment_id):
        pending = original(session, assignment_id=assignment_id)
        parallel.append(_parallel_rescan(db, assignment_id))
        # Job storage_purge (jede Minute) entfernt die verschobene Quarantäne-Datei physisch
        assert get_object_store().purge_deleted(db) >= 1
        return pending

    monkeypatch.setattr(service.repository, "list_pending_files_for_assignment", list_then_other_run)

    result = service.rescan_pending(db, assignment.id)

    assert parallel[0]["clean"] == 1
    assert _row(db, stored_id) == ("clean", target)
    assert get_object_store().head(ABGABEBOX, target) is not None
    assert result["still_pending"] == 0 and result["infected"] == 0
    assert "scan_error" not in _log_statuses(db, assignment.id)


def test_rescan_survives_another_run_releasing_the_file_during_the_scan(db, monkeypatch, document_storage):
    tenant = make_tenant(db)
    assignment, stored_id, quarantine_key = _pending_in_quarantine(db, tenant.id)
    target = quarantine_key.removeprefix("quarantine/")
    calls: list[int] = []

    def scan(path, **kw):
        calls.append(1)
        if len(calls) == 1:
            # Der erste Lauf scannt noch, der zweite gibt die Datei inzwischen frei.
            assert _parallel_rescan(db, assignment.id)["clean"] == 1
        return "clean"

    monkeypatch.setattr(scanner, "scan_large_file", scan)

    result = SubmissionService().rescan_pending(db, assignment.id)

    assert _row(db, stored_id) == ("clean", target)
    assert get_object_store().head(ABGABEBOX, target) is not None
    assert result["still_pending"] == 0
    assert _log_statuses(db, assignment.id).count("rescan_clean") == 1


def test_rescan_skips_a_file_deleted_during_the_scan(db, monkeypatch, document_storage):
    tenant = make_tenant(db)
    assignment, stored_id, quarantine_key = _pending_in_quarantine(db, tenant.id)

    def scan(path, **kw):
        with _other_session(db) as other:
            other.execute(text("DELETE FROM submission_upload_file WHERE stored_file_id = :id"), {"id": stored_id})
            other.execute(text("DELETE FROM stored_file WHERE id = :id"), {"id": stored_id})
            get_object_store().delete(other, ABGABEBOX, quarantine_key)
            other.commit()
        return "clean"

    monkeypatch.setattr(scanner, "scan_large_file", scan)

    result = SubmissionService().rescan_pending(db, assignment.id)

    assert _row(db, stored_id) is None
    assert result["clean"] == 0 and result["still_pending"] == 0
