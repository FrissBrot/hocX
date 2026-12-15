"""Manuelles Erinnern (1.16 T1, Entscheid 8 vom 12.12.2026, services/todo_reminder_service.py).

- Einzeln (Pendenz einer Person der Sammelpendenz), «alle Offenen» (Sammelpendenz) und gewöhnliche
  Pendenz; nur offene, freigegebene Pendenzen, nie an sich selbst.
- Je Pendenz und Person höchstens einmal in 24 h (429 mit retry_at), je Organisation 200 pro Tag.
- Fester Text: Mail in der Gruppe «Erinnerung», ohne Betrag; folgt den Einstellungen der Person.
- Anzeige «Zuletzt erinnert … von …» je Person, Audit ohne Namen; Rechte und fremde Mandanten.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text, update

from app.api.routes import todos as todo_routes
from app.core import rate_limit
from app.core.permissions import P
from app.models import Notification, ProtocolTodo, TodoStatus
from app.notifications import render
from app.notifications import todos as todo_notifications
from app.schemas.protocol import ProtocolTodoCreate
from app.services import todo_reminder_service as reminders
from tests.factories import make_app_user, make_current_user, make_tenant

EDITOR = frozenset({P.MEETINGS_READ, P.MEETINGS_EDIT, P.TODOS_COMPLETE_OWN})
MEMBER = frozenset({P.MEETINGS_READ, P.TODOS_COMPLETE_OWN})


@pytest.fixture(autouse=True)
def _no_redis_limit(monkeypatch):
    monkeypatch.setattr(rate_limit, "enforce_rate_limit", lambda *a, **k: None)


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Organisation Erinnern")
    people = {
        key: make_app_user(db, f"{key}-erinnern@example.com", tenant_id=tenant.id, first_name=key.title(), last_name="Muster")
        for key in ("anna", "lea", "nico", "mia")
    }
    other = make_tenant(db, "Fremde Organisation Erinnern")
    db.flush()
    return SimpleNamespace(
        tenant=tenant, people=people,
        anna=make_current_user(tenant.id, user_id=people["anna"].id, permissions=EDITOR),
        lea=make_current_user(tenant.id, user_id=people["lea"].id, permissions=MEMBER),
        foreign=make_current_user(other.id, role="admin"),
    )


def _status_id(db, code: str) -> int:
    return db.scalar(select(TodoStatus.id).where(TodoStatus.code == code))


def _create(db, org, keys=("lea", "nico", "mia"), mode="individual") -> ProtocolTodo:
    payload = ProtocolTodoCreate(
        task="Erste-Hilfe-Kurs", due_date=date(2027, 1, 31), completion_mode=mode,
        assigned_participant_ids=[org.people[key].public_id for key in keys],
    )
    item = todo_routes.create_standalone_todo(payload=payload, db=db, user=org.anna)
    return db.scalar(select(ProtocolTodo).where(ProtocolTodo.public_id == item.id))


def _child(db, parent, key, org) -> ProtocolTodo:
    return db.scalar(select(ProtocolTodo).where(ProtocolTodo.parent_id == parent.id, ProtocolTodo.assigned_participant_id == org.people[key].id))


def _manual(db, org) -> list[Notification]:
    return list(db.scalars(select(Notification).where(Notification.tenant_id == org.tenant.id, Notification.kind == reminders.KIND)))


def _remind(db, org, todo, user=None):
    return todo_routes.remind_todo(todo.public_id, db=db, user=user or org.anna)


def _age(db, org, hours: int) -> None:
    """Alle Erinnerungen der Organisation älter machen (statt zu warten)."""
    db.execute(
        update(Notification).where(Notification.tenant_id == org.tenant.id, Notification.kind == reminders.KIND)
        .values(created_at=Notification.created_at - timedelta(hours=hours))
    )
    db.flush()


def test_remind_one_person_then_too_soon_then_again_after_24h(db, org):
    parent = _create(db, org)
    lea = _child(db, parent, "lea", org)
    result = _remind(db, org, lea)
    assert (result.reminded, result.too_soon) == (1, 0)
    [notification] = _manual(db, org)
    assert (notification.recipient_id, notification.subject_id, notification.payload) == (org.people["lea"].id, lea.id, {"by": org.people["anna"].id})
    # Anzeige je Person: wann und von wem
    lea_row = next(member for member in result.todo.collective_members if member.name == "Lea Muster")
    assert lea_row.last_reminded_by == "Anna Muster" and lea_row.last_reminded_at is not None
    assert next(member for member in result.todo.collective_members if member.name == "Nico Muster").last_reminded_at is None

    with pytest.raises(HTTPException) as caught:
        _remind(db, org, lea)
    assert caught.value.status_code == 429
    assert caught.value.detail["code"] == "todo_reminder_too_soon" and caught.value.detail["retry_at"]
    assert len(_manual(db, org)) == 1

    _age(db, org, 25)
    assert _remind(db, org, lea).reminded == 1
    assert len(_manual(db, org)) == 2


def test_remind_all_open_skips_done_self_and_recently_reminded(db, org):
    parent = _create(db, org, keys=("anna", "lea", "nico", "mia"))
    _remind(db, org, _child(db, parent, "nico", org))
    mia = _child(db, parent, "mia", org)
    mia.todo_status_id = _status_id(db, "done")
    db.flush()

    result = _remind(db, org, parent)
    # Lea erinnert; Nico schon heute; Mia erledigt; Anna (handelnde Person) nie
    assert (result.reminded, result.too_soon, result.limited) == (1, 1, 0)
    assert {n.recipient_id for n in _manual(db, org)} == {org.people["lea"].id, org.people["nico"].id}
    audit = db.execute(text("SELECT details_json FROM audit_log WHERE action = 'todo.reminded' AND entity_id = :id"), {"id": parent.id}).scalars().all()
    assert audit == [{"scope": "open", "selected": False, "reminded": 1, "too_soon": 1, "limited": 0}]


def test_remind_plain_todo_reminds_its_assignees(db, org):
    todo = _create(db, org, keys=("lea", "nico"), mode="shared")
    assert _remind(db, org, todo).reminded == 2
    assert {n.subject_id for n in _manual(db, org)} == {todo.id}


def test_nobody_to_remind(db, org):
    todo = _create(db, org, keys=("anna",), mode="shared")
    with pytest.raises(HTTPException) as caught:
        _remind(db, org, todo)
    assert (caught.value.status_code, caught.value.detail["code"]) == (409, "todo_reminder_nobody")
    done = _create(db, org, keys=("lea",), mode="shared")
    done.todo_status_id = _status_id(db, "done")
    db.flush()
    with pytest.raises(HTTPException) as caught:
        _remind(db, org, done)
    assert caught.value.detail["code"] == "todo_reminder_nobody"


def test_unreleased_protocol_todo_is_not_reminded(db, org, monkeypatch):
    todo = _create(db, org, keys=("lea",), mode="shared")
    monkeypatch.setattr(todo_notifications, "released", lambda db, todo: False)
    with pytest.raises(HTTPException) as caught:
        _remind(db, org, todo)
    assert (caught.value.status_code, caught.value.detail["code"]) == (409, "todo_reminder_not_released")
    assert _manual(db, org) == []


def test_tenant_daily_limit(db, org, monkeypatch):
    monkeypatch.setattr(reminders, "TENANT_DAILY_LIMIT", 2)
    parent = _create(db, org)
    result = _remind(db, org, parent)
    assert (result.reminded, result.limited) == (2, 1)
    other = _create(db, org, keys=("lea",), mode="shared")
    with pytest.raises(HTTPException) as caught:
        _remind(db, org, other)
    assert (caught.value.status_code, caught.value.detail["code"]) == (429, "todo_reminder_limit")
    retry = datetime.fromisoformat(caught.value.detail["retry_at"])
    assert retry > datetime.now(timezone.utc) and retry.astimezone(reminders.TZ).hour == 0


def test_concurrent_reminder_creates_only_one_row(db, org):
    parent = _create(db, org)
    lea = _child(db, parent, "lea", org)
    assert reminders.remind(db, lea, actor_user_id=org.people["anna"].id).reminded == 1
    # Zweite Anfrage, die die erste noch nicht gesehen hat: gleicher dedupe-Schlüssel, keine zweite Zeile
    from app.notifications import publish

    assert publish(db, kind=reminders.KIND, tenant_id=org.tenant.id, recipient_ids=[lea.assigned_participant_id], subject_id=lea.id, dedupe=f"{lea.id}:0") == 0


def test_rights_and_foreign_tenant(db, org):
    parent = _create(db, org)
    with pytest.raises(HTTPException) as caught:
        _remind(db, org, parent, user=org.lea)
    assert caught.value.status_code == 403
    with pytest.raises(HTTPException) as caught:
        _remind(db, org, parent, user=org.foreign)
    assert caught.value.status_code == 404
    assert _manual(db, org) == []


def test_mail_has_fixed_text_without_amount_and_follows_preferences(db, org):
    parent = _create(db, org)
    lea = _child(db, parent, "lea", org)
    _remind(db, org, lea)
    [notification] = _manual(db, org)
    items = todo_notifications.items_for(db, [notification], org.people["lea"].id)
    assert items[notification.id]["kind"] == reminders.KIND
    mail = render.render_group(
        lang="de", group="todo.reminder", items=list(items.values()), recipient_name="Lea", tenant_name="Organisation Erinnern",
        base_url=None, can_login=False,
    )
    assert "Erinnerung: bitte erledigen" in mail.text and "Erste-Hilfe-Kurs" in mail.text
    assert "CHF" not in mail.text
    # Kategorie «Erinnerungen» (Einstellungen der Person), Zustellung über die normale Warteschlange
    from app.notifications.catalog import KINDS

    assert (KINDS[reminders.KIND].category, KINDS[reminders.KIND].group) == ("todo_reminders", "todo.reminder")
    # Erledigt: die Erinnerung ist beim Versand überholt
    lea.todo_status_id = _status_id(db, "done")
    db.flush()
    assert todo_notifications.items_for(db, [notification], org.people["lea"].id) == {}


# ── 1.18: Auswahl im Popover «Erinnerung senden» und Stand im Pendenz-Popup ─────────────────


def test_remind_only_selected_people(db, org):
    from app.schemas.protocol import TodoReminderRequest

    todo = _create(db, org, keys=("lea", "nico", "mia"), mode="shared")
    payload = TodoReminderRequest(participant_ids=[org.people["nico"].public_id])
    assert todo_routes.remind_todo(todo.public_id, payload=payload, db=db, user=org.anna).reminded == 1
    assert {n.recipient_id for n in _manual(db, org)} == {org.people["nico"].id}
    audit = db.execute(text("SELECT details_json FROM audit_log WHERE action = 'todo.reminded' AND entity_id = :id"), {"id": todo.id}).scalars().all()
    assert audit[-1]["selected"] is True


def test_selection_ignores_foreign_and_non_assigned_people(db, org):
    from app.schemas.protocol import TodoReminderRequest

    todo = _create(db, org, keys=("lea",), mode="shared")
    foreign = make_app_user(db, "fremd-erinnern@example.com", first_name="Fremd")
    # Mia gehört zur Organisation, ist aber nicht verantwortlich; die fremde Person gehört nicht dazu
    payload = TodoReminderRequest(participant_ids=[org.people["mia"].public_id, foreign.public_id])
    with pytest.raises(HTTPException) as caught:
        todo_routes.remind_todo(todo.public_id, payload=payload, db=db, user=org.anna)
    assert (caught.value.status_code, caught.value.detail["code"]) == (409, "todo_reminder_nobody")
    assert _manual(db, org) == []


def test_reminder_status_lists_people_channels_and_last_reminder(db, org):
    todo = _create(db, org, keys=("anna", "lea", "nico"), mode="shared")
    status = todo_routes.todo_reminder_status(todo.public_id, db=db, user=org.anna)
    by_name = {item.name: item for item in status.recipients}
    assert set(by_name) == {"Anna Muster", "Lea Muster", "Nico Muster"}
    # Sich selbst nie; die anderen mit Kanälen nach ihren Einstellungen
    assert by_name["Anna Muster"].is_self and not by_name["Anna Muster"].available and by_name["Anna Muster"].channels == []
    assert by_name["Lea Muster"].available and "app" in by_name["Lea Muster"].channels
    assert status.last_reminded_at is None

    from app.schemas.protocol import TodoReminderRequest

    todo_routes.remind_todo(todo.public_id, payload=TodoReminderRequest(participant_ids=[org.people["lea"].public_id]), db=db, user=org.anna)
    status = todo_routes.todo_reminder_status(todo.public_id, db=db, user=org.anna)
    by_name = {item.name: item for item in status.recipients}
    assert not by_name["Lea Muster"].available and by_name["Lea Muster"].retry_at is not None
    assert by_name["Nico Muster"].available
    assert status.last_reminded_by == "Anna Muster" and status.last_reminded_by_self
    assert status.last_reminded_names == ["Lea Muster"]


def test_reminder_status_without_app_and_mail_is_not_available(db, org):
    from app.models import NotificationPreference

    todo = _create(db, org, keys=("lea",), mode="shared")
    db.add(NotificationPreference(tenant_id=org.tenant.id, user_id=org.people["lea"].id, category="todo_reminders", enabled=False, app_enabled=False))
    db.flush()
    [lea] = todo_routes.todo_reminder_status(todo.public_id, db=db, user=org.anna).recipients
    assert lea.channels == [] and not lea.available


def test_reminder_status_rights_and_foreign_tenant(db, org):
    todo = _create(db, org, keys=("lea",), mode="shared")
    with pytest.raises(HTTPException) as caught:
        todo_routes.todo_reminder_status(todo.public_id, db=db, user=org.lea)
    assert caught.value.status_code == 403
    with pytest.raises(HTTPException) as caught:
        todo_routes.todo_reminder_status(todo.public_id, db=db, user=org.foreign)
    assert caught.value.status_code == 404
