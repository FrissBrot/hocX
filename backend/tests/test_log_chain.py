"""Hash-Kette der Sicherheitsprotokolle (1.14, Register TM-06, Migration 0950_log_hash_chain).

Versiegeln und Prüfen, Manipulation als Eigentümerin (Ändern/Löschen) fällt auf, Vergessen und
FK SET NULL lassen die Kette gültig, Grabsteine (Mandant vergessen, Vorfall gelöscht), Fristlöschung,
Restore-Siegel, spät committete Zeilen, Altbestand, Rechte der Laufzeitrolle, Anker aus dem Backup.
Alles in der Testtransaktion (wird zurückgerollt); Manipulationen brauchen die Eigentümerrolle.
"""
from __future__ import annotations

import importlib.util
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.services import log_chain_notify, log_chain_service
from tests.factories import make_app_user, make_tenant

pytestmark = pytest.mark.owner_setup(reason="Manipulationen an versiegelten Zeilen brauchen die Eigentümerrolle")


@pytest.fixture(autouse=True)
def sent(monkeypatch):
    """Meldungen an die Owner abfangen (kein SMTP/ntfy)."""
    calls: list[dict] = []

    def fake(db, kind, **kwargs):
        calls.append({"kind": kind, **kwargs})
        return True

    monkeypatch.setattr(log_chain_notify, "notify", fake)
    return calls


def _audit(db, action: str, **values) -> int:
    columns = {"action": action, "details_json": '{"k": [1, "ä"], "a": null}', **values}
    names = ", ".join(columns)
    params = ", ".join(f"CAST(:{name} AS jsonb)" if name == "details_json" else f":{name}" for name in columns)
    return db.execute(text(f"INSERT INTO audit_log ({names}) VALUES ({params}) RETURNING id"), columns).scalar_one()  # sql-ok: feste Spaltennamen im Test


def _auth_event(db, **values) -> int:
    columns = {"event_type": "login", "outcome": "failure", **values}
    names = ", ".join(columns)
    params = ", ".join(f":{name}" for name in columns)
    return db.execute(text(f"INSERT INTO auth_event ({names}) VALUES ({params}) RETURNING id"), columns).scalar_one()  # sql-ok: feste Spaltennamen im Test


def _incident(db, key: str) -> int:
    incident_id = db.execute(text(
        "INSERT INTO security_incident (rule_key, group_key, rule, rules, severity) VALUES (:k, :g, 'network', ARRAY['network'], 'warning') RETURNING id"
    ), {"k": f"auth:network:{key}", "g": f"key:auth:network:{key}"}).scalar_one()
    db.execute(text("INSERT INTO security_incident_activity (incident_id, kind, to_value, note) VALUES (:i, 'triggered', 'warning', 'Notiz')"),
               {"i": incident_id})
    return incident_id


def _seal(db) -> None:
    log_chain_service.seal(db, budget_seconds=30)


def _full(db) -> dict:
    return db.scalar(text("SELECT hocx_log_verify(true)"))


def _problems(db) -> set[str]:
    return {item["problem"] for item in _full(db)["problems"]}


def _as_replica(db, statement: str, params: dict | None = None) -> None:
    """Wie ein Angreifer mit Eigentümerrechten, der auch Trigger umgeht."""
    db.execute(text("SET LOCAL session_replication_role = replica"))
    try:
        db.execute(text(statement), params or {})
    finally:
        db.execute(text("SET LOCAL session_replication_role = origin"))


def test_seal_and_verify_all_three_tables(db, sent):
    audit_id = _audit(db, "test.chain", actor_email="person@example.com", ip_hash="ip-1")
    event_id = _auth_event(db, subject_hash="ab" * 32, device_hash="dev")
    incident_id = _incident(db, "aaaa00000001")
    _seal(db)
    for table, row_id in (("audit_log", audit_id), ("auth_event", event_id)):
        row = db.execute(text(f"SELECT seal_id, seal_salts, seal_parts FROM {table} WHERE id = :id"), {"id": row_id}).one()  # sql-ok: feste Tabellennamen
        assert row.seal_id is not None and row.seal_parts and len(row.seal_parts) >= 2
    assert db.scalar(text("SELECT seal_id FROM security_incident_activity WHERE incident_id = :i"), {"i": incident_id}) is not None
    result = _full(db)
    assert result["ok"] is True and result["problems"] == []
    heads = log_chain_service.heads(db)
    assert all(head["seq"] >= 1 and len(head["hash"]) == 64 for head in heads.values())
    # Zeitzone der Session ändert keinen Hash (Zeitstempel als Epoche)
    db.execute(text("SET LOCAL TimeZone = 'Pacific/Kiritimati'"))
    assert _full(db)["ok"] is True
    assert sent == []


def test_update_of_sealed_row_is_detected_and_alarms(db, sent):
    row_id = _audit(db, "test.tamper")
    _seal(db)
    db.execute(text("UPDATE audit_log SET action = 'test.harmless' WHERE id = :id"), {"id": row_id})
    result = log_chain_service.verify(db, full=True)
    assert {item["problem"] for item in result["problems"]} == {"digest"}
    assert [call["kind"] for call in sent] == ["broken"]
    incident = db.execute(text("SELECT rule, severity, status FROM security_incident WHERE group_key = 'key:auth:log_chain'")).one()
    assert (incident.rule, incident.severity, incident.status) == ("log_chain", "critical", "new")
    # Zustand bleibt rot; keine zweite Meldung bei der nächsten Prüfung
    log_chain_service.verify(db, full=False)
    assert len(sent) == 1
    assert log_chain_service.status(db)["audit_log"]["ok"] is False
    from app.services.system_health_service import _check_log_chain

    assert _check_log_chain(db, datetime.now(UTC)).status == "critical"


def test_delete_of_sealed_row_is_detected(db):
    row_id = _audit(db, "test.delete")
    _audit(db, "test.keep")
    _seal(db)
    db.execute(text("DELETE FROM audit_log WHERE id = :id"), {"id": row_id})
    assert _problems(db) == {"row_count"}


def test_row_moved_into_other_section_or_inserted_with_seal_is_detected(db):
    first = _audit(db, "test.first")
    _seal(db)
    _audit(db, "test.second")
    _seal(db)
    _as_replica(db, "UPDATE audit_log SET seal_id = (SELECT max(id) FROM log_seal WHERE table_name = 'audit_log') WHERE id = :id", {"id": first})
    assert "row_count" in _problems(db)


def test_changing_personal_fields_is_refused_and_detected(db):
    row_id = _audit(db, "test.person", actor_email="echt@example.com", ip_hash="ip-echt")
    _seal(db)
    with pytest.raises(DBAPIError):
        nested = db.begin_nested()
        try:
            db.execute(text("UPDATE audit_log SET actor_email = 'falsch@example.com' WHERE id = :id"), {"id": row_id})
        finally:
            nested.rollback()
    _as_replica(db, "UPDATE audit_log SET actor_email = 'falsch@example.com' WHERE id = :id", {"id": row_id})
    assert _problems(db) == {"person_fields"}


def test_forget_and_fk_set_null_keep_chain_valid(db):
    tenant = make_tenant(db, "Kette Mandant")
    user = make_app_user(db, email=f"kette-{uuid.uuid4().hex[:8]}@example.com", tenant_id=tenant.id)
    row_id = _audit(db, "test.forget", tenant_id=tenant.id, actor_user_id=user.id, actor_email=user.email, ip_hash="ip-x")
    event_id = _auth_event(db, actor_user_id=987654321, subject_hash="cd" * 32, device_hash="dev-x", tenant_id=tenant.id)
    _seal(db)
    parts_before = db.scalar(text("SELECT seal_parts FROM audit_log WHERE id = :id"), {"id": row_id})
    # Konto gelöscht: FK SET NULL, der Trigger leert E-Mail und IP-Hash; forget_actors erst danach
    db.execute(text("DELETE FROM app_user WHERE id = :id"), {"id": user.id})
    assert db.scalar(text("SELECT audit_log_forget_actors(ARRAY[CAST(:id AS bigint)])"), {"id": user.id}) == 0
    db.execute(text("SELECT hocx_auth_event_forget_users(ARRAY[987654321::bigint])"))
    row = db.execute(text("SELECT actor_user_id, actor_email, ip_hash, seal_salts, seal_parts FROM audit_log WHERE id = :id"), {"id": row_id}).one()
    assert (row.actor_user_id, row.actor_email, row.ip_hash) == (None, None, None)
    assert row.seal_parts == parts_before and row.seal_salts[1] is None and row.seal_salts[2] is None
    assert row.seal_salts[0] is not None  # Mandant noch da
    event = db.execute(text("SELECT actor_user_id, subject_hash, seal_salts FROM auth_event WHERE id = :id"), {"id": event_id}).one()
    assert event.actor_user_id is None and event.subject_hash is None and event.seal_salts[1] is None
    assert _full(db)["ok"] is True


def test_forget_actors_refuses_live_accounts(db):
    user = make_app_user(db, email=f"lebt-{uuid.uuid4().hex[:8]}@example.com")
    with pytest.raises(DBAPIError):
        nested = db.begin_nested()
        try:
            db.execute(text("SELECT audit_log_forget_actors(ARRAY[CAST(:id AS bigint)])"), {"id": user.id})
        finally:
            nested.rollback()


def test_tenant_forget_writes_tombstones_and_chain_stays_valid(db):
    tenant = make_tenant(db, "Kette Grabstein")
    gone = _auth_event(db, tenant_id=tenant.id)
    _auth_event(db, tenant_id=None)
    _seal(db)
    db.execute(text("DELETE FROM tenant WHERE id = :id"), {"id": tenant.id})
    assert db.scalar(text("SELECT hocx_auth_event_forget_tenant(:id)"), {"id": tenant.id}) == 1
    assert db.scalar(text("SELECT reason FROM log_chain_tombstone WHERE table_name = 'auth_event' AND row_id = :id"), {"id": gone}) == "tenant_forget"
    assert _full(db)["ok"] is True
    # Grabstein entfernen (Angreifer) -> fällt auf
    db.execute(text("DELETE FROM log_chain_tombstone WHERE row_id = :id AND table_name = 'auth_event'"), {"id": gone})
    assert "row_count" in _problems(db)


def test_purge_removes_whole_sections_and_keeps_partial_ones_valid(db):
    # Zeilen, die andere Tests in derselben Datenbank committet haben (z. B. test_maintenance, audit_log
    # ist append-only), zuerst in einen eigenen Abschnitt versiegeln - sonst landen sie im «alten»
    # Abschnitt und der ist nicht mehr ganz löschbar (R-19, reihenfolgeabhängig).
    _seal(db)
    old = datetime.now(UTC) - timedelta(days=800)
    first = _audit(db, "test.old1", created_at=old)
    _audit(db, "test.old2", created_at=old)
    _seal(db)
    full_seal = db.scalar(text("SELECT seal_id FROM audit_log WHERE id = :id"), {"id": first})
    _audit(db, "test.old3", created_at=old)
    keep = _audit(db, "test.new")
    _seal(db)
    partial_seal = db.scalar(text("SELECT seal_id FROM audit_log WHERE id = :id"), {"id": keep})
    db.execute(text("SELECT audit_log_purge(365)"))
    assert db.scalar(text("SELECT purged_at IS NOT NULL FROM log_seal WHERE id = :id"), {"id": full_seal})
    assert db.scalar(text("SELECT count(*) FROM log_chain_tombstone WHERE seal_id = :id"), {"id": full_seal}) == 0
    assert db.scalar(text("SELECT purged_at IS NULL FROM log_seal WHERE id = :id"), {"id": partial_seal})
    assert db.scalar(text("SELECT count(*) FROM log_chain_tombstone WHERE seal_id = :id AND reason = 'retention'"), {"id": partial_seal}) == 1
    assert _full(db)["ok"] is True


def test_incident_removal_tombstones_activity_but_direct_delete_is_detected(db):
    gone = _incident(db, "aaaa00000002")
    kept = _incident(db, "aaaa00000003")
    _seal(db)
    db.execute(text("DELETE FROM security_incident WHERE id = :id"), {"id": gone})
    assert db.scalar(text("SELECT count(*) FROM log_chain_tombstone WHERE table_name = 'security_incident_activity' AND reason = 'incident_removed'")) == 1
    assert _full(db)["ok"] is True
    db.execute(text("DELETE FROM security_incident_activity WHERE incident_id = :id"), {"id": kept})
    assert "row_count" in _problems(db)


def test_late_commit_lands_in_next_section(db):
    late_id = db.scalar(text("SELECT nextval(pg_get_serial_sequence('audit_log', 'id'))"))
    _audit(db, "test.early")
    _seal(db)
    _audit(db, "test.late", id=late_id)
    _seal(db)
    seal = db.execute(text("SELECT s.kind, s.min_row_id FROM audit_log a JOIN log_seal s ON s.id = a.seal_id WHERE a.id = :id"), {"id": late_id}).one()
    assert seal.kind == "regular" and seal.min_row_id == late_id
    assert _full(db)["ok"] is True


def test_legacy_rows_are_sealed_in_batches_as_legacy(db):
    ids = [_audit(db, f"test.legacy{i}") for i in range(3)]
    db.execute(text("UPDATE log_chain_state SET legacy_max_id = :id WHERE table_name = 'audit_log'"), {"id": max(ids)})
    while (db.scalar(text("SELECT hocx_log_seal(50000, 1)")) or {})["audit_log"]["legacy_pending"]:
        pass
    kinds = db.scalars(text("SELECT DISTINCT s.kind FROM audit_log a JOIN log_seal s ON s.id = a.seal_id WHERE a.id = ANY(:ids)"), {"ids": ids}).all()
    assert kinds == ["legacy"]
    assert _full(db)["ok"] is True


def test_restore_seal_references_live_head_and_is_idempotent(db):
    _audit(db, "test.restore")
    _seal(db)
    heads = '{"audit_log": {"seq": 77, "hash": "' + "a" * 64 + '"}}'
    assert db.scalar(text("SELECT hocx_log_seal_restore(CAST(:h AS jsonb), 'job-1')"), {"h": heads}) == 3
    assert db.scalar(text("SELECT hocx_log_seal_restore(CAST(:h AS jsonb), 'job-1')"), {"h": heads}) == 0
    info = db.scalar(text("SELECT info FROM log_seal WHERE table_name = 'audit_log' AND kind = 'restore'"))
    assert info == {"restore_job": "job-1", "live_head_seq": 77, "live_head_hash": "a" * 64}
    # übernommene Zeilen (Restore) tragen nie ein mitgebrachtes Siegel
    carried = _audit(db, "test.carried", seal_id=1, seal_salts=["x"], seal_parts=["y"])
    assert db.execute(text("SELECT seal_id, seal_salts FROM audit_log WHERE id = :id"), {"id": carried}).one() == (None, None)
    _seal(db)
    assert _full(db)["ok"] is True


def test_runtime_role_cannot_write_seals(db):
    _audit(db, "test.role")
    db.execute(text("SET ROLE hocx_app"))
    try:
        for statement in (
            "INSERT INTO log_seal (table_name, seq, kind, row_count, digest, prev_hash, seal_hash, created_at) "
            "VALUES ('audit_log', 999999, 'regular', 0, 'x', 'x', 'x', now())",
            "UPDATE log_seal SET purged_at = now()",
            "UPDATE log_chain_state SET ok = true",
            "UPDATE audit_log SET seal_id = 1",
            "DELETE FROM log_chain_tombstone",
            "SELECT hocx_log_seal_restore('{}'::jsonb, 'x')",
            "SELECT hocx_log_chain_acknowledge('weil ich es will')",
            "SELECT hocx_log_collapse('audit_log', ARRAY[1::bigint], 365)",
            "SELECT hocx_log_chain_report('audit_log', 'anchor_missing', '{}'::jsonb)",
        ):
            with pytest.raises(DBAPIError):
                nested = db.begin_nested()
                try:
                    db.execute(text(statement))
                finally:
                    nested.rollback()
        # Erlaubt: versiegeln, prüfen, Zustand lesen
        db.execute(text("SELECT hocx_log_seal()"))
        assert db.scalar(text("SELECT (hocx_log_verify(false) ->> 'ok')::boolean")) is True
        assert db.scalar(text("SELECT count(*) FROM log_seal")) >= 1
    finally:
        db.execute(text("RESET ROLE"))


def test_backup_anchor_mismatch_stays_red_until_acknowledged(db, sent):
    _audit(db, "test.anchor")
    _seal(db)
    heads = log_chain_service.heads(db)
    anchors = {table: {"seq": head["seq"], "hash": head["hash"]} for table, head in heads.items()}
    assert log_chain_service.compare_anchor(db, anchors, snapshot_at=datetime.now(UTC), source="backup:test")["state"] == "ok"
    assert log_chain_service.compare_anchor(db, None, snapshot_at=None, source="backup:test")["state"] == "skipped"
    anchors["audit_log"] = {"seq": heads["audit_log"]["seq"], "hash": "b" * 64}
    result = log_chain_service.compare_anchor(db, anchors, snapshot_at=datetime.now(UTC), source="backup:test")
    assert result["state"] == "mismatch" and [call["kind"] for call in sent] == ["broken"]
    # Eine in sich stimmige Kette hebt die Abweichung zum Anker nicht auf
    assert _full(db)["ok"] is True
    assert log_chain_service.status(db)["audit_log"]["ok"] is False
    db.execute(text("SELECT hocx_log_chain_acknowledge('Anker geprüft, Testfall')"))
    assert log_chain_service.status(db)["audit_log"]["ok"] is True
    assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action = 'platform.log_chain_acknowledged'")) == 1


def test_restore_since_backup_skips_anchor(db):
    _seal(db)
    before = datetime.now(UTC) - timedelta(minutes=1)
    db.execute(text("SELECT hocx_log_seal_restore('{}'::jsonb, 'job-2')"))
    restore_seq = db.scalar(text("SELECT max(seq) FROM log_seal WHERE table_name = 'audit_log'"))
    anchors = {"audit_log": {"seq": restore_seq, "hash": "c" * 64}}
    assert log_chain_service.compare_anchor(db, anchors, snapshot_at=before, source="backup:x") == {"state": "ok", "skipped": ["audit_log"]}


def test_anchor_before_restore_seal_is_still_compared(db, sent):
    _audit(db, "test.before-restore")
    _seal(db)
    head = log_chain_service.heads(db)["audit_log"]
    before = datetime.now(UTC) - timedelta(minutes=1)
    live = '{"audit_log": {"seq": ' + str(head["seq"] + 5) + ', "hash": "' + "d" * 64 + '"}}'
    db.execute(text("SELECT hocx_log_seal_restore(CAST(:h AS jsonb), 'job-3')"), {"h": live})
    good = {"audit_log": {"seq": head["seq"], "hash": head["hash"]}}
    assert log_chain_service.compare_anchor(db, good, snapshot_at=before, source="backup:x")["state"] == "ok"
    replaced = {"audit_log": {"seq": head["seq"] + 5, "hash": "d" * 64}}
    assert log_chain_service.compare_anchor(db, replaced, snapshot_at=before, source="backup:x")["state"] == "ok"
    forged = {"audit_log": {"seq": head["seq"] + 5, "hash": "e" * 64}}
    assert log_chain_service.compare_anchor(db, forged, snapshot_at=before, source="backup:x")["state"] == "mismatch"


def test_forged_tombstone_and_early_purge_are_detected(db):
    gone = _audit(db, "test.forged")
    _audit(db, "test.neighbour")
    _seal(db)
    seal_id = db.scalar(text("SELECT seal_id FROM audit_log WHERE id = :id"), {"id": gone})
    # Angreifer: Hash als Grabstein «Frist» ablegen und die junge Zeile löschen
    db.execute(text(
        "INSERT INTO log_chain_tombstone (table_name, row_id, seal_id, row_hash, reason, row_at) "
        "SELECT 'audit_log', a.id, a.seal_id, hocx_log_hash_audit_log(a), 'retention', a.created_at FROM audit_log a WHERE a.id = :id"
    ), {"id": gone})
    db.execute(text("DELETE FROM audit_log WHERE id = :id"), {"id": gone})
    assert _problems(db) == {"tombstone_invalid"}
    # ... oder den jungen Abschnitt als «gelöscht nach Frist» markieren
    db.execute(text("UPDATE log_seal SET purged_at = now() WHERE id = :id"), {"id": seal_id})
    assert "purged_early" in _problems(db)


def test_new_problem_alarms_again_while_state_is_red(db, sent):
    first = _audit(db, "test.first-break")
    second = _audit(db, "test.second-break")
    _seal(db)
    _audit(db, "test.next")
    _seal(db)
    db.execute(text("UPDATE audit_log SET action = 'x' WHERE id = :id"), {"id": first})
    log_chain_service.verify(db, full=True)
    log_chain_service.verify(db, full=True)
    assert len(sent) == 1
    later = db.scalar(text("SELECT id FROM audit_log WHERE action = 'test.next'"))
    db.execute(text("UPDATE audit_log SET action = 'y' WHERE id = :id"), {"id": later})
    log_chain_service.verify(db, full=True)
    assert [call["kind"] for call in sent] == ["broken", "broken"]
    assert second


def test_verify_tick_sends_daily_anchor(db, sent):
    _audit(db, "test.tick")
    _seal(db)
    log_chain_service.run_verify_tick(db)
    assert [call["kind"] for call in sent] == ["anchor"]
    log_chain_service.run_verify_tick(db)
    assert len(sent) == 1  # erst nach log_chain_anchor_hours wieder


def _three_sections(db) -> list[int]:
    ids = []
    for i in range(3):
        ids.append(_audit(db, f"test.batch{i}"))
        _seal(db)
    return ids


def _state(db, table: str = "audit_log"):
    return db.execute(text(
        "SELECT verified_seq, full_next_seq, full_verified_at, full_started_at, ok FROM log_chain_state WHERE table_name = :t"
    ), {"t": table}).one()


def test_full_verify_runs_in_batches_and_remembers_progress(db):
    """Querreview 1.14, Fund 3: volle Prüfung in Stapeln (je Anweisung höchstens max_rows Zeilen,
    mindestens ein Abschnitt), Fortschritt in log_chain_state, «voll geprüft» erst am Ende."""
    _three_sections(db)
    db.execute(text("UPDATE log_chain_state SET full_verified_at = NULL, full_next_seq = NULL"))
    head = log_chain_service.heads(db)["audit_log"]["seq"]
    assert head >= 3
    calls = 0
    seen: list[int] = []
    while True:
        result = db.scalar(text("SELECT hocx_log_verify(true, 1)"))
        calls += 1
        assert result["ok"] is True
        state = _state(db)
        if result["complete"]:
            break
        # Zwischenstand: Durchgang läuft, noch nicht «voll geprüft»
        assert state.full_started_at is not None
        if state.full_next_seq is not None:
            seen.append(state.full_next_seq)
            assert state.full_verified_at is None
        assert calls < 1000
    # Je Aufruf höchstens ein Abschnitt (Budget 1 Zeile): mindestens so viele Aufrufe wie Siegel
    assert calls >= head
    assert seen == sorted(seen) and len(set(seen)) == len(seen)
    final = _state(db)
    assert final.full_next_seq is None and final.full_verified_at is not None and final.ok is True
    assert final.verified_seq == head


def test_full_verify_batch_finds_problem_in_later_batch_and_stays_red(db, sent):
    ids = _three_sections(db)
    db.execute(text("UPDATE log_chain_state SET full_verified_at = NULL, full_next_seq = NULL"))
    db.execute(text("UPDATE audit_log SET action = 'test.changed' WHERE id = :id"), {"id": ids[-1]})
    result = log_chain_service.verify(db, full=True, max_rows=1)
    assert result["complete"] is True
    assert {item["problem"] for item in result["problems"]} == {"digest"}
    assert [call["kind"] for call in sent] == ["broken"]
    state = _state(db)
    assert state.ok is False and state.full_verified_at is None and state.full_next_seq is None
    # Ein neuer Durchgang mit derselben Abweichung meldet nicht erneut und bleibt rot
    log_chain_service.verify(db, full=True, max_rows=1)
    assert len(sent) == 1 and _state(db).ok is False


def test_full_verify_continues_across_calls_with_time_budget(db):
    _three_sections(db)
    db.execute(text("UPDATE log_chain_state SET full_verified_at = NULL, full_next_seq = NULL"))
    first = log_chain_service.verify(db, full=True, max_rows=1, budget_seconds=0)
    assert first["complete"] is False
    started = _state(db).full_started_at
    assert _state(db).full_next_seq is not None
    # Der nächste Aufruf setzt den laufenden Durchgang fort (gleicher Beginn), statt neu zu starten
    log_chain_service.verify(db, full=True, max_rows=1, budget_seconds=0)
    assert _state(db).full_started_at == started
    assert log_chain_service.verify(db, full=True, max_rows=1)["complete"] is True
    assert _state(db).full_verified_at == started


def test_incremental_verify_is_batched_too(db):
    _three_sections(db)
    before = _state(db).verified_seq
    head = log_chain_service.heads(db)["audit_log"]["seq"]
    result = db.scalar(text("SELECT hocx_log_verify(false, 1)"))
    if head - before > 1:
        assert result["complete"] is False
    log_chain_service.verify(db, full=False, max_rows=1)
    assert _state(db).verified_seq == head


def test_acknowledge_resets_running_full_pass(db):
    _three_sections(db)
    db.execute(text("UPDATE log_chain_state SET full_verified_at = NULL, full_next_seq = NULL"))
    log_chain_service.verify(db, full=True, max_rows=1, budget_seconds=0)
    assert _state(db).full_next_seq is not None
    db.execute(text("SELECT hocx_log_chain_acknowledge('Test: Durchgang verwerfen')"))
    state = _state(db)
    assert state.full_next_seq is None and state.full_started_at is None and state.full_verified_at is None


def test_verify_tick_failing_full_check_keeps_incremental_and_anchor(db, sent, monkeypatch):
    """Scheitert die volle Prüfung (z. B. Zeitlimit), laufen inkrementelle Prüfung und Anker trotzdem;
    der Fehler wird weitergereicht (Job fehlgeschlagen)."""
    _audit(db, "test.tick-fail")
    _seal(db)
    db.execute(text("UPDATE log_chain_state SET full_verified_at = NULL, anchored_at = NULL"))
    real = log_chain_service._verify_batch
    calls: list[bool] = []
    before_full: dict = {}

    def flaky(db_, *, full, max_rows):
        calls.append(full)
        if full:
            # Stand vor dem Fehler festhalten (der Rollback im Job verwirft in der Testtransaktion alles)
            before_full["verified_seq"] = _state(db_).verified_seq
            before_full["head"] = log_chain_service.heads(db_)["audit_log"]["seq"]
            before_full["anchored"] = db_.scalar(text("SELECT bool_and(anchored_at IS NOT NULL) FROM log_chain_state"))
            raise RuntimeError("statement timeout (Test)")
        return real(db_, full=full, max_rows=max_rows)

    monkeypatch.setattr(log_chain_service, "_verify_batch", flaky)
    with pytest.raises(RuntimeError):
        log_chain_service.run_verify_tick(db)
    assert calls[0] is False and True in calls
    assert [call["kind"] for call in sent] == ["anchor"]
    assert before_full["head"] >= 1 and before_full["verified_seq"] == before_full["head"]
    assert before_full["anchored"] is True


def test_all_columns_classified():
    """Neue Spalte in einer versiegelten Tabelle: in SPECS der Migration einordnen (fest oder Personenfeld),
    sonst wäre sie nicht geschützt."""
    path = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0950_log_hash_chain.py"
    spec = importlib.util.spec_from_file_location("hocx_migration_0950", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    from app.core.db import engine

    with engine.connect() as conn:
        for table, table_spec in module.SPECS.items():
            columns = set(conn.scalars(text(
                "SELECT column_name FROM information_schema.columns WHERE table_schema = 'public' AND table_name = :t"
            ), {"t": table}).all())
            covered = {c.lstrip("@") for c in table_spec["fixed"]} | {c for group in table_spec["groups"] for c in group}
            assert columns - {"seal_id", "seal_salts", "seal_parts"} == covered, table


def test_incremental_problem_in_one_table_does_not_starve_the_others(db, sent):
    """Security-Review: Abweichung in audit_log (Stand rückt dort nicht vor) - auth_event wird
    inkrementell trotzdem weiter geprüft, auch wenn audit_log dahinter das Budget füllen würde."""
    first = _audit(db, "test.starve")
    _seal(db)
    for i in range(3):
        _audit(db, f"test.starve{i}")
        _auth_event(db)
        _seal(db)
    db.execute(text("UPDATE audit_log SET action = 'test.changed' WHERE id = :id"), {"id": first})
    result = log_chain_service.verify(db, full=False, max_rows=1)
    assert result["complete"] is True and {item["problem"] for item in result["problems"]} == {"digest"}
    assert _state(db, "auth_event").verified_seq == log_chain_service.heads(db)["auth_event"]["seq"]
    assert _state(db).verified_seq < log_chain_service.heads(db)["audit_log"]["seq"]
