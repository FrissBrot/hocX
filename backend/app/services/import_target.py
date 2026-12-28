"""Zielvorschlag für eine Tabelle: Liste, Termine, Personen oder Finanzen (hocX 1.20, T3, Konzept §14.3.3, Entscheid O4).

hocX schlägt das Ziel lokal aus den Spaltentiteln vor (vorhandene Synonyme der bestehenden Importe in vier Sprachen),
die Person wählt. Kein Modell, keine Zellinhalte ausser der Form (Datum ja/nein):

- **Termine:** eine Spalte heisst wie ein Datum und eine wie ein Titel/Anlass (``event_free_import._header_role``).
- **Personen:** Vorname und Nachname, oder E-Mail bzw. Geburtsdatum zusammen mit einem Namen
  (``participant_update_import.UPDATE_COLUMNS``).
- **Finanzen:** Betrag bzw. Einnahmen/Ausgaben zusammen mit Konto, Saldo oder Beleg (``finance_archive_import``) - kein
  Import hier, nur der Verweis auf den Kontenrahmen-Import bzw. das Finanz-Archiv (Entscheid E11 vom 23.12.).
- sonst **Liste** (Standard).
"""
from __future__ import annotations

from app.services import event_free_import, finance_archive_import, participant_update_import, tabular_import

TARGETS = ("list", "events", "participants", "finance")


def _folded(headers: list[str]) -> set[str]:
    return {" ".join(tabular_import.normalize_header(header).split()) for header in headers} | {
        " ".join(header.casefold().split()) for header in headers
    }


def _has(headers: set[str], names) -> bool:
    return any(tabular_import.normalize_header(name) in headers or name.casefold() in headers for name in names)


def suggest(headers: list[str]) -> dict:
    """{"target", "reason"} - ``reason`` ist ein Code für den Satz in der Oberfläche («Datum und Titel erkannt»)."""
    folded = _folded(headers)
    roles = {event_free_import._header_role(header) for header in headers}
    if "date" in roles and "title" in roles:
        return {"target": "events", "reason": "date_title"}
    person = participant_update_import.UPDATE_COLUMNS
    first, last = _has(folded, person["first_name"]), _has(folded, person["last_name"])
    if first and last:
        return {"target": "participants", "reason": "first_last_name"}
    named = first or last or _has(folded, person["display_name"])
    if named and (_has(folded, person["email"]) or _has(folded, person["birthdate"])):
        return {"target": "participants", "reason": "name_contact"}
    money = finance_archive_import._SYNONYMS
    if (_has(folded, money["amount"]) or (_has(folded, money["income"]) and _has(folded, money["expense"]))) and (
        _has(folded, money["balance"]) or _has(folded, money["receipt"]) or _has(folded, ("konto", "account", "compte", "conto"))
    ):
        return {"target": "finance", "reason": "amount_account"}
    return {"target": "list", "reason": "default"}
