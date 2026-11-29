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


def test_job_worker_keeps_admin_secret_but_never_the_session_secret(monkeypatch):
    """Concurrency-Audit Paket 10: der job-worker braucht ADMIN_AUTH_SECRET (secret_crypto,
    Vereinsexport), darf aber keine Session-Cookies signieren können."""
    _production_env(monkeypatch, HOCX_PROCESS_KIND="job-worker", ADMIN_AUTH_SECRET="y" * 40, AUTH_SECRET="x" * 40)
    settings = _settings()
    assert settings.admin_auth_secret == "y" * 40
    assert settings.auth_secret != "x" * 40 and len(settings.auth_secret) == 64


def test_job_worker_requires_the_admin_secret_in_production(monkeypatch):
    _production_env(monkeypatch, HOCX_PROCESS_KIND="job-worker")
    with pytest.raises(SystemExit):
        _settings()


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


def test_backup_worker_keeps_admin_secret_but_never_the_session_secret(monkeypatch):
    """Der backup-worker entschlüsselt mit ADMIN_AUTH_SECRET (ntfy-Token, Mandanten-Wiederherstellung),
    signiert aber nie Sitzungen."""
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)
    _production_env(monkeypatch, HOCX_PROCESS_KIND="backup-worker", ADMIN_AUTH_SECRET="y" * 40, AUTH_SECRET="x" * 40)
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)  # arbeitet mit der Owner-URL (Dump, Restore)
    settings = _settings()
    assert settings.admin_auth_secret == "y" * 40
    assert settings.auth_secret != "x" * 40 and len(settings.auth_secret) == 64


def test_backup_worker_starts_in_production_without_auth_secret_and_redis_url(monkeypatch):
    monkeypatch.delenv("REDIS_URL", raising=False)
    _production_env(monkeypatch, HOCX_PROCESS_KIND="backup-worker", ADMIN_AUTH_SECRET="y" * 40)
    monkeypatch.delenv("APP_DATABASE_URL", raising=False)
    assert len(_settings().auth_secret) == 64


def test_backup_worker_requires_the_admin_secret_in_production(monkeypatch):
    _production_env(monkeypatch, HOCX_PROCESS_KIND="backup-worker")
    with pytest.raises(SystemExit):
        _settings()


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
    """deploy.sh reicht für Images vor 1.8.1 (kennen «migrate» nicht) Wegwerfwerte durch; das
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
    assert users(storage, "settings.auth_secret") <= {"app.core.security"}
    assert users(storage, "settings.admin_auth_secret") <= {"app.core.admin_security"}
    assert users(storage, "settings.database_url") <= {"app.core.db", "app.core.error_log"}

    # Gegenprobe: der backup-worker erreicht secret_crypto wirklich (deshalb behält er ADMIN_AUTH_SECRET).
    backup = reachable(["app.workers.backup_worker", "app.backup.cli"])
    assert "app.backup.tenant_recovery" in backup and "app.core.secret_crypto" in backup
