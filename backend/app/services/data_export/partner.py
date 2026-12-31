"""Datenauskunft je Geschäftspartner (1.19 GP1; DSG Art. 25, DSGVO Art. 15).

Enthält seit 1.19 GP3 auch die an den Partner ausgestellten Rechnungen und ihre Zahlungen, seit GP4 die
Zahler-Zuordnungen (für welche Mitglieder er zahlt), seit P5 die Kundenakte (Ansprechpersonen, Notizen).
Eine Ansprechperson erhält ihre eigene Auskunft (``build_contact_archive``, mit ihrer Kontakt-Notiz), ohne die
übrigen Kontakte; die Auskunft der Firma nennt die Ansprechpersonen ohne diese Notiz.
Eltern und andere Dritte haben kein Konto in hocX: ihre Auskunft löst die Organisation aus
(``participants.export``, Zwei-Faktor). Gleiches Format wie die Auskunft je Person
(``personal.py``): ZIP mit Arbeitsmappe, ``daten.json`` und LIESMICH, immer passwortgeschützt
(SECURITY-RULES 4.4). Die Daten eines Mitglieds-Partners stehen in der Auskunft des Mitglieds.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.documents.strings import normalize_language
from app.models import Tenant
from app.models.partner_entities import BusinessPartner, PartnerContact
from app.services import business_partner_service as partners
from app.services import partner_crm_service
from app.services.data_export import workbook
from app.services.data_export.archive import EncryptedZip
from app.services.data_export.personal import _cell, _json_default, _t
from app.services.todo_fine_service import today

CONTACT_COLUMNS = ["first_name", "last_name", "function", "email", "phone", "is_primary", "note", "created_at", "archived_at", "anonymized_at"]
# In der Auskunft der Firma ohne die persönliche Notiz der Ansprechperson (Entscheid Nutzer 30.12.2026):
# sie steht nur in der Auskunft je Ansprechperson. Die Verlauf-Notizen der Firma bleiben.
FIRM_CONTACT_COLUMNS = [column for column in CONTACT_COLUMNS if column != "note"]

SECTIONS: dict[str, list[str]] = {
    "business_partner": [
        "number", "kind", "name", "first_name", "last_name", "address_extra", "street", "building_number", "zip", "town",
        "country", "email", "preferred_language", "iban", "note", "roles", "source", "status", "created_at", "archived_at",
    ],
    "partner_links": ["source", "external_id", "kind", "state", "updated_at"],
    # Rechnungen an den Partner (1.19 GP3), gleiche Spalten wie in der Auskunft je Person
    "invoices": ["number", "issue_date", "due_date", "total", "paid", "fees", "fees_paid", "currency", "status", "reference"],
    "invoice_payments": ["number", "paid_on", "amount", "currency", "source"],
    # Zahler-Zuordnungen (1.19 GP4): für welche Mitglieder der Partner zahlt
    "payer_links": ["direction", "other", "status", "source", "valid_from", "valid_to"],
    # Lieferantenrechnungen des Partners (1.19 GP6)
    "supplier_invoices": ["number", "supplier_reference", "invoice_date", "due_date", "total", "paid", "currency", "status", "iban"],
    # Kundenakte (1.19 P5)
    "partner_contacts": FIRM_CONTACT_COLUMNS,
    "partner_notes": ["text", "created_at"],
}


def build_archive(db: Session, partner: BusinessPartner, *, password: str, language: str | None) -> tuple[EncryptedZip, str, dict[str, list[dict[str, Any]]]]:
    lang = normalize_language(language)
    data = partners.disclosure(db, partner)
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == partner.tenant_id)) or ""
    readme = _t(lang, "partnerReadme", number=str(partner.number), tenant=tenant_name, date=today().strftime("%d.%m.%Y"))
    archive = _archive(lang, data, SECTIONS, tenant_name, readme, password)
    filename = f"{_t(lang, 'file.personalPrefix')}-{_t(lang, 'file.partnerPrefix')}-{partner.number}-{today():%Y%m%d}.zip"
    return archive, filename, data


def build_contact_archive(db: Session, partner: BusinessPartner, contact: PartnerContact, *, password: str,
                          language: str | None) -> tuple[EncryptedZip, str, dict[str, list[dict[str, Any]]]]:
    """Auskunft für eine Ansprechperson (1.19 P5): nur ihr eigener Datensatz und die Firma, zu der sie gehört
    (Name und Nummer), keine Notizen (Verlauf der Firma) und keine anderen Kontakte."""
    lang = normalize_language(language)
    data = {
        "business_partner": [{"number": partner.number, "kind": partner.kind, "name": partner.name}],
        "partner_contacts": [partner_crm_service.contact_disclosure_row(contact)],
    }
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == partner.tenant_id)) or ""
    readme = _t(lang, "contactReadme", number=str(partner.number), tenant=tenant_name, date=today().strftime("%d.%m.%Y"))
    sections = {"business_partner": ["number", "kind", "name"], "partner_contacts": CONTACT_COLUMNS}
    archive = _archive(lang, data, sections, tenant_name, readme, password)
    filename = f"{_t(lang, 'file.personalPrefix')}-{_t(lang, 'file.partnerPrefix')}-{partner.number}-{_t(lang, 'file.contactPrefix')}-{today():%Y%m%d}.zip"
    return archive, filename, data


def _archive(lang: str, data: dict[str, list[dict[str, Any]]], sections: dict[str, list[str]], tenant_name: str, readme: str,
             password: str) -> EncryptedZip:
    sheets = [
        workbook.Sheet(
            title=_t(lang, f"section.{section}"),
            headers=[_t(lang, f"col.{column}") for column in columns],
            rows=[[_cell(item.get(column)) for column in columns] for item in data.get(section, [])],
        )
        for section, columns in sections.items()
    ]
    archive = EncryptedZip(password)
    try:
        archive.add_bytes(f"{_t(lang, 'file.workbook')}.xlsx", workbook.build(sheets))
        archive.add_bytes("daten.json", json.dumps(
            {"tenant": tenant_name, "generated_at": datetime.now().isoformat(timespec="seconds"), **data},
            ensure_ascii=False, indent=2, default=_json_default,
        ).encode("utf-8"))
        archive.add_bytes(f"{_t(lang, 'file.readme')}.txt", readme.replace("\\n", "\n").encode("utf-8"))
        archive.close()
    except Exception:
        archive.discard()
        raise
    return archive
