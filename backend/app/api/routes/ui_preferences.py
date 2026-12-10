"""Persönliche UI-Einstellungen (1.14, ``services/ui_preference_service.py``).

- ``GET /api/users/me/ui-preferences``: alle eigenen Einstellungen des aktiven Mandanten.
- ``PUT /api/users/me/ui-preferences/{key}``: eine Einstellung speichern (nur Schlüssel der
  Allowlist, Wert streng geprüft).

Eigene Daten (Ressourcenregel R4): ohne Funktionsberechtigung, jedes angemeldete Konto, immer nur
das eigene (``user_id`` aus der Sitzung). Die Werte sind reine Bedienzustände ohne Inhalte.
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path
from pydantic import BaseModel, ConfigDict
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user
from app.services import ui_preference_service

router = APIRouter()

# Leisten werden selten umgeschaltet; grosszügig, damit schnelles Klicken nie scheitert
WRITE_LIMIT_PER_MINUTE = 120


class UiPreferencesRead(BaseModel):
    values: dict[str, Any]


class UiPreferenceWrite(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: Any


def _tenant(user: CurrentUser) -> int:
    if user.current_tenant_id is None:
        raise HTTPException(status_code=400, detail="No active tenant")
    return user.current_tenant_id


@router.get("/users/me/ui-preferences", response_model=UiPreferencesRead)
def get_my_ui_preferences(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eigene UI-Einstellungen (nur Schlüssel der Allowlist)."""
    _tenant(user)
    return UiPreferencesRead(values=ui_preference_service.load_all(db, user))


@router.put("/users/me/ui-preferences/{key}", response_model=UiPreferencesRead)
def put_my_ui_preference(
    payload: UiPreferenceWrite,
    key: str = Path(min_length=1, max_length=64, pattern=r"^[a-z][a-z0-9_.]{0,63}$"),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Eine eigene UI-Einstellung speichern; unbekannter Schlüssel 404, ungültiger Wert 422."""
    _tenant(user)
    enforce_rate_limit(f"ui-preference:{user.user_id}", limit=WRITE_LIMIT_PER_MINUTE, period_seconds=60, fail_open=True)
    try:
        value = ui_preference_service.save(db, user, key, payload.value)
    except ui_preference_service.UnknownPreferenceKey as exc:
        raise HTTPException(status_code=404, detail="Not found") from exc
    except ui_preference_service.InvalidPreferenceValue as exc:
        raise HTTPException(status_code=422, detail={"code": "ui_preference_invalid", "message": "Invalid value"}) from exc
    db.commit()
    return UiPreferencesRead(values={key: value})
