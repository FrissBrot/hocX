"""Gegenstück zu backend/tests/test_submission_window_parity.py: die Abgabebox entscheidet mit
derselben (bewusst duplizierten) Regel wie die Abgabenliste der Verwaltung, welche Elemente heute
einreichbar sind. Beide Seiten prüfen den Katalog backend/tests/fixtures/submission_window_parity.json
(im Testcontainer unter /backend/tests/fixtures eingebunden)."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

from app import element_resolver, repository

FIXTURE_PATH = Path(__file__).resolve().parents[2] / "backend" / "tests" / "fixtures" / "submission_window_parity.json"
CATALOG = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _day(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _stub(monkeypatch, *, today: date, manual=(), events=(), statuses=None):
    monkeypatch.setattr(element_resolver, "local_today", lambda: today)
    monkeypatch.setattr(repository, "latest_status_by_element", lambda db, assignment_id: statuses or {})
    monkeypatch.setattr(repository, "count_files_by_element", lambda db, assignment_id: {})
    monkeypatch.setattr(repository, "list_manual_elements", lambda db, assignment_id: list(manual))
    monkeypatch.setattr(repository, "list_events_by_tag", lambda db, **kwargs: list(events))


@pytest.mark.parametrize("case", CATALOG["states"], ids=[case["name"] for case in CATALOG["states"]])
def test_state_matches_shared_catalog(case):
    assert element_resolver.element_box_state(
        window_start=_day(case["window_start"]), window_end=_day(case["window_end"]),
        today=_day(case["today"]), keep_open=case["keep_open"], closed=case["closed"], personal_only=case["personal_only"],
    ) == case["expected"]


@pytest.mark.parametrize("case", CATALOG["states"], ids=[case["name"] for case in CATALOG["states"]])
def test_resolver_shows_exactly_the_open_elements(monkeypatch, case):
    """Nicht nur die Hilfsfunktion: der Resolver selbst liefert das Element genau bei «open»."""
    element = {"id": 7, "public_id": "p7", "is_default": False, "name": "Element",
               "window_start": _day(case["window_start"]), "window_end": _day(case["window_end"])}
    _stub(monkeypatch, today=_day(case["today"]), manual=[element],
          statuses={(None, None, 7): "closed"} if case["closed"] else {})
    # «nach dem Zurückziehen nur über den persönlichen Link» mit zurückgezogener Datei
    monkeypatch.setattr(repository, "withdrawn_elements",
                        lambda db, assignment_id: {(None, None, 7)} if case["personal_only"] else set())
    assignment = {"id": 1, "tenant_id": 1, "title": "A", "source_type": "manual", "sort_order": "date",
                  "deadline": None, "keep_open_after_end": case["keep_open"], "owner_resubmit_only_personal": True}
    shown = element_resolver.resolve_open_elements(None, assignment)
    assert bool(shown) == (case["expected"] == "open")


@pytest.mark.parametrize("case", CATALOG["event_windows"], ids=[case["name"] for case in CATALOG["event_windows"]])
def test_event_window_matches_shared_catalog(monkeypatch, case):
    event = {"id": 3, "public_id": "e3", "title": "Termin", "event_date": _day(case["event_date"]),
             "event_end_date": _day(case["event_end_date"])}
    # Heute = Fensterbeginn (bzw. Termin), offen halten: das Element erscheint und zeigt sein Fenster
    _stub(monkeypatch, today=_day(case["expected_start"]) or event["event_date"], events=[event])
    assignment = {"id": 1, "tenant_id": 1, "source_type": "events", "sort_order": "date", "tag_filter": "t",
                  "cycle_config_id": None, "offset_days_before": case["offset_before"],
                  "offset_days_after": case["offset_after"], "keep_open_after_end": True}
    [element] = element_resolver.resolve_open_elements(None, assignment)
    assert (element["window_start"], element["window_end"]) == (case["expected_start"], case["expected_end"])


@pytest.mark.parametrize("case", CATALOG["cycle_years"], ids=[case["name"] for case in CATALOG["cycle_years"]])
def test_cycle_years_match_shared_catalog(case):
    assert element_resolver._cycle_years(
        _day(case["today"]), case["reset_month"], case["reset_day"], case["offsets"]
    ) == set(case["expected"])


def test_list_deadline_passed_shows_nothing(monkeypatch):
    _stub(monkeypatch, today=date(2026, 12, 2))
    assignment = {"id": 1, "tenant_id": 1, "source_type": "list", "sort_order": "date",
                  "deadline": date(2026, 12, 1), "keep_open_after_end": False, "list_definition_id": 5}
    assert element_resolver.resolve_open_elements(None, assignment) == []
