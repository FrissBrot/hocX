"""Register-Betriebsthemen 1.20: F-05 Übergangsschlüssel, TM-06 Offsite-Kopie der Siegel (gegen das
lokale Test-S3), H-01 Wiederherstellungsdauer, TM-17 Auswertung der Messphase."""
from __future__ import annotations

import contextlib
import json
import os
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text

from app.auth_security import dbsc
from app.core import objstore_client
from app.core.config import settings
from app.services import export_crypto, log_chain_notify, log_chain_service, log_offsite_service, recovery_time_service

S3_ENDPOINT = os.environ.get("TEST_S3_ENDPOINT")
requires_s3 = pytest.mark.skipif(not S3_ENDPOINT, reason="TEST_S3_ENDPOINT nicht gesetzt (docker-compose.tests.yml: test-s3)")


# ── F-05: Übergangsschlüssel ──────────────────────────────────────────────────────────────────


def test_storage_credentials_previous_key_decrypts_and_rekeys():
    old, new, foreign = (secrets.token_hex(24) for _ in range(3))
    token = objstore_client.encrypt_credential("geheim", old)
    with pytest.raises(objstore_client.StorageConfigError):
        objstore_client.decrypt_credential(token, new)
    assert objstore_client.decrypt_credential(token, new, old) == "geheim"
    assert objstore_client.credential_needs_rekey(token, new)
    rotated = objstore_client.rekey_credential(token, new, old)
    assert not objstore_client.credential_needs_rekey(rotated, new)
    assert objstore_client.decrypt_credential(rotated, new) == "geheim"
    with pytest.raises(objstore_client.StorageConfigError):
        objstore_client.rekey_credential(objstore_client.encrypt_credential("x", foreign), new, old)


@pytest.mark.owner_setup(reason="rekey-storage läuft im Dienst migrate mit der Eigentümerrolle")
def test_rekey_storage_cli_rotates_profiles(db, monkeypatch):
    from app import secret_rotation_cli

    old, new = secrets.token_hex(24), secrets.token_hex(24)
    name = f"rotation-{uuid.uuid4().hex[:8]}"
    db.execute(text(
        "INSERT INTO storage_profile (name, provider, bucket, access_key_enc, secret_key_enc) VALUES (:n, 's3_compatible', 'b', :a, :s)"
    ), {"n": name, "a": objstore_client.encrypt_credential("AK", old), "s": objstore_client.encrypt_credential("SK", old)})
    db.commit()
    # Nur dieses Profil betrachten: andere Profile der Testdatenbank haben den Testschlüssel
    monkeypatch.setattr(settings, "storage_credentials_key", new)
    monkeypatch.setattr(settings, "storage_credentials_key_previous", old)
    connection = db.connection()

    class _Engine:  # rekey_storage öffnet sonst eine eigene Verbindung
        def begin(self):
            return contextlib.nullcontext(connection)

    engine = _Engine()
    try:
        assert secret_rotation_cli.rekey_storage(check_only=True, engine=engine) in (2, 3)
        secret_rotation_cli.rekey_storage(check_only=False, engine=engine)
        row = db.execute(text("SELECT access_key_enc, secret_key_enc FROM storage_profile WHERE name = :n"), {"n": name}).one()
        assert objstore_client.decrypt_credential(row.access_key_enc, new) == "AK"
        assert objstore_client.decrypt_credential(row.secret_key_enc, new) == "SK"
    finally:
        db.execute(text("DELETE FROM storage_profile WHERE name = :n"), {"n": name})
        db.commit()


def test_export_previous_key_opens_old_exports(tmp_path: Path, monkeypatch):
    old, new = secrets.token_hex(32), secrets.token_hex(32)
    monkeypatch.setattr(settings, "export_encryption_key", old)
    monkeypatch.setattr(settings, "export_encryption_key_previous", "")
    plain = tmp_path / "plain.jsonl"
    plain.write_text('{"a": 1}\n', encoding="utf-8")
    encrypted = tmp_path / "export.hocxenc"
    export_crypto.encrypt_file(plain, encrypted)
    monkeypatch.setattr(settings, "export_encryption_key", new)
    with pytest.raises(export_crypto.ExportDecryptionError):
        export_crypto.decrypt_file(encrypted, tmp_path / "out1")
    monkeypatch.setattr(settings, "export_encryption_key_previous", old)
    export_crypto.decrypt_file(encrypted, tmp_path / "out2")
    assert (tmp_path / "out2").read_text(encoding="utf-8") == '{"a": 1}\n'
    # Neue Exporte nutzen den aktuellen Schlüssel
    fresh = tmp_path / "fresh.hocxenc"
    export_crypto.encrypt_file(plain, fresh)
    monkeypatch.setattr(settings, "export_encryption_key_previous", "")
    export_crypto.decrypt_file(fresh, tmp_path / "out3")


# ── TM-06: signierte Offsite-Kopie ────────────────────────────────────────────────────────────


def test_envelope_signature_detects_tampering():
    key = secrets.token_hex(32)
    seals = [{"seq": 1, "seal_hash": "a" * 64, "prev_hash": "0" * 64}]
    envelope = log_offsite_service.build_envelope("audit_log", seals, now=datetime.now(UTC), raw_key=key)
    public = log_offsite_service.public_key_hex(key)
    assert log_offsite_service.verify_envelope(envelope, public)
    forged = json.loads(json.dumps(envelope))
    forged["seals"][0]["seal_hash"] = "b" * 64
    assert not log_offsite_service.verify_envelope(forged, public)
    assert not log_offsite_service.verify_envelope(envelope, log_offsite_service.public_key_hex(secrets.token_hex(32)))


@pytest.fixture
def offsite(monkeypatch):
    """Offsite-Ziel auf dem lokalen Test-S3 (eigenes Präfix je Test), Meldungen abgefangen."""
    if not S3_ENDPOINT:
        pytest.skip("TEST_S3_ENDPOINT nicht gesetzt")
    prefix = f"test-log-seals-{uuid.uuid4().hex[:10]}"
    for name, value in (
        ("log_offsite_endpoint", S3_ENDPOINT), ("log_offsite_region", "garage"), ("log_offsite_bucket", "hocx-main"),
        ("log_offsite_prefix", prefix), ("log_offsite_access_key", os.environ["TEST_S3_ACCESS_KEY"]),
        ("log_offsite_secret_key", os.environ["TEST_S3_SECRET_KEY"]), ("log_signing_key", secrets.token_hex(32)),
    ):
        monkeypatch.setattr(settings, name, value)
    sent: list[str] = []
    monkeypatch.setattr(log_chain_notify, "notify", lambda db, kind, **kw: sent.append(kind) or True)
    store = log_offsite_service.target()
    yield store, prefix, sent
    for key in store.keys(f"{prefix}/"):
        store.client.delete_object(Bucket=store.bucket, Key=key)


def _reset_state(db) -> None:
    db.execute(text(
        "UPDATE log_offsite_state SET exported_seq = 0, exported_hash = NULL, last_key = NULL, exported_at = NULL, "
        "compared_at = NULL, compare_state = NULL, error_code = NULL, error_at = NULL"
    ))
    db.commit()


@requires_s3
def test_offsite_export_compare_and_verify(db, offsite, capsys):
    from app import log_offsite_cli

    store, prefix, sent = offsite
    _reset_state(db)
    db.execute(text("INSERT INTO audit_log (action, details_json) VALUES ('test.offsite', '{}'::jsonb)"))
    db.commit()
    log_chain_service.seal(db, budget_seconds=30)
    result = log_offsite_service.run_tick(db)
    assert result["exported"]["audit_log"] >= 1
    keys = store.keys(f"{prefix}/audit_log/")
    assert keys and all(key.endswith(".json") for key in keys)
    envelope = json.loads(store.get(keys[-1]))
    assert log_offsite_service.verify_envelope(envelope, log_offsite_service.public_key_hex())
    head = log_chain_service.heads(db)["audit_log"]
    assert envelope["seals"][-1]["seq"] == head["seq"] and envelope["seals"][-1]["seal_hash"] == head["hash"]
    # Keine Inhalte und keine Personendaten im Objekt, nur Siegel-Felder
    assert "test.offsite" not in json.dumps(envelope)
    # Zweiter Lauf ohne neue Siegel: nichts Neues, Objekte bleiben
    assert log_offsite_service.run_tick(db)["exported"]["audit_log"] == 0
    assert store.keys(f"{prefix}/audit_log/") == keys
    # Abgleich (fällig, weil noch nie abgeglichen) ist ok
    state = db.execute(text("SELECT compare_state FROM log_offsite_state WHERE table_name = 'audit_log'")).scalar_one()
    assert state == "ok"
    assert log_offsite_service.status(db)["state"] == "ok"
    # Prüfung von aussen mit dem öffentlichen Schlüssel
    public = log_offsite_service.public_key_hex()
    report = log_offsite_cli._verify_table(db, store, "audit_log", [public])
    problems = {k: v for k, v in report.items() if k not in ("objects", "seals", "versions_unknown") and v}
    assert report["objects"] >= 1 and not problems, report
    wrong = log_offsite_cli._verify_table(db, store, "audit_log", [log_offsite_service.public_key_hex(secrets.token_hex(32))])
    assert wrong["bad_signature"] == wrong["objects"]
    # Vorhandene Objekte werden nicht überschrieben
    assert store.put(keys[-1], b"{}") is False
    assert json.loads(store.get(keys[-1])) == envelope
    capsys.readouterr()
    assert not sent


@requires_s3
def test_offsite_compare_detects_recomputed_chain(db, offsite):
    store, prefix, sent = offsite
    _reset_state(db)
    db.execute(text("INSERT INTO audit_log (action, details_json) VALUES ('test.offsite2', '{}'::jsonb)"))
    db.commit()
    log_chain_service.seal(db, budget_seconds=30)
    log_offsite_service.run_tick(db)
    # Ein signiertes Objekt mit anderem Hash für dasselbe Siegel (wie eine neu berechnete Kette in der DB)
    head = log_chain_service.heads(db)["audit_log"]
    seals = [{"seq": head["seq"], "seal_hash": "c" * 64, "prev_hash": "0" * 64}]
    forged = log_offsite_service.build_envelope("audit_log", seals, now=datetime.now(UTC))
    key = log_offsite_service.object_key("audit_log", head["seq"], head["seq"], "c" * 64)
    store.put(key, log_offsite_service.canonical(forged))
    db.execute(text("UPDATE log_offsite_state SET last_key = :k, compared_at = NULL WHERE table_name = 'audit_log'"), {"k": key})
    db.commit()
    # Wie im job-worker als Laufzeitrolle: Meldung über die schmale DEFINER-Funktion
    db.execute(text("SET ROLE hocx_app"))
    try:
        assert log_offsite_service.compare_table(db, store, "audit_log", now=datetime.now(UTC)) == "mismatch"
    finally:
        db.execute(text("RESET ROLE"))
    assert sent == ["broken"]
    assert log_offsite_service.status(db)["state"] == "mismatch"
    # Neue Siegel werden nicht an eine abweichende Kette angehängt (neu berechnete Kette)
    db.execute(text("UPDATE log_offsite_state SET exported_seq = :s, exported_hash = :h WHERE table_name = 'audit_log'"),
               {"s": head["seq"], "h": "c" * 64})
    db.execute(text("INSERT INTO audit_log (action, details_json) VALUES ('test.offsite3', '{}'::jsonb)"))
    db.commit()
    log_chain_service.seal(db, budget_seconds=30)
    before = store.keys(f"{prefix}/audit_log/")
    assert log_offsite_service.export_table(db, store, "audit_log", now=datetime.now(UTC)) == 0
    assert store.keys(f"{prefix}/audit_log/") == before
    # Wechsel bleibt «mismatch» - keine zweite Meldung bei unverändertem Zustand
    assert sent == ["broken"]


@requires_s3
def test_offsite_compare_flags_missing_and_bad_signature(db, offsite):
    store, prefix, _sent = offsite
    _reset_state(db)
    db.execute(text("UPDATE log_offsite_state SET last_key = :k WHERE table_name = 'auth_event'"), {"k": f"{prefix}/auth_event/fehlt.json"})
    db.commit()
    assert log_offsite_service.compare_table(db, store, "auth_event", now=datetime.now(UTC)) == "missing"
    envelope = log_offsite_service.build_envelope("auth_event", [{"seq": 1, "seal_hash": "d" * 64}], now=datetime.now(UTC))
    envelope["seals"][0]["seal_hash"] = "e" * 64
    key = f"{prefix}/auth_event/falsch.json"
    store.put(key, log_offsite_service.canonical(envelope))
    db.execute(text("UPDATE log_offsite_state SET last_key = :k WHERE table_name = 'auth_event'"), {"k": key})
    db.commit()
    assert log_offsite_service.compare_table(db, store, "auth_event", now=datetime.now(UTC)) == "bad_signature"
    _reset_state(db)


def test_offsite_not_configured_is_quiet(db, monkeypatch):
    monkeypatch.setattr(settings, "log_offsite_endpoint", "")
    monkeypatch.setattr(settings, "log_offsite_bucket", "")
    assert log_offsite_service.run_tick(db) == {"configured": False}
    assert log_offsite_service.status(db)["state"] == "not_configured"


def test_offsite_secrets_only_in_job_worker(monkeypatch):
    from app.core.config import Settings

    monkeypatch.setenv("LOG_SIGNING_KEY", "a" * 64)
    monkeypatch.setenv("LOG_OFFSITE_SECRET_KEY", "geheim")
    found = {}
    for kind in ("job-worker", "backend", "backup-worker"):
        monkeypatch.setenv("HOCX_PROCESS_KIND", kind)
        instance = Settings(_env_file=None)
        instance.apply_process_kind()
        found[kind] = (instance.log_signing_key, instance.log_offsite_secret_key)
    assert found["job-worker"] == ("a" * 64, "geheim")
    assert found["backend"] == ("", "") and found["backup-worker"] == ("", "")


def test_runtime_role_cannot_change_drills_or_clear_chain_state(db):
    from sqlalchemy.exc import DBAPIError

    db.execute(text("SET ROLE hocx_app"))
    try:
        for statement in (
            "DELETE FROM backup_recovery_drill",
            "UPDATE backup_recovery_drill SET duration_seconds = 1",
            "DELETE FROM log_offsite_state",
            "INSERT INTO log_offsite_state (table_name) VALUES ('audit_log')",
            "SELECT hocx_log_chain_report('audit_log', 'anchor_mismatch', '{}'::jsonb)",
        ):
            with pytest.raises(DBAPIError):
                nested = db.begin_nested()
                try:
                    db.execute(text(statement))
                finally:
                    nested.rollback()
    finally:
        db.execute(text("RESET ROLE"))


# ── H-01: Wiederherstellungsdauer ─────────────────────────────────────────────────────────────


def test_recovery_time_states(db, monkeypatch):
    monkeypatch.setattr(settings, "backup_rto_hours", 8)
    monkeypatch.setattr(settings, "backup_drill_interval_days", 365)
    now = datetime.now(UTC)
    before = recovery_time_service.summary(db, now)
    if before["last_drill"] is None:
        assert before["state"] in ("no_drill", "over_target")
    recovery_time_service.record_drill(db, scenario="new_server", started_at=now - timedelta(hours=3), finished_at=now - timedelta(minutes=1),
                                       archive_name="hocx-rp-test", recorded_by="Test", source="deploy_restore")
    data = recovery_time_service.summary(db, now)
    assert data["last_drill"]["scenario"] == "new_server" and data["last_drill"]["duration_seconds"] == 3 * 3600 - 60
    assert data["state"] in ("ok", "over_target")  # over_target nur durch eine Hochrechnung anderer Tests
    recovery_time_service.record_drill(db, scenario="new_server", started_at=now - timedelta(hours=10), finished_at=now)
    assert recovery_time_service.summary(db, now)["state"] == "over_target"
    with pytest.raises(ValueError):
        recovery_time_service.record_drill(db, scenario="new_server", started_at=now, finished_at=now - timedelta(hours=1))
    with pytest.raises(ValueError):
        recovery_time_service.record_drill(db, scenario="mars", started_at=now - timedelta(hours=1), finished_at=now)
    with pytest.raises(ValueError):
        recovery_time_service.record_drill(db, scenario="database", started_at=datetime(2026, 1, 1), finished_at=datetime(2026, 1, 2))


def test_recovery_estimate_needs_full_restore_test():
    assert recovery_time_service.estimate_seconds({"all_objects": True, "duration_seconds": 600, "bytes": 1000}, 3000) == 1800
    assert recovery_time_service.estimate_seconds({"all_objects": False, "duration_seconds": 600, "bytes": 1000}, 3000) is None
    assert recovery_time_service.estimate_seconds(None, 3000) is None


def test_backup_status_contains_recovery_time(db):
    from app.services import backup_admin_service

    status = backup_admin_service.status(db)
    assert status.recovery_time is not None and status.recovery_time.rto_seconds == int(settings.backup_rto_hours * 3600)


def test_record_drill_cli(db, capsys):
    from app.backup import cli

    started = (datetime.now(UTC) - timedelta(hours=2)).isoformat()
    assert cli.main(["record-drill", "--scenario", "database", "--started", started, "--by", "Test"]) == 0
    assert "erfasst" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        cli.main(["record-drill", "--scenario", "database", "--started", "2026-01-01T10:00:00"])


# ── TM-17: Auswertung der Messphase ───────────────────────────────────────────────────────────


def _days(count: int, **values) -> list[dict[str, int]]:
    day = dict.fromkeys(dbsc.METRICS, 0) | values
    return [dict(day) for _ in range(count)] + [dict.fromkeys(dbsc.METRICS, 0) for _ in range(dbsc.READINESS_DAYS - count)]


def test_dbsc_readiness_verdicts():
    assert dbsc.readiness(_days(5, registered=3, refreshed=50), current_mode="monitor")["verdict"] == "collecting"
    assert dbsc.readiness(_days(14, registered=0, refreshed=1), current_mode="monitor")["verdict"] == "too_little_data"
    assert dbsc.readiness(_days(14, registered=2, refreshed=40), current_mode="monitor")["verdict"] == "ready"
    assert dbsc.readiness(_days(14, registered=2, refreshed=40, would_reject=1), current_mode="monitor")["verdict"] == "not_ready"
    # Nur ein Tag mit Messwerten vor 13 Tagen genügt nicht
    sparse = [dict.fromkeys(dbsc.METRICS, 0) for _ in range(dbsc.READINESS_DAYS)]
    sparse[-1] |= {"registered": 50, "refreshed": 500}
    assert dbsc.readiness(sparse, current_mode="monitor")["verdict"] == "collecting"
    assert dbsc.readiness(_days(14, registered=2, refreshed=40), current_mode="enforce")["verdict"] == "enforced"
    assert dbsc.readiness(_days(14, registered=2, refreshed=40), current_mode="off")["verdict"] == "off"


def test_health_checks_include_offsite_and_readiness(db):
    from app.services import system_health_service

    check = system_health_service._check_log_offsite(db, datetime.now(UTC))
    assert check.key == "log_offsite" and check.params["state"] in ("not_configured", "pending", "ok", "behind", "error", "missing", "mismatch")
