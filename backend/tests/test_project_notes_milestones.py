"""Projektakte: Meilensteine und Notizen (1.19, Migration 2450, Briefs 65/66).

Meilenstein = Markierung an einer Pendenz des Projekts (Schreibrecht an der Pendenz, Projekt offen); Lösen nimmt sie
weg. Notizen: lesen wie das Projekt, schreiben mit Bearbeitungsrecht (projects.manage oder Leitung/Stellvertretung),
löschen eigene (bzw. jede mit projects.manage), nur im offenen Projekt. Audit nur mit IDs.
"""
from __future__ import annotations

from datetime import date, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import projects as routes
from app.core.permissions import P
from app.models.project_entities import ProjectNote
from app.schemas import project as sch
from app.services.data_export import personal
from app.services.event_service import swiss_today
from tests.factories import (
    DEFAULT_TEST_FEATURES,
    make_app_user,
    make_current_user,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)

FEATURES = DEFAULT_TEST_FEATURES | {"projects"}
READ = frozenset({P.PROJECTS_READ.value})
MANAGE = frozenset({P.PROJECTS_READ.value, P.PROJECTS_MANAGE.value})
EDITOR = MANAGE | {P.MEETINGS_READ.value, P.MEETINGS_READ_DRAFTS.value, P.MEETINGS_EDIT.value, P.TODOS_READ_ALL.value}


def _user(tenant_id: int, permissions: frozenset[str], *, user_id: int, level: int | None = 2):
    user = make_current_user(tenant_id, user_id=user_id, permissions=permissions, features=FEATURES, max_classification=level)
    user.mfa_verified = True
    return user


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Meilenstein Verein")
    actor = make_app_user(db, email="ms-leitung@example.com", tenant_id=tenant.id, role_code="writer")
    return tenant, actor


def _create(db, user, **values):
    return routes.create_project(sch.ProjectCreate(**{"title": "Sommerlager", **values}), db=db, user=user)


def _todo(db, tenant_id, task, due: date | None):
    protocol = make_protocol(db, tenant_id, make_template(db, tenant_id, name=f"V {task}").id, protocol_number=f"P-{task}")
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {})
    todo = make_protocol_todo(db, block.id, task=task)
    todo.due_date = due
    db.flush()
    return todo


def _audit(db, tenant_id: int, action: str) -> list[dict]:
    return [row[0] for row in db.execute(text(
        "SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = :a ORDER BY id"), {"t": tenant_id, "a": action}).all()]


def test_milestone_mark_lists_overview_history_and_unlink_clears(db, org):
    tenant, actor = org
    boss = _user(tenant.id, EDITOR, user_id=actor.id)
    project = _create(db, boss, leader_id=actor.public_id)
    today = swiss_today()
    late = _todo(db, tenant.id, "Lagerhaus reservieren", today - timedelta(days=2))
    soon = _todo(db, tenant.id, "Zelte holen", today + timedelta(days=5))
    plain = _todo(db, tenant.id, "Menüplan", None)
    for todo in (late, soon, plain):
        routes.link_project_item(project.id, sch.ProjectLinkRequest(kind="todo", item_id=todo.public_id), db=db, user=boss)
    for todo in (soon, late):
        routes.set_project_milestone(project.id, todo.public_id, sch.ProjectMilestoneUpdate(is_milestone=True), db=db, user=boss)
    # Zweimal dasselbe ändert nichts (kein zweiter Audit-Eintrag)
    routes.set_project_milestone(project.id, late.public_id, sch.ProjectMilestoneUpdate(is_milestone=True), db=db, user=boss)
    assert len(_audit(db, tenant.id, "project.milestone_set")) == 2
    assert "Lagerhaus" not in str(_audit(db, tenant.id, "project.milestone_set"))

    links = routes.list_project_links(project.id, kind="todo", db=db, user=boss)
    assert {item.title: item.milestone for item in links.items} == {"Lagerhaus reservieren": True, "Zelte holen": True, "Menüplan": False}
    overview = routes.project_overview(project.id, db=db, user=boss)
    assert [item.title for item in overview.milestones] == ["Lagerhaus reservieren", "Zelte holen"]
    history = routes.project_history(project.id, db=db, user=boss)
    marked = [entry for entry in history if entry.action == "milestone_set"]
    assert {entry.item_title for entry in marked} == {"Lagerhaus reservieren", "Zelte holen"}

    routes.set_project_milestone(project.id, soon.public_id, sch.ProjectMilestoneUpdate(is_milestone=False), db=db, user=boss)
    assert len(_audit(db, tenant.id, "project.milestone_cleared")) == 1
    routes.unlink_project_item(project.id, "todo", late.public_id, db=db, user=boss)
    db.refresh(late)
    assert late.is_milestone is False and late.project_id is None
    assert routes.project_overview(project.id, db=db, user=boss).milestones == []


def test_milestone_needs_todo_write_right_open_project_and_own_todo(db, org):
    tenant, actor = org
    boss = _user(tenant.id, EDITOR, user_id=actor.id)
    project = _create(db, boss, leader_id=actor.public_id)
    other = _create(db, boss, title="Anderes")
    todo = _todo(db, tenant.id, "Zelte holen", None)
    stray = _todo(db, tenant.id, "Ohne Projekt", None)
    routes.link_project_item(project.id, sch.ProjectLinkRequest(kind="todo", item_id=todo.public_id), db=db, user=boss)
    member = make_app_user(db, email="ms-leser@example.com", tenant_id=tenant.id)
    reader = _user(tenant.id, READ | {P.MEETINGS_READ.value, P.TODOS_READ_ALL.value}, user_id=member.id)
    with pytest.raises(HTTPException) as no_write:
        routes.set_project_milestone(project.id, todo.public_id, sch.ProjectMilestoneUpdate(is_milestone=True), db=db, user=reader)
    assert no_write.value.status_code == 404
    # Pendenz eines anderen Projekts bzw. ohne Projekt: dieselbe 404
    for project_id, item in ((other.id, todo), (project.id, stray)):
        with pytest.raises(HTTPException) as foreign:
            routes.set_project_milestone(project_id, item.public_id, sch.ProjectMilestoneUpdate(is_milestone=True), db=db, user=boss)
        assert foreign.value.status_code == 404
    # Fremder Mandant
    stranger_tenant = make_tenant(db, "Meilenstein Fremd")
    stranger = make_app_user(db, email="ms-fremd@example.com", tenant_id=stranger_tenant.id)
    with pytest.raises(HTTPException) as cross:
        routes.set_project_milestone(project.id, todo.public_id, sch.ProjectMilestoneUpdate(is_milestone=True), db=db,
                                     user=_user(stranger_tenant.id, EDITOR, user_id=stranger.id))
    assert cross.value.status_code == 404
    # Abgeschlossen: eingefroren
    current = routes.get_project(project.id, db=db, user=boss)
    routes.close_project(project.id, sch.ProjectClose(reason=None, lock_version=current.lock_version), db=db, user=boss)
    with pytest.raises(HTTPException) as ended:
        routes.set_project_milestone(project.id, todo.public_id, sch.ProjectMilestoneUpdate(is_milestone=True), db=db, user=boss)
    assert ended.value.status_code == 409 and ended.value.detail["code"] == "project_ended"


def test_notes_rights_order_audit_and_frozen_project(db, org):
    tenant, actor = org
    manager = _user(tenant.id, MANAGE, user_id=actor.id)
    leader_row = make_app_user(db, email="ms-leiterin@example.com", tenant_id=tenant.id)
    project = _create(db, manager, leader_id=leader_row.public_id)
    leader = _user(tenant.id, READ, user_id=leader_row.id)
    reader_row = make_app_user(db, email="ms-mitglied@example.com", tenant_id=tenant.id)
    reader = _user(tenant.id, READ, user_id=reader_row.id)

    first = routes.add_project_note(project.id, sch.ProjectNoteCreate(body="Telefon mit Lagerhaus: frei ab 10. Juli"), db=db, user=leader)
    second = routes.add_project_note(project.id, sch.ProjectNoteCreate(body="  Zweite Notiz\nmit Zeile  "), db=db, user=manager)
    assert second.body == "Zweite Notiz\nmit Zeile" and first.can_delete
    with pytest.raises(HTTPException) as empty:
        routes.add_project_note(project.id, sch.ProjectNoteCreate(body="   "), db=db, user=leader)
    assert empty.value.detail["code"] == "project_required"
    with pytest.raises(HTTPException) as no_right:
        routes.add_project_note(project.id, sch.ProjectNoteCreate(body="Ich auch"), db=db, user=reader)
    assert no_right.value.status_code == 403

    seen = routes.list_project_notes(project.id, db=db, user=reader)
    assert [note.body for note in seen.items] == ["Zweite Notiz\nmit Zeile", "Telefon mit Lagerhaus: frei ab 10. Juli"]
    assert not seen.can_add and not any(note.can_delete for note in seen.items)
    as_leader = routes.list_project_notes(project.id, db=db, user=leader)
    assert as_leader.can_add and [note.can_delete for note in as_leader.items] == [False, True]
    # Fremde Notiz löscht die Leitung nicht, die Verwaltung schon
    with pytest.raises(HTTPException) as foreign_note:
        routes.delete_project_note(project.id, second.id, db=db, user=leader)
    assert foreign_note.value.status_code == 403
    routes.delete_project_note(project.id, second.id, db=db, user=manager)
    added, deleted = _audit(db, tenant.id, "project.note_added"), _audit(db, tenant.id, "project.note_deleted")
    assert len(added) == 2 and len(deleted) == 1 and "Lagerhaus" not in str(added + deleted)

    # Auskunft der Verfasserin: eigene Notizen mit Projekt
    rows = personal.collect(db, leader_row)["project_notes"]
    assert [row["text"] for row in rows] == ["Telefon mit Lagerhaus: frei ab 10. Juli"]
    assert set(personal._SECTIONS["project_notes"]) == set(rows[0])

    current = routes.get_project(project.id, db=db, user=manager)
    routes.close_project(project.id, sch.ProjectClose(reason=None, lock_version=current.lock_version), db=db, user=manager)
    assert not routes.list_project_notes(project.id, db=db, user=manager).can_add
    for call in (
        lambda: routes.add_project_note(project.id, sch.ProjectNoteCreate(body="Nachtrag"), db=db, user=manager),
        lambda: routes.delete_project_note(project.id, first.id, db=db, user=manager),
    ):
        with pytest.raises(HTTPException) as frozen:
            call()
        assert frozen.value.status_code == 409


def test_notes_hidden_with_project_and_foreign_tenant(db, org):
    tenant, actor = org
    manager = _user(tenant.id, MANAGE, user_id=actor.id)
    secret = _create(db, manager, classification=2)
    routes.add_project_note(secret.id, sch.ProjectNoteCreate(body="Vertraulich"), db=db, user=manager)
    member = make_app_user(db, email="ms-intern@example.com", tenant_id=tenant.id)
    internal = _user(tenant.id, READ, user_id=member.id, level=1)
    with pytest.raises(HTTPException) as hidden:
        routes.list_project_notes(secret.id, db=db, user=internal)
    assert hidden.value.status_code == 404
    other = make_tenant(db, "Notizen Fremd")
    stranger = make_app_user(db, email="ms-notiz-fremd@example.com", tenant_id=other.id)
    for call in (
        lambda user: routes.list_project_notes(secret.id, db=db, user=user),
        lambda user: routes.add_project_note(secret.id, sch.ProjectNoteCreate(body="x"), db=db, user=user),
    ):
        with pytest.raises(HTTPException) as cross:
            call(_user(other.id, MANAGE, user_id=stranger.id))
        assert cross.value.status_code == 404
    # Notiz-ID eines anderen Projekts: dieselbe 404
    open_project = _create(db, manager, title="Offen")
    note_id = db.scalar(select(ProjectNote.public_id).where(ProjectNote.tenant_id == tenant.id))
    with pytest.raises(HTTPException) as wrong_project:
        routes.delete_project_note(open_project.id, note_id, db=db, user=manager)
    assert wrong_project.value.status_code == 404


def test_export_carries_notes_with_author_reference(db, org):
    from app.services.tenant_export_service import FORMAT_VERSION, TenantExportService

    tenant, actor = org
    manager = _user(tenant.id, MANAGE, user_id=actor.id)
    project = _create(db, manager)
    routes.add_project_note(project.id, sch.ProjectNoteCreate(body="Für den Export"), db=db, user=manager)
    assert FORMAT_VERSION >= 23
    service = TenantExportService()
    service._user_cache = type("Cache", (), {"reference_for": staticmethod(lambda user_id: f"u{user_id}" if user_id else None)})()
    tables: dict = {}
    service._export_projects(db, tenant.id, tables, include_projects=True)
    note = tables["project_note"][0]
    assert note["body"] == "Für den Export" and note["author_user_id"] == f"u{actor.id}" and "tenant_id" not in note


@pytest.mark.parametrize("role", ["hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker"])
def test_service_roles_cannot_read_project_notes(db, role):
    exists = db.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).scalar()
    if not exists:
        pytest.skip(f"Rolle {role} fehlt in dieser Datenbank")
    assert db.execute(text("SELECT has_table_privilege(:r, 'public.project_note', 'SELECT')"), {"r": role}).scalar() is False
