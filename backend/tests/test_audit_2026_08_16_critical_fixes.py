"""Regression tests from the 2026-08-16 audit.

Die Word-Import-Befunde (S3: fremde Vorlage in analyze(), D10: Aufräumen nach dem Einfrieren)
entfielen mit dem Word-Import (1.17). Den Ausweg delete_protocol(..., bypass_freeze_check)
brauchte nur der Word-Import; er ist ebenfalls entfernt. Die übrigen Befunde bleiben.
"""
import json
import zipfile
from datetime import date

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models import Protocol, StoredFile
from app.services.protocol_service import ProtocolService
from app.services.tenant_import_service import TenantImportService
from app.services.tenant_transfer_common import build_row

from tests.factories import make_protocol, make_template, make_tenant
from tests.render_helpers import render_now


# --- D10: abgeschlossene Protokolle lassen sich nicht löschen ------------------------


def test_delete_protocol_rejects_frozen_protocol_by_default(db):
    """delete_protocol() (auch über DELETE /protocols/{id}) lehnt ein abgeschlossenes
    Protokoll mit 409 ab; einen Ausweg daran vorbei gibt es nicht (mehr)."""
    tenant = make_tenant(db)
    template = make_template(db, tenant.id)
    protocol = make_protocol(db, tenant.id, template.id, status="abgeschlossen")
    db.flush()

    service = ProtocolService()
    with pytest.raises(HTTPException) as exc_info:
        service.delete_protocol(db, protocol.id)
    assert exc_info.value.status_code == 409

    # Still there - the rejected delete must not have removed anything.
    assert db.get(Protocol, protocol.id) is not None


# --- S4 (tenant_import_service.py): manifest-controlled path traversal + ClamAV bypass ----
#
# TenantImportService._restore_file() joined the attacker-controlled `member_path` field
# from manifest.json (inside an uploaded tenant-import zip, POST /admin/tenants/import,
# require_admin_write) straight onto extract_dir with no containment check, unlike
# _safe_extract()'s zip-entry check a few lines below it - "../../../etc/passwd" or an
# absolute path ("/etc/passwd", which Path.__truediv__ treats as replacing the whole path)
# would read arbitrary files off the server's filesystem into the new tenant's storage.
#
# Separately, tenant_transfer_common.build_row() copied every manifest column 1:1 into the
# new DB row, including StoredFile.scan_status - a manifest shipping
# `"scan_status": "clean"` for a smuggled-in file would mark it as already having passed
# the ClamAV scan, skipping the scan workflow entirely (get_stored_file_content() in
# routes/files.py only blocks "infected"/"pending", it happily serves "clean").


def test_restore_file_rejects_relative_path_traversal_member_path(tmp_path):
    """Direct unit test of the fixed _restore_file(): a manifest member_path that walks out
    of extract_dir via '../' must raise instead of resolving to a path outside it."""
    service = TenantImportService()
    service.extract_dir = tmp_path / "extract"
    service.extract_dir.mkdir()
    (tmp_path / "outside.txt").write_text("should never be read")

    with pytest.raises(ValueError, match="Unsicherer Pfad"):
        service._restore_file(
            "../outside.txt", root=str(tmp_path / "storage"), new_tenant_id=1, subdir="files"
        )


def test_restore_file_rejects_absolute_member_path(tmp_path):
    """An absolute member_path (e.g. "/etc/passwd") must also be rejected - Path(a) / "/x"
    silently discards "a" per Python's own Path.__truediv__ semantics, so without the
    containment check this would let the manifest point straight at any file on disk."""
    service = TenantImportService()
    service.extract_dir = tmp_path / "extract"
    service.extract_dir.mkdir()

    with pytest.raises(ValueError, match="Unsicherer Pfad"):
        service._restore_file(
            "/etc/passwd", root=str(tmp_path / "storage"), new_tenant_id=1, subdir="files"
        )


def test_import_zip_aborts_when_stored_file_manifest_entry_uses_path_traversal(db, tmp_path):
    """Full-pipeline reproduction: a hand-crafted import zip whose stored_file row points its
    storage_path at a traversal target must abort the whole import with a clear error
    instead of copying a file from outside extract_dir into the new tenant's storage."""
    evil_zip = tmp_path / "traversal-manifest.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        manifest = {
            "format_version": 2,
            "scope": "full",
            "tables": {
                "tenant": {"id": 1, "name": "Attacker Tenant"},
                "stored_file": [
                    {
                        "id": 1,
                        "tenant_id": 1,
                        "original_name": "evil.bin",
                        "storage_path": "../../../etc/passwd",
                        "scan_status": "clean",
                    }
                ],
            },
        }
        zf.writestr("manifest.json", json.dumps(manifest))

    with pytest.raises(ValueError, match="Unsicherer Pfad"):
        TenantImportService().import_zip(db, evil_zip, "Should Not Exist")


def test_build_row_forces_scan_status_to_pending_ignoring_manifest_clean_claim():
    """Direct unit test of the fixed build_row(): a manifest dict claiming
    scan_status="clean" must not survive into the built ORM row - it must be forced to the
    safe "pending" default (the same state a fresh upload starts in), never trusted as-is.
    Also guards against StoredFile.scan_status's DB-level server_default of 'clean' - simply
    dropping the column from `values` would silently fall back to that unsafe default too."""
    data = {
        "tenant_id": 1,
        "original_name": "smuggled.bin",
        "mime_type": "application/octet-stream",
        "storage_path": "files/whatever.bin",
        "scan_status": "clean",
    }

    row = build_row(StoredFile, data, {"tenant_id": 1})

    assert row.scan_status == "pending"
    assert row.scan_status != "clean"


def test_build_row_scan_status_override_still_wins_over_forced_default():
    """Sanity check that the forced default doesn't break the legitimate use of `overrides`:
    TenantImportService._import_stored_files actually re-scans the restored bytes through
    ClamAV and passes the real result via overrides - that must still land in the row."""
    data = {
        "tenant_id": 1,
        "original_name": "checked.bin",
        "storage_path": "files/whatever.bin",
        "scan_status": "clean",  # manifest value - must be ignored either way
    }

    row = build_row(StoredFile, data, {"tenant_id": 1, "scan_status": "infected"})

    assert row.scan_status == "infected"


def test_import_zip_forces_pending_scan_status_despite_manifest_claiming_clean(db, tmp_path, monkeypatch):
    """End-to-end reproduction of the ClamAV-bypass half of S4: a manifest with a real file
    and a spoofed `"scan_status": "clean"` entry must not result in scan_status="clean" in
    the database after import. The real scanner call is monkeypatched to a deterministic
    "pending" (simulating the normal fail-open path when ClamAV can't be reached) so the
    test isn't at the mercy of whether a real ClamAV daemon is reachable in this environment -
    the point being tested is that the manifest's claim is never trusted, not what a live
    scan happens to return."""
    from app.services import tenant_import_service as svc_module

    monkeypatch.setattr(svc_module.scanner, "scan_file", lambda path, host, port: "pending")

    evil_zip = tmp_path / "spoofed-scan-status.zip"
    with zipfile.ZipFile(evil_zip, "w") as zf:
        manifest = {
            "format_version": 2,
            "scope": "full",
            "tables": {
                "tenant": {"id": 1, "name": "Attacker Tenant"},
                "stored_file": [
                    {
                        "id": 1,
                        "tenant_id": 1,
                        "original_name": "smuggled.bin",
                        "mime_type": "application/octet-stream",
                        "storage_path": "files/payload.bin",
                        "file_size_bytes": 7,
                        "checksum_sha256": "deadbeef",
                        "scan_status": "clean",  # attacker-spoofed
                    }
                ],
            },
        }
        zf.writestr("manifest.json", json.dumps(manifest))
        zf.writestr("files/payload.bin", b"payload")

    new_tenant, _warnings = TenantImportService().import_zip(db, evil_zip, "Spoofed Scan Status Import")

    imported = db.scalar(select(StoredFile).where(StoredFile.tenant_id == new_tenant.id))
    assert imported is not None
    assert imported.scan_status == "pending"
    assert imported.scan_status != "clean"


# --- S1: Protokoll-Export einer fremden Mandanten-ID -------------------------------------
#
# Ursprünglich prüfte der Protokoll-Quelltext-Export den Mandanten des Protokolls nicht. Die Dokument-Engine
# (POST /api/documents/render) löst protocol_id mandantengebunden auf und prüft zusätzlich das
# Protokoll-Leserecht; eine fremde ID ist von einer unbekannten nicht zu unterscheiden (404).


def test_s1_document_render_rejects_protocol_from_foreign_tenant(db):
    from app.api.routes import documents as documents_route
    from app.documents.service import DocumentRequest
    from tests.factories import make_current_user

    tenant_a = make_tenant(db, "Tenant A (S1)")
    tenant_b = make_tenant(db, "Tenant B (S1)")
    template_b = make_template(db, tenant_b.id)
    protocol_b = make_protocol(db, tenant_b.id, template_b.id, protocol_number="S1-B-1")
    user_a = make_current_user(tenant_a.id, role="admin")

    with pytest.raises(HTTPException) as exc_info:
        render_now(DocumentRequest(protocol_id=protocol_b.public_id), db=db, user=user_a)
    assert exc_info.value.status_code == 404


def test_s1_document_preview_passes_for_own_tenant_protocol(db):
    _sync_system_templates(db)
    """Gegenprobe: das eigene Protokoll passiert die Mandantenprüfung."""
    from app.api.routes import documents as documents_route
    from app.documents.service import DocumentRequest
    from tests.factories import make_current_user

    tenant_a = make_tenant(db, "Tenant A (S1b)")
    template_a = make_template(db, tenant_a.id)
    protocol_a = make_protocol(db, tenant_a.id, template_a.id, protocol_number="S1-A-1")
    user_a = make_current_user(tenant_a.id, role="admin")

    result = _run(documents_route.preview_document(DocumentRequest(protocol_id=protocol_a.public_id), _ConnectedRequest(), max_pages=1, db=db, user=user_a))
    assert result.pages


# --- S2: Listen-Export mit list_id eines fremden Mandanten --------------------------------
#
# Ursprünglich lud export_global_pdf die Liste ohne Mandantenprüfung. Der Listen-Provider der
# Dokument-Engine löst list_id mandantengebunden auf; eine fremde ID ergibt 404 und nie Inhalte.


def test_s2_document_list_rejects_list_definition_from_foreign_tenant(db):
    _sync_system_templates(db)
    from app.api.routes import documents as documents_route
    from app.documents.catalog import BlockSpec
    from app.documents.service import DocumentRequest
    from tests.factories import make_current_user, make_list_definition

    tenant_a = make_tenant(db, "Tenant A (S2)")
    tenant_b = make_tenant(db, "Tenant B (S2)")
    list_def_b = make_list_definition(db, tenant_b.id, name="Foreign List (S2)")
    user_a = make_current_user(tenant_a.id, role="admin")

    body = DocumentRequest(document_type="list", params={"list_id": str(list_def_b.public_id)})
    with pytest.raises(HTTPException) as exc_info:
        render_now(body, db=db, user=user_a)
    assert exc_info.value.status_code == 404


def test_s2_list_provider_rejects_list_definition_from_foreign_tenant(db):
    """Gleiches auf Provider-Ebene, unabhängig von der Route."""
    from app.documents.catalog import BlockSpec
    from app.documents.compiler import build_blocks
    from app.documents.context import BuildContext, DocumentNotFoundError
    from tests.factories import make_list_definition

    tenant_a = make_tenant(db, "Tenant A (S2b)")
    tenant_b = make_tenant(db, "Tenant B (S2b)")
    list_def_b = make_list_definition(db, tenant_b.id, name="Foreign List (S2b)")

    with pytest.raises(DocumentNotFoundError):
        build_blocks(BuildContext(db=db, tenant_id=tenant_a.id, language="de"), [BlockSpec(type="list_table", params={"list_id": str(list_def_b.public_id)})])
    # Ebenso ein Matrix-Block mit einer fremden bzw. unbekannten Block-ID
    with pytest.raises(DocumentNotFoundError):
        build_blocks(BuildContext(db=db, tenant_id=tenant_a.id, language="de"), [BlockSpec(type="matrix", params={"protocol_block_id": str(list_def_b.public_id)})])


def _run(coro):
    import asyncio

    return asyncio.run(coro)


# --- D1 (protocol_service.py): _cycle_bounds crashes on a schema-valid but real-invalid
# reset_month/reset_day combination (e.g. Feb 30) -----------------------------------------


def test_cycle_bounds_clamps_invalid_reset_day_instead_of_raising():
    """CycleConfig validates reset_month (1-12) and reset_day (1-31) independently, so
    reset_month=2, reset_day=30 is schema-valid but not a real calendar date. Before the
    fix, ProtocolService._cycle_bounds() built date(year, 2, 30) directly and raised
    ValueError, blocking every protocol-numbering call for the whole template. Fixed by
    routing through cycle_utils.reset_boundary(), which clamps to the last valid day of
    the month - mirrors the clamp cycle_utils.get_cycle_year() already had."""
    from app.services.protocol_service import ProtocolService

    service = ProtocolService()
    cycle_start, cycle_end = service._cycle_bounds(date(2026, 3, 1), reset_month=2, reset_day=30)

    # Clamped reset boundary is Feb 28, 2026 (2026 is not a leap year) -> cycle starts the
    # day after.
    assert cycle_start == date(2026, 3, 1)
    assert cycle_end == date(2027, 2, 28)


def test_cycle_bounds_still_matches_get_cycle_year_for_a_normal_reset_date():
    """Sanity check that the shared reset_boundary() helper didn't change behaviour for
    the common, already-valid case (reset_month=12, reset_day=31, the CycleConfig
    default)."""
    from app.core.cycle_utils import get_cycle_year
    from app.services.protocol_service import ProtocolService

    service = ProtocolService()
    d = date(2026, 6, 15)
    cycle_start, cycle_end = service._cycle_bounds(d, reset_month=12, reset_day=31)

    assert cycle_start.year == get_cycle_year(d, 12, 31)
    assert cycle_start == date(2026, 1, 1)
    assert cycle_end == date(2026, 12, 31)


# --- D8 (element_definition_service.py): matrix blocks with a foreign-tenant
# linked_list_id spread that tenant's list content into every protocol using them --------


def test_create_element_definition_rejects_linked_list_from_foreign_tenant(db):
    from app.schemas.template import ElementDefinitionBlockCreate, ElementDefinitionCreate
    from app.services.element_definition_service import ElementDefinitionService
    from tests.factories import make_list_definition

    tenant_a = make_tenant(db, "Tenant A (D8)")
    tenant_b = make_tenant(db, "Tenant B (D8)")
    foreign_list = make_list_definition(db, tenant_b.id, name="Foreign List (D8)")

    payload = ElementDefinitionCreate(
        title="Matrix mit fremder Liste",
        blocks=[
            ElementDefinitionBlockCreate(
                id=1,
                title="Tabelle",
                element_type_id=6,
                render_type_id=5,
                sort_index=1,
                configuration_json={"linked_list_id": foreign_list.public_id},
            )
        ],
    )

    service = ElementDefinitionService()
    with pytest.raises(ValueError, match="ListDefinition"):
        service.create_element_definition(db, payload, tenant_id=tenant_a.id)


def test_create_element_definition_accepts_linked_list_from_own_tenant(db):
    from app.schemas.template import ElementDefinitionBlockCreate, ElementDefinitionCreate
    from app.services.element_definition_service import ElementDefinitionService
    from tests.factories import make_list_definition

    tenant_a = make_tenant(db, "Tenant A (D8b)")
    own_list = make_list_definition(db, tenant_a.id, name="Own List (D8b)")

    payload = ElementDefinitionCreate(
        title="Matrix mit eigener Liste",
        blocks=[
            ElementDefinitionBlockCreate(
                id=1,
                title="Tabelle",
                element_type_id=6,
                render_type_id=5,
                sort_index=1,
                configuration_json={"linked_list_id": own_list.public_id},
            )
        ],
    )

    service = ElementDefinitionService()
    result = service.create_element_definition(db, payload, tenant_id=tenant_a.id)
    assert result.blocks[0].configuration_json["linked_list_id"] == own_list.public_id


def test_update_element_definition_rejects_linked_list_from_foreign_tenant(db):
    from app.models import ElementDefinition
    from app.schemas.template import (
        ElementDefinitionBlockCreate,
        ElementDefinitionCreate,
        ElementDefinitionUpdate,
    )
    from app.services import public_id_service
    from app.services.element_definition_service import ElementDefinitionService
    from tests.factories import make_list_definition

    tenant_a = make_tenant(db, "Tenant A (D8c)")
    tenant_b = make_tenant(db, "Tenant B (D8c)")
    foreign_list = make_list_definition(db, tenant_b.id, name="Foreign List (D8c)")

    service = ElementDefinitionService()
    created = service.create_element_definition(
        db,
        ElementDefinitionCreate(
            title="Matrix",
            blocks=[
                ElementDefinitionBlockCreate(
                    id=1, title="Tabelle", element_type_id=6, render_type_id=5, sort_index=1,
                )
            ],
        ),
        tenant_id=tenant_a.id,
    )

    update_payload = ElementDefinitionUpdate(
        blocks=[
            ElementDefinitionBlockCreate(
                id=1, title="Tabelle", element_type_id=6, render_type_id=5, sort_index=1,
                configuration_json={"linked_list_id": foreign_list.public_id},
            )
        ]
    )
    created_internal_id = public_id_service.resolve_internal_id(db, ElementDefinition, created.id)
    with pytest.raises(ValueError, match="ListDefinition"):
        service.update_element_definition(db, created_internal_id, update_payload)


class _ConnectedRequest:
    """Stand-in für den Request der Vorschau-Route: der Client bleibt verbunden."""

    async def is_disconnected(self) -> bool:
        return False


def _sync_system_templates(db):
    """Systemvorlagen wie beim App-Start in der Testtransaktion anlegen; ohne sie hing der Test
    davon ab, ob ein früherer Test den App-Start (und damit den Abgleich) ausgelöst hatte."""
    from app.documents.system_templates import sync_system_templates

    sync_system_templates(db)
    db.flush()

