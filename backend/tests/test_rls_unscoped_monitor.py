"""Messphase «Abfragen ohne Mandantenkontext» (app/core/rls_unscoped_monitor.py, A-03/M15, 1.12.1).

In der übrigen Suite ist der Monitor aus (conftest). Hier läuft er auf einer eigenen Engine, damit
die Hooks keine anderen Tests beeinflussen."""

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core import audit_context, rls_unscoped_monitor as monitor
from app.core.config import settings
from app.core.tenant_scope import bind_system_scope, bind_tenant_scope, system_scope, tenant_scope


@pytest.fixture
def monitored_engine():
    engine = create_engine(settings.database_url, future=True, hide_parameters=True)
    monitor.install(engine, force=True)
    monitor.take_hits()
    yield engine
    monitor.take_hits()
    monitor.set_enabled(False)
    engine.dispose()


@pytest.fixture
def job_source():
    name = f"test_rls_monitor_{uuid.uuid4().hex[:8]}"
    token = monitor.current_job.set(name)
    yield f"job:{name}"
    monitor.current_job.reset(token)


def _hits(source: str) -> int:
    hit = monitor._state.hits.get(source)
    return hit.count if hit else 0


def test_unscoped_query_on_an_rls_table_is_counted_with_its_source(monitored_engine, job_source):
    with Session(bind=monitored_engine) as session:
        session.execute(text("SELECT count(*) FROM protocol"))
        hit = monitor._state.hits[job_source]
        assert hit.count == 1
        assert "protocol" in hit.tables
        # Code-Stelle ohne Werte: Modul und Funktion dieses Tests
        assert hit.caller is None or ":" in hit.caller


def test_tenant_or_system_context_and_non_rls_tables_are_not_counted(monitored_engine, job_source):
    with Session(bind=monitored_engine) as session:
        session.execute(text("SELECT count(*) FROM plan"))  # globale Referenzdaten ohne RLS
        session.execute(text("SELECT 1"))
        bind_tenant_scope(session, 1)
        session.execute(text("SELECT count(*) FROM protocol"))
        session.commit()
        session.execute(text("SELECT count(*) FROM protocol"))  # neue Transaktion, weiter gebunden
        bind_tenant_scope(session, None)
        bind_system_scope(session, "job:test")
        session.execute(text("SELECT count(*) FROM protocol"))
        session.commit()
        session.execute(text("SELECT count(*) FROM protocol"))
    assert _hits(job_source) == 0


def test_context_ends_with_the_section_and_is_not_carried_over_by_the_pool(monitored_engine, job_source):
    with Session(bind=monitored_engine) as session:
        with system_scope(session, "job:test"):
            session.execute(text("SELECT count(*) FROM protocol"))
        with tenant_scope(session, 1):
            session.execute(text("SELECT count(*) FROM protocol"))
        assert _hits(job_source) == 0
        session.execute(text("SELECT count(*) FROM protocol"))
        assert _hits(job_source) == 1
        session.commit()
    # Neue Session auf (vermutlich) derselben Pool-Verbindung: ohne Kontext wieder gezählt
    with Session(bind=monitored_engine) as session:
        session.execute(text("UPDATE protocol SET title = title WHERE false"))
    assert _hits(job_source) == 2


def test_route_template_is_used_instead_of_the_concrete_path():
    route = SimpleNamespace(path="/api/protocols/{protocol_id}")
    token = audit_context._request_scope.set({"type": "http", "method": "GET", "route": route, "path": "/api/protocols/123"})
    try:
        assert monitor.current_source() == "GET /api/protocols/{protocol_id}"
    finally:
        audit_context._request_scope.reset(token)
    token = audit_context._request_scope.set({"type": "http", "method": "GET", "path": "/api/public/share/geheim"})
    try:
        assert monitor.current_source() == "unrouted"
    finally:
        audit_context._request_scope.reset(token)


def test_flush_counts_per_day_and_samples_each_source_once(monitored_engine, job_source):
    cleanup = create_engine(settings.database_url, future=True)
    try:
        for _round in range(2):
            with Session(bind=monitored_engine) as session:
                session.execute(text("SELECT count(*) FROM protocol"))
                session.execute(text("SELECT count(*) FROM stored_file"))
            assert monitor.flush() >= 1
        with cleanup.connect() as conn:
            row = conn.execute(
                text("SELECT count, tables FROM rls_unscoped_query WHERE day = current_date AND source = :s"), {"s": job_source}
            ).one()
            assert row.count == 4
            assert set(row.tables.split(",")) == {"protocol", "stored_file"}
            samples = conn.execute(
                text("SELECT error_message FROM system_error_log WHERE error_type = 'RlsUnscopedQuery' AND error_message LIKE :m"),
                {"m": f"%{job_source}%"},
            ).scalars().all()
            assert len(samples) == 1
            assert "nichts gesperrt" in samples[0]
    finally:
        with cleanup.begin() as conn:
            conn.execute(text("DELETE FROM rls_unscoped_query WHERE source = :s"), {"s": job_source})
            conn.execute(text("DELETE FROM system_error_log WHERE error_type = 'RlsUnscopedQuery' AND error_message LIKE :m"), {"m": f"%{job_source}%"})
        cleanup.dispose()


def test_system_status_shows_the_measurement(db, monkeypatch):
    from app.services import system_health_service

    db.execute(
        text("INSERT INTO rls_unscoped_query (day, source, tables, count) VALUES (current_date, 'GET /api/x', 'protocol', 7)")
    )
    monkeypatch.setattr(settings, "rls_unscoped_monitor", True)
    check = system_health_service._check_rls_unscoped(db)
    assert check.status == "ok"
    assert check.params["hits"] >= 7
    assert "GET /api/x (7)" in check.params["top"]
    monkeypatch.setattr(settings, "rls_unscoped_monitor", False)
    assert system_health_service._check_rls_unscoped(db).status == "unknown"


def test_session_resolution_is_a_known_path_and_not_counted(monitored_engine, job_source):
    from app.auth_security import sessions
    from app.core.security import create_session_token, get_optional_current_user
    from tests.factories import make_app_user, make_tenant

    with Session(bind=monitored_engine) as session:
        tenant = make_tenant(session, "Monitor Sitzung")
        user = make_app_user(session, email="monitor-session@example.com", tenant_id=tenant.id, role_code="writer")
        record = sessions.create(session, user_id=user.id, tenant_id=tenant.id, mfa=False, amr=["pwd"])
        session.flush()
        token = create_session_token(user.id, sid=str(record.id))
        monitor.take_hits()
        session.expire_all()
        current = get_optional_current_user(request=None, db=session, session_cookie=token)
        assert current is not None
        assert _hits(job_source) == 0
        session.rollback()


def _route_scope_dependency(router, path: str):
    route = next(route for route in router.routes if getattr(route, "path", None) == path)
    calls = [dep.dependency for dep in [*router.dependencies, *route.dependencies]]
    return next(call for call in calls if getattr(call, "__qualname__", "").startswith("system_scope_dependency"))


def test_system_status_threat_detection_runs_in_system_context(monitored_engine, job_source):
    """Prod-Messung M15: GET /system-status/summary las auth_event (threats.detect) ohne Kontext.
    Die Route erklärt jetzt einen Systemkontext; dieselbe Abfrage zählt damit nicht mehr."""
    from app.api.routes import system_status
    from app.auth_security import threats

    with Session(bind=monitored_engine) as session:
        threats.detect(session)  # Gegenprobe: ohne Kontext gezählt
        assert _hits(job_source) > 0
        session.rollback()
        monitor.take_hits()
        _route_scope_dependency(system_status.router, "/system-status/summary")(db=session)
        threats.detect(session)
        assert _hits(job_source) == 0
        assert session.info.get("rls_system_reason") == "public:system_status"
        session.rollback()


def test_caldav_routes_declare_a_system_context():
    """CalDAV ohne Sitzung (Basic Auth): die Verbindungssuche läuft im Systemkontext, danach
    bindet die Anmeldung den Mandanten der Verbindung."""
    from app.api.routes import caldav

    assert any(getattr(dep.dependency, "__qualname__", "").startswith("system_scope_dependency") for dep in caldav.router.dependencies)
