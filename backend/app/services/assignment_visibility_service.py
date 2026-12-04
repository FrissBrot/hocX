"""Warnung beim Zuweisen (Nutzerentscheid 1.12.2): Sieht die Person, der eine Pendenz bzw. ein
Abgabe-Element zugewiesen wird, das mit ihren Rollen überhaupt?

Die Antwort ist bewusst knapp: je Person nur ``can_see`` und ``visible_after_close`` (Pendenz aus
einem noch offenen Protokoll, die Person sieht sie erst nach dem Abschluss). Welches Recht fehlt
(``missing_permission``), erfährt nur, wer Rollen verwalten darf (access.manage) - sonst verriete
die Warnung die Rechte anderer Personen. Gerechnet wird mit den Rollen der Person (unabhängig davon,
ob sie gerade ein Login hat: das verrät der Login-Status sonst nicht)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser, build_current_user
from app.models.entities import AppUser
from app.services import public_id_service, submission_reviewer_service
from app.services.access_service import FINAL_PROTOCOL_STATUS, AccessService

access_service = AccessService()


@dataclass
class Visibility:
    can_see: bool
    visible_after_close: bool = False
    missing_permission: str | None = None


def _todo_visibility(db: Session, person: CurrentUser, protocol_id: int | None, protocol_status: str | None) -> Visibility:
    if protocol_id is None:
        # Eigene Pendenzen ohne Protokoll: «Meine Aufgaben» mit meetings.read oder todos.complete_own
        if person.can(P.MEETINGS_READ) or person.can(P.TODOS_COMPLETE_OWN):
            return Visibility(can_see=True)
        return Visibility(can_see=False, missing_permission=P.TODOS_COMPLETE_OWN.value)
    if not person.can(P.MEETINGS_READ):
        return Visibility(can_see=False, missing_permission=P.MEETINGS_READ.value)
    if access_service.can_read_protocol(db, person, protocol_id):
        return Visibility(can_see=True)
    if access_service.is_restricted_reader(db, person):
        # Eingeschränkter Leser: nur Protokolle der zugeordneten Vorlagen, auch nach dem Abschluss nicht
        return Visibility(can_see=False, missing_permission=P.MEETINGS_READ_DRAFTS.value)
    # Ohne «Entwürfe ansehen»: erst nach dem Abschluss sichtbar (Entscheid B-5)
    return Visibility(
        can_see=False, visible_after_close=protocol_status != FINAL_PROTOCOL_STATUS, missing_permission=P.MEETINGS_READ_DRAFTS.value,
    )


def _submission_visibility(db: Session, person: CurrentUser, assignment_id: int | None) -> Visibility:
    if not person.can(P.SUBMISSIONS_READ):
        return Visibility(can_see=False, missing_permission=P.SUBMISSIONS_READ.value)
    if assignment_id is None:
        return Visibility(can_see=True)
    visible = submission_reviewer_service.visible_assignment_ids(db, person)
    if visible is None or assignment_id in visible:
        return Visibility(can_see=True)
    return Visibility(can_see=False, missing_permission=P.SUBMISSIONS_READ.value)


def visibility_for(
    db: Session,
    actor: CurrentUser,
    participant_ids: list[uuid.UUID],
    *,
    kind: str,
    protocol_id: int | None = None,
    protocol_status: str | None = None,
    submission_assignment_id: int | None = None,
) -> dict[uuid.UUID, Visibility]:
    """Je Person (öffentliche ID) die Sichtbarkeit. Nur Personen des eigenen Mandanten; fremde oder
    unbekannte IDs fehlen in der Antwort (kein Existenz-Orakel)."""
    id_map = public_id_service.resolve_internal_ids(db, AppUser, participant_ids, tenant_id=actor.current_tenant_id)
    accounts = {
        account.id: account
        for account in db.scalars(select(AppUser).where(AppUser.tenant_id == actor.current_tenant_id, AppUser.id.in_(list(id_map.values()))))
    } if id_map else {}
    shows_details = actor.can(P.ACCESS_MANAGE)
    result: dict[uuid.UUID, Visibility] = {}
    for public_id, internal_id in id_map.items():
        account = accounts.get(internal_id)
        if account is None:
            continue
        # Features des Mandanten einmal (gleicher Mandant wie der Aufrufer), keine Abfrage je Person
        person = build_current_user(db, account, tenant_features=(actor.current_tenant_features, actor.current_tenant_read_only_features))
        if kind == "submission":
            visibility = _submission_visibility(db, person, submission_assignment_id)
        else:
            visibility = _todo_visibility(db, person, protocol_id, protocol_status)
        if not shows_details:
            visibility.missing_permission = None
        result[public_id] = visibility
    return result
