"""Gemeinsame Textfaltung für Suche und Importe: Umlaute und Akzente gleich behandeln («Mueller»
findet nicht «Müller», aber «muller» und «müller» finden beide). Beide Seiten klein schreiben und
Zeichen mit Akzent ersetzen; in SQL dieselbe Faltung über ``translate(lower(...))``
(``api/routes/search.py``)."""
from __future__ import annotations

ACCENTS_FROM = "äöüàâáéèêëíìîïóòôúùûçñß"
ACCENTS_TO = "aouaaaeeeeiiiiooouuucns"
_TABLE = str.maketrans(ACCENTS_FROM, ACCENTS_TO)


def fold_text(value: str) -> str:
    """Kleinschreibung plus Akzentfaltung (wie die globale Suche)."""
    return value.lower().translate(_TABLE)
