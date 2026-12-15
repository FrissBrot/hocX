"""Backup-Snapshot unter RLS fail-closed (1.17): Der Lauf bindet ausdrücklich den Systemkontext
``worker:backup_snapshot`` und sieht damit alle Mandanten; die Messung M15 zählt seine Abfragen nicht
mehr als «ohne Kontext» (Fehlerprotokoll ``RlsUnscopedQuery``). Ohne Kontext sähe die Laufzeitrolle
keinen Mandanten - das Backup wäre still unvollständig; ``bind_snapshot_scope`` lässt den Lauf dann
laut scheitern.

Die Tests laufen unter der Laufzeitrolle hocx_app: als Eigentümerin per
``SET LOCAL SESSION AUTHORIZATION``, im RLS-Testmodus ist die Fixture bereits hocx_app.
"""
from __future__ import annotations

from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.backup import jobs
from app.backup.run_backup import SNAPSHOT_SCOPE, assert_snapshot_unrestricted, bind_snapshot_scope, snapshot_tenants
from app.core import rls_unscoped_monitor
from app.core.tenant_scope import bind_connection_system_scope, bind_system_scope
from tests.factories import make_app_user, make_tenant

APP_ROLE = "hocx_app"


@contextmanager
def as_app_role_without_context(db):
    """Verbindung der Fixture als hocx_app, ohne Mandant und ohne Systemkontext (wie die frisch
    begonnene Snapshot-Transaktion des Backup-Workers)."""
    db.flush()
    conn = db.connection()
    session_user = conn.execute(text("SELECT session_user")).scalar()
    switched = False
    if session_user != APP_ROLE:
        if not conn.execute(text("SELECT rolsuper FROM pg_roles WHERE rolname = session_user")).scalar():
            pytest.skip("braucht die Eigentümerrolle (SET SESSION AUTHORIZATION) oder hocx_app")
        conn.execute(text(f"SET LOCAL SESSION AUTHORIZATION {APP_ROLE}"))  # sql-ok: fester Rollenname
        switched = True
    conn.execute(text("SELECT set_config('app.rls_system', '', true), set_config('app.tenant_id', '', true)"))
    rls_unscoped_monitor.mark_connection(conn, scoped=False)
    try:
        yield conn
    finally:
        if switched:
            conn.execute(text("SET LOCAL SESSION AUTHORIZATION DEFAULT"))
        db.expire_all()


def _enforced(conn) -> bool:
    return conn.execute(text("SELECT mode FROM rls_enforcement")).scalar() == "enforce"


def test_snapshot_sees_every_tenant_under_fail_closed_rls(db):
    first = make_tenant(db, "Backup RLS Mandant A")
    second = make_tenant(db, "Backup RLS Mandant B")
    make_app_user(db, email="backup-rls-a@example.com", tenant_id=first.id)
    make_app_user(db, email="backup-rls-b@example.com", tenant_id=second.id)
    expected = {first.id, second.id}

    with as_app_role_without_context(db) as conn:
        if _enforced(conn):
            # Negativkontrolle: so sähe der Lauf ohne Systemkontext aus - keine Mandanten, kein Fehler.
            assert expected.isdisjoint({row["id"] for row in snapshot_tenants(conn)})
            with pytest.raises(jobs.JobFailure) as failure:
                assert_snapshot_unrestricted(conn)
            assert failure.value.code == "rls_scope_missing"

        bind_snapshot_scope(conn)
        assert conn.info.get(rls_unscoped_monitor.CONTEXT_KEY) is True
        assert conn.execute(text("SELECT current_setting('app.rls_system', true)")).scalar() == SNAPSHOT_SCOPE

        tenants = {row["id"]: row for row in snapshot_tenants(conn)}
        assert expected <= tenants.keys()
        # Auch die Untertabellen (app_user) zählen unter RLS vollständig
        assert tenants[first.id]["users"] >= 1 and tenants[second.id]["users"] >= 1
        total = conn.execute(text("SELECT COUNT(*) FROM tenant")).scalar()
        assert len(tenants) == total

        # Session auf derselben Verbindung (Verweisprüfung im Snapshot) behält Kontext und Markierung
        with Session(bind=conn) as session:
            bind_system_scope(session, SNAPSHOT_SCOPE)
            assert session.execute(text("SELECT COUNT(*) FROM tenant")).scalar() == total
            assert conn.info.get(rls_unscoped_monitor.CONTEXT_KEY) is True


def test_connection_scope_requires_fixed_reason_and_transaction(db):
    conn = db.connection()
    with pytest.raises(ValueError):
        bind_connection_system_scope(conn, "Freitext mit Leerzeichen")
    # Ohne laufende Transaktion wirkte set_config(..., true) nicht: laut abbrechen (Review T2)
    with db.get_bind().engine.connect() as bare:
        assert not bare.in_transaction()
        with pytest.raises(RuntimeError):
            bind_connection_system_scope(bare, SNAPSHOT_SCOPE)


class _StopAfterBind(Exception):
    pass


def test_capture_snapshot_binds_system_scope_first(db, monkeypatch, tmp_path):
    """_capture_snapshot bindet den Systemkontext in seiner Snapshot-Transaktion, bevor es liest
    (Review T2: die übrigen Backup-Tests laufen als Eigentümerin und sähen einen fehlenden Aufruf
    nicht). Der Spy bindet wirklich, prüft den GUC und bricht danach ab."""
    from types import SimpleNamespace

    from app.backup import run_backup

    seen: list[str] = []
    real_bind = run_backup.bind_snapshot_scope

    def spy(conn):
        assert conn.in_transaction()
        real_bind(conn)
        seen.append(conn.execute(text("SELECT current_setting('app.rls_system', true)")).scalar())
        raise _StopAfterBind

    monkeypatch.setattr(run_backup, "bind_snapshot_scope", spy)
    env = SimpleNamespace(engine=db.get_bind().engine)
    with pytest.raises(_StopAfterBind):
        run_backup._capture_snapshot(env, db, None, None, tmp_path, tmp_path / "d", tmp_path / "i", None, 1, 1)
    assert seen == [SNAPSHOT_SCOPE]
