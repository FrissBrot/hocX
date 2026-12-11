"""Sicherheitsbereich 1.7: mehrere Regeln pro Vorfall (Migration 0292) und Aktionen im Vorfall
(Mandanten informieren, Gerät/Passkey widerrufen, Admin-Sessions beenden, «Das war ich»).

Passkey-Bestätigungen per Override wie in test_security_incidents_17.py; die Pflicht selbst prüft
``test_actions_need_owner_and_step_up`` ohne Override."""
from __future__ import annotations

import importlib.util
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.api.routes import admin_auth_security
from app.auth_security import incidents, read_service, situation
from app.auth_security.threats import Threat
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.admin_step_up import PURPOSES, require_step_up
from app.core.db import get_db
from app.models import PlatformAdmin
from app.notifications.render import render
from tests.factories import make_app_user, make_tenant

BACKEND_ROOT = Path(__file__).resolve().parents[1]
NET = "abc123def4567890"


# Die Vorbereitung leert security_incident - das darf die Laufzeitrolle seit 0370 (M18) nicht mehr.
pytestmark = pytest.mark.owner_setup(reason="Vorbereitung löscht security_incident (append-only für hocx_app, 0370)")

@pytest.fixture(autouse=True)
def _clean(db, monkeypatch):
    monkeypatch.setattr(read_service, "_alerts_cache", None)
    situation.clear_cache()
    # Hält eine liegengebliebene Verbindung eines anderen Tests noch Zeilensperren, scheitert die
    # Vorbereitung nach kurzer Zeit mit klarer Meldung statt den ganzen Lauf anzuhalten (R-19).
    db.execute(text("SET LOCAL lock_timeout = '15s'"))
    db.execute(text("DELETE FROM security_incident"))
    db.execute(text("SET LOCAL lock_timeout = 0"))
    monkeypatch.setattr(admin_auth_security, "enforce_rate_limit", lambda *args, **kwargs: None)


def _admin(db, role: str = "owner") -> tuple[CurrentAdmin, PlatformAdmin]:
    admin = PlatformAdmin(email=f"a17-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name=f"Admin {uuid.uuid4().hex[:4]}", role=role)
    db.add(admin)
    db.flush()
    return CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name=admin.display_name, role=role), admin


def _client(db, actor: CurrentAdmin, *, step_up: bool = True) -> TestClient:
    app = FastAPI()
    app.include_router(admin_auth_security.router, prefix="/api/admin")
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: actor
    if step_up:
        for purpose in PURPOSES:
            app.dependency_overrides[require_step_up(purpose)] = lambda: actor
    return TestClient(app)


def _threat(rule="spraying", subject=NET[:12], severity="warning", last_at=None) -> Threat:
    return Threat(rule, subject, severity, "T", "M", last_at or datetime.now(UTC))


def _open(db) -> list[dict]:
    return [dict(row) for row in db.execute(text("SELECT * FROM security_incident WHERE status IN ('new', 'in_progress') ORDER BY id")).mappings()]


def _kinds(db, incident_id: int) -> list[str]:
    return list(db.scalars(text("SELECT kind FROM security_incident_activity WHERE incident_id = :id ORDER BY created_at, id"), {"id": incident_id}))


def _audit(db, action: str) -> list[dict]:
    return [dict(row) for row in db.execute(
        text("SELECT details_json AS details, tenant_id, entity_type, entity_id FROM audit_log WHERE action = :action ORDER BY id"), {"action": action}
    ).mappings()]


def _failure(db, *, net=NET, subject="a" * 32, tenant_id=None, user_id=None, outcome="failure", event_type="login.password", device_hash=None):
    db.execute(
        text(
            "INSERT INTO auth_event (event_type, outcome, actor_kind, actor_user_id, subject_hash, src_net_hash, tenant_id, ts, device_hash) "
            "VALUES (:type, :outcome, :kind, :user, :subject, :net, :tenant, now() - interval '1 minute', :device)"
        ),
        {"type": event_type, "outcome": outcome, "kind": "user" if user_id else "anonymous", "user": user_id, "subject": subject, "net": net,
         "tenant": tenant_id, "device": device_hash},
    )


# ── Bündelung ────────────────────────────────────────────────────────────────────────────


def test_rules_on_the_same_network_share_one_incident(db):
    incidents.correlate(db, [_threat("spraying")])
    incidents.correlate(db, [_threat("spraying"), _threat("network", severity="critical"), _threat("cross_tenant")])
    rows = _open(db)
    assert len(rows) == 1
    row = rows[0]
    assert row["group_key"] == f"net:{NET[:12]}" and row["rule"] == "spraying"
    assert sorted(row["rules"]) == ["cross_tenant", "network", "spraying"] and row["severity"] == "critical"
    assert _kinds(db, row["id"]) == ["triggered", "rule_added", "rule_added", "escalated"]
    # erst wenn alle Regeln der Gruppe abklingen, klingt der Vorfall ab
    incidents.correlate(db, [_threat("network")])
    assert _open(db)[0]["active"] is True
    incidents.correlate(db, [])
    assert _open(db)[0]["active"] is False
    # anderes Netz: eigener Vorfall
    incidents.correlate(db, [_threat("network", subject="ffff00001111")])
    assert len(_open(db)) == 2


def test_admin_rules_bundle_per_admin_and_platform_rules_stay_separate(db):
    first = datetime.now(UTC)
    incidents.correlate(db, [_threat("admin_new_device", "7", last_at=first), _threat("admin_mfa", "7", "critical", last_at=first),
                             _threat("admin_mfa", "8", "critical"), _threat("stuffing", None, "critical"), _threat("blocks", None)])
    rows = {row["group_key"]: row for row in _open(db)}
    assert set(rows) == {"admin:7", "admin:8", "key:auth:stuffing", "key:auth:blocks"}
    # stärkste Regel zuerst: Titel und Schwere vom Admin-MFA-Alarm
    assert rows["admin:7"]["rule"] == "admin_mfa" and sorted(rows["admin:7"]["rules"]) == ["admin_mfa", "admin_new_device"]


def test_alert_list_finds_the_bundled_incident(db):
    incidents.correlate(db, [_threat("spraying"), _threat("network")])
    linked = incidents.open_incident_for_keys(db, [f"auth:network:{NET[:12]}", f"auth:spraying:{NET[:12]}", "auth:network:ffff00001111"])
    incident_id = _open(db)[0]["id"]
    assert linked[f"auth:network:{NET[:12]}"]["id"] == linked[f"auth:spraying:{NET[:12]}"]["id"] == incident_id
    assert "auth:network:ffff00001111" not in linked


def test_closed_group_reopens_only_with_a_new_event(db):
    owner, _ = _admin(db)
    burst = datetime.now(UTC) - timedelta(minutes=5)
    incidents.correlate(db, [_threat("spraying", last_at=burst)])
    incidents.set_status(db, _open(db)[0]["id"], "resolved", admin_id=owner.admin_id)
    # eine andere Regel derselben Quelle aus demselben Ausbruch eröffnet nichts Neues
    incidents.correlate(db, [_threat("network", last_at=burst)])
    assert _open(db) == []
    incidents.correlate(db, [_threat("network", last_at=datetime.now(UTC) + timedelta(seconds=1))])
    assert len(_open(db)) == 1


def test_migration_merges_open_duplicates_into_the_oldest(db):
    """0292 auf einem Bestand mit zwei offenen Vorfällen derselben Quelle (vor 1.7 je Regel einer)."""
    spec = importlib.util.spec_from_file_location("migration_0292", BACKEND_ROOT / "alembic/versions/0292_security_incident_groups.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    owner, _ = _admin(db)
    db.execute(text("DROP INDEX uq_security_incident_open_group"))  # Bestand vor 0292 (Testtransaktion, zurückgerollt)
    ids = []
    for rule, severity, status in (("spraying", "warning", "new"), ("network", "critical", "in_progress")):
        ids.append(db.scalar(text(
            "INSERT INTO security_incident (rule_key, group_key, rule, rules, subject, severity, status, assignee_admin_id, trigger_count) "
            "VALUES (:key, :group, :rule, ARRAY[:rule], :subject, :severity, :status, :assignee, 2) RETURNING id"),
            {"key": f"auth:{rule}:{NET[:12]}", "group": f"net:{NET[:12]}", "rule": rule, "subject": NET[:12], "severity": severity,
             "status": status, "assignee": owner.admin_id if rule == "network" else None}))
        db.execute(text("INSERT INTO security_incident_activity (incident_id, kind, note, admin_id) VALUES (:id, 'note', :note, :admin)"),
                   {"id": ids[-1], "note": f"Notiz {rule}", "admin": owner.admin_id})
    for statement in module.MERGE_STATEMENTS:
        db.execute(text(statement))
    rows = _open(db)
    assert [row["id"] for row in rows] == [ids[0]]
    kept = rows[0]
    assert sorted(kept["rules"]) == ["network", "spraying"] and kept["severity"] == "critical" and kept["status"] == "in_progress"
    assert kept["assignee_admin_id"] == owner.admin_id and kept["trigger_count"] == 4
    notes = list(db.scalars(text("SELECT note FROM security_incident_activity WHERE incident_id = :id AND kind = 'note' ORDER BY id"), {"id": ids[0]}))
    assert notes == ["Notiz spraying", "Notiz network"]
    merged = db.execute(text("SELECT from_value, to_value FROM security_incident_activity WHERE incident_id = :id AND kind = 'merged'"), {"id": ids[0]}).one()
    assert merged.from_value == f"INC-{ids[1]:04d}" and merged.to_value == "network"


# ── Rechte ───────────────────────────────────────────────────────────────────────────────

ACTIONS = (("notify-tenants", {"tenant_ids": [str(uuid.uuid4())]}), ("revoke-device", {"device_id": None}),
           ("end-admin-sessions", {}), ("self-confirm", {}))


def test_actions_need_owner_and_step_up(db):
    incidents.correlate(db, [_threat("admin_mfa", "1")])
    incident_id = _open(db)[0]["id"]
    support, _ = _admin(db, "support")
    client = _client(db, support)
    assert client.get(f"/api/admin/auth-security/incidents/{incident_id}/devices").status_code == 403
    for path, body in ACTIONS:
        assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/{path}", json=body).status_code == 403, path
    owner, _ = _admin(db)
    client = _client(db, owner, step_up=False)
    # Wirkung auf Konten/Zugänge (Mandanten informieren, Widerrufen, Sessions beenden): weiterhin Passkey
    for path, body in ACTIONS:
        if path == "self-confirm":
            continue
        response = client.post(f"/api/admin/auth-security/incidents/{incident_id}/{path}", json=body)
        assert response.status_code == 403 and response.json()["detail"]["code"] == "admin_step_up_required", path
    # 1.12: «Das war ich» ohne Passkey - fachlich geprüft (fremder Vorfall: 409), kein step_up_required
    response = client.post(f"/api/admin/auth-security/incidents/{incident_id}/self-confirm", json={})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "not_own"


def test_self_confirm_without_step_up_closes_own_incident_with_audit(db):
    """1.12: der betroffene Admin bestätigt die eigene Anmeldung ohne erneuten Passkey."""
    target, _row = _admin(db)
    incidents.correlate(db, [_threat("admin_new_device", str(target.admin_id))])
    incident_id = _open(db)[0]["id"]
    own = _client(db, target, step_up=False)
    response = own.post(f"/api/admin/auth-security/incidents/{incident_id}/self-confirm", json={})
    assert response.status_code == 200, response.text
    assert response.json()["closed"] is True
    audit = _audit(db, "admin.security_incident_self_confirmed")[-1]
    assert audit["details"]["incident"] == incident_id and audit["details"]["to"] == "false_positive"


# ── Mandanten informieren ────────────────────────────────────────────────────────────────


def test_notify_tenants_sends_only_own_figures_to_tenant_admins(db):
    club = make_tenant(db, f"Verein A {uuid.uuid4().hex[:4]}")
    other = make_tenant(db, f"Verein B {uuid.uuid4().hex[:4]}")
    outsider = make_tenant(db, f"Verein C {uuid.uuid4().hex[:4]}")
    admin_a = make_app_user(db, f"adm-a-{uuid.uuid4().hex[:6]}@example.com", tenant_id=club.id, role_code="admin")
    reader_a = make_app_user(db, f"rd-a-{uuid.uuid4().hex[:6]}@example.com", tenant_id=club.id, role_code="reader")
    admin_b = make_app_user(db, f"adm-b-{uuid.uuid4().hex[:6]}@example.com", tenant_id=other.id, role_code="admin")
    for index in range(3):
        _failure(db, subject=f"{index:x}" * 32, tenant_id=club.id)
    for index in range(5):
        _failure(db, subject=f"{index + 5:x}" * 32, tenant_id=other.id)
    incidents.correlate(db, [_threat("cross_tenant")])
    incident_id = _open(db)[0]["id"]
    owner, _ = _admin(db)
    client = _client(db, owner)

    detail = client.get(f"/api/admin/auth-security/incidents/{incident_id}").json()
    names = {item["name"] for item in detail["actions"]["notify_tenants"]}
    assert names == {club.name, other.name}
    assert detail["actions"]["revoke_device"] is None and detail["actions"]["end_admin_sessions"] is False

    # unbeteiligter Mandant: abgelehnt, nichts verschickt
    response = client.post(f"/api/admin/auth-security/incidents/{incident_id}/notify-tenants", json={"tenant_ids": [str(outsider.public_id)]})
    assert response.status_code == 409
    response = client.post(f"/api/admin/auth-security/incidents/{incident_id}/notify-tenants", json={"tenant_ids": [str(club.public_id)]})
    assert response.status_code == 200, response.text
    rows = db.execute(text("SELECT recipient_id, tenant_id, kind, payload FROM notification WHERE kind = 'security.incident_notice'")).mappings().all()
    assert [row["recipient_id"] for row in rows] == [admin_a.id]
    assert reader_a.id not in [row["recipient_id"] for row in rows] and admin_b.id not in [row["recipient_id"] for row in rows]
    payload = rows[0]["payload"]
    assert payload["failures"] == 3 and payload["accounts"] == 3 and payload["incident"] == f"INC-{incident_id:04d}"
    assert NET[:12] not in str(payload) and other.name not in str(payload)
    assert "tenant_notified" in _kinds(db, incident_id)
    audit = _audit(db, "admin.security_incident_tenants_notified")
    assert audit[-1]["tenant_id"] == club.id and audit[-1]["details"]["recipients"] == 1
    # zweimal informieren: keine zweite Mail an dieselbe Person
    client.post(f"/api/admin/auth-security/incidents/{incident_id}/notify-tenants", json={"tenant_ids": [str(club.public_id)]})
    assert db.scalar(text("SELECT count(*) FROM notification WHERE kind = 'security.incident_notice'")) == 1
    assert _kinds(db, incident_id).count("tenant_notified") == 1

    # Mailtext: eigene Zahlen, Zeitraum, keine Pseudonyme
    mail = render(group="security.incident_notice", lang="de", items=[{**payload, "kind": "security.incident_notice",
                  "start": datetime.fromisoformat(payload["start"]), "end": datetime.fromisoformat(payload["end"])}],
                  recipient_name="Anna", tenant_name=club.name, base_url="https://app.example.com", can_login=True)
    assert "3 fehlgeschlagene Versuche" in mail.text and "3 betroffene Konten" in mail.text and f"INC-{incident_id:04d}" in mail.text
    assert NET[:12] not in mail.html and other.name not in mail.html


# ── Gerät widerrufen ─────────────────────────────────────────────────────────────────────


def _device(db, user, device_hash: str) -> uuid.UUID:
    return db.scalar(text(
        "INSERT INTO auth_known_device (tenant_id, user_id, device_hash, user_agent_family, last_country) "
        "VALUES (:tenant, :user, :hash, 'Firefox · Linux', 'CH') RETURNING public_id"), {"tenant": user.tenant_id, "user": user.id, "hash": device_hash})


def test_revoke_trusted_device_of_the_attacked_account(db):
    club = make_tenant(db, f"Verein {uuid.uuid4().hex[:4]}")
    user = make_app_user(db, f"victim-{uuid.uuid4().hex[:6]}@example.com", tenant_id=club.id)
    stranger = make_app_user(db, f"other-{uuid.uuid4().hex[:6]}@example.com", tenant_id=club.id)
    subject = "c0ffee" * 6
    phone = _device(db, user, "d1" * 16)
    laptop = _device(db, user, "d2" * 16)
    foreign = _device(db, stranger, "d3" * 16)
    device_row = db.scalar(text("SELECT id FROM auth_known_device WHERE public_id = :id"), {"id": phone})
    session_id = db.scalar(text("INSERT INTO auth_session (tenant_id, user_id, device_id, expires_at) VALUES (:t, :u, :d, now() + interval '1 day') RETURNING id"),
                           {"t": club.id, "u": user.id, "d": device_row})
    _failure(db, subject=subject, tenant_id=club.id)
    _failure(db, subject=subject, tenant_id=club.id, user_id=user.id, outcome="success", event_type="login.success", device_hash="d1" * 16)
    incidents.correlate(db, [_threat("account_attack", subject[:12])])
    incident_id = _open(db)[0]["id"]
    owner, _ = _admin(db)
    client = _client(db, owner)

    devices = client.get(f"/api/admin/auth-security/incidents/{incident_id}/devices").json()
    assert devices["kind"] == "device"
    by_id = {item["id"]: item for item in devices["items"]}
    assert set(by_id) == {str(phone), str(laptop)} and by_id[str(phone)]["seen_in_incident"] is True
    assert user.email not in str(devices) and user.display_name not in str(devices)

    # Gerät eines anderen Kontos: wie nicht vorhanden
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/revoke-device", json={"device_id": str(foreign)}).status_code == 404
    response = client.post(f"/api/admin/auth-security/incidents/{incident_id}/revoke-device", json={"device_id": str(phone)})
    assert response.status_code == 200, response.text
    assert db.scalar(text("SELECT revoked_at IS NOT NULL FROM auth_known_device WHERE public_id = :id"), {"id": phone})
    assert db.scalar(text("SELECT revoked_at IS NULL FROM auth_known_device WHERE public_id = :id"), {"id": laptop})
    assert db.scalar(text("SELECT revoked_reason FROM auth_session WHERE id = :id"), {"id": session_id}) == "incident_device_revoked"
    assert _audit(db, "admin.security_incident_device_revoked")[-1]["tenant_id"] == club.id
    # alle übrigen
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/revoke-device", json={"device_id": None}).status_code == 200
    assert db.scalar(text("SELECT count(*) FROM auth_known_device WHERE user_id = :u AND revoked_at IS NULL"), {"u": user.id}) == 0
    assert db.scalar(text("SELECT count(*) FROM auth_known_device WHERE user_id = :u AND revoked_at IS NULL"), {"u": stranger.id}) == 1
    assert _kinds(db, incident_id).count("device_revoked") == 2


def test_account_incident_offers_devices_of_tenant_account_and_admin_with_same_address(db):
    """Gleiche Login-Adresse als Vereinskonto und als Plattform-Admin: beide Konten anbieten. Fremde
    IDs (anderes Konto, anderer Verein, anderer Admin) bleiben wie nicht vorhanden."""
    club = make_tenant(db, f"Verein {uuid.uuid4().hex[:4]}")
    other_club = make_tenant(db, f"Fremd {uuid.uuid4().hex[:4]}")
    user = make_app_user(db, f"both-{uuid.uuid4().hex[:6]}@example.com", tenant_id=club.id)
    outsider = make_app_user(db, f"out-{uuid.uuid4().hex[:6]}@example.com", tenant_id=other_club.id)
    owner, _ = _admin(db)
    twin, _twin_row = _admin(db)
    stranger_admin, _ = _admin(db)

    def passkey(admin_id: int) -> uuid.UUID:
        return db.scalar(text(
            "INSERT INTO user_mfa_factor (platform_admin_id, factor_type, label, webauthn_credential_id) VALUES (:a, 'webauthn', NULL, :cred) RETURNING public_id"),
            {"a": admin_id, "cred": f"cred-{uuid.uuid4().hex}"})

    subject = "beef01" * 6
    phone = _device(db, user, "e1" * 16)
    foreign_device = _device(db, outsider, "e2" * 16)
    twin_key, twin_spare = passkey(twin.admin_id), passkey(twin.admin_id)
    foreign_key = passkey(stranger_admin.admin_id)
    passkey(stranger_admin.admin_id)
    _failure(db, subject=subject, tenant_id=club.id, user_id=user.id, outcome="success", event_type="login.success", device_hash="e1" * 16)
    db.execute(
        text("INSERT INTO auth_event (event_type, outcome, actor_kind, platform_admin_id, subject_hash, src_net_hash, ts) "
             "VALUES ('login.password', 'failure', 'admin', :admin, :subject, :net, now() - interval '1 minute')"),
        {"admin": twin.admin_id, "subject": subject, "net": NET},
    )
    incidents.correlate(db, [_threat("account_attack", subject[:12])])
    incident_id = _open(db)[0]["id"]
    client = _client(db, owner)
    base = f"/api/admin/auth-security/incidents/{incident_id}"

    devices = client.get(f"{base}/devices").json()
    assert devices["kind"] == "device" and [item["id"] for item in devices["items"]] == [str(phone)]
    assert {item["id"] for item in devices["passkeys"]} == {str(twin_key), str(twin_spare)}
    assert user.email not in str(devices) and twin.email not in str(devices)

    # fremde IDs: Gerät eines anderen Vereins, Passkey eines anderen Admins, erfundene ID
    for foreign in (foreign_device, foreign_key, uuid.uuid4()):
        assert client.post(f"{base}/revoke-device", json={"device_id": str(foreign)}).status_code == 404
    assert db.scalar(text("SELECT revoked_at IS NULL FROM auth_known_device WHERE public_id = :id"), {"id": foreign_device})
    assert db.scalar(text("SELECT locked_at IS NULL FROM user_mfa_factor WHERE public_id = :id"), {"id": foreign_key})

    # Passkey des Admins mit derselben Adresse sperren, Audit ohne Mandant
    response = client.post(f"{base}/revoke-device", json={"device_id": str(twin_key)})
    assert response.status_code == 200 and response.json() == {"kind": "passkey", "count": 1}
    assert db.scalar(text("SELECT locked_at IS NOT NULL FROM user_mfa_factor WHERE public_id = :id"), {"id": twin_key})
    last = _audit(db, "admin.security_incident_device_revoked")[-1]
    assert last["tenant_id"] is None and last["entity_id"] == twin.admin_id
    # der letzte nutzbare Passkey bleibt auch auf diesem Weg
    assert client.post(f"{base}/revoke-device", json={"device_id": str(twin_spare)}).json()["detail"]["code"] == "last_passkey"
    # «alle» trifft nur die Geräte des Vereinskontos, nie Passkeys
    assert client.post(f"{base}/revoke-device", json={"device_id": None}).json() == {"kind": "device", "count": 1}
    assert db.scalar(text("SELECT locked_at IS NULL FROM user_mfa_factor WHERE public_id = :id"), {"id": twin_spare})
    assert db.scalar(text("SELECT revoked_at IS NULL FROM auth_known_device WHERE public_id = :id"), {"id": foreign_device})
    assert _audit(db, "admin.security_incident_device_revoked")[-1]["tenant_id"] == club.id


def test_passkey_labels_of_other_admins_stay_hidden(db):
    """Security-Review 1.7, H2: Die frei gewählte Bezeichnung eines Passkeys kann Namen oder Adressen
    enthalten. Andere Owner sehen nur die laufende Nummer, der Besitzer selbst seine Bezeichnung."""
    owner, _ = _admin(db)
    target, _target_row = _admin(db)
    secret = "Annas iPhone anna@example.org"
    for index, label in enumerate((secret, None)):
        db.execute(text(
            "INSERT INTO user_mfa_factor (platform_admin_id, factor_type, label, webauthn_credential_id, created_at) "
            "VALUES (:a, 'webauthn', :label, :cred, now() - make_interval(mins => :age))"),
            {"a": target.admin_id, "label": label, "cred": f"cred-{uuid.uuid4().hex}", "age": 10 - index})
    incidents.correlate(db, [_threat("admin_new_device", str(target.admin_id))])
    incident_id = _open(db)[0]["id"]
    path = f"/api/admin/auth-security/incidents/{incident_id}/devices"

    foreign = _client(db, owner).get(path)
    assert foreign.status_code == 200 and secret not in foreign.text and "anna@example.org" not in foreign.text
    assert [(item["number"], item["label"]) for item in foreign.json()["items"]] == [(1, None), (2, None)]

    own = _client(db, target).get(path).json()
    assert [(item["number"], item["label"]) for item in own["items"]] == [(1, secret), (2, None)]
    # gleiche IDs und Reihenfolge für beide: gesperrt wird über die ID, nicht über die Bezeichnung
    assert [item["id"] for item in own["items"]] == [item["id"] for item in foreign.json()["items"]]


def test_passkey_labels_stay_hidden_in_account_incidents_too(db):
    """Konto-Vorfall mit Plattform-Admin gleicher Login-Adresse: auch die zusätzlichen Passkeys
    kommen für einen anderen Owner ohne Bezeichnung."""
    club = make_tenant(db, f"Verein {uuid.uuid4().hex[:4]}")
    user = make_app_user(db, f"twin-{uuid.uuid4().hex[:6]}@example.com", tenant_id=club.id)
    owner, _ = _admin(db)
    twin, _twin_row = _admin(db)
    secret = "Büro-Schlüssel Müller"
    db.execute(text("INSERT INTO user_mfa_factor (platform_admin_id, factor_type, label, webauthn_credential_id) VALUES (:a, 'webauthn', :label, :cred)"),
               {"a": twin.admin_id, "label": secret, "cred": f"cred-{uuid.uuid4().hex}"})
    subject = "abcd12" * 6
    _device(db, user, "f1" * 16)
    _failure(db, subject=subject, tenant_id=club.id, user_id=user.id, outcome="success", event_type="login.success", device_hash="f1" * 16)
    db.execute(
        text("INSERT INTO auth_event (event_type, outcome, actor_kind, platform_admin_id, subject_hash, src_net_hash, ts) "
             "VALUES ('login.password', 'failure', 'admin', :admin, :subject, :net, now() - interval '1 minute')"),
        {"admin": twin.admin_id, "subject": subject, "net": NET},
    )
    incidents.correlate(db, [_threat("account_attack", subject[:12])])
    path = f"/api/admin/auth-security/incidents/{_open(db)[0]['id']}/devices"
    foreign = _client(db, owner).get(path)
    assert secret not in foreign.text and [(item["number"], item["label"]) for item in foreign.json()["passkeys"]] == [(1, None)]
    assert _client(db, twin).get(path).json()["passkeys"][0]["label"] == secret


def test_self_confirm_closes_only_the_own_rule_of_a_bundled_incident(db):
    target, _row = _admin(db)
    seen = datetime.now(UTC) - timedelta(minutes=5)
    incidents.correlate(db, [_threat("admin_new_device", str(target.admin_id), last_at=seen),
                             _threat("admin_mfa", str(target.admin_id), "critical", last_at=seen)])
    incident_id = _open(db)[0]["id"]
    own = _client(db, target)
    assert own.get(f"/api/admin/auth-security/incidents/{incident_id}").json()["actions"]["self_confirm"] is True
    response = own.post(f"/api/admin/auth-security/incidents/{incident_id}/self-confirm", json={})
    assert response.status_code == 200 and response.json()["closed"] is False
    row = _open(db)[0]
    # der Vorfall bleibt offen, nur die bestätigte Regel fällt weg
    assert row["id"] == incident_id and row["status"] == "new" and row["rules"] == ["admin_mfa"]
    assert row["rule"] == "admin_mfa" and row["rule_key"] == f"auth:admin_mfa:{target.admin_id}" and row["severity"] == "critical"
    assert "self_confirmed" in _kinds(db, incident_id) and "status" not in _kinds(db, incident_id)
    audit = _audit(db, "admin.security_incident_self_confirmed")[-1]["details"]
    assert audit["rule"] == "admin_new_device" and audit["closed"] is False
    # ohne die eigene Regel gibt es nichts mehr zu bestätigen
    detail = own.get(f"/api/admin/auth-security/incidents/{incident_id}").json()
    assert detail["actions"]["self_confirm"] is False and detail["rules"] == ["admin_mfa"]
    again = own.post(f"/api/admin/auth-security/incidents/{incident_id}/self-confirm", json={})
    assert again.status_code == 409 and again.json()["detail"]["code"] == "not_confirmable"
    # dieselbe Anmeldung hängt die Regel nicht wieder an, eine neuere schon
    incidents.correlate(db, [_threat("admin_new_device", str(target.admin_id), last_at=seen),
                             _threat("admin_mfa", str(target.admin_id), "critical", last_at=seen)])
    assert _open(db)[0]["rules"] == ["admin_mfa"]
    incidents.correlate(db, [_threat("admin_new_device", str(target.admin_id), last_at=datetime.now(UTC) + timedelta(seconds=5)),
                             _threat("admin_mfa", str(target.admin_id), "critical", last_at=seen)])
    assert sorted(_open(db)[0]["rules"]) == ["admin_mfa", "admin_new_device"]


def test_self_confirm_is_rate_limited(db, monkeypatch):
    calls = []
    monkeypatch.setattr(admin_auth_security, "enforce_rate_limit", lambda key, **kwargs: calls.append((key, kwargs)))
    target, _row = _admin(db)
    incidents.correlate(db, [_threat("admin_new_device", str(target.admin_id))])
    incident_id = _open(db)[0]["id"]
    assert _client(db, target).post(f"/api/admin/auth-security/incidents/{incident_id}/self-confirm", json={}).status_code == 200
    assert (f"admin-incident-action:self-confirm:{target.admin_id}", {"limit": 20, "period_seconds": 3600, "fail_open": False}) in calls


def test_admin_incident_locks_passkey_ends_sessions_and_self_confirm(db):
    owner, _owner_row = _admin(db)
    target, target_row = _admin(db)
    passkey = db.scalar(text(
        "INSERT INTO user_mfa_factor (platform_admin_id, factor_type, label, webauthn_credential_id) VALUES (:a, 'webauthn', NULL, :cred) RETURNING public_id"),
        {"a": target.admin_id, "cred": f"cred-{uuid.uuid4().hex}"})
    incidents.correlate(db, [_threat("admin_new_device", str(target.admin_id))])
    incident_id = _open(db)[0]["id"]
    client = _client(db, owner)
    detail = client.get(f"/api/admin/auth-security/incidents/{incident_id}").json()
    assert detail["actions"]["revoke_device"] == "passkey" and detail["actions"]["end_admin_sessions"] is True
    assert detail["actions"]["self_confirm"] is False  # fremder Vorfall
    assert detail["actions"]["end_admin_sessions_self"] is False
    devices = client.get(f"/api/admin/auth-security/incidents/{incident_id}/devices").json()
    assert devices == {"kind": "passkey", "items": [{"id": str(passkey), "number": 1, "label": None, "created_at": devices["items"][0]["created_at"],
                                                      "last_used_at": None, "locked": False}], "passkeys": []}
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/revoke-device", json={"device_id": None}).status_code == 409
    # der letzte nutzbare Passkey bleibt: sonst wäre der Admin bis zum CLI-Reset ausgesperrt
    last = client.post(f"/api/admin/auth-security/incidents/{incident_id}/revoke-device", json={"device_id": str(passkey)})
    assert last.status_code == 409 and last.json()["detail"]["code"] == "last_passkey"
    assert not db.scalar(text("SELECT locked_at IS NOT NULL FROM user_mfa_factor WHERE public_id = :id"), {"id": passkey})
    second = db.scalar(text(
        "INSERT INTO user_mfa_factor (platform_admin_id, factor_type, label, webauthn_credential_id) VALUES (:a, 'webauthn', NULL, :cred) RETURNING public_id"),
        {"a": target.admin_id, "cred": f"cred-{uuid.uuid4().hex}"})
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/revoke-device", json={"device_id": str(passkey)}).status_code == 200
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/revoke-device", json={"device_id": str(second)}).status_code == 409
    assert db.scalar(text("SELECT locked_at IS NOT NULL FROM user_mfa_factor WHERE public_id = :id"), {"id": passkey})
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/revoke-device", json={"device_id": str(passkey)}).status_code == 409

    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/end-admin-sessions", json={}).status_code == 200
    db.refresh(target_row)
    assert target_row.session_revoke_at is not None
    assert _audit(db, "admin.security_incident_admin_sessions_ended")[-1]["entity_id"] == target.admin_id

    # «Das war ich» nur für den betroffenen Admin selbst
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/self-confirm", json={}).status_code == 409
    own = _client(db, target)
    own_actions = own.get(f"/api/admin/auth-security/incidents/{incident_id}").json()["actions"]
    assert own_actions["self_confirm"] is True and own_actions["end_admin_sessions_self"] is True
    confirmed = own.post(f"/api/admin/auth-security/incidents/{incident_id}/self-confirm", json={})
    assert confirmed.status_code == 200 and confirmed.json()["closed"] is True
    row = db.execute(text("SELECT status FROM security_incident WHERE id = :id"), {"id": incident_id}).one()
    assert row.status == "false_positive"
    assert "self_confirmed" in _kinds(db, incident_id)
    assert _audit(db, "admin.security_incident_self_confirmed")
    assert own.post(f"/api/admin/auth-security/incidents/{incident_id}/self-confirm", json={}).status_code == 409
