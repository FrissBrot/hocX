"""Abschreibungsrechnung (Anlagegüter, 1.18 Paket 4) – reiner Rechenkern ohne Datenbank.

Lineare Abschreibung: die jährliche Abschreibung ist der Anschaffungswert geteilt durch die
Nutzungsdauer in Jahren. Alles in **Rappen als Ganzzahl** (nie Float); der Restbuchwert läuft genau
auf 0 (der Rundungsrest fällt ins letzte Jahr). Die Funktion :func:`plan` ist die eine Quelle der
Wahrheit für den Abschreibungsplan – Oberfläche, Buchung und Integritätsprüfung rechnen gleich.

Anschaffungsjahr wahlweise **voll** oder **anteilig** (``prorata``, pro rata temporis je Anlage):

- ``voll``: genau ``useful_life_years`` Perioden ab dem Anschaffungsjahr, je Periode die reguläre
  Jahresrate, die letzte Periode trägt den Rundungsrest.
- ``anteilig``: das Anschaffungsjahr trägt nur den Anteil der verbleibenden Monate (der
  Anschaffungsmonat zählt voll: Bruchteil ``(13 - Monat) / 12``). Dadurch rutscht der im ersten Jahr
  nicht abgeschriebene Teil in ein zusätzliches Schlussjahr – ``useful_life_years + 1`` Perioden,
  ausser bei Anschaffung im Januar (dann voll, ``useful_life_years`` Perioden).

Invariante (durch Property-/Golden-Tests gesichert): die Summe aller Perioden-Abschreibungen ist
immer genau gleich dem Anschaffungswert; der Restbuchwert ist nie negativ und fällt monoton auf 0.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

# Methode heute nur linear; als Konstante benannt, damit das Datenmodell darauf verweisen kann.
METHOD_LINEAR = "linear"
FIRST_YEAR_FULL = "full"
FIRST_YEAR_PRORATA = "prorata"
FIRST_YEAR_MODES = (FIRST_YEAR_FULL, FIRST_YEAR_PRORATA)

MAX_USEFUL_LIFE_YEARS = 100


@dataclass(frozen=True)
class DepreciationPeriod:
    """Eine Jahresperiode des Abschreibungsplans (Beträge in Rappen, Ganzzahl)."""

    year: int
    # Soll dieser Periode (Abschreibungsaufwand); im Plan die zu buchende Jahresrate.
    depreciation_rappen: int
    # Buchwert am Anfang und am Ende der Periode (Ende der letzten Periode = 0).
    opening_rappen: int
    closing_rappen: int


def _round_half_up_div(numerator: int, denominator: int) -> int:
    """Kaufmännisch runden (halbe auf) bei ganzzahliger Division, nur für ``>= 0``.

    Keine Float-Arithmetik: ``(2*n + d) // (2*d)`` rundet ``n/d`` auf das nächste Ganze, bei genau
    ``0.5`` nach oben. Das ist die einzige Rundungsstelle der Abschreibung (dokumentiert)."""
    if numerator < 0 or denominator <= 0:
        raise ValueError("round_half_up_div erwartet numerator >= 0 und denominator > 0")
    return (2 * numerator + denominator) // (2 * denominator)


def annual_rappen(acquisition_value_rappen: int, useful_life_years: int) -> int:
    """Reguläre jährliche Abschreibung = Anschaffungswert / Nutzungsdauer (kaufmännisch gerundet)."""
    _validate(acquisition_value_rappen, useful_life_years)
    return _round_half_up_div(acquisition_value_rappen, useful_life_years)


def first_year_fraction_twelfths(acquisition_month: int) -> int:
    """Anteil des Anschaffungsjahres in Zwölfteln (pro rata temporis, Anschaffungsmonat zählt voll).

    Januar = 12/12, Dezember = 1/12. Rückgabe als Zähler über 12, damit die Rechnung ganzzahlig
    bleibt."""
    if not (1 <= acquisition_month <= 12):
        raise ValueError("acquisition_month muss zwischen 1 und 12 liegen")
    return 13 - acquisition_month


def _validate(acquisition_value_rappen: int, useful_life_years: int) -> None:
    if acquisition_value_rappen <= 0:
        raise ValueError("Anschaffungswert muss positiv sein")
    if not (1 <= useful_life_years <= MAX_USEFUL_LIFE_YEARS):
        raise ValueError(f"Nutzungsdauer muss zwischen 1 und {MAX_USEFUL_LIFE_YEARS} Jahren liegen")


def plan(
    acquisition_value_rappen: int,
    useful_life_years: int,
    acquisition_date: date,
    *,
    first_year_mode: str = FIRST_YEAR_FULL,
) -> list[DepreciationPeriod]:
    """Vollständiger linearer Abschreibungsplan (eine Periode je Kalenderjahr ab Anschaffungsjahr).

    Die Summe aller ``depreciation_rappen`` ist exakt ``acquisition_value_rappen``; der Buchwert der
    letzten Periode endet auf 0. Das letzte Jahr trägt den Rundungsrest (und bei anteiligem ersten
    Jahr den dort nicht abgeschriebenen Teil)."""
    _validate(acquisition_value_rappen, useful_life_years)
    if first_year_mode not in FIRST_YEAR_MODES:
        raise ValueError(f"Unbekannter Modus für das Anschaffungsjahr: {first_year_mode!r}")

    annual = _round_half_up_div(acquisition_value_rappen, useful_life_years)
    fraction_twelfths = first_year_fraction_twelfths(acquisition_date.month)
    prorata = first_year_mode == FIRST_YEAR_PRORATA and fraction_twelfths != 12
    # Anzahl Perioden: voll = Nutzungsdauer; anteilig = Nutzungsdauer + 1 (ausser Januar = voll).
    period_count = useful_life_years + (1 if prorata else 0)

    # Anteiliges erstes Jahr: Anteil der bereits gerundeten Jahresrate ``annual`` (bewusste
    # Doppelrundung an der einen dokumentierten Rundungsstelle; die Differenz landet im Schlussjahr,
    # die Gesamtsumme bleibt exakt der Anschaffungswert).
    first_amount = _round_half_up_div(annual * fraction_twelfths, 12) if prorata else annual

    periods: list[DepreciationPeriod] = []
    remaining = acquisition_value_rappen
    start_year = acquisition_date.year
    for index in range(period_count):
        if index == period_count - 1:
            amount = remaining  # letzte Periode: Rest, damit der Buchwert genau auf 0 fällt
        elif index == 0:
            amount = first_amount
        else:
            amount = annual
        # Nie mehr abschreiben als noch Buchwert da ist (robust auch bei winzigen Restwerten).
        amount = max(0, min(amount, remaining))
        opening = remaining
        remaining -= amount
        periods.append(
            DepreciationPeriod(
                year=start_year + index,
                depreciation_rappen=amount,
                opening_rappen=opening,
                closing_rappen=remaining,
            )
        )
    # Sicherheitsnetz: der Plan schreibt immer den vollen Wert ab (Invariante, nie still verletzen).
    if sum(period.depreciation_rappen for period in periods) != acquisition_value_rappen:
        raise AssertionError("Abschreibungsplan summiert nicht auf den Anschaffungswert")
    return periods


def scheduled_until(
    acquisition_value_rappen: int,
    useful_life_years: int,
    acquisition_date: date,
    *,
    first_year_mode: str,
    year: int,
) -> int:
    """Summe der planmässigen Abschreibung bis und mit ``year`` (Rappen). Für die Nachrechnung des
    Soll-Buchwerts zu einem Jahr unabhängig von den tatsächlichen Buchungen."""
    return sum(
        period.depreciation_rappen
        for period in plan(acquisition_value_rappen, useful_life_years, acquisition_date, first_year_mode=first_year_mode)
        if period.year <= year
    )
