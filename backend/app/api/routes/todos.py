import uuid
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import case, func, select, true
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status

from app.schemas.base import MAX_QUERY_OFFSET
from app.core.db import get_db
from app.core.offload import run_coroutine_in_thread
from app.notifications import inbox as inbox_notifications
from app.core.permissions import P
from app.core.features_generated import F
from app.core.security import CurrentUser, get_current_user, require_any_permission, require_feature, permission_denied, require_permission
from app.models.entities import ElementType, Event, Participant, Protocol, ProtocolElement, ProtocolElementBlock, ProtocolTodo, Template
from app.schemas.protocol import (
    TodoCollectiveCreate,
    TodoCollectiveMemberAdd,
    ProtocolTodoCreate,
    ProtocolTodoRead,
    ProtocolTodoUpdate,
    TodoDetails,
    TodoDetailsUpdate,
    TodoListItem,
    TodoOwnDueUpdate,
    TodoReminderRecipient,
    TodoReminderRequest,
    TodoReminderResult,
    TodoReminderStatus,
    TodoSubmissionCreate,
    TodoSubmissionCreated,
    TodoSubmissionStatus,
    TodoSubmissionUploadResult,
)
from app.services.event_visibility import event_read_scope
from app.services import collab_events, public_id_service
from app.services.access_service import AccessService
from app.services.field_conflicts import raise_on_conflict
from app.services.audit_service import AuditService
from app.services.protocol_service import ProtocolService
from app.services.protocol_todo_service import ProtocolTodoService
from app.services.file_service import FileService
from app.services import submission_reviewer_service as submission_reviewers
from app.services import todo_collective_service, todo_fine_service, todo_reminder_service, todo_status_service, todo_submission_service
from app.core.sql_like import LIKE_ESCAPE, contains_pattern
from app.services.event_categories import HOLIDAY_CATEGORY_ID



def fine_amounts_for_request(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)) -> None:
    """Beträge laufender Bussen je Person der Sammelpendenz nur mit Kassen-/Berichtsrecht (1.15, Entscheid 9);
    gilt für jede Antwort dieses Routers, ohne Recht bleibt nur das Flag «Busse läuft»."""
    todo_collective_service.allow_fine_amounts(db, user)


router = APIRouter(dependencies=[Depends(fine_amounts_for_request)])
_file_service = FileService()
service = ProtocolTodoService()
access_service = AccessService()
audit = AuditService()
protocol_service = ProtocolService()


def _todo_or_404(db: Session, user: CurrentUser, todo_id: uuid.UUID) -> ProtocolTodo:
    """Todo des eigenen Mandanten mit Leserecht. Fremde und unbekannte IDs ergeben 404 (kein
    Existenz-Orakel über Mandanten hinweg, SECURITY-RULES 1.1/1.6)."""
    if user.current_tenant_id is None:
        raise HTTPException(status_code=404, detail="Todo not found")
    todo = public_id_service.get_by_public_id(db, ProtocolTodo, todo_id, tenant_id=user.current_tenant_id)
    if todo is None:
        raise HTTPException(status_code=404, detail="Todo not found")
    access_service.ensure_can_read_todo(db, user, todo.id)
    return todo


def _todo_block_or_404(db: Session, user: CurrentUser, block_id: uuid.UUID) -> ProtocolElementBlock:
    """Block des eigenen Mandanten. ProtocolElementBlock hat keine eigene tenant_id (tenant_id= an
    public_id_service ist dort wirkungslos): über das Protokoll prüfen, damit ein fremder Block
    wie ein unbekannter 404 ergibt statt 403 (Existenz-Orakel, SECURITY-RULES 1.6)."""
    block = public_id_service.get_by_public_id(db, ProtocolElementBlock, block_id)  # nosemgrep: public-id-lookup-without-tenant -- Mandant über das Protokoll direkt danach
    if block is None or user.current_tenant_id is None or service.repository.tenant_id_for_block(db, block.id) != user.current_tenant_id:
        raise HTTPException(status_code=404, detail="Protocol element block not found")
    return block


def _note_todos_change(
    db: Session, protocol_id: int | None, block_id: int | None, user: CurrentUser, *, writes_content: bool = True
) -> None:
    """Pendenzenliste eines Protokollblocks ändert sich (gemeinsam mit CalDAV, todo_status_service).
    ``writes_content=False``: blosses Abhaken zählt nicht als Schreiben (Vier-Augen, E2)."""
    todo_status_service.note_todos_change(db, protocol_id, block_id, user, writes_content=writes_content)


def _broadcast_block_todos(db: Session, protocol_id: int | None, block_id: int | None, user: CurrentUser) -> None:
    """Pendenzen des Blocks an offene Editoren (gemeinsam mit CalDAV, todo_status_service)."""
    todo_status_service.broadcast_block_todos(db, protocol_id, block_id, user)


def _get_protocol_or_404(db: Session, protocol_id: int):
    """Todos leben über ihr Protokoll hinaus: auch nach "abgeschlossen" dürfen sie angelegt,
    bearbeitet, erledigt und gelöscht werden. Deshalb hier bewusst nicht
    get_protocol_or_404_not_frozen - das abgeschlossene Protokoll selbst zeigt die beim
    Abschluss eingefrorene Momentaufnahme (protocol.todos_snapshot_json)."""
    protocol = protocol_service.get_protocol(db, protocol_id)
    if protocol is None:
        raise HTTPException(status_code=404, detail="Protocol not found")
    return protocol


@router.post("/todos", response_model=TodoListItem, status_code=status.HTTP_201_CREATED)
def create_standalone_todo(
    payload: ProtocolTodoCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Create a todo not tied to any protocol block."""
    require_permission(user, P.MEETINGS_EDIT)
    people = _creation_people(db, user, payload, block_id=None)
    try:
        todo = service.create_standalone_todo(db, user.current_tenant_id, payload, actor_user_id=user.user_id)
    except ValueError as exc:
        db.rollback()
        raise todo_value_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Todo could not be created") from exc
    _assign_created(db, user, todo, payload, people)
    row = service.repository.get_row(db, todo.id)
    if row is None:
        raise HTTPException(status_code=500, detail="Created todo not found")
    return service.with_linked_events(db, [row], [service._row_to_list_item(db, row)], event_read_scope(user))[0]


_ASSIGNMENT_FIELDS = {"assigned_participant_id", "assigned_user_id", "assigned_participant_ids"}


def _apply_default_assignee(db: Session, user: CurrentUser, payload: ProtocolTodoCreate, block: ProtocolElementBlock) -> None:
    """Standard-Person des Pendenzen-Blocks (Blöcke im Editor, Teil 2): gilt nur, wenn die neue
    Pendenz ohne Zuweisung kommt. Person nur aus dem Mandanten und nur, wenn sie für den Block
    wählbar ist - sonst bleibt die Pendenz wie bisher ohne Person (kein Fehler beim Anlegen)."""
    if _ASSIGNMENT_FIELDS & payload.model_fields_set:
        return
    raw = (block.configuration_snapshot_json or {}).get("todo_default_participant_id")
    if not raw:
        return
    try:
        public_id = uuid.UUID(str(raw))
    except ValueError:
        return
    internal_id = public_id_service.resolve_internal_id(db, Participant, public_id, tenant_id=user.current_tenant_id)
    if internal_id is not None and service.repository.participant_allowed_for_block(db, block.id, internal_id):
        payload.assigned_participant_id = public_id


def _creation_people(db: Session, user: CurrentUser, payload: ProtocolTodoCreate, *, block_id: int | None) -> list[int] | None:
    """Mehrere Verantwortliche beim Erstellen (assigned_participant_ids): vor dem Anlegen auflösen und
    prüfen wie beim Zuweisen, damit bei einer unzulässigen Person keine halbe Pendenz entsteht.
    Unbekannte und fremde Personen ergeben dieselbe Antwort."""
    if not payload.assigned_participant_ids:
        if payload.completion_mode == todo_collective_service.INDIVIDUAL:
            raise HTTPException(status_code=400, detail={"code": "todo_collective_no_people", "message": "Eine Sammelpendenz braucht mindestens eine Person."})
        return None
    people: list[int] = []
    for public_id in dict.fromkeys(payload.assigned_participant_ids):
        resolved = public_id_service.resolve_internal_id(db, Participant, public_id, tenant_id=user.current_tenant_id)
        allowed = resolved is not None and (
            service.repository.participant_allowed_for_tenant(db, user.current_tenant_id, resolved)
            if block_id is None
            else service.repository.participant_allowed_for_block(db, block_id, resolved)
        )
        if not allowed:
            raise HTTPException(status_code=400, detail={"code": "todo_assignee_unavailable", "message": _TODO_VALUE_ERRORS["Assigned participant is not available for this template"][1]})
        people.append(resolved)
    return people


def _assign_created(db: Session, user: CurrentUser, todo: ProtocolTodo, payload: ProtocolTodoCreate, people: list[int] | None) -> None:
    """Nach dem Anlegen: Sammelpendenz (je Person eine Pendenz) oder gemeinsame Mehrfachzuweisung."""
    if people is None:
        return
    try:
        if payload.completion_mode == todo_collective_service.INDIVIDUAL:
            todo_collective_service.make_collective(db, todo, people, repository=service.repository, actor_user_id=user.user_id)
            audit.log(
                db, action="todo.collective_created", actor=user, entity_type="protocol_todo", entity_id=todo.id,
                details={"origin": "create", "people": len(people)},
            )
        else:
            service.update_todo(
                db, todo.id, ProtocolTodoUpdate(assigned_participant_ids=[
                    public_id_service.resolve_public_id(db, Participant, pid) for pid in people
                ]),
                actor_user_id=user.user_id, can_manage_fines=user.can(P.FINES_MANAGE),
            )
    except todo_collective_service.CollectiveError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    except ValueError as exc:
        db.rollback()
        raise todo_value_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Todo could not be created") from exc


@router.get("/todos/blocks")
def list_todo_blocks(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Aufgabenblöcke der Protokolle, die der Benutzer lesen darf (dieselbe Regel wie die
    Protokollliste - vorher sahen eingeschränkte Leser hier Titel aller Protokolle, S-3)."""
    require_permission(user, P.MEETINGS_READ)
    return service.list_todo_blocks(db, user.current_tenant_id, visible=access_service.protocol_visibility(db, user))


@router.get("/todos/tags", response_model=list[str])
def list_todo_tags(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Alle Tags der Pendenzen, die das Konto sehen darf (Vorschläge, z. B. «Tags für die Pendenzen»
    im Abgabe-Assistenten) - nicht die Termin- oder Datei-Tags. Gleiche Sichtbarkeit wie GET /todos
    (todo_read_scope): keine Tags aus verborgenen Pendenzen (1.14)."""
    require_permission(user, P.MEETINGS_READ)
    tags = func.jsonb_array_elements_text(ProtocolTodo.tags).table_valued("value").alias("tag")
    rows = db.execute(
        select(tags.c.value)
        .select_from(ProtocolTodo)
        .join(tags, true())
        .where(
            ProtocolTodo.tenant_id == user.current_tenant_id,
            func.jsonb_typeof(ProtocolTodo.tags) == "array",
            access_service.todo_read_scope(db, user).clause(),
        )
        .distinct()
        .limit(2000)
    ).scalars().all()
    seen: dict[str, str] = {}
    for tag in rows:
        value = str(tag).strip()
        if value and value.lower() not in seen:
            seen[value.lower()] = value
    return sorted(seen.values(), key=str.casefold)


@router.get("/todos", response_model=list[TodoListItem])
def list_all_todos(
    skip: int = Query(default=0, ge=0, le=MAX_QUERY_OFFSET),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Alle Pendenzen des Mandanten, die das Konto sehen darf (todo_read_scope, 1.14): aus Protokollen
    erst, wenn das Protokoll lesbar ist (1.12.2, B-5); ohne Protokoll mit «Alle Pendenzen sehen» alle,
    sonst zugewiesene, selbst erstellte und automatische aus verwalteten Abgaben/Aufgabenpaketen."""
    require_permission(user, P.MEETINGS_READ)
    return service.list_todos_for_tenant(
        db, user.current_tenant_id, skip=skip, limit=limit, todo_scope=access_service.todo_read_scope(db, user),
        event_scope=event_read_scope(user),
    )


@router.get("/todos/my", response_model=list[TodoListItem])
def list_my_todos(
    skip: int = Query(default=0, ge=0, le=MAX_QUERY_OFFSET),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Nur die dem Konto zugewiesenen Pendenzen; aus Protokollen erst, wenn das Protokoll lesbar
    ist (ohne «Entwürfe ansehen»: abgeschlossen; 1.12.2, B-5). Ohne «Sitzungen ansehen» nur die
    eigenen Pendenzen ohne Protokoll (auch aus Abgaben) - Nutzerentscheid 1.12.2: «Meine Aufgaben»
    bleibt für eigene Pendenzen nutzbar (protocol_read_scope «none» blendet Protokoll-Pendenzen aus)."""
    require_any_permission(user, P.MEETINGS_READ, P.TODOS_COMPLETE_OWN)
    return service.list_todos_for_user(
        db, user.current_tenant_id, user.user_id, skip=skip, limit=limit,
        todo_scope=access_service.todo_read_scope(db, user), event_scope=event_read_scope(user),
    )


@router.get("/protocol-element-blocks/{protocol_element_block_id}/todos", response_model=list[ProtocolTodoRead])
def list_todos(
    protocol_element_block_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_READ)
    block = _todo_block_or_404(db, user, protocol_element_block_id)
    # Gleiche Prüfung wie ensure_can_read_protocol_block, aber das Protokoll nur einmal ermitteln
    protocol_id = access_service.repository.protocol_id_for_block(db, protocol_element_block_id=block.id)
    if protocol_id is None:
        raise HTTPException(status_code=404, detail="Protocol element block not found")
    # Meldung wie _todo_block_or_404: nicht lesbarer Entwurf = unbekannter Block
    access_service.ensure_can_read_protocol(db, user, protocol_id, detail="Protocol element block not found")
    snapshot = _frozen_todo_snapshot(db, protocol_id)
    if snapshot is not None:
        return service.snapshot_todos_for_block(snapshot, block.id)
    return service.list_todos(db, block.id)


def _frozen_todo_snapshot(db: Session, protocol_id: int) -> dict | None:
    """Eingefrorene Aufgaben eines abgeschlossenen Protokolls (frozen_snapshot), ohne die ganze
    Protokollzeile zu laden: das Snapshot-JSON nur, wenn das Protokoll abgeschlossen ist."""
    row = db.execute(
        select(
            Protocol.status,
            case((Protocol.status == "abgeschlossen", Protocol.todos_snapshot_json), else_=None).label("todos_snapshot_json"),
        ).where(Protocol.id == protocol_id)
    ).one_or_none()
    if row is None:
        return None
    return service.frozen_snapshot(SimpleNamespace(status=row.status, todos_snapshot_json=row.todos_snapshot_json))


@router.get("/protocols/{protocol_id}/block-todos", response_model=dict[uuid.UUID, list[ProtocolTodoRead]])
def list_protocol_block_todos(
    protocol_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Aufgaben aller Aufgabenblöcke eines Protokolls in einer Anfrage (Block-public_id ->
    Liste wie GET /protocol-element-blocks/{id}/todos). Die Protokollseite holte sie vorher
    mit einer Anfrage je Block. Gleiche Prüfungen wie die Einzelroute: meetings.read und
    Leserecht am Protokoll (Mandant, Status, Teilnehmer-Zuordnung); fremde oder unbekannte
    Protokolle ergeben 404."""
    require_permission(user, P.MEETINGS_READ)
    protocol = public_id_service.get_by_public_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
    if protocol is None:
        raise HTTPException(status_code=404, detail="Protocol not found")
    access_service.ensure_can_read_protocol(db, user, protocol.id)
    blocks = db.execute(
        select(ProtocolElementBlock.id, ProtocolElementBlock.public_id)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .join(ElementType, ElementType.id == ProtocolElementBlock.element_type_id)
        .where(ProtocolElement.protocol_id == protocol.id, ElementType.code == "todo")
        .order_by(ProtocolElement.sort_index.asc(), ProtocolElementBlock.sort_index.asc(), ProtocolElementBlock.id.asc())
    ).all()
    result: dict[uuid.UUID, list[ProtocolTodoRead]] = {}
    snapshot = service.frozen_snapshot(protocol)
    if snapshot is not None:
        for block_id, block_public_id in blocks:
            result[block_public_id] = service.snapshot_todos_for_block(snapshot, block_id)
        return result
    query, *_ = service.repository._base_todo_query()
    rows = db.execute(
        query.where(
            ProtocolTodo.protocol_element_block_id.in_([block_id for block_id, _ in blocks]),
            ProtocolTodo.parent_id.is_(None),  # Kinder einer Sammelpendenz: keine eigenen Zeilen
        ).order_by(
            ProtocolTodo.protocol_element_block_id.asc(), ProtocolTodo.sort_index.asc(), ProtocolTodo.id.asc()
        )
    ).all() if blocks else []
    service._prime_public_ids(db, rows)
    rows_by_block: dict[int, list] = {}
    for row in rows:
        rows_by_block.setdefault(row.ProtocolTodo.protocol_element_block_id, []).append(row)
    for block_id, block_public_id in blocks:
        result[block_public_id] = [service._row_to_todo_read(db, row) for row in rows_by_block.get(block_id, [])]
    return result


@router.post(
    "/protocol-element-blocks/{protocol_element_block_id}/todos",
    response_model=ProtocolTodoRead,
    status_code=status.HTTP_201_CREATED,
)
def create_todo(
    protocol_element_block_id: uuid.UUID,
    payload: ProtocolTodoCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    block = _todo_block_or_404(db, user, protocol_element_block_id)
    protocol_id = access_service.repository.protocol_id_for_block(db, protocol_element_block_id=block.id)
    if protocol_id is None:
        raise HTTPException(status_code=404, detail="Protocol element block not found")
    access_service.ensure_can_read_protocol(db, user, protocol_id, detail="Protocol element block not found")
    protocol = _get_protocol_or_404(db, protocol_id)
    track_changes_active = bool(protocol.status == "geplant" and protocol.track_changes_enabled)
    _apply_default_assignee(db, user, payload, block)
    people = _creation_people(db, user, payload, block_id=block.id)
    _note_todos_change(db, protocol_id, block.id, user)
    try:
        todo = service.create_todo(db, block.id, payload, track_changes_active=track_changes_active, actor_user_id=user.user_id)
    except ValueError as exc:
        db.rollback()
        raise todo_value_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Todo could not be created") from exc
    _assign_created(db, user, todo, payload, people)
    _broadcast_block_todos(db, protocol_id, block.id, user)
    todos = service.list_todos(db, block.id)
    return next(item for item in todos if item.id == todo.public_id)


@router.get("/protocol-todos/{todo_id}/due-events")
def get_todo_due_events(
    todo_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Return upcoming events for due-date selection, filtered by the template's todo_due_event_tag."""
    require_permission(user, P.MEETINGS_READ)
    todo = _todo_or_404(db, user, todo_id)
    today = todo_fine_service.today()

    tag_filter: str | None = None
    next_event_public_id: uuid.UUID | None = None

    if todo.protocol_element_block_id:
        row = db.execute(
            select(Template.todo_due_event_tag, Template.next_event_id)
            .join(Protocol, Protocol.template_id == Template.id)
            .join(ProtocolElement, ProtocolElement.protocol_id == Protocol.id)
            .join(ProtocolElementBlock, ProtocolElementBlock.protocol_element_id == ProtocolElement.id)
            .where(ProtocolElementBlock.id == todo.protocol_element_block_id)
        ).first()
        if row:
            tag_filter = row.todo_due_event_tag
            if row.next_event_id is not None:
                next_event_public_id = public_id_service.resolve_public_id(db, Event, row.next_event_id)

    stmt = select(Event).where(
        event_read_scope(user).clause(),  # Mandant und Stufe (K6)
        Event.event_date >= today,
        # Info-Termine «Ferien & Feiertage» sind keine Fälligkeitstermine (services/event_categories.py)
        Event.event_category_id != HOLIDAY_CATEGORY_ID,
    )
    if tag_filter:
        tag_lower = tag_filter.strip().lower()
        stmt = stmt.where(Event.tag.ilike(contains_pattern(tag_lower), escape=LIKE_ESCAPE))
    stmt = stmt.order_by(Event.event_date.asc()).limit(50)
    events = db.execute(stmt).scalars().all()

    return {
        "next_event_id": next_event_public_id,
        "tag_filter": tag_filter,
        "events": [
            {
                "id": e.public_id,
                "title": e.title,
                "event_date": e.event_date.isoformat(),
                "event_end_date": e.event_end_date.isoformat() if e.event_end_date else None,
                "tag": e.tag,
            }
            for e in events
        ],
    }



# Validierungsfehler aus ProtocolTodoService.update_todo → stabiler Code und lesbare Meldung
_TODO_VALUE_ERRORS = {
    "Assigned participant is not available for this template": (
        "todo_assignee_unavailable",
        "Die verantwortliche Person ist für dieses Protokoll nicht mehr verfügbar (z. B. aus der Vorlage entfernt oder inaktiv). Bitte eine andere Person wählen.",
    ),
    "Assigned participants must be a list": ("todo_invalid", "Die Pendenz konnte nicht gespeichert werden: ungültige Angabe."),
    "Due event is not available for this tenant": ("todo_due_event_unavailable", "Der gewählte Fälligkeitstermin ist nicht mehr verfügbar."),
    "Assigned user is not available for this tenant": ("todo_assignee_unavailable", "Die verantwortliche Person ist nicht mehr verfügbar. Bitte eine andere Person wählen."),
    "Unknown todo status": ("todo_invalid", "Unbekannter Status."),
    "Assigned participant is not available for this tenant": ("todo_assignee_unavailable", "Die verantwortliche Person ist nicht mehr verfügbar. Bitte eine andere Person wählen."),
    # geänderte Tags über der Höchstzahl (TODO_TAGS_MAX; unveränderte Altdaten gehen durch, E16)
    "Too many tags": ("todo_invalid", "Höchstens 50 Tags je Pendenz."),
}


def todo_value_error(exc: ValueError) -> HTTPException:
    """Erwartete Validierung beim Anlegen/Ändern einer Pendenz: stabiler Code statt
    «Todo could not be created» (F-165). Nicht ins Fehlerprotokoll (ValueError = kuratiert)."""
    code, message = _TODO_VALUE_ERRORS.get(str(exc), ("todo_invalid", "Die Pendenz konnte nicht gespeichert werden: ungültige Angabe."))
    return HTTPException(status_code=400, detail={"code": code, "message": message})

_COLLECTIVE_MESSAGES = {
    "todo_collective_child_locked": "Aufgabe, Fälligkeit und Tags gelten für die ganze Sammelpendenz und werden dort geändert.",
    "todo_collective_assignees": "Personen einer Sammelpendenz werden einzeln hinzugefügt oder entfernt.",
    "todo_collective_status": "Den Status setzt jede Person selbst; «Offene abbrechen und abschliessen» schliesst die Sammelpendenz.",
    "todo_collective_submission_parent": "Aufgabe, Fälligkeit und Personen dieser Sammelpendenz kommen aus der Abgabe und werden dort geändert.",
}


# Felder, die nur den Status einer Pendenz setzen (kein Schreiben am Protokoll, Vier-Augen E2)
_STATUS_ONLY_FIELDS = frozenset({"todo_status_id", "completed_at"})


@router.patch("/protocol-todos/{todo_id}", response_model=ProtocolTodoRead)
def patch_todo(
    todo_id: uuid.UUID,
    payload: ProtocolTodoUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    # Deliberately not gated by the collaboration Redis lock the way
    # protocol_elements.py's block PATCH/text PUT now are: unlike protocol element blocks,
    # individual todos have no corresponding field_key in the collaboration lock domain
    # today (session-todos-section.tsx/todo-list-view.tsx never call lockField for a todo
    # edit - only the focused-element-editor's per-block/per-cell text and config fields
    # do). Adding a check here would either be a permanent no-op (no lock is ever held
    # under a "todo-<id>" key) or would have to piggyback on the parent block's lock, which
    # would reject normal todo edits any time someone else merely has that block's text
    # field focused - a worse false-positive than the gap it would close. Two people
    # editing the same todo concurrently therefore remains last-write-wins, same as before
    # this pass; a real fix would need the frontend to start locking todos as its own
    # field_key first.
    if user.can(P.MEETINGS_EDIT):
        existing = _todo_or_404(db, user, todo_id)
    else:
        # «Eigene Pendenzen erledigen» (Plan «Berechtigungen», Phase 3): nur den Status der
        # eigenen (zugewiesenen) Pendenz - ohne dieses Recht ist der Zugang read-only.
        require_permission(user, P.TODOS_COMPLETE_OWN)
        if payload.model_fields_set - {"todo_status_id", "completed_at", "expected"}:
            raise permission_denied()
        existing = _todo_or_404(db, user, todo_id)
        if not todo_status_service.is_assignee(db, user, existing):
            raise HTTPException(status_code=404, detail="Todo not found")  # wie fremde: kein Orakel
    previous_status_id = existing.todo_status_id
    protocol_id = access_service.repository.protocol_id_for_todo(db, todo_id=existing.id)
    # Standalone todos (protocol_id None) have no protocol at all.
    protocol = _get_protocol_or_404(db, protocol_id) if protocol_id else None
    track_changes_active = bool(protocol and protocol.status == "geplant" and protocol.track_changes_enabled)
    expected = payload.expected
    payload = ProtocolTodoUpdate.model_validate(payload.model_dump(exclude_unset=True, exclude={"expected"}))
    if expected is not None:
        # Collaboration 1.7: feldgenaue Prüfung statt «last write wins» (field_conflicts.py),
        # unter Zeilensperre bis zum Commit
        db.execute(select(ProtocolTodo.id).where(ProtocolTodo.id == existing.id).with_for_update())
        current = _todo_read(db, existing.id)
        if current is not None:
            raise_on_conflict(
                current.model_dump(mode="json"), expected, payload.model_dump(exclude_unset=True, mode="json"),
                changed_by=collab_events.last_actor_name(db, protocol_id, block_id=existing.protocol_element_block_id, kinds=("todos",))
                if protocol_id else None,
            )
    # Blosses Abhaken (nur Status/Erledigt-Zeitpunkt) macht die Person nicht zur Schreibenden des Protokolls
    _note_todos_change(
        db, protocol_id, existing.protocol_element_block_id, user,
        writes_content=bool(payload.model_fields_set - _STATUS_ONLY_FIELDS),
    )
    fine_changes: dict = {}
    try:
        todo = service.update_todo(
            db, existing.id, payload, track_changes_active=track_changes_active, actor_user_id=user.user_id,
            can_manage_fines=user.can(P.FINES_MANAGE), fine_changes=fine_changes,
        )
    except todo_fine_service.TodoFineError as exc:
        # Die Prüfung läuft vor jedem Schreiben - nichts zurückzurollen
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    except todo_collective_service.CollectiveError as exc:
        # Sammelpendenz: Kind nur Status, Eltern-Pendenz ohne eigene Personen/Status (vor jedem Schreiben)
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": _COLLECTIVE_MESSAGES.get(exc.code, str(exc))}) from exc
    except ValueError as exc:
        # Erwartete Validierung (nicht ins Fehlerprotokoll): Grund mit stabilem Code zurückgeben,
        # statt ihn hinter «Todo could not be updated» zu verstecken
        db.rollback()
        raise todo_value_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Todo could not be updated") from exc
    if todo is None:
        raise HTTPException(status_code=404, detail="Todo not found")
    if payload.todo_status_id is not None and payload.todo_status_id != previous_status_id:
        audit.log(
            db, action="todo.status_changed", actor=user, entity_type="protocol_todo", entity_id=existing.id,
            details={"from_status_id": previous_status_id, "to_status_id": payload.todo_status_id},
        )
    if fine_changes:
        # Fälligkeit, Verantwortliche, Tags oder Abbrechen: kann eine laufende Busse ändern
        audit.log(db, action="todo.fine_relevant_changed", actor=user, entity_type="protocol_todo", entity_id=existing.id, details=fine_changes)
    _broadcast_block_todos(db, protocol_id, todo.protocol_element_block_id, user)
    if todo.protocol_element_block_id is None or todo.parent_id is not None:
        # Standalone (z. B. aus einem Aufgabenpaket) oder Kind einer Sammelpendenz (keine eigene
        # Zeile im Block): nur diese eine Zeile laden statt aller protokollfreien Todos.
        row = service.repository.get_row(db, todo.id)
        if row is None:
            raise HTTPException(status_code=404, detail="Todo not found")
        return service._row_to_todo_read(db, row)
    todos = service.list_todos(db, todo.protocol_element_block_id)
    return next(item for item in todos if item.id == todo_id)


@router.post("/protocol-todos/{todo_id}/create-submission", response_model=TodoSubmissionCreated, status_code=status.HTTP_201_CREATED)
def create_submission_from_todo(
    todo_id: uuid.UUID,
    payload: TodoSubmissionCreate | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """«Als Abgabe einsammeln»: Einzelabgabe aus der Pendenz anlegen, die Pendenz wird die Pendenz
    ihres Elements (todo_submission_service). Aus einer Sammelpendenz (1.14, P5) entsteht eine
    einmalige Sammlung mit einem Abgabefeld je Person. Standard «nur intern» (P6), der Link lässt
    sich zuschalten. Braucht Abgaben verwalten (inkl. Modul Abgabebox) und Pendenzen bearbeiten wie
    PATCH /protocol-todos/{id}."""
    require_permission(user, P.SUBMISSIONS_MANAGE)  # bindet das Modul abgabebox (require_feature, write)
    require_permission(user, P.MEETINGS_EDIT)
    payload = payload or TodoSubmissionCreate()
    options = todo_submission_service.CollectOptions(
        access_mode=payload.access_mode, allowed_file_types=payload.allowed_file_types,
        max_files_per_element=payload.max_files_per_element,
    )
    existing = _todo_or_404(db, user, todo_id)
    collective = todo_collective_service.is_parent(existing)
    if todo_collective_service.is_child(existing):
        # Abgabefelder je Person entstehen an der Sammelpendenz selbst
        raise HTTPException(status_code=409, detail={"code": "todo_collective_submission", "message": "Eine Sammelpendenz wird als Ganzes eingesammelt."})
    protocol_id = access_service.repository.protocol_id_for_todo(db, todo_id=existing.id)
    if protocol_id:
        protocol = _get_protocol_or_404(db, protocol_id)
        if protocol.status == "abgeschlossen":
            # Abgeschlossene Protokolle sind eingefroren (Momentaufnahme der Pendenzen)
            raise HTTPException(status_code=409, detail={"code": "protocol_closed", "message": "Das Protokoll ist abgeschlossen."})
    try:
        # Gebüsste Person selbst: Fälligkeit/Status liefen danach über die Abgabe (wie PATCH)
        for item in [existing, *(todo_submission_service.collective_members(db, existing) if collective else [])]:
            todo_fine_service.ensure_may_change(db, item, actor_user_id=user.user_id, can_manage=user.can(P.FINES_MANAGE))
        _note_todos_change(db, protocol_id, existing.protocol_element_block_id, user)
        if collective:
            result = todo_submission_service.create_from_collective(db, existing, tenant_id=user.current_tenant_id, options=options)
        else:
            result = todo_submission_service.create_from_todo(db, existing, tenant_id=user.current_tenant_id, options=options)
    except todo_fine_service.TodoFineError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    except todo_submission_service.TodoSubmissionError as exc:
        # Alle Prüfungen laufen vor dem ersten Schreiben (create_from_todo) - nichts zurückzurollen
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail={"code": "submission_invalid", "message": str(exc)}) from exc
    except IntegrityError as exc:
        # Gleichzeitig derselbe Slug angelegt (uq_submission_assignment_tenant_slug) oder die
        # Pendenz eben verknüpft (uix_protocol_todo_submission_element)
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "submission_conflict", "message": "Die Abgabe konnte nicht erstellt werden. Bitte erneut versuchen."}) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Abgabe konnte nicht erstellt werden") from exc
    assignment = result.assignment
    audit.log(
        db, action="submission_assignment.created", actor=user, entity_type="submission_assignment", entity_id=assignment.id,
        details={
            "origin": "todo_collective" if collective else "todo", "todo_id": str(existing.public_id), "title": assignment.title,
            "access_mode": assignment.access_mode,
        },
    )
    _broadcast_block_todos(db, protocol_id, existing.protocol_element_block_id, user)
    row = service.repository.get_row(db, existing.id)
    if row is None:
        raise HTTPException(status_code=404, detail="Todo not found")
    service._prime_public_ids(db, [row])
    return TodoSubmissionCreated(
        assignment_id=assignment.public_id,
        title=assignment.title,
        public_slug=assignment.public_slug,
        element_url=result.element_url,
        todo=service._row_to_list_item(db, row),
    )


@router.get("/protocol-todos/{todo_id}/submission", response_model=TodoSubmissionStatus)
def get_todo_submission(
    todo_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Laufende Abgabe der Pendenz für «Pendenz bearbeiten» › Dateien: Link, seit wann,
    eingereichte Dateien. Braucht Pendenzen lesen und Abgaben lesen in der eigenen Reichweite
    (die Antwort enthält den Link-Token); sonst 404 wie für eine unbekannte Pendenz. Die
    verantwortliche Person selbst sieht den Stand ihrer eigenen Pendenz auch ohne Abgaben lesen
    (1.14: Hochladen aus der Pendenz, «Meine Aufgaben») - nur ihr eigenes Abgabefeld."""
    if user.can(P.SUBMISSIONS_READ):
        require_permission(user, P.MEETINGS_READ)
        require_permission(user, P.SUBMISSIONS_READ)  # bindet das Modul abgabebox (lesend)
        todo = _todo_or_404(db, user, todo_id)
        # Reichweite «zugewiesene», aber die eigene Pendenz: wie ohne Abgaben lesen (eigenes Feld)
        own_only = (
            user.can(P.TODOS_COMPLETE_OWN) and todo_status_service.is_assignee(db, user, todo)
            and submission_reviewers.visible_assignment_ids(db, user) is not None
            and todo.submission_assignment_id not in submission_reviewers.visible_assignment_ids(db, user)
        )
    else:
        # Eigene Pendenz: wie «eigene Pendenzen erledigen» (Status/Notizen der eigenen Pendenz)
        require_permission(user, P.TODOS_COMPLETE_OWN)
        require_feature(user, F.ABGABEBOX, write=False)
        todo = _todo_or_404(db, user, todo_id)
        if not todo_status_service.is_assignee(db, user, todo):
            raise HTTPException(status_code=404, detail={"code": "todo_not_submission", "message": "Diese Pendenz gehört zu keiner Abgabe."})
        own_only = True
    if todo_collective_service.is_parent(todo):
        assignment = None if own_only else todo_submission_service.collective_assignment(db, todo)
        if assignment is None or assignment.tenant_id != user.current_tenant_id:
            raise HTTPException(status_code=404, detail={"code": "todo_not_submission", "message": "Diese Pendenz gehört zu keiner Abgabe."})
        submission_reviewers.ensure_can_read(db, user, assignment)
        return todo_submission_service.collective_status(db, todo, assignment)
    assignment = todo_submission_service.linked_assignment(db, todo)
    if assignment is None or assignment.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=404, detail={"code": "todo_not_submission", "message": "Diese Pendenz gehört zu keiner Abgabe."})
    if not own_only:
        submission_reviewers.ensure_can_read(db, user, assignment)  # Reichweite «zugewiesene» → 404
    result = todo_submission_service.submission_status(db, todo, assignment)
    if result.can_stop:
        # «Beenden» nur anbieten, wenn die Route es auch erlaubte (Rechte wie stop-submission)
        result.can_stop = user.can(P.SUBMISSIONS_MANAGE) and user.can(P.MEETINGS_EDIT) and not _todo_protocol_closed(db, todo)
    result.can_upload = result.upload_open and _may_upload_for(db, user, todo, assignment)
    return result


def _may_upload_for(db: Session, user: CurrentUser, todo: ProtocolTodo, assignment) -> bool:
    """Hochladen aus der Pendenz (1.14, B1, Entscheid 9.12.): die verantwortliche Person
    (todos.complete_own) und - stellvertretend - wer Abgaben verwalten darf (in Reichweite).
    Modul Abgabebox voll gebucht (kein Hochladen im Nur-Lesen-Zustand)."""
    if not user.has_feature(F.ABGABEBOX, write=True):
        return False
    if user.can(P.TODOS_COMPLETE_OWN) and todo_status_service.is_assignee(db, user, todo):
        return True
    if user.can(P.SUBMISSIONS_MANAGE):
        try:
            submission_reviewers.ensure_can_read(db, user, assignment)
        except HTTPException:
            return False
        return True
    return False


async def _save_todo_upload(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    db: Session, *, user: CurrentUser, todo: ProtocolTodo, assignment, element_ref: str, raw: dict, to_save: list,
    known: dict, history, drop_late_duplicates,
) -> list[str]:
    """Speichern über die Upload-Pipeline (FileService.save_document_uploads) und Upload-Verlauf."""
    from app.services import upload_job_service

    file_results: list[dict] = []
    errors: list[str] = []
    if to_save:
        _items, errors = await _file_service.save_document_uploads(
            db, tenant_id=assignment.tenant_id, files=to_save, tags=[], created_by=user.user_id,
            upload_event_id=raw["event_id"], upload_assignment=assignment, upload_element_ref=element_ref,
            upload_element_label=raw["label"], file_results=file_results, allow_images=True,
            # Wie der persönliche Link: nie verraten, ob eine Datei im Verein schon existiert
            allow_duplicates=True,
            before_commit=lambda: upload_job_service.record_results(db, history, file_results),
            locked_filter=drop_late_duplicates,
        )
        if history is not None:
            if to_save:
                upload_job_service.finish(db, history)
            else:
                db.delete(history)
            db.commit()
    return errors


# Hochladen aus der Pendenz (1.14, B1): eine Datei je Anfrage reicht für die Ablagefläche; der
# Multipart-Schutz begrenzt den ganzen Body (main.py, Standardgrenze = eine Datei der Upload-Pipeline)
MAX_TODO_UPLOAD_FILES = 5


@router.post("/protocol-todos/{todo_id}/submission-upload", response_model=TodoSubmissionUploadResult)
async def upload_todo_submission(
    todo_id: uuid.UUID,
    request: Request,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Datei für die Abgabe direkt in der Pendenz hochladen («Nur intern» und auch sonst): die
    verantwortliche Person selbst oder stellvertretend, wer Abgaben verwalten darf (Entscheid
    9.12.2026). Gleiche Strecke wie der persönliche Link und die Abgabebox: Dateityp, Grösse, Anzahl,
    Abgabefeld offen, Magic-Bytes, Quarantäne und ClamAV (FileService.save_document_uploads). Die
    Pendenz erledigt sich, sobald eine geprüfte Datei da ist (Abgleich bzw. Scan)."""
    return await run_coroutine_in_thread(_todo_upload_impl, todo_id=todo_id, request=request, files=files, db=db, user=user)


async def _todo_upload_impl(  # loop-ok: nur über run_coroutine_in_thread (core/offload.py)
    *, todo_id: uuid.UUID, request: Request, files: list[UploadFile], db: Session, user: CurrentUser,
) -> TodoSubmissionUploadResult:
    import hashlib
    from pathlib import Path

    from app.api.routes.public_submission_access import _element_checksums
    from app.core.config import settings
    from app.core.rate_limit import enforce_rate_limit
    from app.services import submission_upload_rules, upload_job_service
    from app.services.submission_service import SubmissionService, raw_element_ref
    from app.services.upload_pipeline import MAX_UPLOAD_BYTES, stage_upload_to_disk

    manager = user.can(P.SUBMISSIONS_MANAGE)
    if manager:
        require_permission(user, P.SUBMISSIONS_MANAGE)  # bindet das Modul abgabebox (write)
    else:
        require_permission(user, P.TODOS_COMPLETE_OWN)
        require_feature(user, F.ABGABEBOX, write=True)
    enforce_rate_limit(f"todo-submission-upload:{user.user_id}", limit=60, period_seconds=15 * 60)
    not_found = HTTPException(status_code=404, detail={"code": "todo_not_submission", "message": "Diese Pendenz gehört zu keiner Abgabe."})
    todo = _todo_or_404(db, user, todo_id)
    assignment = todo_submission_service.linked_assignment(db, todo)
    if assignment is None or assignment.tenant_id != user.current_tenant_id or todo_collective_service.is_parent(todo):
        raise not_found
    own = user.can(P.TODOS_COMPLETE_OWN) and todo_status_service.is_assignee(db, user, todo)
    if manager and not own:
        submission_reviewers.ensure_can_read(db, user, assignment)  # Reichweite «zugewiesene» → 404
    elif not own:
        raise not_found  # wie fremde: kein Orakel
    submission = SubmissionService()
    element = next((item for item in submission.get_assignment_elements(db, assignment) if item.element_ref == todo.element_ref), None)
    if element is None:
        raise not_found
    if not todo_submission_service.upload_open(assignment, element):
        raise HTTPException(status_code=409, detail={"code": "upload_not_allowed", "message": "Das Abgabefeld nimmt gerade keine Dateien an."})
    if not files or len(files) > MAX_TODO_UPLOAD_FILES:
        raise HTTPException(status_code=413, detail={"code": "too_many_files", "message": f"Höchstens {MAX_TODO_UPLOAD_FILES} Dateien auf einmal"})
    element_ref = element.element_ref
    rules = submission_upload_rules.load_rules(db, assignment, element_ref)
    problem = rules.check_count(len(files)) or next((error for error in (rules.check_extension(file.filename or "") for file in files) if error), None)
    if problem is not None:
        raise HTTPException(status_code=400, detail={"code": "upload_rules", "message": problem})
    max_bytes = min(MAX_UPLOAD_BYTES, rules.max_bytes)
    staging_dir = Path(settings.upload_root) / "_staging" / "todo-submission"
    staged: list[tuple[str, bytes]] = []
    for file in files:
        name = file.filename or ""
        staged_path = await stage_upload_to_disk(file, target_dir=staging_dir, max_bytes=max_bytes, suffix=Path(name).suffix.lower() or ".bin")
        try:
            staged.append((name, staged_path.read_bytes()))
        finally:
            staged_path.unlink(missing_ok=True)
    raw = next((item for item in submission._resolve_raw_elements(db, assignment) if raw_element_ref(item) == element_ref), None)
    if raw is None:
        raise not_found
    # Exakte Duplikate nur innerhalb DIESES Abgabefelds still übergehen (wie Abgabebox/persönlicher Link)
    known = _element_checksums(db, assignment, element_ref, raw)
    to_save: list[tuple[str, bytes]] = []
    for name, content in staged:
        checksum = hashlib.sha256(content).hexdigest()
        if checksum not in known:
            known[checksum] = None
            to_save.append((name, content))

    def drop_late_duplicates(pending: list[tuple[str, bytes]]) -> list[tuple[str, bytes]]:
        latest = _element_checksums(db, assignment, element_ref, raw)
        known.update(latest)
        to_save[:] = [file for file in pending if hashlib.sha256(file[1]).hexdigest() not in latest]
        return list(to_save)

    history = upload_job_service.open_job(
        db, tenant_id=assignment.tenant_id, channel="todo", created_by=user.user_id, status="processing",
        protocol_todo_id=todo.id, submission_assignment_id=assignment.id, submission_element_ref=element_ref,
        submission_element_label=raw["label"], event_id=raw["event_id"],
    ) if to_save else None
    try:
        errors = await _save_todo_upload(
            db, user=user, todo=todo, assignment=assignment, element_ref=element_ref, raw=raw, to_save=to_save,
            known=known, history=history, drop_late_duplicates=drop_late_duplicates,
        )
        # Pendenz nachführen (erledigt, sobald eine geprüfte Datei da ist; sonst erledigt der Scan sie)
        submission._element_with_todo_sync(db, assignment, element_ref)
    except (SQLAlchemyError, OSError) as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail={"code": "upload_failed", "message": "Die Datei konnte nicht gespeichert werden."}) from exc
    audit.log(
        db, action="submission.todo_upload", actor=user, entity_type="submission_assignment", entity_id=assignment.id,
        details={"todo_id": str(todo.public_id), "element_ref": element_ref, "files": len(to_save), "on_behalf": not todo_status_service.is_assignee(db, user, todo)},
    )
    db.refresh(todo)
    status_read = todo_submission_service.submission_status(db, todo, assignment)
    status_read.can_upload = status_read.upload_open
    return TodoSubmissionUploadResult(status=status_read, errors=errors)


@router.post("/protocol-todos/{todo_id}/stop-submission", response_model=TodoListItem)
def stop_submission_from_todo(
    todo_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """«Beenden» im Abschnitt Dateien: Einsammeln abbrechen, solange nichts eingereicht ist. Die
    Pendenz bleibt (Status, Notizen, Dateien), die leere Einzelabgabe wird gelöscht
    (todo_submission_service.stop_collecting). Rechte wie create-submission."""
    require_permission(user, P.SUBMISSIONS_MANAGE)  # bindet das Modul abgabebox (require_feature, write)
    require_permission(user, P.MEETINGS_EDIT)
    existing = _todo_or_404(db, user, todo_id)
    if _todo_protocol_closed(db, existing):
        raise HTTPException(status_code=409, detail={"code": "protocol_closed", "message": "Das Protokoll ist abgeschlossen."})
    assignment = todo_submission_service.linked_assignment(db, existing)
    if assignment is None or assignment.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=404, detail={"code": "todo_not_submission", "message": "Diese Pendenz gehört zu keiner Abgabe."})
    assignment_internal_id, title = assignment.id, assignment.title
    try:
        # Wie create-submission: die gebüsste Person selbst ändert den Ablauf ihrer Busse nicht
        todo_fine_service.ensure_may_change(db, existing, actor_user_id=user.user_id, can_manage=user.can(P.FINES_MANAGE))
        stop_protocol_id = access_service.repository.protocol_id_for_todo(db, todo_id=existing.id)
        _note_todos_change(db, stop_protocol_id, existing.protocol_element_block_id, user)
        todo_submission_service.stop_collecting(db, existing, actor_user_id=user.user_id)
    except todo_fine_service.TodoFineError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    except todo_submission_service.TodoSubmissionError as exc:
        # Beide Prüfungen laufen vor dem ersten Schreiben (stop_collecting) - nichts zurückzurollen;
        # der Advisory-Lock endet mit der Transaktion der Anfrage
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Abgabe konnte nicht beendet werden") from exc
    audit.log(
        db, action="submission_assignment.deleted", actor=user, entity_type="submission_assignment", entity_id=assignment_internal_id,
        details={"origin": "todo_stop", "todo_id": str(existing.public_id), "title": title, "deleted_files": 0, "kept_files": 0},
    )
    _broadcast_block_todos(db, stop_protocol_id, existing.protocol_element_block_id, user)
    row = service.repository.get_row(db, existing.id)
    if row is None:
        raise HTTPException(status_code=404, detail="Todo not found")
    service._prime_public_ids(db, [row])
    return service._row_to_list_item(db, row)


def _todo_protocol_closed(db: Session, todo: ProtocolTodo) -> bool:
    """Pendenz eines abgeschlossenen Protokolls (eingefroren wie bei create-submission)."""
    protocol_id = access_service.repository.protocol_id_for_todo(db, todo_id=todo.id)
    if not protocol_id:
        return False
    protocol = db.get(Protocol, protocol_id)
    return protocol is not None and protocol.status == "abgeschlossen"


@router.get("/protocol-todos/{todo_id}/details", response_model=TodoDetails)
def get_todo_details(
    todo_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Notizen und verknüpfte Dateien für das Todo-Popup (nicht in Liste/Übersicht/Export)."""
    require_permission(user, P.MEETINGS_READ)
    return service.get_details(db, _todo_or_404(db, user, todo_id))


@router.put("/protocol-todos/{todo_id}/details", response_model=TodoDetails)
def put_todo_details(
    todo_id: uuid.UUID,
    payload: TodoDetailsUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    if user.can(P.MEETINGS_EDIT):
        if user.current_tenant_id is None:
            raise HTTPException(status_code=400, detail="No active tenant")
        todo = _todo_or_404(db, user, todo_id)
    else:
        # Nutzerentscheid 9.12.2026: «Meine Notizen» der eigenen Pendenz (auch Kind einer
        # Sammelpendenz) mit «Eigene Pendenzen erledigen» - nur die Notizen, keine Dateien, nur
        # wenn die Person verantwortlich ist (wie der Status in patch_todo). Schreiben bleibt
        # strenger als Lesen: sehen allein genügt nicht.
        require_permission(user, P.TODOS_COMPLETE_OWN)
        # Die Antwort enthält Dateien und Notizen der Sammelpendenz wie GET .../details
        require_permission(user, P.MEETINGS_READ)
        if payload.model_fields_set - {"notes"}:
            raise permission_denied()
        if user.current_tenant_id is None:
            raise HTTPException(status_code=400, detail="No active tenant")
        todo = _todo_or_404(db, user, todo_id)
        if not todo_status_service.is_assignee(db, user, todo):
            raise HTTPException(status_code=404, detail="Todo not found")  # wie fremde: kein Orakel
        if len(todo_collective_service.current_assignees(db, todo)) > 1:
            # Nutzerentscheid 10.12.2026: gemeinsame Pendenz mehrerer Verantwortlicher - die Notizen
            # gehören allen, ändern nur mit meetings.edit (eigene Notizen nur Einzel-/Kind-Pendenz)
            raise permission_denied()
    if payload.file_ids is not None:
        # Neu verknüpfen nur, was die Person in der Dateisuche sieht (sonst zeigte GET .../details
        # Name und Grösse einer für sie unsichtbaren Datei). Schon verknüpfte bleiben erlaubt.
        # Unsichtbar und unbekannt ergeben dieselbe Antwort (kein Existenz-Orakel).
        linked = {file.id for file in service.get_details(db, todo).files}
        added = [file_id for file_id in dict.fromkeys(payload.file_ids) if file_id not in linked]
        if added and len(_file_service.visible_overview_items(db, user, added)) != len(added):
            raise HTTPException(status_code=400, detail="Todo details could not be saved")
    try:
        return service.update_details(db, todo, payload, tenant_id=user.current_tenant_id)
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Todo details could not be saved") from exc


@router.post("/protocol-todos/{todo_id}/accept-tracked-change")
def accept_todo_tracked_change(
    todo_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """'Ausblenden' for one todo's red tracked-change highlight - keeps the todo, just
    stops marking it as changed/added/pending-delete."""
    require_permission(user, P.MEETINGS_EDIT)
    existing = _todo_or_404(db, user, todo_id)
    protocol_id = access_service.repository.protocol_id_for_todo(db, todo_id=existing.id)
    # Standalone todos (protocol_id None) have no tracked-change concept in practice, but
    # guard consistently with patch/delete above rather than special-casing this endpoint.
    if protocol_id:
        protocol_service.get_protocol_or_404_not_frozen(db, protocol_id)
    if existing.pending_delete:
        # Endgültiges Löschen (auch der Kinder einer Sammelpendenz): dieselbe Bussen-Prüfung wie DELETE
        try:
            for item in [existing, *_collective_children(db, existing)]:
                todo_fine_service.ensure_may_change(db, item, actor_user_id=user.user_id, can_manage=user.can(P.FINES_MANAGE))
        except todo_fine_service.TodoFineError as exc:
            raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    block_id_before = existing.protocol_element_block_id
    _note_todos_change(db, protocol_id, block_id_before, user)
    try:
        result = service.accept_tracked_change(db, existing.id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Change could not be accepted") from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Todo not found")
    hard_deleted, block_id = result
    _broadcast_block_todos(db, protocol_id, block_id_before, user)
    if hard_deleted or block_id is None:
        return {"todo": None}
    todos = service.list_todos(db, block_id)
    todo_read = next((item for item in todos if item.id == todo_id), None)
    return {"todo": todo_read}


@router.delete("/protocol-todos/{todo_id}")
def delete_todo(
    todo_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    existing = _todo_or_404(db, user, todo_id)
    if todo_collective_service.is_submission_parent(existing) or (todo_collective_service.is_child(existing) and existing.submission_assignment_id is not None):
        # Die Sammelpendenz einer Abgabe und ihre Personen kommen aus der Abgabe: entfernt man sie
        # hier, legte der Abgleich sie neu an - Abgabefeld bzw. Abgabe in Abgaben ändern
        raise HTTPException(status_code=409, detail={"code": "todo_collective_submission_parent", "message": _COLLECTIVE_MESSAGES["todo_collective_submission_parent"]})
    protocol_id = access_service.repository.protocol_id_for_todo(db, todo_id=existing.id)
    # Standalone todos (protocol_id None) have no protocol at all.
    protocol = _get_protocol_or_404(db, protocol_id) if protocol_id else None
    track_changes_active = bool(protocol and protocol.status == "geplant" and protocol.track_changes_enabled)
    # Löschen beendet eine laufende Busse: nicht durch die gebüsste Person selbst. Eingefrorene
    # Bussen bleiben stehen (todo_fine.protocol_todo_id ON DELETE SET NULL, Snapshots).
    # Sammelpendenz: Löschen der Eltern-Pendenz löscht alle Kinder mit (ON DELETE CASCADE) - die
    # laufenden Bussen der Kinder zählen wie die eigenen (Security-Review 1.14, MEDIUM-1)
    affected = [existing, *_collective_children(db, existing)]
    try:
        for item in affected:
            todo_fine_service.ensure_may_change(db, item, actor_user_id=user.user_id, can_manage=user.can(P.FINES_MANAGE))
    except todo_fine_service.TodoFineError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    running_before = sum((todo_fine_service.running_amount(db, item) for item in affected), Decimal("0"))
    block_id_before = existing.protocol_element_block_id
    _note_todos_change(db, protocol_id, block_id_before, user)
    try:
        result = service.delete_todo(db, existing.id, track_changes_active=track_changes_active)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Todo could not be deleted") from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Todo not found")
    hard_deleted, block_id = result
    # App-Benachrichtigungen zur Pendenz: gegenstandslos (bei der löschenden Person gelesen)
    inbox_notifications.resolve_subject(db, tenant_id=existing.tenant_id, subject_type="todo", subject_ref=todo_id, actor_user_id=user.user_id)
    db.commit()
    audit.log(
        db, action="todo.deleted", actor=user, entity_type="protocol_todo", entity_id=existing.id,
        details={"running_fine_before": str(running_before)} if running_before else None,
    )
    _broadcast_block_todos(db, protocol_id, block_id_before, user)
    if hard_deleted or block_id is None:
        return {"pending_delete": False, "message": "Todo deleted", "todo": None}
    todos = service.list_todos(db, block_id)
    todo_read = next((item for item in todos if item.id == todo_id), None)
    return {"pending_delete": True, "message": "Todo pending delete", "todo": todo_read}


def _collective_children(db: Session, todo: ProtocolTodo) -> list[ProtocolTodo]:
    """Kinder einer Sammelpendenz (leer für jede andere Pendenz)."""
    return todo_collective_service.children(db, todo.id) if todo_collective_service.is_parent(todo) else []


def _todo_read(db: Session, todo_id: int) -> ProtocolTodoRead | None:
    """Aktuelle Leseform einer Pendenz (für die feldgenaue Konfliktprüfung)."""
    row = service.repository.get_row(db, todo_id)
    if row is None:
        return None
    service._prime_public_ids(db, [row])
    return service._row_to_todo_read(db, row)


# ── Sammelpendenz (1.14, todo_collective_service) ─────────────────────────────────────


def _collective_parent_response(db: Session, todo_id: int) -> TodoListItem:
    row = service.repository.get_row(db, todo_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Todo not found")
    service._prime_public_ids(db, [row])
    return service._row_to_list_item(db, row)


def _collective_people(db: Session, user: CurrentUser, public_ids: list[uuid.UUID]) -> list[int]:
    """Personen-IDs im Mandanten des Kontos auflösen; unbekannt und fremd ergeben dieselbe Antwort.
    Die Zuordnung zur Vorlage prüft der Service (validate_people)."""
    people: list[int] = []
    for public_id in dict.fromkeys(public_ids):
        resolved = public_id_service.resolve_internal_id(db, Participant, public_id, tenant_id=user.current_tenant_id)
        if resolved is None:
            raise HTTPException(status_code=400, detail={"code": "todo_assignee_unavailable", "message": _TODO_VALUE_ERRORS["Assigned participant is not available for this template"][1]})
        people.append(resolved)
    return people


def _collective_error(exc: todo_collective_service.CollectiveError) -> HTTPException:
    status_code = 400 if exc.code == "todo_assignee_unavailable" else 409
    message = _TODO_VALUE_ERRORS["Assigned participant is not available for this template"][1] if exc.code == "todo_assignee_unavailable" else str(exc)
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": message})


@router.post("/protocol-todos/{todo_id}/collective", response_model=TodoListItem)
def convert_todo_to_collective(
    todo_id: uuid.UUID,
    payload: TodoCollectiveCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """«In eine Sammelpendenz umwandeln»: aus einer gemeinsamen Pendenz wird eine Eltern-Pendenz mit
    einer eigenen Pendenz je Person (ohne participant_ids: die heutigen Verantwortlichen). Rechte wie
    das Ändern der Verantwortlichen (PATCH): meetings.edit und Leserecht; die gebüsste Person selbst
    braucht finances.manage (todo_fine_service.ensure_may_change)."""
    require_permission(user, P.MEETINGS_EDIT)
    existing = _todo_or_404(db, user, todo_id)
    people = _collective_people(db, user, payload.participant_ids) if payload.participant_ids is not None else None
    try:
        todo_fine_service.ensure_may_change(db, existing, actor_user_id=user.user_id, can_manage=user.can(P.FINES_MANAGE))
        protocol_id = access_service.repository.protocol_id_for_todo(db, todo_id=existing.id)
        _note_todos_change(db, protocol_id, existing.protocol_element_block_id, user)
        created = todo_collective_service.make_collective(db, existing, people, repository=service.repository, actor_user_id=user.user_id)
    except todo_fine_service.TodoFineError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    except todo_collective_service.CollectiveError as exc:
        # Alle Prüfungen laufen vor dem ersten Schreiben (make_collective) - nichts zurückzurollen
        raise _collective_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Todo could not be converted") from exc
    audit.log(
        db, action="todo.collective_created", actor=user, entity_type="protocol_todo", entity_id=existing.id,
        details={"origin": "convert", "people": len(created)},
    )
    _broadcast_block_todos(db, protocol_id, existing.protocol_element_block_id, user)
    return _collective_parent_response(db, existing.id)


@router.post("/protocol-todos/{todo_id}/collective/members", response_model=TodoListItem)
def add_collective_members(
    todo_id: uuid.UUID,
    payload: TodoCollectiveMemberAdd,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """«Person hinzufügen»: je Person eine neue, offene Pendenz in der Sammelpendenz."""
    require_permission(user, P.MEETINGS_EDIT)
    existing = _todo_or_404(db, user, todo_id)
    people = _collective_people(db, user, payload.participant_ids)
    collected = todo_submission_service.collective_assignment(db, existing)
    if collected is not None:
        # Eingesammelte Sammelpendenz: das neue Abgabefeld schreibt in die Abgabe (wie Einsammeln),
        # also Abgaben verwalten in Reichweite - vor jedem Schreiben (Security-Review 1.14, MEDIUM-1)
        require_permission(user, P.SUBMISSIONS_MANAGE)
        submission_reviewers.ensure_can_read(db, user, collected)
    try:
        protocol_id = access_service.repository.protocol_id_for_todo(db, todo_id=existing.id)
        if collected is not None:
            todo_submission_service.ensure_extendable(db, existing, collected, people)
        _note_todos_change(db, protocol_id, existing.protocol_element_block_id, user)
        created = todo_collective_service.add_members(
            db, existing, people, repository=service.repository, actor_user_id=user.user_id, commit=collected is None,
        )
        if collected is not None:
            # Kinder und Abgabefelder in einem Commit (extend_collective committet)
            todo_submission_service.extend_collective(db, existing, created)
    except todo_submission_service.TodoSubmissionError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status_code, detail={"code": exc.code, "message": str(exc)}) from exc
    except todo_collective_service.CollectiveError as exc:
        raise _collective_error(exc) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail={"code": "todo_invalid", "message": "Die Person konnte nicht hinzugefügt werden."}) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Todo could not be updated") from exc
    if created:
        audit.log(
            db, action="todo.collective_members_added", actor=user, entity_type="protocol_todo", entity_id=existing.id,
            details={"people": len(created)},
        )
    _broadcast_block_todos(db, protocol_id, existing.protocol_element_block_id, user)
    return _collective_parent_response(db, existing.id)


@router.post("/protocol-todos/{todo_id}/collective/close", response_model=TodoListItem)
def close_collective(
    todo_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """«Offene abbrechen und abschliessen»: alle noch offenen Pendenzen der Sammelpendenz abbrechen;
    die Sammelpendenz schliesst danach von selbst (Trigger). Jede Pendenz läuft durch
    ProtocolTodoService.update_todo (Bussen, Meldungen, Audit wie beim Abbrechen von Hand)."""
    require_permission(user, P.MEETINGS_EDIT)
    existing = _todo_or_404(db, user, todo_id)
    if not todo_collective_service.is_parent(existing):
        raise HTTPException(status_code=409, detail={"code": "todo_not_collective", "message": "Diese Pendenz ist keine Sammelpendenz."})
    if todo_collective_service.is_submission_parent(existing):
        # Abgabefelder schliesst man in Abgaben; abgebrochene Pendenzen öffnete der Abgleich wieder
        raise HTTPException(status_code=409, detail={"code": "todo_collective_submission_parent", "message": _COLLECTIVE_MESSAGES["todo_collective_submission_parent"]})
    cancelled_id = todo_status_service.status_id_for(db, "cancelled")
    open_children = todo_collective_service.open_children(db, existing.id)
    open_status_ids = {todo_status_service.status_id_for(db, code) for code in ("open", "in_progress")}
    can_manage_fines = user.can(P.FINES_MANAGE)
    try:
        # Erst alle prüfen (gebüsste Person selbst), dann schreiben
        for child in open_children:
            todo_fine_service.ensure_may_change(db, child, actor_user_id=user.user_id, can_manage=can_manage_fines)
    except todo_fine_service.TodoFineError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    protocol_id = access_service.repository.protocol_id_for_todo(db, todo_id=existing.id)
    _note_todos_change(db, protocol_id, existing.protocol_element_block_id, user, writes_content=False)  # nur Status
    try:
        for child in open_children:
            # Zeile sperren und frisch lesen: wurde die Person inzwischen erledigt (oder abgebrochen),
            # bleibt das so - sonst würde ihre Erledigung samt eingefrorener Busse überschrieben
            db.refresh(child, with_for_update=True)
            if child.todo_status_id not in open_status_ids:
                continue
            previous_status_id = child.todo_status_id
            service.update_todo(
                db, child.id, ProtocolTodoUpdate(todo_status_id=cancelled_id), actor_user_id=user.user_id, can_manage_fines=can_manage_fines,
            )
            audit.log(
                db, action="todo.status_changed", actor=user, entity_type="protocol_todo", entity_id=child.id,
                details={"from_status_id": previous_status_id, "to_status_id": cancelled_id, "origin": "collective_close"},
            )
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Todo could not be updated") from exc
    audit.log(
        db, action="todo.collective_closed", actor=user, entity_type="protocol_todo", entity_id=existing.id,
        details={"cancelled": len(open_children)},
    )
    _broadcast_block_todos(db, protocol_id, existing.protocol_element_block_id, user)
    return _collective_parent_response(db, existing.id)


# ── Erinnern und eigene Frist je Person (1.16 T1) ─────────────────────────────────────


@router.get("/protocol-todos/{todo_id}/reminder", response_model=TodoReminderStatus)
def todo_reminder_status(
    todo_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Stand für «Erinnern» im Pendenz-Popup (1.18, Design «Pendenz Erinnern»): die Personen, die
    sich erinnern liessen, je mit Kanälen nach ihren Benachrichtigungs-Einstellungen, zuletzt
    erinnert und ab wann wieder möglich, dazu die letzte Erinnerung. Rechte wie «Erinnern»
    (meetings.edit, Pendenz lesbar). Personen einer Sammelpendenz nur, wenn die Eltern-Pendenz selbst
    lesbar ist (sie ist die Pendenz dieser Anfrage). Gedrosselt je Person (einige Abfragen je
    Empfänger, Security-Review 1.18)."""
    require_permission(user, P.MEETINGS_EDIT)
    from app.core.rate_limit import enforce_rate_limit

    enforce_rate_limit(f"todo-reminder-status:{user.user_id}", limit=todo_reminder_service.STATUS_REQUESTS_PER_HOUR, period_seconds=3600)
    existing = _todo_or_404(db, user, todo_id)
    result = todo_reminder_service.status(db, existing, actor_user_id=user.user_id)
    person_ids = public_id_service.resolve_public_ids(db, Participant, [item.participant_id for item in result.recipients])
    return TodoReminderStatus(
        released=result.released,
        recipients=[
            TodoReminderRecipient(
                participant_id=person_ids[item.participant_id], name=item.name, is_self=item.is_self, channels=list(item.channels),
                last_reminded_at=item.last_reminded_at, available=item.available, retry_at=item.retry_at,
            )
            for item in result.recipients if item.participant_id in person_ids
        ],
        last_reminded_at=result.last_reminded_at,
        last_reminded_by=result.last_reminded_by,
        last_reminded_by_self=result.last_reminded_by_id is not None and result.last_reminded_by_id == user.user_id,
        last_reminded_names=result.last_reminded_names,
    )


@router.post("/protocol-todos/{todo_id}/remind", response_model=TodoReminderResult)
def remind_todo(
    todo_id: uuid.UUID,
    payload: TodoReminderRequest | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """«Erinnern» (Entscheid 8, 12.12.2026), fester Text: an der Pendenz einer Person der Sammelpendenz
    diese Person, an der Sammelpendenz «alle Offenen», an einer gewöhnlichen Pendenz ihre
    Verantwortlichen. Rechte wie das Bearbeiten (meetings.edit, Leserecht). Je Pendenz und Person
    höchstens einmal in 24 h, je Organisation 200 pro Tag (todo_reminder_service): sonst 429 mit
    ``retry_at``. Audit ``todo.reminded`` ohne Namen."""
    require_permission(user, P.MEETINGS_EDIT)
    from app.core.rate_limit import enforce_rate_limit

    enforce_rate_limit(f"todo-remind:{user.user_id}", limit=todo_reminder_service.REQUESTS_PER_HOUR, period_seconds=3600)
    existing = _todo_or_404(db, user, todo_id)
    only: set[int] | None = None
    if payload is not None and payload.participant_ids is not None:
        # Auswahl im Popover (1.18): nur Personen des eigenen Mandanten; fremde/unbekannte fallen weg,
        # und remind() nimmt ohnehin nur Ziele dieser Pendenz
        only = set(public_id_service.resolve_internal_ids(db, Participant, payload.participant_ids, tenant_id=user.current_tenant_id).values())
    try:
        result = todo_reminder_service.remind(db, existing, actor_user_id=user.user_id, only=only)
        db.commit()
    except todo_reminder_service.ReminderError as exc:
        # Nichts geschrieben: remind wirft nur, wenn keine Erinnerung entstanden ist
        status_code = 429 if exc.code in ("todo_reminder_too_soon", "todo_reminder_limit") else 409
        detail = {"code": exc.code, "message": str(exc)}
        if exc.retry_at is not None:
            detail["retry_at"] = exc.retry_at.isoformat()
        raise HTTPException(status_code=status_code, detail=detail) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Reminder could not be sent") from exc
    scope = "open" if todo_collective_service.is_parent(existing) else "person" if todo_collective_service.is_child(existing) else "todo"
    audit.log(
        db, action="todo.reminded", actor=user, entity_type="protocol_todo", entity_id=existing.id,
        details={"scope": scope, "selected": only is not None, "reminded": result.reminded, "too_soon": result.too_soon, "limited": result.limited},
    )
    parent_id = existing.id if todo_collective_service.is_parent(existing) else existing.parent_id
    # Personen der Sammelpendenz nur zurück, wenn die Eltern-Pendenz selbst lesbar ist (Security-Review 1.16 T1)
    readable = parent_id is not None and access_service.can_read_todo(db, user, parent_id)
    return TodoReminderResult(
        reminded=result.reminded, too_soon=result.too_soon, limited=result.limited, retry_at=result.retry_at,
        todo=_collective_parent_response(db, parent_id) if readable else None,
    )


def _visible_parent_id(db: Session, user: CurrentUser, parent_id: int, child_id: int) -> int:
    """Antwort nach «Frist ändern»: die Sammelpendenz mit allen Personen nur, wenn die Eltern-Pendenz
    lesbar ist; sonst die Pendenz der Person (keine Namen anderer, Security-Review 1.16 T1)."""
    return parent_id if access_service.can_read_todo(db, user, parent_id) else child_id


@router.put("/protocol-todos/{todo_id}/own-due", response_model=TodoListItem)
def set_todo_own_due(
    todo_id: uuid.UUID,
    payload: TodoOwnDueUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Eigene Frist einer Person der Sammelpendenz (Entscheid 9, 12.12.2026): nur ein Datum, nur
    Bearbeitende (meetings.edit wie PATCH). ``due_date: null`` = zurück auf die gemeinsame Frist.
    Busse und Erinnerung folgen danach der Frist der Person. Die gebüsste Person selbst braucht
    finances.manage (todo_fine_service.ensure_may_change). Antwort: die Sammelpendenz."""
    require_permission(user, P.MEETINGS_EDIT)
    existing = _todo_or_404(db, user, todo_id)
    previous = existing.due_date.isoformat() if existing.due_date else None
    if existing.assigned_participant_id == user.user_id and not user.can(P.FINES_MANAGE):
        # Die eigene Frist schiebt man nicht selbst hinaus (Busse/Erinnerung folgen ihr) - wie die
        # Sperre für laufende Bussen nur mit «Finanzen verwalten» (Security-Review 1.16 T1)
        raise HTTPException(status_code=409, detail={"code": "todo_own_due_self", "message": "Die eigene Frist ändert jemand anderes."})
    try:
        todo_collective_service.ensure_own_due_allowed(db, existing)
        todo_fine_service.ensure_may_change(db, existing, actor_user_id=user.user_id, can_manage=user.can(P.FINES_MANAGE))
        protocol_id = access_service.repository.protocol_id_for_todo(db, todo_id=existing.id)
        _note_todos_change(db, protocol_id, existing.protocol_element_block_id, user)
        parent = todo_collective_service.set_own_due(db, existing, payload.due_date)
        db.commit()
    except todo_fine_service.TodoFineError as exc:
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    except todo_collective_service.CollectiveError as exc:
        raise _collective_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Todo could not be updated") from exc
    audit.log(
        db, action="todo.own_due_set", actor=user, entity_type="protocol_todo", entity_id=existing.id,
        details={"from": previous, "to": payload.due_date.isoformat() if payload.due_date else None, "own": payload.due_date is not None},
    )
    _broadcast_block_todos(db, protocol_id, existing.protocol_element_block_id, user)
    return _collective_parent_response(db, _visible_parent_id(db, user, parent.id, existing.id))
