"""Konfiguration des Backup-Workers und der Recovery-CLI aus Umgebungsvariablen und
Docker-Secrets. Secrets werden nur als DATEIPFAD gehalten und erst beim Aufruf gelesen bzw. an
Borg/SSH als Pfad übergeben - nie als Prozessargument, nie im Log, nie in der API.

Mehrere Ziele (1.14, H-08): Ziel 1 ist das bisherige Repository (BACKUP_STORAGEBOX_*,
BACKUP_REPOSITORY_*, Secrets BACKUP_*_FILE - unverändert). Weitere Ziele 2..MAX_TARGETS kommen aus
BACKUP_TARGET<n>_* (ENABLED, NAME, HOST, PORT, USER, REPOSITORY_PATH, REMOTE_PATH, REPOSITORY_ID,
SSH_HOST_FINGERPRINT, SSH_KEY_FILE, PASSPHRASE_FILE, KNOWN_HOSTS_FILE, QUOTA_BYTES, IMMUTABLE,
INTERVAL_HOURS, OFFSET_MINUTES, KEEP_WITHIN_DAYS, KEEP_DAILY, KEEP_WEEKLY, KEEP_MONTHLY). Gemeinsam
für alle Ziele bleiben Arbeitsverzeichnis, Staging-Budget, Batch-Grössen, Bandbreite und
Kompression. Ziele entstehen nur hier (Server-Konfiguration), nie im Adminportal."""

from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path

_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
_USER = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_REPO_PATH = re.compile(r"^[A-Za-z0-9._/~-]{1,255}$")
_FINGERPRINT = re.compile(r"^SHA256:[A-Za-z0-9+/]{43}=?$")
_REMOTE_PATH = re.compile(r"^[A-Za-z0-9._/-]{1,128}$")
_COMPRESSION = re.compile(r"^(none|lz4|zstd(,\d{1,2})?|auto,(lz4|zstd(,\d{1,2})?))$")

GIB = 1024 ** 3
# Ziel 1 + bis zu zwei weitere (docker-compose.release.yml verdrahtet die Secrets für 2 und 3).
MAX_TARGETS = 3

# Variablennamen von Ziel 1 (seit 1.6 unverändert); Ziel n>1: BACKUP_TARGET<n>_<KEY>
_TARGET1_VARS = {
    "HOST": "BACKUP_STORAGEBOX_HOST", "PORT": "BACKUP_STORAGEBOX_PORT", "USER": "BACKUP_STORAGEBOX_USER",
    "REPOSITORY_PATH": "BACKUP_REPOSITORY_PATH", "REPOSITORY_URL": "BACKUP_REPOSITORY_URL", "REMOTE_PATH": "BACKUP_REMOTE_PATH",
    "SSH_KEY_FILE": "BACKUP_SSH_KEY_FILE", "PASSPHRASE_FILE": "BACKUP_PASSPHRASE_FILE", "KNOWN_HOSTS_FILE": "BACKUP_KNOWN_HOSTS_FILE",
    "SSH_HOST_FINGERPRINT": "BACKUP_SSH_HOST_FINGERPRINT", "REPOSITORY_ID": "BACKUP_REPOSITORY_ID",
    "QUOTA_BYTES": "BACKUP_STORAGEBOX_QUOTA_BYTES", "NAME": "BACKUP_TARGET1_NAME", "IMMUTABLE": "BACKUP_TARGET1_IMMUTABLE",
}


def target_var(target_id: int, key: str) -> str:
    if target_id == 1:
        return _TARGET1_VARS.get(key, f"BACKUP_TARGET1_{key}")
    return f"BACKUP_TARGET{target_id}_{key}"


class BackupConfigError(ValueError):
    """Konfiguration unvollständig oder ungültig (erwartet, kuratierte Meldung)."""


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _env_optional_int(name: str, *, minimum: int, maximum: int) -> int | None:
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    try:
        parsed = int(value)
    except ValueError as exc:
        raise BackupConfigError(f"{name} muss eine ganze Zahl sein") from exc
    if not minimum <= parsed <= maximum:
        raise BackupConfigError(f"{name} muss zwischen {minimum} und {maximum} liegen")
    return parsed


def _env_int(name: str, default: int, *, minimum: int = 0) -> int:
    value = os.environ.get(name)
    if value is None or value.strip() == "":
        return default
    try:
        parsed = int(value)
    except ValueError as exc:
        raise BackupConfigError(f"{name} muss eine ganze Zahl sein") from exc
    if parsed < minimum:
        raise BackupConfigError(f"{name} muss mindestens {minimum} sein")
    return parsed


def _optional_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    return Path(value) if value else None


def secret_file_present(path: Path | None) -> bool:
    """Compose legt für nicht konfigurierte Secrets leere Platzhalterdateien an - die zählen als fehlend."""
    try:
        return path is not None and path.is_file() and path.stat().st_size > 0
    except OSError:
        return False


@dataclass(frozen=True)
class TargetPolicy:
    """Abweichungen eines Ziels von Zeitplan/Aufbewahrung in backup_settings (None = wie dort)."""
    interval_hours: int | None = None
    schedule_offset_minutes: int | None = None
    keep_within_days: int | None = None
    keep_daily: int | None = None
    keep_weekly: int | None = None
    keep_monthly: int | None = None


@dataclass(frozen=True)
class BackupConfig:
    enabled: bool
    # Entweder Storage-Box-Felder (Produktion) oder eine vollständige Repository-URL (Tests,
    # lokales Borg-Repository, andere SSH-Ziele).
    host: str | None
    port: int
    user: str | None
    repository_path: str
    repository_url_override: str | None
    remote_path: str | None
    ssh_key_file: Path | None = field(repr=False)
    passphrase_file: Path | None = field(repr=False)
    known_hosts_file: Path | None
    host_fingerprint: str | None
    expected_repository_id: str | None
    maintenance_ssh_key_file: Path | None = field(repr=False)
    work_dir: Path
    staging_max_bytes: int
    batch_max_bytes: int
    batch_max_objects: int
    upload_ratelimit_kib: int
    lock_wait_seconds: int
    compression: str
    quota_bytes: int | None
    pg_restore_jobs: int
    target_id: int = 1
    name: str | None = None
    # hocX entfernt dort nie selbst Sicherungspunkte (keine Retention, keine Bereinigung)
    immutable: bool = False
    policy: TargetPolicy = field(default_factory=TargetPolicy)

    def _var(self, key: str) -> str:
        return target_var(self.target_id, key)

    @property
    def target_dir(self) -> Path:
        """Eigenes Arbeitsverzeichnis je Ziel (Borg-Cache/-Security, Staging); Ziel 1 wie bisher."""
        return self.work_dir if self.target_id == 1 else self.work_dir / "targets" / str(self.target_id)

    @property
    def repository_url(self) -> str:
        if self.repository_url_override:
            return self.repository_url_override
        if not self.host or not self.user:
            raise BackupConfigError(f"{self._var('HOST')} und {self._var('USER')} müssen gesetzt sein")
        path = self.repository_path
        # Hetzner: relative Pfade beziehen sich auf das Home der Storage Box ("./hocx").
        if not path.startswith(("/", "./", "~")):
            path = "./" + path
        return f"ssh://{self.user}@{self.host}:{self.port}/{path}"

    @property
    def is_remote(self) -> bool:
        return self.repository_url.startswith("ssh://")

    @property
    def staging_dir(self) -> Path:
        return self.target_dir / "staging"

    @property
    def borg_base_dir(self) -> Path:
        # Borg-Cache, Security-Verzeichnis (Repository-Pinning, Replay-Schutz) und Config -
        # muss über Neustarts erhalten bleiben (eigenes Volume).
        return self.target_dir / "borg"

    def public_summary(self) -> dict:
        """Für Admin-Anzeige und Logs - ohne Secrets und ohne Schlüsselpfade."""
        return {
            "enabled": self.enabled,
            "target_id": self.target_id,
            "immutable": self.immutable,
            "repository": self.redacted_repository(),
            "remote_path": self.remote_path,
            "host_key_pinned": secret_file_present(self.known_hosts_file) or bool(self.host_fingerprint),
            "repository_id_pinned": bool(self.expected_repository_id),
            "ssh_key_configured": secret_file_present(self.ssh_key_file),
            "passphrase_configured": secret_file_present(self.passphrase_file),
            "maintenance_key_present": secret_file_present(self.maintenance_ssh_key_file),
            "staging_max_bytes": self.staging_max_bytes,
            "batch_max_bytes": self.batch_max_bytes,
            "upload_ratelimit_kib": self.upload_ratelimit_kib,
            "compression": self.compression,
            "quota_bytes": self.quota_bytes,
        }

    def redacted_repository(self) -> str:
        try:
            url = self.repository_url
        except BackupConfigError:
            return ""
        return url

    def fingerprint(self) -> str:
        """SHA-256 über die nicht geheimen Kennzeichen des Ziels: Adresse, gepinnte Repository-ID,
        gepinnter Host-Key (Fingerabdruck bzw. Inhalt der known_hosts - öffentliche Schlüssel) und
        «unveränderlich». Ändert sich der Wert, meldet der Worker das an alle Owner (Admin-Alarm)."""
        known_hosts = ""
        if secret_file_present(self.known_hosts_file):
            try:
                known_hosts = hashlib.sha256(self.known_hosts_file.read_bytes()).hexdigest()  # type: ignore[union-attr]
            except OSError:
                known_hosts = "unreadable"
        data = {"repository": self.redacted_repository(), "repository_id": self.expected_repository_id,
                "host_fingerprint": self.host_fingerprint, "known_hosts": known_hosts, "immutable": self.immutable}
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def validate(self, *, require_secrets: bool = True) -> None:
        if not 1 <= self.target_id <= MAX_TARGETS:
            raise BackupConfigError(f"Backup-Ziel {self.target_id} ist ungültig (1 bis {MAX_TARGETS})")
        if not self.repository_url_override:
            if not self.host or not _HOST.fullmatch(self.host):
                raise BackupConfigError(f"{self._var('HOST')} fehlt oder ist ungültig")
            if not self.user or not _USER.fullmatch(self.user):
                raise BackupConfigError(f"{self._var('USER')} fehlt oder ist ungültig")
            if not _REPO_PATH.fullmatch(self.repository_path) or ".." in self.repository_path.split("/"):
                raise BackupConfigError(f"{self._var('REPOSITORY_PATH')} ist ungültig")
            if not 1 <= self.port <= 65535:
                raise BackupConfigError(f"{self._var('PORT')} ist ungültig")
        if self.remote_path and not _REMOTE_PATH.fullmatch(self.remote_path):
            raise BackupConfigError(f"{self._var('REMOTE_PATH')} ist ungültig")
        if self.host_fingerprint and not _FINGERPRINT.fullmatch(self.host_fingerprint):
            raise BackupConfigError(f"{self._var('SSH_HOST_FINGERPRINT')} muss die Form SHA256:... haben")
        if self.expected_repository_id and not _HEX64.fullmatch(self.expected_repository_id):
            raise BackupConfigError(f"{self._var('REPOSITORY_ID')} muss 64 Hex-Zeichen enthalten")
        if not _COMPRESSION.fullmatch(self.compression):
            raise BackupConfigError("BACKUP_COMPRESSION ist ungültig")
        if self.name is not None and (len(self.name) > 80 or any(ord(ch) < 32 for ch in self.name)):
            raise BackupConfigError(f"{self._var('NAME')} ist ungültig (höchstens 80 Zeichen)")
        if require_secrets:
            if not secret_file_present(self.passphrase_file):
                raise BackupConfigError(f"Borg-Passphrase fehlt ({self._var('PASSPHRASE_FILE')})")
            if self.is_remote:
                if not secret_file_present(self.ssh_key_file):
                    raise BackupConfigError(f"SSH-Schlüssel fehlt ({self._var('SSH_KEY_FILE')})")
                if not secret_file_present(self.known_hosts_file) and not self.host_fingerprint:
                    # Nie unbekannte Host-Keys akzeptieren: ohne Pinning kein Verbindungsaufbau.
                    raise BackupConfigError(f"SSH-Host-Key nicht gepinnt ({self._var('KNOWN_HOSTS_FILE')} oder {self._var('SSH_HOST_FINGERPRINT')})")


def _str(name: str) -> str | None:
    return os.environ.get(name, "").strip() or None


def load_config(target_id: int = 1) -> BackupConfig:
    """Konfiguration eines Ziels (Default: Ziel 1). Gemeinsame Einstellungen aus BACKUP_*."""
    if not 1 <= target_id <= MAX_TARGETS:
        raise BackupConfigError(f"Backup-Ziel {target_id} ist ungültig (1 bis {MAX_TARGETS})")

    def var(key: str) -> str:
        return target_var(target_id, key)

    quota = _env_int(var("QUOTA_BYTES"), 0)
    policy = TargetPolicy()
    if target_id != 1:
        # Ziel 1 folgt backup_settings (Adminportal); weitere Ziele dürfen per .env abweichen.
        policy = TargetPolicy(
            interval_hours=_env_optional_int(var("INTERVAL_HOURS"), minimum=1, maximum=168),
            schedule_offset_minutes=_env_optional_int(var("OFFSET_MINUTES"), minimum=0, maximum=1439),
            keep_within_days=_env_optional_int(var("KEEP_WITHIN_DAYS"), minimum=0, maximum=3650),
            keep_daily=_env_optional_int(var("KEEP_DAILY"), minimum=0, maximum=3650),
            keep_weekly=_env_optional_int(var("KEEP_WEEKLY"), minimum=0, maximum=520),
            keep_monthly=_env_optional_int(var("KEEP_MONTHLY"), minimum=0, maximum=240),
        )
    config = BackupConfig(
        enabled=_env_bool("BACKUP_ENABLED", False) and (target_id == 1 or _env_bool(var("ENABLED"), False)),
        host=_str(var("HOST")),
        port=_env_int(var("PORT"), 23, minimum=1),
        user=_str(var("USER")),
        repository_path=_str(var("REPOSITORY_PATH")) or "hocx-borg",
        repository_url_override=_str(var("REPOSITORY_URL")),
        remote_path=_str(var("REMOTE_PATH")) or ("borg-1.4" if os.environ.get(var("REMOTE_PATH")) is None else None),
        ssh_key_file=_optional_path(var("SSH_KEY_FILE")),
        passphrase_file=_optional_path(var("PASSPHRASE_FILE")),
        known_hosts_file=_optional_path(var("KNOWN_HOSTS_FILE")),
        host_fingerprint=_str(var("SSH_HOST_FINGERPRINT")),
        expected_repository_id=(_str(var("REPOSITORY_ID")) or "").lower() or None,
        # Wartungsschlüssel (compact) nur für Ziel 1; weitere Ziele verdichtet der Betreiber offline.
        maintenance_ssh_key_file=_optional_path("BACKUP_MAINTENANCE_SSH_KEY_FILE") if target_id == 1 else None,
        work_dir=Path(os.environ.get("BACKUP_WORK_DIR", "/backup-work")),
        staging_max_bytes=_env_int("BACKUP_STAGING_MAX_BYTES", 20 * GIB, minimum=64 * 1024 * 1024),
        batch_max_bytes=_env_int("BACKUP_BATCH_MAX_BYTES", 2 * GIB, minimum=1024 * 1024),
        batch_max_objects=_env_int("BACKUP_BATCH_MAX_OBJECTS", 5000, minimum=1),
        upload_ratelimit_kib=_env_int("BACKUP_UPLOAD_RATELIMIT_KIB", 0),
        lock_wait_seconds=_env_int("BACKUP_LOCK_WAIT_SECONDS", 600, minimum=1),
        compression=os.environ.get("BACKUP_COMPRESSION", "auto,zstd,3").strip() or "auto,zstd,3",
        quota_bytes=quota or None,
        pg_restore_jobs=_env_int("BACKUP_PG_RESTORE_JOBS", 2, minimum=1),
        target_id=target_id,
        name=_str(var("NAME")),
        immutable=_env_bool(var("IMMUTABLE"), False),
        policy=policy,
    )
    config.validate(require_secrets=False)
    return config


def configured_target_ids() -> list[int]:
    """Ziel 1 und alle weiteren Ziele mit BACKUP_TARGET<n>_ENABLED=true (unabhängig von Gültigkeit)."""
    return [1] + [n for n in range(2, MAX_TARGETS + 1) if _env_bool(target_var(n, "ENABLED"), False)]


def load_targets() -> tuple[list[BackupConfig], dict[int, str]]:
    """Alle eingerichteten Ziele. Ein ungültiges Ziel stoppt die anderen nicht: es landet mit seiner
    (secretfreien) Meldung in ``errors`` und wird übersprungen."""
    configs: list[BackupConfig] = []
    errors: dict[int, str] = {}
    for target_id in configured_target_ids():
        try:
            config = load_config(target_id)
            if config.enabled:
                config.validate()
            configs.append(config)
        except BackupConfigError as exc:
            errors[target_id] = str(exc)
    return configs, errors
