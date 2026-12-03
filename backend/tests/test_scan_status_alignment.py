"""Security-Audit 2026-11-28, M12 (C-03, C-04, C-05): Scan-Status und MIME auf allen Eingangswegen.

- C-03: Document-Studio-Asset bei Scanner-Ausfall («pending») abgelehnt (kein Status, kein Rescan).
- C-04: Inline nur für eine feste Typenliste; Asset-Route liefert fremde MIME-Werte als Download;
  der Mandantenimport bestimmt den MIME-Typ aus dem Inhalt.
- C-05: importierte Assets/Logos laufen durch die Upload-Prüfungen; eine importierte Abgabebox-Datei
  mit «pending» wird beim Rescan freigegeben statt dauerhaft gesperrt.
"""
from __future__ import annotations

import asyncio
import io
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from app import scanner
from app.api.routes import document_studio as studio_routes
from app.api.routes import files as files_routes
from app.core.config import settings
from app.core.storage import ABGABEBOX, MAIN, get_object_store
from app.documents import assets as asset_service
from app.models import DocumentAsset
from app.models.entities import GalleryImage, StoredFile
from app.services import tenant_import_service
from app.services.submission_service import SubmissionService
from tests.factories import make_current_user, make_tenant


def _png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (16, 16), "teal").save(out, format="PNG")
    return out.getvalue()


SVG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'


# --- C-03 -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("verdict", ["pending", "error"])
def test_asset_upload_is_rejected_when_the_scan_has_no_verdict(db, monkeypatch, verdict):
    async def scan(contents, **kwargs):
        return [verdict] * len(contents)

    monkeypatch.setattr(scanner, "scan_many", scan)
    tenant = make_tenant(db)
    with pytest.raises(asset_service.AssetValidationError, match="apiError.scanFailed"):
        asyncio.run(asset_service.create_asset(db, tenant.id, kind="image", filename="logo.png", content=_png(), user_id=None))
    assert db.query(DocumentAsset).filter(DocumentAsset.tenant_id == tenant.id).count() == 0


# --- C-04 -----------------------------------------------------------------------------------------


def test_stored_file_with_svg_mime_is_served_as_download(db):
    tenant = make_tenant(db)
    key = f"uploads/tenant-{tenant.id}/test/bild.svg"
    get_object_store().put_bytes(db, MAIN, key, SVG)
    stored = StoredFile(tenant_id=tenant.id, original_name="bild.svg", mime_type="image/svg+xml", storage_path=key,
                        scan_status="clean", file_size_bytes=len(SVG))
    db.add(stored)
    db.flush()
    db.add(GalleryImage(tenant_id=tenant.id, stored_file_id=stored.id))
    db.flush()
    response = files_routes.get_stored_file_content(stored.public_id, db=db, user=make_current_user(tenant.id, role="writer"))
    assert response.headers["content-disposition"].startswith("attachment")
    assert response.headers["x-content-type-options"] == "nosniff"


def test_inline_list_is_fixed():
    from app.services.upload_pipeline import INLINE_SAFE_MIME_TYPES

    assert "image/svg+xml" not in INLINE_SAFE_MIME_TYPES and "text/html" not in INLINE_SAFE_MIME_TYPES
    assert {"image/jpeg", "image/png", "application/pdf", "video/mp4"} <= INLINE_SAFE_MIME_TYPES


def test_asset_with_foreign_mime_is_served_as_octet_stream_download(db):
    tenant = make_tenant(db)
    key = f"document_assets/tenant-{tenant.id}/fremd.html"
    get_object_store().put_bytes(db, MAIN, key, b"<html><script>alert(1)</script></html>")
    asset = DocumentAsset(tenant_id=tenant.id, kind="image", category="image", name="x", mime_type="text/html", storage_path=key, file_size_bytes=10)
    db.add(asset)
    db.flush()
    response = studio_routes.get_document_asset_content(asset.public_id, db=db, user=make_current_user(tenant.id, role="admin"))
    assert response.media_type == "application/octet-stream"
    assert response.headers["content-disposition"] == "attachment"
    assert asset_service.served_media_type("image/png") == ("image/png", False)
    assert asset_service.served_media_type("font/ttf") == ("font/ttf", False)


def test_import_determines_mime_from_content(tmp_path):
    def sniff(name: str, content: bytes) -> str:
        path = tmp_path / name
        path.write_bytes(content)
        return tenant_import_service._sniffed_import_mime(path, name)

    assert sniff("bild.svg", SVG) == "application/octet-stream"
    assert sniff("tarnung.png", SVG) == "application/octet-stream"
    assert sniff("echt.png", _png()) == "image/png"
    assert sniff("bericht.pdf", b"%PDF-1.7\n...") == "application/pdf"
    assert sniff("notiz.txt", b"Hallo") == "text/plain"


# --- C-05 -----------------------------------------------------------------------------------------


class _Importer(tenant_import_service.TenantImportService):
    def __init__(self, db):  # nur die Prüfhilfen, ohne Archiv
        self.db = db
        self.warnings = []


def test_import_skips_invalid_font_and_uncleanly_scanned_assets(db, monkeypatch):
    tenant = make_tenant(db)
    store = get_object_store()
    importer = _Importer(db)
    monkeypatch.setattr(scanner, "scan_bytes", lambda content, **kw: "clean")
    font_key = f"tenant_imports/tenant-{tenant.id}/document_assets/kaputt.ttf"
    store.put_bytes(db, MAIN, font_key, b"keine schrift")
    assert importer._checked_asset(font_key, kind="font", label="Kaputt") is None
    image_key = f"tenant_imports/tenant-{tenant.id}/document_assets/logo.png"
    store.put_bytes(db, MAIN, image_key, _png())
    checked = importer._checked_asset(image_key, kind="image", label="Logo")
    assert checked is not None and checked["mime_type"] == "image/png" and checked["width_px"] == 16

    monkeypatch.setattr(scanner, "scan_bytes", lambda content, **kw: "pending")
    pending_key = f"tenant_imports/tenant-{tenant.id}/document_assets/logo2.png"
    store.put_bytes(db, MAIN, pending_key, _png())
    assert importer._checked_asset(pending_key, kind="image", label="Logo 2") is None
    assert len(importer.warnings) == 2


def test_import_normalizes_or_drops_the_tenant_logo(db, monkeypatch):
    tenant = make_tenant(db)
    store = get_object_store()
    importer = _Importer(db)
    monkeypatch.setattr(scanner, "scan_bytes", lambda content, **kw: "clean")
    svg_key = f"tenant_imports/tenant-{tenant.id}/profile/logo.svg"
    store.put_bytes(db, MAIN, svg_key, SVG)
    assert importer._checked_profile_image(svg_key, new_tenant_id=tenant.id) is None
    png_key = f"tenant_imports/tenant-{tenant.id}/profile/logo.png"
    store.put_bytes(db, MAIN, png_key, _png())
    stored = importer._checked_profile_image(png_key, new_tenant_id=tenant.id)
    assert stored is not None and stored.endswith(".png") and stored != png_key


def test_rescan_releases_an_imported_pending_submission_file(db, monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "storage_work_root", str(tmp_path / "work"))
    key = "tenant_imports/tenant-1/files/abgabe.pdf"
    get_object_store().put_bytes(db, ABGABEBOX, key, b"%PDF-1.7\n")
    stored = SimpleNamespace(id=1, storage_path=key, original_name="abgabe.pdf")
    updates: list[dict] = []
    logs: list[str] = []
    service = SubmissionService()
    monkeypatch.setattr(service.repository, "list_pending_files_for_assignment", lambda db, assignment_id: [(stored, "event-x")])
    monkeypatch.setattr(service.repository, "update_stored_file_scan", lambda db, row, **kw: updates.append(kw))
    monkeypatch.setattr(service.repository, "lock_pending_file", lambda db, stored_file_id, **kw: stored)
    monkeypatch.setattr(service.repository, "create_upload_log", lambda db, **kw: logs.append(kw["status"]))
    monkeypatch.setattr(service.repository, "get_assignment", lambda db, assignment_id: None)
    monkeypatch.setattr(scanner, "scan_file", lambda path, **kw: "clean")
    result = service.rescan_pending(db, 1)
    assert result["clean"] == 1
    assert updates == [{"scan_status": "clean", "storage_path": key}]
    assert logs == ["rescan_clean"]
    assert Path(key).parts[0] == "tenant_imports"
