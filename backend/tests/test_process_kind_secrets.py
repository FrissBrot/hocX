"""Entscheidung Worker-Secrets (Audit DOCMGMT-003): der document-worker läuft ohne AUTH_SECRET und
ADMIN_AUTH_SECRET. Die Produktionsprüfung richtet sich nach der Prozessart."""
import secrets

import pytest

from app.core.config import Settings


def _production_env(monkeypatch, **extra: str) -> None:
    for name in ("AUTH_SECRET", "ADMIN_AUTH_SECRET", "AUTH_SECRET_FILE", "ADMIN_AUTH_SECRET_FILE", "HOCX_PROCESS_KIND"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOCX_ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_SECURE_COOKIES", "true")
    monkeypatch.setenv("INITIAL_ADMIN_EMAIL", "admin@example.org")
    monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", f"Test-{secrets.token_urlsafe(16)}-1")
    # Ortsdaten-Import (0260) hat eine eigene Pflichtprüfung im job-worker (GEO_DATABASE_URL); hier
    # geht es nur um die Session-/Admin-Secrets
    monkeypatch.setenv("GEO_PLACES_AUTO_UPDATE", "false")
    # Worker brauchen in Produktion APP_DATABASE_URL (A-02, eigene Tests in test_db_role_guard.py)
    monkeypatch.setenv("APP_DATABASE_URL", "postgresql+psycopg://hocx_app:x@127.0.0.1:1/x")
    for name, value in extra.items():
        monkeypatch.setenv(name, value)


def _settings() -> Settings:
    settings = Settings(_env_file=None)
    settings.apply_process_kind()
    settings.validate_for_production()
    return settings


def test_document_worker_starts_in_production_without_auth_secrets(monkeypatch):
    _production_env(monkeypatch, HOCX_PROCESS_KIND="document-worker")
    first = _settings()
    second = _settings()
    assert len(first.auth_secret) == 64 and len(first.admin_auth_secret) == 64
    # Je Prozess zufällig: nichts, was das Backend als Sitzung anerkennen würde.
    assert first.auth_secret != second.auth_secret
    assert first.auth_secret != first.admin_auth_secret


def test_document_worker_ignores_configured_secrets(monkeypatch):
    _production_env(monkeypatch, HOCX_PROCESS_KIND="document-worker", AUTH_SECRET="x" * 40, ADMIN_AUTH_SECRET="y" * 40)
    settings = _settings()
    assert settings.auth_secret != "x" * 40 and settings.admin_auth_secret != "y" * 40


@pytest.mark.parametrize("process_kind", [None, "backend", "irgendwas"])
def test_other_processes_still_require_the_secrets_in_production(monkeypatch, process_kind):
    extra = {"HOCX_PROCESS_KIND": process_kind} if process_kind else {}
    _production_env(monkeypatch, **extra)
    with pytest.raises(SystemExit):
        _settings()


def _fernet_key() -> str:
    import base64

    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


@pytest.mark.parametrize("process_kind", ["job-worker", "backup-worker"])
def test_data_workers_get_neither_session_nor_admin_secret(monkeypatch, process_kind):
    """1.9.1 (M5/F-03): job-worker und backup-worker entschlüsseln mit DATA_ENCRYPTION_KEY und
    rechnen Kamera-Kürzel mit CAMERA_SERIAL_KEY - ADMIN_AUTH_SECRET signiert nur Admin-Sitzungen."""
    data_key, camera_key = _fernet_key(), secrets.token_hex(32)
    _production_env(
        monkeypatch, HOCX_PROCESS_KIND=process_kind, AUTH_SECRET="x" * 40, ADMIN_AUTH_SECRET="y" * 40,
        ADMIN_AUTH_SECRET_PREVIOUS="z" * 40, DATA_ENCRYPTION_KEY=data_key, CAMERA_SERIAL_KEY=camera_key,
    )
    settings = _settings()
    assert settings.auth_secret != "x" * 40 and len(settings.auth_secret) == 64
    assert settings.admin_auth_secret != "y" * 40 and len(settings.admin_auth_secret) == 64
    assert settings.admin_auth_secret_previous == ""
    assert settings.data_encryption_key == data_key and settings.camera_serial_key == camera_key


@pytest.mark.parametrize("process_kind", ["job-worker", "backup-worker"])
def test_data_workers_start_without_admin_secret_in_production(monkeypatch, process_kind):
    _production_env(monkeypatch, HOCX_PROCESS_KIND=process_kind, DATA_ENCRYPTION_KEY=_fernet_key())
    assert len(_settings().admin_auth_secret) == 64


@pytest.mark.parametrize("process_kind", ["job-worker", "backup-worker"])
def test_data_workers_require_the_data_key(monkeypatch, capsys, process_kind):
    _production_env(monkeypatch, HOCX_PROCESS_KIND=process_kind)
    with pytest.raises(SystemExit):
        _settings()
    assert "FATAL: DATA_ENCRYPTION_KEY is not set" in capsys.readouterr().err


def test_data_key_derived_from_real_admin_secret_keeps_old_values_readable(monkeypatch):
    """Quellcode-Instanz (env_file mit der ganzen .env) und .env vor 1.9.1: ohne DATA_ENCRYPTION_KEY
    gilt der bis 1.9.0 abgeleitete Schlüssel - im Backend und im job-worker derselbe."""
    from app.core.data_keys import legacy_camera_serial_key, legacy_data_encryption_key

    admin = secrets.token_hex(32)
    _production_env(monkeypatch, HOCX_PROCESS_KIND="job-worker", ADMIN_AUTH_SECRET=admin)
    worker = _settings()
    _production_env(monkeypatch, AUTH_SECRET=secrets.token_hex(32), ADMIN_AUTH_SECRET=admin)
    backend = _settings()
    assert worker.data_encryption_key == backend.data_encryption_key == legacy_data_encryption_key(admin)
    assert worker.camera_serial_key == backend.camera_serial_key == legacy_camera_serial_key(admin)
    assert worker.admin_auth_secret != admin and backend.admin_auth_secret == admin


def test_data_key_is_never_derived_from_throwaway_or_default_values(monkeypatch):
    """migrate bekommt von deploy.sh Wegwerfwerte für alte Images; der Entwicklungs-Default ist kein
    Schlüssel."""
    _production_env(monkeypatch, HOCX_PROCESS_KIND="migrate", ADMIN_AUTH_SECRET=secrets.token_hex(32))
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)
    assert _settings().data_encryption_key == ""
    _production_env(monkeypatch, HOCX_PROCESS_KIND="job-worker", ADMIN_AUTH_SECRET="hocx-local-dev-admin-secret")
    with pytest.raises(SystemExit):
        _settings()


@pytest.mark.parametrize("process_kind", ["document-worker", "storage-worker", "media-worker", "claude-connector"])
def test_other_workers_drop_data_keys(monkeypatch, process_kind):
    _production_env(
        monkeypatch, HOCX_PROCESS_KIND=process_kind, ADMIN_AUTH_SECRET=secrets.token_hex(32),
        DATA_ENCRYPTION_KEY=_fernet_key(), DATA_ENCRYPTION_KEY_PREVIOUS=_fernet_key(), CAMERA_SERIAL_KEY=secrets.token_hex(32),
    )
    settings = _settings()
    assert (settings.data_encryption_key, settings.data_encryption_key_previous, settings.camera_serial_key) == ("", "", "")


@pytest.mark.parametrize(
    ("name", "value"),
    [("DATA_ENCRYPTION_KEY", "zu-kurz"), ("DATA_ENCRYPTION_KEY_PREVIOUS", "x" * 44), ("CAMERA_SERIAL_KEY", "g" * 64),
     ("ADMIN_AUTH_SECRET_PREVIOUS", "kurz")],
)
def test_invalid_key_formats_are_rejected(monkeypatch, capsys, name, value):
    _production_env(monkeypatch, AUTH_SECRET=secrets.token_hex(32), ADMIN_AUTH_SECRET=secrets.token_hex(32), **{name: value})
    with pytest.raises(SystemExit):
        _settings()
    assert name in capsys.readouterr().err


def test_backend_keeps_admin_secret_previous_and_data_keys(monkeypatch):
    data_key, previous, admin_previous = _fernet_key(), _fernet_key(), secrets.token_hex(32)
    _production_env(
        monkeypatch, AUTH_SECRET=secrets.token_hex(32), ADMIN_AUTH_SECRET=secrets.token_hex(32),
        ADMIN_AUTH_SECRET_PREVIOUS=admin_previous, DATA_ENCRYPTION_KEY=data_key, DATA_ENCRYPTION_KEY_PREVIOUS=previous,
    )
    settings = _settings()
    assert (settings.admin_auth_secret_previous, settings.data_encryption_key, settings.data_encryption_key_previous) == (
        admin_previous, data_key, previous,
    )


# --- Security-Audit 2026-11-28, F-02: storage-worker und backup-worker ---------------------------


def test_storage_worker_starts_in_production_without_auth_secrets(monkeypatch):
    """Der storage-worker nutzt weder Sitzungen noch secret_crypto (Storage-Profile verschlüsselt
    STORAGE_CREDENTIALS_KEY) und spricht frei konfigurierbare S3-Endpunkte an."""
    _production_env(monkeypatch, HOCX_PROCESS_KIND="storage-worker")
    first = _settings()
    second = _settings()
    assert len(first.auth_secret) == 64 and len(first.admin_auth_secret) == 64
    assert first.auth_secret != second.auth_secret and first.admin_auth_secret != second.admin_auth_secret


def test_storage_worker_ignores_configured_secrets(monkeypatch):
    """Bis die Compose-Datei die Secrets nicht mehr verdrahtet (Rollback-Kompatibilität mit 1.6.1):
    konfigurierte Werte gelangen nicht in den Prozess."""
    _production_env(monkeypatch, HOCX_PROCESS_KIND="storage-worker", AUTH_SECRET="x" * 40, ADMIN_AUTH_SECRET="y" * 40)
    settings = _settings()
    assert settings.auth_secret != "x" * 40 and settings.admin_auth_secret != "y" * 40


def test_storage_worker_keeps_the_storage_credentials_key(monkeypatch):
    key = secrets.token_hex(32)
    _production_env(monkeypatch, HOCX_PROCESS_KIND="storage-worker", STORAGE_CREDENTIALS_KEY=key)
    assert _settings().storage_credentials_key == key


def test_backup_worker_starts_in_production_without_auth_secret_and_redis_url(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    _production_env(monkeypatch, HOCX_PROCESS_KIND="backup-worker", DATA_ENCRYPTION_KEY=_fernet_key())
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)  # arbeitet mit der Owner-URL (Dump, Restore)
    assert len(_settings().auth_secret) == 64


# --- Security-Audit 2026-11-28, M1: Migrationsdienst ------------------------------------------


def test_migrate_starts_in_production_without_auth_secrets_and_app_url(monkeypatch):
    """Der Einmal-Dienst migrate bekommt nur Owner-URL, Rollenpasswörter und die Werte für 0168."""
    _production_env(monkeypatch, HOCX_PROCESS_KIND="migrate")
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)
    first = _settings()
    second = _settings()
    assert len(first.auth_secret) == 64 and len(first.admin_auth_secret) == 64
    assert first.auth_secret != second.auth_secret and first.admin_auth_secret != second.admin_auth_secret


def test_migrate_ignores_throwaway_secrets_from_deploy(monkeypatch):
    """deploy.sh reicht für Images vor 1.9.1 (kennen «migrate» nicht) Wegwerfwerte durch; das
    neue Image ersetzt sie ohnehin."""
    _production_env(monkeypatch, HOCX_PROCESS_KIND="migrate", AUTH_SECRET="x" * 64, ADMIN_AUTH_SECRET="y" * 64)
    settings = _settings()
    assert settings.auth_secret != "x" * 64 and settings.admin_auth_secret != "y" * 64


def test_migrations_do_not_use_session_or_admin_secrets():
    """Beleg für SECRETLESS «migrate»: keine Migration liest AUTH_SECRET/ADMIN_AUTH_SECRET oder
    importiert secret_crypto. Kommt eine dazu, muss der Dienst migrate das Secret bekommen."""
    import ast
    from pathlib import Path

    secret_attributes = {"auth_secret", "auth_secret_previous", "admin_auth_secret"}
    secret_names = {f"{name}{suffix}" for name in ("AUTH_SECRET", "AUTH_SECRET_PREVIOUS", "ADMIN_AUTH_SECRET") for suffix in ("", "_FILE")}
    versions = Path(__file__).resolve().parents[1] / "alembic" / "versions"
    offenders = []
    for path in sorted(versions.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                (isinstance(node, ast.Attribute) and node.attr in secret_attributes)
                or (isinstance(node, ast.Constant) and node.value in secret_names)
                or (isinstance(node, ast.ImportFrom) and "secret_crypto" in ((node.module or "") + " ".join(a.name for a in node.names)))
                or (isinstance(node, ast.Import) and any("secret_crypto" in alias.name for alias in node.names))
            ):
                offenders.append(path.name)
    assert len(list(versions.glob("*.py"))) > 150  # der Ordner wird wirklich gelesen
    assert offenders == []


def test_storage_worker_modules_do_not_use_the_removed_secrets():
    """Statischer Beleg zu F-02: im Import-Graphen des storage-workers (inklusive verzögerter
    Importe) liest kein Modul AUTH_SECRET, ADMIN_AUTH_SECRET oder die Owner-URL - ausser dem
    Fehlerprotokoll, das für HTTP-Requests Sitzungs-Cookies liest (best_effort_actor_from_request,
    im Worker nie aufgerufen) und wie app/core/db.py ohne APP_DATABASE_URL auf die Owner-URL
    zurückfällt. Kommt ein neuer Nutzer dazu, muss der Worker das Secret wieder bekommen."""
    import ast
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]

    def module_path(name: str) -> Path | None:
        base = root.joinpath(*name.split("."))
        for candidate in (base.with_suffix(".py"), base / "__init__.py"):
            if candidate.is_file():
                return candidate
        return None

    def reachable(entries: list[str]) -> dict[str, str]:
        seen: dict[str, str] = {}
        queue = list(entries)
        while queue:
            name = queue.pop()
            path = module_path(name)
            if name in seen or path is None:
                continue
            source = path.read_text(encoding="utf-8")
            seen[name] = source
            package = name if path.name == "__init__.py" else name.rpartition(".")[0]
            for node in ast.walk(ast.parse(source)):
                if isinstance(node, ast.Import):
                    queue.extend(alias.name for alias in node.names if alias.name.startswith("app"))
                elif isinstance(node, ast.ImportFrom):
                    base = node.module or ""
                    if node.level:
                        parts = package.split(".")
                        base = ".".join([*parts[: len(parts) - node.level + 1], *([base] if base else [])])
                    if base.startswith("app"):
                        queue.append(base)
                        queue.extend(f"{base}.{alias.name}" for alias in node.names)
        return seen

    def users(modules: dict[str, str], needle: str) -> set[str]:
        return {name for name, source in modules.items() if needle in source and name != "app.core.config"}

    storage = reachable(["app.workers.storage_worker", "app.workers.storage_backup", "app.workers.storage_verify"])
    assert "app.services.storage_migration_service" in storage  # der Graph wird wirklich verfolgt
    assert "app.core.secret_crypto" not in storage and "app.services.camera_serial" not in storage
    # 1.9.1 (D-01): error_log -> access_watch erreicht auth_pseudonym/audit_context. Beide brauchen
    # AUTH_SECRET nur mit Request-Daten (note_denied nur im HTTP-Handler, ip_fingerprint(None) liest
    # nichts); im Worker ohne Request nie aufgerufen, sonst Zufallswert (is_sessionless_process).
    # 1.14 (DBSC): clear_session_cookies -> auth_security.dbsc leitet den Schlüssel des Kurzzeit-Cookies nur
    # beim Setzen/Prüfen in HTTP-Requests aus AUTH_SECRET ab; im Worker nie aufgerufen.
    assert users(storage, "settings.auth_secret") <= {
        "app.core.security", "app.core.auth_pseudonym", "app.core.audit_context", "app.auth_security.dbsc",
    }
    assert users(storage, "settings.admin_auth_secret") <= {"app.core.admin_security"}
    assert users(storage, "settings.database_url") <= {"app.core.db", "app.core.error_log"}

    # Gegenprobe: der backup-worker erreicht secret_crypto wirklich (deshalb DATA_ENCRYPTION_KEY).
    backup = reachable(["app.workers.backup_worker", "app.backup.cli"])
    assert "app.backup.tenant_recovery" in backup and "app.core.secret_crypto" in backup

    # 1.9.1 (M5/F-03): kein Worker liest ADMIN_AUTH_SECRET ausser über die Admin-Sitzung (nie aufgerufen);
    # secret_crypto und camera_serial nutzen die eigenen Schlüssel.
    for entries in (["app.workers.backup_worker", "app.backup.cli"], ["app.workers.job_worker"]):
        modules = reachable(entries)
        assert users(modules, "settings.admin_auth_secret") <= {"app.core.admin_security"}, entries
