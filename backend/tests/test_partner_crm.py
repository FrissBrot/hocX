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


# ── Auskunft, Organisations-Export/-Klon, Löschung (Pflichtlücken P5) ────


def test_disclosure_contains_crm_and_contact_archive_only_own_data(db):
    tenant, _bank, _book, _admin = _org(db, "CRM Auskunft")
    firm = _org_partner(db, tenant.id)
    kasse = _kasse(db, tenant.id)
    lea = routes.create_contact(firm.public_id, sch.ContactWrite(first_name="Lea", last_name="Muster", email="lea@holzbau.example",
                                                                   note="Bevorzugt Anrufe am Morgen"),
                                db=db, user=kasse)
    routes.create_contact(firm.public_id, sch.ContactWrite(last_name="Andere"), db=db, user=kasse)
    routes.add_note(firm.public_id, sch.NoteWrite(body="Offerte besprochen"), db=db, user=kasse)
    data = partners.disclosure(db, db.get(BusinessPartner, firm.id))
    assert sorted(c["last_name"] for c in data["partner_contacts"]) == ["Andere", "Muster"]
    assert [n["text"] for n in data["partner_notes"]] == ["Offerte besprochen"]
    from app.services.data_export import partner as partner_export

    contact = db.scalar(select(PartnerContact).where(PartnerContact.public_id == lea.id))
    archive, filename, contact_data = partner_export.build_contact_archive(
        db, db.get(BusinessPartner, firm.id), contact, password="ein-langes-testpasswort", language="de")
    try:
        assert filename.endswith(".zip") and archive.path.stat().st_size > 0
        assert [c["last_name"] for c in contact_data["partner_contacts"]] == ["Muster"]
        assert contact_data["partner_contacts"][0]["note"] == "Bevorzugt Anrufe am Morgen"
        assert "partner_notes" not in contact_data
    finally:
        archive.path.unlink(missing_ok=True)
    for lang in ("de", "en", "fr", "it"):
        archive, _name, _data = partner_export.build_archive(db, db.get(BusinessPartner, firm.id), password="ein-langes-testpasswort", language=lang)
        archive.path.unlink(missing_ok=True)


def test_firm_disclosure_lists_contacts_without_their_personal_note(db):
    """Entscheid Nutzer 30.12.2026: Die Auskunft über eine Firma nennt die Ansprechpersonen mit Name, Funktion
    und Kontaktdaten, aber ohne ihre persönliche Kontakt-Notiz; Verlauf-Notizen der Firma bleiben darin."""
    import json
    import zipfile

    import pyzipper

    tenant, _bank, _book, _admin = _org(db, "CRM Auskunft ohne Kontaktnotiz")
    firm = _org_partner(db, tenant.id)
    kasse = _kasse(db, tenant.id)
    routes.create_contact(firm.public_id, sch.ContactWrite(first_name="Lea", last_name="Muster", function="Bauleitung",
                                                           email="lea@holzbau.example", phone="+41 44 000 00 00",
                                                           note="Privat: Kinder holen am Mittwoch"), db=db, user=kasse)
    routes.add_note(firm.public_id, sch.NoteWrite(body="Offerte besprochen"), db=db, user=kasse)
    data = partners.disclosure(db, db.get(BusinessPartner, firm.id))
    [row] = data["partner_contacts"]
    assert (row["first_name"], row["last_name"], row["function"], row["email"], row["phone"]) == (
        "Lea", "Muster", "Bauleitung", "lea@holzbau.example", "+41 44 000 00 00")
    assert "note" not in row
    assert [n["text"] for n in data["partner_notes"]] == ["Offerte besprochen"]
    from app.services.data_export import partner as partner_export

    assert "note" not in partner_export.SECTIONS["partner_contacts"]
    archive, _name, _data = partner_export.build_archive(db, db.get(BusinessPartner, firm.id), password="ein-langes-testpasswort", language="de")
    try:
        with pyzipper.AESZipFile(archive.path) as bundle:
            bundle.setpassword(b"ein-langes-testpasswort")
            payload = {name: bundle.read(name) for name in bundle.namelist()}
        dumped = json.loads(payload["daten.json"])
        assert "note" not in dumped["partner_contacts"][0]
        # Weder in daten.json noch in der Arbeitsmappe steht die Kontakt-Notiz
        assert all(b"Kinder holen" not in content for content in payload.values())
        workbook_name = next(name for name in payload if name.endswith(".xlsx"))
        import io

        with zipfile.ZipFile(io.BytesIO(payload[workbook_name])) as xlsx:
            assert all(b"Kinder holen" not in xlsx.read(part) for part in xlsx.namelist())
        assert b"Offerte besprochen" in payload["daten.json"]
    finally:
        archive.path.unlink(missing_ok=True)


def test_retention_anonymizes_archived_contacts_after_two_years(db):
    """Entscheid Nutzer 30.12.2026: archivierte Ansprechpersonen werden zwei Jahre nach der Archivierung im
    Aufbewahrungslauf anonymisiert; die Firma, aktive Kontakte und jüngere Archivierungen bleiben."""
    from datetime import UTC, date, datetime, timedelta

    from app.services import partner_crm_service, tenant_retention_service

    tenant, _bank, _book, _admin = _org(db, "CRM Frist Kontakte")
    firm = _org_partner(db, tenant.id)
    kasse = _kasse(db, tenant.id)
    old = routes.create_contact(firm.public_id, sch.ContactWrite(first_name="Alt", last_name="Muster", email="alt@holzbau.example",
                                                                 note="Notiz"), db=db, user=kasse)
    young = routes.create_contact(firm.public_id, sch.ContactWrite(first_name="Jung", last_name="Muster"), db=db, user=kasse)
    active = routes.create_contact(firm.public_id, sch.ContactWrite(first_name="Aktiv", last_name="Muster", is_primary=True), db=db, user=kasse)
    for contact in (old, young):
        routes.archive_contact(firm.public_id, contact.id, sch.ContactArchive(archived=True), db=db, user=kasse)
    rows = {c.public_id: c for c in db.scalars(select(PartnerContact).where(PartnerContact.partner_id == firm.id))}
    today = date(2027, 6, 15)
    # Grenze: genau zwei Jahre vor dem Stichtag (Schweizer Mitternacht) ist noch nicht fällig, einen Tag früher schon
    rows[old.id].archived_at = datetime(2025, 6, 13, 12, 0, tzinfo=UTC)
    rows[young.id].archived_at = datetime(2025, 6, 15, 12, 0, tzinfo=UTC)
    db.flush()
    assert [c.public_id for c in partner_crm_service.due_contacts_for_retention(db, tenant.id, today=today)] == [old.id]
    assert partner_crm_service.apply_contact_retention(db, tenant.id, today=today) == 1
    db.flush()
    db.expire_all()
    anonymized = db.scalar(select(PartnerContact).where(PartnerContact.public_id == old.id))
    assert anonymized.anonymized_at is not None
    assert (anonymized.first_name, anonymized.last_name, anonymized.email, anonymized.note) == (None, None, None, None)
    kept = db.scalar(select(PartnerContact).where(PartnerContact.public_id == young.id))
    assert kept.anonymized_at is None and kept.first_name == "Jung"
    still_active = db.scalar(select(PartnerContact).where(PartnerContact.public_id == active.id))
    assert still_active.anonymized_at is None and still_active.is_primary
    firm_row = db.get(BusinessPartner, firm.id)
    assert firm_row.anonymized_at is None and firm_row.status == "active" and firm_row.name
    # Zweiter Lauf ändert nichts mehr; Audit mit Grund, ohne Namen
    assert partner_crm_service.apply_contact_retention(db, tenant.id, today=today) == 0
    details = db.scalar(text("SELECT details_json::text FROM audit_log WHERE tenant_id = :t AND action = 'partner_contact.anonymized'"
                             " ORDER BY id DESC LIMIT 1"), {"t": tenant.id})
    assert "retention" in details and "Alt" not in details
    # Der tägliche Lauf schliesst die Regel ein (Stichtag heute: der junge Kontakt ist jetzt älter als zwei Jahre)
    kept.archived_at = datetime.now(UTC) - timedelta(days=3 * 365)
    db.flush()
    result = tenant_retention_service.run_job(db)
    assert result["partner_contacts_anonymized"] >= 1
    db.expire_all()
    assert db.scalar(select(PartnerContact).where(PartnerContact.public_id == young.id)).anonymized_at is not None
    assert db.get(BusinessPartner, firm.id).anonymized_at is None


def test_contact_disclosure_route_needs_export_right(db):
    tenant, _bank, _book, _admin = _org(db, "CRM Auskunft Recht")
    firm = _org_partner(db, tenant.id)
    kasse = _kasse(db, tenant.id)
    lea = routes.create_contact(firm.public_id, sch.ContactWrite(last_name="Muster"), db=db, user=kasse)
    from app.schemas.data_export import ProtectedExportRequest

    with pytest.raises(HTTPException) as denied:
        routes.export_contact_data(firm.public_id, lea.id, ProtectedExportRequest(password="ein-langes-testpasswort"), db=db,
                                   user=_reader(db, tenant.id))
    assert denied.value.status_code == 403


def test_member_delete_removes_notes_of_member_partner(db):
    from tests.test_invoice_partner import _inv, _partner_draft

    tenant, _bank, book, admin = _org(db, "CRM Mitglied weg")
    member = make_app_user(db, email="crm-mitglied@example.com", tenant_id=tenant.id, role_code="reader")
    member_partner = partners.create(db, tenant_id=tenant.id, kind="person", values={}, roles={"debtor"}, actor=None, member_user_id=member.id)
    invoice_service.issue_invoice(db, _inv(db, _partner_draft(db, book, admin, member_partner, amounts=(100,))), actor_user_id=admin.user_id)
    kasse = _kasse(db, tenant.id)
    routes.add_note(member_partner.public_id, sch.NoteWrite(body="Wünscht Rechnung per Post"), db=db, user=kasse)
    partner_id = member_partner.id
    db.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    db.execute(text("DELETE FROM app_user WHERE id = :u"), {"u": member.id})
    db.expire_all()
    kept = db.get(BusinessPartner, partner_id)
    assert kept is not None and kept.anonymized_at is not None  # Rechnung hält den Partner, anonymisiert
    assert db.scalar(select(func.count()).select_from(PartnerNote).where(PartnerNote.partner_id == partner_id)) == 0


def test_export_import_and_clone_carry_crm(db):
    from app.models import Tenant
    from app.services.tenant_clone_service import TenantCloneService
    from app.services.tenant_export_service import TenantExportService
    from app.services.tenant_import_service import TenantImportService

    tenant, _bank, _book, _admin = _org(db, "CRM Export")
    firm = _org_partner(db, tenant.id)
    kasse = _kasse(db, tenant.id)
    routes.create_contact(firm.public_id, sch.ContactWrite(first_name="Lea", last_name="Muster", function="Bauleitung", is_primary=True),
                          db=db, user=kasse)
    gone = routes.create_contact(firm.public_id, sch.ContactWrite(last_name="Weg"), db=db, user=kasse)
    from app.services import partner_crm_service

    partner_crm_service.anonymize_contact(db, db.scalar(select(PartnerContact).where(PartnerContact.public_id == gone.id)), actor=kasse)
    routes.add_note(firm.public_id, sch.NoteWrite(body="Offerte besprochen"), db=db, user=kasse)

    exporter = TenantExportService()

    class _Cache:
        def reference_for(self, user_id):
            return f"u{user_id}" if user_id else None

    exporter._user_cache = _Cache()
    tables: dict = {}
    exporter._export_partner_crm(db, tenant.id, tables)
    by_name = {row["last_name"]: row for row in tables["partner_contact"]}
    assert by_name["Muster"]["partner_number"] == firm.number and by_name["Muster"]["is_primary"]
    assert by_name[None]["anonymized_at"] is not None
    assert tables["partner_note"] == [{"partner_number": firm.number, "body": "Offerte besprochen",
                                       "created_at": tables["partner_note"][0]["created_at"], "created_by": f"u{kasse.user_id}"}]

    # Import in einen neuen Mandanten: Firma über die Nummer, ungültige Zeilen mit Warnung
    target = Tenant(name="CRM Import")
    db.add(target)
    db.flush()
    imported = partners.create(db, tenant_id=target.id, kind="organization", values={"name": "Holzbau Muster AG"}, roles={"customer"}, actor=None)
    importer = TenantImportService.__new__(TenantImportService)
    importer.db = db
    importer.warnings = []
    broken = [*tables["partner_contact"], {"partner_number": 999, "last_name": "Niemand"},
              {"partner_number": imported.number, "last_name": "Bad‮Name"}]
    importer._t = lambda name: {"partner_contact": broken, "partner_note": [*tables["partner_note"], {"partner_number": imported.number, "body": ""}]}.get(name, [])
    importer._import_partner_crm(target.id, lambda reference: None)
    contacts = db.scalars(select(PartnerContact).where(PartnerContact.tenant_id == target.id)).all()
    assert sorted((c.last_name or "") for c in contacts) == ["", "Muster"]
    assert [c.function for c in contacts if c.last_name == "Muster"] == ["Bauleitung"]
    assert db.scalar(select(PartnerNote.body).where(PartnerNote.tenant_id == target.id)) == "Offerte besprochen"
    assert len(importer.warnings) == 3

    # Klon: an den geklonten Partner, Zeitpunkt der Notiz bleibt
    clone = Tenant(name="CRM Klon")
    db.add(clone)
    db.flush()
    TenantCloneService()._clone_business_partners(db, tenant.id, clone.id, participant_map={})
    cloned_firm = db.scalar(select(BusinessPartner).where(BusinessPartner.tenant_id == clone.id))
    assert db.scalar(select(func.count()).select_from(PartnerContact).where(PartnerContact.partner_id == cloned_firm.id)) == 2
    original_note = db.scalar(select(PartnerNote).where(PartnerNote.partner_id == firm.id))
    cloned_note = db.scalar(select(PartnerNote).where(PartnerNote.partner_id == cloned_firm.id))
    assert cloned_note.body == original_note.body and cloned_note.created_at == original_note.created_at and cloned_note.created_by is None


def test_import_skips_crm_for_anonymized_partner(db):
    from app.models import Tenant
    from app.services.tenant_import_service import TenantImportService

    target = Tenant(name="CRM Import anonym")
    db.add(target)
    db.flush()
    firm = partners.create(db, tenant_id=target.id, kind="organization", values={"name": "Anonym AG"}, roles={"customer"}, actor=None)
    partners.anonymize(db, firm, actor=None)
    importer = TenantImportService.__new__(TenantImportService)
    importer.db = db
    importer.warnings = []
    importer._t = lambda name: {"partner_contact": [{"partner_number": firm.number, "last_name": "Klartext"}],
                                "partner_note": [{"partner_number": firm.number, "body": "Klartext"}]}.get(name, [])
    importer._import_partner_crm(target.id, lambda reference: None)
    assert db.scalar(select(func.count()).select_from(PartnerContact).where(PartnerContact.tenant_id == target.id)) == 0
    assert db.scalar(select(func.count()).select_from(PartnerNote).where(PartnerNote.tenant_id == target.id)) == 0
    assert len(importer.warnings) == 2
