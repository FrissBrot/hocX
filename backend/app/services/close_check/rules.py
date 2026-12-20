"""Regelkatalog des Abschluss-Checks (hocX 1.18, D1/D2, Migration 1690).

Eine Regel ist eine Art Hinweis mit festem Code. Der Code steht in der Antwort (``rule``), im
stabilen Schlüssel eines Hinweises, in den Zählern (``close_check_rule_stat``) und im Modus
(``close_check_rule_state``) - er wird nie umbenannt.

- ``group``: ``data`` = Datenprüfung (liest hocX-Daten, Gruppe «Unvollständig» im Dialog),
  ``text`` = Textregel Stufe 1 (deutet Fliesstext, Gruppe «Vorschläge»).
- ``level``: ``notice`` = normaler Hinweis, ``hint`` = leiser Hinweis (Vertrauliches, Konzept §8).
- ``default_mode``: Modus ab Werk, solange die Konsole oder der Job ihn nicht ändert
  (``close_check_rule_state`` überschreibt):
  - ``active``: rechnen, zählen, anzeigen;
  - ``quiet``: anzeigen, aber nur in der eingeklappten Gruppe (Selbstkorrektur);
  - ``shadow``: rechnen und zählen (``outcome='shadow'``), nicht anzeigen;
  - ``off``: gar nicht rechnen.
  Textregeln werden nur ``active`` ausgeliefert, wenn sie auf dem Testkorpus unter
  ``MAX_FALSE_ALARM_RATE`` Fehlalarm liegen (``tests/test_close_check_corpus.py`` erzwingt das).
- ``action``: Haupt-Aktion des Hinweises; die Oberfläche nutzt dafür die vorhandenen Wege
  (Pendenz: ``POST /protocols/{id}/quick-todos``, Termin: Block «Termin verknüpfen» mit ``new_event``
  bzw. ``event_id``, Vertraulich: ``PUT /protocols/{id}/classification``, sonst Sprung zum Block).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Group = Literal["data", "text"]
Level = Literal["notice", "hint"]
Mode = Literal["active", "quiet", "shadow", "off"]
Action = Literal[
    "create_todo", "link_event", "create_event", "raise_classification", "open_block", "open_todo", "open_event",
    "choose_reading_circle", "none",
]

MODES: tuple[Mode, ...] = ("active", "quiet", "shadow", "off")
# Testkorpus und Schatten: höchstens so viel Fehlalarm, sonst nicht «active» (Konzept §8)
MAX_FALSE_ALARM_RATE = 0.20
# Zusätzlich auf dem unabhängigen Teil des Korpus (nicht zum Abstimmen verwendet, kleine Stichprobe von
# rund 60 Satzmustern - darum etwas Spielraum): darüber bleibt eine Regel im Schatten
MAX_FALSE_ALARM_RATE_HOLDOUT = 0.25
# Selbstkorrektur (Job close_check_rule_review): mehr als 60 % ignoriert über mindestens 30 Fälle
REVIEW_IGNORED_SHARE = 0.60
REVIEW_MIN_CASES = 30
# … und aus mindestens so vielen Organisationen (Security-Review 1.18: ein Mandant allein schaltet nichts ab)
REVIEW_MIN_TENANTS = 3
# Höchstens so viele Hinweise je Prüfung (die Oberfläche zeigt davon höchstens 5 offen)
MAX_FINDINGS = 40
# Textregeln, die im Dialog unter «Unvollständig» stehen (Konzept §10: Kontaktdaten im Fliesstext eines
# internen Protokolls sind ein Mangel, kein Vorschlag)
INCOMPLETE_TEXT_RULES: frozenset[str] = frozenset({"contacts_in_text"})


@dataclass(frozen=True)
class Rule:
    code: str
    group: Group
    level: Level
    default_mode: Mode
    action: Action


_RULES: tuple[Rule, ...] = (
    # ── Datenprüfungen (§10, ohne «Termin ohne Ort» nach §11) ─────────────────
    Rule("todo_no_due", "data", "notice", "active", "open_todo"),
    Rule("todo_no_assignee", "data", "notice", "active", "open_todo"),
    Rule("todo_due_past", "data", "notice", "active", "open_todo"),
    Rule("todo_assignee_absent", "data", "hint", "active", "none"),
    Rule("todo_assignee_left", "data", "notice", "active", "open_todo"),
    Rule("todo_duplicate", "data", "notice", "active", "open_todo"),
    Rule("todos_not_discussed", "data", "notice", "active", "none"),
    Rule("event_no_time", "data", "notice", "active", "open_event"),
    Rule("event_overlap", "data", "hint", "active", "open_event"),
    Rule("attendance_missing", "data", "notice", "active", "open_block"),
    Rule("agenda_empty", "data", "notice", "active", "open_block"),
    # Was als «Serie» gilt, ist nicht eindeutig (Vorlage mit automatischem Folgeprotokoll): erst Schatten
    Rule("series_no_next_event", "data", "notice", "shadow", "none"),
    Rule("reading_circle_empty", "data", "notice", "active", "choose_reading_circle"),
    # Namen im Text erkennen ist unscharf (Übernamen, Namensteile): erst Schatten
    Rule("person_not_in_circle", "data", "hint", "shadow", "none"),
    Rule("attachment_missing", "data", "notice", "active", "open_block"),
    # Korpus gesamt 8 %, unabhängiger Teil 40 % Fehlalarm («Wer macht was???»): erst Schatten
    Rule("placeholder_text", "data", "notice", "shadow", "open_block"),
    # ── Textregeln Stufe 1, Deutsch (D2, §8: zwei Signale, Ausschlüsse, Schwelle je Art) ──
    Rule("contacts_in_text", "text", "notice", "active", "raise_classification"),
    Rule("text_event", "text", "notice", "active", "create_event"),
    # Korpus gesamt 6 %, unabhängiger Teil 32 % Fehlalarm (Amtszeiten, Rücktritte mit «bis»): erst Schatten
    Rule("text_todo", "text", "notice", "shadow", "create_todo"),
    # Unabhängiger Teil: findet Vertrauliches ohne Schlüsselwort kaum (Sache der KI-Stufe D3): Schatten
    Rule("text_confidential", "text", "hint", "shadow", "raise_classification"),
)

RULES: dict[str, Rule] = {rule.code: rule for rule in _RULES}
RULE_CODES: tuple[str, ...] = tuple(RULES)
TEXT_RULES: tuple[str, ...] = tuple(code for code, rule in RULES.items() if rule.group == "text")

# Mindestsicherheit je Textregel (§8 «je Art eine eigene Schwelle»): Termine hoch, Pendenzen mittel,
# Vertrauliches tief (dafür nur als leiser Hinweis)
THRESHOLDS: dict[str, float] = {
    "contacts_in_text": 0.9,
    "text_event": 0.7,
    "text_todo": 0.7,
    "text_confidential": 0.6,
    "attachment_missing": 0.7,
    "placeholder_text": 0.8,
}
