"""Imports a tenant from a .zip produced by TenantExportService.

Always walks the full table pipeline (clone_full's dependency order) regardless of which
scope the export used - tables absent from a lower-scope export are simply missing from
the manifest and default to an empty list, so e.g. participant_map/event_map naturally
stay empty for a "structure"-scope import and every table that depends on them degrades
exactly the way TenantCloneService.clone_structure's hand-written empty maps already do.

Returns the new Tenant plus a list of human-readable warnings (skipped rows) to show the
admin - a missing target user or a source file that had already gone missing before
export are recoverable situations, not reasons to fail the whole import.
"""

from __future__ import annotations

import hashlib
import contextlib
import json
import re
import secrets
import shutil
import tempfile
import uuid
import zipfile
from pathlib import Path
from typing import Any
from uuid import uuid4

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from fastapi import HTTPException

from app import scanner
from app.core.trash_scope import include_trashed
from app.core.config import settings
from app.core.storage import MAIN, get_object_store, namespace_for_root, new_object_key
from app.core.secret_crypto import decrypt_secret, encrypt_secret
from app.core.security import hash_password
from app.models import (
    Circle,
    CircleMember,
    EventAttendance,
    AppUser,
    ProtocolTodoAssignee,
    ProtocolTodoFile,
    FinanceReceipt,
    AgendaItem,
    TaskPackage,
    TaskPackageCycle,
    TaskPackageItem,
    AttendanceFine,
    CycleConfig,
    DocumentExport,
    DocumentRegistry,
    DocumentAsset,
    TenantOrganizationDetails,
    DocumentBrand,
    DocumentBrandRevision,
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
    GalleryImage,
    VideoAsset,
    GroupEntity,
    Leader,
    ListColumn,
    ListDefinition,
    ListEntry,
    Feature,
    Participant,
    Plan,
    PlatformAdmin,
    Protocol,
    ProtocolDisplaySnapshot,
    ProtocolElement,
    ProtocolElementBlock,
    ProtocolImage,
    ProtocolText,
    ProtocolTodo,
    StoragePackage,
    StoredFile,
    SubmissionAssignment,
    SubmissionLink,
    SubmissionManualElement,
    SubmissionUpload,
    SubmissionUploadFile,
    SubmissionUploadLog,
    TableSnapshot,
    Template,
    TemplateElement,
    TemplateElementBlock,
    TemplateParticipant,
    Tenant,
    TenantDomain,
    TenantFeature,
    TenantStoragePackage,
    UserMfaFactor,
    UserProtocolAccess,
    ProtocolWriter,
    UserProtocolScroll,
    UserTemplateAccess,
)
from app.models.entities import (
    SearchSynonymGroup,
    CalendarFeed,
    PhotoAlbum,
    PhotoAlbumItem,
    PhotoAlbumTenantShare,
    ShareLink,
    ShareLinkFile,
    submission_assignment_link_table,
)
from app.services import content_access, list_columns, list_legacy_adapter, todo_fine_transfer
from app.services import (
    calendar_feed_service,
    domain_verification_service,
    role_service,
    share_link_service,
    submission_link_service,
    traefik_config_service,
)
from app.services.element_config import derive_fine_tariff, upgrade_snapshot_config, upgrade_template_element_config
from app.services.tenant_transfer_common import (
    LOOKUP_COLUMNS,
    REDACTED_PASSWORD_HASH_MARKER,
    USER_ID_COLUMNS,
    LookupCodeCache,
    UserIdentityCache,
    build_row,
    coerce_value,
    new_uuid7,
    remap_block_configuration,
    remap_element_definition_config,
    remap_occurrence_key,
    remap_list_value,
    remap_repeat_source_todo,
    remap_responsible_assignments,
    remap_table_snapshot_rows,
    remap_template_element_config,
    remap_todos_snapshot,
    replace_public_ids,
)

SUPPORTED_FORMAT_VERSIONS = {2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24}  # 24: Kundenakte (partner_contact, partner_note); 23: Notizen der Projektakte (project_note); 22: Positionen von Hand (project_charge); 21: Zahler-Zuordnungen; 20: Zeiterfassung; 19: Projekte; 18: Geschäftspartner; 17: Klassifizierung der Listen; 16: Kontenrahmen (alle Kontoarten, Gruppen, tenant_finance_settings); 15: Profil aus Listen (list_definition.show_in_profile/profile_label/profile_config/system_key, list_assignment nur im vollen Export); 14: Kontaktdaten; 13: Anwesenheit pro Termin; 12: Kreise aus Listen (circle_source); 11: Kreise/Lesekreise; 10: Listen-Spalten (list_column, values_json; ältere über den v1-Adapter); 9: Rollen je Mandant (RBAC); 8: Baustein-Bibliothek (ältere Archive: is_library = TRUE); 7: Document Studio; 6: Dokumentenregister; 5: Dokument-Engine (Hausstile statt Dokumentvorlagen)  # 2: separate user_tenant_role table; 3: role on app_user

# Zip-bomb guard: a full-tenant export can legitimately contain many files (every
# stored_file/protocol_image/abgabebox upload the tenant has) and be large, but it still
# needs a hard ceiling so a corrupted or
# malicious archive can't exhaust disk via extractall() (M19, 2026-08-12 audit - _safe_extract
# previously only guarded against zip-slip path traversal, not entry count/decompressed size).
MAX_IMPORT_ZIP_ENTRIES = 20_000
MAX_IMPORT_ZIP_TOTAL_BYTES = 2 * 1024 * 1024 * 1024  # 2 GB combined uncompressed size


# Seit 0158 buchbar, vorher für alle Mandanten verfügbar
FEATURES_GRANDFATHERED_0158 = ("task_packages", "custom_roles", "photo_sharing", "document_designer")


# Spalten-Keys sind in hocX UUIDs (Tests: kurze Keys wie «k1»); erlaubt sind nur Buchstaben,
# Ziffern und Bindestrich - keine LIKE-Platzhalter, keine Steuerzeichen, höchstens 64 Zeichen.
_COLUMN_KEY = re.compile(r"[A-Za-z0-9-]{1,64}")


def validated_column_row(row: dict[str, Any]) -> dict[str, Any]:
    """Spalte aus einer Importdatei (Eingabe, nicht vertrauenswürdig): Werte, Konfigurationen und
    Snapshots verweisen auf den Key, ein freier Text würde z. B. in der Verwendungs-Suche (LIKE)
    als Muster wirken. Legacy-Keys nur die zwei festen Spalten, Titel
    höchstens 200 Zeichen wie in der API."""
    key = str(row.get("key") or "")
    if not _COLUMN_KEY.fullmatch(key):
        raise ValueError("Invalid list column key in import")
    legacy_key = row.get("legacy_key")
    if legacy_key not in (None, *list_legacy_adapter.LEGACY_KEYS):
        raise ValueError("Invalid list column in import")
    value_type = row.get("value_type") if row.get("value_type") in list_columns.VALUE_TYPES else "text"
    # Einstellungen und Pflicht (1.17) streng über das Feldwerte-Modul: Allowlist der Schlüssel,
    # Längen, Anzahl; Unpassendes fällt weg (ältere Exporte haben keine)
    settings = list_columns.snapshot_settings({"value_type": value_type, "config_json": row.get("config_json"), "is_required": row.get("is_required") is True})
    return {
        "key": key,
        "title": str(row.get("title") or "")[:200],
        "value_type": value_type,
        "sort_index": int(row.get("sort_index") or 0),
        "legacy_key": legacy_key,
        "config_json": settings["config"],
        "is_required": settings["required"],
    }


def _imported_max_classification(raw: Any) -> int | None:
    """Höchststufe einer Rolle aus dem Archiv: fehlt sie (ältere Exporte), gilt der Standard der
    Rolle (None); ein ungültiger Wert weist den Import ab."""
    if raw is None:
        return None
    if isinstance(raw, bool) or not isinstance(raw, int) or not 0 <= raw <= 2:
        raise ValueError(f"Ungültige Höchststufe der Klassifizierung in tenant_role: {raw!r}")
    return raw


def _sniffed_import_mime(path: Path, name: str) -> str:
    """MIME-Typ einer importierten Datei aus ihrem Inhalt (wie die Upload-Wege: Bild, Video,
    Dokument nach Endung + Signatur); Unbekanntes als application/octet-stream - die Datei bleibt
    herunterladbar, wird aber nie inline ausgeliefert (Security-Audit 2026-11-28, C-04)."""
    from app.services.upload_pipeline import _sniff_document_mime, _sniff_image_mime
    from app.services.video_container import sniff_video_mime

    with path.open("rb") as handle:
        head = handle.read(8192)
    return _sniff_image_mime(head) or sniff_video_mime(head) or _sniff_document_mime(head, name) or "application/octet-stream"


class TenantImportService:
    def import_zip(self, db: Session, zip_path: Path, new_name: str) -> tuple[Tenant, list[str]]:
        with tempfile.TemporaryDirectory(prefix="hocx-import-") as extract_dir_str:
            extract_dir = Path(extract_dir_str)
            with zipfile.ZipFile(zip_path) as zf:
                _safe_extract(zf, extract_dir)

            manifest_path = extract_dir / "manifest.json"
            if not manifest_path.exists():
                raise ValueError("Kein manifest.json im Archiv gefunden - kein gültiges hocX-Export-Archiv.")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            return self.import_manifest(db, manifest, ExtractedDirSource(extract_dir), new_name)

    def import_manifest(self, db: Session, manifest: dict[str, Any], source: "ImportFileSource", new_name: str) -> tuple[Tenant, list[str]]:
        """Gemeinsamer Importpfad: ZIP-Upload (ExtractedDirSource) und Mandanten-Restore aus dem
        Backup (app/backup/tenant_recovery.py, Dateien direkt aus Borg ohne ZIP)."""
        if manifest.get("format_version") not in SUPPORTED_FORMAT_VERSIONS:
            raise ValueError(f"Nicht unterstützte Export-Version: {manifest.get('format_version')!r}")

        self.db = db
        self.source = source
        self.tables: dict[str, Any] = manifest.get("tables", {})
        self.format_version = manifest["format_version"]
        self._user_id_map: dict[int, int] = {}
        self.lookup_cache = LookupCodeCache(db)
        self.user_cache = UserIdentityCache(db)
        self.warnings: list[str] = []
        # Stichtag von Einzelabgaben aus Exporten vor 0198 (neue Abgabe-ID -> Datum)
        self._manual_deadlines: dict[int, Any] = {}
        # SHA-256 der tatsächlich importierten PDF-Bytes (TYPST-007): nur dafür gilt ein
        # Register-Eintrag aus dem Archiv als belegt.
        self._imported_pdf_hashes: set[str] = set()
        self._created_tenant_id: int | None = None
        # old public_id (lowercase) -> newly assigned one, only for the rare rows whose
        # exported public_id is already taken on this installation (see _claim_uuid).
        self._public_id_map: dict[str, str] = {}
        self._taken_public_ids: dict[tuple[type, str], set[str]] = {}
        # Partner tenants a relation (trust, album share) was restored to - reported once.
        # Exported public_ids of the StoredFile/SubmissionUploadFile rows that actually
        # made it in (a file can be skipped: missing from the archive, or infected).
        self._imported_file_public_ids: set[str] = set()
        # New ids of protocol blocks whose repeat_source points at a todo - remapped in a
        # second pass once the todos exist (see _remap_todo_repeat_sources).
        self._todo_repeat_block_ids: list[int] = []

        try:
            # Papierkorb sichtbar: belegte public_ids (_claim_uuid) schliessen Papierkorb-Dateien
            # ein, importierte Papierkorb-Zeilen bleiben für die Verknüpfungen auffindbar.
            with include_trashed(db):
                new_tenant = self._run(new_name)
        except Exception as exc:
            # The pipeline below commits progressively (one table at a time, matching
            # TenantCloneService's style) rather than as one big transaction - a failure
            # partway through would otherwise leave a broken, half-imported tenant sitting
            # in the tenant list instead of a clean "import failed". Tear it down before the
            # error propagates - über delete_tenant inkl. Dateien und RESTRICT-Reihenfolge
            # (Audit MAIN-BE-006); die Originalexception bleibt erhalten.
            db.rollback()
            if self._created_tenant_id is not None:
                from app.services.admin_tenant_service import AdminTenantService

                AdminTenantService().cleanup_partial_tenant(db, self._created_tenant_id, original=exc)
                # Objekte unter tenant_imports/tenant-<id>/ (ohne Zeile, z. B. nach einem Fehler
                # zwischen Schreiben und Registrieren) zusätzlich entfernen.
                self._remove_imported_objects_for(db, self._created_tenant_id)
            raise
        return new_tenant, self.warnings

    @property
    def source(self) -> "ImportFileSource":
        """Dateiquelle des laufenden Imports. Kompatibilität: wer (wie ältere Aufrufer/Tests) nur
        extract_dir setzt, bekommt die ZIP-Quelle mit ihrer Pfadprüfung."""
        current = self.__dict__.get("_source")
        if current is None and self.__dict__.get("extract_dir") is not None:
            return ExtractedDirSource(self.__dict__["extract_dir"])
        if current is None:
            raise RuntimeError("Keine Dateiquelle für den Import gesetzt")
        return current

    @source.setter
    def source(self, value: "ImportFileSource") -> None:
        self.__dict__["_source"] = value

    @staticmethod
    def _remove_imported_objects_for(db: Session, tenant_id: int) -> None:
        from app.core.storage import delete_prefix

        for root in (settings.storage_root, settings.abgabebox_storage_root):
            try:
                delete_prefix(db, namespace_for_root(root), f"tenant_imports/tenant-{tenant_id}/")
                db.commit()
            except Exception as exc:  # noqa: BLE001 - Aufräumen best effort, Fehler sichtbar machen
                db.rollback()
                from app.core.error_log import record_system_error

                record_system_error(db, exc=exc)

    def _t(self, name: str) -> list[dict[str, Any]]:
        return self.tables.get(name, [])

    # ── public_id preservation ────────────────────────────────────────────

    def _build(self, model: type, data: dict[str, Any], overrides: dict[str, Any] | None = None) -> Any:
        """build_row() plus public_id handling: the exported public_id is reused whenever it
        is still free on this installation, so everything that references a row by public_id
        instead of by FK (element_ref strings, photo_album_item.file_id, table snapshots,
        bookmarked URLs) keeps working after a restore. Only when it is
        already taken - typically re-importing an export while the source tenant still exists
        here - a fresh one is assigned and recorded in _public_id_map, which every
        public_id-based reference is rewritten through (replace_public_ids).

        Reusing a manifest-supplied value is safe: public_id is UNIQUE, a value already in use
        is never reused (so an archive can't hijack an existing row's identity), and access is
        always tenant-scoped on top of the public_id lookup."""
        row = build_row(model, data, overrides)
        if "project_id" in sa_inspect(model).columns and not (overrides and "project_id" in overrides):
            # Projekt-Verknüpfung (1.19 P1) nur über die Zuordnung dieses Imports - nie die ID aus dem Archiv
            old_project = data.get("project_id")
            row.project_id = getattr(self, "_project_map", {}).get(old_project) if old_project is not None else None
        old_public_id = data.get("public_id")
        if old_public_id is not None and "public_id" in sa_inspect(model).columns:
            row.public_id = self._claim_uuid(model, "public_id", str(old_public_id))
        return row

    def _claim_uuid(self, model: type, column: str, old_value: str) -> uuid.UUID:
        """Reuses `old_value` for `model.<column>` (a UNIQUE uuid column: public_id, or the
        uuid primary key of photo_album/share_link) if it's still free, otherwise assigns a
        fresh one and records old -> new in _public_id_map. One map serves every column -
        uuids are globally unique, so nothing can get mixed up."""
        key = old_value.lower()
        taken = self._taken_public_ids.get((model, column))
        if taken is None:
            taken = self._load_taken_uuids(model, column)
        try:
            parsed = uuid.UUID(key)
        except ValueError:
            parsed = None
        if parsed is None or key in taken:
            new_value = new_uuid7()
            self._public_id_map[key] = str(new_value)
            return new_value
        # Also guards against the same value appearing twice inside one archive.
        taken.add(key)
        return parsed

    def _load_taken_uuids(self, model: type, column: str) -> set[str]:
        """One query per table (chunked) instead of one per row: which of the exported values
        of this column already exist on the installation."""
        rows = self.tables.get(model.__tablename__, [])
        rows = [rows] if isinstance(rows, dict) else rows
        candidates: list[uuid.UUID] = []
        for row in rows:
            try:
                candidates.append(uuid.UUID(str(row.get(column))))
            except ValueError:
                continue
        attribute = getattr(model, column)
        taken: set[str] = set()
        for start in range(0, len(candidates), 1000):
            chunk = candidates[start:start + 1000]
            taken.update(str(value) for value in self.db.scalars(select(attribute).where(attribute.in_(chunk))))
        self._taken_public_ids[(model, column)] = taken
        return taken

    def _claim_token(self, model: type, token: str | None, generate, label: str) -> str:
        """Link tokens ARE the credential and stay unique installation-wide. The exported token
        is kept, so every handed-out URL keeps working after a restore - unless it's already in
        use here: then the source tenant still exists on this installation, and sharing its
        credential would open the source's link for the imported tenant as well."""
        if token and submission_link_service.is_reserved_token(token):
            self.warnings.append(f"{label}: Token «{token}» ist reserviert - neuer Link erzeugt.")
            return generate()
        if token and self.db.scalar(select(model.id).where(model.token == token)) is None:
            return token
        if token:
            self.warnings.append(
                f"{label}: Token ist auf dieser Installation bereits vergeben - neuer Link erzeugt, die alte URL gilt weiter für den Quell-Mandanten."
            )
        return generate()

    def _lookup_tenant_by_public_id(self, public_id: str | None) -> Tenant | None:
        if not public_id:
            return None
        try:
            parsed = uuid.UUID(str(public_id))
        except ValueError:
            return None
        tenant = self.db.scalar(select(Tenant).where(Tenant.public_id == parsed))
        return tenant if tenant is not None and tenant.id != self._created_tenant_id else None

    def _admin_id_for(self, email: str | None) -> int | None:
        if not email:
            return None
        return self.db.scalar(select(PlatformAdmin.id).where(PlatformAdmin.email == email))

    def _remap_public_refs(self, value: Any) -> Any:
        return replace_public_ids(value, self._public_id_map)

    # ── generic helpers ───────────────────────────────────────────────────

    def _resolve_row(self, table_name: str, data: dict[str, Any]) -> dict[str, Any]:
        """Applies lookup-code and user-identity resolution in place, returns the (possibly mutated) dict."""
        data = dict(data)
        for column, model in LOOKUP_COLUMNS.get(table_name, {}).items():
            if data.get(column) is not None:
                data[column] = self.lookup_cache.id_for(model, data[column])
        for column in USER_ID_COLUMNS.get(table_name, []):
            if column in data:
                data[column] = self.user_cache.id_for(data[column])
        return data

    def _restore_file(self, member_path: str | None, *, root: str, new_tenant_id: int, subdir: str) -> str | None:
        if member_path is None:
            return None
        if not self.source.exists(member_path):
            return None
        # subdir kann Werte aus dem Manifest enthalten (part_type/code) - validate_key schliesst
        # Traversal-Segmente aus, der Key bleibt unter tenant_imports/tenant-<id>/.
        try:
            key = new_object_key("tenant_imports", f"tenant-{new_tenant_id}", *[p for p in subdir.split("/") if p], filename=member_path)
        except ValueError:
            return None
        if not self.source.store(self.db, namespace_for_root(root), key, member_path):
            return None
        return key

    def _warn_missing_user(self, table_name: str, email: str | None) -> None:
        if email is not None:
            self.warnings.append(f"{table_name}: Benutzer '{email}' existiert im importierten Mandanten nicht - Zeile übersprungen.")

    # ── pipeline ──────────────────────────────────────────────────────────

    def _run(self, new_name: str) -> Tenant:
        new_tenant = self._import_tenant_base(new_name)
        self._created_tenant_id = new_tenant.id
        # Restore-Aufträge merken sich den neuen Mandanten, um nach einem Absturz mitten im
        # Import aufräumen zu können (app/backup/run_restore.py).
        if (callback := getattr(self, "on_tenant_created", None)) is not None:
            callback(new_tenant.id)
        # From here on only the new tenant's own accounts can be referenced by email.
        self.user_cache.tenant_id = new_tenant.id
        self._import_roles(new_tenant.id)
        self._import_app_users(new_tenant.id)
        self._import_user_mfa_factors()
        self._import_person_contacts(new_tenant.id)
        self._import_business_partners(new_tenant.id)
        self._import_tenant_domains(new_tenant.id)
        self._import_tenant_settings(new_tenant.id)
        self._import_calendar_feeds(new_tenant.id)
        self._import_tenant_trusts(new_tenant.id)
        group_map = self._import_simple(GroupEntity, self._t("group_entity"), "group_entity", {"tenant_id": new_tenant.id})
        self._import_simple(Leader, self._t("leader"), "leader", {"tenant_id": new_tenant.id})
        participant_map = self._import_participants(new_tenant.id)
        # Kreise (1.15, K2) vor Vorlagen und Protokollen; ältere Archive haben keine
        self._circle_map = self._import_circles(new_tenant.id, participant_map)
        # Projekte (1.19 P1) nach Personen, Partnern und Kreisen, vor allem, was project_id trägt (_build)
        self._project_map = self._import_projects(new_tenant.id)
        # Zeiterfassung (1.19 P6) nach Projekten und Partnern; ältere Archive haben keine
        self._import_time(new_tenant.id)
        cycle_config_map = self._import_simple(CycleConfig, self._t("cycle_config"), "cycle_config", {"tenant_id": new_tenant.id})
        # Stammdaten der Organisation (1.15; ältere Exporte haben keine)
        for row in self._t("tenant_organization_details")[:1]:
            self.db.add(self._build(TenantOrganizationDetails, self._resolve_row("tenant_organization_details", row), {"tenant_id": new_tenant.id}))
            self.db.flush()
        document_style_map = self._import_document_brands(new_tenant.id)
        event_map = self._import_events(new_tenant.id, group_map, participant_map)
        # Fuer im Editor gewaehlte (als public UUID gespeicherte) Referenzen in Block-Snapshots,
        # siehe remap_block_configuration. Exporte vor Format 2 haben keine public_id-Spalte.
        self._participant_public_ids = {str(row["public_id"]).lower(): row["id"] for row in self._t("app_user" if self.format_version >= 4 else "participant") if row.get("public_id")}
        self._event_public_ids = {str(row["public_id"]).lower(): row["id"] for row in self._t("event") if row.get("public_id")}
        self._import_event_cycles(event_map, cycle_config_map)
        list_definition_map = self._import_list_definitions(new_tenant.id)
        list_entry_map = self._import_list_entries(list_definition_map, participant_map, event_map)
        self._import_circle_sources(new_tenant.id, list_definition_map, list_entry_map)
        self._import_list_assignments(new_tenant.id, list_definition_map, list_entry_map)
        # FB (1730): genau ein Standard-Buch je Organisation; alle Konten/Buchungen liegen darin.
        from app.services import finance_book_service
        self._default_book_id = finance_book_service.ensure_default(self.db, new_tenant.id).id
        finance_account_map = self._import_simple(
            FinanceAccount, self._t("finance_account"), "finance_account",
            {"tenant_id": new_tenant.id, "book_id": self._default_book_id},
        )
        self._align_finance_currency(new_tenant)
        self._import_fine_tariff(new_tenant.id, finance_account_map)
        element_definition_map = self._import_element_definitions(
            new_tenant.id, participant_map=participant_map, event_map=event_map,
            list_definition_map=list_definition_map, list_entry_map=list_entry_map, finance_account_map=finance_account_map,
        )
        template_map, template_element_map, template_element_block_map = self._import_templates(
            new_tenant.id,
            cycle_config_map=cycle_config_map,
            element_definition_map=element_definition_map,
            event_map=event_map,
            participant_map=participant_map,
            list_definition_map=list_definition_map,
            list_entry_map=list_entry_map,
            finance_account_map=finance_account_map,
        )
        self._import_search_synonyms(new_tenant.id)
        self._import_template_participants(template_map, participant_map)
        submission_assignment_map = self._import_submission_assignments(new_tenant.id, list_definition_map, cycle_config_map)
        manual_element_map = self._import_submission_manual_elements(new_tenant.id, submission_assignment_map, participant_map)
        self._import_submission_links(new_tenant.id, submission_assignment_map)
        submission_upload_map = self._import_submission_uploads(submission_assignment_map, event_map, list_entry_map, manual_element_map)
        self._import_submission_upload_logs(submission_assignment_map)
        stored_file_map = self._import_stored_files(new_tenant.id)
        self._import_submission_upload_files(submission_upload_map, stored_file_map)
        self._record_upload_history(new_tenant.id, list(stored_file_map.values()))
        self._import_gallery_images(
            new_tenant.id, stored_file_map, event_map,
            cycle_config_map=cycle_config_map, submission_assignment_map=submission_assignment_map,
        )
        self._import_video_assets(new_tenant.id, stored_file_map)
        protocol_map = self._import_protocols(new_tenant.id, template_map, event_map)
        protocol_element_map = self._import_protocol_elements(
            protocol_map, template_element_map,
            participant_map=participant_map, list_definition_map=list_definition_map, list_entry_map=list_entry_map,
        )
        protocol_element_block_map = self._import_protocol_element_blocks(
            protocol_element_map, template_element_block_map, element_definition_map, participant_map,
            event_map=event_map, list_definition_map=list_definition_map, list_entry_map=list_entry_map,
            finance_account_map=finance_account_map,
        )
        self._import_protocol_texts(protocol_element_block_map)
        self._import_protocol_display_snapshots(protocol_element_block_map)
        self._import_protocol_images(protocol_element_block_map, stored_file_map)
        document_template_maps = self._import_document_templates(new_tenant.id, template_map, document_style_map)
        self._import_document_exports(new_tenant.id, protocol_map, stored_file_map, document_template_maps, document_style_map)
        finance_transaction_map = self._import_finance_transactions(finance_account_map, protocol_map, new_tenant.id, event_map=event_map)
        # Ertragskonto je Tätigkeit (Migration 2460): erst jetzt sind die Konten dieses Imports bekannt
        self._import_activity_accounts()
        self._import_finance_receipts(new_tenant.id, finance_transaction_map, stored_file_map)
        self._import_attendance_fines(protocol_map, participant_map, finance_account_map, finance_transaction_map)
        task_package_item_map = self._import_task_packages(
            new_tenant.id, cycle_config_map=cycle_config_map, participant_map=participant_map,
            list_definition_map=list_definition_map, list_entry_map=list_entry_map,
        )
        todo_map = self._import_protocol_todos(
            new_tenant.id, protocol_element_block_map, participant_map, event_map, protocol_map, submission_assignment_map,
            task_package_item_map=task_package_item_map, cycle_config_map=cycle_config_map,
        )
        self._import_protocol_todo_assignees(todo_map, participant_map)
        self._import_todo_fines(new_tenant.id, participant_map, finance_account_map, todo_map, finance_transaction_map)
        # Geschäftsjahre erst nach allen Buchungen/Bussen: abgeschlossene Jahre sperren Änderungen
        self._import_fiscal_years(new_tenant.id, cycle_config_map, finance_account_map)
        self._import_protocol_todo_files(todo_map, stored_file_map)
        self._remap_todo_repeat_sources(todo_map)
        self._restore_todo_snapshots(protocol_map, protocol_element_block_map)
        self._import_agenda_items(new_tenant.id, template_map, template_element_map, protocol_map, protocol_element_map)
        album_map = self._import_photo_albums(new_tenant.id, cycle_config_map, submission_assignment_map)
        self._import_album_shares(new_tenant.id, album_map)
        self._import_share_links(new_tenant.id, album_map)
        self._import_table_snapshots(
            new_tenant.id, cycle_config_map,
            list_definition_map=list_definition_map, list_entry_map=list_entry_map,
            participant_map=participant_map, event_map=event_map,
        )
        self._import_user_template_access(new_tenant.id, template_map)
        self._import_user_protocol_access(new_tenant.id, protocol_map)
        self._import_user_protocol_scrolls(protocol_map)
        self._import_protocol_writers(new_tenant.id, protocol_map)
        self._adopt_legacy_word_import_files(new_tenant.id, stored_file_map, protocol_map)
        return new_tenant

    def _restore_todo_snapshots(self, protocol_map: dict[int, int], protocol_element_block_map: dict[int, int]) -> None:
        """Eingefrorene Todo-Liste abgeschlossener Protokolle übernehmen (Audit MAIN-BE-012) -
        Block-Keys über die Block-Map, public_ids über _public_id_map."""
        changed = False
        for row in self._t("protocol"):
            snapshot = row.get("todos_snapshot_json")
            new_protocol_id = protocol_map.get(row["id"])
            if not isinstance(snapshot, dict) or new_protocol_id is None:
                continue
            protocol = self.db.get(Protocol, new_protocol_id)
            if protocol is None:
                continue
            protocol.todos_snapshot_json = remap_todos_snapshot(snapshot, protocol_element_block_map, self._public_id_map)
            changed = True
        if changed:
            self.db.commit()

    # ── tenant base ───────────────────────────────────────────────────────

    def _align_finance_currency(self, tenant: Tenant) -> None:
        """Eine Währung je Verein (Migration 0180): Exporte vor 0180 kennen tenant.finance_currency
        nicht - dann gilt die häufigste Kontowährung. Danach tragen alle Konten die Vereinswährung."""
        from collections import Counter

        accounts = self.db.scalars(select(FinanceAccount).where(FinanceAccount.tenant_id == tenant.id)).all()
        if "finance_currency" not in (self.tables.get("tenant") or {}):
            labels = Counter((account.currency_label or "").strip() for account in accounts if (account.currency_label or "").strip())
            if labels:
                tenant.finance_currency = labels.most_common(1)[0][0][:20]
        for account in accounts:
            account.currency_label = tenant.finance_currency
        self.db.commit()

    def _import_tenant_base(self, new_name: str) -> Tenant:
        data = self._resolve_row("tenant", self.tables["tenant"])
        # Ältere Archive tragen noch tenant.last_word_import_template_id (Word-Import, entfernt in
        # 1.17) - build_row übernimmt nur Spalten des Modells, der Wert entfällt von selbst.
        overrides: dict[str, Any] = {"name": new_name, "profile_image_path": None}
        # plan.code is installation-wide seed data maintained in the admin panel - a plan
        # the source had doesn't necessarily exist here (FK would abort the whole import).
        if data.get("plan_code") and self.db.get(Plan, data["plan_code"]) is None:
            self.warnings.append(f"Preisplan '{data['plan_code']}' existiert auf dieser Installation nicht - Mandant ohne Plan importiert.")
            overrides["plan_code"] = None
        elif data.get("plan_code") and getattr(self.db.get(Plan, data["plan_code"]), "nonprofit_only", False):
            # hocX Nonprofit: ein importierter Mandant ist nie zugelassen (Zulassung und Verifizierung
            # kommen nie aus dem Archiv) - ein Nonprofit-Plan wäre sonst ohne Prüfung gebucht.
            self.warnings.append(f"Preisplan '{data['plan_code']}' ist nur für zugelassene Nonprofit-Organisationen - Mandant ohne Plan importiert.")
            overrides["plan_code"] = None
        if "fines_enabled" not in (self.tables.get("tenant") or {}):
            # Archive vor 1.15 kennen den Bussen-Schalter nicht (Migration 1040): an, wenn das
            # Archiv Bussen-Daten enthält (wie der Bestandsschutz der Migration), sonst aus
            overrides["fines_enabled"] = self._archive_has_fines()
        new_tenant = self._build(Tenant, data, overrides)
        self.db.add(new_tenant)
        self.db.commit()
        self.db.refresh(new_tenant)
        image_path = self._checked_profile_image(
            self._restore_file(data.get("profile_image_path"), root=settings.storage_root, new_tenant_id=new_tenant.id, subdir="profile"),
            new_tenant_id=new_tenant.id,
        )
        if image_path is not None:
            new_tenant.profile_image_path = image_path
            self.db.add(new_tenant)
            self.db.commit()
            self.db.refresh(new_tenant)
        return new_tenant

    def _legacy_role_codes_by_email(self) -> dict[str, str] | None:
        """format_version 2 kept roles in a separate user_tenant_role table (export scoped to
        the exported tenant, user_id already an email, role_id already a code). None for
        format_version 3+, where app_user rows carry their role themselves."""
        if "user_tenant_role" not in self.tables:
            return None
        return {row["user_id"]: row["role_id"] for row in self._t("user_tenant_role") if row.get("user_id")}

    def _import_circles(self, new_tenant_id: int, participant_map: dict[int, int]) -> dict[int, int]:
        """Kreise (Format 11+). Mitglieder über die bereits importierten Rollen (_role_map) und
        Personen (participant_map); was sich nicht abbilden lässt, fällt mit Warnung weg - der Kreis
        wird enger, nie weiter."""
        circle_map: dict[int, int] = {}
        # Quelle, Eintrag und eingefrorener Stand (1.16, L1) erst nach den Listen (_import_circle_sources)
        later = {"source_id": None, "source_entry_id": None, "source_key": None, "frozen_from_id": None, "frozen_at": None, "member_hash": None}
        self._derived_circle_members: list[tuple[int, int, int]] = []
        frozen_circles: set[int] = set()
        for row in self._t("circle"):
            frozen = {}
            if row.get("frozen_from_id") in circle_map and row.get("frozen_at"):
                # Eingefrorener Stand (L2) gleich als solcher: er trägt den Namen seines Ursprungs, den
                # der eindeutige Namensindex nur bei eingefrorenen Kreisen zulässt (Ursprung kommt vorher)
                frozen = {"frozen_from_id": circle_map[row["frozen_from_id"]], "frozen_at": self._frozen_at(row["frozen_at"])}
            elif row.get("frozen_from_id") is not None:
                # Ursprung fehlt im Archiv: als gewöhnlicher Kreis mit eindeutigem Namen (behält die Personen)
                frozen = {"name": f"{str(row.get('name') or 'Kreis').strip()[:100]} ({row.get('id')})"}
                self.warnings.append(f"Kreis {row.get('id')}: Ursprung des eingefrorenen Stands fehlt im Export, als eigener Kreis übernommen.")
            circle = self._build(Circle, self._resolve_row("circle", row), {"tenant_id": new_tenant_id, "created_by": None, **later, **frozen})
            self.db.add(circle)
            self.db.flush()
            circle_map[row["id"]] = circle.id
            if "frozen_from_id" in frozen:
                frozen_circles.add(circle.id)
        role_map = getattr(self, "_role_map", {})
        for row in self._t("circle_member"):
            circle_id = circle_map.get(row.get("circle_id"))
            kind = row.get("kind")
            role_id = role_map.get(row.get("role_id")) if kind == "role" else None
            user_id = participant_map.get(row.get("user_id")) if kind == "user" else None
            if circle_id is None or (role_id is None and user_id is None):
                self.warnings.append(f"Kreis-Mitglied {row.get('id')}: Rolle oder Person fehlt im Export, übersprungen.")
                continue
            self.db.add(CircleMember(tenant_id=new_tenant_id, circle_id=circle_id, kind=kind, role_id=role_id, user_id=user_id,
                                     frozen=bool(row.get("frozen")) and kind == "user" and row.get("source_id") is None
                                     and circle_id in frozen_circles))
            if row.get("source_id") is not None and user_id is not None:
                self._derived_circle_members.append((row["source_id"], circle_id, user_id))
        self.db.commit()
        return circle_map

    @staticmethod
    def _frozen_at(value):
        from datetime import datetime

        return datetime.fromisoformat(value) if isinstance(value, str) else value

    def _import_circle_sources(self, new_tenant_id: int, list_definition_map: dict[int, int], list_entry_map: dict[int, int]) -> None:
        """Kreise aus Listen (Format 12+): Quellen über die importierten Listen und Spalten-Keys
        wiederherstellen, Mitglieder am Ziel neu rechnen. Fehlt die Liste, behält der Kreis die
        letzten Mitglieder (Quelle fehlt) - er wird nie weiter."""
        from app.services import circle_source_service

        if not self._t("circle"):
            return
        circle_source_service.restore_sources(
            self.db, new_tenant_id, self._t("circle_source"), list_map=list_definition_map, entry_map=list_entry_map,
            circle_rows=self._t("circle"), circle_map=getattr(self, "_circle_map", {}),
            derived_members=getattr(self, "_derived_circle_members", []), warnings=self.warnings,
        )
        # Hash der festen Personen über die neuen IDs (Wiederverwendung gleicher Stände, L2)
        from app.services import circle_freeze

        circle_freeze.rehash_tenant(self.db, new_tenant_id)
        self.db.commit()

    def _import_list_assignments(self, new_tenant_id: int, list_definition_map: dict[int, int], list_entry_map: dict[int, int]) -> None:
        """Zuweisungs-Journal (1.17, P3, ab Format 15, nur voller Export) und Funktions-Liste: ältere
        Archive ohne Funktions-Liste bekommen die leere System-Liste. Personen nur, die dieser Import
        selbst angelegt hat."""
        from app.services import list_profile_service

        own_ids = set(self._user_id_map.values())

        def person(reference: str | None) -> int | None:
            user_id = self.user_cache.id_for(reference)
            return user_id if user_id in own_ids else None

        list_profile_service.restore_rows(
            self.db, new_tenant_id, self._t("list_assignment"), list_map=list_definition_map, entry_map=list_entry_map, user_id_for=person,
        )
        list_profile_service.ensure_function_list(self.db, new_tenant_id)
        self.db.commit()

    def _imported_reading_circle(self, new_tenant_id: int, old_id: int | None) -> int | None:
        """Lesekreis eines importierten Protokolls. Fehlt der Kreis im Archiv, wird er nie zu «kein
        Kreis» (= weiter lesbar): ein leerer Ersatzkreis hält das Protokoll für Leser verschlossen."""
        if old_id is None:
            return None
        mapped = self._circle_map.get(old_id)
        if mapped is None:
            placeholder = Circle(tenant_id=new_tenant_id, name=f"Lesekreis (Import {old_id})")
            self.db.add(placeholder)
            self.db.flush()
            self._circle_map[old_id] = mapped = placeholder.id
            self.warnings.append(f"Lesekreis {old_id} fehlt im Export: leerer Ersatzkreis angelegt.")
        return mapped

    def _import_roles(self, new_tenant_id: int) -> None:
        """Format 9+: Rollen des Mandanten. Die Standardrollen legt der Trigger beim Anlegen des
        Mandanten an - übernommen werden Name, Beschreibung und Berechtigungen (admin bleibt fest),
        eigene Rollen werden neu angelegt. Unbekannte Berechtigungen (neuere Installation) fallen
        weg. Ältere Formate: nur Standardrollen, siehe _roles_for_user."""
        from app.core.permissions import ADMIN_ROLE_KEY

        self._role_map: dict[int, int] = {}
        used_names: set[str] = set()
        for row in self._t("tenant_role"):
            system_key = row.get("system_key")
            name = None
            if system_key != ADMIN_ROLE_KEY:
                name = (row.get("name") or "").strip() or None
                if name is None and not system_key:
                    name = "Rolle"
                if name is not None:
                    base, counter = name, 2
                    while name.lower() in used_names:
                        name, counter = f"{base} ({counter})", counter + 1
                    used_names.add(name.lower())
            role = role_service.import_role(
                self.db,
                new_tenant_id,
                system_key=system_key,
                name=name,
                description=row.get("description"),
                permissions=row.get("permissions") or [],
                require_mfa=bool(row.get("require_mfa")),
                scopes=row.get("permission_scopes") or {},
                # Höchststufe der Klassifizierung (1.15); ältere Exporte ohne Angabe: Standard der Rolle
                max_classification=_imported_max_classification(row.get("max_classification")),
            )
            self._role_map[row["id"]] = role.id
        self.db.commit()

    def _roles_for_user(self, row: dict[str, Any], tenant_id: int, legacy_code: str | None) -> list[int]:
        """Interne tenant_role-IDs für ein importiertes Konto: Format 9+ über role_refs, ältere
        Formate über den Rollencode (Standardrolle; unbekannt -> reader mit Warnung)."""
        if self.format_version >= 9:
            mapped = [self._role_map[ref] for ref in row.get("role_refs") or [] if ref in self._role_map]
            if mapped:
                return mapped
            return [role_service.system_role(self.db, tenant_id, "reader").id]
        code = legacy_code or "reader"
        try:
            return [role_service.system_role(self.db, tenant_id, code).id]
        except RuntimeError:
            self.warnings.append(f"Benutzer '{row.get('email')}': Rolle {code!r} unbekannt - als 'reader' importiert.")
            return [role_service.system_role(self.db, tenant_id, "reader").id]

    def _import_app_users(self, new_tenant_id: int) -> None:
        """Creates a login-capable account (password_hash included) in the new tenant for every
        exported user, so the tenant's members can log in on the target immediately and every
        USER_ID_COLUMNS reference below resolves.

        A user belongs to exactly one tenant, so an email that already has an account on this
        installation can NOT be linked to the new tenant: that account lives in another tenant.
        It is left completely untouched (password included), reported as a warning, and every
        reference to it resolves to nobody (UserIdentityCache.tenant_id is the new tenant)."""
        legacy_roles = self._legacy_role_codes_by_email()
        for row in self._t("app_user"):
            email = row.get("email")
            login_enabled = row.get("login_enabled", (row.get("external_identity_json") or {}).get("login_enabled", True))
            if login_enabled and self.user_cache.email_exists(email):
                self.warnings.append(
                    f"Benutzer '{email}' existiert auf dieser Installation bereits in einem anderen Mandanten - "
                    "nicht übernommen, Verknüpfungen entfallen."
                )
                continue
            if legacy_roles is not None and email not in legacy_roles:
                # Legacy export: an account that was only referenced as metadata (e.g. created_by),
                # not a member of the exported tenant. There is no tenant to put it in.
                continue
            role_code = legacy_roles[email] if legacy_roles is not None else row.get("role_id")
            role_ids = self._roles_for_user(row, new_tenant_id, role_code)
            # Tarif der Pendenzen-Bussen trägt todo_fine_transfer.restore nach (neue Tarif-IDs)
            overrides: dict[str, Any] = {"tenant_id": new_tenant_id, "login_enabled": login_enabled, "fine_tariff_group_id": None}
            if login_enabled and email:
                overrides["email"] = email.strip().lower()
            if not login_enabled:
                overrides["password_hash"] = None
            overrides["external_identity_json"] = {
                k: v for k, v in (row.get("external_identity_json") or {}).items()
                if k not in {"participant_email", "login_enabled", "merged_user_ids"}
                and not (k == "source" and v == "participant_auto")
            }
            if login_enabled and (row.get("password_hash") == REDACTED_PASSWORD_HASH_MARKER or not row.get("password_hash")):
                # Defensive: a (legacy) row without a real password hash still needs a
                # NOT NULL, properly-hashed password - a random one, so the account can't be
                # logged into until a tenant admin sets a real password (UserUpdate.password).
                overrides["password_hash"] = hash_password(secrets.token_urlsafe(32))
            # DECISION (audit finding, evaluated deliberately - not left unnoticed): if this row
            # is a real member of the exported tenant, `overrides` above does NOT touch
            # password_hash, so build_row copies the source's real bcrypt hash unchanged onto the
            # new account on this installation. That is intentional for a genuine tenant move
            # (operator exports a tenant off one installation and imports it on another): the
            # member keeps the password they already know and can log in immediately, exactly
            # like restoring a backup would. A forced reset here would actively hurt that
            # legitimate case for no clear security gain - the hash isn't being exposed to a new
            # party, it just now exists on two installations that the same tenant owns/operates.
            # A deeper mitigation (e.g. a `must_change_password` flag forcing a reset on next
            # login) was considered and rejected as out of scope for this pass: it needs a new
            # nullable-then-backfilled column, an Alembic migration, and a frontend gate on first
            # login after import - real work, and overkill for a Mittel-severity finding whose
            # actual exposure (same secret duplicated across installations the same operator
            # controls) is much smaller than a credential leaked to an outside party. If a
            # password-change-while-logged-in endpoint lands (see user_service.py), an operator
            # can already tell freshly imported members to rotate their password by convention
            # without any code change here.
            new_user = self._build(AppUser, row, overrides)
            self.db.add(new_user)
            self.db.flush()
            role_service.attach_imported_roles(self.db, new_user, role_ids)
            self._user_id_map[row["id"]] = new_user.id
            self.user_cache.set_id(str(row.get("public_id")), new_user.id)
            if self.format_version < 4:
                self.user_cache.set_id(email, new_user.id)
        self.db.commit()

    def _import_person_contacts(self, new_tenant_id: int) -> None:
        """Kontaktdaten und Verlauf (1.17, ab Format 14). Nur für Personen, die dieser Import selbst
        angelegt hat - ein Verweis auf ein Konto eines anderen Mandanten wird nie aufgelöst."""
        from app.models import PersonContact, PersonContactChange
        from app.services.person_contact_service import ALL_FIELDS, CONTACT_FIELDS, SOURCES

        own_ids = set(self._user_id_map.values())

        def person(reference: str | None) -> int | None:
            user_id = self.user_cache.id_for(reference)
            return user_id if user_id in own_ids else None

        for row in self._t("person_contact"):
            user_id = person(row.get("user_id"))
            if user_id is None:
                continue
            values = {
                field: coerce_value(PersonContact.__table__.c[field], row.get(field)) for field in CONTACT_FIELDS if row.get(field) is not None
            }
            self.db.add(PersonContact(tenant_id=new_tenant_id, user_id=user_id, updated_by=person(row.get("updated_by")), **values))
        for row in self._t("person_contact_change"):
            user_id = person(row.get("user_id"))
            # Unbekannte Felder/Quellen (fremdes oder beschädigtes Archiv) überspringen statt den Import abzubrechen
            if user_id is None or row.get("field") not in ALL_FIELDS or (row.get("source") or "import") not in SOURCES:
                continue
            extra = {}
            if row.get("changed_at") is not None:
                extra["changed_at"] = coerce_value(PersonContactChange.__table__.c.changed_at, row["changed_at"])
            self.db.add(PersonContactChange(
                tenant_id=new_tenant_id, user_id=user_id, field=row["field"], old_value=row.get("old_value"),
                new_value=row.get("new_value"), actor_id=person(row.get("actor_id")), source=row.get("source") or "import", **extra,
            ))
        self.db.commit()

    def _import_business_partners(self, new_tenant_id: int) -> None:
        """Geschäftspartner mit Rollen (1.19 GP1, ab Format 18). Nummer bleibt; Mitglieds-Partner nur,
        wenn das Mitglied mit diesem Import angelegt wurde (nie ein Konto eines anderen Mandanten).
        Unstimmige Zeilen (fremdes/beschädigtes Archiv) werden mit Warnung übersprungen statt den
        Import abzubrechen; eine IBAN ohne Kreditor-/Lieferantenrolle entfällt."""
        from datetime import datetime, timezone

        from sqlalchemy.exc import IntegrityError

        from app.services import business_partner_service
        from app.models.partner_entities import (
            IBAN_ROLES, OWN_FIELDS, PARTNER_KINDS, PARTNER_ROLES, PARTNER_SOURCES, BusinessPartner, BusinessPartnerRole,
        )

        own_ids = set(self._user_id_map.values())

        def person(reference: str | None) -> int | None:
            user_id = self.user_cache.id_for(reference)
            return user_id if user_id in own_ids else None

        self._partner_map: dict = {}
        columns = BusinessPartner.__table__.c
        for row in self._t("business_partner"):
            roles = sorted({role for role in (row.get("roles") or []) if role in PARTNER_ROLES})
            member = person(row.get("member_user_id")) if row.get("member_user_id") else None
            if (row.get("member_user_id") and member is None) or row.get("kind") not in PARTNER_KINDS:
                self.warnings.append("business_partner: Zeile übersprungen (Mitglied fehlt oder Art unbekannt).")
                continue
            # Texte durch dieselbe Prüfung wie die App (Steuer-/Bidi-Zeichen, Längen, E-Mail, IBAN)
            try:
                values = business_partner_service.normalize(
                    {key: row.get(key) for key in (*OWN_FIELDS, "iban", "note") if row.get(key) is not None}
                )
            except business_partner_service.PartnerError:
                self.warnings.append("business_partner: Zeile übersprungen (ungültige Angaben).")
                continue
            values = {key: value for key, value in values.items() if value is not None}
            number = row.get("number")
            if isinstance(number, int) and 0 < number <= business_partner_service.MAX_NUMBER:
                values["number"] = number
            values.update({key: coerce_value(columns[key], row.get(key)) for key in ("archived_at", "anonymized_at", "created_at")
                           if row.get(key) is not None})
            if values.get("iban") and not set(roles) & set(IBAN_ROLES):
                values.pop("iban")
            status = row.get("status") if row.get("status") in ("active", "archived") else "active"
            if status == "archived" and "archived_at" not in values:
                values["archived_at"] = coerce_value(columns["archived_at"], row.get("updated_at")) or datetime.now(timezone.utc)
            if status == "active":
                values.pop("archived_at", None)
            partner = BusinessPartner(
                tenant_id=new_tenant_id, kind=row["kind"], member_user_id=member, status=status,
                source=row.get("source") if row.get("source") in PARTNER_SOURCES else "manual",
                created_by=person(row.get("created_by")), updated_by=person(row.get("updated_by")), **values,
            )
            try:
                with self.db.begin_nested():
                    self.db.add(partner)
                    self.db.flush()
                    for role in roles:
                        self.db.add(BusinessPartnerRole(tenant_id=new_tenant_id, partner_id=partner.id, role=role))
                    self.db.flush()
                self._partner_map[row.get("id")] = partner.id
            except IntegrityError:
                self.warnings.append("business_partner: Zeile übersprungen (ungültige oder doppelte Angaben).")
        self.db.commit()
        self._import_payer_links(new_tenant_id, person)
        self._import_partner_crm(new_tenant_id, person)

    def _import_partner_crm(self, new_tenant_id: int, person) -> None:
        """Kundenakte (1.19 P5, ab Format 24): Ansprechpersonen nur an Firmen, Notizen an jedem Partner, beide
        über die Partnernummer im neuen Mandanten. Texte durch dieselbe Prüfung wie in der App; ein zweiter
        aktiver Hauptkontakt verliert die Markierung (nie still ein anderer). Unstimmige Zeilen mit Warnung."""
        from datetime import datetime as datetime_type

        from sqlalchemy import select as sa_select

        from app.models.partner_entities import BusinessPartner, PartnerContact, PartnerNote
        from app.services import partner_crm_service as crm

        # Anonymisierte Partner tragen keine Kundenakte (wie on_partner_anonymized): ein gebasteltes Archiv
        # darf ihnen keine Klartext-Kontakte oder Notizen anhängen (Security-Review P5)
        partners_by_number = {
            number: (partner_id, kind) for number, partner_id, kind in self.db.execute(
                sa_select(BusinessPartner.number, BusinessPartner.id, BusinessPartner.kind)
                .where(BusinessPartner.tenant_id == new_tenant_id, BusinessPartner.anonymized_at.is_(None))
            ).all()
        }

        def moment(value) -> datetime_type | None:
            try:
                return datetime_type.fromisoformat(str(value)) if value else None
            except ValueError:
                return None

        primary_seen: set[int] = set()
        for row in self._t("partner_contact"):
            target = partners_by_number.get(row.get("partner_number")) if isinstance(row, dict) and isinstance(row.get("partner_number"), int) else None
            if target is None or target[1] != "organization":
                self.warnings.append("partner_contact: Zeile übersprungen (Firma fehlt oder anonymisiert).")
                continue
            anonymized_at = moment(row.get("anonymized_at"))
            try:
                values = {} if anonymized_at else crm._clean_contact(
                    {key: row.get(key) for key in crm.CONTACT_LIMITS if row.get(key) is not None}
                )
            except crm.CrmError:
                self.warnings.append("partner_contact: Zeile übersprungen (ungültige Angaben).")
                continue
            if not anonymized_at and not (values.get("first_name") or values.get("last_name")):
                self.warnings.append("partner_contact: Zeile übersprungen (ungültige Angaben).")
                continue
            archived_at = moment(row.get("archived_at")) or anonymized_at
            primary = bool(row.get("is_primary")) and archived_at is None and target[0] not in primary_seen
            if primary:
                primary_seen.add(target[0])
            extra = {"created_at": created} if (created := moment(row.get("created_at"))) else {}
            # Alle Bedingungen der Tabelle (Längen, Name, ein Hauptkontakt) sind oben geprüft
            self.db.add(PartnerContact(
                tenant_id=new_tenant_id, partner_id=target[0], is_primary=primary, archived_at=archived_at,
                anonymized_at=anonymized_at, **values, **extra,
            ))
        for row in self._t("partner_note"):
            target = partners_by_number.get(row.get("partner_number")) if isinstance(row, dict) and isinstance(row.get("partner_number"), int) else None
            if target is None:
                self.warnings.append("partner_note: Zeile übersprungen (Partner fehlt oder anonymisiert).")
                continue
            try:
                body = crm.clean_note_body(row.get("body"))
            except crm.CrmError:
                self.warnings.append("partner_note: Zeile übersprungen (ungültige Angaben).")
                continue
            created_by = row.get("created_by")
            extra = {"created_at": created} if (created := moment(row.get("created_at"))) else {}
            self.db.add(PartnerNote(tenant_id=new_tenant_id, partner_id=target[0], body=body,
                                    created_by=person(created_by) if isinstance(created_by, str) else None, **extra))
        self.db.commit()

    def _import_payer_links(self, new_tenant_id: int, person) -> None:
        """Zahler-Zuordnungen (1.19 GP4, ab Format 21). Partner über die Nummer im neuen Mandanten,
        Mitglied nur, wenn es mit diesem Import angelegt wurde. Ein bestätigter Link an einen archivierten
        Partner oder ein zweiter bestätigter Link je Mitglied scheitert an Trigger/Index und wird mit
        Warnung übersprungen (nie still ein anderer Zahler)."""
        from datetime import date as date_type
        from datetime import datetime as datetime_type

        from sqlalchemy import select as sa_select
        from sqlalchemy.exc import DBAPIError, IntegrityError

        from app.models.partner_entities import PAYER_LINK_SOURCES, PAYER_LINK_STATUSES, BusinessPartner, PartnerPayerLink

        numbers = dict(self.db.execute(
            sa_select(BusinessPartner.number, BusinessPartner.id).where(BusinessPartner.tenant_id == new_tenant_id)
        ).all())

        def day(value) -> date_type | None:
            try:
                return date_type.fromisoformat(str(value)) if value else None
            except ValueError:
                return None

        def moment(value) -> datetime_type | None:
            try:
                return datetime_type.fromisoformat(str(value)) if value else None
            except ValueError:
                return None

        for row in self._t("partner_payer_link"):
            # Beschädigtes/fremdes Archiv: falsche Typen überspringen statt den Import abzubrechen
            if not isinstance(row, dict) or not isinstance(row.get("partner_number"), int) or not isinstance(row.get("status"), str):
                self.warnings.append("partner_payer_link: Zeile übersprungen (ungültige Angaben).")
                continue
            if row.get("member_user_id") is not None and not isinstance(row.get("member_user_id"), str):
                self.warnings.append("partner_payer_link: Zeile übersprungen (ungültige Angaben).")
                continue
            partner_id = numbers.get(row.get("partner_number"))
            member = person(row.get("member_user_id")) if row.get("member_user_id") else None
            status = row.get("status")
            valid_from = day(row.get("valid_from"))
            if partner_id is None or status not in PAYER_LINK_STATUSES or valid_from is None or (row.get("member_user_id") and member is None):
                self.warnings.append("partner_payer_link: Zeile übersprungen (Partner/Mitglied fehlt oder ungültig).")
                continue
            confirmed_at = moment(row.get("confirmed_at"))
            if status in ("confirmed", "ended") and confirmed_at is None:
                confirmed_at = moment(row.get("created_at")) or datetime_type.now().astimezone()
            link = PartnerPayerLink(
                tenant_id=new_tenant_id, member_user_id=member, partner_id=partner_id, status=status,
                source=row.get("source") if row.get("source") in PAYER_LINK_SOURCES else "manual",
                valid_from=valid_from, valid_to=day(row.get("valid_to")), confirmed_at=confirmed_at,
                confirmed_by=person(row.get("confirmed_by")),
            )
            try:
                with self.db.begin_nested():
                    self.db.add(link)
                    self.db.flush()
            except (IntegrityError, DBAPIError):
                self.warnings.append("partner_payer_link: Zeile übersprungen (ungültige oder doppelte Angaben).")
        self.db.commit()

    def _import_projects(self, new_tenant_id: int) -> dict[int, int]:
        """Projektarten und Projekte (1.19 P1, ab Format 19). Die mitgelieferten Arten legt der
        Mandanten-Trigger an; sie übernehmen die Einstellungen. Texte laufen durch dieselbe Prüfung wie in
        der App; Personen nur aus diesem Import, Partner/Kreis nur über die Zuordnungen. Ein Projekt mit Kreis
        ohne Gegenstück entfällt (sonst sähen es alle). Unstimmige Zeilen werden mit Warnung übersprungen."""
        from datetime import datetime, timezone

        from sqlalchemy.exc import IntegrityError

        from app.models.project_entities import (
            BILLING_MODES, PROJECT_STATUSES, PROJECT_TABS, PROJECT_TERMS, SYSTEM_TYPES, Project, ProjectType,
        )
        from app.services import project_service

        own_ids = set(self._user_id_map.values())

        def person(reference: str | None) -> int | None:
            user_id = self.user_cache.id_for(reference) if reference else None
            return user_id if user_id in own_ids else None

        circles = getattr(self, "_circle_map", {})
        system_keys = {key for key, _term, _time in SYSTEM_TYPES}
        existing = {row.system_key: row for row in self.db.scalars(select(ProjectType).where(ProjectType.tenant_id == new_tenant_id))
                    if row.system_key is not None}
        type_map: dict[int, int] = {}
        for row in self._t("project_type"):
            try:
                name = project_service.clean_text("name", row.get("name"), limit_key="type_name")
            except project_service.ProjectError:
                name = None
            key = row.get("system_key") if row.get("system_key") in system_keys else None
            if key is None and name is None:
                self.warnings.append("project_type: Zeile übersprungen (ohne Namen).")
                continue
            values = {
                "name": name, "term": row.get("term") if row.get("term") in PROJECT_TERMS else "project",
                "tabs": [tab for tab in PROJECT_TABS if tab in set(row.get("tabs") or [])] or list(PROJECT_TABS),
                "time_enabled": bool(row.get("time_enabled")), "approval_required": bool(row.get("approval_required")),
                "project_required_for_time": bool(row.get("project_required_for_time")),
                "default_circle_id": circles.get(row.get("default_circle_id")) if row.get("default_circle_id") else None,
                "archived_at": coerce_value(ProjectType.__table__.c["archived_at"], row.get("archived_at")) if row.get("archived_at") else None,
                "sort_index": row.get("sort_index") if isinstance(row.get("sort_index"), int) and 0 <= row["sort_index"] <= 10000 else 0,
            }
            if row.get("default_circle_id") and values["default_circle_id"] is None:
                # Standard-Kreis ohne Gegenstück: Art ohne Vorgabe, neue Projekte wählen den Kreis selbst
                self.warnings.append("project_type: Standard-Kreis fehlt, Vorgabe entfernt.")
            target = existing.get(key) if key else None
            if target is None:
                target = ProjectType(tenant_id=new_tenant_id, system_key=key, **values)
                self.db.add(target)
            else:
                for column, value in values.items():
                    setattr(target, column, value)
            self.db.flush()
            type_map[row.get("id")] = target.id
        fallback = existing.get("general")
        project_map: dict[int, int] = {}
        columns = Project.__table__.c
        for row in self._t("project"):
            type_id = type_map.get(row.get("project_type_id")) or (fallback.id if fallback is not None else None)
            circle_id = circles.get(row.get("circle_id")) if row.get("circle_id") else None
            if type_id is None or (row.get("circle_id") and circle_id is None):
                self.warnings.append("project: Zeile übersprungen (Art oder Kreis fehlt).")
                continue
            try:
                values = {
                    "title": project_service.clean_text("title", row.get("title"), required=True),
                    "location": project_service.clean_text("location", row.get("location")),
                    "description": project_service.clean_text("description", row.get("description"), multiline=True),
                    "closed_reason": project_service.clean_text("reason", row.get("closed_reason"), multiline=True),
                    "reopened_reason": project_service.clean_text("reason", row.get("reopened_reason"), multiline=True),
                    "tags": project_service.clean_tags(row.get("tags") if isinstance(row.get("tags"), list) else []),
                }
            except project_service.ProjectError:
                self.warnings.append("project: Zeile übersprungen (ungültige Angaben).")
                continue
            status = row.get("status") if row.get("status") in PROJECT_STATUSES else "planned"
            number = row.get("number")
            if isinstance(number, int) and 0 < number <= project_service.MAX_NUMBER:
                values["number"] = number
            for key in ("start_date", "end_date", "closed_at", "reopened_at", "archived_at", "created_at"):
                if row.get(key) is not None:
                    values[key] = coerce_value(columns[key], row.get(key))
            if status in ("closed", "cancelled"):
                values.setdefault("closed_at", values.get("created_at") or datetime.now(timezone.utc))
            else:
                values.pop("closed_at", None)
                values.pop("archived_at", None)
            for key, maximum in (("budget_minutes", project_service.MAX_BUDGET_MINUTES), ("budget_rappen", project_service.MAX_BUDGET_RAPPEN)):
                value = row.get(key)
                values[key] = value if isinstance(value, int) and 0 <= value <= maximum else None
            classification = row.get("classification")
            classification_min = row.get("classification_min")
            project = Project(
                tenant_id=new_tenant_id, project_type_id=type_id, status=status, circle_id=circle_id,
                billing_mode=row.get("billing_mode") if row.get("billing_mode") in BILLING_MODES else "none",
                classification=classification if isinstance(classification, int) and 0 <= classification <= 2 else 1,
                classification_min=classification_min if isinstance(classification_min, int) and 0 <= classification_min <= 2 else 0,
                leader_user_id=person(row.get("leader_user_id")), deputy_user_id=person(row.get("deputy_user_id")),
                partner_id=getattr(self, "_partner_map", {}).get(row.get("partner_id")) if row.get("partner_id") else None,
                closed_by=person(row.get("closed_by")), reopened_by=person(row.get("reopened_by")),
                created_by=person(row.get("created_by")), updated_by=person(row.get("updated_by")), **values,
            )
            try:
                with self.db.begin_nested():
                    self.db.add(project)
                    self.db.flush()
            except IntegrityError:
                self.warnings.append("project: Zeile übersprungen (ungültige oder doppelte Angaben).")
                continue
            project_map[row.get("id")] = project.id
        # Notizen der Akte (ab Format 23): nur zu Projekten dieses Imports, Text mit derselben Prüfung wie in der App
        from app.models.project_entities import ProjectNote

        note_columns = ProjectNote.__table__.c
        for row in self._t("project_note"):
            project_id = project_map.get(row.get("project_id"))
            if project_id is None:
                continue
            try:
                body = project_service.clean_text("body", row.get("body"), limit_key="note", required=True, multiline=True)
            except project_service.ProjectError:
                self.warnings.append("project_note: Zeile übersprungen (ungültige Angaben).")
                continue
            note = ProjectNote(tenant_id=new_tenant_id, project_id=project_id, body=body, author_user_id=person(row.get("author_user_id")))
            if row.get("created_at") is not None:
                note.created_at = coerce_value(note_columns["created_at"], row.get("created_at"))
            try:
                with self.db.begin_nested():
                    self.db.add(note)
                    self.db.flush()
            except IntegrityError:
                self.warnings.append("project_note: Zeile übersprungen (ungültige Angaben).")
        self.db.commit()
        return project_map

    def _import_time(self, new_tenant_id: int) -> None:
        """Zeiterfassung (1.19 P6, ab Format 20). Tätigkeiten, Sätze, Rundung, Einträge, Monatssperren. Personen nur
        aus diesem Import, Projekt/Partner/Tätigkeit nur über die Zuordnungen dieses Imports - nie IDs aus dem
        Archiv. Werte prüft dieselbe Regel wie in der App (``time_math``, CHECKs); unstimmige Zeilen werden mit
        Warnung übersprungen. Einträge vor den Sperren (der Guard verbietet Einträge in gesperrten Monaten)."""
        from sqlalchemy.exc import DBAPIError, IntegrityError

        from app.models.time_entities import TIME_STATUSES, ActivityRate, ActivityType, TimeEntry, TimePeriodLock, TimeSettings
        from app.services import time_math, time_service

        own_ids = set(self._user_id_map.values())

        def person(reference: Any) -> int | None:
            user_id = self.user_cache.id_for(reference) if reference else None
            return user_id if user_id in own_ids else None

        def ok_int(value: Any, low: int, high: int) -> bool:
            return type(value) is int and low <= value <= high

        def save(row: Any, table: str) -> bool:
            savepoint = self.db.begin_nested()
            try:
                self.db.add(row)
                self.db.flush()
            except (IntegrityError, DBAPIError):
                savepoint.rollback()
                self.warnings.append(f"{table}: Zeile übersprungen (ungültige oder doppelte Angaben).")
                return False
            savepoint.commit()
            return True

        for row in self._t("time_settings")[:1]:
            unit = row.get("rounding_unit") if row.get("rounding_unit") in time_math.ROUNDING_UNITS else time_math.DEFAULT_ROUNDING_UNIT
            # «Text ist Pflicht»/Wochen-Erinnerung ab Migration 2470; ältere Exporte: Vorgaben
            save(TimeSettings(tenant_id=new_tenant_id, rounding_unit=unit, text_required=row.get("text_required") is True,
                              week_reminder=row.get("week_reminder") is not False), "time_settings")
        projects = getattr(self, "_project_map", {})
        partners = getattr(self, "_partner_map", {})
        activity_map: dict[Any, int] = {}
        for row in self._t("activity_type"):
            try:
                name = time_service.clean_text("name", row.get("name"), limit_key="name", required=True)
            except time_service.TimeError:
                self.warnings.append("activity_type: Zeile übersprungen (ungültiger Name).")
                continue
            rate = row.get("rate_rappen")
            activity = ActivityType(
                tenant_id=new_tenant_id, name=name, billable_default=bool(row.get("billable_default", True)),
                rate_rappen=rate if ok_int(rate, 0, time_math.MAX_RATE_RAPPEN) else 0,
                sort_index=row.get("sort_index") if ok_int(row.get("sort_index"), 0, 10000) else 0,
                archived_at=coerce_value(ActivityType.__table__.c["archived_at"], row.get("archived_at")) if row.get("archived_at") else None,
                created_by=person(row.get("created_by")), updated_by=person(row.get("updated_by")),
            )
            if save(activity, "activity_type"):
                activity_map[row.get("id")] = activity.id
                if isinstance(row.get("income_account_id"), int):
                    self._activity_account_rows = [*getattr(self, "_activity_account_rows", []), (activity.id, row["income_account_id"])]
        for row in self._t("activity_rate"):
            activity_id = activity_map.get(row.get("activity_type_id"))
            project_id = projects.get(row.get("project_id")) if row.get("project_id") else None
            partner_id = partners.get(row.get("partner_id")) if row.get("partner_id") else None
            if activity_id is None or (row.get("project_id") and project_id is None) or (row.get("partner_id") and partner_id is None) \
                    or not ok_int(row.get("rate_rappen"), 0, time_math.MAX_RATE_RAPPEN) or not row.get("valid_from"):
                self.warnings.append("activity_rate: Zeile übersprungen (Bezug fehlt oder ungültig).")
                continue
            save(ActivityRate(tenant_id=new_tenant_id, activity_type_id=activity_id, project_id=project_id, partner_id=partner_id,
                              valid_from=coerce_value(ActivityRate.__table__.c["valid_from"], row.get("valid_from")),
                              rate_rappen=row["rate_rappen"], created_by=person(row.get("created_by"))), "activity_rate")
        columns = TimeEntry.__table__.c
        from app.models.project_entities import Project

        closed_projects = set(self.db.scalars(select(Project.id).where(
            Project.tenant_id == new_tenant_id, Project.status == "closed"))) if projects else set()
        for row in self._t("time_entry"):
            project_id = projects.get(row.get("project_id"))
            if project_id in closed_projects and row.get("status") in ("draft", "submitted", "rejected"):
                # Offene Zeit an einem abgeschlossenen Projekt ist ungültig (Migration 2470, entstand nur vor dem Fix)
                self.warnings.append("time_entry: offener Eintrag an abgeschlossenem Projekt übersprungen.")
                continue
            activity_id = activity_map.get(row.get("activity_type_id"))
            minutes, unit, rounded = row.get("minutes"), row.get("rounding_unit"), row.get("rounded_minutes")
            status = row.get("status")
            if project_id is None or activity_id is None or status not in TIME_STATUSES or not ok_int(minutes, 1, 1440) \
                    or unit not in time_math.ROUNDING_UNITS or not ok_int(rounded, 0, 1440) or not row.get("work_date") \
                    or not ok_int(row.get("rate_rappen"), 0, time_math.MAX_RATE_RAPPEN):
                self.warnings.append("time_entry: Zeile übersprungen (Bezug fehlt oder ungültig).")
                continue
            try:
                name = time_service.clean_text("person_name", row.get("person_name"), limit_key="name", required=True) or "?"
                description = time_service.clean_text("description", row.get("description"), limit_key="description", multiline=True)
                reject_reason = time_service.clean_text("reason", row.get("reject_reason"), limit_key="reason", multiline=True)
                correction_reason = time_service.clean_text("reason", row.get("correction_reason"), limit_key="reason", multiline=True)
            except time_service.TimeError:
                self.warnings.append("time_entry: Zeile übersprungen (ungültige Angaben).")
                continue
            try:
                values = {key: coerce_value(columns[key], row.get(key)) if row.get(key) is not None else None
                          for key in ("work_date", "start_time", "end_time", "submitted_at", "decided_at", "corrected_at", "billed_at",
                                      "created_at")}
            except (TypeError, ValueError):
                self.warnings.append("time_entry: Zeile übersprungen (ungültige Datums- oder Zeitangabe).")
                continue
            # Dieselben Regeln wie die CHECKs vorab (eine verletzte Regel überspringt nur die Zeile)
            start, end, pause = values["start_time"], values["end_time"], row.get("break_minutes")
            span_ok = (start is None and end is None and pause is None) or (
                start is not None and end is not None and end > start and (pause is None or ok_int(pause, 0, 1440))
                and minutes == (end.hour * 60 + end.minute) - (start.hour * 60 + start.minute) - (pause or 0)
                and not (start.second or end.second or start.microsecond or end.microsecond))
            status_ok = (status not in ("approved", "billed") or values["decided_at"] is not None) \
                and ((status == "rejected") == (reject_reason is not None)) and ((status == "billed") == (values["billed_at"] is not None))
            if rounded % unit or abs(rounded - minutes) >= unit or not span_ok or not status_ok:
                self.warnings.append("time_entry: Zeile übersprungen (Rundung, Zeitspanne oder Status unstimmig).")
                continue
            billable = bool(row.get("billable", True))
            if status == "billed":
                # Rechnungen reisen nicht mit (1.19 P8): «verrechnet» gibt es nur mit aktiver Leistung (HX016). Die Zeit kommt
                # als freigegeben und nicht verrechenbar herein - nie ein zweites Mal verrechenbar
                status, billable = "approved", False
                values["billed_at"] = None
            entry = TimeEntry(
                tenant_id=new_tenant_id, person_user_id=person(row.get("person_user_id")), person_name=name,
                entered_by=person(row.get("entered_by")), project_id=project_id, activity_type_id=activity_id, minutes=minutes,
                break_minutes=pause,
                rounding_unit=unit, rounded_minutes=rounded, billable=billable,
                rate_rappen=row["rate_rappen"],
                description=description, status=status, reject_reason=reject_reason,
                correction_reason=correction_reason if values["corrected_at"] else None,
                submitted_by=person(row.get("submitted_by")), decided_by=person(row.get("decided_by")),
                corrected_by=person(row.get("corrected_by")), **{key: value for key, value in values.items() if value is not None},
            )
            if values["corrected_at"] and correction_reason is None:
                entry.corrected_at = None
            save(entry, "time_entry")
        self._import_project_charges(new_tenant_id, projects, person, save)
        for row in self._t("time_period_lock"):
            month = coerce_value(TimePeriodLock.__table__.c["month"], row.get("month")) if row.get("month") else None
            if month is None:
                continue
            save(TimePeriodLock(tenant_id=new_tenant_id, month=month, locked_by=person(row.get("locked_by"))), "time_period_lock")
        self.db.commit()

    def _import_activity_accounts(self) -> None:
        """Ertragskonto je Tätigkeit nach dem Kontenplan zuordnen; ein Konto, das dieser Import nicht angelegt hat (oder
        das kein gültiges Ertragskonto ist), bleibt leer = Konto der Verrechnung (mit Warnung)."""
        from sqlalchemy.exc import DBAPIError

        from app.models.time_entities import ActivityType

        category_map: dict[int, int] = getattr(self, "_ledger_category_map", {}) or {}
        for activity_id, old_account in getattr(self, "_activity_account_rows", []):
            new_account = category_map.get(old_account)
            activity = self.db.get(ActivityType, activity_id)
            if activity is None or new_account is None:
                self.warnings.append("activity_type: Ertragskonto nicht übernommen (Konto fehlt im Import).")
                continue
            savepoint = self.db.begin_nested()
            try:
                activity.income_account_id = new_account
                self.db.flush()
            except DBAPIError:
                savepoint.rollback()
                self.warnings.append("activity_type: Ertragskonto nicht übernommen (kein gültiges Ertragskonto).")
                continue
            savepoint.commit()

    def _import_project_charges(self, new_tenant_id: int, projects: dict, person, save) -> None:
        """Positionen von Hand (1.19 P8, ab Format 22). Verrechnete kommen als nicht verrechenbar (Rechnungen reisen nicht mit).
        Betrag rechnet hocX neu (CHECK), ungültige Zeilen mit Warnung übersprungen."""
        from app.models.billing_entities import CHARGE_KINDS, CHARGE_UNITS, ProjectCharge
        from app.services import project_billing_math

        columns = ProjectCharge.__table__.c
        for row in self._t("project_charge"):
            project_id = projects.get(row.get("project_id"))
            quantity, unit_rappen = row.get("quantity_hundredths"), row.get("unit_rappen")
            description = " ".join(str(row.get("description") or "").split())[:200]
            try:
                amount = project_billing_math.charge_amount_rappen(quantity, unit_rappen)
                charge_date = coerce_value(columns["charge_date"], row.get("charge_date")) if row.get("charge_date") else None
            except (TypeError, ValueError):
                amount, charge_date = None, None
            if project_id is None or amount is None or charge_date is None or not description \
                    or row.get("kind") not in CHARGE_KINDS or row.get("unit") not in CHARGE_UNITS:
                self.warnings.append("project_charge: Zeile übersprungen (Bezug fehlt oder ungültig).")
                continue
            vat_code = row.get("vat_code") if isinstance(row.get("vat_code"), str) else None
            save(ProjectCharge(
                tenant_id=new_tenant_id, project_id=project_id, kind=row["kind"], charge_date=charge_date, description=description,
                quantity_hundredths=quantity, unit=row["unit"], unit_rappen=unit_rappen, amount_rappen=amount, vat_code=vat_code,
                billable=bool(row.get("billable", True)) and row.get("billed_at") is None,
                created_by=person(row.get("created_by")), updated_by=person(row.get("updated_by")),
            ), "project_charge")

    def _import_participants(self, tenant_id: int) -> dict[int, int]:
        if self.format_version >= 4:
            return dict(self._user_id_map)
        # Alte Archive enthielten Stammdaten und Zugang als getrennte Zeilen.
        id_map: dict[int, int] = {}
        for row in self._t("participant"):
            user_id = self.user_cache.id_for(row.get("app_user_id"))
            user = self.db.get(AppUser, user_id) if user_id is not None else None
            if user is None:
                user = self._build(AppUser, row, {"tenant_id": tenant_id, "login_enabled": False, "password_hash": None, "fine_tariff_group_id": None})
                self.db.add(user)
                self.db.flush()
                role_service.assign_default_role(self.db, user)
            else:
                for field in ("first_name", "last_name", "display_name", "email", "is_active", "joined_at", "left_at"):
                    if field in row:
                        setattr(user, field, coerce_value(AppUser.__table__.c[field], row[field]))
                if row.get("public_id"):
                    self._public_id_map[str(row["public_id"])] = str(user.public_id)
            self.db.flush()
            id_map[row["id"]] = user.id
        self.db.commit()
        return id_map

    def _import_user_mfa_factors(self) -> None:
        """Restore member MFA configuration, merging safely into existing target users."""
        exported_users = {str(row.get("public_id")) if self.format_version >= 4 else row.get("email"): row for row in self._t("app_user")}
        imported_factor_types: dict[int, set[str]] = {}

        for row in self._t("user_mfa_factor"):
            email = row.get("user_id")
            user_id = self.user_cache.id_for(email)
            if user_id is None:
                self._warn_missing_user("user_mfa_factor", email)
                continue

            factor_type = row.get("factor_type")
            existing = self.db.query(UserMfaFactor).filter(UserMfaFactor.user_id == user_id).all()
            if factor_type == "totp":
                secret = row.get("totp_secret")
                if not secret:
                    self.warnings.append(f"MFA von '{email}': TOTP-Secret fehlt - Faktor übersprungen.")
                    continue
                if any(f.factor_type == "totp" and f.secret_encrypted and decrypt_secret(f.secret_encrypted) == secret for f in existing):
                    imported_factor_types.setdefault(user_id, set()).add("totp")
                    continue
                overrides = {"user_id": user_id, "secret_encrypted": encrypt_secret(secret)}
            elif factor_type == "webauthn":
                credential_id = row.get("webauthn_credential_id")
                collision = self.db.query(UserMfaFactor).filter(
                    UserMfaFactor.webauthn_credential_id == credential_id
                ).first()
                if collision is not None:
                    if collision.user_id == user_id:
                        imported_factor_types.setdefault(user_id, set()).add("webauthn")
                    else:
                        self.warnings.append(
                            f"MFA von '{email}': Passkey-Credential ist bereits einem anderen Benutzer zugeordnet - Faktor übersprungen."
                        )
                    continue
                overrides = {"user_id": user_id, "secret_encrypted": None}
            else:
                self.warnings.append(f"MFA von '{email}': Unbekannter Faktor-Typ '{factor_type}' - Faktor übersprungen.")
                continue

            self.db.add(self._build(UserMfaFactor, row, overrides))
            imported_factor_types.setdefault(user_id, set()).add(factor_type)

        self.db.flush()
        for email, user_row in exported_users.items():
            user_id = self.user_cache.id_for(email)
            preferred = user_row.get("preferred_mfa_factor_type")
            if user_id is None or preferred not in imported_factor_types.get(user_id, set()):
                continue
            user = self.db.get(AppUser, user_id)
            if user is not None:
                user.preferred_mfa_factor_type = preferred
                self.db.add(user)
        self.db.commit()

    def _import_tenant_domains(self, new_tenant_id: int) -> None:
        """Restores verified custom domains with their original verification_token/status/
        verified_at unchanged - a tenant import reconstructs the source tenant 1:1, and a
        domain already verified on the source (its DNS TXT record already holds this exact
        token) should stay verified on the target rather than forcing the admin through
        domain verification again. `domain` is globally unique across the whole
        installation among active domains (uq_tenant_domain_active_domain, Migration 0129), so a domain already active - by hocX
        itself (settings.traefik_domain/traefik_abgabebox_domain) or by any tenant already
        on this installation, e.g. re-importing an export while the source tenant still
        exists here - is skipped with a warning rather than failing the whole import.
        Mirrors TenantService.create_domain's reserved-domain check and its
        traefik_config_service.regenerate() call after any active domain changes."""
        needs_traefik_regenerate = False
        for row in self._t("tenant_domain"):
            data = self._resolve_row("tenant_domain", row)
            domain = data.get("domain")
            if not domain or not domain_verification_service.is_valid_domain_format(domain):
                self.warnings.append(f"Domain '{domain}' hat ein ungültiges Format und wurde nicht importiert.")
                continue
            # Systemdomains und Subdomains der Admin-Domain (SEC-AUTH-001)
            if traefik_config_service.is_reserved_domain(domain):
                self.warnings.append(f"Domain '{domain}' ist durch die Installation selbst belegt, wurde nicht importiert.")
                continue
            if self.db.query(TenantDomain).filter(TenantDomain.domain == domain, TenantDomain.status == "active").first() is not None:
                self.warnings.append(f"Domain '{domain}' ist auf dieser Installation bereits vergeben, wurde nicht importiert.")
                continue
            new_row = self._build(TenantDomain, data, {"tenant_id": new_tenant_id})
            self.db.add(new_row)
            if data.get("status") == "active":
                needs_traefik_regenerate = True
        self.db.commit()
        if needs_traefik_regenerate:
            traefik_config_service.regenerate(self.db)

    # ── generic single-tenant-scoped table import ────────────────────────

    def _import_simple(self, model: type, rows: list[dict[str, Any]], table_name: str, overrides: dict[str, Any]) -> dict[int, int]:
        id_map: dict[int, int] = {}
        for row in rows:
            data = self._resolve_row(table_name, row)
            new_row = self._build(model, data, overrides)
            self.db.add(new_row)
            self.db.flush()
            id_map[row["id"]] = new_row.id
        self.db.commit()
        return id_map

    # ── structure tables with extra remapping ────────────────────────────

    def _import_element_definitions(
        self, new_tenant_id: int, *, participant_map, event_map, list_definition_map, list_entry_map, finance_account_map,
    ) -> dict[int, int]:
        id_map: dict[int, int] = {}
        for row in self._t("element_definition"):
            data = self._resolve_row("element_definition", row)
            new_row = self._build(ElementDefinition, data, {
                "tenant_id": new_tenant_id,
                "configuration_json": remap_element_definition_config(
                    data.get("configuration_json"), participant_map=participant_map, event_map=event_map,
                    list_definition_map=list_definition_map, list_entry_map=list_entry_map,
                    finance_account_map=finance_account_map,
                ),
            })
            self.db.add(new_row)
            self.db.flush()
            id_map[row["id"]] = new_row.id
        self.db.commit()
        return id_map

    def _scan_restored(self, key: str) -> tuple[bytes, str]:
        content = get_object_store().get_bytes(MAIN, key)
        return content, scanner.scan_bytes(content, host=settings.clamav_host, port=settings.clamav_port)

    def _checked_profile_image(self, key: str | None, *, new_tenant_id: int) -> str | None:
        """Vereinslogo wie beim Upload (Security-Audit 2026-11-28, C-05): Virenprüfung, Pillow-
        Prüfung und Neukodierung als PNG (tenant_service._normalize_tenant_profile_image). Sonst
        ohne Logo importieren, mit Hinweis."""
        if key is None:
            return None
        from app.services.tenant_service import _normalize_tenant_profile_image

        content, status = self._scan_restored(key)
        normalized = None
        if status == "clean":
            try:
                normalized = _normalize_tenant_profile_image(content)
            except HTTPException:
                normalized = None
        get_object_store().delete(self.db, MAIN, key)
        if normalized is None:
            self.warnings.append(
                "Vereinslogo wurde nicht übernommen (Virenprüfung nicht bestanden bzw. nicht möglich oder kein gültiges Bild)."
            )
            return None
        upload_prefix = Path(settings.upload_root).resolve().relative_to(Path(settings.storage_root).resolve()).as_posix()
        target = new_object_key(upload_prefix, "tenant-profiles", filename=f"tenant-{new_tenant_id}.png")
        get_object_store().put_bytes(self.db, MAIN, target, normalized, content_type="image/png")
        return target

    def _checked_asset(self, key: str, *, kind: str, label: str) -> dict[str, Any] | None:
        """Document-Studio-Asset wie beim Upload (documents/assets.py, Security-Audit 2026-11-28,
        C-04/C-05): Bild per Pillow (nur PNG/JPEG/WebP, MIME aus dem Inhalt) bzw. Schrift per
        fontTools, Virenprüfung (nur «clean»). Sonst übersprungen, mit Hinweis. Rückgabe: Spalten,
        die nie aus dem Manifest kommen."""
        from app.documents import assets as asset_service

        content, status = self._scan_restored(key)
        values: dict[str, Any] | None = None
        if status == "clean":
            try:
                if kind == "image":
                    mime_type, _suffix, width, height = asset_service._validated_image(content)
                    values = {"mime_type": mime_type, "width_px": width, "height_px": height, "font_family": None}
                else:
                    suffix = Path(key).suffix.lower()
                    if suffix in asset_service.FONT_SUFFIXES:
                        values = {"mime_type": asset_service.FONT_SUFFIXES[suffix], "font_family": asset_service.font_family_of(content)}
            except Exception:  # noqa: BLE001 - jede Pillow-/fontTools-Ausnahme heisst «ungültige Datei», wie beim Upload
                values = None
        if values is None:
            get_object_store().delete(self.db, MAIN, key)
            reason = "Virenprüfung nicht bestanden bzw. nicht möglich" if status != "clean" else "keine gültige Datei"
            self.warnings.append(f"Dokument-Asset '{label}': {reason}, übersprungen.")
            return None
        return {**values, "file_size_bytes": len(content)}

    def _restore_asset(self, new_tenant_id: int, data: dict[str, Any], *, kind: str, category: str) -> DocumentAsset | None:
        path = self._restore_file(data.get("storage_path"), root=settings.storage_root, new_tenant_id=new_tenant_id, subdir="document_assets")
        if path is None:
            self.warnings.append(f"Dokument-Asset '{data.get('name')}': Datei fehlte im Export, übersprungen.")
            return None
        if kind not in ("image", "font"):
            kind = "image"
        checked = self._checked_asset(path, kind=kind, label=str(data.get("name") or kind))
        if checked is None:
            return None
        asset = self._build(DocumentAsset, {**data, "kind": kind, "category": category}, {"tenant_id": new_tenant_id, "storage_path": path, **checked})
        self.db.add(asset)
        self.db.flush()
        return asset

    def _import_document_brands(self, new_tenant_id: int) -> dict[str, int]:
        """Assets und Brand-Profile (Document Studio). Ältere Archive: Hausstile (Format 5/6)
        und TeX-basierte Dokumentvorlagen (Format ≤ 4) werden wie in Migration 0118 bzw. 0115
        in Brand-Profile übersetzt (app.documents.legacy).
        Rückgabe: "brand:<alte id>", "revision:<alte id>", "style:<alte id>",
        "template:<alte document_template-id>" → neue ID."""
        from app.documents import assets as asset_service
        from app.documents import brand_service
        from app.documents.legacy import brand_tokens_from_legacy, brand_tokens_from_style, has_custom_slots, legacy_part_refs

        id_map: dict[str, int] = {}
        default_brand: int | None = None
        for row in self._t("document_asset"):
            data = self._resolve_row("document_asset", row)
            self._restore_asset(new_tenant_id, data, kind=data.get("kind") or "image", category=data.get("category") or ("font" if data.get("kind") == "font" else "image"))
        for row in self._t("document_brand"):
            data = self._resolve_row("document_brand", row)
            brand = self._build(DocumentBrand, data, {"tenant_id": new_tenant_id, "is_default": False})
            self.db.add(brand)
            self.db.flush()
            id_map[f"brand:{row['id']}"] = brand.id
            if row.get("is_default"):
                default_brand = brand.id
        for row in self._t("document_brand_revision"):
            data = self._resolve_row("document_brand_revision", row)
            brand_id = id_map.get(f"brand:{data.get('brand_id')}")
            if brand_id is None:
                continue
            revision = self._build(DocumentBrandRevision, data, {"brand_id": brand_id, "tokens_json": self._checked_brand_tokens(new_tenant_id, data)})
            self.db.add(revision)
            self.db.flush()
            id_map[f"revision:{row['id']}"] = revision.id

        # Format 5/6: Hausstile und ihre Assets
        for row in self._t("document_style_asset"):
            data = self._resolve_row("document_style_asset", row)
            self._restore_asset(new_tenant_id, data, kind=data.get("kind") or "image", category="font" if data.get("kind") == "font" else "image")
        for row in self._t("document_style"):
            data = self._resolve_row("document_style", row)
            tokens = brand_tokens_from_style(data.get("style_key"), self._remap_public_refs(data.get("tokens_json") or {}))
            brand = brand_service.create_brand(self.db, new_tenant_id, name=data.get("name") or "Brand", tokens=self._valid_brand_tokens(new_tenant_id, tokens))
            id_map[f"style:{row['id']}"] = brand.id
            if row.get("is_default") and default_brand is None:
                default_brand = brand.id

        # Format ≤ 4: TeX-Dokumentvorlagen übersetzen, Bild-/Schrift-Parts übernehmen
        parts = {row["id"]: row for row in self._t("document_template_part")}
        restored: dict[tuple[int, str], DocumentAsset] = {}
        lost_slots = False
        for row in self._t("document_template") if self.format_version <= 4 else []:
            config = row.get("configuration_json") or {}
            lost_slots = lost_slots or has_custom_slots(config)
            role_ids: dict[str, str] = {}
            for role, part_id in legacy_part_refs(config).items():
                part = parts.get(part_id)
                kind = "font" if role.startswith("font_") else "image"
                if part is None:
                    continue
                key = (part_id, kind)
                if key not in restored:
                    path = self._restore_file(part.get("storage_path"), root=settings.storage_root, new_tenant_id=new_tenant_id, subdir="document_assets")
                    if path is None:
                        continue
                    checked = self._checked_asset(path, kind=kind, label=str(part.get("name") or kind))
                    if checked is None:
                        continue  # unlesbare Schrift/Grafik: Brand nutzt Hausschrift bzw. kein Bild
                    asset = DocumentAsset(tenant_id=new_tenant_id, kind=kind, category="font" if kind == "font" else ("logo" if role == "logo" else "image"), name=part.get("name") or kind, original_name=Path(path).name, storage_path=path, **checked)
                    self.db.add(asset)
                    self.db.flush()
                    restored[key] = asset
                role_ids[role] = str(restored[key].public_id)
            tokens = brand_tokens_from_legacy(config, role_ids)
            brand = brand_service.create_brand(self.db, new_tenant_id, name=row.get("name") or "Brand", tokens=self._valid_brand_tokens(new_tenant_id, tokens))
            id_map[f"template:{row['id']}"] = brand.id
            if row.get("is_default") and default_brand is None:
                default_brand = brand.id
        if lost_slots:
            self.warnings.append("Eigener Vorlagen-Code (TeX) wird nicht mehr unterstützt und wurde nicht übernommen; Farben, Schrift, Varianten, Logo und Fussbild sind als Brand-Profil importiert.")

        if default_brand is not None:
            brand_service._set_default(self.db, new_tenant_id, self.db.get(DocumentBrand, default_brand))
        self.db.flush()
        brand_service.ensure_default_brand(self.db, new_tenant_id)
        self.db.commit()
        return id_map

    def _checked_brand_tokens(self, new_tenant_id: int, data: dict[str, Any]) -> dict[str, Any]:
        """Tokens einer importierten Brand-Revision gegen das Schema prüfen (STUDIO-011). Ungültige
        Tokens werden durch Standardwerte ersetzt (wie beim Laden, brand_service.tokens_of) und
        gemeldet, statt erst Bibliothek und Export scheitern zu lassen."""
        from app.documents.brand import BrandTokens, parse_tokens

        raw = self._remap_public_refs(data.get("tokens_json") or {})
        try:
            tokens = parse_tokens(raw)
        except ValueError as exc:
            self.warnings.append(f"Brand-Revision {data.get('revision')} eines Brand-Profils war ungültig und wurde durch Standardwerte ersetzt: {exc}")
            tokens = BrandTokens()
        return self._valid_brand_tokens(new_tenant_id, tokens).model_dump(mode="json")

    def _valid_brand_tokens(self, new_tenant_id: int, tokens: Any) -> Any:
        """Asset-Referenzen, deren Datei fehlte, entfernen (sonst lehnt das Brand-Profil sie ab)."""
        from app.documents import assets as asset_service
        from app.documents.brand import BrandTokens

        found = asset_service.assets_by_ids(self.db, new_tenant_id, tokens.asset_ids())
        data = tokens.model_dump(mode="json")
        for key in ("logo", "logo_alt", "letterhead", "background", "watermark", "footer_image"):
            value = data["assets"].get(key)
            if value and uuid.UUID(value) not in found:
                data["assets"][key] = None
        data["assets"]["images"] = [item for item in data["assets"].get("images", []) if uuid.UUID(item["asset_id"]) in found]
        for role in ("body", "heading"):
            choice = data["typography"][role]
            choice["asset_ids"] = [value for value in choice.get("asset_ids", []) if uuid.UUID(value) in found]
            if not choice["asset_ids"] and not choice.get("builtin"):
                choice["builtin"] = "inter"
        return BrandTokens.model_validate(data)

    def _import_document_templates(self, new_tenant_id: int, template_map: dict[int, int], brand_map: dict[str, int]) -> dict[str, int]:
        """Komponenten, Mandantenvorlagen samt Revisionen und Zuweisungen (Format 7). Ältere
        Archive: Rezepte (Format 5/6) werden zu Mandantenvorlagen (app.documents.legacy), die
        Hausstil-Wahl einer Protokollvorlage zu einer Brand-Zuweisung.
        Rückgabe: "template:<alte id>", "revision:<alte id>", "recipe:<alte id>" → neue ID."""
        from app.documents.layout import TemplateContent, content_json, parse_content
        from app.documents.legacy import content_from_recipe
        from app.documents.hashing import json_hash
        from app.documents import template_service

        id_map: dict[str, int] = {}
        system = {row.system_key: row.id for row in self.db.scalars(select(DocumentTemplate).where(DocumentTemplate.tenant_id.is_(None))).all()}
        for row in self._t("document_component"):
            data = self._resolve_row("document_component", row)
            try:
                node = template_service.parse_component_node(self._remap_public_refs(data.get("node_json") or {})).model_dump(mode="json")
            except ValueError as exc:
                self.warnings.append(f"Komponente '{data.get('name')}' ist ungültig und wurde nicht übernommen: {exc}")
                continue
            self.db.add(self._build(DocumentComponent, data, {"tenant_id": new_tenant_id, "node_json": node}))
            self.db.flush()
        templates: dict[int, DocumentTemplate] = {}
        for row in self._t("document_template") if self.format_version >= 7 else []:
            data = self._resolve_row("document_template", row)
            new_row = self._build(DocumentTemplate, data, {
                "tenant_id": new_tenant_id,
                "system_key": None,
                "brand_id": brand_map.get(f"brand:{data['brand_id']}") if data.get("brand_id") else None,
                "source_template_id": system.get(row.get("source_system_key")) if row.get("source_system_key") else None,
                "source_revision_id": None,
                "published_revision_id": None,
                "origin": data.get("origin") if data.get("origin") in ("tenant", "copy") else "tenant",
                "is_platform_default": False,
            })
            self.db.add(new_row)
            self.db.flush()
            id_map[f"template:{row['id']}"] = new_row.id
            templates[row["id"]] = new_row
        for row in self._t("document_template_revision") if self.format_version >= 7 else []:
            data = self._resolve_row("document_template_revision", row)
            template = templates.get(data.get("template_id"))
            if template is None:
                continue
            try:
                if data.get("status") not in ("draft", "published", "superseded"):
                    raise ValueError(f"Status {data.get('status')!r}")
                checked = content_json(parse_content(self._remap_public_refs(data.get("content_json") or {})))
            except ValueError as exc:
                # Ungültige Revision weglassen (sonst 500/422 erst in Bibliothek und Export)
                self.warnings.append(f"Revision {data.get('revision_no')} der Dokumentvorlage '{template.name}' ist ungültig und wurde nicht übernommen: {exc}")
                continue
            new_revision = self._build(DocumentTemplateRevision, data, {
                "template_id": template.id,
                "content_json": checked,
                "brand_revision_id": brand_map.get(f"revision:{data['brand_revision_id']}") if data.get("brand_revision_id") else None,
            })
            self.db.add(new_revision)
            self.db.flush()
            id_map[f"revision:{row['id']}"] = new_revision.id
        for row in self._t("document_template") if self.format_version >= 7 else []:
            if row.get("published_revision_id") and f"revision:{row['published_revision_id']}" in id_map:
                templates[row["id"]].published_revision_id = id_map[f"revision:{row['published_revision_id']}"]
        for row in self._t("document_template_assignment"):
            data = self._resolve_row("document_template_assignment", row)
            document_template_id = id_map.get(f"template:{data.get('document_template_id')}") if data.get("document_template_id") else None
            if document_template_id is None and row.get("system_key"):
                document_template_id = system.get(row["system_key"])
            brand_id = brand_map.get(f"brand:{data['brand_id']}") if data.get("brand_id") else None
            protocol_template_id = template_map.get(data["protocol_template_id"]) if data.get("protocol_template_id") else None
            if (data.get("protocol_template_id") and protocol_template_id is None) or (document_template_id is None and brand_id is None):
                continue
            self.db.add(DocumentTemplateAssignment(tenant_id=new_tenant_id, document_type=data["document_type"], protocol_template_id=protocol_template_id, document_template_id=document_template_id, brand_id=brand_id))
        self.db.flush()

        # Format 5/6: Rezepte → veröffentlichte Mandantenvorlagen
        for row in self._t("document_recipe"):
            data = self._resolve_row("document_recipe", row)
            try:
                content = TemplateContent.model_validate(content_from_recipe(self._remap_public_refs(data.get("blocks_json") or []), data.get("options_json") or {}))
                document_type = data.get("document_type") or "custom"
                template, revision = template_service.create_template(self.db, new_tenant_id, name=data.get("name") or document_type, document_type=document_type if document_type in _document_types() else "custom", content=content)
            except ValueError as exc:
                self.warnings.append(f"Dokument-Rezept '{data.get('name')}' konnte nicht übernommen werden: {exc}")
                continue
            if data.get("style_id") and f"style:{data['style_id']}" in brand_map:
                template.brand_id = brand_map[f"style:{data['style_id']}"]
            revision.status = "published"
            template.published_revision_id = revision.id
            self.db.flush()
            id_map[f"recipe:{row['id']}"] = template.id
        # Format ≤ 6: Hausstil einer Protokollvorlage → Brand-Zuweisung für Protokolle
        for row in self._t("template") if self.format_version <= 6 else []:
            brand_id = brand_map.get(f"style:{row.get('document_style_id')}") if row.get("document_style_id") else brand_map.get(f"template:{row.get('document_template_id')}") if row.get("document_template_id") else None
            protocol_template_id = template_map.get(row["id"])
            if brand_id is None or protocol_template_id is None:
                continue
            brand = self.db.get(DocumentBrand, brand_id)
            if brand is not None and not brand.is_default:
                self.db.add(DocumentTemplateAssignment(tenant_id=new_tenant_id, document_type="protocol", protocol_template_id=protocol_template_id, brand_id=brand_id))
        self.db.commit()
        return id_map

    def _import_document_exports(self, new_tenant_id: int, protocol_map: dict[int, int], stored_file_map: dict[int, int], template_maps: dict[str, int], brand_map: dict[str, int]) -> None:
        """Export-Datensätze. Ältere Archive: protocol_export_cache (PDF) → document_export.
        Vorlagenbezug: Mandantenvorlagen über ihre neue ID, Systemvorlagen über ``system_key``
        (ab Format 7 mitexportiert; die Revision einer Systemvorlage ist installationsabhängig
        und bleibt leer). Brand-Revisionen über die beim Brand-Import entstandene Zuordnung."""
        system = {row.system_key: row.id for row in self.db.scalars(select(DocumentTemplate).where(DocumentTemplate.tenant_id.is_(None))).all()}
        for row in self._t("document_export"):
            data = self._resolve_row("document_export", row)
            if data.get("protocol_id") and protocol_map.get(data["protocol_id"]) is None:
                continue
            template_id = template_maps.get(f"template:{data['template_id']}") if data.get("template_id") else None
            if template_id is None and data.get("recipe_id"):
                template_id = template_maps.get(f"recipe:{data['recipe_id']}")
            if template_id is None and row.get("system_key"):
                template_id = system.get(row["system_key"])
            self.db.add(self._build(DocumentExport, data, {
                "tenant_id": new_tenant_id,
                "protocol_id": protocol_map.get(data["protocol_id"]) if data.get("protocol_id") else None,
                "template_id": template_id,
                "template_revision_id": template_maps.get(f"revision:{data['template_revision_id']}") if data.get("template_revision_id") else None,
                "brand_revision_id": brand_map.get(f"revision:{data['brand_revision_id']}") if data.get("brand_revision_id") else None,
                "stored_file_id": stored_file_map.get(data["stored_file_id"]) if data.get("stored_file_id") else None,
            }))
        for row in self._t("protocol_export_cache"):
            new_protocol_id = protocol_map.get(row.get("protocol_id"))
            if new_protocol_id is None or row.get("export_format") != "pdf":
                continue
            old_file_id = row.get("generated_file_id")
            # Altarchiv ohne Stufe: das PDF erbt die Stufe seines Protokolls (nie herabstufen)
            protocol_level = self.db.execute(
                select(Protocol.classification, Protocol.classification_min).where(Protocol.id == new_protocol_id)
            ).one_or_none()
            self.db.add(DocumentExport(
                tenant_id=new_tenant_id,
                protocol_id=new_protocol_id,
                document_type="protocol",
                classification=protocol_level.classification if protocol_level else 1,
                classification_min=protocol_level.classification_min if protocol_level else 0,
                stored_file_id=stored_file_map.get(old_file_id) if old_file_id else None,
            ))
        self.db.commit()
        self._import_document_registry(new_tenant_id)

    def _import_document_registry(self, new_tenant_id: int) -> None:
        """Register-Einträge mit ihrer Dokument-ID (sie steht im PDF). Ein Hash gehört
        installationsweit genau einem Mandanten: liegt er hier schon vor (Archiv in dieselbe
        Installation zurückgespielt, während das Original noch existiert), behält das Original
        die Zuordnung und der Eintrag wird übersprungen."""
        rows = self._t("document_registry")
        if not rows:
            return
        hashes = [str(row.get("sha256") or "").lower() for row in rows]
        taken = set(self.db.scalars(select(DocumentRegistry.sha256).where(DocumentRegistry.sha256.in_(hashes))).all())
        skipped = 0
        unverified = 0
        for row in rows:
            data = self._resolve_row("document_registry", row)
            sha256 = str(data.get("sha256") or "").lower()
            if not re.fullmatch(r"[0-9a-f]{64}", sha256) or sha256 in taken:
                skipped += 1
                continue
            source = data.get("source_public_id")
            if source:
                source = self._public_id_map.get(str(source).lower(), str(source))
            # TYPST-007: Das Archiv ist nicht vertrauenswürdig. Ohne die PDF mit genau diesem Hash
            # im Archiv bleibt der Eintrag erhalten (Exporte werden nach Fristablauf gelöscht),
            # die Prüfseite kennzeichnet ihn aber als «importiert, nicht verifiziert».
            import_unverified = sha256 not in self._imported_pdf_hashes
            unverified += import_unverified
            self.db.add(self._build(DocumentRegistry, data, {
                "tenant_id": new_tenant_id, "sha256": sha256, "source_public_id": source, "import_unverified": import_unverified,
            }))
            taken.add(sha256)
        if skipped:
            self.warnings.append(
                f"Dokumentenregister: {skipped} Einträge übersprungen (Datei ist auf dieser Installation bereits einem Mandanten zugeordnet)."
            )
        if unverified:
            self.warnings.append(
                f"Dokumentenregister: {unverified} Einträge ohne zugehörige PDF im Archiv - auf der Prüfseite als «importiert, nicht verifiziert» gekennzeichnet."
            )
        self.db.commit()

    # ── full-scope tables ─────────────────────────────────────────────────

    def _import_events(self, new_tenant_id: int, group_map: dict[int, int], participant_map: dict[int, int]) -> dict[int, int]:
        id_map: dict[int, int] = {}

        def remap_ids(ids: list[int] | None) -> list[int] | None:
            if not ids:
                return ids
            # An id that can't be resolved is dropped, never kept: it would be a source-tenant
            # participant id, i.e. nobody (or somebody of another tenant) on this installation.
            return [participant_map[i] for i in ids if i in participant_map]

        for row in self._t("event"):
            data = self._resolve_row("event", row)
            new_row = self._build(Event, data, {
                "tenant_id": new_tenant_id,
                "group_id": group_map.get(data["group_id"]) if data.get("group_id") else None,
                "organizer_ids": remap_ids(data.get("organizer_ids")),
                "leadership_ids": remap_ids(data.get("leadership_ids")),
                "participant_ids": remap_ids(data.get("participant_ids")),
                "spezial1_ids": remap_ids(data.get("spezial1_ids")),
                "spezial2_ids": remap_ids(data.get("spezial2_ids")),
                "spezial3_ids": remap_ids(data.get("spezial3_ids")),
                # Anwesenheit (1.16, Format 12): Kreis im neuen Mandanten, ohne Gegenstück die Vorgabe
                "invitation_circle_id": getattr(self, "_circle_map", {}).get(data["invitation_circle_id"]) if data.get("invitation_circle_id") else None,
                "attendance_closed_by": None,
                # Herkunft (1.17) zeigte auf ein Protokoll der Quelle: beim Import leer
                "origin_protocol_id": None,
                # Import-Stapel (1.19 I1) gehören zur Quelle und werden nicht übertragen
                "import_batch_id": None,
            })
            self.db.add(new_row)
            self.db.flush()
            id_map[row["id"]] = new_row.id
        self.db.commit()
        self._import_event_attendance(new_tenant_id, id_map, participant_map)
        return id_map

    def _import_event_attendance(self, new_tenant_id: int, event_map: dict[int, int], participant_map: dict[int, int]) -> None:
        """Format 12+: Zeilen der Anwesenheit pro Termin (ohne Abmeldegründe, die exportiert hocX nicht)."""
        for row in self._t("event_attendance"):
            event_id = event_map.get(row.get("event_id"))
            if event_id is None:
                continue
            data = self._resolve_row("event_attendance", row)
            self.db.add(self._build(EventAttendance, data, {
                "tenant_id": new_tenant_id, "event_id": event_id,
                "participant_id": participant_map.get(data["participant_id"]) if data.get("participant_id") else None,
                "rsvp_by": None, "status_by": None,
            }))
        self.db.commit()

    def _import_event_cycles(self, event_map: dict[int, int], cycle_config_map: dict[int, int]) -> None:
        for row in self._t("event_cycle"):
            new_event_id = event_map.get(row["event_id"])
            new_cycle_config_id = cycle_config_map.get(row["cycle_config_id"])
            if new_event_id is None or new_cycle_config_id is None:
                continue
            self.db.add(EventCycle(event_id=new_event_id, cycle_config_id=new_cycle_config_id, cycle_year=row["cycle_year"]))
        self.db.commit()

    def _import_list_definitions(self, new_tenant_id: int) -> dict[int, int]:
        """Listen samt Spalten (Migration 0186). Spalten-Keys werden unverändert übernommen, damit
        Konfigurationen, Werte und Snapshots gültig bleiben. Exporte vor Format 10 haben keine
        list_column-Zeilen: die Spalten entstehen über den v1-Adapter aus den alten Feldern
        (mit ``legacy_key``, damit alte Keys in Konfigurationen weiter aufgelöst werden)."""
        from app.services import list_profile_service

        # Höchstens eine Funktions-Liste, Profil-Felder geprüft (1.17, P3)
        definition_rows = list_profile_service.single_system_rows(self._t("list_definition"))
        id_map = self._import_simple(
            ListDefinition, definition_rows, "list_definition", {"tenant_id": new_tenant_id, "label_column_id": None, "responsible_column_id": None}
        )
        column_rows = self._t("list_column")
        if not column_rows:
            generated = list_legacy_adapter.table_snapshot_list_columns(definition_rows)
            column_rows = [
                {**column, "id": None, "key": str(new_uuid7())}
                for columns in generated.values() for column in columns
            ]
        self._list_columns_by_old_definition: dict[int, list[dict[str, Any]]] = {}
        column_id_map: dict[int, int] = {}
        per_definition: dict[int, int] = {}
        for row in column_rows:
            new_definition_id = id_map.get(row.get("list_definition_id"))
            if new_definition_id is None:
                continue
            per_definition[new_definition_id] = per_definition.get(new_definition_id, 0) + 1
            if per_definition[new_definition_id] > list_columns.MAX_COLUMNS:
                raise ValueError("Too many list columns in import")
            column = ListColumn(list_definition_id=new_definition_id, **validated_column_row(row))
            self.db.add(column)
            self.db.flush()
            if row.get("id") is not None:
                column_id_map[row["id"]] = column.id
            self._list_columns_by_old_definition.setdefault(row.get("list_definition_id"), []).append(
                {"key": column.key, "value_type": column.value_type, "legacy_key": column.legacy_key, "id": column.id, "config_json": dict(column.config_json or {})}
            )
        for row in definition_rows:
            new_id = id_map.get(row["id"])
            definition = self.db.get(ListDefinition, new_id) if new_id else None
            if definition is None:
                continue
            columns = self._list_columns_by_old_definition.get(row["id"], [])
            definition.label_column_id = column_id_map.get(row.get("label_column_id")) or next(
                (c["id"] for c in columns if c["value_type"] in list_columns.LABEL_TYPES), columns[0]["id"] if columns else None
            )
            definition.responsible_column_id = column_id_map.get(row.get("responsible_column_id")) or next(
                (c["id"] for c in columns if c["value_type"] in list_columns.PARTICIPANT_TYPES), None
            )
        self.db.commit()
        return id_map

    def _import_list_entries(self, list_definition_map: dict[int, int], participant_map: dict[int, int], event_map: dict[int, int]) -> dict[int, int]:
        columns_by_definition = getattr(self, "_list_columns_by_old_definition", {})
        id_map: dict[int, int] = {}
        entry_rows = list_legacy_adapter.upgrade_table_snapshot_rows("list_entry", self._t("list_entry"), columns_by_definition=columns_by_definition)
        for row in entry_rows:
            new_definition_id = list_definition_map.get(row["list_definition_id"])
            if new_definition_id is None:
                continue
            types = {column["key"]: column["value_type"] for column in columns_by_definition.get(row["list_definition_id"], [])}
            configs = {column["key"]: column.get("config_json") or {} for column in columns_by_definition.get(row["list_definition_id"], [])}
            values = {
                key: remap_list_value(types.get(key), value, participant_map, event_map, config=configs.get(key))
                for key, value in (row.get("values_json") or {}).items() if key in types and isinstance(value, dict)
            }
            new_row = self._build(ListEntry, row, {
                "list_definition_id": new_definition_id,
                "values_json": {key: value for key, value in values.items() if value},
            })
            self.db.add(new_row)
            self.db.flush()
            id_map[row["id"]] = new_row.id
        self.db.commit()
        return id_map

    def _import_templates(
        self, new_tenant_id: int, *, cycle_config_map, element_definition_map,
        event_map, participant_map, list_definition_map, list_entry_map, finance_account_map,
    ) -> tuple[dict[int, int], dict[int, int], dict[int, int]]:
        template_map: dict[int, int] = {}
        for row in self._t("template"):
            data = self._resolve_row("template", row)
            new_row = self._build(Template, data, {
                "tenant_id": new_tenant_id,
                "next_event_id": event_map.get(data["next_event_id"]) if data.get("next_event_id") else None,
                "last_event_id": event_map.get(data["last_event_id"]) if data.get("last_event_id") else None,
                "cycle_config_id": cycle_config_map.get(data["cycle_config_id"]) if data.get("cycle_config_id") else None,
                # Eigener Bussentarif der Vorlage (0137); ältere Exporte kennen die Spalten nicht.
                "fine_account_id": finance_account_map.get(data["fine_account_id"]) if data.get("fine_account_id") else None,
                # Standard-Lesekreis (1.15); ohne Gegenstück kein Standard (betrifft nur neue Protokolle)
                "default_reading_circle_id": self._circle_map.get(data["default_reading_circle_id"]) if data.get("default_reading_circle_id") else None,
                "default_invitation_circle_id": self._circle_map.get(data["default_invitation_circle_id"])
                if data.get("default_invitation_circle_id") else None,
            })
            self.db.add(new_row)
            self.db.flush()
            template_map[row["id"]] = new_row.id
        self.db.commit()

        template_element_map: dict[int, int] = {}
        for row in self._t("template_element"):
            new_template_id = template_map.get(row["template_id"])
            new_element_definition_id = element_definition_map.get(row["element_definition_id"])
            if new_template_id is None:
                continue
            if new_element_definition_id is None:
                # element_definition is always tenant-owned and exported with the template -
                # only a corrupted/hand-edited archive gets here. Never fall back to the
                # source id: that would link the element to another tenant's definition.
                self.warnings.append(f"Vorlagen-Element {row.get('id')}: Elementdefinition fehlt im Export, übersprungen.")
                continue
            new_row = self._build(TemplateElement, row, {
                "template_id": new_template_id,
                "element_definition_id": new_element_definition_id,
                # Exporte älterer Versionen können Altformate enthalten (element_config.py).
                "configuration_json": upgrade_template_element_config(remap_template_element_config(
                    row.get("configuration_json"), participant_map=participant_map,
                    list_definition_map=list_definition_map, list_entry_map=list_entry_map,
                )),
            })
            self.db.add(new_row)
            self.db.flush()
            template_element_map[row["id"]] = new_row.id
        self.db.commit()

        template_element_block_map: dict[int, int] = {}
        for row in self._t("template_element_block"):
            new_template_element_id = template_element_map.get(row["template_element_id"])
            new_element_definition_id = element_definition_map.get(row["element_definition_id"])
            if new_template_element_id is None or new_element_definition_id is None:
                continue
            new_row = self._build(TemplateElementBlock, row, {
                "template_element_id": new_template_element_id,
                "element_definition_id": new_element_definition_id,
                "configuration_override_json": remap_block_configuration(
                    row.get("configuration_override_json"), participant_map=participant_map,
                    event_map=event_map, list_definition_map=list_definition_map, list_entry_map=list_entry_map,
                    finance_account_map=finance_account_map,
                    participant_public_ids=self._participant_public_ids, event_public_ids=self._event_public_ids,
                ),
            })
            self.db.add(new_row)
            self.db.flush()
            template_element_block_map[row["id"]] = new_row.id
        self.db.commit()

        return template_map, template_element_map, template_element_block_map

    def _import_template_participants(self, template_map: dict[int, int], participant_map: dict[int, int]) -> None:
        for row in self._t("template_participant"):
            new_template_id = template_map.get(row["template_id"])
            new_participant_id = participant_map.get(row["participant_id"])
            if new_template_id is None or new_participant_id is None:
                continue
            self.db.add(TemplateParticipant(
                template_id=new_template_id, participant_id=new_participant_id,
                exclude_from_attendance=row.get("exclude_from_attendance", False),
            ))
        self.db.commit()

    def _import_search_synonyms(self, new_tenant_id: int) -> None:
        """Synonymgruppen (Migration 0217): normalisierte Begriffe werden aus den Wörtern neu
        berechnet (nicht aus dem Archiv übernommen), mit denselben Grenzen wie in der Einstellung."""
        from app.services import search_synonyms

        total = 0
        position = 0
        for row in self._t("search_synonym_group")[: search_synonyms.MAX_TENANT_GROUPS]:
            words = row.get("words") if isinstance(row.get("words"), list) else []
            display, terms = search_synonyms.normalize_group([str(word) for word in words])
            if len(terms) < 2 or total + len(terms) > search_synonyms.MAX_TENANT_TERMS:
                continue
            total += len(terms)
            self.db.add(self._build(SearchSynonymGroup, row, {
                "tenant_id": new_tenant_id, "position": position, "words": display, "terms": terms,
            }))
            position += 1
        self.db.commit()

    def _import_submission_assignments(
        self, new_tenant_id: int, list_definition_map: dict[int, int], cycle_config_map: dict[int, int]
    ) -> dict[int, int]:
        id_map: dict[int, int] = {}
        for row in self._t("submission_assignment"):
            data = self._resolve_row("submission_assignment", row)
            overrides: dict[str, Any] = {
                "tenant_id": new_tenant_id,
                "list_definition_id": list_definition_map.get(data["list_definition_id"]) if data.get("list_definition_id") else None,
            }
            if data.get("cycle_config_id"):
                # Zyklus-Filter (Migration 0079): cycle_config_id and cycle_offsets belong together
                # (ck_submission_assignment_cycle_filter) - clear both if the cycle is missing.
                overrides["cycle_config_id"] = cycle_config_map.get(data["cycle_config_id"])
                if overrides["cycle_config_id"] is None:
                    overrides["cycle_offsets"] = []
                    self.warnings.append(f"Abgabe '{data.get('title')}': Zyklus fehlt im Export, Zyklus-Filter entfernt.")
            if data.get("source_type") == "manual":
                # Seit 0198 hat eine Einzelabgabe keinen eigenen Stichtag mehr: ein Export davor
                # bringt ihn mit, er wird zum Ende des Standard-Elements (_import_submission_manual_elements)
                overrides["deadline"] = None
            new_row = self._build(SubmissionAssignment, data, overrides)
            self.db.add(new_row)
            self.db.flush()
            id_map[row["id"]] = new_row.id
            if data.get("source_type") == "manual" and data.get("deadline"):
                self._manual_deadlines[new_row.id] = coerce_value(SubmissionAssignment.__table__.c.deadline, data["deadline"])
        self.db.commit()
        return id_map

    def _import_submission_manual_elements(
        self, new_tenant_id: int, submission_assignment_map: dict[int, int], participant_map: dict[int, int]
    ) -> dict[int, int]:
        """Elemente der Einzelabgaben (0198). Verantwortliche nur, wenn die Person mit importiert
        wurde (nie eine ID aus dem Archiv ungeprüft übernehmen). Exporte vor 0198 haben keine
        Elemente: dann entsteht beim ersten Abgleich bzw. Bearbeiten das Standard-Element nicht von
        selbst - deshalb hier aus Titel und Stichtag nachholen."""
        id_map: dict[int, int] = {}
        with_elements: set[int] = set()
        for row in self._t("submission_manual_element"):
            new_assignment_id = submission_assignment_map.get(row.get("assignment_id"))
            if new_assignment_id is None:
                continue
            responsible = [participant_map[int(pid)] for pid in (row.get("responsible_participant_ids") or []) if int(pid) in participant_map]
            new_row = self._build(SubmissionManualElement, row, {
                "tenant_id": new_tenant_id, "assignment_id": new_assignment_id, "responsible_participant_ids": responsible,
            })
            self.db.add(new_row)
            self.db.flush()
            id_map[row["id"]] = new_row.id
            with_elements.add(new_assignment_id)
        for assignment in self.db.scalars(
            select(SubmissionAssignment).where(
                SubmissionAssignment.tenant_id == new_tenant_id, SubmissionAssignment.source_type == "manual"
            )
        ):
            if assignment.id in with_elements:
                continue
            self.db.add(SubmissionManualElement(
                tenant_id=new_tenant_id, assignment_id=assignment.id, is_default=True,
                name=(assignment.title or "").strip()[:200] or "Abgabe", window_end=self._manual_deadlines.get(assignment.id), sort_index=0,
            ))
        self.db.commit()
        return id_map

    def _import_submission_uploads(
        self, submission_assignment_map: dict[int, int], event_map: dict[int, int], list_entry_map: dict[int, int],
        manual_element_map: dict[int, int] | None = None,
    ) -> dict[int, int]:
        manual_element_map = manual_element_map or {}
        id_map: dict[int, int] = {}
        for row in self._t("submission_upload"):
            new_assignment_id = submission_assignment_map.get(row["assignment_id"])
            if new_assignment_id is None:
                continue
            new_event_id = event_map.get(row["event_id"]) if row.get("event_id") else None
            new_list_entry_id = list_entry_map.get(row["list_entry_id"]) if row.get("list_entry_id") else None
            new_manual_element_id = manual_element_map.get(row["manual_element_id"]) if row.get("manual_element_id") else None
            if row.get("event_id") and new_event_id is None:
                continue
            if row.get("list_entry_id") and new_list_entry_id is None:
                continue
            if row.get("manual_element_id") and new_manual_element_id is None:
                continue
            new_row = self._build(SubmissionUpload, row, {
                "assignment_id": new_assignment_id, "event_id": new_event_id, "list_entry_id": new_list_entry_id,
                "manual_element_id": new_manual_element_id,
            })
            self.db.add(new_row)
            self.db.flush()
            id_map[row["id"]] = new_row.id
        self.db.commit()
        return id_map

    def _import_submission_upload_logs(self, submission_assignment_map: dict[int, int]) -> None:
        for row in self._t("submission_upload_log"):
            new_assignment_id = submission_assignment_map.get(row["assignment_id"])
            if new_assignment_id is None:
                continue
            self.db.add(self._build(SubmissionUploadLog, row, {
                "assignment_id": new_assignment_id,
                "element_ref": self._remap_public_refs(row.get("element_ref")),
            }))
        self.db.commit()

    def _capture_file_overrides(self, data: dict) -> dict:
        """Aufnahmedatum in der Datei (Migration 0203) aus einem Archiv nur eingeschränkt übernehmen
        (Security-Review): das Original nur, wenn es streng gültig ist und lediglich Datumsfelder
        betrifft («inplace»/«inserted»). Ein «replaced»-Datensatz enthielte ein ganzes EXIF-Segment,
        das der Job beim Wiederherstellen ungeprüft in die bereits gescannte Datei schriebe. Den
        Status setzt der Import selbst: offen, sobald es etwas abzugleichen gibt."""
        from app.services.exif_date_write import ExifDateError, parse_original

        original = data.get("capture_exif_original")
        if original is not None:
            try:
                original = parse_original(original)
            except ExifDateError:
                original = None
            if original is not None and original.get("mode") not in ("inplace", "inserted"):
                original = None
            if original is None:
                self.warnings.append(
                    f"Datei '{data.get('original_name')}': ursprüngliches Aufnahmedatum der Datei nicht übernommen."
                )
        pending = original is not None or data.get("capture_corrected_at") is not None
        return {"capture_exif_original": original, "capture_file_state": "pending" if pending else None}

    def _import_stored_files(self, new_tenant_id: int) -> dict[int, int]:
        abgabebox_ids = {row["stored_file_id"] for row in self._t("submission_upload_file")}
        id_map: dict[int, int] = {}
        for row in self._t("stored_file"):
            data = self._resolve_row("stored_file", row)
            is_abgabebox = row["id"] in abgabebox_ids
            root = settings.abgabebox_storage_root if is_abgabebox else settings.storage_root
            member = data.get("storage_path")
            if member is None or not self.source.exists(member):
                self.warnings.append(f"Datei '{row.get('original_name')}' fehlte im Export, übersprungen.")
                continue
            # SECURITY (audit S4, 2026-08-16): never trust data["scan_status"] from the
            # manifest (self._build() forces it to "pending" regardless, see
            # FORCED_SECURE_DEFAULTS) - actually run the restored bytes past ClamAV here,
            # the same way a fresh upload does.
            # Bleibt das Ergebnis «pending» (ClamAV nicht erreichbar), holen es die Rescan-Schleifen
            # nach: sie finden Dateien über ihre Herkunftstabellen (file_repository.
            # list_pending_internal_files bzw. Abgabebox-Einreichungen, dort ohne Quarantäne-
            # Verschiebung für tenant_imports/, submission_service.rescan_pending).
            # Geprüft wird die entpackte Datei, bevor sie überhaupt im Objektspeicher landet.
            pdf_hash = None
            with self.source.local_file(member) as source:
                # MIME aus dem Inhalt, nie aus dem Manifest (Security-Audit 2026-11-28, C-04): die
                # Auslieferung entscheidet danach über inline/Download.
                sniffed_mime = _sniffed_import_mime(source, data.get("original_name") or member)
                if (data.get("mime_type") or "").startswith("video/"):
                    # Galerie-Videos bis 1 GiB (1.8.0): grosse Virenprüfung mit plattformweitem Slot
                    scan_status = scanner.scan_large_file(source, host=settings.clamav_host, port=settings.clamav_port)
                else:
                    scan_status = scanner.scan_file(source, host=settings.clamav_host, port=settings.clamav_port)
                # TYPST-007: Hash der mitgelieferten PDF (genau die importierten Bytes); die lokale
                # Datei gibt es nur innerhalb dieses Blocks (Borg-Restore: temporäre Kopie).
                if source.suffix.lower() == ".pdf" or data.get("mime_type") == "application/pdf":
                    digest = hashlib.sha256()
                    with source.open("rb") as handle:
                        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                            digest.update(chunk)
                    pdf_hash = digest.hexdigest()
            if scan_status == "infected":
                self.warnings.append(f"Datei '{row.get('original_name')}' wurde von der Virenprüfung als infiziert erkannt und wurde nicht importiert.")
                continue
            new_storage_path = self._restore_file(data.get("storage_path"), root=root, new_tenant_id=new_tenant_id, subdir="files")
            if new_storage_path is None:
                self.warnings.append(f"Datei '{row.get('original_name')}' fehlte im Export, übersprungen.")
                continue
            # thumbnail_path NULL (Audit MAIN-BE-003): Thumbnails heissen "<id>.jpg" im global
            # geteilten thumbnail_root - der exportierte Name zeigt hier auf die Vorschau einer
            # beliebigen anderen Datei (oft eines anderen Mandanten). ensure_thumbnail erzeugt
            # die Vorschau beim ersten Abruf neu.
            if pdf_hash is not None:
                self._imported_pdf_hashes.add(pdf_hash)
            capture_overrides = self._capture_file_overrides(data)
            new_row = self._build(
                StoredFile,
                data,
                {
                    "tenant_id": new_tenant_id, "storage_path": new_storage_path, "scan_status": scan_status,
                    "mime_type": sniffed_mime, "thumbnail_path": None, **capture_overrides,
                    # Upload-Verlauf: der Import bildet einen eigenen Vorgang (tenant_import); das
                    # Kamera-Kürzel des Quellmandanten gilt hier nicht (anderer Schlüssel, E-13)
                    "upload_job_id": None, "camera_serial_key": None,
                },
            )
            self.db.add(new_row)
            if row.get("public_id"):
                self._imported_file_public_ids.add(str(row["public_id"]).lower())
            self.db.flush()
            id_map[row["id"]] = new_row.id
        self.db.commit()
        return id_map

    def _record_upload_history(self, new_tenant_id: int, stored_file_ids: list[int]) -> None:
        """Upload-Verlauf (0250): ein Vorgang «Plattform-Import» für alle importierten Dateien, die
        nicht schon als Abgabebox-Einreichung einen Vorgang haben (Trigger 0252). Set-basiert."""
        if not stored_file_ids:
            return
        job_id = self.db.execute(
            text(
                "INSERT INTO upload_job (tenant_id, channel, actor_kind, status, client_closed_at, finished_at) "
                "VALUES (:tenant, 'tenant_import', 'platform_admin', 'done', now(), now()) RETURNING id"
            ),
            {"tenant": new_tenant_id},
        ).scalar_one()
        params = {"job": job_id, "tenant": new_tenant_id, "ids": stored_file_ids}
        count = self.db.execute(
            text(
                "INSERT INTO upload_job_item (upload_job_id, tenant_id, position, original_name, size_bytes, mime_type, status, stored_file_id) "
                "SELECT :job, :tenant, (row_number() OVER (ORDER BY s.id))::int - 1, left(s.original_name, 255), s.file_size_bytes, "
                "s.mime_type, 'uploaded', s.id FROM stored_file s "
                "WHERE s.tenant_id = :tenant AND s.id = ANY(:ids) AND s.upload_job_id IS NULL"
            ),
            params,
        ).rowcount or 0
        if not count:
            self.db.execute(text("DELETE FROM upload_job WHERE id = :job AND tenant_id = :tenant"), params)
        else:
            self.db.execute(
                text("UPDATE stored_file SET upload_job_id = :job WHERE tenant_id = :tenant AND id = ANY(:ids) AND upload_job_id IS NULL"),
                params,
            )
            self.db.execute(
                text("UPDATE upload_job SET total = :n, uploaded = :n WHERE id = :job AND tenant_id = :tenant"), {**params, "n": count}
            )
        self.db.commit()

    def _import_submission_upload_files(self, submission_upload_map: dict[int, int], stored_file_map: dict[int, int]) -> None:
        for row in self._t("submission_upload_file"):
            new_upload_id = submission_upload_map.get(row["upload_id"])
            new_stored_file_id = stored_file_map.get(row["stored_file_id"])
            if new_upload_id is None or new_stored_file_id is None:
                continue
            self.db.add(self._build(SubmissionUploadFile, row, {"upload_id": new_upload_id, "stored_file_id": new_stored_file_id}))
            if row.get("public_id"):
                self._imported_file_public_ids.add(str(row["public_id"]).lower())
        self.db.commit()

    def _import_video_assets(self, new_tenant_id: int, stored_file_map: dict[int, int]) -> None:
        """Videos (0337): Metadaten und Standort-Bereiche übernehmen; Kopien, Vorschau und Standbilder
        erzeugt der media-worker neu (state pending). Archive vor 1.8 haben keine Zeilen."""
        allowed = ("duration_ms", "container", "video_codec", "video_profile", "pix_fmt", "audio_codec", "has_audio",
                   "rotation", "frame_rate", "has_telemetry", "copies_allowed", "meta_regions")
        for row in self._t("video_asset"):
            new_stored_file_id = stored_file_map.get(row.get("stored_file_id"))
            if new_stored_file_id is None:
                continue
            values = {key: row[key] for key in allowed if key in row}
            regions = values.get("meta_regions")
            if not isinstance(regions, dict):
                values["meta_regions"] = {}
            else:
                # Datums-/Kamerabereiche für öffentliche Links nie aus einem Archiv übernehmen: ohne
                # sie liefert ein Link, der etwas ausblendet, die bereinigte Fassung (1.10)
                values["meta_regions"] = {key: value for key, value in regions.items() if key != "overlay"}
            self.db.add(VideoAsset(tenant_id=new_tenant_id, stored_file_id=new_stored_file_id, state="pending", **values))
        self.db.flush()

    def _import_gallery_images(
        self,
        new_tenant_id: int,
        stored_file_map: dict[int, int],
        event_map: dict[int, int],
        *,
        cycle_config_map: dict[int, int],
        submission_assignment_map: dict[int, int],
    ) -> None:
        for row in self._t("gallery_image"):
            data = self._resolve_row("gallery_image", row)
            new_stored_file_id = stored_file_map.get(row["stored_file_id"])
            if new_stored_file_id is None:
                # The underlying file was itself skipped on import (missing from the export,
                # or flagged infected on re-scan - see _import_stored_files) - nothing left to
                # mark as a gallery image.
                continue
            self.db.add(self._build(GalleryImage, data, {
                "tenant_id": new_tenant_id,
                "stored_file_id": new_stored_file_id,
                # Live Photo clip: a stored_file of the same tenant, so it goes through the same
                # remap (NULL if the clip itself was skipped on import - the photo stays a photo).
                "live_video_stored_file_id": (
                    stored_file_map.get(data["live_video_stored_file_id"]) if data.get("live_video_stored_file_id") else None
                ),
                # Audit fix (2026-09-17): event_id was passed through unremapped here while
                # every other imported table's event FK (e.g. _import_protocols) goes through
                # event_map - event.id is a global sequence, so an unremapped value either
                # violates the FK constraint (no such id in the new tenant) or, worse, silently
                # cross-links the imported photo to a same-numbered event belonging to a
                # completely different tenant.
                "event_id": event_map.get(data["event_id"]) if data.get("event_id") else None,
                # Same reasoning for the document-upload Bezug columns: unremapped they'd
                # point at another tenant's Zyklus/Abgabe (both ids are global sequences).
                "cycle_config_id": cycle_config_map.get(data["cycle_config_id"]) if data.get("cycle_config_id") else None,
                "submission_assignment_id": (
                    submission_assignment_map.get(data["submission_assignment_id"])
                    if data.get("submission_assignment_id")
                    else None
                ),
                # "event-<public_id>"/"entry-<public_id>" of the Abgabe-Element - only
                # meaningful together with the assignment above.
                "submission_element_ref": (
                    self._remap_public_refs(data.get("submission_element_ref"))
                    if data.get("submission_assignment_id") and submission_assignment_map.get(data["submission_assignment_id"])
                    else None
                ),
            }))
        self.db.flush()
        # Live-Photo-Clips aus dem Archiv (1.10): Herkunft und Metadaten unbekannt - der media-worker
        # verpackt sie ohne Metadaten neu, bis dahin nur für Personen mit Standortrecht
        from app.services import live_clip_service

        for image_id, clip_id in self.db.execute(
            select(GalleryImage.id, GalleryImage.live_video_stored_file_id).where(
                GalleryImage.tenant_id == new_tenant_id, GalleryImage.live_video_stored_file_id.is_not(None)
            )
        ).all():
            live_clip_service.enqueue(self.db, tenant_id=new_tenant_id, gallery_image_id=image_id, clip_id=clip_id, mode="sanitize")
        self.db.commit()

    def _import_protocols(self, new_tenant_id: int, template_map, event_map) -> dict[int, int]:
        id_map: dict[int, int] = {}
        for row in self._t("protocol"):
            data = self._resolve_row("protocol", row)
            new_template_id = template_map.get(data["template_id"])
            if new_template_id is None:
                continue
            new_row = self._build(Protocol, data, {
                "tenant_id": new_tenant_id,
                "template_id": new_template_id,
                "event_id": event_map.get(data["event_id"]) if data.get("event_id") else None,
                # Die Todo-Momentaufnahme referenziert Block-IDs des Quellmandanten - sie wird
                # nach dem Import der Blöcke umgeschrieben (_restore_todo_snapshots).
                "todos_snapshot_json": None,
                "reading_circle_id": self._imported_reading_circle(new_tenant_id, data.get("reading_circle_id")),
            })
            self.db.add(new_row)
            self.db.flush()
            id_map[row["id"]] = new_row.id
        # Trigger trg_protocol_default_reading_circle: ohne Lesekreis exportiert = ohne Lesekreis importiert
        without = [id_map[row["id"]] for row in self._t("protocol") if row["id"] in id_map and not row.get("reading_circle_id")]
        if without:
            self.db.execute(update(Protocol).where(Protocol.id.in_(without), Protocol.tenant_id == new_tenant_id).values(reading_circle_id=None))
        self.db.commit()
        return id_map

    def _adopt_legacy_word_import_files(self, new_tenant_id: int, stored_file_map: dict[int, int], protocol_map: dict[int, int]) -> None:
        """Archive vor 1.17 enthalten die Tabelle word_import_document (Word-Import, entfernt in 1.17).
        Wie Migration 1650_remove_word_import: das Original eines Protokolls wird Anhang dieses
        Protokolls (Abschnitt «Word-Original», nie im Export, Stufe mindestens die des Protokolls),
        übrige Originale werden vertrauliche Dokumente der Ablage; alle mit Tag «Word-Import». Der Kreis
        der Berechtigten erweitert sich nie. Lernprofile, Lernsignale und Analysen entfallen."""
        from app.models.entities import ElementType, RenderType
        from app.services import word_import_legacy

        linked: dict[int, list[tuple[int, str]]] = {}
        unlinked: dict[int, int | None] = {}
        for row in sorted(self._t("word_import_document"), key=lambda item: item.get("id") or 0):
            data = self._resolve_row("word_import_document", row)
            stored_file_id = stored_file_map.get(data.get("stored_file_id"))
            stored_file = self.db.get(StoredFile, stored_file_id) if stored_file_id is not None else None
            if stored_file is None or stored_file.tenant_id != new_tenant_id:
                continue
            protocol_id = protocol_map.get(data.get("protocol_id")) if data.get("protocol_id") else None
            if protocol_id is not None:
                if all(stored_file_id != existing for items in linked.values() for existing, _ in items):
                    linked.setdefault(protocol_id, []).append((stored_file_id, data.get("original_filename") or stored_file.original_name))
                unlinked.pop(stored_file_id, None)
            elif all(stored_file_id != existing for items in linked.values() for existing, _ in items):
                unlinked.setdefault(stored_file_id, data.get("created_by"))
        if not linked and not unlinked:
            return
        image_type = self.db.scalar(select(ElementType.id).where(ElementType.code == "image"))
        image_render = self.db.scalar(select(RenderType.id).where(RenderType.code == "image"))
        for protocol_id, files in linked.items():
            protocol = self.db.get(Protocol, protocol_id)
            if protocol is None or protocol.tenant_id != new_tenant_id:
                continue
            last = self.db.scalar(select(func.max(ProtocolElement.sort_index)).where(ProtocolElement.protocol_id == protocol_id)) or 0
            element = ProtocolElement(
                protocol_id=protocol_id, sort_index=last + 10, section_name_snapshot=word_import_legacy.SECTION,
                element_title_snapshot=word_import_legacy.SECTION, origin="import", is_visible_snapshot=True, export_visible_snapshot=False,
            )
            self.db.add(element)
            self.db.flush()
            block = ProtocolElementBlock(
                protocol_element_id=element.id, element_type_id=image_type, render_type_id=image_render,
                title_snapshot=word_import_legacy.SECTION, is_editable_snapshot=False, allows_multiple_values_snapshot=True,
                sort_index=10, render_order=10, export_visible_snapshot=False, origin="protocol",
            )
            self.db.add(block)
            self.db.flush()
            level = max(protocol.classification or 0, protocol.classification_min or 0)
            for index, (stored_file_id, filename) in enumerate(files, start=1):
                self.db.add(ProtocolImage(protocol_element_block_id=block.id, stored_file_id=stored_file_id, sort_index=index * 10, title=filename))
                stored_file = self.db.get(StoredFile, stored_file_id)
                stored_file.classification = max(stored_file.classification or 0, level)
                self._tag_legacy_word_import(stored_file)
        already_listed = set(self.db.scalars(select(GalleryImage.stored_file_id).where(GalleryImage.stored_file_id.in_(unlinked)))) if unlinked else set()
        for stored_file_id, created_by in unlinked.items():
            stored_file = self.db.get(StoredFile, stored_file_id)
            if stored_file_id not in already_listed:
                self.db.add(GalleryImage(tenant_id=new_tenant_id, stored_file_id=stored_file_id, created_by=created_by))
            stored_file.classification = max(stored_file.classification or 0, content_access.CONFIDENTIAL)
            self._tag_legacy_word_import(stored_file)
        self.warnings.append(
            f"Früherer Word-Import: {sum(len(files) for files in linked.values())} Original(e) als Protokollanhang, "
            f"{len(unlinked)} als vertrauliche Dokumente der Ablage übernommen (Tag «Word-Import»)."
        )
        self.db.commit()

    @staticmethod
    def _tag_legacy_word_import(stored_file: StoredFile) -> None:
        from app.services.word_import_legacy import TAG

        tags = list(stored_file.tags or [])
        if TAG not in tags:
            stored_file.tags = [*tags, TAG]

    def _import_protocol_elements(
        self, protocol_map: dict[int, int], template_element_map: dict[int, int], *,
        participant_map: dict[int, int], list_definition_map: dict[int, int], list_entry_map: dict[int, int],
    ) -> dict[int, int]:
        id_map: dict[int, int] = {}
        for row in self._t("protocol_element"):
            new_protocol_id = protocol_map.get(row["protocol_id"])
            if new_protocol_id is None:
                continue
            new_row = self._build(ProtocolElement, row, {
                "protocol_id": new_protocol_id,
                "template_element_id": template_element_map.get(row["template_element_id"]) if row.get("template_element_id") else None,
                "responsible_assignments_snapshot": remap_responsible_assignments(
                    row.get("responsible_assignments_snapshot"), participant_map=participant_map,
                    list_definition_map=list_definition_map, list_entry_map=list_entry_map,
                ),
            })
            self.db.add(new_row)
            self.db.flush()
            id_map[row["id"]] = new_row.id
        self.db.commit()
        return id_map

    def _import_protocol_element_blocks(
        self, protocol_element_map, template_element_block_map, element_definition_map, participant_map,
        *, event_map, list_definition_map, list_entry_map, finance_account_map,
    ) -> dict[int, int]:
        id_map: dict[int, int] = {}
        for row in self._t("protocol_element_block"):
            data = self._resolve_row("protocol_element_block", row)
            new_protocol_element_id = protocol_element_map.get(data["protocol_element_id"])
            if new_protocol_element_id is None:
                continue
            new_row = self._build(ProtocolElementBlock, data, {
                "protocol_element_id": new_protocol_element_id,
                "template_element_block_id": template_element_block_map.get(data["template_element_block_id"]) if data.get("template_element_block_id") else None,
                "element_definition_id": element_definition_map.get(data["element_definition_id"]) if data.get("element_definition_id") else None,
                "configuration_snapshot_json": upgrade_snapshot_config(data.get("element_type_id"), remap_block_configuration(
                    data.get("configuration_snapshot_json"), participant_map=participant_map,
                    event_map=event_map, list_definition_map=list_definition_map, list_entry_map=list_entry_map,
                    finance_account_map=finance_account_map,
                    participant_public_ids=self._participant_public_ids, event_public_ids=self._event_public_ids,
                )),
            })
            self.db.add(new_row)
            self.db.flush()
            id_map[row["id"]] = new_row.id
            if (new_row.configuration_snapshot_json or {}).get("repeat_source_type") == "todo":
                self._todo_repeat_block_ids.append(new_row.id)
        self.db.commit()
        return id_map

    def _import_protocol_texts(self, protocol_element_block_map: dict[int, int]) -> None:
        for row in self._t("protocol_text"):
            new_block_id = protocol_element_block_map.get(row["protocol_element_block_id"])
            if new_block_id is None:
                continue
            self.db.add(self._build(ProtocolText, row, {"protocol_element_block_id": new_block_id}))
        self.db.commit()

    def _import_protocol_display_snapshots(self, protocol_element_block_map: dict[int, int]) -> None:
        for row in self._t("protocol_display_snapshot"):
            new_block_id = protocol_element_block_map.get(row["protocol_element_block_id"])
            if new_block_id is None:
                continue
            self.db.add(self._build(ProtocolDisplaySnapshot, row, {"protocol_element_block_id": new_block_id}))
        self.db.commit()

    def _import_protocol_images(self, protocol_element_block_map: dict[int, int], stored_file_map: dict[int, int]) -> None:
        for row in self._t("protocol_image"):
            new_block_id = protocol_element_block_map.get(row["protocol_element_block_id"])
            new_stored_file_id = stored_file_map.get(row["stored_file_id"])
            if new_block_id is None or new_stored_file_id is None:
                continue
            self.db.add(self._build(ProtocolImage, row, {"protocol_element_block_id": new_block_id, "stored_file_id": new_stored_file_id}))
        self.db.commit()

    def _import_finance_receipts(self, new_tenant_id: int, finance_transaction_map: dict[int, int], stored_file_map: dict[int, int]) -> None:
        """Belege an Buchungen (1.16): nur, wenn Buchung und Datei übernommen wurden; wer hochgeladen
        hat, bleibt leer (Konten des Archivs sind hier andere)."""
        for row in self._t("finance_receipt"):
            transaction_id = finance_transaction_map.get(row.get("transaction_id"))
            stored_file_id = stored_file_map.get(row.get("stored_file_id"))
            if transaction_id is None or stored_file_id is None:
                continue
            self.db.add(self._build(FinanceReceipt, row, {
                "tenant_id": new_tenant_id, "transaction_id": transaction_id, "stored_file_id": stored_file_id, "created_by": None,
            }))
        self.db.commit()

    def _import_finance_transactions(
        self, finance_account_map: dict[int, int], protocol_map: dict[int, int], new_tenant_id: int,
        *, event_map: dict[int, int] | None = None,
    ) -> dict[int, int]:
        category_map = self._import_ledger_accounts(new_tenant_id, finance_account_map)
        self._ledger_category_map = category_map
        id_map: dict[int, int] = {}
        for row in sorted(self._t("finance_transaction"), key=lambda item: item.get("id") or 0):
            new_account_id = finance_account_map.get(row["account_id"])
            if new_account_id is None:
                continue
            reversal_of = id_map.get(row["reversal_of_id"]) if row.get("reversal_of_id") else None
            new_row = self._build(FinanceTransaction, row, {
                "account_id": new_account_id,
                "book_id": getattr(self, "_default_book_id", None),  # = Buch des Kontos (Trigger füllt/prüft)
                "protocol_id": protocol_map.get(row["protocol_id"]) if row.get("protocol_id") else None,
                # Hauptbuch 1.13 (ältere Archive ohne diese Felder: None)
                "category_id": category_map.get(row["category_id"]) if row.get("category_id") else None,
                "reversal_of_id": reversal_of,
                "reversal_reason": row.get("reversal_reason") if reversal_of else None,
                # Termin (1.16): ID des Archivs umschlüsseln, nie roh übernehmen (sonst Verweis auf einen
                # beliebigen Termin dieser Installation); ohne übernommenen Termin ohne Verknüpfung
                "event_id": (event_map or {}).get(row["event_id"]) if row.get("event_id") else None,
            })
            self.db.add(new_row)
            self.db.flush()
            id_map[row["id"]] = new_row.id
        self.db.commit()
        return id_map

    def _import_ledger_accounts(self, new_tenant_id: int, finance_account_map: dict[int, int]) -> dict[int, int]:
        """Kontenrahmen aus dem Archiv (Hauptbuch 1.13, Kontenrahmen 1.18): Vorlagen-Konten über ihren
        template_key, eigene als neue Konten - alle Arten, Gruppen, Beschreibung; Geldkonten über das
        übernommene Kassenbuch-Konto (Nummer/Beschreibung); danach die Gruppen (parent_id) und der
        Buchhaltungs-Schalter. Liefert alte → neue ID aller Konten (auch Bilanzkonten als Gegenkonto
        einfacher Buchungen: nichts fällt still auf «Übrige Einnahmen/Ausgaben»)."""
        from app.models import LedgerAccount, TenantFinanceSettings
        from app.services import finance_book_service, ledger_service
        from app.services.ledger_templates import ACCOUNT_KINDS

        book_id = getattr(self, "_default_book_id", None) or finance_book_service.ensure_default(self.db, new_tenant_id).id
        ledger_service.ensure_chart(self.db, book_id)
        target_by_key = {
            row.template_key: row.id
            for row in self.db.execute(
                select(LedgerAccount.template_key, LedgerAccount.id).where(
                    LedgerAccount.book_id == book_id, LedgerAccount.template_key.is_not(None)
                )
            )
        }
        rows = [row for row in self._t("ledger_account") if isinstance(row.get("id"), int) and row.get("kind") in ACCOUNT_KINDS]
        # Vorlagen-Konten, die das Archiv mitbringt, übernehmen dessen Nummer: vorher frei machen, sonst
        # blockierte die Werksnummer (z. B. 410) die Gruppe gleicher Nummer im Kontenrahmen des Archivs
        archived_keys = {row.get("template_key") for row in rows if isinstance(row.get("template_key"), str)}
        clear_ids = [account_id for key, account_id in target_by_key.items() if key in archived_keys]
        if clear_ids:
            self.db.execute(update(LedgerAccount).where(LedgerAccount.id.in_(clear_ids)).values(number=None))
            self.db.flush()
        mapping: dict[int, int] = {}
        # Gruppen zuerst (ohne Eltern), dann Konten; Geldkonten hängen am Kassenbuch-Konto
        for row in sorted(rows, key=lambda item: (not item.get("is_group"), item["id"])):
            if row.get("finance_account_id"):
                new_finance = finance_account_map.get(row["finance_account_id"])
                if new_finance is None:
                    continue
                money_id = ledger_service.money_account_id(self.db, new_finance, book_id)
                money = self.db.get(LedgerAccount, money_id)
                number = row.get("number")
                if isinstance(number, str) and ledger_service.NUMBER_PATTERN.fullmatch(number) and not ledger_service.number_taken(
                    self.db, book_id, number, exclude_id=money_id
                ):
                    money.number = number
                if isinstance(row.get("description"), str):
                    money.description = row["description"][:500]
                self.db.flush()
                mapping[row["id"]] = money_id
                continue
            name = row.get("name")
            mapping[row["id"]] = ledger_service.copy_category(self.db, book_id, target_by_key, {
                "kind": row.get("kind"),
                "number": str(row["number"])[:12] if row.get("number") else None,
                "name": str(name)[:120] if name else None,
                "template_key": row.get("template_key") if isinstance(row.get("template_key"), str) else None,
                "is_system": bool(row.get("is_system")), "is_archived": bool(row.get("is_archived")),
                "sort_index": row.get("sort_index") if isinstance(row.get("sort_index"), int) else 0,
                "is_group": bool(row.get("is_group")),
                "description": str(row["description"])[:500] if row.get("description") else None,
            })
        # Gruppen: erst Gruppen unter Gruppen (Ebene 1), dann Konten - Trigger prüft Mandant/Art/Tiefe
        dropped = 0
        for row in sorted(rows, key=lambda item: (not item.get("is_group"), item["id"])):
            child, parent = mapping.get(row["id"]), mapping.get(row.get("parent_id")) if row.get("parent_id") else None
            if child is None or parent is None:
                continue
            savepoint = self.db.begin_nested()
            try:
                self.db.execute(update(LedgerAccount).where(LedgerAccount.id == child).values(parent_id=parent))
                savepoint.commit()
            except SQLAlchemyError:  # erwartet (Trigger HX003/HX005): unstimmige Gruppe im Archiv
                savepoint.rollback()  # Konto bleibt ohne Gruppe, Warnung im Importbericht
                dropped += 1
        if dropped:
            self.warnings.append(f"ledger_account: {dropped} Gruppen-Zuordnung(en) nicht übernommen.")
        for row in self._t("tenant_finance_settings")[:1]:
            data = self._resolve_row("tenant_finance_settings", row)
            chart = data.get("accounting_chart") if data.get("accounting_chart") in ("jugendverein", "verein") else None
            enabled = bool(data.get("accounting_enabled")) and chart is not None and data.get("accounting_enabled_at") is not None
            self.db.add(self._build(TenantFinanceSettings, data, {
                "tenant_id": new_tenant_id, "accounting_enabled": enabled, "accounting_chart": chart, "updated_by": None,
            }))
            # FB (1730): die Methode/der Kontenrahmen ist die Wahrheit im Standard-Buch.
            if enabled:
                book = self.db.get(finance_book_service.FinanceBook, book_id)
                if book is not None:
                    book.method = "double"
                    book.chart = chart
        self.db.flush()
        return mapping

    def _import_fiscal_years(self, new_tenant_id: int, cycle_config_map: dict[int, int], finance_account_map: dict[int, int]) -> None:
        from app.models import FiscalYear

        category_map: dict[int, int] = getattr(self, "_ledger_category_map", {})
        money_map: dict[int, int] = {}

        def money_account(old_finance_account_id) -> int | None:
            new_finance_account_id = finance_account_map.get(old_finance_account_id) if old_finance_account_id else None
            if new_finance_account_id is None:
                return None
            if new_finance_account_id not in money_map:
                money_map[new_finance_account_id] = self.db.scalar(
                    text("SELECT public.hocx_ledger_money_account(:account, :book)"),
                    {"account": new_finance_account_id, "book": getattr(self, "_default_book_id", None)},
                )
            return money_map[new_finance_account_id]

        def snapshot(row: dict) -> list | None:
            # Eingefrorene Kontennamen (0880): Konto-IDs auf die neue Organisation umschlüsseln;
            # nicht zuordenbare Einträge fallen weg (die Auswertung zeigt dann den aktuellen Namen)
            if row.get("status") != "closed" or not isinstance(row.get("account_snapshot"), list):
                return None
            def int_id(value) -> int | None:
                return value if isinstance(value, int) and not isinstance(value, bool) else None

            items = []
            for item in row["account_snapshot"]:
                if not isinstance(item, dict):
                    continue
                finance_id, account_id = int_id(item.get("finance_account_id")), int_id(item.get("account_id"))
                if finance_id is not None:
                    new_id = money_account(finance_id)
                else:
                    new_id = category_map.get(account_id) if account_id is not None else None
                if new_id is None:
                    continue
                items.append({
                    "account_id": new_id,
                    "kind": item.get("kind") if item.get("kind") in ("asset", "liability", "equity", "income", "expense", "clearing") else None,
                    "number": str(item["number"])[:12] if item.get("number") else None,
                    "name": str(item["name"])[:120] if item.get("name") else None,
                    "template_key": item["template_key"][:64] if isinstance(item.get("template_key"), str) else None,
                    "finance_account_id": finance_account_map.get(finance_id) if finance_id is not None else None,
                    "finance_account_name": str(item["finance_account_name"])[:200] if item.get("finance_account_name") else None,
                    # Kontenrahmen (1700): Gruppe umgeschlüsselt
                    "parent_id": category_map.get(int_id(item.get("parent_id"))) if int_id(item.get("parent_id")) is not None else None,
                    "parent_number": str(item["parent_number"])[:12] if item.get("parent_number") else None,
                    "is_group": bool(item.get("is_group")),
                })
            return items

        from app.services import finance_book_service
        book_id = getattr(self, "_default_book_id", None) or finance_book_service.ensure_default(self.db, new_tenant_id).id
        for row in self._t("fiscal_year"):
            year = self._build(FiscalYear, row, {
                "tenant_id": new_tenant_id,
                "book_id": book_id,  # FB (1730): Geschäftsjahre je Buch (hier das Standard-Buch der Kopie)
                "cycle_config_id": cycle_config_map.get(row["cycle_config_id"]) if row.get("cycle_config_id") else None,
                "closed_by": None,
                "reopened_by": None,
                "account_snapshot": snapshot(row),
            })
            self.db.add(year)
        self.db.flush()

    def _import_attendance_fines(self, protocol_map, participant_map, finance_account_map, finance_transaction_map) -> None:
        # Ältere Archive können doppelte Bussen enthalten (vor Migration 0116). Pro Protokoll,
        # Teilnehmer und Typ bleibt wie in 0116 die Busse mit dem stärksten Status bzw. die
        # älteste - sonst bräche der Unique-Index den ganzen Import ab.
        status_rank = {"collected": 0, "refunded": 0, "pending": 1}
        keepers: dict[tuple, dict] = {}
        for row in self._t("attendance_fine"):
            data = self._resolve_row("attendance_fine", row)
            participant_key = f"id:{data['participant_id']}" if data.get("participant_id") else f"name:{data.get('participant_name_snapshot')}"
            key = (data["protocol_id"], participant_key, data.get("fine_type"))
            rank = (status_rank.get(data.get("status"), 2), str(data.get("created_at") or ""), data.get("id") or 0)
            current = keepers.get(key)
            if current is None or rank < current["rank"]:
                keepers[key] = {"rank": rank, "data": data}
        skipped = len(self._t("attendance_fine")) - len(keepers)
        if skipped:
            self.warnings.append(f"attendance_fine: {skipped} doppelte Busse(n) zusammengeführt.")
        for keeper in keepers.values():
            data = keeper["data"]
            new_protocol_id = protocol_map.get(data["protocol_id"])
            new_account_id = finance_account_map.get(data["account_id"])
            if new_protocol_id is None or new_account_id is None:
                continue
            new_row = self._build(AttendanceFine, data, {
                "protocol_id": new_protocol_id,
                "participant_id": participant_map.get(data["participant_id"]) if data.get("participant_id") else None,
                "account_id": new_account_id,
                "collected_transaction_id": finance_transaction_map.get(data["collected_transaction_id"]) if data.get("collected_transaction_id") else None,
                "refund_transaction_id": finance_transaction_map.get(data["refund_transaction_id"]) if data.get("refund_transaction_id") else None,
                "closed_in_protocol_id": protocol_map.get(data["closed_in_protocol_id"]) if data.get("closed_in_protocol_id") else None,
            })
            self.db.add(new_row)
        self.db.commit()

    def _import_task_packages(self, new_tenant_id, *, cycle_config_map, participant_map, list_definition_map, list_entry_map) -> dict[int, int]:
        package_map = self._import_simple(TaskPackage, self._t("task_package"), "task_package", {"tenant_id": new_tenant_id})
        self._task_package_map = package_map
        for row in self._t("task_package_cycle"):
            package_id = package_map.get(row["task_package_id"])
            cycle_config_id = cycle_config_map.get(row["cycle_config_id"])
            if package_id is None or cycle_config_id is None:
                continue
            self.db.add(self._build(TaskPackageCycle, row, {"task_package_id": package_id, "cycle_config_id": cycle_config_id}))
        item_map: dict[int, int] = {}
        for row in self._t("task_package_item"):
            package_id = package_map.get(row["task_package_id"])
            if package_id is None:
                continue
            responsible = []
            for entry in row.get("responsible_json") or []:
                if entry.get("participant_id"):
                    participant_id = participant_map.get(entry["participant_id"])
                    if participant_id:
                        responsible.append({"participant_id": participant_id})
                elif entry.get("list_definition_id") and entry.get("list_entry_id"):
                    list_definition_id = list_definition_map.get(entry["list_definition_id"])
                    list_entry_id = list_entry_map.get(entry["list_entry_id"])
                    if list_definition_id and list_entry_id:
                        responsible.append({"list_definition_id": list_definition_id, "list_entry_id": list_entry_id})
            new_row = self._build(TaskPackageItem, row, {"task_package_id": package_id, "responsible_json": responsible})
            self.db.add(new_row)
            self.db.flush()
            item_map[row["id"]] = new_row.id
        self.db.commit()
        return item_map

    def _import_protocol_todo_assignees(self, todo_map: dict[int, int], participant_map: dict[int, int]) -> None:
        for row in self._t("protocol_todo_assignee"):
            todo_id = todo_map.get(row["protocol_todo_id"])
            participant_id = participant_map.get(row["participant_id"])
            if todo_id is None or participant_id is None:
                continue
            self.db.add(ProtocolTodoAssignee(protocol_todo_id=todo_id, participant_id=participant_id, sort_index=row.get("sort_index") or 0))
        self.db.commit()

    def _import_protocol_todo_files(self, todo_map: dict[int, int], stored_file_map: dict[int, int]) -> None:
        for row in self._t("protocol_todo_file"):
            todo_id = todo_map.get(row["protocol_todo_id"])
            stored_file_id = stored_file_map.get(row["stored_file_id"])
            if todo_id is None or stored_file_id is None:
                continue
            self.db.add(ProtocolTodoFile(protocol_todo_id=todo_id, stored_file_id=stored_file_id, sort_index=row.get("sort_index") or 0))
        self.db.commit()

    def _import_protocol_todos(
        self, new_tenant_id, protocol_element_block_map, participant_map, event_map, protocol_map, submission_assignment_map,
        *, task_package_item_map: dict[int, int] | None = None, cycle_config_map: dict[int, int] | None = None,
    ) -> dict[int, int]:
        id_map: dict[int, int] = {}
        # Nur echte Sammelpendenzen (ohne eigene Eltern) dürfen Eltern sein - ein manipuliertes Archiv
        # verschachtelt sonst oder hängt Kinder an gewöhnliche Pendenzen
        collective_parents: dict[int, int] = {}
        task_package_item_map = task_package_item_map or {}
        cycle_config_map = cycle_config_map or {}
        # Sammelpendenz (0960): Eltern-Pendenzen zuerst, damit jedes Kind beim Einfügen schon auf die
        # neue Eltern-Pendenz zeigt (Kinder teilen deren Position im Block, uq_protocol_todo_block_sort)
        for row in sorted(self._t("protocol_todo"), key=lambda item: bool(item.get("parent_id"))):
            data = self._resolve_row("protocol_todo", row)
            new_row = self._build(ProtocolTodo, data, {
                "tenant_id": new_tenant_id,
                "task_package_item_id": task_package_item_map.get(data["task_package_item_id"]) if data.get("task_package_item_id") else None,
                "cycle_config_id": cycle_config_map.get(data["cycle_config_id"]) if data.get("cycle_config_id") else None,
                "occurrence_key": remap_occurrence_key(data.get("occurrence_key"), event_map),
                "protocol_element_block_id": protocol_element_block_map.get(data["protocol_element_block_id"]) if data.get("protocol_element_block_id") else None,
                "assigned_participant_id": participant_map.get(data["assigned_participant_id"]) if data.get("assigned_participant_id") else None,
                "due_event_id": event_map.get(data["due_event_id"]) if data.get("due_event_id") else None,
                "closed_in_protocol_id": protocol_map.get(data["closed_in_protocol_id"]) if data.get("closed_in_protocol_id") else None,
                "submission_assignment_id": submission_assignment_map.get(data["submission_assignment_id"]) if data.get("submission_assignment_id") else None,
                "element_ref": self._remap_public_refs(data.get("element_ref")),
                "fine_rule_id": None,
                # Eltern-Pendenz fehlt im Archiv (beschädigt): das Kind wird eine gewöhnliche Pendenz
                "parent_id": collective_parents.get(data["parent_id"]) if data.get("parent_id") else None,
            })
            self.db.add(new_row)
            self.db.flush()
            id_map[row["id"]] = new_row.id
            if new_row.completion_mode == "individual" and new_row.parent_id is None:
                collective_parents[row["id"]] = new_row.id
        self.db.commit()
        return id_map

    def _import_todo_fines(self, new_tenant_id, participant_map, finance_account_map, todo_map, finance_transaction_map) -> None:
        """Pendenzen-Bussen (Format mit 0169): Tarife, Regeln, Tarif je Person, Regel je Todo und
        fixierte Bussen. Ältere Archive haben keine dieser Tabellen."""
        users = self._t("app_user" if self.format_version >= 4 else "participant")
        todo_fine_transfer.restore(
            self.db, new_tenant_id,
            groups=self._t("fine_tariff_group"),
            rules=self._t("todo_fine_rule"),
            children={table: self._t(table) for table in todo_fine_transfer.CHILD_MODELS},
            fines=[self._resolve_row("todo_fine", row) for row in self._t("todo_fine")],
            person_groups={row["id"]: row.get("fine_tariff_group_id") for row in users if row.get("fine_tariff_group_id")},
            todo_rules={row["id"]: row.get("fine_rule_id") for row in self._t("protocol_todo") if row.get("fine_rule_id")},
            build=lambda model, data, overrides: self._build(model, data, overrides),
            participant_map=participant_map,
            finance_account_map=finance_account_map,
            task_package_map=getattr(self, "_task_package_map", {}),
            role_map=getattr(self, "_role_map", {}),
            todo_map=todo_map,
            finance_transaction_map=finance_transaction_map,
            user_map=lambda value: value,
        )

    def _import_agenda_items(
        self, new_tenant_id: int, template_map: dict[int, int], template_element_map: dict[int, int],
        protocol_map: dict[int, int], protocol_element_map: dict[int, int],
    ) -> None:
        for row in self._t("agenda_item"):
            template_id = template_map.get(row["template_id"])
            if template_id is None:
                continue
            data = self._resolve_row("agenda_item", row)
            self.db.add(self._build(AgendaItem, data, {
                "tenant_id": new_tenant_id,
                "template_id": template_id,
                "template_element_id": template_element_map.get(data["template_element_id"]) if data.get("template_element_id") else None,
                "protocol_id": protocol_map.get(data["protocol_id"]) if data.get("protocol_id") else None,
                "protocol_element_id": protocol_element_map.get(data["protocol_element_id"]) if data.get("protocol_element_id") else None,
            }))
        self.db.commit()

    def _remap_todo_repeat_sources(self, todo_map: dict[int, int]) -> None:
        """Second pass for blocks bound to a todo ("Wiederholen aus Todo") - the todos are
        created after the blocks, see remap_repeat_source_todo."""
        for block_id in self._todo_repeat_block_ids:
            block = self.db.get(ProtocolElementBlock, block_id)
            new_config = remap_repeat_source_todo(block.configuration_snapshot_json if block else None, todo_map)
            if new_config is not None:
                block.configuration_snapshot_json = new_config
                self.db.add(block)
        self.db.commit()

    # ── photo albums / cycle snapshots ────────────────────────────────────

    def _import_photo_albums(
        self, new_tenant_id: int, cycle_config_map: dict[int, int], submission_assignment_map: dict[int, int]
    ) -> dict[str, uuid.UUID]:
        album_map: dict[str, uuid.UUID] = {}
        for row in self._t("photo_album"):
            overrides: dict[str, Any] = {"tenant_id": new_tenant_id}
            if row.get("cycle_config_id") is not None:
                overrides["cycle_config_id"] = cycle_config_map.get(row["cycle_config_id"])
                if overrides["cycle_config_id"] is None:
                    continue
            if row.get("submission_assignment_id") is not None:
                overrides["submission_assignment_id"] = submission_assignment_map.get(row["submission_assignment_id"])
                if overrides["submission_assignment_id"] is None:
                    # Abgabe not part of this import (scope "full") - ck_photo_album_kind_fields
                    # needs it, so the auto album can't exist; it's re-created on demand.
                    continue
                overrides["submission_element_ref"] = self._remap_public_refs(row.get("submission_element_ref"))
            # photo_album's primary key IS its public identity (album URLs, partner shares,
            # share links) - kept like a public_id whenever it's still free.
            new_album = self._build(PhotoAlbum, row, overrides)
            new_album.id = self._claim_uuid(PhotoAlbum, "id", str(row["id"]))
            self.db.add(new_album)
            album_map[str(row["id"]).lower()] = new_album.id
        self.db.flush()
        for row in self._t("photo_album_item"):
            new_album_id = album_map.get(str(row.get("album_id")).lower())
            old_file_id = str(row.get("file_id")).lower()
            if new_album_id is None or old_file_id not in self._imported_file_public_ids:
                continue
            self.db.add(PhotoAlbumItem(
                album_id=new_album_id,
                file_id=uuid.UUID(self._public_id_map.get(old_file_id, old_file_id)),
                is_best=bool(row.get("is_best")),
                best_override=row.get("best_override"),
                share_pending=bool(row.get("share_pending")),
                # Nur bekannte Herkunft übernehmen (DB-CHECK), alles andere gilt als manuell.
                auto_source="capture_date" if row.get("auto_source") == "capture_date" else None,
            ))
        self.db.commit()
        return album_map

    # ── links, feeds, partner relations, tenant settings ──────────────────

    def _import_submission_links(self, new_tenant_id: int, submission_assignment_map: dict[int, int]) -> None:
        """Abgabebox-Links with their tokens and Abgabe assignment (scope full_abgabebox). Older
        archives and exports without Abgabebox carry none - the tenant then gets the default
        link every new tenant starts with, with every imported Abgabe attached."""
        if not self._t("submission_link"):
            submission_link_service.attach_assignments(
                self.db,
                submission_link_service.create_default_link(self.db, new_tenant_id),
                list(submission_assignment_map.values()),
            )
            self.db.commit()
            return
        link_map: dict[int, int] = {}
        for row in self._t("submission_link"):
            new_link = self._build(SubmissionLink, row, {
                "tenant_id": new_tenant_id,
                "token": self._claim_token(
                    SubmissionLink, row.get("token"), submission_link_service.generate_token, f"Abgabebox-Link '{row.get('name')}'"
                ),
            })
            self.db.add(new_link)
            self.db.flush()
            link_map[row["id"]] = new_link.id
        for row in self._t("submission_assignment_link"):
            new_assignment_id = submission_assignment_map.get(row.get("assignment_id"))
            new_link_id = link_map.get(row.get("link_id"))
            if new_assignment_id is not None and new_link_id is not None:
                self.db.execute(
                    pg_insert(submission_assignment_link_table)
                    .values(assignment_id=new_assignment_id, link_id=new_link_id)
                    .on_conflict_do_nothing()
                )
        self.db.commit()

    def _import_share_links(self, new_tenant_id: int, album_map: dict[str, uuid.UUID]) -> None:
        for row in self._t("share_link"):
            data = self._resolve_row("share_link", row)
            overrides: dict[str, Any] = {
                "tenant_id": new_tenant_id,
                "token": self._claim_token(
                    ShareLink, data.get("token"), share_link_service.generate_token, f"Freigabe-Link '{data.get('name')}'"
                ),
            }
            if data.get("album_id") is not None:
                overrides["album_id"] = album_map.get(str(data["album_id"]).lower())
                if overrides["album_id"] is None:
                    continue
            new_link = self._build(ShareLink, data, overrides)
            new_link.id = self._claim_uuid(ShareLink, "id", str(row["id"]))
            self.db.add(new_link)
            self.db.flush()
            for file_row in self._t("share_link_file"):
                if str(file_row.get("share_link_id")).lower() != str(row["id"]).lower():
                    continue
                old_file_id = str(file_row.get("file_id")).lower()
                if old_file_id not in self._imported_file_public_ids:
                    continue
                self.db.add(ShareLinkFile(
                    share_link_id=new_link.id, file_id=uuid.UUID(self._public_id_map.get(old_file_id, old_file_id))
                ))
        self.db.commit()

    def _import_calendar_feeds(self, new_tenant_id: int) -> None:
        """Kalender-Abos with their token (exported in plaintext, re-encrypted with this
        installation's ADMIN_AUTH_SECRET) - subscribed calendar URLs keep working."""
        for row in self._t("calendar_feed"):
            data = self._resolve_row("calendar_feed", row)
            if data.get("user_id") is None:
                self._warn_missing_user("calendar_feed", row.get("user_id"))
                continue
            token = row.get("token")
            if not token or self.db.scalar(
                select(CalendarFeed.id).where(CalendarFeed.token_hash == calendar_feed_service.hash_token(token))
            ) is not None:
                if token:
                    self.warnings.append(
                        f"Kalender-Abo von '{row.get('user_id')}': Token bereits vergeben - neue Abo-URL erzeugt."
                    )
                token = calendar_feed_service.generate_token()
            self.db.add(self._build(CalendarFeed, data, {
                "tenant_id": new_tenant_id,
                "token_hash": calendar_feed_service.hash_token(token),
                "token_encrypted": encrypt_secret(token),
            }))
        self.db.commit()

    def _import_fine_tariff(self, new_tenant_id: int, finance_account_map: dict[int, int]) -> None:
        """Zentraler Bussentarif. Exporte vor 0113 kennen fine_tariff nicht - dann wird der
        Tarif wie in der Migration aus den Anwesenheitsblöcken der Elementdefinitionen
        abgeleitet (häufigster Wert), bevor element_config die Blockwerte entfernt."""
        rows = self._t("fine_tariff")
        if rows:
            source = rows[0]
            account_id = finance_account_map.get(source.get("account_id")) if source.get("account_id") is not None else None
            amount_late = source.get("amount_late") or 0
            amount_absent = source.get("amount_absent") or 0
        else:
            derived = derive_fine_tariff([row.get("configuration_json") for row in self._t("element_definition")])
            if derived is None:
                return
            try:
                account_id = finance_account_map.get(int(derived["account_id"]))
            except (TypeError, ValueError):
                account_id = None
            amount_late = derived["amount_late"]
            amount_absent = derived["amount_absent"]
        self.db.add(FineTariff(tenant_id=new_tenant_id, account_id=account_id, amount_late=amount_late, amount_absent=amount_absent))
        self.db.commit()

    def _archive_has_fines(self) -> bool:
        """Dieselben Merkmale wie der Bestandsschutz in Migration 1040: Bussen, Tarifgruppen, Regeln,
        ein Vereinstarif mit Betrag oder Konto, eine Vorlage mit eigenem Tarif, ein Bussen-Block."""
        if self._t("attendance_fine") or self._t("todo_fine") or self._t("fine_tariff_group") or self._t("todo_fine_rule"):
            return True
        if any(float(row.get("amount_late") or 0) > 0 or float(row.get("amount_absent") or 0) > 0 or row.get("account_id") is not None
               for row in self._t("fine_tariff")):
            return True
        if any(row.get("fine_tariff_override") for row in self._t("template")):
            return True
        for row in self._t("element_definition"):
            config = row.get("configuration_json") or {}
            code = row.get("element_type_id")
            # Archive tragen den Typ als Code oder als ID (LOOKUP_COLUMNS); 14 = fine_list, 9 = attendance
            if code in (14, "fine_list") or (code in (9, "attendance") and isinstance(config, dict) and config.get("fines_enabled")):
                return True
        return False

    def _import_tenant_settings(self, new_tenant_id: int) -> None:
        feature_rows = list(self._t("tenant_feature"))
        imported: set[str] = set()
        for row in feature_rows:
            if self.db.get(Feature, row.get("feature_code")) is None:
                self.warnings.append(f"Feature '{row.get('feature_code')}' existiert auf dieser Installation nicht - übersprungen.")
                continue
            self.db.add(self._build(TenantFeature, row, {
                "tenant_id": new_tenant_id, "enabled_by_admin_id": self._admin_id_for(row.get("enabled_by_admin_id")),
            }))
            imported.add(row.get("feature_code"))
        # Archive von vor 0158_feature_entitlements kennen die damals frei verfügbaren Features
        # noch nicht als buchbar: wie beim Backfill als Zusatzmodul übernehmen (Bestandsschutz).
        if feature_rows and not any("access" in row for row in feature_rows):
            for code in FEATURES_GRANDFATHERED_0158:
                if code not in imported and self.db.get(Feature, code) is not None:
                    self.db.add(TenantFeature(tenant_id=new_tenant_id, feature_code=code, access="full", source="addon"))
        # Archive vor 1.15 (Migration 1040): das Bussen-System steckte in finance - fines mit
        # demselben Zugang und derselben Quelle wie finance übernehmen (Bestandsschutz)
        if "fines" not in imported and self.db.get(Feature, "fines") is not None:
            self.db.flush()
            finance = self.db.scalars(
                select(TenantFeature).where(TenantFeature.tenant_id == new_tenant_id, TenantFeature.feature_code == "finance")
            ).first()
            if finance is not None:
                self.db.add(TenantFeature(tenant_id=new_tenant_id, feature_code="fines", access=finance.access, source=finance.source))
        for row in self._t("tenant_storage_package"):
            if self.db.get(StoragePackage, row.get("package_code")) is None:
                self.warnings.append(f"Speicherpaket '{row.get('package_code')}' existiert auf dieser Installation nicht - übersprungen.")
                continue
            self.db.add(self._build(TenantStoragePackage, row, {
                "tenant_id": new_tenant_id, "added_by_admin_id": self._admin_id_for(row.get("added_by_admin_id")),
            }))
        self.db.commit()

    def _import_tenant_trusts(self, new_tenant_id: int) -> None:
        """Vertrauensbeziehungen werden nie aus dem Archiv übernommen (Security-Audit SEC-001): ein
        Archiv belegt keine Zustimmung des Partners, und der neue Mandant ist nicht der, dem der
        Partner vertraut hat. Trust entsteht wie gewohnt, sobald der Partner eine (wieder
        ausgesprochene) Album-Einladung annimmt - siehe _import_album_shares."""
        skipped = sum(1 for _ in self._t("tenant_trust"))
        if skipped:
            self.warnings.append(
                f"{skipped} Vertrauensbeziehung(en) zu anderen Mandanten nicht übernommen - sie entstehen neu, "
                "sobald der Partner eine Album-Einladung annimmt."
            )

    def _import_album_shares(self, new_tenant_id: int, album_map: dict[str, uuid.UUID]) -> None:
        """Album-Freigaben nur als neue, offene Einladungen (Security-Audit SEC-001).

        Ein Archiv belegt keine Zustimmung eines anderen Mandanten - es kann von einem Umzug
        stammen, aber genauso eine Kopie eines noch bestehenden Mandanten oder manipuliert sein.
        Deshalb:
        - eigene Alben, die mit einem Partner geteilt waren: wieder als Einladung (`pending`) an
          den Partner, der erneut zustimmen muss; Standort-Freigabe wie im Archiv.
        - Einladungen in Alben anderer Mandanten (`partner_album`) und die dort abgelegten eigenen
          Fotos (`partner_album_item`) werden verworfen - der Partner kann neu einladen.
        Gleiche Regel wie beim Mandanten-Restore aus dem Backup (COPY_EXCLUDED_TABLES), dort
        fallen Freigaben ganz weg."""
        reinvited: set[str] = set()
        dropped_received = 0
        for row in self._t("photo_album_tenant_share"):
            data = self._resolve_row("photo_album_tenant_share", row)
            if data.get("direction") == "partner_album":
                dropped_received += 1
                continue
            partner = self._lookup_tenant_by_public_id(data.get("partner_tenant_public_id"))
            if partner is None or partner.id == new_tenant_id:
                self.warnings.append("Album-Freigabe mit einem Mandanten, der auf dieser Installation fehlt - übersprungen.")
                continue
            album_id = album_map.get(str(data.get("album_id")).lower())
            if album_id is None:
                continue
            self.db.execute(
                pg_insert(PhotoAlbumTenantShare)
                .values(
                    album_id=album_id, tenant_id=partner.id, status="pending", invited_by=None,
                    share_location=bool(data.get("share_location", True)),
                    partner_public_links=bool(data.get("partner_public_links", True)),
                )
                .on_conflict_do_nothing()
            )
            reinvited.add(partner.name)
        dropped_received_items = sum(1 for _ in self._t("partner_album_item"))
        if dropped_received:
            self.warnings.append(
                f"{dropped_received} Freigabe(n) für Alben anderer Mandanten nicht übernommen"
                + (f" (inkl. {dropped_received_items} dort abgelegter Fotos)" if dropped_received_items else "")
                + " - der jeweilige Partner muss neu einladen."
            )
        if reinvited:
            self.warnings.append(
                "Album-Freigaben als neue Einladung an folgende Mandanten verschickt (Zustimmung erneut nötig): "
                + ", ".join(sorted(reinvited))
            )
        self.db.commit()

    def _import_table_snapshots(
        self, new_tenant_id: int, cycle_config_map: dict[int, int], *,
        list_definition_map: dict[int, int], list_entry_map: dict[int, int],
        participant_map: dict[int, int], event_map: dict[int, int],
    ) -> None:
        for row in self._t("table_snapshot"):
            data = self._resolve_row("table_snapshot", row)
            new_cycle_config_id = cycle_config_map.get(data.get("cycle_config_id"))
            if new_cycle_config_id is None:
                continue
            self.db.add(self._build(TableSnapshot, data, {
                "tenant_id": new_tenant_id,
                "cycle_config_id": new_cycle_config_id,
                "snapshot_json": remap_table_snapshot_rows(
                    data.get("table_name"), data.get("snapshot_json"), new_tenant_id=new_tenant_id,
                    list_definition_map=list_definition_map, list_entry_map=list_entry_map,
                    participant_map=participant_map, event_map=event_map, public_id_map=self._public_id_map,
                ),
            }))
        self.db.commit()


    def _import_user_template_access(self, new_tenant_id: int, template_map: dict[int, int]) -> None:
        for row in self._t("user_template_access"):
            data = self._resolve_row("user_template_access", row)
            new_template_id = template_map.get(row["template_id"])
            if new_template_id is None:
                continue
            if data.get("user_id") is None:
                self._warn_missing_user("user_template_access", row.get("user_id"))
                continue
            self.db.add(self._build(UserTemplateAccess, data, {"tenant_id": new_tenant_id, "template_id": new_template_id}))
        self.db.commit()

    def _import_user_protocol_access(self, new_tenant_id: int, protocol_map: dict[int, int]) -> None:
        for row in self._t("user_protocol_access"):
            data = self._resolve_row("user_protocol_access", row)
            new_protocol_id = protocol_map.get(row["protocol_id"])
            if new_protocol_id is None:
                continue
            if data.get("user_id") is None:
                self._warn_missing_user("user_protocol_access", row.get("user_id"))
                continue
            self.db.add(self._build(UserProtocolAccess, data, {"tenant_id": new_tenant_id, "protocol_id": new_protocol_id}))
        self.db.commit()

    def _import_user_protocol_scrolls(self, protocol_map: dict[int, int]) -> None:
        for row in self._t("user_protocol_scroll"):
            data = self._resolve_row("user_protocol_scroll", row)
            new_protocol_id = protocol_map.get(row["protocol_id"])
            if new_protocol_id is None:
                continue
            if data.get("user_id") is None:
                self._warn_missing_user("user_protocol_scroll", row.get("user_id"))
                continue
            # Composite primary key: build_row intentionally only drops a literal `id`,
            # so both remapped key columns are supplied explicitly here.
            self.db.add(self._build(UserProtocolScroll, data, {"protocol_id": new_protocol_id}))
        self.db.commit()

    def _import_protocol_writers(self, new_tenant_id: int, protocol_map: dict[int, int]) -> None:
        """Schreibende der Protokolle (Vier-Augen-Prinzip, E2). Das Konto muss im neuen Mandanten
        auflösbar sein, sonst entfällt die Zeile mit Warnung (user_id ist Teil des Schlüssels)."""
        for row in self._t("protocol_writer"):
            data = self._resolve_row("protocol_writer", row)
            new_protocol_id = protocol_map.get(row["protocol_id"])
            if new_protocol_id is None:
                continue
            if data.get("user_id") is None:
                self._warn_missing_user("protocol_writer", row.get("user_id"))
                continue
            self.db.add(self._build(ProtocolWriter, data, {"tenant_id": new_tenant_id, "protocol_id": new_protocol_id}))
        self.db.commit()


def _resolve_within_extract_dir(base_dir: Path, relative_name: str) -> Path:
    """Resolves `relative_name` against `base_dir` and rejects any result that would land
    outside of it - covers both `../../etc/passwd`-style traversal and absolute paths
    (`Path(base) / "/etc/passwd"` silently discards `base` per Python's own Path semantics,
    so an absolute member name would otherwise land wherever the attacker points it).
    Shared by _safe_extract() (zip member names) and TenantImportService._restore_file()
    (manifest.json's storage_path/profile_image_path fields) - both are attacker-controlled
    strings from the same untrusted import zip (audit S4, 2026-08-16)."""
    base_resolved = base_dir.resolve()
    target = (base_dir / relative_name).resolve()
    if not target.is_relative_to(base_resolved):
        raise ValueError(f"Unsicherer Pfad im Import-Archiv: {relative_name}")
    return target


IMPORT_FREE_RESERVE_BYTES = 1024**3


def _safe_extract(zf: zipfile.ZipFile, dest_dir: Path) -> None:
    infolist = zf.infolist()

    # Zip-bomb guard (M19): check declared entry count/uncompressed size before ever calling extractall,
    # which would otherwise happily write an unbounded amount of data to disk.
    if len(infolist) > MAX_IMPORT_ZIP_ENTRIES:
        raise ValueError(
            f"Import-Archiv enthält zu viele Dateien (> {MAX_IMPORT_ZIP_ENTRIES}) - Import abgebrochen."
        )
    total_uncompressed = sum(member.file_size for member in infolist)
    if total_uncompressed > MAX_IMPORT_ZIP_TOTAL_BYTES:
        raise ValueError(
            f"Import-Archiv ist entpackt zu gross (> {MAX_IMPORT_ZIP_TOTAL_BYTES // (1024 * 1024)} MB) - Import abgebrochen."
        )

    # Freier Platz für das Entpacken (Concurrency-Audit CONC-021): der Datenträger von /tmp teilen
    # sich Multipart-Puffer, Uploads und Exporte aller Mandanten - ein voller Datenträger liesse
    # alle anderen Uploads scheitern, statt dass dieser eine Import sauber abbricht.
    free_bytes = shutil.disk_usage(dest_dir).free
    if total_uncompressed + IMPORT_FREE_RESERVE_BYTES > free_bytes:
        raise ValueError("Zu wenig freier Speicher zum Entpacken des Import-Archivs - Import abgebrochen.")

    for member in infolist:
        _resolve_within_extract_dir(dest_dir, member.filename)
    zf.extractall(dest_dir)


def _document_types() -> tuple[str, ...]:
    from app.documents.doc_types import DOCUMENT_TYPE_KEYS

    return DOCUMENT_TYPE_KEYS


class ImportFileSource:
    """Woher die Dateien eines Imports kommen. Pfade (member) stammen aus dem Manifest und sind
    damit nicht vertrauenswürdig - jede Quelle prüft sie selbst."""

    def exists(self, member: str) -> bool:  # pragma: no cover - Schnittstelle
        raise NotImplementedError

    def store(self, db: Session, namespace: str, key: str, member: str) -> bool:  # pragma: no cover
        raise NotImplementedError

    def local_file(self, member: str):  # pragma: no cover - contextmanager -> Path
        raise NotImplementedError


class ExtractedDirSource(ImportFileSource):
    """Entpacktes ZIP (normaler Import mit 2-GiB-/Eintragsgrenze aus _safe_extract)."""

    def __init__(self, extract_dir: Path) -> None:
        self.extract_dir = extract_dir

    def _path(self, member: str) -> Path:
        return _resolve_within_extract_dir(self.extract_dir, member)

    def exists(self, member: str) -> bool:
        return self._path(member).is_file()

    def store(self, db: Session, namespace: str, key: str, member: str) -> bool:
        source = self._path(member)
        if not source.is_file():
            return False
        get_object_store().put_file(db, namespace, key, source)
        return True

    @contextlib.contextmanager
    def local_file(self, member: str):
        yield self._path(member)

# Registriert den Session-Hook überall, wo Personen-Blöcke geschrieben werden (nicht in app/core/db.py:
# der storage-worker bleibt ohne Protokoll-Dienste, tests/test_process_kind_secrets.py)
from app.services import protocol_contact_level as _protocol_contact_level  # noqa: F401,E402  Session-Hook: Kontaktdaten im Personen-Block stufen das offene Protokoll sofort
