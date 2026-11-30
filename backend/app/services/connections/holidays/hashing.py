"""Inhalts-Hash der vom Abgleich verwalteten Termin-Felder (OpenHolidays).

Eigenes, schlankes Modul ohne Abhängigkeiten auf Dienste: ``services/event_sources.py`` braucht den
Hash für ``EventRead.integration_source`` und wird über ``Event.integration_source`` aus
``models/entities.py`` erreicht. Über ``holidays.sync`` hinge daran der ganze Connector-Stapel
(Secrets, HTTP-Client), den z. B. der storage-worker nie laden soll
(``tests/test_process_kind_secrets.py``).
"""

from __future__ import annotations

import hashlib
import json
from datetime import date, time

# Felder, die der Abgleich führt; weicht der Hash ab, gilt der Termin als von Hand geändert
OWNED_FIELDS = ("title", "description", "event_date", "event_end_date", "start_time", "end_time", "event_category_id", "location", "tag", "is_cancelled")


def _plain(value):
    if isinstance(value, (date, time)):
        return value.isoformat()
    return value


def values_hash(values: dict) -> str:
    payload = {key: _plain(values.get(key)) for key in OWNED_FIELDS}
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=True).encode("ascii")).hexdigest()


def event_hash(event) -> str:
    return values_hash({key: getattr(event, key) for key in OWNED_FIELDS})
