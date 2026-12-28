"""Upload-Auftrag (Galerie): das Ergebnis nennt nur Dateien, die die Person sehen darf (Klassifizierung, K5)."""
from __future__ import annotations

from app.api.routes import files as files_routes
from app.models.entities import GalleryUploadJob
from tests.factories import make_current_user, make_tenant
from tests.test_share_link_routes import _isolated_storage_root, _make_file  # noqa: F401 - Fixture

CONFIDENTIAL = 2


def test_job_detail_hides_files_above_the_clearance(db):
    tenant = make_tenant(db)
    secret = _make_file(db, tenant.id, "geheim.png")
    secret.classification = CONFIDENTIAL
    plain = _make_file(db, tenant.id, "normal.png")
    job = GalleryUploadJob(
        tenant_id=tenant.id, staged_paths=[], original_filenames=[], status="done",
        imported_file_ids=[str(secret.public_id), str(plain.public_id)],
    )
    db.add(job)
    db.flush()

    writer = make_current_user(tenant.id, role="writer")  # höchstens «intern»
    detail = files_routes.get_gallery_upload_job(job.id, db, writer)

    names = {item.name if hasattr(item, "name") else item.original_name for item in detail.imported_items}
    assert "geheim.png" not in names
    assert "normal.png" in names
