"""Step-up-Prüfung (SEC-AUTH-010): Faktor bzw. Passwort bestätigen, Frische der Session setzen.

Siehe app/auth_security/step_up.py für die Regel und die geschützten Aktionen."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from fastapi import HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth_security import action_confirm
from app.auth_security import context as request_context
from app.auth_security import events
from app.auth_security import sessions as session_register
from app.auth_security.guard import consume_factor_attempt, refund_factor_attempt
from app.core import passkey_policy
from app.core.auth_pseudonym import subject_hash
from app.core.rate_limit import consume_attempt, release_attempt
from app.core.secret_crypto import decrypt_secret
from app.core.security import CurrentUser, issue_session_cookie, verify_password
from app.core.totp import verify_totp_code
from app.core.webauthn import build_assertion_options, generate_challenge
from app.models import AppUser, AuthSession, UserMfaFactor
from app.schemas.step_up import StepUpOptionsRead, StepUpRead, StepUpRequest
from app.schemas.mfa import PasskeyAssertionStartRead
from app.services.mfa_service import MfaService, claim_totp_counter

_PASSWORD_LIMIT = 10
STEP_UP_FLOW_TTL_SECONDS = 2 * 60
_WINDOW = 15 * 60


def password_confirms_identity(account: AppUser | None, auth_time: datetime | None) -> bool:
    """Taugt das Passwort zur Bestätigung (Step-up, Passwort ändern)? Nicht, wenn es aus einem
    Datenleck bekannt ist und die laufende Sitzung älter ist als diese Markierung: dann kennt es
    womöglich auch, wer ein altes Sitzungscookie hat (Security-Review 1.5.2). Nach einer neuen
    Anmeldung (seit der Markierung nur mit zweitem Faktor bzw. E-Mail-Code möglich) wieder ja."""
    if account is None:
        return False
    breached = account.password_breached_at
    return breached is None or (auth_time is not None and auth_time > breached)


class StepUpService:
    def __init__(self) -> None:
        self.mfa = MfaService()

    def _factors(self, db: Session, user_id: int, factor_type: str | None = None) -> list[UserMfaFactor]:
        """Faktoren, die bestätigen dürfen: ein neuer Faktor in der Abkühlzeit (1.13, TM-14) nicht,
        solange ein älterer da ist - sonst diente ein abgefangen hinzugefügter Faktor sofort als
        Bestätigung für Export, Claude-Verbindung, Passwort oder Sicherheitsregeln."""
        # Gesperrte Passkeys (Zähler lief zurück, B-03) bestätigen nie
        all_factors = [factor for factor in self.mfa._list_factors(db, user_id) if factor.locked_at is None]
        if passkey_policy.passkey_only(db, user_id):
            # Passkey-Pflicht: nur Passkeys bestätigen. Ältere TOTP-Faktoren zählen hier nicht als
            # «älterer Faktor» - sonst sperrte die Abkühlung des ersten Passkeys (Pflicht-Konto mit
            # TOTP-Bestand) 24 h lang jede Bestätigung (Security-Review Integration 1.13, M1).
            # Abkühlung gilt unter den Passkeys weiter.
            all_factors = [factor for factor in all_factors if factor.factor_type == "webauthn"]
        now = datetime.now(UTC)
        settled = [factor for factor in all_factors if not factor.cooldown_until or factor.cooldown_until <= now]
        usable = settled or all_factors
        return [factor for factor in usable if factor_type is None or factor.factor_type == factor_type]

    def _methods(self, db: Session, user_id: int, request_host: str | None, *, auth_time: datetime | None = None) -> list[str]:
        factors = self._factors(db, user_id)
        if passkey_policy.passkey_only(db, user_id):
            # Passkey-Pflicht (1.13): kein TOTP, kein Passwort als Bestätigung
            return ["passkey"] if self.mfa.can_add_passkey_here(request_host) else []
        methods: list[str] = []
        if any(factor.factor_type == "totp" and factor.secret_encrypted for factor in factors):
            methods.append("totp")
        if self.mfa.can_add_passkey_here(request_host) and any(factor.factor_type == "webauthn" for factor in factors):
            methods.append("passkey")
        if not factors and password_confirms_identity(db.get(AppUser, user_id), auth_time):
            methods.append("password")
        return methods

    def options(self, db: Session, user: CurrentUser, request_host: str | None) -> StepUpOptionsRead:
        methods = self._methods(db, user.user_id, request_host, auth_time=user.auth_time)
        return StepUpOptionsRead(
            methods=methods, preferred=self._preferred(db, user.user_id, methods), auth_time=user.auth_time,  # type: ignore[arg-type]
            passkey_required=passkey_policy.passkey_only(db, user.user_id),
        )

    def _preferred(self, db: Session, user_id: int, methods: list[str]) -> str | None:
        """Standardmethode fürs Login (gleiche Regel wie dort), sofern sie hier nutzbar ist."""
        account = db.get(AppUser, user_id)
        if account is None:
            return None
        factor_type = self.mfa._resolve_preferred_factor_type(account, self.mfa._list_factors(db, user_id))
        method = {"webauthn": "passkey", "totp": "totp"}.get(factor_type or "")
        return method if method in methods else None

    def start_passkey(self, db: Session, user: CurrentUser, *, request_host: str | None, request_origin: str) -> PasskeyAssertionStartRead:
        rp_id = self.mfa.rp_id_for_request_host(request_host)
        factors = [
            factor for factor in self._factors(db, user.user_id, factor_type="webauthn")
            if factor.webauthn_rp_id == rp_id and factor.webauthn_credential_id
        ]
        if not factors:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "passkey_not_registered", "message": "Kein Passkey auf dieser Domain"})
        self.mfa.limit_self_flow_start(user.user_id)
        challenge = generate_challenge()
        # Eigene, kurze Gültigkeit wie im Plattform-Admin (1.9.1, Audit B-06): der Dialog startet den
        # Vorgang erst direkt vor der Passkey-Abfrage (step-up-dialog.tsx)
        flow_token = self.mfa._create_flow(
            "step_up_passkey", {"user_id": user.user_id, "challenge": challenge, "rp_id": rp_id, "origin": request_origin},
            ttl_seconds=STEP_UP_FLOW_TTL_SECONDS,
        )
        return PasskeyAssertionStartRead(
            flow_token=flow_token,
            public_key=build_assertion_options(
                challenge=challenge, rp_id=rp_id,
                allow_credentials=[{"id": f.webauthn_credential_id, "type": "public-key", "transports": f.webauthn_transports_json or []} for f in factors],
            ),
        )

    def _fail(self, user: CurrentUser, method: str, code: str, message: str) -> HTTPException:
        # Subjekt-Pseudonym (1.9.1, Audit D-05): Regel stepup_failures je Konto
        events.record(event_type="stepup.failure", outcome="failure", user_id=user.user_id, tenant_id=user.current_tenant_id,
                      subject_hash=subject_hash(user.email), session_id=user.session_id, details={"method": method})
        return HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail={"code": code, "message": message})

    def _verify_totp(self, db: Session, user: CurrentUser, code: str) -> None:
        attempt = consume_factor_attempt(user.user_id, kind="totp")
        for factor in self._factors(db, user.user_id, factor_type="totp"):
            if not factor.secret_encrypted:
                continue
            counter = verify_totp_code(decrypt_secret(factor.secret_encrypted), code, min_counter=factor.totp_last_counter)
            if counter is not None and claim_totp_counter(db, factor.id, counter):
                refund_factor_attempt(attempt)
                return
        raise self._fail(user, "totp", "totp_invalid", "Der TOTP-Code ist nicht gültig")

    def _verify_passkey(self, db: Session, user: CurrentUser, flow_token: str, credential: dict[str, Any]) -> None:
        # Vorgang einmalig verbrauchen (B-03): eine Challenge gilt für genau einen Versuch
        flow = self.mfa._take_flow(flow_token, expected_kind="step_up_passkey")
        if int(flow["user_id"]) != user.user_id:
            raise self._fail(user, "passkey", "mfa_flow_invalid", "Ungültiger Vorgang")
        attempt = consume_factor_attempt(user.user_id, kind="passkey")
        credential_id = credential.get("rawId") or credential.get("id")
        factor = None
        if isinstance(credential_id, str) and credential_id:
            factor = next((item for item in self._factors(db, user.user_id, factor_type="webauthn")
                           if item.webauthn_credential_id == credential_id and item.webauthn_rp_id == str(flow["rp_id"])), None)
        if factor is not None:
            # Zeilensperre wie im Login: gleichzeitige Prüfungen überschreiben den Zähler nicht gegenseitig
            factor = db.scalar(
                select(UserMfaFactor).where(UserMfaFactor.id == factor.id, UserMfaFactor.locked_at.is_(None))
                .with_for_update().execution_options(populate_existing=True)
            )
        if factor is None or not factor.webauthn_public_key_pem:
            raise self._fail(user, "passkey", "passkey_unknown", "Unbekannte Passkey-Anmeldung")
        try:
            self.mfa.check_passkey_assertion(db, factor, flow, credential, context="step_up")
        except HTTPException as exc:
            # Keine Prüfdetails an den Client (B-03)
            raise self._fail(user, "passkey", "passkey_invalid", "Der Passkey konnte nicht geprüft werden") from exc
        db.commit()
        refund_factor_attempt(attempt)

    def _verify_password(self, db: Session, user: CurrentUser, password: str) -> None:
        key = f"stepup-password:{user.user_id}"
        consume_attempt(key, limit=_PASSWORD_LIMIT, period_seconds=_WINDOW)
        account = db.get(AppUser, user.user_id)
        if account is None or not account.password_hash or not verify_password(password, account.password_hash):
            raise self._fail(user, "password", "wrong_current_password", "Passwort ist nicht korrekt")
        release_attempt(key)

    def verify(self, db: Session, response: Response, user: CurrentUser, payload: StepUpRequest, *, request_host: str | None) -> StepUpRead:
        methods = self._methods(db, user.user_id, request_host, auth_time=user.auth_time)
        if payload.method not in methods:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "step_up_method_unavailable", "message": "Diese Bestätigung ist für dein Konto nicht möglich"})
        if payload.method == "totp":
            self._verify_totp(db, user, payload.code or "")
        elif payload.method == "passkey":
            if not payload.flow_token or payload.credential is None:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail={"code": "passkey_invalid", "message": "Passkey-Antwort fehlt"})
            self._verify_passkey(db, user, payload.flow_token, payload.credential)
        else:
            self._verify_password(db, user, payload.password or "")
        record = db.get(AuthSession, user.session_id) if user.session_id else None
        if record is None:
            # Session von vor dem Update (ohne sid): ins Register übernehmen, neues Cookie
            ctx = request_context.current()
            # Ende = Ablauf des alten Tokens, keine Verlängerung (Security-Review N5)
            record = session_register.adopt_legacy(
                db, user_id=user.user_id, tenant_id=user.current_tenant_id, mfa=user.mfa_verified, issued_at=user.token_issued_at,
                expires_at=user.token_expires_at, host=request_host, ip_net_hash=ctx.net_hash, user_agent_family=ctx.user_agent_family,
            )
        session_register.mark_strong_auth(db, record, payload.method)
        db.commit()
        if user.session_id != record.id:
            issue_session_cookie(response, user.user_id, mfa_verified=record.mfa, sid=str(record.id), expires_at=record.expires_at)
        events.record(event_type="stepup.success", outcome="success", user_id=user.user_id, tenant_id=user.current_tenant_id,
                      session_id=record.id, details={"method": payload.method})
        confirmation = None
        if payload.binding is not None:
            # Faktor-Bestätigung im Vorgang (1.13): Einmal-Token, nur für genau diese Anfrage und Sitzung
            confirmation = action_confirm.issue(
                user_id=user.user_id, session_id=record.id, method=payload.method,
                binding=action_confirm.binding_for(payload.binding.method, payload.binding.path, payload.binding.body_sha256),
            )
        return StepUpRead(auth_time=record.auth_time, confirmation=confirmation)
