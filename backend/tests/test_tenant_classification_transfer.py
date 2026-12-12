"""Klassifizierung bei Mandanten-Klon, -Export und -Import (hocX 1.16, Sicherheitsfix).

Eine vertrauliche Datei, ein Protokoll, Termin, Vorlage, Abgabe, Album oder PDF darf nach Klon
oder Import nie zu «intern» werden. Fehlt der Wert (alte Exporte), gilt der Standard «intern»;
ein ungültiger Wert weist den Import ab - nie still herabstufen.
"""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.core.storage import MAIN, get_object_store
from app.models.entities import (
    DocumentExport,
    Event,
    PhotoAlbum,
    Protocol,
    StoredFile,
    SubmissionAssignment,
    Template,
)
from app.services.tenant_clone_service import TenantCloneService
from app.services.tenant_export_service import TenantExportService
from app.services.tenant_import_service import TenantImportService
from tests.factories import make_cycle_config, make_event, make_protocol, make_template, make_tenant
from tests.test_tenant_export_import import _export_import, _read_manifest, _rewrite_manifest, _storage

CONFIDENTIAL = 2


def _seed(db, tenant_id: int) -> None:
    """Je Objektart mit Stufe «vertraulich» (2) und einer Mindeststufe aus dem Inhalt."""
    template = make_template(db, tenant_id, name="Vertraulich")
    template.classification = CONFIDENTIAL
    protocol = make_protocol(db, tenant_id, template.id, protocol_number="V-1")
    protocol.classification = CONFIDENTIAL
    protocol.classification_content = CONFIDENTIAL
    event = make_event(db, tenant_id, title="Vertraulicher Termin")
    event.classification = CONFIDENTIAL
    get_object_store().put_bytes(db, MAIN, f"uploads/tenant-{tenant_id}/geheim.pdf", b"%PDF-geheim")
    stored = StoredFile(
        tenant_id=tenant_id, original_name="geheim.pdf", mime_type="application/pdf",
        storage_path=f"uploads/tenant-{tenant_id}/geheim.pdf", file_size_bytes=11,
        classification=CONFIDENTIAL, classification_min=CONFIDENTIAL,
    )
    db.add(stored)
    cycle = make_cycle_config(db, tenant_id, name="Vereinsjahr")
    db.add(SubmissionAssignment(
        tenant_id=tenant_id, cycle_config_id=cycle.id, title="Berichte", public_slug="berichte", source_type="events", tag_filter="lager",
        cycle_offsets=[0], classification=CONFIDENTIAL,
    ))
    db.flush()


def _levels(db, tenant_id: int) -> dict[str, tuple[int, ...]]:
    result: dict[str, tuple[int, ...]] = {}
    for model in (Template, Protocol, Event, SubmissionAssignment, StoredFile, PhotoAlbum, DocumentExport):
        rows = db.scalars(select(model).where(model.tenant_id == tenant_id)).all()
        result[model.__tablename__] = tuple(sorted(int(row.classification) for row in rows))
    return result


def test_clone_keeps_confidential_level_per_object_type(db):
    source = make_tenant(db, "Quelle")
    _seed(db, source.id)

    cloned = TenantCloneService().clone_full(db, source.id, "Quelle (Kopie)")

    levels = _levels(db, cloned.id)
    assert levels["template"] == (CONFIDENTIAL,)
    assert CONFIDENTIAL in levels["protocol"]
    assert CONFIDENTIAL in levels["event"]
    assert levels["submission_assignment"] == (CONFIDENTIAL,)
    assert levels["stored_file"] == (CONFIDENTIAL,)
    cloned_file = db.scalar(select(StoredFile).where(StoredFile.tenant_id == cloned.id))
    assert cloned_file.classification_min == CONFIDENTIAL
    cloned_protocol = db.scalar(select(Protocol).where(Protocol.tenant_id == cloned.id))
    assert cloned_protocol.classification_content == CONFIDENTIAL


def test_import_keeps_confidential_level_per_object_type(db, monkeypatch, tmp_path):
    _storage(monkeypatch, tmp_path)
    source = make_tenant(db, "Quelle")
    _seed(db, source.id)
    album = PhotoAlbum(tenant_id=source.id, name="Vertrauliches Album", kind="manual", classification=CONFIDENTIAL)
    db.add(album)
    db.flush()
    protocol = db.scalar(select(Protocol).where(Protocol.tenant_id == source.id))
    db.add(DocumentExport(
        tenant_id=source.id, protocol_id=protocol.id, document_type="protocol", version_label="v0.1",
        content_hash="ab" * 32, classification=CONFIDENTIAL,
    ))
    db.flush()

    new_tenant, _warnings = _export_import(db, source.id, "full_abgabebox")

    levels = _levels(db, new_tenant.id)
    assert levels["template"] == (CONFIDENTIAL,)
    assert CONFIDENTIAL in levels["protocol"]
    assert CONFIDENTIAL in levels["event"]
    assert levels["submission_assignment"] == (CONFIDENTIAL,)
    assert levels["stored_file"] == (CONFIDENTIAL,)
    assert levels["photo_album"] == (CONFIDENTIAL,)
    assert levels["document_export"] == (CONFIDENTIAL,)
    imported_file = db.scalar(select(StoredFile).where(StoredFile.tenant_id == new_tenant.id))
    assert imported_file.classification_min == CONFIDENTIAL


def test_export_manifest_carries_the_level_of_every_classified_table(db):
    source = make_tenant(db, "Quelle")
    _seed(db, source.id)
    db.add(PhotoAlbum(tenant_id=source.id, name="Album", kind="manual", classification=CONFIDENTIAL))
    db.flush()

    zip_path, _ = TenantExportService().export(db, source.id, "full_abgabebox", include_credentials=True)
    try:
        tables = _read_manifest(zip_path)["tables"]
    finally:
        zip_path.unlink(missing_ok=True)

    for table in ("template", "protocol", "event", "stored_file", "submission_assignment", "photo_album"):
        assert tables[table], table
        assert all("classification" in row and "classification_min" in row for row in tables[table]), table
        assert CONFIDENTIAL in {row["classification"] for row in tables[table]}, table


def test_import_of_an_old_export_without_level_uses_the_default(db, monkeypatch, tmp_path):
    _storage(monkeypatch, tmp_path)
    source = make_tenant(db, "Alt")
    _seed(db, source.id)

    def strip(manifest):
        for rows in manifest["tables"].values():
            for row in rows:
                if isinstance(row, dict):
                    for key in ("classification", "classification_min", "classification_content"):
                        row.pop(key, None)

    zip_path, _ = TenantExportService().export(db, source.id, "full_abgabebox", include_credentials=True)
    try:
        _rewrite_manifest(zip_path, strip)
        new_tenant, _warnings = TenantImportService().import_zip(db, zip_path, "Alt (Import)")
    finally:
        zip_path.unlink(missing_ok=True)

    levels = _levels(db, new_tenant.id)
    assert levels["template"] == (1,)
    assert levels["stored_file"] == (1,)
    assert levels["submission_assignment"] == (1,)


@pytest.mark.parametrize("bad", [7, -1, "2", None, True])
def test_import_rejects_an_invalid_level_instead_of_downgrading(db, monkeypatch, tmp_path, bad):
    _storage(monkeypatch, tmp_path)
    source = make_tenant(db, "Ungueltig")
    _seed(db, source.id)

    def corrupt(manifest):
        manifest["tables"]["stored_file"][0]["classification"] = bad

    zip_path, _ = TenantExportService().export(db, source.id, "full_abgabebox", include_credentials=True)
    try:
        _rewrite_manifest(zip_path, corrupt)
        with pytest.raises(ValueError, match="Klassifizierungsstufe"):
            TenantImportService().import_zip(db, zip_path, "Ungueltig (Import)")
    finally:
        zip_path.unlink(missing_ok=True)


def test_legacy_pdf_cache_inherits_the_level_of_its_protocol(db, monkeypatch, tmp_path):
    """Altarchiv: protocol_export_cache kennt keine Stufe; das PDF erbt die des Protokolls."""
    _storage(monkeypatch, tmp_path)
    source = make_tenant(db, "Cache")
    _seed(db, source.id)
    protocol = db.scalar(select(Protocol).where(Protocol.tenant_id == source.id))

    def legacy(manifest):
        manifest["tables"]["protocol_export_cache"] = [
            {"id": 1, "protocol_id": protocol.id, "export_format": "pdf", "generated_file_id": None}
        ]

    zip_path, _ = TenantExportService().export(db, source.id, "full_abgabebox", include_credentials=True)
    try:
        _rewrite_manifest(zip_path, legacy)
        new_tenant, _warnings = TenantImportService().import_zip(db, zip_path, "Cache (Import)")
    finally:
        zip_path.unlink(missing_ok=True)

    assert _levels(db, new_tenant.id)["document_export"] == (CONFIDENTIAL,)
