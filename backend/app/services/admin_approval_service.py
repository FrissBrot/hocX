"""Vier-Augen-Prinzip für Plattform-Admins (hocX 1.20, RBAC Phase 1 Paket RB3, Register TM-05).

Ablauf (Entscheide R3-R5 vom 29.12.2026):

1. Ein Owner löst eine Aktion aus ``platform_admin_catalog.FOUR_EYES`` aus und bestätigt mit Passkey.
   ``enforce`` (aufgerufen von ``StepUpProof.verify`` nach der Passkey-Prüfung) legt einen **Antrag**
   an, gebunden an genau diese Anfrage (Methode, Pfad, Body-Hash), und antwortet 409
   ``admin_approval_required`` - die Aktion selbst läuft nicht.
2. Ein **anderer** Owner gibt im Panel frei (eigener Passkey, ``approve``) oder der Betreiber auf dem
   Server (``admin_cli approve <code>``, Entscheid R4: so genügt bei nur einem Owner ein gestohlener
   Browser-Zugang nicht). Ablehnen geht ebenso. Selbstfreigabe ist nie möglich (auch DB-CHECK).
3. Die antragstellende Person löst dieselbe Aktion innerhalb ``EXECUTE_WINDOW`` erneut aus (erneuter
   Passkey); ``enforce`` findet die Freigabe zur selben Bindung, setzt sie auf ``executed`` und lässt
   die Anfrage durch. Eine Freigabe gilt für genau einen Versuch.
4. Anträge verfallen nach ``REQUEST_TTL`` (Job ``admin_approval_expiry``); freigegebene, nicht
   ausgeführte nach Ablauf des Fensters.

Antrag, Freigabe, Ablehnung, Rückzug, Ablauf und Ausführung stehen im Audit-Log
(``admin.approval_*``); Antrag und Entscheid lösen den Admin-Alarm aus. Es werden nie Bodies
gespeichert (nur der Hash in ``binding``): Passwörter oder Export-Passphrasen bleiben beim Browser.
"""
from __future__ import annotations

import json
import secrets
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from app.core.platform_admin_catalog import FOUR_EYES, FOUR_EYES_CONDITIONAL, FOUR_EYES_GROUPS, OWNER
from app.models import PlatformAdmin, PlatformAdminApproval
from app.services.audit_service import AuditService

REQUEST_TTL = timedelta(hours=24)
EXECUTE_WINDOW = timedelta(minutes=60)
# Gegen Fluten von Alarmen: offene Anträge je Konto
MAX_OPEN_PER_ADMIN = 10
REQUESTS_PER_HOUR = 20
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
CODE_LENGTH = 8
OPEN = ("pending", "approved")

_audit = AuditService()


class ApprovalError(ValueError):
    """Erwarteter Fehler (Zustand, Selbstfreigabe); ``code`` für Panel und Konsole."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _now() -> datetime:
    return datetime.now(UTC)


def new_code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))


def normalize_code(value: str) -> str:
    return "".join(ch for ch in (value or "").upper() if ch.isalnum())


def _reactivates_owner(db: Session | None, binding: str | None) -> bool:
    """PATCH /admins/{id} mit is_active=true auf ein deaktiviertes Owner-Konto (Security-Review RB3)."""
    if db is None or not binding:
        return True  # ohne Zustand vorsichtshalber Vier-Augen
    import uuid as _uuid

    from app.core import platform_authz

    path = binding.split(" ", 2)[1] if binding.count(" ") >= 2 else ""
    try:
        admin_public_id = _uuid.UUID(path.rstrip("/").rsplit("/", 1)[-1])
    except ValueError:
        return True
    target = db.scalar(select(PlatformAdmin).where(PlatformAdmin.public_id == admin_public_id))
    if target is None:
        return False
    return not target.is_active and platform_authz.OWNER in platform_authz.load_roles(db, target.id)


def group_for(route_key: str, body: bytes, *, db: Session | None = None, binding: str | None = None) -> str | None:
    """Vier-Augen-Gruppe dieser Anfrage oder None. Bedingte Routen nur mit bestimmten Feldern:
    PATCH /admins verlangt die zweite Bestätigung für ein neues Passwort, die Rolle Owner oder das
    Wiederaktivieren eines Owner-Kontos. Ein unlesbarer Body gilt vorsichtshalber als Vier-Augen-pflichtig."""
    group = FOUR_EYES.get(route_key)
    if group is None or route_key not in FOUR_EYES_CONDITIONAL:
        return group
    try:
        data = json.loads(body or b"{}")
    except (ValueError, UnicodeDecodeError):
        return group
    if not isinstance(data, dict):
        return group
    from app.core import platform_authz

    role = data.get("role")
    try:
        becomes_owner = role is not None and platform_authz.normalize_role(str(role)) == OWNER
    except ValueError:
        becomes_owner = False
    if data.get("password") or becomes_owner:
        return group
    if data.get("is_active") is True and _reactivates_owner(db, binding):
        return group
    return None


# Schlüssel, deren Werte nie in einer Zusammenfassung stehen (nur «gesetzt»)
_SECRET_HINTS = ("password", "passphrase", "secret", "token", "key", "credential")
SUMMARY_MAX_FIELDS = 12
SUMMARY_MAX_TEXT = 120


def summarize(db: Session, *, binding: str, body: bytes) -> dict:
    """Geheimnisfreie Zusammenfassung für die zweite Person (Security-Review RB3): einfache Felder des
    Bodys (Geheimnisse nur als «gesetzt»), dazu die betroffene Organisation bzw. das Admin-Konto aus dem
    Pfad. Nie Passwörter, Passphrasen oder Tokens."""
    import uuid as _uuid

    from app.models import Tenant

    summary: dict = {"fields": {}}
    path = binding.split(" ", 2)[1] if binding.count(" ") >= 2 else ""
    parts = path.strip("/").split("/")
    for index, part in enumerate(parts[:-1]):
        try:
            value = _uuid.UUID(parts[index + 1])
        except ValueError:
            continue
        if part == "tenants":
            tenant = db.scalar(select(Tenant.name).where(Tenant.public_id == value))
            if tenant:
                summary["tenant"] = str(tenant)[:SUMMARY_MAX_TEXT]
        elif part == "admins":
            target = db.scalar(select(PlatformAdmin).where(PlatformAdmin.public_id == value))
            if target is not None:
                summary["admin"] = f"{target.display_name} <{target.email}>"[:SUMMARY_MAX_TEXT]
    try:
        data = json.loads(body or b"{}")
    except (ValueError, UnicodeDecodeError):
        data = None
    if isinstance(data, dict):
        for key, value in list(data.items())[:SUMMARY_MAX_FIELDS]:
            name = str(key)[:60]
            if any(hint in name.lower() for hint in _SECRET_HINTS):
                summary["fields"][name] = "•••" if value not in (None, "", False) else None
            elif isinstance(value, (bool, int, float)) or value is None:
                summary["fields"][name] = value
            elif isinstance(value, str):
                summary["fields"][name] = value[:SUMMARY_MAX_TEXT]
            elif isinstance(value, list):
                summary["fields"][name] = f"[{len(value)}]"
            else:
                summary["fields"][name] = "{…}"
    elif data is not None:
        summary["fields"]["body"] = type(data).__name__
    return summary


def safe_text(value: object) -> str:
    """Für Terminal und Anzeige: Steuer- und Richtungszeichen ersetzen (Security-Review RB3)."""
    import unicodedata

    return "".join("?" if unicodedata.category(ch) in ("Cc", "Cf") else ch for ch in str(value))


def _active_owner_count(db: Session, *, excluding: int | None = None) -> int:
    from app.core import platform_authz

    query = select(func.count()).select_from(PlatformAdmin).where(PlatformAdmin.is_active.is_(True), platform_authz.owner_condition())
    if excluding is not None:
        query = query.where(PlatformAdmin.id != excluding)
    return int(db.scalar(query) or 0)


def _detail(row: PlatformAdminApproval, *, second_owner: bool) -> dict:
    return {
        "code": "admin_approval_required",
        "message": "Diese Aktion braucht eine zweite Bestätigung",
        "approval": {
            "id": str(row.public_id), "code": row.code, "group": row.group_code, "status": row.status,
            "expires_at": row.expires_at.isoformat(),
            # Ohne zweiten aktiven Owner gibt nur der Betreiber auf dem Server frei (R4)
            "second_owner": second_owner,
        },
    }


def _actor(db: Session, admin_id: int):
    from app.core.admin_security import CurrentAdmin

    admin = db.get(PlatformAdmin, admin_id)
    if admin is None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin authentication required")
    return admin, CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name=admin.display_name,
                               role=admin.role, roles=(), permissions=frozenset())


def _alert(db: Session, action: str, row: PlatformAdminApproval, *, actor) -> None:
    from app.auth_security import admin_action_alert

    admin_action_alert.alert(db, action, actor=actor, approval=(row.code, row.group_code), sync=actor is None)


def enforce(db: Session, *, admin_id: int, route_key: str, binding: str, body: bytes) -> None:
    """Nach erfolgreicher Passkey-Bestätigung: Vier-Augen-Aktion nur mit gültiger Freigabe derselben
    Anfrage, sonst Antrag anlegen (bzw. den offenen zeigen) und 409. Ausserhalb der Liste: nichts."""
    group = group_for(route_key, body, db=db, binding=binding)
    if group is None:
        return
    now = _now()
    rows = db.scalars(
        select(PlatformAdminApproval)
        .where(PlatformAdminApproval.requested_by_admin_id == admin_id, PlatformAdminApproval.binding == binding,
               PlatformAdminApproval.status.in_(OPEN))
        .order_by(PlatformAdminApproval.id.desc())
        .with_for_update()
        .execution_options(populate_existing=True)
    ).all()
    admin, actor = _actor(db, admin_id)
    for row in rows:
        if row.status == "approved" and row.approved_until is not None and row.approved_until > now:
            row.status = "executed"
            row.executed_at = now
            _audit.log(db, action="admin.approval_executed", actor_email=admin.email, entity_type="platform_admin_approval",
                       entity_id=row.id, details={"code": row.code, "group": row.group_code, "route": row.route_key}, commit=False)
            # Eine Freigabe = ein Versuch: sofort festhalten, auch wenn die Aktion danach scheitert
            db.commit()
            return
    for row in rows:
        if row.status == "pending" and row.expires_at > now:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                                detail=_detail(row, second_owner=_active_owner_count(db, excluding=admin_id) > 0))
        _expire(db, row, now)
    open_count = db.scalar(
        select(func.count()).select_from(PlatformAdminApproval)
        .where(PlatformAdminApproval.requested_by_admin_id == admin_id, PlatformAdminApproval.status == "pending",
               PlatformAdminApproval.expires_at > now)
    )
    if int(open_count or 0) >= MAX_OPEN_PER_ADMIN:
        db.commit()
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail="Too many open approval requests")
    # Gegen Alarmfluten über Zurückziehen und neu Beantragen (Security-Review RB3)
    from app.core.rate_limit import enforce_rate_limit

    enforce_rate_limit(f"admin-approval-request:{admin_id}", limit=REQUESTS_PER_HOUR, period_seconds=3600, fail_open=True)
    row = PlatformAdminApproval(
        code=new_code(), group_code=group, route_key=route_key, binding=binding, requested_by_admin_id=admin_id,
        requested_at=now, expires_at=now + REQUEST_TTL, status="pending", summary=summarize(db, binding=binding, body=body),
    )
    db.add(row)
    db.flush()
    _audit.log(db, action="admin.approval_requested", actor_email=admin.email, entity_type="platform_admin_approval",
               entity_id=row.id, details={"code": row.code, "group": group, "route": route_key}, commit=False)
    db.commit()
    db.refresh(row)
    _alert(db, "approval_requested", row, actor=actor)
    from app.services.admin_overview_service import invalidate_nav_counts

    invalidate_nav_counts()
    raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=_detail(row, second_owner=_active_owner_count(db, excluding=admin_id) > 0))


def _expire(db: Session, row: PlatformAdminApproval, now: datetime) -> None:
    row.status = "expired"
    _audit.log(db, action="admin.approval_expired", actor_email=None, entity_type="platform_admin_approval", entity_id=row.id,
               details={"code": row.code, "group": row.group_code}, commit=False)


def _locked(db: Session, *, public_id=None, code: str | None = None) -> PlatformAdminApproval:
    query = select(PlatformAdminApproval).with_for_update().execution_options(populate_existing=True)
    if public_id is not None:
        query = query.where(PlatformAdminApproval.public_id == public_id)
    else:
        query = query.where(PlatformAdminApproval.code == normalize_code(code or ""))
    row = db.scalar(query)
    if row is None:
        raise ApprovalError("not_found", "Antrag nicht gefunden")
    return row


def _decide(db: Session, row: PlatformAdminApproval, *, approve: bool, decider_admin_id: int | None, via: str, note: str | None,
            actor_email: str) -> PlatformAdminApproval:
    now = _now()
    if row.status != "pending":
        raise ApprovalError("not_pending", "Der Antrag ist nicht mehr offen")
    if row.expires_at <= now:
        _expire(db, row, now)
        db.commit()
        raise ApprovalError("expired", "Der Antrag ist abgelaufen")
    if decider_admin_id is not None and decider_admin_id == row.requested_by_admin_id:
        raise ApprovalError("self", "Eigene Anträge gibt eine andere Person frei")
    row.status = "approved" if approve else "rejected"
    row.decided_by_admin_id = decider_admin_id
    row.decided_via = via
    row.decided_at = now
    row.note = (note or "").strip()[:500] or None
    if approve:
        row.approved_until = now + EXECUTE_WINDOW
    _audit.log(db, action="admin.approval_approved" if approve else "admin.approval_rejected", actor_email=actor_email,
               entity_type="platform_admin_approval", entity_id=row.id,
               details={"code": row.code, "group": row.group_code, "via": via, "requested_by_admin_id": row.requested_by_admin_id},
               commit=False)
    db.commit()
    db.refresh(row)
    from app.services.admin_overview_service import invalidate_nav_counts

    invalidate_nav_counts()
    return row


def decide_in_panel(db: Session, approval_public_id, *, admin_id: int, approve: bool, note: str | None = None) -> PlatformAdminApproval:
    """Freigabe/Ablehnung durch einen anderen Owner (Recht platform.approvals.decide; Freigabe mit Passkey)."""
    row = _locked(db, public_id=approval_public_id)
    admin, actor = _actor(db, admin_id)
    row = _decide(db, row, approve=approve, decider_admin_id=admin_id, via="panel", note=note, actor_email=admin.email)
    _alert(db, "approval_approved" if approve else "approval_rejected", row, actor=actor)
    return row


def decide_on_console(db: Session, code: str, *, approve: bool, note: str | None = None) -> PlatformAdminApproval:
    """``admin_cli approve|reject``: der Betreiber mit Server-Zugang (Entscheid R4), Akteur «cli»."""
    row = _locked(db, code=code)
    row = _decide(db, row, approve=approve, decider_admin_id=None, via="cli", note=note, actor_email="cli")
    _alert(db, "approval_approved" if approve else "approval_rejected", row, actor=None)
    return row


def cancel(db: Session, approval_public_id, *, admin_id: int) -> PlatformAdminApproval:
    """Eigenen offenen oder freigegebenen Antrag zurückziehen (erteilt nichts)."""
    row = _locked(db, public_id=approval_public_id)
    if row.requested_by_admin_id != admin_id:
        raise ApprovalError("not_own", "Nur eigene Anträge können zurückgezogen werden")
    if row.status not in OPEN:
        raise ApprovalError("not_pending", "Der Antrag ist nicht mehr offen")
    admin = db.get(PlatformAdmin, admin_id)
    row.status = "cancelled"
    _audit.log(db, action="admin.approval_cancelled", actor_email=admin.email if admin else None, entity_type="platform_admin_approval",
               entity_id=row.id, details={"code": row.code, "group": row.group_code}, commit=False)
    db.commit()
    db.refresh(row)
    from app.services.admin_overview_service import invalidate_nav_counts

    invalidate_nav_counts()
    return row


def expire_due(db: Session, *, now: datetime | None = None) -> int:
    """Job ``admin_approval_expiry``: offene Anträge nach 24 h, freigegebene nach dem Ausführungsfenster."""
    now = now or _now()
    rows = db.scalars(
        select(PlatformAdminApproval).where(
            ((PlatformAdminApproval.status == "pending") & (PlatformAdminApproval.expires_at <= now))
            | ((PlatformAdminApproval.status == "approved") & (PlatformAdminApproval.approved_until <= now))
        ).with_for_update(skip_locked=True)
    ).all()
    for row in rows:
        _expire(db, row, now)
    db.commit()
    return len(rows)


def open_count(db: Session) -> int:
    return int(db.scalar(select(func.count()).select_from(PlatformAdminApproval).where(
        PlatformAdminApproval.status == "pending", PlatformAdminApproval.expires_at > _now())) or 0)


def list_recent(db: Session, *, limit: int = 100) -> list[dict]:
    """Offene zuerst, dann die letzten entschiedenen (Anzeige; nie Bodies)."""
    admins = {row.id: row for row in db.scalars(select(PlatformAdmin))}
    rows = db.scalars(
        select(PlatformAdminApproval)
        .order_by((PlatformAdminApproval.status == "pending").desc(), PlatformAdminApproval.requested_at.desc())
        .limit(limit)
    ).all()
    second_owner = _active_owner_count(db) > 1

    def name(admin_id: int | None) -> str | None:
        admin = admins.get(admin_id) if admin_id is not None else None
        return admin.display_name if admin is not None else None

    def public(admin_id: int | None):
        admin = admins.get(admin_id) if admin_id is not None else None
        return admin.public_id if admin is not None else None

    method_path = [row.binding.split(" ", 2)[:2] for row in rows]
    return [
        {
            "id": row.public_id, "code": row.code, "group": row.group_code, "status": row.status,
            "method": mp[0] if len(mp) > 0 else "", "path": mp[1] if len(mp) > 1 else "",
            "requested_by": {"id": public(row.requested_by_admin_id), "name": name(row.requested_by_admin_id)},
            "requested_at": row.requested_at, "expires_at": row.expires_at,
            "decided_by": {"id": public(row.decided_by_admin_id), "name": name(row.decided_by_admin_id)} if row.decided_by_admin_id else None,
            "decided_via": row.decided_via, "decided_at": row.decided_at, "approved_until": row.approved_until,
            "executed_at": row.executed_at, "note": row.note, "second_owner": second_owner, "summary": row.summary or {},
        }
        for row, mp in zip(rows, method_path, strict=True)
    ]


def mark_all_open_expired_for(db: Session, admin_id: int) -> None:
    """Konto deaktiviert/herabgestuft: seine offenen Anträge enden (kein Ausführen mehr)."""
    db.execute(update(PlatformAdminApproval).where(
        PlatformAdminApproval.requested_by_admin_id == admin_id, PlatformAdminApproval.status.in_(OPEN)).values(status="expired"))
