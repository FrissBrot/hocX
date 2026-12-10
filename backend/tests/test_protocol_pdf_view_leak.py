"""Protokoll-PDF eines offenen Protokolls (1.14): nur für Personen mit Bearbeitungsrecht - wer nur
Entwürfe lesen darf, bekommt das PDF nie (früher: je Sicht, document_view_key). Die Protokollliste (latest_pdf_url), die Exportliste und der
Datei-Download dürfen dieses PDF an eine eingeschränkte Person deshalb nicht herausgeben."""
from __future__ import annotations

import secrets
import uuid
from datetime import date

import pytest
from fastapi import HTTPException

from app.api.routes import documents as document_routes
from app.api.routes import protocols as protocol_routes
from app.core.storage import MAIN, get_object_store
from app.documents.permissions import FULL_VIEW
from app.documents.service import DocumentRequest
from app.models import DocumentExport, StoredFile
from app.services.access_service import AccessService
from tests.factories import make_current_user, make_participant, make_protocol, make_template, make_tenant, system_role_permissions


@pytest.fixture(autouse=True)
def _isolated_storage(monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "storage_root", str(tmp_path / "storage"))


def _pdf(db, protocol, view: str) -> StoredFile:
    key = f"exports/generated/{secrets.token_hex(6)}.pdf"
    get_object_store().put_bytes(db, MAIN, key, secrets.token_bytes(16), content_type="application/pdf")
    stored = StoredFile(tenant_id=protocol.tenant_id, original_name="p.pdf", mime_type="application/pdf", storage_path=key, scan_status="clean")
    db.add(stored)
    db.flush()
    db.add(DocumentExport(
        tenant_id=protocol.tenant_id, protocol_id=protocol.id, document_type="protocol", title="Sitzung",
        stored_file_id=stored.id, language="de", content_hash="c", design_hash="d",
        options_json={"options": DocumentRequest().options.model_dump(mode="json"), "view": view},
    ))
    db.flush()
    return stored


def _setup(db):
    tenant = make_tenant(db, "Verein PDF-Sicht")
    template = make_template(db, tenant.id)
    # Nutzerentscheid 1.12.2: abgeschlossene Protokolle sehen alle Leser vollständig (auch das volle
    # PDF, test_closed_protocol_full_view_1122.py) - die Sicht schützt weiter offene Protokolle: hier
    # ein durchgeführtes Protokoll und eine Person mit «Entwürfe ansehen», aber ohne Bussen-/Finanzrechte
    protocol = make_protocol(db, tenant.id, template.id, protocol_number="S-1", protocol_date=date(2026, 3, 1), status="durchgeführt")
    me = make_participant(db, tenant.id, "Lea Leserin")
    reader = make_current_user(tenant.id, role="reader", user_id=me.id, permissions=system_role_permissions("reader") | {"meetings.read_drafts"})
    full = _pdf(db, protocol, FULL_VIEW)  # Auto-PDF beim Abschliessen: alle Bussen, Kontostand
    return protocol, reader, full


def test_protocol_list_does_not_hand_the_full_pdf_to_a_restricted_reader(db):
    protocol, reader, full = _setup(db)

    listed = protocol_routes.list_protocols(q=None, status_filter=None, skip=0, limit=100, db=db, user=reader)

    row = next(item for item in listed if item.id == protocol.public_id)
    assert row.latest_pdf_url != f"/api/stored-files/{full.public_id}/content"


def test_restricted_reader_cannot_download_the_full_protocol_pdf(db):
    protocol, reader, full = _setup(db)

    with pytest.raises(HTTPException) as excinfo:
        AccessService().ensure_can_read_stored_file(db, reader, full.id)
    assert excinfo.value.status_code == 404


def test_own_view_pdf_from_before_1_14_is_no_longer_delivered(db):
    """1.14: ein PDF pro Protokollstand - eine eigene Fassung (Sicht «user:<id>») aus früheren
    Versionen liefert hocX nicht mehr aus, auch nicht an die Person selbst."""
    protocol, reader, _full = _setup(db)
    own = _pdf(db, protocol, f"user:{reader.user_id}")

    with pytest.raises(HTTPException) as excinfo:
        AccessService().ensure_can_read_stored_file(db, reader, own.id)
    assert excinfo.value.status_code == 404
    listed = protocol_routes.list_protocols(q=None, status_filter=None, skip=0, limit=100, db=db, user=reader)
    row = next(item for item in listed if item.id == protocol.public_id)
    assert row.latest_pdf_url is None


def test_export_list_hides_full_pdf_from_restricted_reader(db):
    protocol, reader, full = _setup(db)

    exports = document_routes.list_document_exports(
        protocol_id=protocol.public_id, document_type=None, limit=20, offset=0, db=db, user=reader,
    )
    assert all(item.generated_file_id != full.public_id for item in exports)


def test_unrestricted_user_still_gets_the_full_pdf(db):
    protocol, _reader, full = _setup(db)
    admin = make_current_user(protocol.tenant_id, role="admin", user_id=uuid.uuid4().int % 100000 + 100000)

    AccessService().ensure_can_read_stored_file(db, admin, full.id)


def test_files_tab_does_not_hand_the_full_pdf_to_a_restricted_reader(db):
    """Security-Review 2026-11-25: über den Dateien-Tab (managed documents) lieferten Detail,
    Datei und extrahierter Text die Versionen des Protokollexport-Dokuments ohne Sichtprüfung."""
    from app.api.routes import managed_documents as managed_routes
    from app.models import DocumentFile
    from app.services import document_service
    from sqlalchemy import select

    protocol, reader, full = _setup(db)
    result = document_service.record_protocol_export(
        db, tenant_id=protocol.tenant_id, protocol_id=protocol.id, export_kind="protocol", display_name="Sitzung",
        stored_file=full, fingerprint="voll", label="v1.0",
    )
    role = db.scalar(select(DocumentFile.role).where(DocumentFile.document_version_id == result.version.id, DocumentFile.stored_file_id == full.id))
    db.flush()

    detail = managed_routes.get_document(result.document.public_id, db=db, user=reader)
    assert detail.versions == []
    with pytest.raises(HTTPException) as file_exc:
        managed_routes.get_document_file(result.document.public_id, result.version.public_id, role, request=None, download=False, db=db, user=reader)
    assert file_exc.value.status_code == 404
    with pytest.raises(HTTPException) as text_exc:
        managed_routes.get_document_text(result.document.public_id, result.version.public_id, format="plain", db=db, user=reader)
    assert text_exc.value.status_code == 404

    admin = make_current_user(protocol.tenant_id, role="admin", user_id=uuid.uuid4().int % 100000 + 100000)
    assert [version.id for version in managed_routes.get_document(result.document.public_id, db=db, user=admin).versions] == [result.version.public_id]
