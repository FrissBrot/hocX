"""Projekte für den KI-Assistenten (hocX 1.19, Paket P9, Register PR-02) - nur lesend, nur Kanal ``assistant``.

**Sicht wie in der App** (keine eigene Regel): ``project_service.scope_for`` mit dem gekürzten Benutzer -
``projects.read`` ∧ Kreis des Projekts (Mitglied direkt oder über eine Rolle, Leitung/Stellvertretung) ∧ wirksame
Stufe. Wer Projekte verwaltet, sieht in der App alle Kreise: hier nur über den Lesenachweis ``projects.manage``
(``assistant_context.PROJECT_SCOPE_PROOFS``), nie als Recht. Die Stufe ist zusätzlich die des Kanals
(``principal.clearance``: «intern», «vertraulich» nur bei bestätigter Frage). Abo-Funktion ``projects`` mindestens
lesend wie die Routen. Fremde, unbekannte und nicht sichtbare Projekte ergeben dieselbe Antwort (``NotFound``).

**Verknüpfte Objekte** (Termine, Protokolle, Pendenzen, Dateien): nur, was die Werkzeuge des jeweiligen Bereichs
selbst zeigen würden - jede Kennung geht durch die Nachprüfung des Bereichs (``policy.VERIFIERS``: Freigabe der
Organisation, Leserecht, abgeschlossene Protokolle, Sichtbarkeit der Pendenzen, Dateiquellen) und durch die Stufe
(``policy.classification_allowed``). Das Projekt öffnet nichts (Entscheid 7 vom 22.12.2026). Fotos und Abgaben hat
der Assistent nicht. Zählungen nur über die sichtbaren Objekte (kein Orakel über Unsichtbares).

**Kostenstelle** (``finance``): nur aus den Sichten ``v_assistant_project_finance``/``v_assistant_project_cost_target``
(Migration 2190, dieselbe Rechnung wie ``project_finance_service.finances``); das Werkzeug fragt sie nur für ein
Projekt ab, das diese Sicht schon zeigt. Zeiterfassung: nur die eigene Zeit der fragenden Person, in ``sources/my_time.py`` (PR-03, Entscheid 28.12.2026).

Gelesen wird unter der Rolle ``hocx_assistant``: Spaltenrechte auf ``project``/``project_type`` (2190), Kreise
(1070), die Tabellen der verknüpften Bereiche (wie deren Werkzeuge).
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, replace
from datetime import date

from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app.claude_access.context import ToolContext
from app.claude_access.policy import VERIFIERS, NotFound, classification_allowed, register_verifier
from app.core.permissions import P
from app.core.sql_like import LIKE_ESCAPE, escape_like
from app.models import Event, Protocol, ProtocolTodo, StoredFile, TodoStatus
from app.models.project_entities import ENDED_STATUSES, OPEN_STATUSES, PROJECT_STATUSES, Project, ProjectType
from app.services import content_access, project_service
from app.services.project_service import ProjectScope

AREA = "projects"
# Verknüpfte Objekte je Art, die hocX höchstens nachprüft (neueste zuerst, in Stücken); darüber keine Anzahl mehr
LINK_CANDIDATES = 2000
LINK_CHUNK = 500
# Spalten, die die Werkzeug-Rolle lesen darf (Migration 2190) - nie die Budget-Felder oder Begründungen
COLUMNS = (
    Project.id, Project.public_id, Project.number, Project.title, Project.project_type_id, Project.status,
    Project.start_date, Project.end_date, Project.leader_user_id, Project.deputy_user_id, Project.partner_id,
    Project.location, Project.description, Project.tags, Project.classification, Project.classification_min,
    Project.closed_at, Project.archived_at,
)
LINK_AREAS = ("events", "protocols", "todos", "files")


def scope(db: Session, principal: ToolContext) -> ProjectScope:
    """Sicht der App für den gekürzten Benutzer, auf die Stufe des Kanals begrenzt (leer = nichts)."""
    empty = ProjectScope(tenant_id=None, user_id=None, max_level=content_access.NO_LEVEL)
    if principal.area_denial(AREA) is not None or not principal.user.has_feature("projects", write=False):
        return empty
    base = project_service.scope_for(db, principal.user)
    if base.is_empty or base.tenant_id != principal.tenant_id:
        return empty
    if P.PROJECTS_MANAGE.value in principal.read_proofs:
        # Wie ``scope_for`` mit «Projekte verwalten»: alle Kreise (die Stufe gilt weiter)
        base = replace(base, all_circles=True, circle_ids=frozenset())
    return replace(base, max_level=min(base.max_level, principal.clearance.max_level))


@dataclass(frozen=True)
class ListArgs:
    # Wörter (alle müssen in Titel, Ort oder Schlagwort stehen; Gross/klein und Akzente egal) bzw. die Nummer
    words: tuple[str, ...] = ()
    # open = laufend (geplant, aktiv, pausiert), ended = abgeschlossen/abgebrochen, sonst ein Status
    status: str | None = None
    # nur Projekte, die die Person leitet oder stellvertritt
    mine: bool = False
    archived: bool = False
    type_key: str | None = None


def _base(db: Session, principal: ToolContext):
    view = scope(db, principal)
    if view.is_empty:
        return None
    return select(*COLUMNS).where(view.condition(Project))


def _words_clause(words: tuple[str, ...]):
    haystack = func.hocx_search_fold(func.concat_ws(" ", Project.title, func.coalesce(Project.location, ""),
                                                    func.array_to_string(Project.tags, " ")))
    clauses = []
    for word in words:
        like = haystack.like(func.concat("%", func.hocx_search_fold(escape_like(word)), "%"), escape=LIKE_ESCAPE)
        clauses.append(or_(like, Project.number == int(word)) if word.isdigit() and len(word) <= 9 else like)
    return clauses


def list_projects(db: Session, principal: ToolContext, args: ListArgs, *, offset: int, limit: int) -> tuple[list, int]:
    statement = _base(db, principal)
    if statement is None:
        return [], 0
    if args.status == "open":
        statement = statement.where(Project.status.in_(OPEN_STATUSES))
    elif args.status == "ended":
        statement = statement.where(Project.status.in_(ENDED_STATUSES))
    elif args.status in PROJECT_STATUSES:
        statement = statement.where(Project.status == args.status)
    statement = statement.where(Project.archived_at.is_not(None) if args.archived else Project.archived_at.is_(None))
    if args.mine:
        me = principal.user.user_id
        statement = statement.where(or_(Project.leader_user_id == me, Project.deputy_user_id == me))
    if args.type_key:
        statement = statement.where(Project.project_type_id.in_(
            select(ProjectType.id).where(ProjectType.tenant_id == principal.tenant_id, ProjectType.system_key == args.type_key)))
    for clause in _words_clause(args.words):
        statement = statement.where(clause)
    total = int(db.scalar(select(func.count()).select_from(statement.subquery())) or 0)
    rows = list(db.execute(statement.order_by(Project.number.desc()).offset(offset).limit(limit)))
    return rows, total


def get_project(db: Session, principal: ToolContext, public_id: uuid.UUID):
    statement = _base(db, principal)
    row = db.execute(statement.where(Project.public_id == public_id)).first() if statement is not None else None
    if row is None:
        raise NotFound()
    return row


def types_by_id(db: Session, principal: ToolContext, ids: set[int]) -> dict[int, tuple[str | None, str | None]]:
    """Projektart je ID: (system_key, Name)."""
    if not ids:
        return {}
    return {row.id: (row.system_key, row.name) for row in db.execute(
        select(ProjectType.id, ProjectType.system_key, ProjectType.name)
        .where(ProjectType.tenant_id == principal.tenant_id, ProjectType.id.in_(sorted(ids))))}


def verify(db: Session, principal: ToolContext, ids: list[uuid.UUID]) -> set[uuid.UUID]:
    statement = _base(db, principal)
    if statement is None or not ids:
        return set()
    return set(db.scalars(statement.with_only_columns(Project.public_id).where(Project.public_id.in_(list(dict.fromkeys(ids))))))


register_verifier(AREA, verify)


# ── Verknüpfte Objekte ──────────────────────────────────────────────────


@dataclass(frozen=True)
class Linked:
    area: str
    public_id: uuid.UUID
    title: str
    day: date | None
    status: str | None = None
    # Pendenz als Meilenstein markiert (1.19, Migration 2470)
    milestone: bool = False


@dataclass
class LinkGroup:
    area: str
    available: bool
    items: list[Linked]
    # Mehr verknüpfte Objekte, als hocX nachprüft: die sichtbaren sind unvollständig, Anzahlen entfallen
    incomplete: bool = False


_LINK_MODELS = {"events": Event, "protocols": Protocol, "todos": ProtocolTodo, "files": StoredFile}


def linked(db: Session, principal: ToolContext, project_id: int, area: str) -> LinkGroup:
    """Verknüpfte Objekte einer Art, die der Assistent in ihrem Bereich zeigen würde (siehe Modul)."""
    if area not in _LINK_MODELS or principal.area_denial(area) is not None or area not in VERIFIERS:
        return LinkGroup(area=area, available=False, items=[])
    model = _LINK_MODELS[area]
    candidates = list(db.scalars(
        select(model.public_id).where(model.tenant_id == principal.tenant_id, model.project_id == project_id)
        .order_by(model.id.desc()).limit(LINK_CANDIDATES + 1)))
    incomplete = len(candidates) > LINK_CANDIDATES
    candidates = candidates[:LINK_CANDIDATES]
    allowed: set[uuid.UUID] = set()
    for start in range(0, len(candidates), LINK_CHUNK):
        chunk = candidates[start:start + LINK_CHUNK]
        allowed |= VERIFIERS[area](db, principal, chunk) & classification_allowed(db, principal, area, chunk)
    if not allowed:
        return LinkGroup(area=area, available=True, items=[], incomplete=incomplete and bool(allowed))
    ids = sorted(allowed)
    if area == "events":
        rows = db.execute(select(Event.public_id, Event.title, Event.event_date, Event.is_cancelled)
                          .where(Event.public_id.in_(ids), Event.tenant_id == principal.tenant_id,
                                 principal.clearance.allows(Event))  # Stufe zusätzlich zur Prüfung oben
                          .order_by(Event.event_date, Event.id))
        items = [Linked(area, row.public_id, row.title or "", row.event_date, "abgesagt" if row.is_cancelled else None) for row in rows]
    elif area == "protocols":
        rows = db.execute(select(Protocol.public_id, Protocol.title, Protocol.protocol_number, Protocol.protocol_date)
                          .where(Protocol.public_id.in_(ids)).order_by(Protocol.protocol_date.desc().nulls_last(), Protocol.id.desc()))
        items = [Linked(area, row.public_id, row.title or row.protocol_number or "", row.protocol_date) for row in rows]
    elif area == "todos":
        rows = db.execute(select(ProtocolTodo.public_id, ProtocolTodo.task, ProtocolTodo.due_date, TodoStatus.code, ProtocolTodo.is_milestone)
                          .outerjoin(TodoStatus, TodoStatus.id == ProtocolTodo.todo_status_id)
                          .where(ProtocolTodo.public_id.in_(ids))
                          .order_by(ProtocolTodo.due_date.asc().nulls_last(), ProtocolTodo.id))
        items = [Linked(area, row.public_id, row.task or "", row.due_date, row.code, bool(row.is_milestone)) for row in rows]
    else:
        rows = db.execute(select(StoredFile.public_id, StoredFile.original_name, StoredFile.created_at)
                          .where(StoredFile.public_id.in_(ids)).order_by(StoredFile.created_at.desc(), StoredFile.id.desc()))
        items = [Linked(area, row.public_id, row.original_name or "", row.created_at.date() if row.created_at else None) for row in rows]
    return LinkGroup(area=area, available=True, items=items, incomplete=incomplete)


# ── Kostenstelle ────────────────────────────────────────────────────────


def finance_rows(db: Session, principal: ToolContext, project_id: int) -> list:
    """Ist/Budget je (Buch, Geschäftsjahr) aus der Sicht der Werkzeug-Rolle (Migration 2190)."""
    return list(db.execute(text(
        "SELECT book_id, book_public_id, book_name, currency, book_is_default, book_is_archived, fiscal_year_public_id, "
        "fiscal_year_label, year_start, year_end, year_status, income_actual_rappen, expense_actual_rappen, line_count, "
        "income_budget_rappen, expense_budget_rappen, budget_count FROM public.v_assistant_project_finance "
        "WHERE project_id = :project ORDER BY book_is_default DESC, book_name, book_id, year_start DESC"
    ), {"project": project_id}))


def cost_targets(db: Session, principal: ToolContext, project_id: int) -> list:
    """Direktes Kostenziel je Buch in der Währung der Organisation: Ziel und Aufwand aller Jahre in Rappen."""
    return list(db.execute(text(
        "SELECT book_id, book_name, currency, book_is_default, book_is_archived, direct_budget_rappen, "
        "direct_expense_actual_rappen FROM public.v_assistant_project_cost_target WHERE project_id = :project "
        "ORDER BY book_is_default DESC, book_name, book_id"), {"project": project_id}))


def billing_row(db: Session, principal: ToolContext, project_id: int):
    """Verrechnung/Nachkalkulation eines Projekts aus der Sicht der Werkzeug-Rolle (Migration 2390): Minuten nach Stand,
    offene Beträge, Beträge in Entwürfen und verrechnet - ohne Personen, Texte und Sätze (dieselbe Rechnung wie
    ``project_billing_service.summary``)."""
    return db.execute(text(
        "SELECT budget_minutes, minutes_recorded, minutes_waiting, minutes_open, minutes_not_billable, minutes_zero, "
        "minutes_in_draft, minutes_billed, open_time_rappen, charges_open, charges_open_rappen, in_draft_rappen, billed_rappen, "
        "billed_retained_rappen FROM public.v_assistant_project_billing WHERE project_id = :project"), {"project": project_id}).first()
