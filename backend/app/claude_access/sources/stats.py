"""Zahlen für die Werkzeuge ``attendance_stats`` und ``stats_overview`` (hocX 1.17, Paket W).

«Zahlen rechnet hocX selbst»: Summen, Quoten und Monatswerte entstehen hier, nie im Modell.

- **Rückmeldungen und festgestellte Anwesenheit je Termin** (``event_attendance``): nur Termine, die
  ``events_list`` zeigt (Filter der Verbindung, Stufe höchstens «intern»), nur Zahlen wie die
  Terminliste der App (``GET /events/attendance-summary``). Abmeldegründe nie (eigene Tabelle ohne
  Recht für die Werkzeug-Rolle).
- **Anwesenheit aus Protokollen** (Anwesenheitsblöcke): nur Protokolle, die ``protocols_list`` zeigt
  (abgeschlossen, Leseregel, Lesekreis, Stufe, Filter der Verbindung). Je Person nur, soweit die App
  es dem gekürzten Benutzer zeigt (``own_person_key``: ohne ``reports.personal`` nur die eigene Zeile,
  ausser die Organisation macht die Statistik je Person öffentlich). Bussen und Finanzen nie.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.claude_access.context import ToolContext
from app.claude_access.sources import events as event_source
from app.claude_access.sources import protocols as protocol_source
from app.models import ElementType, Event, Protocol, ProtocolElement, ProtocolElementBlock
from app.services import event_attendance_service
from app.services.statistics_common import AttendanceCounts, aggregate_attendance, own_person_key

# Höchstens so viele Termine fliessen in die Summe eines Aufrufs (Zeitraum eingrenzen, sonst Hinweis)
MAX_EVENTS_SUMMED = 2000


@dataclass(frozen=True)
class EventAttendance:
    events: list[tuple[Event, event_attendance_service.Summary]]
    total: event_attendance_service.Summary
    event_count: int
    truncated: bool
    # Zahlen je Monat ("JJJJ-MM") über alle gezählten Termine. Eigene Zeilen («ich») bewusst nicht:
    # die Werkzeug-Rollen lesen event_attendance ohne participant_id (Migration 1610) - die eigene
    # Anwesenheit liefert stats_overview (Protokolle, zahlen.ich)
    monthly: dict | None = None


def event_attendance(db: Session, ctx: ToolContext, *, date_from: date | None, date_to: date | None, category: str | None,
                     offset: int, limit: int) -> EventAttendance:
    statement = event_source._query(ctx, event_source.ListArgs(date_from=date_from, date_to=date_to, category=category,
                                                                exclude_cancelled=True))
    empty = event_attendance_service.Summary()
    if statement is None:
        return EventAttendance(events=[], total=empty, event_count=0, truncated=False)
    statement = statement.where(Event.attendance_enabled.is_(True))
    ordered = statement.order_by(Event.event_date.asc(), Event.start_time.asc().nulls_last(), Event.id.asc())
    dated = db.execute(ordered.with_only_columns(Event.id, Event.event_date).limit(MAX_EVENTS_SUMMED + 1)).all()
    truncated = len(dated) > MAX_EVENTS_SUMMED
    dated = dated[:MAX_EVENTS_SUMMED]
    all_ids = [row.id for row in dated]
    summaries = event_attendance_service.summaries(db, ctx.tenant_id, all_ids)
    total = event_attendance_service.Summary()
    monthly: dict[str, event_attendance_service.Summary] = {}
    for row in dated:
        summary = summaries.get(row.id)
        if summary is None:
            continue
        month = monthly.setdefault(row.event_date.strftime("%Y-%m"), event_attendance_service.Summary())
        for name in total.__dataclass_fields__:
            setattr(total, name, getattr(total, name) + getattr(summary, name))
            setattr(month, name, getattr(month, name) + getattr(summary, name))
    page = list(db.scalars(ordered.offset(offset).limit(limit))) if offset < len(all_ids) else []
    return EventAttendance(events=[(event, summaries.get(event.id, event_attendance_service.Summary())) for event in page],
                           total=total, event_count=len(all_ids), truncated=truncated, monthly=dict(sorted(monthly.items())))


@dataclass(frozen=True)
class ProtocolStats:
    protocol_count: int
    monthly: dict
    total: object
    per_person: list
    everyone_visible: bool


def protocol_stats(db: Session, ctx: ToolContext, *, date_from: date, date_to: date) -> ProtocolStats | None:
    base = protocol_source._base(db, ctx)
    if base is None:
        return None
    base = base.where(Protocol.protocol_date >= date_from, Protocol.protocol_date <= date_to)
    readable = base.with_only_columns(Protocol.id).subquery()
    protocol_count = int(db.scalar(select(func.count()).select_from(readable)) or 0)
    attendance_type = db.scalar(select(ElementType.id).where(ElementType.code == "attendance"))
    blocks: list[tuple[date, dict]] = []
    if attendance_type is not None:
        blocks = [(row.protocol_date, row.configuration_snapshot_json) for row in db.execute(
            select(Protocol.protocol_date, ProtocolElementBlock.configuration_snapshot_json)
            .join(ProtocolElement, ProtocolElement.protocol_id == Protocol.id)
            .join(ProtocolElementBlock, ProtocolElementBlock.protocol_element_id == ProtocolElement.id)
            .where(Protocol.tenant_id == ctx.tenant_id, Protocol.id.in_(select(readable.c.id)),
                   ProtocolElementBlock.element_type_id == attendance_type)
            .order_by(Protocol.protocol_date, Protocol.id)
        )]
    monthly, per_participant = aggregate_attendance(blocks)
    own_key = own_person_key(db, ctx.user)
    people = [row for row in per_participant if own_key is None or row.key == own_key]
    total = AttendanceCounts()
    for counts in monthly.values():
        total.present, total.late = total.present + counts.present, total.late + counts.late
        total.excused, total.absent = total.excused + counts.excused, total.absent + counts.absent
    return ProtocolStats(protocol_count=protocol_count, monthly=dict(sorted(monthly.items())), total=total, per_person=people,
                         everyone_visible=own_key is None)
