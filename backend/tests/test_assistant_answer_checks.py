"""Nachprüfungen der Datenantwort (1.19): Datumsformat der App und Verneinung trotz gelieferter Zeilen."""
from __future__ import annotations

from app.assistant import answer_checks


def test_local_dates_in_app_format():
    text = "Die nächste Sitzung ist am 2027-01-10. Beginn 2027-01-10T19:30:00+01:00, Protokoll V-06/2026."
    assert answer_checks.local_dates(text) == "Die nächste Sitzung ist am 10.01.2027. Beginn 10.01.2027 19:30, Protokoll V-06/2026."
    # Ungültige Daten, Kennungen und Zahlenfolgen bleiben stehen
    assert answer_checks.local_dates("2027-13-40 und AB-2027-01-10 und 12027-01-10") == "2027-13-40 und AB-2027-01-10 und 12027-01-10"
    assert answer_checks.local_dates("") == ""


def test_denies_only_empty_set_claims():
    for text in ("Es gibt keine Pendenzen bis zur nächsten Sitzung am 10.01.2027.", "Keine Pendenzen gefunden.",
                 "Il n'y a aucune tâche.", "Non ci sono attività.", "There are no open tasks."):
        assert answer_checks.denies(text), text
    for text in ("Bis zur nächsten Sitzung sind offen: Blachen kaufen (keine Fälligkeit), Samichlaus anfragen.",
                 "Nein, die Pendenz ist noch offen.", "No, it is still open.", "Diese drei Pendenzen sind offen. Keine weitere."):
        assert not answer_checks.denies(text), text


def test_contradiction_needs_cited_delivered_rows():
    delivered = [["q1", "q2"]]
    deny = "Es gibt keine Pendenzen bis zur nächsten Sitzung."
    assert answer_checks.contradicts({"found": True, "answer": deny, "sources": ["q2"]}, delivered)
    assert not answer_checks.contradicts({"found": True, "answer": deny, "sources": []}, delivered)
    assert not answer_checks.contradicts({"found": True, "answer": deny, "sources": ["q9"]}, delivered)
    assert not answer_checks.contradicts({"found": False, "answer": "", "sources": ["q1"]}, delivered)
    assert not answer_checks.contradicts({"found": True, "answer": "Offen: Blachen kaufen.", "sources": ["q1"]}, delivered)
    assert not answer_checks.contradicts(None, delivered)
