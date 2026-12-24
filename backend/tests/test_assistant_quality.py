"""KI-Assistent 1.18 «Qualität der Datenfragen»: deterministische Teile ohne Modell und ohne Datenbank.

Massstab ist der erste echte Lauf gegen Infomaniak (15.12.2026): das Modell liess Quellen-Kennungen weg,
schrieb Zahlen frei, rechnete Daten falsch und lieferte teils kein JSON. hocX setzt deshalb Quellen aus den
gelieferten Kennungen (``attribute_sources``), erzwingt Zahlen aus den Zahlenblöcken (``enforce_numbers``,
``choose_card``, ``normalize_placeholders``), liest JSON nachsichtig (``parse_json_object``) und sucht in
Protokollen/Dateien einzeln weiter (``relaxed``). Ablauf mit Testanbieter: ``test_assistant_a2.py``, mit dem
«störrischen» Testmodell: ``test_assistant_eval.py``.
"""
from __future__ import annotations

from app.assistant import data_service
from app.assistant.provider import parse_json_object
from app.claude_access.search_text import relaxed

TODO_BLOCK = {"values": {"gesamt": 30, "offen": 17, "in_arbeit": 2, "ueberfaellig": 5, "erledigt_letzte_30_tage": 4,
                         "faellig_7_tage": 3, "faellig_30_tage": 6}, "tool": "todo_stats", "stand": "2026-12-15"}
ATTENDANCE_BLOCK = {"values": {"eingeladen": 48, "zugesagt": 32, "anwesend": 23, "entschuldigt": 9, "termine": 3,
                               "quote_zugesagt_prozent": 66.7}, "tool": "attendance_stats", "stand": "2026-12-15"}
PROTOCOL_BLOCK = {"values": {"protokolle": 11, "anwesenheit.anwesend": 85, "anwesenheit.total": 120, "ich.anwesend": 8,
                             "ich.total": 11}, "tool": "stats_overview", "stand": None}


# ── JSON nachsichtig ────────────────────────────────────────────────────────


def test_parse_json_object_tolerates_fences_and_text():
    assert parse_json_object('{"found": true}') == {"found": True}
    assert parse_json_object('```json\n{"found": false, "answer": ""}\n```') == {"found": False, "answer": ""}
    assert parse_json_object('Hier die Antwort:\n{"path": "help"}\nGruss') == {"path": "help"}
    for broken in ("", "kein json", "[1, 2]", '{"found": tru'):
        assert parse_json_object(broken) is None


# ── Zahlen ──────────────────────────────────────────────────────────────────


def test_count_questions_in_four_languages():
    for question in ("Wie viele Pendenzen sind überfällig?", "Wie oft war ich 2025 anwesend?", "Wie hoch war die Zusagequote?",
                     "Combien de tâches sont en retard ?", "Quanti compiti sono scaduti?", "How many tasks are overdue?"):
        assert data_service.is_count_question(question), question
    for question in ("Welche Pendenzen sind überfällig?", "Wann ist die Waldweihnacht?", "Wie viel wurde 2025 gespendet?"):
        assert not data_service.is_count_question(question), question


def test_free_number_is_replaced_by_the_matching_value():
    numbers = {"z1": TODO_BLOCK}
    text = data_service.enforce_numbers("Es sind 7 Pendenzen überfällig.", numbers, card_id="z1")
    assert text == "Es sind {z1.ueberfaellig} Pendenzen überfällig."
    assert data_service.fill_numbers(text, numbers) == "Es sind 5 Pendenzen überfällig."
    # Quote mit Komma, Feld über die Wörter; Wert aus dem Block (auch ohne Karte, Feld nur in einem Block)
    numbers = {"z1": TODO_BLOCK, "z2": ATTENDANCE_BLOCK}
    text = data_service.enforce_numbers("Die Zusagequote lag bei 79,2 Prozent.", numbers, card_id=None)
    assert data_service.fill_numbers(text, numbers) == "Die Zusagequote lag bei 66.7 Prozent."
    text = data_service.enforce_numbers("Insgesamt waren 2026 an den Terminen 82 Kinder anwesend.", numbers, card_id="z2")
    assert data_service.fill_numbers(text, numbers) == "Insgesamt waren 2026 an den Terminen 23 Kinder anwesend."


def test_free_number_without_field_drops_the_sentence_but_keeps_dates_and_numbers_from_hocx():
    numbers = {"z1": TODO_BLOCK}
    text = ("Offen sind 17 Pendenzen. Das sind 12 Stück. Die Sitzung vom 21. März 2026 um 19:30 behandelte "
            "Traktandum 3 und dauerte 2 Stunden. Am 2026-11-11 kam V-06/2026 dazu.\n1. Erster Punkt mit 8 und 9 Teilen.")
    result = data_service.enforce_numbers(text, numbers, card_id="z1")
    assert "Offen sind 17 Pendenzen." in result
    assert "12 Stück" not in result
    assert "Die Sitzung vom 21. März 2026 um 19:30 behandelte Traktandum 3 und dauerte 2 Stunden." in result
    assert "Am 2026-11-11 kam V-06/2026 dazu." in result
    # zwei freie Zahlen in einem Satz: nicht eindeutig, der Satz fällt weg
    assert "Erster Punkt" not in result


def test_numbers_from_the_question_stay():
    numbers = {"z1": TODO_BLOCK}
    text = data_service.enforce_numbers("In den letzten 30 Tagen wurden 4 erledigt, Ziel 50.", numbers, card_id="z1",
                                        question="Wurden in den letzten 30 Tagen mehr als 50 erledigt?")
    assert text == "In den letzten 30 Tagen wurden 4 erledigt, Ziel 50."


def test_placeholders_are_normalized_and_broken_ones_dropped():
    numbers = {"z1": PROTOCOL_BLOCK, "z2": TODO_BLOCK}
    assert data_service.normalize_placeholders("{z1.total}", numbers) == "{z1.anwesenheit.total}"
    # unbekannte Kennung, Feld nur in einem Block
    assert data_service.normalize_placeholders("{z33.protokolle}", numbers) == "{z1.protokolle}"
    assert data_service.normalize_placeholders("{z9.erfunden}", numbers) == "{z9.erfunden}"
    text = data_service.fill_numbers("Es gibt {Kennung.anzahl} Protokolle. Offen: {z2.offen}.", numbers)
    assert data_service.drop_broken_placeholders(text) == "Offen: 17."


def test_card_is_chosen_without_the_model():
    numbers = {"z1": TODO_BLOCK, "z2": ATTENDANCE_BLOCK, "z3": {"values": {"eintraege": 12}, "tool": "list_get"}}
    # Kennung des Modells: nur bei einer Zählfrage oder wenn die Antwort den Block nutzt (1.19)
    assert data_service.choose_card(numbers, "z2", "", delivered_blocks=[], count_question=True) == "z2"
    assert data_service.choose_card(numbers, "z2", "Sie ist ausgetreten.", delivered_blocks=[], count_question=False) is None
    # ungültige Kennung des Modells: erster Platzhalter im Text
    assert data_service.choose_card(numbers, "z9", "Es sind {z1.offen}.", delivered_blocks=[], count_question=False) == "z1"
    # Zählfrage ohne Karte und ohne Platzhalter: erster Block des letzten Zähl-Werkzeugs
    assert data_service.choose_card(numbers, "", "Es sind viele.", delivered_blocks=[["z1"], ["z2"], ["z3"]],
                                    count_question=True) == "z2"
    assert data_service.choose_card(numbers, "", "Es sind viele.", delivered_blocks=[["z1"]], count_question=False) is None


# ── Quellen ─────────────────────────────────────────────────────────────────


SOURCES = {
    "q1": {"title": "Vorstandssitzung November 2026", "date": "2026-11-11", "path": "/protocols/a"},
    "q2": {"title": "Hauptversammlung 2026", "date": "2026-03-21", "path": "/protocols/b"},
    "q3": {"title": "Vorstandssitzung September 2026", "date": "2026-09-09", "path": "/protocols/c"},
    "q4": {"title": "Samichlaus anfragen", "date": "2026-11-11", "path": "/todos?todo=1"},
    "q5": {"title": "Zwei neue Blachen kaufen", "date": "2025-07-09", "path": "/todos?todo=2"},
    "q6": {"title": "Nicht geliefert", "date": "2026-01-01", "path": "/protocols/x"},
}


def _attribute(answer, proposed=(), calls=(("q1", "q2", "q3"),)):
    return data_service.attribute_sources(answer, list(proposed), [list(call) for call in calls], SOURCES,
                                          lambda source: source["title"])


def test_sources_from_titles_and_dates_in_the_answer():
    # Datum einer Sitzung in verschiedenen Schreibweisen
    assert _attribute("An der Hauptversammlung vom 21.03.2026 wurde der Beitrag erhöht.") == ["q2"]
    assert _attribute("Beschlossen am 11. November 2026.") == ["q1"]
    assert _attribute("Décidé le 9 septembre 2026.") == ["q3"]
    # alle Titelwörter
    assert _attribute("Laut Vorstandssitzung September 2026 ist das so.") == ["q3"]
    # gültige Kennung des Modells zuerst, erfundene und nicht gelieferte fallen weg
    assert _attribute("Siehe Hauptversammlung 2026.", proposed=["q9", "q6", "q1"]) == ["q1", "q2"]


def test_sources_from_distinctive_words_and_fallback():
    calls = (("q4", "q5"),)
    assert _attribute("Der Samichlaus muss noch angefragt werden.", calls=calls) == ["q4"]
    assert _attribute("Für die Blachen ist [Person 2] zuständig.", calls=calls) == ["q5"]
    # Nichts erkennbar: die ersten Zeilen des letzten Aufrufs mit Quellen
    assert _attribute("Das ist so geplant.", calls=(("q1", "q2", "q3", "q4"), ("q5",))) == ["q5"]
    assert _attribute("Das ist so geplant.", calls=(("q1", "q2", "q3", "q4"), ())) == ["q1", "q2", "q3"]
    # «Vorstandssitzung» allein steht in zwei Titeln - kein eindeutiger Treffer, also Rückfall
    assert _attribute("An einer Vorstandssitzung.", calls=(("q1", "q3"),)) == ["q1", "q3"]


def test_no_source_without_any_tool_result():
    assert _attribute("Das weiss ich so.", proposed=["q1"], calls=()) == []
    assert _attribute("Das weiss ich so.", proposed=["q6"], calls=(("q9",),)) == []


# ── Ausweichsuche ───────────────────────────────────────────────────────────


def test_relaxed_search_tries_single_visible_words():
    calls: list[list[str]] = []

    def search(words):
        calls.append(list(words))
        return ["treffer"] if words == ["Jahresbeitrag"] else []

    hits, used = relaxed(search, ["Beschluss", "Jahresbeitrag", "2026"], "Beschluss Jahresbeitrag 2026", offset=0)
    assert hits == ["treffer"] and used is True
    assert calls == [["Beschluss", "Jahresbeitrag", "2026"], ["Jahresbeitrag"]]
    # Wörter aus einem aufgelösten Platzhalter (nicht im sichtbaren Suchtext) sucht hocX nie allein
    calls.clear()
    hits, used = relaxed(search, ["Rosa", "Sommer", "Kasse"], "[Person 3] Kasse", offset=0)
    assert used is False and ["Rosa"] not in calls and ["Sommer"] not in calls
    # Weiterblättern und Einzelwort: keine Ausweichsuche
    calls.clear()
    assert relaxed(search, ["Zelte", "Lager"], "Zelte Lager", offset=8) == ([], False) and len(calls) == 1
