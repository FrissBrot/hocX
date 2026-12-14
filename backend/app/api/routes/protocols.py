import uuid
from datetime import date

from sqlalchemy import func, not_, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from sqlalchemy.dialects.postgresql import insert as pg_insert

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel

from app.core.cycle_utils import format_cycle_name
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.core.db import get_db
from app.core.rate_limit import enforce_rate_limit
from app.schemas.base import MAX_QUERY_OFFSET
from app.schemas.protocol import AttendanceExcusePayload, NextSessionRead, NextSessionSlot, ProtocolCreateFromTemplate, ProtocolCreateSuggestion, ProtocolCycleEventsRead, ProtocolListCycle, ProtocolRead, ProtocolRevertRequest, ProtocolTemplateChangesApply, ProtocolTemplateChangesApplyRead, ProtocolTemplateChangesRead, ProtocolTemplateSyncRead, ProtocolTodoRead, ProtocolUpdate, QuickTodoCreate, TodoListItem
from app.schemas.deletion import DeletionPreview, DeletionRequest, DeletionResultRead
from app.services import deletion_service, document_render_jobs, protocol_period_service, public_id_service, todo_fine_service
from app.services.access_service import AccessService
from app.services.event_visibility import event_read_scope
from app.services.audit_service import AuditService
from app.services import collab_events
from app.services.event_service import EventService
from app.services.protocol_service import ProtocolService
from app.services.protocol_agenda_service import ChangesOutdated, ProtocolAgendaService
from app.services.protocol_todo_service import ProtocolTodoService
from app.models.collaboration_entities import ProtocolRevision
from app.models.entities import AttendanceFine, CycleConfig, FinanceTransaction, DocumentExport, Participant, Protocol, ProtocolElement, StoredFile, Template, Tenant, UserProtocolScroll, UserProtocolTemplatePreference, WordImportDocument

router = APIRouter()
service = ProtocolService()
todo_service = ProtocolTodoService()
access_service = AccessService()
audit = AuditService()
event_service = EventService()


def _broadcast_template_synced(db: Session, protocol_id: int, user: CurrentUser) -> None:
    """Offene Editoren dieses Protokolls laden nach einem Vorlagen-Abgleich neu (Blöcke
    wurden ersetzt/ergänzt). user_id None: auch die eigenen anderen Tabs laden neu."""
    collab_events.publish(db, protocol_id, {
        "type": "field_update",
        "field_key": "template-synced",
        "patch": None,
        "user_id": None,
        "display_name": user.display_name,
    })


def _broadcast_protocol_update(db: Session, protocol: Protocol, fields: set[str], previous_status: str, user: CurrentUser) -> None:
    """Bestätigte Änderungen am Protokoll selbst (Collaboration 1.7, P2-6): Status, Sitzungsnotizen
    (vorher gar nicht live), Nachverfolgen, Titel/Datum. Vorher meldete der Client den Status
    selbst (ungeprüft weitergereicht)."""
    sender = {"user_id": str(user.user_public_id), "display_name": user.display_name}
    if "status" in fields and protocol.status != previous_status:
        collab_events.publish(db, protocol.id, {"type": "status_changed", "status": protocol.status, **sender})
    if "session_notes" in fields:
        collab_events.publish(db, protocol.id, {"type": "notes_changed", "session_notes": protocol.session_notes or "", **sender})
    if "track_changes_enabled" in fields:
        collab_events.publish(db, protocol.id, {
            "type": "field_update", "field_key": "track-changes-toggle",
            "patch": {"enabled": bool(protocol.track_changes_enabled)}, **sender,
        })
    if fields & {"title", "protocol_date", "event_id"}:
        collab_events.publish(db, protocol.id, {"type": "structure_changed", "reason": "protocol_meta", **sender})


def _note_protocol_update(db: Session, protocol_id: int, fields: set[str], user: CurrentUser) -> None:
    kinds = {"status": "status", "session_notes": "notes", "track_changes_enabled": "track_changes"}
    for field, kind in kinds.items():
        if field in fields:
            collab_events.note_change(db, protocol_id, kind, actor_user_id=user.user_id)
    # Übrige Felder (Titel, Datum, Termin …) immer vermerken, auch neben Status/Änderungsmodus:
    # sonst fehlte die Person unter den Schreibenden (Vier-Augen-Prinzip, E2).
    if fields - set(kinds):
        collab_events.note_change(db, protocol_id, "protocol_updated", actor_user_id=user.user_id)


def _get_protocol_or_404(db: Session, protocol_id: uuid.UUID, user: CurrentUser) -> Protocol:
    protocol = public_id_service.get_by_public_id(db, Protocol, protocol_id, tenant_id=user.current_tenant_id)
    if protocol is None:
        raise HTTPException(status_code=404, detail="Protocol not found")
    return protocol


def _get_readable_protocol_or_404(db: Session, protocol_id: uuid.UUID, user: CurrentUser) -> Protocol:
    """Wie _get_protocol_or_404, zusätzlich mit den Ressourcenregeln für Leser (Entwürfe,
    Teilnehmer-Zuordnung) - für alle lesenden Unterrouten eines Protokolls (RBAC-Analyse S-3)."""
    protocol = _get_protocol_or_404(db, protocol_id, user)
    access_service.ensure_can_read_protocol(db, user, protocol.id)
    return protocol


def _get_writable_protocol_or_404(db: Session, protocol_id: uuid.UUID, user: CurrentUser) -> Protocol:
    """Einheitlicher Guard der Schreibrouten (Patch, Zurückstufen, Löschen, Vorlage neu laden):
    Mandant plus dieselben Ressourcenregeln wie beim Lesen. Wer ein Protokoll nicht lesen darf,
    bekommt 404 statt 403 (kein Existenz-Orakel, SECURITY-RULES 1.6). Das Schreibrecht selbst
    prüft die Route vorher mit require_permission."""
    protocol = _get_protocol_or_404(db, protocol_id, user)
    if not access_service.can_read_protocol(db, user, protocol.id):
        raise HTTPException(status_code=404, detail="Protocol not found")
    return protocol


# Felder, die ein abgeschlossenes Protokoll inhaltlich ändern würden. Nur der Status darf sich
# noch ändern (Zurückstufen); expected_session_notes ist eine Vorbedingung, kein Feld.
_FROZEN_CONTENT_FIELDS = frozenset({"title", "protocol_date", "event_id", "session_notes", "track_changes_enabled"})


def _template_infos(db: Session, template_ids: set[int]) -> tuple[dict[int, CycleConfig], dict[int, int]]:
    """Zyklus-Konfiguration und aktuelle Version (Migration 0214) je Vorlage in einer Abfrage. Die
    IDs stammen aus bereits mandantengeprüft geladenen Protokollen (Vorlage und Protokoll gehören
    immer zum selben Mandanten)."""
    rows = db.execute(
        select(Template.id, Template.version, CycleConfig)
        .outerjoin(CycleConfig, CycleConfig.id == Template.cycle_config_id)
        .where(Template.id.in_(template_ids))
    ).all()
    cycles = {template_id: cfg for template_id, _version, cfg in rows if cfg is not None}
    versions = {template_id: version for template_id, version, _cfg in rows}
    return cycles, versions


def _protocol_list_cycle(protocol_date: date, cfg: CycleConfig | None, *, today: date) -> ProtocolListCycle:
    """Zyklus eines Protokolls fuer die Gruppierung der Liste - dieselben Grenzen wie die
    Protokoll-Nummerierung (ProtocolService._cycle_bounds), Vorlage ohne Zyklus = Kalenderjahr
    (Reset 31.12., wie dort). Name: Muster der CycleConfig, sonst "<Name> <cy>/<cy_end>"."""
    reset_month, reset_day = (cfg.reset_month, cfg.reset_day) if cfg is not None else (12, 31)
    start, end = service._cycle_bounds(protocol_date, reset_month=reset_month, reset_day=reset_day)
    cycle_year = start.year
    if cfg is None:
        key, name = f"year:{cycle_year}", None
    else:
        key = f"{cfg.public_id}:{cycle_year}"
        name = (
            format_cycle_name(cfg.name_pattern, cycle_year)
            if cfg.name_pattern
            else f"{cfg.name} {format_cycle_name(None, cycle_year)}"
        )
    return ProtocolListCycle(
        key=key,
        name=name,
        cycle_year=cycle_year,
        start_date=start,
        end_date=end,
        is_current=start <= today <= end,
    )


def _export_view_clause(db: Session, user: CurrentUser | None) -> list:
    """Welches Protokoll-PDF die Person als «das» PDF verlinkt bekommt - dieselben Regeln wie
    AccessService.export_file_allows (1.14, ein PDF pro Protokollstand): das finale PDF
    abgeschlossener Protokolle für alle Leser, PDFs offener Protokolle nur für Personen mit
    Bearbeitungsrecht (und den Datenrechten des Inhalts). Ohne Person (interne Aufrufe) keine
    Einschränkung ausser Fassungen aus der Zeit vor 1.14."""
    from app.documents.service import closed_protocol_export_clause, draft_protocol_export_clause, legacy_variant_clause

    if user is None:
        return [not_(legacy_variant_clause())]
    return [or_(closed_protocol_export_clause(db, user), draft_protocol_export_clause(db, user))]


def _reading_circle_infos(db: Session, protocols: list, user: CurrentUser | None) -> dict[int, tuple[str | None, object]]:
    """Lesekreis je Protokoll für den Kopf (1.16, L2/L3): Name und «Stand vom» (``frozen_at`` des
    eingefrorenen Stands). Eingefrorene Stände fehlen in der Kreisliste - der Name kommt deshalb
    mit dem Protokoll. Den Namen sieht nur, wer Kreise zur Auswahl sieht (wie GET /reading-circles)."""
    from app.models import Circle

    ids = {p.reading_circle_id for p in protocols if p.reading_circle_id is not None}
    if not ids:
        return {}
    tenant_ids = {p.tenant_id for p in protocols}
    may_see_name = user is not None and (
        user.can(P.READING_CIRCLES_MANAGE) or user.can(P.TEMPLATES_MANAGE) or user.can(P.MEETINGS_EDIT)
    )
    rows = db.execute(
        select(Circle.id, Circle.name, Circle.frozen_at).where(Circle.id.in_(sorted(ids)), Circle.tenant_id.in_(sorted(tenant_ids)))
    ).all()
    return {row.id: (row.name if may_see_name else None, row.frozen_at) for row in rows}


def _build_protocol_reads(db: Session, protocols: list, user: CurrentUser | None = None) -> list[ProtocolRead]:
    """Converts raw Protocol ORM rows to ProtocolRead, bulk-attaching the latest PDF url
    and Word-Import source link. Side-loaded data is looked up by the ORM rows' *internal*
    ids (still available here, before conversion to ProtocolRead's public id) - keep this
    combined instead of splitting into separate pre/post-conversion passes, since anything
    keying off ProtocolRead.id after conversion would only have the public UUID, not the
    internal id these joins need."""
    internal_ids = [p.id for p in protocols]
    if not internal_ids:
        return []

    pdf_rows = db.execute(
        select(DocumentExport.protocol_id, StoredFile.public_id.label("file_public_id"))
        .join(StoredFile, StoredFile.id == DocumentExport.stored_file_id)
        .where(
            DocumentExport.protocol_id.in_(internal_ids),
            DocumentExport.document_type == "protocol",
            *_export_view_clause(db, user),
        )
        .order_by(DocumentExport.created_at.desc(), DocumentExport.id.desc())
    ).all()
    pdf_by_protocol: dict[int, uuid.UUID] = {}
    for row in pdf_rows:
        if row.protocol_id not in pdf_by_protocol:
            pdf_by_protocol[row.protocol_id] = row.file_public_id

    import_rows = db.execute(
        select(
            WordImportDocument.protocol_id,
            WordImportDocument.original_filename,
            StoredFile.public_id.label("stored_file_public_id"),
        )
        .join(StoredFile, StoredFile.id == WordImportDocument.stored_file_id)
        .where(WordImportDocument.protocol_id.in_(internal_ids))
    ).all()
    import_by_protocol = {row.protocol_id: (row.original_filename, row.stored_file_public_id) for row in import_rows}

    cycle_by_template, template_versions = _template_infos(db, {p.template_id for p in protocols})
    circle_infos = _reading_circle_infos(db, protocols, user)
    ProtocolRead.prime_public_ids(db, protocols)
    # Aktueller Zyklus nach Schweizer Datum (sonst zwischen 00:00 und 02:00 der falsche).
    today = todo_fine_service.today()

    result = []
    for p in protocols:
        r = ProtocolRead.model_validate(p)
        r.cycle = _protocol_list_cycle(p.protocol_date, cycle_by_template.get(p.template_id), today=today)
        r.template_latest_version = template_versions.get(p.template_id)
        if p.reading_circle_id in circle_infos:
            r.reading_circle_name, r.reading_circle_frozen_at = circle_infos[p.reading_circle_id]
        if p.id in pdf_by_protocol:
            r.latest_pdf_url = f"/api/stored-files/{pdf_by_protocol[p.id]}/content"
        if p.id in import_by_protocol:
            filename, stored_file_public_id = import_by_protocol[p.id]
            r.import_source_filename = filename
            r.import_source_url = f"/api/stored-files/{stored_file_public_id}/content"
        result.append(r)
    return result



def _ensure_can_approve(db: Session, user: CurrentUser, protocol: Protocol, *, writes_content: bool = False) -> None:
    """Abschliessen = freigeben (Plan «Berechtigungen», Phase 3): braucht meetings.approve; mit
    Vier-Augen-Prinzip der Organisation (tenant.four_eyes_protocols) nicht durch eine Person, die
    das Protokoll angelegt oder Inhalt darin geschrieben hat (Entscheid E2, Tabelle protocol_writer).
    Ein automatisch angelegtes Folgeprotokoll zählt den übernommenen Verfasser nicht mit."""
    require_permission(user, P.MEETINGS_APPROVE)
    tenant = db.get(Tenant, protocol.tenant_id)
    # ``writes_content``: dieselbe Anfrage schreibt auch Inhalt (z. B. Notizen) - dann ist die Person
    # ebenfalls Schreibende und darf nicht im selben Zug abschliessen.
    if tenant is not None and tenant.four_eyes_protocols and (writes_content or collab_events.is_writer(db, protocol.id, user.user_id)):
        raise HTTPException(
            status_code=403,
            detail={"code": "four_eyes_required", "message": "Vier-Augen-Prinzip: Eine andere Person muss das Protokoll abschliessen."},
        )

@router.get("/protocols", response_model=list[ProtocolRead])
def list_protocols(
    q: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    skip: int = Query(default=0, ge=0, le=MAX_QUERY_OFFSET),
    limit: int = Query(default=100, ge=1, le=500),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_READ)
    # Dieselbe Regel wie der Einzelabruf (ProtocolReadScope): mit meetings.read_drafts alles, jeder
    # Status; eingeschränkte Leser die zugewiesenen; übrige Leser nur abgeschlossene; Protokolle mit
    # Lesekreis nur abgeschlossen und nur für Mitglieder (K2).
    read_scope = access_service.protocol_read_scope(db, user)
    protocols = service.list_protocols(
        db,
        tenant_id=user.current_tenant_id,
        query=q,
        status=status_filter,
        visible=None if read_scope is None else read_scope.condition(Protocol),
        skip=skip,
        limit=limit,
    )
    return _build_protocol_reads(db, protocols, user)


class TemplatePreferencePayload(BaseModel):
    template_id: uuid.UUID | None = None


@router.get("/protocols/template-preference", response_model=TemplatePreferencePayload)
def get_template_preference(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_EDIT)
    row = db.get(UserProtocolTemplatePreference, (user.user_id, user.current_tenant_id))
    template = db.get(Template, row.template_id) if row and row.template_id else None
    return {"template_id": template.public_id if template and template.tenant_id == user.current_tenant_id else None}


@router.put("/protocols/template-preference", status_code=status.HTTP_204_NO_CONTENT)
def save_template_preference(payload: TemplatePreferencePayload, db: Session = Depends(get_db),
                             user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_EDIT)
    template_id = None
    if payload.template_id is not None:
        template_id = public_id_service.resolve_internal_id(db, Template, payload.template_id, tenant_id=user.current_tenant_id)
        if template_id is None:
            raise HTTPException(status_code=404, detail="Template not found")
    db.execute(pg_insert(UserProtocolTemplatePreference)
               .values(user_id=user.user_id, tenant_id=user.current_tenant_id, template_id=template_id)
               .on_conflict_do_update(index_elements=["user_id", "tenant_id"], set_={"template_id": template_id}))
    db.commit()


@router.get("/protocols/preview", response_model=dict[str, str | None])
def preview_protocol(template_id: uuid.UUID, protocol_date: date,
                     db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_EDIT)
    template = public_id_service.get_by_public_id(db, Template, template_id, tenant_id=user.current_tenant_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    names = service.preview_names(db, tenant_id=user.current_tenant_id, template=template, protocol_date=protocol_date)
    # Doppel-Hinweis im Dialog «Neues Protokoll» (1.17): ein lesbares Protokoll dieser Vorlage am
    # selben Datum (dieselbe Leseregel wie die Liste, sonst kein Hinweis auf fremde Entwürfe).
    read_scope = access_service.protocol_read_scope(db, user)
    existing = db.scalar(
        select(Protocol.public_id)
        .where(
            Protocol.tenant_id == user.current_tenant_id,
            Protocol.template_id == template.id,
            Protocol.protocol_date == protocol_date,
            *([] if read_scope is None else [read_scope.condition(Protocol)]),
        )
        .order_by(Protocol.id)
        .limit(1)
    )
    return {**names, "existing_protocol_id": str(existing) if existing is not None else None}


@router.get("/protocols/create-suggestion", response_model=ProtocolCreateSuggestion)
def protocol_create_suggestion(template_id: uuid.UUID, db: Session = Depends(get_db),
                               user: CurrentUser = Depends(get_current_user)):
    """Datumsvorschlag «Nächste Sitzung» für den Dialog «Neues Protokoll» (1.17), nur lesend."""
    require_permission(user, P.MEETINGS_EDIT)
    template = public_id_service.get_by_public_id(db, Template, template_id, tenant_id=user.current_tenant_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    read_scope = access_service.protocol_read_scope(db, user)
    return service.create_suggestion(
        db, tenant_id=user.current_tenant_id, template=template, today=todo_fine_service.today(),
        can_read_event=event_read_scope(user).can_read,
        visible=None if read_scope is None else read_scope.condition(Protocol),
    )


@router.post("/protocols/from-template", response_model=dict[str, uuid.UUID], status_code=status.HTTP_201_CREATED)
def create_protocol_from_template(
    payload: ProtocolCreateFromTemplate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    if payload.protocol_number and db.scalar(
        select(Protocol.id).where(Protocol.tenant_id == user.current_tenant_id, Protocol.protocol_number == payload.protocol_number)
    ) is not None:
        # Kollision einer eigenen Eingabe: Hinweis statt UNIQUE-Fehler im Fehlerprotokoll.
        # Der Dienst versucht eine ausdrücklich gesetzte Nummer bewusst nicht neu (Test H4).
        raise HTTPException(status_code=400, detail="Protocol number already exists")
    try:
        protocol_id = service.create_from_template(db, payload, tenant_id=user.current_tenant_id, created_by=user.user_id, actor=user)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Protocol could not be created") from exc
    protocol_public_id = public_id_service.resolve_public_id(db, Protocol, protocol_id)
    return {"id": protocol_public_id}


# Inhalt eines Entwurfs, den nur sieht, wer das Protokoll lesen darf (GET /protocols/{id}).
def _as_slots(db: Session, user: CurrentUser, sessions: list[NextSessionRead]) -> list[NextSessionRead]:
    """Kommende Sitzungen sind geplant/vorbereitet, also Entwürfe. Konten ohne
    meetings.read_drafts (und ohne Zuordnung) sehen sie nur als Termin: Datum, Zeit und Ort aus
    dem verknüpften Termin sowie die eigene An-/Abmeldung - kein Titel, keine Nummer, kein Status
    und keine Anwesenheit anderer (1.12.2, B-4; der Entwurf selbst ergibt 404, RBAC S-2)."""
    from app.models.entities import Event

    result: list[NextSessionRead] = []
    for session in sessions:
        if session.protocol is None:
            continue
        event = None
        if session.protocol.event_id is not None:
            event = public_id_service.get_by_public_id(db, Event, session.protocol.event_id, tenant_id=user.current_tenant_id)
            if not event_read_scope(user).can_read(event):
                event = None  # Klassifizierung (K6): Zeit/Ort nur von sichtbaren Terminen
        slot = NextSessionSlot(
            date=event.event_date if event is not None else session.protocol.protocol_date,
            start_time=event.start_time if event is not None else None,
            end_time=event.end_time if event is not None else None,
            location=event.location if event is not None else None,
        )
        own = [entry for entry in session.entries if entry.participant_id == user.user_public_id]
        result.append(NextSessionRead(slot=slot, entries=own))
    return result


def _with_own_rsvp(db: Session, user: CurrentUser, sessions: list[NextSessionRead], protocols: list[NextSessionRead]) -> list[NextSessionRead]:
    """Eigene Rückmeldung zum Termin jeder Sitzung (1.16): Widget «Nächste Sitzung» mit «Ich komme».
    ``protocols`` sind die ungekürzten Sitzungen in derselben Reihenfolge (Termin des Protokolls)."""
    from app.models.entities import Event
    from app.services import event_attendance_service

    for session, source in zip(sessions, protocols):
        if source.protocol is None or source.protocol.event_id is None:
            continue
        event = public_id_service.get_by_public_id(db, Event, source.protocol.event_id, tenant_id=user.current_tenant_id)
        # Klassifizierung (K6): Zu-/Absage nur für sichtbare Termine (wie «Meine Termine»)
        if event is None or not event.attendance_enabled or not event_read_scope(user).can_read(event):
            continue
        # Nur lesen (SECURITY-RULES 3.1): eigene Einladung gespeichert oder virtuell
        row = event_attendance_service.own_view(db, event, user.user_id)
        if row is not None and not row.no_longer_invited:
            # Termin-ID nur für die eigene Einladung (auch im neutralen Eintrag: zu-/absagen, K6)
            session.event_id = event.public_id
            session.invited = True
            session.my_rsvp = row.rsvp
            session.my_rsvp_late = row.rsvp_late
            session.can_respond = event.attendance_closed_at is None and event_attendance_service._now() < event_attendance_service.starts_at(event)
    return sessions


def _sessions_for(db: Session, user: CurrentUser, sessions: list[NextSessionRead]) -> list[NextSessionRead]:
    """Kommende Sitzungen je Protokoll nach derselben Leseregel wie GET /protocols/{id}: lesbare
    voll, alle übrigen nur als neutraler Termin (Datum, Zeit, Ort, eigene An-/Abmeldung). So
    erscheint eine Sitzung mit Lesekreis ausserhalb des Kreises bzw. über der eigenen Stufe ohne
    Titel, Nummer und Anwesenheit anderer (K2-Rest, K3; Entscheid «vertrauliche Termine als
    neutraler Block»)."""
    visible = access_service.protocol_visibility(db, user)
    public_ids = [session.protocol.id for session in sessions if session.protocol is not None]
    rows = {
        row.public_id: row
        for row in db.scalars(
            select(Protocol).where(Protocol.public_id.in_(public_ids), Protocol.tenant_id == user.current_tenant_id)
        )
    } if public_ids else {}
    result: list[NextSessionRead] = []
    for session in sessions:
        if session.protocol is None:
            continue
        row = rows.get(session.protocol.id)
        if row is not None and visible(row):
            result.append(session)
        else:
            result.extend(_as_slots(db, user, [session]))
    return _with_own_rsvp(db, user, result, [session for session in sessions if session.protocol is not None])


@router.get("/protocols/next-session", response_model=NextSessionRead)
def get_next_session(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_READ)
    if access_service._is_restricted_reader(db, user):
        # Wie upcoming-sessions: eingeschränkte Leser nur zugewiesene Protokolle (S-3).
        protocol_ids = access_service.repository.list_protocol_ids(db, user_id=user.user_id, tenant_id=user.current_tenant_id)
        sessions = service.get_upcoming_sessions_attendance(db, user.current_tenant_id, protocol_ids=protocol_ids)
        sessions = _sessions_for(db, user, sessions[:1])
        return sessions[0] if sessions else NextSessionRead()
    next_session = service.get_next_session_attendance(db, user.current_tenant_id)
    sessions = _sessions_for(db, user, [next_session])
    return sessions[0] if sessions else NextSessionRead()


@router.get("/protocols/upcoming-sessions", response_model=list[NextSessionRead])
def get_upcoming_sessions(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_READ)
    if access_service._is_restricted_reader(db, user):
        # Zugeordnete Protokolle; ein Protokoll mit Lesekreis bzw. höherer Stufe nur als Termin
        protocol_ids = access_service.repository.list_protocol_ids(db, user_id=user.user_id, tenant_id=user.current_tenant_id)
        return _sessions_for(db, user, service.get_upcoming_sessions_attendance(db, user.current_tenant_id, protocol_ids=protocol_ids))
    return _sessions_for(db, user, service.get_upcoming_sessions_attendance(db, user.current_tenant_id))


@router.post("/protocols/{protocol_id}/attendance/{participant_id}/excuse", response_model=dict[str, str | int])
def excuse_participant(
    protocol_id: uuid.UUID,
    participant_id: uuid.UUID,
    payload: AttendanceExcusePayload = AttendanceExcusePayload(),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    # Wie die übrigen Schreibrouten: wer das Protokoll nicht lesen darf, bekommt 404.
    protocol = _get_writable_protocol_or_404(db, protocol_id, user)
    participant_internal_id = public_id_service.resolve_internal_id(db, Participant, participant_id, tenant_id=user.current_tenant_id)
    if participant_internal_id is None:
        raise HTTPException(status_code=404, detail="Participant not found")
    # Frozen (abgeschlossen) protocols must never have their attendance/fines touched after
    # the fact - matches the guard every other write path on a protocol's content goes through.
    service.get_protocol_or_404_not_frozen(db, protocol.id)
    # Offene Busse nur mitentfernen, wer Bussen löschen darf (wie DELETE /fines/{id}: fines.manage
    # inkl. schreibendem Modul «finance»); sonst bleibt sie stehen und die Kasse entscheidet.
    removed_fine_ids: list[int] = []
    try:
        updated = service.set_attendance_excused(
            db, protocol.id, participant_internal_id, payload.excused,
            clear_pending_fine=user.can(P.FINES_MANAGE), removed_fine_ids=removed_fine_ids, commit=False,
            actor_id=user.user_id,
        )
        if not updated:
            db.rollback()
            raise HTTPException(status_code=404, detail="No attendance entry found for this participant")
        # Audit in derselben Transaktion wie das Löschen der Bussen
        for fine_id in removed_fine_ids:
            audit.log(db, action="fine.deleted", actor=user, entity_type="attendance_fine", entity_id=fine_id,
                      details={"reason": "attendance_excused"}, commit=False)
        # Anwesenheit ist Protokollinhalt: die Person gilt als Schreibende (Vier-Augen, E2)
        collab_events.record_writer(db, protocol.id, user.user_id)
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Attendance status could not be updated") from exc
    # Ohne fines.manage bleiben offene Bussen stehen: die Oberfläche sagt das (Hinweis «die Kasse
    # entscheidet»), statt still «entschuldigt» zu melden.
    fines_kept = 0
    # Bussen aus (core/fines_switch.py): kein Bussen-Hinweis, die Bussen bleiben unverändert stehen
    if payload.excused and not user.can(P.FINES_MANAGE) and user.has_feature(F.FINES, write=False):
        fines_kept = int(db.scalar(
            select(func.count()).select_from(AttendanceFine).where(
                AttendanceFine.protocol_id == protocol.id,
                AttendanceFine.participant_id == participant_internal_id,
                AttendanceFine.status == "pending",
            )
        ) or 0)
    return {"message": "Participant excused" if payload.excused else "Participant marked unentschuldigt", "fines_kept": fines_kept}


@router.get("/protocols/{protocol_id}", response_model=ProtocolRead)
def get_protocol(protocol_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_READ)
    # Protokoll und Revision in einer Abfrage (Abfragebudget protocol_detail: die Revision kostete
    # sonst eine eigene Abfrage je Aufruf). Gleiche Mandantenprüfung wie _get_protocol_or_404; die
    # Revision steht vor dem Inhalt fest - was danach geladen wird, ist mindestens so neu
    # (Collaboration 1.7, Nachladen im Editor).
    statement = (
        select(Protocol, ProtocolRevision.revision)
        .outerjoin(ProtocolRevision, ProtocolRevision.protocol_id == Protocol.id)
        .where(Protocol.public_id == protocol_id)
    )
    if user.current_tenant_id is not None:
        statement = statement.where(Protocol.tenant_id == user.current_tenant_id)
    row = db.execute(statement).first()
    if row is None:
        raise HTTPException(status_code=404, detail="Protocol not found")
    protocol, revision = row
    access_service.ensure_can_read_protocol(db, user, protocol.id)
    read = _build_protocol_reads(db, [protocol], user)[0]
    read.revision = int(revision or 0)
    return read


@router.get("/protocols/{protocol_id}/pdf-coverage")
def get_protocol_pdf_coverage(protocol_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Was im Editor Inhalt hat, aber nicht im PDF erscheint (Markierung im Editor,
    app/documents/export_coverage.py). Liest nur; der Savepoint wird zurückgerollt."""
    from app.documents.context import DocumentPermissionError
    from app.documents.export_coverage import protocol_pdf_coverage

    require_permission(user, P.MEETINGS_READ)
    protocol = _get_protocol_or_404(db, protocol_id, user)
    access_service.ensure_can_read_protocol(db, user, protocol.id)
    try:
        coverage = protocol_pdf_coverage(db, user, user.current_tenant_id, protocol)
    except DocumentPermissionError as exc:
        raise HTTPException(status_code=403, detail="Not allowed") from exc
    return coverage.as_dict()


@router.patch("/protocols/{protocol_id}", response_model=ProtocolRead)
def patch_protocol(
    protocol_id: uuid.UUID,
    payload: ProtocolUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    existing = _get_writable_protocol_or_404(db, protocol_id, user)
    protocol_id = existing.id
    # Audit MAIN-BE-011: Protokollzeile bis zum Commit sperren und frisch lesen, damit
    # zwei gleichzeitige Saves mit gleichem erwarteten Stand nicht beide durchgehen.
    # Ebenso beim Statuswechsel (Audit 2026-11): klicken zwei Personen gleichzeitig
    # «abschliessen», sieht die zweite den neuen Status und löst die Übergangs-Hooks
    # (PDF, Benachrichtigungen, Momentaufnahmen) nicht ein zweites Mal aus.
    # Immer sperren (auch für Titel/Datum): sonst prüft die Frozen-Regel unten einen veralteten
    # Status und eine Änderung landet in einem gleichzeitig abgeschlossenen Protokoll.
    existing = db.scalar(
        select(Protocol).where(Protocol.id == protocol_id).with_for_update().execution_options(populate_existing=True)
    )
    # Vor dem Update festhalten: existing ist dasselbe Objekt, das update_protocol ändert.
    previous_status = existing.status
    if payload.status == "abgeschlossen" and previous_status != "abgeschlossen":
        _ensure_can_approve(db, user, existing, writes_content=bool((_FROZEN_CONTENT_FIELDS - {"track_changes_enabled"}) & payload.model_fields_set))
    if previous_status == "abgeschlossen" and payload.status is not None and payload.status != "abgeschlossen":
        # Rückwärts aus «abgeschlossen» hebt die Freigabe auf - wie revert-status nur mit meetings.approve
        # und (1.13) «Abgeschlossene Daten ändern» samt Begründung. Die Begründung kennt nur
        # revert-status; hier gibt es deshalb keinen Weg zurück.
        require_permission(user, P.MEETINGS_APPROVE)
        require_permission(user, P.HISTORY_EDIT)
        raise HTTPException(
            status_code=409,
            detail={"code": "reopen_requires_reason", "message": "Reopen a finalized protocol via revert-status with a reason"},
        )
    if previous_status == "abgeschlossen" and _FROZEN_CONTENT_FIELDS & payload.model_fields_set:
        # Abgeschlossen = eingefrorener Stand, zu dem das signierte PDF passt. Ändern nur nach
        # dem Zurückstufen (Audit 2026-11, vorher liefen Titel/Datum/Notizen hier durch).
        raise HTTPException(status_code=409, detail="Protocol is already abgeschlossen")
    if (
        payload.session_notes is not None
        and payload.expected_session_notes is not None
        and payload.expected_session_notes != (existing.session_notes or "")
    ):
        raise HTTPException(
            status_code=409,
            detail="Die Sitzungsnotizen wurden zwischenzeitlich geändert. Der lokale Entwurf bleibt erhalten.",
        )
    changed_fields = set(payload.model_fields_set) - {"expected_session_notes"}
    _note_protocol_update(db, protocol_id, changed_fields, user)
    try:
        protocol = service.update_protocol(db, protocol_id, payload, actor_user_id=user.user_id, notify_todos=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Protocol could not be updated") from exc
    if protocol is None:
        raise HTTPException(status_code=404, detail="Protocol not found")
    if payload.status is not None and payload.status != previous_status:
        audit.log(db, action="protocol.status_changed", actor=user, entity_type="protocol", entity_id=protocol_id,
                  details={"from": previous_status, "to": payload.status})
        if payload.status == "abgeschlossen":
            # Signiertes Protokoll-PDF als dauerhafter Auftrag für den job-worker (CONC-020) statt
            # als BackgroundTask im Request-Prozess (ging bei Neustart oder belegtem Compile-Platz verloren).
            document_render_jobs.enqueue_protocol_pdf(db, protocol=protocol)
    _broadcast_protocol_update(db, protocol, changed_fields, previous_status, user)
    return protocol


_PREVIOUS_STATUS: dict[str, str] = {
    "vorbereitet": "geplant",
    "durchgeführt": "vorbereitet",
    "abgeschlossen": "durchgeführt",
}


@router.post("/protocols/{protocol_id}/revert-status", response_model=ProtocolRead)
def revert_protocol_status(
    protocol_id: uuid.UUID,
    payload: ProtocolRevertRequest | None = None,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_EDIT)
    existing = _get_writable_protocol_or_404(db, protocol_id, user)
    # Zeile sperren wie beim Vorwärts-Statuswechsel (patch_protocol).
    existing = db.scalar(
        select(Protocol).where(Protocol.id == existing.id).with_for_update().execution_options(populate_existing=True)
    )
    # Vor dem Update sichern: update_protocol ändert dasselbe ORM-Objekt, danach wäre
    # existing.status schon der neue Status und das Audit-Log hielte from == to fest.
    current_status = existing.status
    prev = _PREVIOUS_STATUS.get(current_status)
    if prev is None:
        raise HTTPException(status_code=400, detail="Protocol is already at the initial status")
    if current_status == "abgeschlossen":
        # Abgeschlossen = freigegeben: die Freigabe aufheben darf nur, wer freigeben darf -
        # sonst stuft ein Konto ohne meetings.approve (z. B. «Aktuar» mit Vier-Augen) ein
        # freigegebenes Protokoll zurück, ändert es und verbirgt es vor Lesern ohne Entwurfsrecht.
        require_permission(user, P.MEETINGS_APPROVE)
        # 1.13: Wiedereröffnen eingefrorener Daten verlangt «Abgeschlossene Daten ändern» und eine
        # Begründung (Audit) - verschärft, nie gelockert.
        require_permission(user, P.HISTORY_EDIT)
        reopen_reason = (payload.reason or "").strip() if payload is not None else ""
        if len(reopen_reason) < 3:
            raise HTTPException(status_code=422, detail={"code": "reason_required", "message": "Reason required to reopen a finalized protocol"})
    _note_protocol_update(db, existing.id, {"status"}, user)
    try:
        protocol = service.update_protocol(db, existing.id, ProtocolUpdate(status=prev))
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Status could not be reverted") from exc
    if protocol is None:
        raise HTTPException(status_code=404, detail="Protocol not found")
    revert_details: dict = {"from": current_status, "to": prev}
    if current_status == "abgeschlossen":
        revert_details["reason"] = (payload.reason or "").strip() if payload is not None else ""
    audit.log(db, action="protocol.status_reverted", actor=user, entity_type="protocol", entity_id=existing.id,
              details=revert_details)
    _broadcast_protocol_update(db, protocol, {"status"}, current_status, user)
    return protocol


@router.post("/protocols/{protocol_id}/sync-template", response_model=ProtocolTemplateSyncRead)
def sync_protocol_with_template(
    protocol_id: uuid.UUID,
    dry_run: bool = Query(False),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Elemente eines offenen Protokolls aus der aktuellen Vorlage neu laden, erfasste Daten
    bleiben erhalten. Mit dry_run=true nur die Übersicht der Änderungen."""
    require_permission(user, P.MEETINGS_EDIT)
    existing = _get_writable_protocol_or_404(db, protocol_id, user)
    if not dry_run:
        collab_events.note_change(db, existing.id, "template_sync", actor_user_id=user.user_id)
    try:
        summary = service.sync_with_template(db, existing.id, dry_run=dry_run)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Protocol could not be synced with its template") from exc
    if summary["applied"]:
        audit.log(db, action="protocol.template_synced", actor=user, entity_type="protocol", entity_id=existing.id,
                  details={key: value for key, value in summary.items() if key != "applied"})
        _broadcast_template_synced(db, existing.id, user)
    return summary


# Übernahme von Traktanden-Abweichungen in die Vorlage je Konto (Editor 1a)
TEMPLATE_CHANGES_APPLY_LIMIT_PER_MINUTE = 20
agenda_service = ProtocolAgendaService()


@router.get("/protocols/{protocol_id}/template-changes", response_model=ProtocolTemplateChangesRead)
def get_protocol_template_changes(
    protocol_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Traktanden-Abweichungen des Protokolls gegenüber seiner Vorlage (neu, umbenannt,
    ausgeblendet, Reihenfolge) für den Dialog beim Abschliessen. Lesbar für alle mit Leserecht
    am Protokoll; can_apply sagt, ob die Übernahme erlaubt ist (templates.edit)."""
    require_permission(user, P.MEETINGS_READ)
    protocol = _get_readable_protocol_or_404(db, protocol_id, user)
    template = db.get(Template, protocol.template_id)
    if not access_service.can_read_template(db, user, protocol.template_id):
        # Eingeschränkte Leser ohne Zuweisung der Vorlage sehen keine Vorlagendaten
        return ProtocolTemplateChangesRead(
            template_id=template.public_id, template_name="", template_version=template.version, can_apply=False, changes=[]
        )
    result = agenda_service.template_changes(db, protocol)
    can_apply = user.can(P.TEMPLATES_EDIT) and user.can(P.MEETINGS_EDIT)
    return ProtocolTemplateChangesRead(**result, can_apply=can_apply)


@router.post("/protocols/{protocol_id}/template-changes/apply", response_model=ProtocolTemplateChangesApplyRead)
def apply_protocol_template_changes(
    protocol_id: uuid.UUID,
    payload: ProtocolTemplateChangesApply,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Ausgewählte Traktanden-Abweichungen in die Vorlage übernehmen (Recht zur
    Vorlagenbearbeitung). Ändert nur die Vorlage (Version steigt einmal), das Protokoll wird
    höchstens mit dem neuen Vorlagen-Traktandum verknüpft; jeder Protokollstatus erlaubt."""
    # meetings.edit: die Übernahme verknüpft das Protokoll-Traktandum mit dem neuen Vorlagen-
    # Traktandum und setzt die Abweichungs-Merker zurück (Buchhaltungsspalten, kein Inhalt) - auch
    # im abgeschlossenen Protokoll; templates.edit für die Vorlage selbst.
    require_permission(user, P.MEETINGS_EDIT)
    require_permission(user, P.TEMPLATES_EDIT)
    enforce_rate_limit(
        f"protocol-template-changes-apply:{user.user_id}", limit=TEMPLATE_CHANGES_APPLY_LIMIT_PER_MINUTE, period_seconds=60
    )
    protocol = _get_writable_protocol_or_404(db, protocol_id, user)
    if not access_service.can_read_template(db, user, protocol.template_id):
        # Protokoll ist lesbar (Vorlage also bekannt), nur die Vorlage nicht zugewiesen: 403
        raise HTTPException(status_code=403, detail="Template not accessible")
    try:
        applied, remaining = agenda_service.apply_template_changes(
            db, protocol, keys=payload.keys, expected_template_version=payload.expected_template_version
        )
        version = remaining["template_version"]
        audit.log(
            db,
            action="template.agenda_changes_applied",
            actor=user,
            entity_type="template",
            entity_id=protocol.template_id,
            details={
                "protocol_id": str(protocol.public_id),
                "keys": applied,
                "template_version": version,
            },
            commit=False,
        )
        db.commit()
    except ChangesOutdated as exc:
        # Vor jedem Schreiben geprüft; get_db beendet die Transaktion
        raise HTTPException(
            status_code=409,
            detail={
                "code": "changes_outdated",
                "message": "Die Abweichungen haben sich inzwischen geändert",
                "changes": jsonable_encoder(exc.changes["changes"]),
            },
        ) from None
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Template could not be updated") from exc
    return ProtocolTemplateChangesApplyRead(applied=applied, template_version=version, changes=remaining["changes"])


def _readable_pending(db: Session, user: CurrentUser, items: list[TodoListItem]) -> list[TodoListItem]:
    scope = access_service.protocol_read_scope(db, user)
    if scope is None:
        return items
    public_ids = {item.protocol_id for item in items if item.protocol_id is not None}
    readable = set(db.scalars(select(Protocol.public_id).where(Protocol.public_id.in_(public_ids), scope.condition(Protocol)))) if public_ids else set()
    return [item for item in items if item.protocol_id in readable]


@router.get("/protocols/{protocol_id}/pending-todos", response_model=list[TodoListItem])
def get_pending_todos(
    protocol_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Open session todos from earlier protocols of the same template. Abgeschlossene
    Protokolle zeigen den Stand beim Abschluss (Momentaufnahme)."""
    require_permission(user, P.MEETINGS_READ)
    protocol = _get_readable_protocol_or_404(db, protocol_id, user)
    snapshot = todo_service.frozen_snapshot(protocol)
    if snapshot is not None:
        # Die Momentaufnahme enthält offene Pendenzen ALLER früheren Protokolle der Vorlage - beim
        # Lesen auf die Protokolle filtern, die die Person lesen darf (Lesekreise K2, Entwürfe,
        # eingeschränkte Leser), wie die Live-Liste unten.
        return _readable_pending(db, user, todo_service.snapshot_pending(snapshot))
    return todo_service.list_pending_for_protocol(
        db,
        protocol_id=protocol.id,
        template_id=protocol.template_id,
        protocol_date=protocol.protocol_date,
        # Offene Pendenzen früherer Protokolle nur aus lesbaren (eingeschränkte Leser, 1.12.2)
        protocol_scope=access_service.protocol_read_scope(db, user),
    )


@router.get("/protocols/{protocol_id}/period", response_model=dict[str, str | None])
def get_protocol_period(
    protocol_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Datum des vorherigen Protokolls und Zyklusgrenzen (Finanz- und Bussenblöcke)."""
    require_permission(user, P.MEETINGS_READ)
    protocol = _get_readable_protocol_or_404(db, protocol_id, user)
    return protocol_period_service.protocol_period(db, protocol)


@router.get("/protocols/{protocol_id}/cycle-events", response_model=ProtocolCycleEventsRead)
def get_cycle_events(
    protocol_id: uuid.UUID,
    scope: str = Query("current", pattern="^(current|all)$"),
    search: str = Query(""),
    skip: int = Query(0, ge=0, le=MAX_QUERY_OFFSET),
    limit: int = Query(200, ge=1, le=500),
    cycle_config_id: uuid.UUID | None = Query(None),
    cycle_offset: int = Query(0, ge=-10, le=10),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Termin-Pool für die Planungsmodus-Popups (Terminübersicht, Checkbox-Auswahl).

    scope=current: nur Termine des aktuellen Zyklus des Protokolls (Template-CycleConfig
    + protocol_date). Fällt auf alle Termine zurück (cycle=null), wenn kein Zyklus
    konfiguriert ist. scope=all: alle Termine des Mandanten, unabhängig vom Zyklus.
    cycle_config_id/cycle_offset: Termine eines bestimmten Zyklus relativ zum
    Protokolldatum (Zyklus-Filter automatischer Matrix-Spalten), überschreibt scope.
    """
    require_permission(user, P.MEETINGS_READ)
    protocol = _get_readable_protocol_or_404(db, protocol_id, user)
    try:
        items, total, cycle = event_service.list_for_protocol_cycle(
            db, protocol=protocol, scope=scope, search=search, skip=skip, limit=limit,
            cycle_config_public_id=cycle_config_id, cycle_offset=cycle_offset, read_scope=event_read_scope(user),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    return ProtocolCycleEventsRead(items=items, total=total, cycle=cycle)


@router.post("/protocols/{protocol_id}/quick-todos", response_model=dict, status_code=status.HTTP_201_CREATED)
def create_quick_todo(
    protocol_id: uuid.UUID,
    payload: QuickTodoCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Create a session todo, auto-creating the Sitzungsnotizen element+block if needed."""
    require_permission(user, P.MEETINGS_EDIT)
    existing = _get_writable_protocol_or_404(db, protocol_id, user)
    # Same freeze guard as todos.py's create_todo/patch_todo/delete_todo - a frozen
    # (abgeschlossen) protocol must not gain new blocks/todos after the fact.
    # Zeile vorher sperren und frisch lesen (wie patch_protocol): ein gleichzeitiger Abschluss wird
    # abgewartet, die Frozen-Prüfung sieht dann den neuen Status.
    db.scalar(select(Protocol).where(Protocol.id == existing.id).with_for_update().execution_options(populate_existing=True))
    service.get_protocol_or_404_not_frozen(db, existing.id)
    collab_events.note_change(db, existing.id, "todos", actor_user_id=user.user_id)
    try:
        block, todo = service.create_quick_todo(
            db,
            protocol_id=existing.id,
            task=payload.task,
            tag=payload.tag,
            created_by=user.user_id,
        )
    except ValueError as exc:
        from app.api.routes.todos import todo_value_error

        db.rollback()
        raise todo_value_error(exc) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Todo could not be created") from exc
    # Schnell-Pendenzen wurden gar nicht live verteilt (F-08); evtl. neuer Block «Sitzungsnotizen»
    from app.api.routes.todos import _broadcast_block_todos

    _broadcast_block_todos(db, existing.id, block.id, user)
    return {
        "block_id": block.public_id,
        "todo_id": todo.public_id,
        "element_id": public_id_service.resolve_public_id(db, ProtocolElement, block.protocol_element_id),
    }


def _delete_protocol_with_files(db: Session, existing: Protocol, user: CurrentUser, delete_file_ids: set[uuid.UUID] | None) -> DeletionResultRead:
    """Gemeinsamer Ablauf von DELETE (alle Dateien) und POST …/delete (Auswahl) - PRIV-004."""
    from app.services.file_service import FileService

    service.get_protocol_or_404_not_frozen(db, existing.id)
    # attendance_fine hängt per ON DELETE CASCADE am Protokoll: Löschen entfernte die Bussen
    # (auch einkassierte) mit. Bussen löschen ist fines.manage (+ Modul «finance»), nicht
    # meetings.edit - ohne das Recht zuerst die Kasse die Bussen entfernen lassen.
    # Sperren in derselben Reihenfolge wie Kassieren/Wiedereröffnen (erst Busse, dann Protokoll),
    # damit sich die Wege nicht gegenseitig verklemmen:
    # 1. Bussen des Protokolls: ein laufendes Kassieren wird abgewartet - sonst nähme das CASCADE
    #    die inzwischen kassierte Busse mit (Buchung ohne Busse).
    # 2. Protokollzeile (FOR UPDATE): wartet auf einen laufenden Abschluss, auf gleichzeitig
    #    angelegte Bussen und Buchungen (deren Fremdschlüssel bzw. Sperre auf das Protokoll); was
    #    danach kommt, wartet auf das Löschen. Erst danach prüfen, mit frisch gelesenem Stand.
    db.execute(select(AttendanceFine.id).where(AttendanceFine.protocol_id == existing.id).with_for_update())
    locked_status = db.scalar(select(Protocol.status).where(Protocol.id == existing.id).with_for_update())
    if locked_status is None:
        raise HTTPException(status_code=404, detail="Protocol not found")
    if locked_status == "abgeschlossen":
        raise HTTPException(status_code=409, detail="Protocol is already abgeschlossen")
    fine_rows = db.execute(select(AttendanceFine.id, AttendanceFine.status).where(AttendanceFine.protocol_id == existing.id)).all()
    # Einkassierte Bussen haben eine Buchung in der Kasse: mitlöschen liesse sie verwaist zurück.
    # Unabhängig vom Recht zuerst in der Kasse wieder öffnen.
    if any(row.status == "collected" for row in fine_rows):
        raise HTTPException(
            status_code=409, detail={"code": "protocol_has_collected_fines", "message": "Protocol has collected attendance fines"}
        )
    if fine_rows and not user.can(P.FINES_MANAGE):
        raise HTTPException(status_code=409, detail={"code": "protocol_has_fines", "message": "Protocol has attendance fines"})
    # Buchungen gehören der Kasse, nicht dem Protokoll: ein Protokoll mit Buchungen (von Hand im
    # Protokoll erfasst oder aus dort kassierten Bussen) lässt sich nicht löschen, sonst änderte
    # meetings.edit den Kontostand bzw. verlöre den Bezug (Fachentscheid 1.10.1). Zuerst die Kasse
    # die Buchungen entfernen lassen. Der Fremdschlüssel ist zusätzlich ON DELETE SET NULL (0493).
    if db.scalar(select(FinanceTransaction.id).where(FinanceTransaction.protocol_id == existing.id).limit(1)) is not None:
        raise HTTPException(
            status_code=409, detail={"code": "protocol_has_transactions", "message": "Protocol has finance transactions"}
        )
    audit_details = {"protocol_number": existing.protocol_number, "title": existing.title, "status": existing.status}
    if fine_rows:
        # Die Bussen verschwinden per ON DELETE CASCADE mit dem Protokoll - nachvollziehbar im Audit
        audit_details["deleted_fines"] = [{"id": row.id, "status": row.status} for row in fine_rows]
    protocol_internal_id = existing.id
    try:
        result = deletion_service.delete_protocol(db, existing, delete_file_ids=delete_file_ids, actor_user_id=user.user_id, file_service=FileService())
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Protocol could not be deleted") from exc
    audit.log(
        db, action="protocol.deleted", actor=user, entity_type="protocol", entity_id=protocol_internal_id,
        details={**audit_details, "deleted_files": result.deleted_files, "kept_files": result.kept_files},
    )
    return DeletionResultRead(deleted_files=result.deleted_files, kept_files=result.kept_files, untouched_files=result.untouched_files)


@router.get("/protocols/{protocol_id}/deletion-preview", response_model=DeletionPreview)
def preview_protocol_deletion(
    protocol_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Welche Bilder mit dem Protokoll verschwinden würden (Lösch-Dialog, Datenschutz-Audit PRIV-004)."""
    require_permission(user, P.MEETINGS_EDIT)
    existing = _get_writable_protocol_or_404(db, protocol_id, user)
    return deletion_service.preview_read(deletion_service.protocol_preview(db, existing))


@router.post("/protocols/{protocol_id}/delete", response_model=DeletionResultRead)
def delete_protocol_with_selection(
    protocol_id: uuid.UUID,
    payload: DeletionRequest,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Löscht das Protokoll; gewählte Bilder werden mitgelöscht, die übrigen in die Galerie übernommen."""
    require_permission(user, P.MEETINGS_EDIT)
    existing = _get_writable_protocol_or_404(db, protocol_id, user)
    return _delete_protocol_with_files(db, existing, user, set(payload.delete_file_ids))


@router.delete("/protocols/{protocol_id}", response_model=dict[str, str])
def delete_protocol(
    protocol_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Ohne Auswahl: alle Bilder, die nur dieses Protokoll verwendet, werden mitgelöscht."""
    require_permission(user, P.MEETINGS_EDIT)
    existing = _get_writable_protocol_or_404(db, protocol_id, user)
    _delete_protocol_with_files(db, existing, user, None)
    return {"message": "Protocol deleted"}


class ElementPositionPayload(BaseModel):
    element_id: uuid.UUID


@router.get("/protocols/{protocol_id}/scroll-position")
def get_element_position(
    protocol_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_READ)
    # Audit S11, 2026-08-16: only the read role (any tenant) was checked before, no
    # protocol-tenant scoping - the (user_id, protocol_id) key limits blast radius (can only
    # ever affect this user's own remembered scroll position), but a fremde protocol_id
    # should still 404 rather than silently succeed.
    protocol = _get_readable_protocol_or_404(db, protocol_id, user)
    row = db.get(UserProtocolScroll, (user.user_id, protocol.id))
    if row is None:
        return {"element_id": None}
    return {"element_id": public_id_service.resolve_public_id(db, ProtocolElement, row.last_element_id)}


@router.put("/protocols/{protocol_id}/scroll-position", status_code=status.HTTP_204_NO_CONTENT)
def save_element_position(
    protocol_id: uuid.UUID,
    payload: ElementPositionPayload,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.MEETINGS_READ)
    # Audit S11, 2026-08-16 - see get_element_position's identical check above.
    protocol = _get_readable_protocol_or_404(db, protocol_id, user)
    # Nur Elemente dieses Protokolls (Security-Audit SEC-015).
    element = db.scalars(
        select(ProtocolElement).where(ProtocolElement.public_id == payload.element_id, ProtocolElement.protocol_id == protocol.id)
    ).first()
    if element is None:
        raise HTTPException(status_code=404, detail="Element not found")
    element_internal_id = element.id
    stmt = (
        pg_insert(UserProtocolScroll)
        .values(user_id=user.user_id, protocol_id=protocol.id, last_element_id=element_internal_id)
        .on_conflict_do_update(
            index_elements=["user_id", "protocol_id"],
            set_={"last_element_id": element_internal_id, "updated_at": func.now()},
        )
    )
    db.execute(stmt)
    db.commit()
