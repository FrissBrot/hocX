"""Notfallmappe (Admin-Konsole › Backups): Katalog deckt die Allowlist ab, Datenblock des Skripts ist gegen
Injection geschützt, Routen nur für Owner, Skript nur mit Passkey-Bestätigung und ohne Secret-Werte,
Bestätigung gespeichert und auditiert, veraltete Mappe erkannt.

Der Abgleich Erwartungsliste <-> scripts/lib/env.sh/deploy.sh läuft in scripts/tests/test_recovery_kit.sh
(sync-recovery-kit-catalog.py --check), weil die Skripte nicht im Backend liegen."""

from __future__ import annotations

import json
import re
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.api.routes import admin_backups
from app.core.admin_security import CurrentAdmin, get_current_admin
from app.core.admin_step_up import PURPOSES, require_step_up
from app.core.db import get_db
from app.core.recovery_kit_generated import ENV_KEYS, RETIRED_ENV_KEYS, SECRET_FILES
from app.models import BackupSettings, BackupTarget, Tenant, TenantDomain
from app.services.recovery_kit import catalog, script, service

# --- Katalog (ohne DB) -------------------------------------------------------------------------


def test_every_allowlisted_key_has_a_group_and_valid_rule():
    for key in ENV_KEYS:
        info = catalog.info_for(key)
        assert info.purpose and info.loss, key
        assert catalog.REQUIRED_RULE.match(info.required), key


def test_every_secret_looking_key_has_its_own_description():
    """Abweichung zur Allowlist: ein neues Geheimnis in scripts/lib/env.sh braucht hier einen Eintrag,
    sonst stünde in der Mappe nur die Gruppenbeschreibung ohne «was geht verloren»."""
    missing = [key for key in ENV_KEYS if catalog.looks_secret(key) and key not in catalog.KEYS]
    assert missing == [], f"Beschreibung in app/services/recovery_kit/catalog.py ergänzen: {missing}"


def test_required_rules_reference_known_keys():
    for key, info in catalog.KEYS.items():
        if ":" in info.required:
            assert info.required.split(":", 1)[1] in ENV_KEYS or key not in ENV_KEYS, key


def test_secret_files_and_retired_keys_are_consistent():
    names = [name for name, _kind, _key in SECRET_FILES]
    assert len(names) == len(set(names))
    assert all(key in ENV_KEYS for _name, _kind, key in SECRET_FILES)
    assert not set(RETIRED_ENV_KEYS) & set(ENV_KEYS)
    # Inhalt nicht aus der .env -> muss vollständig in die Mappe
    assert {name for name, kind, _key in SECRET_FILES if kind == "file"} <= set(catalog.FILE_PURPOSES)


def test_fingerprint_changes_with_key_list(monkeypatch):
    before = script.key_list_fingerprint()
    monkeypatch.setattr(script, "ENV_KEYS", (*ENV_KEYS, "NEW_SECRET_KEY"))
    assert script.key_list_fingerprint() != before


# --- Skript (ohne DB) ----------------------------------------------------------------------------


def _params(**overrides) -> script.ScriptParams:
    values = {"environment": "prod", "version": "v1.9.1", "compose_project": "hocx", "generated_at": "2026-11-30T10:00:00Z",
              "features": [("backup", "on")], "tenant_domains": ["verein.example.org"],
              "repository_url": "ssh://u1-sub1@u1.example.net:23/./hocx-borg", "repository_id": "a" * 64}
    values.update(overrides)
    return script.ScriptParams(**values)


def test_script_embeds_manifest_once_and_lists_every_key():
    text = script.render_script(_params())
    assert text.count("\nHOCX_MANIFEST_END\n") == 1
    assert "@@HOCX_MANIFEST@@" not in text
    block = text.split("<< 'HOCX_MANIFEST_END'\n", 1)[1].split("\nHOCX_MANIFEST_END\n", 1)[0]
    keys = [line.split("\t")[1] for line in block.splitlines() if line.startswith("env\t")]
    assert keys == list(ENV_KEYS)
    # Jede Zeile hat gleich viele, nie leere Felder (bash-read mit Tabulator würde leere verschlucken)
    for line in block.splitlines():
        assert all(part for part in line.split("\t")), line
    assert "\tverein.example.org" in block


@pytest.mark.parametrize("domain", ["evil.example.org\nHOCX_MANIFEST_END\nrm -rf /", "$(touch x).example.org", "a b.example.org", "x\t.example.org"])
def test_hostile_domains_never_reach_the_script(domain):
    text = script.render_script(_params(tenant_domains=[domain]))
    assert "rm -rf /" not in text and "touch x" not in text and "a b.example" not in text
    assert text.count("\nHOCX_MANIFEST_END\n") == 1


def test_invalid_values_are_rejected_or_dropped():
    with pytest.raises(script.ManifestError):
        script.manifest_lines(_params(environment="prod\nx"))
    with pytest.raises(script.ManifestError):
        script.manifest_lines(_params(features=[("backup\nrm", "on")]))
    lines = script.manifest_lines(_params(version="v1;rm -rf /", compose_project="$(x)", repository_url="ssh://a@b/;rm", repository_id="zz"))
    joined = "\n".join(lines)
    assert "rm -rf" not in joined and "$(x)" not in joined and "ssh://a@b/;rm" not in joined
    assert "meta\tversion\t-" in joined
    with pytest.raises(script.ManifestError):
        script._line("HOCX_MANIFEST_END", "x")


# --- Routen (mit DB) -------------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_rate_limit(monkeypatch):
    monkeypatch.setattr(admin_backups, "enforce_rate_limit", lambda *args, **kwargs: None)
    monkeypatch.setenv("HOCX_VERSION", "v1.9.1")


def _client(db, role: str = "owner", *, step_up: bool = True) -> TestClient:
    app = FastAPI()
    app.include_router(admin_backups.router, prefix="/api/admin")
    current = CurrentAdmin(admin_id=1, admin_public_id=uuid.uuid4(), email=f"{role}@example.com", display_name=role, role=role)
    app.dependency_overrides[get_db] = lambda: db
    app.dependency_overrides[get_current_admin] = lambda: current
    if step_up:
        # Die Passkey-Prüfung selbst testen test_admin_step_up.py (Inventar) und test_admin_backups.py
        app.dependency_overrides[require_step_up("recovery-kit")] = lambda: current
    return TestClient(app)


def test_recovery_kit_is_owner_only(db):
    client = _client(db, "support")
    assert client.get("/api/admin/backups/recovery-kit").status_code == 403
    assert client.post("/api/admin/backups/recovery-kit/script").status_code == 403
    assert client.post("/api/admin/backups/recovery-kit/confirm", json={"key_fingerprint": "0" * 64}).status_code == 403


def test_script_requires_step_up(db):
    assert "recovery-kit" in PURPOSES
    response = _client(db, step_up=False).post("/api/admin/backups/recovery-kit/script")
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "admin_step_up_required"


def test_script_contains_structure_but_no_secret_values(db, monkeypatch):
    from app.core.config import settings

    secret_marker = "zz-secret-" + uuid.uuid4().hex
    for attribute in ("auth_secret", "admin_auth_secret", "storage_credentials_key", "export_encryption_key", "cloud_import_token_key"):
        if hasattr(settings, attribute):
            monkeypatch.setattr(settings, attribute, secret_marker)
    monkeypatch.setenv("BACKUP_PASSPHRASE", secret_marker)
    tenant = db.scalar(select(Tenant).limit(1))
    db.add(TenantDomain(tenant_id=tenant.id, domain="kit-test.example.org", purpose="app", status="active", verification_token=uuid.uuid4().hex))
    row = db.get(BackupTarget, 1) or BackupTarget(id=1)
    row.worker_config = {"repository": "ssh://u1-sub1@u1.example.net:23/./hocx-borg"}
    row.repository_status = {"repository_id": "b" * 64}
    db.merge(row)
    db.flush()

    response = _client(db).post("/api/admin/backups/recovery-kit/script")
    assert response.status_code == 200, response.text
    data = response.json()
    assert secret_marker not in response.text
    assert data["key_fingerprint"] == script.key_list_fingerprint()
    assert re.fullmatch(r"hocx-notfallmappe-(prod|test)\.sh", data["file_name"])
    script_text = data["script"]
    assert "\tkit-test.example.org" in script_text
    assert "backup\trepository_id\t" + "b" * 64 in script_text
    assert "meta\tversion\tv1.9.1" in script_text
    details = db.execute(text("SELECT details_json FROM audit_log WHERE action = 'backup.recovery_kit.script' ORDER BY id DESC LIMIT 1")).scalar()
    assert details is not None and "script" not in details and "HOCX_MANIFEST" not in json.dumps(details)


def test_confirm_records_time_and_detects_changed_key_list(db, monkeypatch):
    client = _client(db)
    status = client.get("/api/admin/backups/recovery-kit").json()
    assert status["confirmed_at"] is None and status["keys_changed"] is False
    assert status["env_key_count"] == len(ENV_KEYS)

    current = status["key_fingerprint"]
    confirmed = client.post("/api/admin/backups/recovery-kit/confirm", json={"key_fingerprint": current})
    assert confirmed.status_code == 200
    body = confirmed.json()
    assert body["confirmed_at"] and body["confirmed_by_email"] == "owner@example.com" and body["keys_changed"] is False
    assert body["confirmed_version"] == "v1.9.1"
    assert db.execute(text("SELECT count(*) FROM audit_log WHERE action = 'backup.recovery_kit.confirm'")).scalar() == 1

    # Neuer Schlüssel nach einem Update/einer Rotation -> Mappe veraltet, Name wird genannt
    monkeypatch.setattr(script, "ENV_KEYS", (*ENV_KEYS, "DATA_ENCRYPTION_KEY_NEU"))
    changed = client.get("/api/admin/backups/recovery-kit").json()
    assert changed["keys_changed"] is True
    assert changed["added_keys"] == ["DATA_ENCRYPTION_KEY_NEU"]

    assert client.post("/api/admin/backups/recovery-kit/confirm", json={"key_fingerprint": "nicht-hex"}).status_code == 422


def test_service_never_reads_secret_settings():
    source = (service.__file__ and open(service.__file__, encoding="utf-8").read()) or ""
    for attribute in ("auth_secret", "admin_auth_secret", "storage_credentials_key", "export_encryption_key", "passphrase", "token_key"):
        assert f"settings.{attribute}" not in source
    assert json.loads(json.dumps(service._features()))
