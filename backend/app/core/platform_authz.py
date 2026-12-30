"""Rechte der Plattform-Admins (hocX 1.20, RBAC Phase 1 Paket RB1, Register TM-05/B-4).

Fünf feste Rollen (``platform_admin_catalog.ROLES``, Entscheid R1/R9) werden einem Admin-Konto über
``platform_admin_role_assignment`` zugewiesen (Spalte ``scope``: in 1.20 immer «all», Entscheid R2).
Die Rechte eines Kontos sind die Vereinigung der Rechte seiner Rollen; ohne Rolle kein Recht.

Durchsetzung an EINER Stelle: jede Route unter ``/api/admin`` (ausser der Anmeldung) hängt an
``admin_security.require_platform_route_permission`` (Router-Abhängigkeit in ``main.py`` und die
bisherigen ``require_admin_write``/``require_admin_owner``). Die Abhängigkeit schlägt das Recht der
Route im Katalog nach (``ROUTES``, «METHODE /pfad»); eine Route ohne Eintrag ist gesperrt (fail closed).
Verzweigungen in einer Route (z. B. Personendaten nur mit ``users.read``) fragen ``admin.can(...)``.

Rückweg für eine Version (``PLATFORM_RBAC_ENFORCE=false``): Rechte wieder aus ``platform_admin.role``
(owner = alles, sonst die Rolle «Nur lesen» = genau der bisherige «support»-Lesestand). Die Spalte hält
ein Datenbank-Trigger mit den Zuweisungen gleich (Migration 3060).

Wer die Rolle eines Kontos ändert: ``set_admin_role`` (Panel und ``admin_cli set-role``) - mit
Audit ``admin.role_granted``/``admin.role_revoked``. Letzter aktiver Owner: Schutz im Dienst und
zusätzlich als Datenbank-Trigger (Migration 3060).
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import unquote

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.platform_admin_catalog import (
    LEGACY_ROLE,
    OWNER,
    PERMISSIONS,
    READONLY,
    ROLE_ORDER,
    ROLES,
    ROUTES,
    SELF,
)

ALL_PERMISSIONS = frozenset(PERMISSIONS)
# Eingabe bis 1.19 («support» = nur lesen): das alte Frontend und alte Skripte schicken das noch.
LEGACY_INPUT = {"owner": OWNER, "support": READONLY}


def normalize_role(value: str) -> str:
    """Rollen-Code aus einer Eingabe (neu oder bis 1.19); unbekannt -> ValueError."""
    if value in ROLES:
        return value
    if value in LEGACY_INPUT:
        return LEGACY_INPUT[value]
    raise ValueError(f"unknown platform role: {value}")


def permissions_for_roles(roles: Iterable[str]) -> frozenset[str]:
    granted: set[str] = set()
    for role in roles:
        granted |= ROLES.get(role, frozenset())
    return frozenset(granted)


def enforce_enabled() -> bool:
    return bool(settings.platform_rbac_enforce)


def effective_permissions(roles: Iterable[str], legacy_role: str | None) -> frozenset[str]:
    """Rechte eines Kontos. Mit Rückweg-Schalter aus: nur die Spalte bis 1.19 zählt."""
    if not enforce_enabled():
        return ALL_PERMISSIONS if legacy_role == "owner" else ROLES[READONLY]  # rbac-ok: Rückweg auf das Modell bis 1.19
    return permissions_for_roles(roles)


def primary_role(roles: Iterable[str]) -> str | None:
    """Mächtigste Rolle in fester Reihenfolge (Anzeige, Alarmtext)."""
    held = set(roles)
    return next((role for role in ROLE_ORDER if role in held), None)


def load_roles(db: Session, admin_id: int) -> tuple[str, ...]:
    from app.models import PlatformAdminRoleAssignment

    rows = db.scalars(
        select(PlatformAdminRoleAssignment.role_code).where(PlatformAdminRoleAssignment.platform_admin_id == admin_id)
    ).all()
    return tuple(role for role in ROLE_ORDER if role in set(rows))


def load_roles_for(db: Session, admin_ids: list[int]) -> dict[int, tuple[str, ...]]:
    from app.models import PlatformAdminRoleAssignment

    found: dict[int, set[str]] = {}
    if admin_ids:
        for admin_id, role in db.execute(
            select(PlatformAdminRoleAssignment.platform_admin_id, PlatformAdminRoleAssignment.role_code)
            .where(PlatformAdminRoleAssignment.platform_admin_id.in_(admin_ids))
        ).all():
            found.setdefault(admin_id, set()).add(role)
    return {admin_id: tuple(role for role in ROLE_ORDER if role in found.get(admin_id, set())) for admin_id in admin_ids}


def owner_condition():
    """SQLAlchemy-Bedingung «Konto hat die Rolle Owner» (Empfänger von Alarmen, Zuständige für Vorfälle).
    Ersetzt die Vergleiche mit ``platform_admin.role``; aktiv prüft der Aufrufer selbst."""
    from app.models import PlatformAdmin, PlatformAdminRoleAssignment

    return exists().where(
        PlatformAdminRoleAssignment.platform_admin_id == PlatformAdmin.id,
        PlatformAdminRoleAssignment.role_code == OWNER,
    )


# SQL-Fassung für Abfragen mit text() (Alias des Admin-Kontos: platform_admin bzw. pa)
OWNER_SQL = (
    "EXISTS (SELECT 1 FROM platform_admin_role_assignment ra WHERE ra.platform_admin_id = {alias}.id "
    "AND ra.role_code = 'owner')"
)


def owner_sql(alias: str = "platform_admin") -> str:
    assert alias.isidentifier(), alias
    return OWNER_SQL.format(alias=alias)


ADMIN_PREFIX = "/api/admin"


def admin_path_format(route_path: str | None, request_path: str) -> str | None:
    """Pfadmuster der Route mit Präfix («/api/admin/tenants/{tenant_id}»). FastAPI meldet in
    ``scope["route"]`` das Muster ohne das Präfix von ``include_router``; alle Admin-Router hängen
    unter ``/api/admin``. Passt die tatsächliche Anfrage nicht zum Muster, gilt die Route als
    unbekannt (gesperrt) - so kann ein anders eingehängter Router nie das Recht einer fremden Route erben."""
    if not route_path:
        return None
    full = route_path if route_path.startswith(ADMIN_PREFIX + "/") else ADMIN_PREFIX + route_path
    pattern = "^" + re.sub(r"\\{[^/]+?\\}", "[^/]+", re.escape(full)) + "$"
    if not re.match(pattern, unquote(request_path)):
        return None
    return full


def route_key(method: str, path_format: str) -> str:
    return f"{method.upper()} {path_format}"


def route_permission(method: str, path_format: str) -> str | None:
    """Recht einer Admin-Route laut Katalog (``SELF`` = eigenes Konto), None = unbekannt (gesperrt)."""
    entry = ROUTES.get(route_key(method, path_format))
    return entry[0] if entry else None


def can_grant(actor_permissions: frozenset[str], role: str) -> bool:
    """Vergabe nur nach unten: eine Rolle vergibt nur, wer alle ihre Rechte selbst hat (und Admins verwalten darf)."""
    return "platform.admins.manage" in actor_permissions and ROLES[role] <= actor_permissions


def is_self(permission: str | None) -> bool:
    return permission == SELF


def legacy_role_for(roles: Iterable[str]) -> str:
    """Wert für ``platform_admin.role`` (Rückweg bis 1.19): owner, sobald die Rolle Owner dabei ist."""
    return LEGACY_ROLE[OWNER] if OWNER in set(roles) else "support"


def set_admin_role(db: Session, admin_id: int, role: str, *, actor_email: str, actor_admin_id: int | None) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Setzt genau eine Rolle (Phase 1: eine Rolle je Konto) mit Geltung «all». Gibt (vorher, nachher)
    zurück und schreibt je vergebene/entzogene Rolle einen Audit-Eintrag (ohne Commit). Schutzregeln
    (letzter Owner, kein Selbstentzug) prüft der Aufrufer unter der Sperre aller Admin-Zeilen; der
    Datenbank-Trigger hält den letzten Owner zusätzlich."""
    from app.models import PlatformAdminRoleAssignment
    from app.services.audit_service import AuditService

    if role not in ROLES:
        raise ValueError(f"unknown platform role: {role}")
    before = load_roles(db, admin_id)
    if before == (role,):
        return before, before
    rows = db.scalars(select(PlatformAdminRoleAssignment).where(PlatformAdminRoleAssignment.platform_admin_id == admin_id)).all()
    if role not in before:
        db.add(PlatformAdminRoleAssignment(platform_admin_id=admin_id, role_code=role, scope="all", granted_by_admin_id=actor_admin_id))
    for row in rows:
        if row.role_code != role:
            db.delete(row)
    db.flush()
    after = (role,)
    audit = AuditService()
    for granted in [r for r in after if r not in before]:
        audit.log(db, action="admin.role_granted", actor_email=actor_email, entity_type="platform_admin", entity_id=admin_id,
                  details={"role": granted, "scope": "all", "roles_before": list(before)}, commit=False)
    for revoked in [r for r in before if r not in after]:
        audit.log(db, action="admin.role_revoked", actor_email=actor_email, entity_type="platform_admin", entity_id=admin_id,
                  details={"role": revoked, "scope": "all", "roles_after": list(after)}, commit=False)
    return before, after
