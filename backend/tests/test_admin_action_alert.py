"""Admin-Alarm bei sensiblen Plattform-Aktionen (1.12.1, app/auth_security/admin_action_alert.py).

Geprüft: andere aktive Owner bekommen die Mail, der Akteur, Support-Konten und inaktive Owner nicht;
ntfy mit Priorität kritisch; Mail und ntfy fallen unabhängig voneinander aus; jede Aktion der festen
Liste ist an ihrer Route bzw. ihrem CLI-Befehl angeschlossen und löst genau einen Alarm aus; keine
Adressen betroffener Konten im Text; Versandfehler landen im Fehlerprotokoll."""
from __future__ import annotations

import json
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.routes import admin as admin_routes
from app.api.routes import admin_approvals, admin_auth_security, admin_backups, admin_claude_access
from app.auth_security import admin_action_alert
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.admin_step_up import PURPOSES, require_step_up, step_up_proof
from app.core.db import get_db
from app.models import BackupSet, PlatformAdmin, UserMfaFactor
from app.notifications import email_transport
from app.services import backup_admin_service, ntfy_client
from app.services.notification_settings_service import NotificationSettingsService
from tests.factories import make_app_user, make_tenant

ALARM_SUBJECT = "Sicherheitsalarm"
RP_ID = "admin.alarm.example"
ORIGIN = f"https://{RP_ID}"
# Echte Zustellung (conftest schaltet sie für alle anderen Tests ab)
_REAL_DELIVER = admin_action_alert.deliver
_REAL_ALERT = admin_action_alert.alert
# tenant_deleted: seit 1.13 sofort nur über die Server-Konsole (delete-tenant --immediately) bzw. den Job
# backup_targets_changed: erkennt der backup-worker beim Start (Server-Konfiguration), kein Akteur im Adminportal
CLI_ACTIONS = {"admin_mfa_reset", "admin_passkey_setup_allowed", "tenant_deleted", "backup_targets_changed"}
EXPORT_PASSWORD = f"Export-{secrets.token_urlsafe(12)}"
# Fest statt zufällig: ein Zufallspasswort trifft sonst gelegentlich die Passwortregel (Wortteil, Folge,
# Wiederholung) und das Admin-Konto-Update antwortet 400 «password_weak».
STRONG_PASSWORD = "Rt7#kP2!vNx9@Lw4$Qm8"


def _admin(db, role: str = "owner", *, active: bool = True, name: str | None = None) -> CurrentAdmin:
    admin = PlatformAdmin(email=f"aa-{uuid.uuid4().hex[:8]}@example.com", password_hash="x",
                          display_name=name or f"Admin {uuid.uuid4().hex[:4]}", role=role, is_active=active)
    db.add(admin)
    db.flush()
    return CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name=admin.display_name, role=role)


class _Proof:
    def verify(self, db, admin_id):  # Passkey-Prüfung testen test_admin_backups/test_admin_step_up
        return None


def _client(db, actor: CurrentAdmin) -> TestClient:
    app = FastAPI()
    for module in (admin_routes, admin_auth_security, admin_backups, admin_claude_access, admin_approvals):
        app.include_router(module.router, prefix="/api/admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: actor
    for purpose in PURPOSES:
        app.dependency_overrides[require_step_up(purpose)] = lambda: actor
    app.dependency_overrides[step_up_proof("backup-restore")] = lambda: _Proof()
    return TestClient(app)


@pytest.fixture
def channels(db, monkeypatch):
    """Mail und ntfy eingerichtet; Versand abgefangen, Zustellung inline statt im Thread."""
    monkeypatch.setenv("BACKUP_ENABLED", "true")
    monkeypatch.setattr(admin_backups, "enforce_rate_limit", lambda *args, **kwargs: None)
    monkeypatch.setattr(admin_routes, "enforce_rate_limit", lambda *args, **kwargs: None)
    monkeypatch.setattr(admin_auth_security, "enforce_rate_limit", lambda *args, **kwargs: None)
    from app.services import admin_mfa_service as mfa_module

    monkeypatch.setattr(mfa_module, "enforce_rate_limit", lambda *args, **kwargs: None)
    monkeypatch.setattr(mfa_module.settings, "traefik_admin_domain", RP_ID)
    row = NotificationSettingsService().get_row(db)
    row.email_enabled = True
    row.smtp_host = "smtp.example.com"
    row.email_from_address = "noreply@example.com"
    row.email_link_base_url = "https://app.example.com"
    row.admin_url = "https://admin.example.com"
    row.ntfy_enabled = True
    row.ntfy_server_url = "https://ntfy.example.com"
    row.ntfy_topic = "hocx-alarm"
    db.flush()
    state = {"mails": [], "ntfy": [], "notices": []}
    email_transport.override_transport(lambda config, email: state["mails"].append(email))
    monkeypatch.setattr(ntfy_client, "send", lambda **kwargs: state["ntfy"].append(kwargs))
    # deliver() speichert den Versandstatus in einer eigenen Session (wie im Betrieb, nach der Antwort).
    # Ist die Einstellungszeile schon committet (frische Datenbank, andere Datei lief davor), hält die
    # offene Test-Transaktion sie gesperrt und der UPDATE wartet endlos. Der Status hat eigene Tests.
    from app.notifications import delivery_status

    monkeypatch.setattr(delivery_status, "record_success", lambda _db: None)
    monkeypatch.setattr(delivery_status, "record_failure", lambda _db, _exc, **kwargs: None)

    monkeypatch.setattr(admin_action_alert, "alert", _REAL_ALERT)
    original = _REAL_DELIVER

    def deliver(notice):
        state["notices"].append(notice)
        original(notice)

    # Zustellung inline statt im Thread; auch der synchrone Weg (admin_cli) wird gezählt
    monkeypatch.setattr(admin_action_alert, "deliver", deliver)
    monkeypatch.setattr(admin_action_alert, "_dispatch", lambda notice: admin_action_alert.deliver(notice))
    yield state
    email_transport.override_transport(None)


def _alarms(state) -> list:
    return [mail for mail in state["mails"] if mail.subject.startswith(ALARM_SUBJECT)]


def _to(state, admin: CurrentAdmin) -> list:
    return [mail for mail in _alarms(state) if mail.to == admin.email]


# ── Empfänger und Kanäle ─────────────────────────────────────────────────────────────────


def test_other_owners_get_mail_not_actor_support_or_inactive(db, channels):
    actor, other, third = _admin(db, name="Anna Aktiv"), _admin(db), _admin(db)
    support, inactive = _admin(db, "support"), _admin(db, active=False)
    tenant = make_tenant(db, "Alarm Organisation")
    client = _client(db, actor)
    assert client.delete(f"/api/admin/tenants/{tenant.public_id}").status_code == 200
    assert len(_to(channels, other)) == len(_to(channels, third)) == 1
    assert _to(channels, actor) == _to(channels, support) == _to(channels, inactive) == []
    mail = _to(channels, other)[0]
    assert "Organisation zur Löschung vorgemerkt" in mail.subject and "Anna Aktiv" in mail.subject
    assert "Alarm Organisation" in mail.text and str(tenant.public_id) in mail.text
    assert "Endgültige Löschung frühestens" in mail.text
    url = f"https://admin.example.com/admin/tenants/{tenant.public_id}"
    assert url in mail.text
    [push] = channels["ntfy"]
    assert push["message"].priority == admin_action_alert.NTFY_PRIORITY == 4
    assert push["topic"] == "hocx-alarm" and push["message"].click == url
    assert "Alarm Organisation" in push["message"].message


def test_export_with_credentials_is_marked_and_no_addresses_of_accounts(db, channels, monkeypatch, tmp_path):
    actor, other = _admin(db), _admin(db)
    tenant = make_tenant(db, "Export Organisation")
    user = make_app_user(db, f"betroffen-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id)

    def fake_export(db_, tenant_id, scope, *, include_credentials):
        path = tmp_path / f"export-{uuid.uuid4().hex}.zip"
        path.write_bytes(b"PK")
        return path, "export.zip"

    monkeypatch.setattr(admin_routes.export_service, "export", fake_export)
    client = _client(db, actor)
    response = client.post(f"/api/admin/tenants/{tenant.public_id}/export", json={"scope": "full", "include_credentials": True, "password": EXPORT_PASSWORD})
    assert response.status_code == 200, response.text
    [mail] = _to(channels, other)
    assert "Passwort-Hashes" in mail.subject and "Passwort-Hashes aller Konten" in mail.text
    assert f"/admin/tenants/{tenant.public_id}/activity" in mail.text
    # Passwort-Reset eines Kontos: Adresse des Kontos nie im Alarm
    assert client.post(f"/api/admin/users/{user.public_id}/password-reset").status_code == 200
    for message in _to(channels, other):
        assert user.email not in message.text and user.email not in message.html and user.email not in message.subject
    for push in channels["ntfy"]:
        assert user.email not in push["message"].message


def test_mail_failure_still_sends_ntfy_and_logs_error(db, channels, monkeypatch):
    actor, _other = _admin(db), _admin(db)

    def broken(config, email):
        raise email_transport.EmailError("SMTP weg")

    email_transport.override_transport(broken)
    from app.notifications import delivery_status

    failures: list = []
    monkeypatch.setattr(delivery_status, "record_failure", lambda db_, exc, **kwargs: failures.append(kwargs["kind"]))
    errors: list = []
    monkeypatch.setattr(admin_action_alert, "_record", lambda exc, actor_admin_id: errors.append(exc))
    assert _client(db, actor).post("/api/admin/notifications/status-token").status_code == 200
    assert len(channels["ntfy"]) == 1
    assert errors and all(isinstance(exc, admin_action_alert.AdminAlarmDeliveryError) for exc in errors)
    assert failures and set(failures) == {"admin_action_alert"}


def test_ntfy_failure_still_sends_mail_and_logs_error(db, channels, monkeypatch):
    actor, other = _admin(db), _admin(db)

    def broken(**kwargs):
        raise ntfy_client.NtfyError("ntfy weg")

    monkeypatch.setattr(ntfy_client, "send", broken)
    errors: list = []
    monkeypatch.setattr(admin_action_alert, "_record", lambda exc, actor_admin_id: errors.append(exc))
    assert _client(db, actor).post("/api/admin/notifications/status-token").status_code == 200
    assert len(_to(channels, other)) == 1
    assert [str(exc) for exc in errors] == ["Admin-Alarm security_settings_changed per ntfy: ntfy weg"]


def test_without_mail_only_ntfy_and_without_ntfy_only_mail(db, channels):
    actor, other = _admin(db), _admin(db)
    row = NotificationSettingsService().get_row(db)
    row.email_enabled = False
    db.flush()
    assert admin_action_alert.alert(db, "restore_full", actor=actor) is True
    assert _alarms(channels) == [] and len(channels["ntfy"]) == 1
    row.email_enabled = True
    row.ntfy_enabled = False
    db.flush()
    assert admin_action_alert.alert(db, "restore_full", actor=actor) is True
    assert len(_to(channels, other)) == 1 and len(channels["ntfy"]) == 1


def test_no_channel_records_error_and_preparation_errors_never_break_the_action(db, channels, monkeypatch):
    actor = _admin(db)
    row = NotificationSettingsService().get_row(db)
    row.email_enabled = False
    row.ntfy_enabled = False
    db.flush()
    errors: list = []
    monkeypatch.setattr(admin_action_alert, "_record", lambda exc, actor_admin_id: errors.append(exc))
    assert admin_action_alert.alert(db, "restore_full", actor=actor) is False
    assert len(errors) == 1 and "weder Mail noch ntfy" in str(errors[0])

    def boom(*args, **kwargs):
        raise RuntimeError("Vorbereitung kaputt")

    monkeypatch.setattr(admin_action_alert, "prepare", boom)
    monkeypatch.setattr(db, "rollback", lambda: None)  # Test-Transaktion nicht verlassen
    assert admin_action_alert.alert(db, "restore_full", actor=actor) is False
    assert str(errors[-1]) == "Vorbereitung kaputt"


def test_switching_ntfy_off_still_alarms_on_the_old_channel(db, channels):
    actor, _other = _admin(db), _admin(db)
    response = _client(db, actor).put("/api/admin/notifications", json={"ntfy_enabled": False, "admin_url": "https://admin.example.com"})
    assert response.status_code == 200, response.text
    [push] = channels["ntfy"]
    assert push["server_url"] == "https://ntfy.example.com" and "Alarmkanal (ntfy)" in push["message"].message


def test_unknown_action_is_rejected_by_prepare(db):
    with pytest.raises(ValueError):
        admin_action_alert.prepare(db, "irgendwas", actor_admin_id=None, actor_name="x")


def test_mail_texts_exist_in_every_locale():
    from app.core.locale_config_generated import SUPPORTED_LOCALES
    from app.documents.strings import strings_for

    for lang in SUPPORTED_LOCALES:
        strings = strings_for(lang)
        for action in admin_action_alert.ACTIONS:
            assert f"email.adminActionAlert.actions.{action}" in strings, (lang, action)
        for area in admin_action_alert.AREAS:
            assert f"email.adminActionAlert.areas.{area}" in strings, (lang, area)
        for key in ("subject", "intro", "cliActor", "hint", "action", "mandatory", "actions.tenant_exported_credentials"):
            assert f"email.adminActionAlert.{key}" in strings, (lang, key)


# ── Jede Aktion an ihrer Stelle: genau ein Alarm ─────────────────────────────────────────


def _backup_set(db) -> BackupSet:
    from app.backup.restore_core import schema_compatibility

    row = BackupSet(id=uuid.uuid4(), archive_name=f"hocx-rp-20261015T000000Z-{uuid.uuid4().hex}", state="completed",
                    snapshot_at=datetime.now(UTC) - timedelta(hours=1), alembic_revision=schema_compatibility(None)["head"],
                    object_count=3, object_bytes=300, db_dump_bytes=1000,
                    tenants=[{"id": 5, "public_id": str(uuid.uuid4()), "name": "Gesicherte Organisation", "users": 2, "objects": 3, "bytes": 300}])
    db.add(row)
    db.flush()
    return row


def _restore(db, client, kind: str):
    backup_set = _backup_set(db)
    body = {"target_id": 1, "backup_set_id": str(backup_set.id), "kind": kind, "confirmation": backup_admin_service.confirmation_phrase(kind, backup_set),
            "idempotency_key": f"aa-{uuid.uuid4().hex[:8]}"}
    if kind == "tenant_copy":
        body.update(source_tenant_id=5, new_name="Gesicherte Organisation (Kopie)")
    else:
        body.update(skip_rescue_backup=True, skip_rescue_reason="Test")
    return client.post("/api/admin/restores", json=body)


def _cli(db, monkeypatch, *argv):
    from app import admin_cli

    def same():
        yield db

    from contextlib import contextmanager

    monkeypatch.setattr(admin_cli, "SessionLocal", contextmanager(same))
    monkeypatch.setattr(admin_cli, "clear_admin_lockouts", lambda _admin: 0)
    return admin_cli.main(list(argv))


def _target(db, role: str = "support", *, active: bool = True) -> PlatformAdmin:
    admin = PlatformAdmin(email=f"ziel-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name="Ziel Admin", role=role, is_active=active)
    db.add(admin)
    db.flush()
    return admin


def _trigger(action: str, db, client, monkeypatch, tmp_path, actor: CurrentAdmin) -> int:
    """Löst die Aktion über ihre Route (bzw. ihren CLI-Befehl) aus; gibt den Statuscode zurück."""
    if action == "tenant_deleted":
        tenant = make_tenant(db, f"Weg Organisation {uuid.uuid4().hex[:6]}")
        return 200 if _cli(db, monkeypatch, "delete-tenant", "--tenant", str(tenant.public_id), "--confirm-name", tenant.name,
                           "--immediately") == 0 else 500
    if action == "tenant_deletion_scheduled":
        return client.delete(f"/api/admin/tenants/{make_tenant(db, 'Vormerk Organisation').public_id}").status_code
    if action == "tenant_deletion_cancelled":
        from app.services import tenant_deletion_service

        tenant = make_tenant(db, "Abbruch Organisation")
        tenant_deletion_service.schedule(db, tenant.id, admin_id=actor.admin_id)
        return client.post(f"/api/admin/tenants/{tenant.public_id}/deletion/cancel").status_code
    if action == "tenant_data_cleanup":
        tenant = make_tenant(db, "Aufräum Organisation")
        return client.post(f"/api/admin/tenants/{tenant.public_id}/cleanup", json={"categories": ["todos"], "confirm_name": tenant.name}).status_code
    if action == "tenant_exported":
        def fake_export(db_, tenant_id, scope, *, include_credentials):
            path = tmp_path / f"export-{uuid.uuid4().hex}.zip"
            path.write_bytes(b"PK")
            return path, "export.zip"

        monkeypatch.setattr(admin_routes.export_service, "export", fake_export)
        return client.post(f"/api/admin/tenants/{make_tenant(db, 'Export Org').public_id}/export", json={"scope": "structure", "password": EXPORT_PASSWORD}).status_code
    if action == "tenant_cloned":
        return client.post(f"/api/admin/tenants/{make_tenant(db, 'Klon Quelle').public_id}/clone",
                           json={"new_name": f"Klon {uuid.uuid4().hex[:6]}", "mode": "structure"}).status_code
    if action == "restore_full":
        return _restore(db, client, "full").status_code
    if action == "restore_tenant":
        return _restore(db, client, "tenant_copy").status_code
    if action == "admin_created":
        return client.post("/api/admin/admins", json={"email": f"neu-{uuid.uuid4().hex[:6]}@example.com", "display_name": "Neu",
                                                      "password": STRONG_PASSWORD}).status_code
    if action == "admin_role_changed":
        return client.patch(f"/api/admin/admins/{_target(db).public_id}", json={"role": "owner"}).status_code
    if action == "admin_status_changed":
        return client.patch(f"/api/admin/admins/{_target(db, active=False).public_id}", json={"is_active": True}).status_code
    if action == "admin_password_reset":
        return client.patch(f"/api/admin/admins/{_target(db).public_id}", json={"password": STRONG_PASSWORD}).status_code
    if action == "admin_mfa_reset":
        return 200 if _cli(db, monkeypatch, "reset-passkeys", "--email", _target(db).email) == 0 else 500
    if action == "admin_passkey_setup_allowed":
        return 200 if _cli(db, monkeypatch, "allow-passkey-setup", "--email", _target(db).email) == 0 else 500
    if action == "user_password_reset":
        tenant = make_tenant(db, "Reset Organisation")
        user = make_app_user(db, f"reset-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id)
        return client.post(f"/api/admin/users/{user.public_id}/password-reset").status_code
    if action == "user_mfa_reset":
        tenant = make_tenant(db, "MFA Organisation")
        user = make_app_user(db, f"mfa-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id)
        factor = UserMfaFactor(user_id=user.id, factor_type="totp", label="t", secret_encrypted="x", totp_last_counter=0)
        db.add(factor)
        db.flush()
        return client.delete(f"/api/admin/users/{user.public_id}/mfa/factors/{factor.public_id}").status_code
    if action == "security_settings_changed":
        return client.put("/api/admin/claude-access", json={"enabled": True}).status_code
    if action == "user_access_changed":
        tenant = make_tenant(db, "Zugang Organisation")
        user = make_app_user(db, f"zugang-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id)
        return client.put(f"/api/admin/tenants/{tenant.public_id}/users/{user.public_id}", json={"role_code": "admin"}).status_code
    if action == "admin_passkey_added":
        from app.services.admin_mfa_service import AdminMfaService
        from tests.soft_passkey import SoftPasskey

        start = AdminMfaService().start_self_passkey_registration(db, actor, request_host=None, request_origin=ORIGIN)
        return client.post("/api/admin/mfa/passkeys/complete", json={
            "flow_token": start.flow_token, "label": None, "credential": SoftPasskey().create(start.public_key, origin=ORIGIN)}).status_code
    if action == "admin_passkey_removed":
        factors = [db.scalar(text(
            "INSERT INTO user_mfa_factor (platform_admin_id, factor_type, label, webauthn_credential_id) VALUES (:a, 'webauthn', NULL, :cred) RETURNING public_id"),
            {"a": actor.admin_id, "cred": f"cred-{uuid.uuid4().hex}"}) for _ in range(2)]
        return client.delete(f"/api/admin/mfa/factors/{factors[0]}").status_code
    if action == "admin_sessions_ended":
        from app.auth_security import incidents
        from app.auth_security.threats import Threat

        target = _target(db, role="owner")
        incidents.correlate(db, [Threat("admin_new_device", str(target.id), "warning", "T", "M", datetime.now(UTC))])
        incident_id = db.scalar(text("SELECT id FROM security_incident WHERE 'admin_new_device' = ANY(rules) ORDER BY id DESC LIMIT 1"))
        return client.post(f"/api/admin/auth-security/incidents/{incident_id}/end-admin-sessions", json={}).status_code
    if action == "security_events_exported":
        today = datetime.now(UTC).date().isoformat()
        return client.post("/api/admin/auth-security/export", json={"kind": "audit_log", "date_from": today, "date_to": today,
                                                                    "password": EXPORT_PASSWORD}).status_code
    if action == "tenant_import_authorized":
        return client.post("/api/admin/tenants/import/authorize", json={"new_name": "Import Organisation",
                                                                         "file_sha256": "0" * 64, "file_size": 2}).status_code
    if action == "recovery_kit_script":
        return client.post("/api/admin/backups/recovery-kit/script").status_code
    if action == "backup_targets_changed":
        from dataclasses import replace

        from app.models import BackupTarget
        from app.workers import backup_worker
        from tests.backup_support import local_config

        from app.notifications import delivery_status

        # Der Worker versendet synchron; der Versandstatus liefe in einer eigenen Session gegen die
        # noch offene Test-Transaktion (Sperre auf den Benachrichtigungs-Einstellungen).
        monkeypatch.setattr(delivery_status, "record_success", lambda _db: None)
        db.execute(BackupTarget.__table__.delete().where(BackupTarget.id != 1))
        config = replace(local_config(tmp_path, repository_url_override=str(tmp_path / "repo-alarm")), target_id=3, name="Alarm-Ziel")
        changes = backup_worker.sync_targets(db, [config], {})
        assert changes == [{"target_id": 3, "name": "Alarm-Ziel", "change": "added"}]
        return 200 if backup_worker.alert_target_changes(db, changes) else 500
    if action == "approval_requested":
        from fastapi import HTTPException

        from app.services import admin_approval_service

        try:
            admin_approval_service.enforce(db, admin_id=actor.admin_id, route_key="POST /api/admin/restores",
                                           binding=f"POST /api/admin/restores {uuid.uuid4().hex}", body=b"{}")
        except HTTPException as exc:
            return 200 if exc.status_code == 409 else exc.status_code
        return 500
    if action in ("approval_approved", "approval_rejected"):
        from app.models import PlatformAdminApproval
        from app.services import admin_approval_service

        requester = _target(db, role="owner")
        row = PlatformAdminApproval(code=admin_approval_service.new_code(), group_code="backup_restore", route_key="POST /api/admin/restores",
                                    binding="POST /api/admin/restores x", requested_by_admin_id=requester.id,
                                    expires_at=datetime.now(UTC) + timedelta(hours=1))
        db.add(row)
        db.flush()
        verb = "approve" if action == "approval_approved" else "reject"
        return client.post(f"/api/admin/approvals/{row.public_id}/{verb}", json={}).status_code
    raise AssertionError(f"Keine Auslösung für {action}")


@pytest.mark.parametrize("action", sorted(admin_action_alert.ACTIONS))
def test_each_action_triggers_exactly_one_alarm_at_its_route(action, db, channels, monkeypatch, tmp_path):
    actor, other = _admin(db), _admin(db)
    status = _trigger(action, db, _client(db, actor), monkeypatch, tmp_path, actor)
    assert status < 300, (action, status)
    assert [notice.action for notice in channels["notices"]] == [action]
    mails = _to(channels, other)
    assert len(mails) == 1 and admin_action_alert.action_label("de", action) in mails[0].subject
    # Über die Server-Konsole gibt es keinen Akteur im Adminportal: alle aktiven Owner bekommen den Alarm
    assert len(_to(channels, actor)) == (1 if action in CLI_ACTIONS else 0)
    assert len(channels["ntfy"]) == 1


def test_backup_target_alarm_names_target_but_no_address(db, channels, tmp_path, monkeypatch):
    from dataclasses import replace

    from app.models import BackupTarget
    from app.notifications import delivery_status

    monkeypatch.setattr(delivery_status, "record_success", lambda _db: None)
    from app.workers import backup_worker
    from tests.backup_support import local_config

    owner = _admin(db)
    db.execute(BackupTarget.__table__.delete().where(BackupTarget.id != 1))
    config = replace(local_config(tmp_path, repository_url_override=str(tmp_path / "geheimer-pfad")), target_id=2, name="Konto 2")
    assert backup_worker.alert_target_changes(db, backup_worker.sync_targets(db, [config], {}))
    [mail] = _to(channels, owner)
    assert "Konto 2" in mail.text and "hinzugefügt" in mail.text and "geheimer-pfad" not in mail.text
    assert "geheimer-pfad" not in channels["ntfy"][0]["message"].message


def test_cli_alarm_goes_to_all_owners_with_console_as_actor(db, channels, monkeypatch):
    owner = _admin(db)
    target = _target(db)
    assert _cli(db, monkeypatch, "set-role", "--email", target.email, "--role", "owner") == 0
    [mail] = _to(channels, owner)
    assert "Server-Konsole (admin_cli)" in mail.subject and "Ziel Admin" in mail.text and target.email not in mail.text
    assert [notice.action for notice in channels["notices"]] == ["admin_role_changed"]
    # Aktivieren/Deaktivieren über die Konsole ebenso
    assert _cli(db, monkeypatch, "deactivate", "--email", target.email) == 0
    assert [notice.action for notice in channels["notices"]] == ["admin_role_changed", "admin_status_changed"]


@pytest.mark.parametrize("path,area", [
    ("/api/admin/notifications/email", "email"),
    ("/api/admin/backups/settings", "backup_settings"),
    ("/api/admin/backups/sets/{set}/protection/reduce", "backup_protection"),
    ("/api/admin/notifications", "ntfy"),
    ("/api/admin/notifications/status-token", "status_token"),
])
def test_every_security_setting_route_alarms_once(path, area, db, channels):
    actor, other = _admin(db), _admin(db)
    client = _client(db, actor)
    if area == "email":
        response = client.put(path, json={"email_enabled": True, "smtp_host": "smtp2.example.com", "email_from_address": "noreply@example.com"})
    elif area == "backup_settings":
        response = client.put(path, json={"schedule_enabled": True, "interval_hours": 5, "schedule_offset_minutes": 15, "keep_within_days": 14,
                                          "keep_daily": 14, "keep_weekly": 8, "keep_monthly": 12, "verify_interval_hours": 168,
                                          "verify_sample_objects": 200, "restore_test_interval_days": 30, "success_notification": "daily"})
    elif area == "backup_protection":
        backup_set = _backup_set(db)
        backup_set.protected = True
        backup_set.protected_until = datetime.now(UTC) + timedelta(days=30)
        db.flush()
        response = client.put(path.replace("{set}", str(backup_set.id)), json={"protected": False})
    elif area == "ntfy":
        response = client.put(path, json={"ntfy_enabled": True, "ntfy_server_url": "https://ntfy.example.com", "ntfy_topic": "hocx-alarm",
                                          "admin_url": "https://admin.example.com"})
    else:
        response = client.post(path)
    assert response.status_code == 200, response.text
    assert [notice.action for notice in channels["notices"]] == ["security_settings_changed"]
    [mail] = _to(channels, other)
    assert json.dumps(mail.text, ensure_ascii=False)  # Text vorhanden
    from app.documents.strings import text as t

    assert t("de", f"email.adminActionAlert.areas.{area}") in mail.text


def test_display_name_change_alone_does_not_alarm(db, channels):
    actor, _other = _admin(db), _admin(db)
    target = _target(db)
    assert _client(db, actor).patch(f"/api/admin/admins/{target.public_id}", json={"display_name": "Neuer Name"}).status_code == 200
    assert channels["notices"] == []
    assert db.scalar(text("SELECT display_name FROM platform_admin WHERE id = :id"), {"id": target.id}) == "Neuer Name"


def test_actor_without_display_name_is_shown_neutrally_never_by_email(db, channels):
    actor, other = _admin(db), _admin(db)
    nameless = CurrentAdmin(admin_id=actor.admin_id, admin_public_id=actor.admin_public_id, email=actor.email, display_name="", role="owner")
    assert admin_action_alert.alert(db, "restore_full", actor=nameless) is True
    [mail] = _to(channels, other)
    assert f"Plattform-Admin #{actor.admin_id}" in mail.subject
    assert actor.email not in mail.subject + mail.text + mail.html
    assert actor.email not in channels["ntfy"][0]["message"].message


def test_restore_inventory_with_invalid_public_id_alarms_without_organisation(db, channels):
    actor, other = _admin(db), _admin(db)
    backup_set = _backup_set(db)
    backup_set.tenants = [{"id": 5, "public_id": "kein-uuid", "name": "Kaputt", "users": 1, "objects": 0, "bytes": 0}]
    db.flush()
    job = type("Job", (), {"kind": "tenant_copy"})()
    admin_backups._restore_alert(db, actor, job, backup_set_id=backup_set.id, source_tenant_id=5, new_name="Kopie")
    [mail] = _to(channels, other)
    assert "Kaputt" not in mail.text and "Neue Organisation: Kopie" in mail.text


def test_failing_rollback_never_breaks_the_committed_action(db, channels, monkeypatch):
    actor = _admin(db)

    def boom(*args, **kwargs):
        raise RuntimeError("Vorbereitung kaputt")

    def broken_rollback():
        raise RuntimeError("Rollback kaputt")

    errors: list = []
    monkeypatch.setattr(admin_action_alert, "_record", lambda exc, actor_admin_id: errors.append(exc))
    monkeypatch.setattr(admin_action_alert, "prepare", boom)
    monkeypatch.setattr(db, "rollback", broken_rollback)
    assert admin_action_alert.alert(db, "restore_full", actor=actor) is False
    assert [str(exc) for exc in errors] == ["Vorbereitung kaputt"]


def test_email_or_login_change_of_an_account_alarms_once_but_not_other_fields(db, channels):
    actor, other = _admin(db), _admin(db)
    tenant = make_tenant(db, "Konto Organisation")
    user = make_app_user(db, f"konto-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id)
    client = _client(db, actor)
    assert client.patch(f"/api/admin/users/{user.public_id}", json={"first_name": "Neu"}).status_code == 200
    assert channels["notices"] == []
    new_address = f"uebernahme-{uuid.uuid4().hex[:6]}@example.com"
    response = client.patch(f"/api/admin/users/{user.public_id}", json={"email": new_address})
    assert response.status_code == 200, response.text
    assert [notice.action for notice in channels["notices"]] == ["user_access_changed"]
    [mail] = _to(channels, other)
    assert new_address not in mail.text + mail.subject and user.email not in mail.text and "Konto Organisation" in mail.text
    assert client.patch(f"/api/admin/users/{user.public_id}", json={"login_enabled": False}).status_code == 200
    assert [notice.action for notice in channels["notices"]] == ["user_access_changed", "user_access_changed"]
    # gleiche Rolle erneut setzen: keine Änderung, kein Alarm
    assert client.put(f"/api/admin/tenants/{tenant.public_id}/users/{user.public_id}", json={"role_code": "reader"}).status_code == 200
    assert len(channels["notices"]) == 2
