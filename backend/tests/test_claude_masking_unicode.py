"""Namensmaskierung des Claude-Zugriffs: Unicode-Schreibweisen.

Dieselbe Person kann als zusammengesetzter (NFC, «ü») oder zerlegter Buchstabe (NFD, «u» plus
Trema, z. B. aus macOS-Dateinamen oder Zwischenablagen) geschrieben sein; die Maskierung behandelt
beide Schreibweisen gleich. Läuft ohne Datenbank (``--noconftest``).
"""
from __future__ import annotations

import unicodedata

import pytest

from app.claude_access.masking import Masker

PEOPLE = [(1, "Jürgen", "Müller", "Jürgen Müller"), (2, "Anna", "Muster", "Anna Muster")]


@pytest.mark.parametrize("form", ["NFC", "NFD"])
@pytest.mark.parametrize("stored_form", ["NFC", "NFD"])
def test_names_are_masked_in_any_unicode_form(form, stored_form):
    people = [(pid, *(unicodedata.normalize(stored_form, part) for part in rest)) for pid, *rest in PEOPLE]
    text = unicodedata.normalize(form, "Jürgen Müller und Anna Muster sprechen mit Müller.")
    masked = Masker.from_people(people).mask(text)
    for name in ("Jürgen", "Müller", "Muster", "Anna"):
        assert name not in unicodedata.normalize("NFC", masked), masked


def test_case_folding_variants_are_masked():
    # «ſ» (langes s) und das Kelvin-Zeichen: Gross-/Kleinschreibung einheitlich per casefold
    masker = Masker.from_people([(1, "Rosa", "Kelvin", "Rosa Kelvin")])
    masked = masker.mask("Das war Ro\u017fa und \u212aelvin.")
    assert "Person 1" in masked


@pytest.mark.parametrize("text", ["Herr Strauß kam.", "HERR STRAUSS KAM."])
def test_sharp_s_is_masked_in_both_spellings(text):
    masked = Masker.from_people([(1, "Hans", "Strauß", "Hans Strauß")]).mask(text)
    assert "Person 1" in masked and "trau" not in masked.lower()


def test_dotless_i_variants_are_masked():
    masked = Masker.from_people([(1, "Ayşe", "Yıldız", "Ayşe Yıldız")]).mask("Yildiz, YILDIZ und Yıldız")
    assert masked == "Person 1, Person 1 und Person 1"


def test_unnumbered_view_uses_generic_placeholder():
    masker = Masker.from_people(PEOPLE)
    assert masker.mask_unnumbered("Anna Muster und Jürgen Müller") == "Person und Person"
    assert masker.mask("Jürgen Müller") == "Person 1"  # Nummerierung der Antwort unverändert
