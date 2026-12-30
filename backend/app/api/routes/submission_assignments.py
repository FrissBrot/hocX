from __future__ import annotations

import re
import uuid
import zipfile
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from sqlalchemy.orm import Session

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import FileResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.background import BackgroundTask

from app.core.config import settings
from app.core.db import get_db, release_for_stream
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models.entities import CycleConfig, ListDefinition, SubmissionAssignment, SubmissionUpload, StoredFile
from app.schemas.files import ClassificationChange, StoredFileMetadata, StoredFileTagsUpdate
from app.schemas.submission import (
    SubmissionAssignmentCreate,
    SubmissionAssignmentRead,
    SubmissionAssignmentUpdate,
    SubmissionDisplayDateNoticeAction,
    SubmissionDisplayDateNoticeList,
    SubmissionDisplayDateNoticeRead,
    SubmissionDisplayDateNoticeResult,
    SubmissionElementRead,
    SubmissionFileVisibility,
    SubmissionLinkCreate,
    SubmissionLinkRead,
    SubmissionLinkUpdate,
    SubmissionReviewerCandidate,
    SubmissionPreviewRead,
    SubmissionPreviewRequest,
    SubmissionSummaryRead,
    SubmissionUploadLogEntry,
)
from app.schemas.deletion import DeletionPreview, DeletionRequest, DeletionResultRead
from app.services import classification_change, content_access, deletion_service, file_classification, protected_download, public_id_service, publication
from app.schemas.classification import PublicationRead, PublicationRequest
from app.services import context_visibility_service as visibility
from app.services import submission_reviewer_service as reviewers
from app.services import submission_display_date_service as display_dates
from app.notifications import submissions as submission_notifications
from app.services.audit_service import AuditService
from app.core.http_cache import revalidated_file_response
from app.core.storage import ABGABEBOX, MAIN, get_object_store, object_response, read_bytes_or_404, write_object_to_zip
from app.services.file_service import FileService
from app.services.submission_link_service import SubmissionLinkService
from app.services.stored_file_location import abgabebox_stored_file_ids
from app.services.submission_service import SubmissionService
from app.services.media_kind import is_photo_mime, is_video_mime
from app.core.rate_limit import enforce_rate_limit

router = APIRouter()
service = SubmissionService()
link_service = SubmissionLinkService()
file_service = FileService()
audit = AuditService()


def _get_assignment_or_404(db: Session, assignment_id: uuid.UUID, user: CurrentUser) -> SubmissionAssignment:
    assignment = public_id_service.get_by_public_id(db, SubmissionAssignment, assignment_id, tenant_id=user.current_tenant_id)
    # Klassifizierung (K5): Auftrag über der Clearance wie unbekannt - auch für Verwaltende
    if assignment is None or not file_classification.assignment_allows(user, assignment):
        raise HTTPException(status_code=404, detail="Abgabe nicht gefunden")
    return assignment


def _ensure_file_level(db: Session, user: CurrentUser, stored_file: StoredFile) -> None:
    """Klassifizierung (K5): eigene Stufe der Datei bis zur Clearance (die Stufe des Auftrags prüft
    reviewers.can_read) - sonst 404 wie unbekannt."""
    if not file_classification.file_allows(db, user, stored_file.id):
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")


def _ensure_files_level(db: Session, user: CurrentUser, stored_files) -> None:
    """Wie _ensure_file_level für mehrere Dateien: Löschen verlangt dieselbe Sicht wie Lesen, sonst
    löschte (und nennte) eine Person mit submissions.manage Dateien über ihrer Clearance blind."""
    for stored_file in stored_files:
        _ensure_file_level(db, user, stored_file)


def _visible_elements(db: Session, user: CurrentUser, elements: list) -> list:
    """Dateien über der Clearance aus den Abgabefeldern entfernen (Namen, Zählung, ZIP)."""
    from app.services import content_access

    ids = [file.id for element in elements if element is not None for file in element.files]
    if not ids:
        return elements
    visible = set(db.scalars(select(StoredFile.public_id).where(
        StoredFile.public_id.in_(ids), StoredFile.tenant_id == user.current_tenant_id,
        content_access.stored_file_app_clause(StoredFile.id, file_classification.app_cap(user)),
    )))
    for element in elements:
        if element is not None:
            element.files = [file for file in element.files if file.id in visible]
    return elements


def _get_readable_assignment_or_404(db: Session, assignment_id: uuid.UUID, user: CurrentUser) -> SubmissionAssignment:
    """Wie _get_assignment_or_404, zusätzlich mit der Reichweite von submissions.read: wer nur
    zugewiesene Aufträge sieht, bekommt für alle anderen 404 (Plan «Berechtigungen», Phase 4)."""
    assignment = _get_assignment_or_404(db, assignment_id, user)
    reviewers.ensure_can_read(db, user, assignment)
    return assignment


def _file_visibility(rule: visibility.Rule | None) -> SubmissionFileVisibility:
    if rule is None:
        return SubmissionFileVisibility()
    return SubmissionFileVisibility(mode="custom", audience=rule.audience, file_filter=rule.file_filter)


def _reads_with_reviewers(db: Session, user: CurrentUser, assignments: list[SubmissionAssignment]) -> list[SubmissionAssignmentRead]:
    ids = [assignment.id for assignment in assignments]
    reviewer_ids = reviewers.reviewer_ids(db, user.current_tenant_id, ids)
    overrides = visibility.assignment_overrides(db, user.current_tenant_id, ids)
    # Namen der Quelle (A-10): wer Abgaben lesen darf, sieht, aus welcher Liste bzw. welchem Zyklus
    # sie stammen - auch ohne Leserecht auf Listen (meetings.edit) oder Zyklen (meetings.read)
    list_ids = {assignment.list_definition_id for assignment in assignments if assignment.list_definition_id}
    cycle_ids = {assignment.cycle_config_id for assignment in assignments if assignment.cycle_config_id}
    list_names = dict(db.execute(
        select(ListDefinition.id, ListDefinition.name).where(ListDefinition.tenant_id == user.current_tenant_id, ListDefinition.id.in_(list_ids))
    ).all()) if list_ids else {}
    cycle_names = dict(db.execute(
        select(CycleConfig.id, CycleConfig.name).where(CycleConfig.tenant_id == user.current_tenant_id, CycleConfig.id.in_(cycle_ids))
    ).all()) if cycle_ids else {}
    notify_recipients = submission_notifications.notify_recipient_public_ids(db, assignments)
    reads = []
    for assignment in assignments:
        read = service._assignment_read(assignment)
        read.reviewer_ids = reviewer_ids.get(assignment.id, [])
        read.notify_recipients = notify_recipients.get(assignment.id, [])
        read.file_visibility = _file_visibility(overrides.get(assignment.id))
        read.list_name = list_names.get(assignment.list_definition_id)
        read.cycle_config_name = cycle_names.get(assignment.cycle_config_id)
        reads.append(read)
    return reads


def _apply_file_visibility(db: Session, user: CurrentUser, assignment: SubmissionAssignment, value: SubmissionFileVisibility) -> None:
    """Kontext-Freigabe des Auftrags setzen, committen und mit vorher/nachher auditieren (nur mit
    submissions.manage, prüft der Aufrufer). Ungültige Kombinationen: ValueError (→ 400)."""
    rule = None if value.mode == "default" else visibility.Rule(value.audience, value.file_filter)
    before, after = visibility.set_assignment_override(db, user, assignment, rule)
    if before == after:
        return
    audit.log(
        db, action="context_visibility.changed", actor=user, entity_type="submission_assignment", entity_id=assignment.id,
        details={
            "module": "abgabe", "title": assignment.title,
            "before": before.as_dict() if before else "default", "after": after.as_dict() if after else "default",
        },
        commit=False,
    )
    db.commit()


def _apply_reviewers(db: Session, user: CurrentUser, assignment: SubmissionAssignment, user_ids: set[int]) -> None:
    """Prüfer setzen, committen und auditieren (nur mit submissions.manage, prüft der Aufrufer)."""
    added, removed = reviewers.set_reviewers(db, user, assignment, user_ids)
    if not added and not removed:
        return
    db.commit()
    audit.log(
        db, action="submission_assignment.reviewers_changed", actor=user, entity_type="submission_assignment", entity_id=assignment.id,
        details={
            "title": assignment.title,
            "reviewer_ids": [str(value) for value in reviewers.reviewer_ids(db, user.current_tenant_id, [assignment.id])[assignment.id]],
            "added": len(added),
            "removed": len(removed),
        },
    )


def _get_link_or_404(db: Session, link_id: uuid.UUID, user: CurrentUser):
    link = link_service.get_link(db, link_id, tenant_id=user.current_tenant_id)
    if link is None:
        raise HTTPException(status_code=404, detail="Link nicht gefunden")
    return link


@router.get("/submission-links", response_model=list[SubmissionLinkRead])
def list_links(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.SUBMISSIONS_MANAGE)
    return link_service.list_links(db, tenant_id=user.current_tenant_id)


@router.post("/submission-links", response_model=SubmissionLinkRead, status_code=status.HTTP_201_CREATED)
def create_link(
    payload: SubmissionLinkCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.SUBMISSIONS_MANAGE)
    require_permission(user, P.SHARING_PUBLIC)  # öffentlicher Upload-Link (Plan «Berechtigungen», Phase 3)
    try:
        created = link_service.create_link(db, payload, tenant_id=user.current_tenant_id)
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        detail = str(exc) if isinstance(exc, ValueError) else "Link konnte nicht erstellt werden"
        raise HTTPException(status_code=400, detail=detail) from exc
    # Öffentliche Links nachvollziehbar (Plan «Berechtigungen», Phase 8)
    audit.log(db, action="public_link.created", actor=user, entity_type="submission_link",
              details={"kind": "submission_link", "name": payload.name,
                       "expires_at": created.expires_at.isoformat() if created.expires_at else None})
    return created


@router.patch("/submission-links/{link_id}", response_model=SubmissionLinkRead)
def patch_link(
    link_id: uuid.UUID,
    payload: SubmissionLinkUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.SUBMISSIONS_MANAGE)
    link = _get_link_or_404(db, link_id, user)
    expiry_change = "expires_at" in payload.model_fields_set and payload.expires_at != link.expires_at
    if expiry_change:
        # Frist verlängern oder aufheben öffnet den öffentlichen Upload-Link (wieder) - wie Anlegen
        require_permission(user, P.SHARING_PUBLIC)
    try:
        updated = link_service.update_link(db, link, payload)
        if expiry_change:
            # Ein (wieder) gültiger oder abgelaufener Link ändert, welche URL die Pendenzen zeigen
            for assignment in link_service.assignments_for_link(db, link):
                service.refresh_todo_links(db, assignment)
            audit.log(db, action="public_link.expiry_changed", actor=user, entity_type="submission_link", entity_id=link.id,
                      details={"kind": "submission_link", "name": link.name,
                               "expires_at": updated.expires_at.isoformat() if updated.expires_at else None})
        return updated
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        detail = str(exc) if isinstance(exc, ValueError) else "Link konnte nicht aktualisiert werden"
        raise HTTPException(status_code=400, detail=detail) from exc


@router.post("/submission-links/{link_id}/regenerate", response_model=SubmissionLinkRead)
def regenerate_link(
    link_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Issues a new token - the old URL stops working immediately."""
    require_permission(user, P.SUBMISSIONS_MANAGE)
    require_permission(user, P.SHARING_PUBLIC)  # öffentlicher Upload-Link (Plan «Berechtigungen», Phase 3)
    link = _get_link_or_404(db, link_id, user)
    try:
        result = link_service.regenerate_token(db, link)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Link konnte nicht erneuert werden") from exc
    for assignment in link_service.assignments_for_link(db, link):
        service.refresh_todo_links(db, assignment)
    audit.log(db, action="public_link.regenerated", actor=user, entity_type="submission_link", entity_id=link.id,
              details={"kind": "submission_link", "name": link.name})
    return result


@router.delete("/submission-links/{link_id}", response_model=dict[str, str])
def delete_link(
    link_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.SUBMISSIONS_MANAGE)
    require_permission(user, P.SHARING_PUBLIC)  # öffentlicher Upload-Link (Plan «Berechtigungen», Phase 3)
    link = _get_link_or_404(db, link_id, user)
    affected = link_service.assignments_for_link(db, link)
    link_internal_id, link_name = link.id, link.name
    try:
        link_service.delete_link(db, link)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Link konnte nicht gelöscht werden") from exc
    for assignment in affected:
        service.refresh_todo_links(db, assignment)
    audit.log(db, action="public_link.revoked", actor=user, entity_type="submission_link", entity_id=link_internal_id,
              details={"kind": "submission_link", "name": link_name})
    return {"message": "Link gelöscht"}


@router.get("/submission-assignments", response_model=list[SubmissionAssignmentRead])
def list_assignments(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    # Lesezugang für Prüfer (Phase 4): vorher nur mit submissions.manage. Mit Reichweite
    # «zugewiesene» nur die Aufträge, denen das Konto als Prüfer zugewiesen ist.
    require_permission(user, P.SUBMISSIONS_READ)
    visible = reviewers.visible_assignment_ids(db, user)
    assignments = [
        assignment for assignment in service.repository.list_assignments(db, tenant_id=user.current_tenant_id)
        if visible is None or assignment.id in visible
    ]
    return _reads_with_reviewers(db, user, assignments)


@router.get("/submission-assignments/reviewer-candidates", response_model=list[SubmissionReviewerCandidate])
def list_reviewer_candidates(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Wählbare Prüfer für das Auftragsformular: aktive Konten mit Login des eigenen Mandanten."""
    require_permission(user, P.SUBMISSIONS_MANAGE)
    return [
        SubmissionReviewerCandidate(id=account.public_id, display_name=account.display_name)
        for account in reviewers.candidates(db, user.current_tenant_id)
    ]


@router.post("/submission-assignments", response_model=SubmissionAssignmentRead, status_code=status.HTTP_201_CREATED)
def create_assignment(
    payload: SubmissionAssignmentCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.SUBMISSIONS_MANAGE)
    try:
        reviewer_user_ids = reviewers.resolve_reviewers(db, None, user.current_tenant_id, payload.reviewer_ids or [])
        notify_ids = submission_notifications.resolve_notify_recipients(
            db, user.current_tenant_id, payload.notify_recipients, reviewer_ids=reviewer_user_ids,
        )
        created = service.create_assignment(db, payload, tenant_id=user.current_tenant_id)
        assignment = _get_assignment_or_404(db, created.id, user)
        _apply_reviewers(db, user, assignment, reviewer_user_ids)
        if notify_ids:
            assignment.notify_recipient_ids = notify_ids
            db.commit()
        if payload.file_visibility is not None:
            _apply_file_visibility(db, user, assignment, payload.file_visibility)
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        detail = str(exc) if isinstance(exc, ValueError) else "Abgabe konnte nicht erstellt werden"
        raise HTTPException(status_code=400, detail=detail) from exc
    return _reads_with_reviewers(db, user, [assignment])[0]


@router.post("/submission-assignments/preview", response_model=SubmissionPreviewRead)
def preview_assignment(
    payload: SubmissionPreviewRequest,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Vorschau im Erstell-Assistenten (1.14): Abgabefelder, Personenquellen mit Anzahl gefüllter
    Einträge und Personen ohne Login bei «nur intern». Schreibt nichts; Rechte wie das Anlegen."""
    require_permission(user, P.SUBMISSIONS_MANAGE)
    try:
        return service.preview(db, payload, tenant_id=user.current_tenant_id)
    except ValueError as exc:
        # Fremde/unbekannte Liste, Zyklus oder Person: gleiche Antwort (kein Existenz-Orakel)
        raise HTTPException(status_code=400, detail={"code": "submission_preview_invalid", "message": str(exc)}) from exc


@router.patch("/submission-assignments/{assignment_id}", response_model=SubmissionAssignmentRead)
def patch_assignment(
    assignment_id: uuid.UUID,
    payload: SubmissionAssignmentUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.SUBMISSIONS_MANAGE)
    current = _get_assignment_or_404(db, assignment_id, user)
    try:
        reviewer_user_ids = (
            reviewers.resolve_reviewers(db, current, user.current_tenant_id, payload.reviewer_ids)
            if payload.reviewer_ids is not None
            else None
        )
        notify_ids = (
            submission_notifications.resolve_notify_recipients(
                db, user.current_tenant_id, payload.notify_recipients,
                reviewer_ids=reviewer_user_ids if reviewer_user_ids is not None else reviewers.current_reviewer_ids(db, current),
            )
            if payload.notify_recipients is not None
            else None
        )
        updated = service.update_assignment(db, current.id, payload)
        if updated is not None and reviewer_user_ids is not None:
            _apply_reviewers(db, user, current, reviewer_user_ids)
        if updated is not None and notify_ids is not None:
            current.notify_recipient_ids = notify_ids
            db.commit()
        if updated is not None and payload.file_visibility is not None:
            _apply_file_visibility(db, user, current, payload.file_visibility)
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        detail = str(exc) if isinstance(exc, ValueError) else "Abgabe konnte nicht aktualisiert werden"
        raise HTTPException(status_code=400, detail=detail) from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Abgabe nicht gefunden")
    updated.reviewer_ids = reviewers.reviewer_ids(db, user.current_tenant_id, [current.id])[current.id]
    db.refresh(current)
    updated.notify_mode = current.notify_mode
    updated.notify_recipients = submission_notifications.notify_recipient_public_ids(db, [current])[current.id]
    updated.file_visibility = _file_visibility(visibility.assignment_overrides(db, user.current_tenant_id, [current.id]).get(current.id))
    return updated


def _delete_assignment_with_files(db: Session, current: SubmissionAssignment, user: CurrentUser, delete_file_ids: set[uuid.UUID] | None) -> DeletionResultRead:
    """Gemeinsamer Ablauf von DELETE (alle Dateien) und POST …/delete (Auswahl) - PRIV-003."""
    assignment_id, title = current.id, current.title
    # Dateien über der eigenen Clearance (Klassifizierung K5) wären sonst blind mitgelöscht
    _ensure_files_level(db, user, [item.stored_file for item in deletion_service.assignment_preview(db, current)])
    try:
        result = deletion_service.delete_assignment(db, current, delete_file_ids=delete_file_ids, actor_user_id=user.user_id, file_service=file_service)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Abgabe konnte nicht gelöscht werden") from exc
    audit.log(
        db, action="submission_assignment.deleted", actor=user, entity_type="submission_assignment", entity_id=assignment_id,
        details={"title": title, "deleted_files": result.deleted_files, "kept_files": result.kept_files},
    )
    return DeletionResultRead(deleted_files=result.deleted_files, kept_files=result.kept_files, untouched_files=result.untouched_files)


@router.get("/submission-assignments/{assignment_id}/deletion-preview", response_model=DeletionPreview)
def preview_assignment_deletion(
    assignment_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Eingereichte Dateien und Galeriefotos der Abgabe für den Lösch-Dialog (PRIV-003)."""
    require_permission(user, P.SUBMISSIONS_MANAGE)
    current = _get_assignment_or_404(db, assignment_id, user)
    files = [item for item in deletion_service.assignment_preview(db, current) if file_classification.file_allows(db, user, item.stored_file.id)]
    return deletion_service.preview_read(files)


@router.post("/submission-assignments/{assignment_id}/delete", response_model=DeletionResultRead)
def delete_assignment_with_selection(
    assignment_id: uuid.UUID,
    payload: DeletionRequest,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Löscht die Abgabe; gewählte Dateien werden mitgelöscht, die übrigen in die Galerie übernommen."""
    require_permission(user, P.SUBMISSIONS_MANAGE)
    current = _get_assignment_or_404(db, assignment_id, user)
    return _delete_assignment_with_files(db, current, user, set(payload.delete_file_ids))


@router.delete("/submission-assignments/{assignment_id}", response_model=dict[str, str])
def delete_assignment(
    assignment_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Ohne Auswahl: alle eingereichten Dateien und Galeriefotos der Abgabe werden mitgelöscht."""
    require_permission(user, P.SUBMISSIONS_MANAGE)
    current = _get_assignment_or_404(db, assignment_id, user)
    _delete_assignment_with_files(db, current, user, None)
    return {"message": "Abgabe gelöscht"}


def _get_own_upload_or_404(db: Session, upload_id: uuid.UUID, user: CurrentUser) -> SubmissionUpload:
    upload = public_id_service.get_by_public_id(db, SubmissionUpload, upload_id)  # nosemgrep: public-id-lookup-without-tenant -- Mandant wird direkt danach über die Abgabe geprüft
    assignment = service.get_assignment(db, upload.assignment_id) if upload is not None else None
    if (
        upload is None or assignment is None or assignment.tenant_id != user.current_tenant_id
        or not file_classification.assignment_allows(user, assignment)  # K5: wie unbekannt
    ):
        raise HTTPException(status_code=404, detail="Einreichung nicht gefunden")
    return upload


def _lock_upload_or_404(db: Session, upload: SubmissionUpload) -> SubmissionUpload:
    """Einreichung sperren und neu lesen: zwei gleichzeitige Löschungen (Doppelklick, zwei
    Personen) laufen nacheinander; die zweite findet die Einreichung bzw. Datei nicht mehr (404)
    statt sie noch einmal zu zählen und zu auditieren."""
    locked = db.scalar(
        select(SubmissionUpload).where(SubmissionUpload.id == upload.id).with_for_update().execution_options(populate_existing=True)
    )
    if locked is None:
        raise HTTPException(status_code=404, detail="Einreichung nicht gefunden")
    return locked


@router.delete("/submission-uploads/{upload_id}", response_model=dict[str, int])
def delete_submission_upload(
    upload_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Eine Einreichung samt Dateien endgültig löschen (z. B. auf Wunsch der einreichenden Person)."""
    require_permission(user, P.SUBMISSIONS_MANAGE)
    upload = _lock_upload_or_404(db, _get_own_upload_or_404(db, upload_id, user))
    rows = [(upload_file, stored_file) for upload_file, stored_file in service.repository.list_upload_files(db, upload_id=upload.id)]
    _ensure_files_level(db, user, [stored_file for _upload_file, stored_file in rows])
    upload_internal_id = upload.id
    try:
        if rows:
            deleted = deletion_service.delete_submission_files(db, rows, file_service=file_service)
        else:
            deleted = 0
            db.delete(upload)
            db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Einreichung konnte nicht gelöscht werden") from exc
    audit.log(db, action="submission_upload.deleted", actor=user, entity_type="submission_upload", entity_id=upload_internal_id, details={"deleted_files": deleted})
    return {"deleted_files": deleted}


@router.delete("/submission-uploads/{upload_id}/files/{file_id}", response_model=dict[str, int])
def delete_submission_file(
    upload_id: uuid.UUID,
    file_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Eine eingereichte Datei endgültig löschen; eine dadurch leere Einreichung verschwindet mit."""
    require_permission(user, P.SUBMISSIONS_MANAGE)
    upload = _lock_upload_or_404(db, _get_own_upload_or_404(db, upload_id, user))
    rows = [(upload_file, stored_file) for upload_file, stored_file in service.repository.list_upload_files(db, upload_id=upload.id) if stored_file.public_id == file_id]
    if not rows:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    _ensure_files_level(db, user, [stored_file for _upload_file, stored_file in rows])
    upload_internal_id = upload.id
    try:
        deleted = deletion_service.delete_submission_files(db, rows, file_service=file_service)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Datei konnte nicht gelöscht werden") from exc
    audit.log(db, action="submission_file.deleted", actor=user, entity_type="submission_upload", entity_id=upload_internal_id, details={"deleted_files": deleted})
    return {"deleted_files": deleted}


@router.get("/submission-assignments/{assignment_id}/elements", response_model=list[SubmissionElementRead])
def list_elements(
    assignment_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.SUBMISSIONS_READ)
    assignment = _get_readable_assignment_or_404(db, assignment_id, user)
    return _visible_elements(db, user, service.get_assignment_elements(db, assignment))


@router.post("/submission-assignments/{assignment_id}/elements/{element_ref}/reopen", response_model=SubmissionElementRead)
def reopen_element(
    assignment_id: uuid.UUID,
    element_ref: str,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.SUBMISSIONS_REVIEW)  # Abgaben prüfen
    assignment = _get_assignment_or_404(db, assignment_id, user)
    reviewers.ensure_can_review(db, user, assignment)  # Reichweite von submissions.review (Phase 4)
    try:
        return _visible_elements(db, user, [service.reopen_element(db, assignment, element_ref)])[0]
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        detail = str(exc) if isinstance(exc, ValueError) else "Element konnte nicht wieder aufgeschaltet werden"
        raise HTTPException(status_code=400, detail=detail) from exc


@router.post("/submission-assignments/{assignment_id}/elements/{element_ref}/restore-withdrawn", response_model=SubmissionElementRead)
def restore_withdrawn_element(
    assignment_id: uuid.UUID,
    element_ref: str,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Über den persönlichen Link zurückgezogene Dateien wieder zur Abgabe nehmen (0181)."""
    from app.services import submission_access_service

    require_permission(user, P.SUBMISSIONS_MANAGE)
    assignment = _get_assignment_or_404(db, assignment_id, user)
    try:
        service._latest_upload_for_element(db, assignment, element_ref)  # nur Elemente dieser Abgabe
        # Höchstzahl je Element gilt auch hier (wie beim Hochladen, unter dem Upload-Lock des
        # Mandanten bis zum Commit): inzwischen eingereichte Dateien belegen die Plätze.
        waiting = submission_access_service.withdrawn_count(db, assignment, element_ref)
        if waiting:
            file_service._recheck_element_capacity(db, assignment.tenant_id, assignment, element_ref, waiting)
        restored = submission_access_service.restore(db, assignment, element_ref)
        audit.log(db, action="submission.withdrawn_restored", actor=user, entity_type="submission_assignment", entity_id=assignment.id,
                  details={"element_ref": element_ref, "files": restored})
        db.commit()
        return _visible_elements(db, user, [service._element_with_todo_sync(db, assignment, element_ref)])[0]
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        detail = str(exc) if isinstance(exc, ValueError) else "Dateien konnten nicht wiederhergestellt werden"
        raise HTTPException(status_code=400, detail=detail) from exc


@router.post("/submission-assignments/{assignment_id}/elements/{element_ref}/close", response_model=SubmissionElementRead)
def close_element(
    assignment_id: uuid.UUID,
    element_ref: str,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.SUBMISSIONS_REVIEW)  # Abgaben prüfen
    assignment = _get_assignment_or_404(db, assignment_id, user)
    reviewers.ensure_can_review(db, user, assignment)  # Reichweite von submissions.review (Phase 4)
    try:
        return _visible_elements(db, user, [service.close_element(db, assignment, element_ref)])[0]
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        detail = str(exc) if isinstance(exc, ValueError) else "Element konnte nicht geschlossen werden"
        raise HTTPException(status_code=400, detail=detail) from exc


@router.get("/submission-uploads/{upload_id}/files/{file_id}/content")
def get_submission_file_content(
    upload_id: uuid.UUID,
    file_id: uuid.UUID,
    request: Request = None,  # type: ignore[assignment]  # None nur bei direktem Aufruf in Tests
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    download: bool = False,
):
    """Ansehen (PDF inline, Video abspielbar) bzw. Speichern (``download=true``, sonst Anhang).
    Speichern vertraulicher Abgabe-Dateien nur verschlüsselt (K8)."""
    return _submission_file_content(upload_id, file_id, request, db, user, protected=False, force_attachment=download)


@router.post("/submission-uploads/{upload_id}/files/{file_id}/protected-download")
async def protected_download_submission_file(
    upload_id: uuid.UUID,
    file_id: uuid.UUID,
    payload: protected_download.ProtectedDownloadRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Abgabe-Datei mit Passwort (K8), Prüfungen wie GET .../content."""
    password = protected_download.validated_password(payload)
    await run_in_threadpool(protected_download.enforce_limit, user.user_id)
    plain = await run_in_threadpool(_submission_file_content, upload_id, file_id, request, db, user, protected=True, force_attachment=True)
    await run_in_threadpool(db.commit)  # Verbindung nicht während des Verschlüsselns halten
    response, method = await protected_download.protect_response(
        plain, password=password, method=payload.method, fallback_name="abgabe", work_dir=protected_download.work_dir(),
    )
    await run_in_threadpool(
        audit.log, db, action="submission_file.download_protected", actor=user,
        details={"upload_id": str(upload_id), "file_id": str(file_id), "method": method},
    )
    return response


def _photo_without_location(db: Session, stored_file: StoredFile, no_store: bool) -> Response:
    """Foto einer Abgabe ohne Standort (Personen ohne Standortrecht), als Anhang."""
    from app.api.routes.files import _sanitized_or_422
    from app.core.storage import _content_disposition

    namespace = ABGABEBOX if stored_file.id in abgabebox_stored_file_ids(db, [stored_file.id]) else MAIN
    content = _sanitized_or_422(
        read_bytes_or_404(namespace, stored_file.storage_path, detail="Datei fehlt im Dateisystem"), stored_file.mime_type,
    )
    headers = {"X-Content-Type-Options": "nosniff", **({"Cache-Control": "private, no-store"} if no_store else {})}
    return Response(
        content=content, media_type=stored_file.mime_type or "application/octet-stream",
        headers={**headers, **_content_disposition(stored_file.original_name, True)},
    )


def _submission_file_content(
    upload_id: uuid.UUID, file_id: uuid.UUID, request, db: Session, user: CurrentUser, *, protected: bool, force_attachment: bool = False,
):
    require_permission(user, P.SUBMISSIONS_READ)
    # Nur Einreichungen von Abgaben des eigenen Mandanten.
    upload = db.scalars(
        select(SubmissionUpload)
        .join(SubmissionAssignment, SubmissionAssignment.id == SubmissionUpload.assignment_id)
        .where(SubmissionUpload.public_id == upload_id, SubmissionAssignment.tenant_id == user.current_tenant_id)
    ).first()
    stored_file = public_id_service.get_by_public_id(db, StoredFile, file_id)
    if upload is None or stored_file is None:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    upload, stored_file = service.get_stored_file_for_upload(db, upload_id=upload.id, stored_file_id=stored_file.id)
    if upload is None or stored_file is None:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    assignment = service.get_assignment(db, upload.assignment_id)
    if assignment is None or assignment.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    reviewers.ensure_can_read(db, user, assignment, detail="Datei nicht gefunden")  # Reichweite (Phase 4), vor Scan-Status: kein Orakel
    _ensure_file_level(db, user, stored_file)
    if stored_file.scan_status == "error":
        raise HTTPException(422, "Virenprüfung fehlgeschlagen – Datei ist gesperrt")
    if stored_file.scan_status == "pending":
        raise HTTPException(status_code=423, detail="Datei wird noch auf Viren geprüft")
    if stored_file.scan_status == "infected":
        raise HTTPException(status_code=403, detail="Datei wurde als Schadware eingestuft und gesperrt")
    mime = stored_file.mime_type or "application/octet-stream"
    level = max(protected_download.download_level(db, stored_file.id), content_access.effective_level(assignment.classification, assignment.classification_min))
    saving = force_attachment or (not is_video_mime(stored_file.mime_type) and mime.lower() != "application/pdf")
    if not protected and saving:
        # Klassifizierung K8: Speichern (Anhang) vertraulicher Abgabe-Dateien nur verschlüsselt
        protected_download.gate(
            request, level, filename=stored_file.original_name,
            protected_path=f"/api/submission-uploads/{upload_id}/files/{file_id}/protected-download",
        )
    if is_video_mime(stored_file.mime_type):
        return _submission_video_response(request, db, user, stored_file)
    if is_photo_mime(stored_file.mime_type):
        # Fotos (Entscheid 1.8): Personen ohne Standortrecht bekommen sie ohne Standort, wie im ZIP
        # und in der Galerie; ein nicht bereinigbares Bild wird nie ungefiltert ausgeliefert.
        from app.api.routes.files import _strips_location

        if _strips_location(db, user, stored_file):
            return _photo_without_location(db, stored_file, protected_download.requires_encryption(level))
    # SECURITY: only ever trust the stored mime_type, never the filename - abgabebox uploads now
    # derive mime_type server-side from verified file content (see _EXTENSION_MIME_MAP in
    # abgabebox-backend/app/routes/public.py), so this is safe to rely on. Everything that isn't
    # a verified PDF is forced to "attachment" + nosniff so a browser never renders it inline,
    # regardless of what mime_type ends up being.
    is_pdf = mime.lower() == "application/pdf"
    disposition = "inline" if is_pdf and not force_attachment else "attachment"
    return release_for_stream(db, object_response(
        request,
        ABGABEBOX,
        stored_file.storage_path,
        media_type=mime,
        filename=stored_file.original_name,
        attachment=disposition == "attachment",
        headers={"X-Content-Type-Options": "nosniff", **({"Cache-Control": "private, no-store"} if protected_download.requires_encryption(level) else {})},
        not_found_detail="Datei fehlt im Dateisystem",
    ))


def _submission_video_response(request: Request, db: Session, user: CurrentUser, stored_file: StoredFile):
    """Abgabebox-Video (1.10) wie ein Galerie-Video ausliefern: gespeicherte Datei (Standort beim
    Einreichen entfernt), für Standortberechtigte mit wieder eingesetztem Standort, mit
    Telemetriespur ohne Standortrecht nur die bereinigte Fassung (wird bei Bedarf angefordert)."""
    from app.api.routes.files import _serve_video, _strips_location
    from app.services import video_service

    asset = video_service.asset_for(db, stored_file.id)
    if asset is None:
        # Nie roh: ohne Verarbeitungszeile ist nicht sicher, dass keine Standortspur ausgeliefert wird
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    delivery = video_service.choose_original(db, stored_file, asset, strips_location=_strips_location(db, user, stored_file))
    if delivery.kind == "preparing" and asset.state == "ready":
        # Bereinigte Fassung anfordern (Media-Worker, Cache), gleiche Grenze je Person wie /video/prepare
        enforce_rate_limit(f"video-prepare:{user.user_id}", limit=120, period_seconds=60)
        video_service.request_clean(db, asset)
        db.commit()
    return _serve_video(request, db, stored_file, asset, delivery, attachment=True)


@router.get("/submission-uploads/{upload_id}/files/{file_id}/thumbnail")
def get_submission_file_thumbnail(
    upload_id: uuid.UUID,
    file_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    request: Request = None,  # type: ignore[assignment]  # None nur bei direktem Aufruf in Tests
):
    """Small JPEG preview for the "Dateien" grid - same access rules as
    get_submission_file_content. Generated lazily on first request since abgabebox-backend's
    restricted DB role never sets thumbnail_path itself (see FileService.ensure_thumbnail)."""
    require_permission(user, P.SUBMISSIONS_READ)
    upload_public = public_id_service.get_by_public_id(db, SubmissionUpload, upload_id)
    stored_file_public = public_id_service.get_by_public_id(db, StoredFile, file_id)
    if upload_public is None or stored_file_public is None:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    upload, stored_file = service.get_stored_file_for_upload(db, upload_id=upload_public.id, stored_file_id=stored_file_public.id)
    if upload is None or stored_file is None:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    assignment = service.get_assignment(db, upload.assignment_id)
    if assignment is None or assignment.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    reviewers.ensure_can_read(db, user, assignment, detail="Datei nicht gefunden")  # Reichweite (Phase 4), vor Scan-Status: kein Orakel
    _ensure_file_level(db, user, stored_file)
    if stored_file.scan_status == "infected":
        raise HTTPException(status_code=403, detail="Datei wurde als Schadware eingestuft und gesperrt")
    if stored_file.scan_status == "error":
        raise HTTPException(422, "Virenprüfung fehlgeschlagen – Datei ist gesperrt")
    if stored_file.scan_status == "pending":
        raise HTTPException(status_code=423, detail="Datei wird noch auf Viren geprüft")
    thumbnail_path = file_service.ensure_thumbnail(db, stored_file, settings.abgabebox_storage_root)
    if thumbnail_path is None:
        raise HTTPException(status_code=404, detail="Keine Vorschau verfügbar")
    # Prüfung je Abruf (R-17, app/core/http_cache.py): 304 ohne Inhalt, solange das Leserecht gilt
    return release_for_stream(db, revalidated_file_response(
        request, thumbnail_path, media_type="image/jpeg", headers={"X-Content-Type-Options": "nosniff"},
    ))


@router.patch("/submission-uploads/{upload_id}/files/{file_id}/tags", response_model=list[str])
def update_submission_file_tags(
    upload_id: uuid.UUID,
    file_id: uuid.UUID,
    payload: StoredFileTagsUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Tags leben auf `stored_file`, das die Haupt-Backend-DB-Rolle voll beschreiben darf -
    unabhaengig von abgabebox-backends eigener restricted Rolle, die diesen Endpoint nie
    aufruft (Tags werden ausschliesslich von Mandanten-Writern auf der "Dateien"-Seite
    gesetzt, nie beim Hochladen selbst)."""
    require_permission(user, P.SUBMISSIONS_MANAGE)
    upload_public = public_id_service.get_by_public_id(db, SubmissionUpload, upload_id)
    stored_file_public = public_id_service.get_by_public_id(db, StoredFile, file_id)
    if upload_public is None or stored_file_public is None:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    upload, stored_file = service.get_stored_file_for_upload(db, upload_id=upload_public.id, stored_file_id=stored_file_public.id)
    if upload is None or stored_file is None:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    assignment = service.get_assignment(db, upload.assignment_id)
    if assignment is None or assignment.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    # Klassifizierung (K5): Auftrag und Datei bis zur Clearance, sonst wie unbekannt
    reviewers.ensure_can_read(db, user, assignment, detail="Datei nicht gefunden")
    _ensure_file_level(db, user, stored_file)
    return file_service.update_stored_file_tags(db, stored_file, payload.tags)


@router.get("/submission-uploads/{upload_id}/files/{file_id}/metadata", response_model=StoredFileMetadata)
def get_submission_file_metadata(
    upload_id: uuid.UUID,
    file_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.SUBMISSIONS_READ)
    upload_public = public_id_service.get_by_public_id(db, SubmissionUpload, upload_id)
    stored_file_public = public_id_service.get_by_public_id(db, StoredFile, file_id)
    if upload_public is None or stored_file_public is None:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    upload, stored_file = service.get_stored_file_for_upload(db, upload_id=upload_public.id, stored_file_id=stored_file_public.id)
    if upload is None or stored_file is None:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    assignment = service.get_assignment(db, upload.assignment_id)
    if assignment is None or assignment.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=404, detail="Datei nicht gefunden")
    reviewers.ensure_can_read(db, user, assignment, detail="Datei nicht gefunden")  # Reichweite (Phase 4)
    _ensure_file_level(db, user, stored_file)
    metadata = file_service.get_stored_file_metadata(db, stored_file, settings.abgabebox_storage_root, assignment.tenant_id)
    if metadata is None:
        raise HTTPException(status_code=404, detail="Keine Metadaten verfügbar")
    from app.api.routes.files import _strips_location

    if _strips_location(db, user, stored_file):
        # dieselbe Standortregel wie bei der Auslieferung der Datei und in der Galerie
        metadata = metadata.model_copy(update={"gps": None})
    return metadata


@router.get("/clamav/status")
def get_clamav_status(
    user: CurrentUser = Depends(get_current_user),
):
    """Nur online/offline für die Abgabe-Ansicht. Die ClamAV-Version (Engine und Signaturen)
    sieht ausschliesslich die Plattform-Administration im Systemmonitoring (PUB-01)."""
    require_permission(user, P.SUBMISSIONS_READ)
    try:
        import pyclamd
        cd = pyclamd.ClamdNetworkSocket(host=settings.clamav_host, port=settings.clamav_port, timeout=5)
        return {"status": "online" if cd.ping() else "offline"}
    except Exception:
        return {"status": "offline"}


@router.get("/submission-assignments/summaries", response_model=dict[str, SubmissionSummaryRead])
def get_assignment_summaries(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Fortschritt aller Abgaben des Mandanten auf einmal (Liste), Schlüssel = öffentliche ID."""
    require_permission(user, P.SUBMISSIONS_READ)
    visible = reviewers.visible_assignment_ids(db, user)  # Reichweite «zugewiesene» (Phase 4)
    assignments = [
        assignment for assignment in service.repository.list_assignments(db, tenant_id=user.current_tenant_id)
        if visible is None or assignment.id in visible
    ]
    summaries = service.summaries(db, assignments)
    return {str(assignment.public_id): _summary_for(user, summaries[assignment.id]) for assignment in assignments}


def _summary_for(user: CurrentUser, summary: dict) -> dict:
    """Namen der Personen ohne Login (Kontostatus) nur für wer Abgaben verwaltet; Lesende sehen die Zahl."""
    if not user.can(P.SUBMISSIONS_MANAGE):
        summary = {**summary, "cannot_submit_names": []}
    return summary


@router.get("/submission-assignments/{assignment_id}/summary", response_model=SubmissionSummaryRead)
def get_assignment_summary(
    assignment_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.SUBMISSIONS_READ)
    assignment = _get_readable_assignment_or_404(db, assignment_id, user)
    return _summary_for(user, service.summaries(db, [assignment])[assignment.id])


@router.post("/submission-assignments/{assignment_id}/rescan-pending")
def rescan_pending(
    assignment_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.SUBMISSIONS_MANAGE)
    assignment = _get_assignment_or_404(db, assignment_id, user)
    return service.rescan_pending(db, assignment.id)


@router.get("/submission-assignments/{assignment_id}/upload-log", response_model=list[SubmissionUploadLogEntry])
def get_upload_log(
    assignment_id: uuid.UUID,
    element_ref: str | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Verlauf eines Abgabefelds; ohne ``element_ref`` der ganzen Abgabe (Reiter «Verlauf», 1.15,
    die neuesten Einträge zuerst, begrenzt)."""
    require_permission(user, P.SUBMISSIONS_READ)
    assignment = _get_readable_assignment_or_404(db, assignment_id, user)
    return service.get_upload_log(db, assignment_id=assignment.id, element_ref=element_ref)


@router.get("/submission-assignments/{assignment_id}/display-date-notices", response_model=SubmissionDisplayDateNoticeList)
def get_display_date_notices(
    assignment_id: uuid.UUID,
    element_ref: str | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Hinweise «Anzeigedatum auf Termin-Datum gesetzt» (1.19 B++) einer Abgabe bzw. eines Elements.
    Lesbar wie der Upload-Verlauf; Aktionen nur mit submissions.manage (Aufnahmedatum zusätzlich
    photos.manage)."""
    require_permission(user, P.SUBMISSIONS_READ)
    assignment = _get_readable_assignment_or_404(db, assignment_id, user)
    views = display_dates.list_notices(
        db, tenant_id=user.current_tenant_id, assignment_id=assignment.id, element_ref=element_ref,
        max_level=file_classification.app_cap(user),
    )
    can_manage = user.can(P.SUBMISSIONS_MANAGE)
    return SubmissionDisplayDateNoticeList(
        notices=[
            SubmissionDisplayDateNoticeRead(
                id=view.notice.public_id, element_ref=view.notice.element_ref, target_date=view.notice.target_date,
                file_count=view.visible_count, status=view.notice.status, failed_count=view.notice.failed_count,
                created_at=view.notice.created_at, submitted_at=view.submitted_at, decided_at=view.notice.decided_at,
                decided_by_name=view.decided_by_name,
            )
            for view in views
        ],
        can_manage=can_manage,
        can_write_capture=can_manage and user.can(P.PHOTOS_MANAGE),
    )


def _display_date_notices_for_action(db: Session, assignment_id: uuid.UUID, payload: SubmissionDisplayDateNoticeAction, user: CurrentUser):
    require_permission(user, P.SUBMISSIONS_MANAGE)
    assignment = _get_assignment_or_404(db, assignment_id, user)
    reviewers.ensure_can_read(db, user, assignment)  # Reichweite wie beim Lesen (auch für die Foto-Route)
    notices = display_dates.resolve_notices(
        db, tenant_id=user.current_tenant_id, assignment_id=assignment.id, notice_ids=list(dict.fromkeys(payload.notice_ids))
    )
    if not notices:
        raise HTTPException(status_code=404, detail="Hinweis nicht gefunden")
    return assignment, notices


@router.post("/submission-assignments/{assignment_id}/display-date-notices/confirm", response_model=SubmissionDisplayDateNoticeResult)
def confirm_display_date_notices(
    assignment_id: uuid.UUID,
    payload: SubmissionDisplayDateNoticeAction,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """«Bestätigen» (einzeln oder alle): das Anzeigedatum bleibt, der Hinweis ist erledigt."""
    assignment, notices = _display_date_notices_for_action(db, assignment_id, payload, user)
    updated = display_dates.confirm(notices, user_id=user.user_id)
    audit.log(
        db, action="submission.display_date_confirmed", actor=user, entity_type="submission_assignment", entity_id=assignment.id,
        details={"notices": updated}, commit=False,
    )
    db.commit()
    return SubmissionDisplayDateNoticeResult(updated=updated)


@router.post("/submission-assignments/{assignment_id}/display-date-notices/undo", response_model=SubmissionDisplayDateNoticeResult)
def undo_display_date_notices(
    assignment_id: uuid.UUID,
    payload: SubmissionDisplayDateNoticeAction,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """«Rückgängig» (einzeln oder alle): Anzeigedatum der Bilder entfernen, es gilt wieder ihr eigenes
    Datum. Die Bilddateien waren nie verändert."""
    assignment, notices = _display_date_notices_for_action(db, assignment_id, payload, user)
    updated, files = display_dates.undo(db, notices, user_id=user.user_id, max_level=file_classification.app_cap(user))
    audit.log(
        db, action="submission.display_date_undone", actor=user, entity_type="submission_assignment", entity_id=assignment.id,
        details={"notices": updated, "files": files}, commit=False,
    )
    db.commit()
    return SubmissionDisplayDateNoticeResult(updated=updated, files=files)


@router.post("/submission-assignments/{assignment_id}/display-date-notices/write-capture", response_model=SubmissionDisplayDateNoticeResult)
def write_capture_display_date_notices(
    assignment_id: uuid.UUID,
    payload: SubmissionDisplayDateNoticeAction,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """«Aufnahmedatum auch ändern»: das Termin-Datum zusätzlich als korrigiertes Aufnahmedatum setzen
    (schreibt es über den Job capture_date_file_sync auch in die Bilddateien). Läuft über dieselbe
    Route wie «Aufnahmedatum ändern» der Galerie (photos.manage, Reichweite, Leseprüfung je Bild,
    Audit, Rückweg «Original wiederherstellen»)."""
    require_permission(user, P.PHOTOS_MANAGE)
    _assignment, notices = _display_date_notices_for_action(db, assignment_id, payload, user)
    from app.api.routes import files as files_routes
    from app.schemas.files import MAX_CAPTURE_DATE_BULK, FileBulkCaptureDate
    from app.services import image_metadata_service

    updated = written = failed = 0
    for notice in [item for item in notices if item.status == display_dates.ACTIONABLE_STATUS]:
        file_ids = display_dates.notice_file_ids(db, notice, file_classification.app_cap(user))
        notice_public_id, target = notice.public_id, notice.target_date
        notice_written = notice_failed = 0
        batch_id = None
        if image_metadata_service.valid_capture_datetime(image_metadata_service.corrected_datetime(target, None)[0]) is None:
            # Termin in der Zukunft (bzw. ausserhalb des gültigen Bereichs): kein Aufnahmedatum möglich
            failed += len(file_ids)
            continue
        for start in range(0, len(file_ids), MAX_CAPTURE_DATE_BULK):
            chunk = file_ids[start:start + MAX_CAPTURE_DATE_BULK]
            result = files_routes.bulk_update_capture_date(
                FileBulkCaptureDate(file_ids=chunk, mode="set", corrected_date=target, batch_id=batch_id), db=db, user=user
            )
            batch_id = result.batch_id or batch_id
            notice_written += len(result.updated_ids) + len(result.unchanged_ids)
            notice_failed += len(chunk) - len(result.updated_ids) - len(result.unchanged_ids)
        # bulk_update_capture_date committet je Stück: Hinweis neu laden und sperren
        fresh = display_dates.resolve_notices(db, tenant_id=user.current_tenant_id, assignment_id=_assignment.id, notice_ids=[notice_public_id])
        if fresh and fresh[0].status == display_dates.ACTIONABLE_STATUS:
            display_dates.mark_capture_written(fresh[0], user_id=user.user_id, failed=notice_failed)
            updated += 1
        written += notice_written
        failed += notice_failed
        db.commit()
    return SubmissionDisplayDateNoticeResult(updated=updated, files=written, failed=failed)


def _zip_segment(label: str) -> str:
    """Ordnername im ZIP aus der Element-Bezeichnung (kein Pfadtrenner, keine Steuerzeichen)."""
    cleaned = re.sub(r"[\x00-\x1f/\\:*?\"<>|]+", "_", label or "").strip(" .")
    return cleaned[:80] or "element"


def _unique_arcname(name: str, used: set[str]) -> str:
    candidate, counter = name, 0
    while candidate in used:
        counter += 1
        stem, dot, ext = name.rpartition(".")
        candidate = f"{stem}_{counter}.{ext}" if dot and "/" not in ext else f"{name}_{counter}"
    used.add(candidate)
    return candidate


@router.get("/submission-assignments/{assignment_id}/download-zip")
def download_all_files_zip(
    assignment_id: uuid.UUID,
    request: Request = None,  # type: ignore[assignment]  # None nur bei direktem Aufruf in Tests
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Alle Dateien als ZIP. Vertrauliche Aufträge bzw. Dateien nur verschlüsselt (K8): POST
    .../protected-download."""
    return _assignment_zip(assignment_id, request, db, user, protected=False)


@router.post("/submission-assignments/{assignment_id}/protected-download")
async def protected_download_assignment_zip(
    assignment_id: uuid.UUID,
    payload: protected_download.ProtectedDownloadRequest,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Alle Dateien eines Auftrags als ZIP mit Passwort (AES-256, K8)."""
    password = protected_download.validated_password(payload)
    await run_in_threadpool(protected_download.enforce_limit, user.user_id)
    plain = await run_in_threadpool(_assignment_zip, assignment_id, request, db, user, protected=True)
    await run_in_threadpool(db.commit)  # Verbindung nicht während des Verschlüsselns halten
    response, method = await protected_download.protect_response(
        plain, password=password, method="zip", fallback_name="abgaben.zip", work_dir=protected_download.work_dir(), unpack_zip=True,
    )
    await run_in_threadpool(
        audit.log, db, action="submission_assignment.download_protected", actor=user,
        details={"assignment_id": str(assignment_id), "method": method},
    )
    return response


def _assignment_zip(assignment_id: uuid.UUID, request, db: Session, user: CurrentUser, *, protected: bool):
    require_permission(user, P.SUBMISSIONS_READ)
    assignment = _get_readable_assignment_or_404(db, assignment_id, user)

    elements = _visible_elements(db, user, service.get_assignment_elements(db, assignment))  # K5: ohne Dateien über der Clearance
    # Alle Dateien aller Einreichungen eines Elements, auch nach dem Schliessen und auch die in der
    # App verknüpften (vorher nur die der jüngsten Zeile, nach dem Schliessen also nichts).
    file_ids = [file.id for element in elements for file in element.files if file.scan_status == "clean"]
    stored_files = {
        row.public_id: row
        for row in db.scalars(
            select(StoredFile).where(StoredFile.public_id.in_(file_ids), StoredFile.tenant_id == assignment.tenant_id)
        )
    } if file_ids else {}
    box_file_ids = abgabebox_stored_file_ids(db, [row.id for row in stored_files.values()])
    if not protected:
        # Klassifizierung K8: vertraulicher Auftrag oder eine vertrauliche Datei darin -> nur verschlüsselt
        level = content_access.effective_level(assignment.classification, assignment.classification_min)
        for row in stored_files.values():
            if protected_download.requires_encryption(level):
                break
            level = max(level, protected_download.download_level(db, row.id))
        protected_download.gate(
            request, level, filename=f"{assignment.title or 'abgaben'}.zip",
            protected_path=f"/api/submission-assignments/{assignment.public_id}/protected-download",
        )

    # Auf der Platte statt im Speicher (Concurrency-Audit CONC-009): eine grosse Abgabe (viele
    # Fotos) lag vorher vollständig als BytesIO im Backend-Prozess.
    work_dir = Path(settings.upload_root) / "_staging" / "download"
    work_dir.mkdir(parents=True, exist_ok=True)
    zip_path = work_dir / f"{uuid.uuid4().hex}.zip"
    used_names: set[str] = set()
    folder_per_element = len(elements) > 1
    # Galerie-Videos (1.8): dieselbe Fassung wie beim Einzel-Download - mit Telemetriespur (GPS)
    # bekommt eine Person ohne Standortrecht bzw. ein «ohne GPS» hochgeladenes Video nur die
    # bereinigte Fassung; ist sie nicht bereit, fehlt das Video und steht in einer Notiz (Review M1).
    # Fotos (Entscheid 1.8): Personen ohne Standortrecht bekommen sie ohne Standort, gleiche Regel
    # wie die Einzelauslieferung (_strips_location, sanitize_image); lässt sich ein beschädigtes Bild
    # nicht bereinigen, fehlt es und steht in der Notiz (nie ungefiltert).
    from app.api.routes.files import _WITHOUT_LOCATION, _strips_location
    from app.models.video_entities import VideoAsset
    from app.services import video_service
    from app.services.media_kind import is_photo_mime
    from app.services.photo_metadata_privacy import ImageSanitizeError, ImageSanitizeUnavailable, sanitize_image

    assets = {
        asset.stored_file_id: asset
        for asset in db.scalars(select(VideoAsset).where(VideoAsset.stored_file_id.in_([row.id for row in stored_files.values()])))
    } if stored_files else {}
    skipped_videos: list[str] = []
    skipped_photos: list[str] = []
    try:
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for element in elements:
                folder = _zip_segment(element.label) if folder_per_element else ""
                for file in element.files:
                    stored_file = stored_files.get(file.id)
                    if stored_file is None or stored_file.scan_status != "clean":
                        continue
                    namespace = ABGABEBOX if stored_file.id in box_file_ids else MAIN
                    # Dateiname ohne Pfadanteile: «../x» darf beim Entpacken nicht aus dem Ordner führen
                    name = _zip_segment(stored_file.original_name.replace("\\", "/").rsplit("/", 1)[-1])
                    asset = assets.get(stored_file.id)
                    if asset is not None:
                        delivery = video_service.choose_original(db, stored_file, asset, strips_location=_strips_location(db, user, stored_file))
                        if delivery.kind == "clean" and delivery.path is not None:
                            zf.write(delivery.path, _unique_arcname(f"{folder}/{name}" if folder else name, used_names))
                            continue
                        if delivery.kind != "original":
                            skipped_videos.append(name)
                            continue
                    if not get_object_store().exists(namespace, stored_file.storage_path):
                        continue
                    if is_photo_mime(stored_file.mime_type) and _strips_location(db, user, stored_file):
                        try:
                            content = sanitize_image(get_object_store().get_bytes(namespace, stored_file.storage_path), stored_file.mime_type, _WITHOUT_LOCATION)
                        except ImageSanitizeError:
                            skipped_photos.append(name)
                            continue
                        except ImageSanitizeUnavailable as exc:
                            # Parser-Dienst nicht erreichbar (C-06): kein ZIP mit stillen Lücken
                            raise HTTPException(status_code=503, detail="Fotos können gerade nicht ohne die ausgeschlossenen Metadaten vorbereitet werden - bitte in einigen Minuten erneut versuchen", headers={"Retry-After": "120"}) from exc
                        zf.writestr(_unique_arcname(f"{folder}/{name}" if folder else name, used_names), content)
                        continue
                    arcname = _unique_arcname(f"{folder}/{name}" if folder else name, used_names)
                    write_object_to_zip(zf, namespace, stored_file.storage_path, arcname)
            if skipped_photos:
                zf.writestr(
                    _unique_arcname("Bilder-nicht-enthalten.txt", used_names),
                    "Diese Bilder sind beschädigt und lassen sich nicht ohne Standort ausliefern.\n\n"
                    + "\n".join(skipped_photos) + "\n",
                )
            if skipped_videos:
                zf.writestr(
                    _unique_arcname("Videos-nicht-enthalten.txt", used_names),
                    "Diese Videos enthalten Standortspuren und sind ohne bereinigte Fassung nicht im ZIP.\n"
                    "Einzeln in der Galerie öffnen, dann wird die Fassung ohne Standort vorbereitet.\n\n"
                    + "\n".join(skipped_videos) + "\n",
                )
    except BaseException:
        zip_path.unlink(missing_ok=True)
        raise

    slug = re.sub(r"[^a-z0-9]+", "-", (assignment.title or str(assignment_id)).lower()).strip("-")
    return release_for_stream(db, FileResponse(
        path=zip_path,
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{slug}.zip"'},
        background=BackgroundTask(zip_path.unlink, missing_ok=True),
    ))


@router.put("/submission-assignments/{assignment_id}/classification", response_model=SubmissionAssignmentRead)
def put_assignment_classification(
    assignment_id: uuid.UUID, payload: ClassificationChange, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Stufe eines Abgabe-Auftrags (K5): Abgabe-Dateien und die automatischen Alben erben sie.
    «Vertraulich» ist über Abgabebox-Link und persönliche Links nicht erreichbar. Herabstufen mit
    MFA-Sitzung, Step-up und Begründung (wie Dateien und Protokolle)."""
    require_permission(user, P.SUBMISSIONS_MANAGE)
    assignment = _get_readable_assignment_or_404(db, assignment_id, user)
    assignment = db.scalar(
        select(SubmissionAssignment).where(SubmissionAssignment.id == assignment.id).with_for_update().execution_options(populate_existing=True)
    )
    lowering = payload.classification < int(assignment.classification)
    if lowering:
        classification_change.ensure_lowering_allowed(user, action="submission_assignment.classification_lower", reason=payload.reason)
    try:
        before, after = file_classification.change_assignment(db, user, assignment, payload.classification, reason=payload.reason)
    except file_classification.ClassificationChangeError as exc:
        raise exc.http() from exc
    if before != after:
        audit.log(
            db, action=classification_change.audit_action("submission_assignment", lowering),
            actor=user, entity_type="submission_assignment", entity_id=assignment.id,
            details=classification_change.audit_details(before, after, lowering=lowering, reason=payload.reason, title=assignment.title),
            commit=False,
        )
    db.commit()
    db.refresh(assignment)
    return _reads_with_reviewers(db, user, [assignment])[0]


def _locked_assignment(db: Session, user: CurrentUser, assignment_id: uuid.UUID) -> SubmissionAssignment:
    assignment = _get_readable_assignment_or_404(db, assignment_id, user)
    locked = db.scalar(
        select(SubmissionAssignment).where(SubmissionAssignment.id == assignment.id).with_for_update().execution_options(populate_existing=True)
    )
    if locked is None:
        raise HTTPException(status_code=404, detail="Abgabe nicht gefunden")
    return locked


@router.post("/submission-assignments/{assignment_id}/publication", response_model=PublicationRead)
def publish_assignment(
    assignment_id: uuid.UUID, payload: PublicationRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Abgabe-Auftrag veröffentlichen (K9, Schnittstelle für ein späteres hocX CMS): submissions.manage
    und sharing.public; Regeln in ``services/publication.py``."""
    require_permission(user, P.SUBMISSIONS_MANAGE)
    require_permission(user, P.SHARING_PUBLIC)
    assignment = _locked_assignment(db, user, assignment_id)
    publication.publish(db, user, "submission_assignment", [assignment], reason=payload.reason)
    db.commit()
    db.refresh(assignment)
    return PublicationRead(**publication.state(assignment).__dict__)


@router.delete("/submission-assignments/{assignment_id}/publication", response_model=PublicationRead)
def withdraw_assignment(assignment_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Veröffentlichung zurückziehen (K9): leert ``published_at``; die Stufe bleibt."""
    require_permission(user, P.SUBMISSIONS_MANAGE)
    assignment = _locked_assignment(db, user, assignment_id)
    publication.withdraw(db, user, "submission_assignment", [assignment])
    db.commit()
    db.refresh(assignment)
    return PublicationRead(**publication.state(assignment).__dict__)
