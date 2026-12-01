"""Bussen-Regel mit langem Filter-Tag (Bug-Bounty 2026-12-01, pendenzen-bussen/eingaben).

Pendenzen-Tags haben keine Längengrenze, der Regelfilter kürzte seine Tags aber still auf
80 Zeichen. Wählte die Kasse einen längeren Tag aus den Vorschlägen, wurde die Regel ohne
Hinweis mit dem gekürzten Tag gespeichert und passte auf keine Pendenz mehr: keine Busse."""
from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.api.routes import todo_fines as route
from app.schemas.todo_fines import FILTER_TAG_MAX_LENGTH, TodoFineRuleFilter
from tests.test_todo_fines import _rule, _todo, setup  # noqa: F401 - setup ist ein Fixture

LONG_TAG = "Materialverantwortung Sommerlager und Herbstlager, Abteilung Wölfe und Pfadi, inkl. Zelte"


def test_rule_filter_keeps_a_long_tag_unchanged():
    assert len(LONG_TAG) > 80
    assert TodoFineRuleFilter(tags=[f"  {LONG_TAG} ", LONG_TAG.upper()]).tags == [LONG_TAG]


def test_rule_filter_rejects_absurdly_long_tags_instead_of_cutting_them():
    with pytest.raises(ValidationError):
        TodoFineRuleFilter(tags=["x" * (FILTER_TAG_MAX_LENGTH + 1)])
    assert TodoFineRuleFilter(tags=["x" * FILTER_TAG_MAX_LENGTH]).tags == ["x" * FILTER_TAG_MAX_LENGTH]


def test_rule_with_long_tag_still_fines_the_todo_carrying_it(db, setup):
    s = setup
    todo = _todo(db, s, days_late=2, tags=(LONG_TAG,))
    # Der Tag steht so in den Vorschlägen des Regelfilters
    assert LONG_TAG in route.get_filter_options(db=db, user=s["manager"]).tags

    rule = _rule(db, s, tags=(LONG_TAG,))

    assert rule.filter.tags == [LONG_TAG]
    evaluation = route.get_todo_fine(todo.public_id, db=db, user=s["manager"])
    assert evaluation.state == "ok" and evaluation.rule_id == rule.id
    assert evaluation.total > 0
