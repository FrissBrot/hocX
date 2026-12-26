"""Einladung und Protokoll versenden (Roadmap D3, 1.19; Kategorie ``meeting_mail``).

Arten ``event.invitation`` (Gruppe ``meeting.invitation``) und ``protocol.sent`` (``meeting.protocol``),
je Versand eine eigene Mail (``publish(group_suffix=...)``). Beim Versand prüft der Lader alles neu:
Versand und Empfängerzeile vorhanden (gleicher Mandant), Termin nicht abgesagt bzw. Person noch
eingeladen, Protokoll für die Person noch lesbar (Entwurf nur mit «Entwürfe lesen»). Inhalte höchstens
«intern» (Kanal mail): Traktanden und PDF nur bis «intern»; darüber macht die Klassifizierung die
ganze Mail neutral (nur Link, ohne Anhang, ohne Traktandentitel).
"""
from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Event, MeetingDispatch, MeetingDispatchRecipient, Participant, Protocol, Tenant

_logger = logging.getLogger(__name__)


def _event_fields(event: Event | None) -> dict:
    if event is None:
        return {}
    return {
        "date": event.event_date.isoformat(), "start_time": event.start_time.strftime("%H:%M") if event.start_time else "",
        "location": event.location or "",
    }


def _still_invited(db: Session, event: Event, recipient_id: int, dispatch: MeetingDispatch) -> bool:
    if dispatch.is_test and dispatch.created_by == recipient_id:
        return True
    from app.services.meeting_dispatch_service import invited_ids

    return recipient_id in invited_ids(db, event)


def items_for(db: Session, notifications: list, recipient_id: int, *, base_url: str | None = None, **_) -> dict[int, dict]:
    from app.documents.providers.events import ics
    from app.notifications.email_transport import Attachment
    from app.services import meeting_dispatch_service as service
    from app.services import notification_classification

    items: dict[int, dict] = {}
    person = db.get(Participant, recipient_id)
    for notification in notifications:
        payload = notification.payload or {}
        dispatch = db.get(MeetingDispatch, payload.get("dispatch_id")) if isinstance(payload.get("dispatch_id"), int) else None
        if dispatch is None or dispatch.tenant_id != notification.tenant_id or person is None or person.tenant_id != dispatch.tenant_id:
            continue
        row = db.scalar(select(MeetingDispatchRecipient).where(
            MeetingDispatchRecipient.tenant_id == dispatch.tenant_id, MeetingDispatchRecipient.dispatch_id == dispatch.id,
            MeetingDispatchRecipient.participant_id == recipient_id,
        ))
        if row is None:
            continue
        options = dispatch.options or {}
        attachments: list = []
        item: dict = {"subject": dispatch.subject, "message": dispatch.body, "draft": dispatch.draft}
        if dispatch.kind == "invitation":
            event = db.get(Event, dispatch.event_id)
            if event is None or event.tenant_id != dispatch.tenant_id or event.is_cancelled or not _still_invited(db, event, recipient_id, dispatch):
                continue
            details = notification_classification.shows_details(service.event_level(db, event))
            item.update(title=event.title, ref=str(event.public_id), **_event_fields(event))
            if details and options.get("agenda"):
                # je Empfänger: nur wer das Protokoll lesen darf, sieht die Traktanden
                item["agenda"] = service.agenda_for(db, service.event_protocol(db, event), service._reader(db, person))
            if details and options.get("ics"):
                tenant = db.get(Tenant, event.tenant_id)
                content = ics([event], tenant_name=tenant.name if tenant else "hocX").encode("utf-8")
                attachments.append(Attachment(filename="termin.ics", content=content, content_type="text/calendar"))
                item["ics_attached"] = True
            if details and options.get("rsvp") and not dispatch.is_test:
                # Knöpfe «Ich komme / Ich komme nicht» (D1) nur für Offene; Schalter/Stufe/Frist prüft der Dienst
                from app.models import EventAttendance
                from app.services import event_rsvp_link_service

                answered = db.scalar(select(EventAttendance.rsvp).where(
                    EventAttendance.tenant_id == event.tenant_id, EventAttendance.event_id == event.id, EventAttendance.participant_id == recipient_id,
                ))
                if answered is None:
                    links = event_rsvp_link_service.mail_links(db, event, recipient_id, base_url)
                    if links:
                        item["rsvp_links"] = links
            item["url"] = f"{base_url}/" if base_url else None
        else:
            protocol = db.get(Protocol, dispatch.protocol_id)
            if protocol is None or protocol.tenant_id != dispatch.tenant_id:
                continue
            if not service.may_receive_protocol(db, person, protocol, draft=dispatch.draft or protocol.status != service.FINAL_STATUS):
                continue
            event = db.get(Event, protocol.event_id) if protocol.event_id else None
            item.update(title=protocol.title or protocol.protocol_number or "", ref=str(protocol.public_id), **_event_fields(event))
            if options.get("pdf") and not dispatch.draft:
                pdf = service.final_pdf(db, protocol, service._reader(db, person))
                if not isinstance(pdf, str):
                    attachments.append(Attachment(filename=pdf[0], content=pdf[1]))
                    item["pdf_attached"] = True
            item["url"] = f"{base_url}/protocols/{protocol.public_id}" if base_url else None
        if attachments:
            item["attachments"] = tuple(attachments)
        items[notification.id] = item
    return items
