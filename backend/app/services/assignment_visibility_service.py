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
from types import SimpleNamespace

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser, build_current_user
from app.models.entities import AppUser, Circle
from app.services import public_id_service, submission_reviewer_service
from app.services.access_service import FINAL_PROTOCOL_STATUS, AccessService

access_service = AccessService()


@dataclass
class Visibility:
    can_see: bool
    visible_after_close: bool = False
    missing_permission: str | None = None
    # Grund-Code (nur Pendenz mit Protokoll): ``draft_later`` (Entwurf, die Person liest das
    # veröffentlichte Protokoll), ``not_in_circle`` (+ ``circle_name``), ``missing_read``, ``level``,
    # ``not_assigned``. Die Gründe ausser ``draft_later`` nennt nur, wer Rollen verwalten darf.
    reason: str | None = None
    circle_name: str | None = None


def _protocol_reason(db: Session, person: CurrentUser, scope, row) -> tuple[str, str | None]:
    """Warum ``person`` das Protokoll ``row`` auch nach der Veröffentlichung nicht lesen darf -
    gerechnet mit derselben ProtocolReadScope-Regel, nie mit einer zweiten Logik."""
    if scope is None or scope.is_empty or not person.can(P.MEETINGS_READ):
        return "missing_read", None
    if scope.mode != "drafts" and row.reading_circle_id is not None and row.reading_circle_id not in scope.circle_ids:
        name = db.scalar(select(Circle.name).where(Circle.id == row.reading_circle_id, Circle.tenant_id == row.tenant_id))
        return "not_in_circle", name
    if scope.allows(SimpleNamespace(**{**row._asdict(), "status": FINAL_PROTOCOL_STATUS, "classification": 0, "classification_min": 0})):
        return "level", None
    return "not_assigned", None


def _todo_visibility(db: Session, person: CurrentUser, protocol_id: int | None, protocol_status: str | None) -> Visibility:
    if protocol_id is None:
        # Eigene Pendenzen ohne Protokoll: «Meine Aufgaben» mit meetings.read oder todos.complete_own
        if person.can(P.MEETINGS_READ) or person.can(P.TODOS_COMPLETE_OWN):
            return Visibility(can_see=True)
        return Visibility(can_see=False, missing_permission=P.TODOS_COMPLETE_OWN.value)
    row = access_service.repository.tenant_and_status_for_protocol(db, protocol_id=protocol_id)
    scope = access_service.protocol_read_scope(db, person)
    if row is not None and person.can(P.MEETINGS_READ) and (scope is None or scope.allows(row)):
        return Visibility(can_see=True)
    if row is not None and row.status != FINAL_PROTOCOL_STATUS and scope is not None and person.can(P.MEETINGS_READ) and scope.allows(
        SimpleNamespace(**{**row._asdict(), "status": FINAL_PROTOCOL_STATUS})
    ):
        # Entwurf: sichtbar, sobald das Protokoll veröffentlicht ist (Lesekreis, Leserecht, Stufe)
        return Visibility(can_see=False, visible_after_close=True, reason="draft_later")
    reason, circle_name = _protocol_reason(db, person, scope, row) if row is not None else ("missing_read", None)
    permission = {
        "missing_read": P.MEETINGS_READ.value, "not_assigned": P.MEETINGS_READ_DRAFTS.value,
    }.get(reason)
    return Visibility(can_see=False, missing_permission=permission, reason=reason, circle_name=circle_name)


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
            visibility.circle_name = None
            if visibility.reason != "draft_later":
                visibility.reason = None
        result[public_id] = visibility
    return result
