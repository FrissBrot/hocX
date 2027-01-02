"""Bereichsgrenze für Datumsfilter in Query/Body.

«Enddatum + 1 Tag» läuft bei ``9999-12-31`` in einen ``OverflowError`` (500 + Fehlerprotokoll);
Filter und Exporte begrenzen ihre Daten deshalb auf 2000-01-01 … 2999-12-31 (wie die Termindaten).
"""
from __future__ import annotations

from datetime import date

MIN_FILTER_DATE = date(2000, 1, 1)
MAX_FILTER_DATE = date(2999, 12, 31)
