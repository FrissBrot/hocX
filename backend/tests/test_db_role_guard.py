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


@pytest.mark.parametrize("process_kind", [None, "backend", "backup-worker"])
def test_migration_cli_and_backup_worker_load_config_without_app_database_url(monkeypatch, process_kind):
    """`run --rm backend alembic …`, admin_cli und maintenance_cli laufen als Prozessart «backend»
    und nur mit der Owner-URL (CI: migration-check); der backup-worker braucht die Owner-Rolle."""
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


def _configure(monkeypatch, *, environment: str, app_database_url: str) -> None:
    monkeypatch.setattr(db_role_guard.settings, "environment", environment)
    monkeypatch.setattr(db_role_guard.settings, "app_database_url", app_database_url)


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
