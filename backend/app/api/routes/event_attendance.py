"""Anwesenheit pro Termin (hocX 1.16, Pakete A1-A4).

Rechte (Konzept 5.3, Entscheide Q5/Q6):
- Eigene Rückmeldung (``/my/events``): kein eigenes Recht - wer eingeladen ist und ein Login hat,
  meldet sich selbst an oder ab (nur die eigene Zeile, nur bis Beginn, nur offene Termine).
- Termin-Anwesenheit ansehen: «Sitzungen ansehen» oder eingeladen. Die Liste der anderen sehen
  Leser des Termins, die Leitung und - je nach Organisation (Q6) - die Eingeladenen; den Grund nur
  die Person selbst und wer die Anwesenheit erfasst.
- Anwesenheit erfassen, stellvertretend an-/abmelden, Gäste, abschliessen, Einstellungen am Termin:
  ``attendance.manage`` oder als Leitung am Termin eingetragen. Termine mit Protokoll erfassen die
  Anwesenheit im Protokoll («Sitzungen bearbeiten»).
- Vorgaben der Sitzungsvorlage: ``templates.edit``.

Daten und Regeln: ``services/event_attendance_service.py``.
"""
from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.db import get_db
from app.core.permissions import P
from app.core.security import CurrentUser, get_current_user, require_any_permission, require_permission
from app.models import Circle, Event, EventAttendance, EventAttendanceReason, Participant, Protocol, Template
from app.schemas.event_attendance import (
    AttendanceCircleRef,
    AttendanceCounts,
    AttendanceProtocolRef,
    AttendanceReason,
    AttendanceRow,
    AttendanceSettingsUpdate,
    AttendanceSummaryItem,
    EventAttendanceRead,
    GuestCreate,
    MyEventItem,
    ReminderOverride,
    RsvpUpdate,
    StatusUpdate,
    TemplateAttendanceDefaults,
)
from app.services import event_attendance_service as svc
from app.services import event_rsvp_link_service as rsvp_links
from app.services import public_id_service
from app.services.event_visibility import event_read_scope
from app.services.audit_service import AuditService
from app.services.event_service import swiss_today

router = APIRouter()
audit = AuditService()

MAX_SUMMARY_IDS = 500


def _event_or_404(db: Session, user: CurrentUser, event_id: uuid.UUID) -> Event:
    event = public_id_service.get_by_public_id(db, Event, event_id, tenant_id=user.current_tenant_id)
    # Klassifizierung (K6): über der Clearance wie unbekannt - auch für Eingeladene
    if event is None or not event_read_scope(user).can_read(event):
        raise HTTPException(status_code=404, detail="Event not found")
    return event


def _require_view(db: Session, user: CurrentUser, event: Event) -> EventAttendance | None:
    """Eingeladen (eigene Zeile) oder «Sitzungen ansehen». Ohne beides dieselbe Antwort wie für
    fremde und unbekannte Termine (404, kein Existenz-Orakel); geschrieben wird erst danach."""
    mine = svc.own_row(db, event, user.user_id) if event.attendance_enabled else None
    if (mine is None or mine.no_longer_invited) and not user.can(P.MEETINGS_READ):
        if event.attendance_enabled and user.user_id in svc.invited_people(db, event):
            return None  # neu eingeladen, die Zeile entsteht beim Lesen
        raise HTTPException(status_code=404, detail="Event not found")
    return mine


def _require_manage(user: CurrentUser, event: Event) -> None:
    """Recht «Anwesenheit erfassen» oder Leitung dieses Termins (Q5)."""
    if not svc.is_event_leader(user, event):
        require_permission(user, P.ATTENDANCE_MANAGE)


def _require_without_protocol(db: Session, event: Event) -> None:
    if svc.event_protocols(db, event):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "attendance_in_protocol", "message": "Die Anwesenheit dieses Termins wird im Protokoll erfasst."},
        )


def _participant_or_404(db: Session, user: CurrentUser, participant_id: uuid.UUID) -> Participant:
    participant = public_id_service.get_by_public_id(db, Participant, participant_id, tenant_id=user.current_tenant_id)
    if participant is None:
        raise HTTPException(status_code=404, detail="Participant not found")
    return participant


def _counts(summary: svc.Summary | None) -> AttendanceCounts:
    return AttendanceCounts(**(summary.__dict__ if summary is not None else {}))


def _session_counts_allowed(user: CurrentUser, protocols: list, visible) -> bool:
    """Zahlen der Anwesenheit anderer zu einer Sitzung (K3-O2, 1.17): nur, wer jedes Protokoll des
    Termins lesen darf (Lesekreis, Stufe, Entwürfe) oder «Anwesenheit erfassen» hat - sonst bleibt
    der Termin neutral wie in «Kommende Sitzungen» (``protocols._as_slots``). Termine ohne Protokoll
    wie bisher."""
    return not protocols or user.can(P.ATTENDANCE_MANAGE) or all(visible(protocol) for protocol in protocols)


def _protocol_visibility(db: Session, user: CurrentUser):
    from app.services.access_service import AccessService

    return AccessService().protocol_visibility(db, user) if user.can(P.MEETINGS_READ) else (lambda _protocol: False)


def _protocols_by_event(db: Session, tenant_id: int | None, event_ids: list[int]) -> dict[int, list[Protocol]]:
    result: dict[int, list[Protocol]] = {}
    if not event_ids:
        return result
    for protocol in db.scalars(select(Protocol).where(Protocol.tenant_id == tenant_id, Protocol.event_id.in_(event_ids))):
        result.setdefault(protocol.event_id, []).append(protocol)
    return result


def _circle_ref(db: Session, tenant_id: int, circle_id: int | None) -> AttendanceCircleRef | None:
    if circle_id is None:
        return None
    circle = db.scalar(select(Circle).where(Circle.id == circle_id, Circle.tenant_id == tenant_id))
    return AttendanceCircleRef(id=circle.public_id, name=circle.name) if circle is not None else None


def _reasons(db: Session, rows: list) -> dict[int, EventAttendanceReason]:
    ids = [row.id for row in rows if row.rsvp == "declined" and row.id is not None]
    if not ids:
        return {}
    return {reason.attendance_id: reason for reason in db.scalars(select(EventAttendanceReason).where(EventAttendanceReason.attendance_id.in_(ids)))}


def _row(row, public: dict[int, uuid.UUID], reason: EventAttendanceReason | None) -> AttendanceRow:
    return AttendanceRow(
        participant_id=public.get(row.participant_id) if row.participant_id is not None else None,
        name=row.participant_name_snapshot, expected=row.expected, rsvp=row.rsvp, rsvp_at=row.rsvp_at, rsvp_late=row.rsvp_late,
        rsvp_channel=row.rsvp_channel, status=row.status, no_longer_invited=row.no_longer_invited,
        reason=AttendanceReason(category=reason.category, note=reason.note) if reason is not None else None,
    )


def _read(db: Session, user: CurrentUser, event: Event, mine: EventAttendance | None) -> EventAttendanceRead:
    protocols = svc.event_protocols(db, event)
    defaults = svc.defaults_for(db, event, protocols)
    # Nur lesen (SECURITY-RULES 3.1): fehlende Eingeladene erscheinen virtuell; angelegt werden die
    # Zeilen auf Schreibpfaden und im Job event_attendance_sync
    rows = svc.virtual_rows(db, event, protocols)
    manage = svc.can_manage(user, event)
    mine = next((row for row in rows if row.participant_id == user.user_id), svc.RowView.of(mine) if mine is not None else None)
    # Sitzungen: die Liste folgt der Leseregel der Protokolle (Lesekreis, Stufe, Entwürfe, zugeordnete
    # Leser) - wer das Protokoll nicht lesen darf, sieht wie bisher nur die eigene Rückmeldung.
    visible = _protocol_visibility(db, user)
    readable = [protocol for protocol in protocols if visible(protocol)]
    protocols_ok = len(readable) == len(protocols)
    list_visible = user.can(P.ATTENDANCE_MANAGE) or (protocols_ok and (
        manage or user.can(P.MEETINGS_READ)
        or (mine is not None and not mine.no_longer_invited and svc.list_visible_effective(db, event))
    ))
    # Abmeldegrund nur mit «Anwesenheit erfassen» (nicht allein über die Leitung am Termin, die sich
    # mit «Sitzungen bearbeiten» selbst eintragen liesse)
    show_reasons = user.can(P.ATTENDANCE_MANAGE)
    public = {
        item.id: item.public_id
        for item in db.execute(select(Participant.id, Participant.public_id).where(
            Participant.tenant_id == event.tenant_id, Participant.id.in_([row.participant_id for row in rows if row.participant_id is not None]),
        ))
    } if rows else {}
    reasons = _reasons(db, rows) if (show_reasons or mine is not None) else {}
    effective_deadline = svc.effective_deadline_hours(db, event, defaults)
    # Ansprechperson(en) nur, wenn die eingeladene Person nicht mehr an-/abmelden kann (gleiche Logik
    # und Quelle wie MyEventItem, Design 1.18): die Oberfläche zeigt dann «Rückmeldung nicht mehr
    # möglich · Anmeldeschluss war … · Fragen an …». Die Leitung trägt weiter nach (manage).
    member_can_respond = (
        event.attendance_closed_at is None and svc._now() < svc.starts_at(event)
        and (manage or not svc.registration_closed(event))
    )
    result = EventAttendanceRead(
        event_id=event.public_id, title=event.title, event_date=event.event_date, event_end_date=event.event_end_date,
        start_time=event.start_time, location=event.location, attendance_enabled=event.attendance_enabled,
        closed=event.attendance_closed_at is not None,
        invitation_circle=_circle_ref(db, event.tenant_id, event.invitation_circle_id),
        effective_circle=_circle_ref(db, event.tenant_id, svc.effective_circle_id(db, event, defaults)),
        default_source=defaults.source, default_label=defaults.label,
        rsvp_deadline_hours=event.rsvp_deadline_hours, effective_deadline_hours=effective_deadline,
        deadline_at=svc.deadline_at(event, effective_deadline), rsvp_deadline_at=svc.localize_deadline(event.rsvp_deadline_at),  # Schweizer Wanduhrzeit: die Oberfläche schneidet Datum und Zeit aus dem Text
        can_manage=manage, list_visible=list_visible,
        attendance_list_visible=event.attendance_list_visible,
        attendance_list_visible_effective=svc.list_visible_effective(db, event),
        **_reminder_fields(db, event),
        # Zahlen nur, wenn die Liste für diese Person sichtbar ist (Entscheid 3, 1.18: bei «nein» sieht
        # die eingeladene Person nur die eigene Zeile, auch keine Gesamtzahlen) und die Protokoll-
        # Leseregel sie zulässt (K3-O2). Manage/Leserecht erfüllen list_visible ohnehin.
        counts=_counts(svc.summary_of(rows) if (list_visible and _session_counts_allowed(user, protocols, visible)) else None),
        # Grund nur für die Leitung bzw. wer erfasst; Eingeladene sehen nur Zu-/Absagen (Q6)
        rows=[_row(row, public, reasons.get(row.id) if show_reasons else None) for row in rows] if list_visible else [],
        me=_row(mine, public, reasons.get(mine.id) if mine.id is not None else None) if mine is not None else None,
        protocols=[AttendanceProtocolRef(id=p.public_id, title=p.title, status=p.status) for p in readable],
        contact=None if member_can_respond else svc.leader_names(db, event),
        rsvp_link_enabled=bool(event.rsvp_link_enabled),
        rsvp_link_available=rsvp_links.link_available(event),
        rsvp_link_confidential=not rsvp_links.event_linkable(event),
        rsvp_link_active=rsvp_links.active_count(db, event) if manage else None,
    )
    if show_reasons and any(reason.note for reason in reasons.values()):
        # Zugriff auf Abmeldegründe nachvollziehbar (Konzept 5.2), ohne Inhalt - einziger Eintrag beim
        # Lesen, ins append-only Aktivitätsprotokoll (wie andere Zugriffsprotokolle), kein Fachzustand
        audit.log(db, action="attendance.reasons_viewed", actor=user, entity_type="event", entity_id=event.id,
                  details={"count": len(reasons)})
    return result


def _reminder_fields(db: Session, event: Event) -> dict:
    """Erinnerung an den Termin (1.19 D2): Schalter und was gilt - für die Oberfläche."""
    from app.core.swiss_date import swiss_today
    from app.models import Tenant
    from app.notifications import event_reminders

    info = event_reminders.next_reminder(db, db.get(Tenant, event.tenant_id), event, today=swiss_today())
    return {
        "reminders_off": bool(event.reminders_off), "reminder_state": info["state"], "reminder_days": info["days"],
        "reminder_audience": info["audience"], "reminder_source": info["source"],
        "reminder_next": date.fromisoformat(info["next"]) if info["next"] else None,
    }


@router.get("/events/attendance-summary", response_model=list[AttendanceSummaryItem])
def attendance_summary(
    ids: list[uuid.UUID] = Query(default=[]),
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """Zahlen je Termin für die Terminliste (ohne Namen) und die eigene Rückmeldung."""
    require_permission(user, P.MEETINGS_READ)
    internal = public_id_service.resolve_internal_ids(db, Event, ids[:MAX_SUMMARY_IDS], tenant_id=user.current_tenant_id)
    if not internal:
        return []
    events = list(db.scalars(select(Event).where(event_read_scope(user).clause(), Event.id.in_(list(internal.values())))))
    summaries = svc.summaries(db, user.current_tenant_id, [event.id for event in events])
    mine = svc.my_rows(db, user.current_tenant_id, user.user_id, [event.id for event in events])
    # Sitzungen, deren Protokoll die Person nicht lesen darf: ohne Zahlen (K3-O2)
    sessions = _protocols_by_event(db, user.current_tenant_id, [event.id for event in events])
    visible = _protocol_visibility(db, user) if sessions else None
    return [
        AttendanceSummaryItem(
            event_id=event.public_id, attendance_enabled=event.attendance_enabled, closed=event.attendance_closed_at is not None,
            counts=_counts(summaries.get(event.id) if _session_counts_allowed(user, sessions.get(event.id, []), visible) else None),
            my_rsvp=mine[event.id].rsvp if event.id in mine else None, my_status=mine[event.id].status if event.id in mine else None,
            invited=event.id in mine and not mine[event.id].no_longer_invited,
        )
        for event in events if event.attendance_enabled
    ]


@router.get("/events/{event_id}/attendance", response_model=EventAttendanceRead)
def get_event_attendance(event_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    event = _event_or_404(db, user, event_id)
    mine = _require_view(db, user, event)
    return _read(db, user, event, mine)


@router.put("/events/{event_id}/attendance/settings", response_model=EventAttendanceRead)
def put_attendance_settings(
    event_id: uuid.UUID, payload: AttendanceSettingsUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    event = _event_or_404(db, user, event_id)
    _require_manage(user, event)
    event = svc.lock_event(db, event)
    fields = payload.model_fields_set
    changes: dict = {}
    if "attendance_enabled" in fields and payload.attendance_enabled is not None and payload.attendance_enabled != event.attendance_enabled:
        if not payload.attendance_enabled and svc.event_protocols(db, event) and any(
            svc.protocol_has_attendance_block(db, protocol.id) for protocol in svc.event_protocols(db, event)
        ):
            raise HTTPException(status_code=409, detail={"code": "attendance_in_protocol", "message": "Das Protokoll erfasst die Anwesenheit."})
        if payload.attendance_enabled and event.event_category_id == svc.HOLIDAY_CATEGORY_ID:
            raise HTTPException(status_code=409, detail={"code": "attendance_holiday", "message": "Ferien und Feiertage erfassen keine Anwesenheit."})
        event.attendance_enabled = payload.attendance_enabled
        changes["attendance_enabled"] = payload.attendance_enabled
        if not payload.attendance_enabled:
            # Persönliche An-/Abmelde-Links (1.19 D1) leben beim Wiedereinschalten nicht wieder auf
            changes["rsvp_links_revoked"] = rsvp_links.revoke_for_event(db, event)
    if "invitation_circle_id" in fields:
        from app.services import reading_circle_service

        circle_id = reading_circle_service.resolve_assignable(
            db, event.tenant_id, payload.invitation_circle_id, current=event.invitation_circle_id,
        )
        if circle_id != event.invitation_circle_id:
            event.invitation_circle_id = circle_id
            changes["invitation_circle"] = circle_id
    if "rsvp_deadline_hours" in fields and payload.rsvp_deadline_hours != event.rsvp_deadline_hours:
        event.rsvp_deadline_hours = payload.rsvp_deadline_hours
        changes["rsvp_deadline_hours"] = payload.rsvp_deadline_hours
    if "rsvp_deadline_at" in fields:
        # Anmeldeschluss (Entscheid 1, 1.18): fester Zeitpunkt (lokal -> Europe/Zurich), None = kein Schluss.
        deadline = svc.localize_deadline(payload.rsvp_deadline_at)
        if deadline != event.rsvp_deadline_at:
            event.rsvp_deadline_at = deadline
            changes["rsvp_deadline_at"] = deadline.isoformat() if deadline else None
    if "attendance_list_visible" in fields and payload.attendance_list_visible != event.attendance_list_visible:
        # Sichtbarkeit der Liste pro Termin (Entscheid 3, 1.18): None = Vorgabe der Organisation.
        event.attendance_list_visible = payload.attendance_list_visible
        changes["attendance_list_visible"] = payload.attendance_list_visible
    if "reminders_off" in fields and payload.reminders_off is not None and payload.reminders_off != event.reminders_off:
        # «Für diesen Termin keine Erinnerung» (1.19 D2)
        event.reminders_off = payload.reminders_off
        changes["reminders_off"] = payload.reminders_off
    if "rsvp_link_enabled" in fields and payload.rsvp_link_enabled is not None and payload.rsvp_link_enabled != event.rsvp_link_enabled:
        # An-/Abmelden per Link (1.19 D1, R1): aus zieht die bestehenden Links zurück, damit sie beim
        # erneuten Einschalten nicht wieder gelten
        event.rsvp_link_enabled = payload.rsvp_link_enabled
        changes["rsvp_link_enabled"] = payload.rsvp_link_enabled
        if not payload.rsvp_link_enabled:
            changes["rsvp_links_revoked"] = rsvp_links.revoke_for_event(db, event)
    if changes:
        if event.attendance_closed_at is not None and set(changes) - {"attendance_enabled", "rsvp_link_enabled", "rsvp_links_revoked"}:
            raise svc._closed()
        db.add(event)
        db.flush()
        # Schreibpfad: Liste sofort nach dem neuen Kreis bzw. Schalter nachführen
        svc.sync_events(db, [event])
        audit.log(db, action="event.attendance_settings_changed", actor=user, entity_type="event", entity_id=event.id, details=changes, commit=False)
        db.commit()
    return _read(db, user, event, svc.own_row(db, event, user.user_id))


@router.post("/events/{event_id}/attendance/rsvp-links/revoke", response_model=EventAttendanceRead)
def revoke_rsvp_links(event_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Links zurückziehen» (1.19 D1): alle persönlichen An-/Abmelde-Links des Termins ungültig machen.
    Neue entstehen erst mit der nächsten Erinnerung bzw. Einladung."""
    event = _event_or_404(db, user, event_id)
    _require_manage(user, event)
    event = svc.lock_event(db, event)
    count = rsvp_links.revoke_for_event(db, event)
    audit.log(db, action="event.rsvp_links_revoked", actor=user, entity_type="event", entity_id=event.id, details={"count": count}, commit=False)
    db.commit()
    return _read(db, user, event, svc.own_row(db, event, user.user_id))


@router.post("/events/{event_id}/attendance/{participant_id}/rsvp", response_model=EventAttendanceRead)
def set_rsvp_on_behalf(
    event_id: uuid.UUID, participant_id: uuid.UUID, payload: RsvpUpdate,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Stellvertretend zu- oder absagen (Vermerk «erfasst von …», Kanal leitung)."""
    event = _event_or_404(db, user, event_id)
    _require_manage(user, event)
    participant = _participant_or_404(db, user, participant_id)
    event = svc.lock_event(db, event)
    svc.sync_rows(db, event)
    row = svc.own_row(db, event, participant.id)
    if row is None:
        raise svc._not_invited()
    svc.set_rsvp(db, event, row, payload.rsvp, actor_id=user.user_id, channel="leitung",
                 reason_category=payload.reason_category, reason_note=payload.reason_note)
    audit.log(db, action="attendance.rsvp_on_behalf", actor=user, entity_type="event", entity_id=event.id,
              details={"participant_id": participant.id, "rsvp": payload.rsvp}, commit=False)
    _refresh_protocols(db, event)
    db.commit()
    return _read(db, user, event, svc.own_row(db, event, user.user_id))


@router.post("/events/{event_id}/attendance/{participant_id}/status", response_model=EventAttendanceRead)
def set_attendance_status(
    event_id: uuid.UUID, participant_id: uuid.UUID, payload: StatusUpdate,
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Anwesenheit bei Terminen ohne Protokoll (mit Protokoll: im Protokoll erfassen)."""
    event = _event_or_404(db, user, event_id)
    _require_manage(user, event)
    _require_without_protocol(db, event)
    participant = _participant_or_404(db, user, participant_id)
    event = svc.lock_event(db, event)
    svc.sync_rows(db, event)
    if svc.own_row(db, event, participant.id) is None:
        raise svc._not_invited()
    svc.set_status(db, event, participant.id, payload.status, actor_id=user.user_id)
    db.commit()
    return _read(db, user, event, svc.own_row(db, event, user.user_id))


@router.post("/events/{event_id}/attendance/mark-present", response_model=EventAttendanceRead)
def mark_open_present(event_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Übrige auf anwesend»."""
    event = _event_or_404(db, user, event_id)
    _require_manage(user, event)
    _require_without_protocol(db, event)
    event = svc.lock_event(db, event)
    svc.sync_rows(db, event)
    svc.mark_open_present(db, event, actor_id=user.user_id)
    db.commit()
    return _read(db, user, event, svc.own_row(db, event, user.user_id))


@router.post("/events/{event_id}/attendance/guests", response_model=EventAttendanceRead)
def add_guest(event_id: uuid.UUID, payload: GuestCreate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    event = _event_or_404(db, user, event_id)
    _require_manage(user, event)
    participant = _participant_or_404(db, user, payload.participant_id)
    event = svc.lock_event(db, event)
    svc.add_guest(db, event, participant)
    audit.log(db, action="attendance.guest_added", actor=user, entity_type="event", entity_id=event.id,
              details={"participant_id": participant.id}, commit=False)
    _refresh_protocols(db, event)
    db.commit()
    return _read(db, user, event, svc.own_row(db, event, user.user_id))


@router.delete("/events/{event_id}/attendance/guests/{participant_id}", response_model=EventAttendanceRead)
def remove_guest(event_id: uuid.UUID, participant_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    event = _event_or_404(db, user, event_id)
    _require_manage(user, event)
    participant = _participant_or_404(db, user, participant_id)
    event = svc.lock_event(db, event)
    row = svc.own_row(db, event, participant.id)
    if row is None:
        raise svc._not_invited()
    svc.remove_guest(db, event, row)
    audit.log(db, action="attendance.guest_removed", actor=user, entity_type="event", entity_id=event.id,
              details={"participant_id": participant.id}, commit=False)
    _refresh_protocols(db, event)
    db.commit()
    return _read(db, user, event, svc.own_row(db, event, user.user_id))


@router.post("/events/{event_id}/attendance/close", response_model=EventAttendanceRead)
def close_attendance(event_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Anwesenheit abschliessen» (ohne Protokoll; mit Protokoll schliesst das Protokoll ab)."""
    event = _event_or_404(db, user, event_id)
    _require_manage(user, event)
    _require_without_protocol(db, event)
    event = svc.lock_event(db, event)
    svc.close(db, event, actor_id=user.user_id)
    audit.log(db, action="attendance.closed", actor=user, entity_type="event", entity_id=event.id, commit=False)
    db.commit()
    return _read(db, user, event, svc.own_row(db, event, user.user_id))


@router.post("/events/{event_id}/attendance/reopen", response_model=EventAttendanceRead)
def reopen_attendance(event_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    event = _event_or_404(db, user, event_id)
    _require_manage(user, event)
    _require_without_protocol(db, event)
    event = svc.lock_event(db, event)
    svc.reopen(db, event)
    audit.log(db, action="attendance.reopened", actor=user, entity_type="event", entity_id=event.id, commit=False)
    db.commit()
    return _read(db, user, event, svc.own_row(db, event, user.user_id))


def _refresh_protocols(db: Session, event) -> None:
    """Offene Protokolle des Termins sofort nachführen (Vermerk «abgemeldet am …» im Block)."""
    from app.services.protocol_service import ProtocolService

    for protocol in svc.event_protocols(db, event):
        if protocol.status != "abgeschlossen":
            ProtocolService().refresh_membership_blocks(db, protocol.id, commit=False, persist_attendance=True)


# ── Meine Termine (eigene Rückmeldung, Ressourcenregel «eigene Daten») ───────────────────


def _my_item(db: Session, event: Event, row, *, can_manage: bool = False) -> MyEventItem:
    # Anmeldeschluss (Entscheid 1, 1.18): als Frist angezeigt; NULL = kein Schluss.
    deadline = event.rsvp_deadline_at
    reason = db.get(EventAttendanceReason, row.id) if row.rsvp == "declined" and row.id is not None else None
    # Antworten bis zum Beginn; nach dem Anmeldeschluss nur noch die Leitung (can_manage).
    can_respond = (
        event.attendance_closed_at is None and svc._now() < svc.starts_at(event)
        and (can_manage or not svc.registration_closed(event))
    )
    return MyEventItem(
        event_id=event.public_id, title=event.title, event_date=event.event_date, event_end_date=event.event_end_date,
        start_time=event.start_time, end_time=event.end_time, location=event.location, rsvp=row.rsvp, rsvp_late=row.rsvp_late,
        status=row.status, reason=AttendanceReason(category=reason.category, note=reason.note) if reason is not None else None,
        deadline_at=deadline, can_respond=can_respond,
        # Ansprechperson nur zeigen, wenn nicht mehr geantwortet werden kann (Design 1.18)
        contact=None if can_respond else svc.leader_names(db, event),
    )


@router.get("/my/events", response_model=list[MyEventItem])
def list_my_events(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Termine, zu denen ich eingeladen bin (ab heute). Nur Eckdaten des Termins, keine Liste."""
    items = svc.my_upcoming(db, user, today=swiss_today())  # nur lesend, auch für neu Eingeladene
    return [_my_item(db, event, row, can_manage=svc.can_manage(user, event)) for event, row in items]


@router.post("/my/events/{event_id}/rsvp", response_model=MyEventItem)
def set_my_rsvp(event_id: uuid.UUID, payload: RsvpUpdate, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """«Ich komme» / «Ich komme nicht» für die eigene Person - bis zum Beginn des Termins bzw. bis zum
    Anmeldeschluss. Nach dem Anmeldeschluss trägt nur die Leitung nach (Server erzwingt die Sperre)."""
    event = _event_or_404(db, user, event_id)
    event = svc.lock_event(db, event)
    svc.sync_rows(db, event)
    row = svc.own_row(db, event, user.user_id)
    if row is None or row.no_longer_invited:
        raise svc._not_invited()
    can_manage = svc.can_manage(user, event)
    if svc._now() >= svc.starts_at(event):
        raise HTTPException(status_code=409, detail={"code": "attendance_started", "message": "Der Termin hat schon begonnen."})
    if svc.registration_closed(event) and not can_manage:
        raise HTTPException(status_code=409, detail={"code": "attendance_deadline_passed", "message": "Der Anmeldeschluss ist vorbei."})
    svc.set_rsvp(db, event, row, payload.rsvp, actor_id=user.user_id, channel="app",
                 reason_category=payload.reason_category, reason_note=payload.reason_note)
    _refresh_protocols(db, event)
    db.commit()
    return _my_item(db, event, svc.own_row(db, event, user.user_id), can_manage=can_manage)


# ── Vorgaben der Sitzungsvorlage ─────────────────────────────────────────────────────────


def _template_or_404(db: Session, user: CurrentUser, template_id: uuid.UUID) -> Template:
    template = public_id_service.get_by_public_id(db, Template, template_id, tenant_id=user.current_tenant_id)
    if template is None:
        raise HTTPException(status_code=404, detail="Template not found")
    return template


def _template_defaults(db: Session, template: Template) -> TemplateAttendanceDefaults:
    circle = _circle_ref(db, template.tenant_id, template.default_invitation_circle_id)
    return TemplateAttendanceDefaults(
        attendance_enabled_default=template.attendance_enabled_default,
        default_invitation_circle_id=circle.id if circle else None, rsvp_deadline_hours=template.rsvp_deadline_hours,
        reminder=_reminder_read(template),
    )


def _reminder_read(template: Template) -> ReminderOverride | None:
    from app.notifications import event_reminders

    found = event_reminders.override_of(template.reminder_config)
    return ReminderOverride(days=found["days"], audience=found["audience"]) if found else None


@router.get("/templates/{template_id}/attendance-defaults", response_model=TemplateAttendanceDefaults)
def get_template_attendance_defaults(template_id: uuid.UUID, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    require_any_permission(user, P.TEMPLATES_EDIT, P.ATTENDANCE_MANAGE)
    return _template_defaults(db, _template_or_404(db, user, template_id))


@router.put("/templates/{template_id}/attendance-defaults", response_model=TemplateAttendanceDefaults)
def put_template_attendance_defaults(
    template_id: uuid.UUID, payload: TemplateAttendanceDefaults, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    require_permission(user, P.TEMPLATES_EDIT)
    template = _template_or_404(db, user, template_id)
    from app.services import reading_circle_service

    circle_id = reading_circle_service.resolve_assignable(
        db, template.tenant_id, payload.default_invitation_circle_id, current=template.default_invitation_circle_id,
    )
    template.attendance_enabled_default = payload.attendance_enabled_default
    template.default_invitation_circle_id = circle_id
    template.rsvp_deadline_hours = payload.rsvp_deadline_hours
    reminder_changed = False
    if "reminder" in payload.model_fields_set:
        from app.notifications import event_reminders

        try:
            new_reminder = event_reminders.write_override(payload.reminder.days, payload.reminder.audience) if payload.reminder else None
        except ValueError as exc:
            raise HTTPException(status_code=400, detail={"code": "event_reminder_days_invalid", "message": str(exc)}) from exc
        reminder_changed = new_reminder != template.reminder_config
        template.reminder_config = new_reminder
    db.add(template)
    db.flush()
    # Kommende Termine der Vorlage gleich nachführen (Kreis der Vorlage gilt, wo am Termin keiner gesetzt ist)
    svc.sync_events(db, svc.open_events_for_template(db, template.tenant_id, template.id, today=swiss_today()))
    audit.log(db, action="template.attendance_defaults_changed", actor=user, entity_type="template", entity_id=template.id,
              details={"enabled": payload.attendance_enabled_default, "circle": circle_id, "deadline": payload.rsvp_deadline_hours,
                       **({"reminder": template.reminder_config} if reminder_changed else {})}, commit=False)
    db.commit()
    return _template_defaults(db, template)


@router.get("/attendance/circles", response_model=list[AttendanceCircleRef])
def list_invitation_circles(db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    """Kreise zur Auswahl als Einladungskreis (nur Namen, nicht archiviert)."""
    require_any_permission(user, P.ATTENDANCE_MANAGE, P.TEMPLATES_EDIT, P.TEMPLATES_MANAGE)
    rows = db.scalars(select(Circle).where(Circle.tenant_id == user.current_tenant_id, Circle.archived_at.is_(None)).order_by(Circle.name))
    return [AttendanceCircleRef(id=circle.public_id, name=circle.name) for circle in rows]


@router.get("/attendance/people", response_model=list[AttendanceCircleRef])
def list_guest_options(
    event_id: uuid.UUID = Query(...), db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    """Personen zur Auswahl als Gast (nur Namen) - für wer die Anwesenheit des Termins erfasst."""
    event = _event_or_404(db, user, event_id)
    if not svc.can_manage(user, event):
        raise HTTPException(status_code=404, detail="Event not found")
    require_any_permission(user, P.ATTENDANCE_MANAGE, P.MEETINGS_READ)
    rows = db.execute(select(Participant.public_id, Participant.display_name).where(
        Participant.tenant_id == user.current_tenant_id, Participant.is_active.is_(True),
    ).order_by(Participant.display_name))
    return [AttendanceCircleRef(id=row.public_id, name=row.display_name) for row in rows]
