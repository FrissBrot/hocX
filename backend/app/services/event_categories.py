"""Termin-Kategorien mit eigenem Verhalten (globale Nachschlagetabelle ``event_category``).

``holiday`` «Ferien & Feiertage» (Migration 0360_openholidays, feste ID 5): Termine nur zur Info,
angelegt vom Datenconnector OpenHolidays (``services/connections/holidays``). Sie

- bekommen keine Fotos zugeordnet (``photo_event_link_service``),
- zählen nicht in Statistik, Anwesenheit und Bussen (``statistics_common``),
- bekommen keine Protokoll-Zyklen (``event_service``),
- erscheinen nicht als Abgabe-/Paket-/Fälligkeits-Termin und nicht als «nächste Termine» im Dashboard,
- erscheinen in Terminlisten/Kalendern von Protokollen und Document Studio nur, wenn der Baustein
  sie ausdrücklich einschliesst (``event_filter.include_holidays`` bzw. ``include_holidays``),
- erscheinen im Kalender-Abo nur mit ``calendar_feed.include_holidays``.

Die ID ist fest, damit Backend (auch Roh-SQL) und Frontend (``lib/events/categories.ts``) sie ohne
Nachschlagen kennen; Exporte/Importe übertragen die Kategorie weiter über den Code.
"""

from __future__ import annotations

HOLIDAY_CATEGORY_CODE = "holiday"
HOLIDAY_CATEGORY_ID = 5
DEFAULT_CATEGORY_CODE = "other"


def is_holiday(event) -> bool:
    """True für Info-Termine «Ferien & Feiertage» (ORM-Objekt oder alles mit ``event_category_id``)."""
    return getattr(event, "event_category_id", None) == HOLIDAY_CATEGORY_ID
