"""ICS-Export des Document Studio: Termine mit Uhrzeit (Bug-Bounty 2026-12-03, dokumente/logik).

`documents/providers/events.py::ics` schrieb jeden Termin als Ganztagestermin (`VALUE=DATE`),
auch wenn Beginn und Ende erfasst sind (`event.start_time`/`end_time`). Wer die Terminliste als
Kalenderdatei exportierte und importierte, bekam die Sitzung um 19:30 als ganztägigen Eintrag -
anders als im Kalender-Abo (`calendar_feed_service.vevent_lines`), das die Uhrzeit ausgibt."""
from __future__ import annotations

from datetime import date, time

from app.documents.providers import events as event_provider
from tests.factories import make_event, make_tenant


def _content_lines(ics: str) -> list[str]:
    return ics.replace("\r\n ", "").split("\r\n")


def _timed_event(db, tenant_id: int, day: date, start: time | None, end: time | None = None, end_date: date | None = None):
    event = make_event(db, tenant_id, title="Hock", event_date=day, event_end_date=end_date)
    event.start_time = start
    event.end_time = end
    db.flush()
    return event


def test_event_with_start_and_end_time_keeps_its_time_in_swiss_time(db):
    tenant = make_tenant(db)
    summer = _timed_event(db, tenant.id, date(2026, 7, 1), time(19, 30), time(21, 0))
    winter = _timed_event(db, tenant.id, date(2026, 12, 3), time(19, 30), time(21, 0))

    lines = _content_lines(event_provider.ics([summer, winter], tenant_name="Verein"))

    # Sommerzeit UTC+2, Winterzeit UTC+1
    assert "DTSTART:20260701T173000Z" in lines
    assert "DTEND:20260701T190000Z" in lines
    assert "DTSTART:20261203T183000Z" in lines
    assert "DTEND:20261203T200000Z" in lines
    assert not any(line.startswith("DTSTART;VALUE=DATE") for line in lines)


def test_event_with_start_time_only_gets_the_feed_duration(db):
    from app.services.calendar_feed_service import TIMED_EVENT_DURATION

    tenant = make_tenant(db)
    event = _timed_event(db, tenant.id, date(2026, 12, 3), time(23, 30))

    lines = _content_lines(event_provider.ics([event], tenant_name="Verein"))

    assert "DTSTART:20261203T223000Z" in lines
    assert TIMED_EVENT_DURATION.total_seconds() == 3600
    assert "DTEND:20261203T233000Z" in lines


def test_all_day_and_multi_day_events_stay_all_day(db):
    tenant = make_tenant(db)
    all_day = _timed_event(db, tenant.id, date(2026, 6, 1), None)
    # Mehrtägig mit Uhrzeit: wie im Kalender-Abo ganztägig über alle Tage
    camp = _timed_event(db, tenant.id, date(2026, 7, 10), time(8, 0), end_date=date(2026, 7, 12))

    lines = _content_lines(event_provider.ics([all_day, camp], tenant_name="Verein"))

    assert "DTSTART;VALUE=DATE:20260601" in lines and "DTEND;VALUE=DATE:20260602" in lines
    assert "DTSTART;VALUE=DATE:20260710" in lines and "DTEND;VALUE=DATE:20260713" in lines
    assert not any(line.startswith("DTSTART:") for line in lines)
