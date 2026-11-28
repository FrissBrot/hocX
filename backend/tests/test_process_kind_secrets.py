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
