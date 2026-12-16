"""Namensmaskierung (Entscheid 5: Standard an, abwählbar, vom Verein erzwingbar).

Ersetzt bekannte Namen der Personen des Vereins (Teilnehmende/Konten: Anzeigename, Vor- und
Nachname) durch stabile Platzhalter «Person 1», «Person 2» … - je Antwort fortlaufend in der
Reihenfolge des ersten Auftretens. Strukturierte Namenslisten (Anwesenheit, Zuständige, Ein- und
Austritte) und Freitext laufen durch dieselbe Ersetzung.

Mit der Namensmaskierung gehen auch Kontaktangaben nicht hinaus (Security-Review 1.10, Claude-
Connector Schritt 2): E-Mail-Adressen, Telefonnummern (CH und international), IBAN und AHV-Nummern
werden in jedem maskierten Text durch «[E-Mail]», «[Telefon]», «[IBAN]», «[AHV-Nr.]» ersetzt - vor den
Namen, damit eine Adresse wie «anna.muster@…» nicht halb ersetzt stehen bleibt.

Umkehrbar (1.17, Paket T0, für den KI-Assistenten): ``unmask`` setzt in einem Text die echten Namen
der Platzhalter wieder ein, die DIESER Masker vergeben hat (nur «Person n», Kontaktangaben bleiben
ersetzt); ``person_for_label`` löst «Person 3» aus einem Werkzeugargument in die Personen-ID auf. Der
Assistent nutzt dafür einen Masker je Frage (Nummerierung über alle Werkzeugaufrufe stabil).

Erfasste Übernamen (``app_user.nickname``, 1.17) zählen als Name der Person und werden ebenfalls
ersetzt («Flamme» → «Person 3»); ``unmask`` setzt dafür den Namen der Person ein.

Grenze (muss die Oberfläche so sagen): nicht erfasste Spitznamen, Abkürzungen, Namen von Personen ausserhalb der
Mitgliederliste und Namen in Bildern bleiben stehen; Kontaktangaben in ungewöhnlicher Schreibweise
(z. B. «anna at beispiel punkt ch», Nummern in Worten) ebenfalls.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# Kürzere Namensteile werden nicht einzeln ersetzt (zu viele Fehltreffer: «Li», «Al» …)
MIN_PART_LENGTH = 3

EMAIL_PLACEHOLDER = "[E-Mail]"
PHONE_PLACEHOLDER = "[Telefon]"
IBAN_PLACEHOLDER = "[IBAN]"
AHV_PLACEHOLDER = "[AHV-Nr.]"

_EMAIL = re.compile(r"(?<![\w.%+-])[\w.%+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}(?![\w-])")
# IBAN: Länderkennung (auch klein), zwei Prüfziffern, 11-30 Zeichen - zusammen oder in Vierergruppen
# (Leerzeichen oder Bindestrich); die Gruppen bleiben gross/Ziffern, sonst passten gewöhnliche Wörter
_IBAN = re.compile(r"(?<![\w])(?i:[A-Z]{2})\d{2}(?:[ -]?[A-Z0-9]{4}){2,7}(?:[ -]?[A-Z0-9]{1,4})?(?![\w])")
# AHV-Nummer (AHVN13): 756.1234.5678.97, auch mit Leerzeichen, Bindestrich oder ohne Trennzeichen;
# direkt nach «Nr.» ebenfalls (nur eine vorangehende Zahl schliesst aus)
_AHV = re.compile(r"(?<!\d)(?<!\d\.)756[. -]?\d{4}[. -]?\d{4}[. -]?\d{2}(?![\w]|\.\d)")
_SEP = r"(?:[ ]?[/.\-][ ]?|[ ])?"
# Beginn einer Nummer: nicht mitten in einem Wort, einer Zahl oder einem Pfad; nach «Tel:», «Tel.»
# oder «tel:» schon (nur eine Ziffer vor «.»/«:» schliesst aus: Versionen, Uhrzeiten)
_PHONE_START = r"(?<![\w+/])(?<!\d[.:])"
# International: +41 79 123 45 67, 0041 79 123 45 67, +41 (0)79 …, +49 30 1234567, +1 (555) 123-4567
_PHONE_INTL = re.compile(
    _PHONE_START + r"(?:\+|00)[1-9]\d{0,2}(?:[ ]?\(0\))?(?:" + _SEP + r"(?:\(\d{1,4}\)|\d{1,4})){2,6}(?![\w]|[.,]\d)"
)
# Schweiz national: 079 123 45 67, 044/123 45 67, 079-123-45-67, 0791234567 (genau zehn Ziffern,
# Vorwahl 0 + Ziffer ≠ 0 - Datumsangaben wie 01.02.2026 passen so nie)
_PHONE_CH = re.compile(_PHONE_START + r"(?:0[1-9]\d|\(0[1-9]\d\))" + _SEP + r"\d{3}" + _SEP + r"\d{2}" + _SEP + r"\d{2}(?![\w]|[.,]\d)")


def _phone_intl(match: re.Match[str]) -> str:
    # 8-15 Ziffern (E.164 ohne Präfix «00»), sonst eher eine Zahlenreihe als eine Telefonnummer
    digits = sum(char.isdigit() for char in match.group(0)) - (2 if match.group(0).startswith("00") else 0)
    return PHONE_PLACEHOLDER if 8 <= digits <= 15 else match.group(0)


def _fold_accents(value: str) -> str:
    return "".join(char for char in unicodedata.normalize("NFKD", value or "") if not unicodedata.combining(char)).casefold()


def _nfc(value: str) -> str:
    return unicodedata.normalize("NFC", value)


GENERIC_LABEL = "Person"


def _add_variant(variants: dict[str, int], value: str, person_id: int) -> None:
    """Schlüssel klein (lower) und gefaltet (casefold): «Strauß» trifft so «Strauß» und «STRAUSS»
    (re.IGNORECASE setzt «ß» nicht mit «ss» gleich)."""
    for key in (value.lower(), value.casefold()):
        variants.setdefault(key, person_id)


def mask_contacts(text: str) -> str:
    """Ersetzt E-Mail-Adressen, IBAN, AHV-Nummern und Telefonnummern durch Platzhalter."""
    if not text:
        return text
    text = _EMAIL.sub(EMAIL_PLACEHOLDER, text)
    text = _IBAN.sub(IBAN_PLACEHOLDER, text)
    text = _AHV.sub(AHV_PLACEHOLDER, text)
    text = _PHONE_INTL.sub(_phone_intl, text)
    return _PHONE_CH.sub(PHONE_PLACEHOLDER, text)


@dataclass
class Masker:
    # Name (klein) -> Personenschlüssel
    _keys: dict[str, int] = field(default_factory=dict)
    _labels: dict[int, str] = field(default_factory=dict)
    _pattern: re.Pattern[str] | None = None
    # Platzhalter ohne Nummer («Person»), z. B. zum Abgleichen eines Filters mit dem maskierten Titel
    _unnumbered: bool = False
    # Treffer ohne direkten Schlüssel (siehe _person_for): Ergebnis je Schreibweise merken
    _fallback: dict[str, int | None] = field(default_factory=dict)
    # Personen-ID -> Name zum Wiedereinsetzen (Anzeigename, sonst «Vorname Nachname»)
    _names: dict[int, str] = field(default_factory=dict)

    @classmethod
    def from_people(cls, people: list[tuple]) -> "Masker":
        """``people``: (id, first_name, last_name, display_name) oder zusätzlich nickname (Übername)."""
        masker = cls()
        variants: dict[str, int] = {}
        nicknames: list[tuple[str, int]] = []
        for person in people:
            person_id, first, last, display = person[:4]
            nickname = (_nfc(person[4] or "")).strip() if len(person) > 4 else ""
            if len(nickname) >= MIN_PART_LENGTH:
                nicknames.append((nickname, person_id))
            # NFC: «ü» als ein Zeichen oder als «u» plus Trema (macOS, Zwischenablage) ist derselbe Name
            first, last, display = (_nfc(first or "")).strip(), (_nfc(last or "")).strip(), (_nfc(display or "")).strip()
            name = display or f"{first} {last}".strip()
            if name:
                masker._names[person_id] = name
            for value in (display, f"{first} {last}".strip(), f"{last} {first}".strip(), f"{last}, {first}".strip(", ")):
                if len(value) >= MIN_PART_LENGTH:
                    _add_variant(variants, value, person_id)
            for part in (first, last):
                if len(part) >= MIN_PART_LENGTH:
                    _add_variant(variants, part, person_id)
        # Übernamen erst nach allen echten Namen: ein Übername gleich dem Namen einer anderen Person
        # übernimmt deren Schlüssel nicht (setdefault)
        for nickname, person_id in nicknames:
            _add_variant(variants, nickname, person_id)
        masker._keys = variants
        if variants:
            alternatives = sorted(variants, key=len, reverse=True)
            # Grenzen ohne «_»: auch «Anna_Muster.jpg» (Dateinamen) wird ersetzt
            masker._pattern = re.compile(r"(?<![^\W_])(" + "|".join(re.escape(name) for name in alternatives) + r")(?![^\W_])", re.IGNORECASE)
        return masker

    def label(self, person_id: int | None) -> str:
        if person_id is None or self._unnumbered:
            return GENERIC_LABEL
        if person_id not in self._labels:
            self._labels[person_id] = f"Person {len(self._labels) + 1}"
        return self._labels[person_id]

    def mask_unnumbered(self, text: str | None) -> str:
        """Wie ``mask``, aber mit Platzhalter ohne Nummer («Person»); verändert die Nummerierung dieser
        Antwort nicht (zum Abgleichen eines Filters mit dem maskierten Titel)."""
        return Masker(_keys=self._keys, _pattern=self._pattern, _unnumbered=True, _names=self._names).mask(text)

    def _person_for(self, found: str) -> int | None:
        """Schlüssel zu einem Treffer des Musters. re.IGNORECASE und casefold/lower decken sich nicht
        bei jedem Zeichen (z. B. «ı»); dann über das Muster je Schlüssel suchen, nie werfen."""
        for key in (found.casefold(), found.lower()):
            if key in self._keys:
                return self._keys[key]
        if found not in self._fallback:
            self._fallback[found] = next(
                (person_id for key, person_id in self._keys.items() if re.fullmatch(re.escape(key), found, re.IGNORECASE)), None
            )
        return self._fallback[found]

    def mask(self, text: str | None) -> str:
        """Kontaktangaben und bekannte Namen ersetzen (Kontaktangaben zuerst, siehe oben)."""
        if not text:
            return ""
        text = mask_contacts(unicodedata.normalize("NFC", text))
        if self._pattern is None:
            return text
        return self._pattern.sub(lambda match: self.label(self._person_for(match.group(0))), text)

    def is_name_fragment(self, word: str) -> bool:
        """``word`` steckt (ohne Gross/klein und Akzente) in einem bekannten Namen - für Suchwörter mit
        Namensmaskierung (Paket W): sonst liesse sich ein Teil eines Namens einer Nummer zuordnen."""
        folded = _fold_accents(word)
        return bool(folded) and any(folded in _fold_accents(key) for key in self._keys)

    def person_for_label(self, label: str | None) -> int | None:
        """Personen-ID zu einem Platzhalter, den dieser Masker vergeben hat («Person 3»), sonst None.
        Für Werkzeugargumente des Assistenten: das Modell nennt nur Platzhalter, hocX löst sie auf."""
        match = _LABEL.fullmatch((label or "").strip())
        if match is None:
            return None
        wanted = f"{GENERIC_LABEL} {int(match.group(1))}"
        return next((person_id for person_id, given in self._labels.items() if given == wanted), None)

    def without_placeholders(self, text: str) -> str:
        """Text ohne Platzhalter «Person n» (Prüfung eines Suchtexts auf Klarnamen)."""
        return _LABEL_IN_TEXT.sub(" ", text or "")

    def resolve_argument(self, text: str | None) -> str:
        """Werkzeugargument: Platzhalter dieses Maskers zum Namen auflösen (wie ``unmask``)."""
        return self.unmask(text)

    def unmask(self, text: str | None) -> str:
        """Setzt für jeden Platzhalter, den dieser Masker vergeben hat, den echten Namen wieder ein
        (Antwort an die Person in hocX). Unbekannte Nummern («Person 99») und Kontaktplatzhalter
        bleiben stehen - das Modell kann so keinen Namen erraten lassen, den es nicht gesehen hat."""
        if not text:
            return ""
        by_label = {label: self._names.get(person_id) for person_id, label in self._labels.items()}

        def replace(match: re.Match[str]) -> str:
            name = by_label.get(f"{GENERIC_LABEL} {int(match.group(1))}")
            return name or match.group(0)

        return _LABEL_IN_TEXT.sub(replace, text)


# Platzhalter «Person 12» (ganzes Wort; «Person 1» trifft nie in «Person 12»)
_LABEL = re.compile(GENERIC_LABEL + r" (\d{1,6})")
_LABEL_IN_TEXT = re.compile(r"(?<![^\W_])" + GENERIC_LABEL + r" (\d{1,6})(?![\d])")


def masker_for_tenant(db, tenant_id: int) -> Masker:
    """Masker mit allen Konten des Mandanten (Anzeigename, Vor- und Nachname, Übername)."""
    from sqlalchemy import select

    from app.models import AppUser

    rows = db.execute(
        select(AppUser.id, AppUser.first_name, AppUser.last_name, AppUser.display_name, AppUser.nickname).where(AppUser.tenant_id == tenant_id)
    ).all()
    # Übernamen (1.17) werden wie Namen ersetzt
    return Masker.from_people([(row.id, row.first_name, row.last_name, row.display_name, row.nickname) for row in rows])
