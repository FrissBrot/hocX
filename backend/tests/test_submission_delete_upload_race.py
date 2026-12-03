"""Nebenläufigkeit beim Löschen einer Abgabe bzw. eines Elements einer Einzelabgabe (PRIV-003).

Beide Wege lesen zuerst die eingereichten Dateien und löschen danach die Abgabe bzw. das Element;
die Einreichungen fallen per Kaskade weg. Speichert die Abgabebox genau dazwischen eine Einreichung
(insert_full_upload), verschwindet deren Zeile mit, die Datei (stored_file und Objekt im
Abgabebox-Speicher) bleibt aber ohne jeden Bezug liegen, bis der Job orphaned_file_cleanup sie
nach Tagen findet. Beim Termin und beim Listeneintrag ist das Fenster geschlossen
(test_event_delete_upload_race.py), hier fehlte der Schutz.

Erwartet: Löschen und Speichern einer Einreichung laufen je Abgabe nacheinander (Element-Lock wie
beim Schliessen von Hand). Der Upload wartet und findet danach sein Ziel nicht mehr; die Abgabebox
speichert dann nichts und entfernt ihre Dateien selbst.

Ohne ``db``-Fixture: zwei echte Transaktionen, der Upload läuft in einem Thread.
"""

from __future__ import annotations

import threading
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import Tenant
from app.models.entities import (
    StoredFile,
    SubmissionAssignment,
    SubmissionManualElement,
    SubmissionUpload,
    SubmissionUploadFile,
)
from app.schemas.submission import SubmissionAssignmentUpdate, SubmissionManualElementWrite
from app.services import deletion_service
from app.services.submission_service import SUBMISSION_ELEMENT_LOCK_NAMESPACE, SubmissionService
from tests.factories import make_tenant


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "storage" / "uploads"))
    monkeypatch.setattr(settings, "abgabebox_storage_root", str(tmp_path / "abgabebox"))
    monkeypatch.setattr(settings, "thumbnail_root", str(tmp_path / "thumbnails"))
    monkeypatch.setattr(settings, "storage_work_root", str(tmp_path / "work"))


@pytest.fixture
def manual_assignment():
    """Einzelabgabe mit Standard-Element und einem weiteren Element."""
    with Session(engine) as setup:
        tenant = make_tenant(setup, "Abgabe löschen parallel")
        assignment = SubmissionAssignment(
            tenant_id=tenant.id, title="Berichte", public_slug=f"berichte-{uuid.uuid4().hex[:8]}", source_type="manual"
        )
        setup.add(assignment)
        setup.flush()
        default = SubmissionManualElement(tenant_id=tenant.id, assignment_id=assignment.id, is_default=True, name="Bericht", sort_index=0)
        extra = SubmissionManualElement(tenant_id=tenant.id, assignment_id=assignment.id, name="Fotos", sort_index=1)
        setup.add_all([default, extra])
        setup.commit()
        values = {
            "tenant_id": tenant.id, "assignment_id": assignment.id,
            "default_public_id": default.public_id, "extra_id": extra.id, "extra_public_id": extra.public_id,
        }
    yield values
    with Session(engine) as cleanup:
        cleanup.execute(delete(StoredFile).where(StoredFile.tenant_id == values["tenant_id"]))
        cleanup.execute(delete(Tenant).where(Tenant.id == values["tenant_id"]))
        cleanup.commit()


def _abgabebox_upload(result: dict, *, tenant_id: int, assignment_id: int, manual_element_id: int | None) -> None:
    """Wie abgabebox insert_full_upload: Element-Lock der Abgabe, Ziel noch vorhanden?, Einreichung
    + Datei in einer Transaktion. Scheitert das, speichert die Abgabebox nichts (und löscht ihre
    Objekte selbst)."""
    with Session(engine) as abgabebox:
        try:
            abgabebox.execute(
                text("SELECT pg_advisory_xact_lock(:ns, :assignment_id)"),
                {"ns": SUBMISSION_ELEMENT_LOCK_NAMESPACE, "assignment_id": assignment_id},
            )
            elements = abgabebox.execute(
                text("SELECT id, is_default FROM submission_manual_element WHERE assignment_id = :id"), {"id": assignment_id}
            ).all()
            if manual_element_id is None and elements and not any(row.is_default for row in elements):
                raise LookupError("Standard-Element entfernt")
            upload = SubmissionUpload(
                assignment_id=assignment_id, manual_element_id=manual_element_id, status="submitted", submitted_at=datetime.now(UTC)
            )
            stored_file = StoredFile(
                tenant_id=tenant_id, original_name="bericht.pdf", mime_type="application/pdf",
                storage_path=f"tenant-{tenant_id}/assignment-{assignment_id}/{uuid.uuid4().hex}.pdf", scan_status="clean",
            )
            abgabebox.add_all([upload, stored_file])
            abgabebox.flush()
            abgabebox.add(SubmissionUploadFile(upload_id=upload.id, stored_file_id=stored_file.id))
            abgabebox.commit()
            result["stored_file_id"] = stored_file.id
        except Exception as exc:  # noqa: BLE001 - erwartet nach dem Fix: das Ziel ist weg
            abgabebox.rollback()
            result["error"] = exc


def _upload_arrives_after(monkeypatch, name: str, result: dict, **upload_kwargs) -> None:
    """Nach dem ersten Aufruf von deletion_service.<name> (Dateien gelesen bzw. gelöscht) trifft
    die Einreichung der Abgabebox ein."""
    original = getattr(deletion_service, name)

    def wrapped(db, *args, **kwargs):
        value = original(db, *args, **kwargs)
        if "thread" not in result:
            worker = threading.Thread(target=_abgabebox_upload, args=(result,), kwargs=upload_kwargs)
            result["thread"] = worker
            worker.start()
            worker.join(timeout=3)  # mit Sperre wartet der Upload, ohne ist er längst fertig
        return value

    monkeypatch.setattr(deletion_service, name, wrapped)


def _assert_no_orphan(result: dict) -> None:
    result["thread"].join(timeout=30)
    assert not result["thread"].is_alive()
    if "stored_file_id" not in result:
        return  # Upload abgelehnt: die Abgabebox hat nichts gespeichert
    with Session(engine) as check:
        referenced = check.scalar(
            text("SELECT count(*) FROM submission_upload_file WHERE stored_file_id = :id"), {"id": result["stored_file_id"]}
        )
        assert check.get(StoredFile, result["stored_file_id"]) is None or referenced, (
            "Datei der gleichzeitigen Einreichung bleibt verwaist zurück"
        )


def test_upload_arriving_while_assignment_is_deleted_leaves_no_orphan(manual_assignment, monkeypatch):
    result: dict = {}
    _upload_arrives_after(
        monkeypatch, "assignment_preview", result,
        tenant_id=manual_assignment["tenant_id"], assignment_id=manual_assignment["assignment_id"],
        manual_element_id=manual_assignment["extra_id"],
    )
    with Session(engine) as db:
        assert SubmissionService().delete_assignment(db, manual_assignment["assignment_id"]) is True
    _assert_no_orphan(result)
    with Session(engine) as check:
        assert check.get(SubmissionAssignment, manual_assignment["assignment_id"]) is None


def test_upload_arriving_while_manual_element_is_removed_leaves_no_orphan(manual_assignment, monkeypatch):
    result: dict = {}
    _upload_arrives_after(
        monkeypatch, "erase_uploads_of", result,
        tenant_id=manual_assignment["tenant_id"], assignment_id=manual_assignment["assignment_id"],
        manual_element_id=manual_assignment["extra_id"],
    )
    payload = SubmissionAssignmentUpdate(
        manual_elements=[SubmissionManualElementWrite(id=manual_assignment["default_public_id"], name="Bericht")]
    )
    with Session(engine) as db:
        assert SubmissionService().update_assignment(db, manual_assignment["assignment_id"], payload) is not None
    _assert_no_orphan(result)
    with Session(engine) as check:
        assert check.get(SubmissionManualElement, manual_assignment["extra_id"]) is None


def test_upload_arriving_while_default_element_is_removed_leaves_no_orphan(manual_assignment, monkeypatch):
    result: dict = {}
    _upload_arrives_after(
        monkeypatch, "erase_uploads_of", result,
        tenant_id=manual_assignment["tenant_id"], assignment_id=manual_assignment["assignment_id"], manual_element_id=None,
    )
    payload = SubmissionAssignmentUpdate(
        manual_elements=[SubmissionManualElementWrite(id=manual_assignment["extra_public_id"], name="Fotos")]
    )
    with Session(engine) as db:
        assert SubmissionService().update_assignment(db, manual_assignment["assignment_id"], payload) is not None
    _assert_no_orphan(result)
    # Kein Geister-Upload am entfernten Standard-Element
    with Session(engine) as check:
        ghosts = check.scalar(
            text(
                "SELECT count(*) FROM submission_upload WHERE assignment_id = :id AND manual_element_id IS NULL "
                "AND event_id IS NULL AND list_entry_id IS NULL"
            ),
            {"id": manual_assignment["assignment_id"]},
        )
        assert ghosts == 0
