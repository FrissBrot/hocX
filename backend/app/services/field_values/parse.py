"""Zahlen aus Text lesen (API, Import, später Umwandlung): ein Parser für alle Wege.

Akzeptiert (PRUEFUNG 4.1): ``1234``, ``1234.5``, ``1234,5``, ``1'234.50``, ``1’234.50``,
``1 234,50``, ``-12``. Nie: führende Null («0791234567», «08000»), ``+41…``, mehr als 15
Ziffern, Prozent, Text mit Einheit. ``1.234`` ist Dezimalpunkt (Schweizer Schreibweise), ausser
der Aufrufer sagt ``comma_decimal=True`` (Spalte nutzt Komma als Dezimalzeichen).
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

MAX_NUMBER_CHARS = 32
_GROUPED = re.compile(r"^-?\d{1,3}(?:[’'   ]\d{3})+(?:[.,]\d+)?$")
_PLAIN = re.compile(r"^-?\d+(?:[.,]\d+)?$")
_DOT_GROUPED = re.compile(r"^-?\d{1,3}(?:\.\d{3})+(?:,\d+)?$")
_PROTECTED_PREFIXES = ("'=", "'+", "'-", "'@")


def parse_number(value: object, *, comma_decimal: bool = False) -> Decimal:
    """Zahl aus einer Zelle bzw. einem gesendeten Text; ValueError bei allem anderen."""
    text = str(value if value is not None else "").strip()
    if text.startswith(_PROTECTED_PREFIXES):
        text = text[1:]  # Formelschutz des Exports («'-12»)
    if not text or len(text) > MAX_NUMBER_CHARS:
        raise ValueError("not a number")
    if comma_decimal and _DOT_GROUPED.fullmatch(text):
        text = text.replace(".", "").replace(",", ".")
    elif _GROUPED.fullmatch(text):
        text = re.sub(r"[’'   ]", "", text).replace(",", ".")
    elif _PLAIN.fullmatch(text):
        text = text.replace(",", ".")
    else:
        raise ValueError("not a number")
    unsigned = text.lstrip("-")
    integer = unsigned.split(".")[0]
    if len(integer) > 1 and integer.startswith("0"):
        raise ValueError("leading zero")  # Telefon, Postleitzahl, Mitgliedernummer
    if len(unsigned.replace(".", "")) > 15:
        raise ValueError("too many digits")
    try:
        return Decimal(text)
    except InvalidOperation as exc:  # pragma: no cover - Muster oben lässt nur Zahlen durch
        raise ValueError("not a number") from exc


# ── Ja/Nein, Datum, Erkennung (Import «Liste aus Datei», Umwandlung; hocX 1.17, L4/L5) ─────────

# Wörter für «Ja» in den vier Sprachen, zusätzlich zu den neutralen Wörtern von
# import_matching (x, 1, true, wahr, vrai, vero, …). «Nein»-Wörter stehen dort vollständig.
YES_WORDS: tuple[str, ...] = ("ja", "yes", "oui", "sì", "si")

# Datum, wie Menschen es schreiben (TT.MM.JJJJ, T.M.JJ) oder ISO (auch Excel-Datumszellen, die
# die Tabellen-Sandbox als «2026-07-12» bzw. «2026-07-12 00:00» liefert). Bewusst NICHT:
# Excel-Seriennummern und «20261214» - in einer Textspalte sind das Zahlen, keine Daten.
_DATE_TEXT = re.compile(r"^(?:\d{1,2}\.\d{1,2}\.(?:\d{2}|\d{4})|\d{4}-\d{2}-\d{2}(?:[ T]00:00(?::00)?)?)$")
_COMMA_DECIMAL = re.compile(r"^-?(?:\d+|\d{1,3}(?:\.\d{3})+),\d+$")
# Spaltenköpfe, unter denen Ziffern Kennungen sind (Postleitzahl, Telefon, Mitgliedernummer …):
# nie als Zahl vorschlagen und keinen Hinweis «umwandeln?» zeigen.
_IDENTIFIER_HEADER = re.compile(
    r"(?:^|[^a-zà-ü])(?:plz|postleitzahl|zip|postcode|npa|cap|tel|telefon|phone|natel|handy|mobile|"
    r"nr|nummer|no|num[ée]ro|id|iban|ahv|avs|kennung)(?:$|[^a-zà-ü])",
    re.IGNORECASE,
)


def looks_like_date(text: str) -> bool:
    return bool(_DATE_TEXT.fullmatch(text.strip()))


def parse_date_text(text: str):
    """Datum aus Text, nur in den Formaten von ``looks_like_date`` (Umwandlung, Erkennung)."""
    from app.services import import_matching

    cleaned = text.strip()
    if not looks_like_date(cleaned):
        raise ValueError("not a date")
    return import_matching.parse_day(cleaned.split(" ")[0].split("T")[0])


def uses_comma_decimal(texts) -> bool:
    """Schreibt eine Spalte Dezimalzahlen mit Komma («12,50», «1.234,50»)? Dann ist ein Punkt
    darin Tausendertrenner (PRUEFUNG 4.1, spaltenweise entschieden)."""
    return any(_COMMA_DECIMAL.fullmatch(str(text).strip()) for text in texts)


def is_identifier_header(header: str | None) -> bool:
    return bool(header) and bool(_IDENTIFIER_HEADER.search(str(header)))
