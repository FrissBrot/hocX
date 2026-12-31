"""Finanz-Archiv: alte Buchhaltung aus Excel/CSV lesen (1.19 B0, Mockup Nr. 88) - reine Rechenschicht ohne Datenbank.

Das Archiv ist eine **read-only Ablage** neben der Buchhaltung: es bucht nie ins Journal und wirkt nie auf Salden,
Abschluss, Budgets oder Rechnungen (Entscheide Nutzer 20./27.12.2026). Darum gilt hier die Balancier-Regel der
Buchhaltung nicht: eine von Hand geführte Excel-Kasse muss nicht aufgehen. Gelesen wird **tolerant**: keine Zeile wird
abgewiesen, jede bekommt ihre Auffälligkeiten (``warnings``) und behält den Rohwert, wo hocX nichts lesen kann.

Gelesen wird über ``bank_import.csv_statement.read_table`` (``tabular_import``: CSV im Prozess mit Zeilen-/Spalten-/
Zellengrenzen, XLSX im Sandbox-Kindprozess, Datei nie gespeichert, Kopfzeile nach Vorspann erkannt).

Zuordnung (Zielfeld -> Spaltenkopf): Datum, Text, **Betrag** (eine Spalte mit Vorzeichen, + = Einnahme) **oder**
Einnahme/Ausgabe (zwei Spalten), Kategorie, Saldo, Beleg-Nr. Optionen: Datumsformat und Dezimalzeichen (erkannt).

Beträge (Qualitätsregel Finanzen 1): nur Rappen-Ganzzahlen über ``csv_statement.parse_amount`` (Decimal, streng, nie
gerundet). Bei XLSX sind Zahlzellen Maschinenformat (``1234.5``): sie werden zuerst so gelesen; ein Binär-Rest wie
``12.300000000000001`` (Excel speichert 12.30 als Gleitkommazahl) ist auf 0.000001 genau 12.30 und gilt als 12.30 - ein
echter dritter Nachkommawert (``1.234``) nie. Was nicht eindeutig lesbar ist, bleibt Rohwert mit Warnung.

Geschäftsjahr: je Zeile aus dem Datum über ``year_of`` (der Aufrufer kennt das Buch und seinen Stichtag); eine Datei
darf mehrere Jahre enthalten (je Jahr ein Stapel). Zeilen ohne lesbares Datum gehören zum Jahr der vorangehenden
datierten Zeile (sonst der folgenden). Optional ein festes Jahr: alle Zeilen dorthin, Daten ausserhalb mit Warnung.

Summen- und Übertragszeilen («Total», «Saldovortrag») werden erkannt, übernommen und markiert, aber nie als Einnahme
oder Ausgabe gezählt (sonst zählte die Statistik doppelt).
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation

from app.services.bank_import import csv_statement
from app.services.bank_import.csv_statement import CsvStatementError
from app.core.swiss_date import swiss_today

FIELDS = ("date", "text", "amount", "income", "expense", "category", "balance", "receipt")
DATE_FORMATS = csv_statement.DATE_FORMATS
DECIMALS = csv_statement.DECIMALS
# Archivjahre reichen weiter zurück als Kontoauszüge
MIN_YEAR = 1950
# Betrag unplausibel ab 1 Mio. (Vereinskasse); wird übernommen, nur markiert
PLAUSIBLE_MAX_RAPPEN = 100_000_000
MAX_TEXT = 500
MAX_CATEGORY = 200
MAX_RAW = 100
MAX_RECEIPT = 60

# Warnungs-Codes (Frontend ``finances.archive.warnings.<code>``)
WARNINGS = (
    "date_missing", "date_invalid", "date_outside_year",
    "amount_missing", "amount_invalid", "amount_too_large", "amount_implausible", "amount_both", "amount_zero",
    "income_negative", "expense_sign", "category_missing", "balance_invalid", "balance_mismatch", "date_future",
    "sum_row", "carry_forward", "year_missing", "year_from_weekday",
)
# Nur Information (Art der Zeile bzw. Jahr aus dem Wochentag), keine Auffälligkeit: zählt nicht als «auffällig»
# (Finanz-Review F9)
INFO_WARNINGS = frozenset({"sum_row", "carry_forward", "year_from_weekday"})
_UNREADABLE = {"amount_invalid", "amount_too_large"}

# Spaltenköpfe (gefaltet: klein, ohne Akzente/Satzzeichen). «Soll/Haben» bewusst nicht: in der Kasse heisst Soll
# Einnahme, im Bankauszug Belastung - mehrdeutig.
_SYNONYMS: dict[str, tuple[str, ...]] = {
    "date": ("datum", "date", "buchungsdatum", "belegdatum", "data", "tag"),
    "text": ("text", "buchungstext", "beschreibung", "bezeichnung", "vorgang", "description", "libelle", "texte",
             "testo", "descrizione", "details", "verwendungszweck", "bemerkung", "zweck"),
    "amount": ("betrag", "amount", "montant", "importo", "betrag chf", "betrag fr"),
    "income": ("einnahmen", "einnahme", "eingang", "eingange", "ertrag", "income", "recettes", "recette", "entrate",
               "entrata", "einzahlung", "einzahlungen"),
    "expense": ("ausgaben", "ausgabe", "ausgang", "ausgange", "aufwand", "expense", "expenses", "depenses", "depense",
                "uscite", "uscita", "auszahlung", "auszahlungen"),
    "category": ("kategorie", "konto", "category", "rubrik", "art", "gruppe", "categorie", "categoria", "kostenstelle",
                 "kontobezeichnung", "sachkonto"),
    "balance": ("saldo", "kontostand", "kassenstand", "kassabestand", "bestand", "balance", "solde"),
    "receipt": ("beleg", "belegnr", "beleg nr", "belegnummer", "quittung", "receipt", "piece", "pezza", "nr", "no"),
}
# Summen-, Ergebnis- und Saldo-/Übertragszeilen nur bei ganzem Treffer (gefaltet): ein Stichwort, danach höchstens
# Jahres-/Datumsangaben oder Richtungswörter. «Summe Mitgliederbeiträge März», «Vortrag Dr. Müller», «Übertrag auf
# Sparkonto» oder «Report Druckerei» sind echte Buchungen (Finanz-Review F3).
_TAIL = r"(?: (?:per|aus|vom|am|au|du|al|des|der|vorjahr|vorjahres|vorperiode|neu|alt|einnahmen|ausgaben|jahr|kasse|" \
        r"recettes|depenses|entrate|uscite|income|expenses|\d[\d ]*|" \
        r"seite|page|pagina|chf|fr|eur|q[1-4]|" \
        r"januar|februar|marz|maerz|april|mai|juni|juli|august|september|oktober|november|dezember|" \
        r"janvier|fevrier|mars|avril|juin|juillet|aout|septembre|octobre|novembre|decembre|" \
        r"gennaio|febbraio|marzo|aprile|maggio|giugno|luglio|agosto|settembre|ottobre|dicembre|" \
        r"january|february|march|may|june|july|october|december))*"
_SUM_RE = re.compile(r"^(?:total|totale|totaux|summe|summen|zwischensumme|zwischentotal|gesamt|gesamttotal|somma|sum|"
                     r"monatstotal|monatssumme|seitentotal|jahrestotal|quartalstotal|"
                     r"ergebnis|gewinn|verlust|mehreinnahmen|mehrausgaben|jahresergebnis|resultat|risultato)" + _TAIL + "$")
_CARRY_RE = re.compile(r"^(?:saldovortrag|saldo vortrag|saldo vorjahr|saldo|vortrag|ubertrag|uebertrag|anfangssaldo|anfangsbestand|"
                       r"endsaldo|schlusssaldo|eroffnungssaldo|eroeffnungssaldo|eroffnungsbestand|kassenbestand|kassabestand|"
                       r"bestand|report|riporto|solde reporte|solde)" + _TAIL + "$")
_DASH_ONLY = {"-", "–", "—", "−", "--"}
_SWISS_DASH = re.compile(r"^(.*\d)[.,][-–—]$")  # «12.–»/«12,–» = ganze Franken
_MACHINE_NUMBER = re.compile(r"^[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?$")
_EXCEL_SERIAL = re.compile(r"^\d{5}(?:\.\d+)?$")
_YY_RE = re.compile(r"^\s*([0-9]{1,2})\.([0-9]{1,2})\.([0-9]{2})(?:[ T][0-9:.]*)?\s*$")

YearOf = Callable[[date], tuple[date, date, str]]


def fold(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", (value or "").casefold())
    cleaned = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[^\w ]+", " ", cleaned).split())


@dataclass(frozen=True)
class Options:
    date_format: str
    decimal: str


@dataclass
class ArchiveRow:
    row_number: int
    entry_date: date | None = None
    date_raw: str = ""
    text: str = ""
    category: str = ""
    amount_rappen: int | None = None
    amount_raw: str = ""
    balance_rappen: int | None = None
    balance_raw: str = ""
    receipt: str = ""
    kind: str = "entry"  # entry | sum | carry
    warnings: list[str] = field(default_factory=list)
    year_start: date | None = None
    expense_sign: int = 0  # Vorzeichen der Ausgabe-Zelle (nur zur Prüfung der Spalten-Konvention)
    partial: csv_statement.DayMonth | None = None  # Datum ohne Jahr («3.1.», «Sa 3.1.»), Jahr folgt in _resolve_years

    @property
    def flagged(self) -> bool:
        """Auffällig (für Zähler und Filter): mindestens eine Warnung ausser den rein informativen Arten."""
        return any(w not in INFO_WARNINGS for w in self.warnings)

    @property
    def counts(self) -> bool:
        """Zählt als Einnahme/Ausgabe (nur echte Zeilen mit lesbarem Betrag)."""
        return self.kind == "entry" and self.amount_rappen is not None


@dataclass
class YearGroup:
    start: date
    end: date
    label: str
    rows: list[ArchiveRow] = field(default_factory=list)

    @property
    def income_rappen(self) -> int:
        return sum(r.amount_rappen for r in self.rows if r.counts and r.amount_rappen > 0)

    @property
    def expense_rappen(self) -> int:
        return -sum(r.amount_rappen for r in self.rows if r.counts and r.amount_rappen < 0)

    @property
    def warning_count(self) -> int:
        return sum(1 for r in self.rows if r.flagged)


@dataclass
class ArchiveTable:
    headers: list[str]
    column_map: dict[str, str]
    options: Options
    rows: list[ArchiveRow]
    samples: dict[str, str]
    years: list[YearGroup]
    source_format: str  # csv | xlsx
    # Zeilen mit Datum ohne Jahr, deren Wochentag kein nahes Jahr eindeutig ergibt (die Vorschau fragt)
    undated_rows: int = 0

    @property
    def warning_count(self) -> int:
        return sum(1 for r in self.rows if r.flagged)


def suggest_map(headers: list[str]) -> dict[str, str]:
    """Vorschlag Zielfeld -> Spalte: erst genaue Treffer (gefaltet), dann «Synonym + Wort» (z. B. «Betrag CHF»); jede
    Spalte höchstens einmal. Gibt es Einnahme- und Ausgabespalten, gewinnen sie gegen einen allgemeinen Betrag."""
    folded = {header: fold(header) for header in headers}
    used: set[str] = set()
    result: dict[str, str] = {}
    for exact in (True, False):
        for target in FIELDS:
            if target in result:
                continue
            hit = next((h for h, f in folded.items() if h not in used and f and any(
                (f == syn) if exact else f.startswith(syn + " ") for syn in _SYNONYMS[target])), None)
            if hit:
                result[target] = hit
                used.add(hit)
    if "income" in result or "expense" in result:
        result.pop("amount", None)
    return result


def detect_options(table_values: list[str], amounts: list[str]) -> Options:
    detected = csv_statement.detect_options(table_values, amounts)
    return Options(detected.date_format, detected.decimal)


def _excel_serial(value: str) -> date | None:
    """Excel-Seriennummer (1900-System), wenn eine Datumszelle als Zahl formatiert war (nur XLSX)."""
    if not _EXCEL_SERIAL.match(value):
        return None
    number = int(float(value))
    if not 18_264 <= number <= 73_050:  # 1950-01-01 .. 2099-12-31
        return None
    return date(1899, 12, 30) + timedelta(days=number)


def parse_date(value: str, fmt: str, *, xlsx: bool = False, today: date | None = None) -> date | None:
    """Datum der Zelle: erst das gewählte Format, dann ISO (eindeutig; XLSX-Datumszellen kommen so), bei XLSX auch eine
    Seriennummer. Zweistellige Jahre (TT.MM.JJ): bis zum laufenden Jahr 20JJ, sonst 19JJ (Archiv reicht zurück)."""
    text = (value or "").strip()
    if not text:
        return None
    if fmt == "dd.mm.yy":
        match = _YY_RE.match(text)
        if match:
            day, month, yy = (int(part) for part in match.groups())
            current = (today or swiss_today()).year % 100
            year = 2000 + yy if yy <= current else 1900 + yy
            try:
                result = date(year, month, day)
            except ValueError:
                return None
            return result if result.year >= MIN_YEAR else None
    parsed = csv_statement.parse_date(text, fmt, min_year=MIN_YEAR)
    if parsed is None and fmt != "yyyy-mm-dd":
        parsed = csv_statement.parse_date(text, "yyyy-mm-dd", min_year=MIN_YEAR)
    if parsed is None and fmt != "dd.mm.yyyy" and "." in text:
        # Gemischte Spalte (ISO-Datumszellen bzw. TT.MM.JJ und getippte «01.03.2019»): TT.MM.JJJJ ist eindeutig
        parsed = csv_statement.parse_date(text, "dd.mm.yyyy", min_year=MIN_YEAR)
    if parsed is None and xlsx:
        parsed = _excel_serial(text)
    return parsed


def _is_xlsx_number(text: str) -> bool:
    """Kann der Text aus einer Excel-Zahlzelle stammen? ``tabular_import_entry`` schreibt ganze Zahlen ohne Punkt und
    sonst ``str(float)`` - mit Nachkommastellen nie mit End-Null («1.250», «1.000» sind getippter Text, Finanz-Review
    F1); Exponentenform (``1e+30``) nur aus Zahlzellen."""
    unsigned = text.lstrip("+-")
    if unsigned.isdigit() or "e" in unsigned.lower():
        return True
    return "." in unsigned and not unsigned.endswith("0")


def parse_amount(value: str, decimal: str, *, xlsx: bool = False) -> int | None:
    """Betrag als Rappen-Ganzzahl, None bei leerer Zelle (auch «-»). Wirft ``ValueError`` (Code) bei Unlesbarem.

    XLSX: Maschinenformat zuerst (eine Zahlzelle ist nie «1.234» im Sinne von Tausend); Binär-Rest bis 0.000001 Rappen
    genau zählt als der gerundete Wert, alles andere mit mehr als zwei Nachkommastellen ist unlesbar."""
    text = (value or "").strip()
    if not text or text in _DASH_ONLY:
        return None
    text = _SWISS_DASH.sub(lambda m: f"{m.group(1)}{decimal}00", text)
    if xlsx and _MACHINE_NUMBER.match(text) and _is_xlsx_number(text):
        try:
            number = Decimal(text)
        except InvalidOperation as exc:  # pragma: no cover - Regex lässt nur gültige Zahlen durch
            raise ValueError("amount_invalid") from exc
        if not number.is_finite() or abs(number) * 100 > csv_statement.MAX_AMOUNT_RAPPEN:
            raise ValueError("amount_too_large")  # auch 1E+30 (quantize würfe sonst InvalidOperation)
        cents = number.quantize(Decimal("0.01"))
        if abs(number - cents) >= Decimal("0.000001"):
            raise ValueError("amount_invalid")
        rappen = int(cents * 100)
        if abs(rappen) > csv_statement.MAX_AMOUNT_RAPPEN:
            raise ValueError("amount_too_large")
        return rappen
    return csv_statement.parse_amount(text, decimal)


def _cell(row: list[str], headers: list[str], column: str | None) -> str:
    if not column or column not in headers:
        return ""
    index = headers.index(column)
    return (row[index] if index < len(row) else "").strip()


def _classify(row: ArchiveRow) -> None:
    # Auch die Datums- (nur wenn kein Datum lesbar) und die Belegspalte: «Total» steht in Kassenbüchern oft dort
    for value in (row.text, row.category, row.date_raw if row.entry_date is None else "", row.receipt):
        folded = fold(value)
        if not folded:
            continue
        if _CARRY_RE.match(folded):
            row.kind = "carry"
            return
        if _SUM_RE.match(folded):
            row.kind = "sum"
            return


def _read_amounts(row: ArchiveRow, raw: list[str], headers: list[str], mapping: dict[str, str], options: Options,
                  xlsx: bool) -> None:
    def read(column: str | None) -> int | None:
        return parse_amount(_cell(raw, headers, column), options.decimal, xlsx=xlsx)

    if "amount" in mapping:
        row.amount_raw = _cell(raw, headers, mapping["amount"])[:MAX_RAW]
        try:
            row.amount_rappen = read(mapping["amount"])
        except ValueError as exc:
            row.warnings.append(str(exc))
        return
    income_raw = _cell(raw, headers, mapping.get("income"))
    expense_raw = _cell(raw, headers, mapping.get("expense"))
    row.amount_raw = " | ".join(part for part in (income_raw, expense_raw) if part)[:MAX_RAW]
    try:
        income = read(mapping.get("income"))
        expense = read(mapping.get("expense"))
    except ValueError as exc:
        row.warnings.append(str(exc))
        return
    if income is None and expense is None:
        return
    if income and expense:
        row.warnings.append("amount_both")  # beides gefüllt: Saldo der Zeile, sichtbar markiert
    if income is not None and income < 0:
        row.warnings.append("income_negative")  # nicht still umdeuten: Wert bleibt negativ (Ausgabe)
    if expense is not None and expense != 0:
        row.expense_sign = 1 if expense > 0 else -1  # Vorzeichen-Konvention der Spalte, siehe _flag_expense_signs
    # Ausgabe als positive oder negative Zahl: beides ist ein Abgang
    amount = (income or 0) - abs(expense or 0)
    if abs(amount) > csv_statement.MAX_AMOUNT_RAPPEN:
        row.warnings.append("amount_too_large")  # Summe beider Spalten über der Obergrenze: Rohwert bleibt
        return
    row.amount_rappen = amount


def _flag_expense_signs(rows: list[ArchiveRow]) -> None:
    """Ausgabe-Spalte: eine Datei schreibt Ausgaben entweder positiv oder negativ. Zellen mit dem anderen Vorzeichen
    (z. B. eine Rückerstattung als −50 in einer positiv geführten Spalte) werden als Abgang gelesen, aber markiert -
    nie still umgedeutet (Finanz-Review F2). Bei Gleichstand gilt positiv als Konvention."""
    signs = [r.expense_sign for r in rows if r.expense_sign and r.kind == "entry"]
    if not signs:
        return
    convention = -1 if signs.count(-1) > signs.count(1) else 1
    for row in rows:
        if row.kind == "entry" and row.expense_sign and row.expense_sign != convention:
            row.warnings.append("expense_sign")


def _check_balances(rows: list[ArchiveRow]) -> None:
    """Saldo-Kontrolle in Datei-Reihenfolge: voriger Saldo + Betrag = Saldo der Zeile. Eine Abweichung markiert nur diese
    Zeile; danach gilt der Saldo der Zeile als neuer Stand (ein Tippfehler markiert nicht alle folgenden)."""
    running: int | None = None
    for row in rows:
        if row.kind == "sum":
            continue
        if row.kind == "carry":
            # Übertrag ohne Saldo-Spalte: Stand unbekannt (ein Betrag dort kann eine kumulierte Summe sein, F8)
            running = row.balance_rappen
            continue
        if row.balance_rappen is not None:
            if running is not None and row.amount_rappen is not None and running + row.amount_rappen != row.balance_rappen:
                row.warnings.append("balance_mismatch")
            running = row.balance_rappen
        elif running is not None and row.amount_rappen is not None:
            running += row.amount_rappen
        elif row.amount_rappen is None:
            running = None  # Betrag unlesbar: Kontrolle setzt erst beim nächsten Saldo wieder ein


def _assign_years(rows: list[ArchiveRow], year_of: YearOf, forced: tuple[date, date, str] | None) -> list[YearGroup]:
    groups: dict[date, YearGroup] = {}

    def group_for(bounds: tuple[date, date, str]) -> YearGroup:
        start, end, label = bounds
        if start not in groups:
            groups[start] = YearGroup(start=start, end=end, label=label)
        return groups[start]

    if forced is not None:
        target = group_for(forced)
        for row in rows:
            if row.entry_date is not None and not forced[0] <= row.entry_date <= forced[1]:
                row.warnings.append("date_outside_year")
            row.year_start = target.start
            target.rows.append(row)
        return [target]
    dated: list[tuple[date, date, str] | None] = [year_of(r.entry_date) if r.entry_date else None for r in rows]
    # Datum ohne Jahr und ohne Wahl: nie das Jahr der Nachbarzeile erben (sonst läge «3.1.» still im Vorjahr)
    open_year = ["year_missing" in r.warnings for r in rows]
    previous: list[tuple[date, date, str] | None] = []
    last: tuple[date, date, str] | None = None
    for bounds in dated:
        last = bounds or last
        previous.append(last)
    following: list[tuple[date, date, str] | None] = [None] * len(rows)
    nxt: tuple[date, date, str] | None = None
    for index in range(len(rows) - 1, -1, -1):
        nxt = dated[index] or nxt
        following[index] = nxt
    # Undatierte Zeilen: Übertrag gehört zum folgenden Jahr (steht am Anfang), alles andere zum vorangehenden (Summen
    # stehen am Ende); fehlt die eine Seite, die andere (Finanz-Review F7)
    bounds_of = [
        dated[i] or ((following[i] or previous[i]) if rows[i].kind == "carry" else (previous[i] or following[i]))
        for i in range(len(rows))
    ]
    for row, bounds, unknown in zip(rows, bounds_of, open_year, strict=True):
        if bounds is None or unknown:
            continue  # gar kein Datum in der Datei: require_complete meldet es
        group = group_for(bounds)
        row.year_start = group.start
        group.rows.append(row)
    return sorted(groups.values(), key=lambda g: g.start)


def _resolve_partials(rows: list[ArchiveRow], window: tuple[date, date, str] | None, today: date) -> int:
    """Jahr für Daten ohne Jahr (gemeinsame Regel ``csv_statement.resolve_day_month`` / ``app.year_guess``): Bezug ist
    das nächste vollständige Datum davor (sonst danach) in der Datei, ohne solches die Mitte des gewählten Geschäftsjahrs,
    sonst heute. Gibt die Anzahl Zeilen zurück, deren Jahr gewählt werden muss (auch nach der Wahl, damit die Vorschau
    die Wahl weiter zeigt)."""
    full = [r.entry_date if r.partial is None else None for r in rows]
    fallback = window[0] + (window[1] - window[0]) / 2 if window else today
    bounds = (window[0], window[1]) if window else None
    count = 0
    for index, row in enumerate(rows):
        if row.partial is None:
            continue
        before = next((d for d in reversed(full[:index]) if d is not None), None)
        after = next((d for d in full[index + 1:] if d is not None), None)
        resolved, kind = csv_statement.resolve_day_month(row.partial, reference=before or after or fallback, window=bounds)
        if kind != "weekday":
            count += 1
        if row.kind != "entry":
            row.entry_date = resolved
            continue
        if kind == "weekday":
            row.warnings.append("year_from_weekday")
        elif kind == "missing":
            row.warnings.append("year_missing")
        elif kind == "invalid":
            row.warnings.append("date_invalid")  # z. B. 29.2. im gewählten Jahr ohne Schalttag: Rohwert bleibt
        row.entry_date = resolved
        if resolved is not None and resolved > today:
            row.warnings.append("date_future")
    return count


def build(headers: list[str], body: list[list[str]], header_row: int, column_map: dict[str, str] | None, *,
          year_of: YearOf, source_format: str, date_format: str | None = None, decimal: str | None = None,
          forced_year: tuple[date, date, str] | None = None, undated_year: tuple[date, date, str] | None = None,
          today: date | None = None) -> ArchiveTable:
    """Zeilen nach Zuordnung lesen (``column_map`` None = Vorschlag), Auffälligkeiten setzen, Jahre bilden.

    ``undated_year`` = gewähltes Geschäftsjahr für Daten ohne Jahr, die der Wochentag nicht eindeutig einem nahen Jahr
    zuordnet (``_resolve_partials``)."""
    mapping = {k: v for k, v in (column_map if column_map is not None else suggest_map(headers)).items()
               if k in FIELDS and v in headers}
    if "amount" in mapping and ("income" in mapping or "expense" in mapping):
        mapping.pop("amount")  # nie beides: getrennte Spalten gewinnen (wie der Vorschlag)
    xlsx = source_format == "xlsx"
    detected = detect_options(
        [_cell(r, headers, mapping.get("date")) for r in body],
        [_cell(r, headers, mapping.get(k)) for r in body for k in ("amount", "income", "expense", "balance")],
    )
    options = Options(date_format or detected.date_format, decimal or detected.decimal)
    if options.date_format not in DATE_FORMATS or options.decimal not in DECIMALS:
        raise CsvStatementError("options_invalid", "Datumsformat oder Dezimalzeichen unbekannt.")
    header_fold = [fold(h) for h in headers]
    rows: list[ArchiveRow] = []
    for offset, raw in enumerate(body):
        if not any(cell.strip() for cell in raw):
            continue  # ganz leere Zeile
        if [fold(c) for c in raw[: len(headers)]] == header_fold[: len(raw)]:
            continue  # wiederholte Kopfzeile (z. B. je Seite gedruckt)
        row = ArchiveRow(row_number=header_row + 1 + offset)
        row.date_raw = _cell(raw, headers, mapping.get("date"))[:MAX_RAW]
        row.entry_date = parse_date(row.date_raw, options.date_format, xlsx=xlsx, today=today)
        if row.entry_date is None and row.date_raw:
            row.partial = csv_statement.parse_day_month(row.date_raw, options.date_format)
        row.text = _cell(raw, headers, mapping.get("text"))[:MAX_TEXT]
        row.category = _cell(raw, headers, mapping.get("category"))[:MAX_CATEGORY]
        row.receipt = _cell(raw, headers, mapping.get("receipt"))[:MAX_RECEIPT]
        _read_amounts(row, raw, headers, mapping, options, xlsx)
        row.balance_raw = _cell(raw, headers, mapping.get("balance"))[:MAX_RAW]
        try:
            row.balance_rappen = parse_amount(row.balance_raw, options.decimal, xlsx=xlsx)
        except ValueError:
            row.warnings.append("balance_invalid")
        _classify(row)
        if row.kind in ("sum", "carry"):
            # Summen-/Übertragszeilen zählen nie: nur Unlesbares bleibt markiert, dazu die Art
            row.warnings = [w for w in row.warnings if w in _UNREADABLE or w == "balance_invalid"]
            row.warnings.append("sum_row" if row.kind == "sum" else "carry_forward")
        else:
            if row.entry_date is None and row.partial is None:
                row.warnings.append("date_invalid" if row.date_raw else "date_missing")
            if row.amount_rappen is None and not (_UNREADABLE & set(row.warnings)):
                row.warnings.append("amount_missing")
            elif row.amount_rappen == 0:
                row.warnings.append("amount_zero")
            elif row.amount_rappen is not None and abs(row.amount_rappen) > PLAUSIBLE_MAX_RAPPEN:
                row.warnings.append("amount_implausible")
            if not row.category and "category" in mapping:
                row.warnings.append("category_missing")
            if row.entry_date is not None and row.entry_date > (today or swiss_today()):
                row.warnings.append("date_future")  # Tippfehler im Jahr (2091 statt 2019) ergäbe sonst ein Phantomjahr
        rows.append(row)
    undated = _resolve_partials(rows, undated_year, today or swiss_today())
    _flag_expense_signs(rows)
    if "balance" in mapping:
        _check_balances(rows)
    for row in rows:
        row.warnings = list(dict.fromkeys(row.warnings))  # Reihenfolge stabil, ohne Doppelte
    years = _assign_years(rows, year_of, forced_year)
    samples = {}
    for header in headers:
        value = next((_cell(r, headers, header) for r in body if _cell(r, headers, header)), "")
        samples[header] = value[:80]
    return ArchiveTable(headers=headers, column_map=mapping, options=options, rows=rows, samples=samples, years=years,
                        source_format=source_format, undated_rows=undated)


def require_complete(table: ArchiveTable) -> None:
    """Vor dem Übernehmen: Datum und Betrag (oder Einnahme/Ausgabe) zugeordnet, mindestens eine Zeile, jede Zeile hat ein
    Jahr (ohne festes Jahr braucht die Datei mindestens ein lesbares Datum)."""
    mapping = table.column_map
    if "date" not in mapping:
        raise CsvStatementError("date_required", "Die Spalte Datum fehlt.")
    if "amount" not in mapping and "income" not in mapping and "expense" not in mapping:
        raise CsvStatementError("amount_required", "Die Spalte Betrag (oder Einnahme/Ausgabe) fehlt.")
    if not table.rows:
        raise CsvStatementError("no_rows", "Die Datei enthält keine Zeilen.")
    if any("year_missing" in r.warnings for r in table.rows):
        # Die Vorschau fragt nach dem Jahr; ohne Antwort nie still ein Jahr nehmen (Entscheid 30.12.2026)
        raise CsvStatementError("year_required", "Für Daten ohne Jahr bitte das Geschäftsjahr wählen.")
    if not table.years or any(r.year_start is None for r in table.rows):
        raise CsvStatementError("no_dates", "Kein lesbares Datum: Geschäftsjahr fest wählen oder Datumsformat prüfen.")


def categories(rows: list[ArchiveRow]) -> list[dict]:
    """Kategorien der Datei (Text bleibt, wie er steht): Anzahl Zeilen, Einnahmen, Ausgaben. Gleiche Schreibweise
    ohne Gross-/Kleinschreibung und Akzente ist dieselbe Kategorie (erste Schreibweise gewinnt)."""
    out: dict[str, dict] = {}
    for row in rows:
        if not row.category:
            continue
        key = fold(row.category)
        entry = out.setdefault(key, {"key": key, "category": row.category, "rows": 0, "income_rappen": 0, "expense_rappen": 0})
        entry["rows"] += 1
        if row.counts:
            if row.amount_rappen > 0:
                entry["income_rappen"] += row.amount_rappen
            else:
                entry["expense_rappen"] -= row.amount_rappen
    return sorted(out.values(), key=lambda e: (-e["rows"], e["key"]))
