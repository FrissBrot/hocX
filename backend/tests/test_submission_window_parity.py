"""Abgabenliste der Verwaltung ↔ öffentliche Abgabebox: welche Elemente heute einreichbar sind.

Die Abgabebox (abgabebox-backend/app/element_resolver.py) und SubmissionService rechnen Zeitfenster,
Zyklen, «nach dem Ende offen halten» und «geschlossen» bewusst getrennt. Beide Seiten prüfen den
gemeinsamen Katalog tests/fixtures/submission_window_parity.json (Gegenstück:
abgabebox-backend/tests/test_submission_window_parity.py). Dazu hier die Zählung der Listen-API
(Zusammenfassung ``box``) für Termine mit Zyklus, Einzelabgaben und Listen.
"""
from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.core.cycle_utils import cycle_years_for_offsets
from app.models import EventCycle, StoredFile, SubmissionAssignment, SubmissionManualElement, SubmissionUpload, SubmissionUploadFile
from app.schemas.submission import SubmissionAssignmentCreate, SubmissionLinkCreate, SubmissionManualElementWrite
from app.services.submission_link_service import SubmissionLinkService
from app.services.submission_service import SubmissionService, element_box_state, event_window
from app.services.todo_fine_service import today as swiss_today
from tests.factories import make_cycle_config, make_event, make_list_definition, make_list_entry, make_tenant
from tests.test_submission_links import _probe_as_abgabebox

CATALOG = json.loads((Path(__file__).parent / "fixtures" / "submission_window_parity.json").read_text(encoding="utf-8"))
service = SubmissionService()


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


@pytest.mark.parametrize("case", CATALOG["states"], ids=[case["name"] for case in CATALOG["states"]])
def test_element_state_matches_shared_catalog(case):
    assert element_box_state(
        window_start=_day(case["window_start"]), window_end=_day(case["window_end"]),
        today=_day(case["today"]), keep_open=case["keep_open"], closed=case["closed"], personal_only=case["personal_only"],
    ) == case["expected"]


@pytest.mark.parametrize("case", CATALOG["event_windows"], ids=[case["name"] for case in CATALOG["event_windows"]])
def test_event_window_matches_shared_catalog(case):
    event = SimpleNamespace(event_date=_day(case["event_date"]), event_end_date=_day(case["event_end_date"]))
    assignment = SimpleNamespace(offset_days_before=case["offset_before"], offset_days_after=case["offset_after"])
    assert event_window(event, assignment) == (_day(case["expected_start"]), _day(case["expected_end"]))


@pytest.mark.parametrize("case", CATALOG["cycle_years"], ids=[case["name"] for case in CATALOG["cycle_years"]])
def test_cycle_years_match_shared_catalog(case):
    assert cycle_years_for_offsets(_day(case["today"]), case["reset_month"], case["reset_day"], case["offsets"]) == set(case["expected"])


def _assignment(db, tenant, **fields) -> SubmissionAssignment:
    created = service.create_assignment(
        db, SubmissionAssignmentCreate(public_slug=f"a-{uuid.uuid4().hex[:8]}", **fields), tenant_id=tenant.id
    )
    return db.scalar(select(SubmissionAssignment).where(SubmissionAssignment.public_id == created.id))


def _box(db, assignment) -> dict:
    return service.summaries(db, [assignment])[assignment.id]["box"]


def test_events_previous_cycle_with_zero_offsets_report_expired(db):
    """Befund Prod: Termine mit Tag, Zyklus «vorheriger», Fenster 0/0 - alle Fenster vorbei. Die
    Abgabebox zeigt die Abgabe nicht; die Verwaltung zählt die Termine als abgelaufen."""
    today = swiss_today()
    tenant = make_tenant(db, "Pfadi Fenster")
    config = make_cycle_config(db, tenant.id, reset_month=today.month, reset_day=today.day)
    # Stichtag heute: der heutige Tag gehört noch zum endenden Zyklus (Start = Jahr - 1)
    current = cycle_years_for_offsets(today, config.reset_month, config.reset_day, [0]).pop()
    events = []
    for index, offset in enumerate((-40, -20, -5)):
        event = make_event(db, tenant.id, title=f"Anlass {index}", event_date=today + timedelta(days=offset))
        event.tag = "scharanlass"
        db.add(EventCycle(event_id=event.id, cycle_config_id=config.id, cycle_year=current - 1))
        events.append(event)
    # Termin des aktuellen Zyklus gehört nicht dazu (anderer Zyklus)
    other = make_event(db, tenant.id, title="Aktuell", event_date=today)
    other.tag = "scharanlass"
    db.add(EventCycle(event_id=other.id, cycle_config_id=config.id, cycle_year=current))
    db.flush()
    assignment = _assignment(
        db, tenant, title="Bilder Scharanlass", source_type="events", tag_filter="scharanlass",
        offset_days_before=0, offset_days_after=0, cycle_config_id=config.public_id, cycle_offsets=[-1],
    )
    db.add(SubmissionUpload(assignment_id=assignment.id, event_id=events[0].id, status="closed"))
    db.flush()

    box = _box(db, assignment)
    assert (box["open"], box["upcoming"], box["expired"], box["closed"]) == (0, 0, 2, 1)
    assert box["last_window_end"] == today - timedelta(days=5)
    assert service.summaries(db, [assignment])[assignment.id]["total"] == 3

    # «nach dem Ende offen halten»: wieder in der Abgabebox
    assignment.keep_open_after_end = True
    db.flush()
    box = _box(db, assignment)
    assert (box["open"], box["expired"], box["closed"]) == (2, 0, 1)


def test_events_window_in_future_reports_next_opening(db):
    today = swiss_today()
    tenant = make_tenant(db, "Pfadi Zukunft")
    for days in (10, 30):
        event = make_event(db, tenant.id, title=f"Lager {days}", event_date=today + timedelta(days=days))
        event.tag = "lager"
    db.flush()
    assignment = _assignment(
        db, tenant, title="Lagerberichte", source_type="events", tag_filter="lager", offset_days_before=3, offset_days_after=5,
    )
    box = _box(db, assignment)
    assert (box["open"], box["upcoming"], box["expired"]) == (0, 2, 0)
    assert box["next_opens_on"] == today + timedelta(days=7)


def test_manual_elements_count_each_window(db):
    today = swiss_today()
    tenant = make_tenant(db, "Pfadi Einzel")
    assignment = _assignment(
        db, tenant, title="Formulare", source_type="manual",
        manual_elements=[
            SubmissionManualElementWrite(name="Vorbei", window_end=today - timedelta(days=1)),
            SubmissionManualElementWrite(name="Offen", window_start=today, window_end=today),
            SubmissionManualElementWrite(name="Später", window_start=today + timedelta(days=2)),
        ],
    )
    box = _box(db, assignment)
    assert (box["open"], box["upcoming"], box["expired"], box["closed"]) == (1, 1, 1, 0)


def test_list_deadline_expires_all_entries(db):
    today = swiss_today()
    tenant = make_tenant(db, "Pfadi Liste")
    definition = make_list_definition(db, tenant.id)
    for index in range(2):
        make_list_entry(db, definition.id, sort_index=index, first_value={"text_value": f"Eintrag {index}"})
    assignment = _assignment(
        db, tenant, title="Liste", source_type="list", list_definition_id=definition.public_id, deadline=today - timedelta(days=1),
    )
    box = _box(db, assignment)
    assert (box["open"], box["expired"]) == (0, 2)
    assert box["last_window_end"] == today - timedelta(days=1)

    assignment.deadline = today
    db.flush()
    assert _box(db, assignment)["open"] == 2


@pytest.mark.owner_setup(reason="prüft submission_withdrawn_elements als Rolle hocx_abgabebox (SET ROLE nur als Eigentümerin)")
def test_withdrawn_element_counts_as_personal_only_like_the_abgabebox(db):
    """«Nach dem Zurückziehen nur über den persönlichen Link» (0182): die Abgabebox blendet Elemente
    mit zurückgezogener Datei aus (submission_withdrawn_elements). Die Verwaltung zählt dieselben
    Elemente als «personal_only» - geprüft gegen die Funktion selbst, als Abgabebox-Rolle."""
    tenant = make_tenant(db, "Pfadi Rückzug")
    link = SubmissionLinkService().create_link(db, SubmissionLinkCreate(name="Eltern"), tenant_id=tenant.id)
    assignment = _assignment(
        db, tenant, title="Formulare", source_type="manual", owner_resubmit_only_personal=True, link_ids=[link.id],
        manual_elements=[SubmissionManualElementWrite(name="Anmeldung"), SubmissionManualElementWrite(name="Fotos")],
    )
    extra = db.scalars(
        select(SubmissionManualElement).where(SubmissionManualElement.assignment_id == assignment.id, SubmissionManualElement.is_default.is_(False))
    ).one()
    upload = SubmissionUpload(assignment_id=assignment.id, manual_element_id=extra.id, status="submitted", submitted_at=datetime.now(UTC))
    db.add(upload)
    db.flush()
    stored = StoredFile(
        tenant_id=tenant.id, original_name="fotos.pdf", mime_type="application/pdf",
        storage_path=f"tenant-{tenant.id}/{uuid.uuid4().hex}.pdf", scan_status="clean",
    )
    db.add(stored)
    db.flush()
    db.add(SubmissionUploadFile(upload_id=upload.id, stored_file_id=stored.id, sort_index=0, withdrawn_at=datetime.now(UTC)))
    db.flush()

    rows, error = _probe_as_abgabebox(
        db, "SELECT event_id, list_entry_id, manual_element_id FROM public.submission_withdrawn_elements(:id)",
        {"id": assignment.id}, link_token=link.token,
    )
    assert error is None and {tuple(row) for row in rows} == {(None, None, extra.id)}
    box = _box(db, assignment)
    assert (box["open"], box["personal_only"]) == (1, 1)

    # Ohne die Option zeigt die Abgabebox das Element weiter
    assignment.owner_resubmit_only_personal = False
    db.flush()
    assert (_box(db, assignment)["open"], _box(db, assignment)["personal_only"]) == (2, 0)
