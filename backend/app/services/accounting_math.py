"""Rechenkern des Kontenplans (Buchhaltung F1, 1.18) - reine Funktionen ohne Datenbank.

Qualitätsregel Finanzen: Geld nur als Ganzzahl in Rappen, keine Rundung in diesem Modul (die
Beträge kommen schon in Rappen aus dem Hauptbuch). Getrennt vom Dienst, damit Eigenschafts- und
Mutationstests den Kern ohne Datenbank prüfen (tests/test_accounting_math.py).

Vorzeichen-Regel (einzige Stelle): Aktiven und Aufwand Soll - Haben, alle übrigen Arten
(Passiven, Eigenkapital, Ertrag, Umbuchung) Haben - Soll.
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping

DEBIT_NORMAL_KINDS = frozenset({"asset", "expense"})
PERIOD_KINDS = frozenset({"income", "expense"})  # Erfolgskonten: nur Bewegung im Zeitraum


def check_rappen(*values: int) -> None:
    for value in values:
        if type(value) is not int:  # bool und float sind kein Geldbetrag
            raise TypeError("Beträge nur als Ganzzahl in Rappen")


def signed_balance(kind: str, debit_rappen: int, credit_rappen: int) -> int:
    """Saldo aus Sicht der Kontoart."""
    check_rappen(debit_rappen, credit_rappen)
    if kind in DEBIT_NORMAL_KINDS:
        return debit_rappen - credit_rappen
    return credit_rappen - debit_rappen


def with_opening(kind: str, debit_rappen: int, credit_rappen: int, opening_rappen: int) -> tuple[int, int]:
    """Soll/Haben im Zeitraum plus Anfangsbestand (Soll - Haben vor dem Zeitraum) für Bestandskonten.
    Erfolgskonten zeigen nur die Bewegung im Zeitraum (Anfangsbestand fällt weg)."""
    check_rappen(debit_rappen, credit_rappen, opening_rappen)
    if kind in PERIOD_KINDS:
        return debit_rappen, credit_rappen
    if opening_rappen > 0:
        return debit_rappen + opening_rappen, credit_rappen
    return debit_rappen, credit_rappen - opening_rappen


def roll_up(
    parents: Mapping[int, int | None],
    leaves: Mapping[int, Mapping[str, tuple[int, int]]],
) -> dict[int, dict[str, tuple[int, int]]]:
    """Soll/Haben je Gruppe und Währung = Summe aller Konten darunter (alle Ebenen, keine Umrechnung).

    ``parents``: Konto → Gruppe (None = oberste Ebene); ``leaves``: Konto → Währung → (Soll, Haben)
    der Konten mit eigenen Zeilen. Zyklen (dürfen nie vorkommen, Trigger) brechen ab statt endlos zu laufen."""
    totals: dict[int, dict[str, tuple[int, int]]] = {}
    for account_id, by_currency in leaves.items():
        seen = {account_id}
        group = parents.get(account_id)
        while group is not None and group not in seen:
            seen.add(group)
            target = totals.setdefault(group, {})
            for currency, (debit, credit) in by_currency.items():
                check_rappen(debit, credit)
                old_debit, old_credit = target.get(currency, (0, 0))
                target[currency] = (old_debit + debit, old_credit + credit)
            group = parents.get(group)
    return totals


def suggest_numbers(count: int, *, start: int, taken: Iterable[str], reserved: Iterable[str], limit: int) -> list[str | None]:
    """``count`` freie Nummern ab ``start`` (aufsteigend, ohne vergebene und reservierte), höchstens bis
    ``limit`` (ausschliesslich); danach None (kein Vorschlag)."""
    blocked = set(taken) | set(reserved)
    result: list[str | None] = []
    candidate = start
    for _ in range(count):
        while candidate < limit and str(candidate) in blocked:
            candidate += 1
        if candidate >= limit:
            result.append(None)
            continue
        result.append(str(candidate))
        candidate += 1  # aufsteigend: die vergebene Nummer kommt nie wieder an die Reihe
    return result
