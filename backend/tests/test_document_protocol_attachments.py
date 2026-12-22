"""PDF-Ansicht und Text auch für Protokollanhänge (hocX 1.19): Word-Originale und andere Dokumente,
die als protocol_image an einem Protokoll hängen, bekommen über den document_sync-Backfill eine
Dokumentebene - gedrosselt wie die Texterkennung, mit Rechten und Stufe des Protokolls, ohne
Claude-Zugriff, Löschen räumt die erzeugten Dateien mit ab.

Nur erfundene Testdaten. Läuft in der äusseren Testtransaktion (conftest.db).
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, update

from app.api.routes import files as files_routes
from app.api.routes import managed_documents as routes
from app.core.config import settings
from app.models import ProtocolImage, StoredFile
from app.models.document_entities import DocumentFile, DocumentJob
from app.services import document_service, document_sync_service
from app.services.file_service import FileService
from tests.document_support import FIXTURES, document_storage, gallery_document, put_stored_file  # noqa: F401
from tests.factories import (
    make_current_user,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_template,
    make_tenant,
)


def _attachment(db, tenant_id: int, name: str = "sample.docx", *, number: str = "4/2026", status: str = "abgeschlossen"):
    """Word-Original als Anhang eines Protokolls (wie Migration 1650 bzw. Archiv-Import)."""
    template = make_template(db, tenant_id, name=f"Sitzung {number}")
    protocol = make_protocol(db, tenant_id, template.id, protocol_number=number, protocol_date=date(2026, 6, 21))
    protocol.status = status
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, configuration_snapshot_json={})
    stored_file = put_stored_file(db, tenant_id, name, (FIXTURES / name).read_bytes())
    image = ProtocolImage(protocol_element_block_id=block.id, stored_file_id=stored_file.id, sort_index=0)
    db.add(image)
    db.flush()
    return protocol, stored_file, image


def _age(db, *stored_files: StoredFile) -> None:
    for stored_file in stored_files:
        db.execute(update(StoredFile).where(StoredFile.id == stored_file.id).values(created_at=datetime.now(UTC) - timedelta(days=30)))
    db.flush()
    for stored_file in stored_files:
        db.refresh(stored_file)


def _list(db, user):
    params = {
        "date_from": None, "date_to": None, "skip": 0, "limit": 60, "source": None, "only_images": False, "exclude_images": False,
        "search": None, "tags": None, "sort_by": "created_at", "sort_dir": "desc",
    }
    return {item.id: item for item in files_routes.list_files(db=db, user=user, **params)}


def test_backfill_registers_protocol_attachments_with_pdf_and_text_job(db, document_storage):
    tenant = make_tenant(db)
    _protocol, word, _image = _attachment(db, tenant.id)
    _age(db, word)

    document_sync_service.run_tick(db)
    document_sync_service.run_tick(db)  # wiederholbar, keine Duplikate

    document = document_service.document_for_original(db, word.id)
    assert document is not None and document.source_kind == "upload"
    jobs = dict(db.execute(select(DocumentJob.kind, DocumentJob.priority).where(DocumentJob.document_version_id == document.current_version_id)).all())
    assert jobs == {"pdf": 1, "extract": 1}  # Bestand: Vorrang 1 (neue Uploads zuerst)
    assert db.scalar(select(DocumentFile.id).where(DocumentFile.stored_file_id == word.id).limit(2)) is not None


def test_backfill_skips_protocol_photos_infected_and_trashed_attachments(db, document_storage):
    tenant = make_tenant(db)
    _p1, photo, _i1 = _attachment(db, tenant.id, number="1/2026")
    photo.mime_type, photo.original_name = "image/png", "foto.png"
    _p2, infected, _i2 = _attachment(db, tenant.id, number="2/2026")
    infected.scan_status = "infected"
    _p3, trashed, _i3 = _attachment(db, tenant.id, number="3/2026")
    trashed.deleted_at = datetime.now(UTC)
    db.flush()
    _age(db, photo, infected)
    db.execute(update(StoredFile).where(StoredFile.id == trashed.id).values(created_at=datetime.now(UTC) - timedelta(days=30)))

    document_sync_service.register_missing_documents(db, limit=100)
    assert all(document_service.document_for_original(db, f.id) is None for f in (photo, infected, trashed))


def test_document_backfill_is_throttled_newest_first_but_fresh_uploads_are_not(db, document_storage, monkeypatch):
    # Limit in Aufträgen: 4 = Platz für zwei Dokumente (je PDF + Text)
    monkeypatch.setattr(settings, "document_ocr_backfill_max_queued", 4)
    tenant = make_tenant(db)
    old = [_attachment(db, tenant.id, number=f"{i}/2025")[1] for i in range(4)]
    _age(db, *old)
    fresh = gallery_document(db, tenant.id, "sample.odt")

    document_sync_service.register_missing_documents(db, limit=100)
    registered = [document_service.document_for_original(db, f.id) is not None for f in old]
    assert registered == [False, False, True, True]  # neueste zuerst
    assert document_service.document_for_original(db, fresh.id) is not None

    document_sync_service.register_missing_documents(db, limit=100)  # Warteschlange voll
    assert sum(document_service.document_for_original(db, f.id) is not None for f in old) == 2
    db.execute(update(DocumentJob).where(DocumentJob.tenant_id == tenant.id).values(status="done"))
    document_sync_service.register_missing_documents(db, limit=100)
    assert all(document_service.document_for_original(db, f.id) is not None for f in old)


def test_files_list_shows_pending_until_the_document_exists(db, document_storage):
    tenant = make_tenant(db)
    _protocol, word, _image = _attachment(db, tenant.id)
    photo = gallery_document(db, tenant.id, "foto.png", b"\x89PNG\r\n\x1a\n")
    admin = make_current_user(tenant.id, role="admin")

    items = _list(db, admin)
    assert items[word.public_id].document is None and items[word.public_id].document_pending is True
    assert items[photo.public_id].document_pending is False

    document_sync_service.register_missing_documents(db, limit=100)
    item = _list(db, admin)[word.public_id]
    assert item.document is not None and item.document.status == "processing" and item.document_pending is False


def test_attachment_document_follows_protocol_rights_level_and_tenant(db, document_storage):
    tenant, other = make_tenant(db), make_tenant(db)
    protocol, word, _image = _attachment(db, tenant.id, status="geplant")
    document = document_service.register_upload(db, word)
    db.flush()

    writer = make_current_user(tenant.id, role="writer")
    assert routes.get_document(document.public_id, db=db, user=writer).id == document.public_id

    # Nur abgeschlossene Protokolle lesbar: Entwurfsanhang wie unbekannt
    reader = dataclasses.replace(writer, permissions=frozenset({"meetings.read", "files.read", "photos.read"}))
    intruder = make_current_user(other.id, role="admin")
    for user in (reader, intruder):
        with pytest.raises(HTTPException) as info:
            routes.get_document(document.public_id, db=db, user=user)
        assert info.value.status_code == 404

    # Stufe der Datei (mindestens die des Protokolls, Archiv-Import) gilt auch für das Dokument
    protocol.status = "abgeschlossen"
    word.classification = 2
    db.flush()
    limited = make_current_user(tenant.id, role="admin", max_classification=1)
    with pytest.raises(HTTPException) as info:
        routes.get_document(document.public_id, db=db, user=limited)
    assert info.value.status_code == 404
    assert routes.get_document(document.public_id, db=db, user=make_current_user(tenant.id, role="admin", max_classification=2))


def test_removing_the_attachment_removes_document_and_generated_pdf(db, document_storage):
    tenant = make_tenant(db)
    _protocol, word, image = _attachment(db, tenant.id)
    document = document_service.register_upload(db, word)
    generated = put_stored_file(db, tenant.id, "sample.pdf", b"%PDF-1.4 generated")
    generated.storage_path = f"documents/tenant-{tenant.id}/x/y/view.pdf"
    db.add(DocumentFile(document_version_id=document.current_version_id, stored_file_id=generated.id, role="pdf", is_generated=True))
    db.flush()
    generated_id, word_id = generated.id, word.id

    assert FileService().delete_protocol_image(db, image.id)

    db.expire_all()
    assert db.get(StoredFile, word_id) is None
    assert db.get(StoredFile, generated_id) is None
    assert document_service.document_for_original(db, word_id) is None


def _with_generated_pdf(db, tenant_id: int, document):
    generated = put_stored_file(db, tenant_id, "view.pdf", (FIXTURES / "sample.pdf").read_bytes())
    db.add(DocumentFile(document_version_id=document.current_version_id, stored_file_id=generated.id, role="pdf", is_generated=True))
    db.flush()
    return generated


def test_pdf_of_a_confidential_protocol_attachment_downloads_only_encrypted(db, document_storage):
    """Security-Review 1.19: die erzeugte PDF-Ansicht hat keine Herkunftszeile - die Stufe des
    Protokolls kommt über das Original (K8: unverschlüsselt nur bis «intern», kein Browser-Cache)."""
    from app.models.document_entities import DocumentVersion

    tenant = make_tenant(db)
    protocol, word, _image = _attachment(db, tenant.id)
    protocol.classification = 2
    document = document_service.register_upload(db, word)
    _with_generated_pdf(db, tenant.id, document)
    version = db.get(DocumentVersion, document.current_version_id)
    admin = make_current_user(tenant.id, role="admin", max_classification=2)

    with pytest.raises(HTTPException) as info:
        routes.get_document_file(document.public_id, version.public_id, "pdf", request=None, download=True, db=db, user=admin)
    assert info.value.status_code == 409


def test_generated_pdf_follows_the_original_also_by_its_own_id(db, document_storage):
    from app.services.access_service import AccessService

    tenant, other = make_tenant(db), make_tenant(db)
    _protocol, word, _image = _attachment(db, tenant.id, status="geplant")
    generated = _with_generated_pdf(db, tenant.id, document_service.register_upload(db, word))
    access = AccessService()

    access.ensure_can_read_stored_file(db, make_current_user(tenant.id, role="writer"), generated.id)
    reader = dataclasses.replace(make_current_user(tenant.id, role="writer"), permissions=frozenset({"meetings.read", "files.read", "photos.read"}))
    for user in (reader, make_current_user(other.id, role="admin")):
        with pytest.raises(HTTPException) as info:
            access.ensure_can_read_stored_file(db, user, generated.id)
        assert info.value.status_code == 404
