"""Kontaktdaten der Personen (hocX 1.17, P1): Verwaltung und Selbstbearbeitung.

- ``/participants/{id}/contact``: Lesen und Verlauf mit ``participants.contact_details`` (MFA-Nachweis
  der Sitzung), Ändern und «Wert samt Verlauf entfernen» zusätzlich mit ``participants.manage``.
  Fremde und unbekannte Personen ergeben dieselbe 404, die Rechte werden vorher geprüft (kein Orakel).
- ``/users/me/contact``: die angemeldete Person liest und ändert nur ihre eigenen Angaben; die Routen
  nehmen keine Personen-ID entgegen.

GET-Wege schreiben keine Fachdaten (auch keine leere Zeile). Einzige, bewusste Ausnahme von
SECURITY-RULES 3.1: das Ansehen fremder Kontaktdaten und ihres Verlaufs schreibt einen Audit-Eintrag
ohne Werte (``participant.contact_viewed``, gedrosselt, contacts.audit_view). Jede Änderung: Verlauf mit altem Wert und Audit nur
mit Feldnamen (services/person_contact_service.py).
"""
from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.models import Participant
from app.schemas.person_contact import (
    PersonContactChangeRead,
    PersonContactErase,
    PersonContactEraseResult,
    PersonContactRead,
    PersonContactUpdate,
)
from app.services import person_contact_service as contacts
from app.services import public_id_service

router = APIRouter()

_NOT_FOUND = "Participant not found"


def _require_details(user: CurrentUser) -> None:
    """participants.contact_details und MFA-Nachweis der Sitzung (Übergangsfrist ohne Faktor genügt nicht)."""
    require_permission(user, P.PARTICIPANTS_CONTACT_DETAILS)
    contacts.require_contact_details(user)


def _require_manage_details(user: CurrentUser) -> None:
    require_permission(user, P.PARTICIPANTS_MANAGE)
    _require_details(user)


def _participant_id(db: Session, user: CurrentUser, participant_id: uuid.UUID) -> int:
    participant = public_id_service.get_by_public_id(db, Participant, participant_id, tenant_id=user.current_tenant_id)
    if participant is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND)
    return participant.id


def _read(data: contacts.ContactData) -> PersonContactRead:
    return PersonContactRead(**{field: getattr(data, field) for field in PersonContactRead.model_fields})


def _history(db: Session, tenant_id: int, user_id: int) -> list[PersonContactChangeRead]:
    rows = contacts.history(db, tenant_id, user_id)
    names = contacts.actor_names(db, tenant_id, {row.actor_id for row in rows if row.actor_id is not None})
    return [
        PersonContactChangeRead(
            field=row.field, old_value=row.old_value, new_value=row.new_value, source=row.source, changed_at=row.changed_at,
            actor_name=names.get(row.actor_id) if row.actor_id is not None else None,
        )
        for row in rows
    ]


def _update(db: Session, user: CurrentUser, user_id: int, payload: PersonContactUpdate, *, source: str) -> PersonContactRead:
    try:
        contacts.update(db, tenant_id=user.current_tenant_id, user_id=user_id, values=payload.changes(), actor=user, source=source)
    except contacts.ContactValueError as exc:
        # Geprüft vor jedem Schreiben: nichts zurückzurollen
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=exc.detail()) from exc
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Contact details could not be saved") from exc
    return _read(contacts.get_contact(db, user.current_tenant_id, user_id))


def _erase(db: Session, user: CurrentUser, user_id: int, payload: PersonContactErase) -> PersonContactEraseResult:
    try:
        removed = contacts.erase_field(db, tenant_id=user.current_tenant_id, user_id=user_id, field=payload.field, actor=user)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=_NOT_FOUND) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Contact details could not be erased") from exc
    return PersonContactEraseResult(field=payload.field, history_removed=removed)


# ── Verwaltung ───────────────────────────────────────────────────────────


@router.get("/participants/{participant_id}/contact", response_model=PersonContactRead)
def get_participant_contact(participant_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    _require_details(user)
    person_id = _participant_id(db, user, participant_id)
    result = _read(contacts.get_contact(db, user.current_tenant_id, person_id))
    # Erst nach dem Lesen: audit_view committet (Mandantenbindung danach weg)
    contacts.audit_view(db, viewer=user, user_id=person_id, view="contact")
    return result


@router.get("/participants/{participant_id}/contact/history", response_model=list[PersonContactChangeRead])
def get_participant_contact_history(participant_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Verlauf mit alten Werten: wer fremde Kontaktdaten bearbeiten darf (Konzept 4.4)."""
    _require_manage_details(user)
    person_id = _participant_id(db, user, participant_id)
    result = _history(db, user.current_tenant_id, person_id)
    contacts.audit_view(db, viewer=user, user_id=person_id, view="history")
    return result


@router.patch("/participants/{participant_id}/contact", response_model=PersonContactRead)
def patch_participant_contact(
    participant_id: uuid.UUID, payload: PersonContactUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    _require_manage_details(user)
    return _update(db, user, _participant_id(db, user, participant_id), payload, source="manual")


@router.post("/participants/{participant_id}/contact/erase", response_model=PersonContactEraseResult)
def erase_participant_contact_field(
    participant_id: uuid.UUID, payload: PersonContactErase, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    _require_manage_details(user)
    return _erase(db, user, _participant_id(db, user, participant_id), payload)


# ── Selbstbearbeitung (nur das eigene Konto) ─────────────────────────────


@router.get("/users/me/contact", response_model=PersonContactRead)
def get_my_contact(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    try:
        return _read(contacts.get_contact(db, user.current_tenant_id, user.user_id))
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found") from exc


@router.get("/users/me/contact/history", response_model=list[PersonContactChangeRead])
def get_my_contact_history(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    try:
        return _history(db, user.current_tenant_id, user.user_id)
    except LookupError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found") from exc


@router.patch("/users/me/contact", response_model=PersonContactRead)
def patch_my_contact(payload: PersonContactUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return _update(db, user, user.user_id, payload, source="self")


@router.post("/users/me/contact/erase", response_model=PersonContactEraseResult)
def erase_my_contact_field(payload: PersonContactErase, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return _erase(db, user, user.user_id, payload)
