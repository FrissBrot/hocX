"""Projekt-Kern (1.19 P1): einziger Schreibweg für ``project``, ``project_type`` und die typisierten
Verknüpfungen (``project_id`` an Termin, Protokoll, Vorlage, Pendenz, Abgabe, Album, Ablage-Datei).

Rechte (Bau-Prüfung 2.5): Lesen ``projects.read``, Schreiben ``projects.manage`` (+ Feature ``projects``).
**Sicht eines Projekts** = Recht ∧ Kreis des Projekts ∧ wirksame Stufe ≤ Clearance (``content_access``):
ein Projekt mit Kreis sehen nur Mitglieder des Kreises (direkt oder über eine Rolle), Leitung und
Stellvertretung sowie, wer Projekte verwaltet; die Stufe gilt für alle. Fremde, unbekannte und nicht
sichtbare Projekte ergeben dieselbe 404.

**Entscheid 7 (22.12.2026): Die Projektakte zeigt nur, was man ohnehin sehen darf.** Verknüpfte Objekte
liefert ``list_links`` nur nach der bestehenden Leseregel ihrer Art (Termin: ``event_read_scope``, Protokoll:
``protocol_read_scope``, Pendenz: ``todo_read_scope``, Vorlage, Abgabe, Album, Datei); das Projekt öffnet
nichts. Verknüpfen und Lösen ist ein Schreiben am Objekt: dafür braucht es dessen Schreibrecht und
Leserecht und die Sicht auf das Projekt (Schreiben strenger als Lesen).

Audit nur mit IDs, Zählern und Feldnamen, nie Titel, Texte oder Begründungen. Kein Geld: die
Budget-Felder sind Zielwerte (Finanzen P3, Zeit P6). Löschen nur ohne Verweise, sonst abschliessen bzw.
abbrechen und archivieren.
"""
from __future__ import annotations

import unicodedata
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import false, func, or_, select, true
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.core.sql_like import LIKE_ESCAPE, contains_pattern
from app.models import AppUser, Circle, Event, Protocol, ProtocolTodo, StoredFile, SubmissionAssignment, Template
from app.models.entities import PhotoAlbum
from app.models.partner_entities import BusinessPartner
from app.models.project_entities import (
    BILLING_MODES,
    ENDED_STATUSES,
    OPEN_STATUSES,
    PROJECT_STATUSES,
    PROJECT_TABS,
    PROJECT_TERMS,
    Project,
    ProjectType,
)
from app.services import content_access, public_id_service
from app.services.audit_service import AuditService

ENTITY = "project"
TYPE_ENTITY = "project_type"
LIST_LIMIT_MAX = 200
LINK_LIST_LIMIT = 500
MAX_NUMBER = 999_999_999
MAX_BUDGET_MINUTES = 100_000_000
MAX_BUDGET_RAPPEN = 99_999_999_999_999
MAX_TAGS = 20
MAX_LENGTH = {"title": 200, "location": 200, "description": 4000, "reason": 1000, "type_name": 100, "tag": 40, "note": 4000}


class ProjectError(ValueError):
    """Kuratierter Fachfehler (ValueError → keine Fehlerprotokoll-Zeile)."""

    def __init__(self, code: str, *, field: str | None = None, status: int = 422) -> None:
        super().__init__(code)
        self.code = code
        self.field = field
        self.status = status

    def detail(self) -> dict[str, Any]:
        detail: dict[str, Any] = {"code": f"project_{self.code}", "message": "Ungültige Angabe"}
        if self.field:
            detail["params"] = {"field": self.field}
        return detail


# ── Prüfen und Normalisieren ─────────────────────────────────────────────


def _bad_char(char: str, *, multiline: bool) -> bool:
    category = unicodedata.category(char)
    if category in ("Cf", "Co", "Cs"):
        return True
    return category == "Cc" and not (multiline and char in "\n\t")


def clean_text(field_name: str, raw: Any, *, limit_key: str | None = None, required: bool = False, multiline: bool = False) -> str | None:
    if raw is None:
        value = ""
    else:
        value = str(raw).strip() if multiline else " ".join(str(raw).split())
    if not value:
        if required:
            raise ProjectError("required", field=field_name)
        return None
    if any(_bad_char(char, multiline=multiline) for char in value):
        raise ProjectError("invalid_characters", field=field_name)
    if len(value) > MAX_LENGTH[limit_key or field_name]:
        raise ProjectError("too_long", field=field_name)
    return value


def clean_tags(raw: list[str] | None) -> list[str]:
    result: list[str] = []
    for item in raw or []:
        tag = clean_text("tags", item, limit_key="tag")
        if tag and tag.casefold() not in {existing.casefold() for existing in result}:
            result.append(tag)
    if len(result) > MAX_TAGS:
        raise ProjectError("too_many_tags", field="tags")
    return result


def _bounded(field_name: str, value: int | None, maximum: int) -> int | None:
    if value is None:
        return None
    if not 0 <= int(value) <= maximum:
        raise ProjectError("out_of_range", field=field_name)
    return int(value)


def _check_dates(start: date | None, end: date | None) -> None:
    if start is not None and end is not None and end < start:
        raise ProjectError("end_before_start", field="end_date")


def _check_classification(user: CurrentUser, level: int) -> int:
    """Gewählte Stufe: speicherbar (≤ vertraulich) und höchstens die eigene Clearance - sonst sperrte man
    sich selbst aus dem Projekt aus."""
    if not content_access.is_storable(level) or level > content_access.clearance_for(user, "app").max_level:
        raise ProjectError("classification_invalid", field="classification")
    return level


# ── Sicht ────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class ProjectScope:
    """Welche Projekte ein Konto sieht - eine Regel für Listen (``condition``) und Einzelobjekte
    (``allows``)."""

    tenant_id: int | None
    user_id: int | None
    max_level: int
    circle_ids: frozenset[int] = frozenset()
    all_circles: bool = False

    @property
    def is_empty(self) -> bool:
        return self.tenant_id is None or self.max_level < 0

    def condition(self, model: Any = Project):
        if self.is_empty:
            return false()
        level = content_access.effective_level_expr(model) <= self.max_level
        if self.all_circles:
            circle = true()
        else:
            members = [model.circle_id.is_(None)]
            if self.circle_ids:
                members.append(model.circle_id.in_(sorted(self.circle_ids)))
            if self.user_id is not None:
                members += [model.leader_user_id == self.user_id, model.deputy_user_id == self.user_id]
            circle = or_(*members)
        return (model.tenant_id == self.tenant_id) & level & circle

    def allows(self, project: Project | None) -> bool:
        if project is None or self.is_empty or project.tenant_id != self.tenant_id:
            return False
        if content_access.effective_level(project.classification, project.classification_min) > self.max_level:
            return False
        if self.all_circles or project.circle_id is None or project.circle_id in self.circle_ids:
            return True
        return self.user_id is not None and self.user_id in (project.leader_user_id, project.deputy_user_id)


def scope_for(db: Session, user: CurrentUser) -> ProjectScope:
    from app.repositories.access_repository import AccessRepository

    if not user.can(P.PROJECTS_READ) or user.current_tenant_id is None:
        return ProjectScope(tenant_id=None, user_id=None, max_level=content_access.NO_LEVEL)
    clearance = content_access.clearance_for(user, "app")
    manage = user.can(P.PROJECTS_MANAGE)
    circles = frozenset() if manage else frozenset(
        AccessRepository().circle_ids_for_user(db, user_id=user.user_id, tenant_id=user.current_tenant_id)
    )
    return ProjectScope(tenant_id=user.current_tenant_id, user_id=user.user_id, max_level=clearance.max_level,
                        circle_ids=circles, all_circles=manage)


def leads(user: CurrentUser, project: Project | None) -> bool:
    """Ist ``user`` Leitung oder Stellvertretung von ``project`` (eigener Mandant)?"""
    return (
        project is not None and user.user_id is not None and user.current_tenant_id is not None
        and project.tenant_id == user.current_tenant_id
        and user.user_id in (project.leader_user_id, project.deputy_user_id)
    )


def can_edit(user: CurrentUser, project: Project | None) -> bool:
    """Ressourcenregel «Projekt bearbeiten» (Entscheid 22.12.2026): ``projects.manage`` für alle
    sichtbaren Projekte, sonst Leitung/Stellvertretung des Projekts mit ``projects.read``. Gilt für
    Felder, Status (inkl. Abschliessen/Abbrechen/Wiederöffnen) - nicht für Löschen, Archivieren,
    Leitung/Stellvertretung, Projektart und Kreis ändern, Stufe senken und Projektarten (dort bleibt
    ``projects.manage``, siehe ``update``)."""
    if project is None or user.current_tenant_id is None or project.tenant_id != user.current_tenant_id:
        return False
    if user.can(P.PROJECTS_MANAGE):
        return True
    return user.can(P.PROJECTS_READ) and leads(user, project)


def ensure_can_edit(user: CurrentUser, project: Project) -> None:
    if not can_edit(user, project):
        raise ProjectError("forbidden", status=403)


def get_visible(db: Session, user: CurrentUser, public_id: uuid.UUID, scope: ProjectScope | None = None) -> Project | None:
    project = public_id_service.get_by_public_id(db, Project, public_id, tenant_id=user.current_tenant_id)
    scope = scope or scope_for(db, user)
    return project if scope.allows(project) else None


# ── Projektarten ─────────────────────────────────────────────────────────


def list_types(db: Session, tenant_id: int, *, include_archived: bool = False) -> list[ProjectType]:
    statement = select(ProjectType).where(ProjectType.tenant_id == tenant_id)
    if not include_archived:
        statement = statement.where(ProjectType.archived_at.is_(None))
    return list(db.scalars(statement.order_by(ProjectType.sort_index, ProjectType.id)))


def type_project_counts(db: Session, tenant_id: int) -> dict[int, int]:
    """Projekte je Art (alle des Mandanten, auch archivierte) - für die Einstellungen «Projektarten»."""
    return {int(type_id): int(count) for type_id, count in db.execute(
        select(Project.project_type_id, func.count()).where(Project.tenant_id == tenant_id).group_by(Project.project_type_id)
    ).all()}


def get_type(db: Session, tenant_id: int, public_id: uuid.UUID) -> ProjectType | None:
    return public_id_service.get_by_public_id(db, ProjectType, public_id, tenant_id=tenant_id)


def _clean_tabs(tabs: list[str] | None) -> list[str]:
    result = [tab for tab in PROJECT_TABS if tab in set(tabs or [])]
    if tabs is not None and set(tabs) - set(PROJECT_TABS):
        raise ProjectError("tab_invalid", field="tabs")
    if not result:
        raise ProjectError("tabs_required", field="tabs")
    return result


def _resolve_circle(db: Session, tenant_id: int, public_id: uuid.UUID | None, field_name: str) -> int | None:
    if public_id is None:
        return None
    circle = public_id_service.get_by_public_id(db, Circle, public_id, tenant_id=tenant_id)
    if circle is None:
        raise ProjectError("circle_not_found", field=field_name, status=404)
    return circle.id


_TYPE_FLAGS = ("time_enabled", "approval_required", "project_required_for_time")


def _apply_type_values(db: Session, row: ProjectType, values: dict[str, Any]) -> list[str]:
    """Erst alles prüfen, dann setzen (ein Fehler lässt die Zeile unverändert)."""
    clean: dict[str, Any] = {}
    for key, raw in values.items():
        if key == "name":
            value: Any = clean_text("name", raw, limit_key="type_name", required=row.system_key is None)
        elif key == "term":
            if raw not in PROJECT_TERMS:
                raise ProjectError("term_invalid", field="term")
            value = raw
        elif key == "tabs":
            value = _clean_tabs(raw)
        elif key in _TYPE_FLAGS:
            value = bool(raw)
        elif key == "sort_index":
            value = _bounded("sort_index", raw if raw is not None else 0, 10000)
        elif key == "default_circle_id":
            value = _resolve_circle(db, row.tenant_id, raw, "default_circle_id")
        else:
            raise ProjectError("unknown_field", field=key)
        clean[key] = value
    changed = [key for key, value in clean.items() if getattr(row, key) != value]
    for key in changed:
        setattr(row, key, clean[key])
    return changed


def _type_audit(db: Session, action: str, actor: CurrentUser | None, row: ProjectType, details: dict | None = None) -> None:
    AuditService().log(db, action=f"project_type.{action}", actor=actor, tenant_id=row.tenant_id, entity_type=TYPE_ENTITY,
                       entity_id=row.id, details=details, commit=False)


def create_type(db: Session, *, tenant_id: int, values: dict[str, Any], actor: CurrentUser | None) -> ProjectType:
    if not values.get("name"):
        raise ProjectError("required", field="name")
    row = ProjectType(tenant_id=tenant_id, term="project", tabs=list(PROJECT_TABS),
                      created_by=actor.user_id if actor else None, updated_by=actor.user_id if actor else None)
    _apply_type_values(db, row, values)
    db.add(row)
    db.flush()
    _type_audit(db, "created", actor, row)
    return row


def _check_version(row: Any, lock_version: int | None) -> None:
    if lock_version is not None and int(lock_version) != int(row.lock_version):
        raise ProjectError("conflict", status=409)


def update_type(db: Session, row: ProjectType, *, values: dict[str, Any], lock_version: int | None, actor: CurrentUser | None) -> list[str]:
    _check_version(row, lock_version)
    changed = _apply_type_values(db, row, values)
    if changed:
        row.lock_version = int(row.lock_version) + 1
        row.updated_by = actor.user_id if actor else None
        db.flush()
        _type_audit(db, "updated", actor, row, {"fields": sorted(changed)})
    return changed


def set_type_archived(db: Session, row: ProjectType, archived: bool, *, actor: CurrentUser | None) -> None:
    if (row.archived_at is not None) == archived:
        return
    row.archived_at = datetime.now(UTC) if archived else None
    row.lock_version = int(row.lock_version) + 1
    row.updated_by = actor.user_id if actor else None
    db.flush()
    _type_audit(db, "archived" if archived else "restored", actor, row)


def delete_type(db: Session, row: ProjectType, *, actor: CurrentUser | None) -> None:
    """Nur eigene Arten ohne Projekte; mitgelieferte werden archiviert."""
    if row.system_key is not None:
        raise ProjectError("type_is_system", status=409)
    if db.scalar(select(func.count()).select_from(Project).where(Project.project_type_id == row.id)):
        raise ProjectError("type_in_use", status=409)
    _type_audit(db, "deleted", actor, row)
    db.delete(row)
    db.flush()


# ── Projekte lesen ───────────────────────────────────────────────────────


@dataclass
class ProjectPage:
    items: list[Project]
    total: int
    types: dict[int, ProjectType] = field(default_factory=dict)
    users: dict[int, AppUser] = field(default_factory=dict)
    partners: dict[int, BusinessPartner] = field(default_factory=dict)


def users_by_id(db: Session, tenant_id: int, ids: set[int]) -> dict[int, AppUser]:
    ids = {item for item in ids if item is not None}
    if not ids:
        return {}
    return {row.id: row for row in db.scalars(select(AppUser).where(AppUser.tenant_id == tenant_id, AppUser.id.in_(ids)))}


def partners_by_id(db: Session, tenant_id: int, ids: set[int]) -> dict[int, BusinessPartner]:
    ids = {item for item in ids if item is not None}
    if not ids:
        return {}
    return {row.id: row for row in db.scalars(select(BusinessPartner).where(BusinessPartner.tenant_id == tenant_id, BusinessPartner.id.in_(ids)))}


def types_by_id(db: Session, tenant_id: int, ids: set[int]) -> dict[int, ProjectType]:
    if not ids:
        return {}
    return {row.id: row for row in db.scalars(select(ProjectType).where(ProjectType.tenant_id == tenant_id, ProjectType.id.in_(ids)))}


def list_projects(
    db: Session, user: CurrentUser, *, query: str | None = None, status: str | None = None, type_id: int | None = None,
    leader_id: int | None = None, partner_id: int | None = None, archived: str = "active", limit: int = 50, offset: int = 0,
) -> ProjectPage:
    scope = scope_for(db, user)
    tenant_id = user.current_tenant_id
    statement = select(Project).where(scope.condition(Project))
    if status:
        if status == "open":
            statement = statement.where(Project.status.in_(OPEN_STATUSES))
        elif status == "ended":
            statement = statement.where(Project.status.in_(ENDED_STATUSES))
        elif status in PROJECT_STATUSES:
            statement = statement.where(Project.status == status)
        else:
            raise ProjectError("status_invalid", field="status")
    if archived == "active":
        statement = statement.where(Project.archived_at.is_(None))
    elif archived == "archived":
        statement = statement.where(Project.archived_at.is_not(None))
    if type_id is not None:
        statement = statement.where(Project.project_type_id == type_id)
    if leader_id is not None:
        statement = statement.where(or_(Project.leader_user_id == leader_id, Project.deputy_user_id == leader_id))
    if partner_id is not None:
        statement = statement.where(Project.partner_id == partner_id)
    needle = (query or "").strip()
    if needle:
        pattern = contains_pattern(needle)
        conditions = [Project.title.ilike(pattern, escape=LIKE_ESCAPE), Project.location.ilike(pattern, escape=LIKE_ESCAPE)]
        if needle.isdigit() and len(needle) <= 9:
            conditions.append(Project.number == int(needle))
        statement = statement.where(or_(*conditions))
    total = db.scalar(select(func.count()).select_from(statement.subquery())) or 0
    limit = max(1, min(int(limit), LIST_LIMIT_MAX))
    items = list(db.scalars(statement.order_by(Project.number.desc()).limit(limit).offset(max(0, int(offset)))))
    return ProjectPage(
        items=items, total=int(total),
        types=types_by_id(db, tenant_id, {item.project_type_id for item in items}),
        users=users_by_id(db, tenant_id, {uid for item in items for uid in (item.leader_user_id, item.deputy_user_id)}),
        partners=partners_by_id(db, tenant_id, {item.partner_id for item in items}),
    )


# ── Projekte schreiben ───────────────────────────────────────────────────


def _audit(db: Session, action: str, actor: CurrentUser | None, project: Project, details: dict | None = None) -> None:
    AuditService().log(db, action=f"project.{action}", actor=actor, tenant_id=project.tenant_id, entity_type=ENTITY,
                       entity_id=project.id, details=details, commit=False)


def _resolve_user(db: Session, tenant_id: int, public_id: uuid.UUID | None, field_name: str) -> int | None:
    if public_id is None:
        return None
    row = public_id_service.get_by_public_id(db, AppUser, public_id, tenant_id=tenant_id)
    if row is None:
        raise ProjectError("person_not_found", field=field_name, status=404)
    return row.id


def _resolve_partner(db: Session, user: CurrentUser, public_id: uuid.UUID | None) -> int | None:
    if public_id is None:
        return None
    # Einen Partner wählt nur, wer Partner sehen darf (sonst wäre die Auswahl ein Orakel über Partner-IDs)
    if not (user.can(P.PARTNERS_READ) and user.has_feature("business_partners", write=False)):
        raise ProjectError("partner_not_allowed", field="partner_id", status=403)
    row = public_id_service.get_by_public_id(db, BusinessPartner, public_id, tenant_id=user.current_tenant_id)
    if row is None:
        raise ProjectError("partner_not_found", field="partner_id", status=404)
    if row.anonymized_at is not None:
        raise ProjectError("partner_anonymized", field="partner_id", status=409)
    return row.id


def _resolve_type(db: Session, tenant_id: int, public_id: uuid.UUID, *, allow_archived_id: int | None = None) -> ProjectType:
    row = get_type(db, tenant_id, public_id)
    if row is None:
        raise ProjectError("type_not_found", field="type_id", status=404)
    if row.archived_at is not None and row.id != allow_archived_id:
        raise ProjectError("type_archived", field="type_id", status=409)
    return row


_SIMPLE = ("title", "location", "description", "start_date", "end_date", "billing_mode", "budget_minutes", "budget_rappen", "tags",
           "classification")
_REFERENCES = ("type_id", "leader_id", "deputy_id", "partner_id", "circle_id")
COLUMN_OF = {"type_id": "project_type_id", "leader_id": "leader_user_id", "deputy_id": "deputy_user_id", "partner_id": "partner_id",
             "circle_id": "circle_id"}


def _clean_values(db: Session, user: CurrentUser, project: Project | None, values: dict[str, Any]) -> dict[str, Any]:
    """Übergebene Felder → Spaltenwerte (geprüft). Unbekannte Felder sind ein Fehler."""
    tenant_id = user.current_tenant_id
    clean: dict[str, Any] = {}
    for key, raw in values.items():
        if key == "title":
            clean["title"] = clean_text("title", raw, required=True)
        elif key == "location":
            clean["location"] = clean_text("location", raw)
        elif key == "description":
            clean["description"] = clean_text("description", raw, multiline=True)
        elif key in ("start_date", "end_date"):
            clean[key] = raw
        elif key == "billing_mode":
            if raw not in BILLING_MODES:
                raise ProjectError("billing_mode_invalid", field="billing_mode")
            clean[key] = raw
        elif key == "budget_minutes":
            clean[key] = _bounded(key, raw, MAX_BUDGET_MINUTES)
        elif key == "budget_rappen":
            clean[key] = _bounded(key, raw, MAX_BUDGET_RAPPEN)
        elif key == "tags":
            clean[key] = clean_tags(raw)
        elif key == "classification":
            clean[key] = _check_classification(user, int(raw if raw is not None else content_access.DEFAULT_LEVEL))
        elif key == "type_id":
            if raw is None:
                raise ProjectError("required", field="type_id")
            current = project.project_type_id if project is not None else None
            clean["project_type_id"] = _resolve_type(db, tenant_id, raw, allow_archived_id=current).id
        elif key in ("leader_id", "deputy_id"):
            clean[COLUMN_OF[key]] = _resolve_user(db, tenant_id, raw, key)
        elif key == "partner_id":
            clean["partner_id"] = _resolve_partner(db, user, raw)
        elif key == "circle_id":
            clean["circle_id"] = _resolve_circle(db, tenant_id, raw, "circle_id")
        else:
            raise ProjectError("unknown_field", field=key)
    return clean


def _require_editable(project: Project) -> None:
    if project.archived_at is not None:
        raise ProjectError("archived", status=409)
    if project.status in ENDED_STATUSES:
        raise ProjectError("ended", status=409)


def create(db: Session, user: CurrentUser, values: dict[str, Any]) -> Project:
    """Projekt anlegen (flush, kein Commit). Ohne Art: Projekt allgemein; ohne Kreis: Standard-Kreis der Art."""
    tenant_id = user.current_tenant_id
    values = dict(values)
    if values.get("type_id") is None:
        values.pop("type_id", None)
        fallback = db.scalar(select(ProjectType).where(ProjectType.tenant_id == tenant_id, ProjectType.system_key == "general",
                                                       ProjectType.archived_at.is_(None)))
        if fallback is None:
            raise ProjectError("required", field="type_id")
        type_row = fallback
    else:
        type_row = None
    clean = _clean_values(db, user, None, values)
    if type_row is not None:
        clean["project_type_id"] = type_row.id
    else:
        type_row = db.get(ProjectType, clean["project_type_id"])
    if "circle_id" not in values and type_row is not None and type_row.default_circle_id is not None:
        clean["circle_id"] = type_row.default_circle_id
    if "title" not in clean:
        raise ProjectError("required", field="title")
    _check_dates(clean.get("start_date"), clean.get("end_date"))
    project = Project(tenant_id=tenant_id, status="planned", tags=clean.pop("tags", []),
                      created_by=user.user_id, updated_by=user.user_id, **clean)
    db.add(project)
    db.flush()
    _audit(db, "created", user, project, {"type_id": project.project_type_id, "partner": project.partner_id is not None})
    return project


# Ohne projects.manage nur unverändert (Security-Review Entscheid-Nachträge): Leitung/Stellvertretung (sonst gäbe
# die Leitung das Projekt weiter), Projektart (bestimmt Zeitfreigabe, ``approval_required``) und Kreis (bestimmt,
# wer das Projekt sieht - die Leitung sieht ihr Projekt ohnehin, ein Wechsel öffnete es anderen).
_MANAGE_ONLY_COLUMNS = ("leader_user_id", "deputy_user_id", "project_type_id", "circle_id")


def type_locked(db: Session, project: Project) -> bool:
    """Art fix, sobald Zeit, Rechnungen/Buchungen oder Positionen von Hand am Projekt hängen (Brief 64, Mockup 1.19):
    die Art bestimmt Zeiterfassung, Freigabe und Verrechnung - ein Wechsel verschöbe schon Erfasstes."""
    counts = references(db, project)
    return bool(counts.get("time") or counts.get("finance") or counts.get("charges"))


def update(db: Session, user: CurrentUser, project: Project, *, values: dict[str, Any], lock_version: int | None) -> list[str]:
    ensure_can_edit(user, project)
    _require_editable(project)
    _check_version(project, lock_version)
    clean = _clean_values(db, user, project, values)
    if "project_type_id" in clean and clean["project_type_id"] != project.project_type_id and type_locked(db, project):
        raise ProjectError("type_locked", field="type_id", status=409)
    if not user.can(P.PROJECTS_MANAGE) and any(
        column in clean and clean[column] != getattr(project, column) for column in _MANAGE_ONLY_COLUMNS
    ):
        # Unveränderte Werte im Formular sind erlaubt
        raise ProjectError("lead_change_requires_manage", field="leader_id", status=403)
    if not user.can(P.PROJECTS_MANAGE) and "classification" in clean and clean["classification"] < project.classification:
        # Stufe senken öffnete das Projekt weiteren Personen: nur mit projects.manage (erhöhen darf die Leitung)
        raise ProjectError("lead_change_requires_manage", field="classification", status=403)
    _check_dates(clean.get("start_date", project.start_date), clean.get("end_date", project.end_date))
    changed = [key for key, value in clean.items() if getattr(project, key) != value]
    for key in changed:
        setattr(project, key, clean[key])
    if changed:
        project.lock_version = int(project.lock_version) + 1
        project.updated_by = user.user_id
        db.flush()
        _audit(db, "updated", user, project, {"fields": sorted(changed)})
    return changed


def _bump(project: Project, user: CurrentUser | None) -> None:
    project.lock_version = int(project.lock_version) + 1
    project.updated_by = user.user_id if user else None


def set_status(db: Session, user: CurrentUser, project: Project, status: str, *, lock_version: int | None) -> None:
    """Laufende Stati (geplant/aktiv/pausiert) frei untereinander; beenden nur über ``close``/``cancel``."""
    ensure_can_edit(user, project)
    _require_editable(project)
    _check_version(project, lock_version)
    if status not in OPEN_STATUSES:
        raise ProjectError("status_invalid", field="status")
    if status == project.status:
        return
    previous = project.status
    project.status = status
    _bump(project, user)
    db.flush()
    _audit(db, "status_changed", user, project, {"from": previous, "to": status})


# Nicht freigegebene Zeit: Entwurf, eingereicht und zurückgewiesen (zurückgewiesen = wieder in der Hand der Person,
# wie ein Entwurf; die Monatssperre zählt sie ebenso als offen, time_service.open_counts)
OPEN_TIME_STATUSES = ("draft", "submitted", "rejected")


def _has_open_time(db: Session, project: Project) -> bool:
    from app.models.time_entities import TimeEntry

    return bool(db.scalar(select(func.count()).select_from(TimeEntry).where(
        TimeEntry.tenant_id == project.tenant_id, TimeEntry.project_id == project.id,
        TimeEntry.status.in_(OPEN_TIME_STATUSES))))


def close(db: Session, user: CurrentUser, project: Project, *, cancel: bool, reason: str | None, lock_version: int | None) -> None:
    """Abschliessen (Begründung freiwillig) oder abbrechen (Begründung Pflicht). Danach ist das Projekt
    eingefroren: Felder und Verknüpfungen erst nach dem Wiederöffnen änderbar."""
    ensure_can_edit(user, project)
    # Sperre vor dem Zählen offener Zeit: gleichzeitiges Erfassen (time_service sperrt das Projekt FOR SHARE) wartet
    # bzw. ist danach gezählt - sonst blieb ein Entwurf am abgeschlossenen Projekt (Verdacht 28.12.2026, Migration 2470)
    from app.documents.locking import lock_row

    project = lock_row(db, project)
    _require_editable(project)
    _check_version(project, lock_version)
    text_reason = clean_text("reason", reason, multiline=True, required=cancel)
    if not cancel and _has_open_time(db, project):
        # Nach dem Abschluss ist die Zeit eingefroren: Entwürfe und eingereichte Zeit zuerst freigeben (Brief 69)
        raise ProjectError("time_open", status=409)
    previous = project.status
    project.status = "cancelled" if cancel else "closed"
    project.closed_at = datetime.now(UTC)
    project.closed_by = user.user_id
    project.closed_reason = text_reason
    _bump(project, user)
    db.flush()
    _audit(db, "cancelled" if cancel else "closed", user, project, {"from": previous, "reason_given": text_reason is not None})


def reopen(db: Session, user: CurrentUser, project: Project, *, reason: str | None, lock_version: int | None) -> None:
    """Wiederöffnen mit Begründung (Pflicht); ein archiviertes Projekt zuerst zurückholen."""
    ensure_can_edit(user, project)
    if project.archived_at is not None:
        raise ProjectError("archived", status=409)
    if project.status not in ENDED_STATUSES:
        raise ProjectError("not_ended", status=409)
    _check_version(project, lock_version)
    text_reason = clean_text("reason", reason, multiline=True, required=True)
    previous = project.status
    project.status = "active"
    project.closed_at = None
    project.reopened_at = datetime.now(UTC)
    project.reopened_by = user.user_id
    project.reopened_reason = text_reason
    _bump(project, user)
    db.flush()
    _audit(db, "reopened", user, project, {"from": previous})


def set_archived(db: Session, user: CurrentUser, project: Project, archived: bool) -> None:
    """Archivieren nur beendeter Projekte (CHECK in der Migration); zurückholen jederzeit."""
    if (project.archived_at is not None) == archived:
        return
    if archived and project.status not in ENDED_STATUSES:
        raise ProjectError("archive_needs_end", status=409)
    project.archived_at = datetime.now(UTC) if archived else None
    _bump(project, user)
    db.flush()
    _audit(db, "archived" if archived else "restored", user, project)


# ── Verknüpfungen (typisiert) ────────────────────────────────────────────


@dataclass(frozen=True)
class LinkKind:
    """Eine Art verknüpfbarer Objekte: Modell, Anzeige und die BESTEHENDEN Lese-/Schreibregeln."""

    model: Any
    title_attr: str
    date_attr: str | None
    read_permission: P
    write_permission: P
    feature: str | None = None
    # Zusatzbedingung für Zeilen, die zählen bzw. verknüpfbar sind (z. B. nur Ablage, nicht im Papierkorb)
    extra: Callable[[], Any] | None = None


LINK_KINDS: dict[str, LinkKind] = {
    "event": LinkKind(Event, "title", "event_date", P.MEETINGS_READ, P.MEETINGS_EDIT),
    "protocol": LinkKind(Protocol, "title", "protocol_date", P.MEETINGS_READ, P.MEETINGS_EDIT),
    "template": LinkKind(Template, "name", None, P.MEETINGS_READ, P.TEMPLATES_MANAGE),
    "todo": LinkKind(ProtocolTodo, "task", "due_date", P.MEETINGS_READ, P.MEETINGS_EDIT),
    "submission": LinkKind(SubmissionAssignment, "title", "deadline", P.SUBMISSIONS_READ, P.SUBMISSIONS_MANAGE, feature="abgabebox"),
    "album": LinkKind(PhotoAlbum, "name", None, P.PHOTOS_READ, P.PHOTOS_MANAGE),
    "file": LinkKind(StoredFile, "original_name", None, P.FILES_READ, P.FILES_MANAGE,
                     extra=lambda: (StoredFile.context_type == "ablage") & StoredFile.deleted_at.is_(None)),
}


class _Readers:
    """Leseregeln je Art, einmal je Anfrage aufgebaut (Scopes statt Einzelabfragen)."""

    def __init__(self, db: Session, user: CurrentUser) -> None:
        self.db = db
        self.user = user
        self._cache: dict[str, Any] = {}

    def _lazy(self, key: str, factory: Callable[[], Any]) -> Any:
        if key not in self._cache:
            self._cache[key] = factory()
        return self._cache[key]

    def can_read(self, kind: str, row: Any) -> bool:
        from app.services import file_classification, submission_reviewer_service, todo_visibility
        from app.services.access_service import AccessService
        from app.services.event_visibility import event_read_scope

        spec = LINK_KINDS[kind]
        user = self.user
        if not user.can(spec.read_permission) or row is None or row.tenant_id != user.current_tenant_id:
            return False
        if spec.feature and not user.has_feature(spec.feature, write=False):
            return False
        if kind == "event":
            return self._lazy("event", lambda: event_read_scope(user)).can_read(row)
        if kind == "protocol":
            scope = self._lazy("protocol", lambda: AccessService().protocol_read_scope(self.db, user))
            return scope is None or scope.allows(row)
        if kind == "template":
            return AccessService().can_read_template(self.db, user, row.id)
        if kind == "todo":
            scope = self._lazy("todo", lambda: AccessService().todo_read_scope(self.db, user))
            return todo_visibility.can_read_todo(self.db, scope, row.id)
        if kind == "submission":
            return submission_reviewer_service.can_read(self.db, user, row)
        if kind == "album":
            if not file_classification.album_allows(user, row):
                return False
            # Automatische Alben einer Abgabe nennen den Auftrag: nur mit Sicht auf den Auftrag (wie die Albumliste)
            if row.submission_assignment_id is None:
                return True
            from app.services import context_visibility_service

            readable = self._lazy("assignments", lambda: context_visibility_service.readable_assignment_ids(self.db, user))
            return readable is None or row.submission_assignment_id in readable
        if kind == "file":
            if row.context_type != "ablage" or row.deleted_at is not None:
                return False
            try:
                AccessService().ensure_can_read_stored_file(self.db, user, row.id, allow_context_grant=False)
            except HTTPException:
                # 404/403: für diese Person nicht lesbar - wie nicht verknüpft
                return False
            return True
        return False

    def can_write(self, kind: str, row: Any) -> bool:
        spec = LINK_KINDS[kind]
        if not self.user.can(spec.write_permission):
            return False
        if spec.feature and not self.user.has_feature(spec.feature, write=True):
            return False
        return self.can_read(kind, row)


def _load_item(db: Session, tenant_id: int, kind: str, item_id: uuid.UUID) -> Any:
    spec = LINK_KINDS.get(kind)
    if spec is None:
        raise ProjectError("link_kind_invalid", field="kind")
    if spec.model is PhotoAlbum:
        # Album: der Schlüssel ist selbst eine UUID; nur Alben des eigenen Mandanten (geteilte fremde nie)
        return db.scalar(select(PhotoAlbum).where(PhotoAlbum.id == item_id, PhotoAlbum.tenant_id == tenant_id))
    return public_id_service.get_by_public_id(db, spec.model, item_id, tenant_id=tenant_id)


def _todo_of_closed_protocol(db: Session, todo: ProtocolTodo) -> bool:
    from app.repositories.access_repository import AccessRepository

    protocol_id = AccessRepository().protocol_id_for_todo(db, todo_id=todo.id)
    if not protocol_id:
        return False
    protocol = db.get(Protocol, protocol_id)
    return protocol is not None and protocol.status == "abgeschlossen"


def item_public_id(kind: str, row: Any) -> uuid.UUID:
    return row.id if LINK_KINDS[kind].model is PhotoAlbum else row.public_id


def set_link(db: Session, user: CurrentUser, project: Project, kind: str, item_id: uuid.UUID, *, linked: bool,
             scope: ProjectScope | None = None) -> bool:
    """Objekt mit dem Projekt verknüpfen bzw. lösen. Unbekannte, fremde und nicht beschreibbare Objekte
    ergeben dieselbe 404 (kein Orakel). Hängt das Objekt an einem anderen Projekt, muss die Person auch
    dieses sehen (sonst löste sie still eine Verknüpfung, die sie nicht kennt). Gibt zurück, ob sich
    etwas geändert hat."""
    _require_editable(project)
    row = _load_item(db, user.current_tenant_id, kind, item_id)
    readers = _Readers(db, user)
    if row is None or not readers.can_write(kind, row):
        raise ProjectError("link_item_not_found", field="item_id", status=404)
    if kind == "file" and row.context_type != "ablage":
        raise ProjectError("link_item_not_found", field="item_id", status=404)
    if kind == "todo" and _todo_of_closed_protocol(db, row):
        # Pendenzen eines abgeschlossenen Protokolls sind eingefroren (wie in den Pendenz-Routen)
        raise ProjectError("link_item_frozen", status=409)
    current = row.project_id
    if linked:
        if current == project.id:
            return False
        if current is not None:
            other = db.get(Project, current)
            if not (scope or scope_for(db, user)).allows(other):
                # Bewusst 409 statt 404: die Person darf das Objekt schreiben und sieht ohnehin, dass es
                # «einem anderen Projekt» gehört; welches, bleibt verborgen (Security-Review P1 L2, akzeptiert)
                raise ProjectError("linked_elsewhere", status=409)
            if other is not None and (other.archived_at is not None or other.status in ENDED_STATUSES):
                raise ProjectError("linked_elsewhere_ended", status=409)
        row.project_id = project.id
    else:
        if current != project.id:
            return False
        row.project_id = None
    if kind == "todo":
        # Meilenstein gilt nur im Projekt: Lösen oder Umhängen nimmt die Markierung weg
        row.is_milestone = False
    db.flush()
    _audit(db, "linked" if linked else "unlinked", user, project,
           {"kind": kind, "item_id": str(item_public_id(kind, row)), **({"moved_from": current} if linked and current else {})})
    return True


@dataclass
class LinkedItem:
    kind: str
    id: uuid.UUID
    title: str
    date: date | None
    # Projektakte (P2/P4): Status (Pendenz: Code, Protokoll/Vorlage: Status), wirksame Stufe, darf die Person lösen
    status: str | None = None
    classification: int | None = None
    writable: bool = False
    # Pendenz als Meilenstein markiert (1.19, Migration 2470)
    milestone: bool = False


def set_milestone(db: Session, user: CurrentUser, project: Project, todo_id: uuid.UUID, value: bool) -> bool:
    """Pendenz des Projekts als Meilenstein markieren bzw. die Markierung entfernen (Briefs 65/66). Wie Verknüpfen:
    Projekt offen, Schreibrecht an der Pendenz, Pendenz gehört zu diesem Projekt; unbekannte, fremde und nicht
    beschreibbare Pendenzen ergeben dieselbe 404. Gibt zurück, ob sich etwas geändert hat."""
    _require_editable(project)
    row = _load_item(db, user.current_tenant_id, "todo", todo_id)
    if row is None or row.project_id != project.id or not _Readers(db, user).can_write("todo", row):
        raise ProjectError("link_item_not_found", field="item_id", status=404)
    if _todo_of_closed_protocol(db, row):
        raise ProjectError("link_item_frozen", status=409)
    if bool(row.is_milestone) == value:
        return False
    row.is_milestone = value
    db.flush()
    _audit(db, "milestone_set" if value else "milestone_cleared", user, project, {"kind": "todo", "item_id": str(row.public_id)})
    return True


def _item_status(db: Session, kind: str, row: Any, todo_codes: dict[int, str]) -> str | None:
    if kind == "todo":
        return todo_codes.get(row.todo_status_id)
    if kind == "event":
        return "cancelled" if row.is_cancelled else None
    if kind in ("protocol", "template"):
        return row.status
    return None


def list_links(db: Session, user: CurrentUser, project: Project, kind: str) -> tuple[list[LinkedItem], bool]:
    """Verknüpfte Objekte einer Art, nur was die Person ohnehin sehen darf (Entscheid 7). Zweiter Wert:
    abgeschnitten (mehr als ``LINK_LIST_LIMIT`` verknüpfte Zeilen)."""
    spec = LINK_KINDS.get(kind)
    if spec is None:
        raise ProjectError("link_kind_invalid", field="kind")
    readers = _Readers(db, user)
    if not user.can(spec.read_permission) or (spec.feature and not user.has_feature(spec.feature, write=False)):
        return [], False
    from app.models.entities import TodoStatus

    todo_codes = dict(db.execute(select(TodoStatus.id, TodoStatus.code)).all()) if kind == "todo" else {}
    # «Lösbar» = Schreibrecht der Art (die Leseprüfung je Zeile ist schon bestanden; keine zweite Prüfung je Zeile)
    may_write_kind = user.can(spec.write_permission) and (not spec.feature or user.has_feature(spec.feature, write=True))
    editable = may_write_kind and project.archived_at is None and project.status not in ENDED_STATUSES
    statement = select(spec.model).where(spec.model.tenant_id == project.tenant_id, spec.model.project_id == project.id)
    if spec.extra is not None:
        statement = statement.where(spec.extra())
    order = getattr(spec.model, spec.date_attr) if spec.date_attr else getattr(spec.model, spec.title_attr)
    statement = statement.order_by(order, spec.model.id)
    # Erst filtern, dann begrenzen: unsichtbare Zeilen verdrängen keine sichtbaren, und «abgeschnitten»
    # zählt nur Sichtbares (Security-Review P1 L1). In Seiten, damit grosse Projekte nicht alles laden.
    items: list[LinkedItem] = []
    truncated = False
    offset = 0
    page = 200
    while True:
        rows = list(db.scalars(statement.limit(page).offset(offset)))
        for row in rows:
            if not readers.can_read(kind, row):
                continue
            if len(items) == LINK_LIST_LIMIT:
                truncated = True
                break
            level = (content_access.effective_level(row.classification, getattr(row, "classification_min", None))
                     if hasattr(row, "classification") else None)
            items.append(LinkedItem(kind=kind, id=item_public_id(kind, row), title=str(getattr(row, spec.title_attr) or ""),
                                    date=getattr(row, spec.date_attr) if spec.date_attr else None,
                                    status=_item_status(db, kind, row, todo_codes), classification=level,
                                    writable=editable, milestone=kind == "todo" and bool(row.is_milestone)))
        if truncated or len(rows) < page:
            break
        offset += page
    return items, truncated


def references(db: Session, project: Project) -> dict[str, int]:
    """Alle Verknüpfungen (unabhängig von der Sicht der Person) - nur für die Löschsperre. Dateien im
    Papierkorb zählen nicht (das Löschen löst sie über ``ON DELETE SET NULL``)."""
    counts: dict[str, int] = {}
    for kind, spec in LINK_KINDS.items():
        statement = select(func.count()).select_from(spec.model).where(
            spec.model.tenant_id == project.tenant_id, spec.model.project_id == project.id
        )
        if kind == "file":
            statement = statement.where(StoredFile.deleted_at.is_(None))
        counts[kind] = int(db.scalar(statement) or 0)
    # Zeiteinträge (1.19 P6): ein Projekt mit Zeit lässt sich nur abschliessen/archivieren (FK ohne SET NULL)
    from app.services import time_service

    counts["time"] = time_service.project_entry_count(db, project)
    # Buchungen, Journalzeilen und Rechnungen (1.19 P3): FK ohne SET NULL - nur abschliessen/archivieren
    from app.services import project_finance_service

    counts["finance"] = project_finance_service.project_reference_count(db, project)
    # Positionen von Hand (1.19 P8): FK ohne SET NULL
    from app.models.billing_entities import ProjectCharge

    counts["charges"] = int(db.scalar(select(func.count()).select_from(ProjectCharge).where(
        ProjectCharge.tenant_id == project.tenant_id, ProjectCharge.project_id == project.id)) or 0)
    return counts


def delete_project(db: Session, user: CurrentUser, project: Project) -> None:
    """Endgültig löschen - nur ohne Verknüpfungen (sonst 409: abschliessen/abbrechen und archivieren)."""
    if any(references(db, project).values()):
        raise ProjectError("referenced", status=409)
    _audit(db, "deleted", user, project)
    db.delete(project)
    db.flush()


# ── Querschnitt ──────────────────────────────────────────────────────────


def partner_project_count(db: Session, partner_id: int) -> int:
    """Für die Löschsperre der Geschäftspartner (business_partner_service.references)."""
    return int(db.scalar(select(func.count()).select_from(Project).where(Project.partner_id == partner_id)) or 0)


def person_rows(db: Session, tenant_id: int, user_id: int) -> list[dict[str, Any]]:
    """Für die Auskunft einer Person (data_export/personal.py): Projekte, die sie leitet oder
    stellvertritt. Nur Nummer, Titel, Rolle und Zeitraum - keine Beschreibung (kann Dritte nennen)."""
    rows: list[dict[str, Any]] = []
    for project in db.scalars(
        select(Project).where(Project.tenant_id == tenant_id, or_(Project.leader_user_id == user_id, Project.deputy_user_id == user_id))
        .order_by(Project.number)
    ):
        role = "leader" if project.leader_user_id == user_id else "deputy"
        rows.append({"number": project.number, "title": project.title, "role": role, "status": project.status,
                     "start_date": project.start_date, "end_date": project.end_date})
    return rows


def note_person_rows(db: Session, tenant_id: int, user_id: int) -> list[dict[str, Any]]:
    """Für die Auskunft einer Person: Notizen, die sie in Projektakten geschrieben hat (Migration 2470)."""
    from app.models.project_entities import ProjectNote

    rows = db.execute(
        select(ProjectNote.created_at, ProjectNote.body, Project.number, Project.title)
        .join(Project, (Project.id == ProjectNote.project_id) & (Project.tenant_id == ProjectNote.tenant_id))
        .where(ProjectNote.tenant_id == tenant_id, ProjectNote.author_user_id == user_id)
        .order_by(ProjectNote.created_at, ProjectNote.id)
    ).all()
    return [{"created_at": row.created_at, "project": f"PR-{row.number} · {row.title}", "text": row.body} for row in rows]

