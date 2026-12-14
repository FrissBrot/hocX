from __future__ import annotations

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from app.services.media_kind import video_companion_ids_sql
from app.core.trash_scope import include_trashed
from app.core.config import settings
from app.models import (
    Document,
    DocumentExport,
    Event,
    GalleryImage,
    ListDefinition,
    ListEntry,
    Participant,
    Protocol,
    ProtocolImage,
    ProtocolTodo,
    ProtocolTodoFile,
    FinanceReceipt,
    StoredFile,
    SubmissionAssignment,
    SubmissionUpload,
    SubmissionUploadFile,
    Tenant,
    WordImportDocument,
)
from app.schemas.admin import TenantCleanupCategory, TenantCleanupCounts
from app.core.storage import ABGABEBOX, MAIN, get_object_store
from app.services.file_service import owned_thumbnail_path


class TenantCleanupService:
    """Selective per-category data wipe for the admin 'Mandant aufräumen' panel.

    Unlike AdminTenantService.delete_tenant, this keeps the tenant and its structure
    (templates, user access, and - unless "lists_full" is picked - list definitions
    themselves) intact and only clears the operational data an admin opted into.
    Categories are independent and safe to combine in any subset within one call; see the
    inline notes below for the few cross-category ordering/FK details that matter when they
    are.
    """

    def preview(self, db: Session, tenant_id: int) -> TenantCleanupCounts:
        with include_trashed(db):
            return self._preview(db, tenant_id)

    def _preview(self, db: Session, tenant_id: int) -> TenantCleanupCounts:
        list_entries = int(
            db.scalar(
                select(func.count(ListEntry.id))
                .join(ListDefinition, ListDefinition.id == ListEntry.list_definition_id)
                .where(ListDefinition.tenant_id == tenant_id)
            )
            or 0
        )
        documents = int(
            db.scalar(select(func.count(WordImportDocument.id)).where(WordImportDocument.tenant_id == tenant_id)) or 0
        ) + int(
            db.scalar(
                select(func.count(SubmissionUpload.id))
                .join(SubmissionAssignment, SubmissionAssignment.id == SubmissionUpload.assignment_id)
                .where(SubmissionAssignment.tenant_id == tenant_id)
            )
            or 0
        )
        # _cleanup_documents also deletes every stored_file row this newly orphans (RESTRICT
        # into stored_file means the row survives the WordImportDocument/SubmissionUploadFile
        # delete on its own) - preview() previously never counted those at all, understating
        # how much "documents" actually removes (audit finding, 2026-08-25).
        documents += int(
            db.scalar(
                select(func.count(StoredFile.id.distinct())).where(
                    StoredFile.tenant_id == tenant_id,
                    ~select(ProtocolImage.id).where(ProtocolImage.stored_file_id == StoredFile.id).exists(),
                    or_(
                        select(WordImportDocument.id)
                        .where(WordImportDocument.stored_file_id == StoredFile.id, WordImportDocument.tenant_id == tenant_id)
                        .exists(),
                        select(SubmissionUploadFile.id)
                        .join(SubmissionUpload, SubmissionUpload.id == SubmissionUploadFile.upload_id)
                        .join(SubmissionAssignment, SubmissionAssignment.id == SubmissionUpload.assignment_id)
                        .where(SubmissionUploadFile.stored_file_id == StoredFile.id, SubmissionAssignment.tenant_id == tenant_id)
                        .exists(),
                    ),
                )
            )
            or 0
        )
        return TenantCleanupCounts(
            protocols=self._count(db, Protocol, tenant_id),
            list_entries=list_entries,
            lists_full=self._count(db, ListDefinition, tenant_id),
            events=self._count(db, Event, tenant_id),
            todos=self._count(db, ProtocolTodo, tenant_id),
            participants=int(db.scalar(select(func.count(Participant.id)).where(Participant.tenant_id == tenant_id, Participant.login_enabled.is_(False))) or 0),
            documents=documents,
        )

    def cleanup(self, db: Session, tenant_id: int, categories: list[TenantCleanupCategory]) -> TenantCleanupCounts | None:
        # Aufräumen löscht endgültig - Papierkorb-Dateien eingeschlossen.
        with include_trashed(db):
            return self._cleanup(db, tenant_id, categories)

    def _cleanup(self, db: Session, tenant_id: int, categories: list[TenantCleanupCategory]) -> TenantCleanupCounts | None:
        tenant = db.get(Tenant, tenant_id)
        if tenant is None:
            return None
        selected = set(categories)
        counts = TenantCleanupCounts()

        if "list_entries" in selected or "lists_full" in selected:
            # Einreichungen der Listen-Abgaben hängen per CASCADE am Eintrag: Dateien vorher
            # vollständig löschen (PRIV-003) und ins Löschjournal (Security-Review 2026-11-25)
            self._erase_submissions(
                db, tenant, SubmissionUpload.list_entry_id, ListEntry,
                select(ListEntry.id).where(ListEntry.list_definition_id.in_(select(ListDefinition.id).where(ListDefinition.tenant_id == tenant_id))),
            )

        if "list_entries" in selected:
            result = db.execute(
                delete(ListEntry).where(
                    ListEntry.list_definition_id.in_(select(ListDefinition.id).where(ListDefinition.tenant_id == tenant_id))
                )
            )
            counts.list_entries = result.rowcount or 0
            # Zuweisungs-Journal (1.17, P3): laufende Zuweisungen der geleerten Profil-Listen enden heute
            from app.services import list_profile_service

            for definition in db.scalars(
                select(ListDefinition).where(ListDefinition.tenant_id == tenant_id, ListDefinition.show_in_profile.is_(True))
            ).all():
                list_profile_service.sync_definition(db, definition)

        if "lists_full" in selected:
            list_definition_ids = select(ListDefinition.id).where(ListDefinition.tenant_id == tenant_id)
            # submission_assignment.list_definition_id is ondelete=RESTRICT - an Abgabebox
            # box configured against one of these lists would otherwise block the delete.
            self._journal(
                db, "submission_assignment",
                list(db.scalars(select(SubmissionAssignment.public_id).where(SubmissionAssignment.list_definition_id.in_(list_definition_ids)))),
                tenant,
            )
            db.execute(delete(SubmissionAssignment).where(SubmissionAssignment.list_definition_id.in_(list_definition_ids)))
            # Kreise aus Listen (1.16, L1): Bindungen lösen, Kreise behalten ihre Personen (von Hand) -
            # die Fremdschlüssel der Quellen sperren das Löschen der Listen sonst
            from app.services import circle_source_service

            circle_source_service.release_all_for_cleanup(db, tenant_id)
            result = db.execute(delete(ListDefinition).where(ListDefinition.tenant_id == tenant_id))
            counts.lists_full = result.rowcount or 0
            # Es gibt immer genau eine Funktions-Liste (1.17, P3): leer neu anlegen
            from app.services import list_profile_service

            db.flush()
            list_profile_service.ensure_function_list(db, tenant_id)

        if "protocols" in selected:
            # Mirrors AdminTenantService.delete_tenant's ordering: word_import_document's
            # protocol_id FK is SET NULL rather than CASCADE, so it wouldn't otherwise follow
            # the protocols it points at, leaving dangling import-queue rows behind.
            db.execute(delete(WordImportDocument).where(WordImportDocument.tenant_id == tenant_id))
            self._journal(db, "protocol", list(db.scalars(select(Protocol.public_id).where(Protocol.tenant_id == tenant_id))), tenant)
            result = db.execute(delete(Protocol).where(Protocol.tenant_id == tenant_id))
            counts.protocols = result.rowcount or 0

        if "events" in selected:
            self._erase_submissions(db, tenant, SubmissionUpload.event_id, Event, select(Event.id).where(Event.tenant_id == tenant_id))
            self._journal(db, "event", list(db.scalars(select(Event.public_id).where(Event.tenant_id == tenant_id))), tenant)
            result = db.execute(delete(Event).where(Event.tenant_id == tenant_id))
            counts.events = result.rowcount or 0

        if "todos" in selected:
            # Only standalone todos carry tenant_id directly - todos attached to a protocol
            # block are scoped through their protocol instead (see
            # block_field_sync._todo_tenant_id) and already cascade away with it whenever
            # "protocols" is selected too.
            result = db.execute(delete(ProtocolTodo).where(ProtocolTodo.tenant_id == tenant_id))
            counts.todos = result.rowcount or 0

        if "participants" in selected:
            from app.services.participant_service import ParticipantService
            participant_ids = list(db.scalars(select(Participant.id).where(Participant.tenant_id == tenant_id, Participant.login_enabled.is_(False))))
            ParticipantService()._clear_orphaned_list_references(db, tenant_id, set(participant_ids))
            # Wie ParticipantService.delete_participants (ohne dessen Commit, das Aufräumen bleibt
            # eine Transaktion): Personenbezug in Audit-Log und Anmeldeereignissen entfernen
            # (PRIV-007/013) und Löschjournal für Restores.
            from app.auth_security import events as auth_events
            from app.services import erasure_journal
            from app.services.audit_service import AuditService

            for public_id in db.scalars(select(Participant.public_id).where(Participant.id.in_(participant_ids))):
                erasure_journal.record(db, "app_user", public_id, tenant_id=tenant_id)
            result = db.execute(delete(Participant).where(Participant.id.in_(participant_ids)))
            counts.participants = result.rowcount or 0
            # Nach dem Löschen: die DEFINER-Funktionen (0370, 0950) nehmen nur gelöschte Konten an
            AuditService().forget_actors(db, participant_ids)
            auth_events.forget_user(db, participant_ids)

        if "documents" in selected:
            counts.documents = self._cleanup_documents(db, tenant)

        db.commit()
        return counts

    @staticmethod
    def _journal(db: Session, kind: str, public_ids, tenant: Tenant) -> None:
        """Löschjournal wie die regulären Löschpfade (deletion_service, event_service, FileEraser):
        ein späterer Restore aus einem Backup darf das Aufgeräumte nicht zurückbringen
        (Nachtlauf 2026-11-25). In der Transaktion des Aufräumens."""
        from app.services import erasure_journal

        for public_id in public_ids:
            erasure_journal.record(db, kind, public_id, tenant_public_id=tenant.public_id)

    def _erase_submissions(self, db: Session, tenant: Tenant, column, parent_model, parent_ids) -> None:
        """Einreichungen, die per CASCADE mit Terminen bzw. Listeneinträgen verschwinden: Dateien
        wie deletion_service.erase_uploads_of löschen (sonst verwaist im Abgabebox-Speicher) und
        alle Einreichungen ins Löschjournal.

        erase_uploads_of committet. Eine Einreichung, die danach, aber vor dem Massen-DELETE
        eintrifft, fiele per Kaskade weg und liesse ihre Datei verwaist zurück (PRIV-003). Daher wie
        EventService.delete_event bzw. ListService.delete_entry: die Elternzeilen sperren (ein neuer
        Upload braucht per FK einen Key-Share-Lock und wartet) und erst weitermachen, wenn unter der
        Sperre keine Datei mehr dranhängt. Die Sperre hält bis zum Commit des Aufräumens."""
        from app.services import deletion_service

        keyword = "event_id" if column.key == "event_id" else "list_entry_id"
        journaled: set = set()
        for _attempt in range(5):
            uploads = db.execute(select(SubmissionUpload.id, SubmissionUpload.public_id, column).where(column.in_(parent_ids))).all()
            for parent_id in {row[2] for row in uploads}:
                deletion_service.erase_uploads_of(db, **{keyword: parent_id})
            remaining = set(db.scalars(select(SubmissionUpload.public_id).where(SubmissionUpload.id.in_([row[0] for row in uploads])))) - journaled
            # erase_uploads_of journalisiert und löscht Einreichungen, deren Dateien alle weg sind;
            # die übrigen (ohne Dateien) verschwinden gleich per CASCADE
            self._journal(db, "submission_upload", sorted(remaining, key=str), tenant)
            journaled |= remaining
            if parent_model is Event:
                # Wie delete_event: geteilter Zyklus-Lock vor den Zeilensperren
                from app.services.event_cycle_service import lock_cycle_assignments

                lock_cycle_assignments(db, tenant.id, exclusive=False)
            db.execute(select(parent_model.id).where(parent_model.id.in_(parent_ids)).order_by(parent_model.id).with_for_update()).all()
            left = db.scalar(
                select(SubmissionUploadFile.id)
                .join(SubmissionUpload, SubmissionUpload.id == SubmissionUploadFile.upload_id)
                .where(column.in_(parent_ids))
                .limit(1)
            )
            if left is None:
                return
            # Nächster Durchgang löscht die neue Datei (erase_uploads_of committet, gibt die Sperre frei)
        raise RuntimeError("Einreichungen konnten nicht vollständig gelöscht werden")

    def _count(self, db: Session, model, tenant_id: int) -> int:
        return int(db.scalar(select(func.count(model.id)).where(model.tenant_id == tenant_id)) or 0)

    def _cleanup_documents(self, db: Session, tenant: Tenant) -> int:
        tenant_id = tenant.id
        deleted = 0
        # Logische Dokumente zuerst: ihre erzeugten Dateien (PDF-Ansichten) sind danach
        # unreferenziert und fallen in den Orphan-Sweep unten (samt Objekt).
        db.execute(update(Document).where(Document.tenant_id == tenant_id).values(current_version_id=None))
        db.execute(delete(Document).where(Document.tenant_id == tenant_id))
        # No-op if "protocols" already cleared these in the same call.
        result = db.execute(delete(WordImportDocument).where(WordImportDocument.tenant_id == tenant_id))
        deleted += result.rowcount or 0

        upload_ids = list(
            db.scalars(
                select(SubmissionUpload.id)
                .join(SubmissionAssignment, SubmissionAssignment.id == SubmissionUpload.assignment_id)
                .where(SubmissionAssignment.tenant_id == tenant_id)
            )
        )
        # Captured before the SubmissionUpload delete below cascades SubmissionUploadFile
        # away with it (audit finding, 2026-08-25) - that join row is the only signal that
        # distinguishes an abgabebox-storage-root file from a regular app-storage-root one,
        # and the orphan sweep further down needs it to pick the correct root, same as the
        # three other places in this codebase that make this same distinction
        # (submission_service.py, tenant_export_service.py, tenant_clone_service.py).
        # Using settings.storage_root unconditionally here (as before this fix) meant
        # file_path.exists() was always false for an abgabebox upload, so the physical
        # file was silently never deleted even though the DB row was.
        abgabebox_stored_file_ids: set[int] = (
            set(db.scalars(select(SubmissionUploadFile.stored_file_id).where(SubmissionUploadFile.upload_id.in_(upload_ids))))
            if upload_ids
            else set()
        )
        if upload_ids:
            self._journal(db, "submission_upload", list(db.scalars(select(SubmissionUpload.public_id).where(SubmissionUpload.id.in_(upload_ids)))), tenant)
            result = db.execute(delete(SubmissionUpload).where(SubmissionUpload.id.in_(upload_ids)))
            deleted += result.rowcount or 0

        # Sweep stored_file rows this tenant owns that nothing references anymore - includes
        # files newly orphaned above, plus e.g. protocol-image files left behind by a
        # "protocols" run earlier in this same call (protocol_image cascades away with its
        # protocol, but its RESTRICT into stored_file means the file row itself survives).
        orphaned = db.scalars(
            select(StoredFile).where(
                StoredFile.tenant_id == tenant_id,
                ~select(ProtocolImage.id).where(ProtocolImage.stored_file_id == StoredFile.id).exists(),
                ~select(WordImportDocument.id).where(WordImportDocument.stored_file_id == StoredFile.id).exists(),
                ~select(SubmissionUploadFile.id).where(SubmissionUploadFile.stored_file_id == StoredFile.id).exists(),
                # Nicht verwaist sind auch Fotos/Dateien der Galerie (samt Live-Photo-Video), Anhänge
                # von Pendenzen (CASCADE: sie verschwänden still mit) und archivierte Exporte, etwa
                # Protokoll-PDFs. Ohne diese Prüfung scheiterte «documents» an der RESTRICT-FK von
                # gallery_image, sobald der Verein ein Foto hatte (Nachtlauf 2026-11-25).
                ~select(GalleryImage.id).where(
                    or_(GalleryImage.stored_file_id == StoredFile.id, GalleryImage.live_video_stored_file_id == StoredFile.id)
                ).exists(),
                ~select(ProtocolTodoFile.stored_file_id).where(ProtocolTodoFile.stored_file_id == StoredFile.id).exists(),
                ~select(DocumentExport.id).where(DocumentExport.stored_file_id == StoredFile.id).exists(),
                # Belege an Buchungen (1.16) gehören zur Buchung
                ~select(FinanceReceipt.id).where(FinanceReceipt.stored_file_id == StoredFile.id).exists(),
                # Abspielkopie und Vorschau eines Galerie-Videos (0337) gehören zum Original
                ~StoredFile.id.in_(video_companion_ids_sql()),
            )
            # Sperre wie FileEraser: ein gleichzeitig neu abgelegtes Objekt (capture_date_file_sync)
            # darf nicht nach dem Löschen des alten Schlüssels zurückbleiben (Security-Review 1.5.2).
            .order_by(StoredFile.id)
            .with_for_update(of=StoredFile)
        ).all()
        self._journal(db, "stored_file", [stored_file.public_id for stored_file in orphaned], tenant)
        for stored_file in orphaned:
            namespace = ABGABEBOX if stored_file.id in abgabebox_stored_file_ids else MAIN
            # Im selben Transaktionskontext wie der DB-Delete (Journal/Fence, siehe objstore_client).
            get_object_store().delete(db, namespace, stored_file.storage_path)
            thumbnail_path = owned_thumbnail_path(stored_file)
            if thumbnail_path is not None and thumbnail_path.exists():
                thumbnail_path.unlink()
            db.delete(stored_file)
            deleted += 1
        return deleted
