"""Rückmeldungen auswerten (hocX 1.19, QW6, Analyse Q2): Daumen runter mit festem Grund-Code (kein Freitext),
Auswertung je Pfad, Ergebnis und Stufe in der Plattform-Konsole - nur Zahlen."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.api.routes import assistant as routes
from app.assistant import metrics, service
from app.models import AssistantQuestion
from tests.test_assistant_a1 import _ready, _user, fake_provider  # noqa: F401 - Fixture und Helfer


def test_reason_only_with_thumbs_down_and_only_fixed_codes(db, fake_provider):  # noqa: F811
    tenant, person = _ready(db)
    result = service.ask(db, _user(db, person), question="Danke", area="todos", locale="de")
    assert service.record_feedback(db, _user(db, person), result.question_id, -1, "incomplete")
    row = db.scalar(select(AssistantQuestion).where(AssistantQuestion.public_id == result.question_id))
    assert (row.feedback, row.feedback_reason) == (-1, "incomplete")
    with pytest.raises(ValueError):
        service.record_feedback(db, _user(db, person), result.question_id, 1, "wrong")
    with pytest.raises(ValueError):
        service.record_feedback(db, _user(db, person), result.question_id, -1, "mein eigener Text")
    # Daumen hoch löscht den Grund
    assert service.record_feedback(db, _user(db, person), result.question_id, 1)
    db.refresh(row)
    assert (row.feedback, row.feedback_reason) == (1, None)
    # Route: Freitext und Grund zu Daumen hoch werden abgelehnt
    with pytest.raises(ValidationError):
        routes.FeedbackRequest(question_id=result.question_id, value=-1, reason="frei")


def test_breakdown_by_path_outcome_and_stage(db, fake_provider):  # noqa: F811
    tenant, person = _ready(db)
    since = datetime.now(UTC) - timedelta(minutes=5)
    first = service.ask(db, _user(db, person), question="Danke", area="todos", locale="de")
    second = service.ask(db, _user(db, person), question="Merci", area="todos", locale="de")
    service.record_feedback(db, _user(db, person), first.question_id, -1, "wrong")
    service.record_feedback(db, _user(db, person), second.question_id, 1)
    db.flush()
    for _ in range(metrics.MIN_CELL):
        service.ask(db, _user(db, person), question="Danke", area="todos", locale="de")
    rows = metrics.feedback_breakdown(db, since=since)
    greeting = next(row for row in rows if row["path"] == "rule" and row["outcome"] == "greeting")
    assert greeting["questions"] >= 2 and greeting["up"] >= 1 and greeting["down"] >= 1 and greeting["reasons"]["wrong"] >= 1
    assert set(greeting) == {"path", "outcome", "stage", "questions", "up", "down", "reasons"}


def test_small_cells_are_merged(db, fake_provider):  # noqa: F811
    tenant, person = _ready(db)
    since = datetime.now(UTC) - timedelta(seconds=1)
    service.ask(db, _user(db, person), question="Danke", area="todos", locale="de")
    db.flush()
    rows = metrics.feedback_breakdown(db, since=since)
    assert all(row["questions"] >= metrics.MIN_CELL or row["path"] == "other" for row in rows)


def test_feedback_route_by_period_only_numbers(db, fake_provider):  # noqa: F811
    """Design Nr. 119: Reiter «Rückmeldungen» lädt den Zeitraum selbst (7/30/90 Tage), nur Zahlen."""
    from app.api.routes import admin_assistant

    tenant, person = _ready(db)
    result = service.ask(db, _user(db, person), question="Danke", area="todos", locale="de")
    service.record_feedback(db, _user(db, person), result.question_id, -1, "slow")
    db.flush()
    body = admin_assistant.get_assistant_feedback(days=7, db=db, admin=None)
    assert body["days"] == 7 and body["down"] >= 1
    assert set(body) == {"days", "up", "down", "rows"}
    assert all(set(row) == {"path", "outcome", "stage", "questions", "up", "down", "reasons"} for row in body["rows"])
