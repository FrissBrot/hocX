"""KI-Assistent: Termine mit allen Feldern (hocX 1.19, QW2/QW3, Entscheid A2 vom 24.12.2026).

- ``events_list`` im Kanal assistant: Organisation/Leitung als ANON-Platzhalter, «meine_rollen»,
  Sortierung neueste zuerst («letzter …»), Titel-/Tag-Suche über ``resolve_query`` (Namen treffen nie).
- ``event_get``: Teilnehmende, Spezialrollen mit Namen aus den Einstellungen (ausgeblendete nie),
  Zusatzfelder, Zahlen zur Anwesenheit; Rückmeldung je Person nur mit «Anwesenheit führen».
- Der Connector bleibt ohne Personenlisten.
"""
from __future__ import annotations

import json
import re
from datetime import date, time

from sqlalchemy import text

from app.assistant import service
from app.models.entities import EventAttendance, Tenant
from tests.factories import make_app_user, make_event
from tests.test_assistant_a2 import ROUTER_DATA, _final, _ready, _sent, _tool_text, _user, fake_provider, tool_phase_in_test_session  # noqa: F401
from tests.test_claude_access import _call, _connection, _payload, club, connector_settings  # noqa: F401 - Fixtures
from tests.test_claude_access_areas import areas  # noqa: F401 - Fixture


def _data(text: str):
    from tests.assistant_eval.harness import tool_json

    data = tool_json(text)
    assert data is not None, text[:500]
    return data


def _ask(db, fake, person, calls, question: str, answer):
    fake.replies = {"einordnung": [json.dumps({**ROUTER_DATA, "group": "events", "search_de": "Termin"})]}
    fake.tool_replies = [*[[call] for call in calls], answer]
    return service.ask(db, _user(db, person), question=question, area="events", locale="de")


def test_events_list_sends_organisation_and_leadership_as_placeholders(db, areas, fake_provider):  # noqa: F811
    tenant, anna, admin = areas["tenant"], areas["anna"], areas["admin"]
    _ready(db, tenant, anna)
    areas["old_event"].organizer_ids = [admin.id]
    db.flush()
    seen = {}

    def answer(request):
        data = _data(_tool_text(request))
        first = data["termine"][0]
        seen["first"] = first
        person = first["organisation"][0]
        assert re.fullmatch(r"\[Person \d+\]", person), first
        return _final(f"Organisiert hat es {person}.", sources=[first["quelle"]["kennung"]])

    result = _ask(db, fake_provider, anna, [("events_list", {"order": "newest", "query": "Treffen", "date_from": "2020-01-01"})],
                  "Wer hat das letzte Treffen organisiert?", answer)
    assert result.kind == "data_answer", result
    assert "Vera Vorstand" in result.text
    sent = _sent(fake_provider)
    for secret in ("Vera", "Vorstand", "Anna Muster"):
        assert secret not in sent, secret
    assert seen["first"]["titel"] == "Altes Treffen"


def test_events_list_order_newest_and_only_mine(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    make_event(db, tenant.id, title="Zwischentreffen", event_date=date(2025, 6, 1))
    db.flush()

    def answer(request):
        newest = _data(_tool_text(request, 0))
        mine = _data(_tool_text(request, 1))
        assert newest["reihenfolge"] == "neueste zuerst"
        dates = [item["datum"] for item in newest["termine"]]
        assert dates == sorted(dates, reverse=True), dates
        # anna leitet nur das Sommerlager
        assert [item["meine_rollen"] for item in mine["termine"]] == [["leitung"]], mine
        return _final("ok", sources=[mine["termine"][0]["quelle"]["kennung"]])

    result = _ask(db, fake_provider, anna, [("events_list", {"order": "newest", "date_from": "2020-01-01", "date_to": "2030-01-01"}),
                                            ("events_list", {"only_mine": True, "date_from": "2020-01-01"})],
                  "Welche Termine?", answer)
    assert result.kind == "data_answer", result


def test_events_query_with_a_name_never_matches(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)

    def answer(request):
        by_name = _data(_tool_text(request, 0))
        by_topic = _data(_tool_text(request, 1))
        # Titel «Sommerlager mit Anna Muster»: der Name im Suchtext trifft nie (kein Orakel), das Thema schon
        assert by_name["termine"] == []
        assert [item["titel"] for item in by_topic["termine"]] and "Anna" not in json.dumps(by_topic)
        return _final("", found=False)

    _ask(db, fake_provider, anna, [("events_list", {"query": "Muster", "date_from": "2020-01-01"}),
                                   ("events_list", {"query": "sommerlager", "date_from": "2020-01-01"})],
         "Wann ist das Sommerlager?", answer)


def _event_with_attendance(db, areas):
    tenant, anna, admin = areas["tenant"], areas["anna"], areas["admin"]
    kid = make_app_user(db, "kind-claude@example.com", tenant_id=tenant.id, role_code="reader", first_name="Kurt", last_name="Kindler")
    event = make_event(db, tenant.id, title="Scharanlass Frühling", event_date=date(2027, 4, 10))
    event.start_time, event.location = time(14, 0), "Waldhütte"
    event.leadership_ids = [admin.id]
    event.participant_ids = [kid.id, anna.id]
    event.spezial1_ids = [anna.id]
    event.spezial2_ids = [admin.id]
    event.spezial_text1 = "Znüni mitnehmen"
    event.spezial_count1 = 12
    event.attendance_enabled = True
    db.flush()
    db.add(EventAttendance(tenant_id=tenant.id, event_id=event.id, participant_id=kid.id, participant_name_snapshot="Kurt Kindler",
                           rsvp="accepted"))
    db.add(EventAttendance(tenant_id=tenant.id, event_id=event.id, participant_id=anna.id, participant_name_snapshot="Anna Muster",
                           rsvp="declined"))
    db.execute(text("UPDATE tenant SET event_field_config_json = CAST(:config AS jsonb) WHERE id = :id"),
               {"config": json.dumps({"spezial1_ids": {"label": "Küche", "hidden": False}, "spezial2_ids": {"label": "Geheim", "hidden": True}}),
                "id": tenant.id})
    db.flush()
    db.expire(db.get(Tenant, tenant.id))
    return event


def test_event_get_all_fields_and_attendance_only_with_permission(db, areas, fake_provider):  # noqa: F811
    tenant, anna, reader = areas["tenant"], areas["anna"], areas["reader"]
    _ready(db, tenant, anna)
    event = _event_with_attendance(db, areas)
    seen = {}

    def answer(request):
        seen["data"] = _data(_tool_text(request))
        return _final("ok", sources=[seen["data"]["quelle"]["kennung"]])

    # anna (writer: «Anwesenheit führen») sieht die Rückmeldungen je Person als Platzhalter
    _ask(db, fake_provider, anna, [("event_get", {"event_id": str(event.public_id)})], "Wer kommt an den Scharanlass?", answer)
    data = seen["data"]
    termin = data["termin"]
    assert all(re.fullmatch(r"\[Person \d+\]", person) for person in termin["teilnehmende"]) and len(termin["teilnehmende"]) == 2
    assert [role["rolle"] for role in termin["spezialrollen"]] == ["Küche"]  # ausgeblendete Rolle «Geheim» nie
    assert {"feld": "Zusatztext 1", "wert": "Znüni mitnehmen"} in termin["zusatzfelder"]
    assert data["zahlen"]["anwesenheit"]["zugesagt"] == 1 and data["zahlen"]["zusatzzahl_1"] == 12
    assert {row["rueckmeldung"] for row in data["anwesenheit_je_person"]} == {"zugesagt", "abgemeldet"}
    assert sorted(termin["meine_rollen"]) == ["Küche", "teilnehmende"]
    sent = _sent(fake_provider)
    for secret in ("Kurt", "Kindler", "Anna Muster", "Vera"):
        assert secret not in sent, secret

    # reader (ohne «Anwesenheit führen»): nur die Zahlen
    fake_provider.tool_requests.clear()
    _ask(db, fake_provider, reader, [("event_get", {"event_id": str(event.public_id)})], "Wer kommt an den Scharanlass?", answer)
    assert "anwesenheit_je_person" not in seen["data"] and seen["data"]["zahlen"]["anwesenheit"]["eingeladen"] == 2


def test_event_get_foreign_event_is_not_found(db, areas, fake_provider):  # noqa: F811
    tenant, anna = areas["tenant"], areas["anna"]
    _ready(db, tenant, anna)
    foreign = areas["foreign_event"] if "foreign_event" in areas else make_event(db, areas["other"].id, title="FREMDER-TERMIN-2")
    seen = {}

    def answer(request):
        seen["text"] = _tool_text(request)
        return _final("", found=False)

    _ask(db, fake_provider, anna, [("event_get", {"event_id": str(foreign.public_id)})], "Was ist mit dem Termin?", answer)
    assert "FREMDER" not in seen["text"] and "nicht" in seen["text"].lower()


def test_connector_keeps_events_without_people(db, areas):
    _row, access, _ = _connection(db, areas["admin"], {"events": {"mask_names": False}})
    data = _payload(_call(db, access, "events_list", {"date_from": "2020-01-01"}))
    for item in data["termine"]:
        assert "leitung" not in item and "organisation" not in item and "teilnehmende" not in item
    from app.claude_access.tools.registry import load_all

    assert not load_all()["event_get"].offered_to("connector")  # nur im Kanal assistant


def test_migration_grants_attendance_person_column_only_to_the_assistant(db):
    check = "SELECT has_column_privilege(:role, 'public.event_attendance', 'participant_id', 'SELECT')"
    assert db.execute(text(check), {"role": "hocx_assistant"}).scalar() is True
    assert db.execute(text(check), {"role": "hocx_connector"}).scalar() is False


def test_event_tools_run_under_the_real_tool_role(db, areas):  # noqa: F811
    """Zweite Linie: event_get/events_list lesen unter hocx_assistant (Zusatzfeld-Namen, Zyklen, Rückmeldung je Person)."""
    from tests.test_claude_access_tool_context import _assistant, _run

    event = _event_with_attendance(db, areas)
    principal = _assistant(db, areas)
    result = _run(db, principal, "event_get", {"event_id": str(event.public_id)})
    assert result.outcome == "ok", (result.reason, result.text)
    data = _data(result.text)
    assert len(data["anwesenheit_je_person"]) == 2 and data["termin"]["spezialrollen"][0]["rolle"] == "Küche"
    listed = _run(db, principal, "events_list", {"order": "newest", "date_from": "2020-01-01", "query": "Scharanlass"})
    assert listed.outcome == "ok", (listed.reason, listed.text)
    assert [item["titel"] for item in _data(listed.text)["termine"]] == ["Scharanlass Frühling"]


def test_only_mine_ignores_hidden_special_roles_and_reads_text_ids(db, areas):  # noqa: F811
    from tests.test_claude_access_tool_context import _assistant, _run

    event = _event_with_attendance(db, areas)  # anna: Teilnehmende + Spezialrolle 1 «Küche»
    hidden = make_event(db, areas["tenant"].id, title="Nur Geheimrolle", event_date=date(2027, 5, 1))
    hidden.spezial2_ids = [areas["anna"].id]  # Spezialrolle 2 ist ausgeblendet
    legacy = make_event(db, areas["tenant"].id, title="Alte Leitung", event_date=date(2027, 6, 1))
    legacy.leadership_ids = [str(areas["anna"].id)]  # Altdaten: ID als Text
    db.flush()
    principal = _assistant(db, areas)
    result = _run(db, principal, "events_list", {"only_mine": True, "date_from": "2027-01-01"})
    titles = [item["titel"] for item in _data(result.text)["termine"]]
    assert event.title in titles and "Alte Leitung" in titles and "Nur Geheimrolle" not in titles
    legacy_item = next(item for item in _data(result.text)["termine"] if item["titel"] == "Alte Leitung")
    assert legacy_item["meine_rollen"] == ["leitung"] and len(legacy_item["leitung"]) == 1
