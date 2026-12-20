"""Messtest des Abschluss-Checks Stufe 1 gegen den Testkorpus (hocX 1.18, D2; Konzept §8).

Rund 200 erfundene, beschriftete Musterprotokolle (``fixtures/close_check/corpus.json``, erzeugt von
``build_corpus.py``). Je Textregel: Trefferquote (gefundene / erwartete) und Fehlalarmquote
(falsche / alle Meldungen). Eine Regel, die ab Werk ``active`` ausgeliefert wird, darf höchstens
``MAX_FALSE_ALARM_RATE`` Fehlalarm über den ganzen Korpus und höchstens ``MAX_FALSE_ALARM_RATE_HOLDOUT``
auf dem unabhängigen Teil haben - sonst bleibt sie im Schatten (``rules.py``). Der unabhängige Teil
(``set: holdout``) wurde nach dem Schreiben nicht zum Abstimmen der Regeln verwendet; seine Quoten sind
die ehrlichere Schätzung für den Betrieb, der abgestimmte Teil ist naturgemäss zu optimistisch.

Ausgabe der Quoten: ``pytest tests/test_close_check_corpus.py -s``.
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from pathlib import Path

import pytest

from app.services.close_check import text_rules
from app.services.close_check.rules import MAX_FALSE_ALARM_RATE, MAX_FALSE_ALARM_RATE_HOLDOUT, RULES

CORPUS = Path(__file__).parent / "fixtures" / "close_check" / "corpus.json"
MEASURED = ("text_event", "text_todo", "text_confidential", "contacts_in_text", "placeholder_text", "attachment_missing")
# Untergrenze der Trefferquote für ausgelieferte Regeln: eine Regel, die fast nichts findet, nützt nichts
MIN_RECALL = 0.6


def _context(protocol: dict) -> text_rules.TextContext:
    people = tuple(text_rules.Person(p["ref"], p["first"], p["last"], "", p.get("nickname", "")) for p in protocol["people"])
    org = protocol["org"]
    return text_rules.TextContext(
        protocol_date=date.fromisoformat(protocol["protocol_date"]),
        people=people,
        existing_todos=tuple(protocol["existing_todos"]),
        known_event_dates=frozenset(date.fromisoformat(value) for value in protocol["linked_event_dates"]),
        level=protocol["level"],
        org_contacts=text_rules.org_contact_keys(org["email"], org["phone"], org["iban"]),
        has_attachments=protocol["has_attachments"],
    )


def _norm(value: str) -> str:
    return " ".join(text_rules.clean_text(value).split())


def measure(part: str | None = None) -> dict[str, dict[str, float]]:
    """Quoten je Regel; ``part`` = ``tuned`` (Sätze, an denen die Regeln entwickelt wurden) bzw.
    ``holdout`` (unabhängig geschriebene Sätze, nicht zum Abstimmen verwendet) oder alle."""
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    counts: dict[str, dict[str, int]] = defaultdict(lambda: {"tp": 0, "fp": 0, "fn": 0})
    for protocol in corpus["protocols"]:
        ctx = _context(protocol)
        for block in protocol["blocks"]:
            labelled = [(_norm(item["text"]), set(item["expect"]), item.get("set", "tuned")) for item in block["sentences"]]
            found: set[tuple[int, str]] = set()
            hits = text_rules.analyse([text_rules.TextBlock(block["ref"], block["text"])], ctx, rules=MEASURED)
            for hit in hits:
                sentence = _norm(hit.sentence)
                matches = [index for index, (text, _expect, _part) in enumerate(labelled) if text and (text in sentence or sentence in text)]
                expected = [index for index in matches if hit.rule in labelled[index][1]]
                hit_part = labelled[(expected or matches or [0])[0]][2] if labelled else "tuned"
                if part is not None and hit_part != part:
                    found.update((index, hit.rule) for index in expected)
                    continue
                if expected:
                    counts[hit.rule]["tp"] += 1
                    found.update((index, hit.rule) for index in expected)
                else:
                    counts[hit.rule]["fp"] += 1
            for index, (_text, expect, sentence_part) in enumerate(labelled):
                if part is not None and sentence_part != part:
                    continue
                for rule in expect:
                    if (index, rule) not in found:
                        counts[rule]["fn"] += 1
    result: dict[str, dict[str, float]] = {}
    for rule in MEASURED:
        tp, fp, fn = counts[rule]["tp"], counts[rule]["fp"], counts[rule]["fn"]
        result[rule] = {
            "tp": tp, "fp": fp, "fn": fn,
            "recall": round(tp / (tp + fn), 3) if tp + fn else 1.0,
            "false_alarm": round(fp / (tp + fp), 3) if tp + fp else 0.0,
        }
    return result


def test_corpus_has_about_200_labelled_protocols():
    corpus = json.loads(CORPUS.read_text(encoding="utf-8"))
    assert len(corpus["protocols"]) >= 190
    labelled = sum(1 for protocol in corpus["protocols"] for block in protocol["blocks"] for item in block["sentences"] if item["expect"])
    assert labelled >= 400


def test_active_rules_stay_below_false_alarm_limit_and_find_enough():
    numbers = measure()
    for title, part in (("gesamt", None), ("abgestimmt", "tuned"), ("unabhängig (holdout)", "holdout")):
        print(f"\n{title}\nRegel                 Treffer  Fehlalarm   TP   FP   FN")
        for rule, row in (numbers if part is None else measure(part)).items():
            print(f"{rule:<22}{row['recall']:>7.1%}{row['false_alarm']:>11.1%}{row['tp']:>5}{row['fp']:>5}{row['fn']:>5}")
    holdout = measure("holdout")
    for rule, row in numbers.items():
        if RULES[rule].default_mode == "active":
            assert row["false_alarm"] <= MAX_FALSE_ALARM_RATE, f"{rule}: {row}"
            assert row["recall"] >= MIN_RECALL, f"{rule}: {row}"
            assert holdout[rule]["false_alarm"] <= MAX_FALSE_ALARM_RATE_HOLDOUT, f"{rule} (holdout): {holdout[rule]}"


@pytest.mark.parametrize("rule", MEASURED)
def test_every_rule_is_measured(rule):
    assert rule in RULES
