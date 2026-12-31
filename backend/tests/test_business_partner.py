"""Geschäftspartner-Stammsatz (1.19 GP1): Dienst, Routen, Rechte (E2 b), Lese-Audit, DB-Regeln,
Mandantentrennung (Routen + RLS), Auskunft, ANON, Export/Klon.

Nur erfundene Testdaten. Läuft in der äusseren Testtransaktion (conftest.db).
"""
from __future__ import annotations

import uuid
from contextlib import contextmanager

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from app.api.routes import business_partners as routes
from app.claude_access.anon import Pseudonymizer, load_known_entities
from app.core.permissions import SYSTEM_ROLE_PERMISSIONS, P
from app.core.tenant_scope import bind_tenant_scope
from app.models import PersonContact
from app.models.partner_entities import BusinessPartner, BusinessPartnerRole
from app.schemas import business_partner as sch
from app.services import business_partner_service as svc
from app.services.data_export import personal
from tests.factories import DEFAULT_TEST_FEATURES, make_app_user, make_current_user, make_tenant

IBAN = "CH9300762011623852957"
FEATURES = DEFAULT_TEST_FEATURES | {"business_partners"}
READ = frozenset({P.PARTNERS_READ.value})
MANAGE = frozenset({P.PARTNERS_READ.value, P.PARTNERS_MANAGE.value})
MANAGE_PRIVATE = MANAGE | {P.PARTICIPANTS_CONTACT_DETAILS.value}


def _user(tenant_id: int, permissions: frozenset[str], *, user_id: int, mfa: bool = True, features=FEATURES):
    user = make_current_user(tenant_id, user_id=user_id, permissions=permissions, features=features)
    user.mfa_verified = mfa
    return user


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "GP Verein")
    actor = make_app_user(db, email="gp-kasse@example.com", tenant_id=tenant.id, role_code="kassier")
    return tenant, actor


def _audit_count(db, tenant_id: int, action: str) -> int:
    return db.scalar(text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = :a"), {"t": tenant_id, "a": action})


def _create_person(db, user, **extra):
    payload = sch.PartnerCreate(kind="person", first_name="Regula", last_name="Imboden", street="Feldweg", building_number="3",
                                postal_code="3000", town="Bern", country="CH", email="regula@example.org", roles=["debtor"], **extra)
    return routes.create_business_partner(payload, db=db, user=user)


# ── Rechte und Feature ───────────────────────────────────────────────────


def test_standard_roles_get_partner_rights():
    assert {P.PARTNERS_READ, P.PARTNERS_MANAGE} <= SYSTEM_ROLE_PERMISSIONS["kassier"]
    assert P.PARTNERS_READ in SYSTEM_ROLE_PERMISSIONS["president"]
    assert P.PARTNERS_MANAGE not in SYSTEM_ROLE_PERMISSIONS["president"]
    assert not {P.PARTNERS_READ, P.PARTNERS_MANAGE} & SYSTEM_ROLE_PERMISSIONS["reader"]
    assert not {P.PARTNERS_READ, P.PARTNERS_MANAGE} & SYSTEM_ROLE_PERMISSIONS["writer"]


def test_routes_need_permission_and_feature(db, org):
    tenant, actor = org
    with pytest.raises(HTTPException) as denied:
        routes.list_business_partners(q=None, role=None, status="active", limit=50, offset=0, kind=None, source=None, db=db,
                                      user=_user(tenant.id, frozenset(), user_id=actor.id))
    assert denied.value.status_code == 403
    with pytest.raises(HTTPException) as no_feature:
        routes.list_business_partners(q=None, role=None, status="active", limit=50, offset=0, kind=None, source=None, db=db,
                                      user=_user(tenant.id, READ, user_id=actor.id, features=DEFAULT_TEST_FEATURES))
    assert no_feature.value.status_code == 403
    with pytest.raises(HTTPException) as read_only:
        routes.create_business_partner(sch.PartnerCreate(kind="organization", name="Holzbau AG"), db=db,
                                       user=_user(tenant.id, READ, user_id=actor.id))
    assert read_only.value.status_code == 403


# ── Anlegen, Nummer, Rollen ──────────────────────────────────────────────


def test_create_organization_numbers_and_roles(db, org):
    tenant, actor = org
    user = _user(tenant.id, MANAGE, user_id=actor.id, mfa=False)
    first = routes.create_business_partner(
        sch.PartnerCreate(kind="organization", name="Holzbau Schmid AG", street="Sägeweg", building_number="1", postal_code="8000",
                          town="Zürich", country="ch", iban="CH93 0076 2011 6238 5295 7", roles=["supplier", "creditor"]),
        db=db, user=user,
    )
    second = routes.create_business_partner(sch.PartnerCreate(kind="organization", name="Druckerei Muster"), db=db, user=user)
    assert (first.number, second.number) == (1, 2)
    # Firmenadresse ohne Kontaktdaten-Recht sichtbar (E2 b), IBAN normalisiert, Land gross
    assert first.street == "Sägeweg" and first.country == "CH" and first.iban == IBAN and not first.private_hidden
    assert first.roles == ["creditor", "supplier"]
    assert _audit_count(db, tenant.id, "business_partner.created") == 2
    # Nummer je Mandant: ein anderer Mandant beginnt wieder bei 1
    other = make_tenant(db, "GP Andere")
    other_actor = make_app_user(db, email="gp-andere@example.com", tenant_id=other.id, role_code="kassier")
    third = routes.create_business_partner(sch.PartnerCreate(kind="organization", name="Andere GmbH"), db=db,
                                           user=_user(other.id, MANAGE, user_id=other_actor.id))
    assert third.number == 1


def test_validation_errors(db, org):
    tenant, actor = org
    user = _user(tenant.id, MANAGE_PRIVATE, user_id=actor.id)
    cases = [
        (sch.PartnerCreate(kind="organization"), "partner_name_required"),
        (sch.PartnerCreate(kind="person", name="Firma"), "partner_person_has_no_organization_name"),
        (sch.PartnerCreate(kind="organization", name="X AG", iban=IBAN, roles=["debtor"]), "partner_iban_needs_creditor"),
        (sch.PartnerCreate(kind="organization", name="X AG", iban="CH00 1234", roles=["creditor"]), "partner_iban_invalid"),
        (sch.PartnerCreate(kind="organization", name="X AG", email="kein-mail"), "partner_email_invalid"),
        (sch.PartnerCreate(kind="organization", name="X AG", country="Schweiz"), "partner_country_invalid"),
        (sch.PartnerCreate(kind="organization", name="A" * 71), "partner_too_long"),
        (sch.PartnerCreate(kind="organization", name="X‮AG"), "partner_invalid_characters"),
    ]
    for payload, code in cases:
        with pytest.raises(HTTPException) as exc:
            routes.create_business_partner(payload, db=db, user=user)
        assert exc.value.detail["code"] == code, code


def test_roles_and_iban_rule(db, org):
    tenant, actor = org
    user = _user(tenant.id, MANAGE, user_id=actor.id)
    partner = routes.create_business_partner(
        sch.PartnerCreate(kind="organization", name="Lieferant AG", iban=IBAN, roles=["supplier"]), db=db, user=user)
    with pytest.raises(HTTPException) as exc:
        routes.set_business_partner_roles(partner.id, sch.PartnerRolesUpdate(roles=["debtor"]), db=db, user=user)
    assert exc.value.detail["code"] == "partner_iban_needs_creditor"
    result = routes.set_business_partner_roles(partner.id, sch.PartnerRolesUpdate(roles=["creditor", "customer"]), db=db, user=user)
    assert result.roles == ["creditor", "customer"] and result.lock_version == 2
    assert _audit_count(db, tenant.id, "business_partner.role_changed") == 1


def test_db_enforces_iban_rule_at_commit(db, org):
    """Auch ein direkter Schreiber kann keine IBAN ohne Kreditor-/Lieferantenrolle speichern."""
    tenant, _actor = org
    partner = BusinessPartner(tenant_id=tenant.id, kind="organization", name="Direkt AG", iban=IBAN)
    db.add(partner)
    db.flush()
    with pytest.raises(DBAPIError):
        with db.begin_nested():
            db.execute(text("SET CONSTRAINTS trg_business_partner_iban IMMEDIATE"))
    db.rollback()


def test_db_checks_member_has_no_own_data(db, org):
    tenant, actor = org
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.add(BusinessPartner(tenant_id=tenant.id, kind="person", member_user_id=actor.id, street="Zweitadresse 1"))
            db.flush()
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.add(BusinessPartner(tenant_id=tenant.id, kind="person"))
            db.flush()


def test_number_is_immutable(db, org):
    tenant, actor = org
    created = routes.create_business_partner(sch.PartnerCreate(kind="organization", name="Fix AG"), db=db,
                                             user=_user(tenant.id, MANAGE, user_id=actor.id))
    connection = db.connection()
    connection.execute(text("SAVEPOINT bp_number"))
    with pytest.raises(DBAPIError, match="business_partner_immutable"):
        connection.execute(text("UPDATE business_partner SET number = 99 WHERE public_id = :p"), {"p": created.id})
    connection.execute(text("ROLLBACK TO SAVEPOINT bp_number"))


# ── Privatadressen (E2 b) und Lese-Audit ─────────────────────────────────


def test_private_address_needs_contact_details_and_mfa(db, org):
    tenant, actor = org
    writer = _user(tenant.id, MANAGE, user_id=actor.id)
    # Ohne Kontaktdaten-Recht keine Privatadresse schreiben (Schreiben strenger als Lesen)
    with pytest.raises(HTTPException) as exc:
        _create_person(db, writer)
    assert exc.value.status_code == 403 and exc.value.detail["code"] == "partner_contact_details_required"
    created = _create_person(db, _user(tenant.id, MANAGE_PRIVATE, user_id=actor.id))
    assert created.street == "Feldweg" and not created.private_hidden
    # Lesen ohne Recht: Name ja, Adresse/E-Mail nein; kein Audit
    reader = _user(tenant.id, READ, user_id=actor.id)
    hidden = routes.get_business_partner(created.id, db=db, user=reader)
    assert hidden.display_name == "Regula Imboden" and hidden.private_hidden
    assert hidden.street is None and hidden.email is None and hidden.postal_code is None
    # Mit Recht aber ohne MFA-Nachweis: ebenfalls verborgen
    no_mfa = _user(tenant.id, READ | {P.PARTICIPANTS_CONTACT_DETAILS.value}, user_id=actor.id, mfa=False)
    assert routes.get_business_partner(created.id, db=db, user=no_mfa).private_hidden
    # Die Antwort auf das Anlegen zeigte die Adresse (Lese-Audit); Ansehen ohne Recht schreibt nichts
    assert _audit_count(db, tenant.id, svc.VIEW_AUDIT_ACTION) == 1
    # Mit Recht + MFA (anderer Betrachter): sichtbar und auditiert, gedrosselt
    other_viewer = make_app_user(db, email="gp-viewer@example.com", tenant_id=tenant.id)
    viewer = _user(tenant.id, READ | {P.PARTICIPANTS_CONTACT_DETAILS.value}, user_id=other_viewer.id)
    seen = routes.get_business_partner(created.id, db=db, user=viewer)
    assert seen.street == "Feldweg" and seen.email == "regula@example.org"
    routes.get_business_partner(created.id, db=db, user=viewer)
    assert _audit_count(db, tenant.id, svc.VIEW_AUDIT_ACTION) == 2


def test_list_has_no_addresses_and_searches_names(db, org):
    tenant, actor = org
    _create_person(db, _user(tenant.id, MANAGE_PRIVATE, user_id=actor.id))
    member = make_app_user(db, email="gp-mitglied@example.com", tenant_id=tenant.id, first_name="Martin", last_name="Lieferant")
    routes.create_business_partner(sch.PartnerCreate(kind="person", member_id=member.public_id, roles=["supplier"]), db=db,
                                   user=_user(tenant.id, MANAGE, user_id=actor.id))
    reader = _user(tenant.id, READ, user_id=actor.id)
    found = routes.list_business_partners(q="imbo", role=None, status="active", limit=50, offset=0, kind=None, source=None, db=db, user=reader)
    assert [item.display_name for item in found.items] == ["Regula Imboden"]
    assert "street" not in sch.PartnerListItem.model_fields
    by_member = routes.list_business_partners(q="Lieferant", role="supplier", status="active", limit=50, offset=0, kind=None, source=None, db=db, user=reader)
    assert by_member.total == 1 and by_member.items[0].is_member
    assert routes.list_business_partners(q="100%", role=None, status="all", limit=50, offset=0, kind=None, source=None, db=db, user=reader).total == 0



def test_list_role_counts_and_town_search_only_for_firms(db, org):
    """1.19 Design Liste (Nr. 51): Reiter mit Anzahl je Rolle; die Suche findet den Ort von Firmen, nie den
    einer Privatperson (der Ort ist dort Kontaktdatum)."""
    tenant, actor = org
    _create_person(db, _user(tenant.id, MANAGE_PRIVATE, user_id=actor.id))
    manager = _user(tenant.id, MANAGE, user_id=actor.id)
    routes.create_business_partner(sch.PartnerCreate(kind="organization", name="Holzbau Beispiel AG", postal_code="8000",
                                                     town="Zürich", roles=["customer", "supplier"]), db=db, user=manager)
    reader = _user(tenant.id, READ, user_id=actor.id)
    listed = routes.list_business_partners(q=None, role=None, status="active", limit=50, offset=0, kind=None, source=None, db=db, user=reader)
    assert listed.role_counts["all"] == listed.total == 2
    assert listed.role_counts["customer"] == 1 and listed.role_counts["supplier"] == 1 and listed.role_counts["creditor"] == 0
    filtered = routes.list_business_partners(q=None, role="customer", status="active", limit=50, offset=0, kind=None, source=None, db=db, user=reader)
    # Die Anzahl gilt ohne den Rollenfilter selbst, damit alle Reiter ihre Zahl behalten
    assert filtered.total == 1 and filtered.role_counts["all"] == 2
    by_town = routes.list_business_partners(q="zürich", role=None, status="active", limit=50, offset=0, kind=None, source=None, db=db, user=reader)
    assert [item.display_name for item in by_town.items] == ["Holzbau Beispiel AG"] and by_town.role_counts["all"] == 1
    person = db.scalar(select(BusinessPartner).where(BusinessPartner.tenant_id == tenant.id, BusinessPartner.kind == "person"))
    assert person.town
    assert routes.list_business_partners(q=person.town, role=None, status="active", limit=50, offset=0, kind="person", source=None,
                                         db=db, user=reader).total == 0

# ── Mitglieds-Partner: ein Adressstamm ───────────────────────────────────


def test_member_partner_reads_address_from_person(db, org):
    tenant, actor = org
    member = make_app_user(db, email="gp-member@example.com", tenant_id=tenant.id, first_name="Anna", last_name="Muster")
    db.add(PersonContact(tenant_id=tenant.id, user_id=member.id, street="Bahnhofstrasse 12", zip="8001", town="Zürich", country="CH"))
    db.flush()
    manager = _user(tenant.id, MANAGE, user_id=actor.id)
    created = routes.create_business_partner(sch.PartnerCreate(kind="person", member_id=member.public_id, roles=["debtor"]),
                                             db=db, user=manager)
    assert created.member_id == member.public_id and created.display_name == member.display_name
    assert created.private_hidden and created.street is None
    row = db.scalar(select(BusinessPartner).where(BusinessPartner.public_id == created.id))
    assert row.street is None and row.first_name is None  # kein Spiegel
    # Eigene Adresse am Mitglieds-Partner ist verboten
    with pytest.raises(HTTPException) as exc:
        routes.update_business_partner(created.id, sch.PartnerUpdate(street="Andere 1", lock_version=1), db=db,
                                       user=_user(tenant.id, MANAGE_PRIVATE, user_id=actor.id))
    assert exc.value.detail["code"] == "partner_member_has_no_own_data"
    # Zweiter Partner für dasselbe Mitglied: 409
    with pytest.raises(HTTPException) as dup:
        routes.create_business_partner(sch.PartnerCreate(kind="person", member_id=member.public_id), db=db, user=manager)
    assert dup.value.status_code == 409
    viewer = _user(tenant.id, READ | {P.PARTICIPANTS_CONTACT_DETAILS.value}, user_id=actor.id)
    seen = routes.get_business_partner(created.id, db=db, user=viewer)
    assert seen.street == "Bahnhofstrasse 12" and seen.postal_code == "8001"
    assert _audit_count(db, tenant.id, "participant.contact_viewed") == 1


# ── Ändern, Archiv, Anonymisieren, Löschen ───────────────────────────────


def test_update_with_lock_version(db, org):
    tenant, actor = org
    user = _user(tenant.id, MANAGE, user_id=actor.id)
    created = routes.create_business_partner(sch.PartnerCreate(kind="organization", name="Alt AG"), db=db, user=user)
    updated = routes.update_business_partner(created.id, sch.PartnerUpdate(name="Neu AG", note="Zahlt pünktlich", lock_version=1),
                                             db=db, user=user)
    assert updated.name == "Neu AG" and updated.lock_version == 2
    with pytest.raises(HTTPException) as stale:
        routes.update_business_partner(created.id, sch.PartnerUpdate(name="Veraltet AG", lock_version=1), db=db, user=user)
    assert stale.value.status_code == 409 and stale.value.detail["code"] == "partner_conflict"
    details = db.scalar(text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'business_partner.updated'"), {"t": tenant.id})
    assert details == {"fields": ["name", "note"]}  # nur Feldnamen, keine Werte


def test_archive_restore_anonymize_delete(db, org):
    tenant, actor = org
    user = _user(tenant.id, MANAGE_PRIVATE, user_id=actor.id)
    created = _create_person(db, user)
    archived = routes.archive_business_partner(created.id, db=db, user=user)
    assert archived.status == "archived" and archived.archived_at is not None
    assert routes.list_business_partners(q=None, role=None, status="active", limit=50, offset=0, kind=None, source=None, db=db, user=user).total == 0
    assert routes.restore_business_partner(created.id, db=db, user=user).status == "active"
    anonymized = routes.anonymize_business_partner(created.id, db=db, user=user)
    assert anonymized.anonymized_at is not None and anonymized.status == "archived"
    assert anonymized.first_name is None and anonymized.street is None and anonymized.email is None
    assert anonymized.number == created.number and anonymized.roles == ["debtor"]
    with pytest.raises(HTTPException) as again:
        routes.restore_business_partner(created.id, db=db, user=user)
    assert again.value.detail["code"] == "partner_anonymized"
    for action in ("archived", "restored", "anonymized"):
        assert _audit_count(db, tenant.id, f"business_partner.{action}") == 1
    routes.delete_business_partner(created.id, db=db, user=user)
    with pytest.raises(HTTPException) as gone:
        routes.get_business_partner(created.id, db=db, user=user)
    assert gone.value.status_code == 404


def test_audit_details_never_contain_names(db, org):
    tenant, actor = org
    _create_person(db, _user(tenant.id, MANAGE_PRIVATE, user_id=actor.id))
    dump = db.scalar(text("SELECT string_agg(details_json::text, ' ') FROM audit_log WHERE tenant_id = :t AND action LIKE 'business_partner.%'"),
                     {"t": tenant.id})
    assert "Imboden" not in (dump or "") and "Feldweg" not in (dump or "")


# ── Mandantentrennung ────────────────────────────────────────────────────


def test_foreign_tenant_ids_give_404(db, org):
    tenant, actor = org
    created = routes.create_business_partner(sch.PartnerCreate(kind="organization", name="Eigen AG"), db=db,
                                             user=_user(tenant.id, MANAGE, user_id=actor.id))
    other = make_tenant(db, "GP Fremd")
    intruder_row = make_app_user(db, email="gp-fremd@example.com", tenant_id=other.id, role_code="kassier")
    intruder = _user(other.id, MANAGE_PRIVATE | {P.PARTICIPANTS_EXPORT.value}, user_id=intruder_row.id)
    calls = [
        lambda: routes.get_business_partner(created.id, db=db, user=intruder),
        lambda: routes.update_business_partner(created.id, sch.PartnerUpdate(name="Gekapert", lock_version=1), db=db, user=intruder),
        lambda: routes.set_business_partner_roles(created.id, sch.PartnerRolesUpdate(roles=["debtor"]), db=db, user=intruder),
        lambda: routes.archive_business_partner(created.id, db=db, user=intruder),
        lambda: routes.restore_business_partner(created.id, db=db, user=intruder),
        lambda: routes.anonymize_business_partner(created.id, db=db, user=intruder),
        lambda: routes.delete_business_partner(created.id, db=db, user=intruder),
        lambda: routes.get_business_partner(uuid.uuid4(), db=db, user=intruder),
    ]
    for call in calls:
        with pytest.raises(HTTPException) as exc:
            call()
        assert exc.value.status_code == 404
    assert routes.list_business_partners(q=None, role=None, status="all", limit=50, offset=0, kind=None, source=None, db=db, user=intruder).total == 0
    # Fremdes Mitglied als Mitglieds-Partner: 404 wie unbekannt
    with pytest.raises(HTTPException) as foreign_member:
        routes.create_business_partner(sch.PartnerCreate(kind="person", member_id=actor.public_id), db=db, user=intruder)
    assert foreign_member.value.status_code == 404
    assert db.scalar(select(BusinessPartner.name).where(BusinessPartner.public_id == created.id)) == "Eigen AG"


@contextmanager
def _as_app(db: Session, tenant_id: int | None):
    db.flush()
    db.expire_all()
    db.execute(text("SET LOCAL ROLE hocx_app"))
    bind_tenant_scope(db, tenant_id)
    try:
        yield
    finally:
        bind_tenant_scope(db, None)
        db.execute(text("RESET ROLE"))
        db.expire_all()


def test_rls_hides_other_tenants_and_blocks_cross_tenant_rows(db, org):
    tenant, _actor = org
    other = make_tenant(db, "GP RLS")
    partner = BusinessPartner(tenant_id=tenant.id, kind="organization", name="RLS AG")
    db.add(partner)
    db.flush()
    db.add(BusinessPartnerRole(tenant_id=tenant.id, partner_id=partner.id, role="customer"))
    db.flush()
    partner_id = partner.id
    with _as_app(db, other.id):
        assert db.scalar(text("SELECT count(*) FROM business_partner WHERE id = :id"), {"id": partner_id}) == 0
        assert db.scalar(text("SELECT count(*) FROM business_partner_role WHERE partner_id = :id"), {"id": partner_id}) == 0
    with _as_app(db, tenant.id):
        assert db.scalar(text("SELECT count(*) FROM business_partner WHERE id = :id"), {"id": partner_id}) == 1
    # Rolle mit fremdem Mandanten auf diesen Partner: mandantengleicher FK verhindert es
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.add(BusinessPartnerRole(tenant_id=other.id, partner_id=partner_id, role="debtor"))
            db.flush()


@pytest.mark.parametrize("role", ["hocx_connector", "hocx_assistant", "hocx_abgabebox", "hocx_photo_worker"])
def test_service_roles_cannot_read_partner_tables(db, role):
    for table in ("business_partner", "business_partner_role", "business_partner_external_link"):
        assert db.scalar(text("SELECT has_table_privilege(:r, :t, 'SELECT')"), {"r": role, "t": f"public.{table}"}) is False


def test_new_functions_not_executable_by_public(db):
    for name in ("hocx_business_partner_number", "hocx_business_partner_guard", "hocx_business_partner_iban_check"):
        public = db.scalar(text(
            "SELECT EXISTS (SELECT 1 FROM pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a "
            "WHERE p.proname = :n AND a.grantee = 0 AND a.privilege_type = 'EXECUTE')"), {"n": name})
        assert public is False, name


# ── Auskunft, ANON, Export/Klon ──────────────────────────────────────────


def test_member_disclosure_contains_partner_record(db, org):
    tenant, actor = org
    member = make_app_user(db, email="gp-auskunft@example.com", tenant_id=tenant.id)
    routes.create_business_partner(sch.PartnerCreate(kind="person", member_id=member.public_id, roles=["supplier"]), db=db,
                                   user=_user(tenant.id, MANAGE, user_id=actor.id))
    data = personal.collect(db, member)
    assert data["business_partner"][0]["roles"] == "supplier"
    assert "business_partner" in personal._SECTIONS


def test_partner_disclosure_collects_all_data(db, org):
    tenant, actor = org
    created = _create_person(db, _user(tenant.id, MANAGE_PRIVATE, user_id=actor.id))
    partner = svc.get(db, tenant.id, created.id)
    data = svc.disclosure(db, partner)
    row = data["business_partner"][0]
    assert row["last_name"] == "Imboden" and row["zip"] == "3000" and row["roles"] == "debtor"
    from app.services.data_export import partner as partner_export

    archive, filename, _data = partner_export.build_archive(db, partner, password="ein-langes-testpasswort", language="de")
    try:
        assert filename.endswith(".zip") and archive.path.stat().st_size > 0
    finally:
        archive.path.unlink(missing_ok=True)


def test_partner_disclosure_route_needs_export_right(db, org):
    tenant, actor = org
    created = _create_person(db, _user(tenant.id, MANAGE_PRIVATE, user_id=actor.id))
    from app.schemas.data_export import ProtectedExportRequest

    with pytest.raises(HTTPException) as exc:
        routes.export_business_partner_data(created.id, ProtectedExportRequest(password="ein-langes-testpasswort"), db=db,
                                            user=_user(tenant.id, MANAGE_PRIVATE, user_id=actor.id))
    assert exc.value.status_code == 403


def test_anon_knows_partner_names_but_not_as_person_ids(db, org):
    tenant, actor = org
    _create_person(db, _user(tenant.id, MANAGE_PRIVATE, user_id=actor.id))
    routes.create_business_partner(sch.PartnerCreate(kind="organization", name="Holzbau Schmid AG"), db=db,
                                   user=_user(tenant.id, MANAGE, user_id=actor.id))
    known = load_known_entities(db, tenant.id)
    assert "Holzbau Schmid AG" in known.partners
    assert any(isinstance(person[0], tuple) and person[0][0] == "bp" and person[2] == "Imboden" for person in known.people)
    anon = Pseudonymizer(known=known)
    sent = anon.outgoing("Regula Imboden wohnt am Feldweg 3, 3000 Bern; Holzbau Schmid AG liefert.")
    for secret in ("Regula", "Imboden", "Feldweg 3", "Holzbau Schmid AG"):
        assert secret not in sent, secret
    # Platzhalter eines Geschäftspartners ist keine Personen-ID für Werkzeuge
    assert "[Person 1]" in sent and anon.person_for_label("[Person 1]") is None


def test_export_and_clone_carry_partners(db, org):
    tenant, actor = org
    user = _user(tenant.id, MANAGE, user_id=actor.id)
    routes.create_business_partner(sch.PartnerCreate(kind="organization", name="Klon AG", iban=IBAN, roles=["creditor"]), db=db, user=user)
    from app.services.tenant_clone_service import TenantCloneService
    from app.models import Tenant

    new_tenant = Tenant(name="GP Klon")
    db.add(new_tenant)
    db.flush()
    TenantCloneService()._clone_business_partners(db, tenant.id, new_tenant.id, participant_map={actor.id: actor.id})
    cloned = db.scalar(select(BusinessPartner).where(BusinessPartner.tenant_id == new_tenant.id))
    assert cloned.name == "Klon AG" and cloned.number == 1 and cloned.iban == IBAN
    assert db.scalar(select(BusinessPartnerRole.role).where(BusinessPartnerRole.partner_id == cloned.id)) == "creditor"


# ── Security-Review GP1 ──────────────────────────────────────────────────


def test_anonymize_private_person_needs_contact_details(db, org):
    tenant, actor = org
    created = _create_person(db, _user(tenant.id, MANAGE_PRIVATE, user_id=actor.id))
    with pytest.raises(HTTPException) as exc:
        routes.anonymize_business_partner(created.id, db=db, user=_user(tenant.id, MANAGE, user_id=actor.id))
    assert exc.value.status_code == 403
    assert db.scalar(select(BusinessPartner.last_name).where(BusinessPartner.public_id == created.id)) == "Imboden"


def test_write_response_with_private_data_is_audited(db, org):
    tenant, actor = org
    user = _user(tenant.id, MANAGE_PRIVATE, user_id=actor.id)
    created = _create_person(db, user)
    before = _audit_count(db, tenant.id, svc.VIEW_AUDIT_ACTION)
    editor = make_app_user(db, email="gp-editor@example.com", tenant_id=tenant.id)
    routes.update_business_partner(created.id, sch.PartnerUpdate(lock_version=1), db=db,
                                   user=_user(tenant.id, MANAGE_PRIVATE, user_id=editor.id))
    assert _audit_count(db, tenant.id, svc.VIEW_AUDIT_ACTION) == before + 1


def test_roles_do_not_reveal_hidden_iban(db, org):
    tenant, actor = org
    created = routes.create_business_partner(
        sch.PartnerCreate(kind="person", first_name="Ueli", last_name="Gisler", iban=IBAN, roles=["creditor"]), db=db,
        user=_user(tenant.id, MANAGE_PRIVATE, user_id=actor.id))
    with pytest.raises(HTTPException) as exc:
        routes.set_business_partner_roles(created.id, sch.PartnerRolesUpdate(roles=["debtor"]), db=db,
                                          user=_user(tenant.id, MANAGE, user_id=actor.id))
    assert exc.value.detail["code"] == "partner_contact_details_required"
