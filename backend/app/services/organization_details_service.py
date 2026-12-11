"""Stammdaten der Organisation (1.15): Adresse, Kontakt, Bank/IBAN, UID/Handelsregister, freier Text.

Eine Zeile je Mandant in ``tenant_organization_details`` (Migration 1030). Die A4-Fusszeile der
Dokumente übernimmt diese Werte standardmässig (``documents/brand.py::footer_contact_lines``); ein
Brand-Profil kann einzelne Angaben bewusst übersteuern. Die Felder sind so geschnitten, dass die
Schweizer QR-Rechnung (Finanzen) sie später übernehmen kann: Adresse in Teilen (Strasse,
Hausnummer, PLZ, Ort, Land; Längen nach QR-Rechnung), IBAN kompakt und mit Prüfziffer geprüft.

Klassifizierung: Angaben für Dokumente (Fusszeile), Bank/IBAN intern - Lesen und Ändern nur mit
``settings.manage`` (Route ``routes/organization_details.py``), keine Ausgabe über öffentliche
Seiten oder den Claude-Connector, nur über die Fusszeile von Dokumenten.
"""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from app.models import TenantOrganizationDetails

# Längen wie die Datenbank (Migration 1030)
LIMITS: dict[str, int] = {
    "street": 70,
    "house_number": 16,
    "address_extra": 300,
    "postal_code": 16,
    "city": 35,
    "phone": 40,
    "email": 200,
    "website": 200,
    "bank_name": 120,
    "iban": 34,
    "uid": 120,
    "footer_note": 300,
}
FIELDS: tuple[str, ...] = ("street", "house_number", "address_extra", "postal_code", "city", "country", "phone", "email", "website", "bank_name", "iban", "uid", "footer_note")
ADDRESS_PARTS: tuple[str, ...] = ("street", "house_number", "address_extra", "postal_code", "city", "country")

# Erwartete IBAN-Längen (Rest: 15-34 Zeichen, nur Prüfziffer)
IBAN_LENGTHS = {"CH": 21, "LI": 21, "DE": 22, "AT": 20, "FR": 27, "IT": 27, "LU": 20, "NL": 18, "BE": 16, "ES": 24, "GB": 22}
_IBAN = re.compile(r"^[A-Z]{2}\d{2}[A-Z0-9]{11,30}$")
_UID = re.compile(r"^CHE[-\s.]?(\d{3})[.\s]?(\d{3})[.\s]?(\d{3})(\s.*)?$", re.IGNORECASE)
_UID_START = re.compile(r"^CHE(\b|[-\s.]?\d)", re.IGNORECASE)
_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_WEBSITE = re.compile(r"^(https?://)?[^\s/@]+\.[^\s@]+$", re.IGNORECASE)
_PHONE = re.compile(r"^[0-9+()/.\- ]{3,40}$")
_POSTAL_CODE = re.compile(r"^[A-Za-z0-9 -]{1,16}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class OrganizationDetailsError(ValueError):
    """Ungültige Angabe; ``str(exc)`` ist ein stabiler Code (Frontend übersetzt)."""

    def __init__(self, field: str, code: str) -> None:
        super().__init__(f"{field}:{code}")
        self.field = field
        self.code = code


def normalize_iban(value: str) -> str:
    return re.sub(r"\s+", "", value or "").upper()


def iban_valid(value: str) -> bool:
    """IBAN mit Prüfziffer (ISO 13616, mod 97); für bekannte Länder (CH/LI …) auch die Länge."""
    compact = normalize_iban(value)
    if not _IBAN.match(compact):
        return False
    expected = IBAN_LENGTHS.get(compact[:2])
    if expected is not None and len(compact) != expected:
        return False
    digits = "".join(str(int(char, 36)) for char in compact[4:] + compact[:4])
    return int(digits) % 97 == 1


def format_iban(value: str) -> str:
    compact = normalize_iban(value)
    return " ".join(compact[index:index + 4] for index in range(0, len(compact), 4))


def uid_check_digit_valid(digits: str) -> bool:
    """Schweizer UID (CHE-123.456.789): Prüfziffer modulo 11 mit Gewichten 5,4,3,2,7,6,5,4."""
    if not re.fullmatch(r"\d{9}", digits):
        return False
    total = sum(int(digit) * weight for digit, weight in zip(digits[:8], (5, 4, 3, 2, 7, 6, 5, 4)))
    check = 11 - total % 11
    check = 0 if check == 11 else check
    return check != 10 and check == int(digits[8])


def normalize_uid(value: str) -> str:
    """UID/Handelsregister: beginnt die Angabe mit «CHE», muss es eine gültige UID sein (wird als
    CHE-123.456.789 geschrieben, Zusatz wie «MWST» bleibt); sonst freier Text (Handelsregister)."""
    value = value.strip()
    if not value or not _UID_START.match(value):
        return value
    match = _UID.match(value)
    if not match:
        raise OrganizationDetailsError("uid", "uid_format")
    digits = "".join(match.group(index) for index in (1, 2, 3))
    if not uid_check_digit_valid(digits):
        raise OrganizationDetailsError("uid", "uid_check_digit")
    suffix = (match.group(4) or "").strip()
    return f"CHE-{digits[:3]}.{digits[3:6]}.{digits[6:]}" + (f" {suffix}" if suffix else "")


class OrganizationDetailsData(BaseModel):
    """Lesen und Schreiben (alle Felder optional, leer = nicht erfasst)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    street: str = Field("", max_length=LIMITS["street"])
    house_number: str = Field("", max_length=LIMITS["house_number"])
    address_extra: str = Field("", max_length=LIMITS["address_extra"])
    postal_code: str = Field("", max_length=LIMITS["postal_code"])
    city: str = Field("", max_length=LIMITS["city"])
    country: str = Field("CH", pattern=r"^[A-Z]{2}$")
    phone: str = Field("", max_length=LIMITS["phone"])
    email: str = Field("", max_length=LIMITS["email"])
    website: str = Field("", max_length=LIMITS["website"])
    bank_name: str = Field("", max_length=LIMITS["bank_name"])
    iban: str = Field("", max_length=42)
    uid: str = Field("", max_length=LIMITS["uid"])
    footer_note: str = Field("", max_length=LIMITS["footer_note"])

    @field_validator("*", mode="before")
    @classmethod
    def _no_control_chars(cls, value: Any) -> Any:
        # Einzeilige Angaben: Zeilenumbrüche und Steuerzeichen werden zu Leerzeichen
        return _CONTROL.sub(" ", value) if isinstance(value, str) else value


def validate(data: OrganizationDetailsData) -> OrganizationDetailsData:
    """Formate prüfen und normalisieren; wirft OrganizationDetailsError(feld, code)."""
    values = data.model_dump()
    if values["iban"]:
        if not iban_valid(values["iban"]):
            raise OrganizationDetailsError("iban", "iban_invalid")
        values["iban"] = normalize_iban(values["iban"])
    values["uid"] = normalize_uid(values["uid"])
    if len(values["uid"]) > LIMITS["uid"]:
        raise OrganizationDetailsError("uid", "too_long")
    if values["email"] and not _EMAIL.match(values["email"]):
        raise OrganizationDetailsError("email", "email_invalid")
    if values["website"] and not _WEBSITE.match(values["website"]):
        raise OrganizationDetailsError("website", "website_invalid")
    if values["phone"] and not _PHONE.match(values["phone"]):
        raise OrganizationDetailsError("phone", "phone_invalid")
    if values["postal_code"] and not _POSTAL_CODE.match(values["postal_code"]):
        raise OrganizationDetailsError("postal_code", "postal_code_invalid")
    if values["country"] in ("CH", "LI") and values["postal_code"] and not re.fullmatch(r"\d{4}", values["postal_code"]):
        raise OrganizationDetailsError("postal_code", "postal_code_invalid")
    return OrganizationDetailsData.model_validate(values)


def get_details(db: Session, tenant_id: int) -> TenantOrganizationDetails | None:
    return db.get(TenantOrganizationDetails, tenant_id)


def details_dict(row: TenantOrganizationDetails | None) -> dict[str, str]:
    """Alle Felder als Text (fehlende Zeile = alles leer, Land CH)."""
    if row is None:
        return OrganizationDetailsData().model_dump()
    return {field: getattr(row, field) or ("CH" if field == "country" else "") for field in FIELDS}


def update_details(db: Session, tenant_id: int, data: OrganizationDetailsData, *, user_id: int | None) -> tuple[TenantOrganizationDetails, list[str]]:
    """Speichert die geprüften Angaben (ohne Commit); gibt die geänderten Feldnamen zurück."""
    from datetime import UTC, datetime

    clean = validate(data).model_dump()
    row = db.get(TenantOrganizationDetails, tenant_id, with_for_update=True)
    before = details_dict(row)
    if row is None:
        row = TenantOrganizationDetails(tenant_id=tenant_id)
        db.add(row)
    changed = [field for field in FIELDS if before.get(field) != clean[field]]
    for field in FIELDS:
        setattr(row, field, clean[field])
    row.updated_at = datetime.now(UTC)
    row.updated_by = user_id
    db.flush()
    return row, changed


# ── Darstellung (Fusszeile, Bindings) ─────────────────────────────────────────


def address_parts(values: dict[str, str]) -> list[str]:
    """Adresse als Zeilen: Zusatz, «Strasse Nr.», «PLZ Ort» (Ausland: «LI-9490 Vaduz»)."""
    street = " ".join(part for part in (values.get("street", "").strip(), values.get("house_number", "").strip()) if part)
    place = " ".join(part for part in (values.get("postal_code", "").strip(), values.get("city", "").strip()) if part)
    country = (values.get("country") or "CH").strip().upper()
    if place and country != "CH":
        place = f"{country}-{place}"
    return [line for line in (values.get("address_extra", "").strip(), street, place) if line]


def bank_line(values: dict[str, str]) -> str:
    iban = values.get("iban", "").strip()
    parts = [values.get("bank_name", "").strip(), f"IBAN {format_iban(iban)}" if iban else ""]
    return " · ".join(part for part in parts if part)
