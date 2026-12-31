import json
import logging
import uuid

from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from redis.exceptions import RedisError

from app.core.db import get_db
from app.core.element_types import element_type_code
from app.core.redis_client import get_redis_sync
from app.core.permissions import P
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user, permission_denied, require_permission
from app.models import ElementDefinition, Event, ListDefinition, Participant, Protocol, ProtocolElement, ProtocolElementBlock, TemplateElement, TemplateElementBlock
from app.schemas.protocol import (
    AttendanceStatusUpdate,
    MatrixCellsUpdate,
    ProtocolBlockChangeRead,
    ProtocolElementBlockCreate,
    ProtocolElementBlockFromEventCreate,
    ProtocolElementBlockOrderRead,
    ProtocolElementBlockOrderUpdate,
    ProtocolElementBlockRead,
    ProtocolElementBlockSettingsUpdate,
    ProtocolElementBlockUpdate,
    ProtocolElementCreate,
    ProtocolElementOrderEntry,
    ProtocolElementOrderRead,
    ProtocolElementOrderUpdate,
    ProtocolElementRead,
    ProtocolElementUpdate,
    ProtocolTextRead,
    ProtocolTextUpdate,
)
from app.services.event_visibility import event_level_cap_for_protocol, event_read_scope
from app.services import block_config_ids, field_values, list_columns, list_snapshot_service, public_id_service
from app.services.snapshot_reference_ids import (
    normalize_attendance_entries,
    normalize_list_snapshot_refs,
    participant_display_names,
    snapshot_reference_ids,
    translate_attendance_entries,
    translate_list_snapshot_refs,
    translate_participant_refs,
)
from app.services.block_config_shape import BlockConfigShapeError, check_block_config_shape
from app.services.autosave_service import AutosaveService, TextConflictError
from app.services.access_service import AccessService
from app.services import collab_events, linked_todo, protocol_block_event, todo_collective_service, todo_fine_service
from app.services import circle_source_matrix, people_block_service
from app.services.audit_service import AuditService
from app.services.event_service import EventService
from app.services.submission_service import SubmissionService
from app.services.task_package_service import sync_packages_after_change
from app.services import photo_event_link_service
from app.services.collaboration_service import cell_field_key, conflicting_cell_lock_holder_sync, conflicting_lock_holder_sync
from app.services.field_conflicts import raise_on_conflict
from app.documents.locking import lock_row as _lock_row
from app.services.fine_tariff_service import attendance_fine_values, keep_stored_fines_flag
from app.services.protocol_element_service import BlockConfigConflict
from app.services.protocol_element_service import ProtocolElementService
from app.services.protocol_agenda_service import AgendaError, OrderConflict, ProtocolAgendaService, ordered_elements
from app.services.protocol_service import ProtocolService
from app.services.protocol_block_service import (
    EVENT_DISPLAY_KEYS,
    LIST_SETTING_KEYS,
    TITLE_MAX_LENGTH,
    BlockError,
    BlockOrderConflict,
    ProtocolBlockService,
    clean_event_fields,
    linkable_events,
)
from app.schemas.event import EventCreate, EventRead
from app.core.swiss_date import swiss_today
from app.services.element_config import EventFilterConfig
from app.services.responsible_label_service import resolve_display_section_title

router = APIRouter()
autosave_service = AutosaveService()
service = ProtocolElementService()
protocol_service = ProtocolService()
access_service = AccessService()
agenda_service = ProtocolAgendaService()
block_service = ProtocolBlockService()
event_service = EventService()
submission_service = SubmissionService()
audit = AuditService()

# Rate-Limits der Traktanden-Bearbeitung je Konto (Editor 1a): grosszügig für normales Arbeiten,
# begrenzt nur Skripte/Schleifen (jede Anfrage nummeriert alle Traktanden neu).
AGENDA_ADD_LIMIT_PER_MINUTE = 60
AGENDA_ORDER_LIMIT_PER_MINUTE = 120


def _agenda_error(exc: AgendaError) -> HTTPException:
    """Erwartete Ablehnungen der Traktanden-Bearbeitung: Eingabe 422, unbekannter Vorgänger 404
    (wie fremde IDs), sonst Zustandskonflikt 409."""
    if exc.code in {"title_required", "title_too_long", "duplicate_ids"}:
        status_code = 422
    elif exc.code == "anchor_not_found":
        status_code = 404
    else:
        status_code = 409
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": exc.message})


def _broadcast_agenda_changed(
    db: Session, protocol_id: int, action: str, element_public_id: uuid.UUID | None, user: CurrentUser
) -> None:
    """Andere offene Editoren über Traktanden-Änderungen informieren (Editor 1a, WS-Typ
    agenda_changed): aktuelle Reihenfolge mit, damit «reordered» ohne Neuladen geht. Seit 1.7 mit
    Revision (collab_events); die Änderung muss vor dem Commit mit note_change vermerkt sein."""
    collab_events.publish(db, protocol_id, {
        "type": "agenda_changed",
        "action": action,
        "element_id": str(element_public_id) if element_public_id else None,
        "element_ids": [str(element.public_id) for element in ordered_elements(db, protocol_id)],
        "user_id": str(user.user_public_id),
        "display_name": user.display_name,
    })


def _writable_protocol_or_404(db: Session, user: CurrentUser, protocol_id: uuid.UUID) -> Protocol:
    """Schreibrouten auf ein ganzes Protokoll: Mandant (tenant-gescopter Lookup), Leserecht
    (sonst 404, kein Existenz-Orakel) und nicht abgeschlossen (409)."""
    protocol = public_id_service.get_by_public_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
    if protocol is None or not access_service.can_read_protocol(db, user, protocol.id):
        raise HTTPException(status_code=404, detail="Protocol not found")
    return protocol_service.get_protocol_or_404_not_frozen(db, protocol.id)


def _broadcast_block_update(db: Session, protocol_id: int, read: ProtocolElementBlockRead, user: CurrentUser | None) -> None:
    """Bestätigte Blockkonfiguration an alle offenen Editoren (Collaboration 1.7: der Server
    verteilt, nicht mehr der Client). Format wie bisher (field_update «block-<public_id>»), damit
    auch ältere Clients es verstehen; dazu revision und origin_connection_id (collab_events).

    Gleicher Inhalt wie die REST-Antwort (_block_to_read): öffentliche IDs, übersetzte
    Teilnehmer-Referenzen und config_version (CONC-005). ``user=None``: Änderung von ausserhalb des
    Protokolls (Vorlage), auch eigene Tabs übernehmen sie."""
    collab_events.publish(db, protocol_id, {
        "type": "field_update",
        "field_key": f"block-{read.id}",
        # Mit Blocktitel (1.16: Titel am Ort ändern), damit offene Editoren ihn sofort zeigen
        "patch": {
            "configuration_snapshot_json": read.configuration_snapshot_json,
            "config_version": read.config_version,
            "block_title_snapshot": read.block_title_snapshot,
        },
        "user_id": str(user.user_public_id) if user is not None else None,
        "display_name": user.display_name if user is not None else None,
    })


def _note_block_change(db: Session, protocol_id: int, block: ProtocolElementBlock, kind: str, user: CurrentUser) -> None:
    collab_events.note_change(
        db, protocol_id, kind, actor_user_id=user.user_id, element_id=block.protocol_element_id, block_id=block.id
    )


def broadcast_template_block_config(db: Session, block: ProtocolElementBlock, user: CurrentUser) -> None:
    """Block-Konfiguration, die eine Vorlagenänderung angepasst hat (z. B. Feldanordnung «aus
    Termin», element_definition_service.propagate_source_fields), an offene Editoren des Protokolls.
    Ohne Nutzer-ID: die Änderung stammt nicht aus diesem Protokoll, also sollen auch eigene Tabs mit
    dem Protokoll sie übernehmen."""
    read = _block_to_read(db, block)
    element = db.get(ProtocolElement, block.protocol_element_id)
    collab_events.publish(db, element.protocol_id, {
        "type": "field_update",
        "field_key": f"block-{read.id}",
        "patch": {"configuration_snapshot_json": read.configuration_snapshot_json, "config_version": read.config_version},
        "user_id": None,
        "display_name": user.display_name,
    })


def _ensure_readable_protocol_or_404(db: Session, user: CurrentUser, protocol_id: int | None, detail: str) -> None:
    """Wie access_service.ensure_can_read_protocol, aber mit 404 statt 403: Wer ein Protokoll
    (z. B. einen Entwurf) nicht lesen darf, erfährt auch nicht, dass es existiert
    (SECURITY-RULES 1.6). Mandant, Entwurfsrecht und Teilnehmer-Zuordnung prüft can_read_protocol."""
    if protocol_id is None or not access_service.can_read_protocol(db, user, protocol_id):
        raise HTTPException(status_code=404, detail=detail)


def _block_and_protocol_or_404(db: Session, user: CurrentUser, protocol_element_block_id: uuid.UUID):
    """Shared guard for the list-snapshot/text/config routes below: resolves the block + its
    protocol, 404s if either is missing/inaccessible, 409s if the protocol is already
    abgeschlossen (permanently frozen, edits/refresh/undo no longer apply). The 404/409
    protocol check itself lives on ProtocolService so app/api/routes/todos.py can share the
    exact same logic for todos, which hang off a protocol_id rather than a block."""
    block = public_id_service.get_by_public_id(
        db, ProtocolElementBlock, protocol_element_block_id, tenant_id=user.current_tenant_id
    )
    if block is None:
        raise HTTPException(status_code=404, detail="Protocol element block not found")
    protocol_id = access_service.repository.protocol_id_for_block(db, protocol_element_block_id=block.id)
    _ensure_readable_protocol_or_404(db, user, protocol_id, "Protocol element block not found")
    protocol = protocol_service.get_protocol_or_404_not_frozen(db, protocol_id)
    return block, protocol


def _ensure_protocol_still_open(db: Session, protocol_id: int) -> None:
    """Gegen gleichzeitiges Abschliessen: Protokollzeile bis zum Commit teilen (FOR SHARE wartet auf
    einen laufenden Abschluss und hält einen späteren auf) und den Status danach erneut prüfen.
    _block_and_protocol_or_404 liest ihn ohne Sperre - sonst änderte eine Anfrage, die genau während
    des Abschlusses läuft, noch das abgeschlossene Protokoll."""
    status = db.scalar(select(Protocol.status).where(Protocol.id == protocol_id).with_for_update(read=True))
    if status is None or status == "abgeschlossen":
        raise HTTPException(status_code=409, detail="Protocol is already abgeschlossen")


def _ensure_block_not_locked_by_other(protocol_id: int, block_public_id: uuid.UUID, user: CurrentUser) -> None:
    """The collaboration WS layer's Redis field lock (field_key `block-<id>`, same format
    collaboration_ws.py's field_update handler now itself enforces before broadcasting) used
    to be purely cosmetic here - a client that skipped the WS lock entirely (or never opened
    it at all) could still PATCH/PUT straight through with no server-side check. This closes
    that gap for the two endpoints that do the actual field write (config PATCH, text PUT):
    reject with 409 only if a *different* user demonstrably holds the lock right now. A write
    proceeds normally when nobody holds it - most writes never acquire a lock at all (matrix
    row/column edits, attendance batch edits, anything outside the click-to-edit text/config
    fields) and must keep working - or when the caller itself is the holder."""
    try:
        holder = conflicting_lock_holder_sync(
            # Der Editor sperrt mit der öffentlichen Block-ID (`block-<public_id>`); mit der
            # internen ID fand diese Prüfung die Sperre nie.
            get_redis_sync(), protocol_id, f"block-{block_public_id}", user.user_id
        )
    except RedisError:
        # Die Feldsperren sind eine Komfortschicht der Live-Bearbeitung, nicht die Quelle der
        # Wahrheit (dafür gibt es expected_content/config_version). Ist Redis nicht erreichbar,
        # wird gespeichert statt mit 500 abzubrechen (Concurrency-Audit CONC-011).
        logging.getLogger(__name__).warning("Feldsperre für Block %s nicht prüfbar (Redis)", block_public_id, exc_info=True)
        return
    if holder is not None:
        raise HTTPException(
            status_code=409,
            detail=f"Wird gerade von {holder.get('display_name', 'einer anderen Person')} bearbeitet",
        )


def _block_to_read(db: Session, block) -> ProtocolElementBlockRead:
    element = db.get(ProtocolElement, block.protocol_element_id)
    protocol = db.get(Protocol, element.protocol_id)
    config = linked_todo.public_config(dict(block.configuration_snapshot_json or {}))
    if element_type_code(block.element_type_id) == "attendance":
        config.update(attendance_fine_values(db, config, protocol.tenant_id, protocol.template_id))
    config = translate_attendance_entries(db, config, protocol.tenant_id)
    config = translate_participant_refs(db, config, protocol.tenant_id)
    config = translate_list_snapshot_refs(db, config, protocol.tenant_id)
    return ProtocolElementBlockRead(
        id=block.public_id,
        protocol_element_id=public_id_service.resolve_public_id(db, ProtocolElement, block.protocol_element_id),
        template_element_block_id=public_id_service.resolve_public_id(db, TemplateElementBlock, block.template_element_block_id)
        if block.template_element_block_id is not None
        else None,
        element_definition_id=public_id_service.resolve_public_id(db, ElementDefinition, block.element_definition_id)
        if block.element_definition_id is not None
        else None,
        element_type_id=block.element_type_id,
        render_type_id=block.render_type_id,
        element_type_code=None,
        render_type_code=None,
        config_version=block.config_version,
        title_snapshot=block.title_snapshot,
        display_title_snapshot=block.display_title_snapshot,
        description_snapshot=block.description_snapshot,
        block_title_snapshot=block.block_title_snapshot,
        is_editable_snapshot=block.is_editable_snapshot,
        allows_multiple_values_snapshot=block.allows_multiple_values_snapshot,
        sort_index=block.sort_index,
        render_order=block.render_order,
        is_required_snapshot=block.is_required_snapshot,
        is_visible_snapshot=block.is_visible_snapshot,
        export_visible_snapshot=block.export_visible_snapshot,
        configuration_snapshot_json=config,
        public_reference_ids=snapshot_reference_ids(db, config, protocol.tenant_id),
        participant_names=participant_display_names(db, config, protocol.tenant_id),
        text_content=None,
        display_compiled_text=None,
        display_snapshot_json={},
        origin=block.origin,
        config_customized=block.config_customized,
    )


@router.get("/protocols/{protocol_id}/elements", response_model=list[ProtocolElementRead])
def list_protocol_elements(
    protocol_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_READ)
    protocol = public_id_service.get_by_public_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
    if protocol is None:
        raise HTTPException(status_code=404, detail="Protocol not found")
    access_service.ensure_can_read_protocol(db, user, protocol.id)
    # «Pro Pendenz»: verknüpfte Pendenz nur, wenn die Person sie sehen darf (linked_todo)
    return service.list_protocol_elements(db, protocol.id, todo_scope=access_service.todo_read_scope(db, user))


@router.get("/protocols/{protocol_id}/block-changes", response_model=list[ProtocolBlockChangeRead])
def list_protocol_block_changes(
    protocol_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Letzte Änderung je Block aus dem Änderungsverlauf (Migration 0284): Person, Zeit, Art - ohne
    Inhalte. Gleiche Prüfungen wie die Elemente (meetings.read, Leserecht am Protokoll; fremde
    oder unbekannte Protokolle 404)."""
    require_permission(user, P.MEETINGS_READ)
    protocol = public_id_service.get_by_public_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
    if protocol is None or not access_service.can_read_protocol(db, user, protocol.id):
        raise HTTPException(status_code=404, detail="Protocol not found")
    rows = db.execute(
        text(
            """
            SELECT DISTINCT ON (l.protocol_element_block_id)
                   b.public_id AS block_id, e.public_id AS element_id, l.kind, l.created_at, u.display_name, l.revision
            FROM protocol_change_log l
            JOIN protocol_element_block b ON b.id = l.protocol_element_block_id
            JOIN protocol_element e ON e.id = b.protocol_element_id AND e.protocol_id = l.protocol_id
            LEFT JOIN app_user u ON u.id = l.actor_user_id
            WHERE l.protocol_id = :protocol_id AND l.tenant_id = :tenant_id
            ORDER BY l.protocol_element_block_id, l.revision DESC, l.id DESC
            """
        ),
        {"protocol_id": protocol.id, "tenant_id": protocol.tenant_id},
    ).all()
    return [
        ProtocolBlockChangeRead(
            block_id=row.block_id, element_id=row.element_id, kind=row.kind, changed_at=row.created_at,
            changed_by=row.display_name, revision=row.revision,
        )
        for row in rows
    ]


@router.post("/protocols/{protocol_id}/elements", response_model=ProtocolElementRead, status_code=201)
def create_protocol_element(
    protocol_id: uuid.UUID,
    payload: ProtocolElementCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Traktandum nur in diesem Protokoll (Editor 1a): ohne Vorlagenbezug, mit leerem Textblock.
    Die Vorlage bleibt unverändert, der Vorlagen-Abgleich löscht den Punkt nicht."""
    require_permission(user, P.MEETINGS_EDIT)
    enforce_rate_limit(f"protocol-agenda-add:{user.user_id}", limit=AGENDA_ADD_LIMIT_PER_MINUTE, period_seconds=60)
    protocol = _writable_protocol_or_404(db, user, protocol_id)
    after_internal_id: int | None = None
    if payload.after_element_id is not None:
        anchor = public_id_service.get_by_public_id(db, ProtocolElement, payload.after_element_id, tenant_id=user.current_tenant_id)
        if anchor is None or anchor.protocol_id != protocol.id:
            raise HTTPException(status_code=404, detail="Protocol element not found")
        after_internal_id = anchor.id
    try:
        element = agenda_service.add_element(db, protocol, title=payload.title, after_element_id=after_internal_id)
        collab_events.note_change(db, protocol.id, "element_added", actor_user_id=user.user_id, element_id=element.id)
        db.commit()
    except AgendaError as exc:
        # Erwartet und vor jedem Schreiben geprüft; get_db beendet die Transaktion
        raise _agenda_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Protocol element could not be created") from exc
    element_public_id = element.public_id
    _broadcast_agenda_changed(db, protocol.id, "added", element_public_id, user)
    created = next((
        read for read in service.list_protocol_elements(db, protocol.id, todo_scope=access_service.todo_read_scope(db, user))
        if read.id == element_public_id
    ), None)
    if created is None:
        raise HTTPException(status_code=404, detail="Protocol element not found")
    return created


@router.put("/protocols/{protocol_id}/element-order", response_model=ProtocolElementOrderRead)
def put_protocol_element_order(
    protocol_id: uuid.UUID,
    payload: ProtocolElementOrderUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Atomares Sortieren (Editor 1a): vollständige Reihenfolge in einer Transaktion statt n
    PATCHes. 409 order_conflict mit der aktuellen Reihenfolge, wenn der Client von einem
    veralteten Stand ausging."""
    require_permission(user, P.MEETINGS_EDIT)
    enforce_rate_limit(f"protocol-agenda-order:{user.user_id}", limit=AGENDA_ORDER_LIMIT_PER_MINUTE, period_seconds=60)
    protocol = _writable_protocol_or_404(db, user, protocol_id)
    try:
        ordered = agenda_service.reorder(
            db, protocol, element_ids=payload.element_ids, expected_element_ids=payload.expected_element_ids
        )
        result = ProtocolElementOrderRead(
            element_ids=[element.public_id for element in ordered],
            elements=[ProtocolElementOrderEntry(id=element.public_id, sort_index=element.sort_index) for element in ordered],
        )
        collab_events.note_change(db, protocol.id, "element_order", actor_user_id=user.user_id)
        db.commit()
    except OrderConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "order_conflict",
                "message": "Die Reihenfolge wurde inzwischen geändert",
                "element_ids": [str(public_id) for public_id in exc.current],
            },
        ) from None
    except AgendaError as exc:
        # Erwartet und vor jedem Schreiben geprüft; get_db beendet die Transaktion
        raise _agenda_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Order could not be saved") from exc
    _broadcast_agenda_changed(db, protocol.id, "reordered", None, user)
    return result


@router.patch("/protocol-elements/{protocol_element_id}", response_model=ProtocolElementRead)
def patch_protocol_element(
    protocol_element_id: uuid.UUID,
    payload: ProtocolElementUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    element = public_id_service.get_by_public_id(db, ProtocolElement, protocol_element_id, tenant_id=user.current_tenant_id)
    if element is None:
        raise HTTPException(status_code=404, detail="Protocol element not found")
    protocol_id = access_service.repository.protocol_id_for_element(db, protocol_element_id=element.id)
    _ensure_readable_protocol_or_404(db, user, protocol_id, "Protocol element not found")
    frozen_checked = protocol_service.get_protocol_or_404_not_frozen(db, protocol_id)
    fields = payload.model_fields_set - {"expected"}
    if payload.expected is not None and payload.section_name_snapshot is not None and "section_name_snapshot" in payload.expected:
        # Collaboration 1.7: Titel feldgenau statt «last write wins», unter Zeilensperre bis zum Commit.
        # Der Editor kennt den angezeigten Titel (mit Verantwortlichen aus der Liste): gilt ebenfalls
        # als «unverändert».
        element = _lock_row(db, element)
        stored = element.section_name_snapshot
        base = payload.expected["section_name_snapshot"]
        if base == resolve_display_section_title(db, element, frozen_checked.status, frozen_checked.tenant_id):
            base = stored
        raise_on_conflict(
            {"section_name_snapshot": stored}, {"section_name_snapshot": base},
            {"section_name_snapshot": payload.section_name_snapshot},
            changed_by=collab_events.last_actor_name(db, protocol_id, element_id=element.id, kinds=("element_renamed",)),
        )
    if payload.section_name_snapshot is not None:
        change_kind, agenda_action = "element_renamed", "renamed"
    elif payload.is_visible_snapshot is not None:
        change_kind, agenda_action = "element_visibility", "visibility"
    elif fields & {"sort_index", "section_order_snapshot"}:
        change_kind, agenda_action = "element_order", "reordered"
    else:
        # Übrige Felder (Exportsichtbarkeit, Verantwortliche ...): Empfänger laden die Titel neu
        change_kind, agenda_action = "element_updated", "renamed"
    if fields:
        collab_events.note_change(db, protocol_id, change_kind, actor_user_id=user.user_id, element_id=element.id)
    try:
        protocol_element = service.update_protocol_element(db, element.id, payload)
    except AgendaError as exc:
        # Erwartet und vor jedem Schreiben geprüft; get_db beendet die Transaktion
        raise _agenda_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Protocol element could not be updated") from exc
    if protocol_element is None:
        raise HTTPException(status_code=404, detail="Protocol element not found")
    protocol = protocol_service.get_protocol(db, protocol_element.protocol_id)
    if fields:
        _broadcast_agenda_changed(
            db, protocol.id, agenda_action, None if agenda_action == "reordered" else protocol_element.public_id, user
        )
    return ProtocolElementRead(
        id=protocol_element.public_id,
        protocol_id=public_id_service.resolve_public_id(db, Protocol, protocol_element.protocol_id),
        template_element_id=public_id_service.resolve_public_id(db, TemplateElement, protocol_element.template_element_id)
        if protocol_element.template_element_id is not None
        else None,
        sort_index=protocol_element.sort_index,
        section_name_snapshot=resolve_display_section_title(db, protocol_element, protocol.status if protocol else "", protocol.tenant_id if protocol else None),
        section_order_snapshot=protocol_element.section_order_snapshot,
        is_required_snapshot=protocol_element.is_required_snapshot,
        is_visible_snapshot=protocol_element.is_visible_snapshot,
        export_visible_snapshot=protocol_element.export_visible_snapshot,
        origin=protocol_element.origin,
        template_title=protocol_element.template_title_snapshot,
        visibility_customized=protocol_element.visibility_customized,
        blocks=[],
    )


_TODO_LINK_KEYS = ("repeat_source_type", "repeat_source_id", "sync_target_field")


def _todo_link(config: dict | None) -> tuple[str, ...]:
    config = config or {}
    return tuple("" if config.get(key) is None else str(config.get(key)) for key in _TODO_LINK_KEYS)


def _ensure_todo_link_allowed(db: Session, user: CurrentUser, protocol: Protocol, stored: dict | None, new: dict) -> None:
    """«Pro Pendenz»-Verknüpfung (repeat_source_type/-id, sync_target_field) per PATCH ändern: nur auf
    eine Pendenz, die die Person sieht, aus einem Protokoll derselben Vorlage (linked_todo.linkable).
    Unveränderte Werte (der Editor schickt die ganze Konfiguration) prüft das nicht erneut - Lesen und
    Schreiben prüfen die Sichtbarkeit ohnehin bei jedem Zugriff. Fremde, unsichtbare und unbekannte
    Pendenzen ergeben dieselbe Antwort (SECURITY-RULES 1.6)."""
    if _todo_link(new) == _todo_link(stored) or str(new.get("repeat_source_type") or "") != "todo":
        return
    raw_id = new.get("repeat_source_id")
    if raw_id is None:
        return
    todo_id = int(raw_id) if str(raw_id).isascii() and str(raw_id).isdigit() else None
    if todo_id is None or not linked_todo.linkable(db, access_service.todo_read_scope(db, user), protocol=protocol, todo_id=todo_id):
        raise HTTPException(status_code=400, detail={"code": "invalid_block_config", "message": "Linked todo is not available"})


def _ensure_finance_account_allowed(db: Session, user: CurrentUser, stored: dict | None, new: dict) -> None:
    """Konto eines Finanzblocks (finance_account_id) per PATCH ändern: nur mit finances.read. Abgeschlossene
    Protokolle zeigen ihre Finanzblöcke allen Lesern (Nutzerentscheid 1.12.2) - wer nur Sitzungen
    bearbeiten darf, soll darum kein anderes Konto eintragen können. Unverändert (der Editor schickt die
    ganze Konfiguration): keine Prüfung."""
    value = new.get("finance_account_id")
    if value is None or user.can(P.FINANCES_READ):
        return
    current = block_config_ids.encode_block_config(db, {"finance_account_id": (stored or {}).get("finance_account_id")})
    if str(value) != str(current.get("finance_account_id")):
        raise permission_denied()


def _ensure_event_link_allowed(db: Session, user: CurrentUser, protocol: Protocol, stored: dict | None, new: dict) -> None:
    """Termin eines Blocks (repeat_source_type «event», «Pro Termin» und «Termin verknüpfen») per
    PATCH ändern: nur auf einen Termin des Mandanten, den die Person sieht und der höchstens die Stufe
    des Protokolls hat (K6, Teil 2 von «Blöcke im Editor»). Unverändert: keine erneute Prüfung."""
    stored = stored or {}
    if str(new.get("repeat_source_type") or "") != "event":
        return
    if (str(new.get("repeat_source_type") or ""), str(new.get("repeat_source_id") or "")) == (
        str(stored.get("repeat_source_type") or ""), str(stored.get("repeat_source_id") or "")
    ):
        return
    raw_id = new.get("repeat_source_id")
    if raw_id is None:
        return
    # Nur Werte im BIGINT-Bereich nachschlagen (sonst DataError/500 statt derselben 400)
    event_id = int(raw_id) if str(raw_id).isascii() and str(raw_id).isdigit() and len(str(raw_id)) <= 18 else None
    event = db.get(Event, event_id) if event_id is not None else None
    scope = event_read_scope(user)
    if event is None or not scope.can_read(event) or scope.level_of(event) > event_level_cap_for_protocol(db, protocol.id):
        raise HTTPException(status_code=400, detail={"code": "invalid_block_config", "message": "Linked event is not available"})


@router.patch("/protocol-element-blocks/{protocol_element_block_id}", response_model=ProtocolElementBlockRead)
def patch_protocol_element_block(
    protocol_element_block_id: uuid.UUID,
    payload: ProtocolElementBlockUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    existing, protocol = _block_and_protocol_or_404(db, user, protocol_element_block_id)
    _ensure_block_not_locked_by_other(protocol.id, existing.public_id, user)
    if payload.configuration_snapshot_json is not None:
        try:
            check_block_config_shape(payload.configuration_snapshot_json)
        except BlockConfigShapeError as exc:
            # Erwartet (Eingabe in falscher Form): 400 ohne Fehlerprotokoll, nichts gespeichert
            raise HTTPException(status_code=400, detail={"code": "invalid_block_config", "message": str(exc)}) from exc
        _ensure_todo_link_allowed(db, user, protocol, existing.configuration_snapshot_json, payload.configuration_snapshot_json)
        _ensure_finance_account_allowed(db, user, existing.configuration_snapshot_json, payload.configuration_snapshot_json)
        _ensure_event_link_allowed(db, user, protocol, existing.configuration_snapshot_json, payload.configuration_snapshot_json)
        payload.configuration_snapshot_json = normalize_attendance_entries(
            db, payload.configuration_snapshot_json, protocol.tenant_id, stored_config=existing.configuration_snapshot_json
        )
        # Bussen aus: gespeicherten Bussen-Merker des Anwesenheitsblocks behalten (fine_tariff_service)
        payload.configuration_snapshot_json = keep_stored_fines_flag(
            db, payload.configuration_snapshot_json, existing.configuration_snapshot_json, protocol.tenant_id
        )
        payload.configuration_snapshot_json = normalize_list_snapshot_refs(db, payload.configuration_snapshot_json, protocol.tenant_id)
        payload.configuration_snapshot_json = list_columns.normalize_config_column_keys(
            db, payload.configuration_snapshot_json, tenant_id=protocol.tenant_id
        )
        # Rückgängig-Marke (1.17) nur vom Server
        payload.configuration_snapshot_json = protocol_block_event.keep_stored_marker(
            payload.configuration_snapshot_json, existing.configuration_snapshot_json
        )
        if element_type_code(existing.element_type_id) == "matrix":
            # Lesekreise aus Matrizen (1.17, L4): Anker bleibt beim Server; gebundene Zeile nur mit MFA/Step-up
            payload.configuration_snapshot_json = circle_source_matrix.keep_anchor(
                payload.configuration_snapshot_json, existing.configuration_snapshot_json
            )
            payload.configuration_snapshot_json = circle_source_matrix.guard_block_change(
                db, user, protocol, existing, existing.configuration_snapshot_json, payload.configuration_snapshot_json
            )
    if payload.block_title_snapshot is not None and payload.block_title_snapshot != existing.block_title_snapshot:
        # Titel am Ort (1.16): dieselbe Längengrenze wie beim Anlegen und in den Einstellungen
        if len(" ".join(payload.block_title_snapshot.split())) > TITLE_MAX_LENGTH:
            raise HTTPException(
                status_code=422,
                detail={"code": "title_too_long", "message": f"Der Titel darf höchstens {TITLE_MAX_LENGTH} Zeichen lang sein"},
            )
        # Ein Vorlagen-Block gilt danach als angepasst (Abgleich behält den Titel)
        block_service.mark_customized(existing)
    _ensure_protocol_still_open(db, protocol.id)
    _note_block_change(db, protocol.id, existing, "config", user)
    try:
        protocol_element_block = service.update_protocol_element_block(db, existing.id, payload, actor_id=user.user_id)
    except BlockConfigConflict as exc:
        # Erwartet (jemand anderes hat gespeichert): aktuellen Stand mitliefern, der Client lädt
        # ihn und weist darauf hin (Concurrency-Audit CONC-005).
        # Kein eigener Rollback: get_db beendet die Transaktion (und die Zeilensperre) beim Fehler.
        current = _block_to_read(db, exc.block)
        raise HTTPException(
            status_code=409,
            detail={
                "code": "config_conflict",
                "message": "Der Block wurde inzwischen geändert",
                "configuration_snapshot_json": current.configuration_snapshot_json,
                "config_version": current.config_version,
            },
        ) from None
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Protocol element block could not be updated") from exc
    if protocol_element_block is None:
        raise HTTPException(status_code=404, detail="Protocol element block not found")
    read = _block_to_read(db, protocol_element_block)
    _broadcast_block_update(db, protocol.id, read, user)
    return read


def _matrix_cell_map(column: dict) -> dict:
    """Zellen einer Spalte (neues Schema row_values, altes values) - wie matrixCellValue im Editor."""
    cells = column.get("row_values")
    if not isinstance(cells, dict):
        cells = column.get("values") if isinstance(column.get("values"), dict) else {}
    return cells


@router.patch("/protocol-element-blocks/{protocol_element_block_id}/matrix-cells", response_model=ProtocolElementBlockRead)
def set_matrix_cells(
    protocol_element_block_id: uuid.UUID,
    payload: MatrixCellsUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Collaboration-Audit F-05: einzelne Matrixzellen setzen. Der Server liest den aktuellen Stand
    unter Zeilensperre, setzt nur diese Zellen und speichert (wie die Anwesenheit, CONC-005) - zwei
    Personen in verschiedenen Zellen überschreiben sich nicht und erhalten keinen config_conflict.
    Sperrprüfung nur für den Block und genau diese Zellen. Spalten anlegen/entfernen bleibt beim
    Block-PATCH."""
    require_permission(user, P.MEETINGS_EDIT)
    block, protocol = _block_and_protocol_or_404(db, user, protocol_element_block_id)
    if element_type_code(block.element_type_id) != "matrix":
        raise HTTPException(status_code=400, detail={"code": "not_a_matrix", "message": "Block is not a matrix"})
    block_key = f"block-{block.public_id}"
    cell_keys = [cell_field_key(block_key, cell.row_id, cell.column_id) for cell in payload.cells]
    try:
        holder = conflicting_cell_lock_holder_sync(get_redis_sync(), protocol.id, block_key, cell_keys, user.user_id)
    except RedisError:
        # Wie _ensure_block_not_locked_by_other: Sperren sind Komfort (CONC-011), die Zeilensperre
        # unten schützt den Inhalt.
        logging.getLogger(__name__).warning("Zellsperren für Block %s nicht prüfbar (Redis)", block.public_id, exc_info=True)
        holder = None
    if holder is not None:
        raise HTTPException(status_code=409, detail=f"Wird gerade von {holder.get('display_name', 'einer anderen Person')} bearbeitet")

    block = _lock_row(db, block)
    current = _block_to_read(db, block).configuration_snapshot_json
    config = json.loads(json.dumps(current, default=str))
    columns = config.get("columns") if isinstance(config.get("columns"), list) else []
    by_id = {str(column.get("id", "")): column for column in columns if isinstance(column, dict)}
    for cell in payload.cells:
        column = by_id.get(cell.column_id)
        if column is None:
            # Spalte inzwischen entfernt: Client lädt den Block neu (erwartet, kein Fehlerprotokoll)
            raise HTTPException(status_code=409, detail={"code": "matrix_structure_changed", "message": "Die Matrix wurde inzwischen geändert"})
        cells = _matrix_cell_map(column)
        before = cells.get(cell.row_id) if isinstance(cells.get(cell.row_id), dict) else {}
        if cell.expected is not None:
            raise_on_conflict(
                {"cell": before}, {"cell": cell.expected}, {"cell": cell.value},
                changed_by=collab_events.last_actor_name(db, protocol.id, block_id=block.id),
            )
        column["row_values"] = {**cells, cell.row_id: cell.value}
        column.pop("values", None)
    try:
        check_block_config_shape(config)
    except BlockConfigShapeError as exc:
        raise HTTPException(status_code=400, detail={"code": "invalid_block_config", "message": str(exc)}) from exc
    config = normalize_attendance_entries(db, config, protocol.tenant_id, stored_config=block.configuration_snapshot_json)
    config = normalize_list_snapshot_refs(db, config, protocol.tenant_id)
    config = list_columns.normalize_config_column_keys(db, config, tenant_id=protocol.tenant_id)
    # Lesekreise aus Matrizen (1.17, L4): gebundene Zeile nur mit MFA/Step-up, kein Selbsteintrag, Audit
    config = circle_source_matrix.guard_block_change(db, user, protocol, block, block.configuration_snapshot_json, config)
    _note_block_change(db, protocol.id, block, "matrix_cells", user)
    try:
        updated = service.update_protocol_element_block(
            db, block.id, ProtocolElementBlockUpdate(configuration_snapshot_json=config), actor_id=user.user_id,
        )
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Matrix cells could not be saved") from exc
    read = _block_to_read(db, updated)
    _broadcast_block_update(db, protocol.id, read, user)
    return read


@router.post("/protocol-element-blocks/{protocol_element_block_id}/attendance/{participant_id}", response_model=ProtocolElementBlockRead)
def set_block_attendance_status(
    protocol_element_block_id: uuid.UUID,
    participant_id: uuid.UUID,
    payload: AttendanceStatusUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Single-participant attendance status upsert - see ProtocolElementService.
    set_attendance_status for why this exists instead of routing attendance clicks through
    the generic config PATCH above (full-array overwrite races)."""
    require_permission(user, P.MEETINGS_EDIT)
    block, protocol = _block_and_protocol_or_404(db, user, protocol_element_block_id)
    _ensure_block_not_locked_by_other(protocol.id, block.public_id, user)
    participant_internal_id = public_id_service.resolve_internal_id(db, Participant, participant_id, tenant_id=user.current_tenant_id)
    if participant_internal_id is None:
        raise HTTPException(status_code=404, detail="Participant not found")
    participant = db.get(Participant, participant_internal_id)
    _note_block_change(db, protocol.id, block, "attendance", user)
    try:
        updated = service.set_attendance_status(
            db, block.id, participant_internal_id, participant.display_name, payload.status, actor_id=user.user_id,
        )
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Attendance status could not be updated") from exc
    if updated is None:
        raise HTTPException(status_code=404, detail="Protocol element block not found")
    read = _block_to_read(db, updated)
    _broadcast_block_update(db, protocol.id, read, user)
    return read


@router.post("/protocol-element-blocks/{protocol_element_block_id}/list-snapshot/refresh", response_model=ProtocolElementBlockRead)
def refresh_block_list_snapshot(
    protocol_element_block_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """User-initiated refresh: pulls in the list's current data, stashes the block's
    previous snapshot as the one undo step."""
    require_permission(user, P.MEETINGS_EDIT)
    block, protocol = _block_and_protocol_or_404(db, user, protocol_element_block_id)
    track_changes_active = protocol.status == "geplant" and protocol.track_changes_enabled
    _note_block_change(db, protocol.id, block, "list_snapshot", user)
    if people_block_service.is_people_block(block.configuration_snapshot_json):
        # «Personen anzeigen»: nur im offenen Protokoll, mit den Rechten der handelnden Person
        _ensure_protocol_still_open(db, protocol.id)
        block = _lock_row(db, block)
        people_block_service.refresh_block(db, block, protocol, actor=user, keep_undo=True)
        db.commit()
        db.refresh(block)
    else:
        block = list_snapshot_service.refresh_block_list_snapshot(
            db, block, protocol.tenant_id, keep_undo=True, protocol=protocol, track_changes_active=track_changes_active
        )
    read = _block_to_read(db, block)
    _broadcast_block_update(db, protocol.id, read, user)
    return read


@router.get("/protocol-element-blocks/{protocol_element_block_id}/list-snapshot/preview")
def preview_block_list_snapshot(
    protocol_element_block_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
) -> dict:
    """Vorschau für «Daten aktualisieren» (Design 1.19): neuer Stand der ganzen Liste im selben
    Format wie configuration_snapshot_json.list_snapshot, damit der Editor die Änderungen zeigt.
    Gleiche Rechte wie das Aktualisieren, schreibt nichts."""
    require_permission(user, P.MEETINGS_EDIT)
    block, protocol = _block_and_protocol_or_404(db, user, protocol_element_block_id)
    if people_block_service.is_people_block(block.configuration_snapshot_json):
        raise HTTPException(status_code=400, detail="Preview is only available for lists")
    snapshot, changed_at = list_snapshot_service.preview_whole_list_snapshot(db, block, protocol.tenant_id)
    if snapshot is None:
        raise HTTPException(status_code=400, detail="Preview is only available for lists")
    config = {"linked_list_id": (block.configuration_snapshot_json or {}).get("linked_list_id"), "list_snapshot": snapshot}
    config = translate_participant_refs(db, config, protocol.tenant_id)
    config = translate_list_snapshot_refs(db, config, protocol.tenant_id)
    return {
        "list_snapshot": config.get("list_snapshot"),
        "participant_names": participant_display_names(db, config, protocol.tenant_id),
        "list_changed_at": changed_at.isoformat() if changed_at else None,
    }


@router.get("/people-block-options")
def get_people_block_options(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)) -> dict:
    """Auswahl im Einstellungsdialog «Personen anzeigen» (1.17, P4): sichtbare Profil-Listen samt
    Einträgen, Kreise nur mit Kreis-Recht, ob Kontaktspalten wählbar sind. Nur lesend."""
    require_permission(user, P.MEETINGS_EDIT)
    return people_block_service.options(db, user)


@router.get("/protocol-element-blocks/{protocol_element_block_id}/people-readers")
def get_people_block_readers(protocol_element_block_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)) -> dict:
    """Hinweis im Einstellungsdialog «Personen anzeigen» (1.18): wie viele Mitglieder des Lesekreises ein
    vertrauliches Protokoll lesen könnten (Höchststufe «vertraulich» und zweiter Faktor eingerichtet).
    ``readers`` ist null ohne Lesekreis. Nur lesend, nur Zahlen."""
    require_permission(user, P.MEETINGS_EDIT)
    block = public_id_service.get_by_public_id(db, ProtocolElementBlock, protocol_element_block_id, tenant_id=user.current_tenant_id)
    if block is None:
        raise HTTPException(status_code=404, detail="Protocol element block not found")
    protocol_id = access_service.repository.protocol_id_for_block(db, protocol_element_block_id=block.id)
    _ensure_readable_protocol_or_404(db, user, protocol_id, "Protocol element block not found")
    return {"readers": people_block_service.reader_counts(db, user.current_tenant_id, protocol_id)}


@router.post("/protocol-element-blocks/{protocol_element_block_id}/list-snapshot/sync", response_model=ProtocolElementBlockRead)
def sync_block_list_snapshot(
    protocol_element_block_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Silent resync called by the frontend right after the protocol itself writes to a
    linked list entry, so the editor never shows a stale hint for a change it just made
    itself. Never touches an existing undo point."""
    require_permission(user, P.MEETINGS_EDIT)
    block, protocol = _block_and_protocol_or_404(db, user, protocol_element_block_id)
    track_changes_active = protocol.status == "geplant" and protocol.track_changes_enabled
    _note_block_change(db, protocol.id, block, "list_snapshot", user)
    block = list_snapshot_service.refresh_block_list_snapshot(
        db, block, protocol.tenant_id, keep_undo=False, protocol=protocol, track_changes_active=track_changes_active
    )
    read = _block_to_read(db, block)
    _broadcast_block_update(db, protocol.id, read, user)
    return read


@router.post("/protocol-element-blocks/{protocol_element_block_id}/list-snapshot/undo", response_model=ProtocolElementBlockRead)
def undo_block_list_snapshot(
    protocol_element_block_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    block, protocol = _block_and_protocol_or_404(db, user, protocol_element_block_id)
    _note_block_change(db, protocol.id, block, "list_snapshot", user)
    updated = list_snapshot_service.undo_block_list_snapshot(db, block)
    if updated is None:
        raise HTTPException(status_code=409, detail="Nothing to undo")
    read = _block_to_read(db, updated)
    _broadcast_block_update(db, protocol.id, read, user)
    return read


@router.delete("/protocol-element-blocks/{protocol_element_block_id}", status_code=204)
def delete_protocol_element_block(
    protocol_element_block_id: uuid.UUID,
    with_created_event: bool = False,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Block löschen. ``with_created_event`` (1.17, «Rückgängig» im Toast nach «Neuen Termin
    erstellen»): löscht auch den eben im Block angelegten Termin - nur dieselbe Person, höchstens
    10 Minuten danach und nur, solange der Termin unberührt ist (sonst 409, nichts gelöscht)."""
    require_permission(user, P.MEETINGS_EDIT)
    existing, protocol = _block_and_protocol_or_404(db, user, protocol_element_block_id)
    # 1.16: löschen nur, was im Protokoll entstanden ist; Vorlagen-Blöcke lassen sich ausblenden
    try:
        block_service.ensure_deletable(existing)
    except BlockError as exc:
        raise _block_error(exc) from exc
    _ensure_block_not_locked_by_other(protocol.id, existing.public_id, user)
    _ensure_protocol_still_open(db, protocol.id)
    undo_event: Event | None = None
    if with_created_event:
        try:
            undo_event = protocol_block_event.undo_target(db, user, existing, protocol.id)
        except protocol_block_event.UndoRefused as exc:
            raise HTTPException(status_code=409, detail={"code": exc.code, "message": "Der Termin bleibt im Kalender"}) from exc
    block_public_id = existing.public_id
    # Ohne Block-Verweis: der Block ist beim Commit gelöscht (FK des Verlaufs)
    collab_events.note_change(db, protocol.id, "block_deleted", actor_user_id=user.user_id, element_id=existing.protocol_element_id)
    undo_tag = undo_event.tag if undo_event is not None else None
    try:
        if undo_event is not None:
            # Block und Termin in einer Transaktion (service.delete_protocol_element_block committet)
            from app.services import erasure_journal

            undo_event_id = undo_event.id
            db.delete(existing)
            db.flush()
            erasure_journal.record(db, "event", undo_event.public_id, tenant_id=undo_event.tenant_id)
            db.delete(undo_event)
            audit.log(
                db, action="event.deleted", actor=user, entity_type="event", entity_id=undo_event_id,
                details={"source": "protocol_block_undo", "protocol_id": str(protocol.public_id)}, commit=False,
            )
            db.commit()
            found = True
        else:
            found = service.delete_protocol_element_block(db, existing.id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Protocol element block could not be deleted") from exc
    if not found:
        raise HTTPException(status_code=404, detail="Protocol element block not found")
    if undo_event is not None:
        # Wie DELETE /events: Abgabe-Pendenzen und Aufgaben-Pakete nachführen
        submission_service.sync_todos_for_tenant(db, tenant_id=user.current_tenant_id)
        if undo_tag:
            sync_packages_after_change(db, tenant_id=user.current_tenant_id, event_tag=undo_tag)
    collab_events.publish(db, protocol.id, {
        "type": "structure_changed", "reason": "block_deleted", "block_id": str(block_public_id),
        "user_id": str(user.user_public_id), "display_name": user.display_name,
    })


@router.post("/protocol-elements/{protocol_element_id}/blocks/from-event", response_model=list[ProtocolElementBlockRead])
def create_protocol_element_block_from_event(
    protocol_element_id: uuid.UUID,
    payload: ProtocolElementBlockFromEventCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    element = public_id_service.get_by_public_id(db, ProtocolElement, protocol_element_id, tenant_id=user.current_tenant_id)
    if element is None:
        raise HTTPException(status_code=404, detail="Protocol element not found")
    protocol_id = access_service.repository.protocol_id_for_element(db, protocol_element_id=element.id)
    _ensure_readable_protocol_or_404(db, user, protocol_id, "Protocol element not found")
    protocol = protocol_service.get_protocol_or_404_not_frozen(db, protocol_id)
    # Schreibroute: nur Protokolle des eigenen Mandanten, auch wenn Leserechte einmal weiter
    # reichen (z. B. geteilte Inhalte) - Sicherheitsregel 1.2, ProtocolElement hat kein tenant_id
    if protocol.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=404, detail="Protocol element not found")
    event = public_id_service.get_by_public_id(db, Event, payload.event_id, tenant_id=user.current_tenant_id)
    # K6: nur sichtbare Termine bis zur Stufe des Protokolls - sonst wie fremd
    if (
        event is None or not event_read_scope(user).can_read(event)
        or event_read_scope(user).level_of(event) > event_level_cap_for_protocol(db, protocol.id)
    ):
        raise HTTPException(status_code=400, detail="Event does not belong to current tenant")
    event_internal_id = event.id
    collab_events.note_change(db, protocol.id, "block_added", actor_user_id=user.user_id, element_id=element.id)
    try:
        # Alle Blöcke, die das Element pro Termin vorsieht (nicht nur den ersten)
        protocol_blocks = protocol_service.add_event_blocks_to_element(
            db,
            protocol_element_id=element.id,
            event_id=event_internal_id,
            tenant_id=user.current_tenant_id,
            actor=user,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Block could not be created") from exc
    collab_events.publish(db, protocol.id, {
        "type": "structure_changed", "reason": "block_added", "element_id": str(element.public_id),
        "user_id": str(user.user_public_id), "display_name": user.display_name,
    })
    return [_block_to_read(db, protocol_block) for protocol_block in protocol_blocks]


@router.post("/protocol-element-blocks/{protocol_element_block_id}/list-snapshot/entries/{entry_id}/accept-tracked-change", response_model=ProtocolElementBlockRead)
def accept_tracked_list_entry(
    protocol_element_block_id: uuid.UUID,
    entry_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """'Ausblenden' for one whole-list entry's red tracked-change highlight. entry_id here
    is the *frozen snapshot's* copy of a ListEntry id inside configuration_snapshot_json,
    not a live lookup - deliberately left as the internal int the snapshot already stores
    (see the public_id migration's deferred scope for block/snapshot JSON payloads)."""
    require_permission(user, P.MEETINGS_EDIT)
    block, protocol = _block_and_protocol_or_404(db, user, protocol_element_block_id)
    _note_block_change(db, protocol.id, block, "list_snapshot", user)
    block = list_snapshot_service.accept_tracked_list_entry(db, block, entry_id)
    read = _block_to_read(db, block)
    _broadcast_block_update(db, protocol.id, read, user)
    return read


@router.post("/protocol-element-blocks/{protocol_element_block_id}/rows/{row_id}/accept-tracked-change", response_model=ProtocolElementBlockRead)
def accept_tracked_row(
    protocol_element_block_id: uuid.UUID,
    row_id: str,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """'Ausblenden' for one row-link ('Zeile aus Liste') form row's red tracked-change highlight."""
    require_permission(user, P.MEETINGS_EDIT)
    block, protocol = _block_and_protocol_or_404(db, user, protocol_element_block_id)
    _note_block_change(db, protocol.id, block, "config", user)
    block = list_snapshot_service.accept_tracked_row(db, block, row_id)
    read = _block_to_read(db, block)
    _broadcast_block_update(db, protocol.id, read, user)
    return read


@router.post("/protocol-element-blocks/{protocol_element_block_id}/text/accept-tracked-changes", response_model=ProtocolTextRead)
def accept_text_tracked_changes(
    protocol_element_block_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """'Ausblenden' for a text block's red tracked-change highlight (whole block)."""
    require_permission(user, P.MEETINGS_EDIT)
    existing, protocol = _block_and_protocol_or_404(db, user, protocol_element_block_id)
    _note_block_change(db, protocol.id, existing, "text", user)
    try:
        result = autosave_service.accept_tracked_changes(db, existing.id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Change could not be accepted") from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Text block not found")
    _broadcast_text(db, protocol.id, existing.public_id, result, user)
    return ProtocolTextRead(**result)


def _broadcast_text(db: Session, protocol_id: int, block_public_id: uuid.UUID, result: dict, user: CurrentUser) -> None:
    """Gespeicherten Text an alle offenen Editoren (1.7: Server statt Client, daher kommt auch der
    letzte Stand an, wenn die Sperre schon frei ist - Rest von F-01)."""
    collab_events.publish(db, protocol_id, {
        "type": "field_update",
        "field_key": f"block-{block_public_id}",
        "patch": {
            "text_content": result["content"],
            "tracked_dirty": result["tracked_dirty"],
            "tracked_baseline_content": result["tracked_baseline_content"],
        },
        "user_id": str(user.user_public_id),
        "display_name": user.display_name,
    })


@router.put("/protocol-element-blocks/{protocol_element_block_id}/text", response_model=ProtocolTextRead)
def put_protocol_text(
    protocol_element_block_id: uuid.UUID,
    payload: ProtocolTextUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    block, protocol = _block_and_protocol_or_404(db, user, protocol_element_block_id)
    _ensure_block_not_locked_by_other(protocol.id, block.public_id, user)
    track_changes_active = bool(protocol.status == "geplant" and protocol.track_changes_enabled)
    try:
        result = autosave_service.save_text_block(
            db,
            block.id,
            payload.content,
            tenant_id=protocol.tenant_id,
            track_changes_active=track_changes_active,
            block_config=block.configuration_snapshot_json,
            expected_content=payload.expected_content,
            on_change=lambda: _note_block_change(db, protocol.id, block, "text", user),
            # «Pro Pendenz» mit Abgleich in die Pendenz: im Namen dieser Person über den regulären
            # Pendenz-Weg (Sichtbarkeit, Sammelpendenz, Bussen, Audit - linked_todo)
            todo_writer=lambda todo_id, field, content: linked_todo.write_linked_todo_field(
                db, user, tenant_id=protocol.tenant_id, todo_id=todo_id, field=field, content=content,
            ),
        )
    except TextConflictError as exc:
        # Konfliktprüfung läuft unter Zeilensperre im Service (Audit MAIN-BE-011).
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (todo_collective_service.CollectiveError, todo_fine_service.TodoFineError) as exc:
        # Verknüpfte Pendenz lehnt ab (Kind einer Sammelpendenz, eigene laufende Busse) - geprüft vor
        # jedem Schreiben an der Pendenz; der Text ist schon gespeichert, die Pendenz bleibt unverändert
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": exc.code, "message": str(exc)}) from exc
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail={"code": "todo_invalid", "message": "Linked todo could not be updated"}) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Text block could not be saved") from exc
    if result.get("changed", True):
        _broadcast_text(db, protocol.id, block.public_id, result, user)
    result.pop("changed", None)
    return ProtocolTextRead(**result)


# ── Blöcke im Editor (1.16, Design «Blöcke im Protokoll-Editor») ─────────────────────────────────

# Wie beim Traktandum: grosszügig für normales Arbeiten, begrenzt nur Skripte/Schleifen
BLOCK_ADD_LIMIT_PER_MINUTE = 60
BLOCK_ORDER_LIMIT_PER_MINUTE = 120
# Einstellungen speichern automatisch (jedes Feld einzeln), zurücksetzen ist selten (Teil 2, Low-Fund)
BLOCK_SETTINGS_LIMIT_PER_MINUTE = 180
BLOCK_RESET_LIMIT_PER_MINUTE = 30
LINKABLE_EVENTS_LIMIT = 50
# Termin im Block anlegen (1.17): zusätzlich zum Block-Limit, je Person
NEW_EVENT_LIMIT_PER_MINUTE = 20
LINKABLE_EVENTS_LIMIT_PER_MINUTE = 120


def _linkable_event_or_400(db: Session, user: CurrentUser, protocol: Protocol, event_id: uuid.UUID) -> Event:
    """Termin für «Termin verknüpfen»: Mandant (gescopter Lookup), sichtbar für die Person
    (EventReadScope) und höchstens die Stufe des Protokolls (K6). Fremd, unbekannt, unsichtbar und
    zu hoch eingestuft ergeben dieselbe Antwort (kein Existenz-Orakel)."""
    event = public_id_service.get_by_public_id(db, Event, event_id, tenant_id=user.current_tenant_id)
    scope = event_read_scope(user)
    if event is None or not scope.can_read(event) or scope.level_of(event) > event_level_cap_for_protocol(db, protocol.id):
        raise HTTPException(status_code=400, detail={"code": "event_not_available", "message": "Event is not available"})
    return event


def _linkable_list_or_400(db: Session, user: CurrentUser, list_id: uuid.UUID) -> ListDefinition:
    """Liste für «Liste anzeigen»: nur aus dem eigenen Mandanten (Leserecht auf Listen = meetings.edit
    wie GET /lists, prüft die Route vorher). Fremd und unbekannt ergeben dieselbe Antwort."""
    from app.services.list_service import lock_linked_list_definitions

    from app.services.list_classification import max_level

    definition = public_id_service.get_by_public_id(db, ListDefinition, list_id, tenant_id=user.current_tenant_id)
    # Gegen gleichzeitiges Löschen der Liste sperren (wie beim Verknüpfen im Baustein, Audit 07 C10);
    # vertrauliche Liste ohne Stufe der Person wie unbekannt (1.18, P5) - das Protokoll wird mit ihr
    # sofort «vertraulich» (protocol_classification.list_level, Session-Hook)
    if definition is None or definition.id not in lock_linked_list_definitions(
        db, [definition.id], tenant_id=user.current_tenant_id, max_level=max_level(user),
    ):
        raise HTTPException(status_code=400, detail={"code": "list_not_available", "message": "List is not available"})
    return definition


def _list_snapshot(db: Session, definition: ListDefinition) -> dict | None:
    return list_snapshot_service.compute_whole_list_snapshot(db, definition.id, definition.tenant_id)


def _block_error(exc: BlockError) -> HTTPException:
    """Erwartete Ablehnungen: Eingabe 422, unbekannter Vorgänger 404 (wie fremde IDs), sonst 409."""
    if exc.code in {"block_type_not_allowed", "title_too_long", "duplicate_ids", "setting_not_allowed", "invalid_setting", "event_required", "list_required"}:
        status_code = 422
    elif exc.code in {"contact_details_required", "circle_not_allowed"}:
        status_code = 403
    elif exc.code in {"list_not_found", "circle_not_found", "entry_not_found"}:
        status_code = 404
    elif exc.code == "anchor_not_found":
        status_code = 404
    else:
        status_code = 409
    return HTTPException(status_code=status_code, detail={"code": exc.code, "message": exc.message})


def _writable_element_or_404(db: Session, user: CurrentUser, protocol_element_id: uuid.UUID) -> tuple[ProtocolElement, Protocol]:
    """Traktandum zum Schreiben: Mandant (tenant-gescopter Lookup), Leserecht am Protokoll (sonst
    404, kein Existenz-Orakel), Protokoll des eigenen Mandanten (Schreiben strenger als Lesen) und
    nicht abgeschlossen (409)."""
    element = public_id_service.get_by_public_id(db, ProtocolElement, protocol_element_id, tenant_id=user.current_tenant_id)
    if element is None:
        raise HTTPException(status_code=404, detail="Protocol element not found")
    protocol_id = access_service.repository.protocol_id_for_element(db, protocol_element_id=element.id)
    _ensure_readable_protocol_or_404(db, user, protocol_id, "Protocol element not found")
    protocol = protocol_service.get_protocol_or_404_not_frozen(db, protocol_id)
    if protocol.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=404, detail="Protocol element not found")
    return element, protocol


def _publish_block_structure(db: Session, protocol_id: int, reason: str, element: ProtocolElement, user: CurrentUser, block_id: uuid.UUID | None = None) -> None:
    """Andere offene Editoren laden die Blöcke neu (WS structure_changed, wie Termin-Blöcke)."""
    collab_events.publish(db, protocol_id, {
        "type": "structure_changed", "reason": reason, "element_id": str(element.public_id),
        "block_id": str(block_id) if block_id else None,
        "user_id": str(user.user_public_id), "display_name": user.display_name,
    })


@router.post("/protocol-elements/{protocol_element_id}/blocks", response_model=ProtocolElementBlockRead, status_code=201)
def create_protocol_element_block(
    protocol_element_id: uuid.UUID,
    payload: ProtocolElementBlockCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Block nur in diesem Protokoll anlegen (Text, Pendenzen, Bild, Terminliste). Die Vorlage
    bleibt unverändert; der Abgleich löscht den Block nie, beim Abschliessen lässt er sich
    übernehmen."""
    require_permission(user, P.MEETINGS_EDIT)
    enforce_rate_limit(f"protocol-block-add:{user.user_id}", limit=BLOCK_ADD_LIMIT_PER_MINUTE, period_seconds=60)
    element, protocol = _writable_element_or_404(db, user, protocol_element_id)
    after_internal_id: int | None = None
    if payload.after_block_id is not None:
        anchor = public_id_service.get_by_public_id(db, ProtocolElementBlock, payload.after_block_id, tenant_id=user.current_tenant_id)
        if anchor is None or anchor.protocol_element_id != element.id:
            raise HTTPException(status_code=404, detail="Protocol element block not found")
        after_internal_id = anchor.id
    extra_config: dict = {}
    title = payload.title
    created_event: Event | None = None
    try:
        if payload.element_type == "event_link":
            # «Termin verknüpfen» (Teil 2): fester Termin, Felder schreiben über PATCH /events in den Termin
            if payload.event_id is not None and payload.new_event is not None:
                raise BlockError("setting_not_allowed", "Entweder einen Termin wählen oder einen neuen anlegen")
            if payload.new_event is not None:
                # 1.17: Termin im selben Schritt anlegen (ohne Commit), Block verknüpft ihn
                created_event = _create_event_for_block(db, user, protocol, payload.new_event)
                event = created_event
                extra_config[protocol_block_event.CREATED_EVENT_KEY] = protocol_block_event.created_event_marker(event, user)
            elif payload.event_id is None:
                raise BlockError("event_required", "Bitte einen Termin wählen")
            else:
                event = _linkable_event_or_400(db, user, protocol, payload.event_id)
            extra_config["repeat_source_id"] = event.id
            if payload.event_fields is not None:
                extra_config["event_fields"] = clean_event_fields([field.model_dump() for field in payload.event_fields])
            title = event.title if title is None else title
        elif payload.element_type == "list":
            # «Liste anzeigen» (Teil 2): Liste des Mandanten samt Momentaufnahme wie beim Anlegen aus der Vorlage
            if payload.list_id is None:
                raise BlockError("list_required", "Bitte eine Liste wählen")
            definition = _linkable_list_or_400(db, user, payload.list_id)
            extra_config.update({"linked_list_id": definition.id, "list_snapshot": _list_snapshot(db, definition)})
            title = definition.name if title is None else title
        elif payload.element_type == "people":
            # «Personen anzeigen» (1.17, P4): Vorgabe «alle aktiven Mitglieder», Momentaufnahme gleich danach
            if payload.event_id is not None or payload.event_fields is not None or payload.list_id is not None or payload.new_event is not None:
                raise BlockError("setting_not_allowed", "Personen anzeigen hat keine Termin- oder Listenwahl")
            if payload.people is not None:
                extra_config.update(_people_settings(db, user, payload.people, people_block_service.default_config()))
        elif (
            payload.event_id is not None or payload.event_fields is not None or payload.list_id is not None
            or payload.new_event is not None
        ):
            raise BlockError("setting_not_allowed", "Termin und Liste gehören zu «Termin verknüpfen» bzw. «Liste anzeigen»")
        if payload.people is not None and payload.element_type != "people":
            raise BlockError("setting_not_allowed", "Personen-Einstellungen nur für «Personen anzeigen»")
        block = block_service.create_block(
            db, protocol, element, code=payload.element_type, title=title, after_block_id=after_internal_id,
            extra_config=extra_config, editable=payload.editable,
        )
        if payload.element_type == "people":
            people_block_service.refresh_block(db, block, protocol, actor=user, keep_undo=False)
        collab_events.note_change(db, protocol.id, "block_added", actor_user_id=user.user_id, element_id=element.id, block_id=block.id)
        if created_event is not None:
            audit.log(
                db, action="event.created", actor=user, entity_type="event", entity_id=created_event.id,
                details={"source": "protocol_block", "protocol_id": str(protocol.public_id), "block_id": str(block.public_id)},
                commit=False,
            )
        db.commit()
    except BlockError as exc:
        # Erwartet; get_db beendet die Transaktion ohne Commit - ein schon angelegter Termin
        # (new_event, nur geflusht) fällt mit ihr weg
        raise _block_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Block could not be created") from exc
    if created_event is not None:
        # Wie POST /events: Abgabe-Pendenzen, Fotos und Aufgaben-Pakete nachführen (keine eigenen Mitteilungen)
        db.refresh(created_event)
        submission_service.sync_todos_for_event(db, created_event)
        photo_event_link_service.sync_photos_for_event(db, created_event)
        sync_packages_after_change(db, tenant_id=user.current_tenant_id, event_tag=created_event.tag)
    _publish_block_structure(db, protocol.id, "block_added", element, user, block.public_id)
    read = _block_to_read(db, block)
    if created_event is not None:
        db.refresh(created_event)
        EventRead.prime_public_ids(db, [created_event])
        read.created_event = EventRead.model_validate(created_event)
    return read


def _create_event_for_block(db: Session, user: CurrentUser, protocol: Protocol, new_event) -> Event:
    """Neuer Termin für «Termin verknüpfen › Neuen Termin erstellen» (1.17), ohne Commit. Stufe:
    Vorgabe des Protokolls bis zur eigenen Clearance (protocol_block_event); nicht erlaubte Stufe
    antwortet wie ein nicht verfügbarer Termin."""
    enforce_rate_limit(f"protocol-event-create:{user.user_id}", limit=NEW_EVENT_LIMIT_PER_MINUTE, period_seconds=60)
    level = protocol_block_event.resolve_new_event_level(db, user, protocol.id, new_event.classification)
    if level is None:
        raise HTTPException(status_code=400, detail={"code": "event_level_not_allowed", "message": "Diese Stufe ist hier nicht möglich"})
    payload = EventCreate(
        title=new_event.title, event_date=new_event.event_date, tag=new_event.tag,
        start_time=new_event.start_time, end_time=new_event.end_time, location=new_event.location,
    )
    try:
        return event_service.create_event(
            db, payload, tenant_id=user.current_tenant_id, commit=False, classification=level, origin_protocol_id=protocol.id,
        )
    except (SQLAlchemyError, ValueError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Event could not be created") from exc


@router.put("/protocol-elements/{protocol_element_id}/block-order", response_model=ProtocolElementBlockOrderRead)
def put_protocol_element_block_order(
    protocol_element_id: uuid.UUID,
    payload: ProtocolElementBlockOrderUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Blöcke eines Traktandums atomar sortieren (wie element-order): 409 order_conflict mit der
    aktuellen Reihenfolge, wenn der Client von einem veralteten Stand ausging."""
    require_permission(user, P.MEETINGS_EDIT)
    enforce_rate_limit(f"protocol-block-order:{user.user_id}", limit=BLOCK_ORDER_LIMIT_PER_MINUTE, period_seconds=60)
    element, protocol = _writable_element_or_404(db, user, protocol_element_id)
    try:
        ordered = block_service.reorder(
            db, protocol, element, block_ids=payload.block_ids, expected_block_ids=payload.expected_block_ids,
        )
        result = ProtocolElementBlockOrderRead(block_ids=[block.public_id for block in ordered])
        collab_events.note_change(db, protocol.id, "element_updated", actor_user_id=user.user_id, element_id=element.id)
        db.commit()
    except BlockOrderConflict as exc:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "order_conflict",
                "message": "Die Reihenfolge wurde inzwischen geändert",
                "block_ids": [str(public_id) for public_id in exc.current],
            },
        ) from None
    except BlockError as exc:
        raise _block_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Order could not be saved") from exc
    _publish_block_structure(db, protocol.id, "block_order", element, user)
    return result


# «Liste anzeigen»: Body-Schlüssel (list_display) -> Konfiguration, mit erlaubten Werten
_LIST_DISPLAY_FIELDS = {
    "display": "linked_list_display", "visible_columns": "linked_list_visible_columns", "group_by": "linked_list_group_by",
    "sort_by": "linked_list_sort_by", "sort_direction": "linked_list_sort_direction",
    "filter_column": "linked_list_filter_column", "filter_text": "linked_list_filter_text",
    "highlight_empty": "linked_list_highlight_empty",
    "filter_option_id": "linked_list_filter_option_id", "filter_bool": "linked_list_filter_bool",
    "show_totals": "linked_list_show_totals",
}
assert set(_LIST_DISPLAY_FIELDS.values()) == set(LIST_SETTING_KEYS)


def _list_display_values(raw: dict) -> dict:
    """Anzeige eines Listen-Blocks streng prüfen (Typen, Längen); Spalten-Keys prüft danach
    list_columns.normalize_config_column_keys gegen die Liste."""
    if set(raw) - set(_LIST_DISPLAY_FIELDS):
        raise BlockError("setting_not_allowed", "Unbekannte Listen-Einstellung")
    values: dict = {}
    for key, value in raw.items():
        target = _LIST_DISPLAY_FIELDS[key]
        if key == "display":
            ok = value in (None, "table", "assignment")
        elif key == "sort_direction":
            ok = value in (None, "asc", "desc")
        elif key in ("highlight_empty", "show_totals"):
            ok = isinstance(value, bool)
        elif key == "filter_bool":
            ok = value is None or isinstance(value, bool)
        elif key == "filter_option_id":
            ok = value is None or value == "" or (isinstance(value, str) and bool(field_values.OPTION_ID_PATTERN.fullmatch(value)))
        elif key == "visible_columns":
            ok = value is None or (isinstance(value, list) and len(value) <= 20 and all(isinstance(item, str) and len(item) <= 64 for item in value))
        elif key == "filter_text":
            ok = value is None or (isinstance(value, str) and len(value) <= 200)
        else:
            ok = value is None or (isinstance(value, str) and len(value) <= 64)
        if not ok:
            raise BlockError("invalid_setting", "Ungültige Listen-Einstellung")
        values[target] = value if value != "" else None
    return values


def _people_settings(db: Session, user: CurrentUser, raw: dict, current: dict) -> dict:
    """«Personen anzeigen»: Einstellungen streng prüfen (people_block_service.clean_settings)."""
    try:
        return people_block_service.clean_settings(db, user, raw, current)
    except people_block_service.PeopleBlockError as exc:
        raise BlockError(exc.code, exc.message) from exc


def _settings_values(
    db: Session, user: CurrentUser, protocol: Protocol, block: ProtocolElementBlock, payload: ProtocolElementBlockSettingsUpdate,
) -> dict:
    """Einstellungen aus dem Body in die Konfigurationsform bringen (Terminfilter streng geprüft;
    Termin, Liste und Person nur aus dem eigenen Mandanten, Termin zusätzlich sichtbar und K6)."""
    values: dict = {}
    for key in ("block_title", "export_visible", "title_as_subtitle", "todo_due_tag_filter", "editable"):
        if key in payload.model_fields_set and getattr(payload, key) is not None:
            values[key] = getattr(payload, key)
    if "todo_default_participant_id" in payload.model_fields_set:
        person = payload.todo_default_participant_id
        if person in (None, ""):
            values["todo_default_participant_id"] = None
        else:
            participant = public_id_service.get_by_public_id(db, Participant, person, tenant_id=user.current_tenant_id)
            if participant is None:
                raise BlockError("invalid_setting", "Person nicht gefunden")
            values["todo_default_participant_id"] = str(participant.public_id)
    if payload.event_id is not None:
        values["repeat_source_id"] = _linkable_event_or_400(db, user, protocol, payload.event_id).id
    if payload.event_fields is not None:
        values["event_fields"] = clean_event_fields([field.model_dump() for field in payload.event_fields])
    list_id = block.configuration_snapshot_json.get("linked_list_id") if block.configuration_snapshot_json else None
    if payload.list_id is not None:
        definition = _linkable_list_or_400(db, user, payload.list_id)
        list_id = definition.id
        # Neue Liste: neue Momentaufnahme, Anzeige der alten Liste passt nicht mehr
        values.update({"linked_list_id": definition.id, "list_snapshot": _list_snapshot(db, definition)})
        values.update({key: None for key in LIST_SETTING_KEYS})
        values["linked_list_highlight_empty"] = False
        values["linked_list_show_totals"] = False
    if payload.list_display is not None:
        display = _list_display_values(payload.list_display)
        normalized = list_columns.normalize_config_column_keys(db, {"linked_list_id": list_id, **display}, tenant_id=protocol.tenant_id) or {}
        values.update({key: normalized.get(key) for key in display})
    if payload.people is not None:
        values.update(_people_settings(db, user, payload.people, dict(block.configuration_snapshot_json or {})))
    if payload.event_filter is not None:
        tags = payload.event_filter.get("tags") or []
        texts = [payload.event_filter.get("title"), payload.event_filter.get("description"), *(tags if isinstance(tags, list) else [])]
        # Grössen begrenzen (Security-Review 1.16): höchstens 50 Tags, Texte bis 200 Zeichen
        if (isinstance(tags, list) and len(tags) > 50) or any(isinstance(text, str) and len(text) > 200 for text in texts):
            raise BlockError("invalid_setting", "Terminfilter zu gross")
        try:
            values["event_filter"] = EventFilterConfig.model_validate(payload.event_filter).model_dump()
        except ValueError as exc:
            raise BlockError("invalid_setting", "Ungültiger Terminfilter") from exc
    if payload.event_display is not None:
        if len(payload.event_display) > 20:
            raise BlockError("setting_not_allowed", "Unbekannte Anzeigeoption")
        allowed = set(EVENT_DISPLAY_KEYS)
        if set(payload.event_display) - allowed:
            raise BlockError("setting_not_allowed", "Unbekannte Anzeigeoption")
        values.update(payload.event_display)
    return values


@router.patch("/protocol-element-blocks/{protocol_element_block_id}/settings", response_model=ProtocolElementBlockRead)
def patch_protocol_element_block_settings(
    protocol_element_block_id: uuid.UUID,
    payload: ProtocolElementBlockSettingsUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Block einstellen (Seitenpanel/Dialog «Einstellungen»): Whitelist je Typ, gilt nur für dieses
    Protokoll. Vorlagen-Blöcke gelten danach als angepasst."""
    require_permission(user, P.MEETINGS_EDIT)
    enforce_rate_limit(f"protocol-block-settings:{user.user_id}", limit=BLOCK_SETTINGS_LIMIT_PER_MINUTE, period_seconds=60)
    existing, protocol = _block_and_protocol_or_404(db, user, protocol_element_block_id)
    _ensure_block_not_locked_by_other(protocol.id, existing.public_id, user)
    _ensure_protocol_still_open(db, protocol.id)
    try:
        values = _settings_values(db, user, protocol, existing, payload)
        block = _lock_row(db, existing)
        if payload.expected_config_version is not None and payload.expected_config_version != block.config_version:
            current = _block_to_read(db, block)
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "config_conflict",
                    "message": "Der Block wurde inzwischen geändert",
                    "configuration_snapshot_json": current.configuration_snapshot_json,
                    "config_version": current.config_version,
                },
            )
        changed = block_service.apply_settings(db, block, values)
        if changed and payload.people is not None:
            # Neue Auswahl: Momentaufnahme mit den Rechten der handelnden Person neu berechnen
            people_block_service.refresh_block(db, block, protocol, actor=user, keep_undo=False)
        if changed:
            _note_block_change(db, protocol.id, block, "config", user)
        db.commit()
    except BlockError as exc:
        raise _block_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Block settings could not be saved") from exc
    db.refresh(block)
    read = _block_to_read(db, block)
    if changed:
        element = db.get(ProtocolElement, block.protocol_element_id)
        _publish_block_structure(db, protocol.id, "block_settings", element, user, block.public_id)
    return read


@router.post("/protocol-element-blocks/{protocol_element_block_id}/reset-to-template", response_model=ProtocolElementBlockRead)
def reset_protocol_element_block_to_template(
    protocol_element_block_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """«Auf Vorlage zurücksetzen»: Titel, im PDF und Einstellungen wie in der Vorlage; Inhalte bleiben."""
    require_permission(user, P.MEETINGS_EDIT)
    enforce_rate_limit(f"protocol-block-reset:{user.user_id}", limit=BLOCK_RESET_LIMIT_PER_MINUTE, period_seconds=60)
    existing, protocol = _block_and_protocol_or_404(db, user, protocol_element_block_id)
    _ensure_block_not_locked_by_other(protocol.id, existing.public_id, user)
    _ensure_protocol_still_open(db, protocol.id)
    try:
        block = _lock_row(db, existing)
        block_service.reset_to_template(db, block)
        _note_block_change(db, protocol.id, block, "config", user)
        db.commit()
    except BlockError as exc:
        raise _block_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Block could not be reset") from exc
    db.refresh(block)
    element = db.get(ProtocolElement, block.protocol_element_id)
    _publish_block_structure(db, protocol.id, "block_settings", element, user, block.public_id)
    return _block_to_read(db, block)


@router.get("/protocol-elements/{protocol_element_id}/linkable-events", response_model=list[EventRead])
def list_linkable_events(
    protocol_element_id: uuid.UUID,
    search: str = Query("", max_length=100),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Auswahl «Termin verknüpfen» (Schritt 1): nur lesend. Termine, die die Person sieht und die
    höchstens die Stufe des Protokolls haben (K6) - ohne Suche die nächsten ab Sitzungsdatum."""
    require_permission(user, P.MEETINGS_EDIT)
    enforce_rate_limit(f"protocol-linkable-events:{user.user_id}", limit=LINKABLE_EVENTS_LIMIT_PER_MINUTE, period_seconds=60)
    element, protocol = _writable_element_or_404(db, user, protocol_element_id)
    today = swiss_today()
    start = min(today, protocol.protocol_date) if protocol.protocol_date else today
    rows = linkable_events(
        db, event_read_scope(user), event_level_cap_for_protocol(db, protocol.id),
        search=search, start=start, limit=LINKABLE_EVENTS_LIMIT,
    )
    EventRead.prime_public_ids(db, rows)
    return rows


class NewEventDefaultsRead(BaseModel):
    """Formular «Neuer Termin» (1.17): Vorgabe der Stufe und wählbare Stufen (nie über dem
    Protokoll, nie über der eigenen Clearance). ``protocol_level`` zeigt das Formular nur als Hinweis,
    wenn die eigene Clearance tiefer liegt."""

    classification_default: int
    classification_selectable: list[int]
    protocol_level: int


@router.get("/protocol-elements/{protocol_element_id}/new-event-defaults", response_model=NewEventDefaultsRead)
def get_new_event_defaults(
    protocol_element_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Vorgaben für «Neuen Termin erstellen» (1.17), nur lesend: dieselben Prüfungen wie das Anlegen
    (meetings.edit, Protokoll offen und lesbar, eigener Mandant)."""
    require_permission(user, P.MEETINGS_EDIT)
    _element, protocol = _writable_element_or_404(db, user, protocol_element_id)
    levels = protocol_block_event.new_event_levels(db, user, protocol.id)
    return NewEventDefaultsRead(
        classification_default=levels.default,
        classification_selectable=list(levels.selectable),
        protocol_level=levels.protocol_level,
    )
