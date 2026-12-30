"""Security-Audit 2026-11-28, A-02: Produktion startet nicht ohne APP_DATABASE_URL und nicht als
Superuser-/BYPASSRLS-Rolle - sonst wäre die Row-Level-Security still wirkungslos. Migration und
CLIs (Prozessart «backend», nur DATABASE_URL) bleiben davon unberührt."""
from __future__ import annotations

import logging
import secrets
from types import SimpleNamespace

import pytest

from app.core import db_role_guard
from app.core.config import APP_ROLE_WORKER_KINDS, Settings

pytestmark = pytest.mark.db_role_guard

APP_URL = "postgresql+psycopg://hocx_app:x@127.0.0.1:1/x"


def _production_env(monkeypatch, **extra: str) -> None:
    for name in ("APP_DATABASE_URL", "APP_DATABASE_URL_FILE", "HOCX_PROCESS_KIND"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("HOCX_ENVIRONMENT", "production")
    monkeypatch.setenv("AUTH_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("ADMIN_AUTH_SECRET", secrets.token_hex(32))
    monkeypatch.setenv("AUTH_SECURE_COOKIES", "true")
    monkeypatch.setenv("INITIAL_ADMIN_EMAIL", "admin@example.org")
    monkeypatch.setenv("INITIAL_ADMIN_PASSWORD", f"Test-{secrets.token_urlsafe(16)}-1")
    monkeypatch.setenv("GEO_PLACES_AUTO_UPDATE", "false")
    for name, value in extra.items():
        monkeypatch.setenv(name, value)


def _settings() -> Settings:
    settings = Settings(_env_file=None)
    settings.apply_process_kind()
    settings.validate_for_production()
    return settings


# --- Konfiguration (Worker) ------------------------------------------------------------------


@pytest.mark.parametrize("process_kind", sorted(APP_ROLE_WORKER_KINDS))
def test_worker_refuses_production_start_without_app_database_url(monkeypatch, capsys, process_kind):
    _production_env(monkeypatch, HOCX_PROCESS_KIND=process_kind)
    with pytest.raises(SystemExit) as exit_info:
        _settings()
    assert exit_info.value.code == 1
    assert "FATAL: APP_DATABASE_URL is not set" in capsys.readouterr().err


@pytest.mark.parametrize("process_kind", sorted(APP_ROLE_WORKER_KINDS))
def test_worker_starts_in_production_with_app_database_url(monkeypatch, process_kind):
    _production_env(monkeypatch, HOCX_PROCESS_KIND=process_kind, APP_DATABASE_URL=APP_URL)
    assert _settings().app_database_url == APP_URL


@pytest.mark.parametrize("process_kind", sorted(APP_ROLE_WORKER_KINDS))
def test_worker_without_app_database_url_is_allowed_outside_production(monkeypatch, process_kind):
    _production_env(monkeypatch, HOCX_PROCESS_KIND=process_kind, HOCX_ENVIRONMENT="development")
    assert _settings().app_database_url == ""


@pytest.mark.parametrize("process_kind", [None, "backend", "backup-worker", "migrate"])
def test_migration_cli_and_backup_worker_load_config_without_app_database_url(monkeypatch, process_kind):
    """Der Migrationsdienst (Prozessart «migrate», M1), admin_cli/maintenance_cli und alembic
    ausserhalb des Release-Stacks (Prozessart «backend», CI: migration-check) laufen nur mit der
    Owner-URL; der backup-worker braucht die Owner-Rolle."""
    extra = {"HOCX_PROCESS_KIND": process_kind} if process_kind else {}
    _production_env(monkeypatch, **extra)
    assert _settings().app_database_url == ""


# --- Backend-Start ---------------------------------------------------------------------------


class _FakeEngine:
    def __init__(self, *, rolname: str, rolsuper: bool, rolbypassrls: bool, rls_active: bool | None = None) -> None:
        if rls_active is None:
            rls_active = not (rolsuper or rolbypassrls)  # wie Postgres: für diese Rollen nie aktiv
        self.row = SimpleNamespace(rolname=rolname, rolsuper=rolsuper, rolbypassrls=rolbypassrls, rls_active=rls_active)
        self.statements: list[str] = []
        self.params: list[dict] = []

    def connect(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc_info) -> bool:
        return False

    def execute(self, statement, params=None):
        self.statements.append(str(statement))
        self.params.append(params or {})
        return SimpleNamespace(one=lambda: self.row)


def _configure(monkeypatch, *, environment: str, app_database_url: str, platform_admin_database_url: str = "postgresql+psycopg://hocx_platform_admin:x@db/hocx") -> None:
    monkeypatch.setattr(db_role_guard.settings, "environment", environment)
    monkeypatch.setattr(db_role_guard.settings, "app_database_url", app_database_url)
    monkeypatch.setattr(db_role_guard.settings, "platform_admin_database_url", platform_admin_database_url)


def test_backend_refuses_production_start_without_platform_admin_database_url(monkeypatch):
    """1.20 (A-10): die Plattform-Konsole braucht in Produktion ihre eigene Rolle."""
    _configure(monkeypatch, environment="production", app_database_url=APP_URL, platform_admin_database_url="")
    engine = _FakeEngine(rolname="hocx_app", rolsuper=False, rolbypassrls=False)
    with pytest.raises(RuntimeError, match="FATAL: PLATFORM_ADMIN_DATABASE_URL is not set"):
        db_role_guard.validate_startup(engine)


def test_backend_refuses_production_start_without_app_database_url(monkeypatch, capsys):
    _configure(monkeypatch, environment="production", app_database_url="")
    engine = _FakeEngine(rolname="hocx_app", rolsuper=False, rolbypassrls=False)
    with pytest.raises(RuntimeError, match="FATAL: APP_DATABASE_URL is not set"):
        db_role_guard.validate_startup(engine)
    assert "FATAL: APP_DATABASE_URL is not set" in capsys.readouterr().err
    assert engine.statements == []  # schon die Konfiguration bricht ab


@pytest.mark.parametrize(
    ("rolsuper", "rolbypassrls", "expected"),
    [(True, False, "SUPERUSER"), (False, True, "BYPASSRLS"), (True, True, "SUPERUSER and BYPASSRLS")],
)
def test_backend_refuses_production_start_with_privileged_role(monkeypatch, capsys, rolsuper, rolbypassrls, expected):
    _configure(monkeypatch, environment="production", app_database_url=APP_URL)
    engine = _FakeEngine(rolname="hocx", rolsuper=rolsuper, rolbypassrls=rolbypassrls)
    with pytest.raises(RuntimeError, match="FATAL: The runtime database role 'hocx'"):
        db_role_guard.validate_startup(engine)
    assert f"FATAL: The runtime database role 'hocx' has {expected}" in capsys.readouterr().err


def test_prod_alias_counts_as_production(monkeypatch):
    _configure(monkeypatch, environment="prod", app_database_url=APP_URL)
    with pytest.raises(RuntimeError):
        db_role_guard.validate_startup(_FakeEngine(rolname="hocx", rolsuper=True, rolbypassrls=True))


def test_backend_starts_in_production_as_restricted_role(monkeypatch, capsys):
    _configure(monkeypatch, environment="production", app_database_url=APP_URL)
    engine = _FakeEngine(rolname="hocx_app", rolsuper=False, rolbypassrls=False)
    db_role_guard.validate_startup(engine)
    assert "current_user" in engine.statements[0]
    assert capsys.readouterr().err == ""


def test_backend_refuses_production_start_as_table_owner(monkeypatch, capsys):
    """Security-Review N1: die Eigentümerin der Tabellen ist weder SUPERUSER noch BYPASSRLS,
    umgeht die Policies aber trotzdem (RLS ist ENABLE, nicht FORCE) - row_security_active ist false."""
    _configure(monkeypatch, environment="production", app_database_url=APP_URL)
    engine = _FakeEngine(rolname="hocx_owner", rolsuper=False, rolbypassrls=False, rls_active=False)
    with pytest.raises(RuntimeError, match="FATAL: The runtime database role 'hocx_owner' has no active row-level security"):
        db_role_guard.validate_startup(engine)
    assert "no active row-level security on public.stored_file" in capsys.readouterr().err
    assert "row_security_active(to_regclass(:probe))" in engine.statements[0]
    assert engine.params[0] == {"probe": "public.stored_file"}


def test_table_owner_outside_production_only_warns(monkeypatch, caplog):
    _configure(monkeypatch, environment="development", app_database_url=APP_URL)
    with caplog.at_level(logging.WARNING, logger=db_role_guard.logger.name):
        db_role_guard.validate_startup(_FakeEngine(rolname="hocx", rolsuper=False, rolbypassrls=False, rls_active=False))
    assert any("Row-Level-Security ist wirkungslos" in record.getMessage() for record in caplog.records)


def test_missing_probe_table_is_not_a_problem(monkeypatch):
    """Leere Datenbank vor der Migration: to_regclass liefert NULL, row_security_active ebenso."""
    _configure(monkeypatch, environment="production", app_database_url=APP_URL)
    engine = _FakeEngine(rolname="hocx_app", rolsuper=False, rolbypassrls=False)
    engine.row.rls_active = None
    db_role_guard.validate_startup(engine)


def test_probe_table_has_a_tenant_policy():
    """Die Stichprobe taugt nur, solange die Tabelle eine Mandanten-Policy hat (0132_tenant_rls)."""
    from pathlib import Path

    migration = Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0132_tenant_rls.py"
    table = db_role_guard.RLS_PROBE_TABLE.removeprefix("public.")
    assert f'"{table}"' in migration.read_text(encoding="utf-8")


def test_privileged_role_outside_production_only_warns(monkeypatch, caplog):
    _configure(monkeypatch, environment="development", app_database_url="")
    with caplog.at_level(logging.WARNING, logger=db_role_guard.logger.name):
        db_role_guard.validate_startup(_FakeEngine(rolname="hocx", rolsuper=True, rolbypassrls=True))
    assert any("Row-Level-Security ist wirkungslos" in record.getMessage() for record in caplog.records)


def test_lifespan_runs_the_check_before_anything_else():
    """Der Check steht als erste Anweisung im Lifespan - vor Seeds und Hintergrund-Loops."""
    import ast
    import inspect

    from app import main

    tree = ast.parse(inspect.getsource(main.lifespan))
    try_block = next(node for node in ast.walk(tree) if isinstance(node, ast.Try))
    assert ast.unparse(try_block.body[0]) == "db_role_guard.validate_startup()"


# --- M1: Migrations-Secrets gehören nicht ins laufende Backend --------------------------------


def test_backend_warns_in_production_when_it_sees_migration_secrets(monkeypatch, caplog, capsys):
    """Ohne Abbruch (Quellcode-Instanz mit env_file), aber sichtbar; nur Namen, nie Werte."""
    _configure(monkeypatch, environment="production", app_database_url=APP_URL)
    monkeypatch.delenv("HOCX_RELEASE_STACK", raising=False)
    for name in db_role_guard.MIGRATION_ONLY_VARIABLES:  # CI-Jobs setzen einzelne davon selbst
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(f"{name}_FILE", raising=False)
    owner_url = f"postgresql+psycopg://hocx:{secrets.token_hex(8)}@db:5432/hocx"
    monkeypatch.setenv("DATABASE_URL", owner_url)
    monkeypatch.setenv("GEO_DB_PASSWORD_FILE", "/run/secrets/geo_db_password")
    with caplog.at_level(logging.WARNING, logger=db_role_guard.logger.name):
        db_role_guard.validate_startup(_FakeEngine(rolname="hocx_app", rolsuper=False, rolbypassrls=False))
    messages = [record.getMessage() for record in caplog.records]
    assert any("DATABASE_URL, GEO_DB_PASSWORD" in message and "migrate" in message for message in messages)
    assert not any(owner_url in message for message in messages)
    assert capsys.readouterr().err == ""


def test_backend_without_migration_secrets_starts_silently(monkeypatch, caplog):
    _configure(monkeypatch, environment="production", app_database_url=APP_URL)
    for name in db_role_guard.MIGRATION_ONLY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(f"{name}_FILE", raising=False)
    monkeypatch.setattr(db_role_guard, "SECRETS_DIR", "/nonexistent-hocx-secrets")
    with caplog.at_level(logging.WARNING, logger=db_role_guard.logger.name):
        db_role_guard.validate_startup(_FakeEngine(rolname="hocx_app", rolsuper=False, rolbypassrls=False))
    assert caplog.records == []


def test_migration_secret_warning_only_in_production(monkeypatch, caplog):
    _configure(monkeypatch, environment="development", app_database_url=APP_URL)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://hocx:x@db:5432/hocx")
    with caplog.at_level(logging.WARNING, logger=db_role_guard.logger.name):
        db_role_guard.validate_startup(_FakeEngine(rolname="hocx_app", rolsuper=False, rolbypassrls=False))
    assert caplog.records == []


def test_mounted_migration_secret_files_are_detected(tmp_path):
    """Ein Override, das nur `secrets: - database_url` einbindet (ohne *_FILE), fällt auch auf."""
    (tmp_path / "database_url").write_text("x", encoding="utf-8")
    (tmp_path / "app_database_url").write_text("x", encoding="utf-8")
    assert db_role_guard.exposed_migration_secrets({}, secrets_dir=str(tmp_path)) == ["DATABASE_URL"]
    assert db_role_guard.exposed_migration_secrets({}, secrets_dir=str(tmp_path / "fehlt")) == []


# --- 1.9.1: im Release-Stack hart -----------------------------------------------------------


def test_backend_refuses_release_stack_start_when_it_sees_migration_secrets(monkeypatch, capsys):
    """docker-compose.release.yml setzt HOCX_RELEASE_STACK=true: dort bricht der Start ab, bevor die
    Datenbank angefragt wird; die Meldung nennt nur Namen."""
    _configure(monkeypatch, environment="production", app_database_url=APP_URL)
    owner_url = f"postgresql+psycopg://hocx:{secrets.token_hex(8)}@db:5432/hocx"
    monkeypatch.setenv("HOCX_RELEASE_STACK", "true")
    monkeypatch.setenv("DATABASE_URL", owner_url)
    engine = _FakeEngine(rolname="hocx_app", rolsuper=False, rolbypassrls=False)
    with pytest.raises(RuntimeError, match="migration-only secrets"):
        db_role_guard.validate_startup(engine)
    err = capsys.readouterr().err
    assert "FATAL:" in err and "DATABASE_URL" in err and owner_url not in err
    assert engine.statements == []


def test_release_stack_detects_mounted_secret_file(monkeypatch, tmp_path):
    _configure(monkeypatch, environment="production", app_database_url=APP_URL)
    for name in db_role_guard.MIGRATION_ONLY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(f"{name}_FILE", raising=False)
    (tmp_path / "app_db_password").write_text("x", encoding="utf-8")
    monkeypatch.setattr(db_role_guard, "SECRETS_DIR", str(tmp_path))
    monkeypatch.setenv("HOCX_RELEASE_STACK", "1")
    with pytest.raises(RuntimeError, match="APP_DB_PASSWORD"):
        db_role_guard.validate_startup(_FakeEngine(rolname="hocx_app", rolsuper=False, rolbypassrls=False))


def test_release_stack_without_migration_secrets_starts(monkeypatch):
    _configure(monkeypatch, environment="production", app_database_url=APP_URL)
    for name in db_role_guard.MIGRATION_ONLY_VARIABLES:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(f"{name}_FILE", raising=False)
    monkeypatch.setattr(db_role_guard, "SECRETS_DIR", "/nonexistent-hocx-secrets")
    monkeypatch.setenv("HOCX_RELEASE_STACK", "true")
    db_role_guard.validate_startup(_FakeEngine(rolname="hocx_app", rolsuper=False, rolbypassrls=False))


@pytest.mark.parametrize("value", ["", "false", "0", "no"])
def test_release_stack_marker_values(value):
    assert db_role_guard.is_release_stack({"HOCX_RELEASE_STACK": value}) is False
    assert db_role_guard.is_release_stack({}) is False
    assert db_role_guard.is_release_stack({"HOCX_RELEASE_STACK": "TRUE"}) is True


def test_release_marker_only_in_release_compose():
    """Die Quellcode-, Dev-, E2E- und Test-Stacks dürfen die Kennung nicht setzen (sonst bricht die
    Quellcode-Instanz mit env_file ab); der Release-Stack setzt sie genau beim Backend."""
    from pathlib import Path

    root = Path(__file__).resolve().parents[2]
    if not (root / "docker-compose.release.yml").exists():
        pytest.skip("Compose-Dateien nicht eingebunden (nur backend/ gemountet)")
    for name in ("docker-compose.yml", "docker-compose.dev.yml", "docker-compose.e2e.yml", "docker-compose.tests.yml"):
        assert "HOCX_RELEASE_STACK" not in (root / name).read_text(encoding="utf-8"), name
    assert (root / "docker-compose.release.yml").read_text(encoding="utf-8").count("HOCX_RELEASE_STACK:") == 1


def test_release_stack_check_also_on_the_test_host(monkeypatch):
    """Test-Host: HOCX_ENVIRONMENT=test, aber Release-Stack - dieselbe harte Prüfung wie in Produktion."""
    _configure(monkeypatch, environment="test", app_database_url=APP_URL)
    monkeypatch.setenv("HOCX_RELEASE_STACK", "true")
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://hocx:x@db:5432/hocx")
    with pytest.raises(RuntimeError, match="migration-only secrets"):
        db_role_guard.validate_startup(_FakeEngine(rolname="hocx_app", rolsuper=False, rolbypassrls=False))
