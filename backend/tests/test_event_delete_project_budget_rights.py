"""Termin löschen (meetings.edit) löscht per Kaskade das Projekt-/Lagerbudget des Termins
(project_budget.event_id ON DELETE CASCADE). Das ist Löschen von Finanzdaten: wer die Kasse nicht
verwalten darf (eigene Rolle mit meetings.edit ohne finances.manage), darf sie nicht über den
Termin mitlöschen - analog zu Abgabe-Einreichungen (test_event_delete_submission_rights.py)."""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.api.routes import events as events_route
from app.api.routes import finance_project_budget as routes
from app.models import Event
from app.models.entities import ProjectBudget
from app.schemas.project_budget import ProjectBudgetLineWrite
from tests.factories import make_current_user
from tests.test_project_budget_api import _setup


def _budgets(db, event_id: int) -> int:
    return db.scalar(select(func.count()).select_from(ProjectBudget).where(ProjectBudget.event_id == event_id))


def test_deleting_an_event_with_project_budget_needs_finance_rights(db):
    tenant, admin, _book, member_fees, camp = _setup(db)
    routes.set_project_budget_line(camp.public_id, member_fees.public_id, ProjectBudgetLineWrite(amount_rappen=100_000, note=None), db=db, user=admin)
    assert _budgets(db, camp.id) == 1
    planner = make_current_user(tenant.id, role="writer", permissions=frozenset({"meetings.read", "meetings.read_drafts", "meetings.edit"}))

    with pytest.raises(HTTPException) as exc_info:
        events_route.delete_event(camp.public_id, db=db, user=planner)
    assert exc_info.value.status_code == 403
    assert db.get(Event, camp.id) is not None
    assert _budgets(db, camp.id) == 1
