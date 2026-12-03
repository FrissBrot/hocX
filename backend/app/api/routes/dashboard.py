"""Dashboard-System 1.12: Übersicht mit Widgets (``services/dashboard_service.py``).

- ``GET /api/dashboard``: Schwerpunkt, Layout und je Widget Zustand, erlaubte Aktionen und kleine
  Zusammenfassung - gebündelt, damit die Übersicht nicht ein Dutzend Anfragen braucht. Jede
  Zusammenfassung prüft dieselben Rechte wie ihr Fach-Endpunkt. Im Überlastschutz niedrige
  Priorität (``main.py``, ``DbAdmissionMiddleware.low_priority_paths``).
- ``GET/PUT /api/users/me/dashboard``: persönliches Layout lesen bzw. speichern (eigene Daten,
  jedes Konto mit Login; ohne Berechtigung, weil es nur Widget-IDs des eigenen Kontos enthält und
  der Server beim Lesen alles entfernt, was das Konto nicht sehen darf).
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.error_log import record_system_error
from app.core.rate_limit import enforce_rate_limit
from app.core.security import CurrentUser, get_current_user
from app.schemas.dashboard import DashboardLayoutRead, DashboardLayoutUpdate, DashboardRead
from app.services import dashboard_service

router = APIRouter()

# Je Konto: GET /api/dashboard belegt bis REQUEST_BUDGET_SECONDS einen DB-Platz (Security-Review 1.12);
# die Übersicht lädt nach jeder Aktion im Widget neu, darum grosszügig.
DASHBOARD_LIMIT_PER_MINUTE = 60
LAYOUT_LIMIT_PER_MINUTE = 60


def _tenant(user: CurrentUser) -> int:
    if user.current_tenant_id is None:
        raise HTTPException(status_code=400, detail="No active tenant")
    return user.current_tenant_id


@router.get("/dashboard", response_model=DashboardRead)
def get_dashboard(request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Übersicht des eigenen Kontos. Sichtbarkeit je Widget aus Berechtigungen und Abo
    (dashboard_service.widget_visible), Daten über die Fach-Routen."""
    tenant_id = _tenant(user)
    enforce_rate_limit(f"dashboard:{user.user_id}", limit=DASHBOARD_LIMIT_PER_MINUTE, period_seconds=60, fail_open=True)
    result, errors = dashboard_service.dashboard(db, user)
    # Unerwartete Fehler einzelner Widgets: Widget zeigt «Fehler», das Protokoll bekommt den Grund
    for _widget_id, exc in errors:
        record_system_error(db, exc=exc, request=request, tenant_id=tenant_id, actor_user_id=user.user_id)
    return result


def _layout(db: Session, user: CurrentUser, request: Request) -> dict:
    errors: list = []
    setup_open = dashboard_service.setup_open_for(db, user, errors)
    resolved = dashboard_service.resolve(user, dashboard_service.load_preference(db, user), setup_open=setup_open)
    for _key, exc in errors:
        record_system_error(db, exc=exc, request=request, tenant_id=user.current_tenant_id, actor_user_id=user.user_id)
    return {
        "layout_version": dashboard_service.LAYOUT_VERSION, "focus": resolved["focus"], "foci": resolved["foci"],
        "customized": resolved["customized"], "layout": resolved["layout"],
    }


@router.get("/users/me/dashboard", response_model=DashboardLayoutRead)
def get_my_dashboard_layout(request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eigenes Layout (ohne Daten); nur Widgets, die das Konto jetzt sehen darf."""
    _tenant(user)
    return _layout(db, user, request)


@router.put("/users/me/dashboard", response_model=DashboardLayoutRead)
def put_my_dashboard_layout(
    payload: DashboardLayoutUpdate, request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Aktiven Schwerpunkt und optional dessen Layout speichern; ``reset`` stellt den Standard wieder her.
    Nur eigene Daten (``user_id`` des Kontos, Mandant aus der Session)."""
    _tenant(user)
    enforce_rate_limit(f"dashboard-layout:{user.user_id}", limit=LAYOUT_LIMIT_PER_MINUTE, period_seconds=60, fail_open=True)
    widgets = [item.model_dump() for item in payload.widgets] if payload.widgets is not None else None
    dashboard_service.save_preference(db, user, focus=payload.focus, widgets=widgets, version=payload.version, reset=payload.reset)
    db.commit()
    return _layout(db, user, request)
