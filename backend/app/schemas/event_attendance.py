"""Anwesenheit pro Termin (1.16) - API-Formen. Abmeldegründe erscheinen nur für die Person selbst und
für wer die Anwesenheit des Termins erfasst (services/event_attendance_service.py)."""
from __future__ import annotations

import uuid
from datetime import date, datetime, time
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.base import reject_nul_characters

Rsvp = Literal["accepted", "declined"]
Status = Literal["present", "late", "excused", "absent"]
ReasonCategory = Literal["none", "work", "holiday", "health", "other"]


class AttendanceCounts(BaseModel):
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


class AttendanceReason(BaseModel):
    category: ReasonCategory
    note: str | None = None


class AttendanceRow(BaseModel):
    participant_id: uuid.UUID | None
    name: str
    expected: Literal["expected", "optional", "guest"]
    rsvp: Rsvp | None = None
    rsvp_at: datetime | None = None
    rsvp_late: bool = False
    # «erfasst von …»: Kanal der Rückmeldung (app = die Person selbst, leitung = stellvertretend)
    rsvp_channel: Literal["app", "link", "leitung"] | None = None
    status: Status | None = None
    no_longer_invited: bool = False
    reason: AttendanceReason | None = None


class AttendanceCircleRef(BaseModel):
    id: uuid.UUID
    name: str


class AttendanceProtocolRef(BaseModel):
    id: uuid.UUID
    title: str | None
    status: str


class EventAttendanceRead(BaseModel):
    event_id: uuid.UUID
    title: str
    event_date: date
    event_end_date: date | None = None
    start_time: time | None = None
    location: str | None = None
    attendance_enabled: bool
    closed: bool
    # Einstellungen am Termin (NULL = Vorgabe) und wirksame Werte
    invitation_circle: AttendanceCircleRef | None = None
    effective_circle: AttendanceCircleRef | None = None
    default_source: Literal["template", "tag"] | None = None
    default_label: str | None = None
    rsvp_deadline_hours: int | None = None
    effective_deadline_hours: int | None = None
    deadline_at: datetime | None = None
    # Anmeldeschluss am Termin (1.18, Entscheid 1): fester Zeitpunkt, NULL = kein Schluss.
    rsvp_deadline_at: datetime | None = None
    can_manage: bool = False
    # Liste «wer kommt / wer fehlt» sichtbar für MICH (Leitung, Leser des Termins bzw. Eingeladene nach Q6)
    list_visible: bool = False
    # Sichtbarkeit der Liste für alle Eingeladenen (1.18, Entscheid 3): Einstellung am Termin (NULL =
    # Vorgabe der Organisation) und der daraus wirksame Wert für den Schalter in der Oberfläche.
    attendance_list_visible: bool | None = None
    attendance_list_visible_effective: bool = True
    # Erinnerung an diesen Termin (1.19 D2): «Für diesen Termin keine Erinnerung» und was gilt
    # (org_off = Organisation hat Erinnerungen aus, event_off, on, none), Zeitpunkte und nächste
    reminders_off: bool = False
    reminder_state: Literal["org_off", "event_off", "on", "none"] = "org_off"
    reminder_days: list[int] = []
    reminder_audience: Literal["invited", "unanswered", "accepted"] = "invited"
    # Woher die Zeitpunkte stammen: Organisation, Sitzungsvorlage oder Terminart (Tag)
    reminder_source: Literal["org", "template", "tag"] = "org"
    reminder_next: date | None = None
    counts: AttendanceCounts
    rows: list[AttendanceRow] = []
    me: AttendanceRow | None = None
    protocols: list[AttendanceProtocolRef] = []
    # Ansprechperson(en) des Termins (Leitung) - nur gefüllt, wenn die eingeladene Person nicht mehr
    # an-/abmelden kann («Rückmeldung nicht mehr möglich · Fragen an …», Design 1.18). Gleiche Quelle
    # wie MyEventItem.contact (services.event_attendance_service.leader_names), kein neues Feld.
    contact: str | None = None
    # An-/Abmelden per Link (1.19 D1): Schalter am Termin, ob Links gelten können (Schalter, Anwesenheit,
    # Stufe höchstens «intern») und - nur für wer die Anwesenheit verwaltet - die Zahl aktiver Links
    rsvp_link_enabled: bool = True
    rsvp_link_available: bool = False
    rsvp_link_confidential: bool = False
    rsvp_link_active: int | None = None


class AttendanceSummaryItem(BaseModel):
    event_id: uuid.UUID
    attendance_enabled: bool
    closed: bool
    counts: AttendanceCounts
    my_rsvp: Rsvp | None = None
    my_status: Status | None = None
    invited: bool = False


class AttendanceSettingsUpdate(BaseModel):
    attendance_enabled: bool | None = None
    # NULL = Vorgabe von Sitzungsvorlage bzw. Tag (Feld weglassen = unverändert)
    invitation_circle_id: uuid.UUID | None = None
    rsvp_deadline_hours: int | None = Field(default=None, ge=0, le=8760)
    # Anmeldeschluss (1.18, Entscheid 1): fester Zeitpunkt, null = kein Schluss (Feld weglassen = unverändert).
    rsvp_deadline_at: datetime | None = None
    # Sichtbarkeit der An-/Abmeldeliste pro Termin (1.18, Entscheid 3): true/false, null = Vorgabe der
    # Organisation (Feld weglassen = unverändert).
    attendance_list_visible: bool | None = None
    # «Für diesen Termin keine Erinnerung» (1.19 D2; Feld weglassen = unverändert)
    reminders_off: bool | None = None
    # An-/Abmelden per Link (1.19 D1, R1): aus zieht zugleich alle Links des Termins zurück
    rsvp_link_enabled: bool | None = None


class RsvpUpdate(BaseModel):
    rsvp: Rsvp | None
    reason_category: ReasonCategory | None = None
    reason_note: str | None = Field(default=None, max_length=500)

    @field_validator("reason_note")
    @classmethod
    def _no_nul(cls, value: str | None) -> str | None:
        return reject_nul_characters(value)


class StatusUpdate(BaseModel):
    status: Status | None


class GuestCreate(BaseModel):
    participant_id: uuid.UUID


class MyEventItem(BaseModel):
    event_id: uuid.UUID
    title: str
    event_date: date
    event_end_date: date | None = None
    start_time: time | None = None
    end_time: time | None = None
    location: str | None = None
    rsvp: Rsvp | None = None
    rsvp_late: bool = False
    status: Status | None = None
    reason: AttendanceReason | None = None
    deadline_at: datetime | None = None
    can_respond: bool = True
    # Ansprechperson(en) des Termins (Leitung) - nur gefüllt, wenn nicht mehr geantwortet werden kann
    # («Anmeldung geschlossen · Fragen an …», Design 1.18)
    contact: str | None = None


class ReminderOverride(BaseModel):
    """Eigene Erinnerungszeitpunkte einer Sitzungsvorlage (1.19 Ausbau): ``None`` am Feld
    ``reminder`` = Vorgabe der Organisation."""

    model_config = ConfigDict(extra="forbid")

    days: list[int] = Field(min_length=1, max_length=3)
    # None = «An wen» der Organisation
    audience: str | None = None


class TemplateAttendanceDefaults(BaseModel):
    attendance_enabled_default: bool = False
    default_invitation_circle_id: uuid.UUID | None = None
    rsvp_deadline_hours: int | None = Field(default=None, ge=0, le=8760)
    # Eigene Erinnerungszeitpunkte (1.19); None = Vorgabe der Organisation. Fehlt das Feld im PUT, bleibt es.
    reminder: ReminderOverride | None = None
