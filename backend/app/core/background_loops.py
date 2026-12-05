"""One shared skeleton for every periodic background maintenance loop main.py's lifespan
starts, plus a single ledger of their Postgres advisory-lock ids.

Before this module, each loop hand-rolled the same
while True: with SessionLocal(): pg_try_advisory_lock/finally pg_advisory_unlock/sleep
block with its own copy-pasted lock id literal. That copy-pasting caused a real incident
(2026-09-10): cycle_snapshot_loop's block was copied from protocol_image_rescan_loop and the
lock id was never changed, so the two loops silently shared one lock and starved each other
every tick instead of both running. Collecting every id in BACKGROUND_LOCK_IDS with a
uniqueness assertion below turns that class of bug into an import-time failure instead of a
silent production incident."""

from __future__ import annotations

import asyncio
import logging
import random
from collections.abc import Callable
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.db import SessionLocal, engine
from app.core.error_log import record_system_error
from app.core import job_triggers
from app.core import rls_unscoped_monitor
from app.core.job_runs import format_job_error, record_job_run
from app.core.tenant_scope import bind_system_scope

_logger = logging.getLogger(__name__)

_MAX_START_JITTER_SECONDS = 10.0
# Wartezeit bis zum nächsten Versuch, wenn ein Tick wegen voller Wartung ausfiel.
_MAINTENANCE_RETRY_SECONDS = 60.0
_PAUSED_BY_MAINTENANCE = object()

BACKGROUND_LOCK_IDS: dict[str, int] = {
    "domain_health_check": 202600003,
    "abgabebox_rescan": 202600005,
    # Replaces the three formerly-separate word_import/gallery_upload/protocol_image rescan
    # loops (old ids 202600006/202600008/202600010) - they now share one consolidated sweep,
    # see FileService.rescan_pending_internal_files.
    "upload_pipeline_rescan": 202600006,
    "export_cleanup": 202600007,
    "log_cleanup": 202600009,
    "cycle_snapshot": 202600011,
    # Added for the photo-culling feature (2026-09-17 audit fix) - these three were
    # referenced by main.py's photo_analysis_auto_queue_loop/photo_quality_backfill_loop/
    # photo_album_sync_loop from the moment they were written, but never actually added
    # here, so all three raised KeyError on their very first tick and the entire
    # auto-photo-album feature silently never ran since the 1.1 merge. Any new loop's id
    # MUST be added here the same commit it's referenced in main.py - nothing else checks
    # that the two stay in sync.
    "photo_analysis_auto_queue": 202600012,
    "photo_quality_backfill": 202600013,
    "photo_album_sync": 202600014,
    "gallery_upload_ingest": 202600015,
    "system_monitor": 202600017,
    "task_package_rollover": 202600018,
    "maintenance_supervisor": 202600019,
    "storage_journal_cleanup": 202600020,
    # 202600026 statt 202600023: diese ID hält storage_migration_service.create_migration als
    # Transaktions-Lock (gegenseitiges Blockieren bzw. übersprungene Ticks).
    "document_sync": 202600026,
    "storage_purge": 202600025,
    "tenant_data_export": 202600027,
    "retention_proposals": 202600028,
    "thumbnail_backfill": 202600029,
    "photo_similarity_refresh": 202600030,
    "submission_todo_sync": 202600031,
    # Benachrichtigungen (Migration 0170, app/notifications)
    "notification_dispatch": 202600032,
    "todo_reminders": 202600033,
    # Papierkorb für Dateien (Migration 0199, services/file_trash_service.py)
    "file_trash_purge": 202600034,
    # Korrigiertes Aufnahmedatum in die Datei schreiben (Migration 0203, services/capture_date_file_sync.py)
    "capture_date_file_sync": 202600035,
    # Anmeldeschutz: Aufbewahrung auth_event, Sessions, Geräte, Zähler ohne TTL (Migration 0206)
    "auth_security_maintenance": 202600036,
    # Anmeldung nach richtigem Passwort am zweiten Faktor abgebrochen (1.10, app/auth_security/mfa_incomplete.py).
    # 202600495: Nummernbereich des Pakets (Migrationen 0495-0499)
    "auth_mfa_abandoned": 202600495,
    # Admin-Redesign Phase D: täglicher Kennzahlen-Rollup (Migration 0208_platform_metrics).
    "metrics_rollup": 202600037,
    # Länder-Geolocation: DB-IP-Datenbank laden/aktualisieren (app/core/geoip.py, Migration 0215).
    # 202600045 statt der nächsten freien ID: 038-044 bleiben für parallel entwickelte Jobs frei.
    "geoip_update": 202600045,
    # Datei-Import (Migration 0230_cloud_import, services/cloud_import/worker.py). 046-049 bleiben
    # für parallel entwickelte Jobs frei.
    "cloud_import": 202600050,
    # Leak-Prüfung bestehender Passwörter (1.5.2, Migration 0219, app/auth_security/breach.py).
    # 202600070: 038-069 sind teils von parallel entwickelten Jobs (1.6) belegt.
    "password_breach_recheck": 202600070,
    # Aufbewahrung der Vorfälle des Anmeldeschutzes (1.6, Migration 0282, app/auth_security/incidents.py)
    "security_incident_retention": 202600071,
    # Aufbewahrung des Änderungsverlaufs der Protokolle (Collaboration 1.7, Migration 0284).
    # 202600080: 073-079 bleiben für parallel entwickelte 1.7-Jobs frei (072 belegt seit 1.6.2).
    "protocol_change_log_cleanup": 202600080,
    # Kamera-Kürzel für Altfotos (Migration 0253, services/camera_serial_backfill.py)
    "camera_serial_backfill": 202600051,
    # Foto-Standorte (Migration 0260_photo_places): Ortsdaten laden, Ortsnamen nachtragen.
    # 202600063 hält hocx_geo_import_apply als Xact-Lock (RESERVED_LOCK_IDS).
    "geo_places_update": 202600061,
    "photo_places_resolve": 202600062,
    # Verwaiste Dateien nach 7 Tagen löschen (1.6.2, services/orphaned_file_cleanup.py)
    "orphaned_file_cleanup": 202600072,
    # Externe Quellen (1.7, Migration 0300, services/connections/sync.py). 202600081, weil
    # protocol_change_log_cleanup (Collaboration 1.7) bereits 080 belegt; 073-079 bleiben frei.
    "connection_sync": 202600081,
    # Claude-Zugriff (1.8, Migration 0338, app/claude_access/cleanup.py). 202600090: 082-089 bleiben
    # für parallel entwickelte 1.8-Jobs frei (z. B. Videos).
    "claude_access_cleanup": 202600090,
    # Feiertage/Schulferien (1.9, Migration 0360_openholidays, services/connections/holidays/sync.py).
    # 202600360 nach der Migrationsnummer: 091-359 bleiben für parallel entwickelte Jobs frei.
    "holiday_sync": 202600360,
    # Verzeichnis der Datenschutzverletzungen (1.10, Migration 0431): Aufbewahrung 5 Jahre.
    # 202600431 nach der Migrationsnummer (wie holiday_sync).
    "privacy_breach_retention": 202600431,
    # Mitglieder aus hitobito (1.11, Migration 0520_hitobito_people, services/connections/hitobito/people.py).
    "hitobito_sync": 202600520,
    # Anlässe und Lager aus hitobito (1.12, Migration 0650_hitobito_events, services/connections/hitobito/events.py).
    "hitobito_events_sync": 202600650,
    # Tägliche Speichermessung je Mandant und Kategorie (1.11, Migration 0530,
    # services/storage_usage_history_service.py). 202600530 nach der Migrationsnummer.
    "storage_usage_sample": 202600530,
    # Benachrichtigungen in der App (1.11, Migration 0540): 90 Tage, gegenstandslose erledigen.
    # 202600540 nach der Migrationsnummer (wie holiday_sync).
    "inbox_maintenance": 202600540,
    # Ansichtsstufe der Galerie (1.12, services/photo_display_cache.py)
    "photo_display_cache_cleanup": 202600610,
    # hocX Nonprofit (1.13, Migration 0721, services/nonprofit_lifecycle_service.py): Nur-Lesen nach
    # Entzug, Erinnerung vor Ablauf, Ablaufmeldung. 202600721 nach der Migrationsnummer.
    "nonprofit_lifecycle": 202600721,
    # Haltefrist neuer Login-Adressen (1.13, Migration 0801): 202600801 nach der Migrationsnummer.
    "email_change_apply": 202600801,
    # Organisation löschen nach Frist (1.13, Migration 0810, services/tenant_deletion_service.py).
    # 202600810 nach der Migrationsnummer (wie holiday_sync).
    "tenant_deletion_purge": 202600810,
}

# Lock-IDs anderer Dienste auf derselben Datenbank - Advisory Locks gelten datenbankweit, nicht
# pro Dienst. abgabebox-backend/app/main.py::quarantine_cleanup_loop lief bis 2026-10-11 mit
# 202600007 und hat sich damit Ticks mit export_cleanup geteilt, weil diese Liste nur das Backend
# kannte. Hier eintragen, damit die Eindeutigkeitsprüfung unten auch dienstübergreifend greift.
EXTERNAL_LOCK_IDS: dict[str, int] = {
    "abgabebox_quarantine_cleanup": 202600016,  # abgabebox-backend: QUARANTINE_CLEANUP_LOCK_ID
}

# Einmalige Advisory-Locks (Startup-Seeds, Storage-Worker), damit auch sie in die
# Eindeutigkeitsprüfung eingehen.
RESERVED_LOCK_IDS: dict[str, int] = {
    "startup_seed_data": 202600004,
    "startup_local_storage_profile": 202600021,
    "storage_worker_claim": 202600022,
    "storage_migration_create": 202600023,  # storage_migration_service.create_migration
    # Backup-Worker: genau ein Schreiber auf Repository und Inhaltsindex (app/workers/backup_worker.py).
    "backup_worker_repository": 202600024,
    "geo_import_apply": 202600063,  # SQL-Funktion hocx_geo_import_apply (Migration 0260)
    "cashflow_sync": 202600040,  # services/cashflow_service.py::SYNC_LOCK_ID
    "live_pair_check_report": 202600670,  # services/live_pair_check.py::REPORT_LOCK_ID (media-worker, 1.12)
}

_ALL_LOCK_IDS = [*BACKGROUND_LOCK_IDS.values(), *EXTERNAL_LOCK_IDS.values(), *RESERVED_LOCK_IDS.values()]
assert len(_ALL_LOCK_IDS) == len(set(_ALL_LOCK_IDS)), "duplicate advisory lock id in BACKGROUND_LOCK_IDS/EXTERNAL_LOCK_IDS"


async def run_advisory_locked_loop(
    *,
    name: str,
    interval_seconds: float,
    task: Callable[[Session], object],
    should_run: Callable[[], bool] | None = None,
) -> None:
    """Runs task(db) forever, once per interval_seconds tick, at most once across every
    uvicorn worker (there's no single-instance process in this deployment) - a worker that
    doesn't win the Postgres advisory lock for a given tick just skips it rather than racing
    the worker that did.

    task(db) runs off the event loop via asyncio.to_thread, so a slow or blocking tick (a
    ClamAV scan, a large query, a PIL decode) never stalls this uvicorn worker's request
    handling for its whole duration (2026-09-17 audit fix - previously every tick ran
    in-line on the event loop). A tick that raises is caught, rolled back, and logged
    instead of silently killing the loop forever (also 2026-09-17) - task(db) used to be
    one uncaught exception away from that background job never running again for the
    lifetime of the process, with nothing but an asyncio "exception was never retrieved"
    warning to show for it.

    Guarded by a transaction-scoped Postgres advisory lock (pg_try_advisory_xact_lock) on
    a dedicated connection. A session-scoped pg_try_advisory_lock/pg_advisory_unlock pair
    is unsafe with connection pooling: when task(db) commits or rolls back, its underlying
    connection is returned to the pool, so a subsequent unlock attempt can execute on a
    different connection and silently fail, leaking the lock indefinitely on the pooled
    connection. Transaction scope releases the lock automatically when the dedicated
    connection's transaction ends.

    should_run, if given, is checked before even trying the lock - for a loop that must
    skip a tick entirely rather than acquire-then-no-op (e.g. a low-traffic-window/host-load
    gate that shouldn't fire just because it's due). Optional so callers with no such gate
    don't pay for the extra check.

    name ist der Schlüssel in BACKGROUND_LOCK_IDS und zugleich der Jobname in job_registry.py:
    jeder Tick, der den Lock gewinnt, landet mit Dauer und Ergebnis in system_job_status
    (/admin/jobs). Übersprungene Ticks (should_run False oder Lock bei einem anderen Worker)
    werden bewusst nicht gemeldet - sie sind kein Lauf."""
    # Lazy: job_registry importiert BACKGROUND_LOCK_IDS aus diesem Modul.
    from app.core.job_registry import JOBS_BY_NAME

    from app.services.maintenance_service import current_effective_state

    lock_id = BACKGROUND_LOCK_IDS[name]
    keep_history = JOBS_BY_NAME[name].keep_history
    runs_during_maintenance = JOBS_BY_NAME[name].runs_during_maintenance
    # Handaktion «Jetzt ausführen» (core/job_triggers.py): nur bei manual=True
    manual = JOBS_BY_NAME[name].manual
    # Startversatz: beim Hochfahren tickten sonst alle Loops im selben Moment, jeder mit
    # Lock-Verbindung + Session - bei 11 Loops 22 Verbindungen für einen Pool von 15. Die
    # Nachzügler warteten bis zum 30-s-Pool-Timeout (2026-10-11 im Dev-Stack gemessen: fast
    # alle ersten Ticks ~30 s, system_monitor bekam gar keine Verbindung).
    await asyncio.sleep(random.uniform(0, min(_MAX_START_JITTER_SECONDS, interval_seconds)))
    def run_tick(triggered: bool = False) -> tuple[str, datetime, datetime, str | None] | object | None:
        """Ein kompletter Tick inklusive Lock-Verbindung - läuft per asyncio.to_thread
        (Audit MAIN-BE-018): Checkout und Lock-Abfrage liefen vorher synchron auf dem
        Event-Loop und blockierten bei erschöpftem Pool den ganzen Worker bis zum
        Pool-Timeout."""
        # RLS-Monitor (M15): Treffer dieses Ticks tragen den Jobnamen. to_thread läuft in einer
        # Kopie des Kontexts, der Wert gilt also nur für diesen Tick.
        rls_unscoped_monitor.current_job.set(name)
        # Während voller Wartung pausieren alle nicht ausgenommenen Loops (Tick ohne Meldung,
        # wie ein übersprungener Tick - die Job-Übersicht zeigt die Wartung separat).
        if not runs_during_maintenance and current_effective_state().full_active:
            return _PAUSED_BY_MAINTENANCE
        if should_run is not None and not should_run():
            return None
        with engine.begin() as lock_conn:
            # Die Lock-Verbindung ist während des Ticks untätig in ihrer Transaktion. Ohne das
            # beendete PostgreSQL sie nach idle_in_transaction_session_timeout der Rolle (30 min,
            # Migration 0135) - der Lock wäre frei und der Job liefe auf dem anderen Worker ein
            # zweites Mal (Concurrency-Audit CONC-006, nachgemessen).
            lock_conn.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))
            acquired = lock_conn.execute(
                text("SELECT pg_try_advisory_xact_lock(:lock_id)"),
                {"lock_id": lock_id},
            ).scalar()
            if not acquired:
                return None
            with SessionLocal() as db:
                # Systemkontext (M8, A-04): jeder Tick ist ausdrücklich ein Systempfad mit Jobnamen.
                # Ein Job, der je Mandant arbeitet, bindet seinen Abschnitt mit tenant_scope(db, …).
                bind_system_scope(db, f"job:{name}")
                if manual:
                    # Von Hand angestossen: nur wer die Anforderung abholt, läuft zusätzlich (ein
                    # anderer Prozess war schneller -> kein Doppellauf). Im Takt wird eine offene
                    # Anforderung mit erledigt.
                    claimed = job_triggers.claim(db, name)
                    if triggered and not claimed:
                        return None
                started_at = datetime.now(timezone.utc)
                try:
                    task(db)
                except Exception as exc:
                    db.rollback()
                    result = ("failure", started_at, datetime.now(timezone.utc), format_job_error(exc))
                    # source defaults to "backend" - system_error_log.source has a
                    # CHECK constraint allowing only "backend"/"abgabebox-backend"
                    # (see SystemErrorLog in app/models/entities.py); "background_loop"
                    # violated it, so every write here silently failed inside
                    # record_system_error's own try/except and never reached the
                    # admin panel (found while auditing why central error logging
                    # "didn't always work").
                    record_system_error(db, exc=exc)
                    return result
                return ("success", started_at, datetime.now(timezone.utc), None)

    triggered = False
    while True:
        outcome: tuple[str, datetime, datetime, str | None] | object | None = None
        try:
            outcome = await asyncio.to_thread(run_tick, triggered)
        except Exception as exc:
            # Fehler ausserhalb von task(db) - Lock-Verbindung nicht zu bekommen (Pool erschöpft,
            # DB weg), should_run() wirft, ... Ohne dieses except beendete so ein Fehler den
            # Loop für immer, und zwar lautlos: lifespan() hält die Task-Referenz, also meldet
            # asyncio nicht einmal "exception was never retrieved" (2026-10-11: system_monitor
            # lief im Dev-Stack nach einem Neustart nie). Jetzt zählt das als fehlgeschlagener Tick.
            _logger.exception("Background-Loop %s: Tick ausserhalb der Aufgabe fehlgeschlagen", name)
            now = datetime.now(timezone.utc)
            outcome = ("failure", now, now, format_job_error(exc))
            try:
                with SessionLocal() as error_db:
                    bind_system_scope(error_db, f"job:{name}")
                    record_system_error(error_db, exc=exc)
            except Exception:
                _logger.exception("Background-Loop %s: Fehler konnte nicht protokolliert werden", name)
        # Erst melden, nachdem Lock-Verbindung und Session zurück im Pool sind: ein Tick hält
        # sonst drei Verbindungen gleichzeitig, und wenn beim Start alle Loops zugleich ticken,
        # warten sie gegenseitig auf den erschöpften Pool (QueuePool-Timeout, 2026-10-11 im
        # Dev-Stack beobachtet).
        if outcome is _PAUSED_BY_MAINTENANCE:
            # Wartung (z. B. das Update-Fenster von deploy.sh) ist kein verbrauchter Tick: sonst
            # liefe ein Tagesjob nach jedem Update erst 24 h später, und ein mit dem Update neu
            # eingeführter Job stünde einen Tag lang als «nie gelaufen» im Systemstatus
            # (2026-11-28 in Produktion: security_incident_retention, geo_places_update).
            await asyncio.sleep(min(interval_seconds, _MAINTENANCE_RETRY_SECONDS))
            continue
        if outcome is not None:
            status, started_at, finished_at, error = outcome
            await asyncio.to_thread(
                record_job_run,
                name,
                status=status,
                started_at=started_at,
                finished_at=finished_at,
                error=error,
                keep_history=keep_history,
            )
        if triggered and outcome is None:
            # Geweckt, aber nicht gelaufen (anderer Prozess hält den Lock/hat abgeholt): nicht im Sekundentakt erneut wecken
            await job_triggers.backoff_after_unclaimed(interval_seconds)
        triggered = await job_triggers.wait_for_next_tick(name, interval_seconds, manual=manual)
