"""Mail an die Verwaltung, wenn eine verantwortliche Person ihre Abgabe über den persönlichen Link
zurückzieht (``submission.withdrawn``, docs/SUBMISSION_OWNER_ACCESS.md, Teil 3).

Empfänger sind alle aktiven Konten des Mandanten mit ``submissions.manage`` (über ihre Rollen,
admin hat immer alle Rechte), ausser der Person selbst. Beim Versand wird neu geprüft, ob die
Abgabe noch existiert und das Element noch zurückgezogene Dateien hat (sonst ist die Mail überholt,
z. B. weil die Verwaltung schon wiederhergestellt hat).
"""
from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.core.features_generated import F
from app.core.permissions import P, effective_permissions
from app.core.swiss_date import next_swiss_time
from app.models import (
    Notification, Participant, ResourceAssignment, StoredFile, SubmissionAssignment, SubmissionUpload, SubmissionUploadFile,
    TenantFeature, TenantRole, TenantRolePermission, UserRole,
)
from app.notifications import publish

_logger = logging.getLogger(__name__)


def managers(db: Session, tenant_id: int) -> list[int]:
    """Konten des Mandanten, die Abgaben verwalten dürfen (effektive Rechte über alle Rollen)."""
    rows = db.execute(
        select(UserRole.user_id, TenantRole.system_key, TenantRolePermission.permission_key)
        .join(TenantRole, TenantRole.id == UserRole.role_id)
        .join(Participant, Participant.id == UserRole.user_id)
        .outerjoin(TenantRolePermission, TenantRolePermission.role_id == TenantRole.id)
        .where(
            UserRole.tenant_id == tenant_id, TenantRole.tenant_id == tenant_id, Participant.is_active.is_(True),
            # befristete Zuweisung (1.18): abgelaufen = kein Recht mehr, also kein Empfänger
            or_(UserRole.expires_at.is_(None), UserRole.expires_at > func.now()),
        )
    ).all()
    keys: dict[int, list[str]] = {}
    systems: dict[int, list[str | None]] = {}
    for user_id, system_key, permission_key in rows:
        keys.setdefault(user_id, [])
        systems.setdefault(user_id, []).append(system_key)
        if permission_key is not None:
            keys[user_id].append(permission_key)
    return sorted(user_id for user_id in keys if P.SUBMISSIONS_MANAGE in effective_permissions(keys[user_id], systems[user_id]))


def on_withdrawn(db: Session, *, assignment: SubmissionAssignment, element_ref: str, element_label: str, person: Participant, files: int) -> int:
    """Benachrichtigung anlegen (ohne Commit)."""
    recipients = [user_id for user_id in managers(db, assignment.tenant_id) if user_id != person.id]
    return publish(
        db, kind="submission.withdrawn", tenant_id=assignment.tenant_id, recipient_ids=recipients, subject_id=assignment.id,
        payload={"element_ref": element_ref, "label": element_label, "person_id": person.id, "files": files},
    )


def items_for(db: Session, notifications: list[Notification], recipient_id: int, *, base_url: str | None = None, **_) -> dict[int, dict]:
    from app.services import submission_access_service

    if not notifications:
        return {}
    tenant_id = notifications[0].tenant_id
    ids = {n.subject_id for n in notifications if n.subject_id}
    assignments = {
        row.id: row for row in db.scalars(select(SubmissionAssignment).where(SubmissionAssignment.id.in_(ids), SubmissionAssignment.tenant_id == tenant_id))
    } if ids else {}
    person_ids = {int((n.payload or {}).get("person_id") or 0) for n in notifications}
    people = {
        row.id: row for row in db.scalars(select(Participant).where(Participant.id.in_(person_ids), Participant.tenant_id == tenant_id))
    } if person_ids else {}
    items: dict[int, dict] = {}
    for notification in notifications:
        payload = notification.payload or {}
        assignment = assignments.get(notification.subject_id)
        element_ref = str(payload.get("element_ref") or "")
        if assignment is None or not element_ref:
            continue
        try:
            still_withdrawn = submission_access_service.withdrawn_count(db, assignment, element_ref) > 0
        except ValueError:
            still_withdrawn = False
        if not still_withdrawn:
            continue
        person = people.get(int(payload.get("person_id") or 0))
        items[notification.id] = {
            "kind": notification.kind,
            "title": assignment.title,
            "label": str(payload.get("label") or ""),
            "person": (person.display_name if person else "") or "",
            "files": int(payload.get("files") or 0),
            "at": notification.created_at,
            "url": f"{base_url}/submission-assignments" if base_url else None,
        }
    return items


# ── Meldung bei neuen Abgaben (1.19, Roadmap D4, Entscheide R12-R14) ──────────────────────────
#
# Je Abgabe ``notify_mode``: «instant» (Wartezeit der Art, 10 min gebündelt) oder «daily» (gesammelt
# um 18:00 Ortszeit, ``publish(deliver_after=...)``). Ausgelöst im Job submission_todo_sync (keine
# eigene Lock-ID). Gezählt werden nur saubere Dateien (Virenscan «clean»), nicht zurückgezogene, ab
# dem Einschalten (``notify_cursor_at``); jede Datei genau einmal (``arrival_notified_at``). Die
# Meldung enthält nur Titel und Zahl - nie Dateinamen, Inhalte oder Einreichende. Empfänger: bestimmte
# Personen (``notify_recipient_ids``), sonst die Prüfer, sonst alle mit «Abgaben verwalten» - immer
# nur, wer die Abgabe lesen darf (Prüfer-Reichweite, Klassifizierung), beim Anlegen und beim Versand.

NOTIFY_MODES = ("off", "instant", "daily")
DAILY_HOUR = 18
# Datei nach so langer Zeit noch nicht sauber (Scan-Fehler): nicht mehr melden, nicht ewig prüfen
SCAN_GIVE_UP = timedelta(days=7)
REVIEWER_RESOURCE = "submission_assignment"


def arrival_recipient_candidates(db: Session, assignment: SubmissionAssignment) -> list[int]:
    """Bestimmte Personen, sonst Prüfer, sonst Verwaltung (R13) - noch ohne Leseprüfung."""
    chosen = [int(value) for value in (assignment.notify_recipient_ids or []) if isinstance(value, int)]
    if chosen:
        return chosen
    reviewers = list(db.scalars(
        select(ResourceAssignment.user_id).where(
            ResourceAssignment.tenant_id == assignment.tenant_id, ResourceAssignment.resource_type == REVIEWER_RESOURCE,
            ResourceAssignment.function == "reviewer", ResourceAssignment.resource_id == assignment.id,
        ).order_by(ResourceAssignment.user_id)
    ))
    return reviewers or managers(db, assignment.tenant_id)


def can_read_assignment(db: Session, user_id: int, assignment: SubmissionAssignment) -> bool:
    """Darf das Konto die Abgabe jetzt lesen (aktiv, Login, gleicher Mandant, Recht + Reichweite)?"""
    from app.core.security import build_current_user
    from app.services import submission_reviewer_service

    account = db.get(Participant, user_id)
    if account is None or account.tenant_id != assignment.tenant_id or not account.is_active or not account.login_enabled or account.has_left:
        return False
    # Berechtigung, nicht Sitzungsstand: MFA zählt als erfüllt (vertraulich -> neutrale Mail, K7)
    user = build_current_user(db, account, mfa_verified=True)
    if not user.can(P.SUBMISSIONS_READ):
        return False
    return submission_reviewer_service.can_read(db, user, assignment)


def arrival_recipients(db: Session, assignment: SubmissionAssignment) -> list[int]:
    return [user_id for user_id in dict.fromkeys(arrival_recipient_candidates(db, assignment)) if can_read_assignment(db, user_id, assignment)]


def _booked_tenants():
    return select(TenantFeature.tenant_id).where(TenantFeature.feature_code == F.ABGABEBOX, TenantFeature.access == "full")


def scan_arrivals(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Ein Lauf (im Job submission_todo_sync, ohne eigenen Commit-Zwang des Aufrufers): neue saubere
    Dateien je Abgabe zählen, melden, markieren. Idempotent - eine Datei wird nie zweimal gemeldet."""
    now = now or datetime.now(UTC)
    counts = {"assignments": 0, "files": 0, "notifications": 0}
    assignments = db.scalars(
        select(SubmissionAssignment).where(
            SubmissionAssignment.notify_mode != "off", SubmissionAssignment.tenant_id.in_(_booked_tenants()),
        ).order_by(SubmissionAssignment.id)
    ).all()
    for assignment in assignments:
        if assignment.notify_cursor_at is None:
            # Eingeschaltet ohne Zeitpunkt (z. B. per Datenbank): ab jetzt, nichts Älteres
            assignment.notify_cursor_at = now
            continue
        rows = db.execute(
            select(
                SubmissionUploadFile.id, SubmissionUploadFile.created_at, SubmissionUploadFile.withdrawn_at, SubmissionUploadFile.delete_comment,
                StoredFile.scan_status,
            )
            .join(SubmissionUpload, SubmissionUpload.id == SubmissionUploadFile.upload_id)
            .join(StoredFile, StoredFile.id == SubmissionUploadFile.stored_file_id)
            .where(SubmissionUpload.assignment_id == assignment.id, SubmissionUploadFile.arrival_notified_at.is_(None))
        ).all()
        if not rows:
            continue
        clean = [
            row.id for row in rows
            if row.scan_status == "clean" and row.withdrawn_at is None and row.delete_comment is None and row.created_at >= assignment.notify_cursor_at
        ]
        # Vor dem Einschalten, zurückgezogen, infiziert oder zu lange im Scan: nie melden, nur abhaken
        dropped = [
            row.id for row in rows if row.id not in clean and (
                row.created_at < assignment.notify_cursor_at or row.withdrawn_at is not None or row.delete_comment is not None
                or row.scan_status == "infected"
                or row.created_at < now - SCAN_GIVE_UP
            )
        ]
        done = clean + dropped
        if done:
            db.execute(update(SubmissionUploadFile).where(SubmissionUploadFile.id.in_(done)).values(arrival_notified_at=now))
        if not clean:
            continue
        recipients = arrival_recipients(db, assignment)
        counts["assignments"] += 1
        counts["files"] += len(clean)
        if recipients:
            counts["notifications"] += publish(
                db, kind="submission.received", tenant_id=assignment.tenant_id, recipient_ids=recipients, subject_id=assignment.id,
                payload={"files": len(clean)},
                deliver_after=next_swiss_time(DAILY_HOUR, now=now) if assignment.notify_mode == "daily" else None,
            )
    return counts


def received_items_for(db: Session, notifications: list[Notification], recipient_id: int, *, base_url: str | None = None, **_) -> dict[int, dict]:
    """Beim Versand neu geprüft: Abgabe vorhanden, Meldung noch eingeschaltet, Abgabebox gebucht,
    Empfänger darf die Abgabe lesen. Nur Titel und Zahl (der Renderer fasst je Abgabe zusammen)."""
    if not notifications:
        return {}
    tenant_id = notifications[0].tenant_id
    ids = {n.subject_id for n in notifications if n.subject_id}
    assignments = {
        row.id: row for row in db.scalars(select(SubmissionAssignment).where(SubmissionAssignment.id.in_(ids), SubmissionAssignment.tenant_id == tenant_id))
    } if ids else {}
    booked = db.scalar(select(TenantFeature.tenant_id).where(
        TenantFeature.tenant_id == tenant_id, TenantFeature.feature_code == F.ABGABEBOX, TenantFeature.access == "full",
    )) is not None
    readable: dict[int, bool] = {}
    items: dict[int, dict] = {}
    for notification in notifications:
        assignment = assignments.get(notification.subject_id)
        if not booked or assignment is None or assignment.notify_mode == "off":
            continue
        if assignment.id not in readable:
            readable[assignment.id] = can_read_assignment(db, recipient_id, assignment)
        if not readable[assignment.id]:
            continue
        items[notification.id] = {
            "title": assignment.title, "count": int((notification.payload or {}).get("files") or 0), "ref": str(assignment.public_id),
        }
    return items


# ── Einstellung im Abgabe-Formular (Route submission_assignments) ──────────────────────────────


def resolve_notify_recipients(db: Session, tenant_id: int, public_ids, *, reviewer_ids: set[int] | None = None) -> list[int]:
    """Bestimmte Empfänger (R13): nur aktive Konten mit Login des eigenen Mandanten, die Abgaben
    lesen dürfen (Reichweite «alle» oder Prüfer dieser Abgabe). Sonst ValueError (400, gleiche
    Antwort für fremd/unbekannt/ohne Recht - kein Existenz-Orakel)."""
    from app.core.security import build_current_user

    wanted = list(dict.fromkeys(public_ids or []))
    if len(wanted) > 100:
        raise ValueError("Zu viele Empfänger")
    if not wanted:
        return []
    rows = db.scalars(select(Participant).where(Participant.tenant_id == tenant_id, Participant.public_id.in_(wanted))).all()
    by_public = {row.public_id: row for row in rows}
    result: list[int] = []
    for public_id in wanted:
        account = by_public.get(public_id)
        if account is None or not account.is_active or not account.login_enabled or account.has_left:
            raise ValueError("Unbekannter Empfänger")
        user = build_current_user(db, account, mfa_verified=True)
        if not user.can(P.SUBMISSIONS_READ) or not (user.sees_all(P.SUBMISSIONS_READ) or account.id in (reviewer_ids or set())):
            raise ValueError("Unbekannter Empfänger")
        result.append(account.id)
    return result


def notify_recipient_public_ids(db: Session, assignments) -> dict[int, list]:
    """Öffentliche IDs der bestimmten Empfänger je Abgabe (eine Abfrage für die ganze Liste)."""
    wanted = {int(value) for assignment in assignments for value in (assignment.notify_recipient_ids or []) if isinstance(value, int)}
    if not wanted:
        return {assignment.id: [] for assignment in assignments}
    tenant_ids = {assignment.tenant_id for assignment in assignments}
    public = dict(db.execute(select(Participant.id, Participant.public_id).where(Participant.id.in_(wanted), Participant.tenant_id.in_(tenant_ids))).all())
    return {
        assignment.id: [public[int(value)] for value in (assignment.notify_recipient_ids or []) if isinstance(value, int) and int(value) in public]
        for assignment in assignments
    }


def new_file_counts(db: Session, assignment_ids, *, since: datetime, file_filter=None) -> dict[int, int]:
    """Neue saubere, nicht zurückgezogene, nicht gelöschte Dateien je Abgabe seit ``since``
    (Connector «neu seit gestern», 1.19 D4). Nur Zahlen, keine Namen. ``file_filter``: zusätzliche
    Bedingung auf StoredFile (z. B. Freigabestufe der Verbindung)."""
    from sqlalchemy import func

    ids = list(assignment_ids)
    if not ids:
        return {}
    rows = db.execute(
        select(SubmissionUpload.assignment_id, func.count(SubmissionUploadFile.id))
        .join(SubmissionUploadFile, SubmissionUploadFile.upload_id == SubmissionUpload.id)
        .join(StoredFile, StoredFile.id == SubmissionUploadFile.stored_file_id)
        .where(
            SubmissionUpload.assignment_id.in_(ids), SubmissionUploadFile.withdrawn_at.is_(None),
            SubmissionUploadFile.delete_comment.is_(None), StoredFile.scan_status == "clean", SubmissionUploadFile.created_at >= since,
            *([file_filter] if file_filter is not None else []),
        )
        .group_by(SubmissionUpload.assignment_id)
    ).all()
    return {assignment_id: int(count) for assignment_id, count in rows}
