"""Zentrales Register ALLER Postgres-Advisory-Lock-IDs (ein Ort, damit keine zwei Stellen dieselbe ID wählen).

Advisory Locks gelten datenbankweit, nicht pro Dienst oder Modul. Zwei Schlüsselräume:

- Zwei-Schlüssel-Locks ``pg_advisory_xact_lock(ns, key)`` (Namensraum + Mandant/Auftrag/...):
  ``LOCK_NAMESPACES`` (Namensräume 9091000xx).
- Ein-Schlüssel-Locks ``pg_advisory_xact_lock(id)``: ``BACKGROUND_LOCK_IDS`` (periodische Loops),
  ``EXTERNAL_LOCK_IDS`` (andere Dienste), ``RESERVED_LOCK_IDS`` (einmalige Locks) - 2026000xx.

Regeln (``scripts/check-lock-ids.py``, CI): keine doppelten Werte, keine Literal-Lock-IDs ausserhalb
dieser Datei. Neue ID: hier eintragen und die Konstante importieren. Bestehende Werte nie ändern -
sie sind im Betrieb gehalten bzw. in Migrationen und anderen Diensten fest verdrahtet.

Dienste mit eigenem Build-Kontext (abgabebox-backend) können dieses Modul nicht importieren; ihre
Kopien stehen in ``MIRRORED_CONSTANTS`` und werden vom Checker gegen die Werte hier geprüft.
"""

from __future__ import annotations

# --- Zwei-Schlüssel-Locks: Namensräume (Wert = erster Schlüssel, zweiter Schlüssel siehe Aufrufer) ---

# Upload-Entscheidungen je Mandant (services/upload_lock.py). BEWUSST EIN Lock für alles, was Speicher/
# Kontingent eines Mandanten beim Upload entscheidet: Galerie-Quota (upload_pipeline), Protokollbild-
# Quota (file_service), Dokumente und die öffentliche Abgabebox (abgabebox-backend/app/db.py) - sonst
# könnten zwei Uploads beide «unter Kontingent» sehen.
UPLOAD_LOCK_NAMESPACE = 909100001
SUBMISSION_ELEMENT_LOCK_NAMESPACE = 909100002  # Abgabe je Auftrag (submission_service, abgabebox-backend/repository.py)
PROTOCOL_NUMBERING_LOCK_NAMESPACE = 909100011  # Protokollnummern je Vorlage (protocol_service)
TASK_PACKAGE_SYNC_LOCK_NAMESPACE = 909100012  # Aufgabenpaket-Abgleich je Paket (task_package_service)
CYCLE_ASSIGNMENT_LOCK_NAMESPACE = 909100013  # Standard-Zyklus-Zuordnung je Mandant (event_cycle_service)
EXPORT_REQUEST_LOCK_NAMESPACE = 909100014  # Datenexport-Anfrage je Mandant (data_export/tenant)
TEMPLATE_ASSIGNMENT_LOCK_NAMESPACE = 909100015  # Standard-Zuweisung Dokumentvorlage (documents/template_service)
ASSIGNMENT_LOCK_NAMESPACE = 909100016  # erste Zuweisung je Mandant (documents/template_service)
LARGE_SCAN_LOCK_NAMESPACE = 909100020  # grosser Virenscan (scanner, auch abgabebox-backend/scanner)
FINE_TARIFF_LOCK_NAMESPACE = 909100024  # Bussentarife je Mandant (fine_tariff_service)
REGENERATE_LOCK_NAMESPACE = 909100030  # Traefik-Konfiguration neu erzeugen (traefik_config_service)
CAPS_LOCK_NAMESPACE = 909100031  # Obergrenzen Claude-Zugriff (claude_access/settings_service)
AUTO_ALBUM_LOCK_NAMESPACE = 909100040  # Auto-Alben je Mandant (photo_album_service)
# Geschäftsjahre anlegen/abschliessen (fiscal_year_service). Ab FB (1.18, Migration 1730) ist der
# zweite Schlüssel die BUCH-ID (vorher die Mandanten-ID): die SQL-Funktion hocx_fiscal_year_closed
# (0860, umgeschrieben in 1730) nimmt dieselbe Sperre geteilt je Buch, der Wert steht dort als Literal.
FISCAL_YEAR_LOCK_NAMESPACE = 909100074
TODO_REMINDER_LOCK_NAMESPACE = 909100075  # Tagesgrenze manueller Erinnerungen je Mandant (todo_reminder_service, 1.16)
# Kontenplan je Mandant (1.18 F1): der Trigger hocx_ledger_account_guard (Migration 1700) nimmt sie bei
# Gruppen-Änderungen, damit Zyklen/Tiefe auch unter Gleichzeitigkeit halten; der Wert steht dort als Literal.
LEDGER_CHART_LOCK_NAMESPACE = 909101700
# Buchungsnummer je Geschäftsjahr (1.18 F2): der Trigger hocx_ledger_entry_number (Migration 1710)
# nimmt sie je Mandant, damit zwei gleichzeitige Buchungen keine Lücke/Doppelung erzeugen; der Wert
# steht dort als Literal.
LEDGER_ENTRY_NUMBER_LOCK_NAMESPACE = 909101710
# Rechnungsnummer je Mandant (1.18 F4): der Trigger hocx_invoice_number (Migration 1740) nimmt sie
# je Mandant (nicht je Buch; Nummernkreis mandantenweit konsistent), damit zwei gleichzeitige
# Ausstellungen keine Lücke/Doppelung erzeugen; der Wert steht dort als Literal.
INVOICE_NUMBER_LOCK_NAMESPACE = 909101740
# Finanzarchiv-Auftrag je Mandant (1.18 Paket 7, services/data_export/finance_archive.py): request_archive
# prüft und legt unter pg_advisory_xact_lock(ns, tenant_id) an, damit nie zwei Archive je Mandant
# gleichzeitig entstehen. 909101930 nach der Migrationsnummer.
FINANCE_ARCHIVE_LOCK_NAMESPACE = 909101930
# Partnernummer je Mandant (1.19 GP1): der Trigger hocx_business_partner_number (Migration 1960) nimmt
# sie je Mandant, damit zwei gleichzeitige Anlagen keine Doppelung erzeugen; der Wert steht dort als Literal.
PARTNER_NUMBER_LOCK_NAMESPACE = 909101960
# Projektnummer je Mandant (1.19 P1): der Trigger hocx_project_number (Migration 2000_project_core) nimmt sie je
# Mandant, damit zwei gleichzeitige Anlagen keine Doppelung erzeugen; der Wert steht dort als Literal.
PROJECT_NUMBER_LOCK_NAMESPACE = 909102000
# Nummernkreis der Lieferantenrechnungen je Mandant (Migration 2100, Trigger hocx_supplier_invoice_number, 1.19 GP6)
SUPPLIER_INVOICE_NUMBER_LOCK_NAMESPACE = 909102090

LOCK_NAMESPACES: dict[str, int] = {
    "upload": UPLOAD_LOCK_NAMESPACE,
    "submission_element": SUBMISSION_ELEMENT_LOCK_NAMESPACE,
    "protocol_numbering": PROTOCOL_NUMBERING_LOCK_NAMESPACE,
    "task_package_sync": TASK_PACKAGE_SYNC_LOCK_NAMESPACE,
    "cycle_assignment": CYCLE_ASSIGNMENT_LOCK_NAMESPACE,
    "export_request": EXPORT_REQUEST_LOCK_NAMESPACE,
    "template_assignment": TEMPLATE_ASSIGNMENT_LOCK_NAMESPACE,
    "assignment": ASSIGNMENT_LOCK_NAMESPACE,
    "large_scan": LARGE_SCAN_LOCK_NAMESPACE,
    "fine_tariff": FINE_TARIFF_LOCK_NAMESPACE,
    "regenerate": REGENERATE_LOCK_NAMESPACE,
    "caps": CAPS_LOCK_NAMESPACE,
    "auto_album": AUTO_ALBUM_LOCK_NAMESPACE,
    "fiscal_year": FISCAL_YEAR_LOCK_NAMESPACE,
    "todo_reminder": TODO_REMINDER_LOCK_NAMESPACE,
    "ledger_chart": LEDGER_CHART_LOCK_NAMESPACE,
    "ledger_entry_number": LEDGER_ENTRY_NUMBER_LOCK_NAMESPACE,
    "invoice_number": INVOICE_NUMBER_LOCK_NAMESPACE,
    "finance_archive": FINANCE_ARCHIVE_LOCK_NAMESPACE,
    "partner_number": PARTNER_NUMBER_LOCK_NAMESPACE,
    "project_number": PROJECT_NUMBER_LOCK_NAMESPACE,
    "supplier_invoice_number": SUPPLIER_INVOICE_NUMBER_LOCK_NAMESPACE,
}

# --- Ein-Schlüssel-Locks ---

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
    # Anwesenheit pro Termin (1.16, Migration 1200_event_attendance, services/event_attendance_service.py):
    # Listen offener Termine nachführen. 202601200 nach der Migrationsnummer.
    "event_attendance_sync": 202601200,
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
    # Hash-Kette der Sicherheitsprotokolle (1.14, Migration 0950, services/log_chain_service.py):
    # Versiegeln und Prüfen mit eigenen IDs (eine volle Prüfung blockiert das Versiegeln nicht).
    "log_chain_seal": 202600950,
    "log_chain_verify": 202600951,
    # Offsite-Kopie der Siegel (1.20, Register TM-06, services/log_offsite_service.py): eigene ID,
    # damit ein langsames Ziel Versiegeln und Prüfen nicht aufhält. 202600952 neben den Ketten-IDs.
    "log_offsite_export": 202600952,
    # Prüfung «Mail-Domain» (1.15, services/mail_domain_check.py), ohne Migration: 202601150 nach der Version.
    "mail_domain_check": 202601150,
    # Rücksetzung durch den hocX-Support nach der Wartefrist (1.15, Migration 1090,
    # services/passkey_reset_service.py): 202601090 nach der Migrationsnummer.
    "mfa_support_reset": 202601090,
    # Kreise aus Listen (1.16, Migration 1160, services/circle_source_service.py): täglicher Abgleich
    # aller Quellen. 202601160 nach der Migrationsnummer.
    "circle_source_sync": 202601160,
    # KI-Assistent (1.16, Migration 1170, app/assistant/cleanup.py): Fragen ohne Inhalt nach 90 Tagen
    # löschen. 202601170 nach der Migrationsnummer.
    "assistant_cleanup": 202601170,
    # KI-Assistent B1 (1.17, Migration 1600, app/assistant/credits.py): hängende Reservierungen
    # freigeben, Monatsbudget/Notschalter, Monatswechsel. 202601600 nach der Migrationsnummer.
    "assistant_credits": 202601600,
    # KI-Assistent B2 (1.17, Migration 1640, app/assistant/reconcile.py): täglicher Abgleich der
    # Token-Summe mit /consumptions und der Modelltabelle mit /models. 202601640/202601641 nach der Migrationsnummer.
    "assistant_reconcile": 202601640,
    "assistant_models_check": 202601641,
    # Abschluss-Check (1.18, Migration 1690, app/services/close_check/review.py): tägliche Selbstkorrektur
    # der Regeln (zu oft ignoriert -> leiser -> aus). 202601690 nach der Migrationsnummer.
    "close_check_rule_review": 202601690,
    # Veröffentlichung folgt dem Zusammenhang (1.17, K9-O1, Migration 1430, services/publication.py):
    # nächtliche Prüfung aller Veröffentlichungen. 202601430 nach der Migrationsnummer.
    "publication_consistency": 202601430,
    # Verlauf der Kontaktdaten (1.17, P1, Migration 1500, services/person_contact_service.py): alte
    # Verlaufszeilen nach der Frist der Organisation löschen (nur mit gesetzter Frist). 202601500 nach der Migrationsnummer.
    "contact_history_purge": 202601500,
    # Zuweisungs-Journal (1.17, P3, Migration 1520, services/list_profile_service.py): nächtlicher
    # Abgleich der Profil-Listen und Funktions-Liste je Mandant. 202601520 nach der Migrationsnummer.
    "list_assignment_sync": 202601520,
    # Rechnungsversand (1.18 F4, Migration 1740, notifications/invoice_dispatch.py): schickt
    # ausstehende Rechnungs-E-Mails mit QR-PDF, rate-limitiert je Mandant. 202601740 nach der
    # Migrationsnummer.
    "finance_invoice_dispatch": 202601740,
    # Beitragslauf ausstellen (1.18 F5, Migration 1750, services/dues_service.py): arbeitet Läufe im
    # Status 'issuing' in 50er-Portionen ab und stellt je Zeile idempotent eine Rechnung aus; der Lock
    # verhindert, dass zwei Worker denselben Lauf gleichzeitig ausstellen (kein Doppelbon).
    # 202601750 nach der Migrationsnummer.
    "finance_dues_issue": 202601750,
    # Rechnungs-Erinnerungen (1.18 F6, Migration 1770, services/invoice_reminder_service.py): täglich
    # ab 06:00 Europe/Zurich je überfällige Rechnung und Stufe einen Vorschlag anlegen; im Auto-Modus
    # sofort über finance_invoice_dispatch versenden. 202601770 nach der Migrationsnummer.
    "finance_reminders": 202601770,
    # Finanzarchiv asynchron (1.18 Paket 7, Migration 1930, services/data_export/finance_archive.py):
    # baut bestellte Finanzarchive vor der Organisations-Löschung und löscht abgelaufene Dateien.
    # 202601930 nach der Migrationsnummer.
    "finance_archive_export": 202601930,
    # Projekt-Kostenstelle (1.19 P3, Migration 2030, services/project_finance_service.py): täglich die
    # Invarianten der Projekt-Kostenstelle je Mandant prüfen und melden, nie korrigieren. 202602030 nach der
    # Migrationsnummer.
    "finance_project_consistency": 202602030,
    # MWST-Ausweis (1.19 MW, Migration 2050, services/invoice_vat_service.py): täglich die MWST-Invarianten der
    # ausgestellten Rechnungen je Mandant prüfen und melden, nie korrigieren. 202602050 nach der Migrationsnummer.
    "finance_vat_consistency": 202602050,
    # Lieferantenrechnungen (1.19 GP6, Migration 2100, services/supplier_invoice_service.py): täglich die Invarianten der
    # Kreditoren (Zeilen, Vorsteuer, Zahlungen, Buchungen) je Mandant prüfen und melden, nie korrigieren.
    "finance_payables_consistency": 202602090,
    # Finanz-Altfehler (1.19, Migration 2190): Debitoren und Zahlungsbuchungen der Kundenrechnungen täglich prüfen, nie
    # korrigieren (services/invoice_integrity.py); Einmal-Job: offene Posten des Bestands nach Kassenbuch → doppelt
    # eröffnen (services/finance_open_items.py, Erledigt-Markierung finance_book.opening_due).
    "finance_receivables_consistency": 202602190,
    "finance_opening_backfill": 202602191,
    # Rückweg doppelt -> Kassenbuch (1.19, services/finance_method_back_service.py): täglich die Invariante «ab
    # cashbook_since keine Buchung der doppelten Buchhaltung, Stichtag = Jahresbeginn» melden, nie korrigieren.
    "finance_method_consistency": 202602391,
    # Erinnerungen an Sitzungen/Termine (1.19 D2, notifications/event_reminders.py): ab 07:00 Ortszeit
    # je Termin, Abstand und Zeitpunkt einmal. 202602250 nach der Migrationsnummer.
    "event_reminders": 202602250,
    # Ereignis-Outbox (1.20 K12, app/events/dispatch.py). 202603000 nach der Migrationsnummer.
    "domain_event_dispatch": 202603000,
    # Erinnerungen an Anfragen mit Entscheid (1.20 K12, notifications/approvals.py). 202603010 nach der Migrationsnummer.
    "approval_reminders": 202603010,
    # Vier-Augen-Anträge der Plattform-Admins verfallen lassen (1.20 RB3, Migration 3070)
    "admin_approval_expiry": 202603070,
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
    "startup_system_templates": 202600002,  # main.py::ensure_default_document_templates
    "startup_seed_data": 202600004,
    "startup_local_storage_profile": 202600021,
    "storage_worker_claim": 202600022,
    "storage_migration_create": 202600023,  # storage_migration_service.create_migration
    # Backup-Worker: genau ein Schreiber auf Repository und Inhaltsindex (app/workers/backup_worker.py).
    "backup_worker_repository": 202600024,
    "geo_import_apply": 202600063,  # SQL-Funktion hocx_geo_import_apply (Migration 0260)
    "cashflow_sync": 202600040,  # services/cashflow_service.py::SYNC_LOCK_ID
    "live_pair_check_report": 202600670,  # services/live_pair_check.py::REPORT_LOCK_ID (media-worker, 1.12)
    # Letzter aktiver Owner der Plattform-Admins (1.20, Migration 3060, Trigger hocx_platform_admin_last_owner)
    "platform_admin_last_owner": 202603060,
}

# Kopien in Diensten mit eigenem Build-Kontext (Datei -> {Konstante: Wert}); scripts/check-lock-ids.py
# prüft, dass sie mit dem Register übereinstimmen.
MIRRORED_CONSTANTS: dict[str, dict[str, int]] = {
    "abgabebox-backend/app/db.py": {"UPLOAD_LOCK_NAMESPACE": UPLOAD_LOCK_NAMESPACE},
    "abgabebox-backend/app/repository.py": {"SUBMISSION_ELEMENT_LOCK_NAMESPACE": SUBMISSION_ELEMENT_LOCK_NAMESPACE},
    # scanner.py wird von sync-objstore-client.sh nach abgabebox-backend kopiert und kann dieses Modul
    # deshalb nicht importieren: der Wert steht in beiden Dateien als Literal.
    "backend/app/scanner.py": {"LARGE_SCAN_LOCK_NAMESPACE": LARGE_SCAN_LOCK_NAMESPACE},
    "abgabebox-backend/app/scanner.py": {"LARGE_SCAN_LOCK_NAMESPACE": LARGE_SCAN_LOCK_NAMESPACE},
    "abgabebox-backend/app/main.py": {"QUARANTINE_CLEANUP_LOCK_ID": EXTERNAL_LOCK_IDS["abgabebox_quarantine_cleanup"]},
}

_ALL_LOCK_IDS = [*BACKGROUND_LOCK_IDS.values(), *EXTERNAL_LOCK_IDS.values(), *RESERVED_LOCK_IDS.values()]
assert len(_ALL_LOCK_IDS) == len(set(_ALL_LOCK_IDS)), "duplicate advisory lock id in BACKGROUND_LOCK_IDS/EXTERNAL_LOCK_IDS/RESERVED_LOCK_IDS"
assert len(LOCK_NAMESPACES) == len(set(LOCK_NAMESPACES.values())), "duplicate advisory lock namespace in LOCK_NAMESPACES"
assert not set(LOCK_NAMESPACES.values()) & set(_ALL_LOCK_IDS), "lock namespace collides with a single-key lock id"
