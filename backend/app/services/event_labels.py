"""Bezeichnungen von Terminen an anderen Objekten (hocX 1.16, K6) - bewusst ohne Abhängigkeiten.

Teil der Regel aus ``event_visibility`` (dort wieder exportiert), aber als eigenes Modul ohne
``content_access``: Repositories, die auch der storage-worker lädt (``protocol_todo_repository``),
dürfen den Import-Graphen nicht um ``context_visibility_service``/``secret_crypto`` erweitern
(``tests/test_process_kind_secrets.py``). Stufen kommen direkt aus dem generierten Katalog.
"""
from __future__ import annotations

from typing import Any

from app.core.permissions_generated import CLASSIFICATION_CHANNEL_CAPS, CLASSIFICATION_DEFAULT, CLASSIFICATION_LEVELS

INTERNAL = CLASSIFICATION_LEVELS.index("internal")


def _level(event: Any) -> int:
    chosen = getattr(event, "classification", None)
    minimum = getattr(event, "classification_min", None)
    return max(CLASSIFICATION_DEFAULT if chosen is None else chosen, 0 if minimum is None else minimum)


def label_shown_everywhere(event: Any) -> bool:
    """Darf der Titel des Termins als Bezeichnung an *anderen* Objekten erscheinen (Fotogruppe,
    Abgabe-Element, Upload-Ergebnis), deren Liste die Clearance der Person nicht kennt? Nur bis
    «intern»; ein vertraulicher Termin bleibt dort unbenannt (K6)."""
    return event is not None and _level(event) <= INTERNAL


def shown_title_expr(event_table: Any):
    """SQL: Titel eines (Alias-)Termins nur bis «intern», sonst NULL - für Bezeichnungen an anderen
    Objekten (Fälligkeit einer Pendenz «zum Termin …», nächste Sitzung), die Listen, PDFs, Kalender
    und Connector ohne Clearance der Person ausgeben (K6)."""
    from sqlalchemy import case, func

    level = func.greatest(event_table.c.classification, event_table.c.classification_min)
    return case((level <= INTERNAL, event_table.c.title), else_=None)


def mail_shows_details(event: Any) -> bool:
    """Mail und Postfach (Kanal mail): Titel, Datum und Ort nur bis zur Obergrenze des Kanals
    («intern»); ein vertraulicher Termin erscheint nur neutral mit Link (``notifications/events.py``,
    ``inbox.py``)."""
    cap = CLASSIFICATION_CHANNEL_CAPS.get("mail")
    return _level(event) <= (INTERNAL if cap is None else cap)
