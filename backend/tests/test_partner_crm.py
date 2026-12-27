"""Kundenakte (1.19 P5) und «Aus bisherigen Rechnungen übernehmen» (E6 b): Ansprechpersonen, Notizen,
Vorschläge aus eingetippten Rechnungsempfängern. Rechte, Mandantentrennung (Routen + RLS), Hauptkontakt,
Anonymisieren, Privatadressen nur mit Kontaktdaten-Recht. Nur erfundene Testdaten.
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text

from app.api.routes import partner_crm as routes
from app.models.entities import Invoice
from app.models.partner_entities import BusinessPartner, PartnerContact, PartnerNote
from app.schemas import finance_invoice as inv_sch
from app.schemas import partner_crm as sch
from app.services import business_partner_service as partners
from app.services import invoice_service
from tests.factories import make_app_user, make_current_user, make_tenant
from tests.test_invoice_partner import FEATURES, _kasse, _lines, _org, _org_partner, _person_partner

pytestmark = pytest.mark.serial


_READERS: dict[int, object] = {}


def _reader(db, tenant_id: int):
    if tenant_id in _READERS:
        return _READERS[tenant_id]
    account = make_app_user(db, email=f"crm-leser-{tenant_id}@example.com", tenant_id=tenant_id)
    _READERS[tenant_id] = make_current_user(tenant_id, user_id=account.id, permissions=frozenset({"partners.read"}), features=FEATURES)
    return _READERS[tenant_id]


def test_contacts_primary_archive_anonymize_and_rights(db):
    tenant, _bank, _book, _admin = _org(db, "CRM Kontakte")
    firm = _org_partner(db, tenant.id)
    kasse = _kasse(db, tenant.id)
    first = routes.create_contact(firm.public_id, sch.ContactWrite(first_name="Lea", last_name="Muster", function="Bauleitung",
                                                                     email="lea@holzbau.example", phone="+41 44 000 00 00", is_primary=True),
                                  db=db, user=kasse)
    second = routes.create_contact(firm.public_id, sch.ContactWrite(last_name="Beispiel", is_primary=True), db=db, user=kasse)
    rows = {c.id: c for c in routes.list_contacts(firm.public_id, db=db, user=_reader(db, tenant.id))}
    # Höchstens ein Hauptkontakt: der neue löst den alten
    assert rows[second.id].is_primary and not rows[first.id].is_primary
    with pytest.raises(HTTPException) as bad:
        routes.create_contact(firm.public_id, sch.ContactWrite(last_name="X", email="kein-mail"), db=db, user=kasse)
    assert bad.value.detail["code"] == "partner_email_invalid"
    with pytest.raises(HTTPException) as stale:
        routes.update_contact(firm.public_id, first.id, sch.ContactUpdate(function="Neu", lock_version=99), db=db, user=kasse)
    assert stale.value.status_code == 409
    archived = routes.archive_contact(firm.public_id, second.id, sch.ContactArchive(archived=True), db=db, user=kasse)
    assert archived.archived_at is not None and not archived.is_primary
    crm_row = db.scalar(select(PartnerContact).where(PartnerContact.public_id == first.id))
    from app.services import partner_crm_service

    partner_crm_service.anonymize_contact(db, crm_row, actor=kasse)
    db.flush()
    assert crm_row.first_name is None and crm_row.email is None and crm_row.anonymized_at is not None
    # Leser darf nicht schreiben; Kontakte nur an Firmen
    with pytest.raises(HTTPException) as denied:
        routes.create_contact(firm.public_id, sch.ContactWrite(last_name="Y"), db=db, user=_reader(db, tenant.id))
    assert denied.value.status_code == 403
    person = _person_partner(db, tenant.id)
    with pytest.raises(HTTPException) as only_firm:
        routes.create_contact(person.public_id, sch.ContactWrite(last_name="Z"), db=db, user=kasse)
    assert only_firm.value.detail["code"] == "partner_contacts_only_organization"
    # Audit ohne Namen
    dump = db.scalar(text("SELECT string_agg(details_json::text, ' ') FROM audit_log WHERE tenant_id = :t AND action LIKE 'partner_contact.%'"),
                     {"t": tenant.id})
    assert "Muster" not in (dump or "") and "holzbau" not in (dump or "")


def test_notes_own_delete_and_foreign_tenant(db):
    tenant, _bank, _book, _admin = _org(db, "CRM Notizen")
    firm = _org_partner(db, tenant.id)
    kasse = _kasse(db, tenant.id)
    note = routes.add_note(firm.public_id, sch.NoteWrite(body="Offerte besprochen"), db=db, user=kasse)
    assert note.own and note.author
    listed = routes.list_notes(firm.public_id, db=db, user=_reader(db, tenant.id))
    assert [n.body for n in listed] == ["Offerte besprochen"] and not listed[0].own
    other_writer = _kasse(db, tenant.id, email="crm-zweite-kasse@example.com")
    with pytest.raises(HTTPException) as not_own:
        routes.delete_note(firm.public_id, note.id, db=db, user=other_writer)
    assert not_own.value.status_code == 404
    other = make_tenant(db, "CRM Fremd")
    intruder = _kasse(db, other.id, email="crm-fremd@example.com")
    for call in (lambda: routes.list_notes(firm.public_id, db=db, user=intruder),
                 lambda: routes.list_contacts(firm.public_id, db=db, user=intruder)):
        with pytest.raises(HTTPException) as foreign:
            call()
        assert foreign.value.status_code == 404
    routes.delete_note(firm.public_id, note.id, db=db, user=kasse)
    assert db.scalar(select(func.count()).select_from(PartnerNote).where(PartnerNote.partner_id == firm.id)) == 0


def test_partner_anonymize_removes_crm_data(db):
    tenant, _bank, _book, _admin = _org(db, "CRM Anonym")
    firm = _org_partner(db, tenant.id)
    kasse = _kasse(db, tenant.id)
    routes.create_contact(firm.public_id, sch.ContactWrite(last_name="Muster"), db=db, user=kasse)
    routes.add_note(firm.public_id, sch.NoteWrite(body="Vertraulich"), db=db, user=kasse)
    row = db.scalar(select(BusinessPartner).where(BusinessPartner.id == firm.id))
    partners.anonymize(db, row, actor=kasse)
    db.flush()
    contact = db.scalar(select(PartnerContact).where(PartnerContact.partner_id == firm.id))
    assert contact.last_name is None and contact.anonymized_at is not None
    assert db.scalar(select(func.count()).select_from(PartnerNote).where(PartnerNote.partner_id == firm.id)) == 0


def _third_party_invoice(db, book, user, name: str, postal_code: str):
    payload = inv_sch.InvoiceCreate(
        third_party=inv_sch.ThirdPartyRecipient(name=name, street="Feldweg", building_number="3", postal_code=postal_code, town="Bern"),
        currency="CHF", lines=_lines(db, book, (5000,)),
    )
    from app.api.routes import finance_invoices

    created = finance_invoices.create_invoice(payload, book=None, db=db, user=user)
    invoice = db.scalar(select(Invoice).where(Invoice.public_id == created.id))
    invoice_service.issue_invoice(db, invoice, actor_user_id=user.user_id)
    return invoice


def test_invoice_suggestions_group_hide_address_adopt_and_dismiss(db):
    tenant, _bank, book, _admin = _org(db, "CRM Vorschläge")
    kasse = _kasse(db, tenant.id, contact=True)
    _third_party_invoice(db, book, kasse, "familie  beispiel", "3000")
    _third_party_invoice(db, book, kasse, "Familie Beispiel", "3000")
    _third_party_invoice(db, book, kasse, "Druck Muster GmbH", "8000")
    plain = _kasse(db, tenant.id, email="crm-ohne-kontakt@example.com")
    hidden = routes.list_invoice_suggestions(db=db, user=plain)
    assert not hidden.can_adopt
    family = next(item for item in hidden.items if item.count == 2)
    assert family.address_hidden and family.street is None and family.town is None and family.has_address
    assert sorted(family.variants) == ["Familie Beispiel", "familie beispiel"]
    with pytest.raises(HTTPException) as no_right:
        routes.adopt_invoice_suggestions(sch.AdoptRequest(items=[sch.AdoptItem(key=family.key, kind="person")]), db=db, user=plain)
    assert no_right.value.status_code == 403

    shown = routes.list_invoice_suggestions(db=db, user=kasse)
    assert shown.can_adopt and next(i for i in shown.items if i.key == family.key).town == "Bern"
    firm_key = next(i.key for i in shown.items if i.count == 1)
    result = routes.adopt_invoice_suggestions(sch.AdoptRequest(items=[sch.AdoptItem(key=family.key, kind="person")]), db=db, user=kasse)
    assert result.created == 1
    adopted = db.scalar(select(BusinessPartner).where(BusinessPartner.public_id == result.ids[0]))
    assert (adopted.source, adopted.kind, adopted.last_name, adopted.postal_code) == ("invoice_history", "person", "Beispiel", "3000")
    # Alte Rechnungen bleiben unverknüpft; der Vorschlag zeigt jetzt den ähnlichen Partner
    assert db.scalar(select(func.count()).select_from(Invoice).where(Invoice.partner_id == adopted.id)) == 0
    again = next(i for i in routes.list_invoice_suggestions(db=db, user=kasse).items if i.key == family.key)
    assert again.similar_id == adopted.public_id
    routes.dismiss_invoice_suggestions(sch.DismissRequest(keys=[firm_key]), db=db, user=kasse)
    assert firm_key not in {i.key for i in routes.list_invoice_suggestions(db=db, user=kasse).items}
    # Fremder Mandant sieht keine Vorschläge
    other = make_tenant(db, "CRM Vorschläge fremd")
    _org_tenant = other
    intruder = _kasse(db, _org_tenant.id, contact=True, email="crm-v-fremd@example.com")
    assert routes.list_invoice_suggestions(db=db, user=intruder).items == []


def test_crm_tables_have_rls_and_no_external_role_access(db):
    for table in ("partner_contact", "partner_note", "partner_suggestion_dismissal"):
        assert db.scalar(text("SELECT relrowsecurity FROM pg_class WHERE relname = :t"), {"t": table})
        for role in ("hocx_connector", "hocx_assistant"):
            exists = db.scalar(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role})
            if exists:
                assert not db.scalar(text("SELECT has_table_privilege(:r, :t, 'SELECT')"), {"r": role, "t": f"public.{table}"})
