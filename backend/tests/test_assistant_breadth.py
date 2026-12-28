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
