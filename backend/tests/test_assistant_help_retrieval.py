"""Hilfe-Antworten des Assistenten (1.17): echte lokale Doku-Suche, Synonyme und Absage-Text.

Kein Testmodell: ``knowledge.docs_search`` läuft gegen ``help_docs.generated.json``. Drei Fehlantworten aus
der Produktion (Schriftfarbe im Protokoll-Export, Status der Protokolle, JublaDB verbinden) sind festgehalten.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from app.assistant import knowledge
from tests.assistant_eval import harness

DOCS = Path(knowledge.__file__).resolve().parent / "help_docs.generated.json"
DOC_QUESTIONS = [question for question in harness.load_questions() if question.doc]


@pytest.mark.parametrize("question", DOC_QUESTIONS, ids=lambda question: question.id)
def test_docs_search_finds_expected_section(question):
    page, heading = question.doc.split("|")
    hits = knowledge.docs_search(f"{question.search_de or ''} {question.q}", limit=5)
    found = [(hit.page, hit.heading) for hit in hits]
    assert any(hit_page == page and heading.lower() in hit_heading.lower() for hit_page, hit_heading in found), found


def test_doc_questions_cover_the_three_prod_misses():
    ids = {question.id for question in DOC_QUESTIONS}
    assert {"de-help-21", "de-help-22", "de-help-23"} <= ids


def test_synonyms_expand_compounds_and_names():
    assert {"textfa", "gedamp"} <= set(knowledge.expand_terms("Die Schriftfarbe ist grau"))
    assert "hitobi" in knowledge.expand_terms("JublaDB verbinden")
    assert knowledge.expand_terms("Wie lege ich eine Pendenz an?") == []


@pytest.mark.parametrize("text", [
    "wie kann ich hocx mit der jubladb verbinden", "MiData Pfadi anbinden", "Kann ich db.cevi.ch nutzen?", "Mitgliederdatenbank hitobito",
])
def test_hitobito_names_are_domain_questions(text):
    assert knowledge.is_domain_question(text)


@pytest.mark.parametrize("text", ["Wie wird das Wetter morgen?", "Schreibe mir ein Gedicht", "Wie ändere ich die Schriftfarbe?"])
def test_other_questions_are_not_forced_into_domain(text):
    assert not knowledge.is_domain_question(text)


@pytest.mark.parametrize(("text", "advice"), [
    ("Müssen wir als Verein Mehrwertsteuer abrechnen?", True), ("Haftet der Vorstand persönlich?", True),
    ("Ist das rechtlich zulässig?", True), ("Brauchen wir einen Anwalt für die Statuten?", True),
    ("wie kann ich hocx mit der jubladb verbinden", False), ("Wie ist das Wetter?", False), ("Schreibe ein Gedicht", False),
])
def test_advice_detection(text, advice):
    assert knowledge.is_advice_question(text) is advice


def test_user_docs_use_current_protocol_status_names():
    """Die Benutzerdoku nennt nur noch die Statusnamen von 1.17 (keine «geplant/durchgeführt»-Status)."""
    docs = Path(__file__).resolve().parents[2] / "docs-site" / "docs" / "benutzer"
    old = re.compile(r"\*(geplant|vorbereitet|durchgeführt)\*|Inline-Nachbearbeitung|geplant / durchgeführt")
    offenders = [f"{path.name}: {match.group(0)}" for path in docs.glob("*.md") for match in old.finditer(path.read_text(encoding="utf-8"))]
    assert not offenders, offenders
    sections = json.loads(DOCS.read_text(encoding="utf-8"))["sections"]
    first = next(section for section in sections if section["page"] == "benutzer/erste-schritte/" and section["heading"] == "Typischer Ablauf")
    assert "In Vorbereitung" in first["text"] and "Nachbearbeitung" in first["text"]


def test_refusal_texts_are_neutral_unless_advice():
    root = Path(__file__).resolve().parents[2] / "frontend" / "messages"
    for lang in ("de", "en", "fr", "it"):
        answer = json.loads((root / lang / "assistant.json").read_text(encoding="utf-8"))["answer"]
        assert not re.search(r"Rechts|Steuer|legal|tax|juridique|fiscal|legale|fiscale", answer["refused"]), lang
        assert re.search(r"Rechts|legal|juridique|legale", answer["refusedAdvice"]), lang
