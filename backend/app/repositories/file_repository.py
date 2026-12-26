import json
import uuid
from datetime import date
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, Date, String, and_, case, cast, func, literal, null, or_, select, union_all
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.engine import Row
from sqlalchemy.orm import Session, aliased

if TYPE_CHECKING:
    from app.services.access_service import ProtocolReadScope

from app.services.media_kind import media_kind_sql, not_gallery_media_sql, photo_sql, video_sql
from app.models import (
    DocumentAsset,
    CycleConfig,
    Event,
    GalleryImage,
    Protocol,
    ProtocolElement,
    ProtocolElementBlock,
    ProtocolImage,
    StoredFile,
    SubmissionAssignment,
    SubmissionUpload,
    SubmissionUploadFile,
    Tenant,
)
# Not re-exported from app.models (the package __init__) like the others above - imported
# straight from .entities instead, same convention photo_album_service.py already uses.
from app.models.entities import FinanceReceipt, PhotoAlbum, PhotoAlbumItem
from app.models.document_entities import Document, DocumentFile, DocumentVersion
from app.services import live_clip_service, public_id_service
from app.services.capture_date import auto_link_date_sql, date_source_sql, effective_capture_date_sql
from app.services.event_categories import HOLIDAY_CATEGORY_ID
from app.core.sql_like import LIKE_ESCAPE, contains_pattern
from app.services.photo_search import SearchPlan, build_search_plan, search_scores_subquery
from app.repositories.connector_scope import ConnectorPhotoScope
from app.services.content_access import INTERNAL as INTERNAL_LEVEL, effective_level_expr

# Cap for the "list every tag/origin-tag currently in use" suggestion query - this app is
# per-tenant scout/school data (hundreds to low thousands of files), not enterprise scale,
# so a single unpaginated scan bounded by this limit is simpler and plenty fast rather than
# building a set-returning-function/lateral-join query to unnest tags server-side.
MAX_TAG_SOURCE_ROWS = 20000
# «Neueste zuerst» (1.17, TTFB): erste Seiten nur über die neuesten Dateien des Mandanten rechnen
# (StoredFileRepository._newest_cutoff). Mindestens so viele Dateien bilden das Fenster.
NEWEST_WINDOW_MIN = 500
NEWEST_WINDOW_FACTOR = 8


class StoredFileRepository:
    def create(self, db: Session, stored_file: StoredFile) -> StoredFile:
        db.add(stored_file)
        db.flush()
        return stored_file

    def get_for_tenant(self, db: Session, stored_file_id: int, tenant_id: int) -> StoredFile | None:
        stored_file = db.get(StoredFile, stored_file_id)
        return stored_file if stored_file is not None and stored_file.tenant_id == tenant_id else None

    def get(self, db: Session, stored_file_id: int) -> StoredFile | None:
        return db.get(StoredFile, stored_file_id)

    def get_by_public_id(self, db: Session, public_id: uuid.UUID, *, tenant_id: int) -> StoredFile | None:
        return public_id_service.get_by_public_id(db, StoredFile, public_id, tenant_id=tenant_id)

    def delete(self, db: Session, stored_file: StoredFile) -> None:
        db.delete(stored_file)

    def list_pending_internal_files(self, db: Session) -> list[StoredFile]:
        """Pending-scan StoredFile rows from the internal upload paths (protocol image,
        gallery upload/document, finance receipt) - joined through their respective
        origin table's stored_file_id (all indexed) rather than a storage_path prefix
        match. Includes the Live-Photo clip of a gallery upload (its own StoredFile, linked
        only via gallery_image.live_video_stored_file_id): without it a clip left pending by a
        ClamAV outage stayed unplayable forever (Feature-Recovery-Audit FAR-001). Safe to join rather than match by path: each save_* method
        creates the StoredFile row and its origin row in the same transaction and commits
        them together (see FileService.save_gallery_uploads), so there's no window where a
        committed, pending StoredFile row of these kinds exists without its origin row yet.

        Deliberately excludes submission_upload (abgabebox) - those still-pending files sit
        in abgabebox-backend's quarantine directory and need SubmissionService's own
        move-from-quarantine handling, not this generic status flip; see
        SubmissionService.rescan_all_pending / main.py's abgabebox_rescan_loop."""
        return list(
            db.execute(
                select(StoredFile).where(
                    StoredFile.scan_status == "pending",
                    or_(
                        StoredFile.id.in_(select(ProtocolImage.stored_file_id)),
                        StoredFile.id.in_(select(GalleryImage.stored_file_id)),
                        StoredFile.id.in_(
                            select(GalleryImage.live_video_stored_file_id).where(GalleryImage.live_video_stored_file_id.is_not(None))
                        ),
                        # Belege an Buchungen (1.16): ohne Nachprüfung blieben sie bei einem
                        # ClamAV-Ausfall für immer gesperrt
                        StoredFile.id.in_(select(FinanceReceipt.stored_file_id)),
                    ),
                )
            ).scalars()
        )

    def update_scan_status(self, db: Session, stored_file: StoredFile, *, scan_status: str) -> None:
        stored_file.scan_status = scan_status
        db.add(stored_file)

    def total_bytes_for_tenant(self, db: Session, tenant_id: int) -> int:
        """SUM(file_size_bytes) across every stored_file this tenant owns, regardless of
        origin - the same number storage_service.py's per-category breakdown reconciles
        to, used here as the single cheap check upload_pipeline.ingest_file needs before
        accepting a new file against Tenant.storage_quota_bytes.

        Plus die Assets des Document Studio (Logos, Bilder, Schriften): sie liegen nicht in
        stored_file, belegen aber denselben Speicher (Nachtlauf 2026-11-19).

        Papierkorb-Dateien zählen mit, bis sie endgültig gelöscht sind (Migration 0199): sie
        belegen den Speicher weiterhin, und Löschen soll das Kontingent nicht umgehen."""
        files = db.scalar(
            select(func.coalesce(func.sum(StoredFile.file_size_bytes), 0))
            .where(StoredFile.tenant_id == tenant_id)
            .execution_options(include_trashed=True)
        )
        assets = db.scalar(
            select(func.coalesce(func.sum(DocumentAsset.file_size_bytes), 0)).where(DocumentAsset.tenant_id == tenant_id)
        )
        return int(files or 0) + int(assets or 0)

    def list_tenant_image_hashes(self, db: Session, tenant_id: int, *, exclude_stored_file_id: int | None = None) -> list[tuple[int, str]]:
        """(id, perceptual_hash) for every image already hashed in this tenant - used for the
        mandanten-wide "sieht aus wie ein bereits hochgeladenes Bild" warning. Tenant-scoped
        rather than global, and deliberately not scan_status-filtered (an infected file's hash
        should still count against re-uploading the same picture)."""
        query = select(StoredFile.id, StoredFile.perceptual_hash).where(
            StoredFile.tenant_id == tenant_id,
            StoredFile.perceptual_hash.is_not(None),
        )
        if exclude_stored_file_id is not None:
            query = query.where(StoredFile.id != exclude_stored_file_id)
        return list(db.execute(query).all())

    def list_checksum_and_storage_path(self, db: Session, ids: list[int]) -> dict[int, tuple[str | None, str]]:
        """(checksum_sha256, storage_path) by id - neither column is part of the overview
        rows list_tenant_files returns (see _shared_file_overview_columns), but
        FileService.group_similar_gallery_images' pixel-level duplicate verification needs
        both: the checksum for a cheap exact-copy shortcut, storage_path to read the file."""
        if not ids:
            return {}
        rows = db.execute(
            select(StoredFile.id, StoredFile.checksum_sha256, StoredFile.storage_path).where(StoredFile.id.in_(ids))
        ).all()
        return {row.id: (row.checksum_sha256, row.storage_path) for row in rows}

    @staticmethod
    def _shared_file_overview_columns() -> list:
        """The 20-column prefix every branch of _files_overview_branches shares - factored
        out (audit fix, 2026-09-17) so column position is enforced structurally instead of
        by four independently hand-maintained copies. That matters because union_all below
        matches columns *positionally*, not by label: before this, adding a column to
        StoredFile meant editing four 18-line blocks by hand, and getting three of four
        right raised nothing - Postgres just silently misaligned the odd one out (e.g. a
        future `width` landing in another branch's `height` slot). Returns a fresh list of
        label expressions on every call rather than one shared list, so each of the four
        callers gets its own independent SQLAlchemy construct."""
        return [
            StoredFile.id.label("id"),
            StoredFile.public_id.label("public_id"),
            StoredFile.tenant_id.label("tenant_id"),
            Tenant.public_id.label("tenant_public_id"),
            Tenant.name.label("tenant_name"),
            StoredFile.original_name.label("original_name"),
            StoredFile.mime_type.label("mime_type"),
            StoredFile.file_size_bytes.label("file_size_bytes"),
            StoredFile.created_at.label("created_at"),
            StoredFile.scan_status.label("scan_status"),
            StoredFile.tags.label("tags"),
            StoredFile.sharpness_score.label("sharpness_score"),
            StoredFile.exposure_score.label("exposure_score"),
            StoredFile.perceptual_hash.label("perceptual_hash"),
            StoredFile.face_quality_score.label("face_quality_score"),
            StoredFile.face_analyzed_at.label("face_analyzed_at"),
            StoredFile.width.label("width"),
            StoredFile.height.label("height"),
            StoredFile.exif_taken_at.label("exif_taken_at"),
            StoredFile.estimated_taken_on.label("estimated_taken_on"),
            StoredFile.capture_corrected_at.label("capture_corrected_at"),
        ]

    def _files_overview_branches(self, tenant_id: int | None, *, include_exports: bool = True):
        """The differently-joined SELECTs behind list_tenant_files/list_tag_sources
        (tenant_id given) and the admin cross-tenant upload-pipeline-status view (tenant_id
        None), each labelling an `origin_tag` expression - a human-readable "where did this
        come from" string (protocol+block, submission assignment) that
        behaves as an extra, non-editable tag: filterable the same way as `tags` but always
        computed fresh from the live relation instead of stored, so it never goes stale if
        e.g. a protocol number or assignment title is renamed later.

        Each branch also labels `group_date` (the photo's logical date - protocol
        date, the Termin's event_date for a gallery upload, else the upload
        timestamp's date - used to group the Fotos page into date sections) and
        `context_label` (a short human label for that date group's header: protocol title +
        block title, submission assignment title, or event
        title/None). Column position must stay identical across all SELECTs - union_all
        matches columns positionally, not by label."""
        tenant_filter = (StoredFile.tenant_id == tenant_id,) if tenant_id is not None else ()
        protocol_branch = (
            select(
                *self._shared_file_overview_columns(),
                literal("protocol_image").label("source"),
                Protocol.id.label("ref_id"),
                Protocol.public_id.label("ref_public_id"),
                Protocol.protocol_number.label("ref_label"),
                Protocol.protocol_date.label("ref_date"),
                cast(null(), Date).label("ref_end_date"),
                cast(null(), BigInteger).label("upload_id"),
                cast(null(), PG_UUID(as_uuid=True)).label("upload_public_id"),
                func.concat(
                    "Protokoll ",
                    Protocol.protocol_number,
                    " – ",
                    func.coalesce(
                        ProtocolElementBlock.block_title_snapshot,
                        ProtocolElementBlock.display_title_snapshot,
                        ProtocolElementBlock.title_snapshot,
                    ),
                ).label("origin_tag"),
                func.coalesce(Protocol.protocol_date, effective_capture_date_sql(StoredFile)).label("group_date"),
                func.concat(
                    func.coalesce(Protocol.title, func.concat("Protokoll ", Protocol.protocol_number)),
                    " · ",
                    func.coalesce(
                        ProtocolElementBlock.block_title_snapshot,
                        ProtocolElementBlock.display_title_snapshot,
                        ProtocolElementBlock.title_snapshot,
                    ),
                ).label("context_label"),
                cast(null(), String).label("ref_kind"),
                cast(null(), PG_UUID(as_uuid=True)).label("live_video_public_id"),
                case(
                    (Protocol.protocol_date.is_not(None), literal("context")),
                    else_=date_source_sql(StoredFile),
                ).label("date_source"),
            )
            .select_from(StoredFile)
            .join(Tenant, Tenant.id == StoredFile.tenant_id)
            .join(ProtocolImage, ProtocolImage.stored_file_id == StoredFile.id)
            .join(ProtocolElementBlock, ProtocolElementBlock.id == ProtocolImage.protocol_element_block_id)
            .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
            .join(Protocol, Protocol.id == ProtocolElement.protocol_id)
            .where(*tenant_filter)
        )

        # Termin des Tages für Abgabe-Fotos (1.19, Nutzer-Wunsch 24.12.): der Termin der Einreichung,
        # sonst - Abgabe ohne Termin (Liste, Einzelabgabe) - die Datums-Zuordnung wie bei direkt
        # hochgeladenen Fotos (photo_event_link_service.find_matching_event: echtes oder korrigiertes
        # Aufnahmedatum, nicht abgesagt, keine Ferien/Feiertage, jüngster Beginn zuerst). K6: ein
        # vertraulicher Termin erscheint nie als Bezeichnung, auch nicht ersatzweise ein anderer.
        own_event = aliased(Event)
        matched_event = aliased(Event)
        on_date = auto_link_date_sql(StoredFile)
        matched_event_id = (
            select(Event.id.label("event_id"))
            .where(
                SubmissionUpload.event_id.is_(None),
                Event.tenant_id == StoredFile.tenant_id,
                Event.is_cancelled.is_(False),
                Event.event_category_id != HOLIDAY_CATEGORY_ID,
                effective_level_expr(Event) <= INTERNAL_LEVEL,
                Event.event_date <= on_date,
                func.coalesce(Event.event_end_date, Event.event_date) >= on_date,
            )
            .order_by(Event.event_date.desc(), Event.id.asc())
            .limit(1)
            .lateral("submission_matched_event")
        )
        day_event_title = func.coalesce(own_event.title, matched_event.title)
        submission_branch = (
            select(
                *self._shared_file_overview_columns(),
                literal("submission_upload").label("source"),
                SubmissionAssignment.id.label("ref_id"),
                SubmissionAssignment.public_id.label("ref_public_id"),
                SubmissionAssignment.title.label("ref_label"),
                func.coalesce(own_event.event_date, matched_event.event_date).label("ref_date"),
                func.coalesce(own_event.event_end_date, matched_event.event_end_date).label("ref_end_date"),
                SubmissionUpload.id.label("upload_id"),
                SubmissionUpload.public_id.label("upload_public_id"),
                func.concat("Abgabe: ", SubmissionAssignment.title).label("origin_tag"),
                effective_capture_date_sql(StoredFile).label("group_date"),
                case(
                    (day_event_title.is_not(None), func.concat(day_event_title, " · ", SubmissionAssignment.title)),
                    else_=SubmissionAssignment.title,
                ).label("context_label"),
                cast(null(), String).label("ref_kind"),
                cast(null(), PG_UUID(as_uuid=True)).label("live_video_public_id"),
                date_source_sql(StoredFile).label("date_source"),
            )
            .select_from(StoredFile)
            .join(Tenant, Tenant.id == StoredFile.tenant_id)
            .join(SubmissionUploadFile, SubmissionUploadFile.stored_file_id == StoredFile.id)
            .join(SubmissionUpload, SubmissionUpload.id == SubmissionUploadFile.upload_id)
            .join(SubmissionAssignment, SubmissionAssignment.id == SubmissionUpload.assignment_id)
            .outerjoin(own_event, and_(own_event.id == SubmissionUpload.event_id, effective_level_expr(own_event) <= INTERNAL_LEVEL))
            .outerjoin(matched_event_id, literal(True))
            .outerjoin(matched_event, matched_event.id == matched_event_id.c.event_id)
            .where(*tenant_filter, SubmissionUploadFile.delete_comment.is_(None))
        )

        # Documents uploaded on the "Dateien" page (POST /files/document-uploads) carry their
        # Bezug in the link columns below; photo uploads leave them NULL (they link through
        # albums instead) and so keep the empty ref_label they always had.
        live_video = aliased(StoredFile)
        gallery_branch = (
            select(
                *self._shared_file_overview_columns(),
                literal("gallery_upload").label("source"),
                GalleryImage.id.label("ref_id"),
                cast(null(), PG_UUID(as_uuid=True)).label("ref_public_id"),
                case(
                    # An Abgabe-Element upload also stores the element's Termin in event_id
                    # (see _resolve_upload_target) - the Abgabe is the Bezug the user picked.
                    (
                        SubmissionAssignment.id.is_not(None),
                        case(
                            (
                                GalleryImage.submission_element_label.is_not(None),
                                func.concat(SubmissionAssignment.title, " · ", GalleryImage.submission_element_label),
                            ),
                            else_=SubmissionAssignment.title,
                        ),
                    ),
                    (Event.id.is_not(None), Event.title),
                    (CycleConfig.id.is_not(None), CycleConfig.name),
                    else_=literal(""),
                ).label("ref_label"),
                Event.event_date.label("ref_date"),
                Event.event_end_date.label("ref_end_date"),
                cast(null(), BigInteger).label("upload_id"),
                cast(null(), PG_UUID(as_uuid=True)).label("upload_public_id"),
                literal("Direkt hochgeladen").label("origin_tag"),
                # The photo's own capture date (EXIF, falling back to the upload date for
                # photos without EXIF or uploaded before exif_taken_at existed) - not the
                # linked Termin's event_date, so a multi-day Termin's photos still land in
                # one date-section per day (see photo-date-groups.tsx/grouping.ts for the
                # "Termin, Tag 1/Tag 2/..." header built from this plus ref_date/ref_end_date).
                # Zentrale Prioritaet (capture_date.py): echtes Aufnahmedatum, sonst geschaetztes,
                # sonst Uploaddatum.
                effective_capture_date_sql(StoredFile).label("group_date"),
                Event.title.label("context_label"),
                case(
                    (SubmissionAssignment.id.is_not(None), literal("submission_assignment")),
                    (Event.id.is_not(None), literal("event")),
                    (CycleConfig.id.is_not(None), literal("cycle")),
                    else_=cast(null(), String),
                ).label("ref_kind"),
                live_video.public_id.label("live_video_public_id"),
                date_source_sql(StoredFile).label("date_source"),
            )
            .select_from(StoredFile)
            .join(Tenant, Tenant.id == StoredFile.tenant_id)
            .join(GalleryImage, GalleryImage.stored_file_id == StoredFile.id)
            # Roher Clip (1.10, media-worker wandelt ihn noch um): bis dahin ein normales Foto
            .outerjoin(
                live_video,
                and_(
                    live_video.id == GalleryImage.live_video_stored_file_id,
                    live_video.id.not_in(live_clip_service.unprocessed_clip_ids_sql()),
                ),
            )
            # Outer joins: most gallery uploads have no Termin/Zyklus/Abgabe at all, and those
            # must still be listed (group_date/context_label just fall back to created_at/None).
            # Klassifizierung (K6): Titel/Datum eines vertraulichen Termins erscheinen nie als
            # Gruppen-/Suchbezeichnung der Fotos (die Liste kennt die Clearance nicht; auch der
            # Connector liest sie) - solche Fotos gruppieren nach ihrem eigenen Datum
            .outerjoin(Event, and_(Event.id == GalleryImage.event_id, effective_level_expr(Event) <= INTERNAL_LEVEL))
            .outerjoin(CycleConfig, CycleConfig.id == GalleryImage.cycle_config_id)
            .outerjoin(SubmissionAssignment, SubmissionAssignment.id == GalleryImage.submission_assignment_id)
            .where(*tenant_filter)
        )

        branches = {
            "protocol_image": protocol_branch,
            "submission_upload": submission_branch,
            "gallery_upload": gallery_branch,
        }
        if include_exports:
            branches["protocol_export"] = self._protocol_export_branch(tenant_id)
        return branches

    def _protocol_export_branch(self, tenant_id: int | None):
        """Protokollexporte als logische Dokumente (Migration 0115): genau ein Eintrag je
        (Protokoll, Exportart), nämlich die Datei der aktuellen Version. Ältere Versionen und die
        übrigen Exportdateien erscheinen nicht - sie stehen in der Versionshistorie des Dokuments.
        ref_kind trägt die Exportart (protocol/todos/todos_open/events)."""
        tenant_filter = (StoredFile.tenant_id == tenant_id,) if tenant_id is not None else ()
        return (
            select(
                *self._shared_file_overview_columns(),
                literal("protocol_export").label("source"),
                Protocol.id.label("ref_id"),
                Protocol.public_id.label("ref_public_id"),
                Protocol.protocol_number.label("ref_label"),
                Protocol.protocol_date.label("ref_date"),
                cast(null(), Date).label("ref_end_date"),
                cast(null(), BigInteger).label("upload_id"),
                cast(null(), PG_UUID(as_uuid=True)).label("upload_public_id"),
                func.concat("Protokoll ", Protocol.protocol_number, " – Export").label("origin_tag"),
                func.coalesce(Protocol.protocol_date, cast(StoredFile.created_at, Date)).label("group_date"),
                func.coalesce(Protocol.title, func.concat("Protokoll ", Protocol.protocol_number)).label("context_label"),
                cast(Document.export_kind, String).label("ref_kind"),
                cast(null(), PG_UUID(as_uuid=True)).label("live_video_public_id"),
                # Exporte gruppieren nach dem Protokolldatum wie die übrigen Protokollbezüge
                # (Bild-Metadaten, feature/image-metadata-dedupe).
                case(
                    (Protocol.protocol_date.is_not(None), literal("context")),
                    else_=literal("upload"),
                ).label("date_source"),
            )
            .select_from(StoredFile)
            .join(Tenant, Tenant.id == StoredFile.tenant_id)
            .join(DocumentFile, and_(DocumentFile.stored_file_id == StoredFile.id, DocumentFile.role == "original"))
            .join(DocumentVersion, DocumentVersion.id == DocumentFile.document_version_id)
            .join(
                Document,
                and_(
                    Document.id == DocumentVersion.document_id,
                    Document.current_version_id == DocumentVersion.id,
                    Document.source_kind == "protocol_export",
                    Document.tenant_id == StoredFile.tenant_id,
                ),
            )
            .join(Protocol, Protocol.id == Document.protocol_id)
            .where(*tenant_filter)
        )

    def _overview_query(
        self,
        tenant_id: int | None,
        *,
        search_plan: "SearchPlan | None" = None,
        source: str | None = None,
        only_images: bool = False,
        exclude_images: bool = False,
        search: str | None = None,
        tags: list[str] | None = None,
        file_ids: list[uuid.UUID] | None = None,
        album_id: uuid.UUID | None = None,
        exclude_album_id: uuid.UUID | None = None,
        album_share_pending: bool | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        viewer_tenant_id: int | None = None,
        readable_assignment_ids: set[int] | None = None,
        upload_job_id: uuid.UUID | None = None,
        protocol_scope: "ProtocolReadScope | None" = None,
        near=None,
        time_marker_id: uuid.UUID | None = None,
        media_kind: str | None = None,
        connector_scope: "ConnectorPhotoScope | None" = None,
        within=None,
    ):
        """Gefilterte Files-Overview (ohne Sortierung/Paging) - gemeinsam für die Liste und die
        Tageszählung der Zeitleiste, damit beide genau dieselben Fotos sehen.

        viewer_tenant_id (geteilte Alben): Fotos anderer Mandanten findet die Suche nur über den
        Dateinamen und der Tag-Filter gar nicht - Tags, Termin-/Abgabe-Titel und Herkunft des
        Besitzers sieht der Partner nicht (FileService.list_tenant_files), also darf er sie auch
        nicht über Suchtreffer abfragen."""
        branches = self._files_overview_branches(tenant_id)
        selected = [branch for key, branch in branches.items() if source is None or source == key]
        union_query = union_all(*selected).subquery("files_overview")

        query = select(union_query).select_from(union_query).where(union_query.c.scan_status != "infected")
        if album_id is not None:
            query = query.join(
                PhotoAlbumItem,
                and_(PhotoAlbumItem.file_id == union_query.c.public_id, PhotoAlbumItem.album_id == album_id),
            )
            if album_share_pending is not None:
                query = query.where(PhotoAlbumItem.share_pending.is_(album_share_pending))
        if exclude_album_id is not None:
            query = query.where(
                ~select(PhotoAlbumItem.file_id)
                .where(PhotoAlbumItem.file_id == union_query.c.public_id, PhotoAlbumItem.album_id == exclude_album_id)
                .exists()
            )
        if file_ids is not None:
            query = query.where(union_query.c.public_id.in_(file_ids))
        if within is not None:
            # Vorauswahl (stored_file.id, z. B. Volltext-Treffer) als Liste - gebunden als ein Array, die
            # Anzahl kennt der Planer genau - oder als Unterabfrage; die Rechte gelten nur für diese Dateien
            if isinstance(within, (list, tuple, set)):
                from sqlalchemy import any_
                from sqlalchemy.dialects.postgresql import ARRAY

                query = query.where(union_query.c.id == any_(literal(list(within), ARRAY(BigInteger))))
            else:
                query = query.where(union_query.c.id.in_(within))
        if viewer_tenant_id is not None:
            # Klassifizierung (K5): Fotos einer Partner-Organisation (geteiltes Album) höchstens
            # «intern» (Kanal share) - wie die Einzelprüfung file_classification.file_allows
            from app.services.file_classification import foreign_file_clause

            query = query.where(or_(union_query.c.tenant_id == viewer_tenant_id, foreign_file_clause(union_query.c.id)))
        if near is not None:
            # Foto-Standorte (0260): nur Fotos im Umkreis (services/photo_places.near_subquery)
            query = query.join(near, near.c.stored_file_id == union_query.c.id)
        if time_marker_id is not None:
            # Aktivitäten (Zeitmarker, 0300/0355): Fotos, deren Zuordnung diese Aktivität ist (gleich
            # wie der Fotozähler), nur im Mandanten des Markers (fremde Marker-IDs: leere Liste)
            from app.models.connection_entities import PhotoTimeMarkerLink

            linked = select(PhotoTimeMarkerLink.stored_file_id).where(
                PhotoTimeMarkerLink.marker_id == time_marker_id,
                *((PhotoTimeMarkerLink.tenant_id == tenant_id,) if tenant_id is not None else ()),
            )
            query = query.where(union_query.c.id.in_(linked))
        if upload_job_id is not None:
            # Upload-Verlauf (0250): Dateien eines Vorgangs (Index idx_stored_file_upload_job)
            query = query.where(union_query.c.id.in_(select(StoredFile.id).where(StoredFile.upload_job_id == upload_job_id)))
        if only_images:
            # «Fotos»-Seite = Galerie-Medien (Fotos und Videos, media_kind.py); media_kind schränkt
            # auf eine Art ein. Begleitdateien (Clips, Abspielkopien) haben keine Herkunftszeile.
            query = query.where(media_kind_sql(union_query.c.mime_type, media_kind))
        if exclude_images:
            query = query.where(not_gallery_media_sql(union_query.c.mime_type))
        scores = None
        search_tenant_id = tenant_id if tenant_id is not None else viewer_tenant_id
        if search and search_plan is not None and search_tenant_id is not None:
            # Tolerante, gerankte Suche (services/photo_search.py): Bewertung aus dem Suchdokument
            # des eigenen Mandanten; Papierkorb, Reichweite und Albumfilter bleiben hier.
            scores = search_scores_subquery(search_plan, search_tenant_id)
            if tenant_id is None:
                # Geteiltes Album: Fotos des Partners nur über den Dateinamen (dessen Tags, Titel und
                # Herkunft sieht der Betrachter nicht, also darf er sie auch nicht abfragen).
                query = query.outerjoin(scores, scores.c.stored_file_id == union_query.c.id).where(
                    or_(
                        and_(union_query.c.tenant_id == search_tenant_id, scores.c.stored_file_id.is_not(None)),
                        and_(
                            union_query.c.tenant_id != search_tenant_id,
                            union_query.c.original_name.ilike(contains_pattern(search.strip()), escape=LIKE_ESCAPE),
                        ),
                    )
                )
            else:
                query = query.join(scores, scores.c.stored_file_id == union_query.c.id)
        elif search:
            # Ohne Mandantenbezug (nur interne Aufrufe): bisherige Teilstring-Suche über Name, Bezug,
            # Herkunft und Tags.
            pattern = contains_pattern(search)
            context_match = or_(
                cast(union_query.c.ref_label, String).ilike(pattern, escape=LIKE_ESCAPE),
                cast(union_query.c.context_label, String).ilike(pattern, escape=LIKE_ESCAPE),
                cast(union_query.c.origin_tag, String).ilike(pattern, escape=LIKE_ESCAPE),
                cast(union_query.c.tags, String).ilike(pattern, escape=LIKE_ESCAPE),
            )
            if viewer_tenant_id is not None:
                context_match = and_(union_query.c.tenant_id == viewer_tenant_id, context_match)
            query = query.where(or_(union_query.c.original_name.ilike(pattern, escape=LIKE_ESCAPE), context_match))
        if tags:
            # AND across selected tags (each further tag narrows the result), OR within a
            # single tag between a user-assigned tag (jsonb containment) and the computed
            # origin_tag (plain equality) - so filtering by e.g. "Abgabe: Sommerlager" works
            # exactly like filtering by a manually-added tag.
            # cast(literal(..., type_=String), JSONB) rather than cast(json_string, JSONB):
            # the latter lets SQLAlchemy infer the bind parameter's own type as JSONB, whose
            # bind processor then re-serializes the already-JSON-encoded string, doubly
            # encoding it into a jsonb *string* value instead of an array - @> against that
            # silently matches nothing. Binding as String first and letting Postgres's own
            # CAST parse it avoids the double-encoding.
            query = query.where(
                and_(
                    *[
                        or_(
                            union_query.c.tags.op("@>")(cast(literal(json.dumps([tag]), type_=String), JSONB)),
                            union_query.c.origin_tag == tag,
                        )
                        for tag in tags
                    ]
                )
            )
            if viewer_tenant_id is not None:
                query = query.where(union_query.c.tenant_id == viewer_tenant_id)

        if date_from is not None:
            query = query.where(union_query.c.group_date >= date_from)
        if date_to is not None:
            query = query.where(union_query.c.group_date <= date_to)
        if connector_scope is not None:
            # Claude-Zugriff (app/claude_access): Filter einer Verbindung - mehrere Quellen, Tags
            # mit ODER, Alben und Einzelfotos mit ODER (zusätzlich zu allen übrigen Filtern).
            query = query.where(union_query.c.source.in_(list(connector_scope.sources)))
            if connector_scope.tags_any:
                query = query.where(or_(*[
                    or_(union_query.c.tags.op("@>")(cast(literal(json.dumps([tag]), type_=String), JSONB)), union_query.c.origin_tag == tag)
                    for tag in connector_scope.tags_any
                ]))
            if connector_scope.album_ids or connector_scope.file_ids:
                # K4: Freigabe über ein Album nur, solange das Album höchstens auf der Stufe liegt
                in_album = select(PhotoAlbumItem.file_id).join(PhotoAlbum, PhotoAlbum.id == PhotoAlbumItem.album_id).where(
                    PhotoAlbumItem.album_id.in_(list(connector_scope.album_ids)),
                    func.greatest(PhotoAlbum.classification, PhotoAlbum.classification_min) <= connector_scope.ceiling,
                )
                query = query.where(or_(
                    union_query.c.public_id.in_(in_album) if connector_scope.album_ids else literal(False),
                    union_query.c.public_id.in_(list(connector_scope.file_ids)) if connector_scope.file_ids else literal(False),
                ))
            elif not connector_scope.unrestricted:
                query = query.where(literal(False))
            if connector_scope.submission_assignment_ids is not None:
                query = query.where(or_(
                    union_query.c.source != "submission_upload",
                    union_query.c.upload_id.in_(select(SubmissionUpload.id).where(
                        SubmissionUpload.assignment_id.in_(list(connector_scope.submission_assignment_ids) or [-1]))),
                ))
            # Harte Grenze (1.15, K4): Connector höchstens «intern», Assistent nur mit bestätigter Frage
            # «vertraulich» (1.19, ``ConnectorPhotoScope.ceiling``) - die Datei selbst und, für
            # Protokollbilder und -exporte, das Protokoll dieser Zeile (Stufe je Kontext, Plan 2.4)
            max_level = connector_scope.ceiling
            from app.services.content_access import stored_file_within

            query = query.where(union_query.c.id.in_(select(StoredFile.id).where(stored_file_within(max_level))))
            query = query.where(or_(
                union_query.c.source.not_in(("protocol_image", "protocol_export")),
                union_query.c.ref_id.in_(select(Protocol.id).where(func.greatest(Protocol.classification, Protocol.classification_min) <= max_level)),
            ))
            # Word-Originale als Protokollanhang (Altbestand des Word-Imports, Migration 1650) gehen nie
            # an Claude - die frühere Quelle «Word-Importe» war nur ausdrücklich wählbar
            from app.services.word_import_legacy import attachment_file_ids

            query = query.where(union_query.c.id.not_in(attachment_file_ids()))
            # Von der einreichenden Person zurückgezogene Abgabe-Dateien gehen nie an Claude
            # (wie die Nachprüfung in claude_access/sources/submissions.py)
            query = query.where(~select(SubmissionUploadFile.id).where(
                SubmissionUploadFile.stored_file_id == union_query.c.id, SubmissionUploadFile.withdrawn_at.is_not(None),
            ).exists())
            # Cloud-Importe: Google immer gesperrt, die übrigen Anbieter ohne Freigabe der Verbindung (1.10.2)
            from app.models.import_entities import ImportItem, ImportJob

            query = query.where(~select(ImportItem.id).join(ImportJob, ImportJob.id == ImportItem.job_id).where(
                ImportItem.stored_file_id == union_query.c.id, ImportJob.source.in_(connector_scope.blocked_import_sources()),
            ).exists())
        if readable_assignment_ids is not None:
            # Reichweite «nur zugewiesene» (Phase 4/5): Abgabe-Dateien nicht lesbarer Aufträge fehlen
            from app.services.context_visibility_service import abgabe_scope_clause

            query = query.where(abgabe_scope_clause(union_query.c.id, readable_assignment_ids))
        if protocol_scope is not None:
            # Protokollbezug wie im Einzelabruf (1.5.2, Verdacht 2): Dateien nur aus lesbaren
            # Protokollen, Zeilen mit Protokollkontext nur für genau dieses lesbare Protokoll.
            from app.services.access_service import protocol_overview_clause, protocol_unreadable_link_clause

            query = query.where(protocol_overview_clause(union_query, protocol_scope))
            if search and search.strip():
                # Das Suchdokument (photo_search_doc) enthält Titel, Blocktitel und Datum ALLER
                # Protokolle einer Datei. Hängt eine sonst lesbare Datei (übernommenes Bild) auch an
                # einem nicht lesbaren Entwurf, verriete ein Treffer dessen Text (Security-Review
                # 1.5.2): solche Dateien findet die Suche nur über den Dateinamen.
                query = query.where(
                    or_(
                        union_query.c.tenant_id != protocol_scope.tenant_id,
                        ~protocol_unreadable_link_clause(union_query.c.id, protocol_scope),
                        union_query.c.original_name.ilike(contains_pattern(search.strip()), escape=LIKE_ESCAPE),
                    )
                )
        return query, union_query, scores

    def _search_plan(self, db: Session, tenant_id: int | None, search: str | None, viewer_tenant_id: int | None, connector_scope=None):
        if connector_scope is not None:
            # Claude-Connector: keine gerankte Suche über das Suchdokument - es enthält Ortsnamen,
            # Kamera und hochladende Person, die der Connector nicht preisgibt (Security-Review 1.8,
            # N1). Stattdessen die schlichte Suche über Name, Bezug, Herkunft und Tags.
            return None
        search_tenant_id = tenant_id if tenant_id is not None else viewer_tenant_id
        if not search or not search.strip() or search_tenant_id is None:
            return None
        return build_search_plan(db, search_tenant_id, search)

    def visible_file_ids(self, tenant_id: int, *, within, **filters):
        """IDs (stored_file.id) aus ``within`` (Liste interner IDs oder Unterabfrage mit stored_file.id), die die Dateiliste dem
        Aufrufer mit denselben Filtern zeigt (Mandant, Papierkorb, Virenscan, Reichweite «nur
        zugewiesene», Protokollregel samt Stufe, Kanal-Grenzen des Connectors/Assistenten) - als
        Unterabfrage, damit Suchen die Rechte im SQL prüfen, bevor sie kürzen (EN-03, 1.19)."""
        query, union_query, _scores = self._overview_query(tenant_id, within=within, **filters)
        return query.with_only_columns(union_query.c.id)

    def visible_image_ids(
        self, tenant_id: int, *, readable_assignment_ids: set[int] | None = None, protocol_scope: "ProtocolReadScope | None" = None,
    ):
        """IDs (stored_file.id) der Fotos, die die Fotoliste dem Aufrufer zeigt - als Unterabfrage für
        Zähler, die nicht mehr verraten dürfen als die Liste selbst (z. B. Fotos je Aktivität)."""
        query, union_query, _scores = self._overview_query(
            tenant_id, only_images=True, media_kind="image", readable_assignment_ids=readable_assignment_ids,
            protocol_scope=protocol_scope,
        )
        return query.with_only_columns(union_query.c.id)

    def count_tenant_files(self, db: Session, tenant_id: int, **filters) -> int:
        """Anzahl der Einträge mit denselben Filtern wie list_tenant_files (ohne Suche)."""
        query, union_query, _scores = self._overview_query(tenant_id, **filters)
        return int(db.scalar(select(func.count()).select_from(query.with_only_columns(union_query.c.id).subquery())) or 0)

    def tenant_files_timeline(
        self,
        db: Session,
        tenant_id: int | None,
        *,
        sort_dir: str = "desc",
        **filters,
    ) -> list[Row]:
        """Anzahl Einträge je group_date (Tag) mit denselben Filtern wie list_tenant_files. Damit
        kennt die Fotogalerie Höhe und Zeitstrahl des ganzen Bestands, bevor ein Bild geladen ist."""
        plan = self._search_plan(db, tenant_id, filters.get("search"), filters.get("viewer_tenant_id"), filters.get("connector_scope"))
        query, _union, _scores = self._overview_query(tenant_id, search_plan=plan, **filters)
        filtered = query.subquery("timeline_source")
        day = filtered.c.group_date
        statement = (
            select(day.label("day"), func.count().label("count"))
            .where(day.is_not(None))
            .group_by(day)
            .order_by(day.asc() if sort_dir == "asc" else day.desc())
        )
        return list(db.execute(statement).all())

    def list_tenant_files(
        self,
        db: Session,
        tenant_id: int | None,
        *,
        skip: int = 0,
        limit: int = 50,
        source: str | None = None,
        only_images: bool = False,
        exclude_images: bool = False,
        search: str | None = None,
        tags: list[str] | None = None,
        sort_by: str = "created_at",
        sort_dir: str = "desc",
        file_ids: list[uuid.UUID] | None = None,
        album_id: uuid.UUID | None = None,
        exclude_album_id: uuid.UUID | None = None,
        album_share_pending: bool | None = None,
        date_from: date | None = None,
        date_to: date | None = None,
        viewer_tenant_id: int | None = None,
        readable_assignment_ids: set[int] | None = None,
        upload_job_id: uuid.UUID | None = None,
        protocol_scope: "ProtocolReadScope | None" = None,
        near=None,
        near_sort: bool = True,
        time_marker_id: uuid.UUID | None = None,
        media_kind: str | None = None,
        connector_scope: "ConnectorPhotoScope | None" = None,
    ) -> list[Row]:
        """Every "Dateien"/"Fotos" the tenant has produced by uploading something - protocol
        images, abgabebox submission uploads,
        and direct gallery uploads - merged into one shape via UNION ALL (one differently-
        joined branch per origin table) so a single paginated/sorted/filtered query can page
        across all of them. only_images/exclude_images back the "Fotos" vs. "Dateien" pages
        (mutually exclusive in practice - the UI never sets both). Deliberately excludes
        the tenant logo. Generated protocol exports appear once per logical document (its
        current version, source "protocol_export", see _protocol_export_branch) - older
        export files and every other version stay out of the list.

        album_id scopes to one album via a JOIN against photo_album_item, rather than the
        caller pre-fetching every one of that album's file ids into Python and passing them
        through file_ids' IN-list (audit fix, 2026-09-17: browsing an album via infinite
        scroll used to resend that album's *entire* member-id list as a bind-parameter list
        on every single page request - a 10k-photo album sent a 10k-UUID list per 60-item
        page). file_ids stays available for every other caller of this method (an
        already-known, typically small/bounded id set - recompute_best_of, cover-photo
        lookups, bulk-action targets), which genuinely needs an explicit id list rather
        than an album join.

        exclude_album_id is the opposite filter for the "Fotos hinzufuegen" picker's
        "Bereits enthaltene ausblenden": done in SQL rather than client-side so paging stays
        dense (a client-side filter would leave pages that are mostly or entirely empty).

        album_share_pending (nur zusammen mit album_id) filtert auf photo_album_item.share_pending:
        False blendet noch nicht freigegebene Fotos aus (Partner-Sicht), True zeigt nur diese.
        date_from/date_to (inklusive) begrenzen auf group_date - die Zeitleiste der Fotos lädt
        damit gezielt die sichtbaren Tage statt seitenweise von oben."""
        plan = self._search_plan(db, tenant_id, search, viewer_tenant_id, connector_scope)
        query, union_query, scores = self._overview_query(
            tenant_id, search_plan=plan, source=source, only_images=only_images, exclude_images=exclude_images, search=search, tags=tags,
            file_ids=file_ids, album_id=album_id, exclude_album_id=exclude_album_id, album_share_pending=album_share_pending,
            date_from=date_from, date_to=date_to, viewer_tenant_id=viewer_tenant_id,
            readable_assignment_ids=readable_assignment_ids, upload_job_id=upload_job_id, protocol_scope=protocol_scope, near=near,
            time_marker_id=time_marker_id, media_kind=media_kind, connector_scope=connector_scope,
        )

        sort_column = {
            "created_at": union_query.c.created_at,
            "original_name": union_query.c.original_name,
            "file_size_bytes": union_query.c.file_size_bytes,
            "sharpness_score": union_query.c.sharpness_score,
            "exposure_score": union_query.c.exposure_score,
            "face_quality_score": union_query.c.face_quality_score,
            "group_date": union_query.c.group_date,
            "relevance": union_query.c.group_date,
        }.get(sort_by, union_query.c.created_at)
        orderings = []
        if sort_by == "relevance" and scores is not None:
            # Beste Treffer zuerst: getroffene Wörter, dann Qualität; bei Gleichstand neueste zuerst.
            # Partnerfotos im geteilten Album (nur Dateiname) wie ein einzelner Treffer.
            orderings += [
                func.coalesce(scores.c.matched, 1).desc(),
                func.coalesce(scores.c.score, 0.5).desc(),
            ]
            sort_column, sort_dir = union_query.c.group_date, "desc"
        if sort_by == "relevance" and near is not None and near_sort:
            # Umkreissuche: näher = weiter oben (bei Suchtext nach der Zahl getroffener Wörter)
            if scores is not None:
                orderings = orderings[:1]
            orderings.append(near.c.distance_m.asc())
            if scores is not None:
                orderings.append(func.coalesce(scores.c.score, 0.5).desc())
            sort_column, sort_dir = union_query.c.group_date, "desc"
        orderings.append(sort_column.asc() if sort_dir == "asc" else sort_column.desc())
        if sort_by in ("group_date", "relevance"):
            # Innerhalb eines Tages nach Aufnahmezeit, korrigierte vor EXIF (capture_date.py; ein
            # geschaetztes Datum hat keine Uhrzeit, dort entscheidet die Uploadzeit) - gleiche
            # Richtung wie der Tag selbst.
            moment = func.coalesce(union_query.c.capture_corrected_at, union_query.c.exif_taken_at, union_query.c.created_at)
            orderings.append(moment.asc() if sort_dir == "asc" else moment.desc())
        query = query.order_by(*orderings, union_query.c.id.desc()).offset(skip).limit(limit)

        cutoff = None
        if sort_by == "created_at" and sort_dir == "desc" and tenant_id is not None and album_id is None:
            cutoff = self._newest_cutoff(db, tenant_id, skip + limit)
        if cutoff is not None:
            # Nur eine zusätzliche Einschränkung (created_at >= Schwelle) auf genau dieselbe gefilterte
            # Abfrage: alle Zeilen im Fenster liegen in der Sortierung vor allen ausserhalb. Liefert das
            # Fenster die ganze Seite, ist sie identisch mit der Seite ohne Fenster; sonst gilt die
            # Abfrage ohne Fenster. Sichtbarkeit (Mandant, Klassifizierung, Protokoll-/Auftragsregeln)
            # bleibt unverändert - die Bedingungen werden nur nicht mehr für alle Dateien ausgewertet.
            rows = list(db.execute(query.where(union_query.c.created_at >= cutoff)).all())
            if len(rows) >= limit:
                return rows
        return list(db.execute(query).all())

    @staticmethod
    def _newest_cutoff(db: Session, tenant_id: int, needed: int):
        """Hochladezeit der ``n``-neuesten Datei des Mandanten (``n`` deutlich grösser als die Seite)
        oder None, wenn der Mandant weniger Dateien hat (dann lohnt kein Fenster)."""
        window = max(NEWEST_WINDOW_MIN, NEWEST_WINDOW_FACTOR * needed)
        return db.scalar(
            select(StoredFile.created_at)
            .where(StoredFile.tenant_id == tenant_id)
            .order_by(StoredFile.created_at.desc())
            .offset(window - 1)
            .limit(1)
        )

    def tenant_photo_analysis_progress(self, db: Session, tenant_id: int) -> Row:
        """Counts behind the tenant-wide "Foto-Analyse läuft - X von Y Bildern bewertet"
        progress bar. Built from the same files-overview union list_tenant_files itself
        pages through (not a raw StoredFile scan) so the denominator matches exactly what
        the Fotos page lists - a tenant logo or PDF export, e.g., is an image row but never
        a "Foto" here."""
        branches = self._files_overview_branches(tenant_id)
        union_query = union_all(*branches.values()).subquery("files_overview")
        is_photo = photo_sql(union_query.c.mime_type)  # Gesichtsanalyse nur für Fotos
        query = select(
            func.count().filter(is_photo).label("total"),
            func.count().filter(is_photo, union_query.c.face_analyzed_at.is_not(None)).label("analyzed"),
            func.count().filter(video_sql(union_query.c.mime_type)).label("videos"),
        ).where(union_query.c.scan_status != "infected")
        return db.execute(query).one()

    def tenant_file_stats(
        self, db: Session, tenant_id: int, *, readable_assignment_ids: set[int] | None = None,
        protocol_scope: "ProtocolReadScope | None" = None,
    ) -> Row:
        """Counts/bytes behind the Dateien page's stat cards - same union as
        list_tenant_files (not storage_service's admin-only, per-origin-table breakdown) so
        these numbers always match what the Fotos/Dateien pages actually list."""
        branches = self._files_overview_branches(tenant_id)
        union_query = union_all(*branches.values()).subquery("files_overview")
        is_image = photo_sql(union_query.c.mime_type)
        is_document = not_gallery_media_sql(union_query.c.mime_type)
        query = select(
            func.count().filter(is_image).label("photo_count"),
            func.count().filter(video_sql(union_query.c.mime_type)).label("video_count"),
            func.count().filter(is_document).label("document_count"),
            func.coalesce(func.sum(union_query.c.file_size_bytes), 0).label("total_bytes"),
        ).where(union_query.c.scan_status != "infected")
        query = self._scope(query, union_query, readable_assignment_ids, protocol_scope)
        return db.execute(query).one()

    def get_file_overview_row(
        self, db: Session, tenant_id: int, stored_file_id: int, *, protocol_scope: "ProtocolReadScope | None" = None
    ) -> Row | None:
        """Single files-overview row (source/ref_label/ref_date/origin_tag/tags) for the
        file-detail metadata panel - None if this stored_file isn't one of the three
        "Dateien" origins (e.g. a tenant logo or generated PDF export, both deliberately
        excluded from the overview, see _files_overview_branches)."""
        branches = self._files_overview_branches(tenant_id)
        union_query = union_all(*branches.values()).subquery("files_overview")
        query = select(union_query).where(union_query.c.id == stored_file_id)
        if protocol_scope is not None:
            # Die Datei selbst ist schon geprüft (lesbar); hier nur der gezeigte Kontext: nie der
            # eines nicht lesbaren Protokolls (übernommenes Bild, 1.5.2 Verdacht 2/3).
            from app.services.access_service import protocol_context_clause

            query = query.where(protocol_context_clause(union_query.c.source, union_query.c.ref_id, protocol_scope))
        # Feste Reihenfolge statt der zufällig ersten Zeile: jüngster Bezug zuerst
        query = query.order_by(union_query.c.ref_date.desc().nulls_last(), union_query.c.ref_id.desc().nulls_last(), union_query.c.source)
        return db.execute(query.limit(1)).first()

    def list_tag_sources(
        self, db: Session, tenant_id: int, *, readable_assignment_ids: set[int] | None = None,
        protocol_scope: "ProtocolReadScope | None" = None,
    ) -> list[Row]:
        """Raw (tags, origin_tag) pairs across every file the tenant has, for building the
        tag-suggestion/autocomplete list - see MAX_TAG_SOURCE_ROWS for why this isn't paged."""
        branches = self._files_overview_branches(tenant_id)
        union_query = union_all(*branches.values()).subquery("files_overview")
        query = (
            select(union_query.c.tags, union_query.c.origin_tag)
            .where(union_query.c.scan_status != "infected")
            .limit(MAX_TAG_SOURCE_ROWS)
        )
        query = self._scope(query, union_query, readable_assignment_ids, protocol_scope)
        return list(db.execute(query).all())

    @staticmethod
    def _scope(query, union_query, readable_assignment_ids: set[int] | None, protocol_scope: "ProtocolReadScope | None" = None):
        """Reichweite «nur zugewiesene» (Phase 4/5) und Protokoll-Leserecht wie in list_tenant_files."""
        if readable_assignment_ids is not None:
            from app.services.context_visibility_service import abgabe_scope_clause

            query = query.where(abgabe_scope_clause(union_query.c.id, readable_assignment_ids))
        if protocol_scope is not None:
            from app.services.access_service import protocol_overview_clause

            query = query.where(protocol_overview_clause(union_query, protocol_scope))
        return query

    def list_pipeline_status(
        self,
        db: Session,
        *,
        tenant_id: int | None = None,
        source: str | None = None,
        scan_status: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Row], int]:
        """Admin cross-tenant view of every internally-tracked upload (the four
        _files_overview_branches origins) with its current scan_status - backs the
        platform-admin "Datei-Pipeline" overview. Unlike list_tenant_files, this deliberately
        does NOT exclude infected files - surfacing exactly those is the point of an admin
        problem view - and is unscoped by default rather than requiring a tenant_id."""
        branches = self._files_overview_branches(tenant_id, include_exports=False)
        selected = [branch for key, branch in branches.items() if source is None or source == key]
        union_query = union_all(*selected).subquery("upload_pipeline_status")

        query = select(union_query)
        if scan_status is not None:
            query = query.where(union_query.c.scan_status == scan_status)

        total = db.execute(select(func.count()).select_from(query.subquery())).scalar_one()
        rows = list(
            db.execute(
                query.order_by(union_query.c.created_at.desc(), union_query.c.id.desc()).offset(offset).limit(limit)
            ).all()
        )
        return rows, total

    def count_pipeline_status_summary(self, db: Session, *, tenant_id: int | None = None) -> list[Row]:
        """(source, scan_status, count) across every internally-tracked upload - backs the
        admin overview's badge counts. Unpaginated by design: a handful of source x
        scan_status combinations, not one row per file."""
        branches = self._files_overview_branches(tenant_id, include_exports=False)
        union_query = union_all(*branches.values()).subquery("upload_pipeline_status")
        query = select(union_query.c.source, union_query.c.scan_status, func.count().label("count")).group_by(
            union_query.c.source, union_query.c.scan_status
        )
        return list(db.execute(query).all())

    def update_tags(self, db: Session, stored_file: StoredFile, tags: list[str]) -> StoredFile:
        stored_file.tags = tags
        db.add(stored_file)
        db.commit()
        db.refresh(stored_file)
        return stored_file



class ProtocolImageRepository:
    def list_for_protocol_block(self, db: Session, protocol_element_block_id: int):
        query = (
            select(ProtocolImage, StoredFile)
            .join(StoredFile, StoredFile.id == ProtocolImage.stored_file_id)
            .where(ProtocolImage.protocol_element_block_id == protocol_element_block_id)
            .order_by(ProtocolImage.sort_index.asc(), ProtocolImage.id.asc())
        )
        return db.execute(query).all()

    def next_sort_index(self, db: Session, protocol_element_block_id: int) -> int:
        current = db.scalar(
            select(func.max(ProtocolImage.sort_index)).where(ProtocolImage.protocol_element_block_id == protocol_element_block_id)
        )
        return 0 if current is None else int(current) + 1

    def create(self, db: Session, protocol_image: ProtocolImage) -> ProtocolImage:
        db.add(protocol_image)
        db.flush()
        return protocol_image

    def get(self, db: Session, image_id: int) -> ProtocolImage | None:
        return db.get(ProtocolImage, image_id)

    def delete(self, db: Session, protocol_image: ProtocolImage) -> None:
        db.delete(protocol_image)
