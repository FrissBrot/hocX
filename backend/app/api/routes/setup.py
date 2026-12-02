"""Einrichtungs-Assistent (hocX 1.11, Plan 2026-11-30 §3).

- Lesen (``GET /setup``, ``/setup/summary``) und die eigenen Angaben (Willkommen, Abschluss, Karte)
  braucht nur eine Anmeldung: Vereinsschritte erscheinen ausschliesslich mit ``settings.manage``,
  persönliche Schritte gelten immer nur für das eigene Konto.
- Vereinsschritt setzen: ``settings.manage`` plus die Rechte des Schritts (im Service);
  persönlicher Schritt: nur das eigene Konto.
- Modus: ``settings.manage``. Team-Ansicht und Erinnern: ``settings.manage`` und ``access.manage``.
Zustandsänderungen nur per POST/PUT. Fehler als detail={code, message}.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Path, status
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_permission
from app.schemas.setup import (
    SetupCardUpdate,
    SetupDesktopLinkRequest,
    SetupModeRead,
    SetupModeUpdate,
    SetupRemindRequest,
    SetupRemindResponse,
    SetupState,
    SetupStepRead,
    SetupStepUpdate,
    SetupSummary,
    SetupTeam,
)
from app.services.setup import service

router = APIRouter()


@router.get("/setup", response_model=SetupState)
def get_setup(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return service.state(db, user)


@router.get("/setup/summary", response_model=SetupSummary)
def get_setup_summary(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    return service.summary(db, user)


@router.put("/setup/steps/{key}", response_model=SetupStepRead)
def put_setup_step(
    payload: SetupStepUpdate,
    key: str = Path(pattern=r"^[a-z][a-z0-9_]{0,39}$"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return service.set_step(db, user, key, payload.status, payload.choice)


@router.post("/setup/welcome-seen", status_code=status.HTTP_204_NO_CONTENT)
def post_setup_welcome_seen(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    service.mark_welcome_seen(db, user)


@router.post("/setup/finish", status_code=status.HTTP_204_NO_CONTENT)
def post_setup_finish(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    service.mark_finished(db, user)


@router.post("/setup/card", status_code=status.HTTP_204_NO_CONTENT)
def post_setup_card(payload: SetupCardUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    service.set_card(db, user, hidden=payload.hidden, reminder_shown=payload.reminder_shown)


@router.put("/setup/mode", response_model=SetupModeRead)
def put_setup_mode(payload: SetupModeUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    return SetupModeRead(mode=service.set_mode(db, user, payload.mode))


@router.get("/setup/team", response_model=SetupTeam)
def get_setup_team(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    require_permission(user, P.ACCESS_MANAGE)
    return service.team(db, user)


@router.post("/setup/team/remind", response_model=SetupRemindResponse)
def post_setup_team_remind(payload: SetupRemindRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    require_permission(user, P.ACCESS_MANAGE)
    return SetupRemindResponse(results=service.remind(db, user, payload.person_ids))


@router.post("/setup/desktop-link", status_code=status.HTTP_204_NO_CONTENT)
def post_setup_desktop_link(payload: SetupDesktopLinkRequest, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Link «Am Computer weitermachen» an die eigene Login-Adresse (ohne Token, 3 pro Stunde)."""
    service.send_desktop_link(db, user, payload.step)
