from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session
from typing import Any
from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_any_permission, require_permission
from app.services import event_visibility
from app.services.task_package_service import event_tag_summary
from app.models.entities import Tenant
from app.schemas.tag_config import TagConfigPatch

router = APIRouter()


@router.get("/tag-config", response_model=dict[str, Any])
def get_tag_config(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.MEETINGS_READ)
    tenant = db.get(Tenant, user.current_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    return tenant.tag_config_json or {}


@router.patch("/tag-config", response_model=dict[str, Any])
def patch_tag_config(
    payload: TagConfigPatch,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    # Einstellungen › Termine (settings.manage) und die Tag-Farben im Editor (templates.manage)
    require_any_permission(user, P.SETTINGS_MANAGE, P.TEMPLATES_MANAGE)
    # Alle Tags liegen in einem JSON-Feld, die Oberfläche schickt je Klick ein eigenes PATCH: ohne
    # Zeilensperre und frisches Lesen überschreibt die spätere Anfrage die Änderung der früheren.
    # FOR NO KEY UPDATE: blockiert keine Einfügungen, die nur auf den Mandanten verweisen.
    tenant = db.scalar(
        select(Tenant).where(Tenant.id == user.current_tenant_id).with_for_update(key_share=True).execution_options(populate_existing=True)
    )
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    # Merge per tag (e.g. a color change keeps the "important" flag); an empty entry clears the tag.
    merged = dict(tenant.tag_config_json or {})
    for tag, entry in payload.root.items():
        fields = entry.model_dump(exclude_none=True)
        removes_reminder = "reminder" in entry.model_fields_set and entry.reminder is None
        clears_color = fields.get("color") == ""
        if not fields and not removes_reminder:
            merged[tag] = {}  # leerer Eintrag: die Terminart wird zurückgesetzt (z. B. beim Umbenennen)
            continue
        current = dict(merged.get(tag) or {})
        # Ausdrückliches null entfernt die eigene Erinnerung (zurück zur Vorgabe der Organisation),
        # eine leere Farbe entfernt die Farbe; alles andere wird gemergt.
        if removes_reminder:
            current.pop("reminder", None)
        if clears_color:
            fields.pop("color")
            current.pop("color", None)
        merged[tag] = {**current, **fields}
    tenant.tag_config_json = merged
    db.commit()
    db.refresh(tenant)
    return tenant.tag_config_json


@router.get("/tag-config/tags", response_model=list[dict[str, Any]])
def list_tag_config_tags(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Terminarten (Tags) für Einstellungen › Termine: Tags der für die Person sichtbaren Termine mit Anzahl und
    nächstem Termin, dazu jede Terminart mit eigener Vorgabe (auch ohne Termine)."""
    require_any_permission(user, P.SETTINGS_MANAGE, P.TEMPLATES_MANAGE)
    rows = {row["tag"]: row for row in event_tag_summary(db, tenant_id=user.current_tenant_id, scope=event_visibility.event_read_scope(user))}
    tenant = db.get(Tenant, user.current_tenant_id)
    for tag in (tenant.tag_config_json if tenant is not None else None) or {}:
        rows.setdefault(tag, {"tag": tag, "event_count": 0, "next_date": None})
    return sorted(rows.values(), key=lambda row: row["tag"].casefold())
