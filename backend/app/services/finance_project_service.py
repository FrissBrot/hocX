"""Buchungen und Projekte (1.19 P3): Projekt-Auswahl als Kostenstelle, Hinweis an Buchungen.

Sichtregel an EINER Stelle: die des Projekt-Kerns (``project_service.scope_for`` - Recht
``projects.read`` ∧ Kreis ∧ Stufe) plus das Abo-Feature ``projects``. Wer ein Projekt nicht sieht,
bekommt weder dessen Titel noch dessen Nummer (nur die ID bleibt an der Buchung: «Projekt nicht
sichtbar»), genau wie Termin (``finance_event_service``) und Aufgabenpaket
(``finance_task_package_service``). Fremde, unbekannte und nicht sichtbare Projekte ergeben am
Schreibweg dieselbe 404 (SECURITY-RULES 1.6).

Zum Buchen braucht es das Feature voll (``write=True``); zum Anzeigen genügt der Nur-Lesen-Zustand nach
einem Downgrade. Geschlossene und abgebrochene Projekte sind nicht mehr wählbar (Nachbuchungen auf ein
abgeschlossenes Projekt sind eine bewusste Wiedereröffnung); das bisherige Projekt einer Buchung bleibt
beim Speichern erlaubt."""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import false, select
from sqlalchemy.orm import Session

from app.core.features_generated import F
from app.core.security import CurrentUser
from app.models.project_entities import ENDED_STATUSES, Project
from app.services import project_service, public_id_service

# Höchstens so viele Treffer liefert die Projekt-Auswahl je Suche
PROJECT_OPTION_LIMIT = 30


def _feature(user: CurrentUser, *, write: bool) -> bool:
    return user.has_feature(F.PROJECTS, write=write)


def visible_projects(db: Session, user: CurrentUser, *, write: bool = False):
    """SQL-Bedingung: Projekt darf an der Buchung bzw. in der Projektrechnung gezeigt werden."""
    if not _feature(user, write=write):
        return false()
    return project_service.scope_for(db, user).condition(Project)


def visible_project(db: Session, user: CurrentUser, public_id: uuid.UUID, *, write: bool = False) -> Project | None:
    """Projekt per public_id, nur wenn sichtbar; sonst None (Route: 404 wie unbekannt)."""
    if not _feature(user, write=write):
        return None
    return project_service.get_visible(db, user, public_id)


def resolve_project_for_booking(
    db: Session, user: CurrentUser, public_id: uuid.UUID | None, *, current_id: int | None = None
) -> tuple[bool, int | None]:
    """Projekt aus dem Body einer Buchung auflösen: (gefunden, interne ID). ``None`` = ohne Projekt.
    Das bisherige Projekt bleibt wählbar, auch wenn die Person es nicht (mehr) sieht oder es inzwischen
    abgeschlossen ist - sonst liesse sich eine solche Buchung nicht mehr speichern."""
    if public_id is None:
        return True, None
    if current_id is not None and public_id_service.resolve_public_id(db, Project, current_id) == public_id:
        return True, current_id
    project = visible_project(db, user, public_id, write=True)
    if project is None or project.status in ENDED_STATUSES:
        return False, None
    return True, project.id


@dataclass(frozen=True)
class ProjectLabel:
    public_id: uuid.UUID
    number: int
    title: str
    status: str


def _label(project: Project) -> ProjectLabel:
    return ProjectLabel(public_id=project.public_id, number=int(project.number), title=project.title, status=project.status)


def project_options(db: Session, user: CurrentUser, query: str | None, *, limit: int = PROJECT_OPTION_LIMIT) -> list[ProjectLabel]:
    """Projekt-Auswahl: sichtbare, nicht beendete Projekte; Suchbegriff im Titel oder als Nummer;
    neueste Nummer zuerst."""
    if not _feature(user, write=True):
        return []
    statement = select(Project).where(visible_projects(db, user, write=True), Project.status.not_in(ENDED_STATUSES))
    text = (query or "").strip()
    if text:
        escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        condition = Project.title.ilike(f"%{escaped}%", escape="\\")
        if text.isdigit() and len(text) <= 9:
            condition = condition | (Project.number == int(text))
        statement = statement.where(condition)
    rows = db.scalars(statement.order_by(Project.number.desc(), Project.id.desc()).limit(limit)).all()
    return [_label(project) for project in rows]


def project_labels(db: Session, user: CurrentUser, internal_ids: set[int]) -> dict[int, ProjectLabel]:
    """Titel/Nummer der sichtbaren Projekte (gesammelt, eine Abfrage)."""
    if not internal_ids:
        return {}
    rows = db.scalars(select(Project).where(Project.id.in_(internal_ids), visible_projects(db, user))).all()
    return {project.id: _label(project) for project in rows}


def event_project_public_ids(db: Session, user: CurrentUser, event_public_ids: set[uuid.UUID]) -> dict[uuid.UUID, uuid.UUID]:
    """Projekt der Termine (public_id Termin → public_id Projekt), nur wenn die Person das Projekt sieht und es
    nicht beendet ist - für den Vorschlag «Projekt des Termins» an der Buchung (die Sicht auf den Termin
    prüft der Aufrufer)."""
    from app.models import Event

    if not event_public_ids or not _feature(user, write=True):
        return {}
    rows = db.execute(
        select(Event.public_id, Project.public_id)
        .join(Project, (Project.id == Event.project_id) & (Project.tenant_id == Event.tenant_id))
        .where(Event.public_id.in_(event_public_ids), Event.tenant_id == user.current_tenant_id,
               visible_projects(db, user, write=True), Project.status.not_in(ENDED_STATUSES))
    ).all()
    return {event_public_id: project_public_id for event_public_id, project_public_id in rows}


def label_transactions(db: Session, user: CurrentUser, items: list) -> list:
    """Projekt-Titel/-Nummer an Buchungen (``FinanceTransactionRead``) ergänzen - nur für Projekte, die
    die Person sieht. Unsichtbare behalten nur die ID (Oberfläche: «Projekt nicht sichtbar»)."""
    public_ids = {item.project_id for item in items if getattr(item, "project_id", None) is not None}
    if not public_ids:
        return items
    rows = db.scalars(select(Project).where(Project.public_id.in_(public_ids), visible_projects(db, user))).all()
    labels = {project.public_id: _label(project) for project in rows}
    result = []
    for item in items:
        label = labels.get(item.project_id) if getattr(item, "project_id", None) is not None else None
        if label is None:
            result.append(item)
            continue
        result.append(item.model_copy(update={"project_title": label.title, "project_number": label.number}))
    return result
