"""Mitglieder über den Assistenten (hocX 1.20 I8, Entscheid E5).

- ``POST /assistant/import/members/analyze``: Tabelle (CSV/Excel, nie Bild/PDF) im Dock → Vorschlag mit Dubletten-
  Vorschau, lokal gedeutet; auf Wunsch mit KI, die höchstens das Spaltenprofil sieht (Form A). Nötig: «Assistent
  benutzen», «Personen verwalten», Organisations-Schalter, angenommener AVV. Zählt auf die Dateigrenze (10 je Stunde).
- ``POST /member-imports/preview``: dieselbe Vorschau mit geänderter Spaltenzuordnung (ohne KI, kein Assistent nötig).
- ``POST /member-imports``: «Übernehmen» - gewöhnlicher Aufruf der Person mit ihrem Recht «Personen verwalten» (Datei,
  Zuordnung, Entscheide je Zeile); Stapel, Audit ohne Personendaten. Der Assistent schreibt nie.
- ``GET /member-imports``, ``GET /member-imports/{id}/undo-preview``, ``POST /member-imports/{id}/undo``: Stapel der
  Mitglieder-Importe und «Rückgängig» (30 Tage).

Kontaktfelder (Adresse, Telefon, Geburtsdatum) nur mit ``participants.contact_details`` und zweitem Faktor der Sitzung;
ohne sie werden sie weder gezeigt noch übernommen. Die Datei wird nie gespeichert.
"""
from __future__ import annotations

import json
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.assistant import import_ai, member_import_ai, settings_service
from app.core.csv_limits import CsvTooManyRows
from app.core.db import get_db
from app.core.offload import run_coroutine_in_thread
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, require_permission
from app.schemas.member_import import (
    MemberImportAnalysis,
    MemberImportBatchRead,
    MemberImportResult,
    MemberImportUndoPreview,
    MemberImportUndoResult,
)
from app.services import member_import_batch_service, member_import_service, tabular_import
from app.services.participant_service import ParticipantService
from app.services.setup import service as setup_service

router = APIRouter()
participant_service = ParticipantService()

MAX_DECISIONS_CHARS = 200_000


def _require_members(db: Session, user: CurrentUser) -> None:
    require_permission(user, P.PARTICIPANTS_MANAGE)
    # Personendaten: erst nach angenommenem AVV (wie der Personen-Import, Einrichtung 1.11 E2)
    setup_service.ensure_dpa_accepted(db, user.current_tenant_id)


def _require_assistant(db: Session, user: CurrentUser) -> None:
    require_permission(user, P.ASSISTANT_USE)
    _require_members(db, user)
    reason = settings_service.import_reason(db, user, target="members")
    if reason is not None:
        raise HTTPException(status_code=403, detail={"code": "assistant_import_unavailable", "message": "Import nicht verfügbar",
                                                     "params": {"reason": reason}})


def _table_error(db: Session, exc: Exception) -> HTTPException:
    db.rollback()
    if isinstance(exc, CsvTooManyRows):
        return HTTPException(status_code=400, detail=exc.detail())
    if isinstance(exc, tabular_import.TabularImportError):
        return HTTPException(status_code=exc.status_code, detail=exc.detail())
    return HTTPException(status_code=400, detail={"code": "member_import_unreadable", "message": "Import failed"})


def _column_map(raw: str) -> dict[str, str] | None:
    try:
        return tabular_import.parse_column_map(raw if isinstance(raw, str) else "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "import_options_invalid", "message": "column_map"}) from exc


async def _read_table(db: Session, user: CurrentUser, file: UploadFile):  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    """Nur Tabellen (E5: Mitglieder nie aus Bildern). Liest im Kindprozess (Excel) und speichert nichts."""
    from app.services import event_image_import

    raw_bytes = await tabular_import.read_upload_limited(file, tabular_import.MAX_TABULAR_IMPORT_BYTES)
    if raw_bytes is None:
        max_mb = tabular_import.MAX_TABULAR_IMPORT_BYTES // 1024 // 1024
        raise HTTPException(status_code=413, detail={"code": "tabular_too_large", "message": "too large", "params": {"max_mb": max_mb}})
    if event_image_import.is_image_or_pdf(raw_bytes, file.filename):
        raise HTTPException(status_code=400, detail={"code": "member_import_table_only", "message": "Nur Tabellen"})
    try:
        return tabular_import.parse_tabular(raw_bytes, file.filename)
    except (CsvTooManyRows, tabular_import.TabularImportError, ValueError) as exc:
        raise _table_error(db, exc) from exc


def _preview(db: Session, user: CurrentUser, table, columns, ai: dict | None = None) -> dict:
    try:
        result = member_import_service.preview(db, user, table, columns)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail={"code": "member_import_unreadable", "message": "Import failed"}) from exc
    result["ai"] = ai
    return result


@router.post("/assistant/import/members/analyze", response_model=MemberImportAnalysis)
async def analyze_member_import(
    file: UploadFile = File(...),
    column_map: str = Form(default=""),
    ai: bool = Form(default=False),
    ai_ack: bool = Form(default=False),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return await run_coroutine_in_thread(_analyze_impl, file=file, column_map=column_map, ai=ai, ai_ack=ai_ack, db=db, user=user)


async def _analyze_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile, column_map: str, ai: bool, ai_ack: bool, db: Session, user: CurrentUser,
) -> dict:
    """Datei im Dock → Mitglieder-Vorschlag. Lokal ohne Kontingent; mit KI nur nach Bestätigung je Datei (E5 1.19)."""
    _require_assistant(db, user)
    mapping = _column_map(column_map)
    request = import_ai.Request(run=ai is True, acknowledged=ai_ack is True)
    tabular_import.prepare_import(db, user)
    if request.run and request.acknowledged and settings_service.import_ai_reason(db, user, target="members") is None:
        # Zählt auf die Grenze der KI-Deutung, ruft hocX die KI dann doch nicht, auf die Dateigrenze (count_file)
        request.file_limit_pending = True
    else:
        enforce_rate_limit(f"{import_ai.FILE_LIMIT_KEY}:{user.user_id}", limit=import_ai.FILES_PER_HOUR, period_seconds=3600,
                           fail_open=True)
    try:
        table = await _read_table(db, user, file)
        columns = member_import_service.resolve_columns(table.headers, column_map=mapping)
        ai_info = None
        if mapping is None:
            columns, ai_info = member_import_ai.augment(db, user, table, columns, request)
    finally:
        import_ai.count_file(user, request)
    return _preview(db, user, table, columns, ai_info)


@router.post("/member-imports/preview", response_model=MemberImportAnalysis)
async def preview_member_import(
    file: UploadFile = File(...),
    column_map: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return await run_coroutine_in_thread(_preview_impl, file=file, column_map=column_map, db=db, user=user)


async def _preview_impl(file: UploadFile, column_map: str, db: Session, user: CurrentUser) -> dict:  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    """Vorschau mit geänderter Zuordnung (ohne KI). Schreibt nichts."""
    _require_members(db, user)
    mapping = _column_map(column_map)
    tabular_import.prepare_import(db, user)
    table = await _read_table(db, user, file)
    return _preview(db, user, table, member_import_service.resolve_columns(table.headers, column_map=mapping))


@router.post("/member-imports", response_model=MemberImportResult)
async def apply_member_import(
    file: UploadFile = File(...),
    column_map: str = Form(default=""),
    decisions: str = Form(default="{}"),
    source: str = Form(default="assistant"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return await run_coroutine_in_thread(_apply_impl, file=file, column_map=column_map, decisions=decisions, source=source, db=db, user=user)


async def _apply_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile, column_map: str, decisions: str, source: str, db: Session, user: CurrentUser,
) -> dict:
    """«Übernehmen»: hocX plant jede Zeile erneut und führt nur Entscheide aus, die es selbst anbietet."""
    _require_members(db, user)
    if source not in member_import_service.SOURCES:
        raise HTTPException(status_code=400, detail={"code": "import_options_invalid", "message": "source"})
    mapping = _column_map(column_map)
    if not isinstance(decisions, str) or len(decisions) > MAX_DECISIONS_CHARS:
        raise HTTPException(status_code=400, detail={"code": "import_options_invalid", "message": "decisions"})
    try:
        parsed = member_import_service.parse_decisions(json.loads(decisions or "{}"))
    except (ValueError, member_import_service.DecisionError) as exc:
        raise HTTPException(status_code=400, detail={"code": "import_options_invalid", "message": "decisions"}) from exc
    tabular_import.prepare_import(db, user)
    table = await _read_table(db, user, file)
    columns = member_import_service.resolve_columns(table.headers, column_map=mapping)
    try:
        result = member_import_service.apply(db, participant_service, user, table, columns, parsed, source=source)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail={"code": "member_import_failed", "message": "Import failed"}) from exc
    return {
        "batch_id": result.batch.public_id if result.batch is not None and (result.created or result.updated) else None,
        "created_count": len(result.created),
        "created": [{"id": person.public_id, "display_name": person.display_name} for person in result.created[:5]],
        "updated_count": result.updated, "unchanged_count": result.unchanged, "skipped_count": result.skipped,
        "errors": result.errors, "managed_fields_skipped": sorted(result.managed_skipped),
    }


@router.get("/member-imports", response_model=list[MemberImportBatchRead])
def list_member_imports(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.PARTICIPANTS_MANAGE)
    return member_import_batch_service.list_batches(db, user)


def _batch_or_404(db: Session, user: CurrentUser, batch_id: uuid.UUID):
    batch = member_import_batch_service.get_batch(db, user, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Import not found")
    return batch


@router.get("/member-imports/{batch_id}/undo-preview", response_model=MemberImportUndoPreview)
def preview_member_import_undo(batch_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.PARTICIPANTS_MANAGE)
    tabular_import.prepare_import(db, user)
    batch = _batch_or_404(db, user, batch_id)
    try:
        return member_import_batch_service.undo_preview(db, user, batch)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Import could not be checked") from exc


@router.post("/member-imports/{batch_id}/undo", response_model=MemberImportUndoResult)
def undo_member_import(batch_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.PARTICIPANTS_MANAGE)
    _batch_or_404(db, user, batch_id)
    try:
        return member_import_batch_service.undo(db, user, batch_id)
    except LookupError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail="Import not found") from exc
    except member_import_batch_service.BatchUndoRefused as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.code}) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Import could not be undone") from exc
