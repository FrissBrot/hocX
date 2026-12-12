"""Wann ein Konto einen zweiten Faktor braucht - die EINE Stelle dafür.

Alle Pfade fragen hier nach: jeder Request (``get_optional_current_user``), die Mitschreib-
WebSocket-Verbindung, der Login-Flow (``MfaService.prepare_login``), die Profil-/Admin-Übersicht
(``UserMfaRead.required``) und der Erstlogin über eine Einladung (``mfa.required`` in der Antwort
von ``/api/auth/account-link/complete``, die Seite blendet danach «Später einrichten» aus).

Pflicht, sobald das Konto eine Permission mit ``requires_mfa`` hat (Administration, über Rollen),
eine seiner Rollen MFA verlangt (``tenant_role.require_mfa``, Migration 0192, oder Höchststufe der
Klassifizierung ab «vertraulich», ``tenant_role.max_classification``, 1.15 Migration 1020), Organisation oder Rolle einen Passkey
verlangen (``require_passkey``, 1.13, ``app.core.passkey_policy``) ODER sein Mandant MFA
für alle Logins verlangt (``tenant.require_mfa``, Migration 0188,
``app.core.tenant_mfa.tenant_requires_mfa``).

Frist (Entscheid 18.11.2026): Wird MFA für ein BESTEHENDES Konto (``first_login_at`` gesetzt) neu
Pflicht, hat es 3 Tage Zeit (``mfa_grace``). Keine Frist bei Pflicht wegen Administrationsrechten
und für neue Konten - die richten den Faktor beim ersten Login ein.
"""
from __future__ import annotations

from collections.abc import Iterable

from datetime import UTC, datetime, timedelta

from sqlalchemy import exists, select, update
from sqlalchemy.orm import Session

from app.core.permissions import requires_mfa
from app.core.permissions_generated import CLASSIFICATION_MFA_FROM


def role_requires_mfa_for_level(max_classification: int | None) -> bool:
    """Eine Rolle, die vertrauliche Inhalte sehen darf (Höchststufe ab «vertraulich»), verlangt MFA
    wie ``tenant_role.require_mfa`` - mit derselben 3-Tage-Frist für bestehende Konten. Bis der
    Faktor eingerichtet ist, sieht die Sitzung höchstens «intern» (services/content_access.py)."""
    return max_classification is not None and max_classification >= CLASSIFICATION_MFA_FROM


def _role_mfa_condition(role_model):
    """SQL: Rolle verlangt MFA (Schalter oder Höchststufe ab «vertraulich»)."""
    return role_model.require_mfa.is_(True) | (role_model.max_classification >= CLASSIFICATION_MFA_FROM)


def account_requires_mfa(
    db: Session,
    user_id: int,
    *,
    permissions: Iterable[str] | None = None,
    tenant_id: int | None = None,
    role_requires_mfa: bool | None = None,
    role_requires_passkey: bool | None = None,
) -> bool:
    """True, wenn das Konto ohne bestätigten zweiten Faktor keine Session bekommen darf.

    ``permissions``: schon geladene effektive Permissions (spart die Abfrage auf jedem Request).
    ``tenant_id``: Mandant des Kontos (ohne Angabe aus dem Konto gelesen).
    ``role_requires_mfa``: in derselben Anfrage aus den Rollenzeilen ermittelt
    (security.build_current_user); ohne Angabe hier abgefragt."""
    from app.core.tenant_mfa import tenant_requires_mfa
    from app.models import AppUser

    if tenant_id is None:
        user = db.get(AppUser, user_id)
        tenant_id = user.tenant_id if user is not None else None
    if tenant_requires_mfa(db, tenant_id):
        return True
    if role_requires_mfa if role_requires_mfa is not None else _role_requires_mfa(db, user_id):
        return True
    # Passkey-Pflicht (1.13, app/core/passkey_policy.py) schliesst die MFA-Pflicht ein
    from app.core.passkey_policy import account_requires_passkey

    if account_requires_passkey(db, user_id, tenant_id=tenant_id, role_requires_passkey=role_requires_passkey, permissions=permissions):
        return True
    if permissions is None:
        # Spät importiert: app.core.security importiert dieses Modul.
        from app.core.security import load_role_permissions

        permissions, _role_ids = load_role_permissions(db, user_id)
    return requires_mfa(permissions)


MFA_GRACE = timedelta(days=3)


def channel_blocked(db: Session, user, account) -> bool:
    """Kalender-Abo und CalDAV-Gerätepasswort (1.15, F-348, Entscheid E7 a): Kanäle ohne Sitzung
    liefern nichts mehr, sobald das Konto ohne zweiten Faktor nach Ablauf der Frist dasteht bzw. als
    Pflicht-Konto keinen nutzbaren Passkey hat - sonst bliebe dort lesbar, was die App sperrt.
    Nur lesend (Security-Review P3, M1): ein Abruf per Token startet keine Frist. Eine noch nie
    begonnene Frist gilt wie beim Login als laufend. ``user``: CurrentUser, ``account``: AppUser."""
    from app.core import passkey_policy
    from app.models import UserMfaFactor

    has_factor = db.scalar(select(exists().where(UserMfaFactor.user_id == account.id, UserMfaFactor.locked_at.is_(None))))
    if not has_factor and account_requires_mfa(
        db, account.id, permissions=user.permissions, tenant_id=user.current_tenant_id,
        role_requires_mfa=user.role_requires_mfa, role_requires_passkey=user.role_requires_passkey,
    ):
        if requires_mfa(user.permissions) or account.first_login_at is None or account.mfa_reset_pending_since is not None:
            return True
        if account.mfa_grace_until is not None and account.mfa_grace_until <= datetime.now(UTC):
            return True
    return passkey_policy.setup_due_read_only(
        db, account, permissions=user.permissions, role_requires_passkey=user.role_requires_passkey,
    )


def _role_requires_mfa(db: Session, user_id: int) -> bool:
    from app.models import TenantRole, UserRole

    return bool(db.scalar(select(exists().where(
        UserRole.user_id == user_id, UserRole.role_id == TenantRole.id, _role_mfa_condition(TenantRole),
    ))))


def _load_permissions(db: Session, user_id: int, permissions: Iterable[str] | None) -> Iterable[str]:
    if permissions is not None:
        return permissions
    from app.core.security import load_role_permissions

    loaded, _role_ids = load_role_permissions(db, user_id)
    return loaded


def mfa_grace_until(
    db: Session,
    user_id: int,
    *,
    permissions: Iterable[str] | None = None,
    tenant_id: int | None = None,
    now: datetime | None = None,
) -> datetime | None:
    """Laufende Frist, in der ein Konto ohne Faktor trotz MFA-Pflicht angemeldet bleiben darf -
    sonst None (keine Pflicht, Pflicht wegen Administrationsrechten, neues Konto oder Frist um).

    Die Frist beginnt beim ersten Erkennen der Pflicht und wird gespeichert (app_user.mfa_grace_until),
    damit sie nicht bei jedem Request neu läuft."""
    from app.models import AppUser

    if not account_requires_mfa(db, user_id, permissions=permissions, tenant_id=tenant_id):
        return None
    if requires_mfa(_load_permissions(db, user_id, permissions)):
        return None  # Administrationsrechte: sofort, ohne Frist
    from app.core.passkey_policy import rule_requires_passkey

    if rule_requires_passkey(db, user_id, permissions=permissions):
        return None  # Regel 1.15 (Rolle mit MFA-Schalter = Passkey-Pflicht): sofort, ohne Frist
    user = db.get(AppUser, user_id)
    if user is None or user.first_login_at is None:
        return None  # neues Konto: MFA beim ersten Login
    if user.mfa_reset_pending_since is not None:
        return None  # Faktor zurückgesetzt: sofort einrichten, keine neue Frist (auch nach Wegfall der Pflicht)
    now = now or datetime.now(UTC)
    if user.mfa_grace_until is None:
        deadline = now + MFA_GRACE
        db.execute(update(AppUser).where(AppUser.id == user_id, AppUser.mfa_grace_until.is_(None)).values(mfa_grace_until=deadline))
        db.commit()
        db.refresh(user)
    return user.mfa_grace_until if user.mfa_grace_until and user.mfa_grace_until > now else None


def forget_ended_grace(db: Session, tenant_id: int, *, user_id: int | None = None) -> None:
    """Die Pflicht ist für Konten dieses Mandanten gerade entfallen (Organisation schaltet MFA ab,
    eine Rolle verlangt es nicht mehr, Rolle entzogen): ihre gespeicherte Frist ist damit erledigt.

    Ohne das bliebe ``app_user.mfa_grace_until`` stehen und gälte beim nächsten Einschalten als
    längst abgelaufen - sofortige Sperre statt wieder 3 Tage (Entscheid 18.11.2026: «neu Pflicht»).
    Gelöscht wird nur, wo jetzt weder die Organisation noch eine Rolle des Kontos MFA verlangt und
    kein Faktor besteht: wer weiterhin unter die Pflicht fällt, behält seine laufende bzw.
    abgelaufene Frist (kein Verlängern durch Aus- und Einschalten). Administrationsrechte kennen
    ohnehin keine Frist. Ohne Commit; ``user_id`` beschränkt auf ein Konto."""
    from app.models import AppUser, Tenant, TenantRole, UserMfaFactor, UserRole

    db.flush()
    conditions = [
        AppUser.tenant_id == tenant_id,
        AppUser.mfa_grace_until.is_not(None),
        ~exists().where(Tenant.id == tenant_id, (Tenant.require_mfa.is_(True)) | (Tenant.require_passkey.is_(True))),
        ~exists().where(UserMfaFactor.user_id == AppUser.id),
        ~exists().where(UserRole.user_id == AppUser.id, UserRole.role_id == TenantRole.id,
                        _role_mfa_condition(TenantRole) | (TenantRole.require_passkey.is_(True))),
    ]
    if user_id is not None:
        conditions.append(AppUser.id == user_id)
    # fetch: bereits geladene Konten dieser Session sehen den neuen Stand (mfa_grace_until liest per db.get)
    db.execute(update(AppUser).where(*conditions).values(mfa_grace_until=None).execution_options(synchronize_session="fetch"))
