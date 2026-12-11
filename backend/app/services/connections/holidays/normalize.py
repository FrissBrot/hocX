"""Einstellung einer Feiertags-Verbindung und Normalisierung der API-Antworten zu Terminen.

Regeln (Plan 2026-11-29, Entscheide 1-4):

- Arten einzeln wählbar: gesetzliche Feiertage (``Public``), optionale (``Optional``),
  Bankfeiertage (``Bank``), Schulferien (``School``). ``BackToSchool``/``EndOfLessons`` sind
  Stichtage, keine freien Tage - nie importiert.
- Regionen: ein Eintrag gilt für eine gewählte Region, wenn er landesweit ist oder eine seiner
  ``subdivisions`` die Region selbst oder eine übergeordnete ist (Kanton gilt für seine Gemeinden,
  eine Gemeinde-Ausnahme gilt nicht für den ganzen Kanton). Ohne gewählte Region nur Landesweites.
- Schulgruppen: trägt ein Schulferien-Eintrag Gruppen und ist für den Kanton der Region eine
  Gruppe gewählt, muss sie passen; ohne Wahl gelten alle Gruppen (gleiche Tage werden ohnehin
  zusammengefasst).
- Gleicher Tag/Zeitraum, gleiche Art und gleicher Name in mehreren Regionen → ein Termin; die
  Regionen stehen in der Beschriftung, sobald er nicht für alle gewählten Regionen gilt.
- Halbtage werden ganztägig importiert, mit Hinweis (Kommentar der API, sonst «Halbtag»).
- Namen in der Vereinssprache (Fallback Deutsch, Englisch). Die externe ID hängt nicht von der
  Sprache ab, damit ein Sprachwechsel Termine nur umbenennt statt neu anlegt.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.documents.strings import normalize_language, text
from app.services.connections.holidays.api import CODE_RE, COUNTRY_RE, pick_text
from app.services.connections.providers.base import InvalidSourceData

MODES = ("info", "events")
MAX_REGIONS = 30
MAX_GROUPS = 30
MAX_TITLE = 300
MAX_DESCRIPTION = 2000
# «Termine voraus laden»: ohne Angabe (None) der bisherige Standard (1.1. des laufenden bis 31.12. des
# übernächsten Jahres, auch für Bestandsverbindungen); sonst rollierend Monate ab heute
MONTHS_AHEAD_CHOICES = (3, 6, 12, 18, 24)
PUBLIC_TYPES = {"Public": "public", "Optional": "optional", "Bank": "bank"}


@dataclass
class HolidayConfig:
    country: str = "CH"
    regions: list[str] = field(default_factory=list)
    groups: list[str] = field(default_factory=list)
    public: bool = True
    school: bool = True
    optional: bool = False
    bank: bool = False
    # info: Kategorie «Ferien & Feiertage» (nur zur Info) · events: gewöhnliche Termine
    mode: str = "info"
    # Sprache der Namen; None = Dokumentsprache des Vereins (Fallback Standardsprache)
    language: str | None = None
    # None = bisheriger Standard; sonst Monate ab heute
    months_ahead: int | None = None

    @classmethod
    def parse(cls, raw: Any) -> HolidayConfig:
        """Prüft eine Einstellung aus Anfrage oder Datenbank (kuratierte Fehlercodes)."""
        if not isinstance(raw, dict):
            raise InvalidSourceData("invalid_config")
        country = str(raw.get("country") or "").strip().upper()
        if not COUNTRY_RE.match(country):
            raise InvalidSourceData("invalid_country")

        def codes(key: str, limit: int) -> list[str]:
            value = raw.get(key) or []
            if not isinstance(value, list) or len(value) > limit:
                raise InvalidSourceData(f"invalid_{key}")
            result: list[str] = []
            for item in value:
                code = str(item or "").strip().upper()
                if not CODE_RE.match(code) or not code.startswith(country + "-"):
                    raise InvalidSourceData(f"invalid_{key}")
                if code not in result:
                    result.append(code)
            return result

        mode = str(raw.get("mode") or "info")
        if mode not in MODES:
            raise InvalidSourceData("invalid_mode")
        language = raw.get("language")
        months = raw.get("months_ahead")
        if months is not None and (isinstance(months, bool) or months not in MONTHS_AHEAD_CHOICES):
            raise InvalidSourceData("invalid_months_ahead")
        config = cls(
            country=country, regions=codes("regions", MAX_REGIONS), groups=codes("groups", MAX_GROUPS),
            public=raw.get("public", True) is True, school=raw.get("school", True) is True,
            optional=raw.get("optional") is True, bank=raw.get("bank") is True, mode=mode,
            language=normalize_language(language) if language else None, months_ahead=months,
        )
        if not (config.public or config.school or config.optional or config.bank):
            raise InvalidSourceData("nothing_selected")
        if config.school and not config.regions:
            # Schulferien gibt es nur je Region (keine landesweiten in den Daten)
            raise InvalidSourceData("region_required")
        return config

    def as_dict(self) -> dict[str, Any]:
        extra = {} if self.months_ahead is None else {"months_ahead": self.months_ahead}  # fehlt = Standard (Bestand bleibt gleich)
        return {
            **extra, "country": self.country, "regions": list(self.regions), "groups": list(self.groups), "public": self.public,
            "school": self.school, "optional": self.optional, "bank": self.bank, "mode": self.mode, "language": self.language,
        }

    def public_types(self) -> set[str]:
        wanted = {"Public": self.public, "Optional": self.optional, "Bank": self.bank}
        return {key for key, on in wanted.items() if on}


@dataclass
class HolidayRecord:
    external_id: str
    kind: str  # public | optional | bank | school
    starts_on: date
    ends_on: date
    title: str
    description: str | None
    regions: list[str]
    half_day: bool = False


# OpenHolidays nennt Schulferien oft nur nach der Jahreszeit («Winter», «Sommer», «Frühjahr»). Angezeigt
# wird «Winterferien» / «Winter holidays» / «Vacances d'hiver» / «Vacanze invernali». Namen, die schon
# «Ferien» o. ä. tragen (oder gar nicht in der Tabelle stehen, z. B. «Auffahrtsbrücke»), bleiben unverändert.
SCHOOL_HOLIDAY_NAMES: dict[str, dict[str, str]] = {
    "de": {
        "winter": "Winterferien", "sommer": "Sommerferien", "herbst": "Herbstferien", "frühling": "Frühlingsferien",
        "frühjahr": "Frühlingsferien", "frühlings": "Frühlingsferien", "frühjahrs": "Frühlingsferien", "sport": "Sportferien",
        "fasnacht": "Fasnachtsferien", "ostern": "Osterferien", "pfingsten": "Pfingstferien", "weihnachten": "Weihnachtsferien",
    },
    "en": {
        "winter": "Winter holidays", "summer": "Summer holidays", "autumn": "Autumn holidays", "fall": "Autumn holidays",
        "spring": "Spring holidays", "sports": "Sports holidays", "carnival": "Carnival holidays", "easter": "Easter holidays",
        "christmas": "Christmas holidays",
    },
    "fr": {
        "hiver": "Vacances d'hiver", "été": "Vacances d'été", "ete": "Vacances d'été", "automne": "Vacances d'automne",
        "printemps": "Vacances de printemps", "carnaval": "Vacances de carnaval", "pâques": "Vacances de Pâques",
        "noël": "Vacances de Noël", "sport": "Vacances de sport",
    },
    "it": {
        "inverno": "Vacanze invernali", "invernale": "Vacanze invernali", "estate": "Vacanze estive", "estive": "Vacanze estive",
        "autunno": "Vacanze d'autunno", "primavera": "Vacanze di primavera", "carnevale": "Vacanze di Carnevale",
        "pasqua": "Vacanze di Pasqua", "natale": "Vacanze di Natale",
    },
}


def school_holiday_name(name: str, language: str) -> str:
    """Schulferien-Namen vereinheitlichen: «Winter» → «Winterferien» (nur bekannte Kurzformen)."""
    key = " ".join(name.split()).casefold()
    return SCHOOL_HOLIDAY_NAMES.get(normalize_language(language), {}).get(key, name)


def canton_of(code: str) -> str:
    """«CH-ZH-ZH-ZH» → «CH-ZH» (oberste Region unterhalb des Landes)."""
    return "-".join(code.split("-")[:2])


def region_label(code: str) -> str:
    """Kurzform für die Beschriftung: «CH-ZH» → «ZH», «CH-ZH-ZH-ZH» → «ZH-ZH-ZH»."""
    return code.split("-", 1)[1] if "-" in code else code


def _codes(items: Any) -> list[str]:
    if not isinstance(items, list):
        return []
    return [str(item.get("code")) for item in items if isinstance(item, dict) and isinstance(item.get("code"), str)]


def _date(value: Any) -> date | None:
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value.strip()[:10])
    except ValueError:
        return None


def matched_regions(item: dict, config: HolidayConfig, *, school: bool) -> list[str]:
    """Gewählte Regionen, für die der Eintrag gilt (Reihenfolge der Einstellung)."""
    subdivisions = _codes(item.get("subdivisions"))
    nationwide = item.get("nationwide") is True
    if not config.regions:
        return ["*"] if nationwide else []
    matched = [
        region for region in config.regions
        if nationwide or any(region == code or region.startswith(code + "-") for code in subdivisions)
    ]
    if not school:
        return matched
    groups = _codes(item.get("groups"))
    if not groups:
        return matched
    result = []
    for region in matched:
        chosen = [group for group in config.groups if canton_of(group) == canton_of(region)]
        if not chosen or any(group in chosen for group in groups):
            result.append(region)
    return result


def _key(kind: str, starts: date, ends: date, item: dict) -> str:
    stable = pick_text(item.get("name"), "EN") or ""
    digest = hashlib.sha256(f"{kind}|{stable.lower()}".encode()).hexdigest()[:16]
    return f"{kind}:{starts.isoformat()}:{ends.isoformat()}:{digest}"


def normalize(
    public_items: list[dict], school_items: list[dict], config: HolidayConfig, *, language: str, window: tuple[date, date],
) -> list[HolidayRecord]:
    """API-Einträge → Termine (zusammengefasst, gefiltert, sortiert)."""
    lang = normalize_language(language)
    merged: dict[str, dict[str, Any]] = {}
    public_types = config.public_types()
    sources = [(item, False) for item in public_items] + ([(item, True) for item in school_items] if config.school else [])
    for item, school in sources:
        holiday_type = item.get("type")
        if school:
            if holiday_type != "School":
                continue
            kind = "school"
        else:
            if holiday_type not in public_types:
                continue
            kind = PUBLIC_TYPES[holiday_type]
        starts, ends = _date(item.get("startDate")), _date(item.get("endDate"))
        if starts is None or ends is None or ends < starts or (ends - starts).days > 120:
            continue
        if ends < window[0] or starts > window[1]:
            continue
        regions = matched_regions(item, config, school=school)
        if not regions:
            continue
        key = _key(kind, starts, ends, item)
        entry = merged.get(key)
        if entry is None:
            entry = merged[key] = {
                "kind": kind, "starts": starts, "ends": ends, "item": item, "regions": [], "half_day": False, "comment": None,
            }
        for region in regions:
            if region not in entry["regions"]:
                entry["regions"].append(region)
        entry["half_day"] = entry["half_day"] or item.get("temporalScope") == "HalfDay"
        entry["comment"] = entry["comment"] or pick_text(item.get("comment"), lang.upper())

    records: list[HolidayRecord] = []
    for key, entry in merged.items():
        name = pick_text(entry["item"].get("name"), lang.upper()) or text(lang, f"holidays.type.{entry['kind']}")
        if entry["kind"] == "school":
            name = school_holiday_name(name, lang)
        regions = [region for region in config.regions if region in entry["regions"]] if config.regions else []
        partial = len(config.regions) > 1 and len(regions) < len(config.regions)
        title = f"{name} ({', '.join(region_label(region) for region in regions)})" if partial else name
        lines = []
        if entry["half_day"]:
            lines.append(entry["comment"] or text(lang, "holidays.halfDay"))
        elif entry["comment"]:
            lines.append(entry["comment"])
        lines.append(text(lang, f"holidays.type.{entry['kind']}"))
        if regions:
            lines.append(text(lang, "holidays.regions", regions=", ".join(region_label(region) for region in regions)))
        lines.append(text(lang, "holidays.source"))
        records.append(HolidayRecord(
            external_id=key, kind=entry["kind"], starts_on=entry["starts"], ends_on=entry["ends"], title=title[:MAX_TITLE],
            description="\n\n".join(lines)[:MAX_DESCRIPTION], regions=regions, half_day=entry["half_day"],
        ))
    records.sort(key=lambda record: (record.starts_on, record.ends_on, record.title))
    return records
