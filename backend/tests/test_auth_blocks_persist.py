"""Login-Sperren überleben einen Redis-Neustart (1.19, Migration 2160, app/auth_security/blocks.py).

Redis läuft im Release-Stack flüchtig. Aktive Sperren und der Wiederholungszähler liegen deshalb
zusätzlich in der Datenbank; fehlt der Abgleich-Merker in Redis (Neustart), lädt ``blocks`` sie
nach. «Neustart» heisst hier: alle Schlüssel des Anmeldeschutzes UND der Merker sind weg."""
from __future__ import annotations

import time

import pytest
from fastapi import HTTPException
from sqlalchemy import text

from app.auth_security import blocks
from app.core.db import system_session
from app.core.redis_client import get_redis_sync
from tests.test_security_admin_16 import _admin, _client, _login


def _restart_redis() -> None:
    """Simulierter Redis-Neustart (tmpfs): alle Sperr-/Zählerschlüssel und der Abgleich-Merker weg."""
    client = get_redis_sync()
    for pattern in ("authblock:*", "authsec:*", "ratelimit:*", "authsync:*"):
        keys = list(client.scan_iter(pattern, count=1000))
        if keys:
            client.delete(*keys)


def _db_row(subject: str):
    with system_session("tests:auth_blocks") as db:
        return db.execute(text("SELECT * FROM auth_source_block WHERE subject = :s"), {"s": subject}).mappings().first()


@pytest.fixture(autouse=True)
def _clean():
    _restart_redis()
    yield
    _restart_redis()


def test_manual_block_survives_redis_restart_and_keeps_its_fields(db):
    block = blocks.set_manual(ip="198.51.100.140", minutes=90, reason="Abuse-Meldung", admin_id=None, incident_id=None)
    row = _db_row(block.subject)
    assert row is not None and row["stage"] == 5 and row["manual"] and row["scope"] == "source"
    # nur das Pseudonym, nie die Adresse
    assert "198.51.100.140" not in str(dict(row))

    _restart_redis()
    assert get_redis_sync().get(f"{blocks._PREFIX}{block.subject}") is None
    found = blocks.is_blocked("198.51.100.140")
    assert found is not None and found.subject == block.subject and found.manual and found.stage == 5
    assert found.until == block.until and found.reason == "Abuse-Meldung" and found.minutes == 90
    # Nach dem Abgleich liest der Login wieder nur Redis
    assert get_redis_sync().exists(blocks._SYNCED)
    assert get_redis_sync().get(f"{blocks._PREFIX}{block.subject}") is not None
    # Die Anmeldung von dort bleibt gesperrt
    with pytest.raises(HTTPException) as exc:
        _login(db, "irgendwer@example.com", ip="198.51.100.140")
    assert exc.value.detail["code"] == "source_blocked"


def test_manual_block_stays_until_expiry_and_purge_removes_it(db):
    block = blocks.set_manual(ip="198.51.100.141", minutes=5, reason="Kurz", admin_id=None)
    _restart_redis()
    assert blocks.is_blocked("198.51.100.141") is not None
    # Ablauf: in der DB abgelaufen, Redis neu gestartet -> keine Sperre mehr, Job räumt auf
    with system_session("tests:auth_blocks") as session:
        session.execute(
            text("UPDATE auth_source_block SET created_at = now() - interval '2 hours', until = now() - interval '1 second' WHERE subject = :s"),
            {"s": block.subject},
        )
        session.commit()
    _restart_redis()
    assert blocks.is_blocked("198.51.100.141") is None
    with system_session("tests:auth_blocks") as session:
        assert blocks.purge(session)["blocks"] >= 1
        session.commit()
    assert _db_row(block.subject) is None


def test_escalation_counts_on_after_redis_restart(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "auth_block_strikes", 1)
    durations = blocks.automatic_durations()
    first = blocks.strike("192.0.2.150", reason="source_hard")
    assert first is not None and first.repeat == 1 and first.minutes == durations[0]
    assert _db_row(first.subject)["repeat_count"] == 1
    # Sperre läuft ab bzw. wird aufgehoben, danach startet Redis neu: die Historie bleibt in der DB
    assert blocks.clear(first.subject)
    _restart_redis()
    second = blocks.strike("192.0.2.150", reason="source_hard")
    assert second is not None and second.repeat == 2 and second.minutes == durations[min(1, len(durations) - 1)]
    with system_session("tests:auth_blocks") as session:
        assert session.execute(text("SELECT repeat_count FROM auth_block_history WHERE subject = :s"), {"s": first.subject}).scalar_one() == 2
    # Redis-Zähler läuft wieder mit der DB zusammen
    assert int(get_redis_sync().get(f"{blocks._HISTORY}{first.subject}")) == 2


def test_clear_acts_on_db_and_redis_and_does_not_come_back(db):
    block = blocks.set_manual(ip="198.51.100.142", minutes=60, reason="Test", admin_id=None)
    assert blocks.clear(block.subject)
    assert _db_row(block.subject) is None
    assert get_redis_sync().get(f"{blocks._PREFIX}{block.subject}") is None
    blocks.resync()
    _restart_redis()
    assert blocks.is_blocked("198.51.100.142") is None
    assert not blocks.clear(block.subject)


def test_clear_after_restart_before_sync_finds_the_db_block():
    block = blocks.set_manual(ip="198.51.100.143", minutes=60, reason="Test", admin_id=None)
    _restart_redis()
    # Aufheben ohne vorherigen Abgleich: die DB kennt die Sperre, das Aufheben wirkt
    assert blocks.clear(block.subject)
    assert _db_row(block.subject) is None
    assert blocks.is_blocked("198.51.100.143") is None


def test_sync_never_overwrites_newer_redis_value_and_respects_tombstone():
    block = blocks.set_manual(ip="198.51.100.144", minutes=60, reason="Alt", admin_id=None)
    # Neuere Fassung nur in Redis (z. B. Verlängerung, deren DB-Schreiben hier noch nicht sichtbar wäre)
    newer = blocks.Block(**{**block.__dict__, "until": block.until + 600, "reason": "Neu"})
    blocks._store_redis(newer)
    blocks.resync()
    assert blocks.get(block.subject).reason == "Neu"
    # Grabstein: ein Abgleich mit veraltetem DB-Stand bringt eine eben aufgehobene Sperre nicht zurück
    client = get_redis_sync()
    client.delete(f"{blocks._PREFIX}{block.subject}")
    client.set(f"{blocks._CLEARED}{block.subject}", "1", ex=60)
    blocks.resync()
    assert client.get(f"{blocks._PREFIX}{block.subject}") is None


def test_db_outage_keeps_automatic_block_in_redis(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "auth_block_strikes", 1)
    recorded = []
    monkeypatch.setattr(blocks, "_record_db_error", lambda exc: recorded.append(exc))

    def down(*_args, **_kwargs):
        raise RuntimeError("DB weg")

    monkeypatch.setattr(blocks, "_db_save", down)
    monkeypatch.setattr(blocks, "_db_repeat", down)
    block = blocks.strike("192.0.2.151", reason="source_hard")
    assert block is not None and blocks.is_blocked("192.0.2.151") is not None
    assert len(recorded) == 2
    # Manuelle Sperre: ohne DB keine stille, flüchtige Sperre - der Admin sieht den Fehler
    with pytest.raises(RuntimeError):
        blocks.set_manual(ip="192.0.2.152", minutes=10, reason="Ohne DB", admin_id=None)


def test_admin_blocks_page_after_restart(db):
    owner = _admin(db)
    client = _client(db, owner)
    response = client.post("/api/admin/auth-security/blocks", json={"ip": "203.0.113.140", "minutes": 60, "reason": "Seite nach Neustart"})
    assert response.status_code == 201, response.text
    short = response.json()["subject"]
    _restart_redis()
    items = client.get("/api/admin/auth-security/blocks").json()
    item = next(entry for entry in items if entry["short"] == short)
    assert item["manual"] and item["stage"] == 5 and item["reason"] == "Seite nach Neustart"
    assert item["admin_id"] == owner.admin_id and item["admin_name"] == owner.display_name
    assert 0 < item["remaining_seconds"] <= 3600
    ladder = client.get("/api/admin/auth-security/blocks/ladder").json()
    assert ladder["manual"] >= 1
    assert client.delete(f"/api/admin/auth-security/blocks/{item['subject']}").status_code == 204
    _restart_redis()
    assert all(entry["short"] != short for entry in client.get("/api/admin/auth-security/blocks").json())


def test_tables_are_system_only_for_the_app_role(db):
    """RLS: eine an einen Mandanten gebundene Session der App-Rolle sieht und schreibt nichts."""
    blocks.set_manual(ip="198.51.100.145", minutes=10, reason="RLS", admin_id=None)
    for table in ("auth_source_block", "auth_block_history"):
        row = db.execute(
            text("SELECT c.relrowsecurity, (SELECT count(*) FROM pg_policy p WHERE p.polrelid = c.oid) AS policies "
                 "FROM pg_class c WHERE c.relname = :t AND c.relnamespace = 'public'::regnamespace"),
            {"t": table},
        ).one()
        assert row.relrowsecurity and row.policies == 1
        for role in ("hocx_connector", "hocx_assistant"):
            if db.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": role}).first():
                assert not db.execute(text("SELECT has_table_privilege(:r, :t, 'SELECT')"), {"r": role, "t": f"public.{table}"}).scalar()
    # Rohe Verbindung (ohne Session-Listener, die einen Systemkontext wieder setzen würden)
    from app.core.db import engine

    with engine.connect() as conn:
        conn.begin()
        conn.execute(text("SET LOCAL ROLE hocx_app"))
        conn.execute(text("SELECT set_config('app.rls_system', '', true), set_config('app.tenant_id', '1', true)"))
        assert conn.execute(text("SELECT count(*) FROM auth_source_block")).scalar() == 0
        with pytest.raises(Exception, match="row-level security"):
            conn.execute(text(
                "INSERT INTO auth_source_block (subject, scope, stage, manual, reason, minutes, created_at, until) "
                "VALUES (:s, 'source', 5, true, 'x', 1, now(), now() + interval '1 minute')"), {"s": "ab" * 12})
        conn.rollback()
    # Systemkontext (Anmeldung, Plattform-Admin, Job) sieht die Sperre
    with system_session("tests:auth_blocks") as session:
        assert session.execute(text("SELECT count(*) FROM auth_source_block")).scalar() == 1


def test_block_until_in_db_matches_redis_ttl():
    block = blocks.set_manual(ip="198.51.100.146", minutes=30, reason="TTL", admin_id=None)
    _restart_redis()
    blocks.resync()
    ttl = get_redis_sync().ttl(f"{blocks._PREFIX}{block.subject}")
    assert block.until - int(time.time()) - 5 <= ttl <= block.until - int(time.time()) + 1


def test_redis_down_is_still_fail_closed_through_the_sync_path(monkeypatch):
    """Redis weg: der neue Abgleich wirft nicht ins Leere - is_blocked liefert wie bisher None, die
    Notgrenzen in guard.py weisen unbekannte Geräte mit 503 ab (End-to-End: test_auth_hardening T15)."""
    import redis as redis_sync

    class Down:
        def __getattr__(self, _name):
            def fail(*_args, **_kwargs):
                raise redis_sync.exceptions.ConnectionError("Redis weg")
            return fail

    called = []
    monkeypatch.setattr(blocks, "get_redis_sync", lambda: Down())
    monkeypatch.setattr(blocks, "_db_active", lambda: called.append(1) or [])
    assert blocks.is_blocked("198.51.100.150") is None
    assert not called   # ohne Redis keine DB-Abfrage je Login


def test_db_down_during_sync_keeps_redis_blocks_and_retries_later(monkeypatch):
    block = blocks.set_manual(ip="198.51.100.151", minutes=30, reason="DB weg", admin_id=None)
    get_redis_sync().delete(blocks._SYNCED)
    recorded = []
    monkeypatch.setattr(blocks, "_record_db_error", lambda exc: recorded.append(exc))

    def down():
        raise RuntimeError("DB weg")

    monkeypatch.setattr(blocks, "_db_active", down)
    assert blocks.is_blocked("198.51.100.151").subject == block.subject
    assert get_redis_sync().get(blocks._SYNCED) in ("retry", b"retry") and recorded
    assert not get_redis_sync().exists(blocks._SYNC_LOCK)
    # Innerhalb der Wartezeit fragt kein weiterer Login die DB
    recorded.clear()
    blocks.is_blocked("198.51.100.151")
    assert not recorded


def test_only_one_process_loads_after_restart(monkeypatch):
    blocks.set_manual(ip="198.51.100.152", minutes=30, reason="Ansturm", admin_id=None)
    _restart_redis()
    get_redis_sync().set(blocks._SYNC_LOCK, "1", ex=30)   # ein anderer Prozess lädt gerade
    called = []
    monkeypatch.setattr(blocks, "_db_active", lambda: called.append(1) or [])
    blocks.is_blocked("198.51.100.152")
    assert not called


def test_strike_right_after_clear_does_not_reblock_or_leave_a_db_row(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "auth_block_strikes", 1)
    first = blocks.strike("192.0.2.160", reason="source_hard")
    assert blocks.clear(first.subject)
    assert blocks.strike("192.0.2.160", reason="source_hard") is None
    assert _db_row(first.subject) is None
    blocks.resync()
    assert blocks.is_blocked("192.0.2.160") is None


def test_strike_never_overwrites_an_active_manual_block(monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "auth_block_strikes", 1)
    manual = blocks.set_manual(ip="192.0.2.161", minutes=600, reason="Manuell", admin_id=None)
    # Wettlauf nachstellen: Redis kennt die manuelle Sperre (noch) nicht
    get_redis_sync().delete(f"{blocks._PREFIX}{manual.subject}")
    assert blocks.strike("192.0.2.161", reason="source_hard") is None
    row = _db_row(manual.subject)
    assert row["manual"] and row["reason"] == "Manuell"


def test_clear_with_redis_failing_after_db_still_records_the_event(db, monkeypatch):
    import redis as redis_sync

    block = blocks.set_manual(ip="198.51.100.153", minutes=30, reason="Spur", admin_id=None)
    recorded = []
    monkeypatch.setattr(blocks, "_event", lambda event_type, blk, **kw: recorded.append((event_type, blk.subject)))
    real = blocks.get_redis_sync

    class Flaky:
        def __init__(self):
            self._client = real()

        def __getattr__(self, name):
            if name == "pipeline":
                raise redis_sync.exceptions.ConnectionError("Redis weg")
            return getattr(self._client, name)

    monkeypatch.setattr(blocks, "get_redis_sync", lambda: Flaky())
    with pytest.raises(redis_sync.exceptions.ConnectionError):
        blocks.clear(block.subject)
    assert recorded == [("block.clear", block.subject)]
    assert _db_row(block.subject) is None
