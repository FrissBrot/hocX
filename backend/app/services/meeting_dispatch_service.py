"""Einladung und Protokoll versenden (1.19, Roadmap D3; Entscheide R9-R11).

- Empfänger nur Personen der Organisation (R10), serverseitig bestimmt: Einladung = Einladungskreis des
  Termins, Protokoll = alle Konten, die das Protokoll lesen dürfen (Lesekreis, Stufe, Entwürfe nur mit
  «Entwürfe lesen»). Der Client schickt nur Abwahlen, nie Adressen.
- Versand über die Benachrichtigungs-Warteschlange (Arten ``event.invitation``/``protocol.sent``), je
  Versand eine eigene Mail (``group_suffix``), eine Mail je Empfänger (nie CC/BCC). Rechte und Inhalt
  prüft der Lader beim Versand neu (``notifications/meetings.py``).
- Protokoll-PDF als Anhang nur bis Stufe «intern», nur abgeschlossen, nur bis zur Mail-Grösse
  (SECURITY-RULES 4.4, Ausnahme 1.19); vertraulich nie Anhang und nie Traktandentitel (nur Link).
- Kein automatischer Versand (R11), keine Lese-/Öffnungsbestätigung. Audit ohne Namen und Text.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser, build_current_user
from app.models import Event, MeetingDispatch, MeetingDispatchRecipient, Notification, Participant, Protocol
from app.notifications import publish
from app.notifications.dispatch import preference_enabled, recipient_block_reason
from app.notifications.email_transport import MAX_ATTACHMENT_BYTES
from app.services import content_access, notification_classification

MAX_BODY = 4000
MAX_SUBJECT = 200
TEST_LIMIT_PER_HOUR = 5
MAX_CANDIDATES = 1000
KIND_OF = {"invitation": "event.invitation", "protocol": "protocol.sent"}
FINAL_STATUS = "abgeschlossen"


class DispatchError(ValueError):
    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass
class Candidate:
    participant: Participant
    # None = erhält Mail; "mail_off" = nur in hocX; sonst Grund, warum nichts geht (ausgegraut)
    reason: str | None = None


@dataclass
class Preview:
    kind: str
    level: int
    draft: bool
    candidates: list[Candidate] = field(default_factory=list)
    pdf_available: bool = False
    pdf_reason: str | None = None
    agenda: list[str] = field(default_factory=list)
    rsvp_available: bool = False


# ── Rechte ───────────────────────────────────────────────────────────────────


def can_send_invitation(user: CurrentUser, event: Event) -> bool:
    """«Sitzungen bearbeiten» oder Leitung des Termins."""
    from app.services.event_attendance_service import is_event_leader

    return user.can(P.MEETINGS_EDIT) or (user.can(P.MEETINGS_READ) and is_event_leader(user, event))


def can_send_protocol(db: Session, user: CurrentUser, protocol: Protocol) -> bool:
    """«Sitzungen bearbeiten» und selbst lesebefugt."""
    from app.services.access_service import AccessService

    return user.can(P.MEETINGS_EDIT) and AccessService().can_read_protocol(db, user, protocol.id)


# ── Stufe, Traktanden, PDF ───────────────────────────────────────────────────


def protocol_level(db: Session, protocol: Protocol) -> int:
    levels = notification_classification.protocol_levels(db, protocol.tenant_id, [protocol.id])
    return levels.get(str(protocol.id), content_access.CONFIDENTIAL)


def event_level(db: Session, event: Event) -> int:
    levels = notification_classification.LEVELS["event"](db, event.tenant_id, [event.id], column="id")
    return levels.get(str(event.id), content_access.CONFIDENTIAL)


def agenda_titles(db: Session, protocol: Protocol | None) -> list[str]:
    """Traktanden (nur Titel, nummeriert nach Reihenfolge), nur bis Stufe «intern»."""
    if protocol is None or not notification_classification.shows_details(protocol_level(db, protocol)):
        return []
    from app.services import protocol_agenda_service

    titles = [protocol_agenda_service.element_title(element) for element in protocol_agenda_service.ordered_elements(db, protocol.id)]
    return [f"{index}. {title}" for index, title in enumerate((title for title in titles if title), start=1)][:50]


def event_protocol(db: Session, event: Event) -> Protocol | None:
    from app.services.event_attendance_service import event_protocols

    protocols = event_protocols(db, event)
    return protocols[0] if protocols else None


def final_pdf(db: Session, protocol: Protocol, reader: CurrentUser | None) -> tuple[str, bytes] | str:
    """Finales Protokoll-PDF für ``reader`` (Dateiname, Bytes) oder ein Grund, warum nicht."""
    from sqlalchemy import not_

    from app.core.storage import MAIN, get_object_store
    from app.documents.service import _Registry, legacy_variant_clause
    from app.models import DocumentExport, StoredFile
    from app.services.access_service import AccessService

    if protocol.status != FINAL_STATUS:
        return "not_final"
    if not notification_classification.shows_details(protocol_level(db, protocol)):
        return "confidential"
    closed = select(_Registry.public_id).where(
        _Registry.tenant_id == protocol.tenant_id, _Registry.source_public_id == protocol.public_id, _Registry.document_type == "protocol",
        _Registry.status_code == FINAL_STATUS, _Registry.title.is_not(None),
    )
    export = db.scalars(
        select(DocumentExport).where(
            DocumentExport.tenant_id == protocol.tenant_id, DocumentExport.protocol_id == protocol.id, DocumentExport.document_type == "protocol",
            DocumentExport.stored_file_id.is_not(None), DocumentExport.public_id.in_(closed), not_(legacy_variant_clause()),
        ).order_by(DocumentExport.created_at.desc(), DocumentExport.id.desc()).limit(1)
    ).first()
    if export is None:
        return "no_pdf"
    stored = db.get(StoredFile, export.stored_file_id)
    if stored is None or stored.tenant_id != protocol.tenant_id or stored.scan_status != "clean":
        return "no_pdf"
    if (stored.file_size_bytes or 0) > MAX_ATTACHMENT_BYTES:
        return "too_large"
    if reader is not None and not AccessService().export_file_allows(db, reader, stored.id):
        return "no_access"
    if reader is None:
        return ("", b"")  # nur Verfügbarkeit (Vorschau)
    content = get_object_store().get_bytes(MAIN, stored.storage_path, max_bytes=MAX_ATTACHMENT_BYTES + 1)
    if len(content) > MAX_ATTACHMENT_BYTES:
        return "too_large"
    safe = "".join(char for char in (protocol.protocol_number or "protokoll") if char.isalnum() or char in "-_") or "protokoll"
    return (f"Protokoll-{safe}.pdf", content)


# ── Empfänger ────────────────────────────────────────────────────────────────


def _account_reason(db: Session, person: Participant, tenant_id: int, category: str = "meeting_mail") -> str | None:
    reason = recipient_block_reason(person, tenant_id, None)
    if reason is not None:
        return reason
    if not preference_enabled(db, person.id, category):
        return "mail_off"
    return None


def _reader(db: Session, person: Participant) -> CurrentUser | None:
    if not person.login_enabled or not person.is_active or person.has_left:
        return None
    # Berechtigung, nicht Sitzungsstand: MFA zählt als erfüllt. Inhalte über «intern» gehen ohnehin
    # nie in die Mail (nur Hinweis + Link; beim Öffnen verlangt hocX Anmeldung und MFA), ein PDF nur
    # bis «intern» (final_pdf prüft die Stufe vor dem Zugriff).
    return build_current_user(db, person, mfa_verified=True)


def may_receive_protocol(db: Session, person: Participant, protocol: Protocol, *, draft: bool) -> bool:
    from app.services.access_service import AccessService

    reader = _reader(db, person)
    if reader is None or not AccessService().can_read_protocol(db, reader, protocol.id):
        return False
    return not draft or reader.can(P.MEETINGS_READ_DRAFTS)


def invited_ids(db: Session, event: Event) -> set[int]:
    """Einladungskreis: Personen der Anwesenheitsliste (ohne «nicht mehr eingeladen») und die, die
    der Kreis/die Vorgaben einladen (noch nicht nachgeführt)."""
    from app.models import EventAttendance
    from app.services.event_attendance_service import invited_people

    rows = db.execute(select(EventAttendance.participant_id, EventAttendance.no_longer_invited).where(
        EventAttendance.tenant_id == event.tenant_id, EventAttendance.event_id == event.id, EventAttendance.participant_id.is_not(None),
    )).all()
    dropped = {participant_id for participant_id, gone in rows if gone}
    return ({participant_id for participant_id, gone in rows if not gone} | set(invited_people(db, event))) - dropped


def invitation_candidates(db: Session, event: Event) -> list[Candidate]:
    people_ids = sorted(invited_ids(db, event))[:MAX_CANDIDATES]
    rows = db.scalars(select(Participant).where(Participant.tenant_id == event.tenant_id, Participant.id.in_(people_ids))).all() if people_ids else []
    return [Candidate(person, _account_reason(db, person, event.tenant_id)) for person in sorted(rows, key=lambda p: (p.display_name or "").lower())]


def protocol_candidates(db: Session, protocol: Protocol, *, draft: bool) -> list[Candidate]:
    people = db.scalars(
        select(Participant).where(Participant.tenant_id == protocol.tenant_id, Participant.is_active.is_(True)).order_by(func.lower(Participant.display_name))
        .limit(MAX_CANDIDATES)
    ).all()
    result = []
    for person in people:
        if person.has_left:
            continue
        if not person.login_enabled:
            # Ohne Login ist der Link unbrauchbar und es gibt kein Leserecht: ausgegraut (R9/R10)
            result.append(Candidate(person, "no_login"))
            continue
        if not may_receive_protocol(db, person, protocol, draft=draft):
            continue  # ohne Freigabe: nicht in der Liste (Lesekreis, Stufe, Entwurf)
        result.append(Candidate(person, _account_reason(db, person, protocol.tenant_id)))
    return result


def agenda_for(db: Session, protocol: Protocol | None, reader: CurrentUser | None) -> list[str]:
    """Traktanden nur, wenn ``reader`` das Protokoll lesen darf (Lesekreis, Entwurf, Stufe) - sonst
    nichts (Security-Review D3: Titel sind sonst nur über Protokollrouten erreichbar)."""
    if protocol is None or reader is None:
        return []
    from app.services.access_service import AccessService

    if not AccessService().can_read_protocol(db, reader, protocol.id):
        return []
    if protocol.status != FINAL_STATUS and not reader.can(P.MEETINGS_READ_DRAFTS):
        return []
    return agenda_titles(db, protocol)


def preview_invitation(db: Session, event: Event, sender: CurrentUser | None = None) -> Preview:
    protocol = event_protocol(db, event)
    level = event_level(db, event)
    from app.services import event_rsvp_link_service

    return Preview(kind="invitation", level=level, draft=False, candidates=invitation_candidates(db, event),
                   agenda=agenda_for(db, protocol, sender) if notification_classification.shows_details(level) else [],
                   rsvp_available=event_rsvp_link_service.link_available(event) and event_rsvp_link_service.can_respond(event))


def preview_protocol(db: Session, protocol: Protocol) -> Preview:
    draft = protocol.status != FINAL_STATUS
    pdf = final_pdf(db, protocol, None)
    return Preview(
        kind="protocol", level=protocol_level(db, protocol), draft=draft, candidates=protocol_candidates(db, protocol, draft=draft),
        pdf_available=not isinstance(pdf, str), pdf_reason=pdf if isinstance(pdf, str) else None,
    )


# ── Senden ───────────────────────────────────────────────────────────────────


def _clean_text(value: str | None, limit: int) -> str:
    from app.schemas.base import reject_nul_characters

    text = (reject_nul_characters(value) or "").replace("\r\n", "\n").strip()
    if len(text) > limit:
        raise DispatchError("text_too_long")
    return text


def _options(kind: str, raw: dict[str, Any], preview: Preview) -> dict[str, bool]:
    allowed = notification_classification.shows_details(preview.level)
    if kind == "invitation":
        return {
            "agenda": bool(raw.get("agenda")) and allowed and bool(preview.agenda),
            "ics": bool(raw.get("ics")) and allowed,
            # Knöpfe An-/Abmelden (D1): nur wenn der Termin Links erlaubt (der Lader prüft je Person)
            "rsvp": bool(raw.get("rsvp", True)) and allowed and preview.rsvp_available,
        }
    return {"pdf": bool(raw.get("pdf")) and preview.pdf_available and not preview.draft}


def _test_count(db: Session, user: CurrentUser) -> int:
    since = datetime.now(UTC) - timedelta(hours=1)
    return db.scalar(select(func.count(MeetingDispatch.id)).where(
        MeetingDispatch.tenant_id == user.current_tenant_id, MeetingDispatch.created_by == user.user_id,
        MeetingDispatch.is_test.is_(True), MeetingDispatch.created_at >= since,
    )) or 0


def send(
    db: Session, user: CurrentUser, *, event: Event | None = None, protocol: Protocol | None = None, subject: str, body: str,
    options: dict[str, Any], excluded: set[uuid.UUID], test: bool = False,
) -> MeetingDispatch:
    """Versand anlegen (ohne Commit). Empfänger kommen nur aus Kreis/Lesescope; ``excluded`` sind
    öffentliche IDs, die die Person abgewählt hat. ``test``: nur an die eigene Adresse."""
    kind = "invitation" if event is not None else "protocol"
    subject = _clean_text(subject, MAX_SUBJECT)
    if not subject:
        raise DispatchError("subject_required")
    body = _clean_text(body, MAX_BODY)
    preview = preview_invitation(db, event, user) if event is not None else preview_protocol(db, protocol)
    chosen = _options(kind, options or {}, preview)
    tenant_id = user.current_tenant_id
    if test:
        if _test_count(db, user) >= TEST_LIMIT_PER_HOUR:
            raise DispatchError("test_limit")
        me = db.get(Participant, user.user_id)
        if me is None or me.tenant_id != tenant_id:
            raise DispatchError("no_recipients")
        if protocol is not None and not may_receive_protocol(db, me, protocol, draft=preview.draft):
            raise DispatchError("no_recipients")
        targets = [Candidate(me, recipient_block_reason(me, tenant_id, None))]
    else:
        targets = [candidate for candidate in preview.candidates if candidate.participant.public_id not in excluded]
    sendable = [candidate for candidate in targets if candidate.reason in (None, "mail_off")]
    if not sendable:
        raise DispatchError("no_recipients")
    dispatch = MeetingDispatch(
        tenant_id=tenant_id, kind=kind, event_id=event.id if event is not None else None, protocol_id=protocol.id if protocol is not None else None,
        created_by=user.user_id, subject=subject, body=body, options=chosen, is_test=test, draft=preview.draft, recipient_count=len(sendable),
    )
    db.add(dispatch)
    db.flush()
    for candidate in targets:
        db.add(MeetingDispatchRecipient(
            tenant_id=tenant_id, dispatch_id=dispatch.id, participant_id=candidate.participant.id,
            status="queued" if candidate.reason in (None, "mail_off") else "skipped",
            reason=candidate.reason if candidate.reason not in (None,) else None,
        ))
    db.flush()
    _queue(db, dispatch, [candidate.participant.id for candidate in sendable], attempt=0)
    return dispatch


def _queue(db: Session, dispatch: MeetingDispatch, participant_ids: list[int], *, attempt: int) -> None:
    kind = KIND_OF[dispatch.kind]
    subject_id = dispatch.event_id if dispatch.kind == "invitation" else dispatch.protocol_id
    level = event_level(db, db.get(Event, dispatch.event_id)) if dispatch.kind == "invitation" else protocol_level(db, db.get(Protocol, dispatch.protocol_id))
    dedupe = f"{dispatch.id}:{attempt}"
    publish(
        db, kind=kind, tenant_id=dispatch.tenant_id, recipient_ids=participant_ids, subject_id=subject_id,
        payload={"dispatch_id": dispatch.id, "level": level}, dedupe=dedupe, group_suffix=f"d{dispatch.id}a{attempt}",
    )
    keys = {f"{kind}:{dedupe}:{participant_id}": participant_id for participant_id in participant_ids}
    notifications = dict(db.execute(select(Notification.dedupe_key, Notification.id).where(Notification.dedupe_key.in_(list(keys)))).all())
    for row in db.scalars(select(MeetingDispatchRecipient).where(
        MeetingDispatchRecipient.dispatch_id == dispatch.id, MeetingDispatchRecipient.participant_id.in_(participant_ids),
    )):
        key = f"{kind}:{dedupe}:{row.participant_id}"
        row.notification_id = notifications.get(key)
        row.status, row.updated_at = "queued", datetime.now(UTC)
        if row.reason != "mail_off":
            row.reason = None


def retry_failed(db: Session, dispatch: MeetingDispatch) -> int:
    """Nur an Fehlgeschlagene erneut (ohne Commit). Liefert die Zahl."""
    rows = statuses(db, dispatch)
    failed = [participant_id for participant_id, (status, _) in rows.items() if status == "failed"]
    if not failed:
        return 0
    attempts = db.scalar(select(func.count(func.distinct(Notification.group_key))).where(
        Notification.tenant_id == dispatch.tenant_id, Notification.group_key.like(f"%#d{dispatch.id}a%"),
    )) or 1
    _queue(db, dispatch, failed, attempt=int(attempts))
    return len(failed)


# ── Verlauf ──────────────────────────────────────────────────────────────────

_STATUS_FROM_QUEUE = {"pending": "queued", "sent": "sent", "failed": "failed", "skipped": "skipped"}


def statuses(db: Session, dispatch: MeetingDispatch) -> dict[int, tuple[str, str | None]]:
    """Status je Empfänger: live aus der Warteschlange, sonst der gespeicherte (nach 90 Tagen)."""
    rows = db.scalars(select(MeetingDispatchRecipient).where(
        MeetingDispatchRecipient.tenant_id == dispatch.tenant_id, MeetingDispatchRecipient.dispatch_id == dispatch.id,
    )).all()
    ids = [row.notification_id for row in rows if row.notification_id]
    live = {row.id: (row.status, row.skip_reason) for row in db.execute(
        select(Notification.id, Notification.status, Notification.skip_reason).where(Notification.id.in_(ids))
    )} if ids else {}
    result: dict[int, tuple[str, str | None]] = {}
    for row in rows:
        if row.notification_id in live:
            status, reason = live[row.notification_id]
            result[row.participant_id] = (_STATUS_FROM_QUEUE.get(status, "queued"), reason or row.reason)
        else:
            result[row.participant_id] = (row.status, row.reason)
    return result


def summary(db: Session, dispatch: MeetingDispatch) -> dict[str, int]:
    counts = {"queued": 0, "sent": 0, "failed": 0, "skipped": 0}
    for status, _ in statuses(db, dispatch).values():
        counts[status] = counts.get(status, 0) + 1
    return counts


def history(db: Session, tenant_id: int, *, event_id: int | None = None, protocol_id: int | None = None, limit: int = 10) -> list[MeetingDispatch]:
    query = select(MeetingDispatch).where(MeetingDispatch.tenant_id == tenant_id, MeetingDispatch.is_test.is_(False))
    query = query.where(MeetingDispatch.event_id == event_id) if event_id is not None else query.where(MeetingDispatch.protocol_id == protocol_id)
    return list(db.scalars(query.order_by(MeetingDispatch.created_at.desc(), MeetingDispatch.id.desc()).limit(limit)))


def keep_final_statuses(db: Session, *, before: datetime) -> int:
    """Vor dem Löschen alter Warteschlangen-Einträge (dispatch.run, 90 Tage): Endstatus übernehmen."""
    from sqlalchemy import update

    rows = db.execute(
        select(MeetingDispatchRecipient.id, Notification.status, Notification.skip_reason)
        .join(Notification, Notification.id == MeetingDispatchRecipient.notification_id)
        .where(Notification.status != "pending", Notification.created_at < before)
    ).all()
    for row_id, status, reason in rows:
        db.execute(update(MeetingDispatchRecipient).where(MeetingDispatchRecipient.id == row_id).values(
            status=_STATUS_FROM_QUEUE.get(status, "failed"), reason=(reason or None) and reason[:40], notification_id=None,
        ))
    return len(rows)
