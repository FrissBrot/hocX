from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from fastapi import Cookie, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.db import get_db
from app.core.security import epoch_microseconds, token_predates_revoke
from app.core.tenant_scope import bind_system_scope
from app.core.security import verify_password  # noqa: F401  (re-exported for convenience)
from app.models import PlatformAdmin

"""Auth for the platform-admin panel. Deliberately independent from app.core.security:
own cookie, own signing secret, own principal type (PlatformAdmin, not AppUser) - a leaked
or forged token for one system must never be valid for the other."""


@dataclass
class CurrentAdmin:
    admin_id: int
    admin_public_id: uuid.UUID
    email: str
    display_name: str
    # Wert aus platform_admin.role (bis 1.19: owner/support; Rückweg). Für Tests und Werkzeuge darf hier
    # auch ein Rollen-Code stehen - ohne ``roles`` gilt dann genau diese Rolle.
    role: str = "owner"
    # Passwort bei einer Anmeldung als geleakt erkannt (Migration 0219) - Hinweis im Admin-Panel
    password_breached: bool = False
    # RBAC Phase 1 (1.20): zugewiesene Rollen und daraus die Rechte (core/platform_authz.py)
    roles: tuple[str, ...] | None = None
    permissions: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        from app.core import platform_authz

        if self.roles is None:
            self.roles = (platform_authz.normalize_role(self.role),)
            if not self.permissions:
                self.permissions = platform_authz.effective_permissions(self.roles, platform_authz.legacy_role_for(self.roles))

    def can(self, permission: str) -> bool:
        return permission in self.permissions


# Startzeit des Prozesses (Sekunden): Grenze für Sitzungen mit ADMIN_AUTH_SECRET_PREVIOUS
_PROCESS_STARTED_AT = int(time.time())


def _sign_payload(payload: bytes) -> str:
    signature = hmac.new(settings.admin_auth_secret.encode("utf-8"), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload).decode("utf-8") + "." + base64.urlsafe_b64encode(signature).decode("utf-8")


# Einzige Anmeldeart seit 0205: Passwort + Passkey. Tokens ohne diesen Claim (TOTP- und SSO-Sessions
# bis 1.4.x) gelten nicht mehr.
SESSION_AMR = "passkey"


def create_admin_session_token(admin_id: int, *, expires_at: datetime | None = None) -> str:
    """``expires_at``: Ende einer bestehenden Sitzung übernehmen (Sitzung nach einem Widerruf neu
    ausstellen, ohne sie zu verlängern); nie später als ADMIN_SESSION_TTL_HOURS ab jetzt."""
    now = datetime.now(UTC)
    longest = now + timedelta(hours=settings.admin_session_ttl_hours)
    expires = min(expires_at, longest) if expires_at is not None else longest
    payload = json.dumps(
        {
            "admin_id": admin_id,
            "mfa": True,
            "amr": SESSION_AMR,
            "iat": int(now.timestamp()),
            # Millisekunden (Review L5): ein Widerruf in derselben Sekunde wie die Ausstellung
            # entscheidet sonst je nach Rundung falsch.
            "iat_ms": int(now.timestamp() * 1000),
            # Mikrosekunden wie session_revoke_at (app/core/security.py::token_predates_revoke)
            "iat_us": epoch_microseconds(now),
            "exp": int(expires.timestamp()),
        },
        separators=(",", ":"),
    ).encode("utf-8")
    return _sign_payload(payload)


def issue_admin_session_cookie(response: Response, admin_id: int, *, expires_at: datetime | None = None) -> None:
    """Session als host-only Cookie - nur nach Passwort UND erfolgreichem Passkey
    (AdminAuthService._finish_login). Einziger weiterer Weg: die bereits angemeldete Sitzung nach
    einem Widerruf der übrigen Sitzungen mit gleichem Ende neu ausstellen (``keep_current_admin_session``)."""
    token = create_admin_session_token(admin_id, expires_at=expires_at)
    response.set_cookie(
        key=settings.admin_session_cookie,
        value=token,
        httponly=True,
        secure=settings.auth_secure_cookies,
        # Strict (SEC-AUTH-001): das Admin-Panel braucht keine Cross-Site-Navigation mit Session.
        # Kommt man über einen Link von einer anderen Seite, fehlt das Cookie beim ersten Aufruf
        # von /admin - die Login-Seite erkennt die Session dann per Same-Site-Fetch und leitet weiter. Host-only (kein domain=): gilt nur für die Admin-Domain.
        samesite="strict",
        max_age=max(0, int(expires_at.timestamp() - datetime.now(UTC).timestamp())) if expires_at is not None else settings.admin_session_ttl_hours * 3600,
        path="/",
    )


def keep_current_admin_session(request: Request, response: Response, admin_id: int) -> None:
    """Nach ``session_revoke_at = jetzt``: die laufende Sitzung (Cookie dieser Anfrage) mit ihrem
    bisherigen Ende neu ausstellen, alle anderen bleiben beendet (R-2, wie «Andere Sitzungen
    abmelden» für Konten). Ohne gültiges Cookie geschieht nichts."""
    data = parse_admin_session_token(request.cookies.get(settings.admin_session_cookie))
    if data is None or int(data.get("admin_id", 0)) != admin_id:
        return
    issue_admin_session_cookie(response, admin_id, expires_at=datetime.fromtimestamp(int(data["exp"]), UTC))


def parse_admin_session_token(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    token = token.strip('"')
    payload_b64, signature_b64 = token.split(".", 1)
    try:
        payload = base64.urlsafe_b64decode(payload_b64.encode("utf-8"))
        provided = base64.urlsafe_b64decode(signature_b64.encode("utf-8"))
    except (ValueError, TypeError):
        return None
    # Rotation (RUNBOOK «Secrets rotieren»): bis ADMIN_SESSION_TTL_HOURS nach dem Wechsel gelten auch
    # Sitzungen, die mit ADMIN_AUTH_SECRET_PREVIOUS signiert wurden. Neue signiert nur der aktuelle Wert.
    # Mit dem bisherigen Wert signierte Tokens nur, wenn sie vor dem Start dieses Prozesses ausgestellt
    # wurden (der Start folgt dem Deploy der Rotation): wer den alten Wert kennt, kann so keine Sitzung
    # prägen, die länger als ADMIN_SESSION_TTL_HOURS nach dem Wechsel gilt (Security-Review 1.9.1).
    current = hmac.compare_digest(
        hmac.new(settings.admin_auth_secret.encode("utf-8"), payload, hashlib.sha256).digest(), provided
    )
    previous = bool(settings.admin_auth_secret_previous) and hmac.compare_digest(
        hmac.new(settings.admin_auth_secret_previous.encode("utf-8"), payload, hashlib.sha256).digest(), provided
    )
    if not (current or previous):
        return None
    try:
        data = json.loads(payload.decode("utf-8"))
    except json.JSONDecodeError:
        return None
    now = int(datetime.now(UTC).timestamp())
    try:
        issued_at, expires_at = int(data.get("iat", 0)), int(data.get("exp", 0))
    except (TypeError, ValueError):
        return None
    if expires_at < now:
        return None
    # Laufzeit nie länger als ADMIN_SESSION_TTL_HOURS (+1 min Toleranz), unabhängig vom Signaturschlüssel
    if expires_at - issued_at > settings.admin_session_ttl_hours * 3600 + 60:
        return None
    if not current and issued_at >= _PROCESS_STARTED_AT:
        return None
    return data


def get_optional_current_admin(
    request: Request,
    db: Session = Depends(get_db),
    session_cookie: str | None = Cookie(default=None, alias=settings.admin_session_cookie),
) -> CurrentAdmin | None:
    token = session_cookie or request.cookies.get(settings.admin_session_cookie)
    session_data = parse_admin_session_token(token)
    if session_data is None:
        return None
    admin = db.get(PlatformAdmin, int(session_data["admin_id"]))
    if admin is None or not admin.is_active:
        return None
    # Gleiche Widerrufsregel wie für Konten (app/core/security.py::token_predates_revoke)
    if token_predates_revoke(admin.session_revoke_at, session_data):
        return None
    # Audit finding, 2026-08-27: platform admins are the highest-privilege tier (full
    # cross-tenant access, backup export, admin management) but previously had no MFA
    # option at all - password-only login granted a full, unprotected session. Every
    # session token minted since this fix carries an explicit "mfa" claim, set True only
    # after a completed second factor (since 0205: passkey only, claim amr=passkey - TOTP and
    # SSO were removed, their tokens no longer count). A token with no such claim
    # (including every token minted before this fix) is rejected outright, forcing
    # re-authentication through the new MFA-aware login flow rather than silently granting
    # the old, weaker session shape.
    if not bool(session_data.get("mfa")) or session_data.get("amr") != SESSION_AMR:
        return None
    # Plattform-Admin arbeitet bewusst mandantenübergreifend: ausdrücklicher Systemkontext (M8)
    bind_system_scope(db, "platform_admin")
    from app.core import platform_authz
    from app.services.audit_service import PLATFORM_ADMIN_ACTOR_KEY

    # Audit-Einträge dieser Anfrage nennen die Admin-Person auch mit ihrer ID (Plan RBAC Phase 1, B-7)
    db.info[PLATFORM_ADMIN_ACTOR_KEY] = {"public_id": str(admin.public_id), "email": admin.email}

    # Rechte bei jeder Anfrage frisch aus den Rollenzuweisungen (eine Rollenänderung gilt sofort)
    roles = platform_authz.load_roles(db, admin.id)
    return CurrentAdmin(
        admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name=admin.display_name, role=admin.role,
        password_breached=admin.password_breached_at is not None,
        roles=roles, permissions=platform_authz.effective_permissions(roles, admin.role),
    )


def get_current_admin(admin: CurrentAdmin | None = Depends(get_optional_current_admin)) -> CurrentAdmin:
    if admin is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Admin authentication required")
    return admin


# Gedrosselt: höchstens ein Audit-Eintrag «admin.authz_denied» je Konto und Recht in diesem Zeitraum
AUTHZ_DENIED_AUDIT_MINUTES = 10


def _first_denial_in_window(admin_id: int, permission: str | None) -> bool:
    """Drosselung über Redis (SET NX mit Ablauf): ohne Datenbankabfrage je Ablehnung. Redis weg: jede
    Ablehnung schreibt (lieber zu viel Nachweis als keiner)."""
    from app.core.redis_client import get_redis_sync

    try:
        return bool(get_redis_sync().set(
            f"admin-authz-denied:{admin_id}:{permission or '-'}", "1", nx=True, ex=AUTHZ_DENIED_AUDIT_MINUTES * 60,
        ))
    except Exception:  # noqa: BLE001 - Drosselung ist Zusatz
        return True


def _audit_denied(db: Session, admin: CurrentAdmin, key: str, permission: str | None) -> None:
    """``admin.authz_denied`` (RBAC Phase 1): wer versuchte was ohne Recht. Keine Werte, nur Route und Recht."""

    from app.services.audit_service import AuditService

    if db is None:  # Prüfung ohne Datenbank (Werkzeuge, Unit-Tests)
        return
    try:
        if _first_denial_in_window(admin.admin_id, permission):
            AuditService().log(
                db, action="admin.authz_denied", actor_email=admin.email, entity_type="platform_admin", entity_id=admin.admin_id,
                details={"route": key, "permission": permission, "roles": list(admin.roles or ())}, outcome="failure",
            )
    except Exception as exc:  # noqa: BLE001 - die Ablehnung gilt auch ohne Audit-Eintrag
        db.rollback()
        from app.core.error_log import record_system_error

        record_system_error(db, exc=exc, actor_admin_id=admin.admin_id)


def require_platform_route_permission(request: Request, admin: CurrentAdmin = Depends(get_current_admin), db: Session = Depends(get_db)) -> CurrentAdmin:
    """Einzige Rechteprüfung des Admin-Panels (RBAC Phase 1): Recht der Route aus dem Katalog
    (``core/platform_admin_catalog.py::ROUTES``). Unbekannte Route = gesperrt (fail closed),
    ``self`` = eigenes Konto (jeder aktive Admin). Läuft als Router-Abhängigkeit vor allen anderen
    Abhängigkeiten der Route - eine Passkey-Bestätigung wird so nie ohne Recht verbraucht."""
    from app.core import platform_authz

    route = request.scope.get("route")
    path_format = platform_authz.admin_path_format(getattr(route, "path", None), request.scope.get("path") or request.url.path)
    key = platform_authz.route_key(request.method, path_format or request.url.path)
    permission = platform_authz.route_permission(request.method, path_format) if path_format else None
    if platform_authz.is_self(permission):
        return admin
    if permission is not None and admin.can(permission):
        return admin
    _audit_denied(db, admin, key, permission)
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": "admin_permission_required", "permission": permission, "message": "Missing platform permission"},
    )


# Bis 1.19 getrennte Stufen (owner schreibt, owner liest Heikles). Seit RB1 prüfen beide das Recht der
# Route aus dem Katalog - dieselbe Funktion, damit FastAPI sie je Anfrage nur einmal auswertet.
require_admin_write = require_platform_route_permission
require_admin_owner = require_platform_route_permission
