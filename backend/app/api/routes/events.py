import json
from datetime import date
import uuid
from typing import Literal

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy import func, select, update

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field, field_validator

from app.core.csv_limits import CsvTooManyRows
from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, permission_denied, require_permission
from app.schemas.base import MAX_QUERY_OFFSET, reject_nul_characters
from app.schemas.event import (
    EVENT_TAG_MAX_LENGTH, EventCreate, EventFreeImportAnalysis, EventImportPreview, EventImportResult, EventOriginRead, EventRead, EventUpdate,
    ImportBatchRead, ImportBatchUndoPreview, ImportBatchUndoResult,
)
from app.core.csv_limits import MAX_CSV_IMPORT_ROWS
from app.services import event_free_import, event_image_import, event_import_batch_service
from app.services.event_import_review import EventImportOptions, ImportSelectionError
from app.schemas.participant import ParticipantNameRead
from app.services.block_config_shape import bigint_digits
from app.services import public_id_service, tabular_import
from app.services.tabular_import import TabularImportError
from app.services.event_service import EventHasProtocolError, EventService, ManagedFieldsError, StaleEventVersionError
from app.services.field_conflicts import raise_on_conflict
from app.services.submission_service import SubmissionService
from app.services import event_sources
from app.services.event_visibility import event_read_scope, mail_shows_details
from app.services import classification_change, file_classification, publication
from app.schemas.classification import PublicationRead, PublicationRequest
from app.schemas.files import ClassificationChange
from app.services.audit_service import AuditService
from app.services import photo_event_link_service
from app.services.task_package_service import sync_packages_after_change
from app.models.entities import Event, Participant, ProjectBudget, SubmissionAssignment, TaskPackage, TaskPackageItem, Template
from app.core.offload import run_coroutine_in_thread

router = APIRouter()
service = EventService()


def _readable_event_or_404(db: Session, user: CurrentUser, event_id: uuid.UUID) -> Event:
    """Termin im eigenen Mandanten, den die Person sieht (EventReadScope, K6) - sonst 404 wie
    unbekannt (kein Orakel). Schreibwege prüfen zusätzlich ihr Recht."""
    current = public_id_service.get_by_public_id(db, Event, event_id, tenant_id=user.current_tenant_id)
    if current is None or not event_read_scope(user).can_read(current):
        raise HTTPException(status_code=404, detail="Event not found")
    return current
submission_service = SubmissionService()
audit = AuditService()


@router.get("/events", response_model=list[EventRead])
def list_events(
    skip: int = Query(default=0, ge=0, le=MAX_QUERY_OFFSET),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_READ)
    rows = service.list_events(db, scope=event_read_scope(user), skip=skip, limit=limit)
    # Teilnehmer-public_ids aller Zeilen mit einer Abfrage vorladen statt bis zu 6 je Termin (N+1).
    EventRead.prime_public_ids(db, rows)
    # Herkunft (OpenHolidays) mit einer Abfrage statt je Termin
    event_sources.prime(db, rows)
    return rows


# Personenfelder eines Termins (Organisation, Leitung, Teilnehmende, Spezialfelder)
_EVENT_PERSON_FIELDS = ("organizer_ids", "leadership_ids", "participant_ids", "spezial1_ids", "spezial2_ids", "spezial3_ids")


@router.get("/events/people", response_model=list[ParticipantNameRead])
def list_event_people(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Namen der Personen, die in Terminen des eigenen Mandanten eingetragen sind (1.12.2, A-5).
    Wer Termine lesen darf (meetings.read), sieht, wer eingetragen ist - ohne participants.read nur
    den Namen (keine Kontaktdaten). Vorher zeigte die Terminansicht «2» neben «Niemand ausgewählt»."""
    require_permission(user, P.MEETINGS_READ)
    columns = [getattr(Event, field) for field in _EVENT_PERSON_FIELDS]
    ids: set[int] = set()
    # Nur aus Terminen, die die Person sieht (K6: vertrauliche nur mit Clearance)
    for row in db.execute(select(*columns).where(event_read_scope(user).clause())).all():
        for values in row:
            # Nur ASCII-Ziffern in BIGINT-Länge: «²» oder sehr lange Zahlen liessen int() scheitern (500)
            parsed = (value if isinstance(value, int) else bigint_digits(str(value)) for value in (values or []))
            ids.update(number for number in parsed if number is not None)
    if not ids:
        return []
    people = db.scalars(
        select(Participant)
        .where(Participant.tenant_id == user.current_tenant_id, Participant.id.in_(ids))
        .order_by(Participant.display_name.asc(), Participant.id.asc())
    ).all()
    return [
        ParticipantNameRead(id=person.public_id, display_name=person.display_name, first_name=person.first_name, last_name=person.last_name)
        for person in people
    ]


@router.post("/events", response_model=EventRead, status_code=status.HTTP_201_CREATED)
def create_event(
    payload: EventCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    try:
        created = service.create_event(db, payload, tenant_id=user.current_tenant_id, commit=False)
        # 1.17: Anlegen im Audit (vorher nur Löschen/Stufe); Protokoll-Blöcke mit source protocol_block
        audit.log(db, action="event.created", actor=user, entity_type="event", entity_id=created.id, details={"source": "calendar"}, commit=False)
        db.commit()
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Event could not be created") from exc
    db.refresh(created)
    submission_service.sync_todos_for_event(db, created)
    photo_event_link_service.sync_photos_for_event(db, created)
    sync_packages_after_change(db, tenant_id=user.current_tenant_id, event_tag=created.tag)
    return created


def _parse_column_map(column_map: str) -> dict[str, str] | None:
    if not column_map:
        return None
    try:
        parsed = json.loads(column_map)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="column_map ist kein gültiges JSON") from exc
    if not isinstance(parsed, dict):
        raise HTTPException(status_code=400, detail="column_map muss ein Objekt sein")
    return {str(key): str(value) for key, value in parsed.items()}


async def _read_event_import(db: Session, user: CurrentUser, file: UploadFile) -> bytes:  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    """Termin-Import aus CSV oder XLSX (Magic-Bytes entscheiden, tabular_import.py), höchstens 5 MB."""
    tabular_import.prepare_import(db, user)
    raw_bytes = await tabular_import.read_upload_limited(file, tabular_import.MAX_TABULAR_IMPORT_BYTES)
    if raw_bytes is None:
        max_mb = tabular_import.MAX_TABULAR_IMPORT_BYTES // 1024 // 1024
        raise HTTPException(
            status_code=413,
            detail={"code": "tabular_too_large", "message": f"Datei zu gross. Maximum {max_mb} MB", "params": {"max_mb": max_mb}},
        )
    return raw_bytes


def _parse_import_options(options: str) -> EventImportOptions | None:
    """Form-Feld ``options`` (JSON, EventImportOptions): Auswahl und Entscheidungen beim Übernehmen."""
    if not options:
        return None
    if len(options) > 200_000:
        raise HTTPException(status_code=400, detail={"code": "import_options_invalid", "message": "options ist zu lang"})
    try:
        return EventImportOptions.model_validate_json(options)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "import_options_invalid", "message": "options ist ungültig"}) from exc


def _import_result(created) -> EventImportResult:
    return EventImportResult(
        batch_id=created.batch_public_id,
        created_count=len(created),
        skipped_count=created.skipped_count,
        skipped_duplicate_rows=created.skipped_duplicate_rows,
        events=list(created),
    )


def _import_scope(user: CurrentUser, column_map: str | dict | None) -> dict:
    """Mandant, Zuordnung und Personenrecht eines Imports: Personen (Name/E-Mail) ordnet der Import
    nur zu, wer Personen auswählen darf (participants.read, wie im Termin-Dialog)."""
    return {
        "tenant_id": user.current_tenant_id,
        "column_map": column_map if isinstance(column_map, dict) or column_map is None else _parse_column_map(column_map),
        "people_allowed": user.can(P.PARTICIPANTS_READ),
        # E-Mail-Adressen als Suchschlüssel nur mit Kontaktrecht (wie die Suche)
        "contacts_allowed": user.can(P.PARTICIPANTS_CONTACTS),
    }


def _import_format_context(db: Session, user: CurrentUser) -> tuple[dict[str, str], object, dict[str, str], int]:
    from app.documents.strings import strings_for
    from app.models import Tenant
    from app.schemas.event_field_config import EventFieldConfig
    from app.services import event_table_format
    from app.services.event_service import swiss_today

    strings = strings_for(user.preferred_language)
    field_config = EventFieldConfig.from_stored(db.scalar(select(Tenant.event_field_config_json).where(Tenant.id == user.current_tenant_id)))
    org = event_table_format.org_examples(db, user.current_tenant_id, people_allowed=user.can(P.PARTICIPANTS_READ))
    return strings, field_config, org, swiss_today().year + 1


class ImportFormatColumn(BaseModel):
    field: str
    header: str
    # Format-Art (Frontend importFormat.kinds.<format>): text, markdown, date, time, count, bool, people, tag
    format: str
    required: bool


class ImportFormatRead(BaseModel):
    """Beispiel des Importformats (generisch, auch für andere Tabellen-Importe gedacht)."""

    columns: list[ImportFormatColumn]
    rows: list[list[str]]


@router.get("/events/import-format", response_model=ImportFormatRead)
def get_event_import_format(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Spalten und Beispielzeilen des Termin-Imports aus derselben Definition wie Import und Export
    (event_table_format.py), Beispielwerte aus der eigenen Organisation (Tag, Standort, Personenname
    nur mit participants.read), sonst neutrale Platzhalter."""
    require_permission(user, P.MEETINGS_EDIT)
    from app.services import event_table_format

    strings, field_config, org, year = _import_format_context(db, user)
    return ImportFormatRead(
        columns=[ImportFormatColumn(**column) for column in event_table_format.column_spec(strings, field_config)],
        rows=event_table_format.example_rows(strings, field_config, year=year, org=org, person=True),
    )


@router.get("/events/import-template")
def download_event_import_template(
    format: Literal["csv", "xlsx"] = Query(default="csv"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Beispieldatei für den Termin-Import: alle Spalten (Sprache der Person, eigene Namen der
    Spezialfelder) und zwei Beispielzeilen - dasselbe Format wie der CSV/Excel-Export der Termine.
    Tag und Standort aus der eigenen Organisation, keine Personennamen, daher unverschlüsselt."""
    require_permission(user, P.MEETINGS_EDIT)
    from app.documents import exports as extra_formats
    from app.services import event_table_format

    strings, field_config, org, year = _import_format_context(db, user)
    org = {key: value for key, value in org.items() if key != "person"}
    tables = [(strings.get("eventImport.sheet", "Termine"), event_table_format.template_rows(strings, field_config, year=year, org=org))]
    filename = strings.get("eventImport.templateFile", "termine-importvorlage")
    if format == "xlsx":
        content = extra_formats.to_xlsx(tables)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        content = extra_formats.to_csv(tables)
        media_type = "text/csv; charset=utf-8"
    safe_name = "".join(char for char in filename if char.isascii() and (char.isalnum() or char in "-_")) or "events-import-template"
    return Response(content=content, media_type=media_type, headers={"Content-Disposition": f'attachment; filename="{safe_name}.{format}"', "Cache-Control": "no-store"})


@router.post("/events/import-csv/preview", response_model=EventImportPreview)
async def preview_events_csv(
    file: UploadFile = File(...),
    column_map: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    # Ganze Verarbeitung im Worker-Thread (Concurrency-Audit CONC-001): sie mischt synchrone
    # DB-Zugriffe mit awaits und blockierte sonst den Event-Loop des ganzen Workers.
    return await run_coroutine_in_thread(_preview_events_csv_impl, file=file, column_map=column_map, db=db, user=user)


async def _preview_events_csv_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile = File(...),
    column_map: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    try:
        raw_bytes = await _read_event_import(db, user, file)
        scope = event_read_scope(user)
        if tabular_import.detect_format(raw_bytes, file.filename) == "xlsx":
            return service.preview_table(db, tabular_import.parse_xlsx(raw_bytes), scope=scope, **_import_scope(user, column_map))
        content = raw_bytes.decode("utf-8-sig")
        return service.preview_csv(db, content, scope=scope, **_import_scope(user, column_map))
    except CsvTooManyRows as exc:
        raise HTTPException(status_code=400, detail=exc.detail()) from exc
    except TabularImportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc) if isinstance(exc, ValueError) else "CSV preview failed") from exc


@router.post("/events/import-csv", response_model=EventImportResult, status_code=status.HTTP_201_CREATED)
async def import_events_csv(
    file: UploadFile = File(...),
    column_map: str = Form(default=""),
    options: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    # Ganze Verarbeitung im Worker-Thread (Concurrency-Audit CONC-001): sie mischt synchrone
    # DB-Zugriffe mit awaits und blockierte sonst den Event-Loop des ganzen Workers.
    return await run_coroutine_in_thread(_import_events_csv_impl, file=file, column_map=column_map, options=options, db=db, user=user)


async def _import_events_csv_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile = File(...),
    column_map: str = Form(default=""),
    options: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Import aus der Datei. Mit ``options`` (1.19 I1) nur die gewählten Zeilen (E8), Entscheidungen zu neuen
    Tags (E10) und erneute Dublettenprüfung; immer mit Stapel (Rückgängig 30 Tage) und Audit ``event.imported``."""
    require_permission(user, P.MEETINGS_EDIT)
    # Direkter Aufruf (Tests) ohne Form-Auflösung: Standardwert ist kein Text
    parsed_options = _parse_import_options(options if isinstance(options, str) else "")
    try:
        raw_bytes = await _read_event_import(db, user, file)
        if tabular_import.detect_format(raw_bytes, file.filename) == "xlsx":
            table = tabular_import.parse_xlsx(raw_bytes)
            created = service.import_table(
                db, table, user=user, options=parsed_options, source="file", file_format="xlsx", **_import_scope(user, column_map),
            )
        else:
            content = raw_bytes.decode("utf-8-sig")
            created = service.import_csv(
                db, content, user=user, options=parsed_options, source="file", file_format="csv", **_import_scope(user, column_map),
            )
    except CsvTooManyRows as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=exc.detail()) from exc
    except TabularImportError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    except ImportSelectionError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=exc.detail()) from exc
    except (SQLAlchemyError, UnicodeDecodeError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc) if isinstance(exc, ValueError) else "CSV import failed") from exc
    _after_import(db, user, created)
    return _import_result(created)


def _after_import(db: Session, user: CurrentUser, created) -> None:
    for event in created:
        photo_event_link_service.sync_photos_for_event(db, event)
    if created:
        submission_service.sync_todos_for_tenant(db, tenant_id=user.current_tenant_id)
    tags = sorted({event.tag for event in created if event.tag})
    if tags:
        sync_packages_after_change(db, tenant_id=user.current_tenant_id, event_tags=tags)
    event_sources.prime(db, created)


# ── Import aus geprüften Zeilen (1.19 I1): eingefügter Text, freie Tabellen, Assistent ──────────

_MAX_ROWS_HEADER_CHARS = 200
_MAX_ROWS_TOTAL_CHARS = tabular_import.MAX_TOTAL_CHARS


class EventImportRowsRequest(BaseModel):
    """Zeilen als Daten statt als Datei: die Vorschau (oder später der Assistent) hat sie gelesen und
    gedeutet; der Server prüft sie wie eine Datei (gleiche Pflichtfelder, Daten, Personen, Dubletten).
    ``source`` sagt nur, woher die Zeilen kommen (Audit, Stapel), es gibt kein zusätzliches Recht."""

    headers: list[str] = Field(min_length=1, max_length=tabular_import.MAX_COLUMNS)
    rows: list[list[str]] = Field(max_length=MAX_CSV_IMPORT_ROWS)
    column_map: dict[str, str] | None = Field(default=None, max_length=tabular_import.MAX_COLUMNS)
    options: EventImportOptions | None = None
    # «assistant»: Vorschlag aus dem Assistent-Dock (I4); dasselbe Recht, nur die Herkunft im Stapel
    source: Literal["text", "file", "image", "assistant"] = "text"

    @field_validator("headers")
    @classmethod
    def _headers(cls, value: list[str]) -> list[str]:
        for header in value:
            reject_nul_characters(header)
            if len(header) > _MAX_ROWS_HEADER_CHARS:
                raise ValueError("header too long")
        return value

    @field_validator("rows")
    @classmethod
    def _rows(cls, value: list[list[str]]) -> list[list[str]]:
        total = 0
        for row in value:
            if len(row) > tabular_import.MAX_COLUMNS:
                raise ValueError("too many cells")
            for cell in row:
                reject_nul_characters(cell)
                if len(cell) > tabular_import.MAX_CELL_CHARS:
                    raise ValueError("cell too long")
                total += len(cell)
        if total > _MAX_ROWS_TOTAL_CHARS:
            raise ValueError("rows too large")
        return value


def _rows_table(payload: EventImportRowsRequest) -> tabular_import.TabularData:
    return tabular_import.TabularData(format="csv", headers=list(payload.headers), rows=[list(row) for row in payload.rows], header_row=1)


@router.post("/events/import-rows/preview", response_model=EventImportPreview)
def preview_events_rows(payload: EventImportRowsRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_EDIT)
    # Rate-Limit je Konto wie beim Datei-Import (Security-Review I1)
    tabular_import.prepare_import(db, user)
    try:
        return service.preview_table(db, _rows_table(payload), scope=event_read_scope(user), **_import_scope(user, payload.column_map))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/events/import-rows", response_model=EventImportResult, status_code=status.HTTP_201_CREATED)
def import_events_rows(payload: EventImportRowsRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_EDIT)
    if payload.options is None or payload.options.selected_rows is None:
        # Zeilen als Daten nur mit ausdrücklicher Auswahl (E8): nichts wird still mitgenommen
        raise HTTPException(status_code=400, detail={"code": "import_selection_required", "message": "selected_rows fehlt"})
    source = payload.source
    if source == "assistant":
        # Herkunft im Stapel/Audit nur, wenn der Import über den Assistenten für die Person möglich ist (I6-Review);
        # sonst zählt es als eingefügter Text - kein zusätzliches Recht in beide Richtungen
        from app.assistant import settings_service

        if not user.can(P.ASSISTANT_USE) or settings_service.import_reason(db, user) is not None:
            source = "text"
    tabular_import.prepare_import(db, user)
    try:
        created = service.import_table(
            db, _rows_table(payload), user=user, options=payload.options, source=source, file_format="rows",
            **_import_scope(user, payload.column_map),
        )
    except ImportSelectionError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=exc.detail()) from exc
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc) if isinstance(exc, ValueError) else "Import failed") from exc
    _after_import(db, user, created)
    return _import_result(created)


# ── Freie Listen deuten (1.19 I2): Excel/CSV ohne hocX-Format und eingefügter Text, nur lokal ──────


class EventFreeImportSeriesAnswer(BaseModel):
    start: date | None = None
    end: date | None = None

    @field_validator("start", "end")
    @classmethod
    def _range(cls, value: date | None) -> date | None:
        if value is not None and not (date(1990, 1, 1) <= value <= date(2100, 12, 31)):
            raise ValueError("date out of range")
        return value


class EventFreeImportAnswers(BaseModel):
    """Antworten auf Rückfragen der Deutung (Jahr, Beginn/Ende einer Wiederholung), zustandslos."""

    year: int | None = Field(default=None, ge=1990, le=2100)
    series: dict[str, EventFreeImportSeriesAnswer] = Field(default_factory=dict, max_length=200)

    @field_validator("series")
    @classmethod
    def _series_keys(cls, value: dict) -> dict:
        for key in value:
            if len(key) > 20:
                raise ValueError("series id too long")
        return value

    def as_answers(self):
        from app.services.event_free_import import Answers

        return Answers(year=self.year, series={key: (item.start, item.end) for key, item in self.series.items()})


class EventFreeImportTextRequest(BaseModel):
    text: str = Field(min_length=1, max_length=event_free_import.MAX_TEXT_CHARS)
    answers: EventFreeImportAnswers = Field(default_factory=EventFreeImportAnswers)

    @field_validator("text")
    @classmethod
    def _text(cls, value: str) -> str:
        reject_nul_characters(value)
        return value


def _parse_answers(raw: str) -> EventFreeImportAnswers:
    if not raw:
        return EventFreeImportAnswers()
    if len(raw) > 50_000:
        raise HTTPException(status_code=400, detail={"code": "import_options_invalid", "message": "answers ist zu lang"})
    try:
        return EventFreeImportAnswers.model_validate_json(raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "import_options_invalid", "message": "answers ist ungültig"}) from exc


def _free_analysis(db: Session, user: CurrentUser, grid: list[list[str]], *, source: str, filename: str | None, answers: EventFreeImportAnswers) -> dict:
    try:
        return event_free_import.analyze(
            db, user, grid, source=source, filename=filename, answers=answers.as_answers(), **_import_scope(user, None),
        )
    except ValueError as exc:
        code = str(exc) if str(exc) in event_free_import.ERROR_CODES else "free_import_unreadable"
        raise HTTPException(status_code=400, detail={"code": code, "message": code}) from exc


@router.post("/events/import-free/analyze-text", response_model=EventFreeImportAnalysis)
def analyze_free_events_text(payload: EventFreeImportTextRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eingefügten Text (E13) zu einem Terminvorschlag deuten. Nichts wird gespeichert oder angelegt."""
    require_permission(user, P.MEETINGS_EDIT)
    tabular_import.prepare_import(db, user)
    try:
        grid = event_free_import.grid_from_text(payload.text)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": f"free_import_{exc}", "message": str(exc)}) from exc
    return _free_analysis(db, user, grid, source="text", filename=None, answers=payload.answers)


@router.post("/events/import-free/analyze-file", response_model=EventFreeImportAnalysis)
async def analyze_free_events_file(
    file: UploadFile = File(...),
    answers: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return await run_coroutine_in_thread(_analyze_free_events_file_impl, file=file, answers=answers, db=db, user=user)


async def _analyze_free_events_file_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile = File(...),
    answers: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Excel/CSV/Text-Datei ohne hocX-Format deuten: Excel nur im abgeschotteten Kindprozess
    (tabular_import, Magic-Bytes, 5 MB, 2000 Zeilen, 50 Spalten). Die Datei wird nicht gespeichert."""
    require_permission(user, P.MEETINGS_EDIT)
    parsed_answers = _parse_answers(answers if isinstance(answers, str) else "")
    try:
        raw_bytes = await _read_event_import(db, user, file)
        grid = tabular_import.parse_grid(raw_bytes, file.filename)
    except CsvTooManyRows as exc:
        raise HTTPException(status_code=400, detail=exc.detail()) from exc
    except TabularImportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    return _free_analysis(db, user, grid, source="file", filename=file.filename, answers=parsed_answers)


# Bild/PDF (1.19 I3): Texterkennung ist teuer - eigene Grenze je Person zusätzlich zum Tabellen-Limit
IMAGE_RATE_LIMIT = 10
IMAGE_RATE_PERIOD_SECONDS = 3600


@router.post("/events/import-free/analyze-image", response_model=EventFreeImportAnalysis)
async def analyze_free_events_image(
    file: UploadFile = File(...),
    answers: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return await run_coroutine_in_thread(_analyze_free_events_image_impl, file=file, answers=answers, db=db, user=user)


async def _analyze_free_events_image_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    file: UploadFile = File(...),
    answers: str = Form(default=""),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Foto oder PDF einer Terminliste lokal lesen (Tesseract mit Wortpositionen, abgeschottete Kindprozesse,
    Landlock fail-closed), daraus Zeilen/Spalten und die freie Deutung (I2). Höchstens 15 MB, PDF bis 3 Seiten,
    10 Bilder je Stunde und Person. Nichts wird gespeichert, keine KI."""
    from app.core.rate_limit import enforce_rate_limit

    require_permission(user, P.MEETINGS_EDIT)
    parsed_answers = _parse_answers(answers if isinstance(answers, str) else "")
    tabular_import.prepare_import(db, user)
    raw_bytes = await tabular_import.read_upload_limited(file, event_image_import.MAX_IMAGE_BYTES)
    if raw_bytes is None:
        max_mb = event_image_import.MAX_IMAGE_BYTES // 1024 // 1024
        raise HTTPException(status_code=413, detail={"code": "free_import_image_too_large", "message": "too large", "params": {"max_mb": max_mb}})
    enforce_rate_limit(f"event-image-import:{user.user_id}", limit=IMAGE_RATE_LIMIT, period_seconds=IMAGE_RATE_PERIOD_SECONDS, fail_open=True)
    try:
        reading = event_image_import.read(raw_bytes, file.filename)
    except event_image_import.ImageImportError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    uncertain = {index + 1 for index in reading.layout.low_confidence_rows()}
    try:
        return event_free_import.analyze(
            db, user, reading.layout.grid, source="image", filename=file.filename, answers=parsed_answers.as_answers(),
            uncertain_source_rows=uncertain, reading=reading.summary(), **_import_scope(user, None),
        )
    except ValueError as exc:
        code = str(exc) if str(exc) in event_free_import.ERROR_CODES else "free_import_unreadable"
        raise HTTPException(status_code=400, detail={"code": code, "message": code}) from exc


# ── Import-Stapel: Übersicht und Rückgängig (1.19 I1, E7) ───────────────────────────────────

@router.get("/events/import-batches", response_model=list[ImportBatchRead])
def list_event_import_batches(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_EDIT)
    return event_import_batch_service.list_batches(db, user)


def _batch_or_404(db: Session, user: CurrentUser, batch_id: uuid.UUID):
    batch = event_import_batch_service.get_batch(db, user, batch_id)
    if batch is None:
        raise HTTPException(status_code=404, detail="Import not found")
    return batch


@router.get("/events/import-batches/{batch_id}/undo-preview", response_model=ImportBatchUndoPreview)
def preview_event_import_undo(batch_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_EDIT)
    tabular_import.prepare_import(db, user)
    batch = _batch_or_404(db, user, batch_id)
    try:
        return event_import_batch_service.undo_preview(db, user, batch)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Import could not be checked") from exc


@router.post("/events/import-batches/{batch_id}/undo", response_model=ImportBatchUndoResult)
def undo_event_import(batch_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_EDIT)
    _batch_or_404(db, user, batch_id)
    try:
        result = event_import_batch_service.undo(db, user, batch_id)
    except LookupError as exc:
        db.rollback()
        raise HTTPException(status_code=404, detail="Import not found") from exc
    except event_import_batch_service.BatchUndoRefused as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": exc.code}) from None
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Import could not be undone") from exc
    if result["deleted_count"]:
        submission_service.sync_todos_for_tenant(db, tenant_id=user.current_tenant_id)
        if result["tags"]:
            sync_packages_after_change(db, tenant_id=user.current_tenant_id, event_tags=result["tags"])
    return {key: value for key, value in result.items() if key != "tags"}


# Felder, die patch_event mit ``expected`` feldgenau prüft (Collaboration 1.7)
_CONFLICT_CHECKED_FIELDS = (
    "event_date", "event_end_date", "tag", "title", "description", "participant_count", "is_cancelled",
    "location", "spezial_text1", "spezial_text2", "spezial_text3",
    "start_time", "end_time", "spezial_time1", "spezial_time2", "program",
    "spezial_count1", "spezial_count2", "spezial_count3",
)


@router.patch("/events/{event_id}", response_model=EventRead)
def patch_event(
    event_id: uuid.UUID,
    payload: EventUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    current = _readable_event_or_404(db, user, event_id)
    if payload.expected is not None:
        # Collaboration 1.7: feldgenau statt «last write wins» (field_conflicts.py), unter Zeilensperre
        # bis zum Commit. Nur einfache Felder; Rollenlisten führt role_ids_base zusammen.
        current = db.scalar(select(Event).where(Event.id == current.id).with_for_update().execution_options(populate_existing=True))
        if current is None:
            raise HTTPException(status_code=404, detail="Event not found")
        raise_on_conflict(
            jsonable_encoder({field: getattr(current, field) for field in _CONFLICT_CHECKED_FIELDS}),
            payload.expected,
            jsonable_encoder(payload.model_dump(exclude_unset=True, include=set(_CONFLICT_CHECKED_FIELDS))),
        )
    previous_tag = current.tag
    package_todo_changes: list[dict] = []
    try:
        updated = service.update_event(db, current.id, payload, package_todo_changes=package_todo_changes)
    except ManagedFieldsError as exc:
        # Kuratiert: Felder mit Datenhoheit hitobito («Verwaltet über hitobito»); geprüft vor
        # jedem Schreiben, das Ende der Anfrage gibt die Zeilensperre frei
        raise HTTPException(status_code=409, detail={"code": "managed_by_hitobito", "fields": exc.fields}) from None
    except StaleEventVersionError as exc:
        # Kuratiert (E12): Termin inzwischen geändert, ganze Rollenliste würde fremde Änderungen
        # überschreiben. Erwartet, kein Eintrag im Fehlerprotokoll.
        db.rollback()
        raise HTTPException(
            status_code=409,
            detail={"code": "stale_version", "message": "Der Termin wurde inzwischen geändert. Bitte neu laden.", "lock_version": exc.current_lock_version},
        ) from None
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Event could not be updated") from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Event not found")
    for change in package_todo_changes:
        # Absage/Wiederaktivieren des Termins hat eine Paket-Instanz ab- bzw. wieder aufgebrochen
        audit.log(
            db, action="todo.status_changed", actor=user, entity_type="protocol_todo", entity_id=change["todo_id"],
            details={
                "from_status_id": change["from_status_id"], "to_status_id": change["to_status_id"],
                "reason": "event_cancelled" if updated.is_cancelled else "event_reactivated", "event_id": updated.id,
            },
        )
    submission_service.sync_todos_for_event(db, updated)
    photo_event_link_service.sync_photos_for_event(db, updated)
    # Bei einem Tag-Wechsel verlieren Pakete zum bisherigen Tag den Termin - beide Tags sofort
    # nachführen (ein Aufruf: ein Paket mit beiden Tags wird nur einmal abgeglichen).
    sync_packages_after_change(db, tenant_id=user.current_tenant_id, event_tags=[updated.tag, previous_tag])
    return updated


class EventDeleteImpact(BaseModel):
    submission_count: int
    file_count: int


@router.get("/events/{event_id}/origin", response_model=EventOriginRead)
def get_event_origin(event_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Herkunft eines Termins (1.17): «Angelegt in Protokoll …». Termin wie überall nur, wenn die
    Person ihn sieht (K6, sonst 404); Titel und Link des Protokolls nur, wenn sie das Protokoll lesen
    darf - sonst nur «in einem Protokoll» (kein Titel eines vertraulichen Protokolls)."""
    require_permission(user, P.MEETINGS_READ)
    current = _readable_event_or_404(db, user, event_id)
    if current.origin_protocol_id is None:
        return EventOriginRead(from_protocol=False)
    from app.models import Protocol
    from app.services.access_service import AccessService

    if not AccessService().can_read_protocol(db, user, current.origin_protocol_id):
        return EventOriginRead(from_protocol=True)
    protocol = db.scalar(select(Protocol).where(Protocol.id == current.origin_protocol_id, Protocol.tenant_id == user.current_tenant_id))
    if protocol is None:
        return EventOriginRead(from_protocol=True)
    return EventOriginRead(
        from_protocol=True, protocol_id=protocol.public_id, title=protocol.title or protocol.protocol_number,
        protocol_date=protocol.protocol_date,
    )


@router.get("/events/{event_id}/delete-impact", response_model=EventDeleteImpact)
def event_delete_impact(
    event_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Für den Löschdialog: wie viele Abgabe-Einreichungen und Dateien mitgelöscht würden."""
    require_permission(user, P.MEETINGS_EDIT)
    current = _readable_event_or_404(db, user, event_id)
    return service.delete_impact(db, current.id)


@router.delete("/events/{event_id}", response_model=dict[str, str])
def delete_event(
    event_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    current = _readable_event_or_404(db, user, event_id)
    if P.SUBMISSIONS_MANAGE not in user.permissions and service.delete_impact(db, current.id)["submission_count"]:
        # Die Einreichungen (und ihre Dateien) des Termins fallen mit weg. Löschen von Abgabe-Daten
        # verlangt sonst submissions.manage (DELETE /submission-uploads) - eine eigene Rolle mit nur
        # meetings.edit darf sie nicht über den Termin mitlöschen. Bewusst ohne Feature-Prüfung
        # (nicht user.can): nach einem Abgabebox-Downgrade bleibt der Termin löschbar.
        raise permission_denied()
    if P.FINANCES_MANAGE not in user.permissions and db.scalar(
        select(ProjectBudget.id).where(ProjectBudget.event_id == current.id).limit(1)
    ) is not None:
        # Das Projekt-/Lagerbudget des Termins fällt per Kaskade mit weg (Finanzdaten): Löschen
        # verlangt sonst finances.manage; bewusst ohne Feature-Prüfung wie bei den Einreichungen.
        raise permission_denied()
    deleted_tag = current.tag
    deleted_internal_id = current.id
    try:
        deleted = service.delete_event(db, current.id)
    except EventHasProtocolError:
        # Kuratiert (1.16, Q4): Termin trägt ein Protokoll - erst das Protokoll löschen
        raise HTTPException(
            status_code=409, detail={"code": "event_has_protocol", "message": "Der Termin gehört zu einem Protokoll."},
        ) from None
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Event could not be deleted") from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Event not found")
    # Audit S10, 2026-08-16 - see the identical fix in participants.py.
    audit.log(db, action="event.deleted", actor=user, entity_type="event", entity_id=deleted_internal_id)
    # Offene Abgabe-Pendenzen des gelöschten Termins fallen weg
    submission_service.sync_todos_for_tenant(db, tenant_id=user.current_tenant_id)
    if deleted_tag:
        sync_packages_after_change(db, tenant_id=user.current_tenant_id, event_tag=deleted_tag)
    return {"message": "Event deleted"}


@router.put("/events/{event_id}/classification", response_model=EventRead)
def put_event_classification(
    event_id: uuid.UUID, payload: ClassificationChange, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Stufe eines Termins (K6): «intern» oder «vertraulich». Vertrauliche Termine sehen nur Rollen
    bis «vertraulich» (mit MFA); Kalender-Abo und CalDAV zeigen sie als neutralen Block, Mails nur
    mit Link, der Claude-Connector gar nicht. Herabstufen mit MFA-Sitzung, Step-up und Begründung
    (wie Dateien, Abgaben und Protokolle)."""
    require_permission(user, P.MEETINGS_EDIT)
    current = _readable_event_or_404(db, user, event_id)
    current = db.scalar(select(Event).where(Event.id == current.id).with_for_update().execution_options(populate_existing=True))
    if current is None:
        raise HTTPException(status_code=404, detail="Event not found")
    before = int(current.classification)
    lowering = payload.classification < before
    if lowering:
        classification_change.ensure_lowering_allowed(user, action="event.classification_lower", reason=payload.reason)
    try:
        file_classification.ensure_may_change(user, payload.classification, lowering=lowering, reason=payload.reason)
    except file_classification.ClassificationChangeError as exc:
        raise exc.http() from exc
    if before != payload.classification:
        current.classification = payload.classification
        if not mail_shows_details(current):
            # Gespeicherte Kopien im Postfach (Titel/Datum) neutralisieren - zentrale Regel (K6/K7)
            from app.services import notification_classification

            notification_classification.neutralize_inbox(db, tenant_id=current.tenant_id, subject_type="event", refs=[current.public_id])
        db.add(current)
        audit.log(
            db, action=classification_change.audit_action("event", lowering), actor=user,
            entity_type="event", entity_id=current.id,
            details=classification_change.audit_details(before, payload.classification, lowering=lowering, reason=payload.reason),
            commit=False,
        )
    db.commit()
    db.refresh(current)
    EventRead.prime_public_ids(db, [current])
    event_sources.prime(db, [current])
    return current


def _locked_event(db: Session, user: CurrentUser, event_id: uuid.UUID) -> Event:
    current = _readable_event_or_404(db, user, event_id)
    current = db.scalar(select(Event).where(Event.id == current.id).with_for_update().execution_options(populate_existing=True))
    if current is None:
        raise HTTPException(status_code=404, detail="Event not found")
    return current


@router.post("/events/{event_id}/publication", response_model=PublicationRead)
def publish_event(
    event_id: uuid.UUID, payload: PublicationRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Termin veröffentlichen (K9, Schnittstelle für ein späteres hocX CMS): meetings.edit und
    sharing.public; Regeln in ``services/publication.py``."""
    require_permission(user, P.MEETINGS_EDIT)
    require_permission(user, P.SHARING_PUBLIC)
    current = _locked_event(db, user, event_id)
    publication.publish(db, user, "event", [current], reason=payload.reason)
    db.commit()
    db.refresh(current)
    return PublicationRead(**publication.state(current).__dict__)


@router.delete("/events/{event_id}/publication", response_model=PublicationRead)
def withdraw_event(event_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Veröffentlichung zurückziehen (K9): leert ``published_at``; die Stufe bleibt."""
    require_permission(user, P.MEETINGS_EDIT)
    current = _locked_event(db, user, event_id)
    publication.withdraw(db, user, "event", [current])
    db.commit()
    db.refresh(current)
    return PublicationRead(**publication.state(current).__dict__)


MAX_TAG_LENGTH = EVENT_TAG_MAX_LENGTH


class RenameTagPayload(BaseModel):
    # old_tag grosszügig: Tags, die vor der Längenprüfung beim Anlegen entstanden, müssen sich
    # umbenennen lassen (der Body ist ohnehin über RequestBodyLimitMiddleware begrenzt).
    old_tag: str = Field(max_length=10_000)
    new_tag: str = Field(max_length=MAX_TAG_LENGTH * 2)
    # Nur zählen (für die Rückfrage im Frontend), nichts ändern.
    dry_run: bool = False

    @field_validator("old_tag", "new_tag")
    @classmethod
    def _no_nul_characters(cls, value: str) -> str:
        # Sonst 500 (psycopg.DataError beim Vergleich in der WHERE-Klausel), siehe reject_nul_characters.
        return reject_nul_characters(value)


@router.post("/events/rename-tag", response_model=dict[str, int])
def rename_tag(
    payload: RenameTagPayload,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    tenant_id = user.current_tenant_id
    old_tag = payload.old_tag
    new_tag = payload.new_tag.strip()
    if len(new_tag) > MAX_TAG_LENGTH:
        raise HTTPException(status_code=400, detail="Tag is too long")
    event_count = db.scalar(select(func.count()).select_from(Event).where(event_read_scope(user).clause(), Event.tag == old_tag)) or 0
    assignment_count = (
        db.scalar(
            select(func.count())
            .select_from(SubmissionAssignment)
            .where(SubmissionAssignment.tenant_id == tenant_id, SubmissionAssignment.tag_filter == old_tag)
        )
        or 0
    )
    # Zusammenführen: der neue Tag ist bereits an anderen Terminen vergeben.
    target_count = (
        db.scalar(select(func.count()).select_from(Event).where(event_read_scope(user).clause(), Event.tag == new_tag))
        if new_tag and new_tag != old_tag
        else 0
    ) or 0
    if payload.dry_run:
        return {
            "updated": 0,
            "events": int(event_count),
            "submission_assignments": int(assignment_count) if new_tag else 0,
            "target_events": int(target_count),
        }
    if new_tag == old_tag:
        return {"updated": 0, "events": int(event_count), "submission_assignments": 0, "target_events": 0}
    result = db.execute(
        update(Event)
        # K6: nur Termine, die die Person sieht (Zählung und Änderung ohne Orakel)
        .where(event_read_scope(user).clause(), Event.tag == old_tag)
        .values(tag=new_tag or None, lock_version=Event.lock_version + 1)
    )
    # Abgaben mit dem alten Tag als Filter ziehen mit, sonst verlieren sie alle Termine. Ein
    # Termin-Abgabe braucht einen Tag (ck_submission_assignment_source): beim Entfernen bleibt
    # der alte Filter stehen und die Abgabe ist leer.
    moved_assignments = 0
    if new_tag:
        moved_assignments = db.execute(
            update(SubmissionAssignment)
            .where(SubmissionAssignment.tenant_id == tenant_id, SubmissionAssignment.tag_filter == old_tag)
            .values(tag_filter=new_tag)
        ).rowcount
    # Ebenso Aufgabenpakete «pro Termin» (exakter Tag-Vergleich in occurrences_for) und der
    # Fälligkeits-Tag der Vorlagen: sonst entstehen für Termine mit dem neuen Tag keine Aufgaben
    # mehr bzw. bleibt die Terminauswahl «fällig am» leer.
    moved_package_items = 0
    moved_templates = 0
    if new_tag:
        package_items = db.scalars(
            select(TaskPackageItem)
            .join(TaskPackage, TaskPackage.id == TaskPackageItem.task_package_id)
            .where(
                TaskPackage.tenant_id == tenant_id,
                TaskPackageItem.recurrence_json.contains({"type": "events", "event_tags": [old_tag]}),
            )
        ).all()
        for item in package_items:
            renamed: list[str] = []
            for tag in item.recurrence_json.get("event_tags") or []:
                value = new_tag if tag == old_tag else tag
                if value not in renamed:
                    renamed.append(value)
            item.recurrence_json = {**item.recurrence_json, "event_tags": renamed}
        moved_package_items = len(package_items)
        moved_templates = db.execute(
            update(Template)
            .where(Template.tenant_id == tenant_id, Template.todo_due_event_tag == old_tag)
            .values(todo_due_event_tag=new_tag)
        ).rowcount
    db.commit()
    audit.log(
        db,
        action="event.tag_renamed",
        actor=user,
        entity_type="event_tag",
        details={
            "old_tag": old_tag,
            "new_tag": new_tag or None,
            "events": int(result.rowcount),
            "submission_assignments": int(moved_assignments),
            "task_package_items": int(moved_package_items),
            "templates": int(moved_templates),
            "merged": bool(target_count),
        },
    )
    submission_service.sync_todos_for_tenant(db, tenant_id=tenant_id)
    sync_packages_after_change(db, tenant_id=tenant_id, event_tags=[old_tag, new_tag])
    return {
        "updated": int(result.rowcount),
        "events": int(result.rowcount),
        "submission_assignments": int(moved_assignments),
        "target_events": int(target_count),
    }
