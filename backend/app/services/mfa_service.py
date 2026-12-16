from __future__ import annotations

import json
import logging
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth_security import events, mfa_incomplete
from app.auth_security.guard import consume_factor_attempt, count_invalid_token, refund_factor_attempt
from app.core.audit_context import current_client_ip
from app.core.rate_limit import enforce_rate_limit
from app.core.secret_crypto import decrypt_secret, encrypt_secret
from app.core import passkey_policy
from app.core.mfa_policy import account_requires_mfa, forget_ended_grace, mfa_grace_until
from app.core.permissions import P
from app.core.tenant_mfa import tenant_requires_mfa
from app.core.tenant_scope import tenant_scope_suspended
from app.core.security import CurrentUser, build_current_user, epoch_microseconds, require_permission, token_predates_revoke
from app.core.totp import build_totp_uri, generate_totp_secret, verify_totp_code
from app.core.webauthn import (
    RegisteredCredential,
    SignCountError,
    WebauthnError,
    build_assertion_options,
    build_registration_options,
    generate_challenge,
    passkey_factor_fields,
    register_credential,
    verify_assertion,
)
from app.core.config import settings
from app.core.redis_client import get_redis_sync
from app.models import AppUser, Tenant, UserMfaFactor
from app.services.role_service import ensure_can_manage_account
from app.notifications import account as account_notifications
from app.schemas.mfa import (
    MfaFactorRead,
    MfaPendingLoginMethodRead,
    MfaPendingLoginRead,
    PasskeyAssertionStartRead,
    PasskeyRegistrationStartRead,
    PasskeyResetEntryRead,
    TenantMfaPolicyRead,
    TotpEnrollmentStartRead,
    UserMfaRead,
)


logger = logging.getLogger(__name__)

_FLOW_PREFIX = "mfa:flow:"
_FLOW_TTL_SECONDS = 10 * 60
_PASSKEY_CREDENTIAL_CONSTRAINT = "uq_user_mfa_factor_webauthn_credential_id"
_PASSKEY_TAKEN_DETAIL = {"code": "passkey_already_registered", "message": "Diese Passkey-Anmeldung ist bereits hinterlegt"}
# B-03 (1.15): keine Prüfdetails an den Client (wie im Plattform-Admin-Pfad), Einzelheiten nur im Log
_PASSKEY_INVALID_DETAIL = {"code": "passkey_invalid", "message": "Der Passkey konnte nicht geprüft werden"}
# Erstlogin über Einladung: Zeit für Passkey bzw. Authenticator-App (App installieren, scannen).
# Läuft das Ticket ab, ist das Passwort trotzdem gesetzt - dann führt der normale Login weiter.
_INVITE_TICKET_TTL_SECONDS = 30 * 60
# Vorgänge angemeldeter Konten (Step-up per Passkey, eigener Faktor): je Konto begrenzt. Jeder
# Vorgang liegt 10 min in Redis (noeviction) - unbegrenzt könnte ein Konto den Speicher füllen und
# damit Anmeldeschutz und Ratelimits plattformweit lahmlegen (fail-closed).
SELF_FLOW_START_LIMIT = 60
SELF_FLOW_START_WINDOW_SECONDS = 15 * 60
# Dasselbe für Vorgänge im Login (Faktor einrichten/Passkey-Anmeldung) je Login-Ticket
LOGIN_FLOW_START_LIMIT = 10
_ISSUER = "hocX"

# Account-scoped lockout for TOTP login verification, independent of which login ticket the
# guess came in on (audit finding, 2026-08-27). A fresh ticket is minted on every successful
# password login, so the pre-existing per-ticket limit (mfa-login-totp:{ticket}, 10/10min)
# only capped guesses within a single ticket - an attacker who already has valid credentials
# could mint unlimited tickets and get 10 more TOTP guesses each, with no ceiling on the
# account as a whole. Mirrors the password lockout (app/core/rate_limit.py, LOGIN_LOCKOUT_*).
_ACCOUNT_TOTP_ATTEMPT_LIMIT = 10
_ACCOUNT_TOTP_WINDOW_SECONDS = 15 * 60


@dataclass
class PendingLoginContext:
    user: AppUser
    current_user: CurrentUser
    request_host: str | None
    # Risiko aus der Passwortphase (app/auth_security/risk.py), reist im Ticket mit
    risk_context: dict | None = None



# Internationale Fachbegriffe statt deutscher Bezeichnungen (R-6); Reihenfolge = Anzeige im Login
_METHOD_LABELS = {"totp": "TOTP", "webauthn": "Passkey"}


def _ticket_issued_at() -> dict[str, int]:
    """Ausstellungszeit eines Login-Tickets. ``iat_us`` (1.15, F-180) in derselben Auflösung wie
    ``session_revoke_at`` (wie Sitzungs-Tokens, core.security.token_predates_revoke); ``issued_at``
    in Sekunden bleibt für Prozesse der Vorversion während des Deploys."""
    now = datetime.now(UTC)
    return {"issued_at": int(now.timestamp()), "iat_us": epoch_microseconds(now)}


def _ticket_revoked(flow: dict, revoke_at: datetime | None) -> bool:
    """Wurden nach (oder gleichzeitig mit) der Ausstellung alle Sitzungen beendet? F-180: in Sekunden
    blieb ein Ticket aus derselben Sekunde wie ein Reset gültig. Die Einladung
    (account.complete_for_user) setzt session_revoke_at vor dem Ticket - mit Mikrosekunden eindeutig.
    Tickets ohne ``iat_us`` (Vorversion, höchstens 30 Minuten alt) wie bisher in Sekunden mit ">"."""
    if revoke_at is None:
        return False
    if "iat_us" in flow:
        return token_predates_revoke(revoke_at, {"iat_us": flow["iat_us"]})
    issued_at = flow.get("issued_at")
    return issued_at is not None and int(revoke_at.timestamp()) > int(issued_at)


class MfaService:
    def _redis(self):
        return get_redis_sync()

    def _create_flow(self, kind: str, data: dict[str, Any], *, ttl_seconds: int = _FLOW_TTL_SECONDS) -> str:
        token = secrets.token_urlsafe(32)
        payload = json.dumps({"kind": kind, **data})
        self._redis().set(f"{_FLOW_PREFIX}{token}", payload, nx=True, ex=ttl_seconds)
        return token

    def limit_login_flow_start(self, ticket: str) -> None:
        """429, wenn zu einem Login-Ticket (nach dem Passwortschritt) zu viele Vorgänge entstehen.
        Bewusst je Ticket und nicht je Konto: wer nur das Passwort kennt, soll den Step-up der
        Kontoinhaberin nicht sperren können. Schlüssel nur als Hash (Ticket ist geheim)."""
        import hashlib

        digest = hashlib.sha256(ticket.encode("utf-8")).hexdigest()[:32]
        enforce_rate_limit(f"mfa-login-flow-start:{digest}", limit=LOGIN_FLOW_START_LIMIT, period_seconds=_FLOW_TTL_SECONDS)

    def limit_self_flow_start(self, user_id: int) -> None:
        """429, wenn ein angemeldetes Konto zu viele Vorgänge zum zweiten Faktor anlegt."""
        enforce_rate_limit(f"mfa-self-flow-start:{user_id}", limit=SELF_FLOW_START_LIMIT, period_seconds=SELF_FLOW_START_WINDOW_SECONDS)

    def _load_flow(self, token: str, *, expected_kind: str) -> dict[str, Any]:
        raw = self._redis().get(f"{_FLOW_PREFIX}{token}")
        if raw is None:
            # Risikosignal «ungültige Tickets je Quelle» (Audit 7.2)
            count_invalid_token(current_client_ip())
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "mfa_flow_expired", "message": "MFA-Vorgang ist abgelaufen"})
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "mfa_flow_invalid", "message": "Ungültiger MFA-Vorgang"}) from exc
        if data.get("kind") != expected_kind:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "mfa_flow_invalid", "message": "Ungültiger MFA-Vorgang"})
        return data

    def _take_flow(self, token: str, *, expected_kind: str) -> dict[str, Any]:
        """Vorgang einmalig verbrauchen (GETDEL, B-03): eine Passkey-Challenge gilt genau für einen
        Versuch, auch bei gleichzeitigen Anfragen (wie admin_mfa_service._take_flow). Ein
        Fehlversuch verlangt einen neuen Vorgang."""
        raw = self._redis().getdel(f"{_FLOW_PREFIX}{token}")
        if raw is None:
            count_invalid_token(current_client_ip())
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "mfa_flow_expired", "message": "MFA-Vorgang ist abgelaufen"})
        try:
            data = json.loads(raw)
        except (json.JSONDecodeError, TypeError) as exc:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "mfa_flow_invalid", "message": "Ungültiger MFA-Vorgang"}) from exc
        if data.get("kind") != expected_kind:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "mfa_flow_invalid", "message": "Ungültiger MFA-Vorgang"})
        return data

    def usable_passkeys(self, db: Session, user_id: int, rp_id: str) -> list[UserMfaFactor]:
        """Passkeys, die anmelden bzw. bestätigen dürfen: passende RP-ID, nicht gesperrt (B-03)."""
        return [
            factor for factor in self._list_factors(db, user_id, factor_type="webauthn")
            if factor.webauthn_rp_id == rp_id and factor.webauthn_credential_id and factor.locked_at is None
        ]

    def check_passkey_assertion(
        self, db: Session, factor: UserMfaFactor, flow: dict[str, Any], credential: dict[str, Any], *, context: str,
    ) -> None:
        """Gemeinsame Prüfung für Login und Step-up (B-03/B-04). Zähler läuft zurück
        (``SignCountError``, möglicher Klon): Passkey sperren wie im Plattform-Admin-Pfad und Eintrag
        im Fehlerprotokoll; das Sicherheitsereignis schreibt der Aufrufer. Der Client erfährt keine
        Prüfdetails. Bei Erfolg Zähler, Backup-Status und letzte Nutzung nachführen (ohne Commit)."""
        try:
            result = verify_assertion(
                credential,
                expected_challenge=str(flow["challenge"]),
                expected_origin=str(flow["origin"]),
                expected_rp_id=str(flow["rp_id"]),
                public_key_pem=factor.webauthn_public_key_pem or "",
                stored_sign_count=factor.webauthn_sign_count or 0,
                expected_credential_id=str(factor.webauthn_credential_id),
                stored_backup_eligible=factor.webauthn_backup_eligible,
            )
        except SignCountError as exc:
            factor.locked_at = datetime.now(UTC)
            db.add(factor)
            db.commit()
            logger.error("Passkey %s gesperrt: Zähler nicht gestiegen", factor.id)
            from app.core.error_log import record_system_error

            owner = db.get(AppUser, factor.user_id) if factor.user_id is not None else None
            record_system_error(
                db, exc=RuntimeError(f"Passkey (Faktor {factor.id}) gesperrt: Zähler nicht gestiegen, möglicher Klon"),
                tenant_id=owner.tenant_id if owner is not None else None, actor_user_id=factor.user_id,
            )
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_PASSKEY_INVALID_DETAIL) from exc
        except WebauthnError as exc:
            logger.info("Passkey-Prüfung abgelehnt (%s): %s", context, exc)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_PASSKEY_INVALID_DETAIL) from exc
        factor.webauthn_sign_count = result.sign_count
        factor.webauthn_backup_eligible = result.backup_eligible
        factor.webauthn_backup_state = result.backup_state
        factor.last_used_at = datetime.now(UTC)
        db.add(factor)

    def _delete_flow(self, token: str) -> None:
        self._redis().delete(f"{_FLOW_PREFIX}{token}")

    def _new_factor_cooldown(self, db: Session, user_id: int, *, session_id=None) -> datetime | None:
        """24 h Abkühlung für jeden weiteren Faktor eines Kontos, das schon einen hat (1.13,
        Bedrohungsmodell TM-14): auch eine länger gehaltene, abgefangene Sitzung soll den neuen Faktor
        nicht sofort gegen die bisherigen ausspielen können (Security-Review 1.13). Der erste Faktor
        bekommt keine (dafür Sperrfrist nach Reset und Haltefrist). ``session_id`` bleibt für die
        Aufrufer erhalten, entscheidet aber nicht mehr."""
        from datetime import timedelta

        hours = settings.auth_new_factor_cooldown_hours
        if hours <= 0 or not self._list_factors(db, user_id):
            return None
        return datetime.now(UTC) + timedelta(hours=hours)

    def has_factor(self, db: Session, user_id: int) -> bool:
        return db.scalar(select(UserMfaFactor.id).where(UserMfaFactor.user_id == user_id).limit(1)) is not None

    def _list_factors(self, db: Session, user_id: int, *, factor_type: str | None = None) -> list[UserMfaFactor]:
        statement = select(UserMfaFactor).where(UserMfaFactor.user_id == user_id).order_by(UserMfaFactor.created_at.asc(), UserMfaFactor.id.asc())
        if factor_type is not None:
            statement = statement.where(UserMfaFactor.factor_type == factor_type)
        return list(db.scalars(statement))

    def _get_factor(self, db: Session, *, factor_id: int, user_id: int) -> UserMfaFactor | None:
        return db.scalar(select(UserMfaFactor).where(UserMfaFactor.id == factor_id, UserMfaFactor.user_id == user_id))

    def user_requires_mfa(self, db: Session, user_id: int) -> bool:
        """MFA ist Pflicht, sobald das Konto eine Administrations-Permission hat (requires_mfa im
        Katalog) - mit den Standardrollen genau die bisherige Regel "nur admin" - oder wenn sein
        Mandant MFA für alle Logins verlangt (tenant.require_mfa, Migration 0188). Entscheidet
        ausschliesslich mfa_policy.account_requires_mfa."""
        return account_requires_mfa(db, user_id)

    def tenant_requires_mfa(self, db: Session, user_id: int) -> bool:
        user = db.get(AppUser, user_id)
        return tenant_requires_mfa(db, user.tenant_id if user is not None else None)

    def can_add_passkey_here(self, request_host: str | None) -> bool:
        if not request_host:
            return False
        if settings.traefik_domain:
            return request_host == settings.traefik_domain
        return True

    def rp_id_for_request_host(self, request_host: str | None) -> str:
        if not request_host:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "passkey_host_invalid", "message": "Passkeys benötigen einen gültigen Hostnamen"})
        if settings.traefik_domain:
            return settings.traefik_domain
        return request_host

    def _method_labels_by_type(self, factors: list[UserMfaFactor]) -> dict[str, str]:
        """Sprachneutrale Bezeichnung je vorhandenem Faktortyp (R-6, F-240 Rest: bisher fest deutsch,
        «Authenticator-App»/«2 Authenticator-Apps»). Die Oberfläche übersetzt über ``factor_type``
        (mfaFactorTypeLabel); das Feld bleibt nur für API-Leser ohne eigene Übersetzung."""
        present = {factor.factor_type for factor in factors}
        return {factor_type: label for factor_type, label in _METHOD_LABELS.items() if factor_type in present}

    def _resolve_preferred_factor_type(self, user: AppUser, factors: list[UserMfaFactor]) -> str | None:
        if not factors:
            return None
        available_types: list[str] = []
        for factor in factors:
            if factor.factor_type not in available_types:
                available_types.append(factor.factor_type)
        if user.preferred_mfa_factor_type in available_types:
            return user.preferred_mfa_factor_type
        if "webauthn" in available_types:
            return "webauthn"
        return available_types[0]

    def _sync_preferred_factor_type(self, db: Session, user: AppUser, factors: list[UserMfaFactor]) -> str | None:
        effective_type = self._resolve_preferred_factor_type(user, factors)
        if user.preferred_mfa_factor_type == effective_type:
            return effective_type
        user.preferred_mfa_factor_type = effective_type
        db.add(user)
        db.commit()
        db.refresh(user)
        return effective_type

    def _factor_read(self, factor: UserMfaFactor) -> MfaFactorRead:
        return MfaFactorRead(
            id=factor.public_id,
            factor_type=factor.factor_type,  # type: ignore[arg-type]
            label=factor.label,
            created_at=factor.created_at,
            last_used_at=factor.last_used_at,
            cooldown_until=factor.cooldown_until if factor.cooldown_until and factor.cooldown_until > datetime.now(UTC) else None,
            backup_eligible=factor.webauthn_backup_eligible if factor.factor_type == "webauthn" else None,
            backup_state=factor.webauthn_backup_state if factor.factor_type == "webauthn" else None,
            locked=factor.locked_at is not None,
        )

    def _overview_read(
        self,
        *,
        user: AppUser,
        factors: list[UserMfaFactor],
        required: bool,
        can_add_passkey_here: bool,
    ) -> UserMfaRead:
        preferred_factor_type = self._resolve_preferred_factor_type(user, factors)
        method_labels = self._method_labels_by_type(factors)
        return UserMfaRead(
            required=required,
            has_factors=bool(factors),
            can_add_passkey_here=can_add_passkey_here,
            preferred_factor_type=preferred_factor_type,  # type: ignore[arg-type]
            preferred_factor_label=method_labels.get(preferred_factor_type) if preferred_factor_type else None,
            factors=[self._factor_read(factor) for factor in factors],
        )

    def get_tenant_policy(self, db: Session, actor: CurrentUser) -> TenantMfaPolicyRead:
        """MFA-Pflicht des eigenen Mandanten; Aufrufer prüft access.manage."""
        from app.services import role_service
        tenant = db.get(Tenant, actor.current_tenant_id)
        users = [
            user
            for user in db.scalars(select(AppUser).where(AppUser.tenant_id == actor.current_tenant_id))
            if user.is_active and user.login_enabled and not user.has_left
        ]
        user_ids = [user.id for user in users]
        with_mfa = set(
            db.scalars(select(UserMfaFactor.user_id).where(UserMfaFactor.user_id.in_(user_ids)).distinct())
        ) if user_ids else set()
        from app.models import TenantRole

        require_passkey = bool(tenant.require_passkey) if tenant is not None else False
        passkey_roles = list(db.scalars(
            select(TenantRole).where(TenantRole.tenant_id == actor.current_tenant_id, TenantRole.require_passkey.is_(True))
        ))
        # Unter der Pflicht: Schalter der Organisation/Rollen und feste Regel 1.15 (Verwaltungsrechte,
        # Rollen mit MFA-Schalter) - dieselbe Entscheidung wie beim Login (passkey_policy)
        covered = {
            user_id for user_id in user_ids
            if passkey_policy.account_requires_passkey(db, user_id, tenant_id=actor.current_tenant_id)
        }
        with_passkey = set(db.scalars(select(UserMfaFactor.user_id).where(
            UserMfaFactor.user_id.in_(covered), UserMfaFactor.factor_type == "webauthn", UserMfaFactor.locked_at.is_(None),
        ).distinct())) if covered else set()
        # «Wer fehlt?» (1.16): unter der Pflicht (dieselbe Entscheidung wie beim Login) und ohne
        # Faktor bzw. ohne nutzbaren Passkey; nur lesend
        # Gesperrte Faktoren zählen nicht (wie channel_blocked)
        with_usable = set(db.scalars(select(UserMfaFactor.user_id).where(
            UserMfaFactor.user_id.in_(user_ids), UserMfaFactor.locked_at.is_(None),
        ).distinct())) if user_ids else set()
        mfa_missing = [
            user.public_id for user in users
            if user.id not in with_usable and account_requires_mfa(db, user.id, tenant_id=actor.current_tenant_id)
        ]
        passkey_missing = [user.public_id for user in users if user.id in covered and user.id not in with_passkey]
        return TenantMfaPolicyRead(
            require_mfa=bool(tenant.require_mfa) if tenant is not None else False,
            logins_total=len(users),
            logins_without_mfa=sum(1 for user_id in user_ids if user_id not in with_mfa),
            require_passkey=require_passkey,
            passkey_role_ids=[role.public_id for role in passkey_roles],
            passkey_logins_total=len(covered),
            passkey_logins_without=len(covered - with_passkey),
            mfa_missing_user_ids=mfa_missing,
            passkey_missing_user_ids=passkey_missing,
            capable_admins=role_service.count_capable_admins(db, actor.current_tenant_id),
            passkey_resets=[
                PasskeyResetEntryRead(
                    user_id=user.public_id, display_name=user.display_name,
                    link_pending=user.id in covered and user.mfa_reset_pending_since is not None and user.id not in with_passkey,
                    support_reset_due_at=user.mfa_support_reset_due_at,
                )
                for user in users
                if user.mfa_support_reset_due_at is not None
                or (user.id in covered and user.mfa_reset_pending_since is not None and user.id not in with_passkey)
            ],
        )

    def set_passkey_policy(
        self, db: Session, actor: CurrentUser, *, require_passkey: bool, role_ids: list,
    ) -> tuple[TenantMfaPolicyRead, dict[str, Any] | None]:
        """Passkey-Pflicht (1.13) für alle Logins und/oder gewählte Rollen. Aufrufer prüft
        access.manage und frische Anmeldung. Liefert den neuen Stand und die Änderung fürs Audit
        (None ohne Änderung).

        Einschalten (für sich selbst wirksam) nur mit eigenem Passkey: so sperrt die Pflicht den
        Einschaltenden nie aus. Fremde Rollen-IDs ergeben 400 wie unbekannte (resolve_roles, Mandant des Handelnden)."""
        from app.services import role_service

        tenant = db.get(Tenant, actor.current_tenant_id)
        if tenant is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")
        roles = role_service.resolve_roles(db, actor.current_tenant_id, role_ids)
        affects_actor = require_passkey or any(role.id in actor.role_ids for role in roles)
        if affects_actor and not passkey_policy.has_passkey(db, actor.user_id):
            before_self = bool(tenant.require_passkey) or passkey_policy.account_requires_passkey(db, actor.user_id, tenant_id=tenant.id)
            if not before_self:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail={"code": "passkey_policy_own_passkey_missing", "message": "Richte zuerst für dein eigenes Konto einen Passkey ein"},
                )
        tenant_changed = bool(tenant.require_passkey) != require_passkey
        tenant.require_passkey = require_passkey
        added, removed = role_service.set_passkey_roles(db, actor, roles)
        if tenant_changed and not require_passkey:
            passkey_policy.forget_ended_grace(db, tenant.id)
        if not tenant_changed and not added and not removed:
            db.rollback()
            return self.get_tenant_policy(db, actor), None
        db.commit()
        change = {"require_passkey": require_passkey, "roles_added": added, "roles_removed": removed}
        return self.get_tenant_policy(db, actor), change

    def set_tenant_policy(self, db: Session, actor: CurrentUser, *, require_mfa: bool) -> tuple[TenantMfaPolicyRead, bool]:
        """Schaltet die MFA-Pflicht des eigenen Mandanten (Aufrufer prüft access.manage). Liefert
        den neuen Stand und ob sich etwas geändert hat (fürs Audit).

        Einschalten nur, wenn der Admin selbst einen Faktor hat: so kann die Pflicht den
        Einschaltenden nie aussperren. Mit den Standardrechten ist das ohnehin der Fall
        (access.manage verlangt MFA), die Prüfung sichert auch abweichende Kataloge ab."""
        tenant = db.get(Tenant, actor.current_tenant_id)
        if tenant is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tenant not found")
        if require_mfa and not tenant.require_mfa and not self._list_factors(db, actor.user_id):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "mfa_policy_own_mfa_missing", "message": "Richte zuerst für dein eigenes Konto MFA ein"},
            )
        changed = bool(tenant.require_mfa) != require_mfa
        if changed:
            tenant.require_mfa = require_mfa
            if not require_mfa:
                # Pflicht entfällt: gespeicherte Fristen sind erledigt, ein späteres Einschalten
                # ist wieder «neu Pflicht» mit 3 Tagen (app.core.mfa_policy.forget_ended_grace)
                forget_ended_grace(db, tenant.id)
            db.commit()
        return self.get_tenant_policy(db, actor), changed

    def get_self_overview(self, db: Session, actor: CurrentUser, request_host: str | None) -> UserMfaRead:
        user = db.get(AppUser, actor.user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        factors = self._list_factors(db, actor.user_id)
        overview = self._overview_read(
            user=user,
            factors=factors,
            required=self.user_requires_mfa(db, actor.user_id),
            can_add_passkey_here=self.can_add_passkey_here(request_host),
        )
        return self._reset_state(db, user, overview)

    def _managed_user(self, db: Session, actor: CurrentUser, user_id: int) -> AppUser:
        require_permission(actor, P.ACCESS_MANAGE)
        user = db.get(AppUser, user_id)
        if user is None or user.tenant_id != actor.current_tenant_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        # Keine Konto-Übernahme Höherberechtigter über einen MFA-Reset (RBAC-Schutzregel E.4.1).
        ensure_can_manage_account(db, actor, user.id)
        return user

    def _reset_state(self, db: Session, user: AppUser, overview: UserMfaRead) -> UserMfaRead:
        """Passkey-Pflicht und Notweg (1.15) für Profil und Verwaltung."""
        overview.passkey_required = passkey_policy.account_requires_passkey(db, user.id, tenant_id=user.tenant_id)
        overview.passkey_reset_pending = (
            overview.passkey_required and user.mfa_reset_pending_since is not None and not passkey_policy.has_passkey(db, user.id)
        )
        overview.support_reset_due_at = user.mfa_support_reset_due_at
        return overview

    def get_managed_user_overview(self, db: Session, actor: CurrentUser, user_id: int) -> UserMfaRead:
        user = self._managed_user(db, actor, user_id)
        factors = self._list_factors(db, user.id)
        return self._reset_state(db, user, self._overview_read(
            user=user,
            factors=factors,
            required=self.user_requires_mfa(db, user.id),
            can_add_passkey_here=False,
        ))

    def get_platform_admin_user_overview(self, db: Session, user_id: int) -> UserMfaRead:
        user = db.get(AppUser, user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        factors = self._list_factors(db, user.id)
        return self._reset_state(db, user, self._overview_read(
            user=user,
            factors=factors,
            required=self.user_requires_mfa(db, user.id),
            can_add_passkey_here=False,
        ))

    def delete_self_factor(self, db: Session, actor: CurrentUser, factor_id: int) -> UserMfaRead:
        factor = self._get_factor(db, factor_id=factor_id, user_id=actor.user_id)
        if factor is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MFA-Faktor nicht gefunden")
        # Konto sperren: ein gleichzeitiger Admin-Reset desselben Faktors setzt sonst die
        # Reset-Markierung, die dieser Weg danach wieder löschte
        user = db.scalar(select(AppUser).where(AppUser.id == actor.user_id).with_for_update().execution_options(populate_existing=True))
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        if self._get_factor(db, factor_id=factor_id, user_id=actor.user_id) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MFA-Faktor nicht gefunden")
        # Gesperrte Passkeys zählen nicht als verbleibender Faktor (B-03)
        remaining = db.scalar(
            select(func.count())
            .select_from(UserMfaFactor)
            .where(UserMfaFactor.user_id == actor.user_id, UserMfaFactor.id != factor.id, UserMfaFactor.locked_at.is_(None))
        )
        if self.user_requires_mfa(db, actor.user_id) and remaining == 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                # Code: das Frontend übersetzt (security.apiErrors.mfa_last_factor_required)
                detail={"code": "mfa_last_factor_required", "message": "Tenant-Administratoren müssen mindestens einen MFA-Faktor behalten"},
            )
        if factor.factor_type == "webauthn" and factor.locked_at is None and passkey_policy.account_requires_passkey(db, actor.user_id) and not db.scalar(
            select(func.count()).select_from(UserMfaFactor).where(
                UserMfaFactor.user_id == actor.user_id, UserMfaFactor.id != factor.id, UserMfaFactor.factor_type == "webauthn",
                UserMfaFactor.locked_at.is_(None),
            )
        ):
            # Passkey-Pflicht (1.13): den letzten Passkey nicht selbst entfernen (sonst bliebe nur TOTP)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "passkey_last_required", "message": "Deine Organisation verlangt einen Passkey - der letzte kann nicht entfernt werden"},
            )
        factor_type = factor.factor_type
        db.delete(factor)
        if remaining == 0:
            # Letzter Faktor geht nur ohne MFA-Pflicht: eine alte Frist ist damit verbraucht. Wird
            # MFA später erneut Pflicht, gilt das wieder als «neu Pflicht» mit 3 Tagen
            # (app.core.mfa_policy); das Zurücksetzen durch Admins setzt die Frist bewusst auf jetzt.
            user.mfa_grace_until = None
            # Hatte das Konto einen Faktor, ist ein früherer Reset erledigt (z. B. Faktor aus Import)
            user.mfa_reset_pending_since = None
        account_notifications.notify_security(db, user, "security.mfa_removed")
        db.commit()
        # Eigene Faktor-Löschung war nicht auditiert (SEC-AUTH-012)
        from app.services.audit_service import AuditService

        AuditService().log(db, action="user.mfa_factor_deleted", actor=actor, entity_type="user_mfa_factor", entity_id=factor_id, details={"self": True, "factor": factor_type})
        events.record(event_type="mfa.remove", outcome="success", user_id=user.id, tenant_id=user.tenant_id, details={"factor": factor_type, "by_admin": False})
        self._sync_preferred_factor_type(db, user, self._list_factors(db, actor.user_id))
        return self.get_self_overview(db, actor, request_host=None)

    def delete_managed_user_factor(self, db: Session, actor: CurrentUser, user_id: int, factor_id: int) -> UserMfaRead:
        from app.services import passkey_reset_service

        user = self._managed_user(db, actor, user_id)
        # Wie delete_self_factor: Konto sperren, beide Wege laufen nacheinander
        db.execute(select(AppUser.id).where(AppUser.id == user.id).with_for_update())
        factor = self._get_factor(db, factor_id=factor_id, user_id=user.id)
        if factor is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MFA-Faktor nicht gefunden")
        if passkey_policy.account_requires_passkey(db, user.id, tenant_id=user.tenant_id):
            # Notweg (1.15): kein Rücksetzen während einer laufenden Änderung der Login-Adresse
            passkey_reset_service.ensure_no_email_change(db, user)
        db.delete(factor)
        # Fremd gelöschter Faktor beendet alle Sessions des Kontos (Security-Audit SEC-010): wer
        # den zweiten Faktor zurücksetzt, soll keine bestehende Anmeldung weiterlaufen lassen.
        user.session_revoke_at = datetime.now(UTC)
        # Keine neue 3-Tage-Frist nach einem Zurücksetzen: ist MFA Pflicht, richtet die Person den
        # Faktor beim nächsten Login ein (Security-Review Phase 3)
        user.mfa_grace_until = user.session_revoke_at
        # Eigene Markierung: forget_ended_grace löscht mfa_grace_until beim Wegfall der Pflicht,
        # diese bleibt bis zum Einrichten eines Faktors (keine neue Frist nach Reset).
        user.mfa_reset_pending_since = user.session_revoke_at
        db.add(user)
        account_notifications.notify_security(db, user, "security.mfa_removed", by_admin=True)
        from app.auth_security import sessions as session_register

        session_register.revoke_all(db, user.id, reason="mfa_reset")
        db.flush()
        # Notweg (1.15): ohne nutzbaren Passkey Einrichtungslink an die Person, Hinweis an die anderen Admins
        passkey_reset_service.begin_after_reset(db, user, actor_user_id=actor.user_id, actor_name=actor.display_name)
        db.commit()
        events.record(event_type="mfa.remove", outcome="success", user_id=user.id, tenant_id=user.tenant_id, details={"by_admin": True})
        self._sync_preferred_factor_type(db, user, self._list_factors(db, user.id))
        return self.get_managed_user_overview(db, actor, user.id)

    def delete_platform_admin_user_factor(self, db: Session, user_id: int, factor_id: int) -> UserMfaRead:
        user = db.get(AppUser, user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        if passkey_policy.account_requires_passkey(db, user.id, tenant_id=user.tenant_id):
            # Passkey-Pflicht (1.15): der Support setzt nie sofort zurück, sondern plant mit Grund,
            # Prüfvermerk und 24 h Wartefrist (passkey_reset_service.schedule_support_reset)
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={"code": "support_reset_required", "message": "Für dieses Konto gilt die Passkey-Pflicht: Rücksetzung mit Wartefrist planen"},
            )
        factor = self._get_factor(db, factor_id=factor_id, user_id=user.id)
        if factor is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="MFA-Faktor nicht gefunden")
        db.delete(factor)
        # Fremd gelöschter Faktor beendet alle Sessions des Kontos (Security-Audit SEC-010): wer
        # den zweiten Faktor zurücksetzt, soll keine bestehende Anmeldung weiterlaufen lassen.
        user.session_revoke_at = datetime.now(UTC)
        user.mfa_grace_until = user.session_revoke_at  # keine neue Frist nach dem Zurücksetzen
        user.mfa_reset_pending_since = user.session_revoke_at
        db.add(user)
        account_notifications.notify_security(db, user, "security.mfa_removed", by_admin=True)
        db.commit()
        self._sync_preferred_factor_type(db, user, self._list_factors(db, user.id))
        return self.get_platform_admin_user_overview(db, user.id)

    def set_self_preferred_method(self, db: Session, actor: CurrentUser, *, factor_type: str, request_host: str | None) -> UserMfaRead:
        user = db.get(AppUser, actor.user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        factors = self._list_factors(db, actor.user_id)
        if factor_type not in {factor.factor_type for factor in factors}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "mfa_method_not_configured", "message": "Diese MFA-Methode ist für dieses Konto noch nicht eingerichtet"},
            )
        user.preferred_mfa_factor_type = factor_type
        db.add(user)
        db.commit()
        return self.get_self_overview(db, actor, request_host)

    @staticmethod
    def _custom_label(label: str | None) -> str | None:
        """Eigener Name des Faktors oder None. Keine gespeicherte Standardbezeichnung mehr (0290):
        ohne Namen zeigt die Oberfläche den übersetzten Typ."""
        return (label or "").strip()[:200] or None

    def start_self_totp_enrollment(self, db: Session, actor: CurrentUser) -> TotpEnrollmentStartRead:
        user = db.get(AppUser, actor.user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        self.limit_self_flow_start(user.id)
        secret = generate_totp_secret()
        flow_token = self._create_flow("self_totp_enrollment", {"user_id": user.id, "secret": secret})
        return TotpEnrollmentStartRead(
            flow_token=flow_token,
            secret=secret,
            manual_entry_key=secret,
            provisioning_uri=build_totp_uri(issuer=_ISSUER, account_name=user.email, secret=secret),
            issuer=_ISSUER,
            account_name=user.email,
        )

    def complete_self_totp_enrollment(self, db: Session, actor: CurrentUser, *, flow_token: str, code: str, label: str | None) -> UserMfaFactor:
        return self._complete_totp_enrollment(
            db,
            flow_token=flow_token,
            code=code,
            label=label,
            expected_kind="self_totp_enrollment",
            expected_user_id=actor.user_id,
            cooldown_until=self._new_factor_cooldown(db, actor.user_id, session_id=actor.session_id),
        )

    def _ensure_login_setup_allowed(self, db: Session, user_id: int, *, ticket: str | None = None, factor: str | None = None) -> None:
        """Faktor-Einrichtung im Login-Flow nur, solange das Konto noch keinen Faktor hat.

        Audit MAIN-SEC-001: Ein Login-Ticket entsteht schon nach korrektem Passwort, auch im
        Status ``verification_required``. Ohne diese Prüfung könnte jemand mit dem Passwort
        einen eigenen Faktor registrieren und erhielte eine voll MFA-geprüfte Session.
        Weitere Faktoren gibt es nur über die authentifizierten ``/users/me/mfa/*``-Endpunkte.

        Ausnahme Passkey-Pflicht (1.13): nach bestätigtem bisherigem Faktor trägt das Login-Ticket
        ``passkey_setup`` (``start_passkey_setup_after_factor``) - dann darf genau ein Passkey dazu.
        Umgekehrt richtet ein Pflicht-Konto im Login keinen TOTP-Faktor ein.
        """
        if factor == "totp" and passkey_policy.account_requires_passkey(db, user_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "passkey_required", "message": "Deine Organisation verlangt einen Passkey"},
            )
        if factor == "passkey" and ticket is not None:
            flow = self._load_flow(ticket, expected_kind="login_ticket")
            if flow.get("passkey_setup") and int(flow.get("user_id", 0)) == user_id:
                return
        if self._list_factors(db, user_id):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Für dieses Konto ist bereits ein MFA-Faktor eingerichtet. Bitte mit diesem anmelden.",
            )

    def start_login_totp_enrollment(self, db: Session, ticket: str) -> TotpEnrollmentStartRead:
        context = self._load_login_ticket(db, ticket)
        self.limit_login_flow_start(ticket)
        self._ensure_login_setup_allowed(db, context.user.id, factor="totp")
        secret = generate_totp_secret()
        flow_token = self._create_flow(
            "login_totp_enrollment",
            {"user_id": context.user.id, "secret": secret, "ticket": ticket},
        )
        return TotpEnrollmentStartRead(
            flow_token=flow_token,
            secret=secret,
            manual_entry_key=secret,
            provisioning_uri=build_totp_uri(issuer=_ISSUER, account_name=context.user.email, secret=secret),
            issuer=_ISSUER,
            account_name=context.user.email,
        )

    def complete_login_totp_enrollment(self, db: Session, *, flow_token: str, code: str, label: str | None) -> PendingLoginContext:
        flow = self._load_flow(flow_token, expected_kind="login_totp_enrollment")
        # B-02 (1.17): Login-Ticket vor dem Speichern prüfen, wie bei der Passkey-Einrichtung
        context = self._load_login_ticket(db, str(flow["ticket"]))
        if context.user.id != int(flow["user_id"]):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "mfa_flow_invalid", "message": "Ungültiger MFA-Vorgang"})
        self._ensure_login_setup_allowed(db, int(flow["user_id"]), factor="totp")
        factor = self._complete_totp_enrollment(
            db,
            flow_token=flow_token,
            code=code,
            label=label,
            expected_kind="login_totp_enrollment",
            expected_user_id=int(flow["user_id"]),
            ticket_to_preserve=str(flow["ticket"]),
        )
        from app.services.audit_service import AuditService

        AuditService().log(
            db, action="user.mfa_enrolled", tenant_id=context.user.tenant_id, actor_user_id=context.user.id,
            entity_type="user_mfa_factor", entity_id=factor.id, details={"during": "login", "factor": "totp"},
        )
        return self._consume_login_ticket(db, str(flow["ticket"]))

    def _complete_totp_enrollment(
        self,
        db: Session,
        *,
        flow_token: str,
        code: str,
        label: str | None,
        expected_kind: str,
        expected_user_id: int,
        ticket_to_preserve: str | None = None,
        cooldown_until: datetime | None = None,
    ) -> UserMfaFactor:
        flow = self._load_flow(flow_token, expected_kind=expected_kind)
        if int(flow["user_id"]) != expected_user_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "mfa_flow_invalid", "message": "Dieser MFA-Vorgang gehört zu einem anderen Benutzer"})
        user = db.get(AppUser, expected_user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        secret = str(flow["secret"])
        enforce_rate_limit(f"mfa-enroll-totp:{flow_token}", limit=10, period_seconds=_FLOW_TTL_SECONDS)
        counter = verify_totp_code(secret, code)
        if counter is None:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "totp_invalid", "message": "Der TOTP-Code ist nicht gültig"})
        # Vorgang atomar verbrauchen (GETDEL), erst nach gültigem Code (Tippfehler verbraucht ihn nicht).
        if self._redis().getdel(f"{_FLOW_PREFIX}{flow_token}") is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "mfa_flow_expired", "message": "MFA-Vorgang ist abgelaufen"})
        factor = UserMfaFactor(
            user_id=user.id,
            factor_type="totp",
            label=self._custom_label(label),
            secret_encrypted=encrypt_secret(secret),
            totp_last_counter=counter,
            last_used_at=datetime.now(UTC),
            cooldown_until=cooldown_until,
        )
        db.add(factor)
        db.flush()
        user.mfa_reset_pending_since = None  # Faktor eingerichtet: Reset erledigt
        # Hinweis mit «Das war ich nicht» (1.13, TM-14): Link entfernt genau diesen Faktor
        account_notifications.notify_security(db, user, "security.mfa_added", extra={"factor_id": factor.id, "veto": factor.cooldown_until is not None})
        db.commit()
        db.refresh(factor)
        events.record(event_type="mfa.enroll", outcome="success", user_id=user.id, tenant_id=user.tenant_id, details={"factor": "totp"})
        self._sync_preferred_factor_type(db, user, self._list_factors(db, user.id))
        self._delete_flow(flow_token)
        return factor

    def start_self_passkey_registration(
        self,
        db: Session,
        actor: CurrentUser,
        *,
        request_host: str | None,
        request_origin: str,
    ) -> PasskeyRegistrationStartRead:
        user = db.get(AppUser, actor.user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        self.limit_self_flow_start(user.id)
        return self._start_passkey_registration(
            db,
            user=user,
            flow_kind="self_passkey_registration",
            extra_flow_data={},
            request_host=request_host,
            request_origin=request_origin,
        )

    def start_login_passkey_registration(
        self,
        db: Session,
        ticket: str,
        *,
        request_host: str | None,
        request_origin: str,
        reset_token: str | None = None,
    ) -> PasskeyRegistrationStartRead:
        from app.services import passkey_reset_service

        context = self._load_login_ticket(db, ticket)
        self._ensure_login_setup_allowed(db, context.user.id, ticket=ticket, factor="passkey")
        self.limit_login_flow_start(ticket)
        # Notweg (1.15): nach dem Zurücksetzen nur mit dem Einrichtungslink aus der Mail
        reset_link_id = passkey_reset_service.require_link(db, context.user, reset_token)
        return self._start_passkey_registration(
            db,
            user=context.user,
            flow_kind="login_passkey_registration",
            extra_flow_data={"ticket": ticket, "reset_link_id": reset_link_id},
            request_host=request_host,
            request_origin=request_origin,
        )

    def _start_passkey_registration(
        self,
        db: Session,
        *,
        user: AppUser,
        flow_kind: str,
        extra_flow_data: dict[str, Any],
        request_host: str | None,
        request_origin: str,
    ) -> PasskeyRegistrationStartRead:
        if not self.can_add_passkey_here(request_host):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Passkeys können nur auf der Hauptdomain eingerichtet werden",
            )
        rp_id = self.rp_id_for_request_host(request_host)
        challenge = generate_challenge()
        exclude_credentials = [
            {
                "id": factor.webauthn_credential_id,
                "type": "public-key",
                "transports": factor.webauthn_transports_json or [],
            }
            for factor in self._list_factors(db, user.id, factor_type="webauthn")
            if factor.webauthn_rp_id == rp_id and factor.webauthn_credential_id
        ]
        flow_token = self._create_flow(
            flow_kind,
            {
                "user_id": user.id,
                "challenge": challenge,
                "rp_id": rp_id,
                "origin": request_origin,
                **extra_flow_data,
            },
        )
        return PasskeyRegistrationStartRead(
            flow_token=flow_token,
            public_key=build_registration_options(
                rp_id=rp_id,
                rp_name=_ISSUER,
                user_id=user.id,
                user_name=user.email,
                display_name=user.display_name,
                challenge=challenge,
                exclude_credentials=exclude_credentials,
            ),
        )

    def complete_self_passkey_registration(
        self,
        db: Session,
        actor: CurrentUser,
        *,
        flow_token: str,
        label: str | None,
        credential: dict[str, Any],
    ) -> UserMfaFactor:
        return self._complete_passkey_registration(
            db,
            flow=self._take_flow(flow_token, expected_kind="self_passkey_registration"),
            label=label,
            credential=credential,
            expected_user_id=actor.user_id,
            cooldown_until=None if self._second_passkey_window(db, actor) else self._new_factor_cooldown(db, actor.user_id, session_id=actor.session_id),
        )

    # Zweiter Passkey direkt nach dem ersten (1.15, Entscheid F6 a): ohne 24-h-Abkühlung, solange die
    # Sitzung aus der Anmeldung mit dem eben eingerichteten ersten Passkey stammt
    SECOND_PASSKEY_WINDOW = timedelta(minutes=15)

    def _second_passkey_window(self, db: Session, actor: CurrentUser) -> bool:
        """Einziger Faktor ist ein Passkey, vor höchstens 15 Minuten eingerichtet, und die Sitzung
        entstand erst danach (Login-Einrichtung: Faktor, dann Sitzung). Eine ältere, womöglich
        abgefangene Sitzung bekommt die Ausnahme nie."""
        factors = self._list_factors(db, actor.user_id)
        if len(factors) != 1 or factors[0].factor_type != "webauthn" or factors[0].locked_at is not None:
            return False
        # Nicht nach dem Notweg (Sperrfrist läuft): wer Link und Passwort hat, soll nicht sofort einen
        # dauerhaften zweiten Passkey ohne Abkühlung anlegen können (Security-Review P3)
        account = db.get(AppUser, actor.user_id)
        if account is not None and account.sensitive_locked_until is not None and account.sensitive_locked_until > datetime.now(UTC):
            return False
        created = factors[0].created_at
        if created is None or actor.session_id is None or datetime.now(UTC) - created > self.SECOND_PASSKEY_WINDOW:
            return False
        from app.models import AuthSession

        record = db.get(AuthSession, actor.session_id)
        return record is not None and record.created_at >= created

    def complete_login_passkey_registration(
        self,
        db: Session,
        *,
        flow_token: str,
        label: str | None,
        credential: dict[str, Any],
    ) -> PendingLoginContext:
        from app.services import passkey_reset_service

        flow = self._take_flow(flow_token, expected_kind="login_passkey_registration")
        # B-02 (1.17): das Login-Ticket muss auch beim Abschluss noch gelten (Konto aktiv, Login
        # erlaubt, keine Sitzungen beendet) - geprüft, bevor der Passkey gespeichert wird
        context = self._load_login_ticket(db, str(flow["ticket"]))
        if context.user.id != int(flow["user_id"]):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "mfa_flow_invalid", "message": "Ungültiger MFA-Vorgang"})
        self._ensure_login_setup_allowed(db, int(flow["user_id"]), ticket=str(flow["ticket"]), factor="passkey")
        # Notweg (1.15): offener Einrichtungslink nur mit genau diesem Link (beim Start geprüft),
        # hier atomar verbraucht - in derselben Transaktion wie der neue Passkey
        user = db.get(AppUser, int(flow["user_id"]))
        if user is not None and passkey_reset_service.link_required(db, user):
            open_link = passkey_reset_service.open_link(db, user.id)
            if open_link is None or flow.get("reset_link_id") != open_link.id:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail={"code": "passkey_reset_link_required", "message": "Bitte zuerst den Link aus der E-Mail öffnen"},
                )
            passkey_reset_service.consume_link(db, user, open_link.id)
        had_factor = bool(self._list_factors(db, int(flow["user_id"])))
        factor = self._complete_passkey_registration(
            db,
            flow=flow,
            label=label,
            credential=credential,
            expected_user_id=int(flow["user_id"]),
            # Login = neue Sitzung: hatte das Konto schon einen Faktor (Passkey-Pflicht nach der
            # Frist), gilt die Abkühlung (1.13, TM-14)
            cooldown_until=self._new_factor_cooldown(db, int(flow["user_id"]), session_id=None),
        )
        # B-02 (1.17): Einrichtung im Anmeldevorgang im Verlauf der Organisation (wie die
        # Ersteinrichtung der Plattform-Admins), mit Stufe: erster Faktor, nach bestätigtem
        # bisherigem Faktor oder über den Notweg
        from app.services.audit_service import AuditService

        stage = "reset_link" if flow.get("reset_link_id") else ("after_factor" if had_factor else "first_factor")
        AuditService().log(
            db, action="user.passkey_enrolled", tenant_id=context.user.tenant_id,
            actor_user_id=int(flow["user_id"]), entity_type="user_mfa_factor", entity_id=factor.id,
            details={"during": "login", "stage": stage},
        )
        return self._consume_login_ticket(db, str(flow["ticket"]))

    def _complete_passkey_registration(
        self,
        db: Session,
        *,
        flow: dict[str, Any],
        label: str | None,
        credential: dict[str, Any],
        expected_user_id: int,
        cooldown_until: datetime | None = None,
    ) -> UserMfaFactor:
        """``flow``: bereits verbrauchter Vorgang (``_take_flow``, B-03) - ein Fehlversuch braucht
        einen neuen Vorgang."""
        if int(flow["user_id"]) != expected_user_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "mfa_flow_invalid", "message": "Dieser MFA-Vorgang gehört zu einem anderen Benutzer"})
        user = db.get(AppUser, expected_user_id)
        if user is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
        try:
            registered = register_credential(
                credential,
                expected_challenge=str(flow["challenge"]),
                expected_origin=str(flow["origin"]),
                expected_rp_id=str(flow["rp_id"]),
            )
        except WebauthnError as exc:
            logger.warning("Passkey-Registrierung abgelehnt: %s", exc)
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=_PASSKEY_INVALID_DETAIL) from exc
        # Die Credential-ID ist plattformweit eindeutig (uq_user_mfa_factor_webauthn_credential_id).
        # In einer an den Mandanten gebundenen Session sähe ein normales SELECT Faktoren fremder
        # Mandanten nicht, der INSERT scheiterte dann mit IntegrityError/500 (Nachtlauf
        # 2026-11-29, Verdacht 2). Darum die Prüfung ohne Bindung - sie liefert nur Ja/Nein.
        with tenant_scope_suspended(db):  # rls-ok: nur Existenzprüfung (Ja/Nein) gegen den plattformweiten Unique-Index
            taken = db.scalar(
                select(func.count()).select_from(UserMfaFactor).where(UserMfaFactor.webauthn_credential_id == registered.credential_id)
            )
        if taken:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_PASSKEY_TAKEN_DETAIL)
        return self._create_passkey_factor(db, user, registered, rp_id=str(flow["rp_id"]), label=label, cooldown_until=cooldown_until)

    def _create_passkey_factor(
        self,
        db: Session,
        user: AppUser,
        registered: RegisteredCredential,
        *,
        rp_id: str,
        label: str | None,
        cooldown_until: datetime | None = None,
    ) -> UserMfaFactor:
        factor = UserMfaFactor(
            user_id=user.id,
            label=self._custom_label(label),
            cooldown_until=cooldown_until,
            **passkey_factor_fields(registered, rp_id=rp_id),
        )
        credential_taken = False
        try:
            db.add(factor)
            db.flush()
            user.mfa_reset_pending_since = None  # Faktor eingerichtet: Reset erledigt
            # Hinweis mit «Das war ich nicht» (1.13, TM-14): Link entfernt genau diesen Faktor
            account_notifications.notify_security(db, user, "security.mfa_added", extra={"factor_id": factor.id, "veto": factor.cooldown_until is not None})
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            # Gleichzeitige Registrierung derselben Credential-ID: der Unique-Index entscheidet,
            # erwarteter Konflikt (409) statt 500. Andere Integritätsfehler bleiben unerwartet.
            if _PASSKEY_CREDENTIAL_CONSTRAINT not in str(exc.orig):
                raise
            credential_taken = True
        if credential_taken:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_PASSKEY_TAKEN_DETAIL)
        db.refresh(factor)
        events.record(event_type="mfa.enroll", outcome="success", user_id=user.id, tenant_id=user.tenant_id, details={"factor": "passkey"})
        self._sync_preferred_factor_type(db, user, self._list_factors(db, user.id))
        return factor

    def prepare_login(
        self,
        db: Session,
        *,
        user: AppUser,
        current_user: CurrentUser,
        request_host: str | None,
        risk_context: dict | None = None,
    ) -> MfaPendingLoginRead | None:
        all_factors = self._list_factors(db, user.id)
        required = self.user_requires_mfa(db, user.id)
        if not all_factors and not required:
            return None
        # Gesperrte Passkeys (Zähler lief zurück, B-03) melden nicht an und werden nicht angeboten.
        # Sind alle Faktoren gesperrt, gibt es auch keine Neueinrichtung mit dem Passwort allein:
        # der Zugang wird von einem Admin zurückgesetzt.
        factors = [factor for factor in all_factors if factor.locked_at is None]
        if not factors and all_factors:
            events.record(event_type="login.mfa.passkey", outcome="blocked", user_id=user.id, tenant_id=user.tenant_id,
                          details={"reason": "passkey_locked"})
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "passkey_locked", "message": "Der Passkey ist gesperrt. Ein Admin deiner Organisation kann den Zugang zurücksetzen."},
            )
        # Bestehendes Konto in der 3-Tage-Frist: Einrichtung kommt bei jedem Login, darf aber
        # übersprungen werden (Entscheid 18.11.2026)
        grace = None if factors else mfa_grace_until(db, user.id, tenant_id=user.tenant_id)

        ticket = self._create_flow(
            "login_ticket",
            {
                "user_id": user.id,
                "request_host": request_host,
                **_ticket_issued_at(),
                "risk": risk_context or {},
            },
        )
        if factors:
            default_factor_type = self._resolve_preferred_factor_type(user, factors)
            only_passkey = passkey_policy.passkey_only(db, user.id, tenant_id=user.tenant_id)
            if only_passkey:
                # Passkey-Pflicht (1.13): nur noch der Passkey, kein TOTP-Weg
                factors = [factor for factor in factors if factor.factor_type == "webauthn"]
                default_factor_type = "webauthn"
            # Abbruch-Erkennung (1.10): Ticket ohne erfolgreichen Faktor läuft ab → «abandoned»
            mfa_incomplete.track(
                ticket, user_id=user.id, tenant_id=user.tenant_id, factor="passkey" if default_factor_type == "webauthn" else default_factor_type,
                risk_context=risk_context, ttl_seconds=_FLOW_TTL_SECONDS,
            )
            pending = self._build_pending_login(
                ticket=ticket,
                user=user,
                current_user=current_user,
                status_value="verification_required",
                required=required,
                factors=factors,
                default_factor_type=default_factor_type,
                can_add_passkey=self.can_add_passkey_here(request_host),
            )
            if not only_passkey and passkey_policy.account_requires_passkey(db, user.id, tenant_id=user.tenant_id):
                # Pflicht ohne Passkey: Hinweis auf die Frist bzw. Einrichtung nach dem Faktor
                pending.passkey_required = True
                pending.passkey_grace_until = passkey_policy.passkey_grace_until(db, user.id, tenant_id=user.tenant_id)
            else:
                pending.passkey_required = only_passkey
            return pending
        pending = self._build_pending_login(
            ticket=ticket,
            user=user,
            current_user=current_user,
            status_value="setup_required",
            required=True,
            required_by_tenant=current_user.tenant_require_mfa,
            factors=[],
            default_factor_type=None,
            can_add_passkey=self.can_add_passkey_here(request_host),
        )
        if passkey_policy.account_requires_passkey(db, user.id, tenant_id=user.tenant_id):
            # Passkey-Pflicht (1.13): Ersteinrichtung nur mit Passkey
            pending.passkey_required = True
            pending.can_add_totp = False
        if grace is not None:
            pending.can_skip = True
            pending.grace_until = grace
        return pending

    def start_passkey_setup_after_factor(self, db: Session, context: PendingLoginContext, *, factor: str) -> MfaPendingLoginRead:
        """Passkey-Pflicht nach Ablauf der Frist (1.13): der bisherige Faktor ist eben bestätigt, eine
        Sitzung gibt es aber erst mit eingerichtetem Passkey. Neues Login-Ticket mit Markierung
        ``passkey_setup`` (nur Passkey-Einrichtung, ``_ensure_login_setup_allowed``)."""
        user = context.user
        ticket = self._create_flow(
            "login_ticket",
            {
                "user_id": user.id, "request_host": context.request_host, **_ticket_issued_at(),
                "risk": context.risk_context or {}, "passkey_setup": True, "verified_factor": factor,
            },
        )
        pending = self._build_pending_login(
            ticket=ticket, user=user, current_user=context.current_user, status_value="setup_required", required=True,
            factors=[], default_factor_type=None, can_add_passkey=self.can_add_passkey_here(context.request_host),
        )
        pending.can_add_totp = False
        pending.passkey_required = True
        return pending

    def start_invite_setup(self, db: Session, *, user: AppUser, request_host: str | None) -> MfaPendingLoginRead | None:
        """Erstlogin über eine Einladung: nach dem verbrauchten Einladungslink (Passwort gesetzt,
        account.complete_for_user) folgt der zweite Faktor - ohne zweites Login.

        Zwischenzustand ist ein normales Login-Ticket (Redis, an das Konto gebunden, 30 Minuten,
        nur im Antwort-Body, nie in der URL) mit Markierung ``invite``. Damit laufen Passkey- und
        TOTP-Einrichtung über die bestehenden ``/auth/mfa/*/setup/*``-Endpunkte, die erst nach
        bestätigtem Faktor eine Session ausstellen (``AuthService._finish_login``). Ohne Pflicht
        (``account_requires_mfa``) darf die Person bewusst überspringen (``skip_invite_setup``).

        None, wenn das Konto schon einen Faktor hat (z. B. früher schon einmal einen Login hatte):
        dann gilt der normale Login mit diesem Faktor."""
        if self._list_factors(db, user.id):
            return None
        required = self.user_requires_mfa(db, user.id)
        ticket = self._create_flow(
            "login_ticket",
            {"user_id": user.id, "request_host": request_host, "invite": True, **_ticket_issued_at()},
            ttl_seconds=_INVITE_TICKET_TTL_SECONDS,
        )
        current_user = build_current_user(db, user, mfa_verified=False)
        pending = self._build_pending_login(
            ticket=ticket,
            user=user,
            current_user=current_user,
            status_value="setup_required",
            required=required,
            factors=[],
            default_factor_type=None,
            can_add_passkey=self.can_add_passkey_here(request_host),
        )
        pending.can_skip = not required
        if passkey_policy.account_requires_passkey(db, user.id, tenant_id=user.tenant_id):
            pending.passkey_required = True
            pending.can_add_totp = False
        return pending

    def skip_invite_setup(self, db: Session, ticket: str) -> PendingLoginContext:
        """Bewusst ohne zweiten Faktor weiter (nur Erstlogin über Einladung, nur ohne Pflicht).

        Serverseitig geprüft, nicht nur in der Oberfläche: ein Ticket aus dem normalen Login (das
        es ohne Faktor nur bei Pflicht gibt) oder ein Konto mit Pflicht wird abgelehnt."""
        flow = self._load_flow(ticket, expected_kind="login_ticket")
        context = self._load_login_ticket(db, ticket)
        in_grace = mfa_grace_until(db, context.user.id, tenant_id=context.user.tenant_id) is not None
        if not flow.get("invite") and not in_grace:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "mfa_skip_not_allowed", "message": "Der zweite Faktor kann hier nicht übersprungen werden"})
        # Einladung: nur ohne Pflicht; bestehendes Konto: nur in der Frist (nie bei Adminrechten)
        if self._list_factors(db, context.user.id) or (self.user_requires_mfa(db, context.user.id) and not in_grace):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "mfa_skip_not_allowed", "message": "Der zweite Faktor kann hier nicht übersprungen werden"})
        from app.services.audit_service import AuditService

        AuditService().log(
            db, action="user.mfa_setup_skipped", tenant_id=context.user.tenant_id,
            actor_user_id=context.user.id, entity_type="app_user", entity_id=context.user.id,
        )
        events.record(event_type="mfa.setup_skipped", outcome="info", user_id=context.user.id, tenant_id=context.user.tenant_id)
        return self._consume_login_ticket(db, ticket)

    def _build_pending_login(
        self,
        *,
        ticket: str,
        user: AppUser,
        current_user: CurrentUser,
        status_value: str,
        required: bool,
        factors: list[UserMfaFactor],
        required_by_tenant: bool = False,
        default_factor_type: str | None,
        can_add_passkey: bool,
    ) -> MfaPendingLoginRead:
        method_labels = self._method_labels_by_type(factors)
        methods = [
            MfaPendingLoginMethodRead(factor_type=factor_type, label=label)  # type: ignore[arg-type]
            for factor_type, label in method_labels.items()
        ]
        return MfaPendingLoginRead(
            status=status_value,  # type: ignore[arg-type]
            ticket=ticket,
            required=required,
            required_by_tenant=required_by_tenant,
            user_display_name=user.display_name,
            user_email=user.email,
            tenant_name=current_user.current_tenant_name,
            available_methods=methods,
            default_factor_type=default_factor_type,  # type: ignore[arg-type]
            default_factor_label=method_labels.get(default_factor_type) if default_factor_type else None,
            # Im Login nur bei Ersteinrichtung (keine Faktoren) neue Faktoren anbieten
            # (MAIN-SEC-001).
            can_add_totp=not factors,
            can_add_passkey=can_add_passkey and not factors,
        )

    def _load_login_ticket(self, db: Session, ticket: str) -> PendingLoginContext:
        flow = self._load_flow(ticket, expected_kind="login_ticket")
        user = db.get(AppUser, int(flow["user_id"]))
        if user is None or not user.is_active:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "account_inactive", "message": "Benutzerkonto ist nicht mehr aktiv"})
        if not user.login_enabled or user.has_left:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "login_disabled", "message": "Login ist für dieses Konto deaktiviert"})
        # Wer nach Ausstellung des Tickets alle Sessions beendet hat (Passwort-/MFA-Reset durch
        # Admin, Logout überall), beendet auch das Ticket (SECURITY-RULES 3.3).
        if _ticket_revoked(flow, user.session_revoke_at):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "mfa_flow_expired", "message": "MFA-Vorgang ist abgelaufen"})
        current_user = build_current_user(db, user, mfa_verified=False)
        return PendingLoginContext(user=user, current_user=current_user, request_host=flow.get("request_host"), risk_context=flow.get("risk") or None)

    def _consume_login_ticket(self, db: Session, ticket: str) -> PendingLoginContext:
        context = self._load_login_ticket(db, ticket)
        # Atomar verbrauchen (GETDEL): zwei gleichzeitige Abschlüsse mit demselben Ticket ergeben
        # nicht zwei Sessions.
        if self._redis().getdel(f"{_FLOW_PREFIX}{ticket}") is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "mfa_flow_expired", "message": "MFA-Vorgang ist abgelaufen"})
        mfa_incomplete.completed(ticket)
        return context

    def verify_login_totp(self, db: Session, *, ticket: str, code: str) -> PendingLoginContext:
        context = self._load_login_ticket(db, ticket)
        if passkey_policy.passkey_only(db, context.user.id, tenant_id=context.user.tenant_id):
            # Passkey-Pflicht (1.13): der TOTP-Weg ist für dieses Konto gesperrt (AitM wählt sonst ihn)
            events.record(event_type="login.mfa.totp", outcome="blocked", user_id=context.user.id, tenant_id=context.user.tenant_id,
                          details={"reason": "passkey_required"})
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail={"code": "passkey_required", "message": "Deine Organisation verlangt die Anmeldung mit Passkey"})
        # Konto-Grenze (L6) atomar VOR der Prüfung gezählt (SEC-AUTH-003): auch 40 gleichzeitige
        # Codes über mehrere Tickets kommen nicht über die Grenze; danach 1 Versuch/Minute.
        attempt = consume_factor_attempt(context.user.id, kind="totp")
        enforce_rate_limit(f"mfa-login-totp:{ticket}", limit=10, period_seconds=_FLOW_TTL_SECONDS)
        factors = self._list_factors(db, context.user.id, factor_type="totp")
        if not factors:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "totp_not_configured", "message": "Für dieses Konto ist kein TOTP-Faktor hinterlegt"})
        replay = False
        for factor in factors:
            if not factor.secret_encrypted:
                continue
            counter = verify_totp_code(
                decrypt_secret(factor.secret_encrypted),
                code,
                min_counter=factor.totp_last_counter,
            )
            if counter is None:
                continue
            if not claim_totp_counter(db, factor.id, counter):
                # Derselbe Code wurde gleichzeitig schon verwendet (SEC-AUTH-004): Replay
                replay = True
                break
            refund_factor_attempt(attempt)
            events.record(event_type="login.mfa.totp", outcome="success", user_id=context.user.id, tenant_id=context.user.tenant_id)
            return self._consume_login_ticket(db, ticket)
        from app.services.audit_service import AuditService

        AuditService().log(
            db, action="user.mfa_failed", outcome="failure", tenant_id=context.user.tenant_id,
            actor_user_id=context.user.id, details={"factor": "totp"},
        )
        events.record(event_type="login.mfa.totp", outcome="failure", user_id=context.user.id, tenant_id=context.user.tenant_id, details={"factor": "totp"})
        if not replay:
            # Doppelt abgeschickter richtiger Code ist kein «falscher Code» (zählt nicht zur Mail-Schwelle)
            mfa_incomplete.failed(
                ticket=ticket, user_id=context.user.id, tenant_id=context.user.tenant_id, reason="wrong_code", factor="totp",
                risk_context=context.risk_context,
            )
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "totp_invalid", "message": "Der TOTP-Code ist nicht gültig"})

    def start_login_passkey_assertion(
        self,
        db: Session,
        *,
        ticket: str,
        request_host: str | None,
        request_origin: str,
    ) -> PasskeyAssertionStartRead:
        context = self._load_login_ticket(db, ticket)
        self.limit_login_flow_start(ticket)
        rp_id = self.rp_id_for_request_host(request_host)
        factors = self.usable_passkeys(db, context.user.id, rp_id)
        if not factors:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "passkey_not_registered", "message": "Für dieses Konto ist kein Passkey auf dieser Domain hinterlegt"})
        challenge = generate_challenge()
        flow_token = self._create_flow(
            "login_passkey_assertion",
            {
                "ticket": ticket,
                "user_id": context.user.id,
                "challenge": challenge,
                "rp_id": rp_id,
                "origin": request_origin,
            },
        )
        return PasskeyAssertionStartRead(
            flow_token=flow_token,
            public_key=build_assertion_options(
                challenge=challenge,
                rp_id=rp_id,
                allow_credentials=[
                    {
                        "id": factor.webauthn_credential_id,
                        "type": "public-key",
                        "transports": factor.webauthn_transports_json or [],
                    }
                    for factor in factors
                ],
            ),
        )

    def verify_login_passkey(
        self,
        db: Session,
        *,
        flow_token: str,
        credential: dict[str, Any],
    ) -> PendingLoginContext:
        flow = self._take_flow(flow_token, expected_kind="login_passkey_assertion")
        ticket = str(flow["ticket"])
        context = self._load_login_ticket(db, ticket)
        if context.user.id != int(flow["user_id"]):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "mfa_flow_invalid", "message": "Ungültiger MFA-Vorgang"})
        credential_id = credential.get("rawId") or credential.get("id")
        if not isinstance(credential_id, str) or not credential_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "passkey_invalid", "message": "Passkey-Antwort enthält keine Credential-ID"})
        factor = db.scalar(
            select(UserMfaFactor).where(
                UserMfaFactor.user_id == context.user.id,
                UserMfaFactor.factor_type == "webauthn",
                UserMfaFactor.webauthn_credential_id == credential_id,
                UserMfaFactor.webauthn_rp_id == str(flow["rp_id"]),
            ).with_for_update()
        )
        attempt = consume_factor_attempt(context.user.id, kind="passkey")
        if factor is None or not factor.webauthn_public_key_pem or factor.locked_at is not None:
            self._passkey_failed(db, context, ticket, "passkey_locked" if factor is not None and factor.locked_at is not None else "unknown_credential")
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": "passkey_unknown", "message": "Unbekannte Passkey-Anmeldung"})
        try:
            self.check_passkey_assertion(db, factor, flow, credential, context="login")
        except HTTPException:
            self._passkey_failed(db, context, ticket, "sign_count" if factor.locked_at is not None else "invalid_assertion")
            raise
        db.commit()
        refund_factor_attempt(attempt)
        events.record(event_type="login.mfa.passkey", outcome="success", user_id=context.user.id, tenant_id=context.user.tenant_id)
        return self._consume_login_ticket(db, ticket)

    def _passkey_failed(self, db: Session, context: PendingLoginContext, ticket: str, reason: str) -> None:
        """Passkey-Fehlschlag war nicht auditiert (SEC-AUTH-012)."""
        from app.services.audit_service import AuditService

        user = context.user

        AuditService().log(db, action="user.passkey_failed", outcome="failure", tenant_id=user.tenant_id, actor_user_id=user.id, details={"reason": reason})
        events.record(event_type="login.mfa.passkey", outcome="failure", user_id=user.id, tenant_id=user.tenant_id, details={"reason": reason, "factor": "passkey"})
        mfa_incomplete.failed(
            ticket=ticket, user_id=user.id, tenant_id=user.tenant_id, reason="passkey_failed", factor="passkey",
            risk_context=context.risk_context,
        )


def claim_totp_counter(db: Session, factor_id: int, counter: int) -> bool:
    """TOTP-Zähler atomar weitersetzen (SEC-AUTH-004): nur ein gleichzeitiger Request gewinnt
    denselben Code. ``UPDATE ... WHERE totp_last_counter < :counter`` ist ohne Zeilensperre im
    Python-Code atomar. Gemeinsam für Mandanten- und Plattform-Login (Admin-Branch:
    admin_mfa_service.verify_login_totp umstellen)."""
    claimed = db.execute(
        update(UserMfaFactor)
        .where(UserMfaFactor.id == factor_id, or_(UserMfaFactor.totp_last_counter.is_(None), UserMfaFactor.totp_last_counter < counter))
        .values(totp_last_counter=counter, last_used_at=datetime.now(UTC))
        .execution_options(synchronize_session=False)
    ).rowcount
    db.commit()
    return bool(claimed)
