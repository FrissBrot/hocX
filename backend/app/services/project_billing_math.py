"""Rechenkern der Verrechnung (1.19 P8) - datenbankfrei, nur Ganzzahlen (Minuten, Hundertstel, Rappen).

Qualitätsregel Finanzen: genau eine Rundungsstelle je Rechnungszeile, keine Fliesskommazahl. Getrennt vom Dienst,
damit Eigenschafts-, Golden- und Mutationstests den Kern ohne Datenbank prüfen (``tests/test_project_billing_math.py``
mit unabhängiger Nachrechnung über ``Fraction``).

**Zeit** (Entscheid 3 vom 22.12.2026): eine Rechnungszeile je Position (Tätigkeit, Satz) - der Satz ist der Snapshot
am Zeiteintrag (P6). Menge = Summe der *gerundeten* Minuten (Rundung je Eintrag, Viertelstunde bzw. 6 Minuten, schon
beim Erfassen gespeichert) in Stunden-Hundertsteln (exakt, weil jede Einheit durch 3 teilbar ist). Betrag =
``invoice_math.line_amount_rappen(Menge, Satz)`` - identisch mit ``time_math.amount_rappen(Minuten, Satz)`` (die Zeile
prüft das bei jedem Aufbau). Einträge mit 0 gerundeten Minuten (kürzer als die halbe Einheit) sind nicht verrechenbar.

**Positionen von Hand** (Entscheid 4): je Position eine Zeile, Betrag = Menge (Hundertstel) × Preis, kaufmännisch auf
den Rappen (gleiche Formel wie die Rechnungszeile und der CHECK ``ck_project_charge_amount``).

Summe aller Zeilenbeträge = Summe der verrechneten Leistungen (je Position einmal gerundet); der Rechnungsentwurf
übernimmt die Zeilen unverändert, die Datenbank prüft es am Ende jeder Transaktion (HX016).
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Hashable, Iterable, Sequence
from dataclasses import dataclass, field

from app.services import invoice_math, time_math

MAX_INVOICE_LINES = 200  # = invoice_service._replace_lines
MAX_QUANTITY_HUNDREDTHS = 100_000_000  # = Migration 2380
MAX_UNIT_RAPPEN = 100_000_000  # = Migration 2380
# Rechnungsmenge numeric(10,2): höchstens 99'999'999.99
MAX_LINE_QUANTITY_HUNDREDTHS = 9_999_999_999


def _check_int(*values: object) -> None:
    for value in values:
        if type(value) is not int:
            raise TypeError("nur Ganzzahlen (Minuten, Hundertstel, Rappen)")


def charge_amount_rappen(quantity_hundredths: int, unit_rappen: int) -> int:
    """Betrag einer Position von Hand (= Rechnungszeile)."""
    _check_int(quantity_hundredths, unit_rappen)
    if not 1 <= quantity_hundredths <= MAX_QUANTITY_HUNDREDTHS:
        raise ValueError("Menge ausserhalb des Bereichs")
    if not 0 <= unit_rappen <= MAX_UNIT_RAPPEN:
        raise ValueError("Preis ausserhalb des Bereichs")
    return invoice_math.line_amount_rappen(quantity_hundredths, unit_rappen)


@dataclass(frozen=True)
class TimeItem:
    """Ein freigegebener Zeiteintrag zur Verrechnung (gerundete Minuten und Satz als Snapshot)."""

    key: Hashable
    activity: Hashable
    rate_rappen: int
    minutes: int


@dataclass(frozen=True)
class ChargeItem:
    key: Hashable
    quantity_hundredths: int
    unit_rappen: int


@dataclass
class LinePlan:
    """Eine entstehende Rechnungszeile."""

    source: str  # time | charge
    activity: Hashable | None
    quantity_hundredths: int
    unit_rappen: int
    amount_rappen: int
    minutes: int | None
    items: list[Hashable] = field(default_factory=list)


def time_lines(items: Iterable[TimeItem], activity_order: Sequence[Hashable] = ()) -> list[LinePlan]:
    """Zeilen je (Tätigkeit, Satz). Reihenfolge: Tätigkeiten wie ``activity_order`` (sonst erstes Auftreten), darin
    der Satz aufsteigend."""
    groups: dict[tuple[Hashable, int], LinePlan] = {}
    first_seen: list[Hashable] = []
    for item in items:
        _check_int(item.minutes, item.rate_rappen)
        if item.minutes <= 0 or item.minutes > time_math.MAX_ENTRY_MINUTES:
            raise ValueError("nur Einträge mit gerundeten Minuten 1 bis 1440")
        if item.minutes % 3:
            raise ValueError("gerundete Minuten ohne exakte Stunden-Hundertstel")
        if not 0 <= item.rate_rappen <= time_math.MAX_RATE_RAPPEN:
            raise ValueError("Satz ausserhalb des Bereichs")
        group_key = (item.activity, item.rate_rappen)
        line = groups.get(group_key)
        if line is None:
            line = groups[group_key] = LinePlan(source="time", activity=item.activity, quantity_hundredths=0,
                                                unit_rappen=item.rate_rappen, amount_rappen=0, minutes=0)
            if item.activity not in first_seen:
                first_seen.append(item.activity)
        line.minutes = (line.minutes or 0) + item.minutes
        line.items.append(item.key)
    order = {activity: index for index, activity in enumerate([*activity_order, *first_seen])}
    result = sorted(groups.values(), key=lambda line: (order.get(line.activity, len(order)), line.unit_rappen))
    for line in result:
        minutes = int(line.minutes or 0)
        line.quantity_hundredths = time_math.hours_hundredths(minutes)
        if line.quantity_hundredths > MAX_LINE_QUANTITY_HUNDREDTHS:
            raise ValueError("Menge zu gross für eine Rechnungszeile")
        line.amount_rappen = invoice_math.line_amount_rappen(line.quantity_hundredths, line.unit_rappen)
        # Zweite, unabhängige Formel (Minuten × Satz / 60): muss auf den Rappen gleich sein
        if line.amount_rappen != time_math.amount_rappen(minutes, line.unit_rappen):
            raise ArithmeticError("Zeilenbetrag weicht von Minuten × Satz ab")
    return result


def charge_lines(items: Iterable[ChargeItem]) -> list[LinePlan]:
    lines = []
    for item in items:
        amount = charge_amount_rappen(item.quantity_hundredths, item.unit_rappen)
        lines.append(LinePlan(source="charge", activity=None, quantity_hundredths=item.quantity_hundredths,
                              unit_rappen=item.unit_rappen, amount_rappen=amount, minutes=None, items=[item.key]))
    return lines


def plan(time_items: Iterable[TimeItem], charge_items: Iterable[ChargeItem],
         activity_order: Sequence[Hashable] = ()) -> list[LinePlan]:
    """Alle Zeilen: zuerst Zeit je Tätigkeit, danach die Positionen von Hand in der gegebenen Reihenfolge."""
    lines = time_lines(time_items, activity_order) + charge_lines(charge_items)
    if len(lines) > MAX_INVOICE_LINES:
        raise OverflowError("mehr als 200 Rechnungszeilen")
    return lines


def lines_total_rappen(lines: Iterable[LinePlan]) -> int:
    return invoice_math.invoice_total_rappen([line.amount_rappen for line in lines])


def open_amount_rappen(rows: Iterable[tuple[Hashable, int, int]]) -> int:
    """Offener Zeitbetrag eines Projekts: (Tätigkeit, Satz, gerundete Minuten) je Eintrag; je Position einmal
    gerundet, dann summiert - dieselbe Rechnung wie die Verrechnung aller offenen Einträge und wie die Sicht
    ``v_assistant_project_billing``."""
    groups: dict[tuple[Hashable, int], int] = {}
    for activity, rate, minutes in rows:
        _check_int(rate, minutes)
        if minutes < 0 or rate < 0:
            raise ValueError("Minuten und Satz nicht negativ")
        groups[(activity, rate)] = groups.get((activity, rate), 0) + minutes
    return sum(time_math.amount_rappen(minutes, rate) for (_activity, rate), minutes in groups.items())


def preview_hash(payload: dict) -> str:
    """Fingerabdruck einer Vorschau (Leistungen mit ihren Snapshots, Optionen). Ändert sich etwas zwischen Vorschau und
    Entwurf (Satz, Minuten, Freigabe, Position), lehnt der Entwurf ab (``preview_stale``)."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
