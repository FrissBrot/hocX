"""Benachrichtigungen in der App (1.11, Migration 0540, app/notifications/inbox.py)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.api.routes import inbox as inbox_routes
from app.core.db import get_db
from app.core.security import get_current_user, get_current_user_passive
from app.models import InboxItem, Notification, NotificationPreference, ProtocolTodo, TodoStatus
from app.notifications import inbox, publish
from app.notifications import preferences as notification_preferences
from app.notifications.render import _subject_link
from app.schemas.notifications import NotificationPreferencesWrite, NotificationPreferenceWrite
from app.schemas.protocol import ProtocolTodoCreate, ProtocolTodoUpdate
from app.services.protocol_todo_service import ProtocolTodoService
from tests.factories import make_app_user, make_current_user, make_participant, make_tenant


def _status(db, code: str) -> int:
    return db.scalar(select(TodoStatus.id).where(TodoStatus.code == code))


@pytest.fixture
def club(db):
    tenant = make_tenant(db, "Pfadi Inbox")
    anna = make_app_user(db, "anna-inbox@example.com", tenant_id=tenant.id, first_name="Anna", last_name="A")
    ben = make_app_user(db, "ben-inbox@example.com", tenant_id=tenant.id, first_name="Ben", last_name="B")
    admin = make_app_user(db, "admin-inbox@example.com", tenant_id=tenant.id, role_code="admin")
    offline = make_participant(db, tenant.id, "Ohne Login")
    offline.email = "offline-inbox@example.com"
    other_tenant = make_tenant(db, "Fremder Verein")
    stranger = make_app_user(db, "fremd-inbox@example.com", tenant_id=other_tenant.id)
    db.flush()
    return {"tenant": tenant, "anna": anna, "ben": ben, "admin": admin, "offline": offline, "other": other_tenant, "stranger": stranger}


def _todo(db, club, task="Lagerbudget") -> ProtocolTodo:
    payload = ProtocolTodoCreate(task=task, assigned_participant_id=club["anna"].public_id, todo_status_id=_status(db, "open"))
    return ProtocolTodoService().create_standalone_todo(db, club["tenant"].id, payload, actor_user_id=club["admin"].id)


def _items(db, user) -> list[InboxItem]:
    return list(db.scalars(select(InboxItem).where(InboxItem.user_id == user.id).order_by(InboxItem.id)).all())


def _user(club, name, role="reader"):
    return make_current_user(club["tenant"].id, role=role, user_id=club[name].id)


def _client(db, actor) -> TestClient:
    app = FastAPI()
    app.include_router(inbox_routes.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_user] = lambda: actor
    app.dependency_overrides[get_current_user_passive] = lambda: actor
    return TestClient(app)


# ── Entstehen (eine Quelle: publish) ─────────────────────────────────────────


def test_publish_creates_app_entry_with_subject_and_only_title(db, club):
    todo = _todo(db, club)
    [item] = _items(db, club["anna"])
    assert (item.kind, item.category, item.subject_type, item.subject_ref) == ("todo.assigned", "todo_new", "todo", str(todo.public_id))
    assert item.title == "Lagerbudget" and item.params == {} and item.tenant_id == club["tenant"].id
    # die Person, die zugewiesen hat, bekommt nichts
    assert _items(db, club["admin"]) == []


def test_members_without_login_get_nothing(db, club):
    publish(db, kind="security.password_changed", tenant_id=club["tenant"].id, recipient_ids=[club["offline"].id, club["anna"].id])
    assert _items(db, club["offline"]) == []
    assert len(_items(db, club["anna"])) == 1


def test_other_tenant_recipient_is_ignored(db, club):
    publish(db, kind="security.password_changed", tenant_id=club["tenant"].id, recipient_ids=[club["stranger"].id])
    assert _items(db, club["stranger"]) == []


def test_app_channel_off_skips_entry_but_mail_stays(db, club):
    notification_preferences.write(db, club["anna"].id, club["tenant"].id, NotificationPreferencesWrite(
        preferences=[NotificationPreferenceWrite(category="todo_new", app_enabled=False)],
    ))
    todo = _todo(db, club)
    assert _items(db, club["anna"]) == []
    assert db.scalar(select(Notification.status).where(Notification.subject_id == todo.id)) == "pending"


def test_mail_off_keeps_app_entry(db, club):
    notification_preferences.write(db, club["anna"].id, club["tenant"].id, NotificationPreferencesWrite(
        preferences=[NotificationPreferenceWrite(category="todo_new", enabled=False)],
    ))
    _todo(db, club)
    assert len(_items(db, club["anna"])) == 1


def test_permission_category_needs_the_permission(db, club):
    publish(db, kind="platform.announcement", tenant_id=club["tenant"].id, recipient_ids=[club["anna"].id, club["admin"].id],
            payload={"subject": "Wartung", "message": "Kurz offline."}, dedupe="a1")
    assert _items(db, club["anna"]) == []
    [item] = _items(db, club["admin"])
    assert item.subject_type == "notice" and item.params == {"subject": "Wartung", "message": "Kurz offline."}


def test_link_kinds_never_reach_the_app(db, club):
    publish(db, kind="account.password_reset", tenant_id=club["tenant"].id, recipient_ids=[club["anna"].id], payload={"token_id": 1})
    assert _items(db, club["anna"]) == []


# ── Bündelung ───────────────────────────────────────────────────────────────


def test_same_event_on_same_subject_is_bundled_until_read(db, club):
    todo = _todo(db, club)
    for index in range(3):
        publish(db, kind="todo.submission_done", tenant_id=club["tenant"].id, recipient_ids=[club["anna"].id], subject_id=todo.id, dedupe=f"s{index}")
    bundled = [item for item in _items(db, club["anna"]) if item.kind == "todo.submission_done"]
    assert len(bundled) == 1 and bundled[0].event_count == 3
    inbox.mark_subject_read(db, user_id=club["anna"].id, tenant_id=club["tenant"].id, subject_type="todo", subject_ref=todo.public_id)
    publish(db, kind="todo.submission_done", tenant_id=club["tenant"].id, recipient_ids=[club["anna"].id], subject_id=todo.id, dedupe="s4")
    bundled = [item for item in _items(db, club["anna"]) if item.kind == "todo.submission_done"]
    assert [item.event_count for item in bundled] == [3, 1]


def test_reminders_of_one_todo_share_an_entry(db, club):
    todo = _todo(db, club)
    publish(db, kind="todo.due_soon", tenant_id=club["tenant"].id, recipient_ids=[club["anna"].id], subject_id=todo.id, payload={"due": "2026-12-04"}, dedupe="a")
    publish(db, kind="todo.overdue", tenant_id=club["tenant"].id, recipient_ids=[club["anna"].id], subject_id=todo.id, payload={"due": "2026-12-04"}, dedupe="b")
    reminders = [item for item in _items(db, club["anna"]) if item.kind in ("todo.due_soon", "todo.overdue")]
    assert len(reminders) == 1 and reminders[0].kind == "todo.overdue" and reminders[0].params == {"due": "2026-12-04"}


# ── Automatisch gelesen / erledigt ───────────────────────────────────────────


def test_completing_the_todo_reads_for_actor_and_resolves_for_others(db, club):
    todo = _todo(db, club)
    publish(db, kind="todo.assigned", tenant_id=club["tenant"].id, recipient_ids=[club["ben"].id], subject_id=todo.id, dedupe="ben")
    ProtocolTodoService().update_todo(db, todo.id, ProtocolTodoUpdate(todo_status_id=_status(db, "done")), actor_user_id=club["anna"].id)
    [anna] = _items(db, club["anna"])
    [ben] = _items(db, club["ben"])
    assert anna.read_at is not None and anna.resolved_at is None
    assert ben.resolved_at is not None


def test_unassigned_person_entry_is_resolved(db, club):
    todo = _todo(db, club)
    ProtocolTodoService().update_todo(db, todo.id, ProtocolTodoUpdate(assigned_participant_id=club["ben"].public_id), actor_user_id=club["admin"].id)
    [anna] = _items(db, club["anna"])
    assert anna.resolved_at is not None
    assert len(_items(db, club["ben"])) == 1


def test_seen_route_marks_only_own_entries_of_that_subject(db, club):
    todo = _todo(db, club)
    other = _todo(db, club, task="Zelte")
    publish(db, kind="todo.assigned", tenant_id=club["tenant"].id, recipient_ids=[club["ben"].id], subject_id=todo.id, dedupe="ben")
    response = _client(db, _user(club, "anna")).post("/api/inbox/seen", json={"subject_type": "todo", "subject_ref": str(todo.public_id)})
    assert response.status_code == 204
    anna = {item.subject_ref: item for item in _items(db, club["anna"])}
    assert anna[str(todo.public_id)].read_at is not None and anna[str(other.public_id)].read_at is None
    assert _items(db, club["ben"])[0].read_at is None
    # unbekannter Typ: abgelehnt; unbekanntes Subjekt: dieselbe Antwort wie ein bekanntes
    assert _client(db, _user(club, "anna")).post("/api/inbox/seen", json={"subject_type": "x", "subject_ref": "1"}).status_code == 422
    assert _client(db, _user(club, "anna")).post("/api/inbox/seen", json={"subject_type": "todo", "subject_ref": "nope"}).status_code == 204


def test_sweep_resolves_finished_subjects_and_deletes_old_entries(db, club):
    todo = _todo(db, club)
    old = _todo(db, club, task="Alt")
    # Erledigt ohne Route (z. B. Abgabebox-Trigger)
    db.execute(update(ProtocolTodo).where(ProtocolTodo.id == todo.id).values(todo_status_id=_status(db, "done")))
    db.execute(update(InboxItem).where(InboxItem.subject_ref == str(old.public_id)).values(created_at=datetime.now(timezone.utc) - timedelta(days=91)))
    counts = inbox.sweep(db)
    assert counts["resolved"] >= 1 and counts["deleted"] >= 1
    [item] = _items(db, club["anna"])
    assert item.subject_ref == str(todo.public_id) and item.resolved_at is not None


# ── Routen: nur eigene Einträge ──────────────────────────────────────────────


def test_list_summary_read_unread_and_read_all(db, club):
    _todo(db, club)
    _todo(db, club, task="Zelte")
    client = _client(db, _user(club, "anna"))
    assert client.get("/api/inbox/summary").json() == {"unread": 2}
    listed = client.get("/api/inbox").json()
    assert [row["title"] for row in listed["items"]] == ["Zelte", "Lagerbudget"]
    assert listed["unread_by_category"] == {"todo_new": 2} and listed["has_more"] is False
    first = listed["items"][0]["id"]
    assert client.post(f"/api/inbox/items/{first}/read", json={"read": True}).json()["read"] is True
    assert client.get("/api/inbox?unread=true").json()["unread"] == 1
    assert client.post(f"/api/inbox/items/{first}/read", json={"read": False}).json()["read"] is False
    page = client.get("/api/inbox?limit=1").json()
    assert page["has_more"] is True and len(page["items"]) == 1
    assert len(client.get(f"/api/inbox?limit=1&before={page['items'][0]['id']}").json()["items"]) == 1
    assert client.post("/api/inbox/read-all", json={}).json() == {"unread": 0}


def test_foreign_and_other_users_entries_are_invisible(db, club):
    _todo(db, club)
    [item] = _items(db, club["anna"])
    ben = _client(db, _user(club, "ben"))
    assert ben.get("/api/inbox").json()["items"] == []
    assert ben.post(f"/api/inbox/items/{item.public_id}/read", json={"read": True}).status_code == 404
    stranger = _client(db, make_current_user(club["other"].id, role="admin", user_id=club["stranger"].id))
    assert stranger.get("/api/inbox/summary").json() == {"unread": 0}
    assert stranger.post(f"/api/inbox/items/{item.public_id}/read", json={"read": True}).status_code == 404
    # Gleiche Person-ID, aber anderer Mandant im Kontext: nichts sichtbar
    wrong_tenant = _client(db, make_current_user(club["other"].id, role="admin", user_id=club["anna"].id))
    assert wrong_tenant.get("/api/inbox").json()["items"] == []
    assert wrong_tenant.post("/api/inbox/read-all", json={}).json() == {"unread": 0}
    db.refresh(item)
    assert item.read_at is None


def test_permission_categories_disappear_when_the_right_is_gone(db, club):
    publish(db, kind="platform.announcement", tenant_id=club["tenant"].id, recipient_ids=[club["admin"].id], payload={"subject": "S", "message": "M"}, dedupe="b")
    assert _client(db, _user(club, "admin", role="admin")).get("/api/inbox/summary").json() == {"unread": 1}
    assert _client(db, _user(club, "admin", role="reader")).get("/api/inbox/summary").json() == {"unread": 0}


# ── Einstellungen: Kanal je Kategorie ───────────────────────────────────────


def test_preferences_have_both_channels_and_keep_existing_mail_choice(db, club):
    db.add(NotificationPreference(tenant_id=club["tenant"].id, user_id=club["anna"].id, category="todo_reminders", enabled=False))
    db.flush()
    prefs = {p.category: p for p in notification_preferences.read(db, club["anna"].id, club["tenant"].id).preferences}
    assert (prefs["todo_reminders"].enabled, prefs["todo_reminders"].app_enabled) == (False, True)
    assert prefs["account"].mail_locked and prefs["account"].enabled
    assert "storage_alerts" not in prefs  # nur mit settings.manage
    with pytest.raises(ValueError):
        notification_preferences.write(db, club["anna"].id, club["tenant"].id, NotificationPreferencesWrite(
            preferences=[NotificationPreferenceWrite(category="todo_reminders", app_enabled=False)],
        ))
    with pytest.raises(ValueError):
        notification_preferences.write(db, club["anna"].id, club["tenant"].id, NotificationPreferencesWrite(
            preferences=[NotificationPreferenceWrite(category="gibt_es_nicht", app_enabled=False)],
        ))
    # Pflichtmitteilung: Mail bleibt an, App lässt sich abschalten
    result = notification_preferences.write(db, club["anna"].id, club["tenant"].id, NotificationPreferencesWrite(
        preferences=[NotificationPreferenceWrite(category="account", enabled=False, app_enabled=False)],
    ))
    account = next(p for p in result.preferences if p.category == "account")
    assert account.enabled is True and account.app_enabled is False
    admin_prefs = {p.category: p for p in notification_preferences.read(db, club["admin"].id, club["tenant"].id).preferences}
    assert admin_prefs["storage_alerts"].mail_available is False and admin_prefs["storage_alerts"].app_enabled is True


# ── Speicher (Erweiterungspunkt) und Mail-Links ─────────────────────────────


def test_storage_threshold_is_app_only_and_once_per_level(db, club):
    args = dict(tenant_id=club["tenant"].id, recipient_ids=[club["admin"].id, club["anna"].id], month="2026-12")
    assert inbox.storage_threshold(db, percent=50, **args) == 0
    assert inbox.storage_threshold(db, percent=83, **args) == 2
    assert inbox.storage_threshold(db, percent=85, **args) == 0
    rows = db.scalars(select(Notification).where(Notification.kind == "storage.threshold")).all()
    assert {row.status for row in rows} == {"skipped"} and {row.skip_reason for row in rows} == {"app_only"}
    [item] = _items(db, club["admin"])
    assert item.params == {"percent": 83, "level": 80}
    assert _items(db, club["anna"]) == []  # ohne settings.manage


def test_mail_link_points_to_the_single_subject():
    assert _subject_link("https://app", "/todos", "todo", [{"ref": "abc"}, {"ref": "abc"}]) == "https://app/todos?todo=abc"
    assert _subject_link("https://app", "/todos", "todo", [{"ref": "abc"}, {"ref": "def"}]) == "https://app/todos"


def test_counter_poll_does_not_keep_the_session_alive(db, club, monkeypatch):
    """Security-Review: der Zähler wird im Takt abgefragt und darf die Inaktivitätsgrenze nicht aushebeln."""
    from app.core import security

    seen: list[bool] = []
    monkeypatch.setattr(security, "validate_session_token", lambda db, token, *, touch=True: seen.append(touch))
    app = FastAPI()
    app.include_router(inbox_routes.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    client = TestClient(app)
    assert client.get("/api/inbox/summary").status_code == 401
    assert client.get("/api/inbox").status_code == 401
    assert seen == [False, True]
