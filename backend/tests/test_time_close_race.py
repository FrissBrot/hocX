"""Nebenläufigkeit: Projekt abschliessen, während jemand Zeit erfasst (Verdacht 28.12.2026).

Vorher lasen ``time_service`` (Projekt offen?) und ``project_service.close`` (offene Zeit?) je ungesperrt: der Abschluss
zählte den noch nicht festgeschriebenen Entwurf nicht, die Erfassung sah das Projekt noch offen - nach beiden Commits
stand ein Entwurf am abgeschlossenen Projekt, den niemand mehr ändern oder einreichen konnte. Erwartet: wer zweitens
kommt, wartet auf die Sperre und lehnt danach ab - in beiden Reihenfolgen. Echte, getrennte Verbindungen.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.api.routes import projects as project_routes
from app.api.routes import time_tracking as routes
from app.core.db import engine
from app.core.tenant_scope import bind_system_scope
from app.models import Tenant
from app.models.project_entities import Project, ProjectType
from app.models.time_entities import TimeEntry
from app.schemas import project as project_sch
from app.schemas import time_tracking as sch
from app.services import project_service, time_service
from tests.factories import make_app_user, make_tenant
from tests.test_time_tracking import ALL, LEAD, TRACK, _user

pytestmark = pytest.mark.serial


def _session() -> Session:
    session = Session(engine)
    bind_system_scope(session, "test:setup")
    return session


@pytest.fixture
def setup():
    with _session() as db:
        tenant = make_tenant(db, "Zeit Abschluss parallel")
        anna = make_app_user(db, email=f"race-anna-{tenant.id}@example.com", tenant_id=tenant.id, role_code="writer")
        carla = make_app_user(db, email=f"race-carla-{tenant.id}@example.com", tenant_id=tenant.id, role_code="reader", first_name="Carla")
        admin = _user(tenant.id, ALL, user_id=anna.id)
        type_id = db.scalar(select(ProjectType.public_id).where(ProjectType.tenant_id == tenant.id, ProjectType.system_key == "customer_order"))
        project = project_routes.create_project(project_sch.ProjectCreate(title="Parallel", type_id=type_id, leader_id=anna.public_id),
                                                db=db, user=admin)
        activity = routes.create_activity(sch.ActivityCreate(name="Montage", rate_rappen=9000), db=db, user=admin)
        db.commit()
        values = {"tenant": tenant.id, "anna": anna.id, "carla": carla.id, "project": project.id, "activity": activity.id}
    yield values
    with _session() as cleanup:
        cleanup.execute(delete(Tenant).where(Tenant.id == values["tenant"]))
        cleanup.commit()


def _create(db: Session, values) -> None:
    user = _user(values["tenant"], TRACK, user_id=values["carla"])
    time_service.create_entry(db, user, {"project_id": values["project"], "activity_id": values["activity"],
                                         "work_date": time_service.today() - timedelta(days=1), "minutes": 45})


def _close(db: Session, values) -> None:
    user = _user(values["tenant"], LEAD, user_id=values["anna"])
    project = db.scalar(select(Project).where(Project.public_id == values["project"]))
    project_service.close(db, user, project, cancel=False, reason=None, lock_version=None)


def _close_rejected(values) -> str | None:
    """Abschluss in eigener Verbindung; Code der Ablehnung oder None (abgeschlossen)."""
    with _session() as db:
        try:
            _close(db, values)
            db.commit()
        except project_service.ProjectError as exc:
            db.rollback()
            return exc.code
    return None


def _create_rejected(values) -> str | None:
    with _session() as db:
        try:
            _create(db, values)
            db.commit()
        except time_service.TimeError as exc:
            db.rollback()
            return exc.code
    return None


def _state(values) -> tuple[str, int]:
    with _session() as db:
        project = db.scalar(select(Project).where(Project.public_id == values["project"]))
        drafts = db.scalar(select(func.count()).select_from(TimeEntry).where(
            TimeEntry.tenant_id == values["tenant"], TimeEntry.project_id == project.id, TimeEntry.status == "draft"))
        return project.status, int(drafts or 0)


def test_close_waits_for_time_being_recorded_and_refuses(setup):
    first = _session()
    try:
        _create(first, setup)
        first.flush()
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(_close_rejected, setup)
            time.sleep(1.0)  # mit Sperre wartet der Abschluss, ohne läuft er durch
            first.commit()
            code = future.result(timeout=30)
    finally:
        first.close()
    status, drafts = _state(setup)
    assert code == "time_open", f"abgeschlossen trotz Entwurf (Status {status}, Entwürfe {drafts})"
    assert (status, drafts) == ("planned", 1) or (status, drafts) == ("active", 1)


def test_recording_waits_for_close_and_refuses(setup):
    first = _session()
    try:
        _close(first, setup)
        first.flush()
        with ThreadPoolExecutor(1) as pool:
            future = pool.submit(_create_rejected, setup)
            time.sleep(1.0)
            first.commit()
            code = future.result(timeout=30)
    finally:
        first.close()
    status, drafts = _state(setup)
    assert code == "project_not_open", f"Entwurf am abgeschlossenen Projekt (Status {status}, Entwürfe {drafts})"
    assert (status, drafts) == ("closed", 0)
