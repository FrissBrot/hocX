"""Datenauskunft je Geschäftspartner (1.19 GP1; DSG Art. 25, DSGVO Art. 15).

Enthält seit 1.19 GP3 auch die an den Partner ausgestellten Rechnungen und ihre Zahlungen, seit GP4 die
Zahler-Zuordnungen (für welche Mitglieder er zahlt).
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
from app.models.partner_entities import BusinessPartner
from app.services import business_partner_service as partners
from app.services.data_export import workbook
from app.services.data_export.archive import EncryptedZip
from app.services.data_export.personal import _cell, _json_default, _t
from app.services.todo_fine_service import today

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
}


def build_archive(db: Session, partner: BusinessPartner, *, password: str, language: str | None) -> tuple[EncryptedZip, str, dict[str, list[dict[str, Any]]]]:
    lang = normalize_language(language)
    data = partners.disclosure(db, partner)
    tenant_name = db.scalar(select(Tenant.name).where(Tenant.id == partner.tenant_id)) or ""
    sheets = [
        workbook.Sheet(
            title=_t(lang, f"section.{section}"),
            headers=[_t(lang, f"col.{column}") for column in columns],
            rows=[[_cell(item.get(column)) for column in columns] for item in data.get(section, [])],
        )
        for section, columns in SECTIONS.items()
    ]
    archive = EncryptedZip(password)
    try:
        archive.add_bytes(f"{_t(lang, 'file.workbook')}.xlsx", workbook.build(sheets))
        archive.add_bytes("daten.json", json.dumps(
            {"tenant": tenant_name, "generated_at": datetime.now().isoformat(timespec="seconds"), **data},
            ensure_ascii=False, indent=2, default=_json_default,
        ).encode("utf-8"))
        readme = _t(lang, "partnerReadme", number=str(partner.number), tenant=tenant_name, date=today().strftime("%d.%m.%Y"))
        archive.add_bytes(f"{_t(lang, 'file.readme')}.txt", readme.replace("\\n", "\n").encode("utf-8"))
        archive.close()
    except Exception:
        archive.discard()
        raise
    filename = f"{_t(lang, 'file.personalPrefix')}-{_t(lang, 'file.partnerPrefix')}-{partner.number}-{today():%Y%m%d}.zip"
    return archive, filename, data
