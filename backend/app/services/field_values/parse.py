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
