"""Abschluss-Check Stufe 1: Textregeln Deutsch, rein lokal (hocX 1.18, D2; Konzept §8).

Ohne KI, ohne neue Abhängigkeit, ohne Datenbank: die Funktionen hier bekommen Text und einen kleinen
Kontext (Sitzungsdatum, bekannte Personen, bestehende Pendenzen und Termine) und liefern Treffer.
Dieselben Funktionen laufen im Dienst und im Messtest gegen den Testkorpus
(``tests/fixtures/close_check/corpus.json``, ``tests/test_close_check_corpus.py``).

Grundsatz «lieber etwas übersehen als falsch melden» (§8):

- **Termin** (``text_event``): Datum (CH-Formen «14.3.», «14.03.2027», «Samstag, 14. März», relativ
  «nächsten Samstag», «morgen» ab Sitzungsdatum) **plus** Uhrzeit, Ort oder Anlasswort; das Datum liegt
  nach dem Sitzungsdatum; kein verknüpfter oder eigener Termin an diesem Tag. Gibt es an diesem Tag schon
  einen Termin der Organisation, heisst der Vorschlag «verknüpfen». Nie gemeldet: Fristen («bis 14.3.»),
  Vergangenes, Absagen, Geburtstage, Fragen.
- **Pendenz** (``text_todo``): bekannte Person **plus** Handlungsverb oder Zuweisung («→ Lea»,
  «(Lea, bis …)») **plus** Frist oder «bis». Gibt es eine ähnliche Pendenz, wird nichts gemeldet.
- **Vertraulich** (``text_confidential``): starkes Wort (Gesundheit, Disziplin, Konflikt, Finanzen
  einzelner Personen) **plus** Personenbezug im selben Satz; nur leise und nur bis Stufe «intern».
- **Kontaktdaten** (``contacts_in_text``): Muster aus ANON (E-Mail, Telefon, IBAN, AHV, Adresse mit
  Wohnbezug), nur bis Stufe «intern», ohne die Angaben der Organisation selbst.
- **Platzhalter** (``placeholder_text``) und **«siehe Anhang» ohne Anhang** (``attachment_missing``).

Jahreswechsel: ein Datum ohne Jahr gehört ins Jahr der Sitzung; liegt es dann mehr als
``ROLLOVER_DAYS`` vor der Sitzung, ins nächste Jahr («14.1.» in einer Dezember-Sitzung). 29.2. nur in
Schaltjahren. Zeitzone: es zählt nur das Kalenderdatum der Sitzung (CH), keine Uhrzeit.
"""
from __future__ import annotations

import calendar
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta

from app.claude_access.anon import _ADDRESS, _PLACE
from app.claude_access.anon_lexicon import ARTICLES, COMMON_WORD_NAMES
from app.claude_access.masking import _AHV, _EMAIL, _IBAN, _PHONE_CH, _PHONE_INTL, MIN_PART_LENGTH
from app.services.close_check.rules import THRESHOLDS

ROLLOVER_DAYS = 180
# Weiter als so viele Tage nach der Sitzung ist eher ein Tippfehler oder eine Jahresplanung
MAX_FUTURE_DAYS = 730
EXCERPT_CHARS = 160
MAX_SENTENCE_CHARS = 600


# ── Eingaben und Treffer ──────────────────────────────────────────────────


@dataclass(frozen=True)
class Person:
    """Bekannte Person (Konto des Mandanten). ``ref`` ist die öffentliche ID (bzw. Korpus-ID)."""

    ref: str
    first: str = ""
    last: str = ""
    display: str = ""
    nickname: str = ""


@dataclass(frozen=True)
class TextBlock:
    block_ref: str
    text: str
    element_ref: str | None = None


@dataclass(frozen=True)
class TextContext:
    protocol_date: date
    people: tuple[Person, ...] = ()
    # Titel bestehender Pendenzen (dieses Protokoll und offene der Organisation): ähnlich → nichts melden
    existing_todos: tuple[str, ...] = ()
    # Daten verknüpfter bzw. eigener Termine (Sitzung, nächste Sitzung, im Protokoll verknüpft)
    known_event_dates: frozenset[date] = frozenset()
    # Weitere Termine der Organisation je Tag (öffentliche ID) → Vorschlag «verknüpfen»
    events_by_date: dict[date, tuple[str, ...]] = field(default_factory=dict)
    # Wirksame Stufe des Protokolls (0 öffentlich, 1 intern, 2 vertraulich)
    level: int = 1
    # Kontaktangaben der Organisation selbst (normalisiert): nie als Personendaten melden
    org_contacts: frozenset[str] = frozenset()
    # Das Protokoll hat Anhänge (Bilder, Dateien, Links)
    has_attachments: bool = False


@dataclass(frozen=True)
class TextHit:
    rule: str
    block_ref: str
    element_ref: str | None
    sentence: str
    confidence: float
    signals: tuple[str, ...]
    prefill: dict
    action: str


# ── Normalisieren ─────────────────────────────────────────────────────────


def fold(value: str) -> str:
    """Klein, ohne Akzente (ä → a), für Vergleiche."""
    return "".join(char for char in unicodedata.normalize("NFKD", value or "") if not unicodedata.combining(char)).casefold()


# Begrenzt und ohne verschachtelte Klammern: lineare Laufzeit auch bei «[[[[…» (Security-Review 1.18)
_MD_LINK = re.compile(r"!?\[([^\[\]\n]{0,500})\]\(([^()\s]{0,2000})\)")
_MD_MARKS = re.compile(r"(\*\*|__|~~|`)")
_MD_PREFIX = re.compile(r"^\s{0,6}(?:#{1,6}\s+|>\s*|[-*+•]\s+(?:\[[ xX]\]\s+)?|\d{1,3}[.)]\s+)")
_SPACES = re.compile(r"[ \t ]+")
_CONTROL = re.compile(r"[\u0000-\u0008\u000b-\u001f\u007f​-‏‪-‮⁦-⁩]")


def clean_text(text: str | None) -> str:
    """Markdown grob entfernen, Zeilen behalten (eine Zeile = mindestens ein Satz)."""
    value = _CONTROL.sub("", unicodedata.normalize("NFC", (text or "")[:MAX_BLOCK_CHARS]))
    value = _MD_LINK.sub(r"\1", value)
    value = _MD_MARKS.sub("", value)
    lines = [_SPACES.sub(" ", _MD_PREFIX.sub("", line)).strip() for line in value.splitlines()]
    return "\n".join(line for line in lines if line)


def has_link(text: str | None) -> bool:
    value = (text or "")[:MAX_BLOCK_CHARS]
    return bool(_MD_LINK.search(value) or re.search(r"https?://\S", value))


# Abkürzungen, nach deren Punkt kein Satz endet
_ABBREVIATIONS = frozenset({
    "sa", "so", "mo", "di", "mi", "do", "fr", "z.b", "bzw", "ca", "nr", "tel", "inkl", "evtl", "usw", "etc", "jan", "feb",
    "mär", "apr", "jun", "jul", "aug", "sep", "sept", "okt", "nov", "dez", "st", "str", "hr", "dr", "prof", "u.a", "d.h",
    "vgl", "ggf", "bspw", "min", "max", "std", "gem", "lt", "resp", "allg", "abt", "präs", "vors", "s", "u", "z", "ev",
    "fam", "geb", "jg", "mind", "zzgl", "exkl", "rp", "fr", "chf", "pers", "akt", "insb", "u.ä", "o.ä",
})
# Typische Satzanfänge: nach «14.3.» gefolgt von einem dieser Wörter beginnt ein neuer Satz
_SENTENCE_STARTERS = frozenset({
    "der", "die", "das", "den", "dem", "ein", "eine", "wir", "es", "er", "sie", "ich", "man", "am", "im", "bitte", "danach",
    "dann", "alle", "neu", "zudem", "auch", "für", "nächste", "nächster", "nächstes", "danke", "leider", "somit", "dabei",
    "dazu", "ab", "bis", "ausserdem", "weiter", "weitere", "zum", "zur", "beim", "mit", "kein", "keine", "wer", "was",
    "wann", "wo", "wie", "this", "unser", "unsere", "jede", "jeder", "alles", "nun", "jetzt", "anschliessend",
})
# Treffer beginnt nur am Anfang einer Folge von Satzzeichen (sonst quadratisch bei «.....»)
_BOUNDARY = re.compile(r"(?<![.!?])[.!?]+[\"»“”)]*\s+")
# Obergrenzen der Eingabe (Rest wird nicht geprüft): je Block und je Prüfung
MAX_BLOCK_CHARS = 100_000
MAX_TOTAL_CHARS = 500_000


def sentences(text: str) -> list[str]:
    """Sätze eines bereinigten Blocktexts. Punkt nach Zahl (Datum «14.3.») oder Abkürzung trennt nicht."""
    result: list[str] = []
    for line in clean_text(text).split("\n"):
        start = 0
        for match in _BOUNDARY.finditer(line):
            before = line[start:match.start()].rsplit(" ", 1)[-1]
            token = before.strip("([«\"").lower()
            following = line[match.end():].split(" ", 1)[0].strip("«\"(")
            date_end = token[-1:].isdigit() and (
                match.group(0).startswith("..") or (following[:1].isupper() and following.lower() in _SENTENCE_STARTERS)
            )
            if match.group(0).startswith(".") and not date_end and (token[-1:].isdigit() or token in _ABBREVIATIONS or len(token) <= 1):
                continue
            piece = line[start:match.end()].strip()
            if piece:
                result.append(piece)
            start = match.end()
        rest = line[start:].strip()
        if rest:
            result.append(rest)
    return [sentence[:MAX_SENTENCE_CHARS] for sentence in result]


def excerpt(sentence: str) -> str:
    value = sentence.strip()
    return value if len(value) <= EXCERPT_CHARS else value[: EXCERPT_CHARS - 1].rstrip() + "…"


# ── Datum und Uhrzeit ─────────────────────────────────────────────────────

_MONTHS = {
    "januar": 1, "jan": 1, "jänner": 1, "janner": 1, "februar": 2, "feb": 2, "märz": 3, "mär": 3, "maerz": 3, "marz": 3,
    "april": 4, "apr": 4, "mai": 5, "juni": 6, "jun": 6, "juli": 7, "jul": 7, "august": 8, "aug": 8, "september": 9,
    "sept": 9, "sep": 9, "oktober": 10, "okt": 10, "november": 11, "nov": 11, "dezember": 12, "dez": 12,
}
_WEEKDAYS = {
    "montag": 0, "dienstag": 1, "mittwoch": 2, "donnerstag": 3, "freitag": 4, "samstag": 5, "sonntag": 6,
    "mo": 0, "di": 1, "mi": 2, "do": 3, "fr": 4, "sa": 5, "so": 6,
}
_MONTH_RE = "|".join(sorted(_MONTHS, key=len, reverse=True))
_WEEKDAY_LONG = "montag|dienstag|mittwoch|donnerstag|freitag|samstag|sonntag"
_WEEKDAY_RE = _WEEKDAY_LONG + "|mo|di|mi|do|fr|sa|so"

_NUMERIC_DATE = re.compile(r"(?<![\d.])(?P<d>[0-3]?\d)\.\s?(?P<m>[01]?\d)\.(?:\s?(?P<y>(?:19|20)\d{2}|\d{2})(?![\d.]))?(?![\d])")
_ISO_DATE = re.compile(r"(?<![\d-])(?P<y>20\d{2})-(?P<m>[01]\d)-(?P<d>[0-3]\d)(?![\d-])")
_TEXT_DATE = re.compile(r"(?<![\d])(?P<d>[0-3]?\d)\.?\s*(?P<mn>" + _MONTH_RE + r")\.?(?:\s+(?P<y>(?:19|20)\d{2}))?(?![\wäöü])", re.IGNORECASE)
_RELATIVE_WEEKDAY = re.compile(
    r"\b(?P<q>nächste[nmrs]?|naechste[nmrs]?|kommende[nmrs]?|diese[nmrs]?|am)\s+(?P<wd>" + _WEEKDAY_LONG + r")(?:s)?\b", re.IGNORECASE
)
_TOMORROW = re.compile(r"\b(?P<w>übermorgen|morgen)\b")
_END_OF = re.compile(r"\bEnde\s+(?:des\s+)?(?P<what>Monats?|Woche|Jahr(?:es)?|" + _MONTH_RE + r")\b", re.IGNORECASE)
# Frist: Datum direkt nach «bis», «spätestens», «per», «Frist», «Abgabe», «Anmeldeschluss» …
_DEADLINE_BEFORE = re.compile(
    r"(?:\bbis(?:\s+(?:zum|am|spätestens|ende))?|\bspätestens(?:\s+(?:am|bis))?|\bper|\bFrist(?:\s*:)?|\bAbgabe(?:\s*:)?|"
    r"\bAnmeldeschluss(?:\s*:)?|\bAnmeldung\s+bis|\bEinsendeschluss(?:\s*:)?|\bvor\s+dem|\bdeadline(?:\s*:)?)"
    r"(?:\s+den)?(?:\s+(?:" + _WEEKDAY_RE + r")\.?,?)?\s*$",
    re.IGNORECASE,
)
# Nummern von Traktanden, Artikeln und Versionen sind keine Daten («Traktandum 4.2.»)
_NOT_DATE_BEFORE = re.compile(r"(?:\bTraktand\w*|\bZiffer|\bPunkt|\bArt\.|\bAbs\.|\bKapitel|§|\bNr\.|\bVersion|\bTrakt\.)\s*$", re.IGNORECASE)

_TIME = re.compile(
    r"(?<![\d.:])(?:(?P<h>[01]?\d|2[0-3]):(?P<m>[0-5]\d)(?:\s*(?:Uhr|h)\b)?"
    r"|(?P<h2>[01]?\d|2[0-3])\.(?P<m2>[0-5]\d)\s*(?:Uhr|h)\b"
    r"|(?P<h3>[01]?\d|2[0-3])\s*(?:Uhr|h)(?:\s*(?P<m3>[0-5]\d))?\b"
    r"|(?<=\bum\s)(?P<h4>[01]?\d|2[0-3])[.](?P<m4>[0-5]\d)\b)(?![\d])"
)


@dataclass(frozen=True)
class DateMention:
    start: int
    end: int
    value: date
    kind: str  # abs | rel | weekday | end
    deadline: bool


def _year_for(day: int, month: int, protocol_date: date) -> date | None:
    """Jahr der Sitzung; liegt das Datum dann mehr als ``ROLLOVER_DAYS`` zurück, das nächste Jahr. Gibt
    es den Tag im Jahr der Sitzung nicht (29.2. ausserhalb eines Schaltjahrs), ist es kein Datum."""
    try:
        candidate = date(protocol_date.year, month, day)
    except ValueError:
        return None
    if candidate >= protocol_date - timedelta(days=ROLLOVER_DAYS):
        return candidate
    try:
        return date(protocol_date.year + 1, month, day)
    except ValueError:
        return None


def _explicit(day: int, month: int, year: str | None, protocol_date: date) -> date | None:
    if year is None:
        return _year_for(day, month, protocol_date)
    full = int(year) + (2000 if len(year) == 2 else 0)
    try:
        return date(full, month, day)
    except ValueError:
        return None


def _next_weekday(protocol_date: date, weekday: int) -> date:
    delta = (weekday - protocol_date.weekday()) % 7
    return protocol_date + timedelta(days=delta or 7)


def _last_day(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def find_dates(sentence: str, protocol_date: date) -> list[DateMention]:
    """Alle Datumsangaben eines Satzes mit Lage (für Ausschnitte) und ob sie als Frist stehen."""
    found: list[DateMention] = []
    taken: list[tuple[int, int]] = []

    def add(start: int, end: int, value: date | None, kind: str) -> None:
        if value is None or any(start < b and end > a for a, b in taken):
            return
        if _NOT_DATE_BEFORE.search(sentence[max(0, start - 14):start]):
            return
        taken.append((start, end))
        deadline = bool(_DEADLINE_BEFORE.search(sentence[max(0, start - 24):start]))
        found.append(DateMention(start, end, value, kind, deadline))

    for match in _ISO_DATE.finditer(sentence):
        try:
            add(match.start(), match.end(), date(int(match["y"]), int(match["m"]), int(match["d"])), "abs")
        except ValueError:
            continue
    for match in _TEXT_DATE.finditer(sentence):
        month = _MONTHS.get(match["mn"].lower())
        day = int(match["d"])
        if month and 1 <= day <= 31:
            add(match.start(), match.end(), _explicit(day, month, match["y"], protocol_date), "abs")
    for match in _NUMERIC_DATE.finditer(sentence):
        day, month = int(match["d"]), int(match["m"])
        if 1 <= day <= 31 and 1 <= month <= 12:
            add(match.start(), match.end(), _explicit(day, month, match["y"], protocol_date), "abs")
    for match in _RELATIVE_WEEKDAY.finditer(sentence):
        weekday = _WEEKDAYS[match["wd"].lower()]
        # «Samstag, 14. März»: das ausgeschriebene Datum gilt (schon erfasst, überlappt nicht) - hier
        # nur, wenn direkt danach kein Datum folgt
        tail = sentence[match.end():match.end() + 16]
        if _NUMERIC_DATE.match(tail.lstrip(", ")) or _TEXT_DATE.match(tail.lstrip(", ")):
            continue
        kind = "weekday" if match["q"].lower() == "am" else "rel"
        add(match.start(), match.end(), _next_weekday(protocol_date, weekday), kind)
    for match in _TOMORROW.finditer(sentence):
        add(match.start(), match.end(), protocol_date + timedelta(days=2 if match["w"] == "übermorgen" else 1), "rel")
    for match in _END_OF.finditer(sentence):
        what = match["what"].lower()
        if what.startswith("monat"):
            value = _last_day(protocol_date.year, protocol_date.month)
        elif what == "woche":
            value = protocol_date + timedelta(days=6 - protocol_date.weekday())
        elif what.startswith("jahr"):
            value = date(protocol_date.year, 12, 31)
        else:
            month = _MONTHS[what]
            year = protocol_date.year if _last_day(protocol_date.year, month) >= protocol_date - timedelta(days=ROLLOVER_DAYS) else protocol_date.year + 1
            value = _last_day(year, month)
        add(match.start(), match.end(), value, "end")
    found.sort(key=lambda mention: mention.start)
    return found


def find_time(sentence: str) -> str | None:
    """Erste Uhrzeit als ``HH:MM`` (14 Uhr, 14:30, 14.30 Uhr, 9h30, um 14.30)."""
    for match in _TIME.finditer(sentence):
        hour = match["h"] or match["h2"] or match["h3"] or match["h4"]
        minute = match["m"] or match["m2"] or match["m3"] or match["m4"] or "00"
        # «2 h» als Dauer («dauert 2 h») ist keine Uhrzeit
        if match["h3"] and re.search(r"\b(?:dauer\w*|ca\.?|etwa|rund|während|für|max\.?)\s*$", sentence[:match.start()], re.IGNORECASE):
            continue
        return f"{int(hour):02d}:{int(minute):02d}"
    return None


# ── Wortlisten ────────────────────────────────────────────────────────────

_EVENT_WORDS = frozenset({
    "sitzung", "versammlung", "gv", "generalversammlung", "hauptversammlung", "mitgliederversammlung", "elternabend",
    "infoabend", "informationsabend", "lager", "ausflug", "waldputzete", "putzete", "fest", "feier", "apéro", "apero",
    "training", "spiel", "turnier", "match", "probe", "hauptprobe", "konzert", "übung", "höck", "hock", "anlass", "treffen",
    "workshop", "kurs", "weekend", "wanderung", "aufführung", "chilbi", "markt", "grillabend", "papiersammlung",
    "helfereinsatz", "einsatz", "schnuppertag", "besichtigung", "jubiläum", "eröffnung", "retraite", "klausur",
    "nachtessen", "brunch", "zmorge", "sporttag", "turnfest", "skitag", "theater", "vorstellung", "gottesdienst",
    "abschlussfeier", "weihnachtsfeier", "chlausabend", "lotto", "flohmarkt", "kuchenverkauf", "standaktion", "auftritt",
    "heimspiel", "auswärtsspiel", "elternrat", "vorstandssitzung", "leitersitzung", "elterngespräch", "fondue", "znacht",
    "grillplausch", "spielnachmittag", "anlässe", "event", "lagerstart", "rückreise", "abreise", "abfahrt",
})
_EVENT_SUFFIXES = ("lager", "fest", "feier", "turnier", "training", "sitzung", "versammlung", "ausflug", "putzete", "probe",
                   "konzert", "markt", "aktion", "einsatz", "wanderung", "weekend", "höck", "abend", "essen", "plausch",
                   "nachmittag", "spiel", "treffen", "anlass", "übung", "kurs")
# Endet auf einem Suffix, ist aber kein Anlass
_NOT_EVENT = frozenset({"abend", "feierabend", "beispiel", "zuspiel", "vorabend", "wechselkurs", "zusammenspiel",
                        "mittagessen", "beitragsaktion"})
_PLACE_WORDS = frozenset({
    "turnhalle", "mehrzweckhalle", "halle", "saal", "gemeindesaal", "pfadiheim", "pfarreiheim", "clubhaus", "klubhaus",
    "vereinslokal", "restaurant", "bahnhof", "schulhaus", "aula", "waldhütte", "hütte", "kirche", "kirchgemeindehaus",
    "sportplatz", "stadion", "badi", "schwimmbad", "eisbahn", "dorfplatz", "gemeindehaus", "rathaus", "zentrum",
    "scheune", "treffpunkt", "probelokal", "proberaum", "lagerhaus", "zeltplatz", "lagerplatz", "pfadilokal", "jugendraum",
    "singsaal", "zuhause", "musikschule", "kantonsschule", "festzelt", "festhütte", "hallenbad", "sporthalle",
    "kirchgemeindesaal", "pfarrsaal", "café", "cafe", "beiz", "gasthof", "parkplatz",
})
_PAST = re.compile(r"\b(?:war|waren|wurde|wurden|hatte|hatten|fand|fanden|gewesen|stattgefunden|durchgeführt|"
                   r"abgeschlossen|besucht|teilgenommen|gab es)\b", re.IGNORECASE)
# Pendenzen zusätzlich: Perfekt («Lea hat die Zelte organisiert»)
_PAST_TODO = re.compile(r"\b(?:hat|haben)\b", re.IGNORECASE)
_MOVED = re.compile(r"\bverschoben\b|\bneu\s+am\b|\bneu\s+auf\b", re.IGNORECASE)
_CANCEL = re.compile(r"\b(?:kein|keine|keinen|fällt|fallen|entfällt|entfallen|abgesagt|gestrichen|ausfallen|fiel)\b", re.IGNORECASE)
_NOT_EVENT_CONTEXT = re.compile(r"\b(?:Geburtstag\w*|geb\.|Jahrgang|Rechnung\w*|Zahlung\w*|Ferien|Urlaub|bezahlt|"
                                r"Anmeldeschluss|Frist|Einsendeschluss|Abgabetermin|gültig|gilt|gelten|Rücksendung)\b", re.IGNORECASE)

_VERBS = re.compile(
    r"\b(?:organisiert|organisieren|übernimmt|übernehmen|kümmert|kümmern|macht|machen|erledigt|erledigen|klärt|klären|"
    r"fragt|fragen|schreibt|schreiben|schickt|schicken|sendet|senden|bestellt|bestellen|kauft|kaufen|besorgt|besorgen|"
    r"reserviert|reservieren|bucht|buchen|plant|planen|bereitet|bereiten|erstellt|erstellen|prüft|prüfen|kontaktiert|"
    r"kontaktieren|ruft|rufen|meldet|melden|informiert|informieren|holt|holen|bringt|bringen|druckt|drucken|verschickt|"
    r"verschicken|aktualisiert|aktualisieren|überarbeitet|überarbeiten|entwirft|entwerfen|sucht|suchen|koordiniert|"
    r"koordinieren|bezahlt|bezahlen|zahlt|lädt|laden|verteilt|verteilen|sammelt|sammeln|räumt|räumen|putzt|putzen|stellt|"
    r"stellen|nimmt|nehmen|leitet|leiten|gestaltet|gestalten|repariert|reparieren|flickt|flicken|richtet|richten|mailt|"
    r"telefoniert|reicht|reichen|erinnert|erinnern|backt|backen|kocht|kochen|fährt|fahren|transportiert|zuständig|"
    r"verantwortlich|soll|sollen|muss|müssen|wird|werden|übernimmt|beantragt|beantragen|verschickt|aufräumen|räumt|"
    r"verfasst|verfassen|schaut|schauen|besorgt|abklären|klärt|anfragen|einholt|einholen|holt|zusammenstellen|stellt)\b",
    re.IGNORECASE,
)
_ASSIGN = re.compile(r"(?:→|->|=>)\s*$")
_TODO_STOP = re.compile(r"\b(?:Ferien|Urlaub|abwesend|Abwesenheit|verreist|Militär|Zivildienst|krank|Geburtstag|gratuliert|"
                        r"dankt|bedankt|Applaus|Dank|nicht|nichts|keine|kein|erledigt\s*\.)\b|[✓✔☑]", re.IGNORECASE)
_BIS = re.compile(r"\b(?:bis|spätestens|Frist)\b", re.IGNORECASE)

_STRONG = re.compile(
    r"\b(?:krank|kranke[nrs]?|Krankheit\w*|erkrankt\w*|Erkrankung\w*|Arzt|Ärztin|Arztbesuch\w*|Arztzeugnis\w*|Spital|"
    r"Spitalaufenthalt\w*|im\s+Spital|Klinik|Diagnose\w*|Therapie\w*|Operation|operiert|Unfall|verunfallt|verletzt\w*|"
    r"Verletzung\w*|gebrochen\w*|Beinbruch|Armbruch|Gehirnerschütterung|Medikament\w*|psychisch\w*|Depression\w*|depressiv\w*|"
    r"Burn-?out|schwanger|Schwangerschaft|Krebs|Chemotherapie|Epilepsie|Diabetes|ADHS|Autismus|Essstörung|Suizid\w*|"
    r"Alkoholproblem\w*|Verwarnung\w*|verwarnt|Verweis|Abmahnung\w*|Disziplinar\w*|Ausschluss|ausgeschlossen|suspendiert|"
    r"Suspendierung|Polizei|Strafanzeige|gestohlen|Diebstahl|Sanktion\w*|Streit|gestritten|Konflikt\w*|Mobbing|gemobbt|"
    r"Belästigung\w*|belästigt|Übergriff\w*|Vorwurf|Vorwürfe|beleidigt|Beleidigung\w*|bedroht|Drohung\w*|Gewalt|Schulden|"
    r"Betreibung\w*|Lohn|Gehalt|Sozialhilfe|Beitragserlass|Härtefall|Zahlungsschwierigkeiten|finanzielle\s+Schwierigkeiten|"
    r"Privatkonkurs|Ratenzahlung)\b",
    re.IGNORECASE,
)
# Krank gemeldet (Abwesenheit) ist kein vertraulicher Inhalt, nur «krank» allein in diesem Zusammenhang
_SICK_ABSENT = re.compile(r"\b(?:entschuldigt|abgemeldet|abwesend|konnte(?:n)?\s+nicht|fehlt(?:e|en)?|nicht\s+dabei)\b", re.IGNORECASE)
# Allgemeine Zusammenhänge mit starkem Wort ohne Bezug auf eine Person
_GENERIC_CONFIDENTIAL = re.compile(
    r"\b(?:Unfallversicherung|Versicherung|Erste[- ]Hilfe|Nothilfe|Samariter|Kurs|Notfallblatt|Notfallnummer|"
    r"Präventions\w*|Leitfaden|Konzept|Merkblatt|Hygiene|Konfliktlösung|Streitschlichtung)\b",
    re.IGNORECASE,
)
_ROLE_NOUNS = re.compile(
    r"\b(?:Kind|Kinder|Mitglied|Teilnehmer(?:in)?|Leiter(?:in)?|Spieler(?:in)?|Schüler(?:in)?|Trainer(?:in)?|Junior(?:in)?|"
    r"Sänger(?:in)?|Mutter|Vater|Elternteil|Wölfli|Pfader|Pfaderin|Helfer(?:in)?|Mitarbeiter(?:in)?|Kassier(?:in)?|"
    r"Präsident(?:in)?|Aktuar(?:in)?|Lehrer(?:in)?)\b"
)

_PLACEHOLDER = re.compile(r"(?<![\w])(?:TODO|FIXME|TBD|tbd|XXX|xxx+|Xxx)(?![\w])|\?{3,}|\[(?:\.\.\.|…)\]|\.\.\.\s*$")
_ATTACHMENT = re.compile(
    r"\b(?:siehe|s\.|vgl\.)\s+(?:(?:im|in\s+der|die|den|das)\s+)?(?:Anhang|Anhänge|Beilage|Beilagen|Anlage|Anlagen)\b"
    r"|\b(?:im|als)\s+Anhang\b|\bin\s+der\s+Beilage\b|\bbeiliegend\w*\b|\bangehängt\w*\b",
    re.IGNORECASE,
)
_ATTACHMENT_ELSEWHERE = re.compile(r"\b(?:Statuten|Reglement\w*|Vertrag\w*|Gesetz\w*|Verordnung|Mail|E-Mail|Einladung)\b", re.IGNORECASE)
_HOME = re.compile(r"\b(?:wohnt|wohnhaft|Adresse|Wohnadresse|zügelt|umgezogen|neue\s+Anschrift|Anschrift|Wohnort)\b", re.IGNORECASE)
_GENERIC_MAILBOX = frozenset({
    "info", "kontakt", "contact", "sekretariat", "praesident", "praesidium", "präsident", "admin", "office", "mail",
    "verein", "vorstand", "kasse", "kassier", "anmeldung", "noreply", "no-reply", "hallo", "hello", "post", "team",
    "leitung", "redaktion", "support", "webmaster",
})


def _words(value: str) -> list[str]:
    return re.findall(r"[\wäöüÄÖÜéèàß'-]+", value)


def _event_word(sentence: str) -> str | None:
    for word in _words(sentence):
        low = word.lower()
        if low in _NOT_EVENT:
            continue
        if low in _EVENT_WORDS or (len(low) > 6 and low.endswith(_EVENT_SUFFIXES) and not low.endswith("tag")):
            return word
    return None


def _place_word(sentence: str) -> str | None:
    for word in _words(sentence):
        if word.lower() in _PLACE_WORDS:
            return word
    if _ADDRESS.search(sentence) or _PLACE.search(sentence) or re.search(r"\bbei\s+[A-ZÄÖÜ]\w+\s+(?:zuhause|zu\s+Hause|daheim)\b", sentence):
        return "address"
    return None


# ── Personen ──────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class PersonIndex:
    pattern: re.Pattern[str] | None
    by_variant: dict[str, str]

    @classmethod
    def build(cls, people: Iterable[Person]) -> PersonIndex:
        variants: dict[str, str] = {}
        nicknames: list[tuple[str, str]] = []
        for person in people:
            first, last, display = (person.first or "").strip(), (person.last or "").strip(), (person.display or "").strip()
            for value in (display, f"{first} {last}".strip(), first, last):
                if len(value) >= MIN_PART_LENGTH and value[:1].isupper():
                    variants.setdefault(value, person.ref)
            if len((person.nickname or "").strip()) >= MIN_PART_LENGTH:
                nicknames.append((person.nickname.strip(), person.ref))
        for nickname, ref in nicknames:
            variants.setdefault(nickname, ref)
        if not variants:
            return cls(None, {})
        alternatives = sorted(variants, key=len, reverse=True)
        # Gross geschrieben wie im Text (deutsche Nomen sind ohnehin gross): Gross/klein exakt
        pattern = re.compile(r"(?<![\wäöüÄÖÜ])(" + "|".join(re.escape(name) for name in alternatives) + r")(?![\wäöüÄÖÜ])")
        return cls(pattern, variants)

    def find(self, sentence: str) -> list[tuple[str, int, str]]:
        """(Personen-Ref, Lage, Name) je Treffer; ein Namensteil, der auch ein Wort ist («Bach»),
        zählt nach einem Artikel nicht («im Wald»)."""
        if self.pattern is None:
            return []
        found: list[tuple[str, int, str]] = []
        for match in self.pattern.finditer(sentence):
            name = match.group(1)
            if fold(name) in COMMON_WORD_NAMES:
                previous = sentence[:match.start()].rstrip().rsplit(" ", 1)[-1].lower()
                if previous in ARTICLES or match.start() == 0 and len(name.split()) == 1 and _starts_like_noun(sentence, name):
                    continue
            found.append((self.by_variant[name], match.start(), name))
        return found


def _starts_like_noun(sentence: str, name: str) -> bool:
    rest = sentence[len(name):].lstrip()
    return rest[:1].islower() and not _VERBS.match(rest)


# ── Ähnlichkeit (bestehende Pendenzen) ────────────────────────────────────

_STOPWORDS = frozenset({
    "der", "die", "das", "den", "dem", "des", "ein", "eine", "einen", "einem", "einer", "und", "oder", "für", "fur", "mit",
    "bis", "von", "vom", "zum", "zur", "auf", "aus", "bei", "beim", "nach", "über", "uber", "unter", "noch", "auch", "alle",
    "allen", "dass", "wird", "werden", "soll", "muss", "nächste", "nächsten", "ende", "monat", "spätestens", "sich",
    "ums", "fürs", "ins", "neue", "neuen", "neues",
})


def content_words(value: str, *, drop: Iterable[str] = ()) -> set[str]:
    dropped = {fold(word) for word in drop}
    return {
        fold(word) for word in _words(value)
        if len(word) >= 4 and fold(word) not in _STOPWORDS and fold(word) not in dropped and not word[:1].isdigit()
    }


def similar(left: set[str], right: set[str], threshold: float = 0.5) -> bool:
    if not left or not right:
        return False
    overlap = len(left & right)
    return overlap / len(left | right) >= threshold or (overlap >= 2 and overlap >= min(len(left), len(right)) * 0.8)


# ── Regeln ────────────────────────────────────────────────────────────────


def _event_hit(block: TextBlock, sentence: str, ctx: TextContext) -> TextHit | None:
    if sentence.rstrip().endswith("?") or _CANCEL.search(sentence) or _NOT_EVENT_CONTEXT.search(sentence):
        return None
    if _PAST.search(sentence) and not _MOVED.search(sentence):
        return None
    mentions = [
        mention for mention in find_dates(sentence, ctx.protocol_date)
        if not mention.deadline and mention.kind != "end"
        and ctx.protocol_date < mention.value <= ctx.protocol_date + timedelta(days=MAX_FUTURE_DAYS)
    ]
    if not mentions:
        return None
    mention = mentions[0]
    if mention.value in ctx.known_event_dates:
        return None
    time_value = find_time(sentence)
    place = _place_word(sentence)
    word = _event_word(sentence)
    signals = ["date"] + [name for name, present in (("time", time_value), ("place", place), ("event_word", word)) if present]
    if len(signals) < 2:
        return None
    confidence = 0.5 + 0.15 * (len(signals) - 1) + (0.1 if mention.kind == "abs" else 0.0) - (0.15 if mention.kind == "weekday" else 0.0)
    confidence = round(min(confidence, 0.95), 2)
    if confidence < THRESHOLDS["text_event"]:
        return None
    existing = ctx.events_by_date.get(mention.value, ())
    title = _event_title(sentence, word)
    prefill: dict = {"event_date": mention.value.isoformat(), "start_time": time_value, "title": title}
    action = "create_event"
    if existing:
        action = "link_event"
        prefill = {"event_id": existing[0], "event_date": mention.value.isoformat()}
    return TextHit("text_event", block.block_ref, block.element_ref, sentence, confidence, tuple(signals), prefill, action)


def _event_title(sentence: str, word: str | None) -> str:
    if word:
        return word[:1].upper() + word[1:]
    return excerpt(sentence)[:80]


def _todo_hit(block: TextBlock, sentence: str, ctx: TextContext, index: PersonIndex) -> TextHit | None:
    if sentence.rstrip().endswith("?") or _TODO_STOP.search(sentence) or _PAST.search(sentence) or _PAST_TODO.search(sentence):
        return None
    persons = index.find(sentence)
    if not persons:
        return None
    ref, position, name = persons[0]
    verb = _VERBS.search(sentence)
    assigned = bool(_ASSIGN.search(sentence[:position])) or bool(re.search(r"\(\s*$", sentence[:position])) or (
        sentence[position + len(name):].lstrip().startswith(":") and position == 0
    )
    if not verb and not assigned:
        return None
    deadlines = [mention for mention in find_dates(sentence, ctx.protocol_date) if mention.deadline or mention.kind == "end"]
    has_bis = bool(_BIS.search(sentence))
    if not deadlines and not has_bis and not assigned:
        return None
    signals = ["person", "verb" if verb else "assignment"] + (["deadline"] if deadlines else ["bis"] if has_bis else [])
    if len(signals) < 3:
        return None
    names = [found for _ref, _pos, found in persons]
    words = content_words(sentence, drop=[part for found in names for part in found.split()])
    if any(similar(words, content_words(title)) for title in ctx.existing_todos):
        return None
    confidence = 0.85 if deadlines else 0.75
    if assigned and not verb:
        confidence -= 0.05
    if confidence < THRESHOLDS["text_todo"]:
        return None
    prefill = {
        "task": excerpt(sentence)[:200],
        "assignee_id": ref,
        "due_date": deadlines[0].value.isoformat() if deadlines else None,
    }
    return TextHit("text_todo", block.block_ref, block.element_ref, sentence, round(confidence, 2), tuple(signals), prefill, "create_todo")


def _confidential_hit(block: TextBlock, sentence: str, ctx: TextContext, index: PersonIndex) -> TextHit | None:
    if ctx.level >= 2:
        return None
    strong = [match.group(0).lower() for match in _STRONG.finditer(sentence)]
    if not strong or _GENERIC_CONFIDENTIAL.search(sentence):
        return None
    if all(word in ("krank", "kranke", "kranken") for word in strong) and _SICK_ABSENT.search(sentence):
        return None
    person = index.find(sentence)
    role = _ROLE_NOUNS.search(sentence)
    if not person and not role:
        return None
    confidence = 0.7 if person else 0.6
    if confidence < THRESHOLDS["text_confidential"]:
        return None
    return TextHit(
        "text_confidential", block.block_ref, block.element_ref, sentence, confidence,
        ("strong_word", "person" if person else "role"), {"classification": 2}, "raise_classification",
    )


def _normalized_contact(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if "@" in value:
        return value.strip().casefold()
    if digits.startswith("0041"):
        digits = "0" + digits[4:]
    elif digits.startswith("41") and len(digits) == 11:
        digits = "0" + digits[2:]
    return digits or value.strip().casefold()


def org_contact_keys(*values: str | None) -> frozenset[str]:
    """Normalisierte Kontaktangaben der Organisation (E-Mail, Telefon, IBAN, Adresse)."""
    keys: set[str] = set()
    for value in values:
        if value and value.strip():
            keys.add(_normalized_contact(value))
            keys.add(fold(re.sub(r"\s+", " ", value.strip())))
    return frozenset(keys)


def _contact_hit(block: TextBlock, sentence: str, ctx: TextContext, index: PersonIndex) -> TextHit | None:
    if ctx.level >= 2:
        return None
    kinds: list[str] = []
    # IBAN zuerst ausblenden: ihre Zifferngruppen sähen sonst wie eine Telefonnummer aus
    without_iban = _IBAN.sub(" ", sentence)
    for match in _EMAIL.finditer(sentence):
        local = match.group(0).split("@", 1)[0].casefold()
        if local not in _GENERIC_MAILBOX and _normalized_contact(match.group(0)) not in ctx.org_contacts:
            kinds.append("email")
    for pattern, kind in ((_IBAN, "iban"), (_AHV, "ahv"), (_PHONE_CH, "phone")):
        for match in pattern.finditer(sentence if kind == "iban" else without_iban):
            if _normalized_contact(match.group(0)) in ctx.org_contacts:
                continue
            if kind == "iban" and re.search(r"\b(?:Vereinskonto|unser\w*\s+Konto|Konto\s+der\s+Organisation|Kasse)\b", sentence, re.IGNORECASE):
                continue
            kinds.append(kind)
    for match in _PHONE_INTL.finditer(without_iban):
        digits = sum(char.isdigit() for char in match.group(0)) - (2 if match.group(0).startswith("00") else 0)
        if 8 <= digits <= 15 and _normalized_contact(match.group(0)) not in ctx.org_contacts:
            kinds.append("phone")
    address = _ADDRESS.search(sentence)
    if address and fold(address.group(0)) not in ctx.org_contacts and _HOME.search(sentence) and index.find(sentence):
        kinds.append("address")
    if not kinds:
        return None
    return TextHit(
        "contacts_in_text", block.block_ref, block.element_ref, sentence, 0.95, tuple(sorted(set(kinds))),
        {"classification": 2, "kinds": sorted(set(kinds))}, "raise_classification",
    )


def _placeholder_hit(block: TextBlock, sentence: str) -> TextHit | None:
    match = _PLACEHOLDER.search(sentence)
    if not match:
        return None
    # «…» am Satzende ist oft Stil, nur zusammen mit einem kurzen Satz ein Platzhalter
    if match.group(0).strip().endswith("...") and len(sentence) > 25:
        return None
    return TextHit("placeholder_text", block.block_ref, block.element_ref, sentence, 0.9, ("placeholder",),
                   {"marker": match.group(0).strip()[:12]}, "open_block")


def _attachment_hit(block: TextBlock, sentence: str, ctx: TextContext) -> TextHit | None:
    if ctx.has_attachments:
        return None
    match = _ATTACHMENT.search(sentence)
    if not match or _ATTACHMENT_ELSEWHERE.search(sentence[max(0, match.start() - 40):match.end() + 40]):
        return None
    return TextHit("attachment_missing", block.block_ref, block.element_ref, sentence, 0.8, ("reference", "no_attachment"), {}, "open_block")


def analyse(blocks: Iterable[TextBlock], ctx: TextContext, *, rules: Iterable[str] | None = None) -> list[TextHit]:
    """Alle Treffer der Textregeln (je Satz höchstens ein Treffer je Regel)."""
    wanted = set(rules) if rules is not None else {
        "text_event", "text_todo", "text_confidential", "contacts_in_text", "placeholder_text", "attachment_missing",
    }
    index = PersonIndex.build(ctx.people)
    hits: list[TextHit] = []
    budget = MAX_TOTAL_CHARS
    for block in blocks:
        if budget <= 0:
            break
        text = block.text[:min(budget, MAX_BLOCK_CHARS)]
        budget -= len(text)
        for sentence in sentences(text):
            candidates = (
                ("text_event", lambda: _event_hit(block, sentence, ctx)),
                ("text_todo", lambda: _todo_hit(block, sentence, ctx, index)),
                ("text_confidential", lambda: _confidential_hit(block, sentence, ctx, index)),
                ("contacts_in_text", lambda: _contact_hit(block, sentence, ctx, index)),
                ("placeholder_text", lambda: _placeholder_hit(block, sentence)),
                ("attachment_missing", lambda: _attachment_hit(block, sentence, ctx)),
            )
            for rule, check in candidates:
                if rule in wanted:
                    hit = check()
                    if hit is not None:
                        hits.append(hit)
    return hits


def mentioned_people(blocks: Iterable[TextBlock], people: Iterable[Person]) -> set[str]:
    """Refs der Personen, die im Text genannt werden (für «genannte Person nicht im Lesekreis»)."""
    index = PersonIndex.build(people)
    found: set[str] = set()
    for block in blocks:
        for sentence in sentences(block.text):
            found.update(ref for ref, _pos, _name in index.find(sentence))
    return found
