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


# --- Mehrwertsteuer (1.19 MW) ------------------------------------------------------------------
#
# Einfacher MWST-Ausweis (Entscheid Nutzer 22.12.2026): Preise exklusive MWST (netto); die Steuer wird
# je Satz auf das Netto-Total aller Positionen dieses Satzes gerechnet (nicht je Position) und erst dann
# gerundet. Satz in Basispunkten (1/100 Prozent, 8.1 % = 810), damit nie Fliesskomma rechnet.
#
# Rundung - EINE zentrale Stelle: ``vat_amount_rappen``. Schritt je Buch (``finance_book.vat_rounding_rappen``):
# 1 = kaufmännisch auf den Rappen (Standard), 5 = kaufmännisch auf 5 Rappen. Beides ist laut ESTV zulässig
# («Rundung nach den kaufmännischen Regeln»; einzelne Posten auf Rappen- oder 5-Rappen-Beträge), solange stets
# gleich gerundet wird. Der Zahlbetrag (QR) einer MWST-Rechnung = Netto + Steuer, danach kaufmännisch auf 5 Rappen
# gerundet (Entscheid 23.12.2026, ``payable_rounding_rappen``; die Differenz steht als eigene Zeile auf der Rechnung und
# geht auf das Konto «Rundungsdifferenzen»). Siehe docs-site finanzen.md «Mehrwertsteuer».

VAT_ROUNDING_STEPS = (1, 5)
DEFAULT_VAT_ROUNDING_RAPPEN = 1
VAT_RATE_BP_MAX = 10_000  # 100 %


def vat_amount_rappen(net_rappen: int, rate_bp: int, step_rappen: int = DEFAULT_VAT_ROUNDING_RAPPEN) -> int:
    """Steuerbetrag in Rappen = Netto × Satz, kaufmännisch (0.5 weg von null) auf ``step_rappen`` gerundet.

    Rechnet exakt in Ganzzahlen: Netto × Basispunkte ergibt 1/10 000 Rappen; geteilt durch 10 000 × Schritt
    und kaufmännisch gerundet, dann × Schritt. Beispiel: 49.90 × 2.6 % = 1.2974 -> 1.30 (Schritt 1) bzw. 1.30
    (Schritt 5); 100.00 × 8.1 % = 8.10; 12.34 × 8.1 % = 0.99954 -> 1.00 (Schritt 1) bzw. 1.00 (Schritt 5)."""
    if type(net_rappen) is not int or type(rate_bp) is not int or type(step_rappen) is not int:
        raise TypeError("Netto, Satz und Rundungsschritt nur als Ganzzahl")
    if step_rappen not in VAT_ROUNDING_STEPS:
        raise ValueError("Rundungsschritt ist 1 oder 5 Rappen")
    if rate_bp < 0 or rate_bp > VAT_RATE_BP_MAX:
        raise ValueError("Steuersatz zwischen 0 und 100 %")
    exact = net_rappen * rate_bp  # in 1/10 000 Rappen
    unit = 10_000 * step_rappen
    magnitude = abs(exact)
    steps = (2 * magnitude + unit) // (2 * unit)  # kaufmännisch: Hälfte weg von null
    return (steps * step_rappen) if exact >= 0 else -(steps * step_rappen)


def vat_breakdown(lines: Sequence[tuple[int, int | None]], step_rappen: int = DEFAULT_VAT_ROUNDING_RAPPEN) -> dict:
    """MWST-Aufstellung einer Rechnung aus ``(netto_rappen, satz_bp | None)`` je Position.

    Gruppiert nach Satz (``None`` = Position ohne MWST, z. B. von der Steuer ausgenommen); Steuer je Satz auf
    das Netto-Total des Satzes (``vat_amount_rappen``). Reihenfolge: höchster Satz zuerst, «ohne MWST» zuletzt.
    Rückgabe ``{"groups": [{"rate_bp", "net_rappen", "vat_rappen"}], "net_rappen", "vat_rappen", "total_rappen"}``
    - Netto-Summe = Summe der Positionen, Total = Netto + Steuer (Invariante, auch als DB-Constraint)."""
    nets: dict[int | None, int] = {}
    for net, rate in lines:
        if type(net) is not int:
            raise TypeError("Positionsbetrag nur als Ganzzahl in Rappen")
        if rate is not None and type(rate) is not int:
            raise TypeError("Steuersatz nur als Ganzzahl (Basispunkte)")
        nets[rate] = nets.get(rate, 0) + net
    groups = []
    for rate in sorted(nets, key=lambda r: (r is None, -(r or 0))):
        net = nets[rate]
        if net < 0:
            raise ValueError("Netto je Steuersatz darf nicht negativ sein")
        tax = 0 if rate is None else vat_amount_rappen(net, rate, step_rappen)
        groups.append({"rate_bp": rate, "net_rappen": net, "vat_rappen": tax})
    net_total = sum(g["net_rappen"] for g in groups)
    vat_total = sum(g["vat_rappen"] for g in groups)
    return {"groups": groups, "net_rappen": net_total, "vat_rappen": vat_total, "total_rappen": net_total + vat_total}


PAYABLE_ROUNDING_STEP = 5


def payable_rounding_rappen(gross_rappen: int) -> int:
    """Rundungsdifferenz des Zahlbetrags (Netto + Steuer) auf 5 Rappen, kaufmännisch: Rest 1/2 ab-, 3/4 aufrunden
    (eine Hälfte kann bei ganzen Rappen nicht vorkommen). Ergebnis −2…+2; Zahlbetrag = ``gross + Ergebnis``."""
    if type(gross_rappen) is not int:
        raise TypeError("Betrag nur als Ganzzahl in Rappen")
    if gross_rappen < 0:
        raise ValueError("Betrag darf nicht negativ sein")
    rest = gross_rappen % PAYABLE_ROUNDING_STEP
    return -rest if rest <= 2 else PAYABLE_ROUNDING_STEP - rest


def _vat_share_rappen(settled_rappen: int, gross_rappen: int, vat_rappen: int) -> int:
    """Anteil eines kumulierten Betrags: round(settled × Teil / Total), kaufmännisch (Hälfte weg von null). Monoton in
    ``settled``, 0 bei 0 und genau ``vat_rappen`` beim vollen Betrag. ``vat_rappen`` darf negativ sein (Abrundung des
    Zahlbetrags); dann spiegelbildlich."""
    if settled_rappen < 0 or settled_rappen > gross_rappen:
        raise ValueError("Beglichener Betrag zwischen 0 und Total")
    if gross_rappen == 0:
        return 0
    magnitude = (2 * settled_rappen * abs(vat_rappen) + gross_rappen) // (2 * gross_rappen)
    return magnitude if vat_rappen >= 0 else -magnitude


def _split_at(
    settled_rappen: int, net_by_account: Sequence[int], vat_rappen: int, rounding_rappen: int = 0
) -> tuple[list[int], int, int]:
    if vat_rappen < 0:
        raise ValueError("Steuer nicht negativ")
    total = sum(net_by_account) + vat_rappen + rounding_rappen
    tax = _vat_share_rappen(settled_rappen, total, vat_rappen)
    rnd = _vat_share_rappen(settled_rappen, total, rounding_rappen)
    return allocate_rappen(settled_rappen - tax - rnd, list(net_by_account)), tax, rnd


def settlement_at(
    settled_rappen: int, net_by_account: Sequence[int], vat_rappen: int, rounding_rappen: int
) -> tuple[list[int], int, int]:
    """Sollwert der fortlaufenden Aufteilung (1.19 MW3) für einen beglichenen Gesamtbetrag ``settled_rappen``:
    ``(Ertrag je Konto, Steuer, Rundung)`` mit Summe = ``settled_rappen``. Steuer = round(beglichen × Steuer / Total),
    Rundung = round(beglichen × Rundung / Total) (kaufmännisch), der Rest über ``allocate_rappen``. Beim vollen Total
    genau Netto je Konto, Steuer und Rundung der Rechnung. Eine Zahlung bucht ``Sollwert(nachher) − bisher gebucht``;
    so gleichen spätere Zahlungen jede Abweichung (z. B. nach einem Rückgängig) aus."""
    for value in (settled_rappen, vat_rappen, rounding_rappen):
        if type(value) is not int:
            raise TypeError("Beträge nur als Ganzzahl in Rappen")
    return _split_at(settled_rappen, net_by_account, vat_rappen, rounding_rappen)


def split_with_vat(
    amount_rappen: int, net_by_account: Sequence[int], vat_rappen: int, *, settled_before_rappen: int = 0
) -> tuple[list[int], int]:
    """Teilt einen Betrag (Zahlung im Kassenbuch, Gutschrift, Storno) im Verhältnis der Rechnung auf die
    Ertragskonten (netto) und das Steuerkonto auf - **kumuliert**: der Anteil ist ``Aufteilung(bisher + Betrag) −
    Aufteilung(bisher)``. So summieren sich Teilbeträge nie zu Rundungsfehlern: nach dem vollen Betrag sind
    Steuer und Ertrag genau die Ausstellungs-Beträge, die gebuchte Steuer liegt jederzeit innerhalb eines halben
    Rappens am exakten Verhältnis und übersteigt die Rechnungssteuer nie. Steuer zuerst (kaufmännisch), der Rest
    über ``allocate_rappen`` (grösster Rest) auf die Ertragskonten. Summe = ``amount_rappen`` exakt."""
    parts, tax, _rnd = split_settlement(
        amount_rappen, net_by_account, vat_rappen, 0, settled_before_rappen=settled_before_rappen
    )
    return parts, tax


def split_settlement(
    amount_rappen: int, net_by_account: Sequence[int], vat_rappen: int, rounding_rappen: int, *,
    settled_before_rappen: int = 0,
) -> tuple[list[int], int, int]:
    """Wie ``split_with_vat``, zusätzlich mit der Rundungsdifferenz des Zahlbetrags (1.19 MW2, −2…+2): Total =
    Netto + Steuer + Rundung. Kumuliert: Steuer = round(beglichen × Steuer / Total), Rundung = round(beglichen ×
    Rundung / Total), der Rest über die Ertragskonten (grösster Rest). Rückgabe ``(Ertrag je Konto, Steuer, Rundung)``,
    Summe = ``amount_rappen`` exakt; voll beglichen = genau Netto je Konto, Steuer und Rundung der Rechnung."""
    for value in (amount_rappen, vat_rappen, rounding_rappen, settled_before_rappen):
        if type(value) is not int:
            raise TypeError("Beträge nur als Ganzzahl in Rappen")
    before_parts, before_tax, before_rnd = _split_at(settled_before_rappen, net_by_account, vat_rappen, rounding_rappen)
    after_parts, after_tax, after_rnd = _split_at(
        settled_before_rappen + amount_rappen, net_by_account, vat_rappen, rounding_rappen
    )
    return [a - b for a, b in zip(after_parts, before_parts)], after_tax - before_tax, after_rnd - before_rnd


def _credit_by_rate_at(settled_rappen: int, groups: Sequence[dict], rounding_rappen: int) -> list[tuple[int, int]]:
    nets = [int(g["net_rappen"]) for g in groups]
    vats = [int(g["vat_rappen"]) for g in groups]
    vat_total = sum(vats)
    total = sum(nets) + vat_total + rounding_rappen
    tax = _vat_share_rappen(settled_rappen, total, vat_total)
    rnd = _vat_share_rappen(settled_rappen, total, rounding_rappen)
    net_parts = allocate_rappen(settled_rappen - tax - rnd, nets)
    vat_parts = allocate_rappen(tax, vats)
    return list(zip(net_parts, vat_parts))


def split_credit_by_rate(
    amount_rappen: int, groups: Sequence[dict], rounding_rappen: int, *, credited_before_rappen: int = 0
) -> tuple[list[dict], int]:
    """Aufteilung einer Gutschrift auf die Sätze der Rechnung (für die MWST-Auswertung), kumuliert wie
    ``split_settlement``: Steuer und Rundung gesamt identisch mit der Buchung (gleiche Formel), Netto je Satz und
    Steuer je Satz über ``allocate_rappen``. Voll gutgeschrieben = genau die Aufstellung der Rechnung.
    Rückgabe ``([{rate_bp, net_rappen, vat_rappen}] in Reihenfolge der Aufstellung, Rundungsanteil)``;
    Summe aller Netto + Steuer + Rundungsanteil = ``amount_rappen``."""
    for value in (amount_rappen, rounding_rappen, credited_before_rappen):
        if type(value) is not int:
            raise TypeError("Beträge nur als Ganzzahl in Rappen")
    if not groups:
        raise ValueError("Aufstellung leer")
    vat_total = sum(int(g["vat_rappen"]) for g in groups)
    total = sum(int(g["net_rappen"]) for g in groups) + vat_total + rounding_rappen
    before = _credit_by_rate_at(credited_before_rappen, groups, rounding_rappen)
    after = _credit_by_rate_at(credited_before_rappen + amount_rappen, groups, rounding_rappen)
    rnd_before = _vat_share_rappen(credited_before_rappen, total, rounding_rappen)
    rnd_after = _vat_share_rappen(credited_before_rappen + amount_rappen, total, rounding_rappen)
    out = [
        {"rate_bp": g["rate_bp"], "net_rappen": a[0] - b[0], "vat_rappen": a[1] - b[1]}
        for g, a, b in zip(groups, after, before)
    ]
    return out, rnd_after - rnd_before


_UID_WEIGHTS = (5, 4, 3, 2, 7, 6, 5, 4)


def uid_check_digit_ok(digits: str) -> bool:
    """Prüfziffer der Unternehmens-Identifikationsnummer (UID, eCH-0097, Modulo 11) über 9 Ziffern."""
    if len(digits) != 9 or not digits.isdigit():
        return False
    total = sum(int(d) * w for d, w in zip(digits[:8], _UID_WEIGHTS))
    check = 11 - (total % 11)
    if check == 11:
        check = 0
    if check == 10:
        return False
    return check == int(digits[8])


# --- Mahngebühren (1.19 M2) --------------------------------------------------------------------------------------
#
# Entscheid Nutzer 26.12.2026: optionale feste Gebühr je Mahnstufe (Standard aus, keine MWST) als Nachtrag auf die
# Rechnung. Eine Zahlung tilgt nach OR 85 Abs. 1 zuerst die offenen Kosten (Gebühren), erst dann die Rechnung. Die Aufteilung
# geschieht einmal beim Buchen und steht danach fest auf der Zahlung (``invoice_payment.fee_rappen``); eine Rückbuchung ist
# ihr Spiegelbild. Offener Betrag der Rechnung = Rechnung offen + Gebühren offen.

FEE_MAX_RAPPEN = 100_000  # höchstens CHF 1000.00 je Stufe (Schutz vor Tippfehlern)


def allocate_payment(amount_rappen: int, fees_open_rappen: int, principal_open_rappen: int) -> tuple[int, int]:
    """Teilt einen Zahlbetrag nach OR 85 auf: ``(Gebührenanteil, Rechnungsanteil)``, Gebühren zuerst. Der Betrag darf den
    gesamten offenen Betrag (Gebühren + Rechnung) nicht übersteigen; Summe der Anteile = ``amount_rappen`` exakt.
    Beispiel: offen 50.00 + Gebühr 10.00, Zahlung 30.00 -> (10.00, 20.00)."""
    for value in (amount_rappen, fees_open_rappen, principal_open_rappen):
        if type(value) is not int:
            raise TypeError("Beträge nur als Ganzzahl in Rappen")
    if amount_rappen <= 0:
        raise ValueError("Zahlbetrag muss positiv sein")
    if fees_open_rappen < 0 or principal_open_rappen < 0:
        raise ValueError("Offene Beträge dürfen nicht negativ sein")
    if amount_rappen > fees_open_rappen + principal_open_rappen:
        raise ValueError("Zahlbetrag grösser als der offene Betrag")
    fee_part = min(amount_rappen, fees_open_rappen)
    return fee_part, amount_rappen - fee_part


def stage_fee_rappen(fees_by_stage: Sequence[int] | None, level: int) -> int:
    """Gebühr der Mahnstufe ``level`` (1-3) aus der Liste des Buchs; fehlender Eintrag = 0 (keine Gebühr)."""
    if type(level) is not int or level < 1:
        raise ValueError("Stufe ab 1")
    fees = list(fees_by_stage or [])
    if level > len(fees):
        return 0
    fee = fees[level - 1]
    if type(fee) is not int or fee < 0 or fee > FEE_MAX_RAPPEN:
        raise ValueError("Gebühr zwischen 0 und CHF 1000")
    if fee % 5:
        raise ValueError("Gebühr in 5 Rappen")  # sonst verlöre der Zahlbetrag (QR) seine 5-Rappen-Rundung
    return fee
