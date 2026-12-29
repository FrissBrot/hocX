"""Sichtbarkeit von Pendenzen (1.14, Recht «Alle Pendenzen sehen» / todos.read_all) über alle Ausgänge.

Eine Regel (app/services/todo_visibility.py) - geprüft je Person gegen Liste, «Meine Aufgaben»,
Einzelabruf (auch Detail-Route), Tag-Vorschläge, Kalender-Feed/CalDAV, Dashboard, Statistik
(Zahlen), Document Studio (Zeilen, Hinweise, Datenrecht des Exports) und Claude-Connector:

- zugewiesen (Haupt- bzw. Mitverantwortung) -> sichtbar
- selbst erstellt -> sichtbar
- aus einem lesbaren Protokoll -> sichtbar (aus Entwürfen ohne «Entwürfe ansehen» weiterhin nicht)
- automatisch aus einer Abgabe / einem Aufgabenpaket (ohne Ersteller) -> sichtbar für wer Abgaben
  bzw. Aufgabenpakete verwalten darf (Nutzerentscheid 9.12.2026)
- sonst nicht; mit todos.read_all alle des eigenen Mandanten, nie die eines fremden.
"""
from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.api.routes import todos as todo_routes
from app.api.routes.statistics import get_statistics_overview
from app.core.permissions import P
from app.documents.context import BuildContext
from app.documents.permissions import lacking_export_access, may_read_export
from app.models import ProtocolTodoAssignee, SubmissionAssignment, TaskPackage, TaskPackageItem
from app.services.access_service import AccessService
from app.services.calendar_feed_service import visible_todos
from app.services.statistics_common import fetch_todo_rows
from app.services.todo_visibility import TodoReadScope, visible_todo_ids
from tests.factories import (
    make_app_user,
    make_current_user,
    make_list_definition,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)
from app.core.swiss_date import swiss_today

TODAY = swiss_today()
BASE = frozenset({P.MEETINGS_READ, P.TODOS_COMPLETE_OWN})
ALL_IN_TENANT = {"Haupt", "Mit", "Erstellt", "Protokoll", "Entwurf", "Abgabe auto", "Paket auto", "Abgabe von Hand"}


def _standalone(db, tenant_id: int, task: str):
    todo = make_protocol_todo(db, None, task=task, tenant_id=tenant_id)
    todo.tags = [task]
    return todo


def _in_protocol(db, tenant_id: int, template_id: int, task: str, *, status: str):
    protocol = make_protocol(db, tenant_id, template_id, protocol_number=f"P-{task}", protocol_date=TODAY, status=status)
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {}, element_type_code="todo")
    todo = make_protocol_todo(db, block.id, task=task)
    todo.tags = [task]
    return todo


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Organisation Sichtbarkeit")
    template = make_template(db, tenant.id)
    people = {
        key: make_app_user(db, f"{key}-sicht@example.com", tenant_id=tenant.id, first_name=key.title(), last_name="Test")
        for key in ("anna", "ben", "cleo", "dora", "emil", "greta", "admin")
    }
    todos = {}
    todos["Haupt"] = _standalone(db, tenant.id, "Haupt")
    todos["Haupt"].assigned_participant_id = people["anna"].id
    todos["Mit"] = _standalone(db, tenant.id, "Mit")
    db.add(ProtocolTodoAssignee(protocol_todo_id=todos["Mit"].id, participant_id=people["ben"].id, sort_index=0))
    todos["Erstellt"] = _standalone(db, tenant.id, "Erstellt")
    todos["Erstellt"].created_by = people["cleo"].id
    todos["Protokoll"] = _in_protocol(db, tenant.id, template.id, "Protokoll", status="abgeschlossen")
    todos["Entwurf"] = _in_protocol(db, tenant.id, template.id, "Entwurf", status="durchgeführt")
    todos["Entwurf"].assigned_participant_id = people["anna"].id

    list_definition = make_list_definition(db, tenant.id, name="Berichte")
    assignment = SubmissionAssignment(tenant_id=tenant.id, title="Berichte", public_slug="berichte-sicht", source_type="list",
                                      list_definition_id=list_definition.id)
    package = TaskPackage(tenant_id=tenant.id, name="Lager")
    db.add_all([assignment, package])
    db.flush()
    item = TaskPackageItem(task_package_id=package.id, task="Lagerplatz", tags=[], responsible_json=[], recurrence_json={"type": "once"},
                           due_rule_json={"type": "fixed", "month": 3, "day": 31})
    db.add(item)
    db.flush()
    todos["Abgabe auto"] = _standalone(db, tenant.id, "Abgabe auto")
    todos["Abgabe auto"].submission_assignment_id = assignment.id
    todos["Paket auto"] = _standalone(db, tenant.id, "Paket auto")
    todos["Paket auto"].task_package_item_id = item.id
    # Von Hand erstellt und mit einer Abgabe verknüpft: gehört der Erstellerin, nicht der Abgabe-Verwaltung
    todos["Abgabe von Hand"] = _standalone(db, tenant.id, "Abgabe von Hand")
    todos["Abgabe von Hand"].submission_assignment_id = assignment.id
    todos["Abgabe von Hand"].created_by = people["cleo"].id

    other = make_tenant(db, "Fremde Organisation Sichtbarkeit")
    foreign_user = make_app_user(db, "fremd-sicht@example.com", tenant_id=other.id)
    todos["Fremd"] = _standalone(db, other.id, "Fremd")
    todos["Fremd"].assigned_participant_id = foreign_user.id
    db.flush()

    def user(key, extra=frozenset()):
        return make_current_user(tenant.id, user_id=people[key].id, permissions=BASE | frozenset(extra))

    users = {
        "anna": user("anna"),
        "ben": user("ben"),
        "cleo": user("cleo"),
        "dora": user("dora"),
        "emil": user("emil", {P.SUBMISSIONS_MANAGE, P.SUBMISSIONS_READ}),
        "greta": user("greta", {P.TEMPLATES_MANAGE, P.TEMPLATES_EDIT}),
        "admin": user("admin", {P.TODOS_READ_ALL, P.MEETINGS_READ_DRAFTS}),
        "fremd": make_current_user(other.id, user_id=foreign_user.id, permissions=BASE | {P.TODOS_READ_ALL, P.MEETINGS_READ_DRAFTS}),
    }
    return SimpleNamespace(tenant=tenant, other=other, people=people, todos=todos, users=users)


EXPECTED = {
    "anna": {"Haupt", "Protokoll"},  # Entwurf trotz Zuweisung nicht (1.12.2, B-5)
    "ben": {"Mit", "Protokoll"},
    "cleo": {"Erstellt", "Abgabe von Hand", "Protokoll"},
    "dora": {"Protokoll"},
    "emil": {"Abgabe auto", "Protokoll"},
    "greta": {"Paket auto", "Protokoll"},
    "admin": ALL_IN_TENANT,
    "fremd": {"Fremd"},
}


def _tasks(items) -> set[str]:
    return {item.task for item in items}


@pytest.mark.parametrize("person", sorted(EXPECTED))
def test_list_single_tags_calendar_follow_one_rule(db, org, person):
    user = org.users[person]
    expected = EXPECTED[person]
    access = AccessService()

    assert _tasks(todo_routes.list_all_todos(skip=0, limit=500, db=db, user=user)) == expected
    assert set(todo_routes.list_todo_tags(db=db, user=user)) == expected
    assert _tasks(visible_todos(db, user, "all")) == expected
    assert {task for task, todo in org.todos.items() if access.can_read_todo(db, user, todo.id)} == expected
    scope = access.todo_read_scope(db, user)
    assert visible_todo_ids(db, scope, [todo.id for todo in org.todos.values()]) == {org.todos[task].id for task in expected}
    for task, todo in org.todos.items():
        if task in expected:
            todo_routes.get_todo_details(todo_id=todo.public_id, db=db, user=user)
        else:
            # Einzelabruf und Detail: 404 wie unbekannt (kein Existenz-Orakel)
            with pytest.raises(HTTPException) as caught:
                access.ensure_can_read_todo(db, user, todo.id)
            assert caught.value.status_code == 404
            with pytest.raises(HTTPException) as caught:
                todo_routes.get_todo_details(todo_id=todo.public_id, db=db, user=user)
            assert caught.value.status_code == 404


def test_my_todos_and_dashboard_only_assigned(db, org):
    from app.services.dashboard_service import _todos

    assert _tasks(todo_routes.list_my_todos(skip=0, limit=100, db=db, user=org.users["anna"])) == {"Haupt"}
    assert _tasks(todo_routes.list_my_todos(skip=0, limit=100, db=db, user=org.users["ben"])) == {"Mit"}
    assert _tasks(visible_todos(db, org.users["ben"], "mine")) == {"Mit"}
    # Erstellen allein macht eine Pendenz nicht zur eigenen
    assert _tasks(todo_routes.list_my_todos(skip=0, limit=100, db=db, user=org.users["cleo"])) == set()
    assert {item["task"] for item in _todos(db, org.users["anna"])["items"]} == {"Haupt"}


@pytest.mark.parametrize("person", sorted(EXPECTED))
def test_counts_and_statistics_never_include_hidden_todos(db, org, person):
    user = org.users[person]
    scope = AccessService().todo_read_scope(db, user)
    tenant_id = user.current_tenant_id
    assert len(fetch_todo_rows(db, tenant_id, todo_scope=scope)) == len(EXPECTED[person])
    overview = get_statistics_overview(year=TODAY.year, db=db, user=user)
    assert overview.todos.total == len(EXPECTED[person])


def test_statistics_cache_is_per_person_without_read_all(db, org, monkeypatch):
    import app.api.routes.statistics as statistics_route

    class FakeRedis:
        def __init__(self):
            self.values = {}

        def get(self, key):
            return self.values.get(key)

        def set(self, key, value, ex=None):
            self.values[key] = value

    fake = FakeRedis()
    monkeypatch.setattr(statistics_route, "get_redis_sync", lambda: fake)
    anna = get_statistics_overview(cached=True, year=TODAY.year, db=db, user=org.users["anna"])
    ben = get_statistics_overview(cached=True, year=TODAY.year, db=db, user=org.users["ben"])
    assert anna.todos.total == ben.todos.total == 2
    assert len(fake.values) == 2  # gleiche Rechte, aber je Person ein eigener Eintrag


@pytest.mark.parametrize("person", sorted(EXPECTED))
def test_document_studio_rows_notes_and_export_access(db, org, person):
    from app.documents.providers import todos as todo_provider
    from app.documents.catalog import TodoTableParams

    user = org.users[person]
    ctx = BuildContext(db=db, tenant_id=user.current_tenant_id, language="de", user=user, today=TODAY)
    rows = todo_provider.list_tenant_todo_rows(ctx)
    assert {row.ProtocolTodo.task for row in rows} == EXPECTED[person]
    hidden = todo_provider.hidden_todo_count(ctx, TodoTableParams(status="all"), len(rows))
    # Gezählt werden nur Pendenzen aus nicht lesbaren Protokollen (hier: der Entwurf); verborgene
    # Pendenzen ohne Protokoll nennt nur der allgemeine Hinweis (keine Zahl je Filter)
    assert hidden == (0 if person in ("admin", "fremd") else 1)
    total = len(ALL_IN_TENANT) if person != "fremd" else 1
    assert ("todos" in ctx.restrictions) is (len(EXPECTED[person]) < total)
    todo_provider.mark_todo_rows_used(ctx, rows)
    standalone = any(row.ProtocolTodo.protocol_element_block_id is None for row in rows)
    assert ("todos" in ctx.used_access) is standalone


def test_export_with_standalone_todos_needs_read_all(db, org):
    """Ein fertiges PDF mit Pendenzen ohne Protokoll (Datenrecht «todos») liest nur, wer alle
    Pendenzen sieht - sonst sähe man über das PDF eines Admins fremde Pendenzen."""
    options = {"access": ["todos"], "access_version": 2}
    assert "todos" in lacking_export_access(org.users["anna"])
    assert not may_read_export(org.users["anna"], options)
    assert "todos" not in lacking_export_access(org.users["admin"])
    assert may_read_export(org.users["admin"], options)


def test_claude_connector_uses_the_same_rule(db, org):
    from app.claude_access.sources import todos as claude_todos

    def principal(user):
        config = SimpleNamespace(todos=SimpleNamespace(has_release=lambda: True, only_mine=False, only_open=False, tags_any=[]))
        from app.services.content_access import clearance_for

        # Werkzeug-Kontext (1.17, T0): Quellen lesen die Filter über filters(bereich)
        return SimpleNamespace(config=config, filters=lambda area: getattr(config, area, None), user=user,
                               tenant_id=user.current_tenant_id, area_denial=lambda area: None,
                               clearance=clearance_for(user, "connector"))

    for person in ("anna", "cleo", "emil", "admin"):
        rows = claude_todos.list_todos(db, principal(org.users[person]), claude_todos.ListArgs(), offset=0, limit=100)
        # Über Claude nie Entwürfe, sonst dieselbe Regel
        assert {row.ProtocolTodo.task for row in rows} == EXPECTED[person] - {"Entwurf"}
        assert claude_todos.count(db, principal(org.users[person])) == len(EXPECTED[person] - {"Entwurf"})


def test_whole_tenant_scope_never_crosses_tenants(db, org):
    scope = TodoReadScope.whole_tenant(org.tenant.id)
    assert org.todos["Fremd"].id not in visible_todo_ids(db, scope, [todo.id for todo in org.todos.values()])
    assert TodoReadScope(tenant_id=None, user_id=1, protocol_mode="all", read_all=True).clause() is not None
    assert visible_todo_ids(db, TodoReadScope(tenant_id=None, user_id=1, protocol_mode="all", read_all=True), [org.todos["Haupt"].id]) == set()


def test_write_stays_stricter_than_read(db, org):
    """Wer eine Pendenz nicht sieht, kann sie auch nicht ändern - und Sehen allein erlaubt kein
    Bearbeiten (meetings.edit bzw. todos.complete_own für eigene)."""
    from app.services import todo_status_service

    cleo = org.users["cleo"]
    assert not todo_status_service.may_change_status(db, cleo, org.todos["Haupt"])  # nicht sichtbar
    assert not todo_status_service.may_change_status(db, cleo, org.todos["Erstellt"])  # sichtbar, aber nicht eigene
    assert todo_status_service.may_change_status(db, org.users["anna"], org.todos["Haupt"])
    writer = make_current_user(org.tenant.id, user_id=org.people["dora"].id, permissions=BASE | {P.MEETINGS_EDIT, P.MEETINGS_READ_DRAFTS})
    assert not todo_status_service.may_change_status(db, writer, org.todos["Haupt"])


def test_fines_list_masks_task_of_hidden_todos(db, org):
    """Die Bussenliste (reports.personal) zeigt Bussen weiter - die Kasse muss sie einkassieren -,
    aber Aufgabe und Pendenz-ID nur, wenn die Person die Pendenz sieht."""
    from decimal import Decimal

    from app.api.routes import todo_fines as todo_fine_routes
    from app.models import TodoFine

    todo = org.todos["Haupt"]
    fine = TodoFine(
        tenant_id=org.tenant.id, protocol_todo_id=todo.id, participant_id=org.people["anna"].id, participant_name_snapshot="Anna Test",
        task_snapshot=todo.task, due_date=date(2026, 11, 1), completed_on=date(2026, 11, 5), days_late=4, amount=Decimal("5.00"),
        status="pending",
    )
    db.add(fine)
    db.flush()
    kasse = make_current_user(org.tenant.id, user_id=org.people["dora"].id, permissions=BASE | {P.REPORTS_PERSONAL, P.FINES_MANAGE, P.FINANCES_READ})
    [masked] = [item for item in todo_fine_routes._stored_items(db, org.tenant.id, None, kasse) if item.id == fine.public_id]
    assert masked.task == todo_fine_routes.HIDDEN_TASK and masked.todo_id is None
    [own] = [item for item in todo_fine_routes._stored_items(db, org.tenant.id, None, org.users["anna"]) if item.id == fine.public_id]
    assert own.task == "Haupt" and own.todo_id == todo.public_id
