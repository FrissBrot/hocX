"""Feldwerte: Typen, Einstellungen, Prüfen, Anzeigen, Sortieren und Summen an EINER Stelle.

Neutral gebaut (hocX 1.17, Listen-Paket L1): Eingang ist eine Feld-Beschreibung (``Field``:
``value_type``, ``config``, ``required``), nicht ``ListColumn``. Listen sind der erste Aufrufer;
Personen-Attribute nutzen dasselbe Modul (Konzept «Personen-Attribute», Abschnitt Typsystem).

Gespeicherte Form (``list_entry.values_json`` je Spalten-Key, interne IDs):

=============== ============================== =================================================
Typ             gespeichert                    Regel
=============== ============================== =================================================
``text``        ``{"text_value": "…"}``        getrimmt, höchstens ``MAX_TEXT_LENGTH`` Zeichen
``participant`` ``{"participant_id": 12}``     interne ID, Auflösung beim Aufrufer (Mandant)
``participants````{"participant_ids": [12]}``  interne IDs, Auflösung beim Aufrufer
``event``       ``{"event_id": 7}``            interne ID, Auflösung beim Aufrufer
``number``      ``{"number_value": 12.5}``     JSON-Zahl, |x| < 10¹², ≤ 4 Nachkommastellen, ≤ 15 Ziffern
``date``        ``{"date_value": "2026-12-14"}`` ISO-Datum, Jahr 1900–2200
``choice``      ``{"option_id": "k3f9…"}``     ID einer Option DIESES Felds, nie der Text
``boolean``     ``{"bool_value": true}``       nur «Ja» wird gespeichert; fehlend = Nein
=============== ============================== =================================================

Leer heisst immer: Key fehlt in ``values_json``. Format fest schweizerisch (Entscheid F1):
Zahlen ``1’234.50``, Datum ``TT.MM.JJJJ``; nur die Wörter Ja/Nein hängen von der Sprache ab.

Neue Typen: hier in ``FIELD_TYPES`` und in jeder Funktion dieses Moduls ergänzen. Der
Vollständigkeitstest (tests/test_field_values_readers.py) prüft jeden Leser mit jedem Typ.
"""
from __future__ import annotations

import math
import re
import secrets
from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Iterable, Mapping

# ── Typen ────────────────────────────────────────────────────────────────────────────────────

TEXT = "text"
PARTICIPANT = "participant"
PARTICIPANTS = "participants"
EVENT = "event"
NUMBER = "number"
DATE = "date"
CHOICE = "choice"
BOOLEAN = "boolean"

# Reihenfolge = Reihenfolge im CHECK der Datenbank (Migration 1400)
FIELD_TYPES: tuple[str, ...] = (TEXT, PARTICIPANT, PARTICIPANTS, EVENT, NUMBER, DATE, CHOICE, BOOLEAN)
REFERENCE_TYPES: tuple[str, ...] = (PARTICIPANT, PARTICIPANTS, EVENT)
# Typen, deren Wert das Modul ohne Datenbank prüft (Verweise löst der Aufrufer mandantengebunden auf)
SCALAR_TYPES: tuple[str, ...] = (TEXT, NUMBER, DATE, CHOICE, BOOLEAN)
# Pflicht ist bei Ja/Nein sinnlos (leer = Nein, Entscheid F10)
REQUIRABLE_TYPES: tuple[str, ...] = tuple(t for t in FIELD_TYPES if t != BOOLEAN)
# Summen nur für Zahlen
SUMMABLE_TYPES: tuple[str, ...] = (NUMBER,)

# Feld im gespeicherten Wert je Typ
VALUE_KEYS: dict[str, str] = {
    TEXT: "text_value",
    PARTICIPANT: "participant_id",
    PARTICIPANTS: "participant_ids",
    EVENT: "event_id",
    NUMBER: "number_value",
    DATE: "date_value",
    CHOICE: "option_id",
    BOOLEAN: "bool_value",
}
ALL_VALUE_KEYS: frozenset[str] = frozenset(VALUE_KEYS.values())

# ── Grenzen ──────────────────────────────────────────────────────────────────────────────────

MAX_TEXT_LENGTH = 10_000
MAX_NUMBER = Decimal(10) ** 12  # Betrag strikt kleiner
MAX_DECIMALS = 4
MAX_DIGITS = 15  # bleibt als JSON-Zahl (float) verlustfrei
MIN_YEAR = 1900
MAX_YEAR = 2200
MAX_OPTIONS = 50
MAX_OPTION_LABEL = 100
MAX_UNIT = 12
OPTION_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{4,32}$")
THOUSANDS = "’"  # ’ (Entscheid F1)


class FieldValueError(ValueError):
    """Ungültiger Wert oder ungültige Einstellung. ``code`` ist für Clients stabil (übersetzt im
    Frontend), ``str(exc)`` eine kurze englische Meldung ohne Benutzerdaten."""

    code = "field_value_invalid"

    def __init__(self, message: str, *, code: str | None = None, keys: Iterable[str] = ()) -> None:
        super().__init__(message)
        if code:
            self.code = code
        self.keys = list(keys)

    def detail(self) -> dict[str, Any]:
        result: dict[str, Any] = {"code": self.code, "message": str(self)}
        if self.keys:
            result["columns"] = self.keys
        return result


class FieldConfigError(FieldValueError):
    code = "field_config_invalid"


@dataclass(frozen=True)
class Field:
    """Beschreibung eines Felds: Typ, geprüfte Einstellungen, Pflicht."""

    value_type: str
    config: Mapping[str, Any] = field(default_factory=dict)
    required: bool = False

    @classmethod
    def of(cls, source: Any) -> "Field":
        """Aus einer Spalte (``value_type``/``config_json``/``is_required``) oder einer
        Snapshot-Spalte (``value_type``/``config``/``required``). Unbekannter Typ bleibt erhalten -
        die Funktionen des Moduls behandeln ihn als «nichts anzeigen», nie als Text."""
        if isinstance(source, Field):
            return source
        if isinstance(source, Mapping):
            value_type = str(source.get("value_type") or TEXT)
            config = source.get("config") if isinstance(source.get("config"), Mapping) else source.get("config_json")
            required = bool(source.get("required", source.get("is_required", False)))
        else:
            value_type = str(getattr(source, "value_type", None) or TEXT)
            config = getattr(source, "config_json", None)
            required = bool(getattr(source, "is_required", False))
        return cls(value_type=value_type, config=dict(config) if isinstance(config, Mapping) else {}, required=required)

    def options(self) -> list[dict[str, str]]:
        return options_of(self.config)


def is_field_type(value_type: Any) -> bool:
    return value_type in FIELD_TYPES


def options_of(config: Mapping[str, Any] | None) -> list[dict[str, str]]:
    options = (config or {}).get("options")
    if not isinstance(options, list):
        return []
    return [
        {"id": str(option["id"]), "label": str(option.get("label") or "")}
        for option in options
        if isinstance(option, Mapping) and isinstance(option.get("id"), str)
    ]


# ── Einstellungen ────────────────────────────────────────────────────────────────────────────

_CONFIG_KEYS: dict[str, frozenset[str]] = {NUMBER: frozenset({"decimals", "unit"}), CHOICE: frozenset({"options"})}


def new_option_id(taken: Iterable[str] = ()) -> str:
    taken = set(taken)
    while True:
        candidate = secrets.token_urlsafe(6)  # 8 Zeichen, A-Z a-z 0-9 - _
        if candidate not in taken:
            return candidate


def normalize_config(value_type: str, raw: Any, *, previous: Mapping[str, Any] | None = None, strict: bool = True) -> dict[str, Any]:
    """Einstellungen eines Felds prüfen und in gespeicherte Form bringen.

    ``strict`` (API): unbekannte Schlüssel oder falsche Formen sind ein Fehler. Sonst (Mandanten-
    Import, Klon, Backup) wird Unpassendes verworfen statt abgelehnt.
    Auswahl: Optionen mit bekannter ID (aus ``previous``) behalten sie; neue Optionen bekommen eine
    zufällige ID vom Server - ein Client kann keine ID wählen. Ohne ``previous`` (Import/Klon)
    bleiben gültig geformte IDs erhalten, damit gespeicherte Werte passen."""
    if raw in (None, ""):
        raw = {}
    if not isinstance(raw, Mapping):
        if strict:
            raise FieldConfigError("Field config must be an object")
        raw = {}
    allowed = _CONFIG_KEYS.get(value_type, frozenset())
    unknown = set(raw) - allowed
    if unknown and strict:
        raise FieldConfigError("Unknown field config key")
    if value_type == NUMBER:
        return _number_config(raw, strict=strict)
    if value_type == CHOICE:
        return _choice_config(raw, previous=previous, strict=strict)
    return {}


def _number_config(raw: Mapping[str, Any], *, strict: bool) -> dict[str, Any]:
    result: dict[str, Any] = {}
    decimals = raw.get("decimals")
    if decimals is not None:
        if isinstance(decimals, bool) or not isinstance(decimals, int) or not 0 <= decimals <= MAX_DECIMALS:
            if strict:
                raise FieldConfigError("decimals must be 0 to 4")
        else:
            result["decimals"] = decimals
    unit = raw.get("unit")
    if unit is not None:
        if not isinstance(unit, str) or len(unit.strip()) > MAX_UNIT or _has_control(unit):
            if strict:
                raise FieldConfigError("unit must be text of at most 12 characters")
        elif unit.strip():
            result["unit"] = unit.strip()
    return result


def _choice_config(raw: Mapping[str, Any], *, previous: Mapping[str, Any] | None, strict: bool) -> dict[str, Any]:
    options = raw.get("options", [])
    if not isinstance(options, list):
        if strict:
            raise FieldConfigError("options must be a list")
        options = []
    if len(options) > MAX_OPTIONS:
        if strict:
            raise FieldConfigError("Too many options")
        options = options[:MAX_OPTIONS]
    known = {option["id"] for option in options_of(previous)} if previous is not None else None
    used_ids: set[str] = set()
    seen_labels: set[str] = set()
    result: list[dict[str, str]] = []
    pending: list[tuple[int, str]] = []
    for option in options:
        if not isinstance(option, Mapping) or (strict and set(option) - {"id", "label"}):
            if strict:
                raise FieldConfigError("Option must have id and label only")
            continue
        label = option.get("label")
        if not isinstance(label, str) or not label.strip() or len(label.strip()) > MAX_OPTION_LABEL or _has_control(label):
            if strict:
                raise FieldConfigError("Option label must be 1 to 100 characters")
            continue
        label = label.strip()
        folded = label.casefold()
        if folded in seen_labels:
            if strict:
                raise FieldConfigError("Option labels must be unique", code="field_option_duplicate")
            continue
        seen_labels.add(folded)
        option_id = option.get("id")
        keep = (
            isinstance(option_id, str)
            and option_id not in used_ids
            and (option_id in known if known is not None else bool(OPTION_ID_PATTERN.fullmatch(option_id)))
        )
        if keep:
            used_ids.add(option_id)
            result.append({"id": option_id, "label": label})
        else:
            pending.append((len(result), label))
            result.append({"id": "", "label": label})
    # Neue IDs erst nach allen bekannten vergeben: nie eine noch vorhandene ID erneut
    taken = used_ids | ({option["id"] for option in options_of(previous)} if previous is not None else set())
    for index, _label in pending:
        new_id = new_option_id(taken)
        taken.add(new_id)
        result[index]["id"] = new_id
    return {"options": result} if result else {"options": []}


def removed_option_ids(previous: Mapping[str, Any] | None, current: Mapping[str, Any] | None) -> set[str]:
    return {o["id"] for o in options_of(previous)} - {o["id"] for o in options_of(current)}


# ── Werte prüfen ─────────────────────────────────────────────────────────────────────────────


def to_decimal(value: Any) -> Decimal | None:
    """Zahl aus einem gespeicherten oder gesendeten Wert (JSON-Zahl oder Decimal); sonst None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, int):
        number = Decimal(value)
    elif isinstance(value, float):
        if not math.isfinite(value):
            return None
        number = Decimal(repr(value))
    else:
        return None
    return number if number.is_finite() else None


def check_number(number: Decimal) -> Decimal:
    if not number.is_finite() or abs(number) >= MAX_NUMBER:
        raise FieldValueError("Number out of range")
    normalized = number.normalize()
    exponent = normalized.as_tuple().exponent
    decimals = -exponent if isinstance(exponent, int) and exponent < 0 else 0
    if decimals > MAX_DECIMALS:
        raise FieldValueError("Too many decimal places")
    digits = len(normalized.as_tuple().digits) if decimals else len(str(abs(int(normalized))))
    if digits > MAX_DIGITS:
        raise FieldValueError("Too many digits")
    return normalized


def _json_number(number: Decimal) -> int | float:
    return int(number) if number == number.to_integral_value() else float(number)


def check_date(value: date) -> date:
    if not MIN_YEAR <= value.year <= MAX_YEAR:
        raise FieldValueError("Date out of range")
    return value


def _payload_value(field_: Field, raw: Mapping[str, Any]) -> Any:
    """Wert unter dem Feld des Typs. Steht nur ein Feld eines ANDEREN Typs drin (alter Client, der
    die Spalte für Text hält), ist das ein Fehler statt still gespeichert (PRUEFUNG 5)."""
    key = VALUE_KEYS[field_.value_type]
    if key in raw:
        return raw[key]
    foreign = [k for k in raw if k in ALL_VALUE_KEYS and k != key and raw[k] not in (None, "", [], False)]
    if foreign:
        raise FieldValueError("Value does not match the field type", code="field_value_type_mismatch")
    return None


def normalize_scalar(field_: Field | Any, raw: Mapping[str, Any] | None) -> dict[str, Any]:
    """Einen gesendeten Wert eines Typs ohne Verweise prüfen; Ergebnis ist die gespeicherte Form
    oder {} (leer). Verweis-Typen (Person, Termin) löst der Aufrufer mandantengebunden auf."""
    field_ = Field.of(field_)
    value_type = field_.value_type
    if value_type not in SCALAR_TYPES:
        raise FieldValueError("Unsupported field type")
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise FieldValueError("Value must be an object")
    value = _payload_value(field_, raw)
    if value in (None, ""):
        return {}
    if value_type == TEXT:
        if not isinstance(value, (str, int, float)) or isinstance(value, bool):
            raise FieldValueError("Text value must be text")
        text = str(value).strip()
        if len(text) > MAX_TEXT_LENGTH:
            raise FieldValueError("Text too long", code="field_value_too_long")
        return {"text_value": text} if text else {}
    if value_type == NUMBER:
        if isinstance(value, str):
            from app.services.field_values.parse import parse_number

            try:
                number = parse_number(value)
            except ValueError as exc:
                raise FieldValueError("Not a number") from exc
        else:
            number = to_decimal(value)
            if number is None:
                raise FieldValueError("Not a number")
        return {"number_value": _json_number(check_number(number))}
    if value_type == DATE:
        if not isinstance(value, str):
            raise FieldValueError("Date must be YYYY-MM-DD")
        try:
            parsed = date.fromisoformat(value.strip()) if len(value.strip()) == 10 else None
        except ValueError as exc:
            raise FieldValueError("Date must be YYYY-MM-DD") from exc
        if parsed is None:
            raise FieldValueError("Date must be YYYY-MM-DD")
        return {"date_value": check_date(parsed).isoformat()}
    if value_type == CHOICE:
        if not isinstance(value, str) or value not in {option["id"] for option in field_.options()}:
            raise FieldValueError("Unknown option", code="field_option_unknown")
        return {"option_id": value}
    # BOOLEAN: zweiwertig, nur «Ja» wird gespeichert
    if not isinstance(value, bool):
        raise FieldValueError("Yes/no value must be true or false")
    return {"bool_value": True} if value else {}


def sanitize_stored(field_: Field | Any, stored: Any) -> dict[str, Any]:
    """Gespeicherten Wert aus einer fremden Quelle (Mandanten-Import, Backup) auf die gültige Form
    bringen; Unpassendes wird {} (verworfen), nie ein Fehler. Verweis-IDs bleiben unverändert
    (die Aufrufer schreiben sie selbst um)."""
    field_ = Field.of(field_)
    if not isinstance(stored, Mapping):
        return {}
    if field_.value_type in REFERENCE_TYPES:
        key = VALUE_KEYS[field_.value_type]
        # IDs können hier noch öffentlich (Text) sein - die Aufrufer lösen sie mandantengebunden auf
        return {key: stored[key]} if stored.get(key) not in (None, "", []) else {}
    if field_.value_type not in SCALAR_TYPES:
        return {}
    key = VALUE_KEYS[field_.value_type]
    value = stored.get(key)
    if field_.value_type == NUMBER and isinstance(value, str):
        return {}
    try:
        return normalize_scalar(field_, {key: value} if key in stored else {})
    except FieldValueError:
        return {}


def is_empty(field_: Field | Any, stored: Any) -> bool:
    """Ist der gespeicherte Wert leer? Ja/Nein ist nie «leer» im Sinn der Pflicht (leer = Nein),
    zählt hier aber als leer, wenn «Nein» (nicht gespeichert)."""
    value_type = Field.of(field_).value_type
    if not isinstance(stored, Mapping) or not stored:
        return True
    if value_type == TEXT:
        return not str(stored.get("text_value") or "").strip()
    if value_type == PARTICIPANT:
        return not isinstance(stored.get("participant_id"), int)
    if value_type == PARTICIPANTS:
        ids = stored.get("participant_ids")
        return not (isinstance(ids, list) and any(isinstance(item, int) for item in ids))
    if value_type == EVENT:
        return not isinstance(stored.get("event_id"), int)
    if value_type == NUMBER:
        return to_decimal(stored.get("number_value")) is None
    if value_type == DATE:
        return _stored_date(stored) is None
    if value_type == CHOICE:
        return not isinstance(stored.get("option_id"), str) or not stored.get("option_id")
    if value_type == BOOLEAN:
        return stored.get("bool_value") is not True
    return True


def missing_required(fields: Mapping[str, Field | Any], values: Mapping[str, Any] | None) -> list[str]:
    """Keys der Pflichtfelder ohne Wert (Ja/Nein ist nie Pflicht). Reihenfolge wie ``fields``."""
    values = values or {}
    result = []
    for key, source in fields.items():
        field_ = Field.of(source)
        if field_.required and field_.value_type in REQUIRABLE_TYPES and is_empty(field_, values.get(key)):
            result.append(key)
    return result


# ── Lesen ────────────────────────────────────────────────────────────────────────────────────


def number_of(stored: Any) -> Decimal | None:
    """Gespeicherte Zahl; ausserhalb der Grenzen (fremde Daten, z. B. ein eingefrorener Snapshot)
    wie leer statt eines Absturzes beim Formatieren."""
    number = to_decimal(stored.get("number_value")) if isinstance(stored, Mapping) else None
    if number is None:
        return None
    try:
        return check_number(number)
    except FieldValueError:
        return None


def _decimals(config: Mapping[str, Any]) -> int | None:
    decimals = config.get("decimals")
    return decimals if isinstance(decimals, int) and not isinstance(decimals, bool) and 0 <= decimals <= MAX_DECIMALS else None


def _stored_date(stored: Mapping[str, Any]) -> date | None:
    value = stored.get("date_value")
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value)
    except ValueError:
        return None


def date_of(stored: Any) -> date | None:
    return _stored_date(stored) if isinstance(stored, Mapping) else None


def option_of(field_: Field | Any, stored: Any) -> dict[str, str] | None:
    if not isinstance(stored, Mapping):
        return None
    option_id = stored.get("option_id")
    return next((option for option in Field.of(field_).options() if option["id"] == option_id), None)


def bool_of(stored: Any) -> bool:
    return isinstance(stored, Mapping) and stored.get("bool_value") is True


def format_number(number: Decimal | int | float, *, decimals: int | None = None, unit: str | None = None) -> str:
    """Zahl fest schweizerisch: ’ als Tausendertrenner, Dezimalpunkt; ``decimals`` rundet
    kaufmännisch, ohne Angabe so viele Stellen wie gespeichert. Einheit als Suffix."""
    value = number if isinstance(number, Decimal) else to_decimal(number)
    if value is None:
        return ""
    if decimals is not None and not 0 <= decimals <= MAX_DECIMALS:
        decimals = None
    if decimals is not None:
        value = value.quantize(Decimal(1).scaleb(-decimals), rounding=ROUND_HALF_UP)
        text = f"{value:,.{decimals}f}"
    else:
        value = value.normalize()
        text = f"{value:,f}"
    if text.startswith("-") and set(text[1:]) <= {"0", ".", ","}:
        text = text[1:]  # «-0.00» nach dem Runden
    text = text.replace(",", THOUSANDS)
    return f"{text} {unit}" if unit else text


def format_date(value: date) -> str:
    return value.strftime("%d.%m.%Y")


def display_text(
    field_: Field | Any,
    stored: Any,
    *,
    participant_names: Mapping[int, str] | None = None,
    event_titles: Mapping[int, str] | None = None,
    yes: str = "Ja",
    no: str = "",
) -> str:
    """Anzeigetext eines gespeicherten Werts («Wert → Text») für jede Stelle, die Text braucht
    (Bezeichnung, PDF, Export, Formularzeile, Matrix). Namen und Termintitel kommen aus vorab
    geladenen Zuordnungen. Ja/Nein: ``yes`` bzw. ``no`` (Sprache des Aufrufers; leer = Nein)."""
    field_ = Field.of(field_)
    value_type = field_.value_type
    stored = stored if isinstance(stored, Mapping) else {}
    if value_type == TEXT:
        return str(stored.get("text_value") or "").strip()
    if value_type in (PARTICIPANT, PARTICIPANTS):
        from app.services.list_columns import participant_ids_of

        names = participant_names or {}
        return ", ".join(names[pid] for pid in participant_ids_of(stored, value_type) if pid in names)
    if value_type == EVENT:
        event_id = stored.get("event_id")
        return (event_titles or {}).get(event_id, "") if isinstance(event_id, int) else ""
    if value_type == NUMBER:
        number = number_of(stored)
        if number is None:
            return ""
        return format_number(number, decimals=_decimals(field_.config), unit=_unit(field_))
    if value_type == DATE:
        parsed = date_of(stored)
        return format_date(parsed) if parsed else ""
    if value_type == CHOICE:
        option = option_of(field_, stored)
        return option["label"] if option else ""
    if value_type == BOOLEAN:
        return yes if bool_of(stored) else no
    return ""


def _unit(field_: Field) -> str | None:
    unit = field_.config.get("unit")
    return unit[:MAX_UNIT] if isinstance(unit, str) and unit and not _has_control(unit) else None


def _has_control(text: str) -> bool:
    """Steuer- und Formatzeichen (auch Schreibrichtung U+202E) verdrehen Text in PDF/Excel."""
    import unicodedata

    return any(unicodedata.category(c) in ("Cc", "Cf") for c in text)


def sort_key(field_: Field | Any, stored: Any, *, text: str | None = None) -> tuple:
    """Typisierter Sortierschlüssel (PRUEFUNG 3.3): Zahl numerisch, Datum chronologisch, Auswahl
    in Optionsreihenfolge, Ja vor Nein, Text/Personen/Termin nach Anzeigetext (``text``,
    sonst der Text ohne Namen). Leere Werte immer ans Ende. Schlüssel einer Spalte sind
    untereinander vergleichbar: (leer?, Rang, Text)."""
    field_ = Field.of(field_)
    value_type = field_.value_type
    if value_type == BOOLEAN:
        return (0, 0 if bool_of(stored) else 1, "")
    if is_empty(field_, stored):
        return (1, 0, "")
    if value_type == NUMBER:
        return (0, number_of(stored), "")
    if value_type == DATE:
        return (0, date_of(stored).toordinal(), "")  # type: ignore[union-attr]
    if value_type == CHOICE:
        ids = [option["id"] for option in field_.options()]
        option_id = stored.get("option_id")
        return (0, ids.index(option_id), "") if option_id in ids else (1, 0, "")
    label = text if text is not None else display_text(field_, stored)
    return (0 if label else 1, 0, label.casefold())


def total(field_: Field | Any, stored_values: Iterable[Any]) -> tuple[Decimal, int] | None:
    """Summe und Anzahl gefüllter Werte einer Zahlspalte (Decimal, exakt); None für andere Typen."""
    field_ = Field.of(field_)
    if field_.value_type not in SUMMABLE_TYPES:
        return None
    result = Decimal(0)
    count = 0
    for stored in stored_values:
        number = number_of(stored)
        if number is not None:
            result += number
            count += 1
    return result, count


def format_total(field_: Field | Any, value: Decimal) -> str:
    field_ = Field.of(field_)
    return format_number(value, decimals=_decimals(field_.config), unit=_unit(field_))


def plain_value(field_: Field | Any, stored: Any) -> Any:
    """Typisierter Wert für Tabellen (XLSX/JSON): Decimal, date, bool, Options-Label oder None.
    Verweis-Typen liefern None (deren Text braucht Namen)."""
    field_ = Field.of(field_)
    if field_.value_type == NUMBER:
        return number_of(stored)
    if field_.value_type == DATE:
        return date_of(stored)
    if field_.value_type == BOOLEAN:
        return bool_of(stored)
    if field_.value_type == CHOICE:
        option = option_of(field_, stored)
        return option["label"] if option else None
    if field_.value_type == TEXT:
        return display_text(field_, stored) or None
    return None


def parse_text(
    field_: Field | Any, text: str, *, true_words: Iterable[str] = (), comma_decimal: bool = False, strict_date: bool = False,
) -> dict[str, Any]:
    """Zelltext (Import, später Umwandlung) in die gespeicherte Form eines Typs ohne Verweise;
    leer -> {}; passt der Text nicht -> FieldValueError. Formate: siehe ``parse.parse_number``,
    ``import_matching.parse_day`` (TT.MM.JJJJ, ISO, Excel), ``import_matching.parse_bool_value``;
    Auswahl über den Text einer Option (Gross/Klein egal, getrimmt)."""
    from app.services import import_matching
    from app.services.field_values.parse import parse_number

    field_ = Field.of(field_)
    value_type = field_.value_type
    cleaned = import_matching.clean_cell(text)
    if not cleaned:
        return {}
    try:
        if value_type == TEXT:
            return normalize_scalar(field_, {"text_value": cleaned})
        if value_type == NUMBER:
            unit = _unit(field_)
            if unit and cleaned.endswith(unit):
                cleaned = cleaned[: -len(unit)].strip()  # «12.5 kg» aus dem eigenen Export
            return {"number_value": _json_number(check_number(parse_number(cleaned, comma_decimal=comma_decimal)))}
        if value_type == DATE:
            if strict_date:
                # Umwandlung einer Textspalte: nur geschriebene Daten, keine Excel-Seriennummern
                from app.services.field_values.parse import parse_date_text

                return {"date_value": check_date(parse_date_text(cleaned)).isoformat()}
            return {"date_value": check_date(import_matching.parse_day(cleaned)).isoformat()}
        if value_type == BOOLEAN:
            from app.services.field_values.parse import YES_WORDS

            return {"bool_value": True} if import_matching.parse_bool_value(cleaned, tuple(true_words) or YES_WORDS) else {}
        if value_type == CHOICE:
            folded = cleaned.casefold()
            option = next((o for o in field_.options() if o["label"].strip().casefold() == folded), None)
            if option is None:
                raise FieldValueError("Unknown option", code="field_option_unknown")
            return {"option_id": option["id"]}
    except FieldValueError:
        raise
    except ValueError as exc:
        raise FieldValueError("Value does not fit the field type") from exc
    raise FieldValueError("Unsupported field type")
