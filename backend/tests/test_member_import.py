"""Mitglieder über den Assistenten (hocX 1.20 I8, Entscheid E5).

Geprüft (Anbieter nur nachgebaut, ``FakeProvider``):
- Ziele je Recht (Termine/Mitglieder), kein neues Recht; ohne «Personen verwalten» kein Import; nur Tabellen, nie Bilder.
- Dubletten-Vorschau: neu, aktualisieren, unverändert, unklar (Geschwister), ähnlich, doppelt in der Datei, Fehler.
- Kontaktfelder nur mit Kontaktdaten-Recht und zweitem Faktor (sonst weder gezeigt noch übernommen).
- hitobito-geführte Felder werden nie überschrieben; Login-Adresse nie.
- Übernehmen über den normalen Aufruf der Person, nur angebotene Entscheide (keine fremde Person wählbar), Teilimport,
  Stapel, Audit ohne Personendaten; Rückgängig (löschen bzw. alte Werte, Geändertes bleibt), einmal, nicht fremd.
- KI höchstens mit dem Spaltenprofil (Form A): keine Zellinhalte, keine Titel ohne erkannte Kopfzeile, Bestätigung.
- ANON-Erweiterung für Spaltentitel (Testset), Selbstauskunft und Aufräumen der alten Werte.
"""
from __future__ import annotations

import asyncio
import io
import json
from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import func, select, text
from starlette.datastructures import Headers

from app.api.routes import assistant as assistant_routes
from app.api.routes import member_import as routes
from app.assistant import import_ai, member_import_ai, provider, settings_service
from app.assistant.provider import FakeProvider
from app.claude_access.anon import Pseudonymizer
from app.core.config import settings
from app.core.features_generated import F
from app.core.security import build_current_user
from app.models import AppUser, AssistantQuestion, ImportBatch, ImportBatchChange, Participant, PersonContact, Plan
from app.models.connection_entities import IntegrationConnection, IntegrationPersonLink
from app.services import member_import_batch_service
from app.services.data_export import personal as personal_data
from tests.anon_testset import KNOWN, MEMBER_HEADER_CASES
from tests.factories import DEFAULT_TEST_FEATURES, grant_tenant_feature, make_app_user, make_current_user, make_participant, make_tenant

CONFIRMED = {"provider_confirmed_on": date(2026, 12, 1), "provider_confirmed_ref": "Testbestätigung"}


@pytest.fixture(autouse=True)
def fake_provider(monkeypatch):
    fake = FakeProvider()
    provider.set_provider_override(fake)
    monkeypatch.setattr(settings, "assistant_global_requests_per_minute", 100_000)
    monkeypatch.setattr(member_import_ai, "within_limit", lambda *args, **kwargs: True)
    monkeypatch.setattr("app.services.setup.service.dpa_block_active", lambda *args, **kwargs: False)
    yield fake
    provider.set_provider_override(None)


def _ready(db, *, role: str = "admin", mfa: bool = True, ai_on: bool = False, quota: int = 50):
    code = f"i8-{role}-{datetime.now(UTC).timestamp()}"
    db.add(Plan(code=code, name=f"Plan {code}", included_assistant_credits=quota))
    db.flush()
    tenant = make_tenant(db, f"Mitglieder {code}")
    tenant.plan_code = code
    grant_tenant_feature(db, tenant.id, F.ASSISTANT.value)
    person = make_app_user(db, f"i8-{tenant.id}@example.com", tenant_id=tenant.id, role_code=role)
    settings_service.update_platform(db, admin_id=None, availability="all", paused=False, user_per_minute=60, max_question_chars=2000,
                                     models=settings_service.DEFAULT_MODELS, **CONFIRMED, import_ai_availability="all")
    settings_service.set_tenant_enabled(db, tenant.id, True, actor_user_id=person.id)
    settings_service.set_tenant_import(db, tenant.id, True, actor_user_id=person.id)
    if ai_on:
        settings_service.set_tenant_import_ai(db, tenant.id, True, actor_user_id=person.id)
    db.flush()
    user = build_current_user(db, person)
    user.auth_time = datetime.now(UTC)
    user.mfa_verified = mfa
    return tenant, user


def _upload(data: bytes, filename: str) -> UploadFile:
    return UploadFile(file=io.BytesIO(data), filename=filename, headers=Headers({"content-type": "application/octet-stream"}))


def _analyze(db, user, data: str | bytes, filename: str = "mitglieder.csv", *, column_map: str = "", ai: bool = False, ai_ack: bool = False):
    raw = data.encode() if isinstance(data, str) else data
    return asyncio.run(routes._analyze_impl(file=_upload(raw, filename), column_map=column_map, ai=ai, ai_ack=ai_ack, db=db, user=user))


def _apply(db, user, data: str, decisions: dict | None = None, *, column_map: str = ""):
    return asyncio.run(routes._apply_impl(file=_upload(data.encode(), "mitglieder.csv"), column_map=column_map,
                                          decisions=json.dumps(decisions or {}), source="assistant", db=db, user=user))


def _person(db, tenant_id: int, name: str, email: str | None = None, **values) -> Participant:
    person = make_participant(db, tenant_id, name)
    person.email = email
    for key, value in values.items():
        setattr(person, key, value)
    db.flush()
    return person


def _rows(analysis) -> dict[int, dict]:
    return {row["row_number"]: row for row in analysis["rows"]}


# ── Ziele und Rechte ──────────────────────────────────────────────────────────────────────────


def test_targets_follow_permissions_without_new_permission(db):
    _tenant, admin = _ready(db)
    assert assistant_routes.get_assistant_status(db=db, user=admin)["import_targets"] == ["events", "lists", "members"]
    _tenant, writer = _ready(db, role="reader")
    status = assistant_routes.get_assistant_status(db=db, user=writer)
    assert "members" not in status.get("import_targets", [])
    with pytest.raises(HTTPException) as caught:
        _analyze(db, writer, "Vorname;Nachname\nAnna;Muster\n")
    assert caught.value.status_code == 403
    # Nur «Personen verwalten» (ohne «Termine bearbeiten»): nur Mitglieder
    tenant = make_tenant(db, "Nur Personen")
    grant_tenant_feature(db, tenant.id, F.ASSISTANT.value)
    settings_service.set_tenant_enabled(db, tenant.id, True, actor_user_id=None)
    settings_service.set_tenant_import(db, tenant.id, True, actor_user_id=None)
    only = make_current_user(tenant.id, features=DEFAULT_TEST_FEATURES | {F.ASSISTANT.value},
                             permissions=frozenset({"assistant.use", "participants.read", "participants.contacts", "participants.manage"}))
    assert settings_service.import_targets(db, only) == ["members"]
    assert settings_service.import_reason(db, only) == "permission_missing"


def test_switch_off_blocks_members(db):
    tenant, user = _ready(db)
    settings_service.set_tenant_import(db, tenant.id, False, actor_user_id=user.user_id)
    with pytest.raises(HTTPException) as caught:
        _analyze(db, user, "Vorname;Nachname\nAnna;Muster\n")
    assert caught.value.detail["params"]["reason"] == "import_disabled"


def test_images_and_pdfs_are_refused(db):
    _tenant, user = _ready(db)
    png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    with pytest.raises(HTTPException) as caught:
        _analyze(db, user, png, "liste.png")
    assert caught.value.detail["code"] == "member_import_table_only"
    with pytest.raises(HTTPException) as caught:
        _analyze(db, user, b"%PDF-1.4\n%x\n", "liste.pdf")
    assert caught.value.detail["code"] == "member_import_table_only"


# ── Vorschau ──────────────────────────────────────────────────────────────────────────────────

TABLE = (
    "Vorname;Nachname;E-Mail;Eintritt;Telefon;Geburtsdatum\n"
    "Carla;Brunner;carla@example.org;01.01.2020;079 123 45 67;14.03.2011\n"   # 2 aktualisieren (Eintritt, Telefon …)
    "Dora;Keller;dora@example.org;;;\n"                                       # 3 neu
    "Anna;Schmid;familie@example.org;;;\n"                                    # 4 unklar (Geschwister)
    "Müller;Hans;;;;\n"                                                       # 5 ähnlich (Hans Mueller → Muller Hans)
    "Dora;Keller;dora@example.org;;;\n"                                       # 6 doppelt in der Datei
    ";;nur@example.org;;;\n"                                                  # 7 Fehler: Name fehlt
    "Eva;Frei;eva@example.org;31.02.2020;;\n"                                 # 8 Fehler: Eintritt ungültig
)


def _seed(db, tenant_id):
    carla = _person(db, tenant_id, "Carla Brunner", "carla@example.org", first_name="Carla", last_name="Brunner")
    anna = _person(db, tenant_id, "Anna Schmid", "familie@example.org", first_name="Anna", last_name="Schmid")
    ben = _person(db, tenant_id, "Ben Schmid", "familie@example.org", first_name="Ben", last_name="Schmid")
    hans = _person(db, tenant_id, "Hans Müller", None, first_name="Hans", last_name="Müller")
    return carla, anna, ben, hans


def test_preview_shows_duplicates_and_writes_nothing(db, fake_provider):
    tenant, user = _ready(db)
    carla, anna, ben, hans = _seed(db, tenant.id)
    before = db.scalar(select(func.count(Participant.id)).where(Participant.tenant_id == tenant.id))
    analysis = _analyze(db, user, TABLE)
    rows = _rows(analysis)
    assert {number: row["status"] for number, row in rows.items()} == {
        2: "update", 3: "new", 4: "unclear", 5: "similar", 6: "file_duplicate", 7: "error", 8: "error",
    }
    assert rows[2]["person_id"] == str(carla.public_id)
    assert {change["field"] for change in rows[2]["changes"]} == {"joined_at", "phone_mobile", "birthdate"}
    assert {candidate["id"] for candidate in rows[4]["candidates"]} == {str(anna.public_id), str(ben.public_id)}
    assert rows[4]["default_action"] == "skip" and f"match:{anna.public_id}" in rows[4]["actions"]
    assert [candidate["id"] for candidate in rows[5]["candidates"]] == [str(hans.public_id)]
    assert rows[5]["default_action"] == "skip" and "create" in rows[5]["actions"]
    assert rows[6]["duplicate_of"] == 3 and rows[6]["actions"] == ["skip"]
    assert (rows[7]["error_code"], rows[8]["error_code"]) == ("nameMissing", "joinedAtInvalid")
    assert analysis["counts"]["new"] == 1 and analysis["ai"] is None  # KI für die Organisation aus
    # Lokal: kein Anbieter, nichts angelegt
    assert fake_provider.requests == []
    assert db.scalar(select(func.count(Participant.id)).where(Participant.tenant_id == tenant.id)) == before
    assert db.scalar(select(func.count(ImportBatch.id)).where(ImportBatch.tenant_id == tenant.id)) == 0


@pytest.mark.parametrize("mfa,contact_right", [(False, True), (True, False)])
def test_contact_fields_need_right_and_second_factor(db, mfa, contact_right):
    tenant, user = _ready(db, mfa=mfa)
    if not contact_right:
        user = make_current_user(tenant.id, user_id=user.user_id, permissions=frozenset(
            {"assistant.use", "participants.read", "participants.contacts", "participants.manage"}))
        user.mfa_verified = True
    carla = _person(db, tenant.id, "Carla Brunner", "carla@example.org", first_name="Carla", last_name="Brunner")
    analysis = _analyze(db, user, TABLE) if contact_right else asyncio.run(routes._preview_impl(
        file=_upload(TABLE.encode(), "m.csv"), column_map="", db=db, user=user))
    assert analysis["may_contact"] is False
    ignored = {column["header"] for column in analysis["columns"] if column["ignored"]}
    assert ignored == {"Telefon", "Geburtsdatum"}
    row = _rows(analysis)[2]
    assert {change["field"] for change in row["changes"]} == {"joined_at"}
    dumped = json.dumps(analysis)
    # Weder Telefon (in keiner Schreibweise) noch Geburtsdatum in der Antwort (IDs können zufällig «079» enthalten)
    assert "079 123" not in dumped and "41791234567" not in dumped and "2011-03-14" not in dumped and "14.03.2011" not in dumped
    _apply(db, user, TABLE)
    assert db.scalar(select(PersonContact).where(PersonContact.user_id == carla.id)) is None


def test_hitobito_managed_fields_are_never_overwritten(db):
    tenant, user = _ready(db)
    carla = _person(db, tenant.id, "Carla Brunner", "carla@example.org", first_name="Carla", last_name="Brunner")
    connection = IntegrationConnection(tenant_id=tenant.id, provider="hitobito", display_name="MiData", status="active",
                                       auth_mode="token", instance_host="db.scout.ch")
    db.add(connection)
    db.flush()
    db.add(IntegrationPersonLink(tenant_id=tenant.id, connection_id=connection.id, external_id="42", app_user_id=carla.id, state="linked"))
    db.flush()
    table = "Vorname;Nachname;E-Mail;Eintritt;Übername\nCarla;Brunner;carla@example.org;01.01.2020;Caro\n"
    row = _rows(_analyze(db, user, table))[2]
    assert row["managed_source"] == "MiData" and "joined_at" in row["skipped_managed"]
    assert {change["field"] for change in row["changes"]} == {"nickname"}
    _apply(db, user, table)
    db.refresh(carla)
    assert carla.joined_at is None and carla.nickname == "Caro"


# ── Übernehmen ────────────────────────────────────────────────────────────────────────────────


def test_apply_creates_updates_and_respects_decisions(db):
    tenant, user = _ready(db)
    carla, anna, ben, hans = _seed(db, tenant.id)
    other_tenant = make_tenant(db, "Fremd")
    stranger = _person(db, other_tenant.id, "Anna Schmid", "familie@example.org")
    decisions = {"4": f"match:{stranger.public_id}", "5": "create", "8": "create"}
    result = _apply(db, user, TABLE, decisions)
    assert (result["created_count"], result["updated_count"]) == (2, 1)
    assert result["errors"] == [7, 8] and result["batch_id"] is not None
    # Fremde Person nicht wählbar: Zeile ausgelassen, nichts beim fremden Mandanten geändert
    db.refresh(stranger)
    assert stranger.joined_at is None
    names = set(db.scalars(select(Participant.display_name).where(Participant.tenant_id == tenant.id)))
    assert {"Dora Keller", "Müller Hans"} <= names
    dora = db.scalar(select(Participant).where(Participant.tenant_id == tenant.id, Participant.display_name == "Dora Keller"))
    batch = db.scalar(select(ImportBatch).where(ImportBatch.public_id == result["batch_id"]))
    assert dora.import_batch_id == batch.id and dora.login_enabled is False
    assert (batch.target, batch.source, batch.created_count, batch.updated_count) == ("participant", "assistant", 2, 1)
    db.refresh(carla)
    assert carla.joined_at == date(2020, 1, 1)
    contact = db.scalar(select(PersonContact).where(PersonContact.user_id == carla.id))
    assert contact.phone_mobile == "+41791234567" and contact.birthdate == date(2011, 3, 14)
    journal = {(change.field, change.old_value, change.new_value) for change in db.scalars(
        select(ImportBatchChange).where(ImportBatchChange.batch_id == batch.id))}
    assert ("joined_at", None, "2020-01-01") in journal and ("phone_mobile", None, "+41791234567") in journal
    # Audit nur mit Zahlen
    details = db.execute(text("SELECT details_json FROM audit_log WHERE action = 'participant.imported' AND tenant_id = :t"),
                         {"t": tenant.id}).scalar_one()
    assert details["created"] == 2 and "Dora" not in json.dumps(details) and "example.org" not in json.dumps(details)


def test_match_decision_updates_chosen_sibling(db):
    tenant, user = _ready(db)
    _carla, anna, ben, _hans = _seed(db, tenant.id)
    table = "Vorname;Nachname;E-Mail;Übername\nAnna;Schmid;familie@example.org;Anni\n"
    result = _apply(db, user, table, {"2": f"match:{anna.public_id}"})
    assert result["updated_count"] == 1
    db.refresh(anna)
    db.refresh(ben)
    assert (anna.nickname, ben.nickname) == ("Anni", None)


def test_invalid_decisions_are_rejected(db):
    _tenant, user = _ready(db)
    for bad in ({"2": "delete"}, {"x": "skip"}, {"2": "match:keine-id"}):
        with pytest.raises(HTTPException) as caught:
            _apply(db, user, "Vorname;Nachname\nAnna;Muster\n", bad)
        assert caught.value.detail["code"] == "import_options_invalid"


def test_login_address_is_never_changed(db):
    tenant, user = _ready(db)
    login = db.get(AppUser, user.user_id)
    table = f"Name;E-Mail;Eintritt\n{login.display_name};anders@example.org;01.02.2021\n"
    row = _rows(_analyze(db, user, table))[2]
    assert "email" in row["skipped_managed"]


# ── Rückgängig ────────────────────────────────────────────────────────────────────────────────


def test_undo_deletes_unchanged_restores_fields_and_keeps_changed(db):
    tenant, user = _ready(db)
    carla, *_rest = _seed(db, tenant.id)
    table = "Vorname;Nachname;E-Mail;Eintritt\nCarla;Brunner;carla@example.org;01.01.2020\nDora;Keller;dora@example.org;\nEli;Wyss;;\n"
    result = _apply(db, user, table)
    batch_id = result["batch_id"]
    eli = db.scalar(select(Participant).where(Participant.tenant_id == tenant.id, Participant.display_name == "Eli Wyss"))
    # Eli wurde seither geändert: bleibt (der Test läuft in einer Transaktion - «später» heisst hier: Anlage früher)
    db.execute(text("UPDATE app_user SET first_name = 'Elias' WHERE id = :id"), {"id": eli.id})
    db.execute(text("UPDATE app_user SET created_at = created_at - interval '1 minute' WHERE id = :id"), {"id": eli.id})
    db.flush()
    plan = routes.preview_member_import_undo(batch_id=batch_id, db=db, user=user)
    assert (plan["delete_count"], plan["restore_count"], plan["kept_count"]) == (1, 1, 1)
    assert plan["kept"][0]["reason"] == "changed"
    undone = routes.undo_member_import(batch_id=batch_id, db=db, user=user)
    assert (undone["deleted_count"], undone["restored_count"]) == (1, 1)
    assert db.scalar(select(Participant.id).where(Participant.tenant_id == tenant.id, Participant.display_name == "Dora Keller")) is None
    db.refresh(carla)
    assert carla.joined_at is None
    assert db.scalar(select(func.count(ImportBatchChange.id)).where(ImportBatchChange.tenant_id == tenant.id)) == 0
    listed = routes.list_member_imports(db=db, user=user)
    assert listed[0]["status"] == "undone" and listed[0]["undone_count"] == 1
    with pytest.raises(HTTPException) as caught:
        routes.undo_member_import(batch_id=batch_id, db=db, user=user)
    assert caught.value.status_code == 409


def test_undo_keeps_field_changed_since_and_linked_person(db):
    tenant, user = _ready(db)
    carla, *_rest = _seed(db, tenant.id)
    table = "Vorname;Nachname;E-Mail;Eintritt\nCarla;Brunner;carla@example.org;01.01.2020\nDora;Keller;dora@example.org;\n"
    batch_id = _apply(db, user, table)["batch_id"]
    carla.joined_at = date(2019, 5, 5)
    dora = db.scalar(select(Participant).where(Participant.tenant_id == tenant.id, Participant.display_name == "Dora Keller"))
    # Dora wurde seither einer Pendenz zugewiesen o. ä. (hier: Anmeldeprofil eines Kreises über ein Fremdschlüssel-Feld)
    db.execute(text("UPDATE import_batch SET created_by = :p WHERE public_id = :b"), {"p": dora.id, "b": batch_id})
    db.flush()
    plan = routes.preview_member_import_undo(batch_id=batch_id, db=db, user=user)
    reasons = sorted(item["reason"] for item in plan["kept"])
    assert reasons == ["changed", "linked"] and plan["delete_count"] == 0


def test_undo_other_tenant_and_expired(db):
    tenant, user = _ready(db)
    batch_id = _apply(db, user, "Vorname;Nachname\nZora;Blum\n")["batch_id"]
    _other, stranger = _ready(db)
    with pytest.raises(HTTPException) as caught:
        routes.undo_member_import(batch_id=batch_id, db=db, user=stranger)
    assert caught.value.status_code == 404
    db.execute(text("UPDATE import_batch SET created_at = now() - interval '31 days' WHERE public_id = :b"), {"b": batch_id})
    db.flush()
    db.expire_all()
    with pytest.raises(HTTPException) as caught:
        routes.undo_member_import(batch_id=batch_id, db=db, user=user)
    assert caught.value.detail["code"] == "import_undo_expired"


def test_old_values_in_self_service_export_and_purged(db):
    tenant, user = _ready(db)
    carla, *_rest = _seed(db, tenant.id)
    _apply(db, user, "Vorname;Nachname;E-Mail;Telefon\nCarla;Brunner;carla@example.org;079 123 45 67\n")
    full = personal_data.collect(db, carla, contact_details=True)
    assert [row["field"] for row in full["import_changes"]] == ["phone_mobile"]
    assert personal_data.collect(db, carla, contact_details=False)["import_changes"] == []
    db.execute(text("UPDATE import_batch_change SET created_at = now() - interval '40 days' WHERE tenant_id = :t"), {"t": tenant.id})
    db.flush()
    assert member_import_batch_service.purge_expired(db) >= 1
    assert db.scalar(select(func.count(ImportBatchChange.id)).where(ImportBatchChange.tenant_id == tenant.id)) == 0


# ── KI: höchstens das Spaltenprofil ──────────────────────────────────────────────────────────

AI_TABLE = (
    "Vorname;Nachname;Erziehungsberechtigt;Natelnummer Eltern\n"
    "Lea;Gast;Beat Keller;079 765 43 21\n"
    "Tim;Frei;Rosa Stein;078 111 22 33\n"
)


def test_ai_sees_only_column_profile(db, fake_provider):
    tenant, user = _ready(db, ai_on=True)
    local = _analyze(db, user, AI_TABLE)
    assert local["ai"]["offered"] is True and fake_provider.requests == []
    with pytest.raises(HTTPException) as caught:
        _analyze(db, user, AI_TABLE, ai=True)
    assert caught.value.detail["code"] == "assistant_import_ai_ack_required"
    fake_provider.replies["member_import_columns"] = [json.dumps({"columns": [
        {"index": 3, "role": "phone_mobile"}, {"index": 0, "role": "email"}, {"index": 2, "role": "ignore"}, {"index": 9, "role": "zip"},
    ]})]
    analysis = _analyze(db, user, AI_TABLE, ai=True, ai_ack=True)
    [request] = fake_provider.requests
    assert fake_provider.tool_requests == [] and request.schema_name == "member_import_columns"
    for secret in ("Lea", "Gast", "Beat Keller", "Rosa Stein", "079 765 43 21", "078"):
        assert secret not in request.user
    # Bekannte Titel gehen hinaus, Titel in Namensform nur als Form; Werte nur als Form
    assert "| Vorname |" in request.user and "Erziehungsberechtigt" in request.user and "Natelnummer Eltern" not in request.user
    assert "Text, 2 Wörter" in request.user and "BEGINN DATEN" in request.user
    # Nur offene Spalten: «Vorname» (Regel) und Index 9 verworfen
    assert analysis["ai"]["used"] is True and analysis["ai"]["dropped"] == 2
    assert analysis["column_map"]["phone_mobile"] == "Natelnummer Eltern"
    question = db.scalar(select(AssistantQuestion).where(AssistantQuestion.tenant_id == tenant.id))
    assert (question.area, question.path, question.stage) == ("member_import", "import", "I")
    assert db.scalar(select(func.count(ImportBatch.id)).where(ImportBatch.tenant_id == tenant.id)) == 0


def test_ai_never_sends_titles_without_recognised_header(db, fake_provider):
    _tenant, user = _ready(db, ai_on=True)
    # Ohne Kopfzeile: die erste Zeile ist eine Person
    table = "Lea Gast;lea@example.org;Bern\nTim Frei;tim@example.org;Thun\n"
    fake_provider.replies["member_import_columns"] = [json.dumps({"columns": []})]
    analysis = _analyze(db, user, table, ai=True, ai_ack=True)
    [request] = fake_provider.requests
    for secret in ("Lea", "Gast", "lea@example.org", "Bern", "Tim", "Thun"):
        assert secret not in request.user
    assert analysis["ai"]["error"] == "no_result"


def test_member_header_anon_testset():
    hits = total = keeps = alarms = 0
    for title, secrets, kept in MEMBER_HEADER_CASES:
        anon = Pseudonymizer(known=KNOWN)
        sent = member_import_ai.member_title(title, known_header=True, anon=anon)
        for secret in secrets:
            total += 1
            hits += secret not in sent
        for value in kept:
            keeps += 1
            alarms += value not in sent
    assert hits == total
    assert alarms == 0


def test_file_limit_shared_with_event_import(db, monkeypatch):
    _tenant, user = _ready(db)
    calls: list[str] = []

    def fake_limit(key, **kwargs):
        calls.append(key)
        if key.startswith(f"{import_ai.FILE_LIMIT_KEY}:"):
            raise HTTPException(status_code=429, detail={"code": "rate_limited"})

    monkeypatch.setattr(routes, "enforce_rate_limit", fake_limit)
    with pytest.raises(HTTPException) as caught:
        _analyze(db, user, "Vorname;Nachname\nAnna;Muster\n")
    assert caught.value.status_code == 429 and calls == [f"{import_ai.FILE_LIMIT_KEY}:{user.user_id}"]


def test_column_map_preview_needs_no_assistant(db):
    tenant, user = _ready(db)
    settings_service.set_tenant_import(db, tenant.id, False, actor_user_id=user.user_id)
    table = "Kind;Mail\nAnna Muster;anna@example.org\n"
    analysis = asyncio.run(routes._preview_impl(file=_upload(table.encode(), "m.csv"),
                                                column_map=json.dumps({"display_name": "Kind", "email": "Mail"}), db=db, user=user))
    row = _rows(analysis)[2]
    assert row["status"] == "new" and row["display_name"] == "Anna Muster"
    assert {column["header"]: column["source"] for column in analysis["columns"]} == {"Kind": "user", "Mail": "user"}


def test_expired_batch_not_listed_as_active(db):
    tenant, user = _ready(db)
    _apply(db, user, "Vorname;Nachname\nZora;Blum\n")
    db.execute(text("UPDATE import_batch SET created_at = :c WHERE tenant_id = :t"), {"c": datetime.now(UTC) - timedelta(days=40), "t": tenant.id})
    db.flush()
    assert routes.list_member_imports(db=db, user=user)[0]["status"] == "expired"


# ── Nachträge Security-Review ─────────────────────────────────────────────────────────────────


def test_undo_keeps_person_referenced_in_json_or_with_extra_role(db):
    tenant, user = _ready(db)
    table = "Vorname;Nachname\nFio;Lang\nGil;Kurz\nHeli;Rot\n"
    batch_id = _apply(db, user, table)["batch_id"]
    people = {person.first_name: person for person in db.scalars(select(Participant).where(
        Participant.tenant_id == tenant.id, Participant.import_batch_id.is_not(None)))}
    # Fio steht in einem Schnappschuss (JSON ohne Fremdschlüssel, wie die Protokoll-Anwesenheit), Gil bekam eine Rolle dazu
    cycle = db.execute(text("INSERT INTO cycle_config (tenant_id, name, reset_month, reset_day) VALUES (:t, 'Jahr', 12, 31) RETURNING id"),
                       {"t": tenant.id}).scalar_one()
    db.execute(text("INSERT INTO table_snapshot (id, tenant_id, cycle_config_id, cycle_year, table_name, snapshot_json) "
                    "VALUES (nextval(pg_get_serial_sequence('table_snapshot', 'id')), :t, :c, 2026, 'x', CAST(:j AS jsonb))"),
                   {"t": tenant.id, "c": cycle, "j": json.dumps([{"attendance_entries": [{"participant_id": people["Fio"].id}]}])})
    db.execute(text("INSERT INTO user_role (tenant_id, user_id, role_id) SELECT :t, :u, id FROM tenant_role WHERE tenant_id = :t "
                    "AND id NOT IN (SELECT role_id FROM user_role WHERE user_id = :u) LIMIT 1"), {"t": tenant.id, "u": people["Gil"].id})
    db.flush()
    plan = routes.preview_member_import_undo(batch_id=batch_id, db=db, user=user)
    assert plan["delete_count"] == 1
    assert {item["display_name"]: item["reason"] for item in plan["kept"]} == {"Fio Lang": "linked", "Gil Kurz": "changed"}


def test_erasure_request_forgets_import_values(db):
    from app.services import person_contact_service

    tenant, user = _ready(db)
    carla, *_rest = _seed(db, tenant.id)
    _apply(db, user, "Vorname;Nachname;E-Mail;Telefon;Eintritt\nCarla;Brunner;carla@example.org;079 123 45 67;01.01.2020\n")
    person_contact_service.erase_field(db, tenant_id=tenant.id, user_id=carla.id, field="phone_mobile", actor=user)
    fields = set(db.scalars(select(ImportBatchChange.field).where(ImportBatchChange.user_id == carla.id)))
    assert fields == {"joined_at"}


def test_import_without_effect_keeps_no_batch(db):
    tenant, user = _ready(db)
    _person(db, tenant.id, "Zora Blum", None, first_name="Zora", last_name="Blum")
    result = _apply(db, user, "Vorname;Nachname\nZora;Blum\n")
    assert result["batch_id"] is None and result["unchanged_count"] == 1
    assert routes.list_member_imports(db=db, user=user) == []


def test_short_known_word_alone_is_no_header():
    assert member_import_ai.header_known(["Anna Muster", "via", "Bern"]) is False
    assert member_import_ai.header_known(["Vorname", "Nachname"]) is True
    assert member_import_ai.header_known(["Geburtsdatum", "Lea"]) is True
