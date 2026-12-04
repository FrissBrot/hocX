"""Einrichtung 1.11: API (Plan §3, §9) - Sichtbarkeit nach Rechten, Schritte von Hand setzen,
Pflichtschritte, eigene persönliche Schritte, Modus, Karte und die AVV-Sperre (nur «wizard»)."""
from __future__ import annotations

import asyncio
import dataclasses
import uuid
from datetime import UTC, date, datetime, timedelta
from io import BytesIO

import os

import pytest
from fastapi import HTTPException, UploadFile
from sqlalchemy import select, text

from app.api.routes import participants as participant_routes
from app.api.routes import setup as setup_routes
from app.models import SetupPerson, SetupStepState
from app.schemas.participant import ParticipantBulkInvite
from app.schemas.setup import SetupCardUpdate, SetupModeUpdate, SetupStepUpdate
from app.services import dpa_service
from app.services.admin_tenant_service import AdminTenantService
from app.schemas.admin import AdminTenantCreate
from tests.factories import make_app_user, make_current_user, make_participant, make_tenant


def _account(db, tenant, role="admin"):
    account = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id, role_code=role)
    return account, make_current_user(tenant.id, role=role, user_id=account.id)


def _keys(state) -> list[str]:
    return [step["key"] for step in state["steps"]]


def _step(state, key):
    return next(step for step in state["steps"] if step["key"] == key)


def _code(error: pytest.ExceptionInfo) -> str | None:
    detail = error.value.detail
    return detail.get("code") if isinstance(detail, dict) else None


@pytest.fixture
def no_dpa(db):
    """Die aktuelle AVV-Version ist plattformweit: Reste anderer Tests würden sie verschieben."""
    if os.environ.get("HOCX_TEST_RLS") == "1":
        # dpa_version ist unveränderlich (Trigger); abschalten darf nur die Eigentümerrolle
        pytest.skip("RLS-Testmodus: leert dpa_version (Eigentümerrolle)")
    db.execute(text("DELETE FROM tenant_dpa_acceptance"))
    db.execute(text("ALTER TABLE dpa_version DISABLE TRIGGER trg_dpa_version_immutable"))
    db.execute(text("DELETE FROM dpa_version"))
    db.execute(text("ALTER TABLE dpa_version ENABLE TRIGGER trg_dpa_version_immutable"))
    db.flush()


def _publish_dpa(db):
    row = dpa_service.create_version(
        db, version=f"1.0-{uuid.uuid4().hex[:6]}", valid_from=date(2026, 1, 1), title="AVV", body_markdown="# AVV",
        source_ref=None, admin_id=None,
    )
    dpa_service.publish(db, row, admin_id=None)
    db.flush()
    return row


# ── Lesen ────────────────────────────────────────────────────────────


def test_admin_sees_tenant_and_personal_steps_members_only_their_own(db, no_dpa):
    tenant = make_tenant(db)
    _admin, admin = _account(db, tenant, "admin")
    _reader, reader = _account(db, tenant, "reader")

    admin_state = setup_routes.get_setup(db=db, user=admin)
    reader_state = setup_routes.get_setup(db=db, user=reader)

    assert {"profil", "avv", "members", "security", "notify"} <= set(_keys(admin_state))
    assert "mprofile" not in _keys(admin_state)
    assert _keys(reader_state) == ["security", "mobile", "mprofile", "notify"]
    assert reader_state["can_manage"] is False and admin_state["can_manage"] is True
    summary = setup_routes.get_setup_summary(db=db, user=admin)
    assert summary["progress"] == admin_state["progress"]


def test_bestandsverein_card_mode_without_welcome_and_manual_steps_done(db, no_dpa):
    tenant = make_tenant(db)  # Spaltenstandard «card» wie nach der Migration
    _account_row, writer = _account(db, tenant, "writer")
    _admin, admin = _account(db, tenant, "admin")
    state = setup_routes.get_setup(db=db, user=admin)
    assert state["mode"] == "card" and state["welcome_pending"] is False
    assert _step(state, "roles")["status"] == "done"  # weiteres Login oder Bestandsverein
    writer_state = setup_routes.get_setup(db=db, user=writer)
    assert _step(writer_state, "work")["status"] == "done"
    # Mitglied ohne MFA-Pflicht im Kartenmodus: keine Karte (E9)
    assert writer_state["card"]["visible"] is False


def test_new_account_in_bestandsverein_gets_personal_wizard(db, no_dpa):
    tenant = make_tenant(db)
    tenant.setup_started_at = datetime.now(UTC) - timedelta(days=30)
    db.flush()
    _account_row, writer = _account(db, tenant, "writer")
    state = setup_routes.get_setup(db=db, user=writer)
    assert state["welcome_pending"] is True and _step(state, "work")["status"] == "open"
    assert state["card"]["visible"] is True


def test_new_tenant_from_admin_panel_starts_in_wizard_mode(db, no_dpa):
    created = AdminTenantService().create_tenant(db, AdminTenantCreate(name=f"Neu {uuid.uuid4().hex[:6]}"))
    mode = db.execute(text("SELECT setup_mode FROM tenant WHERE public_id = :id"), {"id": created.id}).scalar_one()
    assert mode == "wizard"


# ── Schritte setzen ──────────────────────────────────────────────────


def test_tenant_step_needs_settings_manage(db, no_dpa):
    tenant = make_tenant(db)
    _writer, writer = _account(db, tenant, "writer")
    with pytest.raises(HTTPException) as error:
        setup_routes.put_setup_step(SetupStepUpdate(status="done"), key="cycle", db=db, user=writer)
    assert error.value.status_code == 403
    assert db.scalar(select(SetupStepState.id).where(SetupStepState.tenant_id == tenant.id)) is None


def test_tenant_step_needs_the_step_permission_too(db, no_dpa):
    tenant = make_tenant(db)
    account = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id)
    only_settings = make_current_user(tenant.id, user_id=account.id, permissions=frozenset({"settings.manage"}))
    with pytest.raises(HTTPException) as error:
        setup_routes.put_setup_step(SetupStepUpdate(status="skipped"), key="members", db=db, user=only_settings)
    assert error.value.status_code == 403
    state = setup_routes.get_setup(db=db, user=only_settings)
    assert _step(state, "members")["permitted"] is False and _step(state, "members")["missing_permissions"] == ["participants.manage"]


def test_mark_not_needed_and_back_to_open_is_audited(db, no_dpa):
    tenant = make_tenant(db)
    tenant.setup_mode = "wizard"
    _admin, admin = _account(db, tenant, "admin")
    step = setup_routes.put_setup_step(SetupStepUpdate(status="not_needed", choice={"reason": "kein_bedarf"}), key="files", db=db, user=admin)
    assert step["status"] == "not_needed" and step["source"] == "manual" and step["choice"] == {"reason": "kein_bedarf"}
    assert step["set_by"] == "Test User"
    again = setup_routes.put_setup_step(SetupStepUpdate(status="done"), key="files", db=db, user=admin)
    assert again["status"] == "done"
    assert db.query(SetupStepState).filter(SetupStepState.tenant_id == tenant.id, SetupStepState.step_key == "files").count() == 1
    reopened = setup_routes.put_setup_step(SetupStepUpdate(status="open"), key="files", db=db, user=admin)
    assert reopened["status"] == "open"
    actions = db.scalars(text("SELECT details_json FROM audit_log WHERE tenant_id = :t AND action = 'setup.step_status_changed' ORDER BY id"), {"t": tenant.id}).all()
    assert [(row["before"], row["after"]) for row in actions] == [("open", "not_needed"), ("not_needed", "done"), ("done", "open")]


def test_avv_and_required_steps_reject_not_needed(db, no_dpa):
    tenant = make_tenant(db)
    tenant.require_mfa = True
    _admin, admin = _account(db, tenant, "admin")
    for status in ("not_needed", "done", "skipped"):
        with pytest.raises(HTTPException) as error:
            setup_routes.put_setup_step(SetupStepUpdate(status=status), key="avv", db=db, user=admin)
        assert error.value.status_code == 422 and _code(error) == "derived_only"
    _reader, reader = _account(db, tenant, "reader")
    for status, code in (("not_needed", "not_needed_not_allowed"), ("skipped", "skip_not_allowed")):
        with pytest.raises(HTTPException) as error:
            setup_routes.put_setup_step(SetupStepUpdate(status=status), key="security", db=db, user=reader)
        assert error.value.status_code == 422 and _code(error) == code


def test_personal_steps_belong_to_the_own_account_only(db, no_dpa):
    tenant = make_tenant(db)
    tenant.setup_mode = "wizard"  # im Kartenmodus gälten manuelle Schritte als erledigt
    _anna, anna = _account(db, tenant, "reader")
    _ben, ben = _account(db, tenant, "reader")
    setup_routes.put_setup_step(SetupStepUpdate(status="done"), key="mprofile", db=db, user=anna)
    assert _step(setup_routes.get_setup(db=db, user=anna), "mprofile")["status"] == "done"
    assert _step(setup_routes.get_setup(db=db, user=ben), "mprofile")["status"] == "open"
    # Schritt, der für das Konto nicht gilt, und unbekannter Schritt: wie unbekannt
    for key in ("work", "gibtsnicht"):
        with pytest.raises(HTTPException) as error:
            setup_routes.put_setup_step(SetupStepUpdate(status="done"), key=key, db=db, user=anna)
        assert error.value.status_code == 404


def test_states_of_another_tenant_are_invisible(db, no_dpa):
    tenant = make_tenant(db)
    other = make_tenant(db)
    _admin, admin = _account(db, tenant, "admin")
    _other_admin, other_admin = _account(db, other, "admin")
    setup_routes.put_setup_step(SetupStepUpdate(status="not_needed"), key="photos", db=db, user=other_admin)
    assert _step(setup_routes.get_setup(db=db, user=admin), "photos")["status"] == "open"


def test_locked_feature_step_cannot_be_set(db, no_dpa):
    tenant = make_tenant(db)
    account = make_app_user(db, f"{uuid.uuid4().hex[:12]}@example.com", tenant_id=tenant.id, role_code="admin")
    admin = make_current_user(tenant.id, role="admin", user_id=account.id, features=frozenset())
    assert _step(setup_routes.get_setup(db=db, user=admin), "finance")["feature_state"] == "locked"
    with pytest.raises(HTTPException) as error:
        setup_routes.put_setup_step(SetupStepUpdate(status="done"), key="finance", db=db, user=admin)
    assert error.value.status_code == 403


# ── Konto: Willkommen, Abschluss, Karte, Modus ───────────────────────


def test_welcome_finish_and_card(db, no_dpa):
    tenant = make_tenant(db)
    tenant.setup_mode = "wizard"
    _admin, admin = _account(db, tenant, "admin")
    assert setup_routes.get_setup(db=db, user=admin)["welcome_pending"] is True
    setup_routes.post_setup_welcome_seen(db=db, user=admin)
    state = setup_routes.get_setup(db=db, user=admin)
    assert state["welcome_pending"] is False and state["card"]["visible"] is True
    setup_routes.post_setup_finish(db=db, user=admin)
    assert setup_routes.get_setup(db=db, user=admin)["wizard_finished"] is True

    setup_routes.post_setup_card(SetupCardUpdate(hidden=True), db=db, user=admin)
    card = setup_routes.get_setup(db=db, user=admin)["card"]
    assert card == {"visible": False, "hidden": True, "reminder_due": False}
    # Nach 14 Tagen einmal erinnern
    db.query(SetupPerson).filter(SetupPerson.user_id == admin.user_id).update({"card_hidden_at": datetime.now(UTC) - timedelta(days=15)})
    assert setup_routes.get_setup(db=db, user=admin)["card"]["reminder_due"] is True
    setup_routes.post_setup_card(SetupCardUpdate(hidden=True, reminder_shown=True), db=db, user=admin)
    assert setup_routes.get_setup(db=db, user=admin)["card"]["reminder_due"] is False


def test_mode_needs_settings_manage_and_off_hides_everything(db, no_dpa):
    tenant = make_tenant(db)
    tenant.setup_mode = "wizard"
    _admin, admin = _account(db, tenant, "admin")
    _writer, writer = _account(db, tenant, "writer")
    with pytest.raises(HTTPException) as error:
        setup_routes.put_setup_mode(SetupModeUpdate(mode="off"), db=db, user=writer)
    assert error.value.status_code == 403
    assert setup_routes.put_setup_mode(SetupModeUpdate(mode="off"), db=db, user=admin).mode == "off"
    state = setup_routes.get_setup(db=db, user=admin)
    assert state["card"]["visible"] is False and state["welcome_pending"] is False
    assert db.scalar(text("SELECT count(*) FROM audit_log WHERE tenant_id = :t AND action = 'setup.mode_changed'"), {"t": tenant.id}) == 1


def test_team_view_needs_settings_and_access_manage(db, no_dpa):
    tenant = make_tenant(db)
    _admin, admin = _account(db, tenant, "admin")
    _writer, writer = _account(db, tenant, "writer")
    with pytest.raises(HTTPException) as error:
        setup_routes.get_setup_team(db=db, user=writer)
    assert error.value.status_code == 403
    team = setup_routes.get_setup_team(db=db, user=admin)
    rows = {row["display_name"]: row for row in team["people"]}
    assert all(row["invite"] == "accepted" and row["mfa"] is False and row["calendar"] is False for row in rows.values())
    assert any(row["is_self"] for row in team["people"])


# ── AVV-Sperre (Entscheid E2) ────────────────────────────────────────


def _csv_upload() -> UploadFile:
    return UploadFile(filename="m.csv", file=BytesIO(b"Vorname;Nachname\nAnna;Muster\n"))


def test_dpa_block_applies_to_import_and_invites_only_in_wizard_mode(db, no_dpa, monkeypatch):
    from app.services import tabular_import

    # prepare_import committet (Pool-Verbindung frei); im Test schlösse das den äusseren Savepoint
    monkeypatch.setattr(tabular_import, "prepare_import", lambda db, user: None)
    tenant = make_tenant(db)
    tenant.setup_mode = "wizard"
    _admin, admin = _account(db, tenant, "admin")
    person = make_participant(db, tenant.id, "Anna")
    current = _publish_dpa(db)

    calls = (
        lambda: asyncio.run(participant_routes._import_participants_csv_impl(file=_csv_upload(), db=db, user=admin)),
        lambda: participant_routes.invite_participant(person.public_id, db=db, user=admin),
        lambda: participant_routes.bulk_invite_participants(ParticipantBulkInvite(participant_ids=[person.public_id]), db=db, user=admin),
    )
    for call in calls:
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 409 and _code(error) == "dpa_required"
    state = setup_routes.get_setup(db=db, user=admin)
    assert _step(state, "members")["blocked"] is True

    # Bestandsverein (Kartenmodus): keine harte Sperre
    tenant.setup_mode = "card"
    db.flush()
    result = asyncio.run(participant_routes._import_participants_csv_impl(file=_csv_upload(), db=db, user=admin))
    assert len(result.imported) == 1

    # Nach der Annahme auch im Assistenten frei
    tenant.setup_mode = "wizard"
    dpa_service.accept(db, tenant_id=tenant.id, version_public_id=current.public_id, user_id=admin.user_id, role="Präsident")
    db.flush()
    asyncio.run(participant_routes._import_participants_csv_impl(file=_csv_upload(), db=db, user=admin))
    assert _step(setup_routes.get_setup(db=db, user=admin), "avv")["status"] == "done"
    assert _step(setup_routes.get_setup(db=db, user=admin), "members")["blocked"] is False


def test_without_published_dpa_nothing_is_blocked(db, no_dpa):
    from app.services.setup import service as setup_service

    tenant = make_tenant(db)
    tenant.setup_mode = "wizard"
    db.flush()
    assert setup_service.dpa_block_active(db, tenant.id) is False


def test_tenant_rls_isolates_setup_tables(db, no_dpa):
    from app.services.setup import service as setup_service  # noqa: F401 - Modelle registriert
    from tests.test_tenant_rls import as_app

    tenant = make_tenant(db)
    other = make_tenant(db)
    _admin, admin = _account(db, tenant, "admin")
    _other_admin, other_admin = _account(db, other, "admin")
    setup_routes.put_setup_step(SetupStepUpdate(status="skipped"), key="files", db=db, user=other_admin)
    setup_routes.post_setup_welcome_seen(db=db, user=other_admin)
    with as_app(db, tenant.id):
        assert db.scalars(select(SetupStepState.id)).all() == []
        assert db.scalars(select(SetupPerson.user_id)).all() == []
        with pytest.raises(Exception):
            with db.begin_nested():
                db.add(SetupStepState(tenant_id=other.id, step_key="files", status="done"))
                db.flush()
    del admin


def test_wizard_mode_cannot_be_left_before_the_dpa_is_accepted(db, no_dpa):
    tenant = make_tenant(db)
    tenant.setup_mode = "wizard"
    _admin, admin = _account(db, tenant, "admin")
    current = _publish_dpa(db)
    for mode in ("card", "off"):
        with pytest.raises(HTTPException) as error:
            setup_routes.put_setup_mode(SetupModeUpdate(mode=mode), db=db, user=admin)
        assert error.value.status_code == 409 and _code(error) == "dpa_required"
    dpa_service.accept(db, tenant_id=tenant.id, version_public_id=current.public_id, user_id=admin.user_id, role="Präsident")
    db.flush()
    assert setup_routes.put_setup_mode(SetupModeUpdate(mode="card"), db=db, user=admin).mode == "card"


def test_desktop_link_goes_to_the_own_address_only_and_checks_the_step(db, no_dpa):
    from app.models import Notification
    from app.schemas.setup import SetupDesktopLinkRequest

    tenant = make_tenant(db)
    _admin, admin = _account(db, tenant, "admin")
    with pytest.raises(HTTPException) as unknown:
        setup_routes.post_setup_desktop_link(SetupDesktopLinkRequest(step="gibtsnicht"), db=db, user=admin)
    assert unknown.value.status_code == 422
    setup_routes.post_setup_desktop_link(SetupDesktopLinkRequest(step="members"), db=db, user=admin)
    rows = db.scalars(select(Notification).where(Notification.kind == "setup.desktop_link", Notification.tenant_id == tenant.id)).all()
    assert [(row.recipient_id, row.payload) for row in rows] == [(admin.user_id, {"step": "members"})]
    person = db.scalar(select(SetupPerson).where(SetupPerson.user_id == admin.user_id))
    assert person is not None and person.desktop_link_sent_at is not None


def test_desktop_link_mail_has_no_token(db, no_dpa):
    from app.notifications.render import render

    rendered = render(
        lang="de", group="setup.desktop_link", items=[{"step": "members"}], recipient_name="Anna", tenant_name="Pfadi Test",
        base_url="https://hocx.example", can_login=True,
    )
    assert "https://hocx.example/setup?step=members" in rendered.text
    assert "token" not in rendered.text.lower()


def test_dpa_block_also_covers_logins_via_users_and_the_import_preview(db, no_dpa, monkeypatch):
    """Security-Review 1.11: Logins über Benutzer/Personen und die Import-Vorschau sind im
    Assistenten-Modus ebenfalls erst nach angenommenem AVV möglich."""
    from app.schemas.user import UserCreate, UserUpdate
    from app.services import tabular_import
    from app.services.user_service import UserService

    monkeypatch.setattr(tabular_import, "prepare_import", lambda db, user: None)
    tenant = make_tenant(db)
    tenant.setup_mode = "wizard"
    _admin, admin = _account(db, tenant, "admin")
    person = make_participant(db, tenant.id, "Berta")
    _publish_dpa(db)
    calls = (
        lambda: UserService().create_user(
            db, UserCreate(display_name="Neu", email=f"{uuid.uuid4().hex[:10]}@example.com", password=uuid.uuid4().hex + "Aa1!", login_enabled=True), admin
        ),
        lambda: UserService().update_user(db, person.id, UserUpdate(email=f"{uuid.uuid4().hex[:10]}@example.com", login_enabled=True), admin),
        lambda: asyncio.run(participant_routes._preview_participant_import_impl(file=_csv_upload(), column_map="", db=db, user=admin)),
    )
    for call in calls:
        with pytest.raises(HTTPException) as error:
            call()
        assert error.value.status_code == 409 and _code(error) == "dpa_required"
    # Ohne Login bleibt das Anlegen frei
    assert UserService().create_user(db, UserCreate(display_name="Ohne Login"), admin) is not None


def test_dpa_block_covers_word_import_and_member_connections(db, no_dpa):
    """Fachentscheid 2.12.: Word-Import und hitobito verarbeiten Personendaten - im Modus wizard
    erst nach angenommenem AVV. Andere Anbieter (eCamp, Feiertage) bleiben frei."""
    from app.api.routes import external_sources, word_import
    from app.schemas.word_import import WordImportDocumentReanalyzeRequest

    tenant = make_tenant(db)
    tenant.setup_mode = "wizard"
    _admin, admin = _account(db, tenant, "admin")
    _publish_dpa(db)
    with pytest.raises(HTTPException) as error:
        word_import.reanalyze_word_import_document(uuid.uuid4(), WordImportDocumentReanalyzeRequest(), db=db, user=admin)
    assert error.value.status_code == 409 and _code(error) == "dpa_required"
    with pytest.raises(HTTPException) as error:
        external_sources._ensure_dpa_for_people(db, tenant.id, "hitobito")
    assert _code(error) == "dpa_required"
    external_sources._ensure_dpa_for_people(db, tenant.id, "ecamp3")  # keine Sperre
    tenant.setup_mode = "card"
    db.flush()
    external_sources._ensure_dpa_for_people(db, tenant.id, "hitobito")  # Bestandsverein: frei
