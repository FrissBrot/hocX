"""Einreichung zweimal gleichzeitig löschen (Doppelklick, zwei Personen) - Nachtlauf 2026-12-03.

DELETE /submission-uploads/{id} las Einreichung und Dateien ohne Sperre. Lief eine zweite Anfrage
mit, während die erste die Einreichung samt Dateien entfernte, arbeitete sie am alten Stand weiter:
Fehler 400 bzw. ein zweiter Audit-Eintrag. Erwartet: die zweite Anfrage findet die Einreichung
nicht mehr (404), es gibt genau einen Audit-Eintrag.

Ohne ``db``-Fixture: echte Transaktionen; die erste Löschung läuft zwischen dem Laden und dem
Löschen der zweiten.
"""
from __future__ import annotations

import io
import uuid
from datetime import UTC, datetime

import pytest
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import delete, text
from sqlalchemy.orm import Session

from app.api.routes import submission_assignments as routes
from app.core.db import engine
from app.core.storage import ABGABEBOX, get_object_store
from app.models import Tenant
from app.models.entities import StoredFile, SubmissionAssignment, SubmissionUpload, SubmissionUploadFile
from tests.factories import make_app_user, make_current_user, make_tenant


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


@pytest.fixture
def upload():
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Einreichung doppelt löschen")
        admin = make_app_user(setup, f"admin-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id, role_code="admin")
        assignment = SubmissionAssignment(tenant_id=tenant.id, title="Berichte", public_slug=f"berichte-{uuid.uuid4().hex[:8]}", source_type="manual")
        setup.add(assignment)
        setup.flush()
        key = f"twice/{uuid.uuid4().hex}.png"
        get_object_store().put_bytes(setup, ABGABEBOX, key, _png(), content_type="image/png")
        row = SubmissionUpload(assignment_id=assignment.id, status="submitted", submitted_at=datetime.now(UTC))
        stored_file = StoredFile(tenant_id=tenant.id, original_name="bericht.png", mime_type="image/png", storage_path=key, scan_status="clean")
        setup.add_all([row, stored_file])
        setup.flush()
        setup.add(SubmissionUploadFile(upload_id=row.id, stored_file_id=stored_file.id))
        setup.commit()
        values = {"tenant_id": tenant.id, "admin_id": admin.id, "upload_id": row.id, "upload_public_id": row.public_id}
    yield values
    with Session(engine) as cleanup:
        cleanup.execute(delete(StoredFile).where(StoredFile.tenant_id == values["tenant_id"]))
        cleanup.execute(delete(Tenant).where(Tenant.id == values["tenant_id"]))
        cleanup.execute(text("DELETE FROM app_user WHERE id = :id"), {"id": values["admin_id"]})
        cleanup.commit()


def test_second_concurrent_delete_finds_nothing_and_audits_once(upload, monkeypatch):
    actor = make_current_user(upload["tenant_id"], role="admin", user_id=upload["admin_id"])
    original = routes._get_own_upload_or_404
    state: dict = {}

    def first_request_finishes_in_between(db, upload_id, user):
        found = original(db, upload_id, user)
        if not state:
            state["first"] = True
            with Session(engine) as other:
                state["result"] = routes.delete_submission_upload(upload["upload_public_id"], db=other, user=actor)
        return found

    monkeypatch.setattr(routes, "_get_own_upload_or_404", first_request_finishes_in_between)
    with Session(engine) as db:
        with pytest.raises(HTTPException) as excinfo:
            routes.delete_submission_upload(upload["upload_public_id"], db=db, user=actor)
    assert excinfo.value.status_code == 404
    assert state["result"] == {"deleted_files": 1}
    with Session(engine) as check:
        audits = check.scalar(
            text("SELECT count(*) FROM audit_log WHERE action = 'submission_upload.deleted' AND entity_id::text = :id"),
            {"id": str(upload["upload_id"])},
        )
        assert audits == 1
