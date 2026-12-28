from __future__ import annotations

import copy
import functools
import logging
from contextvars import ContextVar
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import inspect as sa_inspect, select, update
from sqlalchemy.orm import Session

from app.core.trash_scope import include_trashed
from app.core.config import settings
from app.models import VideoAsset
from app.models import (
    TenantRole,
    Circle,
    CircleMember,
    EventAttendance,
    AttendanceFine,
    CycleConfig,
    DocumentAsset,
    DocumentBrand,
    DocumentBrandRevision,
    TenantOrganizationDetails,
    DocumentComponent,
    DocumentTemplate,
    DocumentTemplateAssignment,
    DocumentTemplateRevision,
    ElementDefinition,
    Event,
    EventCycle,
    FinanceAccount,
    FineTariff,
    FinanceTransaction,
    GroupEntity,
    Leader,
    ListDefinition,
    ListEntry,
    Participant,
    Protocol,
    ProtocolDisplaySnapshot,
    ProtocolElement,
    ProtocolElementBlock,
    ProtocolImage,
    ProtocolText,
    ProtocolTodo,
    ProtocolTodoAssignee,
    ProtocolTodoFile,
    FinanceReceipt,
    AgendaItem,
    StoredFile,
    SubmissionAssignment,
    SubmissionLink,
    SubmissionManualElement,
    SubmissionUpload,
    SubmissionUploadFile,
    SubmissionUploadLog,
    Template,
    TemplateElement,
    TemplateElementBlock,
    TaskPackage,
    TaskPackageCycle,
    TaskPackageItem,
    TemplateParticipant,
    Tenant,
)
from app.models.entities import submission_assignment_link_table
from app.models.entities import PublicationMixin
from app.services import ledger_service, todo_fine_transfer
from app.services import submission_link_service
from app.core.storage import ABGABEBOX, MAIN, ObjectNotFound, get_object_store, new_object_key, safe_suffix, validate_key
from app.services.tenant_transfer_common import (
    remap_block_configuration,
    remap_element_definition_config,
    remap_list_value,
    remap_occurrence_key,
    remap_repeat_source_todo,
    remap_responsible_assignments,
    remap_template_element_config,
    remap_todos_snapshot,
    replace_public_ids,
)

_ALWAYS_EXCLUDE = {"id", "public_id", "created_at", "updated_at"}
_logger = logging.getLogger(__name__)


# Projekte (1.19 P1): alte -> neue project.id je Klonlauf. Ohne Eintrag (Struktur-Klon, unbekanntes
# Projekt) fällt die Verknüpfung weg - nie zeigt ein Klon auf ein Projekt des Originals.
_PROJECT_MAP: ContextVar[dict[int, int] | None] = ContextVar("clone_project_map", default=None)


@functools.lru_cache(maxsize=None)
def _user_reference_columns(model: type) -> frozenset[str]:
    """Columns of `model` that point at app_user (created_by, assigned_user_id, ...)."""
    return frozenset(
        column.key
        for column in sa_inspect(model).columns
        if any(fk.column.table.name == "app_user" for fk in column.foreign_keys)
    )


def _copy_row(source: Any, overrides: dict[str, Any] | None = None) -> Any:
    """Builds a new, unattached ORM instance with the same column values as `source`.

    `id`/`created_at`/`updated_at` are always dropped so the DB assigns fresh ones. JSONB/other
    mutable values are deep-copied so the new row never shares object identity with `source`.
    References to users (created_by, assigned_user_id, ...) are reset to NULL: a user
    belongs to exactly one tenant, so a clone can never point at the source tenant's accounts.
    """
    model = type(source)
    mapper = sa_inspect(model)
    user_columns = _user_reference_columns(model)
    values = {
        column.key: None if column.key in user_columns else copy.deepcopy(getattr(source, column.key))
        for column in mapper.columns
        if column.key not in _ALWAYS_EXCLUDE and column.computed is None
    }
    if "project_id" in values:
        values["project_id"] = (_PROJECT_MAP.get() or {}).get(values["project_id"])
    if issubclass(model, PublicationMixin):
        # Veröffentlichen ist ein bewusster Schritt (K9): ein Klon ist nie veröffentlicht
        values["published_at"] = None
        values["published_by"] = None
    if overrides:
        values.update(overrides)
    return model(**values)


class TenantCloneService:
    """Clones a tenant either as an empty structure/config copy or as a full data backup.

    Known, deliberate limitations (disclosed rather than silently handled):
    - `DocumentExport` und `DocumentRegistry` (erzeugte PDFs und ihr Register) werden nie
      geklont: die Dokumente gehören zum Original, ihre Dokument-ID und ihr Hash bleiben dort
      prüfbar. Ebenso wenig die Bestätigung der Organisation durch hocX.
    - `UserProtocolScroll` (per-user scroll position) is never cloned — ephemeral UI state.
    - Users (and their per-user access rows, incl. `ProtocolWriter`) are never cloned: an account belongs to exactly
      one tenant. Every reference to a user on cloned rows is reset to NULL, and the new
      tenant starts without accounts - the platform admin creates them afterwards.
    - Dokument-Rezepte: Verweise in Blockparametern (public_ids) werden nur für Termine,
      Personen, Listen, Konten, Zyklen, Vorlagen und Protokolle umgeschrieben; andere bleiben
      und ergeben beim Export «nicht gefunden».
    - Only participant-ID references we know the shape of are remapped: `Event.*_ids`,
      `ListEntry` values, and `attendance_entries[].participant_id` inside protocol block
      snapshots. Any other participant/event IDs embedded in free-form block configuration_json
      (e.g. matrix-element cell data) are left untouched.
    """

    # ── public entry points ──────────────────────────────────────────────

    def clone_structure(self, db: Session, source_tenant_id: int, new_name: str) -> Tenant:
        return self._run_with_partial_cleanup(db, self._clone_structure_impl, source_tenant_id, new_name)

    def clone_full(self, db: Session, source_tenant_id: int, new_name: str) -> Tenant:
        # Vollständige Kopie inklusive Papierkorb (Zeilen, auf die Galerie-Einträge zeigen).
        with include_trashed(db):
            return self._run_with_partial_cleanup(db, self._clone_full_impl, source_tenant_id, new_name)

    def _run_with_partial_cleanup(self, db: Session, impl, source_tenant_id: int, new_name: str) -> Tenant:
        """Both clone modes commit progressively (one table at a time) rather than as one big
        transaction - a failure partway through would otherwise leave a broken, half-cloned
        tenant sitting in the tenant list instead of a clean failure. `impl` is expected to set
        `self._partial_tenant_id` as soon as the new tenant row exists, so this can tear
        everything written so far back down (cascade) before the error propagates."""
        self._partial_tenant_id: int | None = None
        project_token = _PROJECT_MAP.set({})
        try:
            return impl(db, source_tenant_id, new_name)
        except Exception as exc:
            db.rollback()
            if self._partial_tenant_id is not None:
                # Vollständiges Aufräumen inkl. Dateien (Audit MAIN-BE-006).
                from app.services.admin_tenant_service import AdminTenantService

                AdminTenantService().cleanup_partial_tenant(db, self._partial_tenant_id, original=exc)
            raise
        finally:
            _PROJECT_MAP.reset(project_token)

    def _clone_structure_impl(self, db: Session, source_tenant_id: int, new_name: str) -> Tenant:
        source = db.get(Tenant, source_tenant_id)
        if source is None:
            raise ValueError("Source tenant not found")

        new_tenant = self._clone_tenant_base(db, source, new_name)
        self._partial_tenant_id = new_tenant.id
        cycle_config_map = self._clone_cycle_configs(db, source.id, new_tenant.id)
        self._clone_document_brands(db, source.id, new_tenant.id)
        self._clone_organization_details(db, source.id, new_tenant.id)
        finance_account_map = self._clone_finance_accounts(db, source.id, new_tenant.id)
        self._clone_fine_tariff(db, source.id, new_tenant.id, finance_account_map)
        # Kreise (1.15, K2) vor den Vorlagen (Standard-Lesekreis); ohne Personen nur Rollen-Mitglieder
        self._circle_map = self._clone_circles(db, source.id, new_tenant.id, participant_map={})
        # Projektarten (1.19 P1) sind Konfiguration; Projekte selbst nicht (Struktur-Klon)
        self._clone_project_types(db, source.id, new_tenant.id)
        # Zeiterfassung (1.19 P6): Tätigkeiten, Grundsätze und Rundung sind Konfiguration; Einträge nicht
        self._clone_time(db, source.id, new_tenant.id, participant_map=None)
        # Cloned before element_definitions/templates (mirrors _clone_full_impl's ordering)
        # and its returned id map threaded through both, instead of the empty dict used
        # here before this fix (audit finding, 2026-08-25) - element/template
        # configuration_json can reference a linked_list_id, and remapping that id is only
        # possible if the list shells already exist by the time those configs are cloned.
        # Passing {} silently stripped every "verknuepfte Liste" link a structure clone
        # copied, even though the (now entry-less) list shell itself was still cloned a
        # moment later - just never wired back into anything pointing at it.
        list_definition_map = self._clone_list_definitions(db, source.id, new_tenant.id)
        self._clone_circle_sources(db, source.id, new_tenant.id, list_definition_map=list_definition_map, list_entry_map={})
        self._clone_list_profile(db, new_tenant.id)
        element_definition_map = self._clone_element_definitions(
            db, source.id, new_tenant.id,
            participant_map={}, event_map={}, list_definition_map=list_definition_map, list_entry_map={},
            finance_account_map=finance_account_map,
        )
        structure_template_map, _, _ = self._clone_templates(
            db, source.id, new_tenant.id,
            cycle_config_map=cycle_config_map,
            element_definition_map=element_definition_map,
            event_map={},
            participant_map={},
            list_definition_map=list_definition_map,
            list_entry_map={},
            finance_account_map=finance_account_map,
        )
        # Ohne Listeneinträge/Personen bleiben nur Aufgaben ohne Verantwortliche übrig.
        self._clone_task_packages(
            db, source.id, new_tenant.id,
            cycle_config_map=cycle_config_map, participant_map={}, list_definition_map=list_definition_map, list_entry_map={},
        )
        todo_fine_transfer.clone(
            db, source.id, new_tenant.id, copy_row=_copy_row, participant_map={}, finance_account_map=finance_account_map,
            todo_map={}, finance_transaction_map={}, with_fines=False,
        )
        self._clone_document_templates(
            db, source.id, new_tenant.id,
            protocol_template_map=structure_template_map,
            public_id_map={
                **self._public_id_map(db, CycleConfig, cycle_config_map),
                **self._public_id_map(db, ListDefinition, list_definition_map),
                **self._public_id_map(db, FinanceAccount, finance_account_map),
                **self._public_id_map(db, Template, structure_template_map),
            },
        )
        return new_tenant

    def _clone_full_impl(self, db: Session, source_tenant_id: int, new_name: str) -> Tenant:
        source = db.get(Tenant, source_tenant_id)
        if source is None:
            raise ValueError("Source tenant not found")

        new_tenant = self._clone_tenant_base(db, source, new_name)
        self._partial_tenant_id = new_tenant.id
        group_map = self._clone_group_entities(db, source.id, new_tenant.id)
        self._clone_leaders(db, source.id, new_tenant.id)
        participant_map = self._clone_participants(db, source.id, new_tenant.id)
        # Kreise (1.15, K2) vor Vorlagen und Protokollen (Standard- bzw. Lesekreis)
        self._circle_map = self._clone_circles(db, source.id, new_tenant.id, participant_map=participant_map)
        # Projekte (1.19 P1) nach Personen/Partnern/Kreisen, vor allem, was ein project_id trägt
        self._clone_projects(db, source.id, new_tenant.id, participant_map=participant_map,
                             type_map=self._clone_project_types(db, source.id, new_tenant.id))
        # Zeiterfassung (1.19 P6) nach den Projekten: Tätigkeiten, Sätze, Einträge, Monatssperren
        self._clone_time(db, source.id, new_tenant.id, participant_map=participant_map)
        cycle_config_map = self._clone_cycle_configs(db, source.id, new_tenant.id)
        self._clone_document_brands(db, source.id, new_tenant.id)
        self._clone_organization_details(db, source.id, new_tenant.id)
        event_map = self._clone_events(db, source.id, new_tenant.id, group_map=group_map, participant_map=participant_map)
        # Fuer im Editor gewaehlte (als public UUID gespeicherte) Referenzen in Block-Snapshots,
        # siehe remap_block_configuration.
        self._participant_public_ids = {
            str(public_id): internal_id
            for internal_id, public_id in db.execute(select(Participant.id, Participant.public_id).where(Participant.tenant_id == source.id)).all()
        }
        self._event_public_ids = {
            str(public_id): internal_id
            for internal_id, public_id in db.execute(select(Event.id, Event.public_id).where(Event.tenant_id == source.id)).all()
        }
        self._clone_event_cycles(db, event_map=event_map, cycle_config_map=cycle_config_map)
        list_definition_map = self._clone_list_definitions(db, source.id, new_tenant.id)
        list_entry_map = self._clone_list_entries(
            db, list_definition_map=list_definition_map, participant_map=participant_map, event_map=event_map
        )
        self._clone_circle_sources(db, source.id, new_tenant.id, list_definition_map=list_definition_map, list_entry_map=list_entry_map)
        self._clone_list_profile(db, new_tenant.id)
        finance_account_map = self._clone_finance_accounts(db, source.id, new_tenant.id)
        self._clone_fine_tariff(db, source.id, new_tenant.id, finance_account_map)
        # Abgabe-Element references ("event-<public_id>"/"entry-<public_id>" in
        # submission_upload_log.element_ref and protocol_todo.element_ref) - every cloned row
        # gets a fresh public_id, so these strings have to be rewritten old -> new.
        self._element_ref_public_ids = {
            **self._public_id_map(db, Event, event_map),
            **self._public_id_map(db, ListEntry, list_entry_map),
        }
        element_definition_map = self._clone_element_definitions(
            db, source.id, new_tenant.id,
            participant_map=participant_map, event_map=event_map,
            list_definition_map=list_definition_map, list_entry_map=list_entry_map,
            finance_account_map=finance_account_map,
        )
        template_map, template_element_map, template_element_block_map = self._clone_templates(
            db, source.id, new_tenant.id,
            cycle_config_map=cycle_config_map,
            element_definition_map=element_definition_map,
            event_map=event_map,
            participant_map=participant_map,
            list_definition_map=list_definition_map,
            list_entry_map=list_entry_map,
            finance_account_map=finance_account_map,
        )
        self._clone_template_participants(db, template_map=template_map, participant_map=participant_map)
        submission_assignment_map = self._clone_submission_assignments(
            db, source.id, new_tenant.id, list_definition_map=list_definition_map, cycle_config_map=cycle_config_map
        )
        manual_element_map = self._clone_submission_manual_elements(
            db, source.id, new_tenant.id, submission_assignment_map=submission_assignment_map, participant_map=participant_map
        )
        # "manual-<public_id>" in Upload-Log, Pendenzen und Galerie-Verknüpfungen (0198)
        self._element_ref_public_ids.update(self._public_id_map(db, SubmissionManualElement, manual_element_map))
        self._clone_submission_links(db, source.id, new_tenant.id, submission_assignment_map=submission_assignment_map)
        submission_upload_map = self._clone_submission_uploads(
            db, submission_assignment_map=submission_assignment_map, event_map=event_map, list_entry_map=list_entry_map,
            manual_element_map=manual_element_map,
        )
        self._clone_submission_upload_logs(db, submission_assignment_map=submission_assignment_map)
        stored_file_map = self._clone_stored_files(db, source.id, new_tenant.id)
        self._clone_submission_upload_files(db, submission_upload_map=submission_upload_map, stored_file_map=stored_file_map)
        protocol_map = self._clone_protocols(
            db, source.id, new_tenant.id, template_map=template_map, event_map=event_map
        )
        protocol_element_map = self._clone_protocol_elements(
            db, protocol_map=protocol_map, template_element_map=template_element_map,
            participant_map=participant_map, list_definition_map=list_definition_map, list_entry_map=list_entry_map,
        )
        protocol_element_block_map = self._clone_protocol_element_blocks(
            db,
            protocol_element_map=protocol_element_map,
            template_element_block_map=template_element_block_map,
            element_definition_map=element_definition_map,
            participant_map=participant_map,
            event_map=event_map,
            list_definition_map=list_definition_map,
            list_entry_map=list_entry_map,
            finance_account_map=finance_account_map,
        )
        self._clone_protocol_texts(db, protocol_element_block_map=protocol_element_block_map)
        self._clone_protocol_display_snapshots(db, protocol_element_block_map=protocol_element_block_map)
        self._clone_protocol_images(db, protocol_element_block_map=protocol_element_block_map, stored_file_map=stored_file_map)
        finance_transaction_map = self._clone_finance_transactions(
            db, finance_account_map=finance_account_map, protocol_map=protocol_map,
            source_tenant_id=source.id, new_tenant_id=new_tenant.id, event_map=event_map,
        )
        self._clone_finance_receipts(
            db, source_tenant_id=source.id, new_tenant_id=new_tenant.id,
            finance_transaction_map=finance_transaction_map, stored_file_map=stored_file_map,
        )
        self._clone_attendance_fines(
            db,
            protocol_map=protocol_map,
            participant_map=participant_map,
            finance_account_map=finance_account_map,
            finance_transaction_map=finance_transaction_map,
        )
        task_package_item_map = self._clone_task_packages(
            db, source.id, new_tenant.id,
            cycle_config_map=cycle_config_map, participant_map=participant_map,
            list_definition_map=list_definition_map, list_entry_map=list_entry_map,
        )
        todo_map = self._clone_protocol_todos(
            db, source.id, new_tenant.id,
            protocol_element_block_map=protocol_element_block_map,
            participant_map=participant_map,
            event_map=event_map,
            protocol_map=protocol_map,
            submission_assignment_map=submission_assignment_map,
            task_package_item_map=task_package_item_map,
            cycle_config_map=cycle_config_map,
        )
        self._clone_protocol_todo_assignees(db, todo_map=todo_map, participant_map=participant_map)
        todo_fine_transfer.clone(
            db, source.id, new_tenant.id, copy_row=_copy_row, participant_map=participant_map,
            finance_account_map=finance_account_map, todo_map=todo_map, finance_transaction_map=finance_transaction_map, with_fines=True,
        )
        self._clone_protocol_todo_files(db, todo_map=todo_map, stored_file_map=stored_file_map)
        self._remap_todo_repeat_sources(db, protocol_element_block_map=protocol_element_block_map, todo_map=todo_map)
        self._clone_agenda_items(
            db, source.id, new_tenant.id, template_map=template_map, template_element_map=template_element_map,
            protocol_map=protocol_map, protocol_element_map=protocol_element_map,
        )
        self._clone_document_templates(
            db, source.id, new_tenant.id,
            protocol_template_map=template_map,
            public_id_map={
                **self._public_id_map(db, CycleConfig, cycle_config_map),
                **self._public_id_map(db, ListDefinition, list_definition_map),
                **self._public_id_map(db, FinanceAccount, finance_account_map),
                **self._public_id_map(db, Participant, participant_map),
                **self._public_id_map(db, Event, event_map),
                **self._public_id_map(db, Template, template_map),
                **self._public_id_map(db, Protocol, protocol_map),
                **self._public_id_map(db, StoredFile, stored_file_map),
            },
        )
        self._clone_todo_snapshots(
            db,
            protocol_map=protocol_map,
            protocol_element_block_map=protocol_element_block_map,
            public_id_map={
                **self._public_id_map(db, Protocol, protocol_map),
                **self._public_id_map(db, ProtocolElementBlock, protocol_element_block_map),
                **self._public_id_map(db, ProtocolTodo, todo_map),
                **self._public_id_map(db, Participant, participant_map),
                **self._element_ref_public_ids,
            },
        )
        return new_tenant

    def _clone_todo_snapshots(
        self, db: Session, *, protocol_map: dict[int, int], protocol_element_block_map: dict[int, int], public_id_map: dict[str, str]
    ) -> None:
        """Eingefrorene Todo-Liste abgeschlossener Protokolle mitnehmen (Audit MAIN-BE-012)."""
        if not protocol_map:
            return
        sources = db.execute(
            select(Protocol.id, Protocol.todos_snapshot_json).where(
                Protocol.id.in_(list(protocol_map.keys())), Protocol.todos_snapshot_json.is_not(None)
            )
        ).all()
        for source_id, snapshot in sources:
            target = db.get(Protocol, protocol_map[source_id])
            if target is not None:
                target.todos_snapshot_json = remap_todos_snapshot(snapshot, protocol_element_block_map, public_id_map)
        if sources:
            db.commit()

    # ── tenant base + physical files ───────────────────────────────────────

    def _clone_tenant_base(self, db: Session, source: Tenant, new_name: str) -> Tenant:
        new_tenant = Tenant(
            name=new_name,
            profile_image_path=None,
            tag_config_json=copy.deepcopy(source.tag_config_json or {}),
            event_field_config_json=copy.deepcopy(source.event_field_config_json or {}),
            finance_currency=source.finance_currency,
            # Bussen-Schalter der Organisation mitnehmen (1.15, core/fines_switch.py)
            fines_enabled=source.fines_enabled,
            # Klassifizierung (1.15): Organisations-Schalter für sensible Inhalte auf «intern» bleibt gleich
            classification_sensitive_internal_allowed=source.classification_sensitive_internal_allowed,
            # Kopie eines eingerichteten Vereins: Sprache mitnehmen, kein Assistent
            default_language=source.default_language,
            setup_mode="card",
        )
        db.add(new_tenant)
        db.commit()
        db.refresh(new_tenant)
        image_path = self._clone_tenant_profile_image(db, source.profile_image_path, new_tenant_id=new_tenant.id)
        if image_path is not None:
            new_tenant.profile_image_path = image_path
            db.add(new_tenant)
            db.commit()
            db.refresh(new_tenant)
        return new_tenant

    def _clone_tenant_profile_image(self, db: Session, source_path: str | None, *, new_tenant_id: int) -> str | None:
        if not source_path:
            return None
        upload_prefix = Path(settings.upload_root).resolve().relative_to(Path(settings.storage_root).resolve()).as_posix()
        target = f"{upload_prefix}/tenant-profiles/tenant-{new_tenant_id}-{uuid4().hex}{safe_suffix(source_path, '.png')}"
        try:
            get_object_store().copy(db, MAIN, source_path, target)
        except ObjectNotFound:
            # Unlike the structurally identical import path (which appends a warning the
            # admin sees), a missing source file here was silently dropped with no signal
            # at all (audit finding, 2026-08-25) - logged so it's at least discoverable in
            # server logs instead of leaving zero trace of why the clone's profile image
            # ended up empty.
            _logger.warning("tenant clone: source profile image missing at %s (new_tenant_id=%s)", source_path, new_tenant_id)
            return None
        return target

    def _clone_stored_file_content(self, db: Session, storage_path: str, *, namespace: str, new_tenant_id: int) -> str:
        """Kopie im selben Namespace (serverseitig bei S3). Fehlt die Quelle, bleibt der Key
        ohne Objekt - wie bisher die leere Zieldatei, sichtbar im Prüfbericht als fehlend."""
        target = new_object_key("tenant_clones", f"tenant-{new_tenant_id}", filename=storage_path)
        try:
            get_object_store().copy(db, namespace, storage_path, target)
        except ObjectNotFound:
            _logger.warning("tenant clone: source stored file missing at %s (new_tenant_id=%s)", storage_path, new_tenant_id)
        return target

    # ── structure/config tables ─────────────────────────────────────────

    def _clone_cycle_configs(self, db: Session, source_tenant_id: int, new_tenant_id: int) -> dict[int, int]:
        rows = db.scalars(select(CycleConfig).where(CycleConfig.tenant_id == source_tenant_id)).all()
        id_map: dict[int, int] = {}
        for row in rows:
            new_row = _copy_row(row, {"tenant_id": new_tenant_id})
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        db.commit()
        return id_map

    def _clone_element_definitions(
        self, db: Session, source_tenant_id: int, new_tenant_id: int,
        *, participant_map: dict[int, int], event_map: dict[int, int],
        list_definition_map: dict[int, int], list_entry_map: dict[int, int], finance_account_map: dict[int, int],
    ) -> dict[int, int]:
        rows = db.scalars(select(ElementDefinition).where(ElementDefinition.tenant_id == source_tenant_id)).all()
        id_map: dict[int, int] = {}
        for row in rows:
            new_row = _copy_row(row, {
                "tenant_id": new_tenant_id,
                "configuration_json": remap_element_definition_config(
                    row.configuration_json, participant_map=participant_map, event_map=event_map,
                    list_definition_map=list_definition_map, list_entry_map=list_entry_map,
                    finance_account_map=finance_account_map,
                ),
            })
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        db.commit()
        return id_map

    def _clone_organization_details(self, db: Session, source_tenant_id: int, new_tenant_id: int) -> None:
        """Stammdaten der Organisation (1.15): Adresse, Kontakt, Bank/IBAN, UID, freier Text."""
        source = db.get(TenantOrganizationDetails, source_tenant_id)
        if source is not None:
            db.add(_copy_row(source, {"tenant_id": new_tenant_id}))
            db.flush()

    def _clone_document_brands(self, db: Session, source_tenant_id: int, new_tenant_id: int) -> None:
        """Document-Studio-Assets (Dateien werden kopiert) und Brand-Profile samt Revisionen.
        Tokens verweisen per public_id auf Assets und werden auf die neuen Assets umgeschrieben;
        die Zuordnungen merkt sich der Klon für Vorlagen und Komponenten."""
        asset_public_map: dict[str, str] = {}
        for asset in db.scalars(select(DocumentAsset).where(DocumentAsset.tenant_id == source_tenant_id)).all():
            target = validate_key(f"document_assets/tenant-{new_tenant_id}/{uuid4().hex}{safe_suffix(asset.storage_path, '')}")
            try:
                get_object_store().copy(db, MAIN, asset.storage_path, target)
            except ObjectNotFound:
                _logger.warning("tenant clone: source document asset missing at %s (new_tenant_id=%s)", asset.storage_path, new_tenant_id)
                continue
            new_asset = _copy_row(asset, {"tenant_id": new_tenant_id, "storage_path": target, "created_by": None})
            db.add(new_asset)
            db.flush()
            asset_public_map[str(asset.public_id).lower()] = str(new_asset.public_id)
        brand_map: dict[int, int] = {}
        brand_revision_map: dict[int, int] = {}
        for brand in db.scalars(select(DocumentBrand).where(DocumentBrand.tenant_id == source_tenant_id)).all():
            new_brand = _copy_row(brand, {"tenant_id": new_tenant_id, "created_by": None, "updated_by": None})
            db.add(new_brand)
            db.flush()
            brand_map[brand.id] = new_brand.id
            for revision in db.scalars(select(DocumentBrandRevision).where(DocumentBrandRevision.brand_id == brand.id)).all():
                new_revision = _copy_row(revision, {"brand_id": new_brand.id, "tokens_json": replace_public_ids(revision.tokens_json, asset_public_map), "created_by": None})
                db.add(new_revision)
                db.flush()
                brand_revision_map[revision.id] = new_revision.id
        db.commit()
        self._document_asset_public_map = asset_public_map
        self._document_brand_map = brand_map
        self._document_brand_revision_map = brand_revision_map

    def _clone_document_templates(
        self,
        db: Session,
        source_tenant_id: int,
        new_tenant_id: int,
        *,
        public_id_map: dict[str, str],
        protocol_template_map: dict[int, int],
    ) -> None:
        """Wiederverwendbare Komponenten, Mandantenvorlagen samt Revisionen und Zuweisungen.
        Referenzen im Layout (Assets, Komponenten, Listen, Konten, Protokollvorlagen …) werden
        per public_id auf die Kopien umgeschrieben; Systemvorlagen bleiben geteilt."""
        brand_map = getattr(self, "_document_brand_map", {})
        brand_revision_map = getattr(self, "_document_brand_revision_map", {})
        mapping = {**public_id_map, **getattr(self, "_document_asset_public_map", {})}
        for component in db.scalars(select(DocumentComponent).where(DocumentComponent.tenant_id == source_tenant_id)).all():
            new_component = _copy_row(component, {"tenant_id": new_tenant_id, "node_json": replace_public_ids(component.node_json, mapping), "created_by": None, "updated_by": None})
            db.add(new_component)
            db.flush()
            mapping[str(component.public_id).lower()] = str(new_component.public_id)
        template_map: dict[int, int] = {}
        for template in db.scalars(select(DocumentTemplate).where(DocumentTemplate.tenant_id == source_tenant_id)).all():
            new_template = _copy_row(template, {
                "tenant_id": new_tenant_id,
                "brand_id": brand_map.get(template.brand_id) if template.brand_id else None,
                "published_revision_id": None,
                # Herkunft aus Systemvorlagen bleibt (global), aus Mandantenvorlagen nicht
                "source_template_id": template.source_template_id if template.origin == "copy" else None,
                "source_revision_id": template.source_revision_id if template.origin == "copy" else None,
                "created_by": None,
                "updated_by": None,
            })
            db.add(new_template)
            db.flush()
            template_map[template.id] = new_template.id
            for revision in db.scalars(select(DocumentTemplateRevision).where(DocumentTemplateRevision.template_id == template.id)).all():
                new_revision = _copy_row(revision, {
                    "template_id": new_template.id,
                    "content_json": replace_public_ids(revision.content_json, mapping),
                    "brand_revision_id": brand_revision_map.get(revision.brand_revision_id) if revision.brand_revision_id else None,
                    "created_by": None,
                    "updated_by": None,
                    "published_by": None,
                })
                db.add(new_revision)
                db.flush()
                if template.published_revision_id == revision.id:
                    new_template.published_revision_id = new_revision.id
        for assignment in db.scalars(select(DocumentTemplateAssignment).where(DocumentTemplateAssignment.tenant_id == source_tenant_id)).all():
            document_template_id = assignment.document_template_id
            if document_template_id is not None and document_template_id in template_map:
                document_template_id = template_map[document_template_id]
            elif document_template_id is not None:
                target = db.get(DocumentTemplate, document_template_id)
                document_template_id = document_template_id if target is not None and target.tenant_id is None else None
            protocol_template_id = protocol_template_map.get(assignment.protocol_template_id) if assignment.protocol_template_id else None
            brand_id = brand_map.get(assignment.brand_id) if assignment.brand_id else None
            if (assignment.protocol_template_id and protocol_template_id is None) or (document_template_id is None and brand_id is None):
                continue
            db.add(DocumentTemplateAssignment(
                tenant_id=new_tenant_id,
                document_type=assignment.document_type,
                protocol_template_id=protocol_template_id,
                document_template_id=document_template_id,
                brand_id=brand_id,
            ))
        db.commit()

    def _clone_list_definitions(self, db: Session, source_tenant_id: int, new_tenant_id: int) -> dict[int, int]:
        """Listen samt Spalten. Spalten-Keys bleiben gleich (je Liste eindeutig, Migration 0186):
        Konfigurationen, Werte und Snapshots der Kopie zeigen damit ohne Umschreiben auf die
        richtigen Spalten. Die Rollen zeigen auf die neuen Spalten."""
        rows = db.scalars(select(ListDefinition).where(ListDefinition.tenant_id == source_tenant_id)).all()
        id_map: dict[int, int] = {}
        for row in rows:
            new_row = _copy_row(row, {"tenant_id": new_tenant_id, "label_column_id": None, "responsible_column_id": None, "columns": []})
            db.add(new_row)
            db.flush()
            column_map: dict[int, int] = {}
            for column in row.columns:
                new_column = _copy_row(column, {"list_definition_id": new_row.id})
                db.add(new_column)
                db.flush()
                column_map[column.id] = new_column.id
            new_row.label_column_id = column_map.get(row.label_column_id)
            new_row.responsible_column_id = column_map.get(row.responsible_column_id)
            id_map[row.id] = new_row.id
        db.commit()
        return id_map

    def _clone_list_profile(self, db: Session, new_tenant_id: int) -> None:
        """Profil aus Listen (1.17, P3): Profil-Felder und Funktions-Kennzeichen reisen mit der Liste
        (Spalten-Keys bleiben gleich). Das Journal wird nicht kopiert - der Klon ist eine neue
        Organisation: laufende Zuweisungen entstehen neu «seit unbekannt» (bzw. aus «Seit»). Fehlt der
        Quelle die Funktions-Liste, bekommt der Klon die leere System-Liste."""
        from app.services import list_profile_service

        for definition in db.scalars(
            select(ListDefinition).where(ListDefinition.tenant_id == new_tenant_id, ListDefinition.show_in_profile.is_(True))
        ).all():
            list_profile_service.sync_definition(db, definition, initial=True)
        list_profile_service.ensure_function_list(db, new_tenant_id)
        db.commit()

    def _clone_fine_tariff(self, db: Session, source_tenant_id: int, new_tenant_id: int, finance_account_map: dict[int, int]) -> None:
        tariff = db.get(FineTariff, source_tenant_id)
        if tariff is None:
            return
        db.add(FineTariff(
            tenant_id=new_tenant_id,
            account_id=finance_account_map.get(tariff.account_id) if tariff.account_id else None,
            amount_late=tariff.amount_late,
            amount_absent=tariff.amount_absent,
        ))
        db.commit()

    def _clone_finance_accounts(self, db: Session, source_tenant_id: int, new_tenant_id: int) -> dict[int, int]:
        from app.services import finance_book_service

        rows = db.scalars(select(FinanceAccount).where(FinanceAccount.tenant_id == source_tenant_id)).all()
        # FB (1730): die Kopie bekommt genau ein Standard-Buch; alle Konten liegen darin.
        book_id = finance_book_service.ensure_default(db, new_tenant_id).id
        id_map: dict[int, int] = {}
        for row in rows:
            new_row = _copy_row(row, {"tenant_id": new_tenant_id, "book_id": book_id})
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        db.commit()
        return id_map

    def _clone_templates(
        self,
        db: Session,
        source_tenant_id: int,
        new_tenant_id: int,
        *,
        cycle_config_map: dict[int, int],
        element_definition_map: dict[int, int],
        event_map: dict[int, int],
        participant_map: dict[int, int],
        list_definition_map: dict[int, int],
        list_entry_map: dict[int, int],
        finance_account_map: dict[int, int],
    ) -> tuple[dict[int, int], dict[int, int], dict[int, int]]:
        templates = db.scalars(select(Template).where(Template.tenant_id == source_tenant_id)).all()
        template_map: dict[int, int] = {}
        for row in templates:
            new_row = _copy_row(row, {
                "tenant_id": new_tenant_id,
                "next_event_id": event_map.get(row.next_event_id) if row.next_event_id else None,
                "last_event_id": event_map.get(row.last_event_id) if row.last_event_id else None,
                "cycle_config_id": cycle_config_map.get(row.cycle_config_id) if row.cycle_config_id else None,
                "fine_account_id": finance_account_map.get(row.fine_account_id) if row.fine_account_id else None,
                "default_reading_circle_id": self._mapped_circle(row.default_reading_circle_id),
                "default_invitation_circle_id": getattr(self, "_circle_map", {}).get(row.default_invitation_circle_id)
                if row.default_invitation_circle_id else None,
            })
            db.add(new_row)
            db.flush()
            template_map[row.id] = new_row.id
        db.commit()

        template_element_map: dict[int, int] = {}
        if template_map:
            elements = db.scalars(select(TemplateElement).where(TemplateElement.template_id.in_(template_map.keys()))).all()
            for row in elements:
                new_row = _copy_row(row, {
                    "template_id": template_map[row.template_id],
                    "element_definition_id": element_definition_map.get(row.element_definition_id, row.element_definition_id),
                    "configuration_json": remap_template_element_config(
                        row.configuration_json,
                        participant_map=participant_map,
                        list_definition_map=list_definition_map,
                        list_entry_map=list_entry_map,
                    ),
                })
                db.add(new_row)
                db.flush()
                template_element_map[row.id] = new_row.id
            db.commit()

        template_element_block_map: dict[int, int] = {}
        if template_element_map:
            blocks = db.scalars(
                select(TemplateElementBlock).where(TemplateElementBlock.template_element_id.in_(template_element_map.keys()))
            ).all()
            for row in blocks:
                new_row = _copy_row(row, {
                    "template_element_id": template_element_map[row.template_element_id],
                    "element_definition_id": element_definition_map.get(row.element_definition_id, row.element_definition_id),
                    "configuration_override_json": remap_block_configuration(
                        row.configuration_override_json,
                        participant_map=participant_map,
                        event_map=event_map,
                        list_definition_map=list_definition_map,
                        list_entry_map=list_entry_map,
                        finance_account_map=finance_account_map,
                        participant_public_ids=self._participant_public_ids,
                        event_public_ids=self._event_public_ids,
                    ),
                })
                db.add(new_row)
                db.flush()
                template_element_block_map[row.id] = new_row.id
            db.commit()

        return template_map, template_element_map, template_element_block_map

    # ── full-copy-only tables ────────────────────────────────────────────

    def _clone_group_entities(self, db: Session, source_tenant_id: int, new_tenant_id: int) -> dict[int, int]:
        rows = db.scalars(select(GroupEntity).where(GroupEntity.tenant_id == source_tenant_id)).all()
        id_map: dict[int, int] = {}
        for row in rows:
            new_row = _copy_row(row, {"tenant_id": new_tenant_id})
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        db.commit()
        return id_map

    def _clone_leaders(self, db: Session, source_tenant_id: int, new_tenant_id: int) -> None:
        rows = db.scalars(select(Leader).where(Leader.tenant_id == source_tenant_id)).all()
        for row in rows:
            db.add(_copy_row(row, {"tenant_id": new_tenant_id}))
        db.commit()

    def _clone_circles(self, db: Session, source_tenant_id: int, new_tenant_id: int, *, participant_map: dict[int, int]) -> dict[int, int]:
        """Kreise (1.15, K2) samt Mitgliedern. Rollen-Mitglieder nur für Standardrollen (gleicher
        system_key im neuen Mandanten; eigene Rollen werden nicht geklont), Personen über
        participant_map - was sich nicht abbilden lässt, fällt weg (der Kreis wird enger, nie
        weiter)."""
        circles = db.scalars(select(Circle).where(Circle.tenant_id == source_tenant_id).order_by(Circle.id)).all()
        if not circles:
            return {}
        source_roles = dict(db.execute(select(TenantRole.id, TenantRole.system_key).where(TenantRole.tenant_id == source_tenant_id)).all())
        target_roles = {
            key: role_id
            for role_id, key in db.execute(select(TenantRole.id, TenantRole.system_key).where(TenantRole.tenant_id == new_tenant_id))
            if key is not None
        }
        circle_map: dict[int, int] = {}
        # Quelle, Eintrag und eingefrorener Stand (1.16, L1) erst nach den Listen (_clone_circle_sources)
        later = {"source_id": None, "source_entry_id": None, "source_key": None, "frozen_from_id": None, "frozen_at": None, "member_hash": None}
        self._circle_rows = [
            {"id": row.id, "source_id": row.source_id, "source_entry_id": row.source_entry_id, "source_key": row.source_key,
             "frozen_from_id": row.frozen_from_id, "frozen_at": row.frozen_at, "member_hash": row.member_hash}
            for row in circles
        ]
        self._derived_circle_members: list[tuple[int, int, int]] = []
        for row in circles:
            # Eingefrorener Stand (L2) gleich als solcher (Name des Ursprungs, Ursprung kommt vorher)
            frozen = {"frozen_from_id": circle_map[row.frozen_from_id], "frozen_at": row.frozen_at} \
                if row.frozen_from_id in circle_map and row.frozen_at is not None else {}
            new_row = _copy_row(row, {"tenant_id": new_tenant_id, **later, **frozen})
            db.add(new_row)
            db.flush()
            circle_map[row.id] = new_row.id
        members = db.scalars(select(CircleMember).where(CircleMember.tenant_id == source_tenant_id).order_by(CircleMember.id)).all()
        for member in members:
            role_id = target_roles.get(source_roles.get(member.role_id)) if member.role_id is not None else None
            user_id = participant_map.get(member.user_id) if member.user_id is not None else None
            if role_id is None and user_id is None:
                continue
            db.add(CircleMember(tenant_id=new_tenant_id, circle_id=circle_map[member.circle_id], kind=member.kind, role_id=role_id, user_id=user_id,
                                frozen=bool(member.frozen) and user_id is not None))
            if member.source_id is not None and user_id is not None:
                self._derived_circle_members.append((member.source_id, circle_map[member.circle_id], user_id))
        db.commit()
        return circle_map

    def _clone_circle_sources(
        self, db: Session, source_tenant_id: int, new_tenant_id: int, *, list_definition_map: dict[int, int], list_entry_map: dict[int, int],
    ) -> None:
        """Kreise aus Listen (1.16, L1): Quellen über die geklonten Listen (Spalten-Keys bleiben gleich)
        und Mitglieder am Ziel neu rechnen."""
        from app.services import circle_source_service

        if not getattr(self, "_circle_rows", None):
            return
        circle_source_service.restore_sources(
            db, new_tenant_id, circle_source_service.export_rows(db, source_tenant_id), list_map=list_definition_map,
            entry_map=list_entry_map, circle_rows=self._circle_rows, circle_map=getattr(self, "_circle_map", {}),
            derived_members=getattr(self, "_derived_circle_members", []),
        )
        # Hash der festen Personen über die neuen IDs (Wiederverwendung gleicher Stände, L2)
        from app.services import circle_freeze

        circle_freeze.rehash_tenant(db, new_tenant_id)
        db.commit()

    def _mapped_circle(self, circle_id: int | None) -> int | None:
        """Kreis im neuen Mandanten. Ein Lesekreis ohne Gegenstück darf nie zu «kein Kreis» (= weiter
        lesbar) werden - dann bricht das Klonen ab."""
        if circle_id is None:
            return None
        mapped = getattr(self, "_circle_map", {}).get(circle_id)
        if mapped is None:
            raise ValueError("Reading circle could not be cloned")
        return mapped

    def _clone_participants(self, db: Session, source_tenant_id: int, new_tenant_id: int) -> dict[int, int]:
        rows = db.scalars(select(Participant).where(Participant.tenant_id == source_tenant_id)).all()
        id_map: dict[int, int] = {}
        for row in rows:
            new_row = _copy_row(row, {"tenant_id": new_tenant_id, "login_enabled": False, "password_hash": None, "external_identity_json": {}, "fine_tariff_group_id": None})
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        db.commit()
        self._clone_person_contacts(db, source_tenant_id, new_tenant_id, participant_map=id_map)
        self._clone_business_partners(db, source_tenant_id, new_tenant_id, participant_map=id_map)
        return id_map

    def _clone_business_partners(self, db: Session, source_tenant_id: int, new_tenant_id: int, *, participant_map: dict[int, int]) -> None:
        """Geschäftspartner (1.19 GP1) mit Rollen und Nummer; ohne Verknüpfungen zu externen Quellen
        (die Verbindungen reisen nicht mit). Mitglieds-Partner zeigen auf das geklonte Mitglied."""
        from app.models.partner_entities import BusinessPartner, BusinessPartnerRole

        partner_map: dict[int, int] = {}
        for row in db.scalars(select(BusinessPartner).where(BusinessPartner.tenant_id == source_tenant_id).order_by(BusinessPartner.id)).all():
            member = participant_map.get(row.member_user_id) if row.member_user_id is not None else None
            if row.member_user_id is not None and member is None:
                continue
            new_row = _copy_row(row, {"tenant_id": new_tenant_id, "member_user_id": member, "lock_version": 1})
            db.add(new_row)
            db.flush()
            partner_map[row.id] = new_row.id
        self._partner_map = partner_map
        for role in db.scalars(select(BusinessPartnerRole).where(BusinessPartnerRole.tenant_id == source_tenant_id)).all():
            if role.partner_id in partner_map:
                db.add(BusinessPartnerRole(tenant_id=new_tenant_id, partner_id=partner_map[role.partner_id], role=role.role))
        db.flush()
        # Zahler-Zuordnungen (1.19 GP4): auf geklonte Mitglieder und Partner umgehängt
        from app.models.partner_entities import PartnerPayerLink

        for link in db.scalars(select(PartnerPayerLink).where(PartnerPayerLink.tenant_id == source_tenant_id).order_by(PartnerPayerLink.id)).all():
            member = participant_map.get(link.member_user_id) if link.member_user_id is not None else None
            if link.partner_id not in partner_map or (link.member_user_id is not None and member is None):
                continue
            db.add(_copy_row(link, {
                "tenant_id": new_tenant_id, "member_user_id": member, "partner_id": partner_map[link.partner_id],
                "confirmed_by": participant_map.get(link.confirmed_by) if link.confirmed_by else None,
                "created_by": None, "updated_by": None, "lock_version": 1,
            }))
        db.flush()
        # Kundenakte (1.19 P5): Ansprechpersonen und Notizen an die geklonten Partner; Zeitpunkte bleiben,
        # Verfasser nur, wenn er mitgeklont wurde. «Nicht mehr vorschlagen» nicht (HMAC über den Mandanten).
        from app.models.partner_entities import PartnerContact, PartnerNote

        for contact in db.scalars(select(PartnerContact).where(PartnerContact.tenant_id == source_tenant_id).order_by(PartnerContact.id)).all():
            if contact.partner_id in partner_map:
                db.add(_copy_row(contact, {"tenant_id": new_tenant_id, "partner_id": partner_map[contact.partner_id],
                                           "created_at": contact.created_at, "lock_version": 1}))
        for note in db.scalars(select(PartnerNote).where(PartnerNote.tenant_id == source_tenant_id).order_by(PartnerNote.id)).all():
            if note.partner_id in partner_map:
                db.add(_copy_row(note, {"tenant_id": new_tenant_id, "partner_id": partner_map[note.partner_id], "created_at": note.created_at,
                                        "created_by": participant_map.get(note.created_by) if note.created_by else None}))
        db.commit()

    def _clone_project_types(self, db: Session, source_tenant_id: int, new_tenant_id: int) -> dict[int, int]:
        """Projektarten (1.19 P1). Die mitgelieferten legt der Mandanten-Trigger schon an: sie übernehmen die
        Einstellungen des Originals; eigene Arten werden kopiert. Standard-Kreis nur mit Gegenstück."""
        from app.models.project_entities import ProjectType

        existing = {row.system_key: row for row in db.scalars(select(ProjectType).where(ProjectType.tenant_id == new_tenant_id))
                    if row.system_key is not None}
        type_map: dict[int, int] = {}
        for row in db.scalars(select(ProjectType).where(ProjectType.tenant_id == source_tenant_id).order_by(ProjectType.id)).all():
            settings_values = {
                "name": row.name, "term": row.term, "tabs": list(row.tabs or []), "time_enabled": row.time_enabled,
                "approval_required": row.approval_required, "project_required_for_time": row.project_required_for_time,
                # Ohne Gegenstück abbrechen: neue Projekte der Art wären sonst ohne Kreis (Security-Review P1 L3)
                "default_circle_id": self._mapped_circle(row.default_circle_id),
                "sort_index": row.sort_index, "archived_at": row.archived_at,
            }
            target = existing.get(row.system_key) if row.system_key is not None else None
            if target is None:
                target = _copy_row(row, {"tenant_id": new_tenant_id, "lock_version": 1, **settings_values})
                db.add(target)
            else:
                for key, value in settings_values.items():
                    setattr(target, key, value)
            db.flush()
            type_map[row.id] = target.id
        db.commit()
        return type_map

    def _clone_projects(self, db: Session, source_tenant_id: int, new_tenant_id: int, *, participant_map: dict[int, int],
                        type_map: dict[int, int]) -> None:
        """Projekte (1.19 P1) mit Nummer; Leitung/Stellvertretung nur mit geklonter Person, Partner nur mit
        geklontem Partner. Ein Projekt mit Kreis ohne Gegenstück bricht ab (sonst sähen es alle)."""
        from app.models.project_entities import Project

        project_map = _PROJECT_MAP.get()
        partners = getattr(self, "_partner_map", {})
        for row in db.scalars(select(Project).where(Project.tenant_id == source_tenant_id).order_by(Project.id)).all():
            new_row = _copy_row(row, {
                "tenant_id": new_tenant_id, "project_type_id": type_map[row.project_type_id], "lock_version": 1,
                "leader_user_id": participant_map.get(row.leader_user_id) if row.leader_user_id else None,
                "deputy_user_id": participant_map.get(row.deputy_user_id) if row.deputy_user_id else None,
                "partner_id": partners.get(row.partner_id) if row.partner_id else None,
                "circle_id": self._mapped_circle(row.circle_id),
            })
            db.add(new_row)
            db.flush()
            if project_map is not None:
                project_map[row.id] = new_row.id
        db.commit()

    def _clone_time(self, db: Session, source_tenant_id: int, new_tenant_id: int, *, participant_map: dict[int, int] | None) -> None:
        """Zeiterfassung (1.19 P6). Ohne ``participant_map`` (Struktur-Klon): Rundung, Tätigkeiten und Grundsätze.
        Voller Klon zusätzlich Projekt-/Partner-Sätze (nur mit geklontem Gegenstück), Einträge (Person nur mit
        geklonter Person, sonst bleibt der Namens-Snapshot) und danach die Monatssperren (der Guard verbietet
        Einträge in gesperrten Monaten)."""
        from app.models.time_entities import ActivityRate, ActivityType, TimeEntry, TimePeriodLock, TimeSettings

        settings_row = db.get(TimeSettings, source_tenant_id)
        if settings_row is not None and settings_row.tenant_id == source_tenant_id:
            db.add(TimeSettings(tenant_id=new_tenant_id, rounding_unit=settings_row.rounding_unit,
                                text_required=settings_row.text_required, week_reminder=settings_row.week_reminder))
        activity_map: dict[int, int] = {}
        for row in db.scalars(select(ActivityType).where(ActivityType.tenant_id == source_tenant_id).order_by(ActivityType.id)).all():
            # Kontenplan wird nicht geklont: Ertragskonto leer = Konto der Verrechnung (Migration 2460)
            new_row = _copy_row(row, {"tenant_id": new_tenant_id, "lock_version": 1, "created_by": None, "updated_by": None,
                                      "income_account_id": None})
            db.add(new_row)
            db.flush()
            activity_map[row.id] = new_row.id
        full = participant_map is not None
        projects = _PROJECT_MAP.get() or {}
        partners = getattr(self, "_partner_map", {})
        for row in db.scalars(select(ActivityRate).where(ActivityRate.tenant_id == source_tenant_id).order_by(ActivityRate.id)).all():
            if (row.project_id or row.partner_id) and not full:
                continue
            project_id = projects.get(row.project_id) if row.project_id else None
            partner_id = partners.get(row.partner_id) if row.partner_id else None
            if (row.project_id and project_id is None) or (row.partner_id and partner_id is None):
                continue
            db.add(ActivityRate(tenant_id=new_tenant_id, activity_type_id=activity_map[row.activity_type_id], project_id=project_id,
                                partner_id=partner_id, valid_from=row.valid_from, rate_rappen=row.rate_rappen))
        db.flush()
        if full:
            people = participant_map or {}
            from app.models.project_entities import Project

            closed = set(db.scalars(select(Project.id).where(Project.tenant_id == source_tenant_id, Project.status == "closed")))
            for row in db.scalars(select(TimeEntry).where(TimeEntry.tenant_id == source_tenant_id).order_by(TimeEntry.id)).all():
                project_id = projects.get(row.project_id)
                if project_id is None:
                    continue
                if row.project_id in closed and row.status in ("draft", "submitted", "rejected"):
                    # Offene Zeit an einem abgeschlossenen Projekt (nur vor dem Fix 2450 möglich) nimmt die Datenbank
                    # nicht an: nicht klonen, statt den ganzen Klon abzubrechen
                    continue
                billed = row.status == "billed"
                db.add(_copy_row(row, {
                    # Rechnungen werden nicht geklont (1.19 P8): verrechnete Zeit als freigegeben und nicht verrechenbar
                    **({"status": "approved", "billed_at": None, "billable": False} if billed else {}),
                    "tenant_id": new_tenant_id, "project_id": project_id, "activity_type_id": activity_map[row.activity_type_id],
                    "person_user_id": people.get(row.person_user_id) if row.person_user_id else None,
                    "entered_by": people.get(row.entered_by) if row.entered_by else None,
                    "submitted_by": people.get(row.submitted_by) if row.submitted_by else None,
                    "decided_by": people.get(row.decided_by) if row.decided_by else None,
                    "corrected_by": people.get(row.corrected_by) if row.corrected_by else None, "lock_version": 1,
                }))
            db.flush()
            from app.models.billing_entities import ProjectCharge

            for row in db.scalars(select(ProjectCharge).where(ProjectCharge.tenant_id == source_tenant_id).order_by(ProjectCharge.id)).all():
                project_id = projects.get(row.project_id)
                if project_id is None:
                    continue
                db.add(_copy_row(row, {"tenant_id": new_tenant_id, "project_id": project_id, "billed_at": None,
                                       "billable": row.billable and row.billed_at is None, "lock_version": 1,
                                       "created_by": people.get(row.created_by) if row.created_by else None,
                                       "updated_by": people.get(row.updated_by) if row.updated_by else None}))
            db.flush()
            for row in db.scalars(select(TimePeriodLock).where(TimePeriodLock.tenant_id == source_tenant_id)).all():
                db.add(TimePeriodLock(tenant_id=new_tenant_id, month=row.month,
                                      locked_by=people.get(row.locked_by) if row.locked_by else None))
        db.commit()

    def _clone_person_contacts(self, db: Session, source_tenant_id: int, new_tenant_id: int, *, participant_map: dict[int, int]) -> None:
        """Kontaktdaten (1.17): nur der aktuelle Stand, nie der Verlauf mit alten Werten (der Klon ist
        eine neue Organisation, kein Umzug; Übername reist mit app_user)."""
        from app.models import PersonContact

        for row in db.scalars(select(PersonContact).where(PersonContact.tenant_id == source_tenant_id)).all():
            new_user_id = participant_map.get(row.user_id)
            if new_user_id is None:
                continue
            db.add(_copy_row(row, {"tenant_id": new_tenant_id, "user_id": new_user_id, "updated_by": None}))
        db.commit()

    def _clone_events(
        self, db: Session, source_tenant_id: int, new_tenant_id: int, *, group_map: dict[int, int], participant_map: dict[int, int]
    ) -> dict[int, int]:
        rows = db.scalars(select(Event).where(Event.tenant_id == source_tenant_id)).all()
        id_map: dict[int, int] = {}

        def remap_ids(ids: list[int] | None) -> list[int] | None:
            if not ids:
                return ids
            return [participant_map.get(i, i) for i in ids]

        for row in rows:
            new_row = _copy_row(row, {
                "tenant_id": new_tenant_id,
                "group_id": group_map.get(row.group_id) if row.group_id else None,
                "organizer_ids": remap_ids(row.organizer_ids),
                "leadership_ids": remap_ids(row.leadership_ids),
                "participant_ids": remap_ids(row.participant_ids),
                "spezial1_ids": remap_ids(row.spezial1_ids),
                "spezial2_ids": remap_ids(row.spezial2_ids),
                "spezial3_ids": remap_ids(row.spezial3_ids),
                # Anwesenheit (1.16): Einladungskreis im neuen Mandanten (ohne Gegenstück: Vorgabe)
                "invitation_circle_id": getattr(self, "_circle_map", {}).get(row.invitation_circle_id) if row.invitation_circle_id else None,
                "attendance_closed_by": participant_map.get(row.attendance_closed_by) if row.attendance_closed_by else None,
                # Herkunft (1.17) zeigte auf ein Protokoll des Quell-Mandanten: im Klon leer
                "origin_protocol_id": None,
                # Import-Stapel (1.19 I1) gehören zum Quell-Mandanten
                "import_batch_id": None,
            })
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        db.commit()
        self._clone_event_attendance(db, event_map=id_map, participant_map=participant_map)
        return id_map

    def _clone_event_attendance(self, db: Session, *, event_map: dict[int, int], participant_map: dict[int, int]) -> None:
        """Anwesenheit pro Termin (1.16): Zeilen mit Rückmeldung und Status. Abmeldegründe (Notizen
        mit möglichen Gesundheitsangaben) werden bewusst nicht kopiert."""
        if not event_map:
            return
        rows = db.scalars(select(EventAttendance).where(EventAttendance.event_id.in_(event_map.keys())).order_by(EventAttendance.id)).all()
        for row in rows:
            new_event_id = event_map.get(row.event_id)
            if new_event_id is None:
                continue
            db.add(_copy_row(row, {
                "tenant_id": db.scalar(select(Event.tenant_id).where(Event.id == new_event_id)),
                "event_id": new_event_id,
                "participant_id": participant_map.get(row.participant_id) if row.participant_id else None,
                "rsvp_by": participant_map.get(row.rsvp_by) if row.rsvp_by else None,
                "status_by": participant_map.get(row.status_by) if row.status_by else None,
            }))
        db.commit()

    def _clone_event_cycles(self, db: Session, *, event_map: dict[int, int], cycle_config_map: dict[int, int]) -> None:
        if not event_map:
            return
        rows = db.scalars(select(EventCycle).where(EventCycle.event_id.in_(event_map.keys()))).all()
        for row in rows:
            new_event_id = event_map.get(row.event_id)
            new_cycle_config_id = cycle_config_map.get(row.cycle_config_id)
            if new_event_id is None or new_cycle_config_id is None:
                continue
            db.add(EventCycle(event_id=new_event_id, cycle_config_id=new_cycle_config_id, cycle_year=row.cycle_year))
        db.commit()

    def _clone_template_participants(self, db: Session, *, template_map: dict[int, int], participant_map: dict[int, int]) -> None:
        if not template_map:
            return
        rows = db.scalars(select(TemplateParticipant).where(TemplateParticipant.template_id.in_(template_map.keys()))).all()
        for row in rows:
            new_template_id = template_map.get(row.template_id)
            new_participant_id = participant_map.get(row.participant_id)
            if new_template_id is None or new_participant_id is None:
                continue
            db.add(TemplateParticipant(
                template_id=new_template_id,
                participant_id=new_participant_id,
                exclude_from_attendance=row.exclude_from_attendance,
            ))
        db.commit()

    def _clone_list_entries(
        self, db: Session, *, list_definition_map: dict[int, int], participant_map: dict[int, int], event_map: dict[int, int]
    ) -> dict[int, int]:
        if not list_definition_map:
            return {}
        new_definitions = {new_id: db.get(ListDefinition, new_id) for new_id in list_definition_map.values()}
        rows = db.scalars(select(ListEntry).where(ListEntry.list_definition_id.in_(list_definition_map.keys()))).all()
        id_map: dict[int, int] = {}
        for row in rows:
            new_definition_id = list_definition_map.get(row.list_definition_id)
            if new_definition_id is None:
                continue
            definition = new_definitions.get(new_definition_id)
            types = {column.key: column.value_type for column in (definition.columns if definition else [])}
            configs = {column.key: dict(column.config_json or {}) for column in (definition.columns if definition else [])}
            values = {
                key: remap_list_value(types.get(key), value, participant_map, event_map, config=configs.get(key))
                for key, value in (row.values_json or {}).items() if key in types and isinstance(value, dict)
            }
            new_row = _copy_row(row, {
                "list_definition_id": new_definition_id,
                "values_json": {key: value for key, value in values.items() if value},
            })
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        db.commit()
        return id_map

    def _clone_submission_assignments(
        self,
        db: Session,
        source_tenant_id: int,
        new_tenant_id: int,
        *,
        list_definition_map: dict[int, int],
        cycle_config_map: dict[int, int],
    ) -> dict[int, int]:
        rows = db.scalars(select(SubmissionAssignment).where(SubmissionAssignment.tenant_id == source_tenant_id)).all()
        id_map: dict[int, int] = {}
        for row in rows:
            new_row = _copy_row(row, {
                "tenant_id": new_tenant_id,
                "list_definition_id": list_definition_map.get(row.list_definition_id) if row.list_definition_id else None,
                "cycle_config_id": cycle_config_map.get(row.cycle_config_id) if row.cycle_config_id else None,
            })
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        db.commit()
        return id_map

    def _clone_submission_links(
        self, db: Session, source_tenant_id: int, new_tenant_id: int, *, submission_assignment_map: dict[int, int]
    ) -> None:
        """Same link names/default flag/Abgabe assignment as the source, but always with FRESH
        tokens - a token is the credential for the source tenant's Abgabebox and must never
        grant access to the clone's."""
        source_links = db.scalars(
            select(SubmissionLink).where(SubmissionLink.tenant_id == source_tenant_id).order_by(SubmissionLink.id)
        ).all()
        new_assignment_ids = list(submission_assignment_map.values())
        if not source_links:
            submission_link_service.attach_assignments(
                db, submission_link_service.create_default_link(db, new_tenant_id, commit=False), new_assignment_ids
            )
            db.commit()
            return
        new_links: dict[int, SubmissionLink] = {}
        for link in source_links:
            new_link = SubmissionLink(
                tenant_id=new_tenant_id, name=link.name, is_default=link.is_default, token=submission_link_service.generate_token(),
                expires_at=link.expires_at,  # eine gesetzte Frist wandert mit, nie still «unbefristet»
            )
            db.add(new_link)
            db.flush()
            new_links[link.id] = new_link
        rows = (
            db.execute(
                select(submission_assignment_link_table).where(
                    submission_assignment_link_table.c.assignment_id.in_(submission_assignment_map.keys())
                )
            ).all()
            if submission_assignment_map
            else []
        )
        for assignment_id, link_id in rows:
            submission_link_service.attach_assignments(
                db, new_links[link_id], [submission_assignment_map[assignment_id]]
            )
        db.commit()

    def _clone_submission_manual_elements(
        self, db: Session, source_tenant_id: int, new_tenant_id: int, *,
        submission_assignment_map: dict[int, int], participant_map: dict[int, int],
    ) -> dict[int, int]:
        """Elemente der Einzelabgaben (0198); Verantwortliche nur über die Personen-Zuordnung des Klons."""
        rows = db.scalars(
            select(SubmissionManualElement).where(SubmissionManualElement.tenant_id == source_tenant_id).order_by(SubmissionManualElement.id)
        ).all()
        id_map: dict[int, int] = {}
        for row in rows:
            new_assignment_id = submission_assignment_map.get(row.assignment_id)
            if new_assignment_id is None:
                continue
            new_row = _copy_row(row, {
                "tenant_id": new_tenant_id,
                "assignment_id": new_assignment_id,
                "responsible_participant_ids": [
                    participant_map[int(pid)] for pid in (row.responsible_participant_ids or []) if int(pid) in participant_map
                ],
            })
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        db.commit()
        return id_map

    def _clone_submission_uploads(
        self, db: Session, *, submission_assignment_map: dict[int, int], event_map: dict[int, int], list_entry_map: dict[int, int],
        manual_element_map: dict[int, int] | None = None,
    ) -> dict[int, int]:
        manual_element_map = manual_element_map or {}
        if not submission_assignment_map:
            return {}
        rows = db.scalars(select(SubmissionUpload).where(SubmissionUpload.assignment_id.in_(submission_assignment_map.keys()))).all()
        id_map: dict[int, int] = {}
        for row in rows:
            new_assignment_id = submission_assignment_map.get(row.assignment_id)
            if new_assignment_id is None:
                continue
            new_event_id = event_map.get(row.event_id) if row.event_id else None
            new_list_entry_id = list_entry_map.get(row.list_entry_id) if row.list_entry_id else None
            if row.event_id and new_event_id is None:
                continue
            if row.list_entry_id and new_list_entry_id is None:
                continue
            new_manual_element_id = manual_element_map.get(row.manual_element_id) if row.manual_element_id else None
            if row.manual_element_id and new_manual_element_id is None:
                continue
            new_row = _copy_row(row, {
                "assignment_id": new_assignment_id,
                "event_id": new_event_id,
                "list_entry_id": new_list_entry_id,
                "manual_element_id": new_manual_element_id,
            })
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        db.commit()
        return id_map

    def _clone_submission_upload_logs(self, db: Session, *, submission_assignment_map: dict[int, int]) -> None:
        if not submission_assignment_map:
            return
        rows = db.scalars(select(SubmissionUploadLog).where(SubmissionUploadLog.assignment_id.in_(submission_assignment_map.keys()))).all()
        for row in rows:
            new_assignment_id = submission_assignment_map.get(row.assignment_id)
            if new_assignment_id is None:
                continue
            db.add(_copy_row(row, {
                "assignment_id": new_assignment_id,
                "element_ref": replace_public_ids(row.element_ref, self._element_ref_public_ids),
            }))
        db.commit()

    @staticmethod
    def _public_id_map(db: Session, model: type, id_map: dict[int, int]) -> dict[str, str]:
        """old public_id -> new public_id for every row cloned through `id_map`."""
        if not id_map:
            return {}
        old_ids, new_ids = list(id_map.keys()), list(id_map.values())
        old_public = dict(db.execute(select(model.id, model.public_id).where(model.id.in_(old_ids))).all())
        new_public = dict(db.execute(select(model.id, model.public_id).where(model.id.in_(new_ids))).all())
        return {
            str(old_public[old_id]).lower(): str(new_public[new_id])
            for old_id, new_id in id_map.items()
            if old_id in old_public and new_id in new_public
        }

    def _clone_stored_files(self, db: Session, source_tenant_id: int, new_tenant_id: int) -> dict[int, int]:
        # Videos (0337): Abspielkopien/Vorschauen nicht kopieren - der media-worker erzeugt sie im Klon neu
        video_assets = db.scalars(select(VideoAsset).where(VideoAsset.tenant_id == source_tenant_id)).all()
        companions = {file_id for asset in video_assets for file_id in (asset.playback_stored_file_id, asset.preview_stored_file_id) if file_id}
        rows = [row for row in db.scalars(select(StoredFile).where(StoredFile.tenant_id == source_tenant_id)).all() if row.id not in companions]
        if not rows:
            return {}
        source_ids = [row.id for row in rows]
        abgabebox_ids = set(
            db.scalars(select(SubmissionUploadFile.stored_file_id).where(SubmissionUploadFile.stored_file_id.in_(source_ids))).all()
        )
        id_map: dict[int, int] = {}
        for row in rows:
            namespace = ABGABEBOX if row.id in abgabebox_ids else MAIN
            new_storage_path = self._clone_stored_file_content(db, row.storage_path, namespace=namespace, new_tenant_id=new_tenant_id)
            # Eigene Vorschau statt der der Quelle (Audit MAIN-BE-003): sonst teilen sich Quelle und
            # Klon "<quell_id>.jpg", und Löschen im Klon entfernt das Thumbnail der Quelle.
            new_row = _copy_row(row, {
                "tenant_id": new_tenant_id, "storage_path": new_storage_path, "thumbnail_path": None,
                # Upload-Verlauf und Kamera-Kürzel gehören zum Quellmandanten (Verlauf wird nicht
                # kopiert; das Kürzel ist ein Hash mit dem Schlüssel des Quellmandanten, E-13)
                "upload_job_id": None, "camera_serial_key": None,
                # Kontext nicht übernehmen (context_id ist eine ID des Quellmandanten): Start als
                # «ablage», die Trigger der Verknüpfungstabellen setzen ihn beim Kopieren der
                # Verknüpfungen im Klon neu (Migration 0189).
                "context_type": "ablage", "context_id": None,
            })
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        for asset in video_assets:
            if asset.stored_file_id in id_map:
                db.add(VideoAsset(
                    tenant_id=new_tenant_id, stored_file_id=id_map[asset.stored_file_id], state="pending",
                    duration_ms=asset.duration_ms, container=asset.container, video_codec=asset.video_codec,
                    video_profile=asset.video_profile, pix_fmt=asset.pix_fmt, audio_codec=asset.audio_codec,
                    has_audio=asset.has_audio, rotation=asset.rotation, frame_rate=asset.frame_rate,
                    has_telemetry=asset.has_telemetry, copies_allowed=asset.copies_allowed, meta_regions=dict(asset.meta_regions or {}),
                ))
        db.commit()
        return id_map

    def _clone_submission_upload_files(
        self, db: Session, *, submission_upload_map: dict[int, int], stored_file_map: dict[int, int]
    ) -> None:
        if not submission_upload_map:
            return
        rows = db.scalars(select(SubmissionUploadFile).where(SubmissionUploadFile.upload_id.in_(submission_upload_map.keys()))).all()
        for row in rows:
            new_upload_id = submission_upload_map.get(row.upload_id)
            new_stored_file_id = stored_file_map.get(row.stored_file_id)
            if new_upload_id is None or new_stored_file_id is None:
                continue
            db.add(_copy_row(row, {"upload_id": new_upload_id, "stored_file_id": new_stored_file_id}))
        db.commit()

    def _clone_protocols(
        self,
        db: Session,
        source_tenant_id: int,
        new_tenant_id: int,
        *,
        template_map: dict[int, int],
        event_map: dict[int, int],
    ) -> dict[int, int]:
        rows = db.scalars(select(Protocol).where(Protocol.tenant_id == source_tenant_id)).all()
        id_map: dict[int, int] = {}
        for row in rows:
            new_template_id = template_map.get(row.template_id)
            if new_template_id is None:
                continue
            new_row = _copy_row(row, {
                "tenant_id": new_tenant_id,
                "template_id": new_template_id,
                "event_id": event_map.get(row.event_id) if row.event_id else None,
                # Die Todo-Momentaufnahme referenziert Block-IDs des Quellmandanten - sie wird
                # nach dem Klonen der Blöcke und Todos umgeschrieben (_clone_todo_snapshots).
                "todos_snapshot_json": None,
                "reading_circle_id": self._mapped_circle(row.reading_circle_id),
            })
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        # Der Trigger trg_protocol_default_reading_circle setzt bei NULL den Standard der Vorlage -
        # ein Protokoll ohne Lesekreis bleibt in der Kopie ohne Lesekreis (wie im Original)
        without = [id_map[row.id] for row in rows if row.id in id_map and row.reading_circle_id is None]
        if without:
            db.execute(update(Protocol).where(Protocol.id.in_(without), Protocol.tenant_id == new_tenant_id).values(reading_circle_id=None))
        db.commit()
        return id_map

    def _clone_protocol_elements(
        self, db: Session, *, protocol_map: dict[int, int], template_element_map: dict[int, int],
        participant_map: dict[int, int], list_definition_map: dict[int, int], list_entry_map: dict[int, int],
    ) -> dict[int, int]:
        if not protocol_map:
            return {}
        rows = db.scalars(select(ProtocolElement).where(ProtocolElement.protocol_id.in_(protocol_map.keys()))).all()
        id_map: dict[int, int] = {}
        for row in rows:
            new_protocol_id = protocol_map.get(row.protocol_id)
            if new_protocol_id is None:
                continue
            new_row = _copy_row(row, {
                "protocol_id": new_protocol_id,
                "template_element_id": template_element_map.get(row.template_element_id) if row.template_element_id else None,
                "responsible_assignments_snapshot": remap_responsible_assignments(
                    row.responsible_assignments_snapshot, participant_map=participant_map,
                    list_definition_map=list_definition_map, list_entry_map=list_entry_map,
                ),
            })
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        db.commit()
        return id_map

    def _clone_protocol_element_blocks(
        self,
        db: Session,
        *,
        protocol_element_map: dict[int, int],
        template_element_block_map: dict[int, int],
        element_definition_map: dict[int, int],
        participant_map: dict[int, int],
        event_map: dict[int, int],
        list_definition_map: dict[int, int],
        list_entry_map: dict[int, int],
        finance_account_map: dict[int, int],
    ) -> dict[int, int]:
        if not protocol_element_map:
            return {}
        rows = db.scalars(
            select(ProtocolElementBlock).where(ProtocolElementBlock.protocol_element_id.in_(protocol_element_map.keys()))
        ).all()
        id_map: dict[int, int] = {}
        for row in rows:
            new_protocol_element_id = protocol_element_map.get(row.protocol_element_id)
            if new_protocol_element_id is None:
                continue
            new_row = _copy_row(row, {
                "protocol_element_id": new_protocol_element_id,
                "template_element_block_id": template_element_block_map.get(row.template_element_block_id) if row.template_element_block_id else None,
                "element_definition_id": element_definition_map.get(row.element_definition_id) if row.element_definition_id else None,
                "configuration_snapshot_json": remap_block_configuration(
                    row.configuration_snapshot_json, participant_map=participant_map,
                    event_map=event_map, list_definition_map=list_definition_map, list_entry_map=list_entry_map,
                    finance_account_map=finance_account_map,
                    participant_public_ids=self._participant_public_ids, event_public_ids=self._event_public_ids,
                ),
            })
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        db.commit()
        return id_map

    def _clone_protocol_texts(self, db: Session, *, protocol_element_block_map: dict[int, int]) -> None:
        if not protocol_element_block_map:
            return
        rows = db.scalars(select(ProtocolText).where(ProtocolText.protocol_element_block_id.in_(protocol_element_block_map.keys()))).all()
        for row in rows:
            new_block_id = protocol_element_block_map.get(row.protocol_element_block_id)
            if new_block_id is None:
                continue
            db.add(_copy_row(row, {"protocol_element_block_id": new_block_id}))
        db.commit()

    def _clone_protocol_display_snapshots(self, db: Session, *, protocol_element_block_map: dict[int, int]) -> None:
        if not protocol_element_block_map:
            return
        rows = db.scalars(
            select(ProtocolDisplaySnapshot).where(ProtocolDisplaySnapshot.protocol_element_block_id.in_(protocol_element_block_map.keys()))
        ).all()
        for row in rows:
            new_block_id = protocol_element_block_map.get(row.protocol_element_block_id)
            if new_block_id is None:
                continue
            db.add(_copy_row(row, {"protocol_element_block_id": new_block_id}))
        db.commit()

    def _clone_protocol_images(self, db: Session, *, protocol_element_block_map: dict[int, int], stored_file_map: dict[int, int]) -> None:
        if not protocol_element_block_map:
            return
        rows = db.scalars(select(ProtocolImage).where(ProtocolImage.protocol_element_block_id.in_(protocol_element_block_map.keys()))).all()
        for row in rows:
            new_block_id = protocol_element_block_map.get(row.protocol_element_block_id)
            new_stored_file_id = stored_file_map.get(row.stored_file_id)
            if new_block_id is None or new_stored_file_id is None:
                continue
            db.add(_copy_row(row, {"protocol_element_block_id": new_block_id, "stored_file_id": new_stored_file_id}))
        db.commit()

    def _clone_finance_receipts(
        self, db: Session, *, source_tenant_id: int, new_tenant_id: int,
        finance_transaction_map: dict[int, int], stored_file_map: dict[int, int],
    ) -> None:
        """Belege an Buchungen (1.16): Verknüpfung auf die kopierte Buchung und Datei."""
        for row in db.scalars(select(FinanceReceipt).where(FinanceReceipt.tenant_id == source_tenant_id)).all():
            transaction_id = finance_transaction_map.get(row.transaction_id)
            stored_file_id = stored_file_map.get(row.stored_file_id)
            if transaction_id is None or stored_file_id is None:
                continue
            db.add(FinanceReceipt(tenant_id=new_tenant_id, transaction_id=transaction_id, stored_file_id=stored_file_id, created_by=None))
        db.commit()

    def _clone_finance_transactions(
        self, db: Session, *, finance_account_map: dict[int, int], protocol_map: dict[int, int],
        source_tenant_id: int, new_tenant_id: int, event_map: dict[int, int] | None = None,
    ) -> dict[int, int]:
        if not finance_account_map:
            return {}
        from app.services import finance_book_service

        # Kategorien (Hauptbuch 1.13) gehören dem Buch: in die Kopie übernehmen und umschlüsseln.
        # Das Hauptbuch der Kopie entsteht per Trigger aus den kopierten Buchungen; Geschäftsjahre
        # legt die Kopie bei Bedarf neu (offen) an. FB (1730): alles ins Standard-Buch der Kopie.
        source_book_id = finance_book_service.ensure_default(db, source_tenant_id).id
        target_book_id = finance_book_service.ensure_default(db, new_tenant_id).id
        category_map = ledger_service.category_map_for_copy(db, source_book_id, target_book_id)
        rows = db.scalars(
            select(FinanceTransaction).where(FinanceTransaction.account_id.in_(finance_account_map.keys())).order_by(FinanceTransaction.id)
        ).all()
        id_map: dict[int, int] = {}
        for row in rows:
            new_account_id = finance_account_map.get(row.account_id)
            if new_account_id is None:
                continue
            new_row = _copy_row(row, {
                "account_id": new_account_id,
                "book_id": target_book_id,
                "protocol_id": protocol_map.get(row.protocol_id) if row.protocol_id else None,
                "category_id": category_map.get(row.category_id) if row.category_id else None,
                "reversal_of_id": id_map.get(row.reversal_of_id) if row.reversal_of_id else None,
                "reversal_reason": row.reversal_reason if row.reversal_of_id and id_map.get(row.reversal_of_id) else None,
                # Termin (1.16): auf den kopierten Termin umschlüsseln, nie die ID der Quelle behalten
                "event_id": (event_map or {}).get(row.event_id) if row.event_id else None,
            })
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
        db.commit()
        return id_map

    def _clone_attendance_fines(
        self,
        db: Session,
        *,
        protocol_map: dict[int, int],
        participant_map: dict[int, int],
        finance_account_map: dict[int, int],
        finance_transaction_map: dict[int, int],
    ) -> None:
        if not protocol_map:
            return
        rows = db.scalars(select(AttendanceFine).where(AttendanceFine.protocol_id.in_(protocol_map.keys()))).all()
        for row in rows:
            new_protocol_id = protocol_map.get(row.protocol_id)
            new_account_id = finance_account_map.get(row.account_id)
            if new_protocol_id is None or new_account_id is None:
                continue
            new_row = _copy_row(row, {
                "protocol_id": new_protocol_id,
                "participant_id": participant_map.get(row.participant_id) if row.participant_id else None,
                "account_id": new_account_id,
                "collected_transaction_id": finance_transaction_map.get(row.collected_transaction_id) if row.collected_transaction_id else None,
                "refund_transaction_id": finance_transaction_map.get(row.refund_transaction_id) if row.refund_transaction_id else None,
                "closed_in_protocol_id": protocol_map.get(row.closed_in_protocol_id) if row.closed_in_protocol_id else None,
            })
            db.add(new_row)
        db.commit()

    def _clone_protocol_todos(
        self,
        db: Session,
        source_tenant_id: int,
        new_tenant_id: int,
        *,
        protocol_element_block_map: dict[int, int],
        participant_map: dict[int, int],
        event_map: dict[int, int],
        protocol_map: dict[int, int],
        submission_assignment_map: dict[int, int],
        task_package_item_map: dict[int, int] | None = None,
        cycle_config_map: dict[int, int] | None = None,
    ) -> dict[int, int]:
        # Sammelpendenz (0960): Eltern-Pendenzen zuerst, damit jedes Kind beim Einfügen schon auf die
        # neue Eltern-Pendenz zeigt (Kinder teilen deren Position im Block, uq_protocol_todo_block_sort)
        rows = sorted(
            db.scalars(select(ProtocolTodo).where(ProtocolTodo.tenant_id == source_tenant_id)).all(),
            key=lambda todo: todo.parent_id is not None,
        )
        id_map: dict[int, int] = {}
        # Nur echte Sammelpendenzen (ohne eigene Eltern) dürfen Eltern sein
        collective_parents: dict[int, int] = {}
        task_package_item_map = task_package_item_map or {}
        cycle_config_map = cycle_config_map or {}
        for row in rows:
            new_row = _copy_row(row, {
                "tenant_id": new_tenant_id,
                "task_package_item_id": task_package_item_map.get(row.task_package_item_id) if row.task_package_item_id else None,
                "cycle_config_id": cycle_config_map.get(row.cycle_config_id) if row.cycle_config_id else None,
                "occurrence_key": remap_occurrence_key(row.occurrence_key, event_map),
                "protocol_element_block_id": protocol_element_block_map.get(row.protocol_element_block_id) if row.protocol_element_block_id else None,
                "assigned_participant_id": participant_map.get(row.assigned_participant_id) if row.assigned_participant_id else None,
                "due_event_id": event_map.get(row.due_event_id) if row.due_event_id else None,
                "closed_in_protocol_id": protocol_map.get(row.closed_in_protocol_id) if row.closed_in_protocol_id else None,
                "submission_assignment_id": submission_assignment_map.get(row.submission_assignment_id) if row.submission_assignment_id else None,
                "element_ref": replace_public_ids(row.element_ref, self._element_ref_public_ids),
                # Regel des Quellmandanten - todo_fine_transfer.clone trägt die neue nach
                "fine_rule_id": None,
                "parent_id": collective_parents.get(row.parent_id) if row.parent_id is not None else None,
            })
            db.add(new_row)
            db.flush()
            id_map[row.id] = new_row.id
            if new_row.completion_mode == "individual" and new_row.parent_id is None:
                collective_parents[row.id] = new_row.id
        db.commit()
        return id_map

    def _clone_agenda_items(
        self,
        db: Session,
        source_tenant_id: int,
        new_tenant_id: int,
        *,
        template_map: dict[int, int],
        template_element_map: dict[int, int],
        protocol_map: dict[int, int],
        protocol_element_map: dict[int, int],
    ) -> None:
        for row in db.scalars(select(AgendaItem).where(AgendaItem.tenant_id == source_tenant_id)).all():
            template_id = template_map.get(row.template_id)
            if template_id is None:
                continue
            db.add(_copy_row(row, {
                "tenant_id": new_tenant_id,
                "template_id": template_id,
                "template_element_id": template_element_map.get(row.template_element_id) if row.template_element_id else None,
                "protocol_id": protocol_map.get(row.protocol_id) if row.protocol_id else None,
                "protocol_element_id": protocol_element_map.get(row.protocol_element_id) if row.protocol_element_id else None,
            }))
        db.commit()

    def _clone_task_packages(
        self,
        db: Session,
        source_tenant_id: int,
        new_tenant_id: int,
        *,
        cycle_config_map: dict[int, int],
        participant_map: dict[int, int],
        list_definition_map: dict[int, int],
        list_entry_map: dict[int, int],
    ) -> dict[int, int]:
        """Aufgabenpakete samt Zyklus-Zuweisungen und Aufgaben. Verweise auf Listenzeilen/
        Personen, die nicht mitkopiert wurden, fallen weg."""
        item_map: dict[int, int] = {}
        for package in db.scalars(select(TaskPackage).where(TaskPackage.tenant_id == source_tenant_id)).all():
            new_package = _copy_row(package, {"tenant_id": new_tenant_id})
            db.add(new_package)
            db.flush()
            for package_cycle in db.scalars(select(TaskPackageCycle).where(TaskPackageCycle.task_package_id == package.id)).all():
                cycle_config_id = cycle_config_map.get(package_cycle.cycle_config_id)
                if cycle_config_id is not None:
                    db.add(_copy_row(package_cycle, {"task_package_id": new_package.id, "cycle_config_id": cycle_config_id}))
            for item in db.scalars(select(TaskPackageItem).where(TaskPackageItem.task_package_id == package.id)).all():
                responsible = []
                for entry in item.responsible_json or []:
                    if entry.get("participant_id"):
                        participant_id = participant_map.get(int(entry["participant_id"]))
                        if participant_id:
                            responsible.append({"participant_id": participant_id})
                    elif entry.get("list_definition_id") and entry.get("list_entry_id"):
                        list_definition_id = list_definition_map.get(int(entry["list_definition_id"]))
                        list_entry_id = list_entry_map.get(int(entry["list_entry_id"]))
                        if list_definition_id and list_entry_id:
                            responsible.append({"list_definition_id": list_definition_id, "list_entry_id": list_entry_id})
                new_item = _copy_row(item, {"task_package_id": new_package.id, "responsible_json": responsible})
                db.add(new_item)
                db.flush()
                item_map[item.id] = new_item.id
        db.commit()
        return item_map

    def _clone_protocol_todo_assignees(self, db: Session, *, todo_map: dict[int, int], participant_map: dict[int, int]) -> None:
        source_todo_ids = list(todo_map)
        for start in range(0, len(source_todo_ids), 1000):
            rows = db.scalars(
                select(ProtocolTodoAssignee).where(ProtocolTodoAssignee.protocol_todo_id.in_(source_todo_ids[start:start + 1000]))
            ).all()
            for row in rows:
                participant_id = participant_map.get(row.participant_id)
                if participant_id is None:
                    continue
                db.add(ProtocolTodoAssignee(protocol_todo_id=todo_map[row.protocol_todo_id], participant_id=participant_id, sort_index=row.sort_index))
        db.commit()

    def _clone_protocol_todo_files(self, db: Session, *, todo_map: dict[int, int], stored_file_map: dict[int, int]) -> None:
        source_todo_ids = list(todo_map)
        for start in range(0, len(source_todo_ids), 1000):
            rows = db.scalars(
                select(ProtocolTodoFile).where(ProtocolTodoFile.protocol_todo_id.in_(source_todo_ids[start:start + 1000]))
            ).all()
            for row in rows:
                stored_file_id = stored_file_map.get(row.stored_file_id)
                if stored_file_id is None:
                    continue
                db.add(ProtocolTodoFile(protocol_todo_id=todo_map[row.protocol_todo_id], stored_file_id=stored_file_id, sort_index=row.sort_index))
        db.commit()

    def _remap_todo_repeat_sources(
        self, db: Session, *, protocol_element_block_map: dict[int, int], todo_map: dict[int, int]
    ) -> None:
        """Second pass for blocks bound to a todo ("Wiederholen aus Todo"): the todos are
        cloned after the blocks, see remap_repeat_source_todo."""
        new_block_ids = list(protocol_element_block_map.values())
        for start in range(0, len(new_block_ids), 1000):
            blocks = db.scalars(
                select(ProtocolElementBlock).where(ProtocolElementBlock.id.in_(new_block_ids[start:start + 1000]))
            ).all()
            for block in blocks:
                new_config = remap_repeat_source_todo(block.configuration_snapshot_json, todo_map)
                if new_config is not None:
                    block.configuration_snapshot_json = new_config
                    db.add(block)
        db.commit()

# Registriert den Session-Hook überall, wo Personen-Blöcke geschrieben werden (nicht in app/core/db.py:
# der storage-worker bleibt ohne Protokoll-Dienste, tests/test_process_kind_secrets.py)
from app.services import protocol_contact_level as _protocol_contact_level  # noqa: F401,E402  Session-Hook: Kontaktdaten im Personen-Block stufen das offene Protokoll sofort
