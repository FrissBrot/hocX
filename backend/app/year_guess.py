"""Jahr für ein Datum ohne Jahr («Sa 3.1.», «29.2.») – gemeinsame Regel aller Importe (1.19).

Produktentscheid vom 30.12.2026, gilt für Termin-Import, Finanz-Archiv- und CSV-Import:

- Ergibt der genannte Wochentag **eindeutig** ein nahes Jahr, wird dieses genommen.
- Sonst wählt die Person das Jahr in der Vorschau (ohne Wochentag, Wochentag passt zu keinem oder
  mehreren nahen Jahren, «29.2.» ohne nahes Schaltjahr).
- Nie still ins Vorjahr legen, nie mit einem Fehler abbrechen: wer nichts sicher weiss, fragt.

«Nah» heisst: das Datum liegt höchstens ``NEAR_DAYS`` Tage vor oder nach dem Bezugsdatum
(meist heute, beim Archiv-Import z. B. das Ende des Geschäftsjahrs). Zur Wahl angeboten werden
Vorjahr, Bezugsjahr und Folgejahr, soweit es das Datum dort gibt; gibt es keines davon (29.2.),
das letzte und das nächste Schaltjahr.

Wochentage zählen wie ``date.weekday()``: Montag = 0 … Sonntag = 6.
"""

from __future__ import annotations

import calendar
from collections.abc import Collection, Iterable
from dataclasses import dataclass
from datetime import date
from typing import Literal

# Ein Jahr vor oder nach dem Bezugsdatum, mit Schalttag
NEAR_DAYS = 366

YearReason = Literal["weekday", "no_weekday", "weekday_unclear", "leap_day"]


@dataclass(frozen=True)
class YearGuess:
    """Ergebnis: ``year`` gesetzt nur, wenn der Wochentag eindeutig war; sonst fragen (``options``)."""

    year: int | None
    reason: YearReason
    options: tuple[int, ...]

    @property
    def needs_choice(self) -> bool:
        return self.year is None


def _resolve(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _is_near(value: date, reference: date) -> bool:
    return abs((value - reference).days) <= NEAR_DAYS


def year_options(day: int, month: int, reference: date) -> tuple[int, ...]:
    """Jahre zur Wahl in der Vorschau: Vorjahr, Bezugsjahr, Folgejahr (wo es das Datum gibt);
    für den 29.2. ohne Schaltjahr darunter das letzte und das nächste Schaltjahr."""
    years = tuple(year for year in (reference.year - 1, reference.year, reference.year + 1) if _resolve(year, month, day))
    if years:
        return years
    before = next(year for year in range(reference.year - 2, reference.year - 9, -1) if calendar.isleap(year))
    after = next(year for year in range(reference.year + 2, reference.year + 9) if calendar.isleap(year))
    return (before, after) if _resolve(before, month, day) and _resolve(after, month, day) else ()


def near_years(day: int, month: int, reference: date) -> tuple[int, ...]:
    """Jahre, in denen es das Datum gibt und es nah am Bezugsdatum liegt."""
    return tuple(
        year
        for year in (reference.year - 1, reference.year, reference.year + 1)
        if (value := _resolve(year, month, day)) is not None and _is_near(value, reference)
    )


def guess_year(day: int, month: int, *, reference: date, weekdays: Collection[int] = ()) -> YearGuess:
    """Jahr für «Tag.Monat.» mit optional genannten Wochentagen (siehe Moduldoku)."""
    options = year_options(day, month, reference)
    near = near_years(day, month, reference)
    if not weekdays:
        reason: YearReason = "leap_day" if not near else "no_weekday"
        return YearGuess(None, reason, options)
    wanted = set(weekdays)
    fits = [year for year in near if date(year, month, day).weekday() in wanted]
    if len(fits) == 1:
        return YearGuess(fits[0], "weekday", options)
    return YearGuess(None, "leap_day" if not near else "weekday_unclear", options)


def guess_base_year(items: Iterable[tuple[int, int, Collection[int]]], *, reference: date) -> YearGuess:
    """Gemeinsames Jahr für mehrere Daten ohne Jahr (z. B. Zeilen eines Kontoauszugs ohne Jahreswechsel).

    ``items`` = (Tag, Monat, Wochentage). Ein Jahr wird nur genommen, wenn genau ein nahes Jahr zu
    allen genannten Wochentagen passt und mindestens ein Wochentag genannt ist. Wer einen Jahreswechsel
    in der Liste braucht (Dezember → Januar), rechnet ihn selbst ab dem gewählten Jahr."""
    items = list(items)
    if not items:
        return YearGuess(None, "no_weekday", ())
    first_day, first_month, _ = items[0]
    options = year_options(first_day, first_month, reference)
    with_weekday = [(day, month, set(days)) for day, month, days in items if days]
    if not with_weekday:
        return YearGuess(None, "no_weekday", options)
    fits = []
    for year in near_years(first_day, first_month, reference):
        if all((value := _resolve(year, month, day)) is not None and value.weekday() in days for day, month, days in with_weekday):
            fits.append(year)
    if len(fits) == 1:
        return YearGuess(fits[0], "weekday", options)
    return YearGuess(None, "weekday_unclear", options)
