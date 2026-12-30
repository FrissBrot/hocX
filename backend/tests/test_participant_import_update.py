"""Import «Bestehende aktualisieren» (hocX 1.18, P8): Abgleich (Geschwister = unklar, nie geraten),
hitobito-geführte Felder übersprungen und gezählt, Rundlauf Export→Import = unverändert."""
import io
import secrets

import pyzipper

# Testpasswort zur Laufzeit (SECURITY-RULES 5.1), ≥ 12 Zeichen
_PW = "test-" + secrets.token_hex(8)

from app.models import PersonContact
from app.models.connection_entities import IntegrationConnection, IntegrationPersonLink
from app.services import participant_update_import
from app.services.participant_export_service import build_export
from app.services.participant_service import ParticipantService
from app.services.participant_table_service import make_query
from app.services.tabular_import import parse_csv_text
from tests.factories import make_current_user, make_participant, make_tenant


def _csv(text):
    return parse_csv_text(text)


def _manage_user(db, tenant_id, *, contact=True):
    perms = {"participants.read", "participants.contacts", "participants.manage"}
    if contact:
        perms.add("participants.contact_details")
    return make_current_user(tenant_id, permissions=frozenset(perms), max_classification=2 if contact else 1)


def _link_hitobito(db, tenant_id, person):
    connection = IntegrationConnection(
        tenant_id=tenant_id, provider="hitobito", display_name="MiData", status="active",
        auth_mode="token", instance_host="db.scout.ch",
    )
    db.add(connection)
    db.flush()
    db.add(IntegrationPersonLink(tenant_id=tenant_id, connection_id=connection.id, external_id="42", app_user_id=person.id, state="linked"))
    db.flush()


def test_siblings_same_email_are_unclear(db):
    tenant = make_tenant(db)
    anna = make_participant(db, tenant.id, "Anna")
    anna.email = "familie@example.org"
    ben = make_participant(db, tenant.id, "Ben")
    ben.email = "familie@example.org"
    db.flush()
    user = _manage_user(db, tenant.id)
    table = _csv("Name;E-Mail\nAnna;familie@example.org\n")
    preview = participant_update_import.preview(db, table, tenant_id=tenant.id, column_map=None, may_contact=True)
    assert preview.unclear_count == 1
    assert preview.rows[0].status == "unclear"


def test_new_and_update_and_unchanged(db):
    tenant = make_tenant(db)
    carla = make_participant(db, tenant.id, "Carla")
    carla.email = "carla@example.org"
    db.flush()
    user = _manage_user(db, tenant.id)
    table = _csv(
        "Name;E-Mail;Übername\n"
        "Carla;carla@example.org;Caro\n"     # update nickname
        "Carla;carla@example.org;\n"          # would be unchanged if nickname set; here still change first run
        "Dora;dora@example.org;\n"            # new
    )
    preview = participant_update_import.preview(db, table, tenant_id=tenant.id, column_map=None, may_contact=True)
    statuses = [r.status for r in preview.rows]
    assert "new" in statuses and "updated" in statuses
    result = participant_update_import.apply(db, ParticipantService(), table, tenant_id=tenant.id, column_map=None, actor=user, may_contact=True)
    assert len(result.created) == 1
    assert result.updated_count >= 1
    # Zweiter Lauf: alles unverändert
    again = participant_update_import.preview(db, _csv("Name;E-Mail;Übername\nCarla;carla@example.org;Caro\n"), tenant_id=tenant.id, column_map=None, may_contact=True)
    assert again.rows[0].status == "unchanged"


def test_hitobito_managed_fields_skipped_and_counted(db):
    tenant = make_tenant(db)
    person = make_participant(db, tenant.id, "Egon")
    person.email = "egon@example.org"
    person.last_name = "Alt"
    db.flush()
    _link_hitobito(db, tenant.id, person)
    user = _manage_user(db, tenant.id)
    # Nachname (von hitobito geführt) soll sich ändern -> übersprungen und gezählt, nicht angewandt.
    table = _csv("Name;E-Mail;Nachname\nEgon;egon@example.org;Neu\n")
    preview = participant_update_import.preview(db, table, tenant_id=tenant.id, column_map=None, may_contact=True)
    row = preview.rows[0]
    assert "last_name" in row.skipped_managed
    assert "last_name" in preview.managed_fields_skipped
    # Keine echte Änderung -> unverändert (die einzige Spalte war geführt)
    assert row.status == "unchanged"
    participant_update_import.apply(db, ParticipantService(), table, tenant_id=tenant.id, column_map=None, actor=user, may_contact=True)
    db.refresh(person)
    assert person.last_name == "Alt"


def test_contact_columns_ignored_without_right(db):
    tenant = make_tenant(db)
    person = make_participant(db, tenant.id, "Frida")
    person.email = "frida@example.org"
    db.flush()
    user = _manage_user(db, tenant.id, contact=False)
    table = _csv("Name;E-Mail;Telefon\nFrida;frida@example.org;079 123 45 67\n")
    preview = participant_update_import.preview(db, table, tenant_id=tenant.id, column_map=None, may_contact=False)
    # Ohne contact_details wird die Telefonspalte ignoriert -> keine Änderung
    assert preview.rows[0].status == "unchanged"


def test_roundtrip_export_then_update_is_unchanged(db):
    tenant = make_tenant(db)
    person = make_participant(db, tenant.id, "Gustav")
    person.email = "gustav@example.org"
    person.nickname = "Gus"
    db.add(PersonContact(tenant_id=tenant.id, user_id=person.id, phone_mobile="+41791234567", town="Bern"))
    db.flush()
    user = make_current_user(tenant.id, role="admin", max_classification=2)
    query = make_query(None, ["nickname", "email", "phone"], [], None, "all", 0, 2000)
    blob, filename, _details = build_export(db, user, query, fmt="csv", password=_PW)
    # ZIP mit Passwort entschlüsseln und die CSV lesen
    with pyzipper.AESZipFile(io.BytesIO(blob)) as archive:
        archive.setpassword(_PW.encode())
        csv_name = next(name for name in archive.namelist() if name.endswith(".csv"))
        csv_text = archive.read(csv_name).decode("utf-8-sig")
    table = parse_csv_text(csv_text)
    # Spalten der Exportdatei ausdrücklich zuordnen (wie im Import-Dialog, Schritt «Zuordnung»)
    column_map = {"display_name": "Name", "nickname": "Übername", "email": "E-Mail", "phone_mobile": "Telefon"}
    preview = participant_update_import.preview(db, table, tenant_id=tenant.id, column_map=column_map, may_contact=True)
    assert len(preview.rows) == 1
    assert preview.rows[0].status == "unchanged", preview.rows[0]


def test_failed_new_row_keeps_earlier_updates(db):
    """Eine neue Zeile mit ungültiger Adresse (400 beim Anlegen, vor jedem DB-Zugriff) darf frühere,
    noch nicht festgeschriebene Aktualisierungen derselben Datei nicht per rollback() verwerfen
    (Bug-Bounty 2026-12-30): sonst meldet das Ergebnis «aktualisiert», gespeichert ist nichts."""
    tenant = make_tenant(db)
    carla = make_participant(db, tenant.id, "Carla")
    carla.email = "carla@example.org"
    db.flush()
    user = _manage_user(db, tenant.id)
    table = _csv(
        "Name;E-Mail;Übername\n"
        "Carla;carla@example.org;Caro\n"        # Aktualisierung
        "Dora;dora example.org;\n"               # neu, Adresse ungültig -> Zeile Fehler
    )
    rollbacks: list[int] = []
    original = db.rollback
    db.rollback = lambda: (rollbacks.append(1), original())[1]
    try:
        result = participant_update_import.apply(
            db, ParticipantService(), table, tenant_id=tenant.id, column_map=None, actor=user, may_contact=True,
        )
    finally:
        db.rollback = original
    assert result.updated_count == 1
    assert result.errors == ["3"]
    assert rollbacks == []
    assert carla.nickname == "Caro"
