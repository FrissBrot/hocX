"""Anmeldeschluss am Termin: Zeitpunkte am Rand des Datumsbereichs duerfen keinen 500er ausloesen."""
from __future__ import annotations

from datetime import datetime, timezone, timedelta

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from app.api.routes import event_attendance as routes
from app.schemas.event_attendance import AttendanceSettingsUpdate
from tests.test_event_attendance import _org, _user


@pytest.mark.parametrize("value", [
    datetime(1, 1, 1, tzinfo=timezone(timedelta(hours=14))),
    datetime(9999, 12, 31, 23, 59, 59, tzinfo=timezone(timedelta(hours=-12))),
    datetime(2999, 12, 31, 23, 59, 59, tzinfo=timezone(timedelta(hours=-12))),
    datetime(9999, 12, 31, 23, 59, 59),
    datetime(1, 1, 1),
])
def test_anmeldeschluss_am_datumsrand_ist_422_oder_gespeichert(db, value):
    tenant, circle, event, anna, beat, carla = _org(db)
    manager = _user(beat, "writer")
    try:
        payload = AttendanceSettingsUpdate(rsvp_deadline_at=value)
    except ValidationError:
        return  # abgelehnt wie gewuenscht
    try:
        routes.put_attendance_settings(event.public_id, payload, db=db, user=manager)
    except HTTPException as exc:
        assert exc.status_code < 500
