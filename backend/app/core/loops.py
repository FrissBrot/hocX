"""Alle periodischen Hintergrund-Loops (vorher in main.py) und ihre Zuordnung zu Prozessen.

Concurrency-Audit Paket 10: schwere Loops (Galerie-Ingest, Qualitäts-Backfill, Vereinsexport,
Virenscan-Rescans, Thumbnail-Backfill, Album-Sync, Aufräumjobs, PDF-Export-Aufträge) laufen im eigenen Container
job-worker (app/workers/job_worker.py) statt in den uvicorn-Workern - dort konkurrierten sie mit
den Requests um CPU, RAM, Threadpool und DB-Pool aller Mandanten. Leichte Steuer- und
Überwachungsloops bleiben im Backend. Welcher Prozess welchen Loop startet, steht in
BACKEND_LOOPS / JOB_WORKER_LOOPS; job_registry.py ordnet die Jobs demselben Dienst zu.

Jeder Loop läuft über run_advisory_locked_loop (Singleton über alle Prozesse per Advisory Lock),
deshalb ist ein vorübergehendes Doppelstarten (z. B. HOCX_HEAVY_JOBS_IN_BACKEND im Dev) harmlos.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Coroutine
from datetime import datetime, timezone
from typing import Any

from app.core.background_loops import run_advisory_locked_loop
from app.core.config import settings
from app.services import document_sync_service, domain_health_check_service, erasure_journal, retention_service, upload_job_service
from app.services import maintenance_service, metrics_rollup_service, photo_album_service, storage_migration_service, storage_usage_history_service, system_alert_service
from app.services.admin_error_log_service import AdminErrorLogService
from app.services.admin_job_status_service import AdminJobStatusService
from app.services.audit_service import AuditService
from app.services.file_service import FileService
from app.services.submission_service import SubmissionService
from app.services.table_snapshot_service import TableSnapshotService, run_due_cycle_snapshots
from app.services.task_package_service import run_due_task_packages


async def domain_health_check_loop() -> None:
    """Re-checks active custom domains on an interval. Runs in every uvicorn worker (there's no
    single-instance process in this deployment), so each tick is guarded by a Postgres advisory
    lock - only the worker that acquires it does the check, the other(s) skip that tick."""
    await run_advisory_locked_loop(
        name="domain_health_check",
        interval_seconds=settings.domain_health_check_interval_minutes * 60,
        task=domain_health_check_service.run_health_check,
    )


async def abgabebox_rescan_loop() -> None:
    """Periodic sweep for submission_upload files stuck in scan_status='pending' (ClamAV was
    unreachable at upload time - see abgabebox-backend/app/scanner.py's fail-open comment).
    Same every-worker-but-advisory-locked pattern as domain_health_check_loop above. Stays
    separate from upload_pipeline_rescan_loop below - unlike the three internal upload paths,
    abgabebox files that are still pending sit in a quarantine directory the restricted
    abgabebox DB role can't itself move them out of, so this needs SubmissionService's own
    move-from-quarantine logic, not FileService's."""
    await run_advisory_locked_loop(
        name="abgabebox_rescan",
        interval_seconds=settings.abgabebox_rescan_interval_minutes * 60,
        task=SubmissionService().rescan_all_pending,
    )


async def upload_pipeline_rescan_loop() -> None:
    """Periodic sweep for the internal upload paths' (protocol image, gallery upload,
    finance receipt) StoredFile rows stuck in scan_status='pending' (ClamAV was unreachable at
    upload time). One consolidated loop instead of three near-identical ones - see
    FileService.rescan_pending_internal_files and the upload-pipeline unification plan."""
    await run_advisory_locked_loop(
        name="upload_pipeline_rescan",
        interval_seconds=settings.upload_pipeline_rescan_interval_minutes * 60,
        task=FileService().rescan_pending_internal_files,
    )


async def export_cleanup_loop() -> None:
    """Periodic retention sweep for old generated export files under EXPORT_ROOT/generated
    (see app/documents/service.py's cleanup_old_generated_exports). Unlike the rescan loops above
    this isn't a stuck/pending-state repair, just age-based deletion - every export run
    writes a brand-new uuid-suffixed file and never reuses an old one, so without this the
    directory grows unbounded on repeated re-exports. Same every-worker-but-advisory-locked
    pattern as the loops above."""
    from app.documents.service import cleanup_old_generated_exports

    await run_advisory_locked_loop(
        name="export_cleanup",
        interval_seconds=settings.export_cleanup_interval_minutes * 60,
        task=cleanup_old_generated_exports,
    )


async def log_cleanup_loop() -> None:
    """Periodic retention sweep for audit_log/system_error_log (audit finding, 2026-08-26:
    neither table had any cleanup, both grew unbounded forever - unlike the export cleanup
    loop above, which already existed). Same every-worker-but-advisory-locked pattern."""
    audit_service = AuditService()
    error_log_service = AdminErrorLogService()
    job_status_service = AdminJobStatusService()

    def _cleanup(db) -> None:
        audit_service.cleanup_old_entries(db, retention_days=settings.audit_log_retention_days)
        error_log_service.cleanup_old_entries(db, retention_days=settings.error_log_retention_days)
        job_status_service.cleanup_old_runs(db, retention_days=settings.job_run_retention_days)
        system_alert_service.cleanup_old_events(db, retention_days=settings.health_event_retention_days)
        # Upload-Verlauf: vom Browser verlassene Vorgänge (> 24 h offen) abschliessen
        upload_job_service.close_stale(db)
        retention_service.cleanup(db)
        erasure_journal.purge(db, retention_days=erasure_journal.retention_days(db))
        metrics_rollup_service.cleanup_samples(db)
        # Notizen zu Abmeldegründen 90 Tage nach dem Termin löschen (1.16, Q7; Kategorie bleibt)
        from app.services import event_attendance_service
        from app.services.event_service import swiss_today

        event_attendance_service.purge_expired_notes(db, today=swiss_today())
        db.commit()

    await run_advisory_locked_loop(
        name="log_cleanup",
        interval_seconds=settings.log_cleanup_interval_minutes * 60,
        task=_cleanup,
    )


async def cycle_snapshot_loop() -> None:
    """Daily check (see settings.cycle_snapshot_check_interval_minutes): for every
    CycleConfig, creates a table_snapshot for the most recently completed cycle if one
    doesn't exist yet (see table_snapshot_service.run_due_cycle_snapshots for the
    idempotent/self-healing boundary-crossing logic). Same every-worker-but-advisory-
    locked pattern as the loops above - lock id comes from the shared BACKGROUND_LOCK_IDS
    ledger (see app.core.background_loops), which is exactly what a 2026-09-10 incident
    (this loop's lock id copy-pasted from protocol_image_rescan_loop, never changed,
    silently starving one of the two loops every tick) argued for."""
    snapshot_service = TableSnapshotService()
    await run_advisory_locked_loop(
        name="cycle_snapshot",
        interval_seconds=settings.cycle_snapshot_check_interval_minutes * 60,
        task=lambda db: run_due_cycle_snapshots(db, snapshot_service),
    )


async def task_package_rollover_loop() -> None:
    """Täglich: legt für jedes aktive Aufgabenpaket die Aufgaben des laufenden Zyklus an
    (beim Zykluswechsel also die des neuen Zyklus) und ergänzt neue Wiederholungen, z. B.
    neu erfasste Termine. Idempotent - siehe task_package_service.run_due_task_packages."""
    await run_advisory_locked_loop(
        name="task_package_rollover",
        interval_seconds=settings.task_package_rollover_interval_minutes * 60,
        task=lambda db: run_due_task_packages(db),
    )


async def submission_todo_sync_loop() -> None:
    """Alle Abgabe-Pendenzen abgleichen (Person, Frist, erledigt bei eingereichten Dateien,
    weggefallene Elemente). Idempotent - siehe SubmissionService.sync_all_todos."""
    from app.services.submission_service import SubmissionService

    service = SubmissionService()
    await run_advisory_locked_loop(
        name="submission_todo_sync",
        interval_seconds=settings.submission_todo_sync_interval_minutes * 60,
        task=service.sync_all_todos,
    )


def _photo_analysis_auto_queue_window_is_open() -> bool:
    hour = datetime.now(timezone.utc).hour
    start, end = settings.photo_analysis_auto_queue_start_hour, settings.photo_analysis_auto_queue_end_hour
    if start <= end:
        return start <= hour < end
    return hour >= start or hour < end  # window wraps past midnight, e.g. 22..5


def _host_load_is_low() -> bool:
    try:
        load_1min, _, _ = os.getloadavg()
    except OSError:
        # Not available on this platform (e.g. Windows) - don't block automatic queuing on
        # a check that can't run; the request-path/worker resource limits are the actual
        # backstop against overload either way.
        return True
    cpu_count = os.cpu_count() or 1
    return load_1min <= cpu_count * settings.photo_analysis_auto_queue_max_load_factor


async def photo_analysis_auto_queue_loop() -> None:
    """Automatically queues Phase 3 (face-quality) analysis for images nobody has manually
    requested it for yet (see FileService.create_pending_analysis_jobs), but only during a
    configured low-traffic UTC hour window and only when the host doesn't already look
    busy - this work competes with live request traffic and the dedicated worker container
    for the same constrained host (see photo-analysis-worker/README.md), so it must never
    fire just because it's due. Routes through run_advisory_locked_loop's should_run gate
    (2026-09-17 audit fix) instead of hand-rolling its own lock/sleep loop - previously this
    was the one loop that reimplemented that skeleton itself, which is exactly how it ended
    up missing the to_thread offload and exception isolation every other loop has."""
    file_service = FileService()
    await run_advisory_locked_loop(
        name="photo_analysis_auto_queue",
        interval_seconds=settings.photo_analysis_auto_queue_interval_minutes * 60,
        task=file_service.create_pending_analysis_jobs,
        should_run=lambda: _photo_analysis_auto_queue_window_is_open() and _host_load_is_low(),
    )


async def photo_quality_backfill_loop() -> None:
    """Fills in sharpness_score/exposure_score for images the abgabebox submission-upload
    path never computes them for (see FileService.backfill_missing_quality_scores) - cheap
    enough per image that this runs continuously, not just in an off-peak window like
    photo_analysis_auto_queue_loop. Same every-worker-but-advisory-locked pattern."""
    file_service = FileService()
    await run_advisory_locked_loop(
        name="photo_quality_backfill",
        interval_seconds=settings.photo_quality_backfill_interval_minutes * 60,
        # inkl. Übertragung fehlgeschlagener Analyseaufträge ins Fehlerprotokoll (BG-01)
        task=file_service.photo_quality_tick,
    )


def _photo_album_sync_tick(db, file_service: FileService) -> None:
    """Zuerst das Anzeigedatum der Abgabe-Bilder (1.19 B++, submission_display_date_service), dann die
    Album-Synchronisation. Ein Fehler im ersten Schritt landet im Fehlerprotokoll und hält die Alben
    nicht auf."""
    from app.core.error_log import record_system_error
    from app.services import submission_display_date_service

    try:
        submission_display_date_service.apply_pending(db)
    except Exception as exc:  # noqa: BLE001 - erfasst, Album-Sync läuft trotzdem
        db.rollback()
        record_system_error(db, exc=exc)
    photo_album_service.sync_submission_uploads(db, file_service)


async def photo_album_sync_loop() -> None:
    """Folds newly-submitted (and newly removed) abgabebox submission files into their
    Zyklus/Abgabe/Abgabe-Element albums - see photo_album_service.sync_submission_uploads
    for why this can't happen inline in that public upload request. Same every-worker-but-
    advisory-locked pattern as the loops above."""
    file_service = FileService()
    await run_advisory_locked_loop(
        name="photo_album_sync",
        interval_seconds=settings.photo_album_sync_interval_minutes * 60,
        task=lambda db: _photo_album_sync_tick(db, file_service),
    )


async def photo_similarity_refresh_loop() -> None:
    """Berechnet die Gruppen der Tabs "Duplikate"/"Ähnliche" im Hintergrund (FileService.
    refresh_similarity_results) - die Route liest nur noch das Ergebnis. Liest Originale und
    vergleicht Pixel, darum im job-worker."""
    file_service = FileService()
    await run_advisory_locked_loop(
        name="photo_similarity_refresh",
        interval_seconds=settings.photo_similarity_refresh_interval_minutes * 60,
        task=file_service.refresh_similarity_results,
    )


async def thumbnail_backfill_loop() -> None:
    """Vorschaubilder für Bilder ohne eigene Vorschau nachziehen, vor allem Abgabebox-Uploads
    (FileService.backfill_missing_thumbnails, CONC-014) - sonst erzeugt die erste Galerie-
    Ansicht sie alle gleichzeitig auf Abruf im Backend."""
    file_service = FileService()
    await run_advisory_locked_loop(
        name="thumbnail_backfill",
        interval_seconds=settings.thumbnail_backfill_interval_minutes * 60,
        task=file_service.backfill_missing_thumbnails,
    )


async def camera_serial_backfill_loop() -> None:
    """Kamera-Kürzel (HMAC der Seriennummer je Mandant) für Fotos von vor 1.6 nachtragen -
    mandantenweise in Chargen, wiederaufnehmbar (services/camera_serial_backfill.py)."""
    from app.services import camera_serial_backfill

    await run_advisory_locked_loop(
        name="camera_serial_backfill",
        interval_seconds=settings.camera_serial_backfill_interval_minutes * 60,
        task=camera_serial_backfill.run_tick,
    )


async def gallery_upload_ingest_loop() -> None:
    """Processes queued gallery_upload_job rows (see FileService.process_pending_gallery_upload_jobs) -
    scanning/thumbnailing/StoredFile-creation for the "Bilder hochladen" window, deferred
    here so a multi-GB ZIP upload request only has to stream bytes to disk and return, not
    hold the whole batch in memory. Unlike photo_analysis_auto_queue_loop, this is a direct
    result of a user action (not ambient background work) and runs continuously with a
    short interval, same as photo_quality_backfill_loop, so a freshly queued upload starts
    within a few seconds rather than waiting for an off-peak window."""
    file_service = FileService()
    await run_advisory_locked_loop(
        name="gallery_upload_ingest",
        interval_seconds=5,
        task=file_service.process_pending_gallery_upload_jobs,
    )


async def cloud_import_loop() -> None:
    """Datei-Import (ZIP/Takeout, Ordner-Upload): Regel-Ergebnisse durch die Upload-Pipeline,
    siehe services/cloud_import/worker.py."""
    from app.services.cloud_import import worker as cloud_import_worker

    await run_advisory_locked_loop(name="cloud_import", interval_seconds=5, task=cloud_import_worker.process_pending)


async def connection_sync_loop() -> None:
    """Externe Quellen mit gespeichertem Passwort im gewählten Intervall abgleichen (eCamp3),
    siehe services/connections/sync.py::process_due."""
    from app.services.connections import sync as connection_sync

    await run_advisory_locked_loop(name="connection_sync", interval_seconds=5 * 60, task=connection_sync.process_due)


async def holiday_sync_loop() -> None:
    """Feiertage und Schulferien (OpenHolidays) wöchentlich je Verbindung abgleichen,
    siehe services/connections/holidays/sync.py::process_due."""
    from app.services.connections.holidays import sync as holiday_sync

    await run_advisory_locked_loop(name="holiday_sync", interval_seconds=60 * 60, task=holiday_sync.process_due)


async def hitobito_sync_loop() -> None:
    """Mitglieder aus hitobito (MiData, Jubla, Cevi) je Verbindung abgleichen (Standard täglich),
    siehe services/connections/hitobito/people.py::process_due."""
    from app.services.connections.hitobito import people as hitobito_people

    await run_advisory_locked_loop(name="hitobito_sync", interval_seconds=15 * 60, task=hitobito_people.process_due)


async def hitobito_events_sync_loop() -> None:
    """Anlässe und Lager aus hitobito je Verbindung abrufen (Takt der Verbindung),
    siehe services/connections/hitobito/events.py::process_due."""
    from app.services.connections.hitobito import events as hitobito_events

    await run_advisory_locked_loop(name="hitobito_events_sync", interval_seconds=15 * 60, task=hitobito_events.process_due)


async def tenant_data_export_loop() -> None:
    """Baut bestellte Vereinsexporte und löscht abgelaufene (services/data_export/tenant.py)."""
    from app.services.data_export import tenant as tenant_data_export_service

    await run_advisory_locked_loop(
        name="tenant_data_export",
        interval_seconds=60,
        task=tenant_data_export_service.process_pending,
    )


async def finance_archive_export_loop() -> None:
    """Baut bestellte Finanzarchive vor der Organisations-Löschung und löscht abgelaufene
    (services/data_export/finance_archive.py, 1.18 Paket 7)."""
    from app.services.data_export import finance_archive

    await run_advisory_locked_loop(
        name="finance_archive_export",
        interval_seconds=60,
        task=finance_archive.process_pending,
    )


async def notification_dispatch_loop() -> None:
    """Versendet fällige Benachrichtigungen gebündelt per E-Mail (app/notifications/dispatch.py)."""
    from app.notifications import dispatch

    await run_advisory_locked_loop(name="notification_dispatch", interval_seconds=60, task=dispatch.run)


async def domain_event_dispatch_loop() -> None:
    """Verarbeitet die Ereignis-Outbox (1.20 K12, app/events/dispatch.py): Lease, Fencing, Wiederholung, Aufräumen."""
    from app.events import dispatch as event_dispatch
    from app.services import approval_kinds  # noqa: F401 - Arten für die Empfänger (deciders)

    await run_advisory_locked_loop(name="domain_event_dispatch", interval_seconds=30, task=event_dispatch.run)


async def approval_reminders_loop() -> None:
    """Erinnert an Anfragen mit Entscheid, die seit 7 Tagen warten, danach wöchentlich (1.20 K12, notifications/approvals.py)."""
    from app.notifications import approvals
    from app.services import approval_kinds  # noqa: F401 - Arten für deciders()

    await run_advisory_locked_loop(name="approval_reminders", interval_seconds=60 * 60, task=approvals.scan_reminders)


async def finance_invoice_dispatch_loop() -> None:
    """Versendet ausstehende QR-Rechnungen per E-Mail mit PDF-Anhang (app/notifications/invoice_dispatch.py)."""
    from app.notifications import invoice_dispatch

    await run_advisory_locked_loop(name="finance_invoice_dispatch", interval_seconds=60, task=invoice_dispatch.run)


async def finance_dues_issue_loop() -> None:
    """Stellt Beitragsläufe im Status 'issuing' aus: je Lauf unter Advisory-Lock in 50er-Portionen,
    idempotent je Zeile; Abbruch/Fortsetzen ohne Doppelrechnung (services/dues_service.py)."""
    from app.services import dues_service

    await run_advisory_locked_loop(name="finance_dues_issue", interval_seconds=15, task=dues_service.run_issue_job)


async def todo_reminders_loop() -> None:
    """Legt einmal täglich ab 07:00 die Erinnerungen «fällig in 3 Tagen» und «überfällig» an."""
    from app.notifications import todos as todo_notifications

    await run_advisory_locked_loop(name="todo_reminders", interval_seconds=30 * 60, task=todo_notifications.scan_reminders)


async def event_reminders_loop() -> None:
    """Erinnerungen an Sitzungen/Termine (1.19 D2): tickt alle 30 min, legt ab 07:00 Ortszeit für
    Termine in N Tagen an (idempotent, notifications/event_reminders.py)."""
    from app.notifications import event_reminders

    await run_advisory_locked_loop(name="event_reminders", interval_seconds=30 * 60, task=event_reminders.scan)


async def finance_reminders_loop() -> None:
    """Legt täglich ab 06:00 für überfällige Rechnungen je Stufe eine Zahlungserinnerung an; im
    Auto-Modus sofort über finance_invoice_dispatch versandfertig (services/invoice_reminder_service.py)."""
    from app.services import invoice_reminder_service

    await run_advisory_locked_loop(name="finance_reminders", interval_seconds=30 * 60, task=invoice_reminder_service.scan)


async def file_trash_purge_loop() -> None:
    """Papierkorb: Dateien nach Ablauf der Frist (TRASH_RETENTION) endgültig löschen
    (services/file_trash_service.py). Fehler einzelner Dateien landen im Fehlerprotokoll."""
    from app.services import file_trash_service

    await run_advisory_locked_loop(name="file_trash_purge", interval_seconds=60 * 60, task=file_trash_service.purge_expired)


async def photo_display_cache_cleanup_loop() -> None:
    """Ansichtsstufe der Galerie (1.12): Cache auf PHOTO_DISPLAY_CACHE_MAX_MB begrenzen (LRU) und
    Einträge gelöschter bzw. ersetzter Dateien entfernen (services/photo_display_cache.py)."""
    from app.services import photo_display_cache

    await run_advisory_locked_loop(name="photo_display_cache_cleanup", interval_seconds=30 * 60, task=photo_display_cache.cleanup)


async def orphaned_file_cleanup_loop() -> None:
    """Verwaiste Dateien (auf die nichts mehr zeigt) nach 7 Tagen endgültig löschen, frühestens
    24 Stunden nach der ersten Feststellung (services/orphaned_file_cleanup.py). Fehler einzelner Dateien landen im Fehlerprotokoll."""
    from app.services import orphaned_file_cleanup

    await run_advisory_locked_loop(name="orphaned_file_cleanup", interval_seconds=24 * 60 * 60, task=orphaned_file_cleanup.cleanup)


async def capture_date_file_sync_loop() -> None:
    """Korrigiertes Aufnahmedatum in die Bilddateien schreiben bzw. das Original zurückschreiben
    (services/capture_date_file_sync.py, Migration 0203). Die Anzeige gilt schon vorher."""
    from app.services import capture_date_file_sync

    await run_advisory_locked_loop(name="capture_date_file_sync", interval_seconds=60, task=capture_date_file_sync.process_pending)


async def retention_proposals_loop() -> None:
    """Aufbewahrungsfristen der Vereine: Vorschläge anlegen, bei auto_apply umsetzen
    (services/tenant_retention_service.py)."""
    from app.services import tenant_retention_service

    await run_advisory_locked_loop(
        name="retention_proposals",
        interval_seconds=24 * 60 * 60,
        task=tenant_retention_service.run_job,
    )


async def system_monitor_loop() -> None:
    """Systemstatus sammeln (Container, Dienste) und bei Statuswechseln per ntfy benachrichtigen -
    siehe system_health_service/system_alert_service. Same every-worker-but-advisory-locked
    pattern as the loops above."""
    await run_advisory_locked_loop(
        name="system_monitor",
        interval_seconds=settings.system_monitor_interval_seconds,
        task=system_alert_service.run_monitor_tick,
    )


async def maintenance_supervisor_loop() -> None:
    """Wartungsfenster steuern (geplante Starts, Überschreitungen, Neuschätzung) - läuft auch
    während voller Wartung, siehe job_registry.runs_during_maintenance."""
    await run_advisory_locked_loop(
        name="maintenance_supervisor",
        interval_seconds=settings.maintenance_supervisor_interval_seconds,
        task=maintenance_service.supervise,
    )


async def storage_journal_cleanup_loop() -> None:
    """Alte Einträge des Speicher-Änderungsjournals entfernen (nie solche, die eine offene
    Migration noch nachziehen muss)."""
    await run_advisory_locked_loop(
        name="storage_journal_cleanup",
        interval_seconds=24 * 60 * 60,
        task=storage_migration_service.cleanup_journal,
    )


async def document_sync_loop() -> None:
    """Dokumente für Abgabebox-Uploads und den Bestand anlegen, verwaiste Dokumentdateien
    entfernen (app/services/document_sync_service.py). Die eigentliche Verarbeitung macht der
    document-worker."""
    await run_advisory_locked_loop(
        name="document_sync",
        interval_seconds=settings.document_sync_interval_minutes * 60,
        task=document_sync_service.run_tick,
    )


async def storage_purge_loop() -> None:
    """Gelöschte Objekte nach dem Commit physisch entfernen (Tombstones, S3-008)."""
    await run_advisory_locked_loop(
        name="storage_purge",
        interval_seconds=60,
        task=storage_migration_service.purge_deleted_objects,
    )


async def email_change_apply_loop() -> None:
    """Bestätigte Login-Adressen von Konten ohne zweiten Faktor nach der Haltefrist wirksam machen
    (1.13, Bedrohungsmodell TM-03, notifications/account.py::apply_held_email_changes)."""
    from app.notifications import account

    await run_advisory_locked_loop(name="email_change_apply", interval_seconds=5 * 60, task=account.apply_held_email_changes)


async def mfa_support_reset_loop() -> None:
    """Passkey-Pflicht (1.15): geplante Rücksetzungen durch den hocX-Support nach der Wartefrist
    ausführen (services/passkey_reset_service.py::run_due_support_resets)."""
    from app.services import passkey_reset_service

    await run_advisory_locked_loop(name="mfa_support_reset", interval_seconds=5 * 60, task=passkey_reset_service.run_due_support_resets)


async def auth_security_maintenance_loop() -> None:
    """Anmeldeschutz (Auth-Audit 2026-11-20): Sicherheitsereignisse nach auth_event_retention_days
    löschen (Datenschutz), abgelaufene/widerrufene Sessions und lange unbenutzte Geräte entfernen,
    Zählerschlüssel ohne Ablauf reparieren (SEC-AUTH-005), abgelaufene Login-Sperren und
    Wiederholungszähler aus der Datenbank löschen (1.19, auth_security/blocks.py::purge)."""
    from app.auth_security import blocks, events, sessions
    from app.core.rate_limit import repair_keys_without_ttl
    from sqlalchemy import text

    def _task(db) -> dict:
        deleted_events = events.purge(db, retention_days=settings.auth_event_retention_days)
        deleted_sessions = sessions.purge(db)
        deleted_devices = db.execute(
            text("DELETE FROM auth_known_device WHERE last_seen_at < now() - make_interval(days => :days) OR revoked_at < now() - interval '30 days'"),
            {"days": settings.auth_device_ttl_days + 30},
        ).rowcount or 0
        purged_blocks = blocks.purge(db)
        db.commit()
        repaired = repair_keys_without_ttl()
        return {
            "events": deleted_events, "sessions": deleted_sessions, "devices": deleted_devices, "repaired_keys": repaired,
            "expired_blocks": purged_blocks["blocks"], "expired_block_history": purged_blocks["history"],
        }

    await run_advisory_locked_loop(name="auth_security_maintenance", interval_seconds=60 * 60, task=_task)


async def auth_mfa_abandoned_loop() -> None:
    """Login-Tickets, die ohne erfolgreichen zweiten Faktor abgelaufen sind, als neutrales Ereignis
    ``login.mfa.incomplete`` (Grund ``abandoned``) erfassen (1.10, app/auth_security/mfa_incomplete.py).
    Kein Alarm, keine Mail."""
    from app.auth_security import mfa_incomplete

    await run_advisory_locked_loop(name="auth_mfa_abandoned", interval_seconds=60, task=mfa_incomplete.sweep)


async def security_incident_retention_loop() -> None:
    """Vorfälle des Anmeldeschutzes samt Zeitleiste und Notizen nach security_incident_retention_days
    (365 Tage ab letzter Aktivität, Plan 1.6) löschen (Datenschutz)."""
    from app.auth_security import incidents

    await run_advisory_locked_loop(
        name="security_incident_retention",
        interval_seconds=24 * 60 * 60,
        task=lambda db: {
            "deleted": incidents.purge(
                db, retention_days=settings.security_incident_retention_days,
                breach_retention_days=settings.security_incident_privacy_breach_retention_days,
            )
        },
    )


async def privacy_breach_retention_loop() -> None:
    """Verzeichnis der Datenschutzverletzungen (1.10): abgeschlossene Einträge 5 Jahre nach Abschluss
    bzw. letzter Meldung löschen (services/privacy_breach_service.py::purge)."""
    from app.services import privacy_breach_service

    await run_advisory_locked_loop(
        name="privacy_breach_retention", interval_seconds=24 * 60 * 60,
        task=lambda db: {"deleted": privacy_breach_service.purge(db)},
    )


async def admin_approval_expiry_loop() -> None:
    """Vier-Augen-Anträge (1.20, RB3): offene nach 24 h, freigegebene nach 60 Minuten verfallen
    (services/admin_approval_service.py::expire_due)."""
    from app.services import admin_approval_service

    await run_advisory_locked_loop(
        name="admin_approval_expiry", interval_seconds=5 * 60,
        task=lambda db: {"expired": admin_approval_service.expire_due(db)},
    )


async def tenant_deletion_purge_loop() -> None:
    """Zur Löschung vorgemerkte Organisationen nach Ablauf der Frist (tenant_deletion_grace_days,
    Standard 7 Tage) endgültig löschen (1.13, services/tenant_deletion_service.py::purge_due)."""
    from app.services import tenant_deletion_service

    await run_advisory_locked_loop(name="tenant_deletion_purge", interval_seconds=60 * 60, task=tenant_deletion_service.purge_due)


async def inbox_maintenance_loop() -> None:
    """Benachrichtigungen in der App (1.11, Migration 0540): Einträge nach 90 Tagen löschen und offene
    Einträge zu gegenstandslosen Subjekten (erledigt, gelöscht, storniert) erledigen
    (app/notifications/inbox.py::sweep)."""
    from app.notifications import inbox

    await run_advisory_locked_loop(name="inbox_maintenance", interval_seconds=60 * 60, task=inbox.sweep)


async def protocol_change_log_cleanup_loop() -> None:
    """Änderungsverlauf der Protokolle (Collaboration 1.7, Migration 0284) nach
    protocol_change_log_retention_days (365 Tage) löschen (Datenschutz)."""
    from app.services import collab_events

    await run_advisory_locked_loop(
        name="protocol_change_log_cleanup",
        interval_seconds=24 * 60 * 60,
        task=lambda db: {"deleted": collab_events.purge_change_log(db, retention_days=settings.protocol_change_log_retention_days)},
    )


async def event_attendance_sync_loop() -> None:
    """Anwesenheit pro Termin (1.16): Listen offener Termine mit Anwesenheit nachführen (Eintritt,
    Austritt, Rollen, Kreise, Vorgaben). Lesende Routen schreiben nie; sie zeigen fehlende
    Eingeladene bis dahin virtuell."""
    from app.services import event_attendance_service, event_rsvp_link_service
    from app.services.event_service import swiss_today

    await run_advisory_locked_loop(
        name="event_attendance_sync",
        interval_seconds=15 * 60,
        task=lambda db: {
            "events": event_attendance_service.sync_open_events(db, today=swiss_today()),
            # Persönliche An-/Abmelde-Links (1.19 D1): widerrufene/abgelaufene nach 30 Tagen löschen
            "rsvp_tokens": event_rsvp_link_service.cleanup(db),
        },
    )


async def claude_access_cleanup_loop() -> None:
    """Claude-Zugriff (1.8): abgelaufene Verbindungen beenden, abgelaufene Tokens, Zugriffsprotokoll
    nach 90 Tagen und beendete Verbindungen 90 Tage nach dem Ende löschen."""
    from app.claude_access import cleanup

    await run_advisory_locked_loop(
        name="claude_access_cleanup",
        interval_seconds=settings.claude_access_cleanup_interval_minutes * 60,
        task=cleanup.run,
    )


async def circle_source_sync_loop() -> None:
    """Kreise aus Listen (1.16, L1, services/circle_source_service.py): täglicher Abgleich aller
    Quellen je Mandant. Idempotent; korrigiert nur Abweichungen (ausgetretene Personen, Wege ausserhalb
    der Listen-Routen, abgebrochene Abgleiche) und zählt sie für /admin/jobs."""
    from app.services import circle_source_service

    await run_advisory_locked_loop(name="circle_source_sync", interval_seconds=24 * 60 * 60, task=circle_source_service.run_job)


async def list_assignment_sync_loop() -> None:
    """Zuweisungs-Journal (1.17, P3, services/list_profile_service.py): täglicher Abgleich der
    Profil-Listen je Mandant und Funktions-Liste sicherstellen. Idempotent; korrigiert nur
    Abweichungen und zählt sie für /admin/jobs."""
    from app.services import list_profile_service

    await run_advisory_locked_loop(name="list_assignment_sync", interval_seconds=24 * 60 * 60, task=list_profile_service.run_job)


async def publication_consistency_loop() -> None:
    """Veröffentlichung folgt dem Zusammenhang (1.17, K9-O1, services/publication.py): tägliche
    Prüfung aller Veröffentlichungen je Mandant. Idempotent; zieht nur zurück, was nicht (mehr)
    «öffentlich» sein darf, und zählt es für /admin/jobs."""
    from app.services import publication

    await run_advisory_locked_loop(name="publication_consistency", interval_seconds=24 * 60 * 60, task=publication.run_consistency_job)


async def finance_vat_consistency_loop() -> None:
    """MWST-Ausweis (1.19 MW, services/invoice_vat_service.py): tägliche Nachrechnung der MWST-Rechnungen je
    Mandant. Ändert nie Daten; ein Fund lässt den Lauf fehlschlagen (/admin/jobs)."""
    from app.services import invoice_vat_service

    await run_advisory_locked_loop(
        name="finance_vat_consistency", interval_seconds=24 * 60 * 60, task=invoice_vat_service.run_consistency_job
    )


async def finance_payables_consistency_loop() -> None:
    """Lieferantenrechnungen (1.19 GP6, services/supplier_invoice_integrity.py): tägliche Nachrechnung der Kreditoren je
    Mandant. Ändert nie Daten; ein Fund lässt den Lauf fehlschlagen (/admin/jobs)."""
    from app.services import supplier_invoice_integrity

    await run_advisory_locked_loop(
        name="finance_payables_consistency", interval_seconds=24 * 60 * 60, task=supplier_invoice_integrity.run_consistency_job
    )


async def finance_receivables_consistency_loop() -> None:
    """Kundenrechnungen (1.19 Altfehler, services/invoice_integrity.py): tägliche Nachrechnung der Debitoren und
    Zahlungsbuchungen je Mandant. Ändert nie Daten; ein Fund lässt den Lauf fehlschlagen (/admin/jobs)."""
    from app.services import invoice_integrity

    await run_advisory_locked_loop(
        name="finance_receivables_consistency", interval_seconds=24 * 60 * 60, task=invoice_integrity.run_consistency_job
    )


async def finance_opening_backfill_loop() -> None:
    """Einmal-Job 1.19 (services/finance_open_items.py): offene Posten des Bestands nach Kassenbuch → doppelt eröffnen
    (Bücher mit opening_due aus Migration 2190); danach leere Läufe."""
    from app.services import finance_open_items

    await run_advisory_locked_loop(
        name="finance_opening_backfill", interval_seconds=24 * 60 * 60, task=finance_open_items.run_backfill_job
    )


async def finance_method_consistency_loop() -> None:
    """Rückweg doppelt -> Kassenbuch (1.19, services/finance_method_back_service.py): tägliche Prüfung, dass umgestellte
    Bücher ab dem Stichtag keine Buchung der doppelten Buchhaltung haben. Ändert nie Daten; ein Fund lässt den Lauf
    fehlschlagen (/admin/jobs)."""
    from app.services import finance_method_back_service

    await run_advisory_locked_loop(
        name="finance_method_consistency", interval_seconds=24 * 60 * 60, task=finance_method_back_service.run_job
    )


async def finance_project_consistency_loop() -> None:
    """Projekt-Kostenstelle (1.19 P3, services/project_finance_service.py): tägliche Prüfung der Invarianten
    je Mandant. Ändert nie Daten; ein Fund lässt den Lauf fehlschlagen (/admin/jobs)."""
    from app.services import project_finance_service

    await run_advisory_locked_loop(
        name="finance_project_consistency", interval_seconds=24 * 60 * 60, task=project_finance_service.run_consistency_job
    )


async def contact_history_purge_loop() -> None:
    """Verlauf der Kontaktdaten (1.17, P1, services/person_contact_service.py): täglich Verlaufszeilen
    älter als die Frist der Organisation löschen. Ab Werk ist keine Frist gesetzt (unbegrenzt), dann
    tut der Lauf nichts; der letzte Stand der Kontaktdaten bleibt immer."""
    from app.services import person_contact_service

    await run_advisory_locked_loop(name="contact_history_purge", interval_seconds=24 * 60 * 60, task=person_contact_service.run_purge_job)


async def assistant_cleanup_loop() -> None:
    """KI-Assistent (1.16): Zeilen ohne Inhalt (assistant_question) nach 90 Tagen löschen."""
    from app.assistant import cleanup

    await run_advisory_locked_loop(name="assistant_cleanup", interval_seconds=24 * 60 * 60, task=cleanup.run)


async def assistant_credits_loop() -> None:
    """KI-Assistent B1 (1.17): Reservierungen, Monatsbudget und Monatswechsel (alle 5 Minuten)."""
    from app.assistant import credits

    await run_advisory_locked_loop(name="assistant_credits", interval_seconds=5 * 60, task=credits.run)


async def assistant_reconcile_loop() -> None:
    """KI-Assistent B2 (1.17): eigene Token-Summe gegen /consumptions des Anbieters (täglich)."""
    from app.assistant import reconcile

    await run_advisory_locked_loop(name="assistant_reconcile", interval_seconds=24 * 60 * 60, task=reconcile.run_consumptions)


async def assistant_models_check_loop() -> None:
    """KI-Assistent B2 (1.17): Modelltabelle gegen die Modellliste des Anbieters (täglich)."""
    from app.assistant import reconcile

    await run_advisory_locked_loop(name="assistant_models_check", interval_seconds=24 * 60 * 60, task=reconcile.run_models)


async def close_check_rule_review_loop() -> None:
    """Abschluss-Check (1.18): Selbstkorrektur der Regeln aus Zählern ohne Inhalt (täglich, idempotent)."""
    from app.services.close_check import review

    await run_advisory_locked_loop(name="close_check_rule_review", interval_seconds=24 * 60 * 60, task=review.run)


async def nonprofit_lifecycle_loop() -> None:
    """hocX Nonprofit (services/nonprofit_lifecycle_service.py): täglich Nur-Lesen nach Entzug und
    Ende der bezahlten Periode, Erinnerung 30 Tage vor Ablauf der Zulassung, Ablaufmeldung an die
    Plattform-Owner. Idempotent; leicht, darum im Backend."""
    from app.services import nonprofit_lifecycle_service

    await run_advisory_locked_loop(name="nonprofit_lifecycle", interval_seconds=24 * 60 * 60, task=nonprofit_lifecycle_service.run_job)


async def password_breach_recheck_loop() -> None:
    """Nachtjob der Leak-Prüfung (1.5.2): merkt Konten und Plattform-Admins vor, deren letzte
    Prüfung älter als PASSWORD_BREACH_RECHECK_DAYS ist - die nächste Anmeldung prüft dann ohne
    Präfix-Cache. Ohne Passwort ist keine Prüfung möglich; Hashes werden nie extern verwendet."""
    from app.auth_security import breach

    await run_advisory_locked_loop(
        name="password_breach_recheck",
        interval_seconds=24 * 60 * 60,
        task=lambda db: breach.mark_due_accounts(db, older_than_days=settings.password_breach_recheck_days),
    )


async def metrics_rollup_loop() -> None:
    """Kennzahlen-Rollup für Dashboard und Analysen (services/metrics_rollup_service.py): stündlich
    prüfen, fehlende Tage bis gestern rechnen (erster Lauf: Backfill 90 Tage). Im job-worker, weil
    die Speicher-Summe je Mandant teuer ist."""
    await run_advisory_locked_loop(name="metrics_rollup", interval_seconds=60 * 60, task=metrics_rollup_service.run_job)


async def storage_usage_sample_loop() -> None:
    """Tägliche Speichermessung je Mandant und Kategorie für Verlauf und Prognose (1.11,
    services/storage_usage_history_service.py): stündlich prüfen, höchstens einmal je Tag messen.
    Im job-worker, weil die Summe über alle Dateien teuer ist."""
    await run_advisory_locked_loop(name="storage_usage_sample", interval_seconds=60 * 60, task=storage_usage_history_service.run_job)


async def mail_domain_check_loop() -> None:
    """Prüfung «Mail-Domain» (1.15, services/mail_domain_check.py): täglich öffentliche DNS-Einträge
    der Absender-Domain abfragen; /admin/system und ntfy lesen das Ergebnis. Kein Postfach, kein Secret."""
    from app.services import mail_domain_check

    await run_advisory_locked_loop(name="mail_domain_check", interval_seconds=24 * 60 * 60, task=mail_domain_check.run_job)


async def geoip_update_loop() -> None:
    """DB-IP «IP to Country Lite» (CC BY 4.0) für das Risikosignal «neues Land» laden bzw.
    monatlich ersetzen (app/core/geoip.py). Im job-worker, weil nur er das Volume beschreiben darf;
    das Backend liest die Datei nur. GEOIP_AUTO_UPDATE=false: Tick ohne Download."""
    from app.core import geoip

    await run_advisory_locked_loop(name="geoip_update", interval_seconds=24 * 60 * 60, task=lambda _db: geoip.update_database())


async def geo_places_update_loop() -> None:
    """Ortsdaten für Foto-Standorte (GeoNames CC BY 4.0, swisstopo swissNAMES3D) laden bzw.
    aktualisieren (app/services/geo_places.py). Netz nur zu den zwei Datenquellen, nie mit
    Koordinaten von Fotos. GEO_PLACES_AUTO_UPDATE=false: Tick ohne Download."""
    from app.services import geo_places

    await run_advisory_locked_loop(name="geo_places_update", interval_seconds=24 * 60 * 60, task=geo_places.update_places)


async def photo_places_resolve_loop() -> None:
    """Ortsnamen der Fotos nachtragen (Altbestand, nach Datenupdate), je Mandant in Stücken."""
    from app.services import photo_places

    await run_advisory_locked_loop(name="photo_places_resolve", interval_seconds=10 * 60, task=photo_places.resolve_backlog)


async def log_chain_seal_loop() -> None:
    """Hash-Kette der Sicherheitsprotokolle (1.14, TM-06): neue Einträge versiegeln, Altbestand in Stapeln."""
    from app.services import log_chain_service

    await run_advisory_locked_loop(
        name="log_chain_seal", interval_seconds=settings.log_chain_seal_interval_minutes * 60, task=log_chain_service.run_seal_tick,
    )


async def log_chain_verify_loop() -> None:
    """Hash-Kette prüfen (neue Abschnitte, wöchentlich alles), täglicher Anker an die Plattform-Owner."""
    from app.services import log_chain_service

    await run_advisory_locked_loop(
        name="log_chain_verify", interval_seconds=settings.log_chain_verify_interval_minutes * 60,
        task=lambda db: log_chain_service.run_verify_tick(db),
    )


async def log_offsite_export_loop() -> None:
    """Siegel signiert ausserhalb des Servers kopieren und täglich abgleichen (1.20, TM-06). Ohne Ziel leer."""
    from app.services import log_offsite_service

    await run_advisory_locked_loop(
        name="log_offsite_export", interval_seconds=settings.log_offsite_interval_minutes * 60,
        task=lambda db: log_offsite_service.run_tick(db),
    )


LoopFactory = Callable[[], Coroutine[Any, Any, None]]

# Leicht: Steuerung, Überwachung, kurze Abfragen - bleiben in den uvicorn-Workern.
BACKEND_LOOPS: tuple[LoopFactory, ...] = (
    domain_health_check_loop,
    cycle_snapshot_loop,
    task_package_rollover_loop,
    submission_todo_sync_loop,
    photo_analysis_auto_queue_loop,
    retention_proposals_loop,
    system_monitor_loop,
    maintenance_supervisor_loop,
    storage_journal_cleanup_loop,
    document_sync_loop,
    storage_purge_loop,
    auth_security_maintenance_loop,
    auth_mfa_abandoned_loop,
    email_change_apply_loop,
    mfa_support_reset_loop,
    security_incident_retention_loop,
    privacy_breach_retention_loop,
    admin_approval_expiry_loop,
    password_breach_recheck_loop,
    mail_domain_check_loop,
    nonprofit_lifecycle_loop,
    protocol_change_log_cleanup_loop,
    claude_access_cleanup_loop,
    assistant_cleanup_loop,
    assistant_credits_loop,
    assistant_reconcile_loop,
    assistant_models_check_loop,
    close_check_rule_review_loop,
    contact_history_purge_loop,
    photo_display_cache_cleanup_loop,
)

# Schwer: CPU, Speicher, ClamAV, lange Transaktionen oder grosse Löschläufe - job-worker.
JOB_WORKER_LOOPS: tuple[LoopFactory, ...] = (
    abgabebox_rescan_loop,
    upload_pipeline_rescan_loop,
    export_cleanup_loop,
    log_cleanup_loop,
    photo_quality_backfill_loop,
    thumbnail_backfill_loop,
    camera_serial_backfill_loop,
    photo_album_sync_loop,
    photo_similarity_refresh_loop,
    gallery_upload_ingest_loop,
    cloud_import_loop,
    connection_sync_loop,
    event_attendance_sync_loop,
    holiday_sync_loop,
    hitobito_sync_loop,
    hitobito_events_sync_loop,
    tenant_data_export_loop,
    finance_archive_export_loop,
    notification_dispatch_loop,
    domain_event_dispatch_loop,
    approval_reminders_loop,
    finance_invoice_dispatch_loop,
    finance_dues_issue_loop,
    finance_reminders_loop,
    todo_reminders_loop,
    event_reminders_loop,
    inbox_maintenance_loop,
    circle_source_sync_loop,
    list_assignment_sync_loop,
    publication_consistency_loop,
    finance_project_consistency_loop,
    finance_vat_consistency_loop,
    finance_payables_consistency_loop,
    finance_receivables_consistency_loop,
    finance_opening_backfill_loop,
    finance_method_consistency_loop,
    tenant_deletion_purge_loop,
    file_trash_purge_loop,
    orphaned_file_cleanup_loop,
    capture_date_file_sync_loop,
    metrics_rollup_loop,
    storage_usage_sample_loop,
    geoip_update_loop,
    geo_places_update_loop,
    photo_places_resolve_loop,
    log_chain_seal_loop,
    log_chain_verify_loop,
    log_offsite_export_loop,
)
