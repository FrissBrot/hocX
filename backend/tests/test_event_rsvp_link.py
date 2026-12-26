"""An-/Abmelden per Link (1.19 Roadmap D1, Migration 2230): app/services/event_rsvp_link_service.py,
routes/public_event_rsvp.py, Schalter und «Links zurückziehen» im Termin, Zugangslinks, Assistent."""
from __future__ import annotations

import math
from datetime import UTC, datetime, time, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.api.routes import event_attendance as attendance_routes
from app.api.routes import public_event_rsvp as route
from app.core.db import get_db
from app.models import EventAttendance, EventAttendanceReason, EventRsvpToken
from app.public_links import collect_all
from app.schemas.event_attendance import AttendanceSettingsUpdate
from app.services import content_access
from app.services import event_attendance_service as attendance
from app.services import event_rsvp_link_service as links
from tests.factories import make_app_user, make_current_user, make_tenant
from tests.test_event_attendance import _future, _org, _user


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    monkeypatch.setattr(route, "enforce_rate_limit", lambda *args, **kwargs: None)


def _client(db) -> TestClient:
    app = FastAPI()
    app.include_router(route.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db
    return TestClient(app)


def _token_from(url: str) -> str:
    return url.split("#token=", 1)[1].split("&", 1)[0]


def _issue(db, event, person) -> str:
    result = links.mail_links(db, event, person.id, "https://app.example.org")
    assert result is not None
    db.flush()
    return _token_from(result["yes"])


def _row(db, event, person) -> EventAttendance | None:
    return db.scalar(select(EventAttendance).where(EventAttendance.event_id == event.id, EventAttendance.participant_id == person.id))


def test_links_carry_256_bit_tokens_in_the_fragment_and_only_the_hash_is_stored(db):
    tenant, circle, event, anna, beat, carla = _org(db)
    result = links.mail_links(db, event, anna.id, "https://app.example.org/")
    assert result is not None
    assert result["yes"].startswith("https://app.example.org/termin#token=") and result["yes"].endswith("&answer=yes")
    assert result["no"].endswith("&answer=no") and _token_from(result["yes"]) == _token_from(result["no"])
    token = _token_from(result["yes"])
    # token_urlsafe(32): 32 Byte = 256 Bit, Base64 ohne Polsterung
    assert len(token) == math.ceil(32 * 4 / 3) and "?" not in result["yes"].split("#")[0]
    rows = db.scalars(select(EventRsvpToken)).all()
    assert len(rows) == 1 and rows[0].token_hash == links.hash_token(token) and token not in rows[0].token_hash
    assert rows[0].tenant_id == tenant.id and rows[0].participant_id == anna.id
    # Zweiter Link ist ein anderer Zufall
    assert _issue(db, event, anna) != token
    # Ohne Basis-URL keine Knöpfe; nicht eingeladene Personen bekommen keinen Link
    assert links.mail_links(db, event, anna.id, None) is None
    assert links.mail_links(db, event, carla.id, "https://app.example.org") is None


def test_expiry_is_seven_days_after_the_event_and_follows_a_reschedule(db):
    _, _, event, anna, _, _ = _org(db)
    _issue(db, event, anna)
    row = db.scalar(select(EventRsvpToken))
    expected = datetime.combine(event.event_date, time(23, 59, 59), tzinfo=attendance.TZ) + timedelta(days=7)
    assert row.expires_at == expected
    previous_date, previous_start = event.event_date, event.start_time
    event.event_date = event.event_date + timedelta(days=20)
    attendance.on_event_rescheduled(db, event, previous_date, previous_start)
    db.refresh(row)
    assert row.expires_at == expected + timedelta(days=20)


def test_view_changes_nothing_and_answer_writes_with_channel_link(db):
    tenant, _, event, anna, beat, _ = _org(db)
    token = _issue(db, event, anna)
    client = _client(db)
    view = client.post("/api/public/event-rsvp/view", json={"token": token})
    assert view.status_code == 200
    body = view.json()
    assert body["state"] == "open" and body["rsvp"] is None and body["first_name"] == "Anna" and body["title"] == "Training"
    assert body["tenant_name"] == tenant.name
    # Datensparsam: keine Liste, keine Leitung, kein Nachname, keine Kennungen
    assert set(body) == {"tenant_name", "first_name", "title", "event_date", "event_end_date", "start_time", "end_time", "location",
                         "state", "deadline_at", "rsvp", "rsvp_late", "reason_category"}
    assert view.headers["cache-control"] == "no-store" and view.headers["referrer-policy"] == "no-referrer"
    row = _row(db, event, anna)
    assert row is None or row.rsvp is None
    answered = client.post("/api/public/event-rsvp/answer", json={"token": token, "rsvp": "accepted"})
    assert answered.status_code == 200 and answered.json()["rsvp"] == "accepted"
    row = _row(db, event, anna)
    assert row.rsvp == "accepted" and row.rsvp_channel == "link" and row.rsvp_by == anna.id
    audit = db.scalar(text("SELECT details_json FROM audit_log WHERE action = 'event.rsvp_link_answered'"))
    assert audit == {"rsvp": "accepted", "channel": "link"}
    # Zahl «per Link» für Werkzeuge und Dialog
    assert attendance.summaries(db, tenant.id, [event.id])[event.id].via_link == 1


def test_decline_takes_only_a_reason_from_the_list_and_keeps_an_app_note(db):
    _, _, event, anna, _, _ = _org(db)
    token = _issue(db, event, anna)
    client = _client(db)
    # Freie Notiz wird abgelehnt (R2), unbekannte Kategorie ebenso
    assert client.post("/api/public/event-rsvp/answer", json={"token": token, "rsvp": "declined", "reason_note": "Grippe"}).status_code == 422
    assert client.post("/api/public/event-rsvp/answer", json={"token": token, "rsvp": "declined", "reason_category": "krank"}).status_code == 422
    assert client.post("/api/public/event-rsvp/answer", json={"token": token, "rsvp": None}).status_code == 422
    response = client.post("/api/public/event-rsvp/answer", json={"token": token, "rsvp": "declined", "reason_category": "work"})
    assert response.status_code == 200 and response.json()["reason_category"] == "work"
    row = _row(db, event, anna)
    reason = db.get(EventAttendanceReason, row.id)
    assert row.rsvp == "declined" and reason.category == "work" and reason.note is None
    # Notiz aus der App bleibt bei erneuter Absage per Link erhalten
    reason.note = "Schicht"
    db.flush()
    client.post("/api/public/event-rsvp/answer", json={"token": token, "rsvp": "declined", "reason_category": "holiday"})
    db.refresh(reason)
    assert reason.category == "holiday" and reason.note == "Schicht"
    audit = list(db.scalars(text("SELECT details_json FROM audit_log WHERE action = 'event.rsvp_link_answered'")))
    assert audit and all("reason" not in str(entry) and "Schicht" not in str(entry) for entry in audit)


def test_every_invalid_link_gets_the_same_answer(db):
    tenant, _, event, anna, beat, _ = _org(db)
    token = _issue(db, event, anna)
    client = _client(db)

    def invalid() -> dict:
        response = client.post("/api/public/event-rsvp/view", json={"token": token})
        assert response.status_code == 404
        return response.json()

    unknown = client.post("/api/public/event-rsvp/view", json={"token": "x" * 43})
    assert unknown.status_code == 404
    expected = unknown.json()
    assert expected == {"detail": {"code": "link_invalid", "message": route.INVALID}}
    row = db.scalar(select(EventRsvpToken))
    # abgelaufen
    row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    assert invalid() == expected
    row.expires_at = links.expires_at(event)
    # widerrufen
    row.revoked_at = datetime.now(UTC)
    db.flush()
    assert invalid() == expected
    row.revoked_at = None
    # Schalter aus
    event.rsvp_link_enabled = False
    db.flush()
    assert invalid() == expected
    event.rsvp_link_enabled = True
    row.revoked_at = None  # gesperrte Termine widerrufen den Link endgültig (resolve)
    # vertraulich (Stufe über «intern»)
    event.classification = content_access.CONFIDENTIAL
    db.flush()
    assert invalid() == expected
    event.classification = content_access.INTERNAL
    row.revoked_at = None  # gesperrte Termine widerrufen den Link endgültig (resolve)
    # Anwesenheit ausgeschaltet
    event.attendance_enabled = False
    db.flush()
    assert invalid() == expected
    event.attendance_enabled = True
    row.revoked_at = None  # gesperrte Termine widerrufen den Link endgültig (resolve)
    # Person inaktiv
    anna.is_active = False
    db.flush()
    assert invalid() == expected
    anna.is_active = True
    db.flush()
    # 7 Tage nach dem Termin (auch wenn der gespeicherte Ablauf später wäre)
    event.event_date = datetime.now(attendance.TZ).date() - timedelta(days=9)
    row.expires_at = datetime.now(UTC) + timedelta(days=30)
    db.flush()
    assert invalid() == expected
    # Antwort auf einen ungültigen Link: gleich
    answer = client.post("/api/public/event-rsvp/answer", json={"token": token, "rsvp": "accepted"})
    assert answer.status_code == 404 and answer.json() == expected


def test_blocked_links_are_revoked_for_good_and_not_revived(db):
    """Security-Review D1: Anwesenheit bzw. Stufe zurückstellen belebt keine Links; Verschieben auch nicht."""
    _, _, event, anna, beat, _ = _org(db)
    token = _issue(db, event, anna)
    other = _issue(db, event, beat)
    event.classification = content_access.CONFIDENTIAL
    db.flush()
    assert links.resolve(db, token) is None
    # Der Job widerruft die übrigen Links des gesperrten Termins
    assert links.revoke_unlinkable(db) == 1
    event.classification = content_access.INTERNAL
    db.flush()
    assert links.resolve(db, token) is None and links.resolve(db, other) is None
    # Abgelaufene Links leben beim Verschieben nicht wieder auf
    fresh = _issue(db, event, anna)
    row = db.scalar(select(EventRsvpToken).where(EventRsvpToken.token_hash == links.hash_token(fresh)))
    row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db.flush()
    previous_date, previous_start = event.event_date, event.start_time
    event.event_date = event.event_date + timedelta(days=30)
    attendance.on_event_rescheduled(db, event, previous_date, previous_start)
    db.refresh(row)
    assert row.expires_at <= datetime.now(UTC)
    # Anwesenheit aus zieht die Links zurück
    token = _issue(db, event, anna)
    attendance_routes.put_attendance_settings(event.public_id, AttendanceSettingsUpdate(attendance_enabled=False), db=db, user=_user(beat, "admin"))
    attendance_routes.put_attendance_settings(event.public_id, AttendanceSettingsUpdate(attendance_enabled=True), db=db, user=_user(beat, "admin"))
    assert links.resolve(db, token) is None


def test_answer_rechecks_the_link_after_the_lock(db):
    """Security-Review D1: ein «Links zurückziehen», das vor der Antwort committet, gewinnt."""
    _, _, event, anna, _, _ = _org(db)
    token = _issue(db, event, anna)
    access = links.resolve(db, token)
    links.revoke_for_event(db, event)
    db.flush()
    with pytest.raises(links.AnswerRejected) as exc:
        links.answer(db, access, "accepted", None)
    assert exc.value.code == "invalid"
    row = _row(db, event, anna)
    assert row is None or row.rsvp is None


def test_no_longer_invited_person_loses_the_link(db):
    from app.models import CircleMember

    _, _, event, anna, _, _ = _org(db)
    token = _issue(db, event, anna)
    assert links.resolve(db, token) is not None
    db.query(CircleMember).filter(CircleMember.user_id == anna.id).delete()
    db.flush()
    assert links.resolve(db, token) is None


def test_confidential_events_never_get_links(db):
    _, _, event, anna, _, _ = _org(db)
    event.classification = content_access.CONFIDENTIAL
    db.flush()
    assert links.mail_links(db, event, anna.id, "https://app.example.org") is None
    assert links.link_available(event) is False and links.event_linkable(event) is False


def test_states_after_a_valid_link_deadline_start_cancelled(db):
    _, _, event, anna, _, _ = _org(db)
    token = _issue(db, event, anna)
    client = _client(db)
    event.rsvp_deadline_at = datetime.now(UTC) - timedelta(minutes=5)
    db.flush()
    view = client.post("/api/public/event-rsvp/view", json={"token": token}).json()
    assert view["state"] == "deadline"
    response = client.post("/api/public/event-rsvp/answer", json={"token": token, "rsvp": "accepted"})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "rsvp_deadline"
    event.rsvp_deadline_at = None
    event.is_cancelled = True
    db.flush()
    assert client.post("/api/public/event-rsvp/view", json={"token": token}).json()["state"] == "cancelled"
    assert client.post("/api/public/event-rsvp/answer", json={"token": token, "rsvp": "declined"}).status_code == 409
    event.is_cancelled = False
    event.event_date = datetime.now(attendance.TZ).date() - timedelta(days=1)
    db.flush()
    assert client.post("/api/public/event-rsvp/view", json={"token": token}).json()["state"] == "started"
    # Nach der Frist gibt es auch keine neuen Links
    assert links.mail_links(db, event, anna.id, "https://app.example.org") is None


def test_people_with_login_get_the_link_too(db):
    """R4: auch Personen mit Login - Anna ist ein Konto mit Rolle «reader»."""
    _, _, event, anna, _, _ = _org(db)
    assert anna.email and _issue(db, event, anna)


def test_foreign_tenant_never_sees_or_reaches_the_link(db):
    tenant, _, event, anna, _, _ = _org(db)
    token = _issue(db, event, anna)
    other = make_tenant(db, "Fremde Organisation")
    make_app_user(db, "fremd-rsvp@example.com", tenant_id=other.id, first_name="F", last_name="F")
    access = links.resolve(db, token)
    assert access is not None and access.event.tenant_id == tenant.id
    assert not any(link.kind == "event_rsvp" for link in collect_all(db, other.id))
    entries = [link for link in collect_all(db, tenant.id) if link.kind == "event_rsvp"]
    assert len(entries) == 1 and entries[0].id == str(event.public_id) and entries[0].params["count"] == 1
    # Keine Personennamen in der Übersicht
    assert "Anna" not in str(entries[0])
    # Fremde Organisation kann die Links des Termins nicht zurückziehen
    foreign_admin = make_current_user(other.id, "admin")
    with pytest.raises(Exception) as exc:
        attendance_routes.revoke_rsvp_links(event.public_id, db=db, user=foreign_admin)
    assert getattr(exc.value, "status_code", None) == 404
    assert links.resolve(db, token) is not None


def test_link_binds_the_tenant_for_row_level_security(db):
    from app.core.tenant_scope import bind_tenant_scope, bound_tenant_id

    tenant, _, event, anna, _, _ = _org(db)
    token = _issue(db, event, anna)
    bind_tenant_scope(db, None)
    try:
        assert links.resolve(db, token) is not None
        assert bound_tenant_id(db) == tenant.id
        bind_tenant_scope(db, None)
        assert links.resolve(db, "x" * 43) is None
        assert bound_tenant_id(db) is None
    finally:
        bind_tenant_scope(db, None)


def test_switch_off_revokes_and_revoke_route_needs_manage_right(db):
    _, _, event, anna, beat, _ = _org(db)
    token = _issue(db, event, anna)
    _issue(db, event, beat)
    leader = _user(beat, "admin")
    read = attendance_routes.get_event_attendance(event.public_id, db=db, user=leader)
    assert read.rsvp_link_enabled and read.rsvp_link_available and read.rsvp_link_active == 2
    # Leser ohne «Anwesenheit erfassen» und ohne Leitung: kein Zurückziehen
    with pytest.raises(Exception) as exc:
        attendance_routes.revoke_rsvp_links(event.public_id, db=db, user=_user(anna, "reader"))
    assert getattr(exc.value, "status_code", None) == 403
    result = attendance_routes.revoke_rsvp_links(event.public_id, db=db, user=leader)
    assert result.rsvp_link_active == 0 and links.resolve(db, token) is None
    # Schalter aus zieht neu ausgestellte Links zurück; wieder an belebt sie nicht
    token = _issue(db, event, anna)
    attendance_routes.put_attendance_settings(event.public_id, AttendanceSettingsUpdate(rsvp_link_enabled=False), db=db, user=leader)
    assert event.rsvp_link_enabled is False and links.mail_links(db, event, anna.id, "https://app.example.org") is None
    attendance_routes.put_attendance_settings(event.public_id, AttendanceSettingsUpdate(rsvp_link_enabled=True), db=db, user=leader)
    assert links.resolve(db, token) is None


def test_at_most_five_active_links_per_person_and_event(db):
    _, _, event, anna, _, _ = _org(db)
    tokens = [_issue(db, event, anna) for _ in range(links.MAX_ACTIVE_LINKS + 2)]
    active = db.scalars(select(EventRsvpToken).where(EventRsvpToken.revoked_at.is_(None))).all()
    assert len(active) == links.MAX_ACTIVE_LINKS
    assert links.resolve(db, tokens[0]) is None and links.resolve(db, tokens[-1]) is not None


def test_cleanup_removes_old_links(db):
    _, _, event, anna, _, _ = _org(db)
    _issue(db, event, anna)
    row = db.scalar(select(EventRsvpToken))
    row.revoked_at = datetime.now(UTC) - timedelta(days=31)
    db.flush()
    assert links.cleanup(db) == 1
    assert db.scalar(select(EventRsvpToken.id)) is None


def test_rate_limit_applies_per_ip_and_per_link(db, monkeypatch):
    from fastapi import HTTPException

    _, _, event, anna, _, _ = _org(db)
    token = _issue(db, event, anna)
    keys: list[str] = []

    def limited(key, *, limit, period_seconds):
        keys.append(key)
        if len([k for k in keys if k == key]) > limit:
            raise HTTPException(status_code=429, detail={"code": "rate_limited"})

    monkeypatch.setattr(route, "enforce_rate_limit", limited)
    client = _client(db)
    codes = [client.post("/api/public/event-rsvp/answer", json={"token": token, "rsvp": "accepted"}).status_code for _ in range(21)]
    assert codes[:20] == [200] * 20 and codes[20] == 429
    assert any(key.startswith("event-rsvp-ip:answer:") for key in keys)
    assert any(key == f"event-rsvp-token:answer:{links.hash_token(token)[:16]}" for key in keys)
    assert all(token not in key for key in keys)


def test_assistant_sees_answers_via_link_only_as_a_number(db):
    from app.claude_access.tools import stats as stats_tool

    tenant, _, event, anna, beat, _ = _org(db)
    rows = {row.participant_id: row for row in attendance.sync_rows(db, event)}
    attendance.set_rsvp(db, event, rows[anna.id], "accepted", actor_id=anna.id, channel="link")
    attendance.set_rsvp(db, event, rows[beat.id], "accepted", actor_id=beat.id, channel="app")
    db.flush()
    summary = attendance.summaries(db, tenant.id, [event.id])[event.id]
    assert summary.via_link == 1 and summary.accepted == 2
    assert stats_tool._summary(summary)["davon_per_link"] == 1
    assert _future() > datetime.now(attendance.TZ).date()
