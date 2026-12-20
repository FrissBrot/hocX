"""Regression (CodeQL py/polynomial-redos, data_service._FREE_NUMBER): ein langer Ziffernlauf,
gefolgt von einem Wortzeichen, darf den Zahlenersatz nicht in quadratische Laufzeit zwingen. Die
possessiven Quantoren (\\d++, *+) sind verhaltensgleich zum alten Muster - das prüft dieser Test
zusätzlich an echten Beispielen - verhindern aber das Backtracking.
"""

from __future__ import annotations

import time

from app.assistant import data_service


def test_free_number_matches_unchanged():
    """Possessive Quantoren ändern keine Treffer gegenüber der früheren Fassung."""
    cases = {
        "1234": ["1234"],
        "1'000'000": ["1'000'000"],
        "12,5": ["12,5"],
        "3.14": ["3.14"],
        "0000x": [],  # an ein Wortzeichen grenzende Zahl zählt nicht
        "abc123": [],
        "100 kg": ["100"],
        "Zusagequote 79,2 Prozent": ["79,2"],
        "": [],
        "0": ["0"],
    }
    for text, expected in cases.items():
        assert data_service._FREE_NUMBER.findall(text) == expected, text


def test_free_number_linear_on_long_digit_run():
    """Langer Null-Lauf mit abschliessendem Wortzeichen bleibt schnell (kein polynomiales ReDoS)."""
    hostile = "0" * 200_000 + "x"
    start = time.perf_counter()
    assert data_service._FREE_NUMBER.findall(hostile) == []
    assert time.perf_counter() - start < 1.0


def test_enforce_numbers_handles_long_number_input():
    """enforce_numbers (ruft _FREE_NUMBER/_NOT_A_COUNT auf) bleibt auch bei bösartiger Eingabe schnell."""
    numbers = {"z1": {"values": {"offen": 17, "gesamt": 30}, "tool": "todo_stats", "stand": None}}
    hostile = "Es sind 17 offen " + "0" * 100_000 + "x"
    start = time.perf_counter()
    data_service.enforce_numbers(hostile, numbers, card_id="z1", question="0" * 100_000 + "x")
    assert time.perf_counter() - start < 1.0
