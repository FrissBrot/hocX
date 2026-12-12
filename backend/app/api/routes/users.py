import uuid
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.core.config import settings
from app.core.db import get_db
from app.core.permissions import P
from app.auth_security import events
from app.auth_security import sessions as session_register
from app.auth_security.action_confirm import ActionConfirmation, action_confirmation, ensure_no_factor_cooldown
from app.auth_security.step_up import ADMIN, MFA, require_recent_auth
from app.core.security import CurrentUser, get_current_user, issue_locale_cookie, issue_session_cookie, require_permission
from app.models import AuthSession
from app.models.entities import AppUser, Tenant, UserMfaFactor
from app.schemas.step_up import KnownDeviceRead, SecurityActivityItemRead, SessionDeviceRead, SessionListRead
from app.schemas.mfa import (
    PasskeyRegistrationComplete,
    PasskeyRegistrationStartRead,
    PreferredMfaMethodUpdate,
    TenantMfaPolicyRead,
    TenantMfaPolicyUpdate,
    TenantPasskeyPolicyUpdate,
    TenantProtocolPolicy,
    TotpEnrollmentComplete,
    TotpEnrollmentStartRead,
    UserMfaRead,
)
from app.schemas.user import EmailChangeRequest, UserCreate, UserPasswordChange, UserRead, UserSelfUpdate, UserUpdate
from app.core.rate_limit import enforce_rate_limit
from app.schemas.data_export import ProtectedExportRequest
from app.services import public_id_service, role_service
from app.services.data_export import personal as personal_data
from app.services.audit_service import AuditService
from app.services.mfa_service import MfaService
from app.services.user_service import UserService, login_email_changes

from app.notifications import account as account_links
from app.notifications import preferences as notification_preferences
from app.schemas.notifications import NotificationPreferencesRead, NotificationPreferencesWrite

router = APIRouter()
service = UserService()
mfa_service = MfaService()
audit = AuditService()


def _browser_origin(request: Request) -> str:
    """Origin der Seite, wie der Browser ihn meldet - nur für die Entscheidung, ob auf diesem
    Host Passkeys angeboten werden (siehe _request_hostname), nie als Prüfwert."""
    origin = request.headers.get("origin")
    if origin:
        return origin
    host = request.headers.get("host") or request.url.netloc
    if host.startswith("localhost") or host.startswith("127.0.0.1"):
        return f"http://{host}"  # nosemgrep: python.flask.security.audit.directly-returned-format-string.directly-returned-format-string -- interner Origin-Wert, keine HTTP-Antwort
    return f"https://{host}"  # nosemgrep: python.flask.security.audit.directly-returned-format-string.directly-returned-format-string -- interner Origin-Wert, keine HTTP-Antwort


def _expected_origin(request: Request) -> str:
    """Erwarteter WebAuthn-Origin. Mit konfigurierter Hauptdomain fest auf diese gesetzt statt aus
    dem Origin-Header des Requests übernommen (Security-Audit SEC-021, gleiche Regel wie
    routes/auth.py) - ein Vergleich mit dem Wert aus demselben Request prüft nichts. Nur lokal
    (ohne Domain) gilt weiter der Origin des Requests."""
    if settings.traefik_domain:
        return f"https://{settings.traefik_domain}"
    return _browser_origin(request)


def _request_hostname(request: Request) -> str | None:
    """See admin.py's identical helper: request.url.hostname is wrong whenever this request
    arrived through the frontend's own /api/* rewrite proxy, which overwrites Host with its
    own upstream target instead of preserving the browser's original one - reuses
    _browser_origin's own header-derived value (the Origin header, unaffected by that
    proxy hop) instead (audit fix, 2026-09-17). Ein nicht lesbarer Origin (z. B. «http://[») gilt
    als unbekannter Host statt 500 (Nachtlauf 2026-11-26)."""
    try:
        return urlparse(_browser_origin(request)).hostname
    except ValueError:
        return None


@router.get("", response_model=list[UserRead])
def list_users(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return service.list_users(db, user)


@router.post("", response_model=UserRead, status_code=status.HTTP_201_CREATED)
def create_user(
    payload: UserCreate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    if payload.password or payload.role_ids or payload.system_role or payload.login_enabled:
        # Konto mit Login/Rollen anlegen ist eine Rechtevergabe (SEC-AUTH-010)
        require_recent_auth(user, kind=ADMIN, action="user.create")
    try:
        return service.create_user(db, payload, user)
    except ValueError as exc:
        # Kuratierter Eingabefehler (z. B. ungültige Login-Adresse für den Bestätigungslink, 1.10) -
        # wie PATCH /users/{id}. Das Konto ist erst geflusht: zurückrollen.
        db.rollback()
        raise HTTPException(status_code=400, detail=account_links.input_error_detail(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="User could not be created") from exc


@router.get("/mfa-policy", response_model=TenantMfaPolicyRead)
def get_mfa_policy(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """MFA-Pflicht für alle Logins der eigenen Organisation und wie viele Logins noch keinen
    Faktor haben (Seite «Logins & Rollen»)."""
    require_permission(user, P.ACCESS_MANAGE)
    return mfa_service.get_tenant_policy(db, user)


@router.put("/mfa-policy", response_model=TenantMfaPolicyRead)
def put_mfa_policy(
    payload: TenantMfaPolicyUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("tenant.security_policy")),
):
    require_permission(user, P.ACCESS_MANAGE)
    if not payload.require_mfa:
        # Abschalten der MFA-Pflicht schwächt alle Konten (SEC-AUTH-010); seit 1.13 Bestätigung im
        # Vorgang, sofern die Pflicht gerade gilt
        tenant_row = db.get(Tenant, user.current_tenant_id)
        confirmation.require(user, skip=not (tenant_row is not None and tenant_row.require_mfa))
    result, changed = mfa_service.set_tenant_policy(db, user, require_mfa=payload.require_mfa)
    if changed:
        audit.log(
            db,
            action="tenant.mfa_policy_updated",
            actor=user,
            entity_type="tenant",
            entity_id=user.current_tenant_id,
            details={"require_mfa": result.require_mfa, "logins_without_mfa": result.logins_without_mfa},
        )
    return result


@router.put("/passkey-policy", response_model=TenantMfaPolicyRead)
def put_passkey_policy(
    payload: TenantPasskeyPolicyUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("tenant.security_policy")),
):
    """Passkey-Pflicht (1.13, Bedrohungsmodell TM-01) für alle Logins und/oder gewählte Rollen.
    Jede Änderung ist eine Sicherheitseinstellung: frische Anmeldung und Audit; abschwächen
    (ausschalten, Rollen entfernen) verlangt die Bestätigung im Vorgang."""
    require_permission(user, P.ACCESS_MANAGE)
    require_recent_auth(user, kind=ADMIN, action="tenant.passkey_policy")
    current = mfa_service.get_tenant_policy(db, user)
    weakening = (current.require_passkey and not payload.require_passkey) or bool(
        set(current.passkey_role_ids) - set(payload.role_ids)
    )
    confirmation.require(user, skip=not weakening)
    result, change = mfa_service.set_passkey_policy(db, user, require_passkey=payload.require_passkey, role_ids=payload.role_ids)
    if change is not None:
        audit.log(
            db, action="tenant.passkey_policy_updated", actor=user, entity_type="tenant", entity_id=user.current_tenant_id,
            details={**change, "logins_without_passkey": result.passkey_logins_without},
        )
    return result


@router.get("/protocol-policy", response_model=TenantProtocolPolicy)
def get_protocol_policy(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Vier-Augen-Prinzip (Zugriff › Sicherheit): Verfasser schliesst eigenes Protokoll nicht ab."""
    require_permission(user, P.SETTINGS_MANAGE)
    tenant = db.get(Tenant, user.current_tenant_id)
    return TenantProtocolPolicy(four_eyes_protocols=bool(tenant and tenant.four_eyes_protocols))


@router.put("/protocol-policy", response_model=TenantProtocolPolicy)
def put_protocol_policy(payload: TenantProtocolPolicy, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_permission(user, P.SETTINGS_MANAGE)
    require_recent_auth(user, kind=ADMIN, action="tenant.protocol_policy")
    tenant = db.get(Tenant, user.current_tenant_id)
    if tenant is None:
        raise HTTPException(status_code=404, detail="Tenant not found")
    before = tenant.four_eyes_protocols
    tenant.four_eyes_protocols = payload.four_eyes_protocols
    db.commit()
    if before != payload.four_eyes_protocols:
        audit.log(db, action="tenant.protocol_policy_updated", actor=user, entity_type="tenant", entity_id=tenant.id,
                  details={"four_eyes_protocols": payload.four_eyes_protocols})
    return TenantProtocolPolicy(four_eyes_protocols=tenant.four_eyes_protocols)


@router.get("/me", response_model=UserRead)
def get_me(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return service.get_self(db, user)


@router.patch("/me", response_model=UserRead)
def patch_me(
    payload: UserSelfUpdate,
    response: Response,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    try:
        updated = service.update_self(db, user, payload)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Profile could not be updated") from exc
    # Sofort wirksam ohne auf den naechsten /session-Abruf zu warten (siehe
    # issue_locale_cookie-Docstring) - saveProfile() im Frontend ruft direkt danach ohnehin
    # /api/auth/session ab, das haelt den Cookie zusaetzlich synchron.
    issue_locale_cookie(response, updated.preferred_language)
    return updated


@router.post("/me/personal-data")
def export_my_personal_data(
    payload: ProtectedExportRequest,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Selbstauskunft: eigene Daten als passwortgeschütztes ZIP (DSG Art. 25/28; PRIV-006)."""
    require_recent_auth(user, kind=ADMIN, action="personal_data.export")
    enforce_rate_limit(f"personal-data-export:{user.user_id}", limit=3, period_seconds=3600)
    person = db.get(AppUser, user.user_id)
    if person is None:
        raise HTTPException(status_code=404, detail="User not found")
    return personal_data.respond(db, person, password=payload.password, actor=user, self_export=True)


@router.get("/me/mfa", response_model=UserMfaRead)
def get_my_mfa(
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    return mfa_service.get_self_overview(db, user, _request_hostname(request))


@router.patch("/me/mfa/preferred-method", response_model=UserMfaRead)
def patch_my_preferred_mfa_method(
    payload: PreferredMfaMethodUpdate,
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_recent_auth(user, kind=MFA, action="mfa.preferred")
    return mfa_service.set_self_preferred_method(
        db,
        user,
        factor_type=payload.factor_type,
        request_host=_request_hostname(request),
    )


@router.post("/me/mfa/totp/start", response_model=TotpEnrollmentStartRead)
def start_my_totp_enrollment(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("mfa.enroll")),
):
    # Faktor-Bestätigung im Vorgang (1.13, TM-02): nicht nur ein junges auth_time
    confirmation.require(user)
    return mfa_service.start_self_totp_enrollment(db, user)


@router.post("/me/mfa/totp/complete", response_model=UserMfaRead)
def complete_my_totp_enrollment(
    payload: TotpEnrollmentComplete,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    mfa_service.complete_self_totp_enrollment(
        db,
        user,
        flow_token=payload.flow_token,
        code=payload.code,
        label=payload.label,
    )
    audit.log(db, action="user.mfa_factor_added", actor=user, entity_type="user_mfa_factor", details={"factor": "totp"})
    _after_factor_change(db, response, user, method="totp")
    return mfa_service.get_self_overview(db, user, _request_hostname(request))


@router.post("/me/mfa/passkeys/start", response_model=PasskeyRegistrationStartRead)
def start_my_passkey_registration(
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("mfa.enroll")),
):
    confirmation.require(user)
    return mfa_service.start_self_passkey_registration(
        db,
        user,
        request_host=_request_hostname(request),
        request_origin=_expected_origin(request),
    )


@router.post("/me/mfa/passkeys/complete", response_model=UserMfaRead)
def complete_my_passkey_registration(
    payload: PasskeyRegistrationComplete,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    mfa_service.complete_self_passkey_registration(
        db,
        user,
        flow_token=payload.flow_token,
        label=payload.label,
        credential=payload.credential,
    )
    audit.log(db, action="user.mfa_factor_added", actor=user, entity_type="user_mfa_factor", details={"factor": "passkey"})
    _after_factor_change(db, response, user, method="passkey")
    return mfa_service.get_self_overview(db, user, _request_hostname(request))


@router.delete("/me/mfa/factors/{factor_id}", response_model=UserMfaRead)
def delete_my_mfa_factor(
    factor_id: uuid.UUID,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("mfa.remove")),
):
    internal_factor_id = _resolve_factor_id(db, factor_id, owner_user_id=user.user_id)
    # Neuer Faktor in der Abkühlzeit (1.13, TM-14): keine anderen Faktoren entfernen
    ensure_no_factor_cooldown(db, user, "mfa.remove", excluding_factor_id=internal_factor_id)
    confirmation.require(user)
    result = mfa_service.delete_self_factor(db, user, internal_factor_id)
    _after_factor_change(db, response, user, method=None)
    return result.model_copy(update={"can_add_passkey_here": mfa_service.can_add_passkey_here(_request_hostname(request))})


@router.post("/me/mfa/support-reset/cancel", response_model=UserMfaRead)
def cancel_my_support_reset(
    request: Request,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Notweg (1.15): die Person selbst bricht eine geplante Rücksetzung durch den hocX-Support ab -
    kam die Anfrage nicht von ihr, genügt die eigene Anmeldung. Keine zusätzliche Bestätigung: der
    Abbruch schwächt nichts."""
    from app.services import passkey_reset_service

    account = db.scalar(select(AppUser).where(AppUser.id == user.user_id).with_for_update())
    if account is not None and passkey_reset_service.cancel_support_reset(db, account, actor_name=user.display_name):
        audit.log(db, action="user.mfa_support_reset_cancelled", actor=user, entity_type="app_user", entity_id=user.user_id,
                  details={"self": True}, commit=False)
    db.commit()
    return mfa_service.get_self_overview(db, user, _request_hostname(request))


@router.post("/me/email-change", response_model=UserRead)
def request_my_email_change(
    payload: EmailChangeRequest,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("user.email_change")),
):
    """Eigene Login-Adresse ändern (1.10): die neue Adresse wartet auf die Bestätigung per Link
    (24 h), die bisherige gilt bis dahin weiter und bekommt einen Hinweis. Ob die neue Adresse auf
    hocX schon vergeben ist, zeigt erst die Bestätigung - die Antwort hier ist immer gleich."""
    # Neue Login-Adresse = mögliche Konto-Übernahme über «Passwort vergessen» (SEC-AUTH-010);
    # seit 1.13 Bestätigung genau dieser Adresse im Vorgang (TM-02/TM-03)
    enforce_rate_limit(f"email-change:{user.user_id}", limit=10, period_seconds=60 * 60)
    if not account_links.mail_configured(db):
        raise HTTPException(status_code=409, detail={"code": "email_not_configured", "message": "Der E-Mail-Versand ist nicht eingerichtet."})
    account = db.get(AppUser, user.user_id)
    if account is None or account.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=404, detail="User not found")
    email = payload.email.strip().lower()
    # Datenhoheit hitobito (1.12): die Login-Adresse einer verknüpften Person kommt aus hitobito
    from app.services.connections.hitobito import ownership

    ownership.ensure_editable(db, account, {"email": email})
    if not account_links.is_single_address(email):
        raise HTTPException(status_code=400, detail={"code": "email_invalid", "message": "Ungültige E-Mail-Adresse."})
    ensure_no_factor_cooldown(db, user, "user.email_change")
    confirmation.require(user)
    account_links.request_email_change(db, account, email, actor_user_id=user.user_id)
    db.commit()
    return service.get_self(db, user)


@router.post("/me/hitobito-email/accept", response_model=UserRead)
def accept_my_hitobito_email(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("user.email_change")),
):
    """Vorschlag aus hitobito für die eigene Login-Adresse übernehmen (1.12): startet den
    Bestätigungsweg wie eine eigene Änderung (frische Anmeldung, Link an die neue Adresse)."""
    from app.api.routes.participants import suggestion_failure
    from app.services.connections import sync as base_sync
    from app.services.connections.hitobito import people as hitobito_people

    enforce_rate_limit(f"email-change:{user.user_id}", limit=10, period_seconds=60 * 60)
    account = db.get(AppUser, user.user_id)
    if account is None or account.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=404, detail="User not found")
    ensure_no_factor_cooldown(db, user, "user.email_change")
    confirmation.require(user)
    try:
        hitobito_people.accept_email_suggestion(db, account, actor_user_id=user.user_id)
    except base_sync.SyncFailure as exc:
        raise suggestion_failure(exc) from None  # kuratiert, kein unerwarteter Fehler
    audit.log(db, action="user.hitobito_email_accepted", actor=user, entity_type="app_user", entity_id=user.user_id, commit=False)
    db.commit()
    return service.get_self(db, user)


@router.post("/me/hitobito-email/ignore", response_model=UserRead)
def ignore_my_hitobito_email(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Vorschlag aus hitobito für die eigene Login-Adresse ignorieren (nur genau diese Adresse)."""
    from app.api.routes.participants import suggestion_failure
    from app.services.connections import sync as base_sync
    from app.services.connections.hitobito import people as hitobito_people

    account = db.get(AppUser, user.user_id)
    if account is None or account.tenant_id != user.current_tenant_id:
        raise HTTPException(status_code=404, detail="User not found")
    try:
        hitobito_people.ignore_email_suggestion(db, account)
    except base_sync.SyncFailure as exc:
        raise suggestion_failure(exc) from None  # kuratiert, kein unerwarteter Fehler
    audit.log(db, action="user.hitobito_email_ignored", actor=user, entity_type="app_user", entity_id=user.user_id, commit=False)
    db.commit()
    return service.get_self(db, user)


@router.delete("/me/email-change", response_model=UserRead)
def cancel_my_email_change(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    if account_links.cancel_email_change(db, user.user_id):
        audit.log(db, action="user.email_change_cancelled", actor=user, entity_type="app_user", entity_id=user.user_id, commit=False)
    db.commit()
    return service.get_self(db, user)


@router.post("/me/password", response_model=UserRead)
def change_my_password(
    payload: UserPasswordChange,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("password.change")),
):
    # Altes Passwort wie bisher; mit zweitem Faktor zusätzlich Bestätigung genau dieses Wechsels
    # (1.13, TM-02). Ohne Faktor ist das bisherige Passwort im Formular die Bestätigung.
    confirmation.require(user, skip=not mfa_service.has_factor(db, user.user_id))
    try:
        current = service.change_own_password(db, user, payload)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Password could not be changed") from exc
    audit.log(db, action="user.password_changed", actor=user, entity_type="user", entity_id=user.user_id)
    events.record(event_type="password.change", outcome="success", user_id=user.user_id, tenant_id=user.current_tenant_id, session_id=user.session_id)
    # session_revoke_at beendet alle anderen Sessions; die eigene bleibt (gleiche Session-ID, neues
    # Cookie), sonst flöge die Person sofort nach dem Wechsel raus (Bereichs-Audit 05).
    # Andere bekannte Geräte vergessen (Security-Review M4), das aktuelle bleibt
    from app.auth_security import devices

    devices.revoke_others(db, user.user_id, devices.device_id_from_request(request))
    _keep_current_session(db, response, user, reason="password_change")
    return current


def _keep_current_session(db: Session, response: Response, user: CurrentUser, *, reason: str, mfa: bool | None = None) -> AuthSession:
    """Alle anderen Sessions beenden (Audit 9.3), die aktuelle mit neuem Cookie behalten.

    Nie ein Token ohne sid ausstellen (Security-Review M1): eine Session von vor dem Update wird ins
    Register übernommen - mit ihrer alten Ausstellung als auth_time und ihrem alten Ablauf, also
    weder verlängert noch für Step-up frischer."""
    session_register.revoke_all(db, user.user_id, reason=reason, except_id=user.session_id)
    record = db.get(AuthSession, user.session_id) if user.session_id else None
    if record is None:
        record = session_register.adopt_legacy(
            db, user_id=user.user_id, tenant_id=user.current_tenant_id, mfa=user.mfa_verified,
            issued_at=user.token_issued_at, expires_at=user.token_expires_at,
        )
        user.session_id = record.id
    if mfa:
        record.mfa = True
    db.commit()
    issue_session_cookie(response, user.user_id, mfa_verified=record.mfa, sid=str(record.id), expires_at=record.expires_at)
    return record


def _after_factor_change(db: Session, response: Response, user: CurrentUser, *, method: str | None) -> None:
    """Faktor hinzugefügt/entfernt: andere Sessions beenden (wer sie gestohlen hat, behält sonst
    Zugriff), die eigene behält ihre ID. Ein neuer Faktor gilt als frische starke Anmeldung."""
    db_user = db.get(AppUser, user.user_id)
    if db_user is not None:
        from datetime import UTC, datetime

        db_user.session_revoke_at = datetime.now(UTC)
    record = _keep_current_session(db, response, user, reason="mfa_change", mfa=method is not None or user.mfa_verified)
    if method:
        # Faktor gerade erfolgreich bestätigt: starke Anmeldung für diese Session
        session_register.mark_strong_auth(db, record, method)
        db.commit()


# ── Angemeldete Geräte (SEC-AUTH-011) ──────────────────────────────────


@router.get("/me/sessions", response_model=SessionListRead)
def list_my_sessions(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eigene aktive Sessions (keine Permission nötig, nur eigene Daten).

    ``current`` gilt für die ganze aktuelle Anmeldung: auf einer Vereins-Domain auch für die
    Eltern-Session der Hauptdomain (Domain-Bridge). Sie ist dasselbe Gerät und dieselbe Anmeldung;
    wer sie einzeln abmeldet, beendet die eigene Sitzung mit (sessions.validate, ``parent_ended``).
    Die Oberfläche bietet «Abmelden» deshalb nur für nicht-aktuelle Zeilen an."""
    rows = session_register.list_active(db, user.user_id)
    by_id = {row.id: row for row in rows}
    own_chain = set()
    link = by_id.get(user.session_id) if user.session_id else None
    while link is not None and link.id not in own_chain:
        own_chain.add(link.id)
        link = by_id.get(link.parent_id) if link.parent_id else None
    return SessionListRead(
        sessions=[
            SessionDeviceRead(
                id=row.public_id, current=row.id in own_chain, user_agent_family=row.user_agent_family, host=row.host,
                created_at=row.created_at, last_seen_at=row.last_seen_at, mfa=row.mfa, via_bridge=row.parent_id is not None,
                country=row.country,
            )
            for row in rows
        ],
        legacy_session=user.session_id is None,
    )


@router.get("/me/devices", response_model=list[KnownDeviceRead])
def list_my_devices(request: Request, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eigene bekannte Geräte (von Sperren ausgenommen, Security-Review M4) - nur eigene Daten."""
    from app.auth_security import devices

    current = devices.device_id_from_request(request)
    current_hashes = set(devices._hash_candidates(current)) if current else set()
    return [
        KnownDeviceRead(id=row.public_id, user_agent_family=row.user_agent_family, created_at=row.created_at,
                        last_seen_at=row.last_seen_at, current=row.device_hash in current_hashes, country=row.last_country)
        for row in devices.list_active(db, user.user_id)
    ]


@router.get("/me/security-activity", response_model=list[SecurityActivityItemRead])
def list_my_security_activity(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eigene Sicherheitsaktivität der letzten 30 Tage (1.10): Anmeldungen, nicht abgeschlossene
    Anmeldungen am zweiten Faktor, Passwort- und Faktor-Änderungen - nur eigene Daten (Konto und
    Mandant gefiltert, zusätzlich RLS), ohne Netz-/Geräte-Pseudonyme."""
    from app.auth_security import mfa_incomplete

    return mfa_incomplete.profile_activity(db, user_id=user.user_id, tenant_id=user.current_tenant_id)


@router.delete("/me/devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_my_device(device_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Bekanntes Gerät vergessen; seine Sessions enden mit. Fremde/unbekannte: 404."""
    from datetime import UTC, datetime

    from app.models import AuthKnownDevice

    row = db.query(AuthKnownDevice).filter(AuthKnownDevice.public_id == device_id, AuthKnownDevice.user_id == user.user_id).one_or_none()
    if row is None or row.revoked_at is not None:
        raise HTTPException(status_code=404, detail="Device not found")
    row.revoked_at = datetime.now(UTC)
    session_ids = list(db.scalars(select(AuthSession.id).where(AuthSession.device_id == row.id, AuthSession.revoked_at.is_(None))))
    session_register.revoke(db, session_ids, reason="device_revoked")
    db.commit()
    events.record(event_type="device.revoke", outcome="success", user_id=user.user_id, tenant_id=user.current_tenant_id, session_id=user.session_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/me/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_my_session(session_id: uuid.UUID, response: Response, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eine eigene Session beenden (fremde oder unbekannte: 404, kein Existenz-Orakel)."""
    row = db.query(AuthSession).filter(AuthSession.public_id == session_id, AuthSession.user_id == user.user_id).one_or_none()
    if row is None or row.revoked_at is not None:
        raise HTTPException(status_code=404, detail="Session not found")
    session_register.revoke(db, [row.id], reason="user_revoked")
    db.commit()
    events.record(event_type="session.revoke", outcome="success", user_id=user.user_id, tenant_id=user.current_tenant_id, session_id=row.id, details={"scope": "one"})
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/me/sessions/revoke-others", response_model=dict[str, int])
def revoke_my_other_sessions(response: Response, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Alle anderen Geräte abmelden; die aktuelle Session bleibt. Sessions von vor dem Update
    (ohne Register) werden über session_revoke_at mit beendet."""
    revoked = session_register.revoke_all(db, user.user_id, reason="user_revoked_others", except_id=user.session_id)
    db_user = db.get(AppUser, user.user_id)
    if db_user is not None:
        from datetime import UTC, datetime

        db_user.session_revoke_at = datetime.now(UTC)
    _keep_current_session(db, response, user, reason="user_revoked_others")
    events.record(event_type="session.revoke", outcome="success", user_id=user.user_id, tenant_id=user.current_tenant_id, session_id=user.session_id, details={"scope": "others", "revoked": revoked})
    return {"revoked": revoked}


@router.get("/me/notification-preferences", response_model=NotificationPreferencesRead)
def get_my_notification_preferences(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Eigene Benachrichtigungen je Kategorie und Kanal (eigene Daten, keine Permission nötig)."""
    if user.current_tenant_id is None:
        raise HTTPException(status_code=400, detail="No active tenant")
    return notification_preferences.read(db, user.user_id, user.current_tenant_id)


@router.put("/me/notification-preferences", response_model=NotificationPreferencesRead)
def put_my_notification_preferences(
    payload: NotificationPreferencesWrite, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    if user.current_tenant_id is None:
        raise HTTPException(status_code=400, detail="No active tenant")
    try:
        return notification_preferences.write(db, user.user_id, user.current_tenant_id, payload)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="Preferences could not be saved") from exc


def _resolve_user_id(db: Session, user_id: uuid.UUID, user: CurrentUser) -> int:
    """Konto des eigenen Mandanten. Erst das Recht, dann die an den Mandanten gebundene Suche:
    fremde und unbekannte IDs ergeben dasselbe 404, ohne access.manage immer 403 (kein
    Existenz-Orakel, SECURITY-RULES 1.1/1.3/1.6)."""
    require_permission(user, P.ACCESS_MANAGE)
    internal_id = public_id_service.resolve_internal_id(db, AppUser, user_id, tenant_id=user.current_tenant_id)
    if internal_id is None:
        raise HTTPException(status_code=404, detail="User not found")
    return internal_id


def _resolve_factor_id(db: Session, factor_id: uuid.UUID, *, owner_user_id: int) -> int:
    """Faktor genau dieses Kontos; ein Faktor eines anderen Kontos antwortet wie ein unbekannter."""
    internal_id = db.scalar(
        select(UserMfaFactor.id).where(UserMfaFactor.public_id == factor_id, UserMfaFactor.user_id == owner_user_id)
    )
    if internal_id is None:
        raise HTTPException(status_code=404, detail="MFA factor not found")
    return internal_id


@router.get("/{user_id}/mfa", response_model=UserMfaRead)
def get_user_mfa(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    internal_user_id = _resolve_user_id(db, user_id, user)
    return mfa_service.get_managed_user_overview(db, user, internal_user_id)


@router.delete("/{user_id}/mfa/factors/{factor_id}", response_model=UserMfaRead)
def delete_user_mfa_factor(
    user_id: uuid.UUID,
    factor_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.ACCESS_MANAGE)
    require_recent_auth(user, kind=ADMIN, action="user.mfa_reset")
    internal_user_id = _resolve_user_id(db, user_id, user)
    if internal_user_id == user.user_id:
        # Eigene Faktoren nur im Profil (Bestätigung im Vorgang, Abkühlung neuer Faktoren, 1.13 TM-14)
        raise HTTPException(status_code=409, detail={"code": "own_factor_via_profile", "message": "Deine eigenen Faktoren verwaltest du unter Mein Profil."})
    # Schutzregel (keine Konten Höherberechtigter) vor der Faktorsuche, sonst verriete 403/404,
    # ob ein Faktor dieses Kontos existiert.
    role_service.ensure_can_manage_account(db, user, internal_user_id)
    internal_factor_id = _resolve_factor_id(db, factor_id, owner_user_id=internal_user_id)
    result = mfa_service.delete_managed_user_factor(db, user, internal_user_id, internal_factor_id)
    audit.log(
        db,
        action="user.mfa_factor_deleted",
        actor=user,
        entity_type="user_mfa_factor",
        entity_id=internal_factor_id,
        details={"target_user_id": internal_user_id},
    )
    return result


@router.post("/{user_id}/mfa/passkey-reset-link", response_model=UserMfaRead)
def resend_user_passkey_reset_link(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Notweg (1.15): neuer Einrichtungslink an die Login-Adresse einer Person, deren Passkeys
    zurückgesetzt wurden (z. B. Link abgelaufen). Wie das Zurücksetzen: access.manage, frische
    Anmeldung, nicht für sich selbst, keine Konten Höherberechtigter."""
    from app.services import passkey_reset_service

    require_permission(user, P.ACCESS_MANAGE)
    require_recent_auth(user, kind=ADMIN, action="user.mfa_reset")
    internal_user_id = _resolve_user_id(db, user_id, user)
    if internal_user_id == user.user_id:
        raise HTTPException(status_code=409, detail={"code": "own_factor_via_profile", "message": "Deine eigenen Faktoren verwaltest du unter Mein Profil."})
    role_service.ensure_can_manage_account(db, user, internal_user_id)
    target = db.scalar(select(AppUser).where(AppUser.id == internal_user_id).with_for_update())
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    passkey_reset_service.resend_link(db, user, target)
    audit.log(db, action="user.passkey_reset_link_sent", actor=user, entity_type="app_user", entity_id=internal_user_id, commit=False)
    db.commit()
    return mfa_service.get_managed_user_overview(db, user, internal_user_id)


@router.post("/{user_id}/mfa/support-reset/cancel", response_model=UserMfaRead)
def cancel_user_support_reset(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Notweg (1.15): jede Person mit Rechteverwaltung bricht eine geplante Rücksetzung durch den
    hocX-Support ab (schützt, schwächt nichts - deshalb ohne frische Anmeldung)."""
    from app.services import passkey_reset_service

    require_permission(user, P.ACCESS_MANAGE)
    internal_user_id = _resolve_user_id(db, user_id, user)
    target = db.scalar(select(AppUser).where(AppUser.id == internal_user_id).with_for_update())
    if target is None:
        raise HTTPException(status_code=404, detail="User not found")
    if passkey_reset_service.cancel_support_reset(db, target, actor_name=user.display_name):
        audit.log(db, action="user.mfa_support_reset_cancelled", actor=user, entity_type="app_user", entity_id=internal_user_id, commit=False)
    db.commit()
    if internal_user_id == user.user_id:
        return mfa_service.get_self_overview(db, user, None)
    return mfa_service.get_managed_user_overview(db, user, internal_user_id)


@router.get("/{user_id}", response_model=UserRead)
def get_user(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    internal_user_id = _resolve_user_id(db, user_id, user)
    current = service.get_user(db, internal_user_id, user)
    if current is None:
        raise HTTPException(status_code=404, detail="User not found")
    return current


def _changes_foreign_login_email(db: Session, actor: CurrentUser, target_id: int, values: dict) -> bool:
    """Neue Login-Adresse eines FREMDEN Kontos durch die Verwaltung (Login aktiv): wirkt über
    «Passwort vergessen» wie eine Konto-Übernahme, darum Bestätigung genau dieser Anfrage im
    Vorgang wie beim eigenen Wechsel (1.13). Die eigene Adresse geht nur im Profil."""
    if target_id == actor.user_id or "email" not in values:
        return False
    target = db.get(AppUser, target_id)
    return bool(target is not None and target.tenant_id == actor.current_tenant_id and target.login_enabled
                and login_email_changes(target.email, values))


@router.patch("/{user_id}", response_model=UserRead)
def patch_user(
    user_id: uuid.UUID,
    payload: UserUpdate,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    confirmation: ActionConfirmation = Depends(action_confirmation("tenant.security_policy")),
    email_confirmation: ActionConfirmation = Depends(action_confirmation("user.email_change")),
):
    internal_user_id = _resolve_user_id(db, user_id, user)
    weakening = False
    if payload.role_ids is not None or payload.system_role is not None:
        # Rolle mit MFA-/Passkey-Pflicht entziehen = Bestätigung im Vorgang (1.13, TM-02)
        requested = service._requested_roles(db, user.current_tenant_id, payload.role_ids, payload.system_role)
        weakening = role_service.removes_security_role(db, internal_user_id, requested)
    if weakening:
        confirmation.require(user)
    elif _changes_foreign_login_email(db, user, internal_user_id, payload.model_dump(include={"email"}, exclude_unset=True)):
        email_confirmation.require(user)
    try:
        current = service.update_user(db, internal_user_id, payload, user)
    except ValueError as exc:
        # Kuratierte Validierung (z. B. Austritt vor Eintritt) vor jedem Schreiben - 400 statt 500.
        raise HTTPException(status_code=400, detail=account_links.input_error_detail(exc)) from exc
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="User could not be updated") from exc
    if current is None:
        raise HTTPException(status_code=404, detail="User not found")
    if payload.is_active is not None:
        action = "user.activated" if payload.is_active else "user.deactivated"
        audit.log(db, action=action, actor=user, entity_type="user", entity_id=internal_user_id)
    return current


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_user(
    user_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    internal_user_id = _resolve_user_id(db, user_id, user)
    try:
        deleted = service.delete_user(db, internal_user_id, user)
    except SQLAlchemyError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail="User could not be deleted") from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="User not found")
