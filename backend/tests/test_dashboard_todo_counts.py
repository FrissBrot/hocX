"""Dashboard «Meine Pendenzen»: Zähler und Reihenfolge gelten für alle offenen Pendenzen der Person,
nicht nur für die ersten 200 der Liste."""
from __future__ import annotations

from datetime import date, timedelta

from sqlalchemy import select

from app.models import ProtocolTodo, TodoStatus
from app.services import dashboard_service
from tests.factories import make_tenant
from tests.test_dashboard import _account
from app.core.swiss_date import swiss_today


def test_offen_und_ueberfaellig_zaehlen_ueber_200_hinaus(db):
    tenant = make_tenant(db)
    user = _account(db, tenant, "writer")
    open_id = db.scalar(select(TodoStatus.id).where(TodoStatus.code == "open"))
    done_id = db.scalar(select(TodoStatus.id).where(TodoStatus.code == "done"))
    old = swiss_today() - timedelta(days=3)
    for index in range(230):
        db.add(ProtocolTodo(tenant_id=tenant.id, task=f"T{index}", todo_status_id=open_id, assigned_user_id=user.user_id, due_date=old, sort_index=index))
    for index in range(30):
        db.add(ProtocolTodo(tenant_id=tenant.id, task=f"E{index}", todo_status_id=done_id, assigned_user_id=user.user_id, sort_index=index))
    db.flush()
    result = dashboard_service._todos(db, user)
    assert result["open"] == 230
    assert result["overdue"] == 230
