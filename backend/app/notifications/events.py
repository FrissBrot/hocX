"""Mitteilungen zur Anwesenheit pro Termin (1.16, Kategorie «events»; App und E-Mail je nach
Einstellung der Person, Entscheid b des Nutzers):

- ``event.rescheduled``: Termin verschoben, an Eingeladene mit Rückmeldung (diese wurde zurückgesetzt).
- ``event.declined``: neue Abmeldungen, gesammelt (Wartezeit der Art) an die Leitung des Termins.

Nie mit dem Abmeldegrund. Vor dem Versand wird neu geprüft: Termin vorhanden und im Mandanten,
Empfänger noch eingeladen bzw. noch Leitung, Abmeldung noch gültig.

Klassifizierung (1.16, K6): Mail ist Kanal ``mail`` (Inhalte höchstens «intern»). Bei einem
vertraulichen Termin enthält der Eintrag weder Titel noch Datum, Ort oder den Namen der Person -
nur den Hinweis «Vertraulicher Termin» mit Link in hocX (``event_visibility.mail_shows_details``,
geprüft beim Versand, also mit der Stufe von dann)."""
from __future__ import annotations

from sqlalchemy.orm import Session

from app.models import Event, EventAttendance
from app.services.event_labels import mail_shows_details


def _event_data(event: Event) -> dict:
    if not mail_shows_details(event):
        return {"event_id": str(event.public_id), "confidential": True}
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
            data = _event_data(event)
            if data.get("confidential"):
                items[notification.id] = data  # ohne Namen und ohne «verspätet» (K6)
                continue
            items[notification.id] = {**data, "name": row.participant_name_snapshot, "late": bool(row.rsvp_late)}
    return items


def reminder_items_for(db: Session, notifications: list, recipient_id: int, *, base_url: str | None = None, **_) -> dict[int, dict]:
    """Erinnerung an Termine (``event.reminder``, Roadmap D2): beim Versand neu geprüft - Erinnerung der
    Organisation noch an, Termin nicht abgesagt/abgeschaltet/abgeschlossen und am selben Tag wie beim
    Anlegen (verschoben = neue Erinnerung), Person noch eingeladen und nicht abgemeldet."""
    from app.models import Tenant
    from app.notifications import event_reminders

    items: dict[int, dict] = {}
    for notification in notifications:
        event = db.get(Event, notification.subject_id) if notification.subject_id else None
        if event is None or event.tenant_id != notification.tenant_id or not event_reminders.eligible_event(event):
            continue
        effective = event_reminders.effective_for(db, db.get(Tenant, event.tenant_id), event)
        if not effective["enabled"]:
            continue
        payload = notification.payload or {}
        start = event.start_time.strftime("%H:%M") if event.start_time else ""
        if payload.get("date") != event.event_date.isoformat() or payload.get("start", start) != start:
            continue  # verschoben (Tag oder Zeit): die neue Erinnerung gilt
        row = db.query(EventAttendance).filter(
            EventAttendance.tenant_id == event.tenant_id, EventAttendance.event_id == event.id,
            EventAttendance.participant_id == recipient_id, EventAttendance.no_longer_invited.is_(False),
        ).first()
        # Abgemeldete nie; «An wen» gilt mit dem Stand beim Versand (wer inzwischen geantwortet hat, gehört
        # bei «nur wer noch nicht geantwortet hat» nicht mehr dazu; Zeitpunkt noch gewählt, sonst überholt)
        if row is None or not event_reminders.wants(row.rsvp, effective["audience"]):
            continue
        days = int(payload.get("days") or 0)
        if days not in effective["days"]:
            continue
        item = reminder_item(event, days=days, open_=row.rsvp is None)
        if row.rsvp is None and not item.get("confidential"):
            # Knöpfe «Ich komme / Ich komme nicht» (D1): nur für Offene; der Dienst prüft Schalter, Stufe,
            # Frist und Person selbst und legt den Link an (ohne Commit, der Versand committet)
            from app.services import event_rsvp_link_service

            links = event_rsvp_link_service.mail_links(db, event, recipient_id, base_url)
            if links:
                item["rsvp_links"] = links
        items[notification.id] = item
    return items


def reminder_item(event: Event, *, days: int, open_: bool) -> dict:
    """Eintrag einer Erinnerung für das Rendering - gemeinsam für den Versand und die Vorschau in
    den Einstellungen (eine Vorlage, kein zweites Rendering). Vertrauliche Termine nur neutral."""
    return {**_event_data(event), "days": days, "ref": str(event.public_id), "open": open_}
