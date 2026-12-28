import json
import re
import uuid
from dataclasses import dataclass
from typing import Annotated, Literal

from sqlalchemy import Text, cast, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from fastapi import APIRouter, Depends, File, Form, HTTPException, Path, Query, Response, UploadFile, status
from pydantic import ValidationError

from app.core.csv_limits import CsvTooManyRows
from app.core.db import get_db
from app.core.offload import run_coroutine_in_thread
from app.core.error_log import record_system_error
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, permission_denied, require_permission
from app.models import (
    DocumentTemplate,
    DocumentTemplateRevision,
    ElementDefinition,
    ListColumn,
    ListDefinition,
    ListEntry,
    Protocol,
    ProtocolElement,
    ProtocolElementBlock,
    SubmissionAssignment,
    SubmissionUpload,
    Template,
    TemplateElement,
    TemplateElementBlock,
)
from app.schemas.list_definition import (
    ListColumnConvertPreview,
    ListColumnConvertRequest,
    ListColumnCreate,
    ListColumnOrder,
    ListColumnUpdate,
    ListColumnUsage,
    ListClassificationChange,
    ListDefinitionCreate,
    ListDefinitionRead,
    ListDefinitionUpdate,
    ListEntryCreate,
    ListEntryRead,
    ListEntryUpdate,
)
from app.schemas.list_import import (
    ImportedListRef,
    ListFromFilePreview,
    ListFromFileResult,
    ListFromFileSpec,
    ListImportBatchRead,
    ListImportFormat,
    ListImportOptions,
    ListImportPreview,
    ListImportResult,
    ListImportSourceFile,
    ListImportUndoPreview,
    ListImportUndoResult,
    ListSourceFileRead,
    TabularNote,
    TabularReadingRead,
    TabularSheet,
)
from app.schemas.circle_source import ListCircleBinding
from app.services import (
    circle_source_service, field_values, list_classification, list_from_file_service, list_import_batch_service, list_import_source,
    list_profile_service, public_id_service, tabular_import,
)
from app.services.audit_service import AuditService
from app.services.list_import_service import ImportScope, ListImportService
from app.services.tabular_import import TabularImportError
from app.services.list_service import ListService
from app.services.submission_service import SubmissionService
from app.services.task_package_service import sync_packages_after_change
from app.core.sql_like import contains_pattern

router = APIRouter()
service = ListService()
import_service = ListImportService()
audit = AuditService()
submission_service = SubmissionService()


def _config_references_list(config: dict | None, list_definition_id: int) -> bool:
    """True if a block/row config's `linked_list_id` (whole-list "Gekoppelte Liste" mode)
    or any `rows[].linked_list_id` (row-link "Zeile aus Liste" mode) points at this list.
    Mirrors the shape read by list_snapshot_service.py - there's no FK for this JSONB link."""
    if not isinstance(config, dict):
        return False
    # A stored linked_list_id that isn't cleanly numeric only happens with already-
    # inconsistent data, but previously raised an uncaught ValueError straight into a 500
    # instead of just not matching (audit finding, 2026-08-25).
    try:
        linked_list_id = config.get("linked_list_id")
        if linked_list_id and int(linked_list_id) == list_definition_id:
            return True
        rows = config.get("rows")
        if isinstance(rows, list):
            for row in rows:
                row_linked_list_id = row.get("linked_list_id") if isinstance(row, dict) else None
                if row_linked_list_id and int(row_linked_list_id) == list_definition_id:
                    return True
    except (TypeError, ValueError):
        return False
    return False


def _list_link_candidates_sql(list_definition_id: int) -> list[str]:
    """LIKE-Muster für die Vorauswahl in SQL: jsonb::text schreibt ``"key": wert`` mit genau
    einem Leerzeichen; die ID steht als Zahl oder als Text. Präfixtreffer (12 → 123) prüft
    _config_references_list danach exakt."""
    return [f'%"linked_list_id": {list_definition_id}%', f'%"linked_list_id": "{list_definition_id}%']


def _list_definition_usages(db: Session, list_definition_id: int, tenant_id: int, *, limit: int = 10) -> list[dict]:
    """Wo eine Liste noch verknüpft ist: Bausteine (element_definition) und Protokolle, deren
    Block-Konfiguration auf sie zeigt. Löschen einer verknüpften Liste würde offene Protokolle auf
    veralteten Daten einfrieren und neue beim Snapshot brechen (H7, 2026-08-12).

    Audit 07 (C10): Vorauswahl per LIKE in SQL statt alle Konfigurationen des Mandanten in Python
    zu laden; U4: die Fundstellen werden genannt statt nur «noch verknüpft»."""
    patterns = _list_link_candidates_sql(list_definition_id)
    usages: list[dict] = []
    element_rows = db.execute(
        select(ElementDefinition.public_id, ElementDefinition.title, ElementDefinition.configuration_json).where(
            ElementDefinition.tenant_id == tenant_id,
            or_(*[cast(ElementDefinition.configuration_json, Text).like(pattern) for pattern in patterns]),
        )
    ).all()
    for row in element_rows:
        for block in (row.configuration_json or {}).get("blocks", []):
            block_config = block.get("configuration_json") if isinstance(block, dict) else None
            if _config_references_list(block_config, list_definition_id):
                usages.append({"kind": "element", "id": str(row.public_id), "name": row.title})
                break

    protocol_rows = db.execute(
        select(Protocol.id, Protocol.public_id, Protocol.protocol_number, Protocol.title, ProtocolElementBlock.configuration_snapshot_json)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .join(Protocol, Protocol.id == ProtocolElement.protocol_id)
        .where(
            Protocol.tenant_id == tenant_id,
            or_(*[cast(ProtocolElementBlock.configuration_snapshot_json, Text).like(pattern) for pattern in patterns]),
        )
    ).all()
    seen_protocols: set[int] = set()
    for row in protocol_rows:
        if row.id in seen_protocols:
            continue
        if _config_references_list(row.configuration_snapshot_json, list_definition_id):
            seen_protocols.add(row.id)
            usages.append({"kind": "protocol", "id": str(row.public_id), "name": row.title or row.protocol_number, "number": row.protocol_number})
    return usages[:limit] if limit else usages


def _list_definition_in_use(db: Session, list_definition_id: int, tenant_id: int) -> bool:
    return bool(_list_definition_usages(db, list_definition_id, tenant_id, limit=1))


def _sync_after_entry_change(db: Session, *, tenant_id: int, list_definition_id: int) -> None:
    """Nach dem Speichern eines Eintrags Aufgabenpakete und Abgabe-Todos nachführen. Best effort
    (Audit 07, C11): der Eintrag ist schon gespeichert - eine 500 verleitete zum erneuten Senden
    und damit zu Duplikaten. Fehler landen in system_error_log, submission_todo_sync holt nach."""
    sync_packages_after_change(db, tenant_id=tenant_id, list_definition_id=list_definition_id)
    try:
        submission_service.sync_todos_for_list(db, tenant_id=tenant_id, list_definition_id=list_definition_id)
    except Exception as exc:
        db.rollback()
        record_system_error(db, exc=exc, tenant_id=tenant_id)


@router.get("/list-circle-bindings", response_model=list[ListCircleBinding])
def list_circle_bindings(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Kennzeichen an den Listen (1.16, L1): welche Lesekreise eine Liste steuert, welche Spalten
    dafür gesperrt sind und dass Ändern einen MFA-Nachweis verlangt. Nur Namen der Kreise."""
    require_permission(user, P.MEETINGS_EDIT)
    return circle_source_service.list_bindings(db, user.current_tenant_id, viewer=user)


@router.get("/lists", response_model=list[ListDefinitionRead])
def list_definitions(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    return service.list_definitions(db, user=user)


@router.post("/lists", response_model=ListDefinitionRead, status_code=status.HTTP_201_CREATED)
def create_definition(
    payload: ListDefinitionCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    if payload.classification > list_classification.max_level(user):
        # Nur anlegen, was man danach selbst sieht (1.18, P5)
        raise HTTPException(status_code=403, detail={"code": "classification_above_clearance", "message": "classification_above_clearance"})
    try:
        return service.create_definition(db, payload, tenant_id=user.current_tenant_id, user=user)
    except field_values.FieldValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=exc.detail()) from exc
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Liste konnte nicht erstellt werden") from exc


def _get_definition_or_404(db: Session, list_definition_id: uuid.UUID, user: CurrentUser) -> ListDefinition:
    definition = public_id_service.get_by_public_id(db, ListDefinition, list_definition_id, tenant_id=user.current_tenant_id)
    # Vertrauliche Liste ohne Stufe (1.18, P5): dieselbe Antwort wie eine unbekannte (kein Orakel)
    if definition is None or not list_classification.can_see(user, definition):
        raise HTTPException(status_code=404, detail="Liste nicht gefunden")
    return definition


def _get_entry_or_404(db: Session, list_entry_id: uuid.UUID, user: CurrentUser) -> ListEntry:
    entry = public_id_service.get_by_public_id(db, ListEntry, list_entry_id)
    if entry is None:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden")
    definition = service.get_definition(db, entry.list_definition_id)
    if definition is None or definition.tenant_id != user.current_tenant_id or not list_classification.can_see(user, definition):
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden")
    return entry


@router.patch("/lists/{list_definition_id}", response_model=ListDefinitionRead)
def patch_definition(
    list_definition_id: uuid.UUID,
    payload: ListDefinitionUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    current = _get_definition_or_404(db, list_definition_id, user)
    circle_source_service.require_bound_list_proof(db, user, current)
    try:
        updated = service.update_definition(db, current.id, payload)
    except list_profile_service.ProfileSettingsError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=exc.detail()) from exc
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Liste konnte nicht aktualisiert werden") from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Liste nicht gefunden")
    return updated


@router.put("/lists/{list_definition_id}/classification", response_model=ListDefinitionRead)
def put_list_classification(
    list_definition_id: uuid.UUID,
    payload: ListClassificationChange,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Stufe einer Liste (1.18, P5): «intern» oder «vertraulich». Heben mit meetings.edit (nur bis zur
    eigenen Stufe; 409 mit den Bindungen, solange die Liste als Quelle dient), Senken zusätzlich mit
    settings.manage, Begründung, MFA-Sitzung und Step-up. Audit ``list.classification_changed``.
    Offene Protokolle mit Blöcken aus der Liste werden sofort nachgeführt."""
    require_permission(user, P.MEETINGS_EDIT)
    current = _get_definition_or_404(db, list_definition_id, user)
    current = db.scalar(
        select(ListDefinition).where(ListDefinition.id == current.id).with_for_update().execution_options(populate_existing=True)
    )
    if current is None:
        raise HTTPException(status_code=404, detail="Liste nicht gefunden")
    list_classification.change(db, user, current, payload.classification, reason=payload.reason)
    db.commit()
    db.refresh(current)
    return service.definition_read(db, current, user=user)


# ── Spalten ────────────────────────────────────────────────────────────────────────────────


def _get_column_or_404(definition: ListDefinition, column_id: str) -> ListColumn:
    column = service.repository.get_column(definition, column_id)
    if column is None:
        raise HTTPException(status_code=404, detail="Spalte nicht gefunden")
    return column


def _column_change(db: Session, user: CurrentUser, definition: ListDefinition, action):
    # An Kreise gebundene Liste (1.16, L1): Schreiben nur mit MFA-Nachweis
    circle_source_service.require_bound_list_proof(db, user, definition)
    try:
        result = action()
    except field_values.FieldValueError as exc:
        db.rollback()
        # Option noch gewählt: Konflikt mit dem Bestand, Antwort nennt die Anzahl je Option (Dialog
        # «Werte leeren» oder «umhängen», danach erneut mit option_moves)
        code = 409 if exc.code in ("list_option_in_use", "list_convert_failing") else 422
        raise HTTPException(status_code=code, detail=exc.detail()) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Spalte konnte nicht gespeichert werden") from exc
    _sync_after_entry_change(db, tenant_id=user.current_tenant_id, list_definition_id=definition.id)
    # Umgehängte Auswahl-Werte wirken sofort auf gebundene Lesekreise (1.17, L3)
    circle_source_service.after_list_change(db, user, definition, reason="column_changed")
    return result


@router.post("/lists/{list_definition_id}/columns", response_model=ListDefinitionRead, status_code=status.HTTP_201_CREATED)
def create_column(
    list_definition_id: uuid.UUID,
    payload: ListColumnCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    definition = _get_definition_or_404(db, list_definition_id, user)
    return _column_change(db, user, definition, lambda: service.add_column(db, definition, payload))


@router.patch("/lists/{list_definition_id}/columns/{column_id}", response_model=ListDefinitionRead)
def patch_column(
    list_definition_id: uuid.UUID,
    column_id: Annotated[str, Path(max_length=64)],
    payload: ListColumnUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    definition = _get_definition_or_404(db, list_definition_id, user)
    column = _get_column_or_404(definition, column_id)
    return _column_change(db, user, definition, lambda: service.update_column(
        db, definition, column, payload, actor=user, language=_language(user),
    ))


def _language(user: CurrentUser) -> str:
    from app.documents.strings import normalize_language

    return normalize_language(getattr(user, "preferred_language", None))


@router.post("/lists/{list_definition_id}/columns/{column_id}/convert/preview", response_model=ListColumnConvertPreview)
def preview_column_conversion(
    list_definition_id: uuid.UUID,
    column_id: Annotated[str, Path(max_length=64)],
    payload: ListColumnConvertRequest,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Vorschau «Spalte umwandeln» (1.17, L4): wie viele Werte in den neuen Typ passen, welche nicht,
    Beispiele und bei Auswahl die Optionen aus den Werten. POST wegen des Körpers, schreibt nichts."""
    require_permission(user, P.MEETINGS_EDIT)
    definition = _get_definition_or_404(db, list_definition_id, user)
    column = _get_column_or_404(definition, column_id)
    try:
        return service.conversion_preview(db, definition, column, payload.value_type, payload.config, language=_language(user))
    except field_values.FieldValueError as exc:
        raise HTTPException(status_code=422, detail=exc.detail()) from exc


@router.delete("/lists/{list_definition_id}/columns/{column_id}", response_model=ListDefinitionRead)
def delete_column(
    list_definition_id: uuid.UUID,
    column_id: Annotated[str, Path(max_length=64)],
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    definition = _get_definition_or_404(db, list_definition_id, user)
    column = _get_column_or_404(definition, column_id)
    return _column_change(db, user, definition, lambda: service.delete_column(db, definition, column))


@router.put("/lists/{list_definition_id}/columns/order", response_model=ListDefinitionRead)
def reorder_columns(
    list_definition_id: uuid.UUID,
    payload: ListColumnOrder,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    definition = _get_definition_or_404(db, list_definition_id, user)
    return _column_change(db, user, definition, lambda: service.reorder_columns(db, definition, payload.column_ids))


def column_usages(db: Session, *, tenant_id: int, column_key: str, limit: int = 20) -> list[ListColumnUsage]:
    """Wo ein Spalten-Key in Konfigurationen steht (Gruppieren, Sortieren, Filtern, feste Spalte,
    Matrix-Quelle, Abgabe-Verantwortliche, Dokumentvorlagen). Der Key ist eine UUID: ein
    Textvergleich auf dem JSON trifft genau ihn. Offene Protokolle zählen, abgeschlossene nicht
    (eingefroren, lesen über den v1/v2-Snapshot)."""
    # Key als Text, nicht als LIKE-Muster (%, _ und \\ aus einem importierten Key sind Zeichen)
    pattern = contains_pattern(column_key)
    usages: list[ListColumnUsage] = []
    for public_id, title in db.execute(
        select(ElementDefinition.public_id, ElementDefinition.title).where(
            ElementDefinition.tenant_id == tenant_id, cast(ElementDefinition.configuration_json, Text).like(pattern, escape="\\")
        )
    ).all():
        usages.append(ListColumnUsage(kind="element", label=title, href=f"/elements?open={public_id}"))
    template_hits = db.execute(
        select(Template.public_id, Template.name)
        .join(TemplateElement, TemplateElement.template_id == Template.id)
        .outerjoin(TemplateElementBlock, TemplateElementBlock.template_element_id == TemplateElement.id)
        .where(
            Template.tenant_id == tenant_id,
            or_(
                cast(TemplateElement.configuration_json, Text).like(pattern, escape="\\"),
                cast(TemplateElementBlock.configuration_override_json, Text).like(pattern, escape="\\"),
            ),
        )
        .distinct()
    ).all()
    for public_id, name in template_hits:
        usages.append(ListColumnUsage(kind="template", label=name, href=f"/templates/{public_id}"))
    for public_id, number, title in db.execute(
        select(Protocol.public_id, Protocol.protocol_number, Protocol.title)
        .join(ProtocolElement, ProtocolElement.protocol_id == Protocol.id)
        .join(ProtocolElementBlock, ProtocolElementBlock.protocol_element_id == ProtocolElement.id)
        .where(
            Protocol.tenant_id == tenant_id,
            Protocol.status != "abgeschlossen",
            cast(ProtocolElementBlock.configuration_snapshot_json, Text).like(pattern, escape="\\"),
        )
        .distinct()
    ).all():
        usages.append(ListColumnUsage(kind="protocol", label=title or number or "", href=f"/protocols/{public_id}"))
    for public_id, title in db.execute(
        select(SubmissionAssignment.public_id, SubmissionAssignment.title).where(
            SubmissionAssignment.tenant_id == tenant_id, SubmissionAssignment.responsible_participant_source == column_key
        )
    ).all():
        usages.append(ListColumnUsage(kind="submission", label=title, href=f"/submission-assignments?open={public_id}"))
    for public_id, name in db.execute(
        select(DocumentTemplate.public_id, DocumentTemplate.name)
        .join(DocumentTemplateRevision, DocumentTemplateRevision.template_id == DocumentTemplate.id)
        .where(DocumentTemplate.tenant_id == tenant_id, cast(DocumentTemplateRevision.content_json, Text).like(pattern, escape="\\"))
        .distinct()
    ).all():
        usages.append(ListColumnUsage(kind="document", label=name, href=f"/document-studio?template={public_id}"))
    return usages[:limit]


@router.get("/lists/{list_definition_id}/columns/{column_id}/usages", response_model=list[ListColumnUsage])
def get_column_usages(
    list_definition_id: uuid.UUID,
    column_id: Annotated[str, Path(max_length=64)],
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    definition = _get_definition_or_404(db, list_definition_id, user)
    column = _get_column_or_404(definition, column_id)
    return column_usages(db, tenant_id=user.current_tenant_id, column_key=column.key)


@router.delete("/lists/{list_definition_id}", response_model=dict[str, str])
def delete_definition(
    list_definition_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    current = _get_definition_or_404(db, list_definition_id, user)
    # Zeilensperre bis zum Löschen (C10): Einträge können während Prüfung und Löschen nicht
    # mehr geändert werden. Das Verknüpfen in einem Baustein sperrt die Liste ebenfalls
    # (list_service.lock_linked_list_definitions): wer zuerst sperrt, gewinnt.
    db.execute(select(ListDefinition.id).where(ListDefinition.id == current.id).with_for_update())
    # Steuert die Liste Lesekreise: 409, nie stilles «kein Kreis» (1.16, L1)
    circle_source_service.ensure_list_unbound(db, current)
    usages = _list_definition_usages(db, current.id, user.current_tenant_id)
    if usages:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "list_in_use",
                "message": "Liste ist noch mit einem Template-Baustein oder Protokoll verknüpft und kann nicht gelöscht werden",
                "usages": usages,
            },
        )
    try:
        deleted = service.delete_definition(db, current.id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Liste konnte nicht gelöscht werden") from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Liste nicht gefunden")
    return {"message": "Liste gelöscht"}


@router.get("/lists/{list_definition_id}/entries", response_model=list[ListEntryRead])
def list_entries(
    list_definition_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    definition = _get_definition_or_404(db, list_definition_id, user)
    return service.list_entries(db, list_definition_id=definition.id)


@router.get("/list-entries", response_model=dict[str, list[ListEntryRead]])
def list_all_entries(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Einträge aller Listen des Mandanten in einem Aufruf, nach Listen-ID (Audit 07, C6: die
    Listen-Seite rief vorher je Liste /lists/{id}/entries einzeln ab)."""
    require_permission(user, P.MEETINGS_EDIT)
    return service.entries_by_list(db, user=user)


@router.post("/lists/{list_definition_id}/entries", response_model=ListEntryRead, status_code=status.HTTP_201_CREATED)
def create_entry(
    list_definition_id: uuid.UUID,
    payload: ListEntryCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    definition = _get_definition_or_404(db, list_definition_id, user)
    circle_source_service.require_bound_list_proof(db, user, definition)
    try:
        created = service.create_entry(db, definition.id, payload, actor=user)
    except field_values.FieldValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=exc.detail()) from exc
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc) if isinstance(exc, ValueError) else "Eintrag konnte nicht erstellt werden") from exc
    _sync_after_entry_change(db, tenant_id=definition.tenant_id, list_definition_id=definition.id)
    return created


@router.patch("/list-entries/{list_entry_id}", response_model=ListEntryRead)
def patch_entry(
    list_entry_id: uuid.UUID,
    payload: ListEntryUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    current = _get_entry_or_404(db, list_entry_id, user)
    circle_source_service.require_bound_list_proof(db, user, service.get_definition(db, current.list_definition_id))
    try:
        updated = service.update_entry(db, current.id, payload, actor=user)
    except field_values.FieldValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=exc.detail()) from exc
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc) if isinstance(exc, ValueError) else "Eintrag konnte nicht gespeichert werden") from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden")
    _sync_after_entry_change(db, tenant_id=user.current_tenant_id, list_definition_id=current.list_definition_id)
    return updated


@router.delete("/list-entries/{list_entry_id}", response_model=dict[str, str])
def delete_entry(
    list_entry_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    current = _get_entry_or_404(db, list_entry_id, user)
    list_definition_id = current.list_definition_id
    if P.SUBMISSIONS_MANAGE not in user.permissions and db.scalar(
        select(SubmissionUpload.id).where(SubmissionUpload.list_entry_id == current.id).limit(1)
    ) is not None:
        # Wie Termin löschen (Nachtlauf 2026-11-25): die Einreichungen der Listen-Abgaben samt
        # Dateien fallen mit weg - das verlangt submissions.manage (bewusst ohne Feature-Prüfung,
        # damit Einträge nach einem Abgabebox-Downgrade löschbar bleiben)
        raise permission_denied()
    circle_source_service.require_bound_list_proof(db, user, service.get_definition(db, list_definition_id))
    try:
        deleted = service.delete_entry(db, current.id, actor=user)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Eintrag konnte nicht gelöscht werden") from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Eintrag nicht gefunden")
    # C2: wie create/patch auch die Abgabe-Todos nachführen (vorher erst beim nächsten Job-Lauf).
    _sync_after_entry_change(db, tenant_id=user.current_tenant_id, list_definition_id=list_definition_id)
    return {"message": "Eintrag gelöscht"}


# ── Import aus CSV/Excel (1.15) ────────────────────────────────────────────────────────────


def _import_scope(user: CurrentUser) -> ImportScope:
    """Personen ordnet der Import nur zu, wer Personen sehen darf (participants.read, wie der
    Termin-Import); E-Mail als Suchschlüssel nur mit Kontaktrecht (wie die Suche); neue Personen
    anlegen nur mit participants.manage."""
    return ImportScope(
        tenant_id=user.current_tenant_id,
        people_allowed=user.can(P.PARTICIPANTS_READ),
        by_email=user.can(P.PARTICIPANTS_CONTACTS),
        can_create_people=user.can(P.PARTICIPANTS_MANAGE),
    )


def _import_options(raw: str) -> ListImportOptions:
    if not raw:
        return ListImportOptions()
    if len(raw) > 2_000_000:
        raise TabularImportError("list_import_options_invalid", "options ist zu lang")
    try:
        return ListImportOptions.model_validate(json.loads(raw))
    except (json.JSONDecodeError, RecursionError, ValidationError) as exc:
        raise TabularImportError("list_import_options_invalid", "options ist ungültig") from exc


# ── Quelle: Upload, abgelegte Datei, geprüfte Zeilen (1.15/1.16, seit 1.20 T1/T2/I7) ────────


@dataclass
class _Source:
    reading: tabular_import.TabularReading
    stored: list_import_source.StoredSource | None
    kind: str  # file | stored_file | rows

    @property
    def table(self) -> tabular_import.TabularData:
        return self.reading.table


ORIGINS = ("dialog", "assistant")


async def _read_source(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    db: Session, user: CurrentUser, file: UploadFile | None, *, stored_file_id: uuid.UUID | None = None, rows: str = "",
    sheet: int | None = None, header_row: int | None = None,
) -> _Source:
    """Genau eine Quelle: Upload (CSV oder XLSX, Magic-Bytes entscheiden, höchstens 5 MB, CSV auch Windows-1252),
    abgelegte Datei aus «Dateien» (Rechte der Person, ``list_import_source.read_stored``) oder geprüfte Zeilen aus dem
    Assistenten (Foto/Text, lokal erkannt). Dazu Blattwahl und Kopfzeile (1.20, T2)."""
    tabular_import.prepare_import(db, user)
    given = sum((file is not None, stored_file_id is not None, bool(rows)))
    if given != 1:
        raise TabularImportError("list_import_source_invalid", "Genau eine Quelle angeben (Datei, abgelegte Datei oder Zeilen).")
    if stored_file_id is not None:
        data, name, stored = list_import_source.read_stored(db, user, stored_file_id)
        reading = tabular_import.read_tabular(data, name, sheet=sheet, header_row=header_row, fallback_encoding="cp1252")
        return _Source(reading=reading, stored=stored, kind="stored_file")
    if rows:
        reading = tabular_import.read_grid(list_import_source.parse_rows_field(rows), header_row=header_row)
        return _Source(reading=reading, stored=None, kind="rows")
    raw_bytes = await tabular_import.read_upload_limited(file, tabular_import.MAX_TABULAR_IMPORT_BYTES)
    if raw_bytes is None:
        max_mb = tabular_import.MAX_TABULAR_IMPORT_BYTES // 1024 // 1024
        raise HTTPException(
            status_code=413,
            detail={"code": "tabular_too_large", "message": f"Datei zu gross. Maximum {max_mb} MB", "params": {"max_mb": max_mb}},
        )
    reading = tabular_import.read_tabular(raw_bytes, file.filename, sheet=sheet, header_row=header_row, fallback_encoding="cp1252")
    return _Source(reading=reading, stored=None, kind="file")


async def _read_list_import(db: Session, user: CurrentUser, file: UploadFile) -> tabular_import.TabularData:  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    """Nur Upload (für Aufrufer ohne Blatt/Kopfzeile)."""
    return (await _read_source(db, user, file)).table


def _batch_source(source: _Source, origin: str) -> str:
    if source.kind == "stored_file":
        return "stored_file"
    if source.kind == "rows" or origin == "assistant":
        return "assistant"
    return "file"


def _reading_read(source: _Source) -> TabularReadingRead:
    reading = source.reading
    return TabularReadingRead(
        sheets=[TabularSheet(**sheet) for sheet in reading.sheets], sheet_index=reading.sheet_index, header_row=reading.header_row,
        suggested_header_row=reading.suggested_header_row, notes=[TabularNote(**note) for note in reading.notes],
    )


def _source_file_read(db: Session, user: CurrentUser, source: _Source) -> ListImportSourceFile | None:
    if source.stored is None:
        return None
    stored_file = source.stored.stored_file
    imported = list_import_batch_service.lists_from_files(db, user, list_import_batch_service.document_file_ids(db, stored_file))
    return ListImportSourceFile(
        id=stored_file.public_id, name=stored_file.original_name, version=source.stored.version, level=source.stored.level,
        imported_lists=[ImportedListRef(**item) for item in imported],
    )


def _with_source(db: Session, user: CurrentUser, preview: ListImportPreview, source: _Source) -> ListImportPreview:
    return preview.model_copy(update={"reading": _reading_read(source), "source_file": _source_file_read(db, user, source)})


IMPORTED_TAG = "In hocX übernommen"


def _mark_imported(source: _Source, user: CurrentUser) -> None:
    """O2: das Original bleibt unverändert und bekommt nur den Tag «In hocX übernommen» (sichtbar, filterbar) - nur mit
    dem Recht, Tags dieser Datei zu setzen (wie PATCH /stored-files/{id}/tags); der Verweis steht ohnehin im Stapel."""
    from app.services.media_kind import is_gallery_media_mime

    if source.stored is None:
        return
    stored_file = source.stored.stored_file
    if not user.can(P.PHOTOS_MANAGE if is_gallery_media_mime(stored_file.mime_type) else P.FILES_MANAGE):
        return
    tags = list(stored_file.tags or [])
    if IMPORTED_TAG not in tags:
        stored_file.tags = [*tags, IMPORTED_TAG]


def _source_audit(source: _Source, batch) -> dict:
    """Herkunft im Audit ohne Inhalte und ohne Dateinamen: Art, Stapel und - aus «Dateien» - Datei-ID und Version."""
    details: dict = {"source": source.kind}
    if batch is not None:
        details["batch_id"] = str(batch.public_id)
    if source.stored is not None:
        details["stored_file_id"] = str(source.stored.stored_file.public_id)
        if source.stored.version is not None:
            details["file_version"] = source.stored.version
        details["file_level"] = source.stored.level
    if source.reading.sheet_index is not None:
        details["sheet"] = source.reading.sheet_index
    return details


def _require_people_creation(db: Session, user: CurrentUser) -> None:
    """Neue Personen anlegen = Personen verwalten; wie der Mitglieder-Import erst nach AVV."""
    require_permission(user, P.PARTICIPANTS_MANAGE)
    from app.services.setup import service as setup_service

    setup_service.ensure_dpa_accepted(db, user.current_tenant_id)


def _import_http_error(db: Session, exc: Exception) -> HTTPException:
    db.rollback()
    if isinstance(exc, CsvTooManyRows):
        return HTTPException(status_code=400, detail=exc.detail())
    if isinstance(exc, TabularImportError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail())
    return HTTPException(status_code=400, detail="List import failed")


# Gemeinsame Formularfelder der Import-Routen (1.20): genau eine Quelle, dazu Blatt und Kopfzeile
_SourceFile = Annotated[UploadFile | None, File()]
_StoredFileId = Annotated[uuid.UUID | None, Form()]
_Rows = Annotated[str, Form()]
_Sheet = Annotated[int | None, Form(ge=0, le=tabular_import.MAX_SHEETS)]
_HeaderRow = Annotated[int | None, Form(ge=1, le=tabular_import.MAX_HEADER_ROW_INDEX + 1)]
_Origin = Annotated[Literal["dialog", "assistant"], Form()]


@router.post("/lists/{list_definition_id}/import/preview", response_model=ListImportPreview)
async def preview_list_import(
    list_definition_id: uuid.UUID,
    file: _SourceFile = None,
    column_map: str = Form(default=""),
    options: str = Form(default=""),
    stored_file_id: _StoredFileId = None,
    rows: _Rows = "",
    sheet: _Sheet = None,
    header_row: _HeaderRow = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Vorschau eines Listen-Imports (Zuordnung, Auflösung je Zelle). Schreibt nichts; die Datei
    wird nicht gespeichert. Quelle: Upload, abgelegte Datei aus «Dateien» (``stored_file_id``) oder Zeilen."""
    return await run_coroutine_in_thread(
        _preview_list_import_impl, list_definition_id=list_definition_id, file=file, column_map=column_map, options=options, db=db, user=user,
        stored_file_id=stored_file_id, rows=rows, sheet=sheet, header_row=header_row,
    )


async def _preview_list_import_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    list_definition_id: uuid.UUID, file: UploadFile | None, column_map: str, options: str, db: Session, user: CurrentUser,
    stored_file_id: uuid.UUID | None = None, rows: str = "", sheet: int | None = None, header_row: int | None = None,
) -> ListImportPreview:
    require_permission(user, P.MEETINGS_EDIT)
    _get_definition_or_404(db, list_definition_id, user)
    try:
        # zuerst: Rate-Limit vor dem Parsen der Optionen
        source = await _read_source(db, user, file, stored_file_id=stored_file_id, rows=rows, sheet=sheet, header_row=header_row)
        mapping = tabular_import.parse_column_map(column_map)
        parsed_options = _import_options(options)
        definition = _get_definition_or_404(db, list_definition_id, user)
        list_import_source.ensure_target_level(source.stored, definition)
        result = import_service.preview(db, definition, source.table, scope=_import_scope(user), column_map=mapping, options=parsed_options)
        return _with_source(db, user, result, source)
    except (SQLAlchemyError, ValueError) as exc:
        raise _import_http_error(db, exc) from exc


@router.post("/lists/{list_definition_id}/import", response_model=ListImportResult)
async def import_list(
    list_definition_id: uuid.UUID,
    file: _SourceFile = None,
    column_map: str = Form(default=""),
    options: str = Form(default=""),
    stored_file_id: _StoredFileId = None,
    rows: _Rows = "",
    sheet: _Sheet = None,
    header_row: _HeaderRow = None,
    origin: _Origin = "dialog",
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Einträge aus CSV oder XLSX anhängen bzw. über eine Schlüsselspalte aktualisieren.
    ``column_map`` (JSON Spalten-Key → Spaltenkopf) und ``options`` (Auswahl je Zelle, Personen
    anlegen, Schlüsselspalte) aus der Vorschau. Seit 1.20 mit Import-Stapel (Rückgängig 30 Tage)."""
    return await run_coroutine_in_thread(
        _import_list_impl, list_definition_id=list_definition_id, file=file, column_map=column_map, options=options, db=db, user=user,
        stored_file_id=stored_file_id, rows=rows, sheet=sheet, header_row=header_row, origin=origin,
    )


async def _import_list_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    list_definition_id: uuid.UUID, file: UploadFile | None, column_map: str, options: str, db: Session, user: CurrentUser,
    stored_file_id: uuid.UUID | None = None, rows: str = "", sheet: int | None = None, header_row: int | None = None,
    origin: str = "dialog",
) -> ListImportResult:
    require_permission(user, P.MEETINGS_EDIT)
    _get_definition_or_404(db, list_definition_id, user)
    try:
        # zuerst: Rate-Limit vor dem Parsen der Optionen
        source = await _read_source(db, user, file, stored_file_id=stored_file_id, rows=rows, sheet=sheet, header_row=header_row)
        mapping = tabular_import.parse_column_map(column_map)
        parsed_options = _import_options(options)
        if parsed_options.create_missing_people:
            _require_people_creation(db, user)
        definition = _get_definition_or_404(db, list_definition_id, user)
        list_import_source.ensure_target_level(source.stored, definition)
        if circle_source_service.is_list_bound(db, definition.tenant_id, definition.id):
            # Massenimport auf eine Liste, die Lesekreise steuert: nur wer Kreise verwaltet (Entscheid 5)
            require_permission(user, P.READING_CIRCLES_MANAGE)
            circle_source_service.require_bound_list_proof(db, user, definition)
        batch = list_import_batch_service.create_batch(
            db, user, definition, source=_batch_source(source, origin),
            source_file_id=source.stored.stored_file.id if source.stored is not None else None,
        )
        _mark_imported(source, user)
        result = import_service.run_import(
            db, definition, source.table, scope=_import_scope(user), column_map=mapping, options=parsed_options, batch=batch,
        )
    except (SQLAlchemyError, ValueError) as exc:
        raise _import_http_error(db, exc) from exc
    # Ohne Inhalte: nur Format und Zahlen; vor dem Nachführen, damit ein Fehler dort den Eintrag nicht verhindert
    audit.log(
        db, action="list.imported", actor=user, entity_type="list_definition", entity_id=definition.id,
        details={
            "format": source.table.format, "rows": len(source.table.rows), "created": result.created, "updated": result.updated,
            "people_created": result.people_created, "open": result.open_count, "mode": "update" if parsed_options.key_column else "append",
            "skipped": result.skipped, "invalid": result.invalid, "options_created": result.options_created, **_source_audit(source, batch),
        },
    )
    circle_source_service.after_list_change(db, user, definition, reason="list_imported")
    _sync_after_entry_change(db, tenant_id=user.current_tenant_id, list_definition_id=definition.id)
    return result


# ── Neue Liste aus Datei (1.16) ────────────────────────────────────────────────────────────


def _from_file_spec(raw: str) -> ListFromFileSpec:
    if not raw:
        return ListFromFileSpec()
    if len(raw) > 2_000_000:
        raise TabularImportError("list_import_spec_invalid", "spec ist zu lang")
    try:
        return ListFromFileSpec.model_validate(json.loads(raw))
    except (json.JSONDecodeError, RecursionError, ValidationError) as exc:
        raise TabularImportError("list_import_spec_invalid", "spec ist ungültig") from exc


@router.post("/lists/from-file/preview", response_model=ListFromFilePreview)
async def preview_list_from_file(
    file: _SourceFile = None,
    spec: str = Form(default=""),
    stored_file_id: _StoredFileId = None,
    rows: _Rows = "",
    sheet: _Sheet = None,
    header_row: _HeaderRow = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Vorschau «Neue Liste aus Datei»: Spalten aus der Kopfzeile, Typ-Vorschlag je Spalte (ohne
    ``spec.columns``) und Auflösung je Zelle wie beim Import. Schreibt nichts; die Datei wird nicht
    gespeichert. Seit 1.20 auch aus «Dateien» (``stored_file_id``) bzw. aus Zeilen, mit Blatt, Kopfzeile, Hinweisen,
    Zielvorschlag und der Stufe, die die neue Liste bekäme."""
    return await run_coroutine_in_thread(
        _preview_list_from_file_impl, file=file, spec=spec, db=db, user=user, stored_file_id=stored_file_id, rows=rows, sheet=sheet,
        header_row=header_row,
    )


async def _preview_list_from_file_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile | None, spec: str, db: Session, user: CurrentUser, stored_file_id: uuid.UUID | None = None, rows: str = "",
    sheet: int | None = None, header_row: int | None = None,
) -> ListFromFilePreview:
    require_permission(user, P.MEETINGS_EDIT)
    try:
        # zuerst: Rate-Limit vor dem Parsen der Angaben
        source = await _read_source(db, user, file, stored_file_id=stored_file_id, rows=rows, sheet=sheet, header_row=header_row)
        level = list_import_source.new_list_level(source.stored)
        result = list_from_file_service.preview(db, source.table, _from_file_spec(spec), scope=_import_scope(user), classification=level)
        return result.model_copy(update={"preview": _with_source(db, user, result.preview, source)})
    except (SQLAlchemyError, ValueError) as exc:
        raise _import_http_error(db, exc) from exc


@router.post("/lists/from-file", response_model=ListFromFileResult, status_code=status.HTTP_201_CREATED)
async def create_list_from_file(
    file: _SourceFile = None,
    spec: str = Form(default=""),
    stored_file_id: _StoredFileId = None,
    rows: _Rows = "",
    sheet: _Sheet = None,
    header_row: _HeaderRow = None,
    origin: _Origin = "dialog",
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Neue Liste aus CSV oder XLSX anlegen und füllen, in einer Transaktion: scheitert der Import,
    entsteht keine Liste. ``spec``: Name, Spalten (Dateispalte, Name, Typ, übernehmen), Auswahl je
    Zelle und «Personen anlegen» aus der Vorschau. Seit 1.20 mit Stapel, Verweis auf die Quelldatei und deren Stufe."""
    return await run_coroutine_in_thread(
        _create_list_from_file_impl, file=file, spec=spec, db=db, user=user, stored_file_id=stored_file_id, rows=rows, sheet=sheet,
        header_row=header_row, origin=origin,
    )


async def _create_list_from_file_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile | None, spec: str, db: Session, user: CurrentUser, stored_file_id: uuid.UUID | None = None, rows: str = "",
    sheet: int | None = None, header_row: int | None = None, origin: str = "dialog",
) -> ListFromFileResult:
    # Wie «Liste anlegen» und «Importieren»: meetings.edit
    require_permission(user, P.MEETINGS_EDIT)
    batches: list = []
    try:
        source = await _read_source(db, user, file, stored_file_id=stored_file_id, rows=rows, sheet=sheet, header_row=header_row)
        parsed = _from_file_spec(spec)
        if parsed.create_missing_people:
            _require_people_creation(db, user)
        level = list_import_source.new_list_level(source.stored)

        def batch_for(definition):
            batch = list_import_batch_service.create_batch(
                db, user, definition, source=_batch_source(source, origin),
                source_file_id=source.stored.stored_file.id if source.stored is not None else None,
            )
            batches.append(batch)
            return batch

        _mark_imported(source, user)
        definition, result = list_from_file_service.create(
            db, source.table, parsed, scope=_import_scope(user), classification=level, batch_factory=batch_for,
        )
    except (SQLAlchemyError, ValueError) as exc:
        raise _import_http_error(db, exc) from exc
    batch = batches[0] if batches else None
    # Ohne Inhalte und ohne Spaltennamen: nur Format und Zahlen (wie list.imported)
    audit.log(
        db, action="list.created_from_file", actor=user, entity_type="list_definition", entity_id=definition.id,
        details={
            "format": source.table.format, "rows": len(source.table.rows), "columns": len(definition.columns), "created": result.created,
            "people_created": result.people_created, "open": result.open_count, "invalid": result.invalid, "classification": level,
            **_source_audit(source, batch),
        },
    )
    return ListFromFileResult(
        list_id=definition.public_id, created=result.created, people_created=result.people_created, open_count=result.open_count,
        invalid=result.invalid, batch_id=batch.public_id if batch is not None else None, classification=level,
    )


# ── Fehlerzeilen herunterladen (1.17, L5; Entscheid F8) ──────────────────────────────────────


def _audit_error_file(db: Session, user: CurrentUser, rows: list[list[str]], format: str, *, entity_id: int | None) -> None:
    """Download der Fehlerzeilen ohne Inhalt auditieren (nur Format und Anzahl, wie list.imported):
    die Datei ist unverschlüsselt, enthält aber nur den eigenen Upload (SECURITY-RULES 4.4)."""
    audit.log(
        db, action="list.import_errors_downloaded", actor=user, entity_type="list_definition" if entity_id else None,
        entity_id=entity_id, details={"format": format, "rows": max(len(rows) - 1, 0)},
    )


def _error_file(rows: list[list[str]], name: str, format: str) -> Response:
    """CSV/XLSX der Fehlerzeilen. Formelschutz wie der Tabellen-Export (documents/exports.py:
    CSV mit «'» vor =, +, -, @; XLSX-Zellen immer Text). Enthält nur, was die Person gerade
    hochgeladen hat (keine Daten aus hocX ausser Spaltennamen), daher unverschlüsselt."""
    from app.documents import exports as extra_formats

    tables = [(name or "list", rows)]
    if format == "xlsx":
        content = extra_formats.to_xlsx(tables)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        content = extra_formats.to_csv(tables)
        media_type = "text/csv; charset=utf-8"
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "-", name or "").strip("-")[:60] or "list"
    return Response(
        content=content, media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{safe_name}-errors.{format}"', "Cache-Control": "no-store"},
    )


def _ensure_error_download_allowed(source: _Source) -> None:
    """Fehlerzeilen gehen unverschlüsselt hinaus (SECURITY-RULES 4.4: nur der eigene Upload). Aus «Dateien» nur bis
    «intern» - eine vertrauliche Datei verlässt hocX nie unverschlüsselt (wie ihr Download)."""
    from app.services import protected_download

    if source.stored is not None and protected_download.requires_encryption(source.stored.level):
        raise list_import_source.SourceRefused("list_import_errors_confidential", "Fehlerzeilen einer vertraulichen Datei gibt es nicht als Download.")


@router.post("/lists/{list_definition_id}/import/errors")
async def download_list_import_errors(
    list_definition_id: uuid.UUID,
    file: _SourceFile = None,
    column_map: str = Form(default=""),
    options: str = Form(default=""),
    format: Literal["csv", "xlsx"] = Form(default="csv"),
    stored_file_id: _StoredFileId = None,
    rows: _Rows = "",
    sheet: _Sheet = None,
    header_row: _HeaderRow = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Zeilen der Datei, die nicht vollständig importiert würden (ungültige Zelle, Pflichtwert
    fehlt, Person/Termin offen), mit Grund - wie die Vorschau, schreibt nichts."""
    return await run_coroutine_in_thread(
        _list_import_errors_impl, list_definition_id=list_definition_id, file=file, column_map=column_map, options=options,
        format=format, db=db, user=user, stored_file_id=stored_file_id, rows=rows, sheet=sheet, header_row=header_row,
    )


async def _list_import_errors_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    list_definition_id: uuid.UUID, file: UploadFile | None, column_map: str, options: str, format: str, db: Session, user: CurrentUser,
    stored_file_id: uuid.UUID | None = None, rows: str = "", sheet: int | None = None, header_row: int | None = None,
) -> Response:
    require_permission(user, P.MEETINGS_EDIT)
    from app.documents.strings import strings_for

    _get_definition_or_404(db, list_definition_id, user)
    try:
        source = await _read_source(db, user, file, stored_file_id=stored_file_id, rows=rows, sheet=sheet, header_row=header_row)
        _ensure_error_download_allowed(source)
        mapping = tabular_import.parse_column_map(column_map)
        parsed_options = _import_options(options)
        definition = _get_definition_or_404(db, list_definition_id, user)
        error_rows = import_service.error_rows(
            db, definition, source.table, scope=_import_scope(user), column_map=mapping, options=parsed_options,
            strings=strings_for(user.preferred_language),
        )
    except (SQLAlchemyError, ValueError) as exc:
        raise _import_http_error(db, exc) from exc
    _audit_error_file(db, user, error_rows, format, entity_id=definition.id)
    return _error_file(error_rows, definition.name, format)


@router.post("/lists/from-file/errors")
async def download_list_from_file_errors(
    file: _SourceFile = None,
    spec: str = Form(default=""),
    format: Literal["csv", "xlsx"] = Form(default="csv"),
    stored_file_id: _StoredFileId = None,
    rows: _Rows = "",
    sheet: _Sheet = None,
    header_row: _HeaderRow = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Fehlerzeilen für «Neue Liste aus Datei» (Spalten und Typen aus ``spec``). Schreibt nichts."""
    return await run_coroutine_in_thread(
        _list_from_file_errors_impl, file=file, spec=spec, format=format, db=db, user=user, stored_file_id=stored_file_id, rows=rows,
        sheet=sheet, header_row=header_row,
    )


async def _list_from_file_errors_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile | None, spec: str, format: str, db: Session, user: CurrentUser, stored_file_id: uuid.UUID | None = None,
    rows: str = "", sheet: int | None = None, header_row: int | None = None,
) -> Response:
    require_permission(user, P.MEETINGS_EDIT)
    from app.documents.strings import strings_for

    try:
        source = await _read_source(db, user, file, stored_file_id=stored_file_id, rows=rows, sheet=sheet, header_row=header_row)
        _ensure_error_download_allowed(source)
        parsed = _from_file_spec(spec)
        error_rows = list_from_file_service.error_rows(
            db, source.table, parsed, scope=_import_scope(user), strings=strings_for(user.preferred_language),
        )
    except (SQLAlchemyError, ValueError) as exc:
        raise _import_http_error(db, exc) from exc
    _audit_error_file(db, user, error_rows, format, entity_id=None)
    return _error_file(error_rows, parsed.name or "list", format)


# ── Import-Stapel der Listen: anzeigen, rückgängig (1.20, T6) ─────────────────────────────────


@router.get("/lists/{list_definition_id}/import-batches", response_model=list[ListImportBatchRead])
def list_list_import_batches(list_definition_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Importe einer Liste (Stapel, neueste zuerst) mit Stand «Rückgängig»; Quelldatei nur, wenn lesbar."""
    require_permission(user, P.MEETINGS_EDIT)
    definition = _get_definition_or_404(db, list_definition_id, user)
    return list_import_batch_service.list_batches(db, user, definition)


@router.get("/lists/{list_definition_id}/source-files", response_model=list[ListSourceFileRead])
def list_source_files(list_definition_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Übernommen aus …» (O2): Dateien, aus denen Einträge dieser Liste stammen - nur Dateien, die die Person lesen darf."""
    require_permission(user, P.MEETINGS_READ)
    definition = _get_definition_or_404(db, list_definition_id, user)
    return list_import_batch_service.source_files_of_list(db, user, definition)


def _list_batch_or_404(db: Session, user: CurrentUser, batch_id: uuid.UUID, *, for_update: bool = False):
    batch = list_import_batch_service.get_batch(db, user, batch_id, for_update=for_update)
    if batch is None:
        raise HTTPException(status_code=404, detail="Import not found")
    return batch


@router.get("/list-import-batches/{batch_id}/undo-preview", response_model=ListImportUndoPreview)
def preview_list_import_undo(batch_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Was «Rückgängig» löschen würde und was bleibt (geändert, verknüpft). Schreibt nichts."""
    require_permission(user, P.MEETINGS_EDIT)
    return list_import_batch_service.undo_preview(db, user, _list_batch_or_404(db, user, batch_id))


@router.post("/list-import-batches/{batch_id}/undo", response_model=ListImportUndoResult)
def undo_list_import(batch_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Import zurücknehmen (30 Tage, einmal): löscht die seither unveränderten, unverknüpften Einträge des Stapels."""
    require_permission(user, P.MEETINGS_EDIT)
    batch = _list_batch_or_404(db, user, batch_id)
    definition = _get_definition_or_404(db, _definition_public_id(db, batch.list_definition_id), user)
    if circle_source_service.is_list_bound(db, definition.tenant_id, definition.id):
        # Wie der Import selbst: eine Liste, die Lesekreise steuert, ändert nur, wer Kreise verwaltet
        require_permission(user, P.READING_CIRCLES_MANAGE)
        circle_source_service.require_bound_list_proof(db, user, definition)
    try:
        definition, result = list_import_batch_service.undo(db, user, batch_id)
    except LookupError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail="Import not found") from exc
    except list_import_batch_service.BatchUndoRefused as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.code, "params": {}}) from exc
    circle_source_service.after_list_change(db, user, definition, reason="list_imported")
    _sync_after_entry_change(db, tenant_id=user.current_tenant_id, list_definition_id=definition.id)
    db.commit()
    return result


def _definition_public_id(db: Session, definition_id: int) -> uuid.UUID:
    public_id = db.scalar(select(ListDefinition.public_id).where(ListDefinition.id == definition_id))
    if public_id is None:
        raise HTTPException(status_code=404, detail="Import not found")
    return public_id


@router.get("/lists/{list_definition_id}/import-format", response_model=ListImportFormat)
def get_list_import_format(
    list_definition_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Format des Imports dieser Liste (Spalten, Typ, zwei Beispielzeilen aus bestehenden Einträgen
    oder Platzhaltern) für «Beispiel anzeigen» - immer aus der aktuellen Spaltendefinition."""
    require_permission(user, P.MEETINGS_EDIT)
    from app.documents.strings import strings_for

    definition = _get_definition_or_404(db, list_definition_id, user)
    return import_service.format_info(db, definition, scope=_import_scope(user), strings=strings_for(user.preferred_language))


@router.get("/lists/{list_definition_id}/import-template")
def download_list_import_template(
    list_definition_id: uuid.UUID,
    format: Literal["csv", "xlsx"] = Query(default="csv"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Beispieldatei für den Import: Spaltentitel der Liste und zwei Zeilen mit neutralen
    Platzhaltern - dasselbe Format wie der CSV/Excel-Export der Liste. Keine Listeneinträge und keine
    Personendaten, daher unverschlüsselt (SECURITY-RULES 4.4)."""
    require_permission(user, P.MEETINGS_EDIT)
    from app.documents import exports as extra_formats
    from app.documents.strings import strings_for
    from app.services import list_columns

    definition = _get_definition_or_404(db, list_definition_id, user)
    placeholders = import_service.placeholders(strings_for(user.preferred_language), definition)
    tables = [(definition.name, [[column.title for column in list_columns.columns_of(definition)], placeholders, placeholders])]
    if format == "xlsx":
        content = extra_formats.to_xlsx(tables)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        content = extra_formats.to_csv(tables)
        media_type = "text/csv; charset=utf-8"
    safe_name = re.sub(r"[^A-Za-z0-9_-]+", "-", definition.name).strip("-")[:60] or "list"
    return Response(
        content=content, media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{safe_name}-import.{format}"', "Cache-Control": "no-store"},
    )
