"""Erinnerung «Einrichtung abschliessen» (Einrichtung 1.11, Kategorie ``setup_reminders``).

Ausgelöst nur durch die Verwaltung («Team erinnern», ``services/setup/service.remind``), höchstens
einmal pro Woche und Person (Sperre in ``setup_person``). Beim Versand wird neu gerechnet: hat die
Person ihre persönlichen Schritte inzwischen erledigt, entfällt die Mail. Inhalt nur die Zahl der
offenen Schritte und der Link in die App, keine Daten anderer Personen."""
from __future__ import annotations

from sqlalchemy.orm import Session

SETUP_PATH = "/setup"


def items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    from app.models import AppUser, TenantFeature
    from app.services.setup import service as setup_service

    person = db.get(AppUser, recipient_id)
    if person is None:
        return {}
    tenant = setup_service._tenant(db, person.tenant_id)
    rows = db.query(TenantFeature.feature_code, TenantFeature.access).filter(TenantFeature.tenant_id == person.tenant_id).all()
    full = frozenset(code for code, access in rows if access == "full")
    read_only = frozenset(code for code, access in rows if access == "read_only")
    ctx = setup_service.context_for_account(db, person.tenant_id, person.id, full, read_only)
    steps = setup_service.evaluate_steps(db, tenant=tenant, user_id=person.id, ctx=ctx, include_tenant=False)
    open_count = setup_service._progress(steps)["open"]
    if open_count == 0 or tenant.row.setup_mode == "off":
        return {}  # inzwischen erledigt bzw. ausgeblendet: Mail überholt
    return {notification.id: {"open": open_count} for notification in notifications}


def desktop_link_items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    """«Am Computer weitermachen»: nur der Schlüssel des Schritts (geprüft gegen den Katalog),
    kein Token - der Link verlangt die normale Anmeldung."""
    from app.services.setup import catalog

    items: dict[int, dict] = {}
    for notification in notifications:
        step = str((notification.payload or {}).get("step") or "")
        items[notification.id] = {"step": step if catalog.get(step) is not None else ""}
    return items
