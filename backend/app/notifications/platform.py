"""Mitteilungen des Betreibers an die Verwaltung der Vereine (Kategorie ``platform_notices``).

Bisher: geänderte Liste der Unterauftragsbearbeiter (LEG-004, DSG Art. 9 Abs. 3 / DSGVO Art. 28
Abs. 2: der Verein erfährt von einem neuen oder gewechselten Unterauftragsbearbeiter). Empfänger
sind die Konten mit ``settings.manage`` (Vereins-Admins). Pflichtmitteilung, nicht abschaltbar.
Versand nur auf ausdrücklichen Auftrag des Betreibers («Vereine informieren» im Adminportal,
User-Entscheid 2026-11-28), nie automatisch nach einer Änderung der Liste.
"""
from __future__ import annotations

from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.permissions import P, effective_permissions
from app.models import Participant, TenantRole, TenantRolePermission, UserRole
from app.notifications import publish

KIND_SUBPROCESSORS = "platform.subprocessors_changed"
_ZONE = ZoneInfo("Europe/Zurich")


def settings_managers_by_tenant(db: Session) -> dict[int, list[int]]:
    """Je Mandant die aktiven Konten mit ``settings.manage`` (effektive Rechte über alle Rollen).
    Läuft ohne Mandantenbindung (Plattform-Admin), deshalb eine Abfrage über alle Mandanten."""
    rows = db.execute(
        select(UserRole.tenant_id, UserRole.user_id, TenantRole.system_key, TenantRolePermission.permission_key)
        .join(TenantRole, (TenantRole.id == UserRole.role_id) & (TenantRole.tenant_id == UserRole.tenant_id))
        .join(Participant, (Participant.id == UserRole.user_id) & (Participant.tenant_id == UserRole.tenant_id))
        .outerjoin(TenantRolePermission, TenantRolePermission.role_id == TenantRole.id)
        .where(Participant.is_active.is_(True))
    ).all()
    keys: dict[tuple[int, int], list[str]] = {}
    systems: dict[tuple[int, int], list[str | None]] = {}
    for tenant_id, user_id, system_key, permission_key in rows:
        account = (tenant_id, user_id)
        keys.setdefault(account, [])
        systems.setdefault(account, []).append(system_key)
        if permission_key is not None:
            keys[account].append(permission_key)
    result: dict[int, list[int]] = {}
    for (tenant_id, user_id), permission_keys in sorted(keys.items()):
        if P.SETTINGS_MANAGE in effective_permissions(permission_keys, systems[(tenant_id, user_id)]):
            result.setdefault(tenant_id, []).append(user_id)
    return result


MESSAGE_MAX = 500


def recipient_preview(db: Session) -> dict[str, int]:
    """Empfängerkreis vor dem Versand: Zahl der Vereine mit mindestens einem Admin und der Konten."""
    managers = settings_managers_by_tenant(db)
    return {"tenants": len(managers), "recipients": sum(len(ids) for ids in managers.values())}


def notify_subprocessors_changed(
    db: Session, *, effective_date: date | None = None, message: str | None = None, now: datetime | None = None,
) -> dict[str, int]:
    """Je Vereins-Admin eine Benachrichtigung (ohne Commit), ausgelöst ausdrücklich durch den
    Betreiber. ``effective_date``: Datum des Wechsels (Ankündigung vorab), ``message``: kurzer
    Text des Betreibers. Der Zeitpunkt im Schlüssel trennt zwei bewusste Informationen."""
    moment = (now or datetime.now(UTC)).astimezone(_ZONE)
    payload = {
        "effective_date": effective_date.isoformat() if effective_date else None,
        "message": (message or "").strip()[:MESSAGE_MAX] or None,
    }
    managers = settings_managers_by_tenant(db)
    created = 0
    for tenant_id, recipient_ids in managers.items():
        created += publish(
            db, kind=KIND_SUBPROCESSORS, tenant_id=tenant_id, recipient_ids=recipient_ids, payload=payload,
            dedupe=moment.isoformat(timespec="seconds"),
        )
    return {"tenants": len(managers), "recipients": created}


def subprocessors_url() -> str | None:
    """Öffentliche Seite auf der Website-Domain; ohne konfigurierte Domain kein Link in der Mail."""
    domain = (settings.traefik_website_domain or "").strip()
    return f"https://{domain}/subprocessors" if domain else None


def items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    del db, recipient_id
    url = subprocessors_url()
    return {
        notification.id: {
            "kind": notification.kind, "url": url,
            "effective_date": (notification.payload or {}).get("effective_date"),
            "message": (notification.payload or {}).get("message"),
        }
        for notification in notifications
    }
