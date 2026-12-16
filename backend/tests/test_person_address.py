"""Adressblock in Schweizer Form (hocX 1.18, P9, services/person_address.py).

Rein textlich, ohne Datenbank - läuft als reiner Einheitstest. Finanzen (F4) nutzen dieselbe Stelle
für die Rechnungsadresse; die Fälle hier sind der gemeinsame Vertrag."""
from __future__ import annotations

from app.services import person_address
from app.services.person_address import Address


def _addr(**kwargs) -> Address:
    return Address(**kwargs)


def test_block_ch_order_and_no_country():
    block = person_address.format_block(
        _addr(street="Musterstrasse 1", zip="8000", town="Zürich", country="CH"),
        recipient_name="Anna Muster",
    )
    assert block == "Anna Muster\nMusterstrasse 1\n8000 Zürich"


def test_block_foreign_shows_country_code():
    block = person_address.format_block(
        _addr(street="Hauptweg 5", zip="79540", town="Lörrach", country="DE"),
        recipient_name="Ben Berg",
    )
    assert block == "Ben Berg\nHauptweg 5\n79540 Lörrach\nDE"


def test_block_country_name_resolver():
    block = person_address.format_block(
        _addr(street="Hauptweg 5", zip="79540", town="Lörrach", country="de"),
        recipient_name="Ben Berg",
        country_name={"DE": "Deutschland"}.get,
    )
    assert block.endswith("\nDeutschland")


def test_block_address_extra_line_between_name_and_street():
    block = person_address.format_block(
        _addr(address_extra="c/o Verein", street="Weg 2", zip="3000", town="Bern"),
        recipient_name="Clara",
    )
    assert block == "Clara\nc/o Verein\nWeg 2\n3000 Bern"


def test_block_empty_fields_drop_lines():
    assert person_address.format_block(_addr(town="Bern"), recipient_name="  ") == "Bern"
    assert person_address.format_block(_addr()) == ""
    # nur PLZ oder nur Ort: die Zeile enthält, was da ist
    assert person_address.format_block(_addr(zip="4000")) == "4000"


def test_custom_default_country():
    block = person_address.format_block(_addr(town="Wien", country="AT"), country_default="AT")
    assert block == "Wien"  # AT ist Standardland → kein Länderzeile


def test_has_address_ignores_country_only():
    assert person_address.has_address(_addr(street="Weg 1"))
    assert not person_address.has_address(_addr(country="CH"))
    assert not person_address.has_address(_addr())


def test_accepts_duck_typed_object():
    class Snapshot:
        address_extra = None
        street = "Seeweg 9"
        zip = "6000"
        town = "Luzern"
        country = "CH"

    assert person_address.format_block(Snapshot(), recipient_name="Verein X") == "Verein X\nSeeweg 9\n6000 Luzern"
