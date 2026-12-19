"""Buchungen und Aufgabenpakete (1.18, Paket 3b): Aufgabenpaket-Auswahl als Kostenstelle, Hinweis an
Buchungen, Übersicht/Detail des Aufgabenpaket-Budgets.

Sichtregel für Aufgabenpakete an EINER Stelle (``visible_task_packages``): Aufgabenpakete des eigenen
Mandanten, nur mit ``templates.manage`` (dasselbe Modulrecht, mit dem die Aufgabenpaket-Verwaltung
Aufgabenpakete ausgibt, ``routes/task_packages.py``). Aufgabenpakete haben - anders als Termine
(``EventReadScope``) - **keine** Stufen-/Lesekreis-Sichtbarkeit (das Modell ``TaskPackage`` trägt keine
Klassifizierung), darum ist die Regel rein Mandant + Recht. So gelangt kein Aufgabenpaket-Name an
jemanden, der die Aufgabenpakete nicht sehen darf (keine Leckage über das Budget), genau wie der
Termin-Name über ``finance_event_service`` am Modulrecht ``meetings.read`` hängt.

Diese Regel nutzen die Buchungs-Auswahl, der Hinweis an der Buchung und die Budget-Übersicht/-Detail;
Schreiben bleibt strenger (eigene Rechteprüfung der Schreibwege)."""
from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import false, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models.entities import TaskPackage
from app.services import public_id_service

# Höchstens so viele Treffer liefert die Aufgabenpaket-Auswahl je Suche
TASK_PACKAGE_OPTION_LIMIT = 30


def visible_task_packages(user: CurrentUser):
    """SQL-Bedingung: Aufgabenpaket darf in der Buchung bzw. im Budget gezeigt werden - eigener Mandant
    und Modulrecht ``templates.manage`` (Aufgabenpakete haben keine Stufe)."""
    if not user.can(P.TEMPLATES_MANAGE):
        return false()
    return TaskPackage.tenant_id == user.current_tenant_id


def visible_task_package(db: Session, user: CurrentUser, public_id: uuid.UUID) -> TaskPackage | None:
    """Aufgabenpaket per public_id, nur wenn sichtbar; sonst None (Route: 404 wie unbekannt)."""
    return db.scalar(select(TaskPackage).where(TaskPackage.public_id == public_id, visible_task_packages(user)))


def resolve_task_package_for_booking(
    db: Session, user: CurrentUser, public_id: uuid.UUID | None, *, current_id: int | None = None
) -> tuple[bool, int | None]:
    """Aufgabenpaket aus dem Body einer Buchung auflösen: (gefunden, interne ID). ``None`` = ohne
    Aufgabenpaket. Das bisherige Aufgabenpaket bleibt wählbar, auch wenn die Person es nicht (mehr)
    sieht - sonst liesse sich eine Buchung mit fremdem/entzogenem Aufgabenpaket nicht mehr speichern
    (wie bei ``finance_event_service.resolve_event_for_booking``)."""
    if public_id is None:
        return True, None
    if current_id is not None and public_id_service.resolve_public_id(db, TaskPackage, current_id) == public_id:
        return True, current_id
    package = visible_task_package(db, user, public_id)
    return (package is not None, package.id if package is not None else None)


@dataclass(frozen=True)
class TaskPackageLabel:
    public_id: uuid.UUID
    name: str
    is_active: bool


def _label(package: TaskPackage) -> TaskPackageLabel:
    return TaskPackageLabel(public_id=package.public_id, name=package.name, is_active=bool(package.is_active))


def task_package_options(
    db: Session, user: CurrentUser, query: str | None, *, limit: int = TASK_PACKAGE_OPTION_LIMIT
) -> list[TaskPackageLabel]:
    """Aufgabenpaket-Auswahl: sichtbare Aufgabenpakete, mit Suchbegriff im Namen; aktive zuerst, dann
    nach Name."""
    statement = select(TaskPackage).where(visible_task_packages(user))
    text = (query or "").strip()
    if text:
        escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        statement = statement.where(TaskPackage.name.ilike(f"%{escaped}%", escape="\\"))
    rows = db.scalars(statement.order_by(TaskPackage.is_active.desc(), TaskPackage.name.asc(), TaskPackage.id.asc()).limit(limit)).all()
    return [_label(package) for package in rows]


def task_package_labels(db: Session, user: CurrentUser, internal_ids: set[int]) -> dict[int, TaskPackageLabel]:
    """Name der sichtbaren Aufgabenpakete (gesammelt, eine Abfrage)."""
    if not internal_ids:
        return {}
    rows = db.scalars(select(TaskPackage).where(TaskPackage.id.in_(internal_ids), visible_task_packages(user))).all()
    return {package.id: _label(package) for package in rows}


def label_transactions(db: Session, user: CurrentUser, items: list) -> list:
    """Aufgabenpaket-Name an Buchungen (``FinanceTransactionRead``) ergänzen - nur für Aufgabenpakete,
    die die Person sieht. Unsichtbare behalten nur die ID (Oberfläche: «Aufgabenpaket nicht sichtbar»)."""
    public_ids = {item.task_package_id for item in items if getattr(item, "task_package_id", None) is not None}
    if not public_ids:
        return items
    rows = db.scalars(select(TaskPackage).where(TaskPackage.public_id.in_(public_ids), visible_task_packages(user))).all()
    labels = {package.public_id: _label(package) for package in rows}
    result = []
    for item in items:
        label = labels.get(item.task_package_id) if getattr(item, "task_package_id", None) is not None else None
        if label is None:
            result.append(item)
            continue
        result.append(item.model_copy(update={"task_package_name": label.name}))
    return result
