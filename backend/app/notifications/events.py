"""Mitteilungen zur Anwesenheit pro Termin (1.16, Kategorie «events»; App und E-Mail je nach
Einstellung der Person, Entscheid b des Nutzers):

- ``event.rescheduled``: Termin verschoben, an Eingeladene mit Rückmeldung (diese wurde zurückgesetzt).
- ``event.declined``: neue Abmeldungen, gesammelt (Wartezeit der Art) an die Leitung des Termins.

Nie mit dem Abmeldegrund. Vor dem Versand wird neu geprüft: Termin vorhanden und im Mandanten,
Empfänger noch eingeladen bzw. noch Leitung, Abmeldung noch gültig."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import Event, EventAttendance


def _event_data(event: Event) -> dict:
    return {
        "event_id": str(event.public_id), "title": event.title, "date": event.event_date.isoformat(),
        "start_time": event.start_time.strftime("%H:%M") if event.start_time else "", "location": event.location or "",
    }


def items_for(db: Session, notifications: list, recipient_id: int, **_) -> dict[int, dict]:
    items: dict[int, dict] = {}
    for notification in notifications:
        event = db.get(Event, notification.subject_id) if notification.subject_id else None
        if event is None or event.tenant_id != notification.tenant_id or event.is_cancelled:
            continue
        if notification.kind == "event.rescheduled":
            row = db.query(EventAttendance).filter(
                EventAttendance.event_id == event.id, EventAttendance.participant_id == recipient_id,
                EventAttendance.no_longer_invited.is_(False),
            ).first()
            # Überholt: nicht mehr eingeladen, oder schon neu geantwortet bzw. Termin abgeschlossen
            if row is None or row.rsvp is not None or event.attendance_closed_at is not None:
                continue
            items[notification.id] = _event_data(event)
        elif notification.kind == "event.declined":
            if recipient_id not in (event.leadership_ids or []):
                continue
            attendance_id = notification.payload.get("attendance_id")
            row = db.get(EventAttendance, attendance_id) if isinstance(attendance_id, int) else None
            if row is None or row.event_id != event.id or row.rsvp != "declined":
                continue
            items[notification.id] = {**_event_data(event), "name": row.participant_name_snapshot, "late": bool(row.rsvp_late)}
    return items
