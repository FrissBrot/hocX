"""Faktor-Bestätigung im Vorgang (1.13, Bedrohungsmodell TM-02) und Sperrfrist nach Reset (TM-03).

Ein junges ``auth_time`` (Step-up-Fenster 10/15 min, ``step_up.require_recent_auth``) genügt für
Persistenz-Aktionen nicht mehr: eine eben per Phishing-Proxy erlangte Sitzung hätte es automatisch.
Diese Aktionen verlangen IMMER eine frische Bestätigung genau für diese eine Anfrage:

- Faktor hinzufügen (``mfa.enroll``) und entfernen (``mfa.remove``),
- Login-Adresse ändern (``user.email_change``),
- Organisations-Export (``tenant.export``),
- neue Claude-Verbindung und Zustimmung in Claude (``claude_access.connection_create``/``.consent``),
- Passwort ändern (``password.change``; ohne zweiten Faktor ist das bisherige Passwort im Formular
  die Bestätigung),
- MFA- bzw. Passkey-Pflicht der Organisation abschwächen (``tenant.security_policy``).

Ablauf (analog zum Plattform-Admin, ``app/core/admin_step_up.py``): Die Route antwortet ohne
Bestätigung mit 403 ``action_confirmation_required``. Der Browser bestätigt den Faktor über
``POST /api/auth/step-up`` mit ``binding`` = Methode, Pfad und SHA-256 des Request-Bodys und erhält
ein Einmal-Token (``auth_action_confirm_ttl_seconds``, Standard 120 s, nur der Hash liegt in Redis).
Die Wiederholung schickt es im Header ``X-Hocx-Confirm``. Das Backend prüft Konto, Sitzung und
Bindung gegen die tatsächliche Anfrage und verbraucht das Token atomar (GETDEL): eine Bestätigung für
«Adresse a@x setzen» gilt weder für «b@y» noch für einen Faktor oder eine zweite Wiederholung.

Faktor: Passkey bzw. TOTP, wenn das Konto einen hat (bei Passkey-Pflicht nur Passkey), sonst das
Passwort (``StepUpService._methods``).

Sperrfrist (``ensure_not_locked``): Nach «Passwort vergessen» eines Kontos ohne zweiten Faktor sind
sensible Aktionen ``auth_reset_cooldown_hours`` (Standard 48) gesperrt (``app_user.sensitive_locked_until``,
gesetzt in ``notifications/account.complete_for_user``): wer nur das Postfach übernommen hat, kann in
dieser Zeit weder Adresse noch Faktor, Export, Claude-Verbindung oder Rechte ändern.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import cache

from fastapi import HTTPException, Request, status

from app.auth_security import events
from app.core.admin_step_up import normalize_step_up_path
from app.core.config import settings

CONFIRM_HEADER = "x-hocx-confirm"
_PREFIX = "action-confirm:"
_MAX_TOKEN_LENGTH = 128

ACTIONS = frozenset({
    "mfa.enroll",
    "mfa.remove",
    "user.email_change",
    "tenant.export",
    "claude_access.connection_create",
    "claude_access.consent",
    # Bestehende Verbindung erweitern bzw. neu verbindbar machen (Nutzer-Entscheid 1.13)
    "claude_access.connection_widen",
    "claude_access.connection_prepare",
    "password.change",
    # Sicherheitsregeln der Organisation abschwächen (MFA- bzw. Passkey-Pflicht aufheben, Review 1.13)
    "tenant.security_policy",
})

# Diese Step-up-Aktionen bleiben in der Sperrfrist nach einem Reset erlaubt: sie schwächen nichts
# (Passwort ändern, Faktor entfernen/Standardmethode bei einem Konto ohne Faktor) bzw. schützen
# (Sitzungen eines anderen Kontos beenden).
COOLDOWN_EXEMPT = frozenset({"password.change", "mfa.remove", "mfa.preferred", "sessions.revoke_user"})


def binding_for(method: str, path: str, body_sha256: str) -> str:
    return f"{method.upper()} {normalize_step_up_path(path)} {body_sha256.lower()}"


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _redis():
    from app.core.redis_client import get_redis_sync

    return get_redis_sync()


def issue(*, user_id: int, session_id, binding: str, method: str) -> str:
    """Einmal-Token nach bestandenem Faktor (StepUpService.verify mit ``binding``)."""
    token = secrets.token_urlsafe(32)
    payload = json.dumps({"user_id": user_id, "session_id": str(session_id) if session_id else None, "binding": binding, "method": method})
    _redis().set(f"{_PREFIX}{_hash(token)}", payload, ex=max(10, settings.auth_action_confirm_ttl_seconds))
    return token


def _required(action: str, *, reason: str | None = None) -> HTTPException:
    detail: dict = {"code": "action_confirmation_required", "message": "Bitte bestätige diese Aktion mit deinem Faktor", "action": action}
    if reason:
        detail["reason"] = reason
    return HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def ensure_not_locked(user, action: str) -> None:
    """403 ``reset_cooldown`` in der Sperrfrist nach «Passwort vergessen» ohne zweiten Faktor."""
    if action in COOLDOWN_EXEMPT:
        return
    until = getattr(user, "sensitive_locked_until", None)
    if until is None:
        return
    until = until if until.tzinfo else until.replace(tzinfo=UTC)
    if until <= datetime.now(UTC):
        return
    events.record(event_type="stepup.required", outcome="blocked", user_id=user.user_id, tenant_id=user.current_tenant_id,
                  session_id=user.session_id, details={"action": action, "reason": "reset_cooldown"})
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": "reset_cooldown", "message": "Nach dem Zurücksetzen des Passworts ist diese Aktion vorübergehend gesperrt",
                "until": until.isoformat(), "action": action},
    )


@dataclass
class ActionConfirmation:
    """Vom Dependency gelesen (Header + Bindung der tatsächlichen Anfrage), geprüft und verbraucht
    erst mit ``require`` - nach den fachlichen Prüfungen der Route, damit eine fehlende Berechtigung
    keine Bestätigung verbraucht."""

    action: str
    token: str | None
    binding: str

    def require(self, user, *, skip: bool = False) -> None:
        ensure_not_locked(user, self.action)
        if skip:
            return
        if not self.token:
            events.record(event_type="stepup.required", outcome="challenged", user_id=user.user_id, tenant_id=user.current_tenant_id,
                          session_id=user.session_id, details={"action": self.action, "mode": "bound"})
            raise _required(self.action)
        raw = _redis().getdel(f"{_PREFIX}{_hash(self.token)}")
        data = None
        if raw is not None:
            try:
                data = json.loads(raw)
            except (TypeError, ValueError):
                data = None
        session = str(user.session_id) if user.session_id else None
        if (
            not isinstance(data, dict)
            or data.get("user_id") != user.user_id
            or data.get("session_id") != session
            or not secrets.compare_digest(str(data.get("binding") or ""), self.binding)
        ):
            events.record(event_type="stepup.failure", outcome="failure", user_id=user.user_id, tenant_id=user.current_tenant_id,
                          session_id=user.session_id, details={"action": self.action, "reason": "confirmation_invalid"})
            raise _required(self.action, reason="invalid")
        events.record(event_type="stepup.success", outcome="success", user_id=user.user_id, tenant_id=user.current_tenant_id,
                      session_id=user.session_id, details={"action": self.action, "method": str(data.get("method") or ""), "mode": "bound"})


async def _read(request: Request, action: str) -> ActionConfirmation:
    raw = request.headers.get(CONFIRM_HEADER)
    token = raw.strip() if raw and len(raw) <= _MAX_TOKEN_LENGTH else None
    body = await request.body()
    raw_path = request.scope.get("raw_path")
    path = raw_path.decode("latin-1") if raw_path else request.url.path
    return ActionConfirmation(action, token or None, binding_for(request.method, path, hashlib.sha256(body).hexdigest()))


@cache  # je Aktion dieselbe Funktion (Tests: dependency_overrides)
def action_confirmation(action: str):
    """Dependency: ``confirmation: ActionConfirmation = Depends(action_confirmation("mfa.enroll"))``,
    in der Route nach den Rechteprüfungen ``confirmation.require(user)``."""
    assert action in ACTIONS, action

    async def dependency(request: Request) -> ActionConfirmation:
        return await _read(request, action)

    return dependency


def ensure_own_login_email_via_profile(actor, target_user_id: int) -> None:
    """Die eigene Login-Adresse ändert ein Konto nur im Profil (mit Bestätigung im Vorgang), nie über
    die Verwaltungspfade /users bzw. /participants - sonst umginge eine gestohlene Admin-Sitzung die
    Bindung über das Step-up-Zeitfenster (1.13, TM-02)."""
    if actor is not None and getattr(actor, "user_id", None) == target_user_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "own_login_email_via_profile", "message": "Deine eigene Login-E-Mail änderst du unter Mein Profil."},
        )



def active_factor_cooldown(db, user_id: int, *, excluding_factor_id: int | None = None):
    """Ende der Abkühlung eines neuen Faktors (1.13, TM-14) oder None. ``excluding_factor_id``: den
    abkühlenden Faktor selbst darf die Person entfernen (z. B. versehentlich hinzugefügt)."""
    from sqlalchemy import func, select

    from app.models import UserMfaFactor

    statement = select(func.max(UserMfaFactor.cooldown_until)).where(
        UserMfaFactor.user_id == user_id, UserMfaFactor.cooldown_until > datetime.now(UTC),
    )
    if excluding_factor_id is not None:
        statement = statement.where(UserMfaFactor.id != excluding_factor_id)
    return db.scalar(statement)


def ensure_no_factor_cooldown(db, user, action: str, *, excluding_factor_id: int | None = None) -> None:
    """403 ``factor_cooldown``: ein Faktor aus neuer Sitzung bzw. von unbekanntem Gerät (Konto hatte
    schon einen) darf 24 h lang keine anderen Faktoren entfernen und keine Login-Adresse ändern
    (1.13, Bedrohungsmodell TM-14) - sonst sperrt ein abgefangener Login die Inhaberin aus."""
    until = active_factor_cooldown(db, user.user_id, excluding_factor_id=excluding_factor_id)
    if until is None:
        return
    events.record(event_type="stepup.required", outcome="blocked", user_id=user.user_id, tenant_id=user.current_tenant_id,
                  session_id=user.session_id, details={"action": action, "reason": "factor_cooldown"})
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": "factor_cooldown", "message": "Ein neuer zweiter Faktor ist noch in der Abkühlzeit",
                "until": until.isoformat(), "action": action},
    )
