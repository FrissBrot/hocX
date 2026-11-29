"""Angaben für die Anzeige eines Import-Auftrags, die aus den gespeicherten JSON-Feldern
(``listing_state``, ``album_report``) abgeleitet werden. Reine Funktionen ohne Datenbankzugriff.

Der gerade gelesene Ordner und die Albumnamen sind Mandantendaten: sie gehen nur in die Antwort
des Auftrags (mandantengebunden, Berechtigung ``files.import``), nie in Logs oder Fehlertexte.
"""

from __future__ import annotations

from typing import Any

# Anzeige-Grenze für den gerade gelesenen Ordner (tiefe Pfade nicht ungekürzt ausliefern)
MAX_CURRENT_PATH_LENGTH = 300


def current_listing_path(status: str, state: dict[str, Any] | None) -> str | None:
    """Ordner, den das Auflisten als Nächstes bzw. gerade liest (Kopf der Warteschlange).

    Nur während ``listing``; davor und danach ``None``. Ist der Pfad länger als die Grenze,
    bleibt das Ende stehen (der gerade gelesene Ordner), der Anfang wird durch «…/» ersetzt.
    """
    if status != "listing" or not isinstance(state, dict):
        return None
    queue = state.get("queue")
    if not isinstance(queue, list) or not queue or not isinstance(queue[0], dict):
        return None
    path = queue[0].get("path")
    if not isinstance(path, str) or not path.strip():
        return None
    path = path.strip()
    if len(path) <= MAX_CURRENT_PATH_LENGTH:
        return path
    tail = path[-(MAX_CURRENT_PATH_LENGTH - 2):]
    cut = tail.find("/")
    return "…/" + (tail[cut + 1:] if 0 <= cut < len(tail) - 1 else tail)


def with_album_images(report: dict[str, Any] | None, name: str, added: int) -> dict[str, Any]:
    """Neuer ``album_report`` mit ``added`` weiteren Bildern im Album ``name``.

    Gibt immer ein neues Dict zurück (SQLAlchemy erkennt die Änderung am JSONB-Feld nur so).
    Alben ohne Berichtseintrag (per ID gewählte bestehende Alben) bleiben unberührt.
    """
    result = dict(report or {})
    entry = result.get(name)
    if not isinstance(entry, dict) or added <= 0:
        return result
    result[name] = {**entry, "images": _count(entry.get("images")) + added}
    return result


def album_rows(report: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Zeilen des Albumberichts, nach Name sortiert. Ältere Aufträge ohne Zählung: ``images`` = None."""
    rows: list[dict[str, Any]] = []
    for name, entry in sorted((report or {}).items()):
        if not isinstance(entry, dict):
            entry = {}
        rows.append(
            {
                "name": str(name),
                "reused": bool(entry.get("reused")),
                "candidates": _count(entry.get("candidates")),
                "images": _count(entry["images"]) if "images" in entry else None,
            }
        )
    return rows


def _count(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(0, value)
