"""Freigaben des Claude-Zugriffs auf drei Ebenen: Plattform (Notschalter), Verein, Person.

«Standard aus» auf jeder Ebene (Plan 7.4): fehlt die Zeile, gilt aus bzw. «nicht freigeschaltet».
Alle Abfragen hier sind auf einen Mandanten gebunden (``tenant_id``-Filter zusätzlich zur RLS).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.claude_access.constants import ALL_AREAS, AREA_PERMISSION, AVAILABLE_AREAS, MAX_EXPIRY_DAYS
from app.core.features_generated import F
from app.core.security import CurrentUser
from app.models import ClaudeAccessPlatform, ClaudeAccessTenant, ClaudeAccessUser
from app.core.lock_ids import CAPS_LOCK_NAMESPACE


def platform_enabled(db: Session) -> bool:
    row = db.get(ClaudeAccessPlatform, True)
    return bool(row is not None and row.enabled)


def set_platform_enabled(db: Session, enabled: bool, *, admin_id: int | None) -> ClaudeAccessPlatform:
    row = db.get(ClaudeAccessPlatform, True)
    if row is None:
        row = ClaudeAccessPlatform(id=True)
        db.add(row)
    row.enabled = enabled
    row.updated_at = datetime.now(UTC)
    row.updated_by_admin_id = admin_id
    db.flush()
    return row


@dataclass(frozen=True)
class TenantCaps:
    """Freigabe und Obergrenze eines Vereins (Standard: alles aus)."""

    enabled: bool = False
    areas: frozenset[str] = frozenset()
    allow_photo_originals: bool = False
    user_mode: str = "only_listed"
    max_expiry_days: int = MAX_EXPIRY_DAYS
    force_name_masking: bool = False


# Namensraum für pg_advisory_xact_lock(ns, tenant_id): Obergrenzen des Vereins ändern (exklusiv)
# gegen Verbindungen anlegen/ändern (geteilt). Ohne die Sperre liest eine Anlage die alte
# Obergrenze, während der Verein sie senkt und die offenen Verbindungen kürzt - die noch nicht
# festgeschriebene Verbindung entgeht dem Kürzen und behält ihren zu langen Ablauf.


def lock_tenant_caps(db: Session, tenant_id: int, *, exclusive: bool) -> None:
    """Bis zum Ende der Transaktion. Danach die Obergrenzen mit ``fresh=True`` lesen."""
    function = "pg_advisory_xact_lock" if exclusive else "pg_advisory_xact_lock_shared"
    db.execute(text(f"SELECT {function}(:ns, :tenant_id)"), {"ns": CAPS_LOCK_NAMESPACE, "tenant_id": tenant_id})  # sql-ok: fester Funktionsname aus dem Code


def tenant_row(db: Session, tenant_id: int, *, fresh: bool = False) -> ClaudeAccessTenant | None:
    """``fresh``: eine in dieser Session schon geladene Zeile neu aus der Datenbank lesen (nach
    ``lock_tenant_caps``, sonst käme der Stand von vor der Sperre aus der Identity-Map)."""
    statement = select(ClaudeAccessTenant).where(ClaudeAccessTenant.tenant_id == tenant_id)
    if fresh:
        statement = statement.execution_options(populate_existing=True)
    return db.scalar(statement)


def caps_from_row(row: ClaudeAccessTenant | None) -> TenantCaps:
    if row is None:
        return TenantCaps()
    areas = frozenset(area for area in ALL_AREAS if area in AVAILABLE_AREAS and getattr(row, f"area_{area}"))
    return TenantCaps(
        enabled=row.enabled, areas=areas, allow_photo_originals=row.allow_photo_originals, user_mode=row.user_mode,
        max_expiry_days=row.max_expiry_days, force_name_masking=row.force_name_masking,
    )


def tenant_caps(db: Session, tenant_id: int, *, fresh: bool = False) -> TenantCaps:
    return caps_from_row(tenant_row(db, tenant_id, fresh=fresh))


def user_state(db: Session, tenant_id: int, user_id: int) -> str:
    """``allowed`` / ``blocked`` / ``default``."""
    row = db.scalar(select(ClaudeAccessUser).where(ClaudeAccessUser.user_id == user_id, ClaudeAccessUser.tenant_id == tenant_id))
    return row.state if row is not None else "default"


def set_user_state(db: Session, tenant_id: int, user_id: int, state: str, *, actor_user_id: int) -> None:
    if state == "default":
        db.execute(delete(ClaudeAccessUser).where(ClaudeAccessUser.user_id == user_id, ClaudeAccessUser.tenant_id == tenant_id))
        db.flush()
        return
    # Upsert statt Lesen + Einfügen: zwei gleichzeitige erste Freischaltungen derselben Person
    # liefen sonst in den Primärschlüssel (500). Nur Zeilen des eigenen Mandanten werden geändert.
    now = datetime.now(UTC)
    stmt = pg_insert(ClaudeAccessUser).values(user_id=user_id, tenant_id=tenant_id, state=state, set_by=actor_user_id, set_at=now)
    db.execute(stmt.on_conflict_do_update(
        index_elements=[ClaudeAccessUser.user_id],
        set_={"state": state, "set_by": actor_user_id, "set_at": now},
        where=ClaudeAccessUser.tenant_id == tenant_id,
    ))
    db.flush()


def user_effectively_allowed(caps: TenantCaps, state: str) -> bool:
    """Sperre schlägt immer; im Modus «nur ausgewählte» braucht es eine Freischaltung."""
    if state == "blocked":
        return False
    return state == "allowed" or caps.user_mode == "all_allowed"


def readable_areas(user: CurrentUser, caps: TenantCaps) -> list[str]:
    """Obergrenze des Vereins ∩ Leserechte der Person (in Bereichsreihenfolge)."""
    return [area for area in AVAILABLE_AREAS if area in caps.areas and user.can(AREA_PERMISSION[area])]


def availability_reason(db: Session, user: CurrentUser, caps: TenantCaps | None = None) -> str | None:
    """Warum die Person gerade keine Verbindung nutzen/anlegen kann - None = möglich. Reihenfolge
    wie in der Policy (Plan 4.1, Schritte 4-5)."""
    from app.core.config import settings

    if not settings.claude_resource_url:
        return "connector_not_configured"
    if not platform_enabled(db):
        return "platform_disabled"
    if not user.has_feature(F.CLAUDE_ACCESS):
        return "feature_not_booked"
    caps = caps if caps is not None else tenant_caps(db, user.current_tenant_id)
    if not caps.enabled:
        return "tenant_disabled"
    state = user_state(db, user.current_tenant_id, user.user_id)
    if state == "blocked":
        return "user_blocked"
    if not user_effectively_allowed(caps, state):
        return "user_not_allowed"
    if not readable_areas(user, caps):
        return "no_readable_area"
    return None
