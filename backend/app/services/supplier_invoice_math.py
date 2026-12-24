"""Rechenkern der Lieferantenrechnungen (Kreditoren, 1.19 GP6) - reine Funktionen ohne Datenbank.

Qualitätsregel Finanzen: Geld nur als Ganzzahl in Rappen, Rundung nur an den hier dokumentierten Stellen. Getrennt vom
Dienst, damit Eigenschafts- und Mutationstests den Kern ohne Datenbank prüfen (``tests/test_supplier_invoice_math.py``
mit einer zweiten, unabhängig geschriebenen Referenz).

Regeln (Konzept GP6):

* Eine Lieferantenrechnung wird **brutto** erfasst, wie sie auf dem Beleg bzw. im QR-Zahlteil steht: Summe der Zeilen =
  Rechnungsbetrag (Kontrollzeile im Formular). Es gibt keine Rundung des Zahlbetrags - bezahlt wird genau, was der
  Lieferant verlangt.
* **Vorsteuer** nur, wenn das Buch MWST-pflichtig ist: je Satz auf das Brutto-Total aller Zeilen dieses Satzes
  ``Steuer = Brutto × Satz / (100 % + Satz)``, kaufmännisch (Hälfte weg von null) auf den Rappen gerundet - EINE Stelle:
  :func:`vat_included_rappen`. Zeilen ohne Satz tragen keine Vorsteuer.
* Je Zeile wird die Vorsteuer ihres Satzes im Verhältnis der Brutto-Beträge verteilt (grösster Rest,
  ``invoice_math.allocate_rappen``); Netto der Zeile = Brutto − Vorsteuer-Anteil. Damit gilt exakt: Summe Netto + Summe
  Vorsteuer = Rechnungsbetrag (DB-Constraint je Zeile und für die Summen), je Satz Summe der Zeilen-Vorsteuer = Steuer des
  Satzes (Tageslauf ``supplier_invoice_integrity``).
* Hinweis (wie bei den Kundenrechnungen, MW3): wegen der Verteilung nach dem grössten Rest kann eine Teilzahlung auf einer
  einzelnen Zeile ausnahmsweise 1 Rp in Gegenrichtung buchen; die Summe stimmt immer, voll bezahlt ist alles exakt.
* Zahlungen im Kassenbuch werden **fortlaufend** aufgeteilt (wie die Kundenrechnungen seit 1.19 MW3): Sollwert für den
  beglichenen Betrag = ``invoice_math.settlement_at`` über das Netto je Zeile und die Vorsteuer; eine Zahlung bucht
  ``Sollwert(nachher) − bisher gebucht``. Voll bezahlt = genau Netto je Zeile und Vorsteuer der Rechnung.
"""

from __future__ import annotations

from collections.abc import Sequence

from app.services import invoice_math

AMOUNT_MAX_RAPPEN = 99_999_999_999
# Skonto höchstens 20 % (Plausibilitätsgrenze, übliche Sätze 1-3 %)
MAX_DISCOUNT_BP = 2_000


def vat_included_rappen(gross_rappen: int, rate_bp: int) -> int:
    """In einem Brutto-Betrag enthaltene Steuer = Brutto × Satz / (10 000 + Satz), kaufmännisch auf den Rappen.

    Satz in Basispunkten (8.1 % = 810). Exakt in Ganzzahlen: Zähler und Nenner ganzzahlig, gerundet mit
    ``(2·Zähler + Nenner) // (2·Nenner)`` (Hälfte weg von null). Beispiel: 108.10 bei 8.1 % -> 8.10;
    100.00 bei 8.1 % = 7.4930… -> 7.49; 0.00 -> 0."""
    if type(gross_rappen) is not int or type(rate_bp) is not int:
        raise TypeError("Betrag und Satz nur als Ganzzahl")
    if gross_rappen < 0:
        raise ValueError("Brutto-Betrag darf nicht negativ sein")
    if rate_bp < 0 or rate_bp > invoice_math.VAT_RATE_BP_MAX:
        raise ValueError("Steuersatz zwischen 0 und 100 %")
    numerator = gross_rappen * rate_bp
    denominator = 10_000 + rate_bp
    return (2 * numerator + denominator) // (2 * denominator)


def vat_tolerance_rappen(line_count: int) -> int:
    """Grösste zulässige Abweichung der «Vorsteuer laut Beleg» von der Berechnung je Satz (Entscheid 24.12.2026).

    Begründung: Lieferanten runden die Steuer oft je Zeile (je Zeile höchstens ½ Rp Unterschied) oder auf 5 Rappen
    (höchstens 2½ Rp). ``max(5 Rp, 1 Rp je Zeile des Satzes)`` deckt beides mit Reserve ab; eine grössere Abweichung ist
    praktisch immer ein Tippfehler oder ein anderer Satz und wird abgelehnt."""
    if type(line_count) is not int or line_count < 1:
        raise ValueError("Mindestens eine Zeile")
    return max(5, line_count)


def breakdown(lines: Sequence[tuple[int, int | None]], declared: dict[int, int] | None = None) -> dict:
    """Aufstellung aus ``(brutto_rappen, satz_bp | None)`` je Zeile (Reihenfolge der Zeilen).

    ``declared`` = «Vorsteuer laut Beleg» je Satz (Basispunkte -> Rappen, Entscheid 24.12.2026): ersetzt die berechnete
    Steuer dieses Satzes, wenn sie höchstens ``vat_tolerance_rappen`` davon abweicht (sonst ``ValueError``) und zwischen 0
    und dem Brutto des Satzes liegt. Ein Satz ohne Zeilen oder «ohne Satz» darf nicht vorkommen.

    Rückgabe::

        {"groups": [{"rate_bp", "gross_rappen", "net_rappen", "vat_rappen", "vat_computed_rappen"}],  # höchster Satz zuerst
         "lines": [{"net_rappen", "vat_rappen"}],                                                     # je Zeile
         "total_rappen", "net_rappen", "vat_rappen"}

    Invarianten: total = net + vat; je Zeile net + vat = brutto; je Satz Summe der Zeilen-Vorsteuer = Steuer des Satzes;
    Zeilen ohne Satz haben Vorsteuer 0."""
    if not lines:
        raise ValueError("Mindestens eine Zeile nötig")
    by_rate: dict[int | None, list[int]] = {}
    for index, (gross, rate) in enumerate(lines):
        if type(gross) is not int:
            raise TypeError("Zeilenbetrag nur als Ganzzahl in Rappen")
        if rate is not None and type(rate) is not int:
            raise TypeError("Steuersatz nur als Ganzzahl (Basispunkte)")
        if gross <= 0 or gross > AMOUNT_MAX_RAPPEN:
            raise ValueError("Zeilenbetrag muss positiv sein")
        by_rate.setdefault(rate, []).append(index)
    declared = dict(declared or {})
    for rate, amount in declared.items():
        if rate is None or rate not in by_rate:
            raise ValueError("Vorsteuer laut Beleg für einen Satz ohne Zeilen")
        if type(amount) is not int:
            raise TypeError("Vorsteuer nur als Ganzzahl in Rappen")
    line_vat = [0] * len(lines)
    groups = []
    for rate in sorted(by_rate, key=lambda r: (r is None, -(r or 0))):
        indexes = by_rate[rate]
        gross_sum = sum(lines[i][0] for i in indexes)
        computed = 0 if rate is None else vat_included_rappen(gross_sum, rate)
        tax = computed
        if rate in declared:
            tax = declared[rate]
            if tax < 0 or tax > gross_sum or abs(tax - computed) > vat_tolerance_rappen(len(indexes)):
                raise ValueError("Vorsteuer laut Beleg weicht zu stark ab")
        shares = invoice_math.allocate_rappen(tax, [lines[i][0] for i in indexes])
        for i, share in zip(indexes, shares):
            line_vat[i] = share
        groups.append({"rate_bp": rate, "gross_rappen": gross_sum, "net_rappen": gross_sum - tax, "vat_rappen": tax,
                       "vat_computed_rappen": computed})
    total = sum(gross for gross, _rate in lines)
    vat = sum(g["vat_rappen"] for g in groups)
    if total > AMOUNT_MAX_RAPPEN:
        raise ValueError("Rechnungsbetrag zu gross")
    return {
        "groups": groups,
        "lines": [{"net_rappen": gross - tax, "vat_rappen": tax} for (gross, _rate), tax in zip(lines, line_vat)],
        "total_rappen": total,
        "net_rappen": total - vat,
        "vat_rappen": vat,
    }


def discount_rappen(total_rappen: int, discount_bp: int) -> int:
    """Skonto = Rechnungsbetrag × Satz (Basispunkte), kaufmännisch auf den Rappen (Entscheid 24.12.2026)."""
    if type(total_rappen) is not int or type(discount_bp) is not int:
        raise TypeError("Betrag und Satz nur als Ganzzahl")
    if total_rappen < 0 or not 0 < discount_bp <= MAX_DISCOUNT_BP:
        raise ValueError("Skonto zwischen 0 und 20 %")
    return (2 * total_rappen * discount_bp + 10_000) // 20_000


def reduction_split(reduced_before: int, amount: int, net_by_line: Sequence[int], vat_rappen: int) -> tuple[list[int], int]:
    """Anteil einer Minderung (Skonto, Abschreibung) an Aufwand je Zeile und Vorsteuer, **kumuliert** über alle bisherigen
    Minderungen der Rechnung: ``Sollwert(bisher + Betrag) − Sollwert(bisher)`` mit derselben Formel wie die Zahlung. Voll
    gemindert = genau Netto je Zeile und Vorsteuer; Summe = ``amount``."""
    after_parts, after_vat = settlement_target(reduced_before + amount, net_by_line, vat_rappen)
    before_parts, before_vat = settlement_target(reduced_before, net_by_line, vat_rappen)
    return [a - b for a, b in zip(after_parts, before_parts)], after_vat - before_vat


def effective_cashbook_target(money_rappen: int, reduced_rappen: int, net_by_line: Sequence[int], vat_rappen: int) -> tuple[list[int], int]:
    """Kassenbuch mit Minderungen: Sollwert der Geldbuchungen für den bezahlten Geldbetrag ``money_rappen``, aufgeteilt
    im Verhältnis der um die Minderungen verringerten («wirksamen») Rechnung. Voll beglichen (Geld + Minderung = Total)
    = genau Netto je Zeile und Vorsteuer abzüglich des Minderungsanteils - dasselbe Ergebnis wie doppisch."""
    red_parts, red_vat = settlement_target(reduced_rappen, net_by_line, vat_rappen)
    eff_nets = [n - r for n, r in zip(net_by_line, red_parts)]
    eff_vat = vat_rappen - red_vat
    if any(n < 0 for n in eff_nets) or eff_vat < 0:
        raise ValueError("Minderung grösser als die Rechnung")
    return settlement_target(money_rappen, eff_nets, eff_vat)


def status_for(total_rappen: int, paid_rappen: int) -> str:
    """Zahlungsstand einer erfassten Rechnung: ``open`` (nichts bezahlt), ``partially_paid``, ``paid`` (voll)."""
    if type(total_rappen) is not int or type(paid_rappen) is not int:
        raise TypeError("Beträge nur als Ganzzahl in Rappen")
    if paid_rappen < 0 or paid_rappen > total_rappen:
        raise ValueError("Bezahlter Betrag zwischen 0 und Rechnungsbetrag")
    if paid_rappen == 0:
        return "open"
    if paid_rappen == total_rappen:
        return "paid"
    return "partially_paid"


def settlement_target(settled_rappen: int, net_by_line: Sequence[int], vat_rappen: int) -> tuple[list[int], int]:
    """Sollwert der fortlaufenden Kassenbuch-Aufteilung für einen beglichenen Betrag: ``(Aufwand je Zeile, Vorsteuer)``,
    Summe = ``settled_rappen``. Beim vollen Rechnungsbetrag genau Netto je Zeile und Vorsteuer der Rechnung (über
    ``invoice_math.settlement_at`` ohne Rundungsanteil - dieselbe geprüfte Formel wie bei den Kundenrechnungen)."""
    parts, tax, rounding = invoice_math.settlement_at(settled_rappen, list(net_by_line), vat_rappen, 0)
    assert rounding == 0
    return parts, tax


def due_bucket(due_date, today) -> str:
    """Fälligkeits-Gruppe für die Kacheln: ``overdue`` (vor heute), ``this_week`` (heute bis +6 Tage), ``later``."""
    delta = (due_date - today).days
    if delta < 0:
        return "overdue"
    if delta <= 6:
        return "this_week"
    return "later"
