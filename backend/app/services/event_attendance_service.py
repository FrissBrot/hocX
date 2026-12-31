"""Anwesenheit pro Termin (hocX 1.16, Pakete A1-A4; Konzept 2026-12-11, Entscheide Q1-Q12).

Eine Zeile je Person und Termin (``event_attendance``, Migration 1200) trägt zwei getrennte Angaben:

- **Rückmeldung** der Person vorab: offen · zugesagt · abgemeldet (mit Grund in
  ``event_attendance_reason``), wer/wann/Kanal, «verspätet abgemeldet» nach der Frist.
- **Anwesenheit**, an der Sitzung festgestellt: anwesend · verspätet · entschuldigt · abwesend.

Regeln (Konzept Abschnitt 2.6):
- Abgemeldet innerhalb der Frist -> Anwesenheit «entschuldigt» vorbelegt (vom System, ``status_by``
  NULL), die Protokollführung kann es ändern. Nach der Frist: Vermerk «verspätet abgemeldet»,
  Anwesenheit bleibt offen (die Leitung entscheidet, keine automatische Busse).
- Zugesagt ändert die Anwesenheit nicht.
- «Anwesenheit abschliessen» (bei Sitzungen: Protokoll abgeschlossen) sperrt die Zeilen.

Wer eingeladen ist, ergibt sich aus dem Einladungskreis (gemeinsames Objekt «Kreis» aus K2, Q2):
Kreis des Termins, sonst Vorgabe der Sitzungsvorlage (Termin mit Protokoll) bzw. des Tags
(``tenant.tag_config_json``), dazu bei Sitzungen wie bisher die Teilnehmenden der Sitzungsvorlage
(ohne «nicht in der Anwesenheit»). Die Liste wird nachgeführt, solange der Termin offen ist; wer
herausfällt, nachdem er etwas gemeldet hat oder einen Status hat, bleibt mit «nicht mehr eingeladen».

Protokoll: Der Anwesenheitsblock zeigt und bearbeitet die Zeilen des Termins. Der Block-Schnappschuss
(``attendance_entries``) bleibt als Kopie für PDF, Statistik und Dokumente und wird beim Öffnen
(``ProtocolService.refresh_membership_blocks``) aus den Zeilen geschrieben; jede Statusänderung im
Block schreibt in die Zeilen (``on_block_saved``). Eingebettete Anwesenheit in Matrix-Spalten mit
genau einem Termin gehört zu diesem Termin (Q9).

Schnittstelle für K6 (Stufe am Termin): ``event_service`` ruft nur ``apply_creation_defaults`` und
``on_event_rescheduled``; die Sichtregel liegt in ``can_view``/``can_manage`` dieses Moduls.
"""
from __future__ import annotations

import copy
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.permissions import P
from app.core.security import CurrentUser
from app.models import (
    Circle,
    CircleMember,
    ElementType,
    Event,
    EventAttendance,
    EventAttendanceReason,
    Participant,
    Protocol,
    ProtocolElement,
    ProtocolElementBlock,
    Template,
    TemplateParticipant,
    Tenant,
    UserRole,
)
from app.repositories.participant_repository import participant_eligible_on
from app.services.event_visibility import event_read_scope

TZ = ZoneInfo("Europe/Zurich")
STATUSES = ("present", "late", "excused", "absent")
RSVPS = ("accepted", "declined")
REASON_CATEGORIES = ("none", "work", "holiday", "health", "other")
# Notiz zum Abmeldegrund: automatisch gelöscht so viele Tage nach dem Termin (Q7)
NOTE_RETENTION_DAYS = 90
HOLIDAY_CATEGORY_ID = 5
# «Meine Termine»: so weit voraus
MY_EVENTS_DAYS = 180
# «Meine Termine»: Seitengrösse und Obergrenze der geprüften Termine (Schutz vor sehr grossen Mandanten)
MY_EVENTS_PAGE = 200
MY_EVENTS_SCAN_MAX = 1000


def _now() -> datetime:
    return datetime.now(UTC)


def _closed() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={"code": "attendance_closed", "message": "Die Anwesenheit dieses Termins ist abgeschlossen."},
    )


def _not_invited() -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail={"code": "attendance_not_found", "message": "Keine Einladung gefunden"})


# ── Vorgaben (Q3): Sitzungsvorlage bzw. Tag, am Termin übersteuerbar ─────────────────────────


def event_protocols(db: Session, event: Event) -> list[Protocol]:
    return list(db.scalars(
        select(Protocol).where(Protocol.tenant_id == event.tenant_id, Protocol.event_id == event.id).order_by(Protocol.id)
    ))


def _tag_entry(db: Session, event: Event) -> dict:
    if not event.tag:
        return {}
    config = db.scalar(select(Tenant.tag_config_json).where(Tenant.id == event.tenant_id)) or {}
    entry = config.get(event.tag) if isinstance(config, dict) else None
    return entry if isinstance(entry, dict) else {}


def _tag_circle_id(db: Session, tenant_id: int, raw) -> int | None:
    """Kreis aus der Tag-Vorgabe (public_id als Text) - nur im eigenen Mandanten, nicht archiviert."""
    if not isinstance(raw, str):
        return None
    try:
        public_id = uuid.UUID(raw)
    except ValueError:
        return None
    return db.scalar(select(Circle.id).where(Circle.tenant_id == tenant_id, Circle.public_id == public_id))


@dataclass
class Defaults:
    source: str | None  # "template" | "tag" | None
    label: str | None
    enabled: bool
    circle_id: int | None
    deadline_hours: int | None


def defaults_for(db: Session, event: Event, protocols: list[Protocol] | None = None) -> Defaults:
    protocols = event_protocols(db, event) if protocols is None else protocols
    if protocols:
        template = db.get(Template, protocols[0].template_id)
        if template is not None:
            return Defaults("template", template.name, bool(template.attendance_enabled_default),
                            template.default_invitation_circle_id, template.rsvp_deadline_hours)
    entry = _tag_entry(db, event)
    if entry:
        deadline = entry.get("rsvp_deadline_hours")
        return Defaults(
            "tag", event.tag, bool(entry.get("attendance")), _tag_circle_id(db, event.tenant_id, entry.get("invitation_circle_id")),
            deadline if isinstance(deadline, int) and not isinstance(deadline, bool) and deadline >= 0 else None,
        )
    return Defaults(None, None, False, None, None)


def effective_circle_id(db: Session, event: Event, defaults: Defaults | None = None) -> int | None:
    if event.invitation_circle_id is not None:
        return event.invitation_circle_id
    return (defaults or defaults_for(db, event)).circle_id


def effective_deadline_hours(db: Session, event: Event, defaults: Defaults | None = None) -> int | None:
    if event.rsvp_deadline_hours is not None:
        return event.rsvp_deadline_hours
    return (defaults or defaults_for(db, event)).deadline_hours


def starts_at(event: Event) -> datetime:
    return datetime.combine(event.event_date, event.start_time or time(0, 0), tzinfo=TZ)


def deadline_at(event: Event, hours: int | None) -> datetime | None:
    return None if hours is None else starts_at(event) - timedelta(hours=hours)


def apply_creation_defaults(db: Session, event: Event) -> None:
    """Neuer Termin ohne Protokoll: «Anwesenheit erfassen» aus der Tag-Vorgabe (ohne Commit).
    Ferien & Feiertage nie (Konzept 1.1)."""
    if event.event_category_id == HOLIDAY_CATEGORY_ID or event.attendance_enabled:
        return
    if defaults_for(db, event, protocols=[]).enabled:
        event.attendance_enabled = True
        db.add(event)


def enable_for_protocol(db: Session, protocol: Protocol, *, has_attendance_block: bool) -> None:
    """Termin eines (neuen) Protokolls: Anwesenheit an, wenn das Protokoll einen Anwesenheitsblock
    hat oder die Vorlage es vorgibt (ohne Commit). War die Anwesenheit des Termins schon (ohne
    Protokoll) abgeschlossen, öffnet ein offenes Protokoll sie wieder: mit Protokoll schliesst das
    Protokoll ab (``on_protocol_status``), sonst blieben Liste und Status im Block gesperrt."""
    event = db.get(Event, protocol.event_id)
    template = db.get(Template, protocol.template_id)
    if event is None:
        return
    if event.attendance_closed_at is not None and protocol.status != "abgeschlossen":
        reopen(db, event)
    if event.attendance_enabled:
        return
    if has_attendance_block or (template is not None and template.attendance_enabled_default):
        event.attendance_enabled = True
        db.add(event)


# ── Kreis -> Liste ─────────────────────────────────────────────────────────────────────────


def _circle_people(db: Session, tenant_id: int, circle_id: int) -> set[int]:
    members = db.execute(
        select(CircleMember.kind, CircleMember.role_id, CircleMember.user_id)
        .where(CircleMember.tenant_id == tenant_id, CircleMember.circle_id == circle_id)
    ).all()
    people = {m.user_id for m in members if m.kind == "user" and m.user_id is not None}
    role_ids = [m.role_id for m in members if m.kind == "role" and m.role_id is not None]
    if role_ids:
        people |= set(db.scalars(select(UserRole.user_id).where(UserRole.tenant_id == tenant_id, UserRole.role_id.in_(role_ids))))
    return people


def invited_people(db: Session, event: Event, protocols: list[Protocol] | None = None) -> dict[int, str]:
    """Personen-ID -> Anzeigename aller Eingeladenen am Termindatum (Ein-/Austritt beachtet)."""
    protocols = event_protocols(db, event) if protocols is None else protocols
    defaults = defaults_for(db, event, protocols)
    ids: set[int] = set()
    circle_id = effective_circle_id(db, event, defaults)
    if circle_id is not None:
        ids |= _circle_people(db, event.tenant_id, circle_id)
    template_ids = {protocol.template_id for protocol in protocols}
    if template_ids:
        ids |= set(db.scalars(
            select(TemplateParticipant.participant_id).where(
                TemplateParticipant.template_id.in_(template_ids), TemplateParticipant.exclude_from_attendance.is_(False),
            )
        ))
    if not ids:
        return {}
    # Stichtag: Datum des Protokolls (gleich dem Termin; während einer Datumsänderung im selben
    # Request führt das Protokoll), sonst das Termindatum
    as_of = protocols[0].protocol_date if protocols else event.event_date
    rows = db.execute(
        select(Participant.id, Participant.display_name).where(
            Participant.tenant_id == event.tenant_id, Participant.id.in_(ids), participant_eligible_on(as_of),
        )
    ).all()
    return {row.id: row.display_name for row in rows}


def rows_for(db: Session, event: Event) -> list[EventAttendance]:
    return list(db.scalars(
        select(EventAttendance)
        .where(EventAttendance.tenant_id == event.tenant_id, EventAttendance.event_id == event.id)
        .order_by(func.lower(EventAttendance.participant_name_snapshot), EventAttendance.id)
        .execution_options(populate_existing=True)
    ))


def _mark_changed(db: Session) -> None:
    """Merker für Aufrufer, die nur bei Änderungen committen (ProtocolService.refresh_membership_blocks)."""
    db.info["event_attendance_changed"] = True


def pop_changed(db: Session) -> bool:
    return bool(db.info.pop("event_attendance_changed", False))


def sync_rows(db: Session, event: Event, protocols: list[Protocol] | None = None) -> list[EventAttendance]:
    """Liste des Termins aus dem Einladungskreis nachführen (ohne Commit). Abgeschlossene oder
    ausgeschaltete Termine bleiben unverändert. Gleichzeitige Aufrufe: ON CONFLICT DO NOTHING."""
    if not event.attendance_enabled or event.attendance_closed_at is not None:
        return rows_for(db, event)
    invited = invited_people(db, event, protocols)
    existing = {row.participant_id: row for row in rows_for(db, event) if row.participant_id is not None}
    for participant_id, name in invited.items():
        row = existing.get(participant_id)
        if row is None:
            db.execute(insert(EventAttendance).values(
                tenant_id=event.tenant_id, event_id=event.id, participant_id=participant_id,
                participant_name_snapshot=(name or "")[:300], expected="expected",
            ).on_conflict_do_nothing())
            _mark_changed(db)
            continue
        if row.no_longer_invited or row.participant_name_snapshot != name:
            _mark_changed(db)
            row.no_longer_invited = False
            row.participant_name_snapshot = (name or "")[:300]
            row.updated_at = _now()
    for participant_id, row in existing.items():
        if participant_id in invited or row.expected == "guest":
            continue
        if row.rsvp is not None or row.status is not None:
            if not row.no_longer_invited:
                row.no_longer_invited = True
                row.updated_at = _now()
                _mark_changed(db)
        else:
            db.delete(row)
            _mark_changed(db)
    db.flush()
    return rows_for(db, event)


@dataclass
class RowView:
    """Lesesicht einer Zeile (gespeichert oder nur berechnet): GET-Routen schreiben nie (SECURITY-RULES
    3.1). Fehlende Eingeladene erscheinen virtuell, bis ein Schreibpfad oder der Job sie anlegt."""

    id: int | None
    participant_id: int | None
    participant_name_snapshot: str
    expected: str = "expected"
    rsvp: str | None = None
    rsvp_at: datetime | None = None
    rsvp_late: bool = False
    rsvp_channel: str | None = None
    status: str | None = None
    no_longer_invited: bool = False

    @classmethod
    def of(cls, row: EventAttendance, *, no_longer_invited: bool | None = None) -> RowView:
        return cls(
            id=row.id, participant_id=row.participant_id, participant_name_snapshot=row.participant_name_snapshot,
            expected=row.expected, rsvp=row.rsvp, rsvp_at=row.rsvp_at, rsvp_late=row.rsvp_late, rsvp_channel=row.rsvp_channel,
            status=row.status, no_longer_invited=row.no_longer_invited if no_longer_invited is None else no_longer_invited,
        )


def virtual_rows(db: Session, event: Event, protocols: list[Protocol] | None = None) -> list[RowView]:
    """Was ``sync_rows`` ergäbe, ohne zu schreiben: gespeicherte Zeilen plus noch nicht angelegte
    Eingeladene; wer herausgefallen ist, erscheint wie nach dem Abgleich (mit Vermerk bzw. gar nicht)."""
    stored = rows_for(db, event)
    if not event.attendance_enabled or event.attendance_closed_at is not None:
        return [RowView.of(row) for row in stored]
    invited = invited_people(db, event, protocols)
    views: list[RowView] = []
    seen: set[int] = set()
    for row in stored:
        if row.participant_id is None or row.expected == "guest":
            views.append(RowView.of(row))
        elif row.participant_id in invited:
            view = RowView.of(row, no_longer_invited=False)
            view.participant_name_snapshot = invited[row.participant_id][:300]
            views.append(view)
        elif row.rsvp is not None or row.status is not None:
            views.append(RowView.of(row, no_longer_invited=True))
        if row.participant_id is not None:
            seen.add(row.participant_id)
    for participant_id, name in invited.items():
        if participant_id not in seen:
            views.append(RowView(id=None, participant_id=participant_id, participant_name_snapshot=(name or "")[:300]))
    views.sort(key=lambda view: (view.participant_name_snapshot.lower(), view.id or 0))
    return views


def own_view(db: Session, event: Event, user_id: int) -> RowView | None:
    """Eigene Zeile (gespeichert oder virtuell), ohne zu schreiben."""
    row = own_row(db, event, user_id)
    if row is not None:
        if row.expected == "guest" or event.attendance_closed_at is not None or not event.attendance_enabled:
            return RowView.of(row)
        invited = user_id in invited_people(db, event)
        if invited:
            return RowView.of(row, no_longer_invited=False)
        return RowView.of(row, no_longer_invited=True) if (row.rsvp or row.status) else None
    if event.attendance_enabled and event.attendance_closed_at is None:
        name = invited_people(db, event).get(user_id)
        if name is not None:
            return RowView(id=None, participant_id=user_id, participant_name_snapshot=name[:300])
    return None


def sync_open_events(db: Session, *, today: date, batch: int = 500) -> int:
    """Job event_attendance_sync: Listen offener Termine mit Anwesenheit nachführen (Eintritt, Austritt,
    Rollen, Kreise, Vorgaben). Jeder Termin in eigener Transaktion, Systemkontext."""
    from app.core.error_log import record_system_error

    events = list(db.execute(
        select(Event.id).where(
            Event.attendance_enabled.is_(True), Event.attendance_closed_at.is_(None), Event.is_cancelled.is_(False),
            or_(Event.event_end_date >= today - timedelta(days=1), Event.event_date >= today - timedelta(days=1)),
        ).order_by(Event.event_date, Event.id).limit(batch)
    ).scalars())
    count = 0
    for event_id in events:
        try:
            # Zeilensperre wie in den Routen (lock_event): sonst löscht der Abgleich eine Zeile, deren
            # Status die Leitung gleichzeitig setzt, und der frische Status ginge verloren.
            event = db.scalar(
                select(Event).where(Event.id == event_id).with_for_update().execution_options(populate_existing=True)
            )
            if event is not None:
                sync_rows(db, event)
                db.commit()
                count += 1
        except Exception as exc:  # ein Termin darf den Lauf nicht abbrechen
            db.rollback()
            record_system_error(db, exc=exc)
    return count


def sync_events(db: Session, events: Iterable[Event]) -> None:
    """Schreibpfade (Einstellungen, Vorgaben, Kreise): betroffene offene Termine sofort nachführen."""
    for event in events:
        if event.attendance_enabled and event.attendance_closed_at is None:
            sync_rows(db, event)


def open_events_for_template(db: Session, tenant_id: int, template_id: int, *, today: date) -> list[Event]:
    return list(db.scalars(
        select(Event).join(Protocol, Protocol.event_id == Event.id).where(
            Event.tenant_id == tenant_id, Protocol.template_id == template_id, Event.attendance_closed_at.is_(None),
            Event.event_date >= today,
        )
    ))


def open_events_for_circle(db: Session, tenant_id: int, circle_id: int, *, today: date) -> list[Event]:
    """Offene Termine, deren Einladungskreis (gesetzt oder über die Vorlage) dieser Kreis ist."""
    via_template = select(Protocol.event_id).join(Template, Template.id == Protocol.template_id).where(
        Template.tenant_id == tenant_id, Template.default_invitation_circle_id == circle_id,
    )
    return list(db.scalars(select(Event).where(
        Event.tenant_id == tenant_id, Event.attendance_closed_at.is_(None), Event.event_date >= today,
        or_(Event.invitation_circle_id == circle_id, Event.id.in_(via_template)),
    )))


# ── Sicht und Rechte (Konzept 5.1/5.3, Q5/Q6) ─────────────────────────────────────────────


def is_event_leader(user: CurrentUser, event: Event) -> bool:
    return user.user_id in (event.leadership_ids or [])


def leader_names(db: Session, event: Event) -> str | None:
    """Namen der Leitung des Termins als Ansprechperson(en) («Fragen an …», Design 1.18). Nur Namen,
    im Mandanten des Termins aufgelöst; keine Kontaktdaten."""
    ids = [pid for pid in (event.leadership_ids or []) if pid is not None]
    if not ids:
        return None
    rows = db.execute(
        select(Participant.id, Participant.display_name).where(
            Participant.id.in_(ids), Participant.tenant_id == event.tenant_id,
        )
    ).all()
    by_id = {row.id: row.display_name for row in rows}
    names = [by_id[pid] for pid in ids if pid in by_id and by_id[pid]]
    return ", ".join(names) if names else None


def can_manage(user: CurrentUser, event: Event) -> bool:
    """Anwesenheit erfassen und stellvertretend an-/abmelden: Recht «Anwesenheit erfassen» oder als
    Leitung am Termin eingetragen (Q5)."""
    return user.can(P.ATTENDANCE_MANAGE) or is_event_leader(user, event)


def own_row(db: Session, event: Event, user_id: int) -> EventAttendance | None:
    return db.scalar(select(EventAttendance).where(
        EventAttendance.tenant_id == event.tenant_id, EventAttendance.event_id == event.id, EventAttendance.participant_id == user_id,
    ))


def list_visible_to_invited(db: Session, tenant_id: int) -> bool:
    return bool(db.scalar(select(Tenant.attendance_list_visible_to_invited).where(Tenant.id == tenant_id)))


def list_visible_effective(db: Session, event: Event) -> bool:
    """Ob Eingeladene die An-/Abmeldeliste sehen (Entscheid 3, 1.18): Einstellung am Termin, sonst die
    Vorgabe der Organisation. Serverseitig durchgesetzt in routes/event_attendance._read."""
    if event.attendance_list_visible is not None:
        return event.attendance_list_visible
    return list_visible_to_invited(db, event.tenant_id)


def registration_closed(event: Event, now: datetime | None = None) -> bool:
    """Anmeldeschluss überschritten (Entscheid 1, 1.18): nach diesem Zeitpunkt ist An-/Abmelden für
    normale Eingeladene gesperrt. NULL = kein Schluss. Die Leitung trägt weiter nach (can_manage)."""
    if event.rsvp_deadline_at is None:
        return False
    return (now or _now()) > event.rsvp_deadline_at


def localize_deadline(value: datetime | None) -> datetime | None:
    """Anmeldeschluss immer zeitzonenbehaftet in Europe/Zurich speichern (Entscheid 1, 1.18): die
    Oberfläche schickt eine lokale Wanduhrzeit; so vergleicht ``registration_closed`` aware mit aware."""
    if value is None:
        return None
    return value.replace(tzinfo=TZ) if value.tzinfo is None else value.astimezone(TZ)


# ── Rückmeldung ────────────────────────────────────────────────────────────────────────────


def _ensure_open(event: Event) -> None:
    if event.attendance_closed_at is not None:
        raise _closed()


def _ensure_enabled(event: Event) -> None:
    if not event.attendance_enabled:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={"code": "attendance_disabled", "message": "Für diesen Termin wird keine Anwesenheit erfasst."})


def lock_event(db: Session, event: Event) -> Event:
    """Zeilensperre auf dem Termin: Abschliessen und Rückmeldungen laufen nacheinander."""
    locked = db.scalar(select(Event).where(Event.id == event.id).with_for_update().execution_options(populate_existing=True))
    if locked is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Event not found")
    return locked


def _clean_note(note: str | None) -> str | None:
    cleaned = (note or "").strip()
    return cleaned[:500] or None


def set_rsvp(
    db: Session, event: Event, row: EventAttendance, rsvp: str | None, *, actor_id: int, channel: str,
    reason_category: str | None = None, reason_note: str | None = None,
) -> EventAttendance:
    """Rückmeldung setzen (ohne Commit). Abgemeldet in der Frist -> «entschuldigt» vorbelegt,
    danach «verspätet abgemeldet»; zurückgenommen -> eine vorbelegte Entschuldigung fällt weg."""
    _ensure_enabled(event)
    _ensure_open(event)
    if rsvp is not None and rsvp not in RSVPS:
        raise HTTPException(status_code=400, detail={"code": "invalid_rsvp", "message": "Ungültige Rückmeldung"})
    now = _now()
    previous = row.rsvp
    row.rsvp = rsvp
    row.rsvp_at = now if rsvp is not None else None
    row.rsvp_by = actor_id if rsvp is not None else None
    row.rsvp_channel = channel if rsvp is not None else None
    deadline = deadline_at(event, effective_deadline_hours(db, event))
    late = rsvp == "declined" and deadline is not None and now > deadline
    row.rsvp_late = late
    if rsvp == "declined" and not late and row.status in (None, "absent") and row.status_by is None:
        row.status, row.status_at, row.status_by = "excused", now, None
    elif rsvp != "declined" and previous == "declined" and row.status == "excused" and row.status_by is None:
        # Vorbelegung des Systems zurücknehmen; eine bewusst gesetzte Entschuldigung bleibt
        row.status, row.status_at = None, None
    row.updated_at = now
    reason = db.get(EventAttendanceReason, row.id)
    if rsvp == "declined":
        category = reason_category if reason_category in REASON_CATEGORIES else "none"
        note = _clean_note(reason_note)
        delete_after = (event.event_end_date or event.event_date) + timedelta(days=NOTE_RETENTION_DAYS)
        if reason is None:
            db.add(EventAttendanceReason(
                attendance_id=row.id, tenant_id=row.tenant_id, category=category, note=note, note_delete_after=delete_after,
            ))
        else:
            reason.category, reason.note, reason.note_delete_after, reason.updated_at = category, note, delete_after, now
    elif reason is not None:
        db.delete(reason)
    db.flush()
    if rsvp == "declined" and previous != "declined":
        _notify_leaders_of_decline(db, event, row)
    return row


def _notify_leaders_of_decline(db: Session, event: Event, row: EventAttendance) -> None:
    """Sammelmeldung an die Leitung des Termins (gebündelt über die Wartezeit der Art), ohne Grund."""
    from app.notifications import publish

    leaders = [pid for pid in (event.leadership_ids or []) if pid != row.participant_id]
    if not leaders:
        return
    publish(
        db, kind="event.declined", tenant_id=event.tenant_id, recipient_ids=leaders, subject_id=event.id,
        payload={"event_id": str(event.public_id), "late": bool(row.rsvp_late), "attendance_id": row.id},
        dedupe=f"{event.id}:{row.id}:{int(_now().timestamp())}",
    )


def set_status(db: Session, event: Event, participant_id: int, value: str | None, *, actor_id: int | None, name: str | None = None) -> EventAttendance:
    """Anwesenheit einer Person setzen (ohne Commit). Fehlt die Zeile (Person im Protokoll, aber nicht
    eingeladen), wird sie als Gast angelegt."""
    _ensure_open(event)
    if value is not None and value not in STATUSES:
        raise HTTPException(status_code=400, detail={"code": "invalid_status", "message": "Ungültiger Status"})
    row = own_row(db, event, participant_id)
    if row is None:
        # Person immer im Mandanten des Termins auflösen (IDs aus Block-JSON); der Name des
        # Eintrags dient nur als Schnappschuss
        current_name = db.scalar(select(Participant.display_name).where(Participant.id == participant_id, Participant.tenant_id == event.tenant_id))
        if current_name is None:
            raise _not_invited()
        name = name or current_name
        # Eingeladen, aber noch nicht angelegt (virtuelle Zeile) -> erwartet; sonst Gast
        expected = "expected" if participant_id in invited_people(db, event) else "guest"
        db.execute(insert(EventAttendance).values(
            tenant_id=event.tenant_id, event_id=event.id, participant_id=participant_id,
            participant_name_snapshot=name[:300], expected=expected,
        ).on_conflict_do_nothing())
        row = own_row(db, event, participant_id)
    if row.status != value:
        row.status, row.status_at, row.status_by = value, _now() if value else None, actor_id
        row.updated_at = _now()
        db.flush()
    return row


def mark_open_present(db: Session, event: Event, *, actor_id: int) -> int:
    _ensure_enabled(event)
    _ensure_open(event)
    count = 0
    for row in rows_for(db, event):
        if row.status is None and not row.no_longer_invited and row.participant_id is not None:
            row.status, row.status_at, row.status_by, row.updated_at = "present", _now(), actor_id, _now()
            count += 1
    db.flush()
    return count


def add_guest(db: Session, event: Event, participant: Participant) -> EventAttendance:
    _ensure_enabled(event)
    _ensure_open(event)
    db.execute(insert(EventAttendance).values(
        tenant_id=event.tenant_id, event_id=event.id, participant_id=participant.id,
        participant_name_snapshot=participant.display_name[:300], expected="guest",
    ).on_conflict_do_nothing())
    db.flush()
    return own_row(db, event, participant.id)


def remove_guest(db: Session, event: Event, row: EventAttendance) -> None:
    _ensure_open(event)
    if row.expected != "guest":
        raise HTTPException(status_code=409, detail={"code": "attendance_not_guest", "message": "Nur Gäste lassen sich entfernen."})
    db.delete(row)
    db.flush()


def close(db: Session, event: Event, *, actor_id: int | None) -> None:
    """Anwesenheit abschliessen (ohne Commit): Liste noch einmal nachführen, dann sperren."""
    _ensure_enabled(event)
    if event.attendance_closed_at is not None:
        return
    sync_rows(db, event)
    event.attendance_closed_at = _now()
    event.attendance_closed_by = actor_id
    db.add(event)
    db.flush()


def reopen(db: Session, event: Event) -> None:
    event.attendance_closed_at = None
    event.attendance_closed_by = None
    db.add(event)
    db.flush()


def on_event_rescheduled(db: Session, event: Event, previous_date: date, previous_start: time | None) -> int:
    """Termin verschoben (Q7): Rückmeldungen zurücksetzen und die Betroffenen benachrichtigen (ohne
    Commit). Abgeschlossene Termine bleiben unverändert. Liefert die Zahl zurückgesetzter Zeilen."""
    if (event.event_date, event.start_time) == (previous_date, previous_start) or event.attendance_closed_at is not None:
        return 0
    from app.services import event_rsvp_link_service

    # Persönliche Links (1.19 D1): Ablauf folgt dem neuen Datum
    event_rsvp_link_service.on_event_rescheduled(db, event)
    affected: list[int] = []
    for row in rows_for(db, event):
        # Wer aus dem Einladungskreis gefallen ist (Zeile bleibt nur als Nachweis), wird weder
        # zurückgesetzt noch benachrichtigt: er kann nicht mehr neu antworten.
        if row.rsvp is None or row.no_longer_invited:
            continue
        if row.participant_id is not None:
            affected.append(row.participant_id)
        if row.rsvp == "declined" and row.status == "excused" and row.status_by is None:
            row.status, row.status_at = None, None
        row.rsvp = row.rsvp_at = row.rsvp_by = row.rsvp_channel = None
        row.rsvp_late = False
        row.updated_at = _now()
        db.execute(delete(EventAttendanceReason).where(EventAttendanceReason.attendance_id == row.id))
    db.flush()
    if affected:
        from app.notifications import publish

        publish(
            db, kind="event.rescheduled", tenant_id=event.tenant_id, recipient_ids=affected, subject_id=event.id,
            payload={"event_id": str(event.public_id), "date": event.event_date.isoformat()},
            # Je Verschiebung eine Mitteilung: Datum/Zeit allein wiederholen sich beim Hin- und
            # Zurückschieben (A -> B -> A -> B), die zweite Verschiebung auf B ginge sonst verloren
            dedupe=f"{event.id}:{event.event_date.isoformat()}:{event.start_time}:{_now().timestamp()}",
        )
    return len(affected)


# ── Zahlen für Liste, Widget und Werkzeuge ───────────────────────────────────────────────


@dataclass
class Summary:
    invited: int = 0
    accepted: int = 0
    declined: int = 0
    open: int = 0
    present: int = 0
    late: int = 0
    excused: int = 0
    absent: int = 0
    # davon per persönlichem Link geantwortet (1.19 D1, Kanal «link»)
    via_link: int = 0


def summaries(db: Session, tenant_id: int, event_ids: Iterable[int]) -> dict[int, Summary]:
    ids = list(set(event_ids))
    if not ids:
        return {}
    result: dict[int, Summary] = {}
    rows = db.execute(
        select(EventAttendance.event_id, EventAttendance.rsvp, EventAttendance.status, EventAttendance.expected, EventAttendance.rsvp_channel)
        .where(EventAttendance.tenant_id == tenant_id, EventAttendance.event_id.in_(ids), EventAttendance.no_longer_invited.is_(False))
    ).all()
    for row in rows:
        summary = result.setdefault(row.event_id, Summary())
        summary.invited += 1
        if row.rsvp == "accepted":
            summary.accepted += 1
        elif row.rsvp == "declined":
            summary.declined += 1
        else:
            summary.open += 1
        if row.rsvp is not None and row.rsvp_channel == "link":
            summary.via_link += 1
        if row.status in STATUSES:
            setattr(summary, row.status, getattr(summary, row.status) + 1)
    return result


def summary_of(rows: Iterable) -> Summary:
    """Zahlen aus Zeilen bzw. Lesesichten (wie ``summaries``, ohne «nicht mehr eingeladen»)."""
    summary = Summary()
    for row in rows:
        if row.no_longer_invited:
            continue
        summary.invited += 1
        if row.rsvp == "accepted":
            summary.accepted += 1
        elif row.rsvp == "declined":
            summary.declined += 1
        else:
            summary.open += 1
        if row.rsvp is not None and row.rsvp_channel == "link":
            summary.via_link += 1
        if row.status in STATUSES:
            setattr(summary, row.status, getattr(summary, row.status) + 1)
    return summary


def my_rows(db: Session, tenant_id: int, user_id: int, event_ids: Iterable[int]) -> dict[int, EventAttendance]:
    ids = list(set(event_ids))
    if not ids:
        return {}
    return {row.event_id: row for row in db.scalars(select(EventAttendance).where(
        EventAttendance.tenant_id == tenant_id, EventAttendance.participant_id == user_id, EventAttendance.event_id.in_(ids),
    ))}


def my_upcoming(
    db: Session, user: CurrentUser, *, today: date, limit: int = 50, include_closed: bool = False,
) -> list[tuple[Event, RowView]]:
    """Termine, zu denen die Person eingeladen ist (ab heute, nicht abgesagt) - nur lesend: eine noch
    nicht angelegte Einladung erscheint virtuell (Zeile entsteht beim Zu-/Absagen bzw. im Job).
    ``include_closed`` nimmt zusätzlich bereits abgeschlossene Anmeldungen am/ab heute mit (Design 1.18:
    die Zeile «Anmeldung geschlossen» bleibt bis zum Terminende sichtbar)."""
    conditions = [
        # Mandant und Stufe: EventReadScope (K6) - vertrauliche Termine nur mit Clearance
        event_read_scope(user).clause(), Event.attendance_enabled.is_(True),
        Event.is_cancelled.is_(False), or_(Event.event_end_date >= today, Event.event_date >= today),
        Event.event_date <= today + timedelta(days=MY_EVENTS_DAYS),
    ]
    if not include_closed:
        conditions.append(Event.attendance_closed_at.is_(None))
    result: list[tuple[Event, RowView]] = []
    # Seitenweise: die Einladung steht erst nach der Abfrage fest. Ein festes Limit vor dem Filter
    # liesse bei vielen früheren Terminen anderer Kreise spätere Einladungen der Person ganz fehlen.
    for offset in range(0, MY_EVENTS_SCAN_MAX, MY_EVENTS_PAGE):
        page = list(db.scalars(
            select(Event).where(*conditions).order_by(Event.event_date, Event.start_time.nulls_first(), Event.id)
            .offset(offset).limit(MY_EVENTS_PAGE)
        ))
        for event in page:
            view = own_view(db, event, user.user_id)
            if view is not None and not view.no_longer_invited:
                result.append((event, view))
            if len(result) >= limit:
                return result
        if len(page) < MY_EVENTS_PAGE:
            break
    return result


# ── Protokoll: Block-Schnappschuss <-> Zeilen ─────────────────────────────────────────────


def _type_ids(db: Session) -> dict[str, int]:
    return dict(db.execute(select(ElementType.code, ElementType.id).where(ElementType.code.in_(("attendance", "matrix")))).all())


def _entry_status(entry: dict) -> str | None:
    value = entry.get("status") if isinstance(entry, dict) else None
    return value if value in STATUSES else None


def _entry_int_id(entry: dict) -> int | None:
    value = entry.get("participant_id") if isinstance(entry, dict) else None
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def block_entries(
    db: Session, event: Event, rows: list, previous_entries: list | None, excluded: set[int], *, persist: bool = False,
) -> list[dict]:
    """Schnappschuss eines Anwesenheitsblocks aus den Zeilen des Termins. Ein Status, der nur im Block
    steht (Schreibweg ohne Zeilen-Abgleich), wird übernommen statt verloren - in die Zeile nur auf
    Schreibpfaden (``persist``), beim Lesen nur in den Schnappschuss."""
    by_id = {row.participant_id: row for row in rows if row.participant_id is not None}
    if event.attendance_closed_at is None:
        for entry in previous_entries or []:
            participant_id, value = _entry_int_id(entry), _entry_status(entry)
            row = by_id.get(participant_id)
            if row is not None and row.status is None and value not in (None, "absent"):
                row.status = value
                if persist and isinstance(row, EventAttendance):
                    row.status_at = _now()
                    _mark_changed(db)
    previous_by_id = {_entry_int_id(entry): entry for entry in previous_entries or [] if isinstance(entry, dict)}
    managed = {"participant_id", "participant_name", "status", "rsvp", "rsvp_at", "rsvp_late", "no_longer_invited", "guest"}
    entries = []
    for row in rows:
        if row.participant_id is None or row.participant_id in excluded:
            continue
        if row.no_longer_invited and row.status is None and row.rsvp is None:
            continue
        # Weitere Angaben am Eintrag (z. B. Notizen des Editors) bleiben erhalten
        extra = {key: value for key, value in previous_by_id.get(row.participant_id, {}).items() if key not in managed}
        entry: dict = {**extra, "participant_id": row.participant_id, "participant_name": row.participant_name_snapshot}
        if row.status is not None:
            entry["status"] = row.status
        elif previous_by_id.get(row.participant_id, {}).get("status") == "absent":
            # Startwert «abwesend» des Blocks bleibt im Schnappschuss (wie vor 1.16); die Zeile bleibt offen
            entry["status"] = "absent"
        if row.rsvp is not None:
            entry["rsvp"] = row.rsvp
            entry["rsvp_at"] = row.rsvp_at.isoformat() if row.rsvp_at else None
            if row.rsvp_late:
                entry["rsvp_late"] = True
        if row.no_longer_invited:
            entry["no_longer_invited"] = True
        if row.expected == "guest":
            entry["guest"] = True
        entries.append(entry)
    return entries


def refresh_protocol_attendance(
    db: Session, protocol: Protocol, blocks: list[tuple[ProtocolElementBlock, str]], *, persist: bool = False,
) -> bool:
    """Anwesenheitsblöcke eines offenen Protokolls aus dem Termin schreiben (ohne Commit; Aufrufer:
    ProtocolService.refresh_membership_blocks). ``persist``: Schreibpfad (Anlegen, Abgleich,
    Abschluss) - Zeilen des Termins anlegen bzw. nachführen; sonst nur lesen (virtuelle Zeilen).
    Liefert, ob sich ein Block geändert hat."""
    event = db.get(Event, protocol.event_id)
    if event is None:
        return False
    if persist and not event.attendance_enabled and any(code == "attendance" for _block, code in blocks):
        event.attendance_enabled = True
        db.add(event)
        _mark_changed(db)
    if not event.attendance_enabled and not any(code == "attendance" for _block, code in blocks):
        rows: list = []
    elif persist:
        rows = sync_rows(db, event)
    else:
        rows = virtual_rows(db, event) if event.attendance_enabled else _template_views(db, event, protocol)
    changed = False
    for block, code in blocks:
        # Tiefe Kopie: die Matrix wird verschachtelt geändert, der Vergleich unten braucht den alten Stand
        config = copy.deepcopy(block.configuration_snapshot_json or {})
        if code == "attendance":
            excluded = {value for value in config.get("attendance_excluded_participant_ids") or [] if isinstance(value, int)}
            config["attendance_entries"] = block_entries(db, event, rows, config.get("attendance_entries"), excluded, persist=persist)
            config["attendance_from_event"] = True
        elif code == "matrix":
            _refresh_matrix(db, protocol, config, persist=persist)
        if config != (block.configuration_snapshot_json or {}):
            block.configuration_snapshot_json = config
            db.add(block)
            changed = True
    db.flush()
    return changed


def _matrix_bindings(config: dict) -> list[tuple[int, list[dict]]]:
    """(Termin-ID, eingebettete Anwesenheitsblöcke) je Matrix-Spalte mit genau einem Termin (Q9)."""
    rows = [row for row in config.get("rows") or [] if isinstance(row, dict)]
    result = []
    for column in config.get("columns") or []:
        if not isinstance(column, dict):
            continue
        cells = column.get("row_values") if isinstance(column.get("row_values"), dict) else column.get("values")
        cells = cells if isinstance(cells, dict) else {}
        event_ids: set[int] = set()
        embedded: list[dict] = []
        for row in rows:
            cell = cells.get(str(row.get("id") or ""))
            if not isinstance(cell, dict):
                continue
            if str(row.get("row_type") or "") == "event" and isinstance(cell.get("event_id"), int):
                event_ids.add(cell["event_id"])
            block = cell.get("embedded_block")
            if isinstance(block, dict) and str(block.get("element_type_id")) == "9":
                embedded.append(block)
        if embedded and len(event_ids) == 1:
            result.append((next(iter(event_ids)), embedded))
    return result


def _public_ids(db: Session, tenant_id: int, ids: Iterable[int]) -> dict[int, str]:
    ids = list(set(ids))
    if not ids:
        return {}
    return {row.id: str(row.public_id) for row in db.execute(select(Participant.id, Participant.public_id).where(
        Participant.tenant_id == tenant_id, Participant.id.in_(ids),
    ))}


def _internal_ids(db: Session, tenant_id: int, raw: Iterable) -> dict[str, int]:
    parsed: dict[str, uuid.UUID] = {}
    for value in raw:
        if isinstance(value, str):
            try:
                parsed[value] = uuid.UUID(value)
            except ValueError:
                continue
    if not parsed:
        return {}
    found = {row.public_id: row.id for row in db.execute(select(Participant.public_id, Participant.id).where(
        Participant.tenant_id == tenant_id, Participant.public_id.in_(set(parsed.values())),
    ))}
    return {raw_value: found[public] for raw_value, public in parsed.items() if public in found}


def _template_views(db: Session, event: Event, protocol: Protocol) -> list[RowView]:
    """Termin noch ohne eingeschaltete Anwesenheit (wird beim nächsten Schreibpfad eingeschaltet):
    Liste aus den Eingeladenen wie bisher, ohne zu schreiben."""
    return [RowView(id=None, participant_id=pid, participant_name_snapshot=name[:300])
            for pid, name in sorted(invited_people(db, event, [protocol]).items(), key=lambda item: item[1].lower())]


def _refresh_matrix(db: Session, protocol: Protocol, config: dict, *, persist: bool = False) -> None:
    """Eingebettete Anwesenheit einer Matrix-Spalte mit Termin aus dessen Zeilen schreiben (in place).
    Einträge tragen dort wie bisher die public UUID der Person."""
    for event_id, blocks in _matrix_bindings(config):
        event = db.scalar(select(Event).where(Event.id == event_id, Event.tenant_id == protocol.tenant_id))
        # Nur Termine, deren Anwesenheit eingeschaltet ist (Recht «Anwesenheit erfassen» bzw. Leitung
        # bzw. Bestand aus der Migration): eine Matrixzelle schaltet sie nie selbst ein
        if event is None or not event.attendance_enabled:
            continue
        rows = sync_rows(db, event) if persist else virtual_rows(db, event)
        public = _public_ids(db, protocol.tenant_id, [row.participant_id for row in rows if row.participant_id is not None])
        for block in blocks:
            embedded = dict(block.get("configuration_snapshot_json") or {})
            previous = embedded.get("attendance_entries") or []
            id_map = _internal_ids(db, protocol.tenant_id, [entry.get("participant_id") for entry in previous if isinstance(entry, dict)])
            as_int = [{**entry, "participant_id": id_map.get(entry.get("participant_id"))} for entry in previous if isinstance(entry, dict)]
            entries = block_entries(db, event, rows, as_int, set(), persist=persist)
            embedded["attendance_entries"] = [{**entry, "participant_id": public.get(entry["participant_id"])} for entry in entries if entry["participant_id"] in public]
            embedded["attendance_from_event"] = True
            block["configuration_snapshot_json"] = embedded


def _status_changes(previous: list | None, current: list | None, resolve) -> dict[int, tuple[str | None, str]]:
    """Personen-ID -> (neuer Status, Name) für jeden geänderten Eintrag."""
    before = {resolve(entry): _entry_status(entry) for entry in previous or [] if isinstance(entry, dict)}
    changes = {}
    for entry in current or []:
        if not isinstance(entry, dict):
            continue
        participant_id = resolve(entry)
        if participant_id is None:
            continue
        value = _entry_status(entry)
        if participant_id not in before and value is None:
            continue
        if participant_id not in before or before[participant_id] != value:
            name = entry.get("participant_name")
            changes[participant_id] = (value, name if isinstance(name, str) else "")
    return changes


def _apply_changes(db: Session, event: Event, changes: dict[int, tuple[str | None, str]], actor_id: int | None) -> None:
    if not changes or event.attendance_closed_at is not None:
        return
    if not event.attendance_enabled:
        # Eigener Termin des Protokolls: der Anwesenheitsblock schaltet die Erfassung ein
        event.attendance_enabled = True
        db.add(event)
    for participant_id, (value, name) in changes.items():
        set_status(db, event, participant_id, value, actor_id=actor_id, name=name or None)


def on_block_saved(db: Session, protocol: Protocol, block: ProtocolElementBlock, previous_config: dict | None, actor_id: int | None) -> None:
    """Gespeicherter Block (Editor, Matrixzellen, Einzelklick): geänderte Status in die Zeilen des
    Termins schreiben (ohne Commit)."""
    codes = _type_ids(db)
    config = block.configuration_snapshot_json or {}
    previous_config = previous_config or {}
    if block.element_type_id == codes.get("attendance"):
        event = db.get(Event, protocol.event_id)
        if event is not None:
            changes = _status_changes(previous_config.get("attendance_entries"), config.get("attendance_entries"), _entry_int_id)
            _apply_changes(db, event, changes, actor_id)
    elif block.element_type_id == codes.get("matrix"):
        previous = {event_id: blocks for event_id, blocks in _matrix_bindings(previous_config)}
        for event_id, blocks in _matrix_bindings(config):
            event = db.scalar(select(Event).where(Event.id == event_id, Event.tenant_id == protocol.tenant_id))
            if event is None or not event.attendance_enabled:
                continue
            before = [entry for item in previous.get(event_id, []) for entry in (item.get("configuration_snapshot_json") or {}).get("attendance_entries") or []]
            after = [entry for item in blocks for entry in (item.get("configuration_snapshot_json") or {}).get("attendance_entries") or []]
            id_map = _internal_ids(db, protocol.tenant_id, [e.get("participant_id") for e in before + after if isinstance(e, dict)])
            changes = _status_changes(before, after, lambda entry: id_map.get(entry.get("participant_id")))
            _apply_changes(db, event, changes, actor_id)


def protocol_has_attendance_block(db: Session, protocol_id: int) -> bool:
    attendance_id = _type_ids(db).get("attendance")
    if attendance_id is None:
        return False
    return db.scalar(
        select(ProtocolElementBlock.id)
        .join(ProtocolElement, ProtocolElement.id == ProtocolElementBlock.protocol_element_id)
        .where(ProtocolElement.protocol_id == protocol_id, ProtocolElementBlock.element_type_id == attendance_id)
        .limit(1)
    ) is not None


def on_protocol_status(db: Session, protocol: Protocol, previous_status: str, new_status: str) -> None:
    """Protokoll abgeschlossen -> Anwesenheit des Termins abgeschlossen, sobald alle seine Protokolle
    abgeschlossen sind; wieder geöffnet -> Termin wieder offen (ohne Commit)."""
    event = db.get(Event, protocol.event_id)
    if event is None or not event.attendance_enabled:
        return
    if new_status == "abgeschlossen":
        others_open = db.scalar(select(Protocol.id).where(
            Protocol.event_id == event.id, Protocol.id != protocol.id, Protocol.status != "abgeschlossen",
        ).limit(1))
        if others_open is None:
            event.attendance_closed_at = _now()
            event.attendance_closed_by = None
            db.add(event)
    elif previous_status == "abgeschlossen" and event.attendance_closed_at is not None:
        reopen(db, event)


def record_excused_by_leader(db: Session, protocol: Protocol, participant_id: int, excused: bool, actor_id: int | None) -> None:
    """Widget «Nächste Sitzung» (stellvertretend): schreibt neu die Rückmeldung (abgemeldet durch die
    Leitung) und den Status in die Zeile (ohne Commit)."""
    event = db.get(Event, protocol.event_id)
    if event is None or event.attendance_closed_at is not None:
        return
    if not event.attendance_enabled:
        event.attendance_enabled = True
        db.add(event)
    row = own_row(db, event, participant_id) or set_status(db, event, participant_id, None, actor_id=actor_id)
    now = _now()
    if excused:
        row.rsvp, row.rsvp_at, row.rsvp_by, row.rsvp_channel, row.rsvp_late = "declined", now, actor_id, "leitung", False
    elif row.rsvp == "declined":
        row.rsvp = row.rsvp_at = row.rsvp_by = row.rsvp_channel = None
        row.rsvp_late = False
    row.status, row.status_at, row.status_by = ("excused" if excused else "absent"), now, actor_id
    row.updated_at = now
    db.flush()


def purge_expired_notes(db: Session, *, today: date) -> int:
    """Notizen zu Abmeldegründen nach Ablauf der Frist löschen (Kategorie bleibt). Job, Systemkontext."""
    result = db.execute(
        EventAttendanceReason.__table__.update()
        .where(EventAttendanceReason.note.is_not(None), EventAttendanceReason.note_delete_after <= today)
        .values(note=None, updated_at=_now())
    )
    return int(result.rowcount or 0)


def statistics_rows(
    db: Session, tenant_id: int, bounds: tuple[date, date] | None, *, max_level: int | None = None,
) -> list[tuple[date, dict]]:
    """Abgeschlossene Termine OHNE Protokoll als Statistik-Blöcke (Konzept 4.4): erwartete Personen
    ohne Status zählen als abwesend (E6 b), Gäste und Freiwillige nur mit Status. Termine mit
    Protokoll zählen weiter über den Block-Schnappschuss (gleiche Zahlen wie vor 1.16).
    ``max_level``: Clearance der Person (K6: Termine darüber fehlen auch in Zählungen); None = alle."""
    conditions = [
        Event.tenant_id == tenant_id, Event.attendance_enabled.is_(True), Event.attendance_closed_at.is_not(None),
        Event.is_cancelled.is_(False), Event.event_category_id != HOLIDAY_CATEGORY_ID,
        ~select(Protocol.id).where(Protocol.event_id == Event.id).exists(),
    ]
    if max_level is not None:
        from app.services.content_access import effective_level_expr

        conditions.append(effective_level_expr(Event) <= max_level)
    if bounds is not None:
        conditions += [Event.event_date >= bounds[0], Event.event_date <= bounds[1]]
    events = list(db.execute(select(Event.id, Event.event_date).where(*conditions).order_by(Event.event_date, Event.id)).all())
    if not events:
        return []
    by_event: dict[int, list[dict]] = {event.id: [] for event in events}
    for row in db.scalars(select(EventAttendance).where(
        EventAttendance.tenant_id == tenant_id, EventAttendance.event_id.in_(list(by_event)),
    )):
        # Nicht mehr Eingeladene zählen nur mit erfasstem Status (wie im Block-Schnappschuss, der die
        # Zeile mit Status behält); ohne Status waren sie nicht mehr erwartet
        if row.status is None and (row.expected != "expected" or row.no_longer_invited):
            continue
        entry = {"participant_id": row.participant_id, "participant_name": row.participant_name_snapshot}
        if row.status is not None:
            entry["status"] = row.status
        by_event[row.event_id].append(entry)
    return [(event.event_date, {"attendance_entries": by_event[event.id]}) for event in events]
