"""Gruppen zum Zuweisen einer neuen Pendenz (1.15, Paket E, Entscheid E4).

GET /todo-assign-groups liefert Rollen und Kreise mit ihren heutigen Personen - nur so viel, wie die
Person anderswo auch sieht (Rollen: Personen-/Zugangsverwaltung, Kreise: Kreisverwaltung), nur
auswählbare Personen und nie etwas aus einem fremden Mandanten.
"""
from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.routes import todo_assign_groups as routes
from app.core.permissions import P
from app.models import Circle, CircleMember
from app.services import role_service
from tests.factories import make_app_user, make_current_user, make_tenant

BASE = frozenset({P.MEETINGS_READ, P.MEETINGS_EDIT, P.PARTICIPANTS_READ})


def _circle(db, tenant_id: int, name: str, *, users=(), roles=(), archived: bool = False) -> Circle:
    circle = Circle(tenant_id=tenant_id, name=name)
    if archived:
        circle.archived_at = datetime(2026, 1, 1, tzinfo=UTC)
    db.add(circle)
    db.flush()
    for user in users:
        db.add(CircleMember(tenant_id=tenant_id, circle_id=circle.id, kind="user", user_id=user.id))
    for role in roles:
        db.add(CircleMember(tenant_id=tenant_id, circle_id=circle.id, kind="role", role_id=role.id))
    db.flush()
    return circle


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Gruppen-Organisation")
    people = {
        key: make_app_user(db, f"{key}-gruppe@example.com", tenant_id=tenant.id, first_name=key.title(), last_name="Gruppe", role_code=role)
        for key, role in (("kasse", "kassier"), ("kasse2", "kassier"), ("leser", "reader"), ("ehemalig", "kassier"), ("inaktiv", "kassier"))
    }
    people["ehemalig"].left_at = date(2020, 1, 1)
    people["inaktiv"].is_active = False
    db.flush()
    kassier = role_service.system_role(db, tenant.id, "kassier")
    leitung = _circle(db, tenant.id, "Leitung", users=[people["leser"]], roles=[kassier])
    archiv = _circle(db, tenant.id, "Alt", users=[people["leser"]], archived=True)

    other = make_tenant(db, "Fremde Gruppen-Organisation")
    stranger = make_app_user(db, "fremd-gruppe@example.com", tenant_id=other.id, role_code="kassier")
    foreign_circle = _circle(db, other.id, "Fremdkreis", users=[stranger])
    return SimpleNamespace(tenant=tenant, other=other, people=people, kassier=kassier, leitung=leitung, archiv=archiv,
                           stranger=stranger, foreign_circle=foreign_circle)


def _user(org, permissions, *, tenant=None, user_id=None):
    tenant = tenant or org.tenant
    return make_current_user(tenant.id, user_id=user_id or org.people["leser"].id, permissions=frozenset(permissions))


def _groups(db, user):
    return {(group.kind, group.id): set(group.participant_ids) for group in routes.list_todo_assign_groups(db=db, user=user)}


@pytest.mark.parametrize("missing", [P.MEETINGS_EDIT, P.PARTICIPANTS_READ])
def test_needs_create_and_participant_rights(db, org, missing):
    with pytest.raises(HTTPException) as exc:
        routes.list_todo_assign_groups(db=db, user=_user(org, BASE - {missing}))
    assert exc.value.status_code == 403


def test_without_management_rights_no_groups(db, org):
    # Rollen und Kreis-Mitglieder sind Verwaltungswissen: wer nur Pendenzen erstellt, sieht keine
    assert routes.list_todo_assign_groups(db=db, user=_user(org, BASE)) == []


def test_roles_with_selectable_people_for_participant_managers(db, org):
    groups = _groups(db, _user(org, BASE | {P.PARTICIPANTS_MANAGE}))
    assert all(kind == "role" for kind, _ in groups)  # Kreise nur für die Kreisverwaltung
    kassier = groups[("role", org.kassier.public_id)]
    # Ausgetretene und inaktive Personen sind nicht auswählbar und fehlen
    assert kassier == {org.people["kasse"].public_id, org.people["kasse2"].public_id}


def test_circles_resolve_roles_and_skip_archived_for_circle_managers(db, org):
    groups = _groups(db, _user(org, BASE | {P.READING_CIRCLES_MANAGE}))
    assert all(kind == "circle" for kind, _ in groups)  # Rollen nur für Personen-/Zugangsverwaltung
    assert ("circle", org.archiv.public_id) not in groups
    assert groups[("circle", org.leitung.public_id)] == {
        org.people["leser"].public_id, org.people["kasse"].public_id, org.people["kasse2"].public_id,
    }


def test_foreign_tenant_sees_nothing_of_ours(db, org):
    everything = BASE | {P.PARTICIPANTS_MANAGE, P.ACCESS_MANAGE, P.READING_CIRCLES_MANAGE}
    ours = _groups(db, _user(org, everything))
    theirs = _groups(db, _user(org, everything, tenant=org.other, user_id=org.stranger.id))
    our_people = {person.public_id for person in org.people.values()}
    assert ("circle", org.foreign_circle.public_id) not in ours
    assert org.stranger.public_id not in {pid for ids in ours.values() for pid in ids}
    assert ("circle", org.leitung.public_id) not in theirs
    assert ("role", org.kassier.public_id) not in theirs
    assert not our_people & {pid for ids in theirs.values() for pid in ids}
    assert theirs[("circle", org.foreign_circle.public_id)] == {org.stranger.public_id}
