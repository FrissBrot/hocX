"""Projektleitung bearbeitet ihr Projekt ohne ``projects.manage`` (Entscheid 22.12.2026, 1.19).

Ressourcenregel ``project_service.can_edit``: mit ``projects.read`` darf die Leitung bzw. Stellvertretung
Felder, Status, Abschluss/Abbruch/Wiederöffnen und Verknüpfungen ihres Projekts ändern - nicht löschen,
nicht archivieren, Leitung/Stellvertretung nicht ändern, keine Projektarten verwalten. Fremde Leitung
und fremde Mandanten nicht.

Nur erfundene Testdaten. Läuft in der äusseren Testtransaktion (conftest.db).
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.routes import projects as routes
from app.core.permissions import P
from app.schemas import project as sch
from app.services import project_service as svc
from tests.factories import DEFAULT_TEST_FEATURES, make_app_user, make_current_user, make_event, make_tenant

FEATURES = DEFAULT_TEST_FEATURES | {"projects"}
READ = frozenset({P.PROJECTS_READ.value})
MANAGE = frozenset({P.PROJECTS_READ.value, P.PROJECTS_MANAGE.value})


def _user(tenant_id: int, permissions: frozenset[str], *, user_id: int, features=FEATURES):
    user = make_current_user(tenant_id, user_id=user_id, permissions=permissions, features=features)
    user.mfa_verified = True
    return user


@pytest.fixture
def setup(db):
    tenant = make_tenant(db, "Leitung Verein")
    admin_row = make_app_user(db, email="lead-admin@example.com", tenant_id=tenant.id, role_code="writer")
    leader_row = make_app_user(db, email="lead-leitung@example.com", tenant_id=tenant.id, role_code="reader")
    deputy_row = make_app_user(db, email="lead-stv@example.com", tenant_id=tenant.id, role_code="reader")
    other_row = make_app_user(db, email="lead-andere@example.com", tenant_id=tenant.id, role_code="reader")
    manager = _user(tenant.id, MANAGE, user_id=admin_row.id)
    created = routes.create_project(
        sch.ProjectCreate(title="Herbstlager", leader_id=leader_row.public_id, deputy_id=deputy_row.public_id), db=db, user=manager,
    )
    return {
        "tenant": tenant, "manager": manager, "project": created, "rows": (admin_row, leader_row, deputy_row, other_row),
        "leader": _user(tenant.id, READ, user_id=leader_row.id),
        "deputy": _user(tenant.id, READ, user_id=deputy_row.id),
        "other": _user(tenant.id, READ, user_id=other_row.id),
    }


def _status(call) -> int:
    with pytest.raises(HTTPException) as exc:
        call()
    return exc.value.status_code


def test_leader_and_deputy_edit_fields_and_status(db, setup):
    project, leader, deputy = setup["project"], setup["leader"], setup["deputy"]
    read = routes.get_project(project.id, db=db, user=leader)
    assert read.can_edit is True and read.can_manage is False
    updated = routes.update_project(project.id, sch.ProjectUpdate(location="Kandersteg", lock_version=read.lock_version), db=db, user=leader)
    assert updated.location == "Kandersteg"
    active = routes.set_project_status(project.id, sch.ProjectStatusUpdate(status="active", lock_version=updated.lock_version),
                                       db=db, user=deputy)
    assert active.status == "active"
    closed = routes.close_project(project.id, sch.ProjectClose(lock_version=active.lock_version), db=db, user=leader)
    assert closed.status == "closed"
    reopened = routes.reopen_project(project.id, sch.ProjectReopen(reason="Nachtrag", lock_version=closed.lock_version), db=db, user=deputy)
    cancelled = routes.cancel_project(project.id, sch.ProjectClose(reason="Abgesagt", lock_version=reopened.lock_version), db=db, user=leader)
    assert cancelled.status == "cancelled"


def test_leader_may_resend_unchanged_lead_but_not_change_it(db, setup):
    project, leader = setup["project"], setup["leader"]
    _admin, leader_row, deputy_row, other_row = setup["rows"]
    # Formular schickt die bestehende Leitung mit: erlaubt
    same = routes.update_project(project.id, sch.ProjectUpdate(title="Herbstlager 2027", leader_id=leader_row.public_id,
                                                              deputy_id=deputy_row.public_id, lock_version=1), db=db, user=leader)
    assert same.title == "Herbstlager 2027"
    for change in ({"leader_id": other_row.public_id}, {"deputy_id": other_row.public_id}, {"deputy_id": None}):
        with pytest.raises(HTTPException) as exc:
            routes.update_project(project.id, sch.ProjectUpdate(**change, lock_version=same.lock_version), db=db, user=leader)
        assert exc.value.status_code == 403 and exc.value.detail["code"] == "project_lead_change_requires_manage"
    current = routes.get_project(project.id, db=db, user=leader)
    assert current.leader.id == leader_row.public_id and current.deputy.id == deputy_row.public_id


def test_leader_may_not_delete_archive_or_manage_types(db, setup):
    project, leader, manager = setup["project"], setup["leader"], setup["manager"]
    assert _status(lambda: routes.delete_project(project.id, db=db, user=leader)) == 403
    closed = routes.close_project(project.id, sch.ProjectClose(lock_version=1), db=db, user=leader)
    assert _status(lambda: routes.archive_project(project.id, db=db, user=leader)) == 403
    routes.archive_project(project.id, db=db, user=manager)
    assert _status(lambda: routes.restore_project(project.id, db=db, user=leader)) == 403
    assert _status(lambda: routes.create_project(sch.ProjectCreate(title="Neu"), db=db, user=leader)) == 403
    own_type = routes.list_project_types(include_archived=False, db=db, user=leader)[0]
    assert _status(lambda: routes.update_project_type(own_type.id, sch.ProjectTypeUpdate(name="x", lock_version=1), db=db, user=leader)) == 403
    assert _status(lambda: routes.delete_project_type(own_type.id, db=db, user=leader)) == 403
    assert closed.status == "closed"


def test_other_reader_and_former_leader_may_not_edit(db, setup):
    project, other, manager = setup["project"], setup["other"], setup["manager"]
    read = routes.get_project(project.id, db=db, user=other)  # Projekt ohne Kreis: sichtbar
    assert read.can_edit is False
    calls = [
        lambda: routes.update_project(project.id, sch.ProjectUpdate(title="Fremd", lock_version=1), db=db, user=other),
        lambda: routes.set_project_status(project.id, sch.ProjectStatusUpdate(status="active", lock_version=1), db=db, user=other),
        lambda: routes.close_project(project.id, sch.ProjectClose(lock_version=1), db=db, user=other),
        lambda: routes.cancel_project(project.id, sch.ProjectClose(reason="x", lock_version=1), db=db, user=other),
    ]
    for call in calls:
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 403 and exc.value.detail["code"] == "project_forbidden"
    # Leitung gewechselt: die frühere Leitung darf nicht mehr
    _admin, _leader_row, _deputy_row, other_row = setup["rows"]
    moved = routes.update_project(project.id, sch.ProjectUpdate(leader_id=other_row.public_id, lock_version=1), db=db, user=manager)
    assert _status(lambda: routes.update_project(project.id, sch.ProjectUpdate(title="Alt", lock_version=moved.lock_version),
                                                 db=db, user=setup["leader"])) == 403
    assert routes.update_project(project.id, sch.ProjectUpdate(title="Neu", lock_version=moved.lock_version), db=db, user=other).title == "Neu"


def test_without_read_right_or_feature_the_leader_may_not_edit(db, setup):
    project = setup["project"]
    _admin, leader_row, _deputy, _other = setup["rows"]
    no_right = _user(setup["tenant"].id, frozenset(), user_id=leader_row.id)
    assert _status(lambda: routes.update_project(project.id, sch.ProjectUpdate(title="x", lock_version=1), db=db, user=no_right)) == 403
    no_feature = _user(setup["tenant"].id, READ, user_id=leader_row.id, features=DEFAULT_TEST_FEATURES)
    assert _status(lambda: routes.update_project(project.id, sch.ProjectUpdate(title="x", lock_version=1), db=db, user=no_feature)) == 403


def test_leader_of_foreign_tenant_project_gets_404(db, setup):
    """Gleiche Person-ID in einem fremden Mandanten: Projekt bleibt unsichtbar, Schreiben 404 (kein Orakel)."""
    project = setup["project"]
    _admin, leader_row, _deputy, _other = setup["rows"]
    other_tenant = make_tenant(db, "Leitung Fremd")
    foreign = _user(other_tenant.id, READ, user_id=leader_row.id)
    calls = [
        lambda: routes.get_project(project.id, db=db, user=foreign),
        lambda: routes.update_project(project.id, sch.ProjectUpdate(title="Gekapert", lock_version=1), db=db, user=foreign),
        lambda: routes.set_project_status(project.id, sch.ProjectStatusUpdate(status="active", lock_version=1), db=db, user=foreign),
        lambda: routes.close_project(project.id, sch.ProjectClose(lock_version=1), db=db, user=foreign),
        lambda: routes.reopen_project(project.id, sch.ProjectReopen(reason="x", lock_version=1), db=db, user=foreign),
    ]
    for call in calls:
        assert _status(call) == 404
    # Ressourcenregel selbst: fremder Mandant nie
    row = svc.get_visible(db, setup["leader"], project.id)
    assert svc.can_edit(setup["leader"], row) is True
    assert svc.can_edit(foreign, row) is False


def test_leader_links_items_with_write_right_on_item(db, setup):
    project, tenant = setup["project"], setup["tenant"]
    _admin, leader_row, _deputy, _other = setup["rows"]
    leader = _user(tenant.id, READ | {P.MEETINGS_READ.value, P.MEETINGS_EDIT.value}, user_id=leader_row.id)
    event = make_event(db, tenant.id, title="Vorweekend")
    routes.link_project_item(project.id, sch.ProjectLinkRequest(kind="event", item_id=event.public_id), db=db, user=leader)
    db.refresh(event)
    assert event.project_id is not None


def test_leader_may_not_change_type_circle_or_lower_classification(db, setup):
    """Security-Review: Art (Zeitfreigabe), Kreis (Sichtbarkeit) und tiefere Stufe nur mit projects.manage."""
    from app.models import Circle

    project, leader, tenant = setup["project"], setup["leader"], setup["tenant"]
    types = routes.list_project_types(include_archived=False, db=db, user=leader)
    other_type = next(row for row in types if row.id != project.type.id)
    circle = Circle(tenant_id=tenant.id, name="Lagerleitung")
    db.add(circle)
    db.flush()
    for change in ({"type_id": other_type.id}, {"circle_id": circle.public_id}, {"classification": 0}):
        with pytest.raises(HTTPException) as exc:
            routes.update_project(project.id, sch.ProjectUpdate(**change, lock_version=1), db=db, user=leader)
        assert exc.value.status_code == 403, change
    # Unverändert mitgeschickt und Stufe erhöhen: erlaubt
    same = routes.update_project(project.id, sch.ProjectUpdate(type_id=project.type.id, circle_id=None, classification=1,
                                                              lock_version=1), db=db, user=leader)
    assert same.type.id == project.type.id and same.circle_id is None
    # Verwaltung darf
    moved = routes.update_project(project.id, sch.ProjectUpdate(type_id=other_type.id, lock_version=same.lock_version), db=db,
                                  user=setup["manager"])
    assert moved.type.id == other_type.id
