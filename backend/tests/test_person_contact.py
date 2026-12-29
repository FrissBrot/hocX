"""Kontaktdaten der Personen (hocX 1.17, P1; Migrationen 1500/1510, services/person_contact_service.py).

- Recht ``participants.contact_details``: MFA-pflichtig, ab Werk nur Admin, nicht in participants.manage;
  ohne MFA-Nachweis der Sitzung keine Kontaktdaten (auch in der Übergangsfrist).
- Fremde Kontaktdaten ändern: participants.manage **und** contact_details.
- Selbstbearbeitung nur des eigenen Kontos; GET-Wege schreiben keine Fachdaten.
- Lese-Audit (1.17-Nachtrag): Ansehen fremder Kontaktdaten/Verlauf = ein Eintrag ohne Werte,
  gedrosselt je Betrachter/Person; eigene Daten ohne Eintrag.
- Verlauf mit alten Werten, Audit ohne Werte, «Wert samt Verlauf entfernen».
- Aufbewahrung des Verlaufs einstellbar, ab Werk unbegrenzt (Job nur mit gesetzter Frist).
- Fremder Mandant, RLS, keine Rechte für Connector/Abgabebox/Foto-Dienst.
- Auskunft, Mandanten-Export/-Import, Klon, Löschen der Person, Maskierung des Übernamens.
"""
from __future__ import annotations

import dataclasses
import uuid
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select, text

from app.api.routes import person_contacts as routes
from app.api.routes import participants as participant_routes
from app.api.routes import retention as retention_routes
from app.core.permissions import P
from app.core.permissions_generated import CATALOG, SYSTEM_ROLE_PERMISSIONS
from app.models import AppUser, CircleMember, PersonContact, PersonContactChange, TenantRetentionPolicy
from app.schemas.person_contact import PersonContactErase, PersonContactUpdate
from app.services import person_contact_service as contacts
from tests.factories import make_app_user, make_current_user, make_participant, make_tenant
from app.core.swiss_date import swiss_today

READ = frozenset({P.PARTICIPANTS_READ})
MANAGE = frozenset({P.PARTICIPANTS_READ, P.PARTICIPANTS_CONTACTS, P.PARTICIPANTS_MANAGE})
DETAILS = frozenset({P.PARTICIPANTS_READ, P.PARTICIPANTS_CONTACT_DETAILS})
BOTH = MANAGE | DETAILS


def _user(tenant_id: int, user_id: int, permissions, *, mfa: bool = True):
    user = make_current_user(tenant_id, user_id=user_id, permissions=frozenset(permissions))
    return dataclasses.replace(user, mfa_verified=mfa, auth_time=datetime.now(UTC))


def _code(exc) -> str:
    detail = exc.value.detail
    return detail.get("code") if isinstance(detail, dict) else str(detail)


def _audits(db, tenant_id: int, action: str) -> list[dict]:
    return list(db.execute(
        text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = :a ORDER BY id"), {"t": tenant_id, "a": action}
    ).scalars())


@pytest.fixture
def org(db):
    tenant = make_tenant(db, "Kontakt-Organisation")
    admin = make_app_user(db, "admin-kontakt@example.com", tenant_id=tenant.id, first_name="Ada", last_name="Admin", role_code="admin")
    anna = make_app_user(db, "anna-kontakt@example.com", tenant_id=tenant.id, first_name="Anna", last_name="Muster", role_code="reader")
    beat = make_participant(db, tenant.id, "Beat Ohnelogin")
    other = make_tenant(db, "Fremde Organisation")
    stranger = make_participant(db, other.id, "Fremde Person")
    return SimpleNamespace(
        tenant=tenant, admin=admin, anna=anna, beat=beat, other=other, stranger=stranger,
        verwaltung=_user(tenant.id, admin.id, BOTH),
        anna_user=_user(tenant.id, anna.id, READ, mfa=False),
    )


def _patch(db, org, person, user=None, **values):
    return routes.patch_participant_contact(
        participant_id=person.public_id, payload=PersonContactUpdate(**values), db=db, user=user or org.verwaltung,
    )


# ── Rechte ───────────────────────────────────────────────────────────────


def test_permission_requires_mfa_admin_and_kassier_and_not_implied_by_manage():
    definition = CATALOG[P.PARTICIPANTS_CONTACT_DETAILS]
    assert definition.requires_mfa and definition.requires_passkey and P.PARTICIPANTS_READ in definition.implies
    assert P.PARTICIPANTS_CONTACT_DETAILS not in CATALOG[P.PARTICIPANTS_MANAGE].implies
    assert P.PARTICIPANTS_CONTACT_DETAILS in SYSTEM_ROLE_PERMISSIONS["admin"]
    # Seit 2030_kassier_reader_rights (Entscheid 22.12.2026) zusätzlich der Kassier (Drittadressen auf Rechnungen)
    for role, keys in SYSTEM_ROLE_PERMISSIONS.items():
        assert role in ("admin", "kassier") or P.PARTICIPANTS_CONTACT_DETAILS not in keys, role
    assert P.PARTICIPANTS_CONTACT_DETAILS in SYSTEM_ROLE_PERMISSIONS["kassier"]


def test_permission_row_exists_and_only_kassier_has_a_row(db):
    assert db.scalar(text("SELECT count(*) FROM permission WHERE key = 'participants.contact_details'")) == 1
    tenant = make_tenant(db, "Neue Organisation")
    holders = db.execute(text(
        "SELECT r.system_key FROM tenant_role_permission p JOIN tenant_role r ON r.id = p.role_id "
        "WHERE r.tenant_id = :t AND p.permission_key = 'participants.contact_details'"
    ), {"t": tenant.id}).scalars().all()
    assert holders == ["kassier"]  # admin hat ohne Zeilen alle Rechte; Kassier seit 2030


def test_reading_needs_the_right_and_mfa_proof(db, org):
    _patch(db, org, org.beat, phone_mobile="079 123 45 67")
    for permissions in (READ, MANAGE):
        with pytest.raises(HTTPException) as exc:
            routes.get_participant_contact(participant_id=org.beat.public_id, db=db, user=_user(org.tenant.id, org.admin.id, permissions))
        assert exc.value.status_code == 403 and _code(exc) == "permission_required"
    # Recht ohne MFA-Nachweis (z. B. Übergangsfrist ohne Faktor): nichts
    with pytest.raises(HTTPException) as exc:
        routes.get_participant_contact(participant_id=org.beat.public_id, db=db, user=_user(org.tenant.id, org.admin.id, DETAILS, mfa=False))
    assert exc.value.status_code == 403 and _code(exc) == "contact_details_mfa_required"
    read = routes.get_participant_contact(participant_id=org.beat.public_id, db=db, user=_user(org.tenant.id, org.admin.id, DETAILS))
    assert read.phone_mobile == "+41791234567"


def test_changing_needs_manage_and_contact_details(db, org):
    for permissions in (MANAGE, DETAILS):
        with pytest.raises(HTTPException) as exc:
            _patch(db, org, org.beat, user=_user(org.tenant.id, org.admin.id, permissions), town="Bern")
        assert exc.value.status_code == 403
    with pytest.raises(HTTPException) as exc:
        _patch(db, org, org.beat, user=_user(org.tenant.id, org.admin.id, BOTH, mfa=False), town="Bern")
    assert _code(exc) == "contact_details_mfa_required"
    for call in (routes.get_participant_contact_history,):
        with pytest.raises(HTTPException):
            call(participant_id=org.beat.public_id, db=db, user=_user(org.tenant.id, org.admin.id, DETAILS))
    with pytest.raises(HTTPException):
        routes.erase_participant_contact_field(
            participant_id=org.beat.public_id, payload=PersonContactErase(field="town"), db=db, user=_user(org.tenant.id, org.admin.id, DETAILS),
        )
    assert db.scalar(select(func.count()).select_from(PersonContact).where(PersonContact.user_id == org.beat.id)) == 0


def test_foreign_and_unknown_people_answer_alike(db, org):
    for person_id in (org.stranger.public_id, uuid.uuid4()):
        for call in (routes.get_participant_contact, routes.get_participant_contact_history):
            with pytest.raises(HTTPException) as exc:
                call(participant_id=person_id, db=db, user=org.verwaltung)
            assert exc.value.status_code == 404 and exc.value.detail == "Participant not found"
        with pytest.raises(HTTPException) as exc:
            routes.patch_participant_contact(participant_id=person_id, payload=PersonContactUpdate(town="Bern"), db=db, user=org.verwaltung)
        assert exc.value.status_code == 404
    assert db.scalar(select(func.count()).select_from(PersonContact).where(PersonContact.user_id == org.stranger.id)) == 0
    # Auch der Dienst selbst nimmt keine Person eines anderen Mandanten an
    with pytest.raises(LookupError):
        contacts.update(db, tenant_id=org.tenant.id, user_id=org.stranger.id, values={"town": "Bern"}, actor=org.verwaltung, source="manual")


# ── Schreiben, Verlauf, Audit ────────────────────────────────────────────


def test_update_normalizes_writes_history_and_audits_without_values(db, org):
    read = _patch(db, org, org.beat, phone_mobile="+41 (0)79 123 45 67", phone_other="0041 44 123 45 67", street="Hauptgasse 1",
                  zip="3000", town="Bern", birthdate=date(1990, 5, 17), nickname="Flamme")
    assert (read.phone_mobile, read.phone_other, read.country, read.nickname) == ("+41791234567", "+41441234567", "CH", "Flamme")
    read = _patch(db, org, org.beat, town="Thun", zip="3600", phone_other=None)
    assert (read.town, read.zip, read.phone_other, read.street) == ("Thun", "3600", None, "Hauptgasse 1")
    history = routes.get_participant_contact_history(participant_id=org.beat.public_id, db=db, user=org.verwaltung)
    town = [row for row in history if row.field == "town"]
    assert [(row.old_value, row.new_value) for row in town] == [("Bern", "Thun"), (None, "Bern")]
    assert {row.source for row in history} == {"manual"} and history[0].actor_name == org.admin.display_name
    assert any(row.field == "phone_other" and row.old_value == "+41441234567" and row.new_value is None for row in history)
    assert any(row.field == "birthdate" and row.new_value == "1990-05-17" for row in history)
    assert db.get(AppUser, org.beat.id).nickname == "Flamme"
    audits = _audits(db, org.tenant.id, "participant.contact_updated")
    assert audits[-1]["fields"] == ["phone_other", "zip", "town"] and audits[-1]["count"] == 3
    dumped = str(audits)
    for value in ("Thun", "Bern", "+41791234567", "1990-05-17", "Flamme", "Hauptgasse"):
        assert value not in dumped
    # Unverändert speichern: kein Verlauf, kein Audit
    before = len(history)
    _patch(db, org, org.beat, town="Thun")
    assert len(routes.get_participant_contact_history(participant_id=org.beat.public_id, db=db, user=org.verwaltung)) == before


@pytest.mark.parametrize(("values", "code"), [
    ({"phone_mobile": "123"}, "contact_phone_invalid"),
    ({"phone_mobile": "079 123 45"}, "contact_phone_invalid"),
    ({"birthdate": date(1899, 12, 31)}, "contact_birthdate_invalid"),
    ({"birthdate": swiss_today() + timedelta(days=2)}, "contact_birthdate_invalid"),
    ({"country": "Schweiz"}, "contact_country_invalid"),
    ({"zip": "30a0", "country": "CH"}, "contact_zip_invalid"),
    ({"nickname": "x" * 61}, "contact_too_long"),
])
def test_invalid_values_are_refused_without_changes(db, org, values, code):
    with pytest.raises(HTTPException) as exc:
        _patch(db, org, org.beat, **values)
    assert exc.value.status_code == 400 and _code(exc) == code
    assert db.scalar(select(func.count()).select_from(PersonContactChange).where(PersonContactChange.user_id == org.beat.id)) == 0


@pytest.mark.parametrize("values", [
    {"phone_mobile": "+49٣٠١٢٣٤٥٦٧"},
    {"phone_other": "+4१३०१२३४५६७"},
    {"phone_mobile": "+49３０１２３４５６７"},
    {"zip": "٣٠٠٠", "country": "CH"},
    {"zip": "３０００", "country": "CH"},
])
def test_non_ascii_digits_are_refused(db, org, values):
    """``\\d`` passt in Python auch auf arabisch-indische und Vollbreite-Ziffern: nur 0-9 sind gültig, mit Code statt Datenbankfehler."""
    with pytest.raises(HTTPException) as exc:
        _patch(db, org, org.beat, **values)
    assert exc.value.status_code == 400 and _code(exc) in ("contact_phone_invalid", "contact_zip_invalid")


def test_foreign_phone_numbers_and_countries(db, org):
    read = _patch(db, org, org.beat, phone_mobile="+49 30 1234567", street="Unter den Linden 1", zip="10117", town="Berlin", country="de")
    assert (read.phone_mobile, read.country, read.zip) == ("+49301234567", "DE", "10117")


def test_get_routes_never_write(db, org):
    read = routes.get_participant_contact(participant_id=org.beat.public_id, db=db, user=org.verwaltung)
    assert read.town is None and read.updated_at is None
    assert routes.get_participant_contact_history(participant_id=org.beat.public_id, db=db, user=org.verwaltung) == []
    routes.get_my_contact(db=db, user=org.anna_user)
    routes.get_my_contact_history(db=db, user=org.anna_user)
    assert db.scalar(select(func.count()).select_from(PersonContact).where(PersonContact.tenant_id == org.tenant.id)) == 0
    assert db.scalar(select(func.count()).select_from(PersonContactChange).where(PersonContactChange.tenant_id == org.tenant.id)) == 0


def _views(db, tenant_id: int) -> list[tuple]:
    return list(db.execute(
        text("SELECT actor_user_id, entity_type, entity_id, details_json FROM audit_log"
             " WHERE tenant_id = :t AND action = 'participant.contact_viewed' ORDER BY id"),
        {"t": tenant_id},
    ).all())


def test_viewing_foreign_contacts_is_audited_without_values_and_throttled(db, org):
    _patch(db, org, org.beat, town="Bern", phone_mobile="0791112233")
    assert _views(db, org.tenant.id) == []
    routes.get_participant_contact(participant_id=org.beat.public_id, db=db, user=org.verwaltung)
    views = _views(db, org.tenant.id)
    assert [(row.actor_user_id, row.entity_type, row.entity_id, row.details_json) for row in views] == [
        (org.admin.id, "participant", org.beat.id, {"view": "contact"}),
    ]
    assert "Bern" not in str(views) and "4179" not in str(views)
    # Viele Aufrufe (Kontakt und Verlauf) im Fenster: kein weiterer Eintrag
    for _ in range(3):
        routes.get_participant_contact(participant_id=org.beat.public_id, db=db, user=org.verwaltung)
        routes.get_participant_contact_history(participant_id=org.beat.public_id, db=db, user=org.verwaltung)
    assert len(_views(db, org.tenant.id)) == 1
    # Andere Person: eigener Eintrag
    routes.get_participant_contact_history(participant_id=org.anna.public_id, db=db, user=org.verwaltung)
    assert [(row.entity_id, row.details_json) for row in _views(db, org.tenant.id)][-1] == (org.anna.id, {"view": "history"})


def test_viewing_own_contacts_is_not_audited(db, org):
    routes.get_participant_contact(participant_id=org.admin.public_id, db=db, user=org.verwaltung)
    routes.get_participant_contact_history(participant_id=org.admin.public_id, db=db, user=org.verwaltung)
    routes.get_my_contact(db=db, user=org.anna_user)
    routes.get_my_contact_history(db=db, user=org.anna_user)
    assert _views(db, org.tenant.id) == []


def test_view_audit_writes_again_after_the_window(db, org, monkeypatch):
    monkeypatch.setattr(contacts, "VIEW_AUDIT_INTERVAL_MINUTES", 0)
    routes.get_participant_contact(participant_id=org.beat.public_id, db=db, user=org.verwaltung)
    routes.get_participant_contact(participant_id=org.beat.public_id, db=db, user=org.verwaltung)
    assert len(_views(db, org.tenant.id)) == 2


def test_refused_or_unknown_views_are_not_audited(db, org):
    with pytest.raises(HTTPException):
        routes.get_participant_contact(participant_id=org.beat.public_id, db=db, user=org.anna_user)
    with pytest.raises(HTTPException):
        routes.get_participant_contact(participant_id=org.stranger.public_id, db=db, user=org.verwaltung)
    assert _views(db, org.tenant.id) == [] and _views(db, org.other.id) == []


def test_erase_value_with_history(db, org):
    _patch(db, org, org.beat, town="Bern")
    _patch(db, org, org.beat, town="Thun", street="Weg 2")
    result = routes.erase_participant_contact_field(
        participant_id=org.beat.public_id, payload=PersonContactErase(field="town"), db=db, user=org.verwaltung,
    )
    assert result.history_removed == 2
    history = routes.get_participant_contact_history(participant_id=org.beat.public_id, db=db, user=org.verwaltung)
    assert {row.field for row in history} == {"street", "country"}
    assert routes.get_participant_contact(participant_id=org.beat.public_id, db=db, user=org.verwaltung).town is None
    assert _audits(db, org.tenant.id, "participant.contact_erased")[-1] == {"field": "town", "history_removed": 2}


# ── Selbstbearbeitung ────────────────────────────────────────────────────


def test_self_service_changes_and_sees_only_own_data(db, org):
    _patch(db, org, org.beat, town="Bern", phone_mobile="0791112233")
    circles_before = db.scalars(select(CircleMember.id).where(CircleMember.tenant_id == org.tenant.id).order_by(CircleMember.id)).all()
    # Anna hat nur participants.read und keine MFA: eigene Angaben ja, fremde nie
    read = routes.patch_my_contact(
        payload=PersonContactUpdate(nickname="Flamme", phone_mobile="078 999 88 77", street="Seeweg 3", zip="8000", town="Zürich",
                                    birthdate=date(2001, 2, 3)),
        db=db, user=org.anna_user,
    )
    assert (read.nickname, read.phone_mobile, read.town, read.country) == ("Flamme", "+41789998877", "Zürich", "CH")
    mine = routes.get_my_contact(db=db, user=org.anna_user)
    assert mine.town == "Zürich" and mine.birthdate == date(2001, 2, 3)
    history = routes.get_my_contact_history(db=db, user=org.anna_user)
    assert history and {row.source for row in history} == {"self"} and all(row.field != "phone_mobile" or row.new_value == "+41789998877" for row in history)
    # Beat unverändert, Annas Verlauf enthält nichts von Beat
    beat = routes.get_participant_contact(participant_id=org.beat.public_id, db=db, user=org.verwaltung)
    assert (beat.town, beat.phone_mobile) == ("Bern", "+41791112233")
    assert "Bern" not in str([row.model_dump() for row in history])
    with pytest.raises(HTTPException):
        routes.get_participant_contact(participant_id=org.beat.public_id, db=db, user=org.anna_user)
    with pytest.raises(HTTPException):
        routes.patch_participant_contact(participant_id=org.beat.public_id, payload=PersonContactUpdate(town="X"), db=db, user=org.anna_user)
    # Kontaktdaten ändern keine Kreis-Mitgliedschaft
    assert db.scalars(select(CircleMember.id).where(CircleMember.tenant_id == org.tenant.id).order_by(CircleMember.id)).all() == circles_before
    assert _audits(db, org.tenant.id, "participant.contact_updated")[-1]["source"] == "self"


def test_self_service_erase_and_no_foreign_person_id(db, org):
    routes.patch_my_contact(payload=PersonContactUpdate(phone_other="031 123 45 67"), db=db, user=org.anna_user)
    result = routes.erase_my_contact_field(payload=PersonContactErase(field="phone_other"), db=db, user=org.anna_user)
    assert result.history_removed == 1
    assert routes.get_my_contact(db=db, user=org.anna_user).phone_other is None
    # Die Selbst-Routen kennen keine Personen-ID
    import inspect

    for route in (routes.get_my_contact, routes.get_my_contact_history, routes.patch_my_contact, routes.erase_my_contact_field):
        assert "participant_id" not in inspect.signature(route).parameters
    with pytest.raises(Exception):
        PersonContactUpdate(town="Bern", user_id=org.beat.id)


def test_nickname_on_person_page_for_readers(db, org):
    routes.patch_my_contact(payload=PersonContactUpdate(nickname="Flamme"), db=db, user=org.anna_user)
    reader = make_current_user(org.tenant.id, user_id=org.beat.id, permissions=READ)
    read = participant_routes.get_participant(participant_id=org.anna.public_id, db=db, user=reader)
    assert read.nickname == "Flamme"
    assert "phone_mobile" not in type(read).model_fields


# ── Aufbewahrung des Verlaufs ────────────────────────────────────────────


def test_history_retention_is_unlimited_by_default_and_purges_only_with_a_period(db, org):
    _patch(db, org, org.beat, town="Bern")
    _patch(db, org, org.beat, town="Thun")
    db.execute(text("UPDATE person_contact_change SET changed_at = now() - interval '400 days' WHERE user_id = :u AND new_value = 'Bern'"),
               {"u": org.beat.id})
    policy = retention_routes.get_retention_policy(db=db, user=_user(org.tenant.id, org.admin.id, {P.SETTINGS_MANAGE}))
    assert policy.contact_history_months is None
    stats = contacts.run_purge_job(db)
    assert db.scalar(select(func.count()).select_from(PersonContactChange).where(PersonContactChange.user_id == org.beat.id)) == 3
    assert stats["deleted"] == 0 and stats["failed"] == 0

    retention_routes.update_retention_policy(
        payload=retention_routes.RetentionPolicyUpdate(contact_history_months=12), db=db, user=_user(org.tenant.id, org.admin.id, {P.SETTINGS_MANAGE}),
    )
    # Speichern ohne das Feld (ältere Oberfläche) setzt die Frist nicht zurück
    retention_routes.update_retention_policy(
        payload=retention_routes.RetentionPolicyUpdate(submissions_months=6), db=db, user=_user(org.tenant.id, org.admin.id, {P.SETTINGS_MANAGE}),
    )
    assert db.get(TenantRetentionPolicy, org.tenant.id).contact_history_months == 12
    stats = contacts.run_purge_job(db)
    assert stats["deleted"] >= 1 and stats["failed"] == 0
    remaining = db.scalars(select(PersonContactChange.new_value).where(PersonContactChange.user_id == org.beat.id)).all()
    assert "Bern" not in remaining and "Thun" in remaining
    # Der Stand bleibt
    assert routes.get_participant_contact(participant_id=org.beat.public_id, db=db, user=org.verwaltung).town == "Thun"


def test_history_purge_counts_calendar_months_not_30_day_blocks(db, org):
    """12 Monate sind ein Kalenderjahr (wie bei den anderen Aufbewahrungsfristen), nicht 360 Tage."""
    _patch(db, org, org.beat, town="Bern")
    _patch(db, org, org.beat, town="Thun")
    now = datetime(2027, 3, 1, 12, 0, tzinfo=UTC)
    db.execute(text("UPDATE person_contact_change SET changed_at = :at WHERE user_id = :u AND new_value = 'Bern'"),
               {"at": datetime(2026, 3, 3, 12, 0, tzinfo=UTC), "u": org.beat.id})  # 11 Monate und 26 Tage alt
    db.execute(text("UPDATE person_contact_change SET changed_at = :at WHERE user_id = :u AND new_value = 'Thun'"),
               {"at": datetime(2026, 2, 27, 12, 0, tzinfo=UTC), "u": org.beat.id})  # 12 Monate und 2 Tage alt
    contacts.purge_tenant(db, org.tenant.id, 12, now=now)
    remaining = db.scalars(select(PersonContactChange.new_value).where(PersonContactChange.user_id == org.beat.id)).all()
    assert "Bern" in remaining
    assert "Thun" not in remaining


def test_purge_job_is_registered_with_its_own_lock():
    from app.core.job_registry import JOB_DEFINITIONS
    from app.core.lock_ids import BACKGROUND_LOCK_IDS

    assert "contact_history_purge" in BACKGROUND_LOCK_IDS
    assert any(job.name == "contact_history_purge" for job in JOB_DEFINITIONS)


# ── Mandant, RLS, Datenbankrollen ────────────────────────────────────────


@pytest.mark.owner_setup(reason="wechselt per SET LOCAL ROLE auf die Laufzeitrolle hocx_app")
def test_rls_limits_contacts_to_the_bound_tenant(db, org):
    from tests.test_tenant_rls import as_app

    _patch(db, org, org.beat, town="Bern")
    db.add(PersonContact(tenant_id=org.other.id, user_id=org.stranger.id, town="Fremdort"))
    db.add(PersonContactChange(tenant_id=org.other.id, user_id=org.stranger.id, field="town", new_value="Fremdort", source="manual"))
    db.flush()
    tenant_id, stranger_id = org.tenant.id, org.stranger.id
    with as_app(db, tenant_id):
        assert set(db.scalars(select(PersonContact.town))) == {"Bern"}
        assert "Fremdort" not in set(db.scalars(select(PersonContactChange.new_value)))
        assert db.execute(text("UPDATE person_contact SET town = 'übernommen' WHERE user_id = :u"), {"u": stranger_id}).rowcount == 0


@pytest.mark.parametrize("role", ["hocx_connector", "hocx_abgabebox", "hocx_photo_worker"])
def test_other_database_roles_have_no_access(db, role):
    for table in ("person_contact", "person_contact_change"):
        allowed = db.scalar(text("SELECT has_table_privilege(:r, CAST(:t AS regclass), 'SELECT, INSERT, UPDATE, DELETE')"),
                            {"r": role, "t": f"public.{table}"})
        assert allowed is False, (role, table)


def test_connector_reads_the_nickname_for_masking(db):
    assert db.scalar(text("SELECT has_column_privilege('hocx_connector', 'public.app_user', 'nickname', 'SELECT')")) is True


def test_masking_replaces_recorded_nicknames(db, org):
    from app.claude_access.masking import Masker
    from app.claude_access.sources.protocols import masker

    routes.patch_my_contact(payload=PersonContactUpdate(nickname="Flamme"), db=db, user=org.anna_user)
    masked = masker(db, org.tenant.id).mask("Flamme hat das Protokoll geschrieben, Anna Muster auch.")
    assert "Flamme" not in masked and "Anna" not in masked
    # Ohne Übernamen unverändert (Rückwärtskompatibilität der 4er-Tupel)
    assert Masker.from_people([(1, "Anna", "Muster", "Anna Muster")]).mask("Flamme") == "Flamme"


# ── Datenschutz: Löschen, Auskunft, Export/Import, Klon ──────────────────


def test_deleting_the_person_deletes_contacts_and_history(db, org):
    _patch(db, org, org.beat, town="Bern", nickname="Bär")
    participant_routes.delete_participant(participant_id=org.beat.public_id, db=db, user=_user(org.tenant.id, org.admin.id, BOTH | {P.ACCESS_MANAGE}))
    assert db.scalar(select(func.count()).select_from(PersonContact).where(PersonContact.user_id == org.beat.id)) == 0
    assert db.scalar(select(func.count()).select_from(PersonContactChange).where(PersonContactChange.user_id == org.beat.id)) == 0


def test_personal_data_export_contains_own_contacts_and_history(db, org):
    from app.services.data_export import personal

    routes.patch_my_contact(payload=PersonContactUpdate(nickname="Flamme", town="Bern", zip="3000"), db=db, user=org.anna_user)
    routes.patch_my_contact(payload=PersonContactUpdate(town="Thun", zip="3600"), db=db, user=org.anna_user)
    person = db.get(AppUser, org.anna.id)
    own = personal.collect(db, person, contact_details=True)
    assert own["person"][0]["nickname"] == "Flamme"
    assert own["contact"][0]["town"] == "Thun"
    assert any(row["field"] == "town" and row["old_value"] == "Bern" and row["new_value"] == "Thun" for row in own["contact_history"])
    # Formelle Auskunft durch Dritte ohne contact_details: Übername ja, Adresse nein
    formal = personal.collect(db, person)
    assert formal["contact"] == [] and {row["field"] for row in formal["contact_history"]} == {"nickname"}
    # Archiv baut mit den neuen Blättern (Übersetzungen vorhanden)
    archive, _name = personal._write_archive(db, person, own, password="Ein-langes-Passwort-2026!", language="de")
    archive.path.unlink(missing_ok=True)


def test_tenant_export_import_and_clone(db, org):
    from app.services.tenant_clone_service import TenantCloneService
    from tests.test_tenant_export_import import _export_import

    _patch(db, org, org.beat, town="Bern", birthdate=date(1980, 1, 2), nickname="Bär")
    _patch(db, org, org.beat, town="Thun")
    imported, _warnings = _export_import(db, org.tenant.id, new_name="Kontakt (Import)")
    beat_new = db.scalar(select(AppUser).where(AppUser.tenant_id == imported.id, AppUser.display_name == "Beat Ohnelogin"))
    contact = db.get(PersonContact, beat_new.id)
    assert (contact.tenant_id, contact.town, contact.birthdate, beat_new.nickname) == (imported.id, "Thun", date(1980, 1, 2), "Bär")
    history = db.scalars(select(PersonContactChange).where(PersonContactChange.user_id == beat_new.id)).all()
    assert {(row.field, row.old_value, row.new_value) for row in history} >= {("town", "Bern", "Thun")}
    assert all(row.tenant_id == imported.id for row in history)

    cloned = TenantCloneService().clone_full(db, org.tenant.id, "Kontakt (Kopie)")
    beat_clone = db.scalar(select(AppUser).where(AppUser.tenant_id == cloned.id, AppUser.display_name == "Beat Ohnelogin"))
    assert db.get(PersonContact, beat_clone.id).town == "Thun" and beat_clone.nickname == "Bär"
    assert db.scalar(select(func.count()).select_from(PersonContactChange).where(PersonContactChange.tenant_id == cloned.id)) == 0


def test_structure_export_carries_no_contact_details(db, org):
    from app.services.tenant_export_service import TenantExportService

    _patch(db, org, org.beat, town="Bern")
    for scope in ("structure", "structure_lists"):
        manifest, _files = TenantExportService().collect(db, org.tenant.id, scope)
        assert "person_contact" not in manifest["tables"] and "person_contact_change" not in manifest["tables"]
    manifest, _files = TenantExportService().collect(db, org.tenant.id, "full")
    assert manifest["scope"] == "full" and manifest["tables"]["person_contact"][0]["town"] == "Bern"


def test_import_skips_damaged_history_rows(db, org):
    from tests.test_tenant_export_import import _export_import, _rewrite_manifest

    _patch(db, org, org.beat, town="Bern")

    def damage(manifest):
        rows = manifest["tables"]["person_contact_change"]
        rows.append({**rows[0], "field": "password_hash"})
        rows.append({**rows[0], "source": "evil"})
        rows.append({**rows[0], "changed_at": None})

    imported, _warnings = _export_import(db, org.tenant.id, new_name="Kontakt (beschädigt)", before_import=lambda path: _rewrite_manifest(path, damage))
    fields = db.scalars(select(PersonContactChange.field).where(PersonContactChange.tenant_id == imported.id)).all()
    assert "password_hash" not in fields and len([f for f in fields if f == "town"]) == 2


def test_nickname_rejects_invisible_characters_and_does_not_steal_names(db, org):
    from app.claude_access.masking import Masker

    for value in ("Fla‮mme", "Fla​mme", "Fla\x07mme"):
        with pytest.raises(HTTPException) as exc:
            routes.patch_my_contact(payload=PersonContactUpdate(nickname=value), db=db, user=org.anna_user)
        assert _code(exc) == "contact_invalid_characters"
    masker = Masker.from_people([(1, "Anna", "Muster", "Anna Muster", "Beat"), (2, "Beat", "Keller", "Beat Keller", None)])
    masker.mask("Anna Muster")
    assert masker.mask("Beat Keller") == "Person 2"


def test_assistant_masker_unmasks_nicknames_to_the_person(db, org):
    from app.claude_access.masking import masker_for_tenant

    routes.patch_my_contact(payload=PersonContactUpdate(nickname="Flamme"), db=db, user=org.anna_user)
    masker = masker_for_tenant(db, org.tenant.id)
    masked = masker.mask("Flamme leitet die Sitzung.")
    assert "Flamme" not in masked
    label = masked.split(" leitet")[0]
    assert masker.person_for_label(label) == org.anna.id
    assert org.anna.display_name in masker.unmask(masked)
