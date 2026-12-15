"""Gruppen zum Zuweisen einer neuen Pendenz (hocX 1.15, Paket E «Neue Pendenz», Entscheid E4).

Gruppen sind Rollen (``tenant_role``/``user_role``) und Kreise (``circle``/``circle_member``, K2).
Wer eine Gruppe wählt, bekommt ihre heutigen Personen einmalig als einzelne Zuständige - es gibt
keine Verknüpfung und keine spätere Nachführung.

Sichtbarkeit (nie mehr als anderswo):
- Rollen mit Personen nur, wer Rollen von Personen auch in der Personenliste sieht
  (``participants.manage`` oder ``access.manage``, wie ``routes/participants.py::_overview_reads``).
- Kreise mit Personen nur, wer Kreise verwaltet (``reading_circles.manage``) - in
  ``GET /reading-circles`` sehen alle anderen nur Namen ohne Mitglieder (K2).
- Kreise mit Quelle aus einer Liste (1.16, L1, Entscheid 7) zusätzlich für alle, die die Liste ohnehin
  sehen (``meetings.edit``): ihre Personen stehen dort schon. Übrige Kreise bleiben beim Kreis-Recht.
  Kreise aus einer vertraulichen Liste (1.18, P5) gibt es auf diesem Weg nicht - nur mit Kreis-Recht.
- Archivierte und eingefrorene Kreise (L2) sind nicht wählbar und fehlen hier.
- Alles nur im eigenen Mandanten (Filter auf ``tenant_id`` an jeder Tabelle, zusätzlich RLS);
  geliefert werden nur auswählbare Personen (aktiv, nicht ausgetreten).
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models import Circle, CircleMember, ListDefinition, Participant, TenantRole, UserRole
from app.models.entities import CircleSource
from app.services import content_access
from app.schemas.todo_assign_group import TodoAssignGroup
from app.services.todo_fine_service import today

# Reihenfolge der Standardrollen in der Auswahl (danach eigene Rollen nach Name)
_SYSTEM_ORDER = {"admin": 0, "president": 1, "writer": 2, "kassier": 3, "reader": 4}


def may_see_roles(user: CurrentUser) -> bool:
    return user.can(P.PARTICIPANTS_MANAGE) or user.can(P.ACCESS_MANAGE)


def may_see_circles(user: CurrentUser) -> bool:
    return user.can(P.READING_CIRCLES_MANAGE)


def may_see_list_circles(user: CurrentUser) -> bool:
    """Kreise aus Listen: wer die Listen sieht (meetings.edit), kennt deren Personen schon."""
    return user.can(P.MEETINGS_EDIT)


def _selectable_people(db: Session, tenant_id: int, ids: Iterable[int]) -> dict[int, object]:
    """Interne ID -> public_id der auswählbaren Personen (eigener Mandant, aktiv, nicht ausgetreten)."""
    wanted = set(ids)
    if not wanted:
        return {}
    rows = db.execute(
        select(Participant.id, Participant.public_id).where(
            Participant.tenant_id == tenant_id,
            Participant.id.in_(wanted),
            Participant.is_active.is_(True),
            or_(Participant.left_at.is_(None), Participant.left_at >= today()),
        )
    ).all()
    return {row.id: row.public_id for row in rows}


def _role_members(db: Session, tenant_id: int, role_ids: Iterable[int]) -> dict[int, list[int]]:
    ids = list(set(role_ids))
    members: dict[int, list[int]] = defaultdict(list)
    if not ids:
        return members
    rows = db.execute(
        select(UserRole.role_id, UserRole.user_id)
        .where(UserRole.tenant_id == tenant_id, UserRole.role_id.in_(ids))
        .order_by(UserRole.user_id)
    ).all()
    for row in rows:
        members[row.role_id].append(row.user_id)
    return members


def list_groups(db: Session, user: CurrentUser) -> list[TodoAssignGroup]:
    tenant_id = user.current_tenant_id
    show_roles, show_circles = may_see_roles(user), may_see_circles(user)
    show_list_circles = show_circles or may_see_list_circles(user)
    if not show_roles and not show_list_circles:
        return []

    roles: list[TenantRole] = []
    if show_roles:
        roles = list(db.scalars(select(TenantRole).where(TenantRole.tenant_id == tenant_id)))
        roles.sort(key=lambda role: (_SYSTEM_ORDER.get(role.system_key or "", 99), (role.name or "").lower(), role.id))

    circles: list[Circle] = []
    circle_members: list[CircleMember] = []
    if show_list_circles:
        statement = select(Circle).where(Circle.tenant_id == tenant_id, Circle.archived_at.is_(None), Circle.frozen_from_id.is_(None))
        if not show_circles:
            # Nur Kreise mit Quelle - und davon nur die abgeleiteten Personen (unten)
            statement = statement.where(Circle.source_id.is_not(None))
            # 1.18, P5: Kreise aus vertraulichen Listen nur mit Kreis-Recht (Pendenzen-Gruppen sind als
            # Quelle gesperrt; Kreise aus Matrizen haben keine Liste und bleiben)
            confidential_source = (
                select(CircleSource.id)
                .join(ListDefinition, ListDefinition.id == CircleSource.list_definition_id)
                .where(CircleSource.id == Circle.source_id, content_access.effective_level_expr(ListDefinition) > content_access.INTERNAL)
                .exists()
            )
            statement = statement.where(~confidential_source)
        circles = list(db.scalars(statement.order_by(Circle.name, Circle.id)))
        if circles:
            member_statement = select(CircleMember).where(CircleMember.tenant_id == tenant_id, CircleMember.circle_id.in_([c.id for c in circles]))
            if not show_circles:
                # Von Hand gesetzte Mitglieder und Rollen eines Kreises sieht weiter nur das Kreis-Recht
                member_statement = member_statement.where(CircleMember.source_id.is_not(None))
            circle_members = list(db.scalars(member_statement))

    # Personen der Rollen (auch der Rollen, die nur als Kreis-Mitglied vorkommen)
    role_ids = {role.id for role in roles} | {m.role_id for m in circle_members if m.role_id is not None}
    by_role = _role_members(db, tenant_id, role_ids)

    by_circle: dict[int, list[int]] = defaultdict(list)
    for member in circle_members:
        if member.user_id is not None:
            by_circle[member.circle_id].append(member.user_id)
        elif member.role_id is not None:
            by_circle[member.circle_id].extend(by_role.get(member.role_id, []))

    all_ids = {uid for ids in by_role.values() for uid in ids} | {uid for ids in by_circle.values() for uid in ids}
    people = _selectable_people(db, tenant_id, all_ids)

    def public_ids(internal: Iterable[int]) -> list:
        return [people[uid] for uid in dict.fromkeys(internal) if uid in people]

    groups: list[TodoAssignGroup] = []
    for role in roles:
        ids = public_ids(by_role.get(role.id, []))
        if ids:
            groups.append(TodoAssignGroup(kind="role", id=role.public_id, name=role.name, system_key=role.system_key, participant_ids=ids))
    for circle in circles:
        ids = public_ids(by_circle.get(circle.id, []))
        if ids:
            groups.append(TodoAssignGroup(kind="circle", id=circle.public_id, name=circle.name, participant_ids=ids,
                                          from_list=circle.source_id is not None))
    return groups
