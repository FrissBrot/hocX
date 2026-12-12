"""Passkey-Pflicht je Organisation und Rolle (1.13, Bedrohungsmodell TM-01) - die EINE Stelle dafür.

Zusätzlich zur MFA-Pflicht (``mfa_policy``) kann eine Organisation verlangen, dass Konten (alle bzw.
mit bestimmten Rollen) einen Passkey nutzen: der einzige phishing-resistente Faktor (RP-ID-Bindung).
Ein Passkey-Pflicht-Konto braucht damit immer einen zweiten Faktor (``mfa_policy.account_requires_mfa``).

Wirkung (``passkey_only``): hat ein Pflicht-Konto einen Passkey, meldet es sich nur noch damit an
und bestätigt nur noch damit (kein TOTP, kein E-Mail-Code, kein Passwort im Step-up). Sitzungen,
die nicht mit Passkey entstanden oder bestätigt wurden, enden (``core/security``).

Übergang (wie bei der MFA-Pflicht, Entscheid 18.11.2026): ein BESTEHENDES Konto ohne Passkey hat
``auth_passkey_grace_days`` (Standard 3) Zeit; in der Frist gilt der bisherige Faktor weiter, der
Login weist auf die Einrichtung hin. Danach verlangt der Login nach dem bisherigen Faktor die
Einrichtung eines Passkeys, bevor es eine Sitzung gibt. Neue Konten und Konten nach einem
Faktor-Reset richten den Passkey direkt beim (nächsten) Login ein.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, select, update
from sqlalchemy.orm import Session


def _tenant_requires(db: Session, tenant_id: int | None) -> bool:
    from app.models import Tenant

    if tenant_id is None:
        return False
    tenant = db.get(Tenant, tenant_id)
    return bool(tenant is not None and tenant.require_passkey)


def _role_requires(db: Session, user_id: int) -> bool:
    from app.models import TenantRole, UserRole

    return bool(db.scalar(select(exists().where(
        UserRole.user_id == user_id, UserRole.role_id == TenantRole.id, TenantRole.require_passkey.is_(True),
    ))))


def account_requires_passkey(
    db: Session, user_id: int, *, tenant_id: int | None = None, role_requires_passkey: bool | None = None,
) -> bool:
    """True, wenn Organisation oder eine Rolle des Kontos einen Passkey verlangt."""
    from app.models import AppUser

    if tenant_id is None:
        user = db.get(AppUser, user_id)
        tenant_id = user.tenant_id if user is not None else None
    if _tenant_requires(db, tenant_id):
        return True
    return role_requires_passkey if role_requires_passkey is not None else _role_requires(db, user_id)


def has_passkey(db: Session, user_id: int) -> bool:
    from app.models import UserMfaFactor

    return db.scalar(
        # Gesperrte Passkeys (Zähler lief zurück, B-03) zählen nicht
        select(UserMfaFactor.id).where(
            UserMfaFactor.user_id == user_id, UserMfaFactor.factor_type == "webauthn", UserMfaFactor.locked_at.is_(None),
        ).limit(1)
    ) is not None


def passkey_only(db: Session, user_id: int, *, tenant_id: int | None = None, role_requires_passkey: bool | None = None) -> bool:
    """Pflicht-Konto mit Passkey: Anmeldung und Bestätigung nur noch mit Passkey."""
    return account_requires_passkey(db, user_id, tenant_id=tenant_id, role_requires_passkey=role_requires_passkey) and has_passkey(db, user_id)


def passkey_grace_until(db: Session, user_id: int, *, tenant_id: int | None = None, now: datetime | None = None) -> datetime | None:
    """Laufende Übergangsfrist eines Pflicht-Kontos ohne Passkey - sonst None (keine Pflicht, schon
    ein Passkey, neues Konto, Faktor zurückgesetzt oder Frist um). Die Frist beginnt beim ersten
    Erkennen und wird gespeichert (``app_user.passkey_grace_until``)."""
    from app.core.config import settings
    from app.models import AppUser

    if not account_requires_passkey(db, user_id, tenant_id=tenant_id) or has_passkey(db, user_id):
        return None
    user = db.get(AppUser, user_id)
    if user is None or user.first_login_at is None or user.mfa_reset_pending_since is not None:
        return None
    now = now or datetime.now(UTC)
    if user.passkey_grace_until is None:
        deadline = now + timedelta(days=settings.auth_passkey_grace_days)
        db.execute(update(AppUser).where(AppUser.id == user_id, AppUser.passkey_grace_until.is_(None)).values(passkey_grace_until=deadline))
        db.commit()
        db.refresh(user)
    return user.passkey_grace_until if user.passkey_grace_until and user.passkey_grace_until > now else None


def passkey_setup_due(db: Session, user_id: int, *, tenant_id: int | None = None) -> bool:
    """Pflicht-Konto ohne Passkey und ohne laufende Frist: vor der Sitzung einen Passkey einrichten."""
    if not account_requires_passkey(db, user_id, tenant_id=tenant_id) or has_passkey(db, user_id):
        return False
    return passkey_grace_until(db, user_id, tenant_id=tenant_id) is None


def session_satisfies(amr: list[str] | None) -> bool:
    """Wurde die Sitzung mit Passkey angemeldet oder bestätigt?"""
    return "passkey" in (amr or [])


def forget_ended_grace(db: Session, tenant_id: int, *, user_id: int | None = None) -> None:
    """Pflicht entfallen (Organisation/Rolle): gespeicherte Fristen löschen, wo weder Organisation
    noch eine Rolle des Kontos noch einen Passkey verlangt - ein späteres Einschalten ist wieder
    «neu Pflicht» mit voller Frist. Ohne Commit."""
    from app.models import AppUser, Tenant, TenantRole, UserRole

    db.flush()
    conditions = [
        AppUser.tenant_id == tenant_id,
        AppUser.passkey_grace_until.is_not(None),
        ~exists().where(Tenant.id == tenant_id, Tenant.require_passkey.is_(True)),
        ~exists().where(UserRole.user_id == AppUser.id, UserRole.role_id == TenantRole.id, TenantRole.require_passkey.is_(True)),
    ]
    if user_id is not None:
        conditions.append(AppUser.id == user_id)
    db.execute(update(AppUser).where(*conditions).values(passkey_grace_until=None).execution_options(synchronize_session="fetch"))
