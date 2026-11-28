"""Datenschutz-Audit 2026-11-28, DEL-03: Das Nachspielen einer Dateilöschung aus dem Löschjournal
muss auch dann gelingen, wenn die Datei im wiederhergestellten Stand wieder an der Zeile hängt, die
beim Original mitgelöscht wurde (Einreichungsdatei, Word-Import-Dokument, Pendenz-Anhang,
Dokument-Export).

«Wiederhergestellter Stand» wird wie in test_privacy_erasure_journal.py nachgebildet: nach der
Löschung werden dieselben Zeilen (gleiche public_id) erneut angelegt - mit einem created_at VOR der
Löschung, wie es ein echter Restore mitbringt."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.core.storage import ABGABEBOX, MAIN, get_object_store
from app.models import (
    DocumentExport,
    ProtocolTodoFile,
    StoredFile,
    SubmissionAssignment,
    SubmissionUpload,
    SubmissionUploadFile,
    WordImportDocument,
)
from app.services import deletion_service, erasure_journal
from app.services.file_service import FileService
from app.services.word_import_queue_service import WordImportQueueService
from tests.factories import make_protocol, make_protocol_element, make_protocol_element_block, make_protocol_todo, make_template, make_tenant

# Stand vor der Korrektur: das Replay löst nur Galerie- und Protokollbild-Verweise und meldet sonst
# «Datei wird noch verwendet» (failed). Die Tests beschreiben das Soll und sind bis zur Korrektur als
# erwarteter Fehlschlag markiert - schlagen sie hier NICHT fehl (XPASS), trifft DEL-03 nicht zu.
_del_03 = pytest.mark.xfail(strict=True, raises=AssertionError, reason="DEL-03: Replay scheitert an wieder vorhandenen Verweisen")


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))
    monkeypatch.setattr(settings, "upload_root", str(tmp_path / "storage" / "uploads"))
    monkeypatch.setattr(settings, "abgabebox_storage_root", str(tmp_path / "abgabebox"))
    monkeypatch.setattr(settings, "thumbnail_root", str(tmp_path / "thumbnails"))


def _now(db) -> datetime:
    return db.scalar(text("SELECT now()"))


def _stored_file(db, tenant_id: int, key: str, *, namespace: str = MAIN, public_id: uuid.UUID | None = None,
                 created_at: datetime | None = None) -> StoredFile:
    get_object_store().put_bytes(db, namespace, key, b"inhalt", content_type="text/plain")
    stored = StoredFile(tenant_id=tenant_id, original_name=key.rsplit("/", 1)[-1], mime_type="text/plain", storage_path=key, scan_status="clean")
    if public_id is not None:
        stored.public_id = public_id
    if created_at is not None:
        stored.created_at = created_at
    db.add(stored)
    db.flush()
    return stored


def _entries(db, public_id: uuid.UUID) -> list[erasure_journal.ErasureEntry]:
    since = _now(db) - timedelta(seconds=1)
    return [entry for entry in erasure_journal.entries_since(db, since) if entry.subject_public_id == public_id]


def _upload(db, tenant_id: int, slug: str) -> SubmissionUpload:
    assignment = SubmissionAssignment(tenant_id=tenant_id, title="Fotos", public_slug=slug, source_type="manual")
    db.add(assignment)
    db.flush()
    upload = SubmissionUpload(assignment_id=assignment.id, status="submitted")
    db.add(upload)
    db.flush()
    return upload


@_del_03
def test_replay_deletes_a_single_submission_file_that_is_linked_again(db):
    """Löschweg 1: eine von zwei Dateien einer Einreichung (delete_submission_files) - journaliert
    wird nur die Datei, die Einreichung bleibt."""
    tenant = make_tenant(db, "Replay Einreichung")
    upload = _upload(db, tenant.id, "replay-einreichung")
    first = _stored_file(db, tenant.id, "replay/eins.txt", namespace=ABGABEBOX)
    second = _stored_file(db, tenant.id, "replay/zwei.txt", namespace=ABGABEBOX)
    first_row = SubmissionUploadFile(upload_id=upload.id, stored_file_id=first.id)
    db.add_all([first_row, SubmissionUploadFile(upload_id=upload.id, stored_file_id=second.id)])
    db.flush()
    public_id, second_id = first.public_id, second.id

    deletion_service.delete_submission_files(db, [(first_row, first)], file_service=FileService())
    entries = _entries(db, public_id)
    assert [entry.kind for entry in entries] == ["stored_file"]

    # Wie nach einem Restore: Datei und Einreichungszeile sind wieder da.
    before = _now(db) - timedelta(hours=1)
    restored = _stored_file(db, tenant.id, "replay/eins.txt", namespace=ABGABEBOX, public_id=public_id, created_at=before)
    db.add(SubmissionUploadFile(upload_id=upload.id, stored_file_id=restored.id, created_at=before))
    db.flush()

    result = erasure_journal.apply(db, entries)

    assert result["failed"] == 0 and result["applied"] == 1
    assert db.scalar(select(StoredFile.id).where(StoredFile.public_id == public_id)) is None
    # Die andere Datei und die Einreichung bleiben unberührt.
    assert db.get(StoredFile, second_id) is not None
    assert db.scalar(select(SubmissionUploadFile.id).where(SubmissionUploadFile.stored_file_id == second_id)) is not None
    assert db.get(SubmissionUpload, upload.id) is not None


@_del_03
def test_replay_deletes_a_word_import_document_that_is_linked_again(db):
    """Löschweg 2: noch nicht importiertes Word-Dokument (WordImportQueueService.delete_document)."""
    tenant = make_tenant(db, "Replay Word")
    template = make_template(db, tenant.id)
    stored = _stored_file(db, tenant.id, "replay/protokoll.docx")
    document = WordImportDocument(tenant_id=tenant.id, template_id=template.id, stored_file_id=stored.id,
                                  original_filename="protokoll.docx", display_name="Protokoll")
    db.add(document)
    db.flush()
    public_id = stored.public_id

    assert WordImportQueueService().delete_document(db, tenant_id=tenant.id, document_id=document.id)
    entries = _entries(db, public_id)
    assert [entry.kind for entry in entries] == ["stored_file"]

    before = _now(db) - timedelta(hours=1)
    restored = _stored_file(db, tenant.id, "replay/protokoll.docx", public_id=public_id, created_at=before)
    db.add(WordImportDocument(tenant_id=tenant.id, template_id=template.id, stored_file_id=restored.id,
                              original_filename="protokoll.docx", display_name="Protokoll", created_at=before))
    db.flush()

    result = erasure_journal.apply(db, entries)

    assert result["failed"] == 0 and result["applied"] == 1
    assert db.scalar(select(StoredFile.id).where(StoredFile.public_id == public_id)) is None
    assert db.scalar(select(WordImportDocument.id).where(WordImportDocument.tenant_id == tenant.id)) is None


@_del_03
def test_replay_deletes_a_file_that_is_attached_to_a_todo_again(db):
    tenant = make_tenant(db, "Replay Pendenz")
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {})
    todo = make_protocol_todo(db, block.id)
    before = _now(db) - timedelta(hours=1)
    stored = _stored_file(db, tenant.id, "replay/anhang.txt", created_at=before)
    db.add(ProtocolTodoFile(protocol_todo_id=todo.id, stored_file_id=stored.id, created_at=before))
    db.flush()
    entry = erasure_journal.ErasureEntry("stored_file", stored.public_id, tenant.public_id, _now(db))

    result = erasure_journal.apply(db, [entry])

    assert result["failed"] == 0 and result["applied"] == 1
    assert db.scalar(select(StoredFile.id).where(StoredFile.public_id == entry.subject_public_id)) is None
    assert db.scalar(select(ProtocolTodoFile.stored_file_id).where(ProtocolTodoFile.protocol_todo_id == todo.id)) is None
    assert db.get(type(todo), todo.id) is not None


@_del_03
def test_replay_deletes_a_file_behind_a_document_export_and_keeps_the_export_record(db):
    tenant = make_tenant(db, "Replay Export")
    before = _now(db) - timedelta(hours=1)
    stored = _stored_file(db, tenant.id, "replay/export.pdf", created_at=before)
    export = DocumentExport(tenant_id=tenant.id, document_type="protocol", stored_file_id=stored.id, created_at=before)
    db.add(export)
    db.flush()
    entry = erasure_journal.ErasureEntry("stored_file", stored.public_id, tenant.public_id, _now(db))

    result = erasure_journal.apply(db, [entry])

    assert result["failed"] == 0 and result["applied"] == 1
    assert db.scalar(select(StoredFile.id).where(StoredFile.public_id == entry.subject_public_id)) is None
    # Wie beim Original (ON DELETE SET NULL): der Export-Datensatz bleibt ohne Datei bestehen.
    db.expire_all()
    assert db.get(DocumentExport, export.id).stored_file_id is None
