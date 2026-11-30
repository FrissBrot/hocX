"""Namensmaskierung (Entscheid 5: Standard an, abwählbar, vom Verein erzwingbar).

Ersetzt bekannte Namen der Personen des Vereins (Teilnehmende/Konten: Anzeigename, Vor- und
Nachname) durch stabile Platzhalter «Person 1», «Person 2» … - je Antwort fortlaufend in der
Reihenfolge des ersten Auftretens. Strukturierte Namenslisten (Anwesenheit, Zuständige, Ein- und
Austritte) und Freitext laufen durch dieselbe Ersetzung.

Grenze (muss die Oberfläche so sagen): Spitznamen, Abkürzungen, Namen von Personen ausserhalb der
Mitgliederliste und Namen in Bildern bleiben stehen.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Kürzere Namensteile werden nicht einzeln ersetzt (zu viele Fehltreffer: «Li», «Al» …)
MIN_PART_LENGTH = 3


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
            masker._pattern = re.compile(r"(?<!\w)(" + "|".join(re.escape(name) for name in alternatives) + r")(?!\w)", re.IGNORECASE)
        return masker

    def label(self, person_id: int) -> str:
        if person_id not in self._labels:
            self._labels[person_id] = f"Person {len(self._labels) + 1}"
        return self._labels[person_id]

    def mask(self, text: str | None) -> str:
        if not text or self._pattern is None:
            return text or ""
        return self._pattern.sub(lambda match: self.label(self._keys[match.group(0).lower()]), text)
