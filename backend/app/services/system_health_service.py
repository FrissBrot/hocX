"""Sammelt den Systemzustand für /admin/system: Container (über den docker-socket-proxy) und
Prüfungen der Dienste, von denen hocX abhängt (Postgres, Redis, ClamAV, Speicherplatz, ...).

Läuft im Loop system_monitor (main.py) alle settings.system_monitor_interval_seconds. Der
Snapshot liegt in Redis, damit jeder uvicorn-Worker die Seite ohne eigene Docker-Abfragen
ausliefern kann. Die Schwellwerte hier bestimmen zugleich, was system_alert_service als
Problem meldet - eine Stelle, damit Seite und ntfy nie unterschiedlich urteilen."""

from __future__ import annotations

import json
import logging
import shutil
import time
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pyclamd
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core import cgroup_oom, docker_api
from app.core.config import settings
from app.core.error_log import record_system_error
from app.core.redis_client import get_redis_sync
from app.models import StoredFile, SystemErrorLog, SystemHealthEvent
from app.models.document_entities import DocumentJob
from app.models.entities import PhotoAnalysisJob
from app.schemas.admin import ContainerStatusRead, HealthCheckRead, HealthStatus, OverloadTenantRead, SystemHealthSnapshot

_logger = logging.getLogger(__name__)
_TZ = ZoneInfo("Europe/Zurich")

SNAPSHOT_REDIS_KEY = "hocx:system_monitor:snapshot"
# Ab hier gilt der Snapshot als veraltet (Loop hängt oder läuft nicht) - 6 verpasste Durchläufe.
SNAPSHOT_MAX_AGE = timedelta(minutes=3)

POSTGRES_SLOW_MS = 500
CONNECTIONS_WARNING_RATIO = 0.8
CONNECTIONS_CRITICAL_RATIO = 0.95
REDIS_MEMORY_WARNING_RATIO = 0.9
CLAMAV_SIGNATURES_WARNING_HOURS = 48
CLAMAV_SIGNATURES_CRITICAL_HOURS = 7 * 24
STORAGE_FREE_WARNING_PERCENT = 15
STORAGE_FREE_CRITICAL_PERCENT = 5
ERRORS_PER_HOUR_WARNING = 20
ERRORS_PER_HOUR_CRITICAL = 100
SCAN_BACKLOG_MIN_AGE = timedelta(hours=1)
# Verwaiste Dateien erst nach einem Tag melden (Uploads committen Zeile und Bezug nicht immer zusammen).
ORPHAN_MIN_AGE = timedelta(hours=24)
PHOTO_QUEUE_WARNING_AGE = timedelta(hours=6)
# Wartungsfenster eines Updates (deploy.sh, app/maintenance_cli.py): ein normales Update braucht
# wenige Minuten. Bleibt das Fenster offen (end-deploy und SQL-Rückfall gescheitert, Deploy
# abgebrochen), ist die App für alle Nutzer gesperrt.
DEPLOY_MAINTENANCE_WARNING_AGE = timedelta(minutes=30)
# Aktives Plattform-Admin-Konto ohne Passkey: so lange genügt das Passwort allein, um den ersten
# Passkey zu hinterlegen (Ersteinrichtung, Security-Audit 2026-11-28 B-02). Nach dieser Frist Warnung.
ADMIN_WITHOUT_PASSKEY_WARNING_AGE = timedelta(hours=24)
# Alarmkanal (1.9.1, Audit D-02): ein Ereignis gilt als nicht zugestellt, wenn ntfy es nach dieser
# Karenz noch nicht angenommen hat (Nachsenden läuft alle 30 s, system_alert_service.RESEND_WINDOW)
ALERT_UNDELIVERED_AFTER = timedelta(minutes=30)
ALERT_RESEND_WINDOW = timedelta(hours=24)
DEPLOY_MAINTENANCE_CRITICAL_AGE = timedelta(hours=2)
# Dokumentverarbeitung (document-worker): fällige Aufträge, die so lange warten, bzw. Aufträge,
# die in diesem Zeitraum endgültig gescheitert sind (nach max_attempts, «Erneut verarbeiten»).
DOCUMENT_QUEUE_WARNING_AGE = timedelta(minutes=30)
DOCUMENT_FAILED_WINDOW = timedelta(hours=24)
# Standardwerte; wirksam sind settings.container_memory_warning_ratio/_critical_ratio (1.10.2)
CONTAINER_MEMORY_WARNING_RATIO = 0.85
CONTAINER_MEMORY_CRITICAL_RATIO = 0.95


def memory_ratios() -> tuple[float, float]:
    from app.core.config import settings

    warning = settings.container_memory_warning_ratio
    return warning, max(warning, settings.container_memory_critical_ratio)
_HEALTH_OUTPUT_MAX_LENGTH = 500

_STATUS_RANK: dict[HealthStatus, int] = {"ok": 0, "unknown": 1, "warning": 2, "critical": 3}


def _worst(*statuses: HealthStatus) -> HealthStatus:
    return max(statuses, key=lambda status: _STATUS_RANK[status])


def _parse_docker_time(value: str | None) -> datetime | None:
    # Docker liefert RFC 3339 mit Nanosekunden ("2026-10-11T12:00:00.123456789Z"); "0001-..."
    # steht für "nie".
    if not value or value.startswith("0001-"):
        return None
    head, _, fraction = value.rstrip("Z").partition(".")
    try:
        parsed = datetime.fromisoformat(head).replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    if fraction:
        parsed += timedelta(microseconds=int(fraction[:6].ljust(6, "0")))
    return parsed


# ── Container ─────────────────────────────────────────────────────────────────────────────


def _cpu_percent(stats: dict | None) -> float | None:
    if not stats:
        return None
    cpu, precpu = stats.get("cpu_stats") or {}, stats.get("precpu_stats") or {}
    try:
        cpu_delta = cpu["cpu_usage"]["total_usage"] - precpu["cpu_usage"]["total_usage"]
        system_delta = cpu["system_cpu_usage"] - precpu["system_cpu_usage"]
    except (KeyError, TypeError):
        return None
    online_cpus = cpu.get("online_cpus") or len(cpu.get("cpu_usage", {}).get("percpu_usage") or []) or 1
    if system_delta <= 0 or cpu_delta < 0:
        return None
    return round(cpu_delta / system_delta * online_cpus * 100, 1)


@dataclass(frozen=True)
class MemoryUsage:
    used: int | None = None  # wie `docker stats`: Nutzung ohne inaktiven Page-Cache
    limit: int | None = None
    cache: int | None = None  # davon aktiver Page-Cache (freigebbar, zählt in `used` mit)
    unreclaimable: int | None = None  # nicht freigebbar (anon + shmem); Basis der Warnung


def _memory(stats: dict | None) -> MemoryUsage:
    """Speicher eines Containers aus den Docker-Stats (cgroup v2 und v1).

    `used` zeigt wie `docker stats` die Nutzung ohne inaktiven Page-Cache. Der aktive Page-Cache
    bleibt darin, ist aber ebenfalls freigebbar - bei Postgres oft der Grossteil (db: 1.4 von
    1.5 GB «belegt», fast alles Cache). Die Warnung «Speicher fast voll» richtet sich darum nach dem
    nicht freigebbaren Teil: cgroup v2 `anon` + `shmem` (shared_buffers), cgroup v1 `rss` + `shmem`
    (bzw. `total_*`). Fehlen diese Zähler, gilt wie bisher `used`."""
    memory = (stats or {}).get("memory_stats") or {}
    usage = memory.get("usage")
    if usage is None:
        return MemoryUsage()
    detail = memory.get("stats") or {}

    def value(*keys: str) -> int | None:
        for key in keys:
            if isinstance(detail.get(key), int):
                return detail[key]
        return None

    # v1 liefert neben den Zählern der eigenen cgroup die hierarchischen `total_*` (wie docker CLI).
    inactive = value("total_inactive_file", "inactive_file") or 0
    used = max(0, usage - inactive)
    active = value("total_active_file", "active_file")
    cache = min(used, active) if active is not None else None
    if "anon" in detail:  # cgroup v2
        anon, shmem = value("anon"), value("shmem") or 0
    else:  # cgroup v1
        anon, shmem = value("total_rss", "rss"), value("total_shmem", "shmem") or 0
    unreclaimable = min(used, anon + shmem) if anon is not None else None
    return MemoryUsage(used=used, limit=memory.get("limit"), cache=cache, unreclaimable=unreclaimable)


def memory_pressure_bytes(container: ContainerStatusRead) -> int | None:
    """Für Warnung und Alarm massgebliche Belegung: nicht freigebbarer Speicher, sonst `used`."""
    if container.memory_unreclaimable_bytes is not None:
        return container.memory_unreclaimable_bytes
    return container.memory_bytes


def image_tag(image: str | None) -> str | None:
    """"ghcr.io/x/hocx-backend:1.2.0" -> "1.2.0"; per Digest gepinnte Images ("clamav/clamav@sha256:...")
    und Images ohne Tag haben keine lesbare Version."""
    if not image:
        return None
    name = image.split("@", 1)[0].rsplit("/", 1)[-1]
    return name.rsplit(":", 1)[1] if ":" in name else None


def evaluate_container(container: ContainerStatusRead, *, one_shot: bool = False) -> ContainerStatusRead:
    reasons: list[str] = []
    status: HealthStatus = "ok"
    # Einmal-Dienste (restart: "no", z. B. storage-init) laufen beim Start durch und beenden sich;
    # sauber mit Exit 0 beendet ist ihr Sollzustand, nur ein Fehler-Exit ist ein Problem.
    finished_cleanly = one_shot and container.state == "exited" and container.exit_code == 0
    if container.state != "running" and not finished_cleanly:
        reasons.append("not_running")
        status = "critical"
    if container.health == "unhealthy":
        reasons.append("unhealthy")
        status = "critical"
    elif container.health == "starting":
        reasons.append("starting")
        status = _worst(status, "warning")
    if container.oom_killed:
        reasons.append("oom_killed")
        status = "critical"
    pressure = memory_pressure_bytes(container)
    warning_ratio, critical_ratio = memory_ratios()
    if pressure and container.memory_limit_bytes and pressure / container.memory_limit_bytes >= critical_ratio:
        reasons.append("memory_critical")
        status = "critical"
    elif pressure and container.memory_limit_bytes and pressure / container.memory_limit_bytes >= warning_ratio:
        reasons.append("memory_high")
        status = _worst(status, "warning")
    return container.model_copy(update={"status": status, "reasons": reasons})


def _container_from_docker(summary: dict, details: dict, stats: dict | None) -> ContainerStatusRead:
    labels = details.get("Config", {}).get("Labels") or {}
    state = details.get("State") or {}
    health = state.get("Health") or {}
    health_log = health.get("Log") or []
    image = details.get("Config", {}).get("Image") or summary.get("Image")
    memory = _memory(stats)
    name = (summary.get("Names") or [details.get("Name", "")])[0].lstrip("/")
    restart_policy = ((details.get("HostConfig") or {}).get("RestartPolicy") or {}).get("Name")
    return evaluate_container(
        ContainerStatusRead(
            name=name,
            service=labels.get("com.docker.compose.service") or name,
            container_id=details.get("Id", "")[:12],
            state=state.get("Status", "unknown"),
            health=health.get("Status"),
            health_output=(health_log[-1].get("Output") or "").strip()[:_HEALTH_OUTPUT_MAX_LENGTH] if health_log else None,
            restart_count=details.get("RestartCount", 0),
            started_at=_parse_docker_time(state.get("StartedAt")),
            exit_code=state.get("ExitCode") if state.get("Status") != "running" else None,
            oom_killed=bool(state.get("OOMKilled")),
            image=image,
            version=labels.get("org.opencontainers.image.version") or image_tag(image),
            cpu_percent=_cpu_percent(stats),
            memory_bytes=memory.used,
            memory_limit_bytes=memory.limit,
            memory_cache_bytes=memory.cache,
            memory_unreclaimable_bytes=memory.unreclaimable,
            status="ok",
        ),
        one_shot=restart_policy in ("", "no"),
    )


def collect_containers() -> tuple[str | None, list[ContainerStatusRead]]:
    project = docker_api.own_compose_project()
    summaries = [
        summary
        for summary in docker_api.list_containers(project)
        # `docker compose run`-Container (Migrationen, Tests, Skripte) sind keine Dienste.
        if (summary.get("Labels") or {}).get("com.docker.compose.oneoff") != "True"
    ]
    details = {summary["Id"]: docker_api.inspect_container(summary["Id"]) for summary in summaries}
    stats = docker_api.container_stats([summary["Id"] for summary in summaries if summary.get("State") == "running"])
    containers = [_container_from_docker(summary, details[summary["Id"]], stats.get(summary["Id"])) for summary in summaries]
    return project, sorted(containers, key=lambda container: container.service)


# Service-Name des lokalen S3 (Garage) in den Compose-Dateien; scripts/storage_controller.sh stoppt
# ihn, wenn der Speicher woanders liegt (storage_local_s3_decision, Migration 0113).
LOCAL_S3_SERVICE = "local-s3"


def local_s3_decision(db: Session) -> tuple[bool, str]:
    needed, reason = db.execute(text("SELECT needed, reason FROM storage_local_s3_decision()")).one()
    return bool(needed), str(reason)


def mark_intentionally_stopped_local_s3(db: Session, containers: list[ContainerStatusRead]) -> list[ContainerStatusRead]:
    """Ein vom Storage-Controller gestopptes lokales S3 ist der Sollzustand, kein Ausfall: ohne diese
    Ausnahme meldete der Systemstatus (und ntfy) den Container als "läuft nicht", sobald die Dateien
    bei einem externen Anbieter liegen."""
    if not any(c.service == LOCAL_S3_SERVICE and c.state != "running" for c in containers):
        return containers
    try:
        needed, _reason = local_s3_decision(db)
    except Exception:
        # Im Zweifel als "benötigt" behandeln: lieber ein Alarm zu viel als ein verschwiegener Ausfall.
        db.rollback()
        _logger.warning("Bedarf des lokalen S3 nicht ermittelbar", exc_info=True)
        return containers
    if needed:
        return containers
    return [
        c.model_copy(update={"status": "ok", "reasons": ["not_needed"]})
        if c.service == LOCAL_S3_SERVICE and c.state != "running"
        else c
        for c in containers
    ]


# ── Dienst-Prüfungen ──────────────────────────────────────────────────────────────────────


def _check_postgres(db: Session) -> HealthCheckRead:
    started = time.monotonic()
    db.execute(text("SELECT 1"))
    latency_ms = round((time.monotonic() - started) * 1000)
    row = db.execute(
        text(
            "SELECT (SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()) AS connections, "
            "current_setting('max_connections')::int AS max_connections, "
            "pg_database_size(current_database()) AS size_bytes"
        )
    ).one()
    ratio = row.connections / row.max_connections if row.max_connections else 0
    status: HealthStatus = "ok"
    if latency_ms > POSTGRES_SLOW_MS or ratio >= CONNECTIONS_WARNING_RATIO:
        status = "warning"
    if ratio >= CONNECTIONS_CRITICAL_RATIO:
        status = "critical"
    return HealthCheckRead(
        key="postgres",
        status=status,
        params={"latencyMs": latency_ms, "connections": row.connections, "maxConnections": row.max_connections, "sizeMb": round(row.size_bytes / 1024 / 1024)},
    )


def _check_redis() -> HealthCheckRead:
    client = get_redis_sync()
    started = time.monotonic()
    client.ping()
    latency_ms = round((time.monotonic() - started) * 1000)
    memory = client.info("memory")
    used, maximum = memory.get("used_memory", 0), memory.get("maxmemory", 0)
    status: HealthStatus = "warning" if maximum and used / maximum >= REDIS_MEMORY_WARNING_RATIO else "ok"
    return HealthCheckRead(key="redis", status=status, params={"latencyMs": latency_ms, "usedMb": round(used / 1024 / 1024, 1)})


def parse_clamav_version(version: str) -> tuple[str | None, datetime | None]:
    """"ClamAV 1.4.3/27790/Sat Oct 11 08:23:03 2026" -> ("27790", Zeitpunkt der Signaturen).
    clamd gibt die Zeit ohne Zone aus; die offiziellen Images laufen in UTC."""
    parts = version.strip().split("/")
    if len(parts) < 3:
        return None, None
    try:
        signature_time = datetime.strptime(" ".join(parts[2].split()), "%a %b %d %H:%M:%S %Y").replace(tzinfo=timezone.utc)
    except ValueError:
        signature_time = None
    return parts[1], signature_time


def _check_clamav(now: datetime) -> list[HealthCheckRead]:
    clamd = pyclamd.ClamdNetworkSocket(host=settings.clamav_host, port=settings.clamav_port, timeout=5)
    started = time.monotonic()
    if not clamd.ping():
        raise ConnectionError("clamd antwortet nicht auf PING")
    latency_ms = round((time.monotonic() - started) * 1000)
    version = clamd.version() or ""
    signature_version, signature_time = parse_clamav_version(version)
    checks = [HealthCheckRead(key="clamav", status="ok", params={"latencyMs": latency_ms, "version": version.split("/")[0].strip()})]
    if signature_time is None:
        checks.append(HealthCheckRead(key="clamav_signatures", status="unknown", error=version or None))
    else:
        age_hours = max(0, round((now - signature_time).total_seconds() / 3600))
        status: HealthStatus = "ok"
        if age_hours >= CLAMAV_SIGNATURES_WARNING_HOURS:
            status = "warning"
        if age_hours >= CLAMAV_SIGNATURES_CRITICAL_HOURS:
            status = "critical"
        checks.append(HealthCheckRead(key="clamav_signatures", status=status, params={"ageHours": age_hours, "signatureVersion": signature_version}))
    return checks


def _check_storage() -> HealthCheckRead:
    usage = shutil.disk_usage(settings.storage_root)
    free_percent = round(usage.free / usage.total * 100, 1) if usage.total else 0
    status: HealthStatus = "ok"
    if free_percent < STORAGE_FREE_WARNING_PERCENT:
        status = "warning"
    if free_percent < STORAGE_FREE_CRITICAL_PERCENT:
        status = "critical"
    gb = 1024**3
    return HealthCheckRead(
        key="storage",
        status=status,
        params={"freePercent": free_percent, "freeGb": round(usage.free / gb, 1), "totalGb": round(usage.total / gb, 1)},
    )


def _check_object_storage() -> HealthCheckRead:
    """Aktiver Objektspeicher erreichbar? HEAD auf einen nie existierenden Key: "nicht gefunden"
    heisst erreichbar, ein Verbindungs-/Rechtefehler ist kritisch (Uploads und Downloads stehen)."""
    from app.core.storage import get_object_store

    store = get_object_store()
    state = store.active_state(force=True)
    started = time.monotonic()
    store.active_backend().head("main", "_hocx-health/probe")
    return HealthCheckRead(
        key="object_storage",
        status="ok",
        params={"generation": state.config.generation, "latencyMs": round((time.monotonic() - started) * 1000), "fenced": int(state.fenced)},
    )


def _check_local_s3(db: Session) -> list[HealthCheckRead]:
    """Lokales S3 (Garage): wird es gebraucht und warum, und was liegt dort. Die Zahlen stammen aus
    der Datenbank (Objektverzeichnis bzw. Generationen), nicht aus Garage selbst - dessen Admin-API
    ist bewusst nur im Garage-Container erreichbar (infra/garage/garage.toml). Ohne lokales Profil
    (nie eingerichtet) entfällt die Prüfung."""
    needed, reason = local_s3_decision(db)
    if reason == "no_local_profile":
        return []
    active = db.execute(
        text(
            "SELECT s.active_generation FROM storage_state s JOIN storage_profile p ON p.id = s.active_profile_id "
            "WHERE p.provider = 'garage_local'"
        )
    ).scalar()
    if active is not None:
        objects, size = db.execute(
            text(
                "SELECT count(*), COALESCE(sum(size_bytes), 0) FROM storage_object "
                "WHERE generation = :generation AND status = 'active' AND NOT purge_pending"
            ),
            {"generation": active},
        ).one()
    else:
        # Nicht mehr aktiv: was eine noch nicht bereinigte Generation (Rückfallfrist) dort belegt.
        objects, size = db.execute(
            text(
                "SELECT COALESCE(sum(g.object_count), 0), COALESCE(sum(g.total_bytes), 0) FROM storage_generation g "
                "JOIN storage_profile p ON p.id = g.profile_id WHERE p.provider = 'garage_local' AND g.purged_at IS NULL"
            )
        ).one()
    return [
        HealthCheckRead(
            key="local_s3",
            status="ok",
            params={"needed": int(needed), "reason": reason, "objects": int(objects), "gb": round(int(size) / 1024**3, 2)},
        )
    ]


def _check_storage_migration(db: Session, now: datetime) -> HealthCheckRead:
    """Offene Storage-Migration: hängt der Worker, braucht sie einen Eingriff oder ist ein
    Rollback nötig?"""
    from app.models import StorageMigration, StorageMigrationObject

    migration = db.scalars(select(StorageMigration).where(StorageMigration.state.notin_(("completed", "failed", "cancelled"))).limit(1)).first()
    if migration is None:
        return HealthCheckRead(key="storage_migration", status="ok", params={"verified": 0, "total": 0, "dead": 0})
    dead = db.scalar(select(func.count()).select_from(StorageMigrationObject).where(
        StorageMigrationObject.migration_id == migration.id, StorageMigrationObject.status == "dead")) or 0
    status: HealthStatus = "ok"
    waiting = migration.state in ("awaiting_confirmation", "paused")
    heartbeat_age = (now - migration.heartbeat_at).total_seconds() if migration.heartbeat_at else None
    if dead or migration.state == "retrying" or (not waiting and heartbeat_age is not None and heartbeat_age > 600):
        status = "warning"
    if migration.state == "rollback_required":
        status = "critical"
    return HealthCheckRead(key="storage_migration", status=status, params={"verified": migration.verified_objects, "total": migration.total_objects, "dead": dead})


_BACKUP_CHECK_CODES = {
    "backup": {"disabled", "configuration", "never_succeeded", "overdue", "schedule_disabled"},
    "backup_repository": {"repository_unreachable", "repository_id_mismatch", "repository_not_encrypted", "passphrase_wrong",
                          "host_key_mismatch", "capacity_low", "staging_low"},
    # Fehlgeschlagene Prüfungen/Restore-Tests melden die Job-Läufe (backup_verify,
    # backup_restore_test) - hier nur, wenn sie zu lange ausbleiben.
    "backup_verification": {"verify_overdue", "restore_test_overdue"},
}


def _check_backup(db: Session, now: datetime) -> list[HealthCheckRead]:
    """Backup-System (docs-site/docs/technik/backup/): Frische der Sicherungen, Repository auf der
    Storage Box und regelmässige Prüfungen. Bewertung aus backup_admin_service.evaluate - dieselbe
    wie im Admin-Portal."""
    from app.models import BackupSet
    from app.services import backup_admin_service

    overall, problems = backup_admin_service.evaluate(db, now)
    primary = backup_admin_service.target_row(db, 1)
    repo = dict((primary.repository_status if primary is not None else None) or {})
    in_primary = BackupSet.target_id == 1
    last_ok = db.scalar(select(func.max(BackupSet.snapshot_at)).where(in_primary, BackupSet.state == "completed"))
    points = db.scalar(select(func.count()).select_from(BackupSet).where(in_primary, BackupSet.state.in_(("completed", "partial")))) or 0
    verified = db.scalar(select(func.max(BackupSet.verified_at)).where(in_primary, BackupSet.verify_state == "verified"))
    tested = db.scalar(select(func.max(BackupSet.restore_tested_at)).where(in_primary, BackupSet.restore_test_state == "passed"))
    used = repo.get("used_percent")

    def status_for(key: str) -> tuple[HealthStatus, str | None]:
        relevant = [p for p in problems if p.code in _BACKUP_CHECK_CODES[key]]
        if not relevant:
            return ("unknown" if overall == "disabled" else "ok"), None
        worst: HealthStatus = "critical" if any(p.severity == "critical" for p in relevant) else "warning"
        return worst, relevant[0].code

    checks: list[HealthCheckRead] = []
    backup_status, backup_code = status_for("backup")
    checks.append(HealthCheckRead(key="backup", status=backup_status, params={
        "state": "disabled" if overall == "disabled" else ("never" if last_ok is None else "ok"),
        "hours": int((now - last_ok).total_seconds() // 3600) if last_ok else 0, "points": int(points), "code": backup_code,
    }))
    repo_status, repo_code = status_for("backup_repository")
    checks.append(HealthCheckRead(key="backup_repository", status=repo_status if overall != "disabled" else "unknown", params={
        "reachable": "yes" if repo.get("ok") else "no", "quota": "yes" if isinstance(used, (int, float)) else "no",
        "usedPercent": used if isinstance(used, (int, float)) else 0, "code": repo_code or repo.get("error_code"),
    }))
    verify_status, verify_code = status_for("backup_verification")
    checks.append(HealthCheckRead(key="backup_verification", status=verify_status if overall != "disabled" else "unknown", params={
        "verified": "yes" if verified else "no", "verifyDays": int((now - verified).days) if verified else 0,
        "tested": "yes" if tested else "no", "testDays": int((now - tested).days) if tested else 0, "code": verify_code,
    }))
    checks.append(_check_backup_targets(db, now, disabled=overall == "disabled"))
    return checks


def _check_backup_targets(db: Session, now: datetime, *, disabled: bool) -> HealthCheckRead:
    """Weitere Backup-Ziele (1.14, H-08): jedes Ziel einzeln bewertet (dieselbe Regel wie Ziel 1, mit
    eigenem Intervall). Gemeldet wird das schlechteste Ziel - z. B. wenn ein Ziel länger als zwei
    Intervalle keine erfolgreiche Sicherung hat oder nicht erreichbar ist. Ohne weitere Ziele «ok»."""
    from app.models import BackupTarget
    from app.services import backup_admin_service

    targets = list(db.scalars(select(BackupTarget).where(BackupTarget.id != 1, BackupTarget.configured.is_(True)).order_by(BackupTarget.id)))
    params: dict = {"count": len(targets), "failing": 0, "target": 0, "name": "", "code": None}
    if disabled:
        return HealthCheckRead(key="backup_targets", status="unknown", params=params)
    worst: HealthStatus = "ok"
    rank = {"ok": 0, "warning": 1, "critical": 2}
    for target in targets:
        target_overall, problems = backup_admin_service.evaluate(db, now, target.id)
        if target_overall not in ("warning", "critical"):
            continue
        params["failing"] += 1
        if rank[target_overall] > rank[worst]:
            worst = target_overall  # type: ignore[assignment]
            first = problems[0] if problems else None
            # Nur Nummer, Anzeigename und Code - keine Adresse (Alarm geht auch an ntfy)
            params.update({"target": target.id, "name": (target.name or "")[:80], "code": first.code if first else None,
                           "hours": int((first.params or {}).get("hours") or 0) if first else 0})
    return HealthCheckRead(key="backup_targets", status=worst, params=params)


CERT_WARNING_DAYS = 14


def _check_domain_certs(db: Session, now: datetime) -> HealthCheckRead:
    """Zertifikate eigener Domains (1.10): Ablauf aus dem Domain-Prüf-Job (TLS-Handshake). Warnung,
    wenn eines in weniger als 14 Tagen abläuft, kritisch, wenn eines abgelaufen ist. Domains ohne
    bekannten Ablauf (noch nicht geprüft, Handshake nicht möglich) zählen nicht."""
    from app.models import TenantDomain

    expiring, expired = db.execute(
        select(
            func.count().filter(TenantDomain.cert_expires_at < now + timedelta(days=CERT_WARNING_DAYS), TenantDomain.cert_expires_at >= now),
            func.count().filter(TenantDomain.cert_expires_at < now),
        ).where(TenantDomain.status == "active", TenantDomain.is_healthy.is_(True), TenantDomain.cert_expires_at.is_not(None))
    ).one()
    status: HealthStatus = "critical" if expired else "warning" if expiring else "ok"
    return HealthCheckRead(key="domain_certs", status=status, params={"expiring": int(expiring or 0), "expired": int(expired or 0), "days": CERT_WARNING_DAYS})


def _check_error_rate(db: Session) -> HealthCheckRead:
    # Fehlergruppen mit Status «ignoriert» (1.10) zählen nicht
    from app.services.admin_error_log_service import not_ignored

    last_hour = db.scalar(select(func.count()).select_from(SystemErrorLog).where(SystemErrorLog.created_at >= func.now() - timedelta(hours=1), not_ignored())) or 0
    last_day = db.scalar(select(func.count()).select_from(SystemErrorLog).where(SystemErrorLog.created_at >= func.now() - timedelta(days=1), not_ignored())) or 0
    status: HealthStatus = "ok"
    if last_hour >= ERRORS_PER_HOUR_WARNING:
        status = "warning"
    if last_hour >= ERRORS_PER_HOUR_CRITICAL:
        status = "critical"
    return HealthCheckRead(key="error_rate", status=status, params={"lastHour": last_hour, "lastDay": last_day})


def _check_scan_backlog(db: Session) -> HealthCheckRead:
    count = db.scalar(
        select(func.count())
        .select_from(StoredFile)
        .where(StoredFile.scan_status == "pending", StoredFile.created_at < func.now() - SCAN_BACKLOG_MIN_AGE)
    ) or 0
    return HealthCheckRead(key="scan_backlog", status="warning" if count else "ok", params={"count": count})


_EXPORT_ACTIONS = ("admin.tenant_exported", "tenant.exported", "personal_data.exported")
_ADMIN_CHANGE_ACTIONS = (
    "admin.admin_created", "admin.user_mfa_factor_deleted", "user.mfa_factor_deleted",
    # Notausgang admin_cli (1.9.1, Audit B-02/B-07): Rolle, Aktivierung, Passkey-Freigabe
    "admin.role_changed", "admin.activated", "admin.passkey_setup_allowed", "admin.passkeys_reset",
)


def _check_security(db: Session) -> HealthCheckRead:
    """Auffällige Ereignisse im Audit-Log (Datenschutz-Audit PRIV-022): viele Fehlversuche beim
    Anmelden (gesamt und je Konto, 15 min), mehrere Exporte in einer Stunde, Restores und
    Änderungen an Admin-Konten/MFA (24 h), optional jede Plattform-Anmeldung (1 h)."""
    from sqlalchemy import text

    failure_window = (
        "outcome = 'failure' AND action IN ('user.login_failed', 'admin.login_failed', 'user.mfa_failed', 'admin.mfa_failed', 'user.passkey_failed') "
        "AND created_at > now() - interval '15 minutes'"
    )
    total_failed = db.scalar(text("SELECT count(*) FROM audit_log WHERE " + failure_window)) or 0
    # Je Konto, sonst je E-Mail eines Admins, sonst je Quelle (IP-Hash)
    max_per_account = db.scalar(
        text(
            "SELECT COALESCE(max(n), 0) FROM (SELECT count(*) AS n FROM audit_log WHERE " + failure_window
            + " GROUP BY COALESCE(actor_user_id::text, actor_email, ip_hash, '?')) per_account"
        )
    ) or 0
    exports = db.scalar(
        text("SELECT count(*) FROM audit_log WHERE action = ANY(:actions) AND created_at > now() - interval '1 hour'"),
        {"actions": list(_EXPORT_ACTIONS)},
    ) or 0
    restores = db.scalar(text("SELECT count(*) FROM audit_log WHERE action = 'backup.restore.create' AND created_at > now() - interval '24 hours'")) or 0
    admin_changes = db.scalar(
        text("SELECT count(*) FROM audit_log WHERE action = ANY(:actions) AND created_at > now() - interval '24 hours'"),
        {"actions": list(_ADMIN_CHANGE_ACTIONS)},
    ) or 0
    admin_logins = db.scalar(text("SELECT count(*) FROM audit_log WHERE action = 'admin.login' AND created_at > now() - interval '1 hour'")) or 0
    max_per_account = int(max_per_account)

    status = "ok"
    if (
        total_failed >= settings.security_failed_logins_warning
        or max_per_account >= settings.security_failed_logins_per_account
        or exports > settings.security_exports_per_hour
        or restores
        or admin_changes
        or (settings.security_alert_admin_logins and admin_logins)
    ):
        status = "warning"
    if total_failed >= settings.security_failed_logins_critical:
        status = "critical"
    return HealthCheckRead(
        key="security",
        status=status,
        params={
            "failedLogins": int(total_failed),
            "maxPerAccount": max_per_account,
            "exports": int(exports),
            "restores": int(restores),
            "adminChanges": int(admin_changes),
            "adminLogins": int(admin_logins),
        },
    )


def _check_auth_protection(db: Session) -> HealthCheckRead:
    """Anmeldeschutz (Auth-Audit 2026-11-20, Abschnitt 10.3/11): Ausfälle des Rate-Limiters
    (Redis weg/voll), Redis-Speicher über ``auth_alert_redis_memory_ratio`` (noeviction: voll =
    keine Zähler mehr), verlorene Sicherheitsereignisse, aktive IP-Sperren und der Anteil der
    Anmeldungen mit privater Quelladresse (SEC-AUTH-019: IPv6 über docker-proxy oder falsche
    trusted_proxy_cidrs - dann teilen sich alle Nutzer einen Zähler)."""
    from sqlalchemy import text

    from app.auth_security import blocks, events

    limiter_errors = int(db.scalar(text(
        "SELECT count(*) FROM auth_event WHERE event_type = 'ratelimit.backend_error' AND ts > now() - interval '5 minutes'"
    )) or 0)
    total, private = db.execute(text(
        "SELECT count(*), count(*) FILTER (WHERE src_private) FROM auth_event WHERE event_type = 'login.success' AND ts > now() - interval '24 hours'"
    )).one()
    private_percent = round(private * 100 / total) if total else 0
    memory_percent = 0
    active_blocks = 0
    try:
        from app.core.redis_client import get_ratelimit_redis_sync

        # Haupt-Redis und - falls getrennt (RATELIMIT_REDIS_URL) - das Zähler-Redis
        for client in {id(c): c for c in (get_redis_sync(), get_ratelimit_redis_sync())}.values():
            memory = client.info("memory")
            used, maximum = memory.get("used_memory", 0), memory.get("maxmemory", 0)
            memory_percent = max(memory_percent, round(used * 100 / maximum) if maximum else 0)
        active_blocks = len(blocks.active_blocks(limit=1000))
    except Exception:  # noqa: BLE001 - Redis weg: zählt der Limiter selbst (ratelimit.backend_error)
        limiter_errors = max(limiter_errors, 1)
    lost = events.lost_events()
    status: HealthStatus = "ok"
    if memory_percent >= round(settings.auth_alert_redis_memory_ratio * 100) or lost or (total >= 20 and private_percent >= 50):
        status = "warning"
    if limiter_errors:
        status = "critical"
    return HealthCheckRead(
        key="auth_protection",
        status=status,
        params={
            "limiterErrors": limiter_errors, "redisMemoryPercent": memory_percent, "lostEvents": lost,
            "privateSourcePercent": private_percent, "activeBlocks": active_blocks,
        },
    )


def _check_orphaned_files(db: Session) -> HealthCheckRead:
    """Dateien, auf die nichts mehr zeigt (Datenschutz-Audit PRIV-003/004): sie sind in keiner Ansicht
    erreichbar, liegen aber im Speicher und in Backups. Neue Fälle deuten auf einen Löschpfad, der
    file_eraser.FileEraser umgeht - z. B. das Löschen eines Termins mit Abgabebox-Einreichungen.
    Der Job orphaned_file_cleanup löscht sie nach 7 Tagen (services/orphaned_file_cleanup.py)."""
    from app.services.file_eraser import unreferenced_conditions

    conditions = unreferenced_conditions()
    count = db.scalar(
        select(func.count()).select_from(StoredFile).where(StoredFile.created_at < func.now() - ORPHAN_MIN_AGE, *conditions)
    ) or 0
    return HealthCheckRead(key="orphaned_files", status="warning" if count else "ok", params={"count": count})


def _check_password_leak() -> HealthCheckRead:
    """Leak-Prüfung neuer Passwörter (SEC-AUTH-015, app/core/password_leak.py). Warnung nur, wenn
    in 24 h ein Passwort ungeprüft angenommen werden musste (weder HIBP noch lokale Liste); ein
    HIBP-Ausfall mit lokaler Liste ist kein Problem. Abgeschaltet = grau, kein Alarm."""
    from app.core import password_leak

    info = password_leak.status()
    if info["mode"] == "off":
        return HealthCheckRead(key="password_leak", status="unknown", params={"state": "off", "unchecked": 0})
    if info["unchecked_24h"]:
        return HealthCheckRead(key="password_leak", status="warning", params={"state": "unchecked", "unchecked": info["unchecked_24h"]})
    if info["mode"] == "local-only":
        state = "local" if info["local_list"] else "missing"
    elif (info["last_failure"] or 0) > (info["last_success"] or 0):
        state = "fallback" if info["local_list"] else "missing"
    else:
        state = "hibp"
    return HealthCheckRead(key="password_leak", status="warning" if state == "missing" else "ok", params={"state": state, "unchecked": 0})


def _check_mail_domain(db: Session) -> HealthCheckRead:
    """Öffentliche DNS-Einträge der Absender-Domain (1.15, services/mail_domain_check.py, Job
    mail_domain_check). Warnung bei fehlendem SPF/DKIM/DMARC/CAA; DMARC p=none ist nur ein Hinweis.
    Nicht eingerichtet, noch nicht geprüft, veraltet oder DNS nicht beantwortbar: grau, kein Alarm."""
    from app.services import mail_domain_check

    spec = mail_domain_check.target(db)
    base = {"domain": spec.domain or "", "missing": "", "dmarc": "", "dkim": "", "mtaSts": "", "tlsRpt": ""}
    if spec.domain is None:
        return HealthCheckRead(key="mail_domain", status="unknown", params={**base, "state": "not_configured"})
    result = mail_domain_check.load()
    if result is None or result.get("domain") != spec.domain:
        return HealthCheckRead(key="mail_domain", status="unknown", params={**base, "state": "pending"})
    params = {
        **base, "dmarc": str(result.get("dmarc") or ""), "dkim": str(result.get("dkim") or ""),
        "mtaSts": str(result.get("mta_sts") or ""), "tlsRpt": str(result.get("tls_rpt") or ""),
    }
    if time.time() - int(result.get("checked_at") or 0) > mail_domain_check.STALE_AFTER_SECONDS:
        return HealthCheckRead(key="mail_domain", status="unknown", params={**params, "state": "stale"})
    found = mail_domain_check.problems(result)
    if found:
        return HealthCheckRead(key="mail_domain", status="warning", params={**params, "state": "warning", "missing": ", ".join(found)})
    if "error" in (result.get("spf"), result.get("dkim"), result.get("dmarc"), result.get("caa")):
        return HealthCheckRead(key="mail_domain", status="unknown", params={**params, "state": "dns_error"})
    return HealthCheckRead(key="mail_domain", status="ok", params={**params, "state": "ok"})


def _check_geoip() -> HealthCheckRead:
    """Länder-Geolocation (Signal «neues Land»). Fehlt die Datenbank, ist das kein Alarm: das Signal
    entfällt still, die Seite zeigt «nicht eingerichtet» (Status unknown ohne Fehler)."""
    from app.core import geoip

    info = geoip.status()
    if not info["available"]:
        return HealthCheckRead(key="geoip", status="unknown", params={"state": "not_configured", "ageDays": 0, "buildDate": ""})
    return HealthCheckRead(
        key="geoip", status="ok", params={"state": "ok", "ageDays": info.get("age_days", 0), "buildDate": info.get("build_date", "")},
    )


def _rls_mode(db: Session) -> str:
    """Schalter der Row-Level-Security (Migration 0900): enforce (Standard) oder open (Rückfall)."""
    return str(db.execute(text("SELECT mode FROM rls_enforcement")).scalar() or "enforce")


def _check_rls_unscoped(db: Session) -> HealthCheckRead:
    """Messung M15 (app/core/rls_unscoped_monitor.py): Abfragen ohne Mandanten-/Systemkontext in
    24 h, dazu der RLS-Schalter. Seit 1.14 (enforce) sind das abgelehnte bzw. leere Abfragen - eine
    Frühwarnung für Pfade, die ihren Kontext nicht setzen. Der Rückfall «open» ist eine Warnung
    (Alarm), solange er gilt (RUNBOOK 37); sonst ok bzw. unknown, wenn die Messung abgeschaltet ist."""
    from app.core import rls_unscoped_monitor

    mode = _rls_mode(db)
    warn = mode == "open"
    if not settings.rls_unscoped_monitor:
        return HealthCheckRead(
            key="rls_unscoped", status="warning" if warn else "unknown",
            params={"state": "off", "mode": mode, "hits": 0, "sources": 0, "top": ""},
        )
    info = rls_unscoped_monitor.summary(db, days=1, limit=3)
    top = ", ".join(f"{source} ({hits})" for source, hits in info["top"])[:300]
    return HealthCheckRead(
        key="rls_unscoped", status="warning" if warn else "ok",
        params={"state": "on", "mode": mode, "hits": info["hits"], "sources": info["sources"], "top": top},
    )


def _check_session_binding(db: Session) -> HealthCheckRead:
    """Gerätegebundene Sitzungen (DBSC, 1.14, app/auth_security/dbsc.py): Schalter AUTH_DBSC und Messung
    der letzten 7 Tage (gebunden, erneuert, gescheitert, «wäre abgewiesen» bzw. abgewiesen) und aktive
    gebundene Sitzungen. «off» ist eine Warnung (Alarm), solange er gilt; monitor und enforce ok."""
    from app.auth_security import dbsc

    mode = dbsc.mode()
    totals = dbsc.metric_totals(days=7)
    # Auswertung der Messphase über zwei Wochen (1.20, TM-17): Empfehlung für den Betreiberentscheid
    ready = dbsc.readiness(current_mode=mode)
    return HealthCheckRead(
        key="session_binding", status="warning" if mode == dbsc.OFF else "ok",
        params={
            "mode": mode, "bound": dbsc.bound_session_count(db), "registered": totals["registered"],
            "refreshed": totals["refreshed"], "refreshFailed": totals["refresh_failed"],
            "wouldReject": totals["would_reject"], "rejected": totals["rejected"],
            "readiness": ready["verdict"], "measuredDays": ready["measuredDays"], "requiredDays": ready["requiredDays"],
        },
    )


def _check_log_chain(db: Session, now: datetime) -> HealthCheckRead:
    """Hash-Kette der Sicherheitsprotokolle (1.14, TM-06, services/log_chain_service.py): rot bei einer
    Abweichung (Prüfung oder Backup-Anker), gelb, wenn unversiegelte Einträge älter als die Schwelle
    sind (Job log_chain_seal steht). Altbestand in Arbeit ist kein Problem, nur ein Hinweis."""
    from app.services import log_chain_service

    state = log_chain_service.status(db)
    broken = any(not item.get("ok", True) for item in state.values())
    oldest = min((item["oldest_unsealed_at"] for item in state.values() if item.get("oldest_unsealed_at")), default=None)
    unsealed_minutes = int((now - oldest).total_seconds() // 60) if oldest is not None else 0
    heads = [item["head_at"] for item in state.values() if item.get("head_at")]
    sealed_minutes = int((now - max(heads)).total_seconds() // 60) if heads else None
    if broken:
        status, label = "critical", "broken"
    elif unsealed_minutes >= settings.log_chain_unsealed_warning_minutes:
        status, label = "warning", "behind"
    else:
        status, label = "ok", "ok"
    return HealthCheckRead(
        key="log_chain", status=status,
        params={
            "state": label, "unsealedMinutes": unsealed_minutes, "sealedMinutes": sealed_minutes,
            "seals": sum(int(item.get("head_seq") or 0) for item in state.values()),
            "legacy": "pending" if any(item.get("legacy_pending") for item in state.values()) else "done",
        },
    )


def _check_log_offsite(db: Session, now: datetime) -> HealthCheckRead:
    """Offsite-Kopie der Siegel (1.20, TM-06, services/log_offsite_service.py): nicht eingerichtet ist
    nur ein Hinweis (ok); rot bei einer Abweichung zwischen Ziel und Datenbank bzw. ungültiger Signatur,
    gelb bei Fehlern, fehlendem Objekt oder Rückstand über der Schwelle."""
    from app.services import log_offsite_service

    info = log_offsite_service.status(db, now)
    label = info["state"]
    status = {"mismatch": "critical", "missing": "warning", "error": "warning", "behind": "warning", "branch": "warning"}.get(label, "ok")
    return HealthCheckRead(key="log_offsite", status=status, params={key: value for key, value in info.items()})


def _check_captcha_endpoint() -> HealthCheckRead:
    """Friendly Captcha der Abgabebox: EU-Endpunkt (Verarbeitung in der EU) oder globaler Endpunkt.
    Nur ein Hinweis - beides funktioniert, der EU-Endpunkt setzt einen passenden Plan voraus."""
    from urllib.parse import urlparse

    host = (urlparse(settings.friendly_captcha_verify_url).hostname or "").lower()
    region = "eu" if host.endswith(".eu") else "global"
    return HealthCheckRead(key="captcha_endpoint", status="ok", params={"region": region})


def _check_parser_network(db: Session) -> HealthCheckRead:
    """Netz der Parser-Worker (document-, photo-analysis-, media-worker, Security-Audit 2026-11-28
    M2): sie haben kein Internet. Ist ein externes S3-Profil aktiv, erreichen sie den Speicher nicht
    mehr - Warnung, bis der Betreiber PARSER_NETWORK_INTERNAL=false setzt. Umgekehrt nur ein
    Hinweis (Route offen, obwohl das lokale S3 aktiv ist)."""
    provider = db.execute(
        text("SELECT p.provider FROM storage_state s JOIN storage_profile p ON p.id = s.active_profile_id")
    ).scalar()
    external = provider is not None and provider != "garage_local"
    if settings.parser_network_internal:
        state = "blocked" if external else "isolated"
    else:
        state = "open" if external else "open_unneeded"
    return HealthCheckRead(
        key="parser_network", status="warning" if state == "blocked" else "ok",
        params={"state": state, "internal": "true" if settings.parser_network_internal else "false"},
    )


def _check_parser_service() -> HealthCheckRead:
    """Parser-Dienst (1.14, Security-Register C-06): ``ping`` über den Unix-Socket startet einen
    Kindprozess und meldet, ob Landlock und seccomp greifen. Nicht erreichbar = kritisch (ntfy):
    Uploads werden dann ohne Vorschau gespeichert, HEIC-Uploads und Profilbilder
    scheitern. Läuft das Backend im Inline-Modus (nur Test-Suiten), ist das in Produktion kritisch."""
    from app.parser import client as parser_client

    if settings.parser_mode == "inline":
        return HealthCheckRead(
            key="parser_service", status="critical" if settings.is_production else "ok", params={"state": "inline", "landlock": "false", "seccomp": "false"},
        )
    started = time.monotonic()
    reply = parser_client.call("ping", b"\x00")
    latency_ms = round((time.monotonic() - started) * 1000)
    landlock, seccomp = bool(reply.result["landlock"]), bool(reply.result["seccomp"])
    return HealthCheckRead(
        key="parser_service",
        status="ok" if landlock and seccomp else "warning",
        params={
            "state": "sandboxed" if landlock and seccomp else "degraded", "landlock": str(landlock).lower(),
            "seccomp": str(seccomp).lower(), "latencyMs": latency_ms,
        },
    )


def _check_traefik_routing() -> HealthCheckRead:
    """Routing-Datei der Mandanten-Domains (tenant-domains.yml, 1.10.2): kritisch, wenn sie nicht dem
    Backend gehört (dann kann es sie nicht ersetzen und ein fremder Prozess hat sie geschrieben), ein
    Symlink ist oder das letzte Schreiben in diesem Prozess scheiterte - Traefik routet dann nach einem
    veralteten Stand. Ohne Verzeichnis (Entwicklung ohne Dateiprovider): nicht eingerichtet."""
    import os

    from app.services import traefik_config_service

    directory = settings.traefik_dynamic_config_dir
    if not directory or not os.path.isdir(directory):
        return HealthCheckRead(key="traefik_routing", status="unknown", params={"state": "not_configured", "owner": "", "ageMinutes": 0})
    info = traefik_config_service.routing_file_info(directory)
    if info["exists"] and (info["symlink"] or info["owner"] != info["own_uid"]):
        state = "foreign_owner"
    elif traefik_config_service.last_write_error() is not None:
        state = "write_failed"
    else:
        state = "ok"
    return HealthCheckRead(
        key="traefik_routing",
        status="ok" if state == "ok" else "critical",
        params={"state": state, "owner": "" if info["owner"] is None else str(info["owner"]), "ageMinutes": info["age_minutes"] or 0},
    )


# Versionierte Dateien in infra/traefik/dynamic (scripts/tests/test_release_config.sh vergleicht mit
# git ls-files) und die beiden generierten (tenant-domains.yml: Backend, admin-gate.yml: deploy.sh).
TRAEFIK_KNOWN_DYNAMIC_FILES = frozenset({"admin-isolation.yml", "maintenance.yml", "security.yml", "tenant-domains.yml", "admin-gate.yml"})
_TRAEFIK_CONFIG_SUFFIXES = (".yml", ".yaml", ".toml")


def _check_traefik_files() -> HealthCheckRead:
    """Dateiprovider-Verzeichnis von Traefik (Security-Audit 2026-11-28, E-06): das Backend schreibt
    dort tenant-domains.yml und könnte (nach einer Übernahme) weitere Dateien mit eigenen Routern
    anlegen, die Traefik sofort lädt. deploy.sh/verify_release.sh prüfen das nur beim Update; hier
    alle paar Sekunden. Unbekannte Konfigurationsdateien oder Unterordner = kritisch. Ohne
    Verzeichnis (Entwicklung ohne Traefik-Dateiprovider): nicht eingerichtet."""
    import os

    directory = settings.traefik_dynamic_config_dir
    if not directory or not os.path.isdir(directory):
        return HealthCheckRead(key="traefik_files", status="unknown", params={"state": "not_configured", "unexpected": 0, "names": ""})
    allowed = set(TRAEFIK_KNOWN_DYNAMIC_FILES)
    allowed |= {name for name in settings.traefik_host_dynamic_files.replace(",", " ").split() if name}
    unexpected = sorted(
        entry.name
        for entry in os.scandir(directory)
        if entry.is_dir(follow_symlinks=False) or (entry.name.endswith(_TRAEFIK_CONFIG_SUFFIXES) and entry.name not in allowed)
    )
    status: HealthStatus = "critical" if unexpected else "ok"
    names = ", ".join(unexpected)[:300]
    return HealthCheckRead(
        key="traefik_files", status=status, params={"state": "unexpected" if unexpected else "ok", "unexpected": len(unexpected), "names": names},
    )


def _check_tenant_offboarding(db: Session) -> HealthCheckRead:
    """Mandanten nach Vertragsende plus Exportfenster (Datenschutz-Audit G): ihre Daten gehören
    gelöscht. Gelöscht wird bewusst von Hand (Adminportal → Mandant löschen), nie automatisch."""
    from app.services.tenant_retention_service import offboarding_due

    due = offboarding_due(db, grace_days=settings.tenant_offboarding_grace_days)
    return HealthCheckRead(
        key="tenant_offboarding", status="warning" if due else "ok",
        params={"count": len(due), "days": settings.tenant_offboarding_grace_days},
    )


def _check_deploy_maintenance(db: Session, now: datetime) -> HealthCheckRead:
    from app.models import MaintenanceWindow
    from app.services.maintenance_service import BLOCKING_STATES, DEPLOY_JOB_TYPE

    started = db.scalar(
        select(func.min(func.coalesce(MaintenanceWindow.started_at, MaintenanceWindow.created_at)))
        .where(MaintenanceWindow.source_job_type == DEPLOY_JOB_TYPE, MaintenanceWindow.state.in_(BLOCKING_STATES))
    )
    if started is None:
        return HealthCheckRead(key="deploy_maintenance", status="ok", params={"state": "none", "minutes": 0})
    age = now - started
    status: HealthStatus = "critical" if age > DEPLOY_MAINTENANCE_CRITICAL_AGE else ("warning" if age > DEPLOY_MAINTENANCE_WARNING_AGE else "ok")
    return HealthCheckRead(key="deploy_maintenance", status=status, params={"state": "active", "minutes": max(0, round(age.total_seconds() / 60))})


# Ein Speicher-Kill bleibt so lange sichtbar (und der Alarm offen), danach gilt er als behoben.
CONTAINER_OOM_WINDOW = timedelta(hours=24)
OOM_EVENT_REASON = "oom_killed"
# Kernel hat einen Prozess im Container beendet (cgroup-Zähler), der Container selbst lief weiter.
OOM_PROCESS_EVENT_REASON = "oom_process_killed"
OOM_COUNTS_REDIS_KEY = "hocx:system_monitor:oom_kill_counts"


def _check_container_oom(db: Session, now: datetime) -> HealthCheckRead:
    """Container, die in den letzten 24 h wegen Speichermangel beendet und von Docker neu gestartet
    wurden. `State.OOMKilled` allein zeigt das nur, solange der Container tot ist; die
    Restart-Policy macht daraus in Sekunden einen scheinbar gesunden Container (Prod 2.12.:
    Abstürze im Limit von backend und db blieben unsichtbar). detect_container_restarts hält den
    Befund deshalb als Ereignis fest, diese Prüfung wertet es aus."""
    cgroup = "ok" if cgroup_oom.available() else "unavailable"
    rows = db.execute(
        select(SystemHealthEvent.subject, SystemHealthEvent.created_at)
        .where(
            SystemHealthEvent.kind == "container_restart",
            SystemHealthEvent.reason.in_((OOM_EVENT_REASON, OOM_PROCESS_EVENT_REASON)),
            SystemHealthEvent.created_at >= now - CONTAINER_OOM_WINDOW,
        )
        .order_by(SystemHealthEvent.created_at.desc())
    ).all()
    if not rows:
        return HealthCheckRead(key="container_oom", status="ok", params={"count": 0, "services": "", "lastAt": "", "cgroup": cgroup})
    services = sorted({subject.removeprefix("container:") for subject, _ in rows})
    return HealthCheckRead(
        key="container_oom",
        status="critical",
        params={"count": len(rows), "services": ", ".join(services), "lastAt": _iso(rows[0][1]) or "", "cgroup": cgroup},
    )


def _check_admin_passkeys(db: Session) -> HealthCheckRead:
    """Gesperrte Admin-Passkeys (Review L8): der Zähler eines Passkeys lief zurück - Hinweis auf
    einen geklonten Schlüssel. Kritisch, bis der Passkey per admin_cli reset-passkeys entfernt ist."""
    from app.models import UserMfaFactor

    locked = db.scalar(
        select(func.count()).where(UserMfaFactor.platform_admin_id.is_not(None), UserMfaFactor.locked_at.is_not(None))
    ) or 0
    return HealthCheckRead(key="admin_passkeys", status="critical" if locked else "ok", params={"count": locked})


def _check_admin_without_passkey(db: Session, now: datetime) -> HealthCheckRead:
    """Aktive Plattform-Admin-Konten, die seit über ADMIN_WITHOUT_PASSKEY_WARNING_AGE bestehen und
    keinen Passkey haben (neu angelegt und nie angemeldet, Bootstrap-Konto, nach
    `admin_cli reset-passkeys`): wer das Passwort kennt und den Admin-Einstieg erreicht, kann den
    ersten Passkey selbst einrichten (admin_mfa_service.prepare_login, Status setup_required).
    Gezählt wird wie dort: jeder hinterlegte Passkey zählt, auch ein gesperrter (dann meldet
    admin_passkeys). Massgeblich ist das Alter des Kontos - wann ein Passkey entfernt wurde, ist
    nicht gespeichert; nach reset-passkeys erscheint ein älteres Konto deshalb sofort."""
    from app.models import PlatformAdmin, UserMfaFactor

    has_passkey = (
        select(UserMfaFactor.id)
        .where(UserMfaFactor.platform_admin_id == PlatformAdmin.id, UserMfaFactor.factor_type == "webauthn")
        .exists()
    )
    from app.services.admin_mfa_service import passkey_setup_open

    admins = list(db.scalars(select(PlatformAdmin).where(PlatformAdmin.is_active.is_(True), ~has_passkey)))
    count = sum(1 for admin in admins if admin.created_at is not None and admin.created_at <= now - ADMIN_WITHOUT_PASSKEY_WARNING_AGE)
    # 1.9.1 (Audit B-02): Frist der Ersteinrichtung abgelaufen - Login abgewiesen, bis eine Owner-Person
    # neu freigibt (admin_cli allow-passkey-setup); zählt auch, wenn das Konto jünger ist
    expired = sum(1 for admin in admins if not passkey_setup_open(admin, now))
    hours = round(ADMIN_WITHOUT_PASSKEY_WARNING_AGE.total_seconds() / 3600)
    return HealthCheckRead(
        key="admin_without_passkey", status="warning" if count or expired else "ok",
        params={
            "count": count, "hours": hours, "expired": expired, "setupHours": settings.admin_passkey_setup_hours,
            "tenants": _tenants_without_passkey_admin(db),
        },
    )


def _tenants_without_passkey_admin(db: Session) -> int:
    """Organisationen, in denen kein aktives Konto mit Rechteverwaltung (access.manage) einen
    nutzbaren Passkey hat (1.15, Passkey-Pflicht für Admins, Risiko «einziger Admin»). Nur zur
    Information im Systemstatus: neue Organisationen erscheinen hier, bis ihr Admin sich das erste
    Mal angemeldet hat; die Pflicht selbst greift beim Login (app/core/passkey_policy.py)."""
    from app.core.permissions import P
    from app.core.permissions import ADMIN_ROLE_KEY
    from app.models import AppUser, Tenant, TenantRole, TenantRolePermission, UserMfaFactor, UserRole

    admin_with_passkey = (
        select(AppUser.id)
        .join(UserRole, UserRole.user_id == AppUser.id)
        .join(TenantRole, TenantRole.id == UserRole.role_id)
        .where(
            AppUser.tenant_id == Tenant.id, AppUser.is_active.is_(True), AppUser.login_enabled.is_(True),
            (TenantRole.system_key == ADMIN_ROLE_KEY) | select(TenantRolePermission.role_id).where(
                TenantRolePermission.role_id == TenantRole.id, TenantRolePermission.permission_key == P.ACCESS_MANAGE.value,
            ).exists(),
            select(UserMfaFactor.id).where(
                UserMfaFactor.user_id == AppUser.id, UserMfaFactor.factor_type == "webauthn", UserMfaFactor.locked_at.is_(None),
            ).exists(),
        )
        .exists()
    )
    return db.scalar(select(func.count()).select_from(Tenant).where(~admin_with_passkey)) or 0


def _check_alert_channel(db: Session, now: datetime) -> HealthCheckRead:
    """Ist der Alarmkanal selbst funktionsfähig (1.9.1, Security-Audit D-02)? Sichtbar über Seite
    und Statusendpunkt, also auch dann, wenn ntfy ausfällt:

    - ntfy ausgeschaltet bzw. nicht eingerichtet: in der Produktion Warnung (Alarme erscheinen nur,
      wenn jemand /admin/system öffnet), sonst ok.
    - Ereignisse, die ntfy seit über ALERT_UNDELIVERED_AFTER nicht angenommen hat: kritisch (der
      Statusendpunkt antwortet dann 503 - Uptime Kuma schlägt an).
    - Letzter Versand gescheitert (auch das Lebenszeichen): Warnung.
    - Status-Token wurde schon abgefragt, aber seit über ``alert_status_poll_max_minutes`` nicht mehr
      (Monitor abgeschaltet oder mit altem Token): Warnung. Nie abgefragt = kein externer Monitor
      eingerichtet, kein Problem."""
    from app.models import PlatformNotificationSettings
    from app.services.system_alert_service import NOTIFIED_EVENT_KINDS

    row = db.get(PlatformNotificationSettings, 1)
    enabled = bool(row is not None and row.ntfy_enabled and row.ntfy_server_url and row.ntfy_topic)
    undelivered, oldest = 0, None
    if enabled:
        undelivered, oldest = db.execute(
            select(func.count(), func.min(SystemHealthEvent.created_at)).where(
                SystemHealthEvent.kind.in_(NOTIFIED_EVENT_KINDS),
                SystemHealthEvent.notified_at.is_(None),
                SystemHealthEvent.created_at >= now - ALERT_RESEND_WINDOW,
                SystemHealthEvent.created_at < now - ALERT_UNDELIVERED_AFTER,
            )
        ).one()
    polled = row.status_polled_at if row is not None else None
    poll_minutes = int((now - polled).total_seconds() // 60) if polled is not None else 0
    monitor = "none" if row is None or row.status_token_hash is None or polled is None else (
        "stale" if poll_minutes > settings.alert_status_poll_max_minutes else "ok"
    )
    if not enabled:
        state = "disabled"
    elif undelivered:
        state = "undelivered"
    elif row.last_send_error:
        state = "failing"
    else:
        state = "ok"
    status: HealthStatus = "ok"
    if state == "undelivered":
        status = "critical"
    elif state == "failing" or monitor == "stale" or (state == "disabled" and settings.is_production):
        status = "warning"
    return HealthCheckRead(
        key="alert_channel",
        status=status,
        params={
            "state": state, "undelivered": int(undelivered or 0),
            "oldestMinutes": int((now - oldest).total_seconds() // 60) if oldest is not None else 0,
            "lastSentAt": (_iso(row.last_sent_at) if row is not None else None) or "none",
            "monitor": monitor, "pollMinutes": poll_minutes,
        },
    )


def _check_subprocessors(db: Session) -> HealthCheckRead:
    """Liste der Unterauftragsbearbeiter (LEG-004): leer = die öffentliche Seite zeigt «wird
    ergänzt» und die Datenschutzerklärung verweist ins Leere - Warnung, bis der Betreiber sie füllt."""
    from app.services import subprocessor_service

    entries = subprocessor_service.count(db)
    return HealthCheckRead(key="subprocessors", status="ok" if entries else "warning", params={"count": entries})


def _check_subprocessor_notice(db: Session) -> HealthCheckRead:
    """Die Liste der Unterauftragsbearbeiter wurde geändert, die Vereine sind seither nicht
    informiert worden (User-Entscheid 2026-11-28: kein automatischer Versand) - Warnung, bis der
    Betreiber «Vereine informieren» auslöst."""
    from app.services import subprocessor_service

    pending = subprocessor_service.notice_pending(db) and subprocessor_service.count(db) > 0
    return HealthCheckRead(key="subprocessor_notice", status="warning" if pending else "ok")


def _check_photo_queue(db: Session, now: datetime) -> HealthCheckRead:
    queued, oldest = db.execute(
        select(func.count(), func.min(PhotoAnalysisJob.created_at)).where(PhotoAnalysisJob.status == "queued")
    ).one()
    oldest_minutes = round((now - oldest).total_seconds() / 60) if oldest else 0
    status: HealthStatus = "warning" if oldest and now - oldest > PHOTO_QUEUE_WARNING_AGE else "ok"
    return HealthCheckRead(key="photo_queue", status=status, params={"queued": queued, "oldestMinutes": oldest_minutes})


def _check_document_queue(db: Session, now: datetime) -> HealthCheckRead:
    """Warteschlange des document-worker (PDF-Ansicht, Textextraktion): staut sie sich, läuft
    der Worker nicht oder kommt nicht nach; endgültig gescheiterte Aufträge brauchen eine
    Entscheidung (Datei prüfen, «Erneut verarbeiten», document_admin requeue)."""
    queued, oldest = db.execute(
        select(func.count(), func.min(DocumentJob.run_after)).where(DocumentJob.status == "queued", DocumentJob.run_after <= now)
    ).one()
    failed = db.scalar(
        select(func.count()).where(DocumentJob.status == "failed", DocumentJob.updated_at >= now - DOCUMENT_FAILED_WINDOW)
    ) or 0
    oldest_minutes = round((now - oldest).total_seconds() / 60) if oldest else 0
    stalled = bool(oldest and now - oldest > DOCUMENT_QUEUE_WARNING_AGE)
    status: HealthStatus = "warning" if stalled or failed else "ok"
    return HealthCheckRead(key="document_queue", status=status, params={"queued": queued, "oldestMinutes": oldest_minutes, "failed": failed})


# Hash ohne Treffer (64 Nullen) für den Systemcheck der Prüfseite - nie ein echtes Dokument.
VERIFY_PROBE_SHA256 = "0" * 64
VERIFY_LATENCY_WARNING_MS = 2000


def _check_document_verification() -> HealthCheckRead:
    """Öffentliche Prüfseite: Prüf-Endpoint der Abgabebox erreichbar und die Funktion
    verify_document (Rechte der Rolle hocx_abgabebox) lesbar. Intern ohne Traefik, damit das
    Rate-Limit nicht zählt. Erwartet 200 {"found": false}."""
    url = f"{settings.abgabebox_internal_url.rstrip('/')}/api/public/verify"
    request = urllib.request.Request(
        url, data=json.dumps({"sha256": VERIFY_PROBE_SHA256}).encode(), headers={"Content-Type": "application/json"}, method="POST"
    )
    started = time.monotonic()
    with urllib.request.urlopen(request, timeout=5) as response:
        body = json.loads(response.read().decode() or "{}")
    latency_ms = round((time.monotonic() - started) * 1000)
    if body != {"found": False}:
        raise RuntimeError(f"Unerwartete Antwort: {str(body)[:200]}")
    status: HealthStatus = "warning" if latency_ms > VERIFY_LATENCY_WARNING_MS else "ok"
    return HealthCheckRead(key="document_verification", status=status, params={"latencyMs": latency_ms})


VIDEO_QUEUE_WARNING_AGE = timedelta(minutes=90)


def _check_video_queue(db: Session, now: datetime) -> HealthCheckRead:
    """Galerie-Videos (video_asset, media-worker): wartet ein Video länger als 90 min (ein
    30-Minuten-4K-Video braucht rund 80 min), läuft der media-worker nicht oder kommt nicht nach;
    gescheiterte Videos (nicht lesbar, Zeitlimit) zeigen Formatprobleme."""
    from app.services.media_processing_service import queue_stats

    queued, oldest, failed = queue_stats(db)
    oldest_minutes = round((now - oldest).total_seconds() / 60) if oldest else 0
    stalled = bool(oldest and now - oldest > VIDEO_QUEUE_WARNING_AGE)
    status: HealthStatus = "warning" if stalled else "ok"
    return HealthCheckRead(key="video_queue", status=status, params={"queued": queued, "oldestMinutes": oldest_minutes, "failed": failed})


def _check_photo_display_cache() -> HealthCheckRead:
    """Ansichtsstufe der Galerie (1.12): Belegung des lokalen Caches. Liegt er deutlich über der
    Obergrenze, räumt der Job photo_display_cache_cleanup nicht auf (Job/Volume prüfen)."""
    from app.services import photo_display_cache

    usage = photo_display_cache.cache_usage()
    limit = photo_display_cache.max_bytes()
    status: HealthStatus = "warning" if usage.bytes > limit * 1.2 else "ok"
    mb = 1024 * 1024
    return HealthCheckRead(
        key="photo_display_cache",
        status=status,
        params={"usedMb": round(usage.bytes / mb), "maxMb": round(limit / mb), "files": usage.files},
    )


# Claude-Zugriff (1.8): Erreichbarkeit des Connectors und Alarmsignale (Plan 8, «Massenabzug»)
CLAUDE_DENIED_WARNING_PER_HOUR = 50
CLAUDE_ERRORS_WARNING_PER_HOUR = 10


def _check_claude_connector(db: Session) -> HealthCheckRead:
    """Connector-Container (``claude-connector``) antwortet auf /healthz; dazu Signale der letzten
    Stunde: viele Ablehnungen, Limitüberschreitungen, Fehler und erkannte Token-Wiederverwendung
    (24 h). Nicht eingerichtet (keine CLAUDE_CONNECTOR_DOMAIN): ok mit configured 0."""
    from app.claude_access import metrics, settings_service

    if not settings.claude_resource_url:
        return HealthCheckRead(key="claude_connector", status="ok", params={
            "configured": 0, "enabled": 0, "latencyMs": 0, "denied": 0, "limited": 0, "errors": 0, "tokenReuse": 0, "dailyLimit": 0})
    signals = metrics.alert_signals(db)
    enabled = 1 if settings_service.platform_enabled(db) else 0
    url = f"{settings.claude_connector_internal_url.rstrip('/')}/healthz"
    started = time.monotonic()
    with urllib.request.urlopen(urllib.request.Request(url), timeout=5) as response:  # noqa: S310 - feste interne URL
        body = json.loads(response.read().decode() or "{}")
    latency_ms = round((time.monotonic() - started) * 1000)
    if body.get("status") != "ok":
        raise RuntimeError("Unerwartete Antwort des Connectors")
    status: HealthStatus = "ok"
    # Tageslimit (1.10): eine Verbindung, die heute ein Tageslimit erreicht hat, hält die Warnung bis zum
    # Tageswechsel - so meldet ntfy das Erreichen einmal (entprellt) und nicht nur in der ersten Stunde
    if (signals["token_reuse_24h"] or signals["denied_1h"] > CLAUDE_DENIED_WARNING_PER_HOUR or signals["errors_1h"] > CLAUDE_ERRORS_WARNING_PER_HOUR
            or signals["limited_1h"] or signals["daily_limit_today"]):
        status = "warning"
    return HealthCheckRead(key="claude_connector", status=status, params={
        "configured": 1, "enabled": enabled, "latencyMs": latency_ms, "denied": signals["denied_1h"], "limited": signals["limited_1h"],
        "errors": signals["errors_1h"], "tokenReuse": signals["token_reuse_24h"], "dailyLimit": signals["daily_limit_today"],
    })


RENDER_QUEUE_WARNING_AGE = timedelta(minutes=10)
RENDER_FAILED_WINDOW = timedelta(hours=24)


def _check_render_queue(db: Session, now: datetime) -> HealthCheckRead:
    """PDF-Aufträge (document_render_job, job-worker): staut sich die Warteschlange, läuft der
    job-worker nicht oder kommt nicht nach; gescheiterte Aufträge zeigen Vorlagen- oder
    Renderprobleme (Details im Fehlerprotokoll)."""
    queued, oldest = db.execute(
        text("SELECT count(*), min(created_at) FROM document_render_job WHERE status = 'queued'")
    ).one()
    failed = db.scalar(
        text("SELECT count(*) FROM document_render_job WHERE status = 'failed' AND finished_at >= :since AND error_status >= 500"),
        {"since": now - RENDER_FAILED_WINDOW},
    ) or 0
    oldest_minutes = round((now - oldest).total_seconds() / 60) if oldest else 0
    stalled = bool(oldest and now - oldest > RENDER_QUEUE_WARNING_AGE)
    status: HealthStatus = "warning" if stalled or failed else "ok"
    return HealthCheckRead(key="render_queue", status=status, params={"queued": queued, "oldestMinutes": oldest_minutes, "failed": failed})


CLOUD_IMPORT_STALL_AGE = timedelta(minutes=30)
CLOUD_IMPORT_SECRET_WARNING_DAYS = 30
# Mehr als so viel gestagte Import-Dateien = Verarbeitung kommt nicht nach (Platte)
CLOUD_IMPORT_STAGED_WARNING_BYTES = 20 * 1024**3


def cloud_import_secret_expiries() -> dict[str, str]:
    """Ablaufdaten der Client-Secrets je konfiguriertem Anbieter (JJJJ-MM-TT aus der .env).
    Weitere Anbieter tragen ihr Feld hier ein."""
    expiries: dict[str, str] = {}
    if settings.cloud_import_ms_client_id:
        expiries["microsoft"] = settings.cloud_import_ms_client_secret_expires
    # Google-Client-Secrets laufen standardmässig nicht ab: nur überwachen, wenn ein Datum gesetzt ist
    if settings.cloud_import_google_client_id and settings.cloud_import_google_client_secret_expires.strip():
        expiries["google"] = settings.cloud_import_google_client_secret_expires
    return expiries


def _check_cloud_import(db: Session, now: datetime) -> HealthCheckRead:
    """Datei-Import aus Cloud-Diensten (Plan §12.3): Warteschlange, Aufträge ohne Fortschritt
    (nicht gedrosselt), Anteil «neu anmelden» und Ablauf der Client-Secrets (Warnung 30 Tage
    vorher, kritisch ab Ablauf - danach scheitert jede Anmeldung still)."""
    rows = db.execute(
        text(
            "SELECT status, count(*) FROM import_job WHERE status IN ('listing', 'queued', 'running', 'needs_reauth') "
            "AND source NOT IN ('zip', 'folder') GROUP BY status"
        )
    ).all()
    counts = {status: count for status, count in rows}
    stalled = db.scalar(
        text(
            "SELECT count(*) FROM import_job WHERE status IN ('listing', 'running') AND source NOT IN ('zip', 'folder') "
            "AND coalesce(last_progress_at, updated_at) < :cutoff AND (not_before IS NULL OR not_before < :now)"
        ),
        {"cutoff": now - CLOUD_IMPORT_STALL_AGE, "now": now},
    ) or 0
    # Belegung der Zwischenablage (heruntergeladen bzw. hochgeladen, noch nicht verarbeitet), Plan §12.3
    staged_bytes = int(db.scalar(text("SELECT coalesce(sum(size_bytes), 0) FROM import_item WHERE status = 'staged'")) or 0)
    secret_days: int | None = None
    secret_invalid = False
    for value in cloud_import_secret_expiries().values():
        if not value:
            secret_invalid = True
            continue
        try:
            expires = date.fromisoformat(value.strip())
        except ValueError:
            secret_invalid = True
            continue
        days = (expires - now.date()).days
        secret_days = days if secret_days is None else min(secret_days, days)
    status: HealthStatus = "ok"
    if stalled or secret_invalid or staged_bytes > CLOUD_IMPORT_STAGED_WARNING_BYTES or (secret_days is not None and secret_days <= CLOUD_IMPORT_SECRET_WARNING_DAYS):
        status = "warning"
    if secret_days is not None and secret_days < 0:
        status = "critical"
    return HealthCheckRead(key="cloud_import", status=status, params={
        "active": int(counts.get("listing", 0) + counts.get("queued", 0) + counts.get("running", 0)),
        "needsReauth": int(counts.get("needs_reauth", 0)),
        "stalled": int(stalled),
        "secretKnown": 1 if secret_days is not None else 0,
        "secretDays": int(secret_days or 0),
        "secretMissing": 1 if secret_invalid else 0,
        "providers": len(cloud_import_secret_expiries()),
        "stagedMb": staged_bytes // 1024**2,
    })


# Laufzeitkennzahlen der Dienstprozesse (core/runtime_metrics.py, Migration 0148).
RUNTIME_REPORT_MAX_AGE = timedelta(seconds=60)
RUNTIME_LAG_WARNING_MS = 1000
RUNTIME_LAG_CRITICAL_MS = 10000


def _check_runtime(db: Session, now: datetime) -> HealthCheckRead:
    """Event-Loop-Verzögerung und Pool-/Threadpool-Sättigung aller Prozesse der letzten Minute.
    Ein blockierter Event-Loop oder ein voller Pool trifft alle Mandanten dieses Workers - das
    soll auffallen, bevor Nutzer Zeitüberschreitungen melden."""
    rows = db.execute(
        text("SELECT process_kind, metrics FROM system_runtime_metric WHERE reported_at >= :since"),
        {"since": now - RUNTIME_REPORT_MAX_AGE},
    ).all()
    if not rows:
        return HealthCheckRead(key="runtime", status="unknown", params={"instances": 0})
    max_lag = pool_peak = thread_peak = timeouts = 0
    for row in rows:
        metrics = row.metrics or {}
        max_lag = max(max_lag, int(metrics.get("loop_lag_max_ms") or 0))
        # Abgewiesen wegen Überlast: Pool-Timeout oder kein Platz in der Request-Annahme
        timeouts += int(metrics.get("pool_timeouts") or 0) + int(metrics.get("admission_timeouts") or 0)
        if metrics.get("pool_capacity"):
            pool_peak = max(pool_peak, round(100 * int(metrics.get("pool_checked_out_max") or 0) / int(metrics["pool_capacity"])))
        if metrics.get("threadpool_total"):
            thread_peak = max(thread_peak, round(100 * int(metrics.get("threadpool_busy_max") or 0) / int(metrics["threadpool_total"])))
    status: HealthStatus = "ok"
    if max_lag >= RUNTIME_LAG_WARNING_MS or pool_peak >= 100 or thread_peak >= 100 or timeouts:
        status = "warning"
    if max_lag >= RUNTIME_LAG_CRITICAL_MS:
        status = "critical"
    return HealthCheckRead(
        key="runtime",
        status=status,
        params={"instances": len(rows), "maxLagMs": max_lag, "poolPeakPercent": pool_peak, "threadPeakPercent": thread_peak, "poolTimeouts": timeouts},
    )


def _check_collaboration(db: Session, now: datetime) -> HealthCheckRead:
    """Live-Zusammenarbeit (Collaboration 1.7, P2-4): offene WebSockets und Probleme der Verteilung
    aus den Laufzeitkennzahlen der letzten Minute. Verlorene Ereignisse heilen sich über die
    Revision (Clients laden nach) - wiederholte Fehler deuten aber auf ein Redis-Problem."""
    rows = db.execute(
        text("SELECT metrics FROM system_runtime_metric WHERE reported_at >= :since AND process_kind = 'backend'"),
        {"since": now - RUNTIME_REPORT_MAX_AGE},
    ).scalars().all()
    if not rows:
        return HealthCheckRead(key="collaboration", status="unknown", params={"instances": 0})
    totals = {"open": 0, "connects": 0, "publishFailed": 0, "reconnects": 0, "rateLimited": 0, "rejected": 0, "lockDenied": 0}
    keys = {
        "connects": "collab_ws_connects", "publishFailed": "collab_publish_failed", "reconnects": "collab_pubsub_reconnects",
        "rateLimited": "collab_ws_rate_limited", "rejected": "collab_ws_rejected_cap", "lockDenied": "collab_lock_denied",
    }
    for metrics in rows:
        metrics = metrics or {}
        totals["open"] += int(metrics.get("collab_ws_open_max") or 0)
        for param, key in keys.items():
            totals[param] += int(metrics.get(key) or 0)
    status: HealthStatus = "warning" if totals["publishFailed"] or totals["reconnects"] else "ok"
    return HealthCheckRead(key="collaboration", status=status, params={"instances": len(rows), **totals})


# Abgewiesene neue Nutzer bei Überlast (db_admission.py, Migration 0151). Ein Fenster von fünf
# Minuten, damit eine Überlast-Phase nicht zwischen zwei Prüfungen (alle 30 s) und den
# 15-s-Meldungen der Worker flackernd "behoben" wirkt.
OVERLOAD_WINDOW = timedelta(minutes=5)


def _check_overload(db: Session, now: datetime) -> HealthCheckRead:
    """Warnung, solange Nutzer wegen Überlast die Überlast-Seite sehen."""
    row = db.execute(
        text(
            "SELECT COALESCE(SUM(rejected), 0) AS rejected, COALESCE(SUM(users), 0) AS users, "
            "COUNT(DISTINCT tenant_id) AS tenants, COALESCE(MAX(pressure_percent), 0) AS pressure "
            "FROM overload_rejection WHERE created_at >= :since"
        ),
        {"since": now - OVERLOAD_WINDOW},
    ).one()
    return HealthCheckRead(
        key="overload",
        status="warning" if row.rejected else "ok",
        params={
            "minutes": int(OVERLOAD_WINDOW.total_seconds() // 60),
            "rejected": int(row.rejected),
            "users": int(row.users),
            "tenants": int(row.tenants),
            "pressurePercent": int(row.pressure),
        },
    )


OVERLOAD_HISTORY_DAYS = 7


def overload_by_tenant(db: Session, now: datetime) -> list[OverloadTenantRead]:
    """Abweisungen der letzten Tage je Mandant und Stufe für /admin/system, neueste zuerst.
    "users" summiert die Zählung je Meldung - ein Nutzer, der über mehrere Meldungen hinweg
    abgewiesen wurde, zählt mehrfach (Obergrenze, nicht exakt)."""
    rows = db.execute(
        text(
            "SELECT t.public_id, t.name AS tenant_name, p.name AS plan_name, r.load_priority, "
            "SUM(r.rejected) AS rejected, SUM(r.users) AS users, MIN(r.created_at) AS first_at, MAX(r.created_at) AS last_at "
            "FROM overload_rejection r LEFT JOIN tenant t ON t.id = r.tenant_id LEFT JOIN plan p ON p.code = t.plan_code "
            "WHERE r.created_at >= :since "
            "GROUP BY t.public_id, t.name, p.name, r.load_priority ORDER BY MAX(r.created_at) DESC LIMIT 100"
        ),
        {"since": now - timedelta(days=OVERLOAD_HISTORY_DAYS)},
    ).all()
    return [
        OverloadTenantRead(
            tenant_id=str(row.public_id) if row.public_id else None,
            tenant_name=row.tenant_name,
            plan_name=row.plan_name,
            load_priority=int(row.load_priority),
            rejected=int(row.rejected),
            users=int(row.users),
            first_at=row.first_at,
            last_at=row.last_at,
        )
        for row in rows
    ]


_EMAIL_CHECK_STATUS: dict[str, HealthStatus] = {
    # Nicht eingerichtet ist ein bewusster Zustand: sichtbar (grau), aber kein Alarm.
    "disabled": "unknown", "never": "ok", "ok": "ok", "failing": "critical", "rejecting": "warning",
}


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _check_email(db: Session) -> HealthCheckRead:
    """E-Mail-Versand (1.5.1): Ergebnis der letzten echten Versandversuche aus
    notifications/delivery_status.py (Loop, Login-Code, Test-Mail, Verbindungsprobe) - nicht nur,
    ob der Loop läuft. «failing» ist kritisch, weil Anmeldungen mit Mailcode dann scheitern."""
    from app.notifications import delivery_status

    current = delivery_status.read(db)
    return HealthCheckRead(
        key="email",
        status=_EMAIL_CHECK_STATUS[current.state],
        params={
            "state": current.state, "failures": current.failures, "reason": current.reason,
            "lastSuccessAt": _iso(current.last_success_at), "lastFailureAt": _iso(current.last_failure_at),
            "failingSince": _iso(current.failing_since),
        },
    )


# Teure Vollzählungen (verwaiste Dateien über alle Referenzen, Belegung des lokalen S3) ändern sich
# langsam - je Prozess höchstens stündlich rechnen statt bei jedem 30-s-Tick (Concurrency-Audit
# CONC-024: mit wachsendem Bestand näherten sie sich dem statement_timeout).
SLOW_CHECK_TTL_SECONDS = 3600
_slow_check_cache: dict[str, tuple[float, object]] = {}


def _cached_slow_check(key: str, fn):
    now = time.monotonic()
    cached = _slow_check_cache.get(key)
    if cached is not None and now - cached[0] < SLOW_CHECK_TTL_SECONDS:
        return cached[1]
    result = fn()
    _slow_check_cache[key] = (now, result)
    return result


# Zuletzt protokollierter Fehler je Prüfung - ein dauerhaft kaputter Check soll nicht alle 30 s
# einen Eintrag ins Fehlerprotokoll schreiben, sondern nur beim ersten Auftreten bzw. neuer Ursache.
_reported_check_errors: dict[str, str] = {}


def _run_check(
    key: str, fn, *, failure_status: HealthStatus = "critical", db: Session | None = None, report_errors: bool | None = None
) -> list[HealthCheckRead]:
    """Ein Ausfall einer Prüfung ist selbst ein Befund (Dienst nicht erreichbar) - er darf aber
    die übrigen Prüfungen nicht verhindern.

    Reine DB-Auswertungen (failure_status="unknown") scheitern nur durch einen Bug (z. B. nach
    einer Migration). Das landet seit Audit 08 (2026-11) gedrosselt im Fehlerprotokoll, und der
    Alarmdienst meldet eine dauerhaft fehlschlagende Prüfung als Warnung (check_failed)."""
    if report_errors is None:
        report_errors = failure_status == "unknown" and db is not None
    try:
        result = fn()
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"[:500]
        if db is not None:
            db.rollback()
        if report_errors and db is not None and _reported_check_errors.get(key) != error:
            _reported_check_errors[key] = error
            record_system_error(db, exc=exc)  # wirft nie, rollt selbst zurück
        return [HealthCheckRead(key=key, status=failure_status, error=error)]
    _reported_check_errors.pop(key, None)
    return result if isinstance(result, list) else [result]


def collect_checks(db: Session, now: datetime) -> list[HealthCheckRead]:
    checks: list[HealthCheckRead] = []
    checks += _run_check("postgres", lambda: _check_postgres(db), db=db)
    checks += _run_check("redis", _check_redis)
    clamav = _run_check("clamav", lambda: _check_clamav(now))
    if len(clamav) == 1 and clamav[0].key == "clamav":
        # Nicht erreichbar - Signaturalter ist dann unbekannt, kein eigener Alarm.
        clamav.append(HealthCheckRead(key="clamav_signatures", status="unknown"))
    checks += clamav
    checks += _run_check("storage", _check_storage)
    checks += _run_check("object_storage", _check_object_storage)
    # Reine DB-Auswertungen: ein Fehler hier ist ein Bug, kein Ausfall - "unknown" statt Alarm.
    checks += _run_check("error_rate", lambda: _check_error_rate(db), failure_status="unknown", db=db)
    checks += _run_check("scan_backlog", lambda: _check_scan_backlog(db), failure_status="unknown", db=db)
    checks += _run_check("orphaned_files", lambda: _cached_slow_check("orphaned_files", lambda: _check_orphaned_files(db)), failure_status="unknown", db=db)
    checks += _run_check("tenant_offboarding", lambda: _check_tenant_offboarding(db), failure_status="unknown", db=db)
    # Netzwerkprüfung: ein Ausfall des Captcha-Dienstes ist kein Bug, nicht ins Fehlerprotokoll.
    checks += _run_check("captcha_endpoint", _check_captcha_endpoint, failure_status="unknown", db=db, report_errors=False)
    checks += _run_check("security", lambda: _check_security(db), failure_status="unknown", db=db)
    checks += _run_check("admin_passkeys", lambda: _check_admin_passkeys(db), failure_status="unknown", db=db)
    checks += _run_check("admin_without_passkey", lambda: _check_admin_without_passkey(db, now), failure_status="unknown", db=db)
    checks += _run_check("subprocessors", lambda: _check_subprocessors(db), failure_status="unknown", db=db)
    checks += _run_check("subprocessor_notice", lambda: _check_subprocessor_notice(db), failure_status="unknown", db=db)
    checks += _run_check("auth_protection", lambda: _check_auth_protection(db), failure_status="unknown", db=db)
    # Lokale Prüfungen ohne Netz (Status aus Redis bzw. Datei): Ausfall = Bug, kein Alarm
    checks += _run_check("password_leak", _check_password_leak, failure_status="unknown", db=db)
    checks += _run_check("geoip", _check_geoip, failure_status="unknown", db=db)
    checks += _run_check("rls_unscoped", lambda: _check_rls_unscoped(db), failure_status="unknown", db=db)
    checks += _run_check("session_binding", lambda: _check_session_binding(db), failure_status="unknown", db=db)
    checks += _run_check("log_chain", lambda: _check_log_chain(db, now), failure_status="unknown", db=db)
    checks += _run_check("log_offsite", lambda: _check_log_offsite(db, now), failure_status="unknown", db=db)
    checks += _run_check("parser_network", lambda: _check_parser_network(db), failure_status="unknown", db=db)
    # Nicht erreichbar ist ein Ausfall (kritisch, ntfy), kein Bug - nicht ins Fehlerprotokoll
    checks += _run_check("parser_service", _check_parser_service, db=db, report_errors=False)
    checks += _run_check("traefik_files", _check_traefik_files, failure_status="unknown", db=db)
    checks += _run_check("traefik_routing", _check_traefik_routing, failure_status="unknown", db=db)
    checks += _run_check("photo_queue", lambda: _check_photo_queue(db, now), failure_status="unknown", db=db)
    checks += _run_check("document_queue", lambda: _check_document_queue(db, now), failure_status="unknown", db=db)
    checks += _run_check("render_queue", lambda: _check_render_queue(db, now), failure_status="unknown", db=db)
    checks += _run_check("video_queue", lambda: _check_video_queue(db, now), failure_status="unknown", db=db)
    checks += _run_check("photo_display_cache", lambda: _cached_slow_check("photo_display_cache", _check_photo_display_cache), failure_status="unknown", db=db)
    checks += _run_check("cloud_import", lambda: _check_cloud_import(db, now), failure_status="unknown", db=db)
    checks += _run_check("runtime", lambda: _check_runtime(db, now), failure_status="unknown", db=db)
    checks += _run_check("collaboration", lambda: _check_collaboration(db, now), failure_status="unknown", db=db)
    checks += _run_check("overload", lambda: _check_overload(db, now), failure_status="unknown", db=db)
    checks += _run_check("document_verification", _check_document_verification)
    checks += _run_check("claude_connector", lambda: _check_claude_connector(db), db=db)
    checks += _run_check("storage_migration", lambda: _check_storage_migration(db, now), failure_status="unknown", db=db)
    checks += _run_check("deploy_maintenance", lambda: _check_deploy_maintenance(db, now), failure_status="unknown", db=db)
    checks += _run_check("local_s3", lambda: _cached_slow_check("local_s3", lambda: _check_local_s3(db)), failure_status="unknown", db=db)
    checks += _run_check("backup", lambda: _check_backup(db, now), failure_status="unknown", db=db)
    checks += _run_check("email", lambda: _check_email(db), failure_status="unknown", db=db)
    checks += _run_check("container_oom", lambda: _check_container_oom(db, now), failure_status="unknown", db=db)
    checks += _run_check("alert_channel", lambda: _check_alert_channel(db, now), failure_status="unknown", db=db)
    checks += _run_check("domain_certs", lambda: _check_domain_certs(db, now), failure_status="unknown", db=db)
    # Liest nur das Ergebnis des Jobs mail_domain_check (Redis), keine DNS-Abfrage hier
    checks += _run_check("mail_domain", lambda: _check_mail_domain(db), failure_status="unknown", db=db)
    return checks


# ── Snapshot ──────────────────────────────────────────────────────────────────────────────


def collect_snapshot(db: Session, *, now: datetime | None = None) -> SystemHealthSnapshot:
    now = now or datetime.now(timezone.utc)
    docker_configured = bool(settings.docker_api_url)
    project, containers, docker_error = None, [], None
    if docker_configured:
        try:
            project, containers = collect_containers()
        except docker_api.DockerApiUnavailable as exc:
            docker_error = str(exc)[:500]
    return SystemHealthSnapshot(
        collected_at=now,
        docker_configured=docker_configured,
        docker_available=docker_configured and docker_error is None,
        docker_error=docker_error,
        compose_project=project,
        containers=mark_intentionally_stopped_local_s3(db, containers),
        checks=collect_checks(db, now),
    )


def load_snapshot() -> SystemHealthSnapshot | None:
    try:
        raw = get_redis_sync().get(SNAPSHOT_REDIS_KEY)
    except Exception:
        _logger.warning("Systemstatus-Snapshot konnte nicht aus Redis gelesen werden", exc_info=True)
        return None
    return SystemHealthSnapshot.model_validate_json(raw) if raw else None


def store_snapshot(snapshot: SystemHealthSnapshot) -> None:
    get_redis_sync().set(SNAPSHOT_REDIS_KEY, snapshot.model_dump_json())


def is_stale(snapshot: SystemHealthSnapshot | None, now: datetime) -> bool:
    return snapshot is None or now - snapshot.collected_at > SNAPSHOT_MAX_AGE


def detect_container_restarts(db: Session, previous: SystemHealthSnapshot | None, current: SystemHealthSnapshot) -> None:
    """Neustart = gleicher Container (gleiche ID), aber neuer Startzeitpunkt - also Absturz mit
    Restart-Policy oder `docker restart`. Ein neu erstellter Container (Deploy: neue ID) zählt
    bewusst nicht, sonst meldete jeder Deploy jeden Dienst als "neu gestartet"."""
    if previous is None:
        return
    before = {container.service: container for container in previous.containers}
    for container in current.containers:
        old = before.get(container.service)
        if old is None or old.container_id != container.container_id or old.started_at == container.started_at or container.started_at is None:
            continue
        # Speichermangel als Ursache: Docker meldet es am gestoppten Container (OOMKilled), den wir
        # je nach Takt vor dem Neustart sehen oder - bei gehaltenem Flag - danach noch.
        oom = container.oom_killed or old.oom_killed
        message = f"{container.name} läuft seit {container.started_at.astimezone(_TZ):%d.%m.%Y %H:%M:%S} wieder (Neustarts insgesamt: {container.restart_count})."
        db.add(
            SystemHealthEvent(
                kind="container_restart",
                subject=f"container:{container.service}",
                reason=OOM_EVENT_REASON if oom else "restarted",
                severity="critical" if oom else "warning",
                title=f"Container {container.service} wurde wegen Speichermangel beendet und neu gestartet" if oom else f"Container {container.service} wurde neu gestartet",
                message=message,
            )
        )
    db.commit()


def detect_oom_kills(db: Session, current: SystemHealthSnapshot) -> None:
    """Steigt der cgroup-Zähler ``oom_kill`` eines Containers gegenüber dem letzten Lauf, hat der
    Kernel dort einen Prozess wegen Speichermangel beendet - auch wenn der Container weiterlief.
    Der erste Lauf (und jeder neue Container) merkt sich nur den Startwert. Ohne cgroup-Mount
    bzw. mit cgroup v1 passiert nichts (siehe app/core/cgroup_oom.py)."""
    if not cgroup_oom.available():
        return
    counts = {
        container.container_id: count
        for container in current.containers
        if (count := cgroup_oom.oom_kill_count(container.container_id)) is not None
    }
    client = get_redis_sync()
    raw = client.get(OOM_COUNTS_REDIS_KEY)
    client.set(OOM_COUNTS_REDIS_KEY, json.dumps(counts))
    if raw is None:
        return
    previous = json.loads(raw)
    for container in current.containers:
        before, now_count = previous.get(container.container_id), counts.get(container.container_id)
        if before is None or now_count is None or now_count <= before:
            continue
        kills = now_count - before
        db.add(
            SystemHealthEvent(
                kind="container_restart",
                subject=f"container:{container.service}",
                reason=OOM_PROCESS_EVENT_REASON,
                severity="critical",
                title=f"Im Container {container.service} wurde ein Prozess wegen Speichermangel beendet",
                message=f"{container.name}: der Kernel hat {kills} Prozess(e) im Speicher-Limit beendet (Zähler oom_kill: {now_count}). Der Container lief weiter.",
            )
        )
    db.commit()


def run_collection(db: Session) -> SystemHealthSnapshot:
    previous = load_snapshot()
    snapshot = collect_snapshot(db)
    try:
        detect_container_restarts(db, previous, snapshot)
    except Exception as exc:
        db.rollback()
        record_system_error(db, exc=exc)
    try:
        detect_oom_kills(db, snapshot)
    except Exception as exc:
        db.rollback()
        record_system_error(db, exc=exc)
    try:
        store_snapshot(snapshot)
    except Exception:
        # Redis weg: der Tick muss trotzdem weiter zur Auswertung, sonst würde ausgerechnet der
        # Redis-Ausfall (Prüfung "redis" = critical) nie gemeldet. Die Seite zeigt dann "veraltet".
        _logger.warning("Systemstatus-Snapshot konnte nicht in Redis gespeichert werden", exc_info=True)
    return snapshot
