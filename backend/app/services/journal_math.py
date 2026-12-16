"""Rechenkern des Journals (Buchhaltung F2, 1.18) - reine Funktionen ohne Datenbank.

Qualitätsregel Finanzen: Geld nur als Ganzzahl in Rappen, nie Fliesskomma; keine Rundung (die
Beträge kommen schon in Rappen). Getrennt vom Dienst, damit Eigenschafts- und Mutationstests den
Kern ohne Datenbank prüfen (tests/test_journal_math.py). Die Tests vergleichen zusätzlich mit einer
zweiten, bewusst anders geschriebenen Referenz (unabhängige Nachrechnung).
"""
from __future__ import annotations

from collections.abc import Sequence


def check_rappen(*values: int) -> None:
    for value in values:
        if type(value) is not int:  # bool und float sind kein Geldbetrag
            raise TypeError("Beträge nur als Ganzzahl in Rappen")


def difference_rappen(sides: Sequence[tuple[int, int]]) -> int:
    """Soll minus Haben über alle Zeilen (Rappen). 0 = ausgeglichen."""
    total = 0
    for debit, credit in sides:
        check_rappen(debit, credit)
        if debit < 0 or credit < 0:
            raise ValueError("Beträge dürfen nicht negativ sein")
        total += debit - credit
    return total


def total_debit_rappen(sides: Sequence[tuple[int, int]]) -> int:
    """Summe der Soll-Seite (= Summe Haben bei ausgeglichener Buchung) - der «Betrag» der Buchung."""
    total = 0
    for debit, credit in sides:
        check_rappen(debit, credit)
        total += debit
    return total


def money_amount_rappen(debit_rappen: int, credit_rappen: int) -> int:
    """Vorzeichen fürs Kassenbuch: Soll auf ein Geldkonto = Zufluss (+), Haben = Abfluss (-).

    Dieselbe Regel wie der Spiegel-Trigger (0860): bei einer einfachen Buchung mit positivem Betrag
    steht das Geldkonto im Soll. So bleibt der Kassenbuch-Saldo = Hauptbuch-Saldo je Geldkonto."""
    check_rappen(debit_rappen, credit_rappen)
    return debit_rappen - credit_rappen
