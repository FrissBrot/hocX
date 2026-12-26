"""CSV-/Excel-Kontoauszug mit Spaltenzuordnung (1.19 Finanz-Reste C4, Mockup Nr. 92).

Ausweg für Banken ohne camt-Datei. Gelesen wird über ``tabular_import`` (CSV im Prozess mit Zeilen-/Spalten-/Zellen-
grenzen, XLSX im Sandbox-Kindprozess; Datei nie gespeichert). Danach läuft derselbe Abgleich wie bei camt
(``bank_statement_service.import_parsed``).

Zuordnung (Zielfeld -> Spaltenkopf, je Geldkonto gemerkt in ``finance_account.bank_csv_map``): Buchungsdatum (Pflicht),
Valuta, Text, **Betrag** (eine Spalte mit Vorzeichen) **oder** Gutschrift + Belastung (zwei Spalten), Saldo, Referenz,
Gegenpartei, IBAN der Gegenpartei. Optionen: Datumsformat und Dezimalzeichen (erkannt, änderbar).

Beträge nur als Rappen-Ganzzahl über ``Decimal`` (nie float, Qualitätsregel Finanzen 1): Tausendertrenner (``'``,
``’``, Leerzeichen, der jeweils andere von ``.``/``,``), Währungskürzel, Vorzeichen vorne/hinten und Klammern werden
verstanden; mehr als zwei Nachkommastellen oder ein Wert über der Obergrenze sind ein Fehler der Zeile (nie gerundet).

Saldo-Kontrolle (wenn die Spalte zugeordnet ist): Anfangssaldo + Bewegungen = Endsaldo, in Datei-Reihenfolge auf- oder
absteigend erkannt. Doppelte Zeilen: die Zeilen-Kennung (``acct_svcr_ref`` = ``csv:`` + Hash aus Datum, Betrag, Text,
Referenz, Gegenpartei, Saldo und laufender Nummer gleicher Zeilen in der Datei) macht einen erneuten oder überlappenden
Import idempotent; zwei echte, gleiche Buchungen am selben Tag bleiben zwei Zeilen.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from app.services import tabular_import

FIELDS = ("booking_date", "value_date", "text", "amount", "credit", "debit", "balance", "reference",
          "counterparty", "counterparty_iban")
DATE_FORMATS = ("dd.mm.yyyy", "yyyy-mm-dd", "dd.mm.yy", "dd/mm/yyyy", "mm/dd/yyyy")
DECIMALS = (".", ",")
MAX_AMOUNT_RAPPEN = 10**13
PREVIEW_ROWS = 10

# Spaltenköpfe gängiger Schweizer Banken (de/fr/it/en), gefaltet (klein, ohne Akzente/Satzzeichen)
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "booking_date": ("buchungsdatum", "buchungstag", "datum", "date", "abschlussdatum", "date de comptabilisation",
                     "data di registrazione", "booking date", "transaction date", "data"),
    "value_date": ("valuta", "valutadatum", "value date", "date de valeur", "data valuta"),
    "text": ("buchungstext", "text", "beschreibung", "avisierungstext", "details", "description", "libelle", "texte",
             "testo", "descrizione", "mitteilung", "verwendungszweck"),
    "amount": ("betrag", "amount", "montant", "importo", "betrag chf"),
    "credit": ("gutschrift", "gutschrift chf", "credit", "haben", "eingang", "accredito", "einzahlung"),
    "debit": ("belastung", "lastschrift", "belastung chf", "debit", "soll", "ausgang", "addebito", "auszahlung"),
    "balance": ("saldo", "kontostand", "balance", "solde", "saldo chf"),
    "reference": ("referenz", "referenznummer", "qr referenz", "reference", "riferimento"),
    "counterparty": ("gegenpartei", "auftraggeber", "empfanger", "zahlungsempfanger", "name", "counterparty",
                     "beneficiaire", "beneficiario"),
    "counterparty_iban": ("iban", "iban gegenpartei", "konto gegenpartei", "counterparty iban"),
}
_DATE_RE = re.compile(r"^\s*(\d{1,4})[.\-/](\d{1,2})[.\-/](\d{1,4})")


class CsvStatementError(ValueError):
    """Erwartete Ablehnung (Route: 400 mit ``code``; Frontend ``finances.bank.csv.errors.<code>``)."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class CsvOptions:
    date_format: str
    decimal: str


@dataclass
class CsvRow:
    row_number: int
    booking_date: str | None = None
    value_date: str | None = None
    amount_rappen: int | None = None
    balance_rappen: int | None = None
    text: str = ""
    reference: str = ""
    counterparty: str = ""
    counterparty_iban: str = ""
    errors: list[str] = field(default_factory=list)


@dataclass
class CsvStatement:
    headers: list[str]
    column_map: dict[str, str]
    options: CsvOptions
    rows: list[CsvRow]
    samples: dict[str, str]
    balance_check: str  # ok | mismatch | unavailable
    opening_rappen: int | None = None
    closing_rappen: int | None = None

    @property
    def valid_rows(self) -> list[CsvRow]:
        return [row for row in self.rows if not row.errors]


def _fold(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    cleaned = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[^\w ]+", " ", cleaned).split())


def suggest_map(headers: list[str]) -> dict[str, str]:
    """Vorschlag Zielfeld -> Spalte über Synonyme (genau, sonst «beginnt mit»). Jede Spalte höchstens einmal."""
    folded = {header: _fold(header) for header in headers}
    used: set[str] = set()
    result: dict[str, str] = {}
    for target in FIELDS:
        for exact in (True, False):
            hit = next((h for h, f in folded.items() if h not in used and any(
                (f == s) if exact else (f.startswith(s + " ") or f.startswith(s)) for s in _SYNONYMS[target])), None)
            if hit:
                result[target] = hit
                used.add(hit)
                break
    if "amount" in result and ("credit" in result or "debit" in result):
        result.pop("credit", None)
        result.pop("debit", None)
    return result


def _header_index(grid: list[list[str]]) -> int:
    """Kopfzeile: erste Zeile, deren Zellen ein bekanntes Datumsfeld nennen; sonst die erste mit mindestens drei Werten
    (Bank-CSV haben oft Vorspann-Zeilen mit Kontoinfos)."""
    for index, row in enumerate(grid[: tabular_import.MAX_LEADING_EMPTY_ROWS + 30]):
        cells = {_fold(c) for c in row if c.strip()}
        if cells & set(_SYNONYMS["booking_date"]) and len(cells) >= 2:
            return index
    for index, row in enumerate(grid):
        if sum(1 for c in row if c.strip()) >= 3:
            return index
    return 0


def read_table(data: bytes, filename: str | None) -> tuple[list[str], list[list[str]], int]:
    """Datei lesen (tabular_import mit cp1252 als Rückfall für Excel-CSV) und die Kopfzeile nach dem Vorspann finden.
    Gibt Kopfzeile, Datenzeilen und die 1-basierte Zeilennummer der Kopfzeile zurück."""
    from app.core.csv_limits import CsvTooManyRows

    try:
        try:
            grid = tabular_import.parse_grid(data, filename)
        except tabular_import.TabularImportError as exc:
            if exc.code != "tabular_encoding":
                raise
            # «CSV» aus Excel/E-Banking unter Windows (cp1252): umkodieren, dann dieselben Grenzen
            grid = tabular_import.parse_grid(data.decode("cp1252", errors="strict").encode("utf-8"), filename)
    except UnicodeDecodeError as exc:
        raise CsvStatementError("tabular_encoding", "Die Datei ist weder UTF-8 noch Windows-1252.") from exc
    except CsvTooManyRows as exc:
        raise CsvStatementError("too_many_rows", "Der Auszug hat zu viele Zeilen.") from exc
    index = _header_index(grid)
    header_cells = grid[index]
    while header_cells and not header_cells[-1].strip():
        header_cells = header_cells[:-1]
    if not header_cells:
        raise CsvStatementError("header_missing", "Die Kopfzeile fehlt.")
    headers = tabular_import._unique_headers(header_cells)
    width = len(headers)
    body = [row[:width] for row in grid[index + 1:]]
    return headers, body, index + 1


def detect_options(values: list[str], amounts: list[str]) -> CsvOptions:
    """Datumsformat und Dezimalzeichen aus den Werten erkennen (änderbar in der Oberfläche)."""
    fmt = "dd.mm.yyyy"
    for value in values:
        match = _DATE_RE.match(value or "")
        if not match:
            continue
        a, b, c = match.groups()
        sep = value.strip()[len(a)]
        if len(a) == 4:
            fmt = "yyyy-mm-dd"
        elif sep == "/":
            fmt = "mm/dd/yyyy" if int(b) > 12 else "dd/mm/yyyy"
        else:
            fmt = "dd.mm.yy" if len(c) == 2 else "dd.mm.yyyy"
        break
    decimal = "."
    for value in amounts:
        text = (value or "").strip()
        if re.search(r",\d{1,2}\s*-?\)?$", text) and not re.search(r"\.\d{1,2}\s*-?\)?$", text):
            decimal = ","
            break
        if re.search(r"\.\d{1,2}\s*-?\)?$", text):
            break
    return CsvOptions(fmt, decimal)


def parse_date(value: str, fmt: str) -> date | None:
    match = _DATE_RE.match(value or "")
    if not match:
        return None
    a, b, c = (int(x) for x in match.groups())
    try:
        if fmt == "yyyy-mm-dd":
            return date(a, b, c)
        if fmt == "mm/dd/yyyy":
            return date(c if c > 99 else 2000 + c, a, b)
        year = c if c > 99 else 2000 + c
        if fmt in ("dd.mm.yyyy", "dd/mm/yyyy") and c <= 99:
            return None  # zweistellige Jahre nur mit dem Format «TT.MM.JJ»
        return date(year, b, a)
    except ValueError:
        return None


def parse_amount(value: str, decimal: str) -> int | None:
    """Betrag als Rappen-Ganzzahl oder None (leer). Wirft ``ValueError`` bei unlesbarem Wert oder > 2 Nachkommastellen."""
    text = (value or "").strip()
    if not text:
        return None
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1].strip()
    text = re.sub(r"(?i)\b(chf|eur|fr\.?|sfr\.?)\b", "", text).replace("€", "").strip()
    if text.endswith("-"):
        negative, text = not negative, text[:-1].strip()
    if text.startswith("+"):
        text = text[1:].strip()
    elif text.startswith(("-", "−")):
        negative, text = not negative, text[1:].strip()
    thousands = "," if decimal == "." else "."
    text = text.replace("'", "").replace("’", "").replace(" ", "").replace("\xa0", "").replace(" ", "").replace(thousands, "")
    if decimal == ",":
        text = text.replace(",", ".")
    if not re.fullmatch(r"\d+(\.\d{1,2})?", text):
        raise ValueError("amount_invalid")
    try:
        rappen = int((Decimal(text) * 100).to_integral_exact())
    except (InvalidOperation, ArithmeticError) as exc:
        raise ValueError("amount_invalid") from exc
    if rappen > MAX_AMOUNT_RAPPEN:
        raise ValueError("amount_too_large")
    return -rappen if negative else rappen


def _cell(row: list[str], headers: list[str], column: str | None) -> str:
    if not column or column not in headers:
        return ""
    index = headers.index(column)
    return (row[index] if index < len(row) else "").strip()


def _balance_check(rows: list[CsvRow]) -> tuple[str, int | None, int | None]:
    """Anfangssaldo + Bewegungen = Endsaldo, Datei-Reihenfolge aufsteigend (Saldo nach der Zeile) oder absteigend."""
    with_balance = [r for r in rows if r.balance_rappen is not None and r.amount_rappen is not None and not r.errors]
    if len(with_balance) < 1 or len(with_balance) != len([r for r in rows if not r.errors]):
        return "unavailable", None, None
    def consistent(ordered: list[CsvRow]) -> bool:
        return all(ordered[i].balance_rappen == ordered[i - 1].balance_rappen + ordered[i].amount_rappen for i in range(1, len(ordered)))
    for ordered in (with_balance, list(reversed(with_balance))):
        if consistent(ordered):
            opening = ordered[0].balance_rappen - ordered[0].amount_rappen
            return "ok", opening, ordered[-1].balance_rappen
    return "mismatch", None, None


def build(headers: list[str], body: list[list[str]], header_row: int, column_map: dict[str, str] | None,
          options: CsvOptions | None) -> CsvStatement:
    """Zeilen nach Zuordnung lesen. ``column_map`` None = Vorschlag; ``options`` None = erkannt."""
    mapping = {k: v for k, v in (column_map if column_map is not None else suggest_map(headers)).items()
               if k in FIELDS and v in headers}
    if options is None:
        options = detect_options(
            [_cell(r, headers, mapping.get("booking_date")) for r in body[:50]],
            [_cell(r, headers, mapping.get(k)) for r in body[:50] for k in ("amount", "credit", "debit")],
        )
    if options.date_format not in DATE_FORMATS or options.decimal not in DECIMALS:
        raise CsvStatementError("options_invalid", "Datumsformat oder Dezimalzeichen unbekannt.")
    rows: list[CsvRow] = []
    for offset, raw in enumerate(body):
        if not any(cell.strip() for cell in raw):
            continue
        row = CsvRow(row_number=header_row + 1 + offset)
        booked = _cell(raw, headers, mapping.get("booking_date"))
        parsed = parse_date(booked, options.date_format)
        if parsed is None:
            row.errors.append("date_invalid" if booked else "date_missing")
        else:
            row.booking_date = parsed.isoformat()
        value_raw = _cell(raw, headers, mapping.get("value_date"))
        if value_raw:
            value_parsed = parse_date(value_raw, options.date_format)
            if value_parsed is None:
                row.errors.append("value_date_invalid")
            else:
                row.value_date = value_parsed.isoformat()
        try:
            if "amount" in mapping:
                row.amount_rappen = parse_amount(_cell(raw, headers, mapping["amount"]), options.decimal)
            else:
                credit = parse_amount(_cell(raw, headers, mapping.get("credit")), options.decimal)
                debit = parse_amount(_cell(raw, headers, mapping.get("debit")), options.decimal)
                if credit is not None and debit is not None and credit and debit:
                    row.errors.append("amount_both")
                elif credit is not None or debit is not None:
                    row.amount_rappen = abs(credit or 0) - abs(debit or 0)
        except ValueError as exc:
            row.errors.append(str(exc))
        if row.amount_rappen is None and "amount_invalid" not in row.errors and "amount_too_large" not in row.errors:
            row.errors.append("amount_missing")
        elif row.amount_rappen == 0:
            row.errors.append("amount_zero")
        try:
            row.balance_rappen = parse_amount(_cell(raw, headers, mapping.get("balance")), options.decimal)
        except ValueError:
            row.errors.append("balance_invalid")
        row.text = _cell(raw, headers, mapping.get("text"))[:500]
        row.reference = re.sub(r"\s+", "", _cell(raw, headers, mapping.get("reference")))[:35]
        row.counterparty = _cell(raw, headers, mapping.get("counterparty"))[:140]
        row.counterparty_iban = re.sub(r"\s+", "", _cell(raw, headers, mapping.get("counterparty_iban"))).upper()[:34]
        rows.append(row)
    status, opening, closing = _balance_check(rows)
    samples = {}
    for header in headers:
        value = next((_cell(r, headers, header) for r in body if _cell(r, headers, header)), "")
        samples[header] = value[:80]
    return CsvStatement(headers=headers, column_map=mapping, options=options, rows=rows, samples=samples,
                        balance_check=status, opening_rappen=opening, closing_rappen=closing)


def require_complete(statement: CsvStatement) -> None:
    mapping = statement.column_map
    if "booking_date" not in mapping:
        raise CsvStatementError("booking_date_required", "Die Spalte Buchungsdatum fehlt.")
    if "amount" not in mapping and not ("credit" in mapping or "debit" in mapping):
        raise CsvStatementError("amount_required", "Die Spalte Betrag (oder Gutschrift/Belastung) fehlt.")
    if not statement.valid_rows:
        raise CsvStatementError("no_valid_rows", "Keine lesbare Zeile.")


def to_lines(statement: CsvStatement, currency: str) -> list[dict]:
    """Gültige Zeilen im Format der camt-Zeilen (``bank_statement_service.import_parsed``)."""
    seen: dict[str, int] = {}
    out: list[dict] = []
    for row in statement.valid_rows:
        base = "|".join([row.booking_date or "", row.value_date or "", str(row.amount_rappen), row.text[:200], row.reference,
                         row.counterparty[:60], row.counterparty_iban, "" if row.balance_rappen is None else str(row.balance_rappen)])
        occurrence = seen.get(base, 0) + 1
        seen[base] = occurrence
        digest = hashlib.sha256(f"{base}#{occurrence}".encode("utf-8")).hexdigest()[:48]
        out.append({
            "acct_svcr_ref": f"csv:{digest}",
            "booking_date": row.booking_date, "value_date": row.value_date or row.booking_date,
            "amount_rappen": row.amount_rappen, "currency": currency,
            "reference": row.reference or None, "remittance": row.text or None,
            "counterparty_name": row.counterparty or None, "counterparty_iban": row.counterparty_iban or None,
            "end_to_end_id": None,
        })
    return out
