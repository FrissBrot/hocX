"""Offene, überfällige und noch nicht eröffnete Elemente je Abgabe (Liste «Offen», 1.14).

- gezählt werden nur nicht eingereichte Elemente (geprüfte Datei, Scan oder von Hand geschlossen = erledigt;
  nur infizierte Dateien zählen weiter als offen)
- Zeitfenster je Element: offen, abgelaufen (= überfällig), beginnt später (mit frühestem Beginn)
- ohne Zeitfenster bzw. mit «nach dem Ende offen halten» nie überfällig
- Termin-Abgaben ohne Offsets: alle offen; Listen-Abgaben: gemeinsamer Stichtag
- fremder Mandant: Liste leer, Einzelabruf 404
"""
from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.routes import submission_assignments as routes
from app.models import SubmissionManualElement
from app.services.submission_service import SubmissionService
from app.services.todo_fine_service import today as swiss_today
from tests.test_submission_manual_elements import _create, _upload, org  # noqa: F401 (Fixture)

service = SubmissionService()


def _outstanding(db, assignment) -> dict:
    return service.summaries(db, [assignment])[assignment.id]["outstanding"]


def _element(db, read, index: int) -> SubmissionManualElement:
    return db.scalar(select(SubmissionManualElement).where(SubmissionManualElement.public_id == read.manual_elements[index].id))


def test_counts_per_window_only_for_elements_not_yet_submitted(db, org):
    today = swiss_today()
    read, assignment = _create(db, org, [
        {"name": "Ohne Fenster"},
        {"name": "Läuft", "window_start": today - timedelta(days=2), "window_end": today + timedelta(days=2)},
        {"name": "Endet heute", "window_end": today},
        {"name": "Vorbei", "window_end": today - timedelta(days=1)},
        {"name": "Vorbei eingereicht", "window_end": today - timedelta(days=3)},
        {"name": "Vorbei geschlossen", "window_end": today - timedelta(days=3)},
        {"name": "Vorbei infiziert", "window_end": today - timedelta(days=3)},
        {"name": "Vorbei im Scan", "window_end": today - timedelta(days=3)},
        {"name": "Später", "window_start": today + timedelta(days=10)},
        {"name": "Bald", "window_start": today + timedelta(days=4), "window_end": today + timedelta(days=8)},
    ])
    _upload(db, org["tenant"].id, assignment, manual_element_id=_element(db, read, 4).id)
    service.close_element(db, assignment, f"manual-{read.manual_elements[5].id}")
    _upload(db, org["tenant"].id, assignment, manual_element_id=_element(db, read, 6).id, scan_status="infected")
    _upload(db, org["tenant"].id, assignment, manual_element_id=_element(db, read, 7).id, scan_status="pending")

    summary = service.summaries(db, [assignment])[assignment.id]
    assert summary["outstanding"] == {"open": 3, "overdue": 2, "upcoming": 2, "next_opens_on": today + timedelta(days=4), "next_closes_on": today}
    # Ergänzt den Fortschritt: erledigt + noch nicht eingereicht = alle Elemente
    done = summary["submitted"] + summary["quarantine"] + summary["closed"]
    assert done + sum(summary["outstanding"][key] for key in ("open", "overdue", "upcoming")) == summary["total"]

    # Eine Einreichung auf ein überfälliges Element nimmt es aus «überfällig»
    _upload(db, org["tenant"].id, assignment, manual_element_id=_element(db, read, 3).id)
    assert _outstanding(db, assignment)["overdue"] == 1


def test_keep_open_after_end_never_counts_overdue(db, org):
    today = swiss_today()
    _read, assignment = _create(db, org, [
        {"name": "Vorbei", "window_end": today - timedelta(days=5)},
        {"name": "Später", "window_start": today + timedelta(days=1)},
    ], keep_open_after_end=True)
    assert _outstanding(db, assignment) == {"open": 1, "overdue": 0, "upcoming": 1, "next_opens_on": today + timedelta(days=1), "next_closes_on": None}


def test_without_any_window_all_missing_elements_are_open(db, org):
    _read, assignment = _create(db, org, [{"name": "A"}, {"name": "B"}, {"name": "C"}])
    assert _outstanding(db, assignment) == {"open": 3, "overdue": 0, "upcoming": 0, "next_opens_on": None, "next_closes_on": None}
    service.close_element(db, assignment, "manual")
    assert _outstanding(db, assignment)["open"] == 2


def test_outstanding_from_windows_matches_box_rule_for_static_inputs():
    today = swiss_today()
    windows = [
        ("a", None, None),
        ("b", None, today - timedelta(days=1)),
        ("c", today + timedelta(days=3), None),
        ("d", None, today - timedelta(days=1)),
    ]
    states = {"d": {"scan": {"clean"}, "latest": "submitted"}}
    assert service.outstanding_status(windows, states, keep_open=False, today=today) == {
        "open": 1, "overdue": 1, "upcoming": 1, "next_opens_on": today + timedelta(days=3), "next_closes_on": None,
    }
    assert service.outstanding_status([], {}, keep_open=False, today=today) == {
        "open": 0, "overdue": 0, "upcoming": 0, "next_opens_on": None, "next_closes_on": None,
    }


def test_foreign_tenant_sees_no_counts(db, org):
    today = swiss_today()
    read, assignment = _create(db, org, [{"name": "Vorbei", "window_end": today - timedelta(days=1)}])
    mine = routes.get_assignment_summaries(db=db, user=org["user"])
    assert mine[str(read.id)]["outstanding"]["overdue"] == 1
    assert routes.get_assignment_summaries(db=db, user=org["other_user"]) == {}
    with pytest.raises(HTTPException) as caught:
        routes.get_assignment_summary(read.id, db=db, user=org["other_user"])
    assert caught.value.status_code == 404
