"""Nebenläufigkeit: Job `event_attendance_sync` gegen gleichzeitige Statusänderung (Nachtlauf 2026-12-17).

`sync_open_events` führte die Liste eines Termins ohne Zeilensperre nach (die Routen sperren den
Termin mit `lock_event`). Eine Zeile ohne Rückmeldung und ohne Status einer nicht mehr eingeladenen
Person löscht der Abgleich still. Setzt die Leitung gleichzeitig deren Anwesenheit («anwesend»),
las der Job noch den alten Stand, und sein DELETE (nach dem Commit der Leitung) verwarf den frisch
gesetzten Status. Erwartet: der Job wartet auf die Sperre, sieht den Status und behält die Zeile.
"""

from __future__ import annotations

import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.core.db import engine
from app.models import Circle, CircleMember, Event, EventAttendance, Tenant
from app.services import event_attendance_service as svc
from tests.factories import make_app_user, make_event, make_tenant
from app.core.swiss_date import swiss_today


def _wait_until_blocked(timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    with engine.connect() as probe:
        while time.monotonic() < deadline:
            if probe.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted")):
                return True
            time.sleep(0.05)
    return False


def test_sync_job_keeps_status_set_by_leader_concurrently():
    with Session(engine) as setup:
        tenant = make_tenant(setup, f"Anwesenheit Job {uuid.uuid4().hex[:6]}")
        anna = make_app_user(
            setup, f"anna-{uuid.uuid4().hex[:6]}@example.com", first_name="Anna", last_name="Muster",
            tenant_id=tenant.id, role_code="reader",
        )
        circle = Circle(tenant_id=tenant.id, name="Vorstand")
        setup.add(circle)
        setup.flush()
        member = CircleMember(tenant_id=tenant.id, circle_id=circle.id, kind="user", user_id=anna.id)
        setup.add(member)
        event = make_event(setup, tenant.id, "Training", event_date=swiss_today() + timedelta(days=10), event_category_id=2)
        event.attendance_enabled = True
        event.invitation_circle_id = circle.id
        setup.flush()
        svc.sync_rows(setup, event)
        # Anna verlässt den Kreis: der nächste Abgleich löscht ihre unberührte Zeile
        setup.delete(member)
        setup.commit()
        tenant_id, event_id, anna_id = tenant.id, event.id, anna.id

    leader = Session(engine)
    pool = ThreadPoolExecutor(1)
    try:
        locked = svc.lock_event(leader, leader.get(Event, event_id))
        svc.set_status(leader, locked, anna_id, "present", actor_id=anna_id)

        def run_job() -> None:
            with Session(engine) as job:
                svc.sync_open_events(job, today=swiss_today())

        future = pool.submit(run_job)
        _wait_until_blocked()
        leader.commit()
        future.result(timeout=30)
        with Session(engine) as check:
            status = check.scalar(
                select(EventAttendance.status).where(EventAttendance.event_id == event_id, EventAttendance.participant_id == anna_id)
            )
        assert status == "present", "der Job hat die gleichzeitig gesetzte Anwesenheit verworfen"
    finally:
        leader.rollback()
        leader.close()
        pool.shutdown(wait=True)
        with Session(engine) as cleanup:
            cleanup.execute(delete(Tenant).where(Tenant.id == tenant_id))
            cleanup.commit()
