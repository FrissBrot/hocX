"""Projekt-Kern (1.19 P1): Projekte, Projektarten und typisierte Verknüpfungen - nur API, die Oberfläche
folgt mit P2.

Lesen ``projects.read`` (Feature ``projects``, ``write=False``), Schreiben ``projects.manage``. Sicht eines
Projekts = Recht ∧ Kreis ∧ Stufe (``project_service.ProjectScope``); fremde, unbekannte und nicht sichtbare
IDs ergeben dieselbe 404, Rechte werden vorher geprüft (kein Orakel). Verknüpfen/Lösen verlangt die Sicht
auf das Projekt plus Schreib- und Leserecht am Objekt (``projects.manage`` nicht nötig: das Feld «Projekt»
gehört zum Objekt, P2). Verknüpfte Objekte zeigt die API nur nach deren eigener Leseregel (Entscheid 7).
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_feature, require_permission
from app.models import Circle
from app.models.project_entities import Project, ProjectType
from app.schemas import project as sch
from app.schemas.base import MAX_QUERY_OFFSET
from app.services import business_partner_service, project_akte_service as akte, project_service as projects

router = APIRouter()

_NOT_FOUND = "Project not found"
_TYPE_NOT_FOUND = "Project type not found"


def _read_access(user: CurrentUser) -> None:
    require_permission(user, P.PROJECTS_READ)
    require_feature(user, F.PROJECTS, write=False)


def _write_access(user: CurrentUser) -> None:
    require_permission(user, P.PROJECTS_MANAGE)
    require_feature(user, F.PROJECTS)


def _edit_access(user: CurrentUser) -> None:
    """Felder und Status: Projekt sehen (Lesen) und das Feature schreibend; ob die Person das Projekt
    bearbeiten darf (projects.manage oder Leitung/Stellvertretung, Entscheid 22.12.2026), prüft der
    Dienst am Projekt (``project_service.ensure_can_edit``)."""
    require_permission(user, P.PROJECTS_READ)
    require_feature(user, F.PROJECTS)


def _link_access(user: CurrentUser) -> None:
    """Verknüpfen ändert das Objekt: Projekt sehen (Lesen) und das Feature schreibend; die Rechte am Objekt
    prüft der Dienst je Art."""
    require_permission(user, P.PROJECTS_READ)
    require_feature(user, F.PROJECTS)


_FINANCE_FIELDS = frozenset({"budget_rappen", "billing_mode"})


def _check_finance_fields(user: CurrentUser, values: dict) -> None:
    """Kostenziel und Verrechnungsart ändert nur, wer sie sieht (Recht auf die Nachkalkulation)."""
    if _FINANCE_FIELDS & values.keys() and not akte.may_see_project_finances(user):
        raise HTTPException(status_code=403, detail={"code": "project_finances_forbidden", "message": "Keine Berechtigung"})


def _error(exc: projects.ProjectError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.detail())


def _project_or_404(db: Session, user: CurrentUser, project_id: uuid.UUID) -> Project:
    project = projects.get_visible(db, user, project_id)
    if project is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    return project


def _type_or_404(db: Session, user: CurrentUser, type_id: uuid.UUID) -> ProjectType:
    row = projects.get_type(db, user.current_tenant_id, type_id)
    if row is None:
        raise HTTPException(status_code=404, detail=_TYPE_NOT_FOUND)
    return row


def _commit(db: Session, message: str) -> None:
    try:
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "project_db_conflict", "message": message}) from exc


def _type_ref(row: ProjectType | None) -> sch.TypeRef | None:
    if row is None:
        return None
    return sch.TypeRef(id=row.public_id, system_key=row.system_key, name=row.name, term=row.term)


def _person(row) -> sch.PersonRef | None:
    return sch.PersonRef(id=row.public_id, display_name=row.display_name or "") if row is not None else None


def _partner_ref(db: Session, user: CurrentUser, partner, members: dict) -> sch.PartnerRef | None:
    if partner is None:
        return None
    member = members.get(partner.member_user_id) if partner.member_user_id is not None else None
    return sch.PartnerRef(id=partner.public_id, number=partner.number, display_name=business_partner_service.display_name(partner, member))


def _may_see_partners(user: CurrentUser) -> bool:
    return user.can(P.PARTNERS_READ) and user.has_feature(F.BUSINESS_PARTNERS, write=False)


def _detail(db: Session, user: CurrentUser, project: Project) -> sch.ProjectRead:
    tenant_id = user.current_tenant_id
    users = projects.users_by_id(db, tenant_id, {project.leader_user_id, project.deputy_user_id, project.closed_by})
    type_row = projects.types_by_id(db, tenant_id, {project.project_type_id}).get(project.project_type_id)
    partner_ref = None
    if project.partner_id is not None and _may_see_partners(user):
        partner = projects.partners_by_id(db, tenant_id, {project.partner_id}).get(project.partner_id)
        members = business_partner_service.member_names(db, tenant_id, {partner.member_user_id} if partner and partner.member_user_id else set())
        partner_ref = _partner_ref(db, user, partner, members)
    circle_public_id = None
    if project.circle_id is not None:
        circle = db.get(Circle, project.circle_id)
        circle_public_id = circle.public_id if circle is not None and circle.tenant_id == tenant_id else None
    finances = akte.may_see_project_finances(user)
    hours = akte.may_see_hours(db, user, project)
    return sch.ProjectRead(
        id=project.public_id, number=project.number, title=project.title, type=_type_ref(type_row), status=project.status,
        start_date=project.start_date, end_date=project.end_date, leader=_person(users.get(project.leader_user_id)),
        deputy=_person(users.get(project.deputy_user_id)), partner=partner_ref,
        partner_hidden=project.partner_id is not None and partner_ref is None, location=project.location,
        description=project.description, tags=list(project.tags or []), circle_id=circle_public_id,
        classification=project.classification, billing_mode=project.billing_mode if finances else None,
        budget_minutes=project.budget_minutes if hours else None, budget_rappen=project.budget_rappen if finances else None,
        finances_visible=finances, hours_visible=hours, closed_at=project.closed_at,
        closed_by=_person(users.get(project.closed_by)) if project.closed_at is not None else None, closed_reason=project.closed_reason,
        reopened_at=project.reopened_at, reopened_reason=project.reopened_reason, archived_at=project.archived_at,
        lock_version=project.lock_version, created_at=project.created_at, updated_at=project.updated_at,
        can_edit=projects.can_edit(user, project), can_manage=user.can(P.PROJECTS_MANAGE),
        type_locked=projects.type_locked(db, project),
    )


def _list_stats(row: akte.ListStats | None) -> sch.ProjectListStats | None:
    if row is None:
        return None
    reasons = sorted(row.light.reasons, key=lambda reason: reason.level != "danger")
    first = reasons[0] if reasons else None
    return sch.ProjectListStats(
        light=row.light.level,
        reason=sch.TrafficReasonRead(code=first.code, level=first.level, tab=first.tab, count=first.count,
                                     percent=first.percent, days=first.days) if first else None,
        todos_open=row.todos_open, minutes_recorded=row.minutes_recorded, budget_minutes=row.budget_minutes,
        next_event=sch.NextEventRef(id=row.next_event.id, title=row.next_event.title, date=row.next_event.date)
        if row.next_event is not None and row.next_event.date is not None else None,
    )


def _respond(db: Session, user: CurrentUser, project: Project) -> sch.ProjectRead:
    db.refresh(project)
    return _detail(db, user, project)


def _type_read(db: Session, row: ProjectType) -> sch.ProjectTypeRead:
    circle_public_id = None
    if row.default_circle_id is not None:
        circle = db.get(Circle, row.default_circle_id)
        circle_public_id = circle.public_id if circle is not None and circle.tenant_id == row.tenant_id else None
    return sch.ProjectTypeRead(
        id=row.public_id, system_key=row.system_key, name=row.name, term=row.term, tabs=list(row.tabs or []),
        time_enabled=row.time_enabled, approval_required=row.approval_required,
        project_required_for_time=row.project_required_for_time, default_circle_id=circle_public_id,
        sort_index=row.sort_index, archived_at=row.archived_at, lock_version=row.lock_version,
    )


def _optional_internal(db: Session, user: CurrentUser, model, public_id: uuid.UUID | None) -> int | None:
    """Filter-ID auflösen; eine fremde/unbekannte ID filtert auf nichts (-1) statt zu verraten, dass es sie gibt."""
    if public_id is None:
        return None
    from app.services import public_id_service

    row = public_id_service.get_by_public_id(db, model, public_id, tenant_id=user.current_tenant_id)
    return row.id if row is not None else -1


# ── Projektarten ─────────────────────────────────────────────────────────


@router.get("/project-types", response_model=list[sch.ProjectTypeRead])
def list_project_types(
    include_archived: bool = Query(default=False), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    _read_access(user)
    rows = projects.list_types(db, user.current_tenant_id, include_archived=include_archived)
    # Anzahl nur für «Projekte verwalten»: wer nicht alle Projekte sieht, bekäme sonst verborgene mitgezählt
    counts = projects.type_project_counts(db, user.current_tenant_id) if user.can(P.PROJECTS_MANAGE) else None
    return [
        _type_read(db, row).model_copy(update={"project_count": counts.get(row.id, 0) if counts is not None else None})
        for row in rows
    ]


@router.post("/project-types", response_model=sch.ProjectTypeRead, status_code=201)
def create_project_type(payload: sch.ProjectTypeCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write_access(user)
    try:
        row = projects.create_type(db, tenant_id=user.current_tenant_id, values=payload.changes(), actor=user)
    except projects.ProjectError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Project type could not be saved")
    db.refresh(row)
    return _type_read(db, row)


@router.put("/project-types/{type_id}", response_model=sch.ProjectTypeRead)
def update_project_type(
    type_id: uuid.UUID, payload: sch.ProjectTypeUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    _write_access(user)
    row = _type_or_404(db, user, type_id)
    try:
        projects.update_type(db, row, values=payload.changes(), lock_version=payload.lock_version, actor=user)
    except projects.ProjectError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Project type could not be saved")
    db.refresh(row)
    return _type_read(db, row)


@router.post("/project-types/{type_id}/archive", response_model=sch.ProjectTypeRead)
def archive_project_type(type_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write_access(user)
    row = _type_or_404(db, user, type_id)
    projects.set_type_archived(db, row, True, actor=user)
    _commit(db, "Project type could not be archived")
    db.refresh(row)
    return _type_read(db, row)


@router.post("/project-types/{type_id}/restore", response_model=sch.ProjectTypeRead)
def restore_project_type(type_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write_access(user)
    row = _type_or_404(db, user, type_id)
    projects.set_type_archived(db, row, False, actor=user)
    _commit(db, "Project type could not be restored")
    db.refresh(row)
    return _type_read(db, row)


@router.delete("/project-types/{type_id}", status_code=204)
def delete_project_type(type_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write_access(user)
    row = _type_or_404(db, user, type_id)
    try:
        projects.delete_type(db, row, actor=user)
    except projects.ProjectError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Project type could not be deleted")
    return Response(status_code=204)


# ── Projekte ─────────────────────────────────────────────────────────────


@router.get("/projects", response_model=sch.ProjectListResponse)
def list_projects(
    q: str | None = Query(default=None, max_length=100),
    status: str | None = Query(default=None, pattern="^(open|ended|planned|active|paused|closed|cancelled)$"),
    archived: str = Query(default="active", pattern="^(active|archived|all)$"),
    type_id: uuid.UUID | None = Query(default=None),
    leader_id: uuid.UUID | None = Query(default=None),
    partner_id: uuid.UUID | None = Query(default=None),
    stats: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=projects.LIST_LIMIT_MAX),
    offset: int = Query(default=0, ge=0, le=MAX_QUERY_OFFSET),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Sichtbare Projekte (Kreis + Stufe). Partner nur mit «Geschäftspartner ansehen» (auch als Filter)."""
    _read_access(user)
    from app.models import AppUser
    from app.models.partner_entities import BusinessPartner

    if partner_id is not None and not _may_see_partners(user):
        raise HTTPException(status_code=403, detail={"code": "project_partner_not_allowed", "message": "Ungültige Angabe"})
    try:
        page = projects.list_projects(
            db, user, query=q, status=status, archived=archived, limit=limit, offset=offset,
            type_id=_optional_internal(db, user, ProjectType, type_id),
            leader_id=_optional_internal(db, user, AppUser, leader_id),
            partner_id=_optional_internal(db, user, BusinessPartner, partner_id),
        )
    except projects.ProjectError as exc:
        raise _error(exc) from exc
    see_partners = _may_see_partners(user)
    members = business_partner_service.member_names(
        db, user.current_tenant_id, {p.member_user_id for p in page.partners.values() if p.member_user_id is not None},
    ) if see_partners else {}
    row_stats = akte.list_stats(db, user, page.items) if stats else {}
    return sch.ProjectListResponse(
        total=page.total,
        items=[
            sch.ProjectListItem(
                id=item.public_id, number=item.number, title=item.title, type=_type_ref(page.types.get(item.project_type_id)),
                status=item.status, start_date=item.start_date, end_date=item.end_date,
                leader=_person(page.users.get(item.leader_user_id)),
                partner=_partner_ref(db, user, page.partners.get(item.partner_id), members) if see_partners else None,
                archived=item.archived_at is not None, location=item.location,
                stats=_list_stats(row_stats.get(item.id)),
            )
            for item in page.items
        ],
    )


@router.post("/projects", response_model=sch.ProjectRead, status_code=201)
def create_project(payload: sch.ProjectCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write_access(user)
    values = payload.changes()
    _check_finance_fields(user, values)
    try:
        project = projects.create(db, user, values)
    except projects.ProjectError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Project could not be saved")
    return _respond(db, user, project)


@router.get("/projects/adoption-candidates", response_model=list[sch.AdoptionCandidateRead])
def project_adoption_candidates(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Übernahme «Anlässe aus bestehenden Lagerbudgets» (Brief 70): Termine mit Budget ohne Projekt. Budgets sind
    Finanzdaten (Leserecht Finanzen + Buchhaltung); anlegen und verknüpfen prüfen die bestehenden Routen."""
    _write_access(user)
    require_permission(user, P.FINANCES_READ)
    require_feature(user, F.ACCOUNTING, write=False)
    return [
        sch.AdoptionCandidateRead(
            event_id=row.event_id, title=row.title, event_date=row.event_date, event_end_date=row.event_end_date,
            budgets=[sch.AdoptionBudgetRead(book=book, fiscal_year=year, year_closed=closed) for book, year, closed in row.budgets],
            booking_count=row.booking_count,
        )
        for row in akte.adoption_candidates(db, user)
    ]


@router.get("/projects/item-project", response_model=sch.ItemProjectRead)
def project_of_item(
    kind: sch.LinkKindName = Query(...),
    item_id: uuid.UUID = Query(...),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Feld «Projekt» in Termin/Pendenz (Brief 67): Projekt des Objekts, sofern die Person es sieht. Ändern läuft über
    die Verknüpfungs-Routen (Schreibrecht am Objekt)."""
    _read_access(user)
    try:
        result = akte.item_project(db, user, kind, item_id)
    except projects.ProjectError as exc:
        raise _error(exc) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Item not found")
    project = result.project
    return sch.ItemProjectRead(
        project=sch.ItemProjectRef(id=project.public_id, number=project.number, title=project.title, status=project.status) if project else None,
        hidden=result.hidden, can_change=result.can_change,
    )


@router.get("/projects/{project_id}", response_model=sch.ProjectRead)
def get_project(project_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _read_access(user)
    return _detail(db, user, _project_or_404(db, user, project_id))


@router.put("/projects/{project_id}", response_model=sch.ProjectRead)
def update_project(
    project_id: uuid.UUID, payload: sch.ProjectUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    _edit_access(user)
    project = _project_or_404(db, user, project_id)
    values = payload.changes()
    _check_finance_fields(user, values)
    try:
        projects.update(db, user, project, values=values, lock_version=payload.lock_version)
    except projects.ProjectError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Project could not be saved")
    return _respond(db, user, project)


@router.put("/projects/{project_id}/status", response_model=sch.ProjectRead)
def set_project_status(
    project_id: uuid.UUID, payload: sch.ProjectStatusUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    _edit_access(user)
    project = _project_or_404(db, user, project_id)
    try:
        projects.set_status(db, user, project, payload.status, lock_version=payload.lock_version)
    except projects.ProjectError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Project could not be saved")
    return _respond(db, user, project)


def _close(db: Session, user: CurrentUser, project_id: uuid.UUID, payload: sch.ProjectClose, *, cancel: bool) -> sch.ProjectRead:
    _edit_access(user)
    project = _project_or_404(db, user, project_id)
    savepoint = db.begin_nested()
    try:
        projects.close(db, user, project, cancel=cancel, reason=payload.reason, lock_version=payload.lock_version)
    except projects.ProjectError as exc:
        savepoint.rollback()
        raise _error(exc) from exc
    except DBAPIError as exc:
        # Trigger hocx_project_close_time_check (HX006, Migration 2450): offene Zeit kam nach der Prüfung dazu (Weg
        # ohne Sperre) - dieselbe 409 wie die Prüfung im Dienst statt 500 (Review N1); andere Fehler bleiben 500
        savepoint.rollback()
        if "project_time_open" in str(getattr(exc, "orig", exc)):
            raise _error(projects.ProjectError("time_open", status=409)) from exc
        raise
    savepoint.commit()
    _commit(db, "Project could not be closed")
    return _respond(db, user, project)


@router.post("/projects/{project_id}/close", response_model=sch.ProjectRead)
def close_project(
    project_id: uuid.UUID, payload: sch.ProjectClose, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Abschliessen (Begründung freiwillig). Danach eingefroren bis zum Wiederöffnen."""
    return _close(db, user, project_id, payload, cancel=False)


@router.post("/projects/{project_id}/cancel", response_model=sch.ProjectRead)
def cancel_project(
    project_id: uuid.UUID, payload: sch.ProjectClose, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Abbrechen (Begründung Pflicht)."""
    return _close(db, user, project_id, payload, cancel=True)


@router.post("/projects/{project_id}/reopen", response_model=sch.ProjectRead)
def reopen_project(
    project_id: uuid.UUID, payload: sch.ProjectReopen, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Wiederöffnen mit Begründung (Pflicht)."""
    _edit_access(user)
    project = _project_or_404(db, user, project_id)
    try:
        projects.reopen(db, user, project, reason=payload.reason, lock_version=payload.lock_version)
    except projects.ProjectError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Project could not be reopened")
    return _respond(db, user, project)


@router.post("/projects/{project_id}/archive", response_model=sch.ProjectRead)
def archive_project(project_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write_access(user)
    project = _project_or_404(db, user, project_id)
    try:
        projects.set_archived(db, user, project, True)
    except projects.ProjectError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Project could not be archived")
    return _respond(db, user, project)


@router.post("/projects/{project_id}/restore", response_model=sch.ProjectRead)
def restore_project(project_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _write_access(user)
    project = _project_or_404(db, user, project_id)
    projects.set_archived(db, user, project, False)
    _commit(db, "Project could not be restored")
    return _respond(db, user, project)


@router.delete("/projects/{project_id}", status_code=204)
def delete_project(project_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Nur ohne Verknüpfungen (sonst 409; abschliessen/abbrechen und archivieren)."""
    _write_access(user)
    project = _project_or_404(db, user, project_id)
    try:
        projects.delete_project(db, user, project)
    except projects.ProjectError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Project could not be deleted")
    return Response(status_code=204)


# ── Verknüpfungen ────────────────────────────────────────────────────────


@router.get("/projects/{project_id}/links", response_model=sch.LinkedItemsResponse)
def list_project_links(
    project_id: uuid.UUID,
    kind: sch.LinkKindName = Query(...),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Verknüpfte Objekte einer Art - nur, was die Person ohnehin sehen darf (Entscheid 7)."""
    _read_access(user)
    project = _project_or_404(db, user, project_id)
    try:
        items, truncated = projects.list_links(db, user, project, kind)
    except projects.ProjectError as exc:
        raise _error(exc) from exc
    return sch.LinkedItemsResponse(
        items=[_linked(item) for item in items],
        truncated=truncated,
    )


def _linked(item: projects.LinkedItem) -> sch.LinkedItemRead:
    return sch.LinkedItemRead(kind=item.kind, id=item.id, title=item.title, date=item.date, status=item.status,
                              classification=item.classification, writable=item.writable, milestone=item.milestone)


# ── Projektakte (P2/P4) ──────────────────────────────────────────────────


@router.get("/projects/{project_id}/overview", response_model=sch.ProjectOverviewRead)
def project_overview(project_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Übersicht mit Ampel: zählt nur, was die Person sieht (Entscheid 7); Stunden nur mit Zeit-Sicht."""
    _read_access(user)
    project = _project_or_404(db, user, project_id)
    result = akte.overview(db, user, project)
    return sch.ProjectOverviewRead(
        counts=result.counts, truncated=result.truncated, todos_open=result.todos_open, todos_overdue=result.todos_overdue,
        next_todos=[_linked(item) for item in result.next_todos], next_events=[_linked(item) for item in result.next_events],
        minutes_recorded=result.minutes_recorded, budget_minutes=result.budget_minutes,
        traffic_light=sch.TrafficLightRead(level=result.light.level, reasons=[
            sch.TrafficReasonRead(code=r.code, level=r.level, tab=r.tab, count=r.count, percent=r.percent, days=r.days)
            for r in result.light.reasons
        ]),
        milestones=[_linked(item) for item in result.milestones],
        billed_rappen=result.billed_rappen, unbilled_rappen=result.unbilled_rappen,
    )


@router.get("/projects/{project_id}/close-check", response_model=sch.ProjectCloseCheckRead)
def project_close_check(project_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Prüfliste «Abschliessen» - wer das Projekt bearbeiten darf (projects.manage oder Leitung/Stellvertretung)."""
    _edit_access(user)
    project = _project_or_404(db, user, project_id)
    if not projects.can_edit(user, project):
        raise HTTPException(status_code=403, detail={"code": "project_forbidden", "message": "Keine Berechtigung"})
    result = akte.close_check(db, user, project)
    return sch.ProjectCloseCheckRead(
        todos_open=result.todos_open, time_draft=result.time_draft, time_submitted=result.time_submitted,
        unbilled_minutes=result.unbilled_minutes, unbilled_rappen=result.unbilled_rappen, invoices_open=result.invoices_open,
        supplier_invoices_open=result.supplier_invoices_open, blocked=result.blocked,
    )


@router.get("/projects/{project_id}/link-candidates", response_model=list[sch.LinkCandidateRead])
def project_link_candidates(
    project_id: uuid.UUID,
    kind: sch.LinkKindName = Query(...),
    q: str | None = Query(default=None, max_length=100),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Auswahl «Bestehende zuordnen»: nur Objekte, die die Person verknüpfen dürfte (Schreib- und Leserecht)."""
    _link_access(user)
    project = _project_or_404(db, user, project_id)
    try:
        rows = akte.link_candidates(db, user, project, kind, q)
    except projects.ProjectError as exc:
        raise _error(exc) from exc
    return [sch.LinkCandidateRead(id=row.id, title=row.title, date=row.date, linked_elsewhere=row.linked_elsewhere) for row in rows]


@router.get("/projects/{project_id}/history", response_model=list[sch.ProjectHistoryEntryRead])
def project_history(project_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Verlauf (wer, was, wann) aus dem Audit; Verknüpfungen nur mit sichtbaren Objekten."""
    _read_access(user)
    project = _project_or_404(db, user, project_id)
    return [
        sch.ProjectHistoryEntryRead(at=e.at, action=e.action, actor_name=e.actor_name, fields=e.fields, kind=e.kind,
                                    item_id=e.item_id, item_title=e.item_title, status_from=e.status_from, status_to=e.status_to)
        for e in akte.history(db, user, project)
    ]


def _set_link(db: Session, user: CurrentUser, project_id: uuid.UUID, kind: str, item_id: uuid.UUID, *, linked: bool) -> None:
    _link_access(user)
    scope = projects.scope_for(db, user)
    project = projects.get_visible(db, user, project_id, scope)
    if project is None:
        raise HTTPException(status_code=404, detail=_NOT_FOUND)
    try:
        projects.set_link(db, user, project, kind, item_id, linked=linked, scope=scope)
    except projects.ProjectError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Link could not be saved")


@router.post("/projects/{project_id}/links", status_code=204)
def link_project_item(
    project_id: uuid.UUID, payload: sch.ProjectLinkRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Objekt verknüpfen (Schreibrecht am Objekt nötig; hängt es an einem anderen Projekt, wird es umgehängt,
    sofern die Person auch jenes sieht)."""
    _set_link(db, user, project_id, payload.kind, payload.item_id, linked=True)
    return Response(status_code=204)


@router.delete("/projects/{project_id}/links/{kind}/{item_id}", status_code=204)
def unlink_project_item(
    project_id: uuid.UUID, kind: sch.LinkKindName, item_id: uuid.UUID, db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    _set_link(db, user, project_id, kind, item_id, linked=False)
    return Response(status_code=204)


# ── Meilensteine und Notizen (Briefs 65/66, Migration 2470) ────────────


@router.put("/projects/{project_id}/milestones/{todo_id}", status_code=204)
def set_project_milestone(
    project_id: uuid.UUID, todo_id: uuid.UUID, payload: sch.ProjectMilestoneUpdate, db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Pendenz des Projekts als Meilenstein markieren/entfernen: Schreibrecht an der Pendenz, Projekt offen (wie
    Verknüpfen; projects.manage nicht nötig)."""
    _link_access(user)
    project = _project_or_404(db, user, project_id)
    try:
        projects.set_milestone(db, user, project, todo_id, payload.is_milestone)
    except projects.ProjectError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Milestone could not be saved")
    return Response(status_code=204)


def _note(entry: akte.NoteEntry) -> sch.ProjectNoteRead:
    return sch.ProjectNoteRead(id=entry.id, body=entry.body, author_name=entry.author_name, created_at=entry.created_at,
                               can_delete=entry.can_delete)


@router.get("/projects/{project_id}/notes", response_model=sch.ProjectNotesRead)
def list_project_notes(project_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Notizen der Akte (Reiter «Verlauf»): sieht, wer das Projekt sieht."""
    _read_access(user)
    project = _project_or_404(db, user, project_id)
    return sch.ProjectNotesRead(items=[_note(entry) for entry in akte.notes(db, user, project)],
                                can_add=user.has_feature(F.PROJECTS, write=True) and akte.may_add_note(user, project))


@router.post("/projects/{project_id}/notes", response_model=sch.ProjectNoteRead, status_code=201)
def add_project_note(
    project_id: uuid.UUID, payload: sch.ProjectNoteCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Notiz hinzufügen: wer das Projekt bearbeiten darf (projects.manage oder Leitung/Stellvertretung), Projekt offen."""
    _edit_access(user)
    project = _project_or_404(db, user, project_id)
    try:
        note = akte.add_note(db, user, project, payload.body)
    except projects.ProjectError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Note could not be saved")
    entry = next(item for item in akte.notes(db, user, project) if item.id == note.public_id)
    return _note(entry)


@router.delete("/projects/{project_id}/notes/{note_id}", status_code=204)
def delete_project_note(
    project_id: uuid.UUID, note_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Eigene Notiz löschen (oder jede mit projects.manage), Projekt offen."""
    _edit_access(user)
    project = _project_or_404(db, user, project_id)
    try:
        akte.delete_note(db, user, project, note_id)
    except projects.ProjectError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise _error(exc) from exc
    _commit(db, "Note could not be deleted")
    return Response(status_code=204)
