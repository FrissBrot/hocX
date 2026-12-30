"""Bedeutung der .env-Schlüssel für die Notfallmappe: wofür, was ohne verloren geht, Pflicht oder nicht.

Welche Schlüssel es gibt, steht NICHT hier, sondern kommt aus der Allowlist der Deploy-Skripte
(``app.core.recovery_kit_generated``, erzeugt von ``scripts/sync-recovery-kit-catalog.py``). Hier steht
nur, was ein Mensch beim Restore über einen Schlüssel wissen muss. Schlüssel ohne eigenen Eintrag
bekommen die Beschreibung ihrer Gruppe (Präfix); ``tests/test_recovery_kit.py`` verlangt für jeden
Schlüssel der Allowlist eine Gruppe und für jedes Geheimnis einen eigenen Eintrag.

Einträge für Schlüssel, die (noch) nicht in der Allowlist stehen, sind erlaubt (z. B. 1.9.1
``DATA_ENCRYPTION_KEY``/``CAMERA_SERIAL_KEY`` aus dem Paket «Secret-Rotation»): sie wirken erst, wenn
der Schlüssel nach dem Sync in ``ENV_KEYS`` auftaucht. Nur Standardbibliothek - die Skript-Tests
(scripts/tests/test_recovery_kit.sh) laden das Modul ohne Backend-Abhängigkeiten.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# Pflicht-Regeln, die das Skript auf dem Server selbst auswertet (Werte bleiben dort):
#   always            immer Pflicht
#   if_true:KEY       Pflicht, wenn KEY in der .env true ist
#   if_set:KEY        Pflicht, wenn KEY in der .env nicht leer ist
#   optional          leer erlaubt
REQUIRED_RULE = re.compile(r"^(always|optional|if_true:[A-Z][A-Z0-9_]*|if_set:[A-Z][A-Z0-9_]*)$")


@dataclass(frozen=True)
class KeyInfo:
    group: str
    secret: bool
    required: str
    purpose: str
    loss: str


@dataclass(frozen=True)
class Group:
    code: str
    pattern: re.Pattern[str]
    purpose: str
    loss: str


# Reihenfolge zählt: erster Treffer gewinnt.
GROUPS: tuple[Group, ...] = (
    Group("backup", re.compile(r"^(BACKUP_|HOCX_PRE_DEPLOY_BACKUP|HOCX_LEGACY_BACKUP|HOCX_REQUIRE_DUMP|OFFSITE_BACKUP_)"),
          "Offsite-Backup (Borg, Storage Box) und lokale Dumps", "Einstellung der Sicherung; ohne gilt der Standard"),
    Group("cloud_import", re.compile(r"^CLOUD_IMPORT_"), "Datei-Import aus Cloud-Diensten",
          "Einstellung des Datei-Imports; ohne gilt der Standard bzw. der Anbieter fehlt"),
    Group("claude", re.compile(r"^CLAUDE_"), "Claude-Connector (MCP)", "Einstellung des Connectors; ohne gilt der Standard"),
    Group("connections", re.compile(r"^(CONNECTIONS_|ECAMP3_|OPENHOLIDAYS_)"), "Externe Quellen (eCamp, Feiertage)",
          "Einstellung der externen Quellen; ohne gilt der Standard"),
    Group("security", re.compile(r"^(AUTH_|PASSWORD_|SECURITY_|ADMIN_|DATA_ENCRYPTION_|CAMERA_SERIAL_|EXPORT_ENCRYPTION_|GEOIP_|DEMO_TOTP)"),
          "Anmeldung, Sitzungen und Anmeldeschutz", "Schwellwert/Dauer; ohne gilt der Standard"),
    Group("domains", re.compile(r"^(TRAEFIK_|ACME_|CF_DNS_|NEXT_PUBLIC_API_URL|INTERNAL_API_URL|ROUTER_PREFIX|HOCX_APP_URL|HOCX_ADMIN_SOURCE|DOCUMENT_VERIFY_|HOCX_VERIFY_|HOCX_STATUS_PAGE)"),
          "Domains, TLS und Routing", "Adresse/Routing; ohne gilt der Standard oder der Dienst ist nicht erreichbar"),
    Group("abgabebox", re.compile(r"^ABGABEBOX_|^FRIENDLY_CAPTCHA_"), "Abgabebox (öffentliche Uploads) und Captcha",
          "Einstellung der Abgabebox; ohne gilt der Standard"),
    Group("storage", re.compile(r"^(GARAGE_|LOCAL_S3_|STORAGE_|HOCX_STORAGE_|PROTOCOL_IMAGE_|VIDEO_|GALLERY_)"),
          "Dateispeicher (lokales S3, Kontingente)", "Speicher-Einstellung; ohne gilt der Standard"),
    Group("database", re.compile(r"^(POSTGRES_|DATABASE_URL|APP_DATABASE_URL|APP_DB_|PHOTO_WORKER_D|GEO_D|CONNECTOR_D|DB_|REDIS_)"),
          "Datenbank, Rollen und Redis", "Verbindung/Pool; ohne gilt der Standard"),
    Group("release", re.compile(r"^(HOCX_|GHCR_)"), "Release, Images und Deploy", "Deploy-Einstellung; ohne gilt der Standard"),
    Group("operations", re.compile(r"^[A-Z]"), "Betriebsparameter (Intervalle, Lastgrenzen, Aufbewahrung)",
          "Betriebsparameter; ohne gilt der Standardwert, es geht nichts verloren"),
)


def _k(group: str, required: str, purpose: str, loss: str, *, secret: bool = False) -> KeyInfo:
    return KeyInfo(group=group, secret=secret, required=required, purpose=purpose, loss=loss)


_REGEN = "wird neu erzeugt; nichts geht verloren, deploy.sh setzt die Rollen-Passwörter neu"
_DB_ROLE = "Passwort einer Datenbankrolle; " + _REGEN

KEYS: dict[str, KeyInfo] = {
    # --- Release ------------------------------------------------------------------------------
    "HOCX_VERSION": _k("release", "always", "Image-Version dieser Installation",
                       "Restore braucht dieselbe oder eine neuere Version wie das Backup"),
    "HOCX_ENVIRONMENT": _k("release", "always", "Umgebung (production/test)", "deploy.sh bricht ohne passenden Wert ab"),
    "GHCR_NAMESPACE": _k("release", "always", "GitHub-/GHCR-Namespace der signierten Images", "keine Images ohne Namespace"),
    "HOCX_SIGNING_IDENTITY_REGEXP": _k("release", "optional", "erwartete Signatur-Identität der Images", "Standard aus deploy.sh"),
    # --- Datenbank ----------------------------------------------------------------------------
    "POSTGRES_DB": _k("database", "always", "Name der hocX-Datenbank", "Restore legt die Datenbank unter diesem Namen an"),
    "POSTGRES_USER": _k("database", "always", "Superuser der Datenbank", "Restore und Migrationen laufen als dieser Benutzer"),
    "POSTGRES_PASSWORD": _k("database", "always", "Passwort des Datenbank-Superusers", _REGEN, secret=True),
    "DATABASE_URL": _k("database", "always", "Verbindung des Superusers (Migrationen)", "aus POSTGRES_* neu zusammensetzbar", secret=True),
    "APP_DB_PASSWORD": _k("database", "always", "Laufzeitrolle hocx_app", _DB_ROLE, secret=True),
    "APP_DATABASE_URL": _k("database", "always", "Verbindung der Laufzeitrolle hocx_app", "aus APP_DB_PASSWORD neu zusammensetzbar", secret=True),
    "ABGABEBOX_DB_PASSWORD": _k("abgabebox", "always", "Laufzeitrolle hocx_abgabebox", _DB_ROLE, secret=True),
    "ABGABEBOX_DATABASE_URL": _k("abgabebox", "always", "Verbindung der Abgabebox", "aus ABGABEBOX_DB_PASSWORD neu zusammensetzbar", secret=True),
    "PHOTO_WORKER_DB_PASSWORD": _k("database", "always", "Laufzeitrolle hocx_photo_worker", _DB_ROLE, secret=True),
    "PHOTO_WORKER_DATABASE_URL": _k("database", "always", "Verbindung des Foto-Workers", "aus dem Passwort neu zusammensetzbar", secret=True),
    "GEO_DB_PASSWORD": _k("database", "always", "Import-Rolle hocx_geo (Ortsdaten)", _DB_ROLE, secret=True),
    "GEO_DATABASE_URL": _k("database", "always", "Verbindung des Ortsdaten-Imports", "aus dem Passwort neu zusammensetzbar", secret=True),
    "CONNECTOR_DB_PASSWORD": _k("database", "always", "Laufzeitrolle hocx_connector des Claude-Connectors (ab 1.9.1, nur lesend)", _DB_ROLE, secret=True),
    "CONNECTOR_DATABASE_URL": _k("database", "always", "Verbindung des Claude-Connectors", "aus dem Passwort neu zusammensetzbar", secret=True),
    "PLATFORM_ADMIN_DB_PASSWORD": _k("database", "always", "Laufzeitrolle hocx_platform_admin der Plattform-Konsole (ab 1.20)", _DB_ROLE, secret=True),
    "PLATFORM_ADMIN_DATABASE_URL": _k("database", "always", "Verbindung der Plattform-Konsole (Backend, nur /api/admin)", "aus dem Passwort neu zusammensetzbar", secret=True),
    "REDIS_PASSWORD": _k("database", "always", "Passwort von Redis (nur interner Cache)", "wird neu erzeugt, nichts geht verloren", secret=True),
    # --- Schlüssel, ohne die gesicherte Daten unlesbar werden ------------------------------------
    "AUTH_SECRET": _k("security", "always", "signiert Sitzungen der Mandanten-App",
                      "alle Personen müssen sich neu anmelden", secret=True),
    "AUTH_SECRET_PREVIOUS": _k("security", "optional", "bisheriger AUTH_SECRET während einer Rotation",
                               "nur laufende Sitzungen aus der Rotation", secret=True),
    "ADMIN_AUTH_SECRET": _k("security", "always", "signiert Admin-Sitzungen; bis 1.9.0 auch Schlüssel für Zwei-Faktor und gespeicherte Geheimnisse",
                            "bei Backups bis 1.9.0: Zwei-Faktor-Apps und gespeicherte Zugangsdaten unlesbar", secret=True),
    "ADMIN_AUTH_SECRET_PREVIOUS": _k("security", "optional", "bisheriger ADMIN_AUTH_SECRET während einer Rotation",
                                     "nur laufende Admin-Sitzungen aus der Rotation", secret=True),
    "DATA_ENCRYPTION_KEY": _k("security", "always", "verschlüsselt Zwei-Faktor-Geheimnisse und gespeicherte Zugangsdaten (ab 1.9.1)",
                              "Zwei-Faktor-Apps müssen neu eingerichtet, Zugangsdaten (ntfy, S3-Profile, Mail) neu eingegeben werden", secret=True),
    "DATA_ENCRYPTION_KEY_PREVIOUS": _k("security", "optional", "bisheriger Datenschlüssel während einer Rotation",
                                       "Werte, die noch nicht umgeschlüsselt sind, werden unlesbar", secret=True),
    "CAMERA_SERIAL_KEY": _k("security", "always", "Schlüssel der Kamera-Kürzel im Upload-Verlauf (ab 1.9.1)",
                            "Fotos derselben Kamera erscheinen als neues Gerät", secret=True),
    "ADMIN_GATE_SECRET": _k("security", "always", "Nachweis, dass Admin-Anfragen über den Admin-Zugang kamen",
                            "wird neu erzeugt, nichts geht verloren", secret=True),
    "CLIENT_IP_SIGNING_SECRET": _k("security", "always", "signiert die Client-Adresse, die das Frontend bei serverseitigen Aufrufen weiterreicht (ab 1.13)",
                                   "wird neu erzeugt, nichts geht verloren", secret=True),
    "STORAGE_CREDENTIALS_KEY": _k("storage", "always", "verschlüsselt die Zugangsdaten der S3-Speicherprofile",
                                  "externe S3-Profile müssen neu eingegeben werden; Dateien dort bleiben, aber unerreichbar bis dahin", secret=True),
    "EXPORT_ENCRYPTION_KEY": _k("security", "always", "Schlüssel der Mandanten-Exporte ohne Passwort",
                                "alte Exporte ohne Passwort lassen sich nicht mehr öffnen", secret=True),
    "STORAGE_CREDENTIALS_KEY_PREVIOUS": _k("storage", "optional", "bisheriger Schlüssel der Speicherprofil-Zugangsdaten während einer Rotation (ab 1.20)",
                                           "noch nicht umgeschlüsselte Zugangsdaten werden unlesbar", secret=True),
    "EXPORT_ENCRYPTION_KEY_PREVIOUS": _k("security", "optional", "bisheriger Export-Schlüssel während einer Rotation (ab 1.20)",
                                         "ältere Exporte ohne Passwort lassen sich nicht mehr öffnen", secret=True),
    "LOG_SIGNING_KEY": _k("security", "always", "signiert die Offsite-Kopie der Siegel der Sicherheitsprotokolle (ab 1.20)",
                          "wird neu erzeugt; ältere Kopien prüft man mit dem notierten alten öffentlichen Schlüssel", secret=True),
    "LOG_OFFSITE_ENDPOINT": _k("security", "optional", "S3-Ziel der Offsite-Kopie der Siegel (ab 1.20)", "keine laufende Kopie ausserhalb des Servers"),
    "LOG_OFFSITE_REGION": _k("security", "optional", "Region des Offsite-Ziels der Siegel", "Standardwert"),
    "LOG_OFFSITE_BUCKET": _k("security", "optional", "Bucket des Offsite-Ziels der Siegel", "keine laufende Kopie ausserhalb des Servers"),
    "LOG_OFFSITE_PREFIX": _k("security", "optional", "Präfix der Objekte im Offsite-Ziel", "Standardwert"),
    "LOG_OFFSITE_ADDRESSING_STYLE": _k("security", "optional", "Adressierung des Offsite-Ziels (path/virtual)", "Standardwert"),
    "LOG_OFFSITE_ACCESS_KEY": _k("security", "optional", "Zugang (Access Key) zum Offsite-Ziel der Siegel", "keine laufende Kopie, bis neu eingetragen"),
    "LOG_OFFSITE_SECRET_KEY": _k("security", "optional", "Zugang (Secret) zum Offsite-Ziel der Siegel", "keine laufende Kopie, bis neu eingetragen", secret=True),
    "CLOUD_IMPORT_TOKEN_KEY": _k("cloud_import", "always", "verschlüsselt OAuth-Tokens der Cloud-Verbindungen",
                                 "laufende Cloud-Verbindungen müssen neu angemeldet werden", secret=True),
    "CLOUD_IMPORT_TOKEN_KEY_PREVIOUS": _k("cloud_import", "optional", "bisheriger Token-Schlüssel während einer Rotation",
                                          "nur Tokens aus der Rotation", secret=True),
    "CONNECTIONS_SECRET_KEY": _k("connections", "always", "verschlüsselt gespeicherte eCamp-Passwörter",
                                 "eCamp-Verbindungen pausieren, bis das Passwort neu eingegeben ist", secret=True),
    "CONNECTIONS_SECRET_KEY_PREVIOUS": _k("connections", "optional", "bisheriger Schlüssel während einer Rotation",
                                          "nur Werte aus der Rotation", secret=True),
    "INITIAL_ADMIN_EMAIL": _k("security", "always", "erster Plattform-Admin (nur bei leerer Datenbank)", "beim Restore ohne Wirkung, deploy.sh verlangt den Wert"),
    "INITIAL_ADMIN_PASSWORD": _k("security", "always", "Startpasswort des ersten Plattform-Admins (nur bei leerer Datenbank)",
                                 "beim Restore ohne Wirkung; neu erzeugbar", secret=True),
    "DEMO_TOTP_SEED": _k("security", "optional", "fester TOTP-Seed der Demo-Konten (nur Test)", "Demo-Konten brauchen neuen Authenticator-Eintrag", secret=True),
    # --- Lokales S3 -----------------------------------------------------------------------------
    "GARAGE_RPC_SECRET": _k("storage", "always", "interner Schlüssel des lokalen S3 (Garage)", "wird neu erzeugt (Restore füllt das lokale S3 neu)", secret=True),
    "GARAGE_ADMIN_TOKEN": _k("storage", "always", "Admin-Token des lokalen S3", "wird neu erzeugt", secret=True),
    "LOCAL_S3_ACCESS_KEY": _k("storage", "always", "Zugang von hocX zum lokalen S3", "wird neu erzeugt", secret=True),
    "LOCAL_S3_SECRET_KEY": _k("storage", "always", "Zugang von hocX zum lokalen S3", "wird neu erzeugt", secret=True),
    "LOCAL_S3_ABGABEBOX_ACCESS_KEY": _k("storage", "always", "Zugang der Abgabebox zum lokalen S3", "wird neu erzeugt", secret=True),
    "LOCAL_S3_ABGABEBOX_SECRET_KEY": _k("storage", "always", "Zugang der Abgabebox zum lokalen S3", "wird neu erzeugt", secret=True),
    "LOCAL_S3_PHOTO_WORKER_ACCESS_KEY": _k("storage", "always", "Nur-Lese-Zugang des Foto-Workers zum lokalen S3 (ab 1.9.1)", "wird neu erzeugt", secret=True),
    "LOCAL_S3_PHOTO_WORKER_SECRET_KEY": _k("storage", "always", "Nur-Lese-Zugang des Foto-Workers zum lokalen S3 (ab 1.9.1)", "wird neu erzeugt", secret=True),
    "PARSER_NETWORK_INTERNAL": _k("storage", "optional", "Dokument-, Foto- und Video-Worker ohne Internet (Standard true); false nur mit externem S3-Profil",
                                  "ohne: Standard true - mit externem S3-Profil erreichen die Worker den Speicher nicht, bis false gesetzt ist"),
    "ADMIN_FRONTEND_HOSTS": _k("domains", "optional", "Admin-Frontends, deren X-Forwarded-Host das Admin-Gate annimmt (Standard admin-frontend, ab 1.10.2)",
                               "ohne: Standard admin-frontend; nichts geht verloren"),
    "TRUSTED_PROXY_HOSTS": _k("domains", "optional", "Hosts, deren X-Forwarded-For gilt (Standard traefik)",
                              "ohne: Standard traefik; nichts geht verloren"),
    "CLIENT_IP_SIGNER_HOSTS": _k("domains", "optional", "Frontends, deren signierte Client-Adresse gilt (Standard frontend, ab 1.13)",
                                 "ohne: Standard frontend; nichts geht verloren"),
    # --- Domains --------------------------------------------------------------------------------
    "TRAEFIK_DOMAIN": _k("domains", "always", "Hauptdomain der Mandanten-App", "Anmeldung und Links zeigen auf eine falsche Adresse"),
    "TRAEFIK_ADMIN_DOMAIN": _k("domains", "always", "Domain der Admin-Konsole (Passkeys sind daran gebunden)", "Admin-Passkeys funktionieren nur mit derselben Domain"),
    "TRAEFIK_ABGABEBOX_DOMAIN": _k("domains", "always", "Domain der Abgabebox", "Abgabe-Links zeigen ins Leere"),
    "ACME_EMAIL": _k("domains", "always", "Kontakt für Let's-Encrypt-Zertifikate", "keine Zertifikate"),
    "CF_DNS_API_TOKEN": _k("domains", "optional", "Cloudflare-Token für DNS-Zertifikate", "Zertifikate per DNS-Challenge scheitern", secret=True),
    # --- Abgabebox / Captcha --------------------------------------------------------------------
    "ABGABEBOX_CAPTCHA_SESSION_SECRET": _k("abgabebox", "always", "signiert Captcha-Sitzungen der Abgabebox", "wird neu erzeugt, nichts geht verloren", secret=True),
    "FRIENDLY_CAPTCHA_API_KEY": _k("abgabebox", "if_set:FRIENDLY_CAPTCHA_SITEKEY", "API-Schlüssel von Friendly Captcha",
                                   "Captcha-Prüfung scheitert; neu im Friendly-Captcha-Konto erzeugbar", secret=True),
    # --- Datei-Import: Anbieter-Secrets (neu im Entwicklerkonto des Anbieters erzeugbar) ----------
    "CLOUD_IMPORT_MS_CLIENT_SECRET": _k("cloud_import", "if_set:CLOUD_IMPORT_MS_CLIENT_ID", "Client-Secret der Entra-App (Microsoft)",
                                        "Microsoft-Import fällt aus, bis ein neues Secret in Entra erzeugt ist", secret=True),
    "CLOUD_IMPORT_GOOGLE_CLIENT_SECRET": _k("cloud_import", "if_set:CLOUD_IMPORT_GOOGLE_CLIENT_ID", "Client-Secret des Google-Cloud-Projekts",
                                            "Google-Import fällt aus, bis ein neues Secret erzeugt ist", secret=True),
    "CLOUD_IMPORT_DROPBOX_APP_SECRET": _k("cloud_import", "if_set:CLOUD_IMPORT_DROPBOX_APP_KEY", "App-Secret der Dropbox-App",
                                          "Dropbox-Import fällt aus, bis ein neues Secret erzeugt ist", secret=True),
    # --- Backup ---------------------------------------------------------------------------------
    "BACKUP_ENABLED": _k("backup", "optional", "Offsite-Backup eingeschaltet", "ohne: keine Sicherung nach dem Restore"),
    "BACKUP_PASSPHRASE": _k("backup", "if_true:BACKUP_ENABLED", "Passphrase des Borg-Repositorys",
                            "OHNE PASSPHRASE SIND ALLE BACKUPS UNBRAUCHBAR", secret=True),
    "BACKUP_REPOSITORY_ID": _k("backup", "if_true:BACKUP_ENABLED", "ID des Borg-Repositorys (Pinning gegen Verwechslung)",
                               "Restore muss die ID von Hand aus dem Repository übernehmen"),
    "BACKUP_STORAGEBOX_HOST": _k("backup", "if_true:BACKUP_ENABLED", "Host der Storage Box", "Repository nicht auffindbar"),
    "BACKUP_STORAGEBOX_USER": _k("backup", "if_true:BACKUP_ENABLED", "Benutzer (Sub-Account) der Storage Box", "Repository nicht auffindbar"),
    "BACKUP_SSH_KEY_PATH": _k("backup", "if_true:BACKUP_ENABLED", "Pfad des SSH-Schlüssels für die Storage Box (Inhalt unter secret_files)",
                              "neuer Schlüssel muss in der Storage Box eingetragen werden"),
    "BACKUP_KNOWN_HOSTS_PATH": _k("backup", "if_true:BACKUP_ENABLED", "Pfad des gepinnten Host-Keys der Storage Box (Inhalt unter secret_files)",
                                  "Host-Key muss beim Restore von Hand geprüft werden"),
    "BACKUP_SSH_HOST_FINGERPRINT": _k("backup", "optional", "erwarteter Fingerabdruck des Host-Keys", "Prüfung nur über known_hosts"),
    "BACKUP_DUMP_PUBLIC_KEY_PATH": _k("backup", "optional", "öffentlicher GPG-Schlüssel der lokalen Dumps (Inhalt unter secret_files)",
                                      "lokale Dumps werden unverschlüsselt geschrieben"),
}


def _target_keys(n: int) -> dict[str, KeyInfo]:
    """Weitere Backup-Ziele (1.14): je Ziel ein eigenes Repository mit eigener Passphrase."""
    on = f"if_true:BACKUP_TARGET{n}_ENABLED"
    p = f"BACKUP_TARGET{n}_"
    return {
        f"{p}ENABLED": _k("backup", "optional", f"Backup-Ziel {n} eingeschaltet", f"ohne: keine Sicherungen mehr an Ziel {n}"),
        f"{p}PASSPHRASE": _k("backup", on, f"Passphrase des Borg-Repositorys von Ziel {n}",
                             f"OHNE PASSPHRASE SIND DIE BACKUPS AN ZIEL {n} UNBRAUCHBAR", secret=True),
        f"{p}REPOSITORY_ID": _k("backup", on, f"ID des Borg-Repositorys von Ziel {n} (Pinning)",
                                "Restore muss die ID von Hand aus dem Repository übernehmen"),
        f"{p}HOST": _k("backup", on, f"SSH-Host von Ziel {n}", f"Repository von Ziel {n} nicht auffindbar"),
        f"{p}USER": _k("backup", on, f"SSH-Benutzer von Ziel {n}", f"Repository von Ziel {n} nicht auffindbar"),
        f"{p}SSH_KEY_PATH": _k("backup", on, f"Pfad des SSH-Schlüssels für Ziel {n} (Inhalt unter secret_files)",
                               f"neuer Schlüssel muss an Ziel {n} eingetragen werden"),
        f"{p}KNOWN_HOSTS_PATH": _k("backup", on, f"Pfad des gepinnten Host-Keys von Ziel {n} (Inhalt unter secret_files)",
                                   "Host-Key muss beim Restore von Hand geprüft werden"),
    }


for _n in (2, 3):
    KEYS.update(_target_keys(_n))

# Secret-Dateien, deren Inhalt nicht aus der .env kommt und deshalb mit in die Mappe gehört.
FILE_PURPOSES: dict[str, str] = {
    "backup_ssh_key": "SSH-Schlüssel (append-only) für die Storage Box",
    "backup_known_hosts": "gepinnter Host-Key der Storage Box",
    "backup_target2_ssh_key": "SSH-Schlüssel (append-only) für Backup-Ziel 2",
    "backup_target2_known_hosts": "gepinnter Host-Key von Backup-Ziel 2",
    "backup_target3_ssh_key": "SSH-Schlüssel (append-only) für Backup-Ziel 3",
    "backup_target3_known_hosts": "gepinnter Host-Key von Backup-Ziel 3",
}

# Weitere Dateien im Projektverzeichnis, die zu einer Installation gehören (nicht geheim, aber nötig).
EXTRA_FILES: dict[str, str] = {
    "docker-compose.local.yml": "host-spezifische Compose-Anpassungen (optional)",
}


def group_for(key: str) -> Group:
    for group in GROUPS:
        if group.pattern.search(key):
            return group
    raise LookupError(key)


def info_for(key: str) -> KeyInfo:
    explicit = KEYS.get(key)
    if explicit is not None:
        return explicit
    group = group_for(key)
    return KeyInfo(group=group.code, secret=looks_secret(key), required="optional", purpose=group.purpose, loss=group.loss)


_SECRET_NAME = re.compile(r"(SECRET|_PASSWORD$|PASSPHRASE|TOKEN|_SEED$|DATABASE_URL$|_PRIVATE_)")


def looks_secret(key: str) -> bool:
    """Name sieht nach einem Geheimnis aus (Test: jedes solche hat einen eigenen Eintrag in KEYS)."""
    return bool(_SECRET_NAME.search(key)) and not key.endswith("_EXPIRES")
