"""Kalender-Abo (Kanal ``feed``, harte Grenze «intern»): Pendenzen aus einem vertraulichen
Abgabe-Auftrag fehlen im Abo - wie Pendenzen aus vertraulichen Protokollen (todo_levels)."""

import uuid
from datetime import date, timedelta

from sqlalchemy import select

from app.models.entities import ProtocolTodo, SubmissionAssignment, TodoStatus
from app.services import calendar_feed_service
from app.services.content_access import CONFIDENTIAL
from tests.factories import make_current_user, make_tenant
from app.core.swiss_date import swiss_today


def _assignment(db, tenant_id: int, level: int | None) -> SubmissionAssignment:
    row = SubmissionAssignment(tenant_id=tenant_id, title="Abgabe", public_slug=f"s-{uuid.uuid4().hex[:10]}", source_type="events", tag_filter="t")
    if level is not None:
        row.classification = level
    db.add(row)
    db.flush()
    return row


def _todo(db, tenant_id: int, task: str, assignment: SubmissionAssignment) -> ProtocolTodo:
    todo = ProtocolTodo(
        tenant_id=tenant_id, task=task, todo_status_id=db.scalar(select(TodoStatus.id).where(TodoStatus.code == "open")),
        due_date=swiss_today() + timedelta(days=2), submission_assignment_id=assignment.id, sort_index=0,
    )
    db.add(todo)
    db.flush()
    return todo


def test_feed_hides_todos_of_confidential_submission_assignment(db):
    tenant = make_tenant(db)
    open_todo = _todo(db, tenant.id, "Interne Abgabe-Aufgabe", _assignment(db, tenant.id, None))
    secret = _todo(db, tenant.id, "Vertrauliche Abgabe-Aufgabe", _assignment(db, tenant.id, CONFIDENTIAL))
    user = make_current_user(tenant.id, role="admin", max_classification=CONFIDENTIAL)

    tasks = [todo.task for todo in calendar_feed_service.visible_todos(db, user, "all")]

    assert open_todo.task in tasks
    assert secret.task not in tasks
