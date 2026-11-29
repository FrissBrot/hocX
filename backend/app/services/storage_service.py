from __future__ import annotations

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.models import (
    DocumentAsset,
    GalleryImage,
    DocumentExport,
    ProtocolImage,
    StoredFile,
    SubmissionUploadFile,
    Tenant,
    WordImportDocument,
)
from app.models.document_entities import DocumentFile
from app.services.media_kind import photo_sql, video_companion_ids_sql, video_sql
from app.schemas.storage import StorageCategoryUsage, StorageUsageRead

CATEGORY_LABELS: dict[str, str] = {
    "photos": "Fotos",
    "videos": "Videos",
    "video_copies": "Abspielkopien und Vorschauen",
    "files": "Dateien",
    "protocols": "Protokolle",
    "trash": "Papierkorb",
    "other": "Sonstiges",
}

# "other" always last.
_KNOWN_CATEGORY_KEYS = ("photos", "videos", "video_copies", "files", "protocols", "trash")


class StorageService:
    """Computes per-tenant disk usage from `stored_file.file_size_bytes`, grouped the way
    users think about their data rather than by technical origin table - mirroring the
    "Fotos" / "Dateien" split of the files overview (StoredFileRepository.list_tenant_files:
    only_images vs. exclude_images, i.e. `mime_type LIKE 'image/%'`):

    - photos:    uploaded images (protocol images, gallery uploads, image submissions)
    - files:     every other upload (word-import sources, abgabebox documents, ...) and the
                 PDF views generated from them (document_file.is_generated)
    - protocols: generated PDF exports (document_export). The "Dateien"
                 overview deliberately excludes these (a generated PDF isn't something a
                 user "hochgeladen" hat), but they occupy real disk space and belong in a
                 storage report.
    - trash:     Dateien im Papierkorb (stored_file.deleted_at, Migration 0199). Sie belegen bis
                 zum endgültigen Löschen weiter Speicher und zählen zum Kontingent - eigene
                 Kategorie, damit die Summe stimmt und sichtbar ist, was «Papierkorb leeren»
                 freigibt.
    - other:     everything else - tenant-import/-clone artifacts, orphaned rows, non-
                 image-typed leftovers, and the Document Studio assets (document_asset,
                 not a stored_file row, but counted here and in the quota). (The tenant logo
                 is a raw path on Tenant, not a stored_file row at all.) Each stored_file lands in exactly one bucket, so
                 the categories always reconcile with SUM(file_size_bytes), the number that
                 actually matters for a quota check.
    """

    def _category_sums(self, db: Session, tenant_id: int | None) -> dict[int, dict[str, int]]:
        """tenant_id=None sums across every tenant at once (admin list), otherwise scoped to one."""
        is_export = StoredFile.id.in_(select(DocumentExport.stored_file_id).where(DocumentExport.stored_file_id.is_not(None)))
        is_upload = or_(
            StoredFile.id.in_(select(ProtocolImage.stored_file_id)),
            StoredFile.id.in_(select(GalleryImage.stored_file_id)),
            StoredFile.id.in_(select(WordImportDocument.stored_file_id)),
            StoredFile.id.in_(select(SubmissionUploadFile.stored_file_id)),
        )
        # Von der Dokumentverarbeitung erzeugte PDF-Ansichten und Vorschaubilder gehören zu den
        # Dateien, aus denen sie entstanden sind - auch das PNG der Vorschau ist kein Foto.
        is_generated_document_file = StoredFile.id.in_(
            select(DocumentFile.stored_file_id).where(DocumentFile.is_generated.is_(True))
        )
        is_image = photo_sql(StoredFile.mime_type)
        # Videos (0337): Originale der Galerie und - getrennt ausgewiesen - ihre Abspielkopien und
        # Vorschauen (eigene stored_file ohne Herkunft, zählen zum Kontingent wie Live-Clips)
        is_video_companion = StoredFile.id.in_(video_companion_ids_sql())
        category = case(
            (StoredFile.deleted_at.is_not(None), "trash"),
            (is_export, "protocols"),
            (is_generated_document_file, "files"),
            (is_video_companion, "video_copies"),
            (is_upload & is_image, "photos"),
            (is_upload & video_sql(StoredFile.mime_type), "videos"),
            (is_upload, "files"),
            else_="other",
        ).label("category")

        query = select(
            StoredFile.tenant_id, category, func.coalesce(func.sum(StoredFile.file_size_bytes), 0)
        ).group_by(StoredFile.tenant_id, category).execution_options(include_trashed=True)
        if tenant_id is not None:
            query = query.where(StoredFile.tenant_id == tenant_id)

        totals: dict[int, dict[str, int]] = {}
        for row_tenant_id, key, total in db.execute(query).all():
            bucket = totals.setdefault(row_tenant_id, {})
            bucket[key] = int(total or 0)
            bucket["total"] = bucket.get("total", 0) + int(total or 0)
        # Document-Studio-Assets liegen nicht in stored_file, belegen aber Speicher und zählen
        # zum Kontingent (StoredFileRepository.total_bytes_for_tenant) - unter «Sonstiges».
        for row_tenant_id, total in self._asset_sums(db, tenant_id).items():
            bucket = totals.setdefault(row_tenant_id, {})
            bucket["other"] = bucket.get("other", 0) + total
            bucket["total"] = bucket.get("total", 0) + total
        return totals

    @staticmethod
    def _asset_sums(db: Session, tenant_id: int | None) -> dict[int, int]:
        query = select(DocumentAsset.tenant_id, func.coalesce(func.sum(DocumentAsset.file_size_bytes), 0)).group_by(
            DocumentAsset.tenant_id
        )
        if tenant_id is not None:
            query = query.where(DocumentAsset.tenant_id == tenant_id)
        return {row_tenant_id: int(total or 0) for row_tenant_id, total in db.execute(query).all()}

    def total_bytes_by_tenant(self, db: Session) -> dict[int, int]:
        """Cheap one-query total per tenant - used for the admin tenant list, which only
        needs the headline number, not the full per-category breakdown."""
        rows = db.execute(
            select(StoredFile.tenant_id, func.coalesce(func.sum(StoredFile.file_size_bytes), 0))
            .group_by(StoredFile.tenant_id)
            .execution_options(include_trashed=True)  # Papierkorb zählt zum Kontingent
        ).all()
        totals = {tenant_id: int(total or 0) for tenant_id, total in rows}
        for tenant_id, total in self._asset_sums(db, None).items():
            totals[tenant_id] = totals.get(tenant_id, 0) + total
        return totals

    def breakdown_for_tenant(self, db: Session, tenant_id: int) -> StorageUsageRead:
        sums = self._category_sums(db, tenant_id).get(tenant_id, {})
        total = sums.get("total", 0)
        known = sum(sums.get(key, 0) for key in _KNOWN_CATEGORY_KEYS)
        categories = [
            StorageCategoryUsage(key=key, label=CATEGORY_LABELS[key], bytes=sums.get(key, 0))
            for key in _KNOWN_CATEGORY_KEYS
        ]
        categories.append(StorageCategoryUsage(key="other", label=CATEGORY_LABELS["other"], bytes=max(total - known, 0)))
        tenant = db.get(Tenant, tenant_id)
        quota_bytes = tenant.storage_quota_bytes if tenant is not None else None
        return StorageUsageRead(total_bytes=total, quota_bytes=quota_bytes, categories=categories)
