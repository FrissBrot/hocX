"""Postadressblock einer Person in Schweizer Form - wiederverwendbar (hocX 1.18, P9).

Rein textlich, ohne Datenbankzugriff und ohne Rechteprüfung: der Aufrufer stellt die Werte
bereit und hat die Sicht geprüft (``participants.contact_details`` für fremde Kontaktdaten, siehe
``services/person_contact_service.py``). Genutzt vom Document Studio (Adressliste, Serienbrief)
und von den Finanzen (Rechnungsadresse, F4) - die Finanzen halten ihren eigenen Rechnungs-Snapshot,
formatieren ihn aber über diese Stelle, damit die Adresse überall gleich aussieht.

Form (Schweizer Norm, leere Zeilen entfallen)::

    Empfängername
    Adresszusatz            (z. B. «c/o …», Postfach)
    Strasse Hausnummer
    PLZ Ort
    Land                    (nur wenn nicht das Standardland, Standard CH)

Das Land steht als ISO-Code (zwei Buchstaben, wie ``person_contact.country``); wer einen
Klartextnamen braucht, gibt ``country_name`` an (z. B. die Übersetzung im Document Studio).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

DEFAULT_COUNTRY = "CH"

__all__ = ["Address", "address_from", "format_lines", "format_block", "has_address"]


@dataclass(frozen=True)
class Address:
    """Felder eines Adressblocks, gleich benannt wie in ``person_contact`` (P1)."""

    address_extra: str | None = None
    street: str | None = None
    zip: str | None = None
    town: str | None = None
    country: str | None = None


def _clean(value: Any) -> str:
    """Whitespace normalisieren; ``None`` wird zu ``""``."""
    return " ".join(str(value).split()) if value is not None else ""


def address_from(contact: Any) -> Address:
    """Adressfelder aus einem beliebigen Objekt mit gleich benannten Attributen lesen
    (``ContactData`` der Personen, ein Rechnungs-Snapshot der Finanzen …)."""
    if isinstance(contact, Address):
        return contact
    return Address(
        address_extra=getattr(contact, "address_extra", None),
        street=getattr(contact, "street", None),
        zip=getattr(contact, "zip", None),
        town=getattr(contact, "town", None),
        country=getattr(contact, "country", None),
    )


def format_lines(
    contact: Any,
    *,
    recipient_name: str | None = None,
    country_default: str = DEFAULT_COUNTRY,
    country_name: Callable[[str], str] | None = None,
) -> list[str]:
    """Die Zeilen des Adressblocks (ohne leere Zeilen). ``country_name`` bildet einen ISO-Code
    auf einen Klartextnamen ab, sonst steht der Code."""
    address = address_from(contact)
    lines: list[str] = []
    for value in (recipient_name, address.address_extra, address.street):
        line = _clean(value)
        if line:
            lines.append(line)
    zip_town = " ".join(part for part in (_clean(address.zip), _clean(address.town)) if part)
    if zip_town:
        lines.append(zip_town)
    country = _clean(address.country).upper()
    if country and country != (country_default or "").upper():
        lines.append(country_name(country) if country_name else country)
    return lines


def format_block(
    contact: Any,
    *,
    recipient_name: str | None = None,
    country_default: str = DEFAULT_COUNTRY,
    country_name: Callable[[str], str] | None = None,
) -> str:
    """Mehrzeiliger Adressblock (``\\n``-getrennt); leer, wenn weder Name noch Adresse vorliegen."""
    return "\n".join(
        format_lines(contact, recipient_name=recipient_name, country_default=country_default, country_name=country_name)
    )


def has_address(contact: Any) -> bool:
    """Wahr, sobald irgendein Adressfeld (ohne Land) einen Wert hat."""
    address = address_from(contact)
    return any(_clean(value) for value in (address.address_extra, address.street, address.zip, address.town))
