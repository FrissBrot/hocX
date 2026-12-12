"""Gruppen zum Zuweisen einer neuen Pendenz (hocX 1.15, Paket E «Neue Pendenz», Entscheid E4).

``GET /api/todo-assign-groups``: Rollen und Kreise mit ihren heutigen Personen für «Person oder
Gruppe …» im Dialog «Neue Pendenz». Nur lesend; die Auswahl fügt die Personen einmalig ein.

Rechte: Pendenzen erstellen (``meetings.edit``, wie ``POST /todos``) und Personen auswählen
(``participants.read``). Welche Gruppen mit Personen erscheinen, regelt
``services/todo_assign_groups.py``: Rollen nur für Personenverwaltung/Zugänge, Kreise nur für die
Kreisverwaltung (K2) - sonst eine leere Liste.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.schemas.todo_assign_group import TodoAssignGroup
from app.services import todo_assign_groups

router = APIRouter()


@router.get("/todo-assign-groups", response_model=list[TodoAssignGroup])
def list_todo_assign_groups(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_EDIT)
    require_permission(user, P.PARTICIPANTS_READ)
    return todo_assign_groups.list_groups(db, user)
