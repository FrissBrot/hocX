"""Anfrage mit Entscheid (1.20 K12 FU2): ein gemeinsames Objekt für «jemand fragt an, eine andere Person entscheidet».

Bau-Prüfung ``release-1.20/fundament-BAU-PRUEFUNG.md`` §3, Entscheide Nutzer 28.12.2026 (E2, E6, E7, E14 je a):

* Fachmodule registrieren ihre **Art** (``ApprovalKind``): welches Recht entscheidet, welches Abo-Feature nötig ist,
  ob Zustimmen einen frischen zweiten Faktor braucht (Geld), und was beim Entscheid im Fachmodul passiert
  (``on_decided``, in derselben Transaktion). Das Fachmodul bleibt Eigentümer seiner Daten.
* Die Anfrage bindet an eine **Fassung** (``revision``) und den **Hash** des Gegenstands. Ändert die anfragende Person
  etwas, entsteht eine neue Fassung; ein Entscheid nennt die Fassung, die er gesehen hat (``expected_revision``), und
  der Hash wird vor dem Entscheid aus dem aktuellen Gegenstand neu berechnet (``current_hash``) - sonst 409 «stale».
* **Nie die anfragende Person** entscheidet (hier, in ``can_decide`` und im Trigger der Migration 3030).
* Zurückweisen und Rückfrage brauchen eine Begründung; der Betrag ist nicht änderbar (E14) - die Person korrigiert
  und reicht eine neue Fassung ein.
* Kein Verfall (E7): Erinnerung an die Entscheidenden nach 7 Tagen, dann wöchentlich (Loop ``approval_reminders``).
* Jeder Statuswechsel schreibt ein Ereignis in die Outbox (``app/events``); der Empfänger ``approval.notify``
  benachrichtigt (``notifications/approvals.py``).

Alle Funktionen schreiben ohne Commit (Transaktion des Aufrufers).
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import P, effective_permissions
from app.core.security import CurrentUser
from app.events import emit
from app.models import ApprovalRequest, ApprovalRequestEntry, Participant, TenantFeature, TenantRole, TenantRolePermission, UserRole
from app.models.approval_entities import FINAL_STATUSES

REASON_MAX = 2000
TITLE_MAX = 200
REMIND_AFTER = timedelta(days=7)
REMIND_EVERY = timedelta(days=7)


class ApprovalError(ValueError):
    """Erwarteter Fehler (Code für die Oberfläche, HTTP-Status für die Route)."""

    def __init__(self, code: str, status: int = 409, field: str | None = None):
        super().__init__(code)
        self.code = code
        self.status = status
        self.field = field


@dataclass(frozen=True)
class ApprovalKind:
    key: str
    subject_type: str
    decide_permission: P
    feature: str | None = None
    # Finanzaktion für die zusätzliche Bestätigung beim Zustimmen (finance_confirm.ACTIONS); None = keine
    step_up_action: str | None = None
    # (db, request) -> Hash des aktuellen Gegenstands, Pflicht. Liest den Gegenstand mit FOR UPDATE: so kann keine
    # parallele Änderung zwischen Prüfung und Commit durchrutschen (Security-Review FU2, Fund 3). Schreibpfade des
    # Fachmoduls sperren ihrerseits zuerst den Gegenstand, dann die Anfrage (gleiche Reihenfolge).
    current_hash: Callable[[Session, ApprovalRequest], str] | None = None
    # (db, request, status, actor) -> Fachwirkung beim Entscheid (approved/rejected/changes_requested/withdrawn)
    on_decided: Callable[[Session, ApprovalRequest, str, int | None], None] | None = None
    # (db, request, status, subject_version) -> Fachprüfung vor jeder Änderung (z. B. Aufwandkonten gewählt und
    # unverändert seit der Anzeige); wirft ApprovalError
    check_decision: Callable[[Session, ApprovalRequest, str, int | None], None] | None = None
    # (db, request) -> öffentliche ID des Gegenstands für die Oberfläche (Detail im Fachmodul)
    subject_ref: Callable[[Session, ApprovalRequest], str | None] | None = None


KINDS: dict[str, ApprovalKind] = {}


def register(kind: ApprovalKind) -> ApprovalKind:
    if kind.current_hash is None:
        raise ValueError(f"Anfrage-Art ohne current_hash: {kind.key}")
    existing = KINDS.get(kind.key)
    if existing is not None and existing != kind:
        raise ValueError(f"Anfrage-Art doppelt registriert: {kind.key}")
    KINDS[kind.key] = kind
    return kind


def kind_of(request: ApprovalRequest) -> ApprovalKind:
    spec = KINDS.get(request.kind)
    if spec is None:
        raise ApprovalError("kind_unknown", status=500)
    return spec


def subject_hash(values: dict[str, Any]) -> str:
    """Kanonischer SHA-256 über die entscheidrelevanten Werte (sortierte Schlüssel, kompakt, UTF-8)."""
    canonical = json.dumps(values, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _clean(value: str | None, *, limit: int, required: bool, field: str) -> str | None:
    text = (value or "").strip()
    if not text:
        if required:
            raise ApprovalError("reason_required" if field == "reason" else f"{field}_required", status=422, field=field)
        return None
    if len(text) > limit or any(ord(ch) < 32 and ch not in "\n\t" for ch in text):
        raise ApprovalError(f"{field}_invalid", status=422, field=field)
    return text


def _now() -> datetime:
    return datetime.now(UTC)


def _entry(db: Session, request: ApprovalRequest, action: str, actor: int | None, reason: str | None = None) -> None:
    db.add(ApprovalRequestEntry(tenant_id=request.tenant_id, request_id=request.id, action=action, revision=request.revision,
                                actor_user_id=actor, reason=reason))


def _emit(db: Session, request: ApprovalRequest, event_type: str, actor: int | None) -> None:
    emit(db, event_type=event_type, tenant_id=request.tenant_id, resource_id=str(request.public_id), resource_revision=request.revision,
         actor_user_id=actor, payload={"kind": request.kind, "status": request.status})


# ── Anfragen ─────────────────────────────────────────────────────────────────────────────────


def open_request(
    db: Session, *, kind: str, tenant_id: int, subject_id: int, subject_hash_value: str, title: str,
    amount_rappen: int | None, currency: str = "CHF", requested_by: int | None, requester_label: str | None = None,
    excluded_decider_id: int | None = None,
) -> ApprovalRequest:
    """Neue Anfrage (Fassung 1) für einen Gegenstand, der noch keine hat. Ohne Konto (Abgabebox-Link) trägt
    ``requester_label`` den Namen; dann entscheidet jede berechtigte Person."""
    spec = KINDS.get(kind)
    if spec is None:
        raise ValueError(f"Unbekannte Anfrage-Art: {kind}")
    if requested_by is None and not (requester_label or "").strip():
        raise ValueError("Anfrage ohne anfragende Person")
    request = ApprovalRequest(
        tenant_id=tenant_id, kind=kind, subject_type=spec.subject_type, subject_id=subject_id, revision=1,
        subject_hash=subject_hash_value, title=_clean(title, limit=TITLE_MAX, required=True, field="title"),
        amount_rappen=amount_rappen, currency=currency, requested_by=requested_by, requester_user_id=requested_by,
        submitted_by=requested_by, requester_label=_clean(requester_label, limit=120, required=False, field="requester_label"), status="open",
        excluded_decider_id=excluded_decider_id,
    )
    db.add(request)
    db.flush()
    _entry(db, request, "submitted", requested_by)
    _emit(db, request, "approval_request.opened", requested_by)
    return request


def for_subject(db: Session, tenant_id: int, kind: str, subject_id: int) -> ApprovalRequest | None:
    spec = KINDS[kind]
    return db.scalar(select(ApprovalRequest).where(
        ApprovalRequest.tenant_id == tenant_id, ApprovalRequest.kind == kind, ApprovalRequest.subject_type == spec.subject_type,
        ApprovalRequest.subject_id == subject_id,
    ))


def lock(db: Session, request: ApprovalRequest) -> ApprovalRequest:
    locked = db.scalar(select(ApprovalRequest).where(ApprovalRequest.id == request.id).with_for_update().execution_options(populate_existing=True))
    if locked is None:
        raise ApprovalError("not_found", status=404)
    return locked


def resubmit(
    db: Session, request: ApprovalRequest, *, actor_user_id: int | None, subject_hash_value: str, title: str, amount_rappen: int | None,
) -> ApprovalRequest:
    """Neue Fassung nach einer Änderung (offen oder nach Rückfrage): der bisherige Stand gilt nicht mehr als geprüft."""
    request = lock(db, request)
    if request.status not in ("open", "changes_requested"):
        raise ApprovalError("not_open")
    if actor_user_id is None or actor_user_id != request.requester_user_id:
        # nur die anfragende Person reicht neu ein - sonst kämen Inhalt und Freigabe aus derselben Hand
        raise ApprovalError("not_requester", status=403)
    request.submitted_by = actor_user_id
    request.revision += 1
    request.status = "open"
    request.subject_hash = subject_hash_value
    request.title = _clean(title, limit=TITLE_MAX, required=True, field="title")
    request.amount_rappen = amount_rappen
    request.reason = None
    now = _now()
    request.submitted_at = now
    request.reminded_at = None
    request.reminder_count = 0
    request.updated_at = now
    request.lock_version += 1
    db.flush()
    _entry(db, request, "resubmitted", actor_user_id)
    _emit(db, request, "approval_request.opened", actor_user_id)
    return request


def _own(user_id: int | None, request: ApprovalRequest) -> bool:
    """Selbst angefragt oder die aktuelle Fassung eingereicht (auch nach dem Löschen des Kontos über die Kopie)."""
    return user_id is not None and user_id in {request.requested_by, request.requester_user_id, request.submitted_by}


def _barred(user_id: int | None, request: ApprovalRequest) -> bool:
    """Darf nie entscheiden: die anfragende Person und wer den Link ausgestellt hat, über den eingereicht wurde."""
    return _own(user_id, request) or (user_id is not None and user_id == request.excluded_decider_id)


def _feature_ok(user: CurrentUser, spec: ApprovalKind) -> bool:
    return spec.feature is None or spec.feature in user.current_tenant_features


def decide_permissions() -> list[P]:
    """Alle Rechte, die irgendeine Art entscheiden (für die Sammelansicht «Zu entscheiden»)."""
    return sorted({spec.decide_permission for spec in KINDS.values()}, key=lambda p: p.value)


def can_decide(user: CurrentUser, request: ApprovalRequest) -> bool:
    """Darf ``user`` diese Anfrage entscheiden? Recht der Art, Feature, eigener Mandant, nie die anfragende Person."""
    spec = KINDS.get(request.kind)
    return (
        spec is not None and request.tenant_id == user.current_tenant_id and user.can(spec.decide_permission)
        and _feature_ok(user, spec) and not _barred(user.user_id, request)
    )


def _check_decision(db: Session, user: CurrentUser, request: ApprovalRequest, expected_revision: int, *, check_hash: bool = True) -> ApprovalKind:
    spec = kind_of(request)
    if request.tenant_id != user.current_tenant_id:
        raise ApprovalError("not_found", status=404)
    if _barred(user.user_id, request):
        raise ApprovalError("self_decision")
    if not user.can(spec.decide_permission) or not _feature_ok(user, spec):
        raise ApprovalError("not_allowed", status=403)
    if request.status != "open":
        raise ApprovalError("not_open")
    if request.revision != expected_revision:
        raise ApprovalError("stale")
    if check_hash and spec.current_hash is not None and spec.current_hash(db, request) != request.subject_hash:
        # Gegenstand nach dem Einreichen verändert, ohne neue Fassung: nie auf einen anderen Stand entscheiden
        raise ApprovalError("stale")
    return spec


def decide(
    db: Session, user: CurrentUser, request: ApprovalRequest, *, approve: bool, reason: str | None, expected_revision: int,
    subject_version: int | None = None,
) -> ApprovalRequest:
    """Zustimmen oder zurückweisen (Begründung Pflicht). Die Fachwirkung (``on_decided``) läuft in derselben Transaktion.
    Den zweiten Faktor (``step_up_action``) prüft die Route vor dem Aufruf."""
    request = lock(db, request)
    spec = _check_decision(db, user, request, expected_revision)
    text_reason = _clean(reason, limit=REASON_MAX, required=not approve, field="reason")
    if spec.check_decision is not None:
        spec.check_decision(db, request, "approved" if approve else "rejected", subject_version)
    now = _now()
    request.status = "approved" if approve else "rejected"
    request.reason = text_reason
    request.decided_by = user.user_id
    request.decided_at = now
    request.updated_at = now
    request.lock_version += 1
    db.flush()
    if spec.on_decided is not None:
        spec.on_decided(db, request, request.status, user.user_id)
    _entry(db, request, request.status, user.user_id, text_reason)
    _emit(db, request, "approval_request.decided", user.user_id)
    return request


def request_changes(db: Session, user: CurrentUser, request: ApprovalRequest, *, reason: str | None, expected_revision: int) -> ApprovalRequest:
    """Rückfrage: zurück an die anfragende Person (Begründung Pflicht), die korrigiert und neu einreicht."""
    request = lock(db, request)
    # Rückfrage ist auch auf einen inzwischen veränderten Stand sicher (nichts wird freigegeben)
    spec = _check_decision(db, user, request, expected_revision, check_hash=False)
    text_reason = _clean(reason, limit=REASON_MAX, required=True, field="reason")
    request.status = "changes_requested"
    request.reason = text_reason
    request.updated_at = _now()
    request.lock_version += 1
    db.flush()
    if spec.on_decided is not None:
        spec.on_decided(db, request, request.status, user.user_id)
    _entry(db, request, "changes_requested", user.user_id, text_reason)
    _emit(db, request, "approval_request.decided", user.user_id)
    return request


def withdraw(db: Session, request: ApprovalRequest, *, actor_user_id: int | None) -> ApprovalRequest:
    """Zurückziehen, solange nicht entschieden (nur die anfragende Person; prüft der Aufrufer bzw. die Route)."""
    request = lock(db, request)
    if request.status not in ("open", "changes_requested"):
        raise ApprovalError("not_open")
    spec = kind_of(request)
    request.status = "withdrawn"
    request.updated_at = _now()
    request.lock_version += 1
    db.flush()
    if spec.on_decided is not None:
        spec.on_decided(db, request, "withdrawn", actor_user_id)
    _entry(db, request, "withdrawn", actor_user_id)
    _emit(db, request, "approval_request.withdrawn", actor_user_id)
    return request


# ── Entscheidende ────────────────────────────────────────────────────────────────────────────


def holders(db: Session, tenant_id: int, permission: P) -> list[int]:
    """Aktive Konten des Mandanten mit ``permission`` (effektiv über alle Rollen)."""
    rows = db.execute(
        select(UserRole.user_id, TenantRole.system_key, TenantRolePermission.permission_key)
        .join(TenantRole, TenantRole.id == UserRole.role_id)
        .join(Participant, Participant.id == UserRole.user_id)
        .outerjoin(TenantRolePermission, TenantRolePermission.role_id == TenantRole.id)
        .where(UserRole.tenant_id == tenant_id, TenantRole.tenant_id == tenant_id, Participant.is_active.is_(True))
    ).all()
    keys: dict[int, list[str]] = {}
    systems: dict[int, list[str | None]] = {}
    for user_id, system_key, permission_key in rows:
        keys.setdefault(user_id, [])
        systems.setdefault(user_id, []).append(system_key)
        if permission_key is not None:
            keys[user_id].append(permission_key)
    return sorted(user_id for user_id in keys if permission in effective_permissions(keys[user_id], systems[user_id]))


def _tenant_has_feature(db: Session, tenant_id: int, feature: str | None) -> bool:
    if feature is None:
        return True
    return db.scalar(select(TenantFeature.tenant_id).where(
        TenantFeature.tenant_id == tenant_id, TenantFeature.feature_code == feature, TenantFeature.access == "full",
    )) is not None


def deciders(db: Session, request: ApprovalRequest) -> list[int]:
    """Wer die Anfrage jetzt entscheiden darf - zur Laufzeit aufgelöst, ohne die anfragende Person."""
    spec = KINDS.get(request.kind)
    if spec is None or request.status != "open" or not _tenant_has_feature(db, request.tenant_id, spec.feature):
        return []
    return [user_id for user_id in holders(db, request.tenant_id, spec.decide_permission) if not _barred(user_id, request)]


# ── Lesen ────────────────────────────────────────────────────────────────────────────────────


def get(db: Session, tenant_id: int, public_id) -> ApprovalRequest | None:
    return db.scalar(select(ApprovalRequest).where(ApprovalRequest.tenant_id == tenant_id, ApprovalRequest.public_id == public_id))


def history(db: Session, request: ApprovalRequest) -> list[ApprovalRequestEntry]:
    return list(db.scalars(
        select(ApprovalRequestEntry).where(ApprovalRequestEntry.request_id == request.id, ApprovalRequestEntry.tenant_id == request.tenant_id)
        .order_by(ApprovalRequestEntry.created_at, ApprovalRequestEntry.id)
    ).all())


def to_decide(db: Session, user: CurrentUser, *, limit: int = 200) -> list[ApprovalRequest]:
    """Offene Anfragen, die ``user`` entscheiden darf (älteste zuerst)."""
    allowed = [key for key, spec in KINDS.items() if user.can(spec.decide_permission) and _feature_ok(user, spec)]
    if not allowed or user.current_tenant_id is None:
        return []
    return list(db.scalars(
        select(ApprovalRequest).where(
            ApprovalRequest.tenant_id == user.current_tenant_id, ApprovalRequest.kind.in_(allowed), ApprovalRequest.status == "open",
            ApprovalRequest.requester_user_id.is_distinct_from(user.user_id), ApprovalRequest.submitted_by.is_distinct_from(user.user_id),
            ApprovalRequest.excluded_decider_id.is_distinct_from(user.user_id),
        ).order_by(ApprovalRequest.submitted_at, ApprovalRequest.id).limit(limit)
    ).all())


def mine(db: Session, user: CurrentUser, *, limit: int = 100) -> list[ApprovalRequest]:
    """Eigene Anfragen: offene und Rückfragen zuerst, danach die zuletzt entschiedenen."""
    if user.current_tenant_id is None:
        return []
    rows = list(db.scalars(
        select(ApprovalRequest).where(ApprovalRequest.tenant_id == user.current_tenant_id, ApprovalRequest.requested_by == user.user_id)
        .order_by(ApprovalRequest.updated_at.desc(), ApprovalRequest.id.desc()).limit(limit)
    ).all())
    return sorted(rows, key=lambda r: (r.status in FINAL_STATUSES,))


# ── Erinnerung (Loop approval_reminders) ─────────────────────────────────────────────────────


def _due(now: datetime):
    return (ApprovalRequest.status == "open", ApprovalRequest.submitted_at <= now - REMIND_AFTER,
            (ApprovalRequest.reminded_at.is_(None)) | (ApprovalRequest.reminded_at <= now - REMIND_EVERY))


def due_reminders(db: Session, *, now: datetime, limit: int = 500) -> list[ApprovalRequest]:
    """Offene Anfragen, die seit 7 Tagen warten bzw. deren letzte Erinnerung 7 Tage her ist (alle Mandanten, Systemkontext,
    ohne Sperre - ``lock_due`` sperrt dann jede einzeln)."""
    return list(db.scalars(
        select(ApprovalRequest).where(*_due(now)).order_by(ApprovalRequest.submitted_at, ApprovalRequest.id).limit(limit)
    ).all())


def lock_due(db: Session, request_id: int, *, now: datetime) -> ApprovalRequest | None:
    """Eine fällige Anfrage sperren (übersprungen, wenn gerade jemand entscheidet) und erneut prüfen."""
    return db.scalar(select(ApprovalRequest).where(ApprovalRequest.id == request_id, *_due(now))
                     .with_for_update(skip_locked=True).execution_options(populate_existing=True))


def mark_reminded(db: Session, request: ApprovalRequest, *, now: datetime) -> None:
    request.reminded_at = now
    request.reminder_count += 1
    db.flush()
    _entry(db, request, "reminded", None)

