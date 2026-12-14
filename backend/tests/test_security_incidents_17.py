"""Sicherheitsbereich 1.6 (Plan 2026-11-23, Abschnitt «Vorfälle und Lagebild»): Bündelung der
Alarmregeln zu Vorfällen, Rechte (nur owner), Passkey-Pflicht, Audit, Aufbewahrung, Mitlöschen mit
dem Mandanten und Lagebild.

Passkey-Bestätigungen sind wie in test_security_admin_16.py per Override erfüllt; der eigene Test
``test_incident_mutations_need_step_up`` prüft die Pflicht ohne Override."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.api.routes import admin_auth_security
from app.auth_security import blocks, incidents, read_service, situation
from app.auth_security.threats import Threat
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.admin_step_up import PURPOSES, require_step_up
from app.core.db import get_db
from app.core.redis_client import get_redis_sync
from app.models import PlatformAdmin
from tests.factories import make_tenant

NET = "abc123def4567890"


# Die Vorbereitung leert security_incident - das darf die Laufzeitrolle seit 0370 (M18) nicht mehr.
pytestmark = pytest.mark.owner_setup(reason="Vorbereitung löscht security_incident (append-only für hocx_app, 0370)")

@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    client = get_redis_sync()
    for key in client.scan_iter("authblock:*"):
        client.delete(key)
    monkeypatch.setattr(read_service, "_alerts_cache", None)
    situation.clear_cache()
    yield
    for key in client.scan_iter("authblock:*"):
        client.delete(key)


@pytest.fixture(autouse=True)
def _no_other_incidents(db):
    # Vorfälle aus anderen Tests/Monitor-Läufen stören die Zähler (Testtransaktion, wird zurückgerollt)
    # Hält eine liegengebliebene Verbindung eines anderen Tests noch Zeilensperren, scheitert die
    # Vorbereitung nach kurzer Zeit mit klarer Meldung statt den ganzen Lauf anzuhalten (R-19).
    db.execute(text("SET LOCAL lock_timeout = '15s'"))
    db.execute(text("DELETE FROM security_incident"))
    db.execute(text("SET LOCAL lock_timeout = 0"))


def _admin(db, role: str = "owner") -> CurrentAdmin:
    admin = PlatformAdmin(email=f"s17-{uuid.uuid4().hex[:8]}@example.com", password_hash="x", display_name=f"Admin {role} {uuid.uuid4().hex[:4]}", role=role)
    db.add(admin)
    db.flush()
    return CurrentAdmin(admin_id=admin.id, admin_public_id=admin.public_id, email=admin.email, display_name=admin.display_name, role=role)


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


def _incident(db, key="auth:spraying:" + NET[:12]):
    return db.execute(text("SELECT * FROM security_incident WHERE rule_key = :key ORDER BY id DESC LIMIT 1"), {"key": key}).mappings().first()


def _kinds(db, incident_id: int) -> list[str]:
    return list(db.scalars(text("SELECT kind FROM security_incident_activity WHERE incident_id = :id ORDER BY created_at, id"), {"id": incident_id}))


def _audit(db, action: str) -> list[dict]:
    return [dict(row) for row in db.execute(
        text("SELECT details_json AS details, entity_type, entity_id FROM audit_log WHERE action = :action ORDER BY id"), {"action": action}
    ).mappings()]


# ── Bündelung ────────────────────────────────────────────────────────────────────────────


def test_one_open_incident_per_rule_key_with_clear_retrigger_and_escalation(db):
    first = datetime.now(UTC) - timedelta(minutes=10)
    assert incidents.correlate(db, [_threat(last_at=first)])["created"] == 1
    # gleicher Schlüssel: gebündelt, kein zweiter Vorfall
    result = incidents.correlate(db, [_threat(last_at=first + timedelta(minutes=2))])
    assert result == {"created": 0, "bundled": 1, "cleared": 0}
    # anderes Netz: eigener Vorfall (1 Regelschlüssel = 1 Vorfall)
    incidents.correlate(db, [_threat(last_at=first), _threat(subject="ffff00001111")])
    assert db.scalar(text("SELECT count(*) FROM security_incident")) == 2
    # abgeklungen: bleibt offen, Zeitleiste «cleared»
    incidents.correlate(db, [])
    row = _incident(db)
    assert row["status"] == "new" and not row["active"] and row["cleared_at"] is not None
    # erneut ausgelöst und verschärft: derselbe Vorfall
    incidents.correlate(db, [_threat(severity="critical")])
    row = _incident(db)
    assert row["active"] and row["trigger_count"] == 2 and row["severity"] == "critical"
    assert _kinds(db, row["id"]) == ["triggered", "cleared", "retriggered", "escalated"]
    assert db.scalar(text("SELECT count(*) FROM security_incident WHERE rule_key LIKE 'auth:spraying:abc%'")) == 1


def test_closed_incident_reopens_only_with_a_new_event(db):
    owner = _admin(db)
    burst = datetime.now(UTC) - timedelta(minutes=5)
    incidents.correlate(db, [_threat(last_at=burst)])
    row = _incident(db)
    incidents.set_status(db, row["id"], "resolved", admin_id=owner.admin_id)
    # derselbe Ausbruch (Ereignis vor dem Abschluss) eröffnet keinen neuen Vorfall
    incidents.correlate(db, [_threat(last_at=burst)])
    assert db.scalar(text("SELECT count(*) FROM security_incident")) == 1
    # neues Ereignis nach dem Abschluss: neuer Vorfall
    incidents.correlate(db, [_threat(last_at=datetime.now(UTC) + timedelta(seconds=1))])
    assert db.scalar(text("SELECT count(*) FROM security_incident")) == 2
    # Wiederöffnen des alten geht jetzt nicht (genau ein offener je Schlüssel)
    with pytest.raises(incidents.IncidentConflict):
        incidents.set_status(db, row["id"], "in_progress", admin_id=owner.admin_id)


def test_monitor_tick_correlates_and_survives_detection_errors(db, monkeypatch):
    from app.services import system_alert_service

    monkeypatch.setattr(system_alert_service, "_auth_threats", lambda db: [_threat()])
    system_alert_service.evaluate_and_notify(db, None)
    assert _incident(db)["status"] == "new"
    # Erkennung fehlgeschlagen (None): Vorfälle klingen nicht scheinbar ab
    monkeypatch.setattr(system_alert_service, "_auth_threats", lambda db: None)
    system_alert_service.evaluate_and_notify(db, None)
    assert _incident(db)["active"]


def test_tenant_rule_links_tenant_and_is_deleted_with_it(db):
    tenant = make_tenant(db, f"Verein {uuid.uuid4().hex[:6]}")
    incidents.correlate(db, [_threat(rule="tenant", subject=str(tenant.id))])
    row = _incident(db, f"auth:tenant:{tenant.id}")
    assert row["tenant_id"] == tenant.id
    db.execute(text("DELETE FROM tenant WHERE id = :id"), {"id": tenant.id})
    assert db.scalar(text("SELECT count(*) FROM security_incident WHERE id = :id"), {"id": row["id"]}) == 0
    assert db.scalar(text("SELECT count(*) FROM security_incident_activity WHERE incident_id = :id"), {"id": row["id"]}) == 0


def test_tenant_rule_without_tenant_creates_no_incident(db):
    incidents.correlate(db, [_threat(rule="tenant", subject="999999999")])
    assert _incident(db, "auth:tenant:999999999") is None


def test_forgotten_account_and_tenant_are_removed_from_incidents(db):
    from app.auth_security import events
    from tests.factories import make_app_user

    tenant = make_tenant(db, f"Verein {uuid.uuid4().hex[:6]}")
    user = make_app_user(db, f"s17-{uuid.uuid4().hex[:6]}@example.com", tenant_id=tenant.id)
    subject = "ab12" * 8
    db.execute(
        text("INSERT INTO auth_event (event_type, outcome, actor_kind, actor_user_id, tenant_id, subject_hash, ts) "
             "VALUES ('login.success', 'success', 'user', :user, :tenant, :subject, now())"),
        {"user": user.id, "tenant": tenant.id, "subject": subject},
    )
    incidents.correlate(db, [_threat(rule="account_attack", subject=subject[:12]), _threat(rule="tenant", subject=str(tenant.id))])
    attack = _incident(db, f"auth:account_attack:{subject[:12]}")
    # Nur für gelöschte Konten (Migration 0370, M18)
    with pytest.raises(DBAPIError):
        nested = db.begin_nested()
        try:
            events.forget_user(db, [user.id])
        finally:
            nested.rollback()
    db.execute(text("UPDATE auth_event SET actor_user_id = :gone WHERE actor_user_id = :user"), {"gone": -user.id, "user": user.id})
    events.forget_user(db, [-user.id])
    anonymised = db.execute(text("SELECT subject, rule_key FROM security_incident WHERE id = :id"), {"id": attack["id"]}).one()
    assert anonymised.subject is None and anonymised.rule_key == f"auth:account_attack:erased-{attack['id']}"
    # Mandantenvorfall auch ohne Verknüpfung (tenant_id) über den Schlüssel
    db.execute(text("UPDATE security_incident SET tenant_id = NULL WHERE rule = 'tenant'"))
    # Nur für gelöschte Mandanten (Migration 0370, M18)
    with pytest.raises(DBAPIError):
        nested = db.begin_nested()
        try:
            events.forget_tenant(db, tenant.id)
        finally:
            nested.rollback()
    db.execute(text("DELETE FROM tenant WHERE id = :id"), {"id": tenant.id})
    events.forget_tenant(db, tenant.id)
    assert _incident(db, f"auth:tenant:{tenant.id}") is None


# ── Aufbewahrung ─────────────────────────────────────────────────────────────────────────


def test_retention_deletes_incidents_365_days_after_last_activity(db):
    incidents.correlate(db, [_threat(), _threat(subject="ffff00001111")])
    old = _incident(db)
    db.execute(
        text("UPDATE security_incident SET updated_at = now() - interval '366 days', last_triggered_at = now() - interval '366 days' WHERE id = :id"),
        {"id": old["id"]},
    )
    assert incidents.purge(db, retention_days=365) == 1
    assert db.scalar(text("SELECT count(*) FROM security_incident")) == 1
    assert db.scalar(text("SELECT count(*) FROM security_incident_activity WHERE incident_id = :id"), {"id": old["id"]}) == 0


def test_retention_job_is_registered():
    from app.core.background_loops import BACKGROUND_LOCK_IDS
    from app.core.job_registry import JOB_DEFINITIONS

    assert BACKGROUND_LOCK_IDS["security_incident_retention"] == 202600071
    assert any(job.name == "security_incident_retention" for job in JOB_DEFINITIONS)


# ── Rechte, Passkey, Audit ───────────────────────────────────────────────────────────────


def test_only_owner_reads_and_changes_incidents(db):
    incidents.correlate(db, [_threat()])
    incident_id = _incident(db)["id"]
    support = _client(db, _admin(db, "support"))
    for path in ("/incidents", "/incidents/stats", f"/incidents/{incident_id}", "/situation"):
        assert support.get(f"/api/admin/auth-security{path}").status_code == 403, path
    for path, body in (("status", {"status": "resolved"}), ("assign", {"admin_id": None}), ("notes", {"note": "x"}),
                       ("block", {"minutes": 5, "reason": "Test"})):
        assert support.post(f"/api/admin/auth-security/incidents/{incident_id}/{path}", json=body).status_code == 403, path
    owner = _client(db, _admin(db))
    assert owner.get(f"/api/admin/auth-security/incidents/{incident_id}").status_code == 200
    assert owner.get("/api/admin/auth-security/incidents/999999999").status_code == 404
    assert owner.get("/api/admin/auth-security/incidents/abc").status_code == 422


def test_incident_mutations_need_step_up(db):
    """Sperre und Datenschutz-Kennzeichen brauchen weiterhin den Passkey (Wirkung auf Zugänge bzw.
    Aufbewahrung); Status, Zuständig und Notizen seit 1.12 nicht mehr (eigener Test unten)."""
    incidents.correlate(db, [_threat()])
    incident_id = _incident(db)["id"]
    client = _client(db, _admin(db), step_up=False)
    for path, body in (("block", {"minutes": 5, "reason": "Test"}), ("privacy-breach", {"privacy_breach": True})):
        response = client.post(f"/api/admin/auth-security/incidents/{incident_id}/{path}", json=body)
        assert response.status_code == 403 and response.json()["detail"]["code"] == "admin_step_up_required", path
    assert _incident(db)["status"] == "new" and not _incident(db)["privacy_breach"]


def _actors(db, action: str) -> list[str]:
    return list(db.scalars(text("SELECT actor_email FROM audit_log WHERE action = :action ORDER BY id"), {"action": action}))


def test_incident_edit_without_step_up_is_audited(db):
    """1.12 (Nutzer-Entscheid): Übernehmen, Zuweisen, Status (in Bearbeitung, erledigt, Fehlalarm,
    wieder öffnen) und Notizen mit der Owner-Session allein - jede Änderung mit Akteur im Audit-Log."""
    owner = _admin(db)
    other = _admin(db)
    incidents.correlate(db, [_threat()])
    incident_id = _incident(db)["id"]
    client = _client(db, owner, step_up=False)
    base = f"/api/admin/auth-security/incidents/{incident_id}"

    assert client.post(f"{base}/assign", json={"admin_id": str(owner.admin_public_id)}).status_code == 200
    assert _incident(db)["status"] == "in_progress"
    assert client.post(f"{base}/assign", json={"admin_id": str(other.admin_public_id)}).status_code == 200
    assert client.post(f"{base}/notes", json={"note": "Hosting-Netz"}).status_code == 201
    assert client.post(f"{base}/status", json={"status": "resolved", "note": "Behoben"}).status_code == 200
    assert client.post(f"{base}/status", json={"status": "in_progress"}).status_code == 200  # wieder öffnen
    assert client.post(f"{base}/status", json={"status": "false_positive"}).status_code == 200
    assert _incident(db)["status"] == "false_positive"

    assert _actors(db, "admin.security_incident_assigned") == [owner.email, owner.email]
    assert _actors(db, "admin.security_incident_note") == [owner.email]
    assert _actors(db, "admin.security_incident_status") == [owner.email] * 3
    transitions = [(row["details"]["from"], row["details"]["to"]) for row in _audit(db, "admin.security_incident_status")]
    assert transitions == [("in_progress", "resolved"), ("resolved", "in_progress"), ("in_progress", "false_positive")]


def test_incident_edit_stays_owner_only_and_unknown_is_404(db):
    """Ohne Passkey bleibt die Rolle: support 403, unbekannter Vorfall 404, nichts geändert."""
    incidents.correlate(db, [_threat()])
    incident_id = _incident(db)["id"]
    support = _client(db, _admin(db, "support"), step_up=False)
    for path, body in (("status", {"status": "resolved"}), ("assign", {"admin_id": None}), ("notes", {"note": "x"}),
                       ("self-confirm", {})):
        assert support.post(f"/api/admin/auth-security/incidents/{incident_id}/{path}", json=body).status_code == 403, path
    owner = _client(db, _admin(db), step_up=False)
    for path, body in (("status", {"status": "resolved"}), ("assign", {"admin_id": None}), ("notes", {"note": "x"})):
        assert owner.post(f"/api/admin/auth-security/incidents/999999999/{path}", json=body).status_code == 404, path
    assert _incident(db)["status"] == "new"
    assert not _audit(db, "admin.security_incident_status") and not _audit(db, "admin.security_incident_note")


def test_incident_edit_is_rate_limited_fail_open(db, monkeypatch):
    calls = []
    monkeypatch.setattr(admin_auth_security, "enforce_rate_limit", lambda key, **kwargs: calls.append((key, kwargs)))
    owner = _admin(db)
    incidents.correlate(db, [_threat()])
    incident_id = _incident(db)["id"]
    client = _client(db, owner, step_up=False)
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/notes", json={"note": "x"}).status_code == 201
    assert (f"admin-incident-action:edit:{owner.admin_id}", {"limit": 120, "period_seconds": 3600, "fail_open": True}) in calls


def test_take_over_status_note_and_audit(db):
    owner = _admin(db)
    other = _admin(db)
    support = _admin(db, "support")
    incidents.correlate(db, [_threat()])
    incident_id = _incident(db)["id"]
    client = _client(db, owner)

    # Übernehmen: zuständig + «In Bearbeitung», Zeitpunkt der Übernahme gesetzt
    response = client.post(f"/api/admin/auth-security/incidents/{incident_id}/assign", json={"admin_id": str(owner.admin_public_id)})
    assert response.status_code == 200, response.text
    row = _incident(db)
    assert row["status"] == "in_progress" and row["assignee_admin_id"] == owner.admin_id and row["acknowledged_at"] is not None
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/assign", json={"admin_id": str(owner.admin_public_id)}).status_code == 409
    # nur aktive owner sind zuweisbar
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/assign", json={"admin_id": str(support.admin_public_id)}).status_code == 404
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/assign", json={"admin_id": str(other.admin_public_id)}).status_code == 200

    note = "Hosting-Netz, beobachte bis 11 Uhr"
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/notes", json={"note": note}).status_code == 201
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/notes", json={"note": "   "}).status_code == 422
    response = client.post(f"/api/admin/auth-security/incidents/{incident_id}/status", json={"status": "false_positive", "note": "Vereinsabend"})
    assert response.status_code == 200, response.text
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/status", json={"status": "false_positive"}).status_code == 409
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/status", json={"status": "kaputt"}).status_code == 422
    # abgeschlossen: keine Zuweisung mehr
    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/assign", json={"admin_id": None}).status_code == 409

    detail = client.get(f"/api/admin/auth-security/incidents/{incident_id}").json()
    assert detail["status"] == "false_positive" and detail["closed_at"]
    assert [item["note"] for item in detail["notes"]] == [note, "Vereinsabend"]
    assert [item["type"] for item in detail["timeline"] if item["kind"] == "activity"] == ["triggered", "assigned", "status", "assigned", "status"]

    assigned = _audit(db, "admin.security_incident_assigned")
    assert len(assigned) == 2 and assigned[0]["details"]["status_changed"] is True and assigned[0]["entity_type"] == "security_incident"
    notes = _audit(db, "admin.security_incident_note")
    assert notes[0]["details"] == {"incident": incident_id, "length": len(note)}
    status = _audit(db, "admin.security_incident_status")
    assert status[0]["details"] == {"incident": incident_id, "from": "in_progress", "to": "false_positive", "with_note": True}
    # Notiztexte stehen nicht im Audit-Log
    assert note not in str(notes + status + assigned) and "Vereinsabend" not in str(status)

    stats = client.get("/api/admin/auth-security/incidents/stats").json()
    assert stats["false_positives"] == 1 and stats["false_positive_rate"] == 1.0 and stats["mtta_seconds"] is not None


def test_list_filters_counts_and_search(db):
    owner = _admin(db)
    incidents.correlate(db, [_threat(), _threat(subject="ffff00001111", severity="critical"), _threat(rule="limiter", subject=None, severity="critical")])
    mine = _incident(db)["id"]
    incidents.assign(db, mine, owner.admin_public_id, admin_id=owner.admin_id)
    client = _client(db, owner)
    body = client.get("/api/admin/auth-security/incidents").json()
    assert body["counts"] == {"open": 3, "new": 2, "in_progress": 1, "closed": 0, "all": 3}
    # kritische zuerst, Verlauf mit 12 Abschnitten
    assert [item["severity"] for item in body["items"]][:2] == ["critical", "critical"] and len(body["items"][0]["spark"]) == 12
    assert client.get("/api/admin/auth-security/incidents?assignee=me").json()["total"] == 1
    assert client.get("/api/admin/auth-security/incidents?assignee=none").json()["total"] == 2
    assert client.get("/api/admin/auth-security/incidents?severity=critical").json()["total"] == 2
    assert client.get("/api/admin/auth-security/incidents?status=new").json()["total"] == 2
    assert client.get("/api/admin/auth-security/incidents?q=ffff0000").json()["total"] == 1
    assert client.get(f"/api/admin/auth-security/incidents?q=INC-{mine:04d}").json()["items"][0]["id"] == mine
    assert client.get("/api/admin/auth-security/incidents?q=limiter").json()["total"] == 1
    assert client.get("/api/admin/auth-security/incidents?q=a%27%20OR").status_code == 422


# ── Detail und Netzsperre ────────────────────────────────────────────────────────────────


def _failure(db, net: str, subject: str, *, tenant_id=None, minutes_ago=1, outcome="failure", reasons=("new_device",)):
    db.execute(
        text(
            "INSERT INTO auth_event (event_type, outcome, actor_kind, subject_hash, src_net_hash, src_country, tenant_id, ts, risk_score, "
            "risk_reasons, details) VALUES ('login.password', :outcome, 'anonymous', :subject, :net, 'NL', :tenant, "
            "now() - make_interval(mins => :ago), 35, :reasons, '{\"weights\": {\"new_device\": 10}}'::jsonb)"
        ),
        {"subject": subject, "net": net, "tenant": tenant_id, "ago": minutes_ago, "outcome": outcome, "reasons": list(reasons)},
    )


def test_detail_shows_facts_participants_and_blocks_the_network(db):
    tenant = make_tenant(db, f"Verein {uuid.uuid4().hex[:6]}")
    net = NET
    for index in range(4):
        _failure(db, net, f"{index:x}" * 32, tenant_id=tenant.id)
    _failure(db, net, "e" * 32, outcome="blocked")
    _failure(db, "9" * 32, "f" * 32)   # anderes Netz: nicht im Vorfall
    incidents.correlate(db, [_threat(subject=net[:12])])
    incident_id = _incident(db, "auth:spraying:" + net[:12])["id"]
    owner = _admin(db)
    client = _client(db, owner)
    detail = client.get(f"/api/admin/auth-security/incidents/{incident_id}").json()
    assert detail["facts"]["failures"] == 4 and detail["facts"]["blocked"] == 1 and detail["facts"]["accounts"] == 5
    assert detail["stage"] == 4 and detail["can_block"] and detail["event_filter"] == {"net": net[:12]}
    assert detail["participants"]["networks"][0]["key"] == net[:12] and len(detail["participants"]["networks"]) == 1
    assert detail["participants"]["tenants"][0]["name"] == tenant.name
    assert detail["reasons"][0] == {"code": "new_device", "count": 5, "weight": 10}
    # nur gekürzte Pseudonyme in der Antwort
    assert net not in str(detail) and "0" * 32 not in str(detail) and "e" * 32 not in str(detail)

    response = client.post(f"/api/admin/auth-security/incidents/{incident_id}/block", json={"minutes": 30, "reason": "Spraying"})
    assert response.status_code == 201, response.text
    block = blocks.get(net)
    assert block.incident_id == incident_id and block.stage == 5
    assert "block" in _kinds(db, incident_id)
    assert _audit(db, "admin.auth_block_set")[-1]["details"]["incident"] == incident_id
    assert client.get(f"/api/admin/auth-security/incidents/{incident_id}").json()["stage"] == 5


def test_admin_incident_ignores_blocks_set_by_that_admin(db):
    owner = _admin(db)
    db.execute(
        text("INSERT INTO auth_event (event_type, outcome, actor_kind, platform_admin_id, ts, details) VALUES "
             "('admin.login.success', 'success', 'admin', :id, now(), '{\"new_device\": true}'::jsonb), "
             "('block.set', 'info', 'admin', :id, now(), '{\"stage\": 5}'::jsonb)"),
        {"id": owner.admin_id},
    )
    incidents.correlate(db, [_threat(rule="admin_new_device", subject=str(owner.admin_id))])
    detail = incidents.detail(db, _incident(db, f"auth:admin_new_device:{owner.admin_id}")["id"])
    assert detail["stage"] == 0 and detail["facts"]["successes"] == 1
    assert all(item.get("event_type") != "block.set" for item in detail["timeline"])


def test_block_only_for_network_incidents(db):
    incidents.correlate(db, [_threat(rule="limiter", subject=None, severity="critical")])
    incident_id = _incident(db, "auth:limiter")["id"]
    response = _client(db, _admin(db)).post(f"/api/admin/auth-security/incidents/{incident_id}/block", json={"minutes": 5, "reason": "Test"})
    assert response.status_code == 409 and response.json()["detail"]["code"] == "no_network"


# ── Lagebild ─────────────────────────────────────────────────────────────────────────────


def test_situation_with_real_counts_and_posture(db, monkeypatch):
    _failure(db, NET, "a" * 32)
    client = _client(db, _admin(db))
    monkeypatch.setattr(read_service, "_detect", lambda db: ([], {}))
    body = client.get("/api/admin/auth-security/situation?range=24h").json()
    assert body["posture"]["level"] == "calm"
    assert len(body["points"]) == 48 and body["bucket_minutes"] == 30
    assert body["totals"]["failures"] >= 1 and sum(cell["count"] for cell in body["heatmap"]) >= 1
    assert any(country["code"] == "NL" for country in body["countries"])
    assert all(len(item["net"]) == 12 for item in body["networks"])
    assert len(client.get("/api/admin/auth-security/situation?range=7d").json()["points"]) == 56
    assert client.get("/api/admin/auth-security/situation?range=30d").status_code == 422

    situation.clear_cache()
    incidents.correlate(db, [_threat(severity="critical")])
    body = client.get("/api/admin/auth-security/situation?range=24h").json()
    assert body["posture"]["level"] == "attack" and body["markers"][0]["severity"] == "critical"
    situation.clear_cache()
    monkeypatch.setattr(read_service, "_detect", lambda db: ([{"rule": "stuffing"}], {}))
    assert client.get("/api/admin/auth-security/situation?range=24h").json()["posture"]["level"] == "attack_mode"


def test_nav_badge_counts_new_incidents(db):
    from app.services import admin_overview_service

    incidents.correlate(db, [_threat(), _threat(subject="ffff00001111")])
    assert incidents.open_new_count(db) == 2
    admin_overview_service.invalidate_nav_counts()
    assert admin_overview_service.nav_counts(db, owner=True)["security_alerts"] == 2
    admin_overview_service.invalidate_nav_counts()


# ── Kennzeichen «Datenschutzverletzung»: eigene Aufbewahrung (0334, LEG-005 / LOG-001) ────


def _age(db, incident_id: int, days: int, *, marked_days: int | None = None) -> None:
    db.execute(
        text(
            "UPDATE security_incident SET updated_at = now() - make_interval(days => :days), "
            "last_triggered_at = now() - make_interval(days => :days), "
            "privacy_breach_marked_at = CASE WHEN privacy_breach THEN now() - make_interval(days => :marked) ELSE NULL END "
            "WHERE id = :id"
        ),
        {"id": incident_id, "days": days, "marked": marked_days if marked_days is not None else days},
    )


def test_privacy_breach_incidents_survive_the_365_day_retention(db):
    incidents.correlate(db, [_threat(), _threat(subject="ffff00001111")])
    flagged = _incident(db)
    plain = _incident(db, "auth:spraying:ffff00001111")
    incidents.set_privacy_breach(db, flagged["id"], True)
    _age(db, flagged["id"], 366)
    _age(db, plain["id"], 366)

    assert incidents.purge(db, retention_days=365) == 1

    remaining = list(db.scalars(text("SELECT id FROM security_incident")))
    assert remaining == [flagged["id"]]


def test_privacy_breach_incidents_are_kept_at_least_730_days(db):
    incidents.correlate(db, [_threat()])
    flagged = _incident(db)
    incidents.set_privacy_breach(db, flagged["id"], True)

    _age(db, flagged["id"], 729)
    # auch eine kürzer konfigurierte Frist unterschreitet die zwei Jahre nicht
    assert incidents.purge(db, retention_days=365, breach_retention_days=30) == 0
    assert incidents.privacy_breach_retention_days(30) == 730 and incidents.privacy_breach_retention_days(1000) == 1000

    _age(db, flagged["id"], 731)
    assert incidents.purge(db, retention_days=365) == 1


def test_privacy_breach_retention_counts_from_the_marking(db):
    """Spät gekennzeichnet: die zwei Jahre laufen ab der Kennzeichnung, nicht ab dem alten Vorfall."""
    incidents.correlate(db, [_threat()])
    flagged = _incident(db)
    incidents.set_privacy_breach(db, flagged["id"], True)
    _age(db, flagged["id"], 800, marked_days=10)

    assert incidents.purge(db, retention_days=365) == 0


def test_unmarking_returns_the_incident_to_the_normal_retention(db):
    incidents.correlate(db, [_threat()])
    flagged = _incident(db)
    incidents.set_privacy_breach(db, flagged["id"], True)
    incidents.set_privacy_breach(db, flagged["id"], False)
    row = _incident(db)
    assert row["privacy_breach"] is False and row["privacy_breach_marked_at"] is None
    _age(db, flagged["id"], 366)

    assert incidents.purge(db, retention_days=365) == 1


def test_privacy_breach_route_needs_owner_and_passkey_and_is_audited(db):
    incidents.correlate(db, [_threat()])
    incident_id = _incident(db)["id"]
    path = f"/api/admin/auth-security/incidents/{incident_id}/privacy-breach"

    assert _client(db, _admin(db, "support")).post(path, json={"privacy_breach": True}).status_code == 403
    refused = _client(db, _admin(db), step_up=False).post(path, json={"privacy_breach": True})
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "admin_step_up_required"
    assert _incident(db)["privacy_breach"] is False

    owner = _client(db, _admin(db))
    assert owner.post(path, json={"privacy_breach": True}).status_code == 200
    assert owner.post(path, json={"privacy_breach": True}).status_code == 409
    detail = owner.get(f"/api/admin/auth-security/incidents/{incident_id}").json()
    assert detail["privacy_breach"] is True and detail["privacy_breach_marked_at"]
    assert owner.post("/api/admin/auth-security/incidents/999999999/privacy-breach", json={"privacy_breach": True}).status_code == 404
    logged = _audit(db, "admin.security_incident_privacy_breach")
    assert [entry["details"]["privacy_breach"] for entry in logged] == [True]
    assert logged[0]["entity_id"] == incident_id


def test_new_incidents_are_never_flagged_by_default(db):
    incidents.correlate(db, [_threat()])
    row = _incident(db)
    assert row["privacy_breach"] is False and row["privacy_breach_marked_at"] is None


def test_runtime_role_cannot_delete_or_backdate_incidents(db):
    """M18 (0370): hocx_app löscht Vorfälle und Anmeldeereignisse nicht selbst und kann die
    Löschfrist nicht per UPDATE zurückdatieren (Trigger hält die Zeitstempel monoton)."""
    incidents.correlate(db, [_threat(subject="dddd00001111")])
    incident = _incident(db, "auth:spraying:dddd00001111")
    before = db.execute(text("SELECT updated_at, last_triggered_at FROM security_incident WHERE id = :id"), {"id": incident["id"]}).one()
    db.execute(text("SET ROLE hocx_app"))
    try:
        for statement in ("DELETE FROM security_incident WHERE id = :id", "DELETE FROM auth_event WHERE id = :id",
                          "UPDATE auth_event SET outcome = 'success' WHERE id = :id",
                          "DELETE FROM security_incident_activity WHERE incident_id = :id"):
            _denied(db, statement, {"id": incident["id"]})
        db.execute(
            text("UPDATE security_incident SET updated_at = now() - interval '1000 days', "
                 "last_triggered_at = now() - interval '1000 days' WHERE id = :id"),
            {"id": incident["id"]},
        )
        _denied(db, "SELECT hocx_security_incident_purge(30, 730)")
        _denied(db, "SELECT hocx_auth_event_purge(7)")
        _denied(db, "SELECT audit_log_purge(364)")
    finally:
        db.execute(text("RESET ROLE"))
    after = db.execute(text("SELECT updated_at, last_triggered_at FROM security_incident WHERE id = :id"), {"id": incident["id"]}).one()
    assert after.updated_at >= before.updated_at and after.last_triggered_at >= before.last_triggered_at


def _denied(db, statement: str, params: dict | None = None) -> None:
    with pytest.raises(DBAPIError):
        nested = db.begin_nested()
        try:
            db.execute(text(statement), params or {})
        finally:
            nested.rollback()


# ── 1.12: Meldung an die anderen Owner beim Abschliessen ohne Passkey ──────────────────────


@pytest.fixture
def owner_mails(db, monkeypatch):
    from app.notifications import delivery_status, email_transport
    from app.services.notification_settings_service import NotificationSettingsService

    client = get_redis_sync()
    for key in client.scan_iter("incident-closed-notice:*"):
        client.delete(key)
    row = NotificationSettingsService().get_row(db)
    row.email_enabled = True
    row.smtp_host = "smtp.example.com"
    row.email_from_address = "noreply@example.com"
    row.admin_url = "https://admin.example.com"
    db.flush()
    mails: list = []
    email_transport.override_transport(lambda config, email: mails.append(email))
    # incident_notice.deliver speichert den Versandstatus in einer eigenen Session; bei schon
    # committeter Einstellungszeile wartet sie auf die Sperre der offenen Test-Transaktion (Hänger).
    monkeypatch.setattr(delivery_status, "record_success", lambda _db: None)
    monkeypatch.setattr(delivery_status, "record_failure", lambda _db, _exc, **kwargs: None)
    yield mails
    email_transport.override_transport(None)
    for key in client.scan_iter("incident-closed-notice:*"):
        client.delete(key)


def _to(mails: list, admin: CurrentAdmin) -> list:
    return [mail for mail in mails if mail.to == admin.email]


def test_closing_notifies_other_owners_not_the_actor(db, owner_mails):
    actor, other, third = _admin(db), _admin(db), _admin(db)
    support = _admin(db, "support")
    inactive = _admin(db)
    db.query(PlatformAdmin).filter(PlatformAdmin.id == inactive.admin_id).update({"is_active": False})
    incidents.correlate(db, [_threat()])
    incident_id = _incident(db)["id"]
    client = _client(db, actor, step_up=False)

    assert client.post(f"/api/admin/auth-security/incidents/{incident_id}/status", json={"status": "resolved", "note": "geheim"}).status_code == 200
    label = f"INC-{incident_id:04d}"
    for admin in (other, third):
        [mail] = _to(owner_mails, admin)
        assert label in mail.subject and "Erledigt" in mail.subject and actor.display_name in mail.subject
        assert f"https://admin.example.com/admin/security/incidents?incident={incident_id}" in mail.text
        assert actor.display_name in mail.text
        # keine Daten der Betroffenen, keine Notiz
        assert NET[:12] not in mail.text + mail.html and "geheim" not in mail.text + mail.html
    assert _to(owner_mails, actor) == [] and _to(owner_mails, support) == [] and _to(owner_mails, inactive) == []


def test_false_positive_notifies_and_is_debounced_per_close(db, owner_mails):
    from app.auth_security import incident_notice

    actor, other = _admin(db), _admin(db)
    incidents.correlate(db, [_threat()])
    incident_id = _incident(db)["id"]
    client = _client(db, actor, step_up=False)
    base = f"/api/admin/auth-security/incidents/{incident_id}/status"

    assert client.post(base, json={"status": "false_positive"}).status_code == 200
    assert len(_to(owner_mails, other)) == 1 and "Fehlalarm" in _to(owner_mails, other)[0].subject
    # derselbe Abschluss ein zweites Mal (Wiederholung): entprellt, keine zweite Meldung
    assert incident_notice.prepare(db, incident_id=incident_id, status="false_positive", actor_admin_id=actor.admin_id, actor_name="x") is None
    # Wieder öffnen meldet nichts; erneutes Schliessen ist ein neuer Abschluss und meldet wieder (Review M1)
    assert client.post(base, json={"status": "in_progress"}).status_code == 200
    assert len(_to(owner_mails, other)) == 1
    assert client.post(base, json={"status": "false_positive"}).status_code == 200
    assert len(_to(owner_mails, other)) == 2
    # anderer Abschluss-Status (Erledigt) meldet ebenfalls
    assert client.post(base, json={"status": "in_progress"}).status_code == 200
    assert client.post(base, json={"status": "resolved"}).status_code == 200
    assert ["Erledigt" in mail.subject for mail in _to(owner_mails, other)] == [False, False, True]


def test_no_notice_for_new_in_progress_reopen_or_assign(db, owner_mails):
    actor, other = _admin(db), _admin(db)
    incidents.correlate(db, [_threat()])
    incident_id = _incident(db)["id"]
    client = _client(db, actor, step_up=False)
    base = f"/api/admin/auth-security/incidents/{incident_id}"
    assert client.post(f"{base}/assign", json={"admin_id": str(actor.admin_public_id)}).status_code == 200
    assert client.post(f"{base}/status", json={"status": "new"}).status_code == 200
    assert client.post(f"{base}/status", json={"status": "in_progress"}).status_code == 200
    assert client.post(f"{base}/notes", json={"note": "x"}).status_code == 201
    assert _to(owner_mails, other) == []


def test_self_confirm_closing_notifies_other_owners(db, owner_mails):
    target, other = _admin(db), _admin(db)
    incidents.correlate(db, [_threat("admin_new_device", str(target.admin_id))])
    incident_id = db.scalar(text("SELECT id FROM security_incident WHERE 'admin_new_device' = ANY(rules) ORDER BY id DESC LIMIT 1"))
    response = _client(db, target, step_up=False).post(f"/api/admin/auth-security/incidents/{incident_id}/self-confirm", json={})
    assert response.status_code == 200 and response.json()["closed"] is True
    [mail] = _to(owner_mails, other)
    assert "Fehlalarm" in mail.subject and target.display_name in mail.subject
    assert _to(owner_mails, target) == []


def test_without_mail_falls_back_to_ntfy(db, monkeypatch):
    from app.auth_security import incident_notice
    from app.services.notification_settings_service import NotificationSettingsService

    client_redis = get_redis_sync()
    for key in client_redis.scan_iter("incident-closed-notice:*"):
        client_redis.delete(key)
    row = NotificationSettingsService().get_row(db)
    row.email_enabled = False
    row.ntfy_enabled = True
    db.flush()
    delivered: list = []
    monkeypatch.setattr(incident_notice, "deliver", lambda notice: delivered.append(notice))
    actor, _other = _admin(db), _admin(db)
    incidents.correlate(db, [_threat()])
    incident_id = _incident(db)["id"]
    assert _client(db, actor, step_up=False).post(f"/api/admin/auth-security/incidents/{incident_id}/status", json={"status": "resolved"}).status_code == 200
    [notice] = delivered
    assert notice.emails == [] and notice.ntfy is not None
    assert f"INC-{incident_id:04d}" in notice.ntfy.title and notice.ntfy.click == f"/admin/security/incidents?incident={incident_id}"
    for key in client_redis.scan_iter("incident-closed-notice:*"):
        client_redis.delete(key)
