"""Profil aus Listen und Funktions-Liste (hocX 1.17, P3; services/list_profile_service.py).

- ``GET /participants/{id}/assignments``: Abschnitt «Funktionen und Zuweisungen» der Personenseite.
  Verlangt ``participants.read`` wie die Personenseite; welche Profil-Listen sichtbar sind,
  entscheidet nur ``list_profile_service.visible_lists`` (R6: in 1.17 alle «intern»). Fremde und
  unbekannte Personen ergeben dieselbe 404.
- ``GET /users/me/assignments``: eigene Zuweisungen (ohne Personen-ID, nur das angemeldete Konto).
- ``GET /settings/function-list/preview?list_id=``: Zahlen für die Rückfrage beim Wechsel (1.18).
- ``GET/PUT /settings/function-list``: welche Liste die Funktions-Liste ist (``settings.manage`` und,
  weil Listen gelesen und umgestellt werden, ``meetings.edit``; eine an Lesekreise gebundene Liste
  zusätzlich mit MFA-Nachweis wie jede Änderung an ihr). Nur das Kennzeichen wandert; keine
  Kreis-Mitgliedschaft ändert sich.

GET-Wege schreiben nie.
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models import ListAssignment, ListDefinition, ListEntry, Participant
from app.schemas.list_profile import (
    AssignmentDateCorrection,
    AssignmentHistoryCreate,
    AssignmentSuccessionCreate,
    AssignmentSuccessionResult,
    AssignmentWriteResult,
    EntryAssignmentRow,
    FunctionListOption,
    FunctionListPreview,
    FunctionListSettings,
    FunctionListUpdate,
    ProfileAssignmentRead,
)
from app.services import circle_source_service, list_profile_service, public_id_service

router = APIRouter()


@router.get("/participants/{participant_id}/assignments", response_model=list[ProfileAssignmentRead])
def get_participant_assignments(
    participant_id: uuid.UUID,
    history: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.PARTICIPANTS_READ)
    person = public_id_service.get_by_public_id(db, Participant, participant_id, tenant_id=user.current_tenant_id)
    if person is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Participant not found")
    return list_profile_service.visible_rows(db, user, person, history=history)


@router.get("/users/me/assignments", response_model=list[ProfileAssignmentRead])
def get_my_assignments(
    history: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    person = db.scalar(select(Participant).where(Participant.id == user.user_id, Participant.tenant_id == user.current_tenant_id))
    if person is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return list_profile_service.visible_rows(db, user, person, history=history)


def _options(db: Session, definitions: list[ListDefinition]) -> list[FunctionListOption]:
    ids = [d.id for d in definitions]
    counts = dict(db.execute(
        select(ListEntry.list_definition_id, func.count(ListEntry.id)).where(ListEntry.list_definition_id.in_(ids)).group_by(ListEntry.list_definition_id)
    ).all()) if ids else {}
    return [FunctionListOption(id=d.public_id, name=d.name, entries=int(counts.get(d.id, 0))) for d in definitions]


def _settings(db: Session, tenant_id: int) -> FunctionListSettings:
    current = list_profile_service.function_list(db, tenant_id)
    options = _options(db, list_profile_service.candidates(db, tenant_id))
    current_option = next((o for o in options if current is not None and o.id == current.public_id), None)
    return FunctionListSettings(current=current_option, candidates=options)


@router.get("/settings/function-list", response_model=FunctionListSettings)
def get_function_list(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    require_permission(user, P.MEETINGS_EDIT)
    return _settings(db, user.current_tenant_id)


@router.get("/settings/function-list/preview", response_model=FunctionListPreview)
def get_function_list_preview(list_id: uuid.UUID = Query(...), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Zahlen für die Rückfrage beim Wechsel (1.18): Einträge, Personen im Profil, gebundene Lesekreise. Nur lesend."""
    require_permission(user, P.SETTINGS_MANAGE)
    require_permission(user, P.MEETINGS_EDIT)
    return FunctionListPreview(**list_profile_service.switch_preview(db, user.current_tenant_id, list_id))


@router.put("/settings/function-list", response_model=FunctionListSettings)
def put_function_list(payload: FunctionListUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    require_permission(user, P.MEETINGS_EDIT)
    target = public_id_service.get_by_public_id(db, ListDefinition, payload.list_id, tenant_id=user.current_tenant_id)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "list_not_found", "message": "Liste nicht gefunden"})
    # Gebundene Liste: wie jede Änderung an ihr nur mit MFA-Nachweis (Rollen werden gesetzt, Löschen gesperrt)
    circle_source_service.require_bound_list_proof(db, user, target)
    try:
        list_profile_service.set_function_list(db, user, user.current_tenant_id, payload.list_id)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Funktions-Liste konnte nicht gespeichert werden") from exc
    return _settings(db, user.current_tenant_id)


# ── Verlauf/Funktionszuweisung pflegen (1.18, P10) ─────────────────────────────────────────────


def _write_result(row: ListAssignment) -> AssignmentWriteResult:
    return AssignmentWriteResult(
        assignment_id=row.public_id,
        valid_from=row.manual_valid_from or row.valid_from,
        valid_to=row.valid_to,
        current=row.valid_to is None,
        origin=row.origin,
    )


@router.patch("/list-assignments/{assignment_id}", response_model=AssignmentWriteResult)
def patch_assignment(
    assignment_id: uuid.UUID,
    payload: AssignmentDateCorrection,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Datum einer Journal-Zeile korrigieren (beendet: von/bis, laufend: nur Beginn)."""
    require_permission(user, P.MEETINGS_EDIT)
    row = list_profile_service.correct_dates(db, user, assignment_id, changes=payload.model_dump(exclude_unset=True))
    return _write_result(row)


@router.delete("/list-assignments/{assignment_id}", response_model=dict[str, str])
def delete_assignment(
    assignment_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Nur von Hand nachgetragene (``manual``) Journal-Zeilen löschen."""
    require_permission(user, P.MEETINGS_EDIT)
    list_profile_service.delete_assignment(db, user, assignment_id)
    return {"message": "deleted"}


@router.post("/lists/{list_id}/assignments/history", response_model=AssignmentWriteResult, status_code=status.HTTP_201_CREATED)
def add_assignment_history(
    list_id: uuid.UUID,
    payload: AssignmentHistoryCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Frühere Besetzung nachtragen (Eintrag oder freie Bezeichnung, Person, von–bis in der Vergangenheit)."""
    require_permission(user, P.MEETINGS_EDIT)
    row = list_profile_service.add_history(
        db, user, list_id, person_id=payload.person_id, entry_id=payload.entry_id, free_label=payload.label,
        valid_from=payload.valid_from, valid_to=payload.valid_to, note=payload.note,
    )
    return _write_result(row)


@router.get("/lists/{list_id}/entries/{entry_id}/assignments", response_model=list[EntryAssignmentRow])
def get_entry_assignments(
    list_id: uuid.UUID,
    entry_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Verlauf eines Listen-Eintrags (Seitenbereich «Verlauf»): alle Journal-Zeilen des Eintrags."""
    require_permission(user, P.MEETINGS_EDIT)
    return list_profile_service.entry_history(db, user, list_id, entry_id)


@router.post("/lists/{list_id}/entries/{entry_id}/succession", response_model=AssignmentSuccessionResult)
def record_succession(
    list_id: uuid.UUID,
    entry_id: uuid.UUID,
    payload: AssignmentSuccessionCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Nachfolge erfassen: A → B per Datum D über den normalen Schreibweg (Kreis-Abgleich, MFA
    gebundener Listen). Setzt ``valid_to=D`` für A und den Beginn D für B."""
    require_permission(user, P.MEETINGS_EDIT)
    # Sicht auf die Liste (P5) und MFA gebundener Listen prüft der Service (record_succession),
    # damit die Invariante für jeden Aufrufer gilt.
    result = list_profile_service.record_succession(
        db, user, list_id, entry_id, from_user=payload.from_user, to_user=payload.to_user,
        on_date=payload.on_date, column_key=payload.column_key, note=payload.note,
    )
    return AssignmentSuccessionResult(**result)
