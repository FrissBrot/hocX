"""Notfallmappe: Stand anzeigen, Skript erzeugen, Bestätigung speichern (Admin-Konsole › Backups).

Liest nie Secret-Werte. Ins Skript gehen nur Namen/Bedeutung der Schlüssel (catalog.py, Erwartungsliste
aus den Deploy-Skripten), Version, Umgebung, aktive Funktionen (an/aus), Domains der Mandanten und die
Adresse/ID des Borg-Repositorys, wie sie der backup-worker meldet. Die Werte liest das Skript auf dem Server.
"""
from __future__ import annotations

import os
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.recovery_kit_generated import ENV_KEYS, SECRET_FILES
from app.models import TenantDomain
from app.schemas.backup_admin import RecoveryKitScriptRead, RecoveryKitStatusRead
from app.services.backup_admin_service import backup_enabled, settings_row
from app.services.recovery_kit.script import ScriptParams, key_list_fingerprint, key_names, render_script


def host_environment() -> str:
    """Host-Marker (deploy.sh prod|test) zur Anwendungsumgebung; alles ausser Produktion gilt als test."""
    return "prod" if settings.is_production else "test"


def compose_project(environment: str) -> str:
    # wie scripts/deploy.sh (PROJECT_NAME)
    return "hocx" if environment == "prod" else "hocx-test"


def current_version() -> str | None:
    return os.environ.get("HOCX_VERSION") or None


def status(db: Session) -> RecoveryKitStatusRead:
    stored = settings_row(db).recovery_kit or {}
    current = key_list_fingerprint()
    names = key_names()
    stored_keys = stored.get("keys") if isinstance(stored.get("keys"), list) else []
    confirmed = stored.get("confirmed_at")
    changed = bool(confirmed) and stored.get("key_fingerprint") != current
    return RecoveryKitStatusRead(
        confirmed_at=datetime.fromisoformat(confirmed) if confirmed else None,
        confirmed_by_email=stored.get("confirmed_by_email"),
        confirmed_version=stored.get("hocx_version"),
        current_version=current_version(),
        keys_changed=changed,
        added_keys=sorted(set(names) - set(stored_keys)) if changed and stored_keys else [],
        removed_keys=sorted(set(stored_keys) - set(names)) if changed and stored_keys else [],
        key_fingerprint=current,
        env_key_count=len(ENV_KEYS),
        secret_file_count=len(SECRET_FILES),
    )


def _features() -> list[tuple[str, str]]:
    def flag(value: object) -> str:
        return "on" if value else "off"

    return [
        ("backup", flag(backup_enabled())),
        ("claude_connector", flag(settings.claude_connector_domain)),
        ("cloud_import", flag(settings.cloud_import_enabled)),
        ("cloud_import_microsoft", flag(settings.cloud_import_ms_client_id)),
        ("cloud_import_google", flag(settings.cloud_import_google_client_id)),
        ("cloud_import_dropbox", flag(settings.cloud_import_dropbox_app_key)),
        ("cloud_import_webdav", flag(settings.cloud_import_webdav_enabled)),
        ("ecamp3", flag(settings.ecamp3_enabled)),
        ("openholidays", flag(settings.openholidays_enabled)),
        ("video_uploads", flag(settings.video_uploads_enabled)),
    ]


def build_script(db: Session, *, now: datetime | None = None) -> RecoveryKitScriptRead:
    now = now or datetime.now(UTC)
    from app.models import BackupTarget

    environment = host_environment()
    targets = {target.id: target for target in db.scalars(select(BackupTarget).order_by(BackupTarget.id))}
    primary = targets.get(1)
    worker = (primary.worker_config if primary is not None else None) or {}
    repository = (primary.repository_status if primary is not None else None) or {}
    domains = list(db.scalars(select(TenantDomain.domain).where(TenantDomain.status == "active").order_by(TenantDomain.domain)))
    params = ScriptParams(
        environment=environment,
        version=current_version() or "",
        compose_project=compose_project(environment),
        generated_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        features=_features(),
        tenant_domains=domains,
        repository_url=str(worker.get("repository") or ""),
        repository_id=str(repository.get("repository_id") or ""),
        targets=[(target.id, str((target.worker_config or {}).get("repository") or ""),
                  str((target.repository_status or {}).get("repository_id") or ""))
                 for target in targets.values() if target.id != 1 and target.configured],
    )
    return RecoveryKitScriptRead(
        script=render_script(params),
        file_name=f"hocx-notfallmappe-{environment}.sh",
        key_fingerprint=key_list_fingerprint(),
        generated_at=now,
        environment=environment,  # type: ignore[arg-type]
    )


def confirm(db: Session, *, key_fingerprint: str, actor_email: str, now: datetime | None = None) -> RecoveryKitStatusRead:
    now = now or datetime.now(UTC)
    row = settings_row(db)
    current = key_list_fingerprint()
    row.recovery_kit = {
        "confirmed_at": now.isoformat(),
        "confirmed_by_email": actor_email,
        "key_fingerprint": key_fingerprint,
        # Namen nur, wenn die Mappe zur aktuellen Erwartungsliste gehört (sonst unbekannt welche)
        "keys": key_names() if key_fingerprint == current else [],
        "hocx_version": current_version(),
    }
    # Commit zusammen mit dem Audit-Eintrag (Route)
    db.flush()
    return status(db)
