"""Namensmaskierung (Entscheid 5: Standard an, abwählbar, vom Verein erzwingbar).

Ersetzt bekannte Namen der Personen des Vereins (Teilnehmende/Konten: Anzeigename, Vor- und
Nachname) durch stabile Platzhalter «Person 1», «Person 2» … - je Antwort fortlaufend in der
Reihenfolge des ersten Auftretens. Strukturierte Namenslisten (Anwesenheit, Zuständige, Ein- und
Austritte) und Freitext laufen durch dieselbe Ersetzung.

Mit der Namensmaskierung gehen auch Kontaktangaben nicht hinaus (Security-Review 1.10, Claude-
Connector Schritt 2): E-Mail-Adressen, Telefonnummern (CH und international), IBAN und AHV-Nummern
werden in jedem maskierten Text durch «[E-Mail]», «[Telefon]», «[IBAN]», «[AHV-Nr.]» ersetzt - vor den
Namen, damit eine Adresse wie «anna.muster@…» nicht halb ersetzt stehen bleibt.

Grenze (muss die Oberfläche so sagen): Spitznamen, Abkürzungen, Namen von Personen ausserhalb der
Mitgliederliste und Namen in Bildern bleiben stehen; Kontaktangaben in ungewöhnlicher Schreibweise
(z. B. «anna at beispiel punkt ch», Nummern in Worten) ebenfalls.
"""
from __future__ import annotations

import re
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

    @classmethod
    def from_people(cls, people: list[tuple[int, str | None, str | None, str | None]]) -> "Masker":
        """``people``: (id, first_name, last_name, display_name)."""
        masker = cls()
        variants: dict[str, int] = {}
        for person_id, first, last, display in people:
            first, last, display = (first or "").strip(), (last or "").strip(), (display or "").strip()
            for value in (display, f"{first} {last}".strip(), f"{last} {first}".strip(), f"{last}, {first}".strip(", ")):
                if len(value) >= MIN_PART_LENGTH:
                    variants.setdefault(value.lower(), person_id)
            for part in (first, last):
                if len(part) >= MIN_PART_LENGTH:
                    variants.setdefault(part.lower(), person_id)
        masker._keys = variants
        if variants:
            alternatives = sorted(variants, key=len, reverse=True)
            # Grenzen ohne «_»: auch «Anna_Muster.jpg» (Dateinamen) wird ersetzt
            masker._pattern = re.compile(r"(?<![^\W_])(" + "|".join(re.escape(name) for name in alternatives) + r")(?![^\W_])", re.IGNORECASE)
        return masker

    def label(self, person_id: int) -> str:
        if person_id not in self._labels:
            self._labels[person_id] = f"Person {len(self._labels) + 1}"
        return self._labels[person_id]

    def mask(self, text: str | None) -> str:
        """Kontaktangaben und bekannte Namen ersetzen (Kontaktangaben zuerst, siehe oben)."""
        if not text:
            return ""
        text = mask_contacts(text)
        if self._pattern is None:
            return text
        return self._pattern.sub(lambda match: self.label(self._keys[match.group(0).lower()]), text)
