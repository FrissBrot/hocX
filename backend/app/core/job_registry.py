"""Verzeichnis aller periodischen Jobs, die /admin/jobs anzeigt und (ab Phase 3) per ntfy überwacht.

Was ein Job tatsächlich gemeldet hat, steht in system_job_status (Migration 0105). Hier steht,
was es geben *sollte*: so fällt auch ein Job auf, der nie gelaufen ist (z. B. ein Loop, der beim
Start an einem KeyError stirbt - siehe die Vorfälle in background_loops.py - oder ein Cronjob,
der nie eingetragen wurde). Jobs, die melden, aber hier fehlen, zeigt die Seite trotzdem an
(als "nicht registriert"), damit ein neuer Host-Cronjob sofort sichtbar ist.

Jeder Schlüssel in BACKGROUND_LOCK_IDS braucht hier einen Eintrag - das prüft der Import unten,
genauso wie die Eindeutigkeit der Lock-IDs in background_loops.py."""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Literal

from app.core.background_loops import BACKGROUND_LOCK_IDS
from app.core.config import settings

JobKind = Literal["loop", "worker", "host_cron"]
JobCategory = Literal["virus_scan", "photo_analysis", "uploads", "cleanup", "maintenance", "backup", "storage", "documents"]
JobService = Literal["backend", "job-worker", "abgabebox-backend", "photo-analysis-worker", "storage-worker", "backup-worker", "document-worker", "media-worker", "host"]

# Mindestspielraum, bevor ein Job als überfällig gilt - ein langer Tick (grosser ZIP-Import,
# viele Dateien im Rescan) verschiebt den nächsten Lauf, ohne dass etwas kaputt ist.
_MIN_MAX_SILENCE_SECONDS = 15 * 60


@dataclass(frozen=True)
class JobDefinition:
    name: str
    kind: JobKind
    service: JobService
    category: JobCategory
    # None = kein fester Takt (z. B. Worker, der nur bei Arbeit läuft).
    interval_seconds: int | None
    # Wie lange der Job höchstens ohne Lebenszeichen (Lauf oder Heartbeat) bleiben darf.
    max_silence_seconds: int
    # False bei hochfrequenten Jobs: Verlauf enthält dann nur Fehler und den ersten Erfolg danach.
    keep_history: bool = True
    # Läuft auch während voller Wartung weiter (Überwachung, Wartungssteuerung). Alle anderen
    # Backend-Loops pausieren dann (run_advisory_locked_loop), damit kein Hintergrundjob
    # während einer vollen Wartung (z. B. Restore) Daten verändert.
    runs_during_maintenance: bool = False
    # Darf im Adminportal von Hand angestossen werden (Jobs › «Jetzt ausführen», core/job_triggers.py).
    # Nur Backend-Loops, die bei einem zusätzlichen Lauf nichts Unumkehrbares tun - keine Lösch-,
    # Backup- oder Restore-Jobs (die haben eigene Wege mit Step-up bzw. laufen nur im Takt).
    manual: bool = False


def _loop(
    name: str, category: JobCategory, interval_minutes: float, *, max_silence_seconds: int | None = None,
    runs_during_maintenance: bool = False, service: JobService = "backend", manual: bool = False,
) -> JobDefinition:
    interval_seconds = int(interval_minutes * 60)
    return JobDefinition(
        name=name,
        kind="loop",
        service=service,
        category=category,
        interval_seconds=interval_seconds,
        max_silence_seconds=max_silence_seconds or max(interval_seconds * 3, _MIN_MAX_SILENCE_SECONDS),
        keep_history=interval_seconds >= 60,
        runs_during_maintenance=runs_during_maintenance,
        manual=manual,
    )


JOB_DEFINITIONS: tuple[JobDefinition, ...] = (
    _loop("upload_pipeline_rescan", "virus_scan", settings.upload_pipeline_rescan_interval_minutes, service="job-worker"),
    _loop("abgabebox_rescan", "virus_scan", settings.abgabebox_rescan_interval_minutes, service="job-worker"),
    # Ein grosser ZIP-Import kann einen einzelnen Tick lange blockieren - 3 x 5 s wäre ein Fehlalarm.
    _loop("gallery_upload_ingest", "uploads", 5 / 60, max_silence_seconds=60 * 60, service="job-worker"),
    # Vereinsexport (Datenschutz-Audit Paket 6): ein grosser Export mit allen Fotos kann Stunden dauern.
    _loop("tenant_data_export", "documents", 1, max_silence_seconds=6 * 60 * 60, service="job-worker"),
    # Finanzarchiv vor der Organisations-Löschung (1.18 Paket 7): AES-ZIP aller Bücher kann bei vielen
    # Belegen/Rechnungen Minuten dauern - darum asynchron im Job-Worker.
    _loop("finance_archive_export", "documents", 1, max_silence_seconds=6 * 60 * 60, service="job-worker"),
    # Datei-Import (services/cloud_import): Zeitscheiben je Auftrag, ein Tick kann mehrere Minuten dauern.
    _loop("cloud_import", "uploads", 5 / 60, max_silence_seconds=60 * 60, service="job-worker"),
    # Externe Quellen (services/connections/sync.py): prüft alle 5 min, welche Verbindungen mit
    # gespeichertem Passwort fällig sind (Intervall je Verbindung 1-24 h, Standard 3 h).
    _loop("connection_sync", "maintenance", 5, service="job-worker", manual=True),
    # Anwesenheit pro Termin (1.16, services/event_attendance_service.py): Listen offener Termine
    # alle 15 min nachführen (Kreise, Rollen, Ein-/Austritte, Vorgaben)
    _loop("event_attendance_sync", "maintenance", 15, service="job-worker", manual=True),
    # Feiertage/Schulferien (services/connections/holidays/sync.py): prüft stündlich, welche
    # OpenHolidays-Verbindungen fällig sind (Abgleich wöchentlich je Verbindung).
    _loop("holiday_sync", "maintenance", 60, service="job-worker", manual=True),
    # Mitglieder aus hitobito (services/connections/hitobito/people.py): prüft alle 15 min, welche
    # Verbindungen fällig sind (Abgleich je Verbindung 6-24 h, Standard täglich).
    _loop("hitobito_sync", "maintenance", 15, service="job-worker", manual=True),
    # Anlässe und Lager aus hitobito (services/connections/hitobito/events.py): prüft alle 15 min,
    # welche Verbindungen mit eingeschalteten Anlässen fällig sind (Takt der Verbindung).
    _loop("hitobito_events_sync", "maintenance", 15, service="job-worker", manual=True),
    _loop("retention_proposals", "cleanup", 24 * 60),
    _loop("notification_dispatch", "maintenance", 1, max_silence_seconds=30 * 60, service="job-worker", manual=True),
    # Ereignis-Outbox (1.20 K12, app/events/dispatch.py): alle 30 s, Lease 5 min, Wiederholung 1/5/30/120 min.
    _loop("domain_event_dispatch", "maintenance", 0.5, max_silence_seconds=30 * 60, service="job-worker", manual=True),
    # Anfragen mit Entscheid (1.20 K12): stündlich, erinnert tagsüber nach 7 Tagen und danach wöchentlich (idempotent).
    _loop("approval_reminders", "maintenance", 60, service="job-worker"),
    _loop("finance_invoice_dispatch", "maintenance", 1, max_silence_seconds=30 * 60, service="job-worker"),
    _loop("finance_dues_issue", "maintenance", 0.25, max_silence_seconds=30 * 60, service="job-worker"),
    # Rechnungs-Erinnerungen (1.18 F6): tickt alle 30 min, legt aber erst ab 06:00 Ortszeit an (idempotent).
    _loop("finance_reminders", "maintenance", 30, max_silence_seconds=26 * 60 * 60, service="job-worker"),
    _loop("todo_reminders", "maintenance", 30, service="job-worker"),
    # Erinnerungen an Sitzungen/Termine (1.19 D2): tickt alle 30 min, legt ab 07:00 Ortszeit an (idempotent)
    _loop("event_reminders", "maintenance", 30, service="job-worker"),
    # Läuft nur im konfigurierten Zeitfenster und bei niedriger Host-Last (should_run) - ein
    # Tag ohne Lauf ist darum noch kein Fehler.
    _loop(
        "photo_analysis_auto_queue",
        "photo_analysis",
        settings.photo_analysis_auto_queue_interval_minutes,
        max_silence_seconds=26 * 60 * 60,
    ),
    _loop("photo_quality_backfill", "photo_analysis", settings.photo_quality_backfill_interval_minutes, service="job-worker"),
    _loop("thumbnail_backfill", "uploads", settings.thumbnail_backfill_interval_minutes, service="job-worker", manual=True),
    # Liest für Altfotos die Seriennummer aus der EXIF und speichert nur das Kürzel (E-13). Ist alles
    # nachgetragen, bleibt jeder Tick kurz (nichts zu tun) - er meldet trotzdem.
    _loop("camera_serial_backfill", "photo_analysis", settings.camera_serial_backfill_interval_minutes, service="job-worker"),
    _loop("photo_album_sync", "photo_analysis", settings.photo_album_sync_interval_minutes, service="job-worker"),
    _loop("photo_similarity_refresh", "photo_analysis", settings.photo_similarity_refresh_interval_minutes, service="job-worker"),
    _loop("domain_health_check", "maintenance", settings.domain_health_check_interval_minutes, manual=True),
    _loop("cycle_snapshot", "maintenance", settings.cycle_snapshot_check_interval_minutes),
    _loop("task_package_rollover", "maintenance", settings.task_package_rollover_interval_minutes),
    _loop("submission_todo_sync", "maintenance", settings.submission_todo_sync_interval_minutes),
    _loop("export_cleanup", "cleanup", settings.export_cleanup_interval_minutes, service="job-worker"),
    _loop("log_cleanup", "cleanup", settings.log_cleanup_interval_minutes, service="job-worker"),
    # Löscht Papierkorb-Dateien endgültig, deren Frist (30 Tage) abgelaufen ist.
    _loop("file_trash_purge", "cleanup", 60, service="job-worker"),
    _loop("orphaned_file_cleanup", "cleanup", 24 * 60, service="job-worker"),
    # Schreibt korrigierte Aufnahmedaten in die Bilddateien bzw. stellt das Original wieder her.
    _loop("capture_date_file_sync", "uploads", 1, service="job-worker"),
    # Sammelt den Systemstatus und verschickt ntfy-Alarme. Hängt er, fällt das nicht hier auf
    # (er wertet sich selbst aus), sondern über den veralteten Snapshot: Seite und der
    # Summary-Endpoint für Uptime Kuma melden dann "veraltet".
    _loop("system_monitor", "maintenance", settings.system_monitor_interval_seconds / 60, runs_during_maintenance=True, manual=True),
    # Steuert geplante/manuelle Wartungsfenster, markiert Überschreitungen und führt Schätzungen
    # nach. Beendet nie eine Wartung (die Freigabe hängt an den Bedingungen).
    _loop(
        "maintenance_supervisor", "maintenance", settings.maintenance_supervisor_interval_seconds / 60,
        runs_during_maintenance=True,
    ),
    # Entfernt alte Einträge des Speicher-Änderungsjournals, die keine offene Migration mehr braucht.
    _loop("storage_journal_cleanup", "storage", 24 * 60),
    # Legt Dokumente für Abgabebox-Uploads und den Bestand an, räumt verwaiste Dokumentdateien auf.
    _loop("document_sync", "documents", settings.document_sync_interval_minutes, manual=True),
    # Entfernt gelöschte Objekte physisch, sobald die Löschung committet ist (Tombstones, S3-008).
    # Pausiert während voller Wartung; ein Write-Fence beendet den Tick ohne Fehler.
    _loop("storage_purge", "storage", 1),
    # Anmeldeschutz: Sicherheitsereignisse nach Frist löschen, Sessions/Geräte aufräumen, Zähler ohne TTL
    _loop("auth_security_maintenance", "cleanup", 60),
    # Neue Login-Adresse eines Kontos ohne zweiten Faktor nach der Haltefrist wirksam machen (1.13)
    _loop("email_change_apply", "maintenance", 5),
    # Passkey-Pflicht (1.15): geplante Rücksetzung durch den hocX-Support nach 24 h ausführen
    _loop("mfa_support_reset", "maintenance", 5),
    # Anmeldung am zweiten Faktor abgebrochen: abgelaufene Login-Tickets als neutrales Ereignis erfassen
    _loop("auth_mfa_abandoned", "maintenance", 1),
    # Vorfälle des Anmeldeschutzes nach 365 Tagen ohne Aktivität löschen (täglich)
    _loop("security_incident_retention", "cleanup", 24 * 60),
    # Verzeichnis der Datenschutzverletzungen: abgeschlossene Einträge nach 5 Jahren löschen (täglich)
    _loop("privacy_breach_retention", "cleanup", 24 * 60),
    # Vier-Augen-Anträge der Plattform-Admins: offene nach 24 h, freigegebene nach dem Ausführungsfenster
    # verfallen lassen (1.20, services/admin_approval_service.py)
    _loop("admin_approval_expiry", "maintenance", 5),
    # Benachrichtigungen in der App: nach 90 Tagen löschen, offene Einträge zu erledigten/gelöschten
    # Subjekten als erledigt markieren (stündlich, app/notifications/inbox.py)
    _loop("inbox_maintenance", "cleanup", 60, service="job-worker"),
    # Kreise aus Listen (1.16, L1): alle Quellen täglich neu rechnen; Abweichungen (Soll: keine -
    # jede Listenänderung gleicht schon beim Speichern ab) werden korrigiert, auditiert und gezählt.
    _loop("circle_source_sync", "maintenance", 24 * 60, service="job-worker", manual=True),
    # Zuweisungs-Journal (1.17, P3): Profil-Listen täglich neu abgleichen, fehlende Funktions-Liste
    # anlegen; Abweichungen (Soll: keine - jede Listenänderung gleicht beim Speichern ab) zählen
    _loop("list_assignment_sync", "maintenance", 24 * 60, service="job-worker", manual=True),
    # Veröffentlichung folgt dem Zusammenhang (1.17, K9-O1): alle Veröffentlichungen täglich prüfen;
    # Inhalt oder Zusammenhang über «öffentlich» -> zurückziehen, Audit, Hinweis (Soll: keine)
    _loop("publication_consistency", "maintenance", 24 * 60, service="job-worker", manual=True),
    # Projekt-Kostenstelle (1.19 P3): Invarianten täglich prüfen; ein Fund lässt den Lauf fehlschlagen
    # (Braucht Aufmerksamkeit), korrigiert wird nichts (services/project_finance_service.py)
    _loop("finance_project_consistency", "maintenance", 24 * 60, service="job-worker", manual=True),
    # MWST-Ausweis (1.19 MW): Aufstellung und Ausstellungs-Buchung jeder MWST-Rechnung täglich nachrechnen; ein Fund
    # lässt den Lauf fehlschlagen (Braucht Aufmerksamkeit), korrigiert wird nichts (services/invoice_vat_service.py)
    _loop("finance_vat_consistency", "maintenance", 24 * 60, service="job-worker", manual=True),
    # Lieferantenrechnungen (1.19 GP6): Aufstellung, Zahlungen und Buchungen jeder Kreditorenrechnung täglich nachrechnen;
    # ein Fund lässt den Lauf fehlschlagen, korrigiert wird nichts (services/supplier_invoice_integrity.py)
    _loop("finance_payables_consistency", "maintenance", 24 * 60, service="job-worker", manual=True),
    # Kundenrechnungen (1.19 Altfehler): Debitoren je Rechnung = offen, Zahlungsbuchungen vollständig und unverändert;
    # ein Fund lässt den Lauf fehlschlagen, korrigiert wird nichts (services/invoice_integrity.py)
    _loop("finance_receivables_consistency", "maintenance", 24 * 60, service="job-worker", manual=True),
    # Einmal-Job 1.19 (Migration 2190): offene Posten der Bücher mit opening_due als Debitoren/Kreditoren eröffnen; danach
    # leere Läufe (services/finance_open_items.py)
    _loop("finance_opening_backfill", "maintenance", 24 * 60, service="job-worker", manual=True),
    # Rückweg doppelt -> Kassenbuch (1.19): täglich prüfen, dass ein umgestelltes Buch ab dem Stichtag keine Buchung der
    # doppelten Buchhaltung hat; ein Fund lässt den Lauf fehlschlagen, korrigiert wird nichts (services/finance_method_back_service.py)
    _loop("finance_method_consistency", "maintenance", 24 * 60, service="job-worker", manual=True),
    # Zur Löschung vorgemerkte Organisationen nach Ablauf der Frist endgültig löschen (stündlich,
    # 1.13, services/tenant_deletion_service.py). Grosse Löschläufe: job-worker.
    _loop("tenant_deletion_purge", "cleanup", 60, service="job-worker"),
    # Änderungsverlauf der Protokolle nach 365 Tagen löschen (täglich, Collaboration 1.7)
    _loop("protocol_change_log_cleanup", "cleanup", 24 * 60),
    # Hash-Kette der Sicherheitsprotokolle (1.14, TM-06): alle 5 min versiegeln (Altbestand in
    # Stapeln), alle 15 min prüfen (wöchentlich vollständig, täglicher Anker an die Owner).
    _loop("log_chain_seal", "maintenance", settings.log_chain_seal_interval_minutes, service="job-worker"),
    # Eine volle Prüfung grosser Protokolle kann einen Tick lange dauern
    _loop("log_chain_verify", "maintenance", settings.log_chain_verify_interval_minutes, max_silence_seconds=6 * 60 * 60, service="job-worker"),
    # Offsite-Kopie der Siegel (1.20, TM-06): signiert an das S3-Ziel des Betreibers, täglicher Abgleich
    _loop("log_offsite_export", "maintenance", settings.log_offsite_interval_minutes, service="job-worker"),
    # Claude-Zugriff: abgelaufene Verbindungen beenden, Tokens, Protokoll (90 T) und beendete
    # Verbindungen (90 T nach Ende) löschen (app/claude_access/cleanup.py)
    _loop("claude_access_cleanup", "cleanup", settings.claude_access_cleanup_interval_minutes),
    # KI-Assistent (1.16): Zählzeilen ohne Inhalt nach 90 Tagen löschen (app/assistant/cleanup.py)
    _loop("assistant_cleanup", "cleanup", 24 * 60),
    # KI-Assistent B1 (1.17): hängende Reservierungen freigeben, Notschalter bei erreichtem
    # Monatsbudget, Budget-Pause im neuen Monat lösen (app/assistant/credits.py)
    _loop("assistant_credits", "maintenance", 5),
    # KI-Assistent B2 (1.17): Abgleich mit dem Anbieter - Token-Summe gegen /consumptions,
    # Modelltabelle gegen /models (app/assistant/reconcile.py); ohne Zugangsdaten «nicht eingerichtet»
    _loop("assistant_reconcile", "maintenance", 24 * 60),
    _loop("assistant_models_check", "maintenance", 24 * 60),
    # Abschluss-Check (1.18): Regeln, die zu oft ignoriert werden, leiser bzw. aus (app/services/close_check/review.py)
    _loop("close_check_rule_review", "maintenance", 24 * 60, manual=True),
    # Verlauf der Kontaktdaten (1.17): Zeilen älter als die Frist der Organisation löschen; ohne Frist
    # (ab Werk unbegrenzt) nichts (services/person_contact_service.py)
    _loop("contact_history_purge", "cleanup", 24 * 60),
    # Ansichtsstufe der Galerie (1.12): Obergrenze und Einträge gelöschter Dateien. Im Backend, weil
    # dort das Cache-Volume liegt; nur Cache-Dateien, darum auch von Hand auslösbar.
    _loop("photo_display_cache_cleanup", "cleanup", 30, manual=True),
    # hocX Nonprofit (1.13): nach Entzug und Periodenende Features «nur lesen», Erinnerung 30 Tage vor
    # Ablauf der Zulassung, Ablauf an die Plattform-Owner melden (täglich, idempotent)
    _loop("nonprofit_lifecycle", "maintenance", 24 * 60, manual=True),
    # Mail-Domain (1.15): öffentliche DNS-Einträge (SPF, DKIM, DMARC, CAA, MTA-STS, TLS-RPT) täglich;
    # nur Abfragen, darum auch von Hand auslösbar. Ein paar Tage Ausfall sind harmlos.
    _loop("mail_domain_check", "maintenance", 24 * 60, max_silence_seconds=4 * 24 * 60 * 60, manual=True),
    # Leak-Prüfung: Konten mit veralteter Prüfung für die nächste Anmeldung vormerken (täglich)
    _loop("password_breach_recheck", "maintenance", 24 * 60),
    # Kennzahlen-Rollup (Dashboard/Analysen): tickt stündlich, rechnet nur fehlende Tage.
    _loop("metrics_rollup", "maintenance", 60, service="job-worker", manual=True),
    # Speichermessung je Mandant und Kategorie (1.11): tickt stündlich, misst einmal je Tag.
    _loop("storage_usage_sample", "storage", 60, service="job-worker", manual=True),
    # Länder-Geolocation (Signal «neues Land»): prüft täglich, lädt die DB-IP-Datei nur, wenn eine
    # neuere Monatsausgabe da ist (also etwa monatlich). Ein paar Tage Ausfall sind harmlos.
    _loop("geoip_update", "maintenance", 24 * 60, max_silence_seconds=4 * 24 * 60 * 60, service="job-worker", manual=True),
    # Foto-Standorte: prüft täglich, lädt GeoNames/swissNAMES3D nur bei neuer Ausgabe (etwa monatlich).
    _loop("geo_places_update", "maintenance", 24 * 60, max_silence_seconds=4 * 24 * 60 * 60, service="job-worker", manual=True),
    # Ortsnamen der Fotos nach einem Datenupdate bzw. für den Altbestand nachtragen (je Mandant in Stücken).
    _loop("photo_places_resolve", "photo_analysis", 10, max_silence_seconds=2 * 60 * 60, service="job-worker"),
    # Takt kommt aus abgabebox-backend/app/config.py (ABGABEBOX_QUARANTINE_CLEANUP_INTERVAL_MINUTES,
    # Default 30) - das Backend kennt die Einstellung nicht, darum hier mit Reserve.
    JobDefinition(
        name="abgabebox_quarantine_cleanup",
        kind="loop",
        service="abgabebox-backend",
        category="cleanup",
        interval_seconds=30 * 60,
        max_silence_seconds=3 * 60 * 60,
    ),
    # Läuft nur, wenn es Analyse-Aufträge gibt; überwacht wird darum der Heartbeat aus der
    # Poll-Schleife (alle PHOTO_WORKER_POLL_INTERVAL_SECONDS, Default 10 s), nicht die Läufe.
    # Host-Cronjobs (crontab des Deploy-Users, siehe RUNBOOK Abschnitt 10), gestartet über
    # scripts/run_job.sh. Solange sie nicht eingerichtet sind, zeigt die Seite "Nie gelaufen" -
    # ohne Alarm (system_alert_service meldet never_run nur für Loops/Worker).
    # Backup-Worker (eigener Container backup-worker, docs-site/docs/technik/backup/): Heartbeat aus
    # der Poll-Schleife plus je Auftragsart ein Lauf. Die Frische der Sicherungen (Intervall
    # überschritten), Repository und Prüfungen überwacht system_health_service (Checks backup*);
    # max_silence ist hier darum bewusst grosszügig - sonst gäbe es zwei Alarme für dasselbe Problem.
    JobDefinition(
        name="backup_worker",
        kind="worker",
        service="backup-worker",
        category="backup",
        interval_seconds=None,
        max_silence_seconds=10 * 60,
    ),
    JobDefinition(
        name="cleanup_storage",
        kind="host_cron",
        service="host",
        category="cleanup",
        interval_seconds=24 * 60 * 60,
        max_silence_seconds=26 * 60 * 60,
    ),
    # Storage-Migrations-Worker (eigener Container storage-worker): Heartbeat aus der Poll-Schleife.
    JobDefinition(
        name="storage_migration_worker",
        kind="worker",
        service="storage-worker",
        category="storage",
        interval_seconds=None,
        max_silence_seconds=5 * 60,
    ),
    # Host-seitiger Controller für den lokalen S3-Container (scripts/storage_controller.sh,
    # Cron alle 5 Minuten über run_job.sh).
    JobDefinition(
        name="storage_controller",
        kind="host_cron",
        service="host",
        category="storage",
        interval_seconds=5 * 60,
        max_silence_seconds=30 * 60,
    ),
    # PDF-Konvertierung und Textextraktion (eigener Container document-worker): Heartbeat aus der
    # Poll-Schleife (spätestens jede Minute, auch während eines langen Auftrags nicht seltener als
    # die Lease-Verlängerung), Läufe nur bei Arbeit.
    JobDefinition(
        name="document_worker",
        kind="worker",
        service="document-worker",
        category="documents",
        interval_seconds=None,
        max_silence_seconds=15 * 60,
    ),
    # Galerie-Videos (eigener Container media-worker, 1.8.0): Heartbeat jede Minute und während
    # eines langen Umwandelns über die Lease-Verlängerung; Läufe nur bei Arbeit. Warteschlange:
    # Prüfung video_queue in /admin/system.
    JobDefinition(
        name="media_worker",
        kind="worker",
        service="media-worker",
        category="uploads",
        interval_seconds=None,
        max_silence_seconds=15 * 60,
    ),
    # Einmal-Job 1.12 (Migration 0670, services/live_pair_check.py): prüft bestehende Live-Photo-Paare
    # im media-worker; meldet je Prüfung einen Lauf und danach täglich «erledigt».
    JobDefinition(
        name="live_pair_check",
        kind="worker",
        service="media-worker",
        category="maintenance",
        interval_seconds=None,
        max_silence_seconds=2 * 24 * 60 * 60,
        keep_history=False,
    ),
    # Schwere Hintergrundarbeit (eigener Container job-worker, app/workers/job_worker.py,
    # Concurrency-Audit Paket 10): Heartbeat jede Minute; die Läufe der dorthin verlegten Loops
    # melden sich unter ihrem eigenen Namen (service job-worker), PDF-Aufträge über die Prüfung
    # render_queue in /admin/system.
    JobDefinition(
        name="job_worker",
        kind="worker",
        service="job-worker",
        category="documents",
        interval_seconds=None,
        max_silence_seconds=5 * 60,
    ),
    JobDefinition(
        name="photo_analysis_worker",
        kind="worker",
        service="photo-analysis-worker",
        category="photo_analysis",
        interval_seconds=None,
        max_silence_seconds=5 * 60,
    ),
)

# Läufe des Backup-Workers - nur registriert, wenn das Borg-Backup eingerichtet ist (sonst
# meldete die Übersicht sie als "nie gelaufen").
_BACKUP_RUN_JOBS: tuple[JobDefinition, ...] = (
    JobDefinition(name="backup_run", kind="worker", service="backup-worker", category="backup",
                  interval_seconds=6 * 60 * 60, max_silence_seconds=7 * 24 * 60 * 60),
    JobDefinition(name="backup_retention", kind="worker", service="backup-worker", category="backup",
                  interval_seconds=24 * 60 * 60, max_silence_seconds=7 * 24 * 60 * 60),
    JobDefinition(name="backup_verify", kind="worker", service="backup-worker", category="backup",
                  interval_seconds=7 * 24 * 60 * 60, max_silence_seconds=21 * 24 * 60 * 60),
    JobDefinition(name="backup_restore_test", kind="worker", service="backup-worker", category="backup",
                  interval_seconds=30 * 24 * 60 * 60, max_silence_seconds=75 * 24 * 60 * 60),
    # Kopie des Löschjournals ins Borg-Repository (app/backup/erasure_export.py): alle 15 Minuten
    # geprüft, geschrieben nur bei Änderung und nach jedem Backup. Während eines langen Backups oder
    # Restores wartet der Schritt (ein Schreiber am Repository) - darum die grosszügige Frist.
    JobDefinition(name="erasure_journal_export", kind="worker", service="backup-worker", category="backup",
                  interval_seconds=15 * 60, max_silence_seconds=24 * 60 * 60, keep_history=False),
)

# Bisherige Host-Cronjobs (scripts/backup_db.sh, scripts/backup_storage.sh): nur registriert,
# solange das Borg-Backup nicht aktiv ist - danach verweigern die Skripte den Lauf (Umstellung
# siehe RUNBOOK) und dürfen nicht als "überfällig" alarmieren.
_BORG_BACKUP_ENABLED = os.environ.get("BACKUP_ENABLED", "").strip().lower() in ("1", "true", "yes", "on")
if _BORG_BACKUP_ENABLED:
    JOB_DEFINITIONS += _BACKUP_RUN_JOBS
else:
    JOB_DEFINITIONS += (
        JobDefinition(
            name="backup_db",
            kind="host_cron",
            service="host",
            category="backup",
            interval_seconds=24 * 60 * 60,
            max_silence_seconds=26 * 60 * 60,
        ),
        # Objekt-Backup der aktiven Speichergeneration nach dem DB-Backup (scripts/backup_storage.sh).
        JobDefinition(
            name="backup_storage",
            kind="host_cron",
            service="host",
            category="backup",
            interval_seconds=24 * 60 * 60,
            max_silence_seconds=26 * 60 * 60,
        ),
    )

JOBS_BY_NAME: dict[str, JobDefinition] = {job.name: job for job in JOB_DEFINITIONS}
assert len(JOBS_BY_NAME) == len(JOB_DEFINITIONS), "duplicate job name in JOB_DEFINITIONS"

# Von Hand anstossbar sind nur Loops mit Advisory-Lock (sonst gäbe es niemanden, der die Anforderung abholt).
_bad_manual = [job.name for job in JOB_DEFINITIONS if job.manual and (job.kind != "loop" or job.name not in BACKGROUND_LOCK_IDS)]
assert not _bad_manual, f"manual=True only for backend loops: {_bad_manual}"
MANUAL_JOB_NAMES: frozenset[str] = frozenset(job.name for job in JOB_DEFINITIONS if job.manual)

_missing_loops = set(BACKGROUND_LOCK_IDS) - {job.name for job in JOB_DEFINITIONS if job.service in ("backend", "job-worker")}
assert not _missing_loops, f"BACKGROUND_LOCK_IDS has loop(s) without a JOB_DEFINITIONS entry: {sorted(_missing_loops)}"
