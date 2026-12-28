"""KI-Assistent «in die Breite» (hocX 1.20, Analyse 1.19 §4): Hilfsfunktionen ohne Datenbank.

Die Werkzeuge selbst prüft das Eval-Testset (``tests/assistant_eval/questions.yaml``, Fälle ``de-breit-*``) mit dem
Testmandanten; hier die Rechenregeln, die hocX statt des Modells anwendet (Vergleich zweier Zeiträume), das Suchwort
des Zweitversuchs und die Rechte je Bereich im Konto.
"""
from __future__ import annotations

from datetime import date

from app.assistant import answer_checks, data_service
from app.assistant.account_facts import rights_by_area
from app.claude_access.tools.stats import compare_numbers, previous_period


def test_previous_period_same_length_and_previous_year():
    assert previous_period(date(2026, 1, 1), date(2026, 12, 31), "previous_year") == (date(2025, 1, 1), date(2025, 12, 31))
    # Schaltjahr: 29.2. wird zum 28.2.
    assert previous_period(date(2028, 2, 29), date(2028, 3, 31), "previous_year") == (date(2027, 2, 28), date(2027, 3, 31))
    # Gleich lang direkt davor (30 Tage)
    assert previous_period(date(2026, 12, 1), date(2026, 12, 30), "previous_period") == (date(2026, 11, 1), date(2026, 11, 30))


def test_compare_numbers_difference_and_percent_by_hocx():
    result = compare_numbers({"termine": 12, "quote": 80.0, "text": "x"}, {"termine": 8, "quote": 75.5, "text": "y"},
                             ("termine", "quote", "text", "fehlt"))
    assert result["vorher_termine"] == 8 and result["differenz_termine"] == 4 and result["veraenderung_prozent_termine"] == 50.0
    assert result["differenz_quote"] == 4.5
    assert "vorher_text" not in result and "vorher_fehlt" not in result
    # Ohne Basis keine Prozentangabe (nie geteilt durch null)
    assert compare_numbers({"termine": 3}, {"termine": 0}, ("termine",))["veraenderung_prozent_termine"] is None


def test_retry_term_takes_topic_word_never_a_placeholder():
    assert answer_checks.retry_term("Wann haben wir zuletzt über die Homepage geredet?") == "Homepage"
    assert answer_checks.retry_term("finde alles zum thema samichlaus") == "samichlaus"
    assert answer_checks.retry_term("Was hat [Person 3] heute?") is None


def test_wants_retry_only_when_nothing_found_and_search_offered():
    offered = {"search_all": object(), "todos_list": object()}
    assert data_service.wants_retry({"found": False, "answer": ""}, ["todos_list"], offered, 0)
    assert data_service.wants_retry(None, ["todos_list"], offered, 0)
    assert not data_service.wants_retry({"found": True, "answer": "Ja."}, ["todos_list"], offered, 0)
    assert not data_service.wants_retry({"found": False, "answer": ""}, ["search_all"], offered, 0)
    assert not data_service.wants_retry({"found": False, "answer": ""}, [], {"todos_list": object()}, 0)
    # Nur ungültige Aufrufe: kein Zweitversuch
    assert not data_service.wants_retry(None, [], offered, data_service.MAX_INVALID_STREAK)


def test_rights_by_area_read_or_edit():
    rights = rights_by_area(frozenset({"files.read", "files.manage", "meetings.read", "todos.read_all", "platform.x"}))
    assert {"bereich": "files", "stufe": "bearbeiten"} in rights
    assert {"bereich": "meetings", "stufe": "lesen"} in rights
    assert {"bereich": "todos", "stufe": "lesen"} in rights
    assert all(item["bereich"] != "platform" for item in rights)


# ── 1.20 Teil 2: Antwortform und Bedienung (U2, U3/H2, U4, S3, P1, A5, Q3/Q4) ──────

import uuid as _uuid
from contextlib import contextmanager

import pytest

from app.assistant import metrics, my_week, service
from app.claude_access import tool_db_role
from app.core.tenant_scope import bind_tenant_scope
from tests.test_assistant_eval import offline  # noqa: F401 - Fixture (Testmandant, Werkzeug-Phase in der Test-Session)


def test_page_object_hint_only_with_offered_tool_and_valid_id():
    object_id = _uuid.uuid4()
    offered = {"protocol_get": object()}
    hint = data_service.page_object_hint({"kind": "protocol", "id": str(object_id)}, offered)
    assert hint and f"protocol_id={object_id}" in hint
    assert data_service.page_object_hint({"kind": "event", "id": str(object_id)}, offered) is None
    assert data_service.page_object_hint({"kind": "protocol", "id": "kein-uuid"}, offered) is None
    assert data_service.page_object_hint({"kind": "fremd", "id": str(object_id)}, offered) is None


def test_follow_ups_are_fixed_codes_per_tool():
    assert data_service.follow_ups_for(["todos_list", "todo_stats"]) == ["only_mine", "overdue", "list_overdue"]
    assert data_service.follow_ups_for(["unbekannt"]) == []


def test_my_week_question_in_four_languages():
    for question in ("Was steht diese Woche an?", "Meine Woche", "Qu'est-ce qui m'attend cette semaine ?", "La mia settimana",
                     "What's on this week?"):
        assert my_week.is_my_week_question(question), question
    assert not my_week.is_my_week_question("Was steht im Protokoll zur Woche des Lagers?")


class _Principal:
    def __init__(self, sources, numbers):
        self.sources, self.numbers = sources, numbers


class _Anon:
    def unmask(self, text):
        return text.replace("[Person 1]", "Vreni Zbinden")


def test_list_card_rows_come_from_hocx_with_total_and_page():
    sources = {f"q{index}": {"title": f"Aufgabe {index} [Person 1]", "date": "2026-12-01", "path": f"/todos?todo={index}"}
               for index in range(1, 4)}
    principal = _Principal(sources, {"z1": {"tool": "todos_list", "values": {"insgesamt": 40}}})
    card = data_service.build_list_card(_Anon(), principal, ["todo_stats", "todos_list"], [[], ["q1", "q2", "q3"]], [["z9"], ["z1"]])
    assert card["tool"] == "todos_list" and card["path"] == "/todos" and card["total"] == 40
    assert [row["title"] for row in card["rows"]] == [f"Aufgabe {index} Vreni Zbinden" for index in range(1, 4)]
    # Eine Zeile ist keine Liste
    assert data_service.build_list_card(_Anon(), principal, ["todos_list"], [["q1"]], [["z1"]]) is None


@pytest.fixture
def test_provider(offline):  # noqa: F811
    """Testmodell als Anbieter (der Assistent gilt sonst als «nicht eingerichtet»); diese Fälle rufen es nie auf."""
    from app.assistant import provider
    from tests.assistant_eval import harness

    world, _users = offline
    provider.set_provider_override(harness.OracleModel(world))
    yield
    provider.set_provider_override(None)


@pytest.fixture
def tool_role_in_test_session(db, monkeypatch):
    @contextmanager
    def fake_session(tenant_id: int, *, level: int = 1):
        bind_tenant_scope(db, tenant_id)
        try:
            yield db
        finally:
            bind_tenant_scope(db, None)

    monkeypatch.setattr(tool_db_role, "tool_session", fake_session)


def test_my_week_without_model_and_without_quota(db, offline, tool_role_in_test_session, test_provider):  # noqa: F811
    world, users = offline
    result = service.ask(db, users["vreni"], question="Was steht diese Woche an?", area="todos", locale="de")
    assert result.kind == "my_week" and result.charged == 0
    week = result.my_week
    assert week is not None and {"todos", "submissions", "invites", "events", "counts"} <= set(week)
    # Klartext von hocX für die Person selbst (nichts geht an einen Anbieter)
    assert all(item["path"].startswith("/todos?todo=") for item in week["todos"])
    row = db.scalar(select_question(result.question_id))
    assert row.topic == "my_week" and row.outcome == "answered" and row.credits == 0


def select_question(question_id):
    from sqlalchemy import select

    from app.models import AssistantQuestion

    return select(AssistantQuestion).where(AssistantQuestion.public_id == question_id)


def test_contact_refusal_offers_person_page_only_with_right(db, offline, test_provider):  # noqa: F811
    world, users = offline
    result = service.ask(db, users["lena"], question="Wie ist die Telefonnummer von Ueli Gfeller?", area="other", locale="de")
    assert result.kind == "refused"
    links = result.person_links or []
    assert links and links[0]["path"].startswith("/participants/") and "079" not in str(result.payload())
    # Ohne Recht, Personen zu sehen: kein Knopf
    reader = users["housi"]
    if not reader.can(__import__("app.core.permissions", fromlist=["P"]).P.PARTICIPANTS_READ):
        assert not service.ask(db, reader, question="Wie ist die Telefonnummer von Ueli Gfeller?", area="other",
                               locale="de").person_links


def test_metrics_quality_and_topics_without_contents(db, offline, test_provider):  # noqa: F811
    from datetime import UTC, datetime, timedelta

    world, users = offline
    service.ask(db, users["vreni"], question="Was kannst du?", area="todos", locale="de")
    since = datetime.now(UTC) - timedelta(days=1)
    quality = metrics.quality(db, since=since)
    assert set(quality) >= {"data_questions", "no_source_percent", "deep_percent", "warn_no_source", "warn_deep"}
    topics = metrics.topics(db, since=since)
    assert all(set(item) == {"topic", "questions", "answered", "no_source", "down"} for item in topics)
