"""Abschluss-Check (hocX 1.18, D1/D2): Datenprüfungen, Textregeln, Ignorieren/Rückgängig, Rechte,
Mandantentrennung (RLS), Modus je Regel, Zähler ohne Inhalt und Selbstkorrektur-Job."""
from __future__ import annotations

import re
import time
from datetime import date, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app.api.routes import admin_assistant
from app.api.routes import protocol_close_check as routes
from app.core.permissions import P
from app.core.tenant_scope import bind_tenant_scope
from app.models import Circle, CircleMember, EventAttendance
from app.services import ui_preference_service
from app.services.close_check import review, store, text_rules
from app.services.close_check.model import finding_key
from app.services.close_check.rules import RULES
from tests.factories import (
    make_app_user,
    make_current_user,
    make_event,
    make_protocol,
    make_protocol_element,
    make_protocol_element_block,
    make_protocol_text,
    make_protocol_todo,
    make_template,
    make_tenant,
)
from app.core.swiss_date import swiss_today

EDIT = frozenset({P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS, P.MEETINGS_EDIT, P.TODOS_COMPLETE_OWN})
READ = frozenset({P.MEETINGS_READ, P.MEETINGS_READ_DRAFTS})


def _user(person, permissions=EDIT):
    return make_current_user(person.tenant_id, user_id=person.id, permissions=permissions)


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Abschluss-Check-Organisation")
    template = make_template(db, tenant.id, "Vorstand")
    writer = make_app_user(db, "close-check-writer@example.com", tenant_id=tenant.id, role_code="writer", first_name="Lea", last_name="Muster")
    other = make_app_user(db, "close-check-other@example.com", tenant_id=tenant.id, role_code="reader", first_name="Tim", last_name="Keller")
    protocol = make_protocol(db, tenant.id, template.id, "AC-1", date(2026, 12, 15), status="vorbereitet")
    element = make_protocol_element(db, protocol.id, 0, "Anlässe")
    text_block = make_protocol_element_block(db, element.id, {}, 0, element_type_code="text")
    todo_block = make_protocol_element_block(db, element.id, {}, 1, element_type_code="todo")
    db.flush()
    return SimpleNamespace(tenant=tenant, template=template, writer=writer, other=other, protocol=protocol, element=element,
                           text_block=text_block, todo_block=todo_block, user=_user(writer))


def _check(db, org, user=None):
    return routes.run_close_check(org.protocol.public_id, db=db, user=user or org.user)


def _rules(result) -> list[str]:
    return [finding["rule"] for finding in result["findings"]]


def _finding(result, rule):
    return next(finding for finding in result["findings"] if finding["rule"] == rule)


# ── Datenprüfungen ────────────────────────────────────────────────────────


def test_todo_without_due_and_assignee_and_past_due(db, org):
    bare = make_protocol_todo(db, org.todo_block.id, "Zelte flicken", 0)
    past = make_protocol_todo(db, org.todo_block.id, "Budget erstellen", 1)
    past.due_date = date(2026, 12, 1)
    past.assigned_participant_id = org.other.id
    complete = make_protocol_todo(db, org.todo_block.id, "Flyer drucken", 2)
    complete.due_date = date(2027, 1, 10)
    complete.assigned_participant_id = org.other.id
    db.flush()
    result = _check(db, org)
    by_rule = {}
    for finding in result["findings"]:
        by_rule.setdefault(finding["rule"], []).append(finding["object_ref"]["id"])
    assert by_rule["todo_no_due"] == [str(bare.public_id)]
    assert by_rule["todo_no_assignee"] == [str(bare.public_id)]
    assert by_rule["todo_due_past"] == [str(past.public_id)]
    assert str(complete.public_id) not in sum(by_rule.values(), [])
    finding = _finding(result, "todo_no_due")
    # Festes Format für die Oberfläche
    assert finding["group"] == "incomplete" and finding["level"] == "notice" and finding["presentation"] == "normal"
    assert finding["action"] == {"type": "open_todo", "prefill": {"todo_id": str(bare.public_id)}}
    assert finding["block_id"] == str(org.todo_block.public_id) and finding["excerpt"] == "Zelte flicken"
    assert finding["reason"]["code"] == "todo_no_due" and len(finding["content_hash"]) == 32


def test_assignee_left_and_absent(db, org):
    todo = make_protocol_todo(db, org.todo_block.id, "Material zählen", 0)
    todo.due_date = date(2027, 1, 10)
    todo.assigned_participant_id = org.other.id
    org.other.left_at = date(2026, 1, 1)
    db.add(EventAttendance(tenant_id=org.tenant.id, event_id=org.protocol.event_id, participant_id=org.other.id,
                           participant_name_snapshot="Tim Keller", status="absent"))
    db.flush()
    rules = _rules(_check(db, org))
    assert "todo_assignee_left" in rules and "todo_assignee_absent" in rules
    assert RULES["todo_assignee_absent"].level == "hint"


def test_attendance_missing_and_empty_agenda_item(db, org):
    attendance_element = make_protocol_element(db, org.protocol.id, 1, "Anwesenheit")
    make_protocol_element_block(db, attendance_element.id, {}, 0, element_type_code="attendance")
    empty = make_protocol_element(db, org.protocol.id, 2, "Verschiedenes")
    make_protocol_element_block(db, empty.id, {}, 0, element_type_code="text")
    db.add(EventAttendance(tenant_id=org.tenant.id, event_id=org.protocol.event_id, participant_id=org.other.id,
                           participant_name_snapshot="Tim Keller"))
    db.flush()
    result = _check(db, org)
    rules = _rules(result)
    assert "attendance_missing" in rules
    empties = [finding for finding in result["findings"] if finding["rule"] == "agenda_empty"]
    # «Anlässe» hat einen (leeren) Text- und Aufgabenblock -> ebenfalls leer; «Verschiedenes» leer
    assert {finding["element_id"] for finding in empties} == {str(org.element.public_id), str(empty.public_id)}
    row = db.scalar(select(EventAttendance).where(EventAttendance.event_id == org.protocol.event_id))
    row.status = "present"
    make_protocol_text(db, org.text_block.id, "Bericht folgt mündlich.")
    db.flush()
    rules = _rules(_check(db, org))
    assert "attendance_missing" not in rules
    assert [f for f in _check(db, org)["findings"] if f["rule"] == "agenda_empty" and f["element_id"] == str(org.element.public_id)] == []


def test_new_event_without_time_but_never_without_location(db, org):
    event = make_event(db, org.tenant.id, "Waldputzete", date(2027, 3, 14))
    event.origin_protocol_id = org.protocol.id
    db.flush()
    finding = _finding(_check(db, org), "event_no_time")
    assert finding["object_ref"] == {"type": "event", "id": str(event.public_id)}
    assert "event_no_location" not in RULES  # Entscheid §11: «Termin ohne Ort» ist kein Hinweis


def test_reading_circle_empty(db, org):
    circle = Circle(tenant_id=org.tenant.id, name="Nur ich")
    db.add(circle)
    db.flush()
    db.add(CircleMember(tenant_id=org.tenant.id, circle_id=circle.id, kind="user", user_id=org.writer.id))
    org.protocol.reading_circle_id = circle.id
    db.flush()
    assert "reading_circle_empty" in _rules(_check(db, org))
    db.add(CircleMember(tenant_id=org.tenant.id, circle_id=circle.id, kind="user", user_id=org.other.id))
    db.flush()
    assert "reading_circle_empty" not in _rules(_check(db, org))


def test_duplicate_and_not_discussed_todos_from_readable_earlier_protocols(db, org):
    earlier = make_protocol(db, org.tenant.id, org.template.id, "AC-0", date(2026, 11, 10), status="abgeschlossen")
    old_element = make_protocol_element(db, earlier.id, 0, "Pendenzen")
    old_block = make_protocol_element_block(db, old_element.id, {}, 0, element_type_code="todo")
    overdue = make_protocol_todo(db, old_block.id, "Hallenschlüssel zurückgeben", 0)
    overdue.due_date = date(2026, 12, 1)
    make_protocol_todo(db, old_block.id, "Neue Trikots für Junioren bestellen", 1)
    current = make_protocol_todo(db, org.todo_block.id, "Neue Trikots für Junioren bestellen", 0)
    current.due_date = date(2027, 1, 10)
    current.assigned_participant_id = org.other.id
    db.flush()
    result = _check(db, org)
    assert _finding(result, "todo_duplicate")["object_ref"]["id"] == str(current.public_id)
    not_discussed = _finding(result, "todos_not_discussed")
    assert not_discussed["action"]["prefill"]["todo_ids"] == [str(overdue.public_id)]
    # Kommt die Pendenz im Text vor, gilt sie als besprochen
    make_protocol_text(db, org.text_block.id, "Hallenschlüssel zurückgeben: noch offen.")
    db.flush()
    assert "todos_not_discussed" not in _rules(_check(db, org))


# ── Textregeln über die API ──────────────────────────────────────────────


def test_text_event_and_contacts_in_internal_protocol(db, org):
    make_protocol_text(db, org.text_block.id, "Samstag, 14. März, 14 Uhr Waldputzete beim Pfadiheim.\nTim ist erreichbar unter 079 555 12 34.")
    db.flush()
    result = _check(db, org)
    event = _finding(result, "text_event")
    assert event["group"] == "suggestion" and event["action"]["type"] == "create_event"
    assert event["action"]["prefill"] == {"event_date": "2027-03-14", "start_time": "14:00", "title": "Waldputzete"}
    assert event["block_id"] == str(org.text_block.public_id) and event["element_id"] == str(org.element.public_id)
    contacts = _finding(result, "contacts_in_text")
    assert contacts["action"]["type"] == "raise_classification" and contacts["reason"]["params"]["kinds"] == ["phone"]
    # Kontaktdaten im Fliesstext gehören unter «Unvollständig» (Konzept §10), nicht unter «Vorschläge»
    assert contacts["group"] == "incomplete"
    # Vertrauliches Protokoll: keine Kontaktdaten-Hinweise (Person mit Clearance «vertraulich»)
    org.protocol.classification = 2
    db.flush()
    confidential = make_current_user(org.tenant.id, user_id=org.writer.id, permissions=EDIT, max_classification=2)
    assert "contacts_in_text" not in _rules(_check(db, org, confidential))


def test_existing_event_that_day_suggests_linking(db, org):
    existing = make_event(db, org.tenant.id, "Waldputzete", date(2027, 3, 14))
    make_protocol_text(db, org.text_block.id, "Am 14.3. um 14 Uhr Waldputzete beim Pfadiheim.")
    db.flush()
    event = _finding(_check(db, org), "text_event")
    assert event["action"] == {"type": "link_event", "prefill": {"event_id": str(existing.public_id), "event_date": "2027-03-14"}}


def test_shadow_rules_are_counted_but_not_shown(db, org):
    make_protocol_text(db, org.text_block.id, "Lea organisiert bis Ende Monat die Zelte fürs Pfingstlager.")
    db.flush()
    before = store.stats(db, since=store.window_start(1)).get("text_todo", {}).get("shadow", 0)
    assert RULES["text_todo"].default_mode == "shadow"
    assert "text_todo" not in _rules(_check(db, org))
    assert store.stats(db, since=store.window_start(1))["text_todo"]["shadow"] == before + 1
    store.set_mode(db, "text_todo", "active", reason="console")
    finding = _finding(_check(db, org), "text_todo")
    assert finding["action"]["prefill"]["assignee_id"] == str(org.writer.public_id)
    assert finding["action"]["prefill"]["due_date"] == "2026-12-31"
    store.set_mode(db, "text_todo", "quiet", reason="console")
    assert _finding(_check(db, org), "text_todo")["presentation"] == "collapsed"
    store.set_mode(db, "text_todo", "off", reason="console")
    assert "text_todo" not in _rules(_check(db, org))


def test_muted_rule_per_person(db, org):
    make_protocol_todo(db, org.todo_block.id, "Zelte flicken", 0)
    db.flush()
    assert "todo_no_due" in _rules(_check(db, org))
    ui_preference_service.save(db, org.user, store.MUTED_KEY, {"rules": ["todo_no_due"]})
    assert "todo_no_due" not in _rules(_check(db, org))
    with pytest.raises(ui_preference_service.InvalidPreferenceValue):
        ui_preference_service.validate(store.MUTED_KEY, {"rules": ["gibt_es_nicht"]})


# ── Ignorieren / Rückgängig ──────────────────────────────────────────────


def test_ignore_keeps_hint_collapsed_until_content_changes_and_undo(db, org):
    todo = make_protocol_todo(db, org.todo_block.id, "Zelte flicken", 0)
    todo.assigned_participant_id = org.other.id
    db.flush()
    finding = _finding(_check(db, org), "todo_no_due")
    payload = routes.DecisionWrite(key=finding["key"], content_hash=finding["content_hash"], decision="ignored")
    before = store.stats(db, since=store.window_start(1)).get("todo_no_due", {}).get("ignored", 0)
    routes.post_close_check_decision(org.protocol.public_id, payload, db=db, user=org.user)
    assert store.stats(db, since=store.window_start(1))["todo_no_due"]["ignored"] == before + 1
    # Auch für eine andere bearbeitende Person: nur noch eingeklappt, mit wer/wann
    other_editor = make_app_user(db, "close-check-third@example.com", tenant_id=org.tenant.id, role_code="writer")
    result = _check(db, org, _user(other_editor))
    assert "todo_no_due" not in _rules(result)
    assert result["ignored_count"] == 1
    decided = result["decided"][0]
    assert decided["key"] == finding["key"] and decided["decided_by"]["id"] == str(org.writer.public_id)
    # Wesentliche Änderung (anderer Text): wieder normal
    todo.task = "Alle Zelte flicken und waschen"
    db.flush()
    again = _check(db, org)
    assert "todo_no_due" in _rules(again) and again["ignored_count"] == 0
    # Gleicher Text wie beim Ignorieren, nur Leerraum/Gross-klein anders: bleibt ignoriert
    todo.task = "  zelte   FLICKEN "
    db.flush()
    assert "todo_no_due" not in _rules(_check(db, org))
    routes.delete_close_check_decision(org.protocol.public_id, key=finding["key"], db=db, user=org.user)
    assert "todo_no_due" in _rules(_check(db, org))
    with pytest.raises(HTTPException) as missing:
        routes.delete_close_check_decision(org.protocol.public_id, key=finding["key"], db=db, user=org.user)
    assert missing.value.status_code == 404


def test_repeated_decision_counts_only_once(db, org):
    make_protocol_todo(db, org.todo_block.id, "Zelte flicken", 0)
    db.flush()
    finding = _finding(_check(db, org), "todo_no_due")
    payload = routes.DecisionWrite(key=finding["key"], content_hash=finding["content_hash"], decision="accepted")
    before = store.stats(db, since=store.window_start(1)).get("todo_no_due", {}).get("accepted", 0)
    for _ in range(3):
        routes.post_close_check_decision(org.protocol.public_id, payload, db=db, user=org.user)
    assert store.stats(db, since=store.window_start(1))["todo_no_due"]["accepted"] == before + 1


def test_pathological_text_runs_in_linear_time():
    ctx = text_rules.TextContext(protocol_date=date(2026, 12, 15), people=(text_rules.Person("p", "Lea", "Muster"),))
    for value in ("." * 200_000, "[" * 200_000, "!" * 200_000, "?" * 200_000, "a. " * 70_000, "Lea " * 60_000):
        started = time.perf_counter()
        text_rules.analyse([text_rules.TextBlock("b", value)], ctx)
        text_rules.has_link(value)
        assert time.perf_counter() - started < 3, value[:10]


def test_decision_only_for_current_finding_with_matching_hash(db, org):
    make_protocol_todo(db, org.todo_block.id, "Zelte flicken", 0)
    db.flush()
    finding = _finding(_check(db, org), "todo_no_due")
    for key, content_hash in ((finding["key"], "0" * 32), ("todo_no_due:00000000-0000-0000-0000-000000000000", finding["content_hash"])):
        with pytest.raises(HTTPException) as error:
            routes.post_close_check_decision(
                org.protocol.public_id, routes.DecisionWrite(key=key, content_hash=content_hash, decision="ignored"), db=db, user=org.user,
            )
        assert error.value.status_code == 409


# ── Rechte und Mandanten ─────────────────────────────────────────────────


def test_only_editors_of_readable_open_protocols(db, org):
    with pytest.raises(HTTPException) as forbidden:
        _check(db, org, _user(org.other, READ))
    assert forbidden.value.status_code == 403
    foreign_tenant = make_tenant(db, "Fremde Organisation")
    stranger = make_app_user(db, "close-check-stranger@example.com", tenant_id=foreign_tenant.id, role_code="writer")
    with pytest.raises(HTTPException) as hidden:
        _check(db, org, _user(stranger))
    assert hidden.value.status_code == 404
    with pytest.raises(HTTPException) as unknown:
        routes.run_close_check(org.template.public_id, db=db, user=org.user)
    assert unknown.value.status_code == 404
    org.protocol.status = "abgeschlossen"
    db.flush()
    with pytest.raises(HTTPException) as closed:
        _check(db, org)
    assert closed.value.status_code == 409


def test_decisions_are_tenant_isolated_under_rls(db, org):
    make_protocol_todo(db, org.todo_block.id, "Zelte flicken", 0)
    db.flush()
    finding = _finding(_check(db, org), "todo_no_due")
    routes.post_close_check_decision(
        org.protocol.public_id, routes.DecisionWrite(key=finding["key"], content_hash=finding["content_hash"], decision="ignored"),
        db=db, user=org.user,
    )
    assert db.scalar(text("SELECT tenant_id FROM protocol_check_decision WHERE protocol_id = :p"), {"p": org.protocol.id}) == org.tenant.id
    foreign = make_tenant(db, "Andere Organisation RLS")
    db.flush()
    db.execute(text("SET LOCAL ROLE hocx_app"))
    try:
        bind_tenant_scope(db, foreign.id)
        assert db.scalar(text("SELECT count(*) FROM protocol_check_decision WHERE protocol_id = :p"), {"p": org.protocol.id}) == 0
        # Fremdes Protokoll ist unsichtbar: der Trigger findet keinen Mandanten -> Eintrag scheitert
        connection = db.connection()
        with pytest.raises(DBAPIError):
            with connection.begin_nested():
                connection.execute(text(
                    "INSERT INTO protocol_check_decision (tenant_id, protocol_id, finding_key, content_hash, decision) "
                    "VALUES (:t, :p, 'todo_no_due:x', :h, 'ignored')"
                ), {"t": foreign.id, "p": org.protocol.id, "h": "a" * 32})
        # Zähler: nur über die Funktion, nie direkt
        with pytest.raises(DBAPIError):
            with connection.begin_nested():
                connection.execute(text("INSERT INTO close_check_rule_stat (day, rule, source, outcome, count) VALUES ((now() AT TIME ZONE 'Europe/Zurich')::date, 'x', 'local', 'shown', 1)"))
        db.execute(text("SELECT public.hocx_close_check_count(ARRAY['todo_no_due'], 'local', 'shown')"))
    finally:
        bind_tenant_scope(db, None)
        db.execute(text("RESET ROLE"))


def test_performance_sixty_blocks(db, org):
    for index in range(20):
        element = make_protocol_element(db, org.protocol.id, index + 1, f"Traktandum {index}")
        for position in range(3):
            block = make_protocol_element_block(db, element.id, {}, position, element_type_code="text")
            make_protocol_text(db, block.id, f"Bericht {index}.{position}: Am 14.3. um 14 Uhr Training in der Turnhalle. Lea klärt bis 10.1. ab, ob alles bereit ist.")
    db.flush()
    started = time.perf_counter()
    _check(db, org)
    elapsed = time.perf_counter() - started
    # Ziel < 300 ms; mit Spielraum für langsame CI-Runner
    assert elapsed < 1.5, elapsed


# ── Konsole und Selbstkorrektur ──────────────────────────────────────────


def _stat(db, rule, outcome, count, day=None):
    db.execute(text(
        "INSERT INTO close_check_rule_stat (day, rule, source, outcome, count) VALUES (:day, :rule, 'local', :outcome, :count) "
        "ON CONFLICT (day, rule, source, outcome) DO UPDATE SET count = close_check_rule_stat.count + EXCLUDED.count"
    ), {"day": day or swiss_today(), "rule": rule, "outcome": outcome, "count": count})


def _ignored_in_tenants(db, rule, count):
    """Ignorierte Entscheide derselben Regel in ``count`` Organisationen (für die Mindestzahl im Job)."""
    for index in range(count):
        tenant = make_tenant(db, f"Job-Organisation {rule} {index}")
        protocol = make_protocol(db, tenant.id, make_template(db, tenant.id).id, f"J-{index}", date(2026, 12, 1))
        db.execute(text(
            "INSERT INTO protocol_check_decision (tenant_id, protocol_id, finding_key, content_hash, decision) "
            "VALUES (0, :p, :key, :h, 'ignored')"
        ), {"p": protocol.id, "key": f"{rule}:job{index}", "h": "d" * 32})


def test_review_job_quiets_then_switches_off_and_respects_console(db):
    db.execute(text("DELETE FROM close_check_rule_state"))
    db.execute(text("DELETE FROM close_check_rule_stat"))
    db.execute(text("DELETE FROM protocol_check_decision"))
    _ignored_in_tenants(db, "todo_no_due", 3)
    _ignored_in_tenants(db, "agenda_empty", 3)
    # Viele Fälle, aber nur aus einer Organisation: kein Wechsel
    _ignored_in_tenants(db, "attendance_missing", 1)
    _stat(db, "attendance_missing", "ignored", 100)
    _stat(db, "todo_no_due", "ignored", 25)
    _stat(db, "todo_no_due", "accepted", 5)
    _stat(db, "event_no_time", "ignored", 10)  # zu wenige Fälle
    _stat(db, "agenda_empty", "ignored", 40)
    store.set_mode(db, "agenda_empty", "active", reason="console")
    result = review.run(db)
    assert result["changed"] == [{"rule": "todo_no_due", "mode": "quiet", "cases": 30, "ignored": 25}]
    modes = store.modes(db)
    assert modes["todo_no_due"] == "quiet" and modes["event_no_time"] == "active" and modes["agenda_empty"] == "active"
    assert modes["attendance_missing"] == "active"
    # Idempotent: am selben Tag kein zweiter Wechsel
    assert review.run(db)["changed"] == []
    # Nach dem Wechsel wieder über der Schwelle -> aus
    db.execute(text("UPDATE close_check_rule_state SET changed_at = now() - interval '3 days' WHERE rule = 'todo_no_due'"))
    _stat(db, "todo_no_due", "ignored", 31, day=swiss_today() - timedelta(days=1))
    db.execute(text("UPDATE protocol_check_decision SET decided_at = now() - interval '1 day' WHERE finding_key LIKE 'todo_no_due:%'"))
    assert review.run(db)["changed"][0]["mode"] == "off"
    assert store.modes(db)["todo_no_due"] == "off"


def test_admin_console_lists_rules_and_sets_mode(db):
    admin = SimpleNamespace(email="owner@example.com", admin_id=1)
    listed = admin_assistant.get_close_check_rules(db=db, admin=admin)
    assert {row["rule"] for row in listed["rules"]} == set(RULES)
    result = admin_assistant.put_close_check_rule("text_todo", admin_assistant.CloseCheckModeUpdate(mode="active"), db=db, admin=admin)
    row = next(row for row in result["rules"] if row["rule"] == "text_todo")
    assert row["mode"] == "active" and row["mode_reason"] == "console"
    with pytest.raises(HTTPException) as unknown:
        admin_assistant.put_close_check_rule("gibt_es_nicht", admin_assistant.CloseCheckModeUpdate(mode="off"), db=db, admin=admin)
    assert unknown.value.status_code == 404


# ── Textregeln einzeln (ohne Datenbank) ──────────────────────────────────


def _hits(sentence, protocol_date, **context):
    ctx = text_rules.TextContext(protocol_date=protocol_date, **context)
    return [(hit.rule, hit.prefill) for hit in text_rules.analyse([text_rules.TextBlock("b", sentence)], ctx)]


def test_year_rollover_leap_year_and_swiss_formats():
    december = date(2026, 12, 15)
    assert _hits("Elternabend am 14.1. um 19 Uhr in der Aula.", december)[0][1]["event_date"] == "2027-01-14"
    # Vergangenes im selben Jahr (unter 180 Tagen zurück) bleibt Vergangenheit und meldet nichts
    assert _hits("Elternabend am 3.12. um 19 Uhr in der Aula.", december) == []
    assert _hits("Skitag am 29.2. um 8 Uhr beim Bahnhof.", date(2028, 2, 10))[0][1]["event_date"] == "2028-02-29"
    assert _hits("Skitag am 29.2. um 8 Uhr beim Bahnhof.", date(2027, 2, 10)) == []
    assert _hits("Probe: Samstag, 14. März 2027, 9h30 im Singsaal.", december)[0][1]["start_time"] == "09:30"
    assert _hits("GV am 20.03.2027 um 19.30 Uhr.", december)[0][1]["event_date"] == "2027-03-20"


def test_single_signal_and_exclusions_never_report():
    day = date(2026, 12, 15)
    for sentence in (
        "Am 14.3. ist es so weit.",                        # nur Datum
        "Anmeldeschluss Lager: 14.3.",                     # Frist
        "Bitte bis 14.3. um 12 Uhr anmelden.",             # Frist mit Uhrzeit
        "Das Training am 18.12. um 18 Uhr fällt aus.",     # Absage
        "Siehe Traktandum 4.2. um 20 Uhr.",                # Traktandennummer
        "Wann ist das Lager am 14.3. um 9 Uhr?",           # Frage
    ):
        assert [rule for rule, _ in _hits(sentence, day) if rule == "text_event"] == [], sentence


def test_org_contacts_and_generic_mailboxes_are_not_personal():
    day = date(2026, 12, 15)
    org = text_rules.org_contact_keys("sekretariat@musterverein.example", "031 555 01 02", "CH93 0076 2011 6238 5295 7")
    assert _hits("Fragen an sekretariat@musterverein.example oder 031 555 01 02.", day, org_contacts=org) == []
    assert _hits("Anmeldung an info@beispiel.example.", day) == []
    assert _hits("Einzahlung auf CH93 0076 2011 6238 5295 7.", day, org_contacts=org) == []
    assert [rule for rule, _ in _hits("Neue Nummer von Lea: 079 555 12 34.", day)] == ["contacts_in_text"]


def test_finding_key_format_matches_database_check():
    key = finding_key("text_event", "0193b7c2-1111-7aaa-8bbb-123456789abc", "deadbeef0123")
    assert key == "text_event:0193b7c2-1111-7aaa-8bbb-123456789abc:deadbeef0123"
    assert re.fullmatch(routes.KEY_PATTERN, key)

