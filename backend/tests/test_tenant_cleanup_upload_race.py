"""Nebenläufigkeit beim «Mandant aufräumen» (Termine, Listeneinträge) - PRIV-003.

TenantCleanupService löscht zuerst die Dateien der Abgabe-Einreichungen (erase_uploads_of
committet) und danach alle Termine bzw. Listeneinträge per Massen-DELETE; die Einreichungen fallen
per Kaskade weg. Trifft genau dazwischen ein Upload der Abgabebox ein, verschwindet seine
Einreichung mit, die Datei (stored_file und Objekt) bleibt ohne Bezug liegen. Der Einzel-Löschweg
(test_event_delete_upload_race.py) ist dagegen geschützt.

Erwartet: auch die Datei des gleichzeitigen Uploads wird gelöscht.
"""
from __future__ import annotations

import io
from datetime import UTC, datetime

import pytest
from PIL import Image
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.db import engine
from app.core.storage import ABGABEBOX, get_object_store
from app.models import Event, ListEntry, Tenant
from app.models.entities import StoredFile, SubmissionAssignment, SubmissionUpload, SubmissionUploadFile
from app.services import deletion_service
from app.services.tenant_cleanup_service import TenantCleanupService
from tests.factories import make_event, make_list_definition, make_list_entry, make_tenant


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "storage" / "uploads"))
    monkeypatch.setattr(settings, "abgabebox_storage_root", str(tmp_path / "abgabebox"))
    monkeypatch.setattr(settings, "thumbnail_root", str(tmp_path / "thumbnails"))
    monkeypatch.setattr(settings, "storage_work_root", str(tmp_path / "work"))


def _png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (8, 6), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def _upload(db: Session, *, tenant_id: int, assignment_id: int, key: str, event_id: int | None = None, list_entry_id: int | None = None) -> int:
    """Wie abgabebox insert_full_upload: Einreichung + Datei in einer Transaktion, committet."""
    get_object_store().put_bytes(db, ABGABEBOX, key, _png(), content_type="image/png")
    upload = SubmissionUpload(assignment_id=assignment_id, event_id=event_id, list_entry_id=list_entry_id, status="submitted", submitted_at=datetime.now(UTC))
    stored_file = StoredFile(tenant_id=tenant_id, original_name="bericht.png", mime_type="image/png", storage_path=key, scan_status="clean")
    db.add_all([upload, stored_file])
    db.flush()
    db.add(SubmissionUploadFile(upload_id=upload.id, stored_file_id=stored_file.id))
    db.commit()
    return stored_file.id


def _late_upload_after_first_erase(monkeypatch, late: list[int], **upload_kwargs) -> None:
    import threading

    original = deletion_service.erase_uploads_of

    def erase_then_concurrent_upload(db, **kwargs):
        erased = original(db, **kwargs)
        if not late:
            late.append(-1)

            def run() -> None:
                with Session(engine) as abgabebox:
                    late[0] = _upload(abgabebox, **upload_kwargs)

            worker = threading.Thread(target=run)
            worker.start()
            worker.join(timeout=10)
            late.append(worker)  # type: ignore[arg-type]
        return erased

    monkeypatch.setattr(deletion_service, "erase_uploads_of", erase_then_concurrent_upload)


def _cleanup_tenant(tenant_id: int) -> None:
    with Session(engine) as cleanup:
        cleanup.execute(delete(StoredFile).where(StoredFile.tenant_id == tenant_id))
        cleanup.execute(delete(Tenant).where(Tenant.id == tenant_id))
        cleanup.commit()


def test_upload_arriving_while_events_are_cleaned_up_leaves_no_orphan(monkeypatch):
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Aufräumen Termine parallel")
        event = make_event(setup, tenant.id, title="Badetag")
        event.tag = "lager"
        assignment = SubmissionAssignment(tenant_id=tenant.id, title="Berichte", public_slug="berichte-cleanup-race", source_type="events", tag_filter="lager")
        setup.add(assignment)
        setup.flush()
        tenant_id, event_id, assignment_id = tenant.id, event.id, assignment.id
        _upload(setup, tenant_id=tenant_id, assignment_id=assignment_id, event_id=event_id, key="cleanup/frueh.png")

    late: list = []
    _late_upload_after_first_erase(monkeypatch, late, tenant_id=tenant_id, assignment_id=assignment_id, event_id=event_id, key="cleanup/spaet.png")
    try:
        with Session(engine) as db:
            TenantCleanupService().cleanup(db, tenant_id, ["events"])
            db.commit()
        late[1].join(timeout=30)
        assert not late[1].is_alive()
        with Session(engine) as check:
            assert check.get(Event, event_id) is None
            files = check.scalar(select(func.count()).select_from(StoredFile).where(StoredFile.tenant_id == tenant_id))
            assert files == 0, "Datei der gleichzeitigen Einreichung bleibt verwaist zurück"
    finally:
        _cleanup_tenant(tenant_id)


def test_upload_arriving_while_list_entries_are_cleaned_up_leaves_no_orphan(monkeypatch):
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Aufräumen Listen parallel")
        definition = make_list_definition(setup, tenant.id, "Mitglieder")
        entry = make_list_entry(setup, definition.id)
        assignment = SubmissionAssignment(tenant_id=tenant.id, title="Formulare", public_slug="formulare-cleanup-race", source_type="list", list_definition_id=definition.id)
        setup.add(assignment)
        setup.flush()
        tenant_id, entry_id, assignment_id = tenant.id, entry.id, assignment.id
        _upload(setup, tenant_id=tenant_id, assignment_id=assignment_id, list_entry_id=entry_id, key="cleanup/liste-frueh.png")

    late: list = []
    _late_upload_after_first_erase(monkeypatch, late, tenant_id=tenant_id, assignment_id=assignment_id, list_entry_id=entry_id, key="cleanup/liste-spaet.png")
    try:
        with Session(engine) as db:
            TenantCleanupService().cleanup(db, tenant_id, ["list_entries"])
            db.commit()
        late[1].join(timeout=30)
        assert not late[1].is_alive()
        with Session(engine) as check:
            assert check.get(ListEntry, entry_id) is None
            files = check.scalar(select(func.count()).select_from(StoredFile).where(StoredFile.tenant_id == tenant_id))
            assert files == 0, "Datei der gleichzeitigen Einreichung bleibt verwaist zurück"
    finally:
        _cleanup_tenant(tenant_id)
