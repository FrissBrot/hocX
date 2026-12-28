"""Feld-Heuristik für die Beleg-OCR (hocX 1.18, Paket 8).

Reine Funktionen auf dem bereits erkannten OCR-Text - KEIN Modell, KEINE externe KI, kein Zugriff
auf Datei, Netz oder Datenbank. Aus dem Text werden nur **Vorschläge** gezogen: Betrag (Rappen,
Ganzzahl), Datum (ISO) und Lieferant/Text. Die Heuristik ist bewusst konservativ: bei Unsicherheit
bleibt ein Feld leer (lieber nichts als falsch - der Nutzer prüft und hocX rechnet/bucht). Es wird
nie ein Wert erfunden; jeder Vorschlag steht wörtlich (bzw. als geparste Zahl/Datum) im Text.

Getrennt vom Sandbox-Teil (``finance_receipt_ocr.py``), damit die Heuristik ohne Tesseract testbar
ist (Golden-Tests ``tests/test_finance_receipt_extract.py``).
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from app.core.swiss_date import swiss_today

# Obergrenze gegen OCR-Rauschen: über 1 Mio CHF ist für einen Vereinsbeleg praktisch nie echt und
# meist eine falsch gelesene Zahl - dann lieber kein Vorschlag.
_MAX_AMOUNT_RAPPEN = 1_000_000_00

# Wörter, die einen Gesamtbetrag ankündigen (de/fr/it/en). "Zwischensumme/Subtotal" bewusst NICHT,
# damit nicht die Zwischensumme statt des Totals gewählt wird.
_TOTAL_HINTS = (
    "total", "totalbetrag", "gesamtbetrag", "rechnungsbetrag", "endbetrag", "betrag chf",
    "zu bezahlen", "zahlbetrag", "montant", "montant total", "totale", "importo", "amount due",
    "grand total", "zu zahlen",
)
# Bewusst KEINE Total-Wörter: "zwischensumme"/"subtotal" (nicht das Total) und "saldo"/"saldo vortrag"
# (ein Übertrag/Kontostand, nicht der Buchungsbetrag - sonst gewinnt der grössere Saldo).

# Betrag mit zwei Nachkommastellen ODER CH-Schreibweise "50.-"/"50.–". Tausender nur mit ' ’ ` bzw.
# schmalem/geschütztem Leerzeichen - NICHT mit normalem Leerzeichen: sonst würde eine OCR-Zeile wie
# "Menü 3 250.00" (Menge + Preis) fälschlich als 3'250.00 gelesen. Lookahead schliesst längere Zahlen aus.
_THOUSANDS = "'’`  "
_AMOUNT_RE = re.compile(
    rf"(?<![\d])(\d{{1,3}}(?:[{_THOUSANDS}]\d{{3}})+|\d+)[.,](\d{{2}}|[-–—])(?![\d])"
)
_DASH_CENTS = {"-", "–", "—"}

_MONTHS = {
    "jan": 1, "januar": 1, "janvier": 1, "gennaio": 1, "january": 1,
    "feb": 2, "februar": 2, "février": 2, "fevrier": 2, "febbraio": 2, "february": 2,
    "mar": 3, "märz": 3, "maerz": 3, "mars": 3, "marzo": 3, "march": 3,
    "apr": 4, "april": 4, "avril": 4, "aprile": 4,
    "mai": 5, "maggio": 5, "may": 5,
    "jun": 6, "juni": 6, "juin": 6, "giugno": 6, "june": 6,
    "jul": 7, "juli": 7, "juillet": 7, "luglio": 7, "july": 7,
    "aug": 8, "august": 8, "août": 8, "aout": 8, "agosto": 8,
    "sep": 9, "sept": 9, "september": 9, "septembre": 9, "settembre": 9,
    "okt": 10, "oktober": 10, "octobre": 10, "ottobre": 10, "october": 10, "oct": 10,
    "nov": 11, "november": 11, "novembre": 11,
    "dez": 12, "dezember": 12, "décembre": 12, "decembre": 12, "dicembre": 12, "december": 12, "dec": 12,
}

_DATE_NUMERIC_RE = re.compile(r"(?<![\d.])(\d{1,2})[.\-/](\d{1,2})[.\-/](\d{2,4})(?![\d])")
_DATE_ISO_RE = re.compile(r"(?<![\d-])(\d{4})-(\d{2})-(\d{2})(?![\d])")
_DATE_WORD_RE = re.compile(
    r"(?<![\d])(\d{1,2})\.?\s+([A-Za-zÄÖÜäöüéûîàè')\.]{3,12})\.?\s+(\d{4})"
)
_DATE_HINTS = ("datum", "date", "data", "rechnungsdatum", "belegdatum", "kaufdatum")

# Zeilen, die kein Lieferantenname sind (Belegart, nicht die Firma).
_VENDOR_STOPWORDS = (
    "quittung", "rechnung", "beleg", "kassenbon", "bon", "receipt", "facture", "quittance",
    "ricevuta", "fattura", "invoice", "kassenzettel", "coupon", "ticket", "mwst", "tva", "vat",
)
# Als ganze Wörter prüfen, damit ein Lieferant wie «Bongénie» (enthält «bon») nicht fälschlich
# ausgeschlossen wird.
_VENDOR_STOPWORD_RE = re.compile(r"\b(?:" + "|".join(_VENDOR_STOPWORDS) + r")\b")
_LETTER_RE = re.compile(r"[A-Za-zÄÖÜäöüàâéèêëîïôûùç]")


@dataclass(frozen=True)
class ReceiptSuggestion:
    """Vorbefüllungs-Vorschläge aus einem Beleg. Jedes Feld kann ``None`` sein (nichts erkannt)."""

    amount_rappen: int | None = None
    date: str | None = None  # ISO (YYYY-MM-DD)
    vendor: str | None = None


def _rappen_from_match(integer_part: str, decimals: str) -> int | None:
    digits = re.sub(r"[^\d]", "", integer_part)
    if not digits or len(digits) > 12:  # > 12 Stellen ist nie ein Betrag (und int() hat ein Stellenlimit)
        return None
    cents = 0 if decimals in _DASH_CENTS else int(decimals)
    rappen = int(digits) * 100 + cents
    if rappen <= 0 or rappen > _MAX_AMOUNT_RAPPEN:
        return None
    return rappen


def extract_amount_rappen(text: str) -> int | None:
    """Grösster Betrag in der Nähe eines Total-Worts; sonst der grösste Betrag überhaupt. Rappen als
    Ganzzahl (nie float-Arithmetik). Keine Treffer -> ``None``."""
    near_total: list[int] = []
    all_amounts: list[int] = []
    for line in text.splitlines():
        lowered = line.lower()
        is_total_line = any(hint in lowered for hint in _TOTAL_HINTS)
        for match in _AMOUNT_RE.finditer(line):
            rappen = _rappen_from_match(match.group(1), match.group(2))
            if rappen is None:
                continue
            all_amounts.append(rappen)
            if is_total_line:
                near_total.append(rappen)
    if near_total:
        return max(near_total)
    if all_amounts:
        return max(all_amounts)
    return None


def _valid_date(year: int, month: int, day: int, *, today: datetime.date) -> datetime.date | None:
    if year < 100:
        year += 2000
    if not (2000 <= year <= today.year + 1):
        return None
    try:
        value = datetime.date(year, month, day)
    except ValueError:
        return None
    # Belege liegen nicht weit in der Zukunft (Zeitzonen-Spielraum: ein Tag).
    if value > today + datetime.timedelta(days=1):
        return None
    return value


def _collect_dates(text: str, *, today: datetime.date) -> list[tuple[datetime.date, bool]]:
    found: list[tuple[datetime.date, bool]] = []
    for line in text.splitlines():
        lowered = line.lower()
        hinted = any(hint in lowered for hint in _DATE_HINTS)
        for match in _DATE_ISO_RE.finditer(line):
            value = _valid_date(int(match.group(1)), int(match.group(2)), int(match.group(3)), today=today)
            if value:
                found.append((value, hinted))
        for match in _DATE_NUMERIC_RE.finditer(line):
            value = _valid_date(int(match.group(3)), int(match.group(2)), int(match.group(1)), today=today)
            if value:
                found.append((value, hinted))
        for match in _DATE_WORD_RE.finditer(line):
            month = _MONTHS.get(match.group(2).lower().strip(" ."))
            if month is None:
                continue
            value = _valid_date(int(match.group(3)), month, int(match.group(1)), today=today)
            if value:
                found.append((value, hinted))
    return found


def extract_date(text: str, *, today: datetime.date | None = None) -> str | None:
    """CH-Datumsformate (dd.mm.yyyy, dd.mm.yy, yyyy-mm-dd, "12. Jan 2026"). Bevorzugt ein Datum neben
    einem Datums-Wort, sonst das jüngste plausible (nicht in der Zukunft). ISO-String oder ``None``."""
    today = today or swiss_today()
    dates = _collect_dates(text, today=today)
    if not dates:
        return None
    hinted = [value for value, is_hinted in dates if is_hinted]
    pool = hinted or [value for value, _ in dates]
    return max(pool).isoformat()


def extract_vendor(text: str) -> str | None:
    """Lieferant aus dem Kopf des Belegs: erste aussagekräftige Zeile (Buchstaben, keine Belegart,
    kein Betrag/Datum). Konservativ gekürzt; nichts Passendes -> ``None``."""
    for line in text.splitlines()[:8]:
        candidate = line.strip()
        if len(candidate) < 3 or len(_LETTER_RE.findall(candidate)) < 3:
            continue
        lowered = candidate.lower()
        if _VENDOR_STOPWORD_RE.search(lowered):
            continue
        if _AMOUNT_RE.search(candidate) or _DATE_NUMERIC_RE.search(candidate) or _DATE_ISO_RE.search(candidate):
            continue
        letters = len(_LETTER_RE.findall(candidate))
        if letters < len(candidate) / 2:  # überwiegend Zahlen/Zeichen -> kein Name
            continue
        return candidate[:120]
    return None


def extract_fields(text: str, *, today: datetime.date | None = None) -> ReceiptSuggestion:
    if not text or not text.strip():
        return ReceiptSuggestion()
    return ReceiptSuggestion(
        amount_rappen=extract_amount_rappen(text),
        date=extract_date(text, today=today),
        vendor=extract_vendor(text),
    )
