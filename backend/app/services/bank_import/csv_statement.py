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

import calendar
import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

from app import year_guess
from app.core.swiss_date import swiss_today
from app.services import tabular_import
from app.services.event_free_parse import WEEKDAYS

FIELDS = ("booking_date", "value_date", "text", "amount", "credit", "debit", "balance", "reference",
          "counterparty", "counterparty_iban")
DATE_FORMATS = ("dd.mm.yyyy", "yyyy-mm-dd", "dd.mm.yy", "dd/mm/yyyy", "mm/dd/yyyy")
DECIMALS = (".", ",")
MAX_AMOUNT_RAPPEN = 10**13
PREVIEW_ROWS = 10
MAX_ERROR_ROWS = 200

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
# Datum am Anfang der Zelle, danach höchstens eine Uhrzeit (manche Exporte hängen «00:00:00» an)
_DATE_RE = re.compile(r"^\s*([0-9]{1,4})([.\-/])([0-9]{1,2})[.\-/]([0-9]{1,4})(?:[ T][0-9:.]*)?\s*$")
_CURRENCY_RE = re.compile(r"(?i)^(?:chf|eur|sfr\.?|fr\.|€)\s*|\s*(?:chf|eur|sfr\.?|fr\.|€)$")
_GROUP_CHARS = {".": "',’ \u00a0\u202f", ",": "'.’ \u00a0\u202f"}
MIN_YEAR, MAX_YEAR = 1990, 2100
# Datum ohne Jahr («3.1.», «Sa 3.1.», «Sa, 03.01»): Tag vor Monat, optional ein Wochentag davor
_DAY_MONTH_RE = re.compile(r"^\s*(?:(?P<wd>[^\W\d_]{2,12})\.?,?\s*)?(?P<d>[0-9]{1,2})[./](?P<m>[0-9]{1,2})\.?\s*$")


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
    balance_check: str  # ok | mismatch | incomplete | unavailable
    opening_rappen: int | None = None
    closing_rappen: int | None = None
    # Zeilen mit Datum ohne Jahr, deren Wochentag kein Jahr eindeutig ergibt (Vorschau fragt nach dem Jahr)
    undated_rows: int = 0
    undated_options: tuple[int, ...] = ()

    @property
    def valid_rows(self) -> list[CsvRow]:
        return [row for row in self.rows if not row.errors]


def _fold(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    cleaned = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[^\w ]+", " ", cleaned).split())


def suggest_map(headers: list[str]) -> dict[str, str]:
    """Vorschlag Zielfeld -> Spalte über Synonyme (ganzes Wort: genau oder «Synonym + Leerzeichen …»). Eine Spalte, die
    Gutschrift und Belastung zugleich nennt («Credit/Debit Amount»), ist der Betrag mit Vorzeichen. Gutschrift und
    Belastung nur zusammen (eine allein liesse Belastungen als Gutschriften erscheinen)."""
    folded = {header: _fold(header) for header in headers}

    def words(text: str) -> set[str]:
        return set(text.split())

    credit_words = {w for syn in _SYNONYMS["credit"] for w in syn.split() if w not in ("chf", "in")}
    debit_words = {w for syn in _SYNONYMS["debit"] for w in syn.split() if w not in ("chf", "in")}
    used: set[str] = set()
    result: dict[str, str] = {}
    combined = next((h for h, f in folded.items() if words(f) & credit_words and words(f) & debit_words), None)
    if combined:
        result["amount"] = combined
        used.add(combined)
    for target in FIELDS:
        if target in result:
            continue
        if target == "amount":
            # Nur ein genau benannter Betrag gewinnt gegen ein Paar Gutschrift/Belastung («Betrag Fremdwährung» nicht)
            hit = next((h for h, f in folded.items() if h not in used and f in _SYNONYMS["amount"]), None)
            if hit:
                result["amount"] = hit
                used.add(hit)
            continue
        for exact in (True, False):
            hit = next((h for h, f in folded.items() if h not in used and any(
                (f == syn) if exact else f.startswith(syn + " ") for syn in _SYNONYMS[target])), None)
            if hit:
                result[target] = hit
                used.add(hit)
                break
    if "amount" in result or not ("credit" in result and "debit" in result):
        result.pop("credit", None)
        result.pop("debit", None)
    if "amount" not in result and "credit" not in result:
        # Kein Paar: ein Betrag mit Präfix («Betrag CHF») ist besser als nichts
        hit = next((h for h, f in folded.items() if h not in used and any(f.startswith(s + " ") for s in _SYNONYMS["amount"])), None)
        if hit:
            result["amount"] = hit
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
    """Datumsformat und Dezimalzeichen aus ALLEN Werten erkennen (änderbar in der Oberfläche). Bei «/» entscheidet ein
    Wert über 12 im ersten (Tag) bzw. zweiten Teil (Monat); bleibt es offen, gilt TT/MM (Schweiz) - die Vorschau zeigt
    das Datum, die Person kann umstellen."""
    fmt = "dd.mm.yyyy"
    slash_first_gt12 = slash_second_gt12 = False
    seen = False
    for value in values:
        match = _DATE_RE.match(value or "")
        if not match:
            continue
        a, sep, b, c = match.groups()
        if not seen:
            seen = True
            if len(a) == 4:
                fmt = "yyyy-mm-dd"
            elif sep == "/":
                fmt = "dd/mm/yyyy"
            else:
                fmt = "dd.mm.yy" if len(c) == 2 else "dd.mm.yyyy"
        if sep == "/" and len(a) != 4:
            slash_first_gt12 |= int(a) > 12
            slash_second_gt12 |= int(b) > 12
    if fmt == "dd/mm/yyyy" and slash_second_gt12 and not slash_first_gt12:
        fmt = "mm/dd/yyyy"
    comma = point = 0
    for value in amounts:
        text = (value or "").strip().rstrip("-−)").strip()
        if re.search(r",[0-9]{1,2}$", text):
            comma += 1
        elif re.search(r"\.[0-9]{1,2}$", text):
            point += 1
    return CsvOptions(fmt, "," if comma > point else ".")


def parse_date(value: str, fmt: str, *, min_year: int = MIN_YEAR) -> date | None:
    match = _DATE_RE.match(value or "")
    if not match:
        return None
    a, sep, b, c = match.groups()
    x, y, z = int(a), int(b), int(c)
    try:
        if fmt == "yyyy-mm-dd":
            if len(a) != 4:
                return None
            result = date(x, y, z)
        elif fmt == "mm/dd/yyyy":
            if len(c) != 4:
                return None
            result = date(z, x, y)
        elif fmt == "dd.mm.yy":
            if len(c) != 2:
                return None
            result = date(2000 + z, y, x)
        else:  # dd.mm.yyyy, dd/mm/yyyy
            if len(c) != 4:
                return None  # zweistellige Jahre nur mit dem Format «TT.MM.JJ»
            result = date(z, y, x)
    except ValueError:
        return None
    return result if min_year <= result.year <= MAX_YEAR else None


@dataclass(frozen=True)
class DayMonth:
    """Datum ohne Jahr aus einer Zelle; ``weekdays`` = genannter Wochentag (0 = Montag), «di»/«do» sind mehrdeutig."""

    day: int
    month: int
    weekdays: frozenset[int] = frozenset()


def parse_day_month(value: str, fmt: str) -> DayMonth | None:
    """«3.1.», «Sa 3.1.», «Sa, 03.01» oder «3/1» als Tag und Monat (Entscheid 30.12.2026: Daten ohne Jahr werden
    angenommen, das Jahr kommt aus ``resolve_day_month``). Nie bei Monat-vor-Tag (``mm/dd/yyyy``); ein Wort davor, das
    kein Wochentag ist, macht die Zelle unlesbar. 29.2. ist möglich (Schaltjahr), 30.2. nie."""
    if fmt == "mm/dd/yyyy":
        return None
    match = _DAY_MONTH_RE.match(value or "")
    if not match:
        return None
    weekdays: frozenset[int] = frozenset()
    if match.group("wd"):
        word = "".join(ch for ch in unicodedata.normalize("NFKD", match.group("wd").casefold()) if not unicodedata.combining(ch))
        found = WEEKDAYS.get(word)
        if found is None:
            return None
        weekdays = found
    day, month = int(match.group("d")), int(match.group("m"))
    if not 1 <= month <= 12 or not 1 <= day <= (29 if month == 2 else calendar.monthrange(2001, month)[1]):
        return None
    return DayMonth(day, month, weekdays)


def resolve_day_month(value: DayMonth, *, reference: date, window: tuple[date, date] | None) -> tuple[date | None, str]:
    """Jahr für ein Datum ohne Jahr nach der gemeinsamen Regel (``app.year_guess``): passt der Wochentag eindeutig zu
    einem nahen Jahr, gilt dieses (``weekday``); sonst das von der Person gewählte Jahr bzw. Geschäftsjahr ``window``
    (``chosen``). Ohne Wahl ``missing`` (Vorschau fragt), gibt es den Tag im gewählten Zeitraum nicht (29.2.)
    ``invalid``. Nie still ein Jahr raten."""
    guess = year_guess.guess_year(value.day, value.month, reference=reference, weekdays=value.weekdays)
    if guess.year is not None:
        return date(guess.year, value.month, value.day), "weekday"
    if window is None:
        return None, "missing"
    start, end = window
    for year in range(start.year, end.year + 1):
        try:
            candidate = date(year, value.month, value.day)
        except ValueError:
            continue
        if start <= candidate <= end:
            return candidate, "chosen"
    return None, "invalid"


def parse_amount(value: str, decimal: str) -> int | None:
    """Betrag als Rappen-Ganzzahl oder None (leer). Streng (Qualitätsregel Finanzen: lieber Fehler als falscher Betrag):
    nur ASCII-Ziffern; Tausendertrenner nur in gültigen Dreiergruppen (``'``, ``’``, Leerzeichen und der jeweils andere
    von ``.``/``,``); höchstens zwei Nachkommastellen; genau ein Vorzeichen (vorne, hinten oder Klammern); Währung
    vorne/hinten. Wirft ``ValueError`` (Code als Text) bei allem anderen."""
    text = (value or "").strip()
    if not text:
        return None
    signs = 0
    if text.startswith("(") and text.endswith(")"):
        signs, text = signs + 1, text[1:-1].strip()
    text = _CURRENCY_RE.sub("", text).strip()
    if not text:
        raise ValueError("amount_invalid")  # nur Währung oder leere Klammern
    plus = False
    if text[0] in "+-−":
        plus = text[0] == "+"
        signs += 0 if plus else 1
        text = text[1:].strip()
        if plus and signs:
            raise ValueError("amount_invalid")
    if text and text[-1] in "-−":
        if plus:
            raise ValueError("amount_invalid")  # «+12-»: widersprüchlich
        signs, text = signs + 1, text[:-1].strip()
    if signs > 1 or not text:
        raise ValueError("amount_invalid")  # widersprüchliche Vorzeichen
    group = re.escape(_GROUP_CHARS[decimal])
    dec = re.escape(decimal)
    plain = rf"[0-9]+(?:{dec}[0-9]{{1,2}})?"
    grouped = rf"[0-9]{{1,3}}(?P<g>[{group}])[0-9]{{3}}(?:(?P=g)[0-9]{{3}})*(?:{dec}[0-9]{{1,2}})?"
    if not (re.fullmatch(plain, text, re.ASCII) or re.fullmatch(grouped, text, re.ASCII)):
        raise ValueError("amount_invalid")
    whole, _, cents = re.sub(rf"[{group}]", "", text).partition(decimal)
    try:
        rappen = int(whole) * 100 + int((cents + "00")[:2])
    except ValueError as exc:
        raise ValueError("amount_invalid") from exc
    if rappen > MAX_AMOUNT_RAPPEN:
        raise ValueError("amount_too_large")
    return -rappen if signs else rappen


def _cell(row: list[str], headers: list[str], column: str | None) -> str:
    if not column or column not in headers:
        return ""
    index = headers.index(column)
    return (row[index] if index < len(row) else "").strip()


def _balance_check(rows: list[CsvRow]) -> tuple[str, int | None, int | None]:
    """Anfangssaldo + Bewegungen = Endsaldo, Datei-Reihenfolge aufsteigend (Saldo nach der Zeile) oder absteigend. Hat
    eine Zeile einen Fehler, ist die Kontrolle unvollständig (eine fehlende Bewegung am Anfang/Ende fiele sonst nicht
    auf)."""
    if not rows or any(r.balance_rappen is None for r in rows):
        return "unavailable", None, None
    if any(r.errors for r in rows):
        return "incomplete", None, None

    def consistent(ordered: list[CsvRow]) -> bool:
        return all(ordered[i].balance_rappen == ordered[i - 1].balance_rappen + ordered[i].amount_rappen for i in range(1, len(ordered)))
    for ordered in (rows, list(reversed(rows))):
        if consistent(ordered):
            opening = ordered[0].balance_rappen - ordered[0].amount_rappen
            return "ok", opening, ordered[-1].balance_rappen
    return "mismatch", None, None


def build(headers: list[str], body: list[list[str]], header_row: int, column_map: dict[str, str] | None,
          options: CsvOptions | None = None, *, date_format: str | None = None, decimal: str | None = None,
          undated_year: int | None = None, today: date | None = None) -> CsvStatement:
    """Zeilen nach Zuordnung lesen. ``column_map`` None = Vorschlag; fehlende Optionen werden aus allen Werten erkannt.

    Daten ohne Jahr («3.1.», «Sa 3.1.»): Jahr aus dem Wochentag, wenn er eindeutig ein nahes Jahr ergibt (Bezug heute),
    sonst aus ``undated_year``; ohne Wahl bekommt die Zeile ``year_missing`` und die Vorschau fragt (nie still raten)."""
    reference = today or swiss_today()
    window = (date(undated_year, 1, 1), date(undated_year, 12, 31)) if undated_year else None
    undated_first: DayMonth | None = None
    undated_seen: set[int] = set()

    def read_date(raw: str, row_number: int) -> tuple[date | None, str | None]:
        """(Datum, Fehlercode) einer Datumszelle; merkt Zeilen mit Datum ohne eindeutiges Jahr für die Rückfrage."""
        nonlocal undated_first
        parsed_full = parse_date(raw, options.date_format)
        if parsed_full is not None:
            return parsed_full, None
        partial = parse_day_month(raw, options.date_format)
        if partial is None:
            return None, "date_invalid"
        resolved, kind = resolve_day_month(partial, reference=reference, window=window)
        if kind != "weekday":
            undated_seen.add(row_number)
            undated_first = undated_first or partial
        if kind == "missing":
            return None, "year_missing"
        return resolved, None if resolved else "date_invalid"

    mapping = {k: v for k, v in (column_map if column_map is not None else suggest_map(headers)).items()
               if k in FIELDS and v in headers}
    if options is None:
        detected = detect_options(
            [_cell(r, headers, mapping.get("booking_date")) for r in body],
            [_cell(r, headers, mapping.get(k)) for r in body for k in ("amount", "credit", "debit", "balance")],
        )
        options = CsvOptions(date_format or detected.date_format, decimal or detected.decimal)
    if options.date_format not in DATE_FORMATS or options.decimal not in DECIMALS:
        raise CsvStatementError("options_invalid", "Datumsformat oder Dezimalzeichen unbekannt.")
    rows: list[CsvRow] = []
    for offset, raw in enumerate(body):
        if not any(cell.strip() for cell in raw):
            continue
        row = CsvRow(row_number=header_row + 1 + offset)
        booked = _cell(raw, headers, mapping.get("booking_date"))
        parsed, problem = read_date(booked, row.row_number) if booked else (None, "date_missing")
        if parsed is None:
            row.errors.append(problem or "date_invalid")
        else:
            row.booking_date = parsed.isoformat()
        value_raw = _cell(raw, headers, mapping.get("value_date"))
        if value_raw:
            value_parsed, problem = read_date(value_raw, row.row_number)
            if value_parsed is None:
                row.errors.append("year_missing" if problem == "year_missing" else "value_date_invalid")
            else:
                row.value_date = value_parsed.isoformat()
        try:
            if "amount" in mapping:
                row.amount_rappen = parse_amount(_cell(raw, headers, mapping["amount"]), options.decimal)
            else:
                credit = parse_amount(_cell(raw, headers, mapping.get("credit")), options.decimal)
                debit = parse_amount(_cell(raw, headers, mapping.get("debit")), options.decimal)
                if credit and debit:
                    row.errors.append("amount_both")
                elif credit is not None and credit < 0:
                    row.errors.append("credit_negative")  # Gutschrift mit Minus: unklar, nie still umdeuten
                elif credit is not None or debit is not None:
                    # Belastung als positive oder negative Zahl: beides ist ein Abgang
                    row.amount_rappen = (credit or 0) - abs(debit or 0)
        except ValueError as exc:
            row.errors.append(str(exc))
        if row.amount_rappen is None and not ({"amount_invalid", "amount_too_large", "amount_both", "credit_negative"} & set(row.errors)):
            row.errors.append("amount_missing")
        elif row.amount_rappen == 0:
            row.errors.append("amount_zero")
        try:
            row.balance_rappen = parse_amount(_cell(raw, headers, mapping.get("balance")), options.decimal)
        except ValueError:
            row.errors.append("balance_invalid")
        row.text = _cell(raw, headers, mapping.get("text"))[:140]  # Verwendungszweck wie camt (ck_bank_statement_line_remittance_len)
        row.reference = re.sub(r"\s+", "", _cell(raw, headers, mapping.get("reference")))[:35]
        row.counterparty = _cell(raw, headers, mapping.get("counterparty"))[:140]
        row.counterparty_iban = re.sub(r"\s+", "", _cell(raw, headers, mapping.get("counterparty_iban"))).upper()[:34]
        rows.append(row)
    status, opening, closing = _balance_check(rows)
    samples = {}
    for header in headers:
        value = next((_cell(r, headers, header) for r in body if _cell(r, headers, header)), "")
        samples[header] = value[:80]
    for row in rows:
        row.errors = list(dict.fromkeys(row.errors))  # «year_missing» aus Buchungs- und Valutadatum nur einmal
    options_years = (year_guess.year_options(undated_first.day, undated_first.month, reference)
                     if undated_first is not None else ())
    return CsvStatement(headers=headers, column_map=mapping, options=options, rows=rows, samples=samples,
                        balance_check=status, opening_rappen=opening, closing_rappen=closing, undated_rows=len(undated_seen),
                        undated_options=options_years)


def require_complete(statement: CsvStatement) -> None:
    mapping = statement.column_map
    if "booking_date" not in mapping:
        raise CsvStatementError("booking_date_required", "Die Spalte Buchungsdatum fehlt.")
    if "amount" not in mapping and not ("credit" in mapping and "debit" in mapping):
        raise CsvStatementError("amount_required", "Die Spalte Betrag (oder Gutschrift und Belastung) fehlt.")
    if any("year_missing" in row.errors for row in statement.rows):
        # Die Vorschau fragt nach dem Jahr; ohne Antwort nie still ein Jahr nehmen oder die Zeilen auslassen
        raise CsvStatementError("year_required", "Für Daten ohne Jahr bitte das Jahr wählen.")
    if not statement.valid_rows:
        raise CsvStatementError("no_valid_rows", "Keine lesbare Zeile.")


def to_lines(statement: CsvStatement, currency: str) -> list[dict]:
    """Gültige Zeilen im Format der camt-Zeilen (``bank_statement_service.import_parsed``)."""
    seen: dict[str, int] = {}
    out: list[dict] = []
    # Gleiche (Datum, Betrag, Saldo) in fester Reihenfolge nummerieren - unabhängig von der Sortierung der Datei
    ordered = sorted(statement.valid_rows, key=lambda r: (r.booking_date or "", r.amount_rappen or 0,
                                                          r.balance_rappen if r.balance_rappen is not None else 0,
                                                          r.reference, r.text, r.counterparty, r.row_number))
    for row in ordered:
        # Nur stabile Felder: Datum, Betrag, Saldo (+ laufende Nummer gleicher Zeilen). Text, Referenz oder eine
        # geänderte Zuordnung machen eine schon eingelesene Zeile nicht zu einer neuen.
        base = "|".join([row.booking_date or "", str(row.amount_rappen), "" if row.balance_rappen is None else str(row.balance_rappen)])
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
            "_group": base,
        })
    return out
