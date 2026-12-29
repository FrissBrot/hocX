from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.schemas.admin import AdminUserPage, AdminUserRead, PlatformAdminCreate, PlatformAdminRead, PlatformAdminUpdate
from app.schemas.user import UserCreate, UserRead, UserUpdate
from app.services.user_service import UserService
from app.core.password_policy import ensure_password_acceptable
from app.core.security import hash_password
from app.models import AppUser, PlatformAdmin, UserMfaFactor


def build_admin_user_rows(
    items: list[UserRead], internal_ids: dict[uuid.UUID, int], *,
    last_login: dict[int, datetime | None], factors: list[tuple[int, str, int]], invited: set[int],
) -> list[AdminUserRead]:
    """Setzt die Zusatzangaben der Benutzersuche zusammen. «Eingeladen» gilt nur für Konten ohne
    Login: eine alte offene Einladung an ein Konto, das sich längst anmelden kann, zählt nicht."""
    passkeys: dict[int, int] = {}
    totp: set[int] = set()
    for user_id, factor_type, count in factors:
        if factor_type == "webauthn":
            passkeys[user_id] = passkeys.get(user_id, 0) + count
        elif factor_type == "totp" and count > 0:
            totp.add(user_id)
    rows = []
    for item in items:
        user_id = internal_ids.get(item.id)
        rows.append(AdminUserRead(
            **item.model_dump(),
            last_login_at=last_login.get(user_id) if user_id is not None else None,
            mfa_passkey_count=passkeys.get(user_id, 0) if user_id is not None else 0,
            mfa_totp=user_id in totp,
            invite_pending=user_id in invited and not item.login_enabled,
        ))
    return rows


def filter_admin_users(
    users: list[UserRead], *, q: str | None = None, tenant_public_id: uuid.UUID | None = None,
    mfa: str | None = None, role: str | None = None,
) -> list[UserRead]:
    """Filter der mandantenübergreifenden Benutzerliste (vor der Paginierung). ``mfa``: "on" = mindestens
    ein Faktor, "off" = keiner; ``role``: Schlüssel einer Standardrolle (admin, writer, kassier, reader)."""
    if tenant_public_id is not None:
        users = [user for user in users if user.tenant_id == tenant_public_id]
    if mfa in ("on", "off"):
        wanted = mfa == "on"
        users = [user for user in users if user.mfa_enabled is wanted]
    if role:
        users = [user for user in users if any(ref.system_key == role for ref in user.roles)]
    query = (q or "").strip().lower()
    if query:
        def _matches(user: UserRead) -> bool:
            haystack = (
                f"{user.display_name} {user.first_name} {user.last_name} {user.email} "
                f"{user.tenant_name} {' '.join(ref.name or ref.system_key or '' for ref in user.roles)}"
            ).lower()
            return query in haystack

        users = [user for user in users if _matches(user)]
    return users


class AdminUserService:
    """Cross-tenant AppUser management for the platform-admin panel."""

    def __init__(self, user_service: UserService | None = None) -> None:
        self.user_service = user_service or UserService()

    def list_users(
        self, db: Session, *, limit: int | None = None, offset: int = 0, q: str | None = None, tenant_public_id: uuid.UUID | None = None,
        mfa: str | None = None, role: str | None = None,
    ) -> AdminUserPage:
        # list_all_users() already batch-loads everything in 3 queries total (see its
        # docstring) - offset/limit (and now q) are applied in Python rather than pushed
        # into that query so the existing N+1-avoidance logic doesn't need to change.
        #
        # q is applied BEFORE the offset/limit slice (audit A1, 2026-08-16): the admin
        # frontend's search box used to filter only the 50 already-fetched items of the
        # current page, so a match on page 3 was invisible while browsing page 1 - mirrors
        # the same name/email/tenant/role substring match the frontend used to do locally.
        all_users = filter_admin_users(self.user_service.list_all_users(db), q=q, tenant_public_id=tenant_public_id, mfa=mfa, role=role)
        total = len(all_users)
        items = all_users[offset : offset + limit] if limit is not None else all_users[offset:]
        return AdminUserPage(items=self._with_details(db, items), total=total)

    def _with_details(self, db: Session, items: list[UserRead]) -> list[AdminUserRead]:
        """Letzte Anmeldung, Faktor-Art und offene Einladung - nur für die Zeilen der aktuellen Seite
        (höchstens `limit`), je Angabe eine Abfrage über vorhandene Indizes."""
        if not items:
            return []
        id_rows = db.execute(text("SELECT public_id, id FROM app_user WHERE public_id = ANY(:ids)"), {"ids": [item.id for item in items]}).all()
        internal = {public_id: user_id for public_id, user_id in id_rows}
        ids = list(internal.values())
        # idx_auth_event_user_ts (actor_user_id, ts): je Konto ein Indexzugriff.
        last_login = dict(db.execute(
            text(
                "SELECT u.id, (SELECT max(e.ts) FROM auth_event e WHERE e.actor_user_id = u.id "
                "AND e.event_type = 'login.success') FROM app_user u WHERE u.id = ANY(:ids)"
            ),
            {"ids": ids},
        ).all())
        factors = db.execute(
            text("SELECT user_id, factor_type, count(*) FROM user_mfa_factor WHERE user_id = ANY(:ids) GROUP BY user_id, factor_type"),
            {"ids": ids},
        ).all()
        # idx_account_token_open (user_id, purpose) WHERE used_at IS NULL AND revoked_at IS NULL
        invited = set(db.scalars(
            text(
                "SELECT DISTINCT user_id FROM account_token WHERE user_id = ANY(:ids) AND purpose IN ('invite', 'login_confirm') "
                "AND used_at IS NULL AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at > now())"
            ),
            {"ids": ids},
        ))
        return build_admin_user_rows(items, internal, last_login=last_login, factors=[(u, t, int(c)) for u, t, c in factors], invited=invited)

    def get_user(self, db: Session, user_id: int) -> UserRead | None:
        return self.user_service.admin_get_user(db, user_id)

    def create_user(self, db: Session, payload: UserCreate) -> UserRead:
        return self.user_service.admin_create_user(db, payload)

    def update_user(self, db: Session, user_id: int, payload: UserUpdate) -> UserRead | None:
        return self.user_service.admin_update_user(db, user_id, payload)

    def remove_login(self, db: Session, user_id: int) -> bool:
        """«Login entfernen»: Login aus, alle Sitzungen und offenen Links enden (bestehender Pfad von
        admin_update_user mit Schutz des letzten Administrators), danach fallen Passwort und alle
        Faktoren/Passkeys weg. Die Person bleibt mit ihrer Geschichte in der Organisation. False,
        wenn es das Konto nicht gibt."""
        user = db.get(AppUser, user_id)
        if user is None:
            return False
        if user.login_enabled:
            self.user_service.admin_update_user(db, user_id, UserUpdate(login_enabled=False))
            db.refresh(user)
        # Auch bei bereits abgeschaltetem Login: offene Einladungs-/Bestätigungslinks und Sitzungen enden
        from app.auth_security import sessions as session_register
        from app.notifications import account as account_notifications

        account_notifications.revoke_all_links(db, user_id)
        session_register.revoke_all(db, user_id, reason="account_changed")
        # Bekannte Geräte, CalDAV-/Kalender-Abo-Zugänge, Claude-Verbindungen samt OAuth-Tokens: bestehende
        # Widerrufsfunktionen (Löschjournal), damit nach einer späteren Reaktivierung nichts davon gilt.
        from app.auth_security import devices as known_devices
        from app.claude_access import connections as claude_connections
        from app.models import CalDavConnection, ClaudeConnection
        from app.models.entities import CalendarFeed
        from app.services import calendar_feed_service
        from app.services.caldav import connections as caldav_connections

        known_devices.revoke_all(db, user_id)
        db.flush()
        for connection in db.scalars(select(CalDavConnection).where(CalDavConnection.user_id == user_id)).all():
            caldav_connections.revoke(db, connection)
        for feed in db.scalars(select(CalendarFeed).where(CalendarFeed.user_id == user_id)).all():
            calendar_feed_service.delete(db, feed)
        for claude in db.scalars(select(ClaudeConnection).where(ClaudeConnection.user_id == user_id)).all():
            claude_connections.revoke(db, claude, reason="admin", actor_user_id=None)
        for factor in db.scalars(select(UserMfaFactor).where(UserMfaFactor.user_id == user_id)).all():
            db.delete(factor)
        user.password_hash = None
        user.preferred_mfa_factor_type = None
        user.session_revoke_at = datetime.now(UTC)
        db.add(user)
        db.commit()
        return True

    def erase_person(self, db: Session, user_id: int) -> bool:
        """«Person löschen (anonymisieren)»: bestehende Löschung der Person (Teilnehmerverwaltung):
        Schutz des letzten Administrators, Löschjournal, E-Mail/IP-Hash im Audit-Log und in den
        Anmeldeereignissen werden geleert. Nicht umkehrbar. False, wenn es das Konto nicht gibt."""
        user = db.get(AppUser, user_id)
        if user is None:
            return False
        from app.auth_security import sessions as session_register
        from app.services.participant_service import ParticipantService

        session_register.revoke_all(db, user_id, reason="account_deleted")
        return ParticipantService().delete_participant(db, user_id, tenant_id=user.tenant_id)



def _has_passkey(db: Session, admin_id: int) -> bool:
    return db.scalar(
        select(UserMfaFactor.id).where(UserMfaFactor.platform_admin_id == admin_id, UserMfaFactor.factor_type == "webauthn").limit(1)
    ) is not None


class PlatformAdminService:
    """Manages the platform-admin accounts themselves (self-service within /admin)."""

    def _read_model(self, admin: PlatformAdmin, roles: tuple[str, ...] | None = None, db: Session | None = None) -> PlatformAdminRead:
        from app.core import platform_authz

        if roles is None and db is not None:
            roles = platform_authz.load_roles(db, admin.id)
        return PlatformAdminRead.model_validate(admin).model_copy(update={"roles": list(roles or ())})

    def list_admins(self, db: Session) -> list[PlatformAdminRead]:
        """Mit Passkey-Anzahl und letzter Anmeldung (1.5.1). Letzte Anmeldung aus auth_event
        (Index idx_auth_event_admin_ts, je Admin ein Indexzugriff); ältere Anmeldungen, die vor
        dem Anmeldeschutz oder ausserhalb der Aufbewahrung liegen, aus audit_log (admin.login)."""
        admins = db.query(PlatformAdmin).order_by(PlatformAdmin.email.asc()).all()
        if not admins:
            return []
        ids = [admin.id for admin in admins]
        from app.core import platform_authz

        roles = platform_authz.load_roles_for(db, ids)
        passkeys = dict(db.execute(
            text(
                "SELECT platform_admin_id, count(*) FROM user_mfa_factor WHERE platform_admin_id = ANY(:ids) "
                "AND factor_type = 'webauthn' GROUP BY platform_admin_id"
            ),
            {"ids": ids},
        ).all())
        last_event = dict(db.execute(
            text(
                "SELECT a.id, (SELECT max(e.ts) FROM auth_event e WHERE e.platform_admin_id = a.id "
                "AND e.event_type = 'admin.login.success') FROM platform_admin a WHERE a.id = ANY(:ids)"
            ),
            {"ids": ids},
        ).all())
        missing = [admin.email for admin in admins if last_event.get(admin.id) is None]
        last_audit: dict[str, datetime] = {}
        if missing:
            last_audit = dict(db.execute(
                text(
                    "SELECT actor_email, max(created_at) FROM audit_log WHERE action = 'admin.login' "
                    "AND actor_email = ANY(:emails) GROUP BY actor_email"
                ),
                {"emails": missing},
            ).all())
        return [
            self._read_model(admin, roles.get(admin.id, ())).model_copy(update={
                "passkey_count": int(passkeys.get(admin.id, 0)),
                "last_login_at": last_event.get(admin.id) or last_audit.get(admin.email),
            })
            for admin in admins
        ]

    def create_admin(self, db: Session, payload: PlatformAdminCreate, *, actor_email: str = "system", actor_admin_id: int | None = None) -> PlatformAdminRead:
        from app.core import platform_authz

        # Dieselbe Passwortregel wie für Konten, inkl. Leak-Prüfung (SEC-AUTH-015)
        ensure_password_acceptable(payload.password, personal=(payload.email, payload.display_name))
        from app.services.admin_mfa_service import default_passkey_setup_until

        role = platform_authz.normalize_role(payload.role)
        if actor_admin_id is not None:
            actor_row = db.get(PlatformAdmin, actor_admin_id)
            actor_permissions = platform_authz.effective_permissions(platform_authz.load_roles(db, actor_admin_id), actor_row.role if actor_row else None)
            if not platform_authz.can_grant(actor_permissions, role):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Role exceeds your own permissions")
        admin = PlatformAdmin(
            email=payload.email,
            display_name=payload.display_name,
            password_hash=hash_password(payload.password),
            is_active=payload.is_active,
            # Spalte bis 1.19 zuerst «nur lesen»; die Rolle setzt die Zuweisung (Trigger hält die Spalte gleich)
            role="support",
            # Frist für die Ersteinrichtung des Passkeys (Audit B-02): die Person meldet sich rasch an
            passkey_setup_until=default_passkey_setup_until(),
        )
        db.add(admin)
        db.flush()
        platform_authz.set_admin_role(db, admin.id, role, actor_email=actor_email, actor_admin_id=actor_admin_id)
        db.commit()
        db.refresh(admin)
        return self._read_model(admin, db=db)

    def update_admin(self, db: Session, admin_id: int, payload: PlatformAdminUpdate, *, current_admin_id: int) -> PlatformAdminRead | None:
        # Passwort vor der Sperre prüfen und hashen (Leak-Prüfung per HTTP, PBKDF2): die Sperre
        # aller Admin-Zeilen soll Logins nicht so lange aufhalten
        new_hash = None
        if payload.password:
            target = db.get(PlatformAdmin, admin_id)
            if target is None:
                return None
            ensure_password_acceptable(payload.password, personal=(target.email, payload.display_name or target.display_name))
            new_hash = hash_password(payload.password)
        # Alle Admin-Zeilen sperren (Audit B-07): zwei gleichzeitige Herabstufungen/Deaktivierungen
        # können nicht beide «es bleibt noch ein Owner» sehen
        db.execute(select(PlatformAdmin.id).order_by(PlatformAdmin.id).with_for_update())
        admin = db.get(PlatformAdmin, admin_id, populate_existing=True)
        if admin is None:
            return None
        # Handelnde Person nach der Sperre neu lesen: wurde sie inzwischen deaktiviert oder
        # herabgestuft, darf sie nichts mehr ändern
        actor = db.get(PlatformAdmin, current_admin_id, populate_existing=True)
        from app.core import platform_authz

        actor_permissions = platform_authz.effective_permissions(platform_authz.load_roles(db, current_admin_id), actor.role if actor else None)
        if actor is None or not actor.is_active or "platform.admins.manage" not in actor_permissions:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Owner role required")
        new_role = platform_authz.normalize_role(payload.role) if payload.role is not None else None
        target_roles = platform_authz.load_roles(db, admin_id)
        # Nur Konten mit höchstens den eigenen Rechten verwalten (Passwort, Status, Rolle)
        if not platform_authz.permissions_for_roles(target_roles) <= actor_permissions:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Target account has more permissions than you")
        if new_role is not None and target_roles != (new_role,):
            # Niemand ändert die eigene Rolle; vergeben wird nur nach unten (Rechte der Rolle ⊆ eigene Rechte)
            if admin_id == current_admin_id:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot change your own admin role")
            if not platform_authz.can_grant(actor_permissions, new_role):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Role exceeds your own permissions")
        else:
            new_role = None
        if payload.is_active is False and admin_id == current_admin_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot deactivate your own admin account")
        if payload.is_active is False:
            remaining_active = db.query(PlatformAdmin).filter(PlatformAdmin.id != admin_id, PlatformAdmin.is_active.is_(True)).count()
            if remaining_active == 0:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="At least one active admin account is required")
        loses_owner = platform_authz.OWNER in target_roles and (
            (new_role is not None and new_role != platform_authz.OWNER) or payload.is_active is False
        )
        if loses_owner:
            remaining_owners = db.query(PlatformAdmin).filter(
                PlatformAdmin.id != admin_id, platform_authz.owner_condition(), PlatformAdmin.is_active.is_(True)
            ).count()
            if remaining_owners == 0:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="At least one active owner admin account is required")
        reopened_setup = False
        if payload.display_name is not None:
            admin.display_name = payload.display_name
        if new_hash is not None:
            admin.password_hash = new_hash
            # Password change invalidates all existing sessions
            admin.session_revoke_at = datetime.now(UTC)
        if payload.is_active is False:
            # Deactivation invalidates all existing sessions
            admin.session_revoke_at = datetime.now(UTC)
        if (payload.password or (payload.is_active and not admin.is_active)) and not _has_passkey(db, admin.id):
            # Neues Passwort bzw. Reaktivierung durch eine Owner-Person (mit Passkey bestätigt) gilt
            # als neue Freigabe der Passkey-Ersteinrichtung (Audit B-02)
            from app.services.admin_mfa_service import default_passkey_setup_until

            admin.passkey_setup_until = default_passkey_setup_until()
            reopened_setup = True
        if payload.is_active is not None:
            admin.is_active = payload.is_active
        db.add(admin)
        if loses_owner:
            # Vier-Augen (RB3): offene oder freigegebene Anträge des Kontos enden mit der Owner-Rolle
            from app.services import admin_approval_service

            admin_approval_service.mark_all_open_expired_for(db, admin.id)
        if new_role is not None:
            platform_authz.set_admin_role(
                db, admin.id, new_role, actor_email=actor.email, actor_admin_id=current_admin_id,
            )
        if reopened_setup:
            # Neue Frist (TOFU) sichtbar machen: Check «Sicherheitsereignisse» (Security-Review H2)
            from app.services.audit_service import AuditService

            actor_row = db.get(PlatformAdmin, current_admin_id)
            AuditService().log(
                db, action="admin.passkey_setup_allowed", actor_email=actor_row.email if actor_row else None,
                entity_type="platform_admin", entity_id=admin.id, details={"via": "panel"}, commit=False,
            )
        db.commit()
        db.refresh(admin)
        return self._read_model(admin, db=db)
