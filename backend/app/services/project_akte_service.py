"""Projektakte (1.19 P2/P4): Übersicht mit Ampel, Prüfliste «Abschliessen», Verlauf und Auswahl «Bestehende
zuordnen» - nur lesend, auf den Bausteinen des Projekt-Kerns (``project_service``).

**Entscheid 7:** Alles hier zählt und zeigt nur, was die Person ohnehin sehen darf (``list_links`` mit der
Leseregel jeder Art). Verborgene Inhalte zählen nicht mit und werden nicht angedeutet. Zahlen rechnet hocX:
die Ampel, Stundenstände und Prüfliste entstehen hier, die Oberfläche zeigt sie nur an.

Stunden nur, wer die Zeit des Projekts sehen darf (Leitung/Freigebende, «Alle Zeiten ansehen») oder die
Nachkalkulation liest (``billing.manage``/``finances.read`` mit Feature ``project_billing``). Beträge in der
Prüfliste nur mit diesem Leserecht der Nachkalkulation; Rechnungen nur mit ``finances.read``.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app.core.features_generated import F
from app.core.permissions import P
from app.core.security import CurrentUser
from app.core.sql_like import LIKE_ESCAPE, contains_pattern
from app.models import AppUser, ProtocolTodo, Template
from app.models.project_entities import ENDED_STATUSES, Project, ProjectNote
from app.services import project_service as projects
from app.services.event_service import swiss_today

OPEN_TODO_STATUSES = frozenset({"open", "in_progress"})
CLOSED_TODO_STATUSES = frozenset({"done", "cancelled"})
# Ampel: Stundenbudget ab 85 % «Achtung», über 100 % «Kritisch»; Ende in höchstens 7 Tagen mit offenen Pendenzen
HOURS_WARN_PERCENT = 85
END_SOON_DAYS = 7
NEXT_TODOS = 5
NEXT_EVENTS = 3
MILESTONES = 20
NOTE_LIMIT = 200
CANDIDATE_LIMIT = 30
HISTORY_LIMIT = 200


def _is_open_todo(status: str | None) -> bool:
    return status not in CLOSED_TODO_STATUSES


def may_see_hours(db: Session, user: CurrentUser, project: Project) -> bool:
    """Stunden des Projekts: Zeiterfassung gebucht und Zeit-Sicht oder Leserecht der Nachkalkulation."""
    from app.services import time_service

    if not user.has_feature(F.TIME_TRACKING, write=False):
        return False
    if user.has_feature(F.PROJECT_BILLING, write=False) and (user.can(P.BILLING_MANAGE) or user.can(P.FINANCES_READ)):
        return True
    return time_service.access_for(db, user).sees_amounts(project)


def may_see_billing(user: CurrentUser) -> bool:
    return user.has_feature(F.PROJECT_BILLING, write=False) and (user.can(P.BILLING_MANAGE) or user.can(P.FINANCES_READ))


def may_see_project_finances(user: CurrentUser) -> bool:
    """Recht auf die Nachkalkulation des Projekts = Reiter «Finanzen» (Kostenstelle mit Leserecht Finanzen und
    Buchhaltung) oder Verrechnung lesen. Kostenziel (``budget_rappen``) und Verrechnungsart (``billing_mode``) zeigen
    Projekt-Detail und Verlauf nur damit; ohne bleiben sie leer bzw. ungenannt (einheitlich, Fund BB 1.19)."""
    if may_see_billing(user):
        return True
    return user.can(P.FINANCES_READ) and user.has_feature(F.ACCOUNTING, write=False)


@dataclass
class Reason:
    code: str
    level: str  # "warning" | "danger"
    tab: str
    count: int | None = None
    percent: int | None = None
    days: int | None = None


@dataclass
class TrafficLight:
    level: str  # "green" | "yellow" | "red" | "grey"
    reasons: list[Reason] = field(default_factory=list)


def traffic_light(*, status: str, today: date, end_date: date | None, todos_open: int, todos_overdue: int,
                  minutes_recorded: int | None, budget_minutes: int | None, has_data: bool) -> TrafficLight:
    """Ampel aus sichtbaren Zahlen (reine Funktion, getestet). Beendete Projekte und Projekte ohne Angaben: grau."""
    if status in ENDED_STATUSES or not has_data:
        return TrafficLight(level="grey")
    reasons: list[Reason] = []
    if todos_overdue > 0:
        reasons.append(Reason(code="todos_overdue", level="warning", tab="todos", count=todos_overdue))
    if minutes_recorded is not None and budget_minutes:
        percent = (minutes_recorded * 100) // budget_minutes
        if minutes_recorded > budget_minutes:
            reasons.append(Reason(code="hours_over", level="danger", tab="time", percent=percent))
        elif percent >= HOURS_WARN_PERCENT:
            reasons.append(Reason(code="hours_high", level="warning", tab="time", percent=percent))
    if end_date is not None:
        days = (end_date - today).days
        if days < 0:
            reasons.append(Reason(code="end_passed", level="danger", tab="overview", days=-days))
        elif days <= END_SOON_DAYS and todos_open > 0:
            reasons.append(Reason(code="end_soon", level="warning", tab="todos", days=days))
    if any(reason.level == "danger" for reason in reasons):
        level = "red"
    elif reasons:
        level = "yellow"
    else:
        level = "green"
    return TrafficLight(level=level, reasons=reasons)


@dataclass
class Overview:
    counts: dict[str, int | None]
    truncated: bool
    todos_open: int
    todos_overdue: int
    next_todos: list[projects.LinkedItem]
    next_events: list[projects.LinkedItem]
    minutes_recorded: int | None
    budget_minutes: int | None
    light: TrafficLight
    # Meilensteine (Pendenzen mit Markierung, 1.19 Migration 2470): nur sichtbare, nach Fälligkeit
    milestones: list[projects.LinkedItem] = field(default_factory=list)
    # Verrechnet / noch offen (Rappen) nur mit Leserecht der Verrechnung (may_see_billing), sonst None
    billed_rappen: int | None = None
    unbilled_rappen: int | None = None


def overview(db: Session, user: CurrentUser, project: Project) -> Overview:
    today = swiss_today()
    counts: dict[str, int | None] = {}
    lists: dict[str, list[projects.LinkedItem]] = {}
    truncated = False
    for kind, spec in projects.LINK_KINDS.items():
        if not user.can(spec.read_permission) or (spec.feature and not user.has_feature(spec.feature, write=False)):
            # Ohne Leserecht der Art: kein Reiter, keine Zahl (nicht 0 - das deutete an, es gäbe nichts)
            counts[kind] = None
            continue
        items, cut = projects.list_links(db, user, project, kind)
        truncated = truncated or cut
        counts[kind] = len(items)
        lists[kind] = items
    todos = lists.get("todo", [])
    open_todos = [item for item in todos if _is_open_todo(item.status)]
    overdue = [item for item in open_todos if item.date is not None and item.date < today]
    next_todos = sorted(open_todos, key=lambda item: (item.date is None, item.date or today, item.title.lower()))[:NEXT_TODOS]
    next_events = [item for item in lists.get("event", []) if item.date is not None and item.date >= today][:NEXT_EVENTS]
    minutes = None
    billed = unbilled = None
    billing = None
    if may_see_hours(db, user, project) or may_see_billing(user):
        from app.services import project_billing_service

        billing = project_billing_service.summary(db, project)
    if billing is not None and may_see_hours(db, user, project):
        minutes = billing.minutes_recorded
    if billing is not None and may_see_billing(user):
        # Gleiche Zahlen wie Prüfliste «Abschliessen» und Nachkalkulation (eine Quelle: summary)
        billed = billing.billed_rappen
        unbilled = billing.open_time_rappen + billing.charges_open_rappen
    has_data = bool(todos or lists.get("event") or project.end_date or (minutes and project.budget_minutes))
    light = traffic_light(status=project.status, today=today, end_date=project.end_date, todos_open=len(open_todos),
                          todos_overdue=len(overdue), minutes_recorded=minutes,
                          budget_minutes=project.budget_minutes if minutes is not None else None, has_data=has_data)
    return Overview(counts=counts, truncated=truncated, todos_open=len(open_todos), todos_overdue=len(overdue),
                    next_todos=next_todos, next_events=next_events, minutes_recorded=minutes,
                    budget_minutes=project.budget_minutes if minutes is not None else None, light=light,
                    milestones=sorted((item for item in todos if item.milestone),
                                      key=lambda item: (item.date is None, item.date or today, item.title.lower()))[:MILESTONES],
                    billed_rappen=billed, unbilled_rappen=unbilled)


@dataclass
class ListStats:
    """Stand je Zeile der Projektliste (Mockup 1.19 «Projektliste und Anlässe»): Ampel, offene Pendenzen, Stunden und
    nächster Termin - dieselben Regeln wie die Übersicht (nur Sichtbares; ohne Leserecht der Art ``None``)."""

    light: TrafficLight
    todos_open: int | None
    minutes_recorded: int | None
    budget_minutes: int | None
    next_event: projects.LinkedItem | None


LIST_STATS_MAX = 100


def list_stats(db: Session, user: CurrentUser, rows: list[Project]) -> dict[int, ListStats]:
    """Kennzahlen für die Zeilen einer Listen-Seite (höchstens ``LIST_STATS_MAX``). Gleiche Leseregeln wie ``overview``."""
    today = swiss_today()
    todo_spec = projects.LINK_KINDS["todo"]
    event_spec = projects.LINK_KINDS["event"]

    def readable(spec: Any) -> bool:
        return user.can(spec.read_permission) and not (spec.feature and not user.has_feature(spec.feature, write=False))

    see_todos, see_events = readable(todo_spec), readable(event_spec)
    result: dict[int, ListStats] = {}
    for project in rows[:LIST_STATS_MAX]:
        todos = projects.list_links(db, user, project, "todo")[0] if see_todos else []
        events = projects.list_links(db, user, project, "event")[0] if see_events else []
        open_todos = [item for item in todos if _is_open_todo(item.status)]
        overdue = [item for item in open_todos if item.date is not None and item.date < today]
        upcoming = [item for item in events if item.date is not None and item.date >= today and item.status != "cancelled"]
        minutes = None
        if may_see_hours(db, user, project):
            from app.services import project_billing_service

            minutes = project_billing_service.summary(db, project).minutes_recorded
        budget = project.budget_minutes if minutes is not None else None
        has_data = bool(todos or events or project.end_date or (minutes and project.budget_minutes))
        light = traffic_light(status=project.status, today=today, end_date=project.end_date, todos_open=len(open_todos),
                              todos_overdue=len(overdue), minutes_recorded=minutes, budget_minutes=budget, has_data=has_data)
        result[project.id] = ListStats(light=light, todos_open=len(open_todos) if see_todos else None,
                                       minutes_recorded=minutes, budget_minutes=budget,
                                       next_event=min(upcoming, key=lambda item: item.date) if upcoming else None)
    return result


# ── Prüfliste «Abschliessen» ─────────────────────────────────────────────


@dataclass
class CloseCheck:
    todos_open: int
    time_draft: int | None
    time_submitted: int | None
    unbilled_minutes: int | None
    unbilled_rappen: int | None
    invoices_open: int | None
    supplier_invoices_open: int | None
    # Zeit im Entwurf oder eingereicht (auch ohne Sicht auf die Anzahlen)
    time_open: bool = False

    @property
    def blocked(self) -> bool:
        """Zeit im Entwurf, eingereicht oder zurückgewiesen (nicht freigegeben) sperrt den Abschluss (``project_service.close`` prüft
        dasselbe): danach ist die Zeit eingefroren."""
        return self.time_open or bool(self.time_draft) or bool(self.time_submitted)


def close_check(db: Session, user: CurrentUser, project: Project) -> CloseCheck:
    from app.models.entities import Invoice
    from app.models.supplier_invoice_entities import OPEN_STATUSES as SUPPLIER_OPEN, SupplierInvoice, SupplierInvoiceLine
    from app.models.time_entities import TimeEntry

    todos, _ = projects.list_links(db, user, project, "todo")
    todos_open = sum(1 for item in todos if _is_open_todo(item.status))
    time_draft = time_submitted = None
    time_open = False
    if user.has_feature(F.TIME_TRACKING, write=False):
        rows = dict(db.execute(
            select(TimeEntry.status, func.count()).where(
                TimeEntry.tenant_id == project.tenant_id, TimeEntry.project_id == project.id,
                TimeEntry.status.in_(projects.OPEN_TIME_STATUSES),
            ).group_by(TimeEntry.status)
        ).all())
        time_open = any(rows.get(status) for status in projects.OPEN_TIME_STATUSES)
        # Anzahlen nur mit Sicht auf die Zeit des Projekts (Entwürfe anderer sieht sonst nur die Person selbst).
        # Zurückgewiesenes zählt bei den Entwürfen: es geht an die Person zurück und wird dort geändert.
        if may_see_hours(db, user, project):
            time_draft = int(rows.get("draft", 0)) + int(rows.get("rejected", 0))
            time_submitted = int(rows.get("submitted", 0))
    unbilled_minutes = unbilled_rappen = None
    if may_see_billing(user):
        from app.services import project_billing_service

        result = project_billing_service.summary(db, project)
        unbilled_minutes = result.minutes_open if user.has_feature(F.TIME_TRACKING, write=False) else None
        unbilled_rappen = result.open_time_rappen + result.charges_open_rappen
    invoices_open = supplier_open = None
    if user.can(P.FINANCES_READ):
        if user.has_feature(F.INVOICING, write=False):
            invoices_open = int(db.scalar(select(func.count()).select_from(Invoice).where(
                Invoice.tenant_id == project.tenant_id, Invoice.project_id == project.id,
                Invoice.status.in_(("issued", "partially_paid")))) or 0)
        if user.has_feature(F.FINANCE, write=False) and user.has_feature(F.BUSINESS_PARTNERS, write=False):
            # Das Projekt steht an den Zeilen der Lieferantenrechnung
            supplier_open = int(db.scalar(select(func.count(func.distinct(SupplierInvoice.id))).select_from(SupplierInvoice).join(
                SupplierInvoiceLine, SupplierInvoiceLine.invoice_id == SupplierInvoice.id).where(
                SupplierInvoice.tenant_id == project.tenant_id, SupplierInvoiceLine.project_id == project.id,
                SupplierInvoice.status.in_(SUPPLIER_OPEN))) or 0)
    return CloseCheck(todos_open=todos_open, time_draft=time_draft, time_submitted=time_submitted, time_open=time_open,
                      unbilled_minutes=unbilled_minutes, unbilled_rappen=unbilled_rappen,
                      invoices_open=invoices_open, supplier_invoices_open=supplier_open)


# ── Bestehende zuordnen ──────────────────────────────────────────────────


@dataclass
class Candidate:
    id: uuid.UUID
    title: str
    date: date | None
    linked_elsewhere: bool


def link_candidates(db: Session, user: CurrentUser, project: Project, kind: str, query: str | None) -> list[Candidate]:
    """Objekte einer Art, die die Person mit diesem Projekt verknüpfen dürfte (Schreib- und Leserecht am Objekt),
    noch nicht an diesem Projekt; neueste zuerst. Ob ein Objekt an einem anderen Projekt hängt, sieht nur, wer es
    schreiben darf (wie die 409 beim Verknüpfen)."""
    spec = projects.LINK_KINDS.get(kind)
    if spec is None:
        raise projects.ProjectError("link_kind_invalid", field="kind")
    if not user.can(spec.write_permission) or (spec.feature and not user.has_feature(spec.feature, write=True)):
        return []
    model = spec.model
    title_column = getattr(model, spec.title_attr)
    statement = select(model).where(model.tenant_id == project.tenant_id,
                                    or_(model.project_id.is_(None), model.project_id != project.id))
    if spec.extra is not None:
        statement = statement.where(spec.extra())
    if model is ProtocolTodo:
        # Kinder einer Sammelpendenz folgen der Eltern-Pendenz
        statement = statement.where(ProtocolTodo.parent_id.is_(None))
    if model is Template:
        statement = statement.where(Template.status == "active")
    cleaned = (query or "").strip()
    if cleaned:
        statement = statement.where(title_column.ilike(contains_pattern(cleaned[:100]), escape=LIKE_ESCAPE))
    order = getattr(model, spec.date_attr).desc().nulls_last() if spec.date_attr else title_column
    statement = statement.order_by(order, model.id.desc() if spec.date_attr else model.id)
    readers = projects._Readers(db, user)
    found: list[Candidate] = []
    offset, page = 0, 100
    # Höchstens 10 Seiten prüfen: eine Suche soll schnell antworten, nicht den ganzen Bestand durchgehen
    for _ in range(10):
        rows = list(db.scalars(statement.limit(page).offset(offset)))
        for row in rows:
            if not readers.can_write(kind, row):
                continue
            found.append(Candidate(id=projects.item_public_id(kind, row), title=str(getattr(row, spec.title_attr) or ""),
                                   date=getattr(row, spec.date_attr) if spec.date_attr else None,
                                   linked_elsewhere=row.project_id is not None))
            if len(found) == CANDIDATE_LIMIT:
                return found
        if len(rows) < page:
            break
        offset += page
    return found


# ── Verlauf ──────────────────────────────────────────────────────────────


@dataclass
class HistoryEntry:
    at: datetime
    action: str
    actor_name: str | None
    fields: list[str] = field(default_factory=list)
    kind: str | None = None
    item_id: uuid.UUID | None = None
    item_title: str | None = None
    status_from: str | None = None
    status_to: str | None = None


_HISTORY_ACTIONS = ("created", "updated", "status_changed", "closed", "cancelled", "reopened", "archived", "restored",
                    "linked", "unlinked", "milestone_set", "milestone_cleared")
# Projektfelder, deren Namen der Verlauf nennt (Werte nie: Audit hält nur Feldnamen)
_FIELD_NAMES = frozenset({"title", "project_type_id", "start_date", "end_date", "leader_user_id", "deputy_user_id",
                          "partner_id", "location", "description", "tags", "circle_id", "classification", "billing_mode",
                          "budget_minutes", "budget_rappen"})


def history(db: Session, user: CurrentUser, project: Project) -> list[HistoryEntry]:
    """Änderungen am Projekt aus dem Audit (wer, was, wann), neueste zuerst. Verknüpfungen nur mit Objekten, die die
    Person sieht - sonst fällt die Zeile weg (nicht angedeutet, Entscheid 7)."""
    rows = db.execute(
        text("""
            SELECT created_at, action, actor_user_id, details_json FROM audit_log
            WHERE tenant_id = :tenant AND entity_type = :entity AND entity_id = :id AND action = ANY(:actions)
            ORDER BY created_at DESC, id DESC LIMIT :limit
        """),
        {"tenant": project.tenant_id, "entity": projects.ENTITY, "id": project.id,
         "actions": [f"project.{name}" for name in _HISTORY_ACTIONS], "limit": HISTORY_LIMIT},
    ).all()
    actor_ids = {row.actor_user_id for row in rows if row.actor_user_id is not None}
    names = {user_row.id: user_row.display_name for user_row in db.scalars(
        select(AppUser).where(AppUser.tenant_id == project.tenant_id, AppUser.id.in_(actor_ids or {0})))}
    readers = projects._Readers(db, user)
    visible_fields = set(_FIELD_NAMES)
    # Wie das Projekt-Detail: Kostenziel/Verrechnungsart nur mit Nachkalkulation, Stundenbudget nur mit Stunden-Sicht
    if not may_see_project_finances(user):
        visible_fields -= {"budget_rappen", "billing_mode"}
    if not may_see_hours(db, user, project):
        visible_fields.discard("budget_minutes")
    if not (user.can(P.PARTNERS_READ) and user.has_feature(F.BUSINESS_PARTNERS, write=False)):
        visible_fields.discard("partner_id")
    entries: list[HistoryEntry] = []
    for row in rows:
        action = row.action.removeprefix("project.")
        details: dict[str, Any] = row.details_json or {}
        entry = HistoryEntry(at=row.created_at, action=action, actor_name=names.get(row.actor_user_id))
        if action == "updated":
            entry.fields = sorted(name for name in details.get("fields", []) if name in visible_fields)
        elif action == "status_changed":
            entry.status_from, entry.status_to = details.get("from"), details.get("to")
        elif action in ("linked", "unlinked", "milestone_set", "milestone_cleared"):
            kind = details.get("kind")
            try:
                item_id = uuid.UUID(str(details.get("item_id")))
            except ValueError:
                continue
            if kind not in projects.LINK_KINDS:
                continue
            item = projects._load_item(db, project.tenant_id, kind, item_id)
            if item is None or not readers.can_read(kind, item):
                continue
            entry.kind, entry.item_id = kind, item_id
            entry.item_title = str(getattr(item, projects.LINK_KINDS[kind].title_attr) or "")
        entries.append(entry)
    return entries


# ── Notizen (Reiter «Verlauf», Brief 66, Migration 2470) ─────────────────


@dataclass
class NoteEntry:
    id: uuid.UUID
    body: str
    author_name: str | None
    created_at: datetime
    can_delete: bool


def may_add_note(user: CurrentUser, project: Project) -> bool:
    """Notiz hinzufügen: wer das Projekt bearbeiten darf (projects.manage oder Leitung/Stellvertretung), nur offen."""
    return projects.can_edit(user, project) and project.archived_at is None and project.status not in ENDED_STATUSES


def _may_delete_note(user: CurrentUser, project: Project, note: ProjectNote) -> bool:
    """Löschen: eigene Notiz (mit Bearbeitungsrecht) oder «Projekte verwalten»; nur im offenen Projekt."""
    if not may_add_note(user, project):
        return False
    return user.can(P.PROJECTS_MANAGE) or (note.author_user_id is not None and note.author_user_id == user.user_id)


def notes(db: Session, user: CurrentUser, project: Project) -> list[NoteEntry]:
    """Notizen der Akte, neueste zuerst. Sicht wie das Projekt (die Route hat sie schon geprüft)."""
    rows = list(db.scalars(
        select(ProjectNote).where(ProjectNote.tenant_id == project.tenant_id, ProjectNote.project_id == project.id)
        .order_by(ProjectNote.created_at.desc(), ProjectNote.id.desc()).limit(NOTE_LIMIT)))
    author_ids = {row.author_user_id for row in rows if row.author_user_id is not None}
    names = {row.id: row.display_name for row in db.scalars(
        select(AppUser).where(AppUser.tenant_id == project.tenant_id, AppUser.id.in_(author_ids or {0})))}
    return [NoteEntry(id=row.public_id, body=row.body, author_name=names.get(row.author_user_id), created_at=row.created_at,
                      can_delete=_may_delete_note(user, project, row)) for row in rows]


def add_note(db: Session, user: CurrentUser, project: Project, body: str | None) -> ProjectNote:
    projects.ensure_can_edit(user, project)
    projects._require_editable(project)
    text_body = projects.clean_text("body", body, limit_key="note", required=True, multiline=True)
    note = ProjectNote(tenant_id=project.tenant_id, project_id=project.id, body=text_body, author_user_id=user.user_id)
    db.add(note)
    db.flush()
    # Audit nur mit IDs, nie mit dem Text
    projects._audit(db, "note_added", user, project, {"note_id": str(note.public_id)})
    return note


def delete_note(db: Session, user: CurrentUser, project: Project, note_id: uuid.UUID) -> None:
    note = db.scalar(select(ProjectNote).where(ProjectNote.tenant_id == project.tenant_id, ProjectNote.project_id == project.id,
                                               ProjectNote.public_id == note_id))
    if note is None:
        raise projects.ProjectError("note_not_found", status=404)
    projects._require_editable(project)
    if not _may_delete_note(user, project, note):
        raise projects.ProjectError("forbidden", status=403)
    db.delete(note)
    db.flush()
    projects._audit(db, "note_deleted", user, project, {"note_id": str(note_id)})


# ── Übernahme «Anlässe aus bestehenden Lagerbudgets» (Brief 70, Entscheid 6) ──


@dataclass
class AdoptionCandidate:
    event_id: uuid.UUID
    title: str
    event_date: date
    event_end_date: date | None
    budgets: list[tuple[str, str, bool]]  # (Buch, Geschäftsjahr, Jahr abgeschlossen)
    booking_count: int


ADOPTION_LIMIT = 200


def adoption_candidates(db: Session, user: CurrentUser) -> list[AdoptionCandidate]:
    """Termine mit Projekt-/Lagerbudget, die noch zu keinem Projekt gehören und die die Person sieht und bearbeiten
    darf (Verknüpfen ist ein Schreiben am Termin). Nichts wird automatisch übernommen (Entscheid 6)."""
    from app.models import Event
    from app.models.entities import FinanceBook, FiscalYear, LedgerLine, ProjectBudget
    from app.services.event_visibility import event_read_scope

    if not user.can(P.MEETINGS_EDIT):
        return []
    tenant_id = user.current_tenant_id
    rows = db.execute(
        select(Event, FinanceBook.name, FiscalYear.label, FiscalYear.status)
        .join(ProjectBudget, ProjectBudget.event_id == Event.id)
        .join(FinanceBook, FinanceBook.id == ProjectBudget.book_id)
        .join(FiscalYear, FiscalYear.id == ProjectBudget.fiscal_year_id)
        .where(Event.tenant_id == tenant_id, ProjectBudget.tenant_id == tenant_id, Event.project_id.is_(None))
        .order_by(Event.event_date.desc(), Event.id, FiscalYear.start_date)
    ).all()
    scope = event_read_scope(user)
    found: dict[int, AdoptionCandidate] = {}
    for event, book_name, year_label, year_status in rows:
        if event.id not in found:
            if len(found) >= ADOPTION_LIMIT or not scope.can_read(event):
                continue
            found[event.id] = AdoptionCandidate(event_id=event.public_id, title=event.title, event_date=event.event_date,
                                                event_end_date=event.event_end_date, budgets=[], booking_count=0)
        found[event.id].budgets.append((str(book_name or ""), str(year_label or ""), year_status == "closed"))
    if found:
        # Buchungen wie das Termin-Budget: Termin an der Journalzeile oder an der Kassenbuch-Buchung (eine Zahlenquelle)
        from app.models.entities import FinanceTransaction, LedgerEntry
        from app.services.project_finance_service import effective_event_expr

        event_expr = effective_event_expr()
        counts = dict(db.execute(
            select(event_expr, func.count(func.distinct(LedgerEntry.id)))
            .select_from(LedgerLine)
            .join(LedgerEntry, LedgerEntry.id == LedgerLine.entry_id)
            .outerjoin(FinanceTransaction, FinanceTransaction.id == LedgerEntry.finance_transaction_id)
            .where(LedgerLine.tenant_id == tenant_id, event_expr.in_(found.keys()))
            .group_by(event_expr)
        ).all())
        for event_id, candidate in found.items():
            candidate.booking_count = int(counts.get(event_id, 0))
    return list(found.values())


# ── Feld «Projekt» in bestehenden Dialogen (Brief 67) ─────────────────────


@dataclass
class ItemProject:
    project: Project | None
    hidden: bool
    can_change: bool


def item_project(db: Session, user: CurrentUser, kind: str, item_id: uuid.UUID) -> ItemProject | None:
    """Projekt eines Objekts für das Feld «Projekt»: ``None`` = Objekt unbekannt/nicht lesbar (404). Hängt es an einem
    Projekt, das die Person nicht sieht, nur ``hidden`` (welches, bleibt verborgen; ändern dann nicht möglich)."""
    spec = projects.LINK_KINDS.get(kind)
    if spec is None:
        raise projects.ProjectError("link_kind_invalid", field="kind")
    row = projects._load_item(db, user.current_tenant_id, kind, item_id)
    readers = projects._Readers(db, user)
    if row is None or not readers.can_read(kind, row):
        return None
    project = db.get(Project, row.project_id) if row.project_id is not None else None
    visible = project is not None and projects.scope_for(db, user).allows(project)
    writable = readers.can_write(kind, row)
    # «An einem anderen Projekt» nur für wer das Objekt schreiben darf (wie die akzeptierte 409 beim Verknüpfen);
    # wer nur liest, sieht kein Projekt und keinen Hinweis
    hidden = project is not None and not visible and writable
    frozen = visible and (project.archived_at is not None or project.status in ENDED_STATUSES)
    return ItemProject(project=project if visible else None, hidden=hidden,
                       can_change=writable and not (project is not None and not visible) and not frozen)

