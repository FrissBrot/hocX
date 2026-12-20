"""Rechenkern der Rechnungen (F4, 1.18) - reine Funktionen ohne Datenbank.

Qualitätsregel Finanzen: Geld nur als Ganzzahl in Rappen, nie Fliesskomma. Getrennt vom Dienst,
damit Eigenschafts- und Mutationstests den Kern ohne Datenbank prüfen (tests/test_invoice_math.py),
inklusive einer zweiten, unabhängig geschriebenen Referenz für die Aufteilung.
"""

from __future__ import annotations

from collections.abc import Sequence


def line_amount_rappen(quantity_milli: int, unit_rappen: int) -> int:
    """Positionsbetrag = Menge × Einzelpreis. ``quantity_milli`` ist die Menge in 1/100 (numeric(10,2)
    als Integer-Hundertstel), damit nicht gerundet wird; das Ergebnis wird kaufmännisch auf den Rappen
    gerundet (0.5 auf). Beispiel: 2.5 Stück × 1200 Rp = 3000 Rp."""
    if type(quantity_milli) is not int or type(unit_rappen) is not int:
        raise TypeError("Menge (Hundertstel) und Einzelpreis nur als Ganzzahl")
    if quantity_milli < 0:
        raise ValueError("Menge darf nicht negativ sein")
    # quantity_milli ist Hundertstel -> durch 100 teilen, kaufmännisch runden.
    product = quantity_milli * unit_rappen
    if product >= 0:
        return (product + 50) // 100
    return -((-product + 50) // 100)


def invoice_total_rappen(amounts: Sequence[int]) -> int:
    total = 0
    for amount in amounts:
        if type(amount) is not int:
            raise TypeError("Positionsbetrag nur als Ganzzahl in Rappen")
        total += amount
    return total


def allocate_rappen(total: int, weights: Sequence[int]) -> list[int]:
    """Verteilt ``total`` Rappen auf die Gewichte, Summe bleibt exakt ``total`` (grösster Rest).

    Bei Summe der Gewichte = 0 geht alles auf das erste Element. Negative Gesamtbeträge
    (Rückzahlungen) werden über den Betrag verteilt und am Ende das Vorzeichen zurückgesetzt.
    """
    if type(total) is not int:
        raise TypeError("total nur als Ganzzahl in Rappen")
    n = len(weights)
    if n == 0:
        raise ValueError("Mindestens ein Gewicht nötig")
    for w in weights:
        if type(w) is not int or w < 0:
            raise ValueError("Gewichte sind nicht-negative Ganzzahlen")
    sign = -1 if total < 0 else 1
    amount = abs(total)
    weight_sum = sum(weights)
    if weight_sum == 0:
        result = [0] * n
        result[0] = amount
        return [sign * x for x in result]
    # Grösster-Rest: Grundanteil + Reste der grössten Nachkommateile.
    base: list[int] = []
    remainders: list[tuple[int, int]] = []  # (rest, index)
    allocated = 0
    for i, w in enumerate(weights):
        share = amount * w
        q = share // weight_sum
        base.append(q)
        allocated += q
        remainders.append((share - q * weight_sum, i))
    leftover = amount - allocated
    remainders.sort(key=lambda t: (-t[0], t[1]))
    for k in range(leftover):
        base[remainders[k][1]] += 1
    return [sign * x for x in base]


def status_for(total_rappen: int, settled_rappen: int, *, has_credit: bool) -> str:
    """Status aus Gesamtbetrag und beglichenem Betrag (Zahlungen + Gutschriften).

    ``settled_rappen`` = Summe aller Zahlungen und Gutschriften. Offen = total - settled.
    """
    if settled_rappen <= 0:
        return "issued"
    if settled_rappen >= total_rappen:
        return "credited" if has_credit else "paid"
    return "partially_paid"
