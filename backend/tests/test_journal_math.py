"""Eigenschafts- und Mutationstests des Journal-Rechenkerns (Qualitätsregel Finanzen 1.18).

``app.services.journal_math`` ist rein (keine Datenbank). Geprüft wird gegen eine zweite, bewusst
anders geschriebene Referenz (unabhängige Nachrechnung) sowie mit festen Beispielen.

Mutationstest-Kandidaten des Kerns (von Hand durchgespielt, alle von diesem Test erkannt):
- ``difference_rappen``: ``debit - credit`` → ``credit - debit`` (Vorzeichen) oder ``debit + credit``;
- ``total_debit_rappen``: ``sum(debit)`` → ``sum(credit)`` (bei unausgeglichenen Zeilen verschieden);
- ``money_amount_rappen``: ``debit - credit`` → ``credit - debit`` (Vorzeichen fürs Kassenbuch).
"""
from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from app.services import journal_math

rappen = st.integers(min_value=0, max_value=10**13)
sides = st.lists(st.tuples(rappen, rappen), min_size=0, max_size=20)


def _ref_difference(rows):
    """Referenz: Soll minus Haben, Zeile für Zeile aufsummiert (anders geschrieben als der Kern)."""
    debit = sum(d for d, _c in rows)
    credit = sum(c for _d, c in rows)
    return debit - credit


@given(sides)
def test_difference_matches_reference(rows):
    assert journal_math.difference_rappen(rows) == _ref_difference(rows)


@given(sides)
def test_total_debit_matches_reference(rows):
    assert journal_math.total_debit_rappen(rows) == sum(d for d, _c in rows)


@given(rappen, rappen)
def test_money_amount_sign(debit, credit):
    amount = journal_math.money_amount_rappen(debit, credit)
    assert amount == debit - credit
    # Soll auf ein Geldkonto ist ein Zufluss (≥ 0 bei reinem Soll), Haben ein Abfluss
    if credit == 0:
        assert amount >= 0
    if debit == 0:
        assert amount <= 0


@given(st.lists(st.tuples(rappen, rappen), min_size=1, max_size=20))
def test_balanced_entry_has_zero_difference(rows):
    # Eine ausgeglichene Buchung bauen: eine Gegenzeile, die den Rest ausgleicht
    diff = _ref_difference(rows)
    balanced = list(rows) + ([(0, diff)] if diff > 0 else [(-diff, 0)] if diff < 0 else [])
    assert journal_math.difference_rappen(balanced) == 0


def test_rejects_float_and_negative():
    import pytest

    with pytest.raises(TypeError):
        journal_math.difference_rappen([(1.0, 0)])
    with pytest.raises(ValueError):
        journal_math.difference_rappen([(-1, 0)])


def test_fixed_examples():
    # «Umbuchung Bank → Kasse» 100.00: Kasse Soll 10000, Bank Haben 10000 → ausgeglichen
    assert journal_math.difference_rappen([(10_000, 0), (0, 10_000)]) == 0
    assert journal_math.total_debit_rappen([(10_000, 0), (0, 10_000)]) == 10_000
    assert journal_math.money_amount_rappen(10_000, 0) == 10_000
    assert journal_math.money_amount_rappen(0, 10_000) == -10_000
