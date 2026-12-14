"""Pendenzen aus nicht abgeschlossenen Protokollen (1.12.2, Entscheid B-5).

- Pendenzen ohne Protokoll sieht man wie bisher direkt.
- Pendenzen aus einem Protokoll sehen Personen ohne «Entwürfe ansehen» erst, wenn das Protokoll
  abgeschlossen ist - auch die eigenen (Liste, «Meine», Einzelzugriff, Kalender-Feed,
  Dashboard-Widget, Document Studio). Wer Entwürfe sehen darf, sieht sie sofort.
- Mails zu Pendenzen aus Protokollen gehen erst beim Abschluss raus (Zuweisung, Bussen,
  Abgabe eingegangen); erneutes Abschliessen erzeugt keine zweite Mail.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import todos as todo_routes
from app.core.security import build_current_user
from app.models import Notification, TodoFine, TodoStatus
from app.notifications import is_deferred
from app.notifications import fines as fine_notifications
from app.notifications import todos as todo_notifications
from app.schemas.protocol import ProtocolTodoCreate, ProtocolUpdate
from app.services.access_service import AccessService
from app.services.calendar_feed_service import visible_todos
from app.services.protocol_service import ProtocolService
from app.services.protocol_todo_service import ProtocolTodoService
from tests.factories import (
    make_app_user,
    make_current_user,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_todo,
    make_template,
    make_tenant,
)


def _status(db, code: str) -> int:
    return db.scalar(select(TodoStatus.id).where(TodoStatus.code == code))


def _protocol_todo(db, tenant, template, *, status: str, task: str, assignee) -> tuple:
    protocol = make_protocol(db, tenant.id, template.id, status=status, protocol_number=f"P-{task}")
    block = make_protocol_element_block(db, make_protocol_element(db, protocol.id).id, {}, element_type_code="todo")
    todo = make_protocol_todo(db, block.id, task=task)
    todo.assigned_participant_id = assignee.id
    db.flush()
    return protocol, todo


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Organisation Pendenzen")
    template = make_template(db, tenant.id)
    reader = make_app_user(db, "leserin@example.com", tenant_id=tenant.id, role_code="reader", first_name="Lea", last_name="Leserin")
    kassier = make_app_user(db, "kasse@example.com", tenant_id=tenant.id, role_code="kassier", first_name="Kai", last_name="Kasse")
    draft, in_draft = _protocol_todo(db, tenant, template, status="durchgeführt", task="Aus Entwurf", assignee=reader)
    closed, in_closed = _protocol_todo(db, tenant, template, status="abgeschlossen", task="Aus Abschluss", assignee=reader)
    standalone = ProtocolTodoService().create_standalone_todo(
        db, tenant.id, ProtocolTodoCreate(task="Ohne Protokoll", assigned_participant_id=reader.public_id, todo_status_id=_status(db, "open")),
    )
    # Fremder Mandant: nie sichtbar
    other = make_tenant(db, "Fremde Organisation")
    _protocol_todo(db, other, make_template(db, other.id), status="abgeschlossen", task="Fremd", assignee=make_app_user(
        db, "fremd@example.com", tenant_id=other.id,
    ))
    db.flush()
    return {
        "tenant": tenant, "reader": reader, "kassier": kassier, "draft": draft, "in_draft": in_draft,
        "closed": closed, "in_closed": in_closed, "standalone": standalone,
    }


def _tasks(items) -> set[str]:
    return {item.task for item in items}


def test_lists_hide_draft_todos_without_read_drafts_even_own(db, org):
    reader = build_current_user(db, org["reader"])
    assert _tasks(todo_routes.list_all_todos(skip=0, limit=100, db=db, user=reader)) == {"Aus Abschluss", "Ohne Protokoll"}
    assert _tasks(todo_routes.list_my_todos(skip=0, limit=100, db=db, user=reader)) == {"Aus Abschluss", "Ohne Protokoll"}
    # Kalender-Feed / CalDAV nutzen dieselben Helfer
    assert _tasks(visible_todos(db, reader, "mine")) == {"Aus Abschluss", "Ohne Protokoll"}
    assert _tasks(visible_todos(db, reader, "all")) == {"Aus Abschluss", "Ohne Protokoll"}

    kassier = build_current_user(db, org["kassier"])
    # Die freie Pendenz gehört Lea (1.14: ohne «Alle Pendenzen sehen» nur eigene/erstellte)
    assert _tasks(todo_routes.list_all_todos(skip=0, limit=100, db=db, user=kassier)) == {"Aus Entwurf", "Aus Abschluss"}


def test_single_access_follows_the_protocol(db, org):
    access = AccessService()
    reader = build_current_user(db, org["reader"])
    with pytest.raises(HTTPException) as caught:
        access.ensure_can_read_todo(db, reader, org["in_draft"].id)
    assert caught.value.status_code == 404
    access.ensure_can_read_todo(db, reader, org["in_closed"].id)
    access.ensure_can_read_todo(db, reader, org["standalone"].id)
    access.ensure_can_read_todo(db, build_current_user(db, org["kassier"]), org["in_draft"].id)
    # Fremder Mandant
    with pytest.raises(HTTPException):
        access.ensure_can_read_todo(db, make_current_user(make_tenant(db, "Dritte").id, role="writer"), org["in_closed"].id)


def test_closing_makes_the_todo_visible(db, org):
    reader = build_current_user(db, org["reader"])
    org["draft"].status = "abgeschlossen"
    db.flush()
    assert "Aus Entwurf" in _tasks(todo_routes.list_my_todos(skip=0, limit=100, db=db, user=reader))


def test_dashboard_widget_uses_the_same_rule(db, org):
    from app.services.dashboard_service import _todos

    data = _todos(db, build_current_user(db, org["reader"]))
    assert {item["task"] for item in data["items"]} == {"Aus Abschluss", "Ohne Protokoll"}


def test_document_studio_todo_rows_hide_draft_todos(db, org):
    from types import SimpleNamespace

    from app.documents.providers.todos import list_tenant_todo_rows

    notes: list[str] = []
    ctx = SimpleNamespace(
        db=db, user=build_current_user(db, org["reader"]), tenant_id=org["tenant"].id, restriction_note=notes.append,
        memo=lambda key, loader: loader(),
    )
    rows = list_tenant_todo_rows(ctx)
    assert {row[0].task for row in rows} == {"Aus Abschluss", "Ohne Protokoll"}
    assert notes == ["todos"]


# ── Mails ─────────────────────────────────────────────────────────────────────


def _pending_kinds(db, subject_id: int) -> list[tuple[str, int]]:
    return [
        (row.kind, row.recipient_id)
        for row in db.scalars(select(Notification).where(Notification.subject_id == subject_id).order_by(Notification.id))
    ]


def _fine(db, todo, participant) -> TodoFine:
    fine = TodoFine(
        tenant_id=todo.tenant_id, protocol_todo_id=todo.id, participant_id=participant.id, participant_name_snapshot="Lea Leserin",
        task_snapshot=todo.task, due_date=date(2026, 11, 1), completed_on=date(2026, 11, 5), days_late=4, amount=Decimal("5.00"),
        status="pending",
    )
    db.add(fine)
    db.flush()
    return fine


def test_mails_only_at_close_and_no_duplicate_after_reopen(db):
    tenant = make_tenant(db, "Organisation Mails")
    template = make_template(db, tenant.id)
    anna = make_app_user(db, "anna-mail@example.com", tenant_id=tenant.id, role_code="reader")
    protocol, todo = _protocol_todo(db, tenant, template, status="geplant", task="Zelt", assignee=anna)
    fine = _fine(db, todo, anna)

    # Busse vor dem Abschluss: keine Mail
    assert fine_notifications.on_todo_fines_frozen(db, [fine]) == 0
    # Aufgabe gilt im Entwurf nicht als freigegeben (gilt auch für «Abgabe eingegangen»)
    assert todo_notifications.released(db, todo) is False
    assert _pending_kinds(db, todo.id) == [] and _pending_kinds(db, fine.id) == []

    service = ProtocolService()
    for status in ("vorbereitet", "durchgeführt"):
        service.update_protocol(db, protocol.id, ProtocolUpdate(status=status), notify_todos=True)
    assert _pending_kinds(db, todo.id) == []
    service.update_protocol(db, protocol.id, ProtocolUpdate(status="abgeschlossen"), notify_todos=True)
    assert _pending_kinds(db, todo.id) == [("todo.assigned", anna.id)]
    assert _pending_kinds(db, fine.id) == [("fine.issued", anna.id)]

    # Wiedereröffnen und erneut abschliessen: keine zweite Mail
    service.update_protocol(db, protocol.id, ProtocolUpdate(status="durchgeführt"), notify_todos=True)
    service.update_protocol(db, protocol.id, ProtocolUpdate(status="abgeschlossen"), notify_todos=True)
    assert _pending_kinds(db, todo.id) == [("todo.assigned", anna.id)]
    assert _pending_kinds(db, fine.id) == [("fine.issued", anna.id)]


def test_fine_mail_waits_while_protocol_is_reopened(db):
    """Bussen-Mail (10 Min. Bündelung bei Pendenzen) einer Aufgabe, deren Protokoll inzwischen wieder
    offen ist: zurückstellen, bis das Protokoll erneut abgeschlossen ist."""
    tenant = make_tenant(db, "Organisation Bussen-Mail")
    template = make_template(db, tenant.id)
    anna = make_app_user(db, "anna-fine@example.com", tenant_id=tenant.id, role_code="reader")
    protocol, todo = _protocol_todo(db, tenant, template, status="geplant", task="Zelt", assignee=anna)
    fine = _fine(db, todo, anna)
    protocols = ProtocolService()
    for status in ("vorbereitet", "durchgeführt", "abgeschlossen"):
        protocols.update_protocol(db, protocol.id, ProtocolUpdate(status=status), notify_todos=True)
    rows = list(db.scalars(select(Notification).where(Notification.subject_id == fine.id)))
    assert len(rows) == 1
    assert fine_notifications.issued_items_for(db, rows, anna.id) != {}
    protocols.update_protocol(db, protocol.id, ProtocolUpdate(status="durchgeführt"))
    waiting = fine_notifications.issued_items_for(db, rows, anna.id)
    assert list(waiting) == [rows[0].id] and is_deferred(waiting[rows[0].id])
    assert "open_total" not in waiting[rows[0].id]
    protocols.update_protocol(db, protocol.id, ProtocolUpdate(status="abgeschlossen"), notify_todos=True)
    assert fine_notifications.issued_items_for(db, rows, anna.id)[rows[0].id].get("type") == "todo"


def test_fines_of_standalone_todos_still_mail_immediately(db):
    tenant = make_tenant(db, "Organisation Sofort")
    anna = make_app_user(db, "anna-sofort@example.com", tenant_id=tenant.id, role_code="reader")
    todo = ProtocolTodoService().create_standalone_todo(
        db, tenant.id, ProtocolTodoCreate(task="Ohne Protokoll", assigned_participant_id=anna.public_id, todo_status_id=_status(db, "open")),
    )
    fine = _fine(db, todo, anna)
    assert fine_notifications.on_todo_fines_frozen(db, [fine]) == 1


def test_tags_and_todo_fines_hide_draft_todos(db, org):
    """Security-Review 1.12.2: Tag-Vorschläge und die Pendenzen-Bussenliste zeigen Pendenzen aus
    nicht abgeschlossenen Protokollen ebenfalls erst nach dem Abschluss."""
    from app.api.routes import todo_fines as todo_fine_routes

    org["in_draft"].tags = ["entwurf-tag"]
    org["in_closed"].tags = ["abschluss-tag"]
    db.flush()
    reader = build_current_user(db, org["reader"])
    assert todo_routes.list_todo_tags(db=db, user=reader) == ["abschluss-tag"]
    assert todo_routes.list_todo_tags(db=db, user=build_current_user(db, org["kassier"])) == ["abschluss-tag", "entwurf-tag"]

    draft_fine = _fine(db, org["in_draft"], org["reader"])
    closed_fine = _fine(db, org["in_closed"], org["reader"])
    listed = {item.id for item in todo_fine_routes._stored_items(db, org["tenant"].id, org["reader"].id, reader)}
    assert closed_fine.public_id in listed and draft_fine.public_id not in listed
    everything = {item.id for item in todo_fine_routes._stored_items(db, org["tenant"].id, None, build_current_user(db, org["kassier"]))}
    assert {closed_fine.public_id, draft_fine.public_id} <= everything
