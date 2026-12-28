"""Nacht 2026-12-27 (mitglieder-rollen/rechte): Mitteilungen an Personen ohne Login (Entscheid E10):
eine neue Adresse, solange «Mitteilungen ohne Login» eingeschaltet ist, setzt nur access.manage
(PATCH /participants/{id}, notify_address_change). Der Import «Bestehende aktualisieren»
(nur participants.manage) setzte sie bisher trotzdem um."""
from app.services import participant_update_import
from app.services.participant_service import ParticipantService
from app.services.tabular_import import parse_csv_text
from tests.factories import make_current_user, make_participant, make_tenant


def _user(tenant_id, *, access=False):
    perms = {"participants.read", "participants.contacts", "participants.manage"}
    if access:
        perms.add("access.manage")
    return make_current_user(tenant_id, permissions=frozenset(perms), max_classification=1)


def _person(db, tenant):
    person = make_participant(db, tenant.id, "Carla")
    person.email = "carla@example.org"
    person.login_enabled = False
    person.notify_without_login = True
    db.flush()
    return person


def _apply(db, tenant, user):
    may_access = user.can("access.manage")
    table = parse_csv_text("Name;E-Mail\nCarla;umleitung@example.net\n")
    return participant_update_import.apply(
        db, ParticipantService(), table, tenant_id=tenant.id, column_map=None, actor=user, may_contact=False, may_access=may_access,
    )


def test_import_update_does_not_redirect_notify_address_without_access_manage(db):
    tenant = make_tenant(db)
    person = _person(db, tenant)
    _apply(db, tenant, _user(tenant.id))
    db.refresh(person)
    assert person.email == "carla@example.org"


def test_import_update_changes_notify_address_with_access_manage(db):
    tenant = make_tenant(db)
    person = _person(db, tenant)
    _apply(db, tenant, _user(tenant.id, access=True))
    db.refresh(person)
    assert person.email == "umleitung@example.net"
