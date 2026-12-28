from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from fastapi import HTTPException, status

from app.core.password_policy import ensure_password_acceptable
from app.core.rate_limit import consume_attempt, release_attempt
from app.core.permissions import P
from app.core.security import CurrentUser, hash_password, require_permission, verify_password
from app.core.tenant_scope import tenant_scope_suspended
from app.models import AppUser, Tenant, UserMfaFactor
from app.notifications import account as account_notifications
from app.services import public_id_service, user_limit_service
from app.services import role_service
from app.services.access_service import AccessService
from app.services.tenant_locale import default_language_for
from app.repositories.user_repository import UserRepository
from app.schemas.user import (
    LEFT_BEFORE_JOINED,
    UserCreate,
    UserPasswordChange,
    UserRead,
    UserSelfUpdate,
    UserUpdate,
)


# Account-scoped lockout on self-service current_password guesses (audit finding, 2026-08-27):
# /me/password lets an authenticated user try arbitrary current_password values with no cap,
# so a hijacked/idle session (or a shared device) could brute-force the account's real
# password via this endpoint even without the login form. Mirrors the login lockout pattern
# in auth_service.py, keyed by the authenticated user's id rather than email since the caller
# is already authenticated here.
# Kuratierte Fehler mit stabilem Code (F-291): das Frontend übersetzt security.apiErrors.<code>
LOGIN_EMAIL_REQUIRED = {"code": "login_email_required", "message": "Eine E-Mail-Adresse ist für einen Login erforderlich"}
_PASSWORD_WITHOUT_LOGIN = {"code": "password_without_login", "message": "Ein Passwort gibt es nur zusammen mit einem Login"}
_ROLES_AMBIGUOUS = {"code": "roles_ambiguous", "message": "Entweder role_ids oder system_role angeben, nicht beides"}

_PASSWORD_CHANGE_ATTEMPT_LIMIT = 10
_PASSWORD_CHANGE_WINDOW_SECONDS = 15 * 60

# NOT-NULL-Spalten, die in den Update-Schemas optional sind (None = nicht angegeben). Ein
# ausdrückliches null im Body zählt wie Weglassen - sonst schrieb das UPDATE NULL in die Spalte
# (IntegrityError: 400 plus Eintrag im Fehlerprotokoll, obwohl nur die Eingabe unvollständig war).
_NULL_MEANS_UNCHANGED = ("notify_without_login", "preferred_language", "login_enabled", "external_identity_json")


def _drop_null_required(values: dict) -> None:
    for key in _NULL_MEANS_UNCHANGED:
        if key in values and values[key] is None:
            values.pop(key)


def login_email_changes(current_email: str | None, values: dict) -> bool:
    """Ändert ``values`` die (normalisierte) E-Mail-Adresse? Für Konten mit Login heisst das: neue
    Login-Adresse, an die «Passwort vergessen» künftig den Link schickt."""
    if "email" not in values:
        return False
    return (values["email"] or "").strip().lower() != (current_email or "").strip().lower()



def _ensure_dpa_for_login(db: Session, tenant_id: int) -> None:
    """Einrichtung 1.11 (Entscheid E2): neue Vereine im Assistenten-Modus vergeben Logins erst nach
    angenommenem AVV - auch über Benutzer und Personen, nicht nur über die Einladung (409 dpa_required)."""
    from app.services.setup import service as setup_service

    setup_service.ensure_dpa_accepted(db, tenant_id)


def _reject_password_without_login(password: str | None, login_enabled: bool | None) -> None:
    if password and not login_enabled:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=_PASSWORD_WITHOUT_LOGIN)


def _reject_ambiguous_create(payload: UserCreate) -> None:
    """Vor dem Anlegen (nichts geflusht): Passwort ohne Login und mehrdeutige Rollen (F-293)."""
    _reject_password_without_login(payload.password, payload.login_enabled)
    if payload.role_ids is not None and payload.system_role is not None:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=_ROLES_AMBIGUOUS)

def _newly_returned_account(user: AppUser, values: dict) -> bool:
    from app.services.participant_service import _newly_returned

    return _newly_returned(user, values)


class UserService:
    """A user belongs to exactly one tenant (app_user.tenant_id) and has one or more of that
    tenant's roles (user_role, see role_service). The tenant entry points (list_users/get_user/
    create_user/update_user/delete_user, all access.manage) only ever see and touch users of the
    actor's own tenant and apply role_service's guards (no privilege escalation, last capable
    admin, no self-removal). The admin_* entry points are the unscoped counterparts for the
    platform-admin panel (actor=None: no escalation guard, last-admin guard still applies)."""

    def __init__(self, repository: UserRepository | None = None) -> None:
        self.repository = repository or UserRepository()
        self.access_service = AccessService()

    def _read_models(self, db: Session, users: list[AppUser]) -> list[UserRead]:
        if not users:
            return []
        tenants = {
            tenant.id: tenant
            for tenant in db.scalars(select(Tenant).where(Tenant.id.in_({user.tenant_id for user in users})))
        }
        roles = role_service.assignments_by_user(db, [user.id for user in users])
        # Nur ob ein Faktor existiert (MFA-Status in «Logins & Rollen»), keine Faktordetails.
        with_mfa = set(
            db.scalars(select(UserMfaFactor.user_id).where(UserMfaFactor.user_id.in_([user.id for user in users])).distinct())
        )
        pending = account_notifications.pending_email_changes(db, [user.id for user in users])
        from app.services.connections.hitobito import ownership

        managed: dict[int, ownership.Managed] = {}
        for tenant_id in {user.tenant_id for user in users}:
            managed.update(ownership.managed_for(db, tenant_id, [user.id for user in users if user.tenant_id == tenant_id]))
        result = []
        for user in users:
            owner = managed.get(user.id)
            pending_new = pending[user.id].new_email if user.id in pending else None
            external_identity = user.external_identity_json or {}
            tenant = tenants[user.tenant_id]
            result.append(
                UserRead(
                    id=user.public_id,
                    tenant_id=tenant.public_id,
                    tenant_name=tenant.name,
                    roles=[role_service.role_ref(role, expires_at) for role, expires_at in roles.get(user.id, [])],
                    first_name=user.first_name,
                    last_name=user.last_name,
                    display_name=user.display_name,
                    email=user.email,
                    preferred_language=user.preferred_language,
                    is_active=user.is_active,
                    external_identity_json=external_identity,
                    login_enabled=user.login_enabled,
                    mfa_enabled=user.id in with_mfa,
                    pending_email=pending[user.id].new_email if user.id in pending else None,
                    pending_email_expires_at=pending[user.id].expires_at if user.id in pending else None,
                    pending_email_effective_at=pending[user.id].effective_at if user.id in pending and pending[user.id].confirmed_at else None,
                    joined_at=user.joined_at,
                    left_at=user.left_at,
                    created_at=user.created_at,
                    updated_at=user.updated_at,
                    external_source=owner.instance if owner else None,
                    external_source_name=owner.source_name if owner else None,
                    external_managed_fields=list(ownership.MANAGED_FIELDS) if owner else [],
                    external_url=owner.url if owner else None,
                    external_pending_email=bool(owner and pending_new and owner.email_requested == (pending_new or "").strip().lower()),
                    external_email_suggestion=owner.email_suggested if owner and user.login_enabled else None,
                    external_email_suggestion_hidden=bool(owner and user.login_enabled and owner.email_suggestion_hidden),
                )
            )
        return result

    def _read_model(self, db: Session, user: AppUser) -> UserRead:
        return self._read_models(db, [user])[0]

    def _tenant_user(self, db: Session, user_id: int, actor: CurrentUser) -> AppUser | None:
        """The user, but only if they belong to the actor's tenant. None (-> 404, not 403) for
        a user of another tenant, so an admin can't probe which user ids exist elsewhere."""
        user = self.repository.get(db, user_id)
        if user is None or user.tenant_id != actor.current_tenant_id:
            return None
        return user

    def list_all_users(self, db: Session) -> list[UserRead]:
        """Unscoped listing across every tenant - only for the platform-admin panel."""
        return self._read_models(db, self.repository.list(db))

    def list_users(self, db: Session, actor: CurrentUser):
        require_permission(actor, P.ACCESS_MANAGE)
        # Logins ausgetretener Personen sind gesperrt (AppUser.has_left) und erscheinen hier nicht mehr;
        # die Person bleibt in der Mitgliederliste unter «Ausgetreten».
        users = [user for user in self.repository.list_by_tenant(db, actor.current_tenant_id) if not user.has_left]
        return self._read_models(db, users)

    def get_user(self, db: Session, user_id: int, actor: CurrentUser):
        require_permission(actor, P.ACCESS_MANAGE)
        user = self._tenant_user(db, user_id, actor)
        return self._read_model(db, user) if user is not None else None

    def admin_get_user(self, db: Session, user_id: int) -> UserRead | None:
        """Unscoped single-user lookup for the platform-admin panel."""
        user = self.repository.get(db, user_id)
        if user is None:
            return None
        return self._read_model(db, user)

    def get_self(self, db: Session, actor: CurrentUser) -> UserRead:
        user = self.repository.get(db, actor.user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        return self._read_model(db, user)

    def _new_app_user(self, db: Session, payload: UserCreate, *, tenant_id: int, actor: CurrentUser | None = None) -> AppUser:
        if payload.login_enabled:
            self.ensure_login_email_available(db, payload.email, actor=actor)
        return AppUser(
            tenant_id=tenant_id,
            first_name=payload.first_name,
            last_name=payload.last_name,
            display_name=payload.display_name,
            email=payload.email.strip().lower() if payload.email and payload.email.strip() else None,
            login_enabled=payload.login_enabled,
            joined_at=payload.joined_at,
            left_at=payload.left_at,
            password_hash=hash_password(payload.password) if payload.password else None,
            preferred_language=payload.preferred_language or default_language_for(db, tenant_id),
            is_active=payload.is_active,
            external_identity_json=payload.external_identity_json or {},
        )

    def create_user(self, db: Session, payload: UserCreate, actor: CurrentUser):
        require_permission(actor, P.ACCESS_MANAGE)
        _reject_ambiguous_create(payload)
        if payload.login_enabled:
            _ensure_dpa_for_login(db, actor.current_tenant_id)
        if payload.password:
            tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == actor.current_tenant_id))
            ensure_password_acceptable(payload.password, personal=(payload.first_name, payload.last_name, payload.display_name, payload.email, tenant_name))
        if payload.tenant_id is not None and payload.tenant_id != actor.current_tenant_public_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Users can only be created in the own tenant")
        if payload.login_enabled and payload.is_active:
            user_limit_service.ensure_login_capacity(db, actor.current_tenant_id)
        confirm_login = payload.login_enabled and account_notifications.mail_configured(db)
        if confirm_login:
            # 1.10: der Login wird erst mit der Bestätigung der Adresse aktiv - ob sie auf hocX schon
            # vergeben ist, erfährt die Verwaltung so nicht (Antwort für freie/vergebene gleich).
            payload = payload.model_copy(update={"login_enabled": False})
        user = self._new_app_user(db, payload, tenant_id=actor.current_tenant_id, actor=actor)
        self.repository.create(db, user)
        self._assign_initial_roles(db, actor, user, payload)
        if confirm_login:
            self._issue_login_link(db, user, payload.password, actor)
        db.commit()
        return self._read_model(db, user)

    @staticmethod
    def _issue_login_link(db: Session, user: AppUser, password: str | None, actor: CurrentUser) -> None:
        """Login über einen Vereins-Pfad: mit gesetztem Passwort ein Bestätigungslink
        (``login_confirm``), ohne Passwort eine Einladung. Ohne Commit."""
        if not (user.email or "").strip():
            raise HTTPException(status_code=400, detail=LOGIN_EMAIL_REQUIRED)
        if password:
            account_notifications.request_login_confirm(db, user, password_hash=hash_password(password), actor_user_id=actor.user_id)
        else:
            account_notifications.limit_link_mails(actor.user_id)
            account_notifications.invite(db, user, actor_user_id=actor.user_id, commit=False)

    def _assign_initial_roles(self, db: Session, actor: CurrentUser | None, user: AppUser, payload: UserCreate) -> None:
        """Neue Konten: angegebene Rollen (Schutzregeln von role_service) oder die Standardrolle
        reader ("Mitglied")."""
        db.flush()
        roles = self._requested_roles(db, user.tenant_id, payload.role_ids, payload.system_role)
        if roles is None:
            role_service.assign_default_role(db, user)
            return
        role_service.set_user_roles(db, actor, user, roles)

    def _requested_roles(self, db: Session, tenant_id: int, role_ids: list | None, system_role: str | None):
        """role_ids (Rollen des Mandanten per public_id) oder system_role (genau eine Standardrolle,
        für das Plattform-Admin-Panel). None = keine Angabe. Beides zugleich ist mehrdeutig (F-293):
        422 statt still role_ids zu nehmen."""
        if role_ids is not None and system_role is not None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=_ROLES_AMBIGUOUS)
        if role_ids is not None:
            return role_service.resolve_roles(db, tenant_id, role_ids)
        if system_role is not None:
            return [role_service.system_role(db, tenant_id, system_role)]
        return None

    def admin_create_user(self, db: Session, payload: UserCreate) -> UserRead:
        """Unscoped user creation for the platform-admin panel - the tenant is picked explicitly."""
        if payload.tenant_id is None:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="tenant_id is required")
        _reject_ambiguous_create(payload)
        tenant_id = public_id_service.resolve_internal_id(db, Tenant, payload.tenant_id)
        if tenant_id is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")
        if payload.password:
            tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == tenant_id))
            ensure_password_acceptable(payload.password, personal=(payload.first_name, payload.last_name, payload.display_name, payload.email, tenant_name))
        user = self._new_app_user(db, payload, tenant_id=tenant_id)
        self.repository.create(db, user)
        self._assign_initial_roles(db, None, user, payload)
        db.commit()
        return self._read_model(db, user)

    def update_user(self, db: Session, user_id: int, payload: UserUpdate, actor: CurrentUser):
        require_permission(actor, P.ACCESS_MANAGE)
        user = self._tenant_user(db, user_id, actor)
        if user is None:
            return None
        return self._update_user_core(db, user, payload, actor)

    def admin_update_user(self, db: Session, user_id: int, payload: UserUpdate) -> UserRead | None:
        """Unscoped update for the platform-admin panel - no tenant gate."""
        user = self.repository.get(db, user_id)
        if user is None:
            return None
        return self._update_user_core(db, user, payload, actor=None)

    def _update_user_core(self, db: Session, user: AppUser, payload: UserUpdate, actor: CurrentUser | None):
        was_login_enabled = bool(user.login_enabled)
        if actor is not None and payload.login_enabled and not was_login_enabled:
            _ensure_dpa_for_login(db, actor.current_tenant_id)
        old_email = user.email
        values = payload.model_dump(exclude_unset=True, exclude={"password", "role_ids", "role_expirations", "system_role"})
        _drop_null_required(values)
        if "email" in values:
            values["email"] = values["email"].strip().lower() if values["email"] and values["email"].strip() else None
        from app.services.connections.hitobito import ownership

        if actor is not None:
            # Datenhoheit hitobito (1.12): übernommene Felder nur in hitobito ändern
            ownership.ensure_editable(db, user, values)
        else:
            # Plattform-Admin-Panel: Ausnahme, aber protokolliert (nur Feldnamen)
            ownership.audit_platform_override(db, user, values)
        if actor is not None and user.id != actor.user_id:
            # Keine Konto-Übernahme Höherberechtigter (Passwort, Login, E-Mail, Aktiv).
            role_service.ensure_can_manage_account(db, actor, user.id)
        roles = self._requested_roles(db, user.tenant_id, payload.role_ids, payload.system_role)
        # Ablaufdaten je Rolle (1.18, Paket 7): public_id -> Zeitpunkt (None = unbefristet), nur für die
        # Rollen dieser Zuweisung bzw. die bereits zugewiesenen. apply_role_expirations prüft, dass die
        # Rolle zugewiesen und benutzerdefiniert ist (Systemrollen 400).
        expirations_internal: dict[int, datetime | None] = {}
        if payload.role_expirations:
            scope = roles if roles is not None else role_service.resolve_roles(db, user.tenant_id, list(payload.role_expirations))
            by_public = {r.public_id: r.id for r in scope}
            for public_id, when in payload.role_expirations.items():
                internal = by_public.get(public_id)
                if internal is None:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unbekannte Rolle")
                expirations_internal[internal] = when
        if actor is not None:
            current_role_ids = {role.id for role in role_service.roles_by_user(db, [user.id]).get(user.id, [])}
            if (
                payload.password
                or (payload.login_enabled is not None and payload.login_enabled != bool(user.login_enabled))
                or (roles is not None and {role.id for role in roles} != current_role_ids)
                # Erteilen/Verlängern eines befristeten Rechts verlangt ebenfalls den 2. Faktor (Paket 7)
                or bool(expirations_internal)
                or (was_login_enabled and login_email_changes(user.email, values))
                # Konto wieder aktivieren bzw. Wiedereintritt: das Konto kann sich danach wieder anmelden
                or (payload.is_active is True and not user.is_active)
                or _newly_returned_account(user, values)
            ):
                # Passwort setzen, Login und Rollen ändern = Konto- bzw. Rechtevergabe: frische
                # Anmeldung nötig (SEC-AUTH-010). Gilt für /users und /participants. Ebenso die
                # Login-E-Mail: über «Passwort vergessen» an die neue Adresse wirkt sie wie
                # Passwort setzen (Konto-Übernahme), auch beim eigenen Konto.
                from app.auth_security.step_up import ADMIN, require_recent_auth

                require_recent_auth(actor, kind=ADMIN, action="user.update_access")
            if was_login_enabled and login_email_changes(user.email, values):
                from app.auth_security.action_confirm import ensure_own_login_email_via_profile

                ensure_own_login_email_via_profile(actor, user.id)
        if payload.password:
            tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == user.tenant_id))
            ensure_password_acceptable(payload.password, personal=(user.first_name, user.last_name, user.display_name, values.get("email", user.email), tenant_name))
        login_enabled = user.login_enabled if payload.login_enabled is None else payload.login_enabled
        # Entscheid E10 (F-293): ein Passwort für eine Person ohne Login wurde gespeichert, ohne dass
        # sie sich anmelden konnte - jetzt 422
        _reject_password_without_login(payload.password, login_enabled)
        # 1.10: Vereins-Pfade (actor gesetzt) prüfen nicht, ob eine Login-Adresse frei ist - eine
        # neue Login-Adresse und ein neuer Login werden erst mit dem Link an die Adresse wirksam.
        # Der Plattform-Admin (actor None) und Installationen ohne Mailversand bleiben beim direkten Weg.
        confirm_by_link = actor is not None and login_enabled and account_notifications.mail_configured(db)
        pending_email: str | None = None
        confirm_login = False
        if login_enabled:
            email = values.get("email", user.email)
            if not email or not email.strip():
                raise HTTPException(status_code=400, detail=LOGIN_EMAIL_REQUIRED)
            if not user.login_enabled and not payload.password:
                raise HTTPException(status_code=400, detail={"code": "login_password_required", "message": "Für einen Login braucht das Konto ein Passwort"})
            if not confirm_by_link:
                self.ensure_login_email_available(db, email, excluding_user_id=user.id, actor=actor)
            elif user.login_enabled:
                if "email" in values:
                    candidate = values.pop("email")
                    # Unveränderte Adresse (Formular schickt alle Felder) lässt eine offene Änderung stehen
                    if login_email_changes(user.email, {"email": candidate}):
                        pending_email = candidate
            else:
                confirm_login = True
                values.pop("login_enabled", None)
                login_enabled = False
        joined_at = values.get("joined_at", user.joined_at)
        left_at = values.get("left_at", user.left_at)
        if joined_at and left_at and left_at < joined_at:
            raise HTTPException(status_code=400, detail=LEFT_BEFORE_JOINED)
        # Benutzerlimit (Abo): nur wenn ein weiteres Konto mit Login aktiv wird; das
        # Plattform-Admin-Panel (actor None) darf darüber hinaus gehen.
        # Ein Login, der erst mit der Bestätigung aktiv wird, zählt schon hier (wie die Einladung)
        will_count = user_limit_service.counts_towards_limit(login_enabled or confirm_login, values.get("is_active", user.is_active), left_at)
        if actor is not None and will_count and not user_limit_service.counts_towards_limit(user.login_enabled, user.is_active, user.left_at):
            # F-376: den Stand des Kontos erst nach der Mandantensperre lesen - hat eine parallele
            # Anfrage den Login eben eingeschaltet, zählt das Konto schon und braucht keinen Platz
            # mehr (sonst unnötiges 409 user_limit_reached). Die Sperre hält ensure_login_capacity.
            db.execute(select(Tenant.id).where(Tenant.id == user.tenant_id).with_for_update())
            db.refresh(user, attribute_names=["login_enabled", "is_active", "left_at"])
            if not user_limit_service.counts_towards_limit(user.login_enabled, user.is_active, user.left_at):
                user_limit_service.ensure_login_capacity(db, user.tenant_id, for_user_id=user.id)
        if payload.password and not confirm_login:
            values["password_hash"] = hash_password(payload.password)
            # Password change invalidates all existing sessions
            values["session_revoke_at"] = datetime.now(UTC)
        from app.services.participant_service import _newly_left, _newly_returned

        # Austritt bzw. Wiedereintritt: alte Sitzungen und Einmal-Links enden (wie Deaktivieren)
        returned = _newly_returned(user, values)
        newly_left = _newly_left(user, values) or returned
        if payload.password or payload.is_active is False or payload.login_enabled is False or newly_left or (
            "email" in values and (values["email"] or "") != (user.email or "").strip().lower()
        ):
            # Offene Einmal-Links («Passwort vergessen», Einladung) gelten nicht mehr
            account_notifications.revoke_all_links(db, user.id)
        if payload.is_active is False or (newly_left and user.login_enabled):
            # Deactivation (oder Austritt, has_left) invalidates all existing sessions
            values["session_revoke_at"] = datetime.now(UTC)
        if payload.login_enabled is False:
            # Disabling login invalidates all existing sessions
            values.setdefault("session_revoke_at", datetime.now(UTC))
        if "session_revoke_at" in values:
            from app.auth_security import sessions as session_register

            session_register.revoke_all(db, user.id, reason="account_changed")
        # Deaktivieren, Login entziehen und Rollen ändern dürfen den letzten Administrator nicht
        # treffen und nicht die eigene Benutzerverwaltung entziehen (role_service.admin_guard).
        with role_service.admin_guard(db, user.tenant_id, actor, affects_actor=actor is not None and user.id == actor.user_id):
            if values:
                self.repository.update(db, user, values)
            if roles is not None:
                role_service.set_user_roles(db, actor, user, roles)
            # Nach dem Zuweisen: Ablaufdaten einzelner Rollen setzen/entfernen (1.18, Paket 7).
            if expirations_internal:
                role_service.apply_role_expirations(db, actor, user, expirations_internal)

        if payload.is_active is not None:
            self.access_service.sync_user_access_from_participants(db, user_id=user.id, tenant_id=user.tenant_id)
        if confirm_login:
            self._issue_login_link(db, user, payload.password, actor)
        if pending_email is not None:
            account_notifications.request_email_change(db, user, pending_email, actor_user_id=actor.user_id)
        if payload.password and was_login_enabled:
            # Neues Passwort durch die Verwaltung: Hinweis an die Person (nicht beim erstmaligen Login)
            account_notifications.notify_security(db, user, "security.password_changed", by_admin=actor is None or actor.user_id != user.id)
        if was_login_enabled and "email" in values:
            # Login-E-Mail geändert: Hinweis an die bisherige Adresse (Audit Bereich 05)
            account_notifications.notify_email_changed(db, user, old_email, by_admin=actor is None or actor.user_id != user.id)
        if returned:
            # Wiedereintritt: offenen/abgelehnten Löschvorschlag für die Kontaktdaten entfernen (P7).
            from app.services import tenant_retention_service

            tenant_retention_service.drop_contact_exit_proposals(db, user.tenant_id, user.id)
        db.commit()
        return self._read_model(db, user)

    def ensure_login_email_available(
        self, db: Session, email: str, *, excluding_user_id: int | None = None, actor: CurrentUser | None = None,
    ) -> None:
        """Direkte Eindeutigkeitsprüfung (409 ``login_email_taken``). Seit 1.10 nur noch für den
        Plattform-Admin und - als bekanntes Rest-Orakel - für Vereins-Pfade ohne eingerichteten
        Mailversand (SECURITY-RULES 1.6). Mit ``actor`` (Vereins-Pfad): Rate-Limit je handelnder
        Person VOR der Prüfung und ein Sicherheitsereignis bei einem Treffer (nur Plattform-Admin)."""
        if actor is not None:
            from app.core.rate_limit import enforce_rate_limit

            enforce_rate_limit(f"login-email-check:{actor.user_id}", limit=20, period_seconds=60 * 60)
        statement = select(AppUser.id).where(AppUser.login_enabled.is_(True), AppUser.email == email.strip().lower())
        if excluding_user_id is not None:
            statement = statement.where(AppUser.id != excluding_user_id)
        # Login-E-Mails sind plattformweit eindeutig: die Prüfung muss auch Konten anderer
        # Mandanten sehen (Row-Level-Security, app/core/tenant_scope.py) und gibt nur Ja/Nein zurück.
        with tenant_scope_suspended(db):  # rls-ok: plattformweite Eindeutigkeit, liefert nur Ja/Nein
            taken = db.scalar(statement) is not None
        if taken:
            if actor is not None:
                from app.auth_security import events

                events.record(
                    event_type="login_email.direct_conflict", outcome="info", user_id=actor.user_id,
                    tenant_id=actor.current_tenant_id, details={"reason": "mail_off"},
                )
            raise HTTPException(status_code=409, detail={"code": "login_email_taken", "message": "Diese E-Mail-Adresse wird bereits für einen Login verwendet"})

    def delete_user(self, db: Session, user_id: int, actor: CurrentUser) -> bool:
        require_permission(actor, P.ACCESS_MANAGE)
        user = self.repository.get(db, user_id)
        if user is None:
            return False
        if actor.user_id == user_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot delete your own admin account")
        if user.tenant_id != actor.current_tenant_id:
            # 404, not 403 - see _tenant_user (avoids cross-tenant user-id enumeration).
            return False
        role_service.ensure_can_manage_account(db, actor, user.id)
        # 1.19 (Register B-10, Entscheid): ein Konto löschen verlangt eine frische Bestätigung - nach den
        # Rechte- und Schutzprüfungen, damit eine fehlende Berechtigung nicht erst nach dem Faktor fragt.
        from app.auth_security.step_up import ADMIN, require_recent_auth

        require_recent_auth(actor, kind=ADMIN, action="user.delete")
        from app.services.participant_service import ParticipantService
        return ParticipantService().delete_participant(db, user_id, tenant_id=user.tenant_id)

    def update_self(self, db: Session, actor: CurrentUser, payload: UserSelfUpdate):
        user = self.repository.get(db, actor.user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        values = payload.model_dump(exclude_unset=True)
        _drop_null_required(values)
        # Veraltete Editor-Vorlieben (Akkordeon/Rad-Effekt, bis 1.5) werden ignoriert und gespeicherte
        # Altwerte beim nächsten Speichern entfernt
        values.pop("protocol_accordion_enabled", None)
        values.pop("protocol_wheel_enabled", None)
        stored = dict(user.external_identity_json or {})
        if "protocol_accordion_enabled" in stored or "protocol_wheel_enabled" in stored:
            stored.pop("protocol_accordion_enabled", None)
            stored.pop("protocol_wheel_enabled", None)
            values["external_identity_json"] = stored
        if values:
            self.repository.update(db, user, values)
            db.commit()
        return self._read_model(db, user)

    def change_own_password(self, db: Session, actor: CurrentUser, payload: UserPasswordChange) -> UserRead:
        """Self-service password change while logged in. Requires the current password as
        confirmation (unlike the tenant-admin password-set path in _update_user_core, which
        an admin can use without knowing the target's old password). On success the new hash
        is stored and session_revoke_at is bumped so other active sessions using the old
        password are logged out - the same pattern already used there."""
        user = self.repository.get(db, actor.user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        lockout_key = f"password-change:{actor.user_id}"
        # Zählen vor Prüfen (SEC-AUTH-003), Erfolg gibt den Versuch zurück
        consume_attempt(lockout_key, limit=_PASSWORD_CHANGE_ATTEMPT_LIMIT, period_seconds=_PASSWORD_CHANGE_WINDOW_SECONDS)
        if not user.password_hash or not verify_password(payload.current_password, user.password_hash):
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "wrong_current_password", "message": "Aktuelles Passwort ist nicht korrekt"})
        release_attempt(lockout_key)
        from app.services.step_up_service import password_confirms_identity

        if not password_confirms_identity(user, actor.auth_time):
            # Geleaktes Passwort als «aktuelles Passwort» belegt nichts, solange die Sitzung älter ist
            # als die Markierung (altes Cookie + öffentlich bekanntes Passwort = Kontoübernahme).
            # Neu anmelden (zweiter Faktor/E-Mail-Code) oder «Passwort vergessen» (Review 1.5.2).
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "password_breached_relogin", "message": "Bitte melde dich neu an, um das Passwort zu ändern"})
        # Passwortregel überall (SEC-AUTH-015), nicht nur bei Reset/Einladung
        tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == user.tenant_id))
        ensure_password_acceptable(payload.new_password, personal=(user.first_name, user.last_name, user.display_name, user.email, tenant_name))

        self.repository.update(
            db,
            user,
            {
                "password_hash": hash_password(payload.new_password),
                "session_revoke_at": datetime.now(UTC),
            },
        )
        account_notifications.revoke_all_links(db, user.id)
        account_notifications.notify_security(db, user, "security.password_changed")
        db.commit()
        return self._read_model(db, user)
