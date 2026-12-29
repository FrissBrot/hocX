"""Deterministische Nachprüfungen einer Datenantwort des Assistenten (hocX 1.19).

Ohne Modell, nur lokal auf dem Antworttext:

- ``local_dates``: Kalenderdaten im ISO-Format («2027-01-10», wie die Werkzeuge sie liefern) zeigt hocX im
  Format der App (``formatDate`` im Frontend: TT.MM.JJJJ in allen Sprachen). Läuft vor dem Wiedereinsetzen
  der Platzhalter, ändert also nur den Text des Modells, nie eingesetzte Werte.
- ``contradicts``: die Antwort behauptet eine leere Menge («Es gibt keine Pendenzen …»), stützt sich aber
  selbst auf Zeilen, die ein Werkzeug in dieser Frage geliefert hat (Fehlerbild 1.19: Text «keine»,
  Quellen mehrere Pendenzen). Dann geht die Antwort einmal mit ``DENIAL_NUDGE`` zurück an das Modell.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

_ISO_DATE = re.compile(r"(?<![\w.\-/])(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}:\d{2})(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?(?![\w\-])")


def local_dates(text: str) -> str:
    """ISO-Daten (mit optionaler Uhrzeit) als TT.MM.JJJJ [HH:MM]; ungültige Daten bleiben stehen."""

    def replace(match: re.Match) -> str:
        try:
            day = date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
        except ValueError:
            return match.group(0)
        shown = f"{day.day:02d}.{day.month:02d}.{day.year}"
        return f"{shown} {match.group(4)}" if match.group(4) else shown

    return _ISO_DATE.sub(replace, text or "")


# Behauptung einer leeren Menge im ersten Satz (nur dort steht die Kernaussage; «ohne Fälligkeit» in einer
# Aufzählung ist keine Verneinung). Bewusst eng: «Nein, …» auf eine Ja/Nein-Frage zählt nicht.
_DENIAL = re.compile(
    r"\b(?:es\s+gibt|gibt\s+es|es\s+sind|es\s+wurden|es\s+stehen|es\s+liegen|ich\s+habe|habe\s+ich|ich\s+finde|hocx\s+hat)"
    r"\s+(?:\w+\s+){0,2}?(?:keine|keinen|nichts)\b|^\s*keine\b|\bnichts\s+gefunden\b|\bkeine\s+\w*\s*gefunden\b|"
    r"\bil\s+n['’]y\s+a\s+(?:aucun|aucune|pas\s+de|rien)\b|^\s*aucun(?:e)?\b|\baucun(?:e)?\s+\w+\s+(?:n['’]a|n['’]est|ne\s)|"
    r"\bnon\s+ci\s+sono\b|\bnon\s+c['’]è\s+(?:nessun|niente)|^\s*nessun[oa]?\b|\bnon\s+ho\s+trovato\b|"
    r"\bthere\s+(?:are|is)\s+no\b|\bthere\s+are\s+none\b|^\s*no\s+\w+\s+(?:are|is|were|was|found)\b|\bi\s+found\s+no\b|"
    r"\bnone\s+(?:are|were|is)\b",
    re.IGNORECASE,
)
_FIRST_SENTENCE = re.compile(r"(?<=[^\d\s][.!?])\s+|\n")

DENIAL_NUDGE = (
    "[hocX] Deine Antwort sagt, es gebe nichts, nennt aber Zeilen aus den Werkzeugergebnissen als Quellen. Prüfe die "
    "Ergebnisse noch einmal: Hat ein Werkzeug mit passenden Filtern Zeilen geliefert, sind das die Treffer - zähle sie "
    "auf. «bis» ist immer inklusive (fällig am Datum selbst gehört dazu). Passen die Zeilen wirklich nicht, bleib bei "
    "deiner Aussage und lass sources leer. Antworte nur mit dem JSON nach Schema."
)


def denies(answer: str) -> bool:
    first = _FIRST_SENTENCE.split((answer or "").strip(), maxsplit=1)[0]
    return bool(_DENIAL.search(first))


def contradicts(final: dict[str, Any] | None, delivered_calls: list[list[str]]) -> bool:
    """Schlussantwort verneint, nennt aber gelieferte Zeilen (q…) als Quellen."""
    if not final or not bool(final.get("found")):
        return False
    proposed = final.get("sources") if isinstance(final.get("sources"), list) else []
    delivered = {key for call in delivered_calls for key in call}
    return bool(delivered.intersection(str(item) for item in proposed)) and denies(str(final.get("answer") or ""))


# ── «Nichts gefunden» statt Halluzination (1.19) ────────────────────────────────────────────────────────────
# Echter Lauf 25.12.2026: «Welche Datei beschreibt den Kanutag?», «Wer hat die Pendenz zur Vereinsfahne?» - die
# Werkzeuge lieferten Zeilen, aber keine zum Thema; das Modell antwortete trotzdem mit einer davon. Hat die (deutsche)
# Frage ein Thema-Wort und kommt keines davon in irgendeinem Werkzeugergebnis vor, ist das keine Datenantwort.
_WORD = re.compile(r"[^\W\d_][\w\-]*", re.UNICODE)
# Allgemeine Nomen der Fragen (kein Thema): Bereiche, Zeit, Personen, Fragewörter am Satzanfang
_GENERIC = frozenset("""
pendenz pendenzen aufgabe aufgaben protokoll protokolle sitzung sitzungen termin termine anlass anlässe datei dateien
dokument dokumente liste listen eintrag einträge frage fragen jahr jahre monat monate woche wochen tag tage heute
person personen leute mitglied mitglieder organisation verein gruppe gruppen leitung leitende vorstand thema themen
zahl zahlen anzahl summe stand info infos details übersicht projekt projekte budget kosten abgabe abgaben frist fristen
tagen wochen monaten jahren stunden minuten
januar februar märz april juni august september oktober november dezember montag dienstag mittwoch donnerstag
freitag samstag sonntag morgen abend nachmittag
beschluss beschlüsse inhalt inhalte text was wer wie wo wann welche welcher welches wieso warum gibt bitte hocx
""".split())


def _fold_text(text: str) -> str:
    import unicodedata

    return "".join(char for char in unicodedata.normalize("NFKD", (text or "").casefold()) if not unicodedata.combining(char))


# Zusammengesetzte allgemeine Nomen («Vorstandssitzung», «Materialliste»): der Titel steht oft nicht im Ergebnis
_GENERIC_ENDINGS = ("sitzung", "sitzungen", "versammlung", "hock", "protokoll", "protokolle", "liste", "listen", "termin",
                    "termine", "pendenz", "pendenzen", "datei", "dateien")


def topic_words(sent_question: str) -> list[str]:
    """Thema-Wörter einer deutschen Frage: gross geschriebene Wörter ab 5 Buchstaben ausser dem ersten Wort, ohne
    allgemeine Nomen und ohne Platzhalter (Namen gehen als «[Person 3]» hinaus und zählen nicht)."""
    text = re.sub(r"\[[^\[\]\n]{1,60}\]", " ", sent_question or "")
    words = _WORD.findall(text)
    return [word for index, word in enumerate(words)
            if index > 0 and word[:1].isupper() and len(word) >= 5 and word.casefold() not in _GENERIC
            and not _fold_text(word).endswith(_GENERIC_ENDINGS)]


def _stem(folded: str) -> str:
    for ending in ("en", "es", "er", "n", "s", "e"):
        if folded.endswith(ending) and len(folded) - len(ending) >= 4:
            return folded[: -len(ending)]
    return folded


def topic_missing(sent_question: str, tool_texts: list[str], lang: str) -> bool:
    """True, wenn die Frage (nur Deutsch: die Daten sind deutsch, übersetzte Fragen träfen nie) Thema-Wörter hat
    und keines in einem Werkzeugergebnis vorkommt."""
    if lang != "de":
        return False
    words = topic_words(sent_question)
    if not words:
        return False
    haystack = _fold_text("\n".join(tool_texts))
    if "[eintrag " in haystack:
        # Listeneinträge gehen als Platzhalter hinaus (A14): ob das Thema darin steht, kann hocX hier nicht sehen
        return False
    return not any(_stem(_fold_text(word)) in haystack for word in words)


# Häufige Wörter kleingeschriebener Fragen, die kein Thema sind (Zweitversuch, 1.20 S1)
_RETRY_STOP = frozenset("""
alles alle allem etwas nichts schon noch immer wieder bitte finde finden suche suchen zeige zeig zeigen haben hatten
wurde wurden worden werden steht stehen gibt geben thema themen welche welcher welches dieses diese dieser letzte
letzten letzter nächste nächsten unsere unser unserer unseren eurer euren meine meiner meinen deine deiner können
könnte müssen sollte sollen darüber darum geredet besprochen gesagt
""".split())


def retry_term(sent_question: str) -> str | None:
    """Ein Suchwort für den Zweitversuch «Suche über alles» (1.20, S1): das längste Thema-Wort der Frage (gross
    geschrieben, sonst klein geschrieben ab 5 Buchstaben), ohne Platzhalter, allgemeine Nomen und Füllwörter."""
    words = topic_words(sent_question)
    if not words:
        text = re.sub(r"\[[^\[\]\n]{1,60}\]", " ", sent_question or "")
        words = [word for word in _WORD.findall(text) if len(word) >= 5 and word.casefold() not in _GENERIC
                 and word.casefold() not in _RETRY_STOP and not _fold_text(word).endswith(_GENERIC_ENDINGS)]
    if not words:
        return None
    return max(words, key=len)[:60]
