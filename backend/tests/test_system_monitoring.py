"""Tests für das Systemmonitoring: Auswertung der Docker-Daten (system_health_service), Ableitung
und Benachrichtigung von Problemen (system_alert_service), ntfy-Einstellungen und die Endpunkte
/api/admin/system-status, /api/admin/notifications* und /api/system-status/summary."""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.api.routes import admin as admin_routes
from app.api.routes import system_status as system_status_routes
from app.core.admin_security import CurrentAdmin
from app.models import PlatformNotificationSettings, SystemAlertState, SystemHealthEvent
from app.schemas.admin import ContainerStatusRead, HealthCheckRead, JobStatusOverview, NotificationSettingsWrite, SystemHealthSnapshot
from app.services import ntfy_client, system_alert_service, system_health_service
from app.services.notification_settings_service import NotificationSettingsService

NOW = datetime(2026, 10, 11, 12, 0, tzinfo=timezone.utc)


class _FakeRequest:
    def __init__(self, headers: dict[str, str] | None = None) -> None:
        self.headers = headers or {}
        self.client = type("Client", (), {"host": "127.0.0.1"})()


def _admin() -> CurrentAdmin:
    return CurrentAdmin(admin_id=1, admin_public_id=uuid.uuid4(), email="admin@example.com", display_name="Test Admin", role="owner")


def _container(service: str = "backend", *, one_shot: bool = False, **overrides) -> ContainerStatusRead:
    values = dict(
        name=f"hocx-{service}-1", service=service, container_id="abc123def456", state="running", health="healthy",
        started_at=NOW - timedelta(hours=1), status="ok",
    )
    values.update(overrides)
    return system_health_service.evaluate_container(ContainerStatusRead(**values), one_shot=one_shot)


def _snapshot(*, containers=None, checks=None, collected_at=NOW) -> SystemHealthSnapshot:
    return SystemHealthSnapshot(
        collected_at=collected_at, docker_configured=True, docker_available=True,
        containers=containers or [_container()], checks=checks or [HealthCheckRead(key="postgres", status="ok")],
    )


@pytest.fixture
def clean_state(db, monkeypatch):
    # Die Test-DB teilen sich alle Tests; echte Loops (lifespan smoke) schreiben dort Job-Zeilen.
    db.execute(text("DELETE FROM system_job_status"))
    db.execute(text("DELETE FROM system_alert_state"))
    db.execute(text("DELETE FROM system_health_event"))
    db.execute(text("DELETE FROM platform_notification_settings"))
    # Registrierte Loops ohne Lauf gelten erst 30 min nach Prozessstart als Problem.
    monkeypatch.setattr(system_alert_service, "_PROCESS_STARTED_AT", NOW)
    return db


@pytest.fixture
def no_jobs(monkeypatch):
    """Alarm-Tests ohne Job-Probleme: mit geleerter Job-Tabelle gälten sonst alle registrierten
    Loops als "nie gelaufen" und würden Zählungen verfälschen."""

    class _NoJobs:
        def get_overview(self, db, *, now=None):
            return JobStatusOverview(items=[], generated_at=now or NOW)

    monkeypatch.setattr(system_alert_service, "AdminJobStatusService", _NoJobs)


@pytest.fixture
def sent(monkeypatch, no_jobs):
    messages: list[ntfy_client.NtfyMessage] = []
    monkeypatch.setattr(ntfy_client, "send", lambda *, server_url, topic, token, message: messages.append(message))
    return messages


def _enable_ntfy(db) -> None:
    NotificationSettingsService().update(db, NotificationSettingsWrite(
        ntfy_enabled=True, ntfy_server_url="https://ntfy.example", ntfy_topic="hocx-alerts", admin_url="https://admin.example",
    ))


# ── system_health_service ────────────────────────────────────────────────────────────────


def test_evaluate_container_flags_unhealthy_stopped_oom_and_memory():
    assert _container().status == "ok"
    assert _container(health="unhealthy").reasons == ["unhealthy"]
    stopped = _container(state="exited", health=None, exit_code=137, oom_killed=True)
    assert stopped.status == "critical" and stopped.reasons == ["not_running", "oom_killed"]
    memory = _container(memory_bytes=900, memory_limit_bytes=1000)
    assert (memory.status, memory.reasons) == ("warning", ["memory_high"])


def test_container_memory_thresholds_warn_at_85_and_critical_at_95_percent(monkeypatch):
    """1.10.2 (Prod-OOM 2.12.2026): Warnung früher (85 %), kritisch vor dem OOM-Kill (95 %), konfigurierbar."""
    from app.core.config import settings

    assert _container(memory_bytes=840, memory_limit_bytes=1000).reasons == []
    assert _container(memory_bytes=850, memory_limit_bytes=1000).reasons == ["memory_high"]
    critical = _container(memory_bytes=950, memory_limit_bytes=1000)
    assert (critical.status, critical.reasons) == ("critical", ["memory_critical"])
    problems = system_alert_service.derive_problems(_snapshot(containers=[critical]), JobStatusOverview(items=[], generated_at=NOW), now=NOW)
    alarm = [problem for problem in problems if problem.reason == "memory_critical"]
    assert len(alarm) == 1 and alarm[0].severity == "critical"
    monkeypatch.setattr(settings, "container_memory_warning_ratio", 0.7)
    monkeypatch.setattr(settings, "container_memory_critical_ratio", 0.8)
    assert _container(memory_bytes=750, memory_limit_bytes=1000).reasons == ["memory_high"]
    assert _container(memory_bytes=800, memory_limit_bytes=1000).reasons == ["memory_critical"]


MIB = 1024 * 1024


def _docker_stats_v2(*, anon_mib: int, shmem_mib: int, active_file_mib: int, inactive_file_mib: int, limit_mib: int = 1536) -> dict:
    """Docker-Stats wie von /containers/<id>/stats?stream=false auf einem cgroup-v2-Host (gekürzt)."""
    file_mib = active_file_mib + inactive_file_mib + shmem_mib  # v2: shmem zählt in `file`
    kernel_mib = 22
    return {"memory_stats": {
        "usage": (anon_mib + file_mib + kernel_mib) * MIB,
        "limit": limit_mib * MIB,
        "stats": {
            "anon": anon_mib * MIB, "file": file_mib * MIB, "kernel": kernel_mib * MIB, "kernel_stack": 1 * MIB,
            "shmem": shmem_mib * MIB, "file_mapped": 150 * MIB, "file_dirty": 0, "file_writeback": 0,
            "active_anon": (anon_mib + shmem_mib) * MIB, "inactive_anon": 0,
            "active_file": active_file_mib * MIB, "inactive_file": inactive_file_mib * MIB,
            "unevictable": 0, "slab_reclaimable": 12 * MIB, "slab_unreclaimable": 6 * MIB,
            "pgfault": 2_812_331, "pgmajfault": 312, "workingset_refault_file": 1201,
        },
    }}


def _docker_stats_v1(*, rss_mib: int, shmem_mib: int, active_file_mib: int, inactive_file_mib: int, limit_mib: int = 1536) -> dict:
    """Docker-Stats auf einem cgroup-v1-Host: eigene Zähler plus hierarchische `total_*`."""
    cache_mib = active_file_mib + inactive_file_mib + shmem_mib
    counters = {
        "cache": cache_mib * MIB, "rss": rss_mib * MIB, "rss_huge": 0, "shmem": shmem_mib * MIB, "mapped_file": 150 * MIB,
        "dirty": 0, "writeback": 0, "pgpgin": 912_345, "pgpgout": 541_002, "pgfault": 2_812_331, "pgmajfault": 312,
        "active_anon": (rss_mib + shmem_mib) * MIB, "inactive_anon": 0,
        "active_file": active_file_mib * MIB, "inactive_file": inactive_file_mib * MIB, "unevictable": 0,
    }
    return {"memory_stats": {
        "usage": (rss_mib + cache_mib + 20) * MIB,
        "max_usage": (rss_mib + cache_mib + 60) * MIB,
        "limit": limit_mib * MIB,
        "stats": {**counters, **{f"total_{key}": value for key, value in counters.items()}, "hierarchical_memory_limit": limit_mib * MIB},
    }}


def _db_container(stats: dict) -> ContainerStatusRead:
    summary = {"Id": "f" * 64, "Names": ["/hocx-db-1"], "Image": "postgres:17-alpine", "State": "running"}
    details = {
        "Id": "f" * 64, "Name": "/hocx-db-1", "RestartCount": 0,
        "Config": {"Image": "postgres:17-alpine", "Labels": {"com.docker.compose.service": "db"}},
        "State": {"Status": "running", "StartedAt": "2026-11-30T10:00:00.000000000Z", "Health": {"Status": "healthy", "Log": []}},
        "HostConfig": {"RestartPolicy": {"Name": "unless-stopped"}},
    }
    return system_health_service._container_from_docker(summary, details, stats)


@pytest.mark.parametrize("make_stats", [
    lambda: _docker_stats_v2(anon_mib=180, shmem_mib=140, active_file_mib=1050, inactive_file_mib=60),
    lambda: _docker_stats_v1(rss_mib=180, shmem_mib=140, active_file_mib=1050, inactive_file_mib=60),
], ids=["cgroup-v2", "cgroup-v1"])
def test_page_cache_does_not_trigger_memory_warning(make_stats):
    """Prod-Fehlalarm (1.9.1): db mit 1.4 von 1.5 GB «belegt», fast alles aktiver Page-Cache."""
    container = _db_container(make_stats())
    assert container.memory_limit_bytes == 1536 * MIB
    assert container.memory_bytes / container.memory_limit_bytes >= system_health_service.CONTAINER_MEMORY_WARNING_RATIO
    assert container.memory_cache_bytes == 1050 * MIB
    assert container.memory_unreclaimable_bytes == (180 + 140) * MIB
    assert (container.status, container.reasons) == ("ok", [])


@pytest.mark.parametrize("make_stats", [
    lambda: _docker_stats_v2(anon_mib=1300, shmem_mib=140, active_file_mib=40, inactive_file_mib=10),
    lambda: _docker_stats_v1(rss_mib=1300, shmem_mib=140, active_file_mib=40, inactive_file_mib=10),
], ids=["cgroup-v2", "cgroup-v1"])
def test_unreclaimable_memory_near_the_limit_warns(make_stats):
    container = _db_container(make_stats())
    assert container.memory_unreclaimable_bytes == 1440 * MIB
    assert (container.status, container.reasons) == ("warning", ["memory_high"])
    problems = system_alert_service.derive_problems(_snapshot(containers=[container]), JobStatusOverview(items=[], generated_at=NOW), now=NOW)
    memory = [problem for problem in problems if problem.reason == "memory_high"]
    assert len(memory) == 1 and "94 % des Limits belegt (ohne Cache)" in memory[0].message


def test_memory_without_cgroup_counters_falls_back_to_usage_minus_inactive_cache():
    stats = {"memory_stats": {"usage": 1450 * MIB, "limit": 1536 * MIB, "stats": {"inactive_file": 30 * MIB}}}
    container = _db_container(stats)
    assert container.memory_bytes == 1420 * MIB
    assert container.memory_cache_bytes is None and container.memory_unreclaimable_bytes is None
    assert container.reasons == ["memory_high"]
    assert _db_container({}).memory_bytes is None and _db_container({}).reasons == []


def test_evaluate_container_accepts_cleanly_finished_one_shot_service():
    done = _container("storage-init", one_shot=True, state="exited", health=None, exit_code=0)
    assert (done.status, done.reasons) == ("ok", [])
    failed = _container("storage-init", one_shot=True, state="exited", health=None, exit_code=1)
    assert (failed.status, failed.reasons) == ("critical", ["not_running"])
    # Dauerdienste bleiben kritisch, auch wenn sie mit Exit 0 enden.
    assert _container(state="exited", health=None, exit_code=0).reasons == ["not_running"]


@pytest.mark.parametrize(
    ("image", "tag"),
    [
        ("ghcr.io/acme/hocx-backend:1.2.0", "1.2.0"),
        ("redis:7-alpine", "7-alpine"),
        ("clamav/clamav@sha256:9cb27d7660bd", None),
        ("localhost:5000/hocx-backend", None),
        (None, None),
    ],
)
def test_image_tag(image, tag):
    assert system_health_service.image_tag(image) == tag


def test_parse_clamav_version():
    version, signatures = system_health_service.parse_clamav_version("ClamAV 1.4.3/27790/Sat Oct 11 08:23:03 2026")
    assert version == "27790"
    assert signatures == datetime(2026, 10, 11, 8, 23, 3, tzinfo=timezone.utc)
    assert system_health_service.parse_clamav_version("ClamAV 1.4.3") == (None, None)


def test_cpu_percent_from_docker_stats():
    stats = {
        "cpu_stats": {"cpu_usage": {"total_usage": 2_000_000}, "system_cpu_usage": 20_000_000, "online_cpus": 4},
        "precpu_stats": {"cpu_usage": {"total_usage": 1_000_000}, "system_cpu_usage": 10_000_000},
    }
    assert system_health_service._cpu_percent(stats) == 40.0
    assert system_health_service._cpu_percent({"cpu_stats": {}, "precpu_stats": {}}) is None


def test_detect_container_restarts_ignores_recreated_containers(clean_state):
    db = clean_state
    previous = _snapshot(containers=[_container("backend"), _container("frontend", container_id="old000000000")])
    current = _snapshot(containers=[
        _container("backend", started_at=NOW, restart_count=1),  # gleiche ID, neuer Start -> Neustart
        _container("frontend", container_id="new000000000", started_at=NOW),  # neue ID -> Deploy
    ])

    system_health_service.detect_container_restarts(db, previous, current)

    events = db.scalars(select(SystemHealthEvent)).all()
    assert [(event.kind, event.subject) for event in events] == [("container_restart", "container:backend")]


def test_collect_checks_turns_unreachable_services_into_findings(clean_state, monkeypatch):
    monkeypatch.setattr(system_health_service, "_check_redis", lambda: (_ for _ in ()).throw(ConnectionError("refused")))
    monkeypatch.setattr(system_health_service, "_check_clamav", lambda now: (_ for _ in ()).throw(ConnectionError("no clamd")))

    checks = {check.key: check for check in system_health_service.collect_checks(clean_state, NOW)}

    assert checks["postgres"].status == "ok"
    assert (checks["redis"].status, checks["redis"].error) == ("critical", "ConnectionError: refused")
    assert checks["clamav"].status == "critical"
    # Ohne Verbindung ist das Signaturalter unbekannt - kein zweiter Alarm.
    assert checks["clamav_signatures"].status == "unknown"


class _FakeResponse:
    def __init__(self, body: bytes):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def test_document_verification_check_expects_a_miss_for_the_probe_hash(monkeypatch):
    sent = {}

    def fake_urlopen(request, timeout):
        sent.update(url=request.full_url, body=json.loads(request.data), timeout=timeout)
        return _FakeResponse(b'{"found": false}')

    monkeypatch.setattr(system_health_service.urllib.request, "urlopen", fake_urlopen)
    check = system_health_service._check_document_verification()
    assert check.status == "ok" and "latencyMs" in check.params
    assert sent["url"].endswith("/api/public/verify") and sent["body"] == {"sha256": "0" * 64}


def test_document_verification_check_fails_on_unexpected_answer_or_outage(clean_state, monkeypatch):
    monkeypatch.setattr(system_health_service.urllib.request, "urlopen", lambda *a, **k: _FakeResponse(b'{"found": true}'))
    checks = {check.key: check for check in system_health_service.collect_checks(clean_state, NOW)}
    assert checks["document_verification"].status == "critical" and "Unerwartete Antwort" in checks["document_verification"].error

    monkeypatch.setattr(system_health_service.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(ConnectionError("refused")))
    check = system_health_service._run_check("document_verification", system_health_service._check_document_verification)[0]
    problems = system_alert_service.derive_problems(_snapshot(checks=[check]), JobStatusOverview(items=[], generated_at=NOW), now=NOW)
    problem = next(item for item in problems if item.key == "check:document_verification")
    assert problem.severity == "critical" and problem.title == "Öffentliche Prüfseite nicht erreichbar"


# ── system_alert_service.derive_problems ─────────────────────────────────────────────────


def _jobs(db):
    from app.services.admin_job_status_service import AdminJobStatusService

    return AdminJobStatusService().get_overview(db, now=NOW)


def test_derive_problems_ignores_freshly_starting_containers(clean_state):
    snapshot = _snapshot(containers=[_container(health="starting", started_at=NOW - timedelta(minutes=2))])
    problems = system_alert_service.derive_problems(snapshot, _jobs(clean_state), now=NOW)
    assert [problem for problem in problems if problem.source != "job"] == []


def test_derive_problems_covers_containers_checks_jobs_and_stale_snapshot(clean_state):
    db = clean_state
    db.execute(text("SELECT record_job_run('export_cleanup', 'failure', now(), now(), 'OSError: disk full', TRUE)"))
    snapshot = _snapshot(
        containers=[_container("backend", health="unhealthy", health_output="TimeoutError: timed out")],
        checks=[HealthCheckRead(key="storage", status="critical", params={"freePercent": 3, "freeGb": 2, "totalGb": 80})],
        collected_at=NOW - timedelta(minutes=10),
    )

    problems = {problem.key: problem for problem in system_alert_service.derive_problems(
        snapshot, _jobs(db), now=NOW, restart_counts={"frontend": 4},
    )}

    assert problems["monitor:snapshot"].severity == "critical"
    assert (problems["container:backend"].reason, problems["container:backend"].severity) == ("unhealthy", "critical")
    assert "TimeoutError" in problems["container:backend"].message
    assert problems["container:frontend:restarts"].reason == "restart_loop"
    assert problems["check:storage"].title == "Speicherplatz knapp"
    assert (problems["job:export_cleanup"].reason, problems["job:export_cleanup"].severity) == ("failing", "warning")
    # Registrierte Loops ohne Lauf: Warnung (gemeldet erst nach der Schonfrist). Host-Cronjobs nie.
    assert problems["job:log_cleanup"].reason == "never_run"
    assert "job:backup_db" not in problems


# ── system_alert_service.evaluate_and_notify ─────────────────────────────────────────────


def test_problem_is_announced_only_after_grace_period_then_resolved(clean_state, sent):
    db = clean_state
    _enable_ntfy(db)
    unhealthy = _snapshot(containers=[_container(health="unhealthy")])

    system_alert_service.evaluate_and_notify(db, unhealthy, now=NOW)
    assert sent == []  # Karenzzeit: ein Deploy soll keinen Alarm auslösen
    system_alert_service.evaluate_and_notify(db, unhealthy, now=NOW + timedelta(seconds=120))
    assert [message.title for message in sent] == ["[hocX] Container backend ist unhealthy"]
    assert sent[0].click == "https://admin.example/admin/system"
    assert sent[0].priority == 4

    system_alert_service.evaluate_and_notify(db, _snapshot(collected_at=NOW + timedelta(seconds=150)), now=NOW + timedelta(seconds=150))
    assert sent[-1].title == "[hocX] Behoben: Container backend ist unhealthy"
    assert db.scalars(select(SystemAlertState)).all() == []
    kinds = [event.kind for event in db.scalars(select(SystemHealthEvent).order_by(SystemHealthEvent.id))]
    assert kinds == ["problem", "resolved"]


def test_problem_that_disappears_within_grace_period_leaves_no_trace(clean_state, sent):
    db = clean_state
    _enable_ntfy(db)
    system_alert_service.evaluate_and_notify(db, _snapshot(containers=[_container(health="unhealthy")]), now=NOW)
    system_alert_service.evaluate_and_notify(db, _snapshot(collected_at=NOW + timedelta(seconds=30)), now=NOW + timedelta(seconds=30))

    assert sent == []
    assert db.scalars(select(SystemHealthEvent)).all() == []


def test_escalation_and_reminder(clean_state, sent):
    db = clean_state
    _enable_ntfy(db)
    warning = _snapshot(checks=[HealthCheckRead(key="storage", status="warning", params={"freePercent": 10, "freeGb": 8, "totalGb": 80})])
    critical = _snapshot(checks=[HealthCheckRead(key="storage", status="critical", params={"freePercent": 3, "freeGb": 2, "totalGb": 80})])

    for offset in (0, 120):
        system_alert_service.evaluate_and_notify(db, warning.model_copy(update={"collected_at": NOW + timedelta(seconds=offset)}), now=NOW + timedelta(seconds=offset))
    system_alert_service.evaluate_and_notify(db, critical.model_copy(update={"collected_at": NOW + timedelta(seconds=150)}), now=NOW + timedelta(seconds=150))
    later = NOW + timedelta(hours=7)
    system_alert_service.evaluate_and_notify(db, critical.model_copy(update={"collected_at": later}), now=later)

    assert [message.title for message in sent] == [
        "[hocX] Speicherplatz knapp",
        "[hocX] Verschärft: Speicherplatz knapp",
        "[hocX] Weiterhin: Speicherplatz knapp",
    ]


def test_many_simultaneous_changes_are_sent_as_one_summary(clean_state, sent):
    db = clean_state
    _enable_ntfy(db)
    snapshot = _snapshot(containers=[_container(f"svc{index}", health="unhealthy") for index in range(7)])
    system_alert_service.evaluate_and_notify(db, snapshot, now=NOW)
    system_alert_service.evaluate_and_notify(db, snapshot.model_copy(update={"collected_at": NOW + timedelta(seconds=120)}), now=NOW + timedelta(seconds=120))

    assert len(sent) == 1
    assert sent[0].title == "[hocX] 7 Statusänderungen"
    assert sent[0].message.count("•") == 7


def test_events_are_recorded_even_without_ntfy(clean_state, sent):
    db = clean_state
    snapshot = _snapshot(containers=[_container(health="unhealthy")])
    system_alert_service.evaluate_and_notify(db, snapshot, now=NOW)
    system_alert_service.evaluate_and_notify(db, snapshot.model_copy(update={"collected_at": NOW + timedelta(seconds=120)}), now=NOW + timedelta(seconds=120))

    assert sent == []
    assert [event.kind for event in db.scalars(select(SystemHealthEvent))] == ["problem"]


def test_send_failure_is_kept_on_settings_and_logged_once(clean_state, monkeypatch):
    db = clean_state
    _enable_ntfy(db)

    def _fail(**_kwargs):
        raise ntfy_client.NtfyError("ntfy nicht erreichbar: connection refused")

    monkeypatch.setattr(ntfy_client, "send", _fail)
    logged = []
    monkeypatch.setattr(system_alert_service, "record_system_error", lambda db, *, exc: logged.append(exc))
    snapshot = _snapshot(containers=[_container(health="unhealthy")])
    for offset in (0, 120, 150):
        when = NOW + timedelta(seconds=offset)
        db.execute(text("DELETE FROM system_health_event"))
        db.execute(text("UPDATE system_alert_state SET notified_severity = NULL"))
        system_alert_service.evaluate_and_notify(db, snapshot.model_copy(update={"collected_at": when}), now=when)

    row = db.get(PlatformNotificationSettings, 1)
    assert row.last_send_error == "ntfy nicht erreichbar: connection refused"
    assert len(logged) == 1



class _TruncatedResponse(_FakeResponse):
    def read(self):
        import http.client

        raise http.client.IncompleteRead(b"{", 120)


@pytest.mark.parametrize("failure", ["truncated", "bad_status"])
def test_broken_ntfy_response_is_a_send_error(monkeypatch, failure):
    """http.client.HTTPException (abgebrochene Antwort, kaputte Statuszeile hinter einem Proxy) ist
    kein OSError. Ohne Abbildung auf NtfyError lief der Fehler am Fehlerpfad von _send_all vorbei:
    kein last_send_error, Tick fehlgeschlagen, Fehlerprotokoll-Eintrag bei jedem Tick."""
    import http.client

    def fake_urlopen(request, timeout):
        if failure == "truncated":
            return _TruncatedResponse(b"")
        raise http.client.BadStatusLine("garbage")

    monkeypatch.setattr(ntfy_client.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(ntfy_client.NtfyError):
        ntfy_client.send(server_url="https://ntfy.example.com", topic="t", token=None, message=ntfy_client.NtfyMessage(title="x", message="y"))

# ── Einstellungen und Endpunkte ──────────────────────────────────────────────────────────


def test_notification_settings_validation_and_token_handling(clean_state):
    db = clean_state
    service = NotificationSettingsService()
    with pytest.raises(ValueError):
        service.update(db, NotificationSettingsWrite(ntfy_enabled=True, ntfy_server_url=None, ntfy_topic="x"))
    with pytest.raises(ValueError):
        service.update(db, NotificationSettingsWrite(ntfy_enabled=False, ntfy_server_url="ftp://ntfy.example"))
    with pytest.raises(ValueError):
        service.update(db, NotificationSettingsWrite(ntfy_enabled=False, ntfy_topic="mit leerzeichen"))

    result = service.update(db, NotificationSettingsWrite(
        ntfy_enabled=True, ntfy_server_url="https://ntfy.example/", ntfy_topic="hocx", ntfy_token="tk_secret",
    ))
    assert (result.ntfy_server_url, result.ntfy_token_set) == ("https://ntfy.example", True)
    row = db.get(PlatformNotificationSettings, 1)
    assert row.ntfy_token_encrypted and "tk_secret" not in row.ntfy_token_encrypted

    # None = unverändert, "" = entfernen
    assert service.update(db, NotificationSettingsWrite(ntfy_enabled=True, ntfy_server_url="https://ntfy.example", ntfy_topic="hocx")).ntfy_token_set
    assert not service.update(db, NotificationSettingsWrite(ntfy_enabled=True, ntfy_server_url="https://ntfy.example", ntfy_topic="hocx", ntfy_token="")).ntfy_token_set


def test_test_notification_route_reports_errors_instead_of_raising(clean_state, monkeypatch):
    db = clean_state
    _enable_ntfy(db)
    monkeypatch.setattr(ntfy_client, "send", lambda **_kwargs: (_ for _ in ()).throw(ntfy_client.NtfyError("HTTP 403")))

    result = admin_routes.send_test_notification(db=db, current_admin=_admin())

    assert (result.ok, result.error) == (False, "HTTP 403")


def test_status_token_is_shown_only_once(clean_state):
    """Admin-Redesign §8.1 Nr. 5: Klartext-Token nur in der Antwort aufs Rotieren, danach maskiert."""
    db = clean_state
    rotated = admin_routes.rotate_status_token(db=db, current_admin=_admin())
    assert rotated.status_token and rotated.status_url and rotated.status_token in rotated.status_url
    masked = admin_routes.get_notification_settings(db=db, current_admin=_admin())
    assert masked.status_token is None and masked.status_url is None
    assert masked.status_token_set is True and masked.status_token_hint == rotated.status_token[-4:]


def test_summary_endpoint_requires_token_and_reports_status(clean_state, monkeypatch):
    db = clean_state
    token = admin_routes.rotate_status_token(db=db, current_admin=_admin()).status_token
    snapshots = {"current": _snapshot(collected_at=datetime.now(timezone.utc))}
    monkeypatch.setattr(system_health_service, "load_snapshot", lambda: snapshots["current"])

    with pytest.raises(HTTPException) as denied:
        system_status_routes.system_status_summary(_FakeRequest(), token="falsch", db=db)
    assert denied.value.status_code == 401

    ok = system_status_routes.system_status_summary(_FakeRequest({"authorization": f"Bearer {token}"}), token=None, db=db)
    assert ok.status_code == 200
    assert json.loads(ok.body)["status"] in ("ok", "warning")

    snapshots["current"] = _snapshot(collected_at=datetime.now(timezone.utc), containers=[_container(health="unhealthy")])
    critical = system_status_routes.system_status_summary(_FakeRequest(), token=token, db=db)
    assert (critical.status_code, json.loads(critical.body)["status"]) == (503, "critical")

    snapshots["current"] = None
    stale = system_status_routes.system_status_summary(_FakeRequest(), token=token, db=db)
    assert (stale.status_code, json.loads(stale.body)["status"]) == (503, "stale")


def test_system_status_route_combines_snapshot_problems_and_events(clean_state, monkeypatch):
    db = clean_state
    monkeypatch.setattr(system_health_service, "load_snapshot", lambda: _snapshot(collected_at=datetime.now(timezone.utc), containers=[_container(health="unhealthy")]))
    db.add(SystemHealthEvent(kind="container_restart", subject="container:backend", reason="restarted", severity="warning", title="t", message="m"))
    db.flush()

    result = admin_routes.get_system_status(db=db, current_admin=_admin())

    assert result.stale is False
    assert [problem.key for problem in result.problems if problem.source == "container"] == ["container:backend"]
    assert [event.kind for event in result.events] == ["container_restart"]


def test_never_run_is_announced_only_after_startup_grace_and_survives_restarts(clean_state, sent, monkeypatch):
    db = clean_state
    _enable_ntfy(db)

    class _OneNeverRun:
        def get_overview(self, db, *, now=None):
            from app.services.admin_job_status_service import AdminJobStatusService

            overview = AdminJobStatusService().get_overview(db, now=now)
            return overview.model_copy(update={"items": [item for item in overview.items if item.name == "log_cleanup"]})

    monkeypatch.setattr(system_alert_service, "AdminJobStatusService", _OneNeverRun)
    snapshot = _snapshot()
    for minutes in (0, 5, 20):
        when = NOW + timedelta(minutes=minutes)
        system_alert_service.evaluate_and_notify(db, snapshot.model_copy(update={"collected_at": when}), now=when)
    assert sent == []  # Schonfrist nach dem Start (30 min) noch nicht vorbei

    when = NOW + timedelta(minutes=31)
    system_alert_service.evaluate_and_notify(db, snapshot.model_copy(update={"collected_at": when}), now=when)
    assert [message.title for message in sent] == ["[hocX] Job log_cleanup ist noch nie gelaufen"]

    # Backend-Neustart: neue Schonfrist, aber das offene Problem wird nicht "behoben" gemeldet.
    monkeypatch.setattr(system_alert_service, "_PROCESS_STARTED_AT", when)
    later = when + timedelta(minutes=1)
    system_alert_service.evaluate_and_notify(db, snapshot.model_copy(update={"collected_at": later}), now=later)
    assert len(sent) == 1


# ── Audit 08 (2026-11): Zustellung erst nach Versand, Fehler in DB-Prüfungen ───────────


def test_alert_that_could_not_be_delivered_is_resent_after_ntfy_recovers(clean_state, sent, monkeypatch):
    db = clean_state
    _enable_ntfy(db)
    working_send = ntfy_client.send

    def _down(**_kwargs):
        raise ntfy_client.NtfyError("ntfy nicht erreichbar")

    monkeypatch.setattr(system_alert_service, "record_system_error", lambda db, *, exc: None)
    unhealthy = _snapshot(containers=[_container(health="unhealthy")])
    system_alert_service.evaluate_and_notify(db, unhealthy, now=NOW)
    monkeypatch.setattr(ntfy_client, "send", _down)
    system_alert_service.evaluate_and_notify(db, unhealthy, now=NOW + timedelta(seconds=120))
    event = db.scalars(select(SystemHealthEvent)).one()
    assert event.notified_at is None  # nicht zugestellt = nicht gemeldet

    monkeypatch.setattr(ntfy_client, "send", working_send)
    system_alert_service.evaluate_and_notify(db, unhealthy, now=NOW + timedelta(seconds=150))
    assert [message.title for message in sent] == ["[hocX] Container backend ist unhealthy"]
    db.refresh(event)
    assert event.notified_at is not None
    # Kein zweites Ereignis, kein zweiter Versand
    system_alert_service.evaluate_and_notify(db, unhealthy, now=NOW + timedelta(seconds=180))
    assert len(sent) == 1
    assert len(db.scalars(select(SystemHealthEvent)).all()) == 1


def test_alerts_raised_while_ntfy_was_off_are_sent_once_it_is_enabled(clean_state, sent):
    db = clean_state
    unhealthy = _snapshot(containers=[_container(health="unhealthy")])
    system_alert_service.evaluate_and_notify(db, unhealthy, now=NOW)
    system_alert_service.evaluate_and_notify(db, unhealthy, now=NOW + timedelta(seconds=120))
    assert sent == []
    _enable_ntfy(db)
    system_alert_service.evaluate_and_notify(db, unhealthy, now=NOW + timedelta(seconds=150))
    assert [message.title for message in sent] == ["[hocX] Container backend ist unhealthy"]


def test_failing_db_check_is_logged_once_and_reported_after_it_persists(clean_state, sent, monkeypatch):
    db = clean_state
    logged = []
    monkeypatch.setattr(system_health_service, "record_system_error", lambda db, *, exc: logged.append(exc))
    monkeypatch.setattr(system_health_service, "_reported_check_errors", {})

    def _broken():
        raise RuntimeError("column does not exist")

    class _FakeSession:  # _run_check rollt zurück - nicht die Test-Transaktion
        def rollback(self):
            pass

    for _ in range(3):
        result = system_health_service._run_check("backup", _broken, failure_status="unknown", db=_FakeSession())
    assert result[0].status == "unknown" and result[0].error
    assert len(logged) == 1  # gedrosselt

    _enable_ntfy(db)
    for minutes in (0, 5):
        when = NOW + timedelta(minutes=minutes)
        system_alert_service.evaluate_and_notify(db, _snapshot(checks=result, collected_at=when), now=when)
    assert sent == []  # längere Schonfrist für check_failed
    when = NOW + timedelta(minutes=20)
    system_alert_service.evaluate_and_notify(db, _snapshot(checks=result, collected_at=when), now=when)
    assert [message.title for message in sent] == ["[hocX] Prüfung Backup schlägt fehl"]


# ── Container-OOM (Prod 2.12.2026: Kills im Limit von backend und db blieben unsichtbar) ──


def test_restart_after_oom_is_recorded_as_critical_oom_event(clean_state):
    db = clean_state
    previous = _snapshot(containers=[_container("backend"), _container("db", container_id="db0000000000")])
    current = _snapshot(containers=[
        _container("backend", started_at=NOW, restart_count=1, oom_killed=True),
        _container("db", container_id="db0000000000", started_at=NOW, restart_count=1),  # normaler Neustart
    ])

    system_health_service.detect_container_restarts(db, previous, current)

    events = {event.subject: event for event in db.scalars(select(SystemHealthEvent))}
    assert (events["container:backend"].reason, events["container:backend"].severity) == ("oom_killed", "critical")
    assert (events["container:db"].reason, events["container:db"].severity) == ("restarted", "warning")


def test_container_oom_check_lists_recent_oom_restarts_only(clean_state):
    db = clean_state
    check = system_health_service._check_container_oom(db, NOW)
    assert (check.status, check.params["count"]) == ("ok", 0)

    def event(subject, reason, age):
        db.add(SystemHealthEvent(kind="container_restart", subject=subject, reason=reason, severity="critical", title="t", message="m", created_at=NOW - age))

    event("container:backend", "oom_killed", timedelta(hours=2))
    event("container:db", "oom_killed", timedelta(hours=30))  # ausserhalb 24 h
    event("container:redis", "restarted", timedelta(hours=1))  # kein OOM
    db.flush()

    check = system_health_service._check_container_oom(db, NOW)
    assert (check.status, check.params["services"], check.params["count"]) == ("critical", "backend", 1)
    assert check.key in {c.key for c in system_health_service.collect_checks(db, NOW)}


def test_container_oom_alert_is_sent_once_and_resolved(clean_state, sent):
    db = clean_state
    _enable_ntfy(db)
    oom = HealthCheckRead(key="container_oom", status="critical", params={"count": 1, "services": "db", "lastAt": "2026-10-11T11:00:00+00:00"})

    def run(offset, check):
        at = NOW + timedelta(seconds=offset)
        system_alert_service.evaluate_and_notify(db, _snapshot(checks=[check], collected_at=at), now=at)

    run(0, oom)
    assert sent == []  # Karenzzeit
    for offset in (120, 150, 180):
        run(offset, oom)
    assert [message.title for message in sent] == ["[hocX] Container wurde wegen Speichermangel beendet (OOM)"]
    assert sent[0].priority == 4 and "db" in sent[0].message
    run(240, HealthCheckRead(key="container_oom", status="ok", params={"count": 0, "services": "", "lastAt": ""}))
    assert sent[-1].title.startswith("[hocX] Behoben")


def test_container_oom_check_is_not_duplicated_by_container_problem():
    flagged = _container("db", state="exited", health=None, exit_code=137, oom_killed=True)
    check = HealthCheckRead(key="container_oom", status="critical", params={"count": 1, "services": "db", "lastAt": ""})
    problems = system_alert_service.derive_problems(_snapshot(containers=[flagged], checks=[check]), JobStatusOverview(items=[], generated_at=NOW), now=NOW)
    assert [problem.key for problem in problems] == ["container:db"]
    other = HealthCheckRead(key="container_oom", status="critical", params={"count": 1, "services": "backend", "lastAt": ""})
    problems = system_alert_service.derive_problems(_snapshot(containers=[flagged], checks=[other]), JobStatusOverview(items=[], generated_at=NOW), now=NOW)
    assert {problem.key for problem in problems} == {"container:db", "check:container_oom"}


# ── cgroup-v2-Zähler (Kernel beendet Kindprozess, Container läuft weiter) ──


@pytest.fixture
def fake_cgroup(tmp_path, monkeypatch):
    from app.core import cgroup_oom
    from app.core.config import settings

    monkeypatch.setattr(settings, "host_cgroup_root", str(tmp_path))
    (tmp_path / "cgroup.controllers").write_text("cpuset cpu io memory pids\n")

    def set_count(container_id: str, count: int, *, driver: str = "system.slice/docker-{id}.scope") -> None:
        directory = tmp_path / driver.format(id=container_id + "f" * 52)
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "memory.events").write_text(f"low 0\nhigh 0\nmax 12\noom 3\noom_kill {count}\noom_group_kill 0\n")

    return cgroup_oom, set_count, tmp_path


class _FakeRedis:
    def __init__(self):
        self.data = {}

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        self.data[key] = value


def test_cgroup_oom_counter_reading(fake_cgroup):
    cgroup_oom, set_count, root = fake_cgroup
    assert cgroup_oom.available() and cgroup_oom.oom_kill_count("db0000000000") is None
    set_count("db0000000000", 4)
    assert cgroup_oom.oom_kill_count("db0000000000") == 4
    set_count("abc123def456", 2, driver="docker/{id}")  # cgroupfs-Treiber
    assert cgroup_oom.oom_kill_count("abc123def456") == 2
    assert cgroup_oom.oom_kill_count("../../etc") is None
    (root / "cgroup.controllers").unlink()  # cgroup v1 bzw. kein Mount
    assert not cgroup_oom.available() and cgroup_oom.oom_kill_count("db0000000000") is None


def test_detect_oom_kills_reports_only_increases_after_baseline(clean_state, fake_cgroup, monkeypatch):
    db = clean_state
    _, set_count, _ = fake_cgroup
    redis = _FakeRedis()
    monkeypatch.setattr(system_health_service, "get_redis_sync", lambda: redis)
    snapshot = _snapshot(containers=[_container("db", container_id="db0000000000"), _container("backend")])
    set_count("db0000000000", 5)
    set_count("abc123def456", 0)

    system_health_service.detect_oom_kills(db, snapshot)  # erster Lauf: nur Startwert
    system_health_service.detect_oom_kills(db, snapshot)  # unverändert
    assert db.scalars(select(SystemHealthEvent)).all() == []

    set_count("db0000000000", 7)
    system_health_service.detect_oom_kills(db, snapshot)
    system_health_service.detect_oom_kills(db, snapshot)  # derselbe Stand meldet nicht erneut
    events = db.scalars(select(SystemHealthEvent)).all()
    assert [(e.subject, e.reason, e.severity) for e in events] == [("container:db", "oom_process_killed", "critical")]
    assert "2 Prozess" in events[0].message

    set_count("db0000000000", 0)  # neuer cgroup nach Container-Neustart: Zähler zurück, kein Ereignis
    system_health_service.detect_oom_kills(db, snapshot)
    assert len(db.scalars(select(SystemHealthEvent)).all()) == 1

    check = system_health_service._check_container_oom(db, datetime.now(timezone.utc))
    assert (check.status, check.params["services"], check.params["cgroup"]) == ("critical", "db", "ok")
    # Prozess-Kills sind keine Neustarts: kein «startet ständig neu»
    assert system_alert_service.recent_restart_counts(db, datetime.now(timezone.utc)) == {}


def test_detect_oom_kills_silent_without_cgroup_mount(clean_state, monkeypatch, tmp_path):
    from app.core.config import settings

    monkeypatch.setattr(settings, "host_cgroup_root", str(tmp_path / "fehlt"))
    monkeypatch.setattr(system_health_service, "get_redis_sync", lambda: pytest.fail("kein Redis-Zugriff ohne Mount"))
    system_health_service.detect_oom_kills(clean_state, _snapshot())
    check = system_health_service._check_container_oom(clean_state, NOW)
    assert (check.status, check.params["cgroup"]) == ("ok", "unavailable")


def test_cgroup_available_with_only_system_slice_mounted(tmp_path, monkeypatch):
    from app.core import cgroup_oom
    from app.core.config import settings

    monkeypatch.setattr(settings, "host_cgroup_root", str(tmp_path))
    assert not cgroup_oom.available()
    slice_dir = tmp_path / "system.slice"
    (slice_dir / ("docker-" + "ab" * 32 + ".scope")).mkdir(parents=True)
    (slice_dir / "cgroup.controllers").write_text("memory pids\n")
    (slice_dir / ("docker-" + "ab" * 32 + ".scope") / "memory.events").write_text("oom_kill 3\n")
    assert cgroup_oom.available() and cgroup_oom.oom_kill_count("abababababab") == 3


def test_summary_endpoint_limits_wrong_token_attempts(clean_state, monkeypatch):
    """Öffentlicher Token-Endpunkt: Fehlversuche je Quelle begrenzen (SECURITY-RULES 3.4)."""
    calls: list[tuple[str, int, int]] = []
    monkeypatch.setattr(system_status_routes, "enforce_rate_limit", lambda key, *, limit, period_seconds, fail_open=False: calls.append((key.split(":")[0], limit, period_seconds)))
    monkeypatch.setattr(system_status_routes, "rate_limit_source", lambda request: "203.0.113.9")

    with pytest.raises(HTTPException) as denied:
        system_status_routes.system_status_summary(_FakeRequest(), token="falsch", db=clean_state)

    assert denied.value.status_code == 401
    assert calls == [("status-token-failed", system_status_routes.STATUS_TOKEN_FAILURES_PER_MINUTE, 60)]
