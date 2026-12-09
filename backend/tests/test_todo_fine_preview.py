"""Bussen-Vorschau im Pendenz-Dialog (1.11, ``fine_preview`` an GET/POST /protocol-todos/{id}/fine).

Die Stufen kommen aus derselben Rechnung, die beim Erledigen einfriert: was die Vorschau für
einen Tag zeigt, ist genau die Busse, die beim Erledigen an diesem Tag gebucht wird.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select

from app.models import TodoFine
from app.schemas.todo_fines import (
    TodoFineRuleFilter,
    TodoFineRuleRateWrite,
    TodoFineRuleWrite,
    TodoFineSettings,
)
from app.services import todo_fine_service as fines
import pytest
from fastapi import HTTPException

from tests.factories import make_current_user, make_participant, system_role_permissions
from tests.test_todo_fines import (  # noqa: F401 - Fixtures und Helfer der Pendenzen-Bussen
    FEATURES,
    _complete,
    _fresh_today,
    _rule,
    _todo,
    route,
    setup,
)


def _preview(db, todo, user):
    return route.get_todo_fine(todo.public_id, db=db, user=user).fine_preview


def _today():
    return fines.today()


def _custom_rule(db, s, *, base: str, per: str, interval: int, name="Eigen"):
    return route.create_rule(
        TodoFineRuleWrite(
            name=name, applies_from=_today() - timedelta(days=400), interval_days=interval, account_id=s["account"].public_id,
            filter=TodoFineRuleFilter(),
            rates=[
                TodoFineRuleRateWrite(tariff_group_id=s["learners"].id, base_amount=Decimal(base), interval_amount=Decimal(per)),
                TodoFineRuleRateWrite(tariff_group_id=s["earners"].id, base_amount=Decimal(base) * 2, interval_amount=Decimal(per) * 2),
            ],
        ),
        db=db, user=s["manager"],
    )


def _frozen_total(db, todo) -> Decimal:
    return sum((fine.amount for fine in db.scalars(select(TodoFine).where(TodoFine.protocol_todo_id == todo.id))), Decimal("0"))


def test_upcoming_shows_first_fine_and_steps(db, setup):
    s = setup
    _rule(db, s, interval=2)
    todo = _todo(db, s, days_late=-3)  # fällig in 3 Tagen
    preview = _preview(db, todo, s["manager"])
    assert preview.state == "upcoming" and preview.kind == "rule"
    assert preview.day == todo.due_date + timedelta(days=1) and preview.days_late == 1
    # Anna ohne Tarif -> Standardtarif «Lernende»: 2.- Grundbetrag, 1.- je volle 2 Tage
    assert preview.amount == Decimal("2.00") and preview.participant_name == "Anna" and preview.tariff_name == "Lernende"
    assert [(step.days_late, step.amount) for step in preview.steps] == [
        (1, Decimal("2.00")), (2, Decimal("3.00")), (4, Decimal("4.00")), (6, Decimal("5.00")),
    ]
    assert [step.day for step in preview.steps] == [todo.due_date + timedelta(days=d) for d in (1, 2, 4, 6)]
    assert not any(step.past or step.next for step in preview.steps)
    assert preview.rate is not None and (preview.rate.base_amount, preview.rate.interval_amount, preview.rate.interval_days) == (
        Decimal("2.00"), Decimal("1.00"), 2,
    )


def test_due_today_is_not_late_yet(db, setup):
    s = setup
    _rule(db, s)
    todo = _todo(db, s, days_late=0)
    preview = _preview(db, todo, s["manager"])
    assert preview.state == "upcoming" and preview.day == _today() + timedelta(days=1)


def test_running_marks_past_steps_and_next(db, setup):
    s = setup
    _rule(db, s, interval=2)
    todo = _todo(db, s, days_late=5)
    result = route.get_todo_fine(todo.public_id, db=db, user=s["manager"])
    preview = result.fine_preview
    assert preview.state == "running" and preview.day == _today() and preview.days_late == 5
    assert preview.amount == result.total == Decimal("4.00")
    assert [(step.days_late, step.amount, step.past, step.next) for step in preview.steps] == [
        (1, Decimal("2.00"), True, False), (2, Decimal("3.00"), True, False), (4, Decimal("4.00"), True, False),
        (6, Decimal("5.00"), False, True), (8, Decimal("6.00"), False, False),
    ]


def test_long_running_list_stays_short(db, setup):
    s = setup
    _rule(db, s, interval=1)
    todo = _todo(db, s, days_late=200)
    preview = _preview(db, todo, s["manager"])
    assert [step.days_late for step in preview.steps] == [1, 199, 200, 201, 202]
    assert [step.next for step in preview.steps] == [False, False, False, True, False]


def test_steps_equal_fines_frozen_on_that_day(db, setup):
    """Kernzusage: für jede Stufe ergibt Erledigen an diesem Tag genau diesen Betrag (zwei Tarife)."""
    s = setup
    _rule(db, s, interval=3)
    upcoming = _todo(db, s, days_late=-1, people=("anna", "ben"))
    preview = _preview(db, upcoming, s["manager"])
    assert preview.people == 2 and preview.participant_name is None and preview.rate is None
    assert len(preview.steps) == 4
    for step in preview.steps:
        todo = _todo(db, s, days_late=40, people=("anna", "ben"))
        _complete(db, todo, on=todo.due_date + timedelta(days=step.days_late))
        assert _frozen_total(db, todo) == step.amount, step


def test_split_rule_steps_match_frozen(db, setup):
    s = setup
    _rule(db, s, split="split", interval=2)
    upcoming = _todo(db, s, days_late=-2, people=("anna", "ben"))
    steps = _preview(db, upcoming, s["manager"]).steps
    for step in steps:
        todo = _todo(db, s, days_late=30, people=("anna", "ben"))
        _complete(db, todo, on=todo.due_date + timedelta(days=step.days_late))
        assert _frozen_total(db, todo) == step.amount


def test_completion_late_evening_counts_in_zurich_time(db, setup):
    """Zeitzone: 23:30 UTC ist in Zürich schon der nächste Tag - Vorschau und Buchung zählen gleich."""
    s = setup
    _rule(db, s, interval=2)
    upcoming = _todo(db, s, days_late=-1)
    step = {item.days_late: item for item in _preview(db, upcoming, s["manager"]).steps}[2]
    todo = _todo(db, s, days_late=30)
    local_day = todo.due_date + timedelta(days=2)
    todo.completed_at = datetime(local_day.year, local_day.month, local_day.day, 0, 30, tzinfo=timezone.utc) - timedelta(hours=1)
    from app.models import TodoStatus

    todo.todo_status_id = db.scalar(select(TodoStatus.id).where(TodoStatus.code == "done"))
    fines.sync_todo(db, todo, recalculate=True)
    db.commit()
    fine = db.scalar(select(TodoFine).where(TodoFine.protocol_todo_id == todo.id))
    assert fine.completed_on == local_day and fine.days_late == 2 and fine.amount == step.amount


def test_calendar_days_without_weekend_logic(db, setup):
    """Die Bussenlogik kennt keine Wochenend- oder Feiertagsausnahme: Stufen sind Kalendertage."""
    s = setup
    _rule(db, s, interval=1)
    days_to_friday = (4 - _today().weekday()) % 7 or 7
    todo = _todo(db, s, days_late=-days_to_friday)
    assert todo.due_date.weekday() == 4
    preview = _preview(db, todo, s["manager"])
    assert preview.day.weekday() == 5  # Samstag
    assert [step.day.weekday() for step in preview.steps] == [5, 6, 0, 1]


def test_rule_without_interval_amount_has_single_step(db, setup):
    s = setup
    _custom_rule(db, s, base="5", per="0", interval=1)
    preview = _preview(db, _todo(db, s, days_late=-2), s["manager"])
    assert [(step.days_late, step.amount) for step in preview.steps] == [(1, Decimal("5.00"))]
    running = _preview(db, _todo(db, s, days_late=4), s["manager"])
    assert [(step.days_late, step.past, step.next) for step in running.steps] == [(1, True, False)]


def test_frozen_after_completion_and_after_reopening(db, setup):
    s = setup
    _rule(db, s, interval=2)
    todo = _todo(db, s, days_late=6)
    completed = _today() - timedelta(days=3)
    _complete(db, todo, on=completed)
    preview = _preview(db, todo, s["manager"])
    assert preview.state == "frozen" and preview.day == completed and preview.days_late == 3
    assert preview.amount == _frozen_total(db, todo) == Decimal("3.00") and preview.steps == []
    assert preview.participant_name == "Anna" and preview.tariff_name == "Lernende" and preview.kind == "rule"

    from app.models import TodoStatus
    from app.schemas.protocol import ProtocolTodoUpdate
    from app.services.protocol_todo_service import ProtocolTodoService

    ProtocolTodoService().update_todo(db, todo.id, ProtocolTodoUpdate(todo_status_id=db.scalar(select(TodoStatus.id).where(TodoStatus.code == "open"))))
    again = _preview(db, todo, s["manager"])
    assert again.state == "frozen" and again.amount == Decimal("3.00")


def test_fixed_amount_card_has_no_steps(db, setup):
    s = setup
    todo = _todo(db, s, days_late=-2, people=("anna", "ben"))
    result = route.put_todo_fine(
        todo.public_id, TodoFineSettings(fine_mode="fixed", fine_fixed_amount=Decimal("20"), fine_split_mode="split"), db=db, user=s["manager"],
    )
    preview = result.fine_preview
    assert preview.state == "upcoming" and preview.kind == "fixed" and preview.steps == []
    assert preview.amount == Decimal("20.00") and preview.people == 2 and preview.rate is None


def test_unsaved_settings_preview_returns_schedule(db, setup):
    s = setup
    rule = _rule(db, s, interval=2)
    todo = _todo(db, s, days_late=-1)
    result = route.preview_todo_fine(todo.public_id, TodoFineSettings(fine_mode="rule", fine_rule_id=rule.id), db=db, user=s["manager"])
    assert result.fine_preview.state == "upcoming" and len(result.fine_preview.steps) == 4
    assert route.preview_todo_fine(todo.public_id, TodoFineSettings(fine_mode="none"), db=db, user=s["manager"]).fine_preview is None


def test_no_card_without_due_rule_or_when_cancelled_or_module_off(db, setup):
    s = setup
    without_rule = _todo(db, s, days_late=-2)
    assert _preview(db, without_rule, s["manager"]) is None
    _rule(db, s)
    no_due = _todo(db, s, days_late=1)
    no_due.due_date = None
    db.flush()
    assert _preview(db, no_due, s["manager"]) is None
    none = _todo(db, s, days_late=1)
    route.put_todo_fine(none.public_id, TodoFineSettings(fine_mode="none"), db=db, user=s["manager"])
    assert _preview(db, none, s["manager"]) is None

    from app.models import TenantFeature

    db.query(TenantFeature).filter(TenantFeature.tenant_id == s["tenant"].id, TenantFeature.feature_code == "todo_fines").delete()
    db.flush()
    # Nur-Lesen-Zustand: es friert nichts mehr ein, also keine «erste Busse am …»
    assert _preview(db, _todo(db, s, days_late=-2), s["manager"]) is None
    assert _preview(db, _todo(db, s, days_late=2), s["manager"]) is None


def test_member_sees_only_own_amounts_and_outsider_sees_nothing(db, setup):
    s = setup
    _rule(db, s, interval=2)
    todo = _todo(db, s, days_late=-1, people=("anna", "ben"))
    ben = make_current_user(s["tenant"].id, role="reader", user_id=s["ben"].id, features=FEATURES)
    own = _preview(db, todo, ben)
    # Ben (Vollverdiener): 10.- Grundbetrag, 5.- je volle 2 Tage - nur seine eigenen Beträge
    assert own.people == 1 and own.participant_name == "Ben" and own.amount == Decimal("10.00")
    assert [step.amount for step in own.steps] == [Decimal("10.00"), Decimal("15.00"), Decimal("20.00"), Decimal("25.00")]

    carla = make_participant(db, s["tenant"].id, "Carla")
    outsider = make_current_user(s["tenant"].id, role="reader", user_id=carla.id, features=FEATURES)
    # Seit 1.14 sieht die Aussenstehende die fremde Pendenz ohne Protokoll gar nicht: 404 wie unbekannt
    with pytest.raises(HTTPException) as hidden:
        route.get_todo_fine(todo.public_id, db=db, user=outsider)
    assert hidden.value.status_code == 404
    # Mit «Alle Pendenzen sehen» sieht sie die Pendenz, aber keine fremden Beträge
    all_todos = make_current_user(s["tenant"].id, user_id=carla.id, features=FEATURES, permissions=system_role_permissions("reader") | {"todos.read_all"})
    result = route.get_todo_fine(todo.public_id, db=db, user=all_todos)
    assert result.lines == [] and result.fine_preview is None

    running = _todo(db, s, days_late=3, people=("anna", "ben"))
    _complete(db, running, on=_today())
    assert _preview(db, running, all_todos) is None
    frozen_own = _preview(db, running, ben)
    assert frozen_own.state == "frozen" and frozen_own.people == 1 and frozen_own.participant_name == "Ben"


def test_rule_without_base_amount_starts_after_first_full_interval(db, setup):
    """Grundbetrag 0.-: am ersten Tag friert nichts ein (0.-), die erste Busse folgt nach einem Intervall."""
    s = setup
    _custom_rule(db, s, base="0", per="3", interval=2)
    todo = _todo(db, s, days_late=-1)
    preview = _preview(db, todo, s["manager"])
    assert preview.state == "upcoming" and preview.days_late == 2 and preview.amount == Decimal("3.00")
    assert preview.day == todo.due_date + timedelta(days=2)
    assert [step.days_late for step in preview.steps] == [2, 4, 6]
    on_day_one = _todo(db, s, days_late=10)
    _complete(db, on_day_one, on=on_day_one.due_date + timedelta(days=1))
    assert _frozen_total(db, on_day_one) == Decimal("0")


def test_due_date_at_end_of_calendar_has_no_preview_instead_of_error(db, setup):
    from datetime import date

    s = setup
    _rule(db, s)
    todo = _todo(db, s, days_late=1)
    todo.due_date = date(9999, 12, 30)
    db.flush()
    result = route.get_todo_fine(todo.public_id, db=db, user=s["manager"])
    assert result.state == "on_time" and result.fine_preview is None
