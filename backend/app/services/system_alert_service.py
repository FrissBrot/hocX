"""Leitet aus Systemstatus-Snapshot und Job-Übersicht die aktuellen Probleme ab und
benachrichtigt per ntfy bei Statuswechseln: neu (nach einer Karenzzeit), verschärft
(warning -> critical), weiterhin offen (Erinnerung) und behoben.

Die Karenzzeit (NOTIFY_GRACE) verhindert Alarme durch Deploys: Container sind beim Neuerstellen
kurz weg oder "starting" - ein Problem wird erst gemeldet, wenn es mehrere Durchläufe übersteht.
Probleme, die vorher wieder verschwinden, hinterlassen weder Nachricht noch Ereignis.

Problem-Schlüssel sind "<quelle>:<subjekt>[:<zusatz>]" (z. B. "job:export_cleanup",
"container:backend:restarts"); Titel und Text sind deutsch und gehen so an ntfy. Die Admin-
Oberfläche übersetzt dagegen anhand von source/subject/reason."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.error_log import record_system_error
from app.core.job_registry import JOBS_BY_NAME
from app.models import SystemAlertState, SystemHealthEvent
from app.schemas.admin import JobStatusOverview, SystemHealthSnapshot, SystemProblemRead
from app.services import ntfy_client, system_health_service
from app.services.admin_job_status_service import AdminJobStatusService
from app.services.notification_settings_service import NotificationSettingsService

_logger = logging.getLogger(__name__)

NOTIFY_GRACE = timedelta(seconds=90)
# Eine fehlschlagende DB-Prüfung erst melden, wenn sie anhält (einzelne Lock-Timeouts sind Rauschen).
CHECK_FAILED_GRACE = timedelta(minutes=15)
RESTART_LOOP_WINDOW = timedelta(minutes=15)
RESTART_LOOP_COUNT = 3
# Ein Loop, der nie gemeldet hat, ist direkt nach dem Start normal (erster Tick läuft noch).
NEVER_RUN_GRACE = timedelta(minutes=30)
# Mehr gleichzeitige Meldungen werden zu einer Sammelnachricht zusammengefasst (z. B. nach dem
# ersten Aktivieren oder wenn der ganze Host hängt).
MAX_INDIVIDUAL_MESSAGES = 5
CONTAINER_STARTING_GRACE = timedelta(minutes=10)

_PROCESS_STARTED_AT = datetime.now(timezone.utc)
_SEVERITY_RANK = {"warning": 1, "critical": 2}
_PRIORITY = {"critical": 4, "warning": 3, "resolved": 2}
_TAGS = {"critical": ["rotating_light"], "warning": ["warning"], "resolved": ["white_check_mark"]}

_CONTAINER_REASONS_DE = {
    "not_running": "läuft nicht",
    "unhealthy": "ist unhealthy",
    "oom_killed": "wurde wegen Speichermangel beendet",
    "starting": "kommt nicht aus dem Start heraus",
    "memory_high": "hat fast keinen Speicher mehr",
    "memory_critical": "steht kurz vor dem Speicher-Limit (OOM droht)",
}
_CHECK_TITLES_DE = {
    "postgres": "Datenbank (Postgres)",
    "redis": "Redis",
    "clamav": "Virenscanner (ClamAV)",
    "clamav_signatures": "Virensignaturen",
    "storage": "Speicherplatz",
    "error_rate": "Fehlerrate",
    "scan_backlog": "Virenprüfung im Rückstand",
    "orphaned_files": "Verwaiste Dateien",
    "tenant_offboarding": "Offboarding",
    "admin_passkeys": "Admin-Passkeys",
    "admin_without_passkey": "Plattform-Admin-Konten ohne Passkey",
    "subprocessors": "Beigezogene Dienstleister",
    "subprocessor_notice": "Beigezogene Dienstleister: Information der Organisationen",
    "captcha_endpoint": "Captcha-Endpunkt",
    "security": "Sicherheitsereignisse",
    "auth_protection": "Anmeldeschutz",
    "password_leak": "Leak-Prüfung neuer Passwörter",
    "geoip": "Länder-Geolocation",
    "rls_unscoped": "Abfragen ohne Mandantenkontext (Messung)",
    "session_binding": "Gerätegebundene Sitzungen (DBSC)",
    "log_chain": "Hash-Kette der Sicherheitsprotokolle",
    "log_offsite": "Offsite-Kopie der Siegel",
    "parser_network": "Netz der Parser-Worker",
    "parser_service": "Parser-Dienst (Bilder und Dokumente)",
    "traefik_files": "Traefik-Konfigurationsdateien",
    "traefik_routing": "Routing-Datei der Mandanten-Domains",
    "photo_queue": "Bildanalyse-Warteschlange",
    "document_queue": "Dokumentverarbeitung",
    "runtime": "Auslastung der Dienstprozesse",
    "collaboration": "Live-Zusammenarbeit",
    "overload": "Überlast-Schutz",
    "render_queue": "PDF-Aufträge",
    "video_queue": "Video-Warteschlange",
    "photo_display_cache": "Cache der Foto-Ansichten",
    "cloud_import": "Cloud-Import",
    "document_verification": "Öffentliche Prüfseite",
    "claude_connector": "Claude-Connector",
    "object_storage": "Dateispeicher",
    "storage_migration": "Storage-Migration",
    "deploy_maintenance": "Wartungsmodus des Updates",
    "local_s3": "Lokales S3 (Garage)",
    "backup": "Backup",
    "backup_repository": "Backup-Repository (Storage Box)",
    "backup_verification": "Backup-Prüfungen",
    "backup_targets": "Weitere Backup-Ziele",
    "email": "E-Mail-Versand",
    "alert_channel": "Alarmkanal (ntfy, Überwachung von aussen)",
    "container_oom": "Container wegen Speichermangel beendet",
    "domain_certs": "Zertifikate eigener Domains",
    "mail_domain": "Mail-Domain (SPF, DKIM, DMARC, CAA)",
}
# Titel, wenn die Prüfung lief, aber einen Schwellwert reisst (sonst "<Name> nicht erreichbar").
_CHECK_PROBLEM_TITLES_DE = {
    "postgres": "Datenbank langsam oder ausgelastet",
    "redis": "Redis-Speicher fast voll",
    "clamav_signatures": "Virensignaturen veraltet",
    "storage": "Speicherplatz knapp",
    "error_rate": "Viele Einträge im Fehlerprotokoll",
    "domain_certs": "Zertifikat einer eigenen Domain läuft ab",
    "mail_domain": "DNS-Einträge der Mail-Domain unvollständig",
    "container_oom": "Container wurde wegen Speichermangel beendet (OOM)",
    "scan_backlog": "Virenprüfung im Rückstand",
    "orphaned_files": "Verwaiste Dateien im Speicher",
    "tenant_offboarding": "Mandanten nach Vertragsende noch nicht gelöscht",
    "admin_passkeys": "Admin-Passkey gesperrt (Zähler zurückgelaufen, möglicher Klon)",
    "admin_without_passkey": "Aktives Plattform-Admin-Konto ohne Passkey",
    "subprocessors": "Liste der beigezogenen Dienstleister ist leer",
    "subprocessor_notice": "Beigezogene Dienstleister geändert, Organisationen noch nicht informiert",
    "captcha_endpoint": "Captcha-Endpunkt nicht erreichbar",
    "security": "Auffällige Sicherheitsereignisse",
    "auth_protection": "Anmeldeschutz gestört oder Redis fast voll",
    "password_leak": "Neue Passwörter ohne Leak-Prüfung angenommen",
    "geoip": "Länder-Geolocation gestört",
    "rls_unscoped": "Mandantentrennung: Rückfall «open» aktiv bzw. Messung gestört",
    "session_binding": "Gerätebindung der Sitzungen ausgeschaltet bzw. Messung gestört",
    "log_chain": "Sicherheitsprotokolle: Hash-Kette gebrochen bzw. Versiegelung im Rückstand",
    "log_offsite": "Offsite-Kopie der Siegel: Abweichung, Fehler oder Rückstand",
    "parser_network": "Parser-Worker erreichen das externe S3 nicht",
    "parser_service": "Parser-Dienst ohne volle Sandbox oder im Inline-Modus",
    "traefik_files": "Unbekannte Datei im Traefik-Dateiprovider",
    "traefik_routing": "Routing-Datei veraltet",
    "photo_queue": "Bildanalyse-Warteschlange staut sich",
    "document_queue": "Dokumentverarbeitung staut sich oder scheitert",
    "runtime": "Dienstprozesse blockiert oder ausgelastet",
    "collaboration": "Live-Ereignisse gehen verloren",
    "overload": "Überlast: neue Nutzer werden abgewiesen",
    "render_queue": "PDF-Aufträge stauen sich oder scheitern",
    "video_queue": "Videos stauen sich in der Verarbeitung",
    "photo_display_cache": "Cache der Foto-Ansichten über der Obergrenze",
    "cloud_import": "Cloud-Import: Client-Secret läuft ab oder Importe hängen",
    "document_verification": "Öffentliche Prüfseite langsam",
    "claude_connector": "Claude-Zugriff: auffällige Abrufe",
    "object_storage": "Dateispeicher nicht erreichbar",
    "storage_migration": "Storage-Migration braucht Aufmerksamkeit",
    "deploy_maintenance": "Wartungsmodus eines Updates ist noch aktiv",
    "local_s3": "Lokales S3 (Garage) nicht auswertbar",
    "backup": "Backup überfällig oder nicht eingerichtet",
    "backup_repository": "Backup-Repository gestört oder voll",
    "backup_verification": "Backup-Prüfung oder Restore-Test überfällig",
    "backup_targets": "Ein weiteres Backup-Ziel ist gestört oder überfällig",
    "email": "E-Mail-Versand gestört",
    "alert_channel": "Alarme kommen nicht an",
}
# E-Mail-Versand (Problem «email:smtp:<reason>», notifications/delivery_status.py): Titel je Fehlerklasse
_EMAIL_REASONS_DE = {
    "connection": "E-Mail-Versand gestört: SMTP-Server nicht erreichbar",
    "timeout": "E-Mail-Versand gestört: SMTP-Server antwortet nicht",
    "tls": "E-Mail-Versand gestört: TLS-Verbindung zum SMTP-Server scheitert",
    "auth": "E-Mail-Versand gestört: Anmeldung am SMTP-Server abgelehnt",
    "sender_rejected": "E-Mail-Versand gestört: Absenderadresse abgelehnt",
    "recipient_rejected": "E-Mail-Versand: SMTP-Server lehnt Empfänger ab",
    "message_rejected": "E-Mail-Versand: SMTP-Server lehnt einzelne Mails ab",
    "rejected": "E-Mail-Versand gestört: SMTP-Server lehnt Mails ab",
    "other": "E-Mail-Versand gestört",
}
_JOB_REASONS_DE = {
    "failing": "ist fehlgeschlagen",
    "overdue": "ist überfällig",
    "never_run": "ist noch nie gelaufen",
}


_TZ = ZoneInfo("Europe/Zurich")


def format_local(value: datetime) -> str:
    """Zeitpunkt für ntfy-/Ereignistexte in Schweizer Zeit (statt UTC zum Selbst-Umrechnen)."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(_TZ).strftime("%d.%m.%Y %H:%M")


def _instance_label() -> str:
    return f"hocX {settings.traefik_domain}" if settings.traefik_domain else "hocX"


def _problem(key: str, source: str, subject: str, reason: str, severity: str, title: str, message: str) -> SystemProblemRead:
    return SystemProblemRead(key=key, source=source, subject=subject, reason=reason, severity=severity, title=title, message=message)


def _de(value) -> str:
    """Zahl mit deutschem Dezimalkomma für ntfy-Texte (5.8 -> "5,8")."""
    return str(value).replace(".", ",") if isinstance(value, float) else str(value)


def _check_message(check) -> str:
    if check.error:
        return f"Prüfung fehlgeschlagen: {check.error}"
    params = {key: _de(value) for key, value in check.params.items()}
    match check.key:
        case "postgres":
            return f"Antwortzeit {params.get('latencyMs')} ms, {params.get('connections')}/{params.get('maxConnections')} Verbindungen."
        case "redis":
            return f"Antwortzeit {params.get('latencyMs')} ms, {params.get('usedMb')} MB belegt."
        case "clamav_signatures":
            return f"Signaturen sind {params.get('ageHours')} Stunden alt (Version {params.get('signatureVersion')}) - freshclam prüfen."
        case "storage":
            return f"Nur noch {params.get('freePercent')} % frei ({params.get('freeGb')} von {params.get('totalGb')} GB)."
        case "mail_domain":
            return (
                f"Domain {params.get('domain')}: {params.get('missing')} fehlt oder ist ungültig - Mails können im Spam landen "
                "oder gefälscht werden. DNS prüfen (RUNBOOK 40, Mail-Domain absichern)."
            )
        case "domain_certs":
            return f"{params.get('expired')} Zertifikat(e) abgelaufen, {params.get('expiring')} laufen in weniger als {params.get('days')} Tagen ab - Admin › Domains prüfen."
        case "error_rate":
            return f"{params.get('lastHour')} Fehler in der letzten Stunde, {params.get('lastDay')} in 24 Stunden - siehe Fehlerprotokoll."
        case "scan_backlog":
            return f"{params.get('count')} Dateien warten seit über einer Stunde auf die Virenprüfung."
        case "security":
            parts = []
            if params.get("failedLogins"):
                parts.append(f"{params.get('failedLogins')} fehlgeschlagene Anmeldungen in 15 Minuten (höchstens {params.get('maxPerAccount')} je Konto)")
            if params.get("exports"):
                parts.append(f"{params.get('exports')} Exporte in der letzten Stunde")
            if params.get("restores"):
                parts.append(f"{params.get('restores')} Restore(s) in 24 Stunden")
            if params.get("adminChanges"):
                parts.append(f"{params.get('adminChanges')} Änderungen an Admin-Konten oder MFA in 24 Stunden")
            if params.get("adminLogins"):
                parts.append(f"{params.get('adminLogins')} Plattform-Anmeldungen in der letzten Stunde")
            return "; ".join(parts) + " - siehe Adminportal, Audit-Log."
        case "auth_protection":
            parts = []
            if params.get("limiterErrors") not in (None, "0"):
                parts.append(f"{params.get('limiterErrors')} Ausfälle des Rate-Limiters in 5 Minuten (unbekannte Geräte werden abgewiesen)")
            parts.append(f"Redis zu {params.get('redisMemoryPercent')} % belegt")
            if params.get("lostEvents") not in (None, "0"):
                parts.append(f"{params.get('lostEvents')} Sicherheitsereignisse nicht gespeichert")
            if params.get("privateSourcePercent") not in (None, "0"):
                parts.append(f"{params.get('privateSourcePercent')} % der Anmeldungen mit privater Quelladresse (IPv6/docker-proxy oder trusted_proxy_cidrs prüfen)")
            return "; ".join(parts) + " - siehe RUNBOOK, Anmeldeschutz."
        case "password_leak":
            if params.get("state") == "missing":
                return "HIBP nicht erreichbar und lokale Leak-Liste fehlt - Image prüfen (backend/app/core/leaked_passwords.bin)."
            return (
                f"{params.get('unchecked')} neue Passwörter in 24 Stunden ungeprüft angenommen (HIBP nicht erreichbar, "
                "lokale Liste fehlt) - Netzwerk des Backends und Image prüfen."
            )
        case "geoip":
            return "GeoIP-Datenbank nicht lesbar - Job geoip_update prüfen."
        case "rls_unscoped":
            if params.get("mode") == "open":
                return (
                    "RLS-Schalter steht auf «open» (Notfall-Rückfall): Sessions ohne Kontext sehen alle Organisationen. "
                    "Ursache beheben und mit admin_cli rls-mode --set enforce zurückstellen (RUNBOOK «RLS fail-closed»)."
                )
            return "Zähler der Messung ohne Mandantenkontext nicht lesbar - Tabelle rls_unscoped_query prüfen (RUNBOOK «RLS fail-closed»)."
        case "session_binding":
            if params.get("mode") == "off":
                return (
                    "AUTH_DBSC=off: Sitzungen werden nicht an Geräte gebunden, ein gestohlenes Cookie genügt wieder. "
                    "Auf monitor bzw. enforce zurückstellen und deploy.sh ausführen (RUNBOOK «Gerätegebundene Sitzungen»)."
                )
            return "Messung der Gerätebindung nicht lesbar - Redis prüfen (RUNBOOK «Gerätegebundene Sitzungen»)."
        case "log_chain":
            if params.get("state") == "broken":
                return (
                    "Abweichung in der Hash-Kette von Audit-Log, Anmeldeereignissen oder Vorfall-Zeitleisten - Einträge wurden "
                    "möglicherweise direkt in der Datenbank geändert oder gelöscht. Vorfall prüfen (RUNBOOK «Hash-Kette»)."
                )
            return (
                f"Unversiegelte Einträge seit {params.get('unsealedMinutes')} Minuten - Job log_chain_seal prüfen "
                "(RUNBOOK «Hash-Kette»)."
            )
        case "log_offsite":
            state = params.get("state")
            if state == "mismatch":
                return (
                    "Die Offsite-Kopie der Siegel weicht von der Datenbank ab oder ihre Signatur ist ungültig - die Hash-Kette wurde "
                    "möglicherweise neu berechnet. Vorfall prüfen, log_offsite_cli verify ausführen (RUNBOOK «Hash-Kette»)."
                )
            if state == "branch":
                return "Nach einer Wiederherstellung weicht die Kette von der Offsite-Kopie ab (Zweig) - prüfen und log_offsite_cli verify ausführen (RUNBOOK «Hash-Kette»)."
            if state == "missing":
                return "Das zuletzt kopierte Objekt fehlt im Offsite-Ziel - Ziel und Aufbewahrung prüfen (RUNBOOK «Hash-Kette»)."
            if state == "error":
                return f"Offsite-Kopie der Siegel fehlgeschlagen ({params.get('error')}) - Ziel und Zugang in .env prüfen (RUNBOOK «Hash-Kette»)."
            return f"Siegel seit {params.get('behindMinutes')} Minuten nicht ausserhalb kopiert - Job log_offsite_export prüfen (RUNBOOK «Hash-Kette»)."
        case "parser_network":
            return (
                "Ein externes S3-Speicherprofil ist aktiv, aber Dokument-, Foto- und Video-Worker haben kein Internet - "
                "PARSER_NETWORK_INTERNAL=false in .env setzen und deploy.sh ausführen (RUNBOOK «Netze»)."
            )
        case "parser_service":
            if params.get("state") == "inline":
                return "Das Backend dekodiert Uploads im eigenen Prozess (PARSER_MODE=inline) - nur für Test-Suiten; Konfiguration prüfen und deploy.sh ausführen."
            return (
                f"Parser-Dienst läuft ohne volle Sandbox (Landlock {params.get('landlock')}, seccomp {params.get('seccomp')}) - "
                "Kernel/Docker-Profil des Hosts prüfen (RUNBOOK «Parser-Dienst»)."
            )
        case "traefik_files":
            return (
                f"Unbekannte Dateien in infra/traefik/dynamic: {check.params.get('names')} - Herkunft prüfen (Backend kompromittiert?), "
                "Datei entfernen oder als TRAEFIK_HOST_DYNAMIC_FILES freigeben (RUNBOOK «Netze»)."
            )
        case "traefik_routing":
            return (
                f"infra/traefik/dynamic/tenant-domains.yml ist veraltet ({check.params.get('state')}, Besitzer uid "
                f"{check.params.get('owner')}, geändert vor {check.params.get('ageMinutes')} Minuten): Traefik routet die "
                "Mandanten-Domains nach einem Stand, der nicht vom Backend stammen muss - scripts/deploy.sh ausführen."
            )
        case "orphaned_files":
            return f"{params.get('count')} Dateien gehören zu nichts mehr (älter als 1 Tag) - Löschpfad prüfen, Bereinigung im Adminportal (Mandant → Bereinigen)."
        case "tenant_offboarding":
            return (
                f"{params.get('count')} Mandanten haben ihr Vertragsende vor über {params.get('days')} Tagen erreicht - "
                "Daten löschen (Adminportal → Mandanten)."
            )
        case "subprocessor_notice":
            return (
                "Die Liste der beigezogenen Dienstleister wurde seit der letzten Information geändert - im Adminportal "
                "unter Rechtliches «Organisationen informieren» auslösen (RUNBOOK Abschnitt 29.2)."
            )
        case "subprocessors":
            return (
                "Die öffentliche Liste der beigezogenen Dienstleister zeigt «wird ergänzt» - Liste im Adminportal "
                "unter Rechtliches eintragen (RUNBOOK Abschnitt 29.2)."
            )
        case "admin_passkeys":
            return (
                f"{params.get('count')} Admin-Passkey(s) gesperrt, weil der Zähler zurücklief - Schlüssel prüfen, "
                "danach python -m app.admin_cli reset-passkeys (RUNBOOK Abschnitt 22)."
            )
        case "admin_without_passkey":
            expired = (
                f" Bei {params.get('expired')} Konto/Konten ist die Frist für die Ersteinrichtung abgelaufen - Anmeldung erst nach "
                "neuer Freigabe (python -m app.admin_cli allow-passkey-setup)." if params.get("expired") not in (None, "0") else ""
            )
            return (
                f"{params.get('count')} aktive(s) Plattform-Admin-Konto/Konten seit über {params.get('hours')} Stunden ohne Passkey - "
                f"bis zur Ersteinrichtung (höchstens {params.get('setupHours')} Stunden ab Anlage bzw. Freigabe) genügt das Passwort allein. "
                "Jetzt anmelden und Passkey einrichten oder das Konto deaktivieren (Adminportal → Administratoren, RUNBOOK Abschnitt 22)."
                + expired
            )
        case "photo_queue":
            return f"{params.get('queued')} Aufträge warten, der älteste seit {params.get('oldestMinutes')} Minuten."
        case "document_queue":
            return (
                f"{params.get('queued')} Aufträge warten (ältester seit {params.get('oldestMinutes')} Minuten), "
                f"{params.get('failed')} in 24 h endgültig gescheitert - document-worker prüfen (docker compose logs document-worker)."
            )
        case "render_queue":
            return (
                f"{params.get('queued')} PDF-Aufträge warten (ältester seit {params.get('oldestMinutes')} Minuten), "
                f"{params.get('failed')} in 24 h gescheitert - job-worker prüfen (docker compose logs job-worker)."
            )
        case "video_queue":
            return (
                f"{params.get('queued')} Videos warten (ältestes seit {params.get('oldestMinutes')} Minuten), "
                f"{params.get('failed')} in 24 h nicht verarbeitbar - media-worker prüfen (docker compose logs media-worker)."
            )
        case "photo_display_cache":
            return (
                f"{params.get('usedMb')} von {params.get('maxMb')} MB belegt ({params.get('files')} Dateien) - "
                "Job photo_display_cache_cleanup unter /admin/jobs und das Volume storage-local/photo-display prüfen."
            )
        case "cloud_import":
            parts = []
            if params.get("secretMissing") not in (None, "0"):
                parts.append("Ablaufdatum des Client-Secrets fehlt oder ist ungültig (CLOUD_IMPORT_MS_CLIENT_SECRET_EXPIRES)")
            if params.get("secretKnown") not in (None, "0"):
                days = int(check.params.get("secretDays") or 0)
                when = "ist abgelaufen" if days < 0 else f"läuft in {days} Tagen ab"
                parts.append(f"Client-Secret {when} - neues Secret beim Anbieter erstellen (Microsoft Entra bzw. Google Cloud) (RUNBOOK «Cloud-Import einrichten»)")
            if int(check.params.get("stagedMb") or 0) > 20 * 1024:
                parts.append(f"{params.get('stagedMb')} MB heruntergeladene Import-Dateien warten auf die Verarbeitung - job-worker und Platte prüfen")
            if params.get("stalled") not in (None, "0"):
                parts.append(f"{params.get('stalled')} Importe seit über 30 Minuten ohne Fortschritt - job-worker prüfen")
            return "; ".join(parts) + "." if parts else "Siehe Systemstatus."
        case "runtime":
            return (
                f"Event-Loop bis {params.get('maxLagMs')} ms blockiert, DB-Pool bis {params.get('poolPeakPercent')} %, "
                f"Threadpool bis {params.get('threadPeakPercent')} % belegt, {params.get('poolTimeouts')} Pool-Zeitüberschreitungen "
                f"({params.get('instances')} Prozesse, letzte Minute) - Logs von backend/abgabebox-backend prüfen."
            )
        case "collaboration":
            return (
                f"{params.get('publishFailed')} Live-Ereignisse nicht gesendet, {params.get('reconnects')} Pub/Sub-Neuverbindungen "
                f"in der letzten Minute ({params.get('open')} offene Editoren) - Redis und Backend-Logs prüfen. "
                "Clients laden über die Revision nach, Daten gehen nicht verloren."
            )
        case "overload":
            return (
                f"{params.get('rejected')} Anfragen von {params.get('users')} neuen Nutzern aus {params.get('tenants')} Mandanten "
                f"in den letzten {params.get('minutes')} Minuten abgewiesen (Auslastung bis {params.get('pressurePercent')} %) - "
                "siehe Adminportal, System, Überlast."
            )
        case "document_verification":
            return f"Prüf-Endpoint der Abgabebox antwortet nach {params.get('latencyMs')} ms - abgabebox-backend und Datenbank prüfen."
        case "claude_connector":
            return (
                f"Letzte Stunde: {params.get('denied')} Ablehnungen, {params.get('limited')} Limitüberschreitungen, "
                f"{params.get('errors')} Fehler; {params.get('tokenReuse')} widerrufene Verbindungen wegen Token-Wiederverwendung (24 h); "
                f"{params.get('dailyLimit') or 0} Verbindungen haben heute ein Tageslimit erreicht "
                "- Adminportal, Claude-Zugriff, prüfen; im Notfall den globalen Schalter ausschalten."
            )
        case "object_storage":
            return "Der aktive Dateispeicher (S3) antwortet nicht - Uploads und Downloads schlagen fehl."
        case "backup":
            if params.get("code") == "disabled":
                return "Das Offsite-Backup (BorgBackup) ist nicht eingerichtet - siehe RUNBOOK, Abschnitt Backup."
            if params.get("code") == "configuration":
                return "Die Backup-Konfiguration ist ungültig - Logs des backup-worker prüfen."
            if params.get("code") == "schedule_disabled":
                return "Der automatische Backup-Zeitplan ist abgeschaltet - siehe Adminportal, Backups, Einstellungen."
            if params.get("state") == "never":
                return "Es gibt noch keine erfolgreiche Sicherung."
            return f"Letzte erfolgreiche Sicherung vor {params.get('hours')} Stunden - siehe Adminportal, Backups."
        case "backup_repository":
            if params.get("code") in ("capacity_low",):
                return f"Die Storage Box ist zu {params.get('usedPercent')} % belegt."
            if params.get("code") == "staging_low":
                return "Zu wenig lokaler Platz für den Datenbank-Dump des nächsten Backups."
            return f"Das Borg-Repository ist nicht erreichbar oder abgewiesen ({params.get('code')}) - Backups laufen nicht."
        case "backup_verification":
            return "Integritätsprüfung oder Restore-Test des Backups sind überfällig - siehe Adminportal, Backups."
        case "backup_targets":
            label = f"Ziel {params.get('target')}" + (f" ({params.get('name')})" if params.get("name") else "")
            if params.get("code") == "overdue":
                return f"{label}: letzte erfolgreiche Sicherung vor {params.get('hours')} Stunden - siehe Adminportal, Backups."
            return (f"{label}: {params.get('code')} - {params.get('failing')} von {params.get('count')} weiteren Zielen betroffen, "
                    "siehe Adminportal, Backups.")
        case "storage_migration":
            return f"{params.get('verified')} von {params.get('total')} Objekten geprüft, {params.get('dead')} dauerhaft fehlgeschlagen - siehe Adminportal, Storage."
        case "container_oom":
            return (
                f"{params.get('services')} hat in den letzten 24 Stunden wegen Speichermangel einen Prozess oder sich selbst verloren (Kernel-OOM bzw. Neustart) "
                f"({params.get('count')} Mal, zuletzt {params.get('lastAt')}). Speicher-Limit des Containers prüfen (docker-compose, mem_limit) "
                "und Auslastung im Adminportal › System ansehen."
            )
        case "deploy_maintenance":
            return (
                f"Das Wartungsfenster des Updates ist seit {params.get('minutes')} Minuten aktiv - hocX ist für alle Nutzer gesperrt. "
                "Deploy-Log prüfen; beenden: Adminportal → System → Wartung (Fenster «Update» freigeben) "
                "oder python -m app.maintenance_cli end-deploy (RUNBOOK Abschnitt 20)."
            )
        case "local_s3":
            return f"{params.get('objects')} Objekte, {params.get('gb')} GB - siehe Adminportal, Storage."
        case "email":
            return _email_message(check)
        case "alert_channel":
            return _alert_channel_message(check)
    return "Siehe Systemstatus."


def _alert_channel_message(check) -> str:
    params = check.params
    parts = []
    match params.get("state"):
        case "disabled":
            parts.append("ntfy ist nicht eingerichtet - Alarme erscheinen nur, wenn jemand den Systemstatus öffnet")
        case "undelivered":
            parts.append(
                f"{params.get('undelivered')} Meldungen seit bis zu {params.get('oldestMinutes')} Minuten nicht zugestellt "
                "(ntfy nimmt nichts an; nach 24 Stunden verfallen sie)"
            )
        case "failing":
            parts.append("der letzte Versand an ntfy ist gescheitert")
    if params.get("monitor") == "stale":
        parts.append(f"der Statusendpunkt wurde seit {params.get('pollMinutes')} Minuten nicht mehr abgefragt (Uptime Kuma aus oder mit altem Token?)")
    text = "; ".join(parts) or "Siehe Systemstatus"
    return text[:1].upper() + text[1:] + " - Adminportal → Benachrichtigungen prüfen und Testnachricht senden (RUNBOOK Abschnitt 12)."


def _email_message(check) -> str:
    params = check.params
    since = params.get("failingSince")
    success = params.get("lastSuccessAt")
    parts = [f"{params.get('failures')} Fehler in Folge" + (f" seit {format_local(datetime.fromisoformat(since))}" if since else "")]
    parts.append(f"letzter erfolgreicher Versand {format_local(datetime.fromisoformat(success))}" if success else "noch nie erfolgreich versendet")
    if params.get("state") == "failing":
        impact = "hocX kann keine Mails versenden: Anmeldungen, die einen Bestätigungscode per Mail brauchen, werden abgewiesen, Benachrichtigungen bleiben liegen."
    else:
        impact = (
            "Der Server lehnt mehrere Mails bzw. Empfängeradressen in Folge ab (Adressen, Grösse, Relay- und "
            "Absender-Einstellungen prüfen); Anmeldungen anderer sind nicht gesperrt."
        )
    return f"{'; '.join(parts)}. {impact} Adminportal → Einstellungen → Benachrichtigungen: SMTP-Einstellungen prüfen und Test-Mail senden."


def derive_problems(
    snapshot: SystemHealthSnapshot | None,
    jobs: JobStatusOverview,
    *,
    now: datetime,
    restart_counts: dict[str, int] | None = None,
    auth_threats: list | None = None,
) -> list[SystemProblemRead]:
    problems: list[SystemProblemRead] = []
    # Anmeldeschutz (app/auth_security/threats.py): je Regel und Pseudonym ein Problem
    for threat in auth_threats or []:
        problems.append(_problem(threat.key, "auth", threat.rule, threat.rule, threat.severity, threat.title, threat.message))

    if system_health_service.is_stale(snapshot, now):
        problems.append(_problem(
            "monitor:snapshot", "monitor", "snapshot", "stale", "critical",
            "Systemmonitoring liefert keine Daten",
            "Der Systemstatus wurde seit über drei Minuten nicht aktualisiert - der Monitoring-Loop im Backend hängt oder läuft nicht.",
        ))
    if snapshot is not None:
        if snapshot.docker_configured and not snapshot.docker_available:
            problems.append(_problem(
                "monitor:docker", "monitor", "docker", "unavailable", "warning",
                "Container-Status nicht verfügbar",
                f"docker-socket-proxy nicht erreichbar: {snapshot.docker_error}",
            ))
        for container in snapshot.containers:
            reasons = [
                reason for reason in container.reasons
                if not (reason == "starting" and container.started_at and now - container.started_at < CONTAINER_STARTING_GRACE)
            ]
            if not reasons:
                continue
            critical = [reason for reason in reasons if reason in ("not_running", "unhealthy", "oom_killed", "memory_critical")]
            reason = (critical or reasons)[0]
            detail = ""
            if reason == "not_running":
                detail = f" Status: {container.state}" + (f", Exit-Code {container.exit_code}." if container.exit_code is not None else ".")
            elif reason == "unhealthy" and container.health_output:
                detail = f" Letzter Healthcheck: {container.health_output[:200]}"
            elif reason in ("memory_high", "memory_critical") and (pressure := system_health_service.memory_pressure_bytes(container)) and container.memory_limit_bytes:
                # Nicht freigebbarer Speicher (ohne Page-Cache), wie die Warnung selbst
                detail = f" {round(pressure / container.memory_limit_bytes * 100)} % des Limits belegt (ohne Cache)."
            problems.append(_problem(
                f"container:{container.service}", "container", container.service, reason,
                "critical" if critical else "warning",
                f"Container {container.service} {_CONTAINER_REASONS_DE.get(reason, reason)}",
                f"{container.name}.{detail}".strip(),
            ))
        for service, count in (restart_counts or {}).items():
            if count >= RESTART_LOOP_COUNT:
                problems.append(_problem(
                    f"container:{service}:restarts", "container", service, "restart_loop", "critical",
                    f"Container {service} startet ständig neu",
                    f"{count} Neustarts in den letzten {int(RESTART_LOOP_WINDOW.total_seconds() // 60)} Minuten.",
                ))
        for check in snapshot.checks:
            if check.status == "unknown" and check.error:
                # Reine DB-Prüfung wirft (Bug, siehe system_health_service._run_check): früher
                # blieb sie still grau. Erst nach CHECK_FAILED_GRACE als Warnung melden.
                problems.append(_problem(
                    f"check:{check.key}", "check", check.key, "check_failed", "warning",
                    f"Prüfung {_CHECK_TITLES_DE.get(check.key, check.key)} schlägt fehl",
                    f"{_check_message(check)} - Details im Fehlerprotokoll.",
                ))
                continue
            if check.key == "email":
                # Eigener Schlüssel je Fehlerklasse (CLAUDE.md «Systemmonitoring»); «nicht
                # eingerichtet» (unknown ohne Fehler) bleibt bewusst ohne Alarm.
                if check.status in ("warning", "critical"):
                    reason = str(check.params.get("reason") or "other")
                    problems.append(_problem(
                        f"email:smtp:{reason}", "email", "smtp", reason, check.status,
                        _EMAIL_REASONS_DE.get(reason, _EMAIL_REASONS_DE["other"]), _check_message(check),
                    ))
                continue
            if check.status not in ("warning", "critical"):
                continue
            if check.key == "container_oom":
                # Steht der Container gerade selbst als «wegen Speichermangel beendet» da, meldet das
                # schon sein Container-Problem - nicht doppelt.
                flagged = {container.service for container in snapshot.containers if "oom_killed" in container.reasons}
                if {service.strip() for service in str(check.params.get("services") or "").split(",")} <= flagged:
                    continue
            problems.append(_problem(
                f"check:{check.key}", "check", check.key, "unreachable" if check.error else check.status, check.status,
                f"{_CHECK_TITLES_DE.get(check.key, check.key)} nicht erreichbar" if check.error
                else _CHECK_PROBLEM_TITLES_DE.get(check.key, _CHECK_TITLES_DE.get(check.key, check.key)),
                _check_message(check),
            ))

    for job in jobs.items:
        definition = JOBS_BY_NAME.get(job.name)
        if job.state == "failing":
            # Ein fehlgeschlagenes Backup, eine fehlgeschlagene Prüfung oder ein teilweises Backup
            # ist sofort kritisch - die Daten sind dann nicht sicher wiederherstellbar.
            critical_now = definition is not None and definition.category == "backup"
            severity = "critical" if critical_now or job.consecutive_failures >= 3 else "warning"
            message = f"{job.consecutive_failures} Fehlschläge in Folge. Letzter Fehler: {(job.last_error or '-')[:300]}"
        elif job.state == "overdue":
            severity = "critical" if definition and definition.category == "backup" else "warning"
            last = max((value for value in (job.last_finished_at, job.last_heartbeat_at) if value), default=None)
            message = f"Letztes Lebenszeichen: {format_local(last)}." if last else "Noch kein Lebenszeichen."
        elif job.state == "never_run" and definition and definition.kind in ("loop", "worker"):
            # Host-Cronjobs bewusst nicht: die sind registriert, bevor sie eingerichtet werden.
            # Die Schonfrist nach dem Start gilt nur für die erste Meldung (evaluate_and_notify) -
            # hier ausgeblendet, würde jeder Backend-Neustart ein offenes Problem kurz als
            # "behoben" melden und 30 min später erneut (2026-10-11 im Dev-Stack beobachtet).
            severity = "warning"
            message = "Seit dem Start des Backends kein einziger Lauf gemeldet."
        else:
            continue
        problems.append(_problem(
            f"job:{job.name}", "job", job.name, job.state, severity,
            f"Job {job.name} {_JOB_REASONS_DE[job.state]}",
            message,
        ))
    return problems


def recent_restart_counts(db: Session, now: datetime) -> dict[str, int]:
    rows = db.execute(
        select(SystemHealthEvent.subject, func.count())
        .where(SystemHealthEvent.kind == "container_restart", SystemHealthEvent.reason != system_health_service.OOM_PROCESS_EVENT_REASON,
               SystemHealthEvent.created_at >= now - RESTART_LOOP_WINDOW)
        .group_by(SystemHealthEvent.subject)
    ).all()
    return {subject.removeprefix("container:"): count for subject, count in rows}


def current_problems(db: Session, snapshot: SystemHealthSnapshot | None, *, now: datetime | None = None) -> list[SystemProblemRead]:
    """Live-Probleme mit first_seen_at aus system_alert_state (für Seite und Summary-Endpoint)."""
    now = now or datetime.now(timezone.utc)
    problems = derive_problems(
        snapshot, AdminJobStatusService().get_overview(db, now=now), now=now, restart_counts=recent_restart_counts(db, now),
        auth_threats=_auth_threats(db),
    )
    first_seen = {row.problem_key: row.first_seen_at for row in db.scalars(select(SystemAlertState))}
    return [problem.model_copy(update={"first_seen_at": first_seen.get(problem.key)}) for problem in problems]


_reported_threat_error: str | None = None


def _auth_threats(db: Session) -> list | None:
    """Alarmregeln des Anmeldeschutzes; ein Fehler darf die übrigen Alarme nicht verhindern (None =
    Erkennung fehlgeschlagen, derive_problems behandelt das wie keine Treffer)."""
    global _reported_threat_error
    from app.auth_security import threats

    try:
        result = threats.detect(db)
    except Exception as exc:  # noqa: BLE001 - Bug in einer Regel: gedrosselt ins Fehlerprotokoll
        db.rollback()
        error = f"{type(exc).__name__}: {exc}"[:500]
        if error != _reported_threat_error:
            _reported_threat_error = error
            record_system_error(db, exc=exc)
        return None
    _reported_threat_error = None
    return result


def _correlate_incidents(db: Session, auth_threats: list | None, now: datetime) -> None:
    """Alarmregeln zu Vorfällen bündeln (1.6, app/auth_security/incidents.py). Ist die Erkennung
    fehlgeschlagen (None), bleibt alles, wie es ist - sonst klängen alle Vorfälle scheinbar ab. Ein
    Fehler hier darf ntfy nicht verhindern und landet im Fehlerprotokoll."""
    if auth_threats is None:
        return
    from app.auth_security import incidents

    try:
        incidents.correlate(db, auth_threats, now=now)
    except Exception as exc:  # noqa: BLE001 - Monitor-Durchlauf muss weiterlaufen
        db.rollback()
        record_system_error(db, exc=exc)


def _click_path(source: str) -> str:
    if source == "auth":
        return "/admin/security/incidents"
    return "/admin/jobs" if source == "job" else "/admin/system"


def _event(kind: str, subject: str, reason: str | None, severity: str, title: str, message: str, now: datetime) -> SystemHealthEvent:
    return SystemHealthEvent(kind=kind, subject=subject, reason=reason, severity=severity, title=title, message=message, created_at=now, notified_at=None)


def evaluate_and_notify(db: Session, snapshot: SystemHealthSnapshot | None, *, now: datetime | None = None) -> None:
    """Probleme ableiten, Statuswechsel als Ereignis festhalten und per ntfy melden.

    Ein Ereignis gilt erst als gemeldet (notified_at), wenn ntfy es angenommen hat (Audit 08,
    2026-11): Ist ntfy kurz weg oder ausgeschaltet, bleibt es offen und wird bei einem späteren
    Durchlauf nachgesendet, solange es jünger als RESEND_WINDOW ist. Erinnerungen ("Weiterhin")
    verschieben last_notified_at ebenfalls erst nach erfolgreichem Versand."""
    now = now or datetime.now(timezone.utc)
    settings_service = NotificationSettingsService()
    notification_settings = settings_service.get_row(db)
    reminder = timedelta(hours=notification_settings.reminder_hours) if notification_settings.reminder_hours else None

    auth_threats = _auth_threats(db)
    problems = {problem.key: problem for problem in derive_problems(
        snapshot, AdminJobStatusService().get_overview(db, now=now), now=now, restart_counts=recent_restart_counts(db, now),
        auth_threats=auth_threats,
    )}
    states = {row.problem_key: row for row in db.scalars(select(SystemAlertState))}
    # Nachrichten mit Titelpräfix für die in diesem Durchlauf neu angelegten Ereignisse.
    fresh_messages: dict[int, ntfy_client.NtfyMessage] = {}
    fresh_events: list[tuple[SystemHealthEvent, ntfy_client.NtfyMessage]] = []
    reminders: list[tuple[SystemAlertState, ntfy_client.NtfyMessage]] = []

    for key, problem in problems.items():
        row = states.get(key)
        if row is None:
            row = SystemAlertState(
                problem_key=key, severity=problem.severity, reason=problem.reason, title=problem.title,
                message=problem.message, first_seen_at=now,
            )
            db.add(row)
        else:
            row.severity, row.reason, row.title, row.message = problem.severity, problem.reason, problem.title, problem.message

        prefix = None
        if row.notified_severity is None:
            grace_over = now - row.first_seen_at >= (CHECK_FAILED_GRACE if problem.reason == "check_failed" else NOTIFY_GRACE)
            if problem.reason == "never_run":
                # Direkt nach dem Start hat noch kein Loop getickt - erst melden, wenn er es in
                # der Schonfrist nicht geschafft hat.
                grace_over = grace_over and now - _PROCESS_STARTED_AT >= NEVER_RUN_GRACE
            if grace_over:
                prefix = ""
        elif _SEVERITY_RANK[problem.severity] > _SEVERITY_RANK[row.notified_severity]:
            prefix = "Verschärft: "
        elif reminder and row.last_notified_at and now - row.last_notified_at >= reminder:
            prefix = "Weiterhin: "
        if prefix is None:
            continue
        message = ntfy_client.NtfyMessage(
            title=f"[{_instance_label()}] {prefix}{problem.title}",
            message=problem.message,
            priority=_PRIORITY[problem.severity],
            tags=_TAGS[problem.severity],
            click=_click_path(problem.source),
        )
        if prefix == "Weiterhin: ":
            reminders.append((row, message))
            continue
        # notified_severity heisst "Statuswechsel als Ereignis erfasst" - die Zustellung selbst
        # verfolgt das Ereignis (notified_at), damit ein Ausfall nicht zu doppelten Ereignissen führt.
        row.notified_severity = problem.severity
        row.last_notified_at = now
        fresh_events.append((_event("problem", key, problem.reason, problem.severity, problem.title, problem.message, now), message))

    for key, row in states.items():
        if key in problems:
            continue
        if row.notified_severity is not None:
            fresh_events.append((
                _event("resolved", key, row.reason, "info", f"Behoben: {row.title}", row.message, now),
                ntfy_client.NtfyMessage(
                    title=f"[{_instance_label()}] Behoben: {row.title}",
                    message=f"Seit {format_local(row.first_seen_at)} offen gewesen.",
                    priority=_PRIORITY["resolved"],
                    tags=_TAGS["resolved"],
                    click=_click_path(key.split(":", 1)[0]),
                ),
            ))
        db.execute(delete(SystemAlertState).where(SystemAlertState.problem_key == key))

    for event, message in fresh_events:
        db.add(event)
    db.flush()
    for event, message in fresh_events:
        fresh_messages[event.id] = message
    db.commit()
    _correlate_incidents(db, auth_threats, now)

    if not notification_settings.ntfy_enabled:
        return
    pending = list(db.scalars(
        select(SystemHealthEvent)
        .where(
            SystemHealthEvent.kind.in_(_NOTIFIED_EVENT_KINDS),
            SystemHealthEvent.notified_at.is_(None),
            SystemHealthEvent.created_at >= now - RESEND_WINDOW,
        )
        .order_by(SystemHealthEvent.created_at, SystemHealthEvent.id)
    ))
    outgoing: list[_Outgoing] = [
        (fresh_messages.get(event.id) or _event_message(event), [event], []) for event in pending
    ]
    outgoing.extend((message, [], [row]) for row, message in reminders)
    if not outgoing:
        _maybe_send_heartbeat(db, settings_service, notification_settings, now=now)
        return
    _send_all(db, settings_service, outgoing, now=now)
    db.commit()


# Nach einem gescheiterten Lebenszeichen frühestens so spät erneut versuchen (sonst alle 30 s)
HEARTBEAT_RETRY = timedelta(hours=1)


def _maybe_send_heartbeat(db: Session, settings_service: NotificationSettingsService, row, *, now: datetime) -> None:
    """Lebenszeichen (1.9.1, Security-Audit D-02): war der Kanal ``alert_heartbeat_days`` lang still,
    geht eine Nachricht mit niedriger Priorität raus. Bleibt sie aus, merkt es die Person am Handy;
    scheitert der Versand, zeigt der Check alert_channel das. Nur für einen Kanal, der schon einmal
    zugestellt hat (Testnachricht beim Einrichten) - sonst gibt es nichts zu überwachen."""
    days = settings.alert_heartbeat_days
    if days <= 0 or row.last_sent_at is None or now - row.last_sent_at < timedelta(days=days):
        return
    if row.last_send_error_at is not None and now - row.last_send_error_at < HEARTBEAT_RETRY:
        return
    message = ntfy_client.NtfyMessage(
        title=f"[{_instance_label()}] Lebenszeichen der Überwachung",
        message=f"Seit {days} Tagen keine Meldung - die Überwachung läuft und dieser Kanal ist erreichbar. Keine Aktion nötig.",
        priority=2,
        tags=["heartbeat"],
        click="/admin/system",
    )
    previous_error = row.last_send_error
    try:
        settings_service.send(db, message)
    except ntfy_client.NtfyError as exc:
        _logger.warning("ntfy-Lebenszeichen fehlgeschlagen: %s", exc)
        # wie _send_all: nur bei neuer Ursache ins Fehlerprotokoll
        if str(exc)[:500] != previous_error:
            record_system_error(db, exc=exc)


NOTIFIED_EVENT_KINDS = ("problem", "resolved", "container_restart")
_NOTIFIED_EVENT_KINDS = NOTIFIED_EVENT_KINDS
# Wie lange ein nicht zugestelltes Ereignis nachgesendet wird (danach wäre es nur noch Lärm).
RESEND_WINDOW = timedelta(hours=24)


def _event_message(event: SystemHealthEvent) -> ntfy_client.NtfyMessage:
    """Nachricht für ein Ereignis aus einem früheren Durchlauf (Nachsenden, Container-Neustart)."""
    if event.kind == "container_restart":
        return ntfy_client.NtfyMessage(
            title=f"[{_instance_label()}] {event.title}", message=event.message,
            priority=_PRIORITY["warning"], tags=["arrows_counterclockwise"], click="/admin/system",
        )
    tone = "resolved" if event.kind == "resolved" else (event.severity if event.severity in _TAGS else "warning")
    return ntfy_client.NtfyMessage(
        title=f"[{_instance_label()}] {event.title}",
        message=event.message,
        priority=_PRIORITY[tone],
        tags=_TAGS[tone],
        click=_click_path(event.subject.split(":", 1)[0]),
    )


_Outgoing = tuple[ntfy_client.NtfyMessage, list[SystemHealthEvent], list[SystemAlertState]]


def _mark_delivered(items: list[_Outgoing], now: datetime) -> None:
    for _message, events, rows in items:
        for event in events:
            event.notified_at = now
        for row in rows:
            row.last_notified_at = now


def _send_all(db: Session, settings_service: NotificationSettingsService, items: list[_Outgoing], *, now: datetime) -> bool:
    """Sendet die Nachrichten und markiert jede erst nach erfolgreichem Versand als zugestellt.
    Beim ersten Fehler wird abgebrochen (ntfy ist dann meist ganz weg); der Rest folgt beim
    nächsten Durchlauf. True nur, wenn alles angenommen wurde."""
    batches: list[tuple[ntfy_client.NtfyMessage, list[_Outgoing]]]
    if len(items) > MAX_INDIVIDUAL_MESSAGES:
        worst = max((message for message, _events, _rows in items), key=lambda message: message.priority)
        batches = [(ntfy_client.NtfyMessage(
            title=f"[{_instance_label()}] {len(items)} Statusänderungen",
            message="\n".join(f"• {message.title.split('] ', 1)[-1]}" for message, _events, _rows in items),
            priority=worst.priority,
            tags=worst.tags,
            click="/admin/system",
        ), items)]
    else:
        batches = [(item[0], [item]) for item in items]
    previous_error = settings_service.get_row(db).last_send_error
    for message, covered in batches:
        try:
            settings_service.send(db, message)
        except ntfy_client.NtfyError as exc:
            # Nur beim ersten Auftreten bzw. bei geänderter Ursache ins Fehlerprotokoll - sonst
            # schriebe ein ausgefallener ntfy-Server alle 30 s einen Eintrag. Der aktuelle Fehler
            # steht ohnehin auf der Einstellungsseite.
            if str(exc)[:500] != previous_error:
                record_system_error(db, exc=exc)
            _logger.warning("ntfy-Benachrichtigung fehlgeschlagen: %s", exc)
            return False
        _mark_delivered(covered, now)
        db.commit()
    return True


def run_monitor_tick(db: Session) -> None:
    """Task des Loops system_monitor (main.py): sammeln, speichern, auswerten, benachrichtigen."""
    snapshot = system_health_service.run_collection(db)
    evaluate_and_notify(db, snapshot)
    # Ressourcen-Verlauf für Betrieb/Analysen (Migration 0208), höchstens alle ~5 min.
    from app.services import metrics_rollup_service

    metrics_rollup_service.maybe_write_samples(db, snapshot)


def cleanup_old_events(db: Session, *, retention_days: int) -> dict:
    deleted = db.execute(
        delete(SystemHealthEvent).where(SystemHealthEvent.created_at < func.now() - timedelta(days=retention_days))
    ).rowcount
    db.commit()
    return {"deleted": deleted}
