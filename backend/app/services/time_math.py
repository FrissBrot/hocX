"""Rechenkern der Zeiterfassung (1.19 P6) - reine Funktionen ohne Datenbank.

Qualitätsregel Finanzen (gilt für Minuten × Satz): nur Ganzzahlen (Minuten, Rappen), nie Fliesskomma, Rundung
nur an den zwei hier definierten Stellen. Getrennt vom Dienst, damit Eigenschafts-, Golden- und Mutationstests
den Kern ohne Datenbank prüfen (``tests/test_time_math.py``, mit unabhängiger Nachrechnung über ``Fraction``).

**Rundungsstelle 1 - Minuten je Eintrag** (Entscheid 22.12.2026: Viertelstunde je Eintrag, je Organisation auf
6 Minuten umstellbar). Die Einheit kommt aus ``time_settings.rounding_unit``; die **Richtung** ist eine offene
Nutzerfrage und steht nur hier: ``ROUNDING_MODE`` (Standard «kaufmännisch auf die nächste Einheit»: ab der
halben Einheit auf, sonst ab; 7 → 0, 8 → 15, 22 → 15, 23 → 30). Gespeichert werden Rohminuten UND gerundete
Minuten mit der Einheit als Snapshot, damit eine spätere Umstellung nichts rückwirkend ändert.

**Rundungsstelle 2 - Betrag je Position.** Eine Position ist (Projekt, Tätigkeit, Satz) - genau die
Rechnungszeile, die P8 erzeugt (Entscheid 3: eine Zeile je Tätigkeit, Stunden × Satz). Betrag =
gerundete verrechenbare Minuten × Satz / 60, kaufmännisch auf den Rappen (0.5 auf). Das ist identisch mit
``invoice_math.line_amount_rappen(Stunden in Hundertsteln, Satz)``, weil die gerundeten Minuten bei beiden
Einheiten durch 3 teilbar sind (Stunden-Hundertstel = Minuten × 5 / 3 exakt). Summen über Positionen sind
Summen gerundeter Positionsbeträge (keine weitere Rundung). Wird nach Person gruppiert, gehört die Person
zur Position (Person, Projekt, Tätigkeit, Satz); deren Summe kann von der Projektsumme um höchstens einen
halben Rappen je Position abweichen - massgeblich für die Verrechnung ist die Projektsicht. Einen Betrag je
Eintrag gibt es bewusst nicht (einzeln gerundet summierte er sich anders).

Hinweis für P8: Einträge unter der halben Einheit (1-7 Minuten bei 15, 1-2 bei 6) ergeben 0 gerundete Minuten;
eine Position nur aus solchen Einträgen hat Menge 0 und darf keine Rechnungszeile werden (``quantity > 0``).
"""
from __future__ import annotations

from collections.abc import Hashable, Iterable
from dataclasses import dataclass

ROUNDING_UNITS = (15, 6)
DEFAULT_ROUNDING_UNIT = 15
ROUNDING_MODES = ("half_up", "up", "down")
# Offene Nutzerfrage (Bericht P6): Rundungsrichtung. EINE Stelle; Standard kaufmännisch.
ROUNDING_MODE = "half_up"

MAX_ENTRY_MINUTES = 1440
MAX_RATE_RAPPEN = 100_000_000  # = Migration 2010_time_tracking


def _check_int(*values: object) -> None:
    for value in values:
        if type(value) is not int:
            raise TypeError("nur Ganzzahlen (Minuten, Rappen)")


def round_minutes(minutes: int, unit: int, mode: str = ROUNDING_MODE) -> int:
    """Minuten eines Eintrags auf die Einheit runden (Rundungsstelle 1)."""
    _check_int(minutes, unit)
    if unit not in ROUNDING_UNITS:
        raise ValueError("Rundungseinheit 15 oder 6 Minuten")
    if not 1 <= minutes <= MAX_ENTRY_MINUTES:
        raise ValueError("Minuten 1 bis 1440")
    whole, rest = divmod(minutes, unit)
    if mode == "half_up":
        up = 2 * rest >= unit
    elif mode == "up":
        up = rest > 0
    elif mode == "down":
        up = False
    else:
        raise ValueError("unbekannte Rundungsrichtung")
    return (whole + (1 if up else 0)) * unit


def amount_rappen(minutes: int, rate_rappen: int) -> int:
    """Betrag einer Position: Minuten × Satz (Rappen je Stunde) / 60, kaufmännisch auf den Rappen
    (Rundungsstelle 2). Minuten und Satz sind nicht negativ."""
    _check_int(minutes, rate_rappen)
    if minutes < 0 or rate_rappen < 0:
        raise ValueError("Minuten und Satz nicht negativ")
    return (minutes * rate_rappen + 30) // 60


def hours_hundredths(minutes: int) -> int:
    """Stunden in Hundertsteln (Rechnungsmenge ``numeric(10,2)``) - nur exakt, sonst Fehler (nie still runden)."""
    _check_int(minutes)
    if minutes < 0 or minutes % 3:
        raise ValueError("Minuten ohne exakte Stunden-Hundertstel")
    return minutes * 5 // 3


@dataclass(frozen=True)
class Row:
    """Ein Zeiteintrag für die Auswertung (gerundete Minuten, Satz-Snapshot)."""

    project: Hashable
    activity: Hashable
    person: Hashable
    minutes: int
    rate_rappen: int
    billable: bool


@dataclass
class Group:
    key: Hashable
    minutes: int = 0
    billable_minutes: int = 0
    amount_rappen: int = 0
    entries: int = 0


@dataclass
class Summary:
    groups: list[Group]
    minutes: int
    billable_minutes: int
    amount_rappen: int
    entries: int


GROUP_BY = ("project", "person", "activity")


def summarize(rows: Iterable[Row], group_by: str) -> Summary:
    """Summen je Projekt, Person oder Tätigkeit. Positionsbeträge nach Rundungsstelle 2; Gruppen- und
    Gesamtbetrag = Summe der Positionsbeträge. Nicht verrechenbare Minuten zählen bei den Minuten, nie
    beim Betrag. Gruppen in der Reihenfolge ihres ersten Auftretens."""
    if group_by not in GROUP_BY:
        raise ValueError("Gruppierung project, person oder activity")
    groups: dict[Hashable, Group] = {}
    positions: dict[tuple, int] = {}
    for row in rows:
        _check_int(row.minutes, row.rate_rappen)
        if row.minutes < 0 or row.rate_rappen < 0:
            raise ValueError("Minuten und Satz nicht negativ")
        key = getattr(row, group_by)
        group = groups.get(key)
        if group is None:
            group = groups[key] = Group(key=key)
        group.minutes += row.minutes
        group.entries += 1
        if row.billable:
            group.billable_minutes += row.minutes
            position = (key, row.project, row.activity, row.rate_rappen)
            positions[position] = positions.get(position, 0) + row.minutes
    for (key, _project, _activity, rate), minutes in positions.items():
        groups[key].amount_rappen += amount_rappen(minutes, rate)
    ordered = list(groups.values())
    return Summary(
        groups=ordered,
        minutes=sum(group.minutes for group in ordered),
        billable_minutes=sum(group.billable_minutes for group in ordered),
        amount_rappen=sum(group.amount_rappen for group in ordered),
        entries=sum(group.entries for group in ordered),
    )
