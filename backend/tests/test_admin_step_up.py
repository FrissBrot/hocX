"""Security-Review M2/L7: kritische Admin-Aktionen nur mit frischer, an die Anfrage gebundener
Passkey-Bestätigung (app/core/admin_step_up.py)."""
from __future__ import annotations

import json
import secrets
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi.routing import APIRoute

from app.api.routes import admin as admin_routes
from app.api.routes import admin_backups, admin_storage
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.admin_step_up import PURPOSES, step_up_binding
from app.core.db import get_db
from app.models import PlatformAdmin
from app.services import admin_mfa_service as mfa_module
from app.services.admin_mfa_service import AdminMfaService
from tests.soft_passkey import SoftPasskey, step_up_header

RP_ID = "admin.stepup.example"
ORIGIN = f"https://{RP_ID}"


@pytest.fixture(autouse=True)
def _admin_domain(monkeypatch):
    monkeypatch.setattr(mfa_module.settings, "traefik_admin_domain", RP_ID)


def _owner(db) -> tuple[PlatformAdmin, SoftPasskey, CurrentAdmin]:
    admin = PlatformAdmin(email=f"stepup-{uuid.uuid4().hex[:6]}@example.com", password_hash="x", display_name="Owner", role="owner")
    db.add(admin)
    db.flush()
    actor = CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name="Owner", role="owner")
    passkey = SoftPasskey()
    service = AdminMfaService()
    start = service.start_self_passkey_registration(db, actor, request_host=None, request_origin=ORIGIN)
    service.complete_self_passkey_registration(db, actor, flow_token=start.flow_token, label=None,
                                               credential=passkey.create(start.public_key, origin=ORIGIN))
    return admin, passkey, actor


def _client(db, actor: CurrentAdmin) -> TestClient:
    app = FastAPI()
    app.include_router(admin_routes.router, prefix="/api/admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: actor
    return TestClient(app)


def _post_admin(client, body: dict, headers: dict | None = None):
    return client.post("/api/admin/admins", content=json.dumps(body).encode(),
                       headers={"Content-Type": "application/json", **(headers or {})})


def test_create_admin_requires_bound_step_up(db):
    admin, passkey, actor = _owner(db)
    client = _client(db, actor)
    # Zufallspasswort, das die Passwortregel sicher erfüllt: token_urlsafe traf gelegentlich «neu»
    # (Name/E-Mail), ein häufiges Wort oder eine Folge und scheiterte dann (flaky).
    from app.core.password_policy import evaluate_password

    email = f"neu-{uuid.uuid4().hex[:6]}@example.com"
    password = secrets.token_urlsafe(18)
    while not evaluate_password(password, personal=[email, "Neu"]).acceptable:
        password = secrets.token_urlsafe(18)
    body = {"email": email, "display_name": "Neu", "password": password}

    missing = _post_admin(client, body)
    assert missing.status_code == 403 and missing.json()["detail"]["code"] == "admin_step_up_required"
    # Zweck in der Antwort: der API-Client des Admin-Panels startet damit die Passkey-Abfrage (1.17)
    assert missing.json()["detail"]["purpose"] == "admin-manage"
    assert _post_admin(client, body, {"X-Hocx-Step-Up": "kaputt"}).status_code == 403

    # Bestätigung für einen anderen Body (anderes Konto) gilt nicht
    other = {**body, "email": "jemand-anderes@example.com"}
    headers = step_up_header(db, admin.id, passkey, purpose="admin-manage", method="POST", path="/api/admin/admins",
                             body=json.dumps(other).encode(), rp_id=RP_ID, origin=ORIGIN)
    mismatch = _post_admin(client, body, headers)
    assert mismatch.status_code == 401 and mismatch.json()["detail"]["code"] == "step_up_mismatch"

    # Falscher Zweck
    headers = step_up_header(db, admin.id, passkey, purpose="tenant-delete", method="POST", path="/api/admin/admins",
                             body=json.dumps(body).encode(), rp_id=RP_ID, origin=ORIGIN)
    assert _post_admin(client, body, headers).status_code == 401

    headers = step_up_header(db, admin.id, passkey, purpose="admin-manage", method="POST", path="/api/admin/admins",
                             body=json.dumps(body).encode(), rp_id=RP_ID, origin=ORIGIN)
    # Vier-Augen (1.20 RB3): die gültige Bestätigung legt erst einen Antrag an
    pending = _post_admin(client, body, headers)
    assert pending.status_code == 409 and pending.json()["detail"]["code"] == "admin_approval_required", pending.text
    # Einmalig: dieselbe Bestätigung ein zweites Mal
    assert _post_admin(client, body, headers).status_code == 401
    from app.services import admin_approval_service

    admin_approval_service.decide_on_console(db, pending.json()["detail"]["approval"]["code"], approve=True)
    headers = step_up_header(db, admin.id, passkey, purpose="admin-manage", method="POST", path="/api/admin/admins",
                             body=json.dumps(body).encode(), rp_id=RP_ID, origin=ORIGIN)
    created = _post_admin(client, body, headers)
    assert created.status_code == 201, created.text


def test_passkey_management_requires_step_up(db):
    admin, passkey, actor = _owner(db)
    client = _client(db, actor)
    assert client.post("/api/admin/mfa/passkeys/start").status_code == 403
    headers = step_up_header(db, admin.id, passkey, purpose="passkey-manage", method="POST", path="/api/admin/mfa/passkeys/start",
                             rp_id=RP_ID, origin=ORIGIN)
    assert client.post("/api/admin/mfa/passkeys/start", headers=headers).status_code == 200


def test_step_up_start_route_binds_purpose_and_request(db):
    admin, passkey, actor = _owner(db)
    client = _client(db, actor)
    body = json.dumps({"x": 1}).encode()
    start = client.post("/api/admin/mfa/step-up/start", json={
        "purpose": "tenant-delete", "method": "DELETE", "path": "/api/admin/tenants/abc", "body_sha256": step_up_binding("DELETE", "/x", body).split()[-1],
    })
    assert start.status_code == 200
    assert start.json()["public_key"]["rpId"] == RP_ID
    bad = client.post("/api/admin/mfa/step-up/start", json={
        "purpose": "unbekannt", "method": "DELETE", "path": "/api/admin/x", "body_sha256": "0" * 64,
    })
    assert bad.status_code == 422
    outside = client.post("/api/admin/mfa/step-up/start", json={
        "purpose": "tenant-delete", "method": "DELETE", "path": "/api/auth/x", "body_sha256": "0" * 64,
    })
    assert outside.status_code == 422


STEP_UP = {
    ("POST", "/api/admin/mfa/passkeys/start"): "passkey-manage",
    ("DELETE", "/api/admin/mfa/factors/{factor_id}"): "passkey-manage",
    ("POST", "/api/admin/admins"): "admin-manage",
    ("PATCH", "/api/admin/admins/{admin_id}"): "admin-manage",
    ("POST", "/api/admin/users"): "user-manage",
    ("PATCH", "/api/admin/users/{user_id}"): "user-manage",
    ("PUT", "/api/admin/tenants/{tenant_id}/users/{user_id}"): "user-manage",
    ("DELETE", "/api/admin/tenants/{tenant_id}/users/{user_id}"): "user-manage",
    ("POST", "/api/admin/users/{user_id}/remove-login"): "user-manage",
    ("POST", "/api/admin/users/{user_id}/erase"): "user-manage",
    ("DELETE", "/api/admin/users/{user_id}/mfa/factors/{factor_id}"): "user-mfa-reset",
    # Passkey-Pflicht (1.15): Rücksetzung durch den Support planen (Grund, Prüfvermerk, 24 h Wartefrist)
    ("POST", "/api/admin/users/{user_id}/mfa/support-reset"): "user-mfa-reset",
    # Anmeldeschutz: Sperre aufheben hilft einer gestohlenen Session, sperren trifft Verfügbarkeit
    ("POST", "/api/admin/auth-security/blocks"): "security-block",
    ("DELETE", "/api/admin/auth-security/blocks/{subject}"): "security-block",
    ("POST", "/api/admin/auth-security/blocks/{subject}/extend"): "security-block",
    # 1.5.1: Export und Subjekt-Auflösung (Personenbezug) mit eigenem Zweck
    ("POST", "/api/admin/auth-security/export"): "security-export",
    ("POST", "/api/admin/auth-security/events/{event_id}/resolve-subject"): "security-resolve",
    ("POST", "/api/admin/cloud-imports/{job_id}/cancel"): "cloud-import-cancel",
    # Handaktionen 1.10: Sammelaktionen und «Job ausführen»
    ("POST", "/api/admin/tenants/bulk/subscription"): "tenant-bulk",
    ("POST", "/api/admin/tenants/bulk/announcement"): "tenant-bulk",
    ("POST", "/api/admin/cashflow/charges/bulk"): "charge-bulk",
    ("POST", "/api/admin/jobs/{job_name}/run"): "job-run",
    ("POST", "/api/admin/auth-security/events/{event_id}/block"): "security-block",
    # 1.6: Netzsperre aus dem Vorfall (Status, Zuständig, Notizen seit 1.12 ohne Passkey, s. EXEMPT)
    ("POST", "/api/admin/auth-security/incidents/{incident_id}/block"): "security-block",
    # 1.5.1: Zurücksetzungslink statt Passwort setzen
    ("POST", "/api/admin/users/{user_id}/password-reset"): "user-credentials",
    ("POST", "/api/admin/tenants/import/authorize"): "tenant-import",
    # Claude-Zugriff (1.8): globaler Notschalter, nur owner
    ("PUT", "/api/admin/claude-access"): "platform-settings",
    ("PUT", "/api/admin/assistant"): "platform-settings",
    ("PUT", "/api/admin/assistant/pilot"): "platform-settings",
    ("PUT", "/api/admin/assistant/cost-cap"): "platform-settings",
    ("PUT", "/api/admin/assistant/close-check/{rule}"): "platform-settings",
    ("PUT", "/api/admin/notifications"): "platform-settings",
    ("PUT", "/api/admin/notifications/email"): "platform-settings",
    ("POST", "/api/admin/notifications/status-token"): "platform-settings",
    ("DELETE", "/api/admin/tenants/{tenant_id}"): "tenant-delete",
    # 1.13: Löschen nur noch vormerken - Abbrechen ebenfalls mit Passkey
    ("POST", "/api/admin/tenants/{tenant_id}/deletion/cancel"): "tenant-delete",
    ("POST", "/api/admin/tenants/{tenant_id}/cleanup"): "tenant-delete",
    # FX (1.18): Finanzarchiv vor der Löschung - gleiche Bestätigung wie das Vormerken/Löschen
    ("POST", "/api/admin/tenants/{tenant_id}/finance-archive"): "tenant-delete",
    ("POST", "/api/admin/tenants/{tenant_id}/export"): "tenant-export",
    ("POST", "/api/admin/tenants/{tenant_id}/clone"): "tenant-export",
    ("PUT", "/api/admin/features/{code}"): "catalog-change",
    ("DELETE", "/api/admin/plans/{code}"): "catalog-change",
    ("DELETE", "/api/admin/storage-packages/{code}"): "catalog-change",
    ("DELETE", "/api/admin/assistant/packages/{code}"): "catalog-change",
    ("POST", "/api/admin/catalog/import"): "catalog-change",
    ("DELETE", "/api/admin/storage/profiles/{profile_id}"): "storage-destructive",
    ("POST", "/api/admin/storage/migrations"): "storage-destructive",
    ("POST", "/api/admin/storage/migrations/{migration_id}/accept-missing"): "storage-destructive",
    ("POST", "/api/admin/storage/migrations/{migration_id}/confirm-cutover"): "storage-destructive",
    ("POST", "/api/admin/storage/generations/{generation_id}/purge"): "storage-destructive",
    ("PUT", "/api/admin/backups/settings"): "backup-settings",
    ("PUT", "/api/admin/backups/sets/{set_id}/protection/reduce"): "backup-settings",
    ("POST", "/api/admin/restores"): "backup-restore",
    # 1.7: «Verbindung jetzt prüfen» (Backups) und Aktionen im Vorfall
    ("POST", "/api/admin/backups/probe"): "backup-settings",
    # 1.9.1: Skript der Notfallmappe (Struktur der Installation, Owner)
    ("POST", "/api/admin/backups/recovery-kit/script"): "recovery-kit",
    ("POST", "/api/admin/auth-security/incidents/{incident_id}/notify-tenants"): "security-incident",
    ("POST", "/api/admin/auth-security/incidents/{incident_id}/revoke-device"): "security-incident",
    ("POST", "/api/admin/auth-security/incidents/{incident_id}/end-admin-sessions"): "security-incident",
    # 1.7 Datenschutz: Kennzeichen «Datenschutzverletzung», AVV-Versionen, Unterauftragsbearbeiter
    ("POST", "/api/admin/auth-security/incidents/{incident_id}/privacy-breach"): "security-incident",
    ("POST", "/api/admin/dpa/versions"): "platform-settings",
    ("PATCH", "/api/admin/dpa/versions/{version_id}"): "platform-settings",
    ("DELETE", "/api/admin/dpa/versions/{version_id}"): "platform-settings",
    ("POST", "/api/admin/dpa/versions/{version_id}/publish"): "platform-settings",
    # 1.10 Verzeichnis der Datenschutzverletzungen
    ("POST", "/api/admin/privacy-breaches"): "privacy-breach",
    ("PATCH", "/api/admin/privacy-breaches/{breach_id}"): "privacy-breach",
    ("POST", "/api/admin/privacy-breaches/{breach_id}/tenants"): "privacy-breach",
    ("DELETE", "/api/admin/privacy-breaches/{breach_id}/tenants/{entry_id}"): "privacy-breach",
    ("POST", "/api/admin/privacy-breaches/{breach_id}/notify"): "privacy-breach",
    ("POST", "/api/admin/subprocessors"): "platform-settings",
    ("POST", "/api/admin/subprocessors/notify"): "platform-settings",
    ("PATCH", "/api/admin/subprocessors/{entry_id}"): "platform-settings",
    ("DELETE", "/api/admin/subprocessors/{entry_id}"): "platform-settings",
    # 1.19 (Register B-08): Verifizierung und Nonprofit-Zulassung sind Vertrauensaussagen gegenüber Dritten
    ("POST", "/api/admin/tenants/{tenant_id}/identity-verification/approve"): "tenant-verification",
    ("POST", "/api/admin/tenants/{tenant_id}/identity-verification/revoke"): "tenant-verification",
    ("POST", "/api/admin/tenants/{tenant_id}/nonprofit/approve"): "tenant-verification",
    ("POST", "/api/admin/tenants/{tenant_id}/nonprofit/revoke"): "tenant-verification",
    ("POST", "/api/admin/tenants/{tenant_id}/nonprofit/extend"): "tenant-verification",
    # 1.20 (RB3): Vier-Augen-Antrag eines anderen Owners freigeben
    ("POST", "/api/admin/approvals/{approval_id}/approve"): "approval-decide",
}

# Mutierende Admin-Routen ohne Passkey-Bestätigung - jede mit Begründung (Review-Inventar).
_LOGIN = "Anmeldung selbst (führt erst zur Session)"
_OPERATIONAL = "betrieblich und umkehrbar, kein Zugang zu Daten oder Konten; Audit-Log"
_INCIDENT_EDIT = "Vorfall-Bearbeitung ohne Wirkung auf Konten oder Zugänge; Owner, gedrosselt, Audit"
_COMMERCIAL = "kaufmännisch (Abo, Preise, Forderungen), kein Zugang zu Daten oder Konten; Audit-Log"
EXEMPT = {
    ("POST", "/api/admin/auth/login"): _LOGIN,
    ("POST", "/api/admin/auth/logout"): "beendet nur die eigene Session",
    ("POST", "/api/admin/approvals/{approval_id}/reject"): "Ablehnen erteilt nichts (wie Verifizierung ablehnen); Owner, Audit, Alarm",
    ("POST", "/api/admin/approvals/{approval_id}/cancel"): "zieht nur den eigenen Antrag zurück, erteilt nichts; Audit",
    ("POST", "/api/admin/auth/mfa/passkey/start"): _LOGIN,
    ("POST", "/api/admin/auth/mfa/passkey/verify"): _LOGIN,
    ("POST", "/api/admin/auth/mfa/passkey/setup/start"): _LOGIN,
    ("POST", "/api/admin/auth/mfa/passkey/setup/complete"): _LOGIN,
    ("POST", "/api/admin/mfa/step-up/start"): "holt die Challenge der Bestätigung selbst",
    ("POST", "/api/admin/mfa/passkeys/complete"): "an den Vorgang aus passkeys/start gebunden (der hat die Bestätigung)",
    ("POST", "/api/admin/notifications/test"): "sendet nur eine Testnachricht an das bereits bestätigte Ziel",
    ("POST", "/api/admin/notifications/email/test"): "sendet nur eine Testnachricht an das bereits bestätigte Ziel",
    ("POST", "/api/admin/catalog/import/preview"): "nur Vorschau, ändert nichts",
    ("POST", "/api/admin/restores/preview"): "nur Vorschau, ändert nichts",
    ("POST", "/api/admin/restores/{restore_id}/cancel"): _OPERATIONAL,
    ("POST", "/api/admin/backups"): "erstellt ein zusätzliches Backup",
    ("POST", "/api/admin/backups/recovery-kit/confirm"): "vermerkt nur Zeitpunkt der abgelegten Notfallmappe; Audit-Log",
    ("PUT", "/api/admin/backups/sets/{set_id}/protection"): "nur schützen/verlängern (behält mehr); aufheben und verkürzen lehnt die Route ab -> .../protection/reduce",
    ("POST", "/api/admin/backups/restore-test"): "Probe-Wiederherstellung in isolierter Umgebung",
    ("POST", "/api/admin/backups/{job_id}/verify"): _OPERATIONAL,
    ("POST", "/api/admin/backups/{job_id}/cancel"): _OPERATIONAL,
    ("POST", "/api/admin/tenants"): "legt einen leeren Mandanten an (Konten darin brauchen user-manage)",
    ("POST", "/api/admin/tenants/import"): "verlangt ein Import-Ticket aus tenants/import/authorize (dort Passkey-Bestätigung, "
                                           "an Admin, Namen und Datei gebunden, einmalig, 15 min)",
    ("PATCH", "/api/admin/tenants/{tenant_id}"): "nur Name und Profilbild",
    ("PUT", "/api/admin/tenants/{tenant_id}/website-listing"): "Anzeige auf der Website",
    ("PUT", "/api/admin/tenants/{tenant_id}/features"): _COMMERCIAL,
    ("PATCH", "/api/admin/tenants/{tenant_id}/subscription"): _COMMERCIAL,
    ("PUT", "/api/admin/tenants/{tenant_id}/storage-packages"): _COMMERCIAL,
    ("POST", "/api/admin/plans"): _COMMERCIAL,
    ("PUT", "/api/admin/plans/{code}"): _COMMERCIAL,
    ("POST", "/api/admin/storage-packages"): _COMMERCIAL,
    ("PUT", "/api/admin/storage-packages/{code}"): _COMMERCIAL,
    # 1.17 B2: Assistent-Pakete und Paket-Anfragen wie die Speicherpakete (kaufmännisch)
    ("PUT", "/api/admin/assistant/packages/{code}"): _COMMERCIAL,
    ("PUT", "/api/admin/assistant/tenant-packages"): _COMMERCIAL,
    ("POST", "/api/admin/package-requests/{request_id}/book"): _COMMERCIAL,
    ("POST", "/api/admin/package-requests/{request_id}/reject"): _COMMERCIAL,
    ("POST", "/api/admin/assistant/checks/run"): "führt nur die Abgleiche mit dem KI-Anbieter aus (lesend), Owner, Rate-Limit, Audit",
    ("POST", "/api/admin/assistant/checks/{kind}/acknowledge"): "nur Kenntnisnahme eines Abgleichs, kein Datenzugang; Audit-Log",
    ("PATCH", "/api/admin/cashflow/charges/{charge_id}"): _COMMERCIAL,
    ("POST", "/api/admin/cashflow/charges/{charge_id}/recalculate"): _COMMERCIAL,
    ("POST", "/api/admin/cashflow/costs"): _COMMERCIAL,
    ("PUT", "/api/admin/cashflow/costs/{cost_id}"): _COMMERCIAL,
    ("PATCH", "/api/admin/cashflow/costs/{cost_id}/status"): _COMMERCIAL,
    ("DELETE", "/api/admin/cashflow/costs/{cost_id}"): _COMMERCIAL,
    ("DELETE", "/api/admin/domains/{domain_id}"): "nimmt eine Mandanten-Domain aus dem Routing (Verfügbarkeit, kein Datenzugang)",
    # 1.19 (B-08): Bestätigen, Verlängern und Entziehen brauchen tenant-verification (STEP_UP);
    # Ablehnen erteilt nichts und ändert keine Aussage gegenüber Dritten.
    ("POST", "/api/admin/tenants/{tenant_id}/identity-verification/reject"): "Ablehnung eines Antrags: erteilt keine Vertrauensaussage, kein Datenzugang; Audit-Log",
    ("POST", "/api/admin/tenants/{tenant_id}/nonprofit/reject"): "Ablehnung eines Antrags: erteilt keine Vertrauensaussage, kein Datenzugang; Audit-Log",
    ("POST", "/api/admin/nonprofit-confirmations/{confirmation_id}/acknowledge"): "nur Kenntnisnahme einer Bestätigung, kein Datenzugang; Audit-Log",
    ("POST", "/api/admin/document-templates/{template_id}/archive"): "Vorlagenpflege, kein Datenzugang",
    ("POST", "/api/admin/document-templates/{template_id}/platform-default"): "Vorlagenpflege, kein Datenzugang",
    ("POST", "/api/admin/maintenance"): "Wartungsfenster (Verfügbarkeit, kein Datenzugang); Audit-Log",
    ("PATCH", "/api/admin/maintenance/{window_id}"): "Wartungsfenster (Verfügbarkeit, kein Datenzugang); Audit-Log",
    ("POST", "/api/admin/maintenance/{window_id}/start"): "Wartungsfenster (Verfügbarkeit, kein Datenzugang); Audit-Log",
    ("POST", "/api/admin/maintenance/{window_id}/release"): "Wartungsfenster (Verfügbarkeit, kein Datenzugang); Audit-Log",
    ("POST", "/api/admin/maintenance/{window_id}/cancel"): "Wartungsfenster (Verfügbarkeit, kein Datenzugang); Audit-Log",
    ("POST", "/api/admin/storage/profiles"): "legt nur ein Profil an; Umschalten braucht storage-destructive",
    ("PATCH", "/api/admin/storage/profiles/{profile_id}"): "aktive Profile sind gesperrt (409); Umschalten braucht storage-destructive",
    ("POST", "/api/admin/storage/profiles/{profile_id}/test"): "Verbindungstest",
    ("POST", "/api/admin/assistant/test"): "Verbindungstest des KI-Anbieters mit fester Anfrage, nur Owner, Rate-Limit, Ergebnis ohne Antworttext",
    ("POST", "/api/admin/storage/local-s3/request"): _OPERATIONAL,
    ("POST", "/api/admin/storage/migrations/{migration_id}/start"): "kopiert nur; Umschalten braucht storage-destructive",
    ("POST", "/api/admin/storage/migrations/{migration_id}/pause"): _OPERATIONAL,
    ("POST", "/api/admin/storage/migrations/{migration_id}/resume"): _OPERATIONAL,
    ("POST", "/api/admin/storage/migrations/{migration_id}/cancel"): _OPERATIONAL,
    ("POST", "/api/admin/storage/migrations/{migration_id}/retry-failed"): _OPERATIONAL,
    ("POST", "/api/admin/storage/migrations/{migration_id}/acknowledge-rollback"): _OPERATIONAL,
    ("POST", "/api/admin/search"): "liest nur (Ctrl+K-Suche); POST, damit der Begriff nicht in URL/Logs steht",
    # Handaktionen 1.10 (Plan Admin-Panel §6): Einzelaktionen ohne Datenabfluss, Owner + Rate-Limit + Audit;
    # die Sammelaktionen selbst (tenant-bulk, charge-bulk) und «Job ausführen» (job-run) brauchen den Passkey
    ("POST", "/api/admin/tenants/{tenant_id}/notes"): "interne Notiz (Owner, gedrosselt, Audit ohne Text)",
    ("PATCH", "/api/admin/tenants/{tenant_id}/notes/{note_id}"): "interne Notiz (Owner, gedrosselt, Audit ohne Text)",
    ("DELETE", "/api/admin/tenants/{tenant_id}/notes/{note_id}"): "interne Notiz (Owner, gedrosselt, Audit ohne Text)",
    ("POST", "/api/admin/tenants/bulk/subscription/preview"): "Vorschau, ändert nichts; Ausführung braucht tenant-bulk",
    ("POST", "/api/admin/tenants/bulk/announcement/preview"): "Vorschau, versendet nichts; Versand braucht tenant-bulk",
    ("POST", "/api/admin/cashflow/charges/{charge_id}/reminder/preview"): "Vorschau, versendet nichts",
    ("POST", "/api/admin/cashflow/charges/{charge_id}/reminder"): "eine Mahnung an die Admins eines Vereins; Bestätigung, je Stufe einmal, 7 Tage Abstand, Audit",
    ("PATCH", "/api/admin/error-logs/groups/{fingerprint}"): "Bearbeitungsstand einer Fehlergruppe; Audit",
    ("POST", "/api/admin/notifications/log/{notification_id}/retry"): "fehlgeschlagene Mail erneut einplanen (ohne Einmal-Links); Audit",
    ("POST", "/api/admin/domains/{domain_id}/check"): "DNS-/TLS-Prüfung einer Domain; gedrosselt, Audit",
    ("POST", "/api/admin/domains/check"): "stösst nur den Domain-Prüf-Job an; gedrosselt, Audit",
    # 1.12 (Nutzer-Entscheid 2026-12-03): Vorfall bearbeiten ohne erneuten Passkey. Wirkt nur auf den
    # Vorfall selbst (Status, Zuständig, Notiz, eigene Regel bestätigen), nicht auf Konten oder Zugänge;
    # Sperren, Widerrufen, Sessions beenden und Mandanten informieren behalten ihren Passkey (STEP_UP).
    ("POST", "/api/admin/auth-security/incidents/{incident_id}/status"): _INCIDENT_EDIT,
    ("POST", "/api/admin/auth-security/incidents/{incident_id}/assign"): _INCIDENT_EDIT,
    ("POST", "/api/admin/auth-security/incidents/{incident_id}/notes"): _INCIDENT_EDIT + " (Text nicht im Audit-Log)",
    ("POST", "/api/admin/auth-security/incidents/{incident_id}/self-confirm"): "nur der betroffene Admin, nur offene Vorfälle "
                                                                            "mit der Regel «neues Gerät»; wirkt wie ein Statuswechsel; Owner, gedrosselt, Audit",
    ("PUT", "/api/admin/storage/usage-settings"): "nur Anzeige-Parameter der Speicher-Übersicht (Preis je TB, Überbuchungsfaktor, Reichweiten-Schwelle), require_admin_write und auditiert; ändert weder Daten noch Kontingente",
}


def test_every_mutating_admin_route_has_step_up_or_a_reason():
    """Review-Inventar: ALLE mutierenden Routen unter /api/admin (alle Router der App) - jede hat
    ihre Passkey-Bestätigung oder steht begründet in EXEMPT. Eine neue Route ohne beides lässt diesen
    Test scheitern."""
    import importlib
    import re
    from pathlib import Path

    from app.core.admin_step_up import require_step_up, step_up_proof

    def calls(dependant):
        found = {dependant.call}
        for sub in dependant.dependencies:
            found |= calls(sub)
        return found

    # Alle in main.py unter /api/admin eingebundenen Router (FastAPI kopiert die Routen nicht mehr
    # flach nach app.routes - deshalb über die Einbindungen statt über app.routes).
    main_source = (Path(__file__).resolve().parents[1] / "app/main.py").read_text(encoding="utf-8")
    includes = re.findall(r'app\.include_router\((\w+)\.router, prefix="(/api/admin[^"]*)"', main_source)
    assert len(includes) >= 8, includes
    routes = []
    for module_name, prefix in includes:
        module = importlib.import_module(f"app.api.routes.{module_name}")
        routes += [(prefix + route.path, route) for route in module.router.routes if isinstance(route, APIRoute)]

    found_step_up, unlisted = {}, []
    for path, route in routes:
        route_calls = calls(route.dependant)
        for method in sorted(route.methods & {"POST", "PUT", "PATCH", "DELETE"}):
            key = (method, path)
            purposes = [p for p in PURPOSES if require_step_up(p) in route_calls or step_up_proof(p) in route_calls]
            if purposes:
                found_step_up[key] = purposes[0]
            elif key not in EXEMPT:
                unlisted.append(key)
    assert unlisted == [], f"mutierende Admin-Routen ohne Passkey-Bestätigung und ohne Begründung: {unlisted}"
    assert found_step_up == STEP_UP
    assert not set(STEP_UP) & set(EXEMPT)


def test_step_up_path_binding_is_percent_decoded(db):
    """Das Frontend kodiert Pfadteile (encodeURIComponent); Start und Prüfung vergleichen dekodiert."""
    from app.core.admin_step_up import normalize_step_up_path, step_up_binding

    assert normalize_step_up_path("/api/admin/features/a%20b%C3%BC") == "/api/admin/features/a bü"
    assert step_up_binding("put", "/api/admin/features/a%20b", b"{}") == step_up_binding("PUT", "/api/admin/features/a b", b"{}")


def test_step_up_with_encoded_path_over_http(db):
    """Ende zu Ende: Start mit kodiertem Pfad (wie encodeURIComponent im Frontend), Anfrage mit
    demselben kodierten Pfad - die Bindung passt (kein 401/403), ein anderer Pfad nicht."""
    import base64
    import hashlib

    admin, passkey, actor = _owner(db)
    client = _client(db, actor)
    body = b"{}"

    def header_for(path: str) -> dict:
        start = client.post("/api/admin/mfa/step-up/start", json={
            "purpose": "catalog-change", "method": "PUT", "path": path, "body_sha256": hashlib.sha256(body).hexdigest(),
        }).json()
        proof = {"flow_token": start["flow_token"], "credential": passkey.get(start["public_key"], origin=ORIGIN)}
        return {"X-Hocx-Step-Up": base64.urlsafe_b64encode(json.dumps(proof).encode()).decode().rstrip("=")}

    encoded = "/api/admin/features/gibt%20es%C3%BC"
    ok = client.put(encoded, content=body, headers={"Content-Type": "application/json", **header_for(encoded)})
    assert ok.status_code not in (401, 403), ok.text
    other = client.put("/api/admin/features/anderes", content=body, headers={"Content-Type": "application/json", **header_for(encoded)})
    assert other.status_code == 401


def test_step_up_start_schema_lists_every_purpose():
    """Die Start-Route nimmt genau die Zwecke an, die das Backend kennt (sonst 422 im Browser)."""
    from typing import get_args

    from app.schemas.mfa import AdminStepUpStart

    assert set(get_args(AdminStepUpStart.model_fields["purpose"].annotation)) == set(PURPOSES)


def test_tenant_import_needs_single_use_ticket(db):
    """Security-Review M2: Upload nur mit einmaligem Ticket aus der bestätigten authorize-Route."""
    import hashlib

    from app.core.admin_step_up import require_step_up

    admin, passkey, actor = _owner(db)
    client = _client(db, actor)
    content = b"PK"
    files = {"file": ("x.zip", content, "application/zip")}
    confirmed = {"file_sha256": hashlib.sha256(content).hexdigest(), "file_size": len(content)}
    assert client.post("/api/admin/tenants/import", data={"new_name": "Neu"}, files=files).status_code == 403
    client.app.dependency_overrides[require_step_up("tenant-import")] = lambda: actor
    ticket = client.post("/api/admin/tenants/import/authorize", json={"new_name": "Neu", **confirmed}).json()["ticket"]
    # anderer Name: abgelehnt und Ticket verbraucht
    assert client.post("/api/admin/tenants/import", data={"new_name": "Anders"}, files=files,
                       headers={"X-Hocx-Import-Ticket": ticket}).status_code == 403
    assert client.post("/api/admin/tenants/import", data={"new_name": "Neu"}, files=files,
                       headers={"X-Hocx-Import-Ticket": ticket}).status_code == 403
    ticket = client.post("/api/admin/tenants/import/authorize", json={"new_name": "Neu", **confirmed}).json()["ticket"]
    # Mit gültigem Ticket geht es bis zum eigentlichen Import (die Testdatei ist kein echtes Archiv)
    import zipfile

    try:
        accepted = client.post("/api/admin/tenants/import", data={"new_name": "Neu"}, files=files, headers={"X-Hocx-Import-Ticket": ticket})
    except zipfile.BadZipFile:
        return
    assert accepted.status_code != 403, accepted.text


def test_tenant_import_ticket_is_bound_to_the_confirmed_file(db, monkeypatch):
    """Register B-09: das Ticket gilt nur für die bestätigte Datei (SHA-256 und Grösse aus dem Browser).
    Eine andere Datei unter demselben Ticket wird abgelehnt, BEVOR entschlüsselt oder entpackt wird;
    ein Ticket ohne Dateiangaben stellt die Route nicht mehr aus, die Gültigkeit ist kurz."""
    import hashlib

    from app.core.admin_step_up import require_step_up

    admin, passkey, actor = _owner(db)
    client = _client(db, actor)
    client.app.dependency_overrides[require_step_up("tenant-import")] = lambda: actor
    from fastapi import HTTPException

    imported: list = []

    def fake_import(*args, **kwargs):
        imported.append(args)
        raise HTTPException(status_code=400, detail="Testimport")

    monkeypatch.setattr(admin_routes.import_service, "import_zip", fake_import)
    confirmed_content, other_content = b"PK-bestaetigt", b"PK-anders-xx"
    confirmed = {"file_sha256": hashlib.sha256(confirmed_content).hexdigest(), "file_size": len(confirmed_content)}

    # Ohne Dateibindung kein Ticket
    assert client.post("/api/admin/tenants/import/authorize", json={"new_name": "Neu"}).status_code == 422
    assert client.post("/api/admin/tenants/import/authorize", json={"new_name": "Neu", "file_sha256": "X" * 64, "file_size": 1}).status_code == 422
    assert admin_routes.IMPORT_TICKET_TTL_SECONDS <= 15 * 60

    def upload(content: bytes, ticket: str):
        return client.post("/api/admin/tenants/import", data={"new_name": "Neu"}, files={"file": ("x.zip", content, "application/zip")},
                           headers={"X-Hocx-Import-Ticket": ticket})

    # andere Datei (andere Grösse) und Datei gleicher Grösse mit anderem Inhalt: 409, nichts verarbeitet
    for content in (other_content, b"PK-bestaetigX"):
        ticket = client.post("/api/admin/tenants/import/authorize", json={"new_name": "Neu", **confirmed}).json()["ticket"]
        rejected = upload(content, ticket)
        assert rejected.status_code == 409 and rejected.json()["detail"]["code"] == "import_file_mismatch", rejected.text
        assert imported == []
        # Ticket ist verbraucht: auch die richtige Datei braucht danach eine neue Bestätigung
        assert upload(confirmed_content, ticket).status_code == 403

    # die bestätigte Datei erreicht den Import
    ticket = client.post("/api/admin/tenants/import/authorize", json={"new_name": "Neu", **confirmed}).json()["ticket"]
    assert upload(confirmed_content, ticket).status_code == 400
    assert len(imported) == 1


def test_verification_and_nonprofit_decisions_need_a_bound_passkey(db):
    """Register B-08: Organisation als verifiziert bzw. Nonprofit bestätigen, verlängern oder entziehen
    ist eine Vertrauensaussage gegenüber Dritten - nur mit Passkey-Bestätigung genau dieser Anfrage."""
    from app.api.routes import admin_identity_verification, admin_nonprofit

    admin, passkey, actor = _owner(db)
    app = FastAPI()
    app.include_router(admin_identity_verification.router, prefix="/api/admin")
    app.include_router(admin_nonprofit.router, prefix="/api/admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: actor
    client = TestClient(app)
    tenant_id = uuid.uuid4()  # unbekannt: nach bestandener Bestätigung 404, ohne Bestätigung 403
    body = json.dumps({"note": None}).encode()
    for action in ("identity-verification/approve", "identity-verification/revoke", "nonprofit/approve", "nonprofit/revoke", "nonprofit/extend"):
        path = f"/api/admin/tenants/{tenant_id}/{action}"
        missing = client.post(path, content=body, headers={"Content-Type": "application/json"})
        assert missing.status_code == 403, action
        assert missing.json()["detail"] == {"code": "admin_step_up_required", "purpose": "tenant-verification",
                                            "message": "Diese Aktion muss mit einem Passkey bestätigt werden"}
        # Bestätigung für eine andere Organisation gilt nicht
        other = step_up_header(db, admin.id, passkey, purpose="tenant-verification", method="POST",
                               path=f"/api/admin/tenants/{uuid.uuid4()}/{action}", body=body, rp_id=RP_ID, origin=ORIGIN)
        assert client.post(path, content=body, headers={"Content-Type": "application/json", **other}).status_code == 401
        headers = step_up_header(db, admin.id, passkey, purpose="tenant-verification", method="POST", path=path, body=body,
                                 rp_id=RP_ID, origin=ORIGIN)
        assert client.post(path, content=body, headers={"Content-Type": "application/json", **headers}).status_code in (404, 422), action
    # Ablehnen erteilt nichts: ohne Passkey (404 für die unbekannte Organisation)
    reject = client.post(f"/api/admin/tenants/{tenant_id}/identity-verification/reject", content=json.dumps({"note": "fehlt"}).encode(),
                         headers={"Content-Type": "application/json"})
    assert reject.status_code == 404


def test_cloud_import_emergency_cancel_requires_step_up(db):
    """Security-Review 1.6, I4: Notfall-Abbruch eines Datei-Imports nur mit frischer Passkey-Bestätigung
    (eigener Zweck, gebunden an Methode und Pfad)."""
    from app.api.routes import admin_cloud_import

    admin, passkey, actor = _owner(db)
    app = FastAPI()
    app.include_router(admin_cloud_import.router, prefix="/api/admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: actor
    client = TestClient(app)
    path = f"/api/admin/cloud-imports/{uuid.uuid4()}/cancel"

    missing = client.post(path)
    assert missing.status_code == 403 and missing.json()["detail"]["code"] == "admin_step_up_required"
    wrong = step_up_header(db, admin.id, passkey, purpose="security-block", method="POST", path=path, body=b"", rp_id=RP_ID, origin=ORIGIN)
    assert client.post(path, headers=wrong).status_code == 401
    headers = step_up_header(db, admin.id, passkey, purpose="cloud-import-cancel", method="POST", path=path, body=b"", rp_id=RP_ID, origin=ORIGIN)
    # Bestätigung gültig: danach greift erst die Fachprüfung (unbekannter Auftrag)
    unknown = client.post(path, headers=headers)
    # Fachfehler mit Code wie die übrigen Cloud-Import-Routen (Review 1.6.0)
    assert unknown.status_code == 404 and unknown.json()["detail"]["code"] == "not_found"
