"""Notweg der Passkey-Pflicht (1.15, Paket P3; Entscheid 10.12.2026).

Reihenfolge bei Geräteverlust: eigener zweiter Passkey → zweiter Admin → hocX-Support.

Gemeinsam für beide Rücksetz-Wege, sobald ein Pflicht-Konto (``passkey_policy``) danach keinen
nutzbaren Passkey mehr hat:
1. Einmaliger Einrichtungslink an die hinterlegte Login-Adresse (``account_token`` Zweck
   ``passkey_reset``, 24 h). Der neue Passkey entsteht nur mit Link UND Passwort (Login), nicht mehr
   mit dem Passwort allein (``require_link``/``consume_link``, ``mfa_service``).
2. Hinweis an alle anderen Personen mit Rechteverwaltung der Organisation (``notify_admins``).
3. Nach der Neueinrichtung sind heikle Aktionen 48 h gesperrt (``sensitive_locked_until``, wie nach
   «Passwort vergessen»).
4. Kein Rücksetzen, solange eine Änderung der Login-Adresse läuft (``ensure_no_email_change``).

hocX-Support (Plattform-Admin): nur, wenn die Organisation keine weitere Person mit Rechteverwaltung
hat; Grund und Prüfvermerk sind Pflicht (Audit); ausgeführt wird erst nach 24 h durch den Job
``mfa_support_reset``. Bis dahin können die Person selbst und jede Person mit Rechteverwaltung
abbrechen. Keine Wiederherstellungscodes.
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import exists, or_, select, update
from sqlalchemy.orm import Session

from app.core import passkey_policy
from app.models import AccountToken, AppUser, TenantRole, TenantRolePermission, UserMfaFactor, UserRole

logger = logging.getLogger(__name__)

PURPOSE = "passkey_reset"
SUPPORT_RESET_DELAY = timedelta(hours=24)
NOTICE_KIND = "security.passkey_reset_notice"


def _now() -> datetime:
    return datetime.now(UTC)


# ── Personen mit Rechteverwaltung ───────────────────────────────────────


def capable_admin_ids(db: Session, tenant_id: int) -> set[int]:
    """Aktive, nicht ausgetretene Konten mit Login und access.manage (Standardrolle admin oder eigene Rolle mit dem Recht),
    wie ``role_service.count_capable_admins``."""
    from app.core.permissions import ADMIN_ROLE_KEY, P
    from app.services.todo_fine_service import today

    grants = or_(
        TenantRole.system_key == ADMIN_ROLE_KEY,
        exists().where(TenantRolePermission.role_id == TenantRole.id, TenantRolePermission.permission_key == P.ACCESS_MANAGE.value),
    )
    return set(db.scalars(
        select(AppUser.id).join(UserRole, UserRole.user_id == AppUser.id).join(TenantRole, TenantRole.id == UserRole.role_id).where(
            AppUser.tenant_id == tenant_id, AppUser.is_active.is_(True), AppUser.login_enabled.is_(True), grants,
            # Ausgetretene können sich nie anmelden (AppUser.has_left) - wie count_capable_admins
            or_(AppUser.left_at.is_(None), AppUser.left_at >= today()),
        ).distinct()
    ))


def notify_admins(db: Session, user: AppUser, variant: str, *, actor_name: str, exclude: set[int] | None = None) -> None:
    """Hinweis an die anderen Admins (ohne Commit). ``variant``: reset, support_scheduled,
    support_cancelled, support_done (Texte in render.SECURITY_KEYS)."""
    from app.notifications import publish

    recipients = capable_admin_ids(db, user.tenant_id) - {user.id} - (exclude or set())
    if not recipients:
        return
    publish(
        db, kind=NOTICE_KIND, tenant_id=user.tenant_id, recipient_ids=sorted(recipients),
        payload={"at": _now().isoformat(), "variant": variant, "person": user.display_name, "actor": actor_name},
    )


# ── Einrichtungslink ────────────────────────────────────────────────────


def ensure_no_email_change(db: Session, user: AppUser) -> None:
    """Kein Rücksetzen, solange eine neue Login-Adresse beantragt ist: sonst ginge der Link womöglich
    an eine Adresse, die gerade jemand anderes eingetragen hat."""
    from app.notifications import account

    if account.pending_email_change(db, user.id) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "mfa_reset_email_change_pending", "message": "Für dieses Konto läuft eine Änderung der Login-Adresse"},
        )


def begin_after_reset(db: Session, user: AppUser, *, actor_user_id: int | None, actor_name: str, variant: str = "reset") -> bool:
    """Nach dem Entfernen von Faktoren (ohne Commit): hat ein Pflicht-Konto keinen nutzbaren Passkey
    mehr, Einrichtungslink ausstellen und die anderen Admins informieren. True, wenn ausgestellt."""
    from app.notifications import account

    if not passkey_policy.account_requires_passkey(db, user.id, tenant_id=user.tenant_id) or passkey_policy.has_passkey(db, user.id):
        return False
    account._issue(db, user, PURPOSE, created_by_user_id=actor_user_id)
    notify_admins(db, user, variant, actor_name=actor_name, exclude={actor_user_id} if actor_user_id else None)
    return True


def open_link(db: Session, user_id: int) -> AccountToken | None:
    """Offener (nicht benutzter, nicht widerrufener) Einrichtungslink - auch abgelaufen."""
    return db.scalar(
        select(AccountToken).where(
            AccountToken.user_id == user_id, AccountToken.purpose == PURPOSE,
            AccountToken.used_at.is_(None), AccountToken.revoked_at.is_(None),
        ).order_by(AccountToken.id.desc()).limit(1)
    )


def link_required(db: Session, user: AppUser) -> bool:
    """Ob die Passkey-Einrichtung den Einrichtungslink verlangt - aus dem Zustand des Kontos, nie aus
    dem Vorhandensein eines Links (Security-Review P3, H1): ein widerrufener Link (neues Passwort,
    neue Adresse, Deaktivierung) darf nicht zurück zu «Passwort genügt» führen. Pflicht-Konto ohne
    nutzbaren Passkey, dessen Faktoren zurückgesetzt wurden (``mfa_reset_pending_since``)."""
    return (
        user.mfa_reset_pending_since is not None
        and passkey_policy.account_requires_passkey(db, user.id, tenant_id=user.tenant_id)
        and not passkey_policy.has_passkey(db, user.id)
    )


def require_link(db: Session, user: AppUser, token: str | None) -> int | None:
    """Passkey-Einrichtung im Login: verlangt das Konto den Einrichtungslink (``link_required``),
    gilt sie nur mit dem offenen Link aus der Mail. Liefert die ID des Links (für ``consume_link``)
    bzw. None, wenn kein Link verlangt ist. Ohne offenen Link (abgelaufen/widerrufen) muss eine Person
    mit Rechteverwaltung einen neuen senden. Keine Auskunft, ob ein Token zu einem anderen Konto gehört."""
    from app.notifications import account

    if not link_required(db, user):
        return None
    row = open_link(db, user.id)
    if not token or row is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "passkey_reset_link_required", "message": "Bitte zuerst den Link aus der E-Mail öffnen"},
        )
    if (
        len(token) > 200 or row.token_hash is None or row.token_hash != account.hash_token(token)
        or row.expires_at is None or row.expires_at <= _now()
        or (row.sent_to and row.sent_to != (user.email or "").strip().lower())
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "passkey_reset_link_invalid", "message": "Der Link ist ungültig oder abgelaufen"},
        )
    return row.id


def consume_link(db: Session, user: AppUser, link_id: int) -> None:
    """Link atomar verbrauchen (ohne Commit) und die Sperrfrist für heikle Aktionen setzen. Ein
    zweiter, gleichzeitiger Abschluss scheitert."""
    from app.core.config import settings

    now = _now()
    db.flush()
    claimed = db.execute(
        update(AccountToken)
        .where(
            AccountToken.id == link_id, AccountToken.user_id == user.id, AccountToken.used_at.is_(None), AccountToken.revoked_at.is_(None),
            AccountToken.purpose == PURPOSE, AccountToken.expires_at > now,
        )
        .values(used_at=now)
        .execution_options(synchronize_session=False)
    ).rowcount
    if not claimed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "passkey_reset_link_invalid", "message": "Der Link ist ungültig oder abgelaufen"},
        )
    hours = settings.auth_reset_cooldown_hours
    if hours > 0:
        user.sensitive_locked_until = max(user.sensitive_locked_until or now, now + timedelta(hours=hours))


def resend_link(db: Session, actor, user: AppUser) -> None:
    """Neuer Einrichtungslink durch eine Person mit Rechteverwaltung (z. B. abgelaufen). Nur für ein
    Pflicht-Konto ohne nutzbaren Passkey, dessen Faktoren zurückgesetzt wurden. Ohne Commit."""
    from app.notifications import account

    if (
        user.mfa_reset_pending_since is None or passkey_policy.has_passkey(db, user.id)
        or not passkey_policy.account_requires_passkey(db, user.id, tenant_id=user.tenant_id)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "passkey_reset_not_pending", "message": "Für dieses Konto steht keine Neueinrichtung an"},
        )
    ensure_no_email_change(db, user)
    from app.core.rate_limit import enforce_rate_limit

    # Je Konto begrenzt: jeder Aufruf sendet eine Mail und macht den vorigen Link ungültig
    enforce_rate_limit(f"passkey-reset-resend:{user.id}", limit=5, period_seconds=60 * 60)
    account._issue(db, user, PURPOSE, created_by_user_id=actor.user_id)


# ── hocX-Support mit Wartefrist ─────────────────────────────────────────


def schedule_support_reset(db: Session, user: AppUser, *, admin_id: int, admin_name: str, reason: str, note: str) -> datetime:
    """Rücksetzung durch den Support planen (ohne Commit). Nur, wenn die Organisation keine weitere
    Person mit Rechteverwaltung hat (sonst setzt diese zurück, Entscheid F5 d)."""
    reason, note = (reason or "").strip(), (note or "").strip()
    if len(reason) < 10 or len(note) < 10:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"code": "support_reset_reason_required", "message": "Grund und Prüfvermerk sind Pflicht"},
        )
    if capable_admin_ids(db, user.tenant_id) - {user.id}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "mfa_reset_second_admin_available", "message": "Die Organisation hat eine weitere Person mit Admin-Rechten"},
        )
    ensure_no_email_change(db, user)
    due = _now() + SUPPORT_RESET_DELAY
    user.mfa_support_reset_due_at = due
    user.mfa_support_reset_by = admin_id
    user.mfa_support_reset_reason = reason[:1000]
    # An alle Admins (hier: die Person selbst, falls sie Admin ist) und an die Person selbst
    notify_admins(db, user, "support_scheduled", actor_name=admin_name)
    _notify_person(db, user, "support_scheduled", actor_name=admin_name)
    return due


def _notify_person(db: Session, user: AppUser, variant: str, *, actor_name: str) -> None:
    from app.notifications import publish

    if not user.login_enabled:
        return
    publish(
        db, kind=NOTICE_KIND, tenant_id=user.tenant_id, recipient_ids=[user.id],
        payload={"at": _now().isoformat(), "variant": variant, "person": user.display_name, "actor": actor_name},
    )


def cancel_support_reset(db: Session, user: AppUser, *, actor_name: str) -> bool:
    """Geplante Rücksetzung abbrechen (ohne Commit). False, wenn keine geplant war."""
    if user.mfa_support_reset_due_at is None:
        return False
    user.mfa_support_reset_due_at = None
    user.mfa_support_reset_by = None
    user.mfa_support_reset_reason = None
    notify_admins(db, user, "support_cancelled", actor_name=actor_name)
    _notify_person(db, user, "support_cancelled", actor_name=actor_name)
    return True


def _still_allowed(db: Session, user: AppUser) -> bool:
    """Bedingungen der Planung bei der Ausführung erneut prüfen (Security-Review P3, M2): Konto
    aktiv mit Login, weiterhin Passkey-Pflicht, keine weitere Person mit Rechteverwaltung, keine
    laufende Änderung der Login-Adresse."""
    from app.notifications import account

    return (
        user.is_active and user.login_enabled and not user.has_left
        and passkey_policy.account_requires_passkey(db, user.id, tenant_id=user.tenant_id)
        and not (capable_admin_ids(db, user.tenant_id) - {user.id})
        and account.pending_email_change(db, user.id) is None
    )


def _execute_support_reset(db: Session, user: AppUser) -> bool:
    """Eine fällige Rücksetzung ausführen bzw. verwerfen (ohne Commit). True, wenn ausgeführt."""
    from app.auth_security import sessions as session_register
    from app.notifications import account
    from app.services.audit_service import AuditService

    admin_id = user.mfa_support_reset_by
    reason = user.mfa_support_reset_reason
    user.mfa_support_reset_due_at = None
    user.mfa_support_reset_by = None
    user.mfa_support_reset_reason = None
    if not _still_allowed(db, user):
        notify_admins(db, user, "support_cancelled", actor_name="hocX-Support")
        _notify_person(db, user, "support_cancelled", actor_name="hocX-Support")
        AuditService().log(
            db, action="user.mfa_support_reset_dropped", tenant_id=user.tenant_id, entity_type="app_user", entity_id=user.id,
            details={"platform_admin_id": admin_id}, commit=False,
        )
        return False
    for factor in db.scalars(select(UserMfaFactor).where(UserMfaFactor.user_id == user.id)):
        db.delete(factor)
    db.flush()
    now = _now()
    user.session_revoke_at = now
    user.mfa_grace_until = now
    user.mfa_reset_pending_since = now
    session_register.revoke_all(db, user.id, reason="mfa_reset")
    account.notify_security(db, user, "security.mfa_removed", by_admin=True)
    if not begin_after_reset(db, user, actor_user_id=None, actor_name="hocX-Support", variant="support_done"):
        notify_admins(db, user, "support_done", actor_name="hocX-Support")
    AuditService().log(
        db, action="user.mfa_support_reset_done", tenant_id=user.tenant_id, entity_type="app_user", entity_id=user.id,
        details={"platform_admin_id": admin_id, "reason": reason}, commit=False,
    )
    return True


def run_due_support_resets(db: Session) -> dict[str, int]:
    """Job ``mfa_support_reset``: fällige Rücksetzungen ausführen - alle Faktoren entfernen, Sitzungen
    beenden, Einrichtungslink und Hinweise. Je Konto eine eigene Transaktion im Mandantenkontext; ein
    Fehler bei einem Konto landet im Fehlerprotokoll und hält die übrigen nicht auf."""
    from app.auth_security import events
    from app.core.error_log import record_system_error
    from app.core.tenant_scope import tenant_scope

    done = dropped = failed = 0
    due = db.execute(
        select(AppUser.id, AppUser.tenant_id).where(AppUser.mfa_support_reset_due_at.is_not(None), AppUser.mfa_support_reset_due_at <= _now())
        .order_by(AppUser.mfa_support_reset_due_at).limit(100)
    ).all()
    for user_id, tenant_id in due:
        try:
            with tenant_scope(db, tenant_id):
                user = db.scalar(select(AppUser).where(AppUser.id == user_id).with_for_update().execution_options(populate_existing=True))
                if user is None or user.mfa_support_reset_due_at is None or user.mfa_support_reset_due_at > _now():
                    db.rollback()
                    continue
                executed = _execute_support_reset(db, user)
                db.commit()
            if executed:
                events.record(event_type="mfa.remove", outcome="success", user_id=user_id, tenant_id=tenant_id,
                              details={"by_admin": True, "support": True})
                done += 1
            else:
                dropped += 1
        except Exception as exc:  # noqa: BLE001 - ein Konto darf den Lauf nicht blockieren
            db.rollback()
            record_system_error(db, exc=exc, tenant_id=tenant_id)
            failed += 1
    return {"done": done, "dropped": dropped, "failed": failed}
