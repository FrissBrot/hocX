"""Bestätigung der Organisation durch hocX («Verifizierte Organisation» auf der Prüfseite).

Ablauf: Ein Mandanten-Admin beantragt die Verifizierung (identity_verification_request, höchstens
ein offener Antrag je Mandant). Ein Plattform-Admin bestätigt (setzt tenant.identity_verified_*)
oder lehnt mit Begründung ab und kann eine bestehende Bestätigung entziehen. Bestätigt wird der
Name zum Antragszeitpunkt. Seit 1.12 ist ein verifizierter Name gesperrt: der Mandant kann ihn
nicht mehr ändern (409 ``tenant_name_verified``, auch über den Einrichtungs-Assistenten, der
dieselbe Route nutzt); ändern kann ihn nur der Support im Adminportal (Bestätigung bleibt, Audit
``admin.tenant_renamed``). Eine Umbenennung zieht einen offenen Antrag zurück (der Antrag nennt
den alten Namen). Logo-Änderungen werden nur protokolliert.

Das Abzeichen erscheint auf der Prüfseite nur, wenn der Mandant zusätzlich die Anzeige von Name
und Logo freigegeben hat - diese Logik steckt in der View document_verification_public
(Migration 0117), nicht hier.
"""
from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import CurrentUser
from app.models import IdentityVerificationRequest, Tenant
from app.services.audit_service import AuditService

audit = AuditService()

REVOKED_NAME_CHANGED = "name_changed"
REVOKED_BY_ADMIN = "admin"


class VerificationStateError(ValueError):
    """Kuratierter Zustandsfehler (z. B. schon verifiziert, kein offener Antrag)."""


def pending_request(db: Session, tenant_id: int) -> IdentityVerificationRequest | None:
    return db.scalar(
        select(IdentityVerificationRequest).where(
            IdentityVerificationRequest.tenant_id == tenant_id, IdentityVerificationRequest.status == "pending"
        )
    )


def latest_request(db: Session, tenant_id: int) -> IdentityVerificationRequest | None:
    return db.scalar(
        select(IdentityVerificationRequest)
        .where(IdentityVerificationRequest.tenant_id == tenant_id)
        .order_by(IdentityVerificationRequest.requested_at.desc(), IdentityVerificationRequest.id.desc())
        .limit(1)
    )


def request_verification(db: Session, tenant: Tenant, *, actor: CurrentUser, message: str | None) -> IdentityVerificationRequest:
    # Mandant sperren und neu lesen wie bei Bestätigung und Umbenennung: ohne Sperre scheiterte
    # ein gleichzeitiger zweiter Antrag am Unique-Index (500 statt «bereits offen»), und ein Antrag
    # während einer direkten Bestätigung blieb an der bereits bestätigten Organisation offen.
    _lock_for_decision(db, tenant)
    if tenant.identity_verified_at is not None:
        raise VerificationStateError("apiError.verificationAlreadyVerified")
    if pending_request(db, tenant.id) is not None:
        raise VerificationStateError("apiError.verificationAlreadyPending")
    row = IdentityVerificationRequest(
        tenant_id=tenant.id,
        tenant_name=tenant.name,
        message=(message or "").strip()[:2000] or None,
        requested_by=actor.user_id,
    )
    db.add(row)
    db.flush()
    audit.log(db, action="identity_verification.requested", actor=actor, tenant_id=tenant.id, entity_type="identity_verification_request", entity_id=row.id)
    return row


def withdraw_request(db: Session, tenant: Tenant, *, actor: CurrentUser) -> None:
    # Sperre wie Bestätigen/Ablehnen: sonst konnte ein gleichzeitig bestätigter Antrag danach als
    # «zurückgezogen» überschrieben werden, obwohl die Organisation bestätigt ist.
    _lock_for_decision(db, tenant)
    row = pending_request(db, tenant.id)
    if row is None:
        raise VerificationStateError("apiError.verificationNoPending")
    row.status = "withdrawn"
    row.decided_at = datetime.now(UTC)
    audit.log(db, action="identity_verification.withdrawn", actor=actor, tenant_id=tenant.id, entity_type="identity_verification_request", entity_id=row.id)


def _lock_for_decision(db: Session, tenant: Tenant) -> None:
    """Mandant sperren und neu lesen (gleiche Reihenfolge wie handle_rename: erst Mandant, dann
    Antrag). Eine gleichzeitige Umbenennung ist danach entweder festgeschrieben und sichtbar
    (Antrag zurückgezogen, neuer Name) oder wartet auf diese Entscheidung und hebt sie danach auf.
    FOR NO KEY UPDATE: blockiert keine Einfügungen anderer Tabellen mit Verweis auf den Mandanten."""
    db.flush()
    db.refresh(tenant, with_for_update={"key_share": True})


def approve(
    db: Session, tenant: Tenant, *, admin_id: int, admin_email: str, note: str | None, expected_name: str | None = None, commit: bool = True,
) -> None:
    """Bestätigt die Organisation. Mit offenem Antrag wird dieser abgeschlossen; ohne Antrag
    kann ein Plattform-Admin auch direkt bestätigen (z. B. nach telefonischer Prüfung).
    ``expected_name``: der Name, den der Plattform-Admin geprüft hat (aus seiner Ansicht) - hat
    der Verein inzwischen umbenannt, wird abgelehnt statt den neuen Namen zu bestätigen.
    ``commit=False``: Teil einer grösseren Transaktion (Genehmigung eines Nonprofit-Antrags,
    nonprofit_service.approve), der Aufrufer committet einmal für alles."""
    _lock_for_decision(db, tenant)
    if expected_name is not None and expected_name != tenant.name:
        raise VerificationStateError("apiError.verificationNameChanged")
    now = datetime.now(UTC)
    row = pending_request(db, tenant.id)
    if row is not None:
        if row.tenant_name != tenant.name:
            # Sollte nie vorkommen (Umbenennung zieht den Antrag zurück) - lieber ablehnen als
            # einen anderen Namen bestätigen.
            raise VerificationStateError("apiError.verificationNameChanged")
        row.status = "approved"
        row.decided_at = now
        row.decided_by_admin_id = admin_id
        row.decision_note = (note or "").strip()[:2000] or None
    tenant.identity_verified_at = now
    tenant.identity_verified_by_admin_id = admin_id
    tenant.identity_verification_note = (note or "").strip()[:2000] or None
    tenant.identity_verification_revoked_at = None
    tenant.identity_verification_revoked_reason = None
    db.add(tenant)
    audit.log(
        db, action="admin.identity_verification_approved", actor_email=admin_email, entity_type="tenant", entity_id=tenant.id,
        details={"name": tenant.name}, commit=commit,
    )


def reject(db: Session, tenant: Tenant, *, admin_id: int, admin_email: str, note: str) -> None:
    _lock_for_decision(db, tenant)
    row = pending_request(db, tenant.id)
    if row is None:
        raise VerificationStateError("apiError.verificationNoPending")
    if not (note or "").strip():
        raise VerificationStateError("apiError.verificationReasonRequired")
    row.status = "rejected"
    row.decided_at = datetime.now(UTC)
    row.decided_by_admin_id = admin_id
    row.decision_note = note.strip()[:2000]
    audit.log(db, action="admin.identity_verification_rejected", actor_email=admin_email, entity_type="tenant", entity_id=tenant.id)


def revoke(db: Session, tenant: Tenant, *, admin_email: str | None, reason: str, note: str | None = None, actor_email: str | None = None) -> bool:
    """Hebt eine bestehende Bestätigung auf. False, wenn der Mandant nicht verifiziert war. Sperrt
    den Mandanten wie die Bestätigung (gleichzeitiger Wechsel auf einen Nonprofit-Plan wartet) und
    entzieht eine Nonprofit-Zulassung mit. Ohne Commit (der Aufrufer schreibt fest)."""
    _lock_for_decision(db, tenant)
    if tenant.identity_verified_at is None:
        return False
    tenant.identity_verified_at = None
    tenant.identity_verified_by_admin_id = None
    tenant.identity_verification_note = (note or "").strip()[:2000] or None
    tenant.identity_verification_revoked_at = datetime.now(UTC)
    tenant.identity_verification_revoked_reason = reason
    db.add(tenant)
    # hocX Nonprofit (Entscheid 4.12.2026): ohne Verifizierung keine Nonprofit-Zulassung - in
    # derselben Transaktion entziehen (Audit admin.nonprofit_revoked, Grund verification_revoked).
    # Eine spätere Verifizierung stellt sie nicht wieder her (neuer Antrag nötig).
    from app.services import nonprofit_service

    nonprofit_revoked = nonprofit_service.revoke_with_verification(db, tenant, actor_email=actor_email or admin_email)
    details = {"nonprofit_revoked": True} if nonprofit_revoked else None
    # Ohne Commit: der Aufrufer schreibt Verifizierung, Zulassung und beide Audit-Einträge gemeinsam fest
    if reason == REVOKED_BY_ADMIN:
        audit.log(
            db, action="admin.identity_verification_revoked", actor_email=admin_email, entity_type="tenant", entity_id=tenant.id,
            details=details, commit=False,
        )
    else:
        audit.log(
            db, action="identity_verification.revoked", actor_email=actor_email or admin_email, tenant_id=tenant.id,
            details={"reason": reason, **(details or {})}, commit=False,
        )
    return True


NAME_LOCKED_CODE = "tenant_name_verified"


class TenantNameLockedError(ValueError):
    """Der Name ist durch hocX verifiziert und kann nur über den Support geändert werden."""

    code = NAME_LOCKED_CODE


def name_locked(tenant: Tenant) -> bool:
    return tenant.identity_verified_at is not None


def _withdraw_pending_after_rename(db: Session, tenant: Tenant) -> None:
    row = pending_request(db, tenant.id)
    if row is not None:
        row.status = "withdrawn"
        row.decided_at = datetime.now(UTC)
        row.decision_note = REVOKED_NAME_CHANGED


def rename_by_tenant(db: Session, tenant: Tenant, new_name: str, *, actor: CurrentUser) -> None:
    """Namensänderung durch den Mandanten (Einstellungen, Einrichtungs-Assistent). Sperrt die
    Mandantenzeile und liest den Bestätigungsstand neu: Aufrufer laden den Mandanten oft lange
    vorher (Logo-Upload mit Virenscan), eine in diesem Fenster festgeschriebene Bestätigung sähe
    der veraltete Stand nicht. Verifiziert -> TenantNameLockedError, sonst umbenennen und einen
    offenen Antrag (alter Name) zurückziehen. Ohne Commit (der Aufrufer schreibt fest)."""
    _lock_for_decision(db, tenant)
    if name_locked(tenant):
        raise TenantNameLockedError(NAME_LOCKED_CODE)
    old_name = tenant.name
    if new_name == old_name:
        return
    tenant.name = new_name
    _withdraw_pending_after_rename(db, tenant)
    audit.log(
        db, action="tenant.renamed", actor=actor, tenant_id=tenant.id, entity_type="tenant", entity_id=tenant.id,
        details={"old_name": old_name, "new_name": new_name}, commit=False,
    )


_NOTE_MAX = 2000
_NOTE_TZ = ZoneInfo("Europe/Zurich")


def _note_with_rename(note: str | None, old_name: str, now: datetime | None = None) -> str:
    """Hängt «umbenannt von <alt> am <TT.MM.JJJJ>» an die Verifizierungsnotiz an (max. 2000 Zeichen,
    gleiche Grenze wie beim Bestätigen; bei Überlänge fallen die ältesten Zeichen der Notiz weg,
    der neue Vermerk bleibt immer vollständig)."""
    day = (now or datetime.now(UTC)).astimezone(_NOTE_TZ).strftime("%d.%m.%Y")
    line = f"umbenannt von {old_name} am {day}"[:_NOTE_MAX]
    base = (note or "").strip()
    if not base:
        return line
    room = _NOTE_MAX - len(line) - 1
    if room <= 0:
        return line
    return f"{base[-room:]}\n{line}"


def rename_by_admin(db: Session, tenant: Tenant, new_name: str, *, admin_email: str | None) -> None:
    """Namensänderung durch den Support (Plattform-Admin, Adminportal): auch bei verifiziertem
    Namen erlaubt, die Bestätigung bleibt bestehen (der Support hat den neuen Namen geprüft).
    Ein offener Antrag nennt den alten Namen und wird zurückgezogen. Immer im Audit-Log, mit
    altem/neuem Namen und ob die Organisation verifiziert ist. Bei einer verifizierten Organisation
    hängt sie zusätzlich «umbenannt von <alt> am <Datum>» an die Verifizierungsnotiz an, damit die
    Prüfung im Adminportal den bestätigten Namen nachvollziehen kann. Ohne Commit."""
    _lock_for_decision(db, tenant)
    old_name = tenant.name
    if new_name == old_name:
        return
    tenant.name = new_name
    if name_locked(tenant):
        tenant.identity_verification_note = _note_with_rename(tenant.identity_verification_note, old_name)
    _withdraw_pending_after_rename(db, tenant)
    audit.log(
        db, action="admin.tenant_renamed", actor_email=admin_email, tenant_id=tenant.id, entity_type="tenant", entity_id=tenant.id,
        details={"old_name": old_name, "new_name": new_name, "identity_verified": name_locked(tenant)}, commit=False,
    )
