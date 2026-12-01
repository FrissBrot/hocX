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


def test_replay_deletes_a_single_submission_file_that_is_linked_again(db):
    """Löschweg 1: eine von zwei Dateien einer Einreichung (delete_submission_files) - journaliert
    wird nur die Datei, die Einreichung bleibt."""
    tenant = make_tenant(db, "Replay Einreichung")
    upload = _upload(db, tenant.id, "replay-einreichung")
    first = _stored_file(db, tenant.id, "replay/eins.txt", namespace=ABGABEBOX)
    second = _stored_file(db, tenant.id, "replay/zwei.txt", namespace=ABGABEBOX)
    first_row = SubmissionUploadFile(upload_id=upload.id, stored_file_id=first.id)
    db.add_all([first_row, SubmissionUploadFile(upload_id=upload.id, stored_file_id=second.id, sort_index=1)])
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


def test_a_file_linked_again_after_the_erasure_is_kept_and_reported(db):
    """Abwägung: ein Verweis, der jünger ist als der Journal-Eintrag, kann nicht aus dem
    Sicherungsstand stammen (spätes Anwenden nach einem Restore ohne Replay) - die Datei bleibt und
    wird einzeln ausgewiesen, der Lauf gilt nicht als fehlgeschlagen."""
    tenant = make_tenant(db, "Replay neu verknüpft")
    todo_protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    todo = make_protocol_todo(db, make_protocol_element_block(db, make_protocol_element(db, todo_protocol.id).id, {}).id)
    now = _now(db)
    stored = _stored_file(db, tenant.id, "replay/neu.txt", created_at=now - timedelta(days=2))
    # Alter Verweis (aus dem Sicherungsstand) und ein neuer, nach der Löschung angelegter.
    db.add(DocumentExport(tenant_id=tenant.id, document_type="protocol", stored_file_id=stored.id, created_at=now - timedelta(days=2)))
    db.add(ProtocolTodoFile(protocol_todo_id=todo.id, stored_file_id=stored.id, created_at=now))
    db.flush()
    entry = erasure_journal.ErasureEntry("stored_file", stored.public_id, tenant.public_id, now - timedelta(days=1))

    result = erasure_journal.apply(db, [entry])

    assert (result["applied"], result["failed"], result["relinked"]) == (0, 0, 1)
    assert result["relinked_items"] == [{"kind": "stored_file", "id": str(stored.public_id), "reason": "neu verknüpft: protocol_todo_file"}]
    # Nichts wurde angefasst: Datei und beide Verweise stehen noch.
    assert db.get(StoredFile, stored.id) is not None
    assert db.scalar(select(DocumentExport.stored_file_id).where(DocumentExport.tenant_id == tenant.id)) == stored.id
    assert db.scalar(select(ProtocolTodoFile.stored_file_id).where(ProtocolTodoFile.protocol_todo_id == todo.id)) == stored.id


def test_failed_entries_are_listed_individually(db, monkeypatch):
    tenant = make_tenant(db, "Replay Fehler")
    stored = _stored_file(db, tenant.id, "replay/fehler.txt")
    entry = erasure_journal.ErasureEntry("stored_file", stored.public_id, tenant.public_id, _now(db))

    def _boom(db, entry, target):
        raise RuntimeError("geheim: interner Pfad")

    monkeypatch.setattr(erasure_journal, "_erase_stored_file", _boom)

    result = erasure_journal.apply(db, [entry])

    assert result["failed"] == 1
    # Art, ID und Grund - der Meldungstext selbst bleibt im Fehlerprotokoll.
    assert result["failures"] == [{"kind": "stored_file", "id": str(stored.public_id), "reason": "RuntimeError"}]
    assert "geheim" not in erasure_journal.describe(result["failures"])


def test_replay_is_limited_to_the_tenant_of_a_copy(db):
    """Mandanten-Kopie: die Datei eines anderen Mandanten wird auch mit Verweisen nicht angefasst."""
    source = make_tenant(db, "Replay Quelle")
    other = make_tenant(db, "Replay Fremd")
    stored = _stored_file(db, other.id, "replay/fremd.txt")
    db.add(DocumentExport(tenant_id=other.id, document_type="protocol", stored_file_id=stored.id))
    db.flush()
    entry = erasure_journal.ErasureEntry("stored_file", stored.public_id, source.public_id, _now(db))

    result = erasure_journal.apply(db, [entry], tenant_id=source.id)

    assert result["missing"] == 1 and result["applied"] == 0
    assert db.get(StoredFile, stored.id) is not None


def test_copy_entries_is_idempotent(db):
    entry = erasure_journal.ErasureEntry("stored_file", uuid.uuid4(), None, _now(db) - timedelta(minutes=5))

    assert erasure_journal.copy_entries(db, [entry]) == 1
    assert erasure_journal.copy_entries(db, [entry]) == 0
    assert db.scalar(text("SELECT count(*) FROM erasure_journal WHERE subject_public_id = :p"), {"p": entry.subject_public_id}) == 1


def test_replay_is_decided_by_the_journal_of_the_restored_state_not_by_time(db):
    """Ein Eintrag trägt den Beginn seiner Transaktion. Ob eine Löschung im Sicherungsstand schon
    enthalten ist, entscheidet darum dessen eigenes Journal: was dort steht, war vor dem Punkt
    committet und wird nicht nachgespielt; was fehlt (Löschung überspannte den Punkt), schon."""
    snapshot = _now(db) + timedelta(minutes=5)  # Punkt NACH dem Beginn dieser Transaktion
    in_dump, spanning = uuid.uuid4(), uuid.uuid4()
    erasure_journal.record(db, "stored_file", in_dump)  # vor dem Punkt committet: steht im Dump
    at = _now(db)
    candidates = [erasure_journal.ErasureEntry("stored_file", in_dump, None, at),
                  erasure_journal.ErasureEntry("stored_file", spanning, None, at)]  # nur in der laufenden DB / im Repository

    assert erasure_journal.replay_since(snapshot) == snapshot - erasure_journal.REPLAY_OVERLAP
    assert in_dump in {e.subject_public_id for e in erasure_journal.entries_since(db, erasure_journal.replay_since(snapshot))}
    assert [e.subject_public_id for e in erasure_journal.pending(db, candidates)] == [spanning]


def test_object_deleted_and_legitimately_recreated_before_the_point_is_not_erased_again(db):
    """Normalfall der Überlappung (Security-Review M2): eine Person wird gelöscht und - z. B. per
    Mandanten-Kopie mit gleicher public_id - noch vor dem Sicherungspunkt wieder angelegt. Ihr
    Journal-Eintrag liegt im Suchfenster vor dem Punkt, steht aber im Journal des Sicherungsstands
    und wird deshalb nicht nachgespielt."""
    from app.models import AppUser
    from app.services.participant_service import ParticipantService
    from tests.factories import make_app_user

    tenant = make_tenant(db, "Überlappung")
    make_app_user(db, email="ueberlappung-admin@example.com", tenant_id=tenant.id, role_code="admin")
    person = make_app_user(db, email="ueberlappung@example.com", tenant_id=tenant.id)
    public_id = person.public_id
    ParticipantService().delete_participant(db, person.id, tenant_id=tenant.id)
    db.add(AppUser(public_id=public_id, tenant_id=tenant.id, display_name="Wieder angelegt", login_enabled=False))
    db.flush()
    snapshot = _now(db) + timedelta(minutes=1)  # Sicherungspunkt danach: der Stand enthält Person UND Eintrag

    candidates = erasure_journal.entries_since(db, erasure_journal.replay_since(snapshot))
    assert public_id in {e.subject_public_id for e in candidates}
    todo = erasure_journal.pending(db, candidates)
    result = erasure_journal.apply(db, todo)

    assert public_id not in {e.subject_public_id for e in todo} and result["applied"] == 0
    assert db.scalar(select(AppUser.id).where(AppUser.public_id == public_id)) is not None


@pytest.mark.owner_setup(reason="Vorbereitung oder Aufräumen ändert append-only-Protokolle (audit_log, erasure_journal)")
def test_waived_erasure_is_never_replayed_by_a_later_restore(db):
    """Security-Review M2, Ablauf: (T0) eine Person wird irrtümlich endgültig gelöscht. (R) Ein
    älterer Punkt wird OHNE Replay wiederhergestellt - die Person ist wieder da, ihr Eintrag wird
    übernommen und als «verzichtet» gekennzeichnet. (T2) Ein späteres Backup enthält sie legitim.
    Kein späterer Restore - weder von T2 noch von einem anderen Punkt - löscht sie erneut."""
    from app.models import AppUser
    from app.services.participant_service import ParticipantService
    from tests.factories import make_app_user

    tenant = make_tenant(db, "Verzicht")
    make_app_user(db, email="verzicht-admin@example.com", tenant_id=tenant.id, role_code="admin")
    person = make_app_user(db, email="verzicht@example.com", tenant_id=tenant.id)
    gone = make_app_user(db, email="verzicht-weg@example.com", tenant_id=tenant.id)
    public_id, gone_public_id = person.public_id, gone.public_id
    older_point = _now(db) - timedelta(minutes=1)

    # T0: irrtümliche Löschung (und eine zweite, gewollte, deren Objekt es im alten Punkt nicht gibt)
    ParticipantService().delete_participant(db, person.id, tenant_id=tenant.id)
    ParticipantService().delete_participant(db, gone.id, tenant_id=tenant.id)
    live_journal = erasure_journal.entries_since(db, erasure_journal.replay_since(older_point))
    mine = [e for e in live_journal if e.subject_public_id in (public_id, gone_public_id)]
    assert len(mine) == 2

    # R: wiederhergestellter älterer Stand - Person wieder da, Journal des Stands kennt beide Einträge nicht.
    db.execute(text("DELETE FROM erasure_journal WHERE subject_public_id IN (:a, :b)"), {"a": public_id, "b": gone_public_id})
    db.add(AppUser(public_id=public_id, tenant_id=tenant.id, display_name="Zurück", login_enabled=False))
    db.flush()
    waived = erasure_journal.waive_existing(db, erasure_journal.pending(db, mine), reason="Irrtümlich gelöscht, bleibt")
    erasure_journal.copy_entries(db, waived)
    by_subject = {e.subject_public_id: e for e in waived}
    assert by_subject[public_id].waived_at is not None and by_subject[public_id].waived_reason == "Irrtümlich gelöscht, bleibt"
    # Nur was der Verzicht wieder in Kraft setzt: der Eintrag ohne Objekt im Stand bleibt wirksam.
    assert by_subject[gone_public_id].waived_at is None
    row = db.execute(text("SELECT waived_at, waived_reason FROM erasure_journal WHERE subject_public_id = :p"), {"p": public_id}).one()
    assert row.waived_at is not None and row.waived_reason == "Irrtümlich gelöscht, bleibt"

    # T2 + Restore von T2 (innerhalb von 24 h): Kandidaten aus der laufenden Datenbank enthalten den Eintrag ...
    t2 = _now(db) + timedelta(minutes=1)
    candidates = erasure_journal.entries_since(db, erasure_journal.replay_since(t2))
    assert public_id in {e.subject_public_id for e in candidates}
    # ... er wird aber nicht nachgespielt: weder gegen den Stand T2 (kennt ihn) ...
    assert public_id not in {e.subject_public_id for e in erasure_journal.pending(db, candidates)}
    # ... noch gegen einen Stand, dessen Journal ihn nicht kennt (Restore eines anderen, älteren Punkts).
    db.execute(text("DELETE FROM erasure_journal WHERE subject_public_id = :p"), {"p": public_id})
    assert public_id not in {e.subject_public_id for e in erasure_journal.pending(db, candidates)}
    # Selbst direkt übergeben wird ein verzichteter Eintrag nie angewendet.
    result = erasure_journal.apply(db, [e for e in candidates if e.subject_public_id == public_id])
    assert (result["applied"], result["skipped"]) == (0, 1)
    assert db.scalar(select(AppUser.id).where(AppUser.public_id == public_id)) is not None
    # Der Verzicht geht bei der Übernahme nicht verloren und wird nie zurückgenommen.
    erasure_journal.copy_entries(db, candidates)
    erasure_journal.copy_entries(db, [erasure_journal.ErasureEntry("app_user", public_id, tenant.public_id, by_subject[public_id].created_at)])
    assert db.scalar(text("SELECT waived_at FROM erasure_journal WHERE subject_public_id = :p"), {"p": public_id}) is not None
    # Gegenprobe: ohne Verzicht würde derselbe Eintrag die Person löschen.
    unwaived = erasure_journal.ErasureEntry("app_user", public_id, tenant.public_id, by_subject[public_id].created_at + timedelta(seconds=1))
    assert erasure_journal.apply(db, erasure_journal.pending(db, [unwaived]))["applied"] == 1
    assert db.scalar(select(AppUser.id).where(AppUser.public_id == public_id)) is None


def test_waiving_marks_a_tenant_entry_only_inside_the_given_tenant(db):
    """Art ``tenant`` (ganzer Mandant) und Mandanten-Kopie: gekennzeichnet wird nur, was im
    wiederhergestellten Stand vorhanden ist und - bei einer Kopie - zu deren Mandant gehört."""
    kept = make_tenant(db, "Verzicht Mandant")
    other = make_tenant(db, "Verzicht Fremd")
    now = _now(db)
    entries = [erasure_journal.ErasureEntry("tenant", kept.public_id, kept.public_id, now),
               erasure_journal.ErasureEntry("tenant", uuid.uuid4(), None, now)]  # gibt es im Stand nicht

    waived = erasure_journal.waive_existing(db, entries, reason="Mandant irrtümlich gelöscht")
    assert [e.waived_at is not None for e in waived] == [True, False]
    assert erasure_journal.pending(db, waived) == [waived[1]]
    assert [e.waived_at for e in erasure_journal.waive_existing(db, entries[:1], reason="x", tenant_id=other.id)] == [None]


def test_retention_rule_erases_a_gallery_file_through_the_public_path(db):
    """Regression (Integration 1.7): die Aufbewahrungsregel «Fotos» rief die private Funktion
    erasure_journal._erase mit der alten Signatur (Art als Text) auf - nach dem Umbau des Replays
    scheiterte jeder Vorschlag mit AttributeError. Jetzt über erase_gallery_file."""
    from app.models import GalleryImage
    from app.services import tenant_retention_service

    tenant = make_tenant(db, "Aufbewahrung Galerie")
    stored = _stored_file(db, tenant.id, "replay/galerie.txt")
    db.add(GalleryImage(tenant_id=tenant.id, stored_file_id=stored.id))
    db.flush()
    public_id = stored.public_id

    tenant_retention_service._apply(db, tenant.id, "gallery_image", stored.id)

    assert db.scalar(select(StoredFile.id).where(StoredFile.public_id == public_id)) is None
    assert [entry.kind for entry in _entries(db, public_id)] == ["stored_file"]


def test_retention_rule_keeps_a_gallery_file_that_is_used_elsewhere(db):
    """Anders als das Replay löst die Aufbewahrungsregel nur Galerie- und Protokollbild-Verweise:
    eine Datei, die noch an einer Pendenz hängt, bleibt (kein Journal-Eintrag belegt deren Löschung)."""
    from app.models import GalleryImage

    tenant = make_tenant(db, "Aufbewahrung verwendet")
    protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id)
    todo = make_protocol_todo(db, make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {}).id)
    stored = _stored_file(db, tenant.id, "replay/verwendet.txt")
    db.add_all([GalleryImage(tenant_id=tenant.id, stored_file_id=stored.id), ProtocolTodoFile(protocol_todo_id=todo.id, stored_file_id=stored.id)])
    db.flush()

    with pytest.raises(RuntimeError, match="noch verwendet"):
        erasure_journal.erase_gallery_file(db, stored)
    assert db.scalar(select(StoredFile.id).where(StoredFile.id == stored.id)) is not None


def test_no_caller_reaches_into_private_journal_functions():
    """Die Funktionen mit Unterstrich gehören dem Replay und ändern ihre Signatur mit ihm - andere
    Module nutzen nur die öffentlichen (record, apply, erase_gallery_file, …)."""
    import re
    from pathlib import Path

    app_dir = Path(__file__).resolve().parents[1] / "app"
    offenders = [f"{path.relative_to(app_dir)}:{number}" for path in app_dir.rglob("*.py") if path.name != "erasure_journal.py"
                 for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1) if re.search(r"erasure_journal\._[a-z]", line)]
    assert offenders == []
