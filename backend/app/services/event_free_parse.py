"""Datum, Uhrzeit und Wiederholung aus freiem Text deuten (1.19 I2, Konzept «Import über den Assistenten» 3.2/3.4).

Schweizer Lesart, ohne Modell, nur lokal:

- **Tag vor Monat, immer.** «3/14» oder «14.13.» ist ein Fehler, nie amerikanisch gelesen.
- Zahlen: ``14.03.2027``, ``14.3.27``, ``14.3.``, ``14/03/2027``, ``14-03-2027``, ISO ``2027-03-14``.
- Monatsnamen und Abkürzungen auf Deutsch, Französisch, Italienisch und Englisch («14. März»,
  «14 mars», «1er mars», «14 marzo», «14th March», «March 14, 2027»), Wochentage als Prüfhilfe
  («Sa 14.3.», «Samstag, 14. März», «sam. 14 mars»).
- Zeiträume: «14.–16.3.2027», «14./15.3.», «28.2.–2.3.», «12.07. bis 18.07.», «14. bis 16. März»,
  «30.12.–2.1.» (Jahreswechsel).
- Uhrzeiten: «14–17 Uhr», «14.00-17.00», «19:30 – 22 h», «ab 19 Uhr», «dès 19h», «dalle 14 alle 17»,
  «2pm», «20–02 Uhr» (Ende am Folgetag), ganztägig («ganzer Tag», «toute la journée», «all day» …).
- Wiederholungen: «jeden Dienstag», «alle 2 Wochen», «14-täglich», «chaque mardi», «ogni martedì»,
  «every other week», «jeden ersten Montag im Monat», mit «ab …» und «bis …».

Das Jahr fehlt oft: diese Datei liefert dann ``PartialDate`` (Tag, Monat, Wochentage), das Jahr setzt
``event_free_import`` für die ganze Liste fest. Alles, was hier nicht sicher gedeutet werden kann,
ergibt ``None`` bzw. einen Fehler - nie eine Vermutung.
"""
from __future__ import annotations

import calendar
import functools
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, time, timedelta

# Eingaben je Zelle/Zeile (vor jeder Regex, gegen quadratische Laufzeit)
MAX_EXPRESSION_CHARS = 400
# Höchstens so viele Termine aus einer Wiederholung (Konzept 3.4)
MAX_SERIES_OCCURRENCES = 60


_DASHES = str.maketrans({char: "-" for char in "\u2010\u2011\u2012\u2013\u2014\u2015\u2212"} | {"\u00a0": " ", "\u202f": " ", "\t": " "})


@functools.lru_cache(maxsize=4096)
def _fold_char(char: str) -> str:
    decomposed = unicodedata.normalize("NFKD", char)
    return "".join(c for c in decomposed if not unicodedata.combining(c)).casefold().translate(_DASHES)


def fold(value: str, limit: int | None = None) -> str:
    """Kleinschreibung ohne Akzente, typografische Striche als «-», ein Leerzeichen. ``limit``: vorher
    kürzen (Rechenlast, Security-Review I2)."""
    if limit is not None:
        value = value[: limit * 2]
    if value.isascii():
        text = value.lower().replace("\t", " ")
    else:
        text = "".join(_fold_char(char) for char in value)
    return " ".join(text.split())


def fold_with_map(value: str) -> tuple[str, list[int]]:
    """Wie ``fold`` ohne Zusammenfassen von Leerraum, dazu je Zeichen der Index im Original - damit
    Fundstellen im gefalteten Text auf die Originalschreibweise zurückführen (ß → ss, ﬁ → fi)."""
    chars: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(value):
        for folded in _fold_char(char):
            chars.append(folded)
            origin.append(index)
    origin.append(len(value))
    return "".join(chars), origin


# ── Wörter ────────────────────────────────────────────────────────────────────────────────────

_MONTH_WORDS: dict[int, tuple[str, ...]] = {
    1: ("januar", "jan", "janner", "jaenner", "janvier", "janv", "gennaio", "genn", "gen", "january"),
    2: ("februar", "feb", "febr", "fevrier", "fevr", "fev", "febbraio", "febb", "february"),
    3: ("marz", "maerz", "mrz", "mar", "mars", "marzo", "march"),
    4: ("april", "apr", "avril", "avr", "aprile"),
    5: ("mai", "maggio", "magg", "mag", "may"),
    6: ("juni", "jun", "juin", "giugno", "giu", "june"),
    7: ("juli", "jul", "juillet", "juil", "luglio", "lug", "july"),
    8: ("august", "aug", "aout", "agosto", "ago"),
    9: ("september", "sep", "sept", "septembre", "settembre", "sett", "set"),
    10: ("oktober", "okt", "octobre", "oct", "ottobre", "ott", "october"),
    11: ("november", "nov", "novembre"),
    12: ("dezember", "dez", "decembre", "dec", "dicembre", "dic", "december"),
}
MONTHS: dict[str, int] = {word: month for month, words in _MONTH_WORDS.items() for word in words}

# Wochentage (0 = Montag). Zweibuchstabige Kürzel sind je Sprache verschieden: «di» ist Dienstag
# (de) oder Sonntag (fr dimanche), «do» Donnerstag (de) oder Sonntag (it domenica) - dann gelten
# beide als möglich (Prüfhilfe, nie Grundlage für ein Datum allein).
_WEEKDAY_WORDS: dict[int, tuple[str, ...]] = {
    0: ("montag", "mo", "lundi", "lu", "lun", "lunedi", "monday", "mon"),
    1: ("dienstag", "di", "die", "mardi", "ma", "mar", "martedi", "tuesday", "tue", "tues", "tu"),
    2: ("mittwoch", "mi", "mit", "mercredi", "me", "mer", "mercoledi", "wednesday", "wed", "we"),
    3: ("donnerstag", "do", "don", "jeudi", "je", "jeu", "giovedi", "gio", "gi", "thursday", "thu", "thur", "thurs", "th"),
    4: ("freitag", "fr", "fre", "vendredi", "ve", "ven", "venerdi", "friday", "fri"),
    5: ("samstag", "sa", "sam", "samedi", "sabato", "sab", "saturday", "sat", "sonnabend"),
    6: ("sonntag", "so", "son", "dimanche", "di", "dim", "domenica", "dom", "do", "sunday", "sun", "su"),
}
WEEKDAYS: dict[str, frozenset[int]] = {}
for _day, _words in _WEEKDAY_WORDS.items():
    for _word in _words:
        WEEKDAYS[_word] = WEEKDAYS.get(_word, frozenset()) | {_day}
# Mehrzahl/Adverb für Wiederholungen («dienstags», «tous les mardis», «tutti i martedì», «Tuesdays»)
_WEEKDAY_PLURALS: dict[str, int] = {
    "montags": 0, "dienstags": 1, "mittwochs": 2, "donnerstags": 3, "freitags": 4, "samstags": 5, "sonntags": 6,
    "lundis": 0, "mardis": 1, "mercredis": 2, "jeudis": 3, "vendredis": 4, "samedis": 5, "dimanches": 6,
    "mondays": 0, "tuesdays": 1, "wednesdays": 2, "thursdays": 3, "fridays": 4, "saturdays": 5, "sundays": 6,
}
_FULL_WEEKDAYS: dict[str, int] = {
    word: day for day, words in _WEEKDAY_WORDS.items() for word in words if len(word) > 3
} | _WEEKDAY_PLURALS

_MONTH_ALT = "|".join(sorted(MONTHS, key=len, reverse=True))
_WEEKDAY_ALT = "|".join(sorted(WEEKDAYS, key=len, reverse=True))
_ALL_DAY = re.compile(
    r"\b(?:ganzer tag|ganztags|ganztagig|ganztaegig|den ganzen tag|ganzt\.|toute la journee|journee entiere|"
    r"tutto il giorno|giornata intera|tutta la giornata|all day|all-day|whole day)\b"
)

# ── Datum ─────────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class PartialDate:
    """Tag, Monat und (falls angegeben) Jahr; ``weekdays`` = genannte Wochentage (Prüfhilfe)."""

    day: int
    month: int
    year: int | None = None
    weekdays: frozenset[int] = frozenset()
    # Geschriebenes Wochentagswort (gefaltet), für die Sprachwahl bei «di»/«do»
    weekday_word: str | None = field(default=None, compare=False)

    def resolve(self, year: int) -> date | None:
        try:
            return date(self.year if self.year is not None else year, self.month, self.day)
        except ValueError:
            return None

    def weekday_ok(self, year: int) -> bool | None:
        """None ohne Wochentag; sonst ob das Datum im Jahr auf einen genannten Wochentag fällt."""
        if not self.weekdays:
            return None
        resolved = self.resolve(year)
        return resolved is not None and resolved.weekday() in self.weekdays


@dataclass(frozen=True)
class DateSpan:
    start: PartialDate
    end: PartialDate | None = None
    # Stelle im gefalteten Text (für die Zerlegung einer Zeile)
    begin: int = 0
    stop: int = 0
    # «14.3» ohne Schlusspunkt im freien Text: Datum oder Uhrzeit? (Zeile wird «unsicher»)
    ambiguous: bool = False


class DateError(ValueError):
    """Sieht aus wie ein Datum, ist aber keines (31.2., 14.13., 3/14): Zeile wird «Fehler»."""


def _year(raw: str | None) -> int | None:
    if not raw:
        return None
    value = int(raw)
    if len(raw) == 2:
        return 2000 + value
    if len(raw) == 4 and 1900 <= value <= 2999:
        return value
    raise DateError("year")


def _check(day: int, month: int, year: int | None) -> None:
    if not 1 <= month <= 12:
        raise DateError("month")
    # Ohne Jahr: 29.2. ist möglich (Schaltjahr), 30.2. nie
    last = calendar.monthrange(year, month)[1] if year is not None else (29 if month == 2 else calendar.monthrange(2001, month)[1])
    if not 1 <= day <= last:
        raise DateError("day")


def _partial(day: str, month: int | str, year: str | None, weekdays: frozenset[int] = frozenset(), word: str | None = None) -> PartialDate:
    d = int(day)
    m = int(month)
    y = _year(year)
    _check(d, m, y)
    return PartialDate(day=d, month=m, year=y, weekdays=weekdays, weekday_word=word if weekdays else None)


_WD = rf"(?:(?P<wd>{_WEEKDAY_ALT})\.?,?\s*)?"
_WD2 = rf"(?:(?P<wd2>{_WEEKDAY_ALT})\.?,?\s*)?"
_ORD = r"(?:\.|er|re|e|eme|st|nd|rd|th|°)?"
_SEP = r"\s*(?:-|bis|au|al|to|until|jusqu'au|fino al|a)\s*"
_YEAR = r"(?P<{name}>\d{{4}}|\d{{2}})"

# Reihenfolge wichtig: zuerst Zeiträume, dann Einzeldaten; ISO vor Punktschreibweise.
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    # 2027-03-14 [- 2027-03-16]
    ("iso_range", re.compile(rf"{_WD}(?P<y1>\d{{4}})-(?P<m1>\d{{1,2}})-(?P<d1>\d{{1,2}}){_SEP}{_WD2}(?P<y2>\d{{4}})-(?P<m2>\d{{1,2}})-(?P<d2>\d{{1,2}})")),
    ("iso", re.compile(rf"{_WD}(?P<y1>\d{{4}})-(?P<m1>\d{{1,2}})-(?P<d1>\d{{1,2}})(?![\d.])")),
    # 28.2.[2027] - 2.3.[2027], 30.12.26-2.1.27, 12.07. bis 18.07.
    ("num_range_full", re.compile(
        rf"{_WD}(?P<d1>\d{{1,2}})[./](?P<m1>\d{{1,2}})(?:[./](?:{_YEAR.format(name='y1')}))?\.?{_SEP}{_WD2}"
        rf"(?P<d2>\d{{1,2}})[./](?P<m2>\d{{1,2}})(?:[./](?:{_YEAR.format(name='y2')})(?!\d)|\.|(?![\d:]))"
    )),
    # 14.-16.3.2027, 14./15.3., 14. bis 16.3.
    ("num_range_day", re.compile(
        rf"{_WD}(?P<d1>\d{{1,2}})\.?(?:{_SEP}|/){_WD2}(?P<d2>\d{{1,2}})[./](?P<m2>\d{{1,2}})(?:[./](?:{_YEAR.format(name='y2')})(?!\d)|\.|(?![\d:]))"
    )),
    # 14. März - 2. April [2027]
    ("word_range_full", re.compile(
        rf"{_WD}(?P<d1>\d{{1,2}}){_ORD}\s*(?P<mw1>{_MONTH_ALT})\.?(?:\s+{_YEAR.format(name='y1')})?{_SEP}{_WD2}"
        rf"(?P<d2>\d{{1,2}}){_ORD}\s*(?P<mw2>{_MONTH_ALT})\.?(?:\s+(?P<y2>\d{{4}}))?(?![a-z])"
    )),
    # 14.-16. März [2027], 14 au 16 mars
    ("word_range_day", re.compile(
        rf"{_WD}(?P<d1>\d{{1,2}}){_ORD}(?:{_SEP}|/){_WD2}(?P<d2>\d{{1,2}}){_ORD}\s*(?P<mw2>{_MONTH_ALT})\.?(?:\s+(?P<y2>\d{{4}}))?(?![a-z])"
    )),
    # 14.03.2027, 14.3.27, 14/03/2027, 14-03-2027
    ("num_year", re.compile(rf"{_WD}(?P<d1>\d{{1,2}})(?P<s>[./-])(?P<m1>\d{{1,2}})(?P=s)(?:{_YEAR.format(name='y1')})(?!\d)")),
    # 14.3. (mit Schlusspunkt) bzw. 14/3
    ("num_short", re.compile(rf"{_WD}(?P<d1>\d{{1,2}})[./](?P<m1>\d{{1,2}})(?:\.(?!\d)|(?![\d:.]))")),
    # 14. März [2027], 1er mars, 14th March
    ("word", re.compile(rf"{_WD}(?P<d1>\d{{1,2}}){_ORD}\s*(?:de\s+|di\s+|of\s+)?(?P<mw1>{_MONTH_ALT})\.?(?:,?\s+{_YEAR.format(name='y1')}(?!\d))?(?![a-z])")),
    # March 14[th][, 2027] (englisch, Monat zuerst - mit Wort, also eindeutig)
    ("word_us", re.compile(rf"{_WD}(?P<mw1>{_MONTH_ALT})\.?\s+(?P<d1>\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(?P<y1>\d{{4}}))?(?![\d.:a-z])")),
]

_BOUNDARY_BEFORE = re.compile(r"(?<![\w.:/-])")


def _weekdays(match: re.Match[str], group: str) -> frozenset[int]:
    word = match.groupdict().get(group)
    return WEEKDAYS.get(word, frozenset()) if word else frozenset()


def _month_of(match: re.Match[str], number: str, word: str) -> int:
    groups = match.groupdict()
    if groups.get(word):
        return MONTHS[groups[word]]
    return int(groups[number])


def _span(kind: str, match: re.Match[str]) -> DateSpan:
    g = match.groupdict()
    wd1, wd2 = _weekdays(match, "wd"), _weekdays(match, "wd2")
    word1 = g.get("wd")
    if kind in ("iso", "num_year", "num_short", "word", "word_us"):
        month = _month_of(match, "m1", "mw1")
        return DateSpan(_partial(g["d1"], month, g.get("y1"), wd1, word1), None, match.start(), match.end())
    if kind == "iso_range" or kind in ("num_range_full", "word_range_full"):
        m1 = _month_of(match, "m1", "mw1")
        m2 = _month_of(match, "m2", "mw2")
        y1, y2 = g.get("y1"), g.get("y2")
        end = _partial(g["d2"], m2, y2, wd2)
        start = _partial(g["d1"], m1, y1 if y1 else None, wd1, word1)
        if start.year is None and end.year is not None:
            # «30.12.–2.1.2027»: Beginn im Vorjahr, wenn der Monat grösser ist
            year = end.year - 1 if (m1, int(g["d1"])) > (m2, int(g["d2"])) else end.year
            start = _partial(g["d1"], m1, str(year), wd1, word1)
        return DateSpan(start, end, match.start(), match.end())
    # Tages-Zeitraum: Monat (und Jahr) vom Ende
    m2 = _month_of(match, "m2", "mw2")
    end = _partial(g["d2"], m2, g.get("y2"), wd2)
    if int(g["d1"]) > int(g["d2"]):
        raise DateError("range")
    start = _partial(g["d1"], m2, str(end.year) if end.year else None, wd1, word1)
    return DateSpan(start, end, match.start(), match.end())


def _looks_like_time(text: str) -> bool:
    """«14.30», «14.30-17.30», «14-16.30»: eher Uhrzeit(en) als ein unmögliches Datum."""
    return bool(re.fullmatch(r"\d{1,2}(?:[.:]\d{2})?\s*-\s*\d{1,2}[.:]\d{2}|\d{1,2}[.:]\d{2}(?:\s*-\s*\d{1,2}[.:]\d{2})?", text.strip()))


def find_date(text: str, *, prefolded: bool = False) -> DateSpan | None:
    """Erstes Datum bzw. erster Zeitraum im (gefalteten) Text. ``DateError`` für ein unmögliches
    Datum in Datumsform (31.2., 14.13., 3/14), ``None`` wenn nichts wie ein Datum aussieht.
    ``prefolded``: Text ist schon gefaltet (Stellen bleiben gültig, ``split_line``)."""
    folded = (text if prefolded else fold(text, MAX_EXPRESSION_CHARS))[:MAX_EXPRESSION_CHARS]
    candidates: list[tuple[int, int, str, re.Match[str]]] = []
    for priority, (kind, pattern) in enumerate(_PATTERNS):
        for match in pattern.finditer(folded):
            start = match.start()
            if start > 0 and (folded[start - 1].isalnum() or folded[start - 1] in ".:/-"):
                continue
            if kind == "num_short" and not match.group(0).rstrip().endswith(".") and "/" not in match.group(0):
                # Ohne Schlusspunkt ist «14.30» bzw. «12.30 Uhr» im freien Text eine Uhrzeit
                rest = folded[match.end():match.end() + 6]
                minutes = match.group("m1")
                if re.match(r"\s*(?:uhr|h\b|-|bis)", rest) or (len(minutes) == 2 and int(minutes) > 12):
                    continue
            # «14-16.30 Uhr», «18.30 h»: gefolgt von einer Zeiteinheit ist es eine Uhrzeit, kein Datum
            if re.match(r"\s*(?:uhr|h\b|heures?\b|ore\b)", folded[match.end():match.end() + 8]):
                continue
            candidates.append((start, priority, kind, match))
    error: DateError | None = None
    for _start, _priority, kind, match in sorted(candidates, key=lambda item: (item[0], item[1])):
        try:
            span = _span(kind, match)
        except DateError as exc:
            if not _looks_like_time(match.group(0)) and error is None:
                error = exc
            continue
        if kind == "num_short" and not match.group(0).rstrip().endswith(".") and "/" not in match.group(0):
            span = DateSpan(span.start, span.end, span.begin, span.stop, ambiguous=True)
        return span
    if error is not None:
        raise error
    _reject_american(folded)
    return None


def _reject_american(folded: str) -> None:
    """«3/14/2027» oder «14.13.» sehen aus wie ein Datum, sind in Schweizer Lesart aber keines."""
    for match in re.finditer(r"(?<![\w.:/])(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?(?![\w/])", folded):
        day, month = int(match.group(1)), int(match.group(2))
        if month > 12 and match.group(3) is not None:
            raise DateError("month")
        if month > 12 and day <= 12 and "/" in match.group(0):
            raise DateError("month")


def parse_date_cell(text: str) -> DateSpan | None:
    """Datum einer Datumszelle: wie ``find_date``; zusätzlich nur ein Tag («14.», «14») bzw. ein
    Monat fehlt - dann None (die Monats-Überschrift ergänzt ihn, ``parse_day_only``)."""
    return find_date(text)


def parse_day_only(text: str) -> tuple[int, frozenset[int]] | None:
    """«14.», «Sa 14.», «14» unter einer Monats-Überschrift: (Tag, Wochentage) oder None."""
    folded = fold(text, MAX_EXPRESSION_CHARS)[:MAX_EXPRESSION_CHARS]
    match = re.match(rf"^{_WD}(?P<d1>\d{{1,2}}){_ORD}(?=\s|$|,)", folded)
    if not match:
        return None
    day = int(match.group("d1"))
    if not 1 <= day <= 31:
        raise DateError("day")
    return day, _weekdays(match, "wd")


# Wörter, die nur eine Sprache kennt (für «di»/«do»): Deutsch bzw. Französisch/Italienisch
_GERMAN_ONLY_WORDS = frozenset({
    "mo", "mi", "fr", "so", "montag", "dienstag", "mittwoch", "donnerstag", "freitag", "samstag", "sonntag", "sonnabend",
    "die", "mit", "don", "fre", "son", "uhr", "marz", "mrz", "maerz", "juni", "juli", "oktober", "okt", "dezember", "dez", "bis", "ab",
})
_LATIN_ONLY_WORDS = frozenset({
    "lu", "me", "je", "ve", "lun", "mer", "jeu", "ven", "dim", "dom", "gio", "sab", "lundi", "mardi", "mercredi", "jeudi", "vendredi",
    "samedi", "dimanche", "lunedi", "martedi", "mercoledi", "giovedi", "venerdi", "sabato", "domenica", "heures", "ore",
    "mars", "avril", "juin", "juillet", "aout", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "dicembre", "decembre",
})
_AMBIGUOUS_SHORT = {"di": (1, 6), "do": (3, 6)}


def short_weekday_language(texts) -> str | None:
    """«de», wenn die Liste Deutsch ist (dann «di» = Dienstag, «do» = Donnerstag), «latin», wenn sie
    Französisch/Italienisch ist (dann Sonntag), sonst None (mehrdeutig bleibt mehrdeutig)."""
    words: set[str] = set()
    for text in texts:
        words.update(re.findall(r"[a-z]+", fold(text)))
    german, latin = bool(words & _GERMAN_ONLY_WORDS), bool(words & _LATIN_ONLY_WORDS)
    if german and not latin:
        return "de"
    if latin and not german:
        return "latin"
    return None


def narrow_weekdays(partial: PartialDate | None, language: str | None) -> PartialDate | None:
    if partial is None or language is None or partial.weekday_word not in _AMBIGUOUS_SHORT:
        return partial
    german, other = _AMBIGUOUS_SHORT[partial.weekday_word]
    days = frozenset({german if language == "de" else other})
    return PartialDate(partial.day, partial.month, partial.year, days, partial.weekday_word)


def parse_month_heading(text: str) -> tuple[int, int | None] | None:
    """Monats-Überschrift «März», «März 2027», «mars 2027», «03/2027»: (Monat, Jahr) oder None."""
    folded = fold(text, MAX_EXPRESSION_CHARS).strip(" :.-")
    match = re.fullmatch(rf"(?P<m>{_MONTH_ALT})\.?(?:\s+(?P<y>\d{{4}}))?", folded)
    if match:
        return MONTHS[match.group("m")], int(match.group("y")) if match.group("y") else None
    match = re.fullmatch(r"(?P<m>\d{1,2})[./](?P<y>\d{4})", folded)
    if match and 1 <= int(match.group("m")) <= 12:
        return int(match.group("m")), int(match.group("y"))
    return None


_YEAR_HINT = re.compile(r"(?<!\d)(20\d{2})(?:\s*/\s*(\d{2}|20\d{2}))?(?!\d)")


def year_hints(text: str) -> list[int]:
    """Jahre in einer Überschrift, einem Titel oder dem Dateinamen («Jahresprogramm 2027»,
    «Programm 2026/27» → [2026, 2027])."""
    result: list[int] = []
    for match in _YEAR_HINT.finditer(fold(text, MAX_EXPRESSION_CHARS)[:MAX_EXPRESSION_CHARS]):
        first = int(match.group(1))
        result.append(first)
        if match.group(2):
            second = int(match.group(2)) if len(match.group(2)) == 4 else 2000 + int(match.group(2))
            if second == first + 1:
                result.append(second)
    return result


# ── Uhrzeit ───────────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class TimeSpan:
    start: time | None
    end: time | None
    all_day: bool = False
    # Ende liegt am Folgetag («20–02 Uhr»)
    overnight: bool = False
    begin: int = 0
    stop: int = 0


_CLOCK = r"(?P<h{n}>\d{{1,2}})(?:(?:[:.h]|\s?h\s?)(?P<mi{n}>\d{{2}}))?\s*(?P<ap{n}>am|pm|a\.m\.|p\.m\.)?"
_UNIT = r"(?:\s*(?:uhr|h|heures?|ore|hrs?|o'clock))"
_TIME_RANGE = re.compile(
    rf"(?:(?P<rprefix>von|vom|de|dalle ore|dalle|from|ore)\s+)?{_CLOCK.format(n=1)}{_UNIT}?\s*(?:-|bis|a|alle|to|until|jusqu'a)\s*{_CLOCK.format(n=2)}{_UNIT}?(?![\d.])"
)
_TIME_SINGLE = re.compile(
    rf"(?:(?P<prefix>ab|um|ca\.?|des|a partir de|dalle|alle|ore|from|at|beginn|start)\s+)?{_CLOCK.format(n=1)}(?P<unit>{_UNIT})?(?![\d.])"
)
_TIME_UNTIL = re.compile(rf"(?:bis|jusqu'a|fino alle|until|till)\s+{_CLOCK.format(n=1)}{_UNIT}(?![\d.])")


def _clock(match: re.Match[str], n: int) -> time:
    g = match.groupdict()
    hours = int(g[f"h{n}"])
    minutes = int(g[f"mi{n}"]) if g.get(f"mi{n}") else 0
    meridiem = (g.get(f"ap{n}") or "").replace(".", "")
    if meridiem:
        if not 1 <= hours <= 12:
            raise ValueError("hour")
        hours = hours % 12 + (12 if meridiem == "pm" else 0)
    if hours == 24 and minutes == 0:
        hours = 0
    if not (0 <= hours <= 23 and 0 <= minutes <= 59):
        raise ValueError("clock")
    return time(hours, minutes)


def _has_clock_marker(match: re.Match[str], n: int) -> bool:
    g = match.groupdict()
    return bool(g.get(f"mi{n}") or g.get(f"ap{n}"))


def find_time(text: str, *, column: bool = False, prefolded: bool = False) -> TimeSpan | None:
    """Uhrzeit oder Zeitspanne im Text. Im freien Text braucht eine Zahl ein Zeichen, dass sie
    eine Uhrzeit ist («14 Uhr», «14:00», «14h», «ab 14», «2pm»); in einer Zeitspalte (``column``)
    genügt «14» bzw. «14-17»."""
    folded = (text if prefolded else fold(text, MAX_EXPRESSION_CHARS))[:MAX_EXPRESSION_CHARS]
    if _ALL_DAY.search(folded):
        found = _ALL_DAY.search(folded)
        return TimeSpan(None, None, all_day=True, begin=found.start(), stop=found.end())
    for match in _TIME_RANGE.finditer(folded):
        if match.start() > 0 and (folded[match.start() - 1].isalnum() or folded[match.start() - 1] in ".:/"):
            continue
        explicit = column or match.group("rprefix") or re.search(_UNIT, match.group(0)) or _has_clock_marker(match, 1) or _has_clock_marker(match, 2)
        if not explicit:
            continue
        try:
            start, end = _clock(match, 1), _clock(match, 2)
        except ValueError:
            continue
        # «2-5pm»: am/pm des Endes gilt für den Beginn
        if match.group("ap2") and not match.group("ap1") and int(match.group("h1")) <= 12:
            start = _clock_from(int(match.group("h1")), int(match.group("mi1") or 0), match.group("ap2"))
        return TimeSpan(start, end, overnight=end < start, begin=match.start(), stop=match.end())
    until = _TIME_UNTIL.search(folded)
    for match in _TIME_SINGLE.finditer(folded):
        if match.start() > 0 and (folded[match.start() - 1].isalnum() or folded[match.start() - 1] in ".:/-"):
            continue
        explicit = column or match.group("prefix") or match.group("unit") or _has_clock_marker(match, 1)
        if not explicit:
            continue
        if until is not None and until.start() <= match.start() < until.end():
            continue
        try:
            start = _clock(match, 1)
        except ValueError:
            continue
        end = None
        stop = match.end()
        if until is not None and until.start() >= match.end():
            try:
                end = _clock(until, 1)
                stop = until.end()
            except ValueError:
                end = None
        return TimeSpan(start, end, overnight=end is not None and end < start, begin=match.start(), stop=stop)
    if until is not None:
        try:
            return TimeSpan(None, _clock(until, 1), begin=until.start(), stop=until.end())
        except ValueError:
            return None
    return None


def _clock_from(hours: int, minutes: int, meridiem: str) -> time:
    meridiem = meridiem.replace(".", "")
    return time(hours % 12 + (12 if meridiem == "pm" else 0), minutes)


# ── Wiederholung ──────────────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Recurrence:
    """Regel einer Wiederholung. ``weekday`` 0 = Montag; ``interval_weeks`` 1 = jede Woche;
    ``nth`` = n-ter Wochentag im Monat (1-4, -1 = letzter), dann ist ``interval_weeks`` 0."""

    weekday: int | None
    interval_weeks: int = 1
    nth: int | None = None
    start: PartialDate | None = None
    end: PartialDate | None = None
    begin: int = 0
    stop: int = 0
    # Ausnahmen wie «ausser Schulferien» - die Regel bleibt, die Termine sind «unsicher»
    has_exception: bool = False


_NUMBER_WORDS = {
    "zwei": 2, "drei": 3, "vier": 4, "deux": 2, "trois": 3, "quatre": 4, "due": 2, "tre": 3, "quattro": 4,
    "two": 2, "three": 3, "four": 4, "other": 2, "second": 2,
}
_ORDINALS = {
    "1.": 1, "2.": 2, "3.": 3, "4.": 4, "erster": 1, "ersten": 1, "erste": 1, "zweiter": 2, "zweiten": 2, "dritten": 3, "vierten": 4,
    "letzten": -1, "letzter": -1, "premier": 1, "1er": 1, "deuxieme": 2, "2e": 2, "troisieme": 3, "3e": 3, "dernier": -1,
    "primo": 1, "secondo": 2, "terzo": 3, "quarto": 4, "ultimo": -1, "first": 1, "second": 2, "third": 3, "fourth": 4, "last": -1,
}
_FULL_WD_ALT = "|".join(sorted(_FULL_WEEKDAYS, key=len, reverse=True))
_SHORT_WD_ALT = "|".join(sorted(WEEKDAYS, key=len, reverse=True))
_ORD_ALT = "|".join(re.escape(word) for word in sorted(_ORDINALS, key=len, reverse=True))
_NUM_ALT = r"\d{1,2}|" + "|".join(_NUMBER_WORDS)

_RULES: list[tuple[str, re.Pattern[str]]] = [
    # jeden ersten Montag im Monat, le premier lundi du mois, il primo lunedi del mese, every first Monday of the month
    ("nth", re.compile(
        rf"\b(?:jeden|jede|jeweils am|am|chaque|le|tous les|ogni|il|every|on the)\s+(?P<ord>{_ORD_ALT})\s+(?P<wd>{_FULL_WD_ALT}|{_SHORT_WD_ALT})\.?\s+"
        r"(?:im monat|des monats|du mois|de chaque mois|del mese|di ogni mese|of the month|of each month|of every month)"
    )),
    # alle 2 Wochen am Dienstag / jeden zweiten Dienstag / toutes les 2 semaines / ogni 2 settimane / every 2 weeks / every other Tuesday
    ("weeks", re.compile(
        rf"\b(?:alle|toutes les|ogni|every)\s+(?P<n>{_NUM_ALT})\s+(?:wochen|woche|semaines|semaine|settimane|settimana|weeks|week)\b"
        rf"(?:\s+(?:am|le|il|on)?\s*(?P<wd>{_FULL_WD_ALT}|{_SHORT_WD_ALT})\b)?"
    )),
    ("every_nth_weekday", re.compile(
        rf"\b(?:jeden|jede|every|chaque|ogni)\s+(?P<n>zweiten|2\.|other|second|deuxieme|secondo)\s+(?P<wd>{_FULL_WD_ALT}|{_SHORT_WD_ALT})\b"
    )),
    ("biweekly", re.compile(
        r"\b(?:14-taglich|14-taegig|14-tagig|vierzehntaglich|zweiwochentlich|alle 14 tage|tous les 15 jours|tous les quinze jours|"
        r"ogni 15 giorni|ogni quindici giorni|ogni due settimane|biweekly|fortnightly|bi-weekly)\b"
        rf"(?:\s+(?:am|le|il|on)?\s*(?P<wd>{_FULL_WD_ALT}|{_SHORT_WD_ALT})\b)?"
    )),
    # jeden Dienstag, jeweils dienstags, chaque mardi, tous les mardis, ogni martedi, tutti i martedi, every Tuesday
    ("weekday", re.compile(
        rf"\b(?:jeden|jede|jeweils|immer|chaque|tous les|ogni|tutti i|every|each)\s+(?:am\s+)?(?P<wd>{_FULL_WD_ALT}|{_SHORT_WD_ALT})\b\.?"
    )),
    ("plural", re.compile(rf"\b(?P<wd>{'|'.join(_WEEKDAY_PLURALS)})\b")),
    # wöchentlich, chaque semaine, ogni settimana, weekly (Wochentag vom Startdatum)
    ("weekly", re.compile(
        rf"\b(?:wochentlich|woechentlich|jede woche|chaque semaine|toutes les semaines|hebdomadaire|ogni settimana|settimanale|weekly|every week)\b"
        rf"(?:\s+(?:am|le|il|on)?\s*(?P<wd>{_FULL_WD_ALT}|{_SHORT_WD_ALT})\b)?"
    )),
]
_FROM = re.compile(r"\b(?:ab|ab dem|ab am|vom|von|a partir du|a partir de|des le|dal|dalla|a partire dal|from|starting|starting on|start)\s+(?=\S)")
_UNTIL = re.compile(r"\b(?:bis|bis zum|bis am|bis und mit|jusqu'au|jusqu'a|fino al|fino a|until|till|through|thru|to)\s+(?=\S)")
_EXCEPTION = re.compile(r"\b(?:ausser|ausgenommen|ohne|nicht in den|sauf|hors|tranne|eccetto|except|excluding|not during)\b")
# Ausnahme-Satzteil bis zur nächsten Zahl bzw. zum nächsten Trennzeichen («ausser in den Schulferien»)
_EXCEPTION_PHRASE = re.compile(_EXCEPTION.pattern + r"[^,;|\d]*")


_GERMAN_SHORT = {"mo": 0, "di": 1, "mi": 2, "do": 3, "fr": 4, "sa": 5, "so": 6}


def _weekday_word(word: str | None, *, german: bool = False) -> int | None:
    if not word:
        return None
    if german and word in _GERMAN_SHORT:
        return _GERMAN_SHORT[word]
    if word in _FULL_WEEKDAYS:
        return _FULL_WEEKDAYS[word]
    days = WEEKDAYS.get(word)
    return next(iter(days)) if days and len(days) == 1 else None


def find_recurrence(text: str, *, prefolded: bool = False) -> Recurrence | None:
    """Wiederholungsregel im Text oder None. Start und Ende kommen aus «ab …» / «bis …» danach
    (bzw. davor); fehlt das Ende, ist ``end`` None - der Aufrufer fragt nach, er rät nie."""
    folded = (text if prefolded else fold(text, MAX_EXPRESSION_CHARS))[:MAX_EXPRESSION_CHARS]
    for kind, pattern in _RULES:
        match = pattern.search(folded)
        if not match:
            continue
        g = match.groupdict()
        german = bool(re.match(r"(?:jeden|jede|jeweils|immer|am|alle|wochentlich|14-taglich|vierzehntaglich)\b", match.group(0)))
        weekday = _weekday_word(g.get("wd"), german=german)
        interval, nth = 1, None
        if kind == "nth":
            nth = _ORDINALS[g["ord"]]
            interval = 0
        elif kind == "weeks":
            raw = g["n"]
            interval = int(raw) if raw.isdigit() else _NUMBER_WORDS[raw]
        elif kind in ("biweekly", "every_nth_weekday"):
            interval = 2
        if interval > 8 or (interval == 0 and nth is None):
            return None
        start = end = None
        for date_match in _date_after(folded, _FROM):
            start = date_match
            break
        for date_match in _date_after(folded, _UNTIL):
            end = date_match
            break
        return Recurrence(
            weekday=weekday, interval_weeks=interval, nth=nth, start=start, end=end,
            begin=match.start(), stop=match.end(), has_exception=bool(_EXCEPTION.search(folded)),
        )
    return None


def _date_after(folded: str, keyword: re.Pattern[str]):
    for match in keyword.finditer(folded):
        try:
            span = find_date(folded[match.end():match.end() + 40])
        except DateError:
            continue
        if span is not None and span.begin == 0:
            yield span.start


def expand(rule: Recurrence, start: date, end: date) -> list[date]:
    """Einzeltermine der Regel von ``start`` bis ``end`` (beide eingeschlossen). Höchstens
    ``MAX_SERIES_OCCURRENCES`` + 1 (der Aufrufer meldet «zu viele»)."""
    if end < start:
        return []
    result: list[date] = []
    if rule.nth is not None:
        if rule.weekday is None:
            return []
        year, month = start.year, start.month
        while len(result) <= MAX_SERIES_OCCURRENCES:
            candidate = _nth_weekday(year, month, rule.weekday, rule.nth)
            if candidate is not None and candidate > end:
                break
            if candidate is not None and candidate >= start:
                result.append(candidate)
            month += 1
            if month == 13:
                year, month = year + 1, 1
            if date(year, month, 1) > end:
                break
        return result
    weekday = rule.weekday if rule.weekday is not None else start.weekday()
    first = start + timedelta(days=(weekday - start.weekday()) % 7)
    step = timedelta(weeks=max(1, rule.interval_weeks))
    current = first
    while current <= end and len(result) <= MAX_SERIES_OCCURRENCES:
        result.append(current)
        current += step
    return result


def _nth_weekday(year: int, month: int, weekday: int, nth: int) -> date | None:
    days = [day for day in range(1, calendar.monthrange(year, month)[1] + 1) if date(year, month, day).weekday() == weekday]
    if nth == -1:
        return date(year, month, days[-1])
    return date(year, month, days[nth - 1]) if 1 <= nth <= len(days) else None


@dataclass
class LineParts:
    """Zerlegte Zeile: was nicht Datum/Zeit/Regel ist, in Textstücken (Titel, Ort, Rest)."""

    date: DateSpan | None = None
    time: TimeSpan | None = None
    recurrence: Recurrence | None = None
    texts: list[str] = field(default_factory=list)
    date_error: str | None = None


_SEGMENT_SPLIT = re.compile("\\s*(?:\t|\\s\\|\\s|;|,\\s|\\s-\\s|\\s\u2013\\s|\\s\u2014\\s)\\s*")


def split_line(text: str) -> LineParts:
    """Datum, Uhrzeit, Wiederholung und Textstücke einer freien Zeile («Sa 14.3. Waldweihnacht
    14–17 Uhr Pfarreiheim»). Die Textstücke behalten die Originalschreibweise."""
    original = " ".join(str(text or "").split())[:MAX_EXPRESSION_CHARS]
    folded, origin = fold_with_map(original)
    folded = folded[:MAX_EXPRESSION_CHARS]
    parts = LineParts()
    cuts: list[tuple[int, int]] = []
    try:
        parts.date = find_date(folded, prefolded=True)
    except DateError as exc:
        parts.date_error = str(exc)
    recurrence = find_recurrence(folded, prefolded=True)
    if recurrence is not None:
        parts.recurrence = recurrence
        cuts.append((recurrence.begin, recurrence.stop))
        for keyword in (_FROM, _UNTIL):
            for match in keyword.finditer(folded):
                try:
                    span = find_date(folded[match.end():match.end() + 40], prefolded=True)
                except DateError:
                    span = None
                if span is not None and span.begin == 0:
                    cuts.append((match.start(), match.end() + span.stop))
                    break
        if parts.date is not None and any(begin <= parts.date.begin < stop for begin, stop in cuts):
            parts.date = None
        exception = _EXCEPTION_PHRASE.search(folded)
        if exception is not None:
            cuts.append((exception.start(), exception.end()))
    if parts.date is not None:
        cuts.append((parts.date.begin, parts.date.stop))
    parts.time = find_time(_mask(folded, cuts), prefolded=True)
    if parts.time is not None:
        cuts.append((parts.time.begin, parts.time.stop))
    remaining: list[str] = []
    position = 0
    for begin, stop in sorted(cuts):
        if begin > position:
            remaining.append(original[origin[position]:origin[begin]])
        position = max(position, stop)
    if position < len(folded):
        remaining.append(original[origin[position]:])
    for chunk in remaining:
        for piece in _SEGMENT_SPLIT.split(chunk):
            cleaned = piece.strip(" ,;:|-\u2013\u2014/()")
            if cleaned and not re.fullmatch(r"[\W\d_]+", cleaned):
                parts.texts.append(cleaned)
    return parts


def _mask(text: str, cuts: list[tuple[int, int]]) -> str:
    chars = list(text)
    for begin, stop in cuts:
        for index in range(begin, min(stop, len(chars))):
            chars[index] = " "
    return "".join(chars)
