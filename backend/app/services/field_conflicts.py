"""Feldgenaue optimistische Prüfung für Datensätze ohne eigene Version (Collaboration 1.7).

Pendenzen, Anliegen, Termine und Traktandentitel waren «last write wins»: wer zuletzt speicherte,
überschrieb still, was eine andere Person inzwischen am selben Feld geändert hatte. Neue Clients
senden zu jedem geänderten Feld den Wert, von dem sie ausgingen (``expected``, Darstellung wie in
der Leseantwort). Der Server vergleicht unter Zeilensperre:

- Feld unverändert (Server = erwartet) oder schon auf dem neuen Wert: kein Konflikt.
- Sonst Konflikt für dieses Feld (409 ``version_conflict`` mit Serverstand).

Felder, die der Client nicht ändert, prüft niemand - zwei Personen, die verschiedene Felder
derselben Pendenz ändern, werden so ohne Rückfrage zusammengeführt (Produktentscheid 1.7, Frage 1).
Ohne ``expected`` (ältere Clients) bleibt es beim bisherigen Verhalten.
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import HTTPException

# Obergrenze, damit niemand riesige Vergleichswerte schickt (Werte sind Feldinhalte einer Zeile)
MAX_EXPECTED_FIELDS = 40


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)


def conflicting_fields(current: dict[str, Any], expected: dict[str, Any] | None, new_values: dict[str, Any]) -> list[str]:
    """Felder, die seit dem Stand des Clients von jemand anderem geändert wurden.

    ``current``/``new_values`` in derselben JSON-Darstellung wie ``expected`` (model_dump(mode="json")).
    Unbekannte Felder in ``expected`` werden ignoriert (kein Orakel über interne Spalten)."""
    if not expected:
        return []
    conflicts: list[str] = []
    for key, base in list(expected.items())[:MAX_EXPECTED_FIELDS]:
        if key not in current:
            continue
        server = _canonical(current[key])
        if server == _canonical(base):
            continue
        if key in new_values and server == _canonical(new_values[key]):
            continue
        conflicts.append(key)
    return sorted(conflicts)


def raise_on_conflict(
    current: dict[str, Any],
    expected: dict[str, Any] | None,
    new_values: dict[str, Any],
    *,
    changed_by: str | None = None,
) -> None:
    """409 mit dem aktuellen Serverstand, wenn ein geändertes Feld inzwischen anders lautet.
    Erwarteter Zustand, kein Fehler fürs Fehlerprotokoll (HTTPException ohne Ursache)."""
    fields = conflicting_fields(current, expected, new_values)
    if fields:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "version_conflict",
                "message": "Inzwischen von jemand anderem geändert",
                "fields": fields,
                "current": current,
                "changed_by": changed_by,
            },
        )
